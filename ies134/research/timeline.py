"""Time budget, phase schedule, checkpoints and the run state file (logs/state.json).

The schedule is C_整体执行设计 §7 for a 240-minute run, scaled linearly to the spec's budget:

    0-20 preflight | 20-45 freeze spec | 45-95 implement | 95-165 dev experiments | 165 freeze candidate
    165-200 final evaluation (deterministic script) | 200-240 report

The agent's window is implement + dev experiments; it may start as soon as the spec is frozen, but it is
killed at the 165-minute mark (scaled).  The clock starts when `preflight` starts (all preconditions met).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

PHASES_240 = [("preflight", 0, 20), ("freeze_spec", 20, 45), ("implement", 45, 95),
              ("dev_experiments", 95, 165), ("final_eval", 165, 200), ("report", 200, 240)]
AGENT_PHASES = ("implement", "dev_experiments")
CANDIDATE_FREEZE_MIN = 165


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def schedule(budget_min: float) -> list:
    """[{name, start_min, end_min}] scaled from the 240-minute table."""
    f = float(budget_min) / 240.0
    return [{"name": n, "start_min": round(a * f, 3), "end_min": round(b * f, 3)} for n, a, b in PHASES_240]


def phase_window(budget_min: float, names) -> tuple[float, float]:
    rows = [r for r in schedule(budget_min) if r["name"] in names]
    return min(r["start_min"] for r in rows), max(r["end_min"] for r in rows)


def write_json(path: Path, obj) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


class RunState:
    """logs/state.json plus logs/telemetry.jsonl for one research run."""

    def __init__(self, run_dir: Path):
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / "logs" / "state.json"
        self.events = self.run_dir / "logs" / "telemetry.jsonl"
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def save(self) -> None:
        write_json(self.path, self.data)

    def event(self, kind: str, **fields) -> None:
        rec = {"time": now_iso(), "t_min": self.elapsed_min(), "event": kind, **fields}
        with open(self.events, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    # ------------------------------------------------------------------ clock
    @property
    def budget_min(self) -> float:
        return float(self.data["budget_min"])

    def start_clock(self) -> None:
        if not self.data.get("t0"):
            self.data["t0"] = time.time()
            self.data["t0_iso"] = now_iso()
            self.data["schedule"] = schedule(self.budget_min)

    def elapsed_min(self) -> float | None:
        t0 = self.data.get("t0")
        return round((time.time() - t0) / 60.0, 3) if t0 else None

    def deadline(self, minute: float) -> float:
        """Epoch seconds of a schedule minute."""
        return float(self.data["t0"]) + 60.0 * float(minute)

    def remaining_s(self, minute: float) -> float:
        return self.deadline(minute) - time.time()

    def hard_stop(self) -> float:
        return self.deadline(self.budget_min)

    # ------------------------------------------------------------------ phases / checkpoints
    def phase_start(self, name: str) -> None:
        ph = self.data.setdefault("phases", {}).setdefault(name, {})
        ph.update({"started": now_iso(), "t_start_min": self.elapsed_min(), "_t": time.time()})
        self.event("phase_start", phase=name)
        self.save()

    def phase_end(self, name: str, status: str = "done", **info) -> None:
        ph = self.data.setdefault("phases", {}).setdefault(name, {})
        t = ph.pop("_t", None)
        ph.update({"finished": now_iso(), "t_end_min": self.elapsed_min(), "status": status, **info})
        if t:
            ph["wall_s"] = round(time.time() - t, 3)
        sched = {r["name"]: r for r in self.data.get("schedule", [])}
        if name in sched and ph.get("t_end_min") is not None:
            ph["over_schedule"] = bool(ph["t_end_min"] > sched[name]["end_min"] + 1e-9)
        self.event("phase_end", phase=name, status=status, wall_s=ph.get("wall_s"))
        self.save()

    def checkpoint(self, name: str, **info) -> None:
        self.data.setdefault("checkpoints", []).append({"name": name, "time": now_iso(),
                                                        "t_min": self.elapsed_min(), **info})
        self.event("checkpoint", name=name, **info)
        self.save()

    def has_checkpoint(self, name: str) -> bool:
        return any(c["name"] == name for c in self.data.get("checkpoints", []))


class RunLock:
    """Exclusive lock on one run directory (portable: O_CREAT|O_EXCL lock file with the owner's pid)."""

    def __init__(self, run_dir: Path):
        self.path = Path(run_dir) / "logs" / ".harness.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pid = self.path.read_text(encoding="utf-8").strip()
            if pid.isdigit() and not _pid_alive(int(pid)):
                self.path.unlink()
                return self.__enter__()
            raise SystemExit(f"run is locked by pid {pid} ({self.path}); remove the file if that process is gone")
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
