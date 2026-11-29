"""The S9 method API: what candidate components are written against (standard library, numpy, scipy.sparse only).

Shipped read-only into every sandbox as the package `ai4r_method_api` (kit/__init__.py stage_kit); in the repository it
is paperflow.repro.api.  All imports inside the package are relative, so both names work; the job driver makes the
two names one module.

    from ai4r_method_api import (Problem, Layout, Block, Linalg, Trace, SolveOpts, Outcome, CanonicalState,
                                 ResolvedCase, CarrierSolve, CouplingSpec)
    from ai4r_method_api.library import newton, damped_newton, lm, two_step, fixed_point_outer

Minimal scheme (an IterationScheme on a harness Problem):

    class MyScheme:
        def solve(self, prob, x0, opts, trace, la):
            x = x0.copy(); trace.iterate(0, x)
            for k in range(opts.max_iter + 1):
                F = prob.residual(x)
                if opts.met(vector_norm(F, opts.norm)):
                    return Outcome(True, x, k, "tol")
                if k == opts.max_iter:
                    return Outcome(False, x, k, "max_iter")
                x = x - la.factorize(prob.jacobian(x)).solve(F)
                trace.iterate(k + 1, x)
"""
from __future__ import annotations

from . import library
from .case import ParamsView, ResolvedCase
from .errors import (ApiError, LayoutError, LinalgError, MissingPoint, NonFiniteMatrix, ProblemError,
                     RuleParamError, SingularMatrix)
from .layout import Block, Layout
from .linalg import Factor, Linalg
from .opts import CRITERIA, NORMS, STOP_REASONS, OptsParams, Outcome, SolveOpts, vector_norm
from .problem import FixedPointProblem, Problem, TabulatedProblem
from .protocols import (PROTOCOL_OF_KIND, CarrierSolve, CaseTransform, Coordinator, CouplingParams, CouplingSpec,
                        Formulation, IterationScheme, StateMap)
from .state import (CANONICAL_FIELDS, CanonicalState, CarrierState, canonical_name, parse_canonical_name,
                    state_from_x, x_from_state)
from .trace import Trace, TraceData, load_trace, npz_bytes, read_npz, write_npz

API_VERSION = "ai4r-method-api/1"
SUBMODULES = ("errors", "layout", "state", "case", "opts", "linalg", "problem", "trace", "protocols", "library")

__all__ = [
    "API_VERSION", "SUBMODULES", "library",
    "ApiError", "LayoutError", "LinalgError", "MissingPoint", "NonFiniteMatrix", "ProblemError", "RuleParamError",
    "SingularMatrix",
    "Block", "Layout", "Factor", "Linalg", "CRITERIA", "NORMS", "STOP_REASONS", "OptsParams", "Outcome", "SolveOpts",
    "vector_norm", "FixedPointProblem", "Problem", "TabulatedProblem", "ParamsView", "ResolvedCase",
    "PROTOCOL_OF_KIND", "CarrierSolve", "CaseTransform", "Coordinator", "CouplingParams", "CouplingSpec",
    "Formulation",
    "IterationScheme", "StateMap",
    "CANONICAL_FIELDS", "CanonicalState", "CarrierState", "canonical_name", "parse_canonical_name", "state_from_x",
    "x_from_state",
    "Trace", "TraceData", "load_trace", "npz_bytes", "read_npz", "write_npz",
]
