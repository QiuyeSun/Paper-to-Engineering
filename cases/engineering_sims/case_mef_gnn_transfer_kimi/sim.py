"""Electricity-gas-heat multi-energy flow (MEF) under distribution-network switch reconfiguration:
topology graph-attention-convolution network with transfer learning (TGACN-TL, Wu & Xu 2024) as a surrogate
of a unified Newton-Raphson MEF solver, tested on radial topologies never seen in training.

System (self-built, all parameters assumed): IEEE 33-bus feeder (Baran & Wu 1989, 5 tie switches),
20-node medium-pressure gas network (one loop), 30-node radial district-heating network; coupling units:
heat-led gas-turbine CHP, electric boiler, heat pump.
"""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()
SEED = 20261207

# ------------------------------------------------------------------ electricity: IEEE 33-bus (Baran & Wu 1989)
BR33 = [(1, 2, .0922, .0470), (2, 3, .4930, .2511), (3, 4, .3660, .1864), (4, 5, .3811, .1941), (5, 6, .8190, .7070),
        (6, 7, .1872, .6188), (7, 8, .7114, .2351), (8, 9, 1.0300, .7400), (9, 10, 1.0440, .7400), (10, 11, .1966, .0650),
        (11, 12, .3744, .1238), (12, 13, 1.4680, 1.1550), (13, 14, .5416, .7129), (14, 15, .5910, .5260),
        (15, 16, .7463, .5450), (16, 17, 1.2890, 1.7210), (17, 18, .7320, .5740), (2, 19, .1640, .1565),
        (19, 20, 1.5042, 1.3554), (20, 21, .4095, .4784), (21, 22, .7089, .9373), (3, 23, .4512, .3083),
        (23, 24, .8980, .7091), (24, 25, .8960, .7011), (6, 26, .2030, .1034), (26, 27, .2842, .1447),
        (27, 28, 1.0590, .9337), (28, 29, .8042, .7006), (29, 30, .5075, .2585), (30, 31, .9744, .9630),
        (31, 32, .3105, .3619), (32, 33, .3410, .5302),
        (8, 21, 2.0, 2.0), (9, 15, 2.0, 2.0), (12, 22, 2.0, 2.0), (18, 33, 2.0, 2.0), (25, 29, 2.0, 2.0)]
LOAD33 = {2: (100, 60), 3: (90, 40), 4: (120, 80), 5: (60, 30), 6: (60, 20), 7: (200, 100), 8: (200, 100), 9: (60, 20),
          10: (60, 20), 11: (45, 30), 12: (60, 35), 13: (60, 35), 14: (120, 80), 15: (60, 10), 16: (60, 20), 17: (60, 20),
          18: (90, 40), 19: (90, 40), 20: (90, 40), 21: (90, 40), 22: (90, 40), 23: (90, 50), 24: (420, 200),
          25: (420, 200), 26: (60, 25), 27: (60, 25), 28: (60, 20), 29: (120, 70), 30: (200, 600), 31: (150, 70),
          32: (210, 100), 33: (60, 40)}
NE, NBR = 33, len(BR33)
VB_KV, SB_MVA = 12.66, 1.0
ZB = VB_KV ** 2 / SB_MVA
EF = np.array([b[0] - 1 for b in BR33]); ET = np.array([b[1] - 1 for b in BR33])
YSER = 1.0 / ((np.array([b[2] for b in BR33]) + 1j * np.array([b[3] for b in BR33])) / ZB)
RPU = np.array([b[2] for b in BR33]) / ZB
PL0 = np.zeros(NE); QL0 = np.zeros(NE)
for k, (p, q) in LOAD33.items():
    PL0[k - 1], QL0[k - 1] = p / 1e3, q / 1e3                     # MW = pu on 1 MVA
BASE_OPEN = (32, 33, 34, 35, 36)                                 # tie switches 33..37 (0-based branch index)
PV_BUS = np.array([14, 18, 22, 31, 33]) - 1
PV_CAP = np.array([0.30, 0.30, 0.30, 0.35, 0.30])                # MW
GT_BUS, HS_BUS = 25 - 1, 28 - 1                                  # gas-turbine CHP bus, heat-station (EB + HP) bus

# ------------------------------------------------------------------ gas: 20-node medium-pressure network (assumed)
GP = [(1, 2, 1.0, 150), (2, 3, 0.8, 125), (3, 4, 0.6, 100), (4, 5, 0.7, 80), (5, 6, 0.5, 65), (2, 7, 0.9, 125),
      (7, 8, 0.6, 100), (8, 9, 0.5, 80), (9, 10, 0.6, 65), (3, 11, 0.7, 125), (11, 12, 0.8, 100), (12, 13, 0.5, 80),
      (13, 14, 0.6, 65), (7, 15, 0.7, 80), (15, 16, 0.5, 65), (16, 17, 0.6, 65), (4, 18, 0.5, 65), (18, 19, 0.6, 50),
      (11, 20, 0.5, 65), (6, 17, 0.9, 65)]                       # last pipe closes the loop
GLOAD0 = {4: 50, 5: 80, 6: 60, 8: 70, 9: 50, 10: 60, 13: 80, 14: 50, 15: 60, 16: 50, 17: 60, 18: 40, 19: 50, 20: 60}
NG, NGP = 20, len(GP)
GF = np.array([p[0] - 1 for p in GP]); GT_ = np.array([p[1] - 1 for p in GP])
P_SRC = 300.0                                                    # kPa abs (0.2 MPa gauge class)
GT_GNODE = 12 - 1


def weymouth_c(L_km, D_mm, E=0.92, G=0.6, Tf=288.15, Z=0.95, Tb=288.15, Pb=101.325):
    """q [sm3/h] = C * sqrt(P1^2 - P2^2), P in kPa abs (SI Weymouth equation, q in m3/day / 24)."""
    return 3.7435e-3 * E * (Tb / Pb) * D_mm ** (8 / 3) / np.sqrt(G * Tf * L_km * Z) / 24.0


GC = np.array([weymouth_c(p[2], p[3]) for p in GP])
GL0 = np.zeros(NG)
for k, v in GLOAD0.items():
    GL0[k - 1] = v
HHV = 39.0e6                                                     # J/sm3
ETA_GT_E, HPR_GT = 0.30, 1.5                                     # electric efficiency, heat-to-power ratio
GDELTA = 0.1                                                     # sm3/h, smoothing of q|q| at zero flow

# ------------------------------------------------------------------ heat: 30-node radial district-heating network
HP_ = [(1, 2, 300, 250), (2, 3, 200, 200), (3, 4, 150, 150), (4, 5, 120, 100), (5, 6, 100, 80), (4, 7, 100, 80),
       (3, 8, 200, 150), (8, 9, 150, 125), (9, 10, 100, 80), (9, 11, 120, 80), (8, 12, 180, 100), (12, 13, 100, 80),
       (2, 14, 250, 200), (14, 15, 150, 150), (15, 16, 120, 125), (16, 17, 100, 100), (17, 18, 100, 80),
       (16, 19, 120, 80), (15, 20, 150, 100), (20, 21, 100, 80), (14, 22, 200, 150), (22, 23, 150, 125),
       (23, 24, 120, 100), (24, 25, 100, 80), (23, 26, 130, 80), (22, 27, 160, 100), (27, 28, 120, 80),
       (27, 29, 100, 80), (29, 30, 90, 65)]
HLOAD0 = {4: 110, 5: 130, 6: 120, 7: 120, 9: 100, 10: 130, 11: 120, 12: 110, 13: 140, 17: 120, 18: 130, 19: 120,
          20: 110, 21: 140, 23: 100, 24: 120, 25: 140, 26: 130, 28: 150, 30: 160}       # kW
NH, NHP = 30, len(HP_)
HPF = np.array([p[0] - 1 for p in HP_]); HPC = np.array([p[1] - 1 for p in HP_])
HLEN = np.array([p[2] for p in HP_], float); HDIA = np.array([p[3] for p in HP_], float)
HLAM = 0.20 + 1.0e-3 * HDIA                                      # W/(m K), heat-loss coefficient per pipe
CPW, TS_SRC, T_OUT = 4182.0, 80.0, 40.0
PARENT_PIPE = np.full(NH, -1)
PARENT_PIPE[HPC] = np.arange(NHP)
HL0 = np.zeros(NH)
for k, v in HLOAD0.items():
    HL0[k - 1] = v / 1e3                                         # MW
ETA_EB = 0.98
AG = np.zeros((NG, NGP)); AG[GT_, np.arange(NGP)] += 1; AG[GF, np.arange(NGP)] -= 1     # gas node-pipe incidence
AHF = np.zeros((NH, NHP)); AHF[HPF, np.arange(NHP)] = 1.0                              # heat: pipe leaves node

# ------------------------------------------------------------------ unknown vector layout
SL = {}
_o = 0
for _n, _k in (("th", NE - 1), ("vm", NE - 1), ("pg", NG - 1), ("q", NGP), ("m", NHP), ("ts", NH - 1), ("tr", NH), ("phi", 1)):
    SL[_n] = slice(_o, _o + _k); _o += _k
NX = _o


def ybus(open_set):
    on = np.ones(NBR, bool); on[list(open_set)] = False
    Y = np.zeros((NE, NE), complex)
    for k in np.where(on)[0]:
        f, t, y = EF[k], ET[k], YSER[k]
        Y[f, f] += y; Y[t, t] += y; Y[f, t] -= y; Y[t, f] -= y
    return Y


def is_radial(open_set):
    on = [k for k in range(NBR) if k not in open_set]
    if len(on) != NE - 1:
        return False
    par = list(range(NE))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]; a = par[a]
        return a
    for k in on:
        a, b = find(EF[k]), find(ET[k])
        if a == b:
            return False
        par[a] = b
    return True


