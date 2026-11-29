"""Batch solves over the 2019 year-long dataset (``inputs_year.npz``), one process per worker.

Every timestamp is solved from a cold start (no warm start from the neighbour), so the per-solve wall time
is the cost of one independent full-system solve.  For every solve a compact record is kept: convergence per
carrier, iterations, wall time, slack quantities, ranges, MH1 / dispatch flags, the case identity, the
solver's own equation residuals (a self-check, not an independent verification) and -- explicitly, never
inferred from iteration counts -- whether the heat/cold relaxation ladder was used and at which level:

  h_fallback_level / c_fallback_level   0 = requested strategy, k >= 1 = ladder level k (highest over the
                                        carrier's solves), -1 = every level failed in some solve
  h_first_converged, h_outer_first      the requested strategy alone: converged in EVERY solve?, outer
                                        iterations summed over the solves
  h_outer_total                         outer iterations summed over every attempt of every solve
  h_n_solves, h_n_solves_with_ladder,   heat solves of the row (1 under the Demo control, several under
  h_n_first_failed                      dc_ebm_local), how many needed the ladder, how many failed first
  h_conform / c_conform                 iescore.thermal.check_result ok at its default tolerances (self-check)

With ``thermal_fallback=False`` the ladder is off and the record measures the plain decoupled solver (M2).
"""
from __future__ import annotations

import csv
import json
import math
import os
import time
from pathlib import Path

import numpy as np

from .pathutil import public_path

_G = {}
BLAS_VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def _single_thread_blas():
    for v in BLAS_VARS:
        os.environ.setdefault(v, "1")


def _load_npz(npz) -> dict:
    with np.load(npz) as D:                      # closed at once (Windows keeps open files locked)
        return {k: np.array(D[k]) for k in D.files}


def _init(npz, legacy_dir, profile, topology, wtpv, q_rule, control, thermal_fallback=True, thermal_solver="decoupled"):
    from . import ies134
    _G["raw"] = ies134.load_legacy(legacy_dir)
    _G["D"] = _load_npz(npz)
    _G["cfg"] = dict(profile=profile, topology=topology, wtpv=wtpv, q_rule=q_rule, control=control,
                     thermal_fallback=bool(thermal_fallback), thermal_solver=str(thermal_solver))


def self_residuals(res) -> dict:
    from .thermal import check_result, thermal_residuals
    out = {"e_mismatch_pu": res.electric.max_mismatch_pu}
    gn, gr = res.gas_net, res.gas
    b = gn.incidence() @ gr.f - (gn.load - gn.supply)
    b[gn.slack] = 0
    g, _ = gn.law_flow_term(gr.f)
    law = gr.P_law[gn.fn] ** 2 - gr.P_law[gn.tn] ** 2 - g
    out["g_balance_m3h"] = float(np.max(np.abs(b)))
    out["g_law_rel"] = float(np.max(np.abs(law)) / (gn.P_slack + gn.p_offset) ** 2)
    for key, net, r in (("h", res.heat_net, res.heat), ("c", res.cold_net, res.cold)):
        R = thermal_residuals(net, r.m, np.nan_to_num(r.p), r.Ts, r.Tr, r.node_active, r.pipe_active)
        act = r.node_active & ~r.stagnant
        out[f"{key}_cont_kgs"] = float(np.nanmax(np.abs(np.where(act, R["continuity"], np.nan)), initial=0.0))
        out[f"{key}_mix_K"] = float(max(np.nanmax(np.abs(np.where(act, R["supply"], np.nan)), initial=0.0),
                                        np.nanmax(np.abs(np.where(act, R["return"], np.nan)), initial=0.0)))
        lw = R["law"]
        scale = float(np.nanmax(np.abs(net.K_at(r.m) * r.m ** 2), initial=1e-30)) or 1e-30
        out[f"{key}_law_rel"] = float(np.nanmax(np.abs(lw), initial=0.0) / scale)
        out[f"{key}_conform"] = bool(check_result(net, r)["ok"])
    return out


