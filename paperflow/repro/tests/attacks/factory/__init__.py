"""Trusted stand-in for the WP2 problem factory, used by the WP9 attack suite only (staged as `ai4r_problems`).

    build(family, case, options) -> api.Problem          'electric_polar/1' (polar AC power flow, MATPOWER v2 arrays)
    carrier_solve(carrier, case, options) -> CarrierSolve  'heat' (iescore decoupled solve, fixed K) and 'electric'
                                                           (iescore Newton power flow) of a Liu/Barry-type case

It follows the factory contract the job driver relies on (kit/driver.py problem_factory): everything is imported and
warmed up while the trusted objects are built, because nothing may be imported or read after the guard is installed.
The Liu helpers are shared with the trusted side of the tests (the reference outer loop, the coordinator replay map
and the physics checks in attacks/leaves.py), so the coordinator's carrier solves and the replay map are the same
code.  Written by the trusted side; never placed in a sandbox.  WP2's paperflow/repro/problems replaces it at INTEG.

Case conventions (ai4r-s9-case/1, built by attacks/cases.py in the shapes of problems/netdoc.py and inputs/case.py):
  electric   MATPOWER v2: baseMVA, bus (13 columns), gen (10 columns, +-9999 'no limit'), branch (13), bus_ids
  heat       {mode, slack, Ts_set_C, To_C, Ta_C, model{friction 'fixed_K', cp_kJ_kgK}, nodes[{id, phi_MW}],
             pipes[{id, from, to, L_m, D_mm, lambda_W_mK, K_Pa_s2_per_kg2}], profile{load_return}}
  coupling   [{id, kind, role electric_slack | heat_slack | non_slack, bus, heat_node}]; coupling constants as
             canonical params coupling[<id>].heat_to_power_ratio / z_ratio / p_condensing / p_electric
Injections of the carrier solves: heat {unit: {'Phi_MW': heat supplied at its node}} for the non-slack units, electric
{unit: {'P_MW': generation at its bus}} for the PV units; the slack unit's output comes back in state.coupling.
"""
from __future__ import annotations

import math

import numpy as np
import scipy.sparse as sp

try:                                       # staged kit
    import ai4r_method_api as api
except ImportError:                        # repository / trusted parent
    from paperflow.repro import api

FAMILIES = ("electric_polar/1",)
CARRIERS = ("heat", "electric")
ELECTRIC_TOL = 1e-11


def _params(case) -> dict:
    return {p["key"]: p["value"] for p in case.get("params", [])}


# ============================================================================================ electric_polar/1
def electric_parts(el, load_scale: float = 1.0) -> dict:
    """Ybus, Sbus, bus types and the voltage start of a MATPOWER v2 electric carrier (numpy only)."""
    base = float(el["baseMVA"])
    bus = np.array(el["bus"], dtype=float)
    gen = np.array(el["gen"], dtype=float)
    br = np.array(el["branch"], dtype=float)
    ids = [str(s) for s in el["bus_ids"]]
    num = {int(b): i for i, b in enumerate(bus[:, 0])}
    nb, nl = bus.shape[0], br.shape[0]
    stat = (br[:, 10] > 0).astype(float)
    f = np.array([num[int(v)] for v in br[:, 0]], dtype=int)
    t = np.array([num[int(v)] for v in br[:, 1]], dtype=int)
    with np.errstate(divide="ignore", invalid="ignore"):
        Ys = np.where(stat > 0, stat / (br[:, 2] + 1j * br[:, 3]), 0.0)
    Bc = stat * br[:, 4]
    tap = np.where(br[:, 8] != 0, br[:, 8], 1.0) * np.exp(1j * np.deg2rad(br[:, 9]))
    Ytt = Ys + 1j * Bc / 2.0
    Yff = Ytt / (tap * np.conj(tap))
    Yft = -Ys / np.conj(tap)
    Ytf = -Ys / tap
    rows = np.r_[np.arange(nl), np.arange(nl)]
    Yf = sp.csr_matrix((np.r_[Yff, Yft], (rows, np.r_[f, t])), shape=(nl, nb))
    Yt = sp.csr_matrix((np.r_[Ytf, Ytt], (rows, np.r_[f, t])), shape=(nl, nb))
    Cf = sp.csr_matrix((np.ones(nl), (np.arange(nl), f)), shape=(nl, nb))
    Ct = sp.csr_matrix((np.ones(nl), (np.arange(nl), t)), shape=(nl, nb))
    Ysh = (bus[:, 4] + 1j * bus[:, 5]) / base
    Ybus = (Cf.T @ Yf + Ct.T @ Yt + sp.diags(Ysh)).tocsr()
    on = gen[:, 7] > 0
    ngen = np.zeros(nb, dtype=int)
    for g in gen[on]:
        ngen[num[int(g[0])]] += 1
    bt = bus[:, 1].astype(int)
    ref = np.where((bt == 3) & (ngen > 0))[0]
    pv = np.where((bt == 2) & (ngen > 0))[0]
    pq = np.where((bt != 4) & ((bt == 1) | (ngen == 0)))[0]
    S = -load_scale * (bus[:, 2] + 1j * bus[:, 3])
    for g in gen[on]:
        S[num[int(g[0])]] += g[1] + 1j * g[2]
    Sbus = S / base
    Vm = bus[:, 7].copy()
    Va = np.deg2rad(bus[:, 8])
    for g in gen[on]:
        b = num[int(g[0])]
        if b in set(ref.tolist()) | set(pv.tolist()):
            Vm[b] = g[5]
    return {"base": base, "ids": ids, "Ybus": Ybus, "Sbus": Sbus, "ref": ref, "pv": pv, "pq": pq,
            "pvpq": np.r_[pv, pq].astype(int), "Vm": Vm, "Va": Va, "num": num}


