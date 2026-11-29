"""Trusted single-carrier solves for coordinators: carrier_solve(carrier, case, options) -> api.CarrierSolve.

    heat = carrier_solve("heat", case_doc)                     # iescore M2 ('decoupled') at iescore_M2_tight
    st = heat({"Source1": {"Phi_MW": 0.9}, "Source3": {"Phi_MW": 0.4}})
    st.heat (m, Ts, Tr, p), st.coupling["Source2"]["Phi_MW"]  # the heat-slack unit's output (slack_exact)
    el = carrier_solve("electric", case_doc)                   # iescore solve_power_flow at iescore_electric_tight
    st = el({"Source2": {"P_MW": 0.3}, "Source3": {"P_MW": 0.5}})
    st.electric (Vm, Va), st.coupling["Source1"]["P_MW"]      # the electric-slack unit's output

Units are the case's carriers.coupling entries.  A unit takes part in the heat (cold) solve through its 'heat_node'
('cold_node') and in the electric solve through its 'bus' (and optionally 'gen', a generator id of that bus).  The
unit at the network's slack is the OUTPUT of that carrier (heat: the slack's enthalpy-exact power, or 'nodal' with
options slack_power; electric: the solved Pg of its generator); every other unit is an INPUT: heat
phi[node] = phi_case[node] - Phi_MW (a supply), electric Pg = P_MW at its generator.  Units not named in a call keep
the case's values.  The returned coupling map holds the heat (cold) inputs named in the call and the slack output;
for the electric carrier it holds the Pg of every input unit's generator and the slack output.  A declared role
containing 'slack' must agree with the network's slack (checked once).

Each call is a pure function of its injections: the network is rebuilt from the case and solved from a cold start
(no warm start, no state between calls), so the trusted parent reproduces a candidate's carrier calls bit for bit
when it replays a coordinator (FixedPointProblem over these solves).  A solve that does not converge raises
CarrierSolveError (never a silently wrong state).  Electric outputs come from the ZERO-ITERATION REBUILD of the
returned state (state_maps.rebuild_electric): the slack power reported is that of the canonical state the call
returns, so the evaluator recomputes it from the state alone; it agrees with iescore's own result to within the
round-off floor max(1e-12 MW, c eps S_el baseMVA) (checked on every call; the record keeps both).

Run settings (cases/s6/policy_v3.yaml run_settings):
    iescore_M2_tight        ThermalOptions(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000,
                            stall_outer=400), solver 'decoupled' (with iescore's relaxation ladder); heat/cold default
    iescore_M2_default      ThermalOptions() (report-only use)
    iescore_electric_tight_floor   (electric default) ElectricOptions(tol=tol_eff, max_it=30), start 'case', no Q
                            limits, tol_eff = max(1e-12, c eps S_el), c = 10, eps = 2.220446049250313e-16,
                            S_el = max_i sum_j |Y_ij| (case data only; electric_floor below repeats xval/floor.py's
                            makeYbus).  It equals iescore_electric_tight wherever 10 eps S_el <= 1e-12 and counts as it
                            (policy_v3 rule R9); on the 1 MVA Barry case 1e-12 lies below the round-off floor of the
                            mismatch (S_el = 1.49e4, tol_eff = 3.31e-11 p.u.) and the tight solve stalls.
    iescore_electric_tight  ElectricOptions(tol=1e-12), start 'case', no Q limits, max_it 30
Everything is imported and one solve is run at construction (warm-up), because nothing may be imported or read after
the job driver's import guard is installed; the warm-up does not count as a call.  A CarrierSolveError raised inside a
candidate's run reads no source file under the guard: the driver extracts traceback frames without source lines
(kit/driver.py _error_record, lookup_lines=False), so no linecache pre-warming is needed here.
"""
from __future__ import annotations

import cmath
import dataclasses
import math
import warnings
from typing import Mapping, Optional

import numpy as np

from ._iescore import ensure_iescore
from .ports_np._api import api

ensure_iescore()

from iescore import electric as E  # noqa: E402
from iescore import thermal as T  # noqa: E402

from . import netdoc, state_maps  # noqa: E402

CARRIERS = ("heat", "cold", "electric")
# family names for job.carriers[<name>].family (ai4r-s9-job/1); the driver passes only the name and the options, so the
# evaluator checks that a job names the family of its carrier (options may also carry it: {"family": ...} is checked)
CARRIER_FAMILIES = {"heat": "carrier_iescore_m2/1", "cold": "carrier_iescore_m2/1", "electric": "carrier_iescore_pf/1"}
DEFAULT_SETTING = {"heat": "iescore_M2_tight", "cold": "iescore_M2_tight", "electric": "iescore_electric_tight_floor"}
THERMAL_SETTINGS = {
    "iescore_M2_tight": dict(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400),
    "iescore_M2_default": {},
}
ELECTRIC_SETTINGS = ("iescore_electric_tight_floor", "iescore_electric_tight")
FLOOR_TOL_MIN, FLOOR_C, FLOOR_EPS = 1e-12, 10.0, 2.220446049250313e-16
OPTION_KEYS = frozenset({"setting", "slack_power", "family"})
REBUILD_AGREE_MW = 1e-12
NODE_KEY = {"heat": "heat_node", "cold": "cold_node"}
MAX_RECORDS = 10000


