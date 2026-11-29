"""Evaluator T2 gates (cases/gates_v1.yaml) on sampled 2019 states of both engines.

usage: python -I xval_gates.py ref --ws-dir DIR --out gates_ref_corrected.json [--workers 20]
       python -I xval_gates.py ies --npz inputs_year.npz --profile corrected --topology CFG --wtpv v2026
                                   --rows rows_gate.txt --out gates_ies_corrected.json [--workers 20]
ref: every DIR/*/ref_ws.mat (saved by xval_ref_run.py --save-rows) through scan/ref_gate.py gate_workspace (the
     evaluator ies134eval + convention rows; thresholds and conventions from cases/gates_v1.yaml).
ies: each row is solved by iescore and passed to iescore.evaladapter.evaluate_t2 (same evaluator, same gates file).
Both apply the gates in the convention the state was solved with (legacy_0278 / exact). The evaluator is a clean-room
implementation of the same model family: agreement is partial independence only.
Per-row scratch directories are deleted; the JSON keeps status, failed gates and the worst value/threshold ratios.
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
for p in (REPO / "iescore", REPO / "scan", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402

_G = {}


def _worst(checks, key_id="gate_id"):
    w = {}
    for c in checks or []:
        if c.get("applicable", True) and c.get("kind") != "info" and c.get("value") is not None and c.get("threshold"):
            r = abs(float(c["value"])) / float(c["threshold"])
            if r > w.get(c[key_id], -1):
                w[c[key_id]] = r
    return w


def gate_ref(ws):
    xc.single_thread_blas()
    import ref_gate
    rec = ref_gate.gate_workspace(ws)
    return {"run": Path(ws).parent.name, "status": rec.get("status"), "failed": rec.get("failed", []),
            "error": rec.get("error", ""), "n_gated": rec.get("n_gated"), "worst": ref_gate.worst_ratios(rec),
            "engine_profile": rec.get("engine_profile"), "conventions": rec.get("conventions")}


def _init_ies(npz, profile, topology, wtpv):
    xc.single_thread_blas()
    from iescore import ies134
    _G.update(raw=ies134.load_legacy(), D=xc.load_year_npz(npz), cfg=(profile, topology, wtpv))


def gate_ies(r):
    from iescore import evaladapter, ies134
    from iescore.system import solve_system
    D, raw, (profile, topology, wtpv) = _G["D"], _G["raw"], _G["cfg"]
    v = wtpv[-2:]
    ts = str(D["ts"][r])[:16]
    tmp = tempfile.mkdtemp(prefix="xval_gate_")
    try:
        inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                    q_rule="qs", label=f"dataset {ts}", wtpv=wtpv, timestamp=ts)
        res = solve_system(ies134.build_case(inp, topology=topology, raw=raw), profile)
        g = evaladapter.evaluate_t2(res, tmp)
        return {"run": ts, "row": r + 1, "status": g.get("status"), "failed": g.get("failed", []), "error": "",
                "not_evaluated": g.get("not_evaluated_gates", []), "worst": _worst(g.get("checks")),
                "conventions": g.get("conventions"), "converged": bool(res.converged)}
    except Exception as exc:
        return {"run": ts, "row": r + 1, "status": "evaluator_error", "failed": [], "error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def summarize(recs, label) -> dict:
    st = {}
    for r in recs:
        st[r["status"]] = st.get(r["status"], 0) + 1
    worst = {}
    for r in recs:
        for k, v in (r.get("worst") or {}).items():
            if v is not None and v > worst.get(k, (-1, ""))[0]:
                worst[k] = (float(v), r["run"])
    return {"label": label, "n": len(recs), "status": st,
            "failed": [{"run": r["run"], "failed": r["failed"], "error": r.get("error", "")} for r in recs
                       if r["status"] not in ("pass",)],
            "worst_ratio_by_gate": {k: {"ratio": v[0], "run": v[1]} for k, v in sorted(worst.items(), key=lambda x: -x[1][0])},
            "records": recs}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["ref", "ies"])
    ap.add_argument("--ws-dir")
    ap.add_argument("--npz")
    ap.add_argument("--profile")
    ap.add_argument("--topology")
    ap.add_argument("--wtpv")
    ap.add_argument("--rows")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    xc.single_thread_blas()
    from iescore.slots import SlotPool
    import multiprocessing as mp
    t0 = time.time()
    pool_slots = SlotPool(a.workers, need=1, wait_s=1800).acquire()
    try:
        ctx = mp.get_context("spawn")
        if a.kind == "ref":
            ws = sorted(str(p) for p in Path(a.ws_dir).glob("*/ref_ws.mat"))
            with ctx.Pool(pool_slots.n, initializer=xc.single_thread_blas) as pool:
                recs = pool.map(gate_ref, ws, chunksize=4)
        else:
            rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1).tolist()
            with ctx.Pool(pool_slots.n, initializer=_init_ies, initargs=(a.npz, a.profile, a.topology, a.wtpv)) as pool:
                recs = pool.map(gate_ies, rows, chunksize=4)
    finally:
        pool_slots.release()
    out = summarize(recs, a.label)
    out["wall_s"] = time.time() - t0
    Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("label", "n", "status")}), json.dumps(dict(list(out["worst_ratio_by_gate"].items())[:6])))


if __name__ == "__main__":
    main()
