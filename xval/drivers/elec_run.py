"""Run the S6a electric gates of the policy in force (cases/s6/policy_v<N>.yaml) through the xval harness (run agent
ELEC).

From the snapshot (or repository) root, in env ai4r-ies-core (iescore, Octave 10.3 + MATPOWER 8.1, pandapower), with
the ANDES env named by XVAL_ELEC_INDEP_PYTHON (default ~/miniforge3/envs/ai4r-ies-indep/bin/python):

    XVAL_HOST=compute-host python xval/drivers/elec_run.py --gates all
    XVAL_HOST=compute-host python xval/drivers/elec_run.py --gates MP9-A-MATPOWER,MP9-A-INDEP

Every call of xval.run_gate writes one record (pass, fail, not_run, error or invalid); one JSON summary line per gate
is printed. The compute functions are in xval/gates/elec.py.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "iescore")]

import xval  # noqa: E402
from xval.gates import elec  # noqa: E402


def summary(rec: dict) -> dict:
    q = {k: {kk: v.get(kk) for kk in ("tolerance", "n", "max_abs_diff", "max_ratio_to_bound", "n_outside_bound",
                                      "passed")}
         for k, v in (rec.get("quantities") or {}).items()}
    return {"gate_id": rec["gate_id"], "outcome": rec["outcome"], "flags": rec["flags"],
            "decides": rec["gate_verdict"].get("decides"), "quantities": q,
            "partial_reasons": rec.get("partial_reasons"), "blocked_reason": rec.get("blocked_reason"),
            "error": (rec.get("error") or {}).get("message"), "record_path": rec["record_path"],
            "record_sha256": rec["record_sha256"], "execution_id": rec["execution_id"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gates", default="all", help="'all' or a comma-separated list of gate ids")
    ap.add_argument("--notes", default=None)
    a = ap.parse_args(argv)
    gates = list(elec.GATES) if a.gates == "all" else [g.strip() for g in a.gates.split(",") if g.strip()]
    unknown = [g for g in gates if g not in elec.GATES]
    if unknown:
        ap.error(f"not an ELEC gate: {unknown}")
    rc = 0
    for gid in gates:
        rec = xval.run_gate(gid, elec.compute_fn(gid), area=elec.AREA, notes=a.notes)
        print(json.dumps(summary(rec), default=str), flush=True)
        if rec["outcome"] not in ("pass",):
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
