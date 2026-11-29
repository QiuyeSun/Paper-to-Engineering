"""S7-FIX, engine level: per-iteration histories, the parameter axis (ramps), static voltage stability indices,
reference branch ratings, inputs versus as-solved values at device ports, derived-control outputs, signs and flags,
solver options, the opt-in iescore hooks and the series conventions.  The IES134 tests need the legacy Demo files and
skip without them."""
import csv
import json
import math
import sys

import numpy as np
import pytest

from iesresults_testkit import REPO

from iesresults import read_package, validate_package
from iesresults.adapters import iescore_result as A
from iescore import ies134
from iescore.results import long_rows
from iescore.system import Control, SolveOptions, solve_system

DEMO_OK = ies134.legacy_available()
needs_legacy = pytest.mark.skipif(not DEMO_OK, reason="legacy Demo files not available ($IES134_DEMO_DIR or legacy/demo_mef)")
TOY = REPO / "iescore" / "iescore" / "examples" / "toy_3carrier.json"


def _sys(pkg, carrier=None):
    return {(r["carrier"], r["quantity"]): r for r in pkg.iter_rows("system") if carrier in (None, r["carrier"])}


def _conv(pkg):
    return {(r["carrier"], r["quantity"]): r["value"] for r in pkg.iter_rows("convergence")}


# ------------------------------------------------------------------------------------------- history
def test_history_capture_changes_nothing_and_matches_the_final_records(tmp_path):
    from iescore.jsoncase import load_json
    from iesresults.history import solve_with_history
    case = load_json(TOY)
    plain = solve_system(case, "corrected")
    res, rows, info = solve_with_history(solve_system, load_json(TOY), "corrected")
    a, b = long_rows(plain), long_rows(res)
    assert len(a) == len(b) and all(x[:6] == y[:6] and (x[5] == y[5] or (x[5] != x[5] and y[5] != y[5]))
                                    for x, y in zip(a, b))           # bitwise the same solve
    assert info["inexact_replays"] == 0
    out = tmp_path / "toy_hist"
    A.export_result(res, out, history_rows=rows, history_info=info)
    rep = validate_package(out)
    assert rep.ok, rep.errors
    pkg = read_package(out)
    h = list(pkg.iter_rows("convergence_history"))
    conv = _conv(pkg)
    for carrier in ("electric", "gas"):
        hc = [r for r in h if r["carrier"] == carrier]
        if not hc:
            continue
        assert max(r["iteration"] for r in hc) == conv[(carrier, "iterations")]
    e = [r for r in h if r["carrier"] == "electric" and r["quantity"] == "mismatch_inf"]
    if e:
        assert e[-1]["value"] == conv[("electric", "max_mismatch")]           # the replay ends where the solve ended
    for carrier in ("heat", "cold"):
        dq = [r for r in h if r["carrier"] == carrier and r["quantity"] == "dq_inf"]
        if dq:
            assert max(r["iteration"] for r in dq if r["stage"] == 1) == conv[(carrier, "outer_iterations")]
            assert dq[-1]["value"] <= SolveOptions().thermal.tol_q
    assert pkg.manifest["history"]["captured"] and pkg.manifest["tables"]["convergence_history"]["rows"] == len(h)


@needs_legacy
def test_history_of_ies134_from_the_cli(tmp_path):
    from iesresults.cli import main
    out = tmp_path / "abc1_hist"
    assert main(["export", "--case", "ies134", "--abc", "1", "--profile", "corrected", "--topology", "CFG",
                 "--out", str(out), "--history"]) == 0
    pkg = read_package(out)
    assert validate_package(out).ok
    h = list(pkg.iter_rows("convergence_history"))
    assert {r["carrier"] for r in h} == {"electric", "gas", "heat", "cold"}
    conv = _conv(pkg)
    heat = [r for r in h if r["carrier"] == "heat" and r["quantity"] == "dq_inf"]
    assert len(heat) == conv[("heat", "outer_iterations")]
    gas = [r["value"] for r in h if r["carrier"] == "gas" and r["quantity"] == "residual_law_rel"]
    assert gas[-1] < 1e-13 < gas[0]                                    # the residual falls to the tolerance
    assert pkg.manifest["history"]["inexact_replays"] == 0


