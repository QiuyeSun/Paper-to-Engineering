"""READ-FIX regressions of the validator on verbatim MinerU excerpts of the two CC BY case-study papers
(fixtures/liu2016_excerpt, fixtures/zhu2021_excerpt; attribution in their NOTICE.txt): table rows declared as text,
the 'm3/h' header unit and whole-cell row boundaries, shared list quotes (one field for several elements), ids from
quotes that name several nodes, missing values that are printed, laundered and reference-only derivations, units
printed next to a value, figure values given as text candidates, column headers that name another field, exact row
ids.  Each mutation is the one of the READ-VERIFY2 review (mutations_liu_fresh.txt, mutations_zhu.txt) that the
previous validator let through.  No model calls."""
from collections import Counter
from pathlib import Path

import pytest

from paperflow.read import validate

FIX = Path(__file__).resolve().parent / "fixtures"
LIU, ZHU = FIX / "liu2016_excerpt", FIX / "zhu2021_excerpt"
LIU_TEXT = (LIU / "pages.md").read_text(encoding="utf-8")
ZHU_TEXT = (ZHU / "pages.md").read_text(encoding="utf-8")


def line_with(text, needle):
    return next(ln for ln in text.splitlines() if needle in ln)


def span(text, start, end):
    """The verbatim span of the fixture from `start` through `end`."""
    i = text.index(start)
    return text[i:text.index(end, i) + len(end)]


def P(value, unit, status="extracted", **kw):
    p = {"value": value, "unit": unit, "status": status}
    p.update(kw)
    return p


def S(kind, page, locator, quote):
    return {"kind": kind, "page": page, "locator": locator, "quote": quote}


def codes(doc, paper):
    return Counter(e["code"] for e in validate.validate(doc, paper)["errors"])


def skeleton(carriers):
    nets = {c: ({"present": True, "global_parameters": {}, "tables": {}} if c in carriers else {"present": False})
            for c in ("electric", "gas", "heat", "cold")}
    return {"schema": "ai4r-paper-params/v1", "paper": {"title": "excerpt"}, "case": {"carriers": list(carriers)},
            "networks": nets, "coupling_devices": [], "operating_points": [], "solver": {"parameters": {}},
            "reported_results": [], "missing": [], "conflicts": []}


# ============================================================================= Liu 2016 (Barry Island) excerpt
T4 = [ln for ln in LIU_TEXT.splitlines() if ln.startswith("| ") and ln.count("|") == 8 and ln[2:4].isdigit()]
PLIST = line_with(LIU_TEXT, "P _ {i i i}")
VLIST = line_with(LIU_TEXT, "| V _ {1,")
COSTS = span(LIU_TEXT, "It is assumed $a _ { 1 }", "c _ { 3 } = 5 0")
NODES = "Node 1, node 11 and node 31 correspond to three sources."
SLACK = "Node 1 is the heat slack node."
T3 = line_with(LIU_TEXT, "Source 1 (electricity slack busbar)")
BASE = "(1) The base apparent power is 1 MVA and base voltage is 11 kV."
SUPPLY = span(LIU_TEXT, "(1) Supply temperature at each source:", "{ \\mathrm { C } } .$")
TOTAL = span(LIU_TEXT, "The total cost ofSource 1", "\\mathrm { { E / h } . }$")
SUM = span(LIU_TEXT, "$5 4 . 7 5 +", "\\mathrm { { E / h } . }$")


