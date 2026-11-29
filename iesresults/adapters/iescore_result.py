"""Adapter: an iescore solve (``iescore.system.SystemResult``) -> IES-Results v1 topology and step rows.

Works for every case iescore solves: the IES134 Demo (abc rows, dataset rows, every topology and control), generic
JSON cases (version 1 and 2) and S6 benchmark networks converted to iescore cases.  The node, branch, generator, unit
and coupling values come from ``iescore.results.long_rows`` unchanged (same values, units and source kinds; only the
coupling scalars are re-attached to their device or to the system table); totals, losses, balances and ranges from
``iescore.results.summary``; the residual norms and the relaxation-ladder record from ``iescore.sweep``
(``self_residuals``, ``fallback_columns``).

Fills (see :data:`ADAPTER_INFO`): every quantity of long_rows (electric bus / branch / generator / unit, gas node /
pipe, heat and cold node / pipe incl. the opt-in friction rows), device set points of the case's device tables,
coupling outputs (CCHP, P2G, EB under the derived controls), system totals and losses, and per-carrier convergence
records.  Not filled: anything iescore does not compute (e.g. gas compressor power, heat pump states, per-node supply
temperatures of S6b).

Inputs versus as-solved values at device ports: iescore's long_rows tags the as-solved bus load Pd, gas load / supply,
heat / cold phi and the CCHP generator Pg 'input', although the coupling and the control add the device input /
output to them.  At the nodes a coupling device connects to (device port nodes) this adapter writes the value as given
in the case to ``inputs`` (source input) and the as-solved value to ``results_nodes`` / ``results_devices`` (source
derived); elsewhere the two are the same and only the input row is written.  So an 'input load' plot never silently
includes solved device demand.

Opt-in extras: a reference branch-rating overlay (``branch_overlay``: rate_ref_MVA and electric line length_m, e.g. the
IES134 paper's Table B1), static-voltage-stability indices per step (``vsi``: system smin_J, cond_J, smin_Jr) and
per-iteration histories (rows from :mod:`iesresults.history`).
"""
from __future__ import annotations

import dataclasses
import json
import math
import re

from .._paths import ensure_iescore
from ..overlay import BRANCH_OVERLAYS, load_branch_overlay, match as overlay_match, meta_rows as overlay_meta  # noqa: F401
from ..spec import LONG_TABLES, RESULT_TABLE_OF, SYSTEM_ELEMENT

ensure_iescore()                     # an installed iescore, else <repo>/iescore (never the bare directory)

ADAPTER_NAME = "iescore-result"
ADAPTER_INFO = {
    "name": ADAPTER_NAME,
    "fills": [
        "electric buses: Vm, Va, Pd, Qd, Pg, Qg, bus_type; branches: status, Pf, Qf, Pt, Qt, Ploss, Qloss, S_max",
        "generators: Pg, Qg; electric units (WT/PV/ES): P",
        "gas nodes: P_gauge, P_law, load, supply; pipes: f, Re, lambda, K",
        "heat/cold nodes: Ts, Tr, phi, power, q, p, role; pipes: m (t/h), m_kgs, Ts_end, Tr_end, heat_loss_supply, "
        "heat_loss_return, loss_legacy_formula (+ Re, darcy_f, K for Reynolds-dependent friction laws)",
        "devices: set points of CCHP/P2G/EB/GB/TS/EC, CCHP E/G/H/C/QT/QW/QH/QC, P2G E/G, the CCHP generator Pg as "
        "derived by the coupling; EB E and H_station (heat supplied at the HS1 station) under dc_ebm / dc_ebm_cap, EB E "
        "and H under dc_ebm_local",
        "device port nodes: the input value as given in the case (inputs) and the as-solved value with the device "
        "input / output (results_nodes: Pd, gas load / supply, heat / cold phi)",
        "system: slack outputs (DS_P, DS_Q, GS1, HS1, HS1_nodal, HS1_outlet_T, CCHP_C_cold_slack), fixed sources (HS2, "
        "GS2), HS1_boiler under dc_ebm / dc_ebm_cap, losses (cold: also the signed cooling_loss_total), balances, ranges, "
        "totals, informational limit counts",
        "convergence per carrier: converged, iterations, residual norms, wall time, iteration-cap / non-finite / "
        "alternate-solution flags, relaxation-ladder level; full solver options in run.solve_options",
        "opt-in: per-iteration histories (convergence_history), reference branch ratings (rate_ref_MVA), static "
        "voltage stability indices (system smin_J, cond_J, smin_Jr), PV->PQ events (meta event.qlim_switched)",
    ],
    "not_filled": ["quantities iescore does not model: gas compressors, heat pumps, circulation pumps, per-node supply "
                   "temperatures (S6b)"],
}

# (long_rows carrier, quantity) -> element type
_NODE_Q = {"electric": ("Vm", "Va", "Pd", "Qd", "Pg", "Qg", "bus_type"),
           "gas": ("P_gauge", "P_law", "load", "supply"),
           "heat": ("Ts", "Tr", "phi", "power", "q", "p", "role")}
_BRANCH_Q = {"electric": ("status", "Pf", "Qf", "Pt", "Qt", "Ploss", "Qloss", "S_max"),
             "gas": ("f", "Re", "lambda", "K"),
             "heat": ("m", "m_kgs", "Ts_end", "Tr_end", "heat_loss_supply", "heat_loss_return", "loss_legacy_formula",
                      "Re", "darcy_f", "K")}
_NODE_Q["cold"], _BRANCH_Q["cold"] = _NODE_Q["heat"], _BRANCH_Q["heat"]
_DEV_CARRIER = {"E": "electric", "G": "gas", "H": "heat", "C": "cold", "QT": "coupling", "QW": "coupling",
                "QH": "coupling", "QC": "coupling"}
