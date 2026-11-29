"""AC power flow: Newton-Raphson in polar form with a sparse Jacobian, MATPOWER case semantics.

Data layout is the MATPOWER case format (version 2), 0-based column constants below:
bus types 1 = PQ, 2 = PV, 3 = REF, 4 = isolated; generators with status, set point Pg/Qg, Q limits and
voltage set point Vg; branches with r, x, total charging b, off-nominal tap (0 means 1), phase shift
(degrees) and status; bus shunts Gs/Bs in MW/Mvar at 1 p.u.; everything on the system ``baseMVA``.

Semantics reproduced from MATPOWER (R. D. Zimmerman et al., MATPOWER User's Manual; ``makeYbus``,
``bustypes``, ``newtonpf``, ``pfsoln``):
  * a PV or REF bus without an in-service generator is treated as PQ;
  * the initial voltage is the bus table Vm/Va, with |V| replaced by the generator Vg on voltage-controlled
    buses ("case" start), or a flat start with the same Vg replacement;
  * after convergence the slack generator takes the active-power balance and generators at PV/REF buses
    take the reactive balance, split among co-located units in proportion to their Q range; when Newton stops
    without converging, the same distribution is made at its final iterate (``converged`` stays False and no
    further Q-limit round runs), so the reported generator powers always belong to the reported voltages;
  * Q limits are not enforced by default (as ``runpf`` with ``pf.enforce_q_lims = 0``); with
    ``enforce_q_lims=True`` violating PV generators are fixed at their limit and their bus becomes PQ,
    repeated until no PV generator violates (all violators at once, as ``enforce_q_lims = 1``).
The Newton step, mismatch definition and stopping test (infinity norm of the mismatch in p.u.) follow
``newtonpf``; the default tolerance is tighter than MATPOWER's 1e-8.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

# MATPOWER column indices (0-based)
BUS_I, BUS_TYPE, PD, QD, GS, BS, BUS_AREA, VM, VA, BASE_KV, ZONE, VMAX, VMIN = range(13)
GEN_BUS, PG, QG, QMAX, QMIN, VG, MBASE, GEN_STATUS, PMAX, PMIN = range(10)
F_BUS, T_BUS, BR_R, BR_X, BR_B, RATE_A, RATE_B, RATE_C, TAP, SHIFT, BR_STATUS, ANGMIN, ANGMAX = range(13)
PF, QF, PT, QT = 13, 14, 15, 16
PQ, PV, REF, NONE = 1, 2, 3, 4


@dataclass
class ElectricNet:
    """A MATPOWER-format electric network (arrays are copied on construction)."""
    baseMVA: float
    bus: np.ndarray
    gen: np.ndarray
    branch: np.ndarray
    bus_labels: list = field(default_factory=list)
    branch_labels: list = field(default_factory=list)
    gen_labels: list = field(default_factory=list)

    def __post_init__(self):
        self.bus = np.array(self.bus, dtype=float, ndmin=2).copy()
        self.gen = np.array(self.gen, dtype=float, ndmin=2).copy()
        self.branch = np.array(self.branch, dtype=float, ndmin=2).copy()
        if self.bus.shape[1] < 13 or self.gen.shape[1] < 10 or self.branch.shape[1] < 11:
            raise ValueError("bus needs >= 13 columns, gen >= 10, branch >= 11 (MATPOWER case format v2)")
        if self.branch.shape[1] < 13:
            pad = np.zeros((self.branch.shape[0], 13 - self.branch.shape[1]))
            pad[:, 0] = -360.0
            if pad.shape[1] > 1:
                pad[:, 1] = 360.0
            self.branch = np.hstack([self.branch, pad])
        ids = self.bus[:, BUS_I].astype(int)
        if len(set(ids.tolist())) != len(ids):
            raise ValueError("duplicate bus numbers")

    def copy(self) -> "ElectricNet":
        return ElectricNet(self.baseMVA, self.bus, self.gen, self.branch, list(self.bus_labels),
                           list(self.branch_labels), list(self.gen_labels))

    def bus_index(self) -> dict:
        return {int(b): i for i, b in enumerate(self.bus[:, BUS_I])}

    def gen_rows_at(self, bus_number: int) -> np.ndarray:
        return np.where(self.gen[:, GEN_BUS].astype(int) == int(bus_number))[0]


@dataclass
class ElectricOptions:
    tol: float = 1e-10            # infinity norm of the p.u. power mismatch
    max_it: int = 30
    enforce_q_lims: bool = False
    qlim_tol: float = 1e-8        # Mvar
    start: str = "case"           # "case" (bus Vm/Va + Vg) or "flat"
    max_qlim_rounds: int = 20


@dataclass
class ElectricResult:
    converged: bool
    iterations: int
    max_mismatch_pu: float
    Vm: np.ndarray
    Va_deg: np.ndarray
    gen: np.ndarray               # copy of gen with solved Pg (slack) and Qg (PV/REF); at the final iterate if not converged
    bus: np.ndarray               # copy of bus (input loads), Vm/Va columns set to the solution
    branch: np.ndarray            # 17 columns, PF/QF/PT/QT filled (MW/Mvar); zero for out-of-service
    bus_type_final: np.ndarray    # after PV->PQ switching
    qlim_switched: list           # [(gen row, bus number, 'max'|'min', limit)]
    ref_qlim_violation: list
    wall_s: float
    message: str = ""
    ref_buses: list = field(default_factory=list)   # bus numbers acting as slack (incl. a promoted PV bus)
    promoted_slack: bool = False  # no REF bus with an in-service generator: the first PV bus took the slack role

    @property
    def V(self) -> np.ndarray:
        return self.Vm * np.exp(1j * np.deg2rad(self.Va_deg))


# ----------------------------------------------------------------------------- network matrices
def make_ybus(net: ElectricNet):
    """Return (Ybus, Yf, Yt) as CSR matrices over all buses and all branches (out-of-service rows are 0)."""
    nb, nl = net.bus.shape[0], net.branch.shape[0]
    idx = net.bus_index()
    br = net.branch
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
    Ysh = (net.bus[:, GS] + 1j * net.bus[:, BS]) / net.baseMVA
    rows = np.r_[np.arange(nl), np.arange(nl)]
    Yf = sp.csr_matrix((np.r_[Yff, Yft], (rows, np.r_[f, t])), shape=(nl, nb))
    Yt = sp.csr_matrix((np.r_[Ytf, Ytt], (rows, np.r_[f, t])), shape=(nl, nb))
    Cf = sp.csr_matrix((np.ones(nl), (np.arange(nl), f)), shape=(nl, nb))
    Ct = sp.csr_matrix((np.ones(nl), (np.arange(nl), t)), shape=(nl, nb))
    Ybus = (Cf.T @ Yf + Ct.T @ Yt + sp.diags(Ysh)).tocsr()
    return Ybus, Yf, Yt


def bus_types(net: ElectricNet, btype: np.ndarray | None = None):
    """MATPOWER ``bustypes``: (ref, pv, pq) index arrays; isolated buses (type 4) are excluded."""
    nb = net.bus.shape[0]
    btype = net.bus[:, BUS_TYPE].astype(int) if btype is None else np.asarray(btype, int)
    idx = net.bus_index()
    ngen_on = np.zeros(nb, dtype=int)
    for g in net.gen:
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


def make_sbus(net: ElectricNet, gen: np.ndarray, bus: np.ndarray) -> np.ndarray:
    idx = net.bus_index()
    S = -(bus[:, PD] + 1j * bus[:, QD])
    for g in gen:
        if g[GEN_STATUS] > 0:
            S[idx[int(g[GEN_BUS])]] += g[PG] + 1j * g[QG]
    return S / net.baseMVA


def dsbus_dv(Ybus, V):
    """Polar derivatives (MATPOWER ``dSbus_dV``): returns (dS/dVa, dS/dVm) as CSR matrices."""
    Ibus = Ybus @ V
    dV = sp.diags(V)
    dI = sp.diags(Ibus)
    dVn = sp.diags(V / np.abs(V))
    dS_dVm = dV @ (Ybus @ dVn).conj() + dI.conj() @ dVn
    dS_dVa = 1j * (dV @ (dI - Ybus @ dV).conj())
    return dS_dVa.tocsr(), dS_dVm.tocsr()


def newton_pf(Ybus, Sbus, V0, ref, pv, pq, tol, max_it):
    """MATPOWER ``newtonpf``.  Returns (V, converged, iterations, normF)."""
    V = V0.astype(complex).copy()
    Va, Vm = np.angle(V), np.abs(V)
    pvpq = np.r_[pv, pq]
    npvpq, npq = pvpq.size, pq.size

    def mismatch(V):
        mis = V * np.conj(Ybus @ V) - Sbus
        return np.r_[mis[pvpq].real, mis[pq].imag]

    F = mismatch(V)
    normF = float(np.max(np.abs(F))) if F.size else 0.0
    if normF < tol:
        return V, True, 0, normF
    for it in range(1, max_it + 1):
        dS_dVa, dS_dVm = dsbus_dv(Ybus, V)
        J11 = dS_dVa[pvpq][:, pvpq].real
        J12 = dS_dVm[pvpq][:, pq].real
        J21 = dS_dVa[pq][:, pvpq].imag
        J22 = dS_dVm[pq][:, pq].imag
        J = sp.bmat([[J11, J12], [J21, J22]], format="csc")
        dx = -spla.spsolve(J, F)
        Va[pvpq] += dx[:npvpq]
        Vm[pq] += dx[npvpq:npvpq + npq]
        V = Vm * np.exp(1j * Va)
        Vm, Va = np.abs(V), np.angle(V)
        F = mismatch(V)
        normF = float(np.max(np.abs(F)))
        if not np.isfinite(normF):
            return V, False, it, normF
        if normF < tol:
            return V, True, it, normF
    return V, False, max_it, normF


def _distribute_q(net, gen, bus, Sinj, btype, ref):
    """MATPOWER ``pfsoln``: Qg of in-service generators at PV/REF buses, Pg of the slack generator.

    ``ref`` is the effective slack bus index set of :func:`bus_types` (it includes a promoted PV bus)."""
    idx = net.bus_index()
    gb = np.array([idx[int(b)] for b in gen[:, GEN_BUS]], dtype=int)
    on = np.where((gen[:, GEN_STATUS] > 0) & (btype[gb] != PQ))[0]
    if on.size == 0:
        return gen
    gbus = gb[on]
    Qinj = Sinj[gbus].imag * net.baseMVA + bus[gbus, QD]
    nb = bus.shape[0]
    count = np.bincount(gbus, minlength=nb)
    Qg = Qinj / count[gbus]
    if np.any(count[gbus] > 1):
        Qmax, Qmin = gen[on, QMAX].copy(), gen[on, QMIN].copy()
        M = np.abs(np.r_[Qg, Qmax[np.isfinite(Qmax)], Qmin[np.isfinite(Qmin)]]).max() * 10 + 1e3
        Qmax[np.isinf(Qmax)] = M
        Qmin[np.isinf(Qmin)] = -M
        Qtot = np.bincount(gbus, weights=Qg, minlength=nb)
        Qmn = np.bincount(gbus, weights=Qmin, minlength=nb)
        Qmx = np.bincount(gbus, weights=Qmax, minlength=nb)
        same = Qmx[gbus] == Qmn[gbus]
        frac = (Qtot[gbus] - Qmn[gbus]) / (Qmx[gbus] - Qmn[gbus] + np.finfo(float).eps)
        Qg = np.where(same, Qmin + (Qtot[gbus] - Qmn[gbus]) / count[gbus], Qmin + frac * (Qmax - Qmin))
    gen[on, QG] = Qg
    for r in np.asarray(ref, int):
        rows = on[gbus == r]
        if rows.size == 0:
            continue
        g0 = rows[0]
        gen[g0, PG] = Sinj[r].real * net.baseMVA + bus[r, PD] - gen[rows[1:], PG].sum()
    return gen


def solve_power_flow(net: ElectricNet, opts: ElectricOptions | None = None) -> ElectricResult:
    """Solve the AC power flow of ``net``.  The input network is not modified."""
    opts = opts or ElectricOptions()
    t0 = time.perf_counter()
    bus = net.bus.copy()
    gen = net.gen.copy()
    btype = bus[:, BUS_TYPE].astype(int).copy()
    Ybus, Yf, Yt = make_ybus(net)
    idx = net.bus_index()
    ref, pv, pq = bus_types(net, btype)
    # initial voltage (MATPOWER runpf): bus table Vm/Va, Vg on voltage-controlled buses
    if opts.start == "flat":
        V0 = np.ones(bus.shape[0], dtype=complex)
        V0[ref] = np.exp(1j * np.deg2rad(bus[ref, VA]))
    else:
        V0 = bus[:, VM] * np.exp(1j * np.deg2rad(bus[:, VA]))
    vcb = np.zeros(bus.shape[0], dtype=bool)
    vcb[ref] = True
    vcb[pv] = True
    for g in gen:
        b = idx[int(g[GEN_BUS])]
        if g[GEN_STATUS] > 0 and vcb[b]:
            V0[b] = g[VG] / abs(V0[b]) * V0[b] if abs(V0[b]) > 0 else g[VG]
    switched, total_it = [], 0
    fixedQ_bus = np.zeros(bus.shape[0], dtype=bool)
    converged, normF, V = False, np.inf, V0
    for _round in range(opts.max_qlim_rounds + 1):
        Sbus = make_sbus(net, gen, bus)
        V, converged, it, normF = newton_pf(Ybus, Sbus, V0, ref, pv, pq, opts.tol, opts.max_it)
        total_it += it
        if not converged:
            # Not converged (iteration limit, or a mismatch stalled at the round-off floor above opts.tol): the slack
            # Pg and the PV/REF Qg are still taken from the injections at the final iterate, as after convergence,
            # so that they belong to the voltages returned; result.converged stays False and no further Q-limit
            # round runs. A converged solve never enters this branch (its arithmetic is unchanged).
            with np.errstate(invalid="ignore", over="ignore"):
                Sinj = V * np.conj(Ybus @ V)
                gen = _distribute_q(net, gen, bus, Sinj, btype, ref)
            break
        Sinj = V * np.conj(Ybus @ V)
        gen = _distribute_q(net, gen, bus, Sinj, btype, ref)
        if not opts.enforce_q_lims:
            break
        gb = np.array([idx[int(b)] for b in gen[:, GEN_BUS]], dtype=int)
        on = (gen[:, GEN_STATUS] > 0) & (btype[gb] == PV)
        over = np.where(on & (gen[:, QG] > gen[:, QMAX] + opts.qlim_tol))[0]
        under = np.where(on & (gen[:, QG] < gen[:, QMIN] - opts.qlim_tol))[0]
        if over.size == 0 and under.size == 0:
            break
        for g, side, col in [(g, "max", QMAX) for g in over] + [(g, "min", QMIN) for g in under]:
            gen[g, QG] = gen[g, col]
            switched.append((int(g), int(gen[g, GEN_BUS]), side, float(gen[g, col])))
            b = gb[g]
            btype[b] = PQ
            fixedQ_bus[b] = True
        ref, pv, pq = bus_types(net, btype)
        V0 = V
    ref_viol = []
    is_ref = np.zeros(bus.shape[0], dtype=bool)
    is_ref[ref] = True
    for g in np.where(gen[:, GEN_STATUS] > 0)[0]:
        b = idx[int(gen[g, GEN_BUS])]
        if is_ref[b] and (gen[g, QG] > gen[g, QMAX] + opts.qlim_tol or gen[g, QG] < gen[g, QMIN] - opts.qlim_tol):
            ref_viol.append((int(g), int(gen[g, GEN_BUS]), float(gen[g, QG])))
    Vm, Va = np.abs(V), np.angle(V)
    bus_out = bus.copy()
    bus_out[:, VM] = Vm
    bus_out[:, VA] = np.rad2deg(Va)
    brr = np.zeros((net.branch.shape[0], 17))
    brr[:, :13] = net.branch[:, :13]
    Sf = V[[idx[int(x)] for x in net.branch[:, F_BUS]]] * np.conj(Yf @ V) * net.baseMVA
    St = V[[idx[int(x)] for x in net.branch[:, T_BUS]]] * np.conj(Yt @ V) * net.baseMVA
    off = net.branch[:, BR_STATUS] <= 0
    Sf[off] = 0
    St[off] = 0
    brr[:, PF], brr[:, QF], brr[:, PT], brr[:, QT] = Sf.real, Sf.imag, St.real, St.imag
    msg = "" if converged else f"Newton did not converge (|F|inf = {normF:.3e} p.u.)"
    promoted = not np.any(btype[ref] == REF)
    return ElectricResult(converged=bool(converged), iterations=int(total_it), max_mismatch_pu=float(normF), Vm=Vm,
                          Va_deg=np.rad2deg(Va), gen=gen, bus=bus_out, branch=brr, bus_type_final=btype,
                          qlim_switched=switched, ref_qlim_violation=ref_viol,
                          wall_s=time.perf_counter() - t0, message=msg,
                          ref_buses=[int(bus[r, BUS_I]) for r in ref], promoted_slack=bool(promoted))


def nodal_mismatch(net: ElectricNet, res: ElectricResult) -> np.ndarray:
    """Complex nodal mismatch (MW + j Mvar): specified injection minus computed, at the reported state."""
    Ybus = make_ybus(net)[0]
    V = res.V
    return make_sbus(net, res.gen, net.bus) * net.baseMVA - V * np.conj(Ybus @ V) * net.baseMVA
