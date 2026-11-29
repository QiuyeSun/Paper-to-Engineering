"""IES134 loader, coupling chain, JSON round trip, derived controls, evaluator adapter, CLI.

The legacy-reproduction regression (abc 1..4 against the Octave states) is in test_iescore_legacy_reference.py."""
import json
import re
from pathlib import Path

import numpy as np
import pytest
from iescore_testkit import EXAMPLES as EX
from iescore_testkit import needs_legacy

from iescore import ies134
from iescore.jsoncase import case_from_dict, case_to_dict, load_json
from iescore.system import Control, cchp_algebra, solve_system
from iescore_testkit import raw, evaluator  # noqa: F401  (pytest fixtures)


@needs_legacy
def test_constants_match_main_m(raw):
    main = (Path(raw["dir"]) / "MAIN.m").read_text(encoding="utf-8", errors="replace")
    pairs = {"cp": "cp", "rou_C": "rho_C", "K_C": "K_C", "alpha_C": "alpha_C", "Ta_C": "Ta", "rou_H": "rho_H",
             "K_H": "K_H", "alpha_H": "alpha_H", "COP_C": "COP_C", "eta_H_CCHP": "eta_H_CCHP", "eta_Q": "eta_Q",
             "eta_cchp_E": "eta_cchp_E", "LHV_G": "LHV_G", "eta_P2G": "eta_P2G", "P_GS": "P_GS", "rouG": "rouG",
             "uG": "uG", "K_G": "K_G", "T0": "T0", "TG": "TG"}
    for var, key in pairs.items():
        m = re.search(rf"(?m)^{re.escape(var)}\s*=\s*([-+0-9.eE]+)\s*;", main)
        assert m and float(m.group(1)) == ies134.CONST[key], var
    assert "Ts_C=7*ones" in main and "Tr_C=12*ones" in main
    assert "Ts_H=120*ones(Hnode_num,1)-Ta_H" in main and "Tr_H=70*ones(Hnode_num,1)-Ta_H" in main
    assert "*0.278)" in main


@needs_legacy
def test_shapes_and_row_sums(raw):
    assert raw["bus"].shape == (111, 13) and raw["gen"].shape[0] == 26 and raw["branch"].shape == (111, 13)
    assert raw["nodeH"].shape == (104, 5) and raw["pipeH"].shape == (104, 6)
    assert raw["nodeG"].shape == (100, 3) and raw["pipeG"].shape == (103, 5)
    assert raw["nodeC"].shape == (9, 4) and raw["pipeC"].shape == (8, 6)
    assert np.allclose(raw["timeloadP"].sum(1), [48.857, 49.404, 50.102, 50.890], atol=1e-9)
    assert np.allclose(raw["timeloadQ"].sum(1), [18.140, 17.797, 18.652, 18.857], atol=1e-9)
    assert np.allclose(raw["time_hload"].sum(1), [38.58, 38.858, 39.105, 39.289], atol=1e-9)
    assert len(raw["labels"]["ebus"]) == 111 and raw["labels"]["ebus"][110] == "N64"


@needs_legacy
@pytest.mark.parametrize("topo,frm", [("DEMO", (55, 21, 20)), ("HYBRID", (55, 20, 21)), ("CFG", (22, 20, 21)),
                                      ("E107CFG", (22, 21, 20))])
def test_topology_profiles(raw, topo, frm):
    case = ies134.build_case(raw=raw, topology=topo)
    br = case.electric.branch
    assert tuple(int(x) for x in br[106:109, 0]) == frm
    assert tuple(int(x) for x in br[106:109, 1]) == (107, 108, 109)
    assert br.shape[0] == 112 and br[111, 10] == 0           # E112 normally open
    lab = case.electric.bus_labels
    assert lab[frm[0] - 1] in ("N79", "N22") and lab[106] == "N131"


@needs_legacy
def test_device_mapping_uses_table_nodes(raw):
    case = ies134.build_case(raw=raw)
    gb = case.devices.gb
    assert [(d.heat_node + 1, d.gas_node + 1) for d in gb] == [(58, 55), (82, 78), (91, 87)]
    assert [case.heat.node_labels[d.heat_node] for d in gb] == ["N84", "N108", "N117"]
    assert [case.gas.node_labels[d.gas_node] for d in gb] == ["N84", "N108", "N117"]
    case.devices.gb[0].H_MW, case.devices.gb[0].G_m3h = 0.1, 11.145
    res = solve_system(case, "legacy")
    assert res.converged
    assert res.gas_net.load[54] == pytest.approx(case.gas.load[54] + 11.145)   # GB gas enters the gas solve (DI-13)
    assert res.heat_net.phi[57] == pytest.approx(case.heat.phi[57] - 0.1)      # GB heat at H58 = N84 (DI-12)


def test_cchp_algebra_identities():
    from iescore.system import CCHP
    c = cchp_algebra(CCHP(gen_row=0, gas_node=0), H=10.0, C=7.93)
    assert c["QT"] == pytest.approx((7.93 / 1.2 + 10 / 0.9) / 0.5)
    assert c["E"] == pytest.approx(0.4 * c["QT"]) and c["G"] == pytest.approx(1000 * c["QT"] / 9.97)
    assert c["QW"] == pytest.approx(c["QC"] + c["QH"])


