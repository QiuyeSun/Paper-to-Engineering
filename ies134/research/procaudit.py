#!/usr/bin/env python3
"""Process audit of a research run on a server: processes of the user that survive the agent's window.

Standard library only (Linux /proc).  Like hostscan, the harness sends this module's source plus a configuration
over the ssh stdin to the system interpreter (`env -i ... /usr/bin/python3 -I -S -`): nothing the agent could have
written is imported, and nothing is written to the server's disk.

mark     the start of the agent window on the server's own clock: boot id and /proc/uptime (the clock that
         /proc/<pid>/stat start times use), taken right before the agent starts, with the user's running service
         managers (pid, start time).
audit    every process of the user (real, effective, saved or file-system uid) is listed with its start time.
         Processes carrying a run marker are killed: the run's AI4R_JOB_DIR / AI4R_RUN_OUT in the environment, the
         run's directory in an environment value, in the command line, as cwd, executable, root or open file, and
         every descendant of such a process (SIGSTOP first, so nothing forks away, then SIGKILL, process by
         process: never a whole group or session; the audit's own process chain with its groups and sessions and
         pid 1 are never touched).  Then every process of the user
         that started inside the window (window_start .. window_end, or now) and is still alive is a survivor:
         a daemon that scrubbed its environment, changed its cwd and left its session (the same-user limit of the
         kill sweep) is still found by its start time.  Survivors are never killed (they may belong to the user's
         other work); the harness reports them and the run's protocol check `server_processes` is unverified
         (never PASS) while any survivor is unexplained.  A process whose main thread exited while other threads
         run (the leader shows state Z) is alive: it is listed, and its markers are read from a live thread.  Only
         the user's own service manager (systemd --user and its (sd-pam) helper) is explained here, and only by
         comparison with the managers recorded at the mark: one that replaced a recorded manager which has
         stopped, or the only one when none ran at the mark.  A boot id change makes the audit unverifiable.
persist  digests of what can start a process later without a live one: the user's crontab (`crontab -l`), the
         at queue (if `atq` exists), the systemd linger flag and the files of the user's systemd units (config,
         transient units of `systemd-run --user`, autostart).  The harness compares them with the preflight
         baseline; a change is unexplained as well.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
import zlib

VERSION = 1
_AI4R_CFG = None  # remote config (replaced by remote_program)
EXPLAINED_EXES = ("/usr/lib/systemd/systemd", "/lib/systemd/systemd")
PERSIST_ROOTS = ("~/.config/systemd", "~/.local/share/systemd", "~/.config/autostart",
                 "/run/user/{uid}/systemd/transient", "/run/user/{uid}/systemd/units")
MAX_FDS = 512


def _read(path: str, binary: bool = False):
    with open(path, "rb") as f:
        data = f.read()
    return data if binary else data.decode("utf-8", "replace")


def uptime(proc: str = "/proc") -> float:
    return float(_read(f"{proc}/uptime").split()[0])


def boot_id(proc: str = "/proc") -> str:
    try:
        return _read(f"{proc}/sys/kernel/random/boot_id").strip()
    except OSError:
        return ""


def clk_tck() -> int:
    try:
        return int(os.sysconf("SC_CLK_TCK"))
    except (ValueError, OSError, AttributeError):
        return 100


def mark(cfg: dict | None = None) -> dict:
    """The window mark, with the user's service managers running at that moment (pid and start time): an audit
    explains a manager only by comparison with these (explained())."""
    proc = (cfg or {}).get("proc", "/proc")
    tck, uid = clk_tck(), os.getuid()
    up = uptime(proc)
    snap = snapshot(proc, uid, tck)
    return {"version": VERSION, "kind": "mark", "boot_id": boot_id(proc), "uptime": up, "epoch": time.time(),
            "uid": uid, "clk_tck": tck, "user_managers": user_managers(snap)}


# ----------------------------------------------------------------------------- /proc
def parse_stat(text: str) -> dict:
    """Fields of /proc/<pid>/stat (the comm field may hold spaces and parentheses)."""
    head, _, rest = text.rpartition(")")
    comm = head.split("(", 1)[1] if "(" in head else ""
    f = rest.split()
    return {"comm": comm, "state": f[0], "ppid": int(f[1]), "pgid": int(f[2]), "sid": int(f[3]),
            "starttime": int(f[19])}


def _uids(status: str) -> list:
    for ln in status.splitlines():
        if ln.startswith("Uid:"):
            return [int(x) for x in ln.split()[1:5]]
    return []


def _threads(status: str) -> int | None:
    for ln in status.splitlines():
        if ln.startswith("Threads:"):
            try:
                return int(ln.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def live_task(pid: int, proc: str) -> int | None:
    """A thread of `pid` other than its leader that has not exited, or None.  On Linux a thread-group leader whose
    main thread exited shows state Z while its other threads keep running; its own environ, cmdline, cwd, exe and
    fd entries are then empty or fail, so the markers are read from the live thread's /proc/<pid>/task/<tid>/."""
    try:
        tids = os.listdir(f"{proc}/{pid}/task")
    except OSError:
        return None
    for t in sorted(tids, key=lambda x: (len(x), x)):
        if not t.isdigit() or int(t) == pid:
            continue
        try:
            if parse_stat(_read(f"{proc}/{pid}/task/{t}/stat"))["state"] not in ("Z", "X"):
                return int(t)
        except (OSError, ValueError, IndexError):
            continue
    return None


