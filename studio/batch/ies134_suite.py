"""IES134 standard condition suite (robustness test set, meeting 2026-11-17 items 9/13).

Spec: docs/design/IES134_condition_suite.md.  Ten conditions in four groups:

  良态     base                         Demo operating point abc=1, standard (flat) initial values
  轻载     load_0.5, load_0.8           all loads x0.5 / x0.8
  重载     load_1.2, load_1.5, load_2.0 all loads x1.2 / x1.5 / x2.0 (never more than x2)
  初值     init_far                     base operating point, poor but non-singular initial values
  病态     ill_init                     base operating point, initial values with a singular Newton Jacobian
           ill_topo                     near-zero-impedance electric branch + near-zero-flow heat tie pipe
           ill_weak                     all loads x2 and every electric branch impedance x4 (near the
                                        voltage-stability limit, Jacobian close to singular)

"All loads" = electric P and Q demand of every bus (PD, QD), gas node demand (m3/h), and every positive heat
and cooling demand (phi_MW > 0).  NOT scaled: wind/PV generation, the fixed Demo device dispatch (CCHP heat
10 MW, P2G 3 MW, gas boilers, electric boilers, storage, chillers), gas supplies.  The slack sources (substation
DS, gas source GS1, heat source HS1, CCHP cooling) take up the change.

This module runs both in the repository (build_kit.py calls :func:`write_suite`) and inside the agents' kit
(copied as ``kit/ies134suite.py``): it only needs numpy/scipy and the ``iescore`` package next to it.

    python -m studio.batch.ies134_suite --case KIT/case_ies134_abc1.json --out KIT/conditions   (repo)
    from ies134suite import conditions, load_condition, solve_condition                       (kit)
"""
from __future__ import annotations

import copy
import json
import math
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp

SUITE_VERSION = "ies134-suite-v1 (2026-11-17)"

# group key -> Chinese group name (the website shows these)
GROUPS = {"good": "良态", "light": "轻载", "heavy": "重载", "init": "初值扰动", "ill": "病态"}

# electric branch made near-zero-impedance in ill_topo, heat tie pipe of ill_topo (labels of the IES134 case)
ZMIX_BRANCH = ("N6", "N7")       # trunk branch of feeder 1, R = 0.016, X = 0.02542 p.u.
ZMIX_FACTOR = 1e-3               # R, X x 1e-3: a bus-tie / very short cable next to ordinary lines
HEAT_TIE = ("N106", "N117")      # heat node indices 79 / 90 of the base case: |dp| 37.5 Pa at base load
HEAT_TIE_PIPE = {"L_m": 300.0, "D_mm": 150.0, "U": 0.1}
FAR_FLOW_SHARE = 0.01            # init_far: uniform pipe flow = 1 % of the flow of the total demand
WEAK_Z = 4.0                     # ill_weak: every electric branch R, X x4 (feeders 4 times longer / weaker)

