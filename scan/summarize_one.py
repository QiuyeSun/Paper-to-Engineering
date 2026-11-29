"""Summarize one scan run (legacy engine + injected inputs) and classify its outcome.

usage: python -I summarize_one.py <run_dir> [<legacy_demo_dir>] [<table_b1_ratings.csv>]
       (<legacy_demo_dir> defaults to $IES134_DEMO_DIR, else <repo>/legacy/demo_mef)

Reads run_dir/{inputs.json, exit.txt, octave.log, octave.err, legacy_ws.mat (if any)}; writes run_dir/summary.json.

Failure taxonomy (primary class, first match wins):
  CRASH          Octave exited non-zero (not a timeout) or no workspace was saved
  TIMEOUT        killed by the per-run wall-clock limit (the legacy gas loop is a while-loop with no cap)
  NAN            any NaN/Inf/complex in the solved state (V, angles, branch flows, gen P/Q, gas P/flows,
                 heat/cold T and flows, slack and CCHP quantities)
  MATPOWER_FAIL  runpf success == 0
  SILENT_ITER_CAP  cold or heat loop ended at its 100-iteration cap with the increment still above tolerance
                 (the legacy code does not report this)
  SILENT_BAD_STATE  every legacy stopping rule was met and all values are finite, but the state fails a physical
                 plausibility check (heat/cold temperatures outside [Ta=-5, 120] / [-5, 12] degC; heat global balance
                 HS1+HS2+CCHP_H+dis-load outside [-0.1, max(3, 0.1*load)] MW; cold balance |CCHP_C-(load-EC)| > 0.5 MW;
                 gas node balance |sum supply - sum load| > 1 m3/h; any V outside [0.5, 1.5] p.u.)
  OK_WITH_LIMIT_VIOLATIONS  solved, but a source-documented limit is violated (bus V outside Edata
                 Vmin/Vmax; gas P outside 0.2-0.4 MPa [paper p.5]; branch loading > paper Table B1 rating;
                 DS > 2x31.5 MVA, GS1 > 8000 m3/h, HS1 > 50 MW [paper p.6]; CCHP electric > 20 MW [config];
                 generator Q outside Edata Qmin/Qmax, which runpf does not enforce)
  OK             none of the above
Overlay DEFERRED_CCHP_CASE: a failure class (CRASH..SILENT_ITER_CAP) whose origin is the cold network or
the CCHP coupling (cold loop cap, first non-finite value in cold/CCHP quantities). The primary mechanism is
kept in `primary_class`; `taxonomy_class` carries the overlay.
"""
import csv
import json
import math
import os
import re
import sys

import numpy as np
import scipy.io as sio

HERE = os.path.dirname(os.path.abspath(__file__))
run = sys.argv[1]
# Demo label files: the argument, else $IES134_DEMO_DIR, else <repo>/legacy/demo_mef (the shared convention)
legacy_dir = sys.argv[2] if len(sys.argv) > 2 else (os.environ.get("IES134_DEMO_DIR")
                                                    or os.path.join(os.path.dirname(HERE), "legacy", "demo_mef"))
ratings_csv = sys.argv[3] if len(sys.argv) > 3 else os.path.join(HERE, "table_b1_ratings.csv")

LIM = dict(gasP_min=200.0, gasP_max=400.0, DS_S_max=63.0, GS1_max=8000.0, HS1_max=50.0, CCHP_E_max=20.0)


