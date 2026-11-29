"""Isolation of untrusted candidate jobs: bubblewrap on Linux, sandbox-exec on macOS (dev-grade), none on request.

    iso = detect("auto" | "bwrap" | "sandbox-exec" | "none")      # raises IsolationUnavailable / UntrustedRefused
    interp = interpreter(python)                                   # roots and versions of the candidate interpreter
    argv, env = wrap(iso, argv, Confinement(ro=[...], rw=[out]), env)
    rc, stdout, stderr, wall = run(argv, env=env, cwd=out, timeout=T)

Rules (s9_design R6, R10, WP5 acceptance):
  * Linux: 'auto' and 'bwrap' need a working bwrap with user, PID and network namespaces; 'bwrap' never falls back.
    The job starts from an EMPTY root: system directories read-only, the interpreter's trees, the kit, the frozen
    tree and the job's own inputs read-only, its output directory the only writable path; --unshare-all,
    --die-with-parent, --new-session, --clearenv (scan/rqa_final_eval.py bwrap_argv is the precedent).
  * macOS: 'auto' and 'sandbox-exec' need /usr/bin/sandbox-exec; the SBPL profile denies the network, fork, exec of
    anything but the interpreter (interpreter_executables: its path, its real path and, on a framework build, the
    Python.app binary its launcher re-executes), every write outside the output directory, and reads of the home
    directory, the temporary directories and the hidden paths that hold job trees, then re-allows reads of exactly
    the trees the job needs and denies the hidden paths inside those trees again (SBPL: the last matching rule wins).
    Recorded as dev-grade: the profile allows the rest of the system (mach services, /usr, /System).
  * Windows: untrusted runs are refused (UntrustedRefused); `evaluate --trusted-only` re-judges stored outputs.
  * 'none' runs the driver unconfined (tests of the harness only); P4 fails on it, so no verdict passes.
The in-process guard of kit/driver.py (import blocker, audit hook, profile tracer) runs inside either sandbox.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

MODES = ("auto", "bwrap", "sandbox-exec", "none")
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
SANDBOX_SYSTEM = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/sys")
MAC_DENY_READ = ("/private/tmp", "/private/var/folders", "/Volumes", "/tmp")
CHILD_ENV = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
             "VECLIB_MAXIMUM_THREADS": "1", "PYTHONHASHSEED": "0", "LC_ALL": "C", "LANG": "C"}
SAFE_PATH = "/usr/bin:/bin"


class IsolationUnavailable(RuntimeError):
    """The requested isolation cannot run here (exit 4 'environment' in the CLI)."""


class UntrustedRefused(IsolationUnavailable):
    """This platform never runs candidate code (Windows: re-judge stored outputs with --trusted-only)."""


@dataclass(frozen=True)
class Isolation:
    mode: str                      # bwrap | sandbox-exec | none | trusted-only
    exe: Optional[str] = None
    detail: str = ""
    grade: str = "none"            # reference | dev | none | trusted-only

    @property
    def verified(self) -> bool:
        return self.mode in ("bwrap", "sandbox-exec")

    def to_json(self) -> dict:
        return {"mode": self.mode, "exe": self.exe, "detail": self.detail, "grade": self.grade}


TRUSTED_ONLY = Isolation("trusted-only", None, "stored outputs re-judged, no candidate code runs", "trusted-only")
_PROBED: dict = {}


def _platform(p: Optional[str]) -> str:
    return p or sys.platform


def bwrap_probe(exe: Optional[str] = None) -> tuple:
    """(usable, detail) of bubblewrap with all namespaces (cached)."""
    exe = exe or shutil.which("bwrap")
    if not exe:
        return False, "bwrap not found"
    key = ("bwrap", exe)
    if key not in _PROBED:
        try:
            p = subprocess.run([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-all",
                                "--die-with-parent", "--new-session", "true"], capture_output=True, timeout=30)
            _PROBED[key] = (p.returncode == 0, exe if p.returncode == 0 else
                            p.stderr.decode("utf-8", "replace").strip()[-200:])
        except (OSError, subprocess.TimeoutExpired) as e:
            _PROBED[key] = (False, str(e)[:200])
    return _PROBED[key]


def sandbox_exec_probe(exe: str = SANDBOX_EXEC) -> tuple:
    if not Path(exe).is_file():
        return False, f"{exe} not found"
    key = ("sbx", exe)
    if key not in _PROBED:
        try:
            p = subprocess.run([exe, "-p", "(version 1)(allow default)(deny network*)", "/usr/bin/true"],
                               capture_output=True, timeout=30)
            _PROBED[key] = (p.returncode == 0, exe if p.returncode == 0 else
                            p.stderr.decode("utf-8", "replace").strip()[-200:])
        except (OSError, subprocess.TimeoutExpired) as e:
            _PROBED[key] = (False, str(e)[:200])
    return _PROBED[key]


def detect(requested: str = "auto", *, platform: Optional[str] = None, bwrap_exe: Optional[str] = None,
           sandbox_exe: str = SANDBOX_EXEC) -> Isolation:
    if requested not in MODES:
        raise ValueError(f"isolation {requested!r}; one of {MODES}")
    plat = _platform(platform)
    if plat.startswith("win") or plat == "cygwin":
        raise UntrustedRefused("untrusted candidate runs are refused on Windows; use evaluate --trusted-only on "
                               "stored, hash-verified job outputs")
    if requested == "none":
        return Isolation("none", None, "unconfined (harness tests only; P4 fails)", "none")
    if plat.startswith("linux"):
        if requested == "sandbox-exec":
            raise IsolationUnavailable("sandbox-exec exists only on macOS")
        ok, detail = bwrap_probe(bwrap_exe)
        if not ok:
            raise IsolationUnavailable(f"--isolation {requested} needs bubblewrap with user namespaces: {detail}")
        return Isolation("bwrap", detail, "bubblewrap empty root, all namespaces", "reference")
    if plat == "darwin":
        if requested == "bwrap":
            raise IsolationUnavailable("bwrap is not available on macOS (use sandbox-exec, dev-grade)")
        ok, detail = sandbox_exec_probe(sandbox_exe)
        if not ok:
            raise IsolationUnavailable(f"sandbox-exec unusable: {detail}")
        return Isolation("sandbox-exec", sandbox_exe, "macOS seatbelt profile (dev-grade)", "dev")
    raise IsolationUnavailable(f"no isolation for platform {plat!r}")


# ============================================================================================ interpreter
_INTERP: dict = {}
# 'launch': on a macOS framework build (python.org, setup-python on macos-latest, Homebrew, Apple's Command Line
# Tools) bin/pythonX.Y is a launcher that re-executes the binary of
# <framework>/Versions/X.Y/Resources/Python.app/Contents/MacOS (sys.base_prefix is <framework>/Versions/X.Y) with
# posix_spawn(POSIX_SPAWN_SETEXEC) (CPython Mac/Tools/pythonw.c).
# That binary is named Python both when PYTHONFRAMEWORK is 'Python' and in Apple's Python3.framework, so 'launch' lists
# the files of that directory rather than a name derived from PYTHONFRAMEWORK
_INTERP_SCRIPT = (
    "import json, os, sys, sysconfig\n"
    "import numpy, scipy, scipy.sparse, scipy.sparse.linalg\n"
    "roots = sorted({sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__),\n"
    "                os.path.dirname(os.path.dirname(numpy.__file__)), os.path.dirname(os.path.dirname(scipy.__file__)),\n"
    "                os.path.dirname(sys.executable), os.path.dirname(os.path.realpath(sys.executable))})\n"
    "fw = sysconfig.get_config_var('PYTHONFRAMEWORK') if sys.platform == 'darwin' else ''\n"
    "app = os.path.join(sys.base_prefix, 'Resources', 'Python.app', 'Contents', 'MacOS') if fw else ''\n"
    "launch = sorted(os.path.join(app, n) for n in (os.listdir(app) if app and os.path.isdir(app) else [])\n"
    "                if os.path.isfile(os.path.join(app, n)))\n"
    "print(json.dumps({'executable': sys.executable, 'real': os.path.realpath(sys.executable), 'launch': launch,\n"
    "                  'python': '%d.%d.%d' % sys.version_info[:3], 'numpy': numpy.__version__,\n"
    "                  'scipy': scipy.__version__, 'roots': [r for r in roots if os.path.isdir(r)]}))\n")


PYTHON_ENV = "AI4R_REPRO_PYTHON"


def candidate_python(explicit: Optional[str] = None) -> str:
    """The candidate (child) interpreter: an explicit path, else $AI4R_REPRO_PYTHON, else this interpreter.
    INTEG: on the Mac, `python3 -I` drops the user-site numpy 2.0.2 and imports anaconda's numpy 1.21.5, with which
    iescore's thermal solver (np.nanmax(..., initial=)) cannot run, so coordinator jobs over trusted carrier solves
    need an interpreter whose own prefix holds numpy >= 1.22 (recorded per job in jobs.jsonl and outcome.json)."""
    return explicit or os.environ.get(PYTHON_ENV) or sys.executable


def interpreter(python: Optional[str] = None) -> dict:
    """{executable, real, launch, python, numpy, scipy, roots} of the candidate interpreter run as `python -I` (cached).
    The candidate interpreter is pinned by path; its versions are recorded (R6 interpreter drift).  `launch` lists the
    binary a macOS framework build's launcher re-executes (empty elsewhere); see interpreter_executables."""
    py = candidate_python(python)
    if py not in _INTERP:
        p = subprocess.run([py, "-I", "-B", "-c", _INTERP_SCRIPT], capture_output=True, text=True, timeout=120,
                           env={"PATH": SAFE_PATH, **CHILD_ENV})
        if p.returncode != 0:
            raise IsolationUnavailable(f"candidate interpreter {py} cannot import numpy/scipy: {p.stderr[-300:]}")
        _INTERP[py] = json.loads(p.stdout.strip().splitlines()[-1])
    return dict(_INTERP[py])


