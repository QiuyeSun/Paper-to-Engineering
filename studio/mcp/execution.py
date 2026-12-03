"""Sandboxed execution of registered code (class-baseline packages, per-paper method packages).

Guarantees given by run_sandboxed (and reported in every result):
  * the code runs in a subprocess, from a fresh temporary directory outside the data root, on a COPY of the package;
    the subprocess gets a minimal environment (HOME, caches, TMPDIR redirected into the temp dir, one BLAS thread);
  * a wall-clock timeout; stdout / stderr are captured (tail returned, full-log sha256 recorded);
  * before/after fingerprints of the data root (every file: path, size, mtime_ns; every directory: path, mtime_ns)
    and of the package source tree (content sha256) show that neither was modified.  A difference is reported as a
    failed check, never hidden;
  * paths leave the server only in public form (data:..., repo:..., pkg:..., $TMP/...): every string that comes back
    from the child (traceback, error, stdout / stderr tails, trace JSON, notes) goes through scrub() / scrub_obj().

The subprocess runs as the same OS user (no separate low-privilege account on this machine); the read-only promise
rests on the copy-to-temp layout and is enforced by the fingerprint comparison, not by OS permissions.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import paths

DEFAULT_TIMEOUT_S = 300
MAX_TIMEOUT_S = 1800


def method_packages_dir() -> Path:
    """$P2E_METHOD_PACKAGES, else the bundle's method_packages/ (paths.method_packages_dir)."""
    return paths.method_packages_dir()


def exec_python() -> tuple[str, str]:
    """(interpreter path, how it was chosen).  The execution interpreter is separate from the server's: it carries
    the scientific stack the packages were validated with (numpy 2.4.6, scipy 1.16.3, pandas 2.3.3, matplotlib
    3.10.9, numba)."""
    env = os.environ.get("P2E_EXEC_PYTHON")
    if env and Path(env).is_file():
        return env, "P2E_EXEC_PYTHON"
    p = paths.PKG / ".venv-exec" / "bin" / "python"
    if p.is_file():
        return str(p), paths.CODE_TAG[len("repo:"):] + "/.venv-exec"
    return sys.executable, "server interpreter (no .venv-exec found)"


def public(p, tmp: Path | None = None) -> str:
    s = str(p)
    if tmp is not None and s.startswith(str(tmp)):
        return "$TMP" + s[len(str(tmp)):]
    if tmp is not None and scrub(s, tmp).startswith("$TMP"):
        return scrub(s, tmp)
    # method packages and the data root first: in an installed bundle both live inside the package directory
    mp = str(method_packages_dir())
    if s == mp or s.startswith(mp + "/"):
        return "pkg:" + s[len(mp):].lstrip("/")
    dr = str(paths.data_root())
    if s == dr or s.startswith(dr + "/"):
        return paths.public_path(Path(s))
    pk = str(paths.PKG)
    if s.startswith(pk):
        return paths.CODE_TAG + s[len(pk):]
    pp = paths.public_path(Path(s)) if s.startswith("/") else s
    return pp


_SYS_TMP_RE = re.compile(r"(?:/private)?/var/folders/[^/\s'\"]+/[^/\s'\"]+/[A-Za-z]")
# macOS home paths ("/" "Users" "/<name>"); spelt in parts so the shipped source holds no literal home path
_USER_RE = re.compile("/" + "Users" + r"/[^/\s'\"]+")


def _path_forms(p) -> list:
    """The spellings a local path can take in child output: as given, resolved, and with / without the macOS
    /private prefix (tempfile gives /var/folders/..., resolve() gives /private/var/folders/...)."""
    out = set()
    for q in (str(p), str(Path(p).resolve()) if p else ""):
        if not q or q == "/":
            continue
        out.add(q)
        if q.startswith("/private/"):
            out.add(q[len("/private"):])
        elif q.startswith(("/var/", "/tmp/", "/etc/")):
            out.add("/private" + q)
    return sorted(out, key=len, reverse=True)