@needs_legacy
def test_dataset_injection_of_demo_row_equals_abc1(raw):
    a = ies134.abc_inputs(raw, 1)
    d = ies134.dataset_inputs(raw, a["P"], a["H"], a["G"], a["C"], a["WT"], a["PV"], q_rule="qs")
    d["Q"] = a["Q"]
    ra = solve_system(ies134.build_case(a, raw=raw), "legacy")
    rd = solve_system(ies134.build_case(d, raw=raw), "legacy")
    assert np.array_equal(ra.electric.Vm, rd.electric.Vm) and np.array_equal(ra.heat.m, rd.heat.m)
    q = ies134.q_ratio(raw, "qs")
    assert q[32] == 0.0 and np.all(q[np.arange(58) != 32] > 0.3)       # N108 has static Pd = 0


@needs_legacy
@pytest.mark.parametrize("profile", ["legacy", "corrected"])
def test_json_round_trip(raw, profile, tmp_path):
    case = ies134.build_case(raw=raw, abc=2, topology="CFG")
    d = case_to_dict(case)
    case2 = case_from_dict(json.loads(json.dumps(d)))
    r1, r2 = solve_system(case, profile), solve_system(case2, profile)
    assert np.array_equal(r1.electric.Vm, r2.electric.Vm)
    assert np.array_equal(r1.gas.P_gauge, r2.gas.P_gauge)
    assert np.allclose(r1.heat.m, r2.heat.m, atol=0) and np.allclose(r1.cold.Ts, r2.cold.Ts, atol=0)


@pytest.mark.parametrize("profile", ["legacy", "corrected"])
def test_toy_case_balances(profile):
    case = load_json(EX / "toy_3carrier.json")
    res = solve_system(case, profile)
    assert res.converged
    from iescore.results import summary
    s = summary(res)
    for k, v in s["balances"].items():
        if k == "heat_MW" and profile == "legacy":
            assert "fixed_return_at_nonleaf_load" in res.heat.flags     # legacy convention at a non-leaf load
            continue
        assert abs(v) < 1e-8, k
    c = res.coupling["cchp"][0]
    assert res.electric.gen[1, 1] == pytest.approx(c["E"]) and c["C"] == pytest.approx(res.cold.slack_exact)


@needs_legacy
def test_dc_ebm_controls(raw):
    base = solve_system(ies134.build_case(raw=raw, abc=1), "legacy")
    hs1 = base.heat.slack_exact
    case = ies134.build_case(raw=raw, abc=1, control=Control(mode="dc_ebm", hs1_base=hs1 - 1.0))
    r = solve_system(case, "legacy")
    pe = r.coupling["dc_ebm"]["P_EB_MW"]
    assert sum(pe) == pytest.approx(1.0 / 0.95, rel=1e-9) and pe[0] == pytest.approx(2 * pe[1])
    assert np.array_equal(r.heat.m, base.heat.m)                       # one pass, heat unchanged
    cap = solve_system(ies134.build_case(raw=raw, abc=1, control=Control(mode="dc_ebm_cap", hs1_base=hs1 - 10.0)), "legacy")
    assert cap.coupling["dc_ebm"]["saturated"] and sum(cap.coupling["dc_ebm"]["P_EB_MW"]) == pytest.approx(4.2)
    loc = solve_system(ies134.build_case(raw=raw, abc=1, control=Control(mode="dc_ebm_local", hs1_base=hs1 - 1.0)), "legacy")
    assert loc.converged and loc.outer_iterations > 1
    assert loc.heat.slack_exact == pytest.approx(hs1 - 1.0, abs=1e-8)   # EB heat at N103/N122 holds HS1 at base
    eh = loc.coupling["dc_ebm_local"]["EB_heat_MW"]
    assert eh[0] == pytest.approx(2 * eh[1]) and 0.95 < sum(eh) < 1.05
    cl = loc.coupling["dc_ebm_local"]
    assert cl["converged"] and not cl["saturated"] and cl["HS1_minus_base_MW"] == pytest.approx(0.0, abs=1e-8)
    assert loc.thermal_fallback["heat"]["n_solves"] == loc.outer_iterations


@needs_legacy
def test_dc_ebm_local_saturation_and_loop_failure_are_reported(raw):
    """Review finding: the control loop's convergence is part of `converged`; EB saturation is flagged."""
    sat = solve_system(ies134.build_case(raw=raw, abc=1, control=Control(mode="dc_ebm_local", hs1_base=10.0)), "legacy")
    cl = sat.coupling["dc_ebm_local"]
    assert sat.converged and cl["converged"] and cl["saturated"]
    assert sum(cl["EB_heat_MW"]) == pytest.approx(4.2 * 0.95) and cl["HS1_minus_base_MW"] > 5.0
    assert "control_saturated" in sat.flags
    short = solve_system(ies134.build_case(raw=raw, abc=1, control=Control(mode="dc_ebm_local", hs1_base=18.0, max_outer=2)),
                         "legacy")
    assert not short.converged and short.flags["converged"]["control"] is False and "outer_loop" in short.flags


