"""Problem: a harness-owned nonlinear system F(x) = 0 with counted residual and Jacobian evaluations.

    prob = Problem("electric_polar/1:case9", layout, eq_blocks, residual_fn, jacobian_fn,
                   starts={"flat": x_flat, "case": x_case, "registered:S1": x_s1})
    prob.residual(x)      -> float64 array (m,)          counts F
    prob.jacobian(x)      -> scipy.sparse.csc_matrix (m, n) counts J
    prob.x0("flat" | "case" | "scaled:<k>" | "registered:<id>")
    prob.to_canonical(x)  -> CanonicalState;  prob.from_canonical(state) -> x
    prob.counts           -> {'F': ..., 'J': ...}

Problem.from_formulation(form) wraps a candidate Formulation so library rules (and the driver) solve it with the same
counting.  TabulatedProblem answers only at points it holds (the evaluator fills it from probe-mode outputs of the
candidate's own F/J, for formulation replay); FixedPointProblem carries a fixed-point map G (coordinator replay:
G built by a paper pack from trusted CarrierSolve calls and coupling rows).
"""
from __future__ import annotations

import re
from typing import Callable, Mapping, Optional

import numpy as np
import scipy.sparse as sp

from .errors import MissingPoint, ProblemError, _Sealable
from .layout import Layout
from .linalg import as_csc
from .state import CanonicalState, state_from_x, x_from_state

_SCALED = re.compile(r"^scaled:([0-9]+(?:\.[0-9]+)?)$")


def _vec(x, n: int, what: str) -> np.ndarray:
    v = np.array(x, dtype=float).reshape(-1)
    if v.size != n:
        raise ProblemError(f"{what}: vector of size {v.size}, expected {n}")
    return v


class Problem(_Sealable):
    def __init__(self, id: str, layout: Layout, eq_blocks: Layout, residual: Callable, jacobian: Optional[Callable],
                 *, starts: Optional[Mapping] = None, x0: Optional[Callable] = None,
                 scale: Optional[Callable] = None, to_canonical: Optional[Callable] = None,
                 from_canonical: Optional[Callable] = None, meta: Optional[Mapping] = None):
        if not isinstance(layout, Layout) or not isinstance(eq_blocks, Layout):
            raise ProblemError("layout and eq_blocks must be Layout objects")
        self.id = str(id)
        self.layout = layout
        self.eq_blocks = eq_blocks
        self._residual = residual
        self._jacobian = jacobian
        self._starts = {str(k): _vec(v, layout.n, f"start {k}") for k, v in (starts or {}).items()}
        for v in self._starts.values():
            v.setflags(write=False)
        self._x0 = x0
        self._scale = scale
        self._to_canonical = to_canonical
        self._from_canonical = from_canonical
        self.meta = dict(meta or {})
        self._counts = {"F": 0, "J": 0}

    # ------------------------------------------------------------------ sizes and counters
    @property
    def n(self) -> int:
        return self.layout.n

    @property
    def m(self) -> int:
        return self.eq_blocks.n

    @property
    def counts(self) -> dict:
        return dict(self._counts)

    # ------------------------------------------------------------------ evaluations
    def residual(self, x) -> np.ndarray:
        self._counts["F"] += 1
        v = _vec(x, self.n, f"{self.id}.residual")
        F = np.array(self._residual(v), dtype=float).reshape(-1)
        if F.size != self.m:
            raise ProblemError(f"{self.id}: residual of size {F.size}, eq_blocks size {self.m}")
        return F

    def jacobian(self, x) -> sp.csc_matrix:
        if self._jacobian is None:
            raise ProblemError(f"{self.id} has no Jacobian")
        self._counts["J"] += 1
        v = _vec(x, self.n, f"{self.id}.jacobian")
        J = as_csc(self._jacobian(v))
        if J.shape != (self.m, self.n):
            raise ProblemError(f"{self.id}: Jacobian of shape {J.shape}, expected {(self.m, self.n)}")
        return J

    # ------------------------------------------------------------------ starts
    def x0(self, rule: str = "flat") -> np.ndarray:
        if self._x0 is not None:
            return _vec(self._x0(rule), self.n, f"{self.id}.x0({rule})")
        if rule in self._starts:
            return self._starts[rule].copy()
        if rule.startswith("registered:") and rule.split(":", 1)[1] in self._starts:
            return self._starts[rule.split(":", 1)[1]].copy()
        m = _SCALED.match(rule)
        if m:
            k = float(m.group(1))
            if self._scale is not None:
                return _vec(self._scale(k), self.n, f"{self.id}.x0({rule})")
            base = self._starts.get("flat", self._starts.get("case"))
            if base is not None:
                return k * base
        raise ProblemError(f"{self.id}: unknown start rule {rule!r}; starts {sorted(self._starts)}")

    # ------------------------------------------------------------------ canonical maps
    def to_canonical(self, x) -> CanonicalState:
        v = _vec(x, self.n, f"{self.id}.to_canonical")
        if self._to_canonical is not None:
            return self._to_canonical(v)
        return state_from_x(self.layout, v)

    def from_canonical(self, state: CanonicalState) -> np.ndarray:
        if self._from_canonical is not None:
            return _vec(self._from_canonical(state), self.n, f"{self.id}.from_canonical")
        return x_from_state(self.layout, state)

    @classmethod
    def from_formulation(cls, form, *, id: Optional[str] = None) -> "Problem":
        """Wrap a candidate Formulation (layout, eq_blocks, residual, jacobian, x0, to_canonical[, from_canonical])."""
        fc = getattr(form, "from_canonical", None)
        return cls(id or f"formulation:{type(form).__name__}", form.layout, form.eq_blocks, form.residual,
                   form.jacobian, x0=form.x0, to_canonical=form.to_canonical, from_canonical=fc,
                   meta={"eq_refs": dict(getattr(form, "eq_refs", {}) or {})})

    def __repr__(self) -> str:
        return f"Problem({self.id!r}, n={self.n}, m={self.m})"


