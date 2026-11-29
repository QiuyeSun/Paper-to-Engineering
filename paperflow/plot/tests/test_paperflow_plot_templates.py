"""Every chart type renders from small packages; the drawn values are exactly the package values (converted only by
declared factors); multi-panel layouts; cold sign convention; scenario and time axes; parity of two packages."""
import math

import pytest

pytest.importorskip("matplotlib")

from paperflow_plot_testkit import fig, spec, write_pkg

from paperflow.plot.bind import PackageAccess, bind_figure
from paperflow.plot.render import render
from paperflow.plot.spec import validate_spec

SEL = {"element_type": "node", "ids": ["B1", "B2", "B3"]}


@pytest.fixture(scope="module")
def pkgs(tmp_path_factory):
    d = tmp_path_factory.mktemp("pkgs")
    return {"one": write_pkg(d / "one", cold=True), "series": write_pkg(d / "series", steps=4),
            "scen": write_pkg(d / "scen", steps=5, scenario=True, history=False),
            "other": write_pkg(d / "other", label="other")}


def _bind(f, packages):
    acc = {n: PackageAccess(n, p) for n, p in packages.items()}
    rep = validate_spec(spec([f]))
    assert rep.valid, rep.errors
    panels, b = bind_figure(f, acc)
    return panels, b


def _render(tmp_path, f, packages, formats=("pdf", "png", "svg")):
    out = render(spec([f]), packages, tmp_path / "out", formats=formats)
    assert len(out) == 1
    for fmt, p in out[0]["files"].items():
        data = p.read_bytes()
        assert len(data) > 500
        assert data[:5] == {"pdf": b"%PDF-", "png": b"\x89PNG\r", "svg": b"<?xml"}[fmt]
    return out[0]