CONDITIONS = [
    {"key": "base", "group": "good", "name_zh": "良态 · 基态",
     "desc_zh": "IES134 原始运行点（Demo 冬季 abc=1），负荷不缩放；电网平启动（电压 1.0 p.u.、相角 0），气网、热网用各方法的常规初值。"},
    {"key": "load_0.5", "group": "light", "load": 0.5, "name_zh": "轻载 · 负荷 ×0.5",
     "desc_zh": "全部负荷 ×0.5：电负荷 P、Q，气负荷，热、冷负荷同比缩放；风光出力、设备固定调度（CCHP 热 10 MW、P2G 3 MW 等）和气源注入不变，由平衡节点承担差额。相当于夜间低谷；电网向上级倒送约 12.5 MW，平衡热源出力降到约 0.2 MW。"},
    {"key": "load_0.8", "group": "light", "load": 0.8, "name_zh": "轻载 · 负荷 ×0.8",
     "desc_zh": "全部负荷 ×0.8：电负荷 P、Q，气负荷，热、冷负荷同比缩放；风光出力、设备固定调度和气源注入不变，由平衡节点承担差额。"},
    {"key": "load_1.2", "group": "heavy", "load": 1.2, "name_zh": "重载 · 负荷 ×1.2",
     "desc_zh": "全部负荷 ×1.2：电负荷 P、Q，气负荷，热、冷负荷同比缩放；风光出力、设备固定调度和气源注入不变，由平衡节点承担差额。相当于常规备用裕度（约 15–20%）用尽时的高峰。"},
    {"key": "load_1.5", "group": "heavy", "load": 1.5, "name_zh": "重载 · 负荷 ×1.5",
     "desc_zh": "全部负荷 ×1.5：电负荷 P、Q，气负荷，热、冷负荷同比缩放；风光出力、设备固定调度和气源注入不变，由平衡节点承担差额。相当于检修或 N-1 转供后的重载。"},
    {"key": "load_2.0", "group": "heavy", "load": 2.0, "name_zh": "重载 · 负荷 ×2.0",
     "desc_zh": "全部负荷 ×2.0（本测试集的上限，不再更高）：电负荷 P、Q，气负荷，热、冷负荷同比缩放；风光出力、设备固定调度和气源注入不变。最低电压约 0.945 p.u.，最低气压约 218 kPa，仍在运行范围内。"},
    {"key": "init_far", "group": "init", "init": "far", "name_zh": "初值扰动 · 较差初值",
     "desc_zh": "运行点同基态，只换迭代初值：电网 PQ 节点电压 0.8 p.u.、非平衡节点相角 −10°；气网、热网、冷网各管道流量统一取“总负荷所需流量”的 1%（气约 39 m³/h，热约 1.4 kg/s，冷约 3.8 kg/s，方向按数据中的管道方向），节点气压取气源压力，供水温度取设定值、回水温度取负荷出口温度。初值较差但雅可比矩阵非奇异，牛顿法迭代次数约翻倍。"},
    {"key": "ill_init", "group": "ill", "init": "singular", "name_zh": "病态 · 初值使雅可比奇异",
     "desc_zh": "运行点同基态，初值取在雅可比矩阵奇异处：电网 PQ 节点电压 0.5 p.u.、相角 0（约为平衡节点电压的一半，即电压稳定极限点附近，雅可比奇异）；气网、热网、冷网全部管道流量取 0（压降对流量的导数为 0，雅可比奇异），气压取气源压力，水温取设定值。不加保护的牛顿法在电网、热网上无法从该初值收敛。"},
    {"key": "ill_topo", "group": "ill", "name_zh": "病态 · 拓扑参数导致雅可比病态",
     "desc_zh": "负荷同基态，改两处参数：① 电网支路 N6–N7 阻抗乘 0.001（相当于母联或极短电缆，与普通线路阻抗相差三个数量级），电网雅可比条件数增大约两个数量级；② 热网在 N106 与 N117 之间加一条联络管（300 m、DN150），两端压差很小、联络管流量接近 0，热网雅可比条件数增大约 6 倍；气网、冷网不变。"},
    {"key": "ill_weak", "group": "ill", "load": 2.0, "name_zh": "病态 · 弱电网重载",
     "desc_zh": "全部负荷 ×2.0（同“重载 ×2.0”），同时电网所有支路电阻、电抗乘 4（相当于馈线长 4 倍）；最低电压约 0.65 p.u.，接近电压稳定极限，电网雅可比最小奇异值降为基态的约 1/45。这是数值压力测试，不是正常运行点；气网、热网、冷网同“重载 ×2.0”。"},
]
KEYS = [c["key"] for c in CONDITIONS]
BY_KEY = {c["key"]: c for c in CONDITIONS}


# --------------------------------------------------------------------------------------------- case edits
def scale_loads(d: dict, f: float) -> dict:
    """All loads x f (electric PD/QD, gas node load, positive heat/cold phi).  Returns a copy."""
    d = copy.deepcopy(d)
    for b in d["electric"]["bus"]:
        b[2] *= f
        b[3] *= f
    for n in d["gas"]["nodes"]:
        n["load"] *= f
    for c in ("heat", "cold"):
        for n in d[c]["nodes"]:
            if n["phi_MW"] > 0:
                n["phi_MW"] *= f
    return d


