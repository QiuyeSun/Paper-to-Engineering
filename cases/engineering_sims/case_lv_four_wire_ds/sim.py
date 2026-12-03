"""Unbalanced LV four-wire power flow with explicit neutral and multiple grounding.
Four-conductor current injection Newton method (Penido et al. 2008) vs four-conductor backward/forward sweep
and a single-phase equivalent model, on a synthetic 10/0.4 kV park network."""
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
T0 = time.time()
RNG_SEED = 20261203
F = 50.0
A_OP = np.exp(2j * np.pi / 3)
E_PH = 400.0 / np.sqrt(3) * np.array([1, A_OP ** 2, A_OP])  # no-load LV phase voltages (Dyn11 secondary)
V_LO, V_HI = 220 * 0.90, 220 * 1.07                             # GB/T 12325 single-phase limits

# ---- transformer 800 kVA, uk 4.5 %, Pk 7.5 kW ----
S_TR, UK, PK = 800e3, 0.045, 7.5e3
ZT_ABS = UK * 400 ** 2 / S_TR
RT = PK * 400 ** 2 / S_TR ** 2
ZT = RT + 1j * np.sqrt(ZT_ABS ** 2 - RT ** 2)
RG0 = 4.0      # transformer neutral grounding
RG_REP = 10.0  # repeated neutral grounding


def carson_4x4(area_mm2, rho_ac_ohm_km, insul_mm=2.5, earth_rho=100.0):
    rc = np.sqrt(area_mm2 / np.pi) * 1e-3
    d = 2 * (rc + insul_mm * 1e-3)
    pos = np.array([[0, 0], [d, 0], [d, d], [0, d]])
    gmr = 0.7788 * rc
    de = 658.5 * np.sqrt(earth_rho / F)
    re = np.pi ** 2 * F * 1e-4  # ohm/km
    xk = 4 * np.pi * F * 1e-4   # ohm/km per ln
    Z = np.zeros((4, 4), complex)
    for i in range(4):
        for j in range(4):
            dij = gmr if i == j else np.linalg.norm(pos[i] - pos[j])
            Z[i, j] = re + 1j * xk * np.log(de / dij) + (rho_ac_ohm_km if i == j else 0)
    return Z  # ohm/km, conductor order a, b, c, n


Z_TRUNK = carson_4x4(150, 0.206)
Z_LAT = carson_4x4(50, 0.641)


def build_network():
    """Radial network: 4 feeders x (trunk 20 nodes, 20 m) + laterals of 5 nodes (15 m) at every 2nd trunk node."""
    parent, length, ztype, grounded = [-1], [0.0], [None], [True]
    trunk_end = []
    for f in range(4):
        prev = 0
        for t in range(20):
            k = len(parent)
            parent.append(prev); length.append(0.020); ztype.append("T"); grounded.append((t + 1) % 10 == 0)
            prev = k
            if t % 2 == 1:
                lp = k
                for q in range(5):
                    m = len(parent)
                    parent.append(lp); length.append(0.015); ztype.append("L"); grounded.append(q == 4)
                    lp = m
        trunk_end.append(prev)
    return np.array(parent), np.array(length), ztype, np.array(grounded)


PARENT, LENGTH, ZTYPE, GROUNDED = build_network()
NN = len(PARENT)
CHILDREN = [[] for _ in range(NN)]
for k in range(1, NN):
    CHILDREN[PARENT[k]].append(k)
ORDER = [0]
for k in ORDER:
    ORDER.extend(CHILDREN[k])
ZBR = [None] + [(Z_TRUNK if ZTYPE[k] == "T" else Z_LAT) * LENGTH[k] for k in range(1, NN)]
DEPTH = np.zeros(NN)
for k in ORDER[1:]:
    DEPTH[k] = DEPTH[PARENT[k]] + LENGTH[k] * 1e3
RG = np.where(GROUNDED, RG_REP, np.inf)
RG[0] = RG0


