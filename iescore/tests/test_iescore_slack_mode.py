"""Opt-in slack supply convention (S6): slack_mode 'pin' (default, legacy: Ts = Ts_set at the slack even when supply
water flows into it) versus 'mix' (the slack's own injection at Ts_set mixes with the supply inflows, the
SolUtil / TESPy convention).  Hand-derived values on a three-node line, consistency of the decoupled solver with
thermal_residuals / check_result, and the IES134 abc1 effect (slack N1 receives supply water from N104)."""
import math

import numpy as np
import pytest
from scipy.optimize import brentq

from iescore.thermal import ThermalNet, ThermalOptions, check_result, solve_thermal, thermal_residuals
from iescore_s6_nets import grid, ring
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)

TIGHT = ThermalOptions(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400)
# line: source 2 --p0--> slack 0 --p1--> load 1 (all the source's water flows into the slack)
L0, D0, U0, L1, D1, U1 = 400.0, 150.0, 0.15, 600.0, 200.0, 0.12
PHI1, PHI2 = 1.5, -0.5
TS, TO, TA, CP = 120.0, 70.0, -5.0, 4.186


def line(slack_mode):
    return ThermalNet(fn=[2, 0], tn=[0, 1], L_m=[L0, L1], D_mm=[D0, D1], U=[U0, U1], slack=0, phi=[0.0, PHI1, PHI2],
                      Ts_set=TS, To=TO, Ta=TA, cp=CP, load_return="fixed", slack_mode=slack_mode)


def hand_line(slack_mode):
    """The line solved by hand (theta = T - Ta; exact exponential factor):
         return:  th_r0 = th_o fai1 (slack: return inflow from the load only),  th_r2 = th_r0 fai0
         source:  m0 cp (th_set - th_r2) = -phi2,  supply at the source pinned at th_set (no supply inflow)
         slack:   'pin' th_0 = th_set;  'mix' m1 th_0 = m0 fai0 th_set + (m1 - m0) th_set
         load:    th_1 = th_0 fai1,  m1 cp (th_1 - th_o) = phi1
    two nested scalar root finds (brentq)."""
    d0 = U0 * math.pi * D0 / 1000 * L0 / (CP * 1000)
    d1 = U1 * math.pi * D1 / 1000 * L1 / (CP * 1000)
    th_s, th_o = TS - TA, TO - TA

    def inner(m1):
        th_r0 = th_o * math.exp(-d1 / m1)
        m0 = brentq(lambda m0: m0 * CP * (th_s - th_r0 * math.exp(-d0 / m0)) + PHI2 * 1e3, 1e-3, 1e3, xtol=1e-15)
        f0 = math.exp(-d0 / m0)
        th_0 = th_s if slack_mode == "pin" else (m0 * f0 * th_s + (m1 - m0) * th_s) / m1
        return th_r0, m0, f0, th_0

    def outer(m1):
        th_r0, m0, f0, th_0 = inner(m1)
        return m1 * CP * (th_0 * math.exp(-d1 / m1) - th_o) - PHI1 * 1e3

    m1 = brentq(outer, 1.0, 1e3, xtol=1e-15)
    th_r0, m0, f0, th_0 = inner(m1)
    inj = m1 - m0
    sup_out = m1 * (th_0 if slack_mode == "mix" else th_s)
    exact = CP * (sup_out - m0 * f0 * th_s - inj * th_r0) / 1e3
    nodal = CP * inj * (th_s - th_r0) / 1e3
    return {"m0": m0, "m1": m1, "Ts0": th_0 + TA, "Ts1": th_0 * math.exp(-d1 / m1) + TA, "Tr0": th_r0 + TA,
            "Tr2": th_r0 * f0 + TA, "exact": exact, "nodal": nodal}


@pytest.mark.parametrize("mode", ["pin", "mix"])
def test_line_with_supply_inflow_at_the_slack_matches_the_hand_derivation(mode):
    h = hand_line(mode)
    net = line(mode)
    r = solve_thermal(net, TIGHT)
    assert r.converged, r.message
    assert r.m[0] == pytest.approx(h["m0"], abs=1e-10) and r.m[1] == pytest.approx(h["m1"], abs=1e-10)
    assert r.Ts[0] == pytest.approx(h["Ts0"], abs=1e-10) and r.Ts[1] == pytest.approx(h["Ts1"], abs=1e-10)
    assert r.Tr[0] == pytest.approx(h["Tr0"], abs=1e-10) and r.Tr[2] == pytest.approx(h["Tr2"], abs=1e-10)
    assert r.slack_exact == pytest.approx(h["exact"], abs=1e-10)
    assert r.slack_nodal == pytest.approx(h["nodal"], abs=1e-10)
    c = check_result(net, r, 1e-10, 1e-12, 1e-10)
    assert c["ok"], c
    kinds = thermal_residuals(net, r.m, r.p, r.Ts, r.Tr)["supply_kind"]
    assert kinds[0] == ("pin" if mode == "pin" else "mix")
    if mode == "mix":
        assert r.Ts[0] < TS                                     # the inflow is cooler than Ts_set
        assert r.slack_exact == pytest.approx(r.slack_nodal, abs=1e-12)   # mix: exact = nodal (inj > 0)
        assert r.slack_outlet_T == pytest.approx(TS, abs=1e-10)           # the heater itself produces Ts_set
        assert r.flags["slack_supply_inflow"]["node"] == 0
    else:
        assert r.Ts[0] == TS and "slack_supply_inflow" not in r.flags


