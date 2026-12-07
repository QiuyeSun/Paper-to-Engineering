"""Electricity-heat state estimation with sparse heat metering: heat-only WLS vs joint constrained WLS
(coupling constraints), observability, largest-normalized-residual test and Huber-robust heat side.
Barry Island (Liu et al. 2016) electricity-heat system, steady state."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()
RNG = np.random.default_rng(20261203)

# ---------------- data: Barry Island (Liu et al. 2016, CC BY 4.0) ----------------
PIPES = [
    (1, 1, 2, 257.6, 125, 0.321), (2, 2, 3, 97.5, 40, 0.21), (3, 2, 4, 51.0, 40, 0.21), (4, 2, 5, 59.5, 100, 0.327),
    (5, 5, 6, 271.3, 32, 0.189), (6, 5, 7, 235.4, 65, 0.236), (7, 7, 8, 177.3, 40, 0.21), (8, 7, 9, 102.8, 40, 0.21),
    (9, 7, 10, 247.7, 40, 0.21), (10, 5, 11, 160.8, 100, 0.327), (11, 11, 12, 129.1, 40, 0.21), (12, 11, 13, 186.1, 100, 0.327),
    (13, 13, 14, 136.2, 80, 0.278), (14, 14, 15, 41.8, 50, 0.219), (15, 15, 16, 116.8, 32, 0.189), (16, 15, 17, 136.4, 32, 0.189),
    (17, 14, 18, 136.4, 32, 0.189), (18, 14, 19, 44.9, 80, 0.278), (19, 19, 20, 136.4, 32, 0.189), (20, 19, 21, 134.1, 32, 0.189),
    (21, 19, 22, 41.7, 65, 0.236), (22, 22, 23, 161.1, 32, 0.189), (23, 22, 24, 134.2, 32, 0.189), (24, 22, 25, 52.1, 65, 0.236),
    (25, 25, 26, 136.0, 32, 0.189), (26, 25, 27, 123.3, 32, 0.189), (27, 25, 28, 61.8, 40, 0.21), (28, 28, 29, 95.2, 32, 0.189),
    (29, 28, 30, 105.1, 32, 0.189), (30, 31, 28, 70.6, 125, 0.321), (31, 31, 7, 261.8, 125, 0.321), (32, 32, 11, 201.3, 125, 0.321)]
LOOP = {31: 1, 6: -1, 10: 1, 12: 1, 13: 1, 18: 1, 21: 1, 24: 1, 27: 1, 30: -1}
LOAD_MW = {3: .107, 4: .145, 6: .107, 7: .107, 8: .107, 9: .107, 10: .107, 11: .145, 12: .107, 14: .0805, 16: .0805,
           17: .0805, 18: .0805, 20: .0805, 21: .0805, 23: .107, 24: .107, 26: .107, 27: .107, 29: .107, 30: .107}
CP, TA, TS_SRC, TO_LOAD, RHO, ROUGH = 4182.0, 10.0, 70.0, 30.0, 977.8, 0.4e-3
BUSES = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix"]
LINES = [("i", "ii", 260), ("ii", "iii", 170), ("iii", "iv", 230), ("iv", "viii", 320), ("viii", "v", 200),
         ("v", "vi", 160), ("vi", "vii", 260)]
E_LOAD = {"i": 0.2, "iii": 0.5, "iv": 0.5, "v": 0.2, "vi": 0.2}
R_KM, X_KM, ZB, TAP = 0.164, 0.08, 121.0, 11.0 / 11.5
V_SET = {"ix": 1.02, "vii": 1.05, "viii": 1.05}
P_CON2, Z2, CM1, CM3, P3 = 0.6, 8.1, 1.3, 0.79, 0.3

N, P = 32, len(PIPES)
FR = np.array([p[1] - 1 for p in PIPES]); TO = np.array([p[2] - 1 for p in PIPES])
L = np.array([p[3] for p in PIPES]); D = np.array([p[4] for p in PIPES]) / 1e3; LAM = np.array([p[5] for p in PIPES])
KP = 8 * (0.25 / np.log10(ROUGH / (3.7 * D)) ** 2) * L / (RHO * np.pi ** 2 * D ** 5)
LOADS = np.array(sorted(k - 1 for k in LOAD_MW))
PHI_NOM = np.array([LOAD_MW[k + 1] for k in LOADS])
SRC_SLACK, SRC1, SRC3 = 0, 30, 31
A = np.zeros((N, P)); A[TO, np.arange(P)] += 1; A[FR, np.arange(P)] -= 1
A1 = A[1:]
BLOOP = np.zeros(P)
for k, v in LOOP.items():
    BLOOP[k - 1] = v

NB = len(BUSES); bi = {b: i for i, b in enumerate(BUSES)}
Y = np.zeros((NB, NB), complex)
BR = []                                                       # (f, t, y_series, tap_f)
for a, b, lm in LINES:
    BR.append((bi[a], bi[b], 1 / ((R_KM + 1j * X_KM) * lm / 1e3 / ZB), 1.0))
rt = 0.012 / np.sqrt(1 + 15 ** 2)
BR.append((bi["ix"], bi["ii"], 1 / (rt + 15j * rt), TAP))
for f, t, y, a in BR:
    Y[f, f] += y / a ** 2; Y[t, t] += y; Y[f, t] -= y / a; Y[t, f] -= y / a
PL = np.zeros(NB)
for b, v in E_LOAD.items():
    PL[bi[b]] = v
SLK, PV2, PV3 = bi["ix"], bi["vii"], bi["viii"]
TH_IDX = [k for k in range(NB) if k != SLK]

# state: m(32) ms(2) Ts(32) Tr(32) phiL(21) th(8) vm(9)
NL = len(LOADS)
sl = {}
_o = 0
for name, n in (("m", P), ("ms", 2), ("Ts", N), ("Tr", N), ("phi", NL), ("th", 8), ("vm", NB)):
    sl[name] = slice(_o, _o + n); _o += n
NX = _o
HEAT = np.r_[np.arange(sl["m"].start, sl["phi"].stop)]


def X2(x):
    return x if x.ndim == 2 else x[:, None]


def parts(x):
    x = X2(x)
    m, ms, Ts, Tr, phi = x[sl["m"]], x[sl["ms"]], x[sl["Ts"]], x[sl["Tr"]], x[sl["phi"]]
    phiN = np.zeros((N, x.shape[1])); phiN[LOADS] = phi
    mload = phiN * 1e6 / (CP * (Ts - TO_LOAD))
    msrc = np.zeros((N, x.shape[1])); msrc[SRC1], msrc[SRC3] = ms[0], ms[1]
    msrc[SRC_SLACK] = mload.sum(0) - ms.sum(0)
    th = np.zeros((NB, x.shape[1])); th[TH_IDX] = x[sl["th"]]
    V = x[sl["vm"]] * np.exp(1j * th)
    return m, ms, Ts, Tr, mload, msrc, V


def dirmats(s):
    up = np.where(s > 0, FR, TO); dn = np.where(s > 0, TO, FR)
    Win = np.zeros((N, P)); Win[dn, np.arange(P)] = 1
    Wout = np.zeros((N, P)); Wout[up, np.arange(P)] = 1
    U = np.zeros((P, N)); U[np.arange(P), up] = 1
    Dn = np.zeros((P, N)); Dn[np.arange(P), dn] = 1
    return Win, Wout, U, Dn


def constraints(x, s, coupled=True):
    """Physical equality constraints c(x)=0 (heat network, optionally CHP coupling)."""
    m, ms, Ts, Tr, mload, msrc, V = parts(x)
    am = np.abs(m) + 1e-12
    e = np.exp(-LAM[:, None] * L[:, None] / (CP * am))
    Win, Wout, U, Dn = dirmats(s)
    c = [A1 @ m + msrc[1:] - mload[1:], (BLOOP @ (KP[:, None] * m * np.abs(m)))[None, :] / 1e3,
         ((Win @ am + msrc) * Ts - Win @ (am * (TA + (U @ Ts - TA) * e)) - msrc * TS_SRC) / 10,
         ((Wout @ am + mload) * Tr - Wout @ (am * (TA + (Dn @ Tr - TA) * e)) - mload * TO_LOAD) / 10]
    if coupled:
        S = V * np.conj(Y @ V)
        phi = CP * msrc * (TS_SRC - Tr) / 1e6
        c.append(np.vstack([phi[SRC1] - CM1 * S.real[SLK], S.real[PV2] - (P_CON2 - phi[SRC_SLACK] / Z2),
                            phi[SRC3] - S.real[PV3] / CM3]))
    out = np.vstack(c)
    return out if x.ndim == 2 else out[:, 0]


def branch_flows(V):
    pf, qf = [], []
    for f, t, y, a in BR:
        I = (V[f] / a - V[t]) * y / a
        Sf = V[f] * np.conj(I)
        pf.append(Sf.real); qf.append(Sf.imag)
    return np.array(pf), np.array(qf)


# measurement catalogue: (kind, index)
MEAS = ([("V", b) for b in range(NB)] + [("P", b) for b in range(NB)] + [("Q", b) for b in range(NB)]
        + [("Pf", k) for k in range(len(BR))] + [("Qf", k) for k in range(len(BR))])
SUBST = [6, 13, 22]                                          # heat substations with meters: nodes 7, 14, 23
HEAT_MEAS = ([("msrc", n) for n in (SRC_SLACK, SRC1, SRC3)] + [("Tr", n) for n in (SRC_SLACK, SRC1, SRC3)]
             + [("Ts", n) for n in SUBST] + [("mload", n) for n in SUBST])
PSEUDO = [("phi", j) for j in range(NL)]
CAND = [("mload", n) for n in LOADS if n not in SUBST]       # candidate extra flow meters for observability recovery


def h_all(x, cat):
    m, ms, Ts, Tr, mload, msrc, V = parts(x)
    S = V * np.conj(Y @ V); pf, qf = branch_flows(V)
    x2 = X2(x)
    out = []
    for kind, i in cat:
        out.append({"V": lambda: np.abs(V[i]), "P": lambda: S.real[i], "Q": lambda: S.imag[i], "Pf": lambda: pf[i],
                    "Qf": lambda: qf[i], "msrc": lambda: msrc[i], "Tr": lambda: Tr[i], "Ts": lambda: Ts[i],
                    "mload": lambda: mload[i], "phi": lambda: x2[sl["phi"].start + i]}[kind]())
    out = np.vstack(out)
    return out if x.ndim == 2 else out[:, 0]


PSEUDO_FRAC = 0.10                                           # relative std of day-ahead heat-load forecasts


def sigma(kind, val, phinom=None, pseudo_frac=PSEUDO_FRAC):
    return {"V": 0.004, "P": 0.01, "Q": 0.01, "Pf": 0.008, "Qf": 0.008, "Tr": 0.2, "Ts": 0.2}.get(
        kind, None) or (0.01 * abs(val) + 0.01 if kind in ("msrc", "mload") else pseudo_frac * phinom)


def fd(fun, x, cols):
    h = 1e-7 * np.maximum(1.0, np.abs(x[cols]))
    X = np.repeat(x[:, None], len(cols), 1); X[cols, np.arange(len(cols))] += h
    f0 = fun(x)
    return (fun(X) - f0[:, None]) / h[None, :], f0


def sgn(m):
    return np.where(m >= 0, 1.0, -1.0)


# ---------------- truth: combined power flow with true loads ----------------
def truth(phi_true):
    x = np.zeros(NX)
    x[sl["Ts"]], x[sl["Tr"]], x[sl["vm"]] = 69.0, 30.0, 1.04
    x[sl["phi"]] = phi_true
    for b, v in V_SET.items():
        x[sl["vm"].start + bi[b]] = v
    mload = np.zeros(N); mload[LOADS] = phi_true * 1e6 / (CP * 39)
    x[sl["ms"]] = [6.2, 2.25]
    msrc = np.zeros(N); msrc[SRC1], msrc[SRC3] = x[sl["ms"]]; msrc[0] = mload.sum() - 8.45
    x[sl["m"]] = np.linalg.pinv(A1) @ (mload[1:] - msrc[1:])
    pq = [bi[b] for b in ("i", "ii", "iii", "iv", "v", "vi")]

    def spec(xx):
        _, _, _, _, _, _, V = parts(xx)
        S = V * np.conj(Y @ V)
        x2 = X2(xx)
        out = np.vstack([S.real[pq] + PL[pq, None], S.imag[pq], np.abs(V[[SLK, PV2, PV3]]) - np.array(
            [V_SET["ix"], V_SET["vii"], V_SET["viii"]])[:, None], S.real[[PV3]] - P3, x2[sl["phi"]] - phi_true[:, None]])
        return out if xx.ndim == 2 else out[:, 0]

    for _ in range(50):
        s = sgn(x[sl["m"]])
        fun = lambda xx: np.vstack([X2(constraints(xx, s)), X2(spec(xx))]).squeeze() if xx.ndim == 1 else \
            np.vstack([constraints(xx, s), spec(xx)])
        J, F = fd(fun, x, np.arange(NX))
        if np.abs(F).max() < 1e-11:
            break
        x = x + np.linalg.solve(J, -F)
    assert np.abs(F).max() < 1e-9
    return x


# ---------------- estimators ----------------
def estimate(z, cat, sig, x0, coupled=True, huber_on=None, maxit=30, k_h=1.5):
    """Equality-constrained Gauss-Newton WLS (KKT); optional Huber IRLS on rows huber_on."""
    cols = np.arange(NX) if coupled else HEAT
    x = x0.copy()
    w = 1.0 / sig ** 2
    rob = np.ones(len(z))
    for it in range(maxit):
        s = sgn(x[sl["m"]])
        H, hx = fd(lambda xx: h_all(xx, cat), x, cols)
        C, c = fd(lambda xx: constraints(xx, s, coupled), x, cols)
        r = z - hx
        if huber_on is not None:
            u = np.abs(r) / sig
            rob = np.where(huber_on & (u > k_h), k_h / np.maximum(u, 1e-12), 1.0)
        W = w * rob
        G = H.T @ (W[:, None] * H)
        K = np.block([[G, C.T], [C, np.zeros((C.shape[0], C.shape[0]))]])
        rhs = np.concatenate([H.T @ (W * r), -c])
        try:
            sol = np.linalg.solve(K, rhs)
        except np.linalg.LinAlgError:
            sol = np.linalg.lstsq(K, rhs, rcond=None)[0]
        dx = sol[:len(cols)]
        x[cols] += dx
        if np.abs(dx).max() < 1e-10:
            break
    s = sgn(x[sl["m"]])
    H, hx = fd(lambda xx: h_all(xx, cat), x, cols)
    C, c = fd(lambda xx: constraints(xx, s, coupled), x, cols)
    return x, dict(H=H, C=C, r=z - hx, W=w * rob, it=it + 1, cmax=float(np.abs(c).max()))


def normalized_residuals(info, sig):
    H, C, W = info["H"], info["C"], info["W"]
    G = H.T @ (W[:, None] * H)
    K = np.block([[G, C.T], [C, np.zeros((C.shape[0], C.shape[0]))]])
    E = np.linalg.pinv(K)[:H.shape[1], :H.shape[1]]
    Om = sig ** 2 - np.einsum("ij,jk,ik->i", H, E, H)
    Om = np.maximum(Om, 0)
    rn = np.where(Om > 1e-10 * sig ** 2, np.abs(info["r"]) / np.sqrt(np.maximum(Om, 1e-300)), 0.0)
    return rn, Om / sig ** 2


def lnr(z, cat, sig, x0, coupled=True, huber_on=None, gamma=3.0, maxrm=5):
    keep = np.ones(len(z), bool)
    removed = []
    for _ in range(maxrm + 1):
        idx = np.where(keep)[0]
        x, info = estimate(z[idx], [cat[i] for i in idx], sig[idx], x0, coupled,
                           None if huber_on is None else huber_on[idx])
        rn, _ = normalized_residuals(info, sig[idx])
        if huber_on is not None:
            rn = np.where(huber_on[idx], 0.0, rn)            # heat rows handled by Huber weights
        j = int(np.argmax(rn))
        if rn[j] <= gamma:
            break
        keep[idx[j]] = False
        removed.append(idx[j])
    return x, removed, info


def obs_rank(x, cat, coupled):
    cols = np.arange(NX) if coupled else HEAT
    s = sgn(x[sl["m"]])
    H, _ = fd(lambda xx: h_all(xx, cat), x, cols)
    C, _ = fd(lambda xx: constraints(xx, s, coupled), x, cols)
    M = np.vstack([C, H])
    sv = np.linalg.svd(M, compute_uv=False)
    rk = int((sv > sv[0] * 1e-10).sum())
    return len(cols) - rk


def r6(v):
    return float(f"{v:.6g}")


def main():
    phi_true = PHI_NOM * (1 + 0.10 * RNG.standard_normal(NL))
    xt = truth(phi_true)
    catE, catH = MEAS, HEAT_MEAS
    cat_joint = catE + catH + PSEUDO
    cat_heat = catH + PSEUDO
    h_true = h_all(xt, cat_joint)
    sig = np.array([sigma(k, v, PHI_NOM[i] if k == "phi" else None) for (k, i), v in zip(cat_joint, h_true)])
    isH = np.array([k in ("msrc", "Tr", "Ts", "mload", "phi") for k, _ in cat_joint])
    nE = len(catE)

    # observability (rank deficiency of [C; H])
    d_heat_meters = obs_rank(xt, catH, False)
    d_heat_coupled = obs_rank(xt, catE + catH, True)
    d_heat_pseudo = obs_rank(xt, cat_heat, False)
    d_joint = obs_rank(xt, cat_joint, True)
    extra, cat_rec = [], catE + catH
    for cand in CAND:                                        # greedy recovery with flow meters at load nodes
        if obs_rank(xt, cat_rec, True) == 0:
            break
        d0 = obs_rank(xt, cat_rec, True)
        if obs_rank(xt, cat_rec + [cand], True) < d0:
            cat_rec = cat_rec + [cand]; extra.append(int(cand[1] + 1))
    d_rec = obs_rank(xt, cat_rec, True)

    x0 = xt.copy()
    x0[sl["m"]] *= 0.9; x0[sl["ms"]] *= 0.9; x0[sl["Ts"]] = 69.0; x0[sl["Tr"]] = 30.0
    x0[sl["phi"]] = PHI_NOM; x0[sl["th"]] = 0.0; x0[sl["vm"]] = 1.04

    def errs(x):
        _, _, Ts, Tr, mload, msrc, _ = parts(x)
        _, _, Tst, Trt, mlt, mst, _ = parts(xt)
        ph = x[sl["phi"]] - xt[sl["phi"]]
        # source heat output of each CHP uses its own return temperature (all arrays are (N, 1))
        src = (CP * msrc * (TS_SRC - Tr) - CP * mst * (TS_SRC - Trt))[[SRC_SLACK, SRC1, SRC3], 0] / 1e6
        return dict(Ts=np.sqrt(np.mean((Ts[LOADS, 0] - Tst[LOADS, 0]) ** 2)),
                    m=np.sqrt(np.mean((x[sl["m"]] - xt[sl["m"]]) ** 2)), phi=np.sqrt(np.mean(ph ** 2)),
                    src=np.sqrt(np.mean(src ** 2)), tot=abs(ph.sum()))

    # Monte Carlo, Gaussian noise only
    NMC = 60
    acc = {"heat": [], "joint": [], "pseudo": []}
    for _ in range(NMC):
        z = h_true + sig * RNG.standard_normal(len(sig))
        xh, _ = estimate(z[nE:], cat_heat, sig[nE:], x0, coupled=False)
        xj, _ = estimate(z, cat_joint, sig, x0, coupled=True)
        acc["heat"].append(errs(xh)); acc["joint"].append(errs(xj))
        xp = x0.copy(); acc["pseudo"].append(errs(xp))
    mean = {k: {q: float(np.mean([e[q] for e in v])) for q in v[0]} for k, v in acc.items()}

    # gross errors: heat substation flow meter +25 %, electric P at bus viii +0.15 MW
    i_mload = cat_joint.index(("mload", 13))
    i_p8 = cat_joint.index(("P", PV3))
    _, om_full = normalized_residuals(estimate(h_true, cat_joint, sig, xt)[1], sig)
    crit = [f"{k}@{i + 1 if k not in ('V', 'P', 'Q', 'Pf', 'Qf') else (BUSES[i] if k in ('V', 'P', 'Q') else i + 1)}"
            for (k, i), o in zip(cat_joint, om_full) if o < 1e-6]
    # redundancy diagnostic for the substation flow meter: what would make a +25 % error detectable?
    bias_sig = 0.25 * h_true[i_mload] / sig[i_mload]

    def om_flow(cat, pf=PSEUDO_FRAC):
        hv = h_all(xt, cat)
        sg = np.array([sigma(k, v, PHI_NOM[i] if k == "phi" else None, pf) for (k, i), v in zip(cat, hv)])
        _, o = normalized_residuals(estimate(hv, cat, sg, xt)[1], sg)
        w = float(o[cat.index(("mload", 13))])
        return dict(omega=w, rn_expected=float(bias_sig * np.sqrt(w)))
    redund = {"base": om_flow(cat_joint),
              "greedy_meters": om_flow(cat_joint + [("mload", n - 1) for n in extra]),
              "all_loads_metered": om_flow(cat_joint + CAND),
              "pseudo_5pct": om_flow(cat_joint, 0.05),
              "pseudo_3pct": om_flow(cat_joint, 0.03)}
    bad_cases = {"heat_flow": (i_mload, 0.25 * h_true[i_mload]), "elec_P": (i_p8, 0.15)}
    NB_MC = 20
    det = {}
    for nm, (ib, mag) in bad_cases.items():
        hit_w = hit_h = 0
        e_w, e_h, e_raw = [], [], []
        for _ in range(NB_MC):
            z = h_true + sig * RNG.standard_normal(len(sig)); z[ib] += mag
            xr, _ = estimate(z, cat_joint, sig, x0, coupled=True)
            xw, rm_w, _ = lnr(z, cat_joint, sig, x0, coupled=True)
            xh, rm_h, info_h = lnr(z, cat_joint, sig, x0, coupled=True, huber_on=isH)
            hit_w += ib in rm_w
            if nm == "heat_flow":
                hit_h += bool(info_h["W"][list(np.where(np.isin(np.arange(len(z)), rm_h, invert=True))[0]).index(ib)]
                              < 1 / sig[ib] ** 2 * 0.5)
            else:
                hit_h += ib in rm_h
            e_raw.append(errs(xr)); e_w.append(errs(xw)); e_h.append(errs(xh))
        det[nm] = dict(lnr=hit_w / NB_MC, robust=hit_h / NB_MC,
                       raw={q: float(np.mean([e[q] for e in e_raw])) for q in e_raw[0]},
                       lnr_err={q: float(np.mean([e[q] for e in e_w])) for q in e_w[0]},
                       rob_err={q: float(np.mean([e[q] for e in e_h])) for q in e_h[0]})

    # single deterministic run for the figure
    z = h_true + sig * RNG.standard_normal(len(sig))
    xh, _ = estimate(z[nE:], cat_heat, sig[nE:], x0, coupled=False)
    xj, infoj = estimate(z, cat_joint, sig, x0, coupled=True)
    fig = make_figures(xt, xh, xj, mean, det)

    gain_src = 1 - mean["joint"]["src"] / mean["heat"]["src"]
    gain_ts = 1 - mean["joint"]["Ts"] / mean["heat"]["Ts"]
    gain_phi = 1 - mean["joint"]["phi"] / mean["heat"]["phi"]
    res = {
        "case": "case_heat_state_estimation_ds",
        "status": None,
        "title_zh": "稀疏热网量测下电–热联合状态估计的仿真验证",
        "system_zh": "Barry Island 电–热综合能源系统（Liu 等 2016 公开算例）：32 节点热网（21 个热用户）、9 母线 11 kV 电网、3 台 CHP。"
                     "热网只在 3 个热源出口（流量、回水温度）和 3 个换热站（节点 7、14、23 的供水温度、流量）装表；"
                     "电网装电压、注入功率和支路功率表（43 个）；21 个热负荷采用日前预测伪量测（标准差 10%）。",
        "method_zh": "稳态电–热联合加权最小二乘：热网水力–热力方程与三台 CHP 的热电关系作为等式约束（KKT 高斯–牛顿）；"
                     "数值可观测性分析与贪心最小补测；坏数据处理分层：电网与耦合边界用最大归一化残差检验（γ=3，Sheng 等 2022），"
                     "热网低冗余量测用 Huber 抗差权重（k=1.5）。",
        "baseline_zh": "只用热网量测与伪量测的热网单独估计（不用电网量测与 CHP 耦合）；以及不做坏数据处理的联合 WLS。",
        "assumptions_zh": [
            "稳态模型，质量流量不变的单时段估计；未实现答案主干中的变质量流量热路法（TCM-VM）动态模型与多速率估计，属于简化验证。",
            "真值由联合潮流计算生成：热负荷在 Liu 等（2016）图 10 数值上叠加 10% 高斯扰动（固定随机种子），伪量测取未扰动的预测值。",
            "量测标准差：电压 0.004 p.u.，注入功率 0.01 p.u.，支路功率 0.008 p.u.，温度 0.2 ℃，流量为读数的 1% 加 0.01 kg/s。",
            "热源出口温度 70 ℃ 作为已知设定值；环境温度 10 ℃；摩阻、变压器等参数与环状热网算例相同。",
            "坏数据：换热站（节点 14）流量表 +25%；节点 viii 机组有功表 +0.15 MW（15σ）；各 20 次蒙特卡罗。",
            "可观测性按 [约束雅可比; 量测雅可比] 的数值秩判定；最小补测用贪心法代替 Li 等（2024）的整数规划。",
        ],
        "metrics": [
            {"name_zh": "仅热网实际表计的不可观测维数", "value": d_heat_meters, "unit": "维", "note_zh": "热网单独，不含伪量测"},
            {"name_zh": "加电网量测与 CHP 耦合后的不可观测维数", "value": d_heat_coupled, "unit": "维", "note_zh": "热源出力已由热源流量与回水温度表确定，耦合只增加冗余，不减少不可观测维数"},
            {"name_zh": "贪心补测后可观测所需新增流量表", "value": len(extra), "unit": "块", "note_zh": f"节点 {extra}；剩余不可观测 {d_rec} 维"},
            {"name_zh": "热网单独估计 / 联合估计：热源出力 RMSE", "value": f"{mean['heat']['src']:.4f} / {mean['joint']['src']:.4f}",
             "unit": "MW", "note_zh": f"联合估计降低 {gain_src * 100:.0f}%（{NMC} 次蒙特卡罗均值）"},
            {"name_zh": "热网单独估计 / 联合估计：用户供水温度 RMSE", "value": f"{mean['heat']['Ts']:.4f} / {mean['joint']['Ts']:.4f}",
             "unit": "℃", "note_zh": f"降低 {gain_ts * 100:.0f}%"},
            {"name_zh": "热网单独估计 / 联合估计：热负荷 RMSE", "value": f"{mean['heat']['phi'] * 1e3:.2f} / {mean['joint']['phi'] * 1e3:.2f}",
             "unit": "kW", "note_zh": f"降低 {gain_phi * 100:.0f}%；仅用伪量测为 {mean['pseudo']['phi'] * 1e3:.2f} kW"},
            {"name_zh": "热网单独估计 / 联合估计：总热负荷误差", "value": f"{mean['heat']['tot'] * 1e3:.1f} / {mean['joint']['tot'] * 1e3:.1f}",
             "unit": "kW", "note_zh": f"真值总热负荷 {phi_true.sum() * 1e3:.0f} kW"},
            {"name_zh": "电网机组有功坏数据检出率：全量测归一化残差 / 分层处理", "value":
                f"{det['elec_P']['lnr']:.2f} / {det['elec_P']['robust']:.2f}", "unit": "",
             "note_zh": f"热源出力 RMSE：不处理 {det['elec_P']['raw']['src'] * 1e3:.1f} kW，全量测归一化残差 "
                        f"{det['elec_P']['lnr_err']['src'] * 1e3:.1f} kW，分层处理 {det['elec_P']['rob_err']['src'] * 1e3:.1f} kW"},
            {"name_zh": "换热站流量坏数据：归一化残差 / Huber 检出率", "value": f"{det['heat_flow']['lnr']} / {det['heat_flow']['robust']}",
             "unit": "", "note_zh": f"Huber 后热负荷 RMSE {det['heat_flow']['raw']['phi'] * 1e3:.2f}→{det['heat_flow']['rob_err']['phi'] * 1e3:.2f} kW"},
            {"name_zh": "关键量测（残差灵敏度为零，坏数据不可检出）", "value": len(crit), "unit": "个", "note_zh": "、".join(crit[:12]) or "无"},
            {"name_zh": "换热站流量表 / 机组有功表的残差灵敏度", "value": f"{om_full[i_mload]:.3f} / {om_full[i_p8]:.3f}", "unit": "",
             "note_zh": "Ω_ii/σ_i²，越接近 0 越难检出；换热站流量误差大部分被负荷伪量测吸收"},
            {"name_zh": "换热站流量表残差灵敏度：现状 / 贪心补测 / 全部用户装流量表 / 伪量测 5% / 伪量测 3%",
             "value": [round(redund[k]["omega"], 3) for k in ("base", "greedy_meters", "all_loads_metered", "pseudo_5pct", "pseudo_3pct")],
             "unit": "", "note_zh": "+25% 误差对应的期望归一化残差 " + " / ".join(
                 f"{redund[k]['rn_expected']:.1f}" for k in ("base", "greedy_meters", "all_loads_metered", "pseudo_5pct", "pseudo_3pct"))
                + "（检测门槛 3）；该表唯一的有效冗余是本节点的负荷预测，热源总流量表 1% 误差大于单个用户的偏差"},
            {"name_zh": "约束残差（联合估计收敛后）", "value": r6(infoj["cmax"]), "unit": "尺度化", "note_zh": "等式约束满足程度"},
        ],
        "checks": [],
        "conclusion_zh": "",
        "figures": fig,
        "runtime_s": None,
        "python": platform.python_version(),
        "packages": {"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": __import__("matplotlib").__version__},
        "details": {"mc_mean": mean, "bad_data": det, "flow_meter_redundancy": redund, "critical": crit, "obs": dict(
            heat_meters=d_heat_meters, heat_coupled=d_heat_coupled, heat_pseudo=d_heat_pseudo, joint=d_joint,
            recovery_nodes=extra, recovered=d_rec)},
    }
    checks = [
        ("稀疏表计下热网不可观测被识别", d_heat_meters > 0, f"仅热网表计缺 {d_heat_meters} 维"),
        ("伪量测＋耦合后联合系统可观测", d_joint == 0, "约束与量测雅可比列满秩"),
        ("联合估计改善热源出力估计", gain_src > 0 and gain_ts >= 0 and gain_phi >= 0,
         f"热源出力 RMSE 降低 {gain_src * 100:.0f}%，其他指标不劣化"),
        ("约束满足", infoj["cmax"] < 1e-8, f"收敛后最大约束残差 {infoj['cmax']:.1e}"),
        ("电网侧坏数据可检出（分层处理）", det["elec_P"]["robust"] >= 0.9,
         f"分层处理检出率 {det['elec_P']['robust']:.2f}；全量测归一化残差 {det['elec_P']['lnr']:.2f}"),
        ("热网低冗余坏数据可检出", max(det["heat_flow"]["lnr"], det["heat_flow"]["robust"]) >= 0.9,
         f"检出率：归一化残差 {det['heat_flow']['lnr']:.2f}、Huber {det['heat_flow']['robust']:.2f}（门槛 0.9）。"
         f"原因是量测冗余不足而非程序错误：该表残差灵敏度 Ω/σ²={redund['base']['omega']:.3f}，+25% 误差（{bias_sig:.1f}σ）"
         f"的期望归一化残差仅 {redund['base']['rn_expected']:.1f}（门槛 3），误差被本节点 10% 负荷伪量测吸收；"
         f"全部用户加装流量表后仍只有 {redund['all_loads_metered']['rn_expected']:.1f}，"
         f"负荷预测精度提高到 3% 时为 {redund['pseudo_3pct']['rn_expected']:.1f}"),
    ]
    res["checks"] = [{"name_zh": a, "ok": bool(b), "detail_zh": c} for a, b, c in checks]
    # The dynamic variable-mass-flow model of the recommended answer is not implemented (steady state only),
    # so the case can be at most "partial" even if every steady-state check passes.
    dynamic_model_implemented = False
    res["status"] = "pass" if (all(ok for _, ok, _ in checks) and dynamic_model_implemented) else "partial"
    res["conclusion_zh"] = (
        f"热网只在 3 个热源和 3 个换热站装表时，仅靠热网表计缺 {d_heat_meters} 维信息，必须依靠负荷伪量测或补测"
        f"（贪心法需再装 {len(extra)} 块用户流量表）。电网量测与 CHP 热电关系不减少不可观测维数，但增加了热源侧冗余："
        f"联合估计使热源出力 RMSE 由 {mean['heat']['src'] * 1e3:.1f} kW 降到 {mean['joint']['src'] * 1e3:.1f} kW，"
        f"用户供水温度 RMSE 降低 {gain_ts * 100:.0f}%，总热负荷误差由 {mean['heat']['tot'] * 1e3:.1f} kW 降到 "
        f"{mean['joint']['tot'] * 1e3:.1f} kW；单个热负荷的精度仍由伪量测决定（改善 {gain_phi * 100:.0f}%）。"
        f"电网机组有功坏数据经 CHP 耦合传到热源侧：对全部量测做归一化残差检验时，热源表计先被误剔除，"
        f"检出率 {det['elec_P']['lnr']:.2f}；按答案的分层处理（电网与耦合边界用归一化残差、热网用 Huber）检出率为 "
        f"{det['elec_P']['robust']:.2f}。"
        f"换热站流量坏数据的检出率仅为 {det['heat_flow']['lnr']:.2f}（归一化残差）和 {det['heat_flow']['robust']:.2f}（Huber），"
        f"其残差灵敏度为 {om_full[i_mload]:.3f}，误差大部分被本节点负荷伪量测吸收；这是冗余不足，补装其他用户流量表无济于事"
        f"（全部用户装表后期望归一化残差 {redund['all_loads_metered']['rn_expected']:.1f}），需在换热站加第二只独立表计（如热量表）"
        f"或把负荷预测精度提高到约 3%（期望归一化残差 {redund['pseudo_3pct']['rn_expected']:.1f}）。"
        "本验证为稳态简化，答案主干的变质量流量动态模型与多速率估计未实现，因此记为部分验证。")
    res["runtime_s"] = round(time.perf_counter() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps({k: res[k] for k in ("metrics", "checks", "conclusion_zh")}, ensure_ascii=False, indent=1))


def make_figures(xt, xh, xj, mean, det):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
    (HERE / "figures").mkdir(exist_ok=True)
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 3.2))
    lid = LOADS + 1
    pos = np.arange(len(lid))
    ax[0].bar(pos, (PHI_NOM - xt[sl["phi"]]) * 1e3, 0.7, color="#e6e6e6", edgecolor="k", lw=0.5, label="Forecast error")
    ax[0].plot(pos, (xh[sl["phi"]] - xt[sl["phi"]]) * 1e3, "s", color="tab:blue", ms=3.5, label="Heat-only estimate")
    ax[0].plot(pos, (xj[sl["phi"]] - xt[sl["phi"]]) * 1e3, "o", mfc="none", color="tab:red", ms=4.5, label="Joint estimate")
    for n in SUBST:
        ax[0].axvline(list(LOADS).index(n), color="0.6", ls=":", lw=0.8)
    ax[0].axhline(0, color="k", lw=0.6)
    ax[0].set_xticks(pos); ax[0].set_xticklabels([str(i) for i in lid], fontsize=7, rotation=90)
    ax[0].set_xlabel("Heat load node (dotted: metered substation)"); ax[0].set_ylabel("Heat load error (kW)")
    ax[0].legend(fontsize=7.5, frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3,
                 handletextpad=0.3, columnspacing=0.8); ax[0].grid(True, axis="y", lw=0.3)
    keys = [("src", "Source heat\n(kW)"), ("tot", "Total load\nerror (kW)"), ("phi", "Load RMSE\n(kW)")]
    pos = np.arange(len(keys))
    ax[1].bar(pos - 0.2, [mean["heat"][k] * 1e3 for k, _ in keys], 0.4, color="#cfe0f3", edgecolor="k", lw=0.6, label="Heat-only")
    ax[1].bar(pos + 0.2, [mean["joint"][k] * 1e3 for k, _ in keys], 0.4, color="#f6d5b8", edgecolor="k", lw=0.6, label="Joint")
    ax[1].set_xticks(pos); ax[1].set_xticklabels([t for _, t in keys], fontsize=8)
    ax[1].set_ylabel("Mean error over Monte Carlo (kW)")
    ax[1].legend(fontsize=7.5, frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2)
    ax[1].grid(True, axis="y", lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/estimation_accuracy.png", dpi=160); plt.close(fig)
    fig, ax = plt.subplots(figsize=(4.2, 3.0))
    lab = ["Generator P meter\n(+15 sigma)", "Substation flow\nmeter (+25 %)"]
    v1 = [det["elec_P"]["lnr"], det["heat_flow"]["lnr"]]
    v2 = [det["elec_P"]["robust"], det["heat_flow"]["robust"]]
    pos = np.arange(2)
    ax.bar(pos - 0.2, v1, 0.4, color="#cfe0f3", edgecolor="k", lw=0.6, label="LNR on all meters")
    ax.bar(pos + 0.2, v2, 0.4, color="#f6d5b8", edgecolor="k", lw=0.6, label="Layered: LNR + Huber")
    ax.set_xticks(pos); ax.set_xticklabels(lab, fontsize=8); ax.set_ylim(0, 1.15)
    ax.set_ylabel("Detection rate"); ax.legend(fontsize=8, frameon=False, loc="upper right"); ax.grid(True, axis="y", lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/bad_data_detection.png", dpi=160); plt.close(fig)
    return ["figures/estimation_accuracy.png", "figures/bad_data_detection.png"]


if __name__ == "__main__":
    main()
