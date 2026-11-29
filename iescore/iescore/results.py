"""Result exports: canonical long-format CSV and a JSON summary.

Long format, one row per quantity:  carrier, local_id, global_id, quantity, unit, value, source
  carrier    electric | gas | heat | cold | coupling | unit
  local_id   1-based row of the element in its network table (bus, branch, gen, node, pipe), or a name
  global_id  N-label for nodes, E/G/H/C label for branches and pipes, device name for units
  source     input | solved | derived | legacy_formula (a legacy reporting formula, known defect)
Units are the legacy native units (MW, Mvar, p.u., deg, m3/h, kPa, t/h, kg/s, deg C, Pa).
Opt-in models add rows/keys only when used (default outputs are unchanged): a Reynolds-dependent heat/cold
friction law adds per-pipe 'Re', 'darcy_f' and 'K' (Pa/(kg/s)2) rows; summary.json gains 'thermal_solver' and
'thermal_model' (:func:`nondefault_thermal_record`).
"""
from __future__ import annotations

import csv
import json
import math
import platform
import sys
from pathlib import Path

import numpy as np

from . import __version__
from .electric import BR_STATUS, GEN_BUS, PD, PF, PG, PT, QD, QF, QG, QT, VMAX, VMIN

FMT = "{:.17g}"
HEADER = ["carrier", "local_id", "global_id", "quantity", "unit", "value", "source"]


def _lab(labels, i, prefix):
    return labels[i] if labels and i < len(labels) else f"{prefix}{i + 1}"


def legacy_heat_loss_formula(Ts, m_th, fn, tn, cp):
    """MAIN.m:624 (DI-09): supply node-temperature drop counted twice, return drop omitted."""
    d = np.abs(Ts[fn] - Ts[tn])
    return (d + d) * np.abs(m_th) * cp / 3.6 / 1000.0


def legacy_cold_loss_formula(Ts, Tr, m_th, fn, tn, cp):
    """MAIN.m:644 (DI-10): sign of the cold gain is lost."""
    return np.abs(Ts[fn] - Ts[tn] + np.abs(Tr[tn] - Tr[fn])) * m_th * cp / 3.6 / 1000.0


