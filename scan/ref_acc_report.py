"""Aggregate the ref-v1 acceptance runs (scan/ref_acceptance.sh) into tables for criteria (a)-(c) and (e).

usage: python -I ref_acc_report.py <acc_root> <hf_selection.json> <out_dir>
       -> <out_dir>/acceptance.json, acceptance_tables.txt, acc_runs.csv

(a) ref-v1 classes reporting+assembly ('legacy_ra') vs the original MAIN.m ('legacy_ref'), abc1-4 and REG30:
    the solved state must agree to <= 1e-9 (normwise; bitwise reported separately); only reported quantities
    differ. Profile 'asis' vs 'legacy_ref' checks the refactor itself.
(b) ref-v1 numerical classes at tight tolerance ('legacy_tight') vs MAIN.m with tolerance-only edits
    ('legacy_tight_ref'): fixed points agree to <= 1e-9. Default-tolerance movement ('legacy' vs
    'legacy_ref') is reported as the stopping-rule size.
(c) census classes on HEAT503 (incl. the 20 legacy failures and N04's extra failure 2019-11-02 20:45) and on
    the 338 zero-demand timestamps, per configuration.
(e) the non-zero device micro-case (configs micro_*.json): device placement and balances.
"""
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ref_compare  # noqa: E402


def summ(d):
    p = Path(d) / "ref_summary.json"
    return json.load(open(p, encoding="utf-8")) if p.exists() else None


def pairs(root, a, b, fa="ref_ws.mat", fb="legacy_ws.mat"):
    """Yield (id, ws_a, ws_b) for run dirs present in both config roots."""
    A, B = Path(root) / a, Path(root) / b
    for pa in sorted(A.rglob(fa)):
        rel = pa.parent.relative_to(A)
        pb = B / rel / fb
        if pb.exists():
            yield str(rel), str(pa), str(pb)


def cmp_group(root, a, b, fa="ref_ws.mat", fb="legacy_ws.mat"):
    rows = []
    for rid, pa, pb in pairs(root, a, b, fa, fb):
        try:
            r = ref_compare.compare(ref_compare.load(pa), ref_compare.load(pb))
        except Exception as e:  # noqa: BLE001
            rows.append({"id": rid, "error": repr(e)[:200]})
            continue
        rep = {k: (v["ref_sum"], v["legacy_sum"]) for k, v in r["reported"].items() if not v["bitwise"]}
        worst = max(r["state"].items(), key=lambda kv: kv[1].get("normwise", np.inf))
        rows.append({"id": rid, "state_pass": r["state_pass"], "state_bitwise_all": r["state_bitwise_all"],
                     "state_max_normwise": r["state_max_normwise"], "worst": worst[0],
                     "worst_max_abs": worst[1].get("max_abs"), "iters_equal": r["iters_equal"],
                     "iters": r["iters"], "reported_changed": rep,
                     "m_pipeH_max_abs": r["state"]["m_pipeH"].get("max_abs"),
                     "Ts_H_max_abs": r["state"]["Ts_H"].get("max_abs")})
    ok = [x for x in rows if "error" not in x]
    agg = {"n": len(rows), "n_errors": len(rows) - len(ok),
           "n_state_pass": sum(x["state_pass"] for x in ok), "n_bitwise": sum(x["state_bitwise_all"] for x in ok),
           "n_iters_equal": sum(x["iters_equal"] for x in ok),
           "max_state_normwise": max((x["state_max_normwise"] for x in ok), default=None),
           "max_m_pipeH_abs": max((x["m_pipeH_max_abs"] for x in ok), default=None),
           "max_Ts_H_abs": max((x["Ts_H_max_abs"] for x in ok), default=None)}
    return agg, rows


def census(root, cfg):
    rows = []
    for p in sorted((Path(root) / cfg).rglob("ref_summary.json")):
        s = json.load(open(p, encoding="utf-8"))
        rows.append(s)
    c = Counter(s.get("census_class") for s in rows)
    return rows, dict(c)


