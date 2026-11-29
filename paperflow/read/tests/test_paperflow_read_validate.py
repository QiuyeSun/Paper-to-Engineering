"""Deterministic validator of paperflow.read on a synthetic mini paper (no model calls, no real paper text)."""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from paperflow.read import mineru, validate

FIX = Path(__file__).resolve().parent / "fixtures"
PKG = Path(__file__).resolve().parent.parent


@pytest.fixture()
def paper(tmp_path):
    d = tmp_path / "paper"
    mineru.write_paper_files(FIX / "mini_paper", d)
    return d


@pytest.fixture()
def good():
    return json.loads((FIX / "mini_extraction_good.json").read_text(encoding="utf-8"))


def codes(rep, kind="errors"):
    return sorted({e["code"] for e in rep[kind]})


def test_good_extraction_is_valid(paper, good):
    rep = validate.validate(good, paper)
    assert rep["ok"], rep["errors"]
    s = rep["stats"]
    assert s["quotes_failed"] == 0 and s["numbers_failed"] == 0
    assert s["by_status"]["missing"] == 3 and s["by_status"]["candidate"] == 1
    assert codes(rep, "warnings") == ["expression_rounded"]          # 1.1765 = 1/0.85 rounded
    assert {m["path"] for m in rep["missing"]} == {
        "networks.heat.global_parameters.ambient_temperature",
        "networks.heat.tables.nodes.rows[0].fields.heat_load",
        "coupling_devices[0].connections.heat_node"}
    assert all(m.get("listed") for m in rep["missing"])
    assert [c["path"] for c in rep["candidates"]] == ["networks.heat.global_parameters.density"]
    t = {r["table"]: r for r in rep["tables"]}["networks.heat.tables.pipes"]
    assert t["paper_table"]["data_rows"] == 3 and t["rows"] == 3


def test_wrong_number_and_invented_quote_are_errors(paper, good):
    bad = copy.deepcopy(good)
    rows = bad["networks"]["heat"]["tables"]["pipes"]["rows"]
    rows[0]["fields"]["length"]["value"] = 121.5                     # not the row's length cell
    bad["networks"]["heat"]["global_parameters"]["supply_temperature"]["source"]["quote"] = "Ts is 80 degrees"
    rep = validate.validate(bad, paper)
    assert not rep["ok"]
    assert codes(rep) == ["quote_not_found", "value_not_in_cell"]


def test_converted_value_must_be_derived(paper, good):
    bad = copy.deepcopy(good)
    f = bad["networks"]["heat"]["tables"]["pipes"]["rows"][0]["fields"]["diameter"]
    f.update(value=0.15, unit="m")                                    # 150 mm converted but still "extracted"
    rep = validate.validate(bad, paper)
    assert codes(rep) == ["unit_header_mismatch", "value_not_in_cell"]
    f.update(status="derived", derivation="mm to m", expression="150/1000")
    assert validate.validate(bad, paper)["ok"]
    f["expression"] = "150/100"
    assert codes(validate.validate(bad, paper)) == ["expression_mismatch"]


def test_ocr_fixed_value_cannot_be_extracted(paper, good):
    bad = copy.deepcopy(good)
    p = bad["networks"]["heat"]["global_parameters"]["total_heat_load"]
    p["status"] = "extracted"                                          # "1:25" in the text, 1.25 claimed
    del p["derivation"]
    assert codes(validate.validate(bad, paper)) == ["value_not_in_quote"]
    p.update(status="derived", derivation="OCR: colon for the decimal point", expression="1.25")
    rep = validate.validate(bad, paper)
    assert rep["ok"] and rep["ocr_fixes"][0]["raw"] == "1:25"


def test_units_status_and_schema_rules(paper, good):
    bad = copy.deepcopy(good)
    g = bad["networks"]["heat"]["global_parameters"]
    g["supply_temperature"]["unit"] = "degrees Fahrenheit"
    g["ambient_temperature"]["value"] = 10                             # missing with a value
    g["density"]["note"] = None                                        # candidate without a note
    g["specific_heat"]["source"]["kind"] = "reference"                 # extracted from another document
    rep = validate.validate(bad, paper)
    assert {"unit_unknown", "schema", "extracted_from_reference"} <= set(codes(rep))
    msgs = " ".join(e["message"] for e in rep["errors"] if e["code"] == "schema")
    assert "null" in msgs and "string" in msgs


