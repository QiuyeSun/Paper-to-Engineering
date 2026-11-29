"""File-based requests and job records (standard library only).

Requests (written by the interface, consumed in name order by the one worker):
    queue/<utc>-<rand>.json  {"schema": "ai4r-ui-request/1", "type": ..., "at": utc, ...}
      create    {"job": {"kind", "title", "params"}}               a new job (steps from plans.plan_for)
      retry     {"job_id", "step"}                                   reset this step and the later ones, resume
      decide    {"job_id", "step", "decision": {...}, "reviewer"}    a human step's decision
      cancel    {"job_id"}
      extend    {"job_id", "what": "repair"}                        add a repair round after a failed selection
      question  {"paper_id", "qid", "choice", "notes", "reviewer"}  a science-question decision
    after handling: queue/done/<same name> with {"handled": utc, "ok": bool, "error"?}
Job record (jobs/<id>/job.json, written only by the worker):
    {"schema": "ai4r-ui-job/1", "id", "kind", "title", "created", "params", "state", "steps": [step, ...],
     "cancelled": bool, "events": [...]}
    step: {"name", "label", "kind": cli|task|human, "spec": {...}, "state", "attempts": [...], "result"?,
           "blockers": [...], "message", "decision"?}
Step states: pending, running, passed, failed, blocked, waiting, skipped, interrupted.  The job state is the state of
its first step that is neither passed nor skipped (pending -> queued), done when there is none.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable, List, Mapping, Optional

from .paths import Root, atomic_write, new_id, now_utc, read_json, write_json

REQUEST_SCHEMA = "ai4r-ui-request/1"
JOB_SCHEMA = "ai4r-ui-job/1"
REQUEST_TYPES = ("create", "retry", "decide", "cancel", "extend", "question")
STEP_STATES = ("pending", "running", "passed", "failed", "blocked", "waiting", "skipped", "interrupted")
DONE_STATES = ("passed", "skipped")
JOB_STATE_OF_STEP = {"pending": "queued", "running": "running", "failed": "failed", "blocked": "blocked",
                     "waiting": "waiting", "interrupted": "interrupted"}


class QueueError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ requests
def submit(root: Root, rtype: str, **fields) -> Path:
    """Write one request file (the interface's only way to change a job)."""
    if rtype not in REQUEST_TYPES:
        raise QueueError(f"unknown request type {rtype!r}")
    doc = {"schema": REQUEST_SCHEMA, "type": rtype, "at": now_utc()}
    doc.update(fields)
    name = new_id("r") + ".json"
    p = root.queue / name
    write_json(p, doc)
    return p


def pending_requests(root: Root) -> List[Path]:
    return sorted(p for p in root.queue.glob("r*.json") if p.is_file())


def finish_request(root: Root, p: Path, ok: bool, error: Optional[str] = None, **extra) -> Path:
    doc = read_json(p, {}) or {}
    doc.update(handled=now_utc(), ok=bool(ok))
    if error:
        doc["error"] = str(error)[:2000]
    doc.update(extra)
    dest = root.queue_done / p.name
    write_json(dest, doc)
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    return dest


def handled_requests(root: Root, limit: int = 50) -> list:
    out = []
    for p in sorted(root.queue_done.glob("r*.json"), reverse=True)[:limit]:
        d = read_json(p)
        if d:
            d["_file"] = p.name
            out.append(d)
    return out


# ------------------------------------------------------------------------------------------------ jobs
def new_step(name: str, label: str, kind: str, spec: Optional[Mapping] = None, state: str = "pending") -> dict:
    if kind not in ("cli", "task", "human"):
        raise QueueError(f"step kind {kind!r}")
    return {"name": name, "label": label, "kind": kind, "spec": dict(spec or {}), "state": state, "attempts": [],
            "blockers": [], "message": ""}


def create_job(root: Root, kind: str, title: str, params: Mapping, steps: Iterable[Mapping],
               job_id: Optional[str] = None) -> dict:
    jid = job_id or new_id("j")
    d = root.job_dir(jid)
    if (d / "job.json").exists():
        raise QueueError(f"job {jid} exists")
    (d / "logs").mkdir(parents=True, exist_ok=True)
    (d / "out").mkdir(parents=True, exist_ok=True)
    job = {"schema": JOB_SCHEMA, "id": jid, "kind": kind, "title": title, "created": now_utc(), "params": dict(params),
           "steps": [dict(s) for s in steps], "cancelled": False, "events": [{"at": now_utc(), "event": "created"}]}
    names = [s["name"] for s in job["steps"]]
    if len(set(names)) != len(names):
        raise QueueError(f"duplicate step names in {names}")
    job["state"] = job_state(job)
    save_job(root, job)
    return job


def save_job(root: Root, job: Mapping) -> None:
    job = dict(job)
    job["state"] = job_state(job)
    job["updated"] = now_utc()
    write_json(root.job_dir(job["id"]) / "job.json", job)


def load_job(root: Root, job_id: str) -> Optional[dict]:
    return read_json(root.job_dir(job_id) / "job.json")


def list_jobs(root: Root) -> list:
    out = []
    for p in sorted(root.jobs.glob("*/job.json")):
        d = read_json(p)
        if d:
            out.append(d)
    out.sort(key=lambda j: j.get("created", ""), reverse=True)
    return out


def job_state(job: Mapping) -> str:
    if job.get("cancelled"):
        return "cancelled"
    for s in job.get("steps") or []:
        if s.get("state") not in DONE_STATES:
            return JOB_STATE_OF_STEP.get(s.get("state"), "queued")
    return "done"


def current_index(job: Mapping) -> Optional[int]:
    for i, s in enumerate(job.get("steps") or []):
        if s.get("state") not in DONE_STATES:
            return i
    return None


def step_index(job: Mapping, step) -> int:
    steps = job.get("steps") or []
    if isinstance(step, int) or (isinstance(step, str) and step.isdigit()):
        i = int(step)
        if 0 <= i < len(steps):
            return i
    for i, s in enumerate(steps):
        if s.get("name") == step:
            return i
    raise QueueError(f"job {job.get('id')} has no step {step!r}")


def reset_from(job: dict, step, reason: str = "retry") -> int:
    """Retry: the step and every later step go back to pending (their attempts stay as history)."""
    i = step_index(job, step)
    first = job["steps"][i]
    if first.get("state") == "running":
        raise QueueError("the step is running")
    if first["kind"] == "human" and first.get("state") in DONE_STATES:
        raise QueueError("a recorded human decision is not retried: it stays in the approval record")
    for s in job["steps"][i:]:
        if s.get("state") == "running":
            raise QueueError(f"step {s['name']} is running")
    for s in job["steps"][i:]:
        if s["kind"] == "human" and s.get("decision"):
            s.setdefault("attempts", []).append({"superseded_decision": s.pop("decision"), "at": now_utc()})
        s["state"] = "pending"
        s["blockers"] = []
        s["message"] = ""
    job.setdefault("events", []).append({"at": now_utc(), "event": reason, "step": first["name"]})
    return i


def insert_steps(job: dict, after, steps: Iterable[Mapping]) -> None:
    i = step_index(job, after)
    names = {s["name"] for s in job["steps"]}
    new = []
    for s in steps:
        s = dict(s)
        base, n = s["name"], 2
        while s["name"] in names:
            s["name"] = f"{base}_{n}"
            n += 1
        names.add(s["name"])
        new.append(s)
    job["steps"][i + 1:i + 1] = new


def log_path(root: Root, job: Mapping, i: int, attempt: int) -> Path:
    s = job["steps"][i]
    return root.job_dir(job["id"]) / "logs" / f"{i:02d}-{s['name']}-a{attempt}.log"


def tail(p: Path, n: int = 4000) -> str:
    try:
        b = Path(p).read_bytes()
    except OSError:
        return ""
    return b[-n:].decode("utf-8", "replace")


# ------------------------------------------------------------------------------------------------ worker lock
def take_lock(root: Root) -> Optional[int]:
    """One worker per root: worker.lock holds its pid; a stale lock (dead pid) is taken over."""
    p = root.path / "worker.lock"
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return os.getpid()
    except FileExistsError:
        try:
            pid = int(p.read_text().strip() or "0")
        except (OSError, ValueError):
            pid = 0
        if pid and pid_alive(pid):
            return None
        atomic_write(p, str(os.getpid()).encode())
        return os.getpid()


def release_lock(root: Root) -> None:
    p = root.path / "worker.lock"
    try:
        if p.read_text().strip() == str(os.getpid()):
            p.unlink()
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
            return True
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def worker_status(root: Root) -> dict:
    hb = read_json(root.heartbeat, {}) or {}
    pid = hb.get("pid") or 0
    hb["alive"] = bool(pid) and pid_alive(int(pid))
    return hb


__all__ = ["submit", "pending_requests", "finish_request", "create_job", "save_job", "load_job", "list_jobs",
           "job_state", "current_index", "step_index", "reset_from", "insert_steps", "new_step", "tail"]
