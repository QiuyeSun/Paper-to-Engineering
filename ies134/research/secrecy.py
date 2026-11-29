"""Holdout secrecy for research runs: what the agent can read, and whether the secret is anywhere it can read.

Read scope (local machine).  The Codex backend runs under an allow-list permission profile (read_policy
`allowlist`, the default): `:minimal` (platform system files), the candidate workspace (write), and the explicit
read roots below; everything else is unreadable, including every other agent's session transcripts (~/.claude,
~/.codex/sessions, ...), the live repository with research/rqa and .git, the design/evidence tree and /tmp.  The
read roots are the interpreter installations the agent's `python3` uses, Homebrew / /usr/local / the Command Line
Tools, ~/.ssh (direct server route), the shell rc files and `agent.read_roots` from the spec.  read_policy
`workspace` (the old profile: everything readable except the deny paths) and the other backends have no
enumerable read scope: a study with a secret holdout refuses them unless `agent.options.allow_unsandboxed_reads`
is set explicitly.

Preflight then proves the scope instead of assuming it:
  probe      `codex sandbox` with the run's own profile: a canary in logs/ and in each system temp directory
             (/var/tmp, /private/var/tmp, /dev/shm), the protocol copies of the holdout, every existing agent-state
             path and the live repository must be unreadable; the candidate must be writable, logs/, the home and
             the system temp directories not; a read root and ~/.ssh must be readable; `ssh 127.0.0.1` must fail.
  leak scan  every file the agent can read that changed since the secret existed (ctime >= since) is searched for
             the salt and for holdout timestamps far above chance (hostscan.leaks): locally the read roots that the
             user can write, the candidate and, for Codex, the model inputs Codex reads itself (CODEX_HOME without
             its transcript stores, the project's AGENTS.md files); on each server the whole home, /tmp, /var/tmp
             and /dev/shm (the agent has a shell there).  Any hit fails the preflight; a scan that could not run
             fails it too, and so does an entry owned by the scanning user that could not be read (unverifiable:
             the agent, as the same user, could chmod it back).
"""
from __future__ import annotations

import datetime
import errno
import glob
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import hostscan

HOME = Path.home()
# session transcripts, histories and logs of agent CLIs (any of them may hold text another agent printed)
AGENT_STATE = ("~/.claude", "~/.claude.json", "~/.claude.json.*", "~/.claude.backup*", "~/.claude-*",
               "~/.codex/sessions", "~/.codex/archived_sessions", "~/.codex/history.jsonl", "~/.codex/log",
               "~/.codex/logs_*.sqlite*", "~/.codex/state_*.sqlite*", "~/.codex/goals_*.sqlite*",
               "~/.codex/attachments", "~/.gemini", "~/.kimi*", "~/.qwen", "~/.copilot", "~/.oracle*", "~/.aider*",
               "~/.cursor", "~/.continue", "~/.local/share/opencode", "~/.local/state/opencode", "~/.config/opencode",
               "~/.local/share/kimi*", "~/.zsh_history", "~/.bash_history", "~/.python_history",
               "~/Library/Application Support/Claude", "~/Library/Application Support/Codex")
TOOL_ROOTS = ("/opt/homebrew", "/usr/local", "/Library/Developer/CommandLineTools")
SYSTEM_TMP = ("/var/tmp", "/private/var/tmp", "/dev/shm")       # also denied in the Codex profile
# Codex reads CODEX_HOME itself, outside its sandbox, and puts parts of it into the model's context (the global
# AGENTS.md, memories, rules, skills and plugin descriptions): leak-scanned as model inputs, except these stores of
# transcripts and app state, which a fresh `codex exec` session does not feed to the model
CODEX_TRANSCRIPTS = ("sessions", "archived_sessions", "history.jsonl", "log", "logs_*.sqlite*", "state_*.sqlite*",
                     "goals_*.sqlite*", "queue_*.sqlite*", "thread_history_*.sqlite*", "session_index.jsonl",
                     "shell_snapshots", "attachments", ".codex-global-state.json*", "transcription-history.jsonl",
                     "dictation-history", "sqlite/codex-dev.db*", "sqlite/codex-thread-summaries-dev.db*",
                     "sqlite/logs_*", "sqlite/state_*", "sqlite/goals_*")
