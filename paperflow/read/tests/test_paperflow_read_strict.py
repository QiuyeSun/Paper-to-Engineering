"""Strict validator rules of paperflow.read on a synthetic gas + coupling paper with merged table headers, citation
markers, numbered sections and electric/thermal power units (no model calls, no real paper text)."""
import copy
import json
from pathlib import Path

import pytest

from paperflow.read import mineru, validate

FIX = Path(__file__).resolve().parent / "fixtures"
MERGED = FIX / "merged_paper"


@pytest.fixture()
def paper(tmp_path):
    d = tmp_path / "paper"
    mineru.write_paper_files(MERGED, d)
    return d


def P(value, unit, status="extracted", **kw):
    p = {"value": value, "unit": unit, "status": status}
    p.update(kw)
    return p


def src(kind, page, locator, quote):
    return {"kind": kind, "page": page, "locator": locator, "quote": quote}


ROWS = {"1": "| 1 | 1 | 2 | 12.5 | 300 |", "2": "| 2 | 2 | 3 | 8 | 250 |", "3": "| 3 | 2 | 4 | 6.4 | 250 |"}
VALS = {"1": (1, 2, 12.5, 300), "2": (2, 3, 8, 250), "3": (2, 4, 6.4, 250)}


@pytest.fixture()
def good():
    pipes = []
    for i, q in ROWS.items():
        f, t, length, d = VALS[i]
        pipes.append({"id": i, "source": src("table", 1, f"Table 2, row {i}", q),
                      "fields": {"from_node": P(f, None), "to_node": P(t, None), "length": P(length, "km"),
                                 "diameter": P(d, "mm")}})
    loads = [
        {"id": "2", "source": src("table", 2, "Table 3, row 1", "| North | 2 | 1.5 |"),
         "fields": {"gas_load": P(1.5, "MW")}},
        {"id": "3", "source": src("table", 2, "Table 3, row 2", "<td>3</td><td>2,5</td>"),     # HTML row, merged cell
         "fields": {"gas_load": P(2.5, "MW", "derived", derivation="decimal comma", expression="2.5")}},
        {"id": "4", "source": src("table", 2, "Table 3, row 3", "| South | 4 | 0.8 |"),
         "fields": {"gas_load": P(0.8, "MW")}},
    ]
    q_slack = "In the case study, Source 2 (gas slack) feeds node 1."
    q_chp = r"The gas turbine CHP produces $P = 0 . 3 \mathrm { M W } _ { e }$ and $\Phi = 0 . 4 \mathrm { M W } _ { t h }$"
    return {
        "schema": "ai4r-paper-params/v1",
        "paper": {"title": "A toy gas and electricity case", "year": "2026"},
        "case": {"carriers": ["gas"]},
        "networks": {
            "electric": {"present": False}, "heat": {"present": False}, "cold": {"present": False},
            "gas": {"present": True,
                    "global_parameters": {
                        "compressibility": P(0.8, "1", source=src("text", 1, "Sec. 3.1",
                                                                  "The compressibility factor is $Z = 0 . 8$ [45]"))},
                    "tables": {
                        "pipes": {"element_type": "pipe", "complete": True,
                                  "source_table": {"locator": "Table 2", "page": 1,
                                                   "columns": {"id": "Pipe", "length": "Length (km)",
                                                               "diameter": "Diameter (mm)"}},
                                  "rows": pipes},
                        "loads": {"element_type": "load", "complete": True,
                                  "source_table": {"locator": "Table 3", "page": 2,
                                                   "columns": {"id": "Node", "gas_load": "Load (MW)"}},
                                  "rows": loads}}}},
        "coupling_devices": [
            {"id": "Source 2", "type": "gas source", "source": src("text", 2, "Sec. 3.2", q_slack),
             "connections": {"gas_node": P(1, None)}, "parameters": {"role": P("gas slack", None)}},
            {"id": "CHP 1", "type": "gas turbine CHP", "source": src("text", 2, "Sec. 3.2", q_chp),
             "connections": {"gas_node": P(None, None, "missing", where_to_find=[{"kind": "figure", "locator": "Fig. 4"}])},
             "parameters": {"p_electric": P(0.3, "MWe"), "heat_output": P(0.4, "MWth")}}],
        "operating_points": [{"id": "base", "kind": "energy_flow", "description": "one state", "parameters": {}}],
        "solver": {"parameters": {}},
        "missing": [{"parameter": "coupling_devices[1].connections.gas_node", "status": "missing",
                     "where_to_find": [{"kind": "figure", "locator": "Fig. 4"}]}],
        "conflicts": [],
    }


def codes(rep, kind="errors"):
    return sorted({e["code"] for e in rep[kind]})


