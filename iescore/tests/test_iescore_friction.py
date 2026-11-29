"""Opt-in heat/cold friction laws (S6): Darcy factors against independent closed forms, the declared
laminar/transition rule, the outer Picard loop (synthetic networks, both solvers) and the Honglin D1 regression
(private data: read only through $IESCORE_D1_DIR or cases/reference/honglin_d1/, skipped when absent)."""
import dataclasses
import json
import math
import os

import numpy as np
import pytest
from scipy.optimize import brentq
from scipy.special import lambertw

from iescore import friction as F
from iescore.thermal import (DecoupledNewtonSolver, ThermalNet, ThermalOptions, check_result, solve_thermal,
                             thermal_residuals)
from iescore_s6_nets import grid, load_d1, ring, ring_with_dead_end

NU_WATER = 2.94e-7          # m2/s, water near 120 degC (synthetic tests only)
TIGHT = ThermalOptions(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400)
# Tests that compute a registered S6 gate (cases/s6/policy_v1.yaml, carried in policy_v2: same reference, run setting
# and bound) run only on request: each such run is a gate execution that rule R5 logs in the S6 result manifest
# (SO-7), so an ordinary test run must not evaluate the gate unlogged.
S6_GATE_ENV = "AI4R_S6_GATE_RUN"


def s6_gate(*gate_ids):
    return pytest.mark.skipif(os.environ.get(S6_GATE_ENV) != "1", reason=(
        f"executes registered S6 gate(s) {', '.join(gate_ids)} (the policy in force, cases/s6/policy_v<N>.yaml): a "
        f"gate execution that rule R5 logs in the S6 result manifest (SO-7); set {S6_GATE_ENV}=1 for a logged run"))


def K_by_hand(net, m):
    """Pipe resistances K(Re(m)) recomputed independently of iescore.friction / ThermalNet.K_at: Re = v D / nu from
    the mean velocity, Colebrook-White by a bracketing root finder on the implicit equation (Swamee-Jain by its
    closed form), the declared laminar/transition rule with the Re floor 1, Darcy-Weisbach times (1 + alpha)."""
    D = np.asarray(net.D_mm, float) / 1000.0
    rough = np.broadcast_to(np.asarray(net.rough_mm, float), D.shape)
    out = np.empty(D.size)
    for k in range(D.size):
        v = abs(float(m[k])) / (net.rho * math.pi * D[k] ** 2 / 4.0)
        Re = max(v * D[k] / net.nu, 1.0)
        rel = float(rough[k]) / float(net.D_mm[k])

        def turb(re):
            if net.friction == "swamee_jain":
                return 0.25 / math.log10(rel / 3.7 + 5.74 / re ** 0.9) ** 2
            x = brentq(lambda xx: xx + 2.0 * math.log10(rel / 3.7 + 2.51 * xx / re), 0.5, 50.0, xtol=1e-15,
                       rtol=4 * np.finfo(float).eps)
            return 1.0 / x ** 2

        if Re <= 2300.0:
            f = 64.0 / Re
        elif Re >= 4000.0:
            f = turb(Re)
        else:
            f = 64.0 / 2300.0 + (Re - 2300.0) / 1700.0 * (turb(4000.0) - 64.0 / 2300.0)
        out[k] = (1.0 + net.alpha) * 8.0 * f * net.L_m[k] / (math.pi ** 2 * net.rho * D[k] ** 5)
    return out


# ------------------------------------------------------------------------------------------- Darcy factors
def colebrook_lambertw(Re, rel):
    """Exact Colebrook-White through the Lambert W function (independent closed form):
    x = 1/sqrt(f) = c W(exp(a/(b c)) / (b c)) - a/b,  a = rel/3.7, b = 2.51/Re, c = 2/ln 10."""
    a, b, c = rel / 3.7, 2.51 / Re, 2.0 / math.log(10.0)
    x = c * lambertw(math.exp(a / (b * c)) / (b * c)).real - a / b
    return 1.0 / x ** 2


@pytest.mark.parametrize("Re", [4e3, 1e4, 1e5, 1e6, 1e7, 1e8])
def test_colebrook_smooth_pipe_equals_lambert_w_closed_form(Re):
    assert F.colebrook(Re, 0.0) == pytest.approx(colebrook_lambertw(Re, 0.0), rel=1e-13)


