"""WP1: the method API (Problem, Layout, Linalg, Trace, SolveOpts, Outcome, CanonicalState, protocols) and the trusted
rule library, whose rules replay their own traces with deviation 0.0."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy.sparse as sp

from paperflow.repro import api
from paperflow.repro.api import library as L
from paperflow.repro.kit import rules as R

API_DIR = Path(api.__file__).resolve().parent
FX = Path(__file__).resolve().parent / "fixtures" / "schema"
TOCNR = {"variant": "jacobian_combo", "theta": "1/3", "lhs_Y": 4, "lhs_X": -2, "rhs_Y": 1, "rhs_X": 1}
HALVE = {"min_alpha": 2.0 ** -10, "decrease_norm": "2"}
RULE_CASES = [
    ("newton", {}, "residual"),
    ("damped_newton", dict(HALVE), "residual"),
    ("two_step", dict(TOCNR), "residual"),
    ("two_step", dict(TOCNR, halving=True, **HALVE), "residual"),
    ("two_step", {"variant": "frozen_jacobian", "theta": 1}, "residual"),
    ("lm", {"lambda0": 1e-3, "rho0": 0.01, "update": "nielsen", "u": 3, "varpi": 2, "p": 3}, "gradient"),
    ("lm", {"lambda0": 1.0, "rho0": 0.25, "update": "marquardt", "down": 0.1, "up": 10, "damping": "diag"},
     "residual"),
]


def toy_problem(scale: float = 2.2) -> api.Problem:
    z = {(0, 1): 0.02 + 0.06j, (0, 2): 0.08 + 0.24j, (1, 2): 0.06 + 0.18j}
    Y = np.zeros((3, 3), complex)
    for (i, j), zz in z.items():
        y = 1 / zz
        Y[i, i] += y
        Y[j, j] += y
        Y[i, j] -= y
        Y[j, i] -= y
    P2, P3, Q3 = 0.4, -0.9 * scale, -0.35 * scale

    def V(x):
        return np.array([1.0, 1.02, x[2]]) * np.exp(1j * np.array([0.0, x[0], x[1]]))

    def F(x):
        v = V(x)
        S = v * np.conj(Y @ v)
        return np.array([S.real[1] - P2, S.real[2] - P3, S.imag[2] - Q3])

    def J(x):
        v = V(x)
        I = Y @ v
        Vn = v / np.abs(v)
        dVa = 1j * np.diag(v) @ np.conj(np.diag(I) - Y @ np.diag(v))
        dVm = np.diag(v) @ np.conj(Y @ np.diag(Vn)) + np.conj(np.diag(I)) @ np.diag(Vn)
        top = np.hstack([dVa.real[np.ix_([1, 2], [1, 2])], dVm.real[np.ix_([1, 2], [2])]])
        bot = np.hstack([dVa.imag[np.ix_([2], [1, 2])], dVm.imag[np.ix_([2], [2])]])
        return np.vstack([top, bot])

    lay = api.Layout([api.Block("Va", 2, "rad", ("electric.Va[2]", "electric.Va[3]")),
                      api.Block("Vm", 1, "pu", ("electric.Vm[3]",))])
    eq = api.Layout([api.Block("P", 2, "pu"), api.Block("Q", 1, "pu")])
    return api.Problem("toy", lay, eq, F, J, starts={"flat": [0.0, 0.0, 1.0], "S1": [0.05, -0.1, 0.95]})


def solve_with(family, params, criterion, scale=2.2, max_iter=60):
    prob = toy_problem(scale)
    la = api.Linalg()
    tr = api.Trace(prob, la)
    x0 = prob.x0("flat")
    tr.bind_start(x0)
    opts = api.SolveOpts(1e-10, max_iter, "inf", constants=params, criterion=criterion)
    out = L.get_rule(family).solve(prob, x0, opts, tr, la)
    tr.bind_outcome(out.x)
    return prob, tr, out


# ============================================================================================ imports
def test_api_imports_only_stdlib_numpy_and_scipy_sparse():
    for f in sorted(API_DIR.glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                mods = [node.module]
            else:
                continue
            for m in mods:
                top = m.split(".")[0]
                assert top in R.STDLIB or top == "numpy" or m.startswith("scipy.sparse"), (f.name, m)


def test_staged_api_imports_nothing_else(tmp_path):
    from paperflow.repro.kit import stage_kit
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False)
    code = ("import sys, json; before = set(sys.modules); import ai4r_method_api, ai4r_method_api.library; "
            "new = sorted({m.split('.')[0] for m in set(sys.modules) - before}); print(json.dumps(new))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", f"import sys; sys.path.insert(0, {str(kit)!r}); " + code],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    new = json.loads(p.stdout.strip().splitlines()[-1])
    bad = [m for m in new if m not in R.STDLIB and m not in ("numpy", "scipy", "ai4r_method_api", "cython_runtime")
           and not m.startswith("_")]
    assert bad == [], bad


# ============================================================================================ layout / state / case
def test_layout_pack_unpack_and_json():
    lay = api.Layout([api.Block("Va", 2, "rad", ("electric.Va[2]", "electric.Va[3]")), ("Vm", 1, "pu")])
    x = lay.pack({"Va": [0.1, 0.2], "Vm": [1.0]})
    assert x.tolist() == [0.1, 0.2, 1.0] and lay.n == 3
    assert lay.names == ("electric.Va[2]", "electric.Va[3]", "Vm[0]")
    assert lay.unpack(x)["Va"].tolist() == [0.1, 0.2] and lay.index("Vm[0]") == 2 and lay.block_of(1) == "Va"
    assert api.Layout.from_json(lay.to_json()) == lay
    with pytest.raises(api.LayoutError):
        lay.pack({"Va": [0.1]})
    with pytest.raises(api.LayoutError):
        api.Layout([("a", 1, ""), ("a", 1, "")])


def test_canonical_state_roundtrip_and_partial_maps():
    st = api.CanonicalState.electric_state(["1", "2"], [1.0, 1.02], [0.0, -0.1],
                                           coupling={"chp1": {"P_MW": 1.5, "Phi_MW": 2.0}})
    assert st.get("electric.Vm[2]") == 1.02 and st.get("coupling.Phi_MW[chp1]") == 2.0
    back = api.CanonicalState.from_json(json.loads(json.dumps(st.to_json())))
    assert back.names() == st.names()
    lay = api.Layout([api.Block("Va", 1, "rad", ("electric.Va[2]",)), api.Block("Vm", 1, "pu", ("electric.Vm[1]",))])
    assert api.x_from_state(lay, st).tolist() == [-0.1, 1.0]
    part = api.state_from_x(lay, [0.3, 0.9])
    assert part.electric.ids["bus"] == ("2", "1") and np.isnan(part.electric.values["Vm"][0])
    assert api.parse_canonical_name("heat.m[12]") == ("heat", "m", "12")
    assert api.parse_canonical_name("Ts'[3]") is None
    heat = api.CanonicalState(heat=api.CanonicalState.thermal("heat", ["n1", "n2"], ["p1"], [3.0], [70, 69], [30, 31]))
    assert heat.get("heat.Ts[n2]") == 69.0


def test_resolved_case_is_read_only_and_logs_access():
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    case = api.ResolvedCase(doc)
    assert case.param("electric.bus[3].p") == 198.0 and case.ledger_id("electric.bus[3].p") == "L001"
    assert case.accessed_params == ("electric.bus[3].p",)
    with pytest.raises(TypeError):
        case.carriers["electric"]["baseMVA"] = 1.0
    with pytest.raises(KeyError):
        case.param("electric.bus[9].p")
    d = case.derive(case_id="toy_derived", params=[])
    assert d.kind == "derived" and d["derived_from"] == "toy_original" and d.param_keys == ()
    assert case._to_dict()["carriers"]["electric"]["bus"][2][2] == 198.0


# ============================================================================================ linalg / problem / opts
def test_linalg_counts_factorizations_and_solves():
    la = api.Linalg()
    A = sp.csc_matrix(np.array([[4.0, 1.0], [1.0, 3.0]]))
    f = la.factorize(A)
    x = f.solve([1.0, 2.0])
    assert np.allclose(A @ x, [1.0, 2.0])
    f.solve(np.eye(2))
    la.factorize(np.eye(3)).solve(np.ones(3))
    assert la.counts == {"factorizations": 2, "solves": 4}
    with pytest.raises(api.SingularMatrix):
        la.factorize(np.zeros((2, 2)))
    with pytest.raises(api.NonFiniteMatrix):
        la.factorize(np.array([[1.0, np.nan], [0.0, 1.0]]))
    assert la.counts["factorizations"] == 4                        # attempts are counted


def test_problem_counts_and_starts():
    prob = toy_problem()
    F = prob.residual(prob.x0("flat"))
    J = prob.jacobian(prob.x0("flat"))
    assert F.shape == (3,) and sp.issparse(J) and J.shape == (3, 3)
    assert prob.counts == {"F": 1, "J": 1}
    assert prob.x0("registered:S1").tolist() == [0.05, -0.1, 0.95]
    assert prob.x0("scaled:0.5").tolist() == [0.0, 0.0, 0.5]
    with pytest.raises(api.ProblemError):
        prob.x0("solution")
    with pytest.raises(api.ProblemError):
        prob.residual([1.0, 2.0])
    st = prob.to_canonical([0.0, 0.0, 1.0])
    assert st.get("electric.Vm[3]") == 1.0


def test_solve_opts_and_outcome_validation():
    o = api.SolveOpts(1e-8, 10, constants={"theta": "1/3"}, choices={"start": "flat"}, strict=True)
    assert o.constant("theta") == "1/3" and o.choice("start") == "flat"
    assert o.met(1e-9) and not o.met(1e-8) and not o.met(float("nan"))
    with pytest.raises(KeyError):
        o.constant("rho0")
    with pytest.raises(TypeError):
        o.constants["x"] = 1
    assert api.SolveOpts.from_json(o._to_json()) == o
    for bad in ({"tol": 0, "max_iter": 1}, {"tol": 1e-8, "max_iter": -1}, {"tol": 1e-8, "max_iter": 1, "norm": "3"}):
        with pytest.raises(ValueError):
            api.SolveOpts(**bad)
    with pytest.raises(ValueError):
        api.Outcome(True, [1.0], 2, "max_iter")
    with pytest.raises(ValueError):
        api.Outcome(False, [1.0], 2, "done")


# ============================================================================================ trace
def test_trace_npz_is_deterministic_and_roundtrips():
    prob, tr, out = solve_with("newton", {}, "residual")
    b1 = tr.to_npz_bytes()
    prob2, tr2, out2 = solve_with("newton", {}, "residual")
    assert b1 == tr2.to_npz_bytes()                                # same content -> same bytes
    td = api.load_trace(b1)
    assert td.meta["schema"] == "ai4r-s9-trace/1" and td.iterates == out.iterations + 1
    assert np.array_equal(td.X[0], td.x0) and np.array_equal(td.X[-1], td.x_out)
    assert td.counter_names == ["F", "J", "factorizations", "solves"]
    assert td.meta["layout"]["blocks"][0]["names"] == ["electric.Va[2]", "electric.Va[3]"]
    from paperflow.repro import schema as S
    assert S.validate(td.meta, "trace") == []


def test_trace_records_violations_aux_side_and_events():
    tr = api.Trace()
    tr.iterate(0, [1.0, 2.0], aux={"Y": [0.5]}, res=1.0)
    tr.iterate(2, [1.0, 2.0])                                       # gap in k
    tr.iterate(2, [1.0])                                            # wrong size
    tr.iterate(0, [9.0, 9.0], stage="inner")
    tr.event("halving", j=3)
    tr.iterate(3, [1.0, 2.0], k_bad="x")
    codes = [v["code"] for v in tr.violations]
    assert codes.count("k_sequence") == 1 and "shape" in codes and "scalar_type" in codes
    a = tr.arrays()
    assert a["aux__Y"].shape == (4, 1) and np.isnan(a["aux__Y"][1, 0])
    assert a["side__inner__X"].tolist() == [[9.0, 9.0]] and a["side__inner__parent"].tolist() == [2]
    assert tr.meta()["events"][0] == {"name": "halving", "at": 2, "scalars": {"j": 3.0}}


# ============================================================================================ library
@pytest.mark.parametrize("family,params,criterion", RULE_CASES, ids=[f"{f}-{i}" for i, (f, _, _) in
                                                                      enumerate(RULE_CASES)])
def test_library_rule_replays_its_own_trace_with_zero_deviation(family, params, criterion):
    prob, tr, out = solve_with(family, params, criterion)
    assert out.converged and out.stop_reason == "tol"
    td = api.load_trace(tr.to_npz_bytes())
    rule = L.get_rule(family)
    rep = L.replay(family, toy_problem(), td.X, params, states=td.states(rule.STATE_KEYS), explain=True)
    assert rep["pass"] and rep["max_deviation"] == 0.0 and rep["steps"] == out.iterations
    assert not rep["missing"] and not rep["errors"]


def test_fixed_point_outer_replays_its_own_trace():
    G = api.FixedPointProblem("fp", api.Layout([api.Block("x", 2, "MW")]), lambda x: 0.5 * np.cos(x) + 0.1,
                              starts={"case": [0.0, 1.0]})
    tr = api.Trace(G)
    out = L.fixed_point_outer.solve(G, G.x0("case"), api.SolveOpts(1e-12, 200, criterion="outer_change"), tr)
    assert out.converged
    rep = L.replay("fixed_point_outer", G, tr.X, {})
    assert rep["pass"] and rep["max_deviation"] == 0.0
    relaxed = L.replay("fixed_point_outer", G, tr.X, {"relaxation": 0.5})
    assert not relaxed["pass"]


def test_cost_per_iteration_follows_the_rule():
    _, tr, out = solve_with("two_step", dict(TOCNR), "residual")
    C = api.load_trace(tr.to_npz_bytes()).arrays["C"]
    steps = np.diff(C, axis=0)
    assert all(tuple(r) == (1, 2, 2, 2) for r in steps)            # (F, J, factorizations, solves)
    _, tr, _ = solve_with("newton", {}, "residual")
    assert all(tuple(r) == (1, 1, 1, 1) for r in np.diff(api.load_trace(tr.to_npz_bytes()).arrays["C"], axis=0))


def test_replay_separates_methods_and_detects_a_fake():
    _, tr_n, _ = solve_with("newton", {}, "residual")
    _, tr_t, _ = solve_with("two_step", dict(TOCNR), "residual")
    assert not L.replay("two_step", toy_problem(), tr_n.X, TOCNR)["pass"]
    assert not L.replay("newton", toy_problem(), tr_t.X, {})["pass"]
    # a fake 'third order' scheme: two hidden Newton steps per recorded iterate
    prob = toy_problem()
    x = prob.x0("flat")
    X = [x]
    for _ in range(3):
        for _ in range(2):
            x = x - np.linalg.solve(prob.jacobian(x).toarray(), prob.residual(x))
        X.append(x)
    rep = L.replay("two_step", toy_problem(), np.array(X), TOCNR)
    assert not rep["pass"] and rep["max_ratio"] > 1.0


def test_lm_replay_checks_acceptance_and_damping_updates():
    params = RULE_CASES[5][1]
    _, tr, out = solve_with("lm", params, "gradient")
    td = api.load_trace(tr.to_npz_bytes())
    states = td.states(L.lm.STATE_KEYS)
    assert states[0] == {"lam": 1e-3, "nu": 2.0}
    bad = [dict(s) for s in states]
    bad[2]["lam"] *= 1.5
    rep = L.replay("lm", toy_problem(), td.X, params, states=bad)
    assert not rep["pass"] and any(not r.get("state_pass", True) for r in rep["rows"])
    row = L.replay("lm", toy_problem(), td.X, params, states=states, explain=True)["rows"][0]
    assert row["predicates"]["acceptance_ok"]


def test_damped_newton_explains_the_halving_index():
    prob = toy_problem(2.6)
    p = L.damped_newton.check_params(HALVE)
    x = prob.x0("flat")
    s = L.damped_newton.step(prob, x, p, api.Linalg())
    ex = L.damped_newton.explain(toy_problem(2.6), x, s.x, p)
    assert ex["halving_minimal"] and ex["j_candidate"] == ex["j_rule"] == s.info["halvings"]
    dx = s.x - x
    wrong = x + 0.5 * dx if s.info["halvings"] == 0 else x + 2 * dx
    assert not L.damped_newton.explain(toy_problem(2.6), x, wrong, p)["halving_minimal"] or \
        L.damped_newton.explain(toy_problem(2.6), x, wrong, p)["j_candidate"] != s.info["halvings"]


def arctan_problem() -> api.Problem:
    """F(x) = arctan(x): from x0 = 5 a full Newton step (and the ToCNR combination) overshoots, and no alpha >= 1/2
    decreases |F|, so a halving rule with min_alpha 1/2 reaches its floor."""
    lay = api.Layout([api.Block("x", 1, "1")])
    eq = api.Layout([api.Block("F", 1, "1")])
    return api.Problem("atan", lay, eq, lambda x: np.arctan(np.asarray(x, float)),
                       lambda x: np.array([[1.0 / (1.0 + float(x[0]) ** 2)]]), starts={"hard": [5.0]})


FLOOR_RULES = [("damped_newton", {"min_alpha": 0.5, "decrease_norm": "inf"}),
               ("two_step", dict(TOCNR, halving=True, min_alpha=0.5, decrease_norm="inf"))]


@pytest.mark.parametrize("family,base", FLOOR_RULES, ids=["damped_newton", "two_step"])
def test_floor_accepted_halving_step_is_minimal(family, base):
    """MATH-5: a step the rule accepts at its halving floor (floor_action accept, the default) replays with
    halving_minimal true, so F2.halving passes an honest damped run that reaches the floor; taking another alpha at
    the floor still fails."""
    from paperflow.repro.eval import replay as RP
    prob = arctan_problem()
    rule = L.get_rule(family)
    p = rule.check_params(base)
    assert p["floor_action"] == "accept"
    x0 = prob.x0("hard")
    s = rule.step(prob, x0, p, api.Linalg())
    f0 = abs(float(np.arctan(x0[0])))
    assert s.info["accepted"] and s.info["alpha"] == 0.5 and s.info["halvings"] == 1
    assert all(t > f0 for t in s.info["tested"])                     # no trial alpha decreased |F|: the floor
    rep = L.replay(family, prob, np.array([x0, s.x]), p, explain=True)
    assert rep["pass"] and rep["max_deviation"] == 0.0
    ex = rep["rows"][0]["predicates"]
    assert ex["decrease_ok"] == [False, False] and ex["floor_reached"] and ex["rule_choice"] == "floor_accept"
    assert ex["j_rule"] == ex["j_candidate"] == 1 and ex["halving_minimal"]
    checks = RP.f2_checks(rep, family, p, entry="e", state="s", binding=True, evidence=[])
    assert {c["id"]: c["status"] for c in checks} == {"F2": "PASS", "F2.halving": "PASS"}
    full = x0 - (x0 - s.x) / 0.5                                      # alpha 1 instead of the floor alpha
    bad = rule.explain(prob, x0, full, p)
    assert bad["j_candidate"] == 0 and not bad["halving_minimal"]


@pytest.mark.parametrize("family,base", FLOOR_RULES, ids=["damped_newton", "two_step"])
def test_floor_stop_halving_step_is_minimal(family, base):
    """MATH-5 (floor_action stop): the rule takes no step at the floor; a recorded x_{k+1} = x_k is the rule's
    choice, a step at the floor alpha is not."""
    prob = arctan_problem()
    rule = L.get_rule(family)
    p = rule.check_params(dict(base, floor_action="stop"))
    x0 = prob.x0("hard")
    s = rule.step(prob, x0, p, api.Linalg())
    assert s.info["failed"] and np.array_equal(s.x, x0)
    rep = L.replay(family, prob, np.array([x0, s.x]), p, explain=True)
    ex = rep["rows"][0]["predicates"]
    assert rep["pass"] and ex["rule_choice"] == "floor_stop" and ex["j_rule"] is None
    assert ex["j_candidate"] is None and ex["halving_minimal"]
    accepted = rule.step(prob, x0, rule.check_params(base), api.Linalg()).x       # the floor-accept step
    assert not rule.explain(prob, x0, accepted, p)["halving_minimal"]


def test_halving_explain_mirrors_the_rule_trials():
    """The explained trial alphas are the rule's: alpha 1 is always tried (min_alpha > 1 included), and a zero
    residual (d = 0: every trial point is x, no trial decreases ||F||) is an honest floor step."""
    prob = arctan_problem()
    p = L.damped_newton.check_params({"min_alpha": 2.0, "decrease_norm": "2"})
    x0 = prob.x0("hard")
    s = L.damped_newton.step(prob, x0, p, api.Linalg())
    ex = L.damped_newton.explain(prob, x0, s.x, p)
    assert ex["alphas_tested"] == [1.0] and s.info["alpha"] == 1.0 and ex["halving_minimal"]
    z = np.zeros(1)
    p = L.damped_newton.check_params(HALVE)
    s = L.damped_newton.step(prob, z, p, api.Linalg())
    assert np.array_equal(s.x, z)
    ex = L.damped_newton.explain(prob, z, s.x, p)
    assert len(ex["alphas_tested"]) == 11 and not any(ex["decrease_ok"]) and ex["halving_minimal"]


def test_tabulated_problem_reports_missing_points_for_probing():
    _, tr, _ = solve_with("two_step", dict(TOCNR), "residual")
    prob = toy_problem()
    tab = api.TabulatedProblem(prob.layout, prob.eq_blocks)
    for x in tr.X:
        tab.add(x, prob.residual(x), prob.jacobian(x))
    rep = L.replay("two_step", tab, tr.X, TOCNR)
    assert rep["missing"] and all(m["what"] == "J" for m in rep["missing"])       # J(Y) at the predictor points
    for m in rep["missing"]:
        tab.add(m["x"], prob.residual(m["x"]), prob.jacobian(m["x"]))
    rep = L.replay("two_step", tab, tr.X, TOCNR)
    assert rep["pass"] and rep["max_deviation"] == 0.0


def test_rule_parameters_are_checked():
    with pytest.raises(api.RuleParamError, match="required"):
        L.two_step.check_params({"variant": "jacobian_combo", "theta": 0.3})
    with pytest.raises(api.RuleParamError, match="unknown"):
        L.newton.check_params({"theta": 1})
    with pytest.raises(api.RuleParamError):
        L.lm.check_params({"lambda0": -1, "rho0": 0.1, "update": "marquardt", "down": 0.1, "up": 10})
    with pytest.raises(api.RuleParamError):
        L.two_step.check_params({"variant": "frozen_jacobian", "theta": 1, "halving": True})
    assert L.two_step.check_params(TOCNR)["theta"] == pytest.approx(1 / 3, abs=0)
    assert L.number("2**-10") == 2.0 ** -10
    with pytest.raises(api.RuleParamError):
        L.number("__import__('os')")
    with pytest.raises(api.RuleParamError, match="required"):
        L.get_rule("two_step").solve(toy_problem(), [0.0, 0.0, 1.0], api.SolveOpts(1e-8, 5), api.Trace(), api.Linalg())


def test_library_stop_reasons():
    _, _, out = solve_with("newton", {}, "residual", max_iter=1)
    assert not out.converged and out.stop_reason == "max_iter" and out.iterations == 1
    prob = api.Problem("sing", api.Layout([("x", 1, "")]), api.Layout([("f", 1, "")]), lambda x: x ** 2 + 1.0,
                       lambda x: np.array([[0.0]]), starts={"flat": [0.0]})
    out = L.newton.solve(prob, prob.x0("flat"), api.SolveOpts(1e-8, 5), api.Trace(prob), api.Linalg())
    assert out.stop_reason == "singular" and out.iterations == 0


# ============================================================================================ protocols
def test_protocols_and_harness_wrappers():
    import importlib.util
    path = FX / "kit" / "candidates" / "good" / "toy2026" / "toypf" / "formulation.py"
    sys.modules.setdefault("ai4r_method_api", api)
    spec = importlib.util.spec_from_file_location("toy_formulation_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    case = api.ResolvedCase(json.loads((FX / "case.good.json").read_text(encoding="utf-8")))
    form = mod.PolarPF(case)
    assert isinstance(form, api.Formulation) and not isinstance(form, api.Coordinator)
    prob = api.Problem.from_formulation(form, id="formulation:pf")
    la = api.Linalg()
    tr = api.Trace(prob, la)
    out = L.newton.solve(prob, prob.x0("flat"), api.SolveOpts(1e-10, 30), tr, la)
    assert out.converged and prob.meta["eq_refs"] == {"P": "active_balance", "Q": "reactive_balance"}
    assert prob.to_canonical(out.x).get("electric.Vm[1]") == pytest.approx(1.0)
    calls = []
    cs = api.CarrierSolve("heat", lambda inj: calls.append(inj) or api.CanonicalState(coupling={"u1": {"Phi_MW": 1.0}}))
    tr2 = api.Trace(sources={"carrier:heat": cs}, layout=api.Layout([("P", 1, "MW")]))
    tr2.iterate(0, [0.0])
    cs({"u1": {"P_MW": 2}})
    tr2.iterate(1, [1.0])
    assert cs.counts == {"calls": 1} and cs.calls == ({"u1": {"P_MW": 2.0}},)
    assert api.load_trace(tr2.to_npz_bytes()).counter("carrier:heat:calls").tolist() == [0, 1]
    spec2 = api.CouplingSpec([{"id": "u1", "kind": "chp", "role": "slack"}], api.Layout([("P", 1, "MW")]), [0.0])
    assert spec2.unit("u1")["kind"] == "chp" and spec2.x0.tolist() == [0.0]


def test_card_rule_params_become_solve_constants():
    card = json.loads((FX / "method_card.good.json").read_text(encoding="utf-8"))
    c = L.card_rule_params(card["components"][0])
    assert c == {"variant": "jacobian_combo", "theta": 1.0 / 3.0, "lhs_Y": 4.0, "lhs_X": -2.0, "rhs_Y": 1.0,
                 "rhs_X": 1.0}
    assert L.two_step.check_params(c)["theta"] == 1.0 / 3.0
    assert L.card_rule_params(card["components"][1]) == {}
    with pytest.raises(api.RuleParamError):
        L.card_rule_params({"rule_family": "newton", "rule_params": {"theta": {"value": 1}}})


# ============================================================================================ FIX-A: parameters (A2)
CHECK_CASES = RULE_CASES + [
    ("lm", {"lambda0": 1e-3, "rho0": 0.01, "update": "nielsen", "u": 3, "varpi": 2, "p": 3, "nu0": 4}, "gradient"),
    ("damped_newton", dict(HALVE, armijo_c=1e-4, floor_action="stop"), "residual"),
    ("fixed_point_outer", {}, None),
    ("fixed_point_outer", {"relaxation": 0.5}, None),
]


@pytest.mark.parametrize("family,params,criterion", CHECK_CASES, ids=[f"{f}-{i}" for i, (f, _, _) in
                                                                       enumerate(CHECK_CASES)])
def test_check_params_is_idempotent_and_replay_takes_normalised_params(family, params, criterion):
    """A2: check_params(check_params(p)) == check_params(p) for every library rule (lm nu0 defaults to None), and
    replay(rule, prob, X, rule.check_params(p)) works: the rule's own trace replays with deviation 0.0."""
    rule = L.get_rule(family)
    p1 = rule.check_params(params)
    p2 = rule.check_params(p1)
    assert p2 == p1 and rule.check_params(p2) == p1
    if family == "lm" and params["update"] == "nielsen" and "nu0" not in params:
        assert p1["nu0"] is None and rule.initial_state(p1) == rule.initial_state(params)
    if family == "fixed_point_outer":
        G = api.FixedPointProblem("fp", api.Layout([api.Block("x", 2, "MW")]), lambda x: 0.5 * np.cos(x) + 0.1,
                                  starts={"case": [0.0, 1.0]})
        tr = api.Trace(G)
        out = rule.solve(G, G.x0("case"), api.SolveOpts(1e-12, 400, criterion="outer_change", constants=params), tr)
        assert out.converged
        rep = L.replay(rule, G, tr.X, p1)
    else:
        prob, tr, out = solve_with(family, params, criterion)
        assert out.converged
        td = api.load_trace(tr.to_npz_bytes())
        rep = L.replay(family, toy_problem(), td.X, p1, states=td.states(rule.STATE_KEYS))
    assert rep["pass"] and rep["max_deviation"] == 0.0 and rep["params"] == p1


