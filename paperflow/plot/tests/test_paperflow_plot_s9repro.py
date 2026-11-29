"""paperflow.plot <- S9 packages (paperflow.repro.export, adapter 's9-repro').

The adapter's dictionary is a callable extra_dictionary() and is registered on the one ADAPTER_DICTIONARIES line;
check_against_dictionary is clean, and skips (and lists) the terms of an adapter whose module is not in the tree.
residual_per_iteration 'system' resolves by the package's own dictionary text: max_power_mismatch_MW for an S9
integrated package, coupling_mismatch for an S9 decomposed package, and never the Barry adapter's coupling_mismatch
on an S9 package (or the S9 one on a Barry package).  Liu Fig. 13 rendered from a synthetic S9-style package pair
draws exactly the package histories.  Every value here is a synthetic test number made up in this file, never a
paper's or a real run's.  Tests that need paperflow.repro skip when it is absent; the example checks skip when the
CC BY example is absent (public-release tree).
"""
import hashlib
import json
import re
import sys
import types

import pytest

from paperflow_plot_testkit import DEVICES, REPO, _branches, _nodes

from iesresults.writer import PackageWriter
from paperflow.plot import mapping as M
from paperflow.plot.mapping import AdapterUnavailable, Mapping, MappingError, check_against_dictionary

EXAMPLE = REPO / "paperflow" / "plot" / "examples" / "liu2016_barry"
S9_SPEC = EXAMPLE / "specs" / "s9_repro.figspec.json"


def _s9_export():
    try:
        from paperflow.repro.export import export as X
    except ModuleNotFoundError as exc:
        if exc.name in ("paperflow.repro", "paperflow.repro.export", "paperflow.repro.export.export"):
            pytest.skip(f"paperflow.repro is not in this tree ({exc})")
        raise
    return X


# synthetic histories (made up here): an integrated (Newton) package and a decomposed (outer loop) package
INTEGRATED = {"max_power_mismatch_MW": [3.25, 0.5, 0.0625, 4.0e-5, 1.5e-11],
              "coupling_mismatch": [0.75, 0.125, 1.0e-3, 2.0e-7, 0.0],
              "electric_mismatch_MVA": [3.25, 0.25, 0.0625, 4.0e-5, 1.5e-11],
              "step_inf": [None, 0.5, 0.25, 0.01, 1.0e-6]}
DECOMPOSED = {"coupling_mismatch": [1.25, 0.375, 0.125, 0.0390625, 0.01171875, 3.5e-3, 1.0e-3],
              "P_slack_iterate": [0.4, 0.45, 0.47, 0.475, 0.476, 0.4762, 0.47625],
              "Phi_slack_iterate": [0.9, 0.95, 0.97, 0.975, 0.976, 0.9762, 0.97625]}


def _history_rows(hist: dict, units: dict) -> list:
    rows = []
    for q, vals in hist.items():
        for k, v in enumerate(vals):
            if v is None:          # S9 writes no step_inf at the starting point; flag a NaN to exercise the skip rule
                rows.append(("system", 1, k, q, units[q], float("nan"), "not_applicable"))
            else:
                rows.append(("system", 1, k, q, units[q], float(v), ""))
    return rows


