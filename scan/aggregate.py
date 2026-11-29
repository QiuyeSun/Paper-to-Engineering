"""Aggregate scan summaries into a compact CSV, summary tables (JSON + markdown) and figures.

usage: python -I aggregate.py <summaries_root> <out_dir>
  <summaries_root>/<set>/<run_id>/summary.json  (as written by summarize_one.py; other files not needed)
Only numpy/matplotlib/csv/json are used (runs on the servers and on the local machine).
"""
import csv
import datetime as dt
import glob
import json
import math
import os
import sys
from collections import Counter, OrderedDict

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

root, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
FIXED_HEAT = 10.0 + 10.001  # CCHP heat 10 MW (Hdata nodeH(104,4)) + HS2 10.001 MW (Hdata nodeH(51,4)), fixed dispatch

S = []
for f in sorted(glob.glob(os.path.join(root, "*", "*", "summary.json"))):
    s = json.load(open(f, encoding="utf-8"))
    s.pop("run_dir", None)
    S.append(s)
print("summaries:", len(S))


def num(v):
    if v is None or v == "":
        return float("nan")
    if isinstance(v, bool):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


for s in S:
    t = dt.datetime.strptime(s["ts"], "%Y-%m-%d %H:%M")
    s["month"] = t.month
    s["doy"] = t.timetuple().tm_yday
    s["hour_f"] = t.hour + t.minute / 60
    s["heat_margin_vs_fixed"] = num(s.get("in_H")) - FIXED_HEAT  # < 0: fixed CCHP+HS2 heat exceeds demand
    s["heat_surplus"] = bool(s["heat_margin_vs_fixed"] < 0)
    s["solved"] = s.get("primary_class") in ("OK", "OK_WITH_LIMIT_VIOLATIONS")
    # per-network status (one-pass coupling: cold -> CCHP -> electric/gas; heat results feed nothing downstream,
    # so electric and gas results stay meaningful when only the heat loop failed) [F MAIN.m:109-552]
    nf = s.get("nonfinite") or ""
    ws = bool(s.get("ws_saved"))
    bs = (s.get("bad_state") or "").split(",")
    s["net_cold"] = "n/a" if not ws else ("nonfinite" if "cold:" in nf else ("cap" if s.get("cap_C") else ("bad" if "cold" in bs else "ok")))
    s["net_heat"] = "n/a" if not ws else ("nonfinite" if "heat:" in nf else ("cap" if s.get("cap_H") else ("bad" if "heat" in bs else "ok")))
    s["net_cchp"] = "n/a" if not ws else ("nonfinite" if "cchp:" in nf else ("bad" if s["net_cold"] != "ok" else "ok"))
    s["net_elec"] = "n/a" if not ws else ("nonfinite" if "electric:" in nf else ("fail" if s.get("mp_success") == 0 else
                                                                                ("bad" if "electric" in bs else "ok")))
    s["net_gas"] = "n/a" if not ws else ("nonfinite" if "gas:" in nf else ("bad" if "gas" in bs else "ok"))
    # failure mechanism (descriptive; from failure origin, heat balance of the fixed dispatch and zero-demand nodes)
    s["n_H_zero_nodes"] = len([x for x in (s.get("in_H_zero_nodes") or "").split(",") if x])
    if s["solved"]:
        mech = ""
    elif s.get("failure_origin") in ("cold", "cchp"):
        mech = "COLD_CCHP_PATH"
    elif s.get("failure_origin") == "heat":
        z = s["n_H_zero_nodes"] > 0
        if s["heat_surplus"]:
            mech = "HEAT_SURPLUS+ZERO_LOAD_NODES" if z else "HEAT_SURPLUS_ONLY"
        else:
            mech = "HEAT_ZERO_LOAD_NODE" if z else "HEAT_OTHER"
    else:
        mech = (s.get("failure_origin") or s.get("primary_class") or "").upper().replace(" ", "_")
    s["failure_mechanism"] = mech
    s["taxonomy_class_strict"] = s.get("taxonomy_class")
    # DEFERRED_CCHP_CASE only where the failure originates in the cold network / CCHP coupling (strict reading).
    s["taxonomy_class"] = "DEFERRED_CCHP_CASE" if mech == "COLD_CCHP_PATH" else s.get("primary_class")
    # candidate (not attributable): heat-loop failure while the fixed CCHP heat 10 MW (+ HS2 10.001 MW) exceeds demand
    s["candidate_deferred_cchp"] = mech.startswith("HEAT_SURPLUS")

