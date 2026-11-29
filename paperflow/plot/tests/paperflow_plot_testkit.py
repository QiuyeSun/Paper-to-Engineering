"""Helpers of the paperflow.plot tests (a helper module, not a conftest.py; imported as
``from paperflow_plot_testkit import ...``).

``write_pkg`` writes a small synthetic IES-Results package with the iesresults writer only (no engine): an electric
network (B1 slack, B2, B3; lines L1, L2), a heat network (H1 slack, H2, H3, H4; pipes P1 H1->H2, P2 H2->H3 and P3
H4->H3, so that a route H1-H2-H3-H4 runs against P3's data orientation), optionally a cold network (C1 slack, C2;
pipe CP1), a CHP unit and a generator, per-step results, convergence rows and an optional per-iteration history.
The values are synthetic test numbers made up here (a function of the step index), never a paper's.
"""
import json
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from iesresults.writer import PackageWriter  # noqa: E402

EXAMPLE_SPEC = REPO / "paperflow" / "plot" / "examples" / "liu2016_barry" / "liu2016_barry.figspec.json"
BARRY_CASE = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"


def _nodes(cold):
    n = [dict(carrier="electric", element_id=f"B{i}", local_id=i, kind="bus", number=i,
              role={1: "REF", 2: "PQ", 3: "PV"}[i], is_slack=int(i == 1), base_kV=10.0, Vmax_pu=1.1, Vmin_pu=0.9,
              Gs_MW=0.0, Bs_Mvar=0.0) for i in (1, 2, 3)]
    n += [dict(carrier="heat", element_id=f"H{i}", local_id=i, kind="heat_node", number=i,
               role="slack" if i == 1 else "node", is_slack=int(i == 1)) for i in (1, 2, 3, 4)]
    if cold:
        n += [dict(carrier="cold", element_id=f"C{i}", local_id=i, kind="cold_node", number=i,
                   role="slack" if i == 1 else "node", is_slack=int(i == 1)) for i in (1, 2)]
    return n


def _branches(cold):
    b = [dict(carrier="electric", element_id="L1", local_id=1, kind="line", from_element_id="B1", to_element_id="B2",
              from_local_id=1, to_local_id=2, in_service=1, r_pu=0.01, x_pu=0.02, b_pu=0.0, rate_a_MVA=0.0,
              tap_ratio=0.0, shift_deg=0.0),
         dict(carrier="electric", element_id="L2", local_id=2, kind="line", from_element_id="B2", to_element_id="B3",
              from_local_id=2, to_local_id=3, in_service=1, r_pu=0.01, x_pu=0.02, b_pu=0.0, rate_a_MVA=0.0,
              tap_ratio=0.0, shift_deg=0.0)]
    for k, (f, t) in enumerate((("H1", "H2"), ("H2", "H3"), ("H4", "H3")), start=1):
        b.append(dict(carrier="heat", element_id=f"P{k}", local_id=k, kind="pipe", from_element_id=f, to_element_id=t,
                      from_local_id=int(f[1]), to_local_id=int(t[1]), in_service=1, length_m=100.0, diameter_mm=100.0,
                      roughness_mm=0.4, U_W_m2K=1.0))
    if cold:
        b.append(dict(carrier="cold", element_id="CP1", local_id=1, kind="pipe", from_element_id="C1",
                      to_element_id="C2", from_local_id=1, to_local_id=2, in_service=1, length_m=100.0,
                      diameter_mm=100.0, roughness_mm=0.4, U_W_m2K=1.0))
    return b


DEVICES = [dict(element_id="B1:G1", local_id=1, kind="generator", record="port", carrier="electric",
                node_element_id="B1", node_local_id=1, direction="out"),
           dict(element_id="CHP1", local_id=1, kind="unit", record="port", carrier="electric", node_element_id="B3",
                node_local_id=3, direction="out"),
           dict(element_id="CHP1", local_id=1, kind="unit", record="port", carrier="heat", node_element_id="H4",
                node_local_id=4, direction="out"),
           dict(element_id="CHP2", local_id=2, kind="unit", record="port", carrier="heat", node_element_id="H2",
                node_local_id=2, direction="out")]