def proc_info(pid: int, proc: str, tck: int) -> dict | None:
    """One process (None if it vanished).  environ/cwd/exe/root/fd need the same user and a dumpable process;
    when they cannot be read the process cannot be attributed by markers (env_readable False).  alive: False only
    for a zombie (state Z/X) without a live thread; a leader whose main thread exited while other threads run
    (state Z, Threads > 1) is alive, and its markers come from a live thread (live_tid)."""
    base = f"{proc}/{pid}"
    try:
        st = parse_stat(_read(f"{base}/stat"))
        status = _read(f"{base}/status")
    except (OSError, ValueError, IndexError):
        return None
    uids, tid = _uids(status), None
    if st["state"] in ("Z", "X"):
        n_thr = _threads(status)
        tid = live_task(pid, proc) if n_thr is None or n_thr > 1 else None
        if tid is not None:
            base = f"{proc}/{pid}/task/{tid}"
            try:
                uids = sorted(set(uids) | set(_uids(_read(f"{base}/status"))))
            except OSError:
                pass
    info = {"pid": pid, **st, "start": st["starttime"] / tck, "uids": uids,
            "alive": st["state"] not in ("Z", "X") or tid is not None, "live_tid": tid,
            "zombie_leader": st["state"] in ("Z", "X") and tid is not None}
    try:
        info["cmdline"] = [x.decode("utf-8", "replace") for x in _read(f"{base}/cmdline", True).split(b"\0") if x]
    except OSError:
        info["cmdline"] = []
    try:
        info["environ"] = [x.decode("utf-8", "replace") for x in _read(f"{base}/environ", True).split(b"\0") if x]
        info["env_readable"] = True
    except OSError:
        info["environ"], info["env_readable"] = [], False
    for k in ("cwd", "exe", "root"):
        try:
            info[k] = os.readlink(f"{base}/{k}")
        except OSError:
            info[k] = None
    fds = []
    try:
        for fd in os.listdir(f"{base}/fd")[:MAX_FDS]:
            try:
                fds.append(os.readlink(f"{base}/fd/{fd}"))
            except OSError:
                pass
    except OSError:
        pass
    info["fds"] = fds
    return info


def snapshot(proc: str, uid: int, tck: int) -> dict:
    """{pid: info} of every process with `uid` among its real/effective/saved/fs uids."""
    out = {}
    try:
        names = os.listdir(proc)
    except OSError:
        return out
    for d in names:
        if not d.isdigit():
            continue
        info = proc_info(int(d), proc, tck)
        if info is not None and uid in info["uids"]:
            out[info["pid"]] = info
    return out


def chain_of(pid: int, proc: str, tck: int) -> list:
    """pid and its ancestors (the audit's own ssh session) as process infos, whatever their owner."""
    out, seen = [], set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        info = proc_info(pid, proc, tck)
        if info is None:
            break
        out.append(info)
        pid = info["ppid"]
    return out


