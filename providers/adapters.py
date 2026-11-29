"""Runner-agnostic agent adapters: one AgentTask in, one AgentResult out, whatever CLI does the work.

Backends
  codex     Codex CLI `codex exec` (OpenAI; any vendor with a Responses endpoint via [model_providers.<id>])
  claude    Claude Code `claude -p` (Anthropic; Anthropic-compatible vendors via ANTHROPIC_BASE_URL)
  opencode  opencode `opencode run` (optional; any OpenAI-compatible vendor)
  mock      providers/mock_agent.py, a deterministic stand-in used by the unit tests (no network)

Write confinement.  The task's `workdir` (a research run's candidate/) is the only directory the agent should
write.  codex: an OS sandbox profile (a read allow-list when task.extra['read_roots'] is given, else extending
`:workspace`), with network on (ssh to the servers), /tmp and the system temp directories (/var/tmp,
/private/var/tmp, /dev/shm) denied and the protocol zone (task.extra['deny_paths']: the run's contract/logs/report
and the holdout files) denied for reading and writing; TMPDIR points into workdir.  claude: permission mode dontAsk plus its bash sandbox with
no network exception; it reaches the servers through the harness's file-queue broker (tools/srv.py with
AI4R_SRV_MODE=broker, see ies134/research/servers.py), because its sandbox proxy cannot carry ssh.  opencode
has no OS sandbox.  In every case the harness re-checks the write scope after the run
(ies134.research.contract); the backend's own sandbox is a first line, not the proof.

Process control.  The agent runs in its own process group (POSIX session / Windows process group).  The group and
its whole descendant tree are killed on timeout, on any exception in the harness, on SIGINT/SIGTERM/SIGHUP to the
harness, and at interpreter exit (atexit), so an agent never outlives its supervisor.  Processes that left the
tree (a command backgrounded in its own session and reparented to init) are found by a run mark in their
environment (AI4R_AGENT_RUN_MARK, a random value per session; the name avoids KEY/SECRET/TOKEN, which Codex strips
from command environments) or, if they were started during the session, by a cwd inside the workdir; they are
killed whenever the session ends, also after a normal exit.

Transient provider errors.  A session that fails because the provider could not serve it ("Selected model is at
capacity", overloaded, HTTP 429 without a usage-limit message, 5xx, provider-side timeouts and dropped streams)
gets status `transient`.  Only the agent CLI's structured provider error events count (`turn.failed` / `error`
events, AgentResult.events["errors"]), never stderr or the agent's last message, where a test log or a command
output ('timed out after 500 s', 'Connection refused', '429 rows') would look the same.  Retrying is opt-in:
task.extra 'transient_retries' (0..TRANSIENT_MAX_RETRIES, default TRANSIENT_DEFAULT_RETRIES = 0) retries with
backoff ('transient_backoff_s') in the same workdir, within the task's own time budget (each retry gets the time
left; no retry when under TRANSIENT_MIN_ATTEMPT_S would remain).  A caller enables it only where a restart from the
partial workdir is harmless (paperflow.read.run); the research harness keeps one attempt per session, so its
statuses (CRASH, BUDGET_STOP) are unchanged.  Quota and usage-limit errors keep status `quota` and are never
retried; a harness timeout is never retried.  Retry logs are `<label>.attemptN.*`; the result then lists every
attempt and sums wall time and usage.

Keys are passed to the child process through environment variables only; argv and logs never contain them.
"""
from __future__ import annotations

import atexit
import dataclasses
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .registry import Registry, load_registry

USAGE_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")


@dataclass
class AgentTask:
    prompt: str
    workdir: Path                  # only writable directory (candidate/)
    log_dir: Path                  # harness-owned, outside workdir
    model: str
    provider: str = "openai"
    reasoning_effort: str | None = None
    timeout_s: float = 1200.0
    network: bool = True           # the agent drives the servers over ssh
    label: str = "agent"
    extra: dict = field(default_factory=dict)   # backend-specific options (mock script, codex flags, ...)


@dataclass
class AgentResult:
    backend: str
    provider: str
    model: str
    status: str                    # ok | timeout | error | unavailable | quota | transient | interrupted
    exit_code: int | None
    wall_s: float
    usage: dict = field(default_factory=dict)
    quota: dict = field(default_factory=dict)
    last_message: str = ""
    session_id: str | None = None
    argv: list = field(default_factory=list)
    env_set: list = field(default_factory=list)      # names only
    logs: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)       # counts: commands, file changes, errors
    error: str | None = None
    attempts: list = field(default_factory=list)     # one summary per attempt when a transient error was retried

    def to_dict(self) -> dict:
        return asdict(self)


# ----------------------------------------------------------------------------- process helpers
_ACTIVE: set = set()                   # agent process groups started by this interpreter
_ACTIVE_LOCK = threading.Lock()
_MARKS: dict = {}                      # proc -> (run mark, workdir, start time, sandbox signature or None)
MARK_VAR = "AI4R_AGENT_RUN_MARK"
QUOTA_PATTERNS = re.compile(r"usage limit|rate[ _-]?limit(ed)? exceeded|quota|insufficient_quota|too many requests|"
                            r"you've hit your|exceeded your current", re.I)
