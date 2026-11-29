"""FIX-A (2026-11-25): checks that cannot run are 未核验, never a silent pass; class-specific independent checks for
the class-baseline outputs; the conclusion policy (未核验 -> conclusion labelled "未独立核验", fail -> blocked).

Each class check is tested twice: it passes on the real output of the registered baseline package (run once per
session in a temp copy, exactly like run_class_baseline), and it fails on a tampered copy of that output (so a check
that always passes would be caught).  The state-estimation checks use a synthetic estimate (the noise-free truth)
whose objective is derived here from the seeded noise alone, so the 70 s baseline run is not needed."""
import copy
import json
import math

import numpy as np
import pytest
from conftest import assert_envelope

from studio.mcp import class_checks as CC
from studio.mcp import envelope as E
from studio.mcp import execution as X
from studio.mcp import exec_tools as XT
from studio.mcp import ies134 as I
from studio.mcp import paths
from studio.mcp import plain as P
from studio.mcp import server as S
from studio.mcp import tools as T
from studio.mcp import verify as V

from test_mcp_exec_tools import needs_baselines, needs_exec


# --------------------------------------------------------------------------------------------- helpers
def _base_solution(carrier):
    tab = V.rows_to_table(I.reference_rows("base"))
    return I.load_case("base"), tab, V.solution_from_table(tab)[carrier]


def _by_name(checks):
    return {c["name"]: c for c in checks}


_RAW = {}


def _raw(bid, scen):
    """Full raw result of a class-baseline package (one run per session, temp copy, deleted afterwards)."""
    if (bid, scen) not in _RAW:
        tmp, _subs, _probs = XT._build_baseline_tmp(bid, scen)
        py, _how = X.exec_python()
        args = [py, "-B", str(tmp / "driver.py"), "--pkg", str(tmp / "kit" / "baselines" / bid), "--scenario", scen,
                "--root", str(tmp), "--out", str(tmp / "out.json"), "--forbid", str(paths.data_root()),
                "--forbid", str(X.method_packages_dir())]
        try:
            X.run_sandboxed(args, tmp, 600)
            out = json.loads((tmp / "out.json").read_text(encoding="utf-8"))
        finally:
            X.cleanup(tmp)
        assert out.get("ok"), out.get("error")
        _RAW[(bid, scen)] = out["result"]
    return copy.deepcopy(_RAW[(bid, scen)])


# --------------------------------------------------------------------------------------------- verdict / conclusion
def test_verdict_pass_fail_unverified_and_required_flag():
    ok = E.check("a", True, 0.0, 1.0, "-")
    bad = E.check("b", False, 2.0, 1.0, "-")
    nr = E.check("c", None, note_zh="未核验：缺字段")
    na = E.check("d", None, note_zh="不适用", required=False)
    info_bad = E.check("e", False, 3.0, 1.0, "-", required=False)
    v = E.verification([ok, na])
    assert v["verdict"] == "pass" and v["all_passed"] and v["conclusion"]["allowed"] and v["conclusion"]["label_zh"] == "已独立核验"
    v = E.verification([ok, nr])
    assert v["verdict"] == "未核验" and not v["all_passed"] and v["not_verified"] == ["c"]
    assert v["conclusion"]["allowed"] is True and v["conclusion"]["label_zh"].startswith("未独立核验")
    assert any("缺字段" in r for r in v["conclusion"]["reasons_zh"])
    v = E.verification([ok, nr, bad])
    assert v["verdict"] == "fail" and v["conclusion"]["allowed"] is False and v["failed"] == ["b"]
    v = E.verification([])
    assert v["verdict"] == "未核验" and not v["all_passed"]
    v = E.verification([ok, info_bad])                     # an informational failure never blocks
    assert v["verdict"] == "pass" and v["failed_informational"] == ["e"]
    v = E.verification([ok], ["基准包自报未收敛"])            # blockers block whatever the verdict
    assert v["verdict"] == "pass" and v["conclusion"]["allowed"] is False and v["conclusion"]["label_zh"] == "不能作为结论"


def test_refused_and_error_envelopes_never_allow_a_conclusion():
    for e in (E.refused("t", ["超出范围"]), E.error("t", "失败")):
        assert e["verification"]["conclusion"]["allowed"] is False


def test_contract_text_states_the_unverified_rule():
    assert "未独立核验" in S.INSTRUCTIONS and "不要因此拒绝" in S.INSTRUCTIONS
    assert "verdict" in (E.__doc__ or "") and "未独立核验" in (E.__doc__ or "")
    assert "未独立核验" in P._DOC_RULES_ZH


