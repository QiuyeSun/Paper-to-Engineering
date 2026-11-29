#!/usr/bin/env python3
"""Markdown tables for report.md from analysis.json.  usage: report_tables.py analysis.json"""
import json
import sys

A = json.load(open(sys.argv[1]))
S = A['asets']


def f(v, n=3):
    if v is None:
        return 'n/c'
    return f'{v:.{n}f}'


def pct(v):
    return 'n/c' if v is None else f'{100 * v:+.1f}%'


print('### T-fig2 (A0; A4 = Qmax 35)\n')
print('| ΔS | paper J×100 | A0 J×100 U0 | A0/A1 heat-block J×100 | paper J_r | A0 J_r | A4 J_r | paper J_R | A0 J_R(a) | A4 J_R(a) | A0 n_Jr |')
print('|---|---|---|---|---|---|---|---|---|---|---|')
t4 = {t['grid']: t for t in S['A4_qmax35']['fig2']['table']}
for t in S['A0']['fig2']['table']:
    u = t4[t['grid']]
    print(f"| {t['grid']} | {t['paper_J100']} | {f(t.get('J100_U0'))} | {f(t.get('J100_heatblock'))} | {t['paper_Jr']} | "
          f"{f(t.get('Jr'))} | {f(u.get('Jr'))} | {t['paper_JR']} | {f(t.get('JR_a_PQ_only'))} | {f(u.get('JR_a_PQ_only'))} | {t.get('n_Jr', 'n/c')} |")
print('\n### T-fig3 (A1 gas-calibrated; A0 Mendeley gas)\n')
print('| ΔΦ MW | paper J×100 | A1 J×100 (paper-J) | A1 J×100 (exact J) | A0 J×100 U0 | paper J_r | A1 J_r | A0 J_r | paper J_R | A1 J_R(a) | A0 J_R(a) |')
print('|---|---|---|---|---|---|---|---|---|---|---|')
t0 = {t['grid']: t for t in S['A0']['fig3']['table']}
for t in S['A1_gascal']['fig3']['table']:
    u = t0[t['grid']]
    print(f"| {t['grid']} | {t['paper_J100']} | {f(t.get('J100_U0'))} | {f(t.get('J100_exact'))} | {f(u.get('J100_U0'))} | {t['paper_Jr']} | "
          f"{f(t.get('Jr'))} | {f(u.get('Jr'))} | {t['paper_JR']} | {f(t.get('JR_a_PQ_only'))} | {f(u.get('JR_a_PQ_only'))} |")
print('\n### T-fig4\n')
print('| ΔΦ MW | A1 V5 | A0 V5 | A1 P_EB | A2(η=0.95) P_EB | A1 p6 bar | A0 p6 bar |')
print('|---|---|---|---|---|---|---|')
t2 = {t['grid']: t for t in S['A2_eta095']['fig3']['table']}
for t in S['A1_gascal']['fig3']['table']:
    u, w = t0[t['grid']], t2[t['grid']]
    print(f"| {t['grid']} | {f(t.get('V5'))} | {f(u.get('V5'))} | {f(t.get('P_EB'), 1)} | {f(w.get('P_EB'), 1)} | {f(t.get('p6_bar'))} | {f(u.get('p6_bar'))} |")

print('\n### T-ablation\n')
keys = ['b_heat_literal', 'c_gas_literal', 'd_all_literal', 'b_heat_chainTr+', 'b_heat_chainTr-', 'b_heat_chainPhi+',
        'b_heat_chainPhi-', 'd_all_chainBoth+', 'd_all_chainBoth-']
print('| path | grid | paper J_R | (a) | band min–max (rel width) | ' + ' | '.join(keys) + ' |')
print('|---|---|---|---|---|' + '---|' * len(keys))
for kind, v in A['ablation'].items():
    for r in v['rows']:
        cells = [f"{f(r[k])} ({pct(r[k + '_rel_to_a'])})" for k in keys]
        print(f"| {kind} ({v['reference_aset']}) | {r['grid']} | {r['paper']} | {f(r['JR_a'])} ({pct(r['JR_a'] / r['paper'] - 1)} vs paper) | "
              f"{f(r['band_min'])}–{f(r['band_max'])} ({100 * r['band_rel']:.1f}%) | " + ' | '.join(cells) + ' |')
print('\n### T-ablation-exactJ (same maps, exact Jacobian)\n')
print('| path | grid | ' + ' | '.join(keys) + ' |')
print('|---|---|' + '---|' * len(keys))
for kind, v in A['ablation'].items():
    for r in v['rows']:
        print(f"| {kind} | {r['grid']} | " + ' | '.join(f(r[k + '_exactJ']) for k in keys) + ' |')

print('\n### T-sensitivity\n')
print('| set | label | base J_r | base J_R(a) | base J×100 U0 / heat-block / exact | Fig2 1st/2nd switch | Fig2 last solvable (type) | Fig3 1st/2nd switch | Fig3 last solvable (type) | p6 drop to last pt | V3 pass (fig2/fig3) |')
print('|---|---|---|---|---|---|---|---|---|---|---|')
for a, v in S.items():
    b = v['base']; e2 = v['fig2']['events']; e3 = v['fig3']['events']; q3 = v['fig3']['Q']
    print(f"| {a} | {v['label']} | {f(b['Jr'])} | {f(b['JR_a'])} | {f(b['J100_U0'])} / {f(b['J100_heat'])} / {f(b['J100_exact'])} | "
          f"{e2['first_7']} / {e2['first_8']} | {f(e2.get('nose'))} ({e2.get('limit_type')}) | {e3['first_7']} / {e3['first_8']} | "
          f"{f(e3.get('nose'), 1)} ({e3.get('limit_type')}) | {q3['p6_drop_pct_at_last']:.1f}% | {v['V']['V3_fig2_pass']}/{v['V']['V3_fig3_pass']} |")

print('\n### T-Q\n')
for a in ('A0', 'A1_gascal', 'A4_qmax35', 'A11_gascal_qmax35'):
    for k in ('fig2', 'fig3'):
        q = S[a][k]['Q']
        ss = q.get('switch_step')
        print(f"- {a} {k}: J_R<J_r all={q['JR_lt_Jr_all']}; pre-switch ratio {f(q['pre_switch_ratio_range'][0])}–{f(q['pre_switch_ratio_range'][1])} "
              f"(in [0.5,0.75]: {q['pre_switch_ratio_in_0.5_0.75']}); "
              + (f"first switch at {ss['at']}: J_r {f(ss['Jr'][0])}→{f(ss['Jr'][1])}, J_R {f(ss['JR'][0])}→{f(ss['JR'][1])}, "
                 f"J×100 U0 {f(ss['J100_U0'][0])}→{f(ss['J100_U0'][1])}; " if ss else 'no switch; ')
              + f"last point {q['near_failure']['grid']}: J_r {f(q['near_failure']['Jr'])}, J_R {f(q['near_failure']['JR'])}, "
              f"J×100 U0 {f(q['near_failure']['J100_U0'])}; pre-switch J change U0 {pct(q.get('J_U0_pre_switch_change'))}, "
              f"U2 {pct(q.get('J_U2_pre_switch_change'))}"
              + (f"; V5 monotone {q['V5_monotone_decreasing']}, P_EB slope {q['P_EB_slope']:.4f} (max dev {q['P_EB_lin_maxdev_MW']:.2f} MW), "
                 f"p6 monotone {q['p6_monotone_decreasing']}, p6 {f(q['p6_bar_first_last'][0])}→{f(q['p6_bar_first_last'][1])} bar"
                 if k == 'fig3' else ''))