@pytest.mark.parametrize("Re,rel", [(4e3, 1e-3), (2e4, 1e-3), (1e5, 1e-4), (1e5, 1e-3), (1e6, 1e-5), (5e5, 1e-4)])
def test_colebrook_rough_pipe_equals_lambert_w_closed_form(Re, rel):
    # moderate rel*Re keeps exp(a/(b c)) finite and the cancellation in c W - a/b small
    assert F.colebrook(Re, rel) == pytest.approx(colebrook_lambertw(Re, rel), rel=1e-12)


def test_colebrook_is_solved_to_machine_precision_on_a_wide_grid():
    Re = np.logspace(np.log10(4000.0), 8.5, 60)
    for rel in (0.0, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2, 5e-2):
        f = F.colebrook(Re, rel)
        x = 1.0 / np.sqrt(f)
        resid = x + 2.0 * np.log10(rel / 3.7 + 2.51 / (Re * np.sqrt(f)))
        assert np.max(np.abs(resid) / x) <= 8 * np.finfo(float).eps, rel
        for k in (0, 17, 41, 59):                       # an independent bracketing root finder on the same equation
            g = lambda xx: xx + 2.0 * math.log10(rel / 3.7 + 2.51 * xx / Re[k])   # noqa: E731
            xb = brentq(g, 0.5, 50.0, xtol=1e-15, rtol=4 * np.finfo(float).eps)
            assert x[k] == pytest.approx(xb, rel=1e-14)


@pytest.mark.parametrize("Re,rel,f_moody", [(1e5, 0.0, 0.0180), (1e6, 0.0, 0.0116), (1e7, 0.0, 0.0081),
                                            (1e5, 1e-4, 0.0185), (1e6, 1e-4, 0.0134), (1e8, 1e-4, 0.0120),
                                            (1e6, 1e-3, 0.0199), (1e8, 1e-2, 0.0379)])
def test_colebrook_matches_rounded_moody_chart_values(Re, rel, f_moody):
    """Colebrook / Moody-chart table values printed to 1e-4 (half a unit of the last digit; a sanity check of
    units and constants -- the closed-form checks above are the precision tests).  At Re = 1e8 the rough pipes
    are in the fully rough limit 1/sqrt(f) = -2 log10(rel/3.7)."""
    assert abs(F.colebrook(Re, rel) - f_moody) <= 0.5e-4 + 1e-12


def test_swamee_jain_closed_form_and_accuracy_band():
    for Re, rel in ((5e3, 1e-6), (1e5, 1e-4), (1e6, 1e-3), (1e8, 1e-2)):
        hand = 0.25 / math.log10(rel / 3.7 + 5.74 / Re ** 0.9) ** 2
        assert F.swamee_jain(Re, rel) == pytest.approx(hand, rel=1e-15)
    Re = np.logspace(np.log10(5e3), 8, 40)
    for rel in (1e-6, 1e-5, 1e-4, 1e-3, 1e-2):
        dev = np.abs(F.swamee_jain(Re, rel) / F.colebrook(Re, rel) - 1.0)
        assert np.max(dev) < 0.03, (rel, np.max(dev))     # stated accuracy of the explicit formula


@pytest.mark.parametrize("law", ["colebrook", "swamee_jain"])
def test_laminar_transition_rule_is_the_declared_continuous_rule(law):
    rel = 2e-3
    turb4000 = {"colebrook": F.colebrook, "swamee_jain": F.swamee_jain}[law](4000.0, rel)
    f = lambda re: float(F.darcy(re, rel, law))            # noqa: E731
    assert f(1000.0) == 64.0 / 1000.0 and f(2300.0) == 64.0 / 2300.0
    assert f(4000.0) == turb4000
    assert f(3150.0) == pytest.approx(0.5 * (64.0 / 2300.0 + turb4000), rel=1e-15)
    for edge, side in ((2300.0, 1e-9), (4000.0, -1e-9)):    # continuous at both ends
        assert abs(f(edge + side * edge) - f(edge)) < 1e-9
    assert f(0.0) == f(0.3) == f(1.0) == 64.0                # Re floor: finite factor as m -> 0
    assert f(5e4) == {"colebrook": F.colebrook, "swamee_jain": F.swamee_jain}[law](5e4, rel)