# --------------------------------------------------------------------------------------------- verify.py: no silent pass
def test_assess_empty_set_and_nonfinite_are_not_verified():
    c = V.assess("x", [], [], 1.0, "-", "空")
    assert c["passed"] is None and c["n_elements"] == 0 and "空集" in c["note_zh"]
    c = V.assess("x", [1.0, 2.0], ["a", "b"], 1.0, "-", "全部被掩去", mask=[False, False])
    assert c["passed"] is None
    c = V.assess("x", [0.1, np.nan], ["a", "b"], 1.0, "-", "部分 nan")
    assert c["passed"] is None and c["not_verified_ids"] == ["b"] and c["value"] == pytest.approx(0.1)
    c = V.assess("x", [5.0, np.nan], ["a", "b"], 1.0, "-", "nan 加超差")
    assert c["passed"] is False and c["worst"] == "a"            # a finite failure is definite
    c = V.assess("x", [np.nan, np.inf], ["a", "b"], 1.0, "-", "全部非有限")
    assert c["passed"] is None and c["n_not_verified"] == 2


def test_heat_nan_pipe_is_not_dropped_silently():
    case, spec, sol = _base_solution("heat")
    s = {k: dict(v) for k, v in sol.items() if k != "p_Pa"}        # no node pressures -> loop law
    s["m_kgs"]["H5"] = float("nan")
    ch = _by_name(V.check_thermal(case, "heat", spec, s))
    for k in ("heat.continuity", "heat.loop_law", "heat.supply_temperature", "heat.return_temperature"):
        assert ch[k]["passed"] is None, (k, ch[k])
        assert ch[k]["n_not_verified"] >= 1
    assert "H5" in ch["heat.continuity"]["not_verified_ids"] and "H5" in ch["heat.loop_law"]["not_verified_ids"]
    assert E.verification(list(ch.values()))["verdict"] == "未核验"


def test_heat_all_nan_flows_do_not_pass():
    # before FIX-A: every nan pipe residual was masked away and the hydraulic check passed with value -1
    case, spec, sol = _base_solution("heat")
    s = {k: dict(v) for k, v in sol.items()}
    s["m_kgs"] = {k: float("nan") for k in s["m_kgs"]}
    ch = _by_name(V.check_thermal(case, "heat", spec, s))
    assert all(c["passed"] is None for c in ch.values())
    assert ch["heat.hydraulic_law"]["n_not_verified"] == len(case["heat"]["pipes"])


def test_heat_nan_temperature_node_is_listed():
    case, spec, sol = _base_solution("heat")
    s = {k: dict(v) for k, v in sol.items()}
    s["Tr_degC"]["N76"] = float("nan")
    ch = _by_name(V.check_thermal(case, "heat", spec, s))
    assert ch["heat.return_temperature"]["passed"] is None and "N76" in ch["heat.return_temperature"]["not_verified_ids"]
    assert ch["heat.hydraulic_law"]["passed"] is True


def test_electric_nan_bus_and_empty_pq_set():
    case, spec, sol = _base_solution("electric")
    s = {k: dict(v) for k, v in sol.items()}
    s["Vm_pu"]["N5"] = float("nan")
    ch = _by_name(V.check_electric(case, spec, s))
    assert ch["electric.P_mismatch"]["passed"] is None and "N5" in ch["electric.P_mismatch"]["not_verified_ids"]
    spec2 = dict(spec)
    spec2[("electric", "bus_type")] = {k: (3.0 if v == 3 else 2.0) for k, v in spec[("electric", "bus_type")].items()}
    ch = _by_name(V.check_electric(case, spec2, sol))
    assert ch["electric.Q_mismatch"]["passed"] is None and ch["electric.Q_mismatch"]["n_elements"] == 0
    assert ch["electric.P_mismatch"]["passed"] is True


def test_gas_nan_flow_keeps_other_nodes_checked():
    case, spec, sol = _base_solution("gas")
    s = {k: dict(v) for k, v in sol.items()}
    s["f_m3h"]["G10"] = float("nan")
    ch = _by_name(V.check_gas(case, spec, s))
    c = ch["gas.continuity"]
    assert c["passed"] is None and "G10" in c["not_verified_ids"]
    assert c["n_not_verified"] <= 3                               # two end nodes + the pipe, not the whole network
    assert ch["gas.pipe_law"]["passed"] is None and ch["gas.slack_pressure"]["passed"] is True


# --------------------------------------------------------------------------------------------- E2-v2.1 fixes (2026-11-26)
def test_sparse_ybus_product_matches_dense_and_keeps_nan_local():
    case, spec, sol = _base_solution("electric")
    e = case["electric"]
    labels = [str(x) for x in e["bus_labels"]]
    Y = V.ybus(e)
    rng = np.random.default_rng(7)
    Vc = (1 + 0.05 * rng.standard_normal(len(labels))) * np.exp(1j * 0.1 * rng.standard_normal(len(labels)))
    assert np.allclose(V.injected_current(Y, Vc), Y @ Vc, rtol=1e-13, atol=1e-10)
    k = labels.index("N5")
    Vc[k] = np.nan
    I_ = V.injected_current(Y, Vc)
    bad = set(np.where(~np.isfinite(I_))[0])
    assert bad == set(np.nonzero(Y[:, k])[0])                    # only N5 and the buses connected to it
    assert len(bad) < 10


