"""S6 heat gates of stage S6a of the policy in force (cases/s6/policy_v<N>.yaml): compute functions for xval.run_gate
(the harness judges and logs them).

Gates (registered in cases/s6/policy_v2.yaml, carried or changed by later versions): barry_liu2016/paper
BARRY-C-SLACK, -LOSS, -REVERSED, -TREE, -LOOP (report only), -T-ROUTE (report only), BARRY-A-FROZENK-TESPY,
BARRY-A-FROZENK-SOLUTIL, BARRY-R-OWNLAW (report only); barry_solutil/test_workbook BARRYSU-A-TESPY, -A-SOLUTIL,
-B-SOLUTIL-SHIPPED, -R-BENCH (report only); ies134/abc1_4 IES134-A-TESPY, -A-SOLUTIL, -B-SOLUTIL-SHIPPED, -A-PHI;
synthetic/grid_multisource(_5x5) SYN-A-TESPY, SYN5-A-TESPY, SYN-A-M3, SYN5-A-M3. pandapipes/heat_multiloop (PP-HEAT-C,
PP-HEAT-A-PANDAPIPES) is to_be_imported: the harness logs it not_run by itself.

Engine side: iescore (this snapshot's iescore/), run in the engine env (ai4r-ies-core) at the gate's registered
engine run setting (iescore_M2_tight: ThermalOptions(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000,
stall_outer=400), other fields default; iescore_M3: solver 'unified', hash-pinned). The benchmark-case files are
turned into ThermalNet here, independently of the external converter (xval/drivers/heat_ext_common.py).
External side: TESPy and SolUtil run in their own env (ai4r-ies-xval; $XVAL_EXT_PYTHON, default
~/anaconda3/envs/ai4r-ies-xval/bin/python) as subprocesses of the adapters xval/drivers/heat_ext_tespy.py and
heat_ext_solutil.py (stdlib + numpy + the external code; they read the neutral case JSON, never iescore, rule R7).
Their spec and output files go to a work directory outside the snapshot ($XVAL_HEAT_WORK, default
<snapshot>_work next to it) and are hashed into the record (outputs).

Conventions fixed by the policy and the case files (each compute function states its own in the record notes):
  * engine values are the gate's 'engine', the other code's (or the published / stored answers, or M2 for the M3
    gates) the 'reference'; arrays are concatenated over the registered states and labelled per element;
  * heat_slack_nodal_MW = s cp inj (Ts_set - Tr_slack) (definitions.slack_power.nodal), enthalpy-exact = the heater's
    heat (iescore slack_exact, TESPy slack heater Q);
  * shared inputs (rule R8): frozen K vectors and the IES134 network export carry their sha256 and origin; an
    input whose origin is the engine under test says so (critic gap G9).
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np

import xval

REPO = Path(xval.__file__).resolve().parents[1]
DRIVERS = REPO / "xval" / "drivers"
sys.path.insert(0, str(DRIVERS))
import heat_ext_common as hc  # noqa: E402  (stdlib + numpy; used here only for neutral helpers and hashes)

TIGHT = {"tol_hyd_mass": 1e-15, "tol_q": 1e-14, "tol_T": 1e-13, "max_outer": 2000, "stall_outer": 400}
M3_SHA = "ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3"
SOLUTIL_WORKBOOK_SHA = "448b9d7b5ad6e632239fa24f71e3863346b61eb3505566cdbc41efb6308fe662"
CASES = {
    "barry": REPO / "cases/benchmarks/barry_liu2016/barry_liu2016_paper.json",
    "barrysu": REPO / "cases/benchmarks/barry_solutil/barry_solutil_test_workbook.json",
    "syn4": REPO / "cases/benchmarks/synthetic/synthetic_grid_multisource_4x4.json",
    "syn5": REPO / "cases/benchmarks/synthetic/synthetic_grid_multisource_5x5.json",
}
BARRY_STATE = "sincal_heat_only"
BARRYSU_STATE = "solutil_test"
IES134_STATES = [f"{p}/abc{k}" for p in ("legacy", "corrected") for k in (1, 2, 3, 4)]
TESPY_MIN_ITER = 12


# ====================================================================================== engine side
def _iescore():
    p = str(REPO / "iescore")
    if p not in sys.path:
        sys.path.insert(0, p)
    import iescore.thermal as th
    return th


def tight_options():
    th = _iescore()
    return th.ThermalOptions(**TIGHT)


def converged_of(results):
    """'converged' of the engine solve(s) of a run setting (decision D2: an engine solve that did not converge makes
    the execution partial): a bool for one result, {label: bool} for several."""
    if results is None:
        return None
    if isinstance(results, dict):
        return {str(k): bool(v.converged) for k, v in results.items()}
    return bool(results.converged)


def setting_m2_tight(opts, results=None) -> dict:
    """The iescore_M2_tight values as read back from the options object that ran, with the solves' convergence."""
    vals = {k: getattr(opts, k) for k in TIGHT}
    vals["other_fields"] = "ThermalOptions defaults"
    if results is not None:
        vals["converged"] = converged_of(results)
    return {"iescore_M2_tight": vals}


def load_case(key):
    p = CASES[key]
    return json.loads(p.read_text(encoding="utf-8")), p


def engine_net(doc, state_id, friction="shifrinson", K=None, nu=None, rho=None):
    """iescore ThermalNet of a benchmark-case heat network (file order of nodes and pipes kept)."""
    th = _iescore()
    mdl, net = doc["model"]["heat"], doc["network"]["heat"]
    st = {s["state_id"]: s for s in doc["states"]}[state_id]
    bnd = st["boundary"]
    consts = {c["name"]: c["value"] for c in doc.get("constants", [])}
    nid = {n["id"]: i for i, n in enumerate(net["nodes"])}
    slack_id = bnd.get("slack_node", mdl["slack_node"])
    inj = {e["node"]: float(e["injection_MW"]) for e in bnd.get("heat_fixed_injection", [])}
    phi = np.zeros(len(net["nodes"]))
    for i, n in enumerate(net["nodes"]):
        if n["id"] == slack_id:
            continue
        if n["role"] == "load":
            phi[i] = float(n["load_MW"])
        elif n["role"] == "source":
            phi[i] = -inj[n["id"]]
    D = np.array([p["D_mm"] for p in net["pipes"]], float)
    lam = np.array([p["lambda_W_mK"] for p in net["pipes"]], float)
    rough = [p.get("rough_mm") for p in net["pipes"]]
    rough = (np.array(rough, float) if all(r is not None for r in rough)
             else np.full(len(net["pipes"]), float(consts.get("rough_mm", 0.5))))
    rough_mm = float(rough[0]) if np.all(rough == rough[0]) else rough
    if rho is None:
        rho = mdl.get("rho_kg_m3") or consts.get("rho_kg_m3") or consts.get("density_kg_m3") or 1000.0
    kw = {}
    if friction == "fixed_K":
        kw = {"friction": "fixed_K", "K_fixed": np.asarray(K, float)}
    elif friction == "colebrook":
        kw = {"friction": "colebrook", "nu": float(nu)}
    conv = mdl["slack_convention"]
    return th.ThermalNet(
        fn=[nid[p["from"]] for p in net["pipes"]], tn=[nid[p["to"]] for p in net["pipes"]],
        L_m=[p["L_m"] for p in net["pipes"]], D_mm=D, U=lam / (np.pi * D / 1000.0), slack=nid[slack_id], phi=phi,
        Ts_set=float(mdl["Ts_supply_C"]), To=float(mdl["To_load_C"]), Ta=float(mdl["Ta_C"]),
        cp=float(mdl["cp_J_kgK"]) / 1000.0, rho=float(rho), rough_mm=rough_mm,
        alpha=float(mdl.get("local_loss_alpha_dimless", 0.0)), mode="heat", mass_factor=1.0,
        load_return="mix" if mdl["load_return"] == "mix" else "fixed",
        slack_mode="mix" if conv == "mix" else "pin",
        node_labels=[str(n["id"]) for n in net["nodes"]], pipe_labels=[str(p["id"]) for p in net["pipes"]], **kw)


def solve_m2_tight(net):
    th = _iescore()
    opts = tight_options()
    r = th.solve_thermal(net, opts, solver="decoupled")
    return r, opts


def engine_summary(r) -> dict:
    lad = r.ladder or {}
    out = {"converged": bool(r.converged), "outer_iterations": int(r.outer_iterations),
           "newton_iterations": int(r.newton_iterations), "message": r.message, "solver": r.solver,
           "ladder_used": bool(lad.get("used")), "ladder_level": lad.get("level"),
           "flags": sorted(str(k) for k in (r.flags or {})), "n_inactive_nodes": int(np.sum(~np.asarray(r.node_active))),
           "n_inactive_pipes": int(np.sum(~np.asarray(r.pipe_active)))}
    fr = (r.flags or {}).get("friction")
    if fr:
        out["friction"] = {k: fr.get(k) for k in ("law", "converged", "iterations", "K_change_last")}
    return out