def cop_hp(ta):
    return 2.8 + 0.06 * ta


class Scenario:
    """Inputs of one MEF scenario (all powers in MW = pu, gas in sm3/h)."""

    def __init__(self, pl, ql, pv, gl, hl, phi_eb, phi_hp, ta):
        self.pl, self.ql, self.pv, self.gl, self.hl = pl, ql, pv, gl, hl
        self.phi_eb, self.phi_hp, self.ta = phi_eb, phi_hp, ta
        self.couple = 1.0                                        # 0: electricity decoupled (IEEE 33 benchmark)

    def p_station(self):                                         # electric demand of EB + HP at the heat station
        return self.phi_eb / ETA_EB + self.phi_hp / cop_hp(self.ta)


def residual(X, sc, Y):
    """Batched residual of the unified MEF equations; X has shape (NX, K)."""
    K = X.shape[1]
    th = np.vstack([np.zeros((1, K)), X[SL["th"]]]); vm = np.vstack([np.ones((1, K)), X[SL["vm"]]])
    phi_gt = X[SL["phi"]][0]
    p_gt = phi_gt / HPR_GT
    V = vm * np.exp(1j * th)
    S = V * np.conj(Y @ V)
    pinj = np.zeros((NE, K)) - sc.pl[:, None]; pinj[PV_BUS] += sc.pv[:, None]
    pinj[GT_BUS] += sc.couple * p_gt; pinj[HS_BUS] -= sc.couple * sc.p_station()
    qinj = -sc.ql[:, None] * np.ones((1, K))
    r_e = np.vstack([(pinj - S.real)[1:], (qinj - S.imag)[1:]])
    # gas
    pg = np.vstack([np.full((1, K), P_SRC), X[SL["pg"]]])
    q = X[SL["q"]]
    r_w = (pg[GF] ** 2 - pg[GT_] ** 2 - dpi_of_q(q, GC[:, None])) / 1e3    # Weymouth pipe law, kPa^2 / 1000
    gl = sc.gl[:, None] * np.ones((1, K))
    gl[GT_GNODE] += p_gt * 1e6 / ETA_GT_E / HHV * 3600.0
    bal = AG @ q
    r_g = np.vstack([(bal - gl)[1:] / 100.0, r_w])
    # heat
    m = X[SL["m"]]
    ts = np.vstack([np.full((1, K), TS_SRC), X[SL["ts"]]]); tr = X[SL["tr"]]
    hl = sc.hl[:, None] * np.ones((1, K))
    mq = np.where(hl > 0, hl * 1e6 / (CPW * (ts - T_OUT)), 0.0)
    out = AHF @ m
    r_c = (m[PARENT_PIPE[1:]] - out[1:] - mq[1:])
    dec = np.exp(-HLAM[:, None] * HLEN[:, None] / (CPW * m))
    r_ts = ts[HPC] - sc.ta - (ts[HPF] - sc.ta) * dec
    tr_end = sc.ta + (tr[HPC] - sc.ta) * dec
    num = mq * T_OUT + AHF @ (m * tr_end)
    m_in = mq + out
    r_tr = tr - num / m_in
    m_root = out[0]
    r_s = (phi_gt + sc.phi_eb + sc.phi_hp) - CPW * m_root * (TS_SRC - tr[0]) / 1e6
    return np.vstack([r_e, r_g, r_c, r_ts, r_tr, r_s[None, :]])


def dpi_of_q(q, C):
    """Pressure-squared drop of a pipe for flow q (Weymouth, q|q| smoothed at zero flow)."""
    return q * np.sqrt(q * q + GDELTA ** 2) / (C * C)


def flat_start(sc):
    x = np.zeros(NX)
    x[SL["vm"]] = 1.0
    depth = np.zeros(NG)
    for k in range(NGP - 1):                                     # tree part, listed parent-first
        depth[GT_[k]] = depth[GF[k]] + 1
    x[SL["pg"]] = P_SRC - 2.0 * depth[1:]
    sub = sc.gl.copy()
    for k in range(NGP - 2, -1, -1):
        sub[GF[k]] += sub[GT_[k]]
    x[SL["q"]] = np.r_[sub[GT_[:NGP - 1]], 0.0]
    mq = sc.hl * 1e6 / (CPW * (TS_SRC - T_OUT))
    sub = mq.copy()
    for k in range(NHP - 1, -1, -1):                             # pipes listed parent-first: accumulate upward
        sub[HPF[k]] += sub[HPC[k]]
    x[SL["m"]] = np.maximum(sub[HPC], 0.05)
    x[SL["ts"]] = TS_SRC; x[SL["tr"]] = T_OUT
    x[SL["phi"]] = max(sc.hl.sum() - sc.phi_eb - sc.phi_hp, 0.05)
    return x


def newton(sc, Y, x0=None, tol=1e-9, itmax=30):
    """Unified (simultaneous) Newton-Raphson; Jacobian by batched central differences."""
    x = flat_start(sc) if x0 is None else x0.copy()
    for it in range(itmax + 1):
        r = residual(x[:, None], sc, Y)[:, 0]
        nr = np.max(np.abs(r))
        if not np.isfinite(nr):
            return x, it, False, nr
        if nr < tol:
            return x, it, True, nr
        h = 1e-7 * np.maximum(1.0, np.abs(x))
        Xp = x[:, None] + np.diag(h)
        Xm = x[:, None] - np.diag(h)
        F = residual(np.hstack([Xp, Xm]), sc, Y)
        J = (F[:, :NX] - F[:, NX:]) / (2 * h)
        try:
            dx = np.linalg.solve(J, -r)
        except np.linalg.LinAlgError:
            return x, it, False, nr
        a, best, xb = 1.0, np.inf, None
        n2 = np.linalg.norm(r)
        for _ in range(10):                                      # backtracking on the 2-norm (damped Newton)
            xn = x + a * dx
            xn[SL["m"]] = np.maximum(xn[SL["m"]], 1e-4)
            rn = np.linalg.norm(residual(xn[:, None], sc, Y)[:, 0])
            if np.isfinite(rn) and rn < best:
                best, xb = rn, xn
            if np.isfinite(rn) and rn < n2:
                break
            a *= 0.5
        if xb is None:
            return x, it, False, nr
        x = xb
    return x, itmax, False, nr


# ------------------------------------------------------------------ decomposed cross-check solver (independent code)
def tree_order(open_set):
    on = [k for k in range(NBR) if k not in open_set]
    adj = {i: [] for i in range(NE)}
    for k in on:
        adj[EF[k]].append((ET[k], k)); adj[ET[k]].append((EF[k], k))
    order, par, pbr, seen = [0], np.full(NE, -1), np.full(NE, -1), {0}
    i = 0
    while i < len(order):
        u = order[i]; i += 1
        for v, k in adj[u]:
            if v not in seen:
                seen.add(v); par[v] = u; pbr[v] = k; order.append(v)
    return order, par, pbr


def solve_heat_decomposed(sc, tol=1e-12):
    ts = np.full(NH, TS_SRC)
    for _ in range(200):
        mq = np.where(sc.hl > 0, sc.hl * 1e6 / (CPW * (ts - T_OUT)), 0.0)
        sub = mq.copy()
        for k in range(NHP - 1, -1, -1):
            sub[HPF[k]] += sub[HPC[k]]
        m = sub[HPC]
        dec = np.exp(-HLAM * HLEN / (CPW * m))
        tn = ts.copy()
        for k in range(NHP):
            tn[HPC[k]] = sc.ta + (tn[HPF[k]] - sc.ta) * dec[k]
        if np.max(np.abs(tn - ts)) < tol:
            ts = tn; break
        ts = tn
    mq = np.where(sc.hl > 0, sc.hl * 1e6 / (CPW * (ts - T_OUT)), 0.0)
    sub = mq.copy()
    for k in range(NHP - 1, -1, -1):
        sub[HPF[k]] += sub[HPC[k]]
    m = sub[HPC]; dec = np.exp(-HLAM * HLEN / (CPW * m))
    tr = np.zeros(NH); heat_in = mq * T_OUT; flow_in = mq.copy()
    for k in range(NHP - 1, -1, -1):                             # leaves first
        c = HPC[k]
        tr[c] = heat_in[c] / flow_in[c]
        heat_in[HPF[k]] += m[k] * (sc.ta + (tr[c] - sc.ta) * dec[k]); flow_in[HPF[k]] += m[k]
    tr[0] = heat_in[0] / flow_in[0]
    phi_gt = CPW * flow_in[0] * (TS_SRC - tr[0]) / 1e6 - sc.phi_eb - sc.phi_hp
    return m, ts, tr, phi_gt




