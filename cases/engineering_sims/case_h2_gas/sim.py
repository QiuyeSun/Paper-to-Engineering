"""Steady-state gas network flow with hydrogen blending and composition tracking (GasNetSim-style:
node full mixing, upstream composition in pipes, Peng-Robinson Z, Swamee-Jain friction, constant-energy demand).
Sequential hydraulic/composition solver, cross-checked with a fully coupled Newton solver; compared with a
uniform-blend single-composition model and with natural-gas-volume dispatch. Synthetic park network."""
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
RU = 8.314462
T_GAS = 288.15
P_ATM = 101325.0
P_STD, T_STD = 101325.0, 273.15
ROUGH = 0.05e-3
# components: CH4, C2H6, C3H8, N2, CO2, H2
COMP = ["CH4", "C2H6", "C3H8", "N2", "CO2", "H2"]
MW = np.array([16.043, 30.070, 44.097, 28.014, 44.010, 2.016]) * 1e-3
TC = np.array([190.56, 305.32, 369.83, 126.20, 304.13, 33.19])
PC = np.array([45.99, 48.72, 42.48, 33.98, 73.77, 13.13]) * 1e5
OMEGA = np.array([0.011, 0.099, 0.152, 0.037, 0.225, -0.216])
HHV_MOL = np.array([890.63, 1560.69, 2219.17, 0.0, 0.0, 285.83]) * 1e3   # J/mol (25 C reference)
MU = np.array([1.10, 0.92, 0.80, 1.76, 1.47, 0.88]) * 1e-5               # Pa s, 15 C
X_NG = np.array([0.920, 0.040, 0.010, 0.020, 0.010, 0.0])
X_H2 = np.array([0, 0, 0, 0, 0, 1.0])
V_STD_MOL = RU * T_STD / P_STD   # m3/mol, ideal gas at 0 C

# ---- synthetic park network (assumed) ----
P_GATE = 0.40e6 + P_ATM
P_MIN_USER = 0.20e6 + P_ATM
H2_MAX_USER = 0.20
WOBBE_RANGE = (45.66e6, 54.78e6)   # J/m3, HHV basis, 0 C / 101.325 kPa
NODES = 20
PIPES = [  # from, to, L m, inner diameter m
    (0, 1, 900, 0.125), (1, 2, 700, 0.10), (2, 3, 600, 0.10), (3, 4, 700, 0.08), (4, 5, 600, 0.08),
    (5, 1, 800, 0.10), (2, 6, 500, 0.065), (3, 7, 400, 0.065), (4, 8, 500, 0.065), (5, 9, 400, 0.065),
    (1, 10, 600, 0.08), (10, 11, 500, 0.08), (11, 12, 600, 0.065), (12, 13, 500, 0.065), (13, 10, 700, 0.065),
    (11, 14, 400, 0.05), (12, 15, 400, 0.05), (13, 16, 450, 0.05), (6, 17, 350, 0.05), (8, 18, 400, 0.05),
    (9, 19, 450, 0.05)]
FR = np.array([p[0] for p in PIPES]); TO = np.array([p[1] for p in PIPES])
LEN = np.array([p[2] for p in PIPES], float); DIA = np.array([p[3] for p in PIPES])
NP = len(PIPES)
USERS = {6: 3.1, 7: 2.6, 8: 3.9, 9: 2.6, 14: 2.1, 15: 2.6, 16: 2.3, 17: 2.1, 18: 2.6, 19: 3.1, 12: 1.6, 4: 1.3}  # MW (HHV)
E_DEM = np.zeros(NODES)
for k, v in USERS.items():
    E_DEM[k] = v * 1e6
H2_NODE = 5     # P2G injection point
GATE = 0


def pr_z(x, p, T=T_GAS):
    a = 0.45724 * RU ** 2 * TC ** 2 / PC
    b = 0.07780 * RU * TC / PC
    kap = 0.37464 + 1.54226 * OMEGA - 0.26992 * OMEGA ** 2
    al = (1 + kap * (1 - np.sqrt(T / TC))) ** 2
    ai = a * al
    am = np.sum(np.outer(x, x) * np.sqrt(np.outer(ai, ai)))
    bm = np.sum(x * b)
    A = am * p / (RU * T) ** 2
    B = bm * p / (RU * T)
    r = np.roots([1, -(1 - B), A - 3 * B ** 2 - 2 * B, -(A * B - B ** 2 - B ** 3)])
    r = r[np.abs(r.imag) < 1e-10].real
    return float(r.max())


