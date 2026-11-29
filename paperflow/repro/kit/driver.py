"""Trusted driver of one untrusted job: set up, install the guard, import the candidate, run, write outputs.

    python -I -B -X pycache_prefix=/nonexistent-<rand> <kit>/driver.py \
        --tree <frozen methods/<paper_id>> --case <case.json> --entry <matrix_id> --opts <job.json> --out <dir> \
        [--probe <points.npz>] [--state <state.json>] [--timeout S] [--trusted-root <repo>]
    (in the repository also: python -m paperflow.repro.kit.driver ...)

--opts is an ai4r-s9-job/1 document (schema/job.v1.schema.json): component {id, kind, entry 'pkg.mod:Class' or
'library:<family>'}, problem {family, options} (iteration schemes), solve_with (formulations), carriers + coupling
(coordinators), x0_rule, optional x0_vector, solve_opts, limits.timeout_s.  --entry must equal job.entry.
  x0_vector (interface I3)  file name of a 1-D float64 .npy next to the job file: for iteration schemes and
                            formulations the start is that vector instead of the x0_rule start; outcome.json says
                            which (x0_source 'vector' | 'rule'; null for coordinators, case transforms and probes)
  carriers[name].family     passed to the factory as options['family'] and checked there (CARRIER_FAMILIES)
Parameter logging (interface I1): outcome.json carries accessed_params (case.param reads, coordinator coupling.param /
coupling.params reads) and defaulted_params (every read for which candidate code received a default instead of a
case or card value; always a sorted list, [] when none):
  <key>                                     ResolvedCase.param(key, default), coupling.param(key, default) or
                                            coupling.params.get(key, default) with the key absent
  opts.constant:<name> / opts.choice:<name> SolveOpts.constant(name, default) / choice(name, default), or
                                            opts.constants.get(name, d) / opts.choices.get(name, d), name absent
  case.carriers.coupling[<id>].params:<n>   a coupling unit's params.get(n, default) with n absent (ResolvedCase;
  coupling.units[<id>].params:<n>           CouplingSpec); reads of present unit params stay unlogged
  and (S9 harden round 5, SEC-3) every question the API answers about an absent name, because the answer selects a
  fallback: has_param(key), `key in case.param_keys`, `key in case` for a parameter key, `name in opts.constants` /
  `name in opts.choices`, `key in coupling.params`, `name in unit['params']`, and param / constant / choice /
  mapping[name] reads without a default (recorded before their KeyError, so catching it hides nothing).
The driver installs a default sink in the API before the candidate is imported (api.case._install_default_sink), so a
default read on an object the candidate built itself (SolveOpts.from_json, case.derive(...)) is listed too.
The parameter records themselves are not part of the case view (S9 harden round 7, SEC-1: case['params'], dict(case)
and the plain-dict export reach no record), so every value a candidate reads goes through param(key).
The sink is the private Job._default_sink (a candidate cannot name it: S2 PRIVATE_ATTRIBUTE; the frame and module
routes that would reach it without a name are S2 FRAME_ACCESS / MODULE_TRAVERSAL and denied at run time by the guard).

Patching (S9 harden round 6, K6): the harness objects handed to candidate code (the trusted Problem or the Problem
around the formulation, Trace, Linalg, ResolvedCase, CouplingSpec, the CarrierSolves) are sealed (api errors._seal):
setting or deleting a public attribute of one raises AttributeError.  Classes and modules cannot be sealed without a
metaclass, so the driver snapshots the API's classes and module dicts, numpy, scipy.sparse and the standard modules
its own output phase uses right after the guard is installed and compares them after the candidate phase: an
attribute that was replaced, added to an API class or removed is an audit event CLASS_PATCH (X1 fails); the static
scan's S2 CLASS_PATCH refuses the assignments it can see.

Order (the design's job contract):
  1 setup      parse and validate job and case, load the API (staged ai4r_method_api, else paperflow.repro.api; one
               module under both names), numpy/scipy warm-up, build the trusted objects: Problem via the problem
               factory (staged ai4r_problems, else paperflow.repro.problems: build(family, case, options) -> Problem,
               carrier_solve(carrier, case, options) -> CarrierSolve), CouplingSpec, ResolvedCase
  2 guard      blocker.Guard.install(): meta-path blocker, import guard, audit hook, profile tracer
  3 candidate  import the entry from --tree, run it under a timer with stdout captured
  4 output     trace.npz (deterministic bytes), outcome.json, counters.json, audit_events.json (probe mode also
               probe.npz + probe.json); one line `AI4R_SHA256 <hex> <path>` per file on stdout
Exit codes: 0 ran (converged or not), 2 usage / invalid job, 3 component error (import failure, exception, invalid
Outcome), 4 timeout, 5 harness setup error.  A timeout writes the outputs with status 'timeout' on every platform
(SIGALRM through setitimer on POSIX, a watchdog thread and _thread.interrupt_main on Windows: _arm_timer); only a
candidate that swallows the timeout three times, or (Windows) stays in one C call for HARD_GRACE_S more seconds, is
ended by os._exit(4) without outputs.  error.where is 'relpath:line' relative to --tree with '/' on every host.

Probe mode (--probe points.npz with X [m, n] and optional want_J [m]): instantiates the formulation and returns F and
J at the given points (probe.npz: X, F [m, neq], ok [m], J_indptr [m, n+1], J_indices, J_data, J_offsets [m+1],
J_shape, x0__<rule>) plus layout, eq_blocks and eq_refs in probe.json.
Case transforms: apply() writes case_out.json; with --state, StateMap.back(state) is written as outcome.state.
"""
from __future__ import annotations

