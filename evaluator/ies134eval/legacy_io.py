"""Read a legacy IES-134 workspace (.mat saved by run_legacy_demo.m).

Only *inputs as used by the run* (network tables, loads, set points,
scalar constants) and the *reported state* are extracted.  Every field
taken from the workspace is listed in WS_FIELDS_USED so the report can show
exactly what the evaluator trusts.  Units of the workspace (documented in
evaluator_independence_log.md):
  electric  MATPOWER case format v2, baseMVA = 100, V in p.u., angles in deg
  gas       f in m3/h, P in kPa, L in m, D in mm
  heat/cold m in t/h, T in deg C (absolute after the run's final conversion),
            L in m, D in mm, U in W/(m2 K), loads in MW
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import scipy.io as sio

from .gas import GasNet
from .thermal import ThermalNet

WS_FIELDS_USED = {
    "electric": ["E_data.{baseMVA,bus,gen,branch}", "E_results.{bus,gen,branch,success,iterations}"],
    "gas": ["nodeG", "pipeG", "load_G", "supply_G", "P_GS", "rouG", "uG", "K_G", "TG", "T0",
            "Pnode_G", "f_pipeG", "GS1_G"],
    "heat": ["nodeH", "pipeH", "type_H", "load_H", "supply_H", "dis_power_H", "cp", "rou_H", "Ta_H",
             "K_H", "alpha_H", "m_pipeH", "Ts_H", "Tr_H", "HS1_H", "HS2_H", "CCHP_H"],
    "cold": ["nodeC", "pipeC", "type_C", "load_C", "supply_C", "rou_C", "Ta_C", "K_C", "alpha_C",
             "m_pipeC", "Ts_C", "Tr_C", "CCHP_C"],
    "coupling": ["CCHP_E", "CCHP_H", "CCHP_C", "CCHP_G", "CCHP_QT", "CCHP_QW", "CCHP_QH", "CCHP_QC",
                 "COP_C", "eta_H_CCHP", "eta_Q", "eta_cchp_E", "LHV_G", "P2G", "P2G_E", "P2G_G",
                 "eta_P2G", "EB", "GB", "TS", "EC"],
    "stopping": ["Iter_C", "Iter_H", "Iter_G", "MAX_mERROR_C", "MAX_mERROR_H", "I_ERROR_G",
                 "Tol_ERROR_C", "Tol_ERROR_H", "Tol_ERROR_G"],
}

TH_TO_KGS = 1.0 / 3.6


def load_ws(path) -> dict:
    d = sio.loadmat(str(path), squeeze_me=True, struct_as_record=False)
    return {k: v for k, v in d.items() if not k.startswith("__")}


def _f(ws, k):
    return float(np.asarray(ws[k]).ravel()[0])


def parse_label_block(mfile, name) -> list:
    """Parse a MATLAB string-array block `name = [ "N1" "N2" ... ];` from a *_text.m file."""
    txt = Path(mfile).read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"{re.escape(name)}\s*=\s*\[(.*?)\]", txt, flags=re.S)
    if not m:
        return []
    return re.findall(r'"([^"]*)"', m.group(1))


def labels(demo_dir) -> dict:
    demo_dir = Path(demo_dir)
    out = {}
    try:
        out["ebus"] = parse_label_block(demo_dir / "e_text.m", "Ebus_num_text")
        out["ebranch"] = parse_label_block(demo_dir / "e_text.m", "Ebranch_num_text")
        out["gnode"] = parse_label_block(demo_dir / "g_text.m", "Gnode_text")
        out["gpipe"] = parse_label_block(demo_dir / "g_text.m", "gpipe_tex")
        out["hnode"] = parse_label_block(demo_dir / "h_text.m", "Hnode_text")
        out["hpipe"] = parse_label_block(demo_dir / "h_text.m", "Hpipe_text")
        out["cnode"] = parse_label_block(demo_dir / "c_text.m", "Cnode_text")
        out["cpipe"] = parse_label_block(demo_dir / "c_text.m", "Cpipe_text")
    except FileNotFoundError:
        pass
    return out


# ------------------------------------------------------------------ electric
def electric_case(ws):
    Ed = ws["E_data"]
    Er = ws["E_results"]
    case = {
        "baseMVA": float(Ed.baseMVA),
        "bus": np.array(Er.bus[:, :13], float),       # inputs identical to E_data (checked in report)
        "gen_in": np.array(Ed.gen[:, :21], float),
        "branch": np.array(Ed.branch[:, :13], float),
    }
    state = {
        "Vm": np.array(Er.bus[:, 7], float),
        "Va": np.array(Er.bus[:, 8], float),
        "gen": np.array(Er.gen[:, :21], float),       # with solved slack P and PV Q
        "branch_flows": np.array(Er.branch[:, 13:17], float),
        "success": float(Er.success), "iterations": float(Er.iterations),
        "Ed_bus": np.array(Ed.bus[:, :13], float),
        "Ed_branch": np.array(Ed.branch[:, :13], float),
    }
    return case, state


# ----------------------------------------------------------------------- gas
def gas_case(ws, visc_kind="legacy_rho_over_nu", friction="altshul"):
    pipe = np.asarray(ws["pipeG"], float)
    node = np.asarray(ws["nodeG"], float)
    net = GasNet(
        n=node.shape[0], fn=pipe[:, 1].astype(int) - 1, tn=pipe[:, 2].astype(int) - 1,
        L_m=pipe[:, 3].copy(), D_mm=pipe[:, 4].copy(), rho=_f(ws, "rouG"), visc=_f(ws, "uG"),
        visc_kind=visc_kind, rough_mm=_f(ws, "K_G"), T=_f(ws, "TG"), T0=_f(ws, "T0"),
        friction=friction,
    )
    load = np.asarray(ws["load_G"], float).copy()
    supply = np.asarray(ws["supply_G"], float).copy()
    slack = 0
    reported_slack_supply = supply[slack]
    supply[slack] = 0.0   # unknown, solved by balance
    state = {"P": np.asarray(ws["Pnode_G"], float), "f": np.asarray(ws["f_pipeG"], float),
             "GS1": _f(ws, "GS1_G"), "reported_slack_supply": reported_slack_supply}
    return net, load, supply, slack, _f(ws, "P_GS"), state


# ---------------------------------------------------------------- heat/cold
def heat_case(ws, Ts_set=120.0, To=70.0, exp_mass_scale=1.0):
    """Ts_set/To: design supply / load-outlet temperatures (system paper sec. 2.1.3,
    PDF p.5: 120/70 deg C).  They equal the run's boundary values."""
    pipe = np.asarray(ws["pipeH"], float)
    node = np.asarray(ws["nodeH"], float)
    typ = node[:, 1].astype(int)
    n = node.shape[0]
    slack = int(np.where(typ == 1)[0][0])
    src = np.where(typ == 2)[0]
    loads = np.where(typ == 4)[0]
    load_H = np.asarray(ws["load_H"], float)
    supply_H_in = node[:, 3]                       # fixed source powers as given (nodeH col 4)
    dis = np.asarray(ws["dis_power_H"], float)     # EB/TS/GB local supply (zero in R1)
    load_P = (load_H - dis)[loads]
    net = ThermalNet(
        n=n, fn=pipe[:, 1].astype(int) - 1, tn=pipe[:, 2].astype(int) - 1, L_m=pipe[:, 3].copy(),
        D_mm=pipe[:, 4].copy(), U=pipe[:, 5].copy(), slack=slack, src_nodes=src,
        src_P=supply_H_in[src].copy(), Ts_src={int(i): Ts_set for i in np.r_[slack, src]},
        load_nodes=loads, load_P=load_P, To=To, cp=_f(ws, "cp"), rho=_f(ws, "rou_H"),
        Ta=_f(ws, "Ta_H"), rough_mm=_f(ws, "K_H"), alpha_local=_f(ws, "alpha_H"), mode="heat",
        exp_mass_scale=exp_mass_scale,
    )
    state = {"m": np.asarray(ws["m_pipeH"], float) * TH_TO_KGS,
             "m_th": np.asarray(ws["m_pipeH"], float),
             "Ts": np.asarray(ws["Ts_H"], float), "Tr": np.asarray(ws["Tr_H"], float),
             "HS1": _f(ws, "HS1_H"), "HS2": _f(ws, "HS2_H"), "CCHP_H": _f(ws, "CCHP_H"),
             "Q_loss_reported": np.asarray(ws["Q_loss_H"], float)}
    return net, state


