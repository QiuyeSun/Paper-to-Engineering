"""J (Jacobian vs central differences of the candidate's own F) and XM (candidate F at the trusted root) for
formulation components; both from probe jobs of the frozen formulation (the parent never imports it).

    fd_points(x, h_rel) -> (points [2n, n], h [n])
    j_result(F_plus, F_minus, h, J, layout, eq_blocks, neglected, *, tol, zero_tol, m_skip, x) -> dict
    j_check(results, ...) -> check 'J'               worst over the bases x0, first iterate, final point
    xm_result(F, eq_blocks, policy) -> dict;  xm_check(result, ...) -> check 'XM' (or 'M1.XM' for a derived root)

J: max |J - J_FD| / max(1, |J_FD|) <= J_tol (1e-6), J_FD central with h_j = J_fd_rel (1e-7) * max(1, |x_j|), after a
per-entry round-off allowance c eps S_ij / h_j (c = J.J_roundoff_c, 10) taken off |J - J_FD|, with S_ij = the largest
of |F_i(x)|, |F_i(x + h_j e_j)|, |F_i(x - h_j e_j)| and the row's term scale max_k |J_FD_ik| max(1, |x_k|) (the
round-off of a central difference of F_i; S9 harden REPAIR-C, finding MATH-4: with rows in W or Pa the floor 1 of the
design's metric makes it absolute, and the round-off eps |F_i| / h of an exact J failed it 360-620 times);
the card's declared-neglected blocks (rows = equation block, cols = unknown block) are excluded from that
comparison and must hold |J| <= J_zero (1e-12) in the candidate's matrix; columns heat.m[*] / cold.m[*] with
|m| < J_m_skip (1e-3 kg/s) are skipped (|m| m is not twice differentiable at zero flow).
XM: ||F_block||_inf <= XM_tol (1e-8; 'XM.<block>' per block) in each residual block's declared unit; failure label
MODEL_CONVENTION (validation FAIL_RESIDUAL).
"""
from __future__ import annotations

import math
from typing import Mapping, Optional

import numpy as np

from ..api import parse_canonical_name
from . import rules as RU


def fd_points(x, h_rel: float) -> tuple:
    x = np.asarray(x, dtype=float).reshape(-1)
    n = x.size
    h = h_rel * np.maximum(1.0, np.abs(x))
    pts = np.empty((2 * n, n))
    for j in range(n):
        pts[2 * j] = x
        pts[2 * j, j] += h[j]
        pts[2 * j + 1] = x
        pts[2 * j + 1, j] -= h[j]
    return pts, h


def skipped_columns(layout, x, m_skip: float) -> list:
    out = []
    for j, nm in enumerate(layout.names):
        p = parse_canonical_name(nm)
        if p is not None and p[0] in ("heat", "cold") and p[1] == "m" and abs(float(x[j])) < m_skip:
            out.append(j)
    return out


EPS = float(np.finfo(float).eps)


def roundoff_allowance(F_pm, h, JFD, x, F0=None, c: float = 10.0):
    """[m, n] allowance c eps S_ij / h_j of a central difference (see the module doc)."""
    F_pm = np.abs(np.asarray(F_pm, dtype=float))
    m, n = JFD.shape
    x = np.asarray(x, dtype=float).reshape(-1)
    S = np.maximum(F_pm[0::2].T, F_pm[1::2].T)                          # [m, n]: max |F_i(x +- h_j e_j)|
    if F0 is not None:
        S = np.maximum(S, np.abs(np.asarray(F0, dtype=float).reshape(-1))[:, None])
    if n:
        terms = np.max(np.abs(JFD) * np.maximum(1.0, np.abs(x))[None, :], axis=1)
        S = np.maximum(S, terms[:, None])
    return c * EPS * S / np.asarray(h, dtype=float)[None, :]


