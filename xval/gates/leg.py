"""LEG: compute functions of the stage-S6a gates of the private and legacy cases of the policy in force
(cases/s6/policy_v<N>.yaml), for the xval harness (xval.run_gate). Nothing here judges a gate: every function returns
an xval.Result (engine and reference arrays aligned element by element, states, the concrete run-setting values used,
element labels) and the harness applies the registered tolerances (s6_policy.gate_passes) and logs the execution.

Gates and what each compute function runs (the repository code the regression tests use, called directly):

  honglin_d1/heat (private; cases/reference/honglin_d1/honglin_d1_heat.json read through
  iescore/tests/iescore_s6_nets.load_d1, the loader of iescore/tests/test_iescore_friction.py)
    D1-A-M2       solve_thermal(net with friction 'colebrook' and the case's nu, iescore_M2_tight, 'decoupled')
    D1-A-M3       solve_thermal(same net, ThermalOptions(), 'unified')  (the frozen M3, hash-pinned; as the D1 test)
    D1-A-FROZENK  solve_thermal(net.with_fixed_K(K_frozen_Pa_s2_kg2 of the case file), iescore_M2_tight)
    D1-NEG        solve_thermal(the case's native law (Shifrinson, alpha 0), iescore_M2_tight); heat_m_kg_s only
    D1-R-TOTALS   the Colebrook solve of D1-A-M2 again: slack power and total heat loss vs the exported X1 totals
    The reference of D1-A-*: states[0].expected[0] (polished_root_clamond); heat_slack_nodal_MW = the engine's
    slack_nodal vs heat_sources[0].injection_MW (definition 'nodal').

  ies134/legacy (private; the legacy Demo legacy/demo_mef, profile 'legacy', topology DEMO, Demo control)
    IES134-LEG-TIGHT    abc 1-4: solve_system(build_case(abc=k, topology='DEMO'), 'legacy', SolveOptions(heat and
                        cold iescore_M2_tight, gas iescore_gas_tight, electric ElectricOptions() =
                        iescore_electric_matpower_iterate)) vs the 'tight' states of
                        cases/reference/iescore_legacy_abc1-4.json; the full table test_tolerances.tight: the 11
                        quantities, the table entries gen_Pg, gen_Qg, CCHP_C, CCHP_E, CCHP_G, GS1_G and the element
                        exception of the pipes of the zero-demand leaves G78 / G87 (pairs exactly as
                        iescore/tests/test_iescore_legacy_reference.py::test_legacy_profile_reproduces_octave_state)
    IES134-LEG-DEFAULT  abc 1-4 at SolveOptions() (iescore_M2_default) vs the 'default' states: the four heat entries
    IES134-SEASON-DEFAULT  the timestamps of the sample that the policy in force registers for the gate
                        (season_sample: samples.season60, 60 times, under policy_v2; samples.season58, 58 times,
                        under policy_v3): the engine at its defaults on the DERIVED-LEGACY-INJECT case of each timestamp (iescore.ies134.npz_inputs, WT/PV v2025, Q rule
                        qs, topology DEMO) vs the unmodified legacy MAIN.m run on the same injected rows
                        (scan/ref_legacy_run.sh <run> asis: scan/demo_io.build_entry + adapters/octave/run_legacy_demo.m,
                        default stopping tolerances), produced beforehand by season_prepare / season_legacy_runs;
                        each run directory's logs (build_legacy.log, octave_legacy.err, octave_legacy.log.gz) are
                        handed to the harness as work logs (decision D7: hashed into the record)
    IES134-M3-REG30     the 30 REG30 timestamps: the heat network of the engine's system solve of each injected case
                        (iescore_M2_tight), solved by M3 (solve_thermal(net, ThermalOptions(), 'unified'); its
                        stopping rule reads min(opts.tol_q, 1e-11) and min(opts.tol_T, 1e-11)) and by M2
                        (solve_thermal(net, iescore_M2_tight, 'decoupled')); engine = M3, reference = M2

Element sets: every pipe, node, bus and generator that has a reference value (definitions.quantities); the heat and
cold temperatures on every node (the regression test restricts them to active, non-stagnant nodes; every node is
active in these states, which each record's extra.engine lists, and a NaN at an inactive node would fail the gate).

Private data: the harness omits engine and reference values from the records of non-public cases; nothing in this
module puts a data value into notes or extra (iteration counts, convergence flags, counts and hashes only).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
TIGHT_KW = {"tol_hyd_mass": 1e-15, "tol_q": 1e-14, "tol_T": 1e-13, "max_outer": 2000, "stall_outer": 400}
GAS_TIGHT_KW = {"tol_flow": 1e-11, "tol_law_rel": 1e-14, "max_it": 200}
M3_SHA256 = "ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3"
D1_CASE = "cases/reference/honglin_d1/honglin_d1_heat.json"
LEGACY_REF = "cases/reference/iescore_legacy_abc1-4.json"
LEGACY_REF_SHA256 = "8ab2f5482445a2b52ad73c4f03c8d4b6c1b9952e294c15e8796751c30f988faa"
SEASON_GATE = "IES134-SEASON-DEFAULT"         # its sample (file, sha256, count) is read from the policy in force
LEGACY_RUN_LOGS = ("build_legacy.log", "octave_legacy.err", "octave_legacy.log.gz")   # scan/ref_legacy_run.sh
REG30_FILE = "research/rqa/reg30_timestamps.txt"
REG30_SHA256 = "6b3af10b4c083614ac43515ac34ceb9742ab5939202f2d354f45a7f5721a330e"
NPZ_SHA256 = "6854e89cdad60cc7b8661f79d5779596ee570261b8e4051f7975fc82fe8d47d1"
WTPV, Q_RULE = "v2025", "qs"
ABC = (1, 2, 3, 4)
ROWS = ("P", "Q", "H", "G", "C", "WT", "PV")


# ================================================================================================ helpers
def _paths() -> None:
    for p in (REPO / "iescore", REPO / "iescore" / "tests"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def _xval():
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    import xval
    return xval


def sha256_file(path, lf: bool = False) -> str:
    data = Path(path).read_bytes()
    return hashlib.sha256(data.replace(b"\r\n", b"\n") if lf else data).hexdigest()


def _f(a) -> list:
    return [float(x) for x in np.asarray(a, float).ravel()]


def thermal_opts(tight: bool):
    _paths()
    from iescore.thermal import ThermalOptions
    return ThermalOptions(**TIGHT_KW) if tight else ThermalOptions()


def _conv(results):
    """'converged' of the engine solve(s) of a run setting (decision D2): a bool, or {label: bool}."""
    if isinstance(results, dict):
        return {str(k): bool(v) for k, v in results.items()}
    return bool(results)


def setting_M2_tight(opts, converged=None) -> dict:
    out = {k: getattr(opts, k) for k in TIGHT_KW}
    if converged is not None:
        out["converged"] = _conv(converged)
    return out


def setting_M2_default(opts, converged=None) -> dict:
    out = {k: getattr(opts, k) for k in ("tol_q", "tol_T", "tol_hyd_mass")}
    if converged is not None:
        out["converged"] = _conv(converged)
    return out


def setting_M3() -> dict:
    """The M3 that ran: the hash of the loaded 'unified' solver, the frozen file and the vendored copy (all equal)."""
    _paths()
    from iescore import thermal as T
    g = T.THERMAL_SOLVERS.get("unified")
    if g is None:
        raise RuntimeError("the 'unified' solver was not loaded")
    frozen = sha256_file(REPO / "methods" / "rqa_m3" / "unified_newton.py")
    vendored = sha256_file(REPO / "iescore" / "iescore" / "solvers" / "rqa_m3_unified.py")
    loaded = getattr(g, "sha256", None)
    if not (loaded == frozen == vendored):
        raise RuntimeError(f"M3 hashes differ: loaded {loaded}, methods/rqa_m3 {frozen}, vendored {vendored}")
    return {"unified_newton_sha256": loaded, "loaded_from": str(getattr(g, "source", "")),
            "methods_rqa_m3_unified_newton_sha256": frozen, "vendored_copy_sha256": vendored}


def opts_dict(opts) -> dict:
    return {k: (v if isinstance(v, (int, float, str, bool)) or v is None else repr(v))
            for k, v in dataclasses.asdict(opts).items()}


def thermal_summary(r) -> dict:
    """Engine-only facts of one ThermalResult (no state values)."""
    fr = (r.flags or {}).get("friction") or {}
    lad = r.ladder or {}
    return {"converged": bool(r.converged), "outer_iterations": int(r.outer_iterations),
            "newton_iterations": int(r.newton_iterations), "solver": r.solver, "message": str(r.message)[:200],
            "ladder_used": bool(lad.get("used")), "ladder_level": lad.get("level"),
            "friction_converged": fr.get("converged"), "friction_iterations": fr.get("iterations"),
            "n_nodes": int(r.Ts.size), "n_active_nodes": int(np.sum(r.node_active)),
            "n_stagnant": int(np.sum(r.stagnant)), "n_pipes": int(r.m.size), "n_active_pipes": int(np.sum(r.pipe_active)),
            "n_nan_Ts": int(np.isnan(r.Ts).sum()), "n_nan_Tr": int(np.isnan(r.Tr).sum()),
            "n_nan_m": int(np.isnan(r.m).sum())}


def read_list(path: Path) -> list:
    return [ln.split("\t")[0].strip() for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def pinned_list(rel: str, sha: str) -> list:
    p = REPO / rel
    if sha256_file(p, lf=True) != sha:
        raise RuntimeError(f"{rel} is not the registered file (sha256 {sha})")
    return read_list(p)


def ts_key(ts: str) -> str:
    return ts.replace("-", "").replace(" ", "T").replace(":", "")


def legacy_raw():
    """The legacy Demo of this tree (legacy/demo_mef; $IES134_DEMO_DIR must be unset)."""
    _paths()
    if os.environ.get("IES134_DEMO_DIR"):
        raise RuntimeError("IES134_DEMO_DIR is set: the gate reads the Demo of the tree that ran (legacy/demo_mef)")
    from iescore import ies134
    raw = ies134.load_legacy()
    if Path(raw["dir"]).resolve() != (REPO / "legacy" / "demo_mef").resolve():
        raise RuntimeError(f"legacy Demo read from {raw['dir']}, not this tree's legacy/demo_mef")
    return raw


def demo_hashes() -> dict:
    d = REPO / "legacy" / "demo_mef"
    return {p.name: sha256_file(p) for p in sorted(d.glob("*.m"))}


# ================================================================================================ D1
def d1_data() -> dict:
    """The D1 network and polished reference through the test loader, plus the frozen K and the X1 totals."""
    _paths()
    if os.environ.get("IESCORE_D1_DIR"):
        raise RuntimeError("IESCORE_D1_DIR is set: the gate reads the registered case file of the tree that ran")
    from iescore_s6_nets import D1_BENCH, load_d1
    ref, why = load_d1()
    if ref is None:
        xv = _xval()
        raise xv.Blocked(why)
    if ref["source"] != D1_BENCH:
        raise RuntimeError(f"D1 read from {ref['source']}, not the registered case file {D1_CASE}")
    doc = json.loads((REPO / D1_CASE).read_text(encoding="utf-8"))
    h = doc["network"]["heat"]
    net = ref["native"]
    if list(net.pipe_labels) != [p["label"] for p in h["pipes"]] or list(net.node_labels) != [n["label"] for n in h["nodes"]]:
        raise RuntimeError("D1 loader and case file disagree on the pipe / node order")
    K = np.array([float(p["K_frozen_Pa_s2_kg2"]) for p in h["pipes"]])
    tot = [e for e in doc["states"][0]["expected"] if "D1-R-TOTALS" in e.get("gate_ids", [])]
    pol = [e for e in doc["states"][0]["expected"] if "D1-A-M2" in e.get("gate_ids", [])]
    if len(tot) != 1 or len(pol) != 1 or pol[0]["heat_sources"][0].get("definition") != "nodal":
        raise RuntimeError("D1 case file: expected one polished answer set (nodal source) and one totals set")
    return {"ref": ref, "net": net, "K": K, "totals": tot[0]["heat_totals"], "state": doc["states"][0]["state_id"],
            "pipe_labels": list(net.pipe_labels), "node_labels": list(net.node_labels),
            "slack_label": net.node_labels[net.slack]}


def _d1_result(D, r, engine_keys, settings, extra, shared=None, reference_override=None):
    xv = _xval()
    ref = D["ref"]
    eng_all = {"heat_m_kg_s": _f(r.m), "heat_Ts_K": _f(r.Ts), "heat_Tr_K": _f(r.Tr),
               "heat_slack_nodal_MW": [float(r.slack_nodal)]}
    ref_all = {"heat_m_kg_s": _f(ref["m"]), "heat_Ts_K": _f(ref["Ts"]), "heat_Tr_K": _f(ref["Tr"]),
               "heat_slack_nodal_MW": [float(ref["P"])]}
    lab_all = {"heat_m_kg_s": D["pipe_labels"], "heat_Ts_K": D["node_labels"], "heat_Tr_K": D["node_labels"],
               "heat_slack_nodal_MW": [f"slack:{D['slack_label']}"]}
    if reference_override:
        eng_all.update(reference_override["engine"])
        ref_all.update(reference_override["reference"])
        lab_all.update(reference_override["elements"])
    extra = dict(extra, engine=thermal_summary(r),
                 slack_nodal_minus_exact_MW_engine_only=abs(float(r.slack_nodal) - float(r.slack_exact)))
    return xv.Result(engine={k: eng_all[k] for k in engine_keys}, reference={k: ref_all[k] for k in engine_keys},
                     elements={k: lab_all[k] for k in engine_keys}, states=[D["state"]], settings=settings,
                     shared_inputs=shared, inputs=[D1_CASE, "iescore/tests/iescore_s6_nets.py"], extra=extra,
                     codes={"iescore_tests_loader": "iescore/tests/iescore_s6_nets.py load_d1"})


def compute_d1_m2():
    """D1-A-M2."""
    _paths()
    from iescore.thermal import solve_thermal
    D = d1_data()
    net = dataclasses.replace(D["net"], friction="colebrook", nu=D["ref"]["nu"])
    opts = thermal_opts(True)
    r = solve_thermal(net, opts, solver="decoupled")
    return _d1_result(D, r, ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW"),
                      {"iescore_M2_tight": setting_M2_tight(opts, r.converged)},
                      {"thermal_options": opts_dict(opts), "friction": "colebrook (case nu, pipes' roughness)",
                       "solver": "decoupled"})


def compute_d1_m3():
    """D1-A-M3: M3 at ThermalOptions() as test_d1_colebrook_reproduces_the_polished_root[M3]."""
    _paths()
    from iescore.thermal import solve_thermal
    D = d1_data()
    net = dataclasses.replace(D["net"], friction="colebrook", nu=D["ref"]["nu"])
    opts = thermal_opts(False)
    r = solve_thermal(net, opts, solver="unified")
    return _d1_result(D, r, ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW"),
                      {"iescore_M3": dict(setting_M3(), converged=bool(r.converged))},
                      {"thermal_options": opts_dict(opts), "friction": "colebrook (case nu, pipes' roughness), "
                       "outer Picard loop of solve_thermal giving M3 fixed-K networks", "solver": "unified"})


def compute_d1_frozenk():
    """D1-A-FROZENK: the per-pipe K of the case file, friction removed from the comparison."""
    _paths()
    from iescore.thermal import solve_thermal
    D = d1_data()
    net = D["net"].with_fixed_K(D["K"])
    opts = thermal_opts(True)
    r = solve_thermal(net, opts, solver="decoupled")
    shared = {"K_frozen_Pa_s2_kg2": {
        "array": D["K"],
        "origin": f"{D1_CASE} network.heat.pipes[].K_frozen_Pa_s2_kg2 (8 f L / (pi^2 rho D^5) at the polished "
                  "reference, written by cases/s6/tools/build_s6_benchmarks.py from the Honglin scouting export); not "
                  "computed by the engine under test; local-loss alpha of the case 0 (fixed_K applies none)"}}
    return _d1_result(D, r, ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW"),
                      {"iescore_M2_tight": setting_M2_tight(opts, r.converged)},
                      {"thermal_options": opts_dict(opts), "friction": "fixed_K (case file K_frozen_Pa_s2_kg2)",
                       "solver": "decoupled"}, shared=shared)


def compute_d1_neg():
    """D1-NEG: the native Shifrinson law (lambda = 0.11 (k/D)^0.25, alpha 0 of the case), heat_m_kg_s only."""
    _paths()
    from iescore.thermal import solve_thermal
    D = d1_data()
    net = D["net"]
    if net.friction != "shifrinson":
        raise RuntimeError(f"D1 native net has friction {net.friction!r}, not 'shifrinson'")
    opts = thermal_opts(True)
    r = solve_thermal(net, opts, solver="decoupled")
    return _d1_result(D, r, ("heat_m_kg_s",), {"iescore_M2_tight": setting_M2_tight(opts, r.converged)},
                      {"thermal_options": opts_dict(opts), "friction": f"shifrinson (alpha {net.alpha})",
                       "solver": "decoupled"})


def compute_d1_totals():
    """D1-R-TOTALS (report only): the Colebrook solve of D1-A-M2; slack power and total heat loss vs the exported X1
    state's totals (total_source_MW, total_heat_loss_MW)."""
    _paths()
    from iescore.thermal import solve_thermal
    D = d1_data()
    net = dataclasses.replace(D["net"], friction="colebrook", nu=D["ref"]["nu"])
    opts = thermal_opts(True)
    r = solve_thermal(net, opts, solver="decoupled")
    act = np.asarray(r.pipe_active, bool)
    loss = float(np.sum(np.asarray(r.heat_loss_sup, float)[act]) + np.sum(np.asarray(r.heat_loss_ret, float)[act]))
    T = D["totals"]
    over = {"engine": {"heat_slack_nodal_MW": [float(r.slack_nodal)], "heat_total_loss_MW": [loss]},
            "reference": {"heat_slack_nodal_MW": [float(T["total_source_MW"])],
                          "heat_total_loss_MW": [float(T["total_heat_loss_MW"])]},
            "elements": {"heat_slack_nodal_MW": ["total_source_MW (exported X1)"],
                         "heat_total_loss_MW": ["total_heat_loss_MW (exported X1)"]}}
    return _d1_result(D, r, ("heat_slack_nodal_MW", "heat_total_loss_MW"), {"iescore_M2_tight": setting_M2_tight(opts, r.converged)},
                      {"thermal_options": opts_dict(opts), "friction": "colebrook (case nu), as D1-A-M2",
                       "solver": "decoupled", "engine_total_loss": "sum of heat_loss_sup + heat_loss_ret over the "
                       "active pipes", "reference_answer_set": "states[0].expected gate_ids [D1-R-TOTALS] heat_totals"},
                      reference_override=over)


