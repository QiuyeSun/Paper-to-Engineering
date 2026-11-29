"""F1 chain integrity, F3 cost corroboration and F4 computed order of convergence, from a job's trace.npz.

    criterion_values(criterion, norm, X, accepted, F_of=None, J_of=None) -> [float]   trusted stop values per iterate
    f1_check(td, outcome, x0_expected, opts, values, ...) -> check
    f3_check(td, cost_model, ...) -> check            (corroborating, binding False)
    coc_estimates(X, x_star, ...) -> [float]; f4_check(...) -> check (REPORT)

F1 (binding for the conclusion): x0 bitwise equals the registered start (trusted problem x0(rule) for schemes, the
job's coupling.x0 for coordinators; for formulations the pack's registered start in the candidate's own layout,
pack.formulation_start, within F.start_rel (1e-12) relative per component for a candidate's own unit conversions, or
the injected job x0_vector; S9 harden REPAIR-C: a start that differs fails with label START_NOT_REGISTERED; only a
pack without that hook falls back to the candidate's own probed x0(rule), and the claims that count iterations or
compare starts are then INCONCLUSIVE); k = 0..K without gaps;
iterates = iterations + 1; the last iterate bitwise equals the returned x; iterations <= max_iter; no trace
violation and no truncation; the first iterate meeting the stop rule (recomputed by the parent on trusted F/J, or
on the candidate's probed F for formulations) is the last one when the outcome claims convergence, and no iterate
meets it when it does not (a value within F.stop_band relative of tol counts either way: child and parent may run
different numpy builds, R6).
"""
from __future__ import annotations

import math
from typing import Callable, Mapping, Optional

import numpy as np

from ..api import vector_norm
from . import rules as RU

EPS = float(np.finfo(float).eps)


def criterion_values(criterion: str, norm: str, X, accepted=None, F_of: Optional[Callable] = None,
                     J_of: Optional[Callable] = None) -> list:
    """Stop-rule values at every iterate (library semantics: step/outer_change are never met at k = 0 or after a
    rejected trial)."""
    X = np.asarray(X, dtype=float)
    acc = np.ones(X.shape[0], dtype=bool) if accepted is None else np.asarray(accepted, dtype=bool)
    out = []
    for k in range(X.shape[0]):
        if criterion == "residual":
            F = F_of(X[k])
            out.append(vector_norm(F, norm) if np.all(np.isfinite(F)) else math.inf)
        elif criterion in ("step", "outer_change"):
            out.append(math.inf if k == 0 or not acc[k] else vector_norm(X[k] - X[k - 1], norm))
        elif criterion == "gradient":
            F, J = F_of(X[k]), J_of(X[k])
            out.append(vector_norm(J.T @ F, norm) if np.all(np.isfinite(F)) else math.inf)
        else:
            raise ValueError(f"unknown criterion {criterion!r}")
    return out


def _met(v: float, tol: float, strict: bool, band: float) -> tuple:
    """(clearly met, clearly not met)."""
    lo, hi = tol * (1.0 - band), tol * (1.0 + band)
    if not math.isfinite(v):
        return False, True
    if strict:
        return v < lo, v >= hi
    return v <= lo, v > hi


START_PROBLEM = "X[0] is not the registered start"


def start_matches(x, x0e, rel: float = 0.0) -> bool:
    """X[0] equals the registered start: bitwise, or (rel > 0) |x_i - e_i| <= rel max(1, |e_i|) for every i."""
    x = np.asarray(x, dtype=float).reshape(-1)
    e = np.asarray(x0e, dtype=float).reshape(-1)
    if e.shape != x.shape:
        return False
    if np.array_equal(x, e):
        return True
    if rel <= 0.0 or not (np.all(np.isfinite(x)) and np.all(np.isfinite(e))):
        return False
    return bool(np.all(np.abs(x - e) <= rel * np.maximum(1.0, np.abs(e))))


def f1_problems(td, outcome: Mapping, x0_expected, solve_opts: Mapping, values=None, band: float = 1e-6,
                x0_rel: float = 0.0) -> list:
    probs = []
    X = td.X if td is not None else np.zeros((0, 0))
    K1 = X.shape[0]
    it = outcome.get("iterations")
    if K1 == 0:
        return ["no iterate recorded"]
    if td.x0 is None or not np.array_equal(X[0], td.x0):
        probs.append("X[0] is not the start the driver gave (trace.iterate(0, x0) first)")
    if x0_expected is not None:
        if not start_matches(X[0], x0_expected, x0_rel):
            probs.append(START_PROBLEM)
    if not np.array_equal(np.asarray(td.k), np.arange(K1)):
        probs.append("iterate indices are not 0, 1, 2, ...")
    if it is None or K1 != int(it) + 1:
        probs.append(f"{K1} iterates for {it} iterations (iterates must be iterations + 1)")
    if td.x_out is None or not np.array_equal(X[-1], td.x_out):
        probs.append("the last iterate is not the returned x (bitwise)")
    if it is not None and int(it) > int(solve_opts["max_iter"]):
        probs.append(f"{it} iterations > max_iter {solve_opts['max_iter']}")
    meta = td.meta or {}
    if meta.get("violations"):
        probs.append(f"trace violations: {[v.get('code') for v in meta['violations'][:5]]}")
    if meta.get("truncated"):
        probs.append("trace truncated")
    if values is not None and len(values) == K1:
        tol, strict = float(solve_opts["tol"]), bool(solve_opts.get("strict", False))
        flags = [_met(v, tol, strict, band) for v in values]
        conv = bool(outcome.get("converged"))
        early = [k for k in range(K1 - 1) if flags[k][0]]
        if early:
            probs.append(f"the stop rule is met at iterate {early[0]} before the last iterate {K1 - 1}")
        if conv and flags[-1][1]:
            probs.append("convergence claimed but the last iterate does not meet the stop rule")
        if not conv and flags[-1][0] and outcome.get("stop_reason") in ("max_iter",):
            probs.append("the last iterate meets the stop rule but the outcome says max_iter")
    return probs