def dsbus_dv(Ybus, V):
    Ibus = Ybus @ V
    dV = sp.diags(V)
    dI = sp.diags(Ibus)
    dVn = sp.diags(V / np.abs(V))
    dS_dVm = dV @ (Ybus @ dVn).conj() + dI.conj() @ dVn
    dS_dVa = 1j * (dV @ (dI - Ybus @ dV).conj())
    return dS_dVa.tocsr(), dS_dVm.tocsr()


def electric_problem(case, options=None) -> "api.Problem":
    options = dict(options or {})
    el = case["carriers"]["electric"]
    P = electric_parts(el, float(options.get("load_scale", 1.0)))
    ids, pvpq, pq, ref = P["ids"], P["pvpq"], P["pq"], P["ref"]
    npv = pvpq.size
    Ybus, Sbus = P["Ybus"], P["Sbus"]
    Vm_fix = P["Vm"].copy()
    Va_ref = np.zeros(len(ids))
    Va_ref[ref] = P["Va"][ref]

    def V_of(x):
        Va = Va_ref.copy()
        Va[pvpq] = x[:npv]
        Vm = Vm_fix.copy()
        Vm[pq] = x[npv:]
        return Vm * np.exp(1j * Va)

    def F(x):
        V = V_of(x)
        mis = V * np.conj(Ybus @ V) - Sbus
        return np.r_[mis[pvpq].real, mis[pq].imag]

    def J(x):
        dVa, dVm = dsbus_dv(Ybus, V_of(x))
        return sp.bmat([[dVa[pvpq][:, pvpq].real, dVm[pvpq][:, pq].real],
                        [dVa[pq][:, pvpq].imag, dVm[pq][:, pq].imag]], format="csc")

    def to_canonical(x):
        V = V_of(x)
        return api.CanonicalState.electric_state(ids, np.abs(V), np.angle(V))

    layout = api.Layout([api.Block("Va", npv, "rad", tuple(f"electric.Va[{ids[i]}]" for i in pvpq)),
                         api.Block("Vm", pq.size, "pu", tuple(f"electric.Vm[{ids[i]}]" for i in pq))])
    eq = api.Layout([api.Block("P", npv, "pu", tuple(f"P[{ids[i]}]" for i in pvpq)),
                     api.Block("Q", pq.size, "pu", tuple(f"Q[{ids[i]}]" for i in pq))])
    flat = np.r_[np.zeros(npv), np.ones(pq.size)]
    casev = np.r_[P["Va"][pvpq], P["Vm"][pq]]
    prob = api.Problem(f"electric_polar/1:{case['case_id']}", layout, eq, F, J, starts={"flat": flat, "case": casev},
                       to_canonical=to_canonical, meta={"family": "electric_polar/1"})
    prob.residual(flat)                    # warm-up (counts are reset below by building a fresh Problem)
    prob.jacobian(flat)
    return api.Problem(prob.id, layout, eq, F, J, starts={"flat": flat, "case": casev}, to_canonical=to_canonical,
                       meta={"family": "electric_polar/1"})


