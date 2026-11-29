"""Independent network-equation checks for IES134 solutions.

Written separately from the iescore solver (no iescore import): the equations are rebuilt from the case JSON
(branch / pipe parameters) and evaluated at the given state.  What is checked, per carrier:

electric  AC power-flow mismatch  S_i = V_i conj(sum_j Y_ij V_j) baseMVA  against the specified injection
          Pg - Pd (non-slack buses) and Qg - Qd (PQ buses); Ybus from r, x, b, tap, shift, status (MATPOWER
          semantics) and bus shunts.  Unit MW / Mvar.
gas       nodal continuity  A f = load - supply  at non-slack nodes (m3/h); pipe law
          P_from^2 - P_to^2 = K(f) f|f|  with absolute pressure P = P_gauge + 101.325 kPa,
          K = 1.27e10 lambda rho (L/1000) / D_mm^5 (T/T0) Z, Altshul lambda = 0.11 (k/D + 68/Re)^0.25,
          Re = |v| D / nu (kinematic); reported as the equivalent pressure error res / (2 P_from) in kPa;
          slack pressure = P_slack.
heat/cold continuity  sum_in m - sum_out m = q_i  (kg/s), q_i = phi_i 1e3 / (cp s (Ts_i - To)) at loads and
          phi_i 1e3 / (cp s (Ts_set - Tr_i)) at fixed-power sources (computed here from phi and the temperatures);
          hydraulic law p_from - p_to = K m|m|, K = (1 + alpha) 8 lambda L / (pi^2 rho D^5),
          lambda = 0.11 (k/D)^0.25 (Pa; without node pressures: the loop residual of the least-squares fit);
          supply / return temperature drop theta_end = theta exp(-U pi D L / (1e3 cp |m|)) with mixing at nodes
          (K); slack and isolated sources at Ts_set.

The model assumptions are those of the iescore 'corrected' profile used for every platform reference (absolute
gas pressure, kinematic Reynolds number, Altshul friction, 'mix' return at loads, exact mass factor).  A solution
computed with another model variant fails these checks by design; ``ASSUMPTIONS_ZH`` states this to the client.

A check that cannot run is never a pass (``assess``): missing fields, an empty element set, or residuals that are not
finite (nan / inf in the solution, a division by zero) give passed = None ("未核验") with the element ids listed in
``not_verified_ids``; a finite residual above tolerance is a failure even when other elements are not finite.  Pipes
with a nan flow are not dropped: their end nodes' balances and the pipes' own law residuals are reported as not
verified.  Nodes with no inflow on one side are listed as not determined by the equations (not counted, not hidden).
The electric mismatch uses a row-local (sparse) Ybus product, so a nan voltage only affects the buses it is connected
to, and finite mismatches above tolerance elsewhere remain a definite failure.  ``not_verified_ids`` lists the elements
whose own values are missing or not finite first (buses, pipes and nodes), then the elements affected by them.
An element that is missing from the solution (some ids of a field absent) is treated exactly like an element with a
nan value: it is padded with nan, so only the equations that touch it become uncomputable, finite residuals above
tolerance elsewhere still give a failure, and the missing ids are listed first of all.  Only a field that is absent as a
whole (no element given) leaves the check items that need it as 未核验 without evaluation.
"""
from __future__ import annotations

import math

import numpy as np

from .envelope import check
from .units import P_ATM_KPA

ASSUMPTIONS_ZH = [
    "按平台参考解所用的 iescore corrected 模型核验：气网用绝对压力（表压 + 101.325 kPa）、运动黏度雷诺数、Altshul 摩阻；"
    "热网、冷网用 Altshul 粗糙区摩阻、沿程指数温降、负荷节点回水按 To 混合。按其他模型变体算出的解会被判为不满足。",
    "电网注入功率取该工况的设定值（负荷、设备固定调度、非平衡机组出力）；平衡节点不校核，PV 节点不校核无功。",
    "核验的是网络方程是否成立，不判断解是否为全局唯一解，也不检查设备容量限值（IES134 表 B1–B4 的容量尚未核验接入）。",
    "不能运行的检查项（缺字段、残差为 nan/inf、元件集为空）标为未核验并列出元件编号，不计为通过；"
    "总判定只有在全部必需检查都运行且通过时才是通过。",
]