def make_loads(scenario, load_mult=1.0, penetration=0.6, seed=RNG_SEED):
    """List of (node, phase, S [VA]) phase-to-neutral; consumption positive, PV injection negative."""
    rng = np.random.default_rng(seed)
    cust = np.arange(1, NN)
    phase_p = np.array([0.45, 0.30, 0.25])  # skewed phase connection of single-phase devices
    ph_base = rng.choice(3, size=len(cust), p=[1 / 3, 1 / 3, 1 / 3])
    base_kw = rng.uniform(0.2, 0.6, size=len(cust))
    ph_dev = rng.choice(3, size=len(cust), p=phase_p)
    cand = rng.random(len(cust)) < 0.12       # nodes with a PV inverter / EV charger
    order = rng.permutation(len(cust))
    rank = np.empty(len(cust)); rank[order] = np.arange(len(cust)) / len(cust)
    active = cand & (rank < penetration)
    loads = []
    pf_tan = np.tan(np.arccos(0.95))
    if scenario == "evening":
        for i, k in enumerate(cust):
            p = base_kw[i] * 1e3 * load_mult
            loads.append((k, ph_base[i], p * (1 + 1j * pf_tan)))
            if active[i]:
                loads.append((k, ph_dev[i], 7.0e3 * load_mult * (1 + 1j * 0.1)))
    else:  # noon: light load, single-phase PV at unity power factor
        for i, k in enumerate(cust):
            p = 0.4 * base_kw[i] * 1e3 * load_mult
            loads.append((k, ph_base[i], p * (1 + 1j * pf_tan)))
            if active[i]:
                loads.append((k, ph_dev[i], -4.0e3 * load_mult + 0j))
    nodes = np.array([l[0] for l in loads]); phs = np.array([l[1] for l in loads]); S = np.array([l[2] for l in loads])
    return nodes, phs, S


# ---- nodal admittance matrix (4 conductors per node, ground = reference) ----
def build_ybus():
    M = 4 * NN
    rows, cols, vals = [], [], []
    for k in range(1, NN):
        Yb = np.linalg.inv(ZBR[k])
        i0, j0 = 4 * PARENT[k], 4 * k
        for a in range(4):
            for b in range(4):
                for (r, c, s) in ((i0, i0, 1), (j0, j0, 1), (i0, j0, -1), (j0, i0, -1)):
                    rows.append(r + a); cols.append(c + b); vals.append(s * Yb[a, b])
    for k in range(NN):
        if np.isfinite(RG[k]):
            rows.append(4 * k + 3); cols.append(4 * k + 3); vals.append(1 / RG[k])
    yt = 1 / ZT
    isrc = np.zeros(M, complex)
    for p in range(3):  # source E_p in series with ZT between LV neutral (star point) and phase p
        for (r, c, s) in ((p, p, 1), (3, 3, 1), (p, 3, -1), (3, p, -1)):
            rows.append(r); cols.append(c); vals.append(s * yt)
        isrc[p] += yt * E_PH[p]
        isrc[3] -= yt * E_PH[p]
    Y = sp.csr_matrix((vals, (rows, cols)), shape=(M, M))
    return Y, isrc


YBUS, ISRC = build_ybus()
M = 4 * NN
G, B = YBUS.real, YBUS.imag
A_REAL = sp.bmat([[G, -B], [B, G]], format="csr")


def load_current(V, nodes, phs, S):
    u = V[4 * nodes + phs] - V[4 * nodes + 3]
    return np.conj(S / u), u


def residual(V, nodes, phs, S):
    I, _ = load_current(V, nodes, phs, S)
    Fc = YBUS @ V - ISRC
    np.add.at(Fc, 4 * nodes + phs, I)
    np.add.at(Fc, 4 * nodes + 3, -I)
    return Fc


