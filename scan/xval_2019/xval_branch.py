"""Multiple-solution search: does a timestamp have more than one solution of the same equations?

usage: python -I xval_branch.py --npz inputs_year.npz --profile corrected --topology CFG --wtpv v2026
                                --ref ref_corrected_tight.npz (--ts "2019-03-01 08:15" ... | --ts-file ts.txt)
                                [--donors TS ... | --donors-file donors.txt] [--gate] [--workers 20] --out branch.json
       python -I xval_branch.py select --npz inputs_year.npz --ref ref_corrected_tight.npz
                                --cmp cmp_corrected_tight_year.json [--screen branch_screen_corrected.json] --out-dir DIR
select writes the inputs of the screen (dataset v1 used exactly these rules):
  DIR/probe_ts.txt   every timestamp without MH1-pruned heat nodes, plus the MH1 states whose smallest non-zero heat
                     pipe flow is below --max-active-flow (1 t/h), both by the converged ref-v1 tight state (14,438 per
                     profile);
  DIR/donors.txt     the timestamps whose heat-flow direction differs between ref-v1 tight and iescore tight
                     (xval_compare.py structural list; 7 per profile);
  DIR/multiple_ts.txt with --screen: the timestamps where the screen found >= 2 solutions (rerun them with --gate
                     to get the branch_multi_gated_<profile>.json files that xval_dataset.py build --alternate reads).
It prints counts only.
For each timestamp iescore (tight options, xval_ies_run.options(True)) is solved
  1. from its standard cold start (the state stored in the dataset),
  2. warm-started from the ref-v1 state of the same timestamp (supply/return temperatures: iescore's outer loop
     iterates on the node withdrawals, so this starts it next to the ref-v1 fixed point),
  3. warm-started from the ref-v1 temperatures of each donor timestamp (--donors: states known to lie on another
     branch elsewhere in the year; a cheap probe of the basin of the other branch, not an exhaustive search).
Every converged state that passes iescore.thermal.check_result (continuity, pipe law and mixing at every node, default
tolerances) is a solution; solutions are distinct when their heat pipe flows differ by more than 1e-6 t/h (the tight
states agree to ~1e-9). --gate also runs the evaluator T2 gates (cases/gates_v1.yaml) on every distinct solution.
Two or more distinct solutions = multiple solutions of the same equations in the same implementation (not an engine
error); the dataset flags such timestamps ALTERNATE_SOLUTION and keeps solution 1 (the cold-start state). A timestamp
with one solution found is NOT proven unique.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (REPO / "iescore", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402
from xval_ies_run import options, state_of  # noqa: E402

_G = {}
DISTINCT_T_H = 1e-6


def _init(npz, profile, topology, wtpv, ref, donors, gate):
    xc.single_thread_blas()
    from iescore import ies134
    D = xc.load_year_npz(npz)
    _G.update(raw=ies134.load_legacy(), D=D, ts=[str(t)[:16] for t in D["ts"]], cfg=(profile, topology, wtpv),
              R=xc.load_npz(ref)[0], donors=list(donors), gate=gate)


def probe(t):
    from iescore import evaladapter, ies134
    from iescore.system import solve_system
    from iescore.thermal import check_result
    D, raw, R, ts = _G["D"], _G["raw"], _G["R"], _G["ts"]
    profile, topology, wtpv = _G["cfg"]
    v = wtpv[-2:]
    r = ts.index(t)
    inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                q_rule="qs", label=f"dataset {t}", wtpv=wtpv, timestamp=t)
    case = ies134.build_case(inp, topology=topology, raw=raw)
    starts = [("cold start", None), ("warm from ref-v1 (same timestamp)", r)] + [(f"warm from ref-v1 at {dn}", ts.index(dn))
                                                                               for dn in _G["donors"] if dn != t]
    sols, tried = [], []
    for label, rs in starts:
        warm = None if rs is None else {"heat": {"Ts": R["h_Ts"][rs], "Tr": R["h_Tr"][rs]}}
        res = solve_system(case, profile, options(True), warm=warm)
        ok = bool(res.converged) and bool(check_result(res.heat_net, res.heat)["ok"])
        tried.append({"start": label, "converged": bool(res.converged), "residual_check_ok": ok})
        if not ok:
            continue
        st = state_of(res)
        for s in sols:
            if np.nanmax(np.abs(st["h_m"] - s["_m"])) <= DISTINCT_T_H:
                s["found_by"].append(label)
                break
        else:
            sols.append({"_m": st["h_m"], "_res": res, "found_by": [label], "HS1_exact_MW": float(st["HS1_exact"]),
                         "m_H8_H9_t_h": [float(st["h_m"][7]), float(st["h_m"][8])],
                         "reversed_pipes": [int(k) + 1 for k in np.where(st["h_m"] < 0)[0]],
                         "max_dm_vs_ref_t_h": float(np.nanmax(np.abs(st["h_m"] - R["h_m"][r])))})
    for s in sols:
        if _G["gate"]:
            tmp = tempfile.mkdtemp(prefix="xval_branch_gate_")
            try:
                g = evaladapter.evaluate_t2(s["_res"], tmp)
                s["T2"] = {"status": g.get("status"), "failed": g.get("failed", [])}
            except Exception as exc:
                s["T2"] = {"status": "evaluator_error", "error": f"{type(exc).__name__}: {exc}"[:200]}
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        s.pop("_m"); s.pop("_res")
    ref_is = [i + 1 for i, s in enumerate(sols) if s["max_dm_vs_ref_t_h"] <= DISTINCT_T_H]
    return {"ts": t, "row": r + 1, "n_solutions_found": len(sols), "solutions": sols,
            "ref_v1_state_is_solution": ref_is[0] if ref_is else None, "starts": tried,
            "ref": {"HS1_exact_MW": float(R["HS1_exact"][r]), "m_H8_H9_t_h": [float(R["h_m"][r][7]), float(R["h_m"][r][8])]}}


def select_main(argv) -> int:
    ap = argparse.ArgumentParser(prog="xval_branch.py select")
    ap.add_argument("--npz", required=True)
    ap.add_argument("--ref", required=True, help="ref-v1 tight states of the profile (xval_ref_run.py)")
    ap.add_argument("--cmp", required=True, help="xval_compare.py json of ref-v1 tight vs iescore tight")
    ap.add_argument("--screen", help="xval_branch.py output of the screen")
    ap.add_argument("--max-active-flow", type=float, default=1.0, help="t/h")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    D = xc.load_year_npz(a.npz)
    ts = np.array([str(t)[:16] for t in D["ts"]])
    R = xc.load_npz(a.ref)[0]
    m = np.abs(R["h_m"])
    pruned = np.nan_to_num(R["n_pruned"]) > 0
    smallest = np.where(m > 0, m, np.inf).min(axis=1)
    probe = (~pruned) | (pruned & (smallest < a.max_active_flow))
    probe &= R["status"] == 0
    hfd = json.loads(Path(a.cmp).read_text(encoding="utf-8"))["structural"]["heat_flow_direction"]
    donors = [str(ts[r]) for r in hfd["rows"]] if "rows" in hfd else list(hfd["ts"])
    if len(donors) != hfd["n_disagree"]:
        raise SystemExit(f"{a.cmp}: {hfd['n_disagree']} direction disagreements but {len(donors)} listed; rerun xval_compare.py")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe_ts.txt").write_text("\n".join(ts[probe]) + "\n", encoding="utf-8")
    (out / "donors.txt").write_text("\n".join(donors) + "\n", encoding="utf-8")
    rec = {"probe": int(probe.sum()), "probe_non_mh1": int((probe & ~pruned).sum()), "probe_mh1": int((probe & pruned).sum()),
           "donors": len(donors)}
    if a.screen:
        scr = json.loads(Path(a.screen).read_text(encoding="utf-8"))
        multi = [x["ts"] for x in scr["records"] if x["n_solutions_found"] >= 2]
        (out / "multiple_ts.txt").write_text("\n".join(multi) + ("\n" if multi else ""), encoding="utf-8")
        rec["multiple"] = len(multi)
    print(json.dumps(rec))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "select":
        return select_main(argv[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--topology", required=True)
    ap.add_argument("--wtpv", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--ts", nargs="*", default=[])
    ap.add_argument("--ts-file")
    ap.add_argument("--donors", nargs="*", default=[])
    ap.add_argument("--donors-file", help="text file of donor timestamps, one per line (select writes donors.txt)")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    xc.single_thread_blas()
    tss = list(a.ts) + ([x.strip() for x in Path(a.ts_file).read_text(encoding="utf-8").splitlines() if x.strip()]
                        if a.ts_file else [])
    donors = list(a.donors) + ([x.strip() for x in Path(a.donors_file).read_text(encoding="utf-8").splitlines() if x.strip()]
                               if a.donors_file else [])
    a.donors = donors
    t0 = time.time()
    args = (a.npz, a.profile, a.topology, a.wtpv, a.ref, a.donors, a.gate)
    if a.workers <= 1:
        _init(*args)
        recs = [probe(t) for t in tss]
    else:
        from iescore.slots import SlotPool
        import multiprocessing as mp
        slots = SlotPool(a.workers, need=1, wait_s=1800).acquire()
        try:
            with mp.get_context("spawn").Pool(slots.n, initializer=_init, initargs=args) as pool:
                recs = pool.map(probe, tss, chunksize=2)
        finally:
            slots.release()
    multi = [x for x in recs if x["n_solutions_found"] >= 2]
    out = {"profile": a.profile, "n_probed": len(recs), "donors": a.donors, "distinct_threshold_t_h": DISTINCT_T_H,
           "n_multiple": len(multi), "multiple_ts": [x["ts"] for x in multi],
           "n_by_count": {str(k): sum(1 for x in recs if x["n_solutions_found"] == k) for k in sorted({x["n_solutions_found"] for x in recs})},
           "wall_s": time.time() - t0, "records": recs}
    Path(a.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("profile", "n_probed", "n_multiple", "n_by_count", "wall_s")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