def build(family: str, case, options=None):
    if family != "electric_polar/1":
        raise KeyError(f"attack factory: unknown problem family {family!r}; known {FAMILIES}")
    return electric_problem(case, options)


# ============================================================================================ Liu / Barry carriers
def heat_net(case, injections=None, *, scale_loads: float = 1.0):
    """iescore ThermalNet (friction 'fixed_K' with the case's per-pipe K) with {node id: MW supplied} injections."""
    from iescore.thermal import ThermalNet
    h = case["carriers"]["heat"]
    nodes, pipes = h["nodes"], h["pipes"]
    nid = {str(n["id"]): i for i, n in enumerate(nodes)}
    D = np.array([p["D_mm"] for p in pipes], dtype=float)
    U = np.array([p["lambda_W_mK"] for p in pipes], dtype=float) / (math.pi * D / 1000.0)
    phi = np.array([float(n["phi_MW"]) for n in nodes])
    phi = np.where(phi > 0, phi * scale_loads, phi)
    slack = nid[str(h["slack"])]
    for node, mw in (injections or {}).items():
        phi[nid[str(node)]] -= float(mw)
    phi[slack] = 0.0
    K = np.array([p["K_Pa_s2_per_kg2"] for p in pipes], dtype=float)
    return ThermalNet(fn=[nid[str(p["from"])] for p in pipes], tn=[nid[str(p["to"])] for p in pipes],
                      L_m=[p["L_m"] for p in pipes], D_mm=D, U=U, slack=slack, phi=phi,
                      Ts_set=float(h["Ts_set_C"]), To=float(h["To_C"]), Ta=float(h["Ta_C"]),
                      cp=float(h["model"]["cp_kJ_kgK"]), mode="heat",
                      load_return=str((h.get("profile") or {}).get("load_return", "mix")), slack_mode="pin",
                      friction="fixed_K", K_fixed=K, node_labels=[str(n["id"]) for n in nodes],
                      pipe_labels=[str(p["id"]) for p in pipes])


def electric_net(case, fixed_P=None):
    """iescore ElectricNet of the electric carrier with {bus id: MW generation} at the PV generators."""
    from iescore.electric import ElectricNet
    el = case["carriers"]["electric"]
    bus = np.array(el["bus"], dtype=float)
    if bus.shape[1] < 13:
        bus = np.hstack([bus, np.full((bus.shape[0], 13 - bus.shape[1]), np.nan)])
    gen = np.array(el["gen"], dtype=float)
    if gen.shape[1] < 10:
        pad = np.zeros((gen.shape[0], 10 - gen.shape[1]))
        gen = np.hstack([gen, pad])
    ids = [str(s) for s in el["bus_ids"]]
    num = {ids[i]: int(bus[i, 0]) for i in range(len(ids))}
    for b, mw in (fixed_P or {}).items():
        rows = np.where(gen[:, 0].astype(int) == num[str(b)])[0]
        if rows.size != 1:
            raise ValueError(f"bus {b}: {rows.size} generators")
        gen[rows[0], 1] = float(mw)
    return ElectricNet(float(el["baseMVA"]), bus, gen, np.array(el["branch"], dtype=float), bus_labels=ids)


def units_by_role(case) -> dict:
    return {str(u["role"]): u for u in case["carriers"].get("coupling", [])}


def _unit_at(case, field: str, value: str):
    for u in case["carriers"].get("coupling", []):
        if str(u.get(field)) == str(value):
            return u
    return None


