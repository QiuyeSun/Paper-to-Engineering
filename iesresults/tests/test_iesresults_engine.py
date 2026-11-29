"""Adapters: iescore solves (IES134 abc rows, JSON cases, S6 benchmarks), time series (abc rows, a small inputs_year.npz),
sweep records, legacy workspaces, and the opt-in hook of ``python -m iescore run``.  Pure Python (numpy + scipy), no
Octave, no servers.  The IES134 tests need the legacy Demo files ($IES134_DEMO_DIR or legacy/demo_mef) and skip without
them; the S6 benchmark test needs cases/benchmarks/ (removable for a public release)."""
import json
import math
import os
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from iesresults_testkit import REPO

from iesresults import read_package, validate_package
from iesresults.adapters import iescore_result as A
from iescore import ies134
from iescore.results import long_rows
from iescore.system import solve_system

DEMO_OK = ies134.legacy_available()
needs_legacy = pytest.mark.skipif(not DEMO_OK, reason="legacy Demo files not available ($IES134_DEMO_DIR or legacy/demo_mef)")
TOY = REPO / "iescore" / "iescore" / "examples" / "toy_3carrier.json"
SYNTH = REPO / "cases" / "benchmarks" / "synthetic" / "synthetic_grid_multisource_4x4.json"


def _package_values(pkg) -> dict:
    """{(table, carrier, element_type, element_id, quantity, time_index): (value text-equivalent float, unit, source)}"""
    out = {}
    for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system", "convergence"):
        for r in pkg.iter_rows(t):
            out[(t, r["carrier"], r["element_type"], r["element_id"], r["quantity"], r["time_index"])] = \
                (r["value"], r["unit"], r["source"], r["flag"])
    return out


def _same(a: float, b: float) -> bool:
    return (math.isnan(a) and math.isnan(b)) or np.float64(a).tobytes() == np.float64(b).tobytes()


def _check_long_rows_complete(res, pkg_dir):
    """Every long_rows row is in the package exactly once, bit for bit, with its unit and source (the coupling
    scalars re-attached to their device or to the system table).  At a device port node the as-solved 'input' of
    long_rows (Pd, gas load / supply, phi, the CCHP generator Pg) is the 'derived' row, next to the case value in
    inputs."""
    pkg = read_package(pkg_dir)
    found = {}
    for (t, c, et, eid, q, ti), v in _package_values(pkg).items():
        found.setdefault((c, et, eid, q), []).append(v)
    _topo, ids, _meta = A.build_topology(res)
    n = 0
    for carrier, lid, gid, q, unit, value, source in long_rows(res):
        if carrier == "coupling":
            if q in A._SYSTEM_SCALARS:
                key = (A._SYSTEM_SCALARS[q], "system", "system", q)
            else:
                kind, sfx, part = A._DEV_RE.match(q).groups()
                eid = ids["cchp" if kind == "CCHP" else "p2g"][int(sfx or 1) - 1][0]
                key = (A._DEV_CARRIER[part], "device", eid, part)
        elif carrier == "electric_gen":
            key = ("electric", "device", ids["gen"][int(lid)][0], q)
        elif carrier == "unit":
            key = ("electric", "device", ids["unit"][lid][0], q)
        else:
            key = (carrier, "node" if q in A._NODE_Q.get(carrier, ()) else "branch", gid, q)
        hits = found.get(key, [])
        if len(hits) == 2 and source == "input":                   # device port: case value + as-solved value
            assert sorted(h[2] for h in hits) == ["derived", "input"], (key, hits)
            got = [h for h in hits if h[2] == "derived"][0]
            assert _same(got[0], float(value)) and got[1] == unit, (key, got, value)
            n += 1
            continue
        assert len(hits) == 1, key
        got = hits[0]
        assert _same(got[0], float(value)), (key, got, value)
        assert got[1] == unit and got[2] == source, (key, got, unit, source)
        n += 1
    return n


def test_json_case_without_the_demo(tmp_path):
    from iescore.jsoncase import load_json
    res = solve_system(load_json(TOY), "corrected")
    out = tmp_path / "toy"
    A.export_result(res, out, label="toy")
    rep = validate_package(out)
    assert rep.ok, rep.errors
    assert _check_long_rows_complete(res, out) > 50
    pkg = read_package(out)
    kinds = Counter((r["kind"], r["record"]) for r in pkg.topology("devices"))
    assert kinds[("CCHP", "port")] >= 3 and kinds[("P2G", "port")] == 2 and kinds[("EB", "port")] == 2


