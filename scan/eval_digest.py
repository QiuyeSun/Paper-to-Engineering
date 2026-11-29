"""Digest of the clean-room evaluator runs on sampled scan workspaces -> one CSV row per sampled run.
usage: python -I eval_digest.py <eval_root (host/run_id/...)> <summaries_root (set/run_id/summary.json)> <out_csv>"""
import csv
import glob
import json
import os
import sys

root, sroot, out = sys.argv[1:4]
rows = []
for d in sorted(glob.glob(os.path.join(root, "*", "*"))):
    rid = os.path.basename(d)
    base = rid.replace("_eg", "")
    sset = base.split("_")[0]
    sp = os.path.join(sroot, sset, base, "summary.json")
    s = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    r = dict(run_id=rid, host=os.path.basename(os.path.dirname(d)), legacy_class=s.get("primary_class"), in_H=s.get("in_H"),
             legacy_HS1=s.get("HS1_H"), legacy_Iter_H=s.get("Iter_H"))
    res = {}
    for f in ("residual_summary.csv", "residual_summary_eg.csv"):
        p = os.path.join(d, f)
        if os.path.exists(p):
            for x in csv.DictReader(open(p, encoding="utf-8")):
                res[x["check"][:3].strip()] = x["max_abs"]
    for k, nm in (("E1", "E1_P_mismatch_MW"), ("E2", "E2_Q_mismatch_Mvar"), ("G1", "G1_node_balance_m3h"),
                  ("H1", "H1_continuity_kgs"), ("H8", "H8_heat_global_balance_MW"), ("C8", "C8_cold_global_balance_MW")):
        r[nm] = res.get(k, "")
    sj = os.path.join(d, "summary.json")
    if os.path.exists(sj):
        h = json.load(open(sj, encoding="utf-8")).get("heat", {})
        t = h.get("tight_exact") or {}
        r.update(own_heat_solve="converged", own_iterations=t.get("iterations"), own_HS1=(t.get("src") or [None])[0],
                 own_Ts_min=t.get("Ts_min"), own_Tr_min=t.get("Tr_min"), legacy_reversed_pipes=" ".join(h.get("reversed_pipes", [])))
    else:
        log = open(os.path.join(d, "eval.log"), encoding="utf-8").read().strip().splitlines() if os.path.exists(os.path.join(d, "eval.log")) else []
        r.update(own_heat_solve=("not run (electric/gas only)" if rid.endswith("_eg") else "failed: " + (log[-1][:80] if log else "")))
    rows.append(r)
cols = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0].keys()).index(k) if k in rows[0] else 99)
with open(out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
for r in rows:
    print(r["run_id"], r["legacy_class"], r.get("own_heat_solve"), r.get("own_HS1"), r.get("H8_heat_global_balance_MW"))