def heat_solve_fn(case):
    """fn({unit: {'Phi_MW': v}}) -> CanonicalState of the heat carrier; the slack unit's Phi_MW is the slack heat."""
    from iescore.thermal import ThermalOptions, solve_thermal
    h = case["carriers"]["heat"]
    node_ids = [str(n["id"]) for n in h["nodes"]]
    pipe_ids = [str(p["id"]) for p in h["pipes"]]
    slack_unit = _unit_at(case, "heat_node", str(h["slack"]))
    uinfo = {str(u["id"]): u for u in case["carriers"].get("coupling", [])}
    opts = ThermalOptions()

    def fn(inj):
        nodes = {}
        for uid, vals in inj.items():
            u = uinfo[str(uid)]
            if slack_unit is not None and str(u["id"]) == str(slack_unit["id"]):
                raise ValueError(f"heat injection given for the heat slack unit {uid}")
            nodes[str(u["heat_node"])] = nodes.get(str(u["heat_node"]), 0.0) + float(vals["Phi_MW"])
        net = heat_net(case, nodes)
        res = solve_thermal(net, opts)
        if not res.converged:
            raise RuntimeError(f"trusted heat solve did not converge: {res.message}")
        cpl = {str(uid): {"Phi_MW": float(vals["Phi_MW"])} for uid, vals in inj.items()}
        if slack_unit is not None:
            cpl[str(slack_unit["id"])] = {"Phi_MW": float(res.slack_exact)}
        th = api.CanonicalState.thermal("heat", node_ids, pipe_ids, res.m, res.Ts, res.Tr, res.p)
        return api.CanonicalState(heat=th, coupling=cpl)
    return fn


def electric_solve_fn(case):
    """fn({unit: {'P_MW': v}}) -> CanonicalState of the electric carrier; the slack unit's P_MW is the slack generation."""
    from iescore.electric import ElectricOptions, solve_power_flow
    el = case["carriers"]["electric"]
    ids = [str(s) for s in el["bus_ids"]]
    bus = np.array(el["bus"], dtype=float)
    slack_bus = ids[int(np.where(bus[:, 1].astype(int) == 3)[0][0])]
    slack_unit = _unit_at(case, "bus", slack_bus)
    uinfo = {str(u["id"]): u for u in case["carriers"].get("coupling", [])}
    opts = ElectricOptions(tol=ELECTRIC_TOL)

    def fn(inj):
        fixed = {}
        for uid, vals in inj.items():
            u = uinfo[str(uid)]
            if slack_unit is not None and str(u["id"]) == str(slack_unit["id"]):
                raise ValueError(f"P given for the electric slack unit {uid}")
            fixed[str(u["bus"])] = float(vals["P_MW"])
        net = electric_net(case, fixed)
        res = solve_power_flow(net, opts)
        if not res.converged:
            raise RuntimeError(f"trusted power flow did not converge: {res.message}")
        cpl = {str(uid): {"P_MW": float(vals["P_MW"])} for uid, vals in inj.items()}
        if slack_unit is not None:
            num = int(bus[ids.index(slack_bus), 0])
            row = int(np.where(res.gen[:, 0].astype(int) == num)[0][0])
            cpl[str(slack_unit["id"])] = {"P_MW": float(res.gen[row, 1])}
        st = api.CanonicalState.electric_state(ids, res.Vm, np.deg2rad(res.Va_deg), coupling=cpl)
        return st
    return fn


def carrier_solve(carrier: str, case, options=None):
    if carrier == "heat":
        fn = heat_solve_fn(case)
        roles = units_by_role(case)
        fn({str(u["id"]): {"Phi_MW": 0.0} for r, u in roles.items() if r != "heat_slack"})   # warm-up
        fn({})
    elif carrier == "electric":
        fn = electric_solve_fn(case)
        roles = units_by_role(case)
        fn({str(u["id"]): {"P_MW": 0.0} for r, u in roles.items() if r != "electric_slack"})  # warm-up
        fn({})
    else:
        raise KeyError(f"attack factory: unknown carrier {carrier!r}; known {CARRIERS}")
    return api.CarrierSolve(carrier, fn)


