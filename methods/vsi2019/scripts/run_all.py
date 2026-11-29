#!/usr/bin/env python3
"""Run the full paper2019 case-1 reproduction sweep.

usage: run_all.py OUTDIR [--quick]
Writes OUTDIR/<aset>/{case.json,fig2.json,fig3.json,fig2.csv,fig3.csv}, OUTDIR/s7_blocks.json,
OUTDIR/mp_states.json (input for scripts/s8_matpower.m) and OUTDIR/summary.json.
"""
import csv
import json
import os
import platform
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

from vsi2019.drivers import ASETS, PAPER, loads_fig2, loads_fig3, make_case, ramp  # noqa: E402
from vsi2019.reduced import ABLATION, blocks  # noqa: E402
from vsi2019.solver import solve_ies  # noqa: E402


def jdefault(o):
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


CSV_KEYS = ['grid', 'converged', 'iters', 'n_J', 'n_Jr', 'switched', 'smin_J_paper', 'smin_J_exact',
            'smin_J_U1_Mm3h_bar', 'smin_J_U2_gas_pu', 'smin_J_no_fth_coupling', 'smin_block_elec',
            'smin_block_gas', 'smin_block_heat', 'smin_Jr', 'smin_Jr_exactJ',
            'relerr_Jr_closed_vs_generic', 'det_identity_logerr'] + \
    [f'smin_JR_{k}' for k in ABLATION] + [f'smin_JR_{k}_exactJ' for k in ABLATION] + \
    ['max_relerr_JR_closed_vs_generic', 'V5', 'V7', 'Vmin', 'P_EB', 'P_gg', 'p6_bar', 'heat_loss', 'm3-5']


def compact(r):
    if not r['converged']:
        return dict(grid=r['grid'], converged=False)
    d = {k: r.get(k) for k in CSV_KEYS if k in r}
    d['switched'] = '+'.join(str(b) for b in sorted(r['switched']))
    d['V5'], d['V7'] = r['V'][5], r['V'][7]
    d['Vmin'] = min(r['V'].values())
    d['max_relerr_JR_closed_vs_generic'] = max(v for k, v in r.items() if k.startswith('relerr_JR_'))
    d['m3-5'] = r['m'].get('3-5', float('nan'))
    return d