_SYSTEM_SCALARS = {"DS_P": "electric", "DS_Q": "electric", "GS1": "gas", "HS1": "heat", "HS1_nodal": "heat",
                   "HS1_outlet_T": "heat", "CCHP_C_cold_slack": "cold"}
_DEV_RE = re.compile(r"^(CCHP|P2G)(\d*)_(E|G|H|C|QT|QW|QH|QC)$")
BUS_ROLE = {1: "PQ", 2: "PV", 3: "REF", 4: "NONE"}
# device kinds whose ports change a node input during the solve (the CCHP electric port acts through its generator)
_PORT_KINDS = {"electric": ("EB", "EC", "P2G"), "gas": ("CCHP", "GB", "P2G"), "heat": ("CCHP", "EB", "GB", "TS"),
               "cold": ("CCHP", "EC")}
# (carrier, quantity) of the node inputs that coupling / control modify at device ports
_PORT_QUANTITIES = {("electric", "Pd"), ("gas", "load"), ("gas", "supply"), ("heat", "phi"), ("cold", "phi")}


class AdapterError(ValueError):
    """The result cannot be represented (e.g. an unmapped long_rows quantity after an engine update)."""


def _f(x):
    return None if x is None else float(x)


def _lab(labels, i, prefix):
    from iescore.results import _lab as lab
    return lab(labels, i, prefix)


def _unique(name: str, used: set) -> str:
    if name not in used:
        used.add(name)
        return name
    k = 2
    while f"{name}#{k}" in used:
        k += 1
    used.add(f"{name}#{k}")
    return f"{name}#{k}"


