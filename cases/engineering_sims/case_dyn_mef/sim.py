"""Electricity-gas-heat dynamic energy flow with large time steps.

Recommended method of the case (C3): conservative staggered finite-volume gas kernel (Pambour half-pipe control
volumes, pressures at points, mass flows on segments) integrated with TR-BDF2, in an event-aligned adaptive
configuration (step doubling, Richardson factor 3, exponent 1/3, rejected steps rolled back, known events and
output ticks truncate the step). Fixed 60 s TR-BDF2 is also reported as the failure-boundary configuration.

Baselines: centered implicit box scheme (theta = 0.5) at 60 s (the scheme that oscillates) and at 5 s (the current
work-around), and first-order fully implicit (backward Euler) on the same staggered grid at 60 s.
References: (R1) box scheme, dx = 100 m, dt = 0.25 s (Courant 0.875); (R2) staggered grid, dx = 100 m, BDF2, dt = 0.25 s.
Heat network: Lagrangian plug method (15 s internal step) vs implicit upwind FV (300 s) vs analytic transport-delay solution.
Electric network: quasi-steady AC Newton power flow, cross-checked with a rectangular fsolve formulation.
"""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from scipy.optimize import fsolve
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()
np.random.seed(20261207)

# ---------------------------------------------------------------- common inputs
HOR = 12 * 3600.0
C_GAS, LAM, LHV = 350.0, 0.01, 50e6
ETA_GT, ETA_E_CHP, ETA_H_CHP = 0.38, 0.35, 0.45
T_SRC_STEP, P_SRC0, P_SRC1 = 7200.0, 5.0e6, 4.7e6          # non-standard source-pressure step (60 s ramp)
T_CHP_STEP, P_CHP0, P_CHP1 = 21600.0, 10e6, 18e6           # non-standard CCHP electric step (60 s ramp)
RAMP = 60.0
FG = np.array([0.85, 0.88, 0.95, 1.05, 1.12, 1.15, 1.10, 1.02, 1.00, 1.05, 1.10, 1.00, 0.92])  # hourly gas load factor
FE = np.array([0.80, 0.82, 0.88, 0.95, 1.00, 1.05, 1.08, 1.05, 1.00, 0.98, 1.02, 0.95, 0.90])  # hourly elec load factor
HOURS = np.arange(13) * 3600.0
EVENTS = sorted(set(list(HOURS) + [T_SRC_STEP, T_SRC_STEP + RAMP, T_CHP_STEP, T_CHP_STEP + RAMP]))


def ramp(t, t0, a, b):
    return a + (b - a) * np.clip((t - t0) / RAMP, 0.0, 1.0)


def p_src(t):
    return ramp(t, T_SRC_STEP, P_SRC0, P_SRC1)


def p_chp(t):
    return ramp(t, T_CHP_STEP, P_CHP0, P_CHP1)


# ---------------------------------------------------------------- electric network (6 bus, 100 MVA base)
SB = 100e6
LINES = [(0, 1, .02, .06, .03), (0, 2, .05, .19, .02), (1, 2, .06, .18, .02), (1, 3, .06, .17, .02),
         (2, 4, .01, .04, .01), (3, 4, .04, .12, .01), (3, 5, .02, .08, .01), (4, 5, .05, .15, .01)]
NBUS = 6
PLOAD = np.array([0, 30, 0, 35, 25, 30.0]) * 1e6
QLOAD = 0.3 * PLOAD
V_SLACK, V_PV = 1.05, 1.02          # bus 1 slack (GT1 -> gas node 5), bus 3 PV (CCHP -> gas node 6)
YB = np.zeros((NBUS, NBUS), complex)
for f, t, r, x, b in LINES:
    y = 1 / (r + 1j * x)
    YB[f, f] += y + 0.5j * b; YB[t, t] += y + 0.5j * b; YB[f, t] -= y; YB[t, f] -= y
PV, PQ = [2], [1, 3, 4, 5]
NS = [1, 2, 3, 4, 5]


def power_flow(t, v0=None):
    """Polar Newton-Raphson; returns complex voltages, slack P (W), iterations, max mismatch (pu)."""
    fe = np.interp(t, HOURS, FE)
    psp = -PLOAD * fe / SB; qsp = -QLOAD * fe / SB
    psp[2] += p_chp(t) / SB
    v = np.ones(NBUS, complex) * 1.0 if v0 is None else v0.copy()
    v[0] = V_SLACK; v[2] = V_PV * v[2] / abs(v[2])
    for it in range(30):
        s = v * np.conj(YB @ v)
        mis = np.r_[s.real[NS] - psp[NS], s.imag[PQ] - qsp[PQ]]
        if np.max(np.abs(mis)) < 1e-11:
            break
        i = YB @ v; vn = v / abs(v)
        dsdvm = np.diag(v) @ np.conj(YB @ np.diag(vn)) + np.conj(np.diag(i)) @ np.diag(vn)
        dsdva = 1j * np.diag(v) @ np.conj(np.diag(i) - YB @ np.diag(v))
        jac = np.block([[dsdva.real[np.ix_(NS, NS)], dsdvm.real[np.ix_(NS, PQ)]],
                        [dsdva.imag[np.ix_(PQ, NS)], dsdvm.imag[np.ix_(PQ, PQ)]]])
        dx = np.linalg.solve(jac, -mis)
        va = np.angle(v); vm = abs(v)
        va[NS] += dx[:len(NS)]; vm[PQ] += dx[len(NS):]
        v = vm * np.exp(1j * va)
    s = v * np.conj(YB @ v)
    return v, s[0].real * SB, it, float(np.max(np.abs(mis)))


def line_losses(v):
    loss = 0.0
    for f, t, r, x, b in LINES:
        y = 1 / (r + 1j * x)
        sft = v[f] * np.conj((v[f] - v[t]) * y + 0.5j * b * v[f])
        stf = v[t] * np.conj((v[t] - v[f]) * y + 0.5j * b * v[t])
        loss += (sft + stf).real
    return loss * SB


def pf_rect(t):
    """Independent cross-check: rectangular (e, f) formulation solved with scipy fsolve."""
    fe = np.interp(t, HOURS, FE)
    psp = -PLOAD * fe / SB; qsp = -QLOAD * fe / SB
    psp[2] += p_chp(t) / SB
    G, B = YB.real, YB.imag

    def res(z):
        e = np.r_[V_SLACK, z[:5]]; f = np.r_[0.0, z[5:]]
        ip = G @ e - B @ f; iq = G @ f + B @ e
        p = e * ip + f * iq; q = f * ip - e * iq
        return np.r_[p[NS] - psp[NS], q[PQ] - qsp[PQ], e[2] ** 2 + f[2] ** 2 - V_PV ** 2]
    z = fsolve(res, np.r_[np.ones(5), np.zeros(5)], xtol=1e-13)
    return np.r_[V_SLACK, z[:5]] + 1j * np.r_[0.0, z[5:]]


# gas demand table from quasi-steady AC power flow (10 s grid, linear interpolation, shared by every gas solver)
TT = np.arange(0.0, HOR + 1e-9, 10.0)
PF_V = np.zeros((len(TT), NBUS), complex); PF_PS = np.zeros(len(TT)); PF_IT = np.zeros(len(TT), int)
PF_MIS = np.zeros(len(TT)); PF_BAL = np.zeros(len(TT))
_t_pf = time.perf_counter()
_v = None
for k, t in enumerate(TT):
    _v, ps, it, mis = power_flow(t, _v)
    PF_V[k], PF_PS[k], PF_IT[k], PF_MIS[k] = _v, ps, it, mis
    PF_BAL[k] = ps + p_chp(t) - PLOAD.sum() * np.interp(t, HOURS, FE) - line_losses(_v)