def newton(nodes, phs, S, tol=1e-6, itmax=30):
    """Four-conductor current injection method, rectangular coordinates, full Newton."""
    t0 = time.perf_counter()
    V = spla.spsolve(YBUS.tocsc(), ISRC)  # no-load initial point
    hist = []
    ip, ineu = 4 * nodes + phs, 4 * nodes + 3
    for it in range(itmax + 1):
        Fc = residual(V, nodes, phs, S)
        hist.append(float(np.max(np.abs(Fc))))
        if hist[-1] < tol:
            return V, hist, True, time.perf_counter() - t0
        u = V[ip] - V[ineu]
        k = -np.conj(S) / np.conj(u) ** 2
        kr, ki = k.real, k.imag
        rr, cc, vv = [], [], []
        for (ri, ci, s) in ((ip, ip, 1), (ip, ineu, -1), (ineu, ip, -1), (ineu, ineu, 1)):
            # [dIr, dIi] = [[kr, ki], [ki, -kr]] [dur, dui]
            rr += [ri, ri, ri + M, ri + M]; cc += [ci, ci + M, ci, ci + M]
            vv += [s * kr, s * ki, s * ki, -s * kr]
        Jl = sp.csr_matrix((np.concatenate(vv), (np.concatenate(rr), np.concatenate(cc))), shape=(2 * M, 2 * M))
        J = (A_REAL + Jl).tocsc()
        dx = spla.spsolve(J, -np.concatenate([Fc.real, Fc.imag]))
        V = V + dx[:M] + 1j * dx[M:]
        if not np.all(np.isfinite(V)):
            break
    return V, hist, False, time.perf_counter() - t0


def fbs(nodes, phs, S, tol=1e-6, itmax=200):
    """Four-conductor backward/forward sweep with neutral grounding currents as voltage-dependent injections."""
    t0 = time.perf_counter()
    V = np.zeros((NN, 4), complex)
    V[:, :3] = E_PH
    hist = []
    for it in range(1, itmax + 1):
        draw = np.zeros((NN, 4), complex)
        u = V[nodes, phs] - V[nodes, 3]
        I = np.conj(S / u)
        np.add.at(draw, (nodes, phs), I)
        np.add.at(draw, (nodes, 3), -I)
        g = np.isfinite(RG)
        g[0] = False
        draw[g, 3] += V[g, 3] / RG[g]
        J = draw.copy()
        for k in reversed(ORDER[1:]):
            J[PARENT[k]] += J[k]
        Jroot = J[0] - draw[0]
        Vn = np.zeros((NN, 4), complex)
        Vn[0, :3] = E_PH - ZT * Jroot[:3]
        for k in ORDER[1:]:
            Vn[k] = Vn[PARENT[k]] - ZBR[k] @ J[k]
        # star-point voltage solved implicitly with the grounding currents (explicit update diverges)
        vn0 = -RG0 * np.sum(Vn[g, 3] / RG[g]) / (1 + RG0 * np.sum(1 / RG[g]))
        Vn += vn0
        dv = float(np.max(np.abs(Vn - V)))
        hist.append(dv)
        V = Vn
        if dv < tol:
            return V.reshape(-1), hist, True, time.perf_counter() - t0
        if not np.isfinite(dv) or dv > 1e5:
            break
    return V.reshape(-1), hist, False, time.perf_counter() - t0


def single_phase_equivalent(nodes, phs, S, tol=1e-6, itmax=200):
    """Balanced per-phase model: positive-sequence impedance, each device spread over three phases, neutral ignored."""
    def z1(Z):
        Zp = Z[:3, :3] - np.outer(Z[:3, 3], Z[3, :3]) / Z[3, 3]
        return (np.trace(Zp) - (Zp.sum() - np.trace(Zp)) / 2) / 3
    zb = np.array([0] + [z1(ZBR[k]) for k in range(1, NN)])
    Sn = np.zeros(NN, complex)
    np.add.at(Sn, nodes, S / 3)
    V = np.full(NN, E_PH[0])
    for it in range(1, itmax + 1):
        J = np.conj(Sn / V)
        for k in reversed(ORDER[1:]):
            J[PARENT[k]] += J[k]
        Vn = np.empty(NN, complex)
        Vn[0] = E_PH[0] - ZT * (J[0] - np.conj(Sn[0] / V[0]))
        for k in ORDER[1:]:
            Vn[k] = Vn[PARENT[k]] - zb[k] * J[k]
        dv = np.max(np.abs(Vn - V)); V = Vn
        if dv < tol:
            break
    return V, it


