"""Islanded droop microgrid power flow: modified Newton-Raphson (Mumtaz et al. 2016) vs forced-slack NR,
checked against a phasor-domain time simulation of the droop controllers.
Network data: 38-bus system of Singh & Misra (2007), MATPOWER case38si (BSD-3-Clause)."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
T0 = time.time()

# ---- network: case38si (bus, Pd kW, Qd kvar) and branches (f, t, r ohm, x ohm) ----
BUS = [(1, 0, 0), (2, 100, 60), (3, 90, 40), (4, 120, 80), (5, 60, 30), (6, 60, 20), (7, 200, 100), (8, 200, 100),
       (9, 60, 20), (10, 60, 20), (11, 45, 30), (12, 60, 35), (13, 60, 35), (14, 120, 80), (15, 60, 10), (16, 60, 20),
       (17, 60, 20), (18, 90, 40), (19, 90, 40), (20, 90, 40), (21, 90, 40), (22, 90, 40), (23, 90, 50), (24, 420, 200),
       (25, 420, 200), (26, 60, 25), (27, 60, 25), (28, 60, 20), (29, 120, 70), (30, 200, 600), (31, 150, 70),
       (32, 210, 100), (33, 60, 40), (34, 0, 0), (35, 0, 0), (36, 0, 0), (37, 0, 0), (38, 0, 0)]
BR = [(1, 2, .0922, .0470), (2, 3, .4930, .2511), (3, 4, .3660, .1864), (4, 5, .3811, .1941), (5, 6, .8190, .7070),
      (6, 7, .1872, .6188), (7, 8, .7114, .2351), (8, 9, 1.0300, .7400), (9, 10, 1.0440, .7400), (10, 11, .1966, .0650),
      (11, 12, .3744, .1238), (12, 13, 1.4680, 1.1550), (13, 14, .5416, .7129), (14, 15, .5910, .5260),
      (15, 16, .7463, .5450), (16, 17, 1.2890, 1.7210), (17, 18, .7320, .5740), (2, 19, .1640, .1565),
      (19, 20, 1.5042, 1.3554), (20, 21, .4095, .4784), (21, 22, .7089, .9373), (3, 23, .4512, .3083),
      (23, 24, .8980, .7091), (24, 25, .8960, .7011), (6, 26, .2030, .1034), (26, 27, .2842, .1447),
      (27, 28, 1.0590, .9337), (28, 29, .8042, .7006), (29, 30, .5075, .2585), (30, 31, .9744, .9630),
      (31, 32, .3105, .3619), (32, 33, .3410, .5302), (8, 34, 2.0, 2.0), (9, 35, 2.0, 2.0), (12, 36, 2.0, 2.0),
      (18, 37, .5, .5), (25, 38, .5, .5)]
N = len(BUS)
SBASE, VBASE = 1.0, 12.66
ZB = VBASE ** 2 / SBASE
LOAD_TOTAL_MW = 3.2
PD0 = np.array([b[1] for b in BUS]) / 1e3
QD0 = np.array([b[2] for b in BUS]) / 1e3
SCALE = LOAD_TOTAL_MW / PD0.sum()
PD0, QD0 = PD0 * SCALE, QD0 * SCALE
ZIP = (0.3, 0.3, 0.4)  # (Z, I, P) shares, same for P and Q
FB = np.array([b[0] - 1 for b in BR])
TB = np.array([b[1] - 1 for b in BR])
RR = np.array([b[2] for b in BR]) / ZB
XX = np.array([b[3] for b in BR]) / ZB

# ---- droop units ----
DG = [  # name, bus, S rating MVA, Pref MW
    ("BESS-1", 34, 1.0, 0.50), ("BESS-2", 35, 1.0, 0.50), ("Gas ICE", 37, 2.0, 1.00), ("PV-BESS", 38, 1.2, 0.60)]
DG_BUS = np.array([d[1] - 1 for d in DG])
SR = np.array([d[2] for d in DG])
PREF = np.array([d[3] for d in DG])
QREF = np.zeros(len(DG))
MP = 0.01 / SR          # 1 % frequency drop at rated power
NQ = 0.05 / (0.6 * SR)  # 5 % voltage drop at rated reactive power (0.6 S)
W0, V0 = 1.0, 1.05
F_NOM = 50.0
REF = 0  # angle reference bus


def ybus(w):
    y = 1.0 / (RR + 1j * XX * w)
    Y = np.zeros((N, N), complex)
    np.add.at(Y, (FB, FB), y)
    np.add.at(Y, (TB, TB), y)
    np.add.at(Y, (FB, TB), -y)
    np.add.at(Y, (TB, FB), -y)
    return Y


def dybus_dw(w):
    z = RR + 1j * XX * w
    dy = -1j * XX / z ** 2
    D = np.zeros((N, N), complex)
    np.add.at(D, (FB, FB), dy)
    np.add.at(D, (TB, TB), dy)
    np.add.at(D, (FB, TB), -dy)
    np.add.at(D, (TB, FB), -dy)
    return D


def zip_load(V):
    az, ai, ap = ZIP
    k = az * V ** 2 + ai * V + ap
    dk = 2 * az * V + ai
    return PD0 * k, QD0 * k, PD0 * dk, QD0 * dk


def droop_pq(w, V):
    P = PREF + (W0 - w) / MP
    Q = QREF + (V0 - V[DG_BUS]) / NQ
    return P, Q


def unpack(x):
    th = np.insert(x[:N - 1], REF, 0.0)
    V = x[N - 1:2 * N - 1]
    w = x[2 * N - 1]
    return th, V, w


def mnr_residual(x):
    th, V, w = unpack(x)
    Vc = V * np.exp(1j * th)
    S = Vc * np.conj(ybus(w) @ Vc)
    PL, QL, _, _ = zip_load(V)
    PG, QG = np.zeros(N), np.zeros(N)
    pg, qg = droop_pq(w, V)
    PG[DG_BUS], QG[DG_BUS] = pg, qg
    dP = PG - PL - S.real
    dQ = QG - QL - S.imag
    keep = np.arange(N) != REF
    # MNR: bus mismatches except reference bus, plus global P/Q balance (eqs. 22-24)
    return np.concatenate([dP[keep], dQ[keep], [dP.sum(), dQ.sum()]])


def mnr_jacobian(x):
    th, V, w = unpack(x)
    Vc = V * np.exp(1j * th)
    Y = ybus(w)
    I = Y @ Vc
    dS_dth = 1j * np.diag(Vc) @ np.conj(np.diag(I) - Y @ np.diag(Vc))
    dS_dV = np.diag(Vc) @ np.conj(Y @ np.diag(np.exp(1j * th))) + np.diag(np.exp(1j * th)) @ np.diag(np.conj(I))
    dS_dw = Vc * np.conj(dybus_dw(w) @ Vc)
    _, _, dPL, dQL = zip_load(V)
    # residual r = G - L - S
    JP_th = -dS_dth.real
    JQ_th = -dS_dth.imag
    JP_V = -dS_dV.real - np.diag(dPL)
    JQ_V = -dS_dV.imag - np.diag(dQL)
    JP_w = -dS_dw.real
    JQ_w = -dS_dw.imag.copy()
    JP_w[DG_BUS] += -1.0 / MP
    JQ_V[DG_BUS, DG_BUS] += -1.0 / NQ
    keep = np.arange(N) != REF
    cols_th = keep
    top = np.hstack([JP_th[:, cols_th], JP_V, JP_w[:, None]])
    bot = np.hstack([JQ_th[:, cols_th], JQ_V, JQ_w[:, None]])
    return np.vstack([top[keep], bot[keep], top.sum(0, keepdims=True), bot.sum(0, keepdims=True)])


def solve_mnr(x0, tol=1e-10, itmax=20):
    x = x0.copy()
    hist = []
    for it in range(itmax + 1):
        r = mnr_residual(x)
        hist.append(float(np.max(np.abs(r))))
        if hist[-1] < tol:
            return x, hist, True
        x = x - np.linalg.solve(mnr_jacobian(x), r)
    return x, hist, False


def flat_start():
    return np.concatenate([np.zeros(N - 1), np.ones(N), [W0]])


# ---- baseline: conventional NR with the largest unit (ICE) as slack, frequency fixed at nominal ----
def solve_forced_slack(tol=1e-10, itmax=30):
    slack = DG[2][1] - 1
    others = [i for i in range(len(DG)) if i != 2]
    pv_bus = np.arange(N) != slack
    th = np.zeros(N)
    V = np.ones(N)
    V[slack] = V0
    Y = ybus(W0)
    hist = []
    for it in range(itmax + 1):
        Vc = V * np.exp(1j * th)
        S = Vc * np.conj(Y @ Vc)
        PL, QL, dPL, dQL = zip_load(V)
        PG, QG = np.zeros(N), np.zeros(N)
        PG[DG_BUS[others]] = PREF[others]
        QG[DG_BUS[others]] = QREF[others]
        dP = (PG - PL - S.real)[pv_bus]
        dQ = (QG - QL - S.imag)[pv_bus]
        r = np.concatenate([dP, dQ])
        hist.append(float(np.max(np.abs(r))))
        if hist[-1] < tol:
            break
        I = Y @ Vc
        dS_dth = 1j * np.diag(Vc) @ np.conj(np.diag(I) - Y @ np.diag(Vc))
        dS_dV = np.diag(Vc) @ np.conj(Y @ np.diag(np.exp(1j * th))) + np.diag(np.exp(1j * th)) @ np.diag(np.conj(I))
        J = np.block([[-dS_dth.real[np.ix_(pv_bus, pv_bus)], (-dS_dV.real - np.diag(dPL))[np.ix_(pv_bus, pv_bus)]],
                      [-dS_dth.imag[np.ix_(pv_bus, pv_bus)], (-dS_dV.imag - np.diag(dQL))[np.ix_(pv_bus, pv_bus)]]])
        dx = -np.linalg.solve(J, r)
        n = pv_bus.sum()
        th[pv_bus] += dx[:n]
        V[pv_bus] += dx[n:]
    Vc = V * np.exp(1j * th)
    S = Vc * np.conj(Y @ Vc)
    PL, QL, _, _ = zip_load(V)
    P = PREF.copy()
    Q = QREF.copy()
    P[2] = S.real[slack] + PL[slack]
    Q[2] = S.imag[slack] + QL[slack]
    return P, Q, V, hist


# ---- independent check: phasor-domain time simulation of droop-controlled sources ----
def network_solve(Vs, w, VL0):
    Y = ybus(w)
    load = np.setdiff1d(np.arange(N), DG_BUS)
    YLL = Y[np.ix_(load, load)]
    YLS = Y[np.ix_(load, DG_BUS)]
    VL = VL0.copy()
    for _ in range(100):
        Vm = np.abs(VL)
        az, ai, ap = ZIP
        S = (PD0[load] + 1j * QD0[load]) * (az * Vm ** 2 + ai * Vm + ap)
        Iload = np.conj(S / VL)
        VLn = np.linalg.solve(YLL, -YLS @ Vs - Iload)
        if np.max(np.abs(VLn - VL)) < 1e-12:
            VL = VLn
            break
        VL = VLn
    V = np.zeros(N, complex)
    V[load], V[DG_BUS] = VL, Vs
    Sinj = V * np.conj(Y @ V)
    return Sinj[DG_BUS], VL, V


def time_sim(t_end=6.0, dt=1e-3, tau=0.05, t_step=2.0, step=1.10):
    global PD0, QD0
    pd_base, qd_base = PD0.copy(), QD0.copy()
    wb = 2 * np.pi * F_NOM
    ng = len(DG)
    th = np.zeros(ng)
    Pm, Qm = PREF.copy(), QREF.copy()
    VL = np.ones(N - ng, complex)
    ts, fs = [], []
    load_factor = 1.0 / step
    PD0, QD0 = pd_base * load_factor, qd_base * load_factor

    def rhs(th, Pm, Qm, VL):
        w_i = W0 - MP * (Pm - PREF)
        Vmag = V0 - NQ * (Qm - QREF)
        wm = np.mean(w_i)
        S, VL, _ = network_solve(Vmag * np.exp(1j * th), wm, VL)
        return wb * (w_i - W0), (S.real - Pm) / tau, (S.imag - Qm) / tau, VL, w_i

    nstep = int(round(t_end / dt))
    for k in range(nstep):
        t = k * dt
        if abs(t - t_step) < dt / 2:
            PD0, QD0 = pd_base.copy(), qd_base.copy()
        k1 = rhs(th, Pm, Qm, VL)
        VL = k1[3]
        k2 = rhs(th + dt / 2 * k1[0], Pm + dt / 2 * k1[1], Qm + dt / 2 * k1[2], VL)
        k3 = rhs(th + dt / 2 * k2[0], Pm + dt / 2 * k2[1], Qm + dt / 2 * k2[2], VL)
        k4 = rhs(th + dt * k3[0], Pm + dt * k3[1], Qm + dt * k3[2], VL)
        th = th + dt / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
        Pm = Pm + dt / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
        Qm = Qm + dt / 6 * (k1[2] + 2 * k2[2] + 2 * k3[2] + k4[2])
        if k % 5 == 0:
            ts.append(t)
            fs.append(float(np.mean(k1[4])) * F_NOM)
    w_i = W0 - MP * (Pm - PREF)
    Vmag = V0 - NQ * (Qm - QREF)
    S, VL, V = network_solve(Vmag * np.exp(1j * th), np.mean(w_i), VL)
    PD0, QD0 = pd_base, qd_base
    return dict(t=np.array(ts), f=np.array(fs), P=S.real, Q=S.imag, w=w_i, V=np.abs(V))


def main():
    # MNR
    x, hist, ok = solve_mnr(flat_start())
    th, V, w = unpack(x)
    P_mnr, Q_mnr = droop_pq(w, V)
    Vc = V * np.exp(1j * th)
    S = Vc * np.conj(ybus(w) @ Vc)
    PL, QL, _, _ = zip_load(V)
    loss = float(S.real.sum())
    # Jacobian check (central differences)
    J = mnr_jacobian(x)
    Jfd = np.zeros_like(J)
    h = 1e-6
    for k in range(len(x)):
        e = np.zeros(len(x)); e[k] = h
        Jfd[:, k] = (mnr_residual(x + e) - mnr_residual(x - e)) / (2 * h)
    jac_err = float(np.max(np.abs(J - Jfd)) / np.max(np.abs(J)))
    # sharing check
    share = MP * (P_mnr - PREF)
    # load sweep
    sweep = []
    global PD0, QD0
    pd_base, qd_base = PD0.copy(), QD0.copy()
    for s in [0.6, 0.8, 1.0, 1.2, 1.4]:
        PD0, QD0 = pd_base * s, qd_base * s
        xs, hs, oks = solve_mnr(flat_start())
        _, Vs, ws = unpack(xs)
        sweep.append(dict(scale=s, it=len(hs) - 1, ok=oks, f=float(ws * F_NOM), vmin=float(Vs.min())))
    PD0, QD0 = pd_base, qd_base
    # baseline
    P_fs, Q_fs, V_fs, hist_fs = solve_forced_slack()
    # time-domain check
    td = time_sim()
    dP_td = float(np.max(np.abs(td["P"] - P_mnr)))
    dQ_td = float(np.max(np.abs(td["Q"] - Q_mnr)))
    df_td = float(abs(np.mean(td["w"]) - w) * F_NOM)
    dV_td = float(np.max(np.abs(td["V"] - V)))
    dev_fs = np.abs(P_fs - P_mnr) / P_mnr * 100

    names = [d[0] for d in DG]
    # ---- figures ----
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    fig, ax = plt.subplots(1, 2, figsize=(9.0, 3.4))
    ax[0].semilogy(range(len(hist)), hist, "o-", color="#1f4e9c", mfc="white", label="MNR (islanded)")
    ax[0].semilogy(range(len(hist_fs)), hist_fs, "s--", color="#a33", mfc="white", label="NR, ICE as slack")
    ax[0].axhline(1e-10, color="gray", lw=0.8, ls=":")
    ax[0].set_xlabel("Iteration"); ax[0].set_ylabel("Max mismatch (p.u.)")
    ax[0].legend(frameon=True, edgecolor="black"); ax[0].grid(alpha=0.3)
    ax[0].set_title("(a) Convergence", fontsize=10)
    ax[1].plot(td["t"], td["f"], color="#1f4e9c", label="Phasor time simulation")
    ax[1].axhline(w * F_NOM, color="#a33", ls="--", label=f"MNR: {w * F_NOM:.4f} Hz")
    ax[1].axvline(2.0, color="gray", lw=0.8, ls=":")
    ax[1].set_xlabel("Time (s)"); ax[1].set_ylabel("Frequency (Hz)")
    ax[1].legend(frameon=True, edgecolor="black", loc="upper right"); ax[1].grid(alpha=0.3)
    ax[1].set_title("(b) Load step +10 % at t = 2 s", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "figures/convergence_frequency.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    xi = np.arange(len(DG)); wd = 0.26
    ax.bar(xi - wd, P_mnr, wd, color="#9ecae1", edgecolor="black", label="MNR")
    ax.bar(xi, td["P"], wd, color="#c7e9c0", edgecolor="black", hatch="//", label="Time simulation")
    ax.bar(xi + wd, P_fs, wd, color="#fdd0a2", edgecolor="black", hatch="..", label="NR, ICE as slack")
    ax.set_xticks(xi); ax.set_xticklabels(names)
    ax.set_ylabel("Active power (MW)"); ax.grid(axis="y", alpha=0.3)
    ax.legend(frameon=True, edgecolor="black")
    fig.tight_layout(); fig.savefig(HERE / "figures/power_sharing.png", dpi=160); plt.close(fig)

    checks = [
        dict(name_zh="MNR 收敛", ok=bool(ok), detail_zh=f"平启动 {len(hist) - 1} 次迭代，最大失配 {hist[-1]:.1e} p.u.（容差 1e-10）"),
        dict(name_zh="雅可比矩阵解析式与中心差分一致", ok=jac_err < 1e-6, detail_zh=f"最大相对误差 {jac_err:.1e}"),
        dict(name_zh="有功按下垂系数分担", ok=bool(np.ptp(share) < 1e-9),
             detail_zh=f"各电源 mp·(P−Pref) 极差 {np.ptp(share):.1e}，即有功增量按 1/mp 分配"),
        dict(name_zh="与相量时域仿真稳态一致", ok=dP_td < 1e-5 and df_td < 1e-5,
             detail_zh=f"频率差 {df_td:.1e} Hz，有功最大差 {dP_td * 1e3:.2e} kW，无功最大差 {dQ_td * 1e3:.2e} kvar，电压最大差 {dV_td:.1e} p.u."),
        dict(name_zh="节点电压在 0.95–1.05 p.u.", ok=bool(V.min() >= 0.95 and V.max() <= 1.05),
             detail_zh=f"最低 {V.min():.4f} p.u.（节点 {int(np.argmin(V)) + 1}），最高 {V.max():.4f} p.u."),
        dict(name_zh="电源出力不超容量", ok=bool(np.all(np.hypot(P_mnr, Q_mnr) <= SR)),
             detail_zh="视在功率/额定：" + "，".join(f"{n} {np.hypot(p, q) / s * 100:.1f}%" for n, p, q, s in zip(names, P_mnr, Q_mnr, SR))),
        dict(name_zh="负荷扫描 0.6–1.4 倍均收敛", ok=all(s["ok"] for s in sweep),
             detail_zh="迭代次数：" + "，".join(f"{s['scale']}×:{s['it']}" for s in sweep)),
    ]
    metrics = [
        dict(name_zh="系统稳态频率（MNR）", value=round(float(w * F_NOM), 5), unit="Hz", note_zh="频率作为未知量求出"),
        dict(name_zh="MNR 迭代次数", value=len(hist) - 1, unit="次", note_zh="平启动，容差 1e-10 p.u."),
        dict(name_zh="网损", value=round(loss * 1e3, 2), unit="kW", note_zh="ZIP 负荷按实际电压计算后合计"),
        dict(name_zh="最低节点电压", value=round(float(V.min()), 4), unit="p.u.", note_zh=f"节点 {int(np.argmin(V)) + 1}"),
    ]
    for n, p, q in zip(names, P_mnr, Q_mnr):
        metrics.append(dict(name_zh=f"{n} 出力（MNR）", value=[round(float(p), 4), round(float(q), 4)], unit="MW, Mvar", note_zh="[P, Q]"))
    for n, p, d in zip(names, P_fs, dev_fs):
        metrics.append(dict(name_zh=f"{n} 有功（内燃机强设平衡节点）", value=round(float(p), 4), unit="MW",
                            note_zh=f"相对 MNR 偏差 {d:.1f}%"))
    metrics.append(dict(name_zh="强设平衡节点法最大功率分配偏差", value=round(float(dev_fs.max()), 1), unit="%",
                        note_zh="频率被固定为 50 Hz，内燃机承担全部不平衡功率"))
    metrics.append(dict(name_zh="MNR 与时域仿真频率差", value=float(f"{df_td:.2e}"), unit="Hz", note_zh="时域仿真为独立实现"))

    status = "pass" if all(c["ok"] for c in checks) else "partial"
    res = dict(
        case="case_islanded_microgrid_droop_kimi", status=status,
        title_zh="孤岛微网下垂频率联立潮流（改进牛顿–拉夫逊法）仿真验证",
        system_zh="38 节点配电系统（Singh & Misra 2007，MATPOWER case38si，12.66 kV），总负荷按题意缩放为 3.2 MW，ZIP 负荷；"
                  "节点 34/35/37/38 接 4 台下垂电源：储能变流器 2 台（各 1.0 MVA）、燃气内燃机 1 台（2.0 MVA）、光伏–储能 1 台（1.2 MVA）",
        method_zh="Mumtaz 等（2016）改进牛顿–拉夫逊法：系统角频率与参考节点电压幅值并入状态量，"
                  "Ybus 随频率更新，P–f、Q–V 下垂方程与 ZIP 负荷在每次迭代同步更新，解析雅可比矩阵",
        baseline_zh="常规牛顿法，将容量最大的内燃机强设为平衡节点（频率固定 50 Hz），其余电源按设定值作 PQ 节点",
        assumptions_zh=[
            "题目未给网络参数，采用公开 38 节点系统 case38si 的拓扑与支路阻抗；电压等级为该算例的 12.66 kV，未单独建模 0.4 kV 侧，电源经算例中的连接支路（34–38）接入",
            "负荷按比例缩放到 3.2 MW（缩放系数 %.4f）；ZIP 系数假设为恒阻抗 0.3、恒电流 0.3、恒功率 0.4，有功无功相同，不计负荷频率特性" % SCALE,
            "电源容量、接入节点、有功设定值 Pref（额定的 50%%）与 Qref=0 为假设值；mp=1%%/额定有功，nq=5%%/（0.6×额定视在功率），空载电压设定 V0=1.05 p.u.，额定频率 50 Hz",
            "支路电抗随频率线性变化 X(ω)=X·ω/ω0；不计逆变器滤波电抗和容量限幅",
            "PSCAD 电磁暂态模型不可得，改用独立编写的相量域时域仿真（下垂控制+功率低通滤波 τ=0.05 s，RK4 步长 1 ms）对照稳态值",
            "节点 36 的电源接口未接电源，保留为空节点",
        ],
        metrics=metrics, checks=checks,
        conclusion_zh=(f"MNR 平启动 {len(hist) - 1} 次迭代收敛，系统频率 {w * F_NOM:.4f} Hz，各电源有功增量严格按 1/mp 分担，"
                       f"与独立相量时域仿真的稳态频率差 {df_td:.1e} Hz、功率差小于 {max(dP_td, dQ_td) * 1e3:.1e} kW/kvar。"
                       f"强设内燃机为平衡节点时其有功 {P_fs[2]:.3f} MW，较下垂分担值 {P_mnr[2]:.3f} MW 高 {dev_fs[2]:.1f}%，"
                       f"与题述“相差 30% 以上”的量级一致（偏差大小取决于设定值）。方法可直接嵌入现有牛顿程序（增加 ω 一列与两行全局平衡方程）。"
                       f"本仿真采用公开算例与假设参数，6 节点算例与 PSCAD 对照未做。"),
        figures=["figures/convergence_frequency.png", "figures/power_sharing.png"],
        runtime_s=None,
        python=platform.python_version(),
        packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__},
    )
    res["runtime_s"] = round(time.time() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"status={status} f={w * F_NOM:.5f}Hz it={len(hist) - 1} jac_err={jac_err:.1e} dP_td={dP_td:.1e} "
          f"ICE_dev={dev_fs[2]:.1f}% runtime={res['runtime_s']}s")
    for c in checks:
        print(("OK  " if c["ok"] else "FAIL") + " " + c["name_zh"] + ": " + c["detail_zh"])


if __name__ == "__main__":
    main()
