"""Electric power flow that stops without converging: the generator powers are those of the final iterate.

When Newton stops at its iteration limit (or its mismatch stalls at the round-off floor above the tolerance),
solve_power_flow still takes the slack Pg and the PV/REF Qg from the injections at the final iterate, as it does after
convergence; ``converged`` stays False and no further Q-limit round runs. Synthetic networks only (no benchmark case,
no reference solution): a max_it=1 run, and a stall forced with tol=0.0 that no iterate can reach.
"""
import numpy as np

from iescore.electric import (PD, PG, PQ, PV, QD, QG, QMAX, ElectricNet, ElectricOptions, _distribute_q, bus_types,
                              make_ybus, nodal_mismatch, solve_power_flow)

Z = [0] * 11


def bus(i, typ, pd=0.0, qd=0.0, vm=1.0):
    return [i, typ, pd, qd, 0.0, 0.0, 1, vm, 0, 10, 1, 1.1, 0.9]


def gen(b, pg=0.0, vg=1.0, qmax=100.0, qmin=-100.0):
    return [b, pg, 0, qmax, qmin, vg, 100, 1, 100, 0] + Z


def branch(f, t, r, x, b=0.0):
    return [f, t, r, x, b, 0, 0, 0, 0.0, 0.0, 1, -360, 360]


def four_bus(qmax_pv=100.0):
    """REF bus 1, PV bus 2 (40 MW, |V| 1.02), PQ buses 3 and 4 with loads; one loop."""
    return ElectricNet(100.0,
                       [bus(1, 3), bus(2, 2, pd=10.0, qd=5.0), bus(3, 1, 90.0, 30.0), bus(4, 1, 60.0, 20.0)],
                       [gen(1, vg=1.0), gen(2, pg=40.0, vg=1.02, qmax=qmax_pv, qmin=-qmax_pv)],
                       [branch(1, 2, 0.01, 0.08, 0.02), branch(2, 3, 0.02, 0.12, 0.02), branch(1, 4, 0.015, 0.10),
                        branch(3, 4, 0.01, 0.09)])


def injections(net, res):
    Y = make_ybus(net)[0]
    V = res.V
    return V * np.conj(Y @ V)


def test_iteration_limit_leaves_the_generator_powers_of_the_final_iterate():
    net = four_bus()
    res = solve_power_flow(net, ElectricOptions(tol=1e-12, max_it=1))
    assert not res.converged and res.iterations == 1 and "did not converge" in res.message
    assert res.max_mismatch_pu > 1e-6                       # one Newton step from the case start: far from converged
    S = injections(net, res) * net.baseMVA
    # slack Pg and the Qg of both generators balance their buses at the returned voltages (pfsoln at the iterate)
    assert abs(res.gen[0, PG] - (S[0].real + net.bus[0, PD])) <= 1e-9
    assert abs(res.gen[0, QG] - (S[0].imag + net.bus[0, QD])) <= 1e-9
    assert abs(res.gen[1, QG] - (S[1].imag + net.bus[1, QD])) <= 1e-9
    assert res.gen[1, PG] == net.gen[1, PG]                 # a PV generator keeps its active set point
    mis = nodal_mismatch(net, res)
    assert abs(mis[0]) <= 1e-9 and abs(mis[1].imag) <= 1e-9  # REF bus fully, PV bus reactive: balanced by construction
    assert np.max(np.abs(mis[2:])) > 1e-4                   # PQ buses still carry the unconverged mismatch


def test_the_distribution_is_the_one_a_converged_solve_makes():
    """The non-converged branch applies the same pfsoln distribution as the converged one, at its own iterate
    (re-evaluated here from the returned Vm/Va, hence equal to round-off, not bitwise)."""
    net = four_bus()
    res = solve_power_flow(net, ElectricOptions(tol=1e-12, max_it=2))
    assert not res.converged
    ref, pv, pq = bus_types(net)
    expect = _distribute_q(net, net.gen.copy(), net.bus.copy(), injections(net, res),
                           net.bus[:, 1].astype(int).copy(), ref)
    assert np.max(np.abs(res.gen[:, [PG, QG]] - expect[:, [PG, QG]])) < 1e-9
    good = solve_power_flow(net, ElectricOptions(tol=1e-12))
    assert good.converged
    expect = _distribute_q(net, net.gen.copy(), net.bus.copy(), injections(net, good),
                           net.bus[:, 1].astype(int).copy(), ref)
    assert np.max(np.abs(good.gen[:, [PG, QG]] - expect[:, [PG, QG]])) < 1e-9


def test_a_stalled_newton_reports_the_powers_of_its_last_iterate():
    """tol=0.0 cannot be met, so Newton runs to max_it at the converged point (a synthetic round-off stall): the run
    is reported not converged, and its voltages and generator powers equal those of the converged solve to round-off."""
    net = four_bus()
    good = solve_power_flow(net, ElectricOptions(tol=1e-12))
    stall = solve_power_flow(net, ElectricOptions(tol=0.0, max_it=10))
    assert good.converged and not stall.converged and stall.iterations == 10
    assert stall.max_mismatch_pu < 1e-12
    assert np.max(np.abs(stall.Vm - good.Vm)) < 1e-12
    assert np.max(np.abs(stall.Va_deg - good.Va_deg)) < 1e-10
    assert np.max(np.abs(stall.gen[:, [PG, QG]] - good.gen[:, [PG, QG]])) < 1e-9
    assert abs(stall.gen[0, PG]) > 1.0 and abs(stall.gen[1, QG]) > 1e-3   # the powers were computed, not left at 0


def test_no_q_limit_round_runs_after_a_non_converged_solve():
    """With enforce_q_lims a violating PV generator would be fixed at its limit after convergence; after a
    non-converged solve no further round runs: nothing is switched and the reported Qg is the iterate's balance."""
    net = four_bus(qmax_pv=0.5)
    conv = solve_power_flow(net, ElectricOptions(tol=1e-12, enforce_q_lims=True))
    assert conv.converged and conv.qlim_switched                 # the limit binds on this network
    res = solve_power_flow(net, ElectricOptions(tol=1e-12, max_it=1, enforce_q_lims=True))
    assert not res.converged and res.qlim_switched == []
    assert list(res.bus_type_final) == [3, PV, PQ, PQ]
    assert res.gen[1, QG] > net.gen[1, QMAX]                     # not clamped: the balance at the final iterate


def test_the_input_network_is_not_modified():
    net = four_bus()
    before = [a.copy() for a in (net.bus, net.gen, net.branch)]
    solve_power_flow(net, ElectricOptions(tol=1e-12, max_it=1))
    assert all(np.array_equal(a, b) for a, b in zip(before, (net.bus, net.gen, net.branch)))