# ------------------------------------------------------------------------------------------- ports, controls, signs
@needs_legacy
def test_inputs_and_as_solved_values_at_device_ports_under_a_derived_control(tmp_path):
    res = solve_system(ies134.build_case(abc=1, topology="CFG", control=Control(mode="dc_ebm", hs1_base=15.0)),
                       "corrected")
    out = tmp_path / "dcebm"
    A.export_result(res, out)
    assert validate_package(out).ok
    pkg = read_package(out)
    pin = {r["element_id"]: r["value"] for r in pkg.rows("inputs", quantity="Pd")}
    psol = {r["element_id"]: (r["value"], r["source"]) for r in pkg.rows("results_nodes", quantity="Pd")}
    eb = {r["element_id"]: r["value"] for r in pkg.rows("results_devices", quantity="E")}
    assert pin["N103"] == 1.022 and psol["N103"][1] == "derived"                 # the case value, not solved demand
    assert psol["N103"][0] == pytest.approx(pin["N103"] + eb["EB1"], abs=1e-12)
    assert "N1" not in psol and len(pin) == 111                                   # only device port buses twice
    hst = sum(r["value"] for r in pkg.rows("results_devices", quantity="H_station"))
    s = _sys(pkg, "heat")
    assert s[("heat", "HS1_boiler")]["value"] == pytest.approx(15.0) and \
        hst == pytest.approx(s[("heat", "HS1")]["value"] - 15.0, abs=1e-9)
    cchp = {(r["element_id"], r["source"]): r["value"] for t in ("inputs", "results_devices")
            for r in pkg.rows(t, quantity="Pg") if "CCHP" in r["element_id"]}
    assert cchp[("N64:CCHP", "derived")] == pytest.approx(res.coupling["cchp"][0]["E"])
    d = pkg.dictionary()
    assert "as given in the case" in d[("inputs", "node", "electric", "Pd")]["description_en"]


@needs_legacy
def test_signs_fixed_sources_and_flags(tmp_path):
    res = solve_system(ies134.build_case(abc=1, topology="CFG"), "corrected")
    out = tmp_path / "abc1"
    A.export_result(res, out)
    pkg = read_package(out)
    s = {k: r["value"] for k, r in _sys(pkg).items()}
    ls, lr = s[("cold", "loss_ambient_supply")], s[("cold", "loss_ambient_return")]
    assert ls + lr > 0                                                 # Ta = -5 degC: the cold network GAINS cooling
    assert s[("cold", "cooling_loss_total")] == -(ls + lr)
    assert abs(s[("cold", "source_total")] - s[("cold", "load_total")] + (ls + lr) - s[("cold", "balance")]) < 1e-9
    assert abs(s[("cold", "source_total")] - s[("cold", "load_total")] - (ls + lr)) > 1e-3   # the heat formula is wrong
    d = pkg.dictionary()
    assert "+ (loss_ambient_supply" in d[("system", "system", "cold", "balance")]["description_en"]
    assert "role" in d[("results_nodes", "node", "heat", "power")]["description_en"]
    assert s[("heat", "HS2")] == 10.001 and s[("gas", "GS2")] == 2000.0
    so = pkg.run["solve_options"]
    assert so["electric"]["max_it"] == 30 and so["gas"]["f_init"] == 100.0 and so["thermal"]["anderson"] == 4
    assert so["thermal"]["relax"] == 1.0 and so["electric"]["start"] == "case"
    # a slack acting as a sink: no outlet temperature to produce (structural, not a non-finite result)
    case = ies134.build_case(abc=1, topology="CFG")
    case.heat.phi = np.where(case.heat.phi > 0, case.heat.phi * 0.1, case.heat.phi)
    low = tmp_path / "lowheat"
    A.export_result(solve_system(case, "corrected"), low)
    lp = read_package(low)
    t = _sys(lp, "heat")[("heat", "HS1_outlet_T")]
    assert math.isnan(t["value"]) and t["flag"] == "not_applicable"
    assert _conv(lp)[("system", "flag_nonfinite")] == 0 and _conv(lp)[("heat", "flag_sink_slack")] == 1
    # a NaN input: flagged nonfinite whatever the convergence, counted separately
    case = ies134.build_case(abc=1, topology="CFG")
    case.electric.bus[5, 2] = float("nan")
    bad = tmp_path / "naninput"
    A.export_result(solve_system(case, "corrected"), bad)
    bp = read_package(bad)
    assert [(r["element_id"], r["flag"]) for r in bp.iter_rows("inputs") if r["flag"]] == [("N6", "nonfinite")]
    assert _conv(bp)[("system", "n_nonfinite_inputs")] == 1
    assert validate_package(bad).ok


