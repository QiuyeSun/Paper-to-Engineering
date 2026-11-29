"""Evaluator gates (cases/gates_v1.yaml, tier T2) on ref-v1 (or legacy MAIN.m) workspaces, model-convention aware.

usage: python -I ref_gate.py [--gates cases/gates_v1.yaml] [--labels <Demo dir>] --out <dir> <ws.mat> [<ws.mat> ...]
       -> <out>/<run_id>/{residual_summary.csv, ref_gate.json} and <out>/ref_gate_summary.csv
library: gate_workspace(ws_path, gates=None, labels=None, out=None) -> record; load_gates(path) -> (gates, notes)

cases/gates_v1.yaml is the single source of thresholds and conventions, and cases/validate_cases.py holds the single
implementation of its rules (load_gates, state_conventions, apply_t2_gates): this adapter only supplies the residual
rows. What it reads from the file:
  - per T2 gate: applies_to, kind, threshold, model_convention (which states the gate applies to), row_convention
    (which rows are in which convention, by a tag in the row text), load_floor_MW (rel_load denominator floor);
  - profile_conventions / patch_rules: the state's conventions from the workspace's own record (ref_meta.profile and
    ref_meta.patches_on; a workspace without ref_meta is the unmodified Demo, legacy/MAIN.m);
  - model_conventions: gas law of the exact model (evaluator visc_kind, p_offset_kPa) and the t/h -> kg/s factor.
Fallbacks for keys the file lacks are those of validate_cases (convention_defaults = 1.0.1 behaviour); in addition an
older file whose gates carry only `convention` (legacy_0.278 | exact_1_over_3.6) gets model_convention from it.
Every fallback used is listed in ref_gate.json["fallbacks"].

Rows supplied in the state's own convention (the frozen evaluator ies134eval is called through its library functions
in the order of run_eval.main, without the pandapower cross-check; its equations and rows are not changed):
  A-GAS   model exact: G3 pipe-law rows recomputed by ies134eval.gas with the exact gas law of model_conventions
          (kinematic Re, pressure = reported gauge + p_offset_kPa), tagged with the T2-G-LAW row_convention tag.
  A-HS1   hs1 enthalpy_exact (patch R11): H7 with the slack element compared with the evaluator's enthalpy-exact source
          power in the state's convention, tagged with the T2-HC-SRC row_convention tag.
  A-BAL   model legacy_0278: H8/C8 global balances recomputed by ies134eval.thermal in the 0.278 convention, tagged
          with the T2-HC-GLOBAL row_convention tag.
  A-MH1   stagnant heat sub-networks pruned by MH1 (m = 0 exactly, temperatures undefined): the heat evaluation runs on
          the remaining network (a reduced copy of the workspace arrays).
The evaluator's own rows keep their names; the gates file decides whether they are gated or information.
Agreement with the evaluator is partial independence only (same model family; critic O-05).
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
GATES_DEFAULT = REPO / "cases" / "gates_v1.yaml"
sys.path.insert(0, str(REPO / "evaluator"))
sys.path.insert(0, str(REPO / "cases"))
from ies134eval import legacy_io as io  # noqa: E402
from ies134eval import run_eval as rv  # noqa: E402
import validate_cases as vc  # noqa: E402

CONV_ALIASES = {"legacy_0.278": "legacy_0278", "legacy_0278": "legacy_0278",
                "exact_1_over_3.6": "exact", "exact": "exact"}
# used only when the gates file does not provide them (values of gates_v1.yaml 1.1.0)
FALLBACK_TAGS = {("T2-G-LAW-DP", "exact"): "corrected law", ("T2-HC-SRC", "enthalpy_exact"): "enthalpy-exact (slack)",
                 ("T2-HC-GLOBAL", "legacy_0278"): "legacy 0.278 convention"}
FALLBACK_EXACT_GAS = {"visc_kind": "kinematic", "p_offset_kPa": 101.325}
FALLBACK_KGS = {"legacy_0278": 0.278, "exact": 1 / 3.6}


def load_gates(path=None):
    """(gates dict, notes). Read by validate_cases.load_gates; `convention` -> model_convention for older files."""
    path = Path(path or GATES_DEFAULT)
    gates = vc.load_gates(path)
    notes = []
    for g in gates.get("gates", []):
        if g.get("tier") != "T2":
            continue
        if "model_convention" not in g and g.get("convention") in CONV_ALIASES:
            g["model_convention"] = CONV_ALIASES[g["convention"]]
            notes.append(f"{g['id']}: model_convention missing, taken from convention={g['convention']!r}")
        if g.get("kind") == "rel_load" and "load_floor_MW" not in g:
            notes.append(f"{g['id']}: load_floor_MW missing, convention_defaults "
                         f"{vc.convention_defaults(gates)['load_floor_MW']}")
    for block in ("profile_conventions", "convention_defaults", "model_conventions"):
        if block not in gates:
            notes.append(f"{block} missing: validate_cases / ref_gate fallback values")
    gates["_source"] = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return gates, notes


def _tag(gates, gate_id, conv, notes):
    g = next((x for x in gates.get("gates", []) if x.get("id") == gate_id), {})
    tag = ((g.get("row_convention") or {}).get("tags") or {}).get(conv)
    if not tag:
        tag = FALLBACK_TAGS[(gate_id, conv)]
        notes.append(f"{gate_id}: no row_convention tag for {conv}, fallback {tag!r}")
    return tag


def _model(gates, conv, notes):
    mc = (gates.get("model_conventions") or {}).get(conv)
    if not mc:
        notes.append(f"model_conventions.{conv} missing: fallback gas law / kg/s factor")
        return {"gas_law": {"evaluator": {"visc_kind": FALLBACK_EXACT_GAS["visc_kind"]},
                            "p_offset_kPa": FALLBACK_EXACT_GAS["p_offset_kPa"]},
                "mass_flow_kg_s_per_t_h": FALLBACK_KGS[conv]}
    return mc


def meta_of(ws):
    if "ref_meta" not in ws:
        return {"profile": "legacy_engine", "patches_on": [], "engine_profile": None}
    m = ws["ref_meta"]
    pon = getattr(m, "patches_on", [])
    return {"profile": str(m.profile), "patches_on": [str(x) for x in np.atleast_1d(pon) if str(x)],
            "engine_profile": f"ref-v1/{m.profile}"}


def conventions_of(meta, gates):
    if meta["engine_profile"] is None:
        return vc.state_conventions(gates, None, None, "workspace without ref_meta (unmodified Demo)")
    return vc.state_conventions(gates, meta["engine_profile"], meta["patches_on"], "workspace ref_meta")


def reduced_heat_ws(ws, lbls):
    """Copy of the workspace restricted to the non-pruned heat nodes/pipes (MH1)."""
    rmN = np.atleast_1d(np.asarray(ws.get("heat_pruned_nodes", []), int)).ravel()
    rmP = np.atleast_1d(np.asarray(ws.get("heat_pruned_pipes", []), int)).ravel()
    if rmN.size == 0 and rmP.size == 0:
        return ws, lbls, False
    node = np.asarray(ws["nodeH"], float)
    pipe = np.asarray(ws["pipeH"], float)
    n, m = node.shape[0], pipe.shape[0]
    keepN = np.setdiff1d(np.arange(1, n + 1), rmN)
    keepP = np.setdiff1d(np.arange(1, m + 1), rmP)
    new = np.zeros(n + 1, int)
    new[keepN] = np.arange(1, keepN.size + 1)
    w = dict(ws)
    pr = pipe[keepP - 1].copy()
    pr[:, 1] = new[pr[:, 1].astype(int)]
    pr[:, 2] = new[pr[:, 2].astype(int)]
    w["pipeH"] = pr
    w["nodeH"] = node[keepN - 1]
    for k in ("load_H", "dis_power_H", "Ts_H", "Tr_H"):
        w[k] = np.asarray(ws[k], float).ravel()[keepN - 1]
    for k in ("m_pipeH", "Q_loss_H"):
        w[k] = np.asarray(ws[k], float).ravel()[keepP - 1]
    lb = dict(lbls)
    if lbls.get("hnode"):
        lb["hnode"] = [lbls["hnode"][i - 1] for i in keepN]
    if lbls.get("hpipe"):
        lb["hpipe"] = [lbls["hpipe"][i - 1] for i in keepP]
    return w, lb, True


def exact_gas_rows(ws, S, gas_law, tag):
    """G3 pipe-law rows in the exact model's gas law (model_conventions.exact.gas_law)."""
    visc = (gas_law.get("evaluator") or {}).get("visc_kind", FALLBACK_EXACT_GAS["visc_kind"])
    off = float(gas_law.get("p_offset_kPa", FALLBACK_EXACT_GAS["p_offset_kPa"]))
    net, load, supply, slack, Ps, st = io.gas_case(ws, visc_kind=visc)
    P = np.asarray(st["P"], float) + off
    law, lhs, rhs = net.law_residual(P, st["f"])
    Psum = P[net.fn] + P[net.tn]
    scale = np.maximum(np.abs(lhs), np.abs(rhs))
    lab = f"[{tag}: visc_kind {visc}, pressure = reported + {off} kPa]"
    S.add("gas", f"G3 pipe law residual as equivalent pressure-drop error {lab}", "kPa", law / Psum,
          "slack pressure in the law (kPa)", Ps + off)
    S.add("gas", f"G3 pipe law residual relative to own pipe drop (pipes with |dP^2|>1 kPa^2) {lab}", "-",
          np.where(scale > 1.0, law / np.maximum(scale, 1e-300), np.nan))


