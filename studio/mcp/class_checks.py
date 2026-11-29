"""Independent class-specific checks for the outputs of the class-baseline packages (run_class_baseline).

The steady network verifier (verify.py) only applies to an IES134 steady network state.  The nine class baselines
return other kinds of output (island equilibria, continuation curves, transients, distributions, estimates).  This
module rebuilds, for each class, the checks that are physically meaningful and computable from the case data
(case JSON, the base steady reference) and the shared scenario definition (scenarios/<id>/scenario.json and its CSV
tables).  It never imports or calls baseline code: the equations are written here (or taken from verify.py) and
evaluated at the numbers the baseline reported.

Every check is an envelope.check item.  A check that could not run is "未核验" (passed None) with its reason; where a
part of the output has no meaningful independent check, a required "未核验" item says so, so that the overall verdict
cannot read "pass" for numbers nobody checked.  Items marked required = False are outside the output's scope.

    power_flow.distribution  AC power-flow mismatch of the reported bus voltages (verify.check_electric)
    power_flow.islanded      AC P/Q balance at every bus with DS removed, droop units at their reported P/Q;
                             P-f and Q-V droop laws of scenario I1; angle reference
    other.stability          lambda = 1 point against the base reference; AC P/Q balance at every curve point with
                             the reported loads and generation; load scaling and generator-sharing laws; nose = the
                             curve maximum within the scenario lambda accuracy; smallest singular value of the
                             reduced power-flow Jacobian recomputed here and compared with the reported one; the
                             extended (distributed-slack) Jacobian is near-singular at the nose; gas network
                             continuity along the curve (flows implied by the reported pressures)
    gas_net.dynamic          initial state satisfies the steady gas equations (flows implied by the pressures, nodal
                             continuity incl. slack inflow); total line pack at t=0 recomputed from the steady
                             pressure profile; mass conservation over the horizon (line-pack change = integral of
                             slack inflow - demand + supply, demand from the scenario profile); the final state,
                             once stationary, satisfies the steady equations at the final demand
    heat_net.dynamic /       initial state satisfies the steady heat equations; quasi-steady hydraulics at every
    heat_net.quasi_dynamic   output time (nodal continuity with the scenario withdrawals, loop pressure balance);
                             global energy balance (sources = loads + pipe losses) and the steady temperature
                             equations at the stationary final state
    mef_dynamic              initial state equals the scenario initial_state.json; gas continuity at t=0 and at the
                             stationary final state (pressures + reported CCHP draw); electric (Vm only) and heat
                             (supply temperatures only) outputs cannot be checked: required 未核验 items
    probabilistic            quantile order; distribution-free moment/quantile bounds (|mean - median| <= std,
                             Cantelli bounds for q05/q95); zero variance at boundary-fixed outputs; slack gas inflow
                             variance >= the variance of the independent native gas loads; the quantiles themselves
                             have no Monte Carlo reference: required 未核验 item
    other.state_estimation   WLS objective recomputed per draw from the estimated state and the regenerated seeded
                             measurements; chi-square consistency of the mean objective over the draws; the heat
                             estimate satisfies the exact constraints (junction continuity, loop balance, supply
                             transport and mixing)

Transient trajectories between the stationary end points (PDE discretisation accuracy) have no independent fine-grid
reference here (scenario reference.status: definition only); this is stated as a required 未核验 item.
"""
from __future__ import annotations

import csv
import json
import math
from functools import lru_cache

import numpy as np

from . import ies134 as I
from . import paths
from . import verify as V
from .envelope import check
from .units import P_ATM_KPA

STATIONARY_TOL = {"gas_kPa": 1e-6, "heat_K": 1e-6, "heat_kgs": 1e-6}   # last output step: no change => stationary


# ------------------------------------------------------------------------------------------- scenario data
def scenario_dir(sid: str):
    return paths.baselines_dir() / "scenarios" / sid


@lru_cache(maxsize=16)
def _scenario_cached(sid: str) -> str:
    return (scenario_dir(sid) / "scenario.json").read_text(encoding="utf-8")


def scenario(sid: str) -> dict:
    return json.loads(_scenario_cached(sid))