class TabulatedProblem(Problem):
    """F and J known only at given points (keys: the float64 bytes of x); other points raise MissingPoint."""

    def __init__(self, layout: Layout, eq_blocks: Layout, *, id: str = "tabulated", **kw):
        self._F: dict = {}
        self._J: dict = {}
        super().__init__(id, layout, eq_blocks, self._lookup_F, self._lookup_J, **kw)

    @staticmethod
    def key(x) -> bytes:
        return np.ascontiguousarray(np.asarray(x, dtype=np.float64).reshape(-1)).tobytes()

    def add(self, x, F, J=None) -> None:
        k = self.key(x)
        self._F[k] = np.array(F, dtype=float).reshape(-1)
        if J is not None:
            self._J[k] = as_csc(J)

    def has(self, x, what: str = "F") -> bool:
        return self.key(x) in (self._F if what == "F" else self._J)

    def _lookup_F(self, x):
        k = self.key(x)
        if k not in self._F:
            raise MissingPoint(np.array(x, dtype=float), "F")
        return self._F[k]

    def _lookup_J(self, x):
        k = self.key(x)
        if k not in self._J:
            raise MissingPoint(np.array(x, dtype=float), "J")
        return self._J[k]


class FixedPointProblem(_Sealable):
    """x = G(x) with a counted map; residual(x) = x - G(x) unless another residual is given."""

    def __init__(self, id: str, layout: Layout, G: Callable, *, residual: Optional[Callable] = None,
                 starts: Optional[Mapping] = None, meta: Optional[Mapping] = None):
        self.id = str(id)
        self.layout = layout
        self.eq_blocks = layout
        self._G = G
        self._res = residual
        self._starts = {str(k): _vec(v, layout.n, f"start {k}") for k, v in (starts or {}).items()}
        self.meta = dict(meta or {})
        self._counts = {"G": 0, "F": 0}

    @property
    def n(self) -> int:
        return self.layout.n

    @property
    def counts(self) -> dict:
        return dict(self._counts)

    def map(self, x) -> np.ndarray:
        self._counts["G"] += 1
        return _vec(self._G(_vec(x, self.n, f"{self.id}.map")), self.n, f"{self.id}.map result")

    def residual(self, x) -> np.ndarray:
        self._counts["F"] += 1
        v = _vec(x, self.n, f"{self.id}.residual")
        if self._res is not None:
            return np.array(self._res(v), dtype=float).reshape(-1)
        return v - _vec(self._G(v), self.n, f"{self.id}.map result")

    def x0(self, rule: str = "case") -> np.ndarray:
        key = rule.split(":", 1)[1] if rule.startswith("registered:") else rule
        if key not in self._starts:
            raise ProblemError(f"{self.id}: unknown start rule {rule!r}")
        return self._starts[key].copy()
