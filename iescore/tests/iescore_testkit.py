"""Shared test setup for iescore (imported by the test modules; deliberately NOT a conftest.py).

A conftest.py here would be imported by pytest as the module ``conftest`` and shadow the conftest of other
test directories when the whole repository runs from its root (methods/vsi2019/tests does
``from conftest import ...``).  Test modules therefore import fixtures and helpers from this uniquely named
module: ``from iescore_testkit import raw, needs_legacy, ...``.

* Small dense/sparse systems only: a multi-threaded BLAS adds overhead (and contention on busy hosts).
* The package directory is put on sys.path, so the tests also run from the repository root
  (``python -m pytest -q`` with the root configuration) without ``pip install``.
* Fixtures: ``raw`` (the legacy Demo data; skips if legacy/demo_mef is not distributed), ``reference`` (the
  in-repo legacy reference cases/reference/iescore_legacy_abc1-4.json), ``year_npz`` ($IESCORE_NPZ, the
  2019 year-long inputs; only on hosts that have the data).
"""
import json
import os
import sys
from pathlib import Path

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

import pytest  # noqa: E402

REFERENCE = REPO / "cases" / "reference" / "iescore_legacy_abc1-4.json"
EXAMPLES = PKG / "iescore" / "examples"


def legacy_available() -> bool:
    from iescore import ies134
    return ies134.legacy_available()


needs_legacy = pytest.mark.skipif(not legacy_available(), reason="legacy Demo files (legacy/demo_mef) not available")


@pytest.fixture(scope="session")
def raw():
    if not legacy_available():
        pytest.skip("legacy Demo files (legacy/demo_mef) not available")
    from iescore import ies134
    return ies134.load_legacy()


@pytest.fixture(scope="session")
def reference():
    if not REFERENCE.exists():
        pytest.skip("cases/reference/iescore_legacy_abc1-4.json not available")
    return json.loads(REFERENCE.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def year_npz():
    p = os.environ.get("IESCORE_NPZ")
    if not p or not Path(p).exists():
        pytest.skip("IESCORE_NPZ (inputs_year.npz) not set; the year-long data are not distributed")
    return p


@pytest.fixture(scope="session")
def evaluator():
    from iescore import evaladapter
    try:
        return evaladapter.find_evaluator()
    except ImportError:
        pytest.skip("ies134eval not available")