# ================================================================================================ IES134 abc 1-4
def legacy_reference() -> dict:
    p = REPO / LEGACY_REF
    if LEGACY_REF_SHA256 not in (sha256_file(p), sha256_file(p, lf=True)):
        raise RuntimeError(f"{LEGACY_REF} is not the file the case pins (sha256 {LEGACY_REF_SHA256})")
    return json.loads(p.read_text(encoding="utf-8"))


def _state(doc, k, kind):
    s = [x for x in doc["states"] if x["abc"] == k and x["kind"] == kind]
    if len(s) != 1:
        raise RuntimeError(f"reference: {len(s)} states abc {k} {kind}")
    return s[0]


def solve_options(which: str):
    """'leg_tight': heat and cold iescore_M2_tight, gas iescore_gas_tight, electric ElectricOptions() (the run setting
    iescore_electric_matpower_iterate); 'default': SolveOptions() (iescore_M2_default)."""
    _paths()
    from iescore.electric import ElectricOptions
    from iescore.gas import GasOptions
    from iescore.system import SolveOptions
    from iescore.thermal import ThermalOptions
    if which == "leg_tight":
        return SolveOptions(electric=ElectricOptions(), gas=GasOptions(**GAS_TIGHT_KW), thermal=ThermalOptions(**TIGHT_KW))
    if which == "default":
        return SolveOptions()
    if which == "heat_tight":
        return SolveOptions(thermal=ThermalOptions(**TIGHT_KW))
    raise ValueError(which)