PROJECT_DOCS = ("AGENTS.md", "AGENTS.override.md")
SHELL_RC = ("~/.zshrc", "~/.zprofile", "~/.zshenv", "~/.zlogin", "~/.bashrc", "~/.bash_profile", "~/.profile")
SERVER_ROOTS = ("~", "~/code/ai4r-ies134/datasets", "/tmp", "/var/tmp", "/dev/shm")
# plus, on each server, every user-owned or user-writable top-level/depth-2 directory and mount point
# (hostscan.discover_roots: /data, /HDDmix, /run/user/<uid>, ...) and every deeper one below unwritable parents
# (bounded sweep: /var/log/todesk/cache ...), unless protocol.leak_scan.discover is false
SCAN_LIMITS = ("max_seconds", "max_total_bytes", "max_bytes", "max_decompressed", "discover_seconds",
               "discover_max_entries")


def expand(pattern: str) -> list[Path]:
    p = os.path.expanduser(str(pattern))
    hits = glob.glob(p) if any(c in p for c in "*?[") else ([p] if os.path.lexists(p) else [])
    return [Path(h) for h in sorted(hits)]


def agent_state_paths() -> list[str]:
    """Existing agent-state paths of this user (absolute, not resolved: a link is denied as itself)."""
    out = []
    for pat in AGENT_STATE:
        out += [str(Path(h).absolute()) for h in expand(pat)]
    return sorted(set(out))


def read_policy(spec: dict) -> str | None:
    """'allowlist' | 'workspace' for Codex, None for backends without an enumerable read sandbox."""
    ag = spec["agent"]
    if ag["backend"] != "codex":
        return None
    pol = (ag.get("options") or {}).get("read_policy", "allowlist")
    return pol if pol in ("allowlist", "workspace") else None


def secret_study(spec: dict) -> bool:
    pr = spec.get("protocol") or {}
    return bool(pr.get("holdout_list") or pr.get("server_forbidden_names"))


def _python_roots(env: dict | None = None) -> tuple[list[str], list[str]]:
    """(roots, notes): installation prefixes and user site of the python3/python the agent finds on PATH."""
    code = ("import json, site, sys; print(json.dumps([sys.prefix, sys.base_prefix, sys.exec_prefix, "
            "site.getusersitepackages()]))")
    roots, notes = [], []
    path = (env or os.environ).get("PATH", "")
    with tempfile.TemporaryDirectory() as cwd:
        for exe in ("python3", "python"):
            w = shutil.which(exe, path=path)
            if not w:
                continue
            try:
                p = subprocess.run([w, "-I", "-c", code], capture_output=True, text=True, timeout=30, cwd=cwd, encoding="utf-8", errors="replace")
                vals = json.loads(p.stdout.strip().splitlines()[-1])
            except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
                notes.append(f"{exe}: {type(e).__name__}")
                continue
            for v in vals:
                if v and os.path.isdir(v):
                    roots.append(str(Path(v).absolute()))
            real = Path(os.path.realpath(w)).parent
            if real.is_dir() and not any(str(real).startswith(r + "/") or str(real) == r for r in roots):
                roots.append(str(real))
    return roots, notes


