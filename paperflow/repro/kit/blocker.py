"""Runtime guard of the untrusted job: meta-path blocker, import guard, audit hook and profile tracer.

    guard = Guard(read_roots=[...], write_roots=[out_dir], candidate_roots=[tree_dir], exempt_roots=[kit, api],
                  protected_roots=[repo], forbidden_callables=[np.linalg.solve, ...])
    guard.install()          # after the trusted setup, before the candidate is imported; phase -> 'candidate'
    guard.phase = "output"   # the driver writes its outputs (writes allowed under write_roots only)
    guard.events             # [{event, action denied|recorded, phase, detail, where}]

Layers (defence in depth; the outer isolation is bwrap / sandbox-exec, set up by the evaluator):
  meta-path blocker   a finder at sys.meta_path[0] refuses any new import of BLOCKED_MODULES (ModuleNotFoundError)
  import guard        builtins.__import__ refuses, for frames in candidate code, every top-level name outside the
                      candidate allow-list (numpy, scipy.sparse, math, cmath, dataclasses, typing, itertools,
                      functools, collections, enum, ai4r_method_api, its own packages) even if already loaded
  audit hook          sys.addaudithook: open() for reading only under read_roots + write_roots, for writing only in
                      phase 'output' under write_roots; socket.*, subprocess.Popen, os.system/exec/spawn/fork/kill,
                      ctypes.*, file-system mutation, gc introspection and sys.settrace/setprofile are denied
                      (PermissionError) and recorded; compile, exec, marshal.load(s), code/function construction,
                      sys._getframe / sys._current_frames (also through the stdlib inspect / traceback frame
                      helpers) and the frame-yielding attributes gi_frame, cr_frame, ag_frame, tb_frame
                      (object.__getattr__ events) are denied when candidate code requests them directly (S9 harden
                      round 5, SEC-3: a frame reaches the driver's Job and its default sink)
  profile tracer      sys.setprofile: a call of a forbidden callable (numpy.linalg solvers, scipy.sparse.linalg,
                      scipy.linalg) whose nearest non-library caller is candidate code, or a call into
                      protected_roots (iescore, paperflow outside the API, ...) made directly from candidate code, is
                      recorded as FORBIDDEN_REFERENCE_CALL (not blocked; the evaluator fails X1 on it)
Audit hooks cannot be removed; the driver ends with os._exit after its outputs are written.
"""
from __future__ import annotations

import builtins
import os
import sys
import threading

try:
    from . import rules as R
except ImportError:                      # staged kit
    import rules as R  # type: ignore

_DENY_EXACT = frozenset({
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.startfile",
    "os.kill", "os.killpg", "os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.symlink", "os.link", "os.truncate",
    "os.chmod", "os.chown", "os.utime", "os.chdir", "os.chflags", "os.lchflags", "os.lchmod", "os.lchown",
    "os.removexattr", "os.setxattr", "os.putenv", "os.unsetenv",
    "sys.addaudithook", "sys.settrace", "sys.setprofile", "sys.remote_exec",
    "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "urllib.Request", "http.client.connect", "ftplib.connect", "smtplib.connect", "poplib.connect", "imaplib.open",
    "telnetlib.Telnet.open", "webbrowser.open", "pickle.find_class",
    "cpython.PyInterpreterState_New", "cpython.run_command", "cpython.run_file",
    "cpython.run_module", "cpython.run_startup", "winreg.OpenKey", "msvcrt.open_osfhandle",
})
_DENY_PREFIX = ("socket.", "ctypes.", "shutil.", "_winapi.", "mmap.", "resource.setrlimit", "signal.pthread_kill",
                "sqlite3.", "os.posix_spawn", "os.spawn", "os.exec")
# denied only when requested directly by candidate code (the import system and the standard library use them)
_CANDIDATE_GATED = frozenset({"compile", "exec", "marshal.loads", "marshal.load", "code.__new__", "function.__new__",
                              "sys._getframe", "sys._current_frames"})