def system_summary(res) -> dict:
    """Engine-only facts of one system solve (no state values)."""
    out = {"converged": bool(res.converged), "identity": (res.identity or {}).get("identity"),
           "outer_iterations": int(res.outer_iterations),
           "thermal_fallback_used": {c: bool((v or {}).get("used")) for c, v in (res.thermal_fallback or {}).items()}}
    if res.heat is not None:
        out["heat"] = thermal_summary(res.heat)
    if res.cold is not None:
        out["cold"] = thermal_summary(res.cold)
    if res.electric is not None:
        out["electric"] = {"converged": bool(res.electric.converged), "iterations": int(res.electric.iterations),
                           "max_mismatch_pu": float(res.electric.max_mismatch_pu)}
    if res.gas is not None:
        out["gas"] = {"converged": bool(res.gas.converged), "iterations": int(res.gas.iterations),
                      "max_balance": float(res.gas.max_balance), "max_law_kpa2": float(res.gas.max_law_kpa2)}
    return out


def compute_leg(kind: str):
    """IES134-LEG-TIGHT (kind 'tight') or IES134-LEG-DEFAULT (kind 'default'), abc 1-4."""
    _paths()
    xv = _xval()
    from iescore import ies134
    from iescore.system import solve_system
    raw = legacy_raw()
    doc = legacy_reference()
    tt = doc["test_tolerances"]
    leaves = [str(x) for x in tt["zero_demand_gas_leaves"]]
    opts = solve_options("leg_tight" if kind == "tight" else "default")
    E, R, L = {}, {}, {}

    def put(q, eng, ref, labels):
        eng, ref = _f(eng), _f(ref)
        if len(eng) != len(ref) or len(labels) != len(eng):
            raise RuntimeError(f"{q}: {len(eng)} engine values, {len(ref)} reference values, {len(labels)} labels")
        E.setdefault(q, []).extend(eng)
        R.setdefault(q, []).extend(ref)
        L.setdefault(q, []).extend(labels)

    states, summ = [], {}
    for k in ABC:
        st = f"abc{k}"
        res = solve_system(ies134.build_case(raw=raw, abc=k, topology="DEMO"), "legacy", opts)
        summ[st] = system_summary(res)
        s = _state(doc, k, kind)
        sc = s["scalars"]
        hr, cr, gr, er = res.heat, res.cold, res.gas, res.electric
        hn, cn, gn, en = res.heat_net, res.cold_net, res.gas_net, res.electric_net
        lab = (lambda xs: [f"{st}:{x}" for x in xs])
        put("heat_m_t_h", hr.m_th, s["m_pipeH"], lab(hn.pipe_labels))
        put("heat_Ts_K", hr.Ts, s["Ts_H"], lab(hn.node_labels))
        put("heat_Tr_K", hr.Tr, s["Tr_H"], lab(hn.node_labels))
        put("heat_slack_nodal_MW", [hr.slack_nodal], [sc["HS1_H"]], [f"{st}:HS1_H"])
        if kind == "tight":
            put("cold_m_t_h", cr.m_th, s["m_pipeC"], lab(cn.pipe_labels))
            put("cold_Ts_K", cr.Ts, s["Ts_C"], lab(cn.node_labels))
            put("cold_Tr_K", cr.Tr, s["Tr_C"], lab(cn.node_labels))
            put("gas_P_kPa", gr.P_gauge, s["Pnode_G"], lab(gn.node_labels))
            keep = np.array([lb not in leaves for lb in gn.pipe_labels])
            fe, fr, pl = np.asarray(gr.f, float), np.asarray(s["f_pipeG"], float), list(gn.pipe_labels)
            if len(fe) != len(fr) or sorted(np.array(pl)[~keep].tolist()) != sorted(leaves):
                raise RuntimeError(f"gas pipes: {len(fe)} engine, {len(fr)} reference; leaves found "
                                   f"{np.array(pl)[~keep].tolist()} vs table {leaves}")
            put("gas_f_m3_h", fe[keep], fr[keep], lab(np.array(pl)[keep].tolist()))
            put("gas_f_m3_h@zero_demand_leaves", fe[~keep], fr[~keep], lab(np.array(pl)[~keep].tolist()))
            put("el_Vm_pu", er.Vm, s["Vm"], lab(en.bus_labels))
            put("el_Va_deg", er.Va_deg, s["Va_deg"], lab(en.bus_labels))
            gl = [f"gen{i + 1}:{g}" if g else f"gen{i + 1}" for i, g in enumerate(en.gen_labels)]
            put("table:gen_Pg", er.gen[:, 1], s["gen_Pg"], lab(gl))
            put("table:gen_Qg", er.gen[:, 2], s["gen_Qg"], lab(gl))
            c = res.coupling["cchp"][0]
            put("table:CCHP_C", [cr.slack_exact], [sc["CCHP_C"]], [f"{st}:CCHP_C"])
            put("table:CCHP_E", [c["E"]], [sc["CCHP_E"]], [f"{st}:CCHP_E"])
            put("table:CCHP_G", [c["G"]], [sc["CCHP_G"]], [f"{st}:CCHP_G"])
            put("table:GS1_G", [gr.slack_supply], [sc["GS1_G"]], [f"{st}:GS1_G"])
        states.append(st)
    if kind == "tight":
        thermal_conv = {f"{st}:{c}": summ[st][c]["converged"] for st in states for c in ("heat", "cold")}
        settings = {"iescore_M2_tight": setting_M2_tight(opts.thermal, thermal_conv),
                    "iescore_gas_tight": dict({k: getattr(opts.gas, k) for k in GAS_TIGHT_KW},
                                              converged={st: summ[st]["gas"]["converged"] for st in states}),
                    "iescore_electric_matpower_iterate": {"tol": opts.electric.tol, "max_it": opts.electric.max_it,
                                                          "enforce_q_lims": opts.electric.enforce_q_lims,
                                                          "start": opts.electric.start,
                                                          "converged": {st: summ[st]["electric"]["converged"]
                                                                        for st in states}}}
    else:
        settings = {"iescore_M2_default": setting_M2_default(opts.thermal,
                                                             {f"{st}:heat": summ[st]["heat"]["converged"]
                                                              for st in states})}
    extra = {"engine": summ, "solve_options": {"thermal": opts_dict(opts.thermal), "gas": opts_dict(opts.gas),
                                                "electric": opts_dict(opts.electric),
                                                "thermal_solver": opts.thermal_solver,
                                                "thermal_fallback": opts.thermal_fallback},
             "reference_kind": kind, "reference_file": LEGACY_REF, "reference_sha256": LEGACY_REF_SHA256,
             "profile": "legacy", "topology": "DEMO", "control": "Demo (ies134.build_case default)",
             "pairs": "as test_legacy_profile_reproduces_octave_state: m_th / m_pipeH, Ts / Ts_H, Tr / Tr_H (every "
                      "node), slack_nodal / HS1_H" + ("; cold m_th / m_pipeC, Ts / Ts_C, Tr / Tr_C; gas P_gauge / "
                      "Pnode_G, f / f_pipeG split at the table's zero_demand_gas_leaves; electric Vm, Va_deg, gen[:,1] "
                      "/ gen_Pg, gen[:,2] / gen_Qg; cold slack_exact / CCHP_C, cchp E / CCHP_E, cchp G / CCHP_G, "
                      "gas slack_supply / GS1_G" if kind == "tight" else ""),
             "demo_sha256": demo_hashes()}
    return xv.Result(engine=E, reference=R, elements=L, states=states, settings=settings,
                     inputs=[LEGACY_REF], extra=extra)