def test_reynolds_number_definition():
    m, D, rho, nu = 12.5, 0.2, 958.4, NU_WATER
    v = m / (rho * math.pi * D ** 2 / 4.0)
    assert F.reynolds(m, D, rho, nu) == pytest.approx(v * D / nu, rel=1e-14)
    assert F.reynolds(-m, D, rho, nu) == F.reynolds(m, D, rho, nu)


# ------------------------------------------------------------------------------------------- ThermalNet fields
def test_new_fields_are_validated():
    with pytest.raises(ValueError, match="nu"):
        ring(friction="colebrook")
    with pytest.raises(ValueError, match="K_fixed"):
        ring(friction="fixed_K")
    with pytest.raises(ValueError, match="only with friction='fixed_K'"):
        ring(K_fixed=np.ones(6))
    with pytest.raises(ValueError):
        ring(friction="altshul")
    with pytest.raises(ValueError):
        ring(slack_mode="reheat")
    with pytest.raises(ValueError):
        ring(friction="fixed_K", K_fixed=np.ones(5))
    # one network temperature each: per-node / per-pipe values are refused clearly (S6b), not a broadcast error later
    for name in ("Ts_set", "To", "Ta", "sink_slack_Tr"):
        with pytest.raises(ValueError, match=rf"ThermalNet\.{name} must be a scalar"):
            ring(**{name: np.full(6, 50.0)})
    ok = ring(Ts_set=np.float64(120.0), Ta=np.array(-5.0), sink_slack_Tr=65.0)           # 0-d values pass unchanged
    assert ok.Ts_set == 120.0 and np.ndim(ok.Ta) == 0


def test_flow_dependent_law_has_no_flow_free_K_and_solvers_refuse_it():
    net = ring(friction="colebrook", nu=NU_WATER)
    with pytest.raises(ValueError, match="depends on the flows"):
        net.K()
    with pytest.raises(ValueError, match="depends on the flows"):
        DecoupledNewtonSolver().solve(net, ThermalOptions())
    m = np.full(6, 5.0)
    D = net.D_mm / 1000.0
    f = F.darcy(F.reynolds(m, D, net.rho, NU_WATER), net.rough_mm / net.D_mm, "colebrook")
    assert np.array_equal(net.K_at(m), (1.0 + net.alpha) * 8.0 * f * net.L_m / (np.pi ** 2 * net.rho * D ** 5))


def test_fixed_K_is_used_as_given_and_alpha_is_not_applied():
    a = ring()
    b = ring(friction="fixed_K", K_fixed=a.K(), alpha=0.9)          # alpha must not touch a given K
    assert np.array_equal(b.K(), a.K()) and np.array_equal(b.K_at(np.ones(6)), a.K())
    ra, rb = solve_thermal(a), solve_thermal(b)
    for k in ("m", "p", "Ts", "Tr", "q"):
        assert np.array_equal(getattr(ra, k), getattr(rb, k), equal_nan=True), k
    assert "friction" not in rb.flags and rb.friction_state == {}


# ------------------------------------------------------------------------------------------- Picard loop
@pytest.mark.parametrize("law", ["colebrook", "swamee_jain"])
@pytest.mark.parametrize("kw", [dict(load_return="mix"), dict(load_return="fixed", mass_factor=3.6 * 0.278),
                                dict(load_return="mix", mode="cool", Ts_set=7.0, To=12.0, rho=1000.0,
                                     phi=[0, 0, 0.4, 0.3, 0, 0.2])])