def cold_case(ws, Ts_set=7.0, To=12.0, exp_mass_scale=1.0):
    """Ts_set/To: cooling supply / return design temperatures (system paper
    sec. 2.1.4, PDF p.5: 7/12 deg C)."""
    pipe = np.asarray(ws["pipeC"], float)
    node = np.asarray(ws["nodeC"], float)
    typ = node[:, 1].astype(int)
    n = node.shape[0]
    slack = int(np.where(typ == 1)[0][0])
    src = np.where(typ == 2)[0]
    loads = np.where(typ == 4)[0]
    load_C = np.asarray(ws["load_C"], float)
    sup = np.asarray(ws["supply_C"], float).copy()
    sup[slack] = 0.0                              # slack output is solved
    load_P = (load_C - sup)[loads]                # EC local supply (zero in R1)
    net = ThermalNet(
        n=n, fn=pipe[:, 1].astype(int) - 1, tn=pipe[:, 2].astype(int) - 1, L_m=pipe[:, 3].copy(),
        D_mm=pipe[:, 4].copy(), U=pipe[:, 5].copy(), slack=slack, src_nodes=src.astype(int),
        src_P=np.zeros(len(src)), Ts_src={int(i): Ts_set for i in np.r_[slack, src]},
        load_nodes=loads, load_P=load_P, To=To, cp=_f(ws, "cp"), rho=_f(ws, "rou_C"),
        Ta=_f(ws, "Ta_C"), rough_mm=_f(ws, "K_C"), alpha_local=_f(ws, "alpha_C"), mode="cool",
        exp_mass_scale=exp_mass_scale,
    )
    state = {"m": np.asarray(ws["m_pipeC"], float) * TH_TO_KGS,
             "m_th": np.asarray(ws["m_pipeC"], float),
             "Ts": np.asarray(ws["Ts_C"], float), "Tr": np.asarray(ws["Tr_C"], float),
             "CCHP_C": _f(ws, "CCHP_C"), "Q_loss_reported": np.asarray(ws["Q_loss_C"], float)}
    return net, state
