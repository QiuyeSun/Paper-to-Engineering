"""A figure that needs anything its package lacks raises MissingQuantity (CLI exit 3) and writes NOTHING; ambiguous
steps, changed packages and undrawable data have their own errors and exit statuses."""
import json
import subprocess
import sys

import pytest

pytest.importorskip("matplotlib")

from paperflow_plot_testkit import REPO, fig, spec, write_pkg

from paperflow.plot.errors import BindingError, MissingQuantity, PackageProblem, RenderError
from paperflow.plot.render import render

VM = {"x": {"concept": "element"},
      "series": [{"concept": "voltage_magnitude", "selection": {"element_type": "node", "ids": ["B1", "B2"]}}]}


def _files(d):
    return sorted(p.name for p in d.rglob("*") if p.is_file()) if d.exists() else []


def _expect(tmp_path, f, packages, exc, **kw):
    out = tmp_path / "out"
    with pytest.raises(exc):
        render(spec(f if isinstance(f, list) else [f]), packages, out, **kw)
    assert _files(out) == [], "a failed render must not leave any file"


def test_absent_quantity_element_package_history(tmp_path):
    p = write_pkg(tmp_path / "p", drop=("Vm",), history=False)
    _expect(tmp_path, fig("f", "bar", [VM]), {"main": p}, MissingQuantity)
    q = write_pkg(tmp_path / "q", history=False)
    bad_id = {"x": {"concept": "element"},
              "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B1", "v0p81"]}}]}
    _expect(tmp_path, fig("f", "bar", [bad_id]), {"main": q}, MissingQuantity)
    other = {"x": {"concept": "element"},
             "series": [{"concept": "voltage_magnitude", "package": "integrated", "selection": {"ids": ["B1"]}}]}
    _expect(tmp_path, fig("f", "bar", [other]), {"main": q}, MissingQuantity)
    conv = {"x": {"concept": "iteration"}, "series": [{"concept": "residual_per_iteration", "carrier": "electric"}]}
    _expect(tmp_path, fig("f", "convergence", [conv]), {"main": q}, MissingQuantity)
    cold = {"x": {"concept": "element"},
            "series": [{"concept": "pipe_cooling_loss", "carrier": "cold", "selection": {"all": True}}]}
    _expect(tmp_path, fig("f", "bar", [cold]), {"main": q}, MissingQuantity)       # no cold network in q
    scen = {"x": {"concept": "scenario_parameter"},
            "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B1"]}}]}
    _expect(tmp_path, fig("f", "line", [scen]), {"main": q}, MissingQuantity)      # no parameter axis


def test_all_or_nothing_across_figures(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    good = fig("good", "bar", [VM])
    conv = fig("bad", "convergence", [{"x": {"concept": "iteration"},
                                        "series": [{"concept": "residual_per_iteration", "carrier": "heat"}]}])
    _expect(tmp_path, [good, conv], {"main": p}, MissingQuantity)


def test_partial_route_or_missing_branch(tmp_path):
    p = write_pkg(tmp_path / "p")
    f = fig("f", "bar", [{"x": {"concept": "route_position"},
                          "series": [{"concept": "mass_flow", "carrier": "heat",
                                      "selection": {"route": ["H1", "H3"]}}]}])                # no pipe H1-H3
    _expect(tmp_path, f, {"main": p}, MissingQuantity)


def test_flagged_values_refuse_unless_allowed(tmp_path):
    p = write_pkg(tmp_path / "p", flagged=True)
    f = fig("f", "network_profile", [{"x": {"concept": "route_position"},
                                      "series": [{"concept": "supply_temperature", "carrier": "heat",
                                                  "selection": {"route": ["H1", "H2", "H3", "H4"]}}]}])
    _expect(tmp_path, f, {"main": p}, MissingQuantity)
    out = render(spec([f]), {"main": p}, tmp_path / "ok", allow_flagged=True, formats=["png"])
    prov = json.loads(out[0]["provenance"].read_text(encoding="utf-8"))
    assert prov["data"]["skipped"] == [{"panel": 0, "series": 0, "element": "H4", "time_index": 0, "flag": "stagnant",
                                        "action": "gap"}]
    assert prov["render"]["allow_flagged"] is True


def test_steps_failed_and_ambiguous(tmp_path):
    many = write_pkg(tmp_path / "many", steps=3, history=False)
    _expect(tmp_path, fig("f", "bar", [VM]), {"main": many}, BindingError)
    failed = write_pkg(tmp_path / "failed", steps=3, failed_step=1, history=False)
    pick = {"x": {"concept": "element"},
            "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B1"]}, "steps": {"time_index": [1]}}]}
    _expect(tmp_path, fig("f", "bar", [pick]), {"main": failed}, MissingQuantity)
    over = {"x": {"concept": "time_index"},
            "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B1"]}}]}
    _expect(tmp_path, fig("f", "line", [over]), {"main": failed}, MissingQuantity)
    nostep = {"x": {"concept": "element"},
              "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B1"]}, "steps": {"time_index": [7]}}]}
    _expect(tmp_path, fig("f", "bar", [nostep]), {"main": many}, MissingQuantity)