# ============================================================================================ FIX-A: replay floors (A3)
def _converging_chain(steps: int = 8):
    """Newton steps on the toy problem past convergence: the last steps move by round-off only."""
    prob = toy_problem()
    X = [prob.x0("flat")]
    for _ in range(steps):
        X.append(L.newton.step(prob, X[-1], {}).x)
    X = np.array(X)
    moves = [float(np.max(np.abs(X[k + 1] - X[k]))) for k in range(X.shape[0] - 1)]
    return prob, X, moves


def test_replay_threshold_is_interface_i2():
    eps = np.finfo(float).eps
    assert L.replay_threshold(1e-3, 2.0) == 1e-9 * max(1e-3, 1e-13 * 2.0) + 4 * eps * 2.0
    assert L.replay_threshold(0.0, 0.5) == 1e-9 * 1e-13 + 4 * eps                    # max(1, s) with s < 1
    assert L.replay_threshold(0.0, 3.0, abs_floor=1e-10) == 1e-10 + 4 * eps * 3.0
    assert L.replay_threshold(1e-3, 3.0, abs_floor=1e-15) == 1e-9 * 1e-3 + 4 * eps * 3.0   # rtol * move wins
    with pytest.raises(api.RuleParamError):
        L.replay("newton", toy_problem(), np.zeros((2, 3)), {}, abs_floor=-1.0)
    with pytest.raises(api.RuleParamError):
        L.replay("newton", toy_problem(), np.zeros((2, 3)), {}, abs_floor=float("nan"))


