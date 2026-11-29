"""Regression tests of the PLOT-VERIFY review (S10): numbers smuggled through drawn text, parity joins over repeated
timestamps, blank values, temperature differences, shared axes, grouped / stacked bars, check of regenerated packages,
digest versions, unverified images, CJK fonts, console encodings, transactional publishing, layout and legends.
All packages are the synthetic ones of paperflow_plot_testkit (made-up numbers, never a paper's)."""
import copy
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import warnings

import pytest

pytest.importorskip("matplotlib")

from paperflow_plot_testkit import REPO, fig, full_spec, spec, write_pkg

import importlib  # noqa: E402
rmod = importlib.import_module("paperflow.plot.render")      # the module (paperflow.plot.render is also a function)
from paperflow.plot.bind import PackageAccess, _join_keys, bind_figure, check_shared_axes
from paperflow.plot.errors import BindingError, PackageProblem, RenderError
from paperflow.plot.render import check, render
from paperflow.plot.spec import scan_drawn_text, scan_text, validate_spec

VM = {"x": {"concept": "element"},
      "series": [{"concept": "voltage_magnitude", "selection": {"element_type": "node", "ids": ["B1", "B2"]}}]}

# the payloads PLOT-VERIFY smuggled through every drawn field (smuggle.py), and controls
SMUGGLED = ["load 120 %", "heat load 150 %", "loads 1 to 150 %", "line 10 kV", "network 11 kV", "pipe 500 mm",
            "unit 85 MW", "system 50 Hz", "network 70/40 degC", "systems 90/70 °C", "curves 0, 50 and 100 %",
            "case 85 degC", "source 70 degC", "scenario 2 heat load 150 %", "Fig. 0.81 MW", "Table 0.81 MW",
            "Eq. 12.6 %", "Sec. 69.5 degC", "see Table 4.5 kg/s", "P810 kW", "T70 degC", "k0.v81 MW", "a12.b6 %",
            "eighty-one MW", "seventy degC", "八十一 MW", "七十 度", "XII MW", "Ⅷ MW", "❽❶ MW", "⑧① MW",
            "0.81 MW", "70 degC", "1.2e-3", "½ MW", "𝟖𝟏 MW", "十二点六", "百分之五", "Eighty-one MW",
            "IEEE 33-bus system", "Sec. 6.2", "case 2", "two flow streams meet", "Ⅻ", "٣ MW"]
DRAWN_OK = ["Fig. 12(c)", "Table 4", "Eq. (29)", "Sec. 6", "Table II", "Temperature (°C)", "Flow/m³/h", "CO2 emission",
            "kg·s⁻¹", "Electrical power (MWₑ)", "一次网供水温度", "冷热电三联供", "功率/千瓦", "N-1 security",
            "Supply temperature", "Before heat load increase"]
FIELDS = {
    "annotation": lambda f, t: f["panels"][0].setdefault("annotations", []).append(
        {"text": t, "anchor": {"position": "upper left"}}),
    "y.label": lambda f, t: f["panels"][0].setdefault("y", {}).__setitem__("label", t),
    "legend_label": lambda f, t: f["panels"][0]["series"][0].__setitem__("legend_label", t),
    "panel.title": lambda f, t: f["panels"][0].__setitem__("title", t),
    "fig.title": lambda f, t: f.__setitem__("title", t),
    "tick_label": lambda f, t: f["panels"][0]["x"].__setitem__("tick_labels", {"B1": t}),
}


def _with(field, text):
    f = fig("f", "bar", [copy.deepcopy(VM)])
    FIELDS[field](f, text)
    return spec([f])


# ----------------------------------------------------------------------------------------------- major 1
@pytest.mark.parametrize("field", sorted(FIELDS))
def test_review_smuggled_numbers_are_refused_in_every_drawn_field(field):
    for t in SMUGGLED:
        rep = validate_spec(_with(field, t))
        assert "numeric_data" in rep.kinds(), (field, t)
    for t in DRAWN_OK:
        rep = validate_spec(_with(field, t))
        assert rep.valid, (field, t, rep.errors)


