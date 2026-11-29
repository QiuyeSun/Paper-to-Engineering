"""The trusted rule library: baselines (run as IterationSchemes) and replay maps M for the F2 fidelity tier.

    from ai4r_method_api.library import newton, damped_newton, lm, two_step, fixed_point_outer, get_rule, replay

    out = newton.solve(prob, x0, opts, trace, la)             # a library rule is an IterationScheme
    s = two_step.step(prob, x_k, params, la)                  # M(x_k): s.x, s.state, s.info
    rep = replay("two_step", prob, trace_data.X, params,      # every k: ||x_{k+1} - M(x_k)||_inf vs F2 threshold
                 states=trace_data.states(two_step.STATE_KEYS))

Sign convention: F(x) = 0, Newton step x+ = x - J(x)^{-1} F(x).  A rule's solve() calls its own step() with the
values it already holds (F at x_k, J at x_k after a rejected LM trial), so replaying the rule's own trace gives a
deviation of exactly 0.0.  Parameters come from the approved card (SolveOpts.constants, then SolveOpts.choices for
declared choices such as a halving floor) or explicitly (Rule(params=...), step(..., params)); a required parameter
is never defaulted.  Numeric parameters may be given as arithmetic strings ('1/3').  check_params is idempotent:
check_params(check_params(p)) == check_params(p), so a normalised parameter set (with optional parameters at their
default, None included: lm nu0) can be passed to replay() again.

Rules (family: parameters; per-iteration cost F/J/factorizations/solves for a full step):
  newton            -                                                              1/1/1/1
  damped_newton     min_alpha, decrease_norm [armijo_c=0, floor_action=accept]     1+trials/1/1/1
                    x+ = x - a dx, a = 2^-j with j minimal such that
                    ||F(x - a dx)|| < (1 - armijo_c a) ||F(x)|| (norm decrease_norm), a >= min_alpha;
                    no such a: floor_action accept -> a = smallest tried, stop -> stop_reason diverged
  two_step          variant=jacobian_combo: theta, lhs_Y, lhs_X, rhs_Y, rhs_X [halving=False + damped params]
                      dX = J(x)^{-1} F(x), Y = x - theta dX,
                      x+ = x - a [lhs_Y J(Y) + lhs_X J(X)]^{-1} [rhs_Y J(Y) + rhs_X J(X)] dX   2/2/2 (+F trials)
                      (Zheng 2022 ToCNR1: theta 1/3, 4, -2, 1, 1; ToCNR2 adds halving)
                    variant=frozen_jacobian: theta; Y = x - theta dX, x+ = Y - J(x)^{-1} F(Y)  2/1/1/2
  lm                lambda0, rho0, update=nielsen (u, varpi, p [nu0=varpi]) | marquardt (down, up)
                    [damping=identity|diag]; (J^T J + lam D) h = -J^T F, x_t = x + h,
                    rho = (|F|^2 - |F(x_t)|^2) / (|F|^2 - |F + J h|^2) (2-norms);
                    accept iff rho > rho0 (x+ = x_t) else x+ = x;
                    nielsen: accept lam *= max(1/u, 1 - (varpi - 1)(2 rho - 1)^p), nu = varpi;
                             reject lam *= nu, nu *= varpi
                    marquardt: accept lam *= down; reject lam *= up.   State keys: lam, nu.
  fixed_point_outer [relaxation=1]; x+ = (1 - w) x + w G(x) on a FixedPointProblem (G from trusted carrier solves)
"""
from __future__ import annotations

import ast
import math
import operator
from dataclasses import dataclass, field
from typing import Mapping, Optional

import numpy as np
import scipy.sparse as sp

from .case import _has, _peek
from .errors import LinalgError, MissingPoint, NonFiniteMatrix, RuleParamError, SingularMatrix
from .linalg import Linalg
from .opts import NORMS, Outcome, vector_norm

