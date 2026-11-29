"""Summarize one ref-v1 run (scan/ref_run_one.sh) and classify it for the convergence/flag census.

usage: python -I ref_summarize.py <run_dir>   -> run_dir/ref_summary.json

Census class: scan/ref_classify.py (shared with the year census scan/ref_census.py): CRASH / TIMEOUT (Octave
exited non-zero, 124/137 = timeout, or saved no workspace), FAILED, SILENT_BAD_STATE, CONVERGED_DERIVED_INPUT,
CONVERGED_DISPATCH_INVALID, CONVERGED_VALID (solved and dispatch-admissible; not a limit check).
`outcome_class` adds the enforced T3 limits of cases/gates_v1.yaml: CONVERGED_VALID -> OK or
OK_WITH_LIMIT_VIOLATIONS; the violated limit ids are in `limit_flags`.
"""
import json
import math
import os
import re
import sys

import numpy as np
import scipy.io as sio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ref_classify as rc  # noqa: E402


def f(W, k, default=float("nan")):
    if k not in W:
        return default
    v = np.asarray(W[k]).ravel()
    if v.size == 0:
        return default
    x = v[0]
    if np.iscomplexobj(v):
        return float("nan") if abs(np.imag(x)) > 0 else float(np.real(x))
    return float(x)


def rng(a):
    a = np.real(np.asarray(a, dtype=complex)).astype(float).ravel()
    a = a[np.isfinite(a)]
    return (float(a.min()), float(a.max())) if a.size else (None, None)


def struct_dict(s):
    return {k: getattr(s, k) for k in s._fieldnames} if hasattr(s, "_fieldnames") else {}


def clean(v):
    if isinstance(v, np.ndarray):
        v = v.tolist() if v.size != 1 else v.item()
    if isinstance(v, (np.floating,)):
        v = float(v)
    if isinstance(v, (np.integer,)):
        v = int(v)
    if isinstance(v, (np.bool_,)):
        v = bool(v)
    if isinstance(v, float) and not math.isfinite(v):
        v = str(v)
    if isinstance(v, list):
        v = [clean(x) for x in v]
    return v


