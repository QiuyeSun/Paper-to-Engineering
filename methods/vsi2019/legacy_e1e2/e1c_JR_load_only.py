#!/usr/bin/env python3
"""E1c: evaluate the electric-only part of the paper's J_R (eq.36 with all heat/gas
M-terms set to zero):  J_R0 = {I - J_Qth J_Pth^-1 M_PQ}^-1 J_r,
M_PQ[(row of bus i in P-list),(col of bus i in Q-list)] = cot(phi_i) = P_i/Q_i of the
load at PQ bus i (0 where Q_i = 0). Exploratory test of how much of the paper's
J_r -> J_R reduction (6.13 -> 3.86 at base) the constant-power-factor term alone explains."""
import sys, json, os, importlib.util
import numpy as np
spec = importlib.util.spec_from_file_location('e1', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e1_case9_jr.py'))
e1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(e1)
N, BASE = e1.N, e1.BASE
rows = []
c7 = 100 / np.hypot(100, 35); s7 = 35 / np.hypot(100, 35)
for cot_mode in ('load_only', 'load_plus_EB'):
    for dS in np.round(np.arange(0, 1.61, 0.2), 2):
        Pd = np.array([e1.bus[i + 1][1] for i in range(N)]) / BASE
        Qd = np.array([e1.bus[i + 1][2] for i in range(N)]) / BASE
        Pd[6] += dS * c7; Qd[6] += dS * s7
        PEB = np.zeros(N); PEB[4] = 95.3 / BASE
        res = e1.solve_pf(Pd + PEB, Qd, {1: 1.63, 2: 0.85}, {1: 0.48, 2: 0.48})
        if res is None:
            rows.append(dict(cot_mode=cot_mode, dS=float(dS), converged=False)); continue
        V = res['V']; pq = res['pq']; pvpq = list(range(1, N))
        dVa, dVm = e1.derivs(V)
        out = dict(cot_mode=cot_mode, dS=float(dS), converged=True, pv=[i + 1 for i in res['pv']])
        for form, scale in (('dV', np.ones(N)), ('VdV', np.abs(V))):
            dVmS = dVm @ np.diag(scale)
            JPt = dVa.real[np.ix_(pvpq, pvpq)]; JPV = dVmS.real[np.ix_(pvpq, pq)]
            JQt = dVa.imag[np.ix_(pq, pvpq)]; JQV = dVmS.imag[np.ix_(pq, pq)]
            Jr = JQV - JQt @ np.linalg.solve(JPt, JPV)
            M = np.zeros((len(pvpq), len(pq)))
            for k, b in enumerate(pq):
                P = Pd[b] + (PEB[b] if cot_mode == 'load_plus_EB' else 0.0); Q = Qd[b]
                if abs(Q) > 1e-12:
                    M[pvpq.index(b), k] = P / Q
            JR0 = np.linalg.solve(np.eye(len(pq)) - JQt @ np.linalg.solve(JPt, M), Jr)
            out[f'smin_Jr_{form}'] = float(np.linalg.svd(Jr, compute_uv=False).min())
            out[f'smin_JR0_{form}'] = float(np.linalg.svd(JR0, compute_uv=False).min())
        rows.append(out); print(out)
json.dump(rows, open(sys.argv[1], 'w'), indent=1)