FAMILIES = ("newton", "damped_newton", "lm", "two_step", "fixed_point_outer")
F2_RTOL = 1e-9
F2_FLOOR = 1e-13
F2_ULPS = 4.0                         # round-off allowance of the replay threshold, in units of eps * max(1, |x_{k+1}|)
EPS = float(np.finfo(float).eps)

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow}


def number(v) -> float:
    """A float from a number or an arithmetic string ('1/3', '2**-10')."""
    if isinstance(v, bool):
        raise RuleParamError(f"expected a number, got {v!r}")
    if isinstance(v, (int, float, np.integer, np.floating)):
        return float(v)
    if isinstance(v, str):
        def ev(n):
            if isinstance(n, ast.Expression):
                return ev(n.body)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
                return float(n.value)
            if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
                return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
            if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
                return _BIN[type(n.op)](ev(n.left), ev(n.right))
            raise RuleParamError(f"not an arithmetic expression: {v!r}")
        try:
            return float(ev(ast.parse(v.strip(), mode="eval")))
        except (SyntaxError, ZeroDivisionError, OverflowError) as e:
            raise RuleParamError(f"bad numeric parameter {v!r}: {e}") from None
    raise RuleParamError(f"expected a number, got {type(v).__name__}")


@dataclass(frozen=True)
class P:
    kind: str                         # number | positive | bool | enum
    required: bool = True
    default: object = None
    choices: tuple = ()
    when: Optional[tuple] = None      # (param, value): only relevant when another parameter has this value


@dataclass
class Step:
    x: np.ndarray                     # M(x_k)
    state: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    F: Optional[np.ndarray] = None    # F(x_k) used by the step
    F_next: Optional[np.ndarray] = None   # F(x_{k+1}) when the step already evaluated it
    J: object = None                  # J(x_k) used by the step


def _finite(a) -> bool:
    return bool(np.all(np.isfinite(a)))


