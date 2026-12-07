"""Medium-pressure gas network dynamics during a gas-turbine ramp.
Second-order two-port transfer-function pipe model assembled with inlet/outlet incidence (Yu et al. 2020)
vs a nonlinear implicit finite-difference reference (Kiuchi-type), on a synthetic 15-pipe park network."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
import scipy.linalg as sla
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import scipy.signal as ssig
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
T0 = time.time()

# ---- gas and network data (assumed) ----
R_GAS = 8.314462 / 0.0174   # J/(kg K), natural gas M = 17.4 g/mol
T_GAS = 288.15
Z_GAS = 0.99
C2 = Z_GAS * R_GAS * T_GAS
C = np.sqrt(C2)
MU = 1.1e-5
ROUGH = 0.05e-3
P_ATM = 101325.0
P_GATE = 0.30e6 + P_ATM      # regulator outlet, absolute
NODES = ["Gate", "N2", "N3", "N4", "N5", "N6", "N7", "GT1", "GT2", "B1", "N11", "B2", "B3", "U14", "U15"]
PIPES = [  # from, to, length m, inner diameter m
    (0, 1, 1000, 0.30), (1, 2, 600, 0.25), (2, 3, 500, 0.25), (3, 4, 600, 0.25), (4, 5, 500, 0.25),
    (5, 6, 600, 0.25), (6, 1, 500, 0.25), (2, 7, 400, 0.20), (4, 8, 500, 0.20), (3, 9, 300, 0.10),
    (5, 10, 400, 0.15), (10, 11, 300, 0.10), (6, 12, 400, 0.10), (10, 13, 500, 0.10), (1, 14, 600, 0.10)]
NN, NB = len(NODES), len(PIPES)
FR = np.array([p[0] for p in PIPES]); TO = np.array([p[1] for p in PIPES])
LEN = np.array([p[2] for p in PIPES], float); DIA = np.array([p[3] for p in PIPES])
AREA = np.pi * DIA ** 2 / 4
GT_FULL = 0.39   # kg/s fuel per 5 MW-class gas turbine at full load (LHV 48 MJ/kg, efficiency 31 %)
GT_INIT = 0.21   # kg/s at 40 % load
D_BASE = np.zeros(NN)
D_BASE[[7, 8]] = GT_INIT
D_BASE[[9, 11, 12]] = 0.09   # gas boilers, 4 MW each
D_BASE[13], D_BASE[14] = 0.03, 0.04
P_MIN_GT = 0.25e6 + P_ATM    # assumed minimum inlet pressure of the GT fuel skid
T_RAMP0, T_RAMP = 10.0, 30.0
T_END = 600.0
T_WAVE = 20.0    # window after an ideal step dominated by acoustic reflections


def lam_swamee(m, d, a):
    re = np.maximum(np.abs(m) * d / (a * MU), 4000.0)
    return 0.25 / np.log10(ROUGH / (3.7 * d) + 5.74 / re ** 0.9) ** 2


# ---- nonlinear implicit finite-difference model ----
class FDNet:
    def __init__(self, dx, lam):
        self.ns = np.maximum(1, np.round(LEN / dx).astype(int))
        self.dxp = LEN / self.ns
        self.lam = lam
        # unknown layout: node pressures (non-source), then per pipe interior pressures and point flows
        self.nidx = -np.ones(NN, int); self.nidx[1:] = np.arange(NN - 1)
        k = NN - 1
        self.pint, self.mpt = [], []
        for j in range(NB):
            self.pint.append(np.arange(k, k + self.ns[j] - 1)); k += self.ns[j] - 1
        for j in range(NB):
            self.mpt.append(np.arange(k, k + self.ns[j] + 1)); k += self.ns[j] + 1
        self.nx = k
        # cell arrays
        cp0, cp1, cm0, cm1, cj = [], [], [], [], []
        for j in range(NB):
            pidx = np.concatenate([[-1 - FR[j]], self.pint[j], [-1 - TO[j]]])  # negative = node pressure
            cp0.append(pidx[:-1]); cp1.append(pidx[1:])
            cm0.append(self.mpt[j][:-1]); cm1.append(self.mpt[j][1:]); cj.append(np.full(self.ns[j], j))
        self.cp0, self.cp1 = np.concatenate(cp0), np.concatenate(cp1)
        self.cm0, self.cm1, self.cj = np.concatenate(cm0), np.concatenate(cm1), np.concatenate(cj)
        self.nc = len(self.cj)

    def pvec(self, x, idx):
        out = np.empty(len(idx))
        node = idx < 0
        nid = -1 - idx[node]
        pn = np.where(nid == 0, P_GATE, x[self.nidx[np.maximum(nid, 0)]])
        out[node] = pn
        out[~node] = x[idx[~node]]
        return out

    def pcol(self, idx):
        col = idx.copy()
        node = idx < 0
        nid = -1 - idx[node]
        col[node] = np.where(nid == 0, -1, self.nidx[np.maximum(nid, 0)])
        return col

    def residual_jac(self, x, xold, dt, demand):
        j = self.cj
        S, D, dx, lam = AREA[j], DIA[j], self.dxp[j], self.lam[j]
        p0, p1 = self.pvec(x, self.cp0), self.pvec(x, self.cp1)
        m0, m1 = x[self.cm0], x[self.cm1]
        pb, mb = 0.5 * (p0 + p1), 0.5 * (m0 + m1)
        inv_dt = 0.0 if dt is None else 1.0 / dt
        if dt is not None:
            pbo = 0.5 * (self.pvec(xold, self.cp0) + self.pvec(xold, self.cp1))
            mbo = 0.5 * (xold[self.cm0] + xold[self.cm1])
        else:
            pbo, mbo = pb, mb
        kf = lam * C2 / (2 * D * S ** 2)
        r1 = (S / C2) * (pb - pbo) * inv_dt + (m1 - m0) / dx
        r2 = (mb - mbo) * inv_dt / S + (p1 - p0) / dx + kf * mb * np.abs(mb) / pb
        # node balances
        rn = np.zeros(NN)
        for jj in range(NB):
            rn[FR[jj]] -= x[self.mpt[jj][0]]
            rn[TO[jj]] += x[self.mpt[jj][-1]]
        rn -= demand
        r = np.concatenate([rn[1:], r1, r2])
        # Jacobian
        rows, cols, vals = [], [], []
        c0, c1 = self.pcol(self.cp0), self.pcol(self.cp1)
        e1 = NN - 1 + np.arange(self.nc)
        e2 = e1 + self.nc
        dr1_dp = 0.5 * (S / C2) * inv_dt
        dr2_dmb = inv_dt / S + kf * 2 * np.abs(mb) / pb
        dr2_dpb = -kf * mb * np.abs(mb) / pb ** 2
        for (rr, cc, vv) in ((e1, c0, np.broadcast_to(dr1_dp, e1.shape)), (e1, c1, np.broadcast_to(dr1_dp, e1.shape)),
                             (e1, self.cm0, -1 / dx), (e1, self.cm1, 1 / dx),
                             (e2, c0, -1 / dx + 0.5 * dr2_dpb), (e2, c1, 1 / dx + 0.5 * dr2_dpb),
                             (e2, self.cm0, 0.5 * dr2_dmb), (e2, self.cm1, 0.5 * dr2_dmb)):
            ok = cc >= 0
            rows.append(rr[ok]); cols.append(cc[ok]); vals.append(np.asarray(vv)[ok])
        for jj in range(NB):
            if FR[jj] > 0:
                rows.append([FR[jj] - 1]); cols.append([self.mpt[jj][0]]); vals.append([-1.0])
            if TO[jj] > 0:
                rows.append([TO[jj] - 1]); cols.append([self.mpt[jj][-1]]); vals.append([1.0])
        J = sp.csc_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(self.nx, self.nx))
        return r, J

    def newton(self, x, xold, dt, demand, tol=1e-9, itmax=30):
        for it in range(itmax):
            r, J = self.residual_jac(x, xold, dt, demand)
            sc = np.concatenate([np.ones(NN - 1), np.full(self.nc, 1.0), np.full(self.nc, 1e-3)])
            if np.max(np.abs(r) * sc) < tol:
                return x, it
            x = x - spla.spsolve(J, r)
        raise RuntimeError("FD Newton did not converge")

    def steady(self, demand, m_guess):
        x = np.zeros(self.nx)
        x[:NN - 1] = P_GATE - 5e3
        for j in range(NB):
            x[self.pint[j]] = P_GATE - 5e3
            x[self.mpt[j]] = m_guess[j]
        return self.newton(x, None, None, demand)[0]

    def node_p(self, x):
        return np.concatenate([[P_GATE], x[:NN - 1]])

    def pipe_flow(self, x):
        return np.array([0.5 * (x[self.mpt[j][0]] + x[self.mpt[j][-1]]) for j in range(NB)])

    def simulate(self, x0, dt, demand_fn, t_end):
        nt = int(round(t_end / dt))
        P = np.empty((nt + 1, NN)); P[0] = self.node_p(x0)
        x = x0.copy(); nit = 0
        for k in range(1, nt + 1):
            x, it = self.newton(x.copy(), x, dt, demand_fn(k * dt))
            nit += it
            P[k] = self.node_p(x)
        return np.arange(nt + 1) * dt, P, nit


# ---- second-order two-port transfer functions (Yu et al. 2020, Eq. 8) ----
def pipe_params(m0, pbar, lam, length, dia):
    rho = pbar / C2
    v0 = m0 / (rho * np.pi * dia ** 2 / 4)
    a1 = lam * length * np.abs(v0) / (C * dia)
    a2 = length / C
    b1 = length / C
    g1 = lam * length * v0 * np.abs(v0) / (2 * C2 * dia)
    return a1, a2, b1, g1, v0


def make_net(fd, x0, lam, seg_len=None):
    """TF network description; with seg_len each pipe is split into equal sections no longer than seg_len."""
    fr, to, ln, dia, m, pb, lm = [], [], [], [], [], [], []
    nn = NN
    m0 = fd.pipe_flow(x0)
    pn = fd.node_p(x0)
    for j in range(NB):
        nseg = 1 if seg_len is None else int(np.ceil(LEN[j] / seg_len - 1e-9))
        grid_p = np.concatenate([[pn[FR[j]]], x0[fd.pint[j]], [pn[TO[j]]]])
        grid_x = np.linspace(0, LEN[j], len(grid_p))
        cuts = np.linspace(0, LEN[j], nseg + 1)
        pc = np.interp(cuts, grid_x, grid_p)
        ids = [FR[j]] + list(range(nn, nn + nseg - 1)) + [TO[j]]
        nn += nseg - 1
        for q in range(nseg):
            fr.append(ids[q]); to.append(ids[q + 1]); ln.append(LEN[j] / nseg); dia.append(DIA[j])
            m.append(m0[j]); pb.append(0.5 * (pc[q] + pc[q + 1])); lm.append(lam[j])
    net = dict(nn=nn, fr=np.array(fr), to=np.array(to), length=np.array(ln), dia=np.array(dia))
    net["area"] = np.pi * net["dia"] ** 2 / 4
    net["nb"] = len(fr)
    a1, a2, b1, g1, v0 = pipe_params(np.array(m), np.array(pb), np.array(lm), net["length"], net["dia"])
    net.update(a1=a1, a2=a2, b1=b1, g1=g1, v0=v0)
    net["coeffs"] = [tf2_coeffs(a1[j], a2[j], b1[j], g1[j]) for j in range(net["nb"])]
    return net


def tf2_coeffs(a1, a2, b1, g1):
    """Hybrid 2x2 TF [dPout; dMin] = F [dPin; dMout] (normalized), common denominator 1 + d1 s + d2 s^2."""
    order = 2
    ch = np.zeros(order + 1); shc = np.zeros(order + 1)
    b2 = np.array([g1 ** 2 / 4, a1 * b1, a2 * b1])
    pw = np.array([1.0, 0, 0])
    for k in range(10):
        ch += pw / float(np.prod(np.arange(1, 2 * k + 1)))
        shc += pw / float(np.prod(np.arange(1, 2 * k + 2)))
        pw = np.convolve(pw, b2)[:order + 1]
    den = ch - g1 / 2 * shc
    d0 = den[0]
    den = den / d0
    alpha = np.array([a1, a2, 0.0])
    n12 = -np.convolve(alpha, shc)[:order + 1] / d0
    n21 = np.convolve(np.array([0, b1, 0.0]), shc)[:order + 1] / d0
    n11 = np.array([np.exp(g1 / 2) / d0, 0, 0])
    n22 = np.array([np.exp(-g1 / 2) / d0, 0, 0])
    return den, n11, n12, n21, n22


def exact_hybrid(s, a1, a2, b1, g1):
    alpha = a1 + a2 * s
    beta = b1 * s
    b = np.sqrt(g1 ** 2 / 4 + alpha * beta + 0j)
    shc = np.where(np.abs(b) < 1e-12, 1.0, np.sinh(b) / np.where(np.abs(b) < 1e-12, 1, b))
    den = np.cosh(b) - g1 / 2 * shc
    return np.exp(g1 / 2) / den, -alpha * shc / den, beta * shc / den, np.exp(-g1 / 2) / den


def rational_hybrid(s, coeffs):
    den, n11, n12, n21, n22 = coeffs
    dv = np.polyval(den[::-1], s)
    return tuple(np.polyval(n[::-1], s) / dv for n in (n11, n12, n21, n22))


def network_freq(net, Hs, node_out, node_in):
    """Assemble pipe hybrid two-ports (physical units) at one frequency; return dP[node_out]/dDemand[node_in]."""
    NN, NB, FR, TO, AREA = net["nn"], net["nb"], net["fr"], net["to"], net["area"]
    nu = (NN - 1) + 2 * NB
    A = np.zeros((nu, nu), complex); rhs = np.zeros(nu, complex)
    ip = lambda i: None if i == 0 else i - 1
    im_out = lambda j: NN - 1 + j
    im_in = lambda j: NN - 1 + NB + j
    row = 0
    for j in range(NB):
        h11, h12, h21, h22 = Hs[j]
        kz = C / AREA[j]
        # dPout - h11 dPin - h12 kz dMout = 0
        if ip(TO[j]) is not None: A[row, ip(TO[j])] += 1
        if ip(FR[j]) is not None: A[row, ip(FR[j])] -= h11
        A[row, im_out(j)] -= h12 * kz
        row += 1
        # dMin - h21/kz dPin - h22 dMout = 0
        A[row, im_in(j)] += 1
        if ip(FR[j]) is not None: A[row, ip(FR[j])] -= h21 / kz
        A[row, im_out(j)] -= h22
        row += 1
    for i in range(1, NN):
        for j in range(NB):
            if FR[j] == i: A[row, im_in(j)] -= 1
            if TO[j] == i: A[row, im_out(j)] += 1
        rhs[row] = 1.0 if i == node_in else 0.0
        row += 1
    z = np.linalg.solve(A, rhs)
    return z[node_out - 1]


def build_state_space(net):
    """Pipe TFs as state space (4 states per pipe) + algebraic network constraints -> x' = A x + B dd, dp = Cx + D dd."""
    NN, NB, FR, TO, AREA = net["nn"], net["nb"], net["fr"], net["to"], net["area"]
    coeffs_all = net["coeffs"]
    nx = 4 * NB
    Ap = np.zeros((nx, nx)); Bp = np.zeros((nx, 2 * NB))
    Cy = np.zeros((2 * NB, nx)); Dy = np.zeros((2 * NB, 2 * NB))
    for j, (den, n11, n12, n21, n22) in enumerate(coeffs_all):
        kz = C / AREA[j]
        d1, d2 = den[1], den[2]
        Ac = np.array([[0, 1], [-1 / d2, -d1 / d2]])
        for q in range(2):  # input q: 0 = dPin, 1 = dMout
            sl = slice(4 * j + 2 * q, 4 * j + 2 * q + 2)
            Ap[sl, sl] = Ac
            Bp[4 * j + 2 * q + 1, 2 * j + q] = 1.0
        # outputs: 0 = dPout, 1 = dMin  (physical units)
        for o, (na, nb_, sa, sb) in enumerate(((n11, n12, 1.0, kz), (n21, n22, 1 / kz, 1.0))):
            for q, (n, sc) in enumerate(((na, sa), (nb_, sb))):
                Dq = n[2] / d2
                cvec = np.array([(n[0] - Dq) / d2, (n[1] - Dq * d1) / d2]) * sc
                Cy[2 * j + o, 4 * j + 2 * q: 4 * j + 2 * q + 2] = cvec
                Dy[2 * j + o, 2 * j + q] = Dq * sc
    # algebraic unknowns z = [dP (non-source nodes), dMout (NB), dMin (NB)]; u_j = [dP_from, dMout_j] = Sel z
    nz = NN - 1 + 2 * NB
    Sel = np.zeros((2 * NB, nz))
    for j in range(NB):
        if FR[j] > 0: Sel[2 * j, FR[j] - 1] = 1
        Sel[2 * j + 1, NN - 1 + j] = 1
    Yo = np.zeros((2 * NB, nz))  # outputs expressed in z
    for j in range(NB):
        if TO[j] > 0: Yo[2 * j, TO[j] - 1] = 1
        Yo[2 * j + 1, NN - 1 + NB + j] = 1
    Bal = np.zeros((NN - 1, nz))
    for j in range(NB):
        if FR[j] > 0: Bal[FR[j] - 1, NN - 1 + NB + j] -= 1
        if TO[j] > 0: Bal[TO[j] - 1, NN - 1 + j] += 1
    # (Yo - Dy Sel) z = Cy x ;  Bal z = dd
    L = np.vstack([Yo - Dy @ Sel, Bal])
    Linv = np.linalg.inv(L)
    Zx = Linv @ np.vstack([Cy, np.zeros((NN - 1, nx))])
    Zd = Linv @ np.vstack([np.zeros((2 * NB, NN - 1)), np.eye(NN - 1)])
    A = Ap + Bp @ Sel @ Zx
    B = Bp @ Sel @ Zd
    return A, B, Zx[:NN - 1], Zd[:NN - 1]  # rows: node pressures 1..NN-1 of this net