def test_picard_ring_converges_to_the_exact_law(law, kw):
    net = ring(friction=law, nu=NU_WATER, **kw)
    r = solve_thermal(net)
    fr = r.flags["friction"]
    assert r.converged and fr["converged"] and fr["law"] == law, r.message
    assert 2 <= fr["iterations"] <= 25 and fr["K_change_last"] <= 1e-13
    assert r.ladder["friction_picard"]["converged"] is True
    c = check_result(net, r, 1e-9, 1e-12, 1e-9)                # law checked with K_at(m) at the state's flows
    assert c["ok"], c
    # the K reported at the state, against an independent recomputation (brentq Colebrook, Re from the velocity)
    K_hand = K_by_hand(net, r.m)
    np.testing.assert_allclose(r.friction_state["K_at_state"], K_hand, rtol=1e-12, atol=0)
    # the stop rule in the law scale, recomputed with the independent K: the state satisfies the exact law
    m2 = r.m ** 2
    assert np.max(np.abs(K_hand - r.friction_state["K_used"]) * m2) / np.max(K_hand * m2) <= 2e-13
    # independent loop equation with the Re-dependent K(m) for the converged withdrawals
    q = r.q

    def loop(x):
        m12 = (q[2] + q[3] + q[4] + q[5]) - x
        m = np.array([0.0, m12, m12 - q[2], m12 - q[2] - q[3], x, 0.0])
        K = net.K_at(m)
        return K[1] * m[1] * abs(m[1]) + K[2] * m[2] * abs(m[2]) + K[3] * m[3] * abs(m[3]) - K[4] * x * abs(x)

    x = brentq(loop, 1e-6, abs(q[2] + q[3] + q[4] + q[5]) - 1e-6, xtol=1e-15)
    assert r.m[4] == pytest.approx(x, abs=1e-10)


def test_picard_changes_the_flows_against_the_default_law():
    a = solve_thermal(ring(alpha=0.0))
    b = solve_thermal(ring(alpha=0.0, friction="colebrook", nu=NU_WATER))
    assert a.converged and b.converged
    assert np.max(np.abs(a.m - b.m)) > 1e-3                     # the law matters (a real negative control)


def test_picard_laminar_and_transition_regimes_converge():
    """Laminar (K ~ 1/|m|: the Picard map contracts by about 1/2 per iteration on a loop) and a state with laminar,
    transitional and turbulent pipes at once (the continuous linear rule between 2300 and 4000)."""
    for nu, regime in ((2e-3, "laminar"), (1.5e-6, "mixed")):
        net = ring(friction="colebrook", nu=nu, phi=[0, 0, 0.12, 0.09, 0, 0.07])
        r = solve_thermal(net)
        Re = r.friction_state["Re"][r.pipe_active]
        assert r.converged and r.flags["friction"]["converged"], (regime, r.message)
        assert r.flags["friction"]["iterations"] <= 60
        if regime == "laminar":
            assert np.all(Re <= F.RE_LAMINAR)
        else:
            assert np.any(Re <= F.RE_LAMINAR) and np.any(Re >= F.RE_TURBULENT)
            assert np.sum((Re > F.RE_LAMINAR) & (Re < F.RE_TURBULENT)) >= 2
        assert check_result(net, r, 1e-9, 1e-11, 1e-9)["ok"]


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_picard_meshed_grid_with_two_sources_and_reversals(seed):
    net = grid(4, seed=seed, friction="colebrook", nu=NU_WATER, load_return="mix")
    r = solve_thermal(net)
    assert r.converged and r.flags["friction"]["converged"], r.message
    assert r.flags["reversed_pipes"], "the grid is meant to reverse pipes"
    assert check_result(net, r, 1e-9, 1e-11, 1e-9)["ok"]


def test_picard_non_convergence_and_inner_failure_are_reported_not_silent():
    net = ring(friction="colebrook", nu=NU_WATER)
    r = solve_thermal(net, ThermalOptions(friction_max_iter=2))
    assert r.converged is False and r.flags["friction"]["converged"] is False
    assert "did not converge" in r.message and r.flags["friction"]["iterations"] == 2
    r = solve_thermal(net, ThermalOptions(max_outer=1), fallback=False)
    assert r.converged is False and r.message.startswith("friction Picard iteration 1: the inner 'decoupled' solve failed")


def test_picard_warm_start_and_result_bookkeeping():
    net = ring(friction="colebrook", nu=NU_WATER)
    cold = solve_thermal(net)
    warm = solve_thermal(net, warm={"m": cold.m, "p": cold.p, "Ts": cold.Ts, "Tr": cold.Tr})
    assert warm.converged and warm.flags["friction"]["iterations"] <= 2
    assert np.max(np.abs(warm.m - cold.m)) < 1e-10
    assert cold.outer_iterations >= cold.flags["friction"]["iterations"]    # totals over the Picard iterations


