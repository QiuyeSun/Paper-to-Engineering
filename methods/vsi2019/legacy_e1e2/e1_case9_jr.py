#!/usr/bin/env python3
"""E1 (paper2019 audit): electric-only check of the 2019 paper case-1 J_r curves.

Hypotheses under test (all [S] until this run):
  H1 electric data = Mendeley rs6gw95g9y Data_IEEE9-NGS6-DHS7 E_bus/E_branch/E_gen
     (= MATPOWER case9 topology/impedances, Vset 1.04/1.025/1.025, Pg2=163, Pg3=85)
  H2 EB of Table 2 is a constant-P load at bus 5, 95.3 MW at base (paper p.50 text)
  H3 Q limits of PV buses 2,3 = 48 Mvar (paper p.49 "150、48和48MW")
  H4 case-1 J_r = J_QV - J_Qth J_Pth^-1 J_PV (paper eq.35), i.e. the classical
     QV-reduced Jacobian of the electric operating point
Outputs a CSV per scenario and a JSON summary. Pure numpy; no MATPOWER needed.
"""
import json, sys, os
import numpy as np

BASE = 100.0
# --- Mendeley rs6gw95g9y, sheet E_bus / E_branch / E_gen (copied verbatim) ---
bus = {  # id: (type, Pd, Qd, Vset)
    1: (3, 0, 0, 1.04), 2: (2, 0, 0, 1.025), 3: (2, 0, 0, 1.025),
    4: (1, 0, 0, 1.0), 5: (1, 90, 30, 1.0), 6: (1, 0, 0, 1.0),
    7: (1, 100, 35, 1.0), 8: (1, 0, 0, 1.0), 9: (1, 125, 50, 1.0)}
branch = [  # f, t, r, x, b(total)
    (1, 4, 0, 0.0576, 0), (4, 5, 0.017, 0.092, 0.158), (5, 6, 0.039, 0.17, 0.358),
    (3, 6, 0, 0.0586, 0), (6, 7, 0.0119, 0.1008, 0.209), (7, 8, 0.0085, 0.072, 0.149),
    (8, 2, 0, 0.0625, 0), (8, 9, 0.032, 0.161, 0.306), (9, 4, 0.01, 0.085, 0.176)]
PG = {2: 163.0, 3: 85.0}
N = 9

def ybus():
    Y = np.zeros((N, N), complex)
    for f, t, r, x, b in branch:
        y = 1 / complex(r, x); f -= 1; t -= 1
        Y[f, f] += y + 1j * b / 2; Y[t, t] += y + 1j * b / 2
        Y[f, t] -= y; Y[t, f] -= y
    return Y

Y = ybus()

def derivs(V):
    Ib = Y @ V
    Vn = V / np.abs(V)
    dS_dVm = np.diag(V) @ np.conj(Y @ np.diag(Vn)) + np.conj(np.diag(Ib)) @ np.diag(Vn)
    dS_dVa = 1j * np.diag(V) @ np.conj(np.diag(Ib) - Y @ np.diag(V))
    return dS_dVa, dS_dVm

def solve_pf(Pd, Qd, pg, qmax, qmin=-3.0, tol=1e-10, itmax=50):
    """NR polar PF with PV->PQ switching on Q limits (outer loop)."""
    pv = [1, 2]  # 0-based buses 2,3
    fixedQ = {}
    Vm = np.array([bus[i + 1][3] for i in range(N)], float)
    Va = np.zeros(N)
    for outer in range(10):
        pq = [i for i in range(N) if i != 0 and i not in pv]
        pvpq = [i for i in range(1, N)]
        Ps = -Pd.copy(); Qs = -Qd.copy()
        for i, p in pg.items():
            Ps[i] += p
        for i, q in fixedQ.items():
            Qs[i] += q
        for it in range(itmax):
            V = Vm * np.exp(1j * Va)
            S = V * np.conj(Y @ V)
            F = np.r_[S.real[pvpq] - Ps[pvpq], S.imag[pq] - Qs[pq]]
            if np.max(np.abs(F)) < tol:
                break
            dVa, dVm = derivs(V)
            J = np.block([[dVa.real[np.ix_(pvpq, pvpq)], dVm.real[np.ix_(pvpq, pq)]],
                          [dVa.imag[np.ix_(pq, pvpq)], dVm.imag[np.ix_(pq, pq)]]])
            dx = -np.linalg.solve(J, F)
            Va[pvpq] += dx[:len(pvpq)]
            Vm[pq] += dx[len(pvpq):]
        else:
            return None
        V = Vm * np.exp(1j * Va)
        S = V * np.conj(Y @ V)
        Qg = S.imag + Qd
        viol = [i for i in pv if Qg[i] > qmax[i] + 1e-9]
        if not viol:
            return dict(V=V, S=S, pv=list(pv), pq=pq, Qg=Qg, iters=it, outer=outer)
        for i in viol:
            pv.remove(i); fixedQ[i] = qmax[i]
    return None