T_PF = time.perf_counter() - _t_pf

NG = 7                              # gas nodes 1..7 (index 0 = source, fixed pressure)
GAS_LOAD = {2: 12.0, 3: 10.0, 6: 8.0}   # kg/s base at nodes 3, 4, 7
GT_NODE, CHP_NODE = 4, 5               # gas nodes 5 and 6


def gas_demand(t):
    d = np.zeros(NG)
    fg = np.interp(t, HOURS, FG)
    for n, v in GAS_LOAD.items():
        d[n] = v * fg
    d[GT_NODE] = np.interp(t, TT, PF_PS) / (ETA_GT * LHV)
    d[CHP_NODE] = p_chp(t) / (ETA_E_CHP * LHV)
    return d


PIPES = [(0, 1, 20e3, 0.6), (1, 2, 12e3, 0.5), (1, 3, 15e3, 0.5), (2, 4, 10e3, 0.4),
         (3, 4, 8e3, 0.4), (4, 5, 6e3, 0.3), (3, 6, 10e3, 0.4)]


# ---------------------------------------------------------------- generic Newton (modified, cached LU)
class Newton:
    def __init__(self, tol, full=False):
        self.tol = tol; self.cache = {}; self.nfac = 0; self.nit = 0; self.full = full

    def solve(self, F, J, y, key):
        if self.full:   # plain Newton (steady-state initialisation only)
            for it in range(60):
                dy = spla.spsolve(J(y).tocsc(), -F(y)); y = y + dy
                if np.all(np.abs(dy) <= self.tol):
                    return y
            raise RuntimeError("Newton did not converge")
        lu, fresh = self.cache.get(key), False
        if lu is None:
            lu = spla.splu(J(y).tocsc()); self.nfac += 1; self.cache = {key: lu}; fresh = True
        for it in range(40):
            dy = lu.solve(-F(y)); y = y + dy; self.nit += 1
            if np.all(np.abs(dy) <= self.tol):
                if it >= 4:
                    self.cache = {}      # slow chord convergence: refresh the Jacobian next time
                return y
            if it in (4, 12, 24) or (not np.all(np.isfinite(dy))):
                lu = spla.splu(J(y).tocsc()); self.nfac += 1; self.cache = {key: lu}; fresh = True
        raise RuntimeError("Newton did not converge")


# ---------------------------------------------------------------- staggered finite-volume gas model (C3 kernel)
class Staggered:
    def __init__(self, dx):
        a, b, ln, dd = [], [], [], []
        npt = NG
        self.pipe_seg = []
        for (u, w, L, D) in PIPES:
            n = max(2, int(round(L / dx)))
            pts = [u] + list(range(npt, npt + n - 1)) + [w]; npt += n - 1
            self.pipe_seg.append(list(range(len(a), len(a) + n)))
            for i in range(n):
                a.append(pts[i]); b.append(pts[i + 1]); ln.append(L / n); dd.append(D)
        self.npt, self.a, self.b = npt, np.array(a), np.array(b)
        self.len, self.D = np.array(ln), np.array(dd)
        self.A = np.pi * self.D ** 2 / 4
        self.K = LAM * C_GAS ** 2 * self.len / (2 * self.D * self.A ** 2)
        self.nseg = len(a)
        cap = np.zeros(npt)
        np.add.at(cap, self.a, self.A * self.len / 2 / C_GAS ** 2)
        np.add.at(cap, self.b, self.A * self.len / 2 / C_GAS ** 2)
        self.cap_all = cap
        self.ns = np.arange(1, npt); self.cap = cap[1:]; self.np_ = npt - 1
        self.n = self.np_ + self.nseg
        self.pidx = np.r_[-1, np.arange(self.np_)]
        s = np.arange(self.nseg)
        ia, ib = self.pidx[self.a], self.pidx[self.b]
        # Jacobian sparsity: dfp/dm, dfm/dp_a, dfm/dp_b, dfm/dm
        mb, ma = ib >= 0, ia >= 0
        self.rows = np.r_[ib[mb], ia[ma], self.np_ + s[ma], self.np_ + s[mb], self.np_ + s]
        self.cols = np.r_[self.np_ + s[mb], self.np_ + s[ma], ia[ma], ib[mb], self.np_ + s]
        self.mb, self.ma = mb, ma
        self.dem_pts = np.zeros(npt)
        self.src_out = (self.a == 0).astype(float) - (self.b == 0).astype(float)
        self.atol = np.r_[np.full(self.np_, 50.0), np.full(self.nseg, 5e-3)]
        self.ntol = np.r_[np.full(self.np_, 1e-3), np.full(self.nseg, 1e-7)]

    def pfull(self, y, t):
        return np.r_[p_src(t), y[:self.np_]]

    def g(self, y, t):
        p = self.pfull(y, t); m = y[self.np_:]
        d = np.zeros(self.npt); d[:NG] = gas_demand(t)
        bal = np.bincount(self.b, m, self.npt) - np.bincount(self.a, m, self.npt) - d
        pa, pb = p[self.a], p[self.b]
        fm = self.A / self.len * (pa - pb - self.K * m * np.abs(m) / (0.5 * (pa + pb)))
        return np.r_[bal[1:] / self.cap, fm]

    def jac(self, y, t):
        p = self.pfull(y, t); m = y[self.np_:]
        pa, pb = p[self.a], p[self.b]; pbar = 0.5 * (pa + pb)
        c = self.A / self.len
        fr = 0.5 * self.K * m * np.abs(m) / pbar ** 2
        ib, ia = self.pidx[self.b], self.pidx[self.a]
        vals = np.r_[1 / self.cap[ib[self.mb]], -1 / self.cap[ia[self.ma]], (c * (1 + fr))[self.ma],
                     (c * (-1 + fr))[self.mb], -c * 2 * self.K * np.abs(m) / pbar]
        return sp.csc_matrix((vals, (self.rows, self.cols)), shape=(self.n, self.n))

    def gE(self, y, t):
        return float(self.src_out @ y[self.np_:] - gas_demand(t).sum())

    def mass(self, y):          # network mass excluding the source half-cells (closure bookkeeping)
        return float(self.cap @ y[:self.np_])

    def mass_total(self, y, t):
        return self.mass(y) + self.cap_all[0] * p_src(t)

    def nodes(self, y, t):
        return self.pfull(y, t)[:NG]

    def qsrc(self, y):
        return float(self.src_out @ y[self.np_:])

    def stage(self, nw, y0, rhs, t, c):
        I = sp.identity(self.n, format="csc")
        return nw.solve(lambda y: y - c * self.g(y, t) - rhs, lambda y: I - c * self.jac(y, t), y0, round(c, 9))

    def steady(self):
        y = np.r_[np.full(self.np_, P_SRC0 * 0.97), np.zeros(self.nseg)]
        nw = Newton(self.ntol, full=True); h = 5.0
        for k in range(400):
            y1 = self.stage(nw, y, y, 0.0, h)
            if np.max(np.abs(y1 - y)[:self.np_]) < 1e-4:
                return y1
            y, h = y1, min(h * 2, 1e5)
        raise RuntimeError("steady state not reached")


