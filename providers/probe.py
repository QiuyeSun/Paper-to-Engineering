"""Probe which model providers and agent CLIs are usable on this machine.

    python -m providers probe                 # list providers, key variables (set/unset, never values), CLIs;
                                              # 1-token check only for providers whose key variable is set
    python -m providers probe --no-call       # no network at all
    python -m providers probe --json out.json

The 1-token check sends "Reply with OK." with max_tokens=1 to the provider's default model over the first
listed protocol (openai-chat if present, else anthropic).  Any HTTP 200 counts as reachable+authorised.
Nothing is created, no key is entered, and base URLs coming from environment overrides are reported by
variable name only.
"""
from __future__ import annotations

import json
import subprocess
import sys

from .adapters import tool_version
from .http_client import call
from .registry import Registry, load_registry

CLIS = {"codex": ("codex", "--version"), "claude": ("claude", "--version"),
        "opencode": ("opencode", "--version"), "gemini": ("gemini", "--version"),
        "qwen": ("qwen", "--version"), "kimi": ("kimi", "--version")}
DEFAULT_PROBE_MODEL = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5", "deepseek": "deepseek-flash",
                       "kimi": "kimi-k3", "glm": "glm-5.3-flash", "qwen": "qwen3.8-flash"}


def codex_login_status() -> str | None:
    if not tool_version("codex"):
        return None
    try:
        p = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        line = (p.stdout or p.stderr).strip().splitlines()
        return line[0][:80] if line else None   # e.g. "Logged in using ChatGPT" (no secrets)
    except (OSError, subprocess.TimeoutExpired):
        return None


CODEX_PROBE_PROMPT = "Reply with the single word OK."


def codex_model_check(model: str, effort: str | None = "low", timeout_s: float = 180.0) -> dict:
    """One non-interactive Codex turn with `model` in an empty temporary directory (read-only sandbox, no repository):
    {"model", "ok", "detail", "usage", "wall_s"}.  ok is True when the turn completes; a model the account cannot use
    (e.g. HTTP 400 model_not_found) gives ok False and the server's message in detail.  The turn costs about 20k input
    tokens, most of them cached."""
    import tempfile
    import time
    argv = ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "-m", model, "--json"]
    if effort:
        argv[-1:-1] = ["-c", f"model_reasoning_effort={effort}"]
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ai4r_codex_probe_") as tmp:
        try:
            p = subprocess.run(argv + [CODEX_PROBE_PROMPT], cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=timeout_s, encoding="utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"model": model, "ok": False, "detail": f"{type(e).__name__}: {e}"[:200], "usage": None,
                    "wall_s": round(time.monotonic() - t0, 1)}
    ok, detail, usage = False, "", None
    for line in p.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "turn.completed":
            ok, usage = True, ev.get("usage")
        elif ev.get("type") in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or ""
            try:                                     # the server's JSON error body, when there is one
                msg = json.loads(msg).get("error", {}).get("message", msg)
            except (ValueError, AttributeError):
                pass
            detail = detail or str(msg)[:200]
    if not ok and not detail:
        detail = (p.stderr.strip().splitlines() or [f"exit {p.returncode}"])[-1][:200]
    return {"model": model, "ok": ok, "detail": "answered" if ok else detail, "usage": usage,
            "wall_s": round(time.monotonic() - t0, 1)}


def pick_codex_model(candidates, effort: str | None = "low", check=codex_model_check) -> dict:
    """The first of `candidates` that answers a one-word Codex turn: {"model": id or None, "tried": [check results]}."""
    tried = []
    for m in candidates:
        r = check(m, effort)
        tried.append(r)
        if r.get("ok"):
            return {"model": m, "tried": tried}
    return {"model": None, "tried": tried}


def probe(reg: Registry, do_call: bool = True, only: list | None = None) -> dict:
    rows = []
    for name, p in reg.providers.items():
        if only and name not in only:
            continue
        keys = reg.key_status(name)
        row = {"provider": name, "display": p.get("display"), "key_env": keys,
               "protocols": sorted(p.get("endpoints", {})), "models": sorted(p.get("models", {})),
               "base_url_override": None, "call": None}
        for proto in p.get("endpoints", {}):
            ep = reg.endpoint(name, proto)
            if ep.overridden_by:
                row["base_url_override"] = ep.overridden_by + " (value hidden)"
        if any(keys.values()):
            if do_call:
                proto = "openai-chat" if "openai-chat" in p["endpoints"] else "anthropic"
                model = DEFAULT_PROBE_MODEL.get(name) or sorted(p["models"])[0]
                r = call(name, model, "Reply with OK.", protocol=proto, max_tokens=1, registry=reg,
                         timeout_s=60, retries=1)
                row["call"] = {"model": model, "protocol": proto, "ok": r.ok, "http_status": r.status,
                               "usage": r.usage, "wall_s": r.wall_s, "error": r.error}
            else:
                row["call"] = "skipped (--no-call)"
        else:
            row["call"] = "skipped (no key variable set)"
        rows.append(row)
    clis = {k: tool_version(exe, (arg,)) for k, (exe, arg) in CLIS.items()}
    return {"registry": str(reg.path), "snapshot_date": reg.data.get("snapshot_date"),
            "providers": rows, "clis": clis, "codex_login": codex_login_status()}


def print_probe(res: dict) -> None:
    print(f"registry {res['registry']} (snapshot {res['snapshot_date']})")
    for r in res["providers"]:
        keys = ", ".join(f"{k}={'set' if v else 'unset'}" for k, v in r["key_env"].items())
        c = r["call"]
        cs = c if isinstance(c, str) else (f"OK {c['model']} via {c['protocol']} ({c['wall_s']} s)" if c["ok"]
                                           else f"FAIL {c['model']}: {c['error']}")
        extra = f"  [{r['base_url_override']}]" if r["base_url_override"] else ""
        print(f"  {r['provider']:9s} {keys:45s} {cs}{extra}")
    print("agent CLIs:")
    for k, v in res["clis"].items():
        print(f"  {k:9s} {v or 'not found'}")
    if res.get("codex_login"):
        print(f"  codex login: {res['codex_login']}")


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m providers", description="Model-provider registry tools.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe", help="list configured providers/CLIs; 1-token check where a key is set")
    p.add_argument("--no-call", action="store_true", help="do not contact any provider")
    p.add_argument("--provider", action="append", help="limit to this provider (repeatable)")
    p.add_argument("--json", default=None, help="also write the result to this file")
    p = sub.add_parser("validate", help="check providers.yaml structure")
    p = sub.add_parser("show", help="print one provider entry")
    p.add_argument("provider")
    a = ap.parse_args(argv)
    reg = load_registry()
    if a.cmd == "validate":
        errs = reg.validate()
        for e in errs:
            print("ERROR", e)
        print(f"providers.yaml: {'OK' if not errs else f'{len(errs)} error(s)'} ({len(reg.providers)} providers)")
        return 1 if errs else 0
    if a.cmd == "show":
        print(json.dumps(reg.provider(a.provider), indent=1, ensure_ascii=False))
        return 0
    res = probe(reg, do_call=not a.no_call, only=a.provider)
    print_probe(res)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
