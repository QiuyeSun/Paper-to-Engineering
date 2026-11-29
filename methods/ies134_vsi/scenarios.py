#!/usr/bin/env python3
"""Create DERIVED-CASE scratch copies of the legacy IES134 Demo for the 2019-VSI applicability study.

Every job here except 'base' is a derived case (modified INPUT arrays), never the legacy case.
Modifications are appended statements at the end of the DATA functions only
(Edata.m / Hdata.m / Cdata.m / Gdata.m bodies, or before the final `end` of EB_GB_TS_EC.m);
MAIN.m and every numerical line stay byte-identical.  Each job dir gets MOD_NOTE.txt (unified diff)
and spec.json.  The legacy engine uses row abc=1 of the time tables, so only row 1 is scaled.

Usage (server):
  python scenarios.py phase1 <legacy_demo_dir> <run_root>
  python scenarios.py phase2 <legacy_demo_dir> <run_root>     (refinement near the CPF noses)
  python scenarios.py ebm <legacy_demo_dir> <run_root>        (needs phase2_summary.json: HS1 per lambda)
Writes <run_root>/jobs_<phase>.txt (one job dir per line).
"""
from __future__ import annotations

import difflib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

ETA_EB = 0.95          # EB efficiency (system paper Table C3 range 0.95-1; Mendeley/Honglin 0.95)
# weakest lateral: subtree behind branch N24->N55 (buses 45,46,47,101..106 = N55,N56,N57,N125..N130)
LATERAL_N55 = [45, 46, 47, 101, 102, 103, 104, 105, 106]
H_LOCAL = {77: 2.0, 95: 1.3}   # abc=1 heat load at EB ports H77 (N103) and H95 (N122), MW [F ws nodeH]


def fmt(x):
    return repr(float(x))


def mod_elec_all(lam):
    return ("Edata.m", [f"mpc.timeloadP(1,:) = {fmt(lam)}*mpc.timeloadP(1,:);  % [VSI-DERIVED] uniform electric load scale",
                        f"mpc.timeloadQ(1,:) = {fmt(lam)}*mpc.timeloadQ(1,:);  % constant power factor"])


def mod_elec_buses(lam, buses):
    cols = [b - 51 for b in buses if 52 <= b <= 109]   # timeload columns 1..58 = buses 52..109
    idx = "[" + " ".join(str(c) for c in cols) + "]"
    return ("Edata.m", [f"vsi_idx = {idx};  % [VSI-DERIVED] feeder load scale (timeload columns = bus-51)",
                        f"mpc.timeloadP(1,vsi_idx) = {fmt(lam)}*mpc.timeloadP(1,vsi_idx);",
                        f"mpc.timeloadQ(1,vsi_idx) = {fmt(lam)}*mpc.timeloadQ(1,vsi_idx);"])


def mod_heat(lam):
    return ("Hdata.m", [f"time_hload(1,:) = {fmt(lam)}*time_hload(1,:);  % [VSI-DERIVED] heat load scale"])


def mod_heat_cols(scale_by_col):
    lines = [f"time_hload(1,{c}) = {fmt(s)}*time_hload(1,{c});  % [VSI-DERIVED] FD perturbation" for c, s in scale_by_col.items()]
    return ("Hdata.m", lines)


def mod_cold(lam):
    return ("Cdata.m", [f"time_cload(1,:) = {fmt(lam)}*time_cload(1,:);  % [VSI-DERIVED] cold load scale"])


def mod_cold_cols(scale_by_col):
    return ("Cdata.m", [f"time_cload(1,{c}) = {fmt(s)}*time_cload(1,{c});  % [VSI-DERIVED] FD perturbation" for c, s in scale_by_col.items()])


def mod_gas(lam):
    return ("Gdata.m", [f"time_gload(1,:) = {fmt(lam)}*time_gload(1,:);  % [VSI-DERIVED] gas load scale"])


def mod_eb(h1, h2, e1, e2):
    return ("EB_GB_TS_EC.m", [f"EB(:,3) = [{fmt(h1)}; {fmt(h2)}];  % [VSI-DERIVED] EB heat output H77/H95 (MW)",
                              f"EB(:,4) = [{fmt(e1)}; {fmt(e2)}];  % [VSI-DERIVED] EB electric input bus79/bus98 (MW)"])


def apply_mods(src_dir: Path, dst_dir: Path, mods):
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(src_dir, dst_dir)
    diffs = []
    by_file = {}
    for f, lines in mods:
        by_file.setdefault(f, []).extend(lines)
    for f, lines in by_file.items():
        p = dst_dir / f
        old = p.read_bytes().decode("utf-8")
        nl = "\r\n" if "\r\n" in old else "\n"
        body = old.rstrip()
        add = nl.join(lines)
        if f == "EB_GB_TS_EC.m":
            # insert before the final `end` of the function
            k = body.rfind("end")
            assert k > 0 and body[k:].strip() == "end", "EB_GB_TS_EC.m: final end not found"
            new = body[:k] + add + nl + body[k:] + nl
        else:
            new = body + nl + add + nl
        p.write_bytes(new.encode("utf-8"))
        diffs.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{f}", f"b/{f}"))
    return "".join(diffs)