def engine_check(net, r) -> dict:
    th = _iescore()
    chk = th.check_result(net, r, tol_mass=1e-9, tol_law_rel=1e-9, tol_T=1e-9)
    return {k: (v if isinstance(v, (bool, int, float, str, type(None))) else str(v)) for k, v in chk.items()}


def _require_converged(tag, r):
    if not r.converged:
        return f"{tag}: the engine did not converge ({r.message}); its values are compared as they are"
    return None


# ====================================================================================== external side
def ext_python() -> str:
    p = os.environ.get("XVAL_EXT_PYTHON") or str(Path.home() / "anaconda3/envs/ai4r-ies-xval/bin/python")
    if not Path(p).is_file():
        raise xval.Blocked(f"the external env's interpreter {p} (ai4r-ies-xval: TESPy 0.11.3, SolUtil 0.1.0, "
                           "Solverz 0.11.1) is not available on this host")
    return p


def workdir() -> Path:
    w = Path(os.environ.get("XVAL_HEAT_WORK") or (REPO.parent / f"{REPO.name}_work"))
    w.mkdir(parents=True, exist_ok=True)
    return w


def run_external(adapter: str, spec: dict, tag: str, timeout: float = 3600) -> tuple:
    """Run an external adapter in the external env; returns (output dict, [spec path, output path])."""
    py = ext_python()
    d = workdir() / f"{tag}_{time.strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    d.mkdir(parents=True)
    spec = dict(spec, workdir=str(d))
    sp, op = d / "spec.json", d / "out.json"
    sp.write_text(json.dumps(spec, indent=1, default=hc.jsonable), encoding="utf-8")
    env = dict(os.environ)
    env["PATH"] = str(Path(py).parent) + os.pathsep + env.get("PATH", "")      # IPOPT for SolUtil's hydraulics
    for k in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(k, None)
    p = subprocess.run([py, "-I", str(DRIVERS / adapter), str(sp), str(op)], env=env, capture_output=True,
                       timeout=timeout, cwd=str(d))
    (d / "stdout.txt").write_bytes(p.stdout + b"\n--- stderr ---\n" + p.stderr)
    logs = [str(d / "stdout.txt")]                 # decision D7: kept by the harness on the error path too
    if not op.is_file():
        raise xval.attach_logs(RuntimeError(f"{adapter} wrote no output (rc {p.returncode}): "
                                            f"{p.stderr.decode('utf-8', 'replace')[-1500:]}"), logs)
    out = json.loads(op.read_text(encoding="utf-8"))
    if not out.get("ok"):
        raise xval.attach_logs(RuntimeError(f"{adapter} failed: {out.get('error')}\n"
                                            f"{out.get('traceback', '')[-2500:]}"), logs)
    return out, [str(sp), str(op), str(d / "stdout.txt")]


def tespy_settings(outs: list) -> tuple:
    """(settings, summary) of one or more TESPy solves: min_iter as passed, the largest scaled residual at the
    returned states (TESPy's own residual measure, re-evaluated after its last update)."""
    res = []
    for o in outs:
        v = o.get("scaled_residual_final")
        res.append(v if v is not None else o.get("scaled_residual_history_last"))
    worst = max(res) if res and all(x is not None for x in res) else None
    s = {"tespy": {"min_iter": TESPY_MIN_ITER, "scaled_residual": worst, "version": outs[0].get("tespy_version"),
                   "residual_measure": "TESPy problem.scaled_residual() max at the returned state"},
         "external_tight": {"achieved_residual": worst, "code": "tespy",
                            "measure": "TESPy's own scaled residual (dimensionless), max over the solves"}}
    summ = [{"status": o.get("status"), "iterations": o.get("iterations"), "slack_topology": o.get("slack_topology"),
             "directions_converged": o.get("directions_converged"), "flip_rounds": len(o.get("flip_history", [])),
             "scaled_residual_final": o.get("scaled_residual_final"),
             "residual_history_tail": o.get("residual_history_tail"),
             "unscaled_residual_final_max": o.get("unscaled_residual_final_max"),
             "m_return_mirror_maxdiff": o.get("m_return_mirror_maxdiff"),
             "declared_residuals": o.get("declared_residuals"), "K_sha256": o.get("K_sha256"),
             "adapter_sha256": o.get("adapter_sha256"), "common_sha256": o.get("common_sha256"),
             "tespy_log_warnings": o.get("tespy_log_warnings")} for o in outs]
    return s, summ


def _tespy_ok(o):
    probs = []
    if not o.get("directions_converged"):
        probs.append(f"flow directions not settled after {len(o.get('flip_history', []))} rounds")
    if o.get("status") not in (0, 1):
        probs.append(f"TESPy status {o.get('status')}")
    return probs


# ====================================================================================== shared helpers
def _labels(prefix, labels):
    return [f"{prefix}{x}" for x in labels]


def _nodal_temperature_arrays(r):
    return np.asarray(r.Ts, float), np.asarray(r.Tr, float)


def _barry_net_and_K():
    """Barry paper SINCAL heat-only state: the engine's Colebrook solve (nu 4.13e-7, rho 977.8, roughness 0.4 mm,
    alpha 0) at iescore_M2_tight and the frozen K evaluated once at its converged state (frozen_K_barry)."""
    doc, path = load_case("barry")
    consts = {c["name"]: c["value"] for c in doc["constants"]}
    rho, nu = float(consts["rho_kg_m3"]), float(consts["nu_m2_s"])
    net_c = engine_net(doc, BARRY_STATE, friction="colebrook", nu=nu, rho=rho)
    r_c, opts = solve_m2_tight(net_c)
    if not r_c.converged:
        raise RuntimeError(f"the engine's Colebrook solve (origin of frozen_K_barry) did not converge: {r_c.message}")
    K = np.asarray(net_c.K_at(r_c.m), float)
    info = {"rho": rho, "nu": nu, "roughness_mm": sorted({p["rough_mm"] for p in doc["network"]["heat"]["pipes"]}),
            "alpha": doc["model"]["heat"]["local_loss_alpha_dimless"], "colebrook_solve": engine_summary(r_c),
            "K_used_vs_K_at_state_max_rel": float(np.max(np.abs(np.asarray(r_c.friction_state["K_used"]) / K - 1.0)))}
    return doc, path, K, info, opts


def _frozenK_origin(info):
    return ("frozen_K_barry: K = 8 f L / (pi^2 rho D^5), Colebrook-White f(Re) of iescore (opt-in law 'colebrook', "
            f"rho {info['rho']} kg/m3, nu {info['nu']} m2/s, roughness {info['roughness_mm']} mm, alpha "
            f"{info['alpha']}), evaluated once with ThermalNet.K_at at the engine's converged Colebrook solution "
            "(iescore_M2_tight); the shared input comes from the ENGINE UNDER TEST (rule R8, critic gap G9)")


def _barry_engine_state(friction="shifrinson"):
    """The engine on the Barry paper SINCAL state with its own default law ('shifrinson', the case's roughness and
    alpha 0) at iescore_M2_tight: the engine side of the vs-published gates (friction-insensitive quantities)."""
    doc, path = load_case("barry")
    consts = {c["name"]: c["value"] for c in doc["constants"]}
    net = engine_net(doc, BARRY_STATE, friction=friction, rho=float(consts["rho_kg_m3"]))
    r, opts = solve_m2_tight(net)
    return doc, path, net, r, opts


BARRY_C_NOTE = ("Engine: iescore M2 at iescore_M2_tight with its default friction law 'shifrinson' (rough-pipe "
                "lambda = 0.11 (k/D)^0.25) at the case's roughness 0.4 mm and local-loss alpha 0 (Eq. 3), Ta 10 degC "
                "(inferred constant), cp 4182, Ts 70, To 30, load_return mix, U = lambda / (pi D); rho 977.8 kg/m3 "
                "(the case's assumed value) enters only the pressures, which are not gated. The paper's friction law "
                "is not published (rule R10): only friction-insensitive quantities are gated, the loop flows and "
                "route temperatures are report-only gates.")


def _barry_expected(doc, gate_id):
    st = {s["state_id"]: s for s in doc["states"]}[BARRY_STATE]
    for a in st["expected"]:
        if gate_id in a["gate_ids"]:
            return a
    raise RuntimeError(f"no expected answer set for {gate_id} in the case file")