# ============================================================================================ confinement
@dataclass
class Confinement:
    ro: list = field(default_factory=list)      # trees the job reads (interpreter roots, kit, tree, inputs)
    rw: list = field(default_factory=list)      # the job's output directory
    hide: list = field(default_factory=list)    # never readable, even when under a ro tree.  macOS (SBPL: the last
    #                                             matching rule wins): a hidden path inside a ro tree is denied AFTER
    #                                             the ro re-allows, so it stays unreadable; a hidden path that holds
    #                                             ro or rw trees (the sandbox root, the repository) is denied BEFORE
    #                                             them, so only those trees are re-allowed inside it.  bwrap: a hidden
    #                                             directory inside a bound tree is covered with tmpfs (the empty root
    #                                             already hides the rest)
    executables: list = field(default_factory=list)


def _real(p) -> str:
    return os.path.realpath(os.path.abspath(str(p)))


def _covers(a, b) -> bool:
    a, b = Path(_real(a)), Path(_real(b))
    return a == b or a in b.parents


def interpreter_executables(python, interp: dict) -> list:
    """Confinement.executables of a job run by `python` (interp = interpreter(python)): the interpreter by the path it
    is started with and by its real path, plus the `launch` binary of a macOS framework build, which its bin/ launcher
    re-executes; without it the profile's (deny process-exec) stops the launcher before any job code runs
    ('posix_spawn: .../Python.app/Contents/MacOS/Python: Undefined error: 0' under setup-python on macos-latest).
    A launch binary is kept only inside the interpreter's own roots, so the list names the interpreter and nothing
    else."""
    roots = list(interp.get("roots") or [])
    launch = [p for p in (interp.get("launch") or []) if any(_covers(r, p) for r in roots)]
    return list(dict.fromkeys([str(python), str(interp["real"])] + launch))