def summarize(V, nodes, phs, S):
    Vm = V.reshape(NN, 4)
    vpn = np.abs(Vm[:, :3] - Vm[:, [3]])
    vn = np.abs(Vm[:, 3])
    # transformer-side currents
    Isrc = (E_PH + Vm[0, 3] - Vm[0, :3]) / ZT
    Ig0 = -Vm[0, 3] / RG0
    In_feeders = 0j
    for k in CHILDREN[0]:
        In_feeders += (np.linalg.inv(ZBR[k]) @ (Vm[0] - Vm[k]))[3]
    a = A_OP
    Vs = Vm[:, :3] - Vm[:, [3]]
    v1 = (Vs[:, 0] + a * Vs[:, 1] + a ** 2 * Vs[:, 2]) / 3
    v2 = (Vs[:, 0] + a ** 2 * Vs[:, 1] + a * Vs[:, 2]) / 3
    vuf = np.abs(v2) / np.abs(v1) * 100
    Pin = float((Vm[0, :3] * np.conj(Isrc)).real.sum() - 0)
    Pload = float(S.real.sum())
    return dict(vpn=vpn, vn=vn, In_feeders=abs(In_feeders), Ig0=abs(Ig0), vuf=vuf, Isrc=np.abs(Isrc),
                Pin=Pin, Pload=Pload)