def test_review_free_text_keeps_structure_but_refuses_numbers_with_units():
    for t in ("Sec. 6.2", "IEEE 33-bus system", "Sources 1, 2 and 3", "a [n] MW load", "two methods", "Table A.1"):
        assert scan_text(t) == [], t
    for t in ("load 120 %", "pipe 500 mm", "network 70/40 degC", "Fig. 0.81 MW", "eighty-one MW", "XII MW", "Ⅷ",
              "❽❶ MW", "八十一 MW", "Eq. 12.6 %"):
        assert scan_text(t), t
    d = spec([fig("f", "bar", [copy.deepcopy(VM)], notes="the unit 85 MW case")])
    assert "numeric_data" in validate_spec(d).kinds()


def test_review_element_references_are_confirmed_against_the_topology(tmp_path):
    assert scan_drawn_text("Source 1–3") == ([], [("source", "1"), ("source", "3")])
    assert scan_drawn_text("pipes 6, 24 and 27")[1] == [("pipe", "6"), ("pipe", "24"), ("pipe", "27")]
    assert scan_drawn_text("N19 and P2G1")[1] == [(None, "N19"), (None, "P2G1")]
    p = write_pkg(tmp_path / "p", history=False)
    for text, ok in (("B2 voltage", True), ("CHP 1", True), ("Pipe 2 flow", True), ("node B3", True),
                     ("pipe 500", False), ("Bus 7", False), ("P810", False), ("XII", False)):
        f = fig("f", "bar", [copy.deepcopy(VM)])
        f["panels"][0]["series"][0]["legend_label"] = text
        assert validate_spec(spec([f])).valid, text
        out = tmp_path / f"o_{ok}_{len(text)}"
        if ok:
            render(spec([f]), {"main": p}, out, formats=("png",))
        else:
            with pytest.raises(BindingError, match="not an element of the packages"):
                render(spec([f]), {"main": p}, out, formats=("png",))
            assert not out.exists() or not any(out.iterdir())


def test_review_cli_exit_for_an_unconfirmed_reference(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    f = fig("f", "bar", [copy.deepcopy(VM)])
    f["panels"][0]["series"][0]["legend_label"] = "pipe 500"
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps(spec([f])), encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "paperflow.plot", "render", str(sp), "--package", str(p), "--out",
                        str(tmp_path / "o")], cwd=REPO, capture_output=True, text=True, timeout=300)
    assert r.returncode == 2 and "pipe 500" in r.stderr


# ----------------------------------------------------------------------------------------------- major 2
def test_review_parity_of_a_ramp_package_with_itself_is_the_identity(tmp_path):
    ramp = write_pkg(tmp_path / "ramp", steps=6, scenario=True, history=False)     # all six steps share a timestamp
    f = fig("par", "parity", [{"x": {"label": "Reference", "unit": "kg/s"}, "y": {"unit": "kg/s"},
                               "series": [{"concept": "mass_flow", "carrier": "heat", "steps": {"which": "all"},
                                           "selection": {"element_type": "branch", "ids": ["P1"]},
                                           "reference_package": "ref"}]}])
    assert validate_spec(spec([f])).valid
    acc = {"main": PackageAccess("main", ramp), "ref": PackageAccess("ref", ramp)}
    panels, _b = bind_figure(f, acc)
    tr = panels[0].series[0].tracks[0]
    assert len(tr.x) == 6 and tr.x == tr.y and len(set(tr.y)) == 6