GAM = 2 - np.sqrt(2)
DC = GAM / 2
A1C, A0C = 1 / (GAM * (2 - GAM)), (1 - GAM) ** 2 / (GAM * (2 - GAM))


def trbdf2(md, nw, y, E, t, dt, gn=None):
    gn = md.g(y, t) if gn is None else gn
    gEn = md.gE(y, t)
    c = DC * dt
    yg = md.stage(nw, y, y + c * gn, t + GAM * dt, c)
    Eg = E + c * (gEn + md.gE(yg, t + GAM * dt))
    y1 = md.stage(nw, yg, A1C * yg - A0C * y, t + dt, c)
    E1 = A1C * Eg - A0C * E + c * md.gE(y1, t + dt)
    return y1, E1


class Recorder:
    def __init__(self):
        self.t, self.p, self.M, self.q, self.cl = [], [], [], [], []

    def add(self, t, p, M, q, cl):
        self.t.append(t); self.p.append(p); self.M.append(M); self.q.append(q); self.cl.append(cl)

    def arr(self):
        return dict(t=np.array(self.t), p=np.array(self.p), M=np.array(self.M), q=np.array(self.q),
                    cl=np.array(self.cl))


def run_stag_fixed(md, y0, dt, scheme, t_end=HOR):
    nw = Newton(md.ntol); rec = Recorder()
    y, E, t, M0 = y0.copy(), 0.0, 0.0, md.mass(y0)
    rec.add(0.0, md.nodes(y, 0), md.mass_total(y, 0), md.qsrc(y), 0.0)
    yprev = None; nstep = int(round(t_end / dt))
    for k in range(nstep):
        if scheme == "trbdf2":
            y1, E1 = trbdf2(md, nw, y, E, t, dt)
        elif scheme == "be" or (scheme == "bdf2" and yprev is None):
            y1 = md.stage(nw, y, y, t + dt, dt); E1 = E + dt * md.gE(y1, t + dt)
            Eprev = E
        else:  # bdf2
            y1 = md.stage(nw, y, 4 / 3 * y - 1 / 3 * yprev, t + dt, 2 / 3 * dt)
            E1 = 4 / 3 * E - 1 / 3 * Eprev + 2 / 3 * dt * md.gE(y1, t + dt)
            Eprev = E
        yprev, y, E, t = y, y1, E1, (k + 1) * dt
        rec.add(t, md.nodes(y, t), md.mass_total(y, t), md.qsrc(y), md.mass(y) - M0 - E)
    out = rec.arr(); out.update(nfac=nw.nfac, nit=nw.nit, M0=M0, ysteps=nstep)
    return out


def run_stag_adaptive(md, y0, t_end=HOR, rtol=1e-5, dtmin=0.05, dtmax=300.0, tick=300.0):
    nw = Newton(md.ntol); rec = Recorder()
    y, E, t, M0 = y0.copy(), 0.0, 0.0, md.mass(y0)
    rec.add(0.0, md.nodes(y, 0), md.mass_total(y, 0), md.qsrc(y), 0.0)
    stops = np.array(sorted(set(EVENTS) | set(np.arange(0, t_end + 1e-9, tick))))
    dt, nacc, nrej, dts, tacc = 10.0, 0, 0, [], []
    while t < t_end - 1e-9:
        nxt = stops[stops > t + 1e-9][0]
        h = min(dt, nxt - t)
        if nxt - t - h < 0.01 * h:
            h = nxt - t
        gn = md.g(y, t)
        yf, Ef = trbdf2(md, nw, y, E, t, h, gn)
        yh, Eh = trbdf2(md, nw, y, E, t, h / 2, gn)
        yh2, Eh2 = trbdf2(md, nw, yh, Eh, t + h / 2, h / 2)
        sc = md.atol + rtol * np.maximum(np.abs(y), np.abs(yh2))
        err = float(np.max(np.abs(yh2 - yf) / 3.0 / sc))
        fac = min(4.0, max(0.2, 0.85 * max(err, 1e-10) ** (-1 / 3)))
        if err <= 1.0 or h <= dtmin * 1.0001:
            rec.add(t + h / 2, md.nodes(yh, t + h / 2), md.mass_total(yh, t + h / 2), md.qsrc(yh), md.mass(yh) - M0 - Eh)
            y, E, t = yh2, Eh2, t + h
            rec.add(t, md.nodes(y, t), md.mass_total(y, t), md.qsrc(y), md.mass(y) - M0 - E)
            nacc += 1; dts.append(h); tacc.append(t)
            if h >= dt * 0.999:
                dt = min(dtmax, max(dtmin, h * fac))
        else:
            nrej += 1; dt = max(dtmin, h * fac)
    out = rec.arr(); out.update(nfac=nw.nfac, nit=nw.nit, nacc=nacc, nrej=nrej, dts=np.array(dts), tacc=np.array(tacc))
    return out