class Rule:
    family = ""
    PARAMS: dict = {}
    STATE_KEYS: tuple = ()
    COST: dict = {}

    def __init__(self, params: Optional[Mapping] = None):
        self._fixed = None if params is None else self.check_params(params)

    # ------------------------------------------------------------------ parameters
    def check_params(self, params: Optional[Mapping]) -> dict:
        params = dict(params or {})
        unknown = sorted(set(params) - set(self.PARAMS))
        if unknown:
            raise RuleParamError(f"{self.family}: unknown parameters {unknown}; known {sorted(self.PARAMS)}")
        out = {}
        for name, spec in self.PARAMS.items():
            if spec.when is not None:
                dep, val = spec.when
                depv = params.get(dep, self.PARAMS[dep].default)
                if depv != val:
                    continue
            if name not in params:
                if spec.required:
                    raise RuleParamError(f"{self.family}: parameter {name!r} is required (anchor it in the card or "
                                         f"declare it as a choice)")
                out[name] = spec.default
                continue
            v = params[name]
            if v is None and not spec.required and spec.default is None:
                out[name] = None              # an optional parameter at its None default (lm nu0): idempotent
                continue
            if spec.kind in ("number", "positive"):
                v = number(v)
                if not math.isfinite(v) or (spec.kind == "positive" and v <= 0):
                    raise RuleParamError(f"{self.family}: {name} must be {'positive' if spec.kind == 'positive' else 'finite'}, got {v}")
            elif spec.kind == "bool":
                if not isinstance(v, (bool, np.bool_)):
                    raise RuleParamError(f"{self.family}: {name} must be a bool")
                v = bool(v)
            elif spec.kind == "enum":
                v = str(v)
                if v not in spec.choices:
                    raise RuleParamError(f"{self.family}: {name} must be one of {spec.choices}, got {v!r}")
            out[name] = v
        self._validate(out)
        return out

    def _validate(self, p: dict) -> None:
        pass

    def params_from(self, opts) -> dict:
        if self._fixed is not None:
            return dict(self._fixed)
        got = {}
        for name in self.PARAMS:              # trusted optional reads: no record of an absent name (SEC-3)
            if _has(opts.constants, name):
                got[name] = _peek(opts.constants, name)
            elif _has(opts.choices, name):
                got[name] = _peek(opts.choices, name)
        return self.check_params(got)

    def initial_state(self, params: Mapping) -> dict:
        return {}

    # ------------------------------------------------------------------ M(x_k)
    def step(self, prob, x, params: Mapping, la: Optional[Linalg] = None, state: Optional[Mapping] = None, *,
             F=None, J=None) -> Step:
        raise NotImplementedError

    def explain(self, prob, x, x_next, params: Mapping, la: Optional[Linalg] = None,
                state: Optional[Mapping] = None) -> dict:
        """Diagnostics of the acceptance predicates for one recorded step (evaluator feedback)."""
        return {}

    def _trace_kw(self, state: Mapping, info: Optional[Mapping]) -> dict:
        kw = {}
        for k in self.STATE_KEYS:
            if k == "lam":
                kw["lam"] = state.get("lam")
            else:
                kw[k] = state.get(k)
        return kw

    # ------------------------------------------------------------------ IterationScheme
    def solve(self, prob, x0, opts, trace, la) -> Outcome:
        params = self.params_from(opts)
        x = np.array(x0, dtype=float).reshape(-1)
        state = self.initial_state(params)
        trace.iterate(0, x, **self._trace_kw(state, None))
        x_prev, last_accepted = None, True
        F = J = None
        ch = getattr(opts, "choices", None)          # the rule's own optional read records no default (_peek)
        diverge = _peek(ch, "diverge_above") if ch is not None else None
        for k in range(opts.max_iter + 1):
            if F is None:
                F = prob.residual(x)
            if not _finite(F):
                return Outcome(False, x, k, "nonfinite")
            if opts.criterion == "gradient" and J is None:
                J = prob.jacobian(x)
            val = _criterion(opts, x, x_prev, F, J, last_accepted)
            if opts.met(val):
                return Outcome(True, x, k, "tol")
            if diverge is not None and vector_norm(F, opts.norm) > number(diverge):
                return Outcome(False, x, k, "diverged")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            try:
                st = self.step(prob, x, params, la, state, F=F, J=J)
            except SingularMatrix:
                return Outcome(False, x, k, "singular")
            except NonFiniteMatrix:
                return Outcome(False, x, k, "nonfinite")
            if st.info.get("failed"):
                return Outcome(False, x, k, "diverged")
            if not _finite(st.x):
                return Outcome(False, x, k, "nonfinite")
            accepted = bool(st.info.get("accepted", True))
            x_prev, x, state = x, st.x, st.state
            last_accepted = accepted
            trace.iterate(k + 1, x, step=st.info.get("alpha"), accepted=accepted, **self._trace_kw(state, st.info))
            if accepted:
                F, J = st.F_next, None
            else:
                F, J = st.F, st.J
        return Outcome(False, x, opts.max_iter, "max_iter")  # pragma: no cover - loop always returns


def _criterion(opts, x, x_prev, F, J, last_accepted: bool) -> float:
    c = opts.criterion
    if c == "residual":
        return vector_norm(F, opts.norm)
    if c in ("step", "outer_change"):
        if x_prev is None or not last_accepted:
            return math.inf
        return vector_norm(x - x_prev, opts.norm)
    if c == "gradient":
        return vector_norm(J.T @ F, opts.norm)
    raise RuleParamError(f"unknown criterion {c!r}")


def _FJ(prob, x, F, J, need_J=True):
    if F is None:
        F = prob.residual(x)
    if need_J and J is None:
        J = prob.jacobian(x)
    return F, J


# ====================================================================================== newton family
_DAMP = {"min_alpha": P("positive"), "decrease_norm": P("enum", choices=NORMS),
         "armijo_c": P("number", required=False, default=0.0),
         "floor_action": P("enum", required=False, default="accept", choices=("accept", "stop"))}


