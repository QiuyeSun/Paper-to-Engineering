import numpy as np
import pytest
from scipy.optimize import brentq

from ies134eval.gas import GasNet, node_balance_residual, solve_gas


def test_constant_127e10_is_isothermal_darcy_weisbach():
    """Isothermal ideal gas, Darcy friction:
    P1^2 - P2^2 = 16 lambda L rho_n P_n Q^2 T Z / (pi^2 D^5 T_n)  (SI).
    In units kPa, km, m3/h, mm the coefficient is 16*P_n[Pa]*1e12/(pi^2*3600^2)."""
    coef = 16 * 101325.0 * 1e3 * 1e15 * 1e-6 / (np.pi ** 2 * 3600.0 ** 2)
    assert coef == pytest.approx(1.27e10, rel=5e-3)


def test_altshul_friction_factor_hand_value():
    net = GasNet(n=2, fn=np.array([0]), tn=np.array([1]), L_m=np.array([550.0]),
                 D_mm=np.array([200.0]), rho=0.71465, visc=1.5e-5)
    f = np.array([369.79441913])
    Re = net.reynolds(f)[0]
    v = 369.79441913 / 3600 / (np.pi * 0.1 ** 2)
    assert Re == pytest.approx(0.71465 * v * 0.2 / 1.5e-5, rel=1e-12)
    lam = 0.11 * (0.15 / 200 + 68 / Re) ** 0.25
    assert net.lam(f)[0] == pytest.approx(lam, rel=1e-12)
    # kinematic reading of the same viscosity gives a larger Re
    netk = GasNet(n=2, fn=np.array([0]), tn=np.array([1]), L_m=np.array([550.0]),
                  D_mm=np.array([200.0]), rho=0.71465, visc=1.5e-5, visc_kind="kinematic")
    assert netk.reynolds(f)[0] == pytest.approx(Re / 0.71465, rel=1e-12)


def test_weymouth_factor_matches_imperial_form():
    D_in = 6.0
    f_imp = 0.032 / D_in ** (1 / 3)
    net = GasNet(n=2, fn=np.array([0]), tn=np.array([1]), L_m=np.array([1.0]),
                 D_mm=np.array([D_in * 25.4]), friction="weymouth")
    assert net.lam(np.array([1.0]))[0] == pytest.approx(f_imp, rel=1e-3)


@pytest.mark.parametrize("friction", ["weymouth", "altshul"])
def test_three_node_tree_analytic(friction):
    net = GasNet(n=3, fn=np.array([0, 1]), tn=np.array([1, 2]), L_m=np.array([1000.0, 800.0]),
                 D_mm=np.array([150.0, 100.0]), friction=friction)
    load = np.array([0.0, 200.0, 100.0])
    supply = np.zeros(3)
    P0 = 300.0
    res = solve_gas(net, load, supply, slack=0, P_slack=P0, tol=1e-12)
    f = np.array([300.0, 100.0])
    K = net.K(f)
    P1 = np.sqrt(P0 ** 2 - K[0] * 300.0 ** 2)
    P2 = np.sqrt(P1 ** 2 - K[1] * 100.0 ** 2)
    assert res["converged"]
    assert np.allclose(res["f"], f, atol=1e-9)
    assert res["P"][1] == pytest.approx(P1, abs=1e-9)
    assert res["P"][2] == pytest.approx(P2, abs=1e-9)
    assert res["slack_supply"] == pytest.approx(300.0, abs=1e-9)


def test_three_node_loop_against_scalar_loop_equation():
    """Triangle 0->1, 1->2, 0->2 with loads d1, d2: the loop flow x = f01 solves
    K01 x|x| + K12 (x-d1)|x-d1| - K02 f02|f02| = 0, f02 = d1 + d2 - x (Weymouth, constant K)."""
    net = GasNet(n=3, fn=np.array([0, 1, 0]), tn=np.array([1, 2, 2]),
                 L_m=np.array([900.0, 600.0, 1500.0]), D_mm=np.array([150.0, 80.0, 100.0]),
                 friction="weymouth")
    d1, d2 = 250.0, 180.0
    K = net.K(np.ones(3))
    g = lambda x: K[0] * x * abs(x) + K[1] * (x - d1) * abs(x - d1) - K[2] * (d1 + d2 - x) * abs(d1 + d2 - x)
    x = brentq(g, -1000, 1000, xtol=1e-14)
    res = solve_gas(net, np.array([0.0, d1, d2]), np.zeros(3), slack=0, P_slack=300.0, tol=1e-12)
    assert res["f"][0] == pytest.approx(x, abs=1e-8)
    assert res["f"][1] == pytest.approx(x - d1, abs=1e-8)
    r_bal = node_balance_residual(net, res["f"], np.array([0.0, d1, d2]), np.array([d1 + d2, 0, 0]))
    assert np.max(np.abs(r_bal)) < 1e-9
    law, lhs, rhs = net.law_residual(res["P"], res["f"])
    assert np.max(np.abs(law)) < 1e-6
