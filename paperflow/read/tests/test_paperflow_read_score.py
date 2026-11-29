"""Scorer of paperflow.read: synthetic generic reference (always) and the Barry Island adapter (when the benchmark
exists).  Strata, gate, power dimensions, lenient aliases, conflicting values and semantic result matching."""
import copy
import json
from pathlib import Path

import pytest

from paperflow.read import references, score

FIX = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture()
def good():
    return json.loads((FIX / "mini_extraction_good.json").read_text(encoding="utf-8"))


@pytest.fixture()
def ref():
    return references.load(str(FIX / "mini_reference.json"))


def test_generic_reference_loads_in_canonical_form(ref):
    assert ref["format"] == "paperflow-reference/2" and len(ref["items"]) == 22
    assert ref["items"]["heat.pipe[1].length"]["availability"] == "table"
    assert ref["items"]["coupling[chp1].heat_node"]["stratum"] == "topology_roles"
    assert ref["results"][0]["state"] == "peak" and ref["states"]["peak"]["kind"] == "energy_flow"


def test_perfect_extraction(good, ref):
    rep = score.score(good, ref)
    t = rep["totals"]
    assert (t["tp"], t["wrong"], t["spurious"], t["fn"]) == (18, 0, 0, 0)
    assert t["precision"] == t["recall"] == t["value_accuracy"] == 1.0
    assert (t["figure_total"], t["figure_tp"]) == (2, 0)              # figure-only values were marked missing
    assert (t["not_in_paper"], t["flagged"], t["fabricated"]) == (2, 2, 0)
    assert t["candidates"] == 1 and t["candidates_equal"] == 1        # density 1000 candidate equals the curated value
    s = rep["strata"]
    assert (s["table_cells"]["tp"], s["text_scalars"]["tp"]) == (12, 6)
    assert s["topology_roles"]["figure_total"] == 1
    d = {r["key"]: r for r in rep["details"]}
    assert d["heat.specific_heat"]["outcome"] == "tp" and d["heat.pipe[3].diameter"]["outcome"] == "tp"
    # the only reference result (7 iterations) is not extracted: the coverage rule fails the gate on that stratum
    assert rep["gate"]["failures"] == ["reported_results: 0 of 1 text-available reference item(s) found"]
    g = copy.deepcopy(good)
    g["reported_results"] = [{"id": "r1", "quantity": "iterations", "element": "system", "operating_point": "peak",
                              "value": {"value": 7, "unit": "1", "status": "extracted"}}]
    assert score.score(g, ref)["gate"]["ok"]


def test_errors_are_counted(good, ref):
    bad = copy.deepcopy(good)
    heat = bad["networks"]["heat"]
    heat["tables"]["pipes"]["rows"][1]["fields"]["length"]["value"] = 81           # wrong
    heat["tables"]["pipes"]["rows"].append(copy.deepcopy(heat["tables"]["pipes"]["rows"][0]))
    heat["tables"]["pipes"]["rows"][-1]["id"] = "4"                                 # spurious row: 4 fields
    del heat["global_parameters"]["load_outlet_temperature"]                        # fn
    heat["global_parameters"]["ambient_temperature"] = {"value": 10, "unit": "°C", "status": "extracted",
                                                        "source": None}             # fabricated
    rep = score.score(bad, ref)
    t = rep["totals"]
    assert (t["wrong"], t["spurious"], t["fn"], t["fabricated"]) == (1, 4, 1, 1)
    assert t["tp"] == 16
    assert t["precision"] == round(16 / 21, 4) and t["recall"] == round(16 / 18, 4)
    assert rep["per_family"]["heat.pipe[*].length"]["wrong"] == 1
    assert rep["strata"]["table_cells"]["spurious"] == 4
    assert not rep["gate"]["ok"] and rep["gate"]["failures"][0].startswith("fabricated 1")


def test_ids_and_lenient_alias_is_flagged_not_counted():
    assert [score.canon_id(x) for x in ("01", "IX", "bus vii", "Source 2", "CHP1", "Node 5", "P2G-1", "Compressor 1")] == \
        ["1", "9", "7", "source2", "chp1", "5", "p2g1", "compressor1"]
    assert score.field_name("Cp", ("specific_heat",)) == "specific_heat"
    assert score.field_name("lambda", ("heat_transfer_coefficient",)) == "heat_transfer_coefficient"
    doc = {"networks": {"heat": {"present": True, "global_parameters": {
        "return_temperature": {"value": 40, "unit": "°C", "status": "extracted"}}}},
        "coupling_devices": [], "operating_points": [], "solver": {"parameters": {}}}
    ref = {"items": {"heat.load_outlet_temperature": {"value": 313.15, "unit": "K", "availability": "text"}}}
    rep = score.score(doc, ref)
    assert rep["totals"]["tp"] == 0 and rep["totals"]["fn"] == 1
    assert rep["lenient_alias_flags"][0]["reference_key"] == "heat.load_outlet_temperature"
    assert rep["lenient_alias_flags"][0]["value_equal"] is True