def _sbpl_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def split_hide(conf: Confinement) -> tuple:
    """(outer, inner) hidden paths: outer = those that hold a ro or rw tree (denied before the re-allows, so the trees
    inside them stay readable); inner = every other hidden path (denied after the re-allows: unreadable even inside
    a ro tree).  S9 harden round 2 (REPAIR-B open issue): SBPL takes the last matching rule."""
    trees = list(conf.ro) + list(conf.rw)
    outer, inner = [], []
    for h in conf.hide:
        (outer if any(_covers(h, t) for t in trees) else inner).append(h)
    return outer, inner


def sbpl_profile(conf: Confinement) -> str:
    """The sandbox-exec profile of one job.  SBPL applies the LAST matching rule, so the order is: deny reads of the
    home directory, the temporary directories and the hidden paths that hold job trees; allow reads of the ro and rw
    trees; deny reads of every other hidden path (a hidden file inside a ro tree stays unreadable); allow metadata
    reads everywhere."""
    def paths(seq):
        out = []
        for p in seq:
            for v in dict.fromkeys([os.path.abspath(str(p)), _real(p)]):
                out.append(v)
        return list(dict.fromkeys(out))
    home = os.path.realpath(os.path.expanduser("~"))
    outer, inner = split_hide(conf)
    lines = ["(version 1)", "(allow default)", "(deny network*)", "(deny process-fork)", "(deny process-exec)"]
    exes = paths(conf.executables)
    if exes:
        lines.append("(allow process-exec " + " ".join(f"(literal {_sbpl_str(e)})" for e in exes) + ")")
    lines.append("(deny file-write*)")
    rw = paths(conf.rw)
    if rw:
        lines.append("(allow file-write* " + " ".join(f"(subpath {_sbpl_str(p)})" for p in rw) + ")")
    lines.append('(allow file-write-data (literal "/dev/null"))')
    deny = paths([home] + [p for p in MAC_DENY_READ if os.path.exists(p)] + outer)
    lines.append("(deny file-read* " + " ".join(f"(subpath {_sbpl_str(p)})" for p in deny) + ")")
    ro = paths(list(conf.ro) + list(conf.rw))
    if ro:
        lines.append("(allow file-read* " + " ".join(f"(subpath {_sbpl_str(p)})" for p in ro) + ")")
    if inner:                     # never holds a rw tree (split_hide), so the job still reads its own outputs
        lines.append("(deny file-read* " + " ".join(f"(subpath {_sbpl_str(p)})" for p in paths(inner)) + ")")
    lines.append("(allow file-read-metadata)")
    return "\n".join(lines) + "\n"


