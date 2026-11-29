"""R10: may a Linux host run Codex agent sessions under an outer bwrap wall?  Writes PASS or BLOCKED with reasons.

    python -m paperflow.repro.runner.qualify_linux --host gpu-host --host compute-host [--local] --out report.json

For each host a self-contained POSIX sh script (no repository needed; nothing is downloaded or installed; nothing
is written outside the shell) reports facts as `AI4R_Q <key> <value>` lines:
    os, kernel, hostname                  uname / hostname
    bwrap_path, bwrap_version, bwrap_smoke    a working bubblewrap (`--unshare-all --ro-bind / / true`)
    bwrap_net_isolated                    a curl inside `--unshare-all` fails (no network in the wall)
    codex_path, codex_version, codex_auth     the Codex CLI and whether auth.json exists (never read) in the Codex home
                                          the wall mounts ($AI4R_S9_CODEX_HOME), else in CODEX_HOME or ~/.codex
    codex_home_var                        whether $AI4R_S9_CODEX_HOME is set in the login environment (a Codex session
                                          inside the wall needs it: runner/confine.py, CONF-5)
    codex_in_wall                         `codex sandbox -- true` inside a bwrap wall that shares the network
    dns_api, api_http, api_rc             name resolution of api.openai.com and an HTTPS request to it (any HTTP
                                          status, 401 included, proves the route; curl exit code otherwise)
    proxy_env, opencode_path, python3     context for the alternative routes (opencode inside the wall)
decide(facts) maps them to a verdict: PASS needs Linux, a working and network-isolating bwrap, an installed and
logged-in Codex that runs inside the wall, and a route to api.openai.com; anything missing is a reason and the host
is BLOCKED.  run.run_session refuses Codex sessions on Linux unless the report says PASS for that host
(run.linux_qualified, $AI4R_S9_LINUX_QUALIFY).
"""
from __future__ import annotations

import argparse
import datetime
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable, Mapping, Optional

QUALIFY_VERSION = "ai4r-s9-linux-qualify/1"
API_HOST = "api.openai.com"
API_URL = "https://api.openai.com/v1/models"
MAX_AGE_DAYS = 30

SCRIPT = r"""
q() { printf 'AI4R_Q %s %s\n' "$1" "$2"; }
q os "$(uname -s 2>/dev/null)"
q kernel "$(uname -r 2>/dev/null)"
q hostname "$(hostname 2>/dev/null)"
q python3 "$(python3 -c 'import sys; print(sys.version.split()[0])' 2>/dev/null)"
CURL=$(command -v curl 2>/dev/null)
q curl_path "$CURL"
B=$(command -v bwrap 2>/dev/null)
[ -z "$B" ] && [ -x /usr/bin/bwrap ] && B=/usr/bin/bwrap
q bwrap_path "$B"
if [ -n "$B" ]; then
  q bwrap_version "$("$B" --version 2>&1 | head -n 1)"
  if "$B" --die-with-parent --unshare-all --ro-bind / / -- true >/dev/null 2>&1; then q bwrap_smoke ok; else q bwrap_smoke fail; fi
  if [ -n "$CURL" ]; then
    if "$B" --die-with-parent --unshare-all --ro-bind / / --dev /dev -- "$CURL" -sS -m 5 -o /dev/null https://pypi.org/simple/ >/dev/null 2>&1; then
      q bwrap_net_isolated no
    else
      q bwrap_net_isolated yes
    fi
  else
    q bwrap_net_isolated unknown
  fi
fi
CX=$(command -v codex 2>/dev/null)
for c in "$HOME/.local/bin/codex" "$HOME/.npm-global/bin/codex" /usr/local/bin/codex; do
  [ -z "$CX" ] && [ -x "$c" ] && CX="$c"
done
q codex_path "$CX"
if [ -n "$CX" ]; then
  q codex_version "$("$CX" --version 2>&1 | head -n 1)"
  if [ -n "$B" ]; then
    if "$B" --die-with-parent --unshare-all --share-net --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --setenv HOME /tmp --setenv CODEX_HOME /tmp/.codex -- "$CX" sandbox -- true >/dev/null 2>&1; then
      q codex_in_wall ok
    else
      q codex_in_wall fail
    fi
  fi
fi
if [ -n "${AI4R_S9_CODEX_HOME:-}" ]; then q codex_home_var set; else q codex_home_var unset; fi
if [ -f "${AI4R_S9_CODEX_HOME:-${CODEX_HOME:-$HOME/.codex}}/auth.json" ]; then q codex_auth present; else q codex_auth absent; fi
if [ -n "${https_proxy:-}${HTTPS_PROXY:-}${all_proxy:-}${ALL_PROXY:-}" ]; then q proxy_env set; else q proxy_env unset; fi
q opencode_path "$(command -v opencode 2>/dev/null)"
if command -v getent >/dev/null 2>&1; then
  if getent hosts api.openai.com >/dev/null 2>&1; then q dns_api ok; else q dns_api fail; fi
else
  q dns_api unknown
fi
if [ -n "$CURL" ]; then
  OUT=$("$CURL" -sS -m 12 -o /dev/null -w 'HTTP%{http_code}' https://api.openai.com/v1/models 2>&1)
  RC=$?
  q api_rc "$RC"
  q api_http "$(printf '%s' "$OUT" | tr '\n' ' ' | cut -c1-200)"
else
  q api_rc none
fi
q done 1
"""