COLS = ["run_id", "set", "ts", "wtpv", "q_rule", "note", "host", "taxonomy_class", "primary_class", "failure_origin",
        "failure_mechanism", "candidate_deferred_cchp", "n_H_zero_nodes", "taxonomy_class_strict", "net_cold", "net_heat", "net_cchp", "net_elec", "net_gas", "exit_code", "timed_out", "wall_s", "mp_success", "mp_iterations", "Iter_C", "err_C", "cap_C",
        "Iter_H", "err_H", "cap_H", "Iter_G", "err_G", "gas_loop_exit_by_nan", "nonfinite", "n_warnings",
        "warn_singular", "octave_error", "in_P", "in_Q", "in_H", "in_G", "in_C", "in_WT", "in_WT1", "in_PV", "in_netE",
        "heat_margin_vs_fixed", "in_H_zero_nodes", "in_G_zero_nodes", "in_P_zero_nodes", "in_C_zero_nodes", "bad_state", "heat_balance_MW", "heat_T_out_of_bounds", "cold_balance_MW",
        "cold_T_out_of_bounds", "gas_balance_m3h", "V_min", "V_min_at", "V_max", "V_max_at", "gasP_min", "gasP_min_at", "gasP_max",
        "gasP_max_at", "TsH_min", "TsH_min_at", "TsH_max", "TrH_min", "TrH_max", "TsC_min", "TsC_max", "TrC_min",
        "TrC_max", "DS_P", "DS_Q", "DS_S", "GS1_G", "HS1_H", "HS2_H", "CCHP_C", "CCHP_E", "CCHP_G", "CCHP_H",
        "CCHPbus111_Q", "WT1ES7bus19_P", "WT1bus19_Q", "P2G_G", "loss_P", "loss_Q", "load_P_total", "load_Q_total",
        "max_line_loading", "max_line_loading_at", "n_lines_over", "lines_over", "n_V_low", "n_V_high", "n_gasP_low",
        "n_gasP_high", "flag_DS_over", "flag_GS1_over", "flag_HS1_over", "flag_CCHP_over", "gen_Q_limit_viol",
        "flag_DS_reverse", "flag_TsH_above_source", "heat_pipes_reversed", "cold_pipes_negative",
        "gas_pipes_reversed", "violations", "violations_excl_lines"]


def fmt(v):
    if isinstance(v, float):
        if math.isnan(v):
            return ""
        return f"{v:.10g}"
    return v


COMPACT = ["run_id", "set", "ts", "wtpv", "q_rule", "host", "taxonomy_class", "primary_class", "failure_origin",
           "failure_mechanism", "candidate_deferred_cchp", "net_heat", "exit_code", "wall_s", "mp_success", "mp_iterations",
           "Iter_C", "cap_C", "Iter_H", "cap_H", "Iter_G", "nonfinite_any", "in_P", "in_Q", "in_H", "in_G", "in_C", "in_WT",
           "in_PV", "n_H_zero_nodes", "V_min", "V_max", "gasP_min", "gasP_max", "TsH_min", "TsH_max", "TrH_min", "TrH_max",
           "DS_P", "DS_Q", "GS1_G", "HS1_H", "CCHP_C", "CCHP_E", "CCHP_G", "loss_P", "max_line_loading",
           "max_line_loading_at", "n_lines_over", "violations"]
for s in S:
    s["nonfinite_any"] = bool(s.get("nonfinite"))
for name, cols in (("runs.csv", COMPACT), ("runs_full.csv", COLS)):
    with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for s in sorted(S, key=lambda x: (x["set"], x["ts"])):
            w.writerow([fmt(s.get(c, "")) for c in cols])