# ================================================================================================ season sample
# samples.<name>.converged of the season samples (policy_v3: samples.season58.converged, and samples.season60.converged
# to which smoke_fail10 refers): "the heat loop of MAIN.m (for Iter_H=1:100, MAIN.m:153) breaks on MAX_mERROR_H <=
# Tol_ERROR_H before its cap of 100 iterations, the cold loop (for Iter_C=1:100, MAIN.m:56) likewise on Tol_ERROR_C".
#
# The rule (xval 1.3.1): a loop converged when its error is at or below its tolerance AND Iter < cap. In MAIN.m the
# break test is the last statement of each loop body (MAIN.m:103-106 cold, :384-388 heat), so 'error <= tolerance' at
# exit already means the loop broke, on any pass 1..cap, and a loop that ran out exits with error > tolerance. The
# conjunct Iter < cap therefore changes exactly one case: a loop that broke on its last (cap-th) pass counts as not
# converged. That is the reading of 'breaks ... before its cap of 100 iterations' adopted here (a break strictly
# before pass `cap`); the other reading, Iter <= cap, equals the error rule alone. No recorded time is affected
# (S6a-2c: Iter_H 16-30 and Iter_C 17-19 at all 58 times of season58).
#
# The caps come from the registered text (legacy_loop_caps; a text 'as samples.<other>.converged' is followed), and
# legacy_state checks them against the loop bounds of the MAIN.m that ran (the shipped legacy/demo_mef/MAIN.m, which
# the run's copy equals: entry_manifest_legacy.json main_sha256_equals_legacy). The text quotes the SHIPPED bounds; a
# tight run (scan/ref_legacy_tight.py raises them to Iter_C=1:5000, Iter_H=1:1000; MOD_NOTE_legacy.txt, variant=tight)
# is refused by legacy_state rather than judged against caps that are not its own: a tight season gate needs a policy
# text that states its caps. LEGACY_LOOP_CAP is the fallback only for a text that bounds a loop nowhere.
LEGACY_LOOP_CAP = 100                            # the bound of both loops of the shipped MAIN.m (:56, :153)
LEGACY_MAIN = REPO / "legacy" / "demo_mef" / "MAIN.m"
_LOOP_RE = {"Iter_H": re.compile(r"for\s+Iter_H\s*=\s*1\s*:\s*(\d+)"),
            "Iter_C": re.compile(r"for\s+Iter_C\s*=\s*1\s*:\s*(\d+)")}
