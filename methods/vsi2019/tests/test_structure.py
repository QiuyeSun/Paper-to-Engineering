"""S1, S3, S6 structural acceptance (spec 12.1) and case-builder checks."""
import numpy as np

from vsi2019.case import XLSX_SHA256, sha256, DEFAULT_XLSX
from vsi2019.reduced import blocks, zero_block_report, Jr_generic, JR_generic, build_maps


def test_case_builder(case_a0):
    assert sha256(DEFAULT_XLSX) == XLSX_SHA256
    for aid in ('A-E1', 'A-E2', 'A-L1', 'A-S1', 'A-H1', 'A-H2', 'A-H3', 'A-H4',
                'A-G1', 'A-G2', 'A-M1', 'A-M2', 'A-J1', 'A-J2', 'A-EB'):
        assert aid in case_a0.assumptions, aid
    assert case_a0.label == 'A0′'
    k = case_a0.assumptions['A-H1']['value']['k_readings']
    assert abs(k['matlab_literal'] - 2.189e-6) < 1e-18 and abs(k['intended'] - 2.189e-7) < 1e-19
    assert len(case_a0.heat_pipes) == 6 and case_a0.heat_slack == 1
    assert case_a0.eb['bus'] == 5 and case_a0.gb['heat_node'] == 3 and case_a0.chp['heat_node'] == 2


def test_A0prime_label_aliases_and_deviations(case_a0):
    """A0′ = spec A0 + explicit deviations; 'A0' and 'A0p' stay usable as aliases (BENCHMARK.txt)."""
    from vsi2019.drivers import aset_key, make_case
    assert aset_key('A0′') == aset_key('A0p') == aset_key('A0') == 'A0'
    devs = {d['id']: d for d in case_a0.deviations}
    assert devs['DEV-A0P-01']['assumption_id'] == 'A0′-W2N4' and 'well2_node=4' in devs['DEV-A0P-01']['code']
    assert devs['DEV-A0P-02']['assumption_id'] == 'A0′-CC1000' and '1000' in devs['DEV-A0P-02']['code']
    assert case_a0.assumptions['A0′-W2N4']['value']['well2_node'] == 4
    assert list(case_a0.gas_inj) == [4]
    assert case_a0.assumptions['A0′-CC1000']['value']['comp_C'] == 1000.0
    assert set(case_a0.meta['base_set']['aliases']) == {'A0', 'A0p'}
    a8 = make_case('A8_compC50')
    assert a8.label == 'derived:A8_compC50' and 'A0′-CC1000' not in a8.assumptions
    assert 'DEV-A0P-02' not in {d['id'] for d in a8.deviations}


def test_S1_dimensions(base):
    m, x = base
    assert m.dims == dict(th=8, V=6, Pi=5, m=6, Ts=4, Tr=4, total=33)
    Jp = m.jacobian(x, 'paper')
    assert Jp.shape == (33, 33)
    assert Jr_generic(m, Jp).shape == (6, 6)
    maps = build_maps(m, x, Jp)
    assert JR_generic(m, Jp, maps).shape == (6, 6)
    assert m.Bloop.shape[0] == 0


def test_S3_zero_blocks_paper_J(base, reversal_state):
    for m, x in (base, reversal_state):
        Jp = m.jacobian(x, 'paper')
        rep = zero_block_report(m, Jp)
        assert all(v == 0.0 for v in rep.values()), rep
        B = blocks(m, Jp)
        # case-1 specific zero blocks (spec 6.5)
        for k in ('PPi', 'phith', 'phiV', 'fm', 'fTr'):
            assert np.all(B[k] == 0.0), k
        # non-zero blocks and their row support
        rows_P = np.flatnonzero(np.abs(B['Pm']).sum(1) + np.abs(B['PTr']).sum(1))
        assert [m.bus_ids[m.pvpq[i]] for i in rows_P] == [5]
        rows_f = np.flatnonzero(np.abs(B['fth']).sum(1) + np.abs(B['fV']).sum(1))
        assert [m.gas_ids[m.gn[i]] for i in rows_f] == [6]
        for k in ('fPi', 'phim', 'phiTs', 'TsTs', 'TrTr', 'Pm', 'PTr', 'fth', 'fV'):
            assert np.abs(B[k]).max() > 0, k


def test_S3_exact_J_violates_eq18(base):
    m, x = base
    rep = zero_block_report(m, m.jacobian(x, 'exact'))
    assert rep['phiTr'] > 0 and rep['Tsm'] > 0 and rep['Trm'] > 0


def test_S6_switching_dimensions(switched_states):
    seq = [(dS, s[0].dims['total'], len(s[0].pq)) for dS, s in sorted(switched_states.items())]
    totals = [t for _, t, _ in seq]
    nq = [q for _, _, q in seq]
    assert totals[0] == 33 and nq[0] == 6
    assert 34 in totals and 35 in totals
    assert sorted(set(nq)) == [6, 7, 8]
    assert all(b >= a for a, b in zip(totals, totals[1:]))     # monotone 33 -> 34 -> 35