def evaluate(ws_path, lbls_full, out, gates):
    """Evaluator rows + the state-convention rows; returns (rows, info, meta, conv, adaptations, definitions, notes)."""
    ws = io.load_ws(ws_path)
    meta = meta_of(ws)
    conv = conventions_of(meta, gates)
    pon = meta["patches_on"]
    notes = []
    S = rv.Summary()
    info, adapt = {}, []
    info["electric"] = rv.eval_electric(ws, lbls_full, out, S, do_pp=False)
    info["gas"] = rv.eval_gas(ws, lbls_full, out, S)
    if conv["model"] == "exact":
        exact_gas_rows(ws, S, _model(gates, "exact", notes).get("gas_law") or {},
                       _tag(gates, "T2-G-LAW-DP", "exact", notes))
        adapt.append("A-GAS")
    wsh, lbh, pruned = reduced_heat_ws(ws, lbls_full)
    if pruned:
        adapt.append("A-MH1")
    info["heat"] = rv.eval_thermal("heat", wsh, lbh, out, S)
    info["cold"] = rv.eval_thermal("cold", ws, lbls_full, out, S)
    info["coupling"] = rv.eval_coupling(ws, lbls_full, out, S, info["heat"], info["cold"])
    heat_conv = "exact" if "M36" in pon else "legacy_0278"     # t/h -> kg/s factor the state was solved with
    kgs = float(_model(gates, heat_conv, notes).get("mass_flow_kg_s_per_t_h", FALLBACK_KGS[heat_conv]))
    scale = 1.0 if heat_conv == "exact" else kgs * 3.6
    if conv["hs1"] == "enthalpy_exact":
        tag = _tag(gates, "T2-HC-SRC", "enthalpy_exact", notes)
        net, st = io.heat_case(wsh, exp_mass_scale=scale)
        r = net.residuals(st["m"], st["Ts"], st["Tr"])
        spec = np.r_[st["HS1"], net.src_P]
        val = spec - np.r_[r["src_exact"][0], r["src_calc"][1:]]
        S.add("heat", f"H7 source power: reported minus {tag} / cp q (Ts - Tr) (fixed sources)", "MW",
              val, "total load (MW)", float(net.load_P.sum()))
        adapt.append("A-HS1")
    if conv["model"] == "legacy_0278":
        tag = _tag(gates, "T2-HC-GLOBAL", "legacy_0278", notes)
        for kind, wsx in (("heat", wsh), ("cold", ws)):
            pre = "H" if kind == "heat" else "C"
            mk = io.heat_case if kind == "heat" else io.cold_case
            net, st = mk(wsx, exp_mass_scale=scale)
            r = net.residuals(st["m"], st["Ts"], st["Tr"])
            S.add(kind, f"{pre}8 global energy balance (enthalpy-exact sources, {tag}) sum src - sum load - losses",
                  "MW", [r["balance_exact"]], "total load (MW)", float(net.load_P.sum()))
        adapt.append("A-BAL")
    rv.write_csv(out / "residual_summary.csv", S.rows)
    return S.rows, info, meta, conv, adapt, definitions(ws, wsh, scale), notes