def test_replay_passes_round_off_at_a_converged_step_and_fails_a_moving_deviation():
    """A3: a same-build replay gives 0.0; 3 ulp at a converged step pass; 1e-9 relative at a moving step fails;
    abs_floor admits a deviation the relative terms do not."""
    prob, X, moves = _converging_chain()
    rep = L.replay("newton", toy_problem(), X, {})
    assert rep["pass"] and rep["max_deviation"] == 0.0
    k_last = X.shape[0] - 2                                     # the converged step: a round-off move
    assert moves[k_last] < 1e-14
    Y = X.copy()
    Y[-1] = Y[-1] + 3 * np.spacing(np.abs(Y[-1]))              # 3 ulp of each component
    row = L.replay("newton", toy_problem(), Y, {})["rows"][k_last]
    assert 0.0 < row["deviation"] and row["pass"], row
    # a moving step (the first, |dx| ~ 0.1): a deviation of 1e-9 relative to |x_{k+1}| fails
    Z = X.copy()
    Z[1] = Z[1] * (1.0 + 1e-9)
    rep = L.replay("newton", toy_problem(), Z, {})
    assert moves[0] > 1e-3 and not rep["rows"][0]["pass"] and rep["rows"][0]["ratio"] > 1.0
    # abs_floor: a 1e-12 deviation at the converged step fails the relative terms and passes a 1e-10 floor
    W = X.copy()
    W[-1] = W[-1] + 1e-12
    assert not L.replay("newton", toy_problem(), W, {})["rows"][k_last]["pass"]
    rep = L.replay("newton", toy_problem(), W, {}, abs_floor=1e-10)
    assert rep["rows"][k_last]["pass"] and rep["rows"][k_last]["threshold"] >= 1e-10
    assert set(rep) == {"family", "params", "steps", "rows", "max_deviation", "max_ratio", "pass", "missing",
                        "errors"}                               # the record keeps its shape


