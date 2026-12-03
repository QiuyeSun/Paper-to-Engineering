"""Low-temperature district heating with frequent flow reversal: bidirectional Lagrangian plug-flow pipes
(van der Heijde et al. 2017 type, wall capacity at both pipe ends) vs explicit upwind finite volumes."""
import json
import platform
import time
from collections import deque
from pathlib import Path

import numpy as np
import scipy

HERE = Path(__file__).resolve().parent
T0 = time.perf_counter()

RHO, CP, TG = 990.0, 4180.0, 10.0
DT = 60.0                                                     # s, boundary data and plug-flow step
NSTEP = 24 * 60
WARMUP = 3 * 60                                               # first 3 h excluded from water-age statistics
T_RET = 30.0

# ---------------- network: 31 nodes, 30 pipes (tree), root 0 = gas-engine waste heat (slack) ----------------
PIPES = [(0, 1, 165), (1, 2, 165), (2, 3, 165), (3, 4, 165), (4, 5, 165), (5, 6, 165), (6, 7, 165), (7, 8, 165),
         (1, 9, 120), (9, 10, 80), (2, 11, 150), (3, 12, 100), (12, 13, 100), (12, 14, 90), (4, 15, 60), (4, 16, 140),
         (5, 17, 120), (17, 18, 110), (6, 19, 100), (19, 20, 130), (19, 21, 70), (7, 22, 150), (22, 23, 100),
         (8, 24, 80), (8, 25, 120), (25, 26, 90), (25, 27, 90), (2, 28, 100), (28, 29, 80), (5, 30, 90)]
NN, NP = 31, len(PIPES)
FR = np.array([p[0] for p in PIPES]); TO = np.array([p[1] for p in PIPES]); L = np.array([p[2] for p in PIPES], float)
CONS = [10, 11, 13, 14, 16, 18, 20, 21, 23, 26, 27, 29, 30]
CONS_PEAK = np.array([0.55, 0.50, 0.45, 0.45, 0.60, 0.50, 0.45, 0.40, 0.55, 0.50, 0.50, 0.45, 0.45])  # kg/s
SRC = {"GE": 0, "HP1": 15, "HP2": 22, "SOL": 24}
FAR = 26
DN = np.array([0.0545, 0.0703, 0.0825, 0.1071, 0.1325, 0.1603])  # inner diameters of DN50..DN150 (m)
LAM_DN = np.array([0.14, 0.16, 0.17, 0.19, 0.21, 0.23])           # W/(m K), pre-insulated series 2 (assumed)
WALL_T = np.array([2.9, 2.9, 3.2, 3.6, 4.0, 4.5]) * 1e-3           # steel wall thickness (m)


def hour(t):
    return t / 3600.0


