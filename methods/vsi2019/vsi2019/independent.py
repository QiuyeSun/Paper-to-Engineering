"""Independent (non-Newton, separately coded) sub-network solvers used for S8 checks.

* heat_sequential: fixed-point / sequential solution of a RADIAL heat network
  (mass flows from nodal heat balances by subtree sums, temperatures by forward/backward
  mixing sweeps).  Shares no code with model.py.
* gas_tree: Weymouth tree propagation (flows from nodal balances, pressures outward from
  the reference node), generalising the E2 script (compressor as ratio-Weymouth element).
"""
from __future__ import annotations

import math


def heat_sequential(case, dheat=None, tol=1e-13, maxit=2000):
    c = case
    nodes = sorted(c.heat_nodes)
    pipes = [(p['f'], p['t'], p['LamL']) for p in c.heat_pipes]
    assert len(pipes) == len(nodes) - 1, 'radial networks only'
    load = {n: c.heat_load.get(n, 0.0) + (dheat or {}).get(n, 0.0) for n in nodes}
    src = dict(c.heat_src)
    slack = c.heat_slack
    adj = {n: [] for n in nodes}
    for k, (f, t, _) in enumerate(pipes):
        adj[f].append(k); adj[t].append(k)
    parent, order = {slack: None}, [slack]
    i = 0
    while i < len(order):
        u = order[i]; i += 1
        for k in adj[u]:
            v = pipes[k][1] if pipes[k][0] == u else pipes[k][0]
            if v not in parent:
                parent[v] = (u, k); order.append(v)
    Ts = {n: c.Ts_src for n in nodes}
    Tr = {n: c.To for n in nodes}
    m = [0.0] * len(pipes)
    for it in range(maxit):
        q = {}
        for n in nodes:
            if n == slack:
                continue
            if load[n] > 0:
                q[n] = -load[n] / (c.Cp * (Ts[n] - c.To))
            elif n in src:
                q[n] = src[n] / (c.Cp * (c.Ts_src - Tr[n]))
            else:
                q[n] = 0.0
        q[slack] = -sum(q.values())
        sub = dict(q)
        for v in reversed(order[1:]):
            u, k = parent[v]
            fl = -sub[v]                        # flow u -> v
            m[k] = fl if pipes[k][0] == u else -fl
            sub[u] += sub[v]
        # directed supply edges (from, to, |m|, FA)
        E = []
        for k, (f, t, L) in enumerate(pipes):
            a = abs(m[k])
            FA = math.exp(-L / (c.Cp * a)) if a > 0 else 0.0
            E.append((f, t, a, FA) if m[k] >= 0 else (t, f, a, FA))
        Ts_new, Tr_new = dict(Ts), dict(Tr)
        for _ in range(len(nodes) + 1):          # supply sweep (DAG relaxation)
            for n in nodes:
                if n == slack or n in src:
                    Ts_new[n] = c.Ts_src
                    continue
                ins = [(fr, a, FA) for fr, to, a, FA in E if to == n]
                w = sum(a for _, a, _ in ins)
                Ts_new[n] = c.Ta + sum(a * FA * (Ts_new[fr] - c.Ta) for fr, a, FA in ins) / w
        for _ in range(len(nodes) + 1):          # return sweep
            for n in nodes:
                outs = [(to, a, FA) for fr, to, a, FA in E if fr == n]
                ml = -q[n] if load[n] > 0 else 0.0
                w = sum(a for _, a, _ in outs) + ml
                s = sum(a * FA * (Tr_new[to] - c.Ta) for to, a, FA in outs) + ml * (c.To - c.Ta)
                Tr_new[n] = c.Ta + s / w if w > 0 else c.To
        dT = max(max(abs(Ts_new[n] - Ts[n]), abs(Tr_new[n] - Tr[n])) for n in nodes)
        Ts, Tr = Ts_new, Tr_new
        if dT < tol and it > 2:
            break
    phi_slack = c.Cp * q[slack] * (c.Ts_src - Tr[slack])
    return dict(iters=it, m={f'{f}-{t}': m[k] for k, (f, t, _) in enumerate(pipes)}, Ts=Ts, Tr=Tr,
                phi_slack=phi_slack, P_EB=phi_slack / c.eb['eta'])


def gas_tree(case, P_gg):
    """Return pressures (psia) and element flows, or None if a squared pressure < 0."""
    c = case
    nodes = sorted(c.gas_nodes)
    dem = {n: c.gas_load.get(n, 0.0) for n in nodes}
    dem[c.chp['gas_node']] += 3.412 * (c.chp['P'] + c.chp['phi']) / (c.chp['eta'] * c.ghv)
    dem[c.gb['gas_node']] += 3.412 * c.gb['phi'] / (c.gb['eta'] * c.ghv)
    dem[c.gg['gas_node']] += (c.gg['a'] + c.gg['b'] * P_gg + c.gg['c'] * P_gg ** 2) / c.ghv
    net = {n: c.gas_inj.get(n, 0.0) - dem[n] for n in nodes}
    els = c.gas_pipes
    assert len(els) == len(nodes) - 1, 'tree gas networks only'
    adj = {n: [] for n in nodes}
    for k, e in enumerate(els):
        adj[e['f']].append(k); adj[e['t']].append(k)
    parent, order = {c.gas_ref: None}, [c.gas_ref]
    i = 0
    while i < len(order):
        u = order[i]; i += 1
        for k in adj[u]:
            v = els[k]['t'] if els[k]['f'] == u else els[k]['f']
            if v not in parent:
                parent[v] = (u, k); order.append(v)
    sub = dict(net)
    flow = [0.0] * len(els)
    for v in reversed(order[1:]):
        u, k = parent[v]
        fl = -sub[v]
        flow[k] = fl if els[k]['f'] == u else -fl
        sub[u] += sub[v]
    p = {c.gas_ref: c.gas_pref}
    for v in order[1:]:
        u, k = parent[v]
        e = els[k]
        if e['f'] == u:          # p_v^2 = (R p_u)^2 - sign(f) (f/C)^2
            v2 = (e['R'] * p[u]) ** 2 - math.copysign((flow[k] / e['C']) ** 2, flow[k])
            if v2 <= 0:
                return None
            p[v] = math.sqrt(v2)
        else:                    # (R p_v)^2 = p_u^2 + sign(f) (f/C)^2
            v2 = p[u] ** 2 + math.copysign((flow[k] / e['C']) ** 2, flow[k])
            if v2 <= 0:
                return None
            p[v] = math.sqrt(v2) / e['R']
    return dict(p=p, flow={f"{e['f']}-{e['t']}": flow[k] for k, e in enumerate(els)},
                well_ref=-sub[c.gas_ref])


def gas_limit(case, lo=100.0, hi=1000.0, tol=1e-6):
    """Largest P_GG (MW) for which the tree gas network has a real solution."""
    if gas_tree(case, lo) is None:
        return None
    while gas_tree(case, hi) is not None:
        hi *= 2
    while hi - lo > tol:
        mid = 0.5 * (lo + hi)
        if gas_tree(case, mid) is None:
            hi = mid
        else:
            lo = mid
    return lo
