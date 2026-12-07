"""Unified electricity-gas-heat steady-state energy flow with a PEM electrolyser as a three-port coupling element.

Recommended method of the case (matrix-style unified Newton, Wu et al. 2025; PEM constitutive law and boundary
rules, Nguyen et al. 2025; node gas quality / constant-energy loads, Cheli et al. 2021):
  * electric AC power flow (polar), gas network with node H2 fraction, signed pipe flows, constant-energy loads
    Q_i = E_i / HHV_i, heat network with supply/return temperatures and node mixing, PEM equations
      eta*P_el = HHV_mass*q_H2 + Q_rec,  Q_rec = eta_h*eta*P_el,  eta_h = f(P_el)  (efficiency curve),
      heat port Q_rec = cp*m_h*(T_s - T_r),
    all solved in one Newton iteration with an exact (complex-step) Jacobian, checked against central differences,
    with row/column scaling.
  * boundary-condition audit: equation count, unknown count and numerical rank of the full Jacobian for six PEM
    boundary configurations.
  * per-node 15 % H2 limit handled as an inequality in an outer loop (curtail P_el), not as extra equations.
Independent cross-check: decomposed solver (backward/forward sweep, nodal gas formulation with quality updated
outside the hydraulic solve via scipy hybr, Liu-type hydraulic/thermal decomposition for the heat network).
Baseline: conventional fixed-volume loads with a uniform natural-gas heating value.
Synthetic park system; every parameter is an assumption listed in results.json.
"""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
from scipy.optimize import brentq, root
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
T0 = time.time()
np.random.seed(0)

# ---------------- physical constants and gas properties ----------------
RU = 8.314462
T_GAS = 288.15
P_ATM = 101325.0
P_STD, T_STD = 101325.0, 273.15
V_STD = RU * T_STD / P_STD                     # m3/mol (0 C, 101.325 kPa, ideal)
ROUGH = 0.05e-3
# CH4, C2H6, C3H8, N2, CO2, H2
MW = np.array([16.043, 30.070, 44.097, 28.014, 44.010, 2.016]) * 1e-3
HHV_MOL = np.array([890.63, 1560.69, 2219.17, 0.0, 0.0, 285.83]) * 1e3   # J/mol, 25 C reference
MU = np.array([1.10, 0.92, 0.80, 1.76, 1.47, 0.88]) * 1e-5
BVIR = np.array([-43.0, -185.0, -390.0, -5.0, -125.0, 14.5]) * 1e-6   # m3/mol, second virial coeff. near 288 K
X_NG = np.array([0.920, 0.040, 0.010, 0.020, 0.010, 0.0])
X_H2 = np.array([0, 0, 0, 0, 0, 1.0])
HHV_NG_V = float(X_NG @ HHV_MOL) / V_STD       # J/m3
HHV_H2_V = HHV_MOL[5] / V_STD
HHV_H2_MASS = HHV_MOL[5] / MW[5]               # J/kg
RHO_H2_STD = MW[5] / V_STD                     # kg/m3
BMAT = 0.5 * (BVIR[:, None] + BVIR[None, :])
SQM = np.sqrt(MW)


def gas_props(y):
    """Mixture properties for NG + y H2 (y may be complex for complex-step differentiation)."""
    x = (1 - y)[..., None] * X_NG + y[..., None] * X_H2
    M = x @ MW
    mu = (x * MU * SQM).sum(-1) / (x * SQM).sum(-1)
    hhv_v = (x @ HHV_MOL) / V_STD
    B = np.einsum("...i,ij,...j->...", x, BMAT, x)
    return M, mu, hhv_v, B


def cabs(z):
    """Absolute value that is analytic for complex-step use (branch chosen by real part)."""
    return np.where(np.real(z) >= 0, z, -z)


# ---------------- electric feeder (10 kV, 1 MVA base) ----------------
NB = 9
LINES = [(0, 1, 1.0), (1, 2, 0.8), (2, 3, 0.6), (3, 4, 0.5), (1, 5, 0.7), (5, 6, 0.6), (6, 7, 0.5), (7, 8, 0.4)]
Z_KM = (0.161 + 0.110j)
ZB = 10.0 ** 2 / 1.0
S_BASE = 1e6
LOAD_E = {2: 0.40, 3: 0.30, 4: 0.35, 5: 0.25, 7: 0.30}    # MW, pf 0.95
PF_LOAD = 0.95
PV_BUS, PEM_BUS, PUMP_BUS = 6, 8, 3
PV_EXPORT = 2.0e6                       # PV output exported to the feeder besides the curtailed part (W)
PF_PEM, PF_PUMP = 0.99, 0.90
Y = np.zeros((NB, NB), complex)
for a, b, L in LINES:
    yl = 1 / (Z_KM * L / ZB)
    Y[a, a] += yl; Y[b, b] += yl; Y[a, b] -= yl; Y[b, a] -= yl
GY, BY = Y.real, Y.imag

# ---------------- gas network (25 nodes, 26 pipes, 2 loops) ----------------
NG = 25
GPIPES = [(0, 1, 500, 0.125), (1, 2, 400, 0.10), (2, 3, 450, 0.10), (3, 4, 400, 0.08), (4, 5, 350, 0.08),
          (5, 6, 400, 0.065), (6, 7, 450, 0.065), (7, 2, 500, 0.08), (1, 8, 600, 0.10), (8, 9, 400, 0.08),
          (9, 10, 450, 0.065), (10, 11, 400, 0.065), (11, 12, 350, 0.065), (12, 13, 400, 0.05), (13, 9, 500, 0.065),
          (3, 14, 300, 0.05), (4, 15, 250, 0.05), (5, 16, 300, 0.04), (6, 17, 250, 0.04), (7, 18, 300, 0.05),
          (10, 19, 250, 0.04), (11, 20, 300, 0.05), (12, 21, 250, 0.04), (13, 22, 300, 0.04),
          (8, 23, 200, 0.065), (23, 24, 250, 0.05)]
GF = np.array([p[0] for p in GPIPES]); GT = np.array([p[1] for p in GPIPES])
GL = np.array([p[2] for p in GPIPES], float); GD = np.array([p[3] for p in GPIPES])
NGP = len(GPIPES)
P_GATE = 0.40e6 + P_ATM
P_MIN = 0.20e6 + P_ATM
H2_LIMIT = 0.15
GUSERS = {14: ("canteen", 0.90), 15: ("boiler2", 4.80), 16: ("building", 0.70), 17: ("building", 0.60),
          18: ("canteen", 1.00), 19: ("building", 0.60), 20: ("canteen", 0.80), 21: ("building", 0.60),
          22: ("building", 0.70), 12: ("building", 0.50), 5: ("building", 0.60)}
E_FIX = np.zeros(NG)
for k, (_, v) in GUSERS.items():
    E_FIX[k] = v * 1e6
BOILER1_NODE = 24          # gas node feeding boiler 1 (heat network slack source)
H2_NODE = 8                # PEM hydrogen injection node
ETA_BOILER = 0.92
USER_NODES = sorted(list(GUSERS) + [BOILER1_NODE])
A_G = np.zeros((NG, NGP))
A_G[GT, np.arange(NGP)] = 1; A_G[GF, np.arange(NGP)] = -1