# provider could not serve the request now (checked after QUOTA_PATTERNS: a usage limit is never transient)
# (no bare status numbers: '429 rows', '504 iterations'; a code counts only after 'status', 'HTTP' or 'error')
TRANSIENT_PATTERNS = re.compile(r"at capacity|overloaded|temporarily unavailable|server[_ ]error|internal server error|"
                                r"bad gateway|service unavailable|gateway time-?out|"
                                r"(?:status|http|error|code)\W{0,3}(?:429|500|502|503|504|529)\b|"
                                r"rate[ _-]?limit|timed out|time-?out|stream disconnected|stream error|"
                                r"connection (?:reset|refused|closed|aborted|error)|error sending request|econnreset|"
                                r"etimedout|eai_again|network error|reconnecting", re.I)
TRANSIENT_MAX_RETRIES = 3
TRANSIENT_DEFAULT_RETRIES = 0          # opt-in: task.extra transient_retries
TRANSIENT_BACKOFF_S = (10.0, 30.0, 90.0)
TRANSIENT_MIN_ATTEMPT_S = 60.0
_sleep = time.sleep                    # patched by the tests


def transient_error(texts) -> str | None:
    """The first provider-side transient error among texts (event errors, stderr tail), or None; quota and
    usage-limit messages are not transient."""
    for t in texts:
        t = str(t or "")
        if QUOTA_PATTERNS.search(t):
            return None
        m = TRANSIENT_PATTERNS.search(t)
        if m:
            return m.group(0)
    return None


class AgentInterrupted(Exception):
    """The harness received SIGINT/SIGTERM/SIGHUP while an agent was running (the agent has been killed)."""

    def __init__(self, signum: int):
        super().__init__(f"interrupted by signal {signum}")
        self.signum = signum


def _kill_all_active() -> None:
    with _ACTIVE_LOCK:
        procs = list(_ACTIVE)
    for proc in procs:
        if proc.poll() is None:
            kill_tree(proc)


atexit.register(_kill_all_active)


def popen_group(argv, **kw) -> subprocess.Popen:
    if os.name == "nt":
        return subprocess.Popen(argv, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **kw)
    return subprocess.Popen(argv, start_new_session=True, **kw)


