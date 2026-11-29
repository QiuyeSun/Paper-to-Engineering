"""Port of the MATPOWER-format network matrices of iescore/iescore/electric.py (numpy and scipy.sparse only).

    Ybus, Yf, Yt = make_ybus(baseMVA, bus, branch)       # iescore.electric.make_ybus(net)
    ref, pv, pq = bus_types(bus, gen)                    # iescore.electric.bus_types(net)
    Sbus = make_sbus(baseMVA, bus, gen)                  # iescore.electric.make_sbus(net, net.gen, net.bus)
    dS_dVa, dS_dVm = dsbus_dv(Ybus, V)                   # iescore.electric.dsbus_dv(Ybus, V)
    F, J = polar_mismatch(Ybus, Sbus, V, pvpq, pq), polar_jacobian(Ybus, V, pvpq, pq)   # the closures of newton_pf

Every function performs the same floating-point operations, in the same order and with the same scipy.sparse calls,
as the iescore function it ports, so the results are bitwise equal to iescore's on the same arrays (tested on case9
and the IES134 electric network in tests/test_repro_problems.py).  The port does not import iescore: it is shipped
into sandboxes and evaluation dirs, where iescore is blocked.  scipy.sparse is used because the method API's
Jacobians are sparse and because bitwise equality with iescore's sparse arithmetic needs the same sparse operations.

Arrays follow the MATPOWER case format version 2 (0-based column constants below); arrays are converted exactly as
iescore.electric.ElectricNet does (float copies, at least 2-D).
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

# MATPOWER column indices (0-based), as iescore.electric
BUS_I, BUS_TYPE, PD, QD, GS, BS, BUS_AREA, VM, VA, BASE_KV, ZONE, VMAX, VMIN = range(13)
GEN_BUS, PG, QG, QMAX, QMIN, VG, MBASE, GEN_STATUS, PMAX, PMIN = range(10)
F_BUS, T_BUS, BR_R, BR_X, BR_B, RATE_A, RATE_B, RATE_C, TAP, SHIFT, BR_STATUS, ANGMIN, ANGMAX = range(13)
PQ, PV, REF, NONE = 1, 2, 3, 4


def as_tables(bus, gen, branch):
    """(bus, gen, branch) as float64 copies (ndmin 2), with iescore.electric.ElectricNet's shape checks."""
    bus = np.array(bus, dtype=float, ndmin=2).copy()
    gen = np.array(gen, dtype=float, ndmin=2).copy()
    branch = np.array(branch, dtype=float, ndmin=2).copy()
    if bus.shape[1] < 13 or gen.shape[1] < 10 or branch.shape[1] < 11:
        raise ValueError("bus needs >= 13 columns, gen >= 10, branch >= 11 (MATPOWER case format v2)")
    ids = bus[:, BUS_I].astype(int)
    if len(set(ids.tolist())) != len(ids):
        raise ValueError("duplicate bus numbers")
    return bus, gen, branch


def bus_index(bus) -> dict:
    """{bus number: row} (iescore ElectricNet.bus_index)."""
    return {int(b): i for i, b in enumerate(bus[:, BUS_I])}


def make_ybus(baseMVA: float, bus, branch):
    """(Ybus, Yf, Yt) as CSR matrices over all buses and all branches (out-of-service rows are 0)."""
    nb, nl = bus.shape[0], branch.shape[0]
    idx = bus_index(bus)
    br = branch
    stat = (br[:, BR_STATUS] > 0).astype(float)
    f = np.array([idx[int(x)] for x in br[:, F_BUS]], dtype=int)
    t = np.array([idx[int(x)] for x in br[:, T_BUS]], dtype=int)
    with np.errstate(divide="ignore", invalid="ignore"):
        Ys = np.where(stat > 0, stat / (br[:, BR_R] + 1j * br[:, BR_X]), 0.0)
    Bc = stat * br[:, BR_B]
    tap = np.where(br[:, TAP] != 0, br[:, TAP], 1.0) * np.exp(1j * np.deg2rad(br[:, SHIFT]))
    Ytt = Ys + 1j * Bc / 2.0
    Yff = Ytt / (tap * np.conj(tap))
    Yft = -Ys / np.conj(tap)
    Ytf = -Ys / tap
    Ysh = (bus[:, GS] + 1j * bus[:, BS]) / baseMVA
    rows = np.r_[np.arange(nl), np.arange(nl)]
    Yf = sp.csr_matrix((np.r_[Yff, Yft], (rows, np.r_[f, t])), shape=(nl, nb))
    Yt = sp.csr_matrix((np.r_[Ytf, Ytt], (rows, np.r_[f, t])), shape=(nl, nb))
    Cf = sp.csr_matrix((np.ones(nl), (np.arange(nl), f)), shape=(nl, nb))
    Ct = sp.csr_matrix((np.ones(nl), (np.arange(nl), t)), shape=(nl, nb))
    Ybus = (Cf.T @ Yf + Ct.T @ Yt + sp.diags(Ysh)).tocsr()
    return Ybus, Yf, Yt