# ---------------------------------------------------------------- box (centered implicit) gas model
class Box:
    def __init__(self, dx):
        self.nint = 0; pi_, pk_, mi_, mk_, ln, dd = [], [], [], [], [], []
        self.pipe_m0, self.pipe_m1 = [], []
        nm = 0; pint = []
        for (u, w, L, D) in PIPES:
            n = max(2, int(round(L / dx)))
            pts = [u] + [NG + self.nint + i for i in range(n - 1)] + [w]; self.nint += n - 1
            ms = list(range(nm, nm + n + 1)); nm += n + 1
            self.pipe_m0.append(ms[0]); self.pipe_m1.append(ms[-1])
            for i in range(n):
                pi_.append(pts[i]); pk_.append(pts[i + 1]); mi_.append(ms[i]); mk_.append(ms[i + 1])
                ln.append(L / n); dd.append(D)
        self.npt = NG + self.nint
        self.np_ = self.npt - 1; self.nm = nm; self.n = self.np_ + nm
        self.pi, self.pk = np.array(pi_), np.array(pk_)
        self.mi, self.mk = np.array(mi_) + self.np_, np.array(mk_) + self.np_
        self.len, self.D = np.array(ln), np.array(dd); self.A = np.pi * self.D ** 2 / 4
        self.Kp = LAM * C_GAS ** 2 / (2 * self.D * self.A ** 2)
        self.ns_seg = len(ln)
        self.pidx = np.r_[-1, np.arange(self.np_)]
        # node balance rows (non-source nodes)
        nb_r, nb_c, nb_v = [], [], []
        for j in range(1, NG):
            for q, (u, w, L, D) in enumerate(PIPES):
                if w == j:
                    nb_r.append(j - 1); nb_c.append(self.np_ + self.pipe_m1[q]); nb_v.append(1.0)
                if u == j:
                    nb_r.append(j - 1); nb_c.append(self.np_ + self.pipe_m0[q]); nb_v.append(-1.0)
        self.nb_r, self.nb_c, self.nb_v = np.array(nb_r), np.array(nb_c), np.array(nb_v)
        self.NB = sp.csr_matrix((self.nb_v, (self.nb_r, self.nb_c)), shape=(NG - 1, self.n))
        self.src_m = [self.np_ + self.pipe_m0[q] for q, P in enumerate(PIPES) if P[0] == 0]
        self.ntol = np.r_[np.full(self.np_, 1e-3), np.full(self.nm, 1e-7)]

    def pf(self, z, t):
        return np.r_[p_src(t), z[:self.np_]]

    def flux(self, z, t):
        p = self.pf(z, t)
        pi, pk = p[self.pi], p[self.pk]; m1, m2 = z[self.mi], z[self.mk]
        mb, pb = 0.5 * (m1 + m2), 0.5 * (pi + pk)
        return (m2 - m1) / self.len, (pk - pi) / self.len + self.Kp * mb * np.abs(mb) / pb

    def store(self, z, t):
        p = self.pf(z, t)
        return (self.A / C_GAS ** 2) * (p[self.pi] + p[self.pk]), (z[self.mi] + z[self.mk]) / self.A

    def step(self, nw, z0, t, dt, th, t_dem=None):
        s1n, s2n = self.store(z0, t); f1n, f2n = self.flux(z0, t)
        t1 = t + dt if t_dem is None else t_dem
        dn = gas_demand(t1)[1:]
        ia, ib = self.pidx[self.pi], self.pidx[self.pk]
        sg = np.arange(self.ns_seg)

        def F(z):
            s1, s2 = self.store(z, t1); f1, f2 = self.flux(z, t1)
            r1 = (s1 - s1n) / (2 * dt) + th * f1 + (1 - th) * f1n
            r2 = (s2 - s2n) / (2 * dt) + th * f2 + (1 - th) * f2n
            return np.r_[r1, r2, self.NB @ z - dn]

        def J(z):
            p = self.pf(z, t1); pi, pk = p[self.pi], p[self.pk]
            mb, pb = 0.5 * (z[self.mi] + z[self.mk]), 0.5 * (pi + pk)
            fr = 0.5 * self.Kp * mb * np.abs(mb) / pb ** 2
            cp = self.A / C_GAS ** 2 / (2 * dt)
            ma, mbk = ia >= 0, ib >= 0
            rows = [sg[ma], sg[mbk], sg, sg,
                    self.ns_seg + sg, self.ns_seg + sg, self.ns_seg + sg[ma], self.ns_seg + sg[mbk],
                    2 * self.ns_seg + self.nb_r]
            cols = [ia[ma], ib[mbk], self.mi, self.mk, self.mi, self.mk, ia[ma], ib[mbk], self.nb_c]
            dm = 1 / (2 * self.A * dt) + th * self.Kp * np.abs(mb) / pb
            vals = [cp[ma], cp[mbk], -th / self.len, th / self.len, dm, dm,
                    (th * (-1 / self.len - fr))[ma], (th * (1 / self.len - fr))[mbk], self.nb_v]
            return sp.csc_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                                 shape=(self.n, self.n))
        return nw.solve(F, J, z0, ("box", dt, th))

    def gE(self, z, t):
        return float(sum(z[i] for i in self.src_m) - gas_demand(t).sum())

    def mass(self, z, t):
        s1, _ = self.store(z, t)
        return float(np.sum(s1 * self.len * 0.5))

    def nodes(self, z, t):
        return self.pf(z, t)[:NG]

    def steady(self):
        z = np.r_[np.full(self.np_, P_SRC0 * 0.97), np.zeros(self.nm)]
        nw = Newton(self.ntol, full=True); h = 5.0
        for k in range(400):
            z1 = self.step(nw, z, 0.0, h, 1.0, t_dem=0.0)
            if np.max(np.abs(z1 - z)[:self.np_]) < 1e-4:
                return z1
            z, h = z1, min(h * 2, 1e5)
        raise RuntimeError("steady state not reached")


def run_box(md, z0, dt, th):
    nw = Newton(md.ntol); rec = Recorder()
    z, E, t, M0 = z0.copy(), 0.0, 0.0, md.mass(z0, 0)
    rec.add(0.0, md.nodes(z, 0), M0, md.gE(z, 0) + gas_demand(0).sum(), 0.0)
    nstep = int(round(HOR / dt))
    for k in range(nstep):
        gEn = md.gE(z, t)
        z = md.step(nw, z, t, dt, th); t = (k + 1) * dt
        E += dt * (th * md.gE(z, t) + (1 - th) * gEn)
        M = md.mass(z, t)
        rec.add(t, md.nodes(z, t), M, md.gE(z, t) + gas_demand(t).sum(), M - M0 - E)
    out = rec.arr(); out.update(nfac=nw.nfac, nit=nw.nit)
    return out


# ---------------------------------------------------------------- run gas solvers
def timed(fn, *a, **k):
    t0 = time.perf_counter(); r = fn(*a, **k); r["wall"] = time.perf_counter() - t0
    return r


print("power flow done", round(T_PF, 1), "s")
st200, st100, bx200, bx100 = Staggered(200.0), Staggered(100.0), Box(200.0), Box(100.0)
y200, y100, z200, z100 = st200.steady(), st100.steady(), bx200.steady(), bx100.steady()
print("steady states done", round(time.perf_counter() - T0, 1))
R1 = timed(run_box, bx100, z100, 0.25, 0.5); print("R1", round(R1["wall"], 1))
R2 = timed(run_stag_fixed, st100, y100, 0.25, "bdf2"); print("R2", round(R2["wall"], 1))
RUNS = {
    "cn60": timed(run_box, bx200, z200, 60.0, 0.5),
    "cn5": timed(run_box, bx200, z200, 5.0, 0.5),
    "be60": timed(run_stag_fixed, st200, y200, 60.0, "be"),
    "tr60": timed(run_stag_fixed, st200, y200, 60.0, "trbdf2"),
    "ad": timed(run_stag_adaptive, st200, y200),
}
for k, r in RUNS.items():
    print(k, round(r["wall"], 2), "s")
LABEL = {"cn60": "Box CN 60 s", "cn5": "Box CN 5 s", "be60": "Stag. BE 60 s", "tr60": "Stag. TR-BDF2 60 s",
         "ad": "Stag. TR-BDF2 adaptive"}
LABEL_ZH = {"cn60": "中心隐式 box 60 s", "cn5": "中心隐式 box 5 s", "be60": "交错网格后向欧拉 60 s",
            "tr60": "交错网格 TR-BDF2 固定 60 s", "ad": "交错网格 TR-BDF2 自适应"}


def ref_at(R, t):
    return np.column_stack([np.interp(t, R["t"], R["p"][:, j]) for j in range(NG)])


def metrics(r, R):
    t = r["t"]; pr = ref_at(R, t)
    e = np.abs(r["p"][:, 1:] - pr[:, 1:])
    tv = (np.abs(np.diff(r["p"][:, 1:], axis=0)).sum(0) - np.abs(np.diff(pr[:, 1:], axis=0)).sum(0)) / 2
    tick = np.isin(np.round(t, 6), np.arange(0, HOR + 1, 300.0))
    Mr = np.interp(t, R["t"], R["M"])
    return dict(emax=float(e.max()), erms=float(np.sqrt((e ** 2).mean())), etick=float(e[tick].max()),
                tv=float(tv.max()), Merr=float(np.max(np.abs(r["M"] - Mr) / Mr[0])),
                ecl=float(np.max(np.abs(r["cl"])) / r["M"][0]))


MET = {k: metrics(r, R1) for k, r in RUNS.items()}
MET2 = {k: metrics(r, R2) for k, r in RUNS.items()}
for k in RUNS:   # oscillation measure: the larger excess against either reference (R1 carries tiny CN wiggles)
    MET[k]["tv"] = max(MET[k]["tv"], MET2[k]["tv"])
# reference disagreement R1 vs R2 at R2 points
pr12 = ref_at(R1, R2["t"])
REF_DIFF = float(np.max(np.abs(R2["p"][:, 1:] - pr12[:, 1:])))
REF_DIFF_RMS = float(np.sqrt(np.mean((R2["p"][:, 1:] - pr12[:, 1:]) ** 2)))
REF_TV = float(np.max((np.abs(np.diff(R1["p"][:, 1:], axis=0)).sum(0)
                       - np.abs(np.diff(ref_at(R2, R1["t"])[:, 1:], axis=0)).sum(0)) / 2))