SETS = [x for x in ("V0", "V1", "A25", "B26", "A25q1", "C25", "C26", "D25") if any(s["set"] == x for s in S)]
CLASSES = ["OK", "OK_WITH_LIMIT_VIOLATIONS", "SILENT_BAD_STATE", "SILENT_ITER_CAP", "NAN", "MATPOWER_FAIL", "TIMEOUT",
           "CRASH", "DEFERRED_CCHP_CASE"]
T = OrderedDict()
T["n_runs"] = {k: sum(s["set"] == k for s in S) for k in SETS}
T["taxonomy_counts"] = {k: dict(Counter(s["taxonomy_class"] for s in S if s["set"] == k)) for k in SETS}
T["primary_counts"] = {k: dict(Counter(s["primary_class"] for s in S if s["set"] == k)) for k in SETS}
T["failure_origin_counts"] = {k: dict(Counter((s["primary_class"], s.get("failure_origin", "")) for s in S
                                              if s["set"] == k and not s["solved"])) for k in SETS}
T["failure_origin_counts"] = {k: {f"{a}|{b}": c for (a, b), c in v.items()} for k, v in T["failure_origin_counts"].items()}

viol_keys = ["line_over", "V_low", "V_high", "gasP_low", "gasP_high", "DS_cap", "GS1_cap", "HS1_cap", "CCHP_cap", "gen_Q"]
NET_OF = {"line_over": "net_elec", "V_low": "net_elec", "V_high": "net_elec", "DS_cap": "net_elec", "gen_Q": "net_elec",
          "CCHP_cap": "net_cchp", "gasP_low": "net_gas", "gasP_high": "net_gas", "GS1_cap": "net_gas", "HS1_cap": "net_heat",
          "DS_reverse": "net_elec"}
T["violation_freq_by_network"] = {}
for k in SETS:
    rows = [s for s in S if s["set"] == k]
    d = {}
    for v in viol_keys + ["DS_reverse"]:
        ok = [s for s in rows if s[NET_OF[v]] == "ok"]
        if v == "DS_reverse":
            n = sum(bool(s.get("flag_DS_reverse")) for s in ok)
        else:
            n = sum(v in (s.get("violations") or "").split(",") for s in ok)
        d[v] = dict(n=n, of=len(ok), pct=(100.0 * n / len(ok)) if ok else None)
    T["violation_freq_by_network"][k] = d
T["solved_split"] = {k: dict(solved=sum(x["solved"] for x in S if x["set"] == k),
                             solved_no_violation_except_lines=sum(x["solved"] and not x.get("violations_excl_lines")
                                                                  for x in S if x["set"] == k),
                             solved_no_violation_at_all=sum(x["solved"] and not x.get("violations") for x in S if x["set"] == k))
                      for k in SETS}
T["network_status"] = {k: {net: dict(Counter(s[net] for s in S if s["set"] == k)) for net in
                           ("net_cold", "net_heat", "net_cchp", "net_elec", "net_gas")} for k in SETS}
T["mechanism_counts"] = {k: dict(Counter(s["failure_mechanism"] for s in S if s["set"] == k and not s["solved"])) for k in SETS}
T["mechanism_x_class"] = {k: {f"{a}|{b}": c for (a, b), c in Counter((s["failure_mechanism"], s["primary_class"]) for s in S
                                                                      if s["set"] == k and not s["solved"]).items()} for k in SETS}
# outcome vs (surplus, zero-load node) for runs with heat demand >= 4 MW and all runs
T["outcome_vs_conditions"] = {}
for k in SETS:
    rows = [s for s in S if s["set"] == k]
    T["outcome_vs_conditions"][k] = {f"surplus={a},zero_nodes={b}": dict(Counter(s["primary_class"] for s in rows if s["heat_surplus"] == a and (s["n_H_zero_nodes"] > 0) == b))
                                     for a in (False, True) for b in (False, True)}
T["taxonomy_strict_counts"] = {k: dict(Counter(s["taxonomy_class_strict"] for s in S if s["set"] == k)) for k in SETS}

