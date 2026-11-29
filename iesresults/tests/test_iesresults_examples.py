"""The example figures read only a package directory and fail loudly (exit 3) when a quantity is missing."""
import subprocess
import sys

import pytest

from iesresults_testkit import REPO, mini_package

pytest.importorskip("matplotlib", reason="matplotlib not installed: the example figures are skipped")

EX = REPO / "iesresults" / "examples"
TOY = REPO / "iescore" / "iescore" / "examples" / "toy_3carrier.json"


def _run(script, *args):
    return subprocess.run([sys.executable, str(EX / script), *map(str, args)], capture_output=True, text=True, timeout=300)


@pytest.fixture(scope="module")
def toy_package(tmp_path_factory):
    from iesresults.adapters.iescore_result import export_result
    from iescore.jsoncase import load_json
    from iescore.system import solve_system
    out = tmp_path_factory.mktemp("ex") / "toy"
    export_result(solve_system(load_json(TOY), "corrected"), out)
    return out


@pytest.mark.parametrize("script,args", [("plot_bus_voltage.py", ()), ("plot_heat_temperatures.py", ()),
                                         ("plot_heat_temperatures.py", ("--carrier", "cold")),
                                         ("plot_convergence.py", ())])
def test_example_figures_from_a_package(toy_package, tmp_path, script, args):
    fig = tmp_path / "fig.png"
    r = _run(script, toy_package, "--out", fig, *args)
    assert r.returncode == 0, r.stderr
    assert fig.is_file() and fig.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert not any(p.suffix == ".png" for p in toy_package.rglob("*"))          # the package is not changed


def test_convergence_curve_over_a_series(tmp_path):
    pkg = tmp_path / "series"
    mini_package(pkg, steps=3)
    r = _run("plot_convergence.py", pkg, "--out", tmp_path / "c.png")
    assert r.returncode == 0, r.stderr


def test_examples_fail_loudly_on_a_missing_quantity(tmp_path):
    pkg = tmp_path / "mini"
    mini_package(pkg)                                   # has Vm but no Va, heat Ts but no Tr
    for script in ("plot_bus_voltage.py", "plot_heat_temperatures.py"):
        r = _run(script, pkg, "--out", tmp_path / "x.png")
        assert r.returncode == 3, (script, r.stdout, r.stderr)
        assert "MISSING QUANTITY" in r.stderr and not (tmp_path / "x.png").exists()


def test_residual_versus_iteration_from_the_history_table(toy_package, tmp_path):
    from iesresults.adapters.iescore_result import export_result
    from iesresults.history import solve_with_history
    from iescore.jsoncase import load_json
    from iescore.system import solve_system
    r = _run("plot_convergence.py", toy_package, "--history", "--out", tmp_path / "none.png")
    assert r.returncode == 3 and "export with --history" in r.stderr                 # no history captured
    res, rows, info = solve_with_history(solve_system, load_json(TOY), "corrected")
    pkg = tmp_path / "toy_hist"
    export_result(res, pkg, history_rows=rows, history_info=info)
    r = _run("plot_convergence.py", pkg, "--history", "--out", tmp_path / "h.png")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "h.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