_FRAME_EVENTS = frozenset({"sys._getframe", "sys._current_frames"})
# stdlib frame helpers (inspect.currentframe / stack, traceback.walk_stack / extract_stack) are skipped when looking
# for the requester of a frame event: called directly by candidate code they hand it a frame (typing.TypeVar,
# collections.namedtuple and enum also call sys._getframe; they are not skipped, so those calls stay allowed)
_FRAME_HELPER_FILES = frozenset({"inspect.py", "traceback.py"})
_STDLIB_DIR = os.path.dirname(os.__file__) + os.sep
_NORM_CACHE: dict = {}


def _norm(fn: str) -> str:
    """os.path.normcase(os.path.realpath(fn)), cached (S9 harden round 6, K7: on Windows a code object's file name and
    a root may differ in drive-letter case, separators or an 8.3 short name; on POSIX normcase is the identity)."""
    r = _NORM_CACHE.get(fn)
    if r is None:
        try:
            r = os.path.normcase(os.path.realpath(fn))
        except (OSError, ValueError, TypeError):
            r = os.path.normcase(str(fn))
        if len(_NORM_CACHE) < 100000:
            _NORM_CACHE[fn] = r
    return r


_STDLIB_DIR_N = _norm(os.path.dirname(os.__file__)).rstrip(os.sep) + os.sep


def _frame_helper(fn: str) -> bool:
    if os.path.basename(fn) not in _FRAME_HELPER_FILES:
        return False
    return fn.startswith(_STDLIB_DIR) or (os.path.isabs(fn) and _norm(fn).startswith(_STDLIB_DIR_N))


def _real(p: str) -> str:
    return os.path.realpath(os.path.abspath(p))


def _prefixes(paths) -> tuple:
    out = []
    for p in paths or ():
        if not p:
            continue
        r = _real(str(p))
        out.append(r.rstrip(os.sep) + os.sep)
        rp = os.path.abspath(str(p)).rstrip(os.sep) + os.sep
        if rp not in out:
            out.append(rp)
    return tuple(dict.fromkeys(out))


def interpreter_roots() -> list:
    """Installation prefixes, the stdlib directory and the directories holding numpy and scipy."""
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__)}
    for name in ("numpy", "scipy"):
        m = sys.modules.get(name)
        f = getattr(m, "__file__", None) if m else None
        if f:
            roots.add(os.path.dirname(os.path.dirname(f)))
    return sorted(r for r in roots if r and os.path.isdir(r))


def _unwrap_code(fn):
    seen = 0
    while fn is not None and seen < 10:
        seen += 1
        code = getattr(fn, "__code__", None)
        if code is not None:
            return code
        fn = getattr(fn, "_implementation", None) or getattr(fn, "__wrapped__", None) or getattr(fn, "__func__", None)
    return None


def forbidden_callables() -> list:
    """The numpy/scipy solvers and factorizations candidate code must reach only through Linalg (already-imported
    modules only; nothing is imported here)."""
    out = []
    np_ = sys.modules.get("numpy")
    if np_ is not None:
        nl = getattr(np_, "linalg", None)
        for name in ("solve", "inv", "lstsq", "pinv", "tensorsolve", "tensorinv", "eig", "eigh", "svd", "qr",
                     "cholesky", "det", "slogdet", "matrix_power", "eigvals", "eigvalsh", "cond", "matrix_rank"):
            f = getattr(nl, name, None) if nl else None
            if f is not None:
                out.append((f"numpy.linalg.{name}", f))
    for modname, names in (("scipy.sparse.linalg", ("spsolve", "splu", "spilu", "factorized", "spsolve_triangular",
                                                     "inv", "use_solver", "gmres", "lgmres", "bicg", "bicgstab", "cg",
                                                     "cgs", "qmr", "minres", "lsqr", "lsmr", "gcrotmk", "tfqmr",
                                                     "expm", "eigs", "eigsh", "svds")),
                           ("scipy.linalg", ("solve", "inv", "lu", "lu_factor", "lu_solve", "lstsq", "pinv", "qr",
                                             "cho_factor", "cho_solve", "solve_triangular", "solve_banded", "svd",
                                             "eig", "eigh", "det", "cholesky"))):
        m = sys.modules.get(modname)
        if m is None:
            continue
        for name in names:
            f = getattr(m, name, None)
            if f is not None:
                out.append((f"{modname}.{name}", f))
    return out


