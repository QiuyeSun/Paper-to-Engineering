"""F2 binding replay: for every k, ||x_{k+1} - M(x_k)||_inf <= threshold_k, M the registered rule family with the
card's anchored parameters (api.library.replay, interface I2: threshold_k = max(rtol * max(||x_{k+1} - x_k||_inf,
floor * max(1, s_k)), abs_floor) + 4 eps max(1, s_k), s_k = ||x_{k+1}||_inf), plus the acceptance predicates
(minimal halving index; LM accept iff gain ratio > rho0; lambda_{k+1} exact).  abs_floor is 0 except for
fixed_point_outer coordinators, which get the policy's 'F.F2_coordinator_floor_MW' (decision D3: the trusted carrier
solves of another numpy build differ by round-off, about 1e-12 MW on Barry).

    replay_scheme(family, params, trusted_problem, td) -> report          scheme on a trusted Problem
    replay_formulation(family, params, layout, eq_blocks, td, fetch) -> report
                                                                         on the candidate's own probed F/J
    replay_coordinator(params, fixed_point_problem, td) -> report       on trusted carrier solves + coupling rows
    f2_checks(report, ...) -> [F2, F2.halving?, F2.lm_accept?, F2.lm_lambda?]

`fetch(points, want_J) -> (probe arrays, probe.json)` runs the frozen formulation in probe mode (ProbeFetcher over an
Executor); a collection pass with NaN for unknown points gathers every point a round needs, so a halving search
costs one probe job, not one per trial.
"""
from __future__ import annotations

import math
from typing import Callable, Mapping, Optional

import numpy as np

from .. import api
from ..api import library as L
from ..kit import dev_check as DC
from . import rules as RU


def _replay(family, problem, X, params, *, rtol, floor, abs_floor=0.0, **kw) -> dict:
    """api.library.replay with the interface-I2 absolute floor (passed only when it is set, so a library without the
    keyword still serves every replay that does not need it)."""
    if abs_floor:
        return L.replay(family, problem, X, params, rtol=rtol, floor=floor, abs_floor=float(abs_floor), **kw)
    return L.replay(family, problem, X, params, rtol=rtol, floor=floor, **kw)


RELAXED_POINTS_REL = 1e-8      # trusted-only re-judge on another host: stored points may differ by rounding


class ProbeFetcher:
    """F/J of the frozen formulation at given points through probe jobs named '<prefix>.probe<n>'.

    S9 harden round 5 (SEC-1): the answers are bound to the points the evaluator requested.  The probe child runs the
    candidate's code in its own process, so its probe.npz 'X' is the child's report, not evidence: a live answer whose
    X is not bitwise the requested array (shape included), or whose F / ok rows do not match the point count, raises
    ProbeFailed (label PROBE_POINTS_MISMATCH), so XM.path and J.path FAIL instead of verifying F at points the
    candidate chose.  Only a stored answer the trusted-only re-judge served under relax_probe_points
    (JobResult.points_relaxed) may differ, by at most RELAXED_POINTS_REL max(1, |x|) per component; its 'X' is then
    replaced by the requested points, so the trusted side always evaluates the requested points."""

    def __init__(self, executor, job: Mapping, case_bytes: bytes, tree, prefix: str):
        from . import jobs as JB
        self.executor, self.case_bytes, self.tree, self.prefix = executor, case_bytes, tree, prefix
        self.job = JB.probe_job(job)
        self.n = 0
        self.results = []

    def __call__(self, points, want_J):
        from .execute import JobSpec
        self.n += 1
        pts = np.asarray(points, dtype=float)
        data = api.npz_bytes({"X": pts, "want_J": np.asarray(want_J, dtype=bool).reshape(pts.shape[0])})
        res = self.executor.run(JobSpec(f"{self.prefix}.probe{self.n}", self.job, self.case_bytes, self.tree,
                                        probe=data))
        self.results.append(res)
        if res.probe is None or res.probe_doc is None:
            raise ProbeFailed(f"probe job {res.name} failed (exit {res.rc})", res)
        return bind_points(res, pts), res.probe_doc


