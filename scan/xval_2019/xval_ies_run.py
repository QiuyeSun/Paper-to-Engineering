"""Run iescore on rows of inputs_year.npz and collect the full states (xval_common.LAYOUT).

usage: python -I xval_ies_run.py --npz inputs_year.npz --profile corrected --topology CFG --wtpv v2026 --out ies.npz
                                 [--rows rows.txt] [--workers 20] [--tight] [--q-rule qs]
The rows are built by iescore.ies134.dataset_inputs exactly as `python -m ies134 iescore sweep` builds them (Q by
rule qs = P*Qd/Pd of the static Demo bus table). Workers hold host-wide job slots (iescore.slots.SlotPool, the shared
${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER} files), BLAS runs with one thread per process.
--tight tightens iescore's own tolerances further (they are already tight by default: heat 1e-11 kg/s, 1e-10 K;
gas 1e-9 m3/h; electric 1e-10 p.u.) to electric 1e-12, gas 1e-11 m3/h, heat/cold 1e-13 kg/s and 1e-12 K.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (REPO / "iescore", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402

_G = {}


def _init(npz, profile, topology, wtpv, q_rule, tight):
    xc.single_thread_blas()
    sys.path.insert(0, str(REPO / "iescore"))
    from iescore import ies134
    _G["raw"] = ies134.load_legacy()
    _G["D"] = xc.load_year_npz(npz)
    _G["cfg"] = dict(profile=profile, topology=topology, wtpv=wtpv, q_rule=q_rule, tight=tight)


def options(tight: bool):
    from iescore.electric import ElectricOptions
    from iescore.gas import GasOptions
    from iescore.system import SolveOptions
    from iescore.thermal import ThermalOptions
    if not tight:
        return SolveOptions()
    return SolveOptions(electric=ElectricOptions(tol=1e-12), gas=GasOptions(tol_flow=1e-11, tol_law_rel=1e-15),
                        thermal=ThermalOptions(tol_q=1e-13, tol_T=1e-12, tol_hyd_mass=1e-14, tol_hyd_law_rel=1e-15))


def state_of(res) -> dict:
    """LAYOUT fields of one iescore SystemResult."""
    from iescore.electric import PF, PG, PT, QF, QG, QT
    er, gr, hr, cr = res.electric, res.gas, res.heat, res.cold
    nb, nl = xc.NB, xc.NBR
    out = {"e_Vm": er.Vm[:nb], "e_Va": er.Va_deg[:nb], "e_Pg": er.gen[:, PG], "e_Qg": er.gen[:, QG],
           "e_Pf": er.branch[:nl, PF], "e_Qf": er.branch[:nl, QF], "e_Pt": er.branch[:nl, PT], "e_Qt": er.branch[:nl, QT],
           "g_P": gr.P_gauge, "g_f": gr.f}
    act = hr.node_active & ~hr.stagnant
    out.update(h_m=hr.m * 3.6, h_Ts=np.where(act, hr.Ts, np.nan), h_Tr=np.where(act, hr.Tr, np.nan),
               h_loss_s=hr.heat_loss_sup, h_loss_r=hr.heat_loss_ret,
               c_m=cr.m * 3.6, c_Ts=cr.Ts, c_Tr=cr.Tr, c_exch=-(cr.heat_loss_sup + cr.heat_loss_ret))
    c = res.coupling["cchp"][0]
    out.update(DS_P=er.gen[0, PG], DS_Q=er.gen[0, QG], GS1=gr.slack_supply, P2G_G=res.coupling["p2g"][0]["G_m3h"],
               HS1_exact=hr.slack_exact, HS1_nodal=hr.slack_nodal, CCHP_C=cr.slack_exact, CCHP_E=c["E"], CCHP_G=c["G"],
               CCHP_QT=c["QT"], e_loss=float(np.sum(er.branch[:nl, PF] + er.branch[:nl, PT])),
               h_loss=float(np.sum(hr.heat_loss_sup + hr.heat_loss_ret)),
               c_exch_tot=float(-np.sum(cr.heat_loss_sup + cr.heat_loss_ret)))
    inv = any(k in res.flags for k in ("heat_dispatch_invalid", "cold_dispatch_invalid"))
    lvl = (res.thermal_fallback.get("heat") or {}).get("level", 0)
    out.update(status=0.0 if res.converged else 1.0, valid=(1.0 if inv else 0.0) if res.converged else -1.0,
               n_pruned=len(hr.flags.get("pruned_nodes", [])), n_rev_h=len(hr.flags.get("reversed_pipes", [])),
               it_h=hr.outer_iterations, it_g=gr.iterations, it_c=cr.outer_iterations,
               ladder=-1.0 if lvl is None else float(lvl))
    return out


def solve_row(r: int) -> tuple:
    from iescore import ies134
    from iescore.system import solve_system
    D, raw, cfg = _G["D"], _G["raw"], _G["cfg"]
    v = {"v2025": "25", "v2026": "26"}[cfg["wtpv"]]
    ts = str(D["ts"][r])[:16]
    t0 = time.perf_counter()
    try:
        inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                    q_rule=cfg["q_rule"], label=f"dataset {ts}", wtpv=cfg["wtpv"], timestamp=ts)
        case = ies134.build_case(inp, topology=cfg["topology"], raw=raw)
        res = solve_system(case, cfg["profile"], options(cfg["tight"]))
        st = state_of(res)
        st["wall_s"] = time.perf_counter() - t0
        return r, st, res.identity.get("identity"), ""
    except Exception as exc:  # recorded, never silent
        return r, {"status": 2.0, "valid": -1.0, "wall_s": time.perf_counter() - t0}, None, f"{type(exc).__name__}: {exc}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", required=True)
    ap.add_argument("--profile", required=True, choices=["legacy", "corrected"])
    ap.add_argument("--topology", required=True)
    ap.add_argument("--wtpv", required=True, choices=["v2025", "v2026"])
    ap.add_argument("--q-rule", default="qs")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows", help="text file of 1-based rows (default: all)")
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--tight", action="store_true")
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    xc.single_thread_blas()
    t0 = time.time()
    D = xc.load_year_npz(a.npz)
    n = len(D["ts"])
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1).tolist() if a.rows else list(range(n))
    from iescore import __version__ as iesver
    from iescore.slots import SlotPool
    pool_slots = SlotPool(a.workers, need=1, wait_s=1800).acquire()
    workers = pool_slots.n
    args = (str(Path(a.npz).resolve()), a.profile, a.topology, a.wtpv, a.q_rule, a.tight)
    try:
        import multiprocessing as mp
        with mp.get_context("spawn").Pool(workers, initializer=_init, initargs=args) as pool:
            recs = list(pool.imap_unordered(solve_row, rows, chunksize=32))
    finally:
        pool_slots.release()
    arr = xc.empty(n)
    errors, idents = {}, {}
    for r, st, ident, err in recs:
        for k, v in st.items():
            if arr[k].ndim == 1:
                arr[k][r] = float(v)
            else:
                arr[k][r, :] = np.asarray(v, float)
        if err:
            errors[str(r + 1)] = err
        idents[r] = ident or ""
    ident_arr = np.array([idents.get(r, "") for r in range(n)])
    meta = {"engine": "iescore", "iescore_version": iesver, "label": a.label, "profile": a.profile,
            "topology": a.topology, "wtpv": a.wtpv, "q_rule": a.q_rule, "tight": a.tight,
            "options": repr(options(a.tight)), "npz": Path(a.npz).name, "npz_sha256": xc.sha256_file(a.npz),
            "rows_requested": len(rows), "workers": workers, "errors": errors, "host": socket.gethostname(),
            "wall_s": time.time() - t0, "code_sha256": xc.code_hashes(), "demo_sha256": xc.demo_hashes(),
            "env": xc.env_record(), "row_index": "row r of every array = dataset row r (0-based)"}
    arr["identity"] = ident_arr
    xc.save_npz(a.out, arr, meta)
    st = arr["status"][rows]
    print(json.dumps({"out": a.out, "n": len(rows), "converged": int(np.sum(st == 0)), "failed": int(np.sum(st == 1)),
                      "crash": int(np.sum(st == 2)), "workers": workers, "wall_s": round(time.time() - t0, 1)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
