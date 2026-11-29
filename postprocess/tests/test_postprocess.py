"""Checks of the MAIN.m plotting semantics, exports and the PDF digitizer.

Run: IES134_WS=<legacy_ws.mat> IES134_DEMO=<Demo/多能流计算> [IES134_VEC=<vec dir>] pytest -q tests
"""
import csv
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# ies134post.legacy_figs needs matplotlib; a pip-only install (numpy scipy pyyaml pytest) skips this module cleanly
pytest.importorskip("matplotlib", reason="matplotlib not installed (pip install matplotlib): figure tests skipped")

from ies134post import legacy_figs as lf  # noqa: E402
from ies134post.exports import table_e1_rows  # noqa: E402
from ies134post.workspace import load_workspace  # noqa: E402

WS = os.environ.get("IES134_WS")
DEMO = os.environ.get("IES134_DEMO")
VEC = os.environ.get("IES134_VEC")
needs_ws = pytest.mark.skipif(not (WS and DEMO), reason="set IES134_WS and IES134_DEMO")


@pytest.fixture(scope="module")
def ws():
    return load_workspace(WS, DEMO)


@needs_ws
def test_label_tables(ws):
    L = ws.labels
    assert [len(L[k]) for k in ("ebus", "ebranch", "egenload", "gnode", "gsload", "gpipe", "hnode", "hsload",
                                "hpipe", "cnode", "cload", "cpipe")] == [111, 111, 66, 100, 54, 103, 104, 55, 104, 9, 5, 8]
    assert L["ebus"][109:] == ["N134", "N64"] and L["cnode"][0] == "N64"


@needs_ws
def test_fig2_index_removal(ws):
    D = lf.fig_data(ws)["f2"]
    keep = D["kept_bus"]
    assert len(keep) == 66
    assert list(keep[:6]) == [1, 7, 19, 32, 38, 43] and list(keep[6:]) == list(range(52, 112))
    # the GEN_load_num_tex labels are exactly the Ebus labels of the kept rows
    assert [ws.labels["ebus"][b - 1] for b in keep] == ws.labels["egenload"]
    assert D["MW"].shape == (66, 9) and D["Mvar"].shape == (66, 4)
    # row 3 = N19: WT1 26.196 and ES7 -3 stacked on the same bar
    assert D["MW"][2, 1] == pytest.approx(26.196) and D["MW"][2, 3] == pytest.approx(-3)
    # P2G at N134 (row 65), CCHP-E at N64 (row 66)
    assert D["MW"][64, 5] == pytest.approx(-3) and D["MW"][65, 4] == pytest.approx(ws.scalar("CCHP_E"))


@needs_ws
def test_fig3_fig9_positions(ws):
    D = lf.fig_data(ws)
    assert len(D["f3"]["x_inj"]) == 111 and D["f3"]["x_inj"][-1] == 331 and D["f3"]["x_loss"][0] == 2
    assert len(D["f3"]["xticks"]) == len(D["f3"]["xlabels"]) == 28
    assert len(D["f9"]["x_f"]) == 104 and len(D["f9"]["xlabels"]) == 26
    # fig 9 right axis is the faulty Q_loss_H (DI-09): sum 1.2421 MW
    assert D["f9"]["loss"].sum() == pytest.approx(1.2421, abs=1e-4)


def test_stacked_bar_separate_signs():
    fig = lf.plt.figure()
    ax = fig.add_subplot(111)
    Y = np.array([[2.0, -1.0, 3.0], [-2.0, -1.0, 1.0]])
    hs = lf.stacked_bar(ax, [1, 2], Y, 0.5, lf.cycle(3))
    bottoms = [[r.get_y() for r in h] for h in hs]
    assert bottoms == [[0.0, 0.0], [0.0, -2.0], [2.0, 0.0]]
    lf.plt.close(fig)


@pytest.mark.parametrize("lo,hi,px,step", [(270, 325, 342, 5), (-20, 520, 342, 50), (-0.0051, 0.1326, 342, 0.02),
                                           (0.95, 1.02, 168, 0.02), (-2, 6, 168, 2), (68.6, 70.6, 168, 0.5),
                                           (6.86, 7.02, 168, 0.05), (11.97, 12.01, 168, 0.01), (-0.3, 0.3, 168, 0.1),
                                           (0, 0.02, 342, 0.002), (-1000, 4000, 342, 500), (0, 1200, 342, 200)])
def test_tick_rule_matches_paper(lo, hi, px, step):
    assert lf.matlab_tick_step(lo, hi, px) == pytest.approx(step)


@pytest.mark.parametrize("lo,hi,px,lim", [(-620.1, 3554.98, 342, (-1000, 4000)), (0, 1059.8, 342, (0, 1200)),
                                          (0, 0.01868, 342, (0, 0.02)), (-13.9, 14.18, 168, (-20, 20)),
                                          (-8.25, 8.31, 168, (-10, 10))])
def test_auto_limits_match_paper(lo, hi, px, lim):
    a, b, _ = lf.matlab_nice_limits(lo, hi, px, include_zero=True)
    assert (a, b) == pytest.approx(lim)


@needs_ws
def test_table_e1_matches_paper(ws):
    rows = table_e1_rows(ws)
    assert len(rows) == 38 and all(r["match"] for r in rows)


@needs_ws
def test_csv_full_precision(ws, tmp_path):
    from ies134post.exports import export_network_csvs
    files = export_network_csvs(ws, tmp_path)
    with open(files["H_pipe"], encoding="utf-8") as f:
        rows = list(csv.reader(line for line in f if not line.startswith("#")))
    m = np.array([float(r[rows[0].index("m_th")]) for r in rows[1:]])
    assert np.array_equal(m, ws.mat("Results_H_pipe")[:, 3])  # bit-exact round trip
    assert rows[9][1] == "H9" and float(rows[9][rows[0].index("m_th")]) < 0  # reversed pipe H9


@pytest.mark.skipif(not VEC, reason="set IES134_VEC to the PDF vector dump directory")
def test_digitizer_calibration():
    from ies134post.paper_digitize import digitize_all
    R = digitize_all(VEC)
    counts = {p: {s: len(d["index"]) for s, d in ser.items()} for p, ser in R.items()}
    assert counts["E1a_top"]["V_pu"] == 111 and counts["E2b"]["f_gas"] == 103 and counts["E2d"]["m_cold"] == 8
    for ser in R.values():
        for d in ser.values():
            assert np.abs(d["x_resid"]).max() < 1e-3
            if len(d["base_offset_pt"]):
                assert np.abs(d["base_offset_pt"]).max() < 2e-3  # every bar starts on the baseline