def props(x):
    M = float(x @ MW)
    mu = float(np.sum(x * MU * np.sqrt(MW)) / np.sum(x * np.sqrt(MW)))
    hhv = float(x @ HHV_MOL)                      # J/mol
    hhv_v = hhv / V_STD_MOL                       # J/m3 (0 C, ideal)
    sg = M / 0.028964
    return M, mu, hhv, hhv_v, hhv_v / np.sqrt(sg)


def pipe_flow(p1, p2, x, d, L):
    """Molar flow (mol/s) from p1 to p2; general isothermal flow equation, Swamee-Jain friction."""
    M, mu, _, _, _ = props(x)
    pm = 2 / 3 * (p1 + p2 - p1 * p2 / (p1 + p2))
    Z = pr_z(x, pm)
    A = np.pi * d ** 2 / 4
    k0 = 16 * L * Z * RU / M * T_GAS / (np.pi ** 2 * d ** 5)   # (p1^2-p2^2) = f k0 m|m|
    dp2 = p1 ** 2 - p2 ** 2
    f = 0.02
    for _ in range(30):
        m = np.sign(dp2) * np.sqrt(abs(dp2) / (f * k0))
        re = max(abs(m) * d / (A * mu), 4000.0)
        fn = 0.25 / np.log10(ROUGH / (3.7 * d) + 5.74 / re ** 0.9) ** 2
        if abs(fn - f) < 1e-14:
            break
        f = fn
    return m / M


def mix(nflow, inj, demand_n):
    """Node full mixing: solve species balance for node compositions given pipe molar flows (signed, FR->TO)."""
    N = NODES
    Amat = np.zeros((N, N)); rhs = np.zeros((N, len(COMP)))
    out_tot = demand_n.copy()
    for j in range(NP):
        up, dn = (FR[j], TO[j]) if nflow[j] >= 0 else (TO[j], FR[j])
        q = abs(nflow[j])
        out_tot[up] += q
        Amat[dn, up] -= q
    for i in range(N):
        Amat[i, i] += out_tot[i]
    for node, n, xs in inj:
        rhs[node] += n * xs
    X = np.linalg.solve(Amat + np.eye(N) * 1e-30, rhs)
    return X / X.sum(1, keepdims=True)


def solve_hydraulics(X, dem_n_fn, p0, inj, tol=1e-6, itmax=50):
    """Newton on non-gate node pressures for given node compositions (pipes carry upstream composition)."""
    p = p0.copy()
    idx = np.arange(1, NODES)

    def residual(p):
        nf = np.array([pipe_flow(p[FR[j]], p[TO[j]], X[FR[j]] if p[FR[j]] >= p[TO[j]] else X[TO[j]], DIA[j], LEN[j]) for j in range(NP)])
        r = -dem_n_fn(X)
        for node, n, _ in inj:
            r[node] += n
        np.add.at(r, TO, nf)
        np.add.at(r, FR, -nf)
        return r[idx], nf

    for it in range(itmax):
        r, nf = residual(p)
        if np.max(np.abs(r)) < tol:
            return p, nf, it
        J = np.zeros((NODES - 1, NODES - 1))
        for k in range(NODES - 1):
            h = 1.0
            pp = p.copy(); pp[k + 1] += h
            J[:, k] = (residual(pp)[0] - r) / h
        p[1:] = p[1:] - np.linalg.solve(J, r)
    raise RuntimeError("hydraulic Newton did not converge")


def energy_demand_n(X):
    return np.array([E_DEM[i] / props(X[i])[2] if E_DEM[i] > 0 else 0.0 for i in range(NODES)])


def make_volume_demand_n():
    hhv_ng = props(X_NG)[2]
    nd = E_DEM / hhv_ng
    return lambda X: nd


