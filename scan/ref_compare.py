"""Compare a ref-v1 workspace with a legacy workspace (same inputs): solution state vs reported quantities.

usage: python -I ref_compare.py <ref_ws.mat> <legacy_ws.mat> [--json out.json] [--tol 1e-9]

Groups (legacy variable names; MAIN.m L553-646 for the reported ones):
  state     the solved state: V, angles, branch flows, generator P/Q, gas flows and pressures, heat/cold flows
            and temperatures, slack/coupling scalars that are part of the solution (CCHP chain, GS1, P2G)
  iters     loop counters and runpf flags (exact)
  reported  quantities whose definition a reporting patch changes (HS1, pipe losses, summary labels)
For every array: max |a-b|, normwise max|a-b|/max(1,max|b|) and whether it is bitwise equal. NaN entries
are equal when both are NaN (MH1 stagnant nodes). The verdict uses the state group only:
state_pass = every state quantity within tol (normwise). The reported group is listed for inspection.
"""
import argparse
import json
import sys

import numpy as np
import scipy.io as sio

STATE = ["Vbus_E", "Abus_E", "In_MW_branch_E", "In_Mvar_branch_E", "Out_MW_branch_E", "Out_Mvar_branch_E",
         "DS_P_E", "DS_Q_E", "f_pipeG", "Pnode_G", "GS1_G", "m_pipeH", "Ts_H", "Tr_H", "m_pipeC", "Ts_C", "Tr_C",
         "CCHP_C", "CCHP_E", "CCHP_G", "CCHP_QT", "P2G_E", "P2G_G", "HS2_H", "CCHP_H", "load_G", "load_H",
         "dis_power_H", "supply_C"]
ITERS = ["Iter_C", "Iter_H", "Iter_G"]
REPORTED = ["HS1_H", "Q_loss_H", "Q_loss_C", "WT1_P_E", "WT1_Q_E", "CCHP_P_E", "CCHP_Q_E", "MAX_mERROR_C",
            "MAX_mERROR_H", "I_ERROR_G"]


def load(p):
    return sio.loadmat(p, squeeze_me=True, struct_as_record=False)


def arr(d, k):
    if k == "E_results.gen":
        return np.asarray(d["E_results"].gen, float)
    if k == "E_results.bus":
        return np.asarray(d["E_results"].bus, float)
    if k == "E_results.branch":
        return np.asarray(d["E_results"].branch, float)
    return np.asarray(d[k], dtype=complex if np.iscomplexobj(d[k]) else float).ravel()


def diff(a, b):
    a = np.asarray(a).ravel()
    b = np.asarray(b).ravel()
    if a.shape != b.shape:
        return dict(shape=[list(a.shape), list(b.shape)], ok=False)
    both_nan = np.isnan(a) & np.isnan(b)
    d = np.where(both_nan, 0.0, np.abs(a - b))
    d = np.where(np.isnan(d), np.inf, d)
    da = float(d.max()) if d.size else 0.0
    fb = b[np.isfinite(b)]
    scale = max(1.0, float(np.abs(fb).max())) if fb.size else 1.0
    return dict(n=int(a.size), max_abs=da, normwise=da / scale, bitwise=bool(da == 0.0),
                n_differ=int((d > 0).sum()), argmax=int(d.argmax()) if d.size else -1)


def nan_sum(a):
    """Sum over the finite entries; NaN when there is none (an all-NaN quantity such as WT1_Q_E under R07 is
    reported as nan, not as 0)."""
    a = np.real(np.asarray(a)).astype(float).ravel()
    return float(np.nansum(a)) if np.any(~np.isnan(a)) else float("nan")


def compare(ref, leg, tol=1e-9):
    out = {"state": {}, "iters": {}, "reported": {}, "missing": []}
    for k in STATE + ["E_results.gen", "E_results.bus", "E_results.branch"]:
        try:
            out["state"][k] = diff(arr(ref, k), arr(leg, k))
        except KeyError:
            out["missing"].append(k)
    for k in ITERS:
        if k in ref and k in leg:
            out["iters"][k] = [float(ref[k]), float(leg[k])]
    out["iters"]["runpf_success"] = [float(ref["E_results"].success), float(leg["E_results"].success)]
    for k in REPORTED:
        if k in ref and k in leg:
            out["reported"][k] = diff(arr(ref, k), arr(leg, k))
            a, b = arr(ref, k), arr(leg, k)
            out["reported"][k].update(ref_sum=nan_sum(a), legacy_sum=nan_sum(b))
    st = out["state"].values()
    out["state_max_normwise"] = max((v.get("normwise", np.inf) for v in st), default=0.0)
    out["state_bitwise_all"] = all(v.get("bitwise", False) for v in st)
    out["state_pass"] = out["state_max_normwise"] <= tol and not out["missing"]
    out["iters_equal"] = all(a == b for a, b in out["iters"].values())
    out["tol"] = tol
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("legacy")
    ap.add_argument("--json")
    ap.add_argument("--tol", type=float, default=1e-9)
    a = ap.parse_args()
    r = compare(load(a.ref), load(a.legacy), a.tol)
    if a.json:
        json.dump(r, open(a.json, "w", encoding="utf-8"), indent=1)
    worst = max(r["state"].items(), key=lambda kv: kv[1].get("normwise", np.inf))
    print(f"state_pass={r['state_pass']} bitwise_all={r['state_bitwise_all']} max_normwise={r['state_max_normwise']:.3e} "
          f"(worst {worst[0]}) iters_equal={r['iters_equal']} {r['iters']}")
    for k, v in r["reported"].items():
        if not v.get("bitwise", True):
            print(f"  reported {k}: ref_sum={v['ref_sum']:.10g} legacy_sum={v['legacy_sum']:.10g} max_abs={v['max_abs']:.3e}")
    return 0 if r["state_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
