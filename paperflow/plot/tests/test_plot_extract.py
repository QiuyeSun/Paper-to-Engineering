"""paperflow.plot.extract: figure index, quote matching, the checks of an agent's figure specs, the sandbox build.

Everything here is synthetic (a made-up MinerU content list and the synthetic packages of paperflow_plot_testkit);
no paper text is used.  The agent run (mock backend), the render step and the audit are in test_plot_extract_run.py.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from paperflow_plot_testkit import BARRY_CASE, REPO, write_pkg  # noqa: E402

from paperflow.plot import extract as ex  # noqa: E402

ROUTE = ["H1", "H2", "H3", "H4"]


# ----------------------------------------------------------------------------------------------- fixtures
def write_mineru(d: Path) -> Path:
    """A synthetic MinerU 4 parse: 3 pages, a schematic, a two-image result figure with a sub-caption, an unlabelled
    image before a labelled one, a caption kept only as text, a logo, running text that mentions figures."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "images").mkdir(exist_ok=True)
    blocks = [
        {"type": "image", "img_path": "images/page_0_image_1.jpg", "image_caption": [], "page_idx": 0},
        {"type": "text", "text": "1 Introduction", "text_level": 1, "page_idx": 0},
        {"type": "text", "text": "The network is shown in Fig. 1 and the results in Figs. 2 and 3.", "page_idx": 0},
        {"type": "image", "img_path": "images/page_1_image_1.jpg",
         "image_caption": ["Fig. 1. Schematic of a small network"], "page_idx": 1},
        {"type": "text", "text": "2 Results", "text_level": 1, "page_idx": 2},
        {"type": "chart", "img_path": "images/page_2_chart_1.jpg", "content": "",
         "chart_caption": ["(a) Supply temperature along the main route"], "page_idx": 2},
        {"type": "chart", "img_path": "images/page_2_chart_2.jpg", "content": "",
         "chart_caption": ["Fig. 2. Results of the case with 12 nodes"], "page_idx": 2},
        {"type": "text", "text": "Fig. 2(a) shows the temperatures; they fall by 1.5 K along the route.", "page_idx": 2},
        {"type": "chart", "img_path": "images/page_3_chart_1.jpg", "content": "", "chart_caption": [], "page_idx": 3},
        {"type": "chart", "img_path": "images/page_3_chart_2.jpg", "content": "",
         "chart_caption": ["Fig. 3 Convergence of two methods"], "page_idx": 3},
        {"type": "text", "text": "Fig. 4 Equivalent model of the network in Fig. 1", "page_idx": 3},
        {"type": "text", "text": "Fig. 5 shows nothing; it is running text.", "page_idx": 3},
    ]
    (d / "content_list.json").write_text(json.dumps(blocks), encoding="utf-8")
    for b in blocks:
        if b.get("img_path"):
            (d / b["img_path"]).write_bytes(b"\xff\xd8synthetic-jpeg\xff\xd9")
    return d


