"""pytest setup for the ref-v1 tests (adapters/octave/ref_v1/tests).

Static, driver, gate and census tests run anywhere (Python + numpy/scipy/pyyaml). Tests marked `octave` need GNU
Octave >= 7, MATPOWER (pip package `matpower` or $MATPOWER_ROOT) and the legacy Demo data (legacy/demo_mef or
$IES134_DEMO_DIR); they skip with the reason when any of these is missing, or when IES134_SKIP_OCTAVE_TESTS=1.
Fixture-row tests also skip when tests/fixtures/ was removed (licence boundary, see fixtures/README.txt).
"""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
for p in (HERE, ROOT, ROOT / "scan", ROOT / "evaluator", ROOT / "cases"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def pytest_configure(config):
    config.addinivalue_line("markers", "octave: needs GNU Octave + MATPOWER (server test)")


@pytest.fixture(autouse=True)
def _no_inherited_slot_token(monkeypatch):
    """Test isolation: a suite started inside a slot-holding job (scan/ref_slot.sh, jobrun.sh, a parent driver)
    inherits AI4R_SLOT_HELD (and AI4R_SLOT_LEVEL); the slot tests would then see a token they did not create. Tests
    that need one set it."""
    monkeypatch.delenv("AI4R_SLOT_HELD", raising=False)
    monkeypatch.delenv("AI4R_SLOT_LEVEL", raising=False)