def write_s9_style(out, hist: dict, extra: dict, *, label="s9", run_adapter="s9-repro"):
    """A package shaped like an S9 export: run.adapter 's9-repro', manifest adapter 'iescore-result' (export_result's
    writer), convergence_history rows on carrier 'system', the adapter's dictionary as the writer's extra entries."""
    units = {q[3]: v[0] for q, v in extra.items() if len(q) == 4}
    run = {"engine": "synthetic", "engine_version": "0", "adapter": run_adapter, "case_name": label, "label": label}
    adapter = {"name": "iescore-result", "fills": ["synthetic"], "not_filled": [],
               "empty_tables": {t: "synthetic S9-style package: convergence and its history only"
                                for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system")}}
    hinfo = {"captured": True, "method": "synthetic S9-style history", "carriers": ["system"], "source": "derived"}
    with PackageWriter(out, run, overwrite=True, history=hinfo, adapter=adapter, extra_dictionary=extra,
                       environment={"platform": "synthetic"}) as w:
        w.write_topology({"nodes": _nodes(False), "branches": _branches(False), "devices": DEVICES,
                          "networks": [dict(carrier="electric", quantity="baseMVA", unit="MVA", value=100.0,
                                            source="input")]})
        w.add_step(0, "", {"convergence": [("system", "system", "system", "", "converged", "-", 1, "derived", "")],
                           "convergence_history": _history_rows(hist, units)})
        w.close()
    return out


@pytest.fixture(scope="module")
def s9_pair(tmp_path_factory):
    X = _s9_export()
    d = tmp_path_factory.mktemp("s9pair")
    extra = X.extra_dictionary()
    return {"main": write_s9_style(d / "main", DECOMPOSED, extra, label="dec"),
            "integrated": write_s9_style(d / "integrated", INTEGRATED, extra, label="int")}


def fig13_spec(**over):
    """Fig. 13 as the example draws it (this file's own text: no quote of the article)."""
    f = {"figure_id": "fig13", "source": {"page": 1, "caption_quote": "A synthetic convergence figure"},
         "chart_type": "convergence", "title": "Values: synthetic packages",
         "layout": {"rows": 1, "cols": 1, "size": "single_column"},
         "panels": [{"x": {"concept": "iteration", "label": "Iteration", "scale": "linear"},
                     "y": {"unit": "MW", "scale": "linear", "label": "Mismatches (MW)"},
                     "series": [{"concept": "residual_per_iteration", "carrier": "system", "package": "main",
                                 "legend_label": "Decomposed method", "history": {"stage": "concat"},
                                 "style": {"marker": "diamond", "color": "gray"}},
                                {"concept": "residual_per_iteration", "carrier": "system", "package": "integrated",
                                 "legend_label": "Integrated method", "history": {"stage": "concat"},
                                 "style": {"marker": "circle", "color": "black"}}],
                     "legend": {"show": True, "position": "upper right"}}]}
    f.update(over)
    return {"schema": "paperflow-figspec/v1", "paper": {"paper_id": "mini_paper"}, "figures": [f]}


def _package_history(pkg_dir, quantity):
    """(iterations, values) of one convergence_history quantity, read straight from the package (iesresults)."""
    from iesresults import read_package
    rows = sorted(read_package(pkg_dir).rows("convergence_history", quantity=quantity, carrier="system"),
                  key=lambda r: (r["stage"], r["iteration"]))
    return rows


# ------------------------------------------------------------------------------------------------ the adapter registry
def test_registry_names_s9_on_one_line_and_the_sandbox_copy_empties_it():
    src = (REPO / "paperflow" / "plot" / "mapping.py").read_text(encoding="utf-8")
    lines = re.findall(r"(?m)^ADAPTER_DICTIONARIES = \{.*\}$", src)
    assert len(lines) == 1 and '"s9-repro": "paperflow.repro.export.export"' in lines[0]
    assert M.ADAPTER_DICTIONARIES["s9-repro"] == "paperflow.repro.export.export"
    from paperflow.plot import extract as ex
    sand = ex._sanitized_mapping_source()
    assert "ADAPTER_DICTIONARIES = {}" in sand and "paperflow.repro.export.export" not in sand


def test_s9_dictionary_loads_from_its_callable():
    X = _s9_export()
    assert not hasattr(X, "EXTRA_DICTIONARY") and callable(X.extra_dictionary)
    d = M._extra_dictionary("s9-repro")
    assert d == X.extra_dictionary() and X.ADAPTER == "s9-repro"
    for q in ("max_power_mismatch_MW", "coupling_mismatch"):
        assert d[("convergence_history", "system", "system", q)][0] == "MW"


def test_extra_dictionary_forms(tmp_path, monkeypatch):
    entry = {("convergence_history", "system", "system", "q_syn"): ("MW", "合成量", "a synthetic quantity")}
    attr = types.ModuleType("pfp_s9t_attr")
    attr.EXTRA_DICTIONARY = entry
    call = types.ModuleType("pfp_s9t_call")
    call.extra_dictionary = lambda: dict(entry)
    neither = types.ModuleType("pfp_s9t_neither")
    wrong = types.ModuleType("pfp_s9t_wrong")
    wrong.extra_dictionary = lambda: [1]
    for mod in (attr, call, neither, wrong):
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
    (tmp_path / "pfp_s9t_brokendep.py").write_text("import pfp_s9t_no_such_dependency\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    reg = {"a": "pfp_s9t_attr", "c": "pfp_s9t_call", "n": "pfp_s9t_neither", "w": "pfp_s9t_wrong",
           "gone": "pfp_s9t_absent_pkg.export", "dep": "pfp_s9t_brokendep"}
    for k, v in reg.items():
        monkeypatch.setitem(M.ADAPTER_DICTIONARIES, k, v)
    assert M._extra_dictionary("a") == entry and M._extra_dictionary("c") == entry
    with pytest.raises(MappingError, match="neither EXTRA_DICTIONARY nor extra_dictionary"):
        M._extra_dictionary("n")
    with pytest.raises(MappingError, match="not a dict"):
        M._extra_dictionary("w")
    with pytest.raises(AdapterUnavailable):
        M._extra_dictionary("gone")
    with pytest.raises(ModuleNotFoundError) as ei:      # a missing DEPENDENCY of a present module is a real error
        M._extra_dictionary("dep")
    assert not isinstance(ei.value, AdapterUnavailable) and ei.value.name == "pfp_s9t_no_such_dependency"
    with pytest.raises(MappingError, match="no registered dictionary"):
        M._extra_dictionary("unregistered-adapter")


def test_check_against_dictionary_has_no_problems():
    skipped = []
    assert check_against_dictionary(skipped=skipped) == []
    try:
        import paperflow.repro.export.export  # noqa: F401
    except ModuleNotFoundError as exc:
        if exc.name not in ("paperflow.repro", "paperflow.repro.export", "paperflow.repro.export.export"):
            raise
        assert skipped and all("s9-repro" in s for s in skipped)   # a tree without paperflow.repro: skipped, listed
    else:
        assert skipped == []


def test_check_against_dictionary_skips_an_absent_adapter_module(monkeypatch):
    monkeypatch.setitem(M.ADAPTER_DICTIONARIES, "s9-repro", "pfp_s9t_absent_pkg.export.export")
    skipped = []
    assert check_against_dictionary(skipped=skipped) == []
    assert len(skipped) == 2 and all("(adapter s9-repro): not checked" in s for s in skipped)
    assert {s.split(" ")[2].split(":")[-1] for s in skipped} == {"max_power_mismatch_MW", "coupling_mismatch"}


def test_check_against_dictionary_catches_a_wrong_s9_phrase(tmp_path):
    _s9_export()
    from paperflow.plot.mapping import CONCEPTS_FILE, UNITS_FILE
    doc = json.loads(CONCEPTS_FILE.read_text(encoding="utf-8"))
    alts = doc["concepts"]["residual_per_iteration"]["carriers"]["system"]["alternatives"]
    alts[2]["terms"][0]["phrase"] = "coupling residual of the outer iteration"      # the Barry adapter's meaning
    p = tmp_path / "c.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    probs = check_against_dictionary(Mapping(p, UNITS_FILE))
    assert len(probs) == 1 and "coupling_mismatch" in probs[0] and "phrase" in probs[0]


# ------------------------------------------------------------------------------------------------ the mapping
def test_mapping_resolves_both_alternatives():
    m = Mapping()
    assert m.version == "1.2.0"
    alts = m.alternatives("residual_per_iteration", "system")
    got = [(a["terms"][0]["quantity"], a["terms"][0].get("adapter"), a["terms"][0]["unit"], a["combine"], a["sign"])
           for a in alts]
    assert got == [("coupling_mismatch", "barry-liu2016", "MW", "single", 1),
                   ("max_power_mismatch_MW", "s9-repro", "MW", "single", 1),
                   ("coupling_mismatch", "s9-repro", "MW", "single", 1)]
    assert m.units_of("residual_per_iteration", "system") == {"MW"}
    listed = next(r for r in m.listing() if (r["concept"], r["carrier"]) == ("residual_per_iteration", "system"))
    assert [t["adapter"] for a in listed["alternatives"] for t in a["terms"]] == ["barry-liu2016", "s9-repro",
                                                                                 "s9-repro"]


def test_a_history_concept_maps_to_single_quantities(tmp_path):
    from paperflow.plot.mapping import CONCEPTS_FILE, UNITS_FILE
    doc = json.loads(CONCEPTS_FILE.read_text(encoding="utf-8"))
    alt = doc["concepts"]["residual_per_iteration"]["carriers"]["system"]["alternatives"][1]
    alt["combine"] = "sum"
    alt["terms"] = alt["terms"] * 2
    p = tmp_path / "c.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(MappingError, match="per-iteration concept maps to single"):
        Mapping(p, UNITS_FILE)


# ------------------------------------------------------------------------------------------------ binding
def _bind(spec_doc, packages):
    from paperflow.plot.bind import PackageAccess, bind_figure
    return bind_figure(spec_doc["figures"][0], {n: PackageAccess(n, p) for n, p in packages.items()})


def test_binding_takes_the_alternative_the_package_dictionary_describes(s9_pair, tmp_path):
    panels, b = _bind(fig13_spec(), s9_pair)
    qs = [(q["package"], q["quantity"], q["alternative"], q["unit"]) for q in b.queries]
    assert qs == [("main", "coupling_mismatch", 2, "MW"), ("integrated", "max_power_mismatch_MW", 1, "MW")]
    # the integrated package also holds coupling_mismatch: alternative 1 comes first, as registered
    assert _package_history(s9_pair["integrated"], "coupling_mismatch")
    # a Barry-adapter package: its own coupling_mismatch (alternative 0), never an S9 term
    from iesresults.adapters.barry_liu2016 import EXTRA_DICTIONARY as BARRY
    barry = write_s9_style(tmp_path / "barry", {"coupling_mismatch": [None, 0.5, 0.25]}, BARRY,
                           label="barry", run_adapter="barry-liu2016")
    f = fig13_spec()
    f["figures"][0]["panels"][0]["series"] = f["figures"][0]["panels"][0]["series"][:1]
    panels, b = _bind(f, {"main": barry})
    assert [(q["quantity"], q["alternative"]) for q in b.queries] == [("coupling_mismatch", 0)]
    assert panels[0].series[0].tracks[0].y == [0.5, 0.25] and panels[0].series[0].tracks[0].x == [1, 2]


def test_a_quantity_name_with_another_meaning_is_missing(tmp_path):
    from paperflow.plot.errors import MissingQuantity
    other = {("convergence_history", "system", "system", "coupling_mismatch"):
             ("MW", "另一种残差", "a residual of some other method")}
    p = write_s9_style(tmp_path / "other", {"coupling_mismatch": [1.0, 0.5]}, other, label="other",
                       run_adapter="someone-else")
    f = fig13_spec()
    f["figures"][0]["panels"][0]["series"] = f["figures"][0]["panels"][0]["series"][:1]
    with pytest.raises(MissingQuantity, match="another meaning"):
        _bind(f, {"main": p})


def test_list_concepts_marks_presence_by_meaning(s9_pair, capsys):
    from paperflow.plot import cli
    assert cli.main(["list-concepts", "--package", str(s9_pair["main"]), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["concepts"]
    av = {(r["concept"], r["carrier"]): r["available"] for r in rows}
    assert av[("residual_per_iteration", "system")] is True
    assert av[("electric_slack_iterate", "system")] is False     # the Barry term's meaning, not the S9 one's


# ------------------------------------------------------------------------------------------------ render
def test_fig13_render_draws_the_package_histories_exactly(s9_pair, tmp_path):
    pytest.importorskip("matplotlib")
    from paperflow.plot.bind import data_digest
    from paperflow.plot.render import check, render
    from paperflow.plot.templates import draw_figure
    doc = fig13_spec()
    out = render(doc, s9_pair, tmp_path / "figs", formats=("png", "pdf"))[0]
    prov = json.loads(out["provenance"].read_text(encoding="utf-8"))
    panels, _b = _bind(doc, s9_pair)
    assert prov["data_digest"] == data_digest(panels)
    want = {"main": _package_history(s9_pair["main"], "coupling_mismatch"),
            "integrated": _package_history(s9_pair["integrated"], "max_power_mismatch_MW")}
    assert [r["value"] for r in want["main"]] == DECOMPOSED["coupling_mismatch"]
    assert [r["value"] for r in want["integrated"]] == INTEGRATED["max_power_mismatch_MW"]
    fig = draw_figure(doc["figures"][0], panels, None)
    lines = [ln for ln in fig.axes[0].get_lines() if not ln.get_label().startswith("_")]
    assert [ln.get_label() for ln in lines] == ["Decomposed method", "Integrated method"]
    for ln, name in zip(lines, ("main", "integrated")):
        assert list(map(float, ln.get_xdata())) == [float(r["iteration"]) for r in want[name]]
        assert list(map(float, ln.get_ydata())) == [r["value"] for r in want[name]]      # exactly, no tolerance
    assert prov["data"]["n_points"] == len(DECOMPOSED["coupling_mismatch"]) + len(INTEGRATED["max_power_mismatch_MW"])
    assert set(prov["packages"]) == {"main", "integrated"}
    for n in ("main", "integrated"):
        assert prov["packages"][n]["package_json_sha256"] == hashlib.sha256(
            (s9_pair[n] / "package.json").read_bytes()).hexdigest()
    rep = check(out["provenance"])
    assert rep.status == "PASS", rep.to_dict()


def test_fig13_refuses_a_log_axis_at_a_zero_residual(s9_pair, tmp_path):
    """The integrated package's coupling_mismatch ends at 0.0: never drawn, but max_power_mismatch_MW is positive, so a
    log axis works for this pair; a log axis over a zero value is a render error (exit 5), never a silent drop."""
    pytest.importorskip("matplotlib")
    from paperflow.plot.errors import RenderError
    from paperflow.plot.render import render
    doc = fig13_spec()
    doc["figures"][0]["panels"][0]["y"]["scale"] = "log"
    assert render(doc, s9_pair, tmp_path / "log", formats=("png",))[0]["files"]["png"].is_file()
    X = _s9_export()
    zero = write_s9_style(tmp_path / "zero", {"coupling_mismatch": [1.0, 0.0]}, X.extra_dictionary(), label="z")
    with pytest.raises(RenderError):
        render(doc, {"main": zero, "integrated": s9_pair["integrated"]}, tmp_path / "log0", formats=("png",))


# ------------------------------------------------------------------------------------------------ the committed example
needs_example = pytest.mark.skipif(not S9_SPEC.is_file(), reason="CC BY example absent (public-release tree)")


@needs_example
def test_example_s9_spec_validates_and_renders_from_an_s9_pair(s9_pair, tmp_path):
    pytest.importorskip("matplotlib")
    from paperflow.plot.render import render
    from paperflow.plot.spec import validate_spec
    doc = json.loads(S9_SPEC.read_text(encoding="utf-8"))
    assert validate_spec(doc).valid
    assert [f["figure_id"] for f in doc["figures"]] == ["fig13"] and len(doc["figures"][0]["panels"]) == 1
    hand = json.loads((EXAMPLE / "liu2016_barry.figspec.json").read_text(encoding="utf-8"))
    hf = next(f for f in hand["figures"] if f["figure_id"] == "fig13")
    sf = doc["figures"][0]
    assert sf["source"] == hf["source"]                     # the same figure and caption quote as the hand spec
    assert [s.get("package", "main") for s in sf["panels"][0]["series"]] == \
        [s.get("package", "main") for s in hf["panels"][0]["series"]] == ["main", "integrated"]
    out = render(doc, s9_pair, tmp_path / "ex", formats=("png",))[0]
    prov = json.loads(out["provenance"].read_text(encoding="utf-8"))
    assert [q["quantity"] for q in prov["queries"]] == ["coupling_mismatch", "max_power_mismatch_MW"]


@needs_example
def test_example_index_and_targets_list_the_s9_target():
    targets = json.loads((EXAMPLE / "targets.json").read_text(encoding="utf-8"))["targets"]
    idx = json.loads((EXAMPLE / "index.json").read_text(encoding="utf-8"))
    t = targets["s9_repro"]
    assert set(t["packages"]) == {"main", "integrated"} and t["is_paper_case"] is True
    ent = idx["targets"]["s9_repro"]
    assert ent["spec"] == "specs/s9_repro.figspec.json"
    assert ent["spec_sha256"] == hashlib.sha256(S9_SPEC.read_bytes()).hexdigest()
    for name, p in t["packages"].items():
        assert idx["packages"][p["path"]]["target"] == "s9_repro" and idx["packages"][p["path"]]["name"] == name
    f13 = ent["figures"]["fig13"]
    assert f13["status"] == "rendered" and f13["check"] == "PASS"
    prov = json.loads((EXAMPLE / f13["provenance"]).read_text(encoding="utf-8"))
    for fmt, o in prov["outputs"].items():
        assert hashlib.sha256((EXAMPLE / "figures" / "s9_repro" / o["file"]).read_bytes()).hexdigest() == o["sha256"]
    assert prov["data_digest"] == f13["data_digest"]
    assert {n: r["package_json_sha256"] for n, r in prov["packages"].items()} == \
        {n: idx["packages"][t["packages"][n]["path"]]["package_json_sha256"] for n in ("main", "integrated")}
    assert prov["spec"] == json.loads(S9_SPEC.read_text(encoding="utf-8"))["figures"][0]