TOL = {
    "electric_MW": 1e-3,        # 1 kW / 1 kvar
    "gas_cont_m3h": 1e-3,
    "gas_law_kPa": 1e-3,        # 1 Pa equivalent pressure error
    "gas_slack_kPa": 1e-6,
    "heat_cont_kgs": 1e-4,
    "heat_law_Pa": 1.0,
    "heat_T_K": 1e-3,
}

CARRIERS = ("electric", "gas", "heat", "cold")


# ------------------------------------------------------------------------------------------------- helpers
def rows_to_table(rows) -> dict:
    """rows: iterable of (carrier, local_id, global_id, quantity, unit, value, source) or dicts with those keys.
    Returns {(carrier, quantity): {global_id: float}} (non-numeric values skipped, 'nan' kept as nan)."""
    tab: dict = {}
    for r in rows:
        if isinstance(r, dict):
            car, gid, q, v = r["carrier"], r["global_id"], r["quantity"], r["value"]
        else:
            car, _l, gid, q, _u, v, _s = r
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        tab.setdefault((car, q), {})[str(gid)] = fv
    return tab


def solution_from_table(tab: dict) -> dict:
    """The solved state (canonical keys) contained in a results table."""
    sol = {}
    pick = {"electric": {"Vm": "Vm_pu", "Va": "Va_deg"}, "gas": {"P_gauge": "P_gauge_kPa", "f": "f_m3h"},
            "heat": {"m_kgs": "m_kgs", "Ts": "Ts_degC", "Tr": "Tr_degC", "p": "p_Pa"}}
    pick["cold"] = pick["heat"]
    for car, m in pick.items():
        d = {ck: tab[(car, q)] for q, ck in m.items() if (car, q) in tab}
        if d:
            sol[car] = d
    return sol


def _vec(values: dict, labels: list):
    """Vector in label order; returns (array, missing labels)."""
    miss = [l for l in labels if l not in values]
    return np.array([values.get(l, np.nan) for l in labels], float), miss


MAX_IDS = 50     # element ids listed per check


def assess(name: str, res, labels: list, tol: float, unit: str, note_zh: str, mask=None, *, required: bool = True,
           extra_bad: dict | None = None, causes: dict | None = None, missing: dict | None = None) -> dict:
    """One equation-set check over the elements selected by mask (all when None).

    passed True   every covered element has a finite residual within tol
    passed False  some covered element has a finite residual above tol (a definite failure, even if others are nan)
    passed None   未核验: the element set is empty, or no element failed but some residuals are not finite (nan / inf
                  from nan inputs or a division by zero); those element ids are listed, never dropped silently.
    causes:    {reason: [ids]} of elements of this check's own label space whose own input values are not finite
               (e.g. buses with a nan voltage); they are not verified, listed first and not counted twice when their
               own residual is also not finite.
    extra_bad: {reason: [ids]} of elements of another kind whose own values are not finite (e.g. pipes with nan flow
               in a node balance, nodes with nan pressure in a pipe law); listed right after ``causes``, counted
               separately (they are other elements).
    missing:   {reason: [ids]} of elements (of this check's kind or another) that are absent from the solution and were
               padded with nan; handled like ``causes`` / ``extra_bad`` and listed before everything else.
    ``not_verified_ids`` lists the missing elements first, then the elements whose own values are not finite, then the
    elements whose residual could not be computed only because of them (or of a division by zero), at most MAX_IDS in
    all; ``n_not_verified`` counts every distinct element, listed or not."""
    res = np.asarray(res, float).reshape(-1)
    cov = np.ones(res.shape, bool) if mask is None else np.asarray(mask, bool).reshape(-1)
    n_cov = int(cov.sum())
    if n_cov == 0:
        return check(name, None, None, tol, unit, None, f"未核验：该方程组没有可检查的元件（空集）；{note_zh}",
                     required=required, n_elements=0, n_not_verified=0, not_verified_ids=[])
    fin = cov & np.isfinite(res)
    gone = {k: list(dict.fromkeys(str(x) for x in v)) for k, v in (missing or {}).items() if v}
    own = {k: list(dict.fromkeys(str(x) for x in v)) for k, v in (causes or {}).items() if v}
    other = {k: list(dict.fromkeys(str(x) for x in v)) for k, v in (extra_bad or {}).items() if v}
    # missing first, then own non-finite values, then other elements' non-finite values (each element once)
    own_ids = list(dict.fromkeys(x for d in (gone, own, other) for v in d.values() for x in v))
    seen = set(own_ids)
    bad = [str(labels[i]) for i in np.where(cov & ~np.isfinite(res))[0]]
    bad_rest = [x for x in bad if x not in seen]             # residual not finite, own value present and finite
    w, worst = None, None
    if fin.any():
        r = np.where(fin, np.abs(res), -1.0)
        i = int(np.argmax(r))
        w, worst = float(r[i]), labels[i]
    note = note_zh
    for d in (gone, own, other):
        for k, v in d.items():
            note += f"；{len(v)} 个{k}，未核验：{', '.join(v[:12])}"
    if bad_rest:
        note += (f"；{'另有 ' if gone or own or other else ''}{len(bad_rest)} 个元件残差不是有限数（解中含 nan/inf、缺值或除零），"
                 f"这些元件未核验：{', '.join(bad_rest[:12])}")
    n_nv = len(own_ids) + len(bad_rest)
    if w is not None and w > tol:
        passed = False
    elif n_nv or w is None:
        passed = None
        if not n_nv:
            note = "未核验：没有残差为有限数的元件；" + note
        else:
            note = "未核验（部分元件无法计算残差）；" + note
    else:
        passed = True
    ids = own_ids + bad_rest
    return check(name, passed, w, tol, unit, worst, note, required=required, n_elements=n_cov,
                 n_not_verified=n_nv, not_verified_ids=ids[:MAX_IDS])