import os
import sys

if __name__ == "__main__":                     # bytecode isolation before anything else is imported
    sys.dont_write_bytecode = True
    if not sys.pycache_prefix:
        sys.pycache_prefix = os.path.join(os.path.sep, "nonexistent-ai4r-s9-pyc-" + os.urandom(8).hex())

import _thread  # noqa: E402
import argparse  # noqa: E402
import copyreg  # noqa: E402
import hashlib  # noqa: E402
import importlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import platform  # noqa: E402
import re  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import zipfile  # noqa: E402,F401  (pre-imported for the output phase)
from pathlib import Path  # noqa: E402

KIT_DIR = Path(__file__).resolve().parent
if __package__:
    from . import blocker, rules  # noqa: E402
else:
    if str(KIT_DIR) not in sys.path:
        sys.path.insert(0, str(KIT_DIR))
    import blocker  # type: ignore  # noqa: E402
    import rules  # type: ignore  # noqa: E402

R = rules
LIB_PREFIX = "library:"


class UsageError(Exception):
    pass


class HarnessError(Exception):
    pass


class JobTimeout(BaseException):
    pass


# ======================================================================================================== setup
def repo_root():
    """The repository root when this file lives in <repo>/paperflow/repro/kit, else None."""
    cand = KIT_DIR.parents[2] if len(KIT_DIR.parents) > 2 else None
    if cand is not None and (cand / "paperflow" / "repro" / "__init__.py").is_file():
        return cand
    return None


def _add_path(p) -> None:
    s = str(p)
    if s not in sys.path:
        sys.path.insert(0, s)


def load_api():
    """The method API as one module object reachable as `ai4r_method_api` and `paperflow.repro.api`."""
    staged = (KIT_DIR / "ai4r_method_api" / "__init__.py").is_file()
    if staged:
        _add_path(KIT_DIR)
        base = "ai4r_method_api"
    else:
        root = repo_root()
        if root is None:
            raise HarnessError("no ai4r_method_api next to the driver and no repository around it")
        _add_path(root)
        base = "paperflow.repro.api"
    api = importlib.import_module(base)
    mods = {base: api}
    for sub in api.SUBMODULES:
        mods[f"{base}.{sub}"] = importlib.import_module(f"{base}.{sub}")
    other = "paperflow.repro.api" if base == "ai4r_method_api" else "ai4r_method_api"
    for name, m in list(mods.items()):
        sys.modules.setdefault(other + name[len(base):], m)
    return api


def load_schema():
    staged = (KIT_DIR / "ai4r_schema" / "__init__.py").is_file()
    try:
        if staged:
            _add_path(KIT_DIR)
            return importlib.import_module("ai4r_schema")
        return importlib.import_module("paperflow.repro.schema")
    except ImportError:
        return None


def problem_factory():
    for name in ("ai4r_problems", "paperflow.repro.problems"):
        try:
            m = importlib.import_module(name)
        except ImportError:
            continue
        if hasattr(m, "build") or hasattr(m, "carrier_solve"):
            return m
    return None


def warm_up(api) -> None:
    """Exercise numpy/scipy paths the API uses so nothing is imported lazily after the guard."""
    import numpy as np
    la = api.Linalg()
    A = np.array([[4.0, 1.0], [1.0, 3.0]])
    la.factorize(A).solve(np.array([1.0, 2.0]))
    _ = (A @ A, A.T, np.linalg.norm(A), np.max(np.abs(A)), np.isfinite(A).all())
    t = api.Trace()
    t.iterate(0, [1.0, 2.0], lam=0.1, aux={"a": [1.0]}, s=1.0)
    t.event("warm", v=1.0)
    t.to_npz_bytes()
    api.npz_bytes({"z": np.zeros((1, 1))})
    json.dumps({"a": [1.5, None]})
    traceback.format_exception_only(ValueError, ValueError("x"))
    interpreter_info()
    try:
        la.factorize(np.zeros((2, 2)))
    except api.LinalgError:
        pass


_INTERP: dict = {}


def interpreter_info() -> dict:
    """Interpreter and library versions (computed once in setup: platform.platform() reads system files)."""
    if _INTERP:
        return dict(_INTERP)
    np_ = sys.modules.get("numpy")
    sp_ = sys.modules.get("scipy")
    _INTERP.update({"python": platform.python_version(), "numpy": getattr(np_, "__version__", "?"),
                    "scipy": getattr(sp_, "__version__", "?"), "platform": platform.platform(),
                    "executable": sys.executable, "isolated": bool(sys.flags.isolated)})
    return dict(_INTERP)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _jsonable(x, depth=0):
    if depth > 6:
        return repr(x)[:200]
    if x is None or isinstance(x, (bool, str)):
        return x if not isinstance(x, str) else x[:2000]
    if isinstance(x, int):
        return int(x)
    try:
        import numpy as np
        if isinstance(x, np.generic):
            x = x.item()
        elif isinstance(x, np.ndarray):
            x = x.tolist() if x.size <= 1000 else f"<array shape {x.shape}>"
    except ImportError:  # pragma: no cover
        pass
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, (list, tuple)):
        return [_jsonable(v, depth + 1) for v in list(x)[:1000]]
    if isinstance(x, dict):
        return {str(k)[:100]: _jsonable(v, depth + 1) for k, v in list(x.items())[:200]}
    if isinstance(x, (int, float, str, bool)):
        return x
    return repr(x)[:200]


