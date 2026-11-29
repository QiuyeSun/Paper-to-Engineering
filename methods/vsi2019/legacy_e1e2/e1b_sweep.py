#!/usr/bin/env python3
"""E1b: small sensitivity sweep around E1 (which assumptions move PV->PQ switching
to the paper's dS in (0.8,1.0] and base smin(J_r) toward 6.13). Exploratory only."""
import sys, json, itertools, importlib.util, os
import numpy as np
spec = importlib.util.spec_from_file_location('e1', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'e1_case9_jr.py'))
e1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(e1)
N, BASE = e1.N, e1.BASE
out = []
base_bus = dict(e1.bus)
for vset, dsmode, qlim, peb in itertools.product(('mendeley', 'flat1.0'), ('constpf', 'dP=dQ=dS', 'dQonly'), (48.0, 40.0, 35.0), (95.3, 0.0)):
    e1.bus = dict(base_bus)
    if vset == 'flat1.0':
        for b in (1, 2, 3):
            t, pd, qd, _ = e1.bus[b]; e1.bus[b] = (t, pd, qd, 1.0)
    pg = {1: 1.63, 2: 0.85}; qmax = {1: qlim / BASE, 2: qlim / BASE}
    first_switch = None; collapse = None; base_jr = None
    for dS in np.round(np.arange(0, 2.61, 0.05), 2):
        pd = np.zeros(N); qd = np.zeros(N); pd[4] += peb / BASE
        if dsmode == 'constpf':
            c = 100 / np.hypot(100, 35); s = 35 / np.hypot(100, 35); pd[6] += dS * c; qd[6] += dS * s
        elif dsmode == 'dP=dQ=dS':
            pd[6] += dS; qd[6] += dS
        else:
            qd[6] += dS
        r = e1.run('x', pd, qd, pg, qmax)
        if not r['converged']:
            collapse = float(dS); break
        if dS == 0: base_jr = (round(r['smin_Jr_dV'], 3), round(r['smin_Jr_VdV'], 3))
        if first_switch is None and len(r['pv_buses']) < 2: first_switch = float(dS)
    out.append(dict(vset=vset, dsmode=dsmode, qlim=qlim, P_EB=peb, base_Jr=base_jr, first_PV_loss_dS=first_switch, nonconv_dS=collapse))
    print(out[-1])
json.dump(out, open(sys.argv[1], 'w'), indent=1)
