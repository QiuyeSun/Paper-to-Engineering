"""Round-off floors of the run settings iescore_electric_tight_floor and external_tight_floor (policy_v3, decision D3).

    tol_eff = max(TOL_MIN, C * EPS * S)        TOL_MIN = 1e-12, C = 10, EPS = 2.220446049250313e-16 (float64 eps)

S is a scale of the residual that round-off alone cannot get below, computed from case data and the external code's
own state only, never from the engine's solution or a reference:
  S_el  max_i sum_j |Y_ij| of the case's bus admittance matrix in p.u. on the case base, built by s_el_arrays below:
        an own numpy implementation of MATPOWER's makeYbus (branch pi model with tap ratio and phase shift, bus shunts
        Gs + j Bs over baseMVA, in-service branches only) on the shared case arrays; it imports no engine code, and the
        harness recomputes it from the shared arrays of every run and checks the registered case values (CASE_S_EL of
        xval.registered). Electric codes stop at, and are checked against, tol_eff in their own residual: MATPOWER
        pf.tol = tol_eff, pandapower tolerance_mva = tol_eff (pandapower compares tolerance_mva with the infinity norm
        of its per-unit mismatch on sn_mva = baseMVA, pandapower/pypower/newtonpf.py), the independent Newton-Raphson
        mismatch <= tol_eff, the engine ElectricOptions(tol=tol_eff, max_it=30).
  S_h   for a heat code: the largest, over the code's own residual equations, of the sum of the absolute values of that
        equation's terms, in the code's own units, at the code's returned solution (for SolUtil computed in its own env
        by xval/drivers/heat_ext_solutil.py term_scales, from the rows of SolUtil's full model built on the R8 shared
        input the engine exported; the record carries the per-row table, S_rows, and the harness checks that S is its
        maximum and that the signed terms rebuild SolUtil's rows).

The harness checks every reported floor (xval.registered SETTING_CHECKS): S finite and positive, c and eps as
registered, tol_eff == max(1e-12, c * eps * S) recomputed here, the achieved residual <= tol_eff and converged True.
Standard library + numpy only.
"""
from __future__ import annotations

import math

TOL_MIN = 1e-12
C = 10.0
EPS = 2.220446049250313e-16
S_EL_BASIS = ("S_el = max_i sum_j |Y_ij| of the case's Ybus in p.u. on the case base: xval/floor.py s_el_arrays, an own "
              "numpy implementation of MATPOWER makeYbus (no engine import) on the shared case arrays (baseMVA, bus, "
              "branch), absolute values of the complex entries summed per row (case data only)")
S_H_BASIS = ("S_h = max over the code's own residual equations of the sum of the absolute values of that equation's "
             "terms (the additive monomials of the equation as the code writes it, products distributed over sums), "
             "in the code's own units, at the code's returned solution")


def tol_eff(S: float, c: float = C, eps: float = EPS, tol_min: float = TOL_MIN) -> float:
    """max(tol_min, c * eps * S): the expression every reporter and the harness evaluate the same way."""
    return max(tol_min, c * eps * S)


def floor_ok(values: dict, s_key: str) -> tuple:
    """(ok, text): the reported tol_eff equals max(1e-12, c * eps * S) recomputed from the reported c, eps and S."""
    try:
        S, c, eps, te = (float(values[k]) for k in (s_key, "c", "eps", "tol_eff"))
    except (KeyError, TypeError, ValueError) as e:
        return False, f"cannot recompute tol_eff from {s_key}, c, eps ({e!r})"
    if not all(math.isfinite(x) for x in (S, c, eps, te)) or S <= 0:
        return False, f"{s_key} {S!r}, c {c!r}, eps {eps!r}, tol_eff {te!r} must be finite and {s_key} > 0"
    want = tol_eff(S, c, eps)
    return (te == want), f"tol_eff {te!r} vs max(1e-12, c * eps * {s_key}) = {want!r}"


# MATPOWER column indices (bus: BUS_I, BUS_TYPE, GS, BS; branch: F_BUS, T_BUS, BR_R, BR_X, BR_B, TAP, SHIFT, BR_STATUS)
_BUS_I, _BUS_TYPE, _GS, _BS = 0, 1, 4, 5
_F_BUS, _T_BUS, _BR_R, _BR_X, _BR_B, _TAP, _SHIFT, _BR_STATUS = 0, 1, 2, 3, 4, 8, 9, 10
_NONE = 4                                                    # isolated bus (MATPOWER ext2int drops it)


