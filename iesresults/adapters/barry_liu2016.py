"""Adapter: the Barry Island case of Liu et al. 2016 (cases/benchmarks/barry_liu2016/barry_liu2016_paper.json, format
'ai4r-s6-benchmark-case' v1) solved by iescore -> IES-Results v1 packages, so that the paper's figures can be drawn
from OUR Barry results (paperflow.plot) and never from the paper's numbers.

    python -m iesresults.adapters.barry_liu2016 --state islanded_coupled_power_flow --out runs/barry_coupled
    python -m iesresults validate runs/barry_coupled

States (the case file's ``states``):
  sincal_heat_only               heat network alone (Source 1 and Source 3 fixed injections as in the file, node 1
                                 the heat slack at Ts 70 degC)
  ipsa_electric_only             electric network alone (P at buses vii and viii fixed as in the file, bus ix slack)
  islanded_coupled_power_flow    the combined power flow of Sec. 6.2 solved by OUR decomposed outer loop over the
                                 iescore electric and heat solvers: Phi1 = c_m1 P1 (Source 1 = electric slack, heat
                                 injected at node 31), P2 = P_con2 - Phi2 / Z2 (Source 2 = heat slack, PV bus vii),
                                 P3 given, Phi3 = c_m3 P3 (node 32); iterated until both coupling updates are below
                                 ``tol_MW``; the iterates are written to convergence_history (carrier 'system').
  optimal_dispatch               refused (outside the power-flow scope; Fig. 12(b) cannot be drawn from our results)

Model data come only from the case file: Table 4 pipes, Fig. 10 loads, Sec. 6.1.1 / Fig. 11 grid, Sec. 6.1.3
coupling, and the file's ``constants`` (the ambient temperature, which the paper does not state, is the file's
inferred 10 degC).  The paper does not publish its friction law (model.heat.friction_law 'not_published'); this
adapter therefore solves with a DECLARED friction law (default 'colebrook' with the file's assumed rho 977.8 kg/m3
and nu 4.13e-7 m2/s, roughness of Table 4), records it in package.json run.barry and meta 'barry.friction', and the
friction-sensitive quantities (loop flows, route temperatures) depend on that choice.  The cable impedance is
r / x per km of Sec. 6.1.1 on Zbase = base_kV^2 / base_MVA; the 33/11.5 kV transformer is z = z_pct / 100 *
base_MVA / S_MVA with the stated X/R on a nominal ratio (tap 1); loads at the stated power factor.  Voltage limits,
generator P/Q limits and generator mBase are not given by the paper: they are left out of the topology (Vmax_pu /
Vmin_pu empty, no Pmax / Pmin / Qmax / Qmin / mBase rows) and the informational limit counts of the IES134 export
(n_V_below_min, n_V_above_max, n_gen_Q_outside_limits, flag_DS_above_63MVA, flag_HS1_above_50MW) are not written.

Element ids: heat nodes and pipes are the paper's numbers ('1'..'32'), electric buses the paper's roman numerals
('i'..'ix'), lines 'E1'..'E7' in the file's order, the transformer 'T1', generators '<bus>:<Source k>', and the
three CHP units 'Source1'..'Source3' (kind 'unit', ports on their bus and heat node) with results_devices E (MW) and
H (MW) as solved / derived.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
import time
from pathlib import Path

from .._paths import REPO, ensure_iescore

ensure_iescore()

CASE_FILE = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
FORMAT = "ai4r-s6-benchmark-case"
ADAPTER_NAME = "barry-liu2016"
STATES = ("sincal_heat_only", "ipsa_electric_only", "islanded_coupled_power_flow")
REFUSED_STATES = {"optimal_dispatch": "the simple optimal dispatch of Sec. 6.2 is outside the power-flow scope of "
                                      "this adapter (no dispatch is solved; Fig. 12(b) has no result here)"}
FRICTION_LAWS = ("colebrook", "swamee_jain", "shifrinson")
DEFAULT_FRICTION = "colebrook"
OUTER_TOL_MW = 1e-9
OUTER_MAX = 100

ADAPTER_INFO = {
    "name": ADAPTER_NAME,
    "fills": [
        "everything the iescore-result adapter fills for the solved networks (electric buses / branches / "
        "generators, heat nodes / pipes incl. Re, darcy_f, K of the declared Reynolds-dependent friction law, system "
        "totals, losses, balances, ranges, convergence)",
        "the three CHP units Source1..Source3 (kind 'unit'): ports on their bus / heat node, parameters c_m, Z_ratio, "
        "P_con as given in the case file, results_devices E (electric output, MW) and H (heat output, MW)",
        "coupled state: the decomposed outer loop's iterates in convergence_history (carrier 'system': "
        "coupling_mismatch, P_slack_iterate, Phi_slack_iterate per outer iteration) and the final coupling residual "
        "in convergence (system coupling_mismatch, outer_iterations)",
    ],
    "not_filled": [
        "the paper's integrated (single Newton-Raphson) method: only our decomposed outer loop is solved",
        "the simple optimal dispatch (Sec. 6.2, Fig. 12(b)): refused",
        "circulation pump power (Eq. 20; not given in the paper, taken as 0)",
        "voltage limits, generator P / Q limits and mBase (not given in the paper) and the IES134 informational limit "
        "counts",
        "per-iteration residuals of the inner electric / heat solves (only the coupling loop is recorded)",
    ],
    "notes": ["friction law of the heat network: DECLARED by this adapter (the paper does not publish it); see "
              "run.barry.friction"],
}

EXTRA_DICTIONARY = {
    ("device", "coupling", "c_m"): ("-", "热电比 Phi/P（Liu 2016 式 29、31 的 c_m）",
                                    "heat-to-power ratio Phi / P (c_m of Liu 2016 Eqs. 29 and 31)"),
    ("device", "coupling", "Z_ratio"): ("-", "抽汽机组 Z 比（Liu 2016 式 30：P = P_con - Phi/Z）",
                                        "Z ratio of the extraction unit (Liu 2016 Eq. 30: P = P_con - Phi / Z)"),
    ("device", "electric", "P_con"): ("MW", "抽汽机组纯凝工况电功率 P_con（Liu 2016 式 30）",
                                      "electric power of the extraction unit in full condensing mode, P_con (Liu 2016 "
                                      "Eq. 30)"),
    ("convergence", "system", "system", "coupling_mismatch"): (
        "MW", "电-热耦合外层迭代的最终残差：max(|P_平衡机 - 上一轮值|, |Phi_平衡节点 - 上一轮值|)",
        "final residual of the electric-heat coupling outer loop: max(|P_slack - previous|, |Phi_slack - previous|)"),
    ("convergence_history", "system", "system", "coupling_mismatch"): (
        "MW", "该外层迭代的耦合残差 max(|dP_平衡机|, |dPhi_平衡节点|)（迭代 0 为初值、迭代 1 无上一轮热平衡值，均记 nan）",
        "coupling residual of the outer iteration, max(|dP_slack|, |dPhi_slack|) (nan at iteration 0, the start, and at "
        "iteration 1, which has no previous heat-slack value)"),
    ("convergence_history", "system", "system", "P_slack_iterate"): (
        "MW", "该外层迭代后电网平衡机（Source 1）的有功", "electric slack (Source 1) active power after the outer iteration"),
    ("convergence_history", "system", "system", "Phi_slack_iterate"): (
        "MW", "该外层迭代后热网平衡节点（Source 2）的热功率", "heat slack (Source 2) heat power after the outer iteration"),
}

ROMAN_NOTE = "electric bus ids are the paper's roman numerals"
_DROP_SYSTEM = {"n_V_below_min", "n_V_above_max", "n_gen_Q_outside_limits", "flag_DS_above_63MVA",
                "flag_HS1_above_50MW"}
_DROP_GEN_PARAMS = {"Pmax", "Pmin", "Qmax", "Qmin", "mBase"}


class BarryError(ValueError):
    """The case file cannot be solved as asked (unknown state, unsupported coupling description)."""


# ----------------------------------------------------------------------------------------------- case file
def load_case(path=None) -> dict:
    p = Path(path) if path is not None else CASE_FILE
    if not p.is_file():
        raise FileNotFoundError(f"{p}: the Barry Island case file is not present (CC BY 4.0 data, removable for a "
                                "public release; see RELEASE_LICENSING.yaml)")
    doc = json.loads(p.read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT or int(doc.get("format_version", 0)) != 1:
        raise BarryError(f"{p}: not an {FORMAT} v1 file")
    if doc.get("case_id") != "barry_liu2016/paper":
        raise BarryError(f"{p}: case_id {doc.get('case_id')!r} is not barry_liu2016/paper")
    return doc


def _const(doc, name):
    for c in doc.get("constants", []):
        if c.get("name") == name:
            return c
    return None


def _state(doc, state_id):
    if state_id in REFUSED_STATES:
        raise NotImplementedError(f"state {state_id!r}: {REFUSED_STATES[state_id]}")
    for s in doc.get("states", []):
        if s.get("state_id") == state_id:
            return s
    raise BarryError(f"state {state_id!r} not in {[s.get('state_id') for s in doc.get('states', [])]}")


def _units(doc) -> dict:
    """The three coupling units by role: {'electric_slack': u, 'heat_slack': u, 'fixed': u}."""
    out = {}
    hslack = doc["model"]["heat"]["slack_node"]
    eslack = doc["network"]["electric"]["slack_bus"]
    for u in doc["model"]["coupling"]["units"]:
        if "heat_to_power_ratio_cm_dimless" in u and u.get("bus") == eslack and "P_fixed_MW" not in u:
            out["electric_slack"] = u
        elif "Z_ratio_dimless" in u and "P_con_MW" in u and u.get("heat_node") == hslack:
            out["heat_slack"] = u
        elif "heat_to_power_ratio_cm_dimless" in u and "P_fixed_MW" in u:
            out["fixed"] = u
        else:
            raise BarryError(f"coupling unit {u.get('unit')!r}: not one of the three Barry Island unit types")
    if set(out) != {"electric_slack", "heat_slack", "fixed"}:
        raise BarryError(f"coupling units: found roles {sorted(out)}")
    return out


# ----------------------------------------------------------------------------------------------- networks
def friction_record(doc, friction: str) -> dict:
    if friction not in FRICTION_LAWS:
        raise BarryError(f"friction {friction!r}: choose one of {FRICTION_LAWS}")
    rho, nu = _const(doc, "rho_kg_m3"), _const(doc, "nu_m2_s")
    rec = {"law": friction, "published": False,
           "paper": doc["model"]["heat"].get("friction_law"),
           "roughness": "Table 4 rough_mm per pipe (stated in the paper)",
           "rho_kg_m3": rho["value"], "rho_status": rho.get("status"),
           "alpha_dimless": _const(doc, "local_loss_alpha_dimless")["value"],
           "alpha_status": _const(doc, "local_loss_alpha_dimless").get("status")}
    if friction in ("colebrook", "swamee_jain"):
        rec.update(nu_m2_s=nu["value"], nu_status=nu.get("status"))
    rec["note"] = ("the paper does not publish its friction factor law (friction_law 'not_published'); this law and the "
                   "constants marked 'assumed' are the adapter's declared choice: loop flows and route temperatures "
                   "depend on it")
    return rec


def heat_net(doc, injections: dict, friction: str = DEFAULT_FRICTION, slack_Ts=None):
    """ThermalNet of the Barry heat network; ``injections`` {paper node id: MW supplied} at non-slack nodes."""
    import numpy as np
    from iescore.thermal import ThermalNet
    h, mdl = doc["network"]["heat"], doc["model"]["heat"]
    if mdl.get("regulation") != "hydraulic_solve" or mdl.get("heat_loss_law") != "exp_lambda_per_length":
        raise BarryError("model.heat: only hydraulic_solve with the exp_lambda_per_length heat law is supported")
    nodes, pipes = h["nodes"], h["pipes"]
    nid = {n["id"]: i for i, n in enumerate(nodes)}
    D = np.array([p["D_mm"] for p in pipes], float)
    U = np.array([p["lambda_W_mK"] for p in pipes], float) / (math.pi * D / 1000.0)
    phi = np.array([float(n.get("load_MW", 0.0) or 0.0) for n in nodes])
    slack = nid[mdl["slack_node"]]
    for node, mw in injections.items():
        if nid[node] == slack:
            raise BarryError(f"injection at the heat slack node {node}")
        phi[nid[node]] -= float(mw)
    phi[slack] = 0.0
    fr = friction_record(doc, friction)
    kw = dict(rough_mm=np.array([p["rough_mm"] for p in pipes], float), alpha=float(fr["alpha_dimless"]),
              rho=float(fr["rho_kg_m3"]))
    if friction in ("colebrook", "swamee_jain"):
        kw.update(friction=friction, nu=float(fr["nu_m2_s"]))
    lr = mdl.get("load_return")
    if lr not in ("fixed", "mix"):
        raise BarryError(f"load_return {lr!r}")
    if mdl.get("slack_convention") not in ("no_supply_inflow", "pin"):
        raise BarryError(f"slack_convention {mdl.get('slack_convention')!r}")
    return ThermalNet(fn=[nid[p["from"]] for p in pipes], tn=[nid[p["to"]] for p in pipes],
                      L_m=[p["L_m"] for p in pipes], D_mm=D, U=U, slack=slack, phi=phi,
                      Ts_set=float(mdl["Ts_supply_C"] if slack_Ts is None else slack_Ts), To=float(mdl["To_load_C"]),
                      Ta=float(mdl["Ta_C"]), cp=float(mdl["cp_J_kgK"]) / 1000.0, mode="heat", load_return=lr,
                      slack_mode="pin", node_labels=[str(n["id"]) for n in nodes],
                      pipe_labels=[str(p["id"]) for p in pipes], **kw)


def electric_net(doc, fixed_P: dict):
    """ElectricNet (MATPOWER layout) of the Barry 11 kV grid; ``fixed_P`` {bus label: MW} of the PV generators."""
    import numpy as np
    from iescore.electric import ElectricNet
    e = doc["network"]["electric"]
    if e.get("format") != "physical_lines":
        raise BarryError(f"electric format {e.get('format')!r}")
    buses = list(e["buses"])
    num = {b: k + 1 for k, b in enumerate(buses)}
    base = float(e["base_MVA"])
    zbase = float(e["base_kV"]) ** 2 / base
    setp = {v["bus"]: float(v["Vm_pu"]) for v in e["voltage_setpoints"]}
    slack = e["slack_bus"]
    if slack not in setp:
        raise BarryError("the slack bus has no voltage set point")
    nan = float("nan")
    bus = np.zeros((len(buses), 13))
    for b in buses:
        r = bus[num[b] - 1]
        r[0] = num[b]
        r[1] = 3 if b == slack else (2 if b in setp else 1)
        r[7], r[8], r[9], r[10], r[11], r[12] = 1.0, 0.0, float(e["base_kV"]), 1, nan, nan
        r[6] = 1
    for ld in e["loads"]:
        pf = float(ld["power_factor_dimless"])
        P = float(ld["P_MW"])
        bus[num[ld["bus"]] - 1, 2] += P
        bus[num[ld["bus"]] - 1, 3] += P * math.tan(math.acos(pf)) if pf < 1.0 else 0.0
    gens, labels = [], []
    order = [slack] + [b for b in buses if b in setp and b != slack]
    names = {u["bus"]: u["unit"] for u in doc["model"]["coupling"]["units"]}
    for b in order:
        if b != slack and b not in fixed_P:
            raise BarryError(f"PV bus {b}: no active power given")
        Pg = 0.0 if b == slack else float(fixed_P[b])
        gens.append([num[b], Pg, 0.0, math.inf, -math.inf, setp[b], base, 1, math.inf, -math.inf])
        labels.append(names.get(b, "gen"))
    br, br_labels = [], []
    rk, xk = float(e["cable_r_ohm_km"]), float(e["cable_x_ohm_km"])
    for k, ln in enumerate(e["lines"]):
        Lkm = float(ln["length_m"]) / 1000.0
        br.append([num[ln["from_bus"]], num[ln["to_bus"]], rk * Lkm / zbase, xk * Lkm / zbase, 0.0, 0, 0, 0, 0, 0, 1,
                   -360, 360])
        br_labels.append(f"E{k + 1}")
    for k, t in enumerate(e["transformers"]):
        z = float(t["z_pct"]) / 100.0 * base / float(t["S_MVA"])
        xr = float(t["X_over_R_dimless"])
        r = z / math.sqrt(1.0 + xr * xr)
        br.append([num[t["from_bus"]], num[t["to_bus"]], r, r * xr, 0.0, 0, 0, 0, 0, 0, 1, -360, 360])
        br_labels.append(f"T{k + 1}")
    return ElectricNet(base, bus, np.array(gens, float), np.array(br, float), bus_labels=list(buses),
                       branch_labels=br_labels, gen_labels=labels)


def _profile():
    from iescore.profiles import get_profile
    return get_profile("corrected").with_(thermal_mass_factor=1.0, load_return="mix", sink_slack_Tr=None,
                                          name="corrected+barry_liu2016")


def _case(name, electric=None, heat=None, state_id=None):
    from iescore.system import MultiEnergyCase
    meta = {"status": "external-benchmark", "benchmark": "barry_liu2016/paper", "state_id": state_id}
    if heat is not None:
        meta["profile_requirements"] = {"thermal_mass_factor": 1.0, "load_return": heat.load_return,
                                        "sink_slack_Tr_C": None}
    gl = list(electric.gen_labels) if electric is not None else []
    return MultiEnergyCase(name=name, electric=electric, heat=heat, meta=meta, gen_labels=gl)


# ----------------------------------------------------------------------------------------------- solve
def solve_state(doc, state_id: str, *, friction: str = DEFAULT_FRICTION, opts=None, tol_MW: float = OUTER_TOL_MW,
                max_outer: int = OUTER_MAX):
    """(SystemResult, record) of one state.  ``record``: {'state_id', 'friction', 'units', 'coupling' (coupled
    state: the outer loop), 'ports' (0-based heat node indices whose phi the coupling sets), 'derived_gens'
    (generator rows whose Pg the coupling sets), 'base_case' (the case before the coupling)}."""
    from iescore.system import SolveOptions, solve_system
    state = _state(doc, state_id)
    opts = opts or SolveOptions()
    prof = _profile()
    units = _units(doc)
    b = state.get("boundary", {})
    name = f"barry_liu2016/{state_id}"
    rec = {"state_id": state_id, "friction": friction_record(doc, friction) if state_id != "ipsa_electric_only" else None,
           "units": units, "ports": [], "derived_gens": [], "coupling": None}
    t0 = time.perf_counter()
    if state_id == "sincal_heat_only":
        inj = {i["node"]: i["injection_MW"] for i in b.get("heat_fixed_injection", [])}
        slack_Ts = next((t["Ts_C"] for t in b.get("heat_fixed_Ts", []) if t["node"] == doc["model"]["heat"]["slack_node"]),
                        None)
        case = _case(name, heat=heat_net(doc, inj, friction, slack_Ts), state_id=state_id)
        rec["build_s"] = time.perf_counter() - t0
        res = solve_system(case, prof, opts)
        rec["base_case"] = case
        rec["source_power"] = _source_power(res, units, inj=inj)
        return res, rec
    if state_id == "ipsa_electric_only":
        fixed = {p["bus"]: p["P_MW"] for p in b.get("electric_fixed_P", [])}
        case = _case(name, electric=electric_net(doc, fixed), state_id=state_id)
        rec["build_s"] = time.perf_counter() - t0
        res = solve_system(case, prof, opts)
        rec["base_case"] = case
        rec["source_power"] = _source_power(res, units)
        return res, rec
    if state_id != "islanded_coupled_power_flow":
        raise BarryError(f"state {state_id!r} is not supported")
    return _solve_coupled(doc, state, units, friction, prof, opts, tol_MW, max_outer, rec, name, t0)


def _gen_row(res, bus_label):
    en = res.case.electric
    num = {lab: int(en.bus[i, 0]) for i, lab in enumerate(en.bus_labels)}
    rows = en.gen_rows_at(num[bus_label])
    if len(rows) != 1:
        raise BarryError(f"bus {bus_label}: {len(rows)} generators")
    return int(rows[0])


def _source_power(res, units, inj=None, phi=None) -> dict:
    """{unit name: {'E': MW or None, 'H': MW or None, 'E_source', 'H_source'}} of the three CHP units."""
    out = {}
    for role, u in units.items():
        d = {"E": None, "H": None, "E_source": None, "H_source": None}
        if res.electric is not None:
            d["E"] = float(res.electric.gen[_gen_row(res, u["bus"]), 1])
            d["E_source"] = "solved" if role == "electric_slack" else "derived"
        if res.heat is not None:
            if role == "heat_slack":
                d["H"], d["H_source"] = float(res.heat.slack_exact), "derived"
            elif inj is not None and u["heat_node"] in inj:
                d["H"], d["H_source"] = float(inj[u["heat_node"]]), "derived"
            elif phi is not None and u["heat_node"] in phi:
                d["H"], d["H_source"] = float(phi[u["heat_node"]]), "derived"
        out[u["unit"]] = d
    return out


def _solve_coupled(doc, state, units, friction, prof, opts, tol_MW, max_outer, rec, name, t0):
    from iescore.system import solve_system
    b = state.get("boundary", {})
    if int(b.get("slack_node", doc["model"]["heat"]["slack_node"])) != int(doc["model"]["heat"]["slack_node"]):
        raise BarryError("coupled state: the heat slack differs from model.heat.slack_node")
    u1, u2, u3 = units["electric_slack"], units["heat_slack"], units["fixed"]
    fixedP = {p["bus"]: float(p["P_MW"]) for p in b.get("electric_fixed_P", [])}
    if u3["bus"] not in fixedP:
        raise BarryError(f"coupled state: no fixed P for {u3['unit']} at bus {u3['bus']}")
    P3 = fixedP[u3["bus"]]
    cm1, cm3 = float(u1["heat_to_power_ratio_cm_dimless"]), float(u3["heat_to_power_ratio_cm_dimless"])
    Z2, Pcon2 = float(u2["Z_ratio_dimless"]), float(u2["P_con_MW"])
    Phi3 = cm3 * P3
    P1, Phi2 = 0.0, float("nan")             # flat start: Source 1 at 0 MW
    hist = [(0, P1, Phi2, float("nan"))]
    converged = False
    last = None
    rec["build_s"] = time.perf_counter() - t0
    t_loop = time.perf_counter()
    for k in range(1, max_outer + 1):
        inj = {u1["heat_node"]: cm1 * P1, u3["heat_node"]: Phi3}
        hcase = _case(name, heat=heat_net(doc, inj, friction), state_id=state["state_id"])
        hres = solve_system(hcase, prof, opts)
        if not hres.converged:
            last = ("heat", k, hres)
            break
        Phi2_new = float(hres.heat.slack_exact)
        P2 = Pcon2 - Phi2_new / Z2
        ecase = _case(name, electric=electric_net(doc, {u2["bus"]: P2, u3["bus"]: P3}), state_id=state["state_id"])
        eres = solve_system(ecase, prof, opts)
        if not eres.converged:
            last = ("electric", k, eres)
            break
        P1_new = float(eres.electric.gen[_gen_row(eres, u1["bus"]), 1])
        dmis = max(abs(P1_new - P1), abs(Phi2_new - Phi2)) if math.isfinite(Phi2) else float("nan")   # it 1: no previous Phi
        P1, Phi2 = P1_new, Phi2_new
        hist.append((k, P1, Phi2, dmis))
        if dmis <= tol_MW:
            converged = True
            break
    loop_s = time.perf_counter() - t_loop
    # the final state: one solve of both networks at the last coupling set points (its own slack values give the
    # final coupling residual)
    P2 = Pcon2 - Phi2 / Z2 if math.isfinite(Phi2) else Pcon2
    inj = {u1["heat_node"]: cm1 * P1, u3["heat_node"]: Phi3}
    hnet = heat_net(doc, inj, friction)
    enet = electric_net(doc, {u2["bus"]: P2, u3["bus"]: P3})
    case = _case(name, electric=enet, heat=hnet, state_id=state["state_id"])
    res = solve_system(case, prof, opts)
    P1_f = float(res.electric.gen[_gen_row(res, u1["bus"]), 1]) if res.electric is not None else float("nan")
    Phi2_f = float(res.heat.slack_exact) if res.heat is not None else float("nan")
    final_mis = max(abs(P1_f - P1), abs(Phi2_f - Phi2)) if math.isfinite(Phi2) else float("nan")
    ok = bool(converged and res.converged and math.isfinite(final_mis) and final_mis <= max(10 * tol_MW, 1e-8))
    # the case "as given" (before the coupling): no injection at the unit heat nodes, P of Source 2 not given
    base = case.copy()
    base.heat = heat_net(doc, {}, friction)
    res.case = base
    res.converged = bool(res.converged and ok)
    res.outer_iterations = len(hist) - 1
    res.flags.setdefault("converged", {})["coupling"] = ok
    res.flags["coupling_loop"] = {"method": "decomposed outer loop (adapter barry-liu2016)", "converged": ok,
                                  "outer_iterations": len(hist) - 1, "tol_MW": tol_MW, "max_outer": max_outer,
                                  "final_mismatch_MW": final_mis,
                                  "stopped_by": None if last is None else f"{last[0]} solve failed at outer {last[1]}"}
    res.timing["coupling_loop_s"] = loop_s
    hn = {n["id"]: i for i, n in enumerate(doc["network"]["heat"]["nodes"])}
    rec.update(base_case=base, ports=sorted([hn[u1["heat_node"]], hn[u3["heat_node"]]]),
               derived_gens=[_gen_row(res, u2["bus"])],
               coupling={"history": hist, "converged": ok, "final_mismatch_MW": final_mis, "tol_MW": tol_MW,
                         "max_outer": max_outer, "start": "P1 = 0 MW (flat)", "P2_MW": P2, "P3_MW": P3,
                         "Phi1_MW": cm1 * P1, "Phi3_MW": Phi3,
                         "equations": {u1["unit"]: f"Phi = {cm1!r} * P (electric slack at bus {u1['bus']})",
                                       u2["unit"]: f"P = {Pcon2!r} - Phi / {Z2!r} (heat slack at node {u2['heat_node']})",
                                       u3["unit"]: f"Phi = {cm3!r} * P, P given (bus {u3['bus']})"}})
    rec["source_power"] = _source_power(res, units, inj=inj)
    rec["source_power"][u2["unit"]]["E_source"] = "derived"
    return res, rec


# ----------------------------------------------------------------------------------------------- package
def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return p.name


def export_state(state_id: str, out_dir, *, case_path=None, friction: str = DEFAULT_FRICTION, opts=None,
                 tol_MW: float = OUTER_TOL_MW, max_outer: int = OUTER_MAX, xlsx: bool = False, overwrite: bool = False,
                 record_host: bool = False):
    """Solve one state and write its package; returns the path of package.json."""
    from ..adapters import iescore_result as IR
    from ..writer import PackageWriter, run_key_of
    cp = Path(case_path) if case_path is not None else CASE_FILE
    doc = load_case(cp)
    res, rec = solve_state(doc, state_id, friction=friction, opts=opts, tol_MW=tol_MW, max_outer=max_outer)
    topo, ids, tmeta = IR.build_topology(res)
    units = rec["units"]
    # topology: the transformer, the limits the paper does not give, the three CHP units
    tnames = {f"T{k + 1}" for k in range(len(doc["network"]["electric"]["transformers"]))}
    for r in topo["branches"]:
        if r["carrier"] == "electric" and r["element_id"] in tnames:
            r["kind"] = "transformer"
    for r in topo["nodes"]:
        if r["carrier"] == "electric":
            r["Vmax_pu"] = r["Vmin_pu"] = None
    topo["devices"] = [r for r in topo["devices"]
                       if not (r["kind"] == "generator" and r["record"] == "parameter" and r["quantity"] in _DROP_GEN_PARAMS)]
    have = {r["carrier"] for r in topo["nodes"]}
    dev_ids = {}
    for j, role in enumerate(("electric_slack", "heat_slack", "fixed")):
        u = units[role]
        eid, lid = u["unit"], j + 1
        dev_ids[eid] = lid
        if "electric" in have:
            topo["devices"].append(dict(element_id=eid, local_id=lid, kind="unit", record="port", carrier="electric",
                                        node_element_id=u["bus"], node_local_id=doc["network"]["electric"]["buses"].index(u["bus"]) + 1,
                                        direction="out"))
        if "heat" in have:
            hn = [n["id"] for n in doc["network"]["heat"]["nodes"]]
            topo["devices"].append(dict(element_id=eid, local_id=lid, kind="unit", record="port", carrier="heat",
                                        node_element_id=str(u["heat_node"]), node_local_id=hn.index(u["heat_node"]) + 1,
                                        direction="out"))
        params = []
        if "heat_to_power_ratio_cm_dimless" in u:
            params.append(("coupling", "c_m", "-", u["heat_to_power_ratio_cm_dimless"]))
        if "Z_ratio_dimless" in u:
            params.append(("coupling", "Z_ratio", "-", u["Z_ratio_dimless"]))
        if "P_con_MW" in u:
            params.append(("electric", "P_con", "MW", u["P_con_MW"]))
        for carrier, q, unit, v in params:
            topo["devices"].append(dict(element_id=eid, local_id=lid, kind="unit", record="parameter", carrier=carrier,
                                        quantity=q, unit=unit, value=float(v), flag=""))
    ids = dict(ids)
    ids["ports"] = dict(ids.get("ports") or {})
    ids["ports"]["heat"] = sorted(set(ids["ports"].get("heat", [])) | set(rec["ports"]))
    opts_used = opts
    if opts_used is None:
        from iescore.system import SolveOptions
        opts_used = SolveOptions()
    step, smeta = IR.step_rows(res, ids, opts_used, rec.get("build_s"))
    # Source 2's P is set by the coupling: no input row, a derived results_devices row
    derived_gen_ids = {ids["gen"][r + 1][0] for r in rec["derived_gens"]}
    keep = []
    for row in step["inputs"]:
        carrier, et, eid, lid, q = row[:5]
        if et == "device" and q == "Pg" and eid in derived_gen_ids:
            step["results_devices"].append(row[:7] + ("derived",) + row[8:])
            continue
        keep.append(row)
    step["inputs"] = keep
    step["system"] = [r for r in step["system"] if r[4] not in _DROP_SYSTEM]
    conv_e = res.flags.get("converged", {})
    for uname, d in rec["source_power"].items():
        lid = dev_ids[uname]
        for part, carrier in (("E", "electric"), ("H", "heat")):
            v = d[part]
            if v is None:
                continue
            src = d[f"{part}_source"] or "derived"
            flag = "" if math.isfinite(v) else ("not_converged" if not conv_e.get(carrier, True) else "nonfinite")
            step["results_devices"].append((carrier, "device", uname, lid, part, "MW", v, src, flag))
    hist_rows = None
    if rec["coupling"] is not None:
        c = rec["coupling"]
        step["convergence"].append(("system", "system", "system", "", "coupling_mismatch", "MW", c["final_mismatch_MW"],
                                    "derived", "" if math.isfinite(c["final_mismatch_MW"]) else "not_converged"))
        hist_rows = []
        for k, P1, Phi2, dm in c["history"]:
            for q, v in (("coupling_mismatch", dm), ("P_slack_iterate", P1), ("Phi_slack_iterate", Phi2)):
                flag = "" if math.isfinite(v) else "not_applicable"
                hist_rows.append(("system", 1, k, q, "MW", v, flag))
        step["convergence_history"] = hist_rows
    run = IR.run_info(res, opts, label=f"barry_liu2016/{state_id}", adapter=ADAPTER_NAME)
    run["barry"] = {"case_file": _rel(cp), "case_sha256": _sha256_file(cp), "state_id": state_id,
                    "friction": rec["friction"],
                    "coupling": None if rec["coupling"] is None else {
                        k: rec["coupling"][k] for k in ("converged", "tol_MW", "max_outer", "start", "equations")},
                    "licence": "case data CC BY 4.0 (X. Liu, J. Wu, N. Jenkins, A. Bagdanavicius, Applied Energy 162 "
                               "(2016) 1238-1250, doi:10.1016/j.apenergy.2015.01.102); see the case file's NOTICE.txt"}
    key = dict(run_key_of(run), step={"time_index": 0, "timestamp": "", "history": hist_rows is not None})
    history_info = None
    if hist_rows is not None:
        history_info = {"captured": True, "method": "outer iterations of the adapter's decomposed electric-heat loop "
                                                    "(carrier 'system'); inner solver iterations not recorded",
                        "carriers": ["system"]}
    adapter = dict(ADAPTER_INFO)
    if hist_rows is None:
        adapter["empty_tables"] = {"convergence_history": "single-carrier state: no coupling loop (inner solver "
                                                          "iterations are not recorded by this adapter)"}
    meta = list(tmeta) + [("barry.case_file", _rel(cp)), ("barry.state_id", state_id),
                          ("barry.friction", json.dumps(rec["friction"], sort_keys=True)),
                          ("barry.ids", ROMAN_NOTE + "; heat nodes / pipes are the paper's numbers")]
    for c in doc.get("constants", []):
        meta.append((f"barry.constant.{c['name']}", json.dumps({"value": c["value"], "status": c.get("status")},
                                                                sort_keys=True)))
    if rec["coupling"] is not None:
        meta.append(("barry.coupling", json.dumps({k: v for k, v in rec["coupling"].items() if k != "history"},
                                                  sort_keys=True, default=IR._json_default)))
    with PackageWriter(out_dir, run, overwrite=overwrite, adapter=adapter, history=history_info, run_key=key,
                       extra_dictionary=EXTRA_DICTIONARY, record_host=record_host) as w:
        w.write_topology(topo)
        for k, v in meta:
            w.add_meta(k, v)
        w.add_step(0, "", step)
        for k, v in smeta:
            w.add_meta(k, v, 0, "")
        return w.close(xlsx=xlsx)


# ----------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m iesresults.adapters.barry_liu2016",
                                 description="Solve a Barry Island (Liu 2016) state with iescore and write its "
                                             "IES-Results package")
    ap.add_argument("--state", required=True, choices=list(STATES) + sorted(REFUSED_STATES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", default=None, help=f"case file (default {_rel(CASE_FILE)})")
    ap.add_argument("--friction", default=DEFAULT_FRICTION, choices=FRICTION_LAWS,
                    help="declared heat friction law (the paper does not publish one)")
    ap.add_argument("--tol-mw", type=float, default=OUTER_TOL_MW, help="coupling loop tolerance (MW)")
    ap.add_argument("--max-outer", type=int, default=OUTER_MAX)
    ap.add_argument("--xlsx", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args(argv)
    try:
        p = export_state(a.state, a.out, case_path=a.case, friction=a.friction, tol_MW=a.tol_mw, max_outer=a.max_outer,
                         xlsx=a.xlsx, overwrite=a.overwrite)
    except NotImplementedError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (BarryError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