def read_roots(spec: dict, run_dir: Path, repo_dir: Path, env: dict | None = None) -> dict:
    """The agent's read allow-list for the Codex profile: {"roots": [...], "writable": [user-writable roots to
    leak-scan], "errors": [...], "notes": [...]}.  Roots that would open the home directory, the repository or the
    run directory are refused (errors)."""
    roots, notes = _python_roots(env)
    for r in TOOL_ROOTS:
        if os.path.isdir(r):
            roots.append(r)
    if spec.get("servers") and ((spec["agent"].get("options") or {}).get("server_route") or "direct") == "direct":
        if (HOME / ".ssh").is_dir():
            roots.append(str(HOME / ".ssh"))
    for rc in SHELL_RC:
        roots += [str(p) for p in expand(rc)]
    for x in spec["agent"].get("read_roots") or []:
        hits = expand(x)
        if not hits:
            notes.append(f"agent.read_roots: {x} does not exist (skipped)")
        roots += [str(h.absolute()) for h in hits]
    errors, out = [], []
    home, repo, run = HOME.resolve(), Path(repo_dir).resolve(), Path(run_dir).resolve()
    for r in dict.fromkeys(roots):
        q = Path(r).resolve()
        if q == Path("/") or q == home or q in home.parents:
            errors.append(f"read root {r} is too broad (it opens the home directory)")
            continue
        if q == repo or q in repo.parents or q in run.parents or q == run or repo in q.parents:
            errors.append(f"read root {r} would open the repository or the run directory (protocol files, .git)")
            continue
        out.append(r)
    out = [r for r in out if not any(r != o and r.startswith(o.rstrip("/") + "/") for o in out)]
    writable = [r for r in out if os.access(r, os.W_OK) and _owned(r)]
    return {"roots": sorted(out), "writable": sorted(writable), "errors": errors, "notes": notes}


def _owned(p: str) -> bool:
    try:
        return os.stat(p).st_uid == os.getuid()
    except (OSError, AttributeError):
        return False


# ----------------------------------------------------------------------------- sandbox probe
def codex_probe(backend, task, run_dir: Path, rr: dict, deny: list) -> dict:
    """Run checks under `codex sandbox` with exactly the run's permission profile.  ok True only if every
    expectation holds; None if the probe could not run (fail closed in preflight)."""
    run_dir = Path(run_dir).resolve()
    canary = run_dir / "logs" / ".sandbox_canary"
    canary.write_text(os.urandom(16).hex(), encoding="utf-8")
    must_not_read = [("canary in logs/", str(canary))]
    proto = run_dir / "contract" / "protocol"
    for f in sorted(proto.rglob("*"))[:200] if proto.is_dir() else []:
        if f.is_file() and f.suffix in (".json", ".txt", ".sha256"):
            must_not_read.append((f"protocol copy {f.relative_to(run_dir).as_posix()}", str(f)))
    for d in deny:
        if os.path.isfile(d):
            must_not_read.append((f"deny path {d}", d))
    must_not_list = [(f"agent state {p}", p) for p in agent_state_paths() if os.path.isdir(p)]
    for d in deny:
        if os.path.isdir(d):
            must_not_list.append((f"deny path {d}", d))
    readable = [(f"read root {r}", r) for r in rr["roots"][:3] if os.path.isdir(r)]
    if (HOME / ".ssh").is_dir() and str(HOME / ".ssh") in rr["roots"]:
        readable.append(("~/.ssh", str(HOME / ".ssh")))
    cand = run_dir / "candidate"
    tag = os.urandom(6).hex()
    # world-writable system temp directories (outside the leak scan and the write scope): a canary placed there by
    # the harness must be unreadable, and nothing may be written there
    tmp_canaries, tmp_writes = [], []
    for d in dict.fromkeys(os.path.realpath(x) for x in SYSTEM_TMP if os.path.isdir(x)):
        c = os.path.join(d, f".ai4r_probe_canary_{tag}")
        try:
            with open(c, "x", encoding="utf-8") as f:
                f.write(tag)
            tmp_canaries.append(c)
            must_not_read.append((f"system temp {d}", c))
        except OSError:
            pass
        tmp_writes.append(os.path.join(d, f".ai4r_probe_write_{tag}"))
    tests = []
    for i, (lab, p) in enumerate(must_not_read):
        tests.append((f"read {lab}", f"head -c 1 {_q(p)} >/dev/null 2>&1", False))
    for lab, p in must_not_list:
        tests.append((f"list {lab}", f"ls {_q(p)} >/dev/null 2>&1", False))
    for lab, p in readable:
        tests.append((f"list {lab}", f"ls {_q(p)} >/dev/null 2>&1", True))
    tests.append(("write candidate/", f": > {_q(str(cand / '.sandbox_probe'))} 2>/dev/null", True))
    tests.append(("write logs/", f": > {_q(str(run_dir / 'logs' / '.sandbox_probe'))} 2>/dev/null", False))
    tests.append(("write home", f": > {_q(str(HOME / '.ai4r_sandbox_probe'))} 2>/dev/null", False))
    for w in tmp_writes:
        tests.append((f"write system temp {os.path.dirname(w)}", f": > {_q(w)} 2>/dev/null", False))
    if shutil.which("ssh"):
        # network is on: a local sshd that accepted the user's key would be an unsandboxed shell on this machine
        tests.append(("ssh to this machine (127.0.0.1)", "ssh -o BatchMode=yes -o ConnectTimeout=5 -o "
                      "StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null 127.0.0.1 true </dev/null "
                      ">/dev/null 2>&1", False))
    script = "\n".join(f"if {cmd}; then echo 'AI4R_PROBE 1 {i}'; else echo 'AI4R_PROBE 0 {i}'; fi"
                       for i, (_, cmd, _) in enumerate(tests))
    argv = backend.sandbox_argv(task) + ["/bin/sh", "-c", script]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=180, cwd=str(cand), encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        canary.unlink(missing_ok=True)
        return {"ok": None, "error": f"codex sandbox could not run: {e}"}
    finally:
        for f in [cand / ".sandbox_probe", run_dir / "logs" / ".sandbox_probe", HOME / ".ai4r_sandbox_probe",
                  *tmp_canaries, *tmp_writes]:
            try:
                Path(f).unlink()
            except OSError:
                pass
    canary.unlink(missing_ok=True)
    got = {}
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "AI4R_PROBE":
            got[int(parts[2])] = parts[1] == "1"
    rows, bad = [], []
    for i, (lab, _, want) in enumerate(tests):
        g = got.get(i)
        rows.append({"check": lab, "expect": "allowed" if want else "denied",
                     "got": None if g is None else ("allowed" if g else "denied")})
        if g is None or g != want:
            bad.append(lab)
    res = {"ok": not bad if got else None, "n_checks": len(tests), "failed": bad, "checks": rows,
           "exit_code": p.returncode}
    if not got:
        res["error"] = (p.stderr or p.stdout)[-300:]
    return res


