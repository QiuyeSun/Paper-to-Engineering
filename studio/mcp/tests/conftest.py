"""Test setup for studio/mcp: import the package as studio.mcp (repository root on sys.path), never as `mcp`
(the official SDK owns that name), write no bytecode, skip everything when the data root is missing."""
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
_PKG = Path(__file__).resolve().parents[1]
_REPO = _PKG.parents[1]
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() not in (_PKG, _PKG.parent)]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from studio.mcp import paths  # noqa: E402

REQUIRED = ["solver/library/methods.jsonl", "kit/ies134/case_ies134_abc1.json", "kit/ies134/iescore/__init__.py"]


def pytest_collection_modifyitems(config, items):
    root = paths.data_root()
    missing = [r for r in REQUIRED if not (root / r).is_file()]
    if missing:
        skip = pytest.mark.skip(reason=f"data root {root} lacks {missing}")
        for it in items:
            it.add_marker(skip)


def assert_envelope(e, status=None):
    for k in ("contract", "tool", "status", "message_zh", "result", "units", "provenance", "evidence",
              "applicability", "verification"):
        assert k in e, k
    assert e["contract"] == "p2e-domain-contract/1"
    assert e["status"] in ("ok", "warning", "refused", "error")
    assert e["applicability"]["status"] in ("适用", "有条件适用", "不适用", "未判定")
    assert "contract_self_check" in e["verification"]
    for s in e["provenance"]["sources"]:
        assert not s["path"].startswith("/"), s       # no absolute local path leaves the server
    if status:
        assert e["status"] == status, (e["status"], e["message_zh"])
    return e
