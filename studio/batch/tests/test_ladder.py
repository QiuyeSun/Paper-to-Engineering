"""The result round after a re-score: the earliest passing round (the ladder stops at the first pass)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ladder import pick_best  # noqa: E402


def _r(tag, verdict, score):
    return {"tag": tag, "tier": tag[0]}, {"verdict": verdict, "score": score, "n_ok": 1, "n_targets": 2}


def test_earliest_pass_wins_over_higher_later_score():
    assert pick_best([_r("A1", "reproduced", 0.71), _r("C1", "reproduced", 0.83)])["tag"] == "A1"


def test_no_pass_takes_highest_score_earliest_on_ties():
    assert pick_best([_r("A1", "partial", 0.4), _r("B1", "partial", 0.6), _r("C1", "partial", 0.6)])["tag"] == "B1"


def test_empty():
    assert pick_best([]) is None