def _result_c(eng, ref, elements, doc, path, r, opts, extra=None, notes=None):
    return xval.Result(engine=eng, reference=ref, states=[BARRY_STATE], settings=setting_m2_tight(opts, r),
                       elements=elements, inputs=[str(path)],
                       notes=(BARRY_C_NOTE + (" " + notes if notes else "")
                              + ((" " + _require_converged("engine", r)) if not r.converged else "")),
                       extra=dict({"engine": engine_summary(r)}, **(extra or {})))


# ====================================================================================== BARRY-C-*
def compute_BARRY_C_SLACK():
    doc, path, net, r, opts = _barry_engine_state()
    a = _barry_expected(doc, "BARRY-C-SLACK")
    src = a["heat_sources"][0]
    assert src["node"] == 1 and src["definition"] == "nodal"
    return _result_c({"heat_slack_nodal_MW": [r.slack_nodal]}, {"heat_slack_nodal_MW": [src["injection_MW"]]},
                     {"heat_slack_nodal_MW": ["slack node 1 (Source 2)"]}, doc, path, r, opts,
                     extra={"engine_slack_exact_MW": r.slack_exact})


def compute_BARRY_C_LOSS():
    doc, path, net, r, opts = _barry_engine_state()
    a = _barry_expected(doc, "BARRY-C-LOSS")
    loss = float(np.sum(r.heat_loss_sup) + np.sum(r.heat_loss_ret))
    return _result_c({"heat_total_loss_MW": [loss]}, {"heat_total_loss_MW": [a["heat_totals"]["total_heat_loss_MW"]]},
                     {"heat_total_loss_MW": ["supply + return pipe losses"]}, doc, path, r, opts,
                     notes="Total heat loss = sum over the pipes of the supply and return losses cp |m| theta_in "
                           "(1 - exp(-lambda L / (cp |m|))) (iescore heat_loss_sup + heat_loss_ret).",
                     extra={"loss_supply_MW": float(np.sum(r.heat_loss_sup)),
                            "loss_return_MW": float(np.sum(r.heat_loss_ret))})


def compute_BARRY_C_REVERSED():
    doc, path, net, r, opts = _barry_engine_state()
    a = _barry_expected(doc, "BARRY-C-REVERSED")
    pid = [int(p["id"]) for p in doc["network"]["heat"]["pipes"]]
    eng = {pid[k] for k in range(len(pid)) if r.m[k] < 0}
    ref = set(int(x) for x in a["pipe_sets"][0]["pipes"])
    return _result_c({"heat_reversed_pipe_set": eng}, {"heat_reversed_pipe_set": ref}, None, doc, path, r, opts,
                     notes="Reversed set: Table 4 pipe numbers whose solved flow is negative in the Table 4 "
                           "orientation.", extra={"min_abs_flow_kg_s": float(np.min(np.abs(r.m)))})


def _pipe_flow_gate(gate_id, notes=None):
    doc, path, net, r, opts = _barry_engine_state()
    a = _barry_expected(doc, gate_id)
    pidx = {int(p["id"]): k for k, p in enumerate(doc["network"]["heat"]["pipes"])}
    eng = [float(r.m[pidx[int(q["pipe"])]]) for q in a["pipe_flows"]]
    ref = [float(q["m_kg_s"]) for q in a["pipe_flows"]]
    labels = [f"p{q['pipe']}" for q in a["pipe_flows"]]
    loops = {int(x) for lp in doc["network"]["heat"]["loops"] for x in lp["pipes"]}
    return _result_c({"heat_m_kg_s": eng}, {"heat_m_kg_s": ref}, {"heat_m_kg_s": labels}, doc, path, r, opts,
                     notes=notes, extra={"answer_pipes": [int(q["pipe"]) for q in a["pipe_flows"]],
                                         "answer_pipes_in_loop": sorted(loops & {int(q["pipe"]) for q in a["pipe_flows"]})})


def compute_BARRY_C_TREE():
    return _pipe_flow_gate("BARRY-C-TREE", "Tree pipes 1 and 4 (elements non_loop_pipes: the case file's loop "
                                           "does not contain them), signed in the Table 4 orientation.")


def compute_BARRY_C_LOOP():
    return _pipe_flow_gate("BARRY-C-LOOP", "The ten loop pipes of Fig. 12(c), signed in the Table 4 orientation "
                                           "(report only: friction-sensitive, the law is not published).")


def compute_BARRY_C_T_ROUTE():
    doc, path, net, r, opts = _barry_engine_state()
    a = _barry_expected(doc, "BARRY-C-T-ROUTE")
    route = a["node_temperature_route"]
    nidx = {int(n["id"]): i for i, n in enumerate(doc["network"]["heat"]["nodes"])}
    nodes = [int(x) for x in route["route_nodes"]]
    labels = [f"route{j}:n{x}" for j, x in enumerate(nodes)]
    eng = {"heat_Ts_K": [float(r.Ts[nidx[x]]) for x in nodes], "heat_Tr_K": [float(r.Tr[nidx[x]]) for x in nodes]}
    ref = {"heat_Ts_K": [float(x) for x in route["Ts_C"]], "heat_Tr_K": [float(x) for x in route["Tr_C"]]}
    return _result_c(eng, ref, {"heat_Ts_K": labels, "heat_Tr_K": labels}, doc, path, r, opts,
                     notes="Fig. 12(d) route nodes in plotted order (node 5 twice), digitized values; report only.")


# ====================================================================================== BARRY-A-FROZENK-*, R-OWNLAW
def _barry_frozen_engine():
    doc, path, K, info, opts_c = _barry_net_and_K()
    consts = {c["name"]: c["value"] for c in doc["constants"]}
    net = engine_net(doc, BARRY_STATE, friction="fixed_K", K=K, rho=float(consts["rho_kg_m3"]))
    r, opts = solve_m2_tight(net)
    return doc, path, K, info, net, r, opts


def _arrays(doc, r):
    net = doc["network"]["heat"]
    return ({"heat_m_kg_s": [float(x) for x in r.m], "heat_Ts_K": [float(x) for x in r.Ts],
             "heat_Tr_K": [float(x) for x in r.Tr], "heat_slack_nodal_MW": [float(r.slack_nodal)]},
            {"heat_m_kg_s": _labels("p", [p["id"] for p in net["pipes"]]),
             "heat_Ts_K": _labels("n", [n["id"] for n in net["nodes"]]),
             "heat_Tr_K": _labels("n", [n["id"] for n in net["nodes"]]),
             "heat_slack_nodal_MW": [f"slack n{doc['model']['heat']['slack_node']}"]})


def _ext_arrays(o, m_key="m", Ts_key="Ts", Tr_key="Tr", slack=None):
    return {"heat_m_kg_s": [float(x) for x in o[m_key]], "heat_Ts_K": [float(x) for x in o[Ts_key]],
            "heat_Tr_K": [float(x) for x in o[Tr_key]], "heat_slack_nodal_MW": [float(slack)]}


def compute_BARRY_A_FROZENK_TESPY():
    doc, path, K, info, net, r, opts = _barry_frozen_engine()
    eng, el = _arrays(doc, r)
    o, files = run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": BARRY_STATE, "K_mode": "override",
                                                  "K_override": K.tolist(), "rho": info["rho"],
                                                  "min_iter": TESPY_MIN_ITER}, "barry_frozenK_tespy")
    ref = _ext_arrays(o, slack=o["slack_nodal_MW"])
    settings, summ = tespy_settings([o])
    settings.update(setting_m2_tight(opts, r))
    settings["frozen_K_barry"] = {"K_sha256": hc.sha256_array(K), "K_sha256_tespy_side": o["K_sha256"]}
    probs = _tespy_ok(o) + ([_require_converged("engine", r)] if not r.converged else [])
    return xval.Result(engine=eng, reference=ref, states=[BARRY_STATE], settings=settings,
                       codes={"tespy": {"version": o["tespy_version"], "python": o["python"],
                                        "executable": o.get("executable")}},
                       shared_inputs={"K_frozen_barry": {"array": K, "origin": _frozenK_origin(info)}},
                       elements=el, inputs=[str(path)], outputs=files,
                       notes=("Engine: iescore M2 (iescore_M2_tight) with friction 'fixed_K' = the frozen K; TESPy "
                              "0.11.3 zeta_d4 = K pi^2 rho / 8 with the same K (rho 977.8), UA = lambda L / "
                              "mass_factor (mass_factor 1), Ta 10, load_return mix (both codes), slack node 1 a leaf "
                              "source (no supply inflow); TESPy flow directions from its flip-on-negative-flow loop. "
                              + " ".join(probs)).strip(),
                       extra={"engine": engine_summary(r), "engine_check": engine_check(net, r), "frozen_K": info,
                              "tespy": summ, "tespy_flip_history": o.get("flip_history")})