@pytest.mark.parametrize("law", ["colebrook", "swamee_jain"])
def test_picard_zero_length_pipe_is_well_posed(law):
    """A zero-length connector (K = 0 under every law; valid under the default law and in the v1 loader) must not
    give a 0/0 stop test: the loop converges and agrees with a 1e-6 m pipe (review P1: was 100 iterations, inf)."""
    L0, L6 = [0.0, 500, 400, 600, 700, 200], [1e-6, 500, 400, 600, 700, 200]
    a = solve_thermal(ring(L_m=L0))
    b = solve_thermal(ring(L_m=L0, friction=law, nu=NU_WATER))
    c = solve_thermal(ring(L_m=L6, friction=law, nu=NU_WATER))
    fr = b.flags["friction"]
    assert a.converged and b.converged and fr["converged"], b.message
    assert fr["iterations"] <= 25 and np.isfinite(fr["K_change_last"]) and fr["K_change_last"] <= 1e-13
    assert b.friction_state["K_at_state"][0] == 0.0 and b.friction_state["K_used"][0] == 0.0
    assert check_result(ring(L_m=L0, friction=law, nu=NU_WATER), b, 1e-9, 1e-12, 1e-9)["ok"]
    assert np.max(np.abs(b.m - c.m)) < 1e-8                   # continuous in L (the 1e-6 m pipe has a tiny K)


def test_picard_warm_start_with_nan_on_pruned_pipes():
    """HeatFlowSolver protocol: warm entries 'may be NaN where undefined'.  A warm start with NaN m on the pipe MH1
    prunes is accepted exactly as by the default law (review P2: was a ValueError from with_fixed_K)."""
    for kw in ({}, {"friction": "colebrook", "nu": NU_WATER}):
        net = ring_with_dead_end(**kw)
        cold = solve_thermal(net)
        assert cold.converged and not cold.pipe_active[6]
        m = cold.m.copy()
        m[~cold.pipe_active] = np.nan
        w = solve_thermal(net, warm={"m": m, "p": cold.p, "Ts": cold.Ts, "Tr": cold.Tr})
        assert w.converged, (kw, w.message)
        assert np.max(np.abs(w.m - cold.m)) < 1e-10 and w.m[6] == 0.0
        if kw:
            assert w.flags["friction"]["iterations"] <= 2
            # NaN on an ACTIVE pipe: the warm flows are not used for K_1 (cold K_1), the solve still converges
            m_bad = cold.m.copy()
            m_bad[1] = np.nan
            assert solve_thermal(net, warm={"m": m_bad, "Ts": cold.Ts, "Tr": cold.Tr}).converged


def _fail_first_requested_attempt(monkeypatch):
    """Synthetic trigger: the very first decoupled attempt (Picard iteration 1, requested strategy) 'fails'."""
    orig = DecoupledNewtonSolver.solve
    calls = {"n": 0}

    def flaky(self, net, opts=None, warm=None):
        calls["n"] += 1
        r = orig(self, net, opts, warm)
        if calls["n"] == 1:
            r.converged, r.message = False, "synthetic failure of the requested strategy"
        return r
    monkeypatch.setattr(DecoupledNewtonSolver, "solve", flaky)