def _bus_row(d, a, b):
    labs = d["electric"]["bus_labels"]
    na, nb = labs.index(a) + 1, labs.index(b) + 1      # bus numbers are 1..111 in label order
    for i, br in enumerate(d["electric"]["branch"]):
        if {int(br[0]), int(br[1])} == {na, nb}:
            return i
    raise KeyError(f"no branch {a}-{b}")


def _heat_index(d, label):
    return [n["label"] for n in d["heat"]["nodes"]].index(label)


def build_case(base: dict, key: str) -> dict:
    """The case dict (iescore JSON v1) of condition ``key``."""
    c = BY_KEY[key]
    d = copy.deepcopy(base)
    if "load" in c:
        d = scale_loads(d, c["load"])
    if key == "ill_topo":
        i = _bus_row(d, *ZMIX_BRANCH)
        d["electric"]["branch"][i][2] *= ZMIX_FACTOR
        d["electric"]["branch"][i][3] *= ZMIX_FACTOR
        d["heat"]["pipes"].append({"label": "Htie", "from": _heat_index(d, HEAT_TIE[0]),
                                   "to": _heat_index(d, HEAT_TIE[1]), **HEAT_TIE_PIPE})
    if key == "ill_weak":
        for br in d["electric"]["branch"]:
            br[2] *= WEAK_Z
            br[3] *= WEAK_Z
    d["name"] = f"IES134 [{key}]"
    d.setdefault("meta", {})["suite_condition"] = {"suite": SUITE_VERSION, "key": key, "desc_zh": c["desc_zh"]}
    return d


def build_init(d: dict, key: str):
    """Initial values of condition ``key`` (None = each method's usual initial values).

    Arrays follow the case JSON order: electric per bus (``Vm0`` p.u., ``Va0_deg``; the slack bus keeps its set
    point and PV buses their Vg magnitude, as in MATPOWER), gas per pipe ``f0_m3h`` (data orientation) and per node
    ``P0_kPa`` (gauge), heat/cold per pipe ``m0_kgs`` and per node ``p0_Pa``, ``Ts0_C``, ``Tr0_C``."""
    kind = BY_KEY[key].get("init")
    if kind is None:
        return None
    vm, va, share = {"far": (0.8, -10.0, FAR_FLOW_SHARE), "singular": (0.5, 0.0, 0.0)}[kind]
    e = d["electric"]
    # far: every pipe carries FAR_FLOW_SHARE of the flow that the total demand needs (input data, not the solution)
    f0 = share * sum(max(n["load"], 0.0) for n in d["gas"]["nodes"])
    m0 = {c: share * 1000.0 * sum(max(n["phi_MW"], 0.0) for n in d[c]["nodes"])
          / (d[c]["cp"] * abs(d[c]["Ts_set"] - d[c]["To"])) for c in ("heat", "cold")}
    btype = [int(b[1]) for b in e["bus"]]
    out = {"suite": SUITE_VERSION, "key": key,
           "note": "start every iteration from these values; the method's own safeguards (damping, line search, "
                   "homotopy) are allowed, a silent restart from other initial values is not",
           "electric": {"bus_labels": e["bus_labels"],
                        "Vm0": [1.0 if t == 3 else (1.0 if t == 2 else vm) for t in btype],
                        "Va0_deg": [0.0 if t == 3 else va for t in btype]},
           "gas": {"f0_m3h": [f0] * len(d["gas"]["pipes"]),
                   "P0_kPa": [d["gas"]["P_slack_kPa"]] * len(d["gas"]["nodes"])}}
    for c in ("heat", "cold"):
        h = d[c]
        out[c] = {"m0_kgs": [m0[c]] * len(h["pipes"]), "p0_Pa": [0.0] * len(h["nodes"]),
                  "Ts0_C": [h["Ts_set"]] * len(h["nodes"]), "Tr0_C": [h["To"]] * len(h["nodes"])}
    return out