def test_electric_wrong_solution_with_nan_voltages_is_a_definite_failure():
    # before: the dense Ybus product turned every bus mismatch into nan, so a wrong solution with one nan voltage was
    # judged 未核验 instead of fail (E2-v2 control case K.1)
    case, spec, sol = _base_solution("electric")
    s = {k: dict(v) for k, v in sol.items()}
    s["Vm_pu"] = {k: 1.0 for k in s["Vm_pu"]}                     # flat start: violates the power balance
    for b in ("N23", "N91", "N112"):
        s["Vm_pu"][b] = float("nan")
    ch = _by_name(V.check_electric(case, spec, s))
    pm = ch["electric.P_mismatch"]
    assert pm["passed"] is False and pm["value"] > 1.0 and pm["worst"] not in ("N23", "N91", "N112")
    assert pm["not_verified_ids"][:3] == ["N23", "N91", "N112"]   # own nan values first, in case label order
    assert pm["n_not_verified"] < 20
    assert E.verification(list(ch.values()))["verdict"] == "fail"
    # a correct solution with the same nan voltages stays 未核验 (the other buses' residuals are within tolerance)
    s = {k: dict(v) for k, v in sol.items()}
    for b in ("N23", "N91", "N112"):
        s["Vm_pu"][b] = float("nan")
    pm = _by_name(V.check_electric(case, spec, s))["electric.P_mismatch"]
    assert pm["passed"] is None and pm["value"] < V.TOL["electric_MW"]


def test_not_verified_ids_list_own_nan_first_without_double_counting():
    case, spec, sol = _base_solution("electric")
    s = {k: dict(v) for k, v in sol.items()}
    s["Va_deg"]["N112"] = float("nan")
    pm = _by_name(V.check_electric(case, spec, s))["electric.P_mismatch"]
    ids = pm["not_verified_ids"]
    assert ids[0] == "N112" and len(ids) == len(set(ids)) == pm["n_not_verified"]
    # assess: causes listed first and deduplicated, extra elements of another kind next, then affected elements;
    # with more than MAX_IDS affected elements the causes are never truncated
    n = V.MAX_IDS + 30
    labels = [f"b{i}" for i in range(n)]
    c = V.assess("x", [np.nan] * n, labels, 1.0, "-", "t", causes={"自身为 nan": ["b70", "b5"]},
                 extra_bad={"管道为 nan": ["p1"]})
    assert c["not_verified_ids"][:3] == ["b70", "b5", "p1"] and len(c["not_verified_ids"]) == V.MAX_IDS
    assert c["n_not_verified"] == n + 1 and c["passed"] is None


def test_gas_nan_pressure_lists_the_nodes():
    case, spec, sol = _base_solution("gas")
    s = {k: dict(v) for k, v in sol.items()}
    for nd in ("N48", "N92"):
        s["P_gauge_kPa"][nd] = float("nan")
    ch = _by_name(V.check_gas(case, spec, s))
    pl = ch["gas.pipe_law"]
    assert pl["passed"] is None and pl["not_verified_ids"][:2] == ["N48", "N92"]
    assert any(i.startswith("G") for i in pl["not_verified_ids"][2:])
    assert ch["gas.continuity"]["passed"] is True


def test_thermal_nan_flow_listed_in_temperature_checks():
    case, spec, sol = _base_solution("heat")
    s = {k: dict(v) for k, v in sol.items()}
    s["m_kgs"]["H5"] = float("nan")
    s["Ts_degC"]["N60"] = float("nan")
    ch = _by_name(V.check_thermal(case, "heat", spec, s))
    for k in ("heat.supply_temperature", "heat.return_temperature"):
        ids = ch[k]["not_verified_ids"]
        assert ids[0] == "N60" and "H5" in ids[:3] and len(ids) == len(set(ids)), (k, ids)


# --------------------------------------------------------------------------------------------- E2-v2.2 fix (2026-11-26)
# A missing element (an id absent from a field) is handled like a nan value: only the equations that touch it become
# uncomputable, a finite residual above tolerance elsewhere is still a definite failure, and the missing ids come first.
# Before: any missing element skipped the whole electric / thermal check (and the gas pipe law), so a wrong solution
# that also omitted one element dropped from fail to 未核验 (allowed with a label).
def _drop(sol, field, eid):
    s = {k: dict(v) for k, v in sol.items()}
    del s[field][eid]
    return s