def test_picard_keeps_the_ladder_records_of_every_iteration(monkeypatch):
    """Ladder use in an EARLIER Picard iteration reaches res.ladder and flags['outer_fallback'] (review: the last
    inner record alone said 'not used')."""
    _fail_first_requested_attempt(monkeypatch)
    r = solve_thermal(ring(friction="colebrook", nu=NU_WATER))
    lad, fr = r.ladder, r.flags["friction"]
    assert r.converged and fr["converged"] and fr["inner_ladder_used_in_iterations"] == [1] and fr["iterations"] >= 2
    assert lad["used"] is True and lad["level"] == 1 and lad["strategy"] == "anderson=4, relax=0.5"
    assert lad["picard_inner"][0] == {"iteration": 1, "used": True, "level": 1, "strategy": "anderson=4, relax=0.5",
                                      "n_attempts": 2}
    assert not any(x["used"] for x in lad["picard_inner"][1:]) and len(lad["picard_inner"]) == fr["iterations"]
    assert lad["n_attempts"] == fr["iterations"] + 1 == len(lad["attempts"])
    assert [(a["picard_iteration"], a["picard_attempt"], a["converged"]) for a in lad["attempts"][:3]] == \
        [(1, 0, False), (1, 1, True), (2, 0, True)]
    assert lad["outer_iterations_total"] == sum(a["outer_iterations"] for a in lad["attempts"])
    assert lad["friction_picard"]["ladder_used_in_iterations"] == [1]
    assert "friction Picard: inner ladder used in iteration(s) [1]: iteration 1: level 1" in r.flags["outer_fallback"]


def test_picard_ladder_use_reaches_the_system_records(monkeypatch):
    from iescore.jsoncase import load_json
    from iescore.sweep import fallback_columns
    from iescore.system import solve_system
    from iescore_testkit import EXAMPLES
    case = load_json(EXAMPLES / "toy_3carrier.json")
    case.heat = dataclasses.replace(case.heat, friction="colebrook", nu=NU_WATER)
    case.cold = None                                            # the heat solve is the first decoupled call
    _fail_first_requested_attempt(monkeypatch)
    res = solve_system(case, "corrected")
    fb = res.thermal_fallback["heat"]
    assert res.converged and fb["used"] and fb["level"] == 1 and fb["n_solves"] == 1
    assert fb["first_attempt_converged"] is False and fb["n_first_attempt_failed"] == 1
    assert fb["first_attempt_message"] == "synthetic failure of the requested strategy"
    assert res.flags["thermal_fallback_used"] == {"heat": 1}
    assert res.flags["heat_outer_fallback"].startswith("friction Picard: inner ladder used in iteration(s) [1]")
    col = fallback_columns(res)
    assert col["h_fallback_used"] and col["h_fallback_level"] == 1


def test_picard_without_ladder_use_reports_level_zero_and_first_attempts_of_every_iteration():
    r = solve_thermal(ring(friction="colebrook", nu=NU_WATER))
    lad = r.ladder
    assert lad["used"] is False and lad["level"] == 0 and "outer_fallback" not in r.flags
    assert all(a["picard_attempt"] == 0 and a["converged"] for a in lad["attempts"])
    from iescore.system import _fallback_record
    rec = _fallback_record([lad])
    assert rec["first_attempt_converged"] and rec["n_first_attempt_failed"] == 0 and rec["n_solves"] == 1
    assert rec["first_attempt_outer_iterations"] == r.outer_iterations


def test_picard_with_the_unified_solver_agrees_with_decoupled():
    for net in (ring(friction="colebrook", nu=NU_WATER, load_return="mix"),
                ring(friction="swamee_jain", nu=NU_WATER, load_return="fixed", mass_factor=3.6 * 0.278),
                grid(4, seed=1, friction="colebrook", nu=NU_WATER, load_return="mix")):
        a = solve_thermal(net, TIGHT)
        b = solve_thermal(net, solver="unified")
        assert a.converged and b.converged and b.solver == "unified", b.message
        assert b.flags["friction"]["inner_solver"] == "unified"
        assert np.max(np.abs(a.m - b.m)) <= 1e-9
        assert np.nanmax(np.abs(a.Ts - b.Ts)) <= 1e-9 and np.nanmax(np.abs(a.Tr - b.Tr)) <= 1e-9
        assert abs(a.slack_exact - b.slack_exact) <= 1e-9


# ------------------------------------------------------------------------------------------- Honglin D1 (private)
@pytest.fixture(scope="module")
def d1():
    ref, why = load_d1()
    if ref is None:
        pytest.skip(why)
    ref["net"] = dataclasses.replace(ref["native"], friction="colebrook", nu=ref["nu"])
    return ref