# --------------------------------------------------------------------------------------------- Jacobians
def _sv(J):
    J = np.asarray(J.todense() if sp.issparse(J) else J, float)
    s = np.linalg.svd(J, compute_uv=False)
    return s


def jac_metrics(J) -> dict:
    """2-norm condition number and smallest singular value, raw and after row/column equilibration."""
    s = _sv(J)
    A = np.asarray(J.todense() if sp.issparse(J) else J, float)
    r = np.abs(A).max(1); r[r == 0] = 1
    A = A / r[:, None]
    c = np.abs(A).max(0); c[c == 0] = 1
    se = _sv(A / c[None, :])
    # numerically singular (sigma_min below 1e-13 sigma_max): cond None, singular True (JSON has no Infinity)
    big = lambda a, b: float(a / b) if b > 1e-13 * a else None
    return {"n": int(len(s)), "cond": big(s[0], s[-1]), "sigma_min": float(s[-1]),
            "cond_equilibrated": big(se[0], se[-1]), "singular": big(se[0], se[-1]) is None or big(s[0], s[-1]) is None}


def electric_jacobian(net, V):
    from iescore import electric as E
    Y = E.make_ybus(net)[0]
    ref, pv, pq = E.bus_types(net)
    pvpq = np.r_[pv, pq]
    a, m = E.dsbus_dv(Y, V)
    return sp.bmat([[a[pvpq][:, pvpq].real, m[pvpq][:, pq].real], [a[pq][:, pvpq].imag, m[pq][:, pq].imag]])


def gas_jacobian(net, f):
    """Newton Jacobian of iescore's gas model (continuity, squared-pressure law) without the derivative floor."""
    n, mm = net.n, net.m
    ns = np.array([i for i in range(n) if i != net.slack])
    pos = -np.ones(n, int); pos[ns] = np.arange(ns.size)
    A_ns = net.incidence()[ns]
    k = np.arange(mm); rows, cols, vals = [], [], []
    for ends, sgn in ((net.fn, 1.0), (net.tn, -1.0)):
        msk = pos[ends] >= 0
        rows.append(k[msk]); cols.append(pos[ends][msk]); vals.append(np.full(msk.sum(), sgn))
    Bpi = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(mm, ns.size))
    _, dg = net.law_flow_term(np.asarray(f, float))
    return sp.bmat([[A_ns, None], [-sp.diags(dg), Bpi]])


def thermal_jacobian(net, m, p, Ts, Tr):
    """Finite-difference Jacobian of the full hydraulic-thermal residual (iescore StateLayout) at (m, p, Ts, Tr)."""
    from iescore import thermal as T
    lay = T.StateLayout.of(net)
    x = lay.pack(m, np.nan_to_num(p), Ts, Tr)
    F0 = T.residual_vector(net, x, lay)
    J = np.zeros((F0.size, x.size))
    for j in range(x.size):
        h = 1e-6 * max(1.0, abs(x[j]))
        xp = x.copy(); xp[j] += h
        J[:, j] = (T.residual_vector(net, xp, lay) - F0) / h
    return J


# --------------------------------------------------------------------------------------------- solving
def _apply_electric_init(case, init):
    if not init:
        return
    from iescore.electric import VM, VA
    e = init["electric"]
    case.electric.bus[:, VM] = np.asarray(e["Vm0"], float)
    case.electric.bus[:, VA] = np.asarray(e["Va0_deg"], float)


def _warm(init, c):
    if not init:
        return None
    h = init[c]
    return {"m": np.asarray(h["m0_kgs"], float), "p": np.asarray(h["p0_Pa"], float),
            "Ts": np.asarray(h["Ts0_C"], float), "Tr": np.asarray(h["Tr0_C"], float)}