def bus_types(bus, gen, btype=None):
    """MATPOWER ``bustypes``: (ref, pv, pq) index arrays; isolated buses (type 4) are excluded."""
    nb = bus.shape[0]
    btype = bus[:, BUS_TYPE].astype(int) if btype is None else np.asarray(btype, int)
    idx = bus_index(bus)
    ngen_on = np.zeros(nb, dtype=int)
    for g in gen:
        if g[GEN_STATUS] > 0:
            ngen_on[idx[int(g[GEN_BUS])]] += 1
    active = btype != NONE
    ref = np.where((btype == REF) & (ngen_on > 0))[0]
    pv = np.where((btype == PV) & (ngen_on > 0))[0]
    pq = np.where(active & ((btype == PQ) | (ngen_on == 0)))[0]
    if ref.size == 0:
        if pv.size == 0:
            raise ValueError("no reference bus and no PV bus with an in-service generator")
        ref, pv = pv[:1], pv[1:]
    return ref, pv, pq


def make_sbus(baseMVA: float, bus, gen, index_bus=None) -> np.ndarray:
    """Complex bus injections in p.u.: in-service generation minus load.  ``index_bus`` (default ``bus``) is the
    table whose bus numbers define the rows (iescore uses the network's own bus table)."""
    idx = bus_index(bus if index_bus is None else index_bus)
    S = -(bus[:, PD] + 1j * bus[:, QD])
    for g in gen:
        if g[GEN_STATUS] > 0:
            S[idx[int(g[GEN_BUS])]] += g[PG] + 1j * g[QG]
    return S / baseMVA


def dsbus_dv(Ybus, V):
    """Polar derivatives (MATPOWER ``dSbus_dV``): returns (dS/dVa, dS/dVm) as CSR matrices."""
    Ibus = Ybus @ V
    dV = sp.diags(V)
    dI = sp.diags(Ibus)
    dVn = sp.diags(V / np.abs(V))
    dS_dVm = dV @ (Ybus @ dVn).conj() + dI.conj() @ dVn
    dS_dVa = 1j * (dV @ (dI - Ybus @ dV).conj())
    return dS_dVa.tocsr(), dS_dVm.tocsr()


def polar_mismatch(Ybus, Sbus, V, pvpq, pq) -> np.ndarray:
    """The mismatch closure of iescore.electric.newton_pf: [Re(mis[pv, pq]), Im(mis[pq])] in p.u."""
    mis = V * np.conj(Ybus @ V) - Sbus
    return np.r_[mis[pvpq].real, mis[pq].imag]


def polar_jacobian(Ybus, V, pvpq, pq) -> sp.csc_matrix:
    """The Jacobian newton_pf assembles at V (unknowns [Va(pv, pq), Vm(pq)], rows [P(pv, pq), Q(pq)]), CSC."""
    dS_dVa, dS_dVm = dsbus_dv(Ybus, V)
    J11 = dS_dVa[pvpq][:, pvpq].real
    J12 = dS_dVm[pvpq][:, pq].real
    J21 = dS_dVa[pq][:, pvpq].imag
    J22 = dS_dVm[pq][:, pq].imag
    return sp.bmat([[J11, J12], [J21, J22]], format="csc")


def start_voltage(bus, gen, ref, pv, rule: str = "case") -> np.ndarray:
    """The initial complex voltage of iescore.electric.solve_power_flow: 'case' (bus table Vm/Va) or 'flat'
    (1 p.u., the reference angle of the bus table), then |V| = Vg on voltage-controlled buses."""
    if rule == "flat":
        V0 = np.ones(bus.shape[0], dtype=complex)
        V0[ref] = np.exp(1j * np.deg2rad(bus[ref, VA]))
    elif rule == "case":
        V0 = bus[:, VM] * np.exp(1j * np.deg2rad(bus[:, VA]))
    else:
        raise ValueError(f"unknown start rule {rule!r} (case | flat)")
    idx = bus_index(bus)
    vcb = np.zeros(bus.shape[0], dtype=bool)
    vcb[ref] = True
    vcb[pv] = True
    for g in gen:
        b = idx[int(g[GEN_BUS])]
        if g[GEN_STATUS] > 0 and vcb[b]:
            V0[b] = g[VG] / abs(V0[b]) * V0[b] if abs(V0[b]) > 0 else g[VG]
    return V0