def definitions(ws, wsh, scale):
    """Reported HS1 / pipe losses / cold exchange against the evaluator's physical definitions, computed by
    ies134eval.thermal in the convention the workspace was solved with (exp_mass_scale)."""
    net, st = io.heat_case(wsh, exp_mass_scale=scale)
    r = net.residuals(st["m"], st["Ts"], st["Tr"])
    loss = r["loss_sup"] + r["loss_ret"]
    netc, stc = io.cold_case(ws, exp_mass_scale=scale)
    rc = netc.residuals(stc["m"], stc["Ts"], stc["Tr"])
    exc = rc["loss_sup"] + rc["loss_ret"]
    qh = np.asarray(st["Q_loss_reported"], float).ravel()
    qc = np.asarray(stc["Q_loss_reported"], float).ravel()
    return {"convention_exp_mass_scale": scale,
            "HS1_reported": st["HS1"], "HS1_eval_enthalpy_exact": float(r["src_exact"][0]),
            "HS1_eval_nodal": float(r["src_calc"][0]),
            "heat_loss_reported": float(qh.sum()), "heat_loss_eval": float(loss.sum()),
            "heat_loss_max_pipe_diff": float(np.max(np.abs(qh - loss))),
            "cold_exchange_reported": float(qc.sum()), "cold_exchange_eval": float(exc.sum()),
            "cold_exchange_max_pipe_diff": float(np.max(np.abs(qc - exc)))}