def long_rows(res) -> list:
    rows = []
    add = rows.append
    case = res.case
    # electric ------------------------------------------------------------------------------
    if res.electric is not None:
        net, er = res.electric_net, res.electric
        bl = net.bus_labels
        idx = net.bus_index()
        Pg_bus = np.zeros(net.bus.shape[0]); Qg_bus = np.zeros(net.bus.shape[0])
        for g in er.gen:
            if g[7] > 0:
                Pg_bus[idx[int(g[GEN_BUS])]] += g[PG]; Qg_bus[idx[int(g[GEN_BUS])]] += g[QG]
        for i in range(net.bus.shape[0]):
            gid = _lab(bl, i, "bus")
            add(("electric", i + 1, gid, "Vm", "p.u.", er.Vm[i], "solved"))
            add(("electric", i + 1, gid, "Va", "deg", er.Va_deg[i], "solved"))
            add(("electric", i + 1, gid, "Pd", "MW", net.bus[i, PD], "input"))
            add(("electric", i + 1, gid, "Qd", "Mvar", net.bus[i, QD], "input"))
            add(("electric", i + 1, gid, "Pg", "MW", Pg_bus[i], "derived"))
            add(("electric", i + 1, gid, "Qg", "Mvar", Qg_bus[i], "derived"))
            add(("electric", i + 1, gid, "bus_type", "-", er.bus_type_final[i], "derived"))
        brl = net.branch_labels
        for k in range(net.branch.shape[0]):
            gid = _lab(brl, k, "E")
            b = er.branch[k]
            add(("electric", k + 1, gid, "status", "-", net.branch[k, BR_STATUS], "input"))
            for q, col, u in (("Pf", PF, "MW"), ("Qf", QF, "Mvar"), ("Pt", PT, "MW"), ("Qt", QT, "Mvar")):
                add(("electric", k + 1, gid, q, u, b[col], "derived"))
            add(("electric", k + 1, gid, "Ploss", "MW", b[PF] + b[PT], "derived"))
            add(("electric", k + 1, gid, "Qloss", "Mvar", b[QF] + b[QT], "derived"))
            add(("electric", k + 1, gid, "S_max", "MVA", max(abs(complex(b[PF], b[QF])), abs(complex(b[PT], b[QT]))), "derived"))
        gl = case.gen_labels or net.gen_labels
        refb = set(int(b) for b in (er.ref_buses or []))
        for r in range(er.gen.shape[0]):
            gid = f"{_lab(bl, idx[int(er.gen[r, GEN_BUS])], 'bus')}:{gl[r] if gl and r < len(gl) else 'gen'}"
            add(("electric_gen", r + 1, gid, "Pg", "MW", er.gen[r, PG], "solved" if int(er.gen[r, GEN_BUS]) in refb else "input"))
            add(("electric_gen", r + 1, gid, "Qg", "Mvar", er.gen[r, QG], "solved"))
        for u in case.meta.get("units", []):
            add(("unit", u["name"], f"{_lab(bl, idx[u['bus']], 'bus')}:{u['name']}", "P", "MW", u["P_MW"], "input"))
    # gas -------------------------------------------------------------------------------------
    if res.gas is not None:
        gn, gr = res.gas_net, res.gas
        for i in range(gn.n):
            gid = _lab(gn.node_labels, i, "gnode")
            add(("gas", i + 1, gid, "P_gauge", "kPa", gr.P_gauge[i], "solved"))
            add(("gas", i + 1, gid, "P_law", "kPa", gr.P_law[i], "derived"))
            add(("gas", i + 1, gid, "load", "m3/h", gn.load[i], "input"))
            sup = gr.slack_supply if i == gn.slack else gn.supply[i]
            add(("gas", i + 1, gid, "supply", "m3/h", sup, "solved" if i == gn.slack else "input"))
        for k in range(gn.m):
            gid = _lab(gn.pipe_labels, k, "G")
            add(("gas", k + 1, gid, "f", "m3/h", gr.f[k], "solved"))
            add(("gas", k + 1, gid, "Re", "-", gr.Re[k], "derived"))
            add(("gas", k + 1, gid, "lambda", "-", gr.lam[k], "derived"))
            add(("gas", k + 1, gid, "K", "kPa2/(m3/h)2", gr.K[k], "derived"))
    # heat / cold -----------------------------------------------------------------------------
    for carrier, net, r in (("heat", res.heat_net, res.heat), ("cold", res.cold_net, res.cold)):
        if r is None:
            continue
        for i in range(net.n):
            gid = _lab(net.node_labels, i, f"{carrier[0].upper()}node")
            add((carrier, i + 1, gid, "Ts", "degC", r.Ts[i], "solved"))
            add((carrier, i + 1, gid, "Tr", "degC", r.Tr[i], "solved"))
            add((carrier, i + 1, gid, "phi", "MW", 0.0 if i == net.slack else net.phi[i], "input"))
            add((carrier, i + 1, gid, "power", "MW", r.node_power[i], "derived"))
            add((carrier, i + 1, gid, "q", "kg/s", r.q[i], "derived"))
            add((carrier, i + 1, gid, "p", "Pa", r.p[i], "derived"))
            add((carrier, i + 1, gid, "role", "-", int(r.roles[i]), "derived"))
        m_th = r.m_th
        if carrier == "heat":
            leg = legacy_heat_loss_formula(r.Ts, m_th, net.fn, net.tn, net.cp)
        else:
            leg = legacy_cold_loss_formula(r.Ts, r.Tr, m_th, net.fn, net.tn, net.cp)
        for k in range(net.m):
            gid = _lab(net.pipe_labels, k, carrier[0].upper())
            add((carrier, k + 1, gid, "m", "t/h", m_th[k], "solved"))
            add((carrier, k + 1, gid, "m_kgs", "kg/s", r.m[k], "solved"))
            add((carrier, k + 1, gid, "Ts_end", "degC", r.Ts_end[k], "derived"))
            add((carrier, k + 1, gid, "Tr_end", "degC", r.Tr_end[k], "derived"))
            add((carrier, k + 1, gid, "heat_loss_supply", "MW", r.heat_loss_sup[k], "derived"))
            add((carrier, k + 1, gid, "heat_loss_return", "MW", r.heat_loss_ret[k], "derived"))
            add((carrier, k + 1, gid, "loss_legacy_formula", "MW", leg[k], "legacy_formula"))
        fs = getattr(r, "friction_state", None) or {}
        if fs:                                       # Reynolds-dependent friction only (opt-in)
            for k in range(net.m):
                gid = _lab(net.pipe_labels, k, carrier[0].upper())
                add((carrier, k + 1, gid, "Re", "-", fs["Re"][k], "derived"))
                add((carrier, k + 1, gid, "darcy_f", "-", fs["darcy_f"][k], "derived"))
                add((carrier, k + 1, gid, "K", "Pa/(kg/s)2", fs["K_at_state"][k], "derived"))
    # coupling scalars ------------------------------------------------------------------------
    for key, val, unit, src in scalar_items(res):
        add(("coupling", key, key, key, unit, val, src))
    return rows