def test_electric_missing_bus_keeps_the_failure_and_lists_the_bus_first():
    case, spec, sol = _base_solution("electric")
    flat = {k: dict(v) for k, v in sol.items()}
    flat["Vm_pu"] = {k: 1.0 for k in flat["Vm_pu"]}               # wrong: flat start
    ch = _by_name(V.check_electric(case, spec, _drop(flat, "Vm_pu", "N5")))
    pm = ch["electric.P_mismatch"]
    assert pm["passed"] is False and pm["value"] > 1.0 and pm["worst"] != "N5"
    assert pm["not_verified_ids"][0] == "N5" and pm["n_not_verified"] < 10
    assert "electric.power_mismatch" not in ch
    assert E.verification(list(ch.values()))["verdict"] == "fail"
    # the correct solution with the same bus missing: 未核验, the bus listed first, only its neighbours affected
    ch = _by_name(V.check_electric(case, spec, _drop(sol, "Va_deg", "N5")))
    for k in ("electric.P_mismatch", "electric.Q_mismatch"):
        c = ch[k]
        assert c["passed"] is None and c["not_verified_ids"][0] == "N5", (k, c)
        assert c["value"] < V.TOL["electric_MW"] and len(c["not_verified_ids"]) == len(set(c["not_verified_ids"]))
        assert "缺失" in c["note_zh"]
    assert E.verification(list(ch.values()))["verdict"] == "未核验"


def test_missing_ids_are_listed_before_nan_ids():
    case, spec, sol = _base_solution("electric")
    s = _drop(sol, "Vm_pu", "N91")
    s["Va_deg"]["N23"] = float("nan")
    pm = _by_name(V.check_electric(case, spec, s))["electric.P_mismatch"]
    assert pm["not_verified_ids"][:2] == ["N91", "N23"] and pm["n_not_verified"] == len(pm["not_verified_ids"])
    c = V.assess("x", [np.nan, np.nan, 0.0, np.nan], ["a", "b", "c", "d"], 1.0, "-", "t", causes={"nan": ["b"]},
                 extra_bad={"其他 nan": ["p1"]}, missing={"缺失": ["d", "p2"]})
    assert c["not_verified_ids"] == ["d", "p2", "b", "p1", "a"] and c["n_not_verified"] == 5 and c["passed"] is None
    c = V.assess("x", [5.0, np.nan], ["a", "b"], 1.0, "-", "t", missing={"缺失": ["b"]})
    assert c["passed"] is False and c["not_verified_ids"] == ["b"]   # finite failure elsewhere stays a failure


def test_gas_missing_pipe_and_node():
    case, spec, sol = _base_solution("gas")
    wrong = {k: dict(v) for k, v in sol.items()}
    wrong["f_m3h"] = {k: 1.1 * v for k, v in wrong["f_m3h"].items()}
    ch = _by_name(V.check_gas(case, spec, _drop(wrong, "f_m3h", "G10")))
    assert ch["gas.continuity"]["passed"] is False and ch["gas.continuity"]["not_verified_ids"][0] == "G10"
    assert ch["gas.pipe_law"]["passed"] is False and ch["gas.pipe_law"]["not_verified_ids"][0] == "G10"
    ch = _by_name(V.check_gas(case, spec, _drop(sol, "f_m3h", "G10")))
    c = ch["gas.continuity"]
    assert c["passed"] is None and c["not_verified_ids"][0] == "G10" and c["n_not_verified"] <= 3
    assert ch["gas.pipe_law"]["passed"] is None and ch["gas.pipe_law"]["not_verified_ids"] == ["G10"]
    assert ch["gas.slack_pressure"]["passed"] is True
    ch = _by_name(V.check_gas(case, spec, _drop(sol, "P_gauge_kPa", "N48")))
    pl = ch["gas.pipe_law"]
    assert pl["passed"] is None and pl["not_verified_ids"][0] == "N48"
    assert all(i.startswith("G") for i in pl["not_verified_ids"][1:]) and len(pl["not_verified_ids"]) > 1
    assert ch["gas.continuity"]["passed"] is True and ch["gas.slack_pressure"]["passed"] is True
    slack = str(case["gas"]["nodes"][int(case["gas"]["slack"])]["label"])
    sp = _by_name(V.check_gas(case, spec, _drop(sol, "P_gauge_kPa", slack)))["gas.slack_pressure"]
    assert sp["passed"] is None and sp["not_verified_ids"] == [slack]


def test_thermal_missing_pipe_and_node():
    case, spec, sol = _base_solution("heat")
    wrong = {k: dict(v) for k, v in sol.items() if k != "p_Pa"}
    wrong["m_kgs"] = {k: 1.2 * v for k, v in wrong["m_kgs"].items()}
    ch = _by_name(V.check_thermal(case, "heat", spec, _drop(wrong, "m_kgs", "H5")))
    assert "heat.network" not in ch
    assert ch["heat.continuity"]["passed"] is False and ch["heat.continuity"]["not_verified_ids"][0] == "H5"
    assert E.verification(list(ch.values()))["verdict"] == "fail"
    ch = _by_name(V.check_thermal(case, "heat", spec, _drop({k: v for k, v in sol.items() if k != "p_Pa"}, "m_kgs", "H5")))
    for k in ("heat.continuity", "heat.loop_law", "heat.supply_temperature", "heat.return_temperature"):
        assert ch[k]["passed"] is None and ch[k]["not_verified_ids"][0] == "H5", (k, ch[k]["not_verified_ids"][:4])
    ch = _by_name(V.check_thermal(case, "heat", spec, _drop(sol, "Tr_degC", "N76")))
    assert ch["heat.return_temperature"]["passed"] is None and ch["heat.return_temperature"]["not_verified_ids"][0] == "N76"
    assert ch["heat.hydraulic_law"]["passed"] is True
    assert E.verification(list(ch.values()))["verdict"] == "未核验"