def node_balance(n: int, fr, to, flow) -> np.ndarray:
    """sum_in flow - sum_out flow per node, without nan spreading to nodes that the nan pipes do not touch
    (a dense incidence-matrix product would turn every node into nan through 0 * nan)."""
    r = np.zeros(n)
    np.add.at(r, np.asarray(to, int), flow)
    np.add.at(r, np.asarray(fr, int), -np.asarray(flow, float))
    return r


def _nonfinite(values, labels) -> list:
    v = np.asarray(values, float)
    return [labels[i] for i in np.where(~np.isfinite(v))[0]]


def _union(*lists) -> list:
    return list(dict.fromkeys(str(x) for l in lists for x in (l or [])))


def _split(nonfinite, miss) -> list:
    """Non-finite ids that are not missing (missing ids are padded with nan and reported as missing)."""
    m = set(map(str, miss or []))
    return [x for x in nonfinite if str(x) not in m]


def _nz(d: dict):
    d = {k: v for k, v in d.items() if v}
    return d or None


def _missing_check(name, miss, what):
    return check(name, None, note_zh=f"未核验：缺少 {len(miss)} 个{what}（如 {', '.join(map(str, miss[:3]))}），该方程组未核验",
                 n_not_verified=len(miss), not_verified_ids=[str(x) for x in miss[:MAX_IDS]])


# ------------------------------------------------------------------------------------------------- electric
def ybus(e: dict) -> np.ndarray:
    bus = np.asarray(e["bus"], float)
    br = np.asarray(e["branch"], float)
    base = float(e["baseMVA"])
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    nb = len(bus)
    Y = np.zeros((nb, nb), complex)
    for b in br:
        if b[10] <= 0:
            continue
        f, t = idx[int(b[0])], idx[int(b[1])]
        ys = 1.0 / complex(b[2], b[3])
        bc = b[4]
        tap = b[8] if b[8] != 0 else 1.0
        T = tap * np.exp(1j * math.radians(b[9]))
        Y[f, f] += (ys + 1j * bc / 2) / (T * np.conj(T))
        Y[t, t] += ys + 1j * bc / 2
        Y[f, t] += -ys / np.conj(T)
        Y[t, f] += -ys / T
    Y += np.diag((bus[:, 4] + 1j * bus[:, 5]) / base)
    return Y