# ------------------------------------------------------------------------------------------- ratings, VSI, ramps
@needs_legacy
def test_reference_branch_ratings_overlay(tmp_path):
    from iesresults.overlay import load_branch_overlay
    ov = load_branch_overlay("ies134-tableB1")
    for topo, unmatched in (("CFG", ""), ("DEMO", "E107,E108,E109")):
        out = tmp_path / topo
        A.export_result(solve_system(ies134.build_case(abc=1, topology=topo), "legacy"), out, branch_overlay=ov)
        assert validate_package(out).ok
        pkg = read_package(out)
        br = {r["element_id"]: r for r in pkg.topology("branches") if r["carrier"] == "electric"}
        assert br["E1"]["rate_ref_MVA"] == 8.71 and br["E1"]["length_m"] == 500.0 and br["E1"]["rate_a_MVA"] == 0.0
        assert pkg.meta()["topology.branch_overlay_unmatched"] == unmatched
        if unmatched:
            assert br["E107"]["rate_ref_MVA"] == ""
    assert "not 'unlimited'" in read_package(out).dictionary()[("branches", "branch", "*", "rate_a_MVA")]["description_en"]


@needs_legacy
def test_vsi_indices_in_run_offline_and_against_the_study_code(tmp_path):
    from iesresults.analysis.vsi import indices_from_package
    res = solve_system(ies134.build_case(abc=1, topology="DEMO"), "legacy")
    out = tmp_path / "abc1_vsi"
    A.export_result(res, out, vsi=True)
    pkg = read_package(out)
    s = {k[1]: r["value"] for k, r in _sys(pkg, "electric").items()}
    off = indices_from_package(pkg, 0)
    assert off["mismatch_pu"] < 1e-8                                   # the rebuilt network reproduces the solved one
    assert off["smin_J"] == pytest.approx(s["smin_J"], rel=1e-12) and off["smin_Jr"] == pytest.approx(s["smin_Jr"], rel=1e-12)
    # methods/ies134_vsi (polar element formulas, its own Ybus) on the same state; the study's base point
    # (ramp_points.csv A_elec_1.000, legacy MATPOWER): smin_J_dV 0.04106596, smin_Jr_dV 0.23274628
    assert s["smin_J"] == pytest.approx(0.04106596, abs=5e-9) and s["smin_Jr"] == pytest.approx(0.23274628, abs=5e-9)
    vdir = REPO / "methods" / "ies134_vsi"
    if (vdir / "vsi_core.py").is_file() and (REPO / "evaluator").is_dir():
        sys.path.insert(0, str(vdir))
        try:
            import vsi_core as V
        finally:
            sys.path.remove(str(vdir))
        bus = res.electric.bus.copy()
        bus[:, 1] = res.electric.bus_type_final
        Y, Vv, pv, pq, _b = V.electric_from_results(bus, res.electric.gen, res.electric.branch, res.electric_net.baseMVA)
        ref, _ = V.indices(*V.reduced_blocks(Y, Vv, pv, pq, "dV"), V.M_PQ_matrix(bus[:, 2], bus[:, 3], pv, pq))
        assert ref["smin_J"] == pytest.approx(s["smin_J"], rel=1e-10) and ref["smin_Jr"] == pytest.approx(s["smin_Jr"], rel=1e-10)