def test_whole_field_absent_stays_unverified():
    case, spec, sol = _base_solution("electric")
    s = {k: dict(v) for k, v in sol.items() if k != "Va_deg"}
    ch = V.check_electric(case, spec, s)
    assert [c["name"] for c in ch] == ["electric.power_mismatch"] and ch[0]["passed"] is None
    case, spec, sol = _base_solution("heat")
    ch = V.check_thermal(case, "heat", spec, {k: dict(v) for k, v in sol.items() if k != "m_kgs"})
    assert [c["name"] for c in ch] == ["heat.network"] and ch[0]["passed"] is None
    case, spec, sol = _base_solution("gas")
    ch = _by_name(V.check_gas(case, spec, {"P_gauge_kPa": dict(sol["P_gauge_kPa"])}))
    assert ch["gas.continuity"]["passed"] is None and ch["gas.pipe_law"]["passed"] is None
    assert ch["gas.slack_pressure"]["passed"] is True


def test_contract_tool_wrong_solution_missing_one_bus_is_fail_not_labelled():
    tab = V.rows_to_table(I.reference_rows("base"))
    sol = V.solution_from_table(tab)["electric"]
    wrong = {"Vm_pu": {k: 1.0 for k in sol["Vm_pu"]}, "Va_deg": dict(sol["Va_deg"])}
    del wrong["Vm_pu"]["N5"]
    e = T.verify_ies134_solution({"electric": wrong}, "base")
    v = e["verification"]
    assert v["verdict"] == "fail" and e["status"] == "warning" and v["conclusion"]["allowed"] is False
    good = {k: dict(sol[k]) for k in ("Vm_pu", "Va_deg")}
    del good["Vm_pu"]["N5"]
    v = T.verify_ies134_solution({"electric": good}, "base")["verification"]
    assert v["verdict"] == "未核验" and v["conclusion"]["allowed"] is True


def test_unrun_required_gate_check_makes_the_verdict_unverified():
    ok = E.check("a", True, 0.0, 1.0, "-")
    gate_none = E.check("identity.matches_validation_record", None, note_zh="未核验：验证记录早于改动")
    gate_ok = E.check("identity.entry", True)
    gate_bad = E.check("identity.executed_code", False)
    v = E.verification([ok], [], gate_checks=[gate_ok])
    assert v["verdict"] == "pass" and v["conclusion"]["label_zh"] == "已独立核验"
    v = E.verification([ok], [], gate_checks=[gate_ok, gate_none])
    assert v["verdict"] == "未核验" and not v["all_passed"] and v["not_verified"] == ["identity.matches_validation_record"]
    assert v["not_verified_gate"] == ["identity.matches_validation_record"] and v["n_failed"] == 0 and v["n_checks"] == 1
    assert v["conclusion"]["allowed"] is True and v["conclusion"]["label_zh"].startswith("未独立核验")
    assert any("验证记录早于改动" in r for r in v["conclusion"]["reasons_zh"])
    v = E.verification([ok], [], gate_checks=[E.check("g", None, required=False)])     # out of scope: listed only
    assert v["verdict"] == "pass"
    # passed = False stays a blocker (the caller passes it), not a verification failure
    v = E.verification([ok], ["身份或数据保护检查未通过：identity.executed_code"], gate_checks=[gate_bad, gate_none])
    assert v["verdict"] == "未核验" and v["n_failed"] == 0 and v["conclusion"]["allowed"] is False
    assert v["conclusion"]["label_zh"] == "不能作为结论"
    e = E.envelope("t", {"x_MW": 1.0}, checks=[ok], gate_checks=[gate_none])
    assert e["verification"]["verdict"] == "未核验" and not e["verification"]["all_passed"]


def test_verify_tool_partial_solution_is_not_reported_as_all_satisfied():
    case, spec, sol = _base_solution("heat")
    sub = {"m_kgs": dict(sol["m_kgs"]), "Ts_degC": dict(sol["Ts_degC"]), "Tr_degC": dict(sol["Tr_degC"])}
    sub["m_kgs"]["H7"] = float("nan")
    e = assert_envelope(T.verify_ies134_solution({"heat": sub}, "base"), status="warning")
    v = e["verification"]
    assert v["verdict"] == "未核验" and "全部网络方程在容差内成立" not in e["message_zh"]
    assert e["message_zh"].startswith("未核验") and "H7" in e["message_zh"]
    assert v["conclusion"]["allowed"] is True and v["conclusion"]["label_zh"].startswith("未独立核验")


