#!/usr/bin/env python3
"""Determinism and timing of repeated legacy abc=1 runs (outputs of run_det.sh / startup_timing.sh).

Usage: determinism_report.py --out OUT_DIR --ref R1=legacy_ws.mat [--ref V00=...]
          --group efts_default=DIR1,DIR2,... --group efts_1thread=... ...
          [--startup host=startup.json ...] [--env host=env.txt ...]
Each DIR is a run directory holding legacy_ws.mat, process_wall.json, time_v.txt, octave.log.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics as st
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ies134post.determinism import compare_runs, normalized_log, numeric_vars, run_record  # noqa: E402
from ies134post.exports import write_csv  # noqa: E402
from ies134post.textio import write_text  # noqa: E402

KEY = ["Results_E_bus", "Results_E_branch", "Results_G_node", "Results_G_pipe", "Results_H_node",
       "Results_H_pipe", "Results_C_node", "Results_C_pipe", "HS1_H", "GS1_G", "CCHP_E", "CCHP_G", "CCHP_C",
       "DS_P_E", "DS_Q_E", "Iter_C", "Iter_H", "Iter_G", "I_ERROR_G", "MAX_mERROR_H", "MAX_mERROR_C"]

# §5.1 printed quantities and their printed precision (decimals) -> (array, row, col) or scalar
PRINTED = {
    "V_min_pu": (lambda N: N["Results_E_bus"][:, 1].min(), 3),
    "P_gas_min_kPa": (lambda N: N["Results_G_node"][:, 1].min(), 1),
    "P_gas_max_kPa": (lambda N: N["Results_G_node"][:, 1].max(), 1),
    "Ts_heat_min": (lambda N: N["Results_H_node"][:, 1].min(), 2),
    "Tr_heat_min": (lambda N: N["Results_H_node"][:, 2].min(), 2),
    "Ts_cold_min": (lambda N: N["Results_C_node"][:, 1].min(), 2),
    "DS_P": (lambda N: float(N["DS_P_E"].ravel()[0]), 4),
    "DS_Q": (lambda N: float(N["DS_Q_E"].ravel()[0]), 4),
    "CCHP_E": (lambda N: float(N["CCHP_E"].ravel()[0]), 3),
    "CCHP_G": (lambda N: float(N["CCHP_G"].ravel()[0]), 1),
    "CCHP_C": (lambda N: float(N["CCHP_C"].ravel()[0]), 3),
    "GS1": (lambda N: float(N["GS1_G"].ravel()[0]), 0),
    "HS1": (lambda N: float(N["HS1_H"].ravel()[0]), 3),
    "heat_loss_reported": (lambda N: float(N["Q_loss_H"].sum()), 3),
    "P_loss": (lambda N: float(N["Results_E_branch"][:, 7].sum()), 3),
    "Q_loss": (lambda N: float(N["Results_E_branch"][:, 8].sum()), 2),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--group", action="append", default=[])
    ap.add_argument("--startup", action="append", default=[])
    ap.add_argument("--env", action="append", default=[])
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    groups, paths, recs = {}, {}, []
    for r in a.ref:
        lbl, p = r.split("=", 1)
        paths[lbl] = Path(p)
        groups.setdefault("reference_" + lbl, []).append(lbl)
    for g in a.group:
        gname, dirs = g.split("=", 1)
        for d in dirs.split(","):
            d = Path(d)
            lbl = d.name
            paths[lbl] = d / "legacy_ws.mat"
            groups.setdefault(gname, []).append(lbl)
            rec = run_record(d)
            rec.update({"run": lbl, "group": gname})
            recs.append(rec)

    # ---- timing table
    startup = {}
    for s in a.startup:
        host, p = s.split("=", 1)
        startup[host] = json.loads(Path(p).read_text(encoding="utf-8"))
    cols = ["run", "group", "process_wall_s", "legacy_wall_s", "outside_MAIN_s", "runpf_et_s", "user_s", "sys_s",
            "cpu_pct", "max_rss_kb", "Iter_C", "Iter_H", "Iter_G", "loadavg_1min_before", "exit"]
    rows = []
    for r in recs:
        r["outside_MAIN_s"] = round(r["process_wall_s"] - r["legacy_wall_s"], 3)
        rows.append([str(round(r[c], 6)) if isinstance(r.get(c), float) else r.get(c, "") for c in cols])
    write_csv(out / "run_table.csv", cols, rows,
              ["process_wall_s: whole octave process (shell clock); legacy_wall_s: tic/toc around eval(MAIN.m up to "
               "'%% plot and bar') inside the runner; outside_MAIN_s = start-up + MATPOWER addpath + workspace "
               "sanitise/save + exit."])
    timing = {}
    for g in groups:
        rr = [r for r in recs if r["group"] == g]
        if not rr:
            continue
        def ms(key):
            v = [r[key] for r in rr]
            return {"mean": round(st.mean(v), 3), "sd": round(st.stdev(v), 3) if len(v) > 1 else 0.0,
                    "min": round(min(v), 3), "max": round(max(v), 3), "n": len(v)}
        timing[g] = {k: ms(k) for k in ("process_wall_s", "legacy_wall_s", "outside_MAIN_s", "user_s", "cpu_pct")}
        timing[g]["runpf_et_s"] = ms("runpf_et_s")

    # ---- bitwise comparison
    res = compare_runs(paths)
    # hash classes over the key result arrays
    H = {}
    for lbl, p in paths.items():
        N = numeric_vars(p)
        H[lbl] = {k: hashlib.sha256(np.ascontiguousarray(N[k]).tobytes()).hexdigest()[:16] for k in KEY if k in N}
    cls_rows = []
    for k in KEY:
        sig = {}
        for lbl in paths:
            sig.setdefault(H[lbl].get(k), []).append(lbl)
        cls_rows.append([k, len(sig)] + [" ".join(v) for v in sig.values()])
    with open(out / "hash_classes_key_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["variable", "n_classes", "class_members..."])
        w.writerows(cls_rows)

    # class representatives and max diffs between them on the key arrays
    reps = {}
    for g, members in groups.items():
        reps[g] = members[0]
    rep_names = list(reps)
    Nrep = {g: numeric_vars(paths[reps[g]]) for g in rep_names}
    diff_rows = []
    base = rep_names[0]
    for g in rep_names[1:]:
        for k in KEY:
            A, B = Nrep[base].get(k), Nrep[g].get(k)
            if A is None or B is None:
                continue
            d = np.abs(A.astype(float) - B.astype(float))
            scale = max(float(np.abs(A).max()), 1e-300)
            diff_rows.append([base, g, k, float(d.max()), float(d.max()) / scale, int((d > 0).sum()), int(d.size)])
    write_csv(out / "class_diffs_key_results.csv",
              ["group_a", "group_b", "variable", "max_abs_diff", "max_abs_over_max_abs_a", "n_elem_differ", "n_elem"],
              diff_rows, [f"representatives: {json.dumps(reps)}"])

    # printed-precision identity across all runs
    printed = {}
    for k, (fn, dec) in PRINTED.items():
        vals = {}
        for lbl, p in paths.items():
            vals[lbl] = round(fn(numeric_vars(p)), dec)
        printed[k] = {"decimals": dec, "distinct_values": sorted(set(vals.values()))}

    # logs
    logs = {}
    for g, members in groups.items():
        for lbl in members:
            lp = paths[lbl].parent / "octave.log"
            if lp.exists():
                logs[lbl] = hashlib.sha256(normalized_log(lp).encode()).hexdigest()[:16]
    log_classes = {}
    for lbl, h in logs.items():
        log_classes.setdefault(h, []).append(lbl)

    envs = {}
    for e in a.env:
        host, p = e.split("=", 1)
        envs[host] = Path(p).read_text(encoding="utf-8")
    summary = {
        "groups": groups, "n_runs": len(paths), "timing": timing, "startup": startup,
        "bitwise": {k: res[k] for k in ("n_vars", "n_vars_compared", "n_vars_identical_all_runs", "run_specific_vars")},
        "n_vars_differing_somewhere": len(res["vars_differing"]),
        "vars_differing": [{"var": r["var"], "n_classes": r["n_distinct"],
                            "classes": list(r["groups"].values())} for r in res["vars_differing"]],
        "printed_precision_values": printed,
        "normalized_log_classes": list(log_classes.values()),
        "env": envs,
    }
    write_text(out / "determinism_summary.json", json.dumps(summary, indent=1, default=str))
    print(json.dumps({"timing": timing, "n_vars_identical_all_runs": res["n_vars_identical_all_runs"],
                      "n_vars_compared": res["n_vars_compared"], "log_classes": list(log_classes.values()),
                      "printed_distinct": {k: v["distinct_values"] for k, v in printed.items()}}, indent=1, default=str))


if __name__ == "__main__":
    main()
