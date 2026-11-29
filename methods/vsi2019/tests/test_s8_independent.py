"""S8 (in-Python part): independent sub-network implementations agree with the unified
Newton solution.  The MATPOWER makeJac/runpf part runs in Octave (scripts/s8_matpower.m)."""
import numpy as np

from vsi2019.drivers import _legacy_e1, loads_fig2, loads_fig3
from vsi2019.independent import gas_tree, heat_sequential


def test_heat_sequential_matches(case_a0, base, reversal_state):
    for (m, x), dheat in ((base, None), (reversal_state, loads_fig3(case_a0, 180)['dheat'])):
        s = m.summary(x)
        h = heat_sequential(case_a0, dheat)
        assert max(abs(h['m'][k] - s['m'][k]) for k in s['m']) < 1e-8
        assert max(abs(h['Ts'][k] - s['Ts'][k]) for k in s['Ts']) < 1e-9
        assert max(abs(h['Tr'][k] - s['Tr'][k]) for k in s['Tr']) < 1e-9
        assert abs(h['P_EB'] - s['P_EB']) < 1e-8


def test_gas_tree_matches(case_a0, base, reversal_state):
    for m, x in (base, reversal_state):
        s = m.summary(x)
        g = gas_tree(case_a0, s['P_gg'])
        assert max(abs(g['p'][k] - s['p_psia'][k]) for k in s['p_psia']) < 1e-8
        assert abs(g['well_ref'] - s['gas_well_ref']) < 1e-6


def test_legacy_e1_powerflow_matches(case_a0, switched_states):
    e1 = _legacy_e1()
    for dS in (0.0, 1.25, 1.55):
        m, x = switched_states[dS]
        s = m.summary(x)
        lp = loads_fig2(dS)
        Pd = np.array([e1.bus[i + 1][1] for i in range(9)]) / 100
        Qd = np.array([e1.bus[i + 1][2] for i in range(9)]) / 100
        Pd[4] += s['P_EB'] / 100
        Pd[6] += lp['dPd'][7] / 100; Qd[6] += lp['dQd'][7] / 100
        r = e1.solve_pf(Pd, Qd, {1: 1.63, 2: 0.85}, {1: 0.48, 2: 0.48})
        assert r is not None
        assert np.max(np.abs(np.abs(r['V']) - np.array([s['V'][b] for b in range(1, 10)]))) < 1e-8
        assert sorted(i + 1 for i in r['pv']) == sorted(s['pv'])
        assert abs(r['S'].real[0] * 100 - s['P_gg']) < 1e-6