def targets_cfg(tmp: Path, paper_case=True) -> Path:
    write_pkg(tmp / "pkgs" / "main_pkg")
    write_pkg(tmp / "pkgs" / "ramp_pkg", steps=3, scenario=True, history=False)
    cfg = {"targets": {"synth": {"description": "A synthetic target", "is_paper_case": paper_case,
                                 "packages": {"main": {"path": "pkgs/main_pkg", "description": "one point",
                                                       "regenerate": "testkit write_pkg"},
                                              "ramp": {"path": "pkgs/ramp_pkg", "description": "a ramp"}}}}}
    p = tmp / "targets.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def good_spec(paper_id="mini_paper", licence="not-open"):
    return {"schema": "paperflow-figspec/v1", "paper": {"paper_id": paper_id, "licence": licence}, "figures": [
        {"figure_id": "fig2a", "chart_type": "network_profile", "layout": {"rows": 1, "cols": 1},
         "source": {"page": 3, "figure_label": "Fig. 2(a)",
                    "caption_quote": "(a) Supply temperature along the main route"},
         "panels": [{"x": {"concept": "route_position", "label": "Node"},
                     "y": {"unit": "degC", "label": "Supply temperature (°C)"},
                     "series": [{"concept": "supply_temperature", "carrier": "heat",
                                 "selection": {"element_type": "node", "route": ROUTE},
                                 "legend_label": "Supply temperature"}]}]},
        {"figure_id": "fig3", "chart_type": "convergence", "layout": {"rows": 1, "cols": 1},
         "source": {"page": 4, "figure_label": "Fig. 3", "caption_quote": "Fig. 3 Convergence of two methods"},
         "panels": [{"x": {"concept": "iteration", "label": "Iteration"},
                     "y": {"unit": "p.u.", "scale": "log", "label": "Mismatch (p.u.)"},
                     "series": [{"concept": "residual_per_iteration", "carrier": "electric",
                                 "legend_label": "Our method"},
                                {"concept": "residual_per_iteration", "carrier": "electric",
                                 "package": "other_method", "legend_label": "Other method"}]}]},
    ]}


def good_inventory(paper_id="mini_paper"):
    return {"paper_id": paper_id, "figures": [
        {"figure": "1", "label": "Fig. 1", "kind": "schematic", "reason": "a network diagram"},
        {"figure": "2", "label": "Fig. 2", "kind": "result", "specs": {"synth": ["fig2a"]},
         "reproducible": {"synth": "yes"}},
        {"figure": "3", "label": "Fig. 3", "kind": "result", "specs": {"synth": ["fig3"]},
         "reproducible": {"synth": "partly"},
         "needs": {"synth": ["other_method: the other method's iterations"]}},
        {"figure": "4", "label": "Fig. 4", "kind": "schematic", "reason": "equivalent model, a diagram"},
        {"figure": "unlabelled_p1", "kind": "other", "reason": "a logo"},
    ]}


@pytest.fixture()
def built(tmp_path):
    mineru = write_mineru(tmp_path / "mineru")
    cfg = targets_cfg(tmp_path)
    b = ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", meta={"citation": "A. Author"})
    return b, cfg


def run_checks(b, spec=None, inv=None, files=None):
    out = Path(b["work"]) / "out"
    if spec is not None:
        (out / "synth.figspec.json").write_text(json.dumps(spec), encoding="utf-8")
    if inv is not None:
        (out / "inventory.json").write_text(json.dumps(inv), encoding="utf-8")
    for n, txt in (files or {}).items():
        (out / n).write_text(txt, encoding="utf-8")
    pr = Path(b["pristine"])
    return ex.check_outputs(out, pr / "figures_index.json", {p.stem: p for p in (pr / "targets").glob("*.json")},
                            b["licence"])


def codes(rep):
    return {(e["code"], e["file"]) for e in rep["errors"]}


# ----------------------------------------------------------------------------------------------- text helpers
def test_extract_task_text_is_frozen():
    assert ex.task_text_sha256() == ex.TASK_TEXT_SHA256


def test_extract_quote_matching_redaction_and_whitespace():
    cap = "Fig. 12. Results of the case with 33 nodes – part 2.5"
    assert ex.quote_matches("Fig. 12. Results of the case with [n] nodes - part [n]", cap)
    assert ex.quote_matches("Results  of the case", cap)
    assert ex.quote_matches("Fig.12.Results of the case with [n] nodes", cap)
    assert not ex.quote_matches("Results of the case with many nodes", cap)
    assert not ex.quote_matches("Results of a case", cap)
    assert ex.label_key("Fig. 12(c) Pipe mass flow") == "12"
    assert ex.label_key("Figure 3 Convergence") == "3"
    assert ex.label_key("(a) Supply temperature") is None
    assert ex.mentioned_keys("as in Figs. 9 and 10, and Fig. 12(a); Figure 3 shows") == {"9", "10", "12", "3"}


