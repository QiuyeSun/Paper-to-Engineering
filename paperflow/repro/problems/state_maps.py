"""CanonicalState maps of the trusted side (parent side; needs iescore).

    electric_state(bus_ids, res)                     ElectricResult -> CanonicalState (Vm pu, Va rad)
    rebuild_electric(net, state, bus_ids, tol)       CanonicalState -> ElectricResult by a ZERO-ITERATION iescore solve
                                                     (solve_power_flow with max_it=0 from the state's voltages:
                                                     slack Pg, PV/REF Qg and branch flows at exactly that state;
                                                     converged = mismatch < tol)
    thermal_state(carrier, net, res, node_ids, pipe_ids)   ThermalResult -> CarrierState (m kg/s, Ts/Tr degC, p Pa)
    thermal_arrays(carrier_state, node_ids, pipe_ids)      CarrierState -> full-size (m, p, Ts, Tr)
    rebuild_thermal(net, carrier_state, ...)         CarrierState -> ThermalResult (iescore assemble_result; converged
                                                     from check_result at the given tolerances)
    trusted_rows(case, state)                        trusted residual rows of a state on the case's networks:
                                                     electric nodal mismatch (MVA), heat/cold continuity (kg/s),
                                                     law (relative), supply/return (K), check_result ok

Conventions: canonical Va = deg2rad(iescore Va_deg); heat p is relative to the slack node (p[slack] = 0), NaN at
MH1-pruned nodes; m = 0 on pruned pipes; Ts/Tr NaN where undefined (iescore conventions, api.state units).
Iteration counts are never taken from a rebuild (a rebuild has 0 iterations by construction).
"""
from __future__ import annotations

import warnings
from typing import Mapping, Optional, Sequence

import numpy as np

from ._iescore import ensure_iescore
from .ports_np._api import api

ensure_iescore()

from iescore import electric as E  # noqa: E402
from iescore import thermal as T  # noqa: E402

from . import netdoc  # noqa: E402

REBUILD_TOL = 1e-12                       # iescore_electric_tight (cases/s6/policy_v3.yaml run_settings)


# ====================================================================================================== electric
def electric_state(bus_ids: Sequence, res, **kw):
    """CanonicalState of an iescore ElectricResult (all buses)."""
    return api.CanonicalState.electric_state([str(b) for b in bus_ids], np.asarray(res.Vm, float),
                                             np.deg2rad(np.asarray(res.Va_deg, float)), **kw)


def electric_arrays(state, bus_ids: Sequence) -> tuple:
    """(Vm [pu], Va [rad]) of every bus, aligned with bus_ids."""
    if state.electric is None:
        raise ValueError("state has no electric carrier")
    c = state.electric
    pos = {b: i for i, b in enumerate(c.ids["bus"])}
    try:
        rows = [pos[str(b)] for b in bus_ids]
    except KeyError as e:
        raise ValueError(f"state has no bus {e.args[0]!r}") from None
    return np.asarray(c.values["Vm"], float)[rows], np.asarray(c.values["Va"], float)[rows]


def rebuild_electric(net, state, bus_ids: Optional[Sequence] = None, *, tol: float = REBUILD_TOL) -> tuple:
    """(ElectricResult, diagnostics) at exactly the state's voltages: one iescore solve_power_flow with max_it=0
    and start 'case' from bus Vm/Va set to the state (|V| at voltage-controlled buses becomes Vg, as in every
    iescore solve; diagnostics max_dVm/max_dVa compare the rebuilt voltages with the state, so a state whose PV/REF
    magnitude is not Vg shows here)."""
    ids = list(bus_ids) if bus_ids is not None else list(net.bus_labels)
    Vm, Va = electric_arrays(state, ids)
    n2 = net.copy()
    n2.bus[:, E.VM] = Vm
    n2.bus[:, E.VA] = np.rad2deg(Va)
    opts = E.ElectricOptions(tol=float(tol), max_it=0, start="case", enforce_q_lims=False)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with np.errstate(all="ignore"):
            res = E.solve_power_flow(n2, opts)
    diag = {"iterations": int(res.iterations), "converged": bool(res.converged),
            "max_mismatch_pu": float(res.max_mismatch_pu), "tol": float(tol),
            "max_dVm_vs_state": float(np.max(np.abs(res.Vm - Vm), initial=0.0)),
            "max_dVa_vs_state_rad": float(np.max(np.abs(np.deg2rad(res.Va_deg) - Va), initial=0.0))}
    return res, diag


def electric_mismatch_MVA(net, res) -> float:
    """max |specified - computed| nodal power (MVA) at an ElectricResult (iescore.electric.nodal_mismatch)."""
    return float(np.max(np.abs(E.nodal_mismatch(net, res)), initial=0.0))


# ====================================================================================================== thermal
def thermal_state(carrier: str, res, node_ids: Sequence, pipe_ids: Sequence):
    """CarrierState of an iescore ThermalResult (full size; NaN where iescore reports none)."""
    return api.CanonicalState.thermal(carrier, [str(i) for i in node_ids], [str(k) for k in pipe_ids],
                                      np.asarray(res.m, float), np.asarray(res.Ts, float), np.asarray(res.Tr, float),
                                      np.asarray(res.p, float))


