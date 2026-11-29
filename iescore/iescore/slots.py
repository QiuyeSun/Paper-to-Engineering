"""Host-wide job slots shared by every AI4R-IES134 track on a compute server.

Convention: directory ``${AI4R_SLOT_DIR:-<tmp>/ai4r_slots_$USER}``, files ``slot_1 .. slot_N``, one job per
slot held with a non-blocking exclusive lock (``flock -n`` on POSIX; ``msvcrt.locking`` on Windows).
N comes from ``$AI4R_MAX_JOBS``; without it, exactly the rule of research/templates/jobrun.sh: 24 on hosts
with >= 32 online logical CPUs (gpu-host), 12 with >= 16 (compute-host), else 3/4 of them (at least 1); a
non-numeric ``$AI4R_MAX_JOBS`` gives 12, as in jobrun.sh.  Every track on a host must derive the same N, or
the shared pool is oversubscribed.  A process holds its slots for as long as the :class:`SlotPool` is open; the
lock disappears with the process, so a crash never leaks a slot.
"""
from __future__ import annotations

import getpass
import os
import tempfile
import time
from pathlib import Path


def slot_dir() -> Path:
    d = os.environ.get("AI4R_SLOT_DIR")
    if d:
        return Path(d)
    try:
        user = getpass.getuser()
    except Exception:  # pragma: no cover
        user = "user"
    base = "/tmp" if os.name == "posix" else tempfile.gettempdir()
    return Path(base) / f"ai4r_slots_{user}"


def online_cpus() -> int:
    """Online logical processors of the host (getconf _NPROCESSORS_ONLN, as jobrun.sh), else os.cpu_count()."""
    try:
        n = os.sysconf("SC_NPROCESSORS_ONLN")
        if isinstance(n, int) and n > 0:
            return n
    except (AttributeError, ValueError, OSError):
        pass
    return os.cpu_count() or 4


def host_slots(cpus: int) -> int:
    """Default N of the shared slot pool for a host with ``cpus`` online logical CPUs (jobrun.sh host_slots)."""
    cpus = int(cpus)
    if cpus >= 32:
        return 24
    if cpus >= 16:
        return 12
    return max(1, cpus * 3 // 4)


def max_jobs() -> int:
    v = os.environ.get("AI4R_MAX_JOBS")
    if v:
        v = v.strip()
        return max(1, int(v)) if v.isdigit() else 12
    return host_slots(online_cpus())


def _try_lock(fh) -> bool:
    try:
        import fcntl
    except ImportError:  # Windows
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    try:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except ImportError:  # Windows
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    except OSError:
        pass
    fh.close()


class SlotPool:
    """Acquire up to ``want`` free slots (at least ``need``), waiting at most ``wait_s`` seconds for ``need``.

    >>> with SlotPool(8) as pool:           # doctest: +SKIP
    ...     run_with(workers=pool.n)
    """

    def __init__(self, want: int, need: int = 1, wait_s: float = 0.0, poll_s: float = 5.0, directory=None, n_slots=None):
        self.want, self.need = max(1, int(want)), max(1, int(need))
        self.wait_s, self.poll_s = float(wait_s), float(poll_s)
        self.dir = Path(directory) if directory else slot_dir()
        self.n_slots = int(n_slots) if n_slots else max_jobs()
        self.held = []          # (index, file handle)

    @property
    def n(self) -> int:
        return len(self.held)

    @property
    def indices(self) -> list:
        return [i for i, _ in self.held]

    def _scan(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        for i in range(1, self.n_slots + 1):
            if self.n >= self.want:
                return
            if i in self.indices:
                continue
            fh = open(self.dir / f"slot_{i}", "a+", encoding="utf-8")
            if _try_lock(fh):
                fh.seek(0); fh.truncate(); fh.write(f"pid {os.getpid()}\n"); fh.flush()
                self.held.append((i, fh))
            else:
                fh.close()

    def acquire(self) -> "SlotPool":
        t0 = time.monotonic()
        self._scan()
        while self.n < self.need and time.monotonic() - t0 < self.wait_s:
            time.sleep(self.poll_s)
            self._scan()
        if self.n < self.need:
            got = self.n
            self.release()
            raise TimeoutError(f"only {got} of {self.need} job slots free in {self.dir} (N = {self.n_slots})")
        return self

    def release(self) -> None:
        for _i, fh in self.held:
            _unlock(fh)
        self.held = []

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False