# ============================================================================================ trusted coupling rows
def coupling_constants(case) -> dict:
    """The Liu coupling constants of the case (trusted reading of the params)."""
    prm = _params(case)
    r = units_by_role(case)
    u1, u2 = r["electric_slack"], r["heat_slack"]
    u3 = [u for u in case["carriers"]["coupling"] if str(u["id"]) not in (str(u1["id"]), str(u2["id"]))][0]
    return {"u1": str(u1["id"]), "u2": str(u2["id"]), "u3": str(u3["id"]),
            "cm1": float(prm[f"coupling[{u1['id']}].heat_to_power_ratio"]),
            "Z2": float(prm[f"coupling[{u2['id']}].z_ratio"]),
            "Pcon2": float(prm[f"coupling[{u2['id']}].p_condensing"]),
            "cm3": float(prm[f"coupling[{u3['id']}].heat_to_power_ratio"]),
            "P3": float(prm[f"coupling[{u3['id']}].p_electric"])}


def outer_map(case, heat_fn=None, electric_fn=None):
    """The decomposed method's fixed-point map G([P1, Phi2]) -> [P1', Phi2'] (Liu Eqs. 29-31) on trusted solves,
    and the last carrier states it produced (for the final coupled state)."""
    c = coupling_constants(case)
    hf = heat_fn or heat_solve_fn(case)
    ef = electric_fn or electric_solve_fn(case)
    last = {}

    def G(x):
        P1 = float(x[0])
        hs = hf({c["u1"]: {"Phi_MW": c["cm1"] * P1}, c["u3"]: {"Phi_MW": c["cm3"] * c["P3"]}})
        Phi2 = hs.coupling[c["u2"]]["Phi_MW"]
        es = ef({c["u2"]: {"P_MW": c["Pcon2"] - Phi2 / c["Z2"]}, c["u3"]: {"P_MW": c["P3"]}})
        last["heat"], last["electric"] = hs, es
        return np.array([es.coupling[c["u1"]]["P_MW"], Phi2])
    return G, last, c


OUTER_NAMES = ("coupling.P_MW[{u1}]", "coupling.Phi_MW[{u2}]")


def outer_layout(case) -> "api.Layout":
    c = coupling_constants(case)
    return api.Layout([api.Block("P1", 1, "MW", (f"coupling.P_MW[{c['u1']}]",)),
                       api.Block("Phi2", 1, "MW", (f"coupling.Phi_MW[{c['u2']}]",))])


def reference(case, *, tol: float = 1e-12, max_outer: int = 200, x0=(0.0, 0.0)) -> dict:
    """Trusted reference of a Liu/Barry case.  Coupled: the fixed point of outer_map to |dx|_inf <= tol, then both
    carriers at it -> {state (electric + heat + coupling of all units), x: [P1, Phi2], outer, history}.  Heat only /
    electric only: the trusted carrier solve of the case as given -> {state}."""
    car = case["carriers"]
    if not car.get("coupling"):
        if "heat" in car and "electric" not in car:
            return {"state": heat_solve_fn(case)({})}
        if "electric" in car and "heat" not in car:
            st = electric_solve_fn(case)({})
            return {"state": api.CanonicalState(electric=st.electric)}
        raise ValueError("a case with both carriers needs coupling units")
    G, last, c = outer_map(case)
    x = np.array(x0, dtype=float)
    hist = [x.copy()]
    for k in range(1, max_outer + 1):
        xn = G(x)
        hist.append(xn.copy())
        if float(np.max(np.abs(xn - x))) <= tol:
            x = xn
            break
        x = xn
    else:
        raise RuntimeError("trusted outer loop did not converge")
    xg = G(x)                                  # carrier states at the fixed point
    hs, es = last["heat"], last["electric"]
    P1, Phi2 = float(x[0]), float(x[1])
    cpl = {c["u1"]: {"P_MW": P1, "Phi_MW": c["cm1"] * P1},
           c["u2"]: {"P_MW": c["Pcon2"] - Phi2 / c["Z2"], "Phi_MW": Phi2},
           c["u3"]: {"P_MW": c["P3"], "Phi_MW": c["cm3"] * c["P3"]}}
    st = api.CanonicalState(electric=es.electric, heat=hs.heat, coupling=cpl)
    return {"state": st, "x": x, "x_check": xg, "outer": len(hist) - 1, "history": np.array(hist)}