_MAIN_LOOP_RE = {k: re.compile(r"(?m)^\s*for\s+" + k + r"\s*=\s*1\s*:\s*(\d+)\b") for k in ("Iter_H", "Iter_C")}
_CAP_RE = re.compile(r"before its cap of (\d+) iterations")
_REF_RE = re.compile(r"^\s*as\s+samples\.([A-Za-z0-9_]+)\.converged\b")


def sample_converged_text(samples: dict, name: str) -> tuple:
    """(text, source) of samples.<name>.converged, following a text 'as samples.<other>.converged...' to the sample it
    names (smoke_fail10 -> season60), with a cycle guard."""
    seen, cur = [], name
    while True:
        if cur in seen:
            raise RuntimeError(f"samples.{name}.converged: circular reference {' -> '.join(seen + [cur])}")
        seen.append(cur)
        text = str(((samples or {}).get(cur) or {}).get("converged") or "")
        m = _REF_RE.match(text)
        if not m:
            return text, f"samples.{cur}.converged" + (f" (by reference from samples.{name})" if cur != name else "")
        cur = m.group(1)


def legacy_loop_caps(converged_text, source: str = "the converged text") -> dict:
    """{'Iter_H': cap, 'Iter_C': cap, 'basis': {...}} of a sample's registered 'converged' text: each loop's bound as
    the text quotes it ('for Iter_H=1:100', 'for Iter_C=1:100'), else the text's 'before its cap of N iterations', else
    LEGACY_LOOP_CAP. source names the text in the basis (e.g. 'cases/s6/policy_v3.yaml samples.season58.converged').
    The rule that uses the caps is legacy_loops_converged (Iter < cap; see the comment above)."""
    text = str(converged_text or "")
    cap = _CAP_RE.search(text)
    out, basis = {}, {}
    for k, rx in _LOOP_RE.items():
        m = rx.search(text)
        if m:
            out[k], basis[k] = int(m.group(1)), f"{source}: '{m.group(0)}'"
        elif cap:
            out[k], basis[k] = int(cap.group(1)), f"{source}: '{cap.group(0)}'"
        else:
            out[k], basis[k] = LEGACY_LOOP_CAP, (f"LEGACY_LOOP_CAP = {LEGACY_LOOP_CAP} (the shipped MAIN.m's bound): "
                                                 f"{source} names no cap")
    out["basis"] = basis
    return out


def main_loop_caps(main_text: str) -> dict:
    """{'Iter_H': N or None, 'Iter_C': N or None} of a MAIN.m: the bound of its 'for Iter_X=1:N' line (one each)."""
    out = {}
    for k, rx in _MAIN_LOOP_RE.items():
        ms = rx.findall(main_text or "")
        out[k] = int(ms[0]) if len(ms) == 1 else None
    return out


def legacy_loops_converged(sc: dict, caps: dict) -> tuple:
    """(heat_ok, cold_ok) of a legacy workspace's loop scalars sc (MAX_mERROR_H/C, Tol_ERROR_H/C, Iter_H/C) under the
    registered 'converged' text: the error at or below its tolerance AND Iter < cap (a break before the cap-th pass;
    see the comment above for why this differs from the error rule only by a break on the last pass)."""
    def ok(err, tol, it, cap):
        e, t, i = sc.get(err), sc.get(tol), sc.get(it)
        return e is not None and t is not None and i is not None and e <= t and i < cap
    return (ok("MAX_mERROR_H", "Tol_ERROR_H", "Iter_H", caps["Iter_H"]),
            ok("MAX_mERROR_C", "Tol_ERROR_C", "Iter_C", caps["Iter_C"]))


def season_sample(policy_dir=None) -> dict:
    """The sample that the policy in force (the newest policy_v<N>.yaml of `policy_dir`, default cases/s6, whose sidecar
    must match) registers for IES134-SEASON-DEFAULT: {name, file, sha256, count, policy_version, policy_sha256,
    converged (the sample's registered text, a reference followed), converged_source, loop_caps (legacy_loop_caps of
    it)}. The harness checks the same sample (xval.harness.expected_states), so a run covers exactly the registered
    times."""
    _xval()
    from xval.policy import POLICY_DIR, PolicySet
    pf = PolicySet(Path(policy_dir) if policy_dir else POLICY_DIR, REPO).current
    if not pf.sidecar_ok:
        raise RuntimeError(f"{pf.rel}: its sidecar does not match (rules R1, R11); the season sample cannot be read")
    _case, gate = pf.index[SEASON_GATE]
    name = gate.get("sample")
    samples = pf.doc.get("samples") or {}
    smp = samples.get(name) if name else None
    if not smp:
        raise RuntimeError(f"{SEASON_GATE} names no registered sample in {pf.rel}")
    text, src = sample_converged_text(samples, name)
    return {"name": name, "file": smp["file"], "sha256": smp["sha256"], "count": int(smp["count"]),
            "policy_version": pf.version, "policy_sha256": pf.sha256, "converged": text,
            "converged_source": f"{pf.rel} {src}", "loop_caps": legacy_loop_caps(text, f"{pf.rel} {src}")}