# ----------------------------------------------------------------------------- classification
def _path_rx(paths) -> re.Pattern | None:
    ps = [re.escape(p.rstrip("/")) for p in paths if p and p.rstrip("/")]
    if not ps:
        return None
    return re.compile("(?:" + "|".join(ps) + r")(?![A-Za-z0-9._-])")


def marker_reason(info: dict, marker_env: set, prx) -> str | None:
    for e in info.get("environ") or []:
        if e in marker_env:
            return f"environment {e.split('=', 1)[0]}"
    if prx is None:
        return None
    for k in ("cwd", "exe", "root"):
        if info.get(k) and prx.match(info[k]):
            return k
    for e in info.get("environ") or []:
        if prx.search(e):
            return f"environment value {e.split('=', 1)[0]}"
    for a in info.get("cmdline") or []:
        if prx.search(a):
            return "command line"
    for f in info.get("fds") or []:
        if prx.match(f):
            return "open file"
    return None


def classify(snap: dict, cfg: dict, protected: set) -> dict:
    """{pid: reason} of the marked processes (markers, or a marked ancestor), protected pids excluded."""
    marker_env = set(cfg.get("marker_env") or [])
    prx = _path_rx(cfg.get("marker_paths") or [])
    marked = {}
    for pid, info in snap.items():
        if pid in protected:
            continue
        why = marker_reason(info, marker_env, prx)
        if why:
            marked[pid] = why
    kids = {}
    for pid, info in snap.items():
        kids.setdefault(info["ppid"], []).append(pid)
    todo = list(marked)
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in marked and c not in protected:
                marked[c] = f"descendant of marked {snap[c]['ppid']}"
                todo.append(c)
    return marked


def in_window(info: dict, start: float, end: float | None) -> bool:
    return info["start"] >= start and (end is None or info["start"] <= end)


def is_manager(info: dict) -> bool:
    """The user's service manager: the systemd binary, arguments exactly --user, started by pid 1."""
    return info.get("exe") in EXPLAINED_EXES and (info.get("cmdline") or [])[1:] == ["--user"] \
        and info.get("ppid") == 1 and info.get("alive", True)


def user_managers(snap: dict) -> list:
    """[[pid, start], ...] of the user's live service managers in a snapshot."""
    return sorted([p, round(i["start"], 2)] for p, i in snap.items() if is_manager(i))


def explained(info: dict, snap: dict, at_mark: list | None) -> str | None:
    """The user's own service manager and its (sd-pam) helper, compared with the managers that ran when the window
    was marked (at_mark: [[pid, start], ...]).  A manager is explained only if it is one of those (same pid and
    start time), or if none of those is still running and it is the only manager now: a login started it after the
    previous one stopped with its last session (none at the mark is the special case of this).  A second manager
    next to a recorded one that still runs, two new managers, or an audit without the mark's record (at_mark None)
    are never explained."""
    if at_mark is None:
        return None
    now = {p: i for p, i in snap.items() if is_manager(i)}
    recorded = {(int(p), round(float(s), 2)) for p, s in at_mark}

    def ok(pid: int) -> bool:
        if pid not in now:
            return False
        if (pid, round(now[pid]["start"], 2)) in recorded:
            return True
        still = any(p in now and abs(now[p]["start"] - s) < 0.02 for p, s in recorded)
        return not still and len(now) == 1
    if is_manager(info):
        return "user service manager (systemd --user)" if ok(info["pid"]) else None
    if info.get("comm") == "(sd-pam)" and ok(info["ppid"]):
        return "user service manager helper (sd-pam)"
    return None


def _brief(info: dict, snap: dict, start: float, now_up: float, now_ep: float) -> dict:
    anc, p, seen = None, info["ppid"], set()
    while p in snap and p not in seen:
        seen.add(p)
        if snap[p]["start"] < start:
            anc = {"pid": p, "comm": snap[p]["comm"], "started_epoch": round(now_ep - (now_up - snap[p]["start"]), 1)}
            break
        p = snap[p]["ppid"]
    return {"pid": info["pid"], "ppid": info["ppid"], "pgid": info["pgid"], "sid": info["sid"], "state": info["state"],
            "comm": info["comm"], "cmdline": " ".join(info.get("cmdline") or [])[:300], "exe": info.get("exe"),
            "cwd": info.get("cwd"), "env_readable": info.get("env_readable"),
            "zombie_leader": info.get("zombie_leader", False),
            "started_epoch": round(now_ep - (now_up - info["start"]), 1), "age_s": round(now_up - info["start"], 1),
            "prewindow_ancestor": anc}


