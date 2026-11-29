"""Load-ramp drivers for Figs. 2-4, assumption sets, failure diagnosis."""
from __future__ import annotations

import importlib.util
import os
import time

import numpy as np

from .case import A0P_ALIASES, A0P_LABEL, build_case1, heat_ramp_nodes
from .independent import gas_limit, gas_tree, heat_sequential
from .reduced import ABLATION, indices, smin
from .solver import NotConverged, calibrate_lamL, solve_ies

PSI2BAR = 0.0689476
KCF2MM3 = 28.316846592e-6       # kcf -> million m3
COSPHI7 = 100 / np.hypot(100, 35)
SINPHI7 = 35 / np.hypot(100, 35)

# ------------------------------------------------------------------- paper targets
# spec section 9 (digitised, +-0.05 on the 0-7 axis)
PAPER = dict(
    fig2_dS=[0, .2, .4, .6, .8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0],
    fig2_J100=[3.00, 3.00, 2.99, 2.98, 2.97, 1.88, 1.79, 1.68, 1.59, 1.49, 0.0],
    fig2_Jr=[6.13, 6.12, 6.06, 5.97, 5.86, 0.86, 0.80, 0.75, 0.69, 0.40, 0.0],
    fig2_JR=[3.86, 3.71, 3.52, 3.31, 3.12, 0.50, 0.46, 0.41, 0.36, 0.20, 0.0],
    fig3_dPhi=[0, 40, 80, 120, 160, 200, 240, 280],
    fig3_J100=[3.00, 2.77, 2.58, 2.48, 2.36, 2.24, 2.12, 0.10],
    fig3_Jr=[6.13, 6.10, 6.02, 2.46, 2.31, 2.02, 1.53, 0.02],
    fig3_JR=[3.86, 3.47, 3.07, 0.98, 0.79, 0.58, 0.36, 0.0],
    fig4_V5={0: 1.00, 260: 0.86, 280: 0.79},
    fig4_PEB={0: 95.3, 280: 377.1, 'fig_280': 352.0},
    fig4_p6_bar={0: 10.55, 120: 10.37, 140: 10.35, 160: 10.28, 280: 10.0},
)

# 'A0' is the frozen base set A0′ (label 'A0′'); the key stays ASCII because it names output directories.
ASETS = {
    'A0': dict(),
    'A1_gascal': dict(gascal=True),
    'A2_eta095': dict(eta_eb=0.95),
    'A3_pg869_ghv1037': dict(pg3=110 / 1.266, ghv=1.037),
    'A4_qmax35': dict(qmax_pv=35.0),
    'A5_ramp_node7': dict(ramp='node7'),
    'A6_ramp_node6': dict(ramp='node6'),
    'A7_mendeley8': dict(heat_topology='mendeley8'),
    'A8_compC50': dict(comp_C=50.6),
    'A9_VdV': dict(vscale=True),
    'A10_vset_case9': dict(vset=(1.0, 1.0, 1.0)),
    'A11_gascal_qmax35': dict(gascal=True, qmax_pv=35.0),
    'A12_gascal_eta095': dict(gascal=True, eta_eb=0.95),
}

BUILD_KEYS = ('eta_eb', 'pg3', 'qmax_pv', 'ghv', 'heat_topology', 'well2_node', 'comp_C', 'p_ref')
ASET_ALIASES = {A0P_LABEL: 'A0', **{a: 'A0' for a in A0P_ALIASES}}     # 'A0′', 'A0p' -> 'A0'


def aset_key(name):
    """ASETS key of an assumption-set name or alias ('A0′' and 'A0p' -> 'A0')."""
    return ASET_ALIASES.get(name, name)