def _halving(prob, x, d, F, p) -> tuple:
    """(x_new, F_new, alpha, j, tested, failed) of the halving search on direction d (x_new = x - alpha d)."""
    norm = p["decrease_norm"]
    f0 = vector_norm(F, norm)
    c = p["armijo_c"]
    alpha, j, tested = 1.0, 0, []
    while True:
        xt = x - alpha * d
        Ft = prob.residual(xt)
        ft = vector_norm(Ft, norm) if _finite(Ft) else math.inf
        tested.append(ft)
        if ft < (1.0 - c * alpha) * f0:
            return xt, Ft, alpha, j, tested, False
        if alpha * 0.5 < p["min_alpha"]:
            if p["floor_action"] == "accept":
                return xt, Ft, alpha, j, tested, False
            return x.copy(), F, alpha, j, tested, True
        alpha *= 0.5
        j += 1


def _explain_halving(prob, x, x_next, d, F, p) -> dict:
    """Predicates of one halving step x -> x_next (the F2.halving leaf of the replay).

    The trial alphas are exactly those _halving can test: 1, 1/2, ... down to the smallest power of 1/2 that is
    >= min_alpha (alpha 1 is always tested, as in _halving).  decrease_ok[j] is the rule's acceptance test at
    alphas[j].  The rule's choice (rule_choice, index j_rule into alphas):
      'decrease'      the first alpha that passes the test;
      'floor_accept'  no alpha passes and floor_action is 'accept': the last (smallest) trial alpha;
      'floor_stop'    no alpha passes and floor_action is 'stop': no step, x_next = x (j_rule None).
    j_candidate is the candidate closest to the recorded x_next: a trial point x - alphas[j] d, or, for floor_action
    'stop', x itself (j_candidate None).  halving_minimal holds when the rule's choice is the closest candidate up to
    round-off (F2_ULPS eps max(1, ||x_next||_inf)), so an exact tie (d = 0 at a zero residual, where every trial point
    is x) does not fail an honest step."""
    norm = p["decrease_norm"]
    f0 = vector_norm(F, norm)
    alphas, tests = [], []
    a = 1.0
    while True:
        xt = x - a * d
        Ft = prob.residual(xt)
        ft = vector_norm(Ft, norm) if _finite(Ft) else math.inf
        alphas.append(a)
        tests.append(bool(ft < (1.0 - p["armijo_c"] * a) * f0))
        if a * 0.5 < p["min_alpha"]:
            break
        a *= 0.5
    j_dec = next((j for j, t in enumerate(tests) if t), None)
    stop_allowed = p["floor_action"] == "stop"
    if j_dec is not None:
        choice, j_rule = "decrease", j_dec
    elif stop_allowed:
        choice, j_rule = "floor_stop", None
    else:
        choice, j_rule = "floor_accept", len(alphas) - 1
    dist = [float(np.max(np.abs(x_next - (x - a_ * d)))) if d.size else 0.0 for a_ in alphas]
    d_stop = float(np.max(np.abs(x_next - x))) if x.size else 0.0
    j_hat = int(np.argmin(dist))
    d_hat = dist[j_hat]
    if stop_allowed and d_stop < d_hat:
        j_hat, d_hat = None, d_stop
    d_rule = d_stop if j_rule is None else dist[j_rule]
    tol = F2_ULPS * EPS * max(1.0, float(np.max(np.abs(x_next))) if x_next.size else 0.0)
    minimal = d_rule <= d_hat + tol
    return {"alphas_tested": alphas, "decrease_ok": tests, "j_candidate": j_hat, "j_rule": j_rule,
            "rule_choice": choice, "floor_reached": j_dec is None, "halving_minimal": bool(minimal),
            "distance_to_candidate": d_hat, "distance_to_rule": d_rule}