def season_list(policy_dir=None) -> list:
    """The times of season_sample, read from its file after its LF sha256 is checked against the registration."""
    s = season_sample(policy_dir)
    times = pinned_list(s["file"], s["sha256"])
    if len(times) != s["count"]:
        raise RuntimeError(f"samples.{s['name']}: {len(times)} times in {s['file']}, registered count {s['count']}")
    return times


def reg30_list() -> list:
    return pinned_list(REG30_FILE, REG30_SHA256)


def npz_checked(npz) -> Path:
    p = Path(npz).expanduser()
    if sha256_file(p) != NPZ_SHA256:
        raise RuntimeError(f"{p} is not inputs_year.npz sha256 {NPZ_SHA256}")
    return p


def injected_inputs(raw, npz, ts):
    _paths()
    from iescore import ies134
    return ies134.npz_inputs(raw, npz, ts, wtpv=WTPV, q_rule=Q_RULE)


def season_prepare(work, npz) -> list:
    """Reference production step 1 (not a gate execution): one run directory per season timestamp with the injected
    rows (inputs.json) that scan/ref_legacy_run.sh hands to scan/build_entry_cli.py."""
    raw = legacy_raw()
    npz = npz_checked(npz)
    work = Path(work).expanduser()
    out = []
    for ts in season_list():
        inp = injected_inputs(raw, npz, ts)
        d = work / ts_key(ts)
        d.mkdir(parents=True, exist_ok=True)
        doc = {"run_id": ts_key(ts), "timestamp": ts, "rows": {k: _f(inp[k]) for k in ROWS},
               "source": {"npz": str(npz), "npz_sha256": NPZ_SHA256, "reader": "iescore.ies134.npz_inputs",
                          "wtpv": WTPV, "q_rule": Q_RULE, "meta": {k: v for k, v in inp["_meta"].items()
                                                                  if k != "row_digests"}}}
        (d / "inputs.json").write_text(json.dumps(doc), encoding="utf-8")
        out.append(str(d))
    return out


def _legacy_one(args):
    run, tlim = args
    env = dict(os.environ, REF_REPO=str(REPO))
    env.pop("IES134_DEMO_DIR", None)
    p = subprocess.run(["bash", str(REPO / "scan" / "ref_legacy_run.sh"), str(run), "asis", str(tlim)],
                       env=env, capture_output=True, text=True)
    return str(run), p.returncode, p.stderr[-500:]


def season_legacy_runs(work, workers: int = 12, tlim: int = 900) -> list:
    """Reference production step 2 (not a gate execution): the unmodified legacy MAIN.m on every prepared run
    directory (scan/ref_legacy_run.sh <run> asis; it takes a host-wide job slot itself)."""
    work = Path(work).expanduser()
    runs = [work / ts_key(ts) for ts in season_list()]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(_legacy_one, [(r, tlim) for r in runs]))


def _exit_code(run: Path):
    p = run / "exit_legacy.txt"
    if not p.is_file():
        return None, "no exit_legacy.txt"
    t = p.read_text(encoding="utf-8", errors="replace").strip()
    m = re.match(r"EXIT=(\d+)", t)
    return (int(m.group(1)) if m else None), t[:200]


def run_loop_caps(run: Path, caps: dict, legacy_main: Path | None = None) -> dict:
    """The loop caps legacy_state judges a run by: the registered caps (caps, legacy_loop_caps) checked against the loop
    bounds of the MAIN.m that ran. Only an as-is run is judged: its MAIN.m is the shipped legacy_main (default
    LEGACY_MAIN; the run's copy equals it, entry_manifest_legacy.json main_sha256_equals_legacy), whose bounds must be
    the registered caps. A tight run (MOD_NOTE_legacy.txt, or a 'variant=' other than asis in exit_legacy.txt) runs
    other bounds (scan/ref_legacy_tight.py) that the registered text does not state: RuntimeError. Returns {Iter_H,
    Iter_C, main_m: {...}, main_file, basis}."""
    _code, line = _exit_code(run)
    m = re.search(r"\bvariant=(\S+)", line or "")
    if (run / "MOD_NOTE_legacy.txt").is_file() or (m and m.group(1) != "asis"):
        raise RuntimeError(f"{run.name}: a legacy run with modified MAIN.m loops (MOD_NOTE_legacy.txt / "
                           f"{m.group(0) if m else 'variant?'}); the registered converged text states the caps of the "
                           "shipped MAIN.m only, so this run cannot be judged by it")
    main = Path(legacy_main) if legacy_main else LEGACY_MAIN
    bounds = main_loop_caps(main.read_text(encoding="utf-8", errors="replace"))
    reg = {k: caps[k] for k in ("Iter_H", "Iter_C")}
    if bounds != reg:
        raise RuntimeError(f"the loop bounds of {rel_or_abs(main)} {bounds} are not the caps of the registered "
                           f"converged text {reg} ({caps.get('basis')}): the text no longer describes the MAIN.m "
                           "that ran")
    return dict(reg, main_m=bounds, main_file=rel_or_abs(main),
                basis=dict(caps.get("basis") or {}, main_m=f"the 'for Iter_X=1:N' lines of {rel_or_abs(main)}"))


