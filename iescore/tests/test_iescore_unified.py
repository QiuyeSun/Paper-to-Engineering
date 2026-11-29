"""Optional unified heat solver (S6, RQ-A M3): the byte-identical vendored copy, lazy hash-verified registration,
unchanged defaults, guards, agreement with the decoupled solver, and the solver choice through SolveOptions,
the CLI and the sweep (recorded only when it is not the default)."""
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import iescore.solvers as optional
from iescore.thermal import (THERMAL_SOLVERS, ThermalNet, ThermalOptions, check_result, solve_thermal,
                             unregister_solver)
from iescore_s6_nets import REPO, grid, ring
from iescore_testkit import EXAMPLES, PKG, needs_legacy
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)

PINNED = "ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3"
VENDORED = PKG / "iescore" / "solvers" / "rqa_m3_unified.py"
FROZEN = REPO / "methods" / "rqa_m3" / "unified_newton.py"


@pytest.fixture(autouse=True)
def _fresh_registry():
    """Every test starts and ends with only the reference solver registered."""
    unregister_solver("unified")
    yield
    unregister_solver("unified")


def test_vendored_copy_is_byte_identical_to_the_frozen_m3():
    data = VENDORED.read_bytes()
    assert hashlib.sha256(data).hexdigest() == PINNED == optional.OPTIONAL["unified"]["sha256"]
    if not FROZEN.is_file():
        pytest.skip("methods/rqa_m3/unified_newton.py not in this tree (installed iescore)")
    assert FROZEN.read_bytes() == data
    readme = FROZEN.parent / "README.md"
    if readme.is_file():
        assert PINNED in readme.read_text(encoding="utf-8")


def test_importing_iescore_registers_only_the_reference_solver():
    code = ("import iescore, iescore.system, iescore.cli, iescore.jsoncase, iescore.jsoncase_v2, iescore.sweep, "
            "iescore.results, iescore.solvers, iescore.friction\n"
            "from iescore.thermal import THERMAL_SOLVERS\nfrom iescore.system import SolveOptions\n"
            "a = iescore.solvers.available()\n"
            "print(sorted(THERMAL_SOLVERS), SolveOptions().thermal_solver, a['unified']['sha256_ok'], a['unified']['registered'])")
    out = subprocess.run([sys.executable, "-c", code], cwd=str(PKG), capture_output=True, text=True, check=True,
                         env={**__import__("os").environ, "PYTHONPATH": str(PKG)})
    assert out.stdout.split() == ["['decoupled']", "decoupled", "True", "False"], out.stdout + out.stderr


def test_lazy_registration_by_name():
    assert "unified" not in THERMAL_SOLVERS
    r = solve_thermal(ring(load_return="mix"), solver="unified")
    s = THERMAL_SOLVERS["unified"]
    assert r.converged and r.solver == "unified" and isinstance(s, optional.GuardedSolver)
    assert s.sha256 == PINNED and s.provenance()["source"] == "iescore/solvers/rqa_m3_unified.py"
    with pytest.raises(KeyError, match="optional"):
        solve_thermal(ring(), solver="no-such-solver")


def test_a_modified_copy_is_refused_and_nothing_is_registered(tmp_path, monkeypatch):
    bad = tmp_path / "rqa_m3_unified.py"
    bad.write_bytes(VENDORED.read_bytes() + b"\n# edited\n")
    monkeypatch.setattr(optional, "_HERE", tmp_path)
    with pytest.raises(RuntimeError, match="refusing to run a modified copy"):
        solve_thermal(ring(), solver="unified")
    assert "unified" not in THERMAL_SOLVERS
    assert optional.available()["unified"]["sha256_ok"] is False


def test_guards_refuse_networks_m3_cannot_represent():
    with pytest.raises(ValueError, match="slack_mode"):
        solve_thermal(ring(slack_mode="mix"), solver="unified")
    # per-node temperatures are refused by ThermalNet itself (S6b work); the guard stays as a second line of defence
    # against a net whose fields were changed after construction
    with pytest.raises(ValueError, match=r"ThermalNet\.Ts_set must be a scalar"):
        ring(Ts_set=np.full(6, 120.0))
    for name, value in (("Ts_set", np.full(6, 120.0)), ("Ta", np.full(6, -5.0)), ("To", np.full(6, 70.0))):
        net = ring()
        setattr(net, name, value)
        with pytest.raises(ValueError, match=f"scalar {name}"):
            solve_thermal(net, solver="unified")
    s = optional.load("unified")                              # direct call with a Re-dependent law: refused
    with pytest.raises(ValueError, match="flow-dependent"):
        s.solve(ring(friction="colebrook", nu=2.94e-7), ThermalOptions())


