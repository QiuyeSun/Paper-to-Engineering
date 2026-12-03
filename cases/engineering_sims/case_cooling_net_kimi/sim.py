"""District cooling network (14 MW, 5 K) with pipe heat gain, pump curves and pump heat, coupled with an AC
distribution feeder (IEEE 33-bus): unified Newton vs sequential solution and a simplified nominal estimate."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()

RHO, CP, G, TG = 1000.0, 4190.0, 9.81, 26.0
T_SUP, T_RET_USER = 6.0, 11.0
ROUGH = 0.1e-3

# ---------------- cooling network (assumed layout; one loop) ----------------
CPIPES = [(0, 1, 600), (1, 2, 500), (2, 3, 450), (3, 4, 400), (4, 5, 500), (1, 6, 700), (6, 7, 500), (7, 8, 450),
          (8, 9, 400), (9, 5, 600), (6, 10, 400), (4, 11, 500), (11, 12, 400), (12, 13, 450)]
NC, NPC = 14, len(CPIPES)
CF = np.array([p[0] for p in CPIPES]); CT = np.array([p[1] for p in CPIPES]); CL = np.array([p[2] for p in CPIPES], float)
LOADS_MW = {2: 1.2, 3: 1.5, 4: 1.0, 5: 1.6, 6: 1.3, 8: 1.8, 9: 1.4, 10: 1.1, 12: 1.6, 13: 1.5}   # 14.0 MW
LN = np.array(sorted(LOADS_MW)); QL = np.array([LOADS_MW[n] for n in LN]) * 1e6
PLANTS = ["A", "B", "C"]                                      # A: CCHP absorption, B: electric chiller 1 (slack), C: chiller 2
PN = np.array([0, 7, 11])
P_GE, R_HEAT, COP_ABS = 2.0, 1.10, 0.75                      # gas engine MW_e, recoverable heat / P_e, absorption COP
Q_A = COP_ABS * R_HEAT * P_GE * 1e6
Q_C = 6.0e6
CH_CAP, COP_R = 7.0e6, 5.5
CRIT, DP_SET = 13, 10.0                                       # critical consumer node, differential head setpoint (m)
P_REF = 2.0e5                                                 # return pressure at plant B (Pa)
DN = np.array([0.2101, 0.2604, 0.3112, 0.3398, 0.3906, 0.4384, 0.4890, 0.5906, 0.6902, 0.7874])
LAM_DN = np.array([0.24, 0.27, 0.30, 0.32, 0.35, 0.38, 0.41, 0.46, 0.52, 0.58])   # W/(m K), assumed
PUMP_Q = np.array([0.10, 0.36, 0.33])                         # rated flow m3/s
PUMP_H, ETA_MAX, ETA_MV = 30.0, 0.82, 0.93 * 0.96             # rated head m, pump peak efficiency, motor x VFD
PF_CH, PF_PUMP, PF_ABS = 0.88, 0.95, 0.90
ABS_PARA = 0.02                                               # absorption chiller parasitic electric share of cooling
BUS_OF = {"A": 6, "B": 24, "C": 29}                           # 1-based IEEE 33-bus buses (assumed)
V_SLACK = 1.03
OPT = {"gain": 1.0, "eta_fixed": False, "vs": V_SLACK}         # ablation switches

# ---------------- IEEE 33-bus (Baran & Wu 1989, MATPOWER case33bw, BSD-3) ----------------
BUS_PQ = [(0, 0), (100, 60), (90, 40), (120, 80), (60, 30), (60, 20), (200, 100), (200, 100), (60, 20), (60, 20),
          (45, 30), (60, 35), (60, 35), (120, 80), (60, 10), (60, 20), (60, 20), (90, 40), (90, 40), (90, 40),
          (90, 40), (90, 40), (90, 50), (420, 200), (420, 200), (60, 25), (60, 25), (60, 20), (120, 70), (200, 600),
          (150, 70), (210, 100), (60, 40)]
BR33 = [(1, 2, .0922, .0470), (2, 3, .4930, .2511), (3, 4, .3660, .1864), (4, 5, .3811, .1941), (5, 6, .8190, .7070),
        (6, 7, .1872, .6188), (7, 8, .7114, .2351), (8, 9, 1.0300, .7400), (9, 10, 1.0440, .7400), (10, 11, .1966, .0650),
        (11, 12, .3744, .1238), (12, 13, 1.4680, 1.1550), (13, 14, .5416, .7129), (14, 15, .5910, .5260),
        (15, 16, .7463, .5450), (16, 17, 1.2890, 1.7210), (17, 18, .7320, .5740), (2, 19, .1640, .1565),
        (19, 20, 1.5042, 1.3554), (20, 21, .4095, .4784), (21, 22, .7089, .9373), (3, 23, .4512, .3083),
        (23, 24, .8980, .7091), (24, 25, .8960, .7011), (6, 26, .2030, .1034), (26, 27, .2842, .1447),
        (27, 28, 1.0590, .9337), (28, 29, .8042, .7006), (29, 30, .5075, .2585), (30, 31, .9744, .9630),
        (31, 32, .3105, .3619), (32, 33, .3410, .5302)]
NB, SB, VB = 33, 10.0, 12.66
ZB = VB ** 2 / SB
Y = np.zeros((NB, NB), complex)
for f, t, r, x in BR33:
    y = 1 / ((r + 1j * x) / ZB)
    Y[f - 1, f - 1] += y; Y[t - 1, t - 1] += y; Y[f - 1, t - 1] -= y; Y[t - 1, f - 1] -= y
PD = np.array([p for p, _ in BUS_PQ]) / 1e3 / SB
QD = np.array([q for _, q in BUS_PQ]) / 1e3 / SB

AC = np.zeros((NC, NPC)); AC[CT, np.arange(NPC)] += 1; AC[CF, np.arange(NPC)] -= 1


def size_pipes():
    inj = np.zeros(NC)
    inj[LN] = -QL / (CP * 5)
    share = np.array([Q_A, 14e6 - Q_A - Q_C, Q_C]) / (CP * 5)
    inj[PN] += share
    m = np.linalg.pinv(AC) @ (-inj)
    area = np.abs(m) / RHO / 1.5
    idx = np.array([int(np.searchsorted(np.pi * DN ** 2 / 4, a)) for a in area]).clip(0, len(DN) - 1)
    return DN[idx], LAM_DN[idx]


D, LAMP = size_pipes()
FRIC = 0.25 / np.log10(ROUGH / (3.7 * D)) ** 2
K = 8 * FRIC * CL / (RHO * np.pi ** 2 * D ** 5)              # Pa/(kg/s)^2

# state layout
NAMES = [("ms", NPC), ("mr", NPC), ("ps", NC), ("pr", NC - 1), ("Ts", NC), ("Tr", NC), ("mL", len(LN)), ("mP", 3),
         ("n", 3), ("th", NB - 1), ("vm", NB - 1)]
SL, _o = {}, 0
for nm, k in NAMES:
    SL[nm] = slice(_o, _o + k); _o += k
NX = _o
PR_IDX = [i for i in range(NC) if i != PN[1]]
COOL = np.arange(0, SL["n"].stop)


def pump(mP, n):
    Q = mP / RHO
    qr = PUMP_Q if np.ndim(mP) == 1 else PUMP_Q[:, None]
    H = 1.25 * PUMP_H * n * np.abs(n) - 0.25 * PUMP_H * (Q / qr) ** 2
    r = Q / (np.maximum(n, 1e-3) * qr)
    eta = np.clip(ETA_MAX * (1 - (r - 1) ** 2), 0.3, None) if not OPT["eta_fixed"] else ETA_MAX + 0 * r
    return H, eta


def pump_power(x):
    xx = x if x.ndim == 2 else x[:, None]
    mP, n = xx[SL["mP"]], xx[SL["n"]]
    ps = xx[SL["ps"]]; pr = full_pr(xx)
    dp = ps[PN] - pr[PN]
    _, eta = pump(mP, n)
    shaft = dp * mP / RHO / eta
    if x.ndim == 1:
        shaft = shaft[:, 0]
    return shaft, shaft / ETA_MV


def full_pr(xx):
    pr = np.zeros((NC, xx.shape[1])); pr[PR_IDX] = xx[SL["pr"]]; pr[PN[1]] = P_REF
    return pr


def chiller_el(Q):
    plr = Q / CH_CAP
    return CH_CAP / COP_R * (0.1 + 0.4 * plr + 0.5 * plr ** 2), plr


def dirmats(s):
    up = np.where(s > 0, CF, CT); dn = np.where(s > 0, CT, CF)
    Win = np.zeros((NC, NPC)); Win[dn, np.arange(NPC)] = 1
    Wout = np.zeros((NC, NPC)); Wout[up, np.arange(NPC)] = 1
    U = np.zeros((NPC, NC)); U[np.arange(NPC), up] = 1
    Dn = np.zeros((NPC, NC)); Dn[np.arange(NPC), dn] = 1
    return Win, Wout, U, Dn


def cooling_res(x, s):
    """Scaled residual of the cooling network; s: active direction of supply pipe flows (+1: CF->CT)."""
    xx = x if x.ndim == 2 else x[:, None]
    ms, mr, ps, Ts, Tr, mL, mP, n = (xx[SL[k]] for k in ("ms", "mr", "ps", "Ts", "Tr", "mL", "mP", "n"))
    pr = full_pr(xx)
    k = xx.shape[1]
    wL = np.zeros((NC, k)); wL[LN] = mL
    wP = np.zeros((NC, k)); wP[PN] = mP
    shaft, _ = pump_power(xx)
    H, _ = pump(mP, n)
    f_ms = (AC @ ms + wP - wL) / 10
    f_mr = ((-AC) @ mr - wP + wL)[[i for i in range(NC) if i != PN[1]]] / 10
    f_ps = (ps[CF] - ps[CT] - K[:, None] * ms * np.abs(ms)) / 1e4
    f_pr = (pr[CT] - pr[CF] - K[:, None] * mr * np.abs(mr)) / 1e4    # return pipes flow CT->CF when mr > 0
    f_pump = (ps[PN] - pr[PN] - RHO * G * H) / 1e4
    qP = CP * mP * (Tr[PN] - T_SUP) + shaft
    f_ctrl = np.vstack([(qP[0] - Q_A)[None, :] / 1e6, (qP[2] - Q_C)[None, :] / 1e6,
                        (ps[CRIT] - pr[CRIT] - RHO * G * DP_SET)[None, :] / 1e4])
    f_load = (CP * mL * (T_RET_USER - Ts[LN]) - QL[:, None]) / 1e6
    am = np.abs(ms) + 1e-12
    amr = np.abs(mr) + 1e-12
    e = np.exp(-OPT["gain"] * LAMP[:, None] * CL[:, None] / (CP * am))
    er = np.exp(-OPT["gain"] * LAMP[:, None] * CL[:, None] / (CP * amr))
    Win, _, U, _ = dirmats(s[0])
    _, Wout, _, Dn = dirmats(s[1])
    f_ts = ((Win @ am + wP) * Ts - Win @ (am * (TG + (U @ Ts - TG) * e)) - wP * T_SUP) / 100
    f_tr = ((Wout @ amr + wL) * Tr - Wout @ (amr * (TG + (Dn @ Tr - TG) * er)) - wL * T_RET_USER) / 100
    F = np.vstack([f_ms, f_mr, f_ps, f_pr, f_pump, f_ctrl, f_load, f_ts, f_tr])
    return F if x.ndim == 2 else F[:, 0]


def el_injection(x, mode="full"):
    """Per-unit P, Q injections of the cooling plants and the gas engine at the feeder buses."""
    xx = x if x.ndim == 2 else x[:, None]
    k = xx.shape[1]
    P = np.zeros((NB, k)); Q = np.zeros((NB, k))
    shaft, pel = pump_power(xx)
    Tr, mP = xx[SL["Tr"]], xx[SL["mP"]]
    qP = CP * mP * (Tr[PN] - T_SUP) + shaft
    pB, _ = chiller_el(qP[1]); pC, _ = chiller_el(qP[2])
    loads = {"A": ABS_PARA * qP[0] + pel[0], "B": pB + pel[1], "C": pC + pel[2]}
    qv = {"A": ABS_PARA * qP[0] * np.tan(np.arccos(PF_ABS)) + pel[0] * np.tan(np.arccos(PF_PUMP)),
          "B": pB * np.tan(np.arccos(PF_CH)) + pel[1] * np.tan(np.arccos(PF_PUMP)),
          "C": pC * np.tan(np.arccos(PF_CH)) + pel[2] * np.tan(np.arccos(PF_PUMP))}
    for pl in PLANTS:
        b = BUS_OF[pl] - 1
        P[b] -= loads[pl] / 1e6 / SB; Q[b] -= qv[pl] / 1e6 / SB
    P[BUS_OF["A"] - 1] += P_GE / SB
    return P, Q


def el_res(x, Pext=None, Qext=None):
    xx = x if x.ndim == 2 else x[:, None]
    th = np.zeros((NB, xx.shape[1])); vm = np.full((NB, xx.shape[1]), OPT["vs"])
    th[1:] = xx[SL["th"]]; vm[1:] = xx[SL["vm"]]
    V = vm * np.exp(1j * th)
    S = V * np.conj(Y @ V)
    if Pext is None:
        Pext, Qext = el_injection(xx)
    Pext = np.reshape(Pext, (NB, -1)); Qext = np.reshape(Qext, (NB, -1))
    F =np.vstack([(S.real + PD[:, None] - Pext)[1:], (S.imag + QD[:, None] - Qext)[1:]])
    return F if x.ndim == 2 else F[:, 0]


def sgn(m):
    return np.where(m >= 0, 1.0, -1.0)


def newton(fun, x0, cols, tol=1e-10, maxit=40, damped=False):
    """Newton with finite-difference Jacobian; flow directions frozen per iteration (active set).
    damped=True adds backtracking on the residual inf-norm."""
    x = x0.copy()
    hist = []
    for it in range(maxit + 1):
        s = (sgn(x[SL["ms"]]), sgn(x[SL["mr"]]))
        f = lambda z: fun(z, s)
        F = f(x)
        hist.append(float(np.abs(F).max()))
        if hist[-1] < tol:
            return x, hist, True
        if it == maxit:
            break
        h = 1e-7 * np.maximum(1.0, np.abs(x[cols]))
        X = np.repeat(x[:, None], len(cols), 1); X[cols, np.arange(len(cols))] += h
        J = (f(X) - F[:, None]) / h[None, :]
        try:
            dx = np.linalg.solve(J, -F)
        except np.linalg.LinAlgError:
            break
        a = 1.0
        if damped:
            while a > 1e-4:
                xt = x.copy(); xt[cols] += a * dx
                st = (sgn(xt[SL["ms"]]), sgn(xt[SL["mr"]]))
                Ft = fun(xt, st)
                if np.all(np.isfinite(Ft)) and np.abs(Ft).max() < (1 - 1e-4 * a) * hist[-1]:
                    break
                a *= 0.5
        x[cols] += a * dx
        if not np.all(np.isfinite(x)):
            break
    return x, hist, False


def initial():
    x = np.zeros(NX)
    mL = QL / (CP * 5)
    x[SL["mL"]] = mL
    mP = np.array([Q_A, 14e6 - Q_A - Q_C, Q_C]) / (CP * 5)
    x[SL["mP"]] = mP
    inj = np.zeros(NC); inj[PN] = mP; inj[LN] -= mL
    m = np.linalg.pinv(AC) @ (-inj)
    x[SL["ms"]] = m; x[SL["mr"]] = m
    x[SL["ps"]] = 5e5; x[SL["pr"]] = P_REF
    x[SL["Ts"]] = T_SUP; x[SL["Tr"]] = T_RET_USER
    x[SL["n"]] = 0.9
    x[SL["vm"]] = 1.0
    return x


def unified_res(x, s):
    a = cooling_res(x, s)
    b = el_res(x)
    if x.ndim == 1:
        return np.concatenate([a, b])
    return np.vstack([a, b])


def summary(x):
    shaft, pel = pump_power(x)
    Tr, Ts, mP, ms, mr = x[SL["Tr"]], x[SL["Ts"]], x[SL["mP"]], x[SL["ms"]], x[SL["mr"]]
    qP = CP * mP * (Tr[PN] - T_SUP) + shaft
    s = sgn(ms)
    up = np.where(s > 0, CF, CT)
    e = np.exp(-OPT["gain"] * LAMP * CL / (CP * np.abs(ms)))
    gain_s = (np.abs(ms) * CP * (TG - Ts[up]) * (1 - e)).sum()
    upr = np.where(sgn(mr) > 0, CT, CF)
    er = np.exp(-OPT["gain"] * LAMP * CL / (CP * np.abs(mr)))
    gain_r = (np.abs(mr) * CP * (TG - Tr[upr]) * (1 - er)).sum()
    pB, plrB = chiller_el(qP[1]); pC, plrC = chiller_el(qP[2])
    th = np.r_[0, x[SL["th"]]]; vm = np.r_[OPT["vs"], x[SL["vm"]]]
    V = vm * np.exp(1j * th)
    S = V * np.conj(Y @ V)
    loss = float(S.real.sum()) * SB
    pr = full_pr(x[:, None])[:, 0]
    dpu = (x[SL["ps"]][LN] - pr[LN]) / (RHO * G)
    H, eta = pump(mP, x[SL["n"]])
    return dict(qP=qP, shaft=shaft, pel=pel, gain=gain_s + gain_r, gain_s=gain_s, gain_r=gain_r, pB=pB, pC=pC,
                plr=np.array([qP[0] / (COP_ABS * R_HEAT * P_GE * 1e6), plrB, plrC]), vm=vm, loss=loss, dpu=dpu,
                Tsu=Ts[LN], n=x[SL["n"]], eta=eta, H=H, mtot=float(mP.sum()),
                bal=(qP.sum() - QL.sum() - gain_s - gain_r - shaft.sum()) / 1e6)


def feeder_only(Pext, Qext):
    x = np.zeros(NX); x[SL["vm"]] = 1.0
    cols = np.arange(SL["th"].start, SL["vm"].stop)
    x, h, ok = newton(lambda z, s: el_res(z, Pext if z.ndim == 1 else Pext[:, None] * np.ones((1, z.shape[1])),
                                          Qext if z.ndim == 1 else Qext[:, None] * np.ones((1, z.shape[1]))),
                      x, cols)
    assert ok
    th = np.r_[0, x[SL["th"]]]; vm = np.r_[OPT["vs"], x[SL["vm"]]]
    V = vm * np.exp(1j * th)
    return vm, float((V * np.conj(Y @ V)).real.sum()) * SB


def r6(v):
    return float(f"{v:.6g}")


def main():
    x0 = initial()
    xu, hu, oku = newton(unified_res, x0, np.arange(NX))
    xc, hc, okc = newton(cooling_res, x0, COOL)
    Pc, Qc = el_injection(xc)
    vm_seq, loss_seq = feeder_only(Pc[:, 0], Qc[:, 0])
    su = summary(xu)
    diff_uv = float(np.abs(su["vm"] - vm_seq).max())
    diff_x = float(np.abs(xu[COOL] - xc[COOL]).max())
    vm0, loss0 = feeder_only(np.zeros(NB), np.zeros(NB))
    # simplified nominal estimate: no heat gain, no pump heat, rated COP, no pumps
    QB_nom = QL.sum() - Q_A - Q_C
    Pn = np.zeros(NB); Qn = np.zeros(NB)
    for pl, q in (("B", QB_nom), ("C", Q_C)):
        p = q / COP_R
        Pn[BUS_OF[pl] - 1] -= p / 1e6 / SB; Qn[BUS_OF[pl] - 1] -= p * np.tan(np.arccos(PF_CH)) / 1e6 / SB
    Pn[BUS_OF["A"] - 1] += (P_GE - ABS_PARA * Q_A / 1e6) / SB
    Qn[BUS_OF["A"] - 1] -= ABS_PARA * Q_A / 1e6 * np.tan(np.arccos(PF_ABS)) / SB
    vm_nom, loss_nom = feeder_only(Pn, Qn)
    el_full = su["pB"] + su["pC"] + su["pel"].sum() + ABS_PARA * su["qP"][0]
    el_nom = (QB_nom + Q_C) / COP_R + ABS_PARA * Q_A
    # sensitivity: without gas engine
    Pg = Pc[:, 0].copy(); Pg[BUS_OF["A"] - 1] -= P_GE / SB
    vm_noge, loss_noge = feeder_only(Pg, Qc[:, 0])

    def variant(**kw):
        old = dict(OPT); OPT.update(kw)
        xv, hv, okv = newton(unified_res, x0, np.arange(NX))
        sv = summary(xv)
        OPT.clear(); OPT.update(old)
        return okv, sv["pB"] + sv["pC"] + sv["pel"].sum() + ABS_PARA * sv["qP"][0], sv["vm"].min(), sv
    abl = {"no_gain": variant(gain=0.0), "fixed_eta": variant(eta_fixed=True), "vs105": variant(vs=1.05)}
    # multi-start robustness
    rng = np.random.default_rng(7)
    n_ok = n_same = d_ok = d_same = 0
    for _ in range(20):
        xs = x0.copy()
        xs[SL["ms"]] *= rng.uniform(0.3, 2.0, NPC); xs[SL["mr"]] *= rng.uniform(0.3, 2.0, NPC)
        xs[SL["Ts"]] += rng.uniform(-2, 2, NC); xs[SL["Tr"]] += rng.uniform(-2, 2, NC)
        xs[SL["n"]] = rng.uniform(0.6, 1.1, 3);
        xv, _, okv = newton(unified_res, xs, np.arange(NX))
        n_ok += okv
        n_same += okv and float(np.abs(xv - xu).max()) < 1e-4
        xv, _, okv = newton(unified_res, xs, np.arange(NX), maxit=80, damped=True)
        d_ok += okv
        d_same += okv and float(np.abs(xv - xu).max()) < 1e-4
    figs =make_figures(hu, hc, vm0, su["vm"], vm_nom, vm_noge, su)

    res = {
        "case": "case_cooling_net_kimi",
        "status": None,
        "title_zh": "区域供冷小温差：电冷联合能流计算的仿真验证",
        "system_zh": "按问题描述构建的园区区域供冷管网：14 节点、14 根供水管与对称回水管（含 1 个环），总长 6.85 km，"
                     "10 个冷用户共 14 MW，供/回水 6/11 ℃；冷源 3 处：冷热电三联供（2 MW 燃气内燃机余热驱动吸收式制冷 "
                     f"{Q_A / 1e6:.2f} MW）、电制冷机 1（平衡冷源）、电制冷机 2（定出力 6 MW），各配变频水泵。"
                     "配电网为 IEEE 33 节点 12.66 kV 馈线（Baran–Wu 标准算例），三联供接母线 6，电制冷机 1、2 接母线 24、29。",
        "method_zh": "统一牛顿法：供回水管网质量守恒、Darcy 压降、水泵扬程曲线（含转速）、最不利用户压差控制、"
                     "管道吸热精确指数式、节点混合、用户冷量方程、冷站冷量（含水泵机械功转化的热量）与配电网交流潮流"
                     "共 163 个方程联立；电制冷机按部分负荷 COP 曲线和功率因数接入母线，水泵电功率计及电机与变频器效率；"
                     "管段流向按 Tang 和 Huang（2019）的活动方程处理。",
        "baseline_zh": "顺序法（先算冷网，再把冷站电功率作为负荷算潮流）作交叉校核；"
                       "简化估算（忽略管道吸热和水泵，电制冷机按额定 COP）作对照。",
        "assumptions_zh": [
            "管网拓扑、管长、用户冷量分布为代表性假设；管径按设计流速 1.5 m/s 从 DN200–DN800 选取。",
            "土壤温度 26 ℃；保温管吸热系数 0.24–0.58 W/(m·K)（随管径）；摩阻按完全粗糙区公式（ε=0.1 mm）取常数，不计局部阻力。",
            "水泵：额定扬程 30 m，H=1.25H_r·n²−0.25H_r(Q/Q_r)²，峰值效率 0.82，电机与变频器效率 0.93×0.96；"
            "轴功率全部转化为水的热量，计入冷站负荷。",
            "电制冷机额定 7 MW、COP 5.5，部分负荷耗电比 0.1+0.4·PLR+0.5·PLR²，功率因数 0.88；"
            "吸收式制冷 COP 0.75、可回收余热为发电量的 1.1 倍、辅机耗电为冷量的 2%。",
            "最不利用户（节点 13）供回水压差控制在 10 m 水柱；电制冷机 1 承担平衡冷量；回水定压点在电制冷机 1 处 0.2 MPa。",
            "IEEE 33 节点数据取自 MATPOWER case33bw（BSD-3）；变电站母线电压取 1.03 p.u.（有载调压设定，原算例为 1.0）；"
            "燃气内燃机按单位功率因数发电；冷站接入母线为假设。",
            "稳态峰值工况；不含管网与设备动态。",
        ],
        "metrics": [
            {"name_zh": "统一牛顿迭代次数", "value": len(hu) - 1, "unit": "次", "note_zh": f"163 个方程，最终尺度化残差 {hu[-1]:.1e}"},
            {"name_zh": "冷水总质量流量", "value": round(su["mtot"], 1), "unit": "kg/s", "note_zh": "答案按 5 ℃ 温差估算约 670 kg/s"},
            {"name_zh": "管道吸热（供水 / 回水）", "value": f"{su['gain_s'] / 1e3:.0f} / {su['gain_r'] / 1e3:.0f}", "unit": "kW",
             "note_zh": f"合计占用户冷量 {su['gain'] / QL.sum() * 100:.2f}%"},
            {"name_zh": "水泵轴功率（全部进入冷水）", "value": round(su["shaft"].sum() / 1e3, 1), "unit": "kW",
             "note_zh": f"占用户冷量 {su['shaft'].sum() / QL.sum() * 100:.2f}%；水泵电功率 {su['pel'].sum() / 1e3:.0f} kW"},
            {"name_zh": "冷源总出力 / 用户冷量", "value": f"{su['qP'].sum() / 1e6:.3f} / {QL.sum() / 1e6:.1f}", "unit": "MW",
             "note_zh": "冷损与泵热由电制冷机 1 承担"},
            {"name_zh": "电制冷机 1 / 2 电功率", "value": f"{su['pB'] / 1e6:.3f} / {su['pC'] / 1e6:.3f}", "unit": "MW",
             "note_zh": f"部分负荷率 {su['plr'][1]:.2f} / {su['plr'][2]:.2f}"},
            {"name_zh": "冷站新增用电（完整模型 / 简化估算）", "value": f"{el_full / 1e6:.3f} / {el_nom / 1e6:.3f}", "unit": "MW",
             "note_zh": f"简化估算低估 {(el_full - el_nom) / el_full * 100:.1f}%"},
            {"name_zh": "馈线最低电压：无冷站 / 完整模型 / 简化估算", "value":
                f"{vm0.min():.4f} / {su['vm'].min():.4f} / {vm_nom.min():.4f}", "unit": "p.u.",
             "note_zh": f"最低点母线 {int(np.argmin(su['vm']) + 1)}；不计燃气内燃机发电时 {vm_noge.min():.4f}"},
            {"name_zh": "电制冷机所在母线 24 / 29 电压降低", "value":
                f"{(vm0[23] - su['vm'][23]) * 100:.2f} / {(vm0[28] - su['vm'][28]) * 100:.2f}", "unit": "%",
             "note_zh": "相对无冷站工况"},
            {"name_zh": "馈线有功损耗：无冷站 / 完整模型 / 简化估算", "value":
                f"{loss0 * 1e3:.1f} / {su['loss'] * 1e3:.1f} / {loss_nom * 1e3:.1f}", "unit": "kW", "note_zh": ""},
            {"name_zh": "最不利用户压差 / 用户最小压差", "value": f"{su['dpu'][list(LN).index(CRIT)]:.2f} / {su['dpu'].min():.2f}",
             "unit": "m", "note_zh": f"水泵转速比 {', '.join(f'{v:.3f}' for v in su['n'])}"},
            {"name_zh": "用户供水温度范围", "value": f"{su['Tsu'].min():.3f}–{su['Tsu'].max():.3f}", "unit": "℃",
             "note_zh": "出站 6 ℃，沿程吸热与泵热使其升高"},
            {"name_zh": "消融：不计管道吸热 / 水泵定效率 0.82 时的冷站用电", "value":
                f"{abl['no_gain'][1] / 1e6:.3f} / {abl['fixed_eta'][1] / 1e6:.3f}", "unit": "MW",
             "note_zh": f"相对完整模型 {(abl['no_gain'][1] - el_full) / 1e3:+.0f} / {(abl['fixed_eta'][1] - el_full) / 1e3:+.0f} kW"},
            {"name_zh": "变电站电压提高到 1.05 p.u. 时馈线最低电压", "value": round(float(abl['vs105'][2]), 4), "unit": "p.u.",
             "note_zh": "有载调压的一种缓解措施，最高电压 1.05"},
            {"name_zh": "多初值收敛：普通牛顿 / 阻尼牛顿", "value": f"{n_same} / {d_same}", "unit": "组（共 20）",
             "note_zh": "冷网流量取 0.3–2 倍、温度 ±2 ℃、泵转速 0.6–1.1 随机初值，电网平启动；计收敛到同一解的组数"},
            {"name_zh": "统一法与顺序法的差异", "value": r6(max(diff_uv, diff_x)), "unit": "p.u. 或 SI",
             "note_zh": "冷站负荷按恒功率处理时二者应一致"},
        ],
        "checks": [],
        "conclusion_zh": "",
        "figures": figs,
        "runtime_s": None,
        "python": platform.python_version(),
        "packages": {"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": __import__("matplotlib").__version__},
        "details": {"pipe_D_m": [r6(d) for d in D], "plant_duty_MW": [r6(q / 1e6) for q in su["qP"]],
                    "pump_head_m": [r6(h) for h in su["H"]], "pump_eta": [r6(e) for e in su["eta"]],
                    "vm_full": [r6(v) for v in su["vm"]], "vm_base": [r6(v) for v in vm0]},
    }
    checks = [
        ("统一牛顿收敛", oku and okc, f"统一法 {len(hu) - 1} 次、冷网单独 {len(hc) - 1} 次迭代，残差 < 1e-10"),
        ("统一法与顺序法一致", max(diff_uv, diff_x) < 1e-6, f"最大差 {max(diff_uv, diff_x):.1e}"),
        ("冷量守恒", abs(su["bal"]) < 1e-6, f"冷源 − 用户 − 管道吸热 − 泵热 = {su['bal']:.1e} MW"),
        ("用户压差满足", su["dpu"].min() >= DP_SET - 1e-6, f"最小 {su['dpu'].min():.2f} m（设定 {DP_SET} m）"),
        ("设备运行范围", bool(np.all((su["n"] > 0.5) & (su["n"] < 1.1)) and np.all((su["plr"] > 0.2) & (su["plr"] <= 1.0))),
         f"水泵转速比 {su['n'].min():.2f}–{su['n'].max():.2f}，冷机负荷率 {su['plr'].min():.2f}–{su['plr'].max():.2f}"),
        ("多初值未出现多解", n_same == n_ok and d_same == d_ok,
         f"普通牛顿 {n_ok} 组、阻尼牛顿 {d_ok} 组收敛，全部收敛到同一解"),
        ("消融各工况收敛", all(v[0] for v in abl.values()), "不计吸热、定泵效率、变电站 1.05 p.u. 三个工况"),
    ]
    res["checks"] = [{"name_zh": a, "ok": bool(b), "detail_zh": c} for a, b, c in checks]
    res["status"] = "pass" if all(c["ok"] for c in res["checks"]) else "partial"
    res["conclusion_zh"] = (
        f"在按问题描述构建的 14 MW、5 ℃ 温差供冷网与 IEEE 33 节点馈线上，统一牛顿法 {len(hu) - 1} 次迭代收敛，"
        f"与顺序法结果一致（差 {max(diff_uv, diff_x):.0e}），冷量守恒误差 {abs(su['bal']):.0e} MW。"
        f"冷水总流量 {su['mtot']:.0f} kg/s；管道吸热 {su['gain'] / 1e3:.0f} kW、水泵热 {su['shaft'].sum() / 1e3:.0f} kW，"
        f"合计占用户冷量 {(su['gain'] + su['shaft'].sum()) / QL.sum() * 100:.1f}%，用户供水升至 {su['Tsu'].max():.2f} ℃。"
        f"冷站新增用电 {el_full / 1e6:.2f} MW，简化估算低估 {(el_full - el_nom) / el_full * 100:.1f}%；"
        f"馈线最低电压由 {vm0.min():.3f} 降到 {su['vm'].min():.3f} p.u.（母线 {int(np.argmin(su['vm']) + 1)}）"
        + ("，低于 GB/T 12325 的 −7% 限值（0.93 p.u.）" if su["vm"].min() < 0.93 else "")
        + f"，变电站电压调到 1.05 p.u. 后回升到 {abl['vs105'][2]:.3f} p.u.；"
        f"馈线损耗由 {loss0 * 1e3:.0f} kW 增到 {su['loss'] * 1e3:.0f} kW。冷站按恒功率负荷处理时冷网对电网为单向影响；"
        "结论基于所列假设，园区实际拓扑、设备曲线和接入母线确定后需重算。")
    res["runtime_s"] = round(time.perf_counter() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps({k: res[k] for k in ("status", "metrics", "checks", "conclusion_zh")}, ensure_ascii=False, indent=1))


def make_figures(hu, hc, vm0, vmf, vmn, vmg, su):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
    (HERE / "figures").mkdir(exist_ok=True)
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 3.0), gridspec_kw={"width_ratios": [1.5, 1]})
    b = np.arange(1, NB + 1)
    ax[0].plot(b, vm0, "k-o", ms=2.5, lw=1, label="No cooling plant")
    ax[0].plot(b, vmf, "-s", color="tab:red", ms=2.5, lw=1, label="Full coupled model")
    ax[0].plot(b, vmn, "--", color="tab:blue", lw=1, label="Simplified estimate")
    ax[0].axhline(0.93, color="0.5", ls=":", lw=0.8)
    ax[0].text(19.5, 0.9315, "0.93 p.u. limit", fontsize=8, color="0.35")
    ax[0].text(6, 1.024, "A: CCHP, B/C: chillers", fontsize=8)
    for pl, bb in BUS_OF.items():
        ax[0].annotate(pl, (bb, vmf[bb - 1]), xytext=(0, -12), textcoords="offset points", ha="center", fontsize=8)
    ax[0].set_xlabel("Bus"); ax[0].set_ylabel("Voltage (p.u.)"); ax[0].legend(fontsize=8, frameon=False, loc="lower left")
    ax[0].grid(True, lw=0.3); ax[0].set_xlim(1, NB)
    ax[1].semilogy(range(len(hu)), np.maximum(hu, 1e-16), "k-o", ms=3, lw=1, label="Unified Newton")
    ax[1].semilogy(range(len(hc)), np.maximum(hc, 1e-16), "s--", color="tab:blue", ms=3, lw=1, label="Cooling only")
    ax[1].set_xlabel("Iteration"); ax[1].set_ylabel("Scaled residual (inf-norm)"); ax[1].legend(fontsize=8, frameon=False)
    ax[1].grid(True, lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/voltage_convergence.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(4.6, 3.0))
    lab = ["Users", "Pipe gain\n(supply)", "Pipe gain\n(return)", "Pump heat"]
    val = [QL.sum() / 1e6, su["gain_s"] / 1e6, su["gain_r"] / 1e6, su["shaft"].sum() / 1e6]
    ax.bar(range(4), val, color=["#e6e6e6", "#cfe0f3", "#cfe0f3", "#f6d5b8"], edgecolor="k", lw=0.6)
    for i, v in enumerate(val):
        ax.text(i, v, f"{v:.3f}" if i else f"{v:.1f}", ha="center", va="bottom", fontsize=8)
    ax.set_yscale("log"); ax.set_ylim(0.01, 40)
    ax.set_xticks(range(4)); ax.set_xticklabels(lab, fontsize=8); ax.set_ylabel("Cooling duty (MW, log scale)")
    ax.grid(True, axis="y", lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/cooling_balance.png", dpi=160); plt.close(fig)
    return ["figures/voltage_convergence.png", "figures/cooling_balance.png"]


if __name__ == "__main__":
    main()