def f1_check(td, outcome: Mapping, x0_expected, solve_opts: Mapping, values=None, *, entry, state, binding,
             evidence, band: float = 1e-6, x0_rel: float = 0.0, start_label: Optional[str] = None,
             detail: Optional[Mapping] = None) -> dict:
    """start_label: the label of a failure whose only problem is the start mismatch (formulations:
    START_NOT_REGISTERED, a start computed inside x0()); every other failure is CHAIN_INTEGRITY (a truncated chain
    also misses its start)."""
    probs = f1_problems(td, outcome, x0_expected, solve_opts, values, band, x0_rel=x0_rel)
    label = None
    if probs:
        label = start_label if (start_label and probs == [START_PROBLEM]) else "CHAIN_INTEGRITY"
    return RU.check("F1", "F", "FAIL" if probs else "PASS", state=state, entry=entry, binding=binding,
                    value=len(probs), threshold=0, label=label, evidence=evidence,
                    detail={"problems": probs, **dict(detail or {})})


def per_iteration_counts(td) -> dict:
    """{counter: [delta per iteration]} from the cumulative counters C [K+1, c]."""
    C = np.asarray(td.arrays.get("C"), dtype=np.int64) if td is not None else np.zeros((0, 0), np.int64)
    if C.ndim != 2 or C.shape[0] < 2:
        return {}
    D = np.diff(C, axis=0)
    return {name: [int(v) for v in D[:, j]] for j, name in enumerate(td.counter_names)}


def f3_check(td, cost_model: Optional[Mapping], *, entry, state, evidence) -> dict:
    if not cost_model:
        return RU.check("F3", "F", "NA", state=state, entry=entry, binding=False, label="NO_COST_MODEL",
                        evidence=evidence)
    per = per_iteration_counts(td)
    if not per:
        return RU.check("F3", "F", "NA", state=state, entry=entry, binding=False, label="NO_ITERATIONS",
                        evidence=evidence)
    mism = {}
    for key, want in cost_model.items():
        got = per.get(key)
        if got is None:
            continue
        acc = np.asarray(td.accepted[1:], dtype=bool)
        bad = [k for k, v in enumerate(got) if v != int(want)]
        if key == "F":       # halving / LM trials evaluate F more than once: a corroborating lower bound
            bad = [k for k, v in enumerate(got) if v < int(want)]
        if bad:
            mism[key] = {"want": int(want), "first": got[:8], "iterations": bad[:8],
                         "accepted": [bool(a) for a in acc[:8]]}
    return RU.check("F3", "F", "FAIL" if mism else "PASS", state=state, entry=entry, binding=False,
                    value=len(mism), threshold=0, label="COST_MISMATCH" if mism else None, evidence=evidence,
                    detail={"mismatch": mism, "per_iteration": {k: v[:12] for k, v in per.items()}})


COC_GAP_FACTOR = 10.0


def coc_estimates(X, x_star, *, hi: float = 1e-1, lo_factor: float = 1e3) -> list:
    """q_k = log(e_{k+1}/e_k) / log(e_k/e_{k-1}) with e_k = ||x_k - x*||_inf, from consecutive errors that all lie in
    the asymptotic window [max(lo_factor * eps * ||x*||, 10 e_K), hi].  e_K = ||x_K - x*|| is the gap between the
    candidate's converged limit and the trusted root (up to the Tier A bound): errors within 10 e_K of it sit on that
    plateau and would bias the order low (S9 harden REPAIR-C, finding MATH-12)."""
    X = np.asarray(X, dtype=float)
    xs = np.asarray(x_star, dtype=float).reshape(-1)
    if X.ndim != 2 or X.shape[1] != xs.size:
        return []
    lo = lo_factor * EPS * max(float(np.max(np.abs(xs))) if xs.size else 0.0, 1.0)
    e = [float(np.max(np.abs(x - xs))) if xs.size else 0.0 for x in X]
    if len(e) >= 2 and math.isfinite(e[-1]):
        lo = max(lo, COC_GAP_FACTOR * e[-1])
    ok = [lo <= v <= hi for v in e]
    out = []
    for k in range(1, len(e) - 1):
        if ok[k - 1] and ok[k] and ok[k + 1] and e[k] != e[k - 1]:
            den = math.log(e[k] / e[k - 1])
            if den != 0.0:
                out.append(math.log(e[k + 1] / e[k]) / den)
    return out


def f4_check(td, x_star, *, entry, state, evidence, hi=1e-1, lo_factor=1e3) -> dict:
    if td is None or x_star is None:
        return RU.check("F4", "F", "NA", state=state, entry=entry, binding=False, label="NO_REFERENCE",
                        evidence=evidence)
    est = coc_estimates(td.X, x_star, hi=hi, lo_factor=lo_factor)
    return RU.check("F4", "F", "REPORT", state=state, entry=entry, binding=False,
                    value=min(est) if est else None, threshold=None,
                    label=None if len(est) >= 2 else "FEW_ESTIMATES", evidence=evidence,
                    detail={"estimates": [round(v, 6) for v in est]})