def test_review_parity_refuses_keys_that_repeat(tmp_path):
    ramp = write_pkg(tmp_path / "ramp", steps=3, scenario=True, history=False)
    plain = write_pkg(tmp_path / "plain", steps=3, history=False)
    a, b = PackageAccess("main", ramp), PackageAccess("ref", plain)
    with pytest.raises(BindingError, match="parameter ramp"):
        _join_keys(a, a.steps(), b, b.steps())
    kind, ky, kr = _join_keys(b, b.steps(), b, b.steps())
    assert kind == "timestamp" and ky == kr
    same = [dict(s, timestamp="2026-01-01T00:00") for s in b.steps()]
    kind, _ky, _kr = _join_keys(b, same, b, same)
    assert kind == "time_index"
    dup = [dict(s, time_index=0) for s in b.steps()][:2]
    with pytest.raises(BindingError, match="repeated"):
        _join_keys(b, [dict(d, timestamp="") for d in dup], b, b.steps())


# ----------------------------------------------------------------------------------------------- major 3
def _tamper(pkg, table, old, new):
    """Edit a table file and re-seal its sha256 / bytes in package.json (a package that passes the hash check but
    holds an invalid row)."""
    f = pkg / f"{table}.csv"
    txt = f.read_text(encoding="utf-8-sig")
    assert old in txt
    f.write_text(txt.replace(old, new, 1), encoding="utf-8-sig")
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    for e in mf["files"]:
        if e["path"] == f.name:
            e["sha256"] = hashlib.sha256(f.read_bytes()).hexdigest()
            e["bytes"] = f.stat().st_size
    (pkg / "package.json").write_text(json.dumps(mf, indent=1), encoding="utf-8")


def test_review_blank_value_without_a_flag_is_a_package_problem(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    _tamper(p, "results_nodes", "B2,2,Vm,p.u.,0.99,solved,", "B2,2,Vm,p.u.,,solved,")
    out = tmp_path / "o"
    with pytest.raises(PackageProblem, match="no flag"):
        render(spec([fig("f", "bar", [VM])]), {"main": p}, out, formats=("png",))
    assert not out.exists() or not any(out.iterdir())
    q = write_pkg(tmp_path / "q", history=False)
    _tamper(q, "results_nodes", "B2,2,Vm,p.u.,0.99,solved,", "B2,2,Vm,kV,0.99,solved,")
    with pytest.raises(PackageProblem, match="unit"):
        render(spec([fig("f", "bar", [VM])]), {"main": q}, tmp_path / "o2", formats=("png",))
    r = write_pkg(tmp_path / "r", history=False)
    _tamper(r, "results_nodes", "B2,2,Vm,p.u.,0.99,solved,", "B2,2,Vm,p.u.,0.99,solved,stagnant")
    with pytest.raises(PackageProblem, match="finite value"):
        render(spec([fig("f", "bar", [VM])]), {"main": r}, tmp_path / "o3", formats=("png",))
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps(spec([fig("f", "bar", [VM])])), encoding="utf-8")
    rc = subprocess.run([sys.executable, "-m", "paperflow.plot", "render", str(sp), "--package", str(p), "--out",
                         str(tmp_path / "o4")], cwd=REPO, capture_output=True, text=True, timeout=300).returncode
    assert rc == 4


# ----------------------------------------------------------------------------------------------- major 4
def test_review_temperature_differences_are_never_offset(tmp_path):
    p = write_pkg(tmp_path / "p", temp_update=True)
    for unit in ("degC", "K"):
        f = fig("dt", "convergence", [{"x": {"concept": "iteration"}, "y": {"unit": unit},
                                       "series": [{"concept": "update_per_iteration", "carrier": "heat"}]}])
        assert validate_spec(spec([f])).valid
        panels, _b = bind_figure(f, {"main": PackageAccess("main", p)})
        assert panels[0].series[0].tracks[0].y == [2.0 ** (-k) for k in range(5)], unit
    absolute = fig("t", "network_profile", [{"x": {"concept": "route_position"}, "y": {"unit": "K"},
                                             "series": [{"concept": "supply_temperature", "carrier": "heat",
                                                         "selection": {"route": ["H1", "H2"]}}]}])
    panels, _b = bind_figure(absolute, {"main": PackageAccess("main", p)})
    assert panels[0].series[0].tracks[0].y[0] == 70.0 + 273.15          # absolute temperatures keep the offset