def make_case(name, spec=None):
    """Build an assumption set; every set except A0′ (key 'A0') is a derived case."""
    name = aset_key(name)
    spec = dict(ASETS[name] if spec is None else spec)
    kw = {k: spec[k] for k in BUILD_KEYS if k in spec}
    c = build_case1(**kw)
    c.label = A0P_LABEL if name == 'A0' and spec == {} else f'derived:{name}'
    if 'vset' in spec:
        for b in c.buses:
            if b['id'] in (1, 2, 3):
                b['Vset'] = spec['vset'][[1, 2, 3].index(b['id'])]
        c.log('A-E1v', spec['vset'], 'DERIVED: generator voltage set points replaced (MATPOWER case9).',
              'sensitivity')
    calibrate_lamL(c)
    if spec.get('gascal'):
        gas_calibrate(c, ramp=spec.get('ramp', 'split'))
    c.meta['aset'] = name
    c.meta['ramp'] = spec.get('ramp', 'split')
    c.meta['vscale'] = bool(spec.get('vscale', False))
    return c


def gas_calibrate(c, ramp='split', targets=((0.0, 10.55), (160.0, 10.28))):
    """DERIVED gas set: reference pressure and a uniform pipe-C scale (compressor excluded)
    chosen so that p6 matches the Fig.4 readings at dPhi = 0 and 160 MW (spec 9).
    P_GG at those points comes from the unified model (gas does not feed back)."""
    from scipy.optimize import fsolve
    w = heat_ramp_nodes(c, ramp)
    Pgg = []
    prev, sw = None, {}
    for dphi, _ in targets:
        for d in np.linspace(0, dphi, int(dphi // 10) + 2)[1:] if dphi > 0 else [0.0]:
            m, x, _ = solve_ies(c, dict(dheat={k: v * d for k, v in w.items()}), x_init=prev, switched=sw)
            prev, sw = (m, x), dict(m.switched)
        Pgg.append(m.summary(x)['P_gg'])
    C0 = [e['C'] for e in c.gas_pipes]

    def apply(v):
        c.gas_pref = v[0]
        for e, c0 in zip(c.gas_pipes, C0):
            e['C'] = c0 * (1.0 if e.get('compressor') else v[1])

    def res(v):
        apply(v)
        out = []
        for P, (_, tgt) in zip(Pgg, targets):
            g = gas_tree(c, P)
            out.append((g['p'][6] * PSI2BAR - tgt) if g else 10.0)
        return out
    sol = fsolve(res, [125.0, 3.0], xtol=1e-12)
    apply(sol)
    c.log('A-G3cal', dict(p_ref=float(sol[0]), C_scale=float(sol[1]), P_GG=Pgg, targets=targets),
          'DERIVED: gas reference pressure and uniform pipe-C scale calibrated to the Fig.4 p6 '
          'readings at 0 and 160 MW (not an independent validation of the gas side).',
          'spec 9 Fig.4 readings')
    return sol


def loads_fig2(dS):
    return dict(dPd={7: 100 * dS * COSPHI7}, dQd={7: 100 * dS * SINPHI7})


def loads_fig3(c, dphi):
    w = heat_ramp_nodes(c, c.meta.get('ramp', 'split'))
    return dict(dheat={k: v * dphi for k, v in w.items()})


def _legacy_e1():
    p = os.path.join(os.path.dirname(__file__), '..', 'legacy_e1e2', 'e1_case9_jr.py')
    spec = importlib.util.spec_from_file_location('e1_legacy', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def unit_variants(model, x, J):
    """sigma_min(J) under alternative gas units and of the diagonal sub-blocks."""
    out = {}
    nx = J.shape[0]
    dr = np.ones(nx); dc = np.ones(nx)
    dr[model.fs['f']] = KCF2MM3          # rows in Mm3/h
    dc[model.xs['Pi']] = 1.0 / PSI2BAR    # columns per bar
    out['smin_J_U1_Mm3h_bar'] = smin(dr[:, None] * J * dc[None, :])
    dr = np.ones(nx); dc = np.ones(nx)
    gb = abs(model.gas_demand(model.summary(x)['P_gg']).sum())
    dr[model.fs['f']] = 1.0 / gb
    dc[model.xs['Pi']] = model.c.gas_pref
    out['smin_J_U2_gas_pu'] = smin(dr[:, None] * J * dc[None, :])
    for name, rows, cols in (('elec', ['P', 'Q'], ['th', 'V']), ('gas', ['f'], ['Pi']),
                             ('heat', ['phi', 'Ts', 'Tr'], ['m', 'Ts', 'Tr'])):
        r = np.concatenate([np.arange(model.fs[k].start, model.fs[k].stop) for k in rows])
        cc = np.concatenate([np.arange(model.xs[k].start, model.xs[k].stop) for k in cols])
        out[f'smin_block_{name}'] = smin(J[np.ix_(r, cc)])
    J0 = J.copy()
    J0[model.fs['f'], model.xs['th']] = 0
    J0[model.fs['f'], model.xs['V']] = 0
    out['smin_J_no_fth_coupling'] = smin(J0)
    U, S, Vt = np.linalg.svd(J)
    v, u = Vt[-1], U[:, -1]
    out['svmin_state_share'] = {k: float(np.sum(v[s] ** 2)) for k, s in model.xs.items()}
    out['svmin_eq_share'] = {k: float(np.sum(u[s] ** 2)) for k, s in model.fs.items()}
    return out


def point_record(model, x, info, grid, ablation=ABLATION):
    s = model.summary(x)
    r = dict(grid=float(grid), converged=True, iters=info['iters'], events=info.get('events', []),
             dims=dict(model.dims), n_Jr=len(model.pq), pv=s['pv'], switched=s['switched'],
             V=s['V'], Qg=s['Qg'], P_gg=s['P_gg'], P_EB=s['P_EB'], phi_slack=s['phi_slack'],
             heat_loss=s['heat_loss'], p_psia=s['p_psia'], p6_bar=s['p_psia'][6] * PSI2BAR,
             m=s['m'], Ts=s['Ts'], Tr=s['Tr'], gas_flow=s['gas_flow'])
    r.update(indices(model, x, ablation))
    Jp = model.jacobian(x, 'paper')
    r.update(unit_variants(model, x, Jp))
    return r


def ramp(c, kind, grid, max_fail=3, substeps=5, ablation=ABLATION, bisect_tol=None):
    """Warm-started continuation along `grid` with PV->PQ switching (A-S1).
    On a failed point the step is subdivided (2..2^substeps); after the first genuine
    failure the last convergent load is refined by bisection."""
    vscale = c.meta.get('vscale', False)
    lf = (lambda g: loads_fig2(g)) if kind == 'fig2' else (lambda g: loads_fig3(c, g))
    rows, prev, sw, gprev, nfail = [], None, {}, None, 0
    first_fail = None
    t0 = time.time()
    for g in grid:
        ok = False
        tried = [1] + [2 ** k for k in range(1, substeps + 1)] if gprev is not None else [1]
        for nsub in tried:
            try:
                pm, sws = prev, dict(sw)
                pts = [g] if nsub == 1 else list(np.linspace(gprev, g, nsub + 1)[1:])
                for gg in pts:
                    m, x, info = solve_ies(c, lf(gg), x_init=pm, switched=sws, vscale=vscale)
                    pm, sws = (m, x), dict(m.switched)
                ok = True
                info['substeps'] = nsub
                break
            except (NotConverged, np.linalg.LinAlgError, FloatingPointError) as e:
                err = str(e)
        if ok:
            prev, sw, gprev = (m, x), dict(m.switched), g
            rows.append(point_record(m, x, info, g, ablation))
            nfail = 0
        else:
            rows.append(dict(grid=float(g), converged=False, error=err))
            if first_fail is None:
                first_fail = g
            nfail += 1
            if nfail >= max_fail:
                break
    out = dict(kind=kind, aset=c.meta.get('aset'), label=c.label, rows=rows, wall_s=time.time() - t0)
    conv = [r for r in rows if r['converged']]
    if first_fail is not None and conv:
        last = max(r['grid'] for r in conv if r['grid'] < first_fail)
        out['last_converged_grid'] = last
        out['first_failed_grid'] = first_fail
        if bisect_tol:
            out['nose_bisect'] = bisect_limit(c, kind, last, first_fail, bisect_tol, rows, vscale)
            out['failure_diagnosis'] = diagnose(c, kind, out['nose_bisect']['lo'], out['nose_bisect']['hi'])
    return out


def bisect_limit(c, kind, lo, hi, tol, rows, vscale):
    lf = (lambda g: loads_fig2(g)) if kind == 'fig2' else (lambda g: loads_fig3(c, g))
    # restart continuation from the converged point at lo
    m0 = None
    prev, sw = None, {}
    seq = [r['grid'] for r in rows if r['converged'] and r['grid'] <= lo]
    for g in seq:
        m, x, _ = solve_ies(c, lf(g), x_init=prev, switched=sw, vscale=vscale)
        prev, sw = (m, x), dict(m.switched)
    base = prev
    while hi - lo > tol:
        mid = 0.5 * (lo + hi)
        try:
            pm, sws = base, dict(base[0].switched)
            for gg in np.linspace(lo, mid, 5)[1:]:
                m, x, _ = solve_ies(c, lf(gg), x_init=pm, switched=sws, vscale=vscale)
                pm, sws = (m, x), dict(m.switched)
            lo, base = mid, pm
        except (NotConverged, np.linalg.LinAlgError):
            hi = mid
    m, x = base
    from .reduced import indices as _ix
    ix = _ix(m, x, {'a_PQ_only': ABLATION['a_PQ_only']}, with_closed=False)
    s = m.summary(x)
    return dict(lo=lo, hi=hi, smin_Jr=ix['smin_Jr'], smin_JR_a=ix['smin_JR_a_PQ_only'],
                smin_J_paper=ix['smin_J_paper'], V=s['V'], P_gg=s['P_gg'], p6_bar=s['p_psia'][6] * PSI2BAR,
                switched=s['switched'])


def diagnose(c, kind, lo, hi):
    """Which subsystem fails just beyond the last convergent load?  Electric-only solve
    with the legacy E1 power flow (independent code, EB power from heat_sequential), then
    the gas tree at the resulting P_GG."""
    out = {}
    try:
        e1 = _legacy_e1()
    except Exception as e:      # pragma: no cover
        return dict(error=f'legacy e1 import failed: {e}')
    g = hi
    if kind == 'fig2':
        dheat = None
        lp = loads_fig2(g)
    else:
        lp = loads_fig3(c, g)
        dheat = lp['dheat']
    if len(c.heat_pipes) != len(c.heat_nodes) - 1:
        return dict(grid=g, verdict='undetermined (meshed heat network: no independent heat solver)')
    h = heat_sequential(c, dheat)
    P_EB = h['P_EB']
    N = 9
    Pd = np.array([e1.bus[i + 1][1] for i in range(N)]) / 100
    Qd = np.array([e1.bus[i + 1][2] for i in range(N)]) / 100
    Pd[4] += P_EB / 100
    for b, v in lp.get('dPd', {}).items():
        Pd[b - 1] += v / 100
    for b, v in lp.get('dQd', {}).items():
        Qd[b - 1] += v / 100
    qmax = {1: c.pv_gen[2]['Qmax'] / 100, 2: c.pv_gen[3]['Qmax'] / 100}
    vset_ok = all(abs(b['Vset'] - e1.bus[b['id']][3]) < 1e-12 for b in c.buses if b['id'] <= 3)
    res = e1.solve_pf(Pd, Qd, {1: c.pv_gen[2]['Pg'] / 100, 2: c.pv_gen[3]['Pg'] / 100}, qmax) if vset_ok else None
    out['grid'] = g
    out['P_EB'] = P_EB
    out['legacy_vset_compatible'] = vset_ok
    if res is None:
        out['electric_only'] = 'not converged' if vset_ok else 'not run'
        out['verdict'] = 'electric power flow fails (voltage collapse / no PF solution)' if vset_ok else 'undetermined'
    else:
        Pgg = float(res['S'].real[0] * 100)
        out['electric_only'] = dict(P_gg=Pgg, Vmin=float(np.abs(res['V']).min()), pv=[i + 1 for i in res['pv']])
        gt = gas_tree(c, Pgg) if len(c.gas_pipes) == len(c.gas_nodes) - 1 else None
        out['gas_limit_P_gg'] = gas_limit(c)
        out['gas_feasible'] = gt is not None
        out['verdict'] = ('gas network infeasible (Weymouth p^2 < 0) while electric PF converges'
                          if gt is None else 'both sub-networks solvable separately: unified Newton failure '
                          '(near-singular coupled J / step control)')
    return out
