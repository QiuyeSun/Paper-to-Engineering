import subprocess
import sys

import pytest

from ies134.doctor import run_checks

PY_SIDE = ("python >= 3.9", "python: numpy", "python: scipy", "python: yaml", "case file", "octave runner",
           "output dir writable", "TMPDIR writable")


def test_doctor_python_side(case, tmp_path):
    C = run_checks(case, quick=True, out_root=tmp_path)
    rows = {r["check"]: r for r in C.rows}
    for name in PY_SIDE:
        assert rows[name]["status"] == "OK", rows[name]
    if case.demo_dir is not None:
        assert rows["legacy files sha256 (11 registered)"]["status"] == "OK"


@pytest.mark.octave
def test_doctor_full(case, octave_ready, tmp_path):
    C = run_checks(case, quick=False, out_root=tmp_path)
    assert not C.failed, C.failed
    names = [r["check"] for r in C.rows]
    assert "octave runs MATPOWER runpf(case9)" in names


@pytest.mark.octave
def test_doctor_cli_exit_code(octave_ready, tmp_path):
    js = tmp_path / "doctor.json"
    p = subprocess.run([sys.executable, "-m", "ies134", "doctor", "--json", str(js), "--out-root", str(tmp_path)],
                       capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
    assert p.returncode == 0, p.stdout + p.stderr
    assert js.exists()