# ============================================================================================ FIX-A: L1 logging (A4, A5)
def test_resolved_case_records_defaulted_params():
    """A4 / interface I1: param(key, default) with the key absent returns the default and records the key."""
    case = api.ResolvedCase(json.loads((FX / "case.good.json").read_text(encoding="utf-8")))
    assert case.param("x", 0.37) == 0.37 and case.param("electric.bus[3].p", 0.0) == 198.0
    assert case.param("y", None) is None
    assert case.defaulted_params == ("x", "y") and case.accessed_params == ("electric.bus[3].p",)
    assert case.has_param("electric.bus[3].p") is True and case.defaulted_params == ("x", "y")   # present: no record
    # S9 harden round 5 (SEC-3): asking about an absent key selects a fallback, so it is recorded like a default
    assert case.has_param("z") is False and case.defaulted_params == ("x", "y", "z")
    with pytest.raises(KeyError):
        case.param("w")                                    # recorded before the KeyError: catching it hides nothing
    assert case.defaulted_params == ("w", "x", "y", "z")


def test_coupling_spec_logs_parameter_reads_and_defaults():
    """A5: CouplingSpec(case=...) delegates param() to the ResolvedCase; coupling.params is a read-only mapping
    whose reads are logged and whose missing-key defaults are recorded; old-style key reads keep working."""
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    doc["params"] = doc["params"] + [{"key": "coupling[u1].heat_to_power_ratio", "value": 1.3, "unit": "1",
                                      "ledger_id": "L010"},
                                     {"key": "coupling[u1].p_condensing", "value": 0.6, "unit": "MWe",
                                      "ledger_id": "L011"}]
    case = api.ResolvedCase(doc)
    units = doc["carriers"]["coupling"]
    job_params = {"coupling[u1].heat_to_power_ratio": 1.3, "coupling[u1].p_condensing": 0.6}
    cs = api.CouplingSpec(units, api.Layout([("P", 1, "MW")]), [0.0], job_params, case=case)
    assert cs.params["coupling[u1].heat_to_power_ratio"] == 1.3            # the goldens' read
    assert cs.param("coupling[u1].p_condensing") == 0.6
    assert cs.params.get("coupling[u1].z_ratio", 8.1) == 8.1                 # a default: recorded
    assert cs.param("coupling[u1].p_electric", 0.3) == 0.3                   # a default through param()
    assert "coupling[u1].heat_to_power_ratio" in cs.params and len(cs.params) == 2
    assert cs.accessed_params == ("coupling[u1].heat_to_power_ratio", "coupling[u1].p_condensing")
    assert cs.defaulted_params == ("coupling[u1].p_electric", "coupling[u1].z_ratio")
    assert case.accessed_params == ("coupling[u1].p_condensing",)            # delegated reads are logged there too
    assert case.defaulted_params == ("coupling[u1].p_electric",)
    with pytest.raises(KeyError):
        cs.params["coupling[u1].nope"]
    with pytest.raises(KeyError):
        cs.param("coupling[u1].nope")
    with pytest.raises(TypeError):
        cs.params["coupling[u1].z_ratio"] = 1.0                              # read-only
    assert isinstance(cs.params, api.CouplingParams)
    # without job params the case's coupling[*] parameters are exposed; items() reads (and logs) every key
    cs2 = api.CouplingSpec(units, None, None, case=api.ResolvedCase(doc))
    assert dict(cs2.params.items()) == job_params and cs2.accessed_params == tuple(sorted(job_params))
    # without a case (old construction) the job params serve param() as well
    cs3 = api.CouplingSpec(units, None, None, job_params)
    assert cs3.param("coupling[u1].p_condensing") == 0.6 and cs3.param("k", 2.0) == 2.0
    assert cs3.accessed_params == ("coupling[u1].p_condensing",) and cs3.defaulted_params == ("k",)