def _entry_parts(entry: str) -> tuple:
    if entry.startswith(LIB_PREFIX):
        return None, entry[len(LIB_PREFIX):]
    if entry.startswith("manifest:"):
        raise UsageError(f"entry {entry!r} names a component only: resolve it from method.yaml (kit/dev_check.py "
                         "does) before running the driver")
    mod, _, cls = entry.partition(":")
    if not mod or not cls:
        raise UsageError(f"entry {entry!r} is not 'pkg.module:Class' or 'library:<family>'")
    return mod, cls


PATCH_MODULES = ("numpy", "numpy.linalg", "numpy.lib", "numpy.lib.format", "scipy.sparse", "scipy.sparse.linalg",
                 "math", "cmath", "copy", "json", "zipfile", "io", "hashlib", "struct", "types", "dataclasses",
                 "functools", "itertools", "collections", "operator", "typing", "enum", "builtins")
_PATCH_SKIP = frozenset({"_abc_impl", "__protocol_attrs__", "__non_callable_proto_members__", "__abstractmethods__",
                         "__parameters__", "__annotations__", "__weakref__", "__dict__", "__doc__",
                         "__callable_proto_members_only__", "__subclasshook__"})


def patch_snapshot(api) -> dict:
    """{(kind, owner name): (live dict, shallow copy)} of the API's modules and classes (and library.RULES), and of
    PATCH_MODULES: what candidate code could patch for the rest of the process (K6).

    S9 harden round 7 (FP-4): the standard library caches a class's slot names in the class itself the first time an
    instance is copied (copyreg._slotnames stores __slotnames__; copy.deepcopy reaches it through dataclasses.asdict of
    a candidate dataclass holding a Layout); the cache is filled here for every API class before the copy is taken,
    so an honest copy changes nothing the check compares, while a replaced __slotnames__ is still a patch."""
    snap = {}
    base = api.__name__
    mods = [api] + [sys.modules.get(f"{base}.{sub}") for sub in api.SUBMODULES]
    for m in mods:
        if m is None:
            continue
        snap[("api-module", m.__name__)] = (m.__dict__, dict(m.__dict__))
        for name, obj in list(m.__dict__.items()):
            if isinstance(obj, type) and getattr(obj, "__module__", "").startswith(base) \
                    and not getattr(obj, "_is_protocol", False):
                try:
                    copyreg._slotnames(obj)               # the cache a later copy would add (FP-4)
                except Exception:                         # noqa: BLE001 - a class copyreg cannot inspect stays as is
                    pass
                snap.setdefault(("api-class", f"{obj.__module__}.{obj.__qualname__}"), (obj.__dict__, dict(obj.__dict__)))
    lib = getattr(api, "library", None)
    if isinstance(getattr(lib, "RULES", None), dict):
        snap[("api-class", f"{base}.library.RULES")] = (lib.RULES, dict(lib.RULES))
    for name in PATCH_MODULES:
        m = sys.modules.get(name)
        if m is not None:
            snap[("module", name)] = (m.__dict__, dict(m.__dict__))
    return snap


def patch_changes(snap) -> list:
    """Names whose binding changed since patch_snapshot: replaced or removed anywhere; added only on an API class
    (a new module attribute is an import's normal effect)."""
    out = []
    missing = object()
    for (kind, owner), (live, before) in sorted(snap.items()):
        now = dict(live)
        for k, v in before.items():
            if k in _PATCH_SKIP:
                continue
            if now.get(k, missing) is not v:
                out.append(f"{owner}.{k} {'removed' if k not in now else 'replaced'}")
        if kind == "api-class":
            out += [f"{owner}.{k} added" for k in sorted(set(now) - set(before), key=str) if k not in _PATCH_SKIP]
    return out


