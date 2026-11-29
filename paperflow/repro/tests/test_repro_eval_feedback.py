"""WP5: feedback.json between repair rounds holds leaf ids, norms and thresholds only: a grep of the written file finds
no sealed value, no trusted root component and no seed, and no R / L3 / F5 / IES134 / hidden-case data.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "fixtures" / "eval"))

import toy_pack as T  # noqa: E402

from paperflow.repro.eval import feedback as FB  # noqa: E402
from paperflow.repro.eval import published as PB  # noqa: E402
from paperflow.repro.eval import rules as RU  # noqa: E402

C = RU.check
CASE = json.loads((HERE / "fixtures" / "schema" / "case.good.json").read_text(encoding="utf-8"))
SEEDS = (HERE / "fixtures" / "eval" / "toy" / "seeds.json").read_bytes()
SEALED = json.loads((HERE / "fixtures" / "eval" / "toy" / "sealed" / "toy2026" / "expected.json").read_text())


def _secrets():
    ref = T.reference(CASE, "tocnr1")["state"]
    roots = [v for v in ref.electric.values["Vm"]] + [v for v in ref.electric.values["Va"]]
    return FB.Secrets(sealed_values=[r["value"] for r in SEALED["results"]],
                      sealed_tokens=PB.sealed_tokens(SEALED["results"]), root_values=roots, seeds=[SEEDS]), roots


def planted_checks(roots):
    return [
        C("S3", "S", "FAIL", label="FABRICATION_LITERAL", detail={"findings": [{"literal": "184.20"}]}),
        C("F2", "F", "FAIL", entry="e1-tocnr1", state="toy_state", value=7.98, threshold=1.0,
          label="REPLAY_DEVIATION", detail={"failing": [{"k": 4}], "params": {"theta": 0.333}}),
        C("T.electric_MVA", "T", "FAIL", entry="e1-tocnr1", state="toy_state", value=184.20, threshold=1e-8,
          label="RESIDUAL"),                                         # a norm that equals a sealed value: scrubbed
        C("AGREE", "AGREE", "FAIL", entry="e1-tocnr1", state="toy_state", value=roots[2], threshold=1.0,
          label="DISAGREES", detail={"worst": {"name": "electric.Vm[3]", "deviation": roots[2]}}),
        C("M1", "M", "FAIL", entry="e1-tocnr1", state="toy_state", value=1.0321, threshold=1.0, label="NOT_GENERAL",
          detail={"draw": {"value": 1.0321}, "seed": SEEDS.hex()}),
        C("R:toy-slack", "R", "FAIL", value=184.21, threshold=0.005, label="blind"),
        C("L3", "L", "FAIL", label="ASSUMPTION_SENSITIVE", detail={"flips": ["R:toy-slack"]}),
        C("F5:C1", "F", "FAIL", value="NEGATIVE", label="NEGATIVE"),
        C("F4", "F", "REPORT", entry="e1-tocnr1", binding=False, value=2.55),
        C("T.electric_MVA", "T", "PASS", entry="ies134.abc1.e1", state="abc1", value=1e-9, threshold=1e-8),
        C("X1", "X", "PASS", entry="e1-tocnr1", state="toy_state", value=0, threshold=0),
    ]


def test_feedback_has_no_sealed_bytes_roots_or_seeds(tmp_path):
    sec, roots = _secrets()
    data = FB.write_feedback(tmp_path / "feedback.json", planted_checks(roots), round=1, secrets=sec)
    text = (tmp_path / "feedback.json").read_text(encoding="utf-8")
    assert data.decode() == text
    for tok in sec.sealed_tokens + ["184.2", "184.21", "0.8099"]:
        assert tok not in text, tok
    from paperflow.repro.kit.rules import significant_digits
    for r in roots:
        if significant_digits(repr(float(r))) >= 6:
            assert repr(float(r)) not in text and f"{float(r):.10g}" not in text
    assert SEEDS.hex() not in text and "eval-fixture-seed" not in text and "1.0321" not in text
    doc = json.loads(text)
    ids = [l["id"] for l in doc["leaves"]]
    assert "R:toy-slack" not in ids and "L3" not in ids and "F5:C1" not in ids and "F4" not in ids
    assert not any((l.get("entry") or "").startswith("ies134") for l in doc["leaves"])
    s3 = [l for l in doc["leaves"] if l["id"] == "S3"][0]
    assert s3["label"] == "LITERAL_REJECTED"
    m1 = [l for l in doc["leaves"] if l["id"] == "M1"][0]
    assert set(m1) == {"id", "tier", "status", "binding", "label"}
    f2 = [l for l in doc["leaves"] if l["id"] == "F2"][0]
    assert f2["value"] == 7.98 and f2["threshold"] == 1.0
    t = [l for l in doc["leaves"] if l["id"] == "T.electric_MVA"][0]
    assert t["value"] is None and t["threshold"] == 1e-8
    assert all("detail" not in l for l in doc["leaves"]) and doc["binding_failures"] >= 3


def test_feedback_refuses_to_serialize_a_leak():
    sec, _ = _secrets()
    leak = [C("X1", "X", "FAIL", entry="e1", value=0, threshold=0, label="184.2032")]
    with pytest.raises(ValueError):
        FB.build_feedback(leak, round=1, secrets=FB.Secrets(sealed_tokens=["184.2032"]))
    assert FB.scrub_problems("seed " + SEEDS.hex(), sec) == ["a seed"]


def test_feedback_keeps_only_the_allowed_original_entries():
    sec, roots = _secrets()
    cs = planted_checks(roots) + [C("X1", "X", "FAIL", entry="i1-tocnr1", state="abc1", value=3, threshold=0,
                                    label="CRASH")]
    doc = FB.build_feedback(cs, round=2, secrets=sec, entries=["e1-tocnr1"])
    assert {l.get("entry") for l in doc["leaves"]} <= {None, "e1-tocnr1"}
    assert doc["round"] == 2


def test_scrub_matches_root_and_seed_tokens_at_number_boundaries():
    """S9 harden round 2 (REPAIR-B open issue): a root token that is only a prefix of a longer number (100.123456
    inside 100.1234567) neither blocks the feedback nor counts as a leak; the exact token still fails closed, also with
    a sign, inside a label, or followed by an exponent."""
    sec = FB.Secrets(root_values=[100.123456])
    doc = FB.build_feedback([C("F2", "F", "FAIL", entry="e1", state="s", value=100.1234567, threshold=1.0,
                               label="REPLAY_DEVIATION")], round=1, secrets=sec)
    assert doc["leaves"][0]["value"] == 100.1234567                     # a different number: kept, no refusal
    for text in ('{"value": 100.1234567}', "1100.123456", "x 0.100123456", "100.1234560"):
        assert FB.scrub_problems(text, sec) == [], text
    for text in ('{"value": 100.123456}', "-100.123456", "[100.123456]", "100.123456e-05", "100.123456."):
        assert FB.scrub_problems(text, sec) == ["a root component"], text
    with pytest.raises(ValueError):                                     # an exact token in a label: fails closed
        FB.build_feedback([C("X1", "X", "FAIL", entry="e1", value=0, threshold=0, label="at 100.123456")], round=1,
                          secrets=sec)
    exact = FB.build_feedback([C("F2", "F", "FAIL", entry="e1", value=100.123456, threshold=1.0)], round=1,
                              secrets=sec)
    assert exact["leaves"][0]["value"] is None                          # an equal value is nulled, not refused
    # seeds: a decimal seed spelling inside a longer digit run, and a seed's hex inside a longer hex run, are not it
    seed = FB.Secrets(seeds=[b"12345678", b"\xab\xcd\xef\x01"])
    assert FB.scrub_problems('{"value": 0.123456789}', seed) == []
    assert FB.scrub_problems("9abcdef01", seed) == [] and FB.scrub_problems("abcdef01ff", seed) == []
    assert FB.scrub_problems('{"label": "12345678"}', seed) == ["a seed"]
    assert FB.scrub_problems("id abcdef01 end", seed) == ["a seed"]
    assert FB.bounded_in("1e240", "a1e240", hex_token=True) is False
    assert FB.bounded_in("1e240", "x1e240y", hex_token=True)
