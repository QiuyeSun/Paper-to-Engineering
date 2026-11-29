"""Method-library tools: envelope, applicability decisions, provenance, record-consistency checks."""
from conftest import assert_envelope

from studio.mcp import applicability as AP
from studio.mcp import envelope as E
from studio.mcp import tools as T


def test_search_with_problem_excludes_not_applicable():
    e = assert_envelope(T.search_methods("天然气管网暂态仿真 管存", problem_class="gas_net", mode="dynamic",
                                         carriers=["gas"], network="ies134", top_k=5))
    r = e["result"]
    assert r["ranked"] and len(r["ranked"]) <= 5
    assert all(it["applicability"] in ("适用", "有条件适用") for it in r["ranked"])
    assert r["excluded_not_applicable"], "the gas query has recorded non-applicable methods (e.g. 5399VUWE)"
    assert all(x["applicability"] == "不适用" and x["reasons_zh"] for x in r["excluded_not_applicable"])
    assert all(it["mode"] != "steady" for it in r["ranked"]), "steady methods cannot answer a dynamic question"
    for it in r["ranked"]:
        assert it["model_applicability"] == it["applicability"]
        assert it["execution_eligibility"] in AP.EXEC_STATUSES
        assert it["comparative_performance"] in AP.PERF_STATUSES
    # eligible implementations rank before not-eligible ones among equally applicable methods
    order = [(AP.ORDER[it["applicability"]], AP.EXEC_ORDER[it["execution_eligibility"]]) for it in r["ranked"]]
    assert order == sorted(order)
    assert e["verification"]["contract_self_check"]["passed"]
    assert e["provenance"]["sources"][0]["sha256"] and len(e["provenance"]["sources"][0]["sha256"]) == 64
    assert any("管存" in g or "linepack" in g for g in r["glossary_groups_used"])


def test_search_without_problem_warns():
    e = assert_envelope(T.search_methods("孤岛 下垂 微网"), status="warning")
    assert e["applicability"]["status"] == "未判定"
    assert "未判断适用性" in e["message_zh"]


def test_search_bad_problem_is_error():
    assert_envelope(T.search_methods("潮流", problem_class="weather"), status="error")


def test_card_failed_reproduction_is_not_eligible_but_not_physically_excluded():
    # 24K9YII4: tier failed (1/8 targets), IES134 adapted, verdict disadvantage.  The three statuses are separate:
    # execution not eligible; model only conditionally applicable (adaptation), NOT "不适用"; performance disadvantage.
    e = assert_envelope(T.get_method_card("24K9YII4", problem_class="gas_net", mode="steady", carriers=["gas"],
                                          network="ies134", intended_use="compute"), status="warning")
    a = e["applicability"]
    assert a["execution_eligibility"]["status"] == "not_eligible"
    assert any("tier=failed" in r for r in a["execution_eligibility"]["reasons_zh"])
    assert a["model_applicability"]["status"] == "有条件适用" and a["status"] == "有条件适用"
    assert not any("tier" in r for r in a["model_applicability"]["reasons_zh"]), "model status must not use tier"
    assert a["comparative_performance"]["status"] == "disadvantage"
    assert a["blocking_zh"] == ["execution_eligibility"] and a["callable_for_compute"] is False
    assert "执行资格未通过" in e["message_zh"] and "模型不适用" not in e["message_zh"]
    ev = e["evidence"]
    assert ev["tier"] == "failed" and ev["reproduction"]["n"] == 8 and ev["reproduction"]["n_ok"] == 1
    assert ev["ies134"]["verdict"] == "disadvantage" and ev["ies134"]["adaptations_zh"]
    assert ev["comparison_baseline"]["id"] == "iescore_newton"
    assert e["provenance"]["paper"]["doi"] == "10.1021/ie050755k"
    names = {c["name"]: c for c in e["verification"]["checks"]}
    assert names["score_arithmetic"]["passed"] and names["ies134_verdict_matches_record"]["passed"]
    assert e["verification"]["contract_self_check"]["passed"]