def liu_doc(row_kind="table"):
    d = skeleton(("electric", "heat"))
    rows = []
    for ln in T4:
        c = [x.strip() for x in ln.strip("|").split("|")]
        rows.append({"id": c[0], "source": S(row_kind, 12, f"Table 4, row {c[0]}", ln), "fields": {
            "from_node": P(c[1], None), "to_node": P(c[2], None), "length": P(float(c[3]), "m"),
            "diameter": P(float(c[4]), "mm"), "heat_transfer_coefficient": P(float(c[5]), "W/(m K)"),
            "roughness": P(float(c[6]), "mm")}})
    h = d["networks"]["heat"]
    h["tables"]["pipes"] = {"element_type": "pipe", "complete": True, "rows": rows, "source_table": {
        "locator": "Table 4", "page": 12, "columns": {"id": 1, "from_node": 2, "to_node": 3, "length": 4,
                                                     "diameter": 5, "heat_transfer_coefficient": 6, "roughness": 7}}}
    h["global_parameters"]["slack_node"] = P(1, None, source=S("text", 9, "Sec. 6.1.2", SLACK))
    h["global_parameters"]["supply_temperature"] = P(70, "°C", source=S("text", 9, "Sec. 6.1.2", SUPPLY))
    e = d["networks"]["electric"]
    e["global_parameters"]["base_power"] = P(1, "MVA", source=S("text", 9, "Sec. 6.1.1", BASE))
    loads = []
    for bus, p in (("i", 0.2), ("iii", 0.5), ("iv", 0.5), ("v", 0.2), ("vi", 0.2)):
        src = S("equation", 9, "Sec. 6.1.1 (4)", PLIST)
        loads.append({"id": bus, "fields": {"bus": P(bus, None, source=src), "p": P(p, "MWe", source=src)}})
    e["tables"]["loads"] = {"element_type": "load", "complete": True, "rows": loads}
    for i, (vm, a) in enumerate(((1.02, 0.2), (1.05, 0.1), (1.05, 0.4)), start=1):
        d["coupling_devices"].append({"id": f"Source {i}", "type": "CHP", "connections": {}, "parameters": {
            "vm_setpoint": P(vm, "pu", source=S("equation", 9, "Sec. 6.1.1 (6)", VLIST)),
            "cost_a": P(a, "£/(MW2 h)", source=S("text", 10, "Sec. 6.1.3", COSTS))}})
    return d


def test_liu_baseline_has_none_of_the_new_errors():
    c = codes(liu_doc(), LIU)
    new = {"table_row_declared_as_text", "value_not_in_cell", "row_id_mismatch", "label_not_in_quote",
           "value_not_next_to_label", "value_not_attributed", "column_header_mismatch", "unit_contradicts_quote",
           "missing_but_printed", "unit_header_mismatch"}
    assert not (set(c) & new), c


def test_L1_table_rows_declared_as_text_are_still_cell_checked():
    d = liu_doc(row_kind="text")
    c = codes(d, LIU)
    assert c["table_row_declared_as_text"] == len(T4) and c["value_not_in_cell"] == 0
    for r in d["networks"]["heat"]["tables"]["pipes"]["rows"]:          # L1: from/to reversed, htc/roughness swapped
        f = r["fields"]
        f["from_node"]["value"], f["to_node"]["value"] = f["to_node"]["value"], f["from_node"]["value"]
        f["heat_transfer_coefficient"]["value"], f["roughness"]["value"] = \
            f["roughness"]["value"], f["heat_transfer_coefficient"]["value"]
    assert codes(d, LIU)["value_not_in_cell"] == 4 * len(T4)


def test_L2_rotated_row_ids_with_text_kind_and_exact_ids():
    d = liu_doc(row_kind="text")
    rows = d["networks"]["heat"]["tables"]["pipes"]["rows"]
    ids = [r["id"] for r in rows]
    for r, nid in zip(rows, ids[1:] + ids[:1]):
        r["id"] = nid
    assert codes(d, LIU)["row_id_mismatch"] == len(T4)
    d = liu_doc()                                                       # N14: id '1' on the row whose id cell is '11'
    rows = d["networks"]["heat"]["tables"]["pipes"]["rows"]
    eleven = next(r for r in rows if r["id"] == "11")
    eleven["id"] = "1"
    rows.remove(next(r for r in rows if r["id"] == "01"))
    d["networks"]["heat"]["tables"]["pipes"]["complete"] = False
    assert codes(d, LIU)["row_id_mismatch"] == 1