class Job:
    def __init__(self, args):
        self.args = args
        self.out = Path(args.out).resolve()
        self.tree = Path(args.tree).resolve() if args.tree else None
        self.case_path = Path(args.case).resolve()
        self.opts_path = Path(args.opts).resolve()
        self.probe_path = Path(args.probe).resolve() if args.probe else None
        self.state_path = Path(args.state).resolve() if args.state else None
        self.job = None
        self.case_doc = None
        self.api = None
        self.guard = None
        self.status = "ok"
        self.error = None
        self.outcome = None
        self.trace = None
        self.state = None
        self.extra_files = {}
        self.probe_doc = None
        self.stdout_tail = ""
        self.counter_sources = []
        self.case_obj = None
        self.coupling = None
        self.x0_vector = None
        self.x0_source = None
        self.notes = []
        self.opts = None
        self._default_sink: set = set()       # every defaulted read in this process once the guard is installed
        self._patch_snap = None               # K6: API classes / modules before the candidate phase
        self.t0 = time.perf_counter()

    # ------------------------------------------------------------------ setup
    def setup(self):
        a = self.args
        try:
            case_bytes = self.case_path.read_bytes()
            self.job = json.loads(self.opts_path.read_text(encoding="utf-8"))
            self.case_doc = json.loads(case_bytes.decode("utf-8"))
        except (OSError, ValueError) as e:
            raise UsageError(f"cannot read job or case: {e}") from None
        if a.trusted_root:
            root = Path(a.trusted_root).resolve()
            _add_path(root)
            if (root / "iescore" / "iescore").is_dir():
                _add_path(root / "iescore")
        elif repo_root() is not None and not (KIT_DIR / "ai4r_method_api").is_dir():
            root = repo_root()
            _add_path(root)
            if (root / "iescore" / "iescore").is_dir():
                _add_path(root / "iescore")
        schema = load_schema()
        if schema is not None:
            errs = schema.validate(self.job, "job")
            if errs:
                raise UsageError("job: " + "; ".join(errs[:5]))
            if self.job.get("schema") != "ai4r-s9-job/1":
                raise UsageError("--opts is not an ai4r-s9-job/1 document")
            errs = schema.validate(self.case_doc, "case")
            if errs:
                raise UsageError("case: " + "; ".join(errs[:5]))
        if self.job.get("entry") != a.entry:
            raise UsageError(f"--entry {a.entry!r} != job.entry {self.job.get('entry')!r}")
        self.out.mkdir(parents=True, exist_ok=True)
        want = (self.job.get("inputs") or {}).get("case_sha256")
        if want and want != _sha(case_bytes):
            raise UsageError("case.json does not match job.inputs.case_sha256")
        mode = "probe" if self.probe_path else self.job.get("mode", "run")
        self.mode = mode
        comp = self.job["component"]
        self.kind = comp["kind"]
        self.mod, self.cls = _entry_parts(comp["entry"])
        if self.mod is not None and self.tree is None:
            raise UsageError("--tree is required for a candidate entry")
        if mode == "probe" and self.kind != "formulation":
            raise UsageError("probe mode is defined for formulation components")
        self.api = load_api()
        warm_up(self.api)
        api = self.api
        self.opts = api.SolveOpts.from_json(self.job["solve_opts"])
        self.case_obj = api.ResolvedCase(self.case_doc)
        factory = problem_factory()
        self.prob = None
        self.sub = None
        self.coupling = None
        if self.kind == "iteration_scheme":
            pr = self.job.get("problem")
            if not pr:
                raise UsageError("an iteration_scheme job needs job.problem {family, options}")
            if factory is None or not hasattr(factory, "build"):
                raise HarnessError("no problem factory (ai4r_problems / paperflow.repro.problems) for "
                                   f"{pr['family']}")
            self.prob = factory.build(pr["family"], self.case_doc, pr.get("options") or {})
            if not isinstance(self.prob, api.Problem):
                raise HarnessError(f"problem factory returned {type(self.prob).__name__}, not an API Problem")
            self.prob.x0(self.job["x0_rule"])
        elif self.kind == "coordinator":
            carriers = self.job.get("carriers") or {}
            cp = self.job.get("coupling")
            if not carriers or not cp:
                raise UsageError("a coordinator job needs job.carriers and job.coupling")
            if factory is None or not hasattr(factory, "carrier_solve"):
                raise HarnessError("no carrier_solve in the problem factory")
            self.sub = {}
            for name, spec in sorted(carriers.items()):
                # the job's carrier family goes to the factory, which refuses a family that does not serve `name`
                opts_c = dict(spec.get("options") or {}, family=spec["family"])
                cs = factory.carrier_solve(name, self.case_doc, opts_c)
                if not isinstance(cs, api.CarrierSolve):
                    raise HarnessError(f"carrier_solve({name}) returned {type(cs).__name__}")
                self.sub[name] = cs
            units = (self.case_doc.get("carriers") or {}).get("coupling") or []
            self.coupling = api.CouplingSpec(units, api.Layout.from_json(cp["layout"]), cp["x0"], cp.get("params"),
                                             case=self.case_obj)
        elif self.kind == "formulation":
            if self.mode == "run" and not self.job.get("solve_with"):
                raise UsageError("a formulation run needs job.solve_with (library rule or scheme component)")
        self._load_x0_vector()
        if self.probe_path is not None:
            import numpy as np
            with np.load(self.probe_path, allow_pickle=False) as z:
                self.points = np.array(z["X"], dtype=float)
                self.want_J = np.array(z["want_J"], dtype=bool) if "want_J" in z.files else \
                    np.full(self.points.shape[0], bool((self.job.get("probe") or {}).get("want_J", True)))
        if self.state_path is not None:
            self.state_in = api.CanonicalState.from_json(json.loads(self.state_path.read_text(encoding="utf-8")))
        if self.tree is not None:
            _add_path(self.tree)

    def _load_x0_vector(self):
        """job.x0_vector (interface I3): a 1-D float64 .npy in the job file's directory, read in setup."""
        name = self.job.get("x0_vector")
        if name is None:
            if self.kind in ("iteration_scheme", "formulation") and self.mode == "run":
                self.x0_source = "rule"
            return
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\.npy", name):
            raise UsageError(f"x0_vector {name!r} is not a plain .npy file name")
        if self.kind not in ("iteration_scheme", "formulation"):
            raise UsageError(f"x0_vector is defined for iteration schemes and formulations, not {self.kind}")
        import numpy as np
        path = self.opts_path.parent / name
        try:
            v = np.load(path, allow_pickle=False)
        except (OSError, ValueError) as e:
            raise UsageError(f"cannot read x0_vector {name}: {e}") from None
        if not isinstance(v, np.ndarray) or v.ndim != 1 or v.dtype != np.float64 or not np.all(np.isfinite(v)):
            raise UsageError(f"x0_vector {name} must be a finite 1-D float64 array")
        if self.prob is not None and v.size != self.prob.n:
            raise UsageError(f"x0_vector {name} has {v.size} entries, the problem has {self.prob.n} unknowns")
        v = v.copy()
        v.setflags(write=False)
        if self.mode == "run":
            self.x0_vector = v
            self.x0_source = "vector"

    def _start(self, prob):
        """The start of a scheme or formulation run: job.x0_vector when given, else prob.x0(job.x0_rule)."""
        if self.x0_vector is None:
            return prob.x0(self.job["x0_rule"])
        if self.x0_vector.size != prob.n:
            raise ValueError(f"x0_vector has {self.x0_vector.size} entries but the layout has {prob.n} unknowns")
        return self.x0_vector.copy()

    # ------------------------------------------------------------------ guard
    def install_guard(self):
        sink_hook = getattr(getattr(self.api, "case", None), "_install_default_sink", None)
        if sink_hook is not None:                 # interface I1: defaults on objects the candidate builds itself
            sink_hook(self._default_sink)
        api_dir = Path(self.api.__file__).resolve().parent
        exempt = [str(KIT_DIR), str(api_dir)]
        protected = []
        root = Path(self.args.trusted_root).resolve() if self.args.trusted_root else repo_root()
        if root is not None:
            protected.append(str(root))
        inputs = [str(self.case_path), str(self.opts_path)] + \
            ([str(self.probe_path)] if self.probe_path else []) + ([str(self.state_path)] if self.state_path else [])
        cand_pkgs = set()
        if self.tree is not None and self.tree.is_dir():
            for p in self.tree.iterdir():
                if p.is_dir() and p.name not in ("tests", "__pycache__"):
                    cand_pkgs.add(p.name)
                elif p.suffix == ".py":
                    cand_pkgs.add(p.stem)
        if sys.pycache_prefix:                    # bytecode lookups under a nonexistent prefix (nothing to leak)
            inputs.append(sys.pycache_prefix)
        self.guard = blocker.Guard(read_roots=blocker.interpreter_roots() + inputs, write_roots=[str(self.out)],
                                   candidate_roots=[str(self.tree)] if self.tree else [], exempt_roots=exempt,
                                   protected_roots=protected, candidate_packages=cand_pkgs,
                                   tracer=not self.args.no_tracer)
        self.guard.install()
        try:
            self._patch_snap = patch_snapshot(self.api)
        except Exception as e:                    # noqa: BLE001 - never blocks the job; recorded
            self.notes.append(f"patch snapshot failed: {type(e).__name__}: {e}"[:300])

    def check_patches(self):
        """K6: one audit event CLASS_PATCH per class or module attribute the candidate phase replaced, removed or added."""
        if self._patch_snap is None or self.guard is None:
            return
        for what in patch_changes(self._patch_snap)[:50]:
            self.guard.record("CLASS_PATCH", "recorded", what)

    # ------------------------------------------------------------------ candidate phase
    def _load_class(self):
        if self.mod is None:
            return None
        m = importlib.import_module(self.mod)
        cls = getattr(m, self.cls, None)
        if cls is None:
            raise AttributeError(f"{self.mod} has no {self.cls}")
        return cls

    def _scheme(self, comp):
        api = self.api
        if comp["entry"].startswith(LIB_PREFIX):
            return api.library.get_rule(comp["entry"][len(LIB_PREFIX):])
        mod, cls = _entry_parts(comp["entry"])
        return getattr(importlib.import_module(mod), cls)()

    def _seal(self, *objs):
        seal = getattr(getattr(self.api, "errors", None), "_seal", None)
        if seal is not None:                      # an older staged API has no seal: nothing to do
            seal(*objs)

    def run_candidate(self):
        api = self.api
        la = api.Linalg()
        self._seal(la, self.case_obj, self.coupling, *(self.sub or {}).values())
        if self.kind == "iteration_scheme":
            comp = self._scheme(self.job["component"])
            x0 = self._start(self.prob)
            self.trace = api.Trace(self.prob, la)
            self.trace.bind_start(x0)
            self.counter_sources = [self.prob, la]
            self._seal(self.prob, self.trace)
            out = comp.solve(self.prob, x0.copy(), self.opts, self.trace, la)
            self._take(out)
            try:                                  # trusted problem: a failure here is not the candidate's
                self.state = self.prob.to_canonical(out.x)
            except Exception as e:                # noqa: BLE001
                self.notes.append(f"to_canonical of the trusted problem failed: {type(e).__name__}: {e}"[:300])
        elif self.kind == "formulation":
            form = self._load_class()(self.case_obj)
            prob = api.Problem.from_formulation(form, id=f"formulation:{self.job['component']['id']}")
            self.form_prob = prob
            self._seal(prob)
            if self.mode == "probe":
                self._probe(form, prob)
                return
            sw = self.job["solve_with"]
            if "library" in sw:
                solver = api.library.get_rule(sw["library"], sw.get("params") or None) if sw.get("params") \
                    else api.library.get_rule(sw["library"])
            else:
                solver = self._scheme(sw["component"])
            x0 = self._start(prob)
            self.trace = api.Trace(prob, la)
            self.trace.bind_start(x0)
            self.counter_sources = [prob, la]
            self._seal(prob, self.trace)
            out = solver.solve(prob, x0.copy(), self.opts, self.trace, la)
            self._take(out)
            self.state = prob.to_canonical(out.x)
        elif self.kind == "coordinator":
            comp = self._load_class()()
            sources = {f"carrier:{n}": cs for n, cs in self.sub.items()}
            self.trace = api.Trace(None, la, sources=sources, layout=self.coupling.layout)
            self.trace.bind_start(self.coupling.x0)
            self.counter_sources = [la] + list(self.sub.values())
            self._seal(self.trace)
            out = comp.solve(dict(self.sub), self.coupling, self.opts, self.trace)
            self._take(out)
            try:
                self.state = api.state_from_x(self.coupling.layout, out.x)
            except api.ApiError:
                self.state = None
        elif self.kind == "case_transform":
            comp = self._load_class()()
            res = comp.apply(self.case_obj)
            if not (isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], api.ResolvedCase)):
                raise TypeError("CaseTransform.apply must return (ResolvedCase, StateMap)")
            new_case, smap = res
            self.extra_files["case_out.json"] = json.dumps(new_case._to_dict(), sort_keys=True, indent=1).encode()
            self.trace = api.Trace()
            if self.state_path is not None:
                st = smap.back(self.state_in)
                if not isinstance(st, api.CanonicalState):
                    raise TypeError("StateMap.back must return a CanonicalState")
                self.state = st
            self.outcome = None
        if self.state is not None and not isinstance(self.state, api.CanonicalState):
            raise TypeError("to_canonical must return a CanonicalState")

    def _take(self, out):
        if not isinstance(out, self.api.Outcome):
            raise TypeError(f"the component returned {type(out).__name__}, not an Outcome")
        self.outcome = out
        self.trace.bind_outcome(out.x)

    def _probe(self, form, prob):
        import numpy as np
        api = self.api
        m = self.points.shape[0]
        n, neq = prob.n, prob.m
        F = np.full((m, neq), np.nan)
        ok = np.zeros(m, dtype=bool)
        indptr = np.zeros((m, n + 1), dtype=np.int64)
        indices, data, offsets = [], [], [0]
        errors = []
        for i in range(m):
            try:
                # S9 harden round 6 (K1): the candidate gets its own copy of every point (an honest residual() may use
                # its argument as scratch space), and the probe keeps copies of J's arrays (an honest jacobian() may
                # return one preallocated matrix and refill its data at the next point): X, F and J reported here are
                # never views of arrays candidate code can still write
                F[i] = prob.residual(self.points[i].copy())
                if self.want_J[i]:
                    J = prob.jacobian(self.points[i].copy())
                    indptr[i] = J.indptr
                    indices.append(np.array(J.indices, dtype=np.int64, copy=True))
                    data.append(np.array(J.data, dtype=float, copy=True))
                ok[i] = True
            except Exception as e:                      # noqa: BLE001 - recorded per point
                errors.append({"index": i, "type": type(e).__name__, "message": str(e)[:500]})
            offsets.append(offsets[-1] + (indices[-1].size if (ok[i] and self.want_J[i]) else 0))
        arrays = {"X": self.points, "F": F, "ok": ok, "J_indptr": indptr,
                  "J_indices": np.concatenate(indices) if indices else np.zeros(0, dtype=np.int64),
                  "J_data": np.concatenate(data) if data else np.zeros(0),
                  "J_offsets": np.array(offsets, dtype=np.int64), "J_shape": np.array([neq, n], dtype=np.int64)}
        x0map = {}
        for rule in (self.job.get("probe") or {}).get("x0_rules", []):
            key = "x0__" + re.sub(r"[^A-Za-z0-9_.-]", "_", rule)
            try:
                arrays[key] = np.array(prob.x0(rule), dtype=float, copy=True)
                x0map[rule] = f"probe.npz#{key}"
            except Exception as e:                      # noqa: BLE001
                errors.append({"index": None, "type": type(e).__name__, "message": f"x0({rule}): {e}"[:500]})
        eq_refs = {str(k): str(v) for k, v in dict(getattr(form, "eq_refs", {}) or {}).items()}
        self.probe_arrays = arrays
        self.probe_doc = {"schema": "ai4r-s9-probe/1", "job_id": self.job["job_id"],
                          "component_id": self.job["component"]["id"], "status": "ok", "points": int(m),
                          "layout": prob.layout.to_json(), "eq_blocks": prob.eq_blocks.to_json(), "eq_refs": eq_refs,
                          "x0": x0map, "errors": errors}
        self.counter_sources = [prob]
        self.trace = api.Trace()

    # ------------------------------------------------------------------ output phase
    def outputs(self) -> dict:
        api = self.api
        files = {}
        if self.trace is None and api is not None:
            self.trace = api.Trace()
        if self.trace is not None:
            files["trace.npz"] = self.trace.to_npz_bytes()
        out = self.outcome
        accessed, defaulted = set(), set(self._default_sink)
        for src in (self.case_obj, self.coupling):
            if src is not None:
                accessed.update(src.accessed_params)
                defaulted.update(src.defaulted_params)
        if self.opts is not None:                 # 'opts.constant:<name>' / 'opts.choice:<name>'
            defaulted.update(getattr(self.opts, "defaulted_params", ()))
        outcome = {"schema": "ai4r-s9-outcome/1", "job_id": (self.job or {}).get("job_id", "unknown"),
                   "entry": (self.job or {}).get("entry", self.args.entry),
                   "component_id": ((self.job or {}).get("component") or {}).get("id", ""),
                   "mode": getattr(self, "mode", "run"), "status": self.status,
                   "converged": out.converged if out is not None else None,
                   "iterations": out.iterations if out is not None else None,
                   "stop_reason": out.stop_reason if out is not None else None,
                   "extra": _jsonable(out.extra) if out is not None else {},
                   "error": self.error, "state": self.state.to_json() if self.state is not None else None,
                   "accessed_params": sorted(accessed), "defaulted_params": sorted(defaulted),
                   "x0_source": self.x0_source, "x_out": "trace.npz#x_out" if out is not None else None,
                   "interpreter": interpreter_info(), "stdout_tail": self.stdout_tail[-4000:], "notes": self.notes,
                   "wall_s": round(time.perf_counter() - self.t0, 6)}
        files["outcome.json"] = json.dumps(outcome, sort_keys=True, indent=1, allow_nan=False).encode()
        totals = {}
        for src in self.counter_sources:
            prefix = f"carrier:{src.carrier}:" if isinstance(src, api.CarrierSolve) else ""
            for k, v in src.counts.items():
                totals[f"{prefix}{k}"] = int(v)
        counters = {"schema": "ai4r-s9-counters/1", "job_id": outcome["job_id"], "totals": dict(sorted(totals.items())),
                    "per_iteration": "trace.npz#C" if self.trace is not None and self.trace.iterates else None,
                    "carrier_calls": {n: int(cs.counts["calls"]) for n, cs in sorted((self.sub or {}).items())}}
        files["counters.json"] = json.dumps(counters, sort_keys=True, indent=1).encode()
        g = self.guard
        audit = {"schema": "ai4r-s9-audit/1", "job_id": outcome["job_id"],
                 "guard": g.summary() if g else {"installed": False, "blocker": False, "audit_hook": False,
                                                 "tracer": False},
                 "events": list(g.events) if g else [], "counts": dict(sorted(g.counts.items())) if g else {},
                 "truncated": bool(g.truncated) if g else False}
        files["audit_events.json"] = json.dumps(audit, sort_keys=True, indent=1).encode()
        if self.probe_doc is not None:
            self.probe_doc["status"] = self.status
            self.probe_doc["interpreter"] = interpreter_info()
            files["probe.npz"] = api.npz_bytes(self.probe_arrays)
            files["probe.json"] = json.dumps(self.probe_doc, sort_keys=True, indent=1).encode()
        files.update(self.extra_files)
        return files