def main():
    res_sc = {}
    for sc in ["evening", "noon"]:
        nodes, phs, S = make_loads(sc)
        Vn, hn, okn, tn = newton(nodes, phs, S)
        Vf, hf, okf, tf = fbs(nodes, phs, S)
        V1, it1 = single_phase_equivalent(nodes, phs, S)
        sm = summarize(Vn, nodes, phs, S)
        Fc = residual(Vn, nodes, phs, S)
        Vm = Vn.reshape(NN, 4)
        ig_total = sum(Vm[k, 3] / RG[k] for k in range(NN) if np.isfinite(RG[k]))
        res_sc[sc] = dict(nodes=nodes, phs=phs, S=S, Vn=Vn, hn=hn, okn=okn, tn=tn, Vf=Vf, hf=hf, okf=okf, tf=tf,
                          V1=V1, it1=it1, sm=sm, kcl=float(np.max(np.abs(Fc))), ig_total=abs(ig_total),
                          dV_nf=float(np.max(np.abs(Vn - Vf))) if okf else None)
    # stress matrix (evening)
    stress = []
    for lm in [1.0, 1.3, 1.6]:
        for pen in [0.3, 0.6, 1.0]:
            nodes, phs, S = make_loads("evening", lm, pen)
            Vn, hn, okn, _ = newton(nodes, phs, S)
            Vf, hf, okf, _ = fbs(nodes, phs, S)
            vmin = float(summarize(Vn, nodes, phs, S)["vpn"].min()) if okn else None
            stress.append(dict(load=lm, pen=pen, n_ok=okn, n_it=len(hn) - 1, f_ok=okf, f_it=len(hf),
                               vmin=vmin, dV=float(np.max(np.abs(Vn - Vf))) if (okn and okf) else None))

    ev, no = res_sc["evening"], res_sc["noon"]
    sm = ev["sm"]
    vpn = sm["vpn"]
    worst = int(np.unravel_index(np.argmin(vpn), vpn.shape)[0])
    v1_worst = abs(ev["V1"][worst])
    # ---- figures ----
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    path = []
    k = worst
    while k != -1:
        path.append(k); k = PARENT[k]
    path = path[::-1]
    d = DEPTH[path]
    fig, ax = plt.subplots(1, 2, figsize=(9.6, 3.5))
    cols = ["#1f4e9c", "#2a8a3e", "#a33"]
    for p, nm in enumerate("abc"):
        ax[0].plot(d, vpn[path, p], "-", color=cols[p], lw=1.6, label=f"Phase {nm} (4-wire Newton)")
    ax[0].plot(d, np.abs(ev["V1"][path]), "k--", lw=1.4, label="Single-phase equivalent")
    ax[0].axhline(V_LO, color="gray", ls=":", lw=1); ax[0].text(d[0] + 5, V_LO + 0.6, "198 V limit", fontsize=9, color="gray")
    ax[0].set_xlabel("Distance from transformer (m)"); ax[0].set_ylabel("Phase-to-neutral voltage (V)")
    ax[0].legend(frameon=True, edgecolor="black", fontsize=8.5, loc="upper left"); ax[0].grid(alpha=0.3)
    ax[0].set_title("(a) Evening EV peak, path to worst node", fontsize=10)
    ax2 = ax[0].twinx()
    ax2.plot(d, sm["vn"][path], color="#7f4fa0", lw=1.2, ls="-.")
    ax2.set_ylabel("Neutral-to-ground voltage (V)", color="#7f4fa0"); ax2.tick_params(axis="y", colors="#7f4fa0")
    ax[1].semilogy(range(len(ev["hn"])), np.array(ev["hn"]) / max(ev["hn"]), "o-", color="#1f4e9c", mfc="white",
                   label=f"4-wire Newton ({len(ev['hn']) - 1} it.)")
    ax[1].semilogy(range(1, len(ev["hf"]) + 1), np.array(ev["hf"]) / max(ev["hf"]), "s-", color="#a33", mfc="white",
                   ms=4, label=f"4-wire BFS ({len(ev['hf'])} it.)")
    ax[1].set_xlabel("Iteration"); ax[1].set_ylabel("Normalized update / mismatch")
    ax[1].legend(frameon=True, edgecolor="black"); ax[1].grid(alpha=0.3)
    ax[1].set_title("(b) Convergence, evening case", fontsize=10)
    fig.tight_layout(); fig.savefig(HERE / "figures/voltage_profile_convergence.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.3))
    labels = [f"{s['load']}x/{int(s['pen'] * 100)}%" for s in stress]
    xi = np.arange(len(stress)); wd = 0.38
    ax.bar(xi - wd / 2, [s["n_it"] if s["n_ok"] else 0 for s in stress], wd, color="#9ecae1", edgecolor="black", label="4-wire Newton")
    ax.bar(xi + wd / 2, [s["f_it"] if s["f_ok"] else 0 for s in stress], wd, color="#fdd0a2", edgecolor="black", hatch="..", label="4-wire BFS")
    for i, s in enumerate(stress):
        if not s["n_ok"]:
            ax.text(i - wd / 2, 0.5, "x", ha="center", color="#a33")
        if not s["f_ok"]:
            ax.text(i + wd / 2, 0.5, "x", ha="center", color="#a33")
    ax.set_xticks(xi); ax.set_xticklabels(labels, rotation=35, fontsize=9)
    ax.set_xlabel("Load multiplier / single-phase device penetration"); ax.set_ylabel("Iterations")
    ax.legend(frameon=True, edgecolor="black"); ax.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/stress_iterations.png", dpi=160); plt.close(fig)

    n_conv = sum(s["n_ok"] for s in stress)
    f_conv = sum(s["f_ok"] for s in stress)
    stress_txt = "；".join(f"{s['load']}倍/{int(s['pen'] * 100)}%：牛顿{'%d次' % s['n_it'] if s['n_ok'] else '不收敛'}，"
                          f"前推回代{'%d次' % s['f_it'] if s['f_ok'] else '不收敛'}"
                          + (f"，最低相电压 {s['vmin']:.1f} V" if s['vmin'] else "") for s in stress)
    checks = [
        dict(name_zh="四导体牛顿法收敛（傍晚、正午两个断面）", ok=bool(ev["okn"] and no["okn"]),
             detail_zh=f"迭代 {len(ev['hn']) - 1} / {len(no['hn']) - 1} 次，最大电流失配 {ev['hn'][-1]:.1e} / {no['hn'][-1]:.1e} A（容差 1e-6 A）"),
        dict(name_zh="与四导体前推回代结果一致", ok=bool(ev["okf"] and no["okf"] and ev["dV_nf"] < 1e-4 and no["dV_nf"] < 1e-4),
             detail_zh=f"全网各导体电压最大差 {ev['dV_nf']:.1e} V（傍晚）/ {no['dV_nf']:.1e} V（正午）；前推回代 {len(ev['hf'])} / {len(no['hf'])} 次"),
        dict(name_zh="节点电流守恒与大地电流闭合", ok=bool(ev["kcl"] < 1e-6 and ev["ig_total"] < 1e-6),
             detail_zh=f"KCL 最大残差 {ev['kcl']:.1e} A；全部接地点入地电流代数和 {ev['ig_total']:.1e} A"),
        dict(name_zh="基准负荷下用户相电压满足 GB/T 12325（198–235.4 V）",
             ok=bool(ev["sm"]["vpn"].min() >= V_LO and no["sm"]["vpn"].max() <= V_HI),
             detail_zh=f"傍晚最低 {ev['sm']['vpn'].min():.1f} V（节点 {worst}），正午最高 {no['sm']['vpn'].max():.1f} V；"
                       f"此项为工程结论，不计入方法验证状态"),
        dict(name_zh="压力测试（1.0/1.3/1.6 倍负荷 × 30/60/100% 渗透率）", ok=n_conv == len(stress),
             detail_zh=f"牛顿法收敛 {n_conv}/{len(stress)}，前推回代收敛 {f_conv}/{len(stress)}。{stress_txt}"),
    ]
    metrics = [
        dict(name_zh="网络规模", value=[NN, 4 * NN * 2], unit="节点, 实数未知量", note_zh="每节点 a/b/c/n 四导体对地电压实部与虚部"),
        dict(name_zh="牛顿法迭代次数（傍晚/正午）", value=[len(ev["hn"]) - 1, len(no["hn"]) - 1], unit="次", note_zh="无载解作初值"),
        dict(name_zh="前推回代迭代次数（傍晚/正午）", value=[len(ev["hf"]), len(no["hf"])], unit="次", note_zh="容差 1e-6 V"),
        dict(name_zh="变压器低压侧馈出中性线电流（傍晚）", value=round(sm["In_feeders"], 1), unit="A", note_zh="单相等值模型此值恒为 0"),
        dict(name_zh="变压器中性点入地电流（傍晚）", value=round(sm["Ig0"], 2), unit="A", note_zh=f"经 {RG0} Ω 接地电阻"),
        dict(name_zh="最大中性点对地电压（傍晚/正午）", value=[round(float(sm["vn"].max()), 2), round(float(no["sm"]["vn"].max()), 2)], unit="V", note_zh="单相等值模型默认为 0"),
        dict(name_zh="最低用户相电压（傍晚）", value=round(float(vpn.min()), 2), unit="V", note_zh=f"节点 {worst}，单相等值模型给出 {v1_worst:.2f} V"),
        dict(name_zh="最高用户相电压（正午光伏）", value=round(float(no["sm"]["vpn"].max()), 2), unit="V", note_zh="单相光伏倒送抬升电压"),
        dict(name_zh="最大电压不平衡度（傍晚）", value=round(float(sm["vuf"].max()), 2), unit="%", note_zh="负序/正序，相–中性线电压"),
        dict(name_zh="变压器三相电流（傍晚）", value=[round(float(x), 1) for x in sm["Isrc"]], unit="A", note_zh="a/b/c"),
        dict(name_zh="单相等值模型末端相电压误差", value=round(float(v1_worst - vpn[worst].min()), 2), unit="V", note_zh="最差节点最低相，相对四线模型"),
    ]
    # method-validity checks decide the status; the voltage-limit check is an engineering finding
    status = "pass" if all(checks[i]["ok"] for i in (0, 1, 2, 4)) else "partial"
    res = dict(
        case="case_lv_four_wire_ds", status=status,
        title_zh="低压三相四线网含中性线与接地的三相潮流仿真验证",
        system_zh=f"自建园区低压网：10/0.4 kV、800 kVA Dyn11 配变，4 回馈线，共 {NN} 个四导体节点（干线 4×150 mm² 铝芯、分支 4×50 mm² 铝芯电缆），"
                  "中性点经 4 Ω 接地，干线每 200 m 与分支末端经 10 Ω 重复接地；单相居民负荷、单相充电桩（7 kW）与单相光伏（4 kW）按偏斜相别接入",
        method_zh="Penido 等（2008）四导体电流注入法：a/b/c/n 四导体对地电压全部为状态量，中性线与接地电阻计入节点导纳矩阵，直角坐标全牛顿迭代，稀疏 LU 求解",
        baseline_zh="四导体前推回代法（Cheng–Shirmohammadi 补偿法扩展到中性线，接地电流作为随电压变化的注入）；以及题述的单相等值模型",
        assumptions_zh=[
            "题目未给网络参数，网络拓扑、电缆截面、长度、接地电阻、负荷与设备分布均为假设值，随机种子 %d 固定" % RNG_SEED,
            "4×4 线路阻抗由 Carson 公式计算（含大地回流，大地电阻率 100 Ω·m），四芯按方形排列，导体等效半径 0.7788r，忽略电缆电容",
            "配变按理想电源串联漏抗建模（uk=4.5%，Pk=7.5 kW），二次空载相电压 230.9 V；Dyn11 对低压侧零序呈漏抗",
            "单相设备接相线与中性线之间，恒功率模型；居民负荷功率因数 0.95，充电桩 7 kW（Q=0.1P），光伏 4 kW 单位功率因数；"
            "12% 节点具备单相设备，其相别按 a:b:c=45%:30%:25% 偏斜分布；居民负荷相别均匀随机",
            "傍晚断面：居民负荷 0.2–0.6 kW/节点，60% 的设备节点充电；正午断面：居民负荷为傍晚的 40%，60% 的设备节点光伏 4 kW 满发",
            "开源对照工具（OpenDSS、PowerModelsDistribution）未在本环境运行，改用独立实现的四导体前推回代作交叉校核",
        ],
        metrics=metrics, checks=checks,
        conclusion_zh=(f"四导体电流注入牛顿法在 {NN} 节点（{8 * NN} 维）四线网上傍晚/正午分别 {len(ev['hn']) - 1}/{len(no['hn']) - 1} 次迭代收敛，"
                       f"与独立的四导体前推回代结果差 {max(ev['dV_nf'], no['dV_nf']):.0e} V 以内；"
                       f"中性线电流 {sm['In_feeders']:.0f} A、中性点对地电压最高 {sm['vn'].max():.1f} V 由潮流直接解出，单相等值模型对这两项均给出 0，"
                       f"最差节点相电压高估 {v1_worst - vpn[worst].min():.1f} V。四线模型显示傍晚 a 相末端最低 {vpn.min():.1f} V、正午光伏倒送时最高 {no['sm']['vpn'].max():.1f} V，"
                       f"均超出 GB/T 12325 范围，需调相或无功/有功调节。压力测试中牛顿法收敛 {n_conv}/{len(stress)}、迭代次数基本不随负荷变化，"
                       f"前推回代收敛 {f_conv}/{len(stress)} 且迭代次数随负荷增加。结果基于假设网络参数。"),
        figures=["figures/voltage_profile_convergence.png", "figures/stress_iterations.png"],
        runtime_s=None, python=platform.python_version(),
        packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__},
    )
    res["runtime_s"] = round(time.time() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"status={status} nodes={NN} runtime={res['runtime_s']}s")
    for c in checks:
        print(("OK  " if c["ok"] else "FAIL") + " " + c["name_zh"] + ": " + c["detail_zh"])
    for m_ in metrics:
        print(m_["name_zh"], m_["value"], m_["unit"], m_["note_zh"])


if __name__ == "__main__":
    main()