def test_review_mapping_requires_k_terms_to_be_differences(tmp_path):
    from paperflow.plot.mapping import CONCEPTS_FILE, UNITS_FILE, Mapping, MappingError
    doc = json.loads(CONCEPTS_FILE.read_text(encoding="utf-8"))
    t = doc["concepts"]["update_per_iteration"]["carriers"]["heat"]["alternatives"][0]["terms"][0]
    assert t["unit"] == "K" and t["difference"] is True
    del t["difference"]
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(MappingError, match="difference"):
        Mapping(bad, UNITS_FILE)


# ----------------------------------------------------------------------------------------------- major 5
def _two_panels(sel_a, sel_b, shared="shared_x", **y):
    pa = {"x": {"concept": "element"}, "y": dict(y.get("ya", {"unit": "kg/s"})),
          "series": [{"concept": "mass_flow", "carrier": "heat", "selection": sel_a}]}
    pb = {"x": {"concept": "element"}, "y": dict(y.get("yb", {"unit": "kg/s"})),
          "series": [{"concept": "mass_flow", "carrier": "heat", "selection": sel_b}]}
    f = fig("sh", "bar", [pa, pb], rows=2, cols=1)
    f["layout"][shared] = True
    return spec([f])


def test_review_shared_axes_need_identical_categories_and_units(tmp_path):
    a, b = {"element_type": "branch", "ids": ["P1"]}, {"element_type": "branch", "ids": ["P2", "P3"]}
    rep = validate_spec(_two_panels(a, b))
    assert any("shared_x" in e["path"] for e in rep.errors)
    assert validate_spec(_two_panels(a, dict(a))).valid
    rep = validate_spec(_two_panels(a, a, "shared_y", ya={"unit": "kg/s"}, yb={"unit": "t/h"}))
    assert any("shared_y" in e["path"] for e in rep.errors)
    assert validate_spec(_two_panels(a, b, "shared_y", ya={"unit": "kg/s"}, yb={"unit": "kg/s"})).valid

    class P:                                          # bound panels with different categories (binder-level guard)
        def __init__(self, cats):
            self.x_kind, self.categories, self.x_unit, self.y_units = "category", cats, None, {"y": "kg/s"}
    with pytest.raises(BindingError, match="categories differ"):
        check_shared_axes({"layout": {"shared_x": True}}, [P([(0.0, "P1")]), P([(0.0, "P2")])])
    check_shared_axes({"layout": {"shared_x": True}}, [P([(0.0, "P1")]), P([(0.0, "P1")])])


# ----------------------------------------------------------------------------------------------- major 6
def _series_panel(ct, groups, labels=("Heat", "Electricity")):
    ss = [{"concept": "device_heat_power", "selection": {"element_type": "device", "ids": ["CHP1"]},
           "legend_label": labels[0]},
          {"concept": "device_electric_power", "selection": {"element_type": "device", "ids": ["CHP1"]},
           "legend_label": labels[1]}]
    for s, g in zip(ss, groups):
        if g:
            s["group"] = g
    return fig("g", ct, [{"x": {"concept": "series"}, "y": {"unit": "MW"}, "series": ss}])


def test_review_bars_over_series_need_groups_and_unique_labels(tmp_path):
    for ct in ("stacked_bar", "grouped_bar"):
        assert not validate_spec(spec([_series_panel(ct, (None, None))])).valid
        assert validate_spec(spec([_series_panel(ct, ("chp", "chp"))])).valid
        assert not validate_spec(spec([_series_panel(ct, ("chp", "chp"), ("Same", "Same"))])).valid
    assert validate_spec(spec([_series_panel("grouped_bar", ("a", "b"), ("Same", "Same"))])).valid
    box = fig("b", "box", [{"x": {"concept": "series"}, "series": [
        {"concept": "supply_temperature", "carrier": "heat", "selection": {"all": True}, "legend_label": "T"},
        {"concept": "return_temperature", "carrier": "heat", "selection": {"all": True}, "legend_label": "T"}]}])
    assert not validate_spec(spec([box])).valid
    bar = fig("b1", "bar", [{"x": {"concept": "series"}, "series": [{"concept": "electric_slack_power", "group": "x"}]}])
    assert not validate_spec(spec([bar])).valid