def test_row_count_against_the_paper_table(paper, good):
    bad = copy.deepcopy(good)
    bad["networks"]["heat"]["tables"]["pipes"]["rows"].pop()
    rep = validate.validate(bad, paper)
    assert "row_count" in codes(rep)                                   # complete: true -> error
    bad["networks"]["heat"]["tables"]["pipes"]["complete"] = False
    bad["networks"]["heat"]["tables"]["pipes"].pop("count")
    rep = validate.validate(bad, paper)
    assert rep["ok"] and "row_count" in codes(rep, "warnings")
    dup = copy.deepcopy(good)
    dup["networks"]["heat"]["tables"]["pipes"]["rows"][1]["id"] = "01"
    assert "duplicate_row_ids" in codes(validate.validate(dup, paper))


def test_page_check_is_an_error(paper, good):
    g = copy.deepcopy(good)
    g["solver"]["parameters"]["tolerance"]["source"]["page"] = 1      # the quote is on page 2
    rep = validate.validate(g, paper)
    assert codes(rep) == ["page_mismatch"]


@pytest.mark.parametrize("quote,value", [
    (r"C _ { p } = 4 . 1 9 \times 1 0 ^ { - 3 } \mathrm { M J }", 4.19e-3),
    (r"below $1 0 ^ { - 4 }$", 1e-4),
    ("| 3 | 2 | 4 | 95.2 | 100 |", 95.2),
    (r"P _ {i i i} = 0. 5 \mathrm{MW} _ {e}", 0.5),
    ("a total of 1,250 kW", 1250),
    ("tolerance 1e-3", 0.001),
    ("an impedance of 18%", 18),
])
def test_numbers_in_quotes(quote, value):
    assert validate.number_in(value, validate.numbers_in(quote)) == "ok"


def test_quote_normalisation_matches_html_and_pipe_rows():
    c = validate.Corpus(["<table><tr><td>1</td><td>120.5</td></tr></table> x − y  \\- item"])
    assert c.match("| 1 | 120.5 |") == "exact"
    assert c.match("x - y - item") == "exact"
    c2 = validate.Corpus([r"$T _ { s } = 8 0 ^ { \circ } \mathrm { C }$"])
    assert c2.match("T_s = 80^\\circ C") == "latex"
    assert c2.match("Ts = 80 degrees") is None


def test_units_aliases():
    u = validate.Units(validate._default_file("units.v1.json"))
    assert u.canon("ohm/km") == "Ω/km" and u.canon("p.u.") == "pu" and u.canon("MW_th") == "MWth"
    assert u.canon("W/mK") == "W/(m K)" and u.canon("MJ/(kg °C)") == "MJ/(kg K)" and u.canon("%") == "%"
    assert u.canon("furlongs") is None


def test_schema_file_is_valid_draft_2020_12(good):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((PKG / "schema" / "paper_params.v1.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(good)            # the built-in subset agrees on the fixture


def test_standalone_copy_runs_without_the_package(tmp_path, paper):
    """The sandbox copy (tools/validate.py next to schema/) needs only the standard library."""
    (tmp_path / "tools").mkdir()
    shutil.copyfile(PKG / "validate.py", tmp_path / "tools" / "validate.py")
    shutil.copytree(PKG / "schema", tmp_path / "schema")
    shutil.copyfile(FIX / "mini_extraction_good.json", tmp_path / "x.json")
    p = subprocess.run([sys.executable, "-I", str(tmp_path / "tools" / "validate.py"), str(tmp_path / "x.json"),
                        "--paper-dir", str(paper), "--json", str(tmp_path / "rep.json")],
                       capture_output=True, text=True, cwd=str(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    assert "OK: 0 error(s)" in p.stdout
    assert json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))["ok"] is True
