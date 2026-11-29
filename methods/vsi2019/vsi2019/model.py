"""Unified electric-gas-heat steady-state model of the 2019 paper (eqs. 1-18).

State      x = [theta (non-ref buses), V (PQ buses), Pi (non-ref gas nodes),
                m (heat pipes), Ts (non-source heat nodes), Tr (non-source heat nodes)]
Equations  F = [dP (non-ref buses), dQ (PQ buses), df (non-ref gas nodes),
                dphi (non-slack heat nodes) + dsigma (loops), dTs, dTr]
Residual convention F = calc(x) - spec(x)  (so J = dF/dx).  Row/column sign changes do
not change singular values.  Units: electric p.u. (100 MVA), gas kcf/h and psia, heat MW,
kg/s, degC.  The residual is complex-step safe (branch decisions use real parts).

Heat-network conventions (spec 2.3, Liu 2016 / Honglin main.m):
* one mass flow per pipe, signed w.r.t. the nominal from->to direction;
* Ts, Tr are states only at non-source nodes; source Ts = Ts_src (known); source Tr
  (incl. the slack) is the mixing of the return inflows, eliminated as an explicit
  function of (m, Tr_nonsource) ("not a state");
* dphi_i = Cp*mq_i*(Ts_i - Tr*_i) - phi_src_i + phi_load_i with mq_i = net outflow of
  node i into the pipes, Tr* = To (load), Tr state (junction), mixed Tr (source);
* supply/return mixing rows follow Honglin: >= 2 inflows -> sum(m)*T_i - sum(m*FA*T_from),
  single inflow -> T_i - FA*T_from, terminal load (return) -> Tr_i - To  (T measured
  from Ta);
* the EB on the heat slack: P_EB = Cp*mq_slack*(Ts_src - Tr_slack)/eta, a load at its bus.
"""
from __future__ import annotations

import numpy as np

TOL = dict(P=1e-10, Q=1e-10, f=1e-7, phi=1e-9, Ts=1e-9, Tr=1e-9)


def csign(x):
    return np.where(np.real(x) >= 0, 1.0, -1.0)


