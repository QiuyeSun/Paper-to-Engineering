"""Server smoke test: run-legacy abc=1 reproduces R1 to 1e-9, then evaluate and report run on it."""
import csv
import json
import subprocess
import sys

import pytest

from ies134 import keynumbers

pytestmark = pytest.mark.octave


def cli(*args, timeout=1200):
    return subprocess.run([sys.executable, "-m", "ies134", *args], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


@pytest.fixture(scope="module")
def run_dir(octave_ready, tmp_path_factory):
    d = tmp_path_factory.mktemp("ies134") / "abc1"
    p = cli("run-legacy", "--abc", "1", "--out", str(d))
    assert p.returncode == 0, p.stdout + p.stderr
    return d


def test_run_record(run_dir):
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert rec["status"] == "ok" and rec["exit_code"] == 0
    assert rec["case"]["label"] == "LEGACY"
    for side in ("source", "scratch_copy"):
        assert rec["legacy_files"][side]["all_match"]
        assert len(rec["legacy_files"][side]["sha256"]) == 11
    assert len(rec["legacy_files"]["runner"]["sha256"]) == 64
    assert rec["timing"]["process_wall_s"] > 0 and rec["timing"]["legacy_wall_s"] > 0
    assert rec["environment"]["octave_version"].startswith("GNU Octave")
    assert not (run_dir / "tmp").exists()


def test_reproduces_R1_key_numbers(run_dir, case):
    run = keynumbers.load(run_dir / "key_numbers.json")
    ref = keynumbers.load(case.reference_json)
    res = keynumbers.compare(run, ref, rtol=1e-9)
    assert res["pass"], res["failures"]
    s, d = run["scalars"], run["derived"]
    assert (s["Iter_C"], s["Iter_H"], s["Iter_G"]) == (18, 19, 23)
    assert d["runpf_success"] == 1 and d["runpf_iterations"] == 3
    assert abs(d["V_min"] - 0.97625) < 5e-5 and abs(d["gas_P_kPa_min"] - 275.616) < 5e-4


def test_evaluate(run_dir):
    p = cli("evaluate", "--run", str(run_dir))
    assert p.returncode == 0, p.stdout + p.stderr
    rows = list(csv.DictReader((run_dir / "eval" / "residual_summary.csv").open(newline="", encoding="utf-8")))
    e1 = next(r for r in rows if r["check"].startswith("E1 "))
    assert float(e1["max_abs"]) < 1e-6          # R1: 3.5e-9 MW


def test_report(run_dir):
    p = cli("report", "--run", str(run_dir))
    assert p.returncode == 0, p.stdout + p.stderr
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert rec["steps"]["report"]["status"] == "ok"
    assert (run_dir / "summary.md").exists()


def test_timeout_kills_octave(octave_ready, tmp_path):
    p = cli("run-legacy", "--abc", "1", "--out", str(tmp_path / "t"), "--timeout", "2")
    assert p.returncode == 124, p.stdout + p.stderr
    rec = json.loads((tmp_path / "t" / "run.json").read_text(encoding="utf-8"))
    assert rec["status"] == "timeout"