def test_worse_than_baseline_is_still_applicable_and_callable():
    # WWQCZZ8S: reproduced (B), IES134 adapted, verdict disadvantage, registered method package
    e = assert_envelope(T.check_applicability("WWQCZZ8S", problem_class="mef_steady", mode="steady",
                                              carriers=["electric", "heat"], network="ies134"), status="ok")
    r = e["result"]
    assert r["comparative_performance"]["status"] == "disadvantage"
    assert r["model_applicability"]["status"] == "有条件适用"          # adaptation, not the verdict
    assert not any("不及基准" in x for x in r["model_applicability"]["reasons_zh"])
    assert r["execution_eligibility"]["status"] == "eligible" and r["callable_for_compute"] is True
    assert e["verification"]["contract_self_check"]["passed"]


def test_information_condition_is_only_a_label():
    # tier B / C reproductions are execution-eligible exactly like tier A
    from studio.mcp import library as L
    for key in ("WWQCZZ8S", "8HQM34H2"):
        a = AP.execution_eligibility(L.record(key), AP.normalise_problem(network="ies134"))
        assert a["status"] == "eligible", (key, a)


def test_card_reference_use_is_not_refused():
    e = assert_envelope(T.get_method_card("24K9YII4"), status="ok")
    assert e["applicability"]["status"] == "未判定" and e["result"]["dossier_excerpt_zh"]


def test_card_unknown_key_is_error():
    assert_envelope(T.get_method_card("NOSUCHKEY"), status="error")


def test_check_applicability_cases():
    # steady method asked for a dynamic problem
    e = assert_envelope(T.check_applicability("2EIPM6T6", problem_class="power_flow", mode="dynamic",
                                              carriers=["electric"], network="ies134"))
    assert e["result"]["decision"] == "不适用" and any("mode=steady" in r for r in e["result"]["reasons_zh"])
    assert e["result"]["blocking_zh"][0] == "model_applicability"
    # electric-only method asked for gas
    e = T.check_applicability("XL4A3Z97", carriers=["gas"], network="ies134")
    assert e["result"]["decision"] == "不适用"
    # IES134 migration recorded as not applicable (assumptions violated by IES134)
    e = T.check_applicability("5399VUWE", carriers=["gas"], network="ies134")
    assert e["result"]["decision"] == "不适用" and any("applicable=no" in r for r in e["result"]["reasons_zh"])
    for k in ("execution_eligibility", "model_applicability", "comparative_performance"):
        assert k in e["result"] and k in e["applicability"]
    assert e["verification"]["contract_self_check"]["passed"]


def test_applicability_rules_unit():
    rec = {"tier": "reproduced", "mode": "steady", "carriers": ["electric", "gas"], "class": "mef_steady",
           "ies134": {"applicable": "yes", "verdict": "parity"}}
    p = AP.normalise_problem("mef_steady", "steady", ["electric", "gas"], "ies134")
    assert AP.assess(rec, p)["status"] == "适用"
    p2 = AP.normalise_problem("mef_steady", "steady", ["electric", "gas", "heat"], "ies134")
    a = AP.assess(rec, p2)
    assert a["status"] == "有条件适用" and any("heat" in r for r in a["reasons_zh"])
    assert AP.assess(rec, None)["status"] == "未判定"
    # the three statuses do not imply one another
    failed = dict(rec, tier="failed", repro={"n_ok": 1, "n": 8})
    a = AP.assess(failed, p)
    assert a["status"] == "适用" and a["execution_eligibility"]["status"] == "not_eligible"
    worse = dict(rec, ies134={"applicable": "yes", "verdict": "disadvantage"})
    a = AP.assess(worse, p)
    assert a["status"] == "适用" and a["comparative_performance"]["status"] == "disadvantage"
    assert a["execution_eligibility"]["status"] == "eligible" and a["callable_for_compute"]
    assert AP.normalise_problem("gas_net.dynamic")["mode"] == "dynamic"


