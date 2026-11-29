#!/usr/bin/env python3
"""E1d: Fig.3 path (heat-load increase -> EB power at bus 5), electric-only J_r and
J_R0 (constant-pf term only, base-load cot(phi), EB excluded). Shows how much of the
paper's Fig.3 J_R/J_r ratio drop (0.63 -> ~0.3) is NOT explained without heat M-terms."""
import sys, json, os, importlib.util
import numpy as np
spec = importlib.util.spec_from_file_location('e1', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e1_case9_jr.py'))
e1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(e1)
N, BASE = e1.N, e1.BASE
rows = []
for qlim in (48.0, 35.0):
    for eta in (0.95, 1.0):
        for dPhi in range(0, 281, 40):
            Pd = np.array([e1.bus[i + 1][1] for i in range(N)]) / BASE
            Qd = np.array([e1.bus[i + 1][2] for i in range(N)]) / BASE
            PEB = np.zeros(N); PEB[4] = (95.3 + dPhi / eta) / BASE
            res = e1.solve_pf(Pd + PEB, Qd, {1: 1.63, 2: 0.85}, {1: qlim / BASE, 2: qlim / BASE})
            if res is None:
                rows.append(dict(qlim=qlim, eta=eta, dPhi=dPhi, converged=False)); print(rows[-1]); continue
            V = res['V']; pq = res['pq']; pvpq = list(range(1, N))
            dVa, dVm = e1.derivs(V)
            JPt = dVa.real[np.ix_(pvpq, pvpq)]; JPV = dVm.real[np.ix_(pvpq, pq)]
            JQt = dVa.imag[np.ix_(pq, pvpq)]; JQV = dVm.imag[np.ix_(pq, pq)]
            Jr = JQV - JQt @ np.linalg.solve(JPt, JPV)
            M = np.zeros((len(pvpq), len(pq)))
            for k, b in enumerate(pq):
                if abs(Qd[b]) > 1e-12: M[pvpq.index(b), k] = Pd[b] / Qd[b]
            JR0 = np.linalg.solve(np.eye(len(pq)) - JQt @ np.linalg.solve(JPt, M), Jr)
            a = float(np.linalg.svd(Jr, compute_uv=False).min()); b = float(np.linalg.svd(JR0, compute_uv=False).min())
            rows.append(dict(qlim=qlim, eta=eta, dPhi=dPhi, converged=True, pv=[i + 1 for i in res['pv']],
                             V5=float(abs(V[4])), P_EB=95.3 + dPhi / eta, smin_Jr=a, smin_JR0=b, ratio=b / a))
            print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in rows[-1].items()})
json.dump(rows, open(sys.argv[1], 'w'), indent=1)