# heat-surplus association (failures vs fixed CCHP+HS2 heat exceeding the heat demand)
T["heat_surplus_vs_class"] = {}
for k in SETS:
    rows = [s for s in S if s["set"] == k]
    T["heat_surplus_vs_class"][k] = {
        "surplus": dict(Counter(s["primary_class"] for s in rows if s["heat_surplus"])),
        "no_surplus": dict(Counter(s["primary_class"] for s in rows if not s["heat_surplus"])),
    }


def stats(vals):
    a = np.array([num(v) for v in vals], float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None
    return dict(n=int(a.size), min=float(a.min()), p5=float(np.percentile(a, 5)), median=float(np.median(a)),
                p95=float(np.percentile(a, 95)), max=float(a.max()))


RANGE_KEYS = ["V_min", "V_max", "gasP_min", "gasP_max", "TsH_min", "TrH_min", "TsC_min", "DS_P", "DS_Q", "GS1_G", "HS1_H",
              "CCHP_C", "CCHP_E", "CCHP_G", "WT1bus19_Q", "loss_P", "max_line_loading", "n_lines_over", "Iter_C", "Iter_H",
              "Iter_G", "wall_s", "in_H", "in_P", "in_netE"]
T["ranges_solved"] = {k: {r: stats([s.get(r) for s in S if s["set"] == k and s["solved"]]) for r in RANGE_KEYS} for k in SETS}
NET_KEY = {"V_min": "net_elec", "V_max": "net_elec", "DS_P": "net_elec", "DS_Q": "net_elec", "WT1bus19_Q": "net_elec",
           "loss_P": "net_elec", "max_line_loading": "net_elec", "n_lines_over": "net_elec", "gasP_min": "net_gas",
           "gasP_max": "net_gas", "GS1_G": "net_gas", "Iter_G": "net_gas", "TsH_min": "net_heat", "TrH_min": "net_heat",
           "HS1_H": "net_heat", "Iter_H": "net_heat", "TsC_min": "net_cold", "CCHP_C": "net_cold", "Iter_C": "net_cold",
           "CCHP_E": "net_cchp", "CCHP_G": "net_cchp"}
T["ranges_by_network_ok"] = {k: {r: stats([s.get(r) for s in S if s["set"] == k and s[NET_KEY[r]] == "ok"]) for r in NET_KEY}
                             for k in SETS}
T["wall_all"] = {k: stats([s.get("wall_s") for s in S if s["set"] == k]) for k in SETS}
T["iter_all"] = {k: {r: dict(Counter(int(num(s.get(r))) if math.isfinite(num(s.get(r))) else -1 for s in S if s["set"] == k))
                     for r in ("Iter_C", "Iter_H", "Iter_G", "mp_iterations")} for k in SETS}

# heat-loop outcome by heat-demand band, unique timestamps (heat inputs/results do not depend on WT/PV or Q,
# so C25/C26 and A25/B26/A25q1 share heat outcomes; one record per timestamp, preference D25 > C25 > A25 > others)
pref = {"D25": 0, "C25": 1, "A25": 2, "C26": 3, "B26": 4, "A25q1": 5}
uniq = {}
for s in S:
    if s["set"] not in pref:
        continue
    if s["ts"] not in uniq or pref[s["set"]] < pref[uniq[s["ts"]]["set"]]:
        uniq[s["ts"]] = s
BINS = [(-1, 5), (5, 18), (18, 19), (19, 19.5), (19.5, 20.001), (20.001, 20.5), (20.5, 21), (21, 22), (22, 25), (25, 30), (30, 60)]
T["heat_band_unique_ts"] = []
for lo, hi in BINS:
    rr = [s for s in uniq.values() if lo <= num(s["in_H"]) < hi]
    T["heat_band_unique_ts"].append(dict(band=f"[{lo}, {hi})", n=len(rr), heat_status=dict(Counter(s["net_heat"] for s in rr)),
                                         iter_H=stats([s.get("Iter_H") for s in rr if s["net_heat"] == "ok"]),
                                         HS1=stats([s.get("HS1_H") for s in rr if s["net_heat"] == "ok"])))
# heat-identity check: same timestamp, different WT/PV/Q -> identical heat results?
pairs = {}
for s in S:
    if s["set"] in ("V0", "V1"):  # rounded Demo-precision inputs, not comparable
        continue
    pairs.setdefault(s["ts"], []).append(s)
diffs = []
for t, L in pairs.items():
    hs = [(x["set"], x.get("host", ""), x.get("HS1_H"), x.get("TsH_min"), x.get("Iter_H"), x.get("primary_class")) for x in L]
    if len({(h[2], h[3], h[4]) for h in hs}) > 1:
        same_host = len({h[1] for h in hs}) == 1
        diffs.append(dict(ts=t, same_host=same_host, solved_any=any(x["net_heat"] == "ok" for x in L), runs=hs))
T["heat_identical_across_sets"] = dict(
    n_ts_multi=sum(len(L) > 1 for L in pairs.values()), n_differing=len(diffs),
    n_differing_same_host=sum(d["same_host"] for d in diffs),
    n_differing_class=sum(len({r[5] for r in d["runs"]}) > 1 for d in diffs),
    examples=diffs[:8])

# which lines are over their Table B1 rating, and how often (runs with a solved electric network)
T["line_over_freq"] = {}
for k in SETS:
    ok = [x for x in S if x["set"] == k and x["net_elec"] == "ok"]
    c = Counter(l for x in ok for l in (x.get("lines_over") or "").split(",") if l)
    T["line_over_freq"][k] = dict(n=len(ok), top=c.most_common(12),
                                  max_loading_at=dict(Counter(x.get("max_line_loading_at") for x in ok).most_common(5)))
# generator Q-limit and source-capacity flags
T["flag_counts"] = {k: dict(gen_Q=dict(Counter(x.get("gen_Q_limit_viol") for x in S if x["set"] == k and x.get("gen_Q_limit_viol"))),
                            DS_over=sum(bool(x.get("flag_DS_over")) for x in S if x["set"] == k),
                            GS1_over=sum(bool(x.get("flag_GS1_over")) for x in S if x["set"] == k),
                            CCHP_over=sum(bool(x.get("flag_CCHP_over")) for x in S if x["set"] == k),
                            DS_reverse=sum(bool(x.get("flag_DS_reverse")) for x in S if x["set"] == k and x["net_elec"] == "ok"))
                     for k in SETS}

# paired comparisons on 2019-02-06 (same timestamp, one input changed)
def paired(a, b, keys):
    A = {x["ts"]: x for x in S if x["set"] == a}
    B = {x["ts"]: x for x in S if x["set"] == b}
    res = {}
    for k in keys:
        d = [num(B[t].get(k)) - num(A[t].get(k)) for t in A if t in B]
        d = np.array([x for x in d if math.isfinite(x)])
        res[k] = dict(n=int(d.size), mean=float(d.mean()) if d.size else None, min=float(d.min()) if d.size else None,
                      max=float(d.max()) if d.size else None, max_abs=float(np.abs(d).max()) if d.size else None)
    return res


PK = ["V_min", "DS_P", "DS_Q", "WT1bus19_Q", "loss_P", "max_line_loading", "n_lines_over", "GS1_G", "HS1_H", "CCHP_E", "gasP_min"]
T["paired_B26_minus_A25"] = paired("A25", "B26", PK)
T["paired_A25q1_minus_A25"] = paired("A25", "A25q1", PK)
T["paired_C26_minus_C25"] = paired("C25", "C26", PK)

# monthly failure counts (C sets)
T["monthly"] = {}
for k in ("C25", "C26"):
    if k not in SETS:
        continue
    T["monthly"][k] = {}
    for m in range(1, 13):
        rows = [s for s in S if s["set"] == k and s["month"] == m]
        T["monthly"][k][m] = dict(n=len(rows), failed=sum(not s["solved"] for s in rows),
                                  classes=dict(Counter(s["taxonomy_class"] for s in rows)),
                                  heat_surplus=sum(s["heat_surplus"] for s in rows),
                                  mean_in_H=float(np.mean([num(s["in_H"]) for s in rows])) if rows else None)
# extremes rows
T["extremes"] = [dict((c, s.get(c)) for c in ("run_id", "ts", "note", "taxonomy_class", "failure_origin", "V_min", "gasP_min",
                                               "DS_P", "GS1_G", "HS1_H", "CCHP_E", "max_line_loading", "in_H", "violations"))
                 for s in S if s["set"] in ("C25", "C26") and any(w in (s.get("note") or "") for w in ("max", "min", "peak", "paper"))]
json.dump(T, open(os.path.join(out, "summary_tables.json"), "w", encoding="utf-8"), indent=1, default=str)

# ----------------------------------------------------------------------------- figures
INK, INK2, MUTED, GRID = "#0b0b0b", "#52514e", "#898781", "#e1e0d9"
SER = {"A25": "#2a78d6", "B26": "#eb6834", "A25q1": "#1baf7a", "C25": "#2a78d6", "C26": "#eb6834"}
SER_LBL = {"A25": "2025 WT/PV, Q rule qs", "B26": "2026 WT/PV, Q rule qs", "A25q1": "2025 WT/PV, Q rule q1"}
CLS_STYLE = {  # status-like colours + distinct marker shapes (identity never by colour alone)
    "OK": ("#0ca30c", "o"), "OK_WITH_LIMIT_VIOLATIONS": ("#86b6ef", "o"), "SILENT_ITER_CAP": ("#ec835a", "s"),
    "SILENT_BAD_STATE": ("#eda100", "D"),
    "NAN": ("#d03b3b", "X"), "MATPOWER_FAIL": ("#6250d6", "*"), "TIMEOUT": ("#0b0b0b", "^"), "CRASH": ("#52514e", "v"),
    "DEFERRED_CCHP_CASE": ("#e87ba4", "P"),
}
plt.rcParams.update({"font.size": 9, "axes.edgecolor": "#c3c2b7", "axes.labelcolor": INK2, "xtick.color": MUTED,
                     "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False, "figure.facecolor": "#fcfcfb",
                     "axes.facecolor": "#fcfcfb", "legend.frameon": False, "font.family": "DejaVu Sans"})


NETK = {"DS_P": "net_elec", "DS_Q": "net_elec", "V_min": "net_elec", "max_line_loading": "net_elec", "GS1_G": "net_gas",
        "gasP_min": "net_gas", "HS1_H": "net_heat", "CCHP_E": "net_cchp"}


def series(setname, key):
    rows = sorted([s for s in S if s["set"] == setname], key=lambda x: x["ts"])
    net = NETK.get(key)
    x = np.array([s["hour_f"] for s in rows])
    good = [(s[net] == "ok") if net else s["solved"] for s in rows]
    y = np.array([num(s.get(key)) if g else np.nan for s, g in zip(rows, good)])
    bad = np.array([not g for g in good])
    return x, y, bad


def day_panel(ax, key, sets, ylabel, title, scale=1.0, hline=None, hlabel=None):
    for k in sets:
        if k not in SETS:
            continue
        x, y, bad = series(k, key)
        ax.plot(x, y * scale, color=SER[k], lw=2, label=SER_LBL[k])
        if bad.any():  # failed runs: marker on the x axis, colour of the series
            ax.scatter(x[bad], np.full(bad.sum(), 0.03), transform=ax.get_xaxis_transform(), marker="x", s=40,
                       color=SER[k], linewidths=1.5, zorder=4, clip_on=False)
    if hline is not None:
        ax.axhline(hline, color=INK2, lw=1, ls="--")
        if hlabel:
            ax.text(0.3, hline, hlabel, color=INK2, va="bottom", fontsize=8)
    ax.set_title(title, loc="left", color=INK, fontsize=10)
    ax.set_ylabel(ylabel)
    ax.set_xlim(0, 24)
    ax.set_xticks(range(0, 25, 3))


if any(k in SETS for k in ("A25", "B26")):
    fig, axs = plt.subplots(2, 2, figsize=(10, 6.2), sharex=True)
    day_panel(axs[0, 0], "DS_P", ["A25", "B26"], "MW", "Distribution station DS (slack) active power", hline=0)
    day_panel(axs[0, 1], "DS_Q", ["A25", "B26", "A25q1"], "Mvar", "DS reactive power")
    day_panel(axs[1, 0], "GS1_G", ["A25", "B26"], "m³/h", "Gas source GS1 (slack) supply")
    day_panel(axs[1, 1], "HS1_H", ["A25", "B26"], "MW", "Heat source HS1 (slack) output")
    for a in axs[1]:
        a.set_xlabel("hour of 2019-02-06")
    axs[0, 1].legend(loc="upper right", fontsize=8)
    fig.suptitle("Slack quantities over 2019-02-06 (derived entry, fixed Demo dispatch)", x=0.01, ha="left", color=INK)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig1_feb06_slacks.png"), dpi=130)
    plt.close(fig)

    fig, axs = plt.subplots(1, 3, figsize=(12, 3.6))
    day_panel(axs[0], "V_min", ["A25", "B26", "A25q1"], "p.u.", "Minimum bus voltage", hline=0.95, hlabel="Vmin 0.95")
    day_panel(axs[1], "max_line_loading", ["A25", "B26"], "% of Table B1 rating", "Maximum branch loading", scale=100,
              hline=100)
    day_panel(axs[2], "gasP_min", ["A25", "B26"], "kPa", "Minimum gas node pressure", hline=200, hlabel="0.2 MPa")
    for a in axs:
        a.set_xlabel("hour of 2019-02-06")
    axs[0].legend(loc="lower left", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig2_feb06_limits.png"), dpi=130)
    plt.close(fig)

csets = [k for k in ("C25", "C26") if k in SETS]
if csets:
    fig, axs = plt.subplots(len(csets), 1, figsize=(11, 3.3 * len(csets)), sharex=True, squeeze=False)
    for ax, k in zip(axs[:, 0], csets):
        rows = [s for s in S if s["set"] == k]
        present = [c for c in CLASSES if any(s["taxonomy_class"] == c for s in rows)]
        for c in present:
            rr = [s for s in rows if s["taxonomy_class"] == c]
            col, mk = CLS_STYLE[c]
            ax.scatter([s["doy"] for s in rr], [s["hour_f"] for s in rr], s=26, c=col, marker=mk, linewidths=0.4,
                       edgecolors="#fcfcfb", label=f"{c} ({len(rr)})", zorder=3)
        ax.set_ylim(-0.5, 24)
        ax.set_yticks(range(0, 25, 6))
        ax.set_ylabel("hour of day")
        ttl = {"C25": "2025 WT/PV", "C26": "2026 WT/PV"}[k]
        ax.set_title(f"Outcome map over 2019, stratified sample ({ttl}, n={len(rows)})", loc="left", color=INK, fontsize=10)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12 if k == csets[-1] else -0.06), ncol=4, fontsize=8)
    starts = [dt.date(2019, m, 1).timetuple().tm_yday for m in range(1, 13)]
    axs[-1, 0].set_xticks(starts)
    axs[-1, 0].set_xticklabels(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
    axs[-1, 0].set_xlim(0, 366)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig3_failure_map_2019.png"), dpi=130)
    plt.close(fig)

    # heat-loop outcome vs heat demand, unique timestamps, by condition (zero-demand heat nodes / fixed-heat surplus)
    pref4 = {"D25": 0, "C25": 1, "A25": 2, "C26": 3, "B26": 4, "A25q1": 5}
    u4 = {}
    for x in S:
        if x["set"] in pref4 and (x["ts"] not in u4 or pref4[x["set"]] < pref4[u4[x["ts"]]["set"]]):
            u4[x["ts"]] = x
    COND = [("no zero-demand node, no surplus", "#2a78d6", lambda x: not x["heat_surplus"] and x["n_H_zero_nodes"] == 0),
            ("zero-demand node(s), no surplus", "#eb6834", lambda x: not x["heat_surplus"] and x["n_H_zero_nodes"] > 0),
            ("surplus, no zero-demand node", "#1baf7a", lambda x: x["heat_surplus"] and x["n_H_zero_nodes"] == 0),
            ("surplus + zero-demand nodes", "#eda100", lambda x: x["heat_surplus"] and x["n_H_zero_nodes"] > 0)]
    fig, axs = plt.subplots(1, 2, figsize=(11.5, 4.4), gridspec_kw={"width_ratios": [1.25, 1]})
    rng = np.random.default_rng(1)
    for ax, (lo, hi) in zip(axs, ((-1, 52), (17.5, 23.5))):
        for lbl, col, f in COND:
            rr = [x for x in u4.values() if f(x) and lo <= num(x["in_H"]) <= hi]
            for okv, mk in ((True, "o"), (False, "X")):
                q = [x for x in rr if (x["net_heat"] == "ok") == okv]
                if not q:
                    continue
                y = [num(x.get("Iter_H")) + rng.uniform(-1.2, 1.2) for x in q]
                n_all = sum(1 for x in u4.values() if f(x) and (x["net_heat"] == "ok") == okv)
                ax.scatter([num(x["in_H"]) for x in q], y, s=24 if okv else 34, c=col, marker=mk, linewidths=0.4,
                           edgecolors="#fcfcfb", zorder=3,
                           label=(f"{lbl}: {'converged' if okv else 'failed'} ({n_all})") if ax is axs[0] else None)
        ax.axvline(FIXED_HEAT, color=INK2, lw=1, ls="--")
        ax.set_xlim(lo, hi)
        ax.set_xlabel("total heat load of the timestamp (MW)")
    axs[0].text(FIXED_HEAT + 0.5, 55, "fixed CCHP 10 MW + HS2 10.001 MW", color=INK2, fontsize=8, rotation=90, va="center")
    axs[0].set_ylabel("heat-loop iterations (jittered; cap 100)")
    axs[0].set_title(f"Heat-loop outcome vs heat demand ({len(u4)} unique timestamps)", loc="left", color=INK, fontsize=10)
    axs[1].set_title("Transition band 17.5-23.5 MW", loc="left", color=INK, fontsize=10)
    axs[0].legend(loc="center right", fontsize=7.5)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig4_heat_demand_vs_outcome.png"), dpi=130)
    plt.close(fig)

# violation frequencies
vs = [k for k in ("A25", "B26", "A25q1", "C25", "C26") if k in SETS]
if vs:
    keys = ["line_over", "V_low", "gasP_low", "DS_cap", "GS1_cap", "HS1_cap", "CCHP_cap", "gen_Q", "DS_reverse"]
    fig, ax = plt.subplots(figsize=(10, 3.8))
    width = 0.8 / len(vs)
    pal = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]
    for i, k in enumerate(vs):
        V = T["violation_freq_by_network"][k]
        vals = [V[x]["pct"] or 0.0 for x in keys]
        xs = np.arange(len(keys)) + (i - (len(vs) - 1) / 2) * width
        ax.bar(xs, vals, width=width * 0.92, color=pal[i], label=f"{k} (n={T['n_runs'][k]})", zorder=3)
    ax.set_xticks(np.arange(len(keys)))
    ax.set_xticklabels(["line > B1 rating", "V < 0.95", "gas P < 0.2 MPa", "DS > 63 MVA", "GS1 > 8000", "HS1 > 50 MW",
                        "CCHP > 20 MW", "gen Q limit", "DS reverse P"], fontsize=8)
    ax.set_ylabel("% of runs whose network solved")
    ax.set_ylim(0, 105)
    ax.set_title("Limit checks per network (only runs where that network has a finite, converged state)", loc="left", color=INK,
                 fontsize=10)
    ax.legend(fontsize=8, ncol=len(vs), loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig5_violation_frequencies.png"), dpi=130)
    plt.close(fig)
print("done", out)