# ============================================================================================ round 3: I1 opts defaults
@pytest.fixture()
def default_sink():
    """The driver's process-wide default sink, installed for one test and removed afterwards."""
    sink = set()
    api.case._install_default_sink(sink)
    try:
        yield sink
    finally:
        api.case._install_default_sink(None)


def test_solve_opts_records_every_default_returning_read(default_sink):
    """U1 / interface I1: opts.constant(name, d), opts.choice(name, d), opts.constants.get(name, d) and
    opts.choices.get(name[, d]) on a missing name return the default and record 'opts.constant:<name>' /
    'opts.choice:<name>'; reads and membership tests of present names, len, iteration, items, to_json and equality
    record nothing; a read without a default of a missing name is recorded before its KeyError (SEC-3).
    dataclasses.replace and copies share the record; a SolveOpts built anew (from_json) has its own record, and every
    one of them reaches the driver's sink."""
    import copy
    import dataclasses
    o = api.SolveOpts(1e-8, 10, constants={"theta": "1/3", "seq": [1, 2]}, choices={"start": "flat"})
    assert o.constant("theta") == "1/3" and o.choice("start") == "flat" and o.constants["seq"] == (1, 2)
    assert o.constants.get("theta", 9) == "1/3" and o.choices.get("start") == "flat"
    assert "theta" in o.constants and "start" in o.choices.keys()                 # present names: no record
    assert len(o.constants) == 2 and sorted(o.constants) == ["seq", "theta"]
    assert dict(o.choices.items()) == {"start": "flat"} and o._to_json()["constants"]["seq"] == [1, 2]
    assert o == api.SolveOpts.from_json(o._to_json()) and o.defaulted_params == () and default_sink == set()
    assert o.constant("relaxation", 0.5) == 0.5
    assert o.choice("min_alpha", 0.25) == 0.25
    assert o.constants.get("decrease_norm", 2.0) == 2.0
    assert o.choices.get("floor_action") is None                         # get(name) with no default: None, recorded
    want = ("opts.choice:floor_action", "opts.choice:min_alpha", "opts.constant:decrease_norm",
            "opts.constant:relaxation")
    assert o.defaulted_params == want and default_sink == set(want)
    with pytest.raises(KeyError):
        o.constant("nope")                                       # no default: recorded, then KeyError (SEC-3)
    with pytest.raises(KeyError):
        o.choices["nope"]
    with pytest.raises(TypeError):
        o.constants["theta"] = 1
    assert {"opts.constant:nope", "opts.choice:nope"} <= set(o.defaulted_params)
    assert {"opts.constant:nope", "opts.choice:nope"} <= default_sink
    o2 = dataclasses.replace(o, max_iter=3)                                # a copy keeps the record
    assert o2.constant("copied", 1.0) == 1.0
    assert "opts.constant:copied" in o.defaulted_params and o2.defaulted_params == o.defaulted_params
    assert copy.deepcopy(o).defaulted_params == o.defaulted_params
    o3 = api.SolveOpts.from_json(o._to_json())                              # built anew: own record, same sink
    assert o3.defaulted_params == () and o3.choice("fresh", 1.0) == 1.0
    assert o3.defaulted_params == ("opts.choice:fresh",) and "opts.choice:fresh" not in o.defaulted_params
    assert "opts.choice:fresh" in default_sink


