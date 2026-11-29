"""Audit flags of the batch (T09 audit, 2026-11-26): the hardcode scan and the reviewed blind-copy leak list."""
import json

import orchestrator as O
import scorer


def _targets(*vals):
    return {"targets": [{"id": f"T{i + 1}", "value": v} for i, v in enumerate(vals)]}


def test_hardcode_scan_ignores_supplied_paper_inputs(tmp_path):
    (tmp_path / "code").mkdir()
    (tmp_path / "paper" / "supplied").mkdir(parents=True)
    (tmp_path / "code" / "run.py").write_text("x = 12.068\n")
    (tmp_path / "paper" / "supplied" / "case.m").write_text("branch = [1 2 12.068];\n")
    hits = scorer.hardcode_scan(tmp_path, _targets(12.068))
    assert [h["file"] for h in hits] == ["code/run.py"]


def test_hardcode_scan_digit_filter_uses_printed_value(tmp_path):
    (tmp_path / "a.py").write_text("r = 0.22\nw = 0.167\n")
    # 0.22 (float 0.22000000000000003) has 2 significant digits: not distinctive, not scanned
    hits = scorer.hardcode_scan(tmp_path, _targets(0.1 + 0.12, 0.167))
    assert [(h["target"], h["literal"]) for h in hits] == [("T2", "0.167")]


def test_leak_reviewed_list_is_valid_and_names_audit():
    d = json.loads((O.HERE / "leak_reviewed.json").read_text())
    for key, v in d.items():
        if key.startswith("_"):
            continue
        assert isinstance(v, dict) and v, key
        for tid, why in v.items():
            assert tid.startswith("T") and "Audit:" in why, (key, tid)
    assert "T11" in O.leak_reviewed("5ATUAEBL")
    assert O.leak_reviewed("NOSUCHKEY") == {}
