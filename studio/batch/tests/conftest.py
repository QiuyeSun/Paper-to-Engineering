"""Test setup for studio/batch: batch modules importable by name, studio.mcp importable from the repository root
(never as the SDK's `mcp`), no bytecode written, everything skipped when the IES134 kit of the data root is missing."""
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
BATCH = Path(__file__).resolve().parents[1]
REPO = BATCH.parents[1]
for p in (str(REPO), str(BATCH)):
    if p not in sys.path:
        sys.path.insert(0, p)

from studio.mcp import paths  # noqa: E402

KIT = paths.kit_dir()
REQUIRED = ["case_ies134_abc1.json", "reference/results.csv"]


def pytest_collection_modifyitems(config, items):
    missing = [r for r in REQUIRED if not (KIT / r).is_file()]
    if missing:
        skip = pytest.mark.skip(reason=f"IES134 kit {KIT} lacks {missing}")
        for it in items:
            it.add_marker(skip)