def test_N1_column_map_must_not_name_another_field():
    for spec in ({"from_node": 3, "to_node": 2}, {"from_node": "To node", "to_node": "From node"}):
        d = liu_doc()
        for r in d["networks"]["heat"]["tables"]["pipes"]["rows"]:
            f = r["fields"]
            f["from_node"]["value"], f["to_node"]["value"] = f["to_node"]["value"], f["from_node"]["value"]
        d["networks"]["heat"]["tables"]["pipes"]["source_table"]["columns"].update(spec)
        assert codes(d, LIU)["column_header_mismatch"] == 2


def test_N8_N9_shared_list_values_belong_to_their_own_label():
    d = liu_doc()
    rows = d["networks"]["electric"]["tables"]["loads"]["rows"]
    a, b = rows[1], rows[3]                                             # loads iii (0.5) and v (0.2) swapped
    a["fields"]["p"]["value"], b["fields"]["p"]["value"] = b["fields"]["p"]["value"], a["fields"]["p"]["value"]
    assert codes(d, LIU)["value_not_next_to_label"] == 2
    d = liu_doc()
    dv = d["coupling_devices"]
    dv[0]["parameters"]["vm_setpoint"]["value"], dv[1]["parameters"]["vm_setpoint"]["value"] = 1.05, 1.02
    dv[0]["parameters"]["cost_a"]["value"], dv[2]["parameters"]["cost_a"]["value"] = 0.4, 0.2
    assert codes(d, LIU)["value_not_next_to_label"] == 4


def test_N5_roles_from_a_header_row_go_with_their_source():
    roles = {0: "electric_slack", 1: "heat_slack", 2: "non_slack"}
    d = liu_doc()
    for i, role in roles.items():
        d["coupling_devices"][i]["parameters"]["role"] = P(role, None, source=S("table", 9, "Table 3", T3))
    assert codes(d, LIU)["value_not_next_to_label"] == 0
    d["coupling_devices"][0]["parameters"]["role"]["value"] = "heat_slack"
    d["coupling_devices"][1]["parameters"]["role"]["value"] = "electric_slack"
    assert codes(d, LIU)["value_not_next_to_label"] == 2


def test_M13_N15_one_id_from_a_quote_that_names_several_nodes():
    d = liu_doc()
    d["coupling_devices"][1]["connections"]["heat_node"] = P(31, None, source=S("text", 9, "Sec. 6.1.2", NODES))
    assert codes(d, LIU)["value_not_attributed"] == 1                     # the quote does not name Source 2
    d = liu_doc()
    d["networks"]["heat"]["global_parameters"]["slack_node"] = P(11, None, source=S("text", 9, "Sec. 6.1.2", NODES))
    assert codes(d, LIU)["value_not_attributed"] == 1                     # no slack in that quote
    both = NODES + " " + SLACK
    d["networks"]["heat"]["global_parameters"]["slack_node"] = P(1, None, source=S("text", 9, "Sec. 6.1.2", both))
    assert codes(d, LIU)["value_not_attributed"] == 0                     # node 1 is named next to 'slack'
    d["networks"]["heat"]["global_parameters"]["slack_node"]["value"] = 11
    assert codes(d, LIU)["value_not_attributed"] == 1


def test_M11_printed_values_marked_missing():
    d = liu_doc()
    for r in d["networks"]["electric"]["tables"]["loads"]["rows"]:
        r["fields"]["p"] = P(None, None, "missing", where_to_find=[{"kind": "figure", "locator": "Fig. 11"}])
    assert codes(d, LIU)["missing_but_printed"] == 5
    d = liu_doc()
    d["networks"]["heat"]["tables"]["pipes"]["rows"][0]["fields"]["length"] = P(
        None, None, "missing", where_to_find=[{"kind": "figure", "locator": "Fig. 10"}])
    assert codes(d, LIU)["missing_but_printed"] == 1                      # its cell in the quoted row is a number


