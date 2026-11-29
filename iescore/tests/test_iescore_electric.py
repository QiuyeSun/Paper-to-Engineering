"""Electric power flow: analytic cases, branch model, bus-type semantics, Q-limit switching."""
import json
import os
from pathlib import Path

import numpy as np
import pytest

from iescore.electric import ElectricNet, ElectricOptions, make_ybus, nodal_mismatch, solve_power_flow

EX = Path(__file__).resolve().parent.parent / "iescore" / "examples"
# Tests that compute a registered S6 gate (cases/s6/policy_v1.yaml, carried in policy_v2) run only on request: each
# such run is a gate execution that rule R5 logs in the S6 result manifest (SO-7).
S6_GATE_ENV = "AI4R_S6_GATE_RUN"


def s6_gate(*gate_ids):
    return pytest.mark.skipif(os.environ.get(S6_GATE_ENV) != "1", reason=(
        f"executes registered S6 gate(s) {', '.join(gate_ids)} (the policy in force, cases/s6/policy_v<N>.yaml): a "
        f"gate execution that rule R5 logs in the S6 result manifest (SO-7); set {S6_GATE_ENV}=1 for a logged run"))
Z = [0] * 11


def bus(i, typ, pd=0.0, qd=0.0, gs=0.0, bs=0.0, vm=1.0):
    return [i, typ, pd, qd, gs, bs, 1, vm, 0, 10, 1, 1.1, 0.9]


def gen(b, pg=0.0, vg=1.0, qmax=100, qmin=-100):
    return [b, pg, 0, qmax, qmin, vg, 100, 1, 100, 0] + Z


def branch(f, t, r, x, b=0.0, ratio=0.0, shift=0.0, status=1):
    return [f, t, r, x, b, 0, 0, 0, ratio, shift, status, -360, 360]


def test_two_bus_analytic():
    """Receiving-end voltage: u^2 + (2(RP+XQ) - V1^2) u + (R^2+X^2)(P^2+Q^2) = 0, u = |V2|^2 (p.u.)."""
    R, X, P, Q = 0.02, 0.06, 0.8, 0.3
    net = ElectricNet(100.0, [bus(1, 3), bus(2, 1, P * 100, Q * 100)], [gen(1)], [branch(1, 2, R, X)])
    res = solve_power_flow(net, ElectricOptions(tol=1e-13))
    assert res.converged
    b = 2 * (R * P + X * Q) - 1.0
    u = (-b + np.sqrt(b * b - 4 * (R * R + X * X) * (P * P + Q * Q))) / 2
    assert abs(res.Vm[1] - np.sqrt(u)) < 1e-12
    I2 = (P * P + Q * Q) / u
    assert abs(res.gen[0, 1] / 100 - (P + I2 * R)) < 1e-11
    assert abs(res.gen[0, 2] / 100 - (Q + I2 * X)) < 1e-11
    assert np.max(np.abs(nodal_mismatch(net, res))) < 1e-9


def test_branch_pi_model_tap_shift_charging():
    r, x, bc, tau, sh = 0.01, 0.1, 0.04, 1.05, 3.0
    net = ElectricNet(100.0, [bus(1, 3, gs=5, bs=-10), bus(2, 1)], [gen(1)], [branch(1, 2, r, x, bc, tau, sh)])
    Y, Yf, Yt = make_ybus(net)
    Y = Y.toarray()
    ys = 1 / (r + 1j * x)
    t = tau * np.exp(1j * np.deg2rad(sh))
    assert np.isclose(Y[0, 0], (ys + 1j * bc / 2) / (tau ** 2) + (0.05 - 0.1j))
    assert np.isclose(Y[0, 1], -ys / np.conj(t))
    assert np.isclose(Y[1, 0], -ys / t)
    assert np.isclose(Y[1, 1], ys + 1j * bc / 2)


def test_ratio_zero_equals_one_and_out_of_service_branch():
    base = [bus(1, 3), bus(2, 1, 50, 20), bus(3, 1, 30, 10)]
    br = [branch(1, 2, 0.01, 0.05), branch(2, 3, 0.02, 0.06)]
    r0 = solve_power_flow(ElectricNet(100.0, base, [gen(1)], br))
    br1 = [branch(1, 2, 0.01, 0.05, ratio=1.0), branch(2, 3, 0.02, 0.06, ratio=1.0)]
    r1 = solve_power_flow(ElectricNet(100.0, base, [gen(1)], br1))
    assert np.allclose(r0.Vm, r1.Vm, atol=1e-14) and np.allclose(r0.Va_deg, r1.Va_deg, atol=1e-12)
    r2 = solve_power_flow(ElectricNet(100.0, base, [gen(1)], br + [branch(1, 3, 2.0, 2.0, status=0)]))
    assert np.allclose(r0.Vm, r2.Vm, atol=1e-14)
    assert np.all(r2.branch[2, 13:17] == 0)


def test_pv_bus_holds_voltage_and_bus_without_gen_is_pq():
    net = ElectricNet(100.0, [bus(1, 3), bus(2, 2, 20, 5), bus(3, 2, 40, 15)],
                      [gen(1), gen(2, pg=10, vg=1.02)], [branch(1, 2, 0.01, 0.05), branch(2, 3, 0.02, 0.06)])
    res = solve_power_flow(net)
    assert res.converged
    assert abs(res.Vm[1] - 1.02) < 1e-14          # PV bus at its set point
    assert abs(res.Vm[2] - 1.0) > 1e-4            # bus 3 is PV in the table but has no generator -> PQ
    assert np.max(np.abs(nodal_mismatch(net, res)[[1, 2]])) < 1e-8