class Newton(Rule):
    family = "newton"
    PARAMS: dict = {}
    COST = {"F": 1, "J": 1, "factorizations": 1, "solves": 1}

    def step(self, prob, x, params, la=None, state=None, *, F=None, J=None) -> Step:
        la = la or Linalg()
        F, J = _FJ(prob, x, F, J)
        dx = la.factorize(J).solve(F)
        return Step(x - dx, {}, {"alpha": 1.0, "accepted": True}, F=F, J=J)


class DampedNewton(Rule):
    family = "damped_newton"
    PARAMS = dict(_DAMP)
    COST = {"F": 2, "J": 1, "factorizations": 1, "solves": 1}

    def step(self, prob, x, params, la=None, state=None, *, F=None, J=None) -> Step:
        la = la or Linalg()
        F, J = _FJ(prob, x, F, J)
        dx = la.factorize(J).solve(F)
        xn, Fn, alpha, j, tested, failed = _halving(prob, x, dx, F, params)
        return Step(xn, {}, {"alpha": alpha, "halvings": j, "accepted": not failed, "failed": failed,
                             "tested": tested}, F=F, F_next=Fn, J=J)

    def explain(self, prob, x, x_next, params, la=None, state=None) -> dict:
        la = la or Linalg()
        F, J = _FJ(prob, x, None, None)
        dx = la.factorize(J).solve(F)
        return _explain_halving(prob, x, np.asarray(x_next, float), dx, F, params)


class TwoStep(Rule):
    family = "two_step"
    _combo = ("variant", "jacobian_combo")
    PARAMS = {"variant": P("enum", choices=("jacobian_combo", "frozen_jacobian")), "theta": P("number"),
              "lhs_Y": P("number", when=_combo), "lhs_X": P("number", when=_combo),
              "rhs_Y": P("number", when=_combo), "rhs_X": P("number", when=_combo),
              "halving": P("bool", required=False, default=False),
              "min_alpha": P("positive", when=("halving", True)),
              "decrease_norm": P("enum", choices=NORMS, when=("halving", True)),
              "armijo_c": P("number", required=False, default=0.0, when=("halving", True)),
              "floor_action": P("enum", required=False, default="accept", choices=("accept", "stop"),
                                when=("halving", True))}
    COST = {"F": 1, "J": 2, "factorizations": 2, "solves": 2}

    def _validate(self, p):
        if p["variant"] == "frozen_jacobian" and p["halving"]:
            raise RuleParamError("two_step: halving is defined for variant jacobian_combo only")

    def _direction(self, prob, x, p, la, F, J):
        fx = la.factorize(J)
        dX = fx.solve(F)
        Y = x - p["theta"] * dX
        if p["variant"] == "frozen_jacobian":
            FY = prob.residual(Y)
            return Y, dX, None, fx.solve(FY)
        JY = prob.jacobian(Y)
        A = p["lhs_Y"] * JY + p["lhs_X"] * J
        B = p["rhs_Y"] * JY + p["rhs_X"] * J
        d = la.factorize(A).solve(B @ dX)
        return Y, dX, JY, d

    def step(self, prob, x, params, la=None, state=None, *, F=None, J=None) -> Step:
        la = la or Linalg()
        F, J = _FJ(prob, x, F, J)
        Y, dX, JY, d = self._direction(prob, x, params, la, F, J)
        if params["variant"] == "frozen_jacobian":
            return Step(Y - d, {}, {"alpha": 1.0, "accepted": True}, F=F, J=J)
        if not params["halving"]:
            return Step(x - d, {}, {"alpha": 1.0, "accepted": True}, F=F, J=J)
        xn, Fn, alpha, j, tested, failed = _halving(prob, x, d, F, params)
        return Step(xn, {}, {"alpha": alpha, "halvings": j, "accepted": not failed, "failed": failed,
                             "tested": tested}, F=F, F_next=Fn, J=J)

    def explain(self, prob, x, x_next, params, la=None, state=None) -> dict:
        if params["variant"] != "jacobian_combo" or not params["halving"]:
            return {}
        la = la or Linalg()
        F, J = _FJ(prob, x, None, None)
        _, _, _, d = self._direction(prob, x, params, la, F, J)
        return _explain_halving(prob, x, np.asarray(x_next, float), d, F, params)