def test_merged_cells_are_expanded_into_a_full_grid():
    cl = json.loads((MERGED / "content_list.json").read_text(encoding="utf-8"))
    body = next(b["table_body"] for b in cl if b.get("table_caption", [""])[0] == "Table 2")
    rows = mineru.table_rows(body)
    assert rows[0] == ["Pipe", "From", "To", "Parameters", "Parameters"]
    assert rows[1] == ["Pipe", "From", "To", "Length (km)", "Diameter (mm)"]
    assert all(len(r) == 5 for r in rows) and mineru.merged_cells(body) == 4
    body3 = next(b["table_body"] for b in cl if b.get("table_caption", [""])[0] == "Table 3")
    assert mineru.table_rows(body3)[2] == ["North", "3", "2,5"]
    pages = mineru.render_pages(cl)
    assert '<!-- table label="Table 2" page=1 cols=5 merged=4 -->' in pages
    assert "| North | 3 | 2,5 |" in pages and "| Pipe | From | To | Length (km) | Diameter (mm) |" in pages


def test_paper_table_headers_units_and_sections(paper):
    p = validate.Paper(paper, validate.Units(validate._default_file("units.v1.json")))
    t = p.table("Table 2")
    assert (t.header_rows, t.data_rows, t.ncols) == (2, 3, 5)
    assert t.headers[3] == ["Parameters", "Length (km)"] and t.units[3:] == ["km", "mm"]
    assert set(p.corpus.sections) >= {"2", "3", "3.1", "3.2"}
    assert p.corpus.sections_of("Source 2 (gas slack) feeds node 1") == ["3", "3.2"]


def test_good_gas_extraction_is_valid(paper, good):
    rep = validate.validate(good, paper)
    assert rep["ok"], rep["errors"]
    assert rep["stats"]["cells_checked"] == 15 and rep["stats"]["ocr_fixes"] == 1
    assert rep["ocr_fixes"][0]["raw"] == "2,5"
    assert rep["coverage"]["families"]["gas"] == {"node": "branch endpoints", "pipe": "table", "load": "table",
                                                  "source": "coupling devices"}


def test_values_must_match_their_column_not_the_row(paper, good):
    g = copy.deepcopy(good)
    for r in g["networks"]["gas"]["tables"]["pipes"]["rows"]:                   # swap from/to in every row
        f = r["fields"]
        f["from_node"], f["to_node"] = f["to_node"], f["from_node"]
    assert codes(validate.validate(g, paper)) == ["value_not_in_cell"]
    g = copy.deepcopy(good)
    rows = g["networks"]["gas"]["tables"]["pipes"]["rows"]
    for r, i in zip(rows, ["2", "3", "1"]):                                      # rotated ids
        r["id"] = i
    assert codes(validate.validate(g, paper)) == ["duplicate_row_ids"] or \
        "row_id_mismatch" in codes(validate.validate(g, paper))
    g = copy.deepcopy(good)
    del g["networks"]["gas"]["tables"]["pipes"]["source_table"]["columns"]["length"]   # inferred from the header
    assert validate.validate(g, paper)["ok"]


def test_header_unit_and_magnitude(paper, good):
    g = copy.deepcopy(good)
    for r in g["networks"]["gas"]["tables"]["pipes"]["rows"]:
        r["fields"]["length"]["unit"] = "m"                                      # header prints km
    assert codes(validate.validate(g, paper)) == ["unit_header_mismatch"]
    g = copy.deepcopy(good)
    r = g["networks"]["gas"]["tables"]["pipes"]["rows"][0]["fields"]
    r["length"] = P(12500, "m", "derived", derivation="km to m", expression="12.5*1000")
    assert validate.validate(g, paper)["ok"]
    r["diameter"]["unit"] = "m"                                                  # 300 m pipe diameter
    assert "implausible_magnitude" in codes(validate.validate(g, paper))


def test_citation_markers_never_count_as_values(paper, good):
    g = copy.deepcopy(good)
    g["networks"]["gas"]["global_parameters"]["compressibility"]["value"] = 45  # "[45]" follows the value
    assert codes(validate.validate(g, paper)) == ["value_not_in_quote"]
    assert validate.numbers_in("$Z = 0 . 8$ \\ [ 4 5 ] , see Fig. 10 and Eq. (29)") == {0.8}
    assert validate.numbers_in("pipes 1 2 3 [ 4 8 , 4 9 ]") == {1.0, 2.0, 3.0, 123.0}


def test_strings_roles_and_power_units(paper, good):
    g = copy.deepcopy(good)
    g["coupling_devices"][0]["parameters"]["role"]["value"] = "electric slack"
    assert codes(validate.validate(g, paper)) == ["string_not_in_quote"]
    g = copy.deepcopy(good)
    g["coupling_devices"][1]["parameters"]["p_electric"]["unit"] = "MWth"
    assert codes(validate.validate(g, paper)) == ["unit_contradicts_quote", "unit_field_dimension"]
    g = copy.deepcopy(good)
    g["coupling_devices"][1]["parameters"]["heat_output"]["unit"] = "MWe"
    assert codes(validate.validate(g, paper)) == ["unit_contradicts_quote", "unit_field_dimension"]
    assert validate.string_in("electric_slack", "Source 1 (electricity slack busbar)")
    assert not validate.string_in("vii", "Busbar ix is the slack busbar.")


