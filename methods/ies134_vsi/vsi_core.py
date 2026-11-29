"""Static-voltage-stability indices of the 2019 method (Huang et al., PCSEE 2019) on IES134.

Independent numpy implementation (does not call MATPOWER):
  * Ybus from the clean-room evaluator (ies134eval.electric.make_ybus).
  * Power-flow Jacobian from the classical polar element formulas
    (Grainger & Stevenson ch. 9 / Kundur ch. 6), NOT from MATPOWER's complex-matrix
    dSbus_dV, and checked against a central finite difference of the mismatch.
  * Reduced indices of the 2019 paper, using the implementation-free definitions of the
    reproduction spec (paper2019_reproduction_spec.md section 3.3):
        J_r^-1 = E_V^T J^-1 E_Q          (QV Schur complement)
        J_R^-1 = E_V^T J^-1 T            (T = response of all RHS to a unit dQ)
    plus the closed forms J_r = J_QV - J_Qth J_Pth^-1 J_PV and
    J_R0 = (I - J_Qth J_Pth^-1 M_PQ)^-1 J_r, which are cross-checked.
Conventions: injection convention (dS_spec = J dx), rows ordered [P(pv;pq); Q(pq)],
columns [theta(pv;pq); V(pq)], pv/pq sorted by bus number (MATPOWER bustypes order).
Variants: 'dV'  = derivatives w.r.t. |V| (MATPOWER makeJac);
          'VdV' = V-columns multiplied by |V| (dx = dV/V, Honglin main.m convention).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_EVAL = Path(__file__).resolve().parents[2] / "evaluator"
if str(_EVAL) not in sys.path:
    sys.path.insert(0, str(_EVAL))
from ies134eval.electric import make_ybus  # noqa: E402

PQ, PV, REF = 1, 2, 3


def bus_sets(bus):
    t = bus[:, 1].astype(int)
    ref = np.where(t == REF)[0]
    pv = np.where(t == PV)[0]
    pq = np.where(t == PQ)[0]
    return ref, pv, pq


def injections(Ybus, V):
    S = V * np.conj(Ybus @ V)
    return S.real, S.imag


def jac_polar(Ybus, V):
    """Full (all-bus) polar Jacobian blocks dP/dth, dP/dV, dQ/dth, dQ/dV (|V| derivatives)."""
    G, B = Ybus.real, Ybus.imag
    Vm, th = np.abs(V), np.angle(V)
    n = len(V)
    dth = th[:, None] - th[None, :]
    c, s = np.cos(dth), np.sin(dth)
    P, Q = injections(Ybus, V)
    VV = Vm[:, None] * Vm[None, :]
    dPdth = VV * (G * s - B * c)
    dQdth = -VV * (G * c + B * s)
    dPdV = Vm[:, None] * (G * c + B * s)
    dQdV = Vm[:, None] * (G * s - B * c)
    d = np.arange(n)
    Gd, Bd = np.diag(G), np.diag(B)
    dPdth[d, d] = -Q - Bd * Vm**2
    dQdth[d, d] = P - Gd * Vm**2
    dPdV[d, d] = P / Vm + Gd * Vm
    dQdV[d, d] = Q / Vm - Bd * Vm
    return dPdth, dPdV, dQdth, dQdV


def reduced_blocks(Ybus, V, pv, pq, form="dV"):
    dPdth, dPdV, dQdth, dQdV = jac_polar(Ybus, V)
    pvpq = np.r_[pv, pq]
    J11 = dPdth[np.ix_(pvpq, pvpq)]
    J12 = dPdV[np.ix_(pvpq, pq)]
    J21 = dQdth[np.ix_(pq, pvpq)]
    J22 = dQdV[np.ix_(pq, pq)]
    if form == "VdV":
        Vq = np.abs(V[pq])
        J12 = J12 * Vq[None, :]
        J22 = J22 * Vq[None, :]
    return J11, J12, J21, J22


def fd_check(Ybus, V, pv, pq, h=1e-7):
    """Central finite difference of the reduced mismatch map vs the analytic Jacobian (dV form)."""
    pvpq = np.r_[pv, pq]
    th0, Vm0 = np.angle(V), np.abs(V)

    def F(x):
        th = th0.copy(); Vm = Vm0.copy()
        th[pvpq] = x[: len(pvpq)]
        Vm[pq] = x[len(pvpq):]
        P, Q = injections(Ybus, Vm * np.exp(1j * th))
        return np.r_[P[pvpq], Q[pq]]

    x0 = np.r_[th0[pvpq], Vm0[pq]]
    n = len(x0)
    Jfd = np.zeros((n, n))
    for k in range(n):
        e = np.zeros(n); e[k] = h
        Jfd[:, k] = (F(x0 + e) - F(x0 - e)) / (2 * h)
    J11, J12, J21, J22 = reduced_blocks(Ybus, V, pv, pq, "dV")
    Ja = np.block([[J11, J12], [J21, J22]])
    return float(np.max(np.abs(Jfd - Ja)) / np.max(np.abs(Ja)))


def smin(A):
    return float(np.linalg.svd(A, compute_uv=False)[-1])


def smin_vec(A):
    U, s, Vt = np.linalg.svd(A)
    return float(s[-1]), Vt[-1], U[:, -1]


def M_PQ_matrix(bus_load_P, bus_load_Q, pv, pq):
    """Constant-power-factor load map dP = M dQ (spec A-M1): cot(phi) = P/Q of the LOAD only.

    Rows: P equations (pv;pq); columns: Q equations (pq).  Buses with Q_load == 0 or
    P_load == 0 get 0 (no load direction).  Device loads (P2G, EB, EC) must be excluded by
    the caller (pass load-only arrays)."""
    pvpq = np.r_[pv, pq]
    row = {b: i for i, b in enumerate(pvpq)}
    M = np.zeros((len(pvpq), len(pq)))
    for j, b in enumerate(pq):
        P, Q = bus_load_P[b], bus_load_Q[b]
        if Q != 0 and P != 0:
            M[row[b], j] = P / Q
    return M


def indices(J11, J12, J21, J22, M, Textra=None, Vpq=None):
    """Return dict of minimum singular values and consistency checks.

    J blocks are in the requested form (dV or VdV); M is the dP=M dQ map (rows pvpq, cols pq);
    Textra: dict name -> additional T matrix ((nP+nQ) x nQ) for multi-energy terms."""
    nP, nQ = J11.shape[0], J22.shape[0]
    J = np.block([[J11, J12], [J21, J22]])
    out = {"n_J": J.shape[0], "n_P": nP, "n_Q": nQ}
    sJ = np.linalg.svd(J, compute_uv=False)
    out["smin_J"] = float(sJ[-1]); out["cond_J"] = float(sJ[0] / sJ[-1])
    X = np.linalg.solve(J11, J12)
    Jr = J22 - J21 @ X
    out["smin_Jr"] = smin(Jr)
    Jinv = np.linalg.inv(J)
    Jr_g = np.linalg.inv(Jinv[nP:, nP:])
    out["Jr_generic_relerr"] = float(np.linalg.norm(Jr_g - Jr) / np.linalg.norm(Jr))
    # det identity det J = det J11 * det Jr (log form)
    s1, l1 = np.linalg.slogdet(J); s2, l2 = np.linalg.slogdet(J11); s3, l3 = np.linalg.slogdet(Jr)
    out["det_identity_err"] = float(abs(l1 - (l2 + l3)))
    out["det_sign_ok"] = bool(s1 == s2 * s3)
    T0 = np.vstack([M, np.eye(nQ)])
    JR0_inv = Jinv[nP:, :] @ T0
    JR0 = np.linalg.inv(JR0_inv)
    out["smin_JR0"] = smin(JR0)
    JR0_closed = np.linalg.solve(np.eye(nQ) - J21 @ np.linalg.solve(J11, M), Jr)
    out["JR0_closed_relerr"] = float(np.linalg.norm(JR0_closed - JR0) / np.linalg.norm(JR0))
    if Textra:
        for name, Tx in Textra.items():
            JRx = np.linalg.inv(Jinv[nP:, :] @ (T0 + Tx))
            out[f"smin_JR_{name}"] = smin(JRx)
    return out, {"J": J, "Jr": Jr, "JR0": JR0}


def electric_from_results(Er_bus, Er_gen, Er_branch, baseMVA):
    """Build (Ybus, V, pv, pq, bus) from a MATPOWER results set (bus numbers 1..n consecutive)."""
    bus = np.asarray(Er_bus, float)
    branch = np.asarray(Er_branch, float)
    assert np.all(bus[:, 0] == np.arange(1, bus.shape[0] + 1)), "bus numbers must be 1..n"
    Ybus = make_ybus(baseMVA, bus[:, :13], branch[:, :13])[0]
    V = bus[:, 7] * np.exp(1j * np.deg2rad(bus[:, 8]))
    ref, pv, pq = bus_sets(bus)
    return Ybus, V, pv, pq, bus


def mismatch_pu(Ybus, V, bus, gen, baseMVA):
    """Max nodal mismatch at the reported state over P(pvpq) and Q(pq) (p.u.)."""
    n = bus.shape[0]
    Sg = np.zeros(n, complex)
    for g in np.asarray(gen, float):
        if g[7] > 0:
            Sg[int(g[0]) - 1] += g[1] + 1j * g[2]
    Sspec = (Sg - bus[:, 2] - 1j * bus[:, 3]) / baseMVA
    S = V * np.conj(Ybus @ V)
    ref, pv, pq = bus_sets(bus)
    dS = Sspec - S
    return float(max(np.max(np.abs(dS.real[np.r_[pv, pq]])), np.max(np.abs(dS.imag[pq]))))