def ybus_matrix(base_mva, bus, branch):
    """The dense bus admittance matrix in p.u. with MATPOWER makeYbus semantics, after ext2int's removals (isolated
    buses and out-of-service branches): for each in-service branch Ys = 1 / (r + j x), Ytt = Ys + j b / 2,
    tap = ratio (1 where 0) * exp(j pi shift / 180), Yff = Ytt / (tap conj(tap)), Yft = -Ys / conj(tap),
    Ytf = -Ys / tap; plus (Gs + j Bs) / baseMVA on the diagonal. numpy only, no engine code."""
    import cmath

    import numpy as np
    bus = np.asarray(bus, float)
    branch = np.asarray(branch, float)
    keep = [i for i in range(bus.shape[0]) if int(bus[i, _BUS_TYPE]) != _NONE]
    idx = {int(bus[i, _BUS_I]): k for k, i in enumerate(keep)}
    Y = np.zeros((len(keep), len(keep)), complex)
    for row in branch:
        if row.shape[0] > _BR_STATUS and row[_BR_STATUS] == 0:
            continue
        f, t = idx.get(int(row[_F_BUS])), idx.get(int(row[_T_BUS]))
        if f is None or t is None:
            continue                                         # a branch at an isolated bus (ext2int drops it)
        ys = 1.0 / complex(float(row[_BR_R]), float(row[_BR_X]))
        ratio = float(row[_TAP]) if row.shape[0] > _TAP and row[_TAP] != 0 else 1.0
        shift = float(row[_SHIFT]) if row.shape[0] > _SHIFT else 0.0
        tap = ratio * cmath.exp(1j * math.pi / 180.0 * shift)
        ytt = ys + 1j * float(row[_BR_B]) / 2.0
        Y[f, f] += ytt / (tap * tap.conjugate())
        Y[f, t] += -ys / tap.conjugate()
        Y[t, f] += -ys / tap
        Y[t, t] += ytt
    for k, i in enumerate(keep):
        Y[k, k] += complex(float(bus[i, _GS]), float(bus[i, _BS])) / float(base_mva)
    return Y


def s_el_arrays(base_mva, bus, gen=None, branch=None) -> float:
    """S_el = max_i sum_j |Y_ij| of MATPOWER-format case arrays (ybus_matrix; gen is not used)."""
    import numpy as np
    if branch is None:
        raise ValueError("s_el_arrays needs the branch array")
    Y = ybus_matrix(base_mva, bus, branch)
    return float(np.max(np.abs(Y).sum(axis=1)))


def s_el_from_shared(shared: dict, base_mva):
    """(S_el, problem): S_el recomputed from a run's shared inputs mpc_bus and mpc_branch (rule R8 arrays) and the
    reported baseMVA, or (None, why) when they are not there."""
    try:
        bus = (shared or {})["mpc_bus"]["array"]
        branch = (shared or {})["mpc_branch"]["array"]
        bm = float(base_mva)
    except (KeyError, TypeError, ValueError) as e:
        return None, f"the shared case arrays mpc_bus / mpc_branch or baseMVA are not reported ({e!r})"
    if not math.isfinite(bm) or bm <= 0:
        return None, f"baseMVA {base_mva!r} is not a positive number"
    return s_el_arrays(bm, bus, None, branch), None


def same_scale(a, b, ulp: float = 4.0) -> bool:
    """|a - b| <= ulp * eps * |b| (two builds of one S)."""
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= ulp * EPS * abs(b)


def electric_floor(base_mva, bus, gen, branch) -> dict:
    """{S_el, c, eps, tol_eff, S_basis, baseMVA} of one electric case (case data only)."""
    S = s_el_arrays(base_mva, bus, gen, branch)
    return {"S_el": S, "c": C, "eps": EPS, "tol_eff": tol_eff(S), "S_basis": S_EL_BASIS, "baseMVA": float(base_mva)}


def external_entry(code: str, S: float, S_kind: str, achieved_residual, converged, **extra) -> dict:
    """One code's entry of the external_tight_floor run setting (xval.registered checks it)."""
    out = {"code": code, "S": float(S), "S_kind": S_kind, "c": C, "eps": EPS, "tol_eff": tol_eff(float(S)),
           "achieved_residual": None if achieved_residual is None else float(achieved_residual),
           "converged": bool(converged), "S_basis": S_EL_BASIS if S_kind == "S_el" else S_H_BASIS}
    out.update(extra)
    return out