for k in RUNS:
    print(k, {a: round(b, 3) if a not in ("Merr", "ecl") else b for a, b in MET[k].items()})
print("ref diff", REF_DIFF, REF_DIFF_RMS, REF_TV)

# temporal order of TR-BDF2 on the staggered dx = 200 m grid (tight Newton tolerance)
# (a) event-free window 0-2 h (load profile only, kinks at 0 h and 1 h): linepack error, the conserved quantity;
#     nodal pressures in the same window are also reported (order reduction after forcing kinks, errors ~1 Pa)
# (b) event window 0-2.5 h including the 60 s source ramp: nodal pressure error (kinked wave fronts)
st_o = Staggered(200.0); st_o.ntol = st_o.ntol * 1e-4
ordr = {dt: run_stag_fixed(st_o, y200, dt, "trbdf2", 9000.0) for dt in (120.0, 60.0, 30.0, 15.0, 3.75)}
ef = ordr[3.75]
eo, ev, en = {}, {}, {}
for dt in (120.0, 60.0, 30.0, 15.0):
    r = ordr[dt]; idx = np.searchsorted(ef["t"], r["t"]); sm = r["t"] <= 7200.0
    eo[dt] = float(np.max(np.abs(r["M"][sm] - ef["M"][idx][sm])))
    en[dt] = float(np.max(np.abs(r["p"][sm, 1:] - ef["p"][idx][sm, 1:])))
    ev[dt] = float(np.max(np.abs(r["p"][:, 1:] - ef["p"][idx, 1:])))
ORD = [float(np.log2(eo[120.0] / eo[60.0])), float(np.log2(eo[60.0] / eo[30.0]))]
ORD_EN = [float(np.log2(en[120.0] / en[60.0])), float(np.log2(en[60.0] / en[30.0]))]
ORD_EV = [float(np.log2(ev[60.0] / ev[30.0])), float(np.log2(ev[30.0] / ev[15.0]))]
print("order", eo, ORD, en, ORD_EN, ev, ORD_EV)

# ---------------------------------------------------------------- heat network
RHO_W, CP_W, TG, TR_W, TAU_HR, HLOSS = 970.0, 4182.0, 10.0, 45.0, 600.0, 0.4
HPIPES = [(3000.0, 0.40, 120.0), (2000.0, 0.35, 80.0), (2000.0, 0.30, 40.0)]   # series supply main
M_CONS = 40.0                                                                     # kg/s per consumer A, B, C
HA = np.array([np.pi * d ** 2 / 4 for _, d, _ in HPIPES])
HTAU = np.array([RHO_W * a * L / m for (L, d, m), a in zip(HPIPES, HA)])           # residence times
HTL = RHO_W * CP_W * HA / HLOSS                                                    # loss time constants
TS1 = np.arange(0.0, HOR + 1e-9, 1.0)
U1 = TR_W + p_chp(TS1) * ETA_H_CHP / ETA_E_CHP / (HPIPES[0][2] * CP_W)
TS = np.empty_like(U1); TS[0] = U1[0]
_e = np.exp(-1.0 / TAU_HR)
for k in range(1, len(TS1)):      # exact first-order lag for a piecewise-linear target on the 1 s grid
    kk = U1[k] - U1[k - 1]
    TS[k] = U1[k] - kk * TAU_HR + (TS[k - 1] - U1[k - 1] + kk * TAU_HR) * _e


def ts_at(t):
    return np.interp(t, TS1, TS, left=TS[0])


def t_analytic(t, j):
    """Consumer j (0, 1, 2) supply temperature: delayed source temperature times loss factors."""
    tau = HTAU[:j + 1].sum(); fac = np.exp(-(HTAU[:j + 1] / HTL[:j + 1]).sum())
    return TG + (ts_at(t - tau) - TG) * fac


def heat_plug(dt=60.0):
    pipes = []
    for (L, d, m), a, tau, tl in zip(HPIPES, HA, HTAU, HTL):
        npl = 60; mp = RHO_W * a * L / npl
        xs = (np.arange(npl) + 0.5) / npl          # plug centres, inlet at 0
        pipes.append([[mp, TG + (TS[0] - TG) * np.exp(-xs[i] * tau / tl)] for i in range(npl)])
    # upstream decay of pipes 2, 3 inlets
    for j in (1, 2):
        f0 = np.exp(-(HTAU[:j] / HTL[:j]).sum())
        for pl in pipes[j]:
            pl[1] = TG + (pl[1] - TG) * f0
    store0 = sum(p[0] * p[1] for pp in pipes for p in pp) * CP_W
    tt = np.arange(dt, HOR + 1e-9, dt); out = np.zeros((len(tt), 3))
    e_in = e_out = e_loss = 0.0
    for k, t in enumerate(tt):
        seg = TS[int(t - dt):int(t) + 1]
        tin = float((seg[:-1] + seg[1:]).sum() / 2 / dt)
        e_in += HPIPES[0][2] * dt * CP_W * tin
        for j, ((L, d, m), tl) in enumerate(zip(HPIPES, HTL)):
            pp = pipes[j]; fd = np.exp(-dt / tl)
            for pl in pp:
                tn = TG + (pl[1] - TG) * fd; e_loss += pl[0] * CP_W * (pl[1] - tn); pl[1] = tn
            pp.insert(0, [m * dt, tin])
            need, h = m * dt, 0.0
            while need > 1e-12:
                pl = pp[-1]
                if pl[0] <= need + 1e-12:
                    h += pl[0] * pl[1]; need -= pl[0]; pp.pop()
                else:
                    h += need * pl[1]; pl[0] -= need; need = 0.0
            tout = h / (m * dt); out[k, j] = tout
            e_out += M_CONS * dt * CP_W * tout
            tin = tout
    store1 = sum(p[0] * p[1] for pp in pipes for p in pp) * CP_W
    closure = (e_in - e_out - e_loss - (store1 - store0)) / e_in
    return tt, out, closure


def heat_upwind(dt=300.0, dx=100.0):
    cells = []
    for (L, d, m), a, tl in zip(HPIPES, HA, HTL):
        n = int(round(L / dx)); xs = (np.arange(n) + 1) / n
        cells.append(dict(n=n, cr=m * dt / (RHO_W * a * L / n), q=dt / tl))
    T = []
    for j, c in enumerate(cells):
        f0 = np.exp(-(HTAU[:j] / HTL[:j]).sum())
        xs = (np.arange(c["n"]) + 1) / c["n"]
        T.append(TG + (TS[0] - TG) * f0 * np.exp(-xs * HTAU[j] / HTL[j]))
    tt = np.arange(dt, HOR + 1e-9, dt); out = np.zeros((len(tt), 3))
    for k, t in enumerate(tt):
        tin = float(ts_at(t))
        for j, c in enumerate(cells):
            for i in range(c["n"]):
                up = tin if i == 0 else T[j][i - 1]
                T[j][i] = (T[j][i] + c["cr"] * up + c["q"] * TG) / (1 + c["cr"] + c["q"])
            tin = T[j][-1]; out[k, j] = tin
    return tt, out


