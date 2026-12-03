"""Conversation history and the stop button (2026-12-01 meeting).

Owner: every browser gets an anonymous visitor id in an HttpOnly cookie (p2e_vid, random, no account).  A job records
only a hash of it (job.json "owner"), so the history list, the stop button and follow-up actions are scoped to the
browser that submitted the job; another visitor never sees or controls it.  Requests made on the server machine
itself (Handler.is_internal) also see the jobs created before owners were recorded.

GET  /api/history                     {"items": [...], "readonly": false}: own solve jobs and reproduction jobs, newest first
POST /api/history/hide                JSON {"kind": "solve"|"repro", "id": ...}: hide one item from one's own list
POST /api/solve/<id>/stop             stop a running solve job / follow-up turn (owner only); state -> "stopped"
POST /api/jobs/<id>/stop              stop a running reproduction job (owner only); state -> "stopped"

Stopping ends the runner's whole process tree (studio.compat.stop_tree, also agent wrappers that run in their own
session), the agents of a local run by their pid files, and on a compute server the agent / orchestrator process
groups over ssh (in the background).  Nothing is deleted: 从此步继续 (retry) resumes from the stopped step.
"""
from __future__ import annotations

import subprocess
import datetime
import hashlib
import json
import re
import secrets
import threading
from pathlib import Path

try:
    from . import common, jobrunner  # type: ignore
except ImportError:
    import common  # type: ignore
    import jobrunner  # type: ignore

from studio import compat

COOKIE = "p2e_vid"
TOKEN_RE = re.compile(r"[0-9a-f]{32}")
OWNER_RE = re.compile(r"[0-9a-f]{32}")
ID_RE = re.compile(r"[A-Za-z0-9_-]{4,64}")
MAX_ITEMS = 120
SOLVE_RUNNING = ("running", "queued", "turn_running", "turn_queued")
JOB_RUNNING = ("running", "queued")


class HistoryError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


# ---- visitor id ---------------------------------------------------------------------------------------------------
def new_token():
    return secrets.token_hex(16)


def owner_of(token):
    """The owner hash stored in job.json for a cookie token (the token itself never reaches the disk)."""
    if not TOKEN_RE.fullmatch(token or ""):
        return None
    return hashlib.sha256(("p2e-owner:" + token).encode()).hexdigest()[:32]


def token_from_cookie(header):
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and TOKEN_RE.fullmatch(v.strip()):
            return v.strip()
    return None


def cookie_header(token, secure=False):
    return f"{COOKIE}={token}; Path=/; Max-Age=63072000; HttpOnly; SameSite=Lax" + ("; Secure" if secure else "")


def visible(job, owner, internal):
    """May this viewer list and control the job?  Its owner may; the server machine itself also sees owner-less jobs."""
    o = (job or {}).get("owner")
    if o:
        return bool(owner) and o == owner
    return bool(internal)


def controllable(job, owner, internal):
    """May this viewer act on the job (stop, retry, follow up)?  The owner, and the server machine itself."""
    return bool(internal) or (bool(owner) and (job or {}).get("owner") == owner)


# ---- hidden items (per viewer) ------------------------------------------------------------------------------------
def _hidden_path(root, owner):
    return Path(root) / "visitors" / f"{owner}.json"


def hidden(root, owner):
    if not owner or not OWNER_RE.fullmatch(owner):
        return set()
    d = common.jload(_hidden_path(root, owner)) or {}
    return set(d.get("hidden") or []) if isinstance(d, dict) else set()


_HIDE_LOCK = threading.Lock()


def hide(root, owner, kind, ident):
    if not owner or not OWNER_RE.fullmatch(owner):
        raise HistoryError(403, "无法识别当前访客")
    with _HIDE_LOCK:
        h = hidden(root, owner)
        h.add(f"{kind}:{ident}")
        common.jdump(_hidden_path(root, owner), {"hidden": sorted(h)[-2000:], "updated": common.now()})


# ---- listing ------------------------------------------------------------------------------------------------------
def _ts(t):
    try:
        return datetime.datetime.fromisoformat(str(t)).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return 0.0


def _short(s, n=48):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    for pre in ("研究对象：", "研究对象:"):
        if s.startswith(pre):
            s = s[len(pre):]
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def solve_state(j, alive):
    st = j.get("state")
    if st in SOLVE_RUNNING:
        return "error" if alive is False else "running"
    if st == "waiting_fulltext":
        return "waiting"
    if st in ("error", "stopped"):
        return st
    return "done"


