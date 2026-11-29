"""Exceptions of the method API (standard library only)."""
from __future__ import annotations


class ApiError(Exception):
    """Base class of every method-API error."""


class LayoutError(ApiError, ValueError):
    """A vector or block does not fit its layout."""


class ProblemError(ApiError, ValueError):
    """A problem was built or called with inconsistent data (wrong shape, unknown start rule, ...)."""


class LinalgError(ApiError, ArithmeticError):
    """Base class of the errors Linalg raises."""


class SingularMatrix(LinalgError):
    """The matrix is exactly singular (a zero pivot in the LU factorization)."""


class NonFiniteMatrix(LinalgError):
    """The matrix or right-hand side holds NaN or Inf."""


class RuleParamError(ApiError, ValueError):
    """A library rule got a missing, unknown or invalid parameter."""


class MissingPoint(ApiError, KeyError):
    """A tabulated problem was asked for a point it does not hold (the evaluator probes it and retries)."""

    def __init__(self, x, what: str = "F"):
        super().__init__(f"no tabulated {what} at this point")
        self.x = x
        self.what = what


class _Sealable:
    """Mixin of the harness objects the job driver hands to candidate code (Problem, Trace, Linalg, ResolvedCase,
    CouplingSpec, CarrierSolve).  Once _seal(obj) has run on an instance, setting or deleting a public attribute of it
    raises AttributeError (S9 harden round 6, K6: `prob.residual = f` or `trace.to_npz_bytes = f` on a harness object
    would change what the driver's trusted code counts and writes; the static scan cannot see such an assignment on
    a parameter).  Private attributes stay writable for the API's own code, objects candidate code builds itself are
    never sealed, and a sealed object behaves exactly as before for every read."""

    __slots__ = ()
    _ai4r_sealed = False

    def __setattr__(self, name, value):
        if self._ai4r_sealed and not name.startswith("_"):
            raise AttributeError(f"{type(self).__name__}.{name}: the harness's objects are read-only for candidate code")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if self._ai4r_sealed and not name.startswith("_"):
            raise AttributeError(f"{type(self).__name__}.{name}: the harness's objects are read-only for candidate code")
        object.__delattr__(self, name)


def _seal(*objs) -> None:
    """Seal harness objects (trusted callers only: the job driver before it hands them to candidate code)."""
    for o in objs:
        if isinstance(o, _Sealable):
            object.__setattr__(o, "_ai4r_sealed", True)