def simulate_ss(A, B, Cp, Dp, dd_fn, dt, t_end):
    """Exact ZOH discretization; starts from the model's own steady state for dd_fn(0)."""
    n = A.shape[0]; m = B.shape[1]
    M = np.zeros((n + m, n + m)); M[:n, :n] = A * dt; M[:n, n:] = B * dt
    E = sla.expm(M)
    Ad, Bd = E[:n, :n], E[:n, n:]
    nt = int(round(t_end / dt))
    x = -np.linalg.solve(A, B @ dd_fn(0.0))
    out = np.empty((nt + 1, Cp.shape[0]))
    out[0] = Cp @ x + Dp @ dd_fn(0.0)
    for k in range(1, nt + 1):
        x = Ad @ x + Bd @ dd_fn((k - 0.5) * dt)
        out[k] = Cp @ x + Dp @ dd_fn(k * dt)
    return np.arange(nt + 1) * dt, out


def recovery_time(t, p, t0, band_frac=0.05):
    pf = p[-1]
    p0 = p[0]
    band = band_frac * abs(p0 - pf) if abs(p0 - pf) > 1 else 50.0
    outside = np.where(np.abs(p - pf) > band)[0]
    return float(t[outside[-1] + 1] - t0) if len(outside) else 0.0


def main():
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    # steady state with Swamee-Jain friction, then freeze lambda for both models
    m0 = np.full(NB, 0.1)
    lam = lam_swamee(np.full(NB, 0.3), DIA, AREA)
    for _ in range(4):
        fd = FDNet(50.0, lam)
        x0 = fd.steady(D_BASE, m0)
        m0 = fd.pipe_flow(x0)
        lam = lam_swamee(m0, DIA, AREA)
    fd = FDNet(50.0, lam)
    x0 = fd.steady(D_BASE, m0)
    p_node0 = fd.node_p(x0)

    def ramp(t):
        return 0.0 if t <= T_RAMP0 else min(1.0, (t - T_RAMP0) / T_RAMP)

    def dem_ramp(t):
        d = D_BASE.copy(); d[[7, 8]] += (GT_FULL - GT_INIT) * ramp(t); return d

    def dem_step(t):
        d = D_BASE.copy()
        if t > T_RAMP0: d[7] += 0.1 * GT_INIT
        return d

    F_SINE = 0.02

    def dem_sine(t):
        d = D_BASE.copy(); d[7] += 0.05 * GT_INIT * np.sin(2 * np.pi * F_SINE * t); return d

    D_MID = D_BASE.copy(); D_MID[[7, 8]] = 0.5 * (GT_INIT + GT_FULL)
    x_mid = fd.steady(D_MID, m0)
    models = {
        "pipe": dict(net=make_net(fd, x0, lam, None), d_lin=D_BASE, p_lin=p_node0),
        "seg": dict(net=make_net(fd, x0, lam, 250.0), d_lin=D_BASE, p_lin=p_node0),
        "seg_mid": dict(net=make_net(fd, x_mid, lam, 250.0), d_lin=D_MID, p_lin=fd.node_p(x_mid)),
    }
    for mdl in models.values():
        A, B, Cp, Dp = build_state_space(mdl["net"])
        mdl.update(A=A, B=B, Cp=Cp[:NN - 1], Dp=Dp[:NN - 1], eig=float(np.max(np.linalg.eigvals(A).real)))

    def run_tf(mdl, dem_fn, t_end, dt=0.5):
        nn = mdl["net"]["nn"]
        dd = lambda t: np.concatenate([(dem_fn(t) - mdl["d_lin"])[1:], np.zeros(nn - NN)])
        t0w = time.perf_counter()
        t, dp = simulate_ss(mdl["A"], mdl["B"], mdl["Cp"], mdl["Dp"], dd, dt, t_end)
        return t, mdl["p_lin"][1:] + dp, time.perf_counter() - t0w

    # nonlinear reference
    t_fd, P_fd, nit_fd = fd.simulate(x0, 0.5, dem_ramp, T_END)
    fd_fine = FDNet(25.0, lam)
    x0f = fd_fine.steady(D_BASE, m0)
    _, P_ff, _ = fd_fine.simulate(x0f, 0.25, dem_ramp, T_END)
    mesh_diff = float(np.max(np.abs(P_ff[::2] - P_fd)))
    # ideal step excites acoustic waves: fine reference grid (5 m / 0.01 s, CFL ~0.7), sampled every 0.05 s;
    # the coarser 10 m / 0.05 s grid is kept only as a convergence check of the reference itself
    fd_step = FDNet(5.0, lam)
    t_s, P_fs, _ = fd_step.simulate(fd_step.steady(D_BASE, m0), 0.01, dem_step, 120.0)
    t_s, P_fs = t_s[::5], P_fs[::5]
    fd_step_c = FDNet(10.0, lam)
    _, P_fsc, _ = fd_step_c.simulate(fd_step_c.steady(D_BASE, m0), 0.05, dem_step, 120.0)
    step_dev = float(np.max(np.abs(P_fs[:, 1:] - P_fs[0, 1:])))
    step_ref_conv = float(np.max(np.abs(P_fsc - P_fs)) / step_dev * 100)
    # independent physics check of the reference: instantaneous water-hammer jump at GT1 (single DN200 lateral)
    j_gt1 = int(np.where(TO == 7)[0][0])
    k_step = int(np.argmax(t_s > T_RAMP0))
    jump_theory = C / AREA[j_gt1] * 0.1 * GT_INIT
    jump_fd = float(P_fs[k_step - 1, 7] - P_fs[k_step, 7])
    t_sn, P_fsn, _ = fd.simulate(x0, 0.5, dem_sine, 300.0)

    def err_stats(Pref, Ptf, sel=slice(None)):
        dev = Pref[:, 1:] - Pref[0, 1:]
        e = (Ptf - Pref[:, 1:])[sel]
        return dict(max=float(np.max(np.abs(e))), rel=float(np.max(np.abs(e)) / np.max(np.abs(dev)) * 100),
                    rms=float(np.sqrt(np.mean(e ** 2))))

    def lp_err(Pref, Ptf, fc=0.1, fs=20.0):
        """Max error after a zero-phase low-pass at fc (Hz), i.e. within the band the TF model is built for."""
        b, a = ssig.butter(2, fc / (fs / 2))
        filt = lambda P: ssig.filtfilt(b, a, P - P[0], axis=0, padtype="constant")
        r, q = filt(Pref[:, 1:]), filt(Ptf - Pref[0, 1:])
        return float(np.max(np.abs(q - r)) / np.max(np.abs(r)) * 100)

    def fit(t, y):
        w = 2 * np.pi * F_SINE
        sel = t >= t[-1] - 2 / F_SINE
        X = np.column_stack([np.sin(w * t[sel]), np.cos(w * t[sel]), np.ones(sel.sum())])
        c = np.linalg.lstsq(X, y[sel], rcond=None)[0]
        return np.hypot(c[0], c[1]), np.degrees(np.arctan2(c[1], c[0]))

    amp_fd, ph_fd = fit(t_sn, P_fsn[:, 7])
    for key, mdl in models.items():
        t_tf, P_tf, tt = run_tf(mdl, dem_ramp, T_END)
        mdl.update(t_ramp=t_tf, P_ramp=P_tf, e_ramp=err_stats(P_fd, P_tf), tf_time=tt)
        if key != "seg_mid":
            _, Ps, _ = run_tf(mdl, dem_step, 120.0, 0.05)
            _, Psn, _ = run_tf(mdl, dem_sine, 300.0)
            mdl.update(e_step=err_stats(P_fs, Ps), e_step5=err_stats(P_fs, Ps, t_s >= T_RAMP0 + T_WAVE),
                       e_sine=err_stats(P_fsn, Psn), e_step_lp=lp_err(P_fs, Ps))
            mdl["amp"], mdl["ph"] = fit(t_sn, Psn[:, 6])

    # section refinement for the ideal step (25 m sections) and its frequency-domain error at 0.5 Hz
    net25 = make_net(fd, x0, lam, 25.0)
    A25, B25, Cp25, Dp25 = build_state_space(net25)
    m25 = dict(net=net25, d_lin=D_BASE, p_lin=p_node0, A=A25, B=B25, Cp=Cp25[:NN - 1], Dp=Dp25[:NN - 1])
    _, Ps25, _ = run_tf(m25, dem_step, 120.0, 0.05)
    e_step25 = err_stats(P_fs, Ps25)
    nst25 = int(A25.shape[0])
    s05 = 2j * np.pi * 0.5
    g05_ex = network_freq(net25, [exact_hybrid(s05, net25["a1"][j], net25["a2"][j], net25["b1"][j], net25["g1"][j]) for j in range(net25["nb"])], 7, 7)
    g05 = {k: network_freq(models[k]["net"], [rational_hybrid(s05, c) for c in models[k]["net"]["coeffs"]], 7, 7) for k in ("pipe", "seg")}
    g05["seg25"] = network_freq(net25, [rational_hybrid(s05, c) for c in net25["coeffs"]], 7, 7)
    e05 = {k: float(abs(v - g05_ex) / abs(g05_ex) * 100) for k, v in g05.items()}
    # consistency of the state-space realization with the assembled rational network (implementation check)
    g_ss = models["seg"]["Cp"][6] @ np.linalg.solve(s05 * np.eye(models["seg"]["A"].shape[0]) - models["seg"]["A"], models["seg"]["B"][:, 6]) + models["seg"]["Dp"][6, 6]
    ss_consist = float(abs(g_ss - g05["seg"]) / abs(g05["seg"]))

    # engineering outputs
    eng = {}
    for nm, i in (("GT1", 7), ("GT2", 8), ("B2", 11), ("U14", 13)):
        pr = P_fd[:, i]
        row = dict(p0=float(p_node0[i]), pmin_ref=float(pr.min()), depth_ref=float(p_node0[i] - pr.min()),
                   trec_ref=recovery_time(t_fd, pr, T_RAMP0))
        for key, mdl in models.items():
            pt = mdl["P_ramp"][:, i - 1]
            row["depth_" + key] = float(pt[0] - pt.min())
            row["trec_" + key] = recovery_time(mdl["t_ramp"], pt, T_RAMP0)
            row["pmin_" + key] = float(pt.min())
        eng[nm] = row

    # frequency response dP(GT1)/dD(GT1): exact linear network vs TF networks
    freqs = np.logspace(-3, -1, 25)
    fr_err = {}
    n1 = models["pipe"]["net"]
    g_ex = []
    for f in freqs:
        s = 2j * np.pi * f
        g_ex.append(network_freq(n1, [exact_hybrid(s, n1["a1"][j], n1["a2"][j], n1["b1"][j], n1["g1"][j]) for j in range(n1["nb"])], 7, 7))
    g_ex = np.array(g_ex)
    for key in ("pipe", "seg"):
        nt_ = models[key]["net"]
        g = np.array([network_freq(nt_, [rational_hybrid(2j * np.pi * f, c) for c in nt_["coeffs"]], 7, 7) for f in freqs])
        fr_err[key] = (np.abs(np.abs(g) / np.abs(g_ex) - 1) * 100, np.abs(np.degrees(np.angle(g / g_ex))), g)

    # single-pipe applicability map (TF vs exact, all four channels, up to 0.05 Hz)
    lens = np.array([250, 500, 1000, 2000, 4000, 8000.0])
    vels = np.array([1.0, 5.0, 10.0])
    fb = np.linspace(1e-4, 0.05, 200)
    amap = np.zeros((len(vels), len(lens)))
    d_ref, a_ref = 0.25, np.pi * 0.25 ** 2 / 4
    for iv, v in enumerate(vels):
        for il, L in enumerate(lens):
            rho = (P_GATE - 5e3) / C2
            lm = lam_swamee(v * rho * a_ref, d_ref, a_ref)
            pa1, pa2, pb1, pg1, _ = pipe_params(v * rho * a_ref, P_GATE - 5e3, lm, L, d_ref)
            cf = tf2_coeffs(pa1, pa2, pb1, pg1)
            ex = exact_hybrid(2j * np.pi * fb, pa1, pa2, pb1, pg1)
            ra = rational_hybrid(2j * np.pi * fb, cf)
            amap[iv, il] = max(np.max(np.abs(ra[q] - ex[q])) / np.max(np.abs(ex[q])) for q in range(4)) * 100

    # ---- figures ----
    fig, ax = plt.subplots(1, 2, figsize=(9.6, 3.5))
    ax[0].plot(t_fd, (P_fd[:, 7] - P_ATM) / 1e3, "-", color="black", lw=1.8, label="Nonlinear FD (reference)")
    sty = {"pipe": ("#1f4e9c", "--", "TF, one two-port per pipe"), "seg": ("#2a8a3e", "-.", "TF, sections <= 250 m"),
           "seg_mid": ("#a33", ":", "TF, sections, mid-point linearized")}
    for key, (col, ls, lab) in sty.items():
        ax[0].plot(models[key]["t_ramp"], (models[key]["P_ramp"][:, 6] - P_ATM) / 1e3, ls, color=col, lw=1.5, label=lab)
    ax[0].set_xlim(0, 200)
    ax[0].set_xlabel("Time (s)"); ax[0].set_ylabel("GT1 inlet gauge pressure (kPa)")
    ax[0].legend(frameon=True, edgecolor="black", fontsize=8); ax[0].grid(alpha=0.3)
    ax[0].set_title("(a) Both GTs 40 % -> 100 % in 30 s", fontsize=10)
    ax[1].semilogx(freqs, fr_err["pipe"][0], "o-", color="#1f4e9c", mfc="white", ms=4, label="Gain, one per pipe (%)")
    ax[1].semilogx(freqs, fr_err["seg"][0], "s-", color="#2a8a3e", mfc="white", ms=4, label="Gain, sections (%)")
    ax[1].semilogx(freqs, fr_err["pipe"][1], "o--", color="#1f4e9c", ms=3, label="Phase, one per pipe (deg)")
    ax[1].semilogx(freqs, fr_err["seg"][1], "s--", color="#2a8a3e", ms=3, label="Phase, sections (deg)")
    ax[1].set_xlabel("Frequency (Hz)"); ax[1].set_ylabel("Error vs exact linear model")
    ax[1].legend(frameon=True, edgecolor="black", fontsize=8); ax[1].grid(alpha=0.3, which="both")
    ax[1].set_title("(b) Frequency response dP(GT1)/dD(GT1)", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "figures/ramp_and_frequency.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.3))
    xi = np.arange(len(lens)); wd = 0.26
    cols = ["#9ecae1", "#c7e9c0", "#fdd0a2"]; hatches = ["", "//", ".."]
    for iv, v in enumerate(vels):
        ax.bar(xi + (iv - 1) * wd, amap[iv], wd, color=cols[iv], edgecolor="black", hatch=hatches[iv], label=f"v0 = {v:g} m/s")
    ax.axhline(5, color="gray", ls=":", lw=1)
    ax.set_yscale("log")
    ax.set_xticks(xi); ax.set_xticklabels([f"{L / 1e3:g}" for L in lens])
    ax.set_xlabel("Pipe length (km), DN250, 0.3 MPa"); ax.set_ylabel("Max TF error up to 0.05 Hz (%)")
    ax.legend(frameon=True, edgecolor="black"); ax.grid(axis="y", alpha=0.3, which="both")
    fig.tight_layout(); fig.savefig(HERE / "figures/applicability_map.png", dpi=160); plt.close(fig)

    mp_, ms_, mm_ = models["pipe"], models["seg"], models["seg_mid"]
    ok_len = [f"{L / 1e3:g} km" for il, L in enumerate(lens) if np.all(amap[:, il] < 5)]
    gt_ok = all(eng[k]["pmin_ref"] >= P_MIN_GT for k in ("GT1", "GT2"))
    mass_ok = abs(fd.pipe_flow(x0)[0] - D_BASE.sum()) < 1e-9
    nstate = {k: int(m["A"].shape[0]) for k, m in models.items()}
    checks = [
        dict(name_zh="非线性隐式差分基准收敛且网格无关", ok=bool(mesh_diff < 100.0),
             detail_zh=f"每个时间步牛顿迭代至残差 <1e-9；Δx=50 m/Δt=0.5 s 与 25 m/0.25 s 的节点压力最大差 {mesh_diff:.1f} Pa"),
        dict(name_zh="初始稳态质量守恒", ok=bool(mass_ok), detail_zh=f"门站流量 {fd.pipe_flow(x0)[0]:.4f} kg/s，用户总需求 {D_BASE.sum():.4f} kg/s"),
        dict(name_zh="传递函数状态空间模型稳定", ok=all(m["eig"] < 0 for m in models.values()),
             detail_zh="最大特征值实部：" + "，".join(f"{nstate[k]} 状态 {m['eig']:.2e} 1/s" for k, m in models.items())),
        dict(name_zh="低频增益与精确线性模型一致", ok=bool(fr_err["pipe"][0][0] < 1 and fr_err["seg"][0][0] < 1),
             detail_zh=f"0.001 Hz 增益误差：逐管 {fr_err['pipe'][0][0]:.2f}%，分段 {fr_err['seg'][0][0]:.2f}%"),
        dict(name_zh="理想阶跃扰动（GT1 +10%）最大误差 ≤10%", ok=bool(ms_["e_step"]["rel"] <= 10),
             detail_zh=f"对照 Δx=5 m/Δt=0.01 s 细网格差分（与 10 m/0.05 s 网格相差 {step_ref_conv:.1f}%；阶跃瞬间水击跳变 {jump_fd:.0f} Pa，理论值 c/A·Δm={jump_theory:.0f} Pa）："
                       f"全时段最大误差 逐管 {mp_['e_step']['rel']:.1f}%、分段 {ms_['e_step']['rel']:.1f}%（RMS {ms_['e_step']['rms']:.1f} Pa），出现在阶跃后的水击波前与声波往返反射阶段；"
                       f"阶跃 {T_WAVE:.0f} s 后 逐管 {mp_['e_step5']['rel']:.1f}%、分段 {ms_['e_step5']['rel']:.1f}%。属方法频带限制而非程序错误：状态空间实现与组网传递函数一致（相对差 {ss_consist:.0e}），"
                       f"但每段二阶截断的频带有限（≤250 m 分段约 0.1 Hz 内准确，0.5 Hz 处误差 逐管 {e05['pipe']:.0f}%、分段 {e05['seg']:.0f}%），理想阶跃的水击波前含任意高频；"
                       f"分段加密到 25 m（{nst25} 个状态）后 0.5 Hz 误差降到 {e05['seg25']:.0f}%，但各段近乎无阻尼的二阶环节在截止频率附近振荡，最大误差仍为 {e_step25['rel']:.0f}%，不随加密收敛；"
                       f"经 0.1 Hz 低通后误差 逐管 {mp_['e_step_lp']:.1f}%、分段 {ms_['e_step_lp']:.1f}%（诊断量，不作为通过依据）"),
        dict(name_zh="正弦扰动（0.02 Hz，GT1 ±5%）最大误差 ≤10%", ok=bool(ms_["e_sine"]["rel"] <= 10),
             detail_zh=f"GT1 压力幅值：差分 {amp_fd:.1f} Pa，逐管 {mp_['amp']:.1f} Pa（相位差 {abs(mp_['ph'] - ph_fd):.1f}°），分段 {ms_['amp']:.1f} Pa（相位差 {abs(ms_['ph'] - ph_fd):.1f}°）；"
                       f"全节点最大误差 逐管 {mp_['e_sine']['rel']:.1f}%、分段 {ms_['e_sine']['rel']:.1f}%"),
        dict(name_zh="大扰动（两台燃机 40%→100%）最大误差 ≤10%", ok=bool(mm_["e_ramp"]["rel"] <= 10),
             detail_zh=f"初始点线性化：逐管 {mp_['e_ramp']['rel']:.1f}%、分段 {ms_['e_ramp']['rel']:.1f}%；分段+中间工作点线性化 {mm_['e_ramp']['rel']:.1f}%（{mm_['e_ramp']['max']:.0f} Pa）"),
        dict(name_zh="燃机入口压力不低于假设下限 0.25 MPa（表压）", ok=bool(gt_ok),
             detail_zh=f"GT1 最低 {(eng['GT1']['pmin_ref'] - P_ATM) / 1e6:.4f} MPa，GT2 最低 {(eng['GT2']['pmin_ref'] - P_ATM) / 1e6:.4f} MPa（非线性基准）"),
    ]
    metrics = [
        dict(name_zh="管网规模", value=[NN, NB, round(float(LEN.sum()) / 1e3, 2)], unit="节点, 管段, km", note_zh="环状 6 管段 + 枝状 9 管段"),
        dict(name_zh="传递函数模型状态数", value=[nstate["pipe"], nstate["seg"]], unit="个", note_zh="[逐管一个二端口, 分段 ≤250 m]；每个二端口 4 个状态"),
        dict(name_zh="差分基准未知量（Δx=50 m）", value=int(fd.nx), unit="个", note_zh="每步牛顿迭代求解"),
    ]
    for nm, lab in (("GT1", "燃机 1 入口"), ("GT2", "燃机 2 入口"), ("B2", "锅炉 B2"), ("U14", "用户 U14")):
        e = eng[nm]
        metrics.append(dict(name_zh=f"{lab}压力跌落深度", value=[round(e["depth_ref"] / 1e3, 2), round(e["depth_pipe"] / 1e3, 2), round(e["depth_seg"] / 1e3, 2), round(e["depth_seg_mid"] / 1e3, 2)], unit="kPa",
                            note_zh="[非线性差分, 逐管, 分段, 分段+中间点线性化]；初始表压 %.1f kPa" % ((e["p0"] - P_ATM) / 1e3)))
        metrics.append(dict(name_zh=f"{lab}恢复时间", value=[round(e["trec_ref"], 1), round(e["trec_pipe"], 1), round(e["trec_seg"], 1), round(e["trec_seg_mid"], 1)], unit="s",
                            note_zh="同上顺序；自升负荷开始至进入并保持在终值 ±5% 跌落带内"))
    metrics += [
        dict(name_zh="大扰动最大误差", value=[round(mp_["e_ramp"]["max"] / 1e3, 3), round(ms_["e_ramp"]["max"] / 1e3, 3), round(mm_["e_ramp"]["max"] / 1e3, 3)], unit="kPa",
             note_zh="[逐管, 分段, 分段+中间点线性化]"),
        dict(name_zh="频响最大增益误差（0.001–0.1 Hz）", value=[round(float(fr_err["pipe"][0].max()), 2), round(float(fr_err["seg"][0].max()), 2)], unit="%",
             note_zh="[逐管, 分段]；GT1 压力对 GT1 取气，对照精确双曲函数线性模型"),
        dict(name_zh="频响最大相位误差（0.001–0.1 Hz）", value=[round(float(fr_err["pipe"][1].max()), 2), round(float(fr_err["seg"][1].max()), 2)], unit="°", note_zh="[逐管, 分段]"),
        dict(name_zh="理想阶跃最大误差随分段加密的变化", value=[round(mp_["e_step"]["rel"], 1), round(ms_["e_step"]["rel"], 1), round(e_step25["rel"], 1)], unit="%",
             note_zh=f"[逐管 {nstate['pipe']} 状态, ≤250 m {nstate['seg']} 状态, 25 m {nst25} 状态]；加密使频带变宽，但对含任意高频的水击波前，最大误差不随加密收敛"),
        dict(name_zh="理想阶跃经 0.1 Hz 低通后的最大误差", value=[round(mp_["e_step_lp"], 1), round(ms_["e_step_lp"], 1)], unit="%",
             note_zh="[逐管, 分段]；二阶零相位巴特沃斯滤波，只比较模型设计频带内的响应（诊断量，不作为通过依据）"),
        dict(name_zh="0.5 Hz 处组网频响误差", value=[round(e05["pipe"], 1), round(e05["seg"], 1), round(e05["seg25"], 1)], unit="%",
             note_zh="[逐管, ≤250 m, 25 m]；对照精确双曲函数线性模型"),
        dict(name_zh="阶跃基准水击跳变：差分 / 理论 c/A·Δm", value=[round(jump_fd, 1), round(float(jump_theory), 1)], unit="Pa",
             note_zh="GT1 单根 DN200 支管；独立检验细网格差分基准"),
        dict(name_zh="单管误差 <5% 的管长（0.05 Hz 内，1–10 m/s）", value=ok_len, unit="", note_zh="DN250、0.3 MPa；误差随管长增大"),
    ]
    status = "pass" if all(c["ok"] for c in checks) else "partial"
    res = dict(
        case="case_gas_net_dynamic_kimi", status=status,
        title_zh="中压配气管网燃机骤升负荷的低阶传递函数动态模型仿真验证",
        system_zh=f"自建园区中压配气管网：门站调压 0.30 MPa（表压），{NB} 根管段、总长 {LEN.sum() / 1e3:.1f} km（DN100–DN300，环状 6 段+枝状 9 段），"
                  "2 台 5 MW 级燃气轮机、3 台 4 MW 燃气锅炉及 2 个其他用户",
        method_zh="Yu 等（2020）二阶二端口传递函数：由线性化等温管流方程的双曲函数解作泰勒截断得到四个二阶有理函数（共用分母），"
                  "按入口/出口关联矩阵 Ap/An 自动组网，消去节点代数变量得到标准状态空间 ẋ=Ax+Bu、y=Cx+Du；比较逐管一个二端口、"
                  "按 ≤250 m 分段，以及分段并在升负荷前后中间工作点线性化三种用法",
        baseline_zh="Kiuchi 型非线性隐式有限差分（等温、保留惯性与二次摩阻，箱式差分+后向欧拉，每步牛顿迭代），并做网格加密检验",
        assumptions_zh=[
            "题目未给管网参数，拓扑、管长、管径、负荷与门站压力均为假设值；总长与压力等级按题意取值",
            "天然气摩尔质量 17.4 g/mol、温度 15 °C、压缩因子 0.99（声速 %.0f m/s），等温流动，管道水平" % C,
            "摩阻系数按初始稳态由 Swamee–Jain 公式求出后在两种模型中固定，以便区分线性化误差与摩阻关联式差异",
            "忽略对流项（流速/声速 < 0.03）；门站为理想定压调压器",
            "燃机满负荷耗气 0.39 kg/s（LHV 48 MJ/kg、效率 31%），40% 负荷 0.21 kg/s；升负荷 30 s 线性斜坡；燃机入口压力下限 0.25 MPa（表压）为假设值",
            "传递函数系数由精确线性两端口解的级数直接截断计算，未直接采用原文附录 A.2 的展开式（平台复现发现其个别系数与式(4)–(5)不自洽）",
            "中间工作点线性化取两台燃机 70% 负荷的稳态，需事先知道升负荷目标",
        ],
        metrics=metrics, checks=checks,
        conclusion_zh=(f"按 Ap/An 组网的二阶传递函数模型稳定、低频增益与精确线性解一致。逐管一个二端口时，1 km 级管段的截断误差使频响增益误差达 {fr_err['pipe'][0].max():.0f}%，"
                       f"分段至 ≤250 m（{nstate['seg']} 个状态）后降至 {fr_err['seg'][0].max():.1f}%，0.02 Hz 正弦扰动误差 {ms_['e_sine']['rel']:.1f}%；理想阶跃后约 {T_WAVE:.0f} s 内的声波反射振荡不能复现（最大误差 {ms_['e_step']['rel']:.0f}%），{T_WAVE:.0f} s 后误差 {ms_['e_step5']['rel']:.1f}%。"
                       f"两台燃机 40%→100% 的大扰动下，在初始点线性化的模型低估压降（误差 {ms_['e_ramp']['rel']:.0f}%），改在中间工作点线性化后误差 {mm_['e_ramp']['rel']:.1f}%。"
                       f"非线性基准给出燃机 1 入口跌落 {eng['GT1']['depth_ref'] / 1e3:.2f} kPa、恢复约 {eng['GT1']['trec_ref']:.0f} s，最低表压 {(eng['GT1']['pmin_ref'] - P_ATM) / 1e6:.3f} MPa，"
                       f"{'高于' if gt_ok else '低于'}假设下限 0.25 MPa。适用范围：单管长度 {'、'.join(ok_len)} 时 0.05 Hz 内误差低于 5%，更长管段应分段；扰动幅度大时应按目标工况重新线性化。结果基于假设管网参数。"),
        figures=["figures/ramp_and_frequency.png", "figures/applicability_map.png"],
        runtime_s=None, python=platform.python_version(),
        packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__},
    )
    res["runtime_s"] = round(time.time() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"status={status} runtime={res['runtime_s']}s")
    for c in checks:
        print(("OK  " if c["ok"] else "FAIL") + " " + c["name_zh"] + ": " + c["detail_zh"])
    for m_ in metrics:
        print(m_["name_zh"], m_["value"], m_["unit"], m_["note_zh"])


if __name__ == "__main__":
    main()