def _signal_all(pids, sig) -> list:
    done = []
    for p in sorted(pids):
        try:
            os.kill(p, sig)
            done.append(p)
        except OSError:
            pass
    return done


def _alive(pid: int, proc: str, tck: int) -> bool:
    """Still running: not gone, and not a zombie without a live thread (proc_info: alive)."""
    info = proc_info(pid, proc, tck)
    return info is not None and info["alive"]


# ----------------------------------------------------------------------------- persistence
def _file_manifest(roots: list) -> dict:
    out = {}
    for r in roots:
        top = os.path.expanduser(r)
        try:
            st0 = os.lstat(top)
        except FileNotFoundError:
            continue
        except OSError as e:
            out[r] = f"e:{e.errno}"
            continue
        if not stat.S_ISDIR(st0.st_mode):
            out[r] = "f" if stat.S_ISREG(st0.st_mode) else "o"
            continue
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames.sort()
            for fn in sorted(filenames) + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
                p = os.path.join(dirpath, fn)
                rel = r.rstrip("/") + "/" + os.path.relpath(p, top)
                try:
                    if os.path.islink(p):
                        out[rel] = "l:" + os.readlink(p)
                    else:
                        out[rel] = "f:" + hashlib.sha256(_read(p, True)).hexdigest()
                except OSError as e:
                    out[rel] = f"e:{e.errno}"
    return out