def solve_sequential(r_blend, h2_nodes=(H2_NODE,), dem_fn=energy_demand_n, tol=1e-10, itmax=100):
    """GasNetSim-style outer loop: hydraulics for fixed composition, then composition update by node mixing."""
    X = np.tile(X_NG, (NODES, 1))
    p = np.full(NODES, P_GATE - 20e3); p[GATE] = P_GATE
    n_h2 = 0.0
    hist = []
    for it in range(itmax):
        inj = [(nd, n_h2 / len(h2_nodes), X_H2) for nd in h2_nodes]
        p, nf, _ = solve_hydraulics(X, dem_fn, p, inj)
        n_gate = sum(nf[j] for j in range(NP) if FR[j] == GATE) - sum(nf[j] for j in range(NP) if TO[j] == GATE)
        n_h2_new = r_blend / (1 - r_blend) * n_gate
        inj = [(nd, n_h2_new / len(h2_nodes), X_H2) for nd in h2_nodes] + [(GATE, n_gate, X_NG)]
        Xn = mix(nf, inj, dem_fn(X))
        dx = float(np.max(np.abs(Xn - X))) + abs(n_h2_new - n_h2) / max(n_gate, 1e-9)
        hist.append(dx)
        X, n_h2 = Xn, n_h2_new
        if dx < tol:
            break
    inj = [(nd, n_h2 / len(h2_nodes), X_H2) for nd in h2_nodes]
    p, nf, _ = solve_hydraulics(X, dem_fn, p, inj, tol=1e-9)
    return dict(p=p, nf=nf, X=X, n_h2=n_h2, n_gate=n_gate, hist=hist, it=len(hist))


def solve_coupled(r_blend, p_init, h_init, tol=1e-9, itmax=40):
    """Fully coupled Newton on [p (non-gate), h (H2 fraction at every node), n_h2] (single NG composition)."""
    nv = (NODES - 1) + NODES + 1

    def unpack(z):
        p = np.concatenate([[P_GATE], z[:NODES - 1]])
        h = z[NODES - 1:2 * NODES - 1]
        return p, h, z[-1]

    def comp(h):
        return (1 - h)[:, None] * X_NG[None, :] + h[:, None] * X_H2[None, :]

    def residual(z):
        p, h, nh2 = unpack(z)
        X = comp(h)
        nf = np.array([pipe_flow(p[FR[j]], p[TO[j]], X[FR[j]] if p[FR[j]] >= p[TO[j]] else X[TO[j]], DIA[j], LEN[j]) for j in range(NP)])
        dn = energy_demand_n(X)
        rm = -dn.copy(); rm[H2_NODE] += nh2
        np.add.at(rm, TO, nf); np.add.at(rm, FR, -nf)
        n_gate = -rm[GATE]  # gate supplies the imbalance
        # hydrogen balance at each node: inflow H2 = h_i * (total outflow incl. demand)
        hin = np.zeros(NODES); out = dn.copy()
        hin[H2_NODE] += nh2
        for j in range(NP):
            up, dw = (FR[j], TO[j]) if nf[j] >= 0 else (TO[j], FR[j])
            q = abs(nf[j]); out[up] += q; hin[dw] += q * h[up]
        rh = hin - h * out
        rb = nh2 - r_blend / (1 - r_blend) * n_gate
        return np.concatenate([rm[1:], rh, [rb]])

    z = np.concatenate([p_init[1:], h_init, [0.0]])
    z[-1] = r_blend / (1 - r_blend) * 1.0
    scale = np.concatenate([np.full(NODES - 1, 1e3), np.full(NODES, 1e-3), [1e-2]])
    hist = []
    for it in range(itmax):
        r = residual(z)
        hist.append(float(np.max(np.abs(r))))
        if hist[-1] < tol:
            break
        J = np.zeros((nv, nv))
        for k in range(nv):
            dz = np.zeros(nv); dz[k] = scale[k] * 1e-4
            J[:, k] = (residual(z + dz) - residual(z - dz)) / (2 * dz[k])
        z = z - np.linalg.solve(J, r)
    p, h, nh2 = unpack(z)
    return dict(p=p, h=h, n_h2=nh2, hist=hist, it=len(hist) - 1)


def user_table(sol):
    rows = []
    for i in sorted(USERS):
        M, mu, hhv, hhv_v, wi = props(sol["X"][i])
        dn = E_DEM[i] / hhv
        rows.append(dict(node=i, p=sol["p"][i], h2=sol["X"][i][5], wi=wi, hhv_v=hhv_v, q_std=dn * V_STD_MOL * 3600))
    return rows