def test_review_stacked_group_is_one_column(tmp_path):
    from paperflow.plot.mapping import default_mapping
    from paperflow.plot.style import house_style
    from paperflow.plot.templates import draw_figure
    p = write_pkg(tmp_path / "p", history=False)
    f = _series_panel("stacked_bar", ("chp", "chp"))
    panels, _b = bind_figure(f, {"main": PackageAccess("main", p)})
    assert [s.tracks[0].x for s in panels[0].series] == [[0], [0]] and panels[0].categories == [(0, "chp")]
    with house_style():
        mf = draw_figure(f, panels, default_mapping())
    ax = mf.axes[0]
    bars = [r for r in ax.patches if r.get_height() != 0]
    heat, el = panels[0].series[0].tracks[0].y[0], panels[0].series[1].tracks[0].y[0]
    assert len(bars) == 2 and bars[0].get_x() == bars[1].get_x()
    assert math.isclose(bars[1].get_y(), heat) and math.isclose(bars[1].get_height(), el)
    assert [t.get_text() for t in ax.get_xticklabels()] == ["Chp"]
    g = _series_panel("grouped_bar", ("chp", "chp"))
    panels, _b = bind_figure(g, {"main": PackageAccess("main", p)})
    with house_style():
        mg = draw_figure(g, panels, default_mapping())
    xs = sorted(r.get_x() + r.get_width() / 2 for r in mg.axes[0].patches if r.get_height() != 0)
    assert len(xs) == 2 and math.isclose(xs[0] + xs[1], 0.0, abs_tol=1e-12)      # side by side around category 0


# ----------------------------------------------------------------------------------------------- major 7, minors
@pytest.fixture()
def rendered(tmp_path):
    pk = write_pkg(tmp_path / "pkg")
    f = fig("prof", "network_profile", [{"x": {"concept": "route_position"}, "y": {"unit": "degC"},
                                         "series": [{"concept": "supply_temperature", "carrier": "heat",
                                                     "legend_label": "Supply",
                                                     "selection": {"route": ["H1", "H2", "H3", "H4"]}}]}])
    out = render(spec([f]), {"main": pk}, tmp_path / "figs", formats=("png", "pdf"))
    return pk, f, out[0]


def test_review_check_a_regenerated_package_passes(rendered, tmp_path):
    pk, _f, out = rendered
    regen = tmp_path / "regen"
    shutil.copytree(pk, regen)
    mf = json.loads((regen / "package.json").read_text(encoding="utf-8"))
    mf["created_utc"] = "2030-01-01T00:00:00Z"                  # a volatile field; run_id and tables unchanged
    (regen / "package.json").write_text(json.dumps(mf, indent=1), encoding="utf-8")
    rep = check(out["provenance"], packages={"main": regen})
    assert rep.status == "PASS", rep.to_dict()
    assert any("informational" in d for n, ok, d in rep.checks if n.endswith("package.json") and ok)
    f2 = regen / "results_nodes.csv"
    f2.write_text(f2.read_text(encoding="utf-8-sig").replace("70.0", "71.0"), encoding="utf-8-sig")
    assert check(out["provenance"], packages={"main": regen}).status == "FAIL"


def test_review_package_paths_are_relative_to_the_sidecar(rendered, tmp_path, monkeypatch):
    pk, _f, out = rendered
    prov = json.loads(out["provenance"].read_text(encoding="utf-8"))
    rec = prov["packages"]["main"]
    assert rec["path"] == "../pkg" and rec["path_base"] == "sidecar_dir" and "\\" not in rec["path"]
    monkeypatch.chdir(tmp_path / "pkg")                       # check from any directory
    assert check(out["provenance"]).status == "PASS"


