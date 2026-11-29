"""Shared helpers of the ref-v1 tests (imported by module name; not a conftest so that the root run's
`from conftest import` routing is not involved)."""
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENG = HERE.parent
ROOT = ENG.parents[2]
FIXTURES = HERE / "fixtures"
LEGACY = ROOT / "legacy" / "demo_mef"


def octave_status():
    """(ready, reason) for the Octave tests."""
    if os.environ.get("IES134_SKIP_OCTAVE_TESTS") == "1":
        return False, "IES134_SKIP_OCTAVE_TESTS=1"
    from ies134 import refv1
    try:
        refv1.find_octave()
        refv1.matpower()
        refv1.demo_dir()
    except refv1.RefV1Error as e:
        return False, str(e).splitlines()[0][:200]
    return True, ""


def fixture(fid):
    """Rows dict of tests/fixtures/rows_<fid>.json (None when the fixtures were removed)."""
    p = FIXTURES / f"rows_{fid}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def fixtures_present():
    return FIXTURES.is_dir() and any(FIXTURES.glob("rows_*.json"))
