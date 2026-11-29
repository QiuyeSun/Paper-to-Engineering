"""IES134 tools: scenarios, references with units, engine runs with independent checks, refusals, verifier."""
import copy

import pytest
from conftest import assert_envelope

from studio.mcp import ies134 as I
from studio.mcp import tools as T
from studio.mcp import verify as V


def test_list_scenarios():
    e = assert_envelope(T.list_ies134_scenarios(), status="ok")
    keys = [c["key"] for c in e["result"]["steady_conditions"]]
    assert keys == list(I.SUITE_KEYS)
    shared = {s["key"] for s in e["result"]["class_baseline_scenarios"]}
    assert {"D1_gas_step", "I1_islanded", "S1_measure"} <= shared
    base = e["result"]["steady_conditions"][0]
    assert e["units"]["steady_conditions[*].reference.V_min"] == "p.u."
    assert abs(base["reference"]["V_min"] - 0.9757478663314995) < 1e-12


def test_reference_units_and_traps():
    e = assert_envelope(T.get_ies134_reference("base", "heat", "m"))
    q = e["result"]["quantities"]["m"]
    assert q["unit"] == "t/h" and e["units"]["quantities.m.values.*"] == "t/h"
    assert any("t/h" in n for n in e["result"]["notes_zh"])
    e = assert_envelope(T.get_ies134_reference("base", "gas", "P_gauge", element_ids=["N62", "N77", "XX"]), status="warning")
    vals = e["result"]["quantities"]["P_gauge"]["values"]
    assert vals["N62"] == 300.0 and abs(vals["N77"] - 282.67492970042315) < 1e-9
    assert e["result"]["missing_element_ids"] == ["XX"]
    assert any("绝对压力" in n for n in e["result"]["notes_zh"])


def test_reference_is_verified_independently():
    e = T.get_ies134_reference("load_2.0", "electric", "Vm")
    checks = {c["name"]: c for c in e["verification"]["checks"]}
    assert e["verification"]["all_passed"] and e["verification"]["n_checks"] == 13
    assert checks["electric.P_mismatch"]["value"] < 1e-6 and checks["electric.P_mismatch"]["unit"] == "MW"
    assert checks["heat.supply_temperature"]["unit"] == "K"
    assert e["provenance"]["sources"][0]["sha256"]


def test_reference_refuses_dynamic_scenario():
    e = assert_envelope(T.get_ies134_reference("D1_gas_step", "gas"), status="refused")
    # a tool-coverage limit (steady references only), not a model mismatch: 未判定, refusal_kind coverage
    assert e["result"] is None and e["applicability"]["status"] == "未判定"
    assert e["applicability"]["refusal_kind"] == "coverage"


@pytest.mark.parametrize("key", ["base", "load_1.5", "ill_topo", "ill_weak", "init_far"])
def test_run_converges_and_verifies(key):
    e = assert_envelope(T.run_ies134_powerflow(key), status="ok")
    v = e["verification"]
    assert v["all_passed"] and v["n_failed"] == 0 and v["contract_self_check"]["passed"]
    names = {c["name"]: c for c in v["checks"]}
    assert names["matches_stored_reference"]["value"] <= 1e-6
    assert names["gas.pipe_law"]["value"] < 1e-6
    assert e["units"]["ranges.V_min"] == "p.u." and e["units"]["ranges.P_gas_min_kPa"] == "kPa"
    assert e["provenance"]["engine"]["name"] == "iescore" and e["provenance"]["engine"]["source_tree_sha256"]


def test_run_ill_init_is_flagged_not_silent():
    e = assert_envelope(T.run_ies134_powerflow("ill_init"), status="warning")
    checks = {c["name"]: c for c in e["verification"]["checks"]}
    failed = {n for n, c in checks.items() if c["passed"] is False}
    assert "electric.converged" in failed
    # FIX-A: the diverged electric state is nan, so its mismatch cannot be evaluated: 未核验 with the bus ids, never a
    # pass (before FIX-A a nan residual was reported as a failed value); the run as a whole still fails
    pm = checks["electric.P_mismatch"]
    assert pm["passed"] is None and pm["n_not_verified"] > 0 and pm["not_verified_ids"]
    assert e["verification"]["verdict"] == "fail" and e["verification"]["conclusion"]["allowed"] is False
    assert "不能作为结论" in e["message_zh"]


@pytest.mark.parametrize("lf", [3.0, 0.3, 2.01])
def test_run_out_of_range_is_refused(lf):
    e = assert_envelope(T.run_ies134_powerflow(load_factor=lf), status="refused")
    assert e["result"] is None and e["applicability"]["reasons_zh"]


def test_run_custom_load_factor_inside_range():
    e = assert_envelope(T.run_ies134_powerflow(load_factor=1.3, include_state=True), status="ok")
    assert e["applicability"]["status"] == "有条件适用"
    assert "matches_stored_reference" not in {c["name"] for c in e["verification"]["checks"]}
    assert e["units"]["state.gas.P_gauge_kPa.*"] == "kPa"
    assert e["verification"]["contract_self_check"]["passed"]


