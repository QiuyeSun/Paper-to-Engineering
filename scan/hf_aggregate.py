"""heat_failures: aggregate legacy-variant runs and clean-room solves into tables + summary JSON.

usage: python -I hf_aggregate.py <fetched root (contains FAIL/ REG30/ ZERO5/ eval/ hf_selection.json)> <out_dir>

Inputs per legacy run: <G>/<variant>/<set>/<run_id>/hf_heat.json (hf_extract.py).
Inputs per clean-room solve: eval/<G>/<run_id>[_mh].json (hf_heat_solve.py).
Writes: fail_table.csv, regression_table.csv, zero5_table.csv, zeroall_table.csv, hf_summary.json.
"""
import csv
import glob
import json
import math
import os
import sys

import numpy as np

root, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
sel = json.load(open(os.path.join(root, "hf_selection.json"), encoding="utf-8"))


def load_leg(G, v, x):
    p = os.path.join(root, G, v, x["set"], x["run_id"], "hf_heat.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def arr(d, k):
    return np.array([np.nan if not isinstance(v, (int, float)) else v for v in d[k]], float)


def bitwise(d1, d2):
    if d1 is None or d2 is None or not d1.get("finite") or not d2.get("finite"):
        return None
    return all(d1[k] == d2[k] for k in ("m_pipeH", "Ts_H", "Tr_H", "HS1_H")) and d1["Iter_H"] == d2["Iter_H"]


def diff(d1, d2):
    """max |d1 - d2| over the heat state (reported orientation), both must be finite."""
    if d1 is None or d2 is None or not d1.get("finite") or not d2.get("finite"):
        return {}
    r = {"dm_th": float(np.nanmax(np.abs(arr(d1, "m_pipeH") - arr(d2, "m_pipeH")))),
         "dTs_K": float(np.nanmax(np.abs(arr(d1, "Ts_H") - arr(d2, "Ts_H")))),
         "dTr_K": float(np.nanmax(np.abs(arr(d1, "Tr_H") - arr(d2, "Tr_H")))),
         "dHS1_MW": float(abs(d1["HS1_H"] - d2["HS1_H"]))}
    return r


def g(d, *ks):
    for k in ks:
        if d is None:
            return None
        d = d.get(k) if isinstance(d, dict) else None
    return d


def ev_load(G, name):
    p = os.path.join(root, "eval", G, name + ".json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def legok(d):
    return bool(d and d.get("finite") and d.get("converged") and str(d.get("primary_class", "")).startswith("OK"))


S = {"groups": {}}
# ------------------------------------------------------------------ FAIL
rows = []
for x in sel["FAIL"]:
    L = {v: load_leg("FAIL", v, x) for v in ("a", "ai", "b", "bt")}
    E = ev_load("FAIL", x["run_id"])
    ce, cc = (E or {}).get("exact", {}), (E or {}).get("c0278", {})
    r = {"run_id": x["run_id"], "ts": x["ts"], "in_H": float(x["in_H"]), "tsscan_class": x["primary_class"], "tsscan_host": x["host"]}
    for v in ("a", "b", "bt"):
        d = L[v]
        r[f"{v}_class"] = g(d, "primary_class"); r[f"{v}_Iter_H"] = g(d, "Iter_H"); r[f"{v}_conv"] = g(d, "converged")
        r[f"{v}_HS1"] = g(d, "HS1_H"); r[f"{v}_Ts_min"] = g(d, "Ts_min")
        r[f"{v}_wall_s"] = g(d, "wall_s")
    r["ai_bitwise_a"] = bitwise(L["a"], L["ai"]) if L["a"] and L["a"].get("finite") else (
        None if not L["ai"] else (g(L["a"], "primary_class") == g(L["ai"], "primary_class") and g(L["a"], "Iter_H") == g(L["ai"], "Iter_H")))
    for k in ("n_iter_negative_G", "min_G", "max_nrev", "final_nrev", "max_Fai", "min_rc_YH", "min_rc_Cs", "min_rc_Cr"):
        r[f"ai_{k}"] = g(L["ai"], "instr", k)
    for k in ("n_iter_negative_G", "min_G", "max_nrev", "max_Fai"):
        r[f"b_{k}"] = g(L["b"], "instr", k)
    r["b_reversed_pipes"] = " ".join(map(str, g(L["b"], "reversed_pipes_reported") or []))
    r["c_status"] = ce.get("status"); r["c_outer_it"] = ce.get("outer_iterations")
    r["c_newton_steps"] = g(ce, "hydraulic", "newton_steps"); r["c_wall_s"] = ce.get("wall_s")
    r["c_HS1_exact"] = ce.get("HS1"); r["c_Ts_min"] = ce.get("Ts_min"); r["c_Tr_min"] = ce.get("Tr_min")
    r["c_reversed_pipes"] = " ".join(map(str, ce.get("reversed_pipes") or []))
    for k in ("cont_kgs", "loop_rel", "supply_mix_K", "return_mix_K", "load_power_MW"):
        r[f"c_res_{k}"] = g(ce, "residuals", k)
    r["c0278_status"] = cc.get("status"); r["c0278_HS1"] = cc.get("HS1")
    for v in ("b", "bt"):
        cm = (g(E, "cmp", v, "vs_c0278") or {}) if legok(L[v]) else {}  # converged-vs-converged pairs only
        r[f"{v}_vs_c0278_dm_th"] = cm.get("max_dm_th"); r[f"{v}_vs_c0278_dTs_K"] = cm.get("max_dTs_K")
        r[f"{v}_vs_c0278_dTr_K"] = cm.get("max_dTr_K"); r[f"{v}_vs_c0278_dHS1_MW"] = cm.get("dHS1_restored_MW")
        r[f"{v}_state_res_supply_mix_K"] = g(E, "cmp", v, "legacy_state_residuals_c0278", "supply_mix_K")
        r[f"{v}_state_res_cont_kgs"] = g(E, "cmp", v, "legacy_state_residuals_c0278", "cont_kgs")
    rows.append(r)
cols = list(rows[0].keys())
with open(os.path.join(out, "fail_table.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(rows)
n = len(rows)
fs = {
    "n": n,
    "a_failed_confirmed": sum(1 for r in rows if not str(r["a_class"]).startswith("OK")),
    "a_class_counts": {c: sum(1 for r in rows if r["a_class"] == c) for c in sorted({str(r["a_class"]) for r in rows})},
    "a_class_equal_tsscan": sum(1 for r in rows if r["a_class"] == r["tsscan_class"]),
    "ai_bitwise_or_same_class": sum(1 for r in rows if r["ai_bitwise_a"]),
    "ai_negative_G_any": sum(1 for r in rows if (r["ai_n_iter_negative_G"] or 0) > 0),
    "b_fixed_OK": sum(1 for r in rows if str(r["b_class"]).startswith("OK")),
    "b_class_counts": {c: sum(1 for r in rows if r["b_class"] == c) for c in sorted({str(r["b_class"]) for r in rows})},
    "b_Iter_H": [r["b_Iter_H"] for r in rows],
    "b_negative_G_any": sum(1 for r in rows if (r["b_n_iter_negative_G"] or 0) > 0),
    "bt_OK": sum(1 for r in rows if str(r["bt_class"]).startswith("OK")),
    "bt_Iter_H": [r["bt_Iter_H"] for r in rows],
    "c_converged": sum(1 for r in rows if r["c_status"] == "converged"),
    "c0278_converged": sum(1 for r in rows if r["c0278_status"] == "converged"),
    "c_outer_it_range": [min(r["c_outer_it"] for r in rows if r["c_outer_it"]), max(r["c_outer_it"] for r in rows if r["c_outer_it"])],
    "c_newton_steps_range": [min(r["c_newton_steps"] for r in rows if r["c_newton_steps"]), max(r["c_newton_steps"] for r in rows if r["c_newton_steps"])],
    "c_max_residuals": {k: max(abs(r[f"c_res_{k}"]) for r in rows if isinstance(r[f"c_res_{k}"], float)) for k in ("cont_kgs", "loop_rel", "supply_mix_K", "return_mix_K", "load_power_MW")},
    "b_vs_c0278_max": {k: max((abs(r[f"b_vs_c0278_{k}"]) for r in rows if isinstance(r[f"b_vs_c0278_{k}"], float)), default=None) for k in ("dm_th", "dTs_K", "dTr_K", "dHS1_MW")},
    "bt_vs_c0278_max": {k: max((abs(r[f"bt_vs_c0278_{k}"]) for r in rows if isinstance(r[f"bt_vs_c0278_{k}"], float)), default=None) for k in ("dm_th", "dTs_K", "dTr_K", "dHS1_MW")},
    "both_b_and_c_converged": sum(1 for r in rows if str(r["b_class"]).startswith("OK") and r["c0278_status"] == "converged"),
}
S["groups"]["FAIL"] = fs

# ------------------------------------------------------------------ REG30
rows = []
for x in sel["REG30"]:
    L = {v: load_leg("REG30", v, x) for v in ("a", "ai", "b", "at", "bt", "zg")}
    E = ev_load("REG30", x["run_id"])
    r = {"run_id": x["run_id"], "ts": x["ts"], "in_H": float(x["in_H"]), "tsscan_class": x["primary_class"]}
    for v in L:
        r[f"{v}_class"] = g(L[v], "primary_class"); r[f"{v}_Iter_H"] = g(L[v], "Iter_H"); r[f"{v}_HS1"] = g(L[v], "HS1_H")
    r["a_HS1_equal_tsscan"] = (abs(r["a_HS1"] - float(x["HS1_H"])) <= 1e-9 * max(1, abs(r["a_HS1"]))) if r["a_HS1"] is not None else None
    r["ai_bitwise_a"] = bitwise(L["a"], L["ai"])
    r["zg_bitwise_b"] = bitwise(L["b"], L["zg"])
    r["b_bitwise_a"] = bitwise(L["a"], L["b"])
    r["a_ever_flipped"] = (g(L["ai"], "instr", "max_nrev") or 0) > 0
    r["a_n_iter_negative_G"] = g(L["ai"], "instr", "n_iter_negative_G")
    r["b_n_iter_negative_G"] = g(L["b"], "instr", "n_iter_negative_G")
    r["a_final_reversed"] = " ".join(map(str, g(L["a"], "reversed_pipes_reported") or []))
    for nm, (p, q) in {"b_vs_a": ("b", "a"), "bt_vs_at": ("bt", "at"), "at_vs_a": ("at", "a"), "bt_vs_b": ("bt", "b")}.items():
        dd = diff(L[p], L[q])
        for k, v in dd.items():
            r[f"{nm}_{k}"] = v
    for v in ("a", "b", "at", "bt"):
        cm = g(E, "cmp", v, "vs_c0278") or {}
        r[f"{v}_vs_c0278_dm_th"] = cm.get("max_dm_th"); r[f"{v}_vs_c0278_dTs_K"] = cm.get("max_dTs_K")
        r[f"{v}_vs_c0278_dHS1_MW"] = cm.get("dHS1_restored_MW")
    r["c_status"] = g(E, "exact", "status"); r["c_outer_it"] = g(E, "exact", "outer_iterations")
    r["c_newton_steps"] = g(E, "exact", "hydraulic", "newton_steps"); r["c_wall_s"] = g(E, "exact", "wall_s")
    r["c_HS1_exact"] = g(E, "exact", "HS1")
    r["a_wall_s"] = g(L["a"], "wall_s"); r["b_wall_s"] = g(L["b"], "wall_s")
    rows.append(r)
cols = list(dict.fromkeys(k for r in rows for k in r))
with open(os.path.join(out, "regression_table.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(rows)


def mx(rows, k):
    v = [abs(r[k]) for r in rows if isinstance(r.get(k), float)]
    return max(v) if v else None


rs = {"n": len(rows),
      "a_OK": sum(1 for r in rows if str(r["a_class"]).startswith("OK")),
      "a_HS1_equal_tsscan": sum(1 for r in rows if r["a_HS1_equal_tsscan"]),
      "ai_bitwise_a": sum(1 for r in rows if r["ai_bitwise_a"]),
      "b_OK": sum(1 for r in rows if str(r["b_class"]).startswith("OK")),
      "b_bitwise_a": sum(1 for r in rows if r["b_bitwise_a"]),
      "a_ever_flipped": sum(1 for r in rows if r["a_ever_flipped"]),
      "a_negative_G_any": sum(1 for r in rows if (r["a_n_iter_negative_G"] or 0) > 0),
      "zg_bitwise_b": sum(1 for r in rows if r["zg_bitwise_b"]),
      "at_OK": sum(1 for r in rows if str(r["at_class"]).startswith("OK")),
      "bt_OK": sum(1 for r in rows if str(r["bt_class"]).startswith("OK")),
      "Iter_H": {v: [r[f"{v}_Iter_H"] for r in rows] for v in ("a", "b", "at", "bt")},
      "b_vs_a_max": {k: mx(rows, f"b_vs_a_{k}") for k in ("dm_th", "dTs_K", "dTr_K", "dHS1_MW")},
      "bt_vs_at_max": {k: mx(rows, f"bt_vs_at_{k}") for k in ("dm_th", "dTs_K", "dTr_K", "dHS1_MW")},
      "at_vs_a_max": {k: mx(rows, f"at_vs_a_{k}") for k in ("dm_th", "dTs_K", "dTr_K", "dHS1_MW")},
      "vs_c0278_max": {v: {k: mx(rows, f"{v}_vs_c0278_{k}") for k in ("dm_th", "dTs_K", "dHS1_MW")} for v in ("a", "b", "at", "bt")},
      "c_converged": sum(1 for r in rows if r["c_status"] == "converged"),
      "c_outer_it_range": [min(r["c_outer_it"] for r in rows if r["c_outer_it"]), max(r["c_outer_it"] for r in rows if r["c_outer_it"])],
      }
S["groups"]["REG30"] = rs

# ------------------------------------------------------------------ ZERO5
rows = []
for x in sel["ZERO5"]:
    L = {v: load_leg("ZERO5", v, x) for v in ("a", "b", "zg", "zgt")}
    En, Ep = ev_load("ZERO5", x["run_id"] + "_none"), ev_load("ZERO5", x["run_id"] + "_prune")
    r = {"run_id": x["run_id"], "ts": x["ts"], "in_H": float(x["in_H"]), "n_zero_nodes": x["n_H_zero_nodes"], "tsscan_class": x["primary_class"]}
    for v in L:
        r[f"{v}_class"] = g(L[v], "primary_class"); r[f"{v}_Iter_H"] = g(L[v], "Iter_H"); r[f"{v}_HS1"] = g(L[v], "HS1_H")
        r[f"{v}_HS1_restored"] = g(L[v], "HS1_restored"); r[f"{v}_Ts_min_active"] = g(L[v], "Ts_min_active")
    r["c_none_status"] = g(En, "exact", "status"); r["c_none_error"] = g(En, "exact", "error")
    r["c_prune_status"] = g(Ep, "exact", "status"); r["c_prune_n_pruned_nodes"] = len(g(Ep, "exact", "pruned_nodes") or [])
    r["c_prune_outer_it"] = g(Ep, "exact", "outer_iterations"); r["c_prune_HS1_nodal"] = g(Ep, "exact", "HS1")
    r["c_prune_HS1_exact"] = g(Ep, "exact", "residuals", "HS1_exact"); r["c_prune_Ts_min"] = g(Ep, "exact", "Ts_min")
    r["c_prune_Tr_min"] = g(Ep, "exact", "Tr_min"); r["c0278_prune_HS1"] = g(Ep, "c0278", "HS1")
    r["c_prune_max_res_K"] = max([abs(g(Ep, "exact", "residuals", k) or 0) for k in ("supply_mix_K", "return_mix_K")])
    r["c_prune_reversed"] = " ".join(map(str, g(Ep, "exact", "reversed_pipes") or []))
    for v in ("zg", "zgt", "b"):
        cm = g(Ep, "cmp", v, "vs_c0278") or {}
        r[f"{v}_vs_c0278prune_dm_th"] = cm.get("max_dm_th"); r[f"{v}_vs_c0278prune_dTs_K"] = cm.get("max_dTs_K")
        r[f"{v}_vs_c0278prune_dTr_K"] = cm.get("max_dTr_K"); r[f"{v}_vs_c0278prune_dHS1_restored"] = cm.get("dHS1_restored_MW")
        r[f"{v}_vs_c0278prune_dHS1_legacyformula"] = cm.get("dHS1_legacy_formula_MW")
    rows.append(r)
cols = list(dict.fromkeys(k for r in rows for k in r))
with open(os.path.join(out, "zero5_table.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(rows)
S["groups"]["ZERO5"] = {"n": len(rows), "rows": rows}

# ------------------------------------------------------------------ ZEROALL (clean-room only)
rows = []
for x in sel["ZEROALL"]:
    En, Ep = ev_load("ZEROALL", x["run_id"] + "_none"), ev_load("ZEROALL", x["run_id"] + "_prune")
    r = {"run_id": x["run_id"], "ts": x["ts"], "in_H": float(x["in_H"]), "n_zero_nodes": int(x["n_H_zero_nodes"]),
         "tsscan_class": x["primary_class"],
         "none_status": g(En, "exact", "status"), "prune_status": g(Ep, "exact", "status"),
         "prune0278_status": g(Ep, "c0278", "status"),
         "n_pruned_nodes": len(g(Ep, "exact", "pruned_nodes") or []), "outer_it": g(Ep, "exact", "outer_iterations"),
         "newton_steps": g(Ep, "exact", "hydraulic", "newton_steps"),
         "HS1_nodal": g(Ep, "exact", "HS1"), "HS1_exact": g(Ep, "exact", "residuals", "HS1_exact"),
         "Ts_min": g(Ep, "exact", "Ts_min"), "Tr_min": g(Ep, "exact", "Tr_min"), "n_reversed": g(Ep, "exact", "n_reversed"),
         "max_mix_res_K": max([abs(g(Ep, "exact", "residuals", k) or 0) for k in ("supply_mix_K", "return_mix_K")]) if Ep else None,
         "cont_kgs": g(Ep, "exact", "residuals", "cont_kgs"), "wall_s": g(Ep, "exact", "wall_s")}
    rows.append(r)
if rows:
    cols = list(rows[0].keys())
    with open(os.path.join(out, "zeroall_table.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(rows)
    conv = [r for r in rows if r["prune_status"] == "converged"]
    S["groups"]["ZEROALL"] = {
        "n": len(rows), "none_converged": sum(1 for r in rows if r["none_status"] == "converged"),
        "prune_converged": len(conv), "prune0278_converged": sum(1 for r in rows if r["prune0278_status"] == "converged"),
        "HS1_nodal_range": [min(r["HS1_nodal"] for r in conv), max(r["HS1_nodal"] for r in conv)] if conv else None,
        "HS1_exact_range": [min(r["HS1_exact"] for r in conv), max(r["HS1_exact"] for r in conv)] if conv else None,
        "HS1_negative": sum(1 for r in conv if r["HS1_nodal"] < 0),
        "Ts_min_range": [min(r["Ts_min"] for r in conv), max(r["Ts_min"] for r in conv)] if conv else None,
        "outer_it_range": [min(r["outer_it"] for r in conv), max(r["outer_it"] for r in conv)] if conv else None,
        "max_mix_res_K": max(r["max_mix_res_K"] for r in conv) if conv else None,
        "n_pruned_nodes_counts": {str(k): sum(1 for r in rows if r["n_pruned_nodes"] == k) for k in sorted({r["n_pruned_nodes"] for r in rows})},
        "not_converged": [(r["run_id"], r["prune_status"]) for r in rows if r["prune_status"] != "converged"],
    }
# ------------------------------------------------------------------ extensions: HEAT503 (N04) and N108 (N04+ZG)
for G, v, suffix in (("HEAT503", "b", ""), ("N108", "zg", "_prune")):
    if G not in sel or not os.path.isdir(os.path.join(root, G)):
        continue
    rows = []
    for x in sel[G]:
        d = load_leg(G, v, x)
        E = ev_load(G, x["run_id"] + suffix)
        cm = (g(E, "cmp", v, "vs_c0278") or {}) if legok(d) else {}
        r = {"run_id": x["run_id"], "ts": x["ts"], "in_H": float(x["in_H"]), "tsscan_class": x["primary_class"],
             "tsscan_Iter_H": x["Iter_H"], "tsscan_HS1": x["HS1_H"],
             f"{v}_class": g(d, "primary_class"), f"{v}_Iter_H": g(d, "Iter_H"), f"{v}_HS1": g(d, "HS1_H"),
             f"{v}_wall_s": g(d, "wall_s"), f"{v}_max_nrev": g(d, "instr", "max_nrev"),
             "c_status": g(E, "exact", "status"), "c_outer_it": g(E, "exact", "outer_iterations"),
             "c_newton_steps": g(E, "exact", "hydraulic", "newton_steps"), "c_wall_s": g(E, "exact", "wall_s"),
             "c_HS1": g(E, "exact", "HS1"), "c0278_HS1": g(E, "c0278", "HS1"), "c_Ts_min": g(E, "exact", "Ts_min"),
             "dm_th_vs_c0278": cm.get("max_dm_th"), "dTs_K_vs_c0278": cm.get("max_dTs_K"), "dHS1_vs_c0278": cm.get("dHS1_restored_MW")}
        # same-host same-variant determinism against the FAIL/REG30 copies of the same timestamp
        for G2 in ("FAIL", "REG30"):
            if any(y["run_id"] == x["run_id"] for y in sel[G2]) and v == "b":
                r["bitwise_vs_" + G2] = bitwise(d, load_leg(G2, "b", x)) if legok(d) else (
                    g(d, "primary_class") == g(load_leg(G2, "b", x), "primary_class"))
        rows.append(r)
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(out, f"{G.lower()}_table.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows(rows)
    ok_v = [r for r in rows if str(r[f"{v}_class"]).startswith("OK")]
    tsok = [r for r in rows if str(r["tsscan_class"]).startswith("OK")]
    it = sorted(r[f"{v}_Iter_H"] for r in ok_v)
    S["groups"][G] = {
        "n": len(rows), "variant": v,
        "tsscan_converged": len(tsok),
        f"{v}_converged_OK": len(ok_v),
        f"{v}_class_counts": {c: sum(1 for r in rows if r[f"{v}_class"] == c) for c in sorted({str(r[f'{v}_class']) for r in rows})},
        f"{v}_failed": [(r["run_id"], r[f"{v}_class"]) for r in rows if not str(r[f"{v}_class"]).startswith("OK")],
        "tsscan_converged_but_variant_failed": [r["run_id"] for r in tsok if not str(r[f"{v}_class"]).startswith("OK")],
        f"{v}_Iter_H_min_median_max": [it[0], it[len(it) // 2], it[-1]] if it else None,
        "c_converged": sum(1 for r in rows if r["c_status"] == "converged"),
        "c_outer_it_min_median_max": (lambda a: [a[0], a[len(a) // 2], a[-1]])(sorted(r["c_outer_it"] for r in rows if r["c_outer_it"])),
        "c_newton_min_median_max": (lambda a: [a[0], a[len(a) // 2], a[-1]])(sorted(r["c_newton_steps"] for r in rows if r["c_newton_steps"])),
        "c_wall_s_median_max": (lambda a: [a[len(a) // 2], a[-1]])(sorted(r["c_wall_s"] for r in rows if r["c_wall_s"])),
        f"{v}_wall_s_median_OK": (lambda a: a[len(a) // 2] if a else None)(sorted(r[f"{v}_wall_s"] for r in ok_v if r[f"{v}_wall_s"])),
        "max_dm_th_vs_c0278": mx(rows, "dm_th_vs_c0278"), "max_dTs_K_vs_c0278": mx(rows, "dTs_K_vs_c0278"),
        "max_dHS1_vs_c0278": mx(rows, "dHS1_vs_c0278"),
        "bitwise_vs_FAIL_REG30": {k: [sum(1 for r in rows if r.get(k)), sum(1 for r in rows if k in r)] for k in ("bitwise_vs_FAIL", "bitwise_vs_REG30")},
    }
json.dump(S, open(os.path.join(out, "hf_summary.json"), "w", encoding="utf-8"), indent=1, default=str)
print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in S["groups"].items()}, indent=1, default=str))