def injected_current(Y: np.ndarray, V) -> np.ndarray:
    """I = Y V, row by row over each bus's nonzero admittance entries only (sparse product): a nan voltage makes only
    its own row and its neighbours' rows non-finite (a dense product would spread it to every bus through 0 * nan)."""
    V = np.asarray(V, complex)
    nz = Y != 0
    with np.errstate(invalid="ignore", over="ignore"):
        return np.where(nz, Y * V[None, :], 0.0).sum(axis=1)


def power_mismatch(e: dict, Vm, Va_deg, P_spec, Q_spec):
    """S_calc - S_spec (MW, Mvar) at every bus for the given voltages (Va in degrees) and specified injections.
    Row-local (sparse) Ybus product: non-finite voltages only affect the buses they are connected to."""
    V = np.asarray(Vm, float) * np.exp(1j * np.radians(np.asarray(Va_deg, float)))
    S = V * np.conj(injected_current(ybus(e), V)) * float(e["baseMVA"])
    return S.real - np.asarray(P_spec, float), S.imag - np.asarray(Q_spec, float)


def check_electric(case: dict, spec: dict, sol: dict, tol=None) -> list:
    tol = tol or TOL["electric_MW"]
    e = case["electric"]
    labels = [str(x) for x in e["bus_labels"]]
    Vm, m1 = _vec(sol.get("Vm_pu", {}), labels)
    Va, m2 = _vec(sol.get("Va_deg", {}), labels)
    if len(m1) == len(labels) or len(m2) == len(labels):     # a whole field absent: nothing can be evaluated
        return [_missing_check("electric.power_mismatch", _union(m1, m2), "母线电压")]
    miss = [l for l in labels if l in set(m1) | set(m2)]     # missing buses: padded with nan, like a nan voltage
    bt = spec.get(("electric", "bus_type"))
    types = np.array([bt[l] for l in labels]) if bt else np.asarray(e["bus"], float)[:, 1]
    g = lambda q: np.array([spec.get(("electric", q), {}).get(l, 0.0) for l in labels])
    with np.errstate(invalid="ignore", over="ignore"):
        dP, dQ = power_mismatch(e, Vm, Va, g("Pg") - g("Pd"), g("Qg") - g("Qd"))
    bad_v = _split([l for l in labels if l in set(_nonfinite(Vm, labels)) | set(_nonfinite(Va, labels))], miss)
    ex = _nz({"母线电压为 nan/inf（相连母线已计入）": bad_v})
    mi = _nz({"母线电压缺失（相连母线已计入）": miss})
    return [
        assess("electric.P_mismatch", dP, labels, tol, "MW",
               f"{int((types != 3).sum())} 个非平衡节点的有功功率平衡（自建导纳矩阵，独立于求解器）", types != 3, causes=ex,
               missing=mi),
        assess("electric.Q_mismatch", dQ, labels, tol, "Mvar", f"{int((types == 1).sum())} 个 PQ 节点的无功功率平衡",
               types == 1, causes=ex, missing=mi),
    ]


# ------------------------------------------------------------------------------------------------- gas
def gas_pipe_constants(g: dict):
    """Per pipe: C (pipe-law coefficient without lambda), D_mm, Re per unit |f| (f in m3/h)."""
    L = np.array([p["L_m"] for p in g["pipes"]], float)
    D = np.array([p["D_mm"] for p in g["pipes"]], float)
    C = 1.27e10 * g["rho"] * (L / 1000.0) / D ** 5 * (g["T"] / g["T0"]) * g.get("Z", 1.0)
    Dm = D / 1000.0
    re_per_f = (1.0 / (3600.0 * math.pi * Dm ** 2 / 4.0)) * Dm / g["nu"]
    return C, D, re_per_f


def gas_lambda(g: dict, f, D, re_per_f):
    af = np.abs(np.asarray(f, float))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(af > 0, 0.11 * (g["rough_mm"] / D + 68.0 / (re_per_f * np.where(af > 0, af, 1.0))) ** 0.25, 0.0)