class Model:
    def __init__(self, case, switched=None, vscale=False, mix='honglin'):
        """switched: {bus_id: Qfix_Mvar} PV units already converted to PQ.
        mix: 'honglin' (mixing rows unnormalised only for >= 2 inflows, single-inflow rows
        normalised; used for all indices) or 'flow' (every mixing row multiplied by its
        inflow, C0-continuous across flow reversals; used inside Newton).  Both forms have
        the same zero set; at a solution J_honglin = diag(1/w) J_flow on those rows."""
        c = self.c = case
        self.vscale = vscale
        self.set_mix(mix)
        self.switched = dict(switched or {})
        # ---------------- electric ----------------
        self.bus_ids = [b['id'] for b in sorted(c.buses, key=lambda b: b['id'])]
        self.bidx = {b: i for i, b in enumerate(self.bus_ids)}
        nb = self.nb = len(self.bus_ids)
        self.ref = self.bidx[c.ref_bus]
        self.pv = [self.bidx[b] for b in sorted(c.pv_gen) if b not in self.switched]
        self.pq = [i for i in range(nb) if i != self.ref and i not in self.pv]
        self.pvpq = [i for i in range(nb) if i != self.ref]
        Y = np.zeros((nb, nb), complex)
        for f, t, r, x, b in c.branches:
            y = 1.0 / complex(r, x)
            f, t = self.bidx[f], self.bidx[t]
            Y[f, f] += y + 0.5j * b
            Y[t, t] += y + 0.5j * b
            Y[f, t] -= y
            Y[t, f] -= y
        self.Y = Y
        self.G, self.B = Y.real.copy(), Y.imag.copy()
        bs = {b['id']: b for b in c.buses}
        self.Vset = np.array([bs[b]['Vset'] for b in self.bus_ids], float)
        self.Pd = np.array([bs[b]['Pd'] for b in self.bus_ids], float)   # MW (base loads)
        self.Qd = np.array([bs[b]['Qd'] for b in self.bus_ids], float)
        self.Pd0, self.Qd0 = self.Pd.copy(), self.Qd.copy()
        self.Pg = np.zeros(nb)
        self.Qg_fix = np.zeros(nb)
        for b, g in c.pv_gen.items():
            self.Pg[self.bidx[b]] = g['Pg']
        for b, q in self.switched.items():
            self.Qg_fix[self.bidx[b]] = q
        self.ieb = self.bidx[c.eb['bus']]
        # ---------------- gas ----------------
        self.gas_ids = sorted(c.gas_nodes)
        self.gidx = {g: i for i, g in enumerate(self.gas_ids)}
        self.gref = self.gidx[c.gas_ref]
        self.gn = [i for i in range(len(self.gas_ids)) if i != self.gref]
        self.gf = np.array([self.gidx[p['f']] for p in c.gas_pipes])
        self.gt = np.array([self.gidx[p['t']] for p in c.gas_pipes])
        self.gC = np.array([p['C'] for p in c.gas_pipes], float)
        self.gR = np.array([p['R'] for p in c.gas_pipes], float)
        ng = len(self.gas_ids)
        self.Ag = np.zeros((ng, len(c.gas_pipes)))
        for k in range(len(c.gas_pipes)):
            self.Ag[self.gf[k], k] = 1.0
            self.Ag[self.gt[k], k] = -1.0
        self.ginj = np.zeros(ng)
        for n, v in c.gas_inj.items():
            self.ginj[self.gidx[n]] += v
        self.gload = np.zeros(ng)
        for n, v in c.gas_load.items():
            self.gload[self.gidx[n]] += v
        # ---------------- heat ----------------
        self.heat_ids = sorted(c.heat_nodes)
        self.hidx = {h: i for i, h in enumerate(self.heat_ids)}
        NH = self.NH = len(self.heat_ids)
        self.S = [self.hidx[c.heat_slack]] + [self.hidx[h] for h in sorted(c.heat_src)]
        self.slack = self.S[0]
        self.Nn = [i for i in range(NH) if i not in self.S]
        self.posS = {s: k for k, s in enumerate(self.S)}
        self.posN = {n: k for k, n in enumerate(self.Nn)}
        self.hf = np.array([self.hidx[p['f']] for p in c.heat_pipes])
        self.ht = np.array([self.hidx[p['t']] for p in c.heat_pipes])
        self.LamL = np.array([p['LamL'] for p in c.heat_pipes], float)
        self.K = np.array([p['K'] for p in c.heat_pipes], float)
        NP = self.NP = len(c.heat_pipes)
        self.Ah = np.zeros((NH, NP))        # +1 at nominal from, -1 at nominal to
        for k in range(NP):
            self.Ah[self.hf[k], k] = 1.0
            self.Ah[self.ht[k], k] = -1.0
        self.Bloop = self._loops()
        self.phisrc = np.zeros(NH)
        for h, v in c.heat_src.items():
            self.phisrc[self.hidx[h]] = v
        self.hload = np.zeros(NH)
        for h, v in c.heat_load.items():
            self.hload[self.hidx[h]] = v
        self.is_load = np.array([c.heat_load.get(h, 0.0) > 0 for h in self.heat_ids])
        self.phi_rows = [i for i in range(NH) if i != self.slack]
        for i in self.phi_rows:
            assert not (i in self.S and self.is_load[i]), 'source+load node not supported'
        # ---------------- layout ----------------
        n = dict(th=len(self.pvpq), V=len(self.pq), Pi=len(self.gn), m=NP,
                 Ts=len(self.Nn), Tr=len(self.Nn))
        self.xs, o = {}, 0
        for k in ('th', 'V', 'Pi', 'm', 'Ts', 'Tr'):
            self.xs[k] = slice(o, o + n[k]); o += n[k]
        self.nx = o
        ne = dict(P=len(self.pvpq), Q=len(self.pq), f=len(self.gn),
                  phi=len(self.phi_rows) + self.Bloop.shape[0], Ts=len(self.Nn), Tr=len(self.Nn))
        self.fs, o = {}, 0
        for k in ('P', 'Q', 'f', 'phi', 'Ts', 'Tr'):
            self.fs[k] = slice(o, o + ne[k]); o += ne[k]
        self.nf = o
        assert self.nf == self.nx, (self.nf, self.nx)
        self.dims = dict(n, total=self.nx)

    def set_mix(self, mix):
        assert mix in ('honglin', 'flow')
        self.mix = mix
        self.mix_threshold = 2 if mix == 'honglin' else 1

    # ------------------------------------------------------------------ helpers
    def _loops(self):
        """Fundamental loop matrix (rows = loops, +1 along nominal pipe direction)."""
        NP, NH = len(self.hf), self.NH
        parent, adj = {}, {i: [] for i in range(NH)}
        for k in range(NP):
            adj[self.hf[k]].append((self.ht[k], k))
            adj[self.ht[k]].append((self.hf[k], k))
        root = self.hidx[self.c.heat_slack]
        seen, order, tree = {root}, [root], set()
        parent[root] = (None, None)
        while order:
            u = order.pop(0)
            for v, k in adj[u]:
                if v not in seen:
                    seen.add(v); parent[v] = (u, k); tree.add(k); order.append(v)
        assert len(seen) == NH, 'heat network not connected'
        rows = []

        def path(u):
            p = []
            while parent[u][0] is not None:
                p.append((u, parent[u][1])); u = parent[u][0]
            return p
        for k in range(NP):
            if k in tree:
                continue
            # loop = pipe k (a->b) followed by the tree path b -> a; signs relative to
            # the traversal; edges shared by both root paths cancel exactly.
            row = np.zeros(NP)
            row[k] = 1.0
            a, b = self.hf[k], self.ht[k]
            for u, kk in path(b):      # upward b -> root
                row[kk] += 1.0 if self.hf[kk] == u else -1.0
            for u, kk in path(a):      # downward root -> a
                row[kk] += 1.0 if self.ht[kk] == u else -1.0
            rows.append(row)
        return np.array(rows).reshape(len(rows), NP)

    def set_loads(self, dPd=None, dQd=None, dheat=None):
        self.Pd = self.Pd0.copy(); self.Qd = self.Qd0.copy()
        if dPd is not None:
            for b, v in dPd.items():
                self.Pd[self.bidx[b]] += v
        if dQd is not None:
            for b, v in dQd.items():
                self.Qd[self.bidx[b]] += v
        self.hload = np.zeros(self.NH)
        for h, v in self.c.heat_load.items():
            self.hload[self.hidx[h]] = v
        if dheat is not None:
            for h, v in dheat.items():
                self.hload[self.hidx[h]] += v

    def labels(self):
        L = []
        L += [f'theta{self.bus_ids[i]}' for i in self.pvpq]
        L += [f'V{self.bus_ids[i]}' for i in self.pq]
        L += [f'Pi{self.gas_ids[i]}' for i in self.gn]
        L += [f'm{self.c.heat_pipes[k]["f"]}-{self.c.heat_pipes[k]["t"]}' for k in range(self.NP)]
        L += [f'Ts{self.heat_ids[i]}' for i in self.Nn]
        L += [f'Tr{self.heat_ids[i]}' for i in self.Nn]
        return L

    def eq_labels(self):
        L = []
        L += [f'dP{self.bus_ids[i]}' for i in self.pvpq]
        L += [f'dQ{self.bus_ids[i]}' for i in self.pq]
        L += [f'df{self.gas_ids[i]}' for i in self.gn]
        L += [f'dphi{self.heat_ids[i]}' for i in self.phi_rows]
        L += [f'dsigma{l + 1}' for l in range(self.Bloop.shape[0])]
        L += [f'dTs{self.heat_ids[i]}' for i in self.Nn]
        L += [f'dTr{self.heat_ids[i]}' for i in self.Nn]
        return L

    # ------------------------------------------------------------ initial point
    def x0(self):
        x = np.zeros(self.nx)
        x[self.xs['V']] = [self.Vset[i] if self.bus_ids[i] in self.switched else 1.0 for i in self.pq]
        x[self.xs['Pi']] = self._gas_init()
        c = self.c
        q = np.zeros(self.NH)
        for i in range(self.NH):
            q[i] = (self.phisrc[i] - self.hload[i]) / (c.Cp * (c.Ts_src - c.To))
        q[self.slack] = -q.sum() + q[self.slack]
        m, *_ = np.linalg.lstsq(self.Ah, q, rcond=None)
        x[self.xs['m']] = m
        x[self.xs['Ts']] = c.Ts_src - 2.0
        x[self.xs['Tr']] = c.To
        return x

    def _gas_init(self):
        """Initial pressures: tree flows from an estimated demand, then Weymouth outward
        from the reference node (avoids the flat start, where dF/dPi is unbounded)."""
        c = self.c
        P_gg = self.Pd.sum() + 95.0 - self.Pg.sum() + 5.0
        net = self.ginj - self.gas_demand(P_gg)          # injection - demand per node
        ng, ne = len(self.gas_ids), len(self.gf)
        adj = {i: [] for i in range(ng)}
        for k in range(ne):
            adj[self.gf[k]].append(k); adj[self.gt[k]].append(k)
        Pi = np.full(ng, np.nan)
        if ne != ng - 1:                                  # not a tree: crude fallback
            Pi[:] = c.gas_pref
            return (c.gas_pref * (1.2 - 0.01 * np.arange(ng)))[self.gn]
        # flows: post-order accumulation from the reference node
        parent, order, seen = {self.gref: None}, [self.gref], {self.gref}
        i = 0
        while i < len(order):
            u = order[i]; i += 1
            for k in adj[u]:
                v = self.gt[k] if self.gf[k] == u else self.gf[k]
                if v not in seen:
                    seen.add(v); parent[v] = (u, k); order.append(v)
        sub = net.copy()
        flow = np.zeros(ne)
        for v in reversed(order[1:]):
            u, k = parent[v]
            # flow on k from u to v equals -(net injection of subtree v)
            fv = -sub[v]
            flow[k] = fv if self.gf[k] == u else -fv
            sub[u] += sub[v]
        Pi[self.gref] = c.gas_pref
        for v in order[1:]:
            u, k = parent[v]
            f, C, R = flow[k], self.gC[k], self.gR[k]
            if self.gf[k] == u:
                v2 = (R * Pi[u]) ** 2 - np.sign(f) * (f / C) ** 2
                Pi[v] = np.sqrt(max(v2, (0.05 * c.gas_pref) ** 2))
            else:
                v2 = Pi[u] ** 2 + np.sign(f) * (f / C) ** 2
                Pi[v] = np.sqrt(max(v2, (0.05 * c.gas_pref) ** 2)) / R
        return Pi[self.gn]

    # ------------------------------------------------------------ sub-models
    def elec(self, x):
        th = np.zeros(self.nb, dtype=x.dtype)
        th[self.pvpq] = x[self.xs['th']]
        Vm = self.Vset.astype(x.dtype)
        Vm[self.pq] = x[self.xs['V']]
        d = th[:, None] - th[None, :]
        P = Vm * ((self.G * np.cos(d) + self.B * np.sin(d)) @ Vm)
        Q = Vm * ((self.G * np.sin(d) - self.B * np.cos(d)) @ Vm)
        return th, Vm, P, Q

    def heat_state(self, x):
        """Direction structure, FA, mixed source Tr and their derivatives (real x)."""
        c = self.c
        m = x[self.xs['m']]
        sg = csign(m)
        am = m * sg
        amr = np.maximum(np.real(am), 1e-12) + (am - np.real(am))
        FA = np.exp(-self.LamL / (c.Cp * amr))
        dFA = FA * self.LamL / (c.Cp * amr ** 2) * sg     # dFA/dm (signed m)
        sf = np.where(np.real(m) >= 0, self.hf, self.ht)
        st = np.where(np.real(m) >= 0, self.ht, self.hf)
        TsN = x[self.xs['Ts']] - c.Ta
        TrN = x[self.xs['Tr']] - c.Ta
        nS, nN, NP = len(self.S), len(self.Nn), self.NP
        dt = x.dtype
        ASS = np.zeros((nS, nS), dt); ASN = np.zeros((nS, nN), dt)
        dASS = np.zeros((NP, nS, nS)); dASN = np.zeros((NP, nS, nN))
        for k in range(NP):
            s = sf[k]
            if s not in self.posS:
                continue
            ps = self.posS[s]
            w = am[k] * FA[k]
            ASS[ps, ps] += am[k]
            dw = np.real(sg[k] * FA[k] + am[k] * dFA[k])
            dASS[k, ps, ps] += np.real(sg[k])
            if st[k] in self.posS:
                ASS[ps, self.posS[st[k]]] -= w
                dASS[k, ps, self.posS[st[k]]] -= dw
            else:
                ASN[ps, self.posN[st[k]]] += w
                dASN[k, ps, self.posN[st[k]]] += dw
        dead = [ps for ps in range(nS) if np.real(ASS[ps, ps]) <= 0]
        for ps in dead:          # source without supply outflow: Tr' := To' (flagged)
            ASS[ps, :] = 0; ASS[ps, ps] = 1.0; ASN[ps, :] = 0
        rhs = ASN @ TrN
        if dead:
            for ps in dead:
                rhs[ps] = c.To - c.Ta
        TrS = np.linalg.solve(ASS, rhs)
        dTrS_dTrN = np.linalg.solve(np.real(ASS), np.real(ASN))
        dTrS_dm = np.zeros((nS, NP))
        if np.isrealobj(x):
            for k in range(NP):
                if dASS[k].any() or dASN[k].any():
                    dTrS_dm[:, k] = np.linalg.solve(ASS, dASN[k] @ TrN - dASS[k] @ TrS)
        mq = self.Ah @ m
        return dict(m=m, sg=sg, am=am, FA=FA, dFA=dFA, sf=sf, st=st, TsN=TsN, TrN=TrN, TrS=TrS,
                    dTrS_dTrN=dTrS_dTrN, dTrS_dm=dTrS_dm, mq=mq, dead_sources=dead)

    def p_eb(self, hs):
        c = self.c
        s0 = self.posS[self.slack]
        phi = c.Cp * hs['mq'][self.slack] * (c.Ts_src - c.Ta - hs['TrS'][s0])
        return phi / c.eb['eta'], phi

    def gas_flows(self, x):
        Pi = np.full(len(self.gas_ids), self.c.gas_pref, dtype=x.dtype)
        Pi[self.gn] = x[self.xs['Pi']]
        D = (self.gR * Pi[self.gf]) ** 2 - Pi[self.gt] ** 2
        s = csign(D)
        f = self.gC * s * np.sqrt(s * D)
        return Pi, D, f

    def gas_demand(self, P_gg):
        c = self.c
        dem = self.gload.astype(np.result_type(P_gg, float)).copy()
        dem[self.gidx[c.chp['gas_node']]] += 3.412 * (c.chp['P'] + c.chp['phi']) / (c.chp['eta'] * c.ghv)
        dem[self.gidx[c.gb['gas_node']]] += 3.412 * c.gb['phi'] / (c.gb['eta'] * c.ghv)
        dem[self.gidx[c.gg['gas_node']]] += (c.gg['a'] + c.gg['b'] * P_gg + c.gg['c'] * P_gg ** 2) / c.ghv
        return dem

    # ------------------------------------------------------------------ residual
    def residual(self, x):
        c, base = self.c, self.c.baseMVA
        F = np.zeros(self.nf, dtype=x.dtype)
        th, Vm, P, Q = self.elec(x)
        hs = self.heat_state(x)
        P_EB, _ = self.p_eb(hs)
        Pspec = (self.Pg - self.Pd).astype(x.dtype) / base
        Pspec[self.ieb] = Pspec[self.ieb] - P_EB / base
        Qspec = (self.Qg_fix - self.Qd) / base
        F[self.fs['P']] = P[self.pvpq] - Pspec[self.pvpq]
        F[self.fs['Q']] = Q[self.pq] - Qspec[self.pq]
        # gas
        Pi, D, f = self.gas_flows(x)
        P_gg = base * P[self.ref] + self.Pd[self.ref]
        dem = self.gas_demand(P_gg)
        Fg = self.Ag @ f - self.ginj + dem
        F[self.fs['f']] = Fg[self.gn]
        # heat
        F[self.fs['phi']] = self._phi_rows(x, hs)
        F[self.fs['Ts']] = self._ts_rows(x, hs)
        F[self.fs['Tr']] = self._tr_rows(x, hs)
        return F

    def _phi_rows(self, x, hs):
        c = self.c
        out = []
        TsN, TrN, TrS, mq = hs['TsN'], hs['TrN'], hs['TrS'], hs['mq']
        for i in self.phi_rows:
            if i in self.posS:
                out.append(c.Cp * mq[i] * (c.Ts_src - c.Ta - TrS[self.posS[i]]) - self.phisrc[i])
            elif self.is_load[i]:
                out.append(c.Cp * mq[i] * (TsN[self.posN[i]] - (c.To - c.Ta)) + self.hload[i])
            else:
                out.append(c.Cp * mq[i] * (TsN[self.posN[i]] - TrN[self.posN[i]]))
        m, am = hs['m'], hs['am']
        for row in self.Bloop:
            out.append(np.sum(row * self.K * m * am))
        return np.array(out, dtype=x.dtype) if out else np.zeros(0, x.dtype)

    def _ts_rows(self, x, hs):
        c = self.c
        TsN, am, FA, sf, st = hs['TsN'], hs['am'], hs['FA'], hs['sf'], hs['st']
        out = []
        for i in self.Nn:
            I = [k for k in range(self.NP) if st[k] == i]
            Ti = TsN[self.posN[i]]

            def Tf(k):
                return (c.Ts_src - c.Ta) if sf[k] in self.posS else TsN[self.posN[sf[k]]]
            if len(I) >= self.mix_threshold:
                out.append(sum(am[k] * (Ti - FA[k] * Tf(k)) for k in I))
            elif len(I) == 1:
                k = I[0]
                out.append(Ti - FA[k] * Tf(k))
            else:
                out.append(Ti - (c.To - c.Ta))
        return np.array(out, dtype=x.dtype)

    def _tr_from(self, hs, node):
        if node in self.posS:
            return hs['TrS'][self.posS[node]]
        return hs['TrN'][self.posN[node]]

    def _tr_rows(self, x, hs):
        c = self.c
        TrN, am, FA, sf, st, mq = hs['TrN'], hs['am'], hs['FA'], hs['sf'], hs['st'], hs['mq']
        To = c.To - c.Ta
        out = []
        for i in self.Nn:
            O = [k for k in range(self.NP) if sf[k] == i]
            Ti = TrN[self.posN[i]]
            load = bool(self.is_load[i])
            ml = -mq[i] if load else 0.0
            nin = len(O) + (1 if load else 0)
            if nin >= self.mix_threshold:
                out.append(sum(am[k] * (Ti - FA[k] * self._tr_from(hs, st[k])) for k in O) + ml * (Ti - To))
            elif len(O) == 1:
                k = O[0]
                out.append(Ti - FA[k] * self._tr_from(hs, st[k]))
            else:
                out.append(Ti - To)
        return np.array(out, dtype=x.dtype)

    # ------------------------------------------------------------------ Jacobian
    def jacobian(self, x, kind='exact'):
        """Analytic J.  kind='exact' (all derivatives) or 'paper' (eq.18 structure:
        dDeltaTs/dm = dDeltaTr/dm = 0, J_(phi,sigma)Tr = 0, source-row mixing frozen)."""
        assert kind in ('exact', 'paper')
        ex = kind == 'exact'
        c, base = self.c, self.c.baseMVA
        J = np.zeros((self.nf, self.nx))
        xs, fs = self.xs, self.fs
        th, Vm, P, Q = self.elec(x)
        V = Vm * np.exp(1j * th)
        Ib = self.Y @ V
        Vn = V / np.abs(V)
        dS_dVm = np.diag(V) @ np.conj(self.Y @ np.diag(Vn)) + np.conj(np.diag(Ib)) @ np.diag(Vn)
        dS_dVa = 1j * np.diag(V) @ np.conj(np.diag(Ib) - self.Y @ np.diag(V))
        pvpq, pq = self.pvpq, self.pq
        J[fs['P'], xs['th']] = dS_dVa.real[np.ix_(pvpq, pvpq)]
        J[fs['P'], xs['V']] = dS_dVm.real[np.ix_(pvpq, pq)]
        J[fs['Q'], xs['th']] = dS_dVa.imag[np.ix_(pq, pvpq)]
        J[fs['Q'], xs['V']] = dS_dVm.imag[np.ix_(pq, pq)]
        # ---- heat intermediates
        hs = self.heat_state(x)
        Cp, eta = c.Cp, c.eb['eta']
        s0 = self.posS[self.slack]
        mq = hs['mq']
        TrS, TsN, TrN = hs['TrS'], hs['TsN'], hs['TrN']
        dTrS_dTrN, dTrS_dm = hs['dTrS_dTrN'], hs['dTrS_dm']
        # EB in the P row of its bus
        if self.ieb in pvpq:
            r = fs['P'].start + pvpq.index(self.ieb)
            dPeb_dm = Cp * self.Ah[self.slack] * (c.Ts_src - c.Ta - TrS[s0])
            if ex:
                dPeb_dm = dPeb_dm - Cp * mq[self.slack] * dTrS_dm[s0]
            dPeb_dTr = -Cp * mq[self.slack] * dTrS_dTrN[s0]
            J[r, xs['m']] += dPeb_dm / eta / base
            J[r, xs['Tr']] += dPeb_dTr / eta / base
        # ---- gas
        Pi, D, f = self.gas_flows(x)
        sq = np.sqrt(np.abs(D))
        sq = np.where(sq < 1e-300, 1e-300, sq)
        dfdPf = self.gC * self.gR ** 2 * Pi[self.gf] / sq
        dfdPt = -self.gC * Pi[self.gt] / sq
        ng, nP = len(self.gas_ids), len(f)
        dF_dPi = np.zeros((ng, ng))
        for k in range(nP):
            for n_, dd in ((self.gf[k], dfdPf[k]), (self.gt[k], dfdPt[k])):
                dF_dPi[:, n_] += self.Ag[:, k] * dd
        J[fs['f'], xs['Pi']] = dF_dPi[np.ix_(self.gn, self.gn)]
        P_gg = base * P[self.ref] + self.Pd[self.ref]
        gnode = self.gidx[c.gg['gas_node']]
        if gnode in self.gn:
            r = fs['f'].start + self.gn.index(gnode)
            k_ = (c.gg['b'] + 2 * c.gg['c'] * P_gg) / c.ghv * base
            J[r, xs['th']] += k_ * dS_dVa.real[self.ref, pvpq]
            J[r, xs['V']] += k_ * dS_dVm.real[self.ref, pq]
        # ---- dphi rows
        r0 = fs['phi'].start
        for a, i in enumerate(self.phi_rows):
            r = r0 + a
            if i in self.posS:
                ps = self.posS[i]
                J[r, xs['m']] += Cp * self.Ah[i] * (c.Ts_src - c.Ta - TrS[ps])
                if ex:
                    J[r, xs['m']] += -Cp * mq[i] * dTrS_dm[ps]
                    J[r, xs['Tr']] += -Cp * mq[i] * dTrS_dTrN[ps]
            elif self.is_load[i]:
                pn = self.posN[i]
                J[r, xs['m']] += Cp * self.Ah[i] * (TsN[pn] - (c.To - c.Ta))
                J[r, xs['Ts'].start + pn] += Cp * mq[i]
            else:
                pn = self.posN[i]
                J[r, xs['m']] += Cp * self.Ah[i] * (TsN[pn] - TrN[pn])
                J[r, xs['Ts'].start + pn] += Cp * mq[i]
                if ex:
                    J[r, xs['Tr'].start + pn] += -Cp * mq[i]
        am, sg, FA, dFA, sf, st = hs['am'], hs['sg'], hs['FA'], hs['dFA'], hs['sf'], hs['st']
        for l, row in enumerate(self.Bloop):
            J[r0 + len(self.phi_rows) + l, xs['m']] = 2 * row * self.K * am
        # ---- dTs rows
        rT = fs['Ts'].start
        TsS = c.Ts_src - c.Ta
        for a, i in enumerate(self.Nn):
            r = rT + a
            I = [k for k in range(self.NP) if st[k] == i]
            Ti = TsN[a]
            if len(I) >= self.mix_threshold:
                J[r, xs['Ts'].start + a] += sum(am[k] for k in I)
                for k in I:
                    if sf[k] in self.posS:
                        Tf = TsS
                    else:
                        Tf = TsN[self.posN[sf[k]]]
                        J[r, xs['Ts'].start + self.posN[sf[k]]] -= am[k] * FA[k]
                    if ex:
                        J[r, xs['m'].start + k] += sg[k] * (Ti - FA[k] * Tf) - am[k] * dFA[k] * Tf
            elif len(I) == 1:
                k = I[0]
                J[r, xs['Ts'].start + a] += 1.0
                if sf[k] in self.posS:
                    Tf = TsS
                else:
                    Tf = TsN[self.posN[sf[k]]]
                    J[r, xs['Ts'].start + self.posN[sf[k]]] -= FA[k]
                if ex:
                    J[r, xs['m'].start + k] += -dFA[k] * Tf
            else:
                J[r, xs['Ts'].start + a] += 1.0
        # ---- dTr rows
        rR = fs['Tr'].start
        To = c.To - c.Ta
        for a, i in enumerate(self.Nn):
            r = rR + a
            O = [k for k in range(self.NP) if sf[k] == i]
            Ti = TrN[a]
            load = bool(self.is_load[i])
            ml = -mq[i] if load else 0.0
            nin = len(O) + (1 if load else 0)

            def add_to(k, w):
                """d/dTr of  -w*Tr'_{st_k}  (st_k may be a source)."""
                if st[k] in self.posS:
                    J[r, xs['Tr']] += -w * dTrS_dTrN[self.posS[st[k]]]
                else:
                    J[r, xs['Tr'].start + self.posN[st[k]]] += -w
            if nin >= self.mix_threshold:
                J[r, xs['Tr'].start + a] += sum(am[k] for k in O) + ml
                for k in O:
                    add_to(k, am[k] * FA[k])
                    if ex:
                        Tt = self._tr_from(hs, st[k])
                        J[r, xs['m'].start + k] += sg[k] * (Ti - FA[k] * Tt) - am[k] * dFA[k] * Tt
                        if st[k] in self.posS:
                            J[r, xs['m']] += -am[k] * FA[k] * dTrS_dm[self.posS[st[k]]]
                if ex and load:
                    J[r, xs['m']] += -self.Ah[i] * (Ti - To)
            elif len(O) == 1:
                k = O[0]
                J[r, xs['Tr'].start + a] += 1.0
                add_to(k, FA[k])
                if ex:
                    Tt = self._tr_from(hs, st[k])
                    J[r, xs['m'].start + k] += -dFA[k] * Tt
                    if st[k] in self.posS:
                        J[r, xs['m']] += -FA[k] * dTrS_dm[self.posS[st[k]]]
            else:
                J[r, xs['Tr'].start + a] += 1.0
        if self.vscale:
            J[:, xs['V']] *= Vm[pq][None, :]
        return J

    # ------------------------------------------------------------------ outputs
    def summary(self, x):
        c, base = self.c, self.c.baseMVA
        th, Vm, P, Q = self.elec(x)
        hs = self.heat_state(x)
        P_EB, phi_sl = self.p_eb(hs)
        Pi, D, f = self.gas_flows(x)
        P_gg = base * P[self.ref] + self.Pd[self.ref]
        Qg = Q * base + self.Qd
        loss = (sum(self.phisrc) + phi_sl) - self.hload.sum()
        Ts_full = np.full(self.NH, c.Ts_src); Tr_full = np.zeros(self.NH)
        Ts_full[self.Nn] = hs['TsN'] + c.Ta
        Tr_full[self.Nn] = hs['TrN'] + c.Ta
        Tr_full[self.S] = hs['TrS'] + c.Ta
        return dict(V={self.bus_ids[i]: float(Vm[i]) for i in range(self.nb)},
                    theta_deg={self.bus_ids[i]: float(np.degrees(th[i])) for i in range(self.nb)},
                    Qg={self.bus_ids[i]: float(Qg[i]) for i in [self.ref] + [self.bidx[b] for b in sorted(c.pv_gen)]},
                    P_gg=float(P_gg), P_EB=float(P_EB), phi_slack=float(phi_sl), heat_loss=float(loss),
                    p_psia={self.gas_ids[i]: float(Pi[i]) for i in range(len(Pi))},
                    gas_flow={f'{c.gas_pipes[k]["f"]}-{c.gas_pipes[k]["t"]}': float(f[k]) for k in range(len(f))},
                    m={f'{p["f"]}-{p["t"]}': float(v) for p, v in zip(c.heat_pipes, hs['m'])},
                    Ts={h: float(Ts_full[i]) for i, h in enumerate(self.heat_ids)},
                    Tr={h: float(Tr_full[i]) for i, h in enumerate(self.heat_ids)},
                    pv=[self.bus_ids[i] for i in self.pv], pq=[self.bus_ids[i] for i in self.pq],
                    switched=dict(self.switched), dead_sources=hs['dead_sources'],
                    gas_well_ref=float((self.Ag @ f + self.gas_demand(P_gg) - self.ginj)[self.gref]))

    def scaled_norm(self, F):
        return max(float(np.max(np.abs(F[self.fs[k]]) / TOL[k])) if self.fs[k].stop > self.fs[k].start else 0.0
                   for k in TOL)