# ---------------- heat network (15 nodes radial, low-temperature) ----------------
NH = 15
HPIPES = [(0, 1, 300, 0.20), (1, 2, 250, 0.15), (2, 3, 200, 0.125), (3, 4, 200, 0.10), (1, 5, 300, 0.15),
          (5, 6, 250, 0.125), (6, 7, 200, 0.10), (2, 8, 180, 0.08), (5, 9, 200, 0.08), (6, 10, 250, 0.10),
          (10, 11, 200, 0.08), (3, 12, 150, 0.065), (7, 13, 180, 0.065), (4, 14, 150, 0.065)]
HF = np.array([p[0] for p in HPIPES]); HT = np.array([p[1] for p in HPIPES])
HL = np.array([p[2] for p in HPIPES], float)
NHP = len(HPIPES)
HLOADS = {4: 300e3, 8: 250e3, 9: 350e3, 11: 150e3, 12: 200e3, 13: 300e3, 14: 250e3, 7: 200e3, 3: 150e3}
LN = np.array(sorted(HLOADS)); LPHI = np.array([HLOADS[k] for k in LN])
NL = len(LN)
PEM_HNODE = 10
CP = 4182.0
T_SRC = 75.0        # boiler supply temperature (C)
T_PEM_S = 65.0      # PEM heat-exchanger supply temperature (C)
T_OUT = 40.0        # load outlet temperature (C)
T_AMB = 5.0
LAMBDA = 0.25       # W/(m K) pipe heat-loss coefficient
DP_PUMP, ETA_PUMP, RHO_W = 3.0e5, 0.70, 975.0
A_H = np.zeros((NH, NHP))
A_H[HT, np.arange(NHP)] = 1; A_H[HF, np.arange(NHP)] = -1

# ---------------- PEM electrolyser ----------------
P_RATED = 1.0e6
ETA_TOT = 0.92      # eta in Nguyen et al. (2025): share of electricity ending as H2 HHV + recoverable heat


def eta_h2_curve(P):
    """Assumed HHV hydrogen efficiency vs load (higher at part load)."""
    return 0.78 - 0.08 * P / P_RATED


def eta_h_curve(P):
    """Recoverable-heat share eta_h implied by the efficiency curve: eta_h = 1 - eta_H2/eta."""
    return 1 - eta_h2_curve(P) / ETA_TOT


# ---------------- unknown vector layout ----------------
SL = {}
_o = 0
for name, n in [("th", NB - 1), ("V", NB - 1), ("p", NG - 1), ("y", NG - 1), ("q", NGP), ("m", NHP),
                ("mq", NL), ("mh", 1), ("Ts", NH - 1), ("Tr", NH), ("P", 1), ("qh", 1), ("Qr", 1), ("eh", 1)]:
    SL[name] = slice(_o, _o + n); _o += n
NX = _o
XSCALE = np.ones(NX)
for name, s in [("th", 0.05), ("V", 0.05), ("p", 1e5), ("y", 0.1), ("q", 0.05), ("m", 5.0), ("mq", 2.0),
                ("mh", 1.0), ("Ts", 50.0), ("Tr", 50.0), ("P", 1e6), ("qh", 5e-3), ("Qr", 1e5), ("eh", 0.2)]:
    XSCALE[SL[name]] = s


def unpack(x):
    d = {k: x[s] for k, s in SL.items()}
    th = np.concatenate([[0.0], d["th"]]); V = np.concatenate([[1.0], d["V"]])
    p = np.concatenate([[P_GATE], d["p"]]); y = np.concatenate([[0.0], d["y"]])
    Ts = np.concatenate([[T_SRC], d["Ts"]])
    return d, th, V, p, y, Ts


def gas_pipe_coef(y_up, p_a, p_b, q):
    """C such that p_a^2 - p_b^2 = C q|q| (q standard m3/s); Darcy-Swamee-Jain, virial Z at mean pressure."""
    M, mu, _, B = gas_props(y_up)
    pm = 2.0 / 3.0 * (p_a + p_b - p_a * p_b / (p_a + p_b))
    Z = 1 + B * pm / (RU * T_GAS)
    m = cabs(q) / V_STD * M                              # kg/s
    re = 4 * m / (np.pi * GD * mu)
    re = np.where(np.real(re) < 2000.0, 2000.0 + 0 * re, re)
    f = 0.25 / np.log10(ROUGH / (3.7 * GD) + 5.74 / re ** 0.9) ** 2
    return 16 * f * GL * Z * RU * T_GAS * M / (np.pi ** 2 * GD ** 5 * V_STD ** 2)


