#!/usr/bin/env python3
"""Collect legacy-engine ramp runs, build the multi-energy T terms, compute numpy VSI indices.

Usage (server):  python collect.py <run_root> <legacy_demo_dir> <paper_mineru_md_or_ratings_csv> <phase>
Outputs in <run_root>:
  <phase>_summary.json   per-job operating-point summary (+ numpy indices when converged)
  sens.json              finite-difference sensitivities dCCHP_E/dC_k, dCCHP_C/dC_k, dHS1/dH_k
  vsi_T.mat              M_PQ and T-extra matrices (MATPOWER [pv;pq] ordering) for the Octave cross-check
  indices_numpy.csv      per-job indices (dV and VdV forms)
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

import numpy as np
import scipy.io as sio

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vsi_core as V  # noqa: E402
from ies134eval import legacy_io as LIO  # noqa: E402

ETA_EB = 0.95
EB_BUSES = (79, 98)        # EB1 N103, EB2 N122 electric ports [F EB_GB_TS_EC.m:5-6]
EB_SPLIT = (2.8 / 4.2, 1.4 / 4.2)   # DC-EBM marginal heat split by configured capacity (2.8 / 1.4 MW)
CCHP_BUS = 111             # N64 [F e_text.m; Edata gen row 2]
P2G_BUS = 110


def ratings_from_mineru(path: Path):
    p = Path(path)
    if p.suffix == ".csv":
        return {int(r["row"]): float(r["rate_MVA"]) for r in csv.DictReader(p.open(encoding="utf-8"))}
    txt = p.read_text(encoding="utf-8")
    rows = re.findall(r"<tr><td>E(\d+)</td><td>(N\d+)</td><td>(N\d+)</td><td>[\d.]+</td><td>\d+</td>"
                      r"<td>[\d.]+</td><td>[\d.]+</td><td>([\d.]+)</td></tr>", txt)
    return {int(e): float(r) for e, _, _, r in rows}


def f(ws, k, default=np.nan):
    try:
        return float(np.real(np.asarray(ws[k]).ravel()[0]))
    except Exception:
        return default


def summarize(jd: Path, ratings):
    spec = json.loads((jd / "spec.json").read_text(encoding="utf-8"))
    ex = json.loads((jd / "EXIT").read_text(encoding="utf-8")) if (jd / "EXIT").exists() else {"exit": None}
    row = {"job": spec["job"], "group": spec["group"], "lam": spec["lam"], "exit": ex.get("exit"),
           "wall_s": ex.get("wall_s"), "P_EB_spec": spec.get("P_EB"), "col": spec.get("col")}
    wsf = jd / "legacy_ws.mat"
    if not wsf.exists():
        row["ws"] = False
        return row, None
    ws = sio.loadmat(str(wsf), squeeze_me=True, struct_as_record=False)
    row["ws"] = True
    Er = ws["E_results"]
    bus = np.asarray(Er.bus, float); gen = np.asarray(Er.gen, float); br = np.asarray(Er.branch, float)
    row["e_success"] = int(float(Er.success))
    row["e_iter"] = int(float(getattr(Er, "iterations", np.nan))) if hasattr(Er, "iterations") else None
    Vm = bus[:, 7]
    row["Vmin"] = float(Vm.min()); row["Vmin_bus"] = int(bus[np.argmin(Vm), 0])
    row["V105"] = float(Vm[104])
    row["Pd_tot"] = float(bus[:, 2].sum()); row["Qd_tot"] = float(bus[:, 3].sum())
    row["P_slack"] = float(gen[0, 1]); row["Q_slack"] = float(gen[0, 2])
    row["Q_bus111"] = float(gen[gen[:, 0] == 111, 2].sum()); row["Q_bus19"] = float(gen[gen[:, 0] == 19, 2].sum())
    row["P_bus111"] = float(gen[gen[:, 0] == 111, 1].sum())
    row["Pd_bus79"] = float(bus[78, 2]); row["Pd_bus98"] = float(bus[97, 2])
    Sf = np.hypot(br[:, 13], br[:, 14]); St = np.hypot(br[:, 15], br[:, 16])
    S = np.maximum(Sf, St)
    rate = np.array([ratings.get(i + 1, np.nan) for i in range(br.shape[0])])
    load = S / rate
    row["n_overload"] = int(np.nansum(load > 1.0)); row["max_loading"] = float(np.nanmax(load))
    row["max_loading_branch"] = int(np.nanargmax(load) + 1)
    row["P_loss"] = float(np.sum(br[:, 13] + br[:, 15]))
    # heat / cold / gas / coupling
    row["Iter_H"] = f(ws, "Iter_H"); row["dm_H"] = f(ws, "MAX_mERROR_H"); row["tol_H"] = f(ws, "Tol_ERROR_H")
    row["Iter_C"] = f(ws, "Iter_C"); row["dm_C"] = f(ws, "MAX_mERROR_C"); row["tol_C"] = f(ws, "Tol_ERROR_C")
    row["Iter_G"] = f(ws, "Iter_G"); row["dG"] = f(ws, "I_ERROR_G"); row["tol_G"] = f(ws, "Tol_ERROR_G")
    TsH = np.asarray(ws["Ts_H"], float) if np.isrealobj(ws["Ts_H"]) else np.real(ws["Ts_H"])
    mH = np.asarray(ws["m_pipeH"], float)
    row["heat_nan"] = bool(np.any(~np.isfinite(TsH)) or np.any(~np.isfinite(mH)))
    row["heat_ok"] = bool((row["dm_H"] <= row["tol_H"]) and not row["heat_nan"])
    row["cold_ok"] = bool(row["dm_C"] <= row["tol_C"])
    PG = np.asarray(ws["Pnode_G"])
    fG = np.asarray(ws["f_pipeG"])
    row["gas_complex_P"] = bool(np.iscomplexobj(PG) and np.any(np.abs(np.imag(PG)) > 0))
    row["gas_nan"] = bool(np.any(~np.isfinite(np.real(fG))) or not np.isfinite(row["dG"]))
    row["gas_ok"] = bool((not row["gas_nan"]) and (row["dG"] < row["tol_G"]) and not row["gas_complex_P"])
    row["gas_Pmin"] = float(np.min(np.real(PG))); row["GS1"] = f(ws, "GS1_G")
    row["HS1"] = f(ws, "HS1_H"); row["HS2"] = f(ws, "HS2_H")
    srcH = [i for i in range(len(TsH)) if i not in (0, 50, 103)]
    row["TsH_min"] = float(np.min(TsH[srcH]))
    row["heat_load"] = float(np.sum(np.asarray(ws["load_H"], float)))
    row["cold_load"] = float(np.sum(np.asarray(ws["load_C"], float)))
    row["gas_load"] = float(np.sum(np.asarray(ws["load_G"], float)))
    for k in ("CCHP_E", "CCHP_C", "CCHP_G", "CCHP_H", "P2G_E", "P2G_G"):
        row[k] = f(ws, k)
    EB = np.asarray(ws["EB"], float)
    row["EB_H"] = EB[:, 2].tolist(); row["EB_E"] = EB[:, 3].tolist()
    row["E_identical_hash"] = float(np.sum(Vm * np.arange(1, len(Vm) + 1)) + np.sum(bus[:, 8]))
    return row, ws


def build_T(base_ws, rows_by_job, labels, pv, pq, base_bus):
    """FD sensitivities and multi-energy T terms (see report section 2.4 for the derivation)."""
    nP = len(pv) + len(pq); nQ = len(pq)
    pvpq = np.r_[pv, pq]
    rowP = {int(b) + 1: i for i, b in enumerate(pvpq)}      # bus number -> P row
    colQ = {int(b) + 1: j for j, b in enumerate(pq)}        # bus number -> Q col
    b0 = rows_by_job["base"]
    nodeC = np.asarray(base_ws["nodeC"], float); nodeH = np.asarray(base_ws["nodeH"], float)
    C = nodeC[5:9, 2]; H = nodeH[51:103, 2]
    sens = {"cold": [], "heat": []}
    for c in range(1, 5):
        r = rows_by_job.get(f"FDc_{c:02d}")
        dC = 0.05 * C[c - 1]
        sens["cold"].append({"col": c, "node": labels["cnode"][4 + c], "C_k": C[c - 1],
                             "dCCHP_C_dC": (r["CCHP_C"] - b0["CCHP_C"]) / dC,
                             "dCCHP_E_dC": (r["CCHP_E"] - b0["CCHP_E"]) / dC,
                             "dVmin": r["Vmin"] - b0["Vmin"]})
    for c in range(1, 53):
        r = rows_by_job.get(f"FDh_{c:02d}")
        dH = 0.05 * H[c - 1]
        s = (r["HS1"] - b0["HS1"]) / dH if dH > 0 else np.nan
        sens["heat"].append({"col": c, "node": labels["hnode"][50 + c], "H_k": H[c - 1], "dHS1_dH": s,
                             "dVmin": r["Vmin"] - b0["Vmin"], "dCCHP_E": r["CCHP_E"] - b0["CCHP_E"]})
    ra = rows_by_job.get("FDh_all")
    sens["heat_all_fd"] = (ra["HS1"] - b0["HS1"]) / (0.05 * H.sum())
    sens["heat_all_from_cols"] = float(np.nansum([s["dHS1_dH"] * s["H_k"] for s in sens["heat"]]) / H.sum())
    rc = rows_by_job.get("FDc_all")
    sens["cold_all_fd_dE"] = (rc["CCHP_E"] - b0["CCHP_E"]) / (0.05 * C.sum())
    sens["cold_all_from_cols_dE"] = float(np.sum([s["dCCHP_E_dC"] * s["C_k"] for s in sens["cold"]]) / C.sum())
    # load-only arrays for M_PQ: base loads, P2G (bus 110) excluded, EB = 0 at base
    Pl = base_bus[:, 2].copy(); Ql = base_bus[:, 3].copy(); Pl[P2G_BUS - 1] = 0.0; Ql[P2G_BUS - 1] = 0.0
    M = V.M_PQ_matrix(Pl, Ql, pv, pq)
    eb = labels["ebus"]
    T_cold = np.zeros((nP + nQ, nQ)); T_heat = np.zeros((nP + nQ, nQ)); T_ebloc = np.zeros((nP + nQ, nQ))
    mapping = []
    cold_by_label = {s["node"]: s for s in sens["cold"]}
    heat_by_label = {s["node"]: s for s in sens["heat"]}
    for bnum, j in colQ.items():
        lab = eb[bnum - 1]; Qj = Ql[bnum - 1]
        if Qj == 0:
            continue
        if lab in cold_by_label:
            s = cold_by_label[lab]
            T_cold[rowP[CCHP_BUS], j] = -s["dCCHP_E_dC"] * s["C_k"] / Qj
            mapping.append({"bus": bnum, "label": lab, "carrier": "cold", "ratio": s["C_k"] / Qj,
                            "sens": s["dCCHP_E_dC"]})
        if lab in heat_by_label:
            s = heat_by_label[lab]
            for b, w in zip(EB_BUSES, EB_SPLIT):
                T_heat[rowP[b], j] += w * s["dHS1_dH"] * s["H_k"] / (Qj * ETA_EB)
            mapping.append({"bus": bnum, "label": lab, "carrier": "heat", "ratio": s["H_k"] / Qj,
                            "sens": s["dHS1_dH"]})
    # EB local following (D1/D2): EB at bus b supplies share 0.9 of the co-located heat load
    for b, hn in ((79, "N103"), (98, "N122")):
        s = heat_by_label[hn]; Qb = Ql[b - 1]
        T_ebloc[rowP[b], colQ[b]] += 0.9 * s["H_k"] / (Qb * ETA_EB)
    Tx = {"cold": T_cold, "heatEBM": T_heat, "all": T_cold + T_heat, "ebloc": T_ebloc}
    return sens, M, Tx, mapping, pvpq, pq


def main():
    run_root, legacy, rat_src, phase = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
    ratings = ratings_from_mineru(rat_src)
    labels = LIO.labels(legacy)
    jobs = sorted(p.parent for p in (run_root / "jobs").glob("*/spec.json"))
    rows, wss = [], {}
    for jd in jobs:
        r, ws = summarize(jd, ratings)
        rows.append(r)
        if ws is not None:
            wss[r["job"]] = ws
    by = {r["job"]: r for r in rows}
    base_ws = wss["base"]
    Er = base_ws["E_results"]
    Y, Vc, pv, pq, bus = V.electric_from_results(Er.bus, Er.gen, Er.branch, float(Er.baseMVA))
    if (run_root / "sens.json").exists() and phase != "phase1":
        sens = json.loads((run_root / "sens.json").read_text(encoding="utf-8"))
        T = sio.loadmat(str(run_root / "vsi_T.mat"))
        M = T["M"]; Tx = {k: T[f"T_{k}"] for k in ("cold", "heatEBM", "all", "ebloc")}
    else:
        sens, M, Tx, mapping, pvpq, pqo = build_T(base_ws, by, labels, pv, pq, bus)
        sens["mapping"] = mapping
        (run_root / "sens.json").write_text(json.dumps(sens, indent=1, default=float), encoding="utf-8")
        sio.savemat(str(run_root / "vsi_T.mat"), {"M": M, "T_cold": Tx["cold"], "T_heatEBM": Tx["heatEBM"],
                                                  "T_all": Tx["all"], "T_ebloc": Tx["ebloc"],
                                                  "pvpq_bus": (pvpq + 1).astype(float), "pq_bus": (pqo + 1).astype(float)})
    # numpy indices
    out_rows = []
    for r in rows:
        if r["job"] not in wss or r.get("e_success") != 1:
            continue
        E = wss[r["job"]]["E_results"]
        Y, Vc, pv_, pq_, bus_ = V.electric_from_results(E.bus, E.gen, E.branch, float(E.baseMVA))
        assert np.array_equal(pv_, pv) and np.array_equal(pq_, pq), "bus types changed"
        r["mismatch_pu"] = V.mismatch_pu(Y, Vc, bus_, E.gen, float(E.baseMVA))
        rec = {"job": r["job"], "group": r["group"], "lam": r["lam"]}
        for form in ("dV", "VdV"):
            o, mats = V.indices(*V.reduced_blocks(Y, Vc, pv, pq, form), M, Textra=Tx if form == "dV" else
                                {"cold": Tx["cold"], "heatEBM": Tx["heatEBM"], "all": Tx["all"]})
            for k, v in o.items():
                rec[f"{k}_{form}"] = v
            if form == "dV":
                sJr, vJr, uJr = V.smin_vec(mats["Jr"])
                k5 = np.argsort(-np.abs(vJr))[:5]
                rec["Jr_vec_top5_bus"] = " ".join(str(int(pq[i] + 1)) for i in k5)
                rec["Jr_vec_top5_w"] = " ".join(f"{abs(vJr[i]):.3f}" for i in k5)
        r.update({k: v for k, v in rec.items() if k.startswith("smin") or k.startswith("Jr_vec")})
        out_rows.append(rec)
    (run_root / f"{phase}_summary.json").write_text(json.dumps({"rows": rows}, indent=1, default=float), encoding="utf-8")
    keys = sorted({k for rr in out_rows for k in rr})
    with (run_root / f"indices_numpy_{phase}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader(); w.writerows(out_rows)
    with (run_root / f"wslist_{phase}.txt").open("w", encoding="utf-8") as fh:
        for r in rows:
            if r.get("ws") and r.get("e_success") == 1:
                fh.write(f"{r['job']} {run_root / 'jobs' / r['job'] / 'legacy_ws.mat'}\n")
    print(f"{len(rows)} jobs, {len(out_rows)} with indices")


if __name__ == "__main__":
    main()