def scrub(text, tmp: Path | None = None):
    """Public form of every local path inside a string returned from a child process (traceback, error, log tails,
    trace JSON, notes): the run's temp dir -> $TMP, the package -> repo:studio/mcp (repo:p2e_mcp in the bundle), the repository -> repo:, the data
    root -> data:, the method-package dir -> pkg:, the system temp root -> $SYSTMP, any remaining macOS home path -> ~.
    Non-strings are returned unchanged."""
    if not isinstance(text, str) or "/" not in text:
        return text
    roots = []
    if tmp is not None:
        roots += [(f, "$TMP") for f in _path_forms(tmp)]
    roots += [(f, "pkg:") for f in _path_forms(method_packages_dir())]
    roots += [(f, "data:") for f in _path_forms(paths.data_root())]
    roots += [(f, paths.CODE_TAG) for f in _path_forms(paths.PKG)]
    roots += [(f, "repo:") for f in _path_forms(paths.REPO)]
    try:
        roots += [(f, "$SYSTMP") for f in _path_forms(tempfile.gettempdir())]
    except Exception:                                          # pragma: no cover
        pass
    for f, tag in sorted(roots, key=lambda r: len(r[0]), reverse=True):
        if f in text:
            sep = "/" if tag in ("$TMP", paths.CODE_TAG, "$SYSTMP") else ""
            text = text.replace(f + "/", tag + sep).replace(f, tag)
    text = _SYS_TMP_RE.sub("$SYSTMP/", text)
    text = text.replace("/private/", "/")
    return _USER_RE.sub("~", text)


def scrub_obj(o, tmp: Path | None = None):
    """scrub() applied to every string (keys included) of a JSON-like object returned from a child."""
    if isinstance(o, str):
        return scrub(o, tmp)
    if isinstance(o, dict):
        return {scrub(k, tmp) if isinstance(k, str) else k: scrub_obj(v, tmp) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub_obj(v, tmp) for v in o]
    return o


# ------------------------------------------------------------------------------------------------ fingerprints
def tree_state(root: Path) -> dict:
    """{relpath: (size, mtime_ns)} for files and {relpath/: mtime_ns} for directories (lstat, no content read)."""
    root = Path(root)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel = os.path.relpath(dirpath, root)
        try:
            out[rel + "/"] = os.lstat(dirpath).st_mtime_ns
        except OSError:
            pass
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            out[os.path.join(rel, f) if rel != "." else f] = (st.st_size, st.st_mtime_ns)
    return out


def state_digest(st: dict) -> str:
    h = hashlib.sha256()
    for k in sorted(st):
        h.update(k.encode())
        h.update(repr(st[k]).encode())
    return h.hexdigest()


def diff_states(a: dict, b: dict, limit: int = 10) -> dict:
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = sorted(k for k in set(a) & set(b) if a[k] != b[k])
    return {"n_added": len(added), "n_removed": len(removed), "n_changed": len(changed),
            "added": added[:limit], "removed": removed[:limit], "changed": changed[:limit]}


def content_hashes(root: Path, skip_dirs=("__pycache__",)) -> dict:
    out = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        if p.is_file() and not any(s in p.parts for s in skip_dirs):
            out[p.relative_to(root).as_posix()] = _sha_file(p)
    return out


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha_file(p: Path) -> str | None:
    try:
        return _sha_file(Path(p))
    except OSError:
        return None