def solve_condition(case_dict: dict, init: dict | None = None, safeguards: bool = False, profile: str = "corrected"):
    """iescore Newton on a condition.  ``safeguards`` False (the suite's baseline): plain decoupled heat/cold
    solve without the relaxation ladder (the ladder restarts from iescore's own initial guess, which would ignore
    ``init``); the electric Newton is plain MATPOWER newtonpf; the gas Newton keeps iescore's line search and
    derivative floor (part of that solver).  Returns (SystemResult, gas result started from init or None)."""
    from iescore.jsoncase import case_from_dict
    from iescore.system import solve_system, SolveOptions
    from iescore import gas as G
    case = case_from_dict(case_dict)
    _apply_electric_init(case, init)
    opts = SolveOptions(thermal_fallback=bool(safeguards))
    opts.electric.start = "case"
    warm = {c: _warm(init, c) for c in ("heat", "cold")} if init else None
    res = solve_system(case, profile, opts, warm={k: v for k, v in (warm or {}).items() if v is not None})
    rg = None
    if init and res.gas_net is not None:
        rg = G.solve_gas(res.gas_net, opts.gas, f0=np.asarray(init["gas"]["f0_m3h"], float))
    return res, rg


def _thermal_info(r):
    return {"converged": bool(r.converged), "outer_iterations": int(r.outer_iterations),
            "newton_iterations": int(r.newton_iterations), "message": r.message[:160]}


def validate_condition(base: dict, key: str, ref_res=None) -> dict:
    """Run the Newton reference on one condition; Jacobian metrics at the solution and (init conditions) at x0."""
    d = build_case(base, key)
    init = build_init(d, key)
    t0 = time.perf_counter()
    res, rg = solve_condition(d, init)
    wall = time.perf_counter() - t0
    out = {"key": key, "init": BY_KEY[key].get("init"), "wall_s": round(wall, 4), "newton": {}, "jacobian": {},
           "state": {}}
    re, g = res.electric, (rg if rg is not None else res.gas)
    out["newton"]["electric"] = {"converged": bool(re.converged), "iterations": int(re.iterations),
                                 "max_mismatch_pu": float(re.max_mismatch_pu)}
    out["newton"]["gas"] = {"converged": bool(g.converged), "iterations": int(g.iterations), "message": g.message[:160]}
    for c in ("heat", "cold"):
        r = getattr(res, c)
        out["newton"][c] = _thermal_info(r)
    # the solution of the condition: for init conditions it is the base solution (same operating point)
    sol = ref_res if init else res
    out["reference_from"] = "base (same operating point, solved from standard initial values)" if init else "this condition"
    se = sol.electric
    out["state"] = {"Vmin_pu": float(se.Vm.min()), "Vmax_pu": float(se.Vm.max()), "DS_P_MW": float(se.gen[0, 1]),
                    "gas_Pmin_kPa": float(sol.gas.P_gauge.min()), "GS1_m3h": float(sol.gas.slack_supply),
                    "HS1_MW": float(sol.heat.slack_exact), "CCHP_cold_MW": float(sol.cold.slack_exact),
                    "heat_min_abs_flow_kgs": float(np.min(np.abs(sol.heat.m[sol.heat.pipe_active])))}
    jm = out["jacobian"]
    jm["electric_solution"] = jac_metrics(electric_jacobian(sol.electric_net, se.V))
    jm["gas_solution"] = jac_metrics(gas_jacobian(sol.gas_net, sol.gas.f))
    for c in ("heat", "cold"):
        r, net = getattr(sol, c), getattr(sol, f"{c}_net")
        jm[f"{c}_solution"] = jac_metrics(thermal_jacobian(net, r.m, r.p, r.Ts, r.Tr))
    if init:
        from iescore.electric import VM, VA
        en = sol.electric_net
        V0 = np.asarray(init["electric"]["Vm0"]) * np.exp(1j * np.deg2rad(init["electric"]["Va0_deg"]))
        jm["electric_x0"] = jac_metrics(electric_jacobian(en, V0))
        jm["gas_x0"] = jac_metrics(gas_jacobian(sol.gas_net, np.asarray(init["gas"]["f0_m3h"], float)))
        for c in ("heat", "cold"):
            net, h = getattr(sol, f"{c}_net"), init[c]
            jm[f"{c}_x0"] = jac_metrics(thermal_jacobian(net, np.asarray(h["m0_kgs"]), np.asarray(h["p0_Pa"]),
                                                         np.asarray(h["Ts0_C"]), np.asarray(h["Tr0_C"])))
        # with iescore's own safeguards (heat/cold relaxation ladder restarts from its own initial guess)
        res2, _ = solve_condition(d, init, safeguards=True)
        out["newton_with_iescore_safeguards"] = {c: _thermal_info(getattr(res2, c)) for c in ("heat", "cold")}
    out["converged_all"] = all(v["converged"] for v in out["newton"].values())
    return out, d, init, res