def solve_gas_hardy_cross(sc, gt_flow, tol=1e-10):
    """Loop-flow (Hardy-Cross) method: tree flows by accumulation, one loop corrected in flow space."""
    load = sc.gl.copy(); load[GT_GNODE] += gt_flow
    # loop: last pipe (6->17); tree path 6-5-4-3-2-7-15-16-17
    tree = list(range(NGP - 1))
    par_pipe = np.full(NG, -1)
    for k in tree:
        par_pipe[GT_[k]] = k

    def path_to_root(n):
        p = []
        while n != 0:
            p.append(par_pipe[n]); n = GF[par_pipe[n]]
        return p
    a, b = path_to_root(GF[-1]), path_to_root(GT_[-1])
    common = set(a) & set(b)
    loop = {NGP - 1: 1.0}
    for k in a:
        if k not in common:
            loop[k] = 1.0                                        # ancestor -> node 6: along pipe direction
    for k in b:
        if k not in common:
            loop[k] = -1.0                                       # node 17 -> ancestor: against pipe direction
    ql = 0.0
    for _ in range(100):
        q = np.zeros(NGP)
        sub = load.copy()
        sub[GF[-1]] += ql; sub[GT_[-1]] -= ql                    # loop pipe carries ql from 6 to 17
        for k in range(NGP - 2, -1, -1):
            sub[GF[k]] += sub[GT_[k]]
        q[:NGP - 1] = sub[GT_[:NGP - 1]]; q[-1] = ql
        f = sum(s * dpi_of_q(q[k], GC[k]) for k, s in loop.items())
        df = sum((dpi_of_q(q[k] + 1e-6, GC[k]) - dpi_of_q(q[k] - 1e-6, GC[k])) / 2e-6 for k in loop)
        dq = -f / df
        ql += dq
        if abs(dq) < tol:
            break
    q = np.zeros(NGP); sub = load.copy(); sub[GF[-1]] += ql; sub[GT_[-1]] -= ql
    for k in range(NGP - 2, -1, -1):
        sub[GF[k]] += sub[GT_[k]]
    q[:NGP - 1] = sub[GT_[:NGP - 1]]; q[-1] = ql
    p2 = np.zeros(NG); p2[0] = P_SRC ** 2
    for k in range(NGP - 1):
        p2[GT_[k]] = p2[GF[k]] - dpi_of_q(q[k], GC[k])
    return np.sqrt(p2), q


def solve_elec_bfs(sc, open_set, p_gt, tol=1e-13):
    order, par, pbr = tree_order(open_set)
    s = -(sc.pl + 1j * sc.ql)
    s[PV_BUS] += sc.pv; s[GT_BUS] += sc.couple * p_gt; s[HS_BUS] -= sc.couple * sc.p_station()
    V = np.ones(NE, complex)
    for _ in range(200):
        I = np.conj(s / V)                                       # injected current
        Ib = np.zeros(NE, complex)                               # current in branch feeding node
        acc = -I.copy()
        for n in reversed(order[1:]):
            Ib[n] = acc[n]; acc[par[n]] += acc[n]
        Vn = V.copy()
        for n in order[1:]:
            Vn[n] = Vn[par[n]] - Ib[n] / YSER[pbr[n]]
        if np.max(np.abs(Vn - V)) < tol:
            V = Vn; break
        V = Vn
    return V


def full_decomposed(sc, open_set):
    m, ts, tr, phi_gt = solve_heat_decomposed(sc)
    p_gt = phi_gt / HPR_GT
    pg, q = solve_gas_hardy_cross(sc, p_gt * 1e6 / ETA_GT_E / HHV * 3600.0)
    V = solve_elec_bfs(sc, open_set, p_gt)
    x = np.zeros(NX)
    x[SL["th"]] = np.angle(V[1:]); x[SL["vm"]] = np.abs(V[1:]); x[SL["pg"]] = pg[1:]; x[SL["q"]] = q
    x[SL["m"]] = m; x[SL["ts"]] = ts[1:]; x[SL["tr"]] = tr; x[SL["phi"]] = phi_gt
    return x


# ------------------------------------------------------------------ derived quantities
def gas_flows(x):
    return x[SL["q"]]


def branch_flows(x, open_set):
    """Sending-end active power on every branch (MW); open branches are 0."""
    th = np.r_[0.0, x[SL["th"]]]; vm = np.r_[1.0, x[SL["vm"]]]
    V = vm * np.exp(1j * th)
    sf = V[EF] * np.conj((V[EF] - V[ET]) * YSER)
    p = sf.real.copy(); p[list(open_set)] = 0.0
    return p


def closures(x, sc, open_set):
    th = np.r_[0.0, x[SL["th"]]]; vm = np.r_[1.0, x[SL["vm"]]]
    V = vm * np.exp(1j * th)
    on = np.ones(NBR, bool); on[list(open_set)] = False
    ib = (V[EF] - V[ET]) * YSER
    loss = np.sum((np.abs(ib) ** 2 * RPU)[on])
    Y = ybus(open_set)
    p_slack = (V[0] * np.conj(Y[0] @ V)).real
    p_gt = x[SL["phi"]][0] / HPR_GT
    e_cl = abs(p_slack + sc.pv.sum() + p_gt - sc.pl.sum() - sc.p_station() - loss)
    q = gas_flows(x)
    g_in = q[GF == 0].sum()
    g_cl = abs(g_in - sc.gl.sum() - p_gt * 1e6 / ETA_GT_E / HHV * 3600.0) / g_in
    m = x[SL["m"]]; ts = np.r_[TS_SRC, x[SL["ts"]]]; tr = x[SL["tr"]]
    dec = np.exp(-HLAM * HLEN / (CPW * m))
    loss_s = CPW * m * (ts[HPF] - ts[HPC]) / 1e6
    loss_r = CPW * m * (tr[HPC] - (sc.ta + (tr[HPC] - sc.ta) * dec)) / 1e6
    # source supplies cp*m*(Ts_src - Tr_root); loads take cp*mq*(Ts - T_out) = phi; pipe losses close the balance
    m_root = m[HPF == 0].sum()
    src = CPW * m_root * (TS_SRC - tr[0]) / 1e6
    h_cl = abs(src - sc.hl.sum() - loss_s.sum() - loss_r.sum()) / src
    return e_cl, g_cl, h_cl, loss


# ------------------------------------------------------------------ scenarios, topologies, labels
def sample_scenario(rng, high_unc=False):
    lf = rng.uniform(0.6, 1.1)
    fe = lf * (1 + 0.1 * rng.standard_normal(NE))
    if high_unc:
        g = rng.uniform(0.0, 1.0); pv = PV_CAP * np.clip(g * (1 + 0.3 * rng.standard_normal(5)), 0, 1.0)
    else:
        g = rng.uniform(0.0, 0.8); pv = PV_CAP * np.clip(g * (1 + 0.1 * rng.standard_normal(5)), 0, 1.0)
    gl = GL0 * rng.uniform(0.6, 1.2) * (1 + 0.1 * rng.standard_normal(NG))
    hl = HL0 * rng.uniform(0.5, 1.1) * (1 + 0.1 * rng.standard_normal(NH))
    return Scenario(PL0 * fe, QL0 * fe, pv, np.maximum(gl, 0), np.maximum(hl, 0),
                    rng.uniform(0.0, 0.4), rng.uniform(0.2, 0.6), rng.uniform(-10.0, 10.0))


def nominal_scenario():
    return Scenario(PL0.copy(), QL0.copy(), np.zeros(5), GL0.copy(), HL0.copy(), 0.2, 0.4, 0.0)


def sample_topologies(rng, n, exclude, vmin=0.90):
    out = []
    while len(out) < n:
        op = tuple(sorted(rng.choice(NBR, 5, replace=False).tolist()))
        if op in exclude or op in out or not is_radial(op):
            continue
        x, _, ok, _ = newton(nominal_scenario(), ybus(op))
        if ok and np.r_[1.0, x[SL["vm"]]].min() >= vmin:
            out.append(op)
    return out


def label_set(rng, topo, n, high_unc=False):
    """NR labels for n random scenarios on one topology (warm-started from the topology's nominal solution)."""
    Y = ybus(topo)
    xn, _, _, _ = newton(nominal_scenario(), Y)
    S, X, its = [], [], []
    for _ in range(n):
        sc = sample_scenario(rng, high_unc)
        x, it, ok, _ = newton(sc, Y, x0=xn)
        if not ok:
            x, it, ok, _ = newton(sc, Y)
        if not ok:
            raise RuntimeError("NR failed")                      # never silently drop a scenario
        S.append(sc); X.append(x); its.append(it)
    return S, np.array(X), its


# ------------------------------------------------------------------ graph inputs for the surrogate
NN = NE + NG + NH                                                # 83 graph nodes
NF0 = 11                                                         # injection / type features
NF = NF0 + 2                                                     # + path resistance and reactance to the substation
_PATH = {}


def path_rx(topo):
    """Cumulative series R and X (pu) from the substation to every bus along the current radial tree."""
    if topo not in _PATH:
        order, par, pbr = tree_order(topo)
        z = np.zeros(NE, complex)
        for n in order[1:]:
            z[n] = z[par[n]] + 1.0 / YSER[pbr[n]]
        _PATH[topo] = np.c_[z.real, z.imag]
    return _PATH[topo]


def node_features(sc, topo):
    f = np.zeros((NN, NF))
    f[:NE, NF0:] = path_rx(topo) * 10.0
    f[:NE, 0] = sc.pl; f[:NE, 1] = sc.ql; f[PV_BUS, 2] = sc.pv
    f[NE:NE + NG, 3] = sc.gl / 100.0
    f[NE + NG:, 4] = sc.hl * 10.0
    f[NE + NG, 5] = sc.phi_eb; f[NE + NG, 6] = sc.phi_hp
    f[HS_BUS, 5] = sc.phi_eb; f[HS_BUS, 6] = sc.phi_hp
    f[:, 7] = sc.ta / 10.0
    f[:NE, 8] = 1; f[NE:NE + NG, 9] = 1; f[NE + NG:, 10] = 1
    return f


def graph_shift(topo):
    """Normalised adjacency D^-1/2 (A+I) D^-1/2 of the coupled electricity-gas-heat graph (switch-dependent)."""
    A = np.eye(NN)
    on = np.ones(NBR, bool); on[list(topo)] = False
    for k in np.where(on)[0]:
        A[EF[k], ET[k]] = A[ET[k], EF[k]] = 1
    for k in range(NGP):
        A[NE + GF[k], NE + GT_[k]] = A[NE + GT_[k], NE + GF[k]] = 1
    for k in range(NHP):
        A[NE + NG + HPF[k], NE + NG + HPC[k]] = A[NE + NG + HPC[k], NE + NG + HPF[k]] = 1
    for a, b in ((GT_BUS, NE + GT_GNODE), (GT_BUS, NE + NG), (NE + GT_GNODE, NE + NG), (HS_BUS, NE + NG)):
        A[a, b] = A[b, a] = 1
    d = 1 / np.sqrt(A.sum(1))
    return A * d[:, None] * d[None, :]