th_p, Tp, H_CLOSE = heat_plug(15.0)
an_avg = np.zeros_like(Tp)
for j in range(3):
    sub = th_p[:, None] - 15.0 + np.linspace(0, 15, 13)[None, :]
    v = t_analytic(sub, j); w = np.r_[1, np.tile([4, 2], 5), 4, 1] / 36.0
    an_avg[:, j] = v @ w
H_ERR_PLUG = float(np.max(np.abs(Tp - an_avg)))
th_u, Tu = heat_upwind()
an_u = np.column_stack([t_analytic(th_u, j) for j in range(3)])
H_ERR_UP = float(np.max(np.abs(Tu - an_u)))
print("heat", H_ERR_PLUG, H_ERR_UP, H_CLOSE)

# electric cross-check at peak-load snapshot (t = 6.5 h, after CCHP step)
t_chk = 6.5 * 3600
v_nr, ps_nr, _, _ = power_flow(t_chk)
v_rc = pf_rect(t_chk)
PF_XDIFF = float(np.max(np.abs(v_nr - v_rc)))
VM = np.abs(PF_V)

# ---------------------------------------------------------------- checks
ad, tr, cn60, cn5, be = (MET[k] for k in ("ad", "tr60", "cn60", "cn5", "be60"))
spd = RUNS["cn5"]["wall"] / RUNS["ad"]["wall"]
checks = [
    dict(name_zh="两种独立细网格参考解一致（≤1 kPa）", ok=bool(REF_DIFF <= 1000.0),
         detail_zh=f"box(dx=100 m, CN, 0.25 s) 与交错网格(dx=100 m, BDF2, 0.25 s) 节点气压最大差 {REF_DIFF / 1e3:.3f} kPa，RMS {REF_DIFF_RMS / 1e3:.3f} kPa"),
    dict(name_zh="复现问题：中心隐式 60 s 出现数值振荡", ok=bool(cn60["tv"] > 1000.0),
         detail_zh=f"额外反转半幅 {cn60['tv'] / 1e3:.2f} kPa（判据 >1 kPa）；5 s 时 {cn5['tv'] / 1e3:.3f} kPa"),
    dict(name_zh="TR-BDF2 固定 60 s 抑制振荡（≤中心隐式的 10%）", ok=bool(tr["tv"] <= 0.1 * cn60["tv"]),
         detail_zh=f"额外反转半幅 {tr['tv'] / 1e3:.3f} kPa，中心隐式 60 s 为 {cn60['tv'] / 1e3:.2f} kPa；最大误差 {tr['emax'] / 1e3:.2f} kPa"),
    dict(name_zh="自适应 TR-BDF2 精度（最大误差≤5 kPa、额外反转≤1 kPa）", ok=bool(ad["emax"] <= 5000.0 and ad["tv"] <= 1000.0),
         detail_zh=f"全时域最大误差 {ad['emax'] / 1e3:.2f} kPa（对 R2 {MET2['ad']['emax'] / 1e3:.2f} kPa），额外反转半幅 {ad['tv'] / 1e3:.3f} kPa"),
    dict(name_zh="自适应比 5 s 中心隐式快且误差不更大", ok=bool(spd > 1.0 and ad["emax"] <= cn5["emax"]),
         detail_zh=f"墙钟 {RUNS['ad']['wall']:.1f} s vs {RUNS['cn5']['wall']:.1f} s（{spd:.1f} 倍）；最大误差 {ad['emax'] / 1e3:.2f} vs {cn5['emax'] / 1e3:.2f} kPa"),
    dict(name_zh="气网质量守恒闭合（≤1e-8）", ok=bool(max(ad["ecl"], tr["ecl"], cn60["ecl"]) <= 1e-8),
         detail_zh=f"|管存变化−累计净注入|/管存：自适应 {ad['ecl']:.1e}，固定 60 s {tr['ecl']:.1e}，box {cn60['ecl']:.1e}"),
    dict(name_zh="TR-BDF2 管存时间二阶收敛（无阶跃段观测阶 1.7–2.3）", ok=bool(all(1.7 <= o <= 2.3 for o in ORD)),
         detail_zh=f"0–2 h 管存误差（步长 120/60/30 s）{eo[120.0]:.3f}/{eo[60.0]:.3f}/{eo[30.0]:.4f} kg，观测阶 {ORD[0]:.2f}、{ORD[1]:.2f}；同窗口节点气压误差 {en[120.0]:.2f}/{en[60.0]:.2f}/{en[30.0]:.2f} Pa，观测阶仅 {ORD_EN[0]:.2f}、{ORD_EN[1]:.2f}（负荷曲线 0 h、1 h 折点引起降阶）；含阶跃窗口节点气压观测阶仅 {ORD_EV[0]:.2f}、{ORD_EV[1]:.2f}"),
    dict(name_zh="电网潮流收敛与功率平衡（≤1e-8）", ok=bool(PF_MIS.max() < 1e-8 and np.max(np.abs(PF_BAL)) / SB < 1e-8 and PF_XDIFF < 1e-8),
         detail_zh=f"{len(TT)} 个断面最大失配 {PF_MIS.max():.1e} pu，平衡残差 {np.max(np.abs(PF_BAL)) / SB:.1e} pu；直角坐标 fsolve 交叉校核电压差 {PF_XDIFF:.1e} pu"),
    dict(name_zh="热网拉格朗日法与解析解一致（≤0.1 ℃）且能量闭合", ok=bool(H_ERR_PLUG <= 0.1 and abs(H_CLOSE) <= 1e-9),
         detail_zh=f"拉格朗日法（内部步长 15 s）最大误差 {H_ERR_PLUG:.3f} ℃，能量闭合 {H_CLOSE:.1e}；对照：隐式迎风 300 s 最大误差 {H_ERR_UP:.2f} ℃"),
]
status = "pass" if all(c["ok"] for c in checks) else "partial"

# ---------------------------------------------------------------- figures
plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
STY = {"cn60": dict(color="#d62728", ls="-", marker="s", ms=3, lw=0.9),
       "cn5": dict(color="#9467bd", ls="--", lw=0.9),
       "be60": dict(color="#2ca02c", ls="-", marker="^", ms=3, lw=0.9),
       "tr60": dict(color="#1f77b4", ls="-", marker="o", ms=3, lw=0.9, mfc="none"),
       "ad": dict(color="#ff7f0e", ls="none", marker="D", ms=3, mfc="none")}
fig, axs = plt.subplots(2, 2, figsize=(9, 6))
wins = [(T_SRC_STEP - 300, T_SRC_STEP + 1800, 1, "Node 2, source-pressure step at 2 h"),
        (T_CHP_STEP - 300, T_CHP_STEP + 1800, CHP_NODE, "Node 6 (CCHP), CCHP step at 6 h")]
for col, (a, b, nd, ttl) in enumerate(wins):
    ax = axs[0, col]
    m = (R1["t"] >= a) & (R1["t"] <= b)
    ax.plot((R1["t"][m] - a) / 60, R1["p"][m, nd] / 1e6, "k-", lw=1.6, label="Reference R1")
    for k in ("cn60", "be60", "tr60", "ad"):
        r = RUNS[k]; mm = (r["t"] >= a) & (r["t"] <= b)
        ax.plot((r["t"][mm] - a) / 60, r["p"][mm, nd] / 1e6, label=LABEL[k], **STY[k])
    ax.set_title(ttl, fontsize=9); ax.set_xlabel("Time from window start (min)"); ax.set_ylabel("Pressure (MPa)")
    ax.grid(True, lw=0.3)
    ax = axs[1, col]
    for k in ("cn60", "be60", "tr60", "ad"):
        r = RUNS[k]; mm = (r["t"] >= a) & (r["t"] <= b)
        ax.plot((r["t"][mm] - a) / 60, (r["p"][mm, nd] - np.interp(r["t"][mm], R1["t"], R1["p"][:, nd])) / 1e3,
                label=LABEL[k], **STY[k])
    ax.axhline(0, color="k", lw=0.6)
    ax.set_xlabel("Time from window start (min)"); ax.set_ylabel("Error vs reference (kPa)"); ax.grid(True, lw=0.3)