def compute_BARRY_A_FROZENK_SOLUTIL():
    doc, path, K, info, net, r, opts = _barry_frozen_engine()
    eng, el = _arrays(doc, r)
    o, files = run_external("heat_ext_solutil.py", {"mode": "xcase", "case_file": str(path), "state_id": BARRY_STATE,
                                                    "K_mode": "override", "K_override": K.tolist(), "rho": info["rho"],
                                                    "override_K": True, "pin_slack": False, "ite_tol": 1e-10,
                                                    "tag": "barry_frozenK"}, "barry_frozenK_solutil")
    if "polished" not in o:
        raise RuntimeError(f"SolUtil produced no polished state (run_succeed {o.get('run_succeed')})")
    pol = o["polished"]
    ref = _ext_arrays(pol, slack=o["s"] * pol["phi_slack_MW_solutil"] / o["phi_scale"])
    settings = setting_m2_tight(opts, r)
    settings["solutil_polish"] = {"ite_tol": pol["ite_tol"], "versions": o["versions"], "succeed": pol["succeed"],
                                  "nstep": pol["nstep"]}
    settings["external_tight"] = {"achieved_residual": pol["max_abs_F_full"], "code": "solutil",
                                  "measure": "max |F| of SolUtil's full DHS model at the polished state (its own "
                                             "mixed units: kg/s, K, MW)"}
    settings["frozen_K_barry"] = {"K_sha256": hc.sha256_array(K), "K_sha256_solutil_side": o["K_used_sha256"]}
    return xval.Result(engine=eng, reference=ref, states=[BARRY_STATE], settings=settings,
                       codes={"solutil": {"versions": o["versions"], "python": o["python"], "executable": o.get("executable")}},
                       shared_inputs={"K_frozen_barry": {"array": K, "origin": _frozenK_origin(info)}},
                       elements=el, inputs=[str(path)], outputs=files + [o["xlsx"]],
                       notes=("Engine: iescore M2 (iescore_M2_tight) with friction 'fixed_K' = the frozen K; SolUtil "
                              "0.1.0 DhsFlow with its parsed K replaced by the same K, written in SolUtil's own head unit K / "
                              "(958.4 * 10) (load_hs wrapped, no SolUtil file edited), run() then the Solverz Newton polish of its full model to ite_tol 1e-10; "
                              "Cp 4182 equals the case's cp, so no rescaling; slack node 1 receives no supply water "
                              "(pin and mix coincide). Gu-group lineage: satisfies no public sign-off item. "
                              + (_require_converged("engine", r) or "")).strip(),
                       extra={"engine": engine_summary(r), "engine_check": engine_check(net, r), "frozen_K": info,
                              "solutil": {k: o.get(k) for k in ("run_succeed", "run_s", "build_s", "n_loops",
                                                                 "declared_residuals_polished", "K_solutil_own_sha256",
                                                                 "adapter_sha256", "common_sha256")},
                              "solutil_shipped_maxF": (o.get("shipped") or {}).get("max_abs_F_full"),
                              "solutil_residual_families": pol.get("residual_families"), "K_unit": o.get("K_unit")})


def compute_BARRY_R_OWNLAW():
    """Report only: each code with its own friction law. Engine: its default law 'shifrinson' (roughness 0.4 mm,
    alpha 0); TESPy: its own Darcy-Weisbach law (TESPy's darcy_friction_factor of Re, ks = 0.4 mm, D) with the
    constant viscosity nu rho = 4.13e-7 x 977.8 Pa s; SolUtil: its own Colebrook K evaluated once by its parser at
    the workbook's 'Massflow' column (1 kg/s on every pipe) with its own constants (rho 958.4, nu 2.94e-7, eps
    1.25 mm, g 10). The comparisons engine-vs-TESPy and engine-vs-SolUtil are concatenated element by element."""
    doc, path, net, r, opts = _barry_engine_state("shifrinson")
    consts = {c["name"]: c["value"] for c in doc["constants"]}
    rho, nu = float(consts["rho_kg_m3"]), float(consts["nu_m2_s"])
    ot, ft = run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": BARRY_STATE, "K_mode": "none",
                                                "rho": rho, "friction": "darcy", "viscosity_Pa_s": nu * rho,
                                                "min_iter": TESPY_MIN_ITER}, "barry_ownlaw_tespy")
    os_, fs = run_external("heat_ext_solutil.py", {"mode": "xcase", "case_file": str(path), "state_id": BARRY_STATE,
                                                   "K_mode": "none", "rho": rho, "override_K": False, "m_init": 1.0,
                                                   "pin_slack": False, "ite_tol": 1e-10, "tag": "barry_ownlaw"},
                                  "barry_ownlaw_solutil")
    if "polished" not in os_:
        raise RuntimeError("SolUtil produced no polished state")
    pol = os_["polished"]
    netd = doc["network"]["heat"]
    pl = [str(p["id"]) for p in netd["pipes"]]
    nl = [str(n["id"]) for n in netd["nodes"]]
    eng = {"heat_m_kg_s": list(map(float, r.m)) * 2, "heat_Ts_K": list(map(float, r.Ts)) * 2,
           "heat_Tr_K": list(map(float, r.Tr)) * 2}
    ref = {"heat_m_kg_s": list(map(float, ot["m"])) + list(map(float, pol["m"])),
           "heat_Ts_K": list(map(float, ot["Ts"])) + list(map(float, pol["Ts"])),
           "heat_Tr_K": list(map(float, ot["Tr"])) + list(map(float, pol["Tr"]))}
    el = {"heat_m_kg_s": [f"tespy:p{x}" for x in pl] + [f"solutil:p{x}" for x in pl],
          "heat_Ts_K": [f"tespy:n{x}" for x in nl] + [f"solutil:n{x}" for x in nl],
          "heat_Tr_K": [f"tespy:n{x}" for x in nl] + [f"solutil:n{x}" for x in nl]}
    tset, tsum = tespy_settings([ot])
    settings = setting_m2_tight(opts, r)
    settings["tespy"] = tset["tespy"]
    settings["solutil_polish"] = {"ite_tol": pol["ite_tol"], "versions": os_["versions"], "succeed": pol["succeed"]}
    ach = [tset["external_tight"]["achieved_residual"], pol["max_abs_F_full"]]
    settings["external_tight"] = {"achieved_residual": max(ach) if all(x is not None for x in ach) else None,
                                  "per_code": {"tespy_scaled_residual": ach[0], "solutil_max_abs_F": ach[1]}}
    return xval.Result(engine=eng, reference=ref, states=[BARRY_STATE], settings=settings,
                       codes={"tespy": {"version": ot["tespy_version"]}, "solutil": {"versions": os_["versions"]}},
                       elements=el, inputs=[str(path)], outputs=ft + fs + [os_["xlsx"]],
                       notes=compute_BARRY_R_OWNLAW.__doc__.split("\n", 1)[1].strip(),
                       extra={"engine": engine_summary(r), "tespy": tsum, "tespy_flip_history": ot.get("flip_history"),
                              "solutil": {k: os_.get(k) for k in ("run_succeed", "K_used_sha256", "n_loops")},
                              "laws": {"engine": "shifrinson rough-pipe, alpha 0", "tespy": "TESPy darcy (ks 0.4 mm)",
                                       "solutil": "SolUtil Colebrook K at m_init 1 kg/s, its constants"}})


# ====================================================================================== BARRYSU-*
BARRYSU_ENGINE_NOTE = ("Engine: iescore M2 (iescore_M2_tight) on the case file barry_solutil/test_workbook: friction "
                       "'fixed_K' = K_frozen_Pa_s2_kg2 (SolUtil's own K, re-derived by the converter), phi = the "
                       "workbook phi x load_fac, sources 33 and 34 at fixed power, slack node 0, Ta 10, cp 4182, Ts 70, "
                       "To 30, load_return mix, U = lambda / (pi D), mass_factor 1.")


def _barrysu_engine():
    doc, path = load_case("barrysu")
    K = np.array([p["K_frozen_Pa_s2_kg2"] for p in doc["network"]["heat"]["pipes"]], float)
    net = engine_net(doc, BARRYSU_STATE, friction="fixed_K", K=K)
    r, opts = solve_m2_tight(net)
    return doc, path, K, net, r, opts


def _barrysu_K_origin():
    return ("case file K_frozen_Pa_s2_kg2: SolUtil 0.1.0 load_hs K (Colebrook-White by Clamond at the workbook's "
            "Massflow column, its rho 958.4, nu 2.94e-7, eps 1.25 mm, g 10) times rho g, re-derived from the workbook "
            "by cases/s6/tools/build_s6_benchmarks.py (policy_v2 import; Gu-group origin, not the engine)")