def rel_or_abs(p: Path) -> str:
    try:
        return Path(p).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def legacy_state(run: Path, caps: dict | None = None, legacy_main: Path | None = None) -> dict:
    """The legacy workspace of one run: heat m (t/h), Ts, Tr and the loop facts (reference only). caps: the loop caps
    of the sample's registered 'converged' text (legacy_loop_caps; default: of the policy in force's season sample),
    checked against the MAIN.m that ran (run_loop_caps; legacy_main: the shipped MAIN.m, default LEGACY_MAIN)."""
    import scipy.io as sio
    if caps is None:
        caps = season_sample()["loop_caps"]
    code, line = _exit_code(run)
    info = {"exit": code, "exit_line": line, "workspace": (run / "legacy_ws.mat").is_file()}
    man = run / "entry_manifest_legacy.json"
    info["main_sha256_equals_legacy"] = (json.loads(man.read_text(encoding="utf-8")).get("main_sha256_equals_legacy")
                                         if man.is_file() else None)
    if not info["workspace"]:
        return info
    caps = run_loop_caps(run, caps, legacy_main)
    ws = sio.loadmat(str(run / "legacy_ws.mat"), squeeze_me=True, struct_as_record=False)
    sc = {k: float(np.asarray(ws[k]).ravel()[0]) for k in ("Iter_H", "Iter_C", "MAX_mERROR_H", "MAX_mERROR_C",
                                                           "Tol_ERROR_H", "Tol_ERROR_C", "Iter_G", "I_ERROR_G",
                                                           "Tol_ERROR_G") if k in ws}
    info["loops"] = {k: sc.get(k) for k in ("Iter_H", "Iter_C", "Iter_G")}
    info["tolerances"] = {k: sc.get(k) for k in ("Tol_ERROR_H", "Tol_ERROR_C", "Tol_ERROR_G")}
    heat_ok, cold_ok = legacy_loops_converged(sc, caps)     # error <= tolerance and Iter < cap (xval 1.3.1)
    info["loop_caps"] = {k: caps[k] for k in ("Iter_H", "Iter_C", "main_file", "basis")}
    info["heat_loop_converged"] = bool(heat_ok)
    info["cold_loop_converged"] = bool(cold_ok)
    info["default_tolerances"] = sc.get("Tol_ERROR_H") == 0.01 and sc.get("Tol_ERROR_C") == 0.01 and \
        sc.get("Tol_ERROR_G") == 0.001
    info["converged"] = bool(heat_ok and cold_ok and code == 0 and info["main_sha256_equals_legacy"] is True)
    info["arrays"] = {k: np.asarray(ws[k], float).ravel() for k in ("m_pipeH", "Ts_H", "Tr_H")}
    return info


def season_reference_check(work) -> dict:
    """Reference-only summary of the produced legacy states (no engine value is read)."""
    work = Path(work).expanduser()
    out = {}
    for ts in season_list():
        info = legacy_state(work / ts_key(ts))
        arr = info.pop("arrays", None)
        if arr is not None:
            info["shapes"] = {k: int(v.size) for k, v in arr.items()}
            info["nonfinite"] = {k: int((~np.isfinite(v)).sum()) for k, v in arr.items()}
        out[ts] = info
    return out


def compute_season(work, npz, policy_dir=None):
    """IES134-SEASON-DEFAULT: the engine at its defaults vs the default legacy state of each time of the sample the
    policy in force registers (season_sample)."""
    _paths()
    xv = _xval()
    from iescore import ies134
    from iescore.system import solve_system
    raw = legacy_raw()
    npz = npz_checked(npz)
    work = Path(work).expanduser()
    opts = solve_options("default")
    smp = season_sample(policy_dir)
    E, R, L = {"heat_m_t_h": [], "heat_Ts_K": [], "heat_Tr_K": []}, {}, {}
    for q in E:
        R[q], L[q] = [], []
    states, deviations, summ, legacy_info, inputs, rows_all, logs = [], [], {}, {}, [str(npz)], [], []
    for ts in season_list(policy_dir):
        run = work / ts_key(ts)
        info = legacy_state(run, caps=smp["loop_caps"])
        arr = info.pop("arrays", None)
        legacy_info[ts] = info
        for f in ("inputs.json", "legacy_ws.mat", "exit_legacy.txt", "entry_manifest_legacy.json"):
            inputs.append(str(run / f))
        logs += [str(run / f) for f in LEGACY_RUN_LOGS]          # decision D7 (missing ones are recorded missing)
        inp = injected_inputs(raw, npz, ts)
        rows = json.loads((run / "inputs.json").read_text(encoding="utf-8"))["rows"]
        if not all(np.array_equal(np.asarray(rows[k], float), np.asarray(inp[k], float)) for k in ROWS):
            raise RuntimeError(f"{ts}: the legacy run's injected rows are not the engine's rows")
        rows_all.append(np.concatenate([np.asarray(inp[k], float) for k in ROWS]))
        if not info.get("converged"):
            deviations.append({"state": ts, "reason": "legacy run not converged in the sense of "
                               f"samples.{smp['name']}.converged: " + json.dumps({k: info.get(k) for k in (
                                   "exit", "heat_loop_converged", "cold_loop_converged", "loops",
                                   "main_sha256_equals_legacy")})})
        if arr is None:
            continue                         # no legacy state: the time cannot be compared (states then partial)
        res = solve_system(ies134.build_case(inp, topology="DEMO", raw=raw), "legacy", opts)
        summ[ts] = system_summary(res)
        hr, hn = res.heat, res.heat_net
        for q, eng, ref, lab in (("heat_m_t_h", hr.m_th, arr["m_pipeH"], hn.pipe_labels),
                                 ("heat_Ts_K", hr.Ts, arr["Ts_H"], hn.node_labels),
                                 ("heat_Tr_K", hr.Tr, arr["Tr_H"], hn.node_labels)):
            e, r = _f(eng), _f(ref)
            if len(e) != len(r) or len(lab) != len(e):
                raise RuntimeError(f"{ts} {q}: {len(e)} engine, {len(r)} reference, {len(lab)} labels")
            E[q] += e
            R[q] += r
            L[q] += [f"{ts}:{x}" for x in lab]
        states.append(ts)
    extra = {"engine": summ, "legacy": legacy_info, "sample": smp,
             "solve_options": {"thermal": opts_dict(opts.thermal), "gas": opts_dict(opts.gas),
                               "electric": opts_dict(opts.electric), "thermal_solver": opts.thermal_solver,
                               "thermal_fallback": opts.thermal_fallback},
             "reference_production": "scan/ref_legacy_run.sh <work>/<ts> asis (unmodified legacy MAIN.m through "
                                     "scan/build_entry_cli.py + scan/demo_io.build_entry (DERIVED-LEGACY-INJECT: row 1 "
                                     "of the seven time-series matrices replaced, MAIN.m byte-identical, abc 1) and "
                                     "adapters/octave/run_legacy_demo.m; GNU Octave + MATPOWER of env ai4r-ies-core; "
                                     "default stopping tolerances)",
             "inputs_reader": f"iescore.ies134.npz_inputs(raw, npz, ts, wtpv='{WTPV}', q_rule='{Q_RULE}'); "
                              "build_case(inp, topology='DEMO'); profile legacy",
             "work_dir": str(work), "demo_sha256": demo_hashes()}
    shared = {"injected_rows": {"array": np.concatenate(rows_all) if rows_all else np.zeros(0),
                                "origin": f"inputs_year.npz (sha256 {NPZ_SHA256}) rows of the {smp['count']} times of "
                                          f"samples.{smp['name']} "
                                          f"via iescore.ies134.npz_inputs (WT/PV {WTPV}, Q rule {Q_RULE}), keys "
                                          f"{list(ROWS)} concatenated per timestamp in sample order; the same rows "
                                          "were injected into the legacy MAIN.m (inputs.json, compared bitwise)"}}
    return xv.Result(engine=E, reference=R, elements=L, states=states, deviations=deviations,
                     settings={"iescore_M2_default": setting_M2_default(opts.thermal, {
                         f"{ts}:heat": summ[ts]["heat"]["converged"] for ts in states})}, inputs=inputs,
                     shared_inputs=shared, extra=extra, logs=logs)