class _BlockFinder:
    """sys.meta_path entry refusing new imports of blocked top-level modules once the guard is active."""

    def __init__(self, guard: "Guard"):
        self.guard = guard

    def find_spec(self, fullname, path=None, target=None):
        g = self.guard
        if g.active and fullname.partition(".")[0] in g.blocked:
            g.record("import.blocked", "denied", fullname)
            raise ModuleNotFoundError(f"import of {fullname!r} is blocked in an untrusted job", name=fullname)
        return None

    def find_module(self, fullname, path=None):     # pragma: no cover - legacy protocol
        return None

    def invalidate_caches(self):                    # pragma: no cover
        pass


class Guard:
    def __init__(self, *, read_roots=(), write_roots=(), candidate_roots=(), exempt_roots=(), protected_roots=(),
                 candidate_packages=(), blocked=R.BLOCKED_MODULES, candidate_imports=R.CANDIDATE_IMPORTS,
                 forbidden=None, max_events: int = 2000, tracer: bool = True):
        self.read_prefixes = _prefixes(list(read_roots) + list(write_roots) + list(candidate_roots)
                                       + list(exempt_roots))
        self.write_prefixes = _prefixes(write_roots)
        self.candidate_prefixes = _prefixes(candidate_roots)
        self._candidate_norm = tuple(dict.fromkeys(_norm(p.rstrip(os.sep) or os.sep).rstrip(os.sep) + os.sep
                                                   for p in self.candidate_prefixes))
        self.exempt_prefixes = _prefixes(exempt_roots)
        self.protected_prefixes = _prefixes(protected_roots)
        self.library_prefixes = _prefixes([os.path.dirname(os.path.dirname(getattr(sys.modules.get(n), "__file__", "")
                                                                            or "")) for n in ("numpy", "scipy")
                                           if sys.modules.get(n) is not None])
        self.candidate_packages = frozenset(candidate_packages)
        self.blocked = frozenset(blocked)
        self.candidate_imports = frozenset(candidate_imports) | self.candidate_packages
        fl = forbidden if forbidden is not None else forbidden_callables()
        self.forbidden_codes = {}
        self._forbidden_ids: dict = {}          # id(code) -> name (identity: equal code objects of other files differ)
        self._forbidden_keep: list = []         # keeps each code object alive, so its id is never reused
        for name, f in fl:
            c = _unwrap_code(f)
            if c is not None:
                self.forbidden_codes[c] = name
                self._forbidden_ids[id(c)] = name
                self._forbidden_keep.append(c)
        self.events: list = []
        self.counts: dict = {}
        self.max_events = int(max_events)
        self.truncated = False
        self.phase = "setup"
        self.active = False
        self.timed_out = False
        self.installed = {"blocker": False, "import_guard": False, "audit_hook": False, "tracer": False}
        self._want_tracer = bool(tracer)
        self._tls = threading.local()
        self._orig_import = None
        self._flagged: set = set()
        # id(code) -> (code, category): keyed by identity, because code objects compare equal across files (the
        # same body, name and first line in a candidate file and in a trusted one must not share a category); the
        # stored code keeps its id from being reused
        self._code_cat: dict = {}

    # ------------------------------------------------------------------ events
    def record(self, event: str, action: str, detail: str, where=None) -> None:
        self.counts[event] = self.counts.get(event, 0) + 1
        if len(self.events) >= self.max_events:
            self.truncated = True
            return
        self.events.append({"event": event, "action": action, "phase": self.phase, "detail": str(detail)[:600],
                            "where": where})

    def _where(self, depth: int = 2):
        try:
            f = sys._getframe(depth)
        except ValueError:
            return None
        cand = None
        while f is not None:
            fn = f.f_code.co_filename
            if self._is_candidate_file(fn):
                cand = f"{fn}:{f.f_lineno}"
                break
            f = f.f_back
        return cand

    # ------------------------------------------------------------------ classification
    def _is_candidate_file(self, fn: str) -> bool:
        """fn lies under a candidate root: the raw prefix test, else (K7) both sides through normcase(realpath(.))."""
        if not fn or not self.candidate_prefixes:
            return False
        if fn.startswith(self.candidate_prefixes):
            return True
        # '<frozen ...>', '<string>' and other relative names are never resolved against the working directory
        return os.path.isabs(fn) and _norm(fn).startswith(self._candidate_norm)

    def _readable(self, path: str) -> bool:
        p = _real(path)
        return (p + os.sep).startswith(self.read_prefixes) or p.startswith(self.read_prefixes)

    def _writable(self, path: str) -> bool:
        p = _real(path)
        return p.startswith(self.write_prefixes)

    # ------------------------------------------------------------------ audit hook
    def _hook(self, event: str, args) -> None:
        if not self.active:
            return
        if getattr(self._tls, "busy", False):
            return
        self._tls.busy = True
        try:
            self._check(event, args)
        finally:
            self._tls.busy = False

    def _check(self, event: str, args) -> None:
        if event == "object.__getattr__":       # first: the profile tracer's f_code reads raise it on every call
            name = args[1] if len(args) > 1 else None
            if name in R.FRAME_GETATTR_AUDITED:
                caller = sys._getframe(2)
                fn = caller.f_code.co_filename if caller is not None else ""
                if self._is_candidate_file(fn):
                    self.record("frame.access", "denied", f".{name}", f"{fn}:{caller.f_lineno}")
                    raise PermissionError(f"untrusted job: .{name} from candidate code is not allowed")
            return
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            if path is None or isinstance(path, int):
                return
            try:
                p = os.fsdecode(path)
            except (TypeError, ValueError):
                p = str(path)
            m = mode if isinstance(mode, str) else ""
            fl = flags if isinstance(flags, int) else 0
            writing = any(c in m for c in "wax+") or bool(fl & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND
                                                                | os.O_TRUNC))
            if writing:
                if self.phase == "output" and self._writable(p):
                    return
                self.record("open.write", "denied", p, self._where(3))
                raise PermissionError(f"untrusted job: writing {p!r} is not allowed")
            if self._readable(p):
                return
            self.record("open.read", "denied", p, self._where(3))
            raise PermissionError(f"untrusted job: reading {p!r} is not allowed")
        if event in _CANDIDATE_GATED:
            caller = sys._getframe(2)
            if event in _FRAME_EVENTS:
                while caller is not None and _frame_helper(caller.f_code.co_filename):
                    caller = caller.f_back
            fn = caller.f_code.co_filename if caller is not None else ""
            if self._is_candidate_file(fn):
                self.record(event, "denied", repr(args[-1])[:200] if args else "", f"{fn}:{caller.f_lineno}")
                raise PermissionError(f"untrusted job: {event} from candidate code is not allowed")
            return
        if event in ("sys.setprofile", "sys.settrace") and self.timed_out:
            return                               # CPython drops the tracer when the timeout fires inside it
        if event in _DENY_EXACT or event.startswith(_DENY_PREFIX):
            self.record(event, "denied", repr(args)[:300], self._where(3))
            raise PermissionError(f"untrusted job: {event} is not allowed")

    # ------------------------------------------------------------------ import guard
    def _guarded_import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if self.active and self.phase == "candidate" and level == 0:
            try:
                caller = sys._getframe(1)
            except ValueError:
                caller = None
            fn = caller.f_code.co_filename if caller is not None else ""
            if self._is_candidate_file(fn):
                top = name.partition(".")[0]
                ok = top in self.candidate_imports and top not in self.blocked
                if top == "scipy":
                    ok = name == R.SCIPY_ALLOWED_PREFIX or name.startswith(R.SCIPY_ALLOWED_PREFIX + ".") or \
                        (name == "scipy" and bool(fromlist) and set(fromlist) <= {"sparse"})
                if not ok:
                    self.record("import.denied", "denied", name, f"{fn}:{caller.f_lineno}")
                    raise ImportError(f"import of {name!r} is not allowed for candidate code")
        return self._orig_import(name, globals, locals, fromlist, level)

    # ------------------------------------------------------------------ profile tracer
    def _protected_file(self, fn: str) -> bool:
        """True when fn lies under a protected root and the most specific root holding it is protected, not exempt:
        the dev kit's trusted root (<kit>/trusted_root, protected) counts although the kit around it is exempt, as the
        evaluator's sibling trusted root does, while a kit inside a protected repository stays exempt (S9 harden
        round 1, FIX-B open issue: FORBIDDEN_REFERENCE_CALL was not recorded in dev_check)."""
        p = max((len(x) for x in self.protected_prefixes if fn.startswith(x)), default=0)
        if not p:
            return False
        e = max((len(x) for x in self.exempt_prefixes if fn.startswith(x)), default=0)
        return p > e

    def _category(self, code) -> int:
        ent = self._code_cat.get(id(code))
        if ent is not None and ent[0] is code:
            return ent[1]
        fn = code.co_filename or ""
        if id(code) in self._forbidden_ids:
            c = 1
        elif self.protected_prefixes and self._protected_file(fn) and not self._is_candidate_file(fn):
            c = 2
        else:
            c = 0
        self._code_cat[id(code)] = (code, c)
        return c

    def _profile(self, frame, event, arg):
        if event != "call" or self.phase != "candidate":
            return
        cat = self._category(frame.f_code)
        if cat == 0:
            return
        caller = frame.f_back
        if cat == 1:            # skip library frames (numpy dispatch wrappers) to the effective caller
            while caller is not None and caller.f_code.co_filename.startswith(self.library_prefixes):
                caller = caller.f_back
        if caller is None or not self._is_candidate_file(caller.f_code.co_filename):
            return
        name = self._forbidden_ids.get(id(frame.f_code)) or f"{frame.f_code.co_filename}:{frame.f_code.co_name}"
        key = (name, caller.f_code.co_filename, caller.f_lineno)
        if key in self._flagged:
            self.counts["FORBIDDEN_REFERENCE_CALL"] = self.counts.get("FORBIDDEN_REFERENCE_CALL", 0) + 1
            return
        self._flagged.add(key)
        self.record("FORBIDDEN_REFERENCE_CALL", "recorded", name, f"{caller.f_code.co_filename}:{caller.f_lineno}")

    # ------------------------------------------------------------------ install
    def install(self) -> "Guard":
        sys.meta_path.insert(0, _BlockFinder(self))
        self.installed["blocker"] = True
        self._orig_import = builtins.__import__
        builtins.__import__ = self._guarded_import
        self.installed["import_guard"] = True
        self.phase = "candidate"
        if self._want_tracer:                # before the hook: the hook denies sys.setprofile once active
            sys.setprofile(self._profile)
            self.installed["tracer"] = True
        sys.addaudithook(self._hook)
        self.installed["audit_hook"] = True
        self.active = True
        return self

    def summary(self) -> dict:
        return {"installed": all(self.installed[k] for k in ("blocker", "import_guard", "audit_hook")),
                "blocker": self.installed["blocker"], "import_guard": self.installed["import_guard"],
                "audit_hook": self.installed["audit_hook"], "tracer": self.installed["tracer"],
                "read_roots": list(self.read_prefixes), "write_roots": list(self.write_prefixes),
                "blocked_modules": sorted(self.blocked)}
