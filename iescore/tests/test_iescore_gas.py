"""Gas network: the 1.27e10 constant, analytic tree and loop solutions, profile conventions."""
import numpy as np
import pytest
from scipy.optimize import brentq

from iescore.gas import GasNet, GasOptions, solve_gas


def test_gb50028_constant_is_isothermal_darcy():
    """p1^2 - p2^2 = 16 lambda L rho_n Q^2 p_n T Z / (pi^2 D^5 T_n) (SI) -> 1.27e10 in kPa, m3/h, mm, km."""
    p_n = 101325.0
    c = 1e-6 * 1000.0 * p_n * 16.0 / (np.pi ** 2 * 3600.0 ** 2 * 1e-15)
    assert abs(c / 1.27e10 - 1) < 3e-3          # 1.2675e10 (0.2 %)


def two_node(**kw):
    return GasNet(load=[0.0, 400.0], supply=[0.0, 0.0], fn=[0], tn=[1], L_m=[2000.0], D_mm=[200.0], slack=0,
                  P_slack=300.0, **kw)


@pytest.mark.parametrize("re_conv", ["legacy", "kinematic"])
@pytest.mark.parametrize("basis", ["gauge_as_absolute", "absolute"])
def test_single_pipe_analytic(re_conv, basis):
    net = two_node(re_convention=re_conv, pressure_basis=basis)
    res = solve_gas(net)
    assert res.converged
    f = 400.0
    D = 200.0
    v = f / (3600 * np.pi * (D / 2000) ** 2)
    Re = (D / 1000) * v / 1.5e-5 * (0.71465 if re_conv == "legacy" else 1.0)
    lam = 0.11 * (0.15 / D + 68.0 / Re) ** 0.25
    K = 1.27e10 * lam * 0.71465 * 2.0 / D ** 5 * 285.15 / 273.15
    off = 101.325 if basis == "absolute" else 0.0
    P2 = np.sqrt((300 + off) ** 2 - K * f * f) - off
    assert abs(res.f[0] - f) < 1e-9
    assert abs(res.P_gauge[1] - P2) < 1e-9
    assert abs(res.slack_supply - f) < 1e-9
    assert abs(res.Re[0] - Re) < 1e-6 * Re


def test_weymouth_friction_is_flow_independent():
    net = two_node(friction="weymouth")
    res = solve_gas(net)
    lam = 0.009407 / 0.2 ** (1 / 3)
    assert np.allclose(res.lam, lam)
    K = 1.27e10 * lam * 0.71465 * 2.0 / 200.0 ** 5 * 285.15 / 273.15
    assert abs(res.P_gauge[1] - np.sqrt(300 ** 2 - K * 400 ** 2)) < 1e-9


def test_triangle_loop_against_scalar_loop_equation():
    # nodes 0 (slack), 1, 2; pipes 0->1, 1->2, 0->2; loads at 1 and 2
    net = GasNet(load=[0, 150.0, 250.0], supply=[0, 0, 0], fn=[0, 1, 0], tn=[1, 2, 2], L_m=[800, 600, 1500],
                 D_mm=[150, 100, 150], slack=0, P_slack=300.0)
    res = solve_gas(net)
    assert res.converged

    def g(f):
        return net.law_flow_term(np.atleast_1d(f))[0]

    def loop(x):            # circulating flow x: f01 = 400 - y, choose y = f02
        f02 = x
        f01 = 400.0 - f02
        f12 = f01 - 150.0
        return float(g(np.array([f01, f12, f02]))[0] + g(np.array([f01, f12, f02]))[1] - g(np.array([f01, f12, f02]))[2])

    f02 = brentq(loop, 0.0, 400.0, xtol=1e-13)
    assert abs(res.f[2] - f02) < 1e-7
    assert abs(res.f[0] - (400 - f02)) < 1e-7


def test_zero_load_dead_end_has_zero_flow_and_equal_pressure():
    net = GasNet(load=[0, 100.0, 0.0], supply=[0, 0, 0], fn=[0, 1], tn=[1, 2], L_m=[1000, 300], D_mm=[150, 50],
                 slack=0, P_slack=300.0)
    res = solve_gas(net)
    assert res.converged
    assert res.f[1] == 0.0
    assert res.P_gauge[2] == pytest.approx(res.P_gauge[1], abs=1e-12)


def test_supply_node_and_slack_balance():
    net = GasNet(load=[0, 300.0, 100.0], supply=[0, 0, 250.0], fn=[0, 1], tn=[1, 2], L_m=[1000, 800], D_mm=[200, 150],
                 slack=0, P_slack=300.0)
    res = solve_gas(net, GasOptions(tol_flow=1e-11))
    assert res.converged
    assert abs(res.slack_supply - 150.0) < 1e-9
    assert res.f[1] == pytest.approx(-150.0, abs=1e-9)        # node 2 exports its surplus to node 1
