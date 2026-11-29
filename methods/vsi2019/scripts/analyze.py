#!/usr/bin/env python3
"""Post-process run_all.py output into acceptance tables (S1-S8, Q1-Q3, V1-V4), ablation
and assumption-sensitivity summaries.  usage: analyze.py OUTDIR  -> OUTDIR/analysis.json"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from vsi2019.drivers import ASETS, PAPER, PSI2BAR, loads_fig3, make_case  # noqa: E402
from vsi2019.independent import gas_tree, heat_sequential  # noqa: E402
from vsi2019.reduced import ABLATION  # noqa: E402


def load(outdir, a, kind):
    p = os.path.join(outdir, a, f'{kind}.json')
    return json.load(open(p)) if os.path.exists(p) else None


def at(rows, g, tol=1e-6):
    for r in rows:
        if abs(r['grid'] - g) < tol:
            return r
    return None


def fmt(v, n=3):
    return None if v is None else round(float(v), n)


def paper_grid_table(res, kind):
    grid = PAPER['fig2_dS'] if kind == 'fig2' else PAPER['fig3_dPhi']
    t = []
    for i, g in enumerate(grid):
        r = at(res['rows'], g)
        row = dict(grid=g, paper_J100=PAPER[f'{kind}_J100'][i], paper_Jr=PAPER[f'{kind}_Jr'][i],
                   paper_JR=PAPER[f'{kind}_JR'][i])
        if r and r['converged']:
            row.update(J100_U0=100 * r['smin_J_paper'], J100_exact=100 * r['smin_J_exact'],
                       J100_U1=100 * r['smin_J_U1_Mm3h_bar'], J100_U2=100 * r['smin_J_U2_gas_pu'],
                       J100_heatblock=100 * r['smin_block_heat'], Jr=r['smin_Jr'], n_Jr=r['n_Jr'],
                       **{f'JR_{k}': r[f'smin_JR_{k}'] for k in ABLATION},
                       **{f'JR_{k}_exactJ': r[f'smin_JR_{k}_exactJ'] for k in ABLATION},
                       V5=r['V']['5'], V7=r['V']['7'], P_EB=r['P_EB'], P_gg=r['P_gg'], p6_bar=r['p6_bar'])
        else:
            row['converged'] = False
        t.append(row)
    return t


def events(res):
    conv = [r for r in res['rows'] if r['converged']]
    out = dict(first_7=None, first_8=None, last_converged=res.get('last_converged_grid'),
               nose=res.get('nose_bisect', {}).get('lo'),
               verdict=res.get('failure_diagnosis', {}).get('verdict'))
    for r in conv:
        if r['n_Jr'] >= 7 and out['first_7'] is None:
            out['first_7'] = r['grid']; out['first_switched'] = sorted(r['switched'])
        if r['n_Jr'] >= 8 and out['first_8'] is None:
            out['first_8'] = r['grid']
    if res.get('nose_bisect'):
        nb = res['nose_bisect']
        out['nose_state'] = dict(Jr=nb['smin_Jr'], JR_a=nb['smin_JR_a'], J100=100 * nb['smin_J_paper'],
                                 V5=nb['V']['5'], V7=nb['V']['7'], P_gg=nb['P_gg'], p6_bar=nb['p6_bar'])
    return out


_GL = {}


def classify(ev, a):
    """Limit type at the last solvable point: 'gas' if P_GG there equals the gas-only
    feasibility limit (tree Weymouth, independent code), 'voltage' if sigma_min(J_r) -> 0."""
    from vsi2019.independent import gas_limit
    if a not in _GL:
        _GL[a] = gas_limit(make_case(a))
    ns = ev.get('nose_state')
    if ns:
        ev['gas_limit_P_gg'] = _GL[a]
        if _GL[a] is not None and abs(ns['P_gg'] - _GL[a]) < 0.5:
            ev['limit_type'] = 'gas'
        elif ns['Jr'] < 0.05:
            ev['limit_type'] = 'voltage'
        else:
            ev['limit_type'] = 'other'
    return ev


def q_checks(res, kind):
    rows = [r for r in res['rows'] if r['converged']]
    ev = events(res)
    pre = [r for r in rows if r['n_Jr'] == 6]
    out = {}
    out['JR_lt_Jr_all'] = all(r['smin_JR_a_PQ_only'] < r['smin_Jr'] for r in rows)
    ratios = [r['smin_JR_a_PQ_only'] / r['smin_Jr'] for r in pre]
    out['pre_switch_ratio_range'] = [min(ratios), max(ratios)] if ratios else None
    out['pre_switch_ratio_in_0.5_0.75'] = bool(ratios) and min(ratios) >= 0.5 and max(ratios) <= 0.75
    if ev['first_7'] is not None:
        i = [r['grid'] for r in rows].index(ev['first_7'])
        a, b = rows[i - 1], rows[i]
        out['switch_step'] = dict(at=b['grid'], Jr=[a['smin_Jr'], b['smin_Jr']],
                                  JR=[a['smin_JR_a_PQ_only'], b['smin_JR_a_PQ_only']],
                                  J100_U0=[100 * a['smin_J_paper'], 100 * b['smin_J_paper']],
                                  J100_U2=[100 * a['smin_J_U2_gas_pu'], 100 * b['smin_J_U2_gas_pu']])
        out['step_drop_Jr'] = b['smin_Jr'] < 0.5 * a['smin_Jr']
        out['step_drop_JR'] = b['smin_JR_a_PQ_only'] < 0.5 * a['smin_JR_a_PQ_only']
        out['J_drop_at_switch_U0'] = b['smin_J_paper'] < a['smin_J_paper']
        out['J_drop_at_switch_U2_gt5pct'] = b['smin_J_U2_gas_pu'] < 0.95 * a['smin_J_U2_gas_pu']
    else:
        out['switch_step'] = None
    last = rows[-1]
    out['near_failure'] = dict(grid=last['grid'], Jr=last['smin_Jr'], JR=last['smin_JR_a_PQ_only'],
                               J100_U0=100 * last['smin_J_paper'], J100_U2=100 * last['smin_J_U2_gas_pu'])
    out['all_to_zero_near_failure'] = (last['smin_Jr'] < 0.1 * rows[0]['smin_Jr'] and
                                      last['smin_JR_a_PQ_only'] < 0.1 * rows[0]['smin_JR_a_PQ_only'])
    for u in ('U0', 'U2'):
        key = 'smin_J_paper' if u == 'U0' else 'smin_J_U2_gas_pu'
        if pre:
            out[f'J_{u}_pre_switch_change'] = (pre[-1][key] - pre[0][key]) / pre[0][key]
    if kind == 'fig3':
        g = np.array([r['grid'] for r in rows])
        V5 = np.array([r['V']['5'] for r in rows]); P = np.array([r['P_EB'] for r in rows])
        p6 = np.array([r['p6_bar'] for r in rows])
        out['V5_monotone_decreasing'] = bool(np.all(np.diff(V5) < 0))
        A = np.vstack([g, np.ones_like(g)]).T
        sl, ic = np.linalg.lstsq(A, P, rcond=None)[0]
        out['P_EB_slope'] = float(sl); out['P_EB_lin_maxdev_MW'] = float(np.max(np.abs(A @ [sl, ic] - P)))
        out['p6_monotone_decreasing'] = bool(np.all(np.diff(p6) < 0))
        out['p6_drop_pct_at_last'] = float(100 * (p6[0] - p6[-1]) / p6[0])
        out['p6_bar_first_last'] = [float(p6[0]), float(p6[-1])]
        out['V5_first_last'] = [float(V5[0]), float(V5[-1])]
        out['P_EB_first_last'] = [float(P[0]), float(P[-1])]
    return out


def independent_checks(outdir, a, res3):
    """S8: heat_sequential / gas_tree vs the unified Newton state at every Fig.3 point."""
    c = make_case(a)
    if len(c.heat_pipes) != len(c.heat_nodes) - 1:
        return None
    dm = dT = dP = dp = 0.0
    n = 0
    for r in res3['rows']:
        if not r['converged']:
            continue
        lp = loads_fig3(c, r['grid'])
        h = heat_sequential(c, lp['dheat'])
        dm = max(dm, max(abs(h['m'][k] - r['m'][k]) for k in r['m']))
        dT = max(dT, max(abs(h['Ts'][int(k)] - v) for k, v in r['Ts'].items()),
                 max(abs(h['Tr'][int(k)] - v) for k, v in r['Tr'].items()))
        dP = max(dP, abs(h['P_EB'] - r['P_EB']))
        g = gas_tree(c, r['P_gg'])
        dp = max(dp, max(abs(g['p'][int(k)] - v) for k, v in r['p_psia'].items()))
        n += 1
    return dict(points=n, max_abs_dm_kgs=dm, max_abs_dT_C=dT, max_abs_dPEB_MW=dP, max_abs_dp_psia=dp)


def main():
    outdir = sys.argv[1]
    A = {}
    for a in ASETS:
        r2, r3 = load(outdir, a, 'fig2'), load(outdir, a, 'fig3')
        if r2 is None:
            continue
        case = json.load(open(os.path.join(outdir, a, 'case.json')))
        base = at(r2['rows'], 0.0)
        A[a] = dict(label=case['label'], LamL=case['assumptions']['A-H3']['value'].get('LamL'),
                    gascal=case['assumptions'].get('A-G3cal', {}).get('value'),
                    base=dict(n_J=base['n_J'], Jr=base['smin_Jr'], JR_a=base['smin_JR_a_PQ_only'],
                              J100_U0=100 * base['smin_J_paper'], J100_exact=100 * base['smin_J_exact'],
                              J100_U1=100 * base['smin_J_U1_Mm3h_bar'], J100_U2=100 * base['smin_J_U2_gas_pu'],
                              J100_heat=100 * base['smin_block_heat'], P_EB=base['P_EB'], P_gg=base['P_gg'],
                              p6_bar=base['p6_bar'], V5=base['V']['5'], heat_loss=base['heat_loss'],
                              Qg=base['Qg'], svmin_state_share=base['svmin_state_share'],
                              **{f'JR_{k}': base[f'smin_JR_{k}'] for k in ABLATION},
                              **{f'JR_{k}_exactJ': base[f'smin_JR_{k}_exactJ'] for k in ABLATION}),
                    fig2=dict(table=paper_grid_table(r2, 'fig2'), events=classify(events(r2), a), Q=q_checks(r2, 'fig2')),
                    fig3=dict(table=paper_grid_table(r3, 'fig3'), events=classify(events(r3), a), Q=q_checks(r3, 'fig3')),
                    S8_independent=independent_checks(outdir, a, r3),
                    max_relerr=dict(
                        Jr=max(r['relerr_Jr_closed_vs_generic'] for k in ('fig2', 'fig3')
                               for r in (r2, r3)[k == 'fig3']['rows'] if r['converged']),
                        Jr_eq35=max(r['relerr_Jr_eq35_vs_generic'] for k in ('fig2', 'fig3')
                                    for r in (r2, r3)[k == 'fig3']['rows'] if r['converged']),
                        JR=max(v for res in (r2, r3) for r in res['rows'] if r['converged']
                               for kk, v in r.items() if kk.startswith('relerr_JR_')),
                        det=max(r['det_identity_logerr'] for res in (r2, r3) for r in res['rows'] if r['converged'])),
                    dims_seen=sorted({(r['n_J'], r['n_Jr']) for res in (r2, r3) for r in res['rows'] if r['converged']}))
        # V1-V4
        b = A[a]['base']
        t2, t3 = A[a]['fig2']['table'], A[a]['fig3']['table']
        A[a]['V'] = dict(
            V1=dict(ours=b['Jr'], paper=6.13, rel=b['Jr'] / 6.13 - 1, pass_=abs(b['Jr'] / 6.13 - 1) <= 0.10),
            V2=dict(ours=b['JR_a'], paper=3.86, rel=b['JR_a'] / 3.86 - 1, pass_=abs(b['JR_a'] / 3.86 - 1) <= 0.10),
            V3_fig3=[dict(grid=t['grid'], ours=t.get('JR_a_PQ_only'), paper=t['paper_JR'],
                          rel=(t['JR_a_PQ_only'] / t['paper_JR'] - 1) if t.get('JR_a_PQ_only') else None)
                     for t in t3[:3]],
            V3_fig2=[dict(grid=t['grid'], ours=t.get('JR_a_PQ_only'), paper=t['paper_JR'],
                          rel=(t['JR_a_PQ_only'] / t['paper_JR'] - 1) if t.get('JR_a_PQ_only') else None)
                     for t in t2[:5]],
            V4=dict(ours=b['P_EB'], paper=95.3, calibrated=True))
        for key in ('V3_fig3', 'V3_fig2'):
            A[a]['V'][key + '_pass'] = all(x['rel'] is not None and abs(x['rel']) <= 0.10 for x in A[a]['V'][key])
    # ablation vs sensitivity band (pre-switch paper-grid points)
    abl = {}
    for kind, pts in (('fig2', [0, .2, .4, .6, .8]), ('fig3', [0, 40, 80])):
        ref = 'A1_gascal' if kind == 'fig3' else 'A0'
        rows = []
        for g in pts:
            vals = {a: next((t.get('JR_a_PQ_only') for t in A[a][kind]['table'] if t['grid'] == g), None)
                    for a in A}
            vals = {a: v for a, v in vals.items() if v is not None}
            band_sets = [a for a in vals if a not in ('A1_gascal', 'A11_gascal_qmax35', 'A12_gascal_eta095')
                         or kind == 'fig3']
            vv = [vals[a] for a in band_sets]
            t0 = next(t for t in A[ref][kind]['table'] if t['grid'] == g)
            a0 = t0['JR_a_PQ_only']
            row = dict(grid=g, paper=t0['paper_JR'], JR_a=a0,
                       band_min=min(vv), band_max=max(vv), band_rel=(max(vv) - min(vv)) / a0,
                       band_members={a: vals[a] for a in band_sets})
            for k in ABLATION:
                row[k] = t0[f'JR_{k}']
                row[k + '_rel_to_a'] = t0[f'JR_{k}'] / a0 - 1
                row[k + '_exactJ'] = t0[f'JR_{k}_exactJ']
                row[k + '_err_vs_paper'] = t0[f'JR_{k}'] / t0['paper_JR'] - 1
            rows.append(row)
        abl[kind] = dict(reference_aset=ref, rows=rows)
    s7 = json.load(open(os.path.join(outdir, 's7_blocks.json')))
    s8p = os.path.join(outdir, 's8_matpower.json')
    s8 = json.load(open(s8p)) if os.path.exists(s8p) else None
    out = dict(asets=A, ablation=abl,
               S7={k: dict(max_err_central=v['max_err_central'], max_err_complex=v['max_err_complex'],
                           dims=v['dims'], paper_minus_exact=v['paper_minus_exact_maxabs'],
                           smin_paper=v['smin_paper'], smin_exact=v['smin_exact']) for k, v in s7.items()},
               S8_matpower=s8)
    if s8:
        out['S8_matpower_summary'] = dict(
            n=len(s8), max_block_relerr=max(max(r['relmax_JPth'], r['relmax_JPV'], r['relmax_JQth'], r['relmax_JQV'])
                                            for r in s8),
            max_runpf_dV=max(r['runpf_maxdV'] for r in s8 if r['runpf_success']),
            runpf_fail=[(r['kind'], r['grid']) for r in s8 if not r['runpf_success']])
    json.dump(out, open(os.path.join(outdir, 'analysis.json'), 'w'), indent=1, default=float)
    print('written', os.path.join(outdir, 'analysis.json'))


if __name__ == '__main__':
    main()