@needs_legacy
def test_evaluator_workspace_and_t2_gates(raw, tmp_path, evaluator):
    from iescore import evaladapter
    for profile in ("legacy", "corrected"):
        res = solve_system(ies134.build_case(raw=raw, abc=1), profile)
        g = evaladapter.evaluate_t2(res, tmp_path / profile)
        bad = [(x["id"], x["status"], x["worst"]) for x in g["gates"] if x["status"] not in ("PASS", "INFO", "NOT_APPLICABLE")]
        assert g["status"] == "pass" and g["pass"] is True, (profile, bad, g.get("not_evaluated"))
        assert g["gates_source"].endswith("gates_v1.yaml") and not g["gates_fallback"]


@needs_legacy
def test_cli_run_writes_outputs(tmp_path):
    from iescore.cli import main
    assert main(["run", "--abc", "1", "--profile", "corrected", "--topology", "CFG", "--out", str(tmp_path)]) == 0
    s = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert s["converged"] and s["case"]["topology"] == "CFG" and s["case"]["identity"].startswith("derived/legacy/asis/abc1+")
    assert s["case_identity"]["changes"] == ["electric.branch"]
    assert s["thermal_fallback"]["heat"]["used"] is False and s["thermal_fallback"]["heat"]["level"] == 0
    assert "host" not in s["environment"]
    head = (tmp_path / "results.csv").read_text(encoding="utf-8").splitlines()[0]
    assert head == "carrier,local_id,global_id,quantity,unit,value,source"
    assert main(["export-json", "--abc", "1", "--out", str(tmp_path / "c.json")]) == 0
    assert load_json(tmp_path / "c.json").name == "IES134"


@needs_legacy
def test_compare_round_trip_through_a_written_workspace(raw, tmp_path):
    """compare.py against the legacy workspace layout written by evaladapter (full network, no MH1 reduction)."""
    from iescore.compare import compare_with_workspace, load_ws, stopping_info
    from iescore.evaladapter import write_workspace
    res = solve_system(ies134.build_case(raw=raw, abc=3), "legacy")
    ws = load_ws(write_workspace(res, tmp_path / "ws.mat", reduce_pruned=False))
    rows = compare_with_workspace(res, ws)
    assert len(rows) >= 20 and all(r["n"] > 0 for r in rows)
    assert max(r["max_abs"] for r in rows) < 1e-9, [(r["quantity"], r["max_abs"]) for r in rows if r["max_abs"] >= 1e-9]
    assert stopping_info(ws)["Iter_H"] == res.heat.outer_iterations


def test_default_legacy_dir_follows_the_shared_convention(tmp_path, monkeypatch):
    """Demo lookup = $IES134_DEMO_DIR, else <repo>/legacy/demo_mef (as ies134.config and ref-v1). The deprecated
    alias $AI4R_LEGACY_DIR needs the opt-in IES134_DEMO_FALLBACKS=1 and is tried only after legacy/demo_mef."""
    import warnings
    a, b, repo = tmp_path / "a", tmp_path / "b", tmp_path / "repo"
    for d in (a, b, repo / "legacy" / "demo_mef"):
        d.mkdir(parents=True)
        (d / "Edata.m").write_text("% stand-in\n", encoding="utf-8")
    for v in ("IES134_DEMO_DIR", "AI4R_LEGACY_DIR", "IES134_DEMO_FALLBACKS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(ies134, "repo_path", lambda *parts: repo.joinpath(*parts))
    assert ies134.default_legacy_dir() == repo / "legacy" / "demo_mef"
    monkeypatch.setenv("AI4R_LEGACY_DIR", str(b))                   # no opt-in: ignored, the repository copy wins
    assert ies134.default_legacy_dir() == repo / "legacy" / "demo_mef"
    monkeypatch.setenv("IES134_DEMO_FALLBACKS", "1")                # opt-in: still after legacy/demo_mef
    assert ies134.default_legacy_dir() == repo / "legacy" / "demo_mef"
    monkeypatch.setenv("IES134_DEMO_DIR", str(a))                   # the shared variable is the only candidate
    assert ies134.default_legacy_dir() == a
    monkeypatch.setenv("IES134_DEMO_DIR", str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError, match="IES134_DEMO_DIR"):
        ies134.default_legacy_dir()
    monkeypatch.delenv("IES134_DEMO_DIR")
    monkeypatch.setattr(ies134, "repo_path", lambda *parts: None)  # no checkout (installed copy, public release)
    with pytest.warns(DeprecationWarning, match="AI4R_LEGACY_DIR"):
        assert ies134.default_legacy_dir() == b
    monkeypatch.delenv("IES134_DEMO_FALLBACKS")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(FileNotFoundError, match="ignored without IES134_DEMO_FALLBACKS=1"):
            ies134.default_legacy_dir()
    assert ies134.LEGACY_ENV == ("IES134_DEMO_DIR",)