def fallback_columns(res) -> dict:
    """Explicit ladder record of a SystemResult as flat sweep columns."""
    out = {}
    for key, name in (("h", "heat"), ("c", "cold")):
        fb = res.thermal_fallback.get(name) or {}
        lvl = fb.get("level", 0)
        out[f"{key}_fallback_enabled"] = bool(fb.get("enabled", False))
        out[f"{key}_fallback_used"] = bool(fb.get("used", False))
        out[f"{key}_fallback_level"] = -1 if lvl is None else int(lvl)
        out[f"{key}_first_converged"] = bool(fb.get("first_attempt_converged", True))
        out[f"{key}_outer_first"] = fb.get("first_attempt_outer_iterations")
        out[f"{key}_outer_total"] = fb.get("outer_iterations_total")
        out[f"{key}_n_solves"] = int(fb.get("n_solves", 1 if fb else 0))
        out[f"{key}_n_solves_with_ladder"] = int(fb.get("n_solves_with_ladder", 1 if fb.get("used") else 0))
        out[f"{key}_n_first_failed"] = int(fb.get("n_first_attempt_failed", 0 if fb.get("first_attempt_converged", True) else 1))
        if fb.get("used"):
            out[f"{key}_fallback_strategy"] = fb.get("strategy")
            out[f"{key}_first_message"] = fb.get("first_attempt_message", "")
    return out


def solve_row(r: int) -> dict:
    from . import ies134
    from .system import Control, SolveOptions, solve_system
    D, raw, cfg = _G["D"], _G["raw"], _G["cfg"]
    v = "25" if cfg["wtpv"] in ("v2025", "2025") else "26"
    ts = str(D["ts"][r])[:16]
    rec = {"row": r, "ts": ts}
    t0 = time.perf_counter()
    try:
        inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                    q_rule=cfg["q_rule"], label=f"dataset {ts}", wtpv=f"v20{v}", timestamp=ts)
        ctrl = Control(**cfg["control"]) if cfg["control"] else Control()
        case = ies134.build_case(inp, topology=cfg["topology"], raw=raw, control=ctrl)
        t1 = time.perf_counter()
        res = solve_system(case, cfg["profile"], SolveOptions(thermal_fallback=cfg["thermal_fallback"],
                                                               thermal_solver=cfg["thermal_solver"]))
        if cfg["thermal_solver"] != "decoupled":     # recorded only when not the default (default records unchanged)
            rec["thermal_solver"] = cfg["thermal_solver"]
        rec["wall_build_s"] = t1 - t0
        rec["wall_solve_s"] = time.perf_counter() - t1
        rec["identity"] = res.identity.get("identity")
        rec["identity_verified"] = res.identity.get("base_verified")
        conv = res.flags["converged"]
        rec.update({f"conv_{k}": bool(v_) for k, v_ in conv.items()})
        rec["converged"] = bool(res.converged)
        rec.update(fallback_columns(res))
        rec.update(it_e=res.electric.iterations, it_g=res.gas.iterations, it_h_outer=res.heat.outer_iterations,
                   it_h_newton=res.heat.newton_iterations, it_c_outer=res.cold.outer_iterations)
        rec.update(DS_P=float(res.electric.gen[0, 1]), DS_Q=float(res.electric.gen[0, 2]), GS1=res.gas.slack_supply,
                   HS1=res.heat.slack_exact, HS1_nodal=res.heat.slack_nodal, CCHP_C=res.cold.slack_exact,
                   CCHP_E=res.coupling["cchp"][0]["E"], CCHP_G=res.coupling["cchp"][0]["G"],
                   V_min=float(res.electric.Vm.min()), V_max=float(res.electric.Vm.max()),
                   P_gas_min=float(res.gas.P_gauge.min()), P_gas_max=float(res.gas.P_gauge.max()),
                   heat_load=float(np.sum(np.maximum(case.heat.phi, 0))),
                   heat_Ts_min=float(np.nanmin(np.where(res.heat.node_active & ~res.heat.stagnant, res.heat.Ts, np.nan))),
                   cold_Ts_min=float(np.nanmin(res.cold.Ts)),
                   heat_pruned_nodes=len(res.heat.flags.get("pruned_nodes", [])),
                   heat_reversed=len(res.heat.flags.get("reversed_pipes", [])),
                   heat_sink_slack=bool(res.heat.sink_slack),
                   heat_source_with_inflow=len(res.heat.flags.get("source_with_supply_inflow", [])),
                   dispatch_invalid=bool("heat_dispatch_invalid" in res.flags),
                   load_supply_below_outlet=bool("heat_load_supply_below_outlet" in res.flags),
                   loss_heat=float(res.heat.heat_loss_sup.sum() + res.heat.heat_loss_ret.sum()),
                   loss_e=float(np.sum(res.electric.branch[:, 13] + res.electric.branch[:, 15])))
        rec.update(self_residuals(res))
        rec["message"] = "; ".join(m for m in (res.electric.message, res.gas.message, res.heat.message, res.cold.message) if m)
    except Exception as exc:  # recorded, never silent
        rec["converged"] = False
        rec["error"] = f"{type(exc).__name__}: {exc}"
        rec["wall_solve_s"] = time.perf_counter() - t0
    return rec


