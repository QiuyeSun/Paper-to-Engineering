#!/usr/bin/env python3
"""E1e: check the implementation-independent definitions proposed in the spec
   J_r^-1 = E_V^T J^-1 E_Q          (V-rows/Q-columns block of J^-1)
   J_R^-1 = E_V^T J^-1 T,  T = d(mismatch RHS)/d(dQ)  (here T = [M_PQ; I])
against the closed forms (eq.21/35 and eq.24/28 with heat/gas terms zero) at the E1 base point."""
import os, json, sys, importlib.util
import numpy as np
spec = importlib.util.spec_from_file_location('e1', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e1_case9_jr.py'))
e1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(e1)
N, BASE = e1.N, e1.BASE
Pd = np.array([e1.bus[i + 1][1] for i in range(N)]) / BASE; Qd = np.array([e1.bus[i + 1][2] for i in range(N)]) / BASE
PEB = np.zeros(N); PEB[4] = 0.953
res = e1.solve_pf(Pd + PEB, Qd, {1: 1.63, 2: 0.85}, {1: 0.48, 2: 0.48})
V = res['V']; pq = res['pq']; pvpq = list(range(1, N)); n1, n2 = len(pvpq), len(pq)
dVa, dVm = e1.derivs(V)
J = np.block([[dVa.real[np.ix_(pvpq, pvpq)], dVm.real[np.ix_(pvpq, pq)]], [dVa.imag[np.ix_(pq, pvpq)], dVm.imag[np.ix_(pq, pq)]]])
JPt, JPV, JQt, JQV = J[:n1, :n1], J[:n1, n1:], J[n1:, :n1], J[n1:, n1:]
Jr_closed = JQV - JQt @ np.linalg.solve(JPt, JPV)
Jinv = np.linalg.inv(J)
Jr_generic = np.linalg.inv(Jinv[n1:, n1:])
M = np.zeros((n1, n2))
for k, b in enumerate(pq):
    if abs(Qd[b]) > 0: M[pvpq.index(b), k] = Pd[b] / Qd[b]
JR_closed = np.linalg.solve(np.eye(n2) - JQt @ np.linalg.solve(JPt, M), Jr_closed)
T = np.vstack([M, np.eye(n2)])
JR_generic = np.linalg.inv(Jinv[n1:, :] @ T)
out = dict(rel_err_Jr=float(np.linalg.norm(Jr_generic - Jr_closed) / np.linalg.norm(Jr_closed)),
           rel_err_JR=float(np.linalg.norm(JR_generic - JR_closed) / np.linalg.norm(JR_closed)),
           det_identity_rel_err=float(abs(np.linalg.det(J) - np.linalg.det(JPt) * np.linalg.det(Jr_closed)) / abs(np.linalg.det(J))),
           smin_Jr=float(np.linalg.svd(Jr_generic, compute_uv=False).min()), smin_JR=float(np.linalg.svd(JR_generic, compute_uv=False).min()))
print(out); json.dump(out, open(sys.argv[1], 'w'), indent=1)