def step_rows(k: int, *, cold=False, history=True, flagged=False, drop=(), temp_update=False):
    a = 1.0 + 0.1 * k
    s = {
        "inputs": [("electric", "node", "B2", 2, "Pd", "MW", 2.0 * a, "input", ""),
                   ("heat", "node", "H3", 3, "phi", "MW", 1.5 * a, "input", "")],
        "results_nodes": [("electric", "node", "B1", 1, "Vm", "p.u.", 1.02, "solved", ""),
                          ("electric", "node", "B2", 2, "Vm", "p.u.", 1.0 - 0.01 * a, "solved", ""),
                          ("electric", "node", "B3", 3, "Vm", "p.u.", 1.01, "solved", ""),
                          ("electric", "node", "B1", 1, "Va", "deg", 0.0, "solved", ""),
                          ("electric", "node", "B2", 2, "Va", "deg", -1.5 * a, "solved", ""),
                          ("electric", "node", "B3", 3, "Va", "deg", -0.5 * a, "solved", "")],
        "results_branches": [("electric", "branch", "L1", 1, "Pf", "MW", 1.2 * a, "derived", ""),
                             ("electric", "branch", "L2", 2, "Pf", "MW", -0.8 * a, "derived", "")],
        "results_devices": [("electric", "device", "CHP1", 1, "E", "MW", 0.8 * a, "derived", ""),
                            ("heat", "device", "CHP1", 1, "H", "MW", 1.0 * a, "derived", ""),
                            ("electric", "device", "CHP2", 2, "E", "MW", 0.4 * a, "derived", ""),
                            ("heat", "device", "CHP2", 2, "H", "MW", 0.6 * a, "derived", ""),
                            ("electric", "device", "B1:G1", 1, "Pg", "MW", 1.25 * a, "solved", "")],
        "system": [("electric", "system", "system", "", "DS_P", "MW", 1.25 * a, "solved", ""),
                   ("heat", "system", "system", "", "HS1", "MW", 0.9 * a, "derived", ""),
                   ("heat", "system", "system", "", "loss_ambient_total", "MW", 0.05 * a, "derived", "")],
        "convergence": [("electric", "system", "system", "", "iterations", "-", 4 + k, "derived", ""),
                        ("electric", "system", "system", "", "converged", "-", 1, "derived", ""),
                        ("heat", "system", "system", "", "outer_iterations", "-", 9 + k, "derived", ""),
                        ("system", "system", "system", "", "converged", "-", 1, "derived", "")],
    }
    ts = {"H1": 70.0, "H2": 69.5 - 0.1 * k, "H3": 69.0 - 0.1 * k, "H4": 69.8}
    tr = {"H1": 30.2, "H2": 30.1, "H3": 30.0, "H4": 30.05}
    for i, n in enumerate(("H1", "H2", "H3", "H4"), start=1):
        v, f = ts[n], ""
        if flagged and n == "H4" and k == 0:
            v, f = float("nan"), "stagnant"
        s["results_nodes"].append(("heat", "node", n, i, "Ts", "degC", v, "solved", f))
        s["results_nodes"].append(("heat", "node", n, i, "Tr", "degC", tr[n], "solved", ""))
    for i, (p, m) in enumerate((("P1", 3.0 * a), ("P2", 2.0 * a), ("P3", -1.0 * a)), start=1):
        s["results_branches"].append(("heat", "branch", p, i, "m_kgs", "kg/s", m, "solved", ""))
        s["results_branches"].append(("heat", "branch", p, i, "m", "t/h", m * 3.6, "solved", ""))
        s["results_branches"].append(("heat", "branch", p, i, "heat_loss_supply", "MW", 0.010 * i, "derived", ""))
        s["results_branches"].append(("heat", "branch", p, i, "heat_loss_return", "MW", 0.004 * i, "derived", ""))
    if cold:
        s["results_nodes"] += [("cold", "node", "C1", 1, "Ts", "degC", 7.0, "solved", ""),
                               ("cold", "node", "C2", 2, "Ts", "degC", 7.4, "solved", "")]
        s["results_branches"] += [("cold", "branch", "CP1", 1, "heat_loss_supply", "MW", 0.012, "derived", ""),
                                  ("cold", "branch", "CP1", 1, "heat_loss_return", "MW", -0.002, "derived", ""),
                                  ("cold", "branch", "CP1", 1, "m_kgs", "kg/s", 5.0, "solved", "")]
        s["system"] += [("cold", "system", "system", "", "loss_ambient_supply", "MW", 0.012, "derived", ""),
                        ("cold", "system", "system", "", "loss_ambient_return", "MW", -0.002, "derived", ""),
                        ("cold", "system", "system", "", "cooling_loss_total", "MW", -0.010, "derived", "")]
    if history:
        h = []
        for it in range(5):
            h.append(("electric", 1, it, "mismatch_inf", "p.u.", 10.0 ** (-2 * it - 1), ""))
            v = float("nan") if it == 0 else 10.0 ** (-it)
            h.append(("heat", 1, it, "dq_inf", "kg/s", v, "not_applicable" if it == 0 else ""))
            if temp_update:             # a temperature CHANGE in K (never offset when drawn in degC)
                h.append(("heat", 1, it, "dT_inf", "K", 2.0 ** (-it), ""))
        s["convergence_history"] = h
    for t in s:
        s[t] = [r for r in s[t] if r[4 if t != "convergence_history" else 3] not in drop]
    return s


