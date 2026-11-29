"""Figure-spec validator: the example is valid; numbers smuggled through EVERY field are rejected; semantic rules."""
import copy
import json

import pytest

from paperflow_plot_testkit import EXAMPLE_SPEC, fig, full_spec, load_example, spec

from paperflow.plot.mapping import UNITS_FILE
from paperflow.plot.spec import _resolve, load_schema, scan_text, validate_spec


def _kinds(rep):
    return {(e["path"], e["kind"]) for e in rep.errors}


def test_full_spec_is_valid():
    rep = validate_spec(full_spec())
    assert rep.valid, rep.errors


@pytest.mark.skipif(not EXAMPLE_SPEC.is_file(), reason="CC BY example spec absent (public-release tree)")
def test_liu2016_example_spec_is_valid():
    rep = validate_spec(load_example())
    assert rep.valid, rep.errors


def test_full_spec_uses_every_schema_property():
    root = load_schema()
    declared = set()
    for name, d in root["$defs"].items():
        for k, sub in (d.get("properties") or {}).items():
            declared.add((name, k))
            if k == "anchor" or k in ("legend", "position", "transform", "history"):
                for kk in (sub.get("properties") or {}):
                    declared.add((f"{name}.{k}", kk))
    used = set()

    def walk(node, schema, owner):
        schema = _resolve(schema, root)
        if isinstance(node, dict) and schema.get("type") == "object":
            for k, v in node.items():
                used.add((owner, k))
                props = schema.get("properties", {})
                sub = props.get(k)
                if sub is None:
                    continue
                ref = sub.get("$ref", "")
                walk(v, sub, ref.split("/")[-1] if ref else f"{owner}.{k}")
        elif isinstance(node, list) and schema.get("type") == "array":
            ref = schema["items"].get("$ref", "")
            for v in node:
                walk(v, schema["items"], ref.split("/")[-1] if ref else owner)
    for k, v in full_spec().items():
        used.add(("<root>", k))
    walk(full_spec()["paper"], root["$defs"]["paper"], "paper")
    for f in full_spec()["figures"]:
        walk(f, root["$defs"]["figure"], "figure")
    assert declared - used == set(), sorted(declared - used)


# ----------------------------------------------------------------------------------------------- every field
def _leaves(node, schema, root, path):
    """(path tuple, resolved schema, value) of every value of a spec, objects and arrays included."""
    schema = _resolve(schema, root)
    yield path, schema, node
    t = schema.get("type")
    if t == "object" and isinstance(node, dict):
        props = schema.get("properties", {})
        for k, v in node.items():
            sub = props.get(k, schema.get("additionalProperties"))
            if isinstance(sub, dict):
                yield from _leaves(v, sub, root, path + (k,))
    elif t == "array" and isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaves(v, schema["items"], root, path + (i,))


def _set(doc, path, value):
    d = copy.deepcopy(doc)
    cur = d
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value
    return d


def _jpath(path):
    out = "$"
    for k in path:
        out += f"[{k}]" if isinstance(k, int) else f".{k}"
    return out


def _all_leaves():
    doc = full_spec()
    root = load_schema()
    return doc, list(_leaves(doc, root, root, ()))


def _injections(schema, value):
    """Numeric payloads for one field, by its schema kind."""
    t = schema.get("type")
    if "const" in schema:
        return [0.81]
    if "enum" in schema:
        return [0.81, 12, "0.81"]
    if t == "integer":
        return [11.5, 1e3, "11"]
    if t == "boolean":
        return [1, 0.0]
    if t == "string" and schema.get("x-scan"):
        return ["Source 1 supplies 1.0553 MW", "converged in 33 iterations", "twelve point six", "十二点六",
                "０．８", "value 1e-3", "[n] 0.5", 0.81]
    if t == "string" and schema.get("x-ident"):
        return ["v0p81_x1", "0.8099", "fig_0p81", 0.81]
    if t == "string":           # element ids / concept names: no decimal point, comma or space; element ids are also
        return ["0.8099", "1,05", "1 e3", 0.81]   # matched against the package topology at render time
    if t == "array":
        return [[0.1, 0.2], value + [0.5] if isinstance(value, list) else [0.5]]
    if t == "object":
        return [dict(value, data=[0.1, 0.2]), dict(value, limits=[0, 5]), dict(value, ticks=["0.5", "1.0"])]
    return [0.81]


