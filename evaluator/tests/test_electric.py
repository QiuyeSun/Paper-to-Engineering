import numpy as np
import pytest

from ies134eval.electric import make_ybus, nodal_mismatch, solve_pf_nr


def two_bus(P=50.0, Q=20.0, r=0.02, x=0.06, b=0.0):
    bus = np.zeros((2, 13))
    bus[:, 0] = [1, 2]
    bus[:, 1] = [3, 1]
    bus[1, 2:4] = [P, Q]
    bus[:, 7] = 1.0
    bus[:, 9] = 10.0
    bus[:, 11:13] = [1.1, 0.9]
    gen = np.zeros((1, 21))
    gen[0, [0, 3, 4, 5, 6, 7, 8]] = [1, 999, -999, 1.0, 100, 1, 999]
    br = np.zeros((1, 13))
    br[0, :5] = [1, 2, r, x, b]
    br[0, 10] = 1
    return 100.0, bus, gen, br


def test_two_bus_analytic_voltage():
    """Receiving-end voltage of a 2-bus feeder (b=0):
    u^2 + (2(RP+XQ) - V1^2) u + (R^2+X^2)(P^2+Q^2) = 0, u=|V2|^2 (larger root)."""
    base, bus, gen, br = two_bus()
    P, Q, R, X = 0.5, 0.2, 0.02, 0.06
    bq = 2 * (R * P + X * Q) - 1.0
    c = (R ** 2 + X ** 2) * (P ** 2 + Q ** 2)
    u = (-bq + np.sqrt(bq ** 2 - 4 * c)) / 2
    res = solve_pf_nr(base, bus, gen, br, tol=1e-13)
    assert res["converged"]
    assert res["Vm"][1] == pytest.approx(np.sqrt(u), abs=1e-11)
    # slack output = load + I^2 R
    I2 = (P ** 2 + Q ** 2) / u
    assert res["Pg"][0] == pytest.approx(100 * (P + I2 * R), abs=1e-8)
    assert res["Qg"][0] == pytest.approx(100 * (Q + I2 * X), abs=1e-8)
    mis = nodal_mismatch(base, bus, np.c_[gen[:, :1], res["Pg"], res["Qg"], gen[:, 3:]], br,
                         res["Vm"], res["Va_deg"])
    assert np.max(np.abs(mis["dP"])) < 1e-8 and np.max(np.abs(mis["dQ"])) < 1e-8


def test_ybus_pi_model_with_tap_shift_and_charging():
    base, bus, gen, br = two_bus(r=0.01, x=0.1, b=0.04)
    br[0, 8] = 0.95
    br[0, 9] = 10.0
    bus[0, 4:6] = [2.0, 5.0]  # bus shunt (MW, Mvar at V=1)
    Y = make_ybus(base, bus, br)[0]
    ys = 1 / (0.01 + 0.1j)
    t = 0.95 * np.exp(1j * np.deg2rad(10.0))
    assert Y[0, 0] == pytest.approx((ys + 0.02j) / abs(t) ** 2 + (0.02 + 0.05j))
    assert Y[0, 1] == pytest.approx(-ys / np.conj(t))
    assert Y[1, 0] == pytest.approx(-ys / t)
    assert Y[1, 1] == pytest.approx(ys + 0.02j)


def test_ratio_zero_means_nominal_tap():
    base, bus, gen, br = two_bus(r=0.03, x=0.04)
    Y0 = make_ybus(base, bus, br)[0]
    br[0, 8] = 1.0
    Y1 = make_ybus(base, bus, br)[0]
    assert np.allclose(Y0, Y1)


def test_three_bus_with_pv_bus():
    bus = np.zeros((3, 13))
    bus[:, 0] = [1, 2, 3]
    bus[:, 1] = [3, 2, 1]
    bus[2, 2:4] = [80.0, 30.0]
    bus[:, 7] = 1.0
    bus[:, 9] = 10.0
    gen = np.zeros((2, 21))
    gen[0, [0, 3, 4, 5, 6, 7]] = [1, 999, -999, 1.0, 100, 1]
    gen[1, [0, 1, 3, 4, 5, 6, 7]] = [2, 40.0, 999, -999, 1.02, 100, 1]
    br = np.zeros((3, 13))
    br[:, :4] = [[1, 2, 0.01, 0.05], [2, 3, 0.02, 0.06], [1, 3, 0.015, 0.05]]
    br[:, 10] = 1
    res = solve_pf_nr(100.0, bus, gen, br, tol=1e-12)
    assert res["converged"]
    assert res["Vm"][1] == pytest.approx(1.02)
    g = gen.copy(); g[:, 1] = res["Pg"]; g[:, 2] = res["Qg"]
    mis = nodal_mismatch(100.0, bus, g, br, res["Vm"], res["Va_deg"])
    assert np.max(np.abs(mis["dP"])) < 1e-8 and np.max(np.abs(mis["dQ"])) < 1e-8
    # global balance: gen - load = losses
    loss = mis["loss"].sum()
    assert res["Pg"].sum() - 80.0 == pytest.approx(loss.real, abs=1e-8)
