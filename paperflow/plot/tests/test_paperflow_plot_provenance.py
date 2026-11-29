"""Provenance sidecar contents and the check command (passes on an untouched figure, fails on every tampering), and
byte reproducibility of PDF / PNG / SVG."""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("matplotlib")

from paperflow_plot_testkit import REPO, fig, spec, write_pkg

from paperflow.plot.render import canonical, check, render, sha256_text

PANEL = {"x": {"concept": "route_position"}, "y": {"unit": "degC"},
         "series": [{"concept": "supply_temperature", "carrier": "heat", "legend_label": "Supply",
                     "selection": {"route": ["H1", "H2", "H3", "H4"]}},
                    {"concept": "return_temperature", "carrier": "heat", "legend_label": "Return",
                     "selection": {"route": ["H1", "H2", "H3", "H4"]}}],
         "annotations": [{"text": "end of the route", "anchor": {"element": "H4", "series_index": 0}}]}


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture()
def rendered(tmp_path):
    pk = write_pkg(tmp_path / "pkg")
    f = fig("prof", "network_profile", [PANEL])
    sp = tmp_path / "spec.json"
    sp.write_text(json.dumps(spec([f])), encoding="utf-8")
    out = render(sp, {"main": pk}, tmp_path / "figs")
    return pk, f, sp, out[0]


def test_sidecar_records_everything(rendered):
    pk, f, sp, out = rendered
    prov = json.loads(out["provenance"].read_text(encoding="utf-8"))
    assert prov["spec"] == f and prov["spec_sha256"] == sha256_text(canonical(f))
    assert prov["spec_file"]["sha256"] == _sha(sp)
    rec = prov["packages"]["main"]
    assert rec["package_json_sha256"] == _sha(pk / "package.json")
    mf = json.loads((pk / "package.json").read_text(encoding="utf-8"))
    assert rec["run_id"] == mf["run"]["run_id"]
    hashes = {f_["path"]: f_["sha256"] for f_ in mf["files"]}
    assert {"results_nodes", "nodes", "meta", "dictionary"} <= set(rec["tables_read"])
    for files in rec["tables_read"].values():
        for e in files:
            assert e["sha256"] == hashes[e["path"]]
    qs = prov["queries"]
    assert [(q["table"], q["quantity"], q["unit"], q["elements"]) for q in qs] == \
        [("results_nodes", "Ts", "degC", ["H1", "H2", "H3", "H4"]), ("results_nodes", "Tr", "degC", ["H1", "H2", "H3", "H4"])]
    assert prov["mapping"]["version"] == "1.2.0" and len(prov["mapping"]["sha256"]) == 64
    assert prov["code"]["name"] == "paperflow.plot" and len(prov["code"]["source_sha256"]) == 64
    assert set(prov["outputs"]) == {"pdf", "png", "svg"}
    for o in prov["outputs"].values():
        assert o["sha256"] == _sha(out["provenance"].parent / o["file"])
    assert prov["environment"]["matplotlib"] and len(prov["data_digest"]) == 64


def test_check_passes_and_detects_tampering(rendered, tmp_path):
    pk, f, sp, out = rendered
    pp = out["provenance"]
    rep = check(pp)
    assert rep.ok, rep.to_dict()
    assert any(n.startswith("rerender:") and ok for n, ok, _d in rep.checks)
    # a moved package is checked through the override
    moved = tmp_path / "moved"
    shutil.copytree(pk, moved)
    assert check(pp, packages={"main": moved}).ok
    # a changed output image
    png = pp.parent / "prof.png"
    orig = png.read_bytes()
    png.write_bytes(orig + b"\0")
    assert not check(pp).ok
    png.write_bytes(orig)
    # an edited embedded spec
    prov = json.loads(pp.read_text(encoding="utf-8"))
    prov["spec"]["panels"][0]["series"][0]["legend_label"] = "Edited"
    edited = pp.parent / "edited.provenance.json"
    edited.write_text(json.dumps(prov), encoding="utf-8")
    assert not dict((n, ok) for n, ok, _d in check(edited).checks)["spec_sha256"]
    # a re-written result table (package.json and the table hash no longer match the record)
    rows = (moved / "results_nodes.csv").read_text(encoding="utf-8-sig")
    (moved / "results_nodes.csv").write_text(rows.replace("70.0", "71.0"), encoding="utf-8-sig")
    rep = check(pp, packages={"main": moved})
    assert not rep.ok and any("results_nodes.csv" in n and not ok for n, ok, _d in rep.checks)


def test_same_bytes_in_process_and_across_processes(tmp_path):
    pk = write_pkg(tmp_path / "pkg")
    f = fig("prof", "network_profile", [PANEL])
    sp = tmp_path / "spec.json"
    sp.write_text(json.dumps(spec([f])), encoding="utf-8")
    import matplotlib
    a = render(sp, {"main": pk}, tmp_path / "a")[0]
    with matplotlib.rc_context({"lines.linewidth": 5.0, "font.size": 20.0, "svg.hashsalt": None}):
        b = render(sp, {"main": pk}, tmp_path / "b")[0]          # the caller's rcParams never leak in
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from paperflow.plot.render import render; "
            "render(sys.argv[2], {'main': sys.argv[3]}, sys.argv[4])")
    for k, env_extra in enumerate(({"TZ": "Asia/Shanghai", "SOURCE_DATE_EPOCH": "1"},
                                   {"TZ": "America/New_York", "SOURCE_DATE_EPOCH": "1999999999"})):
        env = dict(os.environ, **env_extra)
        r = subprocess.run([sys.executable, "-c", code, str(REPO), str(sp), str(pk), str(tmp_path / f"c{k}")], env=env,
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stderr
    for fmt in ("pdf", "png", "svg"):
        h = {_sha(d / f"prof.{fmt}") for d in (tmp_path / "a", tmp_path / "b", tmp_path / "c0", tmp_path / "c1")}
        assert len(h) == 1, fmt
    assert _sha(tmp_path / "a" / "prof.provenance.json") == _sha(tmp_path / "c1" / "prof.provenance.json")
    pdf = (tmp_path / "a" / "prof.pdf").read_bytes()
    svg = (tmp_path / "a" / "prof.svg").read_text(encoding="utf-8")
    png = (tmp_path / "a" / "prof.png").read_bytes()
    assert b"CreationDate" not in pdf and b"Producer" not in pdf and b"Matplotlib" not in pdf
    assert "dc:date" not in svg and "Matplotlib v" not in svg
    assert b"Software" not in png and b"tIME" not in png
