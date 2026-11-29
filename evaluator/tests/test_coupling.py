import pytest

from ies134eval.coupling import range_checks, rows_cchp, rows_p2g


def chain(H=10.0, C=7.9, eta_E=0.4, eta_Q=0.5, eta_H=0.9, COP=1.2, LHV=9.97):
    QH = H / eta_H
    QC = C / COP
    QW = QH + QC
    QT = QW / eta_Q
    return dict(G=QT * 1000 / LHV, QT=QT, E=eta_E * QT, QW=QW, QH=QH, QC=QC, H=H, C=C,
                eta_E=eta_E, eta_Q=eta_Q, eta_H=eta_H, COP=COP, LHV=LHV, eta_P2G=0.56)


def test_cchp_chain_identities_close():
    rows = rows_cchp(chain())
    for r in rows[:6]:
        assert abs(r["residual"]) < 1e-12, r
    assert rows[6]["lhs"] == pytest.approx(0.1 * chain()["QT"])


def test_cchp_detects_inconsistent_electric_output():
    c = chain(); c["E"] += 0.01
    rows = rows_cchp(c)
    assert rows[1]["residual"] == pytest.approx(0.01)


def test_range_checks_flag():
    c = chain(); c["eta_E"] = 0.55
    out = range_checks(c)
    assert out[0]["note"] == "OUT OF RANGE"
    assert all(o["note"] == "PASS" for o in out[1:])


def test_p2g_identity():
    r = rows_p2g(3.0, 3.0 * 1000 * 0.56 / 9.97, 0.56, 9.97)[0]
    assert abs(r["residual"]) < 1e-12