def phase1_jobs():
    J = {}
    J["base"] = {"group": "base", "lam": 1.0, "mods": []}
    # (a) uniform electric load scaling, constant pf
    for lam in list(np.round(np.arange(1.0, 5.01, 0.25), 3)) + [5.1, 5.15, 5.2, 5.25, 5.3, 5.4]:
        J[f"A_elec_{lam:.3f}"] = {"group": "A", "lam": float(lam), "mods": [mod_elec_all(lam)]}
    # (b) weakest lateral (N55 subtree, contains bus 105 = N129)
    for lam in [1.5, 2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 20, 24]:
        J[f"B_lat_{lam:06.2f}"] = {"group": "B", "lam": float(lam), "mods": [mod_elec_buses(lam, LATERAL_N55)]}
    # (c) heat-load ramp, legacy control (CCHP heat-led fixed 10 MW, HS1 slack)
    for lam in [0.5, 0.75, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]:
        J[f"C_heat_{lam:.2f}"] = {"group": "C", "lam": float(lam), "mods": [mod_heat(lam)]}
    # (c') cold-load ramp, legacy control (CCHP = cold slack -> CCHP_E at PV bus 111)
    for lam in [0.5, 1.5, 2.0, 2.5, 3.0, 3.5]:
        J[f"Cc_cold_{lam:.2f}"] = {"group": "Cc", "lam": float(lam), "mods": [mod_cold(lam)]}
    # (d1) EB1/EB2 carry a share s of their local heat load at abc=1 (fixed set points, DI-14 safe for s<1)
    for s in [0.25, 0.5, 0.75, 0.9, 1.0]:
        h1, h2 = s * H_LOCAL[77], s * H_LOCAL[95]
        J[f"D1_ebshare_{s:.2f}"] = {"group": "D1", "lam": float(s),
                                    "mods": [mod_eb(h1, h2, h1 / ETA_EB, h2 / ETA_EB)]}
    # (d2) heat ramp with EB1/EB2 following 90 % of their local heat load
    for lam in [1.5, 2.0, 2.5, 3.0]:
        h1, h2 = 0.9 * lam * H_LOCAL[77], 0.9 * lam * H_LOCAL[95]
        J[f"D2_heatEB_{lam:.2f}"] = {"group": "D2", "lam": float(lam),
                                     "mods": [mod_heat(lam), mod_eb(h1, h2, h1 / ETA_EB, h2 / ETA_EB)]}
    J["D2_heatEB_1.00"] = {"group": "D2", "lam": 1.0,
                           "mods": [mod_eb(0.9 * H_LOCAL[77], 0.9 * H_LOCAL[95], 0.9 * H_LOCAL[77] / ETA_EB, 0.9 * H_LOCAL[95] / ETA_EB)]}
    # (e) all-carrier co-scaling under legacy control (electric P,Q + heat + cold + gas)
    for lam in list(np.round(np.arange(1.25, 5.01, 0.25), 3)) + [5.1, 5.2, 5.3]:
        J[f"E_all_{lam:.3f}"] = {"group": "E", "lam": float(lam),
                                 "mods": [mod_elec_all(lam), mod_heat(lam), mod_cold(lam), mod_gas(lam)]}
    # finite-difference sensitivities (+5 % per load node) for the multi-energy T terms
    for c in range(1, 5):
        J[f"FDc_{c:02d}"] = {"group": "FDc", "lam": 1.05, "col": c, "mods": [mod_cold_cols({c: 1.05})]}
    for c in range(1, 53):
        J[f"FDh_{c:02d}"] = {"group": "FDh", "lam": 1.05, "col": c, "mods": [mod_heat_cols({c: 1.05})]}
    J["FDh_all"] = {"group": "FDh_all", "lam": 1.05, "mods": [mod_heat(1.05)]}
    J["FDc_all"] = {"group": "FDc_all", "lam": 1.05, "mods": [mod_cold(1.05)]}
    return J


def gas_jobs():
    """Gas-load ramp under legacy control: demonstrates that nothing in the gas network feeds the
    electric equations (gas is solved last; P2G uses its input power, the electric slack is the grid)."""
    return {f"G_gas_{lam:.2f}": {"group": "G", "lam": lam, "mods": [mod_gas(lam)]} for lam in (0.5, 1.5, 2.0)}


def fine_jobs():
    """Resolve the capped DC-EBM coupling band (EB saturates at dHS1 = 4.2*0.95 MW, k_H ~ 1.10)."""
    J = {f"C_heat_{lam:.3f}": {"group": "C", "lam": lam, "mods": [mod_heat(lam)]}
         for lam in (1.025, 1.05, 1.075, 1.1, 1.125)}
    J.update({f"E_all_{lam:.3f}": {"group": "E", "lam": lam,
                                   "mods": [mod_elec_all(lam), mod_heat(lam), mod_cold(lam), mod_gas(lam)]}
              for lam in (1.05, 1.1)})
    return J