def test_run_dynamic_scenario_refused():
    e = assert_envelope(T.run_ies134_powerflow("D1_gas_step"), status="refused")
    # a steady engine asked for a dynamic scenario: a genuine model mismatch
    assert e["applicability"]["status"] == "不适用" and e["applicability"]["refusal_kind"] == "model_mismatch"


def test_out_of_range_load_is_model_mismatch_and_bad_solution_is_coverage():
    e = assert_envelope(T.run_ies134_powerflow(load_factor=3.0), status="refused")
    assert e["applicability"]["status"] == "不适用" and e["applicability"]["refusal_kind"] == "model_mismatch"
    e = assert_envelope(T.verify_ies134_solution({"electric": {"Vm": {"N1": 1.0}}}, "base"), status="refused")
    assert e["applicability"]["status"] == "未判定" and e["applicability"]["refusal_kind"] == "coverage"


def _ref_solution(key="base"):
    return V.solution_from_table(V.rows_to_table(I.reference_rows(key)))


def test_verify_accepts_reference_solution_and_converts_units():
    ref = _ref_solution()
    sol = {"electric": {"Vm_pu": ref["electric"]["Vm_pu"], "Va_deg": ref["electric"]["Va_deg"]},
           "gas": {"P_gauge_MPa": {k: v / 1000 for k, v in ref["gas"]["P_gauge_kPa"].items()},
                   "f_m3h": ref["gas"]["f_m3h"]},
           "heat": {"m_t_h": {k: v * 3.6 for k, v in ref["heat"]["m_kgs"].items()},
                    "Ts_degC": ref["heat"]["Ts_degC"], "Tr_degC": ref["heat"]["Tr_degC"]}}
    e = assert_envelope(T.verify_ies134_solution(sol, "base"), status="ok")
    assert e["verification"]["all_passed"]
    assert len(e["result"]["unit_conversions_zh"]) == 2
    assert "heat.loop_law" in {c["name"] for c in e["verification"]["checks"]}   # no p given -> loop residual


def test_verify_detects_perturbations_with_location():
    ref = _ref_solution()
    case = I.load_case("base")
    bus = case["electric"]["bus_labels"][49]
    e_sol = copy.deepcopy({"Vm_pu": ref["electric"]["Vm_pu"], "Va_deg": ref["electric"]["Va_deg"]})
    e_sol["Vm_pu"][bus] += 0.002
    e = assert_envelope(T.verify_ies134_solution({"electric": e_sol}), status="warning")
    pm = {c["name"]: c for c in e["verification"]["checks"]}["electric.P_mismatch"]
    assert pm["passed"] is False and pm["value"] > 1.0 and pm["unit"] == "MW" and pm["worst"]
    g = {"P_gauge_kPa": {k: v + 101.325 for k, v in ref["gas"]["P_gauge_kPa"].items()}, "f_m3h": ref["gas"]["f_m3h"]}
    e = T.verify_ies134_solution({"gas": g})
    names = {c["name"]: c for c in e["verification"]["checks"]}
    assert names["gas.slack_pressure"]["passed"] is False and names["gas.pipe_law"]["passed"] is False
    h = {"m_kgs": {k: v * 3.6 for k, v in ref["heat"]["m_kgs"].items()}, "Ts_degC": ref["heat"]["Ts_degC"],
         "Tr_degC": ref["heat"]["Tr_degC"]}
    e = T.verify_ies134_solution({"heat": h})
    assert {c["name"]: c for c in e["verification"]["checks"]}["heat.continuity"]["passed"] is False


def test_verify_rejects_unitless_fields():
    ref = _ref_solution()
    e = assert_envelope(T.verify_ies134_solution({"gas": {"P": ref["gas"]["P_gauge_kPa"]}}), status="refused")
    assert "单位" in e["message_zh"]


def test_verify_partial_solution_marks_not_checkable():
    ref = _ref_solution()
    vm = dict(ref["electric"]["Vm_pu"]); vm.pop(next(iter(vm)))
    e = T.verify_ies134_solution({"electric": {"Vm_pu": vm, "Va_deg": ref["electric"]["Va_deg"]}})
    assert e["verification"]["n_not_checkable"] >= 1 and not e["verification"]["all_passed"]


def test_no_writes_into_data_root(tmp_path):
    from studio.mcp import paths
    root = paths.data_root()
    before = {p: p.stat().st_mtime_ns for p in (root / "kit" / "ies134").rglob("*") if p.is_file()}
    T.run_ies134_powerflow("load_0.8")
    after = {p: p.stat().st_mtime_ns for p in (root / "kit" / "ies134").rglob("*") if p.is_file()}
    assert before == after
