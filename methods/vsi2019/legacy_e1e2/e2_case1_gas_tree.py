#!/usr/bin/env python3
"""E2: can Mendeley 9-6-7 gas data reproduce the 2019 Fig.4 bottom panel
(gas node 6 ~10.55 bar at base, only ~0.5 bar drop at +280 MW heat)?
The Mendeley gas graph (pipes 2-3, 5-2, 4-5, 5-6 + compressor 1->2) is a tree, so with
fixed injections the pipe flows follow from nodal balance and pressures follow from
Weymouth f = k*sqrt(pi^2 - pj^2) outward from the reference node; no iteration needed.
Assumptions (each listed in the output): reference node 1 at p1 (psia), compressor
p2 = R*p1, well 2 injection fixed at 3444 kcf/h at node 5 (Mendeley) or node 4 (2019
Fig.1), GG heat rate from Mendeley E_gen (MBtu/h), GHV in MBtu/kcf, GB eta 0.9,
CHP heat 110 MW with heat/power ratio 1.266 and efficiency 0.895 (eq.11),
gas-driven compressor consumption neglected. P_GG from E1x (169.3 MW base)."""
import json, sys, math
PSI2BAR = 0.0689476
k = {('2', '3'): 50.6, ('5', '2'): 37.5, ('4', '5'): 45.3, ('5', '6'): 43.5}
def solve(P_gg, phi_gb=110.0, phi_chp=110.0, ghv=1.0, p1=120.0, R=1.25, well2_node='5'):
    f_gg = (176.95 + 13.51 * P_gg + 0.0004 * P_gg ** 2) / ghv
    f_gb = phi_gb * 3.412 / 0.9 / ghv
    p_chp = phi_chp / 1.266
    f_chp = (p_chp + phi_chp) * 3.412 / 0.895 / ghv
    d = {'2': 2200.0, '3': 900.0 + f_chp, '6': f_gg + f_gb, '4': 0.0, '5': 0.0}
    inj = {'5': 3444.0, '4': 0.0}
    if well2_node == '4':
        inj = {'4': 3444.0, '5': 0.0}
    f56 = d['6']; f23 = d['3']
    f45 = inj['4'] - d['4']
    f52 = inj['5'] + f45 - f56
    p = {'1': p1, '2': R * p1}
    def down(pi, f, kk):   # pressure at receiving end
        v = pi ** 2 - (f / kk) ** 2
        return math.sqrt(v) if v > 0 else float('nan')
    def up(pj, f, kk):     # pressure at sending end
        return math.sqrt(pj ** 2 + (f / kk) ** 2)
    p['3'] = down(p['2'], f23, k[('2', '3')])
    p['5'] = up(p['2'], f52, k[('5', '2')]) if f52 >= 0 else down(p['2'], -f52, k[('5', '2')])
    p['6'] = down(p['5'], f56, k[('5', '6')])
    p['4'] = up(p['5'], f45, k[('4', '5')]) if f45 >= 0 else down(p['5'], -f45, k[('4', '5')])
    comp_flow = d['2'] + f23 - f52
    return dict(P_gg=P_gg, ghv=ghv, p1=p1, R=R, well2_node=well2_node, f_gg=f_gg, f_gb=f_gb, f_chp=f_chp,
                f52=f52, f56=f56, comp_flow=comp_flow,
                p_psia={n: round(v, 2) for n, v in sorted(p.items())},
                p6_bar=round(p['6'] * PSI2BAR, 3) if p['6'] == p['6'] else None)
rows = []
for ghv in (1.0, 1.037):
    for w2 in ('5', '4'):
        for P in (169.3, 169.3 + 281.8):
            r = solve(P, ghv=ghv, well2_node=w2); rows.append(r); print(r)
json.dump(rows, open(sys.argv[1], 'w'), indent=1)