class LevenbergMarquardt(Rule):
    family = "lm"
    _niel = ("update", "nielsen")
    _marq = ("update", "marquardt")
    PARAMS = {"lambda0": P("positive"), "rho0": P("number"),
              "update": P("enum", choices=("nielsen", "marquardt")),
              "u": P("positive", when=_niel), "varpi": P("positive", when=_niel), "p": P("positive", when=_niel),
              "nu0": P("positive", required=False, default=None, when=_niel),
              "down": P("positive", when=_marq), "up": P("positive", when=_marq),
              "damping": P("enum", required=False, default="identity", choices=("identity", "diag"))}
    STATE_KEYS = ("lam", "nu")
    COST = {"F": 1, "J": 1, "factorizations": 1, "solves": 1}

    def initial_state(self, params) -> dict:
        nu = params.get("nu0")
        if params["update"] == "nielsen" and nu is None:
            nu = params["varpi"]
        return {"lam": float(params["lambda0"]), "nu": float(nu) if nu is not None else 1.0}

    def _trial(self, prob, x, params, la, lam, F, J):
        g = J.T @ F
        JTJ = (J.T @ J).tocsc()
        n = x.size
        if params["damping"] == "diag":
            D = sp.diags(JTJ.diagonal(), format="csc")
        else:
            D = sp.identity(n, format="csc")
        h = -la.factorize(JTJ + lam * D).solve(g)
        xt = x + h
        Ft = prob.residual(xt)
        f2 = float(np.dot(F, F))
        r = F + J @ h
        pred = f2 - float(np.dot(r, r))
        if _finite(Ft):
            actual = f2 - float(np.dot(Ft, Ft))
            rho = actual / pred if pred > 0 else -math.inf
        else:
            rho = -math.inf
        return xt, Ft, rho, h

    def _update(self, params, lam, nu, rho, accepted):
        if params["update"] == "nielsen":
            if accepted:
                return lam * max(1.0 / params["u"], 1.0 - (params["varpi"] - 1.0) * (2.0 * rho - 1.0) ** params["p"]), \
                    float(params["varpi"])
            return lam * nu, params["varpi"] * nu
        return (lam * params["down"], nu) if accepted else (lam * params["up"], nu)

    def step(self, prob, x, params, la=None, state=None, *, F=None, J=None) -> Step:
        if state is None or "lam" not in state:
            raise RuleParamError("lm: step needs the state {'lam': lam_k, 'nu': nu_k} at x_k")
        la = la or Linalg()
        F, J = _FJ(prob, x, F, J)
        lam, nu = float(state["lam"]), float(state.get("nu", 1.0))
        xt, Ft, rho, h = self._trial(prob, x, params, la, lam, F, J)
        accepted = bool(rho > params["rho0"])
        lam2, nu2 = self._update(params, lam, nu, rho, accepted)
        info = {"rho": rho, "accepted": accepted, "alpha": 1.0 if accepted else 0.0}
        if accepted:
            return Step(xt, {"lam": lam2, "nu": nu2}, info, F=F, F_next=Ft, J=J)
        return Step(x.copy(), {"lam": lam2, "nu": nu2}, info, F=F, F_next=F, J=J)

    def explain(self, prob, x, x_next, params, la=None, state=None) -> dict:
        s = self.step(prob, np.asarray(x, float), params, la, state)
        cand_accepted = not np.array_equal(np.asarray(x_next, float), np.asarray(x, float))
        return {"rho": s.info["rho"], "accepted_rule": s.info["accepted"], "accepted_candidate": cand_accepted,
                "acceptance_ok": cand_accepted == s.info["accepted"], "lam_next": s.state["lam"],
                "nu_next": s.state["nu"]}