def scalar_items(res) -> list:
    out = []
    if res.electric is not None:
        out += [("DS_P", float(res.electric.gen[0, PG]), "MW", "solved"), ("DS_Q", float(res.electric.gen[0, QG]), "Mvar", "solved")]
    if res.gas is not None:
        out.append(("GS1", res.gas.slack_supply, "m3/h", "solved"))
    if res.heat is not None:
        out += [("HS1", res.heat.slack_exact, "MW", "derived"), ("HS1_nodal", res.heat.slack_nodal, "MW", "legacy_formula"),
                ("HS1_outlet_T", res.heat.slack_outlet_T, "degC", "derived")]
    if res.cold is not None:
        out += [("CCHP_C_cold_slack", res.cold.slack_exact, "MW", "derived")]
    for j, c in enumerate(res.coupling.get("cchp", [])):
        sfx = "" if j == 0 else str(j + 1)
        for k, u in (("E", "MW"), ("G", "m3/h"), ("H", "MW"), ("C", "MW"), ("QT", "MW"), ("QW", "MW"), ("QH", "MW"), ("QC", "MW")):
            out.append((f"CCHP{sfx}_{k}", c[k], u, "derived"))
    for j, p in enumerate(res.coupling.get("p2g", [])):
        sfx = "" if j == 0 else str(j + 1)
        out += [(f"P2G{sfx}_E", p["P_MW"], "MW", "input"), (f"P2G{sfx}_G", p["G_m3h"], "m3/h", "derived")]
    return out