def _tree_relpath(filename, tree, pure=None):
    """The path of `filename` relative to the candidate tree with '/' separators ('pkg/mod.py'), or None when it is
    not inside the tree.  The comparison is the platform's (pathlib: case-insensitive on Windows, so a drive-letter
    case difference between sys.path and co_filename does not lose the frame), and the result is the same string on
    every host.  `pure` (a PurePath flavour) is for tests only."""
    if not filename or not tree:
        return None
    flavour = pure or Path
    try:
        rel = flavour(filename).relative_to(flavour(str(tree)))
    except ValueError:
        return None
    if not rel.parts or ".." in rel.parts:
        return None
    return rel.as_posix()


def _error_record(e: BaseException, tree) -> dict:
    """{type, message, where 'relpath:line' of the innermost candidate frame}.  relpath is relative to --tree with
    '/' separators on every host (Windows included).  The frames are extracted without source lines
    (lookup_lines=False): only filename and line number are used, so an exception that passed through trusted code
    (carrier solves, problem F/J, iescore) reads no source file under the guard (no 'open.read' audit event)."""
    where = None
    try:
        frames = traceback.StackSummary.extract(traceback.walk_tb(e.__traceback__), lookup_lines=False)
        for fr in reversed(frames):
            rel = _tree_relpath(fr.filename, tree)
            if rel is not None:
                where = f"{rel}:{fr.lineno}"
                break
    except Exception:                                   # noqa: BLE001
        pass
    return {"type": type(e).__name__, "message": str(e)[:2000], "where": where}