def bind_points(res, pts) -> dict:
    """res.probe with 'X' bound to the requested points `pts` (ProbeFetcher; S9 harden round 5, SEC-1)."""
    z = res.probe
    pts = np.asarray(pts, dtype=float)
    m = pts.shape[0]
    try:
        X = np.asarray(z["X"])
        F = np.asarray(z["F"])
        ok = np.asarray(z["ok"]).reshape(-1)
    except (KeyError, TypeError, ValueError):
        raise ProbeFailed(f"probe job {res.name} returned no X / F / ok arrays", res,
                          label="PROBE_POINTS_MISMATCH") from None
    if m == 0:
        if X.shape[0] != 0 or ok.size != 0:
            raise ProbeFailed(f"probe job {res.name} answered points it was not asked for", res,
                              label="PROBE_POINTS_MISMATCH")
        return z
    if F.ndim != 2 or F.shape[0] != m or ok.size != m:
        raise ProbeFailed(f"probe job {res.name} answered {F.shape[0] if F.ndim else 0} F rows / {ok.size} ok flags "
                          f"for {m} points", res, label="PROBE_POINTS_MISMATCH")
    if X.dtype != np.float64 or X.shape != pts.shape:
        same = False
    else:
        same = np.ascontiguousarray(X).tobytes() == np.ascontiguousarray(pts).tobytes()
    if same:
        return z
    if getattr(res, "points_relaxed", False) and X.shape == pts.shape:
        Xf = np.asarray(X, dtype=float)
        lim = RELAXED_POINTS_REL * np.maximum(1.0, np.abs(pts))
        with np.errstate(invalid="ignore"):
            close = bool(np.all((np.abs(Xf - pts) <= lim) | (np.isnan(Xf) & np.isnan(pts))))
        if close:
            out = dict(z)
            out["X"] = pts.copy()
            return out
    diff = math.inf
    if X.shape == pts.shape:
        with np.errstate(invalid="ignore"):
            d = np.abs(np.asarray(X, dtype=float) - pts)
        d = d[np.isfinite(d)]
        diff = float(d.max()) if d.size else math.inf
    raise ProbeFailed(f"probe job {res.name} reported other points than requested (max |diff| {diff:.3g})", res,
                      label="PROBE_POINTS_MISMATCH")


class ProbeFailed(RuntimeError):
    def __init__(self, msg, result=None, label: str = "PROBE_FAILED"):
        super().__init__(msg)
        self.result = result
        self.label = label


def add_probe(tab, z, want_J) -> int:
    """Add the probed points that succeeded (F always, J where it was requested)."""
    n = 0
    want_J = np.asarray(want_J, dtype=bool).reshape(-1)
    for i in range(z["X"].shape[0]):
        if bool(z["ok"][i]):
            tab.add(z["X"][i], z["F"][i], DC.sparse_from_probe(z, i) if want_J[i] else None)
            n += 1
    return n


class _Collector(api.Problem):
    """A tabulated problem that answers NaN for unknown F (recording the point) and raises MissingPoint for an
    unknown J (recording it): one pass of a rule collects the points the next probe round needs."""

    def __init__(self, tab):
        self.tab = tab
        self.need: dict = {}

        def F(x):
            k = tab.key(x)
            if k in tab._F:
                return tab._F[k]
            self.need.setdefault(k, [np.array(x, dtype=float), False])
            return np.full(tab.m, np.nan)

        def J(x):
            k = tab.key(x)
            if k in tab._J:
                return tab._J[k]
            ent = self.need.setdefault(k, [np.array(x, dtype=float), True])
            ent[1] = True
            raise api.MissingPoint(np.array(x, dtype=float), "J")
        super().__init__("collector", tab.layout, tab.eq_blocks, F, J)


def replay_formulation(family: str, params: Mapping, layout, eq_blocks, td, fetch: Callable, *,
                       rtol=L.F2_RTOL, floor=L.F2_FLOOR, max_rounds: int = 12, pre_points=None, tab=None) -> dict:
    """tab: a TabulatedProblem already holding F/J at the iterates (then only further points are probed)."""
    X = np.asarray(td.X, dtype=float)
    if tab is None:
        tab = api.TabulatedProblem(layout, eq_blocks)
        pending = [x for x in X]
    else:
        pending = [x for x in X if not (tab.has(x, "F") and tab.has(x, "J"))]
    pending += [np.asarray(p, float) for p in (pre_points or [])]
    states = td.states(L.RULES[family].STATE_KEYS)
    want = [True] * len(pending)
    rounds = 0
    for _ in range(max_rounds):
        if pending:
            uniq, wJ, seen = [], [], {}
            for x, w in zip(pending, want):
                k = tab.key(x)
                if k in seen:
                    wJ[seen[k]] = wJ[seen[k]] or w
                    continue
                seen[k] = len(uniq)
                uniq.append(x)
                wJ.append(w)
            z, _doc = fetch(np.array(uniq), np.array(wJ, dtype=bool))
            add_probe(tab, z, wJ)
            rounds += 1
        col = _Collector(tab)
        try:
            L.replay(family, col, X, params, states=states, rtol=rtol, floor=floor, explain=True)
        except Exception:  # noqa: BLE001 - a collection pass only gathers points
            pass
        need = [(x, w) for x, w in col.need.values() if not tab.has(x, "J" if w else "F")]
        if not need:
            break
        pending = [x for x, _ in need]
        want = [True for _ in need]          # J at trial points is cheap to return and often needed next
    rep = L.replay(family, tab, X, params, states=states, rtol=rtol, floor=floor, explain=True)
    rep["probe_rounds"] = rounds
    return rep