RING_VARIANTS = [dict(load_return="mix"), dict(load_return="fixed", mass_factor=3.6 * 0.278),
                 dict(load_return="mix", phi=[0, 0, 1.2, -0.3, 0, 0.7]),
                 dict(load_return="mix", mode="cool", Ts_set=7.0, To=12.0, rho=1000.0, phi=[0, 0, 0.4, 0.3, 0, 0.2]),
                 dict(load_return="fixed", phi=[0, 0, 0.12, 0.09, 0, 0.07]),
                 dict(load_return="mix", friction="fixed_K", K_fixed=ring().K() * 1.7)]


@pytest.mark.parametrize("kw", RING_VARIANTS, ids=range(len(RING_VARIANTS)))
def test_unified_agrees_with_decoupled_on_rings(kw):
    net = ring(**kw)
    a, b = solve_thermal(net), solve_thermal(net, solver="unified")
    assert a.converged and b.converged, b.message
    assert np.max(np.abs(a.m - b.m)) <= 1e-9
    assert np.nanmax(np.abs(a.Ts - b.Ts)) <= 1e-9 and np.nanmax(np.abs(a.Tr - b.Tr)) <= 1e-9
    assert abs(a.slack_exact - b.slack_exact) <= 1e-9
    assert check_result(net, a, 1e-9, 1e-11, 1e-9)["ok"] and check_result(net, b, 1e-9, 1e-11, 1e-9)["ok"]


@pytest.mark.parametrize("n,seed", [(4, 0), (4, 3), (5, 1), (5, 4)])
def test_unified_agrees_with_decoupled_on_meshed_grids_with_two_sources(n, seed):
    net = grid(n, seed=seed, load_return="mix")
    a, b = solve_thermal(net), solve_thermal(net, solver="unified")
    assert a.converged and b.converged, b.message
    assert a.flags["reversed_pipes"] == b.flags["reversed_pipes"] and a.flags["reversed_pipes"]
    assert np.max(np.abs(a.m - b.m)) <= 1e-9
    assert np.nanmax(np.abs(a.Ts - b.Ts)) <= 1e-9 and np.nanmax(np.abs(a.Tr - b.Tr)) <= 1e-9
    assert abs(a.slack_exact - b.slack_exact) <= 1e-9


def _arrays(res):
    out = {}
    for car, r in (("heat", res.heat), ("cold", res.cold)):
        for k in ("m", "p", "Ts", "Tr", "q", "node_power"):
            out[f"{car}.{k}"] = getattr(r, k).copy()
        out[f"{car}.slack"] = np.array([r.slack_exact, r.slack_nodal])
    out["Vm"], out["gasP"] = res.electric.Vm.copy(), res.gas.P_gauge.copy()
    return out


@needs_legacy
def test_ies134_abc1_default_arrays_identical_with_and_without_loading_unified(raw):
    from iescore import ies134
    from iescore.system import solve_system
    case = ies134.build_case(raw=raw, abc=1)
    before = {p: _arrays(solve_system(case, p)) for p in ("legacy", "corrected")}
    solve_thermal(ring(), solver="unified")
    assert "unified" in THERMAL_SOLVERS
    for p in ("legacy", "corrected"):
        after = _arrays(solve_system(case, p))
        for k in before[p]:
            assert np.array_equal(before[p][k], after[k], equal_nan=True), (p, k)


@needs_legacy
@pytest.mark.parametrize("abc", [1, 2, 3, 4])
def test_ies134_unified_agrees_with_decoupled_in_both_profiles(raw, abc):
    from iescore import ies134
    from iescore.system import SolveOptions, solve_system
    case = ies134.build_case(raw=raw, abc=abc)
    for prof in ("legacy", "corrected"):
        a = solve_system(case, prof)
        b = solve_system(case, prof, SolveOptions(thermal_solver="unified"))
        assert a.converged and b.converged and b.heat.solver == b.cold.solver == "unified"
        for ra, rb in ((a.heat, b.heat), (a.cold, b.cold)):
            assert np.max(np.abs(ra.m - rb.m)) <= 1e-9
            assert np.nanmax(np.abs(ra.Ts - rb.Ts)) <= 1e-9 and np.nanmax(np.abs(ra.Tr - rb.Tr)) <= 1e-9
            assert abs(ra.slack_exact - rb.slack_exact) <= 1e-9
        assert np.max(np.abs(a.electric.Vm - b.electric.Vm)) <= 1e-12
        assert np.max(np.abs(a.gas.P_gauge - b.gas.P_gauge)) <= 1e-9
        assert a.identity == b.identity


def test_cli_records_a_non_default_solver_only(tmp_path):
    from iescore.cli import main
    toy = str(EXAMPLES / "toy_3carrier.json")
    assert main(["run", "--case", toy, "--profile", "corrected", "--out", str(tmp_path / "d")]) == 0
    assert main(["run", "--case", toy, "--profile", "corrected", "--thermal-solver", "unified",
                 "--out", str(tmp_path / "u")]) == 0
    d = json.loads((tmp_path / "d" / "summary.json").read_text(encoding="utf-8"))
    u = json.loads((tmp_path / "u" / "summary.json").read_text(encoding="utf-8"))
    assert "thermal_solver" not in d and "thermal_model" not in d
    assert u["thermal_solver"]["heat"] == u["thermal_solver"]["cold"] == "unified"
    assert u["thermal_solver"]["provenance"]["unified"]["sha256"] == PINNED
    assert abs(d["slacks"]["HS1"] - u["slacks"]["HS1"]) <= 1e-9
    assert d["case_identity"] == u["case_identity"]


