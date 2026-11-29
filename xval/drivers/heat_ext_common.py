"""Neutral heat-network exchange case ("xcase") for the external heat codes of the S6 heat gates (TESPy, SolUtil).

Standard library + numpy only (policy rule R7: converters for external codes are stdlib or numpy only and read the
neutral case JSON, not engine code). This module never imports iescore. It reads
  * an S6 benchmark-case file (format 'ai4r-s6-benchmark-case' v1, cases/benchmarks/...) -> xcase (case_to_xcase), or
  * an xcase JSON written by the harness (IES134: the network as the engine assembled it, a shared input whose origin
    is the engine under test, rule R8 / critic gap G9).

xcase (SI unless stated; one supply network, the return network is its mirror):
  name, mode 'heat' | 'cool', Ta_C, Ts_set_C, To_C, cp_kJ (kJ/(kg K)), rho (kg/m3), mass_factor (exp(-decay/(|m| mf))),
  load_return 'mix' | 'fixed', slack_convention 'pin' | 'mix' | 'no_supply_inflow', slack (0-based index),
  nodes: [{idx, label, role: slack | load | source | junction, phi_MW}]   phi > 0 load, < 0 fixed-power source
  pipes: [{idx, label, f, t, L_m, D_mm, K (Pa/(kg/s)^2), decay_kgs (= U pi D L / (cp 1000) = lambda L / (cp 1000)),
           lambda_W_mK, rough_mm}]
  loops: [{pipes: [idx...], signs: [+-1...]}]  (optional; computed by cycle_basis otherwise)
Pipe law p_f - p_t = K m|m|; temperature law theta_out = theta_in exp(-decay / (|m| mass_factor)), theta = T - Ta.

declared_residuals(xc, m, Ts, Tr, p=None) evaluates the declared equations (Liu et al. 2016 model with the case's
conventions) on a solution, so that an external code's state can be checked against the case on its own, without
any engine output.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

ROLE_FROM_CASE = {"slack_source": "slack", "load": "load", "source": "source", "junction": "junction"}


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_array(a) -> str:
    """sha256 of float64 little-endian C-order bytes (the harness's hash basis for shared arrays)."""
    arr = np.ascontiguousarray(np.asarray(a, dtype="<f8"))
    return hashlib.sha256(arr.tobytes()).hexdigest()


def shifrinson_K(L_m, D_mm, rough_mm, alpha, rho):
    """K = (1 + alpha) 8 lambda L / (pi^2 rho D^5), lambda = 0.11 (k/D)^0.25 (rough-pipe Shifrinson law)."""
    L, D = np.asarray(L_m, float), np.asarray(D_mm, float)
    lam = 0.11 * (np.asarray(rough_mm, float) / D) ** 0.25
    return (1.0 + alpha) * 8.0 * lam * L / (math.pi ** 2 * rho * (D / 1000.0) ** 5)


def case_to_xcase(doc: dict, state_id: str, K_mode: str = "file", K_override=None, rho=None) -> dict:
    """xcase of the heat network of an S6 benchmark-case document in one state.

    K_mode: 'file' (K_frozen_Pa_s2_kg2 of each pipe), 'override' (K_override, one value per pipe in file order),
    'shifrinson' (computed from L, D, rough_mm, the case's local-loss alpha and rho), 'none' (K = NaN: the code uses
    its own friction law). rho: the density for codes that need one (default: model.heat.rho_kg_m3, else the
    constants 'rho_kg_m3' / 'density_kg_m3', else 1000; for a frozen K only zeta = K pi^2 rho / 8 depends on it)."""
    if doc.get("format") != "ai4r-s6-benchmark-case" or int(doc.get("format_version", 0)) != 1:
        raise ValueError(f"not an S6 benchmark case: {doc.get('format')!r} v{doc.get('format_version')!r}")
    mdl, net = doc["model"]["heat"], doc["network"]["heat"]
    states = {s["state_id"]: s for s in doc["states"]}
    if state_id not in states:
        raise ValueError(f"state {state_id!r} not in the case file ({sorted(states)})")
    bnd = states[state_id]["boundary"]
    consts = {c["name"]: c["value"] for c in doc.get("constants", [])}
    if rho is None:
        rho = mdl.get("rho_kg_m3") or consts.get("rho_kg_m3") or consts.get("density_kg_m3") or 1000.0
    cp_J = float(mdl["cp_J_kgK"])
    nid = {n["id"]: i for i, n in enumerate(net["nodes"])}
    slack_id = bnd.get("slack_node", mdl["slack_node"])
    inj = {e["node"]: float(e["injection_MW"]) for e in bnd.get("heat_fixed_injection", [])}
    nodes = []
    for i, n in enumerate(net["nodes"]):
        role = ROLE_FROM_CASE[n["role"]]
        if n["id"] == slack_id:
            role = "slack"
        if role == "load":
            phi = float(n["load_MW"])
        elif role == "source":
            if n["id"] not in inj:
                raise ValueError(f"source node {n['id']} has no fixed injection in state {state_id}")
            phi = -inj[n["id"]]
        else:
            phi = 0.0
        nodes.append({"idx": i, "label": str(n["id"]), "role": role, "phi_MW": phi})
    pipes_raw = net["pipes"]
    if K_mode == "file":
        K = np.array([float(p["K_frozen_Pa_s2_kg2"]) for p in pipes_raw])
    elif K_mode == "override":
        K = np.asarray(K_override, float)
        if K.shape != (len(pipes_raw),):
            raise ValueError(f"K_override has shape {K.shape}, the case has {len(pipes_raw)} pipes")
    elif K_mode == "shifrinson":
        K = shifrinson_K([p["L_m"] for p in pipes_raw], [p["D_mm"] for p in pipes_raw],
                         [p.get("rough_mm", consts.get("rough_mm")) for p in pipes_raw],
                         float(mdl.get("local_loss_alpha_dimless", 0.0)), float(rho))
    elif K_mode == "none":
        K = np.full(len(pipes_raw), np.nan)
    else:
        raise ValueError(f"unknown K_mode {K_mode!r}")
    pipes = []
    for k, p in enumerate(pipes_raw):
        lam = float(p["lambda_W_mK"])
        pipes.append({"idx": k, "label": str(p["id"]), "f": nid[p["from"]], "t": nid[p["to"]], "L_m": float(p["L_m"]),
                      "D_mm": float(p["D_mm"]), "K": float(K[k]), "lambda_W_mK": lam,
                      "decay_kgs": lam * float(p["L_m"]) / cp_J,
                      "rough_mm": float(p["rough_mm"]) if "rough_mm" in p else None})
    loops = []
    for lp in net.get("loops", []):
        pid = {str(p["id"]): k for k, p in enumerate(pipes_raw)}
        loops.append({"pipes": [pid[str(x)] for x in lp["pipes"]], "signs": [int(s) for s in lp["signs"]]})
    fixed_Ts = {e["node"]: float(e["Ts_C"]) for e in bnd.get("heat_fixed_Ts", [])}
    Ts_set = float(mdl["Ts_supply_C"])
    if fixed_Ts and set(fixed_Ts.values()) != {Ts_set}:
        raise ValueError(f"state {state_id}: fixed supply temperatures {fixed_Ts} differ from Ts_supply_C {Ts_set}")
    return {"name": f"{doc['case_id']}@{state_id}", "mode": "heat", "Ta_C": float(mdl["Ta_C"]), "Ts_set_C": Ts_set,
            "To_C": float(mdl["To_load_C"]), "cp_kJ": cp_J / 1000.0, "rho": float(rho), "mass_factor": 1.0,
            "load_return": "mix" if mdl["load_return"] == "mix" else "fixed",
            "slack_convention": mdl["slack_convention"], "slack": nid[slack_id], "nodes": nodes, "pipes": pipes,
            "loops": loops, "alpha": float(mdl.get("local_loss_alpha_dimless", 0.0))}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def incidence(xc: dict) -> np.ndarray:
    """A[i, k] = +1 if pipe k ends at node i (t), -1 if it starts there (f)."""
    A = np.zeros((len(xc["nodes"]), len(xc["pipes"])))
    for k, p in enumerate(xc["pipes"]):
        A[p["t"], k] += 1.0
        A[p["f"], k] -= 1.0
    return A


def cycle_basis(xc: dict) -> list:
    """Fundamental cycles of the pipe graph (spanning tree from the slack, one cycle per chord), each as
    {pipes, signs}: sign +1 when the pipe is traversed along its orientation. Pure Python (no networkx)."""
    n = len(xc["nodes"])
    adj = {i: [] for i in range(n)}
    for k, p in enumerate(xc["pipes"]):
        adj[p["f"]].append((p["t"], k))
        adj[p["t"]].append((p["f"], k))
    parent = {xc["slack"]: (None, None)}
    order = [xc["slack"]]
    tree = set()
    for a in order:
        for b, k in adj[a]:
            if b not in parent:
                parent[b] = (a, k)
                tree.add(k)
                order.append(b)
    depth = {xc["slack"]: 0}
    for a in order[1:]:
        depth[a] = depth[parent[a][0]] + 1
    loops = []
    for k, p in enumerate(xc["pipes"]):
        if k in tree or p["f"] not in parent or p["t"] not in parent:
            continue
        # cycle: f -> t along the chord, then t -> ... -> f through the tree
        path_t, path_f = [], []
        a, b = p["t"], p["f"]
        while depth[a] > depth[b]:
            path_t.append(a); a = parent[a][0]
        while depth[b] > depth[a]:
            path_f.append(b); b = parent[b][0]
        while a != b:
            path_t.append(a); a = parent[a][0]
            path_f.append(b); b = parent[b][0]
        pipes, signs = [k], [1]
        for x in path_t:                       # t up to the common ancestor: traversed child -> parent
            pa, kk = parent[x]
            pipes.append(kk); signs.append(1 if xc["pipes"][kk]["f"] == x else -1)
        for x in reversed(path_f):             # common ancestor down to f: parent -> child
            pa, kk = parent[x]
            pipes.append(kk); signs.append(1 if xc["pipes"][kk]["f"] == pa else -1)
        loops.append({"pipes": pipes, "signs": signs})
    return loops


def n_loops(xc: dict) -> int:
    n, e = len(xc["nodes"]), len(xc["pipes"])
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for p in xc["pipes"]:
        a, b = find(p["f"]), find(p["t"])
        if a != b:
            parent[a] = b
    return e - n + len({find(i) for i in range(n)})


def linear_estimate(xc: dict, m_start: float = 10.0) -> np.ndarray:
    """Pipe flows of the linear-resistance problem (p_f - p_t = K m_start m) with the nominal withdrawals
    q = phi / (s cp (Ts_set - To)) (no reference magnitude, no engine output): a starting point and the first
    flow-direction guess of the flip-on-negative-flow loop."""
    s = 1.0 if xc["mode"] == "heat" else -1.0
    cp = xc["cp_kJ"] * 1000.0
    nn, npipe = len(xc["nodes"]), len(xc["pipes"])
    sl = xc["slack"]
    qn = np.zeros(nn)
    for i, nd in enumerate(xc["nodes"]):
        if nd["role"] in ("load", "source"):
            qn[i] = nd["phi_MW"] * 1e6 / (cp * s * (xc["Ts_set_C"] - xc["To_C"]))
    qn[sl] = -np.sum(np.delete(qn, sl))
    A = incidence(xc)
    ns = [i for i in range(nn) if i != sl]
    K = np.array([p["K"] for p in xc["pipes"]], float)
    K = np.where(np.isfinite(K) & (K > 0), K, 1.0)
    Kl = np.maximum(K, 1e-9) * m_start
    Bp = np.zeros((npipe, len(ns)))
    for k, p in enumerate(xc["pipes"]):
        for node, sg in ((p["f"], 1.0), (p["t"], -1.0)):
            if node != sl:
                Bp[k, ns.index(node)] = sg
    J0 = np.block([[A[ns], np.zeros((len(ns), len(ns)))], [-np.diag(Kl), Bp]])
    x0 = np.linalg.solve(J0, np.r_[qn[ns], np.zeros(npipe)])
    return x0[:npipe]


def declared_residuals(xc: dict, m, Ts, Tr, p=None, tol_flow: float = 0.0) -> dict:
    """Residuals of the declared equations of the xcase on a solution (m signed in the pipe orientation, Ts / Tr in
    degC per node, optional pressures p in Pa): node continuity with the withdrawals implied by phi and the solution
    temperatures (kg/s), the pipe law around every fundamental loop (and per pipe when p is given), relative to the
    largest K m^2 (dimensionless), supply and return mixing with the exact exponential law (K), the slack convention
    and the load return. Returns maxima and the worst elements; NaN anywhere is reported as such."""
    m, Ts, Tr = (np.asarray(x, float) for x in (m, Ts, Tr))
    s = 1.0 if xc["mode"] == "heat" else -1.0
    cp = xc["cp_kJ"]
    Ta, Tset, To = xc["Ta_C"], xc["Ts_set_C"], xc["To_C"]
    mf = xc["mass_factor"]
    nn, npipe = len(xc["nodes"]), len(xc["pipes"])
    sl = xc["slack"]
    role = [nd["role"] for nd in xc["nodes"]]
    phi = np.array([nd["phi_MW"] for nd in xc["nodes"]], float)
    fn = np.array([pp["f"] for pp in xc["pipes"]], int)
    tn = np.array([pp["t"] for pp in xc["pipes"]], int)
    K = np.array([pp["K"] for pp in xc["pipes"]], float)
    dec = np.array([pp["decay_kgs"] for pp in xc["pipes"]], float)
    w = np.abs(m)
    up = np.where(m >= 0, fn, tn)
    dn = np.where(m >= 0, tn, fn)
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        fai = np.where(w > tol_flow, np.exp(-dec / (w * mf)), 0.0)
    ths, thr = Ts - Ta, Tr - Ta
    # withdrawals q (kg/s) from phi and the solution temperatures
    q = np.zeros(nn)
    for i in range(nn):
        if role[i] == "load":
            q[i] = phi[i] * 1e3 / (s * cp * (Ts[i] - To))
        elif role[i] == "source":
            q[i] = phi[i] * 1e3 / (s * cp * (Tset - Tr[i]))      # phi < 0 -> q < 0 (injection)
    A = incidence(xc)
    cont = A @ m - q
    cont_ns = np.delete(cont, sl)
    out = {"continuity_kg_s": float(np.max(np.abs(cont_ns))) if cont_ns.size else 0.0,
           "continuity_worst_node": xc["nodes"][int(np.delete(np.arange(nn), sl)[np.argmax(np.abs(cont_ns))])]["label"]
           if cont_ns.size else None}
    lawscale = float(np.max(K * m * m)) if np.all(np.isfinite(K)) else float("nan")
    loops = xc.get("loops") or cycle_basis(xc)
    loop_res = [abs(float(np.sum(np.asarray(lp["signs"]) * K[lp["pipes"]] * m[lp["pipes"]] * w[lp["pipes"]])))
                for lp in loops]
    out["loop_law_rel"] = (max(loop_res) / lawscale) if loop_res and lawscale > 0 else 0.0
    out["n_loops_checked"] = len(loops)
    if p is not None:
        p = np.asarray(p, float)
        law = p[fn] - p[tn] - K * m * w
        out["pipe_law_rel"] = float(np.max(np.abs(law))) / lawscale if lawscale > 0 else float("nan")
    # supply mixing
    sup = np.zeros(nn)
    sin_w = np.bincount(dn, weights=w, minlength=nn)
    sin_h = np.bincount(dn, weights=w * fai * ths[up], minlength=nn)
    sout_w = np.bincount(up, weights=w, minlength=nn)
    for i in range(nn):
        if i == sl:
            conv = xc["slack_convention"]
            if conv == "mix" and sin_w[i] > 0:
                inj = max(sout_w[i] - sin_w[i], 0.0)
                sup[i] = (sin_w[i] + inj) * ths[i] - sin_h[i] - inj * (Tset - Ta)
            else:
                sup[i] = Ts[i] - Tset
            continue
        inj = max(-q[i], 0.0) if role[i] == "source" else 0.0
        win = sin_w[i] + inj
        if win <= 0:
            sup[i] = np.nan if np.isfinite(Ts[i]) else 0.0
            continue
        sup[i] = (win * ths[i] - sin_h[i] - inj * (Tset - Ta)) / win
    out["supply_K"] = float(np.nanmax(np.abs(sup))) if np.any(np.isfinite(sup)) else float("nan")
    out["supply_worst_node"] = xc["nodes"][int(np.nanargmax(np.abs(sup)))]["label"] if np.any(np.isfinite(sup)) else None
    # return mixing: return water runs dn -> up; inflow to node i from pipes whose up end is i
    rin_w = np.bincount(up, weights=w, minlength=nn)
    rin_h = np.bincount(up, weights=w * fai * thr[dn], minlength=nn)
    ret = np.zeros(nn)
    for i in range(nn):
        if role[i] == "load" and xc["load_return"] == "fixed":
            ret[i] = Tr[i] - To
            continue
        own = q[i] if role[i] == "load" else 0.0
        win = rin_w[i] + own
        if win <= 0:
            ret[i] = Tr[i] - To            # a sink without return inflow: Tr = To (sink_slack_Tr default)
            continue
        ret[i] = (win * thr[i] - rin_h[i] - own * (To - Ta)) / win
    out["return_K"] = float(np.nanmax(np.abs(ret)))
    out["return_worst_node"] = xc["nodes"][int(np.nanargmax(np.abs(ret)))]["label"]
    # slack power, nodal definition: s cp inj (Ts_set - Tr_slack), inj = -q_slack = -(A m)_slack
    inj_s = -(A @ m)[sl]
    out["slack_nodal_MW"] = float(s * cp * inj_s * (Tset - Tr[sl]) / 1e3)
    out["slack_supply_inflow_kg_s"] = float(sin_w[sl])
    out["n_negative_vs_orientation"] = int(np.sum(m < 0))
    return out


def _m_matrix(text: str, name: str) -> np.ndarray:
    """A numeric matrix 'name = [ ... ];' of a MATLAB data file (rows by newline or ';', '%' comments)."""
    import re
    m = re.search(r"(?<![\w.])" + re.escape(name) + r"\s*=\s*\[(.*?)\]", text, re.S)
    if m is None:
        raise ValueError(f"matrix {name} not found")
    rows = []
    for line in m.group(1).replace("...", " ").splitlines():
        line = line.split("%")[0]
        for part in line.split(";"):
            vals = [float(x) for x in re.split(r"[\s,]+", part.strip()) if x]
            if vals:
                rows.append(vals)
    widths = {len(r) for r in rows}
    if len(widths) != 1:
        raise ValueError(f"matrix {name}: ragged rows {sorted(widths)}")
    return np.array(rows, float)


def ies134_phi_raw(demo_dir: str, abc: int) -> tuple:
    """IES134 heat node demands phi (MW, 104 nodes) rebuilt from the legacy Demo text files with the MAIN.m rules,
    without iescore (policy gate IES134-A-PHI): nodeH(52:103, 3) = time_hload(abc, :) (MAIN.m:121), nodeH(51, 4) =
    0.114 when it is 0 (MAIN.m:118-120), load_H = nodeH(:, 3), supply_H = nodeH(:, 4), dis_power_H = nodeH(:, 5) with
    the device heat outputs written at the device tables' node columns (EB(:,1) <- EB(:,3) + TS(:,2) for the TS row at
    the same node, GB(:,1) <- GB(:,3); MAIN.m:137-138 writes them at the hard-coded nodes [77 95] and [82 91 58]),
    cload_H = load_H - supply_H - dis_power_H (MAIN.m:139); the slack (type 1) carries no demand (phi 0).
    Returns (phi, info); info says whether MAIN.m's hard-coded node lists give the same vector."""
    d = Path(demo_dir)
    th = (d / "Hdata.m").read_text(encoding="latin-1")
    td = (d / "EB_GB_TS_EC.m").read_text(encoding="latin-1")
    nodeH, thl = _m_matrix(th, "nodeH"), _m_matrix(th, "time_hload")
    EB, GB, TS = _m_matrix(td, "EB"), _m_matrix(td, "GB"), _m_matrix(td, "TS")
    k = int(abc) - 1
    nodeH = nodeH.copy()
    rule51 = bool(nodeH[50, 3] == 0)
    if rule51:
        nodeH[50, 3] = 0.114
    nodeH[51:103, 2] = thl[k, :]
    load, supply, dis = nodeH[:, 2].copy(), nodeH[:, 3].copy(), nodeH[:, 4].copy()
    dis_main = dis.copy()
    ts_at = {int(r[0]): float(r[1]) for r in TS}
    for r in EB:
        node = int(r[0])
        dis[node - 1] = float(r[2]) + ts_at.get(node, 0.0)
    for r in GB:
        dis[int(r[0]) - 1] = float(r[2])
    dis_main[[76, 94]] = EB[:, 2] + TS[:, 1]
    dis_main[[81, 90, 57]] = GB[:, 2]
    phi = load - supply - dis
    phi_main = load - supply - dis_main
    slack = np.where(nodeH[:, 1] == 1)[0]
    phi[slack] = 0.0
    phi_main[slack] = 0.0
    info = {"n_nodes": int(nodeH.shape[0]), "slack_rows_1based": [int(i) + 1 for i in slack],
            "nodeH51_supply_rule_applied": rule51, "abc": int(abc),
            "device_heat_MW": {"EB": EB[:, 2].tolist(), "TS": TS[:, 1].tolist(), "GB": GB[:, 2].tolist()},
            "device_nodes": {"EB": EB[:, 0].astype(int).tolist(), "TS": TS[:, 0].astype(int).tolist(),
                             "GB": GB[:, 0].astype(int).tolist()},
            "main_m_hardcoded_nodes_give_same_phi": bool(np.array_equal(phi, phi_main)),
            "files_sha256": {f: sha256_file(d / f) for f in ("Hdata.m", "EB_GB_TS_EC.m", "MAIN.m")}}
    return phi, info


def jsonable(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


def dump_json(obj, path):
    Path(path).write_text(json.dumps(obj, indent=1, default=jsonable), encoding="utf-8")