def residual(x, cfg):
    """Full residual F(x). cfg: dict(P_set, q_set, Q_set, eqs=list of PEM boundary eqs, load, props)."""
    d, th, V, p, y, Ts = unpack(x)
    P_el, qh, Qr, eh = d["P"][0], d["qh"][0], d["Qr"][0], d["eh"][0]
    m, mq, mh, Tr = d["m"], d["mq"], d["mh"][0], d["Tr"]
    # ---- heat network ----
    up = np.where(np.real(m) >= 0, HF, HT); dn = np.where(np.real(m) >= 0, HT, HF)
    am = cabs(m)
    dec = np.exp(-LAMBDA * HL / (CP * am))
    Tsup_end = T_AMB + (Ts[up] - T_AMB) * dec
    Tret_end = T_AMB + (Tr[dn] - T_AMB) * dec
    mq_full = np.zeros(NH, dtype=x.dtype); mq_full[LN] = mq
    mh_full = np.zeros(NH, dtype=x.dtype); mh_full[PEM_HNODE] = mh
    r_cont = (A_H @ m + mh_full - mq_full)[1:] / 2.0
    r_load = (mq * CP * (Ts[LN] - T_OUT) - LPHI) / 1e5
    r_port = (mh * CP * (T_PEM_S - Tr[PEM_HNODE]) - Qr) / 1e5
    inflow_s = np.zeros(NH, dtype=x.dtype); heat_s = np.zeros(NH, dtype=x.dtype)
    np.add.at(inflow_s, dn, am); np.add.at(heat_s, dn, am * Tsup_end)
    inflow_s = inflow_s + mh_full; heat_s = heat_s + mh_full * T_PEM_S
    r_smix = (heat_s - Ts * inflow_s)[1:] / 100.0
    inflow_r = np.zeros(NH, dtype=x.dtype); heat_r = np.zeros(NH, dtype=x.dtype)
    np.add.at(inflow_r, up, am); np.add.at(heat_r, up, am * Tret_end)
    inflow_r = inflow_r + mq_full; heat_r = heat_r + mq_full * T_OUT
    r_rmix = (heat_r - Tr * inflow_r) / 100.0
    m_root = -(A_H @ m)[0]
    phi0 = CP * m_root * (T_SRC - Tr[0])
    # ---- gas network ----
    E = E_FIX.astype(x.dtype).copy(); E[BOILER1_NODE] = phi0 / ETA_BOILER
    q = d["q"]
    yup = np.where(np.real(q) >= 0, y[GF], y[GT])
    y_for_props = yup if cfg.get("props", "tracked") == "tracked" else 0 * yup
    _, _, hhv_node, _ = gas_props(y)
    if cfg.get("load", "energy") == "energy":
        D = E / hhv_node
    else:
        D = E / HHV_NG_V
    inj = np.zeros(NG, dtype=x.dtype); inj[H2_NODE] = qh / RHO_H2_STD
    r_vol = (A_G @ q + inj - D)[1:] / 0.01
    hflow = q * yup
    r_h2 = (A_G @ hflow + inj - y * D)[1:] / 0.001
    C = gas_pipe_coef(y_for_props, p[GF], p[GT], q)
    r_pipe = (p[GF] ** 2 - p[GT] ** 2 - C * q * cabs(q)) / (P_GATE ** 2) * 100
    # ---- electric network ----
    dth = th[:, None] - th[None, :]
    Pc = V * ((GY * np.cos(dth) + BY * np.sin(dth)) @ V)
    Qc = V * ((GY * np.sin(dth) - BY * np.cos(dth)) @ V)
    Pinj = np.zeros(NB, dtype=x.dtype); Qinj = np.zeros(NB, dtype=x.dtype)
    tanl = np.tan(np.arccos(PF_LOAD))
    for b, v in LOAD_E.items():
        Pinj[b] -= v; Qinj[b] -= v * tanl
    Pinj[PV_BUS] += (PV_EXPORT + cfg["P_avail"]) / S_BASE
    Pinj[PEM_BUS] -= P_el / S_BASE; Qinj[PEM_BUS] -= P_el / S_BASE * np.tan(np.arccos(PF_PEM))
    P_pump = m_root * DP_PUMP / (RHO_W * ETA_PUMP)
    Pinj[PUMP_BUS] -= P_pump / S_BASE; Qinj[PUMP_BUS] -= P_pump / S_BASE * np.tan(np.arccos(PF_PUMP))
    r_P = (Pinj - Pc)[1:]; r_Q = (Qinj - Qc)[1:]
    # ---- PEM ----
    pem = {"energy": (ETA_TOT * P_el - HHV_H2_MASS * qh - Qr) / 1e5,
           "qrel": (Qr - eh * ETA_TOT * P_el) / 1e5,
           "curve": (eh - eta_h_curve(P_el)) * 10,
           "fixP": (P_el - cfg.get("P_set", 0.0)) / 1e5,
           "fixq": (qh - cfg.get("q_set", 0.0)) / 5e-4,
           "fixQ": (Qr - cfg.get("Q_set", 0.0)) / 1e5}
    r_pem = np.array([pem[k] for k in cfg["eqs"]], dtype=x.dtype)
    return np.concatenate([r_P, r_Q, r_vol, r_h2, r_pipe, r_cont, r_load, [r_port], r_smix, r_rmix, r_pem])


def jac_cs(x, cfg):
    """Exact Jacobian by complex-step differentiation."""
    f0 = residual(x, cfg)
    J = np.zeros((len(f0), NX))
    xc = x.astype(complex)
    for j in range(NX):
        h = 1e-30 * XSCALE[j]
        xc[j] += 1j * h
        J[:, j] = residual(xc, cfg).imag / h
        xc[j] -= 1j * h
    return f0.real, J


def jac_fd(x, cfg):
    f0 = residual(x, cfg)
    J = np.zeros((len(f0), NX))
    for j in range(NX):
        h = 1e-6 * XSCALE[j]
        xp = x.copy(); xp[j] += h; xm = x.copy(); xm[j] -= h
        J[:, j] = (residual(xp, cfg) - residual(xm, cfg)) / (2 * h)
    return J


def initial_guess(P_el):
    x = np.zeros(NX)
    x[SL["V"]] = 1.0
    x[SL["p"]] = P_GATE - 20e3
    x[SL["y"]] = 0.02
    Dg = E_FIX / HHV_NG_V; Dg[BOILER1_NODE] = 2.5e6 / HHV_NG_V
    rhs = Dg.copy(); rhs[0] = -Dg.sum()
    x[SL["q"]] = np.linalg.lstsq(A_G, rhs, rcond=None)[0]
    mq = LPHI / (CP * 30.0)
    dh = np.zeros(NH); dh[LN] = mq; dh[0] = -mq.sum()
    x[SL["m"]] = np.linalg.lstsq(A_H, dh, rcond=None)[0]
    x[SL["mq"]] = mq
    eh = eta_h_curve(P_el)
    Qr = eh * ETA_TOT * P_el
    x[SL["mh"]] = Qr / (CP * 25.0)
    x[SL["Ts"]] = 70.0; x[SL["Tr"]] = 40.0
    x[SL["P"]] = P_el; x[SL["qh"]] = (1 - eh) * ETA_TOT * P_el / HHV_H2_MASS
    x[SL["Qr"]] = Qr; x[SL["eh"]] = eh
    return x


def newton(cfg, x0, tol=1e-10, itmax=40, scale=True):
    """Unified Newton with complex-step Jacobian, column scaling (XSCALE) and row equilibration, backtracking."""
    x = x0.copy()
    hist = []
    conds = None
    for it in range(itmax + 1):
        F, J = jac_cs(x, cfg)
        nrm = float(np.max(np.abs(F)))
        hist.append(nrm)
        if nrm < tol:
            return x, hist, True, conds
        if scale:
            Js = J * XSCALE[None, :]
            rs = 1.0 / np.maximum(np.abs(Js).max(1), 1e-300)
            Js = Js * rs[:, None]
            if conds is None:
                conds = (float(np.linalg.cond(J)), float(np.linalg.cond(Js)))
            dx = -np.linalg.solve(Js, rs * F) * XSCALE
        else:
            dx = -np.linalg.solve(J, F)
        lam = 1.0
        for _ in range(30):
            xn = x + lam * dx
            if np.all(np.isfinite(residual(xn, cfg))) and np.max(np.abs(residual(xn, cfg))) < (1 - 1e-4 * lam) * nrm:
                break
            lam *= 0.5
        x = xn
    return x, hist, False, conds


def base_cfg(P_avail, P_set, **kw):
    c = dict(P_avail=P_avail, P_set=P_set, eqs=["energy", "qrel", "curve", "fixP"], load="energy", props="tracked")
    c.update(kw)
    return c