def table(sid: str, name: str) -> list:
    with open(scenario_dir(sid) / name, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def profile(sid: str, name: str, col: str, t, how: str) -> np.ndarray:
    """Profile value at times t: 'linear' (piecewise linear) or 'hold' (right-continuous zero-order hold)."""
    rows = table(sid, name)
    ts = np.array([float(r["t_s"]) for r in rows])
    vs = np.array([float(r[col]) for r in rows])
    t = np.asarray(t, float)
    if how == "linear":
        return np.interp(t, ts, vs)
    idx = np.searchsorted(ts, t, side="right") - 1
    return vs[np.clip(idx, 0, len(vs) - 1)]


def _rel_tol(sid: str) -> float:
    return float((scenario(sid).get("comparison") or {}).get("relative_tolerance") or 1e-6)


@lru_cache(maxsize=1)
def _base():
    case = I.load_case("base")
    spec = V.rows_to_table(I.reference_rows("base"))
    return case, spec


def _not_run(name: str, reason: str, required: bool = True) -> dict:
    return check(name, None, note_zh="未核验：" + reason, required=required)


def _rename(checks: list, prefix: str, suffix_zh: str = "") -> list:
    for c in checks:
        c["name"] = f"{prefix}.{c['name']}"
        if suffix_zh:
            c["note_zh"] = (c.get("note_zh") or "") + suffix_zh
    return checks


def _arr(x):
    try:
        return np.asarray(x, float)
    except (TypeError, ValueError):
        return None


def _labels_ok(got, want) -> bool:
    return got is not None and [str(x) for x in got] == [str(x) for x in want]


def _reorder(mat, got_ids, want_ids):
    """Columns of mat (T x n) reordered from got_ids to want_ids; None when an id is missing."""
    pos = {str(k): i for i, k in enumerate(got_ids or [])}
    if any(str(w) not in pos for w in want_ids):
        return None
    m = np.asarray(mat, float)
    return m[..., [pos[str(w)] for w in want_ids]]


# ------------------------------------------------------------------------------------------- electric helpers
def _bus_maps(e: dict):
    labels = [str(x) for x in e["bus_labels"]]
    nums = [int(b[0]) for b in e["bus"]]
    return labels, nums, {n: i for i, n in enumerate(nums)}


def _gen_bus_index(e: dict) -> np.ndarray:
    _l, _n, idx = _bus_maps(e)
    return np.array([idx[int(g[0])] for g in e["gen"]], int)


def _base_gen_PQ(e: dict, spec: dict):
    """Per gen row base P/Q (MW, Mvar) from the reference ('electric_gen' rows keyed '<bus label>:<gen label>')."""
    labels, _n, _i = _bus_maps(e)
    gb = _gen_bus_index(e)
    P = spec.get(("electric_gen", "Pg"), {})
    Q = spec.get(("electric_gen", "Qg"), {})
    keys = [f"{labels[gb[k]]}:{e['gen_labels'][k]}" for k in range(len(e["gen"]))]
    miss = [k for k in keys if k not in P or k not in Q]
    return np.array([P.get(k, np.nan) for k in keys]), np.array([Q.get(k, np.nan) for k in keys]), miss


def _per_bus(e: dict, gen_vals) -> np.ndarray:
    nb = len(e["bus"])
    out = np.zeros(nb)
    np.add.at(out, _gen_bus_index(e), np.nan_to_num(np.asarray(gen_vals, float), nan=np.nan))
    return out


def jacobian_polar(e: dict, Vm, Va_rad, pv_mask, ref_mask):
    """Standard reduced polar Jacobian (p.u.): rows P(non-ref), Q(PQ); columns theta(non-ref), Vm(PQ)."""
    Y = V.ybus(e)
    Vc = np.asarray(Vm, float) * np.exp(1j * np.asarray(Va_rad, float))
    Ib = Y @ Vc
    dS_dVa = 1j * np.diag(Vc) @ np.conj(np.diag(Ib) - Y @ np.diag(Vc))
    Vn = Vc / np.abs(Vc)
    dS_dVm = np.diag(Vc) @ np.conj(Y @ np.diag(Vn)) + np.conj(np.diag(Ib)) @ np.diag(Vn)
    nref = np.where(~ref_mask)[0]
    pq = np.where(~ref_mask & ~pv_mask)[0]
    J = np.block([[dS_dVa.real[np.ix_(nref, nref)], dS_dVm.real[np.ix_(nref, pq)]],
                  [dS_dVa.imag[np.ix_(pq, nref)], dS_dVm.imag[np.ix_(pq, pq)]]])
    return J, dS_dVa, dS_dVm


# ------------------------------------------------------------------------------------------- distribution
def distribution(scen: str, res: dict) -> list:
    case = I.load_case(scen)
    spec = V.rows_to_table(I.reference_rows(scen))
    r, ids = res.get("results") or {}, res.get("identifiers") or {}
    labels = ids.get("bus_labels") or []
    sol = {"electric": {"Vm_pu": dict(zip(labels, r.get("Vm_pu") or [])), "Va_deg": dict(zip(labels, r.get("Va_deg") or []))}}
    checks = V.check_solution(case, spec, sol, carriers=["electric"])
    for c in checks:
        c["note_zh"] = (c.get("note_zh") or "") + f"（基准包输出的 111 节点电压，工况 {scen}）"
    for car in ("gas", "heat", "cold"):
        checks.append(check(f"{car}.network", None, note_zh="不适用：该基准包只求电网（并网配电网稳态潮流），不输出该能流状态",
                            required=False))
    return checks


# ------------------------------------------------------------------------------------------- islanded droop
def islanded(scen: str, res: dict) -> list:
    case, spec = _base()
    e = case["electric"]
    labels, nums, idx = _bus_maps(e)
    sc = scenario(scen)
    r = res.get("results") or {}
    out = []
    Vm = _reorder([r.get("bus_voltage_magnitude_pu") or []], res.get("bus_labels"), labels)
    Va = _reorder([r.get("bus_voltage_angle_rad") or []], res.get("bus_labels"), labels)
    f = (r.get("frequency_Hz") or [None])[0]
    Pd_ = np.asarray(r.get("droop_unit_P_MW") or [], float)
    Qd_ = np.asarray(r.get("droop_unit_Q_Mvar") or [], float)
    units = (sc.get("droop") or {}).get("units") or []
    if Vm is None or Va is None or f is None or len(Pd_) != len(units) or len(Qd_) != len(units):
        return [_not_run("islanded.network", "输出缺少母线电压、频率或下垂机组功率（或母线编号与算例不一致），孤岛方程无法列写")]
    Vm, Va = Vm[0], Va[0]
    Pg0, Qg0, miss = _base_gen_PQ(e, spec)
    if miss:
        return [_not_run("islanded.network", f"参考解缺少 {len(miss)} 台机组的基态出力")]
    Pg, Qg = Pg0.copy(), Qg0.copy()
    ev = sc.get("events") or {}
    Pg[0] = Qg[0] = 0.0                                   # DS row 0 out of service (scenario events.action)
    names = res.get("droop_unit_names") or [u.get("name") for u in units]
    for k, u in enumerate(units):
        Pg[int(u["gen_row"])] = Pd_[k]
        Qg[int(u["gen_row"])] = Qd_[k]
    g = lambda q: np.array([spec.get(("electric", q), {}).get(l, 0.0) for l in labels])
    with np.errstate(invalid="ignore"):
        dP, dQ = V.power_mismatch(e, Vm, np.degrees(Va), _per_bus(e, Pg) - g("Pd"), _per_bus(e, Qg) - g("Qd"))
    tol = V.TOL["electric_MW"]
    out.append(V.assess("islanded.P_balance", dP, labels, tol, "MW",
                        "全部 111 个母线的有功功率平衡（自建导纳矩阵；DS 退出、两台下垂机组取输出功率、其他机组保持基态出力；"
                        "额定频率阻抗、恒功率负荷，与场景定义一致；无平衡节点）"))
    out.append(V.assess("islanded.Q_balance", dQ, labels, tol, "Mvar", "全部 111 个母线的无功功率平衡"))
    d = sc.get("droop") or {}
    f0 = float(d.get("nominal_frequency_Hz", 50.0))
    base = float(d.get("power_base_MVA", 100.0))
    rp, rq, tp, tq = [], [], [], []
    for k, u in enumerate(units):
        bi = idx[int(u["bus"])]
        rp.append(f - f0 * (1.0 - float(u["m_p_pu_frequency_per_pu_P"]) * (Pd_[k] - float(u["P0_MW"])) / base))
        rq.append(Vm[bi] - (float(u["V0_pu"]) - float(u["n_q_pu_voltage_per_pu_Q"]) * (Qd_[k] - float(u["Q0_Mvar"])) / base))
        tp.append(f0 * float(u["m_p_pu_frequency_per_pu_P"]) / base * tol)       # = droop slope x 1 kW
        tq.append(float(u["n_q_pu_voltage_per_pu_Q"]) / base * tol)              # = droop slope x 1 kvar
    out.append(V.assess("islanded.droop_P_f_law", rp, list(names), min(tp), "Hz",
                        "P-f 下垂律 f/f0 = 1 - m_p (P - P0)/S_base（场景 I1 的参数；容差 = 下垂斜率 × 1 kW）"))
    out.append(V.assess("islanded.droop_Q_V_law", rq, list(names), min(tq), "p.u.",
                        "Q-V 下垂律 Vm = V0 - n_q (Q - Q0)/S_base（容差 = 下垂斜率 × 1 kvar）"))
    ref = (d.get("angle_reference") or {})
    if ref.get("bus") in idx:
        out.append(V.assess("islanded.angle_reference", [Va[idx[int(ref['bus'])]] - float(ref.get("angle_rad", 0.0))],
                            [labels[idx[int(ref["bus"])]]], 1e-9, "rad", f"相角参考母线 {ref['bus']} 的相角"))
    return out


# ------------------------------------------------------------------------------------------- continuation power flow
def stability(scen: str, res: dict) -> list:
    case, spec = _base()
    e = case["electric"]
    labels, nums, idx = _bus_maps(e)
    sc = scenario(scen)
    r, md = res.get("results") or {}, res.get("metadata") or {}
    out = []
    lam = _arr(r.get("lambda_1"))
    Vm = _reorder(r.get("bus_Vm_pu") or [], md.get("bus_labels"), labels)
    Va = _reorder(r.get("bus_Va_rad") or [], md.get("bus_labels"), labels)
    if lam is None or Vm is None or Va is None or len(lam) == 0:
        return [_not_run("stability.curve", "输出缺少 λ 序列或母线电压（或母线编号与算例不一致）")]
    N = len(lam)
    pts = [f"#{k}(λ={lam[k]:.4f})" for k in range(N)]
    # lambda = 1 point against the base steady reference (independent verifier + deviation)
    if abs(lam[0] - 1.0) < 1e-12:
        sol = {"electric": {"Vm_pu": dict(zip(labels, Vm[0])), "Va_deg": dict(zip(labels, np.degrees(Va[0])))}}
        out += _rename(V.check_solution(case, spec, sol, carriers=["electric"]), "stability.lambda1_point",
                       "（连续潮流曲线第 1 点 λ=1，即基态运行点）")
    else:
        out.append(_not_run("stability.lambda1_point", "曲线首点不是 λ=1，无法与基态参考对照"))
    # injections at every point
    pq = table(scen, "pq_loads.csv")
    P0n = np.zeros(len(labels)); Q0n = np.zeros(len(labels))
    for row in pq:
        P0n[idx[int(row["bus"])]] += float(row["base_P_MW"])
        Q0n[idx[int(row["bus"])]] += float(row["base_Q_Mvar"])
    g = lambda q: np.array([spec.get(("electric", q), {}).get(l, 0.0) for l in labels])
    devP, devQ = g("Pd") - P0n, g("Qd") - Q0n             # device electric inputs held at base
    nP = _reorder(r.get("native_load_P_MW") or [], md.get("bus_labels"), labels)
    nQ = _reorder(r.get("native_load_Q_Mvar") or [], md.get("bus_labels"), labels)
    GP, GQ = _arr(r.get("generation_P_MW")), _arr(r.get("generation_Q_Mvar"))
    tol = V.TOL["electric_MW"]
    if nP is None or nQ is None or GP is None or GQ is None or GP.shape != (N, len(e["gen"])):
        out.append(_not_run("stability.curve_power_balance", "输出缺少逐点负荷或机组出力，曲线各点的潮流方程无法列写"))
    else:
        dP = np.full((N, len(labels)), np.nan); dQ = np.full((N, len(labels)), np.nan)
        with np.errstate(invalid="ignore"):
            for k in range(N):
                dP[k], dQ[k] = V.power_mismatch(e, Vm[k], np.degrees(Va[k]), _per_bus(e, GP[k]) - devP - nP[k],
                                                _per_bus(e, GQ[k]) - devQ - nQ[k])
        lab = [f"{l}@{p}" for p in pts for l in labels]
        out.append(V.assess("stability.curve_P_balance", dP.reshape(-1), lab, tol, "MW",
                            f"曲线全部 {N} 个点（含鼻点与鼻点后下支）每个母线的有功功率平衡：自建导纳矩阵，注入取该点报告的机组出力、"
                            "报告的原生负荷与保持基态的设备用电"))
        out.append(V.assess("stability.curve_Q_balance", dQ.reshape(-1), lab, tol, "Mvar",
                            f"曲线全部 {N} 个点每个母线的无功功率平衡"))
        sP = nP - lam[:, None] * P0n[None, :]
        sQ = nQ - lam[:, None] * Q0n[None, :]
        out.append(V.assess("stability.load_scaling_law", np.concatenate([sP.reshape(-1), sQ.reshape(-1)]),
                            [f"P:{x}" for x in lab] + [f"Q:{x}" for x in lab], tol, "MW",
                            "原生负荷 P = λ P0、Q = λ Q0（P0、Q0 取场景 pq_loads.csv）"))
        shares = table(scen, "generator_shares.csv")
        inc = _arr(r.get("balance_increment_MW"))
        if inc is not None and len(inc) == N and len(shares) == len(e["gen"]):
            P0g = np.array([float(s["base_P_MW"]) for s in shares])
            part = np.array([float(s["participation"]) for s in shares])
            sh = GP - (P0g[None, :] + part[None, :] * inc[:, None])
            out.append(V.assess("stability.generator_sharing_law", sh.reshape(-1),
                                [f"{s['name']}@{p}" for p in pts for s in shares], tol, "MW",
                                "机组出力 P_g = P_g0 + 参与因子 × ΔP_total（generator_shares.csv；ΔP_total 为报告的平衡增量）"))
        else:
            out.append(_not_run("stability.generator_sharing_law", "输出缺少平衡增量序列或机组数与场景表不一致"))
    # nose
    acc = float((sc.get("sampling") or {}).get("termination_lambda_accuracy") or 1e-4)
    lmax = r.get("lambda_max_1")
    ni = md.get("nose_index")
    if lmax is None or ni is None or not (0 <= int(ni) < N):
        out.append(_not_run("stability.nose_is_curve_maximum", "输出缺少 λ_max 或鼻点序号"))
    else:
        ni = int(ni)
        before = np.diff(lam[: ni + 1])
        after = lam[ni + 1:]
        resid = [float(lmax) - float(np.max(lam)), float(lmax) - float(lam[ni]),
                 max(0.0, -float(before.min())) if before.size else 0.0,
                 max(0.0, float(after.max()) - float(lmax)) if after.size else 0.0]
        out.append(V.assess("stability.nose_is_curve_maximum", resid,
                            ["λ_max-max(λ)", "λ_max-λ[nose]", "鼻点前λ单调递增", "鼻点后λ不超过λ_max"], acc, "-",
                            f"报告的 λ_max 等于曲线最大值且位于鼻点；鼻点前 λ 单调递增，鼻点后下支 λ 不超过 λ_max（容差为场景规定的 λ 精度 {acc:g}）"))
    # Jacobian: recompute the reported smallest singular value; extended Jacobian near-singular at the nose
    types = np.asarray(e["bus"], float)[:, 1]
    pv, ref = types == 2, types == 3
    sig_rep = _arr(r.get("minimum_Jacobian_singular_value_1"))
    if sig_rep is not None and len(sig_rep) == N and np.isfinite(Vm).all():
        sig = np.full(N, np.nan)
        ext = np.full(N, np.nan)
        shares = table(scen, "generator_shares.csv")
        part = np.array([float(s["participation"]) for s in shares]) if len(shares) == len(e["gen"]) else None
        for k in range(N):
            J, dVa, dVm = jacobian_polar(e, Vm[k], Va[k], pv, ref)
            sig[k] = np.linalg.svd(J, compute_uv=False).min()
            if part is not None and k in (0, int(ni) if ni is not None else 0):
                nref = np.where(~ref)[0]; pqi = np.where(~ref & ~pv)[0]
                # distributed slack: P rows at every bus, Q rows at PQ buses; theta(non-ref), Vm(PQ), balance increment
                col_b = np.zeros(len(labels)); np.add.at(col_b, _gen_bus_index(e), -part)
                Je = np.block([[dVa.real[:, nref], dVm.real[:, pqi], col_b[:, None] / float(e["baseMVA"])],
                               [dVa.imag[np.ix_(pqi, nref)], dVm.imag[np.ix_(pqi, pqi)], np.zeros((len(pqi), 1))]])
                ext[k] = np.linalg.svd(Je, compute_uv=False).min()
        rel = (sig - sig_rep) / np.maximum(np.abs(sig_rep), 1e-300)
        out.append(V.assess("stability.jacobian_singular_value_recomputed", rel, pts, 1e-6, "-",
                            "按场景定义（行 P 非平衡、Q PQ；列 θ 非平衡、Vm PQ；按 baseMVA 标幺）在本服务独立组装雅可比矩阵，"
                            "逐点最小奇异值与基准包报告值的相对偏差"))
        if ni is not None and np.isfinite(ext[0]) and np.isfinite(ext[int(ni)]):
            ratio = ext[int(ni)] / ext[0]
            # a regular fold: sigma_min of the extended Jacobian vanishes like sqrt(lambda_max - lambda); a point within
            # the lambda accuracy of the fold has ratio of order sqrt(acc); 1e-3 bounds that with a wide margin
            out.append(check("stability.nose_extended_jacobian_singular", bool(ratio <= 1e-3), ratio, 1e-3, "-",
                             pts[int(ni)], "鼻点处分布式平衡（机组参与因子）扩展雅可比的最小奇异值与 λ=1 处之比；鞍结分岔点该矩阵奇异"))
        else:
            out.append(_not_run("stability.nose_extended_jacobian_singular", "缺少鼻点序号或机组参与因子，扩展雅可比无法组装"))
    else:
        out.append(_not_run("stability.jacobian_singular_value_recomputed", "输出缺少逐点最小奇异值或电压含 nan"))
    # gas network along the curve (flows implied by the reported pressures, CCHP draw as reported)
    out.append(_stability_gas(case, spec, r, md, lam, pts))
    out.append(_not_run("stability.heat_along_curve",
                        "曲线各点只输出热网供水温度（无流量、回水温度），热网方程无法列写；热网结果只由基准包自身报告"))
    return out


def _gas_loads_with_cchp(case, spec, draw_m3h):
    g = case["gas"]
    nl = [str(n["label"]) for n in g["nodes"]]
    load = np.array([spec.get(("gas", "load"), {}).get(l, 0.0) for l in nl])
    sup = np.array([spec.get(("gas", "supply"), {}).get(l, 0.0) for l in nl])
    cchp = (case.get("devices") or {}).get("cchp") or []
    base_draw = (spec.get(("coupling", "CCHP_G")) or {}).get("CCHP_G")
    if draw_m3h is not None and cchp and base_draw is not None:
        load = load.copy()
        load[int(cchp[0]["gas_node"])] += float(draw_m3h) - float(base_draw)
    return load, sup


def _gas_continuity_from_pressures(g, P, load, sup, slack_inflow_m3h=None):
    """Nodal balance residual (m3/h) of the flows implied by node gauge pressures P; slack node included when its
    inflow is given."""
    nl = [str(n["label"]) for n in g["nodes"]]
    fr = np.array([p["from"] for p in g["pipes"]], int)
    to = np.array([p["to"] for p in g["pipes"]], int)
    f = V.gas_flows_from_pressures(g, P)
    s = sup.copy()
    slack = int(g["slack"])
    mask = np.ones(len(nl), bool)
    if slack_inflow_m3h is None:
        mask[slack] = False
    else:
        s[slack] = float(slack_inflow_m3h)
    return V.node_balance(len(nl), fr, to, f) - (load - s), mask, nl


def _gas_tol(load) -> float:
    # pipe flows are inferred from pressure differences (f ~ sqrt(dp^2)); with pressures reported by a solver of
    # relative tolerance 1e-6 the implied nodal balance is accurate to about 1e-6 of the throughput, so the check uses
    # max(steady verifier tolerance, 1e-6 x total demand)
    return max(V.TOL["gas_cont_m3h"], 1e-6 * float(np.sum(np.abs(load))))


def _stability_gas(case, spec, r, md, lam, pts) -> dict:
    g = case["gas"]
    nl = [str(n["label"]) for n in g["nodes"]]
    P = _reorder(r.get("gas_pressure_kPa_gauge") or [], md.get("gas_node_labels"), nl)
    draw = _arr(r.get("CCHP_G_m3_per_h"))
    inflow = _arr(r.get("gas_slack_inflow_m3_per_h"))
    feas = r.get("gas_real_solution_feasible_1")
    if P is None or draw is None or inflow is None or feas is None:
        return _not_run("stability.gas_continuity_along_curve", "输出缺少逐点气压、CCHP 用气或气源流量")
    res_all, lab, infeasible = [], [], []
    tol = 0.0
    for k in range(len(lam)):
        if not feas[k]:
            infeasible.append(pts[k])
            continue
        load, sup = _gas_loads_with_cchp(case, spec, draw[k][0] if np.ndim(draw) > 1 else draw[k])
        rr, mask, _ = _gas_continuity_from_pressures(g, P[k], load, sup, inflow[k])
        res_all.append(np.where(mask, rr, np.nan)[mask]); lab += [f"{l}@{pts[k]}" for l, mk in zip(nl, mask) if mk]
        tol = max(tol, _gas_tol(load))
    note = (f"曲线上气网有实压力解的点：由报告的节点气压按稳态管道方程反推管道流量，检查全部节点（含气源，流量取报告值）的流量连续性；"
            f"负荷取基态并按报告的 CCHP 用气修正")
    if infeasible:
        note += f"；{len(infeasible)} 个点被基准包标为气网无实压力解（平方压力为负），这些点不存在可核验的气网状态，不计入"
    if not res_all:
        return _not_run("stability.gas_continuity_along_curve", "曲线上没有气网有实压力解的点")
    return V.assess("stability.gas_continuity_along_curve", np.concatenate(res_all), lab, tol, "m3/h", note)


# ------------------------------------------------------------------------------------------- transient gas
def _gas_demand(sid: str, nl: list, t) -> np.ndarray:
    """Node demand (m3/h) at times t: base components of gas_loads.csv x gas_load_factor(t) (scenario D1)."""
    rows = table(sid, "gas_loads.csv")
    base = np.zeros(len(nl)); pos = {l: i for i, l in enumerate(nl)}
    for row in rows:
        base[pos[row["node"]]] += float(row["base_m3_h"])
    fac = profile(sid, "gas_load_factor.csv", "factor", t, "linear")
    return fac[:, None] * base[None, :]


def _linepack_steady(g: dict, P_gauge, cell_m: float | None = None) -> tuple[float, float]:
    """Total line pack (kg) of a steady state and the quadrature error bound of a grid with cells <= cell_m.

    Per pipe A L rho_mean, rho = p_abs / c^2 with c^2 = p_std / rho_std x T/T0 x Z from the case data; the steady
    profile has p^2 linear along the pipe, so rho_mean = 2/3 (p1^3 - p2^3)/(p1^2 - p2^2) / c^2.  A discretised method
    integrates p over its cells; the composite trapezoid error is at most L dx^2/12 max|p''| per pipe, with
    p'' = -a^2 / (4 p^3), a = (p1^2 - p2^2)/L (largest where p is smallest)."""
    c2 = P_ATM_KPA * 1e3 / float(g["rho"]) * float(g["T"]) / float(g["T0"]) * float(g.get("Z", 1.0))
    Pa = (np.asarray(P_gauge, float) + P_ATM_KPA) * 1e3
    tot, bound = 0.0, 0.0
    for p in g["pipes"]:
        p1, p2 = Pa[p["from"]], Pa[p["to"]]
        A, L = math.pi * (p["D_mm"] / 1000.0) ** 2 / 4.0, float(p["L_m"])
        pm = p1 if abs(p1 - p2) < 1e-9 * p1 else 2.0 / 3.0 * (p1 ** 3 - p2 ** 3) / (p1 ** 2 - p2 ** 2)
        tot += A * L * pm / c2
        if cell_m:
            a = (p1 ** 2 - p2 ** 2) / L
            bound += A / c2 * L * min(float(cell_m), L) ** 2 / 12.0 * a * a / (4.0 * min(p1, p2) ** 3)
    return tot, bound


def _cell_length(res: dict, sid: str):
    """The method's largest pipe cell (m) as reported, else the scenario reference grid rule."""
    for path in (("settings", "max_dx_m"), ("diagnostics", "gas", "max_cell_m"), ("settings", "gas_dx_m")):
        o = res
        for k in path:
            o = o.get(k) if isinstance(o, dict) else None
        if isinstance(o, (int, float)) and o > 0:
            return float(o), "基准包报告的最大管段长度"
    ref = (scenario(sid).get("reference") or {}).get("max_pipe_cell_length_m")
    return (float(ref), "场景参照网格规则的最大管段长度") if ref else (None, "")


def gas_dynamic(scen: str, res: dict) -> list:
    case, spec = _base()
    g = case["gas"]
    nl = [str(n["label"]) for n in g["nodes"]]
    r = res.get("results") or {}
    out = []
    t = _arr(r.get("time_s"))
    P = _reorder(r.get("node_pressure_kPa_gauge") or [], r.get("node_ids"), nl)
    inflow = _arr(r.get("slack_mass_inflow_kg_s"))
    if t is None or P is None or inflow is None or len(t) < 2:
        return [_not_run("gas_dynamic.network", "输出缺少时间、节点气压或气源质量流量序列")]
    rho = float(g["rho"])
    dem = _gas_demand(scen, nl, t)
    sup = np.array([spec.get(("gas", "supply"), {}).get(l, 0.0) for l in nl])
    slack = int(g["slack"])
    sup[slack] = 0.0
    # initial steady state
    rr, mask, _ = _gas_continuity_from_pressures(g, P[0], dem[0], sup, inflow[0] * 3600.0 / rho)
    out.append(V.assess("gas_dynamic.initial_steady_continuity", rr, nl, _gas_tol(dem[0]), "m3/h",
                        "t=0 状态满足稳态气网方程：由节点气压按稳态管道方程（绝对压力、Altshul 摩阻）反推管道流量，检查全部节点（含气源，"
                        "流量取报告的质量流量换算）的流量连续性；负荷取场景 gas_loads.csv × 负荷系数", mask))
    out.append(V.assess("gas_dynamic.initial_slack_pressure", [P[0][slack] - float(g["P_slack_kPa"])], [nl[slack]],
                        V.TOL["gas_slack_kPa"], "kPa", f"气源节点表压应为 {g['P_slack_kPa']} kPa"))
    # line pack and mass conservation
    lp_ids = r.get("line_pack_ids") or []
    lp = _arr(r.get("line_pack_kg"))
    tot = None
    if lp is not None and lp.ndim == 2 and "total" in [str(x) for x in lp_ids]:
        tot = lp[:, [str(x) for x in lp_ids].index("total")]
    elif lp is not None and lp.ndim == 2 and len(lp_ids) == len(g["pipes"]):
        tot = lp.sum(axis=1)
    if tot is None:
        out.append(_not_run("gas_dynamic.mass_conservation", "输出没有总管存序列，无法检查质量守恒"))
    else:
        cell, cell_how = _cell_length(res, scen)
        lp0, qb = _linepack_steady(g, P[0], cell)
        tol_lp = _rel_tol(scen) * lp0 + qb
        out.append(check("gas_dynamic.initial_line_pack", abs(tot[0] - lp0) <= tol_lp, abs(tot[0] - lp0), tol_lp, "kg", "total",
                         f"t=0 总管存：本服务按稳态压力剖面（p² 沿管线性）与理想气体 ρ = p/c²（c² 由算例标准密度、温度、Z 算出）独立计算 "
                         f"{lp0:.6g} kg，与报告值之差；容差 = 场景相对容差 × 管存 + 管段长度 {cell or 0:g} m（{cell_how}）"
                         f"下梯形求积的误差上界 {qb:.3g} kg"))
        # demand: piecewise linear with knots on the output grid -> the trapezoid rule is exact.  The slack inflow is
        # only sampled at the outputs; how it varies inside a step depends on the time scheme (an implicit step
        # carries the new-level flux), so its integral is bounded per step by min/max of the two end samples.
        dt = np.diff(t)
        dmass = (dem.sum(axis=1) - sup.sum()) * rho / 3600.0                      # kg/s out (net demand)
        d_int = np.concatenate([[0.0], np.cumsum(0.5 * (dmass[1:] + dmass[:-1]) * dt)])
        lo = np.concatenate([[0.0], np.cumsum(np.minimum(inflow[1:], inflow[:-1]) * dt)]) - d_int
        hi = np.concatenate([[0.0], np.cumsum(np.maximum(inflow[1:], inflow[:-1]) * dt)]) - d_int
        dlp = tot - tot[0]
        resid = np.where(dlp < lo, dlp - lo, np.where(dlp > hi, dlp - hi, 0.0))
        thru = float(np.sum(0.5 * (np.abs(dmass[1:]) + np.abs(dmass[:-1])) * dt))
        out.append(V.assess("gas_dynamic.mass_conservation", resid, [f"t={x:g}s" for x in t], _rel_tol(scen) * thru, "kg",
                            "逐个输出时刻：总管存变化应等于 ∫(气源流入 − 负荷 + 其他气源) dt。负荷由场景负荷曲线独立给出（分段线性，梯形积分精确）；"
                            "气源流入只在输出时刻采样，步内变化取决于时间格式（隐式步取新时刻通量），故每步积分取两端采样的最小、最大值为界，"
                            "残差为管存变化超出该区间的量（管存取基准包报告值，t=0 管存另行独立核对）；容差 = 场景相对容差 × 全时段输送质量"))
    # final stationary state
    out.append(_gas_final(g, P, t, dem[-1], sup, inflow[-1] * 3600.0 / rho, "gas_dynamic"))
    out.append(_not_run("gas_dynamic.transient_trajectory",
                        "两个稳态端点之间的瞬态压力轨迹（偏微分方程离散精度）没有独立的细网格参照（场景 reference.status 只有定义）；"
                        "本服务只核验初态、终态与全时段质量守恒"))
    return out


def _gas_final(g, P, t, load, sup, slack_inflow_m3h, prefix: str) -> dict:
    nl = [str(n["label"]) for n in g["nodes"]]
    step = float(np.nanmax(np.abs(P[-1] - P[-2])))
    if not math.isfinite(step) or step > STATIONARY_TOL["gas_kPa"]:
        return _not_run(f"{prefix}.final_steady_continuity",
                        f"终态未达稳态（最后一个输出步气压最大变化 {step:.3g} kPa > {STATIONARY_TOL['gas_kPa']} kPa），稳态方程不适用")
    rr, mask, _ = _gas_continuity_from_pressures(g, P[-1], load, sup, slack_inflow_m3h)
    return V.assess(f"{prefix}.final_steady_continuity", rr, nl, _gas_tol(load), "m3/h",
                    f"t={t[-1]:g} s 终态已稳定（最后一步气压最大变化 {step:.2g} kPa），应满足终态负荷下的稳态气网方程（反推流量、全部节点连续性）",
                    mask)


# ------------------------------------------------------------------------------------------- dynamic heat
def _heat_withdrawals(sid: str, nl: list, t) -> tuple[np.ndarray, list]:
    rows = table(sid, "heat_loads.csv")
    pos = {l: i for i, l in enumerate(nl)}
    w = np.zeros(len(nl)); nodes = []
    for row in rows:
        w[pos[row["node"]]] += float(row["base_mass_withdrawal_kg_s"]); nodes.append(pos[row["node"]])
    fac = profile(sid, "heat_load_factor.csv", "factor", t, "hold")
    return fac[:, None] * w[None, :], sorted(set(nodes))


def heat_dynamic(scen: str, res: dict, bid: str) -> list:
    case, spec = _base()
    h = case["heat"]
    nl = [str(n["label"]) for n in h["nodes"]]
    pl = [str(p["label"]) for p in h["pipes"]]
    r, loc = res.get("results") or {}, res.get("locations") or {}
    t = _arr(r.get("time_s"))
    m = _reorder(r.get("pipe_mass_flow_kg_s") or [], loc.get("pipe_mass_flow_kg_s"), pl)
    Ts = _reorder(r.get("node_supply_temperature_degC") or [], loc.get("node_supply_temperature_degC"), nl)
    Tr = _reorder(r.get("node_return_temperature_degC") or [], loc.get("node_return_temperature_degC"), nl)
    src_ids = [str(x) for x in (loc.get("source_heat_MW") or [])]
    Q = _arr(r.get("source_heat_MW"))
    p = bid
    if t is None or m is None or Ts is None or Tr is None or len(t) < 2:
        return [_not_run(f"{p}.network", "输出缺少时间、管道流量或节点供/回水温度序列（或编号与算例不一致）")]
    out = []
    # initial steady state (verify.check_thermal at the base specification)
    sol0 = {"m_kgs": dict(zip(pl, m[0])), "Ts_degC": dict(zip(nl, Ts[0])), "Tr_degC": dict(zip(nl, Tr[0]))}
    out += _rename(V.check_thermal(case, "heat", spec, sol0), f"{p}.initial_state", "（t=0 状态，基态稳态方程）")
    # quasi-steady hydraulics at every output time
    W, load_nodes = _heat_withdrawals(scen, nl, t)
    fr = np.array([q["from"] for q in h["pipes"]], int)
    to = np.array([q["to"] for q in h["pipes"]], int)
    slack = int(h["slack"])
    phi = np.array([(spec.get(("heat", "phi")) or {}).get(l, 0.0) for l in nl])
    srcs = [i for i in range(len(nl)) if phi[i] < 0 and i != slack]
    cover = np.ones(len(nl), bool); cover[slack] = False; cover[srcs] = False
    bal = np.array([V.node_balance(len(nl), fr, to, m[k]) - W[k] for k in range(len(t))])
    lab = [f"{l}@t={x:g}s" for x in t for l in nl]
    out.append(V.assess(f"{p}.hydraulic_continuity", bal.reshape(-1), lab, V.TOL["heat_cont_kgs"], "kg/s",
                        f"全部 {len(t)} 个输出时刻：{int(cover.sum())} 个负荷与连接节点的质量流量连续性（负荷取水 = 场景 heat_loads.csv "
                        "固定温差取水 × 负荷系数；热源节点注入流量随回水温度变化，不在此项内）", np.tile(cover, len(t))))
    loops = [V.loop_law(h, m[k], "loop") for k in range(len(t))]
    worst = max(loops, key=lambda c: -1 if c["value"] is None else c["value"])
    nv = sum(c.get("n_not_verified", 0) for c in loops)
    passed = None if any(c["passed"] is None for c in loops) else all(c["passed"] for c in loops)
    if any(c["passed"] is False for c in loops):
        passed = False
    out.append(check(f"{p}.loop_pressure_balance", passed, worst["value"], V.TOL["heat_law_Pa"], "Pa", worst["worst"],
                     f"全部 {len(t)} 个输出时刻的回路压降平衡（水力准稳态；最小二乘拟合节点压力后的残差）"
                     + (f"；{nv} 个管道-时刻流量非有限数，未核验" if nv else ""), n_elements=len(t) * len(pl), n_not_verified=nv))
    # stationary end states: energy balance and steady temperature equations
    if Q is None or Q.ndim != 2:
        out.append(_not_run(f"{p}.energy_balance", "输出缺少热源出力序列"))
    else:
        for k, tag in ((0, "initial"), (len(t) - 1, "final")):
            out.append(_heat_energy_balance(case, spec, scen, p, tag, k, t, m, Ts, Tr, W, Q, src_ids, nl))
    out.append(_heat_final_temperatures(case, spec, scen, p, t, m, Ts, Tr, W, nl))
    out.append(_not_run(f"{p}.transient_trajectory",
                        "两个稳态端点之间的温度输运轨迹（时延、管壁热容的离散精度）没有独立的细网格参照（场景 reference.status 只有定义）；"
                        "本服务核验初态、各时刻水力准稳态与稳定终态"))
    return out


def _stationary_heat(m, Ts, Tr) -> float:
    return float(max(np.nanmax(np.abs(Ts[-1] - Ts[-2])), np.nanmax(np.abs(Tr[-1] - Tr[-2])),
                     np.nanmax(np.abs(m[-1] - m[-2]))))


def _source_temperature(scen: str, h: dict, t: float) -> float:
    try:
        return float(profile(scen, "source_supply_temperature.csv", "temperature_degC", [t], "hold")[0])
    except (OSError, KeyError):
        return float(h["Ts_set"])


def _heat_energy_balance(case, spec, scen, p, tag, k, t, m, Ts, Tr, W, Q, src_ids, nl) -> dict:
    h = case["heat"]
    name = f"{p}.{tag}_energy_balance"
    if tag == "final":
        step = _stationary_heat(m, Ts, Tr)
        if not math.isfinite(step) or step > STATIONARY_TOL["heat_K"]:
            return _not_run(name, f"终态未达稳态（最后一个输出步最大变化 {step:.3g}），稳态能量平衡不适用")
    cp, To, Ta = float(h["cp"]), float(h["To"]), float(h["Ta"])
    fr = np.array([q["from"] for q in h["pipes"]], int)
    to = np.array([q["to"] for q in h["pipes"]], int)
    Lm = np.array([q["L_m"] for q in h["pipes"]], float)
    Dm = np.array([q["D_mm"] for q in h["pipes"]], float) / 1000.0
    U = np.array([q["U"] for q in h["pipes"]], float)
    mk = m[k]
    am = np.abs(mk)
    up = np.where(mk >= 0, fr, to); dn = np.where(mk >= 0, to, fr)
    with np.errstate(divide="ignore", invalid="ignore"):
        fai = np.where(am > 0, np.exp(-U * math.pi * Dm * Lm / (cp * 1000.0) / np.where(am > 0, am, 1.0)), 1.0)
    if tag == "initial":
        phi = np.array([(spec.get(("heat", "phi")) or {}).get(l, 0.0) for l in nl])
        delivered = float(np.sum(np.where(phi > 0, phi, 0.0)))
        how = "负荷热量取基态设定"
    else:
        delivered = float(np.sum(W[k] * cp * (Ts[k] - To)) / 1e3)
        how = "负荷热量 = 场景取水流量 × cp × (到水温度 − 出口温度 To)"
    loss_s = float(np.sum(am * cp * (Ts[k][up] - Ta) * (1.0 - fai)) / 1e3)
    loss_r = float(np.sum(am * cp * (Tr[k][dn] - Ta) * (1.0 - fai)) / 1e3)
    supplied = float(np.nansum(Q[k]))
    resid = supplied - (delivered + loss_s + loss_r)
    tol = _rel_tol(scen) * max(supplied, 1.0)
    return check(name, abs(resid) <= tol if math.isfinite(resid) else None, resid, tol, "MW", ",".join(src_ids),
                 f"t={t[k]:g} s 稳态全网能量平衡：报告的热源出力合计 {supplied:.6g} MW = 负荷热量 {delivered:.6g} MW + 供水管热损 "
                 f"{loss_s:.4g} MW + 回水管热损 {loss_r:.4g} MW（热损按指数温降由节点温度与流量独立算出；{how}）；容差 = 场景相对容差 × 出力")


def _heat_final_temperatures(case, spec, scen, p, t, m, Ts, Tr, W, nl) -> dict:
    h = case["heat"]
    name = f"{p}.final_steady_temperatures"
    step = _stationary_heat(m, Ts, Tr)
    if not math.isfinite(step) or step > STATIONARY_TOL["heat_K"]:
        return _not_run(name, f"终态未达稳态（最后一个输出步最大变化 {step:.3g}），稳态温度方程不适用")
    n = len(nl)
    fr = np.array([q["from"] for q in h["pipes"]], int)
    to = np.array([q["to"] for q in h["pipes"]], int)
    slack = int(h["slack"])
    phi = np.array([(spec.get(("heat", "phi")) or {}).get(l, 0.0) for l in nl])
    src = (phi < 0) & (np.arange(n) != slack)
    q = -V.node_balance(n, fr, to, m[-1])           # net outflow per node (withdrawal > 0, injection < 0)
    load = W[-1] > 0
    q = np.where(load, W[-1], q)
    Tsrc = _source_temperature(scen, h, t[-1])
    sup, ret, su, ru = V.thermal_temperature_residuals(h, m[-1], Ts[-1], Tr[-1], q, src, load, Tsrc=None)
    # slack (HS1) supplies at the scenario temperature at t_end; fixed-power sources keep Ts_set
    sup[slack] = Ts[-1][slack] - Tsrc
    res = np.concatenate([sup, ret])
    cov = np.concatenate([V._cover(n, su), V._cover(n, ru) & (np.arange(n) != slack)])
    return V.assess(name, res, [f"Ts:{l}" for l in nl] + [f"Tr:{l}" for l in nl], V.TOL["heat_T_K"], "K",
                    f"t={t[-1]:g} s 终态已稳定（最后一步最大变化 {step:.2g}）：供/回水温度满足稳态沿程指数温降与节点混合"
                    f"（HS1 供水温度取场景曲线终值 {Tsrc:g} °C，其他热源 {h['Ts_set']:g} °C，负荷取水取场景值）", cov)


# ------------------------------------------------------------------------------------------- coupled dynamic
def mef_dynamic(scen: str, res: dict) -> list:
    case, spec = _base()
    r, ids = res.get("results") or {}, res.get("ids") or {}
    out = []
    try:
        init = json.loads((scenario_dir(scen) / "initial_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        init = None
    e, g, h = case["electric"], case["gas"], case["heat"]
    bl = [str(x) for x in e["bus_labels"]]
    gl = [str(n["label"]) for n in g["nodes"]]
    hl = [str(n["label"]) for n in h["nodes"]]
    Vm = _reorder(r.get("bus_voltage_magnitude_pu") or [], ids.get("bus_voltage_magnitude_pu"), bl)
    P = _reorder(r.get("gas_node_pressure_kPa") or [], ids.get("gas_node_pressure_kPa"), gl)
    Ts = _reorder(r.get("heat_node_supply_temperature_degC") or [], ids.get("heat_node_supply_temperature_degC"), hl)
    draw = _arr(r.get("CCHP_gas_draw_kg_s"))
    t = _arr(r.get("time_s"))
    # initial state = scenario initial_state.json (corrected steady base, independent of the baseline)
    if init is None:
        out.append(_not_run("mef_dynamic.initial_state_matches_scenario", "场景没有 initial_state.json"))
    else:
        res0, lab0 = [], []
        def add(vals, ref: dict, labels, what):
            if vals is None or not isinstance(ref, dict):
                return
            if "ids" in ref and "values" in ref:
                ref = dict(zip([str(x) for x in ref["ids"]], ref["values"]))
            for l, v in zip(labels, vals[0]):
                if l in ref:
                    res0.append(float(v) - float(ref[l])); lab0.append(f"{what}:{l}")
        ie, ig, ih = init.get("electric") or {}, init.get("gas") or {}, init.get("heat") or {}
        add(Vm, ie.get("voltage_magnitude"), bl, "Vm")
        add(P, ig.get("pressure_gauge"), gl, "P_gauge")
        add(Ts, ih.get("supply_temperature"), hl, "Ts")
        if res0:
            out.append(V.assess("mef_dynamic.initial_state_matches_scenario", res0, lab0, _rel_tol(scen) * 300.0, "mixed",
                                "t=0 输出与场景 initial_state.json（corrected 稳态基态）逐元件之差（电压 p.u.、气压 kPa、温度 °C；"
                                "容差 = 场景相对容差 × 300，即气压 300 kPa 量级的相对 1e-6）"))
        else:
            out.append(_not_run("mef_dynamic.initial_state_matches_scenario", "initial_state.json 的字段与输出编号对不上"))
    # gas: steady continuity at t=0 and at the stationary end, with the reported CCHP draw
    if P is None or draw is None or t is None:
        out.append(_not_run("mef_dynamic.gas_network", "输出缺少气压或 CCHP 用气序列"))
    else:
        rho = float(g["rho"])
        d = draw.reshape(len(draw), -1)[:, 0] * 3600.0 / rho
        profiled = (scenario_dir(scen) / "gas_loads.csv").is_file()
        how = ("负荷取场景 gas_loads.csv × 负荷曲线（耦合用气按场景规则冻结后同比缩放）" if profiled else
               "负荷取基态、CCHP 用气取报告值")
        for k, tag in ((0, "initial"), (len(P) - 1, "final")):
            if profiled:
                load = _gas_demand(scen, gl, [t[k]])[0]
                sup = np.array([spec.get(("gas", "supply"), {}).get(l, 0.0) for l in gl])
            else:
                load, sup = _gas_loads_with_cchp(case, spec, d[k])
            if tag == "final":
                step = float(np.nanmax(np.abs(P[-1] - P[-2])))
                if not math.isfinite(step) or step > STATIONARY_TOL["gas_kPa"]:
                    out.append(_not_run("mef_dynamic.final_gas_steady_continuity", f"终态气压未稳定（最后一步变化 {step:.3g} kPa）"))
                    continue
            rr, mask, _ = _gas_continuity_from_pressures(g, P[k], load, sup)
            out.append(V.assess(f"mef_dynamic.{tag}_gas_steady_continuity", rr, gl, _gas_tol(load), "m3/h",
                                f"t={t[k]:g} s 气网稳态方程：由节点气压反推管道流量，检查非气源节点连续性（{how}；"
                                "气源流量未输出，气源节点不计入）", mask))
    out.append(_not_run("mef_dynamic.electric_network",
                        "电网只输出电压幅值（无相角、无机组出力），交流潮流方程无法列写；电压轨迹只由基准包自身报告"))
    out.append(_not_run("mef_dynamic.heat_network",
                        "热网只输出节点供水温度（无流量、回水温度），热网方程无法列写；温度轨迹只由基准包自身报告"))
    out.append(_not_run("mef_dynamic.transient_trajectory",
                        "耦合瞬态轨迹没有独立的细网格参照（场景 reference.status 只有定义）"))
    return out


def _mef_dispatch(scen: str, res: dict) -> list:
    """mef_dynamic on a single-carrier scenario (D1 gas, D2 heat) outputs the same state series as the single-carrier
    baselines under other keys: map them and apply the same checks; the coupled scenario uses mef_dynamic()."""
    r, ids = res.get("results") or {}, res.get("ids") or {}
    if "node_pressure_kPa" in r and "slack_mass_inflow_kg_s" in r:
        inflow = np.asarray(r["slack_mass_inflow_kg_s"], float).reshape(len(r["slack_mass_inflow_kg_s"]), -1)[:, 0]
        mapped = {"results": {"time_s": r.get("time_s"), "node_pressure_kPa_gauge": r["node_pressure_kPa"],
                              "node_ids": ids.get("node_pressure_kPa"), "slack_mass_inflow_kg_s": inflow.tolist(),
                              "line_pack_kg": r.get("line_pack_kg"), "line_pack_ids": ids.get("line_pack_kg")},
                  "diagnostics": res.get("diagnostics"), "settings": res.get("settings")}
        return _rename(gas_dynamic(scen, mapped), "mef_dynamic", "（mef_dynamic 输出按气网动态同一套核验）")
    if "pipe_mass_flow_kg_s" in r and "node_return_temperature_degC" in r:
        mapped = {"results": r, "locations": ids}
        return _rename(heat_dynamic(scen, mapped, "heat"), "mef_dynamic", "（mef_dynamic 输出按热网动态同一套核验）")
    return mef_dynamic(scen, res)


# ------------------------------------------------------------------------------------------- probabilistic
def probabilistic(scen: str, res: dict) -> list:
    case, spec = _base()
    r, loc = res.get("results") or {}, res.get("locations") or {}
    out = []
    order, momq, lab_o, lab_m = [], [], [], []
    for q, st in r.items():
        if not isinstance(st, dict):
            continue
        mu, sd = _arr(st.get("mean")), _arr(st.get("population_std"))
        q05, q50, q95 = _arr(st.get("q05")), _arr(st.get("q50")), _arr(st.get("q95"))
        if any(x is None for x in (mu, sd, q05, q50, q95)):
            continue
        ids = [str(x) for x in (loc.get(q) or range(len(mu)))]
        scale = np.where(sd > 0, sd, 1.0)
        order.append(np.maximum.reduce([np.maximum(q05 - q50, 0.0), np.maximum(q50 - q95, 0.0), np.maximum(-sd, 0.0)]) / scale)
        lab_o += [f"{q}:{i}" for i in ids]
        k = math.sqrt(19.0)                                  # Cantelli: P(X <= mu - k sd) <= 1/(1+k^2) = 0.05
        viol = np.maximum.reduce([np.abs(mu - q50) - sd, (mu - k * sd) - q05, q95 - (mu + k * sd)])
        momq.append(np.maximum(viol, 0.0) / scale)
        lab_m += [f"{q}:{i}" for i in ids]
    if not order:
        return [_not_run("probabilistic.distribution", "输出没有 mean/population_std/q05/q50/q95 统计量")]
    out.append(V.assess("probabilistic.quantile_order", np.concatenate(order), lab_o, 1e-9, "std",
                        "每个输出 q05 ≤ q50 ≤ q95 且标准差非负（违反量以该输出的标准差为单位）"))
    out.append(V.assess("probabilistic.moment_quantile_bounds", np.concatenate(momq), lab_m, 1e-9, "std",
                        "与分布形状无关的不等式：|均值 − 中位数| ≤ 标准差；q05 ≥ 均值 − √19·标准差、q95 ≤ 均值 + √19·标准差（Cantelli）"))
    # boundary-fixed outputs
    e, g, h = case["electric"], case["gas"], case["heat"]
    fixed = []
    types = np.asarray(e["bus"], float)[:, 1]
    vm_ref = spec.get(("electric", "Vm"), {})
    for i, l in enumerate(e["bus_labels"]):
        if types[i] == 3:
            fixed.append(("bus_voltage_magnitude_pu", str(l), float(vm_ref.get(str(l), 1.0))))
    fixed.append(("gas_node_pressure_kPa_gauge", str(g["nodes"][int(g["slack"])]["label"]), float(g["P_slack_kPa"])))
    fixed.append(("heat_node_supply_temperature_degC", str(h["nodes"][int(h["slack"])]["label"]), float(h["Ts_set"])))
    fres, flab = [], []
    for q, l, val in fixed:
        st = r.get(q) if isinstance(r.get(q), dict) else None
        ids = [str(x) for x in (loc.get(q) or [])]
        if st is None or l not in ids:
            continue
        j = ids.index(l)
        fres += [float(st["population_std"][j]), float(st["mean"][j]) - val]
        flab += [f"std:{q}:{l}", f"mean-{val:g}:{q}:{l}"]
    if fres:
        out.append(V.assess("probabilistic.boundary_fixed_outputs", fres, flab, 1e-9, "native",
                            "边界条件固定的输出（电网平衡节点电压、气源节点气压、平衡热源供水温度）方差为零、均值等于设定值"))
    else:
        out.append(_not_run("probabilistic.boundary_fixed_outputs", "输出中没有边界固定元件"))
    # slack gas inflow variance lower bound from the independent native gas loads
    rv = table(scen, "random_variables.csv")
    gas_sd = [float(x["std"]) for x in rv if x["carrier"] == "gas" and x["distribution"] == "normal"]
    gas_unit = {x["unit"] for x in rv if x["carrier"] == "gas"}
    st = r.get("slack_gas_inflow_kg_s") if isinstance(r.get("slack_gas_inflow_kg_s"), dict) else None
    if st and gas_sd and gas_unit <= {"m3/h"}:
        lb = math.sqrt(sum(s * s for s in gas_sd)) * float(g["rho"]) / 3600.0
        sd = float(st["population_std"][0])
        out.append(check("probabilistic.slack_gas_inflow_variance_bound", sd >= lb * (1 - 1e-9), lb - sd, 0.0, "kg/s", "GS1",
                         f"稳态质量守恒下气源流入 = 全部气负荷 + 耦合用气 − 其他气源；原生气负荷与其他输入独立，故标准差至少为原生气负荷合成标准差 "
                         f"{lb:.6g} kg/s（场景 random_variables.csv）；报告值 {sd:.6g} kg/s（value = 下界 − 报告值，应 ≤ 0）"))
    else:
        out.append(_not_run("probabilistic.slack_gas_inflow_variance_bound", "输出或场景缺少气源流量统计量或气负荷随机变量"))
    # sample count (Monte Carlo methods only)
    n_rep = res.get("n_samples") or (res.get("settings") or {}).get("n_samples")
    if n_rep is not None:
        want = int((scenario(scen).get("sampling") or {}).get("n_samples") or 0)
        out.append(check("probabilistic.sample_count", int(n_rep) == want, int(n_rep), want, "-", None,
                         "蒙特卡洛样本数与场景规定一致"))
    else:
        out.append(check("probabilistic.sample_count", None, note_zh=f"不适用：该基准包方法为 {res.get('method')}（解析半不变量法），"
                         "不是蒙特卡洛抽样，没有样本数", required=False))
    out.append(_not_run("probabilistic.distribution_vs_monte_carlo",
                        "各输出分位数与标准差的数值没有独立的蒙特卡洛参照（场景规定的 50000 样本参照未实现）；本服务只核验统计量的自洽性与物理下界"))
    return out


# ------------------------------------------------------------------------------------------- state estimation
def _branch_flows_from(e: dict, Vc) -> np.ndarray:
    """Complex from-end branch power (MVA) per branch row; nan for out-of-service rows."""
    br = np.asarray(e["branch"], float)
    _l, _n, idx = _bus_maps(e)
    S = np.full(len(br), np.nan, complex)
    for k, b in enumerate(br):
        if b[10] <= 0:
            continue
        f, t = idx[int(b[0])], idx[int(b[1])]
        ys = 1.0 / complex(b[2], b[3])
        tap = b[8] if b[8] != 0 else 1.0
        T = tap * np.exp(1j * math.radians(b[9]))
        If = (ys + 1j * b[4] / 2) / (T * np.conj(T)) * Vc[f] - ys / np.conj(T) * Vc[t]
        S[k] = Vc[f] * np.conj(If) * float(e["baseMVA"])
    return S


def state_estimation(scen: str, res: dict) -> list:
    case, spec = _base()
    e, h = case["electric"], case["heat"]
    sc = scenario(scen)
    r, ids = res.get("results") or {}, res.get("ids") or {}
    bl = [str(x) for x in e["bus_labels"]]
    hl = [str(n["label"]) for n in h["nodes"]]
    pl = [str(p["label"]) for p in h["pipes"]]
    brl = [str(x) for x in e["branch_labels"]]
    Vm = _reorder(r.get("voltage_magnitude_pu") or [], ids.get("electric_bus"), bl)
    Va = _reorder(r.get("voltage_angle_rad") or [], ids.get("electric_bus"), bl)
    Ts = _reorder(r.get("supply_temperature_degC") or [], ids.get("heat_node"), hl)
    m = _reorder(r.get("pipe_mass_flow_kg_s") or [], ids.get("heat_pipe"), pl)
    Je_rep, Jh_rep = _arr(r.get("objective_electric_J_1")), _arr(r.get("objective_heat_J_1"))
    draws = res.get("draw_ids") or []
    if any(x is None for x in (Vm, Va, Ts, m, Je_rep, Jh_rep)) or not draws:
        return [_not_run("state_estimation.network", "输出缺少估计状态、目标函数或样本编号")]
    meas = table(scen, "measurements.csv")
    truth = np.array([float(x["true_value"]) for x in meas])
    sigma = np.array([float(x["sigma"]) for x in meas])
    seed0 = int((sc.get("sampling") or {}).get("seed_start"))
    bpos = {l: i for i, l in enumerate(bl)}
    brpos = {l: i for i, l in enumerate(brl)}
    npos = {l: i for i, l in enumerate(hl)}
    ppos = {l: i for i, l in enumerate(pl)}
    Y = V.ybus(e)
    out = []
    Je, Jh = np.full(len(draws), np.nan), np.full(len(draws), np.nan)
    unknown = sorted({x["quantity"] for x in meas} - {"Vm", "P_inj", "Q_inj", "P_from", "Q_from", "Ts", "m"})
    if unknown:
        return [_not_run("state_estimation.objective_recomputed", f"量测类型 {unknown} 没有对应的量测函数")]
    for k, d in enumerate(draws):
        z = truth + sigma * np.random.Generator(np.random.PCG64(seed0 + int(d))).standard_normal(len(truth))
        Vc = Vm[k] * np.exp(1j * Va[k])
        Sb = Vc * np.conj(Y @ Vc) * float(e["baseMVA"])
        Sf = _branch_flows_from(e, Vc)
        hx = np.empty(len(meas))
        for j, x in enumerate(meas):
            qn, l = x["quantity"], x["location"]
            hx[j] = {"Vm": lambda: Vm[k][bpos[l]], "P_inj": lambda: Sb[bpos[l]].real, "Q_inj": lambda: Sb[bpos[l]].imag,
                     "P_from": lambda: Sf[brpos[l]].real, "Q_from": lambda: Sf[brpos[l]].imag,
                     "Ts": lambda: Ts[k][npos[l]], "m": lambda: m[k][ppos[l]]}[qn]()
        w = ((z - hx) / sigma) ** 2
        ele = np.array([x["carrier"] == "electric" for x in meas])
        Je[k], Jh[k] = w[ele].sum(), w[~ele].sum()
    rel = np.concatenate([(Je - Je_rep) / np.abs(Je_rep), (Jh - Jh_rep) / np.abs(Jh_rep)])
    out.append(V.assess("state_estimation.objective_recomputed", rel,
                        [f"electric@draw{d}" for d in draws] + [f"heat@draw{d}" for d in draws], 1e-6, "-",
                        f"逐样本加权最小二乘目标 J = Σ((z − h(x̂))/σ)²：量测 z 按场景种子规则（PCG64(seed_start+i)、量测表顺序的独立标准正态）重新生成，"
                        "h(x̂) 由本服务的导纳矩阵、支路首端功率与热网状态独立计算；与报告的分网 J 的相对偏差"))
    # chi-square consistency of the mean objective
    obs = {}
    try:
        obs = json.loads((scenario_dir(scen) / "observability.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    ne = sum(1 for x in meas if x["carrier"] == "electric")
    nh = len(meas) - ne
    dims = _se_dims(obs)
    if dims is None:
        out.append(_not_run("state_estimation.chi_square_consistency", "observability.json 中没有状态维数"))
    else:
        de, dh = ne - dims[0], nh - dims[1]
        res_c, lab_c, tol_c = [], [], 4.0
        for J, dof, tag in ((Je, de, "electric"), (Jh, dh, "heat")):
            z = (float(np.mean(J)) - dof) / math.sqrt(2.0 * dof / len(J))
            res_c.append(z); lab_c.append(f"{tag}(dof={dof})")
        out.append(V.assess("state_estimation.chi_square_consistency", res_c, lab_c, tol_c, "σ",
                            f"高斯量测下 WLS 目标近似服从 χ²(m − n)：{len(draws)} 个样本的平均 J 与自由度之差（以样本均值的标准差 √(2·dof/N) 为单位），"
                            f"超过 4 个标准差判为不一致（电网 m={ne}、n={dims[0]}；热网 m={nh}、独立维数 n={dims[1]}）"))
    # heat estimate satisfies the exact constraints
    fr = np.array([p["from"] for p in h["pipes"]], int)
    to = np.array([p["to"] for p in h["pipes"]], int)
    phi = np.array([(spec.get(("heat", "phi")) or {}).get(l, 0.0) for l in hl])
    slack = int(h["slack"])
    junction = (phi == 0) & (np.arange(len(hl)) != slack)
    jres = np.array([V.node_balance(len(hl), fr, to, m[k]) for k in range(len(draws))])
    out.append(V.assess("state_estimation.heat_junction_continuity", jres.reshape(-1),
                        [f"{l}@draw{d}" for d in draws for l in hl], V.TOL["heat_cont_kgs"], "kg/s",
                        f"{int(junction.sum())} 个零注入连接节点的质量流量连续性（场景规定的精确约束），全部样本",
                        np.tile(junction, len(draws))))
    loops = [V.loop_law(h, m[k], "loop") for k in range(len(draws))]
    vals = [c["value"] for c in loops if c["value"] is not None]
    w = max(vals) if vals else None
    passed = None if w is None or any(c["passed"] is None for c in loops) else all(c["passed"] for c in loops)
    if any(c["passed"] is False for c in loops):
        passed = False
    out.append(check("state_estimation.heat_loop_balance", passed, w, V.TOL["heat_law_Pa"], "Pa", None,
                     f"估计的管道流量满足回路压降平衡（场景规定的精确约束），全部 {len(draws)} 个样本"))
    sres = []
    src = (phi < 0) & (np.arange(len(hl)) != slack)
    for k in range(len(draws)):
        q = -V.node_balance(len(hl), fr, to, m[k])
        s_, _r, su, _ru = V.thermal_temperature_residuals(h, m[k], Ts[k], Ts[k], q, src, np.zeros(len(hl), bool))
        s_[su] = 0.0
        sres.append(s_)
    out.append(V.assess("state_estimation.heat_supply_transport", np.concatenate(sres),
                        [f"{l}@draw{d}" for d in draws for l in hl], V.TOL["heat_T_K"], "K",
                        "估计的供水温度满足沿程指数温降与节点混合（场景规定的精确约束；热源注入流量由连续性推出），全部样本"))
    return out


def _se_dims(obs: dict):
    """(electric state size, heat admissible dimension) from observability.json."""
    def find(o, keys):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in keys and isinstance(v, (int, float)):
                    return int(v)
                x = find(v, keys)
                if x is not None:
                    return x
        return None
    el = obs.get("electric") if isinstance(obs.get("electric"), dict) else None
    ht = obs.get("heat") if isinstance(obs.get("heat"), dict) else None
    if not el or not ht:
        return None
    # electric: no exact constraints, n = state dimension; heat: n = dimension of the admissible tangent
    ne = find(el, ("tangent_dimension", "state_dimension"))
    nh = find(ht, ("tangent_dimension",))
    return (ne, nh) if ne and nh else None


# ------------------------------------------------------------------------------------------- dispatch
def baseline_checks(bid: str, scen: str, res: dict) -> list:
    """Independent checks for one class-baseline result (the package's raw result dict)."""
    try:
        if bid == "power_flow.distribution":
            return distribution(scen, res)
        if bid == "power_flow.islanded":
            return islanded(scen, res)
        if bid == "other.stability":
            return stability(scen, res)
        if bid == "gas_net.dynamic":
            return gas_dynamic(scen, res)
        if bid in ("heat_net.dynamic", "heat_net.quasi_dynamic"):
            return heat_dynamic(scen, res, bid)
        if bid == "mef_dynamic":
            return _mef_dispatch(scen, res)
        if bid == "probabilistic":
            return probabilistic(scen, res)
        if bid == "other.state_estimation":
            return state_estimation(scen, res)
    except (KeyError, IndexError, ValueError, TypeError, OSError) as exc:
        return [_not_run(f"{bid}.independent_checks", f"核验程序无法读取该输出或场景数据（{type(exc).__name__}: {str(exc)[:160]}）")]
    return [_not_run(f"{bid}.independent_checks", "该类别没有登记的独立核验")]