@needs_legacy
def test_ies134_abc1_single_point_is_complete(tmp_path):
    case = ies134.build_case(abc=1, topology="CFG")
    res = solve_system(case, "corrected")
    out = tmp_path / "abc1"
    A.export_result(res, out, xlsx=True)
    rep = validate_package(out)
    assert rep.ok, rep.errors
    assert _check_long_rows_complete(res, out) == len(long_rows(res))
    pkg = read_package(out)
    topo = Counter((r["carrier"]) for r in pkg.topology("nodes"))
    assert topo == {"electric": 111, "gas": 100, "heat": 104, "cold": 9}
    br = Counter((r["carrier"]) for r in pkg.topology("branches"))
    assert br == {"electric": 112, "gas": 103, "heat": 104, "cold": 8}
    e112 = [r for r in pkg.topology("branches") if r["element_id"] == "E112"][0]
    assert e112["in_service"] == 0 and (e112["from_element_id"], e112["to_element_id"]) == ("N37", "N35")
    ports = {(r["element_id"], r["carrier"]): r["node_element_id"] for r in pkg.topology("devices") if r["record"] == "port"}
    assert ports[("CCHP", "electric")] == ports[("CCHP", "gas")] == ports[("CCHP", "heat")] == "N64"
    assert ports[("P2G1", "electric")] == "N134" and ("EB2", "heat") in ports and ("EC1", "cold") in ports
    # the 'no re-run' check: every value a paper figure / table of the IES134 report needs is in the package
    need = {("results_nodes", "electric", "Vm"): 111, ("results_nodes", "electric", "Va"): 111,
            ("results_nodes", "gas", "P_gauge"): 100, ("results_nodes", "heat", "Ts"): 104,
            ("results_nodes", "heat", "Tr"): 104, ("results_nodes", "cold", "Ts"): 9, ("results_nodes", "cold", "Tr"): 9,
            ("results_branches", "electric", "Pf"): 112, ("results_branches", "electric", "Ploss"): 112,
            ("results_branches", "electric", "Qloss"): 112, ("results_branches", "gas", "f"): 103,
            ("results_branches", "heat", "m"): 104, ("results_branches", "heat", "heat_loss_supply"): 104,
            ("results_branches", "heat", "loss_legacy_formula"): 104, ("results_branches", "cold", "m"): 8,
            ("inputs", "electric", "Pd"): 111, ("inputs", "electric", "P"): 27, ("inputs", "heat", "phi"): 104,
            ("inputs", "gas", "load"): 100, ("inputs", "heat", "H_set"): 8, ("results_devices", "electric", "E"): 1,
            ("results_devices", "gas", "G"): 2, ("system", "electric", "DS_P"): 1, ("system", "gas", "GS1"): 1,
            ("system", "heat", "HS1"): 1, ("system", "heat", "loss_ambient_total"): 1,
            ("convergence", "heat", "outer_iterations"): 1, ("convergence", "system", "flag_nonfinite"): 1}
    have = Counter((t, k[1], k[4]) for k in _package_values(pkg) for t in [k[0]])
    for k, n in need.items():
        assert have[k] == n, (k, have[k], n)
    s = {r["quantity"]: r["value"] for r in pkg.rows("system", carrier="electric")}
    assert s["DS_P"] == pytest.approx(8.5321185, abs=1e-6)
    conv = {(r["carrier"], r["quantity"]): r["value"] for r in pkg.iter_rows("convergence")}
    assert conv[("system", "converged")] == 1 and conv[("system", "flag_nonfinite")] == 0
    flags = Counter(r["flag"] for r in pkg.iter_rows("results_branches"))
    # gas lambda and K are inf at exactly zero flow (G78; G87 is 0.0 on macOS, -2.3e-23 m3/h on Linux: round-off)
    assert flags["zero_flow"] == 2 * int(np.sum(res.gas.f == 0)) >= 2 and flags["nonfinite"] == 0


@needs_legacy
def test_iescore_cli_hook_is_opt_in_and_keeps_the_default_outputs(tmp_path, capsys):
    from iescore.cli import main
    base = ["run", "--case", "ies134", "--abc", "1", "--profile", "legacy"]
    assert main(base + ["--out", str(tmp_path / "plain")]) == 0
    assert main(base + ["--out", str(tmp_path / "hooked"), "--results-package", "--results-xlsx"]) == 0
    assert sorted(p.name for p in (tmp_path / "plain").iterdir()) == ["results.csv", "summary.json"]
    assert (tmp_path / "plain" / "results.csv").read_bytes() == (tmp_path / "hooked" / "results.csv").read_bytes()
    a = json.loads((tmp_path / "plain" / "summary.json").read_text(encoding="utf-8"))
    b = json.loads((tmp_path / "hooked" / "summary.json").read_text(encoding="utf-8"))
    for d in (a, b):
        d.pop("timing_s")
        for fb in d["thermal_fallback"].values():
            fb.pop("wall_s", None)
    assert a == b
    pkg = tmp_path / "hooked" / "results_package"
    assert validate_package(pkg).ok and (pkg / "results.xlsx").is_file()
    assert "results package:" in capsys.readouterr().out
    assert main(base + ["--out", str(tmp_path / "x"), "--results-package", str(tmp_path / "elsewhere")]) == 0
    assert validate_package(tmp_path / "elsewhere").ok


