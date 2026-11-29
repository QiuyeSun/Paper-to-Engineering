#!/usr/bin/env python3
"""LEG driver: executes the stage-S6a gates of the private and legacy cases of the policy in force
(cases/s6/policy_v<N>.yaml) through the xval harness, one xval.run_gate call (one logged execution) per gate, and
produces the legacy reference states of the season sample beforehand. Compute functions: xval/gates/leg.py.

Run from the repository root or a stamped server snapshot root (python -m xval push <host> <name>):
  XVAL_HOST=<host> python xval/drivers/leg_run.py precheck [--npz NPZ] --out FILE     engine-only facts, no gate
  XVAL_HOST=<host> python xval/drivers/leg_run.py d1                                  D1-A-M2, D1-A-M3, D1-A-FROZENK,
                                                                                       D1-NEG, D1-R-TOTALS
  XVAL_HOST=<host> python xval/drivers/leg_run.py abc                                 IES134-LEG-TIGHT, -LEG-DEFAULT
  python xval/drivers/leg_run.py season-prepare --work W --npz NPZ                    reference production, step 1
  python xval/drivers/leg_run.py season-legacy --work W [--workers 12]                step 2 (unmodified MAIN.m runs)
  python xval/drivers/leg_run.py season-check --work W --out FILE                     reference-only summary
  XVAL_HOST=<host> python xval/drivers/leg_run.py season --work W --npz NPZ           IES134-SEASON-DEFAULT
  XVAL_HOST=<host> python xval/drivers/leg_run.py reg30 --npz NPZ                     IES134-M3-REG30
  ... --only GATE[,GATE]  restricts d1 / abc to the named gates.
Each gate execution prints its outcome, flags, the metric per entry (max |engine - reference|, its ratio to the
bound, elements outside) and the record path; no data value is printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT / "iescore"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import xval  # noqa: E402
from xval.gates import leg  # noqa: E402

AREA_D1, AREA_LEG = "leg_d1", "leg_ies134"
D1_GATES = {"D1-A-M2": leg.compute_d1_m2, "D1-A-M3": leg.compute_d1_m3, "D1-A-FROZENK": leg.compute_d1_frozenk,
            "D1-NEG": leg.compute_d1_neg, "D1-R-TOTALS": leg.compute_d1_totals}
ABC_GATES = {"IES134-LEG-TIGHT": leg.compute_leg_tight, "IES134-LEG-DEFAULT": leg.compute_leg_default}


def summary(rec: dict) -> dict:
    q = {}
    for k, v in (rec.get("quantities") or {}).items():
        q[k] = {x: v.get(x) for x in ("n", "max_abs_diff", "max_ratio_to_bound", "ratio_to_min_abs", "n_outside_bound",
                                      "passed") if x in v}
        q[k]["tolerance"] = v.get("tolerance")
        w = v.get("worst") or {}
        if "element" in w:
            q[k]["worst_element"] = w["element"]
    return {"gate_id": rec["gate_id"], "execution_id": rec["execution_id"], "outcome": rec["outcome"],
            "flags": rec["flags"], "partial_reasons": rec.get("partial_reasons"), "blocked_reason": rec.get("blocked_reason"),
            "error": (rec.get("error") or {}).get("message"), "decides": (rec.get("gate_verdict") or {}).get("decides"),
            "states": {k: (rec.get("states") or {}).get(k) for k in ("verified", "declared_count", "expected_count")},
            "deviations": len(rec.get("deviations") or []), "quantities": q, "record_path": rec["record_path"],
            "record_sha256": rec["record_sha256"]}


def run(gid, fn, area, notes):
    rec = xval.run_gate(gid, fn, area=area, notes=notes)
    print(json.dumps(summary(rec), indent=1, default=str), flush=True)
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["precheck", "d1", "abc", "season-prepare", "season-legacy", "season-check", "season",
                                    "reg30"])
    ap.add_argument("--npz")
    ap.add_argument("--work")
    ap.add_argument("--out")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--only")
    ap.add_argument("--notes", default="")
    a = ap.parse_args(argv)
    only = set(a.only.split(",")) if a.only else None
    note = ("LEG (S6a private and legacy gates) via xval/drivers/leg_run.py " + a.cmd + (f"; {a.notes}" if a.notes else ""))
    if a.cmd == "precheck":
        out = leg.precheck_engine(a.npz)
        Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        bad = {k: v for k, v in out.items() if isinstance(v, dict) and v.get("converged") is False}
        print(json.dumps({"n": len(out), "not_converged": sorted(bad)}, indent=1))
        return 0
    if a.cmd == "season-prepare":
        print(len(leg.season_prepare(a.work, a.npz)), "run directories")
        return 0
    if a.cmd == "season-legacy":
        res = leg.season_legacy_runs(a.work, workers=a.workers)
        print(json.dumps([{"run": r, "rc": rc, "stderr": e} for r, rc, e in res if rc != 0 or e.strip()], indent=1))
        print(len(res), "legacy runs finished")
        return 0
    if a.cmd == "season-check":
        out = leg.season_reference_check(a.work)
        Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        print(json.dumps({"n": len(out), "converged": sum(1 for v in out.values() if v.get("converged")),
                          "not_converged": [k for k, v in out.items() if not v.get("converged")]}, indent=1))
        return 0
    if a.cmd == "d1":
        for gid, fn in D1_GATES.items():
            if only is None or gid in only:
                run(gid, fn, AREA_D1, note)
        return 0
    if a.cmd == "abc":
        for gid, fn in ABC_GATES.items():
            if only is None or gid in only:
                run(gid, fn, AREA_LEG, note)
        return 0
    if a.cmd == "season":
        run("IES134-SEASON-DEFAULT", leg.season_gate(a.work, a.npz), AREA_LEG,
            note + f"; legacy states produced in {a.work} by season-prepare / season-legacy (scan/ref_legacy_run.sh asis)")
        return 0
    if a.cmd == "reg30":
        run("IES134-M3-REG30", leg.reg30_gate(a.npz), AREA_LEG, note)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