class CarrierSolveError(RuntimeError):
    """A trusted carrier solve did not converge (or was asked for something it cannot do)."""


def coupling_units(case: Mapping) -> list:
    units = list((case.get("carriers") or {}).get("coupling") or [])
    ids = [str(u.get("id")) for u in units]
    if len(set(ids)) != len(ids):
        raise ValueError(f"coupling units with duplicate ids: {sorted({i for i in ids if ids.count(i) > 1})}")
    return units


def _check_role(u: Mapping, carrier: str, is_slack: bool) -> None:
    role = str(u.get("role") or "")
    if "slack" not in role:
        return
    declared = role.startswith(carrier) or role == f"{carrier}_slack"
    if declared and not is_slack:
        raise ValueError(f"coupling unit {u.get('id')!r}: role {role!r} but its port is not the {carrier} slack")


def _quiet(fn, *a, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with np.errstate(all="ignore"):
            return fn(*a, **kw)


# ====================================================================================================== thermal
def _thermal_fn(carrier: str, case: Mapping, setting: str, slack_power: str):
    doc = case["carriers"][carrier]
    base = netdoc.thermal_net(doc, carrier)
    node_ids, pipe_ids = netdoc.node_ids_of(doc), netdoc.pipe_ids_of(doc)
    pos = {n: i for i, n in enumerate(node_ids)}
    opts = T.ThermalOptions(**THERMAL_SETTINGS[setting])
    key = NODE_KEY[carrier]
    inputs, outputs = {}, {}
    for u in coupling_units(case):
        if u.get(key) is None:
            continue
        node = str(u[key])
        if node not in pos:
            raise ValueError(f"coupling unit {u.get('id')!r}: {key} {node!r} is not a {carrier} node")
        is_slack = pos[node] == int(base.slack)
        _check_role(u, carrier, is_slack)
        (outputs if is_slack else inputs)[str(u["id"])] = pos[node]
    base_phi = np.array(base.phi, dtype=float)
    records: list = []

    def fn(injections: Mapping):
        phi = base_phi.copy()
        echo = {}
        for uid, vals in injections.items():
            if uid in outputs:
                raise CarrierSolveError(f"{carrier}: unit {uid!r} is the {carrier} slack (an output, not an input)")
            if uid not in inputs:
                raise CarrierSolveError(f"{carrier}: unit {uid!r} has no {key} in this case")
            if set(vals) != {"Phi_MW"}:
                raise CarrierSolveError(f"{carrier}: unit {uid!r} takes exactly {{'Phi_MW'}}, got {sorted(vals)}")
            v = float(vals["Phi_MW"])
            if not np.isfinite(v):
                raise CarrierSolveError(f"{carrier}: non-finite Phi_MW for unit {uid!r}")
            phi[inputs[uid]] = base_phi[inputs[uid]] - v
            echo[uid] = v
        net = dataclasses.replace(base, phi=phi)
        res = _quiet(T.solve_thermal, net, opts, solver="decoupled")
        rec = {"converged": bool(res.converged), "outer_iterations": int(res.outer_iterations),
               "newton_iterations": int(res.newton_iterations), "message": res.message,
               "ladder_used": bool((res.ladder or {}).get("used")), "injections": dict(echo)}
        if len(records) < MAX_RECORDS:
            records.append(rec)
        if not res.converged:
            raise CarrierSolveError(f"{carrier} solve did not converge ({setting}): {res.message}")
        slack = float(res.slack_exact if slack_power == "exact" else res.slack_nodal)
        rec["slack_MW"] = slack
        coupling = {uid: {"Phi_MW": v} for uid, v in echo.items()}      # inputs named in this call
        for uid in outputs:
            coupling[uid] = {"Phi_MW": slack}
        cs = state_maps.thermal_state(carrier, res, node_ids, pipe_ids)
        return api.CanonicalState(coupling=coupling, **{carrier: cs})

    fn.records = records
    fn.units = {"inputs": sorted(inputs), "outputs": sorted(outputs)}
    return fn


# ====================================================================================================== electric
def s_el(baseMVA: float, bus, branch) -> float:
    """S_el = max_i sum_j |Y_ij| of the dense MATPOWER makeYbus after ext2int's removals (isolated buses, out-of-service
    branches): the same operations, in the same order, as xval/floor.py ybus_matrix / s_el_arrays (case data only)."""
    bus = np.asarray(bus, float)
    branch = np.asarray(branch, float)
    keep = [i for i in range(bus.shape[0]) if int(bus[i, E.BUS_TYPE]) != E.NONE]
    idx = {int(bus[i, E.BUS_I]): k for k, i in enumerate(keep)}
    Y = np.zeros((len(keep), len(keep)), complex)
    for row in branch:
        if row.shape[0] > E.BR_STATUS and row[E.BR_STATUS] == 0:
            continue
        f, t = idx.get(int(row[E.F_BUS])), idx.get(int(row[E.T_BUS]))
        if f is None or t is None:
            continue
        ys = 1.0 / complex(float(row[E.BR_R]), float(row[E.BR_X]))
        ratio = float(row[E.TAP]) if row.shape[0] > E.TAP and row[E.TAP] != 0 else 1.0
        shift = float(row[E.SHIFT]) if row.shape[0] > E.SHIFT else 0.0
        tap = ratio * cmath.exp(1j * math.pi / 180.0 * shift)
        ytt = ys + 1j * float(row[E.BR_B]) / 2.0
        Y[f, f] += ytt / (tap * tap.conjugate())
        Y[f, t] += -ys / tap.conjugate()
        Y[t, f] += -ys / tap
        Y[t, t] += ytt
    for k, i in enumerate(keep):
        Y[k, k] += complex(float(bus[i, E.GS]), float(bus[i, E.BS])) / float(baseMVA)
    return float(np.max(np.abs(Y).sum(axis=1)))


def electric_floor(baseMVA: float, bus, branch) -> dict:
    """{S_el, c, eps, tol_eff} of iescore_electric_tight_floor (tol_eff = max(1e-12, c eps S_el))."""
    S = s_el(baseMVA, bus, branch)
    return {"S_el": S, "c": FLOOR_C, "eps": FLOOR_EPS, "tol_eff": max(FLOOR_TOL_MIN, FLOOR_C * FLOOR_EPS * S)}


def electric_options(setting: str, net) -> tuple:
    """(ElectricOptions, record) of an electric run setting on a network."""
    if setting == "iescore_electric_tight":
        return E.ElectricOptions(tol=1e-12), {"setting": setting, "tol": 1e-12}
    if setting == "iescore_electric_tight_floor":
        fl = electric_floor(net.baseMVA, net.bus, net.branch)
        return E.ElectricOptions(tol=fl["tol_eff"], max_it=30), dict(fl, setting=setting, tol=fl["tol_eff"])
    raise ValueError(f"electric setting {setting!r}: one of {list(ELECTRIC_SETTINGS)}")


def _electric_fn(case: Mapping, setting: str):
    doc = case["carriers"]["electric"]
    base = netdoc.electric_net(doc)
    bus_ids = [str(b) for b in doc["bus_ids"]]
    gen_ids = netdoc.gen_ids_of(doc)
    bpos = {b: i for i, b in enumerate(bus_ids)}
    ref, _pv, _pq = E.bus_types(base)
    opts, tol_rec = electric_options(setting, base)
    agree_MW = max(REBUILD_AGREE_MW, FLOOR_C * FLOOR_EPS * s_el(base.baseMVA, base.bus, base.branch) * base.baseMVA)
    inputs, outputs = {}, {}
    for u in coupling_units(case):
        if u.get("bus") is None:
            continue
        b = str(u["bus"])
        if b not in bpos:
            raise ValueError(f"coupling unit {u.get('id')!r}: bus {b!r} is not an electric bus")
        if u.get("gen") is not None:
            if str(u["gen"]) not in gen_ids:
                raise ValueError(f"coupling unit {u.get('id')!r}: gen {u['gen']!r} is not a generator id")
            row = gen_ids.index(str(u["gen"]))
            if int(base.gen[row, E.GEN_BUS]) != int(base.bus[bpos[b], E.BUS_I]):
                raise ValueError(f"coupling unit {u.get('id')!r}: gen {u['gen']!r} is not at bus {b!r}")
        else:
            rows = [r for r in base.gen_rows_at(int(base.bus[bpos[b], E.BUS_I])) if base.gen[r, E.GEN_STATUS] > 0]
            if len(rows) != 1:
                raise ValueError(f"coupling unit {u.get('id')!r}: {len(rows)} in-service generators at bus {b!r} "
                                 "(name one with 'gen')")
            row = int(rows[0])
        is_slack = bpos[b] in set(int(r) for r in ref)
        _check_role(u, "electric", is_slack)
        (outputs if is_slack else inputs)[str(u["id"])] = row
    records: list = []

    def fn(injections: Mapping):
        gen = np.array(base.gen, dtype=float)
        echo = {}
        for uid, vals in injections.items():
            if uid in outputs:
                raise CarrierSolveError(f"electric: unit {uid!r} is at the slack bus (an output, not an input)")
            if uid not in inputs:
                raise CarrierSolveError(f"electric: unit {uid!r} has no bus in this case")
            if set(vals) != {"P_MW"}:
                raise CarrierSolveError(f"electric: unit {uid!r} takes exactly {{'P_MW'}}, got {sorted(vals)}")
            v = float(vals["P_MW"])
            if not np.isfinite(v):
                raise CarrierSolveError(f"electric: non-finite P_MW for unit {uid!r}")
            gen[inputs[uid], E.PG] = v
            echo[uid] = v
        net = E.ElectricNet(base.baseMVA, base.bus, gen, base.branch, list(base.bus_labels),
                            list(base.branch_labels), list(base.gen_labels))
        res = _quiet(E.solve_power_flow, net, opts)
        rec = {"converged": bool(res.converged), "iterations": int(res.iterations),
               "max_mismatch_pu": float(res.max_mismatch_pu), "injections": dict(echo)}
        if len(records) < MAX_RECORDS:
            records.append(rec)
        if not res.converged:
            raise CarrierSolveError(f"electric solve did not converge ({setting}): {res.message}")
        st = state_maps.electric_state(bus_ids, res)
        reb, diag = state_maps.rebuild_electric(net, st, bus_ids, tol=opts.tol)
        coupling = {uid: {"P_MW": float(gen[row, E.PG])} for uid, row in inputs.items()}
        worst = 0.0
        for uid, row in outputs.items():
            p_reb, p_dir = float(reb.gen[row, E.PG]), float(res.gen[row, E.PG])
            worst = max(worst, abs(p_reb - p_dir))
            coupling[uid] = {"P_MW": p_reb}
        rec.update(rebuild=diag, rebuild_vs_solve_MW=worst, rebuild_agree_MW=agree_MW)
        if not worst <= agree_MW:
            raise CarrierSolveError(f"electric: zero-iteration rebuild disagrees with the solve by {worst:.3e} MW "
                                    f"(> {agree_MW:.3e} MW)")
        return api.CanonicalState(electric=st.electric, coupling=coupling)

    fn.records = records
    fn.units = {"inputs": sorted(inputs), "outputs": sorted(outputs)}
    fn.tolerance = tol_rec
    return fn


# ====================================================================================================== factory
def build_fn(carrier: str, case: Mapping, options: Optional[Mapping] = None):
    """The plain function injections -> CanonicalState behind carrier_solve (trusted code: replays, references)."""
    options = dict(options or {})
    bad = sorted(set(options) - OPTION_KEYS)
    if bad:
        raise ValueError(f"carrier_solve: unknown options {bad}")
    if carrier not in CARRIERS:
        raise KeyError(f"unknown carrier {carrier!r}; one of {list(CARRIERS)}")
    if carrier not in (case.get("carriers") or {}):
        raise ValueError(f"case {case.get('case_id')!r} has no {carrier!r} carrier")
    if "family" in options and options["family"] != CARRIER_FAMILIES[carrier]:
        raise ValueError(f"carrier {carrier!r} is served by family {CARRIER_FAMILIES[carrier]!r}, "
                         f"not {options['family']!r}")
    setting = options.get("setting", DEFAULT_SETTING[carrier])
    if carrier == "electric":
        if setting not in ELECTRIC_SETTINGS:
            raise ValueError(f"electric setting {setting!r}: one of {list(ELECTRIC_SETTINGS)}")
        if "slack_power" in options:
            raise ValueError("slack_power applies to heat/cold carriers only")
        fn = _electric_fn(case, setting)
    else:
        if setting not in THERMAL_SETTINGS:
            raise ValueError(f"{carrier} setting {setting!r}: one of {sorted(THERMAL_SETTINGS)}")
        sp_ = options.get("slack_power", "exact")
        if sp_ not in ("exact", "nodal"):
            raise ValueError("slack_power must be 'exact' or 'nodal'")
        fn = _thermal_fn(carrier, case, setting, sp_)
    fn.setting = setting
    return fn


def carrier_solve(carrier: str, case: Mapping, options: Optional[Mapping] = None):
    """api.CarrierSolve over the trusted iescore solve of `carrier` on an ai4r-s9-case/1 document (warmed up)."""
    fn = build_fn(carrier, case, options)
    try:
        fn({})                                        # warm-up: every code path imported and exercised once
    except CarrierSolveError:
        pass
    fn.records.clear()
    return api.CarrierSolve(carrier, fn)


__all__ = ["CARRIERS", "CARRIER_FAMILIES", "DEFAULT_SETTING", "THERMAL_SETTINGS", "ELECTRIC_SETTINGS",
           "CarrierSolveError",
           "coupling_units", "s_el", "electric_floor", "electric_options", "build_fn", "carrier_solve"]