h_, l_ = axs[0, 0].get_legend_handles_labels()
fig.legend(h_, l_, fontsize=7.5, frameon=False, loc="upper center", ncol=5)
fig.tight_layout(rect=(0, 0, 1, 0.95)); fig.savefig(HERE / "figures" / "gas_events.png", dpi=160); plt.close(fig)

fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
ax = axs[0]
keys = ["cn60", "cn5", "be60", "tr60", "ad"]
x = np.arange(len(keys))
ax.bar(x - 0.2, [MET[k]["emax"] / 1e3 for k in keys], 0.4, color="#cfe0f3", edgecolor="k", lw=0.6, label="Max error (kPa)")
ax.bar(x + 0.2, [max(MET[k]["tv"], 0) / 1e3 for k in keys], 0.4, color="#f6d5b8", edgecolor="k", lw=0.6,
       label="Extra reversal half-amplitude (kPa)")
ax.set_yscale("symlog", linthresh=0.1)
ax.set_xticks(x); ax.set_xticklabels(["CN 60s", "CN 5s", "BE 60s", "TRBDF2\n60s", "TRBDF2\nadaptive"], fontsize=8)
ax2 = ax.twinx(); ax2.plot(x, [RUNS[k]["wall"] for k in keys], "ko-", ms=4, lw=0.8, label="Wall time (s)")
ax2.set_ylabel("Gas solver wall time (s)")
ax.set_ylabel("Pressure error (kPa)"); ax.grid(True, axis="y", lw=0.3)
h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels()
ax.legend(h1 + h2, l1 + l2, fontsize=7, frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2)
ax = axs[1]
ax.semilogy(RUNS["ad"]["tacc"] / 3600, RUNS["ad"]["dts"], "-", color="#1f77b4", lw=0.8)
for e in (T_SRC_STEP, T_CHP_STEP):
    ax.axvline(e / 3600, color="0.5", ls=":", lw=0.8)
ax.set_xlabel("Time (h)"); ax.set_ylabel("Accepted step (s)"); ax.set_title("Adaptive TR-BDF2 step size", fontsize=9)
ax.grid(True, lw=0.3)
fig.tight_layout(); fig.savefig(HERE / "figures" / "accuracy_cost.png", dpi=160); plt.close(fig)

fig, axs = plt.subplots(2, 2, figsize=(9, 6))
r = RUNS["ad"]
ax = axs[0, 0]
for j in range(1, NG):
    ax.plot(r["t"] / 3600, r["p"][:, j] / 1e6, lw=0.9, label=f"Node {j + 1}")
ax.set_ylabel("Pressure (MPa)"); ax.set_title("Gas node pressures (adaptive TR-BDF2)", fontsize=9)
ax.legend(fontsize=7, frameon=False, ncol=3); ax.grid(True, lw=0.3)
ax = axs[0, 1]
ax.plot(TT / 3600, PF_PS / (ETA_GT * LHV), color="#1f77b4", lw=0.9, label="GT1 fuel (node 5)")
ax.plot(TT / 3600, p_chp(TT) / (ETA_E_CHP * LHV), color="#d62728", lw=0.9, label="CCHP fuel (node 6)")
ax.plot(r["t"] / 3600, r["q"] / 10, color="0.3", lw=0.8, label="Source inflow / 10")
ax.set_ylabel("Mass flow (kg/s)"); ax.legend(fontsize=7, frameon=False); ax.grid(True, lw=0.3)
ax.set_title("Coupling-device fuel and source inflow", fontsize=9)
ax = axs[1, 0]
cols = ["#1f77b4", "#2ca02c", "#d62728"]
tf = np.arange(0, HOR, 30.0)
for j in range(3):
    ax.plot(tf / 3600, t_analytic(tf, j), color=cols[j], lw=1.4, label=f"Consumer {'ABC'[j]} analytic")
    ax.plot(th_u / 3600, Tu[:, j], color=cols[j], ls="--", lw=0.8)
    ax.plot(th_p[::40] / 3600, Tp[::40, j], "o", color=cols[j], ms=3, mfc="none")
ax.plot([], [], "k--", lw=0.8, label="Implicit upwind 300 s")
ax.plot([], [], "ko", ms=3, mfc="none", label="Lagrangian plug 15 s")
ax.set_xlabel("Time (h)"); ax.set_ylabel("Supply temperature (degC)"); ax.legend(fontsize=7, frameon=False)
ax.set_title("Heat network supply temperatures", fontsize=9); ax.grid(True, lw=0.3)
ax = axs[1, 1]
for b in range(NBUS):
    ax.plot(TT / 3600, VM[:, b], lw=0.9, label=f"Bus {b + 1}")
ax.set_xlabel("Time (h)"); ax.set_ylabel("Voltage (pu)"); ax.legend(fontsize=7, frameon=False, ncol=3)
ax.set_title("Bus voltages (quasi-steady AC power flow)", fontsize=9); ax.grid(True, lw=0.3)
for a in axs[0]:
    a.set_xlabel("Time (h)")
fig.tight_layout(); fig.savefig(HERE / "figures" / "ies_overview.png", dpi=160); plt.close(fig)

# ---------------------------------------------------------------- results
def k3(v):
    return round(v / 1e3, 3)


metrics_out = [
    dict(name_zh="气网规模（节点, 管段, 总长）", value=[NG, len(PIPES), round(sum(p[2] for p in PIPES) / 1e3, 1)],
         unit="个, 根, km", note_zh=f"dx=200 m 时 {st200.n} 个未知量；仿真时长 12 h"),
    dict(name_zh="电网 / 热网规模", value=[NBUS, len(LINES), 3], unit="母线, 线路, 热用户",
         note_zh="燃气轮机 GT1 在平衡母线，CCHP 在 PV 母线"),
]
for k in keys:
    rr = RUNS[k]
    metrics_out.append(dict(
        name_zh=f"{LABEL_ZH[k]}：最大误差 / RMS / 额外反转半幅",
        value=[k3(MET[k]["emax"]), k3(MET[k]["erms"]), k3(MET[k]["tv"])], unit="kPa",
        note_zh=f"墙钟 {rr['wall']:.2f} s；输出点 {len(rr['t']) - 1}；管存最大相对误差 {MET[k]['Merr']:.1e}；对 R2 最大误差 {k3(MET2[k]['emax'])} kPa"))
