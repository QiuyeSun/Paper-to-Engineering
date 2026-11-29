"""READ-FIX regressions of the scorer: an op named like the reference op returns (no endless alias loop); reported
results are matched by state first (a swapped before/after value is wrong, never TP); qualified quantities keep
their name and a count never converts to '%'; keys without a vocabulary name are unscorable, not FN; a device or
element the paper names once maps to the reference's only one; a load's return and outlet temperature are one
field; an empty extraction fails the gate; the score names the reference file's sha256.  The Zhu cases need the
removable benchmark directory cases/benchmarks/zhu2021_pcmp.  No model calls."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from paperflow.read import references, score

FIX = Path(__file__).resolve().parent / "fixtures"
REPO = Path(__file__).resolve().parents[3]
HAVE_ZHU = "zhu2021_pcmp" in references.generic_references()
zhu = pytest.mark.skipif(not HAVE_ZHU, reason="cases/benchmarks/zhu2021_pcmp absent (removable)")


def P(value, unit, status="extracted"):
    return {"value": value, "unit": unit, "status": status}


def doc(**kw):
    d = {"networks": {}, "coupling_devices": [], "operating_points": [], "solver": {"parameters": {}},
         "reported_results": []}
    d.update(kw)
    return d


def R(op, element, quantity, value, unit, method="proposed"):
    return {"id": f"{op}:{element}:{quantity}", "quantity": quantity, "element": element, "operating_point": op,
            "method": method, "value": P(value, unit)}


@zhu
def test_an_op_named_like_the_reference_op_returns():
    """The frozen d442bd10 scorer never returned here (cands[k] extended with a generator over itself)."""
    code = ("import sys; sys.path.insert(0, %r)\n"
            "from paperflow.read import score, references\n"
            "d = {'networks': {}, 'coupling_devices': [], 'reported_results': [], 'solver': {'parameters': {}},\n"
            "     'operating_points': [{'id': 'base', 'kind': 'energy_flow', 'parameters': {'compression_ratio':\n"
            "         {'value': 1.2551, 'unit': '1', 'status': 'extracted'}}}]}\n"
            "s = score.score(d, references.load('zhu2021_pcmp'))\n"
            "print(s['details'][[x['key'] for x in s['details']].index('operating_point[base].compression_ratio')]['outcome'])\n"
            % str(REPO))
    p = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.strip() == "tp", p.stderr[-400:]


@zhu
def test_results_state_first_then_value():
    ref = references.load("zhu2021_pcmp")
    ops = [{"id": "baseline", "kind": "energy_flow", "description": "Integrated energy flow before heat-load increase",
            "parameters": {}},
           {"id": "heat_increase", "kind": "energy_flow",
            "description": "Integrated energy flow after node 13 heat-load increase", "parameters": {}},
           {"id": "gas_only", "kind": "energy_flow", "description": "Isolated gas subsystem comparison",
            "parameters": {}}]
    res = [R("baseline", "electric.bus[30]", "p", 2.3853, "pu"), R("heat_increase", "electric.bus[30]", "p", 3.7075, "pu"),
           R("gas_only", "gas.node[2]", "pressure", 4.494, "bar"),
           R("gas_only", "gas.node[2]", "pressure", 4.493, "bar", method="Ref. [19]"),
           R("baseline", "system", "iterations", 55, "1", method="method of Ref. [19]")]
    s = score.score(doc(operating_points=ops, reported_results=res), ref)
    assert s["reported_results"]["op_map"] == {"baseline": "base", "heat_increase": "heat_load_step",
                                               "gas_only": "gas_standalone"}
    rows = {r["key"]: r["outcome"] for r in s["reported_results"]["rows"]}
    assert rows["result[base].electric.bus[30].p"] == rows["result[heat_load_step].electric.bus[30].p"] == "tp"
    assert rows["result[gas_standalone].gas.node[2].pressure"] == "tp"
    assert rows["result[gas_standalone_ref19].gas.node[2].pressure"] == "tp"
    assert rows["result[base_ref19].solver.iterations"] == "tp" and rows["result[base].solver.iterations"] == "fn"
    sw = copy.deepcopy(res)                                             # before/after swapped between the two ops
    sw[0]["value"]["value"], sw[1]["value"]["value"] = 3.7075, 2.3853
    rows = {r["key"]: r["outcome"] for r in score.score(doc(operating_points=ops, reported_results=sw),
                                                        ref)["reported_results"]["rows"]}
    assert rows["result[base].electric.bus[30].p"] == rows["result[heat_load_step].electric.bus[30].p"] == "wrong"


def test_qualified_quantities_and_counts_versus_percent():
    assert score.result_quantity("iteration_reduction") == "iteration_reduction"
    assert score.result_quantity("max_pressure_decrease") == "max_pressure_decrease"
    assert score.result_quantity("n_iter") == "iterations" and score.result_quantity("solve_time") == "time"
    units = score.Units(score._default_file("units.v1.json"))
    ok, why = score.compare({"value": 55, "unit": "1"}, {"value": 52.7, "unit": "%"}, units, 1e-4)
    assert not ok and "%" in why and "5500" not in why
    assert score.compare({"value": 0.5, "unit": "1"}, {"value": 50, "unit": "%"}, units, 1e-4)[0] is False


def test_operating_point_parameter_names():
    """A vocabulary field behind its owner's name maps to the field; a qualified name stays whole, so the 'before'
    and 'after' values of one op never collide on one key (blind run fixzhu_r2 had initial_/increased_heat_load)."""
    assert score.op_field("compressor_compression_ratio") == "compression_ratio"
    assert score.op_field("node_13_heat_load") == "node13_heat_load"
    assert score.op_field("initial_heat_load") != score.op_field("increased_heat_load")
    d = doc(operating_points=[{"id": "step", "kind": "energy_flow", "description": "", "parameters": {
        "initial_heat_load": P(1, "MWth"), "increased_heat_load": P(2, "MWth")}}])
    s = score.score(d, references.load(str(FIX / "mini_reference.json")))
    assert s["conflicting_values"] == []


def test_one_to_one_op_mapping_by_distinctive_words():
    stab = {"base": {"case": "base", "method": None, "kind": "energy_flow", "tokens": {"base", "before", "integrated"}},
            "step": {"case": "step", "method": None, "kind": "energy_flow", "tokens": {"after", "increase", "step"}}}
    ops = [{"id": "baseline", "kind": "energy_flow", "tokens": {"baseline", "before", "heat", "load", "increase"}},
           {"id": "later", "kind": "energy_flow", "tokens": {"later", "after", "increase", "heat"}}]
    assert score.map_ops(ops, stab) == {"baseline": "base", "later": "step"}
    assert score.state_of("base", "Ref. [19]", {"base": stab["base"]}) is None
    assert score.state_of("base", "proposed", {"base": stab["base"]}) == "base"


@zhu
def test_vocabulary_names_unscorable_keys_and_single_devices():
    ref = references.load("zhu2021_pcmp")
    d = doc(networks={"heat": {"present": True, "global_parameters": {}, "tables": {"loads": {
        "element_type": "load", "rows": [{"id": "1", "fields": {"heat_load": P(50000, "W"),
                                                              "output_temperature": P(40, "°C")}},
                                         {"id": "2", "fields": {"heat_load": P(50000, "W"),
                                                              "return_temperature": P(40, "°C")}}]}}},
        "gas": {"present": True, "global_parameters": {"gas_temperature": P(None, None, "missing")}, "tables": {}}},
        coupling_devices=[{"id": "CHP", "type": "CHP", "connections": {"bus": P(30, None), "heat_node": P(14, None)},
                           "parameters": {}},
                          {"id": "compressor", "type": "gas turbine driven compressor", "connections": {},
                           "parameters": {"control_mode": P("constant compression ratio", None)}}],
        solver={"parameters": {"method": P("Newton-Raphson", None)}})
    s = score.score(d, ref)
    det = {x["key"]: x["outcome"] for x in s["details"]}
    assert det["heat.load[1].return_temperature"] == det["heat.load[2].return_temperature"] == "tp"
    assert det["solver.method"] == "tp" and det["gas.gas_temperature"] == "flagged"
    assert det["coupling[chp1].bus"] == det["coupling[chp1].heat_node"] == "tp"
    assert det["gas.compressor[1].control_mode"] == "tp"                 # same name as the reference: scored
    assert det["gas.compressor[1].drive"] == "unscorable"                # no vocabulary name, not extracted
    assert det["gas.loop_count"] == det["solver.convergence_criterion"] == "unscorable"
    assert not [x for x in s["details"] if x["outcome"] == "spurious" and "chp" in x["key"]]
    assert {"extraction": "coupling[chp]", "reference": "coupling[chp1]"} in s["single_element_aliases"]
    assert s["reference_sha256"] == ref["built_from"]["sha256"]


def test_an_empty_extraction_fails_the_gate():
    ref = references.load(str(FIX / "mini_reference.json"))
    s = score.score(doc(), ref)
    assert not s["gate"]["ok"] and any(f.startswith("table_cells: 0 of") for f in s["gate"]["failures"])
    good = json.loads((FIX / "mini_extraction_good.json").read_text(encoding="utf-8"))
    for c in good["networks"].values():
        for t in (c.get("tables") or {}).values():
            for r in t.get("rows") or []:
                for f in r["fields"].values():
                    f.update(value=None, status="missing")
    assert not score.score(good, ref)["gate"]["ok"]