def test_problem_classes_and_baseline():
    e = assert_envelope(T.list_problem_classes())
    ids = {c["id"] for c in e["result"]["classes"]}
    assert {"gas_net.dynamic", "power_flow.islanded", "mef_steady"} <= ids
    assert e["verification"]["contract_self_check"]["passed"]
    reg = {c["name"]: c["passed"] for c in e["verification"]["checks"]}
    assert reg["registry_vs_packages"] is True                   # no class marked to_build while its package exists
    assert e["verification"]["verdict"] == "pass"
    b = assert_envelope(T.get_class_baseline("gas_net.dynamic"))
    item = b["result"]["baselines"][0]
    assert item["newton"] == "no" and item["package"] and item["package"]["validated"]
    names = {c["name"]: c["passed"] for c in b["verification"]["checks"]}
    assert names["gas_net.dynamic.package_interface"] is True
    assert names["gas_net.dynamic.registry_status"] is True      # registry says built, package exists
    assert any(s["path"].endswith("baseline.py") and s["sha256"] for s in b["provenance"]["sources"])
    assert_envelope(T.get_class_baseline("nosuch"), status="error")


def test_contract_self_check_flags_unitless_numbers():
    e = E.envelope("t", {"a_kPa": 1.0, "mystery": 2.0}, units={})
    assert e["status"] == "warning"
    assert e["verification"]["contract_self_check"]["numeric_fields_without_unit"] == ["mystery"]


# ------------------------------------------------------------------ the IES134 not-applicable field and its cause
def _own_problem(rec, mode=None):
    car = [{"cooling": "cold"}.get(c, c) for c in (rec.get("carriers") or [])]
    return AP.normalise_problem(rec.get("class"), mode or rec.get("mode"), car, "ies134", "compute")


def test_not_applicable_field_is_never_counted_twice():
    # until the cause derivation, ies134.applicable=no / verdict=not_applicable made a method both model-'不适用'
    # and execution-'not_eligible' (21 reproduced/partial methods in the library-wide split).  Now one cause, one status.
    from studio.mcp import library as L
    from studio.mcp import na_cause as N
    n = 0
    for key, rec in L.methods().items():
        if not N.flagged(rec):
            continue
        p = _own_problem(rec)
        if not p or AP.problem_errors(p):
            continue
        n += 1
        a = AP.assess(rec, p, L.adaptations_zh(L.run_records(key)[1]))
        mo, ex = a["model_applicability"]["status"], a["execution_eligibility"]["status"]
        nc = N.for_problem(rec, p)
        assert nc["cause"] in N.CAUSES and nc["evidence_zh"], key
        assert not (mo == "不适用" and ex == "not_eligible" and rec["tier"] in ("reproduced", "partial")), key
        if nc["cause"] == "assumption_violated":
            assert mo == "不适用" and ex in ("conditional", "not_eligible"), key
        elif nc["cause"] == "no_ies134_run":
            assert ex == "not_eligible" and mo != "不适用", key
        elif nc["cause"] == "capability_missing":
            assert mo == "有条件适用" and ex in ("conditional", "not_eligible"), key
            assert any("capability_missing" in r for r in a["model_applicability"]["reasons_zh"]), key
    assert n >= 22


def test_capability_missing_and_ran_no_advantage_depend_on_the_problem():
    # 7IKDWSDE: steady degraded adaptation converged on IES134 (slower than NR), D1 transient not implemented
    e = assert_envelope(T.check_applicability("7IKDWSDE", problem_class="gas_net", mode="dynamic", carriers=["gas"],
                                              network="ies134"))
    r = e["result"]
    assert (r["execution_eligibility"]["status"], r["model_applicability"]["status"],
            r["comparative_performance"]["status"]) == ("not_eligible", "有条件适用", "not_compared")
    assert r["callable_for_compute"] is False
    assert r["method_scope"]["not_applicable_cause"]["cause"] == "capability_missing"
    e = assert_envelope(T.check_applicability("7IKDWSDE", problem_class="gas_net", mode="steady", carriers=["gas"],
                                              network="ies134"))
    r = e["result"]
    assert (r["execution_eligibility"]["status"], r["model_applicability"]["status"],
            r["comparative_performance"]["status"]) == ("eligible", "有条件适用", "disadvantage")
    assert r["callable_for_compute"] is True and r["comparative_performance"]["baseline"]["id"] == "iescore_newton"
    assert r["method_scope"]["not_applicable_cause"]["cause"] == "ran_no_advantage"