def replay_scheme(family: str, params: Mapping, problem, td, *, rtol=L.F2_RTOL, floor=L.F2_FLOOR) -> dict:
    states = td.states(L.RULES[family].STATE_KEYS)
    return L.replay(family, problem, np.asarray(td.X, float), params, states=states, rtol=rtol, floor=floor,
                    explain=True)


def replay_coordinator(params: Mapping, fpp, td, *, rtol=L.F2_RTOL, floor=L.F2_FLOOR, abs_floor: float = 0.0) -> dict:
    rep = _replay("fixed_point_outer", fpp, np.asarray(td.X, float), params, rtol=rtol, floor=floor,
                  abs_floor=abs_floor)
    rep["abs_floor"] = float(abs_floor)
    return rep


def _rows_summary(rows, key):
    return [{"k": r["k"], "deviation": r["deviation"], "threshold": r["threshold"]} for r in rows if key(r)][:8]


def f2_checks(rep: Optional[Mapping], family: Optional[str], params: Mapping, *, entry, state, binding, evidence,
              error: Optional[str] = None) -> list:
    if rep is None:
        return [RU.check("F2", "F", "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                         label=error or "NO_RULE", evidence=evidence, detail={"family": family})]
    rows = rep.get("rows") or []
    dev_ok = all(r["deviation"] <= r["threshold"] for r in rows)
    missing, errors = rep.get("missing") or [], rep.get("errors") or []
    ok = dev_ok and not missing and not errors
    label = None
    if not ok:
        label = "PROBE_MISSING" if missing else ("LINALG_ERROR" if errors else "REPLAY_DEVIATION")
    out = [RU.check("F2", "F", "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding,
                    value=float(rep.get("max_ratio", 0.0)), threshold=1.0, label=label, evidence=evidence,
                    detail={"family": family, "params": {k: v for k, v in params.items()},
                            "steps": rep.get("steps"), "max_deviation": rep.get("max_deviation"),
                            "failing": _rows_summary(rows, lambda r: r["deviation"] > r["threshold"]),
                            "missing": len(missing), "errors": errors[:3],
                            "probe_rounds": rep.get("probe_rounds"), "abs_floor": rep.get("abs_floor")})]
    halving = family == "damped_newton" or (family == "two_step" and params.get("halving"))
    if halving:
        bad = [r["k"] for r in rows if not (r.get("predicates") or {}).get("halving_minimal")]
        out.append(RU.check("F2.halving", "F", "FAIL" if bad or missing else "PASS", state=state, entry=entry,
                            binding=binding, value=len(bad), threshold=0,
                            label="HALVING_NOT_MINIMAL" if bad or missing else None, evidence=evidence,
                            detail={"iterations": bad[:10]}))
    if family == "lm":
        bad_a = [r["k"] for r in rows if not (r.get("predicates") or {}).get("acceptance_ok")]
        bad_l = [r["k"] for r in rows if r.get("state_pass") is False]
        out.append(RU.check("F2.lm_accept", "F", "FAIL" if bad_a or missing else "PASS", state=state, entry=entry,
                            binding=binding, value=len(bad_a), threshold=0,
                            label="LM_ACCEPTANCE" if bad_a or missing else None, evidence=evidence,
                            detail={"iterations": bad_a[:10]}))
        out.append(RU.check("F2.lm_lambda", "F", "FAIL" if bad_l or missing else "PASS", state=state, entry=entry,
                            binding=binding, value=len(bad_l), threshold=0,
                            label="LM_LAMBDA_UPDATE" if bad_l or missing else None, evidence=evidence,
                            detail={"iterations": bad_l[:10],
                                    "deviation": [r.get("state_deviation") for r in rows
                                                  if r.get("state_pass") is False][:5]}))
    return out


def safe_float(v) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else math.inf
    except (TypeError, ValueError):
        return math.inf
