import numpy as np
import pytest
from scipy.optimize import brentq

from ies134eval.thermal import ThermalNet

CP = 4.186


def single_pipe(mode="heat", U=5.0, L=2000.0, D=100.0, Ta=-5.0, Ts=120.0, To=70.0, P=1.0):
    return ThermalNet(
        n=2, fn=np.array([0]), tn=np.array([1]), L_m=np.array([L]), D_mm=np.array([D]),
        U=np.array([U]), slack=0, src_nodes=np.array([], dtype=int), src_P=np.array([]),
        Ts_src={0: Ts}, load_nodes=np.array([1]), load_P=np.array([P]), To=To, cp=CP,
        Ta=Ta, mode=mode)


def test_phi_hand_value():
    net = single_pipe(U=0.1, L=150.0, D=450.0)
    m = 503.01633187 / 3.6
    expo = 0.1 * np.pi * 0.45 * 150.0 / (CP * 1000 * m)
    assert net.phi(np.array([m]))[0] == pytest.approx(np.exp(-expo), rel=1e-14)


def test_single_pipe_heat_known_temperature_drop():
    """Load 1 MW at 70 C outlet, source 120 C, Ta=-5 C: m solves
    cp m (Ta + (120-Ta) e^{-k/m} - 70) = 1000 kW, k = U pi D L/(cp*1000)."""
    net = single_pipe()
    k = 5.0 * np.pi * 0.1 * 2000.0 / (CP * 1000)
    g = lambda m: CP * m * (-5 + 125 * np.exp(-k / m) - 70) - 1000.0
    m = brentq(g, 1.0, 100.0, xtol=1e-15)
    T1 = -5 + 125 * np.exp(-k / m)
    Tr0 = -5 + 75 * np.exp(-k / m)
    res = net.solve(tol=1e-13)
    assert res["m"][0] == pytest.approx(m, rel=1e-10)
    assert res["Ts"][1] == pytest.approx(T1, abs=1e-9)
    assert res["Tr"][0] == pytest.approx(Tr0, abs=1e-9)
    assert res["Tr"][1] == pytest.approx(70.0, abs=1e-12)
    r = net.residuals(res["m"], res["Ts"], res["Tr"])
    # source power = load + supply loss + return loss
    src = CP * m * (120 - Tr0) / 1000
    assert r["src_calc"][0] == pytest.approx(src, rel=1e-10)
    assert abs(r["balance_exact"]) < 1e-10
    assert r["loss_sup"][0] == pytest.approx(CP * m * (120 - T1) / 1000, rel=1e-10)
    assert r["loss_ret"][0] == pytest.approx(CP * m * (70 - Tr0) / 1000, rel=1e-10)
    # residuals at an analytic state are ~0 and detect a perturbation
    assert abs(r["sup_res"][1]) < 1e-10 and abs(r["cont"][1]) < 1e-9
    r2 = net.residuals(res["m"], res["Ts"] + np.array([0, 0.01]), res["Tr"])
    assert r2["sup_res"][1] == pytest.approx(0.01, abs=1e-9)


def test_single_pipe_cooling_mode():
    """Chilled water 7 C in -5 C ambient: supply cools along the pipe; load = cp m (To - Ts)."""
    net = single_pipe(mode="cool", U=2.0, L=3000.0, D=200.0, Ts=7.0, To=12.0, P=2.0)
    k = 2.0 * np.pi * 0.2 * 3000.0 / (CP * 1000)
    g = lambda m: CP * m * (12 - (-5 + 12 * np.exp(-k / m))) - 2000.0
    m = brentq(g, 1.0, 1000.0, xtol=1e-15)
    res = net.solve(tol=1e-13)
    assert res["m"][0] == pytest.approx(m, rel=1e-10)
    assert res["Ts"][1] < 7.0
    r = net.residuals(res["m"], res["Ts"], res["Tr"])
    assert abs(r["balance_exact"]) < 1e-10


def ring_net():
    # 0 = slack source; ring 1-2-3-4-1 fed at 1; loads at 5 (from 3) and 6 (from 4)
    fn = np.array([0, 1, 2, 1, 4, 3, 4])
    tn = np.array([1, 2, 3, 4, 3, 5, 6])
    m = len(fn)
    return ThermalNet(
        n=7, fn=fn, tn=tn, L_m=np.array([500, 800, 600, 700, 900, 100, 150.0]),
        D_mm=np.array([300, 200, 200, 150, 150, 80, 80.0]), U=np.full(m, 0.2), slack=0,
        src_nodes=np.array([], dtype=int), src_P=np.array([]), Ts_src={0: 120.0},
        load_nodes=np.array([5, 6]), load_P=np.array([3.0, 0.5]), To=70.0, cp=CP, Ta=-5.0)


def test_ring_loop_equation_and_hydraulics_against_scalar_root():
    net = ring_net()
    B = net.cycle_basis()
    assert B.shape[0] == 1
    q = np.array([np.nan, 0, 0, 0, 0, 6.0, 4.0])
    q[0] = -10.0
    m = net.hydraulic_solve(q, tol=1e-14)
    K = net.Khyd()
    # loop 1->2->3 vs 1->4->3: chord flow x through path 1-2-3, rest via 1-4-3
    # node3 demand 6 (to node5); node4 sends 4 to node6
    def g(x):
        m12 = x; m23 = x; m14 = 10.0 - x; m43 = (10.0 - x) - 4.0
        return K[1] * m12 * abs(m12) + K[2] * m23 * abs(m23) - K[3] * m14 * abs(m14) - K[4] * m43 * abs(m43)
    x = brentq(g, -50, 50, xtol=1e-14)
    assert m[1] == pytest.approx(x, abs=1e-9)
    assert abs((B @ (K * m * np.abs(m)))[0]) < 1e-6
    res = net.solve(tol=1e-13)
    r = net.residuals(res["m"], res["Ts"], res["Tr"])
    assert np.nanmax(np.abs(r["sup_res"])) < 1e-10
    assert np.nanmax(np.abs(r["ret_res"])) < 1e-10
    assert np.nanmax(np.abs(r["cont"])) < 1e-9
    assert abs(r["loop_res"][0]) < 1e-6 * r["loop_scale"][0]
    assert abs(r["balance_exact"]) < 1e-9
    # node 3 mixes two supply streams (mixing equation exercised)
    assert r["sup_nin"][3] == 2 and np.all(res["m"] > 0)


def test_fixed_power_secondary_source():
    net = ring_net()
    net.src_nodes = np.array([4]); net.src_P = np.array([0.5]); net.Ts_src = {0: 120.0, 4: 120.0}
    res = net.solve(tol=1e-13)
    r = net.residuals(res["m"], res["Ts"], res["Tr"])
    j = list(r["src_nodes_all"]).index(4)
    assert r["src_calc"][j] == pytest.approx(0.5, rel=1e-9)
    assert abs(r["balance_exact"]) < 1e-9