def test_extract_figure_index_groups_images_captions_mentions(tmp_path):
    idx = ex.figure_index(write_mineru(tmp_path / "m"), "mini_paper")
    by = {f["figure"]: f for f in idx["figures"]}
    assert list(by) == ["1", "2", "3", "4", "unlabelled_p1"]
    assert by["2"]["page"] == 3 and len(by["2"]["images"]) == 2          # sub-figure image joins its figure
    assert by["2"]["images"][0]["caption_lines"] == ["(a) Supply temperature along the main route"]
    assert [im["file"] for im in by["3"]["images"]] == ["figures/fig3/page_3_chart_1.jpg",
                                                       "figures/fig3/page_3_chart_2.jpg"]   # unlabelled -> next
    assert by["4"]["caption_source"] == "text block" and by["4"]["images"] == []
    assert "5" not in by                                                   # running text is not a caption
    assert by["unlabelled_p1"]["label"] is None and by["1"]["page"] == 2
    assert [m["section"] for m in by["2"]["mentions"]] == ["1 Introduction", "2 Results"]
    assert by["1"]["mentions"][0]["text"].startswith("The network is shown")
    assert all(m["text"] != "Fig. 4 Equivalent model of the network in Fig. 1" for m in by["1"]["mentions"])


# ----------------------------------------------------------------------------------------------- checks
def test_extract_checks_accept_a_good_spec_and_inventory(built):
    b, _ = built
    rep = run_checks(b, good_spec(), good_inventory())
    assert rep["ok"], rep["errors"]
    g = rep["targets"]["synth"]["gaps"]
    assert g["fig2a"]["gap_series"] == 0 and g["fig3"]["gap_series"] == 1


def test_extract_checks_paper_side(built):
    b, _ = built
    s = good_spec()
    s["figures"][0]["source"]["page"] = 4
    s["figures"][1]["source"]["caption_quote"] = "Fig. 3 Convergence of three methods"
    rep = run_checks(b, s, good_inventory())
    assert {e["code"] for e in rep["errors"]} >= {"page", "quote"}
    s = good_spec()
    s["figures"][0]["source"]["figure_label"] = "Fig. 7"
    s["paper"]["licence"] = "CC-BY-4.0"
    rep = run_checks(b, s, good_inventory())
    assert {e["code"] for e in rep["errors"]} >= {"label", "licence"}
    s = good_spec()
    s["figures"][0]["source"]["caption_quote"] = "(a) Supply"
    assert "quote" in {e["code"] for e in run_checks(b, s, good_inventory())["errors"]}


def test_extract_checks_numbers_are_refused_everywhere(built):
    b, _ = built
    s = good_spec()
    s["figures"][0]["source"]["figure_label"] = "Fig. 2"
    s["figures"][0]["source"]["caption_quote"] = "Fig. 2. Results of the case with 12 nodes"
    s["figures"][0]["panels"][0]["y"]["label"] = "Supply temperature, about 69.5 degC"
    rep = run_checks(b, s, good_inventory())
    assert ("numeric_data", "synth.figspec.json") in codes(rep)
    inv = good_inventory()
    inv["figures"][1]["deviations"] = "values fall by 1.5 K"
    s = good_spec()
    s["figures"][0]["source"]["caption_quote"] = "(a) Supply temperature along the main route"
    rep = run_checks(b, s, inv)
    assert ("numeric_data", "inventory.json") in codes(rep)
    s = good_spec()
    s["figures"][1]["source"]["caption_quote"] = "Results of the case with [n] nodes"
    s["figures"][1]["source"]["figure_label"] = "Fig. 2"
    s["figures"][1]["source"]["page"] = 3
    rep = run_checks(b, s, good_inventory())
    assert "quote" not in {e["code"] for e in rep["errors"]}