def summarize(run):
    rec = {"run_dir": run}
    inp_p = os.path.join(run, "inputs.json")
    if os.path.exists(inp_p):
        inp = json.load(open(inp_p, encoding="utf-8"))
        for k in ("run_id", "set", "ts", "data_row", "wtpv", "q_rule", "label"):
            rec[k] = inp.get(k)
        R = inp["rows"]
        rec.update(in_P=sum(R["P"]), in_H=sum(R["H"]), in_G=sum(R["G"]), in_C=sum(R["C"]),
                   n_H_zero_nodes=int(sum(1 for v in R["H"] if v == 0.0)))
    else:
        rec["run_id"] = os.path.basename(run.rstrip("/"))
    ex = open(os.path.join(run, "exit.txt"), encoding="utf-8").read() if os.path.exists(os.path.join(run, "exit.txt")) else ""
    m = re.search(r"EXIT=(-?\d+)", ex)
    rec["exit_code"] = int(m.group(1)) if m else None
    m = re.search(r"host=(\S+)", ex)
    rec["host"] = m.group(1) if m else ""
    m = re.search(r"spec=(\S+)", ex)
    rec["spec"] = os.path.basename(m.group(1)) if m else ""
    err_p = os.path.join(run, "octave.err")
    err = open(err_p, errors="replace", encoding="utf-8").read() if os.path.exists(err_p) else ""
    m = re.search(r"Elapsed \(wall clock\) time.*: (.*)", err)
    if m:
        s = 0.0
        for p in m.group(1).strip().split(":"):
            s = s * 60 + float(p)
        rec["wall_s"] = s
    errl = [x for x in err.splitlines() if x.startswith("error:")]
    rec["octave_error"] = errl[0][:300] if errl else ""
    wsp = os.path.join(run, "ref_ws.mat")
    rec["ws_saved"] = os.path.exists(wsp)
    if rec["exit_code"] in (124, 137):
        rec["census_class"] = "TIMEOUT"
        return rec
    if rec["exit_code"] != 0 or not rec["ws_saved"]:
        rec["census_class"] = "CRASH"
        return rec
    W = sio.loadmat(wsp, squeeze_me=True, struct_as_record=False)
    F = struct_dict(W["ref_flags"])
    M = struct_dict(W["ref_meta"])
    rec["flags"] = {k: clean(v) for k, v in F.items()}
    rec["profile"] = str(M.get("profile"))
    rec["patches_on"] = [str(x) for x in np.atleast_1d(M.get("patches_on", []))]
    rec["topology"] = str(M.get("topology"))
    rec["q_rule_engine"] = str(M.get("q_rule"))
    rec["engine_wall_s"] = f(W, "ref_wall_s")
    for k in ("Iter_C", "Iter_H", "Iter_G", "MAX_mERROR_C", "MAX_mERROR_H", "I_ERROR_G", "HS1_H", "HS1_H_main_formula",
              "HS1_H_exact", "HS1_H_nodal_restored", "HS2_H", "CCHP_H", "CCHP_C", "CCHP_E", "CCHP_G", "GS1_G", "P2G_G",
              "DS_P_E", "DS_Q_E", "CCHP_P_E", "CCHP_Q_E"):
        rec[k] = f(W, k)
    E = W["E_results"]
    bus, gen, br = np.asarray(E.bus), np.asarray(E.gen), np.asarray(E.branch)
    rec["V_min"], rec["V_max"] = rng(bus[:, 7])
    rec["gasP_min"], rec["gasP_max"] = rng(W["Pnode_G"])
    rec["TsH_min"], rec["TsH_max"] = rng(W["Ts_H"])
    rec["TrH_min"], rec["TrH_max"] = rng(W["Tr_H"])
    rec["TsC_min"], rec["TsC_max"] = rng(W["Ts_C"])
    rec["TrC_min"], rec["TrC_max"] = rng(W["Tr_C"])
    rec["loss_P"] = float(np.sum(br[:, 13] + br[:, 15]))
    rec["loss_Q"] = float(np.sum(br[:, 14] + br[:, 16]))
    loadH = float(np.sum(W["load_H"]))
    dis = float(np.sum(W["dis_power_H"]))
    lossH = float(np.nansum(np.real(W["Q_loss_H"])))
    rec["load_H_total"], rec["heat_loss_reported"] = loadH, lossH
    rec["cold_exchange_reported"] = float(np.nansum(np.real(W["Q_loss_C"])))
    hb = rec["HS1_H"] + rec["HS2_H"] + rec["CCHP_H"] + dis - loadH - lossH
    rec["heat_balance_resid_MW"] = hb
    supC = np.asarray(W["supply_C"], float)
    rec["cold_balance_resid_MW"] = rec["CCHP_C"] - (float(np.sum(W["load_C"])) - float(np.sum(supC[1:]))) \
        - rec["cold_exchange_reported"]
    # plausibility screens on the active (non-stagnant) nodes
    TsH = np.real(np.asarray(W["Ts_H"], dtype=complex))
    TrH = np.real(np.asarray(W["Tr_H"], dtype=complex))
    act = np.isfinite(TsH)
    if not ("M1516" in rec["patches_on"]):
        act[[50, 103]] &= TsH[[50, 103]] != 0      # legacy DI-15/16 write T = 0 there
    bad_T = int(np.sum((TsH[act] < -5 - 1e-6) | (TsH[act] > 120 + 1e-6)) + np.sum((TrH[act] < -5 - 1e-6) | (TrH[act] > 120 + 1e-6)))
    TsC, TrC = np.asarray(W["Ts_C"], float), np.asarray(W["Tr_C"], float)
    bad_TC = int(np.sum((TsC < -5 - 1e-6) | (TsC > 12 + 1e-6)) + np.sum((TrC < -5 - 1e-6) | (TrC > 12 + 1e-6)))
    rec["heat_T_out_of_bounds"], rec["cold_T_out_of_bounds"] = bad_T, bad_TC
    phys = rc.phys_accounting(rec["patches_on"])
    screens = rc.screens_failed(bad_T, bad_TC, hb, phys)
    rec["screens_failed"] = ",".join(screens)
    # limits (T3, enforced; bounds from cases/gates_v1.yaml)
    q19 = gen[gen[:, 0] == 19, 2]
    vals = {"V_min": rec["V_min"], "V_max": rec["V_max"], "gasP_min": rec["gasP_min"], "gasP_max": rec["gasP_max"],
            "DS_P": gen[0, 1], "DS_Q": gen[0, 2], "GS1_G": rec["GS1_G"], "HS1_H": rec["HS1_H"],
            "CCHP_E": rec["CCHP_E"], "WT1bus_Q": q19[0] if q19.size else float("nan")}
    limits, notes = rc.enforced_limits()
    violated, skipped = rc.limit_flags(vals, limits)
    rec["limit_flags"] = ",".join(violated)
    rec["limits_not_evaluated"] = ",".join(skipped)
    st = rec["flags"].get("status")
    rec["census_class"] = rc.classify(st == "CONVERGED", rec["flags"].get("validity"), bad_T, bad_TC, hb, phys)
    rec["outcome_class"] = rc.outcome(rec["census_class"], violated)
    return rec


def main():
    run = sys.argv[1]
    rec = summarize(run)
    json.dump({k: clean(v) for k, v in rec.items()}, open(os.path.join(run, "ref_summary.json"), "w", encoding="utf-8"), indent=0)
    print(rec.get("run_id"), rec.get("census_class"), rec.get("flags", {}).get("fail_reasons", ""), rec.get("limit_flags", ""))


if __name__ == "__main__":
    main()