def _d1_diff(d1, r):
    return {"m": float(np.max(np.abs(r.m - d1["m"]))), "Ts": float(np.max(np.abs(r.Ts - d1["Ts"]))),
            "Tr": float(np.max(np.abs(r.Tr - d1["Tr"]))), "P": abs(r.slack_exact - d1["P"])}


@s6_gate("D1-A-M2", "D1-A-M3")
@pytest.mark.parametrize("solver,opts", [("decoupled", TIGHT), ("unified", ThermalOptions())], ids=["M2_tight", "M3"])
def test_d1_colebrook_reproduces_the_polished_root(d1, solver, opts):
    r = solve_thermal(d1["net"], opts, solver=solver)
    assert r.converged and r.flags["friction"]["converged"], r.message
    dd = _d1_diff(d1, r)
    assert dd["m"] <= 1e-9 and dd["Ts"] <= 1e-9 and dd["Tr"] <= 1e-9 and dd["P"] <= 1e-9, dd
    assert check_result(d1["net"], r, 1e-9, 1e-11, 1e-9)["ok"]


@s6_gate("D1-NEG")
def test_d1_native_law_negative_control(d1):
    r = solve_thermal(d1["native"], TIGHT)
    assert r.converged
    assert 0.01 < _d1_diff(d1, r)["m"] < 0.1                    # about 0.036 kg/s: the law matters


# exact mass factor; load_return 'any': every D1 load is a leaf, so Tr = To at the loads under both conventions
# (recheck B2: fixed vs mix max|dm| 0.0 kg/s, |dTr| <= 3.7e-13 K); null sink-slack Tr (the slack is a source)
D1_REQUIREMENTS = {"thermal_mass_factor": 1.0, "load_return": "any", "sink_slack_Tr_C": None}


@s6_gate("D1-A-M2")
def test_d1_through_a_version2_case_with_expected_answers(d1):
    """In memory only (nothing written): the D1 network as an 'external-benchmark' version-2 case with its reference
    as 'expected' and the profile conventions of that reference stated in meta.profile_requirements.  The default
    profile 'legacy' (0.278 factor) is refused (review P4: it silently gave 2.5e-3 kg/s); 'corrected' and legacy with
    the exact factor both satisfy the block and reproduce the reference; compare_expected records the profile and
    flags a contradicting one."""
    from iescore.jsoncase_v2 import case_from_dict_v2, case_to_dict_v2, compare_expected
    from iescore.profiles import ProfileRequirementError, get_profile
    from iescore.system import MultiEnergyCase, SolveOptions, solve_system
    net = d1["net"]
    exp = {"source": "Honglin D1 polished root (private)", "evidence": "our-run-of-other-code", "quantities":
           [{"carrier": "heat", "quantity": "m", "id": net.pipe_labels[k], "value": float(d1["m"][k]), "unit": "kg/s"}
            for k in range(net.m)]
           + [{"carrier": "heat", "quantity": q, "id": net.node_labels[i], "value": float(d1[q][i]), "unit": "degC"}
              for q in ("Ts", "Tr") for i in range(net.n)]
           + [{"carrier": "heat", "quantity": "slack_exact", "id": net.node_labels[net.slack], "value": d1["P"], "unit": "MW"}]}
    meta = {"status": "external-benchmark", "profile_requirements": dict(D1_REQUIREMENTS)}
    doc = case_to_dict_v2(MultiEnergyCase(name="d1-heat", heat=net, meta=meta), expected=exp)
    case = case_from_dict_v2(json.loads(json.dumps(doc)))
    assert case.heat.friction == "colebrook" and case.heat.nu == net.nu
    assert case.meta["profile_requirements"] == D1_REQUIREMENTS
    with pytest.raises(ProfileRequirementError, match="contradicts meta.profile_requirements: thermal_mass_factor"):
        solve_system(case, "legacy", SolveOptions(thermal=TIGHT))             # mass factor 1.0008
    for prof in (get_profile("corrected"), get_profile("legacy").with_(thermal_mass_factor=1.0)):
        res = solve_system(case, prof, SolveOptions(thermal=TIGHT))
        cmp = compare_expected(res)
        assert cmp["n_compared"] == cmp["n"] and not cmp["unsupported"]
        assert max(cmp["max_abs"].values()) <= 1e-9, (prof.name, cmp["max_abs"])
        assert cmp["profile"] == prof.to_dict() and cmp["profile_requirements"] == D1_REQUIREMENTS
        assert cmp["profile_mismatch"] == []
    assert res.heat_net.load_return == "fixed"                             # the last solve: Tr = To at the loads,
    assert "fixed_return_at_nonleaf_load" not in res.heat.flags            # and no load is a non-leaf ('any' holds)
    flagged = solve_system(case, "legacy", SolveOptions(thermal=TIGHT, profile_requirements="flag"))
    c2 = compare_expected(flagged)
    assert flagged.flags["profile_mismatch"] and c2["profile_mismatch"] and c2["within_tol"] is False
    assert c2["profile"]["name"] == "legacy" and max(c2["max_abs"].values()) > 1e-4     # the legacy factor matters