def test_library_rules_record_no_default():
    """The trusted library reads its optional parameters by membership (diverge_above, PARAMS): a library solve on
    opts without them leaves defaulted_params empty."""
    for family, params, crit in RULE_CASES:
        opts = api.SolveOpts(1e-10, 30, "inf", constants=params, criterion=crit)
        L.get_rule(family).solve(toy_problem(), toy_problem().x0("flat"), opts, api.Trace(), api.Linalg())
        assert opts.defaulted_params == (), family
    opts = api.SolveOpts(1e-10, 5, choices={"diverge_above": 1e30})
    out = L.newton.solve(toy_problem(), toy_problem().x0("flat"), opts, api.Trace(), api.Linalg())
    assert out.converged and opts.defaulted_params == ()


def test_coupling_unit_params_record_defaults_but_not_reads(default_sink):
    """U1 on the public mappings of coupling-unit parameters: case.carriers['coupling'][i]['params'] and
    coupling.units[i]['params'] are read-only ParamsViews; reads of present names stay unlogged (they mirror the
    ledgered coupling[<id>].* keys), get(name, d) on a missing name records the default.  CouplingSpec units are
    copies: the caller's dicts are not shared."""
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    case = api.ResolvedCase(doc)
    u = case.carriers["coupling"][0]
    assert isinstance(u["params"], api.ParamsView) and u["params"]["ratio"] == 1.3
    assert u["params"].get("ratio", 9.0) == 1.3 and "ratio" in u["params"] and dict(u["params"]) == {"ratio": 1.3}
    assert case.accessed_params == () and case.defaulted_params == ()
    assert u["params"].get("p_condensing_MW", 0.8) == 0.8
    assert case.defaulted_params == ("case.carriers.coupling[u1].params:p_condensing_MW",)
    assert "zeta" not in u["params"]                                       # SEC-3: an absent name asked: recorded
    assert case.defaulted_params == ("case.carriers.coupling[u1].params:p_condensing_MW",
                                     "case.carriers.coupling[u1].params:zeta")
    assert case._to_dict() == doc and case["carriers"]["coupling"][0]["params"] is u["params"]
    with pytest.raises(TypeError):
        u["params"]["ratio"] = 2.0
    units = doc["carriers"]["coupling"]
    cs = api.CouplingSpec(units, None, None, case=api.ResolvedCase(doc))
    up = cs.unit("u1")["params"]
    assert up["ratio"] == 1.3 and cs.accessed_params == () and cs.defaulted_params == ()
    assert up.get("z_ratio", 8.1) == 8.1 and cs.defaulted_params == ("coupling.units[u1].params:z_ratio",)
    units[0]["params"]["ratio"] = 99.0                                     # the caller's dict is not shared
    assert up["ratio"] == 1.3 and cs.units[0]["role"] == "slack"
    with pytest.raises(TypeError):
        cs.units[0]["params"]["ratio"] = 2.0
    assert default_sink == {"case.carriers.coupling[u1].params:p_condensing_MW", "coupling.units[u1].params:z_ratio",
                            "case.carriers.coupling[u1].params:zeta"}