def now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def parse_facts(stdout: str) -> dict:
    facts = {}
    for line in stdout.splitlines():
        if line.startswith("AI4R_Q "):
            parts = line.split(" ", 2)
            facts[parts[1]] = parts[2].strip() if len(parts) > 2 else ""
    return facts


def http_code(facts: Mapping) -> Optional[int]:
    """The HTTP status of the API request (curl's -w 'HTTP%{http_code}'), None when there was no response."""
    s = str(facts.get("api_http") or "")
    i = s.rfind("HTTP")
    if i < 0:
        return None
    digits = s[i + 4:i + 7]
    if not digits.isdigit():
        return None
    code = int(digits)
    return code if 100 <= code <= 599 else None


def decide(facts: Mapping) -> dict:
    """{verdict PASS|BLOCKED, reasons[], notes[]} for one host's facts."""
    reasons, notes = [], []
    if not facts.get("done"):
        reasons.append("the probe script did not finish (ssh or shell failure)")
    if (facts.get("os") or "").lower() != "linux":
        reasons.append(f"not a Linux host (os {facts.get('os')!r})")
    if not facts.get("bwrap_path"):
        reasons.append("bwrap not found")
    elif facts.get("bwrap_smoke") != "ok":
        reasons.append("bwrap cannot create its namespaces (smoke test failed)")
    elif facts.get("bwrap_net_isolated") != "yes":
        reasons.append(f"bwrap --unshare-all did not prove network isolation ({facts.get('bwrap_net_isolated')})")
    if not facts.get("codex_path"):
        reasons.append("the Codex CLI is not installed (not on the non-interactive PATH, ~/.local/bin, "
                       "~/.npm-global/bin or /usr/local/bin)")
    elif facts.get("bwrap_path") and facts.get("codex_in_wall") != "ok":
        reasons.append("`codex sandbox` does not run inside the bwrap wall")
    if facts.get("codex_auth") != "present":
        reasons.append("no Codex credentials (auth.json absent in $AI4R_S9_CODEX_HOME, CODEX_HOME or ~/.codex)")
    if facts.get("codex_home_var") == "unset":
        notes.append("AI4R_S9_CODEX_HOME is not set in the login environment: the harness must set it (a harness-only "
                     "Codex home with auth.json) before a Codex session inside the wall")
    code = http_code(facts)
    if code is None:
        detail = str(facts.get("api_http") or "").replace("HTTP000", "").strip()
        dns = facts.get("dns_api")
        reasons.append(f"no route to {API_HOST} (curl exit {facts.get('api_rc')}"
                       + (f", DNS {dns}" if dns else "") + (f": {detail[:160]}" if detail else "") + ")")
    else:
        notes.append(f"{API_HOST} answered HTTP {code}")
    if facts.get("proxy_env") == "set":
        notes.append("an HTTPS proxy is set in the login environment")
    if facts.get("opencode_path"):
        notes.append(f"opencode present at {facts['opencode_path']} (alternative route inside the wall)")
    else:
        notes.append("opencode is not installed (no alternative agent route yet)")
    return {"verdict": "PASS" if not reasons else "BLOCKED", "reasons": reasons, "notes": notes}