def compute_BARRYSU_A_TESPY():
    doc, path, K, net, r, opts = _barrysu_engine()
    eng, el = _arrays(doc, r)
    o, files = run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": BARRYSU_STATE, "K_mode": "file",
                                                  "min_iter": TESPY_MIN_ITER}, "barrysu_tespy")
    ref = _ext_arrays(o, slack=o["slack_nodal_MW"])
    settings, summ = tespy_settings([o])
    settings.update(setting_m2_tight(opts, r))
    probs = _tespy_ok(o) + ([_require_converged("engine", r)] if not r.converged else [])
    return xval.Result(engine=eng, reference=ref, states=[BARRYSU_STATE], settings=settings,
                       codes={"tespy": {"version": o["tespy_version"], "python": o["python"], "executable": o.get("executable")}},
                       shared_inputs={"K_frozen_solutil": {"array": K, "origin": _barrysu_K_origin()}},
                       elements=el, inputs=[str(path)], outputs=files,
                       notes=(BARRYSU_ENGINE_NOTE + " TESPy 0.11.3: zeta_d4 = K pi^2 rho / 8 with the same K (rho "
                              f"{o['rho']}: any constant reproduces K), UA = lambda L, load_return mix, flow directions "
                              "from its flip-on-negative-flow loop. " + " ".join(probs)).strip(),
                       extra={"engine": engine_summary(r), "engine_check": engine_check(net, r), "tespy": summ,
                              "tespy_flip_history": o.get("flip_history")})


def _barrysu_solutil(level):
    doc, path, K, net, r, opts = _barrysu_engine()
    eng, el = _arrays(doc, r)
    o, files = run_external("heat_ext_solutil.py", {"mode": "workbook", "workbook_sha256": SOLUTIL_WORKBOOK_SHA,
                                                    "ite_tol": 1e-10, "case_file": str(path),
                                                    "state_id": BARRYSU_STATE}, f"barrysu_solutil_{level}")
    if level not in o:
        raise RuntimeError(f"SolUtil produced no {level} state (run_succeed {o.get('run_succeed')})")
    st = o[level]
    ref = _ext_arrays(st, slack=st["phi_slack_MW_solutil"])
    return doc, path, K, net, r, opts, eng, el, o, files, st, ref


def compute_BARRYSU_A_SOLUTIL():
    doc, path, K, net, r, opts, eng, el, o, files, st, ref = _barrysu_solutil("polished")
    settings = setting_m2_tight(opts, r)
    settings["solutil_polish"] = {"ite_tol": st["ite_tol"], "versions": o["versions"], "succeed": st["succeed"],
                                  "nstep": st["nstep"]}
    settings["external_tight"] = {"achieved_residual": st["max_abs_F_full"], "code": "solutil",
                                  "measure": "max |F| of SolUtil's full DHS model at the polished state"}
    return xval.Result(engine=eng, reference=ref, states=[BARRYSU_STATE], settings=settings,
                       codes={"solutil": {"versions": o["versions"], "python": o["python"], "executable": o.get("executable")}},
                       shared_inputs={"K_frozen_solutil": {"array": K, "origin": _barrysu_K_origin() +
                                                           f"; SolUtil's own parser K (head units) sha256 "
                                                           f"{o['K_sha256']}"}},
                       elements=el, inputs=[str(path)], outputs=files,
                       notes=(BARRYSU_ENGINE_NOTE + " SolUtil: its own workbook (sha256 " + o["workbook_sha256"] +
                              ") exactly as its regression test runs it (phi x load_fac, run()), then the Solverz Newton "
                              "polish of its full model to ite_tol 1e-10 (solutil_polish). Gu-group lineage. "
                              + (_require_converged("engine", r) or "")).strip(),
                       extra={"engine": engine_summary(r), "engine_check": engine_check(net, r),
                              "solutil": {k: o.get(k) for k in ("run_succeed", "run_s", "workbook", "workbook_sha256",
                                                                 "K_Pa_s2_kg2_sha256", "adapter_sha256",
                                                                 "declared_residuals_polished",
                                                                 "declared_residuals_shipped")},
                              "K_case_file_sha256": hc.sha256_array(K),
                              "solutil_residual_families": st.get("residual_families")})


def compute_BARRYSU_B_SOLUTIL_SHIPPED():
    doc, path, K, net, r, opts, eng, el, o, files, st, ref = _barrysu_solutil("shipped")
    for q in ("heat_slack_nodal_MW",):
        eng.pop(q)
        ref.pop(q)
        el.pop(q)
    settings = setting_m2_tight(opts, r)
    settings["solutil_shipped"] = {"versions": o["versions"], "stop": "max|F| < 1e-5 (DhsFlow.run)",
                                   "max_abs_F_full_at_stop": st["max_abs_F_full"]}
    return xval.Result(engine=eng, reference=ref, states=[BARRYSU_STATE], settings=settings,
                       codes={"solutil": {"versions": o["versions"], "python": o["python"], "executable": o.get("executable")}},
                       shared_inputs={"K_frozen_solutil": {"array": K, "origin": _barrysu_K_origin()}},
                       elements=el, inputs=[str(path)], outputs=files,
                       notes=(BARRYSU_ENGINE_NOTE + " SolUtil: its own workbook exactly as its regression test runs "
                              "it (phi x load_fac, DhsFlow.run() as shipped, stop max|F| < 1e-5). "
                              + (_require_converged("engine", r) or "")).strip(),
                       extra={"engine": engine_summary(r), "solutil": {k: o.get(k) for k in (
                           "run_succeed", "run_s", "workbook_sha256", "adapter_sha256", "declared_residuals_shipped")}})


def compute_BARRYSU_R_BENCH():
    doc, path, K, net, r, opts = _barrysu_engine()
    eng, el = _arrays(doc, r)
    st = {s["state_id"]: s for s in doc["states"]}[BARRYSU_STATE]
    a = [x for x in st["expected"] if "BARRYSU-R-BENCH" in x["gate_ids"]][0]
    pidx = {int(p["id"]): k for k, p in enumerate(doc["network"]["heat"]["pipes"])}
    nidx = {int(n["id"]): i for i, n in enumerate(doc["network"]["heat"]["nodes"])}
    m = np.full(len(pidx), np.nan)
    for q in a["pipe_flows"]:
        m[pidx[int(q["pipe"])]] = q["m_kg_s"]
    Ts, Tr = np.full(len(nidx), np.nan), np.full(len(nidx), np.nan)
    for q in a["node_temperatures"]:
        Ts[nidx[int(q["node"])]], Tr[nidx[int(q["node"])]] = q["Ts_C"], q["Tr_C"]
    ref = {"heat_m_kg_s": m.tolist(), "heat_Ts_K": Ts.tolist(), "heat_Tr_K": Tr.tolist(),
           "heat_slack_nodal_MW": [float(a["heat_sources"][0]["injection_MW"])]}
    return xval.Result(engine=eng, reference=ref, states=[BARRYSU_STATE], elements=el, inputs=[str(path)],
                       settings=dict(setting_m2_tight(opts, r), solutil_bench_sheet={
                           "version": "SolUtil 0.1.0 BarryIsland.xlsx bench sheets (case file answer set)",
                           "printed_decimals": a.get("printed_decimals"), "answer_kind": a.get("answer_kind")}),
                       shared_inputs={"K_frozen_solutil": {"array": K, "origin": _barrysu_K_origin()}},
                       notes=(BARRYSU_ENGINE_NOTE + " Reference: the workbook's stored bench sheets (SolUtil's own "
                              "regression output at its shipped stop, 6 decimals), read from the case file; report "
                              "only (R4). " + (_require_converged("engine", r) or "")).strip(),
                       extra={"engine": engine_summary(r)})


# ====================================================================================== synthetic grids
SYN_NOTE = ("Engine: iescore M2 (iescore_M2_tight) on the generated grid with its own Shifrinson law (friction "
            "'shifrinson', K = (1 + alpha) 8 lambda L / (pi^2 rho D^5), alpha 0.2, roughness 0.5 mm, rho 970), slack "
            "node 1 'pin', two fixed-power sources (mixing their injection at Ts with any supply inflow), load_return "
            "mix, U = lambda / (pi D), Ta 5, Ts 85, To 45, cp 4186.")


