"""Electric network: AC power-flow residuals and independent solutions.

Formulation (standard, not taken from the legacy code):
  * Branch pi-model with series admittance y_s = 1/(r + jx), total line
    charging b, off-nominal tap tau (tau = 1 when the data field is 0) and
    phase shift theta:  Y_tt = y_s + j b/2,  Y_ff = Y_tt / |t|^2,
    Y_ft = -y_s / conj(t),  Y_tf = -y_s / t,  t = tau * exp(j theta).
    (MATPOWER User's Manual, sec. 3.2; Grainger & Stevenson, Power System
    Analysis, ch. 9.)
  * Bus shunt  y_sh = (Gs + j Bs) / baseMVA.
  * Complex injection  S = V .* conj(Ybus V);  nodal mismatch
    dS = (S_gen - S_load)/baseMVA - S.
  * Newton-Raphson in polar form with the complex-matrix derivatives
    dS/dVa = j diag(V) conj(diag(I) - Y diag(V)),
    dS/dVm = diag(V) conj(Y diag(V/|V|)) + conj(diag(I)) diag(V/|V|)
    (R. D. Zimmerman, "AC power flows, generalized OPF costs and their
    derivatives using complex matrix notation", MATPOWER Tech. Note 2, 2010).
Bus types follow the MATPOWER case format the data are stored in:
1 = PQ, 2 = PV, 3 = reference.  Generator reactive limits are NOT enforced,
matching an AC power flow without Q-limit enforcement.
"""
from __future__ import annotations

import numpy as np

PQ, PV, REF = 1, 2, 3


def bus_index(bus: np.ndarray) -> dict:
    return {int(b): i for i, b in enumerate(bus[:, 0])}


def make_ybus(baseMVA: float, bus: np.ndarray, branch: np.ndarray):
    """Return (Ybus, Yf, Yt, f_idx, t_idx, on_mask) as dense complex arrays."""
    nb = bus.shape[0]
    idx = bus_index(bus)
    on = branch[:, 10] > 0
    br = branch[on]
    f = np.array([idx[int(x)] for x in br[:, 0]], dtype=int)
    t = np.array([idx[int(x)] for x in br[:, 1]], dtype=int)
    ys = 1.0 / (br[:, 2] + 1j * br[:, 3])
    bc = br[:, 4]
    tau = np.where(br[:, 8] == 0, 1.0, br[:, 8])
    tap = tau * np.exp(1j * np.deg2rad(br[:, 9]))
    Ytt = ys + 1j * bc / 2.0
    Yff = Ytt / (tap * np.conj(tap))
    Yft = -ys / np.conj(tap)
    Ytf = -ys / tap
    nl = br.shape[0]
    Yf = np.zeros((nl, nb), dtype=complex)
    Yt = np.zeros((nl, nb), dtype=complex)
    rows = np.arange(nl)
    Yf[rows, f] = Yff
    Yf[rows, t] = Yft
    Yt[rows, f] = Ytf
    Yt[rows, t] = Ytt
    Cf = np.zeros((nl, nb))
    Ct = np.zeros((nl, nb))
    Cf[rows, f] = 1.0
    Ct[rows, t] = 1.0
    Ysh = (bus[:, 4] + 1j * bus[:, 5]) / baseMVA
    Ybus = Cf.T @ Yf + Ct.T @ Yt + np.diag(Ysh)
    return Ybus, Yf, Yt, f, t, on


def gen_injection(bus: np.ndarray, gen: np.ndarray) -> np.ndarray:
    """Sum of in-service generator complex output per bus (MW + j Mvar)."""
    idx = bus_index(bus)
    Sg = np.zeros(bus.shape[0], dtype=complex)
    for g in gen:
        if g[7] > 0:
            Sg[idx[int(g[0])]] += g[1] + 1j * g[2]
    return Sg


