"""Simultaneous signed-flow, pressure and temperature Newton method.

All derivatives are analytic on each open flow-sign region. At reversal the
upwind mixing stencil is rebuilt. No reference-solver routines are used.
"""
import time
import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import spsolve
from iescore.thermal import active_network, assemble_result, check_result


class Equations:
    def __init__(self, net):
        self.net = net
        self.na, self.pa = active_network(net)
        self.nodes = np.flatnonzero(self.na)
        self.pipes = np.flatnonzero(self.pa)
        self.n = len(self.nodes)
        self.e = len(self.pipes)
        loc = np.full(net.n, -1, int)
        loc[self.nodes] = np.arange(self.n)
        self.f, self.t = loc[net.fn[self.pipes]], loc[net.tn[self.pipes]]
        self.slack = loc[net.slack]
        self.ns = np.flatnonzero(np.arange(self.n) != self.slack)
        self.roles = net.roles()[self.nodes]
        self.K = net.K()[self.pipes]
        self.d = net.decay()[self.pipes] / net.mass_factor
        self.A = sp.csr_matrix((np.r_[-np.ones(self.e), np.ones(self.e)],
                               (np.r_[self.f, self.t], np.tile(np.arange(self.e), 2))), shape=(self.n, self.e))
        self.B = -self.A[self.ns].T
        self.b = self.e + self.n - 1
        self.size = self.b + 2*self.n

    def withdrawals(self, S, R):
        net = self.net
        q = np.zeros(self.n)
        ds, dr = q.copy(), q.copy()
        ld, sc = self.roles == 1, self.roles == 2
        q[ld] = net.phi[self.nodes[ld]] * 1000/(net.cp*net.s*(S[ld]-net.To))
        q[sc] = net.phi[self.nodes[sc]] * 1000/(net.cp*net.s*(net.Ts_set-R[sc]))
        ds[ld] = -q[ld]/(S[ld]-net.To)
        dr[sc] = q[sc]/(net.Ts_set-R[sc])
        return q, ds, dr

    def evaluate(self, x, jac=True):
        net, e, n, b = self.net, self.e, self.n, self.b
        m, p, S, R = x[:e], x[e:b], x[b:b+n], x[b+n:]
        q, qs, qr = self.withdrawals(S, R)
        w = np.abs(m)
        sg = np.where(m >= 0, 1., -1.)
        up, dn = np.where(m >= 0, self.f, self.t), np.where(m >= 0, self.t, self.f)
        h = np.exp(-self.d/np.maximum(w, 1e-300))
        wh = w*h
        # d(w exp(-d/w))/dm has a zero limit at zero flow.
        dh = sg*h*(1+self.d/np.maximum(w, 1e-300))
        win = np.bincount(dn, weights=w, minlength=n)
        rin = np.bincount(up, weights=w, minlength=n)
        inj = np.where(self.roles == 2, np.maximum(-q, 0), 0.)
        ql = np.where((self.roles == 1) & (net.load_return == 'mix'), np.maximum(q, 0), 0.)
        ts, tr = S-net.Ta, R-net.Ta
        cs = np.bincount(dn, weights=wh*ts[up], minlength=n) + inj*(net.Ts_set-net.Ta)
        cr = np.bincount(up, weights=wh*tr[dn], minlength=n) + ql*(net.To-net.Ta)
        ws, wr = win+inj, rin+ql
        safe_s, safe_r = np.maximum(ws, 1e-300), np.maximum(wr, 1e-300)
        vs, vr = cs/safe_s, cr/safe_r
        Fs, Fr = ts-vs, tr-vr
        pins = (self.roles == 3) | (ws == 0)
        pinr = ((self.roles == 1) & (net.load_return == 'fixed')) | ((self.roles == 3) & (rin == 0)) | (wr == 0)
        Fs[pins] = S[pins]-net.Ts_set
        Fr[pinr] = R[pinr]-net.To
        if pinr[self.slack] and net.sink_slack_Tr is not None:
            Fr[self.slack] = R[self.slack]-net.sink_slack_Tr
        F = np.r_[self.A[self.ns] @ m-q[self.ns], self.B @ p-self.K*m*w, Fs, Fr]
        if not jac:
            return F
        # Temperature rows include the derivatives of the mixing denominator.
        sm = sp.coo_matrix(((sg*vs[dn]-dh*ts[up])/safe_s[dn], (dn, np.arange(e))), shape=(n,e)).tocsr()
        rm = sp.coo_matrix(((sg*vr[up]-dh*tr[dn])/safe_r[up], (up, np.arange(e))), shape=(n,e)).tocsr()
        ss = sp.eye(n)-sp.coo_matrix((wh/safe_s[dn], (dn,up)), shape=(n,n)).tocsr()
        rr = sp.eye(n)-sp.coo_matrix((wh/safe_r[up], (up,dn)), shape=(n,n)).tocsr()
        sr = sp.diags(np.where(inj > 0, qr*((net.Ts_set-net.Ta)-vs)/safe_s, 0.))
        rs = sp.diags(np.where(ql > 0, -qs*((net.To-net.Ta)-vr)/safe_r, 0.))
        D_s, D_r = sp.diags((~pins).astype(float)), sp.diags((~pinr).astype(float))
        sm, rm = D_s@sm, D_r@rm
        ss, rr = D_s@ss+sp.diags(pins.astype(float)), D_r@rr+sp.diags(pinr.astype(float))
        sr, rs = D_s@sr, D_r@rs
        J = sp.bmat([[self.A[self.ns], None, -sp.diags(qs).tocsr()[self.ns], -sp.diags(qr).tocsr()[self.ns]],
                     [-sp.diags(2*self.K*w), self.B, None, None],
                     [sm, sp.csr_matrix((n,n-1)), ss, sr],
                     [rm, sp.csr_matrix((n,n-1)), rs, rr]], format='csc')
        return F, J

    def initial(self, opts, warm):
        net, n, e, b = self.net, self.n, self.e, self.b
        S, R = np.full(n, net.Ts_set), np.full(n, net.To)
        if warm is not None:
            for key, a in [('Ts', S), ('Tr', R)]:
                if key in warm:
                    v = np.asarray(warm[key])[self.nodes]
                    a[:] = np.where(np.isfinite(v), v, a)
        q, _, _ = self.withdrawals(S, R)
        # A linear resistive network supplies only an initial state, not a
        # hydraulic solution. All subsequent steps solve the coupled equations.
        J0 = sp.bmat([[self.A[self.ns], None], [-sp.diags(self.K*opts.m_init), self.B]], format='csc')
        z = spsolve(J0, np.r_[q[self.ns], np.zeros(e)])
        return np.r_[z, S, R]

    def result(self, x, it, solves, wall, message, flags):
        net, e, n, b = self.net, self.e, self.n, self.b
        m = np.zeros(net.m); m[self.pipes] = x[:e]
        p = np.full(net.n, np.nan); p[self.nodes] = 0.; p[self.nodes[self.ns]] = x[e:b]
        S = np.full(net.n, np.nan); S[self.nodes] = x[b:b+n]
        R = np.full(net.n, np.nan); R[self.nodes] = x[b+n:]
        flags.update(linear_solves=solves, jacobian='analytic')
        return assemble_result(net,m,p,S,R,self.na,self.pa,converged=False,outer_iterations=it,
                               newton_iterations=it,wall_s=wall,message=message,flags=flags,solver='unified')