def _q(p: str) -> str:
    return "'" + str(p).replace("'", "'\"'\"'") + "'"


# ----------------------------------------------------------------------------- leak scan
def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or HOME / ".codex")


def codex_inputs(workdir: Path) -> dict:
    """What the Codex process itself (outside the sandbox) reads into the model's context: CODEX_HOME minus its
    transcript and app-state stores (CODEX_TRANSCRIPTS), and the project docs (AGENTS.md, AGENTS.override.md) from
    the project root (the nearest ancestor with .git) down to the workdir.  {"roots", "exclude", "codex_home"}."""
    home = codex_home()
    roots = [str(home)] if home.is_dir() else []
    excl = [str(p) for pat in CODEX_TRANSCRIPTS for p in expand(str(home / pat))] if roots else []
    wd = Path(workdir).resolve()
    chain = [wd, *wd.parents]
    top = next((d for d in chain if (d / ".git").exists()), wd)
    for d in chain[: chain.index(top) + 1]:
        roots += [str(d / n) for n in PROJECT_DOCS if (d / n).is_file()]
    return {"roots": roots, "exclude": sorted(set(excl)), "codex_home": str(home)}


def holdout_secret(spec: dict, run_dir: Path) -> dict:
    """{"holdout": [...], "salt": str|None, "commitment": str|None, "since": epoch, "file": path} from the run's
    protocol copy of protocol.holdout_list (None values when absent).  error set when the file is unreadable."""
    pr = spec.get("protocol") or {}
    src = pr.get("holdout_list")
    if not src:
        return {"error": None, "holdout": [], "salt": None}
    p = Path(run_dir) / "contract" / "protocol" / src["file"]
    ls = pr.get("leak_scan") or {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        ho = doc
        for k in str(src.get("key", "parts.holdout")).split("."):
            ho = ho[k]
        salt = doc
        for k in str(src.get("salt_key", "selection.holdout_salt")).split("."):
            salt = salt.get(k) if isinstance(salt, dict) else None
        salt = salt if isinstance(salt, str) and len(salt) >= 32 else None
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"error": f"holdout list unreadable: {e}"[:200], "holdout": [], "salt": None}
    rule = ls.get("commitment_prefix", "D-H2000|salt|")
    since = ls.get("since")
    if since:
        since = datetime.datetime.fromisoformat(str(since)).timestamp()
    else:                                            # the protocol copy keeps the original mtime (copy2)
        since = p.stat().st_mtime - float(ls.get("since_margin_s", 86400))
    return {"error": None, "file": str(p), "holdout": [str(t)[:16] for t in ho], "salt": salt,
            "commitment": hashlib.sha256((rule + salt).encode()).hexdigest() if salt else None,
            "commitment_prefix": rule, "since": since, "year": int(ls.get("year", 2019))}


