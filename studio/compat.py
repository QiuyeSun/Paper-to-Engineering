"""Small portability layer so the platform also runs on Windows (native Windows support is still being tested).

POSIX behaviour is unchanged. On Windows:
  * file locks use msvcrt (one byte at offset 0) instead of fcntl.flock;
  * a process tree is ended with `taskkill /T` instead of killpg;
  * directory links fall back to an NTFS junction, then to a copy;
  * agent command lines run through Git for Windows' bash (install Git for Windows; WSL 2 also works).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = os.name == "nt"


class LockBusy(OSError):
    """Raised by lock(..., blocking=False) when another process holds the lock."""


def lock(fh, blocking=True):
    """Exclusive lock on an open file (released when the file is closed or by unlock)."""
    if not WINDOWS:
        import fcntl
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError as e:
            raise LockBusy(str(e)) from e
        return
    import msvcrt
    fh.seek(0)
    while True:
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as e:
            if not blocking:
                raise LockBusy(str(e)) from e
            time.sleep(0.2)


def unlock(fh):
    if not WINDOWS:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_UN)
        return
    import msvcrt
    fh.seek(0)
    try:
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def group_kwargs():
    """Popen keyword arguments that start the child as the leader of its own process group / tree."""
    if WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def kill_tree(pid, hard=True):
    """End a process started with group_kwargs() together with its children; a missing process is ignored."""
    if WINDOWS:
        cmd = ["taskkill", "/T", "/PID", str(pid)] + (["/F"] if hard else [])
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return
    try:
        os.killpg(pid, signal.SIGKILL if hard else signal.SIGTERM)
    except ProcessLookupError:
        pass


def link_dir(src, dst):
    """Make dst point at the directory src: a symlink, else (Windows without symlink rights) a junction, else a copy."""
    src, dst = Path(src), Path(dst)
    try:
        os.symlink(src, dst, target_is_directory=True)
        return
    except OSError:
        if not WINDOWS:
            raise
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if r.returncode != 0 or not dst.exists():
        shutil.copytree(src, dst)


def bash():
    """Path of a bash for agent command lines: bash on POSIX, Git for Windows' bash on Windows."""
    if not WINDOWS:
        return "bash"
    for c in (shutil.which("bash"),
              *(Path(os.environ.get(v, "")) / "Git" / "bin" / "bash.exe" for v in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"))):
        if c and Path(c).is_file() and "system32" not in str(c).lower():  # System32\bash.exe is the WSL launcher
            return str(c)
    raise FileNotFoundError("未找到 bash：Windows 本机部署请先安装 Git for Windows（自带 Git Bash），或改在 WSL 2 中部署")


def home_path(p: str) -> str:
    """Expand a leading ~/ for command lines that bash receives (forward slashes on Windows)."""
    h = str(Path.home())
    if WINDOWS:
        h = h.replace("\\", "/")
    return p.replace("~/", h + "/")


if __name__ == "__main__":  # quick self-check: python -m studio.compat
    print(sys.platform, "bash:", bash())