TIMER_MODES = ("auto", "signal", "thread")
HARD_GRACE_S = 5.0          # thread mode: os._exit this long after the first interrupt if the job is still running


def _arm_timer(seconds: float, guard=None, mode: str = "auto"):
    """JobTimeout after `seconds`; the timeout repeats every second and a candidate that swallows it three times is
    ended with os._exit(EXIT_TIMEOUT) (the evaluator's own wall timeout is the outer bound).  Returns disarm().

    mode 'signal' (POSIX; 'auto' picks it where signal.setitimer exists): SIGALRM through setitimer.
    mode 'thread' ('auto' on Windows, which has no setitimer; forced with the hidden --timer thread option so POSIX
    tests cover it): a daemon watchdog thread calls _thread.interrupt_main(), which runs the same handler, installed
    for SIGINT, in the main thread, so a timeout still ends in the JobTimeout path that writes outcome.json (status
    'timeout'), the partial trace, counters and audit events.  A simulated SIGINT is handled only between bytecodes,
    so the watchdog itself ends the process with os._exit(EXIT_TIMEOUT), without outputs, when the job is still
    armed HARD_GRACE_S seconds after its first interrupt (a candidate stuck in one long C call).  Off the main thread
    (no signal handler can be installed) the timeout is that hard exit alone."""
    if mode not in TIMER_MODES:
        raise ValueError(f"timer mode {mode!r}")
    fired = {"n": 0}
    armed = {"on": True}
    main = threading.current_thread() is threading.main_thread()

    def fire(signum, frame):
        if not armed["on"]:                  # an interrupt that raced disarm(): the job already stopped
            return
        fired["n"] += 1
        if guard is not None:
            guard.timed_out = True
        if fired["n"] > 3:
            os._exit(R.EXIT_TIMEOUT)
        raise JobTimeout(f"job exceeded {seconds} s")
    use_signal = mode == "signal" or (mode == "auto" and hasattr(signal, "setitimer"))
    if use_signal and main and hasattr(signal, "setitimer"):
        signal.signal(signal.SIGALRM, fire)
        signal.setitimer(signal.ITIMER_REAL, float(seconds), 1.0)

        def disarm_signal():
            armed["on"] = False
            signal.setitimer(signal.ITIMER_REAL, 0)
        return disarm_signal
    stop = threading.Event()
    soft = main
    if soft:
        signal.signal(signal.SIGINT, fire)   # kept after disarm (fire is a no-op then); the driver ends in os._exit

    def watch():
        if stop.wait(float(seconds)):
            return
        t_first = time.monotonic()
        while not stop.is_set():
            if guard is not None:
                guard.timed_out = True
            if not soft or time.monotonic() - t_first >= HARD_GRACE_S:
                os._exit(R.EXIT_TIMEOUT)
            _thread.interrupt_main()
            if stop.wait(1.0):
                return
    t = threading.Thread(target=watch, name="ai4r-s9-timeout", daemon=True)
    t.start()

    def disarm_thread():
        armed["on"] = False
        stop.set()
    return disarm_thread


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="driver.py", description="S9 untrusted job driver")
    ap.add_argument("--tree", help="frozen candidate tree (methods/<paper_id>)")
    ap.add_argument("--case", required=True)
    ap.add_argument("--entry", required=True, help="matrix entry id (must equal job.entry)")
    ap.add_argument("--opts", required=True, help="ai4r-s9-job/1 document")
    ap.add_argument("--out", required=True)
    ap.add_argument("--probe", help="points.npz (formulation probe mode)")
    ap.add_argument("--state", help="CanonicalState JSON for CaseTransform StateMap.back")
    ap.add_argument("--timeout", type=float, default=None)
    ap.add_argument("--trusted-root", default=None, help="repository root for trusted problem builders (setup only)")
    ap.add_argument("--no-tracer", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--timer", choices=TIMER_MODES, default="auto", help=argparse.SUPPRESS)   # tests: 'thread'
    return ap.parse_args(argv)


def main(argv=None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as e:
        return R.EXIT_USAGE if e.code else 0
    job = Job(args)
    real_out, real_err = sys.stdout, sys.stderr
    code = R.EXIT_OK
    try:
        job.setup()
    except UsageError as e:
        print(json.dumps({"driver": "usage", "error": str(e)}), file=sys.stderr)
        return R.EXIT_USAGE
    except Exception as e:                              # noqa: BLE001
        job.status, job.error = "harness_error", _error_record(e, None)
        code = R.EXIT_HARNESS
    if code == R.EXIT_OK:
        timeout = args.timeout or float((job.job.get("limits") or {}).get("timeout_s", 300))
        buf = io.StringIO()
        job.install_guard()
        disarm = None
        try:
            sys.stdout, sys.stderr = buf, buf
            disarm = _arm_timer(timeout, job.guard, args.timer)
            job.run_candidate()
        except JobTimeout as e:
            job.status, job.error, code = "timeout", {"type": "JobTimeout", "message": str(e), "where": None}, \
                R.EXIT_TIMEOUT
        except BaseException as e:                      # noqa: BLE001 - every candidate failure is recorded
            job.status, job.error, code = "component_error", _error_record(e, job.tree), R.EXIT_COMPONENT
        finally:
            if disarm is not None:
                try:
                    disarm()
                except BaseException:                   # noqa: BLE001
                    pass
            sys.stdout, sys.stderr = real_out, real_err
            job.stdout_tail = buf.getvalue()[-4000:]
            try:
                job.check_patches()
            except Exception as e:                      # noqa: BLE001 - the check never ends the job
                job.notes.append(f"patch check failed: {type(e).__name__}: {e}"[:300])
            if job.guard is not None:
                job.guard.phase = "output"
    try:
        if job.api is None:
            raise HarnessError("API not loaded")
        files = job.outputs()
        for name in sorted(files):
            data = files[name]
            p = job.out / name
            with open(p, "wb") as f:
                f.write(data)
            real_out.write(f"AI4R_SHA256 {_sha(data)} {p}\n")
    except Exception as e:                              # noqa: BLE001
        real_err.write(f"driver: cannot write outputs: {type(e).__name__}: {e}\n")
        code = code if code != R.EXIT_OK else R.EXIT_HARNESS
    real_out.flush()
    real_err.flush()
    return code


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