def test_numbers_are_rejected_through_every_field():
    doc, leaves = _all_leaves()
    assert len(leaves) > 150
    tried = 0
    for path, schema, value in leaves:
        if not path:
            continue
        for bad in _injections(schema, value):
            rep = validate_spec(_set(doc, path, bad))
            tried += 1
            assert not rep.valid, (path, bad)
            jp = _jpath(path)
            hits = [e for e in rep.errors if e["path"].startswith(jp) and e["kind"] == "numeric_data"]
            assert hits, (jp, bad, rep.errors[:3])
    assert tried > 500


def test_unknown_keys_with_data_are_rejected_in_every_object():
    doc, leaves = _all_leaves()
    n = 0
    for path, schema, value in leaves:
        if schema.get("type") == "object" and isinstance(value, dict) and schema.get("additionalProperties") is False:
            for key, payload in (("data", [0.81, 0.5]), ("xlim", [0, 5]), ("values", {"Source1": 1.0553}),
                                 ("y_values", "0.81, 0.5")):
                bad = _set(doc, path, dict(value, **{key: payload})) if path else dict(doc, **{key: payload})
                rep = validate_spec(bad)
                assert ((_jpath(path) + "." + key), "numeric_data") in _kinds(rep), (path, key, rep.errors[:2])
                n += 1
    assert n > 40