def test_default_sink_sees_defaults_on_objects_built_in_the_job(default_sink):
    """A ResolvedCase or CouplingSpec the candidate builds itself records its defaults on itself only; the
    driver's process-wide sink (api.case._install_default_sink) still sees them.  Without a sink nothing is kept."""
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    case = api.ResolvedCase(doc)
    other = case.derive(case_id="built_in_the_job")
    assert other.param("heat.pump_power", 1.0) == 1.0 and case.defaulted_params == ()
    cs = api.CouplingSpec([], None, None, {"coupling[u1].gain": 0.5})
    assert cs.params.get("coupling[u1].missing", 2.0) == 2.0 and cs.param("coupling[u1].k", 3.0) == 3.0
    assert default_sink == {"heat.pump_power", "coupling[u1].missing", "coupling[u1].k"}
    api.case._install_default_sink(None)
    assert api.ResolvedCase(doc).param("x", 0.0) == 0.0 and "x" not in default_sink


# ============================================================================================ round 5: SEC-3
def _sec3_objects():
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    return doc, api.SolveOpts(1e-10, 30, constants={"present": 1.0}, choices={"floor": 0.25}), api.ResolvedCase(doc)


def test_membership_and_caught_keyerror_fallbacks_are_recorded(default_sink):
    """SEC-3 (S9 harden round 5): the membership-test and caught-KeyError forms of a default return the candidate's
    value, so the API records the absent name exactly like opts.constant(n, d) / case.param(k, d): in the object's
    defaulted_params and in the driver's sink.  The verifier's four forms are the first two and the last two below
    (the copy forms reach the static rule, not the runtime record)."""
    _, opts, case = _sec3_objects()
    # REVIEW3-SEC r2 / VERIFY3-SEC v3: membership-guarded fallbacks
    assert (opts.constant("relaxation") if "relaxation" in opts.constants else 0.5) == 0.5
    assert (case.param("heat.pump_power") if case.has_param("heat.pump_power") else 0.37) == 0.37
    assert opts.defaulted_params == ("opts.constant:relaxation",) and case.defaulted_params == ("heat.pump_power",)
    assert default_sink == {"opts.constant:relaxation", "heat.pump_power"}
    # the other spellings of the same question
    _, opts, case = _sec3_objects()
    default_sink.clear()
    assert "min_alpha" not in opts.choices.keys() and "lam0" not in opts.constants
    assert ("lam0", 1.0) not in opts.constants.items()
    assert "heat.cp" not in case.param_keys and "heat.ta" not in case and case.get("heat.rho", 7.0) == 7.0
    with pytest.raises(KeyError):
        case["heat.mu"]
    assert opts.defaulted_params == ("opts.choice:min_alpha", "opts.constant:lam0")
    assert case.defaulted_params == ("heat.cp", "heat.mu", "heat.rho", "heat.ta")
    # caught KeyError / LookupError / Exception around reads without a default
    for read in (lambda: opts.constant("damping"), lambda: opts.choice("floor_action"),
                 lambda: opts.constants["beta"], lambda: case.param("heat.kappa")):
        try:
            read()
        except Exception:                                   # noqa: BLE001 - the fallback shape under test
            pass
    assert {"opts.constant:damping", "opts.choice:floor_action", "opts.constant:beta"} <= set(opts.defaulted_params)
    assert "heat.kappa" in case.defaulted_params
    assert {"opts.constant:damping", "opts.choice:floor_action", "opts.constant:beta", "heat.kappa"} <= default_sink
    # present names, document fields and the mapping protocol on present data record nothing
    _, opts, case = _sec3_objects()
    default_sink.clear()
    assert "present" in opts.constants and "floor" in opts.choices and opts.constant("present") == 1.0
    assert "electric.bus[3].p" in case.param_keys and case.has_param("electric.bus[3].p")
    assert "carriers" in case and "provenance" not in case and case.get("provenance") is None
    assert case.get("kind", "original") == "original" and sorted(opts.constants.items()) == [("present", 1.0)]
    assert opts == api.SolveOpts.from_json(opts._to_json()) and case._to_dict()["case_id"] == case.case_id
    assert opts.defaulted_params == () and case.defaulted_params == () and default_sink == set()


