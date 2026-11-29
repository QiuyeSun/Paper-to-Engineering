"""Adapter: a legacy Octave workspace of the IES134 Demo (MAIN.m variables saved as .mat, e.g. run-legacy's
legacy_ws.mat, a ref-v1 workspace, or iescore's iescore_ws.mat) -> an IES-Results v1 single-point package.

The workspace is read with ``ies134post.workspace.load_workspace`` and labelled with the Demo's global label files
(e_text / g_text / h_text / c_text), so the element ids are the same N-, E-, G-, H- and C-labels the iescore adapter
writes and packages of both engines can be compared row by row.  IES134 Demo layout only (device placement of MAIN.m:
CCHP at bus 111 / gas node 100 / heat node 104 / the cold slack).

Fills (MAIN.m variables in brackets):
  electric buses Vm, Va, Pd, Qd, bus_type [E_results.bus], Pg / Qg per bus [E_results.gen]; branches status [E_data],
    Pf, Qf, Pt, Qt, Ploss = Pf+Pt, Qloss = Qf+Qt, S_max [E_results.branch]; generators Pg, Qg; units WT/PV/ES P
  gas nodes P_gauge [Pnode_G], P_law (= gauge, the legacy convention), load [load_G], supply [supply_G]; pipes
    f [f_pipeG], Re [Re], lambda [lambda_G], K [S_G], v [v_G]
  heat / cold nodes Ts, Tr, phi (inputs: load - supply before the device outputs, slack 0, i.e. at the CCHP heat node
    104 without the CCHP heat set point MAIN.m keeps in supply_H (MAIN.m:402); results_nodes at the heat device port
    nodes: load - supply - device output dis_power_H, as solved); pipes m (t/h) [m_pipeH/C], loss_legacy_formula
    [Q_loss_H/C]
  devices CCHP E/G/H/C/QT/QW/QH/QC, P2G E/G, set points of CCHP/EB/GB/TS/EC
  system DS_P, DS_Q, GS1, HS1_nodal [HS1_H], HS2, GS2 (supply at non-slack nodes that are not P2G ports),
    CCHP_C_cold_slack, electric loss_P/loss_Q, heat/cold loss_legacy_formula, ranges and totals computed from the arrays
Inputs of the workspace: MAIN.m adds the device inputs to E_data.bus (EB / EC / P2G, MAIN.m:451-453) and the device
fuel to load_G (CCHP / GB, MAIN.m:488-490) before solving, so 'Pd' and gas 'load' in inputs include them at the device
ports (the dictionary of a legacy package says so); results_nodes repeats Pd at the electric device port buses as
solved (E_results) so that plots read the same rows from iescore and legacy packages.
  convergence: electric converged / iterations [E_results.success / iterations]; gas iterations [Iter_G - 1],
    legacy_stop_error / tol [I_ERROR_G / Tol_ERROR_G]; heat / cold outer_iterations [Iter_H / Iter_C],
    legacy_stop_error / tol [MAX_mERROR / Tol_ERROR], converged = error within tolerance, iteration cap 100
Not filled (MAIN.m does not compute them): heat/cold node power, q, p, pipe end temperatures and physical pipe
losses, the enthalpy-exact slack HS1, electric bus voltage limits checks beyond the bus table, residual norms of an
independent evaluation (run ``python -m ies134 evaluate`` for those).
"""
from __future__ import annotations

import math
import os
from pathlib import Path

from .._paths import ensure_postprocess
from ..overlay import match as overlay_match, meta_rows as overlay_meta, run_record as overlay_run
from ..spec import SYSTEM_ELEMENT