def qualify_host(host: str, *, local: bool = False, timeout: float = 120.0, runner=subprocess.run) -> dict:
    """Run the probe script on `host` over ssh (BatchMode) or locally; returns the host row."""
    argv = ["sh", "-s"] if local else ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, "sh", "-s"]
    t0 = time.monotonic()
    try:
        p = runner(argv, input=SCRIPT, capture_output=True, text=True, timeout=timeout)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        out, err, rc = "", f"{type(e).__name__}: {e}", None
    facts = parse_facts(out)
    row = {"host": "local" if local else host, "ssh_rc": rc, "wall_s": round(time.monotonic() - t0, 1),
           "facts": facts}
    row.update(decide(facts))
    if rc not in (0, None) and not facts:
        row["error"] = (err or "").strip()[-300:]
    return row


def qualify(hosts: Iterable[str] = (), *, local: bool = False, out=None, runner=subprocess.run) -> dict:
    rows = [qualify_host(h, runner=runner) for h in hosts]
    if local:
        rows.append(qualify_host(socket.gethostname(), local=True, runner=runner))
    passing = [r["host"] for r in rows if r["verdict"] == "PASS"]
    rep = {"schema": QUALIFY_VERSION, "generated_utc": now_utc(), "question":
           "Codex agent sessions under an outer bwrap wall on a Linux host", "hosts": rows,
           "verdict": "PASS" if passing else "BLOCKED", "passing_hosts": passing,
           "reasons": {r["host"]: r["reasons"] for r in rows if r["verdict"] != "PASS"}}
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes((json.dumps(rep, indent=1) + "\n").encode("utf-8"))
    return rep


def host_passes(doc: Mapping, host: Optional[str] = None, *, max_age_days: int = MAX_AGE_DAYS,
                now: Optional[datetime.datetime] = None) -> tuple:
    """(ok, why): the report says PASS for `host` (default: this machine, matched by host alias or the hostname the
    script reported) and is at most max_age_days old."""
    if not isinstance(doc, Mapping) or doc.get("schema") != QUALIFY_VERSION:
        return False, "not an ai4r-s9-linux-qualify/1 report"
    try:
        made = datetime.datetime.fromisoformat(str(doc.get("generated_utc")))
    except ValueError:
        return False, "the report has no valid generated_utc"
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if (now - made).days > max_age_days:
        return False, f"the report is older than {max_age_days} days"
    me = host or socket.gethostname()
    short = me.split(".")[0]
    for r in doc.get("hosts") or []:
        names = {r.get("host"), (r.get("facts") or {}).get("hostname")}
        names |= {str(n).split(".")[0] for n in names if n}
        if me in names or short in names:
            if r.get("verdict") == "PASS":
                return True, f"PASS for {r.get('host')} ({doc.get('generated_utc')})"
            return False, f"BLOCKED for {r.get('host')}: " + "; ".join(r.get("reasons") or [])
    return False, f"the report does not cover host {me!r}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.repro.runner.qualify_linux",
                                 description="qualify Linux hosts for Codex agent sessions under a bwrap wall")
    ap.add_argument("--host", action="append", default=[], help="ssh host alias (repeatable)")
    ap.add_argument("--local", action="store_true", help="also probe this machine")
    ap.add_argument("--out", required=True, help="report path (JSON)")
    a = ap.parse_args(argv)
    if not a.host and not a.local:
        ap.error("give --host and/or --local")
    rep = qualify(a.host, local=a.local, out=a.out)
    for r in rep["hosts"]:
        print(f"{r['host']}: {r['verdict']}" + ("" if r["verdict"] == "PASS" else " - " + "; ".join(r["reasons"])))
    print(f"verdict: {rep['verdict']} ({a.out})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