def write_pkg(out, *, steps=1, cold=False, history=True, flagged=False, scenario=False, failed_step=None,
              timestamps=True, drop=(), label="mini", temp_update=False):
    """Write a package to ``out``; returns the path of the package directory."""
    run = {"engine": "synthetic", "engine_version": "0", "adapter": "paperflow-plot-testkit", "case_name": label,
           "label": label}
    axis = {"name": "load_scale", "unit": "-", "description": "synthetic load scale"} if scenario else None
    hist = {"captured": True, "method": "synthetic", "carriers": ["electric", "heat"]} if history else None
    adapter = {"name": "paperflow-plot-testkit", "fills": ["synthetic"], "not_filled": []}
    if not history:
        adapter["empty_tables"] = {"convergence_history": "synthetic package without history"}
    with PackageWriter(out, run, overwrite=True, axis=axis, history=hist, adapter=adapter,
                       environment={"platform": "synthetic"}) as w:
        w.write_topology({"nodes": _nodes(cold), "branches": _branches(cold), "devices": DEVICES,
                          "networks": [dict(carrier="electric", quantity="baseMVA", unit="MVA", value=100.0,
                                            source="input")]})
        for k in range(steps):
            ts = f"2026-01-01T{k:02d}:00" if timestamps else ""
            if scenario:
                ts = "2026-01-01T00:00"
            rows = step_rows(k, cold=cold, history=history, flagged=flagged, drop=drop, temp_update=temp_update)
            err = None
            if failed_step == k:
                err = "synthetic solver failure"
                rows = {"convergence": [("system", "system", "system", "", "converged", "-", 0, "derived", "")]}
            w.add_step(k, ts, rows, error=err, axis_value=(1.0 + 0.1 * k) if scenario else None)
        w.close()
    return Path(out)


def load_example():
    return json.loads(EXAMPLE_SPEC.read_text(encoding="utf-8"))


def spec(figures, paper_id="mini_paper"):
    return {"schema": "paperflow-figspec/v1", "paper": {"paper_id": paper_id}, "figures": figures}


def fig(figure_id, chart_type, panels, rows=1, cols=1, **kw):
    f = {"figure_id": figure_id, "source": {"page": 1, "caption_quote": "A synthetic figure"},
         "chart_type": chart_type, "layout": {"rows": rows, "cols": cols}, "panels": panels}
    f.update(kw)
    return f


def finite(xs):
    return [x for x in xs if not (isinstance(x, float) and math.isnan(x))]