def _case9_file():
    """MATPOWER case-9 data (not Apache-2.0; RELEASE_LICENSING.yaml matpower-case9-data): skip when removed."""
    p = EX / "case9_electric.json"
    if not p.exists():
        pytest.skip("examples/case9_electric.json not present (MATPOWER case data removed)")
    return p


def case9():
    d = json.loads(_case9_file().read_text(encoding="utf-8"))["electric"]
    return ElectricNet(d["baseMVA"], d["bus"], d["gen"], d["branch"])


@s6_gate("MP9-A-MATPOWER")            # Vm and Va against the stored MATPOWER runpf output (pf.tol 1e-12)
def test_case9_against_matpower_reference():
    """Reference values from MATPOWER 8.1 runpf(case9) in GNU Octave 10.3 (pf.tol 1e-12) on compute-host."""
    res = solve_power_flow(case9(), ElectricOptions(tol=1e-12))
    ref_vm = [1.04, 1.025, 1.025, 1.025788392844, 1.012654324018, 1.032352949002, 1.015882583627, 1.025769372386,
              0.995630858048]
    ref_va = [0.0, 9.280005481643, 4.664751333137, -2.216787799950, -3.687396170157, 1.966716074449, 0.727536076874,
              3.719701154622, -3.988805272851]
    assert np.max(np.abs(res.Vm - ref_vm)) < 1e-11
    assert np.max(np.abs(res.Va_deg - ref_va)) < 1e-9
    assert abs(res.gen[0, 1] - 71.641021) < 1e-5


def test_q_limit_switching():
    net = case9()
    net.gen[1, 3] = 0.0          # gen 2 Qmax 0 Mvar (unconstrained solution needs +6.65 Mvar)
    free = solve_power_flow(net)
    assert free.gen[1, 2] > 1.0
    res = solve_power_flow(net, ElectricOptions(enforce_q_lims=True))
    assert res.converged and res.qlim_switched and res.qlim_switched[0][1] == 2
    assert abs(res.gen[1, 2]) < 1e-12 and res.bus_type_final[1] == 1
    assert res.Vm[1] < 1.025
    assert np.max(np.abs(nodal_mismatch(net, res).real)) < 1e-6


def test_flat_start_same_solution():
    a = solve_power_flow(case9(), ElectricOptions(start="case"))
    b = solve_power_flow(case9(), ElectricOptions(start="flat"))
    assert np.allclose(a.Vm, b.Vm, atol=1e-12) and np.allclose(a.Va_deg, b.Va_deg, atol=1e-10)


# MP9-A-PANDAPOWER's registered run settings (cases/s6/policy_v2.yaml): iescore_electric_tight on the engine side,
# pandapower runpp with tolerance_mva 1e-12 MVA on the other; its bounds (Tier A electric) are the asserts below
MP9_ENGINE = ElectricOptions(tol=1e-12)
MP9_PANDAPOWER_TOLERANCE_MVA = 1e-12


@s6_gate("MP9-A-PANDAPOWER")          # the test policy_v1 names as that gate, run at the gate's settings
def test_pandapower_cross_check_case9():
    try:
        import pandapower  # noqa: F401
    except Exception as exc:          # missing or broken optional dependency
        pytest.skip(f"pandapower unavailable: {exc}")
    from iescore.jsoncase import load_json
    from iescore.system import SolveOptions, solve_system
    from iescore.xcheck import pandapower_electric
    res = solve_system(load_json(_case9_file()), opts=SolveOptions(electric=MP9_ENGINE))
    out = pandapower_electric(res, tolerance_mva=MP9_PANDAPOWER_TOLERANCE_MVA)
    if "error" in out and out["error"].startswith("pandapower not available"):
        pytest.skip(out["error"])
    assert "error" not in out, out["error"]          # pandapower failed at the gate's setting: a failed gate run
    assert res.electric.converged and res.electric.max_mismatch_pu <= MP9_ENGINE.tol
    assert out["converged"] and out["max_dVm_pu"] <= 1e-10 and out["max_dVa_deg"] <= 1e-8
    assert abs(out["d_slack_P_MW"]) <= 1e-8 and abs(out["max_d_PVgen_Q_Mvar"]) <= 1e-8


def test_promoted_slack_takes_the_active_power_balance():
    """Review finding: with no REF bus the first PV bus is the slack (MATPOWER bustypes) and must take the P balance."""
    d = json.loads(_case9_file().read_text(encoding="utf-8"))
    d["electric"]["bus"][0][1] = 2                      # bus 1 typed PV: no REF bus left
    net = ElectricNet(d["electric"]["baseMVA"], d["electric"]["bus"], d["electric"]["gen"], d["electric"]["branch"])
    res = solve_power_flow(net, ElectricOptions(tol=1e-12))
    assert res.converged and res.promoted_slack and res.ref_buses == [1]
    assert res.gen[0, 1] == pytest.approx(71.641, abs=1e-3)          # not the 72.3 MW set point
    assert np.max(np.abs(nodal_mismatch(net, res))) < 1e-8