def main():
    root, sel_p, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    sel = json.load(open(sel_p, encoding="utf-8"))
    fail_ids = {x["run_id"] for x in sel["FAIL"]} | {"D25_20191102T2045"}
    R = {}
    T = []
    # (a) and refactor
    for a, b, tag in [("abc_asis", "abc_legacy_ref", "refactor asis vs MAIN.m, abc1-4"),
                      ("abc_legacy_ra", "abc_legacy_ref", "(a) reporting+assembly vs MAIN.m, abc1-4"),
                      ("reg30_legacy_ra", "reg30_legacy_ref", "(a) reporting+assembly vs MAIN.m, REG30"),
                      ("abc_legacy_tight", "abc_legacy_tight_ref", "(b) numerical tight vs MAIN.m tight, abc1-4"),
                      ("reg30_legacy_tight", "reg30_legacy_tight_ref", "(b) numerical tight vs MAIN.m tight, REG30"),
                      ("abc_legacy", "abc_legacy_ref", "(b') numerical default tol vs MAIN.m default, abc1-4"),
                      ("reg30_legacy", "reg30_legacy_ref", "(b') numerical default tol vs MAIN.m default, REG30"),
                      ("abc_corrected", "abc_legacy_ref", "corrected vs MAIN.m (model changes), abc1-4"),
                      ("abc_corrected_tight", "abc_legacy_tight", "corrected tight vs legacy-profile tight, abc1-4")]:
        fb = "ref_ws.mat" if b in ("abc_legacy_tight",) else "legacy_ws.mat"
        agg, rows = cmp_group(root, a, b, fb=fb)
        R[tag] = {"summary": agg, "runs": rows}
        T.append(f"{tag}: n={agg['n']} state_pass={agg['n_state_pass']} bitwise={agg['n_bitwise']} "
                 f"iters_equal={agg['n_iters_equal']} max_normwise={agg['max_state_normwise']} "
                 f"max|dm_H|={agg['max_m_pipeH_abs']} max|dTs_H|={agg['max_Ts_H_abs']}")
    # reported-quantity changes on abc1-4 under (a)
    rep = []
    for x in R["(a) reporting+assembly vs MAIN.m, abc1-4"]["runs"]:
        rep.append({"id": x["id"], **{k: v for k, v in x.get("reported_changed", {}).items()}})
    R["(a) reported changes abc1-4"] = rep
    for x in rep:
        T.append("  reported " + x["id"] + ": " + "; ".join(f"{k} ref={v[0]:.6g} legacy={v[1]:.6g}" for k, v in x.items() if k != "id"))
    # (c) census
    allrows = []
    for cfg in ["heat503_asis", "heat503_legacy", "heat503_corrected", "zero_asis", "zero_legacy", "zero_corrected",
                "reg30_legacy", "reg30_corrected", "abc_legacy", "abc_corrected", "micro_asis", "micro_legacy_ra",
                "micro_legacy", "micro_corrected"]:
        rows, c = census(root, cfg)
        fails = [s["run_id"] for s in rows if s.get("census_class") not in ("CONVERGED_VALID", "CONVERGED_DISPATCH_INVALID")]
        sub = [s for s in rows if s.get("run_id") in fail_ids]
        csub = dict(Counter(s.get("census_class") for s in sub))
        it = [s.get("Iter_H") for s in rows if isinstance(s.get("Iter_H"), (int, float))]
        hs1neg = sum(1 for s in rows if s.get("flags", {}).get("hs1_negative"))
        R[f"census {cfg}"] = {"n": len(rows), "classes": c, "known_failures_subset": csub, "non_converged": fails[:50],
                              "Iter_H_min_med_max": [min(it), float(np.median(it)), max(it)] if it else None,
                              "hs1_negative": hs1neg,
                              "limit_flags": dict(Counter(f for s in rows for f in (s.get("limit_flags") or "").split(",") if f)),
                              "max_abs_heat_balance_resid": max((abs(s["heat_balance_resid_MW"]) for s in rows
                                                                 if isinstance(s.get("heat_balance_resid_MW"), float)), default=None)}
        T.append(f"census {cfg}: n={len(rows)} {c} known-failure subset {csub} Iter_H {R[f'census {cfg}']['Iter_H_min_med_max']} "
                 f"HS1<0 {hs1neg} max|heat bal| {R[f'census {cfg}']['max_abs_heat_balance_resid']}")
        for s in rows:
            allrows.append({"cfg": cfg, "run_id": s.get("run_id"), "ts": s.get("ts"), "class": s.get("census_class"),
                            "fail_reasons": s.get("flags", {}).get("fail_reasons"), "Iter_H": s.get("Iter_H"),
                            "HS1_H": s.get("HS1_H"), "HS1_H_main_formula": s.get("HS1_H_main_formula"),
                            "heat_balance_resid_MW": s.get("heat_balance_resid_MW"),
                            "n_pruned": s.get("flags", {}).get("heat_n_pruned_nodes"),
                            "limit_flags": s.get("limit_flags"), "wall_s": s.get("wall_s")})
    with open(Path(out) / "acc_runs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(allrows[0].keys()))
        w.writeheader()
        w.writerows(allrows)
    json.dump(R, open(Path(out) / "acceptance.json", "w", encoding="utf-8"), indent=1, default=str)
    open(Path(out) / "acceptance_tables.txt", "w", encoding="utf-8").write("\n".join(T) + "\n")
    print("\n".join(T))


if __name__ == "__main__":
    main()