def test_locators_page_and_section(paper, good):
    g = copy.deepcopy(good)
    g["networks"]["gas"]["global_parameters"]["compressibility"]["source"]["locator"] = "Sec. 3.2"
    assert codes(validate.validate(g, paper)) == ["locator_section_mismatch"]
    g["networks"]["gas"]["global_parameters"]["compressibility"]["source"].update(locator="Sec. 3", page=2)
    assert codes(validate.validate(g, paper)) == ["page_mismatch"]


def test_derived_values_need_expressions_on_printed_numbers(paper, good):
    def with_comp(**kw):
        g = copy.deepcopy(good)
        g["networks"]["gas"]["global_parameters"]["compressibility"].update(status="derived", derivation="x", **kw)
        return codes(validate.validate(g, paper))
    assert with_comp() == ["derived_without_expression"]
    assert with_comp(expression="0.8") == []                                     # printed literal
    assert with_comp(value=0.9, expression="0.9") == ["expression_literal_not_in_quote"]
    assert with_comp(value=0.9, expression="0.8+0.1") == ["expression_numbers_not_in_quote"]
    assert with_comp(value=10, expression="1000/100") == ["expression_without_quote_number"]
    assert with_comp(value=-0.8, expression="-0.8") == []                       # lost minus sign
    assert with_comp(value=80, expression="0.8*100") == []                      # conversion constant


def test_figure_values_are_candidates_with_a_figure_locator(paper, good):
    g = copy.deepcopy(good)
    conn = g["coupling_devices"][1]["connections"]
    conn["gas_node"] = P(3, None, "extracted", source={"kind": "figure", "page": 2, "locator": "Fig. 4"})
    assert codes(validate.validate(g, paper)) == ["figure_value_not_candidate"]
    conn["gas_node"] = P(3, None, "candidate", note="read from the topology figure",
                         source={"kind": "figure", "page": 2, "locator": "Fig. 4"})
    rep = validate.validate(g, paper)
    assert rep["ok"] and rep["figure_values"][0]["locator"] == "Fig. 4"
    conn["gas_node"]["source"]["locator"] = "Table 2"
    assert codes(validate.validate(g, paper)) == ["figure_locator"]


def test_coverage_gate(paper, good):
    g = copy.deepcopy(good)
    del g["networks"]["gas"]["tables"]["loads"]
    assert codes(validate.validate(g, paper)) == ["coverage_missing_family"]
    g["missing"].append({"parameter": "networks.gas.tables.loads", "status": "missing",
                         "where_to_find": [{"kind": "figure", "locator": "Fig. 4"}]})
    assert validate.validate(g, paper)["ok"]
    empty = copy.deepcopy(good)
    for c in empty["networks"]:
        empty["networks"][c] = {"present": False}
    empty["coupling_devices"] = []
    assert {"coverage_no_network", "coverage_no_values", "coverage_declared_not_present"} <= set(
        codes(validate.validate(empty, paper)))


def test_topology_ids_must_exist(paper, good):
    g = copy.deepcopy(good)
    g["coupling_devices"][0]["connections"]["gas_node"]["value"] = 9
    rep = validate.validate(g, paper)
    assert "unknown_node_id" in codes(rep) and rep["topology"]["gas"]["unknown"][0]["ids"] == ["9"]


def test_source_nodes_that_are_not_pipe_roots_warn(tmp_path):
    """A text node list that contradicts the pipe table (sources where pipes only arrive) warns."""
    toy = json.loads((FIX / "mini_extraction_good.json").read_text(encoding="utf-8"))
    d = tmp_path / "p"
    mineru.write_paper_files(FIX / "mini_paper", d)
    toy["networks"]["heat"]["global_parameters"]["source_nodes"] = P(
        [1, 3], None, source=src("text", 1, "Sec. 2", "The network has 3 pipes and 4 nodes."))
    rep = validate.validate(toy, d)
    assert "source_node_not_root" in codes(rep, "warnings")


def test_quote_length_statistics_and_long_quote_warning(paper, good):
    rep = validate.validate(good, paper)
    ql = rep["stats"]["quote_length"]
    assert ql["n"] >= 5 and ql["over_400"] == 0 and ql["max"] < 400
    assert validate._shortest_span("First sentence holds nothing. Second one says 0.8 here.", [0.8], [0.8]) == \
        "Second one says 0.8 here."
