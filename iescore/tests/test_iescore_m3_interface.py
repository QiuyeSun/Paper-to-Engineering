"""Extension point for the unified heat Newton (M3): interface conformance with a dummy test solver.

``DummyUnifiedSolver`` is a deliberately naive solver for tiny networks only: it hands the stacked residual
of :func:`iescore.thermal.residual_vector` to ``scipy.optimize.root`` (finite-difference Jacobian).  It is not
M3 and is never registered outside these tests; it shows exactly how a solver plugs in (StateLayout,
residual_vector, assemble_result, register_solver, SolveOptions.thermal_solver) and that the residual
specification is complete: a generic root finder on it alone reproduces the decoupled solution.
"""
import numpy as np
import pytest
from scipy.optimize import root

from iescore.thermal import (THERMAL_SOLVERS, HeatFlowSolver, StateLayout, ThermalNet, assemble_result, check_result,
                             no_ladder, register_solver, residual_vector, solve_thermal, thermal_residuals,
                             unregister_solver)
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)


class DummyUnifiedSolver:
    name = "test-dummy-unified"

    def solve(self, net, opts, warm=None):
        lay = StateLayout.of(net)
        nodes = lay.nodes
        m0 = np.zeros(net.m)
        Ts0, Tr0 = np.full(net.n, net.Ts_set), np.full(net.n, net.To)
        # crude start: every active pipe carries the total load flow in its data direction
        q_tot = abs(net.phi[nodes]).sum() * 1e3 / (net.cp * abs(net.Ts_set - net.To))
        m0[lay.pipes] = q_tot / max(1, lay.pipes.size)
        x0 = lay.pack(m0, np.zeros(net.n), Ts0, Tr0)
        sol = root(lambda x: residual_vector(net, x, lay), x0, method="hybr", options={"xtol": 1e-13, "maxfev": 20000})
        m, p, Ts, Tr = lay.unpack(sol.x, net)
        res = assemble_result(net, m, p, Ts, Tr, lay.node_active, lay.pipe_active, converged=False, solver=self.name,
                              outer_iterations=1, newton_iterations=int(sol.nfev), message=str(sol.message))
        res.converged = bool(sol.success and check_result(net, res, 1e-8, 1e-8, 1e-8)["ok"])
        res.ladder = no_ladder(self.name, False, False, res)
        return res


def ring(**kw):
    fn, tn = [0, 1, 2, 3, 1, 4], [1, 2, 3, 4, 4, 5]
    return ThermalNet(fn=fn, tn=tn, L_m=[300, 500, 400, 600, 700, 200], D_mm=[250, 150, 125, 150, 200, 100],
                      U=[0.12, 0.15, 0.2, 0.15, 0.13, 0.25], slack=0, phi=kw.pop("phi", [0, 0, 1.2, 0.9, 0, 0.7]), **kw)


@pytest.fixture
def dummy():
    s = DummyUnifiedSolver()
    register_solver(s)
    yield s
    unregister_solver(s.name)


def test_protocol_and_registry_rules(dummy):
    assert isinstance(dummy, HeatFlowSolver) and THERMAL_SOLVERS[dummy.name] is dummy
    with pytest.raises(ValueError):
        register_solver(DummyUnifiedSolver())                 # same name, not replace=True
    with pytest.raises(ValueError):
        register_solver(type("X", (), {"name": "decoupled", "solve": lambda *a: None})())
    with pytest.raises(TypeError):
        register_solver(type("Y", (), {"name": "y"})())
    with pytest.raises(ValueError):
        unregister_solver("decoupled")


@pytest.mark.parametrize("kw", [dict(load_return="mix"), dict(load_return="fixed", mass_factor=3.6 * 0.278),
                                dict(load_return="mix", phi=[0, 0, 1.2, -0.3, 0, 0.7]),   # source at a pass-through node
                                dict(load_return="mix", mode="cool", Ts_set=7.0, To=12.0, rho=1000.0, phi=[0, 0, 0.4, 0.3, 0, 0.2])])
def test_dummy_unified_solver_reproduces_the_decoupled_solution(dummy, kw):
    net = ring(**kw)
    a = solve_thermal(net)
    b = solve_thermal(net, solver=dummy.name)
    assert a.converged and b.converged, b.message
    assert b.solver == dummy.name and b.ladder["applicable"] is False
    assert np.max(np.abs(a.m - b.m)) < 1e-8
    assert np.nanmax(np.abs(a.Ts - b.Ts)) < 1e-8 and np.nanmax(np.abs(a.Tr - b.Tr)) < 1e-8
    assert abs(a.slack_exact - b.slack_exact) < 1e-9
    assert check_result(net, a)["ok"] and check_result(net, b)["ok"]


def test_selection_through_solve_options(dummy):
    from iescore_testkit import EXAMPLES
    from iescore.jsoncase import load_json
    from iescore.system import SolveOptions, solve_system
    case = load_json(EXAMPLES / "toy_3carrier.json")
    ref = solve_system(case, "corrected")
    alt = solve_system(case, "corrected", SolveOptions(thermal_solver=dummy.name))
    assert ref.converged and alt.converged
    assert alt.heat.solver == dummy.name and alt.cold.solver == dummy.name
    assert alt.thermal_fallback["heat"]["applicable"] is False
    assert abs(ref.heat.slack_exact - alt.heat.slack_exact) < 1e-8
    assert np.max(np.abs(ref.electric.Vm - alt.electric.Vm)) < 1e-9