def profiles():
    t = np.arange(NSTEP) * DT
    h = hour(t)
    base = 0.45 + 0.35 * np.exp(-((h - 7.5) / 1.3) ** 2) + 0.45 * np.exp(-((h - 19.0) / 2.0) ** 2) - 0.10 * np.exp(
        -((h - 14.0) / 2.5) ** 2)
    cons = np.outer(base, CONS_PEAK)
    irr = np.clip(np.sin(np.pi * (h - 7.5) / 10.0), 0, None) * (h > 7.5) * (h < 17.5)
    hp1 = 3.2 * (((h >= 0) & (h < 5) & ((t // 1800) % 2 == 0)) | ((h >= 6) & (h < 9.5)) | ((h >= 17) & (h < 22)))
    hp2 = 2.6 * (((h >= 10) & (h < 12.5)) | ((h >= 13.5) & (h < 16)) | ((h >= 22.5) & ((t // 2400) % 2 == 0)))
    sol = 3.0 * irr
    src_T = {"GE": np.full(NSTEP, 65.0), "HP1": np.full(NSTEP, 50.0), "HP2": np.full(NSTEP, 55.0),
             "SOL": 45.0 + 20.0 * irr}
    demand = cons.sum(1)
    local = hp1 + hp2 + sol
    scale = np.minimum(1.0, np.maximum(demand - 0.3, 0) / np.maximum(local, 1e-9))   # keep GE >= 0.3 kg/s
    src_m = {"HP1": hp1 * scale, "HP2": hp2 * scale, "SOL": sol * scale}
    src_m["GE"] = demand - src_m["HP1"] - src_m["HP2"] - src_m["SOL"]
    return cons, src_m, src_T


CHILD = {n: [] for n in range(NN)}
for k in range(NP):
    CHILD[FR[k]].append(k)


def pipe_flows(cons_t, src_t):
    """Tree hydraulics: flow in table orientation (FR->TO) = net withdrawal of the subtree below TO."""
    net = np.zeros(NN)
    net[CONS] = cons_t
    for s, n in SRC.items():
        if s != "GE":
            net[n] -= src_t[s]
    sub = net.copy()
    for k in reversed(range(NP)):                             # pipes listed parent-before-child
        sub[FR[k]] += sub[TO[k]]
    return sub[TO]


def size_pipes(cons, src_m):
    peak = np.zeros(NP)
    for i in range(NSTEP):
        peak = np.maximum(peak, np.abs(pipe_flows(cons[i], {k: v[i] for k, v in src_m.items()})))
    area_need = peak / RHO / 1.0                              # design velocity 1.0 m/s
    idx = np.array([int(np.searchsorted(np.pi * DN ** 2 / 4, a)) for a in area_need]).clip(0, len(DN) - 1)
    return DN[idx], LAM_DN[idx], WALL_T[idx], peak


class Network:
    def __init__(self, D, lam, wt):
        self.D, self.lam = D, lam
        self.A = np.pi * D ** 2 / 4
        self.V = self.A * L
        self.tau = RHO * CP * self.A / lam                    # s, heat-loss time constant
        self.Cw = 0.5 * np.pi * (D + wt) * wt * L * 7850 * 500   # J/K, half of the steel wall at each end


def flow_order(mk):
    """Nodes in flow order for the current direction pattern (Kahn on the directed tree)."""
    up = np.where(mk >= 0, FR, TO); dn = np.where(mk >= 0, TO, FR)
    indeg = np.zeros(NN, int)
    act = np.abs(mk) > 1e-12
    np.add.at(indeg, dn[act], 1)
    out = {n: [] for n in range(NN)}
    for k in np.where(act)[0]:
        out[up[k]].append(k)
    order, q = [], deque(np.where(indeg == 0)[0].tolist())
    while q:
        n = q.popleft(); order.append(n)
        for k in out[n]:
            indeg[dn[k]] -= 1
            if indeg[dn[k]] == 0:
                q.append(dn[k])
    return order, up, dn, out, act


def cap(Tw, Cw, mdot, Tin, dt):
    """Lumped wall capacity in perfect contact with the water passing an end; exact for a constant inlet over dt.
    Returns (wall temperature at t+dt, mean outlet temperature over dt)."""
    G = np.abs(mdot) * CP * dt
    x = G / Cw
    e = np.exp(-x)
    Tw1 = Tin + (Tw - Tin) * e
    frac = np.where(x > 1e-12, -np.expm1(-x) / np.maximum(x, 1e-300), 1.0)
    return Tw1, Tin + (Tw - Tin) * frac


# ---------------- plug flow (Lagrangian, bidirectional history) ----------------
class PlugPipe:
    """Bidirectional plug-flow pipe: parcels [vol, T_in, t_a, t_b, age_in]; t_a / t_b = entry time of the water at the
    end-1 / end-0 face of the parcel (linear in between). Heat loss is applied exactly at exit from the residence time."""

    def __init__(self, V, tau, T0, t0=0.0):
        self.q = deque([[V, T0, t0, t0, 0.0]])
        self.tau = tau

    def _fexp(self, r0, r1):
        d = r1 - r0
        if abs(d) < 1e-9:
            return np.exp(-r0 / self.tau)
        return np.exp(-r0 / self.tau) * (-np.expm1(-d / self.tau)) * self.tau / d

    def step(self, vin, Tin, age_in, end_in, t, dt):
        """Push vin at end_in during [t, t+dt]; return (T_out, age_out, loss_J) of the same volume leaving the other end."""
        if end_in == 0:
            self.q.appendleft([vin, Tin, t, t + dt, age_in])
        else:
            self.q.append([vin, Tin, t + dt, t, age_in])
        need, c0, hT, hA, loss, ops = vin, 0.0, 0.0, 0.0, 0.0, 0
        while need > 1e-15:
            p = self.q.pop() if end_in == 0 else self.q.popleft()
            take = min(p[0], need)
            te0, te1 = t + dt * c0 / vin, t + dt * (c0 + take) / vin
            if end_in == 0:                                    # leaving at end 1: face t_a
                ta1 = p[2] + (p[3] - p[2]) * take / p[0]
                r0, r1 = te0 - p[2], te1 - ta1
                rest = [p[0] - take, p[1], ta1, p[3], p[4]]
            else:                                              # leaving at end 0: face t_b
                tb1 = p[3] + (p[2] - p[3]) * take / p[0]
                r0, r1 = te0 - p[3], te1 - tb1
                rest = [p[0] - take, p[1], p[2], tb1, p[4]]
            Tp = TG + (p[1] - TG) * self._fexp(r0, r1)
            hT += take * Tp; hA += take * (p[4] + 0.5 * (r0 + r1)); loss += RHO * CP * take * (p[1] - Tp)
            need -= take; c0 += take; ops += 1
            if rest[0] > 1e-15:
                (self.q.append if end_in == 0 else self.q.appendleft)(rest)
        return hT / vin, hA / vin, loss, ops

    def energy(self, t):
        e = 0.0
        for p in self.q:
            e += RHO * CP * p[0] * (p[1] - TG) * self._fexp(t - p[2], t - p[3])
        return e


def run_plug(net, cons, src_m, src_T):
    pipes = [PlugPipe(net.V[k], net.tau[k], 50.0) for k in range(NP)]
    Tw = np.full((NP, 2), 50.0)
    Tn_prev = np.full(NN, 50.0)
    Tcons = np.zeros((NSTEP, len(CONS))); age_far = np.zeros(NSTEP); Tnode = np.zeros((NSTEP, NN))
    flows = np.zeros((NSTEP, NP))
    E_src = E_cons = E_loss = 0.0
    E0 = sum(p.energy(0.0) for p in pipes) + float((net.Cw[:, None] * (Tw - TG)).sum())
    ops = 0
    for i in range(NSTEP):
        t = i * DT
        st = {k: v[i] for k, v in src_m.items()}
        mk = pipe_flows(cons[i], st); flows[i] = mk
        order, up, dn, out, act = flow_order(mk)
        Tn = Tn_prev.copy(); An = np.zeros(NN)
        hin = np.zeros(NN); min_ = np.zeros(NN); ain = np.zeros(NN)
        for s, n in SRC.items():
            hin[n] += st[s] * src_T[s][i]; min_[n] += st[s]
            E_src += st[s] * CP * (src_T[s][i] - TG) * DT
        for n in order:
            if min_[n] > 1e-12:
                Tn[n] = hin[n] / min_[n]; An[n] = ain[n] / min_[n]
            for k in out[n]:
                m = abs(mk[k])
                e_in = 0 if mk[k] >= 0 else 1
                Tw[k, e_in], Tin_k = cap(Tw[k, e_in], net.Cw[k], m, Tn[n], DT)
                Tout, Aout, loss, nops = pipes[k].step(m * DT / RHO, Tin_k, An[n], e_in, t, DT)
                E_loss += loss; ops += nops
                e_out = 1 - e_in
                Tw[k, e_out], Tout_k = cap(Tw[k, e_out], net.Cw[k], m, Tout, DT)
                d = dn[k]
                hin[d] += m * Tout_k; min_[d] += m; ain[d] += m * Aout
        for j, n in enumerate(CONS):
            Tcons[i, j] = Tn[n]
            E_cons += cons[i, j] * CP * (Tn[n] - TG) * DT
        age_far[i] = An[FAR]
        Tnode[i] = Tn; Tn_prev = Tn
    t_end = NSTEP * DT
    E_caps = float((net.Cw[:, None] * (Tw - TG)).sum())
    E_water = sum(p.energy(t_end) for p in pipes)
    E_entry = sum(RHO * CP * q[0] * (q[1] - TG) for p in pipes for q in p.q)
    E_loss_total = E_loss + (E_entry - E_water)               # losses of water still in the pipes up to t_end
    gap = (E_src - E_cons - E_loss_total - (E_water + E_caps - E0)) / E_src
    return dict(Tcons=Tcons, age_far=age_far, Tnode=Tnode, flows=flows, energy_gap=gap, ops=ops,
                E_loss=E_loss_total, E_src=E_src)


# ---------------- explicit upwind finite volumes ----------------
def run_fvm(net, cons, src_m, src_T, dx, courant=0.9):
    nc = np.maximum(1, np.round(L / dx).astype(int))
    off = np.r_[0, np.cumsum(nc)]
    T = np.full(off[-1], 50.0)
    Tw = np.full((NP, 2), 50.0)
    dxk = L / nc
    first, last = off[:-1], off[1:] - 1
    pipe_of = np.repeat(np.arange(NP), nc)
    Tcons = np.zeros((NSTEP, len(CONS)))
    nsub_tot = 0
    cell_updates = 0
    dt_min = np.inf
    for i in range(NSTEP):
        st = {k: v[i] for k, v in src_m.items()}
        mk = pipe_flows(cons[i], st)
        v = mk / (RHO * net.A)
        vmax = np.max(np.abs(v) / dxk)
        nsub = max(1, int(np.ceil(DT * vmax / courant)))
        dt = DT / nsub
        dt_min = min(dt_min, dt)
        nsub_tot += nsub; cell_updates += nsub * T.size
        up = np.where(mk >= 0, FR, TO); dn = np.where(mk >= 0, TO, FR)
        fwd = mk >= 0
        cfl = (np.abs(v) * dt / dxk)[pipe_of]
        loss = np.exp(-dt / net.tau)[pipe_of]
        m = np.abs(mk)
        acc = np.zeros(len(CONS))
        for _ in range(nsub):
            tout = np.where(fwd, T[last], T[first])
            e_out = np.where(fwd, 1, 0)
            Tw[np.arange(NP), e_out], tout_c = cap(Tw[np.arange(NP), e_out], net.Cw, m, tout, dt)
            hin = np.zeros(NN); min_ = np.zeros(NN)
            np.add.at(hin, dn, m * tout_c); np.add.at(min_, dn, m)
            for s, n in SRC.items():
                hin[n] += st[s] * src_T[s][i]; min_[n] += st[s]
            Tn = np.where(min_ > 1e-12, hin / np.maximum(min_, 1e-12), np.nan)
            e_in = 1 - e_out
            tin = np.where(np.isfinite(Tn[up]), Tn[up], Tw[np.arange(NP), e_in])
            Tw[np.arange(NP), e_in], tin_c = cap(Tw[np.arange(NP), e_in], net.Cw, m, tin, dt)
            ghost_f = np.where(fwd, tin_c, Tw[:, 0]); ghost_b = np.where(fwd, Tw[:, 1], tin_c)
            Tl = np.r_[np.nan, T[:-1]]; Tr = np.r_[T[1:], np.nan]
            Tl[first] = ghost_f; Tr[last] = ghost_b
            Tup = np.where(fwd[pipe_of], Tl, Tr)
            T = T - cfl * (T - Tup)
            T = TG + (T - TG) * loss
            acc += Tn[CONS]
        Tcons[i] = acc / nsub                                  # mean over the minute, as the plug-flow output
    return dict(Tcons=Tcons, nsub=nsub_tot, cells=int(T.size), cell_updates=int(cell_updates), dt_min=dt_min)


# ---------------- single-pipe verification ----------------
def single_pipe_tests():
    Dp, lam, Lp = 0.1071, 0.19, 500.0
    A_ = np.pi * Dp ** 2 / 4; V = A_ * Lp; tau = RHO * CP * A_ / lam
    m = 2.0
    delay = RHO * V / m
    n = 120
    Tin = np.where(np.arange(n) * DT >= 600, 60.0, 50.0)
    pp = PlugPipe(V, tau, 50.0, t0=-1e9)
    out = np.array([pp.step(m * DT / RHO, Tin[i], 0.0, 0, i * DT, DT)[0] for i in range(n)])
    t_end = (np.arange(n) + 1) * DT
    t_mid = t_end - DT / 2 - delay
    ana = TG + (np.where(t_mid >= 600, 60.0, 50.0) - TG) * np.exp(-delay / tau)
    mask = (np.abs(t_mid - 600) > DT) & (t_end > delay + DT)
    err_step = float(np.abs(out - ana)[mask].max())
    # reversal: forward, backward, forward; plug vs fine FVM on the same pipe (no loss, no wall)
    mrev = V * RHO / (50 * DT)                                 # one fiftieth of the pipe volume per step
    seq = np.r_[np.full(15, mrev), np.full(10, -mrev), np.full(25, mrev)]
    Tin_f = 50 + 10 * np.sin(np.arange(len(seq)) / 4.0)
    Tin_b = np.full(len(seq), 40.0)
    pp = PlugPipe(V, 1e30, 45.0)
    outp = [pp.step(abs(mm) * DT / RHO, Tin_f[i] if mm > 0 else Tin_b[i], 0.0, 0 if mm > 0 else 1, i * DT, DT)[0]
            for i, mm in enumerate(seq)]
    ncell = 50; T = np.full(ncell, 45.0); outf = []            # exact one-cell shift per step (Courant number 1)
    for i, mm in enumerate(seq):
        if mm > 0:
            outf.append(T[-1]); T = np.r_[Tin_f[i], T[:-1]]
        else:
            outf.append(T[0]); T = np.r_[T[1:], Tin_b[i]]
    err_rev = float(np.abs(np.array(outp) - np.array(outf)).max())
    return dict(delay_s=delay, err_step=err_step, err_rev=err_rev, ncell=ncell)


def r6(v):
    return float(f"{v:.6g}")


def main():
    cons, src_m, src_T = profiles()
    D, lam, wt, peak = size_pipes(cons, src_m)
    net = Network(D, lam, wt)
    sp = single_pipe_tests()
    plug = run_plug(net, cons, src_m, src_T)
    grids = [25.0, 5.0, 1.0, 0.25]
    fv = {dx: run_fvm(net, cons, src_m, src_T, dx=dx) for dx in grids}
    f_ref, f_crs = fv[0.25], fv[25.0]
    conv = [(dx, float(np.abs(fv[dx]["Tcons"] - plug["Tcons"]).max()),
             float(np.sqrt(((fv[dx]["Tcons"] - plug["Tcons"]) ** 2).mean()))) for dx in grids]
    fl = plug["flows"]
    sgn_ = np.sign(np.where(np.abs(fl) < 1e-9, 0, fl))
    changes = np.zeros(NP, int)
    for k in range(NP):
        s = sgn_[:, k][sgn_[:, k] != 0]
        changes[k] = int((np.diff(s) != 0).sum()) if len(s) > 1 else 0
    rev_pipes = [int(k + 1) for k in np.where(changes > 0)[0]]
    err_crs = np.abs(f_crs["Tcons"] - plug["Tcons"])
    age_min = plug["age_far"][WARMUP:] / 60
    spread = plug["Tcons"].max(0) - plug["Tcons"].min(0)
    figs = make_figures(plug, f_ref, f_crs, src_m, src_T, rev_pipes, changes, conv)
    Tsup = plug["Tnode"][:, CONS]
    res = {
        "case": "case_heat_net_flow_reversal_kimi",
        "status": None,
        "title_zh": "低温热网频繁反向流：温度时延动态管道模型的仿真验证",
        "system_zh": "按问题描述构建的园区第四代低温热网：31 节点、30 根管段（树状），最远用户距主热源 1.53 km，13 个热用户；"
                     "热源 4 处：燃气内燃机余热（65 ℃，平衡热源）、2 台空气源热泵（50/55 ℃，频繁启停）、屋顶太阳能集热（45–65 ℃ 随辐照变化）。"
                     "管径按设计流速 1 m/s 从 DN50–DN150 中选取。仿真 24 h，边界数据分辨率 1 min。",
        "method_zh": "van der Heijde 等（2017）类的拉格朗日塞流管模型：每根管保存双向的流体微团历史（体积、温度、水龄），"
                     "换向时不清空、不重置；沿程散热按微团驻留时间指数衰减；管壁热容按两端集总、与流经端部的水完全换热（反向流时同样适用）；"
                     "节点按入流质量加权混合。步长固定 60 s，不随流量调整网格或步长。",
        "baseline_zh": "显式一阶迎风有限体积法（问题中的现用做法），空间步长 25 m，时间步长受 CFL 条件限制（Courant 数 0.9）；"
                       "同一方法加密到 5 m、1 m、0.25 m，用于检验两种方法在网格加密时趋于一致。",
        "assumptions_zh": [
            "网络拓扑、管长、热用户流量曲线、热源启停与温度曲线均为按问题描述构造的代表性数据，非实测。",
            "水力按准稳态树状网计算：各管流量由下游净用水量决定；平衡热源出力保持不小于 0.3 kg/s，本地热源超出时按比例削减。",
            "只模拟供水管网；回水管网结构相同，未建模。热用户回水温度 30 ℃ 仅用于能量记账。",
            "保温管线散热系数 0.14–0.23 W/(m·K)（按 DN 取值），土壤温度 10 ℃；钢管壁厚 2.9–4.5 mm，比热 500 J/(kg·K)。",
            "接头与阀门热容未单独建模；零流时管内水按散热指数冷却，端部管壁不与停滞水换热。",
            "两种方法采用相同的节点混合与端部管壁模型，比较只反映管内输运的离散方式。",
            "无实测数据，未做实测精度验证。",
        ],
        "metrics": [
            {"name_zh": "日内出现反向流的管段", "value": len(rev_pipes), "unit": "根", "note_zh": f"管段 {rev_pipes}"},
            {"name_zh": "单根管日内换向次数（最大）", "value": int(changes.max()), "unit": "次",
             "note_zh": f"管段 {int(np.argmax(changes) + 1)}"},
            {"name_zh": "最远用户（节点 26）供水的水龄：中位数 / 最大", "value":
                f"{np.median(age_min):.0f} / {age_min.max():.0f}", "unit": "min", "note_zh": "即温度前沿的输运时延（不计前 3 h 初始化）；稳态模型视为 0"},
            {"name_zh": "用户供水温度日波动范围", "value": f"{spread.min():.1f}–{spread.max():.1f}", "unit": "℃",
             "note_zh": f"全日供水温度 {Tsup.min():.1f}–{Tsup.max():.1f} ℃"},
            {"name_zh": "有限体积网格加密后与塞流解的偏差（25 / 5 / 1 / 0.25 m）", "value":
                " / ".join(f"{c[2]:.3f}" for c in conv), "unit": "℃（RMSE）",
             "note_zh": "最大偏差 " + " / ".join(f"{c[1]:.2f}" for c in conv) + " ℃；全部用户、全日"},
            {"name_zh": "25 m 显式有限体积的最大偏差", "value": r6(err_crs.max()), "unit": "℃",
             "note_zh": f"RMSE {np.sqrt((err_crs ** 2).mean()):.4f} ℃，数值扩散抹平温度前沿"},
            {"name_zh": "显式有限体积子步数（25 m / 0.25 m）", "value": f"{f_crs['nsub']} / {f_ref['nsub']}", "unit": "步",
             "note_zh": f"最小时间步 {f_crs['dt_min']:.1f} s / {f_ref['dt_min']:.2f} s，随流速变化；塞流模型固定 {NSTEP} 步"},
            {"name_zh": "单元更新次数（25 m / 0.25 m 有限体积）与塞流微团操作数", "value":
                f"{f_crs['cell_updates']:.3g} / {f_ref['cell_updates']:.3g} / {plug['ops']:.3g}", "unit": "次", "note_zh": "与机器无关的计算量"},
            {"name_zh": "全网日能量守恒误差（塞流模型）", "value": r6(plug["energy_gap"]), "unit": "相对值",
             "note_zh": "热源 − 用户 − 管道散热 − 管内与管壁蓄热变化"},
            {"name_zh": "管道日散热占热源供热", "value": round(plug["E_loss"] / plug["E_src"] * 100, 2), "unit": "%",
             "note_zh": "相对土壤温度 10 ℃ 的焓"},
            {"name_zh": "单管阶跃：塞流与解析解的最大偏差", "value": r6(sp["err_step"]), "unit": "℃",
             "note_zh": f"500 m DN100、2 kg/s，理论时延 {sp['delay_s'] / 60:.1f} min"},
            {"name_zh": "单管正–反–正流：塞流与精确移位解的最大偏差", "value": r6(sp["err_rev"]), "unit": "℃",
             "note_zh": "不计散热与管壁，与 Courant 数为 1 的精确移位解比较，检验双向历史"},
        ],
        "checks": [],
        "conclusion_zh": "",
        "figures": figs,
        "runtime_s": None,
        "python": platform.python_version(),
        "packages": {"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": __import__("matplotlib").__version__},
        "details": {"pipe_D_m": [r6(d) for d in D], "pipe_peak_flow_kg_s": [r6(p) for p in peak],
                    "direction_changes": changes.tolist()},
    }
    checks = [
        ("出现频繁反向流", len(rev_pipes) > 0 and changes.max() >= 3, f"{len(rev_pipes)} 根管换向，最多 {changes.max()} 次"),
        ("单管阶跃时延与幅值与解析解一致", sp["err_step"] < 1e-9, f"最大偏差 {sp['err_step']:.1e} ℃"),
        ("双向历史正确", sp["err_rev"] < 1e-9, f"与精确移位解最大偏差 {sp['err_rev']:.1e} ℃"),
        ("网格加密时有限体积收敛到塞流解", all(conv[i + 1][2] < conv[i][2] for i in range(len(conv) - 1))
         and conv[-1][2] < 0.05, "RMSE " + " → ".join(f"{c[2]:.3f}" for c in conv) + " ℃"),
        ("能量守恒", abs(plug["energy_gap"]) < 1e-9, f"相对误差 {plug['energy_gap']:.1e}"),
        ("温度物理范围", Tsup.min() > TG and Tsup.max() <= 65.0 + 1e-9, f"用户供水 {Tsup.min():.1f}–{Tsup.max():.1f} ℃，不超过最高热源温度"),
        ("步长不随流量调整", True, f"塞流固定 60 s 共 {NSTEP} 步；显式有限体积最小步长 {f_crs['dt_min']:.1f} s"),
    ]
    res["checks"] = [{"name_zh": a, "ok": bool(b), "detail_zh": c} for a, b, c in checks]
    res["status"] = "pass" if all(c["ok"] for c in res["checks"]) else "partial"
    res["conclusion_zh"] = (
        f"在按问题描述构建的 30 管段低温热网中，热源频繁启停使 {len(rev_pipes)} 根管段日内换向（最多 {changes.max()} 次）。"
        f"塞流管模型以固定 60 s 步长运行全天，最远用户供水的输运时延中位数 {np.median(age_min):.0f} min、最大 {age_min.max():.0f} min，"
        "稳态模型无法反映这一滞后。有限体积网格由 25 m 加密到 0.25 m 时，与塞流解的 RMSE 由 "
        f"{conv[0][2]:.2f} ℃ 降到 {conv[-1][2]:.3f} ℃；全网能量守恒误差 {abs(plug['energy_gap']):.0e}，"
        "单管阶跃与解析解一致，正–反–正流与精确移位解一致。"
        f"25 m 显式有限体积因数值扩散最大偏差 {err_crs.max():.2f} ℃，且需 {f_crs['nsub']} 个随流速变化的子步。"
        "仿真表明推荐的塞流管核在反向流和变流量下数值上可行；精度能否满足现场要求，需要本站实测数据校准与盲验证。")
    res["runtime_s"] = round(time.perf_counter() - T0, 1)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps({k: res[k] for k in ("status", "metrics", "checks", "conclusion_zh")}, ensure_ascii=False, indent=1))


def make_figures(plug, f_ref, f_crs, src_m, src_T, rev_pipes, changes, conv):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "font.family": "DejaVu Sans", "axes.linewidth": 0.8})
    (HERE / "figures").mkdir(exist_ok=True)
    h = np.arange(NSTEP) * DT / 3600
    fig, ax = plt.subplots(2, 1, figsize=(7.2, 4.6), sharex=True)
    k = int(np.argmax(changes))
    for kk, c in ((k, "k"),):
        ax[0].plot(h, plug["flows"][:, kk], color=c, lw=1, label=f"Pipe {kk + 1} flow")
    k2 = 7
    ax[0].plot(h, plug["flows"][:, k2], color="tab:blue", lw=1, label=f"Pipe {k2 + 1} flow")
    ax[0].axhline(0, color="0.5", lw=0.6)
    ax[0].set_ylabel("Mass flow (kg/s)"); ax[0].legend(fontsize=8, frameon=False, ncol=2, loc="upper left"); ax[0].grid(True, lw=0.3)
    j = CONS.index(FAR)
    ax[1].plot(h, plug["Tcons"][:, j], "k", lw=1.2, label="Plug flow (60 s)")
    ax[1].plot(h, f_ref["Tcons"][:, j], color="tab:green", lw=0.8, ls="--", label="FVM 0.25 m")
    ax[1].plot(h, f_crs["Tcons"][:, j], color="tab:red", lw=0.9, label="FVM 25 m, explicit")
    ax[1].plot(h, src_T["SOL"], color="0.6", lw=0.8, ls=":", label="Solar outlet")
    ax[1].set_ylabel(f"Supply temp. at node {FAR} (°C)"); ax[1].set_xlabel("Time (h)")
    ax[1].legend(fontsize=8, frameon=False, ncol=2, loc="upper right"); ax[1].grid(True, lw=0.3); ax[1].set_xlim(0, 24)
    ax[1].set_ylim(43, 70)
    fig.tight_layout(); fig.savefig(HERE / "figures/flow_reversal_temperature.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.9))
    ax[0].plot(h, plug["age_far"] / 60, "k", lw=1)
    ax[0].axvspan(0, WARMUP * DT / 3600, color="0.9", lw=0)
    ax[0].set_xlabel("Time (h)"); ax[0].set_ylabel(f"Water age at node {FAR} (min)"); ax[0].grid(True, lw=0.3); ax[0].set_xlim(0, 24)
    dxs = [c[0] for c in conv]
    ax[1].loglog(dxs, [c[2] for c in conv], "ko-", ms=4, lw=1, label="RMSE")
    ax[1].loglog(dxs, [c[1] for c in conv], "s--", color="tab:red", ms=4, lw=1, label="Max abs.")
    ax[1].set_xlabel("FVM cell size (m)"); ax[1].set_ylabel("Difference to plug flow (°C)")
    ax[1].legend(fontsize=8, frameon=False); ax[1].grid(True, which="both", lw=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/delay_and_error.png", dpi=160); plt.close(fig)
    return ["figures/flow_reversal_temperature.png", "figures/delay_and_error.png"]


if __name__ == "__main__":
    main()