def targets(X):
    return np.asarray(X)


NOUT = NX


# ------------------------------------------------------------------ TGACN surrogate (torch, CPU, deterministic)
import torch                                                     # noqa: E402
from torch import nn                                             # noqa: E402

torch.set_num_threads(4)
torch.use_deterministic_algorithms(True)


class Head(nn.Module):
    """Three fully connected layers plus a parallel linear bypass from the nodal injections to the outputs
    (the bypass lets the head converge within the short training budget of this verification)."""

    def __init__(self, nz, w=(256, 256)):
        super().__init__()
        self.nz = nz
        self.mlp = nn.Sequential(nn.Linear(nz + NN * NF, w[0]), nn.ReLU(), nn.Linear(w[0], w[1]), nn.ReLU(),
                                 nn.Linear(w[1], NOUT))
        self.lin = nn.Linear(NN * NF0, NOUT)                     # bypass sees injections only, no topology
        with torch.no_grad():
            self.mlp[-1].weight.mul_(0.1); self.mlp[-1].bias.zero_()

    def forward(self, Z):
        return self.mlp(Z) + self.lin(Z[:, self.nz:].reshape(len(Z), NN, NF)[..., :NF0].flatten(1))


class TGACN(nn.Module):
    """Graph convolution with the topology graph-shift operator A, multi-head attention + position-wise FFN,
    then three fully connected layers (the only part re-trained after a reconfiguration)."""

    def __init__(self, h=32, heads=2, n_gc=4, w=(256, 256)):
        super().__init__()
        self.inp = nn.Linear(NF, h)
        self.gc = nn.ModuleList([nn.Linear(h, h) for _ in range(n_gc)])
        self.heads, self.dk = heads, h // heads
        self.qkv = nn.Linear(h, 3 * h)
        self.ao = nn.Linear(h, h)
        self.ln1, self.ln2 = nn.LayerNorm(h), nn.LayerNorm(h)
        self.ffn = nn.Sequential(nn.Linear(h, 2 * h), nn.ReLU(), nn.Linear(2 * h, h))
        self.fc = Head(NN * h, w)

    def body(self, X, A):
        z = torch.relu(self.inp(X))
        B, n, h = z.shape
        groups = [(A, None)] if torch.is_tensor(A) else A        # A: (n, n) tensor or [(A_u, sample index), ...]
        for g in self.gc:
            y = g(z)
            out = torch.zeros_like(y) if len(groups) > 1 else None
            for Au, idx in groups:
                yu = y if idx is None else y[idx]
                bu = yu.shape[0]
                ru = (Au @ yu.permute(1, 0, 2).reshape(n, bu * h)).reshape(n, bu, h).permute(1, 0, 2)
                if out is None:
                    out = ru
                else:
                    out = out.index_put((idx,), ru)
            z = z + torch.relu(out)
        q, k, v = self.qkv(z).view(B, n, 3, self.heads, self.dk).permute(2, 0, 3, 1, 4)
        att = torch.softmax(q @ k.transpose(-1, -2) / self.dk ** 0.5, dim=-1)
        a = (att @ v).transpose(1, 2).reshape(B, n, h)
        z = self.ln1(z + self.ao(a))
        z = self.ln2(z + self.ffn(z))
        return torch.cat([z.flatten(1), X.flatten(1)], dim=1)    # graph embedding + raw nodal injections

    def forward(self, X, A):
        return self.fc(self.body(X, A))


class FCN(nn.Module):
    """Conventional fully connected surrogate (no topology input)."""

    def __init__(self, w=(512, 512, 256)):
        super().__init__()
        self.net = nn.Sequential(nn.Linear(NN * NF0, w[0]), nn.ReLU(), nn.Linear(w[0], w[1]), nn.ReLU(),
                                 nn.Linear(w[1], w[2]), nn.ReLU(), nn.Linear(w[2], NOUT))
        self.lin = nn.Linear(NN * NF0, NOUT)                     # same linear bypass as the TGACN head
        with torch.no_grad():
            self.net[-1].weight.mul_(0.1); self.net[-1].bias.zero_()

    def forward(self, X, A):
        X = X[..., :NF0]                                         # no topology information
        return self.net(X.flatten(1)) + self.lin(X.flatten(1))


class Data:
    def __init__(self, S, X, topo_list):
        self.F = np.array([node_features(s, t) for s, t in zip(S, topo_list)], np.float32)
        self.T = targets(X).astype(np.float32)
        self.X = X
        self.topo = list(topo_list)
        self.S = S

    def sub(self, idx):
        d = Data.__new__(Data)
        d.F, d.T, d.X = self.F[idx], self.T[idx], self.X[idx]
        d.topo = [self.topo[i] for i in idx]; d.S = [self.S[i] for i in idx]
        return d


def to_t(d, norm):
    F = torch.from_numpy((d.F - norm["fm"]) / norm["fs"])
    Y = torch.from_numpy((d.T - norm["ym"]) / norm["ys"])
    return F, Y


def batches(topo, batch, g):
    """Shuffled mini-batches mixing topologies; each returns its samples grouped by topology."""
    perm = torch.randperm(len(topo), generator=g)
    out = []
    for i in range(0, len(topo), batch):
        idx = perm[i:i + batch]
        grp = {}
        for j, k in enumerate(idx.tolist()):
            grp.setdefault(topo[k], []).append(j)
        out.append((list(grp.items()), idx))
    return out


def group_A(grp, A_cache):
    return [(A_cache[t], torch.tensor(js)) for t, js in grp]


def _ridge_all(X, T, lams):
    """Ridge solutions for several penalties via one SVD (X already has an intercept column, not penalised
    separately: inputs are standardised so the intercept is nearly orthogonal)."""
    U, S, Vt = np.linalg.svd(X, full_matrices=False)
    UT = U.T @ T
    n = len(X)
    return [Vt.T @ ((S / (S ** 2 + lam * n))[:, None] * UT) for lam in lams]


def ridge_init(lin, F, Y, lams=(1e-4, 1e-3, 1e-2, 1e-1, 1.0, 10.0), seed=0):
    """Closed-form ridge fit of the linear bypass (Adam alone converges too slowly on the collinear nodal
    features). The penalty is chosen per output on a 20 % hold-out, then refitted on all samples; the
    bypass is then frozen and the gradient-trained layers learn the remaining nonlinear, topology-dependent part."""
    X = F[..., :NF0].flatten(1).double().numpy(); T = Y.double().numpy()
    Xa = np.hstack([X, np.ones((len(X), 1))])
    perm = np.random.default_rng(seed).permutation(len(X)); nv = len(X) // 5
    va, tr = perm[:nv], perm[nv:]
    Ws = _ridge_all(Xa[tr], T[tr], lams)
    err = np.array([np.mean((Xa[va] @ W - T[va]) ** 2, axis=0) for W in Ws])
    best = np.argmin(err, axis=0)
    Wf = _ridge_all(Xa, T, lams)
    W = np.zeros((Xa.shape[1], T.shape[1]))
    for j in range(T.shape[1]):
        W[:, j] = Wf[best[j]][:, j]
    with torch.no_grad():
        lin.weight.copy_(torch.from_numpy(W[:-1].T)); lin.bias.copy_(torch.from_numpy(W[-1]))
    lin.requires_grad_(False)


def train(model, F, Y, topo, A_cache, epochs, lr, params=None, batch=64, seed=0):
    torch.manual_seed(seed)
    opt = torch.optim.Adam(params if params is not None else [p for p in model.parameters() if p.requires_grad], lr=lr)
    g = torch.Generator().manual_seed(seed)
    nb = len(batches(topo, batch, torch.Generator().manual_seed(0)))
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs * nb)
    model.train()
    t0 = time.perf_counter()
    for _ in range(epochs):
        for grp, idx in batches(topo, batch, g):
            loss = torch.mean((model(F[idx], group_A(grp, A_cache)) - Y[idx]) ** 2)
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
    model.eval()
    return time.perf_counter() - t0