def job_state(j, alive):
    st = j.get("state")
    if st in JOB_RUNNING:
        return "running" if alive else "error"
    if st == "failed":
        return "error"
    if st == "stopped":
        return "stopped"
    return "done"


def listing(srv, owner, internal):
    """History items of one viewer: solve jobs (#/solve/<id>) and reproduction jobs (#/jobs/<id>), newest first."""
    store = srv.store
    root = Path(store.root)
    hide_set = hidden(root, owner)
    items = []
    sdir = root / "solve"
    for d in (sdir.iterdir() if sdir.is_dir() else []):
        if not ID_RE.fullmatch(d.name):
            continue
        j = store._json(d / "job.json")
        if not isinstance(j, dict) or not j.get("id") or not visible(j, owner, internal) or f"solve:{j['id']}" in hide_set:
            continue
        card = store._json(d / "out" / "problem_card.json") or {}
        title = card.get("title_zh") if isinstance(card, dict) else None
        state = solve_state(j, srv.solve_alive(j) if j.get("state") in SOLVE_RUNNING else None)
        items.append({"kind": "solve", "id": j["id"], "title": _short(title or j.get("problem") or "工程问题"),
                      "created": j.get("created"), "t": j.get("updated") or j.get("created"), "state": state,
                      "turns": len(j.get("turns") or [])})
    udir = root / "uploads"
    for d in (udir.iterdir() if udir.is_dir() else []):
        if not ID_RE.fullmatch(d.name):
            continue
        j = store._json(d / "job.json")
        if not isinstance(j, dict) or not j.get("id") or not visible(j, owner, internal) or f"repro:{j['id']}" in hide_set:
            continue
        state = job_state(j, srv.job_alive(j) if j.get("state") in JOB_RUNNING else None)
        name = j.get("title") or re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(j.get("filename") or "论文复现"))
        items.append({"kind": "repro", "id": j["id"], "title": _short(name), "created": j.get("created"),
                      "t": j.get("updated") or j.get("created"), "state": state})
    items.sort(key=lambda x: (_ts(x["t"]), x["id"]), reverse=True)  # last activity first, as in chat products
    return items[:MAX_ITEMS]


# ---- stop ---------------------------------------------------------------------------------------------------------
def _owned(pid, needles):
    """Is pid a live process whose command line holds every needle (guards against a reused pid)?"""
    cmd = compat.cmdline(pid)
    return cmd is not None and all(n in cmd for n in needles)


def _stop_popen_or_pid(srv, proc_key, pid, needles):
    p = srv.procs.get(proc_key)
    if p is not None and p.poll() is None:
        compat.stop_tree(p.pid)
        try:
            p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        return True
    if pid and _owned(pid, needles):
        compat.stop_tree(pid)
        return True
    return False