def test_N3_N4_derivations_need_printed_operands_and_an_expression():
    d = liu_doc()
    g = d["networks"]["heat"]["global_parameters"]
    g["ambient_temperature"] = P(10, "°C", "derived", derivation="supply minus a drop", expression="70-60",
                                 source=S("text", 9, "Sec. 6.1.2", SUPPLY))
    assert codes(d, LIU)["expression_constant_added"] == 1
    g["ambient_temperature"] = P(10, "°C", "derived", derivation="typical", source={"kind": "reference",
                                                                                    "locator": "Ref. [48]"})
    g["density"] = P(977.8, "kg/m3", "derived", derivation="water", expression="977.8",
                     source={"kind": "reference", "locator": "Ref. [27]"})
    c = codes(d, LIU)
    assert c["derived_without_expression"] == 1 and c["derived_literal_from_reference"] == 1
    g.pop("density")
    g["ambient_temperature"] = P(343.15, "K", "derived", derivation="kelvin", expression="70+273.15",
                                 source=S("text", 9, "Sec. 6.1.2", SUPPLY))
    assert codes(d, LIU)["expression_constant_added"] == 0              # the kelvin offset is a conversion


def test_N12_unit_printed_next_to_the_value():
    d = liu_doc()
    d["networks"]["electric"]["global_parameters"]["base_power"]["unit"] = "kVA"
    assert codes(d, LIU)["unit_contradicts_quote"] == 1


def test_N6_a_figure_value_given_as_a_text_candidate_is_listed():
    d = liu_doc()
    d["networks"]["heat"]["tables"]["nodes"] = {"element_type": "node", "rows": [{"id": "3", "fields": {
        "heat_load": P(0.107, "MWth", "candidate", note="read from the figure",
                       source={"kind": "text", "page": 10, "locator": "Fig. 10"})}}]}
    rep = validate.validate(d, LIU)
    assert [f["locator"] for f in rep["figure_values"]] == ["Fig. 10"]


def test_results_from_a_list_need_the_elements_named():
    d = liu_doc()
    for i, v in enumerate((54.75, 56.25, 59.22), start=1):
        d["reported_results"].append({"id": f"c{i}", "quantity": "cost", "element": f"Source {i}",
                                      "operating_point": "dispatch",
                                      "value": P(v, "£/h", source=S("text", 11, "Sec. 6.2", SUM))})
    assert codes(d, LIU)["value_not_attributed"] == 3                     # the sum alone names no source
    for r in d["reported_results"]:
        r["value"]["source"]["quote"] = TOTAL                             # 'Source 1, Source 2 and Source 3 ...: a + b + c'
    assert codes(d, LIU)["value_not_attributed"] == 0
    d["reported_results"][0]["value"]["value"] = 56.25
    assert codes(d, LIU)["value_not_next_to_label"] == 1


# ============================================================================= Zhu 2021 excerpt
T4Z = [ln for ln in span(ZHU_TEXT, "| Node number | Gas load/m3/h |", "| 8 | Related to the CHP system |").splitlines()[1:]]
T6Z = [ln for ln in span(ZHU_TEXT, "| Node number | Heat power/W |", "| 13 | 100,000 | 40 |").splitlines()[1:]]
S43 = span(ZHU_TEXT, "The active power output of node 30", "decreases from 1.5520 p.u. to 1.3313 p.u..")


def zhu_doc():
    d = skeleton(("gas", "heat"))
    loads = []
    for ln in T4Z[:-1]:
        c = [x.strip() for x in ln.strip("|").split("|")]
        loads.append({"id": c[0], "source": S("table", 10, f"Table 4, row {c[0]}", ln),
                      "fields": {"gas_load": P(float(c[1]), "m3/h")}})
    d["networks"]["gas"]["tables"]["loads"] = {"element_type": "load", "complete": False, "rows": loads,
                                               "source_table": {"locator": "Table 4", "page": 10,
                                                                "columns": {"id": 1, "gas_load": 2}}}
    hl = []
    for ln in T6Z:
        c = [x.strip() for x in ln.strip("|").split("|")]
        hl.append({"id": c[0], "source": S("table", 11, f"Table 6, row {c[0]}", ln),
                   "fields": {"heat_load": P(float(c[1].replace(",", "")), "W"), "return_temperature": P(40, "°C")}})
    d["networks"]["heat"]["tables"]["loads"] = {"element_type": "load", "complete": True, "rows": hl,
                                                "source_table": {"locator": "Table 6", "page": 11, "columns": {
                                                    "id": 1, "heat_load": 2, "return_temperature": 3}}}
    return d