def _syn_engine(key):
    doc, path = load_case(key)
    net = engine_net(doc, "base", friction="shifrinson")
    r, opts = solve_m2_tight(net)
    Kfile = np.array([p["K_frozen_Pa_s2_kg2"] for p in doc["network"]["heat"]["pipes"]], float)
    k_rel = float(np.max(np.abs(net.K() / Kfile - 1.0)))
    return doc, path, net, r, opts, Kfile, k_rel


def _syn_tespy(key):
    doc, path, net, r, opts, Kfile, k_rel = _syn_engine(key)
    eng, el = _arrays(doc, r)
    o, files = run_external("heat_ext_tespy.py", {"case_file": str(path), "state_id": "base", "K_mode": "file",
                                                  "min_iter": TESPY_MIN_ITER}, f"{key}_tespy")
    ref = _ext_arrays(o, slack=o["slack_nodal_MW"])
    settings, summ = tespy_settings([o])
    settings.update(setting_m2_tight(opts, r))
    probs = _tespy_ok(o) + ([_require_converged("engine", r)] if not r.converged else [])
    return xval.Result(engine=eng, reference=ref, states=["base"], settings=settings,
                       codes={"tespy": {"version": o["tespy_version"], "python": o["python"], "executable": o.get("executable")}},
                       shared_inputs={"K_case_file": {"array": Kfile, "origin": (
                           "case file K_frozen_Pa_s2_kg2 (generator cases/s6/tools/gen_s6_synthetic_grids.py, the "
                           "Shifrinson K written per pipe): used by TESPy; the engine computes its own Shifrinson K "
                           f"from the same constants (max relative difference {k_rel:.3e})")}},
                       elements=el, inputs=[str(path)], outputs=files,
                       notes=(SYN_NOTE + " TESPy 0.11.3: zeta_d4 = K pi^2 rho / 8 with the file's K, UA = lambda L, "
                              "constant-property water, slack 'pin' topology, flow directions from its "
                              "flip-on-negative-flow loop (not from iescore). " + " ".join(probs)).strip(),
                       extra={"engine": engine_summary(r), "engine_check": engine_check(net, r),
                              "engine_K_vs_file_max_rel": k_rel, "tespy": summ,
                              "tespy_flip_history": o.get("flip_history"),
                              "tespy_slack_topology": o.get("slack_topology")})


def compute_SYN_A_TESPY():
    return _syn_tespy("syn4")


def compute_SYN5_A_TESPY():
    return _syn_tespy("syn5")


def _m3_solve(net):
    th = _iescore()
    opts = th.ThermalOptions()
    r = th.solve_thermal(net, opts, solver="unified")
    solver = th.THERMAL_SOLVERS["unified"]
    prov = solver.provenance() if hasattr(solver, "provenance") else {}
    return r, opts, prov


def _syn_m3(key):
    doc, path, net, r2, opts2, Kfile, k_rel = _syn_engine(key)
    r3, opts3, prov = _m3_solve(copy.deepcopy(net))
    import hashlib
    frozen = REPO / "methods" / "rqa_m3" / "unified_newton.py"
    frozen_sha = hashlib.sha256(frozen.read_bytes()).hexdigest() if frozen.is_file() else None
    eng, el = _arrays(doc, r3)
    ref, _ = _arrays(doc, r2)
    settings = setting_m2_tight(opts2, r2)
    settings["iescore_M3"] = {"unified_newton_sha256": prov.get("sha256"), "source": prov.get("source"),
                              "converged": bool(r3.converged),
                              "methods_rqa_m3_unified_newton_sha256": frozen_sha,
                              "options": "ThermalOptions() defaults (the frozen M3 reads tol_q, tol_T, "
                                         "tol_hyd_law_rel, max_newton, m_init)"}
    probs = [x for x in (_require_converged("M3", r3), _require_converged("M2", r2)) if x]
    return xval.Result(engine=eng, reference=ref, states=["base"], settings=settings,
                       codes={"iescore_M3": prov}, elements=el, inputs=[str(path)],
                       notes=(SYN_NOTE.replace("Engine: iescore M2 (iescore_M2_tight)", "Engine side: iescore M3 "
                              "(solver 'unified', iescore_M3); reference side: iescore M2 (iescore_M2_tight)")
                              + " Same network object for both (deep copy). " + " ".join(probs)).strip(),
                       extra={"M3": engine_summary(r3), "M2": engine_summary(r2),
                              "M3_check": engine_check(net, r3), "M2_check": engine_check(net, r2)})


def compute_SYN_A_M3():
    return _syn_m3("syn4")


def compute_SYN5_A_M3():
    return _syn_m3("syn5")


# ====================================================================================== IES134 abc1-4
def _ies134_states():
    """[(state id, profile, abc, SystemResult)] with heat and cold at iescore_M2_tight (Demo control, topology DEMO,
    legacy Demo files of this snapshot), plus the options used."""
    _iescore()
    from iescore import ies134
    from iescore.system import SolveOptions, solve_system
    demo = REPO / "legacy" / "demo_mef"
    raw = ies134.load_legacy(demo)
    opts = tight_options()
    out = []
    for st in IES134_STATES:
        prof, abc = st.split("/")
        k = int(abc[3:])
        case = ies134.build_case(abc=k, raw=raw)
        sr = solve_system(case, prof, SolveOptions(thermal=opts))
        out.append((st, prof, k, sr))
    return out, opts, demo


def _demo_inputs(demo):
    return [str(demo / f) for f in ("Hdata.m", "Cdata.m", "EB_GB_TS_EC.m", "MAIN.m", "h_text.m", "c_text.m")]


def ies134_xcase(net, r, name: str) -> dict:
    """Neutral xcase of an IES134 heat or cold network as the engine assembled it (SystemResult.heat_net /
    cold_net, device injections included, profile conventions applied). K and decay are computed here from L, D, U
    and the constants with the declared formulas (not iescore's code); the topology, constants and phi are the
    engine's assembly (shared input whose origin is the engine under test, R8 / G9)."""
    if not (np.all(r.node_active) and np.all(r.pipe_active)):
        raise RuntimeError(f"{name}: the engine pruned zero-flow elements; the xcase export covers full networks only")
    roles = np.asarray(net.roles())
    rn = {0: "junction", 1: "load", 2: "source", 3: "slack"}
    rough = np.broadcast_to(np.asarray(net.rough_mm, float), (net.m,))
    K = hc.shifrinson_K(net.L_m, net.D_mm, rough, float(net.alpha), float(net.rho))
    lam = np.asarray(net.U, float) * np.pi * np.asarray(net.D_mm, float) / 1000.0
    dec = lam * np.asarray(net.L_m, float) / (float(net.cp) * 1000.0)
    nodes = [{"idx": i, "label": str(net.node_labels[i]) if net.node_labels else str(i), "role": rn[int(roles[i])],
              "phi_MW": 0.0 if int(roles[i]) == 3 else float(net.phi[i])} for i in range(net.n)]
    pipes = [{"idx": k, "label": str(net.pipe_labels[k]) if net.pipe_labels else str(k), "f": int(net.fn[k]),
              "t": int(net.tn[k]), "L_m": float(net.L_m[k]), "D_mm": float(net.D_mm[k]), "K": float(K[k]),
              "lambda_W_mK": float(lam[k]), "decay_kgs": float(dec[k]), "rough_mm": float(rough[k])}
             for k in range(net.m)]
    return {"name": name, "mode": net.mode, "Ta_C": float(net.Ta), "Ts_set_C": float(net.Ts_set),
            "To_C": float(net.To), "cp_kJ": float(net.cp), "rho": float(net.rho), "mass_factor": float(net.mass_factor),
            "load_return": net.load_return, "slack_convention": net.slack_mode, "slack": int(net.slack),
            "nodes": nodes, "pipes": pipes, "alpha": float(net.alpha),
            "engine_K_max_rel_diff": float(np.max(np.abs(K / net.K() - 1.0))),
            "engine_decay_max_rel_diff": float(np.max(np.abs(dec / net.decay() - 1.0)))}


def _write_xcase(xc, tag) -> Path:
    d = workdir() / "ies134_xcase"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{tag}_{uuid.uuid4().hex[:6]}.json"
    hc.dump_json(xc, p)
    return p


IES134_NOTE = ("Engine: iescore 0.4.0.dev0 solve_system on IES134 (legacy Demo files of the snapshot, Demo control, "
               "topology DEMO, fixed dispatch) at abc 1-4 under profiles legacy (mass_factor 3.6*0.278, load_return "
               "fixed) and corrected (mass_factor 1, load_return mix), heat and cold at iescore_M2_tight "
               "(SolveOptions(thermal=ThermalOptions(tight))); slack 'pin' (N1 holds Ts_set despite its supply "
               "inflow). The external code receives the network as the engine assembled it (xcase per state and "
               "carrier: topology, L, D, U, phi, constants), with K and decay recomputed from the declared formulas "
               "(shared input from the engine under test, R8 / G9; phi checked independently by IES134-A-PHI).")