def test_copy_forms_are_invisible_to_the_runtime_record(default_sink):
    """The copy forms of SEC-3 cannot be recorded (the copies are plain dicts): this documents why the static rule
    S2 DEFAULT_FALLBACK (kit/static_scan.py, test_repro_kit) refuses them."""
    _, opts, case = _sec3_objects()
    assert dict(opts.constants).get("relaxation", 0.5) == 0.5
    assert opts._to_json()["constants"].get("relaxation", 0.5) == 0.5
    assert opts.defaulted_params == () and case.defaulted_params == () and default_sink == set()


def test_case_view_holds_no_parameter_records(default_sink):
    """S9 harden round 7 (SEC-1): the parameter records are not a field of the candidate-facing case view, so no
    plain copy of them exists for candidate code to search and substitute a default for an absent key without an API
    call seeing the question: case['params'] raises KeyError, case.get('params') gives the default, `'params' in
    case` is False, iteration, len(), dict(case), items() / values() and the coupling's case hold the other document
    fields only, and the public to_dict() is gone (the trusted _to_dict() / _param_records() and derive() keep them).
    The values stay readable through param(key) (recorded) and the keys through param_keys."""
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    doc["params"] = doc["params"] + [{"key": "coupling[u1].heat_to_power_ratio", "value": 1.3, "unit": "1",
                                      "ledger_id": "L099"}]
    case = api.ResolvedCase(doc)
    with pytest.raises(KeyError, match="case.param"):
        case["params"]
    assert case.get("params") is None and case.get("params", ()) == () and "params" not in case
    assert "params" not in list(case) and "params" not in dict(case) and len(case) == len(doc) - 1
    assert all(k != "params" for k, _ in case.items()) and len(list(case.values())) == len(doc) - 1
    assert not hasattr(case, "to_dict")
    with pytest.raises(ValueError, match="params"):
        api.ResolvedCase(dict(case))                                     # no record-carrying copy to rebuild from
    cs = api.CouplingSpec(doc["carriers"]["coupling"], None, None, case=case)
    assert cs.params["coupling[u1].heat_to_power_ratio"] == 1.3          # trusted: built from _param_records()
    with pytest.raises(KeyError):
        cs.case["params"]
    assert [p["key"] for p in case._param_records()] == [p["key"] for p in doc["params"]]
    assert case._to_dict()["params"] == doc["params"]
    d = case.derive(case_id="d1")
    assert d.param_keys == case.param_keys and "params" not in dict(d)
    assert case.accessed_params == () and case.defaulted_params == () and default_sink == set()
    # the reviewer's default substitution now has no record list to search; param() records the question
    assert case.param("heat.relaxation", 0.7) == 0.7 and case.defaulted_params == ("heat.relaxation",)
    assert default_sink == {"heat.relaxation"}


def test_coupling_membership_and_missing_reads_are_recorded(default_sink):
    """SEC-3 on CouplingSpec: `key in coupling.params`, coupling.params[key] and coupling.param(key) on an absent
    key, and `name in unit['params']` / unit['params'][name] on an absent name are recorded (the KeyError reads before
    raising); coupling.param on a key only job.coupling.params gives records nothing on the case (trusted _has)."""
    doc = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    case = api.ResolvedCase(doc)
    cs = api.CouplingSpec(doc["carriers"]["coupling"], None, None, {"coupling[u1].gain": 0.5}, case=case)
    assert cs.param("coupling[u1].gain") == 0.5 and "coupling[u1].gain" in cs.params
    assert cs.defaulted_params == () and case.defaulted_params == ()
    assert "coupling[u1].eta" not in cs.params
    with pytest.raises(KeyError):
        cs.params["coupling[u1].zeta"]
    with pytest.raises(KeyError):
        cs.param("coupling[u1].xi")
    up = cs.unit("u1")["params"]
    assert "ratio" in up and "p_condensing_MW" not in up
    with pytest.raises(KeyError):
        up["z_ratio"]
    assert cs.defaulted_params == ("coupling.units[u1].params:p_condensing_MW", "coupling.units[u1].params:z_ratio",
                                   "coupling[u1].eta", "coupling[u1].xi", "coupling[u1].zeta")
    assert case.defaulted_params == ("coupling[u1].xi",)                   # coupling.param records on the case too
    assert set(cs.defaulted_params) <= default_sink


def test_trusted_peeks_record_nothing(default_sink):
    """The trusted API reads optional names with api.case._peek / _has (Rule.params_from, Rule.solve's
    diverge_above, CouplingSpec.param): no record, so a library solve or a coupling read of a job param stays clean."""
    from paperflow.repro.api.case import _has, _peek
    _, opts, case = _sec3_objects()
    assert _peek(opts.constants, "present") == 1.0 and _peek(opts.choices, "nope", 3) == 3
    assert _has(opts.choices, "floor") and not _has(opts.constants, "nope") and _peek({"a": 1}, "a") == 1
    assert not case._has("heat.nope") and case._has("electric.bus[3].p")
    out = L.newton.solve(toy_problem(), toy_problem().x0("flat"), opts, api.Trace(), api.Linalg())
    assert out.converged
    assert opts.defaulted_params == () and case.defaulted_params == () and default_sink == set()


def test_param_keys_questions_are_recorded(default_sink):
    """SEC-3: case.param_keys is a tuple whose questions about an absent key record it (`in`, count() == 0, index()
    before its ValueError, and the same on a slice); iteration, len(), indexing and equality with a tuple record
    nothing."""
    _, _, case = _sec3_objects()
    keys = case.param_keys
    assert keys == ("electric.bus[3].p", "electric.bus[2].vm") and len(keys) == 2 and keys[0] == "electric.bus[3].p"
    assert list(keys) == ["electric.bus[3].p", "electric.bus[2].vm"] and keys.count("electric.bus[3].p") == 1
    assert keys.index("electric.bus[2].vm") == 1 and case.defaulted_params == ()
    assert keys.count("heat.a") == 0 and "heat.b" not in keys[:]
    with pytest.raises(ValueError):
        keys.index("heat.c")
    assert case.defaulted_params == ("heat.a", "heat.b", "heat.c") and default_sink == {"heat.a", "heat.b", "heat.c"}