@pytest.mark.parametrize("argv,func", [
    (["compare", "--ws", "legacy_ws.mat", "--thermal-solver", "unified"], "cmd_compare"),
    (["sweep", "--npz", "inputs_year.npz", "--out", "o", "--thermal-solver", "unified"], "cmd_sweep"),
    (["run", "--out", "o", "--thermal-solver", "unified"], "cmd_run")])
def test_cli_thermal_solver_flag_is_parsed_for_compare_sweep_and_run(argv, func):
    """argparse smoke test (no data needed): --thermal-solver reaches the command and the SolveOptions of compare / run;
    sweep hands it to run_sweep; the default stays 'decoupled'; an unknown solver is a usage error (exit 2)."""
    from iescore import cli
    a = cli.build_parser().parse_args(argv)
    assert a.thermal_solver == "unified" and a.func is getattr(cli, func)
    default = cli.build_parser().parse_args([x for x in argv if x not in ("--thermal-solver", "unified")])
    assert default.thermal_solver == "decoupled"
    if func != "cmd_sweep":
        assert cli.opts_from_args(a).thermal_solver == "unified" and cli.opts_from_args(default).thermal_solver == "decoupled"
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(argv[:-1] + ["no-such-solver"])
    assert exc.value.code == 2


def test_cli_sweep_hands_the_solver_to_run_sweep(monkeypatch):
    from iescore import cli, sweep
    seen = {}

    def fake(npz, out, **kw):
        seen.update(kw, npz=npz, out=out)
        return {"n": 0, "n_converged": 0, "n_failed": 0, "workers": 1, "wall_total_s": 0.0, "wall_solve_s": 0.0,
                "thermal_fallback_census": {}}
    monkeypatch.setattr(sweep, "run_sweep", fake)
    assert cli.main(["sweep", "--npz", "x.npz", "--out", "o", "--thermal-solver", "unified"]) == 0
    assert seen["thermal_solver"] == "unified" and seen["npz"] == "x.npz"


def test_cli_info_lists_the_optional_solver_without_loading_it(capsys):
    from iescore.cli import main
    assert main(["info"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["heat_solvers"] == ["decoupled"]
    assert info["optional_heat_solvers"]["unified"]["sha256_ok"] is True
    assert "unified" not in THERMAL_SOLVERS


@pytest.fixture
def tiny_npz(raw, tmp_path):
    from iescore import ies134
    rows = [ies134.abc_inputs(raw, k) for k in (1, 2, 3, 4)]
    summer = ies134.abc_inputs(raw, 1)
    summer["H"] = np.zeros_like(summer["H"])
    summer["H"][6] = 0.3
    rows.append(summer)
    D = {"ts": np.array([f"2099-01-02 00:{15 * i:02d}" for i in range(len(rows))])}
    for k in ("P", "H", "G", "C"):
        D[k] = np.array([r[k] for r in rows])
    for v in ("25", "26"):
        D["WT" + v] = np.array([r["WT"] for r in rows])
        D["PV" + v] = np.array([r["PV"] for r in rows])
    p = tmp_path / "tiny_inputs.npz"
    np.savez(p, **D)
    return p


@needs_legacy
@pytest.mark.parametrize("workers", [1, 2])
def test_sweep_with_the_unified_solver_in_spawned_workers(tiny_npz, tmp_path, workers):
    from iescore.sweep import run_sweep
    ref = run_sweep(tiny_npz, tmp_path / "ref", profile="corrected", workers=1)
    s = run_sweep(tiny_npz, tmp_path / f"u{workers}", profile="corrected", workers=workers, chunksize=1,
                  thermal_solver="unified")
    assert ref["n_converged"] == s["n_converged"] == 5
    assert s["thermal_solver"] == {"name": "unified", "sha256": PINNED, "origin": optional.OPTIONAL["unified"]["origin"]}
    assert "thermal_solver" not in json.loads((tmp_path / "ref" / "summary.json").read_text(encoding="utf-8"))

    def rows(d):
        with open(d / "records.csv", newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    a, b = rows(tmp_path / "ref"), rows(tmp_path / f"u{workers}")
    assert "thermal_solver" not in a[0] and all(r["thermal_solver"] == "unified" for r in b)
    for ra, rb in zip(a, b):
        assert abs(float(ra["HS1"]) - float(rb["HS1"])) <= 1e-9 and rb["h_conform"] == "True"