def test_zhu_header_units_and_whole_cell_rows():
    paper = validate.Paper(ZHU, validate.Units(validate._default_file("units.v1.json")))
    t4 = paper.table("Table 4")
    assert t4.units[1] == "m3/h" and validate.header_key("Gas load/m3/h", t4.unit_table) == "gas_load"
    t, rows, how = paper.find_row("| 1 | 50,000 | 40 |", "Table 6, row 1")
    assert how == "ok" and t.rows[rows[0]][0] == "1"                     # not ambiguous with row 11
    t, rows, how = paper.find_row("| 50,000 | 40 |", "Table 6")           # cut at both ends: still ambiguous
    assert how == "ambiguous"


def test_zhu_tables_validate_and_the_mutations_fail():
    assert not ({"unit_header_mismatch", "row_quote_ambiguous", "value_not_in_cell", "column_header_mismatch",
                 "row_id_mismatch"} & set(codes(zhu_doc(), ZHU)))
    d = zhu_doc()                                                       # Z4: m3/s against the header's m3/h
    for r in d["networks"]["gas"]["tables"]["loads"]["rows"]:
        r["fields"]["gas_load"]["unit"] = "m3/s"
        r["source"]["kind"] = "text"
    c = codes(d, ZHU)
    assert c["unit_header_mismatch"] == len(T4Z) - 1 and c["table_row_declared_as_text"] == len(T4Z) - 1
    d = zhu_doc()                                                       # Z4b: text in a numeric field
    d["networks"]["gas"]["tables"]["loads"]["rows"].append(
        {"id": "8", "source": S("table", 10, "Table 4, row 8", T4Z[-1]),
         "fields": {"gas_load": P("Related to the CHP system", None)}})
    assert codes(d, ZHU)["text_in_numeric_field"] == 1
    d = zhu_doc()                                                       # a printed cell marked missing
    d["networks"]["gas"]["tables"]["loads"]["rows"][-1]["fields"]["gas_load"] = P(
        None, None, "missing", where_to_find=[{"kind": "figure", "locator": "Fig. 8"}])
    assert codes(d, ZHU)["missing_but_printed"] == 1


def test_zhu_connection_and_slack_from_one_sentence():
    d = zhu_doc()
    d["networks"]["electric"] = {"present": True, "global_parameters": {
        "slack_bus": P(39, None, source=S("text", 8, "Sec. 4.3", S43))}, "tables": {}}
    d["coupling_devices"].append({"id": "CHP", "type": "CHP", "connections": {
        "bus": P(30, None, source=S("text", 8, "Sec. 4.3", S43))}, "parameters": {}})
    c = codes(d, ZHU)
    assert c["value_not_attributed"] == 0                               # node 30 next to the CHP, 39 next to 'grid'
    d["coupling_devices"][0]["connections"]["bus"]["value"] = 39
    d["networks"]["electric"]["global_parameters"]["slack_bus"]["value"] = 30
    assert codes(d, ZHU)["value_not_attributed"] == 2


@pytest.mark.parametrize("expr,ok", [("70-60", False), ("70*1000", True), ("(70+30)/2", True), ("1-0.85", True)])
def test_expression_constants_only_scale(expr, ok):
    issues, _ = validate.check_expression(validate.eval_expression(expr), expr, "between 70 and 30 with 0.85")
    assert ("expression_constant_added" not in {i[1] for i in issues}) is ok