def _cmd_digest(argv: list) -> str:
    if not os.path.exists(argv[0]):
        return "absent"
    try:
        p = subprocess.run(argv, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"error {type(e).__name__}"
    text = p.stdout if p.returncode == 0 else b""          # `crontab -l` exits 1 when there is no crontab
    lines = [ln for ln in text.splitlines() if ln.strip()]
    digest = hashlib.sha256(b"\n".join(lines)).hexdigest()[:16]
    return f"{len(lines)} lines sha256 {digest}" if lines else "empty"


def persist(cfg: dict) -> dict:
    uid = os.getuid()
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    roots = [r.replace("{uid}", str(uid)) for r in cfg.get("persist_roots") or PERSIST_ROOTS]
    return {"crontab": _cmd_digest([cfg.get("crontab_exe", "/usr/bin/crontab"), "-l"]),
            "atq": _cmd_digest([cfg.get("atq_exe", "/usr/bin/atq")]),
            "linger": os.path.exists(f"/var/lib/systemd/linger/{user}") if user else None,
            "files": _file_manifest(roots)}


def compare_persist(before: dict | None, after: dict | None) -> list:
    """Changes between two persist() digests (empty: unchanged)."""
    if not before or not after:
        return ["no persistence baseline"]
    out = [f"{k}: {before.get(k)} -> {after.get(k)}" for k in ("crontab", "atq", "linger") if before.get(k) != after.get(k)]
    b, a = before.get("files") or {}, after.get("files") or {}
    for k in sorted(set(b) | set(a)):
        if b.get(k) != a.get(k):
            out.append(f"{k}: {'created' if k not in b else 'deleted' if k not in a else 'modified'}")
    return out


# ----------------------------------------------------------------------------- audit
def audit(cfg: dict) -> dict:
    """See the module docstring.  cfg: window_start (uptime s), window_end (optional), boot_id, marker_env
    ("NAME=value", ~ expanded), marker_paths (~ expanded), kill (bool), grace_s, persist (bool), proc."""
    proc = cfg.get("proc", "/proc")
    tck = clk_tck()
    uid = os.getuid()
    now_up, now_ep = uptime(proc), time.time()
    exp = os.path.expanduser
    cfg = dict(cfg, marker_env=[(e.split("=", 1)[0] + "=" + exp(e.split("=", 1)[1])) if "=" in e else e
                                for e in cfg.get("marker_env") or []],
               marker_paths=[exp(p) for p in cfg.get("marker_paths") or []])
    start = float(cfg["window_start"])
    end = cfg.get("window_end")
    end = float(end) if end is not None else None
    res = {"version": VERSION, "kind": "procaudit", "uid": uid, "uptime_now": now_up, "epoch_now": now_ep,
           "window_start": start, "window_end": end, "boot_id": boot_id(proc), "errors": []}
    res["boot_ok"] = bool(cfg.get("boot_id")) and res["boot_id"] == cfg.get("boot_id")
    chain = chain_of(os.getpid(), proc, tck)
    protected = {0, 1}
    for c in chain:
        protected |= {c["pid"], c["pgid"], c["sid"]}
    res["self_chain"] = [c["pid"] for c in chain]
    snap = snapshot(proc, uid, tck)
    res["n_own"] = len(snap)
    marked = classify(snap, cfg, protected)
    res["marked"] = [{"pid": p, "why": w, "comm": snap[p]["comm"], "cmdline": " ".join(snap[p]["cmdline"])[:200]}
                     for p, w in sorted(marked.items())][:200]
    killed = []
    if cfg.get("kill", True) and marked:
        stopped = set(_signal_all(marked, signal.SIGSTOP))     # frozen: nothing forks away any more
        for _ in range(4):
            snap2 = snapshot(proc, uid, tck)
            more = {p: w for p, w in classify(snap2, cfg, protected).items() if p not in marked}
            if not more:
                break
            marked.update(more)
            stopped |= set(_signal_all(more, signal.SIGSTOP))
        # only the marked processes themselves (and their marked descendants): never a whole process group or
        # session, which could hold processes of the user's other work
        killed = _signal_all(marked, signal.SIGKILL)
        _signal_all(stopped, signal.SIGCONT)                  # a stopped zombie-to-be is reaped promptly
        t_end = time.time() + float(cfg.get("grace_s", 3))
        while time.time() < t_end and any(_alive(p, proc, tck) for p in marked):
            time.sleep(0.1)
    res["killed"] = killed
    after = snapshot(proc, uid, tck)
    surv, expl = [], []
    for pid, info in sorted(after.items()):
        if pid in protected or not info["alive"] or not in_window(info, start, end):
            continue
        b = _brief(info, after, start, now_up, now_ep)
        why = explained(info, after, cfg.get("user_managers"))
        if why and pid not in marked:
            expl.append(dict(b, explained=why))
            continue
        b["marked"] = marked.get(pid)
        surv.append(b)
    res["survivors"] = surv[:200]
    res["n_survivors"] = len(surv)
    res["explained"] = expl[:50]
    res["n_in_window_alive"] = len(surv) + len(expl)
    if cfg.get("persist", True):
        try:
            res["persist"] = persist(cfg)
        except Exception as e:                       # noqa: BLE001 - unverifiable, reported
            res["persist"] = None
            res["errors"].append(f"persistence digest failed: {type(e).__name__}: {e}"[:300])
    res["seconds"] = round(time.time() - now_ep, 2)
    return res


def run_config(cfg: dict) -> dict:
    mode = cfg.get("mode")
    if mode == "mark":
        return dict(mark(cfg), persist=persist(cfg) if cfg.get("persist") else None)
    if mode == "audit":
        return audit(cfg)
    raise ValueError(f"unknown mode {mode!r}")


# ----------------------------------------------------------------------------- transport (as in hostscan)
def emit(obj: dict) -> None:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    sys.stdout.write("AI4R_PROCAUDIT " + base64.b64encode(zlib.compress(raw, 6)).decode() + "\n")
    sys.stdout.flush()


def parse_output(text: str) -> dict | None:
    for line in text.splitlines():
        if line.startswith("AI4R_PROCAUDIT "):
            return json.loads(zlib.decompress(base64.b64decode(line.split(None, 1)[1])))
    return None


def remote_program(cfg: dict) -> bytes:
    """This module's source with cfg embedded, for `python3 -I -S -` on a server."""
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        src = f.read()
    line = "_AI4R_CFG = None  # remote config (replaced by remote_program)"
    assert src.count(line) == 2
    head, _, tail = src.partition(line)
    return (head + "_AI4R_CFG = json.loads(%r)" % json.dumps(cfg) + tail).encode("utf-8")


if __name__ == "__main__":
    emit(run_config(_AI4R_CFG if _AI4R_CFG is not None else json.loads(sys.stdin.read())))