def test_no_run_blocks_execution_only_and_assumption_blocks_model_only():
    e = T.check_applicability("Q47KAQ6J", problem_class="gas_net", mode="dynamic", carriers=["gas"], network="ies134")
    r = e["result"]
    assert r["execution_eligibility"]["status"] == "not_eligible" and r["model_applicability"]["status"] == "有条件适用"
    assert r["blocking_zh"] == ["execution_eligibility"]
    e = T.check_applicability("5399VUWE", problem_class="gas_net", mode="steady", carriers=["gas"], network="ies134")
    r = e["result"]
    assert r["model_applicability"]["status"] == "不适用" and r["execution_eligibility"]["status"] == "conditional"
    assert r["blocking_zh"] == ["model_applicability"]
    nc = r["method_scope"]["not_applicable_cause"]
    assert nc["cause"] == "assumption_violated" and nc["source"] == "reviewed_override" and nc["assumption_scope"] == "all"


def test_not_applicable_field_alone_is_not_a_model_reason():
    p = AP.normalise_problem("gas_net", "steady", ["gas"], "ies134")
    bare = {"tier": "reproduced", "mode": "steady", "carriers": ["gas"], "class": "gas_net", "repro": {"n_ok": 1, "n": 1},
            "ies134": {"applicable": "no", "verdict": "not_applicable"}}
    a = AP.assess(bare, p)
    assert a["model_applicability"]["status"] == "有条件适用"          # no stated assumption: from metadata only
    assert a["execution_eligibility"]["status"] == "not_eligible"      # no run was produced
    stated = dict(bare, ies134=dict(bare["ies134"], summary_zh="原网络含回路，不满足方法假设。"))
    a = AP.assess(stated, p)
    assert a["model_applicability"]["status"] == "不适用" and a["execution_eligibility"]["status"] == "conditional"
    ran = dict(bare, ies134=dict(bare["ies134"], summary_zh="三个工况均收敛，但没有稳态优势。",
                                 weaknesses_zh=["现有实现不能完成D1暂态。"]))
    a = AP.assess(ran, p)
    assert a["model_applicability"]["status"] == "有条件适用" and a["execution_eligibility"]["status"] == "conditional"


def test_reviewed_overrides_are_valid():
    from studio.mcp import library as L
    from studio.mcp import na_cause as N
    ov = N.overrides()
    assert ov, "override table present"
    for key, v in ov.items():
        rec = L.record(key)
        assert rec and N.flagged(rec), key
        assert v.get("reason_zh"), key
        assert v.get("cause", "assumption_violated") in N.CAUSES
        assert N.derive(rec)["source"] == "reviewed_override"


def test_cooling_records_cover_cold():
    a = AP.model_applicability({"mode": "steady", "carriers": ["cooling"], "class": "heat_net", "ies134": {}},
                               AP.normalise_problem("heat_net", "steady", ["cold"], "other"))
    assert a["status"] == "适用", a


def test_steady_reassignment_requires_the_steady_run_to_cover_the_asked_carrier():
    # 58K68ZF8: gas method whose only steady IES134 adaptation ran on the heat/cold water networks
    e = assert_envelope(T.check_applicability("58K68ZF8", problem_class="gas_net", mode="steady", carriers=["gas"],
                                              network="ies134"))
    r = e["result"]
    assert r["method_scope"]["not_applicable_cause"]["cause"] == "no_ies134_run"
    assert r["execution_eligibility"]["status"] == "not_eligible"


def test_raw_not_applicable_verdict_is_labelled_neutrally():
    res = T.search_methods("非等温 气网 暂态 管壁传热", top_k=50)["result"]
    items = list(res["ranked"]) + list(res.get("excluded_not_applicable") or [])
    assert items
    for it in items:
        assert it.get("ies134_verdict_zh") != "不适用"