def nodal_mismatch(baseMVA, bus, gen, branch, Vm, Va_deg):
    """Return dict with per-bus dP, dQ (MW, Mvar) = specified - calculated."""
    Ybus, Yf, Yt, f, t, on = make_ybus(baseMVA, bus, branch)
    V = Vm * np.exp(1j * np.deg2rad(Va_deg))
    Scalc = V * np.conj(Ybus @ V) * baseMVA
    Sspec = gen_injection(bus, gen) - (bus[:, 2] + 1j * bus[:, 3])
    dS = Sspec - Scalc
    Sf = V[f] * np.conj(Yf @ V) * baseMVA
    St = V[t] * np.conj(Yt @ V) * baseMVA
    return {
        "dP": dS.real, "dQ": dS.imag, "Scalc": Scalc, "Sspec": Sspec,
        "Sf": Sf, "St": St, "on": on, "loss": Sf + St,
    }


def solve_pf_nr(baseMVA, bus, gen, branch, tol=1e-12, maxit=30, V0=None):
    """Own polar Newton-Raphson power flow.

    Returns dict(Vm, Va_deg, Pg, Qg (per generator, MW/Mvar), iterations,
    max_mismatch_pu, converged).  Slack P and PV/slack Q are recomputed;
    generator Q limits are not enforced.  If several in-service generators
    share a PV/ref bus the bus Q is split equally (not needed for IES-134).
    """
    nb = bus.shape[0]
    idx = bus_index(bus)
    Ybus = make_ybus(baseMVA, bus, branch)[0]
    btype = bus[:, 1].astype(int)
    gon = gen[gen[:, 7] > 0]
    gbus = np.array([idx[int(b)] for b in gon[:, 0]], dtype=int)
    ref = np.where(btype == REF)[0]
    pv = np.where(btype == PV)[0]
    pq = np.where(btype == PQ)[0]
    # specified injections (p.u.)
    Pg_bus = np.zeros(nb)
    Qg_bus = np.zeros(nb)
    for k, b in enumerate(gbus):
        Pg_bus[b] += gon[k, 1]
        Qg_bus[b] += gon[k, 2]
    Sbus = (Pg_bus + 1j * Qg_bus - bus[:, 2] - 1j * bus[:, 3]) / baseMVA
    # initial voltage: flat start, gen setpoints on PV/ref buses
    if V0 is None:
        Vm = np.ones(nb)
        Va = np.zeros(nb)
        Va[ref] = np.deg2rad(bus[ref, 8])
        for k, b in enumerate(gbus):
            if btype[b] in (PV, REF):
                Vm[b] = gon[k, 5]
        V = Vm * np.exp(1j * Va)
    else:
        V = V0.astype(complex).copy()
    pvpq = np.r_[pv, pq]
    it = 0
    converged = False
    for it in range(maxit + 1):
        I = Ybus @ V
        mis = V * np.conj(I) - Sbus
        F = np.r_[mis[pvpq].real, mis[pq].imag]
        nF = np.max(np.abs(F)) if F.size else 0.0
        if nF < tol:
            converged = True
            break
        if it == maxit:
            break
        diagV = np.diag(V)
        diagI = np.diag(I)
        Vn = V / np.abs(V)
        dS_dVa = 1j * diagV @ np.conj(diagI - Ybus @ diagV)
        dS_dVm = diagV @ np.conj(Ybus @ np.diag(Vn)) + np.conj(diagI) @ np.diag(Vn)
        J11 = dS_dVa[np.ix_(pvpq, pvpq)].real
        J12 = dS_dVm[np.ix_(pvpq, pq)].real
        J21 = dS_dVa[np.ix_(pq, pvpq)].imag
        J22 = dS_dVm[np.ix_(pq, pq)].imag
        J = np.block([[J11, J12], [J21, J22]])
        dx = -np.linalg.solve(J, F)
        Va = np.angle(V)
        Vm = np.abs(V)
        Va[pvpq] += dx[: len(pvpq)]
        Vm[pq] += dx[len(pvpq):]
        V = Vm * np.exp(1j * Va)
    S = V * np.conj(Ybus @ V) * baseMVA
    Pg = gon[:, 1].copy()
    Qg = gon[:, 2].copy()
    load = bus[:, 2] + 1j * bus[:, 3]
    for b in np.r_[ref, pv]:
        ks = np.where(gbus == b)[0]
        if ks.size == 0:
            continue
        need = S[b] + load[b]  # total gen at bus
        # subtract fixed outputs of other (non-voltage-controlling) units: none in IES-134
        if btype[b] == REF:
            Pg[ks] = need.real / ks.size
        Qg[ks] = need.imag / ks.size
    return {
        "Vm": np.abs(V), "Va_deg": np.rad2deg(np.angle(V)), "Pg": Pg, "Qg": Qg,
        "iterations": it, "max_mismatch_pu": nF, "converged": converged,
        "gen_bus_idx": gbus,
    }