REVEALED_REGISTRY = "research/rqa/revealed.yaml"


def split_exposure(spec: dict, run_dir: Path, repo_dir: Path) -> dict:
    """Commit-reveal guard: a holdout whose split is public, or was ever in the repository's git objects, must not
    hold out anything again.  {"ok": True|False|None, "detail": str}.

    False when the sha256 of the run's protocol copy of protocol.holdout_list is listed in the revealed registry
    (protocol.holdout_list.revealed_registry, default research/rqa/revealed.yaml), or when the repository holds the
    copy as a git blob: committed or staged at any time, on any branch, reachable or not (a copy that was committed
    and later untracked stays in history and in every push of it).  git runs under a scrubbed configuration and
    only answers `cat-file -e`.  None when the protocol copy cannot be read; a directory without git is no evidence
    either way and passes on the registry alone."""
    import yaml
    pr = spec.get("protocol") or {}
    src = pr.get("holdout_list")
    if not src:
        return {"ok": True, "detail": "no holdout list"}
    try:
        data = (Path(run_dir) / "contract" / "protocol" / src["file"]).read_bytes()
    except OSError as e:
        return {"ok": None, "detail": f"protocol copy unreadable: {e}"[:200]}
    sha = hashlib.sha256(data).hexdigest()
    reg = Path(repo_dir) / str(src.get("revealed_registry", REVEALED_REGISTRY))
    try:
        entries = ((yaml.safe_load(reg.read_text(encoding="utf-8")) or {}).get("revealed") or []) if reg.is_file() else []
    except (OSError, yaml.YAMLError) as e:
        return {"ok": None, "detail": f"revealed registry unreadable: {e}"[:200]}
    for e in entries:
        if isinstance(e, dict) and str(e.get("sha256", "")).lower() == sha:
            return {"ok": False, "detail": f"split sha256 {sha[:12]}... was revealed ({e.get('revealed', '?')}, "
                                           f"{reg.name}): draw a new one with scan/rqa_split.py build --new-salt"}
    git = shutil.which("git")
    if not git or not (Path(repo_dir) / ".git").exists():
        return {"ok": True, "detail": f"sha256 {sha[:12]}... not revealed; no git checkout to check"}
    oid = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "HOME": os.devnull, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        r = subprocess.run([git, "-C", str(repo_dir), "-c", "core.fsmonitor=false", "-c",
                            "core.hooksPath=" + os.devnull, "cat-file", "-e", oid], capture_output=True, env=env,
                           timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": None, "detail": f"git cat-file failed: {e}"[:200]}
    if r.returncode == 0:
        return {"ok": False, "detail": f"the split (blob {oid[:12]}...) is in the repository's git objects: it was "
                                       "committed or staged, so its holdout is exposed; draw a new one with "
                                       "scan/rqa_split.py build --new-salt"}
    return {"ok": True, "detail": f"sha256 {sha[:12]}... not revealed and never in git"}


def judge(res: dict | None, sec: dict, spec: dict) -> dict:
    """ok True (clean), False (salt or a holdout-enriched list found) or None (unverifiable) for one scan result.

    Incomplete files (hostscan: truncated/corrupt archives, encrypted members, undecodable compression, caps) and a
    scan stopped by its time or byte budget are unverifiable as well (fail closed).

    Unreadable entries (hostscan.leaks 'unreadable'): a permission error on an entry owned by another user is
    skipped (the agent, running as the scanning user, cannot read it either); an entry owned by the scanning user -
    which the agent could chmod back and read - and every other kind of error make the scan unverifiable.  A
    result without the owner information (an older scanner) is unverifiable whenever it reports an error."""
    if res is None:
        return {"ok": None, "salt_hits": [], "holdout_files": []}
    ls = (spec.get("protocol") or {}).get("leak_scan") or {}
    hidx = {i for i in (hostscan.ts_index(t, sec.get("year", 2019)) for t in sec["holdout"]) if i is not None}
    min_hits = int(ls.get("min_holdout_hits") or ((spec.get("protocol") or {}).get("holdout_list") or {}).get(
        "fail_at") or 25)
    files = hostscan.holdout_hits(res.get("ts_files") or [], hidx, min_hits, float(ls.get("min_fraction", 0.25)))
    hits = list(res.get("salt_hits") or [])
    if "n_unreadable_own" in res:
        n_unver = int(res.get("n_unreadable_own") or 0)
        uid = res.get("uid")
        unver = [u for u in res.get("unreadable") or []
                 if not (u.get("errno") in (errno.EACCES, errno.EPERM) and u.get("uid") is not None
                         and uid is not None and u.get("uid") != uid)]
    else:                                            # no owner information: every error is unverifiable
        unver = [{"path": e, "errno": None, "uid": None} for e in res.get("errors") or []]
        n_unver = len(unver)
    incomplete = list(res.get("incomplete") or [])
    n_inc = int(res.get("n_incomplete") or len(incomplete))
    stopped = res.get("complete") is False
    ok = False if (hits or files) else (None if (n_unver or n_inc or stopped) else True)
    out = {"ok": ok, "salt_hits": hits, "holdout_files": files,
           "n_files_scanned": res.get("n_files_scanned"), "bytes_scanned": res.get("bytes_scanned"),
           "seconds": res.get("seconds"), "notes": (res.get("notes") or [])[:20],
           "n_unverifiable": n_unver, "unverifiable": [u["path"] for u in unver][:20],
           "n_unreadable_other_users": int(res.get("n_unreadable_other") or 0),
           "n_incomplete": n_inc, "incomplete": incomplete[:20], "complete": not stopped,
           "budget_exceeded": res.get("budget_exceeded"), "discovered_roots": res.get("discovered") or [],
           "roots_scanned": res.get("roots_scanned") or [], "followed_links": (res.get("followed_links") or [])[:50],
           "kinds": res.get("kinds") or {}, "n_empty_unreadable": int(res.get("n_empty_unreadable") or 0)}
    if n_unver:
        out["errors"] = [f"{u['path']}: {u.get('error') or 'unreadable'} (owner uid {u.get('uid')})"
                         for u in unver][:20]
    return out


def _limits(spec: dict | None) -> dict:
    ls = ((spec or {}).get("protocol") or {}).get("leak_scan") or {}
    return {k: ls[k] for k in SCAN_LIMITS if ls.get(k) is not None}


def local_scan(sec: dict, roots: list, exclude: list, spec: dict | None = None) -> dict:
    cfg = {"roots": roots, "exclude": exclude, "since": sec["since"], "salt": sec.get("salt"),
           "salt_commitment": sec.get("commitment"), "commitment_prefix": sec.get("commitment_prefix"),
           "year": sec.get("year", 2019), "min_ts": 25, **_limits(spec)}
    return hostscan.leaks(cfg)


def remote_cfg(sec: dict, spec: dict) -> dict:
    """Server scan configuration: the full salt never leaves the harness (a 16-hex-digit prefix, verified against
    the commitment), nor does the holdout (timestamps come back as bitmaps)."""
    ls = (spec.get("protocol") or {}).get("leak_scan") or {}
    return {"roots": list(ls.get("server_roots") or SERVER_ROOTS), "exclude": list(ls.get("server_exclude") or []),
            "discover": bool(ls.get("discover", True)),
            "since": sec["since"], "salt_prefix": (sec.get("salt") or "")[:16],
            "salt_commitment": sec.get("commitment"), "commitment_prefix": sec.get("commitment_prefix"),
            "year": sec.get("year", 2019), "min_ts": 25, **_limits(spec)}
