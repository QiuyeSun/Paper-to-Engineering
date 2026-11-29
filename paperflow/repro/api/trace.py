"""Trace: the iterate record every component writes; the evaluator recomputes everything from it.

    trace = Trace(problem, linalg)                 # counters of both are attached automatically
    trace.iterate(0, x0)                           # x_0 = the start the harness gave
    trace.iterate(k, x_k, step=alpha, lam=lam_k, accepted=True, aux={"Y": y}, res_inf=...)
    trace.event("halving", j=3)

Conventions (binding for replay):
  * iterate(k, x) records x_k of the main chain; k runs 0, 1, 2, ... without gaps; x_0 is the start and the last
    main iterate must equal the returned Outcome.x (bitwise).  Outcome.iterations = number of main iterates - 1.
  * lam is the LM damping in effect AT x_k (used for the trial step from x_k); other rule state goes into scalars
    with the rule's STATE_KEYS names (e.g. nu).  step is the step-length factor that produced x_k from x_{k-1}.
    accepted says whether x_k came from accepting the trial step (a rejected LM trial repeats x_{k-1}).
  * stage != 'main' records side iterates (inner loops, trial points); they never enter the binding chain.
  * scalars are diagnostics only: the evaluator recomputes every norm.

Saved as trace.npz (deterministic bytes: fixed zip timestamps, no pickle):
  X [K+1, n] float64, k [K+1] int64, accepted [K+1] bool, step [K+1] / lam [K+1] float64 (NaN = not given),
  S [K+1, len(scalar_names)] float64, scalar_names, C [K+1, len(counter_names)] int64 (cumulative counters at each
  iterate), counter_names, aux__<name> [K+1, w] float64 (NaN rows where absent), side__<stage>__X / __k / __parent,
  x0 [n] and x_out [n] (bound by the driver), meta_json (ai4r-s9-trace/1 document as a 0-d unicode array).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import zipfile
from typing import Mapping, Optional

import numpy as np

from .errors import _Sealable

TRACE_SCHEMA = "ai4r-s9-trace/1"
RESERVED_SCALARS = ("k", "step", "lam", "accepted", "x", "stage", "aux")
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


# ====================================================================================== deterministic npz
def npz_bytes(arrays: Mapping) -> bytes:
    """An .npz archive (stored, no pickle) whose bytes depend only on the arrays: sorted names, fixed timestamps."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for name in sorted(arrays):
            a = np.asanyarray(arrays[name])
            if a.dtype.hasobject:
                raise TypeError(f"array {name!r} has dtype object (pickle is not allowed)")
            body = io.BytesIO()
            if not a.flags.c_contiguous:               # (np.ascontiguousarray would turn 0-d into 1-d)
                a = a.copy(order="C")
            np.lib.format.write_array(body, a, allow_pickle=False)
            info = zipfile.ZipInfo(f"{name}.npy", date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            zf.writestr(info, body.getvalue())
    return buf.getvalue()


def write_npz(path, arrays: Mapping) -> str:
    """Write npz_bytes(arrays) to path; returns its sha256."""
    data = npz_bytes(arrays)
    with open(path, "wb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def read_npz(path_or_bytes) -> dict:
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    with np.load(src, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


# ====================================================================================== Trace
class _Side:
    __slots__ = ("X", "k", "parent")

    def __init__(self):
        self.X, self.k, self.parent = [], [], []


class Trace(_Sealable):
    def __init__(self, problem=None, linalg=None, *, sources: Optional[Mapping] = None, layout=None,
                 max_iterates: int = 100000):
        """`problem` and `linalg` contribute counters (F, J / factorizations, solves); `sources` adds more
        {prefix: object with .counts} (e.g. {'carrier:heat': CarrierSolve}); `layout` names the iterate vector when
        there is no problem (a coordinator's outer variables)."""
        self._sources = []
        if problem is not None and hasattr(problem, "counts"):
            self._sources.append(("", problem))
        if linalg is not None and hasattr(linalg, "counts"):
            self._sources.append(("", linalg))
        for prefix, obj in (sources or {}).items():
            self._sources.append((str(prefix), obj))
        self.layout = layout if layout is not None else getattr(problem, "layout", None)
        self.problem_id = getattr(problem, "id", None)
        self._n = self.layout.n if self.layout is not None else None
        self._max = int(max_iterates)
        self._X, self._k, self._acc, self._step, self._lam = [], [], [], [], []
        self._scal: list = []
        self._scalar_names: list = []
        self._C: list = []
        self._counter_names: Optional[list] = None
        self._aux: dict = {}
        self._side: dict = {}
        self._events: list = []
        self._violations: list = []
        self._truncated = False
        self._x0 = None
        self._x_out = None

    # ------------------------------------------------------------------ recording
    def attach(self, prefix: str, obj) -> None:
        """Add a counter source after construction (only before the first iterate)."""
        if self._X:
            self._violation("attach_late", None, f"counter source {prefix!r} attached after the first iterate")
            return
        self._sources.append((str(prefix), obj))

    def _counter_snapshot(self) -> dict:
        snap = {}
        for prefix, obj in self._sources:
            for name, v in obj.counts.items():
                snap[f"{prefix}:{name}" if prefix else str(name)] = int(v)
        return snap

    def _violation(self, code: str, at, detail: str) -> None:
        if len(self._violations) < 1000:
            self._violations.append({"code": code, "at": at, "detail": str(detail)[:300]})

    @staticmethod
    def _num(v) -> Optional[float]:
        if v is None:
            return None
        if isinstance(v, (bool, np.bool_)):
            return float(v)
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    def iterate(self, k, x, *, stage: str = "main", step=None, lam=None, accepted: bool = True, aux=None,
                **scalars) -> None:
        vec = np.array(x, dtype=float).reshape(-1)
        if stage != "main":
            s = self._side.setdefault(str(stage), _Side())
            if sum(len(v.X) for v in self._side.values()) >= self._max:
                self._truncated = True
                return
            s.X.append(vec.copy())
            s.k.append(int(k))
            s.parent.append(len(self._X) - 1)
            return
        if len(self._X) >= self._max:
            if not self._truncated:
                self._violation("truncated", len(self._X), f"more than {self._max} main iterates")
            self._truncated = True
            return
        i = len(self._X)
        if self._n is None:
            self._n = vec.size
        if vec.size != self._n:
            self._violation("shape", i, f"iterate of size {vec.size}, expected {self._n}")
            vec = np.full(self._n, np.nan)
        try:
            kk = int(k)
        except (TypeError, ValueError):
            kk = -1
        if kk != i:
            self._violation("k_sequence", i, f"iterate {i} recorded with k = {k!r}")
        self._X.append(vec.copy())
        self._k.append(kk)
        self._acc.append(bool(accepted))
        st = self._num(step)
        lm = self._num(lam)
        self._step.append(np.nan if st is None else st)
        self._lam.append(np.nan if lm is None else lm)
        row = {}
        for name, v in scalars.items():
            if name in RESERVED_SCALARS:
                self._violation("reserved_scalar", i, name)
                continue
            fv = self._num(v)
            if fv is None:
                self._violation("scalar_type", i, f"{name}: not a number")
                continue
            if name not in self._scalar_names:
                self._scalar_names.append(name)
            row[name] = fv
        self._scal.append(row)
        for name, v in (aux or {}).items():
            a = np.array(v, dtype=float).reshape(-1)
            ent = self._aux.setdefault(str(name), {"w": a.size, "rows": {}})
            if a.size != ent["w"]:
                self._violation("aux_shape", i, f"aux {name}: width {a.size}, expected {ent['w']}")
                continue
            ent["rows"][i] = a.copy()
        snap = self._counter_snapshot()
        if self._counter_names is None:
            self._counter_names = sorted(snap)
        self._C.append([snap.get(c, 0) for c in self._counter_names])

    def event(self, name: str, **scalars) -> None:
        if len(self._events) >= 10000:
            self._truncated = True
            return
        sc = {}
        for k, v in scalars.items():
            fv = self._num(v)
            sc[str(k)] = fv if (fv is None or math.isfinite(fv)) else None
        self._events.append({"name": str(name)[:64], "at": len(self._X) - 1, "scalars": sc})

    # ------------------------------------------------------------------ driver bindings
    def bind_start(self, x0) -> None:
        self._x0 = np.array(x0, dtype=float).reshape(-1)

    def bind_outcome(self, x_out) -> None:
        self._x_out = np.array(x_out, dtype=float).reshape(-1)

    # ------------------------------------------------------------------ views
    @property
    def iterates(self) -> int:
        return len(self._X)

    @property
    def iterations(self) -> int:
        return max(len(self._X) - 1, 0)

    @property
    def X(self) -> np.ndarray:
        n = self._n or 0
        return np.array(self._X, dtype=float).reshape(len(self._X), n)

    @property
    def violations(self) -> list:
        return [dict(v) for v in self._violations]

    def arrays(self) -> dict:
        K1 = len(self._X)
        out = {"X": self.X, "k": np.array(self._k, dtype=np.int64), "accepted": np.array(self._acc, dtype=bool),
               "step": np.array(self._step, dtype=float).reshape(K1), "lam": np.array(self._lam, dtype=float).reshape(K1)}
        S = np.full((K1, len(self._scalar_names)), np.nan)
        for i, row in enumerate(self._scal):
            for j, name in enumerate(self._scalar_names):
                if name in row:
                    S[i, j] = row[name]
        out["S"] = S
        out["scalar_names"] = np.array(self._scalar_names, dtype="<U64").reshape(len(self._scalar_names))
        cn = self._counter_names or sorted(self._counter_snapshot())
        out["C"] = np.array(self._C, dtype=np.int64).reshape(K1, len(cn))
        out["counter_names"] = np.array(cn, dtype="<U64").reshape(len(cn))
        for name, ent in self._aux.items():
            A = np.full((K1, ent["w"]), np.nan)
            for i, a in ent["rows"].items():
                A[i] = a
            out[f"aux__{name}"] = A
        for stage, s in self._side.items():
            w = s.X[0].size if s.X else 0
            same = all(v.size == w for v in s.X)
            if not same:
                self._violation("side_shape", None, f"side stage {stage}: iterates of different sizes")
                continue
            out[f"side__{stage}__X"] = np.array(s.X, dtype=float).reshape(len(s.X), w)
            out[f"side__{stage}__k"] = np.array(s.k, dtype=np.int64)
            out[f"side__{stage}__parent"] = np.array(s.parent, dtype=np.int64)
        if self._x0 is not None:
            out["x0"] = self._x0
        if self._x_out is not None:
            out["x_out"] = self._x_out
        return out

    def meta(self, arrays: Optional[Mapping] = None) -> dict:
        arrays = self.arrays() if arrays is None else arrays
        return {
            "schema": TRACE_SCHEMA, "n": int(self._n or 0), "iterates": len(self._X),
            "layout": self.layout.to_json() if self.layout is not None else None,
            "problem_id": self.problem_id,
            "counter_names": list(self._counter_names or []), "scalar_names": list(self._scalar_names),
            "aux": {k: int(v["w"]) for k, v in sorted(self._aux.items())},
            "stages": {k: len(v.X) for k, v in sorted(self._side.items())},
            "events": list(self._events), "violations": self.violations,
            "arrays": {k: {"dtype": str(a.dtype), "shape": [int(s) for s in a.shape]} for k, a in sorted(arrays.items())},
            "has_x0": self._x0 is not None, "has_x_out": self._x_out is not None, "truncated": self._truncated,
        }

    def to_npz_bytes(self) -> bytes:
        arrays = self.arrays()
        meta = self.meta(arrays)
        arrays["meta_json"] = np.array(json.dumps(meta, sort_keys=True, allow_nan=False))
        return npz_bytes(arrays)

    def save(self, path) -> str:
        data = self.to_npz_bytes()
        with open(path, "wb") as f:
            f.write(data)
        return hashlib.sha256(data).hexdigest()


# ====================================================================================== reading
class TraceData:
    """A loaded trace.npz.  X, k, accepted, step, lam, x0, x_out; scalar(name) and counter(name) columns;
    state_at(i, keys) returns rule state for replay ({'lam': lam[i], 'nu': S['nu'][i]})."""

    def __init__(self, arrays: Mapping):
        self.arrays = dict(arrays)
        self.meta = json.loads(str(self.arrays.pop("meta_json"))) if "meta_json" in self.arrays else {}
        a = self.arrays
        self.X = a["X"]
        self.k = a["k"]
        self.accepted = a["accepted"]
        self.step = a["step"]
        self.lam = a["lam"]
        self.x0 = a.get("x0")
        self.x_out = a.get("x_out")
        self.scalar_names = [str(s) for s in a.get("scalar_names", [])]
        self.counter_names = [str(s) for s in a.get("counter_names", [])]

    @property
    def iterates(self) -> int:
        return int(self.X.shape[0])

    def scalar(self, name: str) -> np.ndarray:
        return self.arrays["S"][:, self.scalar_names.index(name)]

    def counter(self, name: str) -> np.ndarray:
        return self.arrays["C"][:, self.counter_names.index(name)]

    def aux(self, name: str):
        return self.arrays.get(f"aux__{name}")

    def state_at(self, i: int, keys) -> dict:
        st = {}
        for key in keys:
            if key == "lam":
                st["lam"] = float(self.lam[i])
            elif key in self.scalar_names:
                st[key] = float(self.scalar(key)[i])
        return st

    def states(self, keys) -> list:
        return [self.state_at(i, keys) for i in range(self.iterates)] if keys else None


def load_trace(path_or_bytes) -> TraceData:
    return TraceData(read_npz(path_or_bytes))
