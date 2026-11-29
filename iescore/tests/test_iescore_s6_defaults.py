"""S6 engine features are opt-in: every default keeps the pre-S6 model, code path and outputs.

(The registry check in a fresh interpreter and the IES134 abc1 arrays with and without loading the optional
'unified' solver are in test_iescore_unified.py; the bitwise IES134 abc1-4 x {legacy, corrected} comparison of
results.csv / summary / arrays before and after the S6 changes is a server run recorded in the S6 notes.)"""
import dataclasses
import json

import numpy as np

from iescore.identity import case_fingerprint
from iescore.system import SolveOptions, solve_system
from iescore.thermal import ThermalNet, ThermalOptions, solve_thermal
from iescore_s6_nets import ring
from iescore_testkit import EXAMPLES, needs_legacy
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)


def test_default_field_values():
    net = ring()
    assert (net.friction, net.nu, net.K_fixed, net.slack_mode) == ("shifrinson", None, None, "pin")
    assert not net.flow_dependent_friction
    o = ThermalOptions()
    assert (o.friction_tol, o.friction_max_iter) == (1e-13, 100)
    assert SolveOptions().thermal_solver == "decoupled" and SolveOptions().profile_requirements == "refuse"
    # the new fields come after every pre-S6 field: positional construction is unchanged
    names = [f.name for f in dataclasses.fields(ThermalNet)]
    assert names[-4:] == ["friction", "nu", "K_fixed", "slack_mode"] and names.index("pipe_labels") == len(names) - 5


def test_default_K_is_the_pre_s6_expression_bit_for_bit():
    net = ring()
    D = net.D_mm / 1000.0
    lam = 0.11 * (net.rough_mm / net.D_mm) ** 0.25
    old = (1.0 + net.alpha) * 8.0 * lam * net.L_m / (np.pi ** 2 * net.rho * D ** 5)
    assert np.array_equal(net.K(), old) and np.array_equal(net.K_at(np.arange(6.0)), old)


def test_default_results_carry_no_new_records():
    r = solve_thermal(ring(load_return="mix"))
    assert r.converged and r.friction_state == {}
    assert "friction" not in r.flags and "slack_supply_inflow" not in r.flags
    assert "friction_picard" not in r.ladder


def test_default_summary_and_results_csv_have_no_new_keys_or_rows(tmp_path):
    from iescore.cli import main
    assert main(["run", "--case", str(EXAMPLES / "toy_3carrier.json"), "--profile", "legacy", "--out", str(tmp_path)]) == 0
    s = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert "thermal_solver" not in s and "thermal_model" not in s
    assert not any(k.endswith("_friction") or k.endswith("_slack_supply_inflow") for k in s["flags"])
    assert "profile_mismatch" not in s["flags"]
    assert not {"ignored_keys_v1", "profile_requirements"} & set(s["case"])
    rows = [line.split(",") for line in (tmp_path / "results.csv").read_text(encoding="utf-8").splitlines()[1:]]
    quantities = {r[3] for r in rows if r[0] in ("heat", "cold")}          # (gas rows have their own Re and K)
    assert quantities and not quantities & {"Re", "darcy_f", "K"}


@needs_legacy
def test_default_ies134_fingerprints_have_no_new_components(raw):
    from iescore import ies134
    for k in (1, 2, 3, 4):
        fp = case_fingerprint(ies134.build_case(raw=raw, abc=k))
        assert not [c for c in fp if c.endswith(".model") or c.endswith(".K_fixed")]


@needs_legacy
def test_explicit_defaults_equal_implicit_defaults_bit_for_bit(raw):
    """Writing the default model out explicitly (friction='shifrinson', slack_mode='pin') changes nothing."""
    from iescore import ies134
    case = ies134.build_case(raw=raw, abc=1)
    alt = case.copy()
    for key in ("heat", "cold"):
        setattr(alt, key, dataclasses.replace(getattr(alt, key), friction="shifrinson", slack_mode="pin", nu=None))
    assert case_fingerprint(alt) == case_fingerprint(case)
    a, b = solve_system(case, "legacy"), solve_system(alt, "legacy", SolveOptions(thermal_solver="decoupled"))
    for ra, rb in ((a.heat, b.heat), (a.cold, b.cold)):
        for k in ("m", "p", "Ts", "Tr", "q"):
            assert np.array_equal(getattr(ra, k), getattr(rb, k), equal_nan=True)
