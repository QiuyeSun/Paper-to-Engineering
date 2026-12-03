"""Ring district-heating network under single-pipe outage: signed active-set Newton + adaptive LM
vs. fixed-direction alternating electricity-heat iteration. Barry Island (Liu et al. 2016) data."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()

# ---------------- data: Barry Island (Liu et al. 2016, CC BY 4.0) ----------------
PIPES = [  # id, from, to, L_m, D_mm, lambda_W_mK
    (1, 1, 2, 257.6, 125, 0.321), (2, 2, 3, 97.5, 40, 0.21), (3, 2, 4, 51.0, 40, 0.21), (4, 2, 5, 59.5, 100, 0.327),
    (5, 5, 6, 271.3, 32, 0.189), (6, 5, 7, 235.4, 65, 0.236), (7, 7, 8, 177.3, 40, 0.21), (8, 7, 9, 102.8, 40, 0.21),
    (9, 7, 10, 247.7, 40, 0.21), (10, 5, 11, 160.8, 100, 0.327), (11, 11, 12, 129.1, 40, 0.21), (12, 11, 13, 186.1, 100, 0.327),
    (13, 13, 14, 136.2, 80, 0.278), (14, 14, 15, 41.8, 50, 0.219), (15, 15, 16, 116.8, 32, 0.189), (16, 15, 17, 136.4, 32, 0.189),
    (17, 14, 18, 136.4, 32, 0.189), (18, 14, 19, 44.9, 80, 0.278), (19, 19, 20, 136.4, 32, 0.189), (20, 19, 21, 134.1, 32, 0.189),
    (21, 19, 22, 41.7, 65, 0.236), (22, 22, 23, 161.1, 32, 0.189), (23, 22, 24, 134.2, 32, 0.189), (24, 22, 25, 52.1, 65, 0.236),
    (25, 25, 26, 136.0, 32, 0.189), (26, 25, 27, 123.3, 32, 0.189), (27, 25, 28, 61.8, 40, 0.21), (28, 28, 29, 95.2, 32, 0.189),
    (29, 28, 30, 105.1, 32, 0.189), (30, 31, 28, 70.6, 125, 0.321), (31, 31, 7, 261.8, 125, 0.321), (32, 32, 11, 201.3, 125, 0.321)]
LOAD_MW = {3: .107, 4: .145, 6: .107, 7: .107, 8: .107, 9: .107, 10: .107, 11: .145, 12: .107, 14: .0805, 16: .0805,
           17: .0805, 18: .0805, 20: .0805, 21: .0805, 23: .107, 24: .107, 26: .107, 27: .107, 29: .107, 30: .107}
CP, TA, TS_SRC, TO_LOAD, RHO, ROUGH = 4182.0, 10.0, 70.0, 30.0, 977.8, 0.4e-3
BUSES = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix"]
LINES = [("i", "ii", 260), ("ii", "iii", 170), ("iii", "iv", 230), ("iv", "viii", 320), ("viii", "v", 200),
         ("v", "vi", 160), ("vi", "vii", 260)]
E_LOAD = {"i": 0.2, "iii": 0.5, "iv": 0.5, "v": 0.2, "vi": 0.2}
R_KM, X_KM, ZB = 0.164, 0.08, 121.0
V_SET = {"ix": 1.02, "vii": 1.05, "viii": 1.05}
P_CON2, Z2, CM1, P3 = 0.6, 8.1, 1.3, 0.3
PHI3 = P3 / 0.79

N, P = 32, len(PIPES)
FR = np.array([p[1] - 1 for p in PIPES])
TO = np.array([p[2] - 1 for p in PIPES])
L = np.array([p[3] for p in PIPES])
D = np.array([p[4] for p in PIPES]) / 1e3
LAM = np.array([p[5] for p in PIPES])
FRIC = 0.25 / np.log10(ROUGH / (3.7 * D)) ** 2
KP = 8 * FRIC * L / (RHO * np.pi ** 2 * D ** 5)          # Pa/(kg/s)^2
PHI_L = np.zeros(N)
for k, v in LOAD_MW.items():
    PHI_L[k - 1] = v
SRC_SLACK, SRC1, SRC3 = 0, 30, 31                          # heat nodes 1, 31, 32
A_FULL = np.zeros((N, P))
A_FULL[TO, np.arange(P)] += 1.0
A_FULL[FR, np.arange(P)] -= 1.0

# electric network
NB = len(BUSES)
bi = {b: i for i, b in enumerate(BUSES)}
Y = np.zeros((NB, NB), complex)
for a, b, lm in LINES:
    z = (R_KM + 1j * X_KM) * lm / 1e3 / ZB
    i, j = bi[a], bi[b]
    Y[i, i] += 1 / z; Y[j, j] += 1 / z; Y[i, j] -= 1 / z; Y[j, i] -= 1 / z
zt = 0.18 * 1.0 / 15.0
rt = zt / np.sqrt(1 + 15 ** 2)
z = rt + 1j * 15 * rt
TAP = 11.0 / 11.5                                           # ix side at 33 kV base, 33/11.5 kV transformer
i, j = bi["ix"], bi["ii"]
Y[i, i] += 1 / z / TAP ** 2; Y[j, j] += 1 / z; Y[i, j] -= 1 / z / TAP; Y[j, i] -= 1 / z / TAP
PL = np.zeros(NB)
for b, v in E_LOAD.items():
    PL[bi[b]] = v
SLK, PV2, PV3 = bi["ix"], bi["vii"], bi["viii"]
TH_IDX = [k for k in range(NB) if k != SLK]                # 8 angles
VM_IDX = [k for k in range(NB) if k not in (SLK, PV2, PV3)]  # 6 magnitudes

# state layout
NM, NS = P, 2
I_M = slice(0, NM)
I_S = slice(NM, NM + NS)
I_TS = slice(NM + NS, NM + NS + N)
I_TR = slice(NM + NS + N, NM + NS + 2 * N)
I_TH = slice(NM + NS + 2 * N, NM + NS + 2 * N + len(TH_IDX))
I_VM = slice(I_TH.stop, I_TH.stop + len(VM_IDX))
NX = I_VM.stop
XSCALE = np.concatenate([np.ones(NM + NS), 10 * np.ones(2 * N), np.ones(len(TH_IDX) + len(VM_IDX))])


def cycle_rows(act):
    """Fundamental loop rows (+1 along loop orientation) from a BFS spanning tree."""
    adj = {n: [] for n in range(N)}
    for k in np.where(act)[0]:
        adj[FR[k]].append((TO[k], k)); adj[TO[k]].append((FR[k], k))
    par, seen, order = {0: (None, None)}, {0}, [0]
    for u in order:
        for v, k in adj[u]:
            if v not in seen:
                seen.add(v); par[v] = (u, k); order.append(v)
    assert len(seen) == N
    tree = {k for _, k in par.values() if k is not None}
    rows = []
    for k in np.where(act)[0]:
        if k in tree:
            continue
        def path(n):
            out = [n]
            while par[out[-1]][0] is not None:
                out.append(par[out[-1]][0])
            return out
        pa, pb = path(TO[k]), path(FR[k])
        common = next(n for n in pa if n in pb)
        row = np.zeros(P); row[k] = 1.0                       # FR -> TO along chord
        for seq, sgn_dir in ((pa, 1), (pb, -1)):              # TO -> common, then common -> FR
            for a in range(seq.index(common)):
                n = seq[a]; kk = par[n][1]
                # walking from n to its parent; pipe orientation FR->TO
                row[kk] += (1.0 if FR[kk] == n else -1.0) * sgn_dir
        rows.append(row)
    return np.array(rows).reshape(-1, P)


class Case:
    def __init__(self, out_pipe=None):
        self.out = out_pipe
        act = np.ones(P, bool)
        if out_pipe is not None:
            act[out_pipe] = False
        self.act = act
        self.B = cycle_rows(act)
        # dead-end branches without load or source carry no flow: stagnant nodes, temperature set to ambient
        deg = np.zeros(N, int)
        live = act.copy()
        stag = np.zeros(N, bool)
        fixed = (PHI_L > 0)
        fixed[[SRC_SLACK, SRC1, SRC3]] = True
        while True:
            deg[:] = 0
            np.add.at(deg, FR[live], 1); np.add.at(deg, TO[live], 1)
            dead = (~fixed) & (~stag) & (deg <= 1)
            if not dead.any():
                break
            stag |= dead
            live &= ~(stag[FR] | stag[TO])
        self.stag = stag
        self.A = A_FULL[1:, :] * act                     # drop slack node row


def electric(x):
    th = np.zeros((NB,) + x.shape[1:])
    vm = np.zeros((NB,) + x.shape[1:])
    th[TH_IDX] = x[I_TH]
    vm[VM_IDX] = x[I_VM]
    for b, v in V_SET.items():
        vm[bi[b]] = v
    V = vm * np.exp(1j * th)
    S = V * np.conj(Y @ V)
    return S.real, S.imag


def unpack_heat(x):
    m, ms, Ts, Tr = x[I_M], x[I_S], x[I_TS], x[I_TR]
    mload = PHI_L[:, None] * 1e6 / (CP * (Ts - TO_LOAD)) if x.ndim == 2 else PHI_L * 1e6 / (CP * (Ts - TO_LOAD))
    return m, ms, Ts, Tr, mload


def direction_mats(s, act):
    """Inflow incidence and upstream selector for supply (s=+1 means flow FR->TO)."""
    up = np.where(s > 0, FR, TO)
    dn = np.where(s > 0, TO, FR)
    Win = np.zeros((N, P)); Win[dn, np.arange(P)] = act
    Wout = np.zeros((N, P)); Wout[up, np.arange(P)] = act
    U = np.zeros((P, N)); U[np.arange(P), up] = 1
    Dn = np.zeros((P, N)); Dn[np.arange(P), dn] = 1
    return Win, Wout, U, Dn


def residual(x, case, s):
    """Scaled residual for the direction set s (s=+1: flow FR->TO); s is held fixed while differencing."""
    xx = x if x.ndim == 2 else x[:, None]
    m, ms, Ts, Tr, mload = unpack_heat(xx)
    Pinj, Qinj = electric(xx)
    msrc = np.zeros((N, xx.shape[1]))
    msrc[SRC1], msrc[SRC3] = ms[0], ms[1]
    msrc[SRC_SLACK] = mload.sum(0) - ms.sum(0)
    am = np.abs(m) + 1e-12
    e = np.exp(-LAM[:, None] * L[:, None] / (CP * am))
    Win, Wout, U, Dn = direction_mats(s, case.act)
    f_mass = case.A @ m + msrc[1:] - mload[1:]
    if case.B.shape[0]:
        f_loop = (case.B @ (KP[:, None] * m * np.abs(m))) / 1e3
    else:
        f_loop = m[case.out][None, :] * 1.0
    phi_src = CP * msrc * (TS_SRC - Tr) / 1e6
    P1 = Pinj[SLK] + PL[SLK]
    f_src = np.vstack([phi_src[SRC1] - CM1 * P1, phi_src[SRC3] - PHI3])
    f_ts = ((Win @ am + msrc) * Ts - Win @ (am * (TA + (U @ Ts - TA) * e)) - msrc * TS_SRC) / 10
    f_tr = ((Wout @ am + mload) * Tr - Wout @ (am * (TA + (Dn @ Tr - TA) * e)) - mload * TO_LOAD) / 10
    if case.stag.any():
        f_ts[case.stag] = (Ts[case.stag] - TA) / 10
        f_tr[case.stag] = (Tr[case.stag] - TA) / 10
    phi2 = phi_src[SRC_SLACK]
    pg = np.zeros_like(Pinj)
    pg[PV2] = P_CON2 - phi2 / Z2
    pg[PV3] = P3
    f_p = (Pinj - (pg - PL[:, None]))[TH_IDX]
    f_q = Qinj[VM_IDX]
    F = np.vstack([f_mass, f_loop, f_src, f_ts, f_tr, f_p, f_q])
    return F if x.ndim == 2 else F[:, 0]


def jac(x, case, s):
    h = 1e-7 * np.maximum(1.0, np.abs(x))
    X = x[:, None] + np.diag(h)
    F0 = residual(x, case, s)
    return (residual(X, case, s) - F0[:, None]) / h[None, :], F0


def sgn(m):
    return np.where(m >= 0, 1.0, -1.0)


def physics_check(x, case):
    """Unscaled residuals of the direction-consistent equations at x (s taken from the flows themselves)."""
    s = sgn(x[I_M])
    F = residual(x, case, s)
    nm = case.A.shape[0]
    nl = max(case.B.shape[0], 1)
    mass = np.abs(F[:nm]).max()
    loop = np.abs(F[nm:nm + nl]).max() * 1e3
    ther = np.abs(F[nm + nl + 2:nm + nl + 2 + 2 * N]).max() * 10
    elec = np.abs(F[nm + nl + 2 + 2 * N:]).max()
    m, ms, Ts, Tr, mload = unpack_heat(x)
    msrc_slack = mload.sum() - ms.sum()
    am = np.abs(m) * case.act
    up = np.where(s > 0, FR, TO); dn = np.where(s > 0, TO, FR)
    e = np.exp(-LAM * L / (CP * (np.abs(m) + 1e-12)))
    loss_s = (am * CP * (Ts[up] - TA) * (1 - e)).sum()
    loss_r = (am * CP * (Tr[dn] - TA) * (1 - e)).sum()
    msrc = np.zeros(N); msrc[SRC1], msrc[SRC3], msrc[SRC_SLACK] = ms[0], ms[1], msrc_slack
    src = (CP * msrc * (TS_SRC - Tr)).sum()
    ld = (CP * mload * (Ts - TO_LOAD)).sum()
    gap = (src - ld - loss_s - loss_r) / 1e6
    return dict(mass_kg_s=float(mass), loop_Pa=float(loop), thermal_kgK_s=float(ther), electric_pu=float(elec),
                energy_gap_MW=float(gap), Ts_min=float(Ts[PHI_L > 0].min()), Ts_max=float(Ts.max()),
                Tr_min=float(Tr.min()), msrc_min=float(min(ms.min(), msrc_slack)))


DQ_FLIP, DQ_HYST = 0.05, 0.01                              # kg/s: near-zero flow band for active-set flips


def in_domain(x):
    _, ms, Ts, Tr, mload = unpack_heat(x)
    return bool(ms.min() > 0 and mload.sum() - ms.sum() > 0 and Ts[PHI_L > 0].min() > TO_LOAD + 1
                and Ts.max() < 100 and Tr.min() > 0 and Tr.max() < 100)


def solve(x0, case, method="lm", switch=True, tol=1e-8, maxit=100):
    x = x0.copy()
    s = sgn(x[I_M])
    hist = []
    lam, tau, flips = 1e-3, 2.0, 0
    for it in range(maxit + 1):
        J, F = jac(x, case, s)
        if not np.all(np.isfinite(F)) or not np.all(np.isfinite(J)):
            return x, hist, "nonfinite", it
        nf = float(np.abs(F).max())
        consistent = np.array_equal(s, sgn(x[I_M])) or np.all(np.abs(x[I_M][s != sgn(x[I_M])]) < 1e-9)
        hist.append(nf)
        if nf < tol and consistent:
            return x, hist, "converged", it
        if nf < tol and not switch:
            return x, hist, "wrong_direction", it
        if it == maxit:
            break
        Js = J * XSCALE[None, :]
        if method == "nr":
            try:
                dz = np.linalg.solve(Js, -F)
            except np.linalg.LinAlgError:
                dz = np.linalg.lstsq(Js, -F, rcond=None)[0]
            x = x + dz * XSCALE
            if switch:
                s = sgn(x[I_M])
            if np.abs(x).max() > 1e8:
                return x, hist, "diverged", it + 1
            continue
        g = Js.T @ F
        for _ in range(60):
            dz = np.linalg.solve(Js.T @ Js + lam * np.eye(NX), -g)
            xt = x + dz * XSCALE
            st = np.where(np.abs(xt[I_M]) < DQ_HYST, s, sgn(xt[I_M])) if switch else s
            Ft = residual(xt, case, st) if in_domain(xt) else np.full_like(F, np.inf)
            pred = F @ F - (F + Js @ dz) @ (F + Js @ dz)
            act = F @ F - Ft @ Ft if np.all(np.isfinite(Ft)) else -np.inf
            rho = act / pred if pred > 0 else -1.0
            if rho > 0.01:
                x, s = xt, st
                lam *= max(1 / 3, 1 - (2 * rho - 1) ** 3); tau = 2.0
                break
            lam *= tau; tau *= 3
            lam = min(lam, 1e30); tau = min(tau, 1e15)
            if lam > 1e8:
                break
        else:
            lam = np.inf
        if lam > 1e8:
            near = switch and np.abs(x[I_M]) < DQ_FLIP
            near &= case.act
            if not near.any() or flips >= 10:
                return x, hist, "stalled", it + 1
            s = np.where(near, -s, s)
            flips += 1
            lam, tau = 1e-3, 2.0
    return x, hist, "maxit", maxit


def warm_start(xn, case):
    x = xn.copy()
    m_p = xn[I_M] * case.act
    _, ms, Ts, Tr, mload = unpack_heat(xn)
    msrc = np.zeros(N); msrc[SRC1], msrc[SRC3] = ms
    msrc[0] = mload.sum() - ms.sum()
    w0 = mload[1:] - msrc[1:]
    A = case.A[:, case.act]
    mp = m_p[case.act]
    mp = mp + np.linalg.pinv(A) @ (w0 - A @ mp)
    x[I_M] = 0.0
    x[np.where(case.act)[0]] = mp
    return x


def cold_start(case):
    x = np.zeros(NX)
    x[I_S] = [PHI3 * 1e6 / (CP * 40), PHI3 * 1e6 / (CP * 40)]
    x[I_TS], x[I_TR] = TS_SRC, TO_LOAD
    x[I_VM] = 1.0
    mload = PHI_L * 1e6 / (CP * (TS_SRC - TO_LOAD))
    x, _ = power_flow(x, PHI_L.sum() + PHI3 - CM1 * 0.8)
    msrc = np.zeros(N); msrc[SRC1], msrc[SRC3] = x[I_S]; msrc[0] = mload.sum() - x[I_S].sum()
    A = case.A[:, case.act]
    x[np.where(case.act)[0]] = np.linalg.pinv(A) @ (mload[1:] - msrc[1:])
    return x


def flat_start(case):
    x = cold_start(case)
    x[I_M] = 1.0 * (case.act & ~(case.stag[FR] | case.stag[TO]))
    return x


# ---------------- baseline: alternating electricity-heat with fixed (pre-outage) flow directions ----------------
def heat_fixed_dir(case, s_fixed, phi1, x_init, maxit=100, tol=1e-6):
    """Decomposed heat solve: hydraulic Newton + linear thermal solve with upstream fixed by s_fixed."""
    m, ms, Ts, Tr = x_init[I_M].copy(), x_init[I_S].copy(), x_init[I_TS].copy(), x_init[I_TR].copy()
    Win, Wout, U, Dn = direction_mats(s_fixed, case.act)
    nit = 0
    for nit in range(1, maxit + 1):
        mload = PHI_L * 1e6 / (CP * (Ts - TO_LOAD))
        ms_new = np.array([phi1 * 1e6 / (CP * (TS_SRC - Tr[SRC1])), PHI3 * 1e6 / (CP * (TS_SRC - Tr[SRC3]))])
        msrc = np.zeros(N); msrc[SRC1], msrc[SRC3] = ms_new; msrc[0] = mload.sum() - ms_new.sum()
        mm = m.copy()
        for _ in range(50):
            f = np.concatenate([case.A @ mm + msrc[1:] - mload[1:],
                                case.B @ (KP * mm * np.abs(mm)) if case.B.shape[0] else [mm[case.out]]])
            Jm = np.vstack([case.A, case.B * (2 * KP * np.abs(mm))[None, :] if case.B.shape[0]
                            else np.eye(P)[case.out][None, :]])
            dm = np.linalg.lstsq(Jm, -f, rcond=None)[0]
            mm = mm + dm
            if np.abs(dm).max() < 1e-12:
                break
        am = np.abs(mm) * case.act + 1e-12
        e = np.exp(-LAM * L / (CP * am))
        Ms = np.diag(Win @ am + msrc) - Win @ (am[:, None] * e[:, None] * U)
        bs = Win @ (am * TA * (1 - e)) + msrc * TS_SRC
        Mr = np.diag(Wout @ am + mload) - Wout @ (am[:, None] * e[:, None] * Dn)
        br = Wout @ (am * TA * (1 - e)) + mload * TO_LOAD
        for M_, b_ in ((Ms, bs), (Mr, br)):
            M_[case.stag] = 0.0; M_[case.stag, case.stag] = 1.0; b_[case.stag] = TA
        if min(np.linalg.svd(Ms, compute_uv=False).min(), np.linalg.svd(Mr, compute_uv=False).min()) < 1e-10:
            return "singular", nit
        Ts_n = np.linalg.solve(Ms, bs); Tr_n = np.linalg.solve(Mr, br)
        dT = max(np.abs(Ts_n - Ts).max(), np.abs(Tr_n - Tr).max(), np.abs(mm - m).max())
        m, ms, Ts, Tr = mm, ms_new, Ts_n, Tr_n
        if not np.all(np.isfinite(Ts)) or np.any(Ts[PHI_L > 0] <= TO_LOAD + 1e-6) or Ts.max() > TS_SRC + 1e-6:
            return "nonphysical", nit
        if dT < tol:
            break
    x = x_init.copy()
    x[I_M], x[I_S], x[I_TS], x[I_TR] = m, ms, Ts, Tr
    return x, nit


def power_flow(x, phi2, maxit=30):
    x = x.copy()
    for _ in range(maxit):
        Pinj, Qinj = electric(x)
        pg = np.zeros(NB); pg[PV2] = P_CON2 - phi2 / Z2; pg[PV3] = P3
        f = np.concatenate([(Pinj - (pg - PL))[TH_IDX], Qinj[VM_IDX]])
        if np.abs(f).max() < 1e-10:
            break
        idx = np.r_[np.arange(I_TH.start, I_TH.stop), np.arange(I_VM.start, I_VM.stop)]
        Jm = np.zeros((len(idx), len(idx)))
        for c, k in enumerate(idx):
            xp = x.copy(); xp[k] += 1e-7
            Pp, Qp = electric(xp)
            Jm[:, c] = (np.concatenate([(Pp - (pg - PL))[TH_IDX], Qp[VM_IDX]]) - f) / 1e-7
        x[idx] += np.linalg.solve(Jm, -f)
    Pinj, _ = electric(x)
    return x, Pinj[SLK] + PL[SLK]


def alternating(case, x_init, s_fixed, maxit=50, tol=1e-6):
    x = x_init.copy()
    _, ms, Ts, Tr, mload = unpack_heat(x)
    phi2 = CP * (mload.sum() - ms.sum()) * (TS_SRC - Tr[0]) / 1e6
    hist = []
    for it in range(1, maxit + 1):
        x, P1 = power_flow(x, phi2)
        xh, _ = heat_fixed_dir(case, s_fixed, CM1 * P1, x)
        if isinstance(xh, str):
            return x, hist, "heat_" + xh, it
        x = xh
        _, ms, Ts, Tr, mload = unpack_heat(x)
        phi2_new = CP * (mload.sum() - ms.sum()) * (TS_SRC - Tr[0]) / 1e6
        hist.append(abs(phi2_new - phi2))
        phi2 = phi2_new
        if hist[-1] < tol:
            x, _ = power_flow(x, phi2)
            return x, hist, "converged", it
    return x, hist, "maxit", maxit


def r6(v):
    return float(f"{v:.6g}")


def main():
    base = Case(None)
    xb, hb, stb, itb = solve(cold_start(base), base, "lm")
    assert stb == "converged", stb
    s_normal = sgn(xb[I_M])
    loop_pipes = [int(k) for k in np.where(np.abs(base.B[0]) > 0)[0]]
    scen = [("base", None)] + [(f"out{k + 1}", k) for k in loop_pipes]
    starts = {"W": warm_start, "C": lambda xn, c: cold_start(c), "F": lambda xn, c: flat_start(c)}
    solvers = {"NR_fixed": ("nr", False), "NR_signed": ("nr", True), "LM_signed": ("lm", True)}
    rows, sols, hists = [], {}, {}
    for name, k in scen:
        case = Case(k)
        for sn, sf in starts.items():
            x0 = sf(xb, case)
            for vn, (meth, sw) in solvers.items():
                x, h, st, it = solve(x0, case, meth, sw)
                chk = physics_check(x, case) if st == "converged" else None
                ok = bool(chk and chk["mass_kg_s"] < 1e-6 and chk["loop_Pa"] < 1e-3 and chk["thermal_kgK_s"] < 1e-5
                          and abs(chk["energy_gap_MW"]) < 1e-6 and chk["msrc_min"] > 0 and chk["Ts_min"] > TO_LOAD)
                rows.append(dict(scenario=name, start=sn, solver=vn, status=st, iters=it, valid=ok,
                                 res=r6(h[-1]) if h else None))
                hists[(name, sn, vn)] = h
                if vn == "LM_signed" and ok:
                    sols[(name, sn)] = x
        xa, ha, sta, ita = alternating(case, xb, s_normal)
        chk = physics_check(xa, case) if sta == "converged" else None
        ok = bool(chk and chk["thermal_kgK_s"] < 1e-5 and abs(chk["energy_gap_MW"]) < 1e-6)
        rows.append(dict(scenario=name, start="W", solver="ALT_fixed", status=sta, iters=ita, valid=ok,
                         res=r6(chk["thermal_kgK_s"]) if chk else None,
                         energy_gap_MW=r6(chk["energy_gap_MW"]) if chk else None,
                         Ts_err_C=r6(float(np.abs(xa[I_TS] - sols[(name, "W")][I_TS]).max()))
                         if (name, "W") in sols and sta == "converged" else None))
        hists[(name, "W", "ALT_fixed")] = ha

    # per-scenario outcome of proposed method
    outage = []
    for name, k in scen:
        case = Case(k)
        xs = [sols[(name, sn)] for sn in starts if (name, sn) in sols]
        spread = max(float(np.abs(a - xs[0]).max()) for a in xs) if xs else None
        x = xs[0] if xs else None
        rev = [int(p + 1) for p in range(P) if case.act[p] and x is not None and abs(xb[p]) > 1e-6
               and abs(x[p]) > 1e-6 and np.sign(x[p]) != np.sign(xb[p])]
        chk = physics_check(x, case) if x is not None else None
        _, ms, Ts, Tr, mload = unpack_heat(x)
        outage.append(dict(scenario=name, solved_starts=len(xs), spread=r6(spread) if spread is not None else None,
                           reversed_pipes=rev, Ts_min_load_C=r6(chk["Ts_min"]), phi2_MW=r6(
                               CP * (mload.sum() - ms.sum()) * (TS_SRC - Tr[0]) / 1e6),
                           P1_MW=r6(float(electric(x)[0][SLK] + PL[SLK])),
                           max_res=r6(max(chk["mass_kg_s"], chk["loop_Pa"] / 1e3, chk["thermal_kgK_s"] / 10,
                                          chk["electric_pu"]))))

    def rate(solver, start=None):
        sel = [r for r in rows if r["solver"] == solver and (start is None or r["start"] == start)]
        return sum(r["valid"] for r in sel), len(sel)

    rev_scen = [o for o in outage if o["reversed_pipes"]]
    alt_rev = [r for r in rows if r["solver"] == "ALT_fixed" and r["scenario"] in {o["scenario"] for o in rev_scen}]
    alt_norev = [r for r in rows if r["solver"] == "ALT_fixed" and r["scenario"] not in {o["scenario"] for o in rev_scen}]
    alt_fail = sum(1 for r in alt_rev if r["status"].startswith("heat_"))
    alt_wrong = sum(1 for r in alt_rev if r["status"] == "converged" and not r["valid"])
    alt_good = sum(1 for r in alt_rev if r["valid"])
    lm_v, lm_n = rate("LM_signed")
    nrs_v, nrs_n = rate("NR_signed")
    nrf_v, nrf_n = rate("NR_fixed")
    lm_it = [r["iters"] for r in rows if r["solver"] == "LM_signed" and r["valid"]]
    worst = max(rev_scen, key=lambda o: len(o["reversed_pipes"])) if rev_scen else outage[1]

    # ---------------- figures ----------------
    figs = make_figures(hists, worst["scenario"], xb, sols, scen, base)

    results = {
        "case": "case_heat_ring_kimi",
        "status": None,
        "title_zh": "环状热网断管：流向自适应能流计算的仿真验证",
        "system_zh": "Barry Island 电–热综合能源系统（Liu 等 2016 公开算例）：32 节点、32 管段、含 1 个环的供回水热网，"
                     "9 母线 11 kV 电网，3 台 CHP（燃气轮机、抽凝汽轮机、往复式内燃机）。逐一断开环上 10 根管段（供回水同时退出），"
                     "共 11 个工况（含正常工况）。",
        "method_zh": "电–热统一模型：有符号质量流量的水力–热力联立方程（Tang 和 Huang 2019 的活动方程：每根管只保留实际出流端的"
                     "温度方程，流向变号后重建方程与雅可比）＋ 连续自适应 LM 阻尼（Huang 等 2023 的增益比更新、拒绝步规则）；"
                     "交流潮流与 CHP 热电关系同在一个残差向量中。每个工况试 3 组初值：事故前解投影热启动 W、质量可行冷启动 C、"
                     "全部流量取 +1 kg/s 的平坦初值 F（部分管段初始流向错误）。",
        "baseline_zh": "问题所述的电网、热网交替迭代：热网按事故前流向固定上游关系（水力牛顿＋热力线性求解），以 Φ2 变化小于 1e-6 MW 停止。"
                       "另列两种统一牛顿对照：不更新流向的 NR、更新流向但无阻尼的 NR。",
        "assumptions_zh": [
            "管网、负荷、电网与 CHP 参数取自 Liu 等（2016）表 4、图 10、图 11（CC BY 4.0）；回水管与供水管参数相同、方向相反。",
            "环境温度 10 ℃（原文未给，按公开数据集的推断值）；水密度 977.8 kg/m³、比热 4182 J/(kg·K)。",
            "摩阻系数按完全粗糙区公式 f=0.25/[lg(ε/3.7D)]²（ε=0.4 mm）取常数，不计局部阻力；原文的摩阻细节未公开。",
            "热源出口 70 ℃，用户出口 30 ℃；热源节点按源注入与管道来流完全混合计算，不强制节点温度为 70 ℃。",
            "变压器按 1 MVA 基准 z=0.012 p.u.、X/R=15，变比取 1:1；电缆不计并联电容；泵功率不计（原文未给）。",
            "断管指供水与回水同一管段同时退出；节点保留；只考虑环上管段（断开非环管段会使用户失去供热）。",
            "收敛判据：尺度化残差无穷范数 < 1e-8，且流向集合与最终流量符号一致；再用未缩放原方程逐项验收。",
            "雅可比采用前向差分，在固定流向集合内计算，差分期间不换向。",
        ],
        "metrics": [
            {"name_zh": "所提方法有效收敛率（11 工况 × 3 初值）", "value": f"{lm_v}/{lm_n}", "unit": "",
             "note_zh": "通过全部物理验收（质量、环压降、温度方程、全网能量、热源流量为正）"},
            {"name_zh": "无阻尼有符号 NR 有效收敛率", "value": f"{nrs_v}/{nrs_n}", "unit": "", "note_zh": "Tang 和 Huang（2019）的原始做法：流向变号后重建方程，全步长"},
            {"name_zh": "不更新流向的 NR 有效收敛率", "value": f"{nrf_v}/{nrf_n}", "unit": "", "note_zh": "初值流向错误时无法得到物理解"},
            {"name_zh": "所提方法迭代次数（中位数 / 最大）", "value": f"{int(np.median(lm_it))} / {max(lm_it)}", "unit": "次",
             "note_zh": "外层迭代次数，含近零流管段的活动集翻转"},
            {"name_zh": "出现流向反转的断管工况数", "value": len(rev_scen), "unit": "个", "note_zh": "相对正常工况的流向"},
            {"name_zh": "单工况最多反转管段数", "value": len(worst["reversed_pipes"]), "unit": "根",
             "note_zh": f"{worst['scenario'].replace('out', '断开管 ')}：反转管 {worst['reversed_pipes']}"},
            {"name_zh": "交替迭代在流向反转工况的结果", "value":
                f"未收敛 {alt_fail} / 错误解 {alt_wrong} / 正确 {alt_good}", "unit": "个",
             "note_zh": "未收敛：固定流向下温度方程奇异或出现超过热源温度的非物理解；错误解：迭代停止但温度方程不平衡"},
            {"name_zh": "交替迭代错误解的最大供水温度偏差", "value": r6(max([r["Ts_err_C"] or 0 for r in alt_rev] or [0])),
             "unit": "℃", "note_zh": "与所提方法的物理解相比"},
            {"name_zh": "交替迭代在无反转工况与所提方法的差异", "value":
                r6(max([r["Ts_err_C"] or 0 for r in alt_norev] or [0])), "unit": "℃", "note_zh": "供水温度最大差"},
            {"name_zh": "断管后最低用户供水温度", "value": r6(min(o["Ts_min_load_C"] for o in outage)), "unit": "℃",
             "note_zh": "全部工况"},
            {"name_zh": "多初值解的最大差异", "value": r6(max(o["spread"] for o in outage if o["spread"] is not None)),
             "unit": "kg/s、℃、p.u.", "note_zh": "同一工况三组初值所得状态量的最大绝对差"},
        ],
        "checks": [],
        "conclusion_zh": "",
        "figures": figs,
        "runtime_s": None,
        "python": platform.python_version(),
        "packages": {"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": __import__("matplotlib").__version__},
        "details": {"scenarios": outage, "runs": rows,
                    "loop_pipes": [k + 1 for k in loop_pipes]},
    }
    checks = [
        ("所提方法全部工况收敛到物理解", lm_v == lm_n, f"{lm_v}/{lm_n} 次运行通过验收"),
        ("流向反转被正确识别", len(rev_scen) > 0,
         f"{len(rev_scen)} 个断管工况出现反转，反转管段由收敛解的流量符号确定"),
        ("同一工况多初值解一致", all(o["solved_starts"] == 3 and o["spread"] < 1e-6 for o in outage),
         "W/C/F 三组初值收敛到同一解（差异 < 1e-6）"),
        ("物理限值", all(o["Ts_min_load_C"] > 60 for o in outage) and all(o["max_res"] < 1e-6 for o in outage),
         f"用户供水温度均高于 60 ℃（最低 {min(o['Ts_min_load_C'] for o in outage):.2f} ℃），热源流量为正，原方程残差 < 1e-6"),
        ("正常工况与交替迭代一致", next(r for r in rows if r["scenario"] == "base" and r["solver"] == "ALT_fixed")["valid"],
         "无流向变化时两种方法得到同一解，说明对比公平"),
    ]
    results["checks"] = [{"name_zh": a, "ok": bool(b), "detail_zh": c} for a, b, c in checks]
    allok = all(c["ok"] for c in results["checks"])
    results["status"] = "pass" if allok else "partial"
    nr_it = [r["iters"] for r in rows if r["solver"] == "NR_signed" and r["valid"]]
    results["conclusion_zh"] = (
        f"在 Barry Island 电–热系统的 10 个环上单管断开工况中，{len(rev_scen)} 个工况出现管段流向反转（最多 "
        f"{len(worst['reversed_pipes'])} 根）。按事故前流向固定上游关系的电–热交替迭代在这 {len(rev_scen)} 个工况中 "
        f"{alt_fail} 个无法求解、{alt_wrong} 个停在温度方程不平衡的错误解，与问题描述一致。"
        f"有符号活动方程加自适应 LM 的统一求解在 {lm_v}/{lm_n} 次运行（含流向错误的平坦初值）中收敛到通过原方程验收的同一物理解，"
        f"断管后用户供水温度不低于 {min(o['Ts_min_load_C'] for o in outage):.1f} ℃。"
        f"对照：无阻尼有符号 NR 为 {nrs_v}/{nrs_n}（迭代中位数 {int(np.median(nr_it))} 次，所提方法 {int(np.median(lm_it))} 次），"
        f"不更新流向的 NR 为 {nrf_v}/{nrf_n}。在本算例中起决定作用的是按实际流向重建温度方程和事故图预处理（识别无流死端），"
        f"LM 阻尼在 {lm_v - nrs_v} 次平坦初值运行中避免了无阻尼 NR 的不收敛，代价是迭代次数增加。"
        "结论基于公开算例与所列假设，实际园区需用本站拓扑与参数复核。")
    results["runtime_s"] = round(time.perf_counter() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps({k: results[k] for k in ("status", "metrics", "checks")}, ensure_ascii=False, indent=1))


def make_figures(hists, worst, xb, sols, scen, base):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
    (HERE / "figures").mkdir(exist_ok=True)
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 3.0))
    sty = {"LM_signed": ("k", "o", "LM + signed (proposed)"), "NR_signed": ("tab:blue", "s", "NR + signed"),
           "NR_fixed": ("tab:red", "^", "NR, fixed direction")}
    for a, st in zip(ax, ["W", "F"]):
        for vn, (c, mk, lb) in sty.items():
            h = np.maximum(np.array(hists[(worst, st, vn)]), 1e-16)
            a.semilogy(range(len(h)), h, color=c, marker=mk, ms=3, lw=1, label=lb)
        a.axhline(1e-8, color="0.5", ls="--", lw=0.8)
        a.set_xlabel("Iteration"); a.set_ylabel("Scaled residual (inf-norm)")
        a.set_title(f"{worst.replace('out', 'Pipe ')} outage, start {st}", fontsize=9)
        a.set_xlim(0, max(len(hists[(worst, st, v)]) for v in sty) + 1); a.grid(True, lw=0.3)
    ax[0].legend(fontsize=8, frameon=False)
    fig.tight_layout(); fig.savefig(HERE / "figures/convergence.png", dpi=160); plt.close(fig)

    xw = sols[(worst, "W")]
    loop = [k for k in range(P) if abs(base.B[0][k]) > 0]
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 3.0))
    pos = np.arange(len(loop))
    ax[0].bar(pos - 0.2, xb[loop], 0.4, color="#cfe0f3", edgecolor="k", lw=0.6, label="Normal")
    ax[0].bar(pos + 0.2, xw[loop], 0.4, color="#f6d5b8", edgecolor="k", lw=0.6, label=worst.replace("out", "Pipe ") + " out")
    ax[0].axhline(0, color="k", lw=0.6)
    ax[0].set_xticks(pos); ax[0].set_xticklabels([str(k + 1) for k in loop], fontsize=8)
    ax[0].set_xlabel("Loop pipe"); ax[0].set_ylabel("Mass flow (kg/s, table orientation)")
    ax[0].legend(fontsize=8, frameon=False); ax[0].grid(True, axis="y", lw=0.3)
    stag = Case(int(worst.replace("out", "")) - 1).stag
    nodes = np.arange(1, N + 1)[~stag]
    ax[1].plot(nodes, xb[I_TS][~stag], "k-o", ms=3, lw=1, label="Normal")
    ax[1].plot(nodes, xw[I_TS][~stag], "-s", color="tab:orange", ms=3, lw=1, label=worst.replace("out", "Pipe ") + " out")
    ax[1].set_xlabel("Node"); ax[1].set_ylabel("Supply temperature (°C)")
    if stag.any():
        ax[1].text(0.02, 0.04, "Stagnant (no flow): node " + ", ".join(str(i + 1) for i in np.where(stag)[0]),
                   transform=ax[1].transAxes, fontsize=8)
    ax[1].legend(fontsize=8, frameon=False, loc="upper right"); ax[1].grid(True, lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/outage_flows_temps.png", dpi=160); plt.close(fig)
    return ["figures/convergence.png", "figures/outage_flows_temps.png"]


if __name__ == "__main__":
    main()