def test_the_two_conventions_differ_and_each_state_violates_the_other_equation():
    pin, mix = solve_thermal(line("pin"), TIGHT), solve_thermal(line("mix"), TIGHT)
    assert abs(pin.Ts[0] - mix.Ts[0]) > 1e-3 and abs(pin.m[1] - mix.m[1]) > 1e-4
    assert not check_result(line("mix"), pin, 1e-8, 1e-8, 1e-8)["ok"]
    assert not check_result(line("pin"), mix, 1e-8, 1e-8, 1e-8)["ok"]


@pytest.mark.parametrize("make", [lambda **k: ring(**k), lambda **k: grid(4, seed=2, **k)])
def test_without_supply_inflow_at_the_slack_mix_equals_pin_bit_for_bit(make):
    a, b = solve_thermal(make(load_return="mix")), solve_thermal(make(load_return="mix", slack_mode="mix"))
    win = np.sum(np.abs(a.m)[(np.where(a.m >= 0, make().tn, make().fn) == 0)])
    assert win == 0.0                                           # the slack receives no supply water here
    for k in ("m", "p", "Ts", "Tr", "q", "node_power"):
        assert np.array_equal(getattr(a, k), getattr(b, k), equal_nan=True), k
    assert a.slack_exact == b.slack_exact and a.slack_nodal == b.slack_nodal


def slack_on_loop(slack_mode, **kw):
    """Loop 0-1-2-3-0 with the slack 0 on it, a source at 2 (opposite) and loads 1, 3 and the leaf 4 behind the
    slack: the source's excess water reaches the slack from both sides, the slack also supplies load 4."""
    return ThermalNet(fn=[0, 1, 2, 3, 0], tn=[1, 2, 3, 0, 4], L_m=[400, 500, 500, 400, 300], D_mm=[150, 125, 125, 150, 200],
                      U=[0.15, 0.18, 0.18, 0.15, 0.12], slack=0, phi=[0.0, 0.3, -1.0, 0.3, 1.0], slack_mode=slack_mode, **kw)


def test_mix_energy_balance_on_a_loop_with_slack_inflow_from_both_sides():
    # load_return 'mix': loads 1 and 3 pass water on, where the legacy 'fixed' return does not conserve energy
    net = slack_on_loop("mix", load_return="mix")
    r = solve_thermal(net, TIGHT)
    assert r.converged and r.flags["slack_supply_inflow"]["inflow_kg_s"] > 0, r.message
    c = check_result(net, r, 1e-9, 1e-11, 1e-9)
    assert c["ok"], c
    src = float(np.sum(r.node_power[(r.roles == 2) | (r.roles == 3)]))
    load = float(np.sum(r.node_power[r.roles == 1]))
    loss = float(np.sum(r.heat_loss_sup) + np.sum(r.heat_loss_ret))
    assert abs(src - load - loss) < 1e-9
    win_dirs = np.where(r.m >= 0, net.tn, net.fn) == 0
    assert np.count_nonzero(win_dirs & (np.abs(r.m) > 0)) == 2          # inflow through both loop pipes
    assert r.slack_exact == pytest.approx(r.slack_nodal, abs=1e-12) and r.slack_exact > 0
    pin = solve_thermal(slack_on_loop("pin", load_return="mix"), TIGHT)
    assert pin.converged and pin.Ts[0] == pytest.approx(net.Ts_set, abs=1e-12)
    assert net.Ts_set - r.Ts[0] > 0.1                                 # the mixed slack temperature is lower


def test_unified_solver_refuses_the_mix_convention():
    from iescore.thermal import unregister_solver
    try:
        with pytest.raises(ValueError, match="slack_mode"):
            solve_thermal(line("mix"), solver="unified")
        r = solve_thermal(line("pin"), solver="unified")         # the pin convention is supported
        assert r.converged and r.solver == "unified"
    finally:
        unregister_solver("unified")


def test_ies134_abc1_mix_moves_the_slack_supply_temperature(raw):
    """IES134 abc1: N1 (slack) receives supply water from N104; 'mix' lowers Ts(N1) by about 0.030 K and pipe 0
    carries about 0.084 kg/s more (the gap between iescore and SolUtil/TESPy found in the S6 scouting)."""
    import dataclasses
    from iescore import ies134
    from iescore.system import solve_system
    case = ies134.build_case(raw=raw, abc=1)
    pin = solve_system(case, "legacy")
    alt = case.copy()
    alt.heat = dataclasses.replace(alt.heat, slack_mode="mix")
    mix = solve_system(alt, "legacy")
    assert pin.converged and mix.converged
    k = int(mix.heat_net.slack)
    assert pin.heat.Ts[k] == pytest.approx(mix.heat_net.Ts_set, abs=1e-12)
    assert 0.02 < mix.heat_net.Ts_set - mix.heat.Ts[k] < 0.04
    assert 0.05 < np.max(np.abs(mix.heat.m - pin.heat.m)) < 0.12
    assert mix.flags["heat_slack_supply_inflow"]["node"] == k
    assert check_result(mix.heat_net, mix.heat, 1e-9, 1e-9, 1e-9)["ok"]
    assert abs(mix.heat.slack_exact - mix.heat.slack_nodal) < 1e-9
    assert mix.identity["status"] == "derived" and "heat.model" in mix.identity["changes"]