def gas_flows_from_pressures(g: dict, P_gauge, iters: int = 60):
    """Pipe flows (m3/h) implied by the node gauge pressures through the steady pipe law (fixed point on the
    Altshul friction factor).  Used where a result reports pressures but no flows (transient end states)."""
    P = np.asarray(P_gauge, float)
    fr = np.array([p["from"] for p in g["pipes"]], int)
    to = np.array([p["to"] for p in g["pipes"]], int)
    Pa = P + P_ATM_KPA
    d = Pa[fr] ** 2 - Pa[to] ** 2
    C, D, rpf = gas_pipe_constants(g)
    lam = 0.11 * (g["rough_mm"] / D) ** 0.25            # fully rough start
    f = np.sign(d) * np.sqrt(np.abs(d) / (C * lam))
    for _ in range(iters):
        lam_new = gas_lambda(g, f, D, rpf)
        lam_new = np.where(lam_new > 0, lam_new, lam)
        f_new = np.sign(d) * np.sqrt(np.abs(d) / (C * lam_new))
        conv = np.nanmax(np.abs(f_new - f)) if np.isfinite(f_new).any() else 0.0
        f, lam = f_new, lam_new
        if conv < 1e-12:
            break
    return f


def check_gas(case: dict, spec: dict, sol: dict) -> list:
    g = case["gas"]
    nl = [str(n["label"]) for n in g["nodes"]]
    pl = [str(p["label"]) for p in g["pipes"]]
    P, mp = _vec(sol.get("P_gauge_kPa", {}), nl)
    f, mf = _vec(sol.get("f_m3h", {}), pl)
    out = []
    fr = np.array([p["from"] for p in g["pipes"]], int)
    to = np.array([p["to"] for p in g["pipes"]], int)
    slack = int(g["slack"])
    all_f, all_P = len(mf) == len(pl), len(mp) == len(nl)    # a whole field absent
    bad_f = _split(_nonfinite(f, pl), mf) if not all_f else []
    if all_f:
        out.append(_missing_check("gas.continuity", mf, "管道流量"))
    else:
        load = np.array([spec.get(("gas", "load"), {}).get(l, 0.0) for l in nl])
        sup = np.array([spec.get(("gas", "supply"), {}).get(l, 0.0) for l in nl])
        r = node_balance(len(nl), fr, to, f) - (load - sup)
        mask = np.ones(len(nl), bool); mask[slack] = False
        out.append(assess("gas.continuity", r, nl, TOL["gas_cont_m3h"], "m3/h", f"{len(nl) - 1} 个非平衡节点的流量连续性",
                          mask, extra_bad=_nz({"管道流量为 nan/inf（相邻节点已计入）": bad_f}),
                          missing=_nz({"管道流量缺失（相邻节点已计入）": mf})))
    slack_miss = _nz({"节点气压缺失": [nl[slack]] if nl[slack] in set(mp) else []})
    if all_P or all_f:
        out.append(_missing_check("gas.pipe_law", _union(mp, mf), "节点气压或管道流量"))
        if not all_P:
            out.append(assess("gas.slack_pressure", [P[slack] - float(g["P_slack_kPa"])], [nl[slack]], TOL["gas_slack_kPa"],
                              "kPa", f"气源节点表压应为 {g['P_slack_kPa']} kPa", missing=slack_miss))
        return out
    Pa = P + P_ATM_KPA
    C, D, rpf = gas_pipe_constants(g)
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        lam = gas_lambda(g, f, D, rpf)
        res = Pa[fr] ** 2 - Pa[to] ** 2 - C * lam * f * np.abs(f)
        dp = res / (2.0 * np.maximum(Pa[fr], 1e-9))
    bad_P = _split(_nonfinite(P, nl), mp)
    out.append(assess("gas.pipe_law", dp, pl, TOL["gas_law_kPa"], "kPa",
                      f"{len(pl)} 条管道的压降方程（绝对压力平方差，折算为等效压力误差）",
                      extra_bad=_nz({"节点气压为 nan/inf（相连管道已计入）": bad_P}),
                      causes=_nz({"管道流量为 nan/inf": bad_f}),
                      missing=_nz({"管道流量缺失": mf, "节点气压缺失（相连管道已计入）": mp})))
    out.append(assess("gas.slack_pressure", [P[slack] - float(g["P_slack_kPa"])], [nl[slack]], TOL["gas_slack_kPa"], "kPa",
                      f"气源节点表压应为 {g['P_slack_kPa']} kPa", missing=slack_miss))
    return out