class Guard:
    """Fingerprint the data root (metadata) and selected source trees (content) before and after a run."""

    def __init__(self, content_roots: dict):
        self.data_root = paths.data_root()
        self.content_roots = {k: Path(v) for k, v in content_roots.items()}
        t0 = time.perf_counter()
        self.before = tree_state(self.data_root)
        self.before_content = {k: content_hashes(v) for k, v in self.content_roots.items()}
        self.before_s = time.perf_counter() - t0

    def after(self) -> dict:
        t0 = time.perf_counter()
        after = tree_state(self.data_root)
        after_content = {k: content_hashes(v) for k, v in self.content_roots.items()}
        d = diff_states(self.before, after)
        untouched = not (d["n_added"] or d["n_removed"] or d["n_changed"])
        content = {}
        for k in self.content_roots:
            a, b = self.before_content[k], after_content[k]
            dd = diff_states(a, b)
            content[k] = {"n_files": len(a), "digest_before": state_digest(a), "digest_after": state_digest(b),
                          "unchanged": not (dd["n_added"] or dd["n_removed"] or dd["n_changed"]), "diff": dd}
        return {"data_root": {"path": "data:", "n_entries": len(self.before), "digest_before": state_digest(self.before),
                              "digest_after": state_digest(after), "untouched": untouched, "diff": d,
                              "method_zh": "运行前后逐个比较数据根目录下全部文件的大小与修改时间、全部目录的修改时间"},
                "sources": content, "fingerprint_s": round(self.before_s + time.perf_counter() - t0, 3)}


# ------------------------------------------------------------------------------------------------ sandbox
def make_tmp(prefix: str) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    dr = paths.data_root()
    if tmp == dr or dr in tmp.parents:
        raise RuntimeError("temporary directory resolved inside the data root")
    for d in ("work", "home", "home/tmp", "in"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    return tmp


def copytree(src: Path, dst: Path, ignore=("__pycache__", "figures")):
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*ignore), symlinks=False)


WINDOWS = os.name == "nt"

def child_env(tmp: Path) -> dict:
    home = tmp / "home"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp"), "LANG": "en_US.UTF-8",
           "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(home / "mpl"), "XDG_CACHE_HOME": str(home / "cache"),
           "NUMBA_CACHE_DIR": str(home / "numba"), "PYTHONNOUSERSITE": "1", "PYTHONHASHSEED": "0",
           "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    if WINDOWS:
        # Windows: the home / temp variables Python actually reads there, the system root DLL loading needs, and
        # UTF-8 mode, so a package writing out.json without an explicit encoding does not write the ANSI code page
        env.update({"USERPROFILE": str(home), "TEMP": str(home / "tmp"), "TMP": str(home / "tmp"),
                    "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"), "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8"})
    return env


def run_sandboxed(args: list, tmp: Path, timeout_s: float) -> dict:
    """Run args (argv list) with cwd tmp/work and the child environment.  Never raises on child failure."""
    t0 = time.perf_counter()
    timed_out = False
    try:
        # stdin=DEVNULL: on Windows a child that inherits the stdio server's stdin pipe (being read by another
        # thread) blocks at start-up; a package never reads stdin anyway
        p = subprocess.run(args, cwd=tmp / "work", env=child_env(tmp), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=float(timeout_s))
        rc, out, err = p.returncode, p.stdout, p.stderr
    except OSError as exc:                       # interpreter missing / not executable
        rc, out, err = None, "", f"{type(exc).__name__}: {exc}"
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = None
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    wall = time.perf_counter() - t0
    out, err = scrub(out or "", tmp), scrub(err or "", tmp)
    log = f"$ {' '.join(public(a, tmp) for a in args)}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"
    return {"returncode": rc, "timed_out": timed_out, "wall_s": wall, "timeout_s": float(timeout_s),
            "command": [public(a, tmp) for a in args],
            "stdout_tail": out[-3000:], "stderr_tail": err[-3000:],
            "log_sha256": hashlib.sha256(log.encode()).hexdigest(), "log_lines": log.count("\n") + 1,
            "log_note_zh": "日志中的本机路径已换成公开形式（$TMP、repo:、data:、pkg:、~）后再取 sha256"}


def cleanup(tmp: Path, keep: bool = False):
    if keep:
        return
    tmp = Path(tmp)
    if tmp.name.startswith("ai4r_") and Path(tempfile.gettempdir()).resolve() in tmp.resolve().parents:
        shutil.rmtree(tmp, ignore_errors=True)