def test_d1_helper_skips_only_when_the_data_are_not_provided(tmp_path, monkeypatch):
    import iescore_s6_nets as S
    monkeypatch.setenv(S.D1_ENV, str(tmp_path))
    with pytest.raises(RuntimeError, match="holds no D1 data"):           # an explicit location without data
        S.load_d1()
    (tmp_path / S.D1_BENCH).write_text(json.dumps({"format": "ai4r-s6-benchmark-case", "format_version": 2}),
                                       encoding="utf-8")
    with pytest.raises(RuntimeError, match="present but is not a usable D1 benchmark"):   # present, unparsable
        S.load_d1()
    (tmp_path / S.D1_BENCH).unlink()
    (tmp_path / S.D1_CASE).write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="incomplete D1 scouting export pair"):
        S.load_d1()
    monkeypatch.delenv(S.D1_ENV)
    monkeypatch.setattr(S, "REPO", tmp_path / "public-tree")              # no data in the tree: the only skip
    ref, why = S.load_d1()
    assert ref is None and "not available" in why


def test_cli_workspace_and_evaluate_refuse_an_opt_in_model_before_writing(tmp_path, capsys):
    from iescore.cli import main
    from iescore.jsoncase import dump_json, load_json
    from iescore_testkit import EXAMPLES
    case = load_json(EXAMPLES / "toy_3carrier.json")
    case.heat = dataclasses.replace(case.heat, friction="colebrook", nu=NU_WATER)
    path = dump_json(case, tmp_path / "toy_colebrook.v2.json", version=2)
    for flag in ("--workspace", "--evaluate"):
        out = tmp_path / f"out{flag}"
        assert main(["run", "--case", str(path), "--profile", "corrected", flag, "--out", str(out)]) == 2
        err = capsys.readouterr().err.strip().splitlines()
        assert len(err) == 1 and err[0].startswith(f"iescore run: refused: {flag}: the legacy workspace holds only "
                                                   "the Demo model; the heat network uses friction='colebrook'"), err
        assert not out.exists()                                  # nothing written, not even the directory
    assert main(["run", "--case", str(path), "--profile", "corrected", "--out", str(tmp_path / "plain")]) == 0


def test_system_solve_records_the_law_and_the_legacy_workspace_refuses_it(tmp_path):
    from iescore import evaladapter
    from iescore.jsoncase import load_json
    from iescore.results import summary, write_long_csv
    from iescore.system import solve_system
    from iescore_testkit import EXAMPLES
    case = load_json(EXAMPLES / "toy_3carrier.json")
    case.heat = dataclasses.replace(case.heat, friction="colebrook", nu=NU_WATER)
    res = solve_system(case, "corrected")
    assert res.converged and res.flags["heat_friction"]["converged"] and "cold_friction" not in res.flags
    s = summary(res)
    assert s["thermal_model"]["heat"]["friction"] == "colebrook" and "cold" not in s["thermal_model"]
    assert "thermal_solver" not in s
    rows = write_long_csv(res, tmp_path / "r.csv").read_text(encoding="utf-8").splitlines()
    assert any(r.startswith("heat,") and ",darcy_f," in r for r in rows)
    assert not any(r.startswith("cold,") and ",darcy_f," in r for r in rows)
    with pytest.raises(ValueError, match="legacy workspace holds only the Demo model"):
        evaladapter.to_legacy_workspace(res)