def test_extract_checks_target_side(built):
    b, _ = built
    s = good_spec()
    s["figures"][0]["panels"][0]["series"][0]["selection"]["route"] = ["H1", "H3", "H4"]
    rep = run_checks(b, s, good_inventory())
    assert any("H1->H3" in e["message"] for e in rep["errors"])
    s = good_spec()
    s["figures"][0]["panels"][0]["series"][0]["selection"] = {"element_type": "node", "ids": ["H1", "N99"]}
    s["figures"][0]["panels"][0]["x"] = {"concept": "element", "label": "Node"}
    rep = run_checks(b, s, good_inventory())
    assert any(e["code"] == "selection" and "N99" in e["message"] for e in rep["errors"])
    s = good_spec()                            # a ramp package without a step choice on an element axis
    s["figures"][0]["panels"][0]["series"][0]["package"] = "ramp"
    rep = run_checks(b, s, good_inventory())
    assert "steps" in {e["code"] for e in rep["errors"]}
    s["figures"][0]["panels"][0]["series"][0]["steps"] = {"which": "last"}
    assert run_checks(b, s, good_inventory())["ok"]
    s["figures"][0]["panels"][0]["series"][0]["steps"] = {"time_index": [5]}
    assert "steps" in {e["code"] for e in run_checks(b, s, good_inventory())["errors"]}


def test_extract_checks_gaps_must_be_declared_and_consistent(built):
    b, _ = built
    inv = good_inventory()
    inv["figures"][2]["needs"] = {"synth": ["an unnamed method"]}
    rep = run_checks(b, good_spec(), inv)
    assert any("undeclared gap" in e["message"] for e in rep["errors"])
    inv = good_inventory()
    inv["figures"][2]["reproducible"] = {"synth": "yes"}
    assert any("reproducible.synth" in e["path"] for e in run_checks(b, good_spec(), inv)["errors"])
    s = good_spec()                            # a concept the package does not hold is a gap too
    s["figures"][0]["panels"][0]["series"][0]["concept"] = "pipe_reynolds"
    s["figures"][0]["panels"][0]["series"][0]["selection"]["element_type"] = "branch"
    s["figures"][0]["panels"][0]["y"] = {"unit": "-", "label": "Reynolds number"}
    rep = run_checks(b, s, good_inventory())
    assert any("pipe_reynolds" in e["message"] for e in rep["errors"])


def test_extract_checks_inventory_coverage(built):
    b, _ = built
    inv = good_inventory()
    del inv["figures"][3]
    inv["figures"].append(dict(inv["figures"][0]))
    inv["figures"][1]["colour"] = "red"
    rep = run_checks(b, good_spec(), inv)
    msgs = " | ".join(e["message"] for e in rep["errors"])
    assert "'4' of figures/index.json is missing" in msgs and "listed twice" in msgs and "unknown key" in msgs
    inv = good_inventory()
    inv["figures"][1]["specs"] = {"synth": []}
    rep = run_checks(b, good_spec(), inv)
    assert any("fig2a is listed 0 times" in e["message"] for e in rep["errors"])
    os.unlink(Path(b["work"]) / "out" / "inventory.json")
    rep = run_checks(b, good_spec(), None)
    assert ("missing", "inventory.json") in codes(rep)
    os.unlink(Path(b["work"]) / "out" / "synth.figspec.json")
    rep = run_checks(b, None, good_inventory())
    assert ("missing", "synth.figspec.json") in codes(rep)