# ------------------------------------------------------------------------------------------------- heat / cold
def thermal_pipe_K(h: dict) -> np.ndarray:
    Lm = np.array([p["L_m"] for p in h["pipes"]], float)
    Dm = np.array([p["D_mm"] for p in h["pipes"]], float) / 1000.0
    lam = 0.11 * (float(h["rough_mm"]) / 1000.0 / Dm) ** 0.25
    return (1.0 + float(h.get("alpha", 0.0))) * 8.0 * lam * Lm / (math.pi ** 2 * float(h["rho"]) * Dm ** 5)


def loop_law(h: dict, m, name: str, tol: float = None, note_extra: str = "", missing: dict | None = None,
             causes: dict | None = None) -> dict:
    """Loop pressure balance of the flows m (no node pressures): least-squares node pressures fitted to the pipe
    pressure drops K m|m| on the pipes with a finite flow; the residual is the loop imbalance.  Pipes with nan flow
    are listed as not verified."""
    tol = tol or TOL["heat_law_Pa"]
    pl = [str(p["label"]) for p in h["pipes"]]
    n, npipe = len(h["nodes"]), len(pl)
    fr = np.array([p["from"] for p in h["pipes"]], int)
    to = np.array([p["to"] for p in h["pipes"]], int)
    m = np.asarray(m, float)
    hd = thermal_pipe_K(h) * m * np.abs(m)
    ok = np.isfinite(hd)
    res = np.full(npipe, np.nan)
    keep = [k for k in range(n) if k != int(h["slack"])]
    if ok.any():
        A = np.zeros((npipe, n))
        A[np.arange(npipe), fr] = 1.0
        A[np.arange(npipe), to] = -1.0                  # A p = p_from - p_to
        Ak = A[ok][:, keep]
        sol_p, *_ = np.linalg.lstsq(Ak, hd[ok], rcond=None)
        res[ok] = Ak @ sol_p - hd[ok]
    return assess(name, res, pl, tol, "Pa", "未给节点压力：检查回路压降之和为零（最小二乘拟合节点压力后的残差）" + note_extra,
                  missing=missing, causes=causes)