def write_long_csv(res, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for r in long_rows(res):
            v = r[5]
            if isinstance(v, (float, np.floating)):
                v = "nan" if math.isnan(v) else FMT.format(float(v))
            elif isinstance(v, (np.integer,)):
                v = int(v)
            w.writerow([r[0], r[1], r[2], r[3], r[4], v, r[6]])
    return path


def summary(res, record_host: bool = False) -> dict:
    """JSON summary of a solved state.  ``case.identity`` is the identity computed from the case content at
    solve time (``iescore.identity``), ``case.identity_verified`` whether its base was verified (None: could
    not be verified; the result label then says '(unverified)'); ``thermal_fallback`` states per carrier
    whether the relaxation ladder was used and at which level.  No absolute local path is written; the host
    name is recorded only with ``record_host``."""
    from .identity import case_identity
    from .profiles import PROFILES
    standard = PROFILES.get(res.profile.name) == res.profile
    idn = res.identity or case_identity(res.case)
    ident = idn["identity"]
    label = idn.get("label", ident)
    # no absolute paths (meta keys starting with '_' are in-memory only); the input rows are in results.csv
    meta = {k: v for k, v in res.case.meta.items()
            if k not in ("base_fingerprint", "input_rows") and not str(k).startswith("_")}
    meta["identity"] = ident
    meta["identity_verified"] = idn.get("base_verified")
    s = {"iescore_version": __version__, "case": meta, "case_name": res.case.name, "case_identity": idn,
         "result_label": f"{label} | model profile={res.profile.name}{'' if standard else ' (modified: model variant)'}"
                         f" | control={res.case.control.mode}",
         "profile": res.profile.to_dict(), "profile_is_standard": standard, "control": res.case.control.mode,
         "converged": res.converged, "thermal_fallback": res.thermal_fallback, "flags": res.flags,
         "timing_s": res.timing, "outer_iterations": res.outer_iterations}
    s["slacks"] = {k: v for k, v, _u, _s in scalar_items(res)}
    s["coupling"] = res.coupling
    s.update(nondefault_thermal_record(res))
    it, losses, ranges, bal, limits = {}, {}, {}, {}, {}
    if res.electric is not None:
        er, net = res.electric, res.electric_net
        it["electric"] = er.iterations
        it["electric_max_mismatch_pu"] = er.max_mismatch_pu
        losses["electric_P_MW"] = float(np.sum(er.branch[:, PF] + er.branch[:, PT]))
        losses["electric_Q_Mvar"] = float(np.sum(er.branch[:, QF] + er.branch[:, QT]))
        i_min, i_max = int(np.argmin(er.Vm)), int(np.argmax(er.Vm))
        ranges.update(V_min=float(er.Vm[i_min]), V_min_bus=_lab(net.bus_labels, i_min, "bus"),
                      V_max=float(er.Vm[i_max]), V_max_bus=_lab(net.bus_labels, i_max, "bus"),
                      Va_min_deg=float(er.Va_deg.min()), Va_max_deg=float(er.Va_deg.max()))
        Pg = float(er.gen[er.gen[:, 7] > 0, PG].sum()); Qg = float(er.gen[er.gen[:, 7] > 0, QG].sum())
        bal["electric_P_MW"] = Pg - float(net.bus[:, PD].sum()) - losses["electric_P_MW"]
        bal["electric_Q_Mvar"] = Qg - float(net.bus[:, QD].sum()) - losses["electric_Q_Mvar"]
        vlo = [net.bus_labels[i] if net.bus_labels else i + 1 for i in np.where(er.Vm < net.bus[:, VMIN] - 1e-9)[0]]
        vhi = [net.bus_labels[i] if net.bus_labels else i + 1 for i in np.where(er.Vm > net.bus[:, VMAX] + 1e-9)[0]]
        limits["voltage_below_Vmin"] = vlo
        limits["voltage_above_Vmax"] = vhi
        qv = [{"gen_row": r + 1, "Qg": float(g[QG]), "Qmin": float(g[4]), "Qmax": float(g[3])}
              for r, g in enumerate(er.gen) if g[7] > 0 and er.bus_type_final[net.bus_index()[int(g[0])]] in (2, 3)
              and (g[QG] > g[3] + 1e-6 or g[QG] < g[4] - 1e-6)]
        limits["gen_Q_outside_limits"] = qv
        limits["q_limit_switching"] = er.qlim_switched
    if res.gas is not None:
        gr, gn = res.gas, res.gas_net
        it["gas"] = gr.iterations
        ranges.update(P_gas_min_kPa=float(np.min(gr.P_gauge)), P_gas_max_kPa=float(np.max(gr.P_gauge)),
                      P_gas_min_node=_lab(gn.node_labels, int(np.argmin(gr.P_gauge)), "gnode"))
        A = gn.incidence()
        resid = A @ gr.f - (gn.load - gn.supply)
        resid[gn.slack] = 0.0
        bal["gas_max_node_m3h"] = float(np.max(np.abs(resid)))
        limits["gas_laminar_pipes_Re_lt_2300"] = int(np.sum((gr.Re < 2300) & (np.abs(gr.f) > 0)))
        limits["gas_pressure_outside_200_400_kPa"] = int(np.sum((gr.P_gauge < 200) | (gr.P_gauge > 400)))
    for carrier, net, r in (("heat", res.heat_net, res.heat), ("cold", res.cold_net, res.cold)):
        if r is None:
            continue
        it[f"{carrier}_outer"] = r.outer_iterations
        it[f"{carrier}_newton"] = r.newton_iterations
        ls, lr = float(np.sum(r.heat_loss_sup)), float(np.sum(r.heat_loss_ret))
        losses[f"{carrier}_to_ambient_supply_MW"] = ls
        losses[f"{carrier}_to_ambient_return_MW"] = lr
        if carrier == "heat":
            losses["heat_legacy_formula_MW"] = float(np.nansum(legacy_heat_loss_formula(r.Ts, r.m_th, net.fn, net.tn, net.cp)))
        else:
            losses["cold_legacy_formula_MW"] = float(np.nansum(legacy_cold_loss_formula(r.Ts, r.Tr, r.m_th, net.fn, net.tn, net.cp)))
        act = r.node_active & ~r.stagnant
        ranges[f"{carrier}_Ts_min"] = float(np.nanmin(np.where(act, r.Ts, np.nan)))
        ranges[f"{carrier}_Ts_max"] = float(np.nanmax(np.where(act, r.Ts, np.nan)))
        ranges[f"{carrier}_Tr_min"] = float(np.nanmin(np.where(act, r.Tr, np.nan)))
        ranges[f"{carrier}_Tr_max"] = float(np.nanmax(np.where(act, r.Tr, np.nan)))
        src = float(np.sum(r.node_power[(r.roles == 2) | (r.roles == 3)]))
        load = float(np.sum(r.node_power[r.roles == 1]))
        bal[f"{carrier}_MW"] = src - load - net.s * (ls + lr)
        ranges[f"{carrier}_reversed_pipes"] = [_lab(net.pipe_labels, k, "p") for k in r.flags.get("reversed_pipes", [])]
    if res.heat is not None:
        limits["HS1_above_50MW"] = bool(res.heat.slack_exact > 50)
    if res.gas is not None:
        limits["GS1_above_8000"] = bool(res.gas.slack_supply > 8000)
    if res.electric is not None:
        S_ds = abs(complex(res.electric.gen[0, PG], res.electric.gen[0, QG]))
        limits["DS_above_63MVA"] = bool(S_ds > 63)
    s.update(iterations=it, losses=losses, ranges=ranges, balances=bal, limits_informational=limits)
    s["environment"] = {"python": sys.version.split()[0], "numpy": np.__version__, "platform": platform.platform()}
    if record_host:
        s["environment"]["host"] = platform.node()
    try:
        import scipy
        s["environment"]["scipy"] = scipy.__version__
    except ImportError:  # pragma: no cover
        pass
    return s


def nondefault_thermal_record(res) -> dict:
    """summary.json keys written ONLY when a heat/cold network ran with a non-default solver or model, so that the
    summary of a default solve is unchanged:

      'thermal_solver'  when a carrier was solved by a solver other than 'decoupled': {carrier: solver name,
                        'provenance': {name: {sha256, source, origin}}} (the optional solvers of iescore.solvers
                        carry the sha256 of the verified module file)
      'thermal_model'   when a carrier uses a non-default friction law or slack_mode: {carrier: {'friction',
                        'nu_m2_s', 'slack_mode', 'friction_picard' (res.flags['friction'] of a Re-dependent law)}}"""
    from .thermal import THERMAL_SOLVERS
    out = {}
    used = {c: r.solver for c, r in (("heat", res.heat), ("cold", res.cold)) if r is not None}
    if any(v != "decoupled" for v in used.values()):
        prov = {}
        for name in sorted(set(used.values())):
            s = THERMAL_SOLVERS.get(name)
            prov[name] = s.provenance() if hasattr(s, "provenance") else {"name": name, "sha256": getattr(s, "sha256", None)}
        out["thermal_solver"] = {**used, "provenance": prov}
    models = {}
    for c, net, r in (("heat", res.heat_net, res.heat), ("cold", res.cold_net, res.cold)):
        if net is None:
            continue
        if getattr(net, "friction", "shifrinson") != "shifrinson" or getattr(net, "slack_mode", "pin") != "pin":
            models[c] = {"friction": net.friction, "nu_m2_s": net.nu, "slack_mode": net.slack_mode,
                         "friction_picard": r.flags.get("friction") if r is not None else None}
    if models:
        out["thermal_model"] = models
    return out


def _json_default(o):
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def write_summary(res, path, record_host: bool = False) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary(res, record_host), indent=1, default=_json_default, ensure_ascii=False,
                               allow_nan=True), encoding="utf-8")
    return path
