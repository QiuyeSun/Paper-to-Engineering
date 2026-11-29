"""Adapter: the per-point table of a static-voltage-stability ramp study -> an IES-Results v1 'scenario' package (the
ramp parameter is the step axis), standard library only.

Presets (every column of the source table is mapped; an unmapped column is refused, so nothing is lost silently):

  ies134-vsi  design_claude_2026-10-25/experiments/ies134_vsi/ramp_points.csv of methods/ies134_vsi (legacy Octave
              MAIN.m + MATPOWER runs of the IES134 Demo with scaled loads; one row per job).  One package per ramp
              group (--group A, B, C, Cc, D1, D2, D3, D3c, E, E3, E3c, G); axis 'lambda'.  System rows: sigma_min of J,
              Jr, J_R0 and the multi-energy J_R variants ('dV' and 'VdV' forms), voltages, slack outputs, loading,
              coupling outputs; per-step meta: the top-5 buses / weights of the Jr singular vector.
  vsi2019     methods/vsi2019 run output <aset>/fig2.csv or fig3.csv (the 2019 paper's own test system); axis 'dS'
              (fig2: apparent-power increase at bus 7, p.u.) or 'dPhi' (fig3: heat load increase at nodes 6 + 7, MW).
              System rows: every sigma_min variant of the paper and its ablations, V5, V7, Vmin, P_EB, P_gg, p6_bar,
              heat_loss, m3-5; PV->PQ events (meta event.pv_to_pq: the buses that switched at this step, and
              'switched': all switched buses so far); a point where the continuation failed is a failed step.

The tables hold system-level values only (no node / branch states): inputs, results_nodes, results_branches and
results_devices are empty and declared so; the topology tables are empty (the study's networks are not in the table).
The per-job legacy workspaces of ies134-vsi can be packaged one by one with ``from-legacy``.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from ..spec import SYSTEM_ELEMENT

S, E, G, H, C, X = "system", "electric", "gas", "heat", "cold", "coupling"

_IES134_GROUPS = {
    "base": "the unmodified Demo point (lambda = 1)",
    "A": "uniform electric load scale lambda (P and Q of every load bus, constant power factor)",
    "B": "electric load scale lambda on the weakest lateral (N55 subtree, contains bus 105 = N129)",
    "C": "heat-load scale lambda under the legacy control (CCHP heat-led 10 MW, HS1 slack)",
    "Cc": "cold-load scale lambda under the legacy control (CCHP = cold slack)",
    "D1": "EB1 / EB2 carry the share lambda of their local heat load at abc = 1",
    "D2": "heat-load scale lambda with EB1 / EB2 following 90 % of their local heat load",
    "E": "all-carrier co-scale lambda (electric P, Q + heat + cold + gas) under the legacy control",
    "G": "gas-load scale lambda under the legacy control",
}

# column -> (table, carrier, quantity, unit, zh, en); the quantity name of the package
_IES134_COLUMNS = {
    "e_success": ("convergence", E, "converged", "-", None, None),
    "heat_ok": ("convergence", H, "converged", "-", None, None),
    "cold_ok": ("convergence", C, "converged", "-", None, None),
    "gas_ok": ("convergence", G, "converged", "-", None, None),
    "gas_complex_P": ("convergence", G, "flag_complex_pressure", "-", "气网节点压力出现复数（压降不可行）：1=是",
                      "complex gas node pressure (infeasible pressure drop): 1 yes"),
    "Vmin": ("system", E, "V_min", "p.u.", None, None),
    "Vmin_bus": ("system", E, "V_min_bus", "-", "最低电压母线编号（MATPOWER 母线号）", "bus number of the lowest voltage (MATPOWER)"),
    "V105": ("system", E, "V_bus105", "p.u.", "母线 105（N129）电压", "voltage of bus 105 (N129)"),
    "P_slack": ("system", E, "DS_P", "MW", None, None),
    "Q_slack": ("system", E, "DS_Q", "Mvar", None, None),
    "Q_bus19": ("system", E, "Qg_bus19", "Mvar", "母线 19 发电机无功合计", "reactive output of the generators at bus 19"),
    "Q_bus111": ("system", E, "Qg_bus111", "Mvar", "母线 111（CCHP）发电机无功", "reactive output at bus 111 (CCHP)"),
    "P_bus111": ("system", E, "Pg_bus111", "MW", "母线 111（CCHP）发电机有功", "active output at bus 111 (CCHP)"),
    "Pd_bus79": ("system", E, "Pd_bus79", "MW", "母线 79（EB1 端口）有功负荷", "active load of bus 79 (EB1 port)"),
    "Pd_bus98": ("system", E, "Pd_bus98", "MW", "母线 98（EB2 端口）有功负荷", "active load of bus 98 (EB2 port)"),
    "Pd_tot": ("system", E, "load_P_total", "MW", None, None),
    "n_overload": ("system", E, "n_overload_ref", "-", "按论文表 B1 额定容量过载的支路数", "branches above their Table B1 rating"),
    "max_loading": ("system", E, "max_loading_ref", "-", "按表 B1 额定容量的最大支路负载率 S/S_rate", "largest loading S / S_rate (Table B1 ratings)"),
    "max_loading_branch": ("system", E, "max_loading_branch", "-", "最大负载率支路的行号（1 起）", "row (1-based) of the most loaded branch"),
    "P_loss": ("system", E, "loss_P", "MW", None, None),
    "HS1": ("system", H, "HS1_nodal", "MW", None, None),
    "TsH_min": ("system", H, "Ts_min_loads", "degC", "热负荷节点最低供水温度（不含热源节点 1/51/104）",
                "lowest supply temperature of the heat load nodes (source nodes 1 / 51 / 104 excluded)"),
    "CCHP_E": ("system", X, "CCHP_E", "MW", "CCHP 发电出力", "CCHP electric output"),
    "CCHP_C": ("system", X, "CCHP_C", "MW", "CCHP 冷出力（冷网平衡量）", "CCHP cold output (cold slack)"),
    "CCHP_G": ("system", X, "CCHP_G", "m3/h", "CCHP 耗气", "CCHP gas input"),
    "GS1": ("system", G, "GS1", "m3/h", None, None),
    "gas_Pmin": ("system", G, "P_gauge_min", "kPa", None, None),
    "P_EB_spec": ("system", X, "P_EB_spec", "MW", "派生控制下规定的电锅炉电功率合计（空=未规定）", "specified EB electric input of a derived-control job (empty: none)"),
    "mismatch_pu": ("system", E, "mismatch_pu", "p.u.", "按报告状态重算的最大节点功率不平衡量", "max nodal mismatch recomputed at the reported state"),
}
for _f in ("dV", "VdV"):
    _form = "|V| 导数" if _f == "dV" else "V·d|V| 形式（列乘 |V|）"
    _form_en = "|V| derivatives" if _f == "dV" else "V d|V| form (columns times |V|)"
    _IES134_COLUMNS[f"smin_J_{_f}"] = ("system", E, f"smin_J_{_f}", "-", f"潮流雅可比 J 的最小奇异值（{_form}）",
                                       f"smallest singular value of the power-flow Jacobian J ({_form_en})")
    _IES134_COLUMNS[f"smin_Jr_{_f}"] = ("system", E, f"smin_Jr_{_f}", "-", f"QV 降阶雅可比 Jr 的最小奇异值（{_form}）",
                                        f"sigma_min of the reduced QV Jacobian Jr ({_form_en})")
    _IES134_COLUMNS[f"smin_JR0_{_f}"] = ("system", E, f"smin_JR0_{_f}", "-",
                                         f"恒功率因数负荷下的 J_R0 最小奇异值（{_form}）",
                                         f"sigma_min of J_R0 with constant-power-factor loads ({_form_en})")
for _k, _zh, _en in (("cold", "计入冷负荷响应", "with the cold-load response"),
                     ("heatEBM", "计入电锅炉边际供热响应（DC-EBM）", "with the electric-boiler marginal heat response (DC-EBM)"),
                     ("all", "计入全部多能响应", "with every multi-energy response"),
                     ("ebloc", "计入电锅炉就地供热响应", "with the local electric-boiler heat response")):
    _IES134_COLUMNS[f"smin_JR_{_k}_dV"] = ("system", S, f"smin_JR_{_k}_dV", "-", f"多能耦合降阶雅可比 J_R 的最小奇异值（{_zh}，|V| 导数）",
                                           f"sigma_min of the multi-energy reduced Jacobian J_R ({_en}, |V| derivatives)")
_IES134_TEXT = {"Jr_vec_top5_bus": "Jr 最小奇异向量权重最大的 5 个母线", "Jr_vec_top5_w": "其权重"}

_VSI2019_COLUMNS = {
    "iters": ("convergence", S, "iterations", "-", "统一牛顿法迭代次数", "iterations of the unified Newton method"),
    "n_J": ("system", S, "n_J", "-", "雅可比 J 的阶数", "order of the Jacobian J"),
    "n_Jr": ("system", E, "n_Jr", "-", "降阶雅可比 Jr 的阶数（PQ 母线数）", "order of Jr (number of PQ buses)"),
    "smin_J_paper": ("system", S, "smin_J_paper", "-", "论文口径的多能流雅可比 J 最小奇异值", "sigma_min of the multi-energy J in the paper's convention"),
    "smin_J_exact": ("system", S, "smin_J_exact", "-", "精确导数的多能流雅可比 J 最小奇异值", "sigma_min of the exact multi-energy J"),
    "smin_J_U1_Mm3h_bar": ("system", S, "smin_J_U1_Mm3h_bar", "-", "单位变体 U1（气网 Mm3/h、bar）下 J 的最小奇异值", "sigma_min of J in units U1 (gas Mm3/h, bar)"),
    "smin_J_U2_gas_pu": ("system", S, "smin_J_U2_gas_pu", "-", "单位变体 U2（气网标幺）下 J 的最小奇异值", "sigma_min of J in units U2 (gas per unit)"),
    "smin_J_no_fth_coupling": ("system", S, "smin_J_no_fth_coupling", "-", "去掉气-电耦合块后的 J 最小奇异值", "sigma_min of J without the gas-electric coupling block"),
    "smin_block_elec": ("system", E, "smin_block_elec", "-", "J 的电网块最小奇异值", "sigma_min of the electric block of J"),
    "smin_block_gas": ("system", G, "smin_block_gas", "-", "J 的气网块最小奇异值", "sigma_min of the gas block of J"),
    "smin_block_heat": ("system", H, "smin_block_heat", "-", "J 的热网块最小奇异值", "sigma_min of the heat block of J"),
    "smin_Jr": ("system", E, "smin_Jr", "-", None, None),
    "smin_Jr_exactJ": ("system", E, "smin_Jr_exactJ", "-", "精确 J 下的 Jr 最小奇异值", "sigma_min of Jr from the exact J"),
    "relerr_Jr_closed_vs_generic": ("system", S, "relerr_Jr_closed_vs_generic", "-", "Jr 闭式与通用式的相对差（自检）", "relative difference of the closed and generic Jr (self-check)"),
    "det_identity_logerr": ("system", S, "det_identity_logerr", "-", "det J = det J11 det Jr 的对数误差（自检）", "log error of det J = det J11 det Jr (self-check)"),
    "max_relerr_JR_closed_vs_generic": ("system", S, "max_relerr_JR_closed_vs_generic", "-", "J_R 闭式与通用式的最大相对差（自检）", "largest relative difference of the closed and generic J_R (self-check)"),
    "V5": ("system", E, "V_bus5", "p.u.", "母线 5 电压", "voltage of bus 5"),
    "V7": ("system", E, "V_bus7", "p.u.", "母线 7 电压", "voltage of bus 7"),
    "Vmin": ("system", E, "V_min", "p.u.", None, None),
    "P_EB": ("system", X, "P_EB", "MW", "电锅炉电功率", "electric-boiler electric input"),
    "P_gg": ("system", X, "P_gg", "MW", "燃气机组有功出力", "gas-fired generator active output"),
    "p6_bar": ("system", G, "p_node6", "bar", "气网节点 6 压力", "gas pressure at node 6"),
    "heat_loss": ("system", H, "heat_loss_total", "MW", "热网损耗（热源 + 平衡 - 负荷）", "heat network loss (sources + slack - loads)"),
    "m3-5": ("system", H, "m_pipe3-5", "kg/s", "热网管道 3-5 质量流量", "mass flow of heat pipe 3-5"),
}
for _base, _zh, _en in (("a_PQ_only", "仅 PQ 负荷方向", "PQ load direction only"),
                        ("b_heat_literal", "热响应（论文字面）", "heat response, literal reading"),
                        ("b_heat_chainTr+", "热响应链式 Tr+", "heat response chain Tr+"),
                        ("b_heat_chainTr-", "热响应链式 Tr-", "heat response chain Tr-"),
                        ("b_heat_chainPhi+", "热响应链式 Phi+", "heat response chain Phi+"),
                        ("b_heat_chainPhi-", "热响应链式 Phi-", "heat response chain Phi-"),
                        ("c_gas_literal", "气响应（论文字面）", "gas response, literal reading"),
                        ("d_all_literal", "全部响应（论文字面）", "every response, literal reading"),
                        ("d_all_chainBoth+", "全部响应链式 +", "every response, chain +"),
                        ("d_all_chainBoth-", "全部响应链式 -", "every response, chain -")):
    for _sfx, _z2, _e2 in (("", "论文口径 J", "paper J"), ("_exactJ", "精确 J", "exact J")):
        q = f"smin_JR_{_base}{_sfx}"
        _VSI2019_COLUMNS[q] = ("system", S, q, "-", f"多能耦合降阶雅可比 J_R 最小奇异值：{_zh}，{_z2}",
                               f"sigma_min of the multi-energy reduced Jacobian J_R: {_en}, {_e2}")

PRESETS = {
    "ies134-vsi": {"axis_column": "lam", "axis_name": "lambda", "group_column": "group", "skip": {"job", "group", "lam"},
                   "columns": _IES134_COLUMNS, "text": _IES134_TEXT, "converged": None, "events": None,
                   "engine": "legacy-octave MAIN.m + MATPOWER (methods/ies134_vsi, scaled Demo inputs)",
                   "case_name": "IES134", "groups": _IES134_GROUPS},
    "vsi2019": {"axis_column": "grid", "axis_name": None, "group_column": None, "skip": {"grid", "converged", "switched"},
                "columns": _VSI2019_COLUMNS, "text": {}, "converged": "converged", "events": "switched",
                "engine": "methods/vsi2019 (unified Newton, Python)", "case_name": "2019 paper case 1"},
}
ADAPTER_NAME = "ramp-table"
EMPTY = {t: "a ramp-study table holds system-level values per point only (no node / branch / device states)"
         for t in ("inputs", "results_nodes", "results_branches", "results_devices")}


class RampTableError(ValueError):
    pass


def _num(s):
    if s in ("True", "False"):
        return 1 if s == "True" else 0
    if s in ("", "None", None):
        return None
    try:
        return int(s)
    except ValueError:
        return float(s)


def export_ramp_table(path, out_dir, *, preset: str, group: str | None = None, label=None, xlsx: bool = False,
                      overwrite: bool = False, axis_name: str | None = None, **writer_kw):
    """One package of one ramp of the table ``path``; returns the path of package.json."""
    from ..writer import PackageWriter
    if preset not in PRESETS:
        raise RampTableError(f"preset {preset!r} not in {sorted(PRESETS)}")
    P = PRESETS[preset]
    path = Path(path)
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        header = list(rd.fieldnames or [])
        recs = list(rd)
    unmapped = [c for c in header if c not in P["columns"] and c not in P["skip"] and c not in P["text"]]
    if unmapped:
        raise RampTableError(f"{path.name}: columns without a mapping in preset {preset!r}: {unmapped}")
    gcol = P["group_column"]
    if gcol:
        groups = sorted({r[gcol] for r in recs})
        if group is None:
            if len(groups) != 1:
                raise RampTableError(f"{path.name} holds the ramp groups {groups}: choose one with --group")
            group = groups[0]
        recs = [r for r in recs if r[gcol] == group]
        if not recs:
            raise RampTableError(f"{path.name}: no row of group {group!r} (groups: {groups})")
    axis_col = P["axis_column"]
    recs.sort(key=lambda r: float(r[axis_col]))
    vals = [float(r[axis_col]) for r in recs]
    if len(set(vals)) != len(vals):
        raise RampTableError(f"{path.name}: the axis value appears twice in group {group!r}")
    if preset == "vsi2019":
        kind = path.stem
        name = axis_name or {"fig2": "dS", "fig3": "dPhi"}.get(kind, "grid")
        unit = {"fig2": "p.u.", "fig3": "MW"}.get(kind, "-")
        desc = {"fig2": "apparent-power increase at bus 7 at its base power factor (100 MVA base)",
                "fig3": "heat-load increase at heat nodes 6 + 7"}.get(kind, "ramp grid value")
    else:
        name, unit = axis_name or P["axis_name"], "-"
        desc = f"group {group}: " + P["groups"].get(group, "ramp group of methods/ies134_vsi/scenarios.py")
    extra = {}
    for col, (table, carrier, q, u, zh, en) in P["columns"].items():
        if zh is not None:
            extra[(table, "system", carrier, q)] = (u, zh, en)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    run = {"engine": P["engine"], "engine_version": None, "adapter": f"{ADAPTER_NAME}:{preset}", "case_name": P["case_name"],
           "case_identity": None, "profile": None, "series": "ramp", "label": label or f"{preset} {path.name} {group or ''}".strip(),
           "source_table": path.name, "source_sha256": sha, "group": group}
    adapter = {"name": f"{ADAPTER_NAME}:{preset}", "fills": [f"system / convergence: {len(P['columns'])} mapped columns "
                                                             "of the study table per ramp point"],
               "not_filled": ["node, branch and device states (not in the study table)"], "empty_tables": EMPTY}
    with PackageWriter(out_dir, run, overwrite=overwrite, adapter=adapter, extra_dictionary=extra,
                       axis={"name": name, "unit": unit, "description": desc}, **writer_kw) as w:
        w.write_topology({})
        w.add_meta("source_table", f"{path.name} sha256={sha}")
        prev = set()
        for ti, r in enumerate(recs):
            lam = float(r[axis_col])
            failed = P["converged"] is not None and r.get(P["converged"]) not in ("True", "1")
            out = {"system": [], "convergence": []}
            for col, (table, carrier, q, u, _zh, _en) in P["columns"].items():
                if col not in r:
                    continue
                v = _num(r[col])
                if v is None:
                    if failed:
                        continue
                    v = float("nan")
                fv = float(v)
                flag = "" if fv == fv and abs(fv) != float("inf") else "not_assessed"
                out[table].append((carrier, "system", SYSTEM_ELEMENT, "", q, u, v, "derived", flag))
            if failed:
                w.add_step(ti, "", out, error=r.get("error") or "the ramp continuation did not converge at this point",
                           axis_value=lam)
                continue
            w.add_step(ti, "", out, axis_value=lam)
            for col, _desc in P["text"].items():
                if r.get(col):
                    w.add_meta(col, r[col], ti)
            if P["events"] and P["events"] in r:
                now = {b for b in r[P["events"]].split("+") if b}
                w.add_meta("switched", "+".join(sorted(now, key=lambda b: (len(b), b))), ti)
                new = sorted(now - prev, key=lambda b: (len(b), b))
                if new:
                    w.add_meta("event.pv_to_pq", json.dumps(new), ti)
                prev = now
            if gcol:
                w.add_meta("job", r.get("job", ""), ti)
        return w.close(xlsx=xlsx)
