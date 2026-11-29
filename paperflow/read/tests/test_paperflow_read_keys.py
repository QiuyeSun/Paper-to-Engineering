"""Canonical key grammar of paperflow.read (score.parse_key) and the leak check over every benchmark file."""
import json
from pathlib import Path

import pytest

from paperflow.read import score, task


@pytest.mark.parametrize("key,form,parts", [
    ("heat.supply_temperature", "global", {"carrier": "heat", "field": "supply_temperature"}),
    ("gas.compressibility", "global", {"carrier": "gas", "field": "compressibility"}),
    ("heat.pipe[7].length", "element", {"carrier": "heat", "family": "pipe", "id": "7", "field": "length"}),
    ("gas.compressor[1].compression_ratio", "element", {"family": "compressor", "id": "1"}),
    ("cold.source[chiller1].cold_output", "element", {"carrier": "cold", "family": "source", "id": "chiller1"}),
    ("electric.line[2-3].length", "element", {"family": "line", "id": "2-3"}),
    ("electric.transformer[#1].x_over_r", "element", {"family": "transformer", "id": "#1"}),
    ("coupling[p2g1].efficiency", "coupling", {"id": "p2g1", "field": "efficiency"}),
    ("operating_point[peak].total_heat_load", "operating_point", {"op": "peak", "field": "total_heat_load"}),
    ("result[power_flow].heat.source[source1].heat_output", "result",
     {"state": "power_flow", "carrier": "heat", "family": "source", "id": "source1", "field": "heat_output"}),
    ("result[base].system.iterations", "result_system", {"state": "base", "field": "iterations"}),
    ("result[base].solver.solve_time", "result_solver", {"state": "base", "field": "solve_time"}),
    ("result[step].gas.max_pressure_decrease", "result_network", {"carrier": "gas", "field": "max_pressure_decrease"}),
    ("solver.tolerance", "solver", {"field": "tolerance"}),
])
def test_core_and_extension_forms_parse_and_round_trip(key, form, parts):
    d = score.parse_key(key)
    assert d["form"] == form and all(d[k] == v for k, v in parts.items())
    assert score.make_key(d) == key


@pytest.mark.parametrize("key,why", [
    ("heat.compressor[1].length", "family"),                 # compressors are gas elements
    ("electric.node[1].p", "family"),
    ("gas.pipe[01].length", "not canonical"),
    ("coupling[Source 2].z_ratio", "not canonical"),
    ("electric.bus[ix].vm_setpoint", "not canonical"),
    ("operating_point[Peak Load].x", "snake_case"),
    ("water.pipe[1].length", "no form"),
    ("heat.pipe[1].Length", "no form"),
    ("result[pf].heat.pipe[1]", "no form"),
])
def test_bad_keys_are_rejected(key, why):
    with pytest.raises(score.KeyGrammarError, match=why):
        score.parse_key(key)


def test_non_canonical_ids_are_normalised_on_request():
    assert score.normalize_key("gas.pipe[01].length") == "gas.pipe[1].length"
    assert score.normalize_key("coupling[Source 2].z_ratio") == "coupling[source2].z_ratio"
    assert score.normalize_key("electric.bus[IX].vm_setpoint") == "electric.bus[9].vm_setpoint"
    assert score.normalize_key("electric.line[iii-2].length") == "electric.line[2-3].length"
    assert score.family("heat.pipe[7].length") == "heat.pipe[*].length"


def test_leak_check_covers_every_benchmark_file(tmp_path):
    bench = tmp_path / "benchmarks"
    (bench / "deep_case" / "nested").mkdir(parents=True)
    (bench / "deep_case" / "nested" / "deep_case_v1.json").write_text(
        json.dumps({"case_id": "deep_case_v1", "format": "toy-curated-case/1", "data": {"trap_id": "deep-trap-one"}}),
        encoding="utf-8")
    (bench / "deep_case" / "notes.txt").write_text("curated answers 1 2 3", encoding="utf-8")
    markers = task.benchmark_markers(bench)
    assert {"deep_case", "deep_case_v1", "toy-curated-case/1", "deep-trap-one"} <= set(markers)
    assert "notes" not in markers                                   # not distinctive
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.md").write_text("nothing here", encoding="utf-8")
    assert task.leak_check(work, bench)["ok"]
    assert task.leak_check(work, bench)["benchmark_files_compared"] == 2
    (work / "b.md").write_text("see deep-trap-one", encoding="utf-8")
    (work / "c.txt").write_text("curated answers 1 2 3", encoding="utf-8")     # identical to a nested file
    rep = task.leak_check(work, bench)
    assert not rep["ok"] and ("b.md", "deep-trap-one") in rep["marker_hits"]
    assert rep["identical_files"] == [("c.txt", "deep_case/notes.txt")]


def test_sandbox_files_carry_no_benchmark_marker():
    here = Path(task.HERE)
    markers = task.benchmark_markers()
    for f in ("task_text.md", "validate.py", "schema/paper_params.v1.schema.json", "schema/units.v1.json"):
        txt = (here / f).read_text(encoding="utf-8")
        assert not [m for m in markers if m in txt], f