def test_power_is_split_into_electric_and_thermal():
    def one(unit, ref_unit):
        doc = {"networks": {}, "coupling_devices": [{"id": "CHP 1", "type": "chp", "parameters": {
            "p_electric": {"value": 0.6, "unit": unit, "status": "extracted"}}}], "operating_points": [],
            "solver": {"parameters": {}}}
        ref = {"items": {"coupling[chp1].p_electric": {"value": 0.6, "unit": ref_unit, "availability": "text"}}}
        return score.score(doc, ref)["totals"]["tp"]
    assert one("MW", "MWe") == 1 and one("MWe", "MW") == 1 and one("kWe", "MWe") == 0
    assert one("MWth", "MWe") == 0 and one("MWe", "MWth") == 0 and one("MW", "MWth") == 1


def test_conflicting_values_under_one_key_fail_the_gate(good, ref):
    g = copy.deepcopy(good)
    g["coupling_devices"].append({"id": "chp-1", "type": "CHP", "parameters": {"heat_to_power_ratio": {
        "value": 1.3, "unit": "1", "status": "extracted"}}})                       # same canonical id chp1
    rep = score.score(g, ref)
    assert rep["conflicting_values"][0]["key"] == "coupling[chp1].heat_to_power_ratio"
    assert not rep["gate"]["ok"] and "two different values" in rep["gate"]["failures"][0]


def test_topology_roles_are_scored_and_gated():
    ref = {"items": {"coupling[source1].role": {"value": "electric_slack", "unit": None, "availability": "table",
                                                "stratum": "topology_roles"},
                     "coupling[source2].role": {"value": "heat_slack", "unit": None, "availability": "table"},
                     "coupling[source3].role": {"value": "non_slack", "unit": None, "availability": "table"},
                     "heat.source_nodes": {"value": ["1", "31", "32"], "unit": None, "availability": "table",
                                           "vtype": "id"}}}

    def doc(r1, r2, r3, nodes):
        devs = [{"id": f"Source {i}", "type": "chp", "parameters": {"role": {"value": r, "unit": None,
                                                                             "status": "extracted"}}}
                for i, r in ((1, r1), (2, r2), (3, r3))]
        return {"networks": {"heat": {"present": True, "global_parameters": {"source_nodes": {
            "value": nodes, "unit": None, "status": "extracted"}}}}, "coupling_devices": devs,
            "operating_points": [], "solver": {"parameters": {}}}
    rep = score.score(doc("electricity slack busbar", "heat slack node", "PV", [32, 1, "31"]), ref)
    assert rep["strata"]["topology_roles"]["tp"] == 4 and rep["gate"]["ok"]
    rep = score.score(doc("heat slack", "electric slack", "non-slack", [1, 11, 31]), ref)
    assert rep["strata"]["topology_roles"]["wrong"] == 3 and not rep["gate"]["ok"]


def test_reported_results_match_on_semantics(good, ref):
    g = copy.deepcopy(good)
    g["reported_results"] = [{"id": "r1", "quantity": "iterations", "element": "system", "operating_point": "peak",
                              "value": {"value": 7, "unit": "1", "status": "extracted"}}]
    assert score.score(g, ref)["reported_results"]["found"] == 1
    g["reported_results"][0]["quantity"] = "total_cost"                            # same value, other quantity
    rr = score.score(g, ref)["reported_results"]
    assert rr["found"] == 0 and rr["rows"][0]["value_only_match"] == ["reported_results[0].value"]
    two = {"items": {}, "states": {"pf": {"kind": "power_flow"}, "od": {"kind": "optimal_dispatch"}},
           "results": [{"key": "result[pf].electric.generator[source2].p", "value": 0.5, "unit": "MWe", "state": "pf"},
                       {"key": "result[od].electric.generator[source2].p", "value": 0.4983, "unit": "MWe",
                        "state": "od"}]}
    doc = {"networks": {}, "coupling_devices": [], "solver": {"parameters": {}},
           "operating_points": [{"id": "peak_pf", "kind": "power_flow", "description": "", "parameters": {}},
                                {"id": "dispatch", "kind": "optimal_dispatch", "description": "", "parameters": {}}],
           "reported_results": [{"id": "x", "quantity": "Source 2 electrical output", "operating_point": "dispatch",
                                 "value": {"value": 0.5, "unit": "MW", "status": "extracted"}}]}
    rows = {r["key"]: r for r in score.score(doc, two)["reported_results"]["rows"]}
    assert rows["result[od].electric.generator[source2].p"]["outcome"] == "wrong"   # right element, wrong state value
    assert rows["result[pf].electric.generator[source2].p"]["outcome"] == "fn"