class UnifiedNewtonSolver:
    name = 'unified'
    # A bounded-growth safeguard permits crossing a flow-reversal kink.
    # Strict monotonic decrease can trap Newton at m=0 in upwind equations.
    line_search = True
    finite_difference = False

    def solve(self, net, opts, warm=None):
        start = time.perf_counter()
        eq = Equations(net)
        x = eq.initial(opts, warm)
        solves, ls_count, total = 1, 0, 0
        attempts = []
        best, best_norm = x.copy(), np.inf
        last_message = 'Newton iteration limit'

        def evaluate_norm(F, scales):
            return float(np.max(np.abs(F)*scales, initial=0.))

        # First use the cold simultaneous Newton trajectory. If a small-flow
        # attenuation transition traps it in a cycle, restart the *same* full
        # system with signed seeds at the pipe's intrinsic decay scale (where
        # exp(-d/|m|) changes appreciably). No powers or model data are changed.
        seeds = [None, 1., -1., 2., -2., .5, -.5]
        restart_base = restart_edge = None
        successful = False
        for attempt, factor in enumerate(seeds):
            if factor is not None:
                x = restart_base.copy()
                x[restart_edge] = factor*eq.d[restart_edge]
            local_best, local_norm = x.copy(), np.inf
            local_steps = 0
            limit = max(25, opts.max_newton//2) if attempt == 0 else 20
            for _ in range(limit+1):
                F, J = eq.evaluate(x)
                lawscale = max(float(np.max(eq.K*x[:eq.e]**2, initial=0.)), 1.)
                scales = np.r_[np.ones(eq.n-1), np.full(eq.e, 1/lawscale), np.ones(2*eq.n)]
                norm = evaluate_norm(F, scales)
                if norm < local_norm:
                    local_best, local_norm = x.copy(), norm
                if norm < best_norm:
                    best, best_norm = x.copy(), norm
                if (np.max(np.abs(F[:eq.n-1]), initial=0) <= min(opts.tol_q, 1e-11)
                    and np.max(np.abs(F[eq.n-1:eq.b]), initial=0)/lawscale <= opts.tol_hyd_law_rel
                    and np.max(np.abs(F[eq.b:]), initial=0) <= min(opts.tol_T, 1e-11)):
                    successful = True
                    last_message = ''
                    break
                if not np.isfinite(norm) or local_steps == limit:
                    break
                if self.finite_difference:
                    columns = []
                    for j in range(eq.size):
                        step = 1e-5*max(1.,abs(x[j]))
                        xp, xm = x.copy(), x.copy()
                        xp[j] += step; xm[j] -= step
                        columns.append((eq.evaluate(xp,False)-eq.evaluate(xm,False))/(2*step))
                    J = sp.csc_matrix(np.array(columns).T)
                dx = spsolve(sp.diags(scales)@J, -scales*F)
                solves += 1
                local_steps += 1
                total += 1
                if not np.all(np.isfinite(dx)):
                    last_message = 'Nonfinite Newton step'
                    break
                step = 1.
                for ls in range(35 if self.line_search else 1):
                    trial = x+step*dx
                    Ft = eq.evaluate(trial, False)
                    # Permit finite residual growth to cross an upwind kink;
                    # backtrack only on an excursion of two orders of magnitude.
                    if np.all(np.isfinite(Ft)) and evaluate_norm(Ft, scales) <= 100.0*norm:
                        break
                    if not self.line_search:
                        break
                    step *= .5
                ls_count += ls
                x = trial
            attempts.append(dict(level=attempt, anderson=None, relax=None, converged=successful,
                                 outer_iterations=local_steps, newton_iterations=local_steps,
                                 message='' if successful else last_message))
            if successful:
                break
            if attempt == 0:
                restart_base = local_best.copy()
                # The smallest |m|/d has the greatest attenuation sensitivity.
                eligible = eq.d > 0
                if not np.any(eligible):
                    break
                ratios = np.where(eligible, np.abs(restart_base[:eq.e])/np.maximum(eq.d,1e-300), np.inf)
                restart_edge = int(np.argmin(ratios))
        if not successful:
            x = best
        flags = {'line_search_steps':ls_count, 'restart_attempts':len(attempts)-1,
                 'globalization':'bounded-growth backtracking; signed decay-scale restarts'}
        res = eq.result(x, total, solves, time.perf_counter()-start, last_message, flags)
        if self.finite_difference:
            res.flags['jacobian'] = 'finite_difference'
        check = check_result(net,res,tol_mass=1e-9,tol_law_rel=1e-11,tol_T=1e-9)
        res.converged = bool(successful and check['ok'])
        if not res.converged and not res.message:
            res.message = 'Conformance check failed'
        attempts[-1]['converged'] = res.converged
        attempts[-1]['message'] = res.message
        res.ladder = dict(solver=self.name, applicable=True, enabled=True, used=len(attempts)>1,
                          level=len(attempts)-1 if res.converged else None,
                          strategy='cold Newton' if len(attempts)==1 else 'signed decay-scale restart',
                          n_attempts=len(attempts), outer_iterations_total=total, attempts=attempts)
        return res


def make_solver():
    return UnifiedNewtonSolver()