class FixedPointOuter(Rule):
    family = "fixed_point_outer"
    PARAMS = {"relaxation": P("positive", required=False, default=1.0)}
    COST = {"G": 1}

    def _validate(self, p):
        if p["relaxation"] > 2.0:
            raise RuleParamError("fixed_point_outer: relaxation must be in (0, 2]")

    def step(self, prob, x, params, la=None, state=None, *, F=None, J=None) -> Step:
        g = prob.map(x)
        w = params["relaxation"]
        xn = g if w == 1.0 else (1.0 - w) * x + w * g
        return Step(np.array(xn, dtype=float), {}, {"alpha": w, "accepted": True})

    def solve(self, prob, x0, opts, trace, la=None) -> Outcome:
        params = self.params_from(opts)
        x = np.array(x0, dtype=float).reshape(-1)
        trace.iterate(0, x)
        x_prev = None
        for k in range(opts.max_iter + 1):
            if opts.criterion == "residual":
                val = vector_norm(prob.residual(x), opts.norm)
            else:
                val = math.inf if x_prev is None else vector_norm(x - x_prev, opts.norm)
            if opts.met(val):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            st = self.step(prob, x, params)
            if not _finite(st.x):
                return Outcome(False, x, k, "nonfinite")
            x_prev, x = x, st.x
            trace.iterate(k + 1, x, step=st.info["alpha"])
        return Outcome(False, x, opts.max_iter, "max_iter")  # pragma: no cover


RULES = {"newton": Newton, "damped_newton": DampedNewton, "lm": LevenbergMarquardt, "two_step": TwoStep,
         "fixed_point_outer": FixedPointOuter}
newton = Newton()
damped_newton = DampedNewton()
lm = LevenbergMarquardt()
two_step = TwoStep()
fixed_point_outer = FixedPointOuter()


def card_rule_params(component: Mapping) -> dict:
    """{name: value} of a method-card component's rule_params, checked against its rule family, with arithmetic
    strings evaluated ('1/3' -> 0.333...) and enum/bool values kept: what the harness puts in SolveOpts.constants
    (declared choices such as a halving floor come from the ledger into SolveOpts.choices)."""
    fam = component.get("rule_family")
    raw = {k: (v["value"] if isinstance(v, Mapping) else v) for k, v in (component.get("rule_params") or {}).items()}
    if fam in (None, "none"):
        if raw:
            raise RuleParamError("rule family none takes no parameters")
        return {}
    rule = RULES[fam] if fam in RULES else None
    if rule is None:
        raise RuleParamError(f"unknown rule family {fam!r}")
    out = {}
    for k, v in raw.items():
        spec = rule.PARAMS.get(k)
        if spec is None:
            raise RuleParamError(f"{fam}: unknown parameter {k!r}")
        out[k] = number(v) if spec.kind in ("number", "positive") else v
    return out


def get_rule(family: str, params: Optional[Mapping] = None) -> Rule:
    if family not in RULES:
        raise RuleParamError(f"unknown rule family {family!r}; registered: {sorted(RULES)}")
    return RULES[family](params)


# ====================================================================================== replay
def replay_threshold(move: float, s_next: float, *, rtol: float = F2_RTOL, floor: float = F2_FLOOR,
                     abs_floor: float = 0.0) -> float:
    """The F2 threshold of one step (interface I2): max(rtol * max(move, floor * max(1, s)), abs_floor)
    + 4 eps max(1, s), with move = ||x_{k+1} - x_k||_inf and s = ||x_{k+1}||_inf."""
    sc = max(1.0, float(s_next))
    return max(rtol * max(float(move), floor * sc), float(abs_floor)) + F2_ULPS * EPS * sc