def test_iescore_cli_hook_refuses_without_iesresults(tmp_path, monkeypatch, capsys):
    import sys
    from iescore import cli, pathutil
    monkeypatch.setitem(sys.modules, "iesresults", None)            # 'import iesresults' raises ImportError
    monkeypatch.setattr(pathutil, "repo_root", lambda: None)
    out = tmp_path / "run"
    assert cli.main(["run", "--case", str(TOY), "--profile", "corrected", "--out", str(out), "--results-package"]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "needs the iesresults package" in err[0]
    assert not out.exists()


@needs_legacy
def test_abc_rows_as_a_short_time_series(tmp_path):
    from iesresults.adapters.series import ABC_TIMESTAMPS, export_abc_series
    out = tmp_path / "abc"
    export_abc_series(out, (1, 2, 3, 4), profile="legacy", topology="DEMO")
    rep = validate_package(out)
    assert rep.ok, rep.errors
    pkg = read_package(out)
    assert pkg.n_steps == 4 and pkg.manifest["time"]["timestamps"] == [ABC_TIMESTAMPS[k] for k in (1, 2, 3, 4)]
    ids = [r["value"] for r in pkg.iter_rows("meta") if r["key"] == "case_identity"]
    assert ids == [f"legacy/asis/abc{k}" for k in (1, 2, 3, 4)]
    single = tmp_path / "abc3"
    A.export_result(solve_system(ies134.build_case(abc=3), "legacy"), single)
    s3 = {(r["carrier"], r["element_id"], r["quantity"]): r["value"]
          for r in read_package(single).iter_rows("results_nodes")}
    series = {(r["carrier"], r["element_id"], r["quantity"]): r["value"]
              for r in pkg.iter_rows("results_nodes") if r["time_index"] == 2}
    assert s3.keys() == series.keys() and all(_same(s3[k], series[k]) for k in s3)
    assert len({r["time_index"] for r in pkg.iter_rows("convergence")}) == 4


def _tiny_npz(path: Path):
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
def test_npz_series_subset_and_the_sweep_records_agree(tmp_path):
    from iescore.sweep import run_sweep
    from iesresults.adapters.series import export_npz_series, read_timestamps_file
    from iesresults.adapters.sweep_dir import export_sweep_dir
    npz = _tiny_npz(tmp_path / "inputs_year.npz")
    tsf = tmp_path / "ts.txt"
    tsf.write_text("# sample\n2019-02-06 14:15\tpart\n2019-02-06 14:45\tpart\n", encoding="utf-8")
    full = tmp_path / "npz_full"
    export_npz_series(npz, full, timestamps=read_timestamps_file(tsf), profile="legacy")
    sub = tmp_path / "npz_sub"
    export_npz_series(npz, sub, rows=[1, 3], profile="legacy", quantities=["Vm", "results_branches:m"],
                      compress=True, xlsx=True)
    for p in (full, sub):
        rep = validate_package(p)
        assert rep.ok, rep.errors
    pf, ps = read_package(full), read_package(sub)
    assert pf.manifest["time"]["timestamps"] == ["2019-02-06T14:15", "2019-02-06T14:45"]
    assert ps.manifest["subset"]["quantities"] == ["Vm", "results_branches:m"]
    assert {r["quantity"] for r in ps.iter_rows("results_nodes")} == {"Vm"}
    assert {r["quantity"] for r in ps.iter_rows("results_branches")} == {"m"}
    assert ps.manifest["tables"]["inputs"]["rows"] == 0
    assert ps.manifest["tables"]["system"]["rows"] == pf.manifest["tables"]["system"]["rows"]   # never filtered
    run_sweep(npz, tmp_path / "sweep", profile="legacy", rows=range(0, 4))
    sw = tmp_path / "sweep_pkg"
    export_sweep_dir(tmp_path / "sweep", sw)
    rep = validate_package(sw)
    assert rep.ok, rep.errors
    psw = read_package(sw)
    assert psw.n_steps == 4
    a = {r["time_index"]: r["value"] for r in pf.rows("system", quantity="GS1")}       # time 0, 1 = rows 1, 3
    b = {r["time_index"]: r["value"] for r in psw.rows("system", quantity="GS1")}       # time = sweep row
    assert _same(a[0], b[1]) and _same(a[1], b[3])
    e = {r["time_index"]: r["value"] for r in psw.rows("results_devices", quantity="E")}
    f = {r["time_index"]: r["value"] for r in pf.rows("results_devices", quantity="E", element_id="CCHP")}
    assert _same(e[3], f[1])


@needs_legacy
def test_legacy_workspace_adapter_on_an_iescore_written_workspace(tmp_path):
    pytest.importorskip("scipy.io")
    from iescore.evaladapter import write_workspace
    from iesresults.adapters.legacy_ws import export_legacy_workspace
    res = solve_system(ies134.build_case(abc=1, topology="DEMO"), "legacy")
    ws = write_workspace(res, tmp_path / "iescore_ws.mat")
    out = tmp_path / "legacy_pkg"
    export_legacy_workspace(ws, out, demo_dir=ies134.default_legacy_dir())
    rep = validate_package(out)
    assert rep.ok, rep.errors
    ref = tmp_path / "iescore_pkg"
    A.export_result(res, ref)
    lp, ip = read_package(out), read_package(ref)
    for t in ("nodes",):
        assert {(r["carrier"], r["element_id"]) for r in lp.topology(t)} == \
            {(r["carrier"], r["element_id"]) for r in ip.topology(t)}
    li = {(r["carrier"], r["element_id"], r["quantity"]): r["value"] for r in lp.iter_rows("results_nodes")}
    ii = {(r["carrier"], r["element_id"], r["quantity"]): r["value"] for r in ip.iter_rows("results_nodes")}
    for q in ("Vm", "Va", "P_gauge", "Ts", "Tr"):
        keys = [k for k in li if k[2] == q]
        assert keys and all(_same(li[k], ii[k]) for k in keys), q
    lb = {(r["carrier"], r["element_id"], r["quantity"]): r["value"] for r in lp.iter_rows("results_branches")}
    ib = {(r["carrier"], r["element_id"], r["quantity"]): r["value"] for r in ip.iter_rows("results_branches")}
    assert all(_same(lb[k], ib[k]) for k in lb if k[2] in ("m", "f", "Pf", "loss_legacy_formula"))
    assert lp.run["adapter"] == "legacy-octave-workspace"


@pytest.mark.skipif(not os.environ.get("IES134_WS"), reason="set IES134_WS to a legacy MAIN.m workspace (.mat)")
@needs_legacy
def test_legacy_workspace_adapter_on_a_real_legacy_run(tmp_path):
    from iesresults.adapters.legacy_ws import export_legacy_workspace
    out = tmp_path / "legacy_real"
    export_legacy_workspace(os.environ["IES134_WS"], out, demo_dir=ies134.default_legacy_dir())
    rep = validate_package(out)
    assert rep.ok, rep.errors
    pkg = read_package(out)
    assert {r["element_id"] for r in pkg.topology("devices") if r["kind"] == "WT"} == {f"WT{k}" for k in range(1, 6)}
    assert len(pkg.rows("results_branches", quantity="v")) == 103


@pytest.mark.skipif(not SYNTH.is_file(), reason="cases/benchmarks/ not present (removable for a public release)")
def test_s6_benchmark_state_and_refusals(tmp_path):
    from iesresults.adapters.s6bench import benchmark_profile, case_from_benchmark
    case, notes = case_from_benchmark(SYNTH)
    res = solve_system(case, benchmark_profile(case))
    assert res.converged
    out = tmp_path / "synth"
    A.export_result(res, out, label=notes["case_id"])
    rep = validate_package(out)
    assert rep.ok, rep.errors
    pkg = read_package(out)
    assert len(pkg.topology("nodes")) == 16 and len(pkg.rows("results_nodes", quantity="Ts")) == 16
    gs = REPO / "cases" / "benchmarks" / "wgu101" / "wgu101_gs1.json"
    if gs.is_file():
        with pytest.raises(NotImplementedError, match="gas"):
            case_from_benchmark(gs)


def test_an_unmapped_long_rows_quantity_fails_loudly(monkeypatch, tmp_path):
    from iescore import results as R
    from iescore.jsoncase import load_json
    res = solve_system(load_json(TOY), "corrected")
    orig = R.long_rows
    monkeypatch.setattr(R, "long_rows", lambda r: orig(r) + [("heat", 1, "H1", "new_quantity", "MW", 1.0, "derived")])
    with pytest.raises(A.AdapterError, match="no mapping"):
        A.export_result(res, tmp_path / "x")
    assert list(tmp_path.iterdir()) == []                 # neither a package nor its private partial directory
