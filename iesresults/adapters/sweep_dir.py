"""Adapter: an iescore sweep output directory (``python -m iescore sweep`` / ``iescore.sweep.run_sweep``: records.csv +
summary.json) -> an IES-Results v1 time-series package of the system-level quantities the sweep records (a SUMMARY
package: it does not pass the 'no re-run' check for node / branch / input figures).

The sweep keeps one compact record per timestamp, not the node / branch states, so this package holds:
  system        DS_P, DS_Q, GS1, HS1, HS1_nodal, CCHP_C_cold_slack, V_min, V_max, P_gauge_min, P_gauge_max, heat
                phi_load_total, heat / cold Ts_min, heat n_reversed_pipes, heat loss_ambient_total, electric loss_P
  results_devices  CCHP E and G
  convergence   converged per carrier and overall, iterations, residual norms (sweep self-check), wall times,
                relaxation-ladder use and level, MH1 pruning, sink slack, invalid dispatch
  meta          case identity, solver messages and errors per step
Inputs, node and branch results are NOT in a sweep record: for full states run ``python -m iesresults export --npz
...`` (adapters.series) on the rows of interest, or ``python -m iescore sweep ... --results-package`` (which writes a
full-state package with adapters.series).  The topology tables are rebuilt from the legacy Demo with the sweep's
topology / control (the sweep itself needed the Demo), so the device rows keep referential integrity.
time_index is 0..n-1 in record order; the dataset row is in meta 'dataset_row' (the convention of every adapter).
A record without a value in a column the adapter maps gets a NaN row flagged 'not_assessed' (constant coverage); a
record with an error is a failed step.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .._paths import ensure_iescore
from ..spec import SYSTEM_ELEMENT

ensure_iescore()

ADAPTER_INFO = {
    "name": "iescore-sweep-records",
    "fills": ["system: DS_P, DS_Q, GS1, HS1, HS1_nodal, CCHP_C_cold_slack, V_min, V_max, P_gauge_min, P_gauge_max, "
              "phi_load_total (heat), Ts_min (heat, cold), n_reversed_pipes (heat), loss_ambient_total (heat), loss_P",
              "results_devices: CCHP E, G",
              "convergence: converged, iterations, residual norms, wall times, ladder, pruning, sink slack, dispatch",
              "topology: IES134 nodes / branches / devices / networks (rebuilt from the Demo with the sweep topology)"],
    "not_filled": ["inputs, node, branch and generator states (not recorded by a sweep): export them with "
                   "'python -m iesresults export --npz ... --rows/--timestamps ...' or 'iescore sweep --results-package'"],
    "empty_tables": {t: "not recorded by an iescore sweep (records.csv holds system-level values only); use "
                        "'python -m iesresults export --npz' or 'iescore sweep --results-package' for full states"
                     for t in ("inputs", "results_nodes", "results_branches")},
}

# record column -> (table, carrier, element_type, quantity, unit, source)
SYSTEM_MAP = {
    "DS_P": ("system", "electric", "DS_P", "MW", "solved"), "DS_Q": ("system", "electric", "DS_Q", "Mvar", "solved"),
    "GS1": ("system", "gas", "GS1", "m3/h", "solved"), "HS1": ("system", "heat", "HS1", "MW", "derived"),
    "HS1_nodal": ("system", "heat", "HS1_nodal", "MW", "legacy_formula"),
    "CCHP_C": ("system", "cold", "CCHP_C_cold_slack", "MW", "derived"),
    "V_min": ("system", "electric", "V_min", "p.u.", "derived"), "V_max": ("system", "electric", "V_max", "p.u.", "derived"),
    "P_gas_min": ("system", "gas", "P_gauge_min", "kPa", "derived"),
    "P_gas_max": ("system", "gas", "P_gauge_max", "kPa", "derived"),
    "heat_load": ("system", "heat", "phi_load_total", "MW", "derived"),
    "heat_Ts_min": ("system", "heat", "Ts_min", "degC", "derived"),
    "cold_Ts_min": ("system", "cold", "Ts_min", "degC", "derived"),
    "heat_reversed": ("system", "heat", "n_reversed_pipes", "-", "derived"),
    "loss_heat": ("system", "heat", "loss_ambient_total", "MW", "derived"),
    "loss_e": ("system", "electric", "loss_P", "MW", "derived"),
    "conv_electric": ("convergence", "electric", "converged", "-", "derived"),
    "conv_gas": ("convergence", "gas", "converged", "-", "derived"),
    "conv_heat": ("convergence", "heat", "converged", "-", "derived"),
    "conv_cold": ("convergence", "cold", "converged", "-", "derived"),
    "converged": ("convergence", "system", "converged", "-", "derived"),
    "it_e": ("convergence", "electric", "iterations", "-", "derived"),
    "it_g": ("convergence", "gas", "iterations", "-", "derived"),
    "it_h_outer": ("convergence", "heat", "outer_iterations", "-", "derived"),
    "it_h_newton": ("convergence", "heat", "newton_iterations", "-", "derived"),
    "it_c_outer": ("convergence", "cold", "outer_iterations", "-", "derived"),
    "wall_solve_s": ("convergence", "system", "wall_time_s", "s", "derived"),
    "wall_build_s": ("convergence", "system", "wall_build_s", "s", "derived"),
    "h_fallback_used": ("convergence", "heat", "fallback_used", "-", "derived"),
    "h_fallback_level": ("convergence", "heat", "fallback_level", "-", "derived"),
    "c_fallback_used": ("convergence", "cold", "fallback_used", "-", "derived"),
    "c_fallback_level": ("convergence", "cold", "fallback_level", "-", "derived"),
    "e_mismatch_pu": ("convergence", "electric", "max_mismatch", "p.u.", "derived"),
    "g_balance_m3h": ("convergence", "gas", "residual_balance_max", "m3/h", "derived"),
    "g_law_rel": ("convergence", "gas", "residual_law_rel", "-", "derived"),
    "h_cont_kgs": ("convergence", "heat", "residual_continuity_max", "kg/s", "derived"),
    "h_mix_K": ("convergence", "heat", "residual_mixing_max", "K", "derived"),
    "h_law_rel": ("convergence", "heat", "residual_law_rel", "-", "derived"),
    "h_conform": ("convergence", "heat", "conform", "-", "derived"),
    "c_cont_kgs": ("convergence", "cold", "residual_continuity_max", "kg/s", "derived"),
    "c_mix_K": ("convergence", "cold", "residual_mixing_max", "K", "derived"),
    "c_law_rel": ("convergence", "cold", "residual_law_rel", "-", "derived"),
    "c_conform": ("convergence", "cold", "conform", "-", "derived"),
    "heat_pruned_nodes": ("convergence", "heat", "n_pruned_nodes", "-", "derived"),
    "heat_sink_slack": ("convergence", "heat", "flag_sink_slack", "-", "derived"),
    "dispatch_invalid": ("convergence", "heat", "flag_dispatch_invalid", "-", "derived"),
}
DEVICE_MAP = {"CCHP_E": ("electric", "E", "MW"), "CCHP_G": ("gas", "G", "m3/h")}
META_KEYS = {"identity": "case_identity", "identity_verified": "identity_verified", "message": "message",
             "error": "error", "h_fallback_strategy": "heat_fallback_strategy", "h_first_message": "heat_first_message",
             "thermal_solver": "thermal_solver"}


def _num(s: str):
    if s in ("True", "False"):
        return 1 if s == "True" else 0
    if s == "" or s == "None":
        return None
    try:
        return int(s)
    except ValueError:
        return float(s)


def export_sweep_dir(sweep_dir, out_dir, *, legacy_dir=None, label=None, xlsx: bool = False, overwrite: bool = False,
                     **writer_kw):
    """Convert ``sweep_dir`` (records.csv + summary.json) into a package; returns the path of package.json."""
    from iescore import ies134
    from iescore.system import Control, solve_system
    from .iescore_result import build_topology
    from ..writer import PackageWriter, sha256_file
    d = Path(sweep_dir)
    summ = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    rec_path = d / "records.csv"
    ctrl = summ.get("control") or {"mode": "demo"}
    raw = ies134.load_legacy(legacy_dir)
    case = ies134.build_case(ies134.abc_inputs(raw, 1), topology=summ.get("topology", "DEMO"), raw=raw,
                             control=Control(**ctrl))
    res0 = solve_system(case, summ.get("profile", "legacy"))          # only for the static topology / network constants
    topo, ids, tmeta = build_topology(res0)
    cchp = ids["cchp"][0] if ids["cchp"] else None
    from iescore import __version__ as iv
    run = {"engine": "iescore", "engine_version": iv, "adapter": ADAPTER_INFO["name"], "case_name": "IES134",
           "profile": summ.get("profile"), "topology": summ.get("topology"), "control": ctrl.get("mode"),
           "series": "sweep", "label": label or f"sweep {d.name}", "sweep_records_sha256": sha256_file(rec_path),
           "sweep_summary": {k: summ.get(k) for k in ("npz", "wtpv", "q_rule", "thermal_fallback_enabled", "n_rows",
                                                      "n_converged", "n_failed", "workers")}}
    w = PackageWriter(out_dir, run, overwrite=overwrite, adapter=ADAPTER_INFO, **writer_kw)
    with w:                                              # an error before close() leaves nothing behind
        return _fill_sweep(w, topo, tmeta, rec_path, cchp, xlsx)


def _fill_sweep(w, topo, tmeta, rec_path, cchp, xlsx):
    w.write_topology(topo)
    for k, v in tmeta:
        w.add_meta(k, v)
    w.add_meta("topology_note", "rebuilt from the legacy Demo (abc row 1) with the sweep's topology and control; "
                                "the network data do not depend on the row")
    with open(rec_path, "r", encoding="utf-8-sig", newline="") as fh:
        recs = list(csv.DictReader(fh))
    recs.sort(key=lambda r: int(r["row"]))
    for ti, r in enumerate(recs):
        ts = (r.get("ts") or "").replace(" ", "T")[:16]
        out = {"system": [], "convergence": [], "results_devices": []}
        failed = bool(r.get("error"))
        for col, (table, carrier, q, unit, source) in SYSTEM_MAP.items():
            v = _num(r.get(col, ""))
            if v is None:
                if failed:
                    continue                      # a failed record: only what it holds
                v = float("nan")                  # the column is empty in this record: a declared gap value
            fv = float(v)
            flag = "" if fv == fv and abs(fv) != float("inf") else (
                "not_assessed" if (table == "convergence" or r.get(col, "") in ("", "None")) else "nonfinite")
            out[table].append((carrier, "system", SYSTEM_ELEMENT, "", q, unit, v, source, flag))
        if cchp is not None:
            for col, (carrier, q, unit) in DEVICE_MAP.items():
                v = _num(r.get(col, ""))
                if v is None:
                    if failed:
                        continue
                    v = float("nan")
                fv = float(v)
                out["results_devices"].append((carrier, "device", cchp[0], cchp[1], q, unit, v, "derived",
                                               "" if fv == fv and abs(fv) != float("inf") else (
                                                   "not_assessed" if r.get(col, "") in ("", "None") else "nonfinite")))
        w.add_step(ti, ts, out, error=r["error"] if failed else None)
        w.add_meta("dataset_row", int(r["row"]), ti, ts)
        for col, key in META_KEYS.items():
            if r.get(col) and col != "error":
                w.add_meta(key, r[col], ti, ts)
    return w.close(xlsx=xlsx)
