"""``python -m iesresults`` and ``python -m ies134 results``: exit codes, one-line refusals, stdlib-only validate."""
import json
import subprocess
import sys

from iesresults_testkit import REPO, mini_package, rewrite

from iesresults import validate_package
from iesresults.cli import main

TOY = REPO / "iescore" / "iescore" / "examples" / "toy_3carrier.json"
GAS_BENCH = REPO / "cases" / "benchmarks" / "wgu101" / "wgu101_gs1.json"


def test_validate_and_info_exit_codes(tmp_path, capsys):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    assert main(["validate", str(pkg), "--json", str(tmp_path / "rep.json")]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("VALID")
    assert json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))["valid"] is True
    assert main(["info", str(pkg), "--quantities"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["time"]["n_steps"] == 2 and "electric:Vm [p.u.]" in info["quantities"]["results_nodes"]
    rewrite(pkg, "results_nodes.csv", lambda rows: rows[:2] + [rows[1]] + rows[2:])
    assert main(["validate", str(pkg)]) == 1
    assert "INVALID" in capsys.readouterr().out
    assert main(["to-xlsx", str(tmp_path / "missing")]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "refused" in err[0]


def test_validate_runs_without_numpy_or_iescore(tmp_path):
    """validate / info import the standard library only (the locked server envs and a bare Python can check packages)."""
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    code = ("import sys, builtins\n"
            "real = builtins.__import__\n"
            "def guard(name, *a, **k):\n"
            "    if name.split('.')[0] in ('numpy', 'scipy', 'iescore', 'pandas'):\n"
            "        raise ImportError('blocked ' + name)\n"
            "    return real(name, *a, **k)\n"
            "builtins.__import__ = guard\n"
            f"sys.path.insert(0, {str(REPO)!r})\n"
            "from iesresults.cli import main\n"
            f"sys.exit(main(['validate', {str(pkg)!r}]))\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_export_a_json_case_and_refuse_an_unsupported_benchmark(tmp_path, capsys):
    out = tmp_path / "toy"
    assert main(["export", "--case", str(TOY), "--profile", "corrected", "--out", str(out), "--xlsx"]) == 0
    assert validate_package(out).ok and (out / "results.xlsx").is_file()
    assert main(["export", "--case", str(TOY), "--profile", "corrected", "--out", str(out)]) == 2   # not empty
    assert "not empty" in capsys.readouterr().err
    assert main(["export", "--case", str(TOY), "--profile", "corrected", "--out", str(out), "--overwrite"]) == 0
    if GAS_BENCH.is_file():
        assert main(["export", "--benchmark", str(GAS_BENCH), "--out", str(tmp_path / "gs1")]) == 2
        err = capsys.readouterr().err.strip().splitlines()
        assert len(err) == 1 and "NotImplementedError" in err[0]
        assert not (tmp_path / "gs1").exists()


def test_ies134_delegates_results(tmp_path, capsys):
    from ies134 import cli
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    assert cli.DELEGATES["results"][0] == "iesresults.cli"
    assert cli.main(["results", "validate", str(pkg)]) == 0
    assert "VALID" in capsys.readouterr().out
    assert cli.main(["results", "--version"]) == 0                   # argparse exit inside the delegate -> code 0
    assert "iesresults" in capsys.readouterr().out