def write_csv(path, rows):
    with open(path, 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_KEYS, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            w.writerow(compact(r))


def s7_blocks(outdir):
    """Block-wise FD / complex-step errors at representative states (numbers for S7)."""
    sys.path.insert(0, os.path.join(HERE, '..', 'tests'))
    from test_s7_fd import blockwise, central_fd, complex_step
    c = make_case('A0')
    states = {}
    m, x, _ = solve_ies(c); states['base'] = (m, x)
    prev, sw = None, {}
    for dS in np.round(np.arange(0, 1.551, 0.05), 3):
        m, x, _ = solve_ies(c, loads_fig2(dS), x_init=prev, switched=sw)
        prev, sw = (m, x), dict(m.switched)
        if dS in (1.25, 1.55):
            states[f'dS{dS}'] = (m, x)
    prev = None
    for d in range(0, 181, 20):
        m, x, _ = solve_ies(c, loads_fig3(c, d), x_init=prev); prev = (m, x)
    states['heat180_reversed'] = prev
    c8 = make_case('A7_mendeley8'); m, x, _ = solve_ies(c8); states['mendeley8'] = (m, x)
    out = {}
    for name, (m, x) in states.items():
        Ja = m.jacobian(x, 'exact'); Jp = m.jacobian(x, 'paper')
        fd = blockwise(m, Ja, central_fd(m, x)); cs = blockwise(m, Ja, complex_step(m, x))
        diff = {}
        for r in ('P', 'Q', 'f', 'phi', 'Ts', 'Tr'):
            for cc in ('th', 'V', 'Pi', 'm', 'Ts', 'Tr'):
                a, b = Jp[m.fs[r], m.xs[cc]], Ja[m.fs[r], m.xs[cc]]
                if a.size:
                    diff[r + cc] = float(np.abs(a - b).max())
        out[name] = dict(dims=m.dims,
                         central_fd={k: dict(err=v[0], norm=v[1]) for k, v in fd.items()},
                         complex_step={k: dict(err=v[0], norm=v[1]) for k, v in cs.items()},
                         max_err_central=max(v[0] for v in fd.values()),
                         max_err_complex=max(v[0] for v in cs.values()),
                         paper_minus_exact_maxabs={k: v for k, v in diff.items() if v > 0},
                         smin_paper=float(np.linalg.svd(Jp, compute_uv=False).min()),
                         smin_exact=float(np.linalg.svd(Ja, compute_uv=False).min()))
    json.dump(out, open(os.path.join(outdir, 's7_blocks.json'), 'w'), indent=1, default=jdefault)
    return out


def mp_export(res_a0, outdir, aset='A0', fname='mp_states.json'):
    """States for the Octave/MATPOWER cross-check: electric V/theta, loads incl. EB, switched
    set, and our electric J blocks (d/dV form) for comparison."""
    pts = []
    for kind in ('fig2', 'fig3'):
        for r in res_a0[kind]['rows']:
            if not r['converged']:
                continue
            g = r['grid']
            if kind == 'fig2' and not np.isclose(g * 10, round(g * 10)):
                continue
            if kind == 'fig3' and int(round(g)) % 20:
                continue
            pts.append(dict(kind=kind, grid=g))
    c = make_case(aset)
    states = []
    for kind in ('fig2', 'fig3'):
        prev, sw = None, {}
        grid = sorted(p['grid'] for p in pts if p['kind'] == kind)
        fine = [r['grid'] for r in res_a0[kind]['rows'] if r['converged']]
        for g in fine:
            lp = loads_fig2(g) if kind == 'fig2' else loads_fig3(c, g)
            m, x, _ = solve_ies(c, lp, x_init=prev, switched=sw)
            prev, sw = (m, x), dict(m.switched)
            if g in grid:
                s = m.summary(x)
                Jp = m.jacobian(x, 'paper')
                B = blocks(m, Jp)
                Pd = m.Pd.copy(); Pd[m.ieb] += s['P_EB']
                states.append(dict(kind=kind, grid=g, Vm=[s['V'][b] for b in m.bus_ids],
                                   Va_deg=[s['theta_deg'][b] for b in m.bus_ids], Pd=Pd.tolist(), Qd=m.Qd.tolist(),
                                   Pg=[m.Pg[m.bidx[2]], m.Pg[m.bidx[3]]], Vset=m.Vset.tolist(),
                                   switched=[int(b) for b in sorted(s['switched'])],
                                   Qfix=[float(s['switched'][b]) for b in sorted(s['switched'])],
                                   pvpq=[m.bus_ids[i] for i in m.pvpq], pq=[m.bus_ids[i] for i in m.pq],
                                   JPth=B['Pth'].tolist(), JPV=B['PV'].tolist(), JQth=B['Qth'].tolist(),
                                   JQV=B['QV'].tolist(), P_gg=s['P_gg'], Qg=s['Qg']))
    json.dump(dict(states=states), open(os.path.join(outdir, fname), 'w'), default=jdefault)
    return len(states)


def main():
    outdir = sys.argv[1]
    quick = '--quick' in sys.argv
    only = [a for a in sys.argv[2:] if not a.startswith('--')]
    os.makedirs(outdir, exist_ok=True)
    t0 = time.time()
    meta = dict(python=platform.python_version(), numpy=np.__version__, host=platform.node(),
                started=time.strftime('%Y-%m-%d %H:%M:%S'))
    g2 = np.round(np.arange(0, 2.0001, 0.05 if quick else 0.01), 4)
    g3 = np.round(np.arange(0, 300.0001, 10 if quick else 2), 4)
    results = {}
    for name in (only or ASETS):
        d = os.path.join(outdir, name)
        os.makedirs(d, exist_ok=True)
        c = make_case(name)
        json.dump(dict(label=c.label, deviations=c.deviations, assumptions=c.assumptions, meta=c.meta,
                       gas_pref=c.gas_pref, gas_pipes=c.gas_pipes, heat_pipes=c.heat_pipes,
                       pv_gen=c.pv_gen, eb=c.eb, chp=c.chp, gb=c.gb, gg=c.gg, ghv=c.ghv),
                  open(os.path.join(d, 'case.json'), 'w'), indent=1, default=jdefault)
        res = {}
        for kind, grid, tol in (('fig2', g2, 1e-4), ('fig3', g3, 0.01)):
            r = ramp(c, kind, grid, bisect_tol=tol)
            json.dump(r, open(os.path.join(d, f'{kind}.json'), 'w'), default=jdefault)
            write_csv(os.path.join(d, f'{kind}.csv'), r['rows'])
            res[kind] = r
            nconv = sum(x['converged'] for x in r['rows'])
            print(f'{name} {kind}: {nconv}/{len(r["rows"])} converged, last {r.get("last_converged_grid")}, '
                  f'{r["wall_s"]:.1f}s', flush=True)
        results[name] = res
    if not only or 'A0' in only:
        s7 = s7_blocks(outdir)
        print('S7 max errors', {k: (v['max_err_central'], v['max_err_complex']) for k, v in s7.items()})
        n = mp_export(results['A0'], outdir)
        print('exported', n, 'states for MATPOWER')
    meta['wall_s'] = time.time() - t0
    json.dump(meta, open(os.path.join(outdir, 'run_meta.json'), 'w'), indent=1)
    print('done', meta['wall_s'])


if __name__ == '__main__':
    main()
