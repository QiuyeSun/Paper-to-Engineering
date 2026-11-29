"""Driver of the S6 heat gates (xval/gates/heat.py) on a stamped snapshot (or the Mac checkout).

    python xval/drivers/heat_run.py run GATE [GATE ...]     execute registered gates through xval.run_gate (each
                                                            execution is judged and logged by the harness)
    python xval/drivers/heat_run.py blocked GATE ...        the to_be_imported gates: run_gate logs them not_run
    python xval/drivers/heat_run.py selfcheck WHAT [...]    development self-checks that are NOT gate executions:
                                                            one side at a time, never an engine value next to a
                                                            reference value (engine: convergence and its own
                                                            residual check; external codes: convergence, flow
                                                            directions and the residuals of the case's declared
                                                            equations on their own state). WHAT: engine-syn4,
                                                            engine-syn5, engine-barry, engine-barrysu, engine-ies134,
                                                            tespy-syn4, tespy-syn5, tespy-barrysu, tespy-barry-own,
                                                            tespy-ies134, solutil-workbook, solutil-barry-own,
                                                            solutil-ies134, phi-raw
Run from the snapshot root in the engine env (ai4r-ies-core), with XVAL_HOST set; the external env's interpreter
is $XVAL_EXT_PYTHON (default ~/anaconda3/envs/ai4r-ies-xval/bin/python).
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "iescore")]

import xval  # noqa: E402
from xval.gates import heat  # noqa: E402


def _summary(rec: dict) -> dict:
    q = {k: {kk: v.get(kk) for kk in ("n", "max_abs_diff", "max_ratio_to_bound", "n_outside_bound", "passed",
                                       "equal", "engine_only", "reference_only")
             if kk in v} for k, v in (rec.get("quantities") or {}).items()}
    return {"gate": rec["gate_id"], "outcome": rec["outcome"], "flags": rec["flags"],
            "partial_reasons": rec.get("partial_reasons"), "blocked_reason": rec.get("blocked_reason"),
            "error": (rec.get("error") or {}).get("message"), "quantities": q, "record_path": rec["record_path"],
            "record_sha256": rec["record_sha256"]}


def run(gates):
    out = []
    for g in gates:
        if g in heat.TO_BE_IMPORTED:
            rec = xval.run_gate(g, _never, area="heat_pp", command=" ".join(sys.argv),
                                notes="pandapipes/heat_multiloop is to_be_imported in the policy in force: no "
                                      "registered data")
        else:
            rec = xval.run_gate(g, heat.COMPUTE[g], area=heat.AREA[g], command=" ".join(sys.argv))
        s = _summary(rec)
        out.append(s)
        print(json.dumps(s, indent=1, default=str), flush=True)
    return out


def _never():
    raise RuntimeError("a to_be_imported gate is never computed (the harness logs it not_run before this)")


# ------------------------------------------------------------------------------------------ self-checks
def _engine(key):
    if key in ("syn4", "syn5"):
        doc, path, net, r, opts, Kfile, k_rel = heat._syn_engine(key)
        out = {"M2": heat.engine_summary(r), "M2_check": heat.engine_check(net, r), "K_vs_file_max_rel": k_rel}
        r3, _, prov = heat._m3_solve(net)
        out.update(M3=heat.engine_summary(r3), M3_check=heat.engine_check(net, r3), M3_prov=prov)
        return out
    if key == "barry":
        doc, path, K, info, opts = heat._barry_net_and_K()
        _, _, net, r, _ = heat._barry_engine_state()
        _, _, K2, info2, net_f, r_f, _ = heat._barry_frozen_engine()
        return {"colebrook": info, "shifrinson": heat.engine_summary(r), "shifrinson_check": heat.engine_check(net, r),
                "fixed_K": heat.engine_summary(r_f), "fixed_K_check": heat.engine_check(net_f, r_f)}
    if key == "barrysu":
        doc, path, K, net, r, opts = heat._barrysu_engine()
        return {"fixed_K": heat.engine_summary(r), "check": heat.engine_check(net, r)}
    if key == "ies134":
        states, opts, demo = heat._ies134_states()
        out = {}
        for st, prof, k, sr in states:
            for c, net, r in (("heat", sr.heat_net, sr.heat), ("cold", sr.cold_net, sr.cold)):
                out[f"{st}:{c}"] = {"summary": heat.engine_summary(r), "check": heat.engine_check(net, r),
                                    "n": [net.n, net.m], "flags": {k: str(v)[:200] for k, v in (r.flags or {}).items()}}
        return out
    raise KeyError(key)


def _ext_tespy(key):
    if key in ("syn4", "syn5", "barrysu"):
        path = heat.CASES[key]
        st = "solutil_test" if key == "barrysu" else "base"
        o, _ = heat.run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": st, "K_mode": "file",
                                                       "min_iter": heat.TESPY_MIN_ITER}, f"selfcheck_{key}_tespy")
    elif key == "barry-frozen":
        doc, path, K, info, opts = heat._barry_net_and_K()
        o, _ = heat.run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": heat.BARRY_STATE,
                                                       "K_mode": "override", "K_override": K.tolist(),
                                                       "rho": info["rho"], "min_iter": heat.TESPY_MIN_ITER},
                                 "selfcheck_barry_frozen_tespy")
    elif key == "barry-own":
        doc, path = heat.load_case("barry")
        consts = {c["name"]: c["value"] for c in doc["constants"]}
        rho, nu = float(consts["rho_kg_m3"]), float(consts["nu_m2_s"])
        o, _ = heat.run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": heat.BARRY_STATE,
                                                       "K_mode": "none", "rho": rho, "friction": "darcy",
                                                       "viscosity_Pa_s": nu * rho, "min_iter": heat.TESPY_MIN_ITER},
                                 "selfcheck_barry_own_tespy")
    elif key == "ies134":
        states, opts, demo = heat._ies134_states()
        res = {}
        for st, prof, k, sr in states[:2] + states[4:5]:
            for c, net, r in (("heat", sr.heat_net, sr.heat), ("cold", sr.cold_net, sr.cold)):
                xc = heat.ies134_xcase(net, r, f"selfcheck_{prof}_abc{k}_{c}")
                xp = heat._write_xcase(xc, f"selfcheck_{prof}_abc{k}_{c}")
                o, _ = heat.run_external("heat_ext_tespy.py", {"xcase_file": str(xp), "min_iter": heat.TESPY_MIN_ITER},
                                         f"selfcheck_ies134_{prof}_abc{k}_{c}")
                res[f"{st}:{c}"] = _tespy_digest(o)
        return res
    else:
        raise KeyError(key)
    return _tespy_digest(o)


def _tespy_digest(o):
    return {k: o.get(k) for k in ("status", "iterations", "slack_topology", "directions_converged", "flip_history",
                                  "scaled_residual_final", "scaled_residual_history_last", "unscaled_residual_final_max",
                                  "residual_history_tail", "m_return_mirror_maxdiff", "declared_residuals",
                                  "n_nodes", "n_pipes", "n_loops", "wall_s", "tespy_version", "final_residual_error",
                                  "tespy_log_warnings")}


def _ext_solutil(key):
    if key == "workbook":
        o, _ = heat.run_external("heat_ext_solutil.py", {"mode": "workbook", "workbook_sha256": heat.SOLUTIL_WORKBOOK_SHA,
                                                         "ite_tol": 1e-10, "case_file": str(heat.CASES["barrysu"]),
                                                         "state_id": heat.BARRYSU_STATE}, "selfcheck_workbook")
        return {k: (v if k not in ("shipped", "polished") else {kk: vv for kk, vv in v.items()
                                                              if kk not in ("m", "Ts", "Tr")})
                for k, v in o.items()}
    if key == "barry-own":
        doc, path = heat.load_case("barry")
        o, _ = heat.run_external("heat_ext_solutil.py", {"mode": "xcase", "case_file": str(path),
                                                         "state_id": heat.BARRY_STATE, "K_mode": "none",
                                                         "override_K": False, "m_init": 1.0, "ite_tol": 1e-10,
                                                         "tag": "selfcheck_barry_own"}, "selfcheck_barry_own_solutil")
    elif key == "barry-frozen":
        doc, path, K, info, opts = heat._barry_net_and_K()
        o, _ = heat.run_external("heat_ext_solutil.py", {"mode": "xcase", "case_file": str(path),
                                                         "state_id": heat.BARRY_STATE, "K_mode": "override",
                                                         "K_override": K.tolist(), "rho": info["rho"],
                                                         "override_K": True, "pin_slack": False, "ite_tol": 1e-10,
                                                         "tag": "selfcheck_barry_frozen"},
                                 "selfcheck_barry_frozen_solutil")
    elif key == "ies134":
        states, opts, demo = heat._ies134_states()
        res = {}
        for st, prof, k, sr in states[:1] + states[4:5]:
            xc = heat.ies134_xcase(sr.heat_net, sr.heat, f"selfcheck_{prof}_abc{k}_heat")
            xp = heat._write_xcase(xc, f"selfcheck_{prof}_abc{k}_heat")
            o, _ = heat.run_external("heat_ext_solutil.py", {"mode": "xcase", "xcase_file": str(xp), "override_K": True,
                                                             "pin_slack": True, "ite_tol": 1e-10,
                                                             "tag": f"selfcheck_{prof}_abc{k}"},
                                     f"selfcheck_ies134_solutil_{prof}_abc{k}")
            res[st] = _sol_digest(o)
        return res
    else:
        raise KeyError(key)
    return _sol_digest(o)


def _sol_digest(o):
    out = {k: o.get(k) for k in ("run_succeed", "n_loops", "pin_slack", "override_K", "declared_residuals_polished",
                                 "run_s", "build_s", "versions")}
    for lev in ("shipped", "polished"):
        if lev in o:
            out[lev] = {kk: vv for kk, vv in o[lev].items() if kk not in ("m", "Ts", "Tr")}
    return out


def selfcheck(items):
    out = {}
    for it in items:
        try:
            kind, key = it.split("-", 1)
            if kind == "engine":
                out[it] = _engine(key)
            elif kind == "tespy":
                out[it] = _ext_tespy(key)
            elif kind == "solutil":
                out[it] = _ext_solutil(key)
            elif it == "phi-raw":
                out[it] = {f"abc{k}": heat.hc.ies134_phi_raw(str(heat.REPO / "legacy" / "demo_mef"), k)[1]
                           for k in (1, 2, 3, 4)}
            else:
                raise KeyError(it)
        except Exception as e:  # noqa: BLE001
            out[it] = {"error": repr(e), "traceback": traceback.format_exc()[-3000:]}
        print(json.dumps({it: out[it]}, indent=1, default=str), flush=True)
    return out


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "run":
        run(args)
    elif cmd == "blocked":
        run(args)
    elif cmd == "selfcheck":
        selfcheck(args)
    else:
        raise SystemExit(__doc__)