def j_result(F_pm, h, J, layout, eq_blocks, neglected, *, tol: float, zero_tol: float, m_skip: float, x,
             F0=None, roundoff_c: float = 0.0) -> dict:
    """F_pm [2n, m] = F at x + h_j e_j (even rows) and x - h_j e_j (odd rows); F0 = F(x); roundoff_c > 0 applies the
    round-off allowance (max_rel_error is then the error beyond it; max_raw_rel_error the design metric)."""
    n = layout.n
    J = np.asarray(J, dtype=float)
    F_pm = np.asarray(F_pm, dtype=float)
    if not np.all(np.isfinite(F_pm)) or not np.all(np.isfinite(J)):
        return {"ok": False, "max_rel_error": math.inf, "label": "NONFINITE"}
    JFD = np.empty_like(J)
    for j in range(n):
        JFD[:, j] = (F_pm[2 * j] - F_pm[2 * j + 1]) / (2.0 * h[j])
    mask = np.ones_like(J, dtype=bool)
    zero_viol = 0.0
    for rows, cols in neglected:
        try:
            rs, cs = eq_blocks.slice(rows), layout.slice(cols)
        except Exception:  # noqa: BLE001 - an unknown block name never excuses entries
            continue
        mask[rs, cs] = False
        if J[rs, cs].size:
            zero_viol = max(zero_viol, float(np.max(np.abs(J[rs, cs]))))
    skip = skipped_columns(layout, x, m_skip)
    if skip:
        mask[:, skip] = False
    diff = np.abs(J - JFD)
    raw = np.where(mask, diff / np.maximum(1.0, np.abs(JFD)), 0.0)
    if roundoff_c > 0 and J.size:
        allow = roundoff_allowance(F_pm, h, JFD, x, F0, roundoff_c)
        diff = np.maximum(0.0, diff - allow)
    err = diff / np.maximum(1.0, np.abs(JFD))
    err = np.where(mask, err, 0.0)
    worst = float(err.max()) if err.size else 0.0
    i, j = (np.unravel_index(int(np.argmax(err)), err.shape) if err.size else (0, 0))
    ok = worst <= tol and zero_viol <= zero_tol
    label = None if ok else ("NEGLECTED_NONZERO" if zero_viol > zero_tol else "JACOBIAN_MISMATCH")
    return {"ok": ok, "max_rel_error": worst, "max_raw_rel_error": float(raw.max()) if raw.size else 0.0,
            "neglected_max_abs": zero_viol, "skipped_columns": len(skip),
            "worst": {"row": eq_blocks.names[i] if err.size else None, "col": layout.names[j] if err.size else None},
            "label": label}


def j_check(results: Mapping, *, entry, state, binding, evidence, tol: float, error: Optional[str] = None) -> dict:
    if error or not results:
        return RU.check("J", "J", "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                        label=error or "NO_BASE", evidence=evidence)
    worst = max(r.get("max_rel_error", math.inf) for r in results.values())
    bad = {b: r for b, r in results.items() if not r.get("ok")}
    label = None
    if bad:
        label = next(iter(bad.values())).get("label") or "JACOBIAN_MISMATCH"
    return RU.check("J", "J", "FAIL" if bad else "PASS", state=state, entry=entry, binding=binding, value=worst,
                    threshold=tol, label=label, evidence=evidence, detail={"bases": results})


def xm_result(F, eq_blocks, policy: Optional[Mapping]) -> dict:
    F = np.asarray(F, dtype=float).reshape(-1)
    per, ok, worst_ratio = {}, True, 0.0
    default = RU.threshold(policy, "XM", "XM_tol")
    for b in eq_blocks.blocks:
        v = F[eq_blocks.slice(b.name)]
        m = float(np.max(np.abs(v))) if v.size else 0.0
        if not np.all(np.isfinite(v)):
            m = math.inf
        thr = RU.threshold(policy, "XM", b.name, default)
        per[b.name] = {"max_abs": m, "threshold": thr, "unit": b.unit}
        if not m <= thr:
            ok = False
        worst_ratio = max(worst_ratio, m / thr if thr > 0 else math.inf)
    return {"ok": ok and bool(per), "per_block": per, "max_ratio": worst_ratio}


def xm_check(res: Optional[Mapping], *, cid: str = "XM", tier: str = "XM", entry, state, binding, evidence,
             error: Optional[str] = None) -> dict:
    if res is None:
        return RU.check(cid, tier, "FAIL" if error else "NA", state=state, entry=entry, binding=binding,
                        label=error or "NO_ROOT", evidence=evidence)
    return RU.check(cid, tier, "PASS" if res["ok"] else "FAIL", state=state, entry=entry, binding=binding,
                    value=res["max_ratio"], threshold=1.0, label=None if res["ok"] else "MODEL_CONVENTION",
                    evidence=evidence, detail={"per_block": res["per_block"]})