def apply_gates(rows, gates, conv):
    """T2 gates on evaluator rows in the state's conventions (validate_cases.apply_t2_gates)."""
    res = vc.apply_t2_gates(rows, gates, conv)
    res["failed"] = [c for c in res["checks"] if c.get("applicable") and c.get("pass") is False]
    return res


def default_labels_dir():
    d = os.environ.get("IES134_DEMO_DIR") or str(REPO / "legacy" / "demo_mef")
    return d if Path(d).is_dir() else None


def gate_workspace(ws_path, gates=None, labels=None, out=None, gate_notes=None):
    """Evaluate one workspace and apply the T2 gates; returns the ref_gate.json record."""
    if gates is None:
        gates, gate_notes = load_gates()
    lbls = labels if isinstance(labels, dict) else io.labels(labels or default_labels_dir() or "")
    tmp = None
    if out is None:                     # the evaluator writes per-network tables into its output directory
        tmp = tempfile.TemporaryDirectory(prefix="ref_gate_")
        out = tmp.name
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    notes = list(gate_notes or [])
    try:
        if not Path(ws_path).is_file():
            raise FileNotFoundError(f"workspace not found: {ws_path} (relative paths resolve against {os.getcwd()})")
        rows, info, meta, conv, adapt, defs, n2 = evaluate(ws_path, lbls, out, gates)
        notes += n2
        g = apply_gates(rows, gates, conv)
        err = ""
    except Exception as e:  # an evaluator crash is a result, not a skip
        g, meta, conv, adapt, err = ({"status": "evaluator_error", "n_gated": 0, "n_failed": 0, "failed": [],
                                      "checks": []}, {}, {}, [], repr(e)[:300])
        defs = {}
    finally:
        if tmp is not None:
            tmp.cleanup()
    return {"ws": str(ws_path), "profile": meta.get("profile"), "engine_profile": conv.get("engine_profile"),
            "patches_on": meta.get("patches_on"), "conventions": conv, "adaptations": adapt, "error": err,
            "gates_version": gates.get("gates_version"), "gates_file": gates.get("_source"),
            "fallbacks": sorted(set(notes)), "definitions": defs, **g}


