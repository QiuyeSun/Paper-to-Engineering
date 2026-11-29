"""Tests for ies134.papertarget (canonical CASE-PAPER-5.1 targets and the one scoring rule)."""
import csv
from pathlib import Path

import pytest

from ies134 import papertarget as pt

DESIGN = Path(__file__).resolve().parents[3] / "design_claude_2026-10-25"
R1 = DESIGN / "experiments/R1_abc1_octave/legacy_ws.mat"
P2 = DESIGN / "experiments/outputs/derived_probes/P2_QCWT_E108cfg/legacy_ws.mat"
CMP = DESIGN / "experiments/outputs/comparison"


@pytest.mark.parametrize("x,v,d,exp", [
    (1.14460, 1.145, 3, "="),        # P2 loss: needs rounding
    (5.70099, 5.701, 3, "="),        # P2 CCHP Q absorbed: needs rounding
    (19.50653, 19.506, 3, "=t"),     # HS1: truncation only (rounds to 19.507)
    (1.48516, 1.48, 2, "=t"),        # V04 loss Q: truncation only
    (14.17727, 14.178, 3, "~"),      # R1 CCHP P: 0.73 unit (O-09)
    (1.14386, 1.145, 3, "x"),        # R1 loss: 1.14 unit (O-09)
    (8.52762, 8.9276, 4, "x"),       # DS_P as printed
    (8.52762, 8.5276, 4, "="),       # DS_P inferred misprint
    (1.0, 1.0, 1, "="),
    (1.2345, 1.234, 3, "="),         # exact half-unit tie counts as rounding match
    (1.2355, 1.234, 3, "x"),         # 1.5 units
    (-5.7019, -5.701, 3, "=t"),      # truncation is toward zero
    (None, 1.0, 1, "na"),
])
def test_classify(x, v, d, exp):
    assert pt.classify(x, v, d) == exp


def test_table_shape():
    assert len(pt.TARGETS) == 32
    assert len({t["id"] for t in pt.TARGETS}) == 32 and len(pt.TARGET_BY_KEY) == 32
    assert {t["page"] for t in pt.TARGETS} == {9, 10}
    assert sum(t["scoreable"] for t in pt.TARGETS) == 31
    assert sum(t["scoreable"] and t["kind"] == "result" for t in pt.TARGETS) == 21
    assert sum(t["kind"] == "setpoint_bound" for t in pt.TARGETS) == 5
    assert sum(t["kind"] == "input_sum" for t in pt.TARGETS) == 5
    assert len(pt.INPUT_ECHOES) == 38
    for t in pt.TARGETS:  # printed string carries exactly `decimals` digits after the point
        s = t["printed"].replace(" ", "").rstrip("%")
        assert (len(s.split(".")[1]) if "." in s else 0) == t["decimals"], t["key"]
        assert float(s) == t["value"]


def test_summary_counts_synthetic():
    vals = {t["key"]: t["value"] for t in pt.TARGETS}
    vals["DS_P"] = 8.52762
    vals["HS1_H"] = 19.50653
    s = pt.score(vals)["summary"]["D31_all_scoreable"]
    assert (s["n"], s["="], s["=t"], s["~"], s["x"]) == (31, 29, 1, 0, 1)
    assert s["x_items"] == ["DS_P"] and s["trunc_items"] == ["HS1_H"]
    assert (s["round_ok"], s["trunc_ok"], s["round_only"], s["trunc_only"], s["round_and_trunc"]) == (29, 30, 0, 1, 29)


def test_match_modes():
    assert pt.match_modes(14.17797, 14.178, 3) == (True, False)   # rounding only
    assert pt.match_modes(19.50653, 19.506, 3) == (False, True)   # truncation only
    assert pt.match_modes(0.97626, 0.976, 3) == (True, True)


@pytest.mark.skipif(not (R1.exists() and P2.exists()), reason="design workspaces not present")
def test_workspaces_r1_p2():
    s1 = pt.score(pt.extract(pt.load_ws(R1))["values"])["summary"]["D31_all_scoreable"]
    assert (s1["="], s1["=t"], s1["~"], s1["x"]) == (20, 1, 1, 9)
    s2 = pt.score(pt.extract(pt.load_ws(P2))["values"])
    a = s2["summary"]["D31_all_scoreable"]
    assert (a["="], a["=t"], a["~"], a["x"]) == (29, 1, 0, 1) and a["x_items"] == ["DS_P"]
    assert s2["alternates"]["DS_P_alt"]["status"] == "="
    assert pt.score_echoes(pt.load_ws(P2))["n_eq"] == 38


@pytest.mark.skipif(not (R1.exists() and P2.exists() and (CMP / "digitized_vs_runs_summary.csv").exists()),
                    reason="digitized comparison not present")
def test_figure_deviation_matches_outputs_summary():
    dig = pt.read_digitized(CMP / "digitized_vs_runs_points.csv", CMP / "digitized_vs_runs_summary.csv")
    ref = {(r["panel"], r["series"]): r for r in csv.DictReader(
        l for l in open(CMP / "digitized_vs_runs_summary.csv", encoding="utf-8") if not l.startswith("#"))}
    for name, path in (("R1", R1), ("P2_QCWT_E108cfg", P2)):
        fd = pt.figure_deviation(pt.load_ws(path), dig)
        for (panel, series), r in ref.items():
            assert fd[f"{panel}:{series}"]["maxabs"] == pytest.approx(float(r[f"maxabs_{name}"]), rel=1e-9, abs=1e-12)