def _ps_table() -> list:
    """[(pid, ppid, pgid)] of all processes (POSIX `ps`)."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid="], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace").stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and all(x.lstrip("-").isdigit() for x in parts):
            rows.append(tuple(int(x) for x in parts))
    return rows


def descendants(pid: int, table: list | None = None) -> set:
    """All descendant pids of pid (by parent links), whatever process group or session they are in."""
    table = _ps_table() if table is None else table
    kids = {}
    for p, pp, _ in table:
        kids.setdefault(pp, []).append(p)
    out, todo = set(), [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in out:
                out.add(c)
                todo.append(c)
    return out


def _etime_s(txt: str) -> float | None:
    """`ps -o etime` ([[dd-]hh:]mm:ss) -> seconds."""
    try:
        days, _, rest = txt.strip().rpartition("-")
        parts = [int(x) for x in rest.split(":")]
        while len(parts) < 3:
            parts.insert(0, 0)
        return (int(days) if days else 0) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]
    except ValueError:
        return None


def marked_processes(mark: str | None, workdir: Path | None = None, started_within_s: float | None = None) -> set:
    """Own processes (other than this interpreter) that carry MARK_VAR=mark in their environment, or whose cwd is
    inside workdir and that started within the last started_within_s seconds (a command that scrubbed its
    environment).  Linux: /proc; macOS/BSD: `ps -E` and `lsof -d cwd`.  Best effort: errors give an empty set."""
    me, uid = os.getpid(), os.getuid() if hasattr(os, "getuid") else None
    out = set()
    if os.name != "posix" or (not mark and workdir is None):
        return out
    want = f"{MARK_VAR}={mark}".encode() if mark else None
    root = str(Path(workdir).resolve()) if workdir is not None else None
    young = None
    if root and started_within_s is not None:
        try:
            ps = subprocess.run(["ps", "-A", "-o", "pid=,etime="], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace").stdout
            young = {int(a): _etime_s(b) for a, b in (ln.split(None, 1) for ln in ps.splitlines() if ln.strip())}
            young = {p for p, t in young.items() if t is not None and t <= started_within_s + 5}
        except (OSError, subprocess.TimeoutExpired, ValueError):
            young = set()
    if os.path.isdir("/proc/self"):
        for d in os.listdir("/proc"):
            if not d.isdigit() or int(d) == me:
                continue
            try:
                if uid is not None and os.stat(f"/proc/{d}").st_uid != uid:
                    continue
                if want:
                    with open(f"/proc/{d}/environ", "rb") as f:
                        if want in f.read().split(b"\0"):
                            out.add(int(d))
                            continue
                if root and young is not None and int(d) in young:
                    c = os.readlink(f"/proc/{d}/cwd")
                    if c == root or c.startswith(root + "/"):
                        out.add(int(d))
            except OSError:
                continue
        return out
    try:
        if want:
            ps = subprocess.run(["ps", "-A", "-E", "-ww", "-o", "pid=,command="], capture_output=True,
                                timeout=10).stdout
            for ln in ps.splitlines():
                f = ln.split()
                if f and f[0].isdigit() and want in f[1:]:
                    out.add(int(f[0]))
        if root and young and shutil.which("lsof"):
            ls = subprocess.run(["lsof", "-nP", "-a", "-d", "cwd", "-u", str(uid), "-Fpn"], capture_output=True,
                                text=True, timeout=15, encoding="utf-8", errors="replace").stdout
            pid = None
            for ln in ls.splitlines():
                if ln.startswith("p"):
                    pid = int(ln[1:]) if ln[1:].isdigit() else None
                elif ln.startswith("n") and pid in young:
                    c = ln[1:]
                    if c == root or c.startswith(root + "/"):
                        out.add(pid)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return out - {me}


SANDBOX_FILTER_PATH = 1                  # libsandbox: sandbox_check(pid, operation, SANDBOX_FILTER_PATH, path)


def sandboxed_session_processes(deny_probe: str, write_probe: str, started_within_s: float) -> set | None:
    """macOS: own processes started within the last started_within_s seconds that run under THIS session's Codex
    sandbox profile: reading deny_probe (an existing directory of the run's protocol zone) is denied to them and
    writing write_probe (the candidate directory) is allowed (sandbox_check, libsandbox; it reports a path that does
    not exist as denied, so both must exist).  This identifies the agent's
    leftovers even when they scrubbed their environment, left the workdir and left their session; other
    sandboxed programs (app sandboxes, browser helpers) cannot write the candidate and are never matched.  None
    where the check is not available (not macOS)."""
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        f = ctypes.CDLL("/usr/lib/libSystem.B.dylib").sandbox_check
        f.restype, f.argtypes = ctypes.c_int, [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        ps = subprocess.run(["ps", "-A", "-o", "pid=,uid=,etime="], capture_output=True, text=True,
                            timeout=10, encoding="utf-8", errors="replace").stdout
    except (OSError, AttributeError, subprocess.TimeoutExpired):
        return None
    me, uid, out = os.getpid(), os.getuid(), set()
    for ln in ps.splitlines():
        parts = ln.split()
        if len(parts) != 3 or not parts[0].isdigit() or parts[1] != str(uid):
            continue
        pid, age = int(parts[0]), _etime_s(parts[2])
        if pid == me or age is None or age > started_within_s + 5:
            continue
        try:
            if f(pid, None, 0) != 1:                             # not sandboxed at all
                continue
            denied = f(pid, b"file-read-data", SANDBOX_FILTER_PATH, ctypes.c_char_p(deny_probe.encode())) == 1
            writes = f(pid, b"file-write-data", SANDBOX_FILTER_PATH, ctypes.c_char_p(write_probe.encode())) == 0
        except (OSError, ValueError):
            continue
        if denied and writes:
            out.add(pid)
    return out


def _sweep_marked(proc) -> set:
    """Kill the processes of an agent session that left its process tree (see marked_processes), and on macOS
    every process still running under the session's own Codex sandbox profile (sandboxed_session_processes)."""
    info = _MARKS.get(proc)
    if not info or os.name == "nt":
        return set()
    mark, workdir, t0, sig = (tuple(info) + (None,))[:4]
    found = marked_processes(mark, workdir, time.time() - t0)
    if sig:
        found |= sandboxed_session_processes(sig[0], sig[1], time.time() - t0) or set()
    harness_pg = os.getpgrp()
    for p in found:
        try:
            os.kill(p, signal.SIGSTOP)
        except (ProcessLookupError, PermissionError):
            pass
    for p in found:
        try:
            g = os.getpgid(p)
            if g > 1 and g != harness_pg:
                os.killpg(g, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.kill(p, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    return found


def kill_tree(proc: subprocess.Popen) -> int | None:
    """Terminate the agent and every process it started; returns the exit code or None.

    POSIX: the agent's own process group is not enough, because CLIs such as Codex run each shell command in a new
    process group or session (seen with codex 0.164: `sleep` survived as an orphan of init).  The descendant tree is
    therefore frozen with SIGSTOP (so it cannot fork further), re-scanned until stable, then the group and every
    descendant (and its own group) get SIGKILL.  Windows: taskkill /T kills the tree.
    """
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        try:
            return proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            return None
    tree = {proc.pid}
    for _ in range(4):                                   # freeze the tree, re-scan until no new descendant
        table = _ps_table()
        new = (descendants(proc.pid, table) | set().union(*(descendants(p, table) for p in tree))) - tree
        for p in new | tree:
            try:
                os.kill(p, signal.SIGSTOP)
            except (ProcessLookupError, PermissionError):
                pass
        if not new:
            break
        tree |= new
    groups = {proc.pid}
    for p, _, g in _ps_table():
        if p in tree and g > 1:
            groups.add(g)
    groups.discard(os.getpgrp())                         # never the harness's own group
    for g in groups:
        try:
            os.killpg(g, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for p in tree:
        try:
            os.kill(p, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    _sweep_marked(proc)
    try:
        return proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        return None


def tool_version(exe: str, args=("--version",)) -> str | None:
    path = shutil.which(exe)
    if not path:
        return None
    try:
        p = subprocess.run([path, *args], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        return (p.stdout or p.stderr).strip().splitlines()[0] if (p.stdout or p.stderr).strip() else path
    except (OSError, subprocess.TimeoutExpired):
        return path


def tmp_env(workdir: Path) -> dict:
    """Temp files inside the workdir: TMPDIR, plus TMPPREFIX because zsh writes here-documents to /tmp/zsh*,
    which the sandbox denies (seen in the 2026-10-25 dry run)."""
    tmp = Path(workdir) / ".tmp"
    tmp.mkdir(exist_ok=True)
    return {"TMPDIR": str(tmp), "TMPPREFIX": str(tmp / "zsh")}


def json_lines(text: str):
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def sum_usage(parts: list) -> dict:
    out = {}
    for u in parts:
        for k in USAGE_KEYS:
            if isinstance(u.get(k), (int, float)):
                out[k] = out.get(k, 0) + u[k]
    if out and "total_tokens" not in out:
        out["total_tokens"] = out.get("input_tokens", 0) + out.get("output_tokens", 0)
    return out


# ----------------------------------------------------------------------------- base
class AgentBackend:
    name = "base"
    exe = ""
    env_remove: tuple = ()

    def __init__(self, registry: Registry | None = None, exe: str | None = None):
        self.registry = registry
        if exe:
            self.exe = exe

    @property
    def reg(self) -> Registry:
        if self.registry is None:
            self.registry = load_registry()
        return self.registry

    def available(self) -> tuple[bool, str]:
        v = tool_version(self.exe)
        return (v is not None, v or f"{self.exe} not on PATH")

    def command(self, task: AgentTask) -> tuple[list, dict, str]:
        """(argv, environment additions, stdin text)."""
        raise NotImplementedError

    def parse(self, task: AgentTask, stdout: str, stderr: str) -> dict:
        return {}

    def sandbox_signature(self, task: AgentTask):
        """(a path the session's sandbox denies reading, a path it allows writing) or None (no OS sandbox profile
        that identifies the session's processes)."""
        return None

    def run(self, task: AgentTask) -> AgentResult:
        """One session; with task.extra transient_retries > 0 a transient provider error is retried with backoff
        (module docstring); by default there is one attempt."""
        try:
            retries = max(0, min(int(task.extra.get("transient_retries", TRANSIENT_DEFAULT_RETRIES)),
                                 TRANSIENT_MAX_RETRIES))
        except (TypeError, ValueError):
            retries = TRANSIENT_DEFAULT_RETRIES
        backoff = [float(x) for x in (task.extra.get("transient_backoff_s") or TRANSIENT_BACKOFF_S)] or [0.0]
        t0 = time.monotonic()
        attempts, results = [], []
        t = task
        while True:
            res = self._run_once(t)
            results.append(res)
            attempts.append({"attempt": len(attempts) + 1, "label": t.label, "status": res.status,
                             "exit_code": res.exit_code, "wall_s": res.wall_s, "session_id": res.session_id,
                             "usage": res.usage, "error": res.error, "logs": res.logs})
            if res.status != "transient" or len(attempts) > retries:
                break
            wait = backoff[min(len(attempts) - 1, len(backoff) - 1)]
            left = float(task.timeout_s) - (time.monotonic() - t0) - wait
            if left < min(TRANSIENT_MIN_ATTEMPT_S, 0.5 * float(task.timeout_s)):
                attempts[-1]["retry"] = f"not retried: {max(left, 0):.0f} s of the time budget would remain"
                break
            attempts[-1]["retry"] = f"retried after {wait:g} s"
            _sleep(wait)
            t = dataclasses.replace(task, label=f"{task.label}.attempt{len(attempts) + 1}", timeout_s=left,
                                    extra=dict(task.extra, _attempt=len(attempts) + 1))
        if len(results) > 1:
            res.attempts = attempts
            res.wall_s = round(time.monotonic() - t0, 3)
            res.usage = sum_usage([r.usage or {} for r in results]) | {"source": "sum over attempts"} \
                if any(r.usage for r in results) else {}
            res.events = dict(res.events or {}, transient_retries=len(results) - 1)
        return res

    def _run_once(self, task: AgentTask) -> AgentResult:
        task.workdir, task.log_dir = Path(task.workdir).resolve(), Path(task.log_dir).resolve()
        task.log_dir.mkdir(parents=True, exist_ok=True)
        ok, why = self.available()
        res = AgentResult(self.name, task.provider, task.model, "unavailable", None, 0.0)
        if not ok:
            res.error = why
            return res
        try:
            argv, env_add, stdin_text = self.command(task)
        except (KeyError, ValueError) as e:
            res.status, res.error = "error", f"cannot build command: {e}"
            return res
        env = dict(os.environ)
        for k in self.env_remove:
            env.pop(k, None)
        env.update(env_add)
        extra_env = {str(k): str(v) for k, v in (task.extra.get("env") or {}).items()}
        if task.network and task.extra.get("server_route") == "broker":
            extra_env["AI4R_SRV_MODE"] = "broker"
        env.update(extra_env)
        mark = os.urandom(16).hex()
        env[MARK_VAR] = mark
        out, err = task.log_dir / f"{task.label}.stdout.jsonl", task.log_dir / f"{task.label}.stderr.txt"
        res.argv, res.env_set = list(argv), sorted(set(env_add) | set(extra_env))
        res.logs = {"stdout": out.name, "stderr": err.name}
        t0 = time.monotonic()
        status, rc = "ok", None
        interrupted = None
        swept = set()
        with open(out, "wb") as fo, open(err, "wb") as fe:
            proc = popen_group(argv, cwd=str(task.workdir), env=env, stdin=subprocess.PIPE, stdout=fo, stderr=fe)
            with _ACTIVE_LOCK:
                _ACTIVE.add(proc)
                _MARKS[proc] = (mark, task.workdir, time.time(), self.sandbox_signature(task))
            old = self._install_signal_handlers(proc)
            try:
                proc.communicate(stdin_text.encode("utf-8"), timeout=task.timeout_s)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                status, rc = "timeout", kill_tree(proc)
            except AgentInterrupted as e:
                status, rc, interrupted = "interrupted", kill_tree(proc), e
            except BaseException:
                kill_tree(proc)
                raise
            finally:
                if proc.poll() is None:
                    kill_tree(proc)
                swept = _sweep_marked(proc)             # also after a normal exit: detached leftovers
                self._restore_signal_handlers(old)
                with _ACTIVE_LOCK:
                    _ACTIVE.discard(proc)
                    _MARKS.pop(proc, None)
        res.wall_s = round(time.monotonic() - t0, 3)
        res.exit_code = rc
        if status == "ok" and rc != 0:
            status = "error"
        res.status = status
        parsed = self.parse(task, out.read_text(encoding="utf-8", errors="replace"),
                            err.read_text(encoding="utf-8", errors="replace"))
        for k, v in parsed.items():
            setattr(res, k, v)
        if swept:
            res.events = dict(res.events or {}, leftover_processes_killed=len(swept))
        sig = self.sandbox_signature(task)
        if sig and os.name != "nt":                     # anything of the session still alive after the sweep
            left = (marked_processes(mark, task.workdir, res.wall_s + 5) |
                    (sandboxed_session_processes(sig[0], sig[1], res.wall_s + 5) or set()))
            if left:
                res.events = dict(res.events or {}, leftover_processes_alive=sorted(left)[:50])
        if status == "error" and not res.error:
            tail = err.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
            res.error = " | ".join(tail)[:500] or f"exit code {rc}"
        if status == "error" and self._quota_hit(res, err):
            res.status = "quota"
            res.error = (res.error or "") + " [provider usage limit / quota reached]"
        elif status == "error":
            hit = self._transient_hit(res, err)
            if hit:
                res.status = "transient"
                res.error = (res.error or "") + f" [transient provider error: {hit!r}]"
        if interrupted is not None:
            res.error = str(interrupted)
        return res

    @staticmethod
    def _transient_hit(res: "AgentResult", err_path: Path) -> str | None:
        """Only the structured provider error events (turn.failed / error) of the agent CLI, never stderr or the
        last message (a command's or a test's output there would look the same)."""
        return transient_error(list((res.events or {}).get("errors") or []))

    @staticmethod
    def _quota_hit(res: "AgentResult", err_path: Path) -> bool:
        texts = list((res.events or {}).get("errors") or [])
        texts.append(err_path.read_text(encoding="utf-8", errors="replace")[-4000:])
        return any(QUOTA_PATTERNS.search(t or "") for t in texts)

    @staticmethod
    def _install_signal_handlers(proc) -> dict:
        """SIGINT/SIGTERM/SIGHUP kill the agent's group, then raise AgentInterrupted in the harness (main
        thread only; elsewhere the try/finally and atexit hooks still apply)."""
        if threading.current_thread() is not threading.main_thread():
            return {}

        def handler(signum, frame):
            kill_tree(proc)
            raise AgentInterrupted(signum)

        old = {}
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    old[sig] = signal.signal(sig, handler)
                except (ValueError, OSError):
                    pass
        return old

    @staticmethod
    def _restore_signal_handlers(old: dict) -> None:
        for sig, h in old.items():
            try:
                signal.signal(sig, h)
            except (ValueError, OSError):
                pass


# ----------------------------------------------------------------------------- codex
class CodexBackend(AgentBackend):
    """`codex exec --json`, prompt on stdin, workdir as the workspace root.

    Sandbox: a permission profile `ai4r_candidate` passed with -c (network on, /tmp and the system temp
    directories denied; see profile());
    --sandbox is NOT passed because it would switch Codex back to the legacy sandbox settings.  The user's
    config.toml is ignored by default (`ignore_user_config`) so the run does not inherit full-access defaults,
    plugins or notification hooks; ChatGPT-plan auth still comes from CODEX_HOME.

    task.extra['deny_paths'] (absolute paths) are denied for reading and writing inside the sandbox: the
    harness passes the run's protocol zone (contract/, logs/, report/), the holdout files and other agents'
    session stores.  task.extra['read_roots'] switches to the read allow-list (no `:workspace` base): only
    `:minimal`, the workspace and those roots are readable, so the read scope is enumerable and preflight can
    leak-scan all of it.  Verified with `codex sandbox` on 0.164: a path entry "deny" blocks both `cat` and writes;
    under the allow-list the home directory, /tmp and every unlisted path are unreadable while python, ssh and git
    work from the listed roots.

    Other vendors: provider != openai adds `model_provider=<p>` and a [model_providers.<p>] table built from
    the registry's openai-responses endpoint, with env_key = the key variable that is actually set (else the
    provider's first key variable).
    """
    name, exe = "codex", "codex"
    PROFILE = "ai4r_candidate"

    @staticmethod
    def _path_entry(d, mode: str) -> str:
        d = str(d)
        if '"' in d or "\n" in d or "\\" in d:
            raise ValueError(f"unsupported sandbox path {d!r}")
        return f'"{d}"="{mode}"'

    # world-writable system temp directories outside :slash_tmp.  `:minimal` makes /private/var/tmp readable AND
    # writable on macOS (review round 4, confirmed with `codex sandbox`): a place outside the leak scan and the write
    # scope.  Denied explicitly (where they exist); the preflight probe checks them (secrecy.codex_probe).
    SYSTEM_TMP = ("/var/tmp", "/private/var/tmp", "/dev/shm")

    @classmethod
    def system_tmp(cls) -> list:
        return [d for d in cls.SYSTEM_TMP if os.path.isdir(d)]

    def profile(self, task) -> str:
        """The permission profile (a TOML inline table).  read_policy 'allowlist' (extra['read_roots'] given): no
        `:workspace` base, so nothing is readable except `:minimal` (platform system files), the workspace
        (write) and the read roots; 'workspace' (no read roots): the old profile, everything readable except the
        deny paths.  /tmp, the other system temp directories (/var/tmp, /private/var/tmp, /dev/shm) and
        extra['deny_paths'] are denied in both."""
        x = task.extra
        net = "true" if task.network else "false"
        fs = ['":slash_tmp"="deny"']
        roots = x.get("read_roots")
        if roots is not None:
            fs = ['":minimal"="read"', '":workspace_roots"="write"'] + fs
            fs += [self._path_entry(r, "read") for r in roots]
        fs += [self._path_entry(d, "deny") for d in dict.fromkeys(self.system_tmp() + list(x.get("deny_paths") or []))]
        base = "" if roots is not None else 'extends=":workspace", '
        return "{%snetwork={enabled=%s}, filesystem={%s}}" % (base, net, ", ".join(fs))

    def sandbox_signature(self, task):
        """A directory of the run's protocol zone (denied: logs/, else the first deny path) and the workspace
        (writable): only processes under this session's profile are denied the first and allowed the second."""
        deny = [str(d) for d in task.extra.get("deny_paths") or []]
        if not deny:
            return None
        d = next((x for x in deny if x.rstrip("/").endswith("/logs")), deny[0])
        return (d, str(Path(task.workdir)))      # existing paths: sandbox_check reports any missing path as denied

    def sandbox_argv(self, task) -> list:
        """`codex sandbox` with exactly the session's permission profile (preflight probe, see
        ies134.research.secrecy.codex_probe); the probed command follows."""
        return [shutil.which(self.exe) or self.exe, "sandbox", "-C", str(task.workdir),
                "-c", f"permissions.{self.PROFILE}={self.profile(task)}", "-P", self.PROFILE, "--"]

    def command(self, task):
        x = task.extra
        argv = [shutil.which(self.exe) or self.exe, "exec", "--json", "--skip-git-repo-check",
                "-C", str(task.workdir), "-m", task.model,
                "-o", str(task.log_dir / f"{task.label}.last_message.txt")]
        if x.get("ignore_user_config", True):
            argv.append("--ignore-user-config")
        cfg = {"approval_policy": '"never"',
               "default_permissions": f'"{self.PROFILE}"',
               f"permissions.{self.PROFILE}": self.profile(task)}
        if task.reasoning_effort:
            cfg["model_reasoning_effort"] = f'"{task.reasoning_effort}"'
        if task.provider != "openai":
            ep = self.reg.endpoint(task.provider, "openai-responses")
            key_var = self.reg.key_env_set(task.provider) or self.reg.provider(task.provider)["key_env"][0]
            cfg["model_provider"] = f'"{task.provider}"'
            cfg[f"model_providers.{task.provider}"] = (
                f'{{name="{task.provider}", base_url="{ep.base_url}", env_key="{key_var}", wire_api="responses"}}')
            ctx = self.reg.models(task.provider).get(task.model, {}).get("context")
            if ctx:
                cfg["model_context_window"] = str(int(ctx))
        cfg.update(x.get("config", {}))
        for k, v in cfg.items():
            argv += ["-c", f"{k}={v}"]
        argv.append("-")
        return argv, tmp_env(task.workdir), task.prompt

    @staticmethod
    def rollout_file(thread_id: str, codex_home: Path | None = None) -> Path | None:
        home = codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        hits = glob.glob(str(home / "sessions" / "*" / "*" / "*" / f"rollout-*{thread_id}.jsonl"))
        return Path(sorted(hits)[-1]) if hits else None

    @staticmethod
    def parse_rollout(text: str) -> tuple[dict, dict]:
        """(total token usage, plan rate-limit telemetry) from the token_count events of a session rollout."""
        usage, pct = {}, []
        window = plan = None
        for ev in json_lines(text):
            p = ev.get("payload") or {}
            if p.get("type") != "token_count":
                continue
            info = p.get("info") or {}
            if info.get("total_token_usage"):
                usage = dict(info["total_token_usage"])
            prim = ((p.get("rate_limits") or {}).get("primary") or {})
            if isinstance(prim.get("used_percent"), (int, float)):
                pct.append(prim["used_percent"])
                window = prim.get("window_minutes", window)
            plan = (p.get("rate_limits") or {}).get("plan_type", plan)
        quota = {}
        if pct:
            quota = {"rate_limit_used_percent_first": pct[0], "rate_limit_used_percent_last": pct[-1],
                     "rate_limit_window_minutes": window, "plan_type": plan,
                     "note": "Codex plan rate-limit window usage reported in the session's token_count events"}
        return usage, quota

    def parse(self, task, stdout, stderr):
        thread, turns, n_cmd, n_fail, files, errors = None, [], 0, 0, set(), []
        for ev in json_lines(stdout):
            t = ev.get("type", "")
            if t == "thread.started":
                thread = ev.get("thread_id")
            elif t == "turn.completed" and isinstance(ev.get("usage"), dict):
                turns.append(ev["usage"])
            elif t in ("turn.failed", "error"):
                errors.append(str(ev.get("error") or ev.get("message"))[:300])
            elif t == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "command_execution":
                    n_cmd += 1
                    n_fail += int(item.get("exit_code") not in (0, None))
                elif item.get("type") == "file_change":
                    files.update(c.get("path", "") for c in item.get("changes", []))
        usage = sum_usage(turns)
        if usage:
            usage["source"] = "codex --json turn.completed"
        quota = {}
        rf = self.rollout_file(thread) if thread else None
        if rf:
            r_usage, quota = self.parse_rollout(rf.read_text(encoding="utf-8", errors="replace"))
            if r_usage and not usage:
                usage = r_usage | {"source": "codex session rollout"}
            elif r_usage:
                usage["rollout_total"] = r_usage
        if not usage:  # plain-text fallback: "tokens used: 12,345"
            m = re.findall(r"tokens used:?\s*([\d,]+)", stdout + "\n" + stderr, re.I)
            if m:
                usage = {"total_tokens": int(m[-1].replace(",", "")), "source": "codex text output"}
        lm = task.log_dir / f"{task.label}.last_message.txt"
        out = {"usage": usage, "quota": quota, "session_id": thread,
               "last_message": lm.read_text(encoding="utf-8", errors="replace") if lm.exists() else "",
               "events": {"commands": n_cmd, "commands_nonzero_exit": n_fail,
                          "file_changes": sorted(f for f in files if f), "errors": errors}}
        if rf:
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            try:
                rel = "<CODEX_HOME>/" + rf.relative_to(home).as_posix()
            except ValueError:
                rel = rf.name
            out["logs"] = {"stdout": f"{task.label}.stdout.jsonl", "stderr": f"{task.label}.stderr.txt",
                           "last_message": lm.name, "codex_rollout": rel}
        return out


# ----------------------------------------------------------------------------- claude code
class ClaudeCodeBackend(AgentBackend):
    """`claude -p --output-format json`, prompt on stdin, cwd = workdir.

    Vendor routing: provider != anthropic sets ANTHROPIC_BASE_URL to the registry's anthropic endpoint,
    ANTHROPIC_AUTH_TOKEN to the vendor key, and pins every model alias to task.model.  Anthropic does not
    support routing Claude Code to non-Claude models; treat such runs as unsupported-by-vendor and qualify them
    first.

    Servers: Claude Code's bash sandbox routes network traffic through a proxy that cannot carry ssh, and an
    exclusion for `python3 tools/srv.py` would also unsandbox arbitrary Python.  Server tasks therefore use the
    harness broker: task.extra['server_route'] = 'broker' (the default for this backend) sets AI4R_SRV_MODE=broker,
    srv.py writes requests into <workdir>/.srvq and the harness executes them.  No command is excluded from the
    sandbox.  server_route 'direct' is refused with a clear error.  Protocol paths (task.extra['deny_paths']) are
    added as Read/Edit deny rules.  [S] The backend has been exercised with the broker only through the mock
    agent; run one short dry run with backend=claude before a long study.
    """
    name, exe = "claude", "claude"
    TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", "Bash")

    def command(self, task):
        route = task.extra.get("server_route", "broker")
        if task.network and route == "direct":
            raise ValueError("Claude Code cannot reach the servers directly: its bash sandbox proxy carries no ssh. "
                             "Use agent.options.server_route: broker (default) or another backend")
        deny = []
        for d in task.extra.get("deny_paths") or []:
            p = Path(d).as_posix().rstrip("/")
            deny += [f"Read(/{p}/**)", f"Edit(/{p}/**)"]
        settings = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True,
                                "allowUnsandboxedCommands": False, "excludedCommands": []},
                    "permissions": {"deny": deny}}
        argv = [shutil.which(self.exe) or self.exe, "-p", "--output-format", "json", "--model", task.model,
                "--permission-mode", "dontAsk", "--settings", json.dumps(settings),
                "--allowedTools", *self.TOOLS]
        if task.reasoning_effort:
            argv += ["--effort", task.reasoning_effort]
        env = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", **tmp_env(task.workdir)}
        if task.network:
            env["AI4R_SRV_MODE"] = "broker"
        if task.provider != "anthropic":
            ep = self.reg.endpoint(task.provider, "anthropic")
            key = self.reg.api_key(task.provider)
            if not key:
                raise ValueError(f"set one of {self.reg.provider(task.provider)['key_env']} for {task.provider}")
            env.update({"ANTHROPIC_BASE_URL": ep.base_url, "ANTHROPIC_AUTH_TOKEN": key,
                        "ANTHROPIC_MODEL": task.model, "ANTHROPIC_DEFAULT_OPUS_MODEL": task.model,
                        "ANTHROPIC_DEFAULT_SONNET_MODEL": task.model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": task.model,
                        "CLAUDE_CODE_SUBAGENT_MODEL": task.model})
            self.env_remove = ("ANTHROPIC_API_KEY",)
        return argv, env, task.prompt

    def parse(self, task, stdout, stderr):
        doc = None
        for ev in json_lines(stdout):
            if ev.get("type") == "result":
                doc = ev
        if doc is None:
            return {}
        u = doc.get("usage") or {}
        usage = {"input_tokens": u.get("input_tokens"), "cached_input_tokens": u.get("cache_read_input_tokens"),
                 "cache_write_input_tokens": u.get("cache_creation_input_tokens"),
                 "output_tokens": u.get("output_tokens"), "source": "claude -p json result"}
        usage["total_tokens"] = sum(v for k, v in usage.items() if k.endswith("tokens") and isinstance(v, int))
        return {"usage": usage, "session_id": doc.get("session_id"), "last_message": str(doc.get("result", "")),
                "quota": {"total_cost_usd": doc.get("total_cost_usd")},
                "events": {"num_turns": doc.get("num_turns"), "is_error": doc.get("is_error")}}


# ----------------------------------------------------------------------------- opencode
class OpenCodeBackend(AgentBackend):
    """`opencode run --format json -m <provider>/<model> <prompt>` (optional; install: see providers/README.md).

    opencode has no OS sandbox: permissions come from OPENCODE_PERMISSION, and the harness scope check is the
    only enforcement.  Its JSON event format is not documented; usage is collected from any `tokens`/`usage`
    objects found [S].
    """
    name, exe = "opencode", "opencode"

    def command(self, task):
        prov = task.extra.get("opencode_provider", task.provider)
        model = task.model if "/" in task.model else f"{prov}/{task.model}"
        argv = [shutil.which(self.exe) or self.exe, "run", "--format", "json", "-m", model, task.prompt]
        perm = {"edit": "allow", "bash": "allow", "webfetch": "deny"}
        return argv, {"OPENCODE_PERMISSION": json.dumps(perm), **tmp_env(task.workdir)}, ""

    def parse(self, task, stdout, stderr):
        parts, last = [], ""
        for ev in json_lines(stdout):
            for key in ("usage", "tokens"):
                u = ev.get(key) or (ev.get("part") or {}).get(key)
                if isinstance(u, dict):
                    parts.append({"input_tokens": u.get("input") or u.get("input_tokens"),
                                  "output_tokens": u.get("output") or u.get("output_tokens")})
            if isinstance(ev.get("text"), str):
                last = ev["text"]
        usage = sum_usage(parts)
        if usage:
            usage["source"] = "opencode json events [S: format undocumented]"
        return {"usage": usage, "last_message": last}


# ----------------------------------------------------------------------------- mock
class MockBackend(AgentBackend):
    """Runs providers/mock_agent.py with task.extra['script'] (a list of actions); see that module.
    task.extra['script_attempts'] (a list of scripts) gives attempt N of a transient retry its own script."""
    name = "mock"

    def available(self):
        return True, f"python {sys.version.split()[0]} mock_agent"

    def command(self, task):
        script = task.extra.get("script", [])
        per_attempt = task.extra.get("script_attempts")      # tests of the transient retry: one script per attempt
        if per_attempt:
            script = per_attempt[min(int(task.extra.get("_attempt", 1)), len(per_attempt)) - 1]
        payload = json.dumps({"prompt": task.prompt, "script": script})
        argv = [sys.executable, str(Path(__file__).resolve().parent / "mock_agent.py")]
        env = {"TMPDIR": str(task.workdir)}
        if task.network and task.extra.get("server_route") == "broker":
            env["AI4R_SRV_MODE"] = "broker"
        return argv, env, payload

    def parse(self, task, stdout, stderr):
        thread, turns, files, last, n_cmd, n_fail, errors = None, [], [], "", 0, 0, []
        for ev in json_lines(stdout):
            item = ev.get("item") or {}
            if item.get("type") == "command_execution":
                n_cmd += 1
                n_fail += int(item.get("exit_code") not in (0, None))
            if ev.get("type") == "thread.started":
                thread = ev.get("thread_id")
            elif ev.get("type") == "turn.completed":
                turns.append(ev.get("usage") or {})
            elif ev.get("type") == "item.completed" and (ev.get("item") or {}).get("type") == "file_change":
                files += [c["path"] for c in ev["item"]["changes"]]
            elif ev.get("type") == "agent_message":
                last = ev.get("text", "")
            elif ev.get("type") in ("turn.failed", "error"):
                errors.append(str(ev.get("error") or ev.get("message"))[:300])
        usage = sum_usage(turns)
        if usage:
            usage["source"] = "mock"
        return {"usage": usage, "session_id": thread, "last_message": last,
                "events": {"file_changes": files, "commands": n_cmd, "commands_nonzero_exit": n_fail, "errors": errors}}


BACKENDS = {"codex": CodexBackend, "claude": ClaudeCodeBackend, "opencode": OpenCodeBackend, "mock": MockBackend}


def get_backend(name: str, registry: Registry | None = None, exe: str | None = None) -> AgentBackend:
    if name not in BACKENDS:
        raise KeyError(f"unknown backend {name!r} (known: {', '.join(BACKENDS)})")
    return BACKENDS[name](registry, exe)