def run_sweep(npz, out_dir, profile="legacy", topology="DEMO", wtpv="v2025", q_rule="qs", rows=None, workers=1,
              legacy_dir=None, control=None, chunksize=64, thermal_fallback: bool = True, use_slots: bool = False,
              slot_wait_s: float = 0.0, thermal_solver: str = "decoupled") -> dict:
    """Solve every requested row; write records.csv and summary.json in ``out_dir``.

    ``use_slots``: hold host-wide job slots (``iescore.slots``) for the run; the number of worker processes
    is the number of slots obtained (at most ``workers``).  ``thermal_solver``: heat/cold solver of every row
    ('decoupled' default; 'unified' = RQ-A M3, loaded by name in each worker); a non-default solver is recorded
    in every record ('thermal_solver') and in summary.json ('thermal_solver' with its sha256)."""
    _single_thread_blas()                        # before the pool exists, so every spawned worker inherits it
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with np.load(npz) as D:
        nrows = D["ts"].shape[0]
    rows = list(range(nrows)) if rows is None else list(rows)
    pool_slots = None
    if use_slots:
        from .slots import SlotPool
        pool_slots = SlotPool(workers, need=1, wait_s=slot_wait_s).acquire()
        workers = pool_slots.n
    t0 = time.perf_counter()
    args = (str(npz), legacy_dir, profile, topology, wtpv, q_rule, control or {}, thermal_fallback, thermal_solver)
    try:
        if workers <= 1:
            _init(*args)
            recs = [solve_row(r) for r in rows]
        else:
            import multiprocessing as mp
            ctx = mp.get_context("spawn")
            with ctx.Pool(workers, initializer=_init, initargs=args) as pool:
                recs = list(pool.imap(solve_row, rows, chunksize=chunksize))
    finally:
        slots_used = pool_slots.indices if pool_slots else None
        if pool_slots:
            pool_slots.release()
    wall = time.perf_counter() - t0
    keys = []
    for r in recs:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(out / "records.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in recs:
            w.writerow({k: (repr(v) if isinstance(v, float) else v) for k, v in r.items()})
    summ = summarize(recs)
    summ.update({"npz": public_path(npz), "profile": profile, "topology": topology, "wtpv": wtpv, "q_rule": q_rule,
                 "control": control or {"mode": "demo"}, "thermal_fallback_enabled": bool(thermal_fallback),
                 "workers": workers, "slots": slots_used, "wall_total_s": wall, "n_rows": len(rows)})
    if thermal_solver != "decoupled":
        from .solvers import OPTIONAL
        spec = OPTIONAL.get(thermal_solver, {})
        summ["thermal_solver"] = {"name": thermal_solver, "sha256": spec.get("sha256"), "origin": spec.get("origin")}
    (out / "summary.json").write_text(json.dumps(summ, indent=1, default=float), encoding="utf-8")
    return summ


def summarize(recs: list) -> dict:
    n = len(recs)
    conv = [r for r in recs if r.get("converged")]
    fail = [r for r in recs if not r.get("converged")]
    ws = np.array([r.get("wall_solve_s", np.nan) for r in conv], float)

    def st(key, pool=conv):
        a = np.array([r.get(key, np.nan) for r in pool], float)
        a = a[np.isfinite(a)]
        if a.size == 0:
            return None
        return {"min": float(a.min()), "median": float(np.median(a)), "p99": float(np.percentile(a, 99)), "max": float(a.max())}

    census = {}
    for key, name in (("h", "heat"), ("c", "cold")):
        lv = [r.get(f"{key}_fallback_level") for r in recs if f"{key}_fallback_level" in r]
        census[name] = {
            "n_recorded": len(lv),
            "by_level": {str(k): sum(1 for x in lv if x == k) for k in sorted(set(lv))},
            "n_used": sum(1 for r in recs if r.get(f"{key}_fallback_used")),
            "n_first_attempt_failed": sum(1 for r in recs if f"{key}_first_converged" in r and not r[f"{key}_first_converged"]),
            "n_solves_total": sum(int(r.get(f"{key}_n_solves") or 0) for r in recs),
            "n_solves_with_ladder_total": sum(int(r.get(f"{key}_n_solves_with_ladder") or 0) for r in recs),
            "n_first_failed_solves_total": sum(int(r.get(f"{key}_n_first_failed") or 0) for r in recs),
            "rows_used": [{k: r.get(k) for k in ("row", "ts", f"{key}_fallback_level", f"{key}_fallback_strategy",
                                                  f"{key}_outer_first", f"{key}_outer_total", f"{key}_first_message")}
                          for r in recs if r.get(f"{key}_fallback_used")][:500],
        }
    s = {"n": n, "n_converged": len(conv), "n_failed": len(fail),
         "failed": [{k: r.get(k) for k in ("row", "ts", "error", "message", "conv_electric", "conv_gas", "conv_heat", "conv_cold",
                                           "h_fallback_level", "c_fallback_level")}
                    for r in fail][:200],
         "thermal_fallback_census": census,
         "wall_solve_s": {"mean": float(np.mean(ws)) if ws.size else None, **(st("wall_solve_s") or {})},
         "iterations": {k: st(k) for k in ("it_e", "it_g", "it_h_outer", "it_h_newton", "it_c_outer", "h_outer_first", "h_outer_total")},
         "self_residuals_max": {k: (max((r.get(k, 0.0) or 0.0) for r in conv) if conv else None)
                                for k in ("e_mismatch_pu", "g_balance_m3h", "g_law_rel", "h_cont_kgs", "h_mix_K", "h_law_rel",
                                          "c_cont_kgs", "c_mix_K", "c_law_rel")},
         "n_MH1_pruned": sum(1 for r in conv if r.get("heat_pruned_nodes", 0) > 0),
         "n_dispatch_invalid_HS1_lt_0": sum(1 for r in conv if r.get("dispatch_invalid")),
         "n_heat_sink_slack": sum(1 for r in conv if r.get("heat_sink_slack")),
         "n_heat_source_with_inflow": sum(1 for r in conv if r.get("heat_source_with_inflow", 0) > 0),
         # classifier, not a physical result: heat load >= the fixed CCHP + HS2 dispatch (20.001 MW), no MH1 node
         "n_heating_season": sum(1 for r in conv if r.get("heat_load", 0) >= 20.001 and r.get("heat_pruned_nodes", 0) == 0),
         "n_load_supply_below_outlet": sum(1 for r in conv if r.get("load_supply_below_outlet")),
         "n_identity_not_derived": sum(1 for r in conv if not str(r.get("identity", "derived")).startswith("derived/")),
         "n_identity_unverified": sum(1 for r in conv if r.get("identity_verified") is not True),
         "n_thermal_nonconforming": sum(1 for r in conv if not (r.get("h_conform", True) and r.get("c_conform", True))),
         "HS1": st("HS1"), "V_min": st("V_min"), "P_gas_min": st("P_gas_min"), "heat_Ts_min": st("heat_Ts_min")}
    for k, v in list(s["self_residuals_max"].items()):
        if isinstance(v, float) and math.isnan(v):
            s["self_residuals_max"][k] = None
    return s