def test_review_digest_version_and_code_changes(rendered, tmp_path):
    _pk, _f, out = rendered
    prov = json.loads(out["provenance"].read_text(encoding="utf-8"))
    assert prov["data_digest_version"] == 1
    bad = copy.deepcopy(prov)
    bad["data_digest"] = "0" * 64
    p1 = out["provenance"].parent / "same_code.provenance.json"
    p1.write_text(json.dumps(bad), encoding="utf-8")
    assert check(p1).status == "FAIL"                         # same code: the data changed
    bad["code"]["source_sha256"] = "1" * 64
    p2 = out["provenance"].parent / "other_code.provenance.json"
    p2.write_text(json.dumps(bad), encoding="utf-8")
    rep = check(p2)
    d = dict((n, (ok, det)) for n, ok, det in rep.checks)
    assert d["data_digest"][0] is None and "code changed" in d["data_digest"][1]


def test_review_skipped_rerender_is_partial_and_tolerant_comparison_decides(rendered, tmp_path):
    pk, f, out = rendered
    pp = out["provenance"]
    rep = check(pp, rerender=False)
    assert rep.status == "PARTIAL" and "--no-rerender" in dict((n, d) for n, _o, d in rep.checks)["rerender"]
    r = subprocess.run([sys.executable, "-m", "paperflow.plot", "check", str(pp), "--no-rerender"], cwd=REPO,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 6 and "PARTIAL" in r.stdout
    prov = json.loads(pp.read_text(encoding="utf-8"))
    prov["environment"]["matplotlib"] = "0.0.0"               # another matplotlib: the tolerant comparison decides
    other = pp.parent / "other_env.provenance.json"
    other.write_text(json.dumps(prov), encoding="utf-8")
    rep = check(other)
    assert rep.status == "PASS" and any(n == "rerender:png~" and ok for n, ok, _d in rep.checks), rep.to_dict()
    g = copy.deepcopy(f)                                      # an image of other data, re-sealed in the sidecar
    g["panels"][0]["series"][0]["selection"]["route"] = ["H1", "H2"]
    alt = render(spec([g]), {"main": pk}, tmp_path / "alt", formats=("png",))[0]
    shutil.copyfile(alt["files"]["png"], pp.parent / "prof.png")
    prov["outputs"]["png"]["sha256"] = hashlib.sha256((pp.parent / "prof.png").read_bytes()).hexdigest()
    other.write_text(json.dumps(prov), encoding="utf-8")
    assert check(other).status == "FAIL"


def test_review_extract_is_not_part_of_the_code_hash():
    rec = rmod.code_record()
    files = sorted(p.name for p in rmod.HERE.rglob("*.py") if "tests" not in p.parts)
    assert "extract.py" in files and rec["n_files"] == len([p for p in rmod.HERE.rglob("*") if p.is_file() and
                                                           p.suffix in (".py", ".json") and not {"tests", "examples",
                                                           "__pycache__"} & set(p.relative_to(rmod.HERE).parts)]) - 1


def test_review_cjk_text_without_a_covering_font_is_a_render_error(tmp_path, monkeypatch):
    from paperflow.plot import style
    p = write_pkg(tmp_path / "p", history=False)
    f = fig("zh", "bar", [dict(copy.deepcopy(VM), y={"label": "电压 (p.u.)"})])
    monkeypatch.setattr(style, "find_cjk_font", lambda texts=None, name=None: None)
    with pytest.raises(RenderError, match="no installed font"):
        render(spec([f]), {"main": p}, tmp_path / "o", formats=("png",))
    assert not (tmp_path / "o").exists() or not any((tmp_path / "o").iterdir())
    monkeypatch.undo()
    font = style.find_cjk_font(["电压"])
    if font is None:
        pytest.skip("no CJK font installed here")
    out = render(spec([f]), {"main": p}, tmp_path / "o2", formats=("png",))[0]
    env = json.loads(out["provenance"].read_text(encoding="utf-8"))["environment"]
    assert env["cjk_fallback_font"] == font["name"] and len(env["cjk_font_sha256"]) == 64 and env["cjk_font_file"]


def test_review_json_output_survives_a_legacy_console_encoding(tmp_path):
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    r = subprocess.run([sys.executable, "-m", "paperflow.plot", "list-concepts", "--json"], cwd=REPO, env=env,
                       capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr
    doc = json.loads(r.stdout.decode("ascii"))
    assert any(c["label_zh"] for c in doc["concepts"])
    bad = tmp_path / "bad.json"
    d = spec([fig("f", "bar", [dict(copy.deepcopy(VM), title="八十一 MW")])])
    bad.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    for args in (["validate-spec", str(bad)], ["validate-spec", str(bad), "--json"]):
        r = subprocess.run([sys.executable, "-m", "paperflow.plot", *args], cwd=REPO, env=env, capture_output=True,
                           timeout=300)
        assert r.returncode == 2 and b"Traceback" not in r.stderr, r.stderr


def test_review_publishing_is_all_or_nothing(tmp_path, monkeypatch):
    p = write_pkg(tmp_path / "p", history=False)
    d = spec([fig("a", "bar", [VM]), fig("b", "bar", [VM])])
    out = tmp_path / "out"
    out.mkdir()
    (out / "b.png").write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        render(d, {"main": p}, out, formats=("png",), overwrite=False)
    assert sorted(x.name for x in out.iterdir()) == ["b.png"]
    render(d, {"main": p}, out, formats=("png",))                       # a first full publication
    before = {x.name: x.read_bytes() for x in out.iterdir()}
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):                         # the second figure's existing sidecar is held open (Windows)
        if str(src).endswith(os.sep + "b.provenance.json") and ".replaced" in str(dst):
            calls["n"] += 1
            raise PermissionError("locked by a viewer")
        return real(src, dst)
    monkeypatch.setattr(rmod.os, "replace", flaky)
    d2 = copy.deepcopy(d)
    for fg in d2["figures"]:
        fg["title"] = "Another title"
    with pytest.raises(PermissionError):
        render(d2, {"main": p}, out, formats=("png",))
    monkeypatch.undo()
    assert calls["n"] == 1
    assert {x.name: x.read_bytes() for x in out.iterdir() if not x.name.startswith(".")} == before    # rolled back
    assert not [x for x in out.iterdir() if x.name.startswith(".plot.partial-")]


def test_review_steps_and_sign_transforms(tmp_path):
    s = fig("s", "bar", [{"x": {"concept": "time_index"},
                          "series": [{"concept": "electric_slack_power", "steps": {"time_index": [2, 0, 1]}}]}])
    assert any("increasing" in e["message"] for e in validate_spec(spec([s])).errors)
    cold = {"x": {"concept": "series"},
            "series": [{"concept": "network_cooling_loss", "carrier": "cold", "transform": {"sign": "negated"}}]}
    rep = validate_spec(spec([fig("c", "bar", [cold])]))
    assert "sign_convention" in rep.kinds()
    labelled = copy.deepcopy(cold)
    labelled["y"] = {"label": "Cooling gained (MW)"}
    labelled["series"][0]["legend_label"] = "Cooling gained"
    assert validate_spec(spec([fig("c", "bar", [labelled])])).valid
    p = write_pkg(tmp_path / "p", history=False)
    va = fig("v", "bar", [{"x": {"concept": "element"}, "series": [
        {"concept": "voltage_angle", "selection": {"ids": ["B2"]}, "transform": {"sign": "negated"}}]}])
    panels, _b = bind_figure(va, {"main": PackageAccess("main", p)})
    assert panels[0].series[0].label == "Voltage angle (negated)"


def test_review_layout_size_thinning_markers_units_axisbelow(tmp_path):
    from paperflow.plot.style import RC, display_unit, figure_size
    from paperflow.plot.templates import _thin
    assert figure_size({"rows": 1, "cols": 4, "size": "single_column"})[0] == pytest.approx(14.0)
    assert figure_size({"rows": 2, "cols": 2, "size": "double_column"}) == pytest.approx((7.16, 5.2))
    assert _thin(84) == 4 and _thin(20) == 1 and _thin(108, 2.6) == 7
    assert RC["axes.axisbelow"] is True and display_unit("degC") == "°C" and display_unit("m3/h") == "m³/h"
    p = write_pkg(tmp_path / "p", history=False)
    line = fig("l", "line", [{"x": {"concept": "element"}, "y": {"unit": "degC"},
                              "series": [{"concept": "supply_temperature", "carrier": "heat", "selection": {"all": True}}]}])
    from paperflow.plot.mapping import default_mapping
    from paperflow.plot.style import house_style
    from paperflow.plot.templates import draw_figure
    panels, _b = bind_figure(line, {"main": PackageAccess("main", p)})
    with house_style():
        mf = draw_figure(line, panels, default_mapping())
    ln = [x for x in mf.axes[0].get_lines() if not x.get_label().startswith("_")][0]
    assert ln.get_linestyle() == "None" and ln.get_marker() not in ("", "None")      # unrelated elements: markers only
    assert mf.axes[0].get_ylabel() == "Supply temperature (°C)"


def test_review_collapsed_layout_is_a_render_error(tmp_path, monkeypatch):
    from paperflow.plot import templates
    p = write_pkg(tmp_path / "p", history=False)
    real = templates.draw_figure

    def collapsing(*a, **k):
        f = real(*a, **k)
        warnings.warn("constrained_layout not applied because axes sizes collapsed to zero.")
        return f
    monkeypatch.setattr(templates, "draw_figure", collapsing)
    with pytest.raises(RenderError, match="collapsed"):
        render(spec([fig("f", "bar", [VM])]), {"main": p}, tmp_path / "o", formats=("png",))


def test_review_legend_over_data_moves_and_coinciding_series_are_noted(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    f = fig("lg", "line", [{"x": {"concept": "route_position"}, "legend": {"show": True, "position": "center"},
                            "series": [{"concept": "supply_temperature", "carrier": "heat", "legend_label": "A",
                                        "selection": {"route": ["H1", "H2", "H3", "H4"]}},
                                       {"concept": "supply_temperature", "carrier": "heat", "legend_label": "B",
                                        "selection": {"route": ["H1", "H2", "H3", "H4"]}}]}])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = render(spec([f]), {"main": p}, tmp_path / "o", formats=("png",))[0]
    notes = json.loads(out["provenance"].read_text(encoding="utf-8"))["notes"]
    assert any("identical values" in n for n in notes)
    assert any(issubclass(w.category, rmod.RenderNote) for w in caught)
    bars = fig("lb", "grouped_bar", [{"x": {"concept": "element"}, "y": {"unit": "MW"},
                                      "legend": {"show": True, "position": "upper left"},
                                      "series": [{"concept": "device_heat_power", "selection": {"ids": ["CHP1", "CHP2"]}},
                                                 {"concept": "device_electric_power",
                                                  "selection": {"ids": ["CHP1", "CHP2"]}}]}])
    out = render(spec([bars]), {"main": p}, tmp_path / "o2", formats=("png",))[0]
    notes = json.loads(out["provenance"].read_text(encoding="utf-8"))["notes"]
    assert any("'upper left') covered drawn data" in n for n in notes), notes


def test_review_full_spec_still_renders_and_checks(tmp_path):
    main = write_pkg(tmp_path / "main", steps=3)
    ref = write_pkg(tmp_path / "ref", steps=3, label="ref")
    out = render(full_spec(), {"main": main, "ref": ref}, tmp_path / "out", formats=("png",))
    assert check(out[0]["provenance"]).status == "PASS"
