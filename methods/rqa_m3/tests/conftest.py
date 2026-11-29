"""Skip guards for the RQ-A M3 tests.  test_unified.py stays byte-identical to the frozen candidate of rqa_20261026b
(sha256 in methods/rqa_m3/README.md), so the guards for trees without the legacy Demo or the IES-134 DEV networks
(public release, RELEASE_LICENSING.yaml) live here."""
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def pytest_collection_modifyitems(config, items):
    for item in items:
        if Path(str(item.fspath)).resolve().parent != HERE:
            continue
        name = getattr(item, "originalname", item.name)
        if name == "test_demo_abc1_agrees_with_M2" and not (REPO / "legacy" / "demo_mef").is_dir():
            item.add_marker(pytest.mark.skip(reason="legacy Demo not in this tree (public release)"))
        if name == "test_dev_flow_transition_regressions" and not (HERE / "dev_networks.json").is_file():
            item.add_marker(pytest.mark.skip(reason="IES-134 DEV input networks not in this tree (public release)"))