def post(x, cfg):
    """Derived quantities and conservation residuals of a solved state."""
    d, th, V, p, y, Ts = unpack(x)
    m, mq, mh, Tr = d["m"], d["mq"], d["mh"][0], d["Tr"]
    P_el, qh, Qr, eh = d["P"][0], d["qh"][0], d["Qr"][0], d["eh"][0]
    m_root = -(A_H @ m)[0]
    phi0 = CP * m_root * (T_SRC - Tr[0])
    E = E_FIX.copy(); E[BOILER1_NODE] = phi0 / ETA_BOILER
    _, _, hhv, _ = gas_props(y)
    D = E / hhv if cfg.get("load", "energy") == "energy" else E / HHV_NG_V
    q = d["q"]
    gate = -(A_G @ q)[0]
    inj = qh / RHO_H2_STD
    # heat-network losses
    up = np.where(m >= 0, HF, HT); dn = np.where(m >= 0, HT, HF)
    dec = np.exp(-LAMBDA * HL / (CP * np.abs(m)))
    loss_s = CP * np.abs(m) * (Ts[up] - (T_AMB + (Ts[up] - T_AMB) * dec))
    loss_r = CP * np.abs(m) * (Tr[dn] - (T_AMB + (Tr[dn] - T_AMB) * dec))
    heat_bal = phi0 + Qr - (LPHI.sum() + loss_s.sum() + loss_r.sum())
    # electric balance
    Vc = V * np.exp(1j * th)
    S = Vc * np.conj(Y @ Vc)
    loss_e = sum(abs((Vc[a] - Vc[b]) / (Z_KM * L / ZB)) ** 2 * (Z_KM * L / ZB).real for a, b, L in LINES) * S_BASE
    P_pump = m_root * DP_PUMP / (RHO_W * ETA_PUMP)
    P_slack = S[0].real * S_BASE
    e_bal = P_slack + PV_EXPORT + cfg["P_avail"] - (sum(LOAD_E.values()) * 1e6 + P_el + P_pump + loss_e)
    return dict(p=p, y=y, hhv=hhv, D=D, E=E, q=q, gate=gate, inj=inj, phi0=phi0, m=m, mh=mh, Ts=Ts, Tr=Tr,
                P_el=P_el, qh=qh, Qr=Qr, eh=eh, V=V, th=th, m_root=m_root, P_pump=P_pump, P_slack=P_slack,
                vol_bal=gate + inj - D.sum(), h2_bal=inj - float(y @ D),
                energy_gas=gate * HHV_NG_V + inj * HHV_H2_V - float(D @ hhv),
                pem_bal=ETA_TOT * P_el - HHV_H2_MASS * qh - Qr, heat_bal=heat_bal, e_bal=e_bal,
                loss_heat=loss_s.sum() + loss_r.sum(), loss_e=loss_e)


# ---------------- independent decomposed solver (cross-check) ----------------
def bfs_power_flow(P_el, P_pump, P_avail, tol=1e-12):
    """Backward/forward sweep on the radial feeder."""
    tanl = np.tan(np.arccos(PF_LOAD))
    S = np.zeros(NB, complex)
    for b, v in LOAD_E.items():
        S[b] += v * (1 + 1j * tanl)
    S[PV_BUS] -= (PV_EXPORT + P_avail) / S_BASE
    S[PEM_BUS] += P_el / S_BASE * (1 + 1j * np.tan(np.arccos(PF_PEM)))
    S[PUMP_BUS] += P_pump / S_BASE * (1 + 1j * np.tan(np.arccos(PF_PUMP)))
    V = np.ones(NB, complex)
    order = sorted(LINES, key=lambda l: -l[1])
    for it in range(100):
        I = np.conj(S / V)
        Ib = {}
        for a, b, L in order:
            Ib[b] = I[b] + sum(Ib[c] for (aa, c, _) in LINES if aa == b)
        Vn = V.copy()
        for a, b, L in sorted(LINES, key=lambda l: l[1]):
            Vn[b] = Vn[a] - Ib[b] * Z_KM * L / ZB
        if np.max(np.abs(Vn - V)) < tol:
            V = Vn
            break
        V = Vn
    return np.abs(V), np.angle(V)


def heat_decomposed(Qr, tol=1e-11):
    """Liu-type decomposition: hydraulics from continuity (tree), thermal from linear mixing systems."""
    Ts = np.full(NH, 70.0); Ts[0] = T_SRC; Tr = np.full(NH, 40.0)
    Ared = A_H[1:, :]
    for it in range(200):
        mq = LPHI / (CP * (Ts[LN] - T_OUT))
        mh = Qr / (CP * (T_PEM_S - Tr[PEM_HNODE]))
        dem = np.zeros(NH); dem[LN] = mq; dem[PEM_HNODE] -= mh
        m = np.linalg.solve(Ared, dem[1:])
        up = np.where(m >= 0, HF, HT); dn = np.where(m >= 0, HT, HF); am = np.abs(m)
        dec = np.exp(-LAMBDA * HL / (CP * am))
        # supply temperatures: Ts_i * inflow_i - sum am*dec*Ts_up = sum am*(1-dec)*Ta + mh*T_PEM
        A = np.zeros((NH, NH)); b = np.zeros(NH)
        A[0, 0] = 1; b[0] = T_SRC
        for k in range(NHP):
            i = dn[k]
            if i == 0:
                continue
            A[i, i] += am[k]; A[i, up[k]] -= am[k] * dec[k]; b[i] += am[k] * (1 - dec[k]) * T_AMB
        A[PEM_HNODE, PEM_HNODE] += mh; b[PEM_HNODE] += mh * T_PEM_S
        Tsn = np.linalg.solve(A, b)
        A = np.zeros((NH, NH)); b = np.zeros(NH)
        for k in range(NHP):
            i = up[k]
            A[i, i] += am[k]; A[i, dn[k]] -= am[k] * dec[k]; b[i] += am[k] * (1 - dec[k]) * T_AMB
        for j, n in enumerate(LN):
            A[n, n] += mq[j]; b[n] += mq[j] * T_OUT
        Trn = np.linalg.solve(A, b)
        dT = max(np.max(np.abs(Tsn - Ts)), np.max(np.abs(Trn - Tr)))
        Ts, Tr = Tsn, Trn
        if dT < tol:
            break
    m_root = -(A_H @ m)[0]
    return dict(Ts=Ts, Tr=Tr, m=m, mh=mh, m_root=m_root, phi0=CP * m_root * (T_SRC - Tr[0]), it=it + 1)


def pipe_flow_explicit(pa, pb, yup):
    """Standard flow q (m3/s) from the pipe law solved for q by fixed-point on the friction factor."""
    dp2 = pa ** 2 - pb ** 2
    q = np.sign(dp2) * 0.05
    for _ in range(60):
        C = gas_pipe_coef(yup, pa, pb, q)
        qn = np.sign(dp2) * np.sqrt(np.abs(dp2) / C)
        if np.max(np.abs(qn - q)) < 1e-15:
            q = qn
            break
        q = qn
    return q


def gas_decomposed(E, inj, tol=1e-12):
    """Nodal pressure formulation (scipy hybr) with gas quality updated outside the hydraulic solve."""
    y = np.zeros(NG)
    p = np.full(NG, P_GATE - 20e3); p[0] = P_GATE
    for outer in range(200):
        D = E / gas_props(y)[2]
        injv = np.zeros(NG); injv[H2_NODE] = inj

        def fun(pr):
            pp = np.concatenate([[P_GATE], pr])
            yup = np.where(pp[GF] >= pp[GT], y[GF], y[GT])
            q = pipe_flow_explicit(pp[GF], pp[GT], yup)
            return ((A_G @ q + injv - D)[1:]) / 0.01

        sol = root(fun, p[1:], method="hybr", tol=1e-14)
        p = np.concatenate([[P_GATE], sol.x])
        yupd = np.where(p[GF] >= p[GT], 0, 1)
        q = pipe_flow_explicit(p[GF], p[GT], np.where(yupd == 0, y[GF], y[GT]))
        # quality: y_i*(outflow_i + D_i) - sum_in |q| y_up = inj_i   (linear)
        up = np.where(q >= 0, GF, GT); dn = np.where(q >= 0, GT, GF); aq = np.abs(q)
        A = np.zeros((NG, NG)); b = injv.copy()
        A[0, 0] = 1; b[0] = 0.0
        out = D.copy()
        np.add.at(out, up, aq)
        for i in range(1, NG):
            A[i, i] = out[i]
        for k in range(NGP):
            if dn[k] != 0:
                A[dn[k], up[k]] -= aq[k]
        yn = np.linalg.solve(A, b)
        dy = np.max(np.abs(yn - y))
        y = yn
        if dy < tol:
            break
    return dict(p=p, y=y, q=q, it=outer + 1, hybr_ok=bool(sol.success))