def extra_jobs():
    """Phase-2 refinement near the noses found by the MATPOWER CPF (A 5.07, E 5.54, E3 2.69)."""
    J = {}
    for lam in [5.02, 5.04, 5.06]:
        J[f"A_elec_{lam:.3f}"] = {"group": "A", "lam": lam, "mods": [mod_elec_all(lam)]}
    for lam in [2.6, 2.65, 2.68, 5.4, 5.45, 5.5, 5.52]:
        J[f"E_all_{lam:.3f}"] = {"group": "E", "lam": lam,
                                 "mods": [mod_elec_all(lam), mod_heat(lam), mod_cold(lam), mod_gas(lam)]}
    return J


EB_CAP = (2.8, 1.4)        # EB1 N103 / EB2 N122 capacity, MW [F IES134_configuration_2026-10-10.xlsx 耦合设备配置]
EB_SPLIT = (2.8 / 4.2, 1.4 / 4.2)   # marginal heat shared in proportion to capacity


def ebm_jobs(run_root: Path, summary_name: str):
    """Derived control DC-EBM: electric boilers supply the MARGINAL heat (HS1 boiler frozen at its base
    output), electrically fed at the configured EB ports (bus 79 = N103, bus 98 = N122, split 2:1 by
    capacity), heat injected at the HS1 station (N62).  Emulated exactly with the one-pass legacy engine:
    the heat solve does not depend on electric quantities, so P_EB = (HS1(lam) - HS1(1))/eta_EB is known
    from the run with the same heat/cold loads and is entered as EB electric input (EB heat column 0).
    Two variants:  D3/E3   uncapped (stress construct; EB power far above configured capacity)
                   D3c/E3c capped at the configured EB capacity 2.8 + 1.4 MW electric (beyond the cap
                           the HS1 boiler takes the rest, i.e. the EB saturates like a PV bus at Q limit)."""
    summ = json.loads((run_root / summary_name).read_text(encoding="utf-8"))
    rows = {r["job"]: r for r in summ["rows"]}
    hs1_0 = rows["base"]["HS1"]
    alljobs = {**phase1_jobs(), **extra_jobs(), **fine_jobs()}
    J = {}
    for job, r in rows.items():
        if not (r["group"] in ("C", "E") or job == "base") or not r.get("heat_ok", False):
            continue
        dH = r["HS1"] - hs1_0
        pe = max(dH, 0.0) / ETA_EB
        base_mods = alljobs[job]["mods"]
        for capped in (False, True):
            if job == "base":
                groups = ("D3c", "E3c") if capped else ("D3", "E3")
            else:
                groups = (("D3c" if capped else "D3") if r["group"] == "C" else ("E3c" if capped else "E3"),)
            p1, p2 = EB_SPLIT[0] * pe, EB_SPLIT[1] * pe
            if capped:
                p1, p2 = min(p1, EB_CAP[0]), min(p2, EB_CAP[1])
            for g in groups:
                J[f"{g}_ebm_{r['lam']:.3f}"] = {"group": g, "lam": r["lam"], "P_EB": p1 + p2, "dHS1": dH,
                                                "P_EB_uncapped": pe, "saturated": bool(capped and pe > sum(EB_CAP)),
                                                "mods": base_mods + [mod_eb(0, 0, p1, p2)]}
    return J


def main():
    phase, legacy, run_root = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    run_root.mkdir(parents=True, exist_ok=True)
    if phase == "phase1":
        jobs = phase1_jobs()
    elif phase == "phase2":
        jobs = extra_jobs()
    elif phase == "gas":
        jobs = gas_jobs()
    elif phase == "fine":
        jobs = fine_jobs()
    elif phase == "ebm2":   # EBM jobs for rows not yet emulated (needs final_summary.json)
        jobs = {k: v for k, v in ebm_jobs(run_root, "final_summary.json").items()
                if not (run_root / "jobs" / k / "spec.json").exists()}
    else:   # 'ebm'
        jobs = ebm_jobs(run_root, "phase2_summary.json")
    lines = []
    for name, spec in jobs.items():
        jd = run_root / "jobs" / name
        jd.mkdir(parents=True, exist_ok=True)
        diff = apply_mods(legacy, jd / "demo", spec["mods"])
        (jd / "MOD_NOTE.txt").write_text(
            ("LEGACY CASE (unmodified inputs)\n" if not spec["mods"] else
             "DERIVED CASE (inputs modified; NOT the legacy case). Numerical code unchanged.\n") + diff, encoding="utf-8")
        sp = {k: v for k, v in spec.items() if k != "mods"}
        sp["job"] = name
        sp["mod_lines"] = [l for _, ls in spec["mods"] for l in ls]
        (jd / "spec.json").write_text(json.dumps(sp, indent=1), encoding="utf-8")
        lines.append(str(jd))
    (run_root / f"jobs_{phase}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(lines)} jobs -> {run_root}/jobs_{phase}.txt")


if __name__ == "__main__":
    main()