def full_spec():
    """A synthetic, valid spec that uses EVERY property of the figspec schema (the field-by-field smuggling tests run
    on it; it is this project's own text, so it stays in a public-release tree)."""
    route = ["H1", "H2", "H3", "H4"]
    return {
        "schema": "paperflow-figspec/v1",
        "paper": {"paper_id": "mini_paper", "licence": "CC-BY-4.0"},
        "figures": [
            {"figure_id": "fig_all", "title": "Every field of a figure spec",
             "source": {"page": 3, "figure_label": "Fig. 2(a)", "caption_quote": "Fig. 2. Voltages and temperatures"},
             "chart_type": "line",
             "layout": {"rows": 2, "cols": 3, "shared_x": False, "shared_y": False, "size": "double_column"},
             "notes": "Synthetic figure for the validator tests",
             "panels": [
                 {"panel_id": "a", "position": {"row": 1, "col": 1}, "chart_type": "network_profile",
                  "title": "Profiles along a route",
                  "x": {"concept": "route_position", "scale": "linear", "label": "Node",
                        "tick_labels": {"H1": "Source node", "H4": "End node"}},
                  "y": {"unit": "degC", "scale": "linear", "label": "Temperature (°C)"},
                  "y2": {"unit": "kg/s", "label": "Mass flow (kg/s)"},
                  "series": [
                      {"series_id": "ts", "concept": "supply_temperature", "carrier": "heat", "package": "main",
                       "selection": {"element_type": "node", "route": route}, "steps": {"which": "first"},
                       "axis": "y", "transform": {"sign": "as_stored"}, "reduce": "none",
                       "legend_label": "Supply temperature",
                       "style": {"line_style": "solid", "marker": "circle", "color": "black", "fill": "none",
                                 "emphasis": "bold"}},
                      {"series_id": "flow", "concept": "mass_flow", "carrier": "heat",
                       "selection": {"element_type": "branch", "route": route}, "steps": {"time_index": [0]},
                       "axis": "y2", "transform": {"sign": "along_route"}, "legend_label": "Flow along the route",
                       "style": {"line_style": "dashed", "marker": "square", "color": "gray", "fill": "solid"}}],
                  "annotations": [{"text": "end of the route", "anchor": {"element": "H4", "series_index": 0}},
                                  {"text": "heat network", "anchor": {"position": "lower left"}}],
                  "legend": {"show": True, "position": "center right"}, "grid": True, "reference_lines": ["zero"]},
                 {"panel_id": "b", "position": {"row": 1, "col": 2}, "chart_type": "heatmap",
                  "x": {"concept": "time"},
                  "y": {"label": "Bus"},
                  "z": {"unit": "p.u.", "scale": "linear", "label": "Voltage (p.u.)", "colormap": "greys"},
                  "series": [{"concept": "voltage_magnitude", "selection": {"element_type": "node", "all": True},
                              "steps": {"which": "all"}}]},
                 {"panel_id": "c", "chart_type": "convergence",
                  "x": {"concept": "iteration"}, "y": {"scale": "log"},
                  "series": [{"concept": "residual_per_iteration", "carrier": "electric", "history": {"stage": "last"},
                              "steps": {"which": "last"}}]},
                 {"panel_id": "d", "chart_type": "parity",
                  "x": {"concept": "voltage_magnitude", "unit": "p.u.", "label": "Reference"},
                  "series": [{"concept": "voltage_magnitude", "selection": {"element_type": "node", "role": "PQ"},
                              "steps": {"which": "first"}, "reference_package": "ref"}],
                  "reference_lines": ["identity"]},
                 {"panel_id": "e", "chart_type": "grouped_bar",
                  "x": {"concept": "element", "tick_labels": {"CHP1": "Unit A"}}, "y": {"unit": "kW"},
                  "series": [{"concept": "device_heat_power", "selection": {"element_type": "device", "ids": ["CHP1", "CHP2"]},
                              "steps": {"which": "last"}},
                             {"concept": "device_electric_power", "selection": {"element_type": "device", "kind": "unit"},
                              "steps": {"which": "last"}}]},
                 {"panel_id": "f", "chart_type": "stacked_bar",
                  "x": {"concept": "series", "tick_labels": {"chp": "Combined unit"}}, "y": {"unit": "MW"},
                  "series": [{"concept": "device_heat_power", "selection": {"element_type": "device", "ids": ["CHP1"]},
                              "steps": {"which": "last"}, "group": "chp", "legend_label": "Heat"},
                             {"concept": "device_electric_power",
                              "selection": {"element_type": "device", "ids": ["CHP1"]}, "steps": {"which": "last"},
                              "group": "chp", "legend_label": "Electricity"}]}]}]}