def test_changed_package_and_undrawable_data(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    with open(p / "results_nodes.csv", "ab") as fh:
        fh.write(b" ")
    _expect(tmp_path, fig("f", "bar", [VM]), {"main": p}, PackageProblem)
    q = write_pkg(tmp_path / "q", history=False)
    log = {"x": {"concept": "element"}, "y": {"scale": "log"},
           "series": [{"concept": "voltage_angle", "selection": {"ids": ["B1", "B2"]}}]}            # Va(B1) = 0
    _expect(tmp_path, fig("f", "bar", [log]), {"main": q}, RenderError)


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "paperflow.plot", *map(str, args)], cwd=REPO, capture_output=True,
                          text=True, timeout=300)


def test_cli_exit_statuses(tmp_path):
    p = write_pkg(tmp_path / "p", history=False)
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps(spec([fig("f", "bar", [VM])])), encoding="utf-8")
    r = _cli("render", ok, "--package", p, "--out", tmp_path / "o1", "--formats", "png")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "o1" / "f.png").is_file() and (tmp_path / "o1" / "f.provenance.json").is_file()
    assert _cli("check", tmp_path / "o1" / "f.provenance.json").returncode == 0
    missing = tmp_path / "missing.json"
    conv = {"x": {"concept": "iteration"}, "series": [{"concept": "residual_per_iteration", "carrier": "electric"}]}
    missing.write_text(json.dumps(spec([fig("m", "convergence", [conv])])), encoding="utf-8")
    r = _cli("render", missing, "--package", f"main={p}", "--out", tmp_path / "o2")
    assert r.returncode == 3 and "MISSING QUANTITY" in r.stderr
    assert _files(tmp_path / "o2") == []
    bad = tmp_path / "bad.json"
    d = spec([fig("f", "bar", [VM])])
    d["figures"][0]["panels"][0]["y"] = {"label": "Voltage at 1.05 p.u."}
    bad.write_text(json.dumps(d), encoding="utf-8")
    r = _cli("validate-spec", bad)
    assert r.returncode == 2 and "numeric_data" in r.stdout
    assert _cli("render", bad, "--package", p, "--out", tmp_path / "o3").returncode == 2
    assert _cli("validate-spec", ok).returncode == 0
    r = _cli("list-concepts", "--package", p)
    assert r.returncode == 0 and "voltage_magnitude" in r.stdout and "[present]" in r.stdout
    with open(p / "results_nodes.csv", "ab") as fh:
        fh.write(b" ")
    assert _cli("render", ok, "--package", p, "--out", tmp_path / "o4").returncode == 4
    assert _cli("check", tmp_path / "o1" / "f.provenance.json").returncode == 1