def worst_ratios(rec):
    worst = {}
    for c in rec.get("checks", []):
        if c.get("applicable") and c["kind"] != "info" and c.get("value") is not None and c.get("threshold"):
            r = abs(c["value"]) / c["threshold"]
            if r > worst.get(c["gate_id"], -1):
                worst[c["gate_id"]] = r
    return worst


def run_id_of(ws_path, depth=1):
    """Run id from the last `depth` parent directory names of a workspace path, joined with '__'."""
    parts = Path(ws_path).resolve().parent.parts
    return "__".join(parts[-max(1, depth):])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("ws", nargs="+")
    ap.add_argument("--gates", default=str(GATES_DEFAULT))
    ap.add_argument("--labels", default=None, help="Demo dir with the *_text.m label files (default $IES134_DEMO_DIR "
                    "or legacy/demo_mef if present; generic labels otherwise)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prefix", default="", help="prefix for run ids (run id = prefix + parent dir name)")
    ap.add_argument("--id-depth", type=int, default=int(os.environ.get("REF_GATE_ID_DEPTH", "1")),
                    help="number of parent directories joined (with '__') into the run id; default 1 (parent dir "
                         "name), larger when run dirs of different groups share names (env REF_GATE_ID_DEPTH)")
    a = ap.parse_args(argv)
    gates, notes = load_gates(a.gates)
    lbls = io.labels(a.labels or default_labels_dir() or "")
    outroot = Path(a.out)
    outroot.mkdir(parents=True, exist_ok=True)
    summ = []
    for p in a.ws:
        rid = a.prefix + run_id_of(p, a.id_depth)
        out = outroot / rid
        rec = {"run_id": rid, **gate_workspace(p, gates, lbls, out, notes)}
        json.dump(rec, open(out / "ref_gate.json", "w", encoding="utf-8"), indent=1, default=float)
        worst = worst_ratios(rec)
        defs = rec.get("definitions") or {}
        conv = rec.get("conventions") or {}
        summ.append({"run_id": rid, "profile": rec.get("profile"), "model": conv.get("model"), "hs1": conv.get("hs1"),
                     "status": rec["status"], "n_gated": rec["n_gated"], "n_failed": rec["n_failed"],
                     "failed_gates": ";".join(sorted({c["gate_id"] for c in rec["failed"]})),
                     "not_evaluated": ";".join(rec.get("not_evaluated", [])),
                     "adaptations": ";".join(rec["adaptations"]),
                     "max_ratio_to_threshold": max(worst.values()) if worst else "",
                     "worst_gate": max(worst, key=worst.get) if worst else "", "error": rec["error"],
                     "HS1_rep_minus_eval_exact": defs.get("HS1_reported", np.nan) - defs.get("HS1_eval_enthalpy_exact", np.nan),
                     "heat_loss_rep_minus_eval": defs.get("heat_loss_reported", np.nan) - defs.get("heat_loss_eval", np.nan),
                     "cold_exch_rep_minus_eval": defs.get("cold_exchange_reported", np.nan) - defs.get("cold_exchange_eval", np.nan),
                     "n_fallbacks": len(rec.get("fallbacks", []))})
        print(rid, rec["status"], summ[-1]["failed_gates"], summ[-1]["worst_gate"], summ[-1]["max_ratio_to_threshold"],
              flush=True)
    path = outroot / "ref_gate_summary.csv"
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0].keys()))
        if new:
            w.writeheader()
        w.writerows(summ)


if __name__ == "__main__":
    main()