def test_verify_tool_full_solution_passes():
    _case, _spec, sol = _base_solution("electric")
    e = assert_envelope(T.verify_ies134_solution({"electric": {"Vm_pu": sol["Vm_pu"], "Va_deg": sol["Va_deg"]}}, "base"), status="ok")
    assert e["verification"]["verdict"] == "pass" and e["verification"]["conclusion"]["label_zh"] == "已独立核验"


def test_stored_references_still_pass_every_check():
    for key in I.SUITE_KEYS:
        tab = V.rows_to_table(I.reference_rows(key))
        v = E.verification(V.check_solution(I.load_case(key), tab, V.solution_from_table(tab)))
        assert v["verdict"] == "pass", (key, v["summary_zh"])


# --------------------------------------------------------------------------------------------- class checks
def _verdict(checks):
    return E.verification(checks)["verdict"]


@needs_exec
@needs_baselines
def test_islanded_checks_pass_and_detect_tampering():
    res = _raw("power_flow.islanded", "I1_islanded")
    ch = _by_name(CC.baseline_checks("power_flow.islanded", "I1_islanded", res))
    assert all(c["passed"] is True for c in ch.values()) and _verdict(list(ch.values())) == "pass"
    bad = copy.deepcopy(res)
    bad["results"]["frequency_Hz"][0] += 0.01
    ch = _by_name(CC.baseline_checks("power_flow.islanded", "I1_islanded", bad))
    assert ch["islanded.droop_P_f_law"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["droop_unit_P_MW"][0] += 0.5                  # power no longer balanced
    ch = _by_name(CC.baseline_checks("power_flow.islanded", "I1_islanded", bad))
    assert ch["islanded.P_balance"]["passed"] is False


@needs_exec
@needs_baselines
def test_continuation_checks_pass_and_detect_tampering():
    res = _raw("other.stability", "L1_loadability")
    ch = _by_name(CC.baseline_checks("other.stability", "L1_loadability", res))
    for k in ("stability.curve_P_balance", "stability.curve_Q_balance", "stability.load_scaling_law",
              "stability.generator_sharing_law", "stability.nose_is_curve_maximum",
              "stability.jacobian_singular_value_recomputed", "stability.nose_extended_jacobian_singular",
              "stability.gas_continuity_along_curve"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    assert ch["stability.heat_along_curve"]["passed"] is None and ch["stability.heat_along_curve"]["required"]
    bad = copy.deepcopy(res)
    bad["results"]["lambda_max_1"] += 0.01
    assert _by_name(CC.baseline_checks("other.stability", "L1_loadability", bad))["stability.nose_is_curve_maximum"]["passed"] is False
    bad = copy.deepcopy(res)
    ni = res["metadata"]["nose_index"]
    bad["results"]["bus_Vm_pu"][ni][50] *= 1.01
    ch = _by_name(CC.baseline_checks("other.stability", "L1_loadability", bad))
    assert ch["stability.curve_P_balance"]["passed"] is False or ch["stability.curve_Q_balance"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["minimum_Jacobian_singular_value_1"][3] *= 1.1
    assert _by_name(CC.baseline_checks("other.stability", "L1_loadability", bad))[
        "stability.jacobian_singular_value_recomputed"]["passed"] is False


@needs_exec
@needs_baselines
def test_transient_gas_checks_pass_and_detect_tampering():
    res = _raw("gas_net.dynamic", "D1_gas_step")
    ch = _by_name(CC.baseline_checks("gas_net.dynamic", "D1_gas_step", res))
    for k in ("gas_dynamic.initial_steady_continuity", "gas_dynamic.initial_line_pack", "gas_dynamic.mass_conservation",
              "gas_dynamic.final_steady_continuity"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    assert ch["gas_dynamic.transient_trajectory"]["passed"] is None and _verdict(list(ch.values())) == "未核验"
    bad = copy.deepcopy(res)
    ids = bad["results"]["line_pack_ids"]
    j = ids.index("total")
    for row in bad["results"]["line_pack_kg"][100:]:
        row[j] += 1.0                                             # 1 kg appears from nowhere
    assert _by_name(CC.baseline_checks("gas_net.dynamic", "D1_gas_step", bad))["gas_dynamic.mass_conservation"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["node_pressure_kPa_gauge"][0][20] += 0.05      # initial state off the steady solution
    assert _by_name(CC.baseline_checks("gas_net.dynamic", "D1_gas_step", bad))[
        "gas_dynamic.initial_steady_continuity"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["node_pressure_kPa_gauge"][-1][20] += 0.05     # end state moves in the last step: not stationary
    c = _by_name(CC.baseline_checks("gas_net.dynamic", "D1_gas_step", bad))["gas_dynamic.final_steady_continuity"]
    assert c["passed"] is None and "未达稳态" in c["note_zh"]


@needs_exec
@needs_baselines
@pytest.mark.parametrize("bid", ["heat_net.dynamic", "heat_net.quasi_dynamic"])
def test_dynamic_heat_checks_pass_and_detect_tampering(bid):
    res = _raw(bid, "D2_heat_step")
    ch = _by_name(CC.baseline_checks(bid, "D2_heat_step", res))
    for k in (f"{bid}.initial_state.heat.continuity", f"{bid}.initial_state.heat.supply_temperature",
              f"{bid}.hydraulic_continuity", f"{bid}.loop_pressure_balance", f"{bid}.initial_energy_balance"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    assert ch[f"{bid}.transient_trajectory"]["passed"] is None
    bad = copy.deepcopy(res)
    bad["results"]["pipe_mass_flow_kg_s"][300][40] += 1.0
    assert _by_name(CC.baseline_checks(bid, "D2_heat_step", bad))[f"{bid}.hydraulic_continuity"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["source_heat_MW"][0][1] += 0.5
    assert _by_name(CC.baseline_checks(bid, "D2_heat_step", bad))[f"{bid}.initial_energy_balance"]["passed"] is False


@needs_exec
@needs_baselines
def test_coupled_dynamic_checks():
    res = _raw("mef_dynamic", "D3_coupled_step")
    ch = _by_name(CC.baseline_checks("mef_dynamic", "D3_coupled_step", res))
    for k in ("mef_dynamic.initial_state_matches_scenario", "mef_dynamic.initial_gas_steady_continuity"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    for k in ("mef_dynamic.electric_network", "mef_dynamic.heat_network"):  # Vm only / Ts only: stated, required
        assert ch[k]["passed"] is None and ch[k]["required"] and ch[k]["note_zh"].startswith("未核验")
    bad = copy.deepcopy(res)
    bad["results"]["gas_node_pressure_kPa"][0][10] += 0.01
    assert _by_name(CC.baseline_checks("mef_dynamic", "D3_coupled_step", bad))[
        "mef_dynamic.initial_state_matches_scenario"]["passed"] is False


@needs_exec
@needs_baselines
def test_probabilistic_checks_pass_and_detect_tampering():
    res = _raw("probabilistic", "P1_uncertain")
    ch = _by_name(CC.baseline_checks("probabilistic", "P1_uncertain", res))
    for k in ("probabilistic.quantile_order", "probabilistic.moment_quantile_bounds",
              "probabilistic.boundary_fixed_outputs", "probabilistic.slack_gas_inflow_variance_bound"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    assert ch["probabilistic.sample_count"]["required"] is False         # cumulant method: no Monte Carlo samples
    assert ch["probabilistic.distribution_vs_monte_carlo"]["passed"] is None
    bad = copy.deepcopy(res)
    st = bad["results"]["gas_node_pressure_kPa_gauge"]
    st["q05"][5] = st["q50"][5] + 1.0
    assert _by_name(CC.baseline_checks("probabilistic", "P1_uncertain", bad))["probabilistic.quantile_order"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["bus_voltage_magnitude_pu"]["population_std"][0] = 1e-3   # slack bus voltage cannot vary
    assert _by_name(CC.baseline_checks("probabilistic", "P1_uncertain", bad))["probabilistic.boundary_fixed_outputs"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["slack_gas_inflow_kg_s"]["population_std"][0] *= 0.5
    assert _by_name(CC.baseline_checks("probabilistic", "P1_uncertain", bad))[
        "probabilistic.slack_gas_inflow_variance_bound"]["passed"] is False


@needs_baselines
def test_state_estimation_checks_on_synthetic_estimate():
    sid = "S1_measure"
    meas = CC.table(sid, "measurements.csv")
    truth = np.array([float(x["true_value"]) for x in meas])
    sigma = np.array([float(x["sigma"]) for x in meas])
    seed0 = int(CC.scenario(sid)["sampling"]["seed_start"])
    tab = V.rows_to_table(I.reference_rows("base"))
    case = I.load_case("base")
    bl = [str(x) for x in case["electric"]["bus_labels"]]
    hl = [str(n["label"]) for n in case["heat"]["nodes"]]
    pl = [str(p["label"]) for p in case["heat"]["pipes"]]
    draws = [0, 1, 2]
    ele = np.array([x["carrier"] == "electric" for x in meas])
    Je, Jh = [], []
    for d in draws:                                   # estimate = truth  =>  J = sum of squared standard normals
        n = np.random.Generator(np.random.PCG64(seed0 + d)).standard_normal(len(truth))
        Je.append(float((n[ele] ** 2).sum())); Jh.append(float((n[~ele] ** 2).sum()))
    row = lambda q, ids, f=lambda v: v: [f(tab[q][i]) for i in ids]
    res = {"draw_ids": draws, "ids": {"electric_bus": bl, "heat_node": hl, "heat_pipe": pl},
           "results": {"voltage_magnitude_pu": [row(("electric", "Vm"), bl)] * 3,
                       "voltage_angle_rad": [row(("electric", "Va"), bl, math.radians)] * 3,
                       "supply_temperature_degC": [row(("heat", "Ts"), hl)] * 3,
                       "pipe_mass_flow_kg_s": [row(("heat", "m_kgs"), pl)] * 3,
                       "objective_electric_J_1": Je, "objective_heat_J_1": Jh}}
    ch = _by_name(CC.baseline_checks("other.state_estimation", sid, res))
    for k in ("state_estimation.objective_recomputed", "state_estimation.heat_junction_continuity",
              "state_estimation.heat_loop_balance", "state_estimation.heat_supply_transport"):
        assert ch[k]["passed"] is True, (k, ch[k]["note_zh"])
    assert ch["state_estimation.chi_square_consistency"]["passed"] is not None
    bad = copy.deepcopy(res)
    bad["results"]["objective_heat_J_1"][1] *= 1.01
    assert _by_name(CC.baseline_checks("other.state_estimation", sid, bad))["state_estimation.objective_recomputed"]["passed"] is False
    bad = copy.deepcopy(res)
    bad["results"]["pipe_mass_flow_kg_s"] = [list(r) for r in res["results"]["pipe_mass_flow_kg_s"]]
    bad["results"]["pipe_mass_flow_kg_s"][2][30] += 2.0
    ch = _by_name(CC.baseline_checks("other.state_estimation", sid, bad))
    assert ch["state_estimation.heat_junction_continuity"]["passed"] is False


@needs_baselines
def test_distribution_check_marks_other_carriers_out_of_scope():
    _case, _spec, sol = _base_solution("electric")
    labels = list(sol["Vm_pu"])
    res = {"results": {"Vm_pu": [sol["Vm_pu"][l] for l in labels], "Va_deg": [sol["Va_deg"][l] for l in labels]},
           "identifiers": {"bus_labels": labels}}
    ch = CC.baseline_checks("power_flow.distribution", "base", res)
    assert _verdict(ch) == "pass"
    assert all(c["required"] is False for c in ch if c["name"].split(".")[0] in ("gas", "heat", "cold"))
    res["results"]["Vm_pu"][7] = float("nan")
    assert _verdict(CC.baseline_checks("power_flow.distribution", "base", res)) == "未核验"


def test_unreadable_output_is_unverified_not_an_exception():
    for bid, scen in (("power_flow.islanded", "I1_islanded"), ("other.stability", "L1_loadability"),
                      ("gas_net.dynamic", "D1_gas_step"), ("probabilistic", "P1_uncertain"),
                      ("other.state_estimation", "S1_measure"), ("mef_dynamic", "D3_coupled_step")):
        ch = CC.baseline_checks(bid, scen, {"results": {}})
        assert ch and all(c["passed"] is None for c in ch), bid
        assert _verdict(ch) == "未核验"


# --------------------------------------------------------------------------------------------- contract policy end to end
@needs_exec
@needs_baselines
def test_failed_class_check_blocks_the_conclusion(monkeypatch):
    real = CC.baseline_checks
    def tampered(bid, scen, res):
        return real(bid, scen, res) + [E.check("injected.failure", False, 1.0, 0.0, "-", None, "测试注入的失败项")]
    monkeypatch.setattr(CC, "baseline_checks", tampered)
    e = assert_envelope(XT.run_class_baseline("power_flow.islanded", "I1_islanded"), status="warning")
    assert e["verification"]["verdict"] == "fail" and e["verification"]["conclusion"]["allowed"] is False
    assert "不能作为结论" in e["message_zh"]


@needs_exec
@needs_baselines
def test_unverified_class_output_is_returned_with_label_not_refused():
    e = assert_envelope(XT.run_class_baseline("other.stability", "L1_loadability"), status="warning")
    v = e["verification"]
    assert e["result"]["executed"] and v["verdict"] == "未核验" and v["conclusion"]["allowed"] is True
    assert "stability.heat_along_curve" in v["not_verified"]
    assert "未独立核验" in e["message_zh"] and "不能作为结论" not in e["message_zh"]
    assert e["result"]["outputs"]["scalars"] or e["result"]["outputs"]["results"]      # numbers are returned


@needs_exec
@needs_baselines
def test_direct_variant_can_request_raw_class_checks():
    out = P.run_class_baseline_raw("power_flow.islanded", "I1_islanded", with_checks=True)
    assert out["ok"] and {c["name"] for c in out["checks"]} >= {"islanded.P_balance", "islanded.droop_P_f_law"}
    assert "verdict" not in out                                  # the direct variant forms no overall verdict
    assert "checks" not in P.run_class_baseline_raw("power_flow.islanded", "I1_islanded")