ADAPTER_INFO = {
    "name": "legacy-octave-workspace",
    "fills": ["electric buses Vm, Va, Pd, Qd, Pg, Qg, bus_type; branches status, Pf, Qf, Pt, Qt, Ploss, Qloss, S_max; "
              "generators Pg, Qg; units P",
              "gas nodes P_gauge, P_law, load, supply; pipes f, Re, lambda, K, v",
              "heat/cold nodes Ts, Tr, phi; pipes m (t/h), loss_legacy_formula",
              "devices CCHP E/G/H/C/QT/QW/QH/QC, P2G E/G, device set points",
              "system DS_P, DS_Q, GS1, HS1_nodal, HS2, CCHP_C_cold_slack, losses, ranges, totals",
              "convergence: iterations and the legacy stopping errors / tolerances per carrier"],
    "not_filled": ["heat/cold node power, q, p, Ts_end, Tr_end, heat_loss_supply/return (physical losses), HS1 "
                   "(enthalpy-exact), residual norms (use the independent evaluator), per-iteration histories (MAIN.m "
                   "overwrites its error scalars)"],
}
# the semantics of a few inputs differ from an iescore package (MAIN.m modifies its input arrays before solving)
EXTRA_DICTIONARY = {
    ("inputs", "node", "electric", "Pd"): ("MW", "母线有功负荷（legacy 工作区 E_data.bus：MAIN.m 求解前已把 EB/EC/P2G 用电加到设备端口母线）",
                                          "bus active load of the legacy workspace E_data.bus (MAIN.m adds the EB / EC / "
                                          "P2G inputs at their buses before the power flow)"),
    ("results_nodes", "node", "electric", "Pd"): ("MW", "设备端口母线求解时的有功负荷（legacy E_results.bus，含设备用电）",
                                                 "active load as solved at a device port bus (legacy E_results.bus, "
                                                 "includes the device input)"),
    ("inputs", "node", "gas", "load"): ("m3/h", "节点用气负荷（legacy 工作区 load_G：MAIN.m 已把 CCHP、燃气锅炉用气加到其节点）",
                                       "node gas demand of the legacy workspace load_G (MAIN.m adds the CCHP and gas "
                                       "boiler fuel at their nodes)"),
    ("inputs", "node", "gas", "supply"): ("m3/h", "非平衡节点供气（legacy 工作区 supply_G）", "supply of a non-slack node "
                                         "(legacy workspace supply_G)"),
}
_HEAT_PORT_KINDS = ("CCHP", "EB", "GB", "TS")
_ELECTRIC_PORT_KINDS = ("EB", "EC", "P2G")
CCHP_BUS, CCHP_GAS_NODE, CCHP_HEAT_NODE = 111, 100, 104      # MAIN.m / iescore.ies134 (1-based)
ITER_CAP = 100                                              # MAIN.m:56, 153 (for Iter_C/Iter_H = 1:100)


def _demo_dir(demo_dir):
    if demo_dir:
        return Path(demo_dir)
    env = os.environ.get("IES134_DEMO_DIR")
    if env:
        return Path(env)
    from .._paths import REPO
    cand = REPO / "legacy" / "demo_mef"
    if (cand / "e_text.m").is_file():
        return cand
    raise FileNotFoundError("legacy Demo label files not found: pass demo_dir or set IES134_DEMO_DIR")


def _flag(v, structural=""):
    return "" if math.isfinite(float(v)) else (structural or "nonfinite")


