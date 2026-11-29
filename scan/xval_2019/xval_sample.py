"""Stratified samples of 2019 for the tight-tolerance cross-validation and the evaluator gates.

usage: python -I xval_sample.py --npz inputs_year.npz --runs ref_legacy.npz ref_corrected.npz ies_legacy.npz ies_corrected.npz
                                [--cmp cmp_legacy.json cmp_corrected.json] --out-dir DIR [--n-tight 600] [--n-gate 360]
Writes DIR/rows_tight.txt, DIR/rows_gate.txt (1-based dataset rows) and DIR/sample.json (reason per row).
Tight subset (fixed seed 20261026): every hard case first, then month x class strata up to n-tight:
  * the 21 known failures (20 legacy MAIN.m heating-season failures of the 503-sample, plus 2019-11-02 20:45, the
    N04-only failure; ref-v1 FAIL21 / RQ-A D-H2000);
  * the two-branch / period-2 cases 2019-03-01 08:15 and 2019-03-29 00:15, and the five ZERO5 summer states;
  * every row where an engine needed relaxation (iescore ladder level > 0, ref-v1 NREL omega_min < 0.5);
  * every surplus row (no MH1 node, heat load below the fixed 20.001 MW dispatch) and every row with heat load < 0.44 MW;
  * the outliers of the default-tolerance comparisons (--cmp);
  * summer zero-demand (MH1) states: one per day of the MH1 season at a random quarter hour (part of the strata).
Gate sample: the hard cases above that are not MH1-specific duplicates, plus 30 rows per month stratified by class.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import xval_common as xc  # noqa: E402

SEED = 20261026
FAIL20 = ["2019-01-03 16:00", "2019-01-17 22:00", "2019-02-06 16:45", "2019-03-26 20:15", "2019-03-27 18:00",
          "2019-03-27 20:15", "2019-03-29 16:45", "2019-03-29 21:00", "2019-03-30 20:30", "2019-03-30 21:00",
          "2019-11-02 17:45", "2019-11-02 18:15", "2019-11-02 18:30", "2019-11-03 17:00", "2019-11-03 17:15",
          "2019-11-03 19:15", "2019-11-09 22:00", "2019-11-17 00:00", "2019-12-17 08:00", "2019-12-31 00:30"]
KNOWN21 = FAIL20 + ["2019-11-02 20:45"]
BRANCH = ["2019-03-01 08:15", "2019-03-29 00:15"]
ZERO5 = ["2019-03-31 02:00", "2019-04-09 14:00", "2019-07-21 14:15", "2019-08-12 19:00", "2019-10-17 08:00"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--cmp", nargs="*", default=[])
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--n-tight", type=int, default=600)
    ap.add_argument("--n-gate", type=int, default=360)
    a = ap.parse_args(argv)
    D = xc.load_year_npz(a.npz)
    ts = np.array([str(t)[:16] for t in D["ts"]])
    idx = {t: i for i, t in enumerate(ts)}
    load = np.asarray(D["H"], float).sum(axis=1)
    runs = [xc.load_npz(p)[0] for p in a.runs]
    mh1 = np.any([np.nan_to_num(r["n_pruned"]) > 0 for r in runs], axis=0)
    cls = np.where(mh1, "MH1", np.where(load >= 20.001, "heating", "surplus"))
    reason = {}

    def add(rows, why):
        for r in rows:
            reason.setdefault(int(r), []).append(why)
    add([idx[t] for t in KNOWN21], "known21")
    add([idx[t] for t in BRANCH], "branch/period-2")
    add([idx[t] for t in ZERO5], "zero5")
    for p, r in zip(a.runs, runs):
        lad = np.nan_to_num(r["ladder"]) != 0
        add(np.where(lad)[0], f"relaxation:{Path(p).stem}")
    add(np.where(cls == "surplus")[0], "surplus")
    add(np.where(load < 0.44)[0], "low_load<0.44MW")
    for c in a.cmp:
        d = json.loads(Path(c).read_text(encoding="utf-8"))
        add([o["row"] for o in d.get("outliers", [])], f"outlier:{Path(c).stem}")
        for k, v in d.get("structural", {}).items():
            add([idx[t] for t in v.get("ts", [])], f"structural:{k}:{Path(c).stem}")
    rng = np.random.default_rng(SEED)
    month = np.array([t[5:7] for t in ts])
    hard = sorted(reason)
    tight = set(hard)
    # one MH1 state per day of the MH1 season
    days = sorted({t[:10] for t, m in zip(ts, mh1) if m})
    for dday in days:
        cand = [i for i in range(len(ts)) if ts[i].startswith(dday) and mh1[i]]
        pick = int(rng.choice(cand))
        tight.add(pick)
        reason.setdefault(pick, []).append("mh1_daily")
    strata = {}
    for i in range(len(ts)):
        if i not in tight:
            strata.setdefault((month[i], cls[i]), []).append(i)
    keys = sorted(strata)
    while len(tight) < a.n_tight:
        for k in keys:
            if len(tight) >= a.n_tight:
                break
            pool = [i for i in strata[k] if i not in tight]
            if pool:
                tight.add(int(rng.choice(pool)))
    for i in tight:
        if not reason.get(i):
            reason[i] = ["stratified"]
    # gate sample: hard cases + 30 per month stratified by class
    gate = set(hard)
    for mth in sorted(set(month)):
        rows_m = np.where(month == mth)[0]
        for c in ("heating", "MH1", "surplus"):
            pool = [int(i) for i in rows_m if cls[i] == c and i not in gate]
            k = int(round(30 * len(pool) / max(1, len(rows_m))))
            if pool and k:
                gate.update(int(x) for x in rng.choice(pool, size=min(k, len(pool)), replace=False))
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tl, gl = sorted(tight), sorted(gate)
    (out / "rows_tight.txt").write_text("\n".join(str(i + 1) for i in tl) + "\n", encoding="utf-8")
    (out / "rows_gate.txt").write_text("\n".join(str(i + 1) for i in gl) + "\n", encoding="utf-8")
    rec = {"seed": SEED, "n_tight": len(tl), "n_gate": len(gl), "n_hard": len(hard),
           "classes_tight": {c: int(sum(cls[i] == c for i in tl)) for c in ("heating", "MH1", "surplus")},
           "classes_gate": {c: int(sum(cls[i] == c for i in gl)) for c in ("heating", "MH1", "surplus")},
           "rows": {str(i + 1): {"ts": ts[i], "class": str(cls[i]), "reason": [x for x in reason.get(i, []) if x] or ["stratified"]}
                    for i in sorted(set(tl) | set(gl))}}
    (out / "sample.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in rec.items() if k != "rows"}))


if __name__ == "__main__":
    main()
