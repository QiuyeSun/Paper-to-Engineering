#!/usr/bin/env python3
"""Extra runs: (1) MATPOWER export of the gas-calibrated Fig.3 path (switching order 3 then 2);
(2) exploratory hypothesis H-EBQ: EB drawn at the bus-5 load power factor (Q = P/3), which
eq.(18) (J_Qm = 0) excludes; electric-only, legacy E1 power flow.  usage: extra_checks.py OUTDIR"""
import json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from run_all import mp_export  # noqa: E402
from vsi2019.drivers import _legacy_e1  # noqa: E402

out = sys.argv[1]
res = {k: json.load(open(os.path.join(out, 'A1_gascal', f'{k}.json'))) for k in ('fig2', 'fig3')}
print('exported', mp_export(res, out, aset='A1_gascal', fname='mp_states_A1.json'))
e1 = _legacy_e1()
N = 9


def jr(r):
    V = r['V']; pq = r['pq']; pvpq = list(range(1, N)); dVa, dVm = e1.derivs(V)
    JPt = dVa.real[np.ix_(pvpq, pvpq)]; JPV = dVm.real[np.ix_(pvpq, pq)]
    JQt = dVa.imag[np.ix_(pq, pvpq)]; JQV = dVm.imag[np.ix_(pq, pq)]
    return float(np.linalg.svd(JQV - JQt @ np.linalg.solve(JPt, JPV), compute_uv=False).min())


rows = []
c7, s7 = 100 / np.hypot(100, 35), 35 / np.hypot(100, 35)
for tan in (0.0, 1 / 3):
    for kind, grid in (('fig3', range(0, 301, 10)), ('fig2', np.round(np.arange(0, 2.01, 0.05), 2))):
        for g in grid:
            Pd = np.array([e1.bus[i + 1][1] for i in range(N)]) / 100
            Qd = np.array([e1.bus[i + 1][2] for i in range(N)]) / 100
            PEB = 95.3 + (g if kind == 'fig3' else 0.0)
            Pd[4] += PEB / 100; Qd[4] += tan * PEB / 100
            if kind == 'fig2':
                Pd[6] += g * c7; Qd[6] += g * s7
            r = e1.solve_pf(Pd, Qd, {1: 1.63, 2: 0.85}, {1: .48, 2: .48})
            if r is None:
                rows.append(dict(tan=tan, kind=kind, grid=float(g), converged=False)); break
            rows.append(dict(tan=tan, kind=kind, grid=float(g), converged=True, Jr=jr(r),
                             pv=[i + 1 for i in r['pv']], V5=float(abs(r['V'][4]))))
json.dump(rows, open(os.path.join(out, 'hyp_ebq.json'), 'w'), indent=1)
for tan in (0.0, 1 / 3):
    for kind in ('fig2', 'fig3'):
        rr = [r for r in rows if r['tan'] == tan and r['kind'] == kind]
        conv = [r for r in rr if r['converged']]
        sw = next((r['grid'] for r in conv if len(r['pv']) < 2), None)
        print(f'tan={tan:.3f} {kind}: base Jr={conv[0]["Jr"]:.3f} first switch={sw} last conv={conv[-1]["grid"]}')