def compute_IES134_A_TESPY():
    states, opts, demo = _ies134_states()
    eng = {q: [] for q in ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW",
                           "heat_slack_enthalpy_exact_MW")}
    ref = {q: [] for q in eng}
    el = {q: [] for q in eng}
    outs, files, shared, info = [], [], {}, {}
    for st, prof, k, sr in states:
        for carrier, net, r in (("heat", sr.heat_net, sr.heat), ("cold", sr.cold_net, sr.cold)):
            xc = ies134_xcase(net, r, f"ies134_{prof}_abc{k}_{carrier}")
            xp = _write_xcase(xc, f"{prof}_abc{k}_{carrier}")
            o, fl = run_external("heat_ext_tespy.py", {"xcase_file": str(xp), "min_iter": TESPY_MIN_ITER},
                                 f"ies134_tespy_{prof}_abc{k}_{carrier}")
            outs.append(o)
            files += fl + [str(xp)]
            pre = f"{st}:{carrier}:"
            eng["heat_m_kg_s"] += list(map(float, r.m))
            ref["heat_m_kg_s"] += list(map(float, o["m"]))
            el["heat_m_kg_s"] += [pre + x for x in o["pipe_labels"]]
            for q, ek, rk in (("heat_Ts_K", "Ts", "Ts"), ("heat_Tr_K", "Tr", "Tr")):
                eng[q] += list(map(float, getattr(r, ek)))
                ref[q] += list(map(float, o[rk]))
                el[q] += [pre + x for x in o["node_labels"]]
            eng["heat_slack_nodal_MW"].append(float(r.slack_nodal))
            ref["heat_slack_nodal_MW"].append(float(o["slack_nodal_MW"]))
            eng["heat_slack_enthalpy_exact_MW"].append(float(r.slack_exact))
            ref["heat_slack_enthalpy_exact_MW"].append(float(o["slack_heater_Q_MW"]))
            for q in ("heat_slack_nodal_MW", "heat_slack_enthalpy_exact_MW"):
                el[q].append(pre + "slack " + o["node_labels"][xc["slack"]])
            shared[f"xcase {st} {carrier}"] = {"path": str(xp), "origin": (
                "network as the engine assembled it (iescore.ies134.build_case + solve_system "
                f"{'heat_net' if carrier == 'heat' else 'cold_net'}, profile {prof}, abc {k}): ENGINE UNDER TEST "
                "(R8, G9); K and decay recomputed by the harness from the declared formulas")}
            info[f"{st}:{carrier}"] = {"engine": engine_summary(r), "slack_supply_inflow_engine": bool(
                (r.flags or {}).get("slack_supply_inflow")), "xcase_K_vs_engine_max_rel": xc["engine_K_max_rel_diff"],
                "xcase_decay_vs_engine_max_rel": xc["engine_decay_max_rel_diff"],
                "fixed_return_at_nonleaf_load": (r.flags or {}).get("fixed_return_at_nonleaf_load"),
                "tespy_slack_topology": o.get("slack_topology"), "tespy_flips": len(o.get("flip_history", []))}
    settings, summ = tespy_settings(outs)
    settings.update(setting_m2_tight(opts, {f"{st}:{c}": getattr(sr, c) for st, _p, _k, sr in states
                                            for c in ("heat", "cold")}))
    probs = [p for o in outs for p in _tespy_ok(o)]
    nc = [k for k, v in info.items() if not v["engine"]["converged"]]
    return xval.Result(engine=eng, reference=ref, states=list(IES134_STATES), settings=settings,
                       codes={"tespy": {"version": outs[0]["tespy_version"], "python": outs[0]["python"], "executable": outs[0].get("executable")}},
                       shared_inputs=shared, elements=el, inputs=_demo_inputs(demo), outputs=files,
                       notes=(IES134_NOTE + " TESPy 0.11.3 in pin topology (supply water arriving at the slack is "
                              "reheated to Ts_set; Ref pressure restores the loop), heat and the 9-node cold network "
                              "(cooling mode); TESPy mixes load outlets (equal to 'fixed' at leaf loads); flow "
                              "directions from its flip-on-negative-flow loop. "
                              + (" ".join(sorted(set(probs))) + " " if probs else "")
                              + (f"engine not converged: {nc}" if nc else "")).strip(),
                       extra={"per_state": info, "tespy": summ})