def replay(rule, problem, X, params: Mapping, *, states=None, la: Optional[Linalg] = None, rtol: float = F2_RTOL,
           floor: float = F2_FLOOR, abs_floor: float = 0.0, explain: bool = False) -> dict:
    """F2 replay of a recorded main chain X [K+1, n] with the registered rule and parameters.

    For every k: deviation_k = ||x_{k+1} - M(x_k)||_inf and
        threshold_k = max(rtol * max(move_k, floor * max(1, s_k)), abs_floor) + 4 eps max(1, s_k),
    move_k = ||x_{k+1} - x_k||_inf, s_k = ||x_{k+1}||_inf, eps = np.finfo(float).eps (interface I2): a few ulp of
    round-off pass at a converged step, a same-build replay gives deviation 0.0, and abs_floor (an absolute floor in
    the units of x, e.g. a registered carrier round-off floor for fixed_point_outer coordinators; default 0) covers
    deviations of a trusted map that is reproducible only to its own tolerance across builds.  Stateful rules (lm)
    need states[k] (TraceData.states(rule.STATE_KEYS)); then the recorded state at k+1 must equal the rule's
    (exactly).  Points a TabulatedProblem lacks are returned in 'missing' (probe them and replay again).  Returns
    {family, params, steps, rows, max_deviation, max_ratio, pass, missing, errors}."""
    abs_floor = float(abs_floor)
    if not (math.isfinite(abs_floor) and abs_floor >= 0.0):
        raise RuleParamError(f"replay: abs_floor must be a finite number >= 0, got {abs_floor!r}")
    r = get_rule(rule) if isinstance(rule, str) else rule
    p = r.check_params(params)
    la = la or Linalg()
    X = np.asarray(X, dtype=float)
    K = X.shape[0] - 1
    if r.STATE_KEYS and states is None:
        raise RuleParamError(f"{r.family}: replay needs the recorded states {r.STATE_KEYS}")
    rows, missing, errors = [], [], []
    for k in range(max(K, 0)):
        xk, xn = X[k], X[k + 1]
        st = dict(states[k]) if (states is not None and r.STATE_KEYS) else r.initial_state(p)
        try:
            s = r.step(problem, xk, p, la, st)
        except MissingPoint as e:
            missing.append({"k": k, "what": e.what, "x": e.x})
            continue
        except LinalgError as e:
            errors.append({"k": k, "type": type(e).__name__, "message": str(e)[:200]})
            continue
        dev = float(np.max(np.abs(xn - s.x))) if xn.size else 0.0
        move = float(np.max(np.abs(xn - xk))) if xn.size else 0.0
        s_next = float(np.max(np.abs(xn))) if xn.size else 0.0
        thr = replay_threshold(move, s_next, rtol=rtol, floor=floor, abs_floor=abs_floor)
        row = {"k": k, "deviation": dev, "threshold": thr, "ratio": dev / thr if thr > 0 else (0.0 if dev == 0 else math.inf),
               "pass": bool(dev <= thr), "info": {kk: vv for kk, vv in s.info.items() if kk != "tested"}}
        if r.STATE_KEYS and states is not None and k + 1 < len(states):
            rec = states[k + 1]
            sd = {key: (0.0 if rec.get(key) == s.state.get(key) else abs(float(rec.get(key, math.nan)) - float(s.state[key])))
                  for key in r.STATE_KEYS if key in s.state}
            row["state_deviation"] = sd
            row["state_pass"] = all(v == 0.0 for v in sd.values())
            row["pass"] = row["pass"] and row["state_pass"]
        if explain:
            try:
                row["predicates"] = r.explain(problem, xk, xn, p, la, st)
            except (MissingPoint, LinalgError) as e:
                row["predicates"] = {"error": type(e).__name__}
        rows.append(row)
    devs = [row["deviation"] for row in rows]
    ratios = [row["ratio"] for row in rows]
    return {"family": r.family, "params": p, "steps": K, "rows": rows,
            "max_deviation": max(devs) if devs else 0.0, "max_ratio": max(ratios) if ratios else 0.0,
            "pass": bool(K >= 0 and not missing and not errors and all(row["pass"] for row in rows)),
            "missing": missing, "errors": errors}