def indices(res):
    V = res['V']; pv = res['pv']; pq = res['pq']; pvpq = list(range(1, N))
    dVa, dVm = derivs(V)
    out = {}
    for form, scale in (('dV', np.ones(N)), ('VdV', np.abs(V))):
        dVmS = dVm @ np.diag(scale)
        JPt = dVa.real[np.ix_(pvpq, pvpq)]; JPV = dVmS.real[np.ix_(pvpq, pq)]
        JQt = dVa.imag[np.ix_(pq, pvpq)]; JQV = dVmS.imag[np.ix_(pq, pq)]
        Jr = JQV - JQt @ np.linalg.solve(JPt, JPV)
        Je = np.block([[JPt, JPV], [JQt, JQV]])
        out[form] = dict(smin_Jr=float(np.linalg.svd(Jr, compute_uv=False).min()),
                         smin_Je=float(np.linalg.svd(Je, compute_uv=False).min()),
                         n_Jr=int(Jr.shape[0]), n_Je=int(Je.shape[0]))
    return out

def run(label, pd_extra, qd_extra, pg, qmax):
    base_Pd = np.array([bus[i + 1][1] for i in range(N)]) / BASE
    base_Qd = np.array([bus[i + 1][2] for i in range(N)]) / BASE
    res = solve_pf(base_Pd + pd_extra, base_Qd + qd_extra, pg, qmax)
    if res is None:
        return dict(label=label, converged=False)
    ix = indices(res)
    Vm = np.abs(res['V'])
    return dict(label=label, converged=True, pv_buses=[i + 1 for i in res['pv']],
                Qg2=float(res['Qg'][1] * BASE), Qg3=float(res['Qg'][2] * BASE),
                Pg1=float((res['S'].real[0]) * BASE), V5=float(Vm[4]), V7=float(Vm[6]),
                Vmin=float(Vm.min()), **{f"{k}_{f}": v for f, d in ix.items() for k, v in d.items()})

def main(outdir):
    os.makedirs(outdir, exist_ok=True)
    rows = []
    PEB0 = 95.3
    cosphi7 = 100 / np.hypot(100, 35); sinphi7 = 35 / np.hypot(100, 35)
    for qlim in (48.0, 300.0):
        qmax = {1: qlim / BASE, 2: qlim / BASE}
        for pg3 in (85.0, 110 / 1.266):
            pg = {1: PG[2] / BASE, 2: pg3 / BASE}
            # Scenario A: electric load increase at bus 7, constant power factor
            for dS in np.round(np.arange(0, 2.21, 0.1), 2):
                pd = np.zeros(N); qd = np.zeros(N)
                pd[4] += PEB0 / BASE
                pd[6] += dS * cosphi7; qd[6] += dS * sinphi7
                r = run('A_bus7_constpf', pd, qd, pg, qmax)
                r.update(qlim=qlim, Pg3=pg3, dS_pu=float(dS)); rows.append(r)
            # Scenario A2: P-only increase at bus 7
            for dS in np.round(np.arange(0, 2.21, 0.1), 2):
                pd = np.zeros(N); qd = np.zeros(N)
                pd[4] += PEB0 / BASE; pd[6] += dS
                r = run('A2_bus7_Ponly', pd, qd, pg, qmax)
                r.update(qlim=qlim, Pg3=pg3, dS_pu=float(dS)); rows.append(r)
            # Scenario B: heat-load increase -> EB power at bus 5 (P only)
            for eta in (0.95, 1.0):
                for dPhi in range(0, 301, 20):
                    pd = np.zeros(N); qd = np.zeros(N)
                    pd[4] += (PEB0 + dPhi / eta) / BASE
                    r = run(f'B_heat_eta{eta}', pd, qd, pg, qmax)
                    r.update(qlim=qlim, Pg3=pg3, dPhi_MW=dPhi, P_EB=PEB0 + dPhi / eta); rows.append(r)
    keys = sorted({k for r in rows for k in r})
    with open(os.path.join(outdir, 'e1_results.csv'), 'w') as fh:
        fh.write(','.join(keys) + '\n')
        for r in rows:
            fh.write(','.join(str(r.get(k, '')) for k in keys) + '\n')
    json.dump(rows, open(os.path.join(outdir, 'e1_results.json'), 'w'), indent=1)
    print('rows', len(rows))

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'out')
