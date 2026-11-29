"""Unified Newton solver with PV->PQ switching on Q limits (assumption A-S1)."""
from __future__ import annotations

import numpy as np

from .model import Model


class NotConverged(RuntimeError):
    pass


def newton(model, x0, maxit=50, jac_kind='exact', damping='auto'):
    """Full Newton on the unified F(x)=0.  damping='auto': plain (undamped) Newton first,
    then a backtracking line search on the block-scaled max-norm if the plain iteration
    fails (the max-norm is a poor merit function across flow reversals)."""
    if damping == 'auto':
        try:
            return _newton(model, x0, 30, jac_kind, False)
        except NotConverged as e1:
            x, info = _newton(model, x0, maxit, jac_kind, True)
            info['undamped_failed'] = str(e1)
            return x, info
    return _newton(model, x0, maxit, jac_kind, bool(damping))


def _newton(model, x0, maxit, jac_kind, damping):
    x = np.array(x0, float)
    hist = []
    F = model.residual(x)
    nrm = model.scaled_norm(F)
    for it in range(maxit):
        hist.append(nrm)
        if not np.isfinite(nrm):
            raise NotConverged(f'non-finite residual at it {it}')
        if nrm < 1.0:
            return x, dict(iters=it, hist=hist, converged=True, damped=damping)
        J = model.jacobian(x, jac_kind)
        try:
            dx = -np.linalg.solve(J, F)
        except np.linalg.LinAlgError as e:
            raise NotConverged(f'singular J at it {it}: {e}')
        if not np.all(np.isfinite(dx)):
            raise NotConverged(f'non-finite step at it {it}')
        alpha = 1.0
        while True:
            xn = x + alpha * dx
            Fn = model.residual(xn)
            nn = model.scaled_norm(Fn)
            if not damping or (np.isfinite(nn) and nn < max(nrm, 1.0) * (1 - 1e-4 * alpha)) or alpha < 1e-3:
                break
            alpha *= 0.5
        if damping and alpha < 1e-3 and not (np.isfinite(nn) and nn < nrm):
            raise NotConverged(f'line search failed at it {it} (|F|={nrm:.3e})')
        x, F, nrm = xn, Fn, nn
    hist.append(nrm)
    if nrm < 1.0:
        return x, dict(iters=maxit, hist=hist, converged=True, damped=damping)
    raise NotConverged(f'maxit reached |F|scaled={nrm:.3e}')


def map_state(old_model, x_old, new_model):
    """Carry a converged state over to a model with a different PV/PQ set."""
    x = new_model.x0()
    th, Vm, P, Q = old_model.elec(x_old)
    x[new_model.xs['th']] = th[new_model.pvpq]
    x[new_model.xs['V']] = Vm[new_model.pq]
    for k in ('Pi', 'm', 'Ts', 'Tr'):
        x[new_model.xs[k]] = x_old[old_model.xs[k]]
    return x


def solve_ies(case, loads=None, x_init=None, switched=None, vscale=False, jac_kind='exact',
              max_outer=6, qtol=1e-6):
    """Solve the unified IES with outer PV->PQ loop.

    loads: dict(dPd={bus: MW}, dQd={bus: Mvar}, dheat={node: MW}).
    x_init: (model, x) of a previous converged point (warm start) or None.
    switched: initial switched set (carried along the ramp; no back-switch, A-S1).
    """
    loads = loads or {}
    sw = dict(switched or {})
    events = []
    prev = x_init
    for outer in range(max_outer):
        m = Model(case, switched=sw, vscale=vscale, mix='flow')
        m.set_loads(**loads)
        x0 = map_state(prev[0], prev[1], m) if prev is not None else m.x0()
        x, info = newton(m, x0, jac_kind=jac_kind)
        m.set_mix('honglin')
        info['resid_honglin_scaled'] = m.scaled_norm(m.residual(x))
        s = m.summary(x)
        viol = {}
        for b, g in case.pv_gen.items():
            if b in sw:
                continue
            q = s['Qg'][b]
            if q > g['Qmax'] + qtol:
                viol[b] = g['Qmax']
            elif q < g['Qmin'] - qtol:
                viol[b] = g['Qmin']
        if not viol:
            info.update(outer=outer, events=events)
            return m, x, info
        events.append(dict(outer=outer, switched=dict(viol), Qg={b: s['Qg'][b] for b in viol}))
        sw.update(viol)
        prev = (m, x)
    raise NotConverged('PV->PQ outer loop did not settle')


def calibrate_lamL(case, target_P_EB=95.3, lo=0.0, hi=0.05):
    """A-H3: uniform LamL (MW/K) such that the base-point EB power equals target.
    The heat side does not depend on electric/gas states (EB is the heat slack), so the
    calibration uses the full model at the base loads and bisects LamL."""
    from scipy.optimize import brentq

    def peb(L):
        c = case.copy()
        for p in c.heat_pipes:
            p['LamL'] = L
        m, x, _ = solve_ies(c)
        return m.summary(x)['P_EB'] - target_P_EB
    f_lo = peb(lo)
    if f_lo > 0:
        raise ValueError(f'P_EB already {f_lo + target_P_EB:.3f} MW without losses')
    L = brentq(peb, lo, hi, xtol=1e-14, rtol=1e-13)
    for p in case.heat_pipes:
        p['LamL'] = L
    case.assumptions['A-H3']['value']['LamL'] = L
    return L
