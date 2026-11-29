"""heat_failures: extract the heat-loop state and diagnostics of one legacy (derived) run -> hf_heat.json.

usage: python -I hf_extract.py <run_dir>

Reads run_dir/legacy_ws.mat (+ summary.json from summarize_one.py, MOD_NOTE.txt). Records:
  Iter_H, MAX_mERROR_H, Tol_ERROR_H, converged (err <= tol), finite (heat state), HS1_H (legacy formula),
  HS1_restored (same formula evaluated with the sign-restored reported flows: differs from HS1_H only if pipe
  H1 or H104 ended in reversed orientation, see MAIN.m:391 vs 408-412), heat balance, temperature ranges
  (all nodes, and excluding stagnant nodes with all incident |m| < 1e-3 t/h), reversed pipes (reported sign),
  instrumentation histories if present (nrevH, minG_H, nnegm_H, hist_dmH, maxFai_H, rcond minima), and the
  full m_pipeH (t/h, reported orientation), Ts_H, Tr_H (degC) vectors.
"""
import json
import math
import os
import sys

import numpy as np
import scipy.io as sio


def fl(x):
    x = complex(x) if np.iscomplexobj(x) else float(x)
    if isinstance(x, complex):
        return {"re": fl(x.real), "im": fl(x.imag)} if x.imag != 0 else fl(x.real)
    return None if math.isnan(x) else (("inf" if x > 0 else "-inf") if math.isinf(x) else x)


def vec(a):
    a = np.asarray(a).ravel()
    if np.iscomplexobj(a):
        a = np.where(np.imag(a) == 0, np.real(a), np.nan)
    return [fl(v) for v in a.astype(float)]


