"""Heat/cold network: analytic single pipe, ring, reversal, MH1, sink slack, conventions, energy balance."""
import numpy as np
import pytest
from scipy.optimize import brentq

from iescore.thermal import (LEGACY_MASS_FACTOR, ThermalNet, ThermalOptions, solve_thermal, thermal_residuals)


def net(fn, tn, L, D, U, phi, slack=0, **kw):
    return ThermalNet(fn=fn, tn=tn, L_m=L, D_mm=D, U=U, slack=slack, phi=phi, **kw)


def test_fai_hand_value():
    n = net([0], [1], [1000.0], [300.0], [0.15], [0, 1.0])
    m = 20.0
    assert n.fai([m])[0] == pytest.approx(np.exp(-0.15 * np.pi * 0.3 * 1000.0 / (4.186e3 * m)), rel=1e-15)
    n.mass_factor = LEGACY_MASS_FACTOR
    assert n.fai([m])[0] == pytest.approx(np.exp(-0.15 * np.pi * 0.3 * 1000.0 / (4.186e3 * m * 3.6 * 0.278)), rel=1e-15)


@pytest.mark.parametrize("mode,Ts,To,P", [("heat", 120.0, 70.0, 1.0), ("cool", 7.0, 12.0, 0.8)])
def test_single_pipe_analytic(mode, Ts, To, P):
    Ta, cp, L, D, U = -5.0, 4.186, 1200.0, 150.0, 0.2
    n = net([0], [1], [L], [D], [U], [0.0, P], Ts_set=Ts, To=To, Ta=Ta, mode=mode)
    res = solve_thermal(n)
    assert res.converged
    s = 1.0 if mode == "heat" else -1.0
    k = U * np.pi * D / 1000 * L / (cp * 1000)

    def f(m):
        return s * cp * m * (Ta + (Ts - Ta) * np.exp(-k / m) - To) / 1e3 - P

    m = brentq(f, 1e-3, 1e3, xtol=1e-14)
    assert res.m[0] == pytest.approx(m, abs=1e-10)
    T_end = Ta + (Ts - Ta) * np.exp(-k / m)
    assert res.Ts[1] == pytest.approx(T_end, abs=1e-10)
    assert res.Tr[1] == pytest.approx(To, abs=1e-12)
    Tr0 = Ta + (To - Ta) * np.exp(-k / m)
    assert res.Tr[0] == pytest.approx(Tr0, abs=1e-10)
    assert res.slack_exact == pytest.approx(s * cp * m * (Ts - Tr0) / 1e3, abs=1e-10)
    loss = cp * m * ((Ts - Ta) * (1 - np.exp(-k / m)) + (To - Ta) * (1 - np.exp(-k / m))) / 1e3
    assert res.heat_loss_sup.sum() + res.heat_loss_ret.sum() == pytest.approx(loss, abs=1e-10)
    assert res.slack_exact - P - s * loss == pytest.approx(0.0, abs=1e-10)


def ring(**kw):
    # 0 slack -> 1; ring 1-2-3-4-1 with loads at 2, 3 (non-leaf) and 5 (leaf of 4)
    fn = [0, 1, 2, 3, 1, 4]
    tn = [1, 2, 3, 4, 4, 5]
    L = [300, 500, 400, 600, 700, 200]
    D = [250, 150, 125, 150, 200, 100]
    U = [0.12, 0.15, 0.2, 0.15, 0.13, 0.25]
    phi = [0, 0, 1.2, 0.9, 0, 0.7]
    return net(fn, tn, L, D, U, phi, **kw)


def test_ring_loop_law_and_mixing():
    n = ring()
    res = solve_thermal(n)
    assert res.converged
    R = thermal_residuals(n, res.m, res.p, res.Ts, res.Tr)
    assert np.nanmax(np.abs(R["continuity"])) < 1e-10
    assert np.nanmax(np.abs(R["law"])) < 1e-6 * np.max(n.K() * res.m ** 2)
    assert np.nanmax(np.abs(R["supply_mix"])) < 1e-10
    assert np.nanmax(np.abs(R["return_mix"])) < 1e-10
    # loop flow from an independent scalar loop equation for the converged withdrawals q
    K = n.K()
    q = res.q

    def loop(x):            # x = flow 1->4 (pipe 4); pipe 1 (1->2) carries the rest
        m14 = x
        m12 = (q[2] + q[3] + q[4] + q[5]) - m14
        m23 = m12 - q[2]
        m34 = m23 - q[3]
        return K[1] * m12 * abs(m12) + K[2] * m23 * abs(m23) + K[3] * m34 * abs(m34) - K[4] * m14 * abs(m14)

    x = brentq(loop, -10.0, 20.0, xtol=1e-14)
    assert res.m[4] == pytest.approx(x, abs=1e-9)


def test_reversed_data_orientation_is_the_same_physics():
    a = ring()
    b = ring()
    b.fn[3], b.tn[3] = a.tn[3], a.fn[3]          # flip pipe 3 in the data
    ra, rb = solve_thermal(a), solve_thermal(b)
    assert rb.m[3] == pytest.approx(-ra.m[3], abs=1e-10)
    assert np.allclose(ra.Ts, rb.Ts, atol=1e-10) and np.allclose(ra.Tr, rb.Tr, atol=1e-10)