def test_floats_and_bools_in_structural_integers():
    doc = full_spec()
    for path in (("figures", 0, "layout", "rows"), ("figures", 0, "source", "page")):
        assert ("$" + "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in path), "numeric_data") in \
            _kinds(validate_spec(_set(doc, path, 1.0)))
        assert not validate_spec(_set(doc, path, True)).valid
    s = _set(doc, ("figures", 0, "panels", 0, "series", 0, "steps"), {"time_index": [0.5]})
    assert "numeric_data" in validate_spec(s).kinds()


def test_scan_text_structural_references_pass_and_numbers_fail():
    ok = ["Fig. 12. Results of the Barry Island case study.", "(c) Pipe mass flow rates (kg/s) in a flow route",
          "Temperature (°C)", "Node 22", "pipes 6, 24 and 27", "Sec. 6.2", "Table A.1", "Eq. (29)", "Source 1–3",
          "IEEE 33-bus system", "N19 and P2G1", "CO2", "m3/h", "kg·s⁻¹", "E112", "节点22", "图 3", "Sources 1, 2 and 3",
          "a [n] MW load", "Decomposed method"]
    bad = ["converged in 33 iterations", "lambda = 12.60", "V1.05", "x1000", "1e-3", "10^-3", "twelve point six",
           "five percent", "十二点六", "百分之五", "０.８", "value ²", "(33)", "at 70 degC", "Load 1.2", "bus 1.05",
           "node 22.5", "pipe 6-0.5", "5 bar", "45°", "−3", "abc12345", "x10 scale"]
    for t in ok:
        assert scan_text(t) == [], t
    for t in bad:
        assert scan_text(t), t


def test_identifier_digit_rule():
    doc = full_spec()
    for good in ("fig12z", "liu2016_fig12z", "figure_x"):
        assert validate_spec(_set(doc, ("figures", 0, "figure_id"), good)).valid
    for bad in ("fig_v0p81", "x80991", "fig_0p8099", "a1b2"):
        rep = validate_spec(_set(doc, ("figures", 0, "figure_id"), bad))
        assert ("$.figures[0].figure_id", "numeric_data") in _kinds(rep), bad


# ----------------------------------------------------------------------------------------------- JSON schema
def test_schema_units_equal_units_file():
    units = json.loads(UNITS_FILE.read_text(encoding="utf-8"))["units"]
    assert load_schema()["$defs"]["unit"]["enum"] == units


def test_second_engine_jsonschema_agrees_on_structure():
    jsonschema = pytest.importorskip("jsonschema")
    v = jsonschema.Draft202012Validator(load_schema())
    doc = full_spec()
    assert not list(v.iter_errors(doc))
    for path, bad in ((("figures", 0, "layout", "rows"), 1.5), (("figures", 0, "source", "page"), 11.5),
                      (("figures", 0, "panels", 0, "x", "scale"), 3)):
        assert list(v.iter_errors(_set(doc, path, bad))), path
        assert not validate_spec(_set(doc, path, bad)).valid
    extra = _set(doc, ("figures", 0, "panels", 0, "y"), dict(doc["figures"][0]["panels"][0]["y"], limits=[0, 1.2]))
    if EXAMPLE_SPEC.is_file():
        assert not list(v.iter_errors(load_example()))
    assert list(v.iter_errors(extra)) and not validate_spec(extra).valid


# ----------------------------------------------------------------------------------------------- semantics
def _panel(**kw):
    p = {"x": {"concept": "element"},
         "series": [{"concept": "voltage_magnitude", "selection": {"element_type": "node", "ids": ["B1", "B2"]}}]}
    p.update(kw)
    return p


def _sem(chart, panel):
    return validate_spec(spec([fig("f", chart, [panel])]))


def test_semantic_rules():
    assert _sem("bar", _panel()).valid
    r = _sem("bar", _panel(series=[{"concept": "no_such_thing", "selection": {"ids": ["B1"]}}]))
    assert "semantic" in r.kinds()
    # a heat-loss concept on a cold network inverts the sign convention
    r = _sem("bar", _panel(series=[{"concept": "pipe_heat_loss", "carrier": "cold", "selection": {"all": True}}]))
    assert "sign_convention" in r.kinds()
    r = _sem("bar", _panel(series=[{"concept": "network_heat_loss", "carrier": "cold"}], x={"concept": "series"}))
    assert "sign_convention" in r.kinds()
    # a multi-carrier concept needs its carrier
    assert not _sem("bar", _panel(series=[{"concept": "supply_temperature", "selection": {"ids": ["H1"]}}])).valid
    # bar takes one series, heatmap needs z, y2 needs a series on it
    two = [{"concept": "voltage_magnitude", "selection": {"ids": ["B1"]}},
           {"concept": "voltage_angle", "selection": {"ids": ["B1"]}}]
    assert not _sem("bar", _panel(series=two)).valid
    assert not _sem("heatmap", _panel(x={"concept": "time"})).valid
    assert not _sem("line", _panel(y2={"label": "Angle"})).valid
    # units must convert through declared factors
    assert not _sem("bar", _panel(y={"unit": "degC"})).valid
    assert _sem("bar", _panel(y={"unit": "%"})).valid
    # a route needs a node / branch concept and route_position needs a route
    assert not _sem("network_profile", _panel(x={"concept": "route_position"})).valid
    # history concepts only on an iteration axis
    assert not _sem("line", _panel(series=[{"concept": "residual_per_iteration", "carrier": "electric"}])).valid
    assert _sem("convergence", _panel(x={"concept": "iteration"},
                                      series=[{"concept": "residual_per_iteration", "carrier": "electric"}])).valid
    # parity needs the reference package; selection never by value (closed vocabulary)
    assert not _sem("parity", _panel(x={})).valid
    bad_sel = _panel(series=[{"concept": "voltage_magnitude", "selection": {"where": "Vm > 0.95"}}])
    assert not _sem("bar", bad_sel).valid
    # annotation anchored to an element outside the selection
    ann = _panel(annotations=[{"text": "low", "anchor": {"element": "B3", "series_index": 0}}])
    assert not _sem("bar", ann).valid
    # duplicate figure ids
    f = fig("f", "bar", [_panel()])
    assert not validate_spec(spec([f, copy.deepcopy(f)])).valid
    # panel count vs layout
    assert not validate_spec(spec([fig("g", "bar", [_panel(), _panel()])])).valid