# ================================================================================================ REG30
def compute_reg30(npz):
    """IES134-M3-REG30: M3 (engine) vs M2 tight (reference) on the heat network of each REG30 timestamp."""
    _paths()
    xv = _xval()
    from iescore import ies134
    from iescore.system import solve_system
    from iescore.thermal import solve_thermal
    raw = legacy_raw()
    npz = npz_checked(npz)
    sopts = solve_options("heat_tight")
    t2, t3 = thermal_opts(True), thermal_opts(False)
    keys = ("heat_m_kg_s", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW")
    E, R, L = {k: [] for k in keys}, {k: [] for k in keys}, {k: [] for k in keys}
    states, summ, phis, Ks = [], {}, [], []
    for ts in reg30_list():
        inp = injected_inputs(raw, npz, ts)
        sysres = solve_system(ies134.build_case(inp, topology="DEMO", raw=raw), "legacy", sopts)
        net = sysres.heat_net
        r2 = solve_thermal(net, t2, solver="decoupled")
        r3 = solve_thermal(net, t3, solver="unified")
        summ[ts] = {"system": system_summary(sysres), "M2": thermal_summary(r2), "M3": thermal_summary(r3)}
        phis.append(np.asarray(net.phi, float).ravel())
        Ks.append(np.asarray(net.K(), float).ravel())
        for q, a, b, lab in (("heat_m_kg_s", r3.m, r2.m, net.pipe_labels), ("heat_Ts_K", r3.Ts, r2.Ts, net.node_labels),
                             ("heat_Tr_K", r3.Tr, r2.Tr, net.node_labels),
                             ("heat_slack_nodal_MW", [r3.slack_nodal], [r2.slack_nodal],
                              [net.node_labels[net.slack]])):
            e, r = _f(a), _f(b)
            if len(e) != len(r) or len(lab) != len(e):
                raise RuntimeError(f"{ts} {q}: {len(e)} M3, {len(r)} M2, {len(lab)} labels")
            E[q] += e
            R[q] += r
            L[q] += [f"{ts}:{x}" for x in lab]
        states.append(ts)
    origin = ("engine under test (critic gap G9): heat_net of iescore solve_system(build_case(npz_inputs(ts, "
              f"{WTPV}, {Q_RULE}), topology='DEMO'), 'legacy', SolveOptions(thermal=iescore_M2_tight)) for the 30 "
              "REG30 timestamps in file order, concatenated; the identical ThermalNet object is solved by M3 and M2")
    shared = {"heat_phi_MW": {"array": np.concatenate(phis), "origin": "assembled node demands phi: " + origin},
              "heat_K_Pa_s2_kg2": {"array": np.concatenate(Ks), "origin": "pipe resistances net.K() (Shifrinson, "
                                   "legacy profile): " + origin}}
    settings = {"iescore_M2_tight": setting_M2_tight(t2, {ts: summ[ts]["M2"]["converged"] for ts in states}),
                "iescore_M3": dict(setting_M3(), converged={ts: summ[ts]["M3"]["converged"] for ts in states})}
    extra = {"solves": summ, "M2_options": opts_dict(t2), "M3_options": opts_dict(t3),
             "net_builder_options": {"thermal": opts_dict(sopts.thermal), "gas": opts_dict(sopts.gas),
                                     "electric": opts_dict(sopts.electric)},
             "sides": "engine = M3 (solve_thermal(net, ThermalOptions(), 'unified')), reference = M2 "
                      "(solve_thermal(net, iescore_M2_tight, 'decoupled')); heat_slack_nodal_MW = slack_nodal of each",
             "inputs_reader": f"iescore.ies134.npz_inputs(raw, npz, ts, wtpv='{WTPV}', q_rule='{Q_RULE}')",
             "demo_sha256": demo_hashes()}
    return xv.Result(engine=E, reference=R, elements=L, states=states, settings=settings, shared_inputs=shared,
                     inputs=[str(npz)], extra=extra, codes={"rqa_m3": {"sha256": M3_SHA256}})


# ================================================================================================ prechecks
def precheck_engine(npz=None) -> dict:
    """Engine-only facts before any gate run (no reference file is read, nothing is compared): convergence,
    active/stagnant counts, NaNs and array sizes of every engine solve the gates make. D1: the native network and
    its sizes come from the loader, which also parses the reference; only the network is used here."""
    _paths()
    from iescore import ies134
    from iescore.system import solve_system
    from iescore.thermal import solve_thermal
    out = {}
    D = d1_data()
    net = D["net"]
    cb = dataclasses.replace(net, friction="colebrook", nu=D["ref"]["nu"])
    for name, n, o, s in (("D1-A-M2", cb, thermal_opts(True), "decoupled"), ("D1-A-M3", cb, thermal_opts(False), "unified"),
                          ("D1-A-FROZENK", net.with_fixed_K(D["K"]), thermal_opts(True), "decoupled"),
                          ("D1-NEG", net, thermal_opts(True), "decoupled")):
        r = solve_thermal(n, o, solver=s)
        out[name] = dict(thermal_summary(r), slack_nodal_sign=float(np.sign(r.slack_nodal)),
                         slack_exact_sign=float(np.sign(r.slack_exact)),
                         nodal_minus_exact=abs(float(r.slack_nodal) - float(r.slack_exact)))
    out["D1-A-M3"]["m3"] = setting_M3()
    raw = legacy_raw()
    for which in ("leg_tight", "default"):
        for k in ABC:
            res = solve_system(ies134.build_case(raw=raw, abc=k, topology="DEMO"), "legacy", solve_options(which))
            out[f"abc{k}/{which}"] = system_summary(res)
    if npz is not None:
        npz = npz_checked(npz)
        for ts in season_list():
            res = solve_system(ies134.build_case(injected_inputs(raw, npz, ts), topology="DEMO", raw=raw), "legacy",
                               solve_options("default"))
            out[f"season/{ts}"] = system_summary(res)
        for ts in reg30_list():
            sysres = solve_system(ies134.build_case(injected_inputs(raw, npz, ts), topology="DEMO", raw=raw),
                                  "legacy", solve_options("heat_tight"))
            r2 = solve_thermal(sysres.heat_net, thermal_opts(True), solver="decoupled")
            r3 = solve_thermal(sysres.heat_net, thermal_opts(False), solver="unified")
            out[f"reg30/{ts}"] = {"M2": thermal_summary(r2), "M3": thermal_summary(r3)}
    return out


# ================================================================================================ gate entry points
def compute_leg_tight():
    """IES134-LEG-TIGHT."""
    return compute_leg("tight")


def compute_leg_default():
    """IES134-LEG-DEFAULT."""
    return compute_leg("default")


def season_gate(work, npz):
    """The compute function of IES134-SEASON-DEFAULT for the legacy states in `work` and the year inputs `npz`."""
    def compute_season_default():
        return compute_season(work, npz)
    return compute_season_default


def reg30_gate(npz):
    """The compute function of IES134-M3-REG30 for the year inputs `npz`."""
    def compute_m3_reg30():
        return compute_reg30(npz)
    return compute_m3_reg30