def check_thermal(case: dict, carrier: str, spec: dict, sol: dict) -> list:
    h = case[carrier]
    nl = [str(n["label"]) for n in h["nodes"]]
    pl = [str(p["label"]) for p in h["pipes"]]
    n, npipe = len(nl), len(pl)
    m, mm = _vec(sol.get("m_kgs", {}), pl)
    Ts, ms = _vec(sol.get("Ts_degC", {}), nl)
    Tr, mr = _vec(sol.get("Tr_degC", {}), nl)
    out = []
    if len(mm) == npipe:        # no pipe flow given at all: no equation of this network can be evaluated
        return [_missing_check(f"{carrier}.network", _union(mm, ms, mr), "管道流量或节点供/回水温度")]
    miss_T = set(ms) | set(mr)  # missing elements are padded with nan and handled like nan values
    s = 1.0 if h.get("mode", carrier) == "heat" else -1.0
    cp, To, Ta, Tset = float(h["cp"]), float(h["To"]), float(h["Ta"]), float(h["Ts_set"])
    slack = int(h["slack"])
    phi_spec = spec.get((carrier, "phi"))
    phi = np.array([phi_spec.get(l, 0.0) for l in nl]) if phi_spec else np.array([x["phi_MW"] for x in h["nodes"]])
    fr = np.array([p["from"] for p in h["pipes"]], int)
    to = np.array([p["to"] for p in h["pipes"]], int)
    load = (phi > 0) & (np.arange(n) != slack)
    src = (phi < 0) & (np.arange(n) != slack)
    bad_m = _split(_nonfinite(m, pl), mm)
    bad_T = set(_nonfinite(Ts, nl)) | set(_nonfinite(Tr, nl))     # includes the missing (nan-padded) nodes
    ex_m = _nz({"管道流量为 nan/inf（相邻节点已计入）": bad_m})
    mi_m = _nz({"管道流量缺失（相邻节点已计入）": mm})

    def own_T(res, cover, extra_missing=None):
        """(missing, non-finite) dicts of the covered nodes whose own temperature is missing / not finite and whose
        residual is therefore not finite; missing pipes (extra_missing) are listed with the missing nodes."""
        res = np.asarray(res, float)
        ids = [l for i, l in enumerate(nl) if l in bad_T and cover[i] and not np.isfinite(res[i])]
        gone = {"节点供/回水温度缺失": [l for l in ids if l in miss_T]}
        gone.update(extra_missing or {})
        return _nz(gone), _nz({"节点供/回水温度为 nan/inf": [l for l in ids if l not in miss_T]})
    q = np.zeros(n)
    with np.errstate(divide="ignore", invalid="ignore"):
        q[load] = phi[load] * 1e3 / (cp * s * (Ts[load] - To))
        q[src] = phi[src] * 1e3 / (cp * s * (Tset - Tr[src]))
    r = node_balance(n, fr, to, m) - q
    mask = np.arange(n) != slack
    gone, own = own_T(r, mask, mi_m)
    out.append(assess(f"{carrier}.continuity", r, nl, TOL["heat_cont_kgs"], "kg/s",
                      f"{int(mask.sum())} 个非平衡节点的质量流量连续性（节点流量由负荷功率与温度独立算出）", mask, extra_bad=ex_m,
                      causes=own, missing=gone))
    # hydraulic law
    hd = thermal_pipe_K(h) * m * np.abs(m)
    p_sol = sol.get("p_Pa")
    if p_sol and all(l in p_sol for l in nl):
        p = np.array([p_sol[l] for l in nl], float)
        res = p[fr] - p[to] - hd
        bad_p = _nonfinite(p, nl)
        out.append(assess(f"{carrier}.hydraulic_law", res, pl, TOL["heat_law_Pa"], "Pa",
                          f"{npipe} 条管道的压降方程（用给出的节点压力）",
                          causes=_nz({"管道流量为 nan/inf": bad_m}),
                          extra_bad=_nz({"节点压力为 nan/inf（相连管道已计入）": bad_p}),
                          missing=_nz({"管道流量缺失": mm})))
    else:
        extra = ""
        if p_sol:
            extra = f"；给出的节点压力不全（缺 {sum(1 for l in nl if l not in p_sol)} 个），改用回路检查"
        out.append(loop_law(h, m, f"{carrier}.loop_law", note_extra=extra, missing=_nz({"管道流量缺失": mm}),
                            causes=_nz({"管道流量为 nan/inf": bad_m})))
    # temperatures
    sup_res, ret_res, sup_unc, ret_unc = thermal_temperature_residuals(h, m, Ts, Tr, q, src, load)
    c_sup, c_ret = _cover(n, sup_unc), _cover(n, ret_unc) & (np.arange(n) != slack)
    gone_s, own_s = own_T(sup_res, c_sup, mi_m)
    gone_r, own_r = own_T(ret_res, c_ret, mi_m)
    out.append(assess(f"{carrier}.supply_temperature", sup_res, nl, TOL["heat_T_K"], "K",
                      "供水温度：沿程指数温降与节点混合；平衡热源与独立热源为设定温度" + _unc_note(sup_unc, nl, "供水"),
                      c_sup, causes=own_s, extra_bad=ex_m, missing=gone_s))
    out.append(assess(f"{carrier}.return_temperature", ret_res, nl, TOL["heat_T_K"], "K",
                      "回水温度：沿程温降与节点混合（负荷出口水温 To）" + _unc_note(ret_unc, nl, "回水"),
                      c_ret, causes=own_r, extra_bad=ex_m, missing=gone_r))
    return out


def _cover(n: int, excluded: list) -> np.ndarray:
    c = np.ones(n, bool)
    c[list(excluded)] = False
    return c


