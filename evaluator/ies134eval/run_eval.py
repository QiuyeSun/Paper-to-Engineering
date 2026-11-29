"""Evaluate a legacy IES-134 workspace and write residual tables.

Usage:
  python -m ies134eval.run_eval --ws legacy_ws.mat --labels <Demo dir> --out <dir>
         [--tight-ws legacy_ws_tight.mat] [--no-pandapower]

Outputs (CSV + summary.json) are described in evaluator_report.md.
Evidence class of every number written here: [R] (our run of this evaluator
on the given workspace); the workspace itself is the legacy run [R, R1].
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import scipy

from . import __version__
from . import coupling as cpl
from . import electric as el
from . import gas
from . import legacy_io as io

TH = 3.6  # kg/s -> t/h


def write_csv(path, rows, cols=None):
    rows = list(rows)
    if not rows:
        Path(path).write_text("", encoding="utf-8")
        return
    cols = cols or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.12g}" if isinstance(v, (float, np.floating)) else v) for k, v in r.items()})


def lab(lbls, key, i, prefix):
    L = lbls.get(key, [])
    return L[i] if i < len(L) else f"{prefix}{i + 1}"


def stat(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if x.size == 0:
        return dict(n=0, max_abs=np.nan, rms=np.nan, argmax=-1)
    return dict(n=int(x.size), max_abs=float(np.max(np.abs(x))), rms=float(np.sqrt(np.mean(x ** 2))),
                argmax=int(np.argmax(np.abs(x))))


class Summary:
    def __init__(self):
        self.rows = []

    def add(self, network, check, unit, values, norm_desc="", norm_val=np.nan, where_labels=None,
            evidence="[R]", note=""):
        v = np.asarray(values, float).ravel()
        idx_all = np.arange(v.size)
        fin = np.isfinite(v)
        s = stat(v)
        loc = ""
        if s["n"] and where_labels is not None:
            loc = where_labels[idx_all[fin][s["argmax"]]]
        self.rows.append({
            "network": network, "check": check, "unit": unit, "n": s["n"],
            "max_abs": s["max_abs"], "rms": s["rms"], "location_of_max": loc,
            "normalizer": norm_desc, "normalizer_value": norm_val,
            "max_normalized": s["max_abs"] / norm_val if np.isfinite(norm_val) and norm_val else np.nan,
            "evidence": evidence, "note": note,
        })


# ------------------------------------------------------------------ electric
def eval_electric(ws, lbls, out, S, do_pp=True):
    case, st = io.electric_case(ws)
    base, bus, branch = case["baseMVA"], case["bus"], case["branch"]
    gen_rep = st["gen"]
    nb = bus.shape[0]
    blab = [lab(lbls, "ebus", i, "Ebus") for i in range(nb)]
    mis = el.nodal_mismatch(base, bus, gen_rep, branch, st["Vm"], st["Va"])
    Pd = bus[:, 2].sum()
    S.add("electric", "E1 nodal active-power mismatch at reported V,theta (own Ybus)", "MW", mis["dP"],
          "total Pd (MW)", Pd, blab)
    S.add("electric", "E2 nodal reactive-power mismatch at reported V,theta (own Ybus)", "Mvar", mis["dQ"],
          "total Pd (MW)", Pd, blab)
    own = np.c_[mis["Sf"].real, mis["Sf"].imag, mis["St"].real, mis["St"].imag]
    brl = [lab(lbls, "ebranch", i, "E") for i in range(branch.shape[0])]
    dfl = own - st["branch_flows"]
    S.add("electric", "E3 branch flows recomputed from V vs reported (Pf,Qf,Pt,Qt)", "MW/Mvar",
          np.max(np.abs(dfl), axis=1), "", np.nan, brl)
    loss = mis["loss"]
    Pg = gen_rep[gen_rep[:, 7] > 0, 1].sum()
    Qg = gen_rep[gen_rep[:, 7] > 0, 2].sum()
    gbal_P = Pg - Pd - loss.real.sum()
    gbal_Q = Qg - bus[:, 3].sum() - loss.imag.sum()
    S.add("electric", "E6 global active balance sum(Pg)-sum(Pd)-sum(losses)", "MW", [gbal_P], "total Pd", Pd)
    S.add("electric", "E6 global reactive balance sum(Qg)-sum(Qd)-sum(Qlosses)", "Mvar", [gbal_Q], "total Qd",
          bus[:, 3].sum())
    # input integrity
    cols_in = [c for c in range(13) if c not in (7, 8)]   # Vm, Va are initial values in E_data, results in E_results
    d_bus = np.abs(st["Ed_bus"][:, cols_in] - bus[:, cols_in]).max()
    d_br = np.abs(st["Ed_branch"] - branch).max()
    # own NR
    nr = el.solve_pf_nr(base, bus, case["gen_in"], branch, tol=1e-12)
    gon = gen_rep[gen_rep[:, 7] > 0]
    S.add("electric", "E4 own Newton-Raphson vs MATPOWER |dVm|", "p.u.", nr["Vm"] - st["Vm"], "", np.nan, blab,
          note=f"own NR converged={nr['converged']} it={nr['iterations']} max mismatch {nr['max_mismatch_pu']:.2e} p.u.")
    S.add("electric", "E4 own Newton-Raphson vs MATPOWER |dVa|", "deg", nr["Va_deg"] - st["Va"], "", np.nan, blab)
    S.add("electric", "E4 own NR vs MATPOWER generator P,Q (slack P; PV/slack Q)", "MW/Mvar",
          np.r_[nr["Pg"] - gon[:, 1], nr["Qg"] - gon[:, 2]], "", np.nan,
          [f"P gen@bus{int(b)}" for b in gon[:, 0]] + [f"Q gen@bus{int(b)}" for b in gon[:, 0]])
    loss = mis["loss"]
    pp = {"skipped": True}
    if do_pp:
        pp = el.pandapower_cross(base, bus, case["gen_in"], branch)
        if "error" not in pp:
            S.add("electric", "E5 pandapower runpp vs MATPOWER |dVm|", "p.u.", pp["Vm"] - st["Vm"], "", np.nan, blab,
                  note=(f"pandapower {pp['pandapower_version']}; converted ext_grid={pp['n_ext_grid']} gen={pp['n_gen']} "
                        f"sgen={pp['n_sgen']} line={pp['n_line']} trafo={pp['n_trafo']} load={pp['n_load']}"))
            S.add("electric", "E5 pandapower runpp vs MATPOWER |dVa|", "deg", pp["Va_deg"] - st["Va"], "", np.nan, blab)
            slack_row = gon[0]
            dpp = [pp["ext_grid_p_mw"][0] - slack_row[1], pp["ext_grid_q_mvar"][0] - slack_row[2]]
            gq = []
            for busnum, q in zip(pp["gen_bus"], pp["gen_q_mvar"]):
                rowq = gon[gon[:, 0] == busnum, 2]
                gq.append(q - rowq.sum())
            S.add("electric", "E5 pandapower vs MATPOWER slack P,Q and PV-gen Q", "MW/Mvar", np.r_[dpp, gq], "",
                  np.nan, ["slack P", "slack Q"] + [f"Q gen@bus{int(b)}" for b in pp["gen_bus"]])
            S.add("electric", "E5 pandapower total line losses vs own-Ybus losses (P, Q)", "MW/Mvar",
                  [pp["line_pl_mw"] - loss.real.sum(), pp["line_ql_mvar"] - loss.imag.sum()], "", np.nan,
                  ["P loss", "Q loss"])
    rows = []
    for i in range(nb):
        r = {"idx": i + 1, "bus": int(bus[i, 0]), "label": blab[i], "type": int(bus[i, 1]),
             "Vm": st["Vm"][i], "Va_deg": st["Va"][i], "Pd": bus[i, 2], "Qd": bus[i, 3],
             "Pg": el.gen_injection(bus, gen_rep)[i].real, "Qg": el.gen_injection(bus, gen_rep)[i].imag,
             "dP_MW": mis["dP"][i], "dQ_Mvar": mis["dQ"][i],
             "ownNR_Vm": nr["Vm"][i], "ownNR_Va_deg": nr["Va_deg"][i]}
        if do_pp and "error" not in pp:
            r.update({"pp_Vm": pp["Vm"][i], "pp_Va_deg": pp["Va_deg"][i]})
        rows.append(r)
    write_csv(out / "electric_bus.csv", rows)
    brows = []
    for k in range(branch.shape[0]):
        brows.append({"idx": k + 1, "label": brl[k], "from": int(branch[k, 0]), "to": int(branch[k, 1]),
                      "r": branch[k, 2], "x": branch[k, 3], "Pf_rep": st["branch_flows"][k, 0],
                      "Qf_rep": st["branch_flows"][k, 1], "Pt_rep": st["branch_flows"][k, 2],
                      "Qt_rep": st["branch_flows"][k, 3], "Pf_own": own[k, 0], "Qf_own": own[k, 1],
                      "Pt_own": own[k, 2], "Qt_own": own[k, 3], "Ploss_own": loss[k].real,
                      "Qloss_own": loss[k].imag})
    write_csv(out / "electric_branch.csv", brows)
    qlim = []
    for g in gon:
        qlim.append({"bus": int(g[0]), "Qg": g[2], "Qmax": g[3], "Qmin": g[4],
                     "within": bool(g[4] - 1e-9 <= g[2] <= g[3] + 1e-9)})
    info = {
        "matpower_success": st["success"], "matpower_iterations": st["iterations"],
        "n_bus": nb, "n_branch": int(branch.shape[0]), "branch_status_all_on": bool(np.all(branch[:, 10] > 0)),
        "branch_ratio_unique": np.unique(branch[:, 8]).tolist(), "baseKV_unique": np.unique(bus[:, 9]).tolist(),
        "E_data_vs_E_results_inputs_max_diff": float(max(d_bus, d_br)),
        "Pd_total": float(Pd), "Qd_total": float(bus[:, 3].sum()), "Pg_total": float(Pg), "Qg_total": float(Qg),
        "loss_P_own": float(loss.real.sum()), "loss_Q_own": float(loss.imag.sum()),
        "loss_P_reported": float((st["branch_flows"][:, 0] + st["branch_flows"][:, 2]).sum()),
        "loss_Q_reported": float((st["branch_flows"][:, 1] + st["branch_flows"][:, 3]).sum()),
        "gen_rows": [{"row": i + 1, "bus": int(g[0]), "Pg": float(g[1]), "Qg": float(g[2])} for i, g in enumerate(gen_rep[:3])],
        "Vm_min": float(st["Vm"].min()), "Vm_max": float(st["Vm"].max()),
        "Vm_min_bus": blab[int(np.argmin(st["Vm"]))],
        "own_nr": {"converged": nr["converged"], "iterations": nr["iterations"],
                   "max_mismatch_pu": nr["max_mismatch_pu"]},
        "q_limits": qlim,
        "pandapower": {k: (v.tolist() if isinstance(v, np.ndarray) and v.size < 5 else v)
                       for k, v in pp.items() if not isinstance(v, np.ndarray) or v.size < 5},
    }
    return info


# ----------------------------------------------------------------------- gas
def eval_gas(ws, lbls, out, S, ws_tight=None):
    net, load, supply, slack, Ps, st = io.gas_case(ws)
    n, m = net.n, net.m
    nlab = [lab(lbls, "gnode", i, "Gnode") for i in range(n)]
    plab = [lab(lbls, "gpipe", k, "G") for k in range(m)]
    A = net.incidence()
    bal = gas.node_balance_residual(net, st["f"], load, supply)
    implied_slack = load[slack] - (A @ st["f"])[slack]
    bal_ns = bal.copy(); bal_ns[slack] = np.nan
    tot_load = load.sum()
    S.add("gas", "G1 node flow balance (non-slack nodes)", "m3/h", bal_ns, "total gas load (m3/h)", tot_load, nlab)
    S.add("gas", "G2 slack GS1 reported minus implied by balance", "m3/h", [st["GS1"] - implied_slack],
          "total gas load", tot_load)
    law, lhs, rhs = net.law_residual(st["P"], st["f"])
    Psum = st["P"][net.fn] + st["P"][net.tn]
    dP_equiv = law / Psum   # P_f - P_t error equivalent (kPa)
    scale = np.maximum(np.abs(lhs), np.abs(rhs))
    S.add("gas", "G3 pipe law P_f^2-P_t^2-K(f)f|f| (code-equivalent GB 50028 law, legacy Re)", "kPa^2", law,
          "max |P_f^2-P_t^2| over pipes", float(np.max(np.abs(lhs))), plab)
    S.add("gas", "G3 pipe law residual as equivalent pressure-drop error", "kPa", dP_equiv,
          "slack pressure (kPa)", Ps, plab)
    S.add("gas", "G3 pipe law residual relative to own pipe drop (pipes with |dP^2|>1 kPa^2)", "-",
          np.where(scale > 1.0, law / np.maximum(scale, 1e-300), np.nan), "", np.nan, plab)
    # lambda recomputed vs workspace (consistency of the inputs/constants used)
    lam_ws = np.asarray(ws["lambda_G"], float)
    S_ws = np.asarray(ws["S_G"], float)
    lam_own = net.lam(st["f"])
    flow_ok = np.abs(st["f"]) > 1.0
    S.add("gas", "G3b friction factor own (at reported f) vs workspace lambda_G (|f|>1 m3/h)", "-",
          np.where(flow_ok, lam_own / lam_ws - 1, np.nan), "", np.nan, plab,
          note=f"workspace lambda_G is evaluated at the previous iterate; {int((~flow_ok).sum())} pipes with |f|<=1 m3/h excluded")
    S.add("gas", "G3b pipe coefficient own K vs workspace S_G (|f|>1 m3/h)", "-",
          np.where(flow_ok, net.K(st["f"]) / S_ws - 1, np.nan), "", np.nan, plab)
    # alternative laws at the legacy state
    netk, *_ = io.gas_case(ws, visc_kind="kinematic")
    netw, *_ = io.gas_case(ws, friction="weymouth")
    lawk = netk.law_residual(st["P"], st["f"])[0]
    laww = netw.law_residual(st["P"], st["f"])[0]
    S.add("gas", "G4 pipe law with Re = v d / nu (uG read as kinematic, as commented) at legacy state", "kPa",
          lawk / Psum, "slack pressure", Ps, plab, evidence="[R] variant")
    S.add("gas", "G5 Weymouth law (lambda=0.009407 D^-1/3) at legacy state", "kPa", laww / Psum,
          "slack pressure", Ps, plab, evidence="[R] variant")
    # own solves
    sol = gas.solve_gas(net, load, supply, slack, Ps, tol=1e-12)
    S.add("gas", "G6 own tight solve (same law) vs legacy: pressure", "kPa", sol["P"] - st["P"], "slack pressure",
          Ps, nlab, evidence="[R] modified independent solve")
    S.add("gas", "G6 own tight solve (same law) vs legacy: flow", "m3/h", sol["f"] - st["f"], "total gas load",
          tot_load, plab, evidence="[R] modified independent solve")
    variants = {}
    for name, vk, fr, off in [("code_law", "legacy_rho_over_nu", "altshul", 0.0),
                              ("kinematic_nu", "kinematic", "altshul", 0.0),
                              ("weymouth", "legacy_rho_over_nu", "weymouth", 0.0),
                              ("code_law_absP", "legacy_rho_over_nu", "altshul", 101.325),
                              ("kinematic_nu_absP", "kinematic", "altshul", 101.325),
                              ("weymouth_absP", "legacy_rho_over_nu", "weymouth", 101.325)]:
        nv, l2, s2, sl2, P2, _ = io.gas_case(ws, visc_kind=vk, friction=fr)
        sv = gas.solve_gas(nv, l2, s2, sl2, P2 + off, tol=1e-12)
        Pg_ = sv["P"] - off
        variants[name] = {"P": Pg_, "f": sv["f"], "Pmin": float(Pg_.min()), "Pmax": float(Pg_.max()),
                          "Pmin_node": nlab[int(np.argmin(Pg_))], "Pmax_node": nlab[int(np.argmax(Pg_))],
                          "max_dP_vs_legacy": float(np.max(np.abs(Pg_ - st["P"]))),
                          "max_df_vs_legacy": float(np.max(np.abs(sv["f"] - st["f"]))),
                          "slack_supply": float(sv["slack_supply"]), "iterations": sv["iterations"],
                          "converged": bool(sv["converged"])}
        if name != "code_law":
            S.add("gas", f"G7 variant '{name}' solved vs legacy: pressure", "kPa", Pg_ - st["P"], "slack pressure",
                  Ps, nlab, evidence="[R] variant (different model, not the same case)")
    tight_cmp = None
    if ws_tight is not None:
        nt, lt, st_t, slt, Pt, stt = io.gas_case(ws_tight)
        svt = gas.solve_gas(nt, lt, st_t, slt, Pt, tol=1e-12)
        tight_cmp = {"max_dP_own_vs_octave_tight": float(np.max(np.abs(svt["P"] - stt["P"]))),
                     "max_df_own_vs_octave_tight": float(np.max(np.abs(svt["f"] - stt["f"])))}
        S.add("gas", "G8 own tight solve vs Octave legacy run with tolerance 1e-8 (same inputs)", "kPa",
              svt["P"] - stt["P"], "slack pressure", Ps, nlab, evidence="[R] cross-check")
    rows = []
    for i in range(n):
        rows.append({"idx": i + 1, "label": nlab[i], "P_legacy": st["P"][i], "load": load[i],
                     "supply_fixed": supply[i], "balance_res": bal[i] if i != slack else np.nan,
                     "P_tight_own": sol["P"][i], **{f"P_{k}": v["P"][i] for k, v in variants.items() if k != "code_law"}})
    write_csv(out / "gas_node.csv", rows)
    prow = []
    for k in range(m):
        prow.append({"idx": k + 1, "label": plab[k], "from": nlab[net.fn[k]], "to": nlab[net.tn[k]],
                     "L_m": net.L_m[k], "D_mm": net.D_mm[k], "f_legacy": st["f"][k],
                     "Re_legacy_conv": net.reynolds(st["f"])[k], "lambda_own": lam_own[k], "lambda_ws": lam_ws[k],
                     "lambda_weymouth": netw.lam(st["f"])[k],
                     "lhs_dP2": lhs[k], "K_f_absf": rhs[k], "law_res_kPa2": law[k], "dP_equiv_kPa": dP_equiv[k],
                     "lawres_kin_kPa": lawk[k] / Psum[k], "lawres_weymouth_kPa": laww[k] / Psum[k],
                     "f_tight_own": sol["f"][k], **{f"f_{kk}": v["f"][k] for kk, v in variants.items() if kk != "code_law"}})
    write_csv(out / "gas_pipe.csv", prow)
    info = {"total_load": float(tot_load), "GS1_reported": st["GS1"], "GS1_implied": float(implied_slack),
            "supply_fixed_total": float(supply.sum()), "P_min": float(st["P"].min()), "P_max": float(st["P"].max()),
            "P_min_node": nlab[int(np.argmin(st["P"]))], "P_max_node": nlab[int(np.argmax(st["P"]))],
            "own_tight": {"iterations": sol["iterations"], "converged": bool(sol["converged"]),
                          "slack_supply": float(sol["slack_supply"])},
            "variants": {k: {kk: vv for kk, vv in v.items() if kk not in ("P", "f")} for k, v in variants.items()},
            "tight_cmp": tight_cmp,
            "n_reversed_pipes": int(np.sum(st["f"] < 0))}
    return info


# ----------------------------------------------------------------- thermal
def eval_thermal(kind, ws, lbls, out, S, ws_tight=None):
    if kind == "heat":
        net, st = io.heat_case(ws)
        netc, _ = io.heat_case(ws, exp_mass_scale=0.278 * 3.6)
        nkey, pkey, pre = "hnode", "hpipe", "H"
        rep_src = {"slack": st["HS1"]}
    else:
        net, st = io.cold_case(ws)
        netc, _ = io.cold_case(ws, exp_mass_scale=0.278 * 3.6)
        nkey, pkey, pre = "cnode", "cpipe", "C"
        rep_src = {"slack": st["CCHP_C"]}
    n, m = net.n, net.m
    nlab = [lab(lbls, nkey, i, f"{pre}node") for i in range(n)]
    plab = [lab(lbls, pkey, k, pre) for k in range(m)]
    r = net.residuals(st["m"], st["Ts"], st["Tr"])
    src_all = r["src_nodes_all"]
    q_src_tot = -np.sum(r["q_act"][src_all])
    net_name = kind
    S.add(net_name, f"{pre}1 continuity (non-slack nodes)", "kg/s", r["cont"], "total source mass flow (kg/s)",
          q_src_tot, nlab)
    if r["loop_res"].size:
        S.add(net_name, f"{pre}2 loop pressure equation sum s K m|m|", "Pa", r["loop_res"],
              "sum |K m^2| around loop (Pa)", float(r["loop_scale"][0]), [f"loop{j + 1}" for j in range(r["loop_res"].size)],
              note=f"{r['loop_res'].size} independent loop(s); pipes in loop: "
                   + ";".join(",".join(plab[k] for k in np.where(np.abs(c) > 0)[0]) for c in r["cycles"]))
    dT = 50.0 if kind == "heat" else 5.0
    single = np.where(r["sup_nin"] == 1, r["sup_res"], np.nan)
    multi = np.where(r["sup_nin"] >= 2, r["sup_res"], np.nan)
    S.add(net_name, f"{pre}3 supply pipe temperature-drop law (single-inflow nodes)", "K", single,
          "design supply-return difference (K)", dT, nlab)
    S.add(net_name, f"{pre}4 supply mixing (nodes with >=2 inflows)", "K", multi, "design supply-return difference",
          dT, nlab)
    S.add(net_name, f"{pre}5 return drop law + mixing (non-load nodes)", "K",
          np.where(np.isin(np.arange(n), net.load_nodes), np.nan, r["ret_res"]), "design supply-return difference",
          dT, nlab)
    S.add(net_name, f"{pre}5b return temperature at load nodes minus To", "K", st["Tr"][net.load_nodes] - net.To,
          "", np.nan, [nlab[i] for i in net.load_nodes])
    S.add(net_name, f"{pre}6 load power identity Phi - cp q (Ts - To) with q from flows", "MW", r["load_res"],
          "total load (MW)", float(net.load_P.sum()), [nlab[i] for i in net.load_nodes])
    srcl = [nlab[i] for i in src_all]
    spec = np.r_[rep_src["slack"], net.src_P]
    S.add(net_name, f"{pre}7 source power: set/reported minus cp q (Ts - Tr) from flows", "MW", spec - r["src_calc"],
          "total load (MW)", float(net.load_P.sum()), srcl)
    S.add(net_name, f"{pre}7b slack source: enthalpy-exact power minus nodal formula", "MW",
          [r["src_exact"][0] - r["src_calc"][0]], "total load (MW)", float(net.load_P.sum()), [srcl[0]],
          note=f"slack outlet temperature required to hold node at set point: {r['src_outlet_T'][0]:.6f} C")
    S.add(net_name, f"{pre}8 global energy balance (enthalpy-exact sources) sum src - sum load - losses", "MW",
          [r["balance_exact"]], "total load (MW)", float(net.load_P.sum()))
    S.add(net_name, f"{pre}8b global energy balance using nodal-formula slack power", "MW",
          [r["balance_nodal"]], "total load (MW)", float(net.load_P.sum()))
    rc = netc.residuals(st["m"], st["Ts"], st["Tr"])
    S.add(net_name, f"{pre}1c continuity under legacy 0.278 convention (same as {pre}1; conversion-free)", "kg/s",
          rc["cont"], "total source mass flow (kg/s)", q_src_tot, nlab)
    S.add(net_name, f"{pre}3c supply drop law with legacy 0.278 factor (isolates stopping-rule/damping effect)", "K",
          np.where(rc["sup_nin"] == 1, rc["sup_res"], np.nan), "design supply-return difference", dT, nlab)
    S.add(net_name, f"{pre}4c supply mixing with legacy 0.278 factor", "K",
          np.where(rc["sup_nin"] >= 2, rc["sup_res"], np.nan), "design supply-return difference", dT, nlab)
    S.add(net_name, f"{pre}5c return drop+mixing with legacy 0.278 factor", "K",
          np.where(np.isin(np.arange(n), net.load_nodes), np.nan, rc["ret_res"]), "design supply-return difference",
          dT, nlab)
    loss_true = r["loss_sup"].sum() + r["loss_ret"].sum()
    loss_rep = float(np.sum(st["Q_loss_reported"]))
    S.add(net_name, f"{pre}9 reported pipe losses (Results_*_pipe col 5) minus physical losses", "MW",
          [loss_rep - loss_true], "physical losses (MW)", float(loss_true))
    # tight solves
    sol = net.solve(tol=1e-12)
    solc = netc.solve(tol=1e-12)
    rs = net.residuals(sol["m"], sol["Ts"], sol["Tr"])
    rsc = netc.residuals(solc["m"], solc["Ts"], solc["Tr"])
    S.add(net_name, f"{pre}10 own tight solve (exact 1/3.6) vs legacy: flow", "t/h", (sol["m"] - st["m"]) * TH,
          "", np.nan, plab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}10 own tight solve (exact 1/3.6) vs legacy: supply T", "K", sol["Ts"] - st["Ts"], "",
          np.nan, nlab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}10 own tight solve (exact 1/3.6) vs legacy: return T", "K", sol["Tr"] - st["Tr"], "",
          np.nan, nlab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}11 own tight solve (legacy 0.278 factor in exponent) vs legacy: flow", "t/h",
          (solc["m"] - st["m"]) * TH, "", np.nan, plab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}11 own tight solve (legacy 0.278 factor) vs legacy: supply T", "K", solc["Ts"] - st["Ts"],
          "", np.nan, nlab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}11 own tight solve (legacy 0.278 factor) vs legacy: return T", "K", solc["Tr"] - st["Tr"],
          "", np.nan, nlab, evidence="[R] modified independent solve")
    S.add(net_name, f"{pre}11 own tight solve (0.278) vs legacy: slack power", "MW",
          [rsc["src_calc"][0] - rep_src["slack"]], "total load", float(net.load_P.sum()), [srcl[0]],
          evidence="[R] modified independent solve")
    tight_cmp = None
    if ws_tight is not None:
        if kind == "heat":
            ntt, stt = io.heat_case(ws_tight, exp_mass_scale=0.278 * 3.6)
        else:
            ntt, stt = io.cold_case(ws_tight, exp_mass_scale=0.278 * 3.6)
        sott = ntt.solve(tol=1e-12)
        tight_cmp = {"max_dm_th": float(np.max(np.abs(sott["m"] - stt["m"])) * TH),
                     "max_dTs": float(np.max(np.abs(sott["Ts"] - stt["Ts"]))),
                     "max_dTr": float(np.max(np.abs(sott["Tr"] - stt["Tr"])))}
        S.add(net_name, f"{pre}12 own tight solve (0.278) vs Octave legacy with tolerance 1e-9: flow", "t/h",
              (sott["m"] - stt["m"]) * TH, "", np.nan, plab, evidence="[R] cross-check")
        S.add(net_name, f"{pre}12 own tight solve (0.278) vs Octave legacy tolerance 1e-9: supply T", "K",
              sott["Ts"] - stt["Ts"], "", np.nan, nlab, evidence="[R] cross-check")
    typ = np.zeros(n, dtype=object); typ[:] = "junction"
    typ[net.load_nodes] = "load"; typ[net.src_nodes] = "source"; typ[net.slack] = "slack"
    rows = []
    lp = dict(zip(net.load_nodes.tolist(), net.load_P.tolist()))
    lc = dict(zip(net.load_nodes.tolist(), r["load_calc"].tolist()))
    for i in range(n):
        rows.append({"idx": i + 1, "label": nlab[i], "role": typ[i], "Ts": st["Ts"][i], "Tr": st["Tr"][i],
                     "q_act_kgs": r["q_act"][i], "q_req_kgs": r["q_req"][i], "cont_res_kgs": r["cont"][i],
                     "n_supply_inflows": int(r["sup_nin"][i]), "sup_res_K": r["sup_res"][i], "ret_res_K": r["ret_res"][i],
                     "load_MW": lp.get(i, np.nan), "load_calc_MW": lc.get(i, np.nan),
                     "Ts_tight_exact": sol["Ts"][i], "Tr_tight_exact": sol["Tr"][i],
                     "Ts_tight_0278": solc["Ts"][i], "Tr_tight_0278": solc["Tr"][i]})
    write_csv(out / f"{kind}_node.csv", rows)
    prow = []
    for k in range(m):
        prow.append({"idx": k + 1, "label": plab[k], "from": nlab[net.fn[k]], "to": nlab[net.tn[k]],
                     "L_m": net.L_m[k], "D_mm": net.D_mm[k], "U": net.U[k], "m_legacy_th": st["m_th"][k],
                     "phi": r["phi"][k], "T_end_supply": r["Tse"][k], "T_end_return": r["Tre"][k],
                     "loss_supply_MW": r["loss_sup"][k], "loss_return_MW": r["loss_ret"][k],
                     "loss_reported_MW": st["Q_loss_reported"][k], "dp_Pa": r["dp"][k],
                     "m_tight_exact_th": sol["m"][k] * TH, "m_tight_0278_th": solc["m"][k] * TH})
    write_csv(out / f"{kind}_pipe.csv", prow)
    info = {
        "src_nodes": srcl, "src_spec_or_reported": spec.tolist(), "src_calc_nodal": r["src_calc"].tolist(),
        "src_exact": r["src_exact"].tolist(), "slack_outlet_T": float(r["src_outlet_T"][0]),
        "load_total": float(net.load_P.sum()), "loss_supply": float(r["loss_sup"].sum()),
        "loss_return": float(r["loss_ret"].sum()), "loss_total": float(loss_true), "loss_reported": loss_rep,
        "n_loops": int(r["loop_res"].size), "reversed_pipes": [plab[k] for k in np.where(st["m"] < 0)[0]],
        "tight_exact": {"iterations": sol["iterations"], "src": rs["src_calc"].tolist(),
                        "src_exact": rs["src_exact"].tolist(), "loss": float(rs["loss_sup"].sum() + rs["loss_ret"].sum()),
                        "Ts_min": float(sol["Ts"].min()), "Tr_min": float(sol["Tr"].min()), "Tr_max": float(sol["Tr"].max())},
        "tight_0278": {"iterations": solc["iterations"], "src": rsc["src_calc"].tolist()},
        "tight_cmp_octave": tight_cmp,
        "Ts_range": [float(st["Ts"].min()), float(st["Ts"].max())],
        "Tr_range": [float(st["Tr"].min()), float(st["Tr"].max())],
    }
    return info


# --------------------------------------------------------------- coupling
def eval_coupling(ws, lbls, out, S, heat_info, cold_info):
    f = lambda k: float(np.asarray(ws[k]).ravel()[0])
    c = dict(G=f("CCHP_G"), QT=f("CCHP_QT"), E=f("CCHP_E"), QW=f("CCHP_QW"), QH=f("CCHP_QH"), QC=f("CCHP_QC"),
             H=f("CCHP_H"), C=f("CCHP_C"), eta_E=f("eta_cchp_E"), eta_Q=f("eta_Q"), eta_H=f("eta_H_CCHP"),
             COP=f("COP_C"), LHV=f("LHV_G"), eta_P2G=f("eta_P2G"))
    rows = cpl.rows_cchp(c) + cpl.range_checks(c)
    rows += cpl.rows_p2g(f("P2G_E"), f("P2G_G"), f("eta_P2G"), f("LHV_G"))
    Er = ws["E_results"]
    gen = np.asarray(Er.gen)
    bus = np.asarray(Er.bus)
    nodeG = np.asarray(ws["nodeG"]); load_G = np.asarray(ws["load_G"]); supply_G = np.asarray(ws["supply_G"])
    nodeH = np.asarray(ws["nodeH"])

    def add(name, lhs, rhs, unit, note=""):
        rows.append({"identity": name, "lhs": lhs, "rhs": rhs, "residual": lhs - rhs,
                     "rel": (lhs - rhs) / max(abs(rhs), 1e-12), "unit": unit, "note": note})
    cchp_bus = int(np.where(np.asarray(lbls.get("ebus", [])) == "N64")[0][0]) + 1 if "N64" in lbls.get("ebus", []) else 111
    g_c = gen[gen[:, 0] == cchp_bus]
    add("electric gen at CCHP bus (N64) Pg = CCHP_E", float(g_c[0, 1]), c["E"], "MW", f"bus {cchp_bus}")
    p2g_bus = int(np.asarray(ws["P2G"]).ravel()[0])
    add("electric load at P2G bus Pd = P2G_E", float(bus[bus[:, 0] == p2g_bus, 2][0]), f("P2G_E"), "MW", f"bus {p2g_bus}")
    p2g_node = int(np.asarray(ws["P2G"]).ravel()[1])
    add("gas supply at P2G node = P2G_G", float(supply_G[p2g_node - 1]), f("P2G_G"), "m3/h", f"Gnode {p2g_node}")
    gl = lbls.get("gnode", [])
    cchp_g = gl.index("N64") + 1 if "N64" in gl else 100
    add("gas load at CCHP node (N64) = CCHP_G", float(load_G[cchp_g - 1]), c["G"], "m3/h", f"Gnode {cchp_g}")
    hl = lbls.get("hnode", [])
    cchp_h = hl.index("N64") + 1 if "N64" in hl else 104
    add("heat fixed source at CCHP node (N64) = CCHP_H", float(nodeH[cchp_h - 1, 3]), c["H"], "MW", f"Hnode {cchp_h}")
    j = heat_info["src_nodes"].index(hl[cchp_h - 1]) if hl else 2
    add("heat delivered by CCHP node recomputed from flows/temps = CCHP_H", heat_info["src_calc_nodal"][j], c["H"], "MW")
    add("cooling delivered by CCHP (cold slack) recomputed from flows/temps = CCHP_C", cold_info["src_calc_nodal"][0],
        c["C"], "MW")
    add("cooling: enthalpy-exact recomputation = CCHP_C", cold_info["src_exact"][0], c["C"], "MW")
    # zero-output devices and their node mapping
    EB = np.asarray(ws["EB"]); GB = np.asarray(ws["GB"]); TS = np.asarray(ws["TS"]); EC = np.asarray(ws["EC"])
    el_ = lbls.get("ebus", []); cl = lbls.get("cnode", [])
    maprows = []
    for nm, arr, a_key, b_key in [("EB", EB, "hnode", "ebus"), ("GB", GB, "hnode", "gnode"), ("EC", EC, "cnode", "ebus")]:
        for k, rr in enumerate(arr):
            la = lbls.get(a_key, []); lb = lbls.get(b_key, [])
            na = la[int(rr[0]) - 1] if la else ""
            nb_ = lb[int(rr[1]) - 1] if lb else ""
            maprows.append({"device": f"{nm}{k + 1}", f"node_a({a_key})": int(rr[0]), "label_a": na,
                            f"node_b({b_key})": int(rr[1]), "label_b": nb_, "same_N": na == nb_,
                            "out": float(rr[2]), "in": float(rr[3])})
    for k, rr in enumerate(TS):
        la = lbls.get("hnode", [])
        maprows.append({"device": f"TS{k + 1}", "node_a(hnode)": int(rr[0]), "label_a": la[int(rr[0]) - 1] if la else "",
                        "out": float(rr[1])})
    write_csv(out / "coupling_identities.csv", rows,
              ["identity", "lhs", "rhs", "residual", "rel", "unit", "note"])
    write_csv(out / "coupling_device_map.csv", maprows,
              sorted({k for r in maprows for k in r.keys()}, key=lambda s: (s != "device", s)))
    for rr in rows:
        if rr["unit"] in ("MW", "m3/h") and not rr["identity"].startswith(("CCHP first", "range")):
            S.add("coupling", rr["identity"], rr["unit"], [rr["residual"]], "rhs", abs(rr["rhs"]) if rr["rhs"] else np.nan)
    return {"cchp": c, "device_map": maprows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ws", required=True)
    ap.add_argument("--labels", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tight-ws", default=None)
    ap.add_argument("--no-pandapower", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    ws = io.load_ws(a.ws)
    wst = io.load_ws(a.tight_ws) if a.tight_ws else None
    lbls = io.labels(a.labels) if a.labels else {}
    S = Summary()
    info = {"evaluator_version": __version__, "python": sys.version.split()[0], "numpy": np.__version__,
            "scipy": scipy.__version__, "host": platform.node(), "ws": str(a.ws), "tight_ws": a.tight_ws,
            "ws_fields_used": io.WS_FIELDS_USED}
    info["electric"] = eval_electric(ws, lbls, out, S, do_pp=not a.no_pandapower)
    info["gas"] = eval_gas(ws, lbls, out, S, wst)
    info["heat"] = eval_thermal("heat", ws, lbls, out, S, wst)
    info["cold"] = eval_thermal("cold", ws, lbls, out, S, wst)
    info["coupling"] = eval_coupling(ws, lbls, out, S, info["heat"], info["cold"])
    # stopping-rule record
    f = lambda w, k: float(np.asarray(w[k]).ravel()[0])
    stop = []
    for k in ["Iter_C", "Iter_H", "Iter_G", "MAX_mERROR_C", "MAX_mERROR_H", "I_ERROR_G", "Tol_ERROR_C", "Tol_ERROR_H",
              "Tol_ERROR_G", "HS1_H", "CCHP_C", "CCHP_E", "CCHP_G", "GS1_G", "DS_P_E", "DS_Q_E", "P2G_G"]:
        row = {"quantity": k, "R1": f(ws, k)}
        if wst is not None:
            row["R1_tight_octave"] = f(wst, k)
            row["tight_minus_R1"] = f(wst, k) - f(ws, k)
        stop.append(row)
    if wst is not None:
        for k in ["m_pipeH", "Ts_H", "Tr_H", "m_pipeC", "Ts_C", "Tr_C", "f_pipeG", "Pnode_G", "Vbus_E", "Abus_E"]:
            d = np.asarray(wst[k], float) - np.asarray(ws[k], float)
            stop.append({"quantity": f"max|d {k}|", "R1": np.nan, "R1_tight_octave": np.nan,
                         "tight_minus_R1": float(np.max(np.abs(d)))})
    write_csv(out / "stopping_rule_R1_vs_tight.csv", stop)
    # global balances per carrier
    e = info["electric"]; g = info["gas"]; h = info["heat"]; cdi = info["cold"]
    gb = [
        {"carrier": "electric P", "sources": e["Pg_total"], "loads": e["Pd_total"], "losses": e["loss_P_own"],
         "residual": e["Pg_total"] - e["Pd_total"] - e["loss_P_own"], "unit": "MW"},
        {"carrier": "electric Q", "sources": e["Qg_total"], "loads": e["Qd_total"], "losses": e["loss_Q_own"],
         "residual": e["Qg_total"] - e["Qd_total"] - e["loss_Q_own"], "unit": "Mvar"},
        {"carrier": "gas", "sources": g["GS1_reported"] + g["supply_fixed_total"], "loads": g["total_load"], "losses": 0.0,
         "residual": g["GS1_reported"] + g["supply_fixed_total"] - g["total_load"], "unit": "m3/h"},
        {"carrier": "heat (enthalpy-exact HS1)", "sources": float(np.sum(h["src_exact"])), "loads": h["load_total"],
         "losses": h["loss_total"], "residual": float(np.sum(h["src_exact"])) - h["load_total"] - h["loss_total"], "unit": "MW"},
        {"carrier": "heat (reported HS1 + set HS2/CCHP)", "sources": float(np.sum(h["src_spec_or_reported"])),
         "loads": h["load_total"], "losses": h["loss_total"],
         "residual": float(np.sum(h["src_spec_or_reported"])) - h["load_total"] - h["loss_total"], "unit": "MW"},
        {"carrier": "cold (reported CCHP_C)", "sources": float(cdi["src_spec_or_reported"][0]), "loads": cdi["load_total"],
         "losses": cdi["loss_total"], "residual": float(cdi["src_spec_or_reported"][0]) - cdi["load_total"] - cdi["loss_total"],
         "unit": "MW"},
    ]
    write_csv(out / "global_balance.csv", gb)
    write_csv(out / "residual_summary.csv", S.rows)
    info["wall_s"] = time.time() - t0

    def conv(o):
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
        if isinstance(o, (np.bool_,)):
            return bool(o)
        return str(o)
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as fh:      # UTF-8 + LF on every platform
        fh.write(json.dumps(info, indent=1, default=conv, ensure_ascii=False))
    print(f"wrote {out} in {info['wall_s']:.1f}s; {len(S.rows)} summary rows")


if __name__ == "__main__":
    main()
