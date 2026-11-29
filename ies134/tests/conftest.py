"""pytest setup: make the repo importable and expose Octave availability.

Run from the repo root (ai4r-ies134/):  python -m pytest ies134/tests -q
Octave-dependent tests are marked `octave` and skipped when Octave/MATPOWER are missing or when
IES134_SKIP_OCTAVE_TESTS=1.
"""
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def pytest_configure(config):
    config.addinivalue_line("markers", "octave: needs GNU Octave + MATPOWER (server test)")


@pytest.fixture(scope="session")
def case():
    from ies134.config import load_case
    return load_case()


@pytest.fixture(scope="session")
def octave_ready(case):
    from ies134 import envinfo
    if os.environ.get("IES134_SKIP_OCTAVE_TESTS") == "1":
        pytest.skip("IES134_SKIP_OCTAVE_TESTS=1")
    if not envinfo.find_octave(case.octave_exe):
        pytest.skip(f"{case.octave_exe} not on PATH")
    root, _ = envinfo.matpower_root(case.matpower_root)
    if not root or not (root / "lib" / "runpf.m").exists():
        pytest.skip("MATPOWER sources not found")
    if case.demo_dir is None:
        pytest.skip("legacy demo dir not found (set IES134_DEMO_DIR)")
    return True