def _lsof_cwd(pid):
    """macOS without psutil: the cwd from lsof, or None when lsof is unavailable."""
    import shutil
    if not shutil.which("lsof"):
        return None
    try:
        out = subprocess.run(["lsof", "-a", "-p", str(int(pid)), "-d", "cwd", "-Fn"], capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    for line in out.splitlines():
        if line.startswith("n"):
            return Path(line[1:]).resolve()
    return Path("/nonexistent-process-cwd")  # process gone: never matches


def _cwd_is(pid, d):
    """True when the process runs in directory d (or its cwd cannot be read, e.g. no psutil and no /proc)."""
    try:
        cwd = Path(f"/proc/{pid}/cwd").resolve(strict=True) if Path("/proc").is_dir() else None
    except OSError:
        return False
    if cwd is None:
        try:
            import psutil  # optional
            cwd = Path(psutil.Process(pid).cwd()).resolve()
        except ImportError:
            cwd = _lsof_cwd(pid)
            if cwd is None:
                return True
        except Exception:  # noqa: BLE001  (process gone or not accessible)
            return False
    try:
        return cwd == Path(d).resolve()
    except OSError:
        return False


def _remote(host, cmd):
    threading.Thread(target=jobrunner.ssh, args=(host, cmd, 90), daemon=True).start()


# Agent wrappers are started with cwd = the job directory (runner.run_agent: cd <rd> && ...): signal a pid only while it
# still runs in this job's directory, so a stale pid file never reaches a process that reused the pid; the KILL pass
# then removes the pid files of the stopped steps.
REMOTE_AGENTS = ('here="$(pwd -P)"; for f in logs/*/pid; do d="${f%/pid}"; [ -f "$d/rc" ] && continue; '
                 'p="$(cat "$f" 2>/dev/null)"; [ -n "$p" ] || continue; '
                 '[ "$(readlink /proc/"$p"/cwd 2>/dev/null)" = "$here" ] && kill -SIG -- -"$p" 2>/dev/null; '
                 '[ SIG = KILL ] && rm -f "$f"; done')


def stop_solve(srv, sid, j):
    """End the processes of a solve job (runner or follow-up turn), then record the stop.  Returns the new job."""
    from studio.solve import runner
    root = Path(srv.store.root)
    d = root / "solve" / sid
    _stop_popen_or_pid(srv, "solve:" + sid, j.get("pid"), ["studio.solve", sid])
    for pf in sorted((d / "logs").glob("*/pid")) if (d / "logs").is_dir() else []:  # local agents left behind
        if (pf.parent / "rc").exists():
            continue
        try:
            pid = int(pf.read_text().strip() or 0)
        except (OSError, ValueError):
            continue
        if pid and _owned(pid, [f"logs/{pf.parent.name}/pid"]) and _cwd_is(pid, d):
            compat.stop_tree(pid)
        try:
            pf.unlink()  # a stopped step never writes rc: drop its pid file so later stops cannot reach a reused pid
        except OSError:
            pass
    sc = runner.scfg(srv.store.cfg)
    if sc.get("mode") == "ssh":
        host = j.get("host") or sc.get("host")
        rd = f"{runner.rroot(sc)}/jobs/{sid}"
        _remote(host, f"cd {common.rq(rd)} 2>/dev/null || exit 0; {REMOTE_AGENTS.replace('SIG', 'TERM')}; sleep 2; "
                      f"{REMOTE_AGENTS.replace('SIG', 'KILL')}; true")
    now = common.now()

    def mark(jj):
        if jj.get("state") in ("turn_running", "turn_queued"):
            n = None
            for t in jj.get("turns") or []:
                if t.get("state") in ("running", "queued"):
                    t.update(state="stopped", finished=now, error=None)
                    n = t.get("n")
            jj["user_stopped"] = {"t": now, "turn": n}
        else:
            name = None
            for s in jj.get("steps") or []:
                if s.get("state") == "running":
                    s.update(state="stopped", finished=now, detail="已停止")
                    name = s.get("name")
            jj["user_stopped"] = {"t": now, "step": name}
        jj.update(state="stopped", error=None)
        jj.setdefault("log", []).append({"t": now, "text": "已停止", "level": "warn"})
    return runner.locked_mutate(root, sid, mark)


def stop_job(srv, jid, j):
    """End a reproduction job: its job runner, the orchestrator it started (local or on the compute server)."""
    root = Path(srv.store.root)
    _stop_popen_or_pid(srv, jid, j.get("pid"), ["jobrunner.py", jid])
    key = j.get("key")
    if key and common.safe_key(key):
        if j.get("local_pid") and _owned(j["local_pid"], ["run-one", key]):
            compat.stop_tree(j["local_pid"])
        cc = srv.store.cfg.get("compute") or {}
        host = j.get("remote_host") or cc.get("host")
        if cc.get("mode") == "ssh" and host and cc.get("launch") != "watch":
            pid = j.get("remote_pid")
            find = (f"p={int(pid)}; ps -o args= -p $p 2>/dev/null | grep -q -- 'run-one --key {key}' || exit 0"
                    if pid else f"p=$(pgrep -f -- 'run-one --key {key}' | head -1); [ -n \"$p\" ] || exit 0")
            tree = ('kd(){ for c in $(pgrep -P "$1"); do kd "$c"; done; kill -TERM "$1" 2>/dev/null; }; kd "$p"; '
                    'sleep 3; kill -KILL "$p" 2>/dev/null; true')
            _remote(host, f"{find}; {tree}")
    now = common.now()
    j = jobrunner.load_job(root, jid) or j
    name = None
    for s in j.get("steps") or []:
        if s.get("state") == "running":
            s.update(state="stopped", ended=now, detail="已停止")
            name = s.get("name")
    j.update(state="stopped", error=None, hint=None, failed_step=None, user_stopped={"t": now, "step": name}, updated=now)
    j.setdefault("log", []).append({"t": now, "text": "已停止", "level": "warn"})
    jobrunner.save_job(root, j)
    return j


def parse_hide(body: bytes):
    try:
        d = json.loads(body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise HistoryError(400, "请求体不是有效的 JSON")
    kind, ident = str((d or {}).get("kind") or ""), str((d or {}).get("id") or "")
    if kind not in ("solve", "repro") or not ID_RE.fullmatch(ident):
        raise HistoryError(400, "参数不正确")
    return kind, ident