# ----------------------------------------------------------------------------------------------- build
def test_extract_build_sandbox_layout_and_isolation(built, tmp_path):
    b, cfg = built
    work, run = Path(b["work"]), Path(b["run_dir"])
    files = sorted(p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file())
    assert "TASK.md" in files and "figures/index.json" in files and "tools/check_figspec.py" in files
    assert "targets/synth.json" in files and "reference/concepts.json" in files
    assert "figures/fig2/page_2_chart_1.jpg" in files and "figures/unlabelled_p1/page_0_image_1.jpg" in files
    assert not [f for f in files if f.startswith("out/")]
    assert b["leak_check"]["ok"] and b["task_text_sha256"] == ex.TASK_TEXT_SHA256
    # no machine path of the repository, the packages or the MinerU source in any sandbox file
    bad = [str(REPO), str(tmp_path / "pkgs"), str(tmp_path / "mineru")]
    for p in work.rglob("*"):
        if p.is_file() and p.suffix in (".json", ".md", ".py"):
            txt = p.read_text(encoding="utf-8")
            assert not [x for x in bad if x in txt], p
    t = json.loads((work / "targets" / "synth.json").read_text())
    assert t["is_paper_case"] and [p["name"] for p in t["packages"]] == ["main", "ramp"]
    assert t["packages"][1]["steps"]["kind"] == "scenario" and t["packages"][1]["steps"]["n_steps"] == 3
    assert "supply_temperature/heat" in t["packages"][0]["concepts_present"]
    assert "regenerate" not in json.dumps(t) and "path" not in t["packages"][0]
    assert {b_["id"] for b_ in t["topology"]["branches"]["heat"]} == {"P1", "P2", "P3"}
    # the sandbox's mapping copy has no adapter-module registry; spec.py is the repository's file
    assert "ADAPTER_DICTIONARIES = {}" in (work / "tools" / "figspec" / "mapping.py").read_text()
    assert (work / "tools" / "figspec" / "spec.py").read_bytes() == (REPO / "paperflow/plot/spec.py").read_bytes()
    assert (run / "pristine" / "figures_index.json").read_bytes() == (work / "figures" / "index.json").read_bytes()
    # the sandbox checker runs isolated (python -I, no repository on the path) and reports the missing outputs
    p = subprocess.run([sys.executable, "-I", "tools/check_figspec.py"], cwd=work, capture_output=True, text=True,
                       env={"PATH": os.environ.get("PATH", "")})
    assert p.returncode == 1 and "out/inventory.json is missing" in p.stdout
    (work / "out" / "synth.figspec.json").write_text(json.dumps(good_spec()), encoding="utf-8")
    (work / "out" / "inventory.json").write_text(json.dumps(good_inventory()), encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "tools/check_figspec.py"], cwd=work, capture_output=True, text=True,
                       env={"PATH": os.environ.get("PATH", "")})
    assert p.returncode == 0 and p.stdout.strip().splitlines()[-1].startswith("OK"), p.stdout


def test_extract_build_refuses_repo_root_and_reuse(tmp_path):
    mineru = write_mineru(tmp_path / "mineru")
    cfg = targets_cfg(tmp_path)
    with pytest.raises(ValueError):
        ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=REPO / "paperflow" / "plot" / "tests" / "_runs")
    ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", run_id="r1", meta={})
    with pytest.raises(FileExistsError):
        ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", run_id="r1", meta={})


def test_extract_leak_check_finds_reference_specs_and_markers(tmp_path):
    (tmp_path / "a.json").write_text('{"x": "cases/benchmarks"}', encoding="utf-8")
    (tmp_path / "b.json").write_bytes(b"same bytes")
    rep = ex.leak_check(tmp_path, markers=["cases/benchmarks"], bench_hashes={},
                        ref_hashes={ex._sha256(tmp_path / "b.json"): "examples/x.figspec.json"})
    assert not rep["ok"] and rep["marker_hits"] == [("a.json", "cases/benchmarks")]
    assert rep["identical_files"] == [("b.json", "examples/x.figspec.json")]


def test_extract_build_leak_check_runs_against_the_benchmark_helpers_tree(tmp_path, synthetic_benchmarks):
    """The build's leak check compares with the tree paperflow.read.task's helpers default to (in these tests the
    synthetic tree of conftest.py, never cases/benchmarks/): a marker derived from it in TASK.md, or a sandbox file
    equal to one of its files, fails the build."""
    mineru = write_mineru(tmp_path / "mineru")
    cfg = targets_cfg(tmp_path)
    b = ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", meta={"citation": "A. Author"})
    assert b["leak_check"]["ok"] and b["leak_check"]["benchmark_files_compared"] == 2
    with pytest.raises(RuntimeError, match=re.escape("('TASK.md', 'PLOTSYN-CASE-07')")):
        ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs",
                      meta={"citation": "A. Author, case PLOTSYN-CASE-07"})
    shutil.copyfile(synthetic_benchmarks / "plotsyn_case07" / "NOTICE.txt", mineru / "images" / "page_1_image_1.jpg")
    with pytest.raises(RuntimeError, match=re.escape("'plotsyn_case07/NOTICE.txt')")):
        ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", meta={"citation": "A. Author"})


