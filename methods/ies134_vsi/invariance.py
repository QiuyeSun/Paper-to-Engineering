#!/usr/bin/env python3
"""Numerical evidence for the block structure of the IES134 unified Jacobian under legacy control.

For each perturbation group, compare every job's workspace with the base run (exact float differences):
  electric state (Vm, Va, Pg, Qg) under heat / gas / cold perturbations  -> tests J_{e,x} = 0 ?
  heat / cold / gas states under electric perturbations                   -> tests J_{x,e} = 0 ?
Usage: python invariance.py <run_root> <out.json>
"""
import json
import sys
from pathlib import Path

import numpy as np
import scipy.io as sio

R = Path(sys.argv[1])


def load(job):
    return sio.loadmat(str(R / "jobs" / job / "legacy_ws.mat"), squeeze_me=True, struct_as_record=False)


def elec(ws):
    E = ws["E_results"]
    return {"Vm": np.asarray(E.bus)[:, 7], "Va": np.asarray(E.bus)[:, 8],
            "Pg": np.asarray(E.gen)[:, 1], "Qg": np.asarray(E.gen)[:, 2]}


def other(ws):
    return {"Ts_H": np.real(np.asarray(ws["Ts_H"], complex)), "Tr_H": np.real(np.asarray(ws["Tr_H"], complex)),
            "m_H": np.asarray(ws["m_pipeH"], float), "HS1": np.atleast_1d(float(ws["HS1_H"])),
            "Ts_C": np.asarray(ws["Ts_C"], float), "m_C": np.asarray(ws["m_pipeC"], float),
            "CCHP_C": np.atleast_1d(float(ws["CCHP_C"])), "P_G": np.real(np.asarray(ws["Pnode_G"], complex)),
            "f_G": np.real(np.asarray(ws["f_pipeG"], complex)), "CCHP_G": np.atleast_1d(float(ws["CCHP_G"]))}


def maxdiff(a, b):
    return {k: float(np.max(np.abs(a[k] - b[k]))) for k in a}


base = load("base")
eb, ob = elec(base), other(base)
out = {}
jobs = sorted(p.parent.name for p in (R / "jobs").glob("*/legacy_ws.mat"))
for prefix, what in (("C_heat", "elec"), ("FDh_", "elec"), ("G_gas", "elec"), ("Cc_cold", "elec"), ("FDc_", "elec"),
                     ("A_elec", "other"), ("B_lat", "other")):
    res = {}
    for j in jobs:
        if not j.startswith(prefix):
            continue
        ws = load(j)
        if what == "elec":
            res[j] = maxdiff(elec(ws), eb)
        else:
            if float(ws["E_results"].success) != 1:
                continue
            res[j] = maxdiff(other(ws), ob)
    agg = {}
    for d in res.values():
        for k, v in d.items():
            agg[k] = max(agg.get(k, 0.0), v)
    out[prefix] = {"n_jobs": len(res), "max_abs_diff_vs_base": agg}
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
print(json.dumps(out, indent=1))