def _ies134_solutil(level):
    states, opts, demo = _ies134_states()
    eng = {q: [] for q in ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW")}
    ref = {q: [] for q in eng}
    el = {q: [] for q in eng}
    outs, files, shared, info = [], [], {}, {}
    for st, prof, k, sr in states:
        net, r = sr.heat_net, sr.heat
        xc = ies134_xcase(net, r, f"ies134_{prof}_abc{k}_heat")
        xp = _write_xcase(xc, f"{prof}_abc{k}_heat")
        o, fl = run_external("heat_ext_solutil.py", {"mode": "xcase", "xcase_file": str(xp), "override_K": True,
                                                     "pin_slack": True, "ite_tol": 1e-10, "tag": f"{prof}_abc{k}"},
                             f"ies134_solutil_{level}_{prof}_abc{k}")
        if level not in o:
            raise RuntimeError(f"{st}: SolUtil produced no {level} state (run_succeed {o.get('run_succeed')})")
        s_ = o[level]
        outs.append(o)
        files += fl + [str(xp), o["xlsx"]]
        pre = f"{st}:heat:"
        pl = [p["label"] for p in xc["pipes"]]
        nl = [n["label"] for n in xc["nodes"]]
        eng["heat_m_kg_s"] += list(map(float, r.m))
        ref["heat_m_kg_s"] += list(map(float, s_["m"]))
        el["heat_m_kg_s"] += [pre + x for x in pl]
        for q, key in (("heat_Ts_K", "Ts"), ("heat_Tr_K", "Tr")):
            eng[q] += list(map(float, getattr(r, key)))
            ref[q] += list(map(float, s_[key]))
            el[q] += [pre + x for x in nl]
        eng["heat_slack_nodal_MW"].append(float(r.slack_nodal))
        ref["heat_slack_nodal_MW"].append(float(o["s"] * s_["phi_slack_MW_solutil"] / o["phi_scale"]))
        el["heat_slack_nodal_MW"].append(pre + "slack " + nl[xc["slack"]])
        shared[f"xcase {st} heat"] = {"path": str(xp), "origin": (
            f"network as the engine assembled it (iescore.ies134.build_case + solve_system heat_net, profile {prof}, "
            f"abc {k}): ENGINE UNDER TEST (R8, G9); K and decay recomputed by the harness from the declared formulas")}
        info[st] = {"engine": engine_summary(r), "solutil": {kk: o.get(kk) for kk in (
            "run_succeed", "run_s", "build_s", "n_loops", "K_used_sha256", "declared_residuals_polished")},
            "maxF": s_["max_abs_F_full"], "nstep": s_.get("nstep"), "succeed": s_.get("succeed"),
            "residual_families": s_.get("residual_families"),
            "term_scales": {kk: vv for kk, vv in (s_.get("term_scales") or {}).items() if kk != "S_rows"},
            "K_unit": o.get("K_unit")}
    return states, opts, demo, eng, ref, el, outs, files, shared, info


def registered_settings(gate_id) -> list:
    """The run settings the policy in force registers for a gate (the compute functions follow it)."""
    pf = xval.default().policy_file()
    return list((pf.index[gate_id][1].get("run_settings") or []))


def solutil_floor_entries(states, outs) -> dict:
    """external_tight_floor entries of the SolUtil solves of a gate (decision D3): one per state, S = S_h of SolUtil's
    own rows at its polished state (heat_ext_solutil.term_scales), achieved residual SolUtil's max |F| there."""
    from xval import floor as fl
    codes = {}
    for (st, _p, _k, _sr), o in zip(states, outs):
        pol = o["polished"]
        ts = pol.get("term_scales") or {}
        if "S_h" not in ts:
            raise RuntimeError(f"{st}: SolUtil's term scales are missing ({ts.get('error')})")
        if not ts.get("reconstruction_ok"):
            raise RuntimeError(f"{st}: SolUtil's terms do not rebuild its rows ({ts.get('reconstruction_max_over_eps_S')} "
                               "eps S)")
        codes[f"solutil@{st}"] = fl.external_entry(
            "solutil", ts["S_h"], "S_h", pol["max_abs_F_full"], bool(pol.get("succeed")),
            S_row=ts.get("S_h_row"), family_max_S=ts.get("family_max_S"), S_rows=ts.get("S_rows"),
            reconstruction_ok=ts.get("reconstruction_ok"),
            adapter_tol_eff=ts.get("tol_eff"), reconstruction_max_over_eps_S=ts.get("reconstruction_max_over_eps_S"),
            measure="max |F| of SolUtil's full DHS model (pin adapter) at the polished state, SolUtil's own units")
    return {"codes": codes}


def compute_IES134_A_SOLUTIL():
    states, opts, demo, eng, ref, el, outs, files, shared, info = _ies134_solutil("polished")
    pol = [o["polished"] for o in outs]
    settings = setting_m2_tight(opts, {f"{st}:heat": sr.heat for st, _p, _k, sr in states})
    settings["solutil_polish"] = {"ite_tol": pol[0]["ite_tol"], "versions": outs[0]["versions"],
                                  "succeed_all": all(p["succeed"] for p in pol)}
    if "external_tight_floor" in registered_settings("IES134-A-SOLUTIL"):
        settings["external_tight_floor"] = solutil_floor_entries(states, outs)
    else:
        settings["external_tight"] = {"achieved_residual": max(p["max_abs_F_full"] for p in pol), "code": "solutil",
                                      "measure": "max |F| of SolUtil's full DHS model (pin adapter) at the polished "
                                                 "state, max over the 8 states (Solverz nr_method's own residual: kg/s, "
                                                 "m of head, K, MW, and kg K/s for the flow-weighted mixing rows as "
                                                 "SolUtil writes them; extra.per_state.*.residual_families splits it by "
                                                 "family)"}
    return xval.Result(engine=eng, reference=ref, states=list(IES134_STATES), settings=settings,
                       codes={"solutil": {"versions": outs[0]["versions"], "python": outs[0]["python"], "executable": outs[0].get("executable")}},
                       shared_inputs=shared, elements=el, inputs=_demo_inputs(demo), outputs=files,
                       notes=(IES134_NOTE + " SolUtil 0.1.0: K replaced by the xcase K after its parser ran (in its own head unit K / (958.4 * "
                              "10)), heat "
                              "powers and attenuations rescaled to its Cp 4182 (mass flows unchanged, slack power "
                              "scaled back), the slack supply-temperature equation replaced by the pin Ts_slack = "
                              "Tsource in its models (adapter), run() then the Solverz Newton polish of its full model "
                              "to ite_tol 1e-10. Heat network only (the gate's registered comparison). Gu-group "
                              "lineage.").strip(),
                       extra={"per_state": info})


def compute_IES134_B_SOLUTIL_SHIPPED():
    states, opts, demo, eng, ref, el, outs, files, shared, info = _ies134_solutil("shipped")
    for d in (eng, ref, el):
        d.pop("heat_slack_nodal_MW")
    settings = setting_m2_tight(opts, {f"{st}:heat": sr.heat for st, _p, _k, sr in states})
    settings["solutil_shipped"] = {"versions": outs[0]["versions"], "stop": "max|F| < 1e-5 (DhsFlow.run)",
                                   "pin_adapter": True,
                                   "max_abs_F_full_at_stop": max(o["shipped"]["max_abs_F_full"] for o in outs)}
    return xval.Result(engine=eng, reference=ref, states=list(IES134_STATES), settings=settings,
                       codes={"solutil": {"versions": outs[0]["versions"], "python": outs[0]["python"], "executable": outs[0].get("executable")}},
                       shared_inputs=shared, elements=el, inputs=_demo_inputs(demo), outputs=files,
                       notes=(IES134_NOTE + " SolUtil 0.1.0 DhsFlow.run() as shipped (IPOPT hydraulics, Newton "
                              "temperatures, stop max|F| < 1e-5 in mixed units) with the pin adapter (the slack "
                              "supply-temperature equation Ts_slack = Tsource in the temperature model run() iterates "
                              "and in the full model of its stop test), K override and Cp rescaling as for "
                              "IES134-A-SOLUTIL. Heat network only.").strip(),
                       extra={"per_state": info})


def compute_IES134_A_PHI():
    """Node heat demands phi rebuilt from the legacy Demo text files without iescore (heat_ext_common.ies134_phi_raw:
    nodeH with rows 52-103 of column 3 replaced by time_hload(abc, :), MAIN.m:121-138 rules: cload_H = load_H -
    supply_H - dis_power_H, nodeH(51,4) = 0.114 when it is 0, device heat outputs (EB, TS, GB) at the device tables'
    node columns, the CCHP's 10 MW at node 104 as its supply entry, the slack's phi 0) vs the phi of the heat network
    iescore assembled and solved (SolveOptions defaults; profiles legacy and corrected), every node."""
    _iescore()
    from iescore import ies134
    from iescore.system import solve_system
    demo = REPO / "legacy" / "demo_mef"
    raw = ies134.load_legacy(demo)
    eng, ref, el, diag = [], [], [], {}
    for st in IES134_STATES:
        prof, abc = st.split("/")
        k = int(abc[3:])
        sr = solve_system(ies134.build_case(abc=k, raw=raw), prof)
        net = sr.heat_net
        phi_raw, rinfo = hc.ies134_phi_raw(str(demo), k)
        if len(phi_raw) != net.n:
            raise RuntimeError(f"{st}: {len(phi_raw)} rebuilt nodes vs {net.n} assembled")
        eng += list(map(float, net.phi))
        ref += list(map(float, phi_raw))
        el += [f"{st}:{lab}" for lab in net.node_labels]
        diag[st] = rinfo
    return xval.Result(engine={"heat_phi_assembly_MW": eng}, reference={"heat_phi_assembly_MW": ref},
                       states=list(IES134_STATES), elements={"heat_phi_assembly_MW": el}, inputs=_demo_inputs(demo),
                       notes=compute_IES134_A_PHI.__doc__.replace("\n", " "), extra={"rebuild": diag})


COMPUTE = {
    "BARRY-C-SLACK": compute_BARRY_C_SLACK, "BARRY-C-LOSS": compute_BARRY_C_LOSS,
    "BARRY-C-REVERSED": compute_BARRY_C_REVERSED, "BARRY-C-TREE": compute_BARRY_C_TREE,
    "BARRY-C-LOOP": compute_BARRY_C_LOOP, "BARRY-C-T-ROUTE": compute_BARRY_C_T_ROUTE,
    "BARRY-A-FROZENK-TESPY": compute_BARRY_A_FROZENK_TESPY, "BARRY-A-FROZENK-SOLUTIL": compute_BARRY_A_FROZENK_SOLUTIL,
    "BARRY-R-OWNLAW": compute_BARRY_R_OWNLAW,
    "BARRYSU-A-TESPY": compute_BARRYSU_A_TESPY, "BARRYSU-A-SOLUTIL": compute_BARRYSU_A_SOLUTIL,
    "BARRYSU-B-SOLUTIL-SHIPPED": compute_BARRYSU_B_SOLUTIL_SHIPPED, "BARRYSU-R-BENCH": compute_BARRYSU_R_BENCH,
    "IES134-A-TESPY": compute_IES134_A_TESPY, "IES134-A-SOLUTIL": compute_IES134_A_SOLUTIL,
    "IES134-B-SOLUTIL-SHIPPED": compute_IES134_B_SOLUTIL_SHIPPED, "IES134-A-PHI": compute_IES134_A_PHI,
    "SYN-A-TESPY": compute_SYN_A_TESPY, "SYN5-A-TESPY": compute_SYN5_A_TESPY,
    "SYN-A-M3": compute_SYN_A_M3, "SYN5-A-M3": compute_SYN5_A_M3,
}


def _with_logs(fn):
    """Decision D7: hand the external runs' stdout logs (in the outputs) to the harness as work logs."""
    def wrapped():
        res = fn()
        if isinstance(res, xval.Result) and res.outputs and not res.logs:
            res.logs = [f for f in res.outputs if str(f).endswith("stdout.txt")]
        return res
    wrapped.__qualname__, wrapped.__module__, wrapped.__doc__ = fn.__qualname__, fn.__module__, fn.__doc__
    wrapped.__wrapped__ = fn
    return wrapped


COMPUTE = {k: _with_logs(v) for k, v in COMPUTE.items()}
AREA = {g: ("heat_barry" if g.startswith("BARRY-") else "heat_barrysu" if g.startswith("BARRYSU-")
            else "heat_ies134" if g.startswith("IES134-") else "heat_syn") for g in COMPUTE}
# to_be_imported (pandapipes/heat_multiloop): the harness logs not_run without computing anything
TO_BE_IMPORTED = ("PP-HEAT-C", "PP-HEAT-A-PANDAPIPES")