def decomposed(P_el, P_avail):
    eh = eta_h_curve(P_el)
    Qr = eh * ETA_TOT * P_el
    qh = (1 - eh) * ETA_TOT * P_el / HHV_H2_MASS
    h = heat_decomposed(Qr)
    E = E_FIX.copy(); E[BOILER1_NODE] = h["phi0"] / ETA_BOILER
    g = gas_decomposed(E, qh / RHO_H2_STD)
    P_pump = h["m_root"] * DP_PUMP / (RHO_W * ETA_PUMP)
    V, th = bfs_power_flow(P_el, P_pump, P_avail)
    return dict(heat=h, gas=g, V=V, th=th, Qr=Qr, qh=qh)


# ---------------- main ----------------
def main():
    (HERE / "figures").mkdir(exist_ok=True)
    # 1) unified Newton at full PEM power (1 MW available curtailed PV)
    P_av = 1.0e6
    cfgA = base_cfg(P_av, P_av)
    xA, histA, okA, condA = newton(cfgA, initial_guess(P_av))
    rA = post(xA, cfgA)
    # unscaled Newton for comparison of conditioning
    xU, histU, okU, _ = newton(cfgA, initial_guess(P_av), scale=False)

    # 2) Jacobian check: complex-step vs central differences (scaled form)
    F, Jcs = jac_cs(xA, cfgA)
    Jfd = jac_fd(xA, cfgA)
    Js = Jcs * XSCALE[None, :]; Jf = Jfd * XSCALE[None, :]
    jac_err = float(np.max(np.abs(Js - Jf)) / np.max(np.abs(Js)))

    # 3) independent decomposed solver at the same operating point
    dc = decomposed(rA["P_el"], P_av)
    dp_gas = float(np.max(np.abs(dc["gas"]["p"] - rA["p"])))
    dy_gas = float(np.max(np.abs(dc["gas"]["y"] - rA["y"])))
    dT_heat = float(max(np.max(np.abs(dc["heat"]["Ts"] - rA["Ts"])), np.max(np.abs(dc["heat"]["Tr"] - rA["Tr"]))))
    dV = float(np.max(np.abs(dc["V"] - rA["V"])))
    dmh = abs(dc["heat"]["mh"] - rA["mh"])

    # 4) boundary-condition audit on the full Jacobian
    modes = [
        ("A 定电功率+效率曲线（默认）", ["energy", "qrel", "curve", "fixP"], "square"),
        ("B 定产氢+效率曲线", ["energy", "qrel", "curve", "fixq"], "square"),
        ("C η_h 未知且无附加关系", ["energy", "qrel", "fixP"], "under"),
        ("D η_h 未知+余热实测", ["energy", "qrel", "fixP", "fixQ"], "square"),
        ("E 仿表6式：P、q、Q 全固定", ["energy", "qrel", "fixP", "fixq", "fixQ"], "over"),
        ("F 效率已知又固定两项输出", ["energy", "qrel", "curve", "fixP", "fixq", "fixQ"], "over"),
    ]
    audit = []
    for name, eqs, expect in modes:
        cfg = base_cfg(P_av, P_av, eqs=eqs, q_set=rA["qh"], Q_set=rA["Qr"])
        _, J = jac_cs(xA, cfg)
        Jsc = J * XSCALE[None, :]
        Jsc = Jsc / np.maximum(np.abs(Jsc).max(1), 1e-300)[:, None]
        sv = np.linalg.svd(Jsc, compute_uv=False)
        rank = int(np.sum(sv > sv[0] * 1e-10))
        neq, nun = J.shape
        diag = "square" if (neq == nun and rank == nun) else ("under" if neq < nun else ("over" if neq > nun else "singular"))
        audit.append(dict(name=name, neq=neq, nun=nun, rank=rank, diag=diag, expect=expect, smin=float(sv[-1])))
    # solve the square alternatives B and D and confirm they reproduce the default state (identifiability)
    cfgB = base_cfg(P_av, 0.0, eqs=["energy", "qrel", "curve", "fixq"], q_set=rA["qh"])
    xB, histB, okB, _ = newton(cfgB, initial_guess(0.8e6))
    cfgD = base_cfg(P_av, P_av, eqs=["energy", "qrel", "fixP", "fixQ"], Q_set=rA["Qr"])
    x0D = initial_guess(P_av); x0D[SL["eh"]] = 0.15
    xD, histD, okD, _ = newton(cfgD, x0D)
    dB = abs(post(xB, cfgB)["P_el"] - rA["P_el"])
    dD = abs(post(xD, cfgD)["eh"] - rA["eh"])

    # 5) degeneration: no hydrogen -> energy and volume load models identical
    cfg0 = base_cfg(0.0, 0.0)
    x0, _, ok0, _ = newton(cfg0, initial_guess(0.0))
    cfg0v = base_cfg(0.0, 0.0, load="volume")
    x0v, _, ok0v, _ = newton(cfg0v, initial_guess(0.0))
    r0, r0v = post(x0, cfg0), post(x0v, cfg0v)
    deg_dp = float(np.max(np.abs(r0["p"] - r0v["p"]))); deg_y = float(np.max(np.abs(r0["y"])))

    # 6) scenarios: curtailed PV 0.25..1.0 MW, outer loop enforcing node H2 <= 15 %
    scen = []
    cache = {}

    def solve_at(P_avail, P):
        cfg = base_cfg(P_avail, P)
        key = (P_avail, round(P, 6))
        if key not in cache:
            x, h, ok, _ = newton(cfg, initial_guess(max(P, 1.0)))
            cache[key] = (x, h, ok, cfg)
        return cache[key]

    all_ok = [okA, okB, okD, ok0, ok0v]
    for P_avail in [0.25e6, 0.5e6, 0.75e6, 1.0e6]:
        x, h, ok, cfg = solve_at(P_avail, P_avail)
        all_ok.append(ok)
        r = post(x, cfg)
        ymax_unc = float(r["y"].max())
        P_use, r_use, nit_out = P_avail, r, 0
        if ymax_unc > H2_LIMIT:
            def g(P):
                xx, hh, okk, cc = solve_at(P_avail, P)
                all_ok.append(okk)
                return float(post(xx, cc)["y"].max()) - H2_LIMIT
            P_use = brentq(g, 1e3, P_avail, xtol=100.0)
            xx, hh, okk, cc = solve_at(P_avail, P_use)
            r_use = post(xx, cc); nit_out = 1
        scen.append(dict(P_avail=P_avail, ymax_unc=ymax_unc, P_use=P_use, r=r_use, r_unc=r,
                         newton_it=len(h) - 1, capped=ymax_unc > H2_LIMIT))

    # 7) baseline: fixed-volume loads with uniform NG heating value (conventional program)
    rC = scen[-1]["r"]                                    # capped 1 MW case (node H2 <= 15 %)
    P_c = scen[-1]["P_use"]
    cfgV = base_cfg(P_av, P_c, load="volume")             # fixed volumes, actual composition tracked
    xV, _, okV, _ = newton(cfgV, initial_guess(P_c))
    rV = post(xV, cfgV)
    cfgU = base_cfg(P_av, P_c, load="volume", props="uniform")   # conventional program: uniform NG everywhere
    xUu, _, okUu, _ = newton(cfgU, initial_guess(P_c))
    rU = post(xUu, cfgU)
    cfgEu = base_cfg(P_av, P_c, props="uniform")                 # energy loads, uniform NG properties
    xEu, _, okEu, _ = newton(cfgEu, initial_guess(P_c))
    rEu = post(xEu, cfgEu)
    all_ok += [okV, okUu, okEu]
    dp_load_only = float(np.max(np.abs(rV["p"] - rC["p"])))    # fixed-volume loads, tracked properties
    dp_props_only = float(np.max(np.abs(rEu["p"] - rC["p"])))  # energy loads, uniform properties
    users = USER_NODES
    deliv_ratio = np.array([rV["D"][i] * rV["hhv"][i] / rV["E"][i] for i in users])
    short_max = float((1 - deliv_ratio.min()) * 100)
    short_user = users[int(np.argmin(deliv_ratio))]
    dp_conv = float(np.max(np.abs(rU["p"] - rC["p"])))
    pmin_true = float(rC["p"][users].min()); pmin_conv = float(rU["p"][users].min())
    avg_blend = rC["inj"] / (rC["inj"] + rC["gate"])
    # uncapped 1 MW baseline shortfall as well
    cfgV1 = base_cfg(P_av, P_av, load="volume")
    xV1, _, okV1, _ = newton(cfgV1, initial_guess(P_av)); rV1 = post(xV1, cfgV1); all_ok.append(okV1)
    short_unc = float((1 - min(rV1["D"][i] * rV1["hhv"][i] / rV1["E"][i] for i in users)) * 100)

    # 8) sweep for figure (PEM power vs quantities)
    sweepP = np.linspace(0.0, 1.0e6, 11)
    sw = []
    for P in sweepP:
        x, h, ok, cfg = solve_at(1.0e6, float(P))
        all_ok.append(ok)
        r = post(x, cfg)
        k610 = [k for k, pp in enumerate(HPIPES) if pp[:2] == (6, 10)][0]
        sw.append(dict(P=P, ymax=float(r["y"].max()), Qr=r["Qr"], h2=r["inj"] * 3600, m610=float(r["m"][k610]),
                       eh=r["eh"], pmin=float(r["p"][users].min())))

    rev = [s_["P"] / 1e6 for s_ in sw if s_["m610"] < 0]
    rev_P = min(rev) if rev else None

    # ---------------- figures ----------------
    plt.rcParams.update({"font.size": 10, "axes.edgecolor": "black", "axes.linewidth": 0.8})
    c1, c2, c3 = "#9ecae1", "#fdd0a2", "#c7e9c0"
    # Fig 1: node H2 fraction and user delivered energy
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    idx = np.arange(1, NG)
    w = 0.4
    ax[0].bar(idx - w / 2, scen[-1]["r_unc"]["y"][1:] * 100, w, color=c2, edgecolor="black", lw=0.6, label="1.0 MW (no limit)")
    ax[0].bar(idx + w / 2, rC["y"][1:] * 100, w, color=c1, edgecolor="black", lw=0.6, label=f"{P_c / 1e6:.2f} MW (outer loop)")
    ax[0].axhline(15, color="black", ls="--", lw=0.8)
    ax[0].text(0.5, 15.6, "15 % node limit", fontsize=8)
    ax[0].set_xlabel("Gas node"); ax[0].set_ylabel("H$_2$ fraction (vol %)")
    ax[0].set_ylim(0, 1.3 * max(15.0, float(scen[-1]["r_unc"]["y"].max()) * 100))
    ax[0].set_xticks(idx[::2]); ax[0].legend(frameon=True, edgecolor="black", fontsize=8, loc="upper left", ncol=2)
    ax[0].set_title("(a) Node hydrogen fraction", fontsize=10)
    ux = np.arange(len(users))
    ax[1].bar(ux - w / 2, deliv_ratio * 100, w, color=c2, edgecolor="black", lw=0.6, label="Fixed volume (baseline)")
    ax[1].bar(ux + w / 2, [rC["D"][i] * rC["hhv"][i] / rC["E"][i] * 100 for i in users], w, color=c3, edgecolor="black",
              lw=0.6, label="Constant energy (proposed)")
    ax[1].set_ylim(85, 102); ax[1].set_xticks(ux); ax[1].set_xticklabels([str(u) for u in users], fontsize=8)
    ax[1].set_xlabel("User node"); ax[1].set_ylabel("Delivered / required energy (%)")
    ax[1].legend(frameon=True, edgecolor="black", fontsize=8, loc="lower left")
    ax[1].set_title("(b) User energy delivery", fontsize=10)
    for a in ax:
        a.grid(alpha=0.3, axis="y")
    fig.tight_layout(); fig.savefig(HERE / "figures/gas_quality_energy.png", dpi=160); plt.close(fig)

    # Fig 2: convergence + PEM sweep
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    ax[0].semilogy(range(len(histA)), histA, "o-", color="#1f4e9c", mfc="white", label="Mode A (fixed P$_{el}$), scaled")
    ax[0].semilogy(range(len(histB)), histB, "s--", color="#a33", mfc="white", label="Mode B (fixed H$_2$ output)")
    ax[0].semilogy(range(len(histD)), histD, "^:", color="#2a7f3f", mfc="white", label="Mode D (measured Q$_{rec}$)")
    ax[0].semilogy(range(len(histU)), histU, "x-", color="gray", label="Mode A, unscaled")
    ax[0].set_xlabel("Newton iteration"); ax[0].set_ylabel("max |F| (scaled residual)")
    ax[0].legend(frameon=True, edgecolor="black", fontsize=8); ax[0].grid(alpha=0.3)
    ax[0].set_title("(a) Unified Newton convergence", fontsize=10)
    Ps = np.array([s["P"] for s in sw]) / 1e6
    ax[1].plot(Ps, [s["ymax"] * 100 for s in sw], "o-", color="#1f4e9c", mfc="white", label="Max node H$_2$ (%)")
    ax[1].plot(Ps, [s["Qr"] / 1e4 for s in sw], "s-", color="#a33", mfc="white", label="Q$_{rec}$ (10 kW)")
    ax[1].plot(Ps, [s["m610"] for s in sw], "^-", color="#2a7f3f", mfc="white", label="Flow pipe 6-10 (kg/s)")
    ax[1].axhline(15, color="black", ls="--", lw=0.8); ax[1].axhline(0, color="black", lw=0.6)
    ax[1].set_xlabel("PEM electric power (MW)"); ax[1].legend(frameon=True, edgecolor="black", fontsize=8)
    ax[1].grid(alpha=0.3); ax[1].set_title("(b) PEM operating sweep", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "figures/convergence_sweep.png", dpi=160); plt.close(fig)

    # Fig 3: boundary audit
    fig, ax = plt.subplots(figsize=(8, 3.4))
    xi = np.arange(len(audit)); w = 0.27
    base_n = NX - 4
    ax.bar(xi - w, [a["neq"] - base_n for a in audit], w, color=c1, edgecolor="black", lw=0.6, label="PEM-block equations")
    ax.bar(xi, [a["nun"] - base_n for a in audit], w, color=c2, edgecolor="black", lw=0.6, label="PEM-block unknowns")
    ax.bar(xi + w, [a["rank"] - base_n for a in audit], w, color=c3, edgecolor="black", lw=0.6, label="Rank contribution")
    ax.set_xticks(xi); ax.set_xticklabels(["A", "B", "C", "D", "E", "F"])
    for i, a in enumerate(audit):
        ax.text(i, 6.4, a["diag"], ha="center", fontsize=8)
    ax.set_ylim(0, 8.6); ax.set_ylabel(f"Count (minus {base_n} network rows)")
    ax.set_xlabel("PEM boundary configuration")
    ax.legend(frameon=True, edgecolor="black", fontsize=8, loc="upper center", ncol=3); ax.grid(alpha=0.3, axis="y")
    fig.tight_layout(); fig.savefig(HERE / "figures/pem_boundary_audit.png", dpi=160); plt.close(fig)

    # ---------------- checks ----------------
    cons = dict(vol=abs(rA["vol_bal"]), h2=abs(rA["h2_bal"]), eg=abs(rA["energy_gas"]), pem=abs(rA["pem_bal"]),
                heat=abs(rA["heat_bal"]), el=abs(rA["e_bal"]))
    audit_ok = all(a["diag"] == a["expect"] for a in audit)
    checks = [
        dict(name_zh="统一牛顿法收敛（全部工况）", ok=bool(all(all_ok)),
             detail_zh=f"共 {NX} 维；默认工况 {len(histA) - 1} 次迭代，残差 {histA[-1]:.1e}；缩放后条件数 {condA[1]:.2e}（未缩放 {condA[0]:.2e}）；全部 {len(all_ok)} 次求解均收敛"),
        dict(name_zh="复步雅可比与中心差分一致", ok=bool(jac_err < 1e-5),
             detail_zh=f"缩放雅可比最大相对差 {jac_err:.1e}（含组分→热值→负荷、P_el→q_H2/Q_rec、热网→锅炉耗气交叉导数）"),
        dict(name_zh="与独立分解求解器一致", ok=bool(dp_gas < 1.0 and dy_gas < 1e-7 and dT_heat < 1e-6 and dV < 1e-8),
             detail_zh=f"气压差 {dp_gas:.1e} Pa，氢分数差 {dy_gas:.1e}，热网温度差 {dT_heat:.1e} K，电压差 {dV:.1e} pu，m_h 差 {dmh:.1e} kg/s"),
        dict(name_zh="质量、氢、能量与功率守恒闭合", ok=bool(cons["vol"] < 1e-9 and cons["h2"] < 1e-9 and cons["eg"] < 1.0
                                                       and cons["pem"] < 1e-3 and cons["heat"] < 1.0 and cons["el"] < 1.0),
             detail_zh=f"气量 {cons['vol']:.1e} m³/s，氢 {cons['h2']:.1e} m³/s，气网能量 {cons['eg']:.1e} W，PEM {cons['pem']:.1e} W，热网 {cons['heat']:.1e} W，电网 {cons['el']:.1e} W"),
        dict(name_zh="PEM 边界配置的方程数/未知量/秩与规则判定一致", ok=bool(audit_ok and okB and okD and dB < 1.0 and dD < 1e-8),
             detail_zh="；".join(f"{a['name'][0]}:{a['neq']}/{a['nun']}/秩{a['rank']}" for a in audit)
                       + f"；B 反求 P_el 差 {dB:.1e} W，D 反求 η_h 差 {dD:.1e}"),
        dict(name_zh="无氢退化：定体积与定能量负荷结果一致", ok=bool(deg_dp < 1e-3 and deg_y < 1e-12),
             detail_zh=f"节点压力最大差 {deg_dp:.1e} Pa，最大氢分数 {deg_y:.1e}（无氢时两种负荷方程理论上相同，此项为代码路径一致性检查）"),
        dict(name_zh="外层削减后各节点氢含量 ≤ 15%", ok=bool(rC["y"].max() <= H2_LIMIT + 1e-4),
             detail_zh=f"1 MW 不限时最高 {scen[-1]['ymax_unc'] * 100:.1f}%；削减至 {P_c / 1e6:.3f} MW 后最高 {rC['y'].max() * 100:.2f}%（全网平均 {avg_blend * 100:.2f}%）；此项为工程结论"),
        dict(name_zh="末端压力 ≥ 0.20 MPa（表压）", ok=bool(pmin_true >= P_MIN),
             detail_zh=f"最低用户压力 {(pmin_true - P_ATM) / 1e3:.1f} kPa（表压）"),
    ]
    status = "pass" if all(c["ok"] for c in checks[:6]) else ("partial" if checks[0]["ok"] else "fail")

    metrics = [
        dict(name_zh="系统规模（电/气/热）", value=[NB, NG, NH], unit="节点", note_zh=f"气网 {NGP} 管 2 环，热网 {NHP} 管；统一牛顿 {NX} 维"),
        dict(name_zh="默认工况牛顿迭代次数", value=len(histA) - 1, unit="次", note_zh=f"未缩放 {len(histU) - 1} 次；残差 {histA[-1]:.1e}"),
        dict(name_zh="雅可比条件数（未缩放 / 缩放）", value=[float(f"{condA[0]:.3g}"), float(f"{condA[1]:.3g}")], unit="", note_zh="行均衡+变量标幺"),
    ]
    for s in scen:
        r = s["r"]
        metrics.append(dict(name_zh=f"弃光 {s['P_avail'] / 1e6:.2f} MW：PEM 功率 / 产氢 / 余热 / 最高节点氢",
                            value=[round(float(s["P_use"]) / 1e6, 3), round(float(r["inj"]) * 3600, 1), round(float(r["Qr"]) / 1e3, 1), round(float(r["y"].max()) * 100, 2)],
                            unit="MW, m³/h, kW, %", note_zh=("受 15% 约束削减" if s["capped"] else "未触及 15% 约束") + f"；不限时最高 {s['ymax_unc'] * 100:.1f}%"))
    metrics += [
        dict(name_zh="基线：定体积+统一热值时用户最大欠供", value=round(short_max, 2), unit="%",
             note_zh=f"节点 {short_user}（{P_c / 1e6:.2f} MW 工况）；不限功率 1 MW 时 {short_unc:.2f}%"),
        dict(name_zh="基线（定体积+统一天然气物性）的节点压力最大偏差", value=round(dp_conv / 1e3, 3), unit="kPa",
             note_zh=(f"最低用户压力 基线 {(pmin_conv - P_ATM) / 1e3:.2f} / 本方法 {(pmin_true - P_ATM) / 1e3:.2f} kPa；"
                      f"单独改为定体积负荷偏 {dp_load_only / 1e3:.2f} kPa，单独改为统一物性偏 {dp_props_only / 1e3:.2f} kPa，两者部分抵消")),
        dict(name_zh="锅炉1耗气（热网平衡节点）", value=round(float(rC["E"][BOILER1_NODE]) / 1e6, 3), unit="MW", note_zh=f"热网热损 {rC['loss_heat'] / 1e3:.1f} kW"),
        dict(name_zh="效率曲线给出的余热份额 η_h", value=[round(float(eta_h_curve(P)), 3) for P in (0.25e6, 0.5e6, 0.75e6, 1.0e6)],
             unit="", note_zh="0.25/0.5/0.75/1.0 MW"),
        dict(name_zh="热网支路 6–10 流量（0 → 1 MW）", value=[round(float(sw[0]["m610"]), 3), round(float(sw[-1]["m610"]), 3)], unit="kg/s",
             note_zh=(f"PEM 功率约 {rev_P:.1f} MW 起该支路流向反转（余热倒送），统一牛顿仍收敛" if rev_P is not None
                      else "扫描范围内该支路未反向")),
    ]
    res = dict(
        case="case_pem_hydrogen_gas_kimi", status=status,
        title_zh="PEM 制氢掺入中压气网的电–气–热统一牛顿能流仿真验证",
        system_zh=(f"自建园区系统：10 kV 辐射配网 {NB} 节点（光伏外送 2 MW+弃光部分供 PEM）；中压燃气网 {NG} 节点、{NGP} 根管段、2 个环，"
                   f"门站 0.40 MPa（表压），{len(USER_NODES)} 个定热量用户（2 台燃气锅炉、食堂、楼宇），PEM 在节点 {H2_NODE} 注氢；"
                   f"低温热网 {NH} 节点辐射状，锅炉1 为平衡热源（75 °C），PEM 余热经换热器在节点 {PEM_HNODE} 以 65 °C 供入；1 MW PEM 电解槽"),
        method_zh=("答案推荐组合：Wu 等（2025）矩阵式三网统一牛顿骨架（式(22)定能量负荷 Q=E/HHV）+ Nguyen 等（2025）PEM 本构 ηP=HHV·q+Q_rec、"
                   "Q_rec=η_h·η·P 与热端口 Q_rec=c_p·m_h·(T_s−T_r) + Cheli 等（2021）节点组分守恒与当地热值；电、气（压力/氢分数/有符号流量）、"
                   "热（流量/供回水温度）与 PEM 状态同时用牛顿法求解，复步法精确雅可比+行列缩放；边界按方程数/未知量/数值秩审查；"
                   "节点 15% 掺氢为外层不等式约束（削减 P_el）"),
        baseline_zh="现行做法：燃气负荷按固定体积（按天然气热值折算）、全网统一天然气物性；另对照独立分解求解器（前推回代+节点法气网外层更新气质+Liu 式热网水力/热力分解）",
        assumptions_zh=[
            "题目未给三网参数：拓扑、管长、管径、负荷、门站压力、注氢点、热网温度均为假设值",
            "天然气组成 CH4 92%、C2H6 4%、C3H8 1%、N2 2%、CO2 1%，注入纯氢；气体等温 15 °C、管道水平；Z 用第二维里系数，摩阻 Swamee–Jain，黏度 Herning–Zipperer",
            "热值为 HHV（25 °C 燃烧、0 °C/101.325 kPa 标况）；用户给定的是燃料热功率，锅炉1 效率 0.92",
            "PEM：η=0.92（氢 HHV+可回收余热占电功率之比），氢 HHV 效率曲线 η_H2=0.78−0.08·P/1MW，故 η_h=1−η_H2/η；功率因数 0.99",
            "热网：锅炉供水 75 °C、PEM 换热器供水 65 °C、用户出水 40 °C，散热系数 0.25 W/(m·K)，环境 5 °C；循环泵 0.3 MPa、效率 0.7，接电网节点 3",
            "电网：电缆 0.161+j0.110 Ω/km，负荷功率因数 0.95，基准 1 MVA；弃光功率 0.25–1.0 MW 四档",
            "验收限值为假设：节点氢体积分数 ≤15%（外层约束），用户最低压力 0.20 MPa（表压）",
            "仅稳态；不含管存、热网时延、电解槽温度动态；Wu 等（2025）的偏差流量法未单独实现，以有符号流量+上游组分代替",
            "PEM 块简化为 4 个未知量（P_el、q_H2、Q_rec、η_h），出口温度固定 65 °C；配置 E 是在此简化模型中仿照 Nguyen 等（2025）表6 构造的对应情形，过定 1 个，不等同于原文 10 个方程、8 个未知量的完整模型",
        ],
        metrics=metrics, checks=checks,
        conclusion_zh=(f"统一牛顿法在全部工况收敛（默认工况 {len(histA) - 1} 次迭代），复步雅可比与差分相对差 {jac_err:.0e}，"
                       f"与独立分解求解器的气压差 {dp_gas:.0e} Pa、热网温差 {dT_heat:.0e} K，各网守恒闭合。PEM 边界审查与答案规则一致："
                       f"定电功率、定产氢、η_h 未知+余热实测三种配置方阵满秩；η_h 未知且无附加关系欠定 1 个自由度；仿表6式全固定或重复固定输出则过定。"
                       f"就近在节点 {H2_NODE} 注氢时，1 MW 满功率使下游节点氢含量达 {scen[-1]['ymax_unc'] * 100:.1f}%，"
                       f"外层削减到 {P_c / 1e6:.2f} MW 才满足 15%（全网平均仅 {avg_blend * 100:.1f}%），说明必须按节点而非全网平均约束。"
                       f"若沿用定体积+统一热值，末端用户最多少得 {short_max:.1f}% 的热量（不限功率时 {short_unc:.1f}%），节点压力最大偏 {dp_conv / 1e3:.2f} kPa。结果基于假设参数。"),
        figures=["figures/gas_quality_energy.png", "figures/convergence_sweep.png", "figures/pem_boundary_audit.png"],
        runtime_s=None, python=platform.python_version(),
        packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__},
        details=dict(
            audit=[dict(mode=a["name"], equations=a["neq"], unknowns=a["nun"], rank=a["rank"], diagnosis=a["diag"]) for a in audit],
            scenarios=[dict(P_avail_MW=s["P_avail"] / 1e6, P_used_MW=round(s["P_use"] / 1e6, 4), ymax_uncapped=round(s["ymax_unc"], 5),
                            ymax=round(float(s["r"]["y"].max()), 5), Q_rec_kW=round(s["r"]["Qr"] / 1e3, 2)) for s in scen],
            node_y_capped=[round(float(v), 5) for v in rC["y"]],
            node_p_capped_kPa_g=[round(float(v - P_ATM) / 1e3, 3) for v in rC["p"]],
        ),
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