def test_layout_is_square_and_residual_kinds_cover_every_active_node():
    net = ring(load_return="mix", phi=[0, 0, 1.2, -0.3, 0, 0.7])
    lay = StateLayout.of(net)
    r = solve_thermal(net)
    x = lay.pack(r.m, np.nan_to_num(r.p), r.Ts, r.Tr)
    F = residual_vector(net, x, lay)
    assert x.size == F.size == lay.pipes.size + 3 * lay.nodes.size - 1
    assert np.max(np.abs(F[: lay.p_nodes.size])) < 1e-9                  # continuity, kg/s
    R = thermal_residuals(net, r.m, r.p, r.Ts, r.Tr)
    assert set(R["supply_kind"][lay.nodes]) <= {"pin", "mix"} and R["supply_kind"][0] == "pin"
    assert set(R["return_kind"][lay.nodes]) <= {"mix", "pin_To", "pin_sink"}
    assert r.flags["source_with_supply_inflow"] == [3]


def test_ies134_states_satisfy_the_complete_residual(raw):
    from iescore import ies134
    from iescore.system import solve_system
    for prof in ("legacy", "corrected"):
        res = solve_system(ies134.build_case(raw=raw, abc=1), prof)
        for net, r in ((res.heat_net, res.heat), (res.cold_net, res.cold)):
            c = check_result(net, r, 1e-9, 1e-9, 1e-9)
            assert c["ok"], (prof, net.mode, c)
            lay = StateLayout.of(net, r.node_active, r.pipe_active)
            assert lay.size == lay.pipes.size + 3 * lay.nodes.size - 1


def test_mh1_state_satisfies_the_complete_residual(raw):
    """A derived summer-like state (heat loads of the first 30 load nodes set to zero -> MH1 pruning)."""
    from iescore import ies134
    from iescore.system import solve_system
    inp = ies134.abc_inputs(raw, 1)
    inp["H"] = inp["H"].copy()
    inp["H"][:30] = 0.0
    case = ies134.build_case(inp, raw=raw)
    res = solve_system(case, "corrected")
    assert res.converged and res.identity["status"] == "derived"
    assert res.heat.flags["pruned_nodes"] and np.all(res.heat.m[~res.heat.pipe_active] == 0)
    assert check_result(res.heat_net, res.heat, 1e-9, 1e-9, 1e-9)["ok"]


# --------------------------------------------------------------- second review: NaN states never conform
class NaNSolver:
    """Returns the flows of the decoupled solution halved (continuity violated) and NaN temperatures, and claims
    convergence -- what a diverged Newton might do."""
    name = "test-nan-solver"

    def solve(self, net, opts, warm=None):
        r = solve_thermal(net)
        nan = np.full(net.n, np.nan)
        res = assemble_result(net, r.m * 0.5, r.p, nan, nan, r.node_active, r.pipe_active, converged=True, solver=self.name)
        res.ladder = no_ladder(self.name, False, False, res)
        return res


def test_all_nan_state_fails_the_conformance_check():
    net = ring(load_return="mix")
    r = solve_thermal(net)
    nan = np.full(net.n, np.nan)
    for m in (r.m, 0.5 * r.m):
        bad = assemble_result(net, m, r.p, nan, nan, r.node_active, r.pipe_active, converged=True)
        assert not bad.stagnant.any()                       # stagnancy comes from the flows, not from NaN
        c = check_result(net, bad)
        assert c["ok"] is False and c["supply"] == np.inf and c["return"] == np.inf and c["problems"]
        assert any("non-finite slack power" in p for p in c["problems"])
    one = assemble_result(net, r.m, r.p, r.Ts, np.where(np.arange(net.n) == 3, np.nan, r.Tr), r.node_active,
                          r.pipe_active, converged=True)
    c = check_result(net, one)
    assert not c["ok"] and any(p.startswith("Tr undefined at 1 active node") for p in c["problems"])


def test_exactly_stagnant_node_is_allowed_undefined_temperatures():
    # symmetric network: slack 0 feeds loads 1 and 2; junction 3 between them carries no flow
    net = ThermalNet(fn=[0, 0, 1, 3], tn=[1, 2, 3, 2], L_m=[300, 300, 200, 200], D_mm=[200, 200, 100, 100], U=[0.1] * 4,
                     slack=0, phi=[0, 1.0, 1.0, 0], load_return="mix")
    r = solve_thermal(net)
    m = r.m.copy(); m[2:] = 0.0                              # exact zero through-flow at node 3
    p = r.p.copy(); p[3] = p[1]
    Ts, Tr = r.Ts.copy(), r.Tr.copy(); Ts[3] = Tr[3] = np.nan
    st = assemble_result(net, m, p, Ts, Tr, r.node_active, r.pipe_active, converged=True)
    assert st.stagnant.tolist() == [False, False, False, True]
    c = check_result(net, st)
    assert c["ok"], c
    assert c["n_flow_stagnant"] == 1
    st.stagnant[1] = True                                    # a node with through-flow reported stagnant
    assert not check_result(net, st)["ok"]


def test_solve_thermal_rejects_a_converged_claim_with_nan_state():
    from iescore_testkit import EXAMPLES
    from iescore.jsoncase import load_json
    from iescore.system import SolveOptions, solve_system
    s = NaNSolver()
    register_solver(s)
    try:
        net = ring(load_return="mix")
        r = solve_thermal(net, solver=s.name)
        assert r.converged is False and r.flags["nonconforming_state"] and "state rejected" in r.message
        assert r.ladder["attempts"][-1]["converged"] is False
        res = solve_system(load_json(EXAMPLES / "toy_3carrier.json"), "corrected", SolveOptions(thermal_solver=s.name))
        assert res.converged is False and res.flags["converged"]["heat"] is False
    finally:
        unregister_solver(s.name)
