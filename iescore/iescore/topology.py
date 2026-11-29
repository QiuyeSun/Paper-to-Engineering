"""Graph utilities for pipe networks: incidence matrices, connectivity, bridges and zero-flow pruning (MH1)."""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp


def incidence(n: int, fn: np.ndarray, tn: np.ndarray) -> sp.csr_matrix:
    """A[i,k] = +1 if pipe k ends at node i, -1 if it starts there."""
    m = len(fn)
    k = np.arange(m)
    return sp.csr_matrix((np.r_[np.ones(m), -np.ones(m)], (np.r_[tn, fn], np.r_[k, k])), shape=(n, m))


def adjacency(n: int, fn: np.ndarray, tn: np.ndarray) -> list:
    adj = [[] for _ in range(n)]
    for k, (a, b) in enumerate(zip(fn, tn)):
        adj[int(a)].append((int(b), k))
        adj[int(b)].append((int(a), k))
    return adj


def dfs_bridges(n: int, fn: np.ndarray, tn: np.ndarray, root: int):
    """Iterative DFS from ``root`` on the undirected multigraph.

    Returns (order, parent_pipe, disc, low, size, reached): ``order`` is the DFS preorder, ``disc[v]`` the
    preorder index, ``size[v]`` the subtree size, so the subtree of v is order[disc[v]:disc[v]+size[v]].
    A tree pipe parent_pipe[v] is a bridge iff low[v] > disc[parent(v)].
    """
    adj = adjacency(n, fn, tn)
    disc = -np.ones(n, dtype=int)
    low = np.zeros(n, dtype=int)
    size = np.ones(n, dtype=int)
    parent_pipe = -np.ones(n, dtype=int)
    parent = -np.ones(n, dtype=int)
    order = []
    disc[root] = 0
    low[root] = 0
    order.append(root)
    stack = [(root, iter(adj[root]))]
    while stack:
        v, it = stack[-1]
        advanced = False
        for w, k in it:
            if k == parent_pipe[v]:
                continue
            if disc[w] < 0:
                disc[w] = len(order)
                low[w] = disc[w]
                order.append(w)
                parent[w] = v
                parent_pipe[w] = k
                stack.append((w, iter(adj[w])))
                advanced = True
                break
            low[v] = min(low[v], disc[w])
        if not advanced:
            stack.pop()
            if parent[v] >= 0:
                p = parent[v]
                low[p] = min(low[p], low[v])
                size[p] += size[v]
    reached = disc >= 0
    return np.array(order, dtype=int), parent_pipe, disc, low, size, reached


def zero_flow_prune(n: int, fn: np.ndarray, tn: np.ndarray, root: int, demand: np.ndarray, atol: float = 0.0):
    """Model handling MH1: find the parts of a network that carry exactly zero flow.

    A bridge whose side away from ``root`` (the slack) has zero total |demand| carries no flow, and neither
    does any pipe on that side: there is no injection to drive a flow and every loop on that side has zero
    head.  Nodes not connected to the root with zero demand are dropped as well.

    Returns (node_active, pipe_active, isolated_with_demand) boolean arrays / list.
    """
    demand = np.abs(np.asarray(demand, float))
    order, parent_pipe, disc, low, size, reached = dfs_bridges(n, fn, tn, root)
    node_active = reached.copy()
    isolated_with_demand = [int(i) for i in np.where(~reached & (demand > atol))[0]]
    sub = np.zeros(n)
    for v in order[::-1]:
        sub[v] += demand[v]
        k = parent_pipe[v]
        if k >= 0:
            p = int(fn[k]) if int(tn[k]) == v else int(tn[k])
            sub[p] += sub[v]
    for v in order:
        k = parent_pipe[v]
        if k < 0 or not node_active[v]:
            continue
        p = int(fn[k]) if int(tn[k]) == v else int(tn[k])
        if low[v] > disc[p] and sub[v] <= atol:
            node_active[order[disc[v]:disc[v] + size[v]]] = False
    pipe_active = node_active[fn] & node_active[tn]
    return node_active, pipe_active, isolated_with_demand


def is_bridge_pipe(n: int, fn: np.ndarray, tn: np.ndarray, root: int) -> np.ndarray:
    order, parent_pipe, disc, low, size, reached = dfs_bridges(n, fn, tn, root)
    out = np.zeros(len(fn), dtype=bool)
    for v in order:
        k = parent_pipe[v]
        if k >= 0:
            p = int(fn[k]) if int(tn[k]) == v else int(tn[k])
            out[k] = low[v] > disc[p]
    return out
