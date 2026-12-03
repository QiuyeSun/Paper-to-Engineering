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


def cmdline(pid):
    """Command line of a running process (POSIX, via ps), or None when it is gone or cannot be read (Windows)."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return None
    if pid <= 1 or WINDOWS:
        return None
    r = subprocess.run(["ps", "-o", "stat=,command=", "-p", str(pid)], capture_output=True, text=True, check=False)
    line = (r.stdout or "").strip()
    if r.returncode != 0 or not line or line.startswith("Z"):  # a zombie has finished already
        return None
    return line.split(None, 1)[1] if " " in line else ""


def _children_map():
    r = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, check=False)
    kids = {}
    for line in (r.stdout or "").splitlines():
        try:
            p, pp = (int(x) for x in line.split())
        except ValueError:
            continue
        kids.setdefault(pp, []).append(p)
    return kids


def descendants(pid):
    """All descendants of pid (POSIX), children first found by ppid; [] on Windows (taskkill /T covers them)."""
    if WINDOWS:
        return []
    kids, out, todo = _children_map(), [], [int(pid)]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in out:
                out.append(c)
                todo.append(c)
    return out


def stop_tree(pid, grace=2.0):
    """Stop pid and everything it started, also children that moved into their own session (agent wrappers):
    SIGTERM to the whole tree and to the process groups led by its members, SIGKILL to what is left after grace s.
    The calling process and its own group are never signalled."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return
    if pid <= 1:
        return
    if WINDOWS:
        kill_tree(pid, hard=True)
        return
    me, mygrp = os.getpid(), os.getpgrp()
    tree = [p for p in [pid] + descendants(pid) if p > 1 and p != me]
    groups = set()
    for p in tree:
        try:
            g = os.getpgid(p)
        except OSError:
            continue
        if g == p and g != mygrp:  # only groups whose leader belongs to this tree
            groups.add(g)

    def send(sig):
        for g in groups:
            try:
                os.killpg(g, sig)
            except OSError:
                pass
        for p in tree:
            try:
                os.kill(p, sig)
            except OSError:
                pass

    send(signal.SIGTERM)
    t0 = time.time()
    while time.time() - t0 < grace and any(cmdline(p) is not None for p in tree):
        time.sleep(0.1)
    send(signal.SIGKILL)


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
    git = shutil.which("git")  # Git for Windows puts only Git\cmd on PATH; its bash is Git\bin\bash.exe
    for c in (shutil.which("bash"),
              *((Path(git).resolve().parents[1] / "bin" / "bash.exe",) if git else ()),
              *(Path(os.environ.get(v, "")) / "Git" / "bin" / "bash.exe" for v in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")),
              Path(os.environ.get("LocalAppData", "")) / "Programs" / "Git" / "bin" / "bash.exe"):  # winget --scope user
        if c and Path(c).is_file() and "system32" not in str(c).lower():  # System32\bash.exe is the WSL launcher
            return str(c)
    raise FileNotFoundError("未找到 bash：Windows 本机部署请先安装 Git for Windows（自带 Git Bash），或改在 WSL 2 中部署")


def cli_argv(prog) -> list:
    """argv prefix that starts a command-line tool.  On Windows an npm-installed CLI (codex, claude) is a .cmd shim, and
    cmd.exe cuts a multi-line argument (the prompt) at its first line break, so the shim is replaced by the
    `node <script>` (or native .exe) it would run.  Anything else, and every POSIX path, is returned unchanged."""
    p = str(prog)
    if not WINDOWS or not p.lower().endswith((".cmd", ".bat")):
        return [p]
    import re
    try:
        txt = Path(p).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return [p]
    m = re.search(r'"%(?:~)?dp0%\\?(node_modules\\[^"%]+\.(?:js|mjs|cjs|exe))"', txt)  # not the "%dp0%\node.exe" probe
    if not m:
        return [p]
    target = Path(p).parent.joinpath(*re.split(r"[\\/]", m.group(1)))
    if not target.is_file():
        return [p]
    if target.suffix.lower() == ".exe":  # e.g. Claude Code's shim starts its native claude.exe
        return [str(target)]
    node = Path(p).parent / "node.exe"
    return [str(node) if node.is_file() else (shutil.which("node") or "node"), str(target)]


def ensure_utf8_mode():
    """On Windows, re-run the current command in Python's UTF-8 mode (-X utf8) unless it already runs in it, and
    exit with the child's return code.  Chinese Windows defaults to the GBK code page, so the many read_text() /
    write_text() / open() calls without an explicit encoding would fail on the UTF-8 data files; PYTHONUTF8=1 is
    also inherited by every process the server starts (job runner, orchestrator, solve runner).  No-op on POSIX."""
    if not WINDOWS or sys.flags.utf8_mode:
        return
    os.environ["PYTHONUTF8"] = "1"
    argv = list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])
    p = subprocess.Popen([sys.executable, "-X", "utf8", *argv[1:]])
    while True:
        try:
            sys.exit(p.wait())
        except KeyboardInterrupt:  # Ctrl+C reaches the child too (same console); wait for it to finish
            continue


def home_path(p: str) -> str:
    """Expand a leading ~/ for command lines that bash receives (forward slashes on Windows)."""
    h = str(Path.home())
    if WINDOWS:
        h = h.replace("\\", "/")
    return p.replace("~/", h + "/")


if __name__ == "__main__":  # quick self-check: python -m studio.compat
    print(sys.platform, "bash:", bash())