def _unc_note(idx: list, nl: list, side: str) -> str:
    if not idx:
        return ""
    return f"；{len(idx)} 个节点{side}侧无来流（该温度不由方程确定，不计入）：{', '.join(nl[i] for i in idx[:8])}"


def thermal_temperature_residuals(h: dict, m, Ts, Tr, q, src, load, Tsrc=None):
    """Supply / return temperature residuals (K) per node.  A node whose own temperatures, node flow or any incident
    pipe flow is not finite gets nan (reported as not verified).  Nodes with no inflow on either side and no source
    are returned per side as 'unconstrained' (that temperature is not determined by the equations).  Tsrc: supply
    temperature of the fixed-power sources and the slack (default Ts_set)."""
    n = len(h["nodes"])
    cp, To, Ta = float(h["cp"]), float(h["To"]), float(h["Ta"])
    Tset = float(h["Ts_set"]) if Tsrc is None else float(Tsrc)
    slack = int(h["slack"])
    fr = np.array([p["from"] for p in h["pipes"]], int)
    to = np.array([p["to"] for p in h["pipes"]], int)
    Lm = np.array([p["L_m"] for p in h["pipes"]], float)
    Dm = np.array([p["D_mm"] for p in h["pipes"]], float) / 1000.0
    U = np.array([p["U"] for p in h["pipes"]], float)
    m = np.asarray(m, float)
    decay = U * math.pi * Dm * Lm / (cp * 1000.0)
    finite_m = np.isfinite(m)
    mz = np.where(finite_m, m, 0.0)
    up = np.where(mz >= 0, fr, to)
    dn = np.where(mz >= 0, to, fr)
    am = np.abs(mz)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        fai = np.where(am > 0, np.exp(-decay / np.where(am > 0, am, 1.0)), 0.0)
    th, thr = Ts - Ta, Tr - Ta
    bad_node = ~np.isfinite(Ts) | ~np.isfinite(Tr) | ~np.isfinite(q)
    for k in np.where(~finite_m)[0]:
        bad_node[fr[k]] = bad_node[to[k]] = True
    sup_res = np.zeros(n)
    ret_res = np.zeros(n)
    sup_unc, ret_unc = [], []
    with np.errstate(invalid="ignore", over="ignore"):
        for i in range(n):
            if bad_node[i]:
                sup_res[i] = ret_res[i] = np.nan
                continue
            if i == slack:
                sup_res[i] = Ts[i] - Tset
                continue
            inn = np.where((dn == i) & (am > 0))[0]
            win = am[inn].sum()
            inj = -q[i] if (src[i] and q[i] < 0) else 0.0
            sup_ok = ret_ok = False
            if src[i] and win == 0:
                sup_res[i] = Ts[i] - Tset
                sup_ok = True
            elif win + inj > 0:
                sup_res[i] = ((win + inj) * th[i] - (am[inn] * th[up[inn]] * fai[inn]).sum() - inj * (Tset - Ta)) / (win + inj)
                sup_ok = True
            rin = np.where((up == i) & (am > 0))[0]
            rw = am[rin].sum()
            own = q[i] if (load[i] and q[i] > 0) else 0.0
            if rw + own > 0:
                ret_res[i] = ((rw + own) * thr[i] - (am[rin] * thr[dn[rin]] * fai[rin]).sum() - own * (To - Ta)) / (rw + own)
                ret_ok = True
            if not sup_ok:
                sup_unc.append(i)
            if not ret_ok:
                ret_unc.append(i)
    return sup_res, ret_res, sup_unc, ret_unc


def check_solution(case: dict, spec: dict, sol: dict, carriers=CARRIERS) -> list:
    """All checks for the carriers present in sol (others reported as not checkable)."""
    out = []
    for car in carriers:
        if car not in sol or car not in case:
            out.append(check(f"{car}.network", None, note_zh="未给出该能流的解，未核验"))
            continue
        if car == "electric":
            out += check_electric(case, spec, sol[car])
        elif car == "gas":
            out += check_gas(case, spec, sol[car])
        else:
            out += check_thermal(case, car, spec, sol[car])
    return out