def main():
    run = sys.argv[1]
    rec = {"run_dir": run}
    note = os.path.join(run, "MOD_NOTE.txt")
    rec["variant_label"] = open(note, encoding="utf-8").readline().strip() if os.path.exists(note) else "unknown"
    sj = os.path.join(run, "summary.json")
    if os.path.exists(sj):
        s = json.load(open(sj, encoding="utf-8"))
        for k in ("run_id", "ts", "in_H", "primary_class", "failure_origin", "nonfinite", "exit_code", "wall_s", "legacy_wall_s",
                  "heat_balance_MW", "heat_T_out_of_bounds"):
            rec[k] = s.get(k)
    wsp = os.path.join(run, "legacy_ws.mat")
    if not os.path.exists(wsp):
        rec["ws_saved"] = False
        json.dump(rec, open(os.path.join(run, "hf_heat.json"), "w", encoding="utf-8"), indent=0)
        return
    W = sio.loadmat(wsp, squeeze_me=True, struct_as_record=False)
    g = lambda k: np.asarray(W[k]) if k in W else None
    f = lambda k: (np.asarray(W[k]).ravel()[0] if k in W and np.asarray(W[k]).size else np.nan)
    m = g("m_pipeH").astype(complex).ravel()
    Ts = g("Ts_H").astype(complex).ravel()
    Tr = g("Tr_H").astype(complex).ravel()
    finite = bool(np.all(np.isfinite(m)) and np.all(np.isfinite(Ts)) and np.all(np.isfinite(Tr))
                  and np.all(np.imag(m) == 0) and np.all(np.imag(Ts) == 0) and np.all(np.imag(Tr) == 0)
                  and np.isfinite(f("HS1_H")))
    m, Ts, Tr = np.real(m), np.real(Ts), np.real(Tr)
    it, er, tol = float(f("Iter_H")), float(np.real(f("MAX_mERROR_H"))), float(f("Tol_ERROR_H"))
    rec.update(ws_saved=True, finite=finite, Iter_H=it, MAX_mERROR_H=fl(er), Tol_ERROR_H=tol,
               converged=bool(er <= tol), HS1_H=fl(np.real(f("HS1_H"))), HS2_H=fl(f("HS2_H")), CCHP_H=fl(f("CCHP_H")))
    cp = float(f("cp"))
    rec["HS1_restored"] = fl((m[0] - m[103]) * cp * (Ts[0] - Tr[0]) / 3.6 / 1000) if m.size >= 104 else None
    pipe = g("pipeH")
    fn, tn = pipe[:, 1].astype(int) - 1, pipe[:, 2].astype(int) - 1
    n = Ts.size
    inc = np.zeros(n)
    for k in range(m.size):
        if np.isfinite(m[k]) and abs(m[k]) >= 1e-3:
            inc[fn[k]] += 1
            inc[tn[k]] += 1
    active = inc > 0
    rec["n_stagnant_nodes"] = int(np.sum(~active))
    rec["n_stagnant_pipes"] = int(np.sum(np.abs(m) < 1e-3)) if finite else None
    for nm, a in (("Ts", Ts), ("Tr", Tr)):
        ok = np.isfinite(a)
        rec[f"{nm}_min"] = fl(a[ok].min()) if ok.any() else None
        rec[f"{nm}_max"] = fl(a[ok].max()) if ok.any() else None
        oka = ok & active
        rec[f"{nm}_min_active"] = fl(a[oka].min()) if oka.any() else None
        rec[f"{nm}_max_active"] = fl(a[oka].max()) if oka.any() else None
    rec["reversed_pipes_reported"] = [int(k + 1) for k in np.where(m < 0)[0]] if finite else None
    loadH = float(np.sum(np.real(g("load_H"))))
    disH = float(np.sum(np.real(g("dis_power_H"))))
    rec["load_H_total"] = loadH
    if finite:
        rec["heat_balance_restored_MW"] = rec["HS1_restored"] + float(f("HS2_H")) + float(f("CCHP_H")) + disH - loadH
    hist = {}
    for k in ("nrevH", "minG_H", "nnegm_H", "hist_dmH", "maxFai_H", "rc_YH", "rc_Cs", "rc_Cr"):
        if k in W:
            hist[k] = vec(W[k])
    if hist:
        mg = np.array([np.nan if v is None or isinstance(v, str) else v for v in hist.get("minG_H", [])], float)
        rec["instr"] = {
            "n_iter_negative_G": int(np.sum(mg < 0)) if mg.size else None,
            "min_G": fl(np.nanmin(mg)) if mg.size and np.isfinite(mg).any() else None,
            "max_nrev": max([v for v in hist.get("nrevH", [0]) if isinstance(v, (int, float))], default=None),
            "final_nrev": hist.get("nrevH", [None])[-1],
            "max_nnegm_at_G": max([v for v in hist.get("nnegm_H", [0]) if isinstance(v, (int, float))], default=None),
            "min_rc_YH": fl(np.nanmin(np.array([np.nan if not isinstance(v, (int, float)) else v for v in hist.get("rc_YH", [np.nan])]))),
            "min_rc_Cs": fl(np.nanmin(np.array([np.nan if not isinstance(v, (int, float)) else v for v in hist.get("rc_Cs", [np.nan])]))),
            "min_rc_Cr": fl(np.nanmin(np.array([np.nan if not isinstance(v, (int, float)) else v for v in hist.get("rc_Cr", [np.nan])]))),
            "max_Fai": fl(np.nanmax(np.array([np.nan if not isinstance(v, (int, float)) else v for v in hist.get("maxFai_H", [np.nan])]))),
        }
        rec["hist"] = hist
    rec["m_pipeH"] = vec(m)
    rec["Ts_H"] = vec(Ts)
    rec["Tr_H"] = vec(Tr)
    json.dump(rec, open(os.path.join(run, "hf_heat.json"), "w", encoding="utf-8"), indent=0)
    print(rec.get("run_id"), rec["variant_label"][:12], rec.get("primary_class"), it, rec["converged"], rec["HS1_H"])


if __name__ == "__main__":
    main()