def main():
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    blends = [0.0, 0.05, 0.10, 0.15, 0.20]
    seq = {r: solve_sequential(r) for r in blends}
    r20 = seq[0.20]
    X20 = r20["X"]
    # coupled cross-check at 20 %
    cp = solve_coupled(0.20, seq[0.15]["p"], seq[0.15]["X"][:, 5])
    dp_cross = float(np.max(np.abs(cp["p"] - r20["p"])))
    dh_cross = float(np.max(np.abs(cp["h"] - X20[:, 5])))
    # conservation at 20 %
    nf = r20["nf"]
    dem_n = energy_demand_n(X20)
    bal = -dem_n.copy(); bal[H2_NODE] += r20["n_h2"]; bal[GATE] += r20["n_gate"]
    np.add.at(bal, TO, nf); np.add.at(bal, FR, -nf)
    mass_res = float(np.max(np.abs(bal)))
    h2_in = r20["n_h2"]
    h2_out = float(np.sum(dem_n * X20[:, 5]))
    e_del = float(np.sum(dem_n * np.array([props(X20[i])[2] for i in range(NODES)])))
    # baselines at 20 %
    x_uni = 0.8 * X_NG + 0.2 * X_H2
    # uniform single-composition model: every node carries the average blend
    Xu = np.tile(x_uni, (NODES, 1))
    pu, nfu, _ = solve_hydraulics(Xu, lambda X: np.array([E_DEM[i] / props(x_uni)[2] if E_DEM[i] > 0 else 0 for i in range(NODES)]),
                                  r20["p"].copy(), [])
    vol = solve_sequential(0.20, dem_fn=make_volume_demand_n())
    dem_v = make_volume_demand_n()(None)
    e_vol = float(np.sum(dem_v * np.array([props(vol["X"][i])[2] for i in range(NODES)])))
    # gate-point blending (design alternative)
    gate_mix = solve_sequential(0.20, h2_nodes=(GATE,))
    users = sorted(USERS)
    tab = {r: user_table(seq[r]) for r in blends}
    pmin = {r: min(u["p"] for u in tab[r]) for r in blends}
    h2max = {r: max(u["h2"] for u in tab[r]) for r in blends}
    wimin = {r: min(u["wi"] for u in tab[r]) for r in blends}
    tg = user_table(gate_mix)
    # critical blend for single-point injection (user H2 limit)
    lo, hi = 0.0, 0.20
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        s_ = solve_sequential(mid)
        if max(s_["X"][u][5] for u in users) > H2_MAX_USER: hi = mid
        else: lo = mid
    r_crit = 0.5 * (lo + hi)

    # ---- figures ----
    fig, ax = plt.subplots(1, 2, figsize=(9.6, 3.5))
    xi = np.arange(len(users)); wd = 0.38
    ax[0].bar(xi - wd / 2, [u["h2"] * 100 for u in tab[0.20]], wd, color="#9ecae1", edgecolor="black", label="P2G at node 5 (single point)")
    ax[0].bar(xi + wd / 2, [u["h2"] * 100 for u in tg], wd, color="#c7e9c0", edgecolor="black", hatch="//", label="Blended at gate")
    ax[0].axhline(20, color="#a33", ls="--", lw=1, label="20 mol% limit")
    ax[0].set_xticks(xi); ax[0].set_xticklabels([f"N{u}" for u in users], fontsize=9)
    ax[0].set_ylabel("H2 at user (mol%)"); ax[0].grid(axis="y", alpha=0.3)
    ax[0].legend(frameon=True, edgecolor="black", fontsize=8.5, loc="upper center"); ax[0].set_ylim(0, 58)
    ax[0].set_title("(a) 20 % network blend: user H2 content", fontsize=10)
    ax[1].plot([r * 100 for r in blends], [(pmin[r] - P_ATM) / 1e3 for r in blends], "o-", color="#1f4e9c", mfc="white", label="Min user pressure, variable composition")
    ax[1].axhline((P_MIN_USER - P_ATM) / 1e3, color="#a33", ls="--", lw=1, label="Min allowed (200 kPa g)")
    ax[1].plot([20], [(min(pu[u] for u in users) - P_ATM) / 1e3], "s", color="#2a8a3e", mfc="white", ms=7, label="Uniform-blend model")
    ax[1].set_xlabel("Network hydrogen blend (vol%)"); ax[1].set_ylabel("Gauge pressure (kPa)")
    ax[1].legend(frameon=True, edgecolor="black", fontsize=8.5); ax[1].grid(alpha=0.3)
    ax[1].set_title("(b) Minimum user pressure vs blend", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "figures/h2_users_pressure.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    ax.semilogy(range(1, len(r20["hist"]) + 1), r20["hist"], "o-", color="#1f4e9c", mfc="white", label=f"Sequential (outer loop, {r20['it']} it.)")
    ax.semilogy(range(len(cp["hist"])), cp["hist"], "s--", color="#a33", mfc="white", label=f"Coupled Newton ({cp['it']} it.)")
    ax.set_xlabel("Iteration"); ax.set_ylabel("Update / residual")
    ax.legend(frameon=True, edgecolor="black"); ax.grid(alpha=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/convergence.png", dpi=160); plt.close(fig)

    p_ok = pmin[0.20] >= P_MIN_USER
    h_ok = h2max[0.20] <= H2_MAX_USER
    w_ok = wimin[0.20] >= WOBBE_RANGE[0]
    e_gap = (e_vol - E_DEM.sum()) / E_DEM.sum() * 100
    checks = [
        dict(name_zh="变组分顺序求解收敛（0–20% 各工况）", ok=all(len(seq[r]["hist"]) < 100 for r in blends),
             detail_zh="外层迭代次数：" + "，".join(f"{int(r * 100)}%:{seq[r]['it']}" for r in blends) + "（组分与注氢量变化 <1e-10）"),
        dict(name_zh="与全耦合牛顿法结果一致（20%）", ok=bool(dp_cross < 1.0 and dh_cross < 1e-6),
             detail_zh=f"节点压力最大差 {dp_cross:.2e} Pa，氢摩尔分数最大差 {dh_cross:.2e}；耦合法 {cp['it']} 次迭代"),
        dict(name_zh="质量、氢与能量守恒（20%）", ok=bool(mass_res < 1e-6 and abs(h2_in - h2_out) < 1e-6 and abs(e_del - E_DEM.sum()) < 1e-3 * E_DEM.sum()),
             detail_zh=f"节点摩尔守恒最大残差 {mass_res:.1e} mol/s；注氢 {h2_in:.4f} mol/s，用户取氢 {h2_out:.4f} mol/s；交付能量 {e_del / 1e6:.4f} MW / 需求 {E_DEM.sum() / 1e6:.4f} MW"),
        dict(name_zh="20% 掺氢时末端压力 ≥ 0.20 MPa（表压）", ok=bool(p_ok),
             detail_zh=f"最低用户压力 {(pmin[0.20] - P_ATM) / 1e3:.1f} kPa（0% 时 {(pmin[0.0] - P_ATM) / 1e3:.1f} kPa）"),
        dict(name_zh="20% 单点注氢时各用户氢含量 ≤ 20 mol%", ok=bool(h_ok),
             detail_zh=f"最高 {h2max[0.20] * 100:.1f} mol%；单点注氢的临界全网掺氢比 {r_crit * 100:.2f}%；改为门站混合注入时各用户均为 {tg[0]['h2'] * 100:.1f} mol%；此项为工程结论，不计入方法验证状态"),
        dict(name_zh="华白数不低于 12T 下限 45.66 MJ/m³", ok=bool(w_ok),
             detail_zh=f"20% 单点注氢最低 {wimin[0.20] / 1e6:.2f} MJ/m³；门站混合注入 {min(u['wi'] for u in tg) / 1e6:.2f} MJ/m³"),
    ]
    metrics = [
        dict(name_zh="管网规模", value=[NODES, NP, round(float(LEN.sum()) / 1e3, 2)], unit="节点, 管段, km", note_zh="两个环网，12 个用户"),
        dict(name_zh="总需求（HHV）", value=round(E_DEM.sum() / 1e6, 2), unit="MW", note_zh="定能量需求"),
    ]
    for r in blends:
        metrics.append(dict(name_zh=f"掺氢 {int(r * 100)}%：最低用户压力 / 最高用户氢含量 / 最低华白数",
                            value=[round(float(pmin[r] - P_ATM) / 1e3, 2), round(float(h2max[r]) * 100, 2), round(float(wimin[r]) / 1e6, 2)],
                            unit="kPa(表压), mol%, MJ/m³", note_zh=f"注氢 {seq[r]['n_h2'] * V_STD_MOL * 3600:.1f} m³/h（0 °C 标况）"))
    metrics += [
        dict(name_zh="20% 时门站天然气流量", value=round(r20["n_gate"] * V_STD_MOL * 3600, 1), unit="m³/h", note_zh=f"0% 时 {seq[0.0]['n_gate'] * V_STD_MOL * 3600:.1f} m³/h"),
        dict(name_zh="单点注氢临界全网掺氢比", value=round(r_crit * 100, 2), unit="%", note_zh="任一用户氢含量达到 20 mol% 时"),
        dict(name_zh="均匀掺混单组分模型最低用户压力（20%）", value=round((min(pu[u] for u in users) - P_ATM) / 1e3, 2), unit="kPa",
             note_zh=f"变组分模型 {(pmin[0.20] - P_ATM) / 1e3:.2f} kPa；均匀模型给出各用户氢含量均为 20 mol%，不能发现局部超限"),
        dict(name_zh="按天然气热值定体积供气时的供能偏差（20%）", value=round(e_gap, 2), unit="%",
             note_zh=f"现行单组分做法：交付 {e_vol / 1e6:.3f} MW / 需求 {E_DEM.sum() / 1e6:.3f} MW"),
    ]
    # method-validity checks (convergence, cross-check, conservation) decide the status; the rest are engineering findings
    core = all(c["ok"] for c in checks[:3])
    status = "pass" if core else "fail"
    res = dict(
        case="case_h2_gas", status=status,
        title_zh="掺氢 0–20% 燃气管网变组分稳态潮流仿真验证",
        system_zh=f"自建园区中压燃气管网：门站 0.40 MPa（表压）定压，{NODES} 个节点、{NP} 根管段（内径 50–125 mm，总长 {LEN.sum() / 1e3:.1f} km，两个环网），"
                  f"12 个定能量用户共 {E_DEM.sum() / 1e6:.1f} MW（HHV），电解制氢（P2G）在节点 5 注入纯氢",
        method_zh="GasNetSim 式变组分稳态潮流（Lu 等 2022）：节点完全混合、管段取上游组分，按当地压力与组分用 Peng–Robinson 方程计算压缩因子，"
                  "Swamee–Jain 摩阻，定能量需求随热值反算流量；水力牛顿与组分混合交替迭代，并用全耦合牛顿法（压力+氢分数+注氢量）交叉校核",
        baseline_zh="现行单一组分做法：①全网按平均 20% 掺混的均匀单组分模型；②按天然气热值折算体积供气（不随掺氢调整）",
        assumptions_zh=[
            "题目未给管网参数，拓扑、管长、管径、用户负荷、门站压力、注氢位置均为假设值",
            "天然气组成 CH4 92%、C2H6 4%、C3H8 1%、N2 2%、CO2 1%（摩尔），氢气纯度 100%；等温 15 °C、管道水平",
            "PR 方程二元交互系数取 0；混合黏度按 Herning–Zipperer；摩阻用 Swamee–Jain 显式式（与 Colebrook 相差约 1%）",
            "掺氢比定义为注氢标准体积占全部注入气标准体积之比（按摩尔比计算），P2G 按该比例跟随门站流量调节",
            "高位热值以 25 °C 摩尔燃烧热计、体积热值与华白数按 0 °C、101.325 kPa 理想气体折算；华白数下限取 12T 天然气 45.66 MJ/m³",
            "验收限值为假设：用户最低压力 0.20 MPa（表压），用户氢含量不超过 20 mol%",
        ],
        metrics=metrics, checks=checks,
        conclusion_zh=(f"变组分模型在 0–20% 各工况均收敛，与全耦合牛顿法压力差 {dp_cross:.1e} Pa，质量、氢与能量守恒闭合。"
                       f"20% 掺氢、定能量供气时最低用户压力 {(pmin[0.20] - P_ATM) / 1e3:.1f} kPa（0% 时 {(pmin[0.0] - P_ATM) / 1e3:.1f} kPa），"
                       f"{'满足' if p_ok else '不满足'} 0.20 MPa 要求；但 P2G 单点注入使下游用户氢含量最高 {h2max[0.20] * 100:.1f} mol%，"
                       f"单点注入只能支撑约 {r_crit * 100:.1f}% 的全网掺氢比，改为门站混合注入后各用户均为 20 mol%、华白数 {min(u['wi'] for u in tg) / 1e6:.1f} MJ/m³。"
                       f"均匀单组分模型无法发现局部超限；若仍按天然气热值定体积供气，交付能量偏低 {abs(e_gap):.1f}%。结果基于假设管网参数。"),
        figures=["figures/h2_users_pressure.png", "figures/convergence.png"],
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