def write_suite(case_path, out_dir, log=print) -> dict:
    """Write conditions/<key>/case.json (+ init.json) + reference/{results.csv, summary.json} and suite.json."""
    from iescore import results as R
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = json.loads(Path(case_path).read_text())
    # resolve the heat tie labels once (fails loudly if the case changed)
    for lab in HEAT_TIE:
        _heat_index(base, lab)
    entries, base_res = [], None
    for c in CONDITIONS:
        key = c["key"]
        v, d, init, res = validate_condition(base, key, ref_res=base_res)
        if key == "base":
            base_res = res
        kd = out_dir / key
        (kd / "reference").mkdir(parents=True, exist_ok=True)
        (kd / "case.json").write_text(json.dumps(d))
        if init:
            (kd / "init.json").write_text(json.dumps(init))
        sol = base_res if init else res
        R.write_long_csv(sol, kd / "reference" / "results.csv")
        R.write_summary(sol, kd / "reference" / "summary.json")
        (kd / "validation.json").write_text(json.dumps(v, indent=1, default=float))
        entries.append({**{k: c[k] for k in ("key", "group", "name_zh", "desc_zh")}, "group_zh": GROUPS[c["group"]],
                        "load_factor": c.get("load", 1.0), "init": c.get("init"), "validation": v})
        n = v["newton"]
        log(f"{key:9s} conv={v['converged_all']!s:5s} e={n['electric']['iterations']} g={n['gas']['iterations']} "
            f"h={n['heat']['outer_iterations']}/{n['heat']['newton_iterations']} "
            f"condE={v['jacobian']['electric_solution']['cond_equilibrated']:.3g} sminE={v['jacobian']['electric_solution']['sigma_min']:.3g}")
    suite = {"suite": SUITE_VERSION, "groups": GROUPS, "base_case": Path(case_path).name,
             "scaled_loads_zh": "电负荷 P、Q（全部节点 PD、QD），气负荷（节点用气量），热、冷正负荷（phi_MW>0）",
             "not_scaled_zh": "风电、光伏出力，设备固定调度（CCHP 热 10 MW、P2G 3 MW、燃气锅炉、电锅炉、储能、电制冷），气源注入；差额由平衡节点（变电站 DS、气源 GS1、热源 HS1、CCHP 供冷）承担",
             "conditions": entries}
    (out_dir / "suite.json").write_text(json.dumps(suite, ensure_ascii=False, indent=1, default=float))
    return suite


# --------------------------------------------------------------------------------------------- kit API
_HERE = Path(__file__).resolve().parent


def conditions(root=None) -> list:
    """The suite index (list of dicts: key, group, group_zh, name_zh, desc_zh, load_factor, init, validation)."""
    return json.loads(((Path(root) if root else _HERE / "conditions") / "suite.json").read_text())["conditions"]


def load_condition(key, root=None):
    """(case dict, init dict or None) of condition ``key``."""
    kd = (Path(root) if root else _HERE / "conditions") / key
    init = json.loads((kd / "init.json").read_text()) if (kd / "init.json").exists() else None
    return json.loads((kd / "case.json").read_text()), init


def case_path(key, root=None) -> Path:
    return (Path(root) if root else _HERE / "conditions") / key / "case.json"


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    write_suite(a.case, a.out)


if __name__ == "__main__":
    main()