def test_generic_loader_rejects_bad_keys_and_normalises_ids(tmp_path):
    bench = tmp_path / "benchmarks" / "toy_case"
    bench.mkdir(parents=True)
    good_ref = {"reference": "toy_case", "items": [
        {"key": "gas.pipe[01].length", "value": 3, "unit": "km", "kind": "table"},
        {"key": "coupling[CHP 1].role", "value": "gas_slack", "unit": None, "kind": "text"}],
        "reported_results": [{"key": "result[base].solver.iterations", "value": 4, "unit": "1", "state": "base"}]}
    (bench / "paperflow_reference.json").write_text(json.dumps(good_ref), encoding="utf-8")
    r = references.load_generic(bench / "paperflow_reference.json")
    assert set(r["items"]) == {"gas.pipe[1].length", "coupling[chp1].role"}
    assert {x["as"] for x in r["key_normalized"]} == {"gas.pipe[1].length", "coupling[chp1].role"}
    assert references.generic_references(tmp_path / "benchmarks") == {"toy_case": bench / "paperflow_reference.json"}
    bad = dict(good_ref, items=[{"key": "gas.valve[1].length", "value": 1, "unit": "m", "kind": "table"},
                                {"key": "heat.pipe[1].length", "value": 1, "unit": "m", "kind": "picture"}])
    (bench / "paperflow_reference.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="2 invalid"):
        references.load_generic(bench / "paperflow_reference.json")


@pytest.mark.skipif(not references.BARRY.is_file(), reason="Barry benchmark file absent")
def test_barry_reference_and_a_perfect_extraction():
    r = references.load("barry_liu2016")
    items = r["items"]
    assert sum(1 for k in items if k.startswith("heat.pipe[")) == 32 * 6
    av = {}
    for v in items.values():
        av[v["availability"]] = av.get(v["availability"], 0) + 1
    assert av["not_in_paper"] == 4 and av["figure"] >= 28              # Fig. 10 loads, Fig. 11 lines, source buses
    assert items["coupling[source3].heat_to_power_ratio"]["value"] == pytest.approx(1 / 0.79)
    assert items["coupling[source2].p_condensing"]["value"] == 0.6 and items["coupling[source2].p_condensing"]["unit"] == "MWe"
    assert items["coupling[source1].role"]["value"] == "electric_slack"
    assert items["coupling[source2].role"]["value"] == "heat_slack"
    assert items["heat.source_nodes"]["value"] == ["1", "31", "32"]
    assert r["aliases"]["electric.bus[9].vm_setpoint"] == "coupling[source1].vm_setpoint"
    assert sum(1 for x in r["results"] if x["availability"] == "text") == 15
    for k in list(items) + [x["key"] for x in r["results"]]:
        score.parse_key(k)                                              # every key is in the grammar
    heat_pipes = [{"id": k.split("[")[1].split("]")[0], "fields": {}} for k in items
                  if k.startswith("heat.pipe[") and k.endswith(".length")]
    for row in heat_pipes:
        for f in ("from_node", "to_node", "length", "diameter", "heat_transfer_coefficient", "roughness"):
            it = items[f"heat.pipe[{row['id']}].{f}"]
            row["fields"][f] = {"value": it["value"], "unit": it["unit"], "status": "extracted"}
    doc = {"networks": {"heat": {"present": True, "tables": {"pipes": {"element_type": "pipe", "rows": heat_pipes}}}},
           "coupling_devices": [], "operating_points": [], "solver": {"parameters": {}}}
    rep = score.score(doc, r)
    fam = rep["per_family"]["heat.pipe[*].length"]
    assert (fam["tp"], fam["wrong"], fam["fn"]) == (32, 0, 0)
    assert rep["totals"]["precision"] == 1.0 and rep["strata"]["table_cells"]["tp"] == 192