def labels(fn, name):
    try:
        txt = open(os.path.join(legacy_dir, fn), encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    m = re.search(rf"{re.escape(name)}\s*=\s*\[(.*?)\]", txt, flags=re.S)
    return re.findall(r'"([^"]*)"', m.group(1)) if m else []


EBUS = labels("e_text.m", "Ebus_num_text")
GNODE = labels("g_text.m", "Gnode_text")
HNODE = labels("h_text.m", "Hnode_text")
CNODE = labels("c_text.m", "Cnode_text")


def lab(L, i):
    return L[i] if 0 <= i < len(L) else str(i + 1)


rat = {}
with open(ratings_csv, encoding="utf-8") as fh:
    for r in csv.DictReader(fh):
        if r["rating_MVA"]:
            rat[int(r["demo_row"])] = float(r["rating_MVA"])

rec = {"run_dir": run}
inp = json.load(open(os.path.join(run, "inputs.json"), encoding="utf-8"))
for k in ("run_id", "set", "ts", "data_row", "wtpv", "q_rule", "label", "note"):
    rec[k] = inp.get(k)
R = inp["rows"]
rec.update(in_P=sum(R["P"]), in_Q=sum(R["Q"]), in_H=sum(R["H"]), in_G=sum(R["G"]), in_C=sum(R["C"]),
           in_WT=sum(R["WT"]), in_WT1=R["WT"][0], in_PV=sum(R["PV"]))
rec["in_netE"] = rec["in_P"] - rec["in_WT"] - rec["in_PV"]
sys.path.insert(0, HERE)
import demo_io  # noqa: E402
rec["in_H_zero_nodes"] = ",".join(n for n, v in zip(demo_io.H_NODES, R["H"]) if v == 0.0)
rec["in_G_zero_nodes"] = ",".join(n for n, v in zip(demo_io.G_NODES, R["G"]) if v == 0.0)
rec["in_P_zero_nodes"] = ",".join(n for n, v in zip(demo_io.E_NODES, R["P"]) if v == 0.0)
rec["in_C_zero_nodes"] = ",".join(n for n, v in zip(demo_io.C_NODES, R["C"]) if v == 0.0)

ex = open(os.path.join(run, "exit.txt"), encoding="utf-8").read() if os.path.exists(os.path.join(run, "exit.txt")) else ""
m = re.search(r"EXIT=(-?\d+)", ex)
rec["exit_code"] = int(m.group(1)) if m else None
m = re.search(r"host=(\S+)", ex)
rec["host"] = m.group(1) if m else ""
m = re.search(r"blas_threads=(\S+)", ex)
rec["blas_threads"] = m.group(1) if m else ""
if os.path.exists(os.path.join(run, "octave.log")):
    log = open(os.path.join(run, "octave.log"), errors="replace", encoding="utf-8").read()
elif os.path.exists(os.path.join(run, "octave.log.gz")):
    import gzip
    log = gzip.open(os.path.join(run, "octave.log.gz"), "rt", errors="replace", encoding="utf-8").read()
else:
    log = ""
err = open(os.path.join(run, "octave.err"), errors="replace", encoding="utf-8").read() if os.path.exists(os.path.join(run, "octave.err")) else ""
m = re.search(r"Elapsed \(wall clock\) time.*: (.*)", err)
if m:
    parts = [float(x) for x in m.group(1).strip().split(":")]
    s = 0.0
    for p in parts:
        s = s * 60 + p
    rec["wall_s"] = s
m = re.search(r"Maximum resident set size \(kbytes\): (\d+)", err)
rec["maxrss_MB"] = int(m.group(1)) / 1024 if m else None
errlines = [l for l in err.splitlines() if l.startswith("error:")]
rec["octave_error"] = errlines[0][:300] if errlines else ""
warn = [l for l in err.splitlines() if l.startswith("warning:")]
rec["n_warnings"] = len(warn)
rec["warn_singular"] = sum(("singular" in l) for l in warn)
rec["warn_first"] = warn[0][:200] if warn else ""
nr = re.search(r"Newton's method (power flow )?converged in (\d+) iterations", log)
rec["mp_log_converged"] = bool(nr)
rec["mp_log_iterations"] = int(nr.group(2)) if nr else None
rec["mp_log_did_not_converge"] = bool(re.search(r"did not converge", log))
rec["mp_output_seen"] = "MATPOWER" in log or "System Summary" in log

wsp = os.path.join(run, "legacy_ws.mat")
rec["ws_saved"] = os.path.exists(wsp)
timed_out = rec["exit_code"] in (124, 137)
rec["timed_out"] = timed_out

nonfinite = {}
origin = ""
if rec["ws_saved"]:
    W = sio.loadmat(wsp, squeeze_me=True, struct_as_record=False)

    def g(k, default=np.nan):
        return W[k] if k in W else default

    def f(k):
        v = np.asarray(g(k)).ravel()
        if v.size == 0:
            return float("nan")
        x = v[0]
        return complex(x) if np.iscomplexobj(v) else float(x)

    E = W["E_results"]
    bus = np.asarray(E.bus)
    gen = np.asarray(E.gen)
    br = np.asarray(E.branch)
    groups = {
        "cold": ["m_pipeC", "Ts_C", "Tr_C", "CCHP_C"],
        "heat": ["m_pipeH", "Ts_H", "Tr_H", "HS1_H"],
        "cchp": ["CCHP_E", "CCHP_G", "CCHP_QT"],
        "electric": None,
        "gas": ["f_pipeG", "Pnode_G", "GS1_G", "I_ERROR_G"],
    }
    for grp, keys in groups.items():
        if keys is None:
            arrs = {"Vm": bus[:, 7], "Va": bus[:, 8], "genPQ": gen[:, 1:3], "brPQ": br[:, 13:17] if br.shape[1] >= 17 else br}
        else:
            arrs = {k: np.asarray(g(k)) for k in keys}
        for k, a in arrs.items():
            a = np.asarray(a)
            bad = []
            if np.iscomplexobj(a) and np.any(np.abs(np.imag(a)) > 0):
                bad.append("complex")
            if a.dtype.kind in "fc":
                if np.any(np.isnan(a)):
                    bad.append("nan")
                if np.any(np.isinf(a)):
                    bad.append("inf")
            if bad:
                nonfinite[f"{grp}:{k}"] = bad
                if not origin:
                    origin = grp
    rec["nonfinite"] = ";".join(f"{k}={'/'.join(v)}" for k, v in nonfinite.items())
    rec["nan_origin"] = origin

    rec["mp_success"] = int(np.asarray(E.success).ravel()[0])
    rec["mp_iterations"] = int(np.asarray(E.iterations).ravel()[0]) if hasattr(E, "iterations") else None
    for nm in ("C", "H"):
        it = f(f"Iter_{nm}")
        er = f(f"MAX_mERROR_{nm}")
        tol = f(f"Tol_ERROR_{nm}")
        rec[f"Iter_{nm}"] = it
        rec[f"err_{nm}"] = er
        rec[f"cap_{nm}"] = bool(it >= 100 and not (er <= tol))
    rec["Iter_G"] = f("Iter_G")
    rec["err_G"] = f("I_ERROR_G")
    rec["gas_loop_exit_by_nan"] = bool(isinstance(rec["err_G"], float) and math.isnan(rec["err_G"]))

    def rng(a, L, nm, mask=None):
        a = np.asarray(a)
        if np.iscomplexobj(a):
            a = np.real(a)
        a = a.astype(float)
        idx = np.arange(a.size)
        if mask is not None:
            a, idx = a[mask], idx[mask]
        fin = np.isfinite(a)
        if not fin.any():
            rec.update({f"{nm}_min": None, f"{nm}_max": None, f"{nm}_min_at": "", f"{nm}_max_at": ""})
            return
        a, idx = a[fin], idx[fin]
        rec[f"{nm}_min"] = float(a.min())
        rec[f"{nm}_max"] = float(a.max())
        rec[f"{nm}_min_at"] = lab(L, int(idx[a.argmin()]))
        rec[f"{nm}_max_at"] = lab(L, int(idx[a.argmax()]))

    Vm = bus[:, 7]
    rng(Vm, EBUS, "V")
    rng(bus[:, 8], EBUS, "Va")
    Pg = np.asarray(g("Pnode_G"))
    rng(Pg, GNODE, "gasP")
    Ts = np.asarray(g("Ts_H"), dtype=complex if np.iscomplexobj(g("Ts_H")) else float)
    act = np.ones(Ts.size, bool)
    if Ts.size >= 104:
        act[[50, 103]] = np.real(Ts[[50, 103]]) != 0
    rng(g("Ts_H"), HNODE, "TsH", act)
    rng(g("Tr_H"), HNODE, "TrH", act)
    rng(g("Ts_C"), CNODE, "TsC")
    rng(g("Tr_C"), CNODE, "TrC")
    mH = np.real(np.asarray(g("m_pipeH"), dtype=complex))
    rec["heat_pipes_reversed"] = int(np.sum(mH < 0))
    rec["heat_pipes_zero"] = int(np.sum(mH == 0))
    mC = np.real(np.asarray(g("m_pipeC"), dtype=complex))
    rec["cold_pipes_negative"] = int(np.sum(mC < 0))
    fG = np.real(np.asarray(g("f_pipeG"), dtype=complex))
    pipeG = np.asarray(g("pipeG"))
    rec["gas_pipes_reversed"] = int(np.sum(fG < 0))

    for k in ("CCHP_C", "CCHP_E", "CCHP_G", "CCHP_H", "HS1_H", "HS2_H", "GS1_G", "P2G_G"):
        v = f(k)
        rec[k] = v.real if isinstance(v, complex) else v
    rec["DS_P"] = float(gen[0, 1]); rec["DS_Q"] = float(gen[0, 2])
    rec["DS_S"] = float(math.hypot(gen[0, 1], gen[0, 2]))
    rec["CCHPbus111_P"] = float(gen[1, 1]); rec["CCHPbus111_Q"] = float(gen[1, 2])
    rec["WT1ES7bus19_P"] = float(gen[2, 1]); rec["WT1bus19_Q"] = float(gen[2, 2])
    rec["loss_P"] = float(np.sum(br[:, 13] + br[:, 15]))
    rec["loss_Q"] = float(np.sum(br[:, 14] + br[:, 16]))
    rec["load_P_total"] = float(bus[:, 2].sum()); rec["load_Q_total"] = float(bus[:, 3].sum())
    rec["load_H_total"] = float(np.real(np.sum(g("load_H"))))
    rec["load_G_total"] = float(np.real(np.sum(g("load_G"))))
    rec["load_C_total"] = float(np.real(np.sum(g("load_C"))))

    # limits ------------------------------------------------------------------
    Ed = W["E_data"]
    vmax = np.asarray(Ed.bus)[:, 11]; vmin = np.asarray(Ed.bus)[:, 12]
    finV = np.isfinite(Vm)
    rec["n_V_low"] = int(np.sum(finV & (Vm < vmin - 1e-9)))
    rec["n_V_high"] = int(np.sum(finV & (Vm > vmax + 1e-9)))
    Pgr = np.real(Pg)
    finP = np.isfinite(Pgr) & ~(np.abs(np.imag(np.asarray(Pg, dtype=complex))) > 0)
    rec["n_gasP_low"] = int(np.sum(finP & (Pgr < LIM["gasP_min"])))
    rec["n_gasP_high"] = int(np.sum(finP & (Pgr > LIM["gasP_max"])))
    Sf = np.hypot(br[:, 13], br[:, 14]); St = np.hypot(br[:, 15], br[:, 16])
    S = np.maximum(Sf, St)
    load = np.full(S.size, np.nan)
    for k, rv in rat.items():
        if k - 1 < S.size and rv > 0:
            load[k - 1] = S[k - 1] / rv
    finL = np.isfinite(load)
    rec["n_lines_over"] = int(np.sum(finL & (load > 1.0)))
    if finL.any():
        j = int(np.nanargmax(np.where(finL, load, -1)))
        rec["max_line_loading"] = float(load[j]); rec["max_line_loading_at"] = f"E{j + 1}"
        rec["lines_over"] = ",".join(f"E{i + 1}" for i in np.where(finL & (load > 1.0))[0])
    rec["flag_DS_over"] = bool(rec["DS_S"] > LIM["DS_S_max"])
    rec["flag_GS1_over"] = bool(np.isfinite(rec["GS1_G"]) and rec["GS1_G"] > LIM["GS1_max"])
    rec["flag_HS1_over"] = bool(np.isfinite(rec["HS1_H"]) and rec["HS1_H"] > LIM["HS1_max"])
    rec["flag_CCHP_over"] = bool(np.isfinite(rec["CCHP_E"]) and rec["CCHP_E"] > LIM["CCHP_E_max"])
    qmax = np.asarray(Ed.gen)[:, 3]; qmin = np.asarray(Ed.gen)[:, 4]
    Qg = gen[:, 2]
    qv = [i for i in range(gen.shape[0]) if (qmax[i] != 0 or qmin[i] != 0) and (Qg[i] > qmax[i] + 1e-6 or Qg[i] < qmin[i] - 1e-6)]
    rec["gen_Q_limit_viol"] = ",".join(f"gen{i + 1}@bus{int(gen[i, 0])}" for i in qv)
    # informational ([S] screening, not source limits)
    rec["flag_DS_reverse"] = bool(rec["DS_P"] < 0)
    tsH = rec.get("TsH_max")
    rec["flag_TsH_above_source"] = bool(tsH is not None and tsH > 120 + 1e-6)
    rec["flag_TsC_below_Ta"] = bool(rec.get("TsC_min") is not None and rec["TsC_min"] < -5)
    rec["legacy_wall_s"] = f("legacy_wall_s")

# physical plausibility of finite, "converged" states --------------------------------
bad_state = []
if rec["ws_saved"] and not nonfinite:
    Ta = -5.0
    TsHr = np.real(np.asarray(g("Ts_H"), dtype=complex)); TrHr = np.real(np.asarray(g("Tr_H"), dtype=complex))
    actH = np.ones(TsHr.size, bool)
    if TsHr.size >= 104:
        actH[[50, 103]] = TsHr[[50, 103]] != 0
    rec["heat_T_out_of_bounds"] = int(np.sum((TsHr[actH] < Ta - 1e-6) | (TsHr[actH] > 120 + 1e-6)) +
                                      np.sum((TrHr[actH] < Ta - 1e-6) | (TrHr[actH] > 120 + 1e-6)))
    loadH = float(np.real(np.sum(g("load_H"))))
    disH = float(np.real(np.sum(g("dis_power_H"))))
    balH = float(np.real(f("HS1_H"))) + float(np.real(f("HS2_H"))) + float(np.real(f("CCHP_H"))) + disH - loadH
    rec["heat_balance_MW"] = balH
    if rec["heat_T_out_of_bounds"] or not (-0.1 <= balH <= max(3.0, 0.1 * loadH)):
        bad_state.append("heat")
    TsCr = np.real(np.asarray(g("Ts_C"), dtype=complex)); TrCr = np.real(np.asarray(g("Tr_C"), dtype=complex))
    rec["cold_T_out_of_bounds"] = int(np.sum((TsCr < Ta - 1e-6) | (TsCr > 12 + 1e-6)) + np.sum((TrCr < Ta - 1e-6) | (TrCr > 12 + 1e-6)))
    supC = np.real(np.asarray(g("supply_C"), dtype=complex))
    netC = float(np.sum(np.real(np.asarray(g("load_C"), dtype=complex)))) - float(np.sum(supC[1:]))
    rec["cold_balance_MW"] = float(np.real(f("CCHP_C"))) - netC
    if rec["cold_T_out_of_bounds"] or abs(rec["cold_balance_MW"]) > 0.5:
        bad_state.append("cold")
    supG = np.real(np.asarray(g("supply_G"), dtype=complex)); ldG = np.real(np.asarray(g("load_G"), dtype=complex))
    rec["gas_balance_m3h"] = float(np.sum(supG) - np.sum(ldG))
    if abs(rec["gas_balance_m3h"]) > 1.0:
        bad_state.append("gas")
    if np.any((bus[:, 7] < 0.5) | (bus[:, 7] > 1.5)):
        bad_state.append("electric")
rec["bad_state"] = ",".join(bad_state)

# classification -------------------------------------------------------------
viol = []
if rec["ws_saved"]:
    for k, nm in (("n_V_low", "V_low"), ("n_V_high", "V_high"), ("n_gasP_low", "gasP_low"),
                  ("n_gasP_high", "gasP_high"), ("n_lines_over", "line_over")):
        if rec.get(k):
            viol.append(nm)
    for k, nm in (("flag_DS_over", "DS_cap"), ("flag_GS1_over", "GS1_cap"), ("flag_HS1_over", "HS1_cap"),
                  ("flag_CCHP_over", "CCHP_cap")):
        if rec.get(k):
            viol.append(nm)
    if rec.get("gen_Q_limit_viol"):
        viol.append("gen_Q")
rec["violations"] = ",".join(viol)
rec["violations_excl_lines"] = ",".join(v for v in viol if v != "line_over")

if timed_out:
    pc = "TIMEOUT"
    origin = "gas loop (after MATPOWER output)" if rec["mp_output_seen"] else "before electric solve (cold/heat loops)"
elif (rec["exit_code"] not in (0, None)) or not rec["ws_saved"]:
    pc = "CRASH"
elif nonfinite:
    pc = "NAN"
elif rec.get("mp_success") == 0:
    pc = "MATPOWER_FAIL"
elif rec.get("cap_C") or rec.get("cap_H"):
    pc = "SILENT_ITER_CAP"
    origin = "cold" if rec.get("cap_C") else "heat"
elif bad_state:
    pc = "SILENT_BAD_STATE"
    origin = bad_state[0]
elif viol:
    pc = "OK_WITH_LIMIT_VIOLATIONS"
else:
    pc = "OK"
rec["primary_class"] = pc
rec["failure_origin"] = origin
deferred = pc in ("CRASH", "TIMEOUT", "NAN", "MATPOWER_FAIL", "SILENT_ITER_CAP", "SILENT_BAD_STATE") and origin in ("cold", "cchp")
rec["deferred_cchp"] = bool(deferred)
rec["taxonomy_class"] = "DEFERRED_CCHP_CASE" if deferred else pc


def clean(v):
    if isinstance(v, (np.floating,)):
        v = float(v)
    if isinstance(v, (np.integer,)):
        v = int(v)
    if isinstance(v, (np.bool_,)):
        v = bool(v)
    if isinstance(v, complex):
        v = f"{v.real!r}{v.imag:+}j"
    if isinstance(v, float) and not math.isfinite(v):
        v = str(v)
    return v


json.dump({k: clean(v) for k, v in rec.items()}, open(os.path.join(run, "summary.json"), "w", encoding="utf-8"), indent=0)
print(rec["run_id"], rec["taxonomy_class"], rec.get("violations", ""))