metrics_out += [
    dict(name_zh="自适应步数（接受 / 拒绝）", value=[RUNS["ad"]["nacc"], RUNS["ad"]["nrej"]], unit="步",
         note_zh=f"步长 {RUNS['ad']['dts'].min():.2f}–{RUNS['ad']['dts'].max():.0f} s；atol 50 Pa / 0.005 kg/s，rtol 1e-5"),
    dict(name_zh="5 s 中心隐式 / 自适应 墙钟比", value=round(spd, 2), unit="倍", note_zh="仅气网求解，不含电网与热网"),
    dict(name_zh="参考解 R1 与 R2 差（最大 / RMS）", value=[k3(REF_DIFF), k3(REF_DIFF_RMS)], unit="kPa",
         note_zh="小于此差的误差差异不作排序"),
    dict(name_zh="TR-BDF2 观测时间阶（无阶跃段管存）", value=[round(ORD[0], 2), round(ORD[1], 2)], unit="",
         note_zh="0–2 h，120→60 s，60→30 s"),
    dict(name_zh="TR-BDF2 观测时间阶（无阶跃段节点气压）", value=[round(ORD_EN[0], 2), round(ORD_EN[1], 2)], unit="",
         note_zh=f"0–2 h，120→60 s，60→30 s；误差仅 {en[120.0]:.2f}/{en[60.0]:.2f}/{en[30.0]:.2f} Pa，负荷曲线折点处降阶"),
    dict(name_zh="TR-BDF2 观测时间阶（含 60 s 气源斜坡的节点气压）", value=[round(ORD_EV[0], 2), round(ORD_EV[1], 2)], unit="",
         note_zh=f"60→30 s，30→15 s；最大误差 {ev[60.0] / 1e3:.1f}/{ev[30.0] / 1e3:.1f}/{ev[15.0] / 1e3:.1f} kPa，压力波前有折点，降阶"),
    dict(name_zh="热网最大误差：拉格朗日 15 s / 隐式迎风 300 s", value=[round(H_ERR_PLUG, 4), round(H_ERR_UP, 2)],
         unit="℃", note_zh="对照解析输运延迟解"),
    dict(name_zh="母线电压范围", value=[round(float(VM.min()), 4), round(float(VM.max()), 4)], unit="pu",
         note_zh=f"{len(TT)} 个潮流断面，耗时 {T_PF:.1f} s"),
]
res = dict(
    case="case_dyn_mef", status=status,
    title_zh="电–气–热综合能源系统大步长动态能流：守恒交错 + TR-BDF2 仿真验证",
    system_zh=(f"自建电–气–热系统：7 节点 7 管段含环燃气网（总长 {sum(p[2] for p in PIPES) / 1e3:.0f} km，管径 0.3–0.6 m，"
               "门站 5.0 MPa 定压，3 个城市负荷约 30 kg/s）；6 母线交流电网（负荷 120 MW），平衡机为燃气轮机 GT1（气网节点 5），"
               "CCHP 在母线 3（气网节点 6）；CCHP 余热供 3 段串联供热干管（7 km，3 个热用户）。12 h，含两次非标准 60 s 阶跃："
               "2 h 门站压力 5.0→4.7 MPa，6 h CCHP 电出力 10→18 MW"),
    method_zh=("案例推荐 C3：Pambour 半管控制体积的守恒交错有限体积气网内核（节点气压、管段流量交错）＋TR-BDF2（L 稳定，"
               "两级共用一次分解），采用事件对齐自适应步长：同格式步长加倍误差估计（Richardson 因子 3、指数 1/3、安全系数 0.85），"
               "拒步回滚，已知事件与 300 s 输出点截断步长，步长 0.05–300 s；固定 60 s 作为失败边界对照。热网用拉格朗日（水团）法，内部步长 15 s（单向耦合下案例的 300 s 交换间隔不影响热网结果），"
               "电网逐断面交流潮流"),
    baseline_zh=("常规中心隐式 box 差分（θ=0.5）60 s（问题中的振荡格式）与 5 s（现行缩步做法）；同一交错网格的一阶全隐式（后向欧拉）60 s；"
                 "参考解：R1 为 box 格式 dx=100 m、Δt=0.25 s（库朗数 0.875，可分辨压力波），R2 为交错网格 dx=100 m、BDF2、Δt=0.25 s；热网对照为 300 s 隐式迎风有限体积"),
    assumptions_zh=[
        "题目未给系统数据：气网拓扑、管长、管径、负荷、门站压力，电网线路参数与负荷，热网管段均为假设值",
        "气网等温、水平管、忽略对流项；声速 350 m/s，Darcy 摩阻系数 0.01 常数；低位热值 50 MJ/kg",
        "燃气轮机 GT1 效率 38%；CCHP 发电效率 35%、余热效率 45%；余热锅炉一阶惯性时间常数 600 s",
        "负荷曲线为逐时分段线性（气负荷系数 0.85–1.15，电负荷系数 0.80–1.08）；两次 60 s 线性斜坡阶跃为非标准工况",
        "电网准稳态：交流潮流每 10 s 一个断面，GT1 耗气在断面间线性插值，作为所有气网算法的共同输入",
        "耦合为单向（电→气、电→热）：未模拟气压不足反馈到机组出力；热网质调节、流量恒定，回水 45 ℃，土壤 10 ℃，散热 0.4 W/(m·K)",
        "候选与基线气网空间步长 200 m；误差以 R1（box, dx=100 m, Δt=0.25 s）为准，并与 R2 比较",
        "自适应容差 atol 50 Pa / 0.005 kg/s、rtol 1e-5；牛顿增量容差 1e-3 Pa / 1e-7 kg/s；所有判据阈值在运行前设定",
        "墙钟时间为本机单线程 Python 实测，只比较相对快慢",
    ],
    metrics=metrics_out, checks=checks,
    conclusion_zh=None,
    figures=["figures/gas_events.png", "figures/accuracy_cost.png", "figures/ies_overview.png"],
    runtime_s=None, python=platform.python_version(),
    packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__},
)
failed = [c["name_zh"] for c in checks if not c["ok"]]
res["conclusion_zh"] = (
    f"中心隐式 box 格式在 60 s 步长下复现了气网压力振荡（额外反转半幅 {cn60['tv'] / 1e3:.2f} kPa，最大误差 {cn60['emax'] / 1e3:.1f} kPa）；"
    f"同为 60 s 的守恒交错 + TR-BDF2 额外反转半幅 {tr['tv'] / 1e3:.3f} kPa、最大误差 {tr['emax'] / 1e3:.1f} kPa，"
    f"后向欧拉 {be['tv'] / 1e3:.3f} kPa、{be['emax'] / 1e3:.1f} kPa（负值表示比参考更平滑）。固定 60 s 虽消除了振荡，但阶跃后压力波前的误差仍与中心隐式同量级，"
    f"且含阶跃窗口的时间收敛阶降到 1 以下，因此推荐配置是事件对齐自适应而不是全程固定大步长。自适应 TR-BDF2 最大误差 {ad['emax'] / 1e3:.2f} kPa"
    f"（与两参考解之差 {REF_DIFF / 1e3:.2f} kPa 同量级），"
    f"墙钟 {RUNS['ad']['wall']:.1f} s，为 5 s 中心隐式（{cn5['emax'] / 1e3:.2f} kPa，{RUNS['cn5']['wall']:.1f} s）的 1/{spd:.1f}。"
    f"质量守恒闭合到 {max(ad['ecl'], tr['ecl']):.0e}，电网潮流和热网能量闭合。"
    + ("全部判据通过。" if not failed else "未通过：" + "；".join(failed) + "。")
    + "结果基于自建系统与单向耦合假设，未覆盖气压反馈到机组出力的闭环与未知内部事件。")
res["runtime_s"] = round(time.perf_counter() - T0, 1)
(HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(f"status={status} runtime={res['runtime_s']}s")
for c in checks:
    print(("OK  " if c["ok"] else "FAIL") + " " + c["name_zh"] + ": " + c["detail_zh"])