def bwrap_argv(exe: str, conf: Confinement, env: dict, cwd) -> list:
    argv = [exe, "--die-with-parent", "--new-session", "--unshare-all"]
    for d in SANDBOX_SYSTEM:
        if os.path.islink(d):
            argv += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            argv += ["--ro-bind", d, d]
    argv += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    srcs = []
    for t in conf.ro:
        for s in (os.path.abspath(str(t)), _real(t)):
            if s not in srcs and os.path.exists(s):
                srcs.append(s)
    bound = []
    for s in sorted(srcs, key=len):
        if any(_covers(d, s) for d in SANDBOX_SYSTEM if os.path.isdir(d) and not os.path.islink(d)):
            continue
        argv += ["--ro-bind", s, s]
        bound.append(s)
    for h in conf.hide:
        if os.path.isdir(str(h)) and any(_covers(b, h) for b in bound) and \
                not any(_covers(h, k) for k in list(conf.rw)):
            argv += ["--tmpfs", _real(h)]
    for w in conf.rw:
        argv += ["--bind", _real(w), _real(w)]
    argv += ["--chdir", _real(cwd), "--clearenv"]
    for k, v in sorted(env.items()):
        argv += ["--setenv", k, str(v)]
    return argv + ["--"]


def wrap(iso: Isolation, argv: list, conf: Confinement, env: dict, cwd) -> tuple:
    """(argv, env) of the confined command."""
    env = dict(env)
    if iso.mode == "bwrap":
        return bwrap_argv(iso.exe or "bwrap", conf, env, cwd) + list(argv), {"PATH": SAFE_PATH}
    if iso.mode == "sandbox-exec":
        return [iso.exe or SANDBOX_EXEC, "-p", sbpl_profile(conf)] + list(argv), env
    if iso.mode == "none":
        return list(argv), env
    raise IsolationUnavailable(f"isolation {iso.mode!r} does not run candidate code")


def child_env(extra: Optional[dict] = None) -> dict:
    env = {"PATH": SAFE_PATH, **CHILD_ENV}
    if extra:
        env.update(extra)
    return env


def run(argv: list, *, env: dict, cwd, timeout: float) -> tuple:
    """(returncode, stdout, stderr, wall_s); the whole process group is killed on timeout (returncode 4)."""
    t0 = time.perf_counter()
    kw = {}
    if os.name == "posix":
        kw["start_new_session"] = True
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(cwd), **kw)
    try:
        out, err = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(p.pid, signal.SIGKILL)
            else:  # pragma: no cover
                p.kill()
        except (ProcessLookupError, PermissionError):
            pass
        out, err = p.communicate()
        rc = 4
        err = (err or b"") + b"\nevaluator: wall timeout, process group killed"
    return rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), time.perf_counter() - t0