def test_extract_module_carries_no_benchmark_marker(tmp_path):
    """extract.py and the sanitized mapping.py are copied into every sandbox: they must pass the marker scan.  The
    markers here are the fixed ones and those derived from a staged copy of the Barry case directory and from the
    synthetic tree; a real build's leak check derives them from every benchmark file, which these tests do not read
    (conftest.py)."""
    from paperflow.read import task as rt
    stage = tmp_path / "benchmarks"
    stage.mkdir()
    if BARRY_CASE.parent.is_dir():
        shutil.copytree(BARRY_CASE.parent, stage / BARRY_CASE.parent.name)
    markers = rt.benchmark_markers(stage) + rt.benchmark_markers()
    assert "PLOTSYN-CASE-07" in markers and ("barry_liu2016" in markers) == BARRY_CASE.parent.is_dir()
    src = (REPO / "paperflow" / "plot" / "extract.py").read_text(encoding="utf-8")
    assert not [m for m in markers if m in src]
    assert not [m for m in markers if m in ex._sanitized_mapping_source()]
    assert ex.TASK_TEXT.count("{paper_id}") >= 2 and not [m for m in markers if m in ex.TASK_TEXT]


def test_extract_checks_element_coverage(built):
    """A concept present in the package but not for the selected element is a gap (the binder would raise)."""
    b, _ = built
    t = json.loads((Path(b["pristine"]) / "targets" / "synth.json").read_text())
    cov = t["packages"][0]["coverage"]
    assert cov["supply_temperature/heat"] == "all" and cov["device_electric_power/electric"] == ["CHP1", "CHP2"]
    s = good_spec()
    s["figures"].append({"figure_id": "fig2b", "chart_type": "bar", "layout": {"rows": 1, "cols": 1},
                         "source": {"page": 3, "figure_label": "Fig. 2", "caption_quote": "Results of the case with "
                                                                                          "[n] nodes"},
                         "panels": [{"x": {"concept": "element", "label": "Unit"},
                                     "y": {"unit": "MW", "label": "Electric power (MW)"},
                                     "series": [{"concept": "device_electric_power", "carrier": "electric",
                                                 "selection": {"element_type": "device",
                                                               "ids": ["CHP1", "B1:G1"]}}]}]})
    inv = good_inventory()
    inv["figures"][1]["specs"] = {"synth": ["fig2a", "fig2b"]}
    rep = run_checks(b, s, inv)
    assert any("undeclared gap" in e["message"] and "B1:G1" in e["message"] for e in rep["errors"])
    assert rep["targets"]["synth"]["gaps"]["fig2b"]["gap_series"] == 1
    s["figures"][-1]["panels"][0]["series"][0]["selection"]["ids"] = ["CHP1", "CHP2"]
    assert run_checks(b, s, inv)["ok"]


def test_extract_checks_drawn_references_against_the_target(built):
    b, _ = built
    s = good_spec()
    s["figures"][0]["panels"][0]["series"][0]["legend_label"] = "Supply temperature at H2"        # a topology id
    assert run_checks(b, s, good_inventory())["ok"]
    s["figures"][0]["panels"][0]["series"][0]["legend_label"] = "Supply temperature, pipe 500"    # not an element
    rep = run_checks(b, s, good_inventory())
    assert any(e["code"] == "numeric_data" and "pipe 500" in e["message"] for e in rep["errors"]), rep["errors"]