def thermal_arrays(cstate, node_ids: Sequence, pipe_ids: Sequence) -> tuple:
    """Full-size (m, p, Ts, Tr) aligned with the network's node / pipe order (p NaN when the state has none)."""
    npos = {b: i for i, b in enumerate(cstate.ids.get("node", ()))}
    ppos = {b: i for i, b in enumerate(cstate.ids.get("pipe", ()))}
    try:
        nrows = [npos[str(i)] for i in node_ids]
        prows = [ppos[str(k)] for k in pipe_ids]
    except KeyError as e:
        raise ValueError(f"{cstate.carrier} state lacks element {e.args[0]!r}") from None
    v = cstate.values
    m = np.asarray(v["m"], float)[prows]
    Ts = np.asarray(v["Ts"], float)[nrows]
    Tr = np.asarray(v["Tr"], float)[nrows]
    p = np.asarray(v["p"], float)[nrows] if "p" in v else np.full(len(nrows), np.nan)
    return m, p, Ts, Tr


def rebuild_thermal(net, cstate, node_ids: Sequence, pipe_ids: Sequence, *, tol_mass: float = 1e-9,
                    tol_law_rel: float = 1e-8, tol_T: float = 1e-8, solver: str = "s9-state",
                    pressure_from_flows: bool = False) -> tuple:
    """(ThermalResult, check) at exactly the state: iescore assemble_result (withdrawals, slack powers, losses,
    pipe-end temperatures) with converged = check_result(...)['ok'] at the given tolerances (defaults: the S9 T-tier
    thresholds; law_rel is iescore's law residual relative to max K m^2).  A missing or NaN pressure at an active
    node fails the law check (it is never replaced by 0); pressure_from_flows=True rebuilds p along a spanning tree
    of the active pipes (rebuild_pressure) for a state whose layout has no nodal pressures, so that the law residual
    is the loop residual."""
    m, p, Ts, Tr = thermal_arrays(cstate, node_ids, pipe_ids)
    na, pa = T.active_network(net)
    if pressure_from_flows:
        p = rebuild_pressure(net, m)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with np.errstate(all="ignore"):
            res = T.assemble_result(net, m, p, Ts, Tr, na, pa, converged=False, solver=solver)
            chk = T.check_result(net, res, tol_mass=tol_mass, tol_law_rel=tol_law_rel, tol_T=tol_T)
    res.converged = bool(chk.get("ok"))
    return res, chk


def rebuild_pressure(net, m) -> np.ndarray:
    """Nodal pressures (Pa, slack 0, NaN at pruned nodes) from pipe flows along a breadth-first spanning tree of
    the active pipes from the slack: p_to = p_from - K m|m| (K = net.K_at(m)); the law then holds exactly on tree
    pipes and its residual on the other pipes is the loop pressure mismatch."""
    m = np.asarray(m, float)
    na, pa = T.active_network(net)
    mm = np.where(pa, m, 0.0)
    with np.errstate(all="ignore"):
        dp = net.K_at(mm) * mm * np.abs(mm)
    p = np.full(net.n, np.nan)
    p[int(net.slack)] = 0.0
    adj: dict = {}
    for k in np.flatnonzero(pa):
        f, t = int(net.fn[k]), int(net.tn[k])
        adj.setdefault(f, []).append((k, t, -1.0))
        adj.setdefault(t, []).append((k, f, 1.0))
    queue = [int(net.slack)]
    while queue:
        i = queue.pop(0)
        for k, j, sgn in adj.get(i, ()):
            if np.isnan(p[j]):
                p[j] = p[i] + sgn * dp[k]
                queue.append(j)
    p[~na] = np.nan
    return p


# ====================================================================================================== rows
def trusted_rows(case: Mapping, state, *, tol_mass: float = 1e-9, tol_law_rel: float = 1e-8,
                 tol_T: float = 1e-8) -> dict:
    """{row: value} of a state on the case's networks, for every carrier the state holds:
    'electric.mismatch_MVA' (iescore nodal mismatch at the zero-iteration rebuild), 'electric.rebuild_dVm_pu';
    '<heat|cold>.continuity_kg_s', '.law_rel', '.supply_K', '.return_K', '.check_ok', '.slack_exact_MW'."""
    out = {}
    carriers = case["carriers"]
    if state.electric is not None and "electric" in carriers:
        net = netdoc.electric_net(carriers["electric"])
        res, diag = rebuild_electric(net, state, carriers["electric"]["bus_ids"])
        out["electric.mismatch_MVA"] = electric_mismatch_MVA(net, res)
        out["electric.rebuild_dVm_pu"] = diag["max_dVm_vs_state"]
    for name in ("heat", "cold"):
        cs = getattr(state, name)
        if cs is None or name not in carriers:
            continue
        doc = carriers[name]
        net = netdoc.thermal_net(doc, name)
        res, chk = rebuild_thermal(net, cs, netdoc.node_ids_of(doc), netdoc.pipe_ids_of(doc), tol_mass=tol_mass,
                                   tol_law_rel=tol_law_rel, tol_T=tol_T)
        out.update({f"{name}.continuity_kg_s": chk.get("continuity"), f"{name}.law_rel": chk.get("law_rel"),
                    f"{name}.supply_K": chk.get("supply"), f"{name}.return_K": chk.get("return"),
                    f"{name}.check_ok": bool(chk.get("ok")), f"{name}.slack_exact_MW": float(res.slack_exact)})
    return out


__all__ = ["REBUILD_TOL", "electric_state", "electric_arrays", "rebuild_electric", "electric_mismatch_MVA",
           "thermal_state", "thermal_arrays", "rebuild_thermal", "rebuild_pressure", "trusted_rows"]