@needs_legacy
def test_a_load_ramp_is_a_scenario_package(tmp_path, capsys):
    from iesresults.cli import main
    out = tmp_path / "rampA"
    assert main(["export", "--case", "ies134", "--abc", "1", "--profile", "legacy", "--topology", "DEMO",
                 "--ramp", "electric=1:2:0.5", "--vsi", "--out", str(out)]) == 0
    rep = validate_package(out)
    assert rep.ok, rep.errors
    pkg = read_package(out)
    assert pkg.manifest["time"]["kind"] == "scenario" and pkg.axis()["name"] == "lambda"
    assert [s["axis_value"] for s in pkg.steps()] == [1.0, 1.5, 2.0]
    assert {s["timestamp"] for s in pkg.steps()} == {"2019-02-06T14:00"}        # one base point, three parameters
    pd = {(r["time_index"], r["element_id"]): r["value"] for r in pkg.rows("inputs", quantity="Pd")}
    loads = [e for (ti, e), v in pd.items() if ti == 0 and v != 0]
    assert len(loads) > 50 and all(pd[(2, e)] == pytest.approx(2.0 * pd[(0, e)], rel=1e-15) for e in loads)
    sj = [r["value"] for r in pkg.rows("system", quantity="smin_Jr")]
    assert sj[0] == pytest.approx(0.23274628, abs=5e-9) and sj[0] > sj[1] > sj[2]  # weaker as the load grows
    single = tmp_path / "abc1"
    A.export_result(solve_system(ies134.build_case(abc=1, topology="DEMO"), "legacy"), single)
    v0 = {r["element_id"]: r["value"] for r in read_package(single).rows("results_nodes", quantity="Vm")}
    v1 = {r["element_id"]: r["value"] for r in pkg.rows("results_nodes", quantity="Vm", time_index=0)}
    assert v0 == v1                                                    # lambda = 1 is the unscaled point, bit for bit
    capsys.readouterr()
    assert main(["vsi", str(out), "--time-index", "2"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["axis"]["name"] == "lambda" and len(info["steps"]) == 1
    st = info["steps"][0]
    assert st["axis_value"] == 2.0 and st["mismatch_pu"] < 1e-8 and st["smin_Jr"] == pytest.approx(sj[2], rel=1e-12)


def test_ramp_tables_of_the_vsi_studies(tmp_path):
    from iesresults.adapters.ramp_table import RampTableError, export_ramp_table
    t = tmp_path / "ramp_points.csv"
    head = ["job", "group", "lam", "e_success", "Vmin", "P_slack", "smin_J_dV", "smin_Jr_dV", "smin_JR_all_dV",
            "Jr_vec_top5_bus", "P_EB_spec"]
    with open(t, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerow(["A_elec_1.250", "A", "1.25", "1", "0.969", "20.6", "0.0400", "0.2315", "0.078", "73 41", ""])
        w.writerow(["A_elec_1.000", "A", "1.0", "1", "0.976", "8.5", "0.0410", "0.2327", "0.081", "73 41", ""])
        w.writerow(["C_heat_1.50", "C", "1.5", "1", "0.976", "8.5", "0.0410", "0.2327", "0.081", "73 41", ""])
    with pytest.raises(RampTableError, match="--group"):
        export_ramp_table(t, tmp_path / "x", preset="ies134-vsi")
    export_ramp_table(t, tmp_path / "A", preset="ies134-vsi", group="A")
    rep = validate_package(tmp_path / "A")
    assert rep.ok, rep.errors
    pkg = read_package(tmp_path / "A")
    assert [s["axis_value"] for s in pkg.steps()] == [1.0, 1.25]               # sorted by lambda
    assert [r["value"] for r in pkg.rows("system", quantity="smin_Jr_dV")] == [0.2327, 0.2315]
    assert math.isnan(pkg.rows("system", quantity="P_EB_spec")[0]["value"])    # empty cell: flagged gap value
    assert pkg.manifest["tables"]["results_nodes"]["empty_reason"]
    f2 = tmp_path / "fig2.csv"
    with open(f2, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["grid", "converged", "iters", "switched", "smin_J_paper", "smin_Jr", "V7", "m3-5"])
        w.writerow(["0.0", "True", "5", "", "0.0178", "5.80", "0.98", "12.5"])
        w.writerow(["1.0", "True", "6", "2", "0.0150", "4.10", "0.95", "12.6"])
        w.writerow(["1.5", "True", "7", "2+3", "0.0120", "2.00", "0.92", "12.7"])
        w.writerow(["2.0", "False", "", "", "", "", "", ""])
    export_ramp_table(f2, tmp_path / "v19", preset="vsi2019")
    rep = validate_package(tmp_path / "v19")
    assert rep.ok, rep.errors
    p = read_package(tmp_path / "v19")
    assert p.axis()["name"] == "dS" and p.manifest["time"]["failed_steps"] == [3]
    ev = [(int(r["time_index"]), r["value"]) for r in p.iter_rows("meta") if r["key"] == "event.pv_to_pq"]
    assert ev == [(1, '["2"]'), (2, '["3"]')]
    bad = tmp_path / "bad.csv"
    bad.write_text("grid,converged,mystery\n0,True,1\n", encoding="utf-8")
    with pytest.raises(RampTableError, match="mystery"):
        export_ramp_table(bad, tmp_path / "bad", preset="vsi2019")


# ------------------------------------------------------------------------------------------- hooks and series
def _tiny_npz(path):
    if not DEMO_OK:
        pytest.skip("legacy Demo files not available")
    raw = ies134.load_legacy()
    rows = [ies134.abc_inputs(raw, k) for k in (1, 2, 3, 4)]
    np.savez(path, ts=np.array(["2019-02-06 14:00", "2019-02-06 14:15", "2019-02-06 14:30", "2019-02-06 14:45"]),
             **{k: np.array([r[k] for r in rows]) for k in ("P", "H", "G", "C")},
             WT25=np.array([r["WT"] for r in rows]), PV25=np.array([r["PV"] for r in rows]),
             WT26=np.array([r["WT"] for r in rows]), PV26=np.array([r["PV"] for r in rows]))
    return path


@needs_legacy
def test_sweep_hook_writes_full_states(tmp_path):
    from iescore.cli import main
    npz = _tiny_npz(tmp_path / "inputs_year.npz")
    base = ["sweep", "--npz", str(npz), "--rows", "1:3", "--profile", "legacy"]
    assert main(base + ["--out", str(tmp_path / "plain")]) == 0
    assert main(base + ["--out", str(tmp_path / "hooked"), "--results-package"]) == 0
    pkg_dir = tmp_path / "hooked" / "results_package"
    rep = validate_package(pkg_dir)
    assert rep.ok, rep.errors
    pkg = read_package(pkg_dir)
    t = pkg.manifest["tables"]
    assert t["inputs"]["rows"] > 0 and t["results_nodes"]["rows"] > 0 and t["results_branches"]["rows"] > 0
    assert pkg.manifest["time"]["timestamps"] == ["2019-02-06T14:15", "2019-02-06T14:30"]
    assert [r["value"] for r in pkg.iter_rows("meta") if r["key"] == "dataset_row"] == ["1", "2"]

    def recs(d):
        with open(d / "records.csv", encoding="utf-8") as fh:
            return [{k: v for k, v in r.items() if not k.startswith("wall")} for r in csv.DictReader(fh)]
    assert recs(tmp_path / "plain") == recs(tmp_path / "hooked")             # the sweep's own output is unchanged
    gs1 = {r["ts"]: float(r["GS1"]) for r in recs(tmp_path / "plain")}
    got = {s["timestamp"].replace("T", " "): r["value"] for s in pkg.steps()
           for r in pkg.rows("system", quantity="GS1", time_index=s["time_index"])}
    assert got == gs1


@needs_legacy
def test_run_hook_and_export_give_the_same_package_content(tmp_path):
    from iescore.cli import main as icli
    from iesresults.cli import main as rcli
    assert icli(["run", "--case", "ies134", "--abc", "1", "--profile", "corrected", "--topology", "CFG",
                 "--out", str(tmp_path / "run"), "--results-package"]) == 0
    assert rcli(["export", "--case", "ies134", "--abc", "1", "--profile", "corrected", "--topology", "CFG",
                 "--out", str(tmp_path / "exp")]) == 0
    a, b = read_package(tmp_path / "run" / "results_package"), read_package(tmp_path / "exp")
    assert a.run_id == b.run_id and a.manifest["time"]["timestamps"] == ["2019-02-06T14:00"]
    for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system"):
        assert (a.path / f"{t}.csv").read_bytes() == (b.path / f"{t}.csv").read_bytes(), t
    assert ("system", "wall_build_s") in _conv(a)


@needs_legacy
def test_parallel_series_with_a_tiny_window_gives_the_same_tables(tmp_path):
    from iesresults.adapters.series import SeriesError, export_npz_series
    npz = _tiny_npz(tmp_path / "inputs_year.npz")
    export_npz_series(npz, tmp_path / "w1", rows=[0, 1, 2, 3], profile="legacy")
    export_npz_series(npz, tmp_path / "w2", rows=[0, 1, 2, 3], profile="legacy", workers=2, chunksize=1, window=1)
    a, b = read_package(tmp_path / "w1"), read_package(tmp_path / "w2")
    assert a.run_id == b.run_id and validate_package(tmp_path / "w2").ok
    for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system"):
        assert (a.path / f"{t}.csv").read_bytes() == (b.path / f"{t}.csv").read_bytes(), t
    assert b.run["environment"]["workers"] == 2
    with pytest.raises(SeriesError, match="twice"):
        export_npz_series(npz, tmp_path / "dup", timestamps=["2019-02-06 14:15", "2019-02-06 14:00", "2019-02-06 14:15"])


@needs_legacy
def test_sweep_records_package_uses_the_common_time_index(tmp_path):
    from iescore.sweep import run_sweep
    from iesresults.adapters.sweep_dir import export_sweep_dir
    npz = _tiny_npz(tmp_path / "inputs_year.npz")
    run_sweep(npz, tmp_path / "sweep", profile="legacy", rows=range(2, 4))
    export_sweep_dir(tmp_path / "sweep", tmp_path / "pkg")
    rep = validate_package(tmp_path / "pkg")
    assert rep.ok, rep.errors
    pkg = read_package(tmp_path / "pkg")
    assert pkg.manifest["time"]["time_index"] == [0, 1]
    assert [r["value"] for r in pkg.iter_rows("meta") if r["key"] == "dataset_row"] == ["2", "3"]
    assert "not recorded by an iescore sweep" in pkg.manifest["tables"]["inputs"]["empty_reason"]


@needs_legacy
def test_legacy_workspace_inputs_and_fixed_sources_match_the_iescore_package(tmp_path):
    pytest.importorskip("scipy.io")
    from iescore.evaladapter import write_workspace
    from iesresults.adapters.legacy_ws import export_legacy_workspace
    res = solve_system(ies134.build_case(abc=1, topology="DEMO"), "legacy")
    ws = write_workspace(res, tmp_path / "iescore_ws.mat")
    export_legacy_workspace(ws, tmp_path / "leg", demo_dir=ies134.default_legacy_dir(), timestamp="2019-02-06 14:00")
    A.export_result(res, tmp_path / "ies", timestamp="2019-02-06T14:00")
    lp, ip = read_package(tmp_path / "leg"), read_package(tmp_path / "ies")
    assert validate_package(tmp_path / "leg").ok and lp.manifest["time"]["timestamps"] == ["2019-02-06T14:00"]
    ls, is_ = {k[1]: r["value"] for k, r in _sys(lp).items()}, {k[1]: r["value"] for k, r in _sys(ip).items()}
    assert ls["GS2"] == is_["GS2"] == 2000.0 and ls["HS2"] == pytest.approx(is_["HS2"])
    lphi = {r["element_id"]: r["value"] for r in lp.rows("inputs", quantity="phi", carrier="heat")}
    iphi = {r["element_id"]: r["value"] for r in ip.rows("inputs", quantity="phi", carrier="heat")}
    assert lphi.keys() == iphi.keys() and all(lphi[k] == pytest.approx(iphi[k], abs=1e-9) for k in lphi)
    rphi = {r["element_id"] for r in lp.rows("results_nodes", quantity="phi", carrier="heat")}
    assert rphi and rphi <= {r["element_id"] for r in ip.rows("results_nodes", quantity="phi", carrier="heat")}
    assert "MAIN.m adds" in lp.dictionary()[("inputs", "node", "electric", "Pd")]["description_en"]


@needs_legacy
def test_pv_to_pq_events_and_history_stages_along_a_ramp(tmp_path):
    from iesresults.cli import main
    out = tmp_path / "qlim"
    assert main(["export", "--case", "ies134", "--abc", "1", "--profile", "legacy", "--topology", "DEMO",
                 "--enforce-q-lims", "--ramp", "electric=1,3", "--history", "--out", str(out)]) == 0
    assert validate_package(out).ok
    pkg = read_package(out)
    ev = {int(r["time_index"]): json.loads(r["value"]) for r in pkg.iter_rows("meta") if r["key"] == "event.qlim_switched"}
    assert list(ev) == [1] and ev[1][0]["generator"] == "N19:WT1+ES7" and ev[1][0]["limit"] == "max"
    assert [r["value"] for r in pkg.rows("convergence", quantity="n_qlim_switched")] == [0, 1]
    stages = {(r["time_index"], r["stage"]) for r in pkg.iter_rows("convergence_history") if r["carrier"] == "electric"}
    assert stages == {(0, 1), (1, 1), (1, 2)}                          # the Q-limit round is a second Newton call
    assert pkg.run["solve_options"]["electric"]["enforce_q_lims"] is True


def test_run_id_distinguishes_the_step_a_solve_is_filed_under(tmp_path):
    from iescore.jsoncase import load_json
    res = solve_system(load_json(TOY), "corrected")
    A.export_result(res, tmp_path / "a")
    A.export_result(res, tmp_path / "b", timestamp="2019-02-06T14:00")
    A.export_result(res, tmp_path / "c", timestamp="2019-02-06T14:00")
    ids = [read_package(tmp_path / x).run_id for x in "abc"]
    assert ids[0] != ids[1] == ids[2]