def pandapower_cross(baseMVA, bus, gen, branch, tol_mva=1e-9):
    """Independent cross-solution with pandapower (ppc -> net conversion).

    Returns dict with Vm, Va_deg (bus order of the input), slack P/Q,
    PV-generator Q, converted element counts and versions; or {'error': ...}.
    """
    try:
        import pandapower as pp
        try:
            from pandapower.converter import from_ppc
        except ImportError:  # pandapower >= 3: submodule import
            from pandapower.converter.pypower import from_ppc
    except Exception as exc:  # pragma: no cover - environment dependent
        return {"error": f"pandapower import failed: {exc!r}"}
    ppc = {
        "version": "2", "baseMVA": float(baseMVA),
        "bus": np.array(bus[:, :13], dtype=float),
        "gen": np.array(gen[:, :21], dtype=float),
        "branch": np.array(branch[:, :13], dtype=float),
    }
    net = from_ppc(ppc, f_hz=50, validate_conversion=False)
    pp.runpp(net, algorithm="nr", init="flat", enforce_q_lims=False,
             tolerance_mva=tol_mva, max_iteration=50, calculate_voltage_angles=True)
    # from_ppc (pandapower 3.x) indexes buses by the ppc bus number; older versions by row.
    busnums = bus[:, 0].astype(int)
    if set(net.bus.index.tolist()) == set(busnums.tolist()):
        order = busnums
        to_num = lambda b: int(b)
    else:
        order = np.arange(len(busnums))
        to_num = lambda b: int(busnums[int(b)])
    res_bus = net.res_bus.loc[order]
    out = {
        "Vm": res_bus.vm_pu.values.astype(float),
        "Va_deg": res_bus.va_degree.values.astype(float),
        "ext_grid_p_mw": net.res_ext_grid.p_mw.values.astype(float),
        "ext_grid_q_mvar": net.res_ext_grid.q_mvar.values.astype(float),
        "ext_grid_bus": np.array([to_num(b) for b in net.ext_grid.bus.values]),
        "gen_bus": np.array([to_num(b) for b in net.gen.bus.values]),   # bus numbers
        "gen_q_mvar": net.res_gen.q_mvar.values.astype(float),
        "gen_p_mw": net.res_gen.p_mw.values.astype(float),
        "n_ext_grid": len(net.ext_grid), "n_gen": len(net.gen), "n_sgen": len(net.sgen),
        "n_line": len(net.line), "n_trafo": len(net.trafo), "n_load": len(net.load),
        "line_pl_mw": float(net.res_line.pl_mw.sum()) + float(net.res_trafo.pl_mw.sum() if len(net.trafo) else 0.0),
        "line_ql_mvar": float(net.res_line.ql_mvar.sum()) + float(net.res_trafo.ql_mvar.sum() if len(net.trafo) else 0.0),
        "converged": bool(net.converged),
        "pandapower_version": pp.__version__,
    }
    return out