def train_head(fc, Z, Y, epochs, lr, seed=0):
    """Transfer step: re-train only the three fully connected layers on cached (frozen) graph embeddings."""
    torch.manual_seed(seed)
    opt = torch.optim.Adam(fc.mlp.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    t0 = time.perf_counter()
    for _ in range(epochs):
        loss = torch.mean((fc(Z) - Y) ** 2)
        opt.zero_grad(); loss.backward(); opt.step(); sched.step()
    return time.perf_counter() - t0


def predict(model, F, topo, A_cache, norm):
    out = np.zeros((F.shape[0], NOUT), np.float32)
    with torch.no_grad():
        for t in set(topo):
            idx = [i for i, x in enumerate(topo) if x == t]
            out[idx] = model(F[idx], A_cache[t]).numpy()
    return out.astype(float) * norm["ys"] + norm["ym"]


def errors(P, d):
    """Error metrics in engineering units; P are de-normalised predictions (n, NOUT)."""
    T = d.T.astype(float)
    E = np.abs(P - T)
    vm = E[:, SL["vm"]]; th = np.degrees(E[:, SL["th"]])
    pg = E[:, SL["pg"]]; mm = E[:, SL["m"]]
    tt = np.hstack([E[:, SL["ts"]], E[:, SL["tr"]]])
    gq = E[:, SL["q"]]
    bf = np.array([np.abs(branch_flows(P[i, :NX], d.topo[i]) - branch_flows(d.X[i], d.topo[i]))
                   for i in range(len(P))]) * 1e3
    on = np.array([[k not in t for k in range(NBR)] for t in d.topo])
    # MAPE over magnitude quantities (V, gas pressure, heat temperatures, heat and gas flows above 5 sm3/h)
    mag = np.hstack([T[:, SL["vm"]], T[:, SL["pg"]], T[:, SL["ts"]], T[:, SL["tr"]], T[:, SL["m"]], T[:, SL["q"]]])
    emag = np.hstack([vm, pg, tt, mm, gq])
    keep = np.abs(mag) > 1e-9
    keep[:, -NGP:] = np.abs(T[:, SL["q"]]) > 5.0
    mape = 100 * np.mean(emag[keep] / np.abs(mag[keep]))
    return {"vm_mae": vm.mean(), "vm_p95": np.percentile(vm, 95), "vm_max": vm.max(), "th_mae": th.mean(),
            "pg_mae": pg.mean(), "gq_mae": gq.mean(), "m_mae": mm.mean(), "t_mae": tt.mean(),
            "bf_mae": bf[on].mean(), "bf_p95": np.percentile(bf[on], 95), "mape": mape,
            "phi_mae": E[:, SL["phi"]].mean()}


# ------------------------------------------------------------------ experiment
N_SRC_TOPO, N_SRC_PER, N_TEST_PER = 6, 400, 40
N_NEW_TOPO, N_FT_POOL, N_NEW_TEST = 8, 200, 100
FT_SIZES = (25, 50, 100, 200)
N_FT_MAIN = 100
SCR_SIZES = (25, 100)
E_SRC, E_HEAD, E_SCRATCH = 25, 300, 200


def build(rng, topos, n, high_unc=False):
    S, X, tp, its = [], [], [], []
    for t in topos:
        s, x, it = label_set(rng, t, n, high_unc)
        S += s; X.append(x); tp += [t] * n; its += it
    return Data(S, np.vstack(X), tp), its


def gnn_residual(x, sc, Y):
    """Max active-power mismatch (kW) and heat-balance mismatch (kW) of a surrogate state."""
    r = residual(x[:, None], sc, Y)[:, 0]
    return np.max(np.abs(r[:NE - 1])) * 1e3, abs(r[-1]) * 1e3


def main():
    rng = np.random.default_rng(SEED)
    timing = {}
    # ---- 1. solver verification: IEEE 33 benchmark, decomposed cross-check, conservation
    scb = nominal_scenario(); scb.couple = 0.0; scb.pv[:] = 0.0
    xb, _, okb, _ = newton(scb, ybus(BASE_OPEN))
    vb = np.r_[1.0, xb[SL["vm"]]]
    bench_loss = closures(xb, scb, BASE_OPEN)[3] * 1e3
    bench_vmin = vb.min(); bench_bus = int(np.argmin(vb)) + 1
    vb_bfs = np.abs(solve_elec_bfs(scb, BASE_OPEN, 0.0))

    t = time.perf_counter()
    src = [BASE_OPEN] + sample_topologies(rng, N_SRC_TOPO - 1, [BASE_OPEN])
    new = sample_topologies(rng, N_NEW_TOPO, src)
    timing["topologies"] = time.perf_counter() - t
    t = time.perf_counter()
    Dsrc, its_src = build(rng, src, N_SRC_PER)
    Dtest, _ = build(rng, src, N_TEST_PER)
    Dhigh, _ = build(rng, src, N_TEST_PER, high_unc=True)
    Dnew = [build(rng, [tp], N_FT_POOL + N_NEW_TEST)[0] for tp in new]
    n_labels = len(Dsrc.S) + len(Dtest.S) + len(Dhigh.S) + sum(len(d.S) for d in Dnew)
    timing["labels"] = time.perf_counter() - t

    # decomposed cross-check + closures on the unseen-topology test scenarios (and high-uncertainty ones)
    dmax = {"vm": 0.0, "th": 0.0, "pg": 0.0, "m": 0.0, "t": 0.0, "phi": 0.0}
    cl = np.zeros(3)
    ncheck = 0
    for d in Dnew + [Dhigh]:
        for i in range(0, len(d.S), 10):
            xd = full_decomposed(d.S[i], d.topo[i]); x = d.X[i]
            dmax["vm"] = max(dmax["vm"], np.max(np.abs(x[SL["vm"]] - xd[SL["vm"]])))
            dmax["th"] = max(dmax["th"], np.degrees(np.max(np.abs(x[SL["th"]] - xd[SL["th"]]))))
            dmax["pg"] = max(dmax["pg"], np.max(np.abs(x[SL["pg"]] - xd[SL["pg"]])))
            dmax["m"] = max(dmax["m"], np.max(np.abs(x[SL["m"]] - xd[SL["m"]])))
            dmax["t"] = max(dmax["t"], np.max(np.abs(np.r_[x[SL["ts"]], x[SL["tr"]]] - np.r_[xd[SL["ts"]], xd[SL["tr"]]])))
            dmax["phi"] = max(dmax["phi"], abs(x[SL["phi"]][0] - xd[SL["phi"]][0]))
            c = closures(x, d.S[i], d.topo[i])
            cl = np.maximum(cl, c[:3]); ncheck += 1

    # ---- 2. source training
    A_cache = {tp: torch.from_numpy(graph_shift(tp).astype(np.float32)) for tp in src + new}
    fm = Dsrc.F.reshape(-1, NF).mean(0); fs = Dsrc.F.reshape(-1, NF).std(0) + 1e-6
    fm[8:NF0], fs[8:NF0] = 0.0, 1.0
    norm = {"fm": fm.astype(np.float32), "fs": fs.astype(np.float32),
            "ym": Dsrc.T.mean(0).astype(np.float32), "ys": np.where(Dsrc.T.std(0) > 1e-6, Dsrc.T.std(0), 1.0).astype(np.float32)}  # constant outputs (leaf Tr) unscaled
    F, Yt = to_t(Dsrc, norm)
    torch.manual_seed(SEED % 1000)
    model = TGACN()
    ridge_init(model.fc.lin, F, Yt)
    timing["train_src"] = train(model, F, Yt, Dsrc.topo, A_cache, E_SRC, 2e-3, seed=1)
    torch.manual_seed(SEED % 1000 + 1)
    fcn = FCN()
    ridge_init(fcn.lin, F, Yt)
    timing["train_fcn"] = train(fcn, F, Yt, Dsrc.topo, A_cache, E_SRC, 1e-3, seed=2)
    n_par = sum(p.numel() for p in model.parameters()); n_fc = sum(p.numel() for p in model.fc.mlp.parameters())

    Ft, _ = to_t(Dtest, norm)
    e_seen = errors(predict(model, Ft, Dtest.topo, A_cache, norm), Dtest)
    e_seen_fcn = errors(predict(fcn, Ft, Dtest.topo, A_cache, norm), Dtest)
    Fh, _ = to_t(Dhigh, norm)
    e_high = errors(predict(model, Fh, Dhigh.topo, A_cache, norm), Dhigh)

    # ---- 3. unseen topologies: zero-shot, transfer (FC only), scratch, conventional FCN
    per = []
    curve = {n: [] for n in FT_SIZES}
    curve_scr = {n: [] for n in SCR_SIZES}
    t_head, t_scr = [], []
    tl_models = []
    for k, (tp, d) in enumerate(zip(new, Dnew)):
        Fn, Yn = to_t(d, norm)
        te = list(range(N_FT_POOL, N_FT_POOL + N_NEW_TEST))
        dte = d.sub(te)
        e0 = errors(predict(model, Fn[te], dte.topo, A_cache, norm), dte)
        ef = errors(predict(fcn, Fn[te], dte.topo, A_cache, norm), dte)
        with torch.no_grad():
            Z = model.body(Fn, A_cache[tp])
        res_tl = {}
        for n in FT_SIZES:
            fc = TGACN().fc
            fc.load_state_dict(model.fc.state_dict())
            t0h = time.perf_counter()
            ridge_init(fc.lin, Fn[:n], Yn[:n])                   # the head's linear bypass is refitted too
            th = train_head(fc, Z[:n], Yn[:n], E_HEAD, 1e-3, seed=10 + k) + time.perf_counter() - t0h
            with torch.no_grad():
                P = fc(Z[te]).numpy().astype(float) * norm["ys"] + norm["ym"]
            res_tl[n] = errors(P, dte)
            curve[n].append(res_tl[n])
            if n == N_FT_MAIN:
                t_head.append(th)
                tl_models.append(fc)
        for n in SCR_SIZES:
            torch.manual_seed(100 + k)
            scr = TGACN()
            t0s = time.perf_counter()
            ridge_init(scr.fc.lin, Fn[:n], Yn[:n])
            ts = train(scr, Fn[:n], Yn[:n], d.topo[:n], A_cache, E_SCRATCH, 2e-3, batch=n, seed=20 + k)
            t_fit = time.perf_counter() - t0s                    # training time only (excludes evaluation)
            esn = errors(predict(scr, Fn[te], dte.topo, A_cache, norm), dte)
            curve_scr[n].append(esn)
            if n == N_FT_MAIN:
                es = esn; t_scr.append(t_fit)
        per.append({"topo": [b + 1 for b in tp], "zero": e0, "fcn": ef, "tl": res_tl[N_FT_MAIN], "scratch": es})
        print(f"topo {k}: open {[b + 1 for b in tp]} zero {e0['vm_mae']:.5f} fcn {ef['vm_mae']:.5f} "
              f"TL {res_tl[N_FT_MAIN]['vm_mae']:.5f} scratch {es['vm_mae']:.5f}", flush=True)

    def pooled(key):
        out = {}
        for m in per[0][key]:
            out[m] = float(np.mean([p[key][m] for p in per]))
        return out
    E0, EF, ETL, ESC = pooled("zero"), pooled("fcn"), pooled("tl"), pooled("scratch")

    # ---- 4. speed and warm start on unseen topologies
    nr_t, nr_it, ws_t, ws_it, ws_ok, nr_ok, res_p, res_h = [], [], [], [], [], [], [], []
    inf_t = []
    for k, (tp, d) in enumerate(zip(new, Dnew)):
        Y = ybus(tp)
        te = list(range(N_FT_POOL, N_FT_POOL + N_NEW_TEST))
        t = time.perf_counter()                                  # full surrogate chain for the batch
        Fb = torch.from_numpy((np.array([node_features(d.S[i], tp) for i in te], np.float32) - norm["fm"]) / norm["fs"])
        with torch.no_grad():
            Pz = tl_models[k](model.body(Fb, A_cache[tp])).numpy().astype(float) * norm["ys"] + norm["ym"]
        _ = [branch_flows(Pz[j, :NX], tp) for j in range(len(te))]
        inf_t.append((time.perf_counter() - t) / len(te))
        for j, i in enumerate(te[:15]):
            sc = d.S[i]
            t = time.perf_counter(); _, it, ok, _ = newton(sc, Y); nr_t.append(time.perf_counter() - t)
            nr_it.append(it); nr_ok.append(ok)
            x0 = Pz[j, :NX].copy(); x0[SL["m"]] = np.maximum(x0[SL["m"]], 1e-3)
            t = time.perf_counter(); _, it, ok, _ = newton(sc, Y, x0=x0); ws_t.append(time.perf_counter() - t)
            ws_it.append(it); ws_ok.append(ok)
            rp, rh = gnn_residual(x0, sc, Y); res_p.append(rp); res_h.append(rh)
    t = time.perf_counter()
    for _ in range(20):
        with torch.no_grad():
            tl_models[0](model.body(Fb[:1], A_cache[new[0]]))
    inf_single = (time.perf_counter() - t) / 20
    nr_mean, inf_mean = float(np.mean(nr_t)), float(np.mean(inf_t))
    speedup = nr_mean / inf_mean

    # ---- 5. checks (thresholds fixed before running)
    tl_better_scr = sum(p["tl"]["vm_mae"] < p["scratch"]["vm_mae"] for p in per)
    tl_better_zero = sum(p["tl"]["vm_mae"] < p["zero"]["vm_mae"] for p in per)
    checks = [
        {"name_zh": "统一牛顿法全部收敛", "ok": bool(okb and all(nr_ok) and all(ws_ok)),
         "detail_zh": f"{n_labels} 个样本标签全部收敛（容差 1e-9，失败不剔除而直接报错）；平均 {np.mean(its_src):.1f} 次迭代（热启动自拓扑标称解）"},
        {"name_zh": "IEEE 33 节点公开基准", "ok": bool(abs(bench_loss - 202.68) < 0.5 and abs(bench_vmin - 0.9131) < 5e-4
                                                and np.max(np.abs(vb - vb_bfs)) < 1e-8),
         "detail_zh": f"无分布式电源、额定负荷：网损 {bench_loss:.2f} kW（文献 202.68），最低电压 {bench_vmin:.4f} pu @ 节点 {bench_bus}（文献 0.9131 @18）；前推回代差 {np.max(np.abs(vb - vb_bfs)):.1e}"},
        {"name_zh": "统一牛顿法与分解法交叉校核", "ok": bool(dmax["vm"] < 1e-7 and dmax["pg"] < 1e-5 and dmax["t"] < 1e-6 and dmax["m"] < 1e-7),
         "detail_zh": f"{ncheck} 个场景（含未见拓扑与高不确定性）：电压差 {dmax['vm']:.1e} pu，气压差 {dmax['pg']:.1e} kPa，水温差 {dmax['t']:.1e} °C，热网流量差 {dmax['m']:.1e} kg/s"},
        {"name_zh": "三网守恒闭合", "ok": bool(cl[0] < 1e-8 and cl[1] < 1e-8 and cl[2] < 1e-8),
         "detail_zh": f"电功率闭合误差 {cl[0] * 1e3:.1e} kW；气网质量闭合相对误差 {cl[1]:.1e}；热网能量（负荷＋供回水管损）闭合相对误差 {cl[2]:.1e}"},
        {"name_zh": "训练拓扑新场景精度", "ok": bool(e_seen["vm_mae"] <= 1e-3 and e_seen["mape"] <= 0.5),
         "detail_zh": f"验收：电压 MAE ≤0.001 pu 且全状态 MAPE ≤0.5%。实测电压 MAE {e_seen['vm_mae']:.5f} pu，MAPE {e_seen['mape']:.3f}%"},
        {"name_zh": "未见拓扑迁移后精度", "ok": bool(ETL["vm_mae"] <= 2e-3 and ETL["vm_p95"] <= 5e-3),
         "detail_zh": f"验收：{N_FT_MAIN} 个新样本、只重训三层全连接后电压 MAE ≤0.002 pu 且 95% 分位 ≤0.005 pu。实测 MAE {ETL['vm_mae']:.5f}，95% 分位 {ETL['vm_p95']:.5f} pu"},
        {"name_zh": "迁移优于同样本从头训练", "ok": bool(tl_better_scr >= int(np.ceil(0.8 * len(per)))),
         "detail_zh": f"电压 MAE 更低的拓扑 {tl_better_scr}/{len(per)}（验收 ≥80%）；从头训练用 {E_SCRATCH} 个 epoch"},
        {"name_zh": "迁移优于不更新的源模型", "ok": bool(tl_better_zero == len(per)),
         "detail_zh": f"电压 MAE 更低的拓扑 {tl_better_zero}/{len(per)}；不更新时 MAE {E0['vm_mae']:.5f} pu，常规全连接网络 {EF['vm_mae']:.5f} pu"},
        {"name_zh": "批量推理相对牛顿法加速 ≥10 倍", "ok": bool(speedup >= 10),
         "detail_zh": f"牛顿法（冷启动）{nr_mean * 1e3:.2f} ms/场景；代理（特征、推理、支路解码，每批 {N_NEW_TEST}）{inf_mean * 1e3:.3f} ms/场景；加速 {speedup:.0f} 倍"},
        {"name_zh": "代理解热启动减少牛顿迭代", "ok": bool(all(ws_ok) and np.mean(ws_it) < np.mean(nr_it)),
         "detail_zh": f"冷启动平均 {np.mean(nr_it):.2f} 次、热启动 {np.mean(ws_it):.2f} 次；{len(ws_it)} 个场景热启动全部收敛：{all(ws_ok)}"},
        {"name_zh": "高不确定性新能源下精度稳定", "ok": bool(e_high["mape"] <= 2 * e_seen["mape"] and e_high["vm_mae"] <= 2 * e_seen["vm_mae"]),
         "detail_zh": f"验收：误差不超过常规工况 2 倍。光伏辐照上限 0.8→1.0、站点离散 10%→30%：电压 MAE {e_high['vm_mae']:.5f} pu（常规 {e_seen['vm_mae']:.5f}），MAPE {e_high['mape']:.3f}%"},
    ]
    status = "pass" if all(c["ok"] for c in checks) else "partial"
    return locals()


# ------------------------------------------------------------------ figures and results
C_ZERO, C_FCN, C_SCR, C_TL, C_NR = "#e6e6e6", "#f3e3b5", "#f6d5b8", "#cfe0f3", "#d9ead3"


def make_figures(L):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
    (HERE / "figures").mkdir(exist_ok=True)
    per = L["per"]
    # Fig 1: unseen-topology voltage error per method + sample-efficiency curve
    fig, ax = plt.subplots(1, 2, figsize=(7.6, 3.2), gridspec_kw={"width_ratios": [1.6, 1]})
    pos = np.arange(len(per)); w = 0.2
    for j, (key, lab, c) in enumerate([("fcn", "FCN (no topology)", C_FCN), ("zero", "TGACN, no update", C_ZERO),
                                       ("scratch", f"TGACN scratch ({N_FT_MAIN} samples)", C_SCR),
                                       ("tl", f"TGACN-TL ({N_FT_MAIN} samples)", C_TL)]):
        ax[0].bar(pos + (j - 1.5) * w, [p[key]["vm_mae"] * 1e3 for p in per], w, color=c, edgecolor="k", lw=0.5, label=lab)
    ax[0].set_yscale("log"); ax[0].set_xticks(pos); ax[0].set_xticklabels([f"T{k + 1}" for k in pos])
    ax[0].set_xlabel("Unseen radial topology"); ax[0].set_ylabel("Voltage MAE (10$^{-3}$ pu)")
    ax[0].axhline(2.0, color="0.3", ls="--", lw=0.8)
    ax[0].legend(fontsize=7, frameon=True, edgecolor="black", ncol=2, loc="upper center", bbox_to_anchor=(0.5, 1.28))
    ax[0].grid(True, axis="y", lw=0.3, which="both")
    ns = list(FT_SIZES)
    m = [np.mean([e["vm_mae"] for e in L["curve"][n]]) * 1e3 for n in ns]
    lo = [np.min([e["vm_mae"] for e in L["curve"][n]]) * 1e3 for n in ns]
    hi = [np.max([e["vm_mae"] for e in L["curve"][n]]) * 1e3 for n in ns]
    ax[1].fill_between(ns, lo, hi, color=C_TL, alpha=0.7, lw=0)
    ax[1].plot(ns, m, "o-", color="k", mfc=C_TL, ms=5, lw=1, label="TGACN-TL (mean, range)")
    sn = list(SCR_SIZES)
    ax[1].plot(sn, [np.mean([e["vm_mae"] for e in L["curve_scr"][n]]) * 1e3 for n in sn], "s--", color="k", mfc=C_SCR,
               ms=6, lw=1, label="Scratch, same samples (mean)")
    ax[1].axhline(L["E0"]["vm_mae"] * 1e3, color="0.4", ls=":", lw=1, label="No update (mean)")
    ax[1].set_xscale("log"); ax[1].set_yscale("log")
    ax[1].xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax[1].yaxis.set_major_formatter(matplotlib.ticker.FormatStrFormatter("%g"))
    ax[1].yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax[1].set_ylim(top=L["E0"]["vm_mae"] * 1e3 * 1.6)
    ax[1].set_xticks(ns); ax[1].set_xticklabels([str(n) for n in ns])
    ax[1].set_xlabel("New-topology samples"); ax[1].set_ylabel("Voltage MAE (10$^{-3}$ pu)")
    ax[1].legend(fontsize=7, frameon=True, edgecolor="black"); ax[1].grid(True, lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/topology_transfer.png", dpi=160); plt.close(fig)

    # Fig 2: error by quantity on unseen topologies
    keys = [("vm_mae", "V\n(1e-3 pu)", 1e3), ("th_mae", "angle\n(1e-2 deg)", 1e2), ("bf_mae", "branch P\n(10 kW)", 0.1),
            ("pg_mae", "gas p\n(kPa)", 1.0), ("gq_mae", "gas q\n(sm3/h)", 1.0), ("t_mae", "water T\n(0.1 C)", 10.0),
            ("m_mae", "heat flow\n(0.1 kg/s)", 10.0)]
    fig, ax = plt.subplots(figsize=(7.4, 3.0))
    pos = np.arange(len(keys)); w = 0.2
    for j, (E, lab, c) in enumerate([(L["EF"], "FCN, no update", C_FCN), (L["E0"], "TGACN, no update", C_ZERO),
                                     (L["ESC"], "TGACN scratch", C_SCR), (L["ETL"], "TGACN-TL", C_TL)]):
        ax.bar(pos + (j - 1.5) * w, [E[k] * s for k, _, s in keys], w, color=c, edgecolor="k", lw=0.5, label=lab)
    ax.set_yscale("log"); ax.set_xticks(pos); ax.set_xticklabels([t for _, t, _ in keys], fontsize=8)
    ax.set_ylabel("MAE on unseen topologies (scaled units)")
    ax.legend(fontsize=7.5, frameon=True, edgecolor="black", ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.15))
    ax.grid(True, axis="y", lw=0.3, which="both")
    fig.tight_layout(); fig.savefig(HERE / "figures/error_by_quantity.png", dpi=160); plt.close(fig)

    # Fig 3: speed and warm start
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 3.0))
    lab = ["NR\ncold start", "NR warm\n(TGACN-TL)", "TGACN-TL\nbatch", "TGACN-TL\nsingle"]
    val = [L["nr_mean"] * 1e3, np.mean(L["ws_t"]) * 1e3, L["inf_mean"] * 1e3, L["inf_single"] * 1e3]
    ax[0].bar(np.arange(4), val, 0.6, color=[C_NR, C_NR, C_TL, C_TL], edgecolor="k", lw=0.6)
    for i, v in enumerate(val):
        ax[0].text(i, v * 1.15, f"{v:.3g}", ha="center", fontsize=7.5)
    ax[0].set_yscale("log"); ax[0].set_xticks(np.arange(4)); ax[0].set_xticklabels(lab, fontsize=7.5)
    ax[0].set_ylabel("Time per scenario (ms)"); ax[0].set_ylim(min(val) / 3, max(val) * 4); ax[0].grid(True, axis="y", lw=0.3)
    bins = np.arange(0, max(max(L["nr_it"]), max(L["ws_it"])) + 2) - 0.5
    ax[1].hist(L["nr_it"], bins=bins, color=C_NR, edgecolor="k", lw=0.5, label="Cold (flat) start")
    ax[1].hist(L["ws_it"], bins=bins, color=C_TL, edgecolor="k", lw=0.5, alpha=0.85, label="Warm start from TGACN-TL")
    ax[1].set_xlabel("Newton iterations to 1e-9"); ax[1].set_ylabel("Scenarios")
    ax[1].legend(fontsize=7.5, frameon=True, edgecolor="black"); ax[1].grid(True, axis="y", lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/speed_warmstart.png", dpi=160); plt.close(fig)
    return ["figures/topology_transfer.png", "figures/error_by_quantity.png", "figures/speed_warmstart.png"]


def r(v, n=4):
    return float(round(float(v), n))


def write_results(L):
    import matplotlib
    figs = make_figures(L)
    E0, EF, ETL, ESC, es, eh = L["E0"], L["EF"], L["ETL"], L["ESC"], L["e_seen"], L["e_high"]
    tm = L["timing"]
    curve = [r(np.mean([e["vm_mae"] for e in L["curve"][n]]) * 1e3, 3) for n in FT_SIZES]
    metrics = [
        {"name_zh": "系统规模（电/气/热节点）", "value": [NE, NG, NH], "unit": "节点",
         "note_zh": f"电网 37 条支路（含 5 个联络开关），气网 {NGP} 根管道（1 个环），热网 {NHP} 根管道（辐射状）"},
        {"name_zh": "源域拓扑 / 未见拓扑数", "value": [len(L["src"]), len(L["new"])], "unit": "个",
         "note_zh": "均为辐射状、额定负荷下最低电压 ≥0.90 pu 的随机开关组合；未见拓扑不参与源域训练"},
        {"name_zh": "牛顿法标签样本数", "value": int(L["n_labels"]), "unit": "个",
         "note_zh": f"源域训练 {len(L['Dsrc'].S)}、源域测试 {len(L['Dtest'].S)}、高不确定性 {len(L['Dhigh'].S)}、未见拓扑 {len(L['new'])}×{N_FT_POOL + N_NEW_TEST}"},
        {"name_zh": "IEEE 33 基准网损 / 最低电压", "value": [r(L["bench_loss"], 2), r(L["bench_vmin"], 4)], "unit": "kW, pu",
         "note_zh": "Baran–Wu 原始算例，文献值 202.68 kW、0.9131 pu"},
        {"name_zh": "统一牛顿法与分解法最大偏差（电压/气压/水温）",
         "value": [float(f"{L['dmax']['vm']:.2e}"), float(f"{L['dmax']['pg']:.2e}"), float(f"{L['dmax']['t']:.2e}")],
         "unit": "pu, kPa, °C", "note_zh": "分解法：热网顺序迭代＋气网 Hardy-Cross 环流法＋配电网前推回代，代码独立"},
        {"name_zh": "训练拓扑新场景：电压 MAE / 全状态 MAPE", "value": [r(es["vm_mae"], 5), r(es["mape"], 3)], "unit": "pu, %",
         "note_zh": f"支路有功 MAE {es['bf_mae']:.1f} kW；水温 MAE {es['t_mae']:.3f} °C；气压 MAE {es['pg_mae']:.2f} kPa"},
        {"name_zh": "未见拓扑：不更新的 TGACN 电压 MAE", "value": r(E0["vm_mae"], 5), "unit": "pu",
         "note_zh": f"支路有功 MAE {E0['bf_mae']:.0f} kW，95% 分位 {E0['bf_p95']:.0f} kW：拓扑变化后直接使用误差明显增大"},
        {"name_zh": "未见拓扑：常规全连接网络（无拓扑输入）电压 MAE", "value": r(EF["vm_mae"], 5), "unit": "pu",
         "note_zh": f"源域训练拓扑上 {L['e_seen_fcn']['vm_mae']:.5f} pu：不含拓扑信息，换拓扑后无法区分"},
        {"name_zh": f"未见拓扑：TGACN-TL（{N_FT_MAIN} 样本）电压 MAE / 95% 分位", "value": [r(ETL["vm_mae"], 5), r(ETL["vm_p95"], 5)],
         "unit": "pu", "note_zh": f"支路有功 MAE {ETL['bf_mae']:.0f} kW；全状态 MAPE {ETL['mape']:.2f}%；只重训三层全连接"},
        {"name_zh": f"未见拓扑：同 {N_FT_MAIN} 样本从头训练电压 MAE", "value": r(ESC["vm_mae"], 5), "unit": "pu",
         "note_zh": f"支路有功 MAE {ESC['bf_mae']:.0f} kW；全状态 MAPE {ESC['mape']:.2f}%；{E_SCRATCH} 个 epoch"},
        {"name_zh": "迁移样本数 25/50/100/200 时电压 MAE", "value": curve, "unit": "1e-3 pu",
         "note_zh": "8 个未见拓扑平均；样本越多误差越低"},
        {"name_zh": "25 个新样本：迁移 / 从头训练电压 MAE", "value": [r(np.mean([e["vm_mae"] for e in L["curve"][25]]), 5),
                                                         r(np.mean([e["vm_mae"] for e in L["curve_scr"][25]]), 5)],
         "unit": "pu", "note_zh": f"迁移更优的拓扑 {sum(a['vm_mae'] < b['vm_mae'] for a, b in zip(L['curve'][25], L['curve_scr'][25]))}/{len(L['per'])}"},
        {"name_zh": "迁移重训参数占比", "value": r(100 * L["n_fc"] / L["n_par"], 1), "unit": "%",
         "note_zh": f"三层全连接 {L['n_fc']} / 全部 {L['n_par']} 个参数（另有线性旁路按岭回归重拟合）：展平后的首层占大头，“只重训上部三层”并不等于只更新少量参数"},
        {"name_zh": "单拓扑迁移耗时 / 从头训练耗时", "value": [r(np.mean(L["t_head"]), 2), r(np.mean(L["t_scr"]), 2)], "unit": "s",
         "note_zh": f"CPU（4 线程）；迁移 {E_HEAD} 步、冻结层嵌入只算一次；源域训练 {tm['train_src']:.1f} s，标签生成 {tm['labels']:.1f} s"},
        {"name_zh": "单场景耗时：牛顿法冷启动 / 代理批量 / 代理单样本",
         "value": [r(L["nr_mean"] * 1e3, 3), r(L["inf_mean"] * 1e3, 4), r(L["inf_single"] * 1e3, 3)], "unit": "ms",
         "note_zh": f"批量加速 {L['speedup']:.0f} 倍；本牛顿法为 Python 稠密差分雅可比实现，绝对时间不代表现场程序"},
        {"name_zh": "牛顿迭代次数：冷启动 / 代理热启动", "value": [r(np.mean(L["nr_it"]), 2), r(np.mean(L["ws_it"]), 2)],
         "unit": "次", "note_zh": f"{len(L['ws_it'])} 个未见拓扑场景；热启动耗时 {np.mean(L['ws_t']) * 1e3:.2f} ms/场景"},
        {"name_zh": "代理解直接代入的最大有功失配（平均/最大）", "value": [r(np.mean(L["res_p"]), 1), r(np.max(L["res_p"]), 1)],
         "unit": "kW", "note_zh": "代理输出不满足潮流方程到牛顿容差，需联合残差门控或热启动修正后才能作为严格解"},
        {"name_zh": "高不确定性：电压 MAE / MAPE", "value": [r(eh["vm_mae"], 5), r(eh["mape"], 3)], "unit": "pu, %",
         "note_zh": "光伏辐照上限 0.8→1.0、站点离散 10%→30%，部分工况超出训练范围"},
        {"name_zh": "论文自报（未复现，不同算例）", "value": [0.00103, 0.3467], "unit": "MAE, MAPE%",
         "note_zh": "Wu 与 Xu 2024 表 2，33/20/17 节点；与本验证数值不可直接比较"},
    ]
    n25_tl = np.mean([e["vm_mae"] for e in L["curve"][25]]); n25_sc = np.mean([e["vm_mae"] for e in L["curve_scr"][25]])
    conc = (f"统一牛顿法通过 IEEE 33 公开基准（网损 {L['bench_loss']:.2f} kW、最低电压 {L['bench_vmin']:.4f} pu），与独立分解法一致（电压差 {L['dmax']['vm']:.0e} pu）且三网守恒闭合，可作为真值。"
            f"开关重构后，不更新的 TGACN 电压 MAE {E0['vm_mae']:.4f} pu、无拓扑输入的常规全连接网络 {EF['vm_mae']:.4f} pu，支路有功误差数百 kW，证实旧代理模型失效；"
            f"按 TGACN-TL 冻结图卷积与注意力层、只用 {N_FT_MAIN} 个新拓扑样本重训全连接头后，电压 MAE 降到 {ETL['vm_mae']:.5f} pu、支路有功 MAE {ETL['bf_mae']:.0f} kW，单拓扑约 {np.mean(L['t_head']):.1f} s。"
            f"但在本系统上迁移并不比同样本从头训练更准：{N_FT_MAIN} 个样本时从头训练 {ESC['vm_mae']:.5f} pu（迁移更优 {L['tl_better_scr']}/{len(L['per'])}），25 个样本时迁移 {n25_tl:.5f}、从头训练 {n25_sc:.5f} pu。"
            f"推测原因是单一拓扑下多能流对注入近似线性，少量样本即可拟合（线性旁路承担了大部分映射）；迁移的实际收益是耗时约为从头训练的 {np.mean(L['t_head']) / np.mean(L['t_scr']) * 100:.0f}%（冻结层嵌入只算一次），而不是精度。"
            f"全连接头占全部参数的 {100 * L['n_fc'] / L['n_par']:.0f}%，“只更新部分参数”在参数量上节省有限。"
            f"批量推理比本实现的牛顿法快约 {L['speedup']:.0f} 倍，但代理解直接代入的有功失配平均 {np.mean(L['res_p']):.0f} kW，不能当作严格潮流解；作为牛顿法初值时迭代由 {np.mean(L['nr_it']):.1f} 次降到 {np.mean(L['ws_it']):.2f} 次。"
            f"新能源高不确定性下误差增大约 {eh['vm_mae'] / es['vm_mae']:.1f} 倍，仍在验收范围内。"
            f"迁移优于从头训练这一项未通过，故记为部分验证；与论文自报指标的差异来自算例与网络规模不同，平台未复现原文。")
    res = {"case": "case_mef_gnn_transfer_kimi", "status": L["status"],
           "title_zh": "配电网开关重构下电–气–热多能流的图神经网络迁移代理仿真验证",
           "system_zh": (f"自建园区综合能源系统：IEEE 33 节点配电网（12.66 kV，Baran–Wu 参数，5 个联络开关，5 处光伏共 1.55 MW）、"
                         f"20 节点中压燃气管网（门站 300 kPa 绝压、1 个环）、30 节点辐射状热网（供水 80 °C、20 个热用户约 2.5 MW）；"
                         f"耦合设备：节点 25 以热定电燃气轮机 CHP（热网平衡源，耗气接气网节点 12）、节点 28 热力站电锅炉与热泵。"
                         f"{len(L['src'])} 个源域拓扑训练，{len(L['new'])} 个未见拓扑测试。"),
           "method_zh": ("TGACN-TL（Wu 与 Xu 2024）：以随开关状态变化的图移位算子 A 承载电–气–热耦合拓扑（电网节点另附至变电站的路径电阻、电抗），4 层图卷积＋双头注意力＋逐位置前馈，"
                         "展平后接三层全连接（并联由注入量到输出的岭回归线性旁路）输出各网节点电压、相角、气压、气网与热网管道流量、供回水温度；电网支路潮流由预测电压按线路模型解码。"
                         "拓扑变化后冻结图卷积与注意力层，只用少量新拓扑样本重训全连接头。真值为电–气–热统一牛顿法（172 维），"
                         "并以热网顺序迭代＋气网 Hardy-Cross 环流法＋配电网前推回代的分解法交叉校核。"),
           "baseline_zh": ("现行做法：统一牛顿法逐场景计算（速度基准）；离线训练、拓扑变化后不更新的代理模型（同一 TGACN 不迁移、"
                           "无拓扑输入的常规全连接网络）；同样本量从头训练。"),
           "assumptions_zh": [
               "题目未给网络参数：电网用 IEEE 33 节点标准参数，联络线阻抗 2+j2 Ω；气网、热网拓扑、管长、管径与负荷均为自设值",
               "光伏 5 处（节点 14/18/22/31/33，共 1.55 MW），无功为零；负荷整体系数 0.6–1.1、各节点 ±10% 随机波动",
               "气网 Weymouth 方程（效率 0.92、相对密度 0.6、15 °C、Z=0.95），管段方程 π₁−π₂=q·√(q²+δ²)/C²（δ=0.1 m³/h，仅在零流量附近平滑 q|q|）；高位热值 39 MJ/m³",
               "燃气轮机 CHP 电效率 0.30、热电比 1.5，以热定电并作热网平衡源；电锅炉效率 0.98；热泵 COP=2.8+0.06·气温（−10～10 °C）",
               "热网稳态 Liu 模型：供水 80 °C、用户出水 40 °C，管道散热系数 0.20+0.001·管径(mm) W/(m·K)，环境温度取气温；热网与气网拓扑不随配电网重构变化",
               "电锅炉出力 0–0.4 MW、热泵出力 0.2–0.6 MW、热负荷系数 0.5–1.1、气负荷系数 0.6–1.2，均匀随机",
               f"拓扑：随机选 5 条断开支路、要求辐射状且额定负荷最低电压 ≥0.90 pu；源域 {len(L['src'])} 个（含基本拓扑）× {N_SRC_PER} 样本",
               f"网络规模按 3 分钟运行限制缩小：隐层 32、全连接 256/256（论文 1000/2000/1000）、源域 {E_SRC} 个 epoch（论文 20000）；为在少量 epoch 内收敛，全连接头并联岭回归线性旁路（按留出集逐输出选正则系数），电网节点输入增加路径 R/X 两个拓扑特征，均为对原文的工程改动",
               "验收阈值为假设：训练拓扑电压 MAE ≤0.001 pu 且 MAPE ≤0.5%；迁移后电压 MAE ≤0.002 pu、95% 分位 ≤0.005 pu；加速 ≥10 倍；高不确定性误差 ≤2 倍",
               "MAPE 统计电压、气压（绝压）、供回水温度（°C）、热网流量及大于 5 m³/h 的气网流量，不含相角",
               "计时在 Apple M2 CPU（PyTorch 4 线程）上进行，牛顿法为 Python 稠密差分雅可比实现，绝对时间仅供相对比较",
           ],
           "metrics": metrics, "checks": L["checks"], "conclusion_zh": conc, "figures": figs,
           "runtime_s": None, "python": platform.python_version(),
           "packages": {"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__,
                        "torch": torch.__version__.split("+")[0]},
           "details": {"source_topologies_open": [[b + 1 for b in t] for t in L["src"]],
                       "per_topology": [{"open_branches": p["topo"],
                                         **{k: {m: r(v, 6) for m, v in p[k].items()} for k in ("zero", "fcn", "scratch", "tl")}}
                                        for p in L["per"]],
                       "pooled_unseen": {k: {m: r(v, 6) for m, v in L[n].items()}
                                         for k, n in (("zero", "E0"), ("fcn", "EF"), ("tl", "ETL"), ("scratch", "ESC"))},
                       "seen": {m: r(v, 6) for m, v in es.items()}, "high_uncertainty": {m: r(v, 6) for m, v in eh.items()},
                       "timing_s": {k: r(v, 2) for k, v in tm.items()}}}
    res["runtime_s"] = round(time.perf_counter() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"status={res['status']} runtime={res['runtime_s']}s")
    for c in L["checks"]:
        print(("OK  " if c["ok"] else "FAIL"), c["name_zh"], "|", c["detail_zh"])


if __name__ == "__main__":
    write_results(main())