# ----------------------------------------------------------------------------------------------- topology
def build_topology(res, branch_overlay: dict | None = None) -> tuple:
    """(topology dict for PackageWriter.write_topology, ids, meta rows).  ``ids`` maps long_rows keys to package ids:
    {'gen': {row1: (element_id, local_id)}, 'unit': {name: (element_id, local_id)}, 'cchp': [...], 'p2g': [...],
    'eb': [...], 'gb': [...], 'ts': [...], 'ec': [...]}.  Static data come from the case as given (``res.case``),
    network constants from the networks as solved (they carry the profile conventions).  ``branch_overlay``
    (:func:`load_branch_overlay`) fills rate_ref_MVA and length_m of the electric branches whose label and end nodes
    match (either orientation); the others stay empty and are named in meta topology.branch_overlay_unmatched."""
    from iescore.electric import (BASE_KV, BR_B, BR_R, BR_STATUS, BR_X, BS, BUS_TYPE, F_BUS, GEN_BUS, GS, RATE_A, SHIFT,
                                  T_BUS, TAP, VMAX, VMIN)
    case = res.case
    nodes, branches, devices, networks, meta = [], [], [], [], []
    ids = {"gen": {}, "unit": {}, "cchp": [], "p2g": [], "eb": [], "gb": [], "ts": [], "ec": []}
    used = set()
    node_label = {}

    def param(eid, lid, kind, carrier, q, unit, v):
        fv = float(v)
        devices.append(dict(element_id=eid, local_id=lid, kind=kind, record="parameter", carrier=carrier, quantity=q,
                            unit=unit, value=fv, flag="" if math.isfinite(fv) else "unbounded"))

    def port(eid, lid, kind, carrier, node_idx, direction):
        devices.append(dict(element_id=eid, local_id=lid, kind=kind, record="port", carrier=carrier,
                            node_element_id=node_label[carrier][node_idx], node_local_id=node_idx + 1,
                            direction=direction))

    # electric ------------------------------------------------------------------------------
    en = case.electric
    bus_idx = {}
    if en is not None:
        bl = en.bus_labels
        node_label["electric"] = [_lab(bl, i, "bus") for i in range(en.bus.shape[0])]
        bus_idx = en.bus_index()
        for i in range(en.bus.shape[0]):
            b = en.bus[i]
            t = int(b[BUS_TYPE])
            nodes.append(dict(carrier="electric", element_id=node_label["electric"][i], local_id=i + 1, kind="bus",
                              number=int(b[0]), role=BUS_ROLE.get(t, str(t)), is_slack=int(t == 3), base_kV=float(b[BASE_KV]),
                              Vmax_pu=float(b[VMAX]), Vmin_pu=float(b[VMIN]), Gs_MW=float(b[GS]), Bs_Mvar=float(b[BS])))
        unmatched = []
        for k in range(en.branch.shape[0]):
            br = en.branch[k]
            fi, ti = bus_idx[int(br[F_BUS])], bus_idx[int(br[T_BUS])]
            kind = "transformer" if (br[TAP] not in (0.0, 1.0) or br[SHIFT] != 0) else "line"
            eid = _lab(en.branch_labels, k, "E")
            fl, tl = node_label["electric"][fi], node_label["electric"][ti]
            rate_ref = length = None
            if branch_overlay is not None:
                m = overlay_match(branch_overlay, eid, fl, tl)
                if m is not None:
                    rate_ref, length = m
                else:
                    unmatched.append(eid)
            branches.append(dict(carrier="electric", element_id=eid, local_id=k + 1, kind=kind,
                                 from_element_id=fl, to_element_id=tl,
                                 from_local_id=fi + 1, to_local_id=ti + 1, in_service=int(br[BR_STATUS] > 0),
                                 r_pu=float(br[BR_R]), x_pu=float(br[BR_X]), b_pu=float(br[BR_B]), rate_a_MVA=float(br[RATE_A]),
                                 rate_ref_MVA=rate_ref, length_m=length, tap_ratio=float(br[TAP]), shift_deg=float(br[SHIFT])))
        if branch_overlay is not None:
            meta.extend(overlay_meta(branch_overlay, unmatched))
        net = res.electric_net if res.electric_net is not None else en
        gl = case.gen_labels or net.gen_labels
        for r in range(en.gen.shape[0]):
            bi = bus_idx[int(en.gen[r, GEN_BUS])]
            raw = f"{node_label['electric'][bi]}:{gl[r] if gl and r < len(gl) else 'gen'}"   # = long_rows global_id
            eid = _unique(raw, used)
            ids["gen"][r + 1] = (eid, r + 1)
            port(eid, r + 1, "generator", "electric", bi, "out")
            g = en.gen[r]
            for q, col, unit in (("Pmax", 8, "MW"), ("Pmin", 9, "MW"), ("Qmax", 3, "Mvar"), ("Qmin", 4, "Mvar"),
                                 ("Vg", 5, "p.u."), ("mBase", 6, "MVA"), ("status", 7, "-")):
                param(eid, r + 1, "generator", "electric", q, unit, g[col])
        count = {}
        for u in (case.meta or {}).get("units", []):
            kind = str(u.get("kind") or "unit")
            count[kind] = count.get(kind, 0) + 1
            eid = _unique(str(u["name"]), used)
            ids["unit"][u["name"]] = (eid, count[kind])
            port(eid, count[kind], kind if kind in ("WT", "PV", "ES") else "unit", "electric", bus_idx[int(u["bus"])],
                 "bidirectional" if kind == "ES" else "out")
        networks.append(dict(carrier="electric", quantity="baseMVA", unit="MVA", value=float(net.baseMVA), source="input"))
    # gas -------------------------------------------------------------------------------------
    if case.gas is not None:
        gn = case.gas
        node_label["gas"] = [_lab(gn.node_labels, i, "gnode") for i in range(gn.n)]
        for i in range(gn.n):
            nodes.append(dict(carrier="gas", element_id=node_label["gas"][i], local_id=i + 1, kind="gas_node", number=i + 1,
                              role="slack" if i == gn.slack else "node", is_slack=int(i == gn.slack)))
        for k in range(gn.m):
            fi, ti = int(gn.fn[k]), int(gn.tn[k])
            branches.append(dict(carrier="gas", element_id=_lab(gn.pipe_labels, k, "G"), local_id=k + 1, kind="pipe",
                                 from_element_id=node_label["gas"][fi], to_element_id=node_label["gas"][ti],
                                 from_local_id=fi + 1, to_local_id=ti + 1, in_service=1, length_m=float(gn.L_m[k]),
                                 diameter_mm=float(gn.D_mm[k]), roughness_mm=float(gn.rough_mm)))
        gs = res.gas_net if res.gas_net is not None else gn
        for q, unit, v in (("P_slack", "kPa", gs.P_slack), ("rho", "kg/m3", gs.rho), ("nu", "m2/s", gs.nu),
                           ("rough_mm", "mm", gs.rough_mm), ("T", "K", gs.T), ("T0", "K", gs.T0), ("Z", "-", gs.Z),
                           ("P_atm", "kPa", gs.P_atm)):
            networks.append(dict(carrier="gas", quantity=q, unit=unit, value=float(v), source="input"))
        for k in ("friction", "re_convention", "pressure_basis"):
            meta.append((f"network.gas.{k}", getattr(gs, k)))
    # heat / cold -----------------------------------------------------------------------------
    import numpy as np
    for carrier, net0, nets in (("heat", case.heat, res.heat_net), ("cold", case.cold, res.cold_net)):
        if net0 is None:
            continue
        pre = carrier[0].upper()
        node_label[carrier] = [_lab(net0.node_labels, i, f"{pre}node") for i in range(net0.n)]
        for i in range(net0.n):
            nodes.append(dict(carrier=carrier, element_id=node_label[carrier][i], local_id=i + 1, kind=f"{carrier}_node",
                              number=i + 1, role="slack" if i == net0.slack else "node", is_slack=int(i == net0.slack)))
        rough = np.broadcast_to(np.asarray(net0.rough_mm, float), (net0.m,))
        Kf = net0.K_fixed if getattr(net0, "K_fixed", None) is not None else None
        for k in range(net0.m):
            fi, ti = int(net0.fn[k]), int(net0.tn[k])
            branches.append(dict(carrier=carrier, element_id=_lab(net0.pipe_labels, k, pre), local_id=k + 1, kind="pipe",
                                 from_element_id=node_label[carrier][fi], to_element_id=node_label[carrier][ti],
                                 from_local_id=fi + 1, to_local_id=ti + 1, in_service=1, length_m=float(net0.L_m[k]),
                                 diameter_mm=float(net0.D_mm[k]), roughness_mm=float(rough[k]), U_W_m2K=float(net0.U[k]),
                                 K_fixed_Pa_s2_kg2=None if Kf is None else float(Kf[k])))
        ns = nets if nets is not None else net0
        consts = [("Ts_set", "degC", ns.Ts_set), ("To", "degC", ns.To), ("Ta", "degC", ns.Ta),
                  ("cp", "kJ/(kg K)", ns.cp), ("rho", "kg/m3", ns.rho), ("alpha", "-", ns.alpha),
                  ("mass_factor", "-", ns.mass_factor)]
        if np.ndim(ns.rough_mm) == 0:
            consts.append(("rough_mm", "mm", ns.rough_mm))
        if ns.sink_slack_Tr is not None:
            consts.append(("sink_slack_Tr", "degC", ns.sink_slack_Tr))
        if getattr(ns, "nu", None) is not None:
            consts.append(("nu", "m2/s", ns.nu))
        for q, unit, v in consts:
            networks.append(dict(carrier=carrier, quantity=q, unit=unit, value=float(v), source="input"))
        for k in ("mode", "load_return", "friction", "slack_mode"):
            meta.append((f"network.{carrier}.{k}", getattr(ns, k, None)))
    # coupling devices ------------------------------------------------------------------------
    dev = case.devices

    def bus_node(bus):
        try:
            return bus_idx[int(bus)]
        except KeyError:
            raise AdapterError(f"device bus {bus} is not a bus of the electric network") from None

    for j, u in enumerate(dev.cchp):
        eid = _unique(u.name or "CCHP", used)
        ids["cchp"].append((eid, j + 1))
        if en is not None:
            port(eid, j + 1, "CCHP", "electric", bus_node(en.gen[u.gen_row, 0]), "out")
        if case.gas is not None:
            port(eid, j + 1, "CCHP", "gas", u.gas_node, "in")
        if case.heat is not None and u.heat_node is not None:
            port(eid, j + 1, "CCHP", "heat", u.heat_node, "out")
        if case.cold is not None and u.cold_slack:
            port(eid, j + 1, "CCHP", "cold", case.cold.slack, "out")
        for q, carrier, unit, v in (("COP", "coupling", "-", u.COP), ("eta_H", "coupling", "-", u.eta_H),
                                    ("eta_Q", "coupling", "-", u.eta_Q), ("eta_E", "coupling", "-", u.eta_E),
                                    ("LHV", "gas", "kWh/m3", u.LHV)):
            param(eid, j + 1, "CCHP", carrier, q, unit, v)
    for j, d in enumerate(dev.p2g):
        eid = _unique(d.name or f"P2G{j + 1}", used)
        ids["p2g"].append((eid, j + 1))
        port(eid, j + 1, "P2G", "electric", bus_node(d.bus), "in")
        port(eid, j + 1, "P2G", "gas", d.gas_node, "out")
        param(eid, j + 1, "P2G", "coupling", "eta", "-", d.eta)
        param(eid, j + 1, "P2G", "gas", "LHV", "kWh/m3", d.LHV)
    for j, d in enumerate(dev.eb):
        eid = _unique(d.name or f"EB{j + 1}", used)
        ids["eb"].append((eid, j + 1))
        port(eid, j + 1, "EB", "electric", bus_node(d.bus), "in")
        port(eid, j + 1, "EB", "heat", d.heat_node, "out")
        param(eid, j + 1, "EB", "coupling", "eta", "-", d.eta)
        param(eid, j + 1, "EB", "electric", "cap_E", "MW", d.cap_E_MW)
    for j, d in enumerate(dev.gb):
        eid = _unique(d.name or f"GB{j + 1}", used)
        ids["gb"].append((eid, j + 1))
        port(eid, j + 1, "GB", "gas", d.gas_node, "in")
        port(eid, j + 1, "GB", "heat", d.heat_node, "out")
    for j, d in enumerate(dev.ts):
        eid = _unique(d.name or f"TS{j + 1}", used)
        ids["ts"].append((eid, j + 1))
        port(eid, j + 1, "TS", "heat", d.heat_node, "bidirectional")
    for j, d in enumerate(dev.ec):
        eid = _unique(d.name or f"EC{j + 1}", used)
        ids["ec"].append((eid, j + 1))
        port(eid, j + 1, "EC", "electric", bus_node(d.bus), "in")
        port(eid, j + 1, "EC", "cold", d.cold_node, "out")
    # port nodes of the coupling devices (0-based local indices per carrier), excluding the slack nodes
    ports = {c: set() for c in _PORT_KINDS}
    slack = {"gas": getattr(case.gas, "slack", None), "heat": getattr(case.heat, "slack", None),
             "cold": getattr(case.cold, "slack", None), "electric": None}
    for d in devices:
        if d["record"] == "port" and d["kind"] in _PORT_KINDS.get(d["carrier"], ()):
            i = int(d["node_local_id"]) - 1
            if i != slack[d["carrier"]]:
                ports[d["carrier"]].add(i)
    ids["ports"] = {c: sorted(v) for c, v in ports.items()}
    topo = {"nodes": nodes, "branches": branches, "devices": devices, "networks": networks}
    return topo, ids, meta