def test_mh1_prunes_zero_demand_subnetwork_and_leaves_the_rest_unchanged():
    base = ring()
    res0 = solve_thermal(base)
    # add a zero-demand dead-end subnetwork with its own loop hanging off node 3: 3-6, 6-7, 7-8, 8-6
    ext = net(list(base.fn) + [3, 6, 7, 8], list(base.tn) + [6, 7, 8, 6], list(base.L_m) + [100, 100, 100, 100],
              list(base.D_mm) + [80] * 4, list(base.U) + [0.3] * 4, list(base.phi) + [0, 0, 0])
    res = solve_thermal(ext)
    assert res.converged
    assert res.flags["pruned_nodes"] == [6, 7, 8] and res.flags["pruned_pipes"] == [6, 7, 8, 9]
    assert np.all(res.m[6:] == 0) and np.all(np.isnan(res.Ts[6:]))
    assert np.allclose(res.m[:6], res0.m, atol=1e-12) and np.allclose(res.Ts[:6], res0.Ts, atol=1e-12)


def test_zero_power_source_dead_end_is_pruned():
    """HS2 = 0 at a feeder end (legacy 0.114 MW hack, DI-15) is handled by MH1."""
    base = ring()
    ext = net(list(base.fn) + [6], list(base.tn) + [1], list(base.L_m) + [500], list(base.D_mm) + [150],
              list(base.U) + [0.12], list(base.phi) + [0.0])
    res = solve_thermal(ext)
    assert res.converged and res.flags["pruned_nodes"] == [6] and res.m[6] == 0


def test_sink_slack_flag_and_return_convention():
    # a fixed source of 3 MW against 1 MW of load: the slack absorbs 2 MW + losses
    fn, tn = [0, 1, 1], [1, 2, 3]
    phi = [0, 0, 1.0, -3.0]
    n = net(fn, tn, [300, 400, 300], [200, 150, 150], [0.12, 0.15, 0.15], phi)
    res = solve_thermal(n)
    assert res.converged and res.sink_slack
    assert res.slack_exact < 0 and "dispatch_invalid" in res.flags
    assert res.Tr[0] == pytest.approx(70.0)
    n2 = net(fn, tn, [300, 400, 300], [200, 150, 150], [0.12, 0.15, 0.15], phi, sink_slack_Tr=65.0)
    res2 = solve_thermal(n2)
    assert res2.Tr[0] == pytest.approx(65.0)
    for r in (res, res2):
        loss = r.heat_loss_sup.sum() + r.heat_loss_ret.sum()
        assert r.slack_exact + 3.0 - 1.0 - loss == pytest.approx(0.0, abs=1e-9)


def test_net_source_node_holds_supply_temperature():
    """A load node whose device output exceeds its load becomes a source at Ts_set (DI-14)."""
    n = ring()
    n.phi[5] = -0.5
    res = solve_thermal(n)
    assert res.converged and res.roles[5] == 2
    assert res.Ts[5] == pytest.approx(120.0)
    assert res.node_power[5] == pytest.approx(0.5, abs=1e-9)


def test_energy_balance_and_conventions():
    for mf in (1.0, LEGACY_MASS_FACTOR):
        for lr in ("fixed", "mix"):
            n = ring(mass_factor=mf, load_return=lr)
            r = solve_thermal(n)
            src = r.slack_exact
            load = float(np.sum(n.phi[1:]))
            loss = r.heat_loss_sup.sum() + r.heat_loss_ret.sum()
            gap = src - load - loss
            if lr == "mix":
                assert gap == pytest.approx(0.0, abs=1e-9)
            else:   # Tr = To fixed at a non-leaf load discards downstream return enthalpy: flagged, not conserved
                assert abs(gap) > 1e-4 and 2 in r.flags["fixed_return_at_nonleaf_load"]
    a = solve_thermal(ring(load_return="fixed"))
    b = solve_thermal(ring(load_return="mix"))
    assert abs(a.Tr[2] - b.Tr[2]) > 1e-3            # non-leaf load: mixing changes its return temperature
    assert a.Tr[5] == pytest.approx(b.Tr[5], abs=1e-12) == 70.0


def test_anderson_and_plain_fixed_point_agree():
    a = solve_thermal(ring(), ThermalOptions(anderson=0))
    b = solve_thermal(ring(), ThermalOptions(anderson=4))
    assert np.allclose(a.m, b.m, atol=1e-9) and np.allclose(a.Ts, b.Ts, atol=1e-9)


@pytest.mark.parametrize("node,phi", [(3, -0.3), (4, -0.2), (1, -0.5)])
@pytest.mark.parametrize("lr", ["mix", "fixed"])
def test_source_with_supply_inflow_conserves_energy(node, phi, lr):
    """Review finding: a fixed-power source at a pass-through node (supply water flowing in) lost the enthalpy of
    reheating that water (gap -6.6e-3 / -9.0e-3 MW).  It is now a mixing node with its injection at Ts_set."""
    n = ring(load_return=lr)
    n.phi[node] = phi
    r = solve_thermal(n)
    assert r.converged and r.flags["source_with_supply_inflow"] == [node]
    loss = r.heat_loss_sup.sum() + r.heat_loss_ret.sum()
    src = r.slack_exact + float(np.sum(r.node_power[r.roles == 2]))
    load = float(np.sum(r.node_power[r.roles == 1]))
    gap = src - load - loss
    if lr == "mix":
        assert abs(gap) < 1e-9
    else:                       # the legacy fixed-return convention at a non-leaf load is the only remaining gap
        assert "fixed_return_at_nonleaf_load" in r.flags or abs(gap) < 1e-9
    assert r.node_power[node] == pytest.approx(-phi, abs=1e-9)          # the source delivers its set power
    assert r.Ts[node] < 120.0                                           # mixed, not pinned at Ts_set
    R = thermal_residuals(n, r.m, r.p, r.Ts, r.Tr)
    assert R["supply_kind"][node] == "mix" and abs(R["supply"][node]) < 1e-10


def test_leaf_source_still_holds_the_supply_temperature():
    n = ring()
    n.phi[5] = -0.4
    r = solve_thermal(n)
    assert r.Ts[5] == 120.0 and "source_with_supply_inflow" not in r.flags