CASES = {
    "line_time": ("line", {"x": {"concept": "time"}, "y": {"unit": "p.u."},
                           "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B2"]}, "steps": {"which": "all"}}]},
                  "series"),
    "step_index": ("step", {"x": {"concept": "time_index"},
                            "series": [{"concept": "electric_slack_power"}]}, "series"),
    "bar_element": ("bar", {"x": {"concept": "element"}, "series": [{"concept": "voltage_magnitude", "selection": SEL}]},
                    "one"),
    "grouped": ("grouped_bar", {"x": {"concept": "element"}, "y": {"unit": "MW"},
                                "series": [{"concept": "device_heat_power", "selection": {"ids": ["CHP1", "CHP2"]}},
                                           {"concept": "device_electric_power", "selection": {"ids": ["CHP1", "CHP2"]}}]},
                "one"),
    "stacked": ("stacked_bar", {"x": {"concept": "element"}, "y": {"unit": "kW"},
                                "series": [{"concept": "device_heat_power", "selection": {"ids": ["CHP1", "CHP2"]}},
                                           {"concept": "device_electric_power", "selection": {"ids": ["CHP1", "CHP2"]}}]},
                "one"),
    "scatter": ("scatter", {"x": {"concept": "voltage_angle"}, "series": [{"concept": "voltage_magnitude",
                                                                          "selection": SEL}]}, "one"),
    "heatmap": ("heatmap", {"x": {"concept": "time"}, "z": {"label": "Ts"},
                            "series": [{"concept": "supply_temperature", "carrier": "heat", "selection": {"all": True},
                                        "steps": {"which": "all"}}]}, "series"),
    "box_series": ("box", {"x": {"concept": "series"},
                           "series": [{"concept": "supply_temperature", "carrier": "heat", "selection": {"all": True}},
                                      {"concept": "return_temperature", "carrier": "heat", "selection": {"all": True}}]},
                   "one"),
    "box_time": ("box", {"x": {"concept": "time_index"},
                         "series": [{"concept": "voltage_magnitude", "selection": SEL}]}, "series"),
    "profile": ("network_profile", {"x": {"concept": "route_position"}, "y": {"unit": "K"},
                                    "series": [{"concept": "supply_temperature", "carrier": "heat",
                                                "selection": {"route": ["H1", "H2", "H3", "H4"]}},
                                               {"concept": "return_temperature", "carrier": "heat",
                                                "selection": {"route": ["H1", "H2", "H3", "H4"]}}]}, "one"),
    "convergence": ("convergence", {"x": {"concept": "iteration"},
                                    "series": [{"concept": "residual_per_iteration", "carrier": "electric"}]}, "one"),
    "scenario": ("line", {"x": {"concept": "scenario_parameter"},
                          "series": [{"concept": "voltage_magnitude", "selection": {"ids": ["B2"]}}]}, "scen"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_chart_type_renders(tmp_path, pkgs, name):
    ct, panel, pk = CASES[name]
    out = _render(tmp_path, fig(f"t_{name}", ct, [panel]), {"main": pkgs[pk]})
    assert out["provenance"].is_file()


def test_parity_of_two_packages(tmp_path, pkgs):
    p = {"x": {"label": "Reference"}, "y": {"unit": "p.u."},
         "series": [{"concept": "voltage_magnitude", "selection": SEL, "reference_package": "ref"}]}
    f = fig("t_parity", "parity", [p])
    panels, _b = _bind(f, {"main": pkgs["one"], "ref": pkgs["other"]})
    tr = panels[0].series[0].tracks[0]
    assert tr.x == tr.y and len(tr.x) == 3
    _render(tmp_path, f, {"main": pkgs["one"], "ref": pkgs["other"]})


def test_bound_values_are_the_package_values(pkgs):
    from iesresults import read_package
    pkg = read_package(pkgs["one"])
    want = {r["element_id"]: r["value"] for r in pkg.require("results_branches", "m_kgs", carrier="heat")}
    f = fig("t_flow", "bar", [{"x": {"concept": "route_position"}, "y": {"unit": "t/h"},
                               "series": [{"concept": "mass_flow", "carrier": "heat", "transform": {"sign": "along_route"},
                                           "selection": {"route": ["H1", "H2", "H3", "H4"]}}]}])
    panels, b = _bind(f, {"main": pkgs["one"]})
    tr = panels[0].series[0].tracks[0]
    assert tr.elements == ["P1", "P2", "P3"]
    # P3 runs H4 -> H3, against the route H3 -> H4: along_route flips its sign; t/h only through the declared 3.6
    assert tr.y == [want["P1"] * 3.6, want["P2"] * 3.6, -want["P3"] * 3.6]
    assert tr.x == [0.5, 1.5, 2.5]
    q = b.queries[0]
    assert (q["table"], q["quantity"], q["unit"], q["carrier"]) == ("results_branches", "m_kgs", "kg/s", "heat")


def test_cold_cooling_loss_uses_the_dictionary_sign(pkgs):
    from iesresults import read_package
    pkg = read_package(pkgs["one"])
    ls = pkg.require("results_branches", "heat_loss_supply", carrier="cold")[0]["value"]
    lr = pkg.require("results_branches", "heat_loss_return", carrier="cold")[0]["value"]
    f = fig("t_cold", "bar", [{"x": {"concept": "element"},
                               "series": [{"concept": "pipe_cooling_loss", "carrier": "cold", "selection": {"all": True}}]}])
    panels, _b = _bind(f, {"main": pkgs["one"]})
    assert panels[0].series[0].tracks[0].y == [-(ls + lr)]
    fs = fig("t_cold_sys", "bar", [{"x": {"concept": "series"},
                                    "series": [{"concept": "network_cooling_loss", "carrier": "cold"}]}])
    panels, _b = _bind(fs, {"main": pkgs["one"]})
    tot = pkg.require("system", "cooling_loss_total", carrier="cold")[0]["value"]
    assert panels[0].series[0].tracks[0].y == [tot]


def test_temperature_unit_offset_and_route_positions(pkgs):
    f = fig("t_k", "network_profile", [CASES["profile"][1]])
    panels, _b = _bind(f, {"main": pkgs["one"]})
    s = panels[0].series[0]
    assert s.unit == "K" and s.tracks[0].x == [0.0, 1.0, 2.0, 3.0]
    assert s.tracks[0].y[0] == 70.0 + 273.15


def test_multi_panel_layout_shared_axes(tmp_path, pkgs):
    panels = [dict(CASES["bar_element"][1], panel_id="a", title="Voltage"),
              dict(CASES["grouped"][1], panel_id="b", position={"row": 1, "col": 2}, chart_type="grouped_bar"),
              dict(CASES["profile"][1], panel_id="c", position={"row": 2, "col": 1}, chart_type="network_profile"),
              dict(CASES["convergence"][1], panel_id="d", chart_type="convergence")]
    f = fig("t_multi", "bar", panels, rows=2, cols=2, layout_size=None)
    f.pop("layout_size")
    f["layout"].update(shared_x=False, shared_y=False, size="double_column")
    f["title"] = "Panels of every kind"
    _render(tmp_path, f, {"main": pkgs["one"]})


def test_history_concat_and_not_applicable_skip(pkgs):
    f = fig("t_hist", "convergence", [{"x": {"concept": "iteration"},
                                        "series": [{"concept": "residual_per_iteration", "carrier": "heat"}]}])
    panels, _b = _bind(f, {"main": pkgs["one"]})
    s = panels[0].series[0]
    assert s.tracks[0].x == [1, 2, 3, 4]           # iteration 0 is not_applicable: skipped, recorded
    assert [x[2] for x in s.skipped] == ["not_applicable"]
    assert all(v > 0 for v in s.tracks[0].y) and not any(math.isnan(v) for v in s.tracks[0].y)


def test_line_over_time_one_track_per_element(pkgs):
    f = fig("t_tracks", "line", [{"x": {"concept": "time_index"},
                                   "series": [{"concept": "voltage_magnitude", "selection": SEL}]}])
    panels, _b = _bind(f, {"main": pkgs["series"]})
    tracks = panels[0].series[0].tracks
    assert [t.key for t in tracks] == ["B1", "B2", "B3"] and all(t.x == [0, 1, 2, 3] for t in tracks)
    f2 = fig("t_red", "line", [{"x": {"concept": "time_index"},
                                 "series": [{"concept": "voltage_magnitude", "selection": SEL, "reduce": "min"}]}])
    panels, _b = _bind(f2, {"main": pkgs["series"]})
    tr = panels[0].series[0].tracks[0]
    assert tr.elements == ["reduce:min"] * 4


def test_full_spec_renders_every_panel_kind(tmp_path):
    from paperflow_plot_testkit import full_spec
    main = write_pkg(tmp_path / "main", steps=3)
    ref = write_pkg(tmp_path / "ref", steps=3, label="ref")
    out = render(full_spec(), {"main": main, "ref": ref}, tmp_path / "out")
    assert sorted(p.suffix for p in out[0]["files"].values()) == [".pdf", ".png", ".svg"]