def topology_digest(topo: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(topo, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------------------------------- step rows
def _nan_flag(value, converged, structural=None) -> str:
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return "nonfinite"
    if math.isfinite(fv):
        return ""
    if structural:
        return structural
    if math.isinf(fv) and converged:
        return "nonfinite"
    return "not_converged" if converged is False else "nonfinite"


def _thermal_structural(r, kind, local_id, net):
    """Reason of an undefined heat/cold value: MH1-pruned element, or a stagnant node / a pipe touching one."""
    if r is None:
        return None
    if kind == "node":
        i = int(local_id) - 1
        if not bool(r.node_active[i]):
            return "pruned"
        if bool(r.stagnant[i]):
            return "stagnant"
        return None
    k = int(local_id) - 1
    if not bool(r.pipe_active[k]):
        return "pruned"
    for i in (int(net.fn[k]), int(net.tn[k])):
        if not bool(r.node_active[i]):
            return "pruned"
        if bool(r.stagnant[i]):
            return "stagnant"
    return None


def self_residuals(res) -> dict:
    """iescore.sweep.self_residuals when all four carriers are present (IES134), else the same norms per present
    carrier (guarded copy of its formulas)."""
    import numpy as np
    from iescore import sweep
    if all(x is not None for x in (res.electric, res.gas, res.heat, res.cold)):
        return sweep.self_residuals(res)
    from iescore.thermal import check_result, thermal_residuals
    out = {}
    if res.electric is not None:
        out["e_mismatch_pu"] = res.electric.max_mismatch_pu
    if res.gas is not None:
        gn, gr = res.gas_net, res.gas
        b = gn.incidence() @ gr.f - (gn.load - gn.supply)
        b[gn.slack] = 0
        g, _ = gn.law_flow_term(gr.f)
        law = gr.P_law[gn.fn] ** 2 - gr.P_law[gn.tn] ** 2 - g
        out["g_balance_m3h"] = float(np.max(np.abs(b))) if b.size else 0.0
        out["g_law_rel"] = float(np.max(np.abs(law)) / (gn.P_slack + gn.p_offset) ** 2) if law.size else 0.0
    for key, net, r in (("h", res.heat_net, res.heat), ("c", res.cold_net, res.cold)):
        if r is None:
            continue
        R = thermal_residuals(net, r.m, np.nan_to_num(r.p), r.Ts, r.Tr, r.node_active, r.pipe_active)
        act = r.node_active & ~r.stagnant
        out[f"{key}_cont_kgs"] = float(np.nanmax(np.abs(np.where(act, R["continuity"], np.nan)), initial=0.0))
        out[f"{key}_mix_K"] = float(max(np.nanmax(np.abs(np.where(act, R["supply"], np.nan)), initial=0.0),
                                        np.nanmax(np.abs(np.where(act, R["return"], np.nan)), initial=0.0)))
        scale = float(np.nanmax(np.abs(net.K_at(r.m) * r.m ** 2), initial=1e-30)) or 1e-30
        out[f"{key}_law_rel"] = float(np.nanmax(np.abs(R["law"]), initial=0.0) / scale)
        out[f"{key}_conform"] = bool(check_result(net, r)["ok"])
    return out


def _case_value(res, carrier, q, i):
    """The node input of the case as given (before the coupling / control modify it)."""
    from iescore.electric import PD
    c = res.case
    if carrier == "electric":
        return float(c.electric.bus[i, PD])
    if carrier == "gas":
        return float((c.gas.load if q == "load" else c.gas.supply)[i])
    return float((c.heat if carrier == "heat" else c.cold).phi[i])


def step_rows(res, ids: dict, opts=None, wall_build_s=None, *, history=None, vsi: bool = False) -> tuple:
    """({table: [row tuple]}, [(meta key, value)]) of one solved state.  ``history``: convergence_history rows of
    :mod:`iesresults.history`; ``vsi``: add the static voltage stability indices of the solved electric state."""
    import numpy as np
    from iescore import results as R
    from iescore import sweep
    from iescore.system import SolveOptions
    opts = opts or SolveOptions()
    out = {t: [] for t in LONG_TABLES}
    conv = res.flags.get("converged", {})
    thermal = {"heat": (res.heat, res.heat_net), "cold": (res.cold, res.cold_net)}
    ports = ids.get("ports") or {}
    cchp_gen_rows = {u.gen_row + 1 for u in res.case.devices.cchp} if res.case.electric is not None else set()

    def add(table, carrier, et, eid, lid, q, unit, value, source, structural=None, converged=None):
        if table == "inputs":                       # an input does not depend on convergence
            flag = _nan_flag(value, None, structural)
        else:
            flag = _nan_flag(value, converged, structural)
        out[table].append((carrier, et, eid, lid, q, unit, value, source, flag))

    for carrier, lid, gid, q, unit, value, source in R.long_rows(res):
        if carrier == "coupling":
            if q in _SYSTEM_SCALARS:
                c = _SYSTEM_SCALARS[q]
                structural = None
                if q == "HS1_outlet_T" and res.heat is not None and (res.heat.sink_slack or res.heat.slack_exact <= 0):
                    structural = "not_applicable"           # the slack absorbs heat: no outlet temperature to produce
                add("system", c, "system", SYSTEM_ELEMENT, "", q, unit, value, source, structural, converged=conv.get(c))
                continue
            m = _DEV_RE.match(q)
            if not m:
                raise AdapterError(f"long_rows coupling scalar {q!r} has no mapping (update iesresults.adapters)")
            kind, sfx, part = m.groups()
            j = int(sfx or 1) - 1
            lst = ids["cchp" if kind == "CCHP" else "p2g"]
            if j >= len(lst):
                raise AdapterError(f"coupling scalar {q!r}: no device {kind} #{j + 1} in the case")
            eid, dlid = lst[j]
            table = "inputs" if source == "input" else "results_devices"
            add(table, _DEV_CARRIER[part], "device", eid, dlid, part, unit, value, source)
            continue
        if carrier == "electric_gen":
            eid, dlid = ids["gen"][int(lid)]
            if q == "Pg" and source == "input" and int(lid) in cchp_gen_rows:
                # a coupling unit's generator: the case value as given, and the set point derived by the coupling
                add("inputs", "electric", "device", eid, dlid, q, unit, float(res.case.electric.gen[int(lid) - 1, 1]),
                    "input")
                add("results_devices", "electric", "device", eid, dlid, q, unit, value, "derived",
                    converged=conv.get("electric"))
                continue
            table = "inputs" if source == "input" else "results_devices"
            add(table, "electric", "device", eid, dlid, q, unit, value, source, converged=conv.get("electric"))
            continue
        if carrier == "unit":
            eid, dlid = ids["unit"][lid]
            add("inputs" if source == "input" else "results_devices", "electric", "device", eid, dlid, q, unit, value, source)
            continue
        if q in _NODE_Q.get(carrier, ()):
            et = "node"
        elif q in _BRANCH_Q.get(carrier, ()):
            et = "branch"
        else:
            raise AdapterError(f"long_rows row ({carrier}, {q}) has no mapping (update iesresults.adapters)")
        structural = None
        if carrier == "gas" and et == "branch" and res.gas is not None and res.gas.f[int(lid) - 1] == 0:
            structural = "zero_flow"
        if carrier in thermal:
            r, net = thermal[carrier]
            try:
                fv = float(value)
            except (TypeError, ValueError):
                fv = float("nan")
            if not math.isfinite(fv):
                structural = _thermal_structural(r, et, lid, net)
        if source == "input" and et == "node" and (carrier, q) in _PORT_QUANTITIES and int(lid) - 1 in ports.get(carrier, ()):
            add("inputs", carrier, et, gid, lid, q, unit, _case_value(res, carrier, q, int(lid) - 1), "input")
            add("results_nodes", carrier, et, gid, lid, q, unit, value, "derived", structural, conv.get(carrier))
            continue
        table = "inputs" if source == "input" else RESULT_TABLE_OF[et]
        add(table, carrier, et, gid, lid, q, unit, value, source, structural, conv.get(carrier))
    # device set points (inputs) and derived-control device states ------------------------------
    dev = res.case.devices
    for (eid, lid), u in zip(ids["cchp"], dev.cchp):
        if u.heat_node is not None:
            add("inputs", "heat", "device", eid, lid, "H_set", "MW", u.heat_MW, "input")
        if not u.cold_slack:
            add("inputs", "cold", "device", eid, lid, "C_set", "MW", u.cold_MW, "input")
    for (eid, lid), d in zip(ids["eb"], dev.eb):
        add("inputs", "heat", "device", eid, lid, "H_set", "MW", d.H_MW, "input")
        add("inputs", "electric", "device", eid, lid, "E_set", "MW", d.E_MW, "input")
    for (eid, lid), d in zip(ids["gb"], dev.gb):
        add("inputs", "heat", "device", eid, lid, "H_set", "MW", d.H_MW, "input")
        add("inputs", "gas", "device", eid, lid, "G_set", "m3/h", d.G_m3h, "input")
    for (eid, lid), d in zip(ids["ts"], dev.ts):
        add("inputs", "heat", "device", eid, lid, "H_set", "MW", d.H_MW, "input")
    for (eid, lid), d in zip(ids["ec"], dev.ec):
        add("inputs", "cold", "device", eid, lid, "C_set", "MW", d.C_MW, "input")
        add("inputs", "electric", "device", eid, lid, "E_set", "MW", d.E_MW, "input")
    for key in ("dc_ebm", "dc_ebm_local"):
        cp = res.coupling.get(key)
        if cp:
            for (eid, lid), pe in zip(ids["eb"], cp.get("P_EB_MW", [])):
                add("results_devices", "electric", "device", eid, lid, "E", "MW", pe, "derived")
            for (eid, lid), h in zip(ids["eb"], cp.get("EB_heat_MW", [])):
                add("results_devices", "heat", "device", eid, lid, "H", "MW", h, "derived")
            if key == "dc_ebm":                     # dc_ebm / dc_ebm_cap: the EB heat goes to the HS1 station
                for (eid, lid), pe, d in zip(ids["eb"], cp.get("P_EB_MW", []), dev.eb):
                    add("results_devices", "heat", "device", eid, lid, "H_station", "MW", (pe - d.E_MW) * d.eta, "derived")
                if "HS1_boiler_MW" in cp:
                    add("system", "heat", "system", SYSTEM_ELEMENT, "", "HS1_boiler", "MW", cp["HS1_boiler_MW"], "derived",
                        converged=conv.get("heat"))
    # system ------------------------------------------------------------------------------------
    s = R.summary(res)

    def sysrow(carrier, q, unit, v, source="derived"):
        add("system", carrier, "system", SYSTEM_ELEMENT, "", q, unit, v, source, converged=conv.get(carrier))

    L, B, G, LIM = s["losses"], s["balances"], s["ranges"], s["limits_informational"]
    if res.electric is not None:
        er, enet = res.electric, res.electric_net
        sysrow("electric", "loss_P", "MW", L["electric_P_MW"])
        sysrow("electric", "loss_Q", "Mvar", L["electric_Q_Mvar"])
        sysrow("electric", "balance_P", "MW", B["electric_P_MW"])
        sysrow("electric", "balance_Q", "Mvar", B["electric_Q_Mvar"])
        for q, k, u in (("V_min", "V_min", "p.u."), ("V_max", "V_max", "p.u."), ("Va_min", "Va_min_deg", "deg"),
                        ("Va_max", "Va_max_deg", "deg")):
            sysrow("electric", q, u, G[k])
        on = er.gen[:, 7] > 0
        sysrow("electric", "load_P_total", "MW", float(np.sum(enet.bus[:, 2])))
        sysrow("electric", "load_Q_total", "Mvar", float(np.sum(enet.bus[:, 3])))
        sysrow("electric", "gen_P_total", "MW", float(np.sum(er.gen[on, 1])))
        sysrow("electric", "gen_Q_total", "Mvar", float(np.sum(er.gen[on, 2])))
        sysrow("electric", "n_V_below_min", "-", len(LIM["voltage_below_Vmin"]))
        sysrow("electric", "n_V_above_max", "-", len(LIM["voltage_above_Vmax"]))
        sysrow("electric", "n_gen_Q_outside_limits", "-", len(LIM["gen_Q_outside_limits"]))
        sysrow("electric", "flag_DS_above_63MVA", "-", int(bool(LIM["DS_above_63MVA"])))
    if res.gas is not None:
        gr, gn = res.gas, res.gas_net
        sysrow("gas", "balance_max_node", "m3/h", B["gas_max_node_m3h"])
        sysrow("gas", "P_gauge_min", "kPa", G["P_gas_min_kPa"])
        sysrow("gas", "P_gauge_max", "kPa", G["P_gas_max_kPa"])
        sup = gn.supply.copy()
        sup[gn.slack] = gr.slack_supply
        sysrow("gas", "load_total", "m3/h", float(np.sum(gn.load)))
        sysrow("gas", "supply_total", "m3/h", float(np.sum(sup)))
        sysrow("gas", "n_laminar_pipes", "-", int(LIM["gas_laminar_pipes_Re_lt_2300"]))
        sysrow("gas", "n_P_outside_200_400kPa", "-", int(LIM["gas_pressure_outside_200_400_kPa"]))
        sysrow("gas", "flag_GS1_above_8000", "-", int(bool(LIM["GS1_above_8000"])))
    for carrier, (r, net) in thermal.items():
        if r is None:
            continue
        base = res.case.heat if carrier == "heat" else res.case.cold
        ls, lr = L[f"{carrier}_to_ambient_supply_MW"], L[f"{carrier}_to_ambient_return_MW"]
        sysrow(carrier, "loss_ambient_supply", "MW", ls)
        sysrow(carrier, "loss_ambient_return", "MW", lr)
        sysrow(carrier, "loss_ambient_total", "MW", ls + lr)
        if carrier == "cold":
            sysrow(carrier, "cooling_loss_total", "MW", -(ls + lr))
        sysrow(carrier, "loss_legacy_formula", "MW", L[f"{carrier}_legacy_formula_MW"], "legacy_formula")
        sysrow(carrier, "balance", "MW", B[f"{carrier}_MW"])
        for q in ("Ts_min", "Ts_max", "Tr_min", "Tr_max"):
            sysrow(carrier, q, "degC", G[f"{carrier}_{q}"])
        sysrow(carrier, "n_reversed_pipes", "-", len(G[f"{carrier}_reversed_pipes"]))
        sysrow(carrier, "load_total", "MW", float(np.sum(r.node_power[r.roles == 1])))
        sysrow(carrier, "source_total", "MW", float(np.sum(r.node_power[(r.roles == 2) | (r.roles == 3)])))
        sysrow(carrier, "phi_load_total", "MW", float(np.sum(np.maximum(base.phi, 0.0))))
    if res.heat is not None:
        sysrow("heat", "flag_HS1_above_50MW", "-", int(bool(LIM["HS1_above_50MW"])))
        h0 = res.case.heat
        hp = set(ports.get("heat", ()))
        fixed = [i for i in range(h0.n) if i != h0.slack and i not in hp and h0.phi[i] < 0]
        sysrow("heat", "HS2", "MW", float(sum(-h0.phi[i] for i in fixed)), "input")
    if res.gas is not None:
        g0 = res.case.gas
        p2g = {d.gas_node for d in res.case.devices.p2g}
        sysrow("gas", "GS2", "m3/h", float(sum(g0.supply[i] for i in range(g0.n) if i != g0.slack and i not in p2g)),
               "input")
    if vsi and res.electric is not None:
        from ..analysis.vsi import indices_from_result
        ix = indices_from_result(res)
        for q in ("smin_J", "cond_J", "smin_Jr"):
            sysrow("electric", q, "-", ix.get(q, float("nan")))
    # convergence -------------------------------------------------------------------------------
    sr = self_residuals(res)
    fb = sweep.fallback_columns(res)
    tm = res.timing

    def cv(carrier, q, unit, v):
        add("convergence", carrier, "system", SYSTEM_ELEMENT, "", q, unit, v, "derived", structural="not_assessed")

    if res.electric is not None:
        er = res.electric
        cv("electric", "converged", "-", int(bool(er.converged)))
        cv("electric", "iterations", "-", int(er.iterations))
        cv("electric", "max_mismatch", "p.u.", er.max_mismatch_pu)
        cv("electric", "wall_time_s", "s", tm.get("electric_s", float("nan")))
        cv("electric", "flag_iteration_cap", "-", int((not er.converged) and er.iterations >= opts.electric.max_it))
        cv("electric", "flag_promoted_slack", "-", int(bool(getattr(er, "promoted_slack", False))))
        cv("electric", "n_qlim_switched", "-", len(er.qlim_switched or []))
    if res.gas is not None:
        gr = res.gas
        cv("gas", "converged", "-", int(bool(gr.converged)))
        cv("gas", "iterations", "-", int(gr.iterations))
        cv("gas", "residual_balance_max", "m3/h", sr["g_balance_m3h"])
        cv("gas", "residual_law_rel", "-", sr["g_law_rel"])
        cv("gas", "wall_time_s", "s", tm.get("gas_s", float("nan")))
        cv("gas", "flag_iteration_cap", "-", int((not gr.converged) and gr.iterations >= opts.gas.max_it))
    for carrier, key in (("heat", "h"), ("cold", "c")):
        r = thermal[carrier][0]
        if r is None:
            continue
        cv(carrier, "converged", "-", int(bool(r.converged)))
        cv(carrier, "outer_iterations", "-", int(r.outer_iterations))
        cv(carrier, "newton_iterations", "-", int(r.newton_iterations))
        cv(carrier, "residual_continuity_max", "kg/s", sr[f"{key}_cont_kgs"])
        cv(carrier, "residual_mixing_max", "K", sr[f"{key}_mix_K"])
        cv(carrier, "residual_law_rel", "-", sr[f"{key}_law_rel"])
        cv(carrier, "conform", "-", int(bool(sr[f"{key}_conform"])))
        cv(carrier, "wall_time_s", "s", tm.get(f"{carrier}_s", float("nan")))
        cv(carrier, "fallback_used", "-", int(bool(fb.get(f"{key}_fallback_used", False))))
        cv(carrier, "fallback_level", "-", int(fb.get(f"{key}_fallback_level", 0)))
        cv(carrier, "flag_iteration_cap", "-", int((not r.converged) and r.outer_iterations >= opts.thermal.max_outer))
        cv(carrier, "n_pruned_nodes", "-", len(r.flags.get("pruned_nodes", [])))
        cv(carrier, "flag_sink_slack", "-", int(bool(r.sink_slack)))
        if carrier == "heat":
            cv(carrier, "flag_dispatch_invalid", "-", int("heat_dispatch_invalid" in res.flags))
    alt = bool((res.heat is not None and res.heat.sink_slack) or "heat_dispatch_invalid" in res.flags
               or (res.electric is not None and getattr(res.electric, "promoted_slack", False)))
    nonfinite = sum(1 for t, rows in out.items() if t != "inputs" for row in rows if row[8] == "nonfinite")
    nonfinite_inputs = sum(1 for row in out["inputs"] if row[8] == "nonfinite")
    cv("system", "converged", "-", int(bool(res.converged)))
    cv("system", "outer_iterations", "-", int(res.outer_iterations))
    cv("system", "wall_time_s", "s", tm.get("total_s", float("nan")))
    if wall_build_s is not None:
        cv("system", "wall_build_s", "s", float(wall_build_s))
    cv("system", "flag_nonfinite", "-", int(nonfinite))
    cv("system", "n_nonfinite_inputs", "-", int(nonfinite_inputs))
    cv("system", "flag_alternate_solution", "-", int(alt))
    cv("system", "n_profile_mismatch", "-", len(res.flags.get("profile_mismatch", []) or []))
    # step meta ------------------------------------------------------------------------------
    meta = [("case_identity", res.identity.get("identity")), ("identity_verified", res.identity.get("base_verified")),
            ("engine_flags", json.dumps(res.flags, sort_keys=True, default=_json_default)),
            ("thermal_fallback", json.dumps(res.thermal_fallback, sort_keys=True, default=_json_default))]
    for name, r in (("electric", res.electric), ("gas", res.gas), ("heat", res.heat), ("cold", res.cold)):
        if r is not None and getattr(r, "message", ""):
            meta.append((f"message.{name}", r.message))
    if res.electric is not None and res.electric.qlim_switched:
        bl = res.electric_net.bus_labels
        bidx = res.electric_net.bus_index()
        ev = [{"generator": ids["gen"][int(g) + 1][0], "bus": _lab(bl, bidx[int(b)], "bus"), "limit": side,
               "Q_limit_Mvar": float(lim)} for g, b, side, lim in res.electric.qlim_switched]
        meta.append(("event.qlim_switched", json.dumps(ev, sort_keys=True)))
    if history:
        out["convergence_history"] = list(history)
    return out, meta


def _json_default(o):
    tn = type(o).__name__
    if tn.startswith(("float", "int", "uint", "bool")):
        return o.item()
    if tn == "ndarray":
        return o.tolist()
    return str(o)


# ----------------------------------------------------------------------------------------------- run meta
def run_info(res, opts=None, label=None, adapter=ADAPTER_NAME) -> dict:
    from iescore import __version__ as iv
    from iescore.profiles import PROFILES
    case = res.case
    standard = PROFILES.get(res.profile.name) == res.profile
    info = {"engine": "iescore", "engine_version": iv, "adapter": adapter, "case_name": case.name,
            "case_identity": res.identity.get("identity"), "profile": res.profile.name,
            "profile_is_standard": standard, "profile_fields": res.profile.to_dict(), "control": case.control.mode,
            "topology": (case.meta or {}).get("topology"), "label": label}
    from iescore.system import SolveOptions
    info["solve_options"] = solve_options_record(opts if opts is not None else SolveOptions())
    info["solve_options_given"] = opts is not None
    return info


def solve_options_record(opts) -> dict:
    """Every solver option of the solve (electric / gas / thermal tolerances, iteration caps, initial guesses, damping
    and acceleration, the heat solver and its fallback): dataclasses.asdict of iescore.system.SolveOptions."""
    d = dataclasses.asdict(opts)
    return json.loads(json.dumps(d, sort_keys=True, default=_json_default))


def export_result(res, out_dir, *, opts=None, label=None, timestamp: str = "", time_index: int = 0, xlsx: bool = False,
                  quantities=None, overwrite: bool = False, wall_build_s=None, extra_meta=None, history_rows=None,
                  history_info=None, branch_overlay=None, vsi: bool = False, run_extra: dict | None = None,
                  **writer_kw):
    """Write the package of one solved operating point; returns the path of package.json.  ``history_rows`` /
    ``history_info``: from :func:`iesresults.history.solve_with_history`; ``branch_overlay``: from
    :func:`load_branch_overlay`."""
    from ..writer import PackageWriter, run_key_of
    topo, ids, tmeta = build_topology(res, branch_overlay)
    run = run_info(res, opts, label)
    if branch_overlay is not None:
        run["branch_overlay"] = {"source": branch_overlay["source"], "sha256": branch_overlay["sha256"]}
    if vsi:
        run["vsi"] = True
    run.update(run_extra or {})
    # run_id: the request (case, profile, options, opt-in extras) and the step it is filed under, so two packages of
    # the same solve with different timestamps never share a run_id
    key = dict(run_key_of(run), step={"time_index": int(time_index), "timestamp": timestamp or "",
                                      "history": history_rows is not None})
    with PackageWriter(out_dir, run, overwrite=overwrite, quantities=quantities, adapter=ADAPTER_INFO,
                       history=history_info, run_key=key, **writer_kw) as w:   # an error before close() leaves nothing
        w.write_topology(topo)
        for k, v in tmeta:
            w.add_meta(k, v)
        for k, v in (extra_meta or {}).items():
            w.add_meta(k, v)
        step, smeta = step_rows(res, ids, opts, wall_build_s, history=history_rows, vsi=vsi)
        w.add_step(time_index, timestamp, step)
        for k, v in smeta:
            w.add_meta(k, v, time_index, timestamp)
        p = w.close(xlsx=xlsx)
        export_result.publish_note = w.publish_note
        return p