def export_legacy_workspace(ws_path, out_dir, *, demo_dir=None, label=None, xlsx: bool = False,
                            overwrite: bool = False, branch_overlay=None, timestamp: str = "", **writer_kw):
    """Write the package of a legacy workspace; returns the path of package.json."""
    import numpy as np
    ensure_postprocess()
    from ies134post.workspace import load_workspace
    from ..writer import PackageWriter
    ws = load_workspace(ws_path, _demo_dir(demo_dir))
    L = ws.labels
    nodes, branches, devices, networks = [], [], [], []
    used = set()

    def lab(key, i):
        return L[key][i]

    Ed, Er = ws["E_data"], ws["E_results"]
    bus = np.asarray(Er["bus"], float)
    bus_in = np.asarray(Ed["bus"], float)
    gen = np.asarray(Er["gen"], float)
    br_in = np.asarray(Ed["branch"], float)
    br = np.asarray(Er["branch"], float)
    nb = bus.shape[0]
    idx = {int(b): i for i, b in enumerate(bus_in[:, 0])}
    role = {1: "PQ", 2: "PV", 3: "REF", 4: "NONE"}
    for i in range(nb):
        t = int(bus_in[i, 1])
        nodes.append(dict(carrier="electric", element_id=lab("ebus", i), local_id=i + 1, kind="bus", number=int(bus_in[i, 0]),
                          role=role.get(t, str(t)), is_slack=int(t == 3), base_kV=bus_in[i, 9], Vmax_pu=bus_in[i, 11],
                          Vmin_pu=bus_in[i, 12], Gs_MW=bus_in[i, 4], Bs_Mvar=bus_in[i, 5]))
    if len(L["ebranch"]) < br_in.shape[0]:
        raise ValueError(f"{len(L['ebranch'])} branch labels for {br_in.shape[0]} branches")
    unmatched = []
    for k in range(br_in.shape[0]):
        fi, ti = idx[int(br_in[k, 0])], idx[int(br_in[k, 1])]
        tap, shift = br_in[k, 8], br_in[k, 9]
        eid, fl, tl = lab("ebranch", k), lab("ebus", fi), lab("ebus", ti)
        m = overlay_match(branch_overlay, eid, fl, tl) if branch_overlay is not None else None
        if branch_overlay is not None and m is None:
            unmatched.append(eid)
        branches.append(dict(carrier="electric", element_id=eid, local_id=k + 1,
                             kind="transformer" if (tap not in (0.0, 1.0) or shift != 0) else "line",
                             from_element_id=fl, to_element_id=tl, from_local_id=fi + 1,
                             to_local_id=ti + 1, in_service=int(br_in[k, 10] > 0), r_pu=br_in[k, 2], x_pu=br_in[k, 3],
                             b_pu=br_in[k, 4], rate_a_MVA=br_in[k, 5], rate_ref_MVA=m[0] if m else None,
                             length_m=m[1] if m else None, tap_ratio=tap, shift_deg=shift))
    # generators and units (labels as iescore.ies134.build_case: units at the bus joined by '+', DS, CCHP)
    units = []
    for kind, var in (("WT", "WT"), ("PV", "PV"), ("ES", "ES")):
        if var in ws.raw:
            for j, row in enumerate(ws.mat(var)):
                units.append((f"{kind}{j + 1}", kind, int(row[0]), float(row[1]), j + 1))
    at = {}
    for name, _k, b, _p, _j in units:
        at.setdefault(b, []).append(name)
    gen_ids = []
    for r in range(gen.shape[0]):
        b = int(gen[r, 0])
        gl = "CCHP" if b == CCHP_BUS else ("+".join(at.get(b, [])) or ("DS" if r == 0 else ""))
        eid = f"{lab('ebus', idx[b])}:{gl}"
        if eid in used:
            eid = f"{eid}#{r + 1}"
        used.add(eid)
        gen_ids.append(eid)
        devices.append(dict(element_id=eid, local_id=r + 1, kind="generator", record="port", carrier="electric",
                            node_element_id=lab("ebus", idx[b]), node_local_id=idx[b] + 1, direction="out"))
        for q, col, unit in (("Pmax", 8, "MW"), ("Pmin", 9, "MW"), ("Qmax", 3, "Mvar"), ("Qmin", 4, "Mvar"),
                             ("Vg", 5, "p.u."), ("mBase", 6, "MVA"), ("status", 7, "-")):
            devices.append(dict(element_id=eid, local_id=r + 1, kind="generator", record="parameter", carrier="electric",
                                quantity=q, unit=unit, value=float(np.asarray(Ed["gen"], float)[r, col])))
    for name, kind, b, _p, j in units:
        used.add(name)
        devices.append(dict(element_id=name, local_id=j, kind=kind, record="port", carrier="electric",
                            node_element_id=lab("ebus", idx[b]), node_local_id=idx[b] + 1,
                            direction="bidirectional" if kind == "ES" else "out"))
    networks.append(dict(carrier="electric", quantity="baseMVA", unit="MVA", value=float(np.ravel(Ed["baseMVA"])[0]),
                         source="input"))
    # gas / heat / cold topology
    nodeG, pipeG = ws.mat("nodeG"), ws.mat("pipeG")
    for i in range(nodeG.shape[0]):
        nodes.append(dict(carrier="gas", element_id=lab("gnode", i), local_id=i + 1, kind="gas_node", number=i + 1,
                          role="slack" if i == 0 else "node", is_slack=int(i == 0)))
    for k in range(pipeG.shape[0]):
        fi, ti = int(pipeG[k, 1]) - 1, int(pipeG[k, 2]) - 1
        branches.append(dict(carrier="gas", element_id=lab("gpipe", k), local_id=k + 1, kind="pipe",
                             from_element_id=lab("gnode", fi), to_element_id=lab("gnode", ti), from_local_id=fi + 1,
                             to_local_id=ti + 1, in_service=1, length_m=pipeG[k, 3], diameter_mm=pipeG[k, 4],
                             roughness_mm=ws.scalar("K_G")))
    for q, unit, var in (("P_slack", "kPa", "P_GS"), ("rho", "kg/m3", "rouG"), ("nu", "m2/s", "uG"),
                         ("rough_mm", "mm", "K_G"), ("T", "K", "TG"), ("T0", "K", "T0")):
        networks.append(dict(carrier="gas", quantity=q, unit=unit, value=ws.scalar(var), source="input"))
    thermal = {}
    for carrier, key, sfx in (("heat", "h", "H"), ("cold", "c", "C")):
        node, pipe, typ = ws.mat(f"node{sfx}"), ws.mat(f"pipe{sfx}"), ws.col(f"type_{sfx}")
        slack = int(np.where(typ == 1)[0][0])
        thermal[carrier] = (node, pipe, typ, slack)
        for i in range(node.shape[0]):
            nodes.append(dict(carrier=carrier, element_id=lab(f"{key}node", i), local_id=i + 1, kind=f"{carrier}_node",
                              number=i + 1, role="slack" if i == slack else "node", is_slack=int(i == slack)))
        for k in range(pipe.shape[0]):
            fi, ti = int(pipe[k, 1]) - 1, int(pipe[k, 2]) - 1
            branches.append(dict(carrier=carrier, element_id=lab(f"{key}pipe", k), local_id=k + 1, kind="pipe",
                                 from_element_id=lab(f"{key}node", fi), to_element_id=lab(f"{key}node", ti),
                                 from_local_id=fi + 1, to_local_id=ti + 1, in_service=1, length_m=pipe[k, 3],
                                 diameter_mm=pipe[k, 4], U_W_m2K=pipe[k, 5], roughness_mm=ws.scalar(f"K_{sfx}")))
        rho = "rou_H" if sfx == "H" else "rou_C"
        for q, unit, var in (("Ta", "degC", f"Ta_{sfx}"), ("cp", "kJ/(kg K)", "cp"), ("rho", "kg/m3", rho),
                             ("rough_mm", "mm", f"K_{sfx}"), ("alpha", "-", f"alpha_{sfx}")):
            if var in ws.raw:
                networks.append(dict(carrier=carrier, quantity=q, unit=unit, value=ws.scalar(var), source="input"))
    # coupling devices
    dev_ids = {}

    def port(eid, lid, kind, carrier, key, i1, direction):
        devices.append(dict(element_id=eid, local_id=lid, kind=kind, record="port", carrier=carrier,
                            node_element_id=lab(key, i1 - 1), node_local_id=i1, direction=direction))

    def param(eid, lid, kind, carrier, q, unit, var):
        if var in ws.raw:
            devices.append(dict(element_id=eid, local_id=lid, kind=kind, record="parameter", carrier=carrier, quantity=q,
                                unit=unit, value=ws.scalar(var)))

    port("CCHP", 1, "CCHP", "electric", "ebus", idx[CCHP_BUS] + 1, "out")
    port("CCHP", 1, "CCHP", "gas", "gnode", CCHP_GAS_NODE, "in")
    port("CCHP", 1, "CCHP", "heat", "hnode", CCHP_HEAT_NODE, "out")
    port("CCHP", 1, "CCHP", "cold", "cnode", thermal["cold"][3] + 1, "out")
    for q, carrier, unit, var in (("COP", "coupling", "-", "COP_C"), ("eta_H", "coupling", "-", "eta_H_CCHP"),
                                  ("eta_Q", "coupling", "-", "eta_Q"), ("eta_E", "coupling", "-", "eta_cchp_E"),
                                  ("LHV", "gas", "kWh/m3", "LHV_G")):
        param("CCHP", 1, "CCHP", carrier, q, unit, var)
    tables = {k: ws.mat(k) if k in ws.raw else np.zeros((0, 4)) for k in ("P2G", "EB", "GB", "TS", "EC")}
    for j, r in enumerate(tables["P2G"]):
        eid = f"P2G{j + 1}"
        dev_ids.setdefault("P2G", []).append(eid)
        port(eid, j + 1, "P2G", "electric", "ebus", idx[int(r[0])] + 1, "in")
        port(eid, j + 1, "P2G", "gas", "gnode", int(r[1]), "out")
        param(eid, j + 1, "P2G", "coupling", "eta", "-", "eta_P2G")
        param(eid, j + 1, "P2G", "gas", "LHV", "kWh/m3", "LHV_G")
    for j, r in enumerate(tables["EB"]):
        eid = f"EB{j + 1}"
        port(eid, j + 1, "EB", "electric", "ebus", idx[int(r[1])] + 1, "in")
        port(eid, j + 1, "EB", "heat", "hnode", int(r[0]), "out")
    for j, r in enumerate(tables["GB"]):
        eid = f"GB{j + 1}"
        port(eid, j + 1, "GB", "gas", "gnode", int(r[1]), "in")
        port(eid, j + 1, "GB", "heat", "hnode", int(r[0]), "out")
    for j, r in enumerate(tables["TS"]):
        port(f"TS{j + 1}", j + 1, "TS", "heat", "hnode", int(r[0]), "bidirectional")
    for j, r in enumerate(tables["EC"]):
        eid = f"EC{j + 1}"
        port(eid, j + 1, "EC", "electric", "ebus", idx[int(r[1])] + 1, "in")
        port(eid, j + 1, "EC", "cold", "cnode", int(r[0]), "out")
    # ------------------------------------------------------------------ the operating point
    rows = {t: [] for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system", "convergence")}

    def add(table, carrier, et, eid, lid, q, unit, v, source, structural=""):
        v = float(v)
        rows[table].append((carrier, et, eid, lid, q, unit, v, source, _flag(v, structural)))

    succ = bool(np.ravel(Er["success"])[0])
    on = gen[:, 7] > 0
    Pg_bus, Qg_bus = np.zeros(nb), np.zeros(nb)
    for r in np.where(on)[0]:
        Pg_bus[idx[int(gen[r, 0])]] += gen[r, 1]
        Qg_bus[idx[int(gen[r, 0])]] += gen[r, 2]
    ports = {"electric": set(), "heat": set(), "gas_p2g": set()}
    for d in devices:
        if d["record"] != "port":
            continue
        if d["carrier"] == "electric" and d["kind"] in _ELECTRIC_PORT_KINDS:
            ports["electric"].add(int(d["node_local_id"]) - 1)
        elif d["carrier"] == "heat" and d["kind"] in _HEAT_PORT_KINDS:
            ports["heat"].add(int(d["node_local_id"]) - 1)
        elif d["carrier"] == "gas" and d["kind"] == "P2G":
            ports["gas_p2g"].add(int(d["node_local_id"]) - 1)
    for i in range(nb):
        e = lab("ebus", i)
        add("results_nodes", "electric", "node", e, i + 1, "Vm", "p.u.", bus[i, 7], "solved")
        add("results_nodes", "electric", "node", e, i + 1, "Va", "deg", bus[i, 8], "solved")
        add("inputs", "electric", "node", e, i + 1, "Pd", "MW", bus_in[i, 2], "input")
        if i in ports["electric"]:
            add("results_nodes", "electric", "node", e, i + 1, "Pd", "MW", bus[i, 2], "derived")
        add("inputs", "electric", "node", e, i + 1, "Qd", "Mvar", bus[i, 3], "input")
        add("results_nodes", "electric", "node", e, i + 1, "Pg", "MW", Pg_bus[i], "derived")
        add("results_nodes", "electric", "node", e, i + 1, "Qg", "Mvar", Qg_bus[i], "derived")
        add("results_nodes", "electric", "node", e, i + 1, "bus_type", "-", bus[i, 1], "derived")
    for k in range(br.shape[0]):
        e = lab("ebranch", k)
        Pf, Qf, Pt, Qt = br[k, 13], br[k, 14], br[k, 15], br[k, 16]
        add("inputs", "electric", "branch", e, k + 1, "status", "-", br_in[k, 10], "input")
        for q, v, u in (("Pf", Pf, "MW"), ("Qf", Qf, "Mvar"), ("Pt", Pt, "MW"), ("Qt", Qt, "Mvar"), ("Ploss", Pf + Pt, "MW"),
                        ("Qloss", Qf + Qt, "Mvar"), ("S_max", max(abs(complex(Pf, Qf)), abs(complex(Pt, Qt))), "MVA")):
            add("results_branches", "electric", "branch", e, k + 1, q, u, v, "derived")
    for r in range(gen.shape[0]):
        add("results_devices" if r == 0 else "inputs", "electric", "device", gen_ids[r], r + 1, "Pg", "MW", gen[r, 1],
            "solved" if r == 0 else "input")
        add("results_devices", "electric", "device", gen_ids[r], r + 1, "Qg", "Mvar", gen[r, 2], "solved")
    for name, _kind, _b, p, j in units:
        add("inputs", "electric", "device", name, j, "P", "MW", p, "input")
    # gas
    P, load, sup, f = ws.col("Pnode_G"), ws.col("load_G"), ws.col("supply_G"), ws.col("f_pipeG")
    for i in range(nodeG.shape[0]):
        e = lab("gnode", i)
        add("results_nodes", "gas", "node", e, i + 1, "P_gauge", "kPa", P[i], "solved")
        add("results_nodes", "gas", "node", e, i + 1, "P_law", "kPa", P[i], "derived")
        add("inputs", "gas", "node", e, i + 1, "load", "m3/h", load[i], "input")
        add("results_nodes" if i == 0 else "inputs", "gas", "node", e, i + 1, "supply", "m3/h", sup[i],
            "solved" if i == 0 else "input")
    extra = {"Re": ("Re", "-"), "lambda": ("lambda_G", "-"), "K": ("S_G", "kPa2/(m3/h)2"), "v": ("v_G", "m/s")}
    for k in range(pipeG.shape[0]):
        e = lab("gpipe", k)
        add("results_branches", "gas", "branch", e, k + 1, "f", "m3/h", f[k], "solved")
        for q, (var, unit) in extra.items():
            if var in ws.raw:
                add("results_branches", "gas", "branch", e, k + 1, q, unit, ws.col(var)[k], "derived",
                    "zero_flow" if f[k] == 0 else "")
    # heat / cold
    for carrier, key, sfx in (("heat", "h", "H"), ("cold", "c", "C")):
        node, pipe, typ, slack = thermal[carrier]
        Ts, Tr, m = ws.col(f"Ts_{sfx}"), ws.col(f"Tr_{sfx}"), ws.col(f"m_pipe{sfx}")
        ld, sp = ws.col(f"load_{sfx}"), ws.col(f"supply_{sfx}")
        dis = ws.col("dis_power_H") if sfx == "H" else np.zeros(node.shape[0])
        loss = ws.col(f"Q_loss_{sfx}")
        for i in range(node.shape[0]):
            e = lab(f"{key}node", i)
            add("results_nodes", carrier, "node", e, i + 1, "Ts", "degC", Ts[i], "solved")
            add("results_nodes", carrier, "node", e, i + 1, "Tr", "degC", Tr[i], "solved")
            phi_in = 0.0 if i == slack else ld[i] - sp[i]
            if carrier == "heat" and i == CCHP_HEAT_NODE - 1 and "CCHP_H" in ws.raw:
                phi_in += ws.scalar("CCHP_H")         # MAIN.m:402 keeps the CCHP heat set point in supply_H(104)
            add("inputs", carrier, "node", e, i + 1, "phi", "MW", phi_in, "input")
            if carrier == "heat" and i != slack and i in ports["heat"]:
                add("results_nodes", carrier, "node", e, i + 1, "phi", "MW", ld[i] - sp[i] - dis[i], "derived")
        for k in range(pipe.shape[0]):
            e = lab(f"{key}pipe", k)
            add("results_branches", carrier, "branch", e, k + 1, "m", "t/h", m[k], "solved")
            add("results_branches", carrier, "branch", e, k + 1, "loss_legacy_formula", "MW", loss[k], "legacy_formula")
    # devices
    for q, carrier, var in (("E", "electric", "CCHP_E"), ("G", "gas", "CCHP_G"), ("H", "heat", "CCHP_H"),
                            ("C", "cold", "CCHP_C"), ("QT", "coupling", "CCHP_QT"), ("QW", "coupling", "CCHP_QW"),
                            ("QH", "coupling", "CCHP_QH"), ("QC", "coupling", "CCHP_QC")):
        if var in ws.raw:
            unit = "m3/h" if q == "G" else "MW"
            add("results_devices", carrier, "device", "CCHP", 1, q, unit, ws.scalar(var), "derived")
    if "CCHP_H" in ws.raw:
        add("inputs", "heat", "device", "CCHP", 1, "H_set", "MW", ws.scalar("CCHP_H"), "input")
    for j, r in enumerate(tables["P2G"]):
        add("inputs", "electric", "device", f"P2G{j + 1}", j + 1, "E", "MW", r[2], "input")
        if j == 0 and "P2G_G" in ws.raw:
            add("results_devices", "gas", "device", "P2G1", 1, "G", "m3/h", ws.scalar("P2G_G"), "derived")
    for j, r in enumerate(tables["EB"]):
        add("inputs", "heat", "device", f"EB{j + 1}", j + 1, "H_set", "MW", r[2], "input")
        add("inputs", "electric", "device", f"EB{j + 1}", j + 1, "E_set", "MW", r[3], "input")
    for j, r in enumerate(tables["GB"]):
        add("inputs", "heat", "device", f"GB{j + 1}", j + 1, "H_set", "MW", r[2], "input")
        add("inputs", "gas", "device", f"GB{j + 1}", j + 1, "G_set", "m3/h", r[3], "input")
    for j, r in enumerate(tables["TS"]):
        add("inputs", "heat", "device", f"TS{j + 1}", j + 1, "H_set", "MW", r[1], "input")
    for j, r in enumerate(tables["EC"]):
        add("inputs", "cold", "device", f"EC{j + 1}", j + 1, "C_set", "MW", r[2], "input")
        add("inputs", "electric", "device", f"EC{j + 1}", j + 1, "E_set", "MW", r[3], "input")
    # system
    S = SYSTEM_ELEMENT

    def sysrow(carrier, q, unit, v, source="derived"):
        add("system", carrier, "system", S, "", q, unit, v, source)

    for q, carrier, unit, var, src in (("DS_P", "electric", "MW", "DS_P_E", "solved"), ("DS_Q", "electric", "Mvar", "DS_Q_E", "solved"),
                                       ("GS1", "gas", "m3/h", "GS1_G", "solved"), ("HS1_nodal", "heat", "MW", "HS1_H", "legacy_formula"),
                                       ("HS2", "heat", "MW", "HS2_H", "input"), ("CCHP_C_cold_slack", "cold", "MW", "CCHP_C", "derived")):
        if var in ws.raw:
            sysrow(carrier, q, unit, ws.scalar(var), src)
    Pf, Pt, Qf, Qt = br[:, 13], br[:, 15], br[:, 14], br[:, 16]
    sysrow("electric", "loss_P", "MW", float(np.sum(Pf + Pt)))
    sysrow("electric", "loss_Q", "Mvar", float(np.sum(Qf + Qt)))
    sysrow("electric", "V_min", "p.u.", float(bus[:, 7].min()))
    sysrow("electric", "V_max", "p.u.", float(bus[:, 7].max()))
    sysrow("electric", "Va_min", "deg", float(bus[:, 8].min()))
    sysrow("electric", "Va_max", "deg", float(bus[:, 8].max()))
    sysrow("electric", "load_P_total", "MW", float(bus[:, 2].sum()))
    sysrow("electric", "load_Q_total", "Mvar", float(bus[:, 3].sum()))
    sysrow("electric", "gen_P_total", "MW", float(gen[on, 1].sum()))
    sysrow("electric", "gen_Q_total", "Mvar", float(gen[on, 2].sum()))
    sysrow("gas", "P_gauge_min", "kPa", float(P.min()))
    sysrow("gas", "P_gauge_max", "kPa", float(P.max()))
    sysrow("gas", "load_total", "m3/h", float(load.sum()))
    sysrow("gas", "supply_total", "m3/h", float(sup.sum()))
    sysrow("gas", "GS2", "m3/h", float(sum(sup[i] for i in range(1, len(sup)) if i not in ports["gas_p2g"])), "input")
    for carrier, sfx in (("heat", "H"), ("cold", "C")):
        Ts, Tr, m = ws.col(f"Ts_{sfx}"), ws.col(f"Tr_{sfx}"), ws.col(f"m_pipe{sfx}")
        sysrow(carrier, "loss_legacy_formula", "MW", float(np.sum(ws.col(f"Q_loss_{sfx}"))), "legacy_formula")
        for q, v in (("Ts_min", np.nanmin(Ts)), ("Ts_max", np.nanmax(Ts)), ("Tr_min", np.nanmin(Tr)), ("Tr_max", np.nanmax(Tr))):
            sysrow(carrier, q, "degC", float(v))
        sysrow(carrier, "n_reversed_pipes", "-", int(np.sum(m < 0)))
    # convergence
    def cv(carrier, q, unit, v):
        add("convergence", carrier, "system", S, "", q, unit, v, "derived", "not_assessed")

    cv("electric", "converged", "-", int(succ))
    cv("electric", "iterations", "-", float(np.ravel(Er["iterations"])[0]))
    g_err, g_tol = ws.scalar("I_ERROR_G"), ws.scalar("Tol_ERROR_G")
    cv("gas", "converged", "-", int(g_err < g_tol))
    cv("gas", "iterations", "-", ws.n("Iter_G") - 1)
    cv("gas", "legacy_stop_error", "m3/h", g_err)
    cv("gas", "legacy_stop_tol", "m3/h", g_tol)
    conv_all = succ and g_err < g_tol
    for carrier, sfx in (("heat", "H"), ("cold", "C")):
        err, tol, it = ws.scalar(f"MAX_mERROR_{sfx}"), ws.scalar(f"Tol_ERROR_{sfx}"), ws.n(f"Iter_{sfx}")
        ok = err <= tol
        conv_all = conv_all and ok
        cv(carrier, "converged", "-", int(ok))
        cv(carrier, "outer_iterations", "-", it)
        cv(carrier, "legacy_stop_error", "t/h", err)
        cv(carrier, "legacy_stop_tol", "t/h", tol)
        cv(carrier, "flag_iteration_cap", "-", int((not ok) and it >= ITER_CAP))
    cv("system", "converged", "-", int(conv_all))
    if "legacy_wall_s" in ws.raw:
        cv("system", "wall_time_s", "s", ws.scalar("legacy_wall_s"))
    cv("system", "flag_nonfinite", "-", sum(1 for t, rr in rows.items() if t != "inputs" for r in rr if r[8] == "nonfinite"))
    cv("system", "n_nonfinite_inputs", "-", sum(1 for r in rows["inputs"] if r[8] == "nonfinite"))
    # ------------------------------------------------------------------ write
    env = ws.raw.get("legacy_env") if isinstance(ws.raw.get("legacy_env"), dict) else {}
    abc = int(ws.scalar("abc")) if "abc" in ws.raw and np.size(ws.raw["abc"]) else None
    run = {"engine": "legacy-octave MAIN.m", "engine_version": " ".join(f"{k} {v}" for k, v in sorted(env.items())) or None,
           "adapter": ADAPTER_INFO["name"], "case_name": "IES134", "case_identity": None, "profile": "asis (legacy MAIN.m)",
           "workspace_sha256": ws.sha256, "abc": abc, "label": label or f"legacy workspace {Path(ws_path).name}"}
    if branch_overlay is not None:
        run["branch_overlay"] = overlay_run(branch_overlay)
    # a workspace does not say whether MAIN.m ran the embedded Demo row unchanged: the timestamp is given by the caller
    # (e.g. the abc row's IES134_ABC_TIMESTAMPS for a plain run-legacy workspace), never inferred
    ts = (timestamp or "").replace(" ", "T")[:16]
    from ..writer import run_key_of
    with PackageWriter(out_dir, run, overwrite=overwrite, adapter=ADAPTER_INFO, extra_dictionary=EXTRA_DICTIONARY,
                       run_key=dict(run_key_of(run), step={"time_index": 0, "timestamp": ts}), **writer_kw) as w:
        w.write_topology({"nodes": nodes, "branches": branches, "devices": devices, "networks": networks})
        w.add_meta("workspace_file", Path(ws_path).name)
        w.add_meta("demo_labels", "e_text.m / g_text.m / h_text.m / c_text.m of the Demo directory")
        if branch_overlay is not None:
            for k, v in overlay_meta(branch_overlay, unmatched):
                w.add_meta(k, v)
        w.add_step(0, ts, rows)
        return w.close(xlsx=xlsx)
