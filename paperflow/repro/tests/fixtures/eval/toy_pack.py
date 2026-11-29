"""A TrustedPack for the evaluator tests, over ARCH's toy problem factory (tests/fixtures/schema/kit/toy_problems).

Electric: the 3-bus toy polar power flow (problem 'toy_pf/1'); coordinator 'co': the contracting toy coupling
alpha (P -> Phi) and beta (Phi -> P).  Hooks follow paperflow/repro/eval/pack.py.  INTEG replaces this with the
real pack (problems/, inputs/case.py, papers/<id>/trusted.py).
"""
from __future__ import annotations

import copy
import importlib.util
import math
import sys
from pathlib import Path

import numpy as np

from paperflow.repro import api
from paperflow.repro.api import library as L
from paperflow.repro.eval.pack import TrustedPack

HERE = Path(__file__).resolve().parent
TOY_DIR = HERE.parent / "schema" / "kit" / "toy_problems"


def _toy():
    name = "ai4r_eval_toy_problems"
    if name not in sys.modules:
        sys.modules.setdefault("ai4r_method_api", api)
        spec = importlib.util.spec_from_file_location(name, TOY_DIR / "__init__.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules[name] = mod
    return sys.modules[name]


COUPLING_LAYOUT = {"blocks": [{"name": "P", "size": 1, "unit": "MW", "names": ["coupling.P_MW[u1]"]}]}


def problem(family, case, options):
    return _toy().build(family, case, options)


def job_spec(entry, component, case, policy):
    kind = component.get("kind")
    if kind == "iteration_scheme":
        return {"problem": {"family": "toy_pf/1", "options": {}}, "solve_opts": {"tol": 1e-10, "max_iter": 30}}
    if kind == "formulation":
        return {"solve_with": {"library": "newton", "params": {}}, "solve_opts": {"tol": 1e-10, "max_iter": 30}}
    if kind == "coordinator":
        return {"carriers": {"alpha": {"family": "toy_alpha/1", "options": {"gain": _gain(case)}},
                             "beta": {"family": "toy_beta/1", "options": {}}},
                "coupling": {"layout": COUPLING_LAYOUT, "x0": [0.0], "params": {}},
                "solve_opts": {"tol": 1e-12, "max_iter": 100, "criterion": "outer_change"}}
    return {}


def _gain(case):
    """The toy coupling gain follows the load of bus 3 (so a load-scaled case moves the coordinator's state)."""
    bus = case["carriers"]["electric"]["bus"]
    return 0.5 * float(bus[-1][2]) / 198.0 if bus and float(bus[-1][2]) else 0.5


def _alpha(case):
    return _toy().carrier_solve("alpha", case, {"gain": _gain(case)})


def _beta(case):
    return _toy().carrier_solve("beta", case, {})


def coordinator_map(case, job):
    al, be = _alpha(case), _beta(case)

    def G(x):
        phi = al({"u1": {"P_MW": float(x[0])}}).coupling["u1"]["Phi_MW"]
        return np.array([be({"u1": {"Phi_MW": phi}}).coupling["u1"]["P_MW"]])
    return api.FixedPointProblem("toy-co", api.Layout.from_json(COUPLING_LAYOUT), G,
                                 starts={"case": np.array(job["coupling"]["x0"], float)})


def coordinator_state(case, job, x):
    al = _alpha(case)
    p = float(np.asarray(x).reshape(-1)[0])
    phi = al({"u1": {"P_MW": p}}).coupling["u1"]["Phi_MW"]
    return api.CanonicalState(coupling={"u1": {"P_MW": p, "Phi_MW": phi}})


def reference(case, component_id):
    if component_id == "co":
        fpp = coordinator_map(case, {"coupling": {"x0": [0.0]}})
        x = np.array([0.0])
        for _ in range(500):
            xn = fpp.map(x)
            if abs(xn[0] - x[0]) <= 1e-15:
                x = xn
                break
            x = xn
        return {"state": coordinator_state(case, None, x)}
    prob = problem("toy_pf/1", case, {})
    tr = api.Trace(prob)
    out = L.newton.solve(prob, prob.x0("flat"), api.SolveOpts(1e-14, 50), tr, api.Linalg())
    return {"state": prob.to_canonical(out.x)}


def formulation_start(component_id, layout, case, rule, cand_state=None, x=None):
    """The registered start of the toy formulation in the candidate's layout (F1, S9 harden REPAIR-C): the trusted
    toy problem's start of that rule, by unknown name; 'scaled:<k>' scales the flat start; a name the toy problem
    lacks raises KeyError."""
    k = 1.0
    if str(rule).startswith("scaled:"):
        k, rule = float(str(rule).split(":", 1)[1]), "flat"
    prob = problem("toy_pf/1", case, {})
    x0 = prob.x0(rule)
    idx = {n: i for i, n in enumerate(prob.layout.names)}
    names = layout.names if hasattr(layout, "names") else api.Layout.from_json(layout).names
    return k * np.array([x0[idx[n]] for n in names], dtype=float)


def formulation_rows(component_id, case, state):
    """XM.path forms of the toy power flow (S9 harden round 3, SEC-1): the trusted toy problem's active mismatch at the
    non-slack buses and its reactive mismatch at the PQ buses, at the state's voltages, one element per row."""
    prob = problem("toy_pf/1", case, {})
    x = api.x_from_state(prob.layout, state)
    F = np.asarray(prob.residual(x), dtype=float)
    sp = prob.eq_blocks.slice(prob.eq_blocks.blocks[0].name)
    return {"el_P": F[sp], "el_Q": F[sp.stop:]}


def canonical_offset(component_id, layout, case, cand_state=None, x=None):
    """The toy layout has no temperature: every unknown is already canonical."""
    names = layout.names if hasattr(layout, "names") else api.Layout.from_json(layout).names
    return np.zeros(len(names))


def complete_state(case, state):
    prob = problem("toy_pf/1", case, {})
    return prob.to_canonical(api.x_from_state(prob.layout, state))


def residual_rows(case, state):
    rows = {}
    if state.electric is not None:
        prob = problem("toy_pf/1", case, {})
        x = api.x_from_state(prob.layout, state)
        F = prob.residual(x)
        base = float(case["carriers"]["electric"]["baseMVA"])
        rows["electric_MVA"] = float(np.max(np.abs(F))) * base if np.all(np.isfinite(F)) else math.inf
    if state.coupling:
        al, be = _alpha(case), _beta(case)
        u = state.coupling["u1"]
        phi = al({"u1": {"P_MW": u["P_MW"]}}).coupling["u1"]["Phi_MW"]
        p = be({"u1": {"Phi_MW": u["Phi_MW"]}}).coupling["u1"]["P_MW"]
        rows["coupling_MW"] = max(abs(phi - u["Phi_MW"]), abs(p - u["P_MW"]))
    return rows


def derive(case, item, draw):
    c = copy.deepcopy(case)
    el = c["carriers"]["electric"]
    if item["id"] == "M1":
        f = float(draw["value"])
        for row in el["bus"]:
            row[2] *= f
            row[3] *= f
        for p in c["params"]:
            if p["key"].startswith("electric.bus[") and p["key"].endswith("].p"):
                p["value"] *= f
        c["case_id"] = case["case_id"] + "_m1"
        return c, {"scale": f}
    if item["id"] == "M2":
        rng = np.random.default_rng(int(draw["seed_int"]))
        old = [str(int(b[0])) for b in el["bus"]]
        new = [str(int(v)) for v in (rng.permutation(len(old)) + 11)]
        mp = dict(zip(old, new))
        order = rng.permutation(len(el["bus"]))
        el["bus"] = [el["bus"][i] for i in order]
        for row in el["bus"]:
            row[0] = int(mp[str(int(row[0]))])
        for row in el["gen"]:
            row[0] = int(mp[str(int(row[0]))])
        for row in el["branch"]:
            row[0] = int(mp[str(int(row[0]))])
            row[1] = int(mp[str(int(row[1]))])
        el["bus_ids"] = [mp[i] for i in el["bus_ids"]]
        c["case_id"] = case["case_id"] + "_m2"
        return c, {"id_map": {"electric": mp}}
    if item["id"] == "M3":
        return c, {"x0_rule": None}
    raise KeyError(item["id"])


def corner(case, entry, value):
    c = copy.deepcopy(case)
    for p in c["params"]:
        if p["key"] == entry["key"]:
            p["value"] = value
    return c


def published_value(entry, ctx):
    key = entry.get("key", "")
    results = ctx["results"]
    if key.endswith(".iterations"):
        r = [v for v in results.values() if v["component"] == "tocnr1"]
        return r[0]["iterations"] if r else None
    if key.endswith("electric.bus[1].p"):
        r = [v for v in results.values() if v["component"] == "tocnr1" and v["state_obj"] is not None]
        if not r:
            return None
        st = r[0]["state_obj"]
        case = next(iter(ctx["cases"].values()))
        ids, Y, Sbus, Vm0, Va0, pv, pq = _toy().toy_network(case)
        Vm = np.array([st.get(f"electric.Vm[{i}]") for i in ids])
        Va = np.array([st.get(f"electric.Va[{i}]") for i in ids])
        V = Vm * np.exp(1j * Va)
        S = V * np.conj(Y @ V) * float(case["carriers"]["electric"]["baseMVA"])
        return float(S.real[0])
    return None


def make_pack(**overrides) -> TrustedPack:
    hooks = dict(problem=problem, job_spec=job_spec, reference=reference, residual_rows=residual_rows,
                 complete_state=complete_state, coordinator_map=coordinator_map, coordinator_state=coordinator_state,
                 derive=derive, corner=corner, published_value=published_value, formulation_start=formulation_start,
                 formulation_rows=formulation_rows, canonical_offset=canonical_offset)
    hooks.update(overrides)
    return TrustedPack("toy2026", **hooks)
