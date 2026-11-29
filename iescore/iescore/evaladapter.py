"""Adapter to the independent residual evaluator (``evaluator/ies134eval``) and the T2 gates.

``to_legacy_workspace`` lays an iescore result out as the legacy MAIN.m workspace (the fields listed in
``ies134eval.legacy_io.WS_FIELDS_USED`` plus the stopping-record scalars), so the unmodified evaluator can
score it: ``write_workspace`` saves it as a v5 .mat file and ``run_evaluator`` calls
``ies134eval.run_eval.main``.  ``evaluate_t2`` does both and applies the T2 gates.

Gates.  The single source of thresholds and conventions is ``cases/gates_v1.yaml`` (found next to the
package in the repository, or via an explicit path, or ``$AI4R_GATES_FILE`` -- the name scan/ref_classify.py
uses; ``$AI4R_GATES`` is a deprecated alias).  Only if that file (or PyYAML) is not available is the embedded
mirror ``T2_GATES_FALLBACK`` used, and the result says so (``gates_source``, ``gates_fallback``).  Which gate applies to which model is not decided here; it follows from the gates file
(gates_v1 >= 1.1.0, ``convention_rules``):

  state conventions   ``profile_conventions['iescore/<profile>']`` gives {model, hs1}; a modified profile is
                      matched against ``model_conventions`` (t/h -> kg/s factor, Reynolds convention, pressure
                      basis; Altshul friction), else its model convention is 'mixed'.  iescore writes the
                      nodal slack power into the workspace (HS1_H), so hs1 = 'nodal'.
  model_convention    a gate applies only to states of that model convention ('any' / absent: all).
  row_convention      {dimension, native, tags, if_missing[, networks]}: a row is in convention c if its text
                      contains tags[c], else in ``native``; only rows in the state's convention are gated.
  load_floor_MW       kind rel_load: value = max_abs / max(total load, floor).
  missing keys        ``convention_defaults`` of the file (fallback: any / no row convention / floor 0).

Rows in the state's own convention.  The evaluator's physics rows use its default model (exact 1/3.6 for the
global balances H8/C8; legacy Re = rho v d / nu with the slack pressure used directly for G3).
``convention_rows`` recomputes those checks with the evaluator's own library (``ies134eval.legacy_io`` /
``gas`` / ``thermal``; scan/ref_gate.py A-BAL and A-GAS) in the state's model convention, using the
evaluator settings of ``model_conventions`` and the row tags of the gates' ``row_convention``.  The
evaluator itself is never modified and stays a separate code base (independence boundary of the project).

Gate engine.  ``cases/validate_cases.py`` exposes the shared reading (``apply_t2_gates``).  It is loaded only
from the repository's OWN ``cases/`` directory (the checkout this iescore package sits in, or for an installed
copy the checkout named by ``$AI4R_REPO``, both validated by ``pathutil.repo_root``), never from the directory of
a gates file given by path or environment and never from a guess relative to site-packages, so pointing
``--gates`` elsewhere cannot run code from there; another engine file needs an explicit ``shared_engine_path`` (API opt-in).  If it is absent or
fails to import, the built-in ``_apply_t2_builtin`` implements the same rules and the result records why
(``gate_engine``, ``gate_engine_note``).  ``$IESCORE_GATE_ENGINE=builtin|shared`` forces one of them.
On top of either, an applicable non-info gate that matched no row at all is NOT_EVALUATED (never a vacuous
pass) and the status is then 'not_evaluable'.
"""
from __future__ import annotations

import csv
import importlib
import importlib.util
import math
import os
import re
import sys
from pathlib import Path
from typing import Optional

import numpy as np

from .electric import BR_STATUS, PG
from .pathutil import public_path, repo_path

# Embedded mirror of the T2 gates of cases/gates_v1.yaml (1.1.0), used ONLY when the YAML file or PyYAML is
# unavailable.  Tuples: id, network, applies_to, kind, threshold, extra fields.
_RC_GAS = {"dimension": "model", "native": "legacy_0278", "tags": {"exact": "corrected law"}, "if_missing": "not_evaluable"}
_RC_BAL = {"dimension": "model", "native": "exact", "tags": {"legacy_0278": "legacy 0.278 convention"}, "if_missing": "native"}
_RC_SRC = {"dimension": "hs1", "networks": ["heat"], "native": "nodal", "tags": {"enthalpy_exact": "enthalpy-exact (slack)"},
           "if_missing": "not_evaluable"}
T2_GATES_FALLBACK = [
    ("T2-E-NODAL", "electric", [r"^E1 ", r"^E2 "], "abs", 1e-6, {}),
    ("T2-E-BRANCH", "electric", [r"^E3 "], "abs", 1e-6, {}),
    ("T2-E-GLOBAL", "electric", [r"^E6 "], "abs", 1e-6, {}),
    ("T2-E-XSOLVER", "electric", [r"^E4 ", r"^E5 "], "info", None, {}),
    ("T2-G-BAL", "gas", [r"^G1 ", r"^G2 "], "abs", 1e-2, {}),
    ("T2-G-LAW-DP", "gas", [r"^G3 pipe law residual as equivalent pressure-drop error"], "abs", 1e-4, {"row_convention": _RC_GAS}),
    ("T2-G-LAW-REL", "gas", [r"^G3 pipe law residual relative to own pipe drop"], "abs", 1e-5, {"row_convention": _RC_GAS}),
    ("T2-G-INFO", "gas", [r"^G3 pipe law P_f", r"^G3b ", r"^G4 ", r"^G5 ", r"^G6 ", r"^G7 ", r"^G8 "], "info", None, {}),
    ("T2-HC-CONT", "heat|cold", [r"^H1 ", r"^H1c ", r"^C1 ", r"^C1c "], "abs", 1e-2, {}),
    ("T2-H-LOOP", "heat", [r"^H2 "], "rel", 1e-6, {}),
    ("T2-HC-TEMP-LEGACY", "heat|cold", [r"^H3c ", r"^H4c ", r"^H5c ", r"^C3c ", r"^C4c ", r"^C5c "], "abs", 1e-3,
     {"convention": "legacy_0.278", "model_convention": "legacy_0278"}),
    ("T2-HC-TEMP-EXACT", "heat|cold", [r"^H3 ", r"^H4 ", r"^H5 ", r"^C3 ", r"^C4 ", r"^C5 "], "abs", 1e-2,
     {"convention": "exact_1_over_3.6", "model_convention": "exact"}),
    ("T2-HC-LOADNODE-T", "heat|cold", [r"^H5b ", r"^C5b "], "abs", 1e-6, {}),
    ("T2-HC-LOAD", "heat|cold", [r"^H6 ", r"^C6 "], "abs", 1e-3, {}),
    ("T2-HC-SRC", "heat|cold", [r"^H7 ", r"^C7 "], "abs", 1e-3, {"row_convention": _RC_SRC}),
    ("T2-HC-GLOBAL", "heat|cold", [r"^H8 ", r"^C8 "], "rel_load", 1e-3, {"load_floor_MW": 1.0, "row_convention": _RC_BAL}),
    ("T2-HC-KNOWN-DEFECT", "heat|cold", [r"^H7b ", r"^C7b ", r"^H8b ", r"^C8b ", r"^H9 ", r"^C9 "], "info", None, {}),
    ("T2-HC-INFO", "heat|cold", [r"^H10 ", r"^H11 ", r"^H12 ", r"^C10 ", r"^C11 ", r"^C12 "], "info", None, {}),
    ("T2-CPL-FLOW", "coupling", [r"recomputed from flows", r"enthalpy-exact recomputation"], "abs", 1e-3, {}),
    ("T2-CPL-ALG", "coupling", [r"."], "rel", 1e-9, {}),
]
FALLBACK_VERSION = "1.1.0 (embedded mirror)"
FALLBACK_DEFAULTS = {"model_convention": "any", "row_convention": None, "load_floor_MW": 0.0}
# model convention definitions used when the gates file has no model_conventions block (gates_v1 1.1.0 values)
FALLBACK_MODEL_CONVENTIONS = {
    "legacy_0278": {"mass_flow_kg_s_per_t_h": 0.278,
                    "gas_law": {"pressure_in_law": "gauge_as_absolute", "p_offset_kPa": 0.0, "evaluator": {"visc_kind": "legacy"}}},
    "exact": {"mass_flow_kg_s_per_t_h": 1.0 / 3.6,
              "gas_law": {"pressure_in_law": "absolute", "p_offset_kPa": 101.325, "evaluator": {"visc_kind": "kinematic"}}},
}
_VISC = {"legacy": "legacy_rho_over_nu", "legacy_rho_over_nu": "legacy_rho_over_nu", "kinematic": "kinematic"}


# ----------------------------------------------------------------------------------- gates file
GATES_ENV = ("AI4R_GATES_FILE", "AI4R_GATES")       # shared name first (scan/ref_classify.py); old alias second


def _repo_cases_dir() -> Optional[Path]:
    """cases/ of the AI4R-IES134 checkout (pathutil.repo_root: this package's own checkout, else $AI4R_REPO); None
    for an installed copy, never a guess relative to site-packages."""
    return repo_path("cases")


def find_gates_file(path=None) -> Optional[Path]:
    """Explicit path, else $AI4R_GATES_FILE (alias $AI4R_GATES), else <repo>/cases/gates_v1.yaml (None if absent)."""
    for c in (path,) + tuple(os.environ.get(v) for v in GATES_ENV):
        if c:
            if not Path(c).exists():
                raise FileNotFoundError(f"gates file {c} not found")
            return Path(c)
    d = _repo_cases_dir()
    c = d / "gates_v1.yaml" if d is not None else None
    return c if c is not None and c.exists() else None


def load_gates(path=None) -> dict:
    """The gates document (gates_v1.yaml as a dict) with '_source'; the embedded mirror if unavailable."""
    p = find_gates_file(path)
    reason = "cases/gates_v1.yaml not found"
    if p is not None:
        try:
            import yaml
        except ImportError:
            yaml = None
            reason = "PyYAML not installed"
        if yaml is not None:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
            doc["_source"], doc["_fallback"] = public_path(p), False
            doc["_source_abs"] = str(p.resolve())   # in memory only (results record the public path)
            return doc
    gates = [dict(id=i, tier="T2", network=n, applies_to=a, kind=k, threshold=t, **x) for i, n, a, k, t, x in T2_GATES_FALLBACK]
    return {"gates_version": FALLBACK_VERSION, "gates": gates, "convention_defaults": dict(FALLBACK_DEFAULTS),
            "model_conventions": FALLBACK_MODEL_CONVENTIONS, "_source": "embedded", "_fallback": True,
            "_fallback_reason": reason}


def _defaults(doc: dict) -> dict:
    return {**FALLBACK_DEFAULTS, **(doc.get("convention_defaults") or {})}


def t2_list(doc: dict) -> list:
    return [g for g in doc.get("gates", []) if g.get("tier") == "T2"]


def gate_by_id(doc: dict, gid: str) -> Optional[dict]:
    return next((g for g in t2_list(doc) if g.get("id") == gid), None)


def row_tag(doc: dict, gid: str, convention: str, default: str) -> str:
    """Text tag that marks a row of gate ``gid`` as being in ``convention`` (its row_convention.tags)."""
    g = gate_by_id(doc, gid) or {}
    rc = g.get("row_convention") or {}
    return (rc.get("tags") or {}).get(convention) or default


# ----------------------------------------------------------------------------------- conventions
def _model_of_profile(prof, doc: dict) -> str:
    """Model convention whose definition matches the profile: t/h -> kg/s factor, Reynolds convention, pressure
    basis and offset (Altshul friction); 'mixed' if none matches."""
    defs = doc.get("model_conventions") or FALLBACK_MODEL_CONVENTIONS
    for name, d in defs.items():
        f = float(d.get("mass_flow_kg_s_per_t_h", np.nan))
        gl = d.get("gas_law") or {}
        visc = _VISC.get(str((gl.get("evaluator") or {}).get("visc_kind", "")), "")
        want_re = "kinematic" if visc == "kinematic" else "legacy"
        ok = (abs(prof.thermal_mass_factor - 3.6 * f) < 1e-12 and prof.gas_re == want_re
              and prof.gas_pressure == gl.get("pressure_in_law")
              and abs((prof.P_atm if prof.gas_pressure == "absolute" else 0.0) - float(gl.get("p_offset_kPa", 0.0))) < 1e-9
              and prof.gas_friction == "altshul")
        if ok:
            return name
    return "mixed"


def state_conventions(profile, doc: Optional[dict] = None) -> dict:
    """{engine_profile, model, hs1, source} of a state solved with ``profile`` (Profile or name)."""
    from .profiles import PROFILES, get_profile
    prof = get_profile(profile)
    doc = doc if doc is not None else load_gates()
    ep = f"iescore/{prof.name}"
    table = doc.get("profile_conventions") or {}
    standard = PROFILES.get(prof.name) == prof
    if standard and ep in table:
        conv = {"model": table[ep].get("model", "mixed"), "hs1": table[ep].get("hs1", "nodal"),
                "source": "gates_v1.profile_conventions"}
    else:
        conv = {"model": _model_of_profile(prof, doc), "hs1": "nodal",
                "source": "matched against model_conventions" + ("" if standard else " (modified profile)")}
    conv["engine_profile"] = ep if standard else f"{ep} (modified)"
    return conv


def _matdict(**kw):
    return {k: v for k, v in kw.items()}


def legacy_workspace_problems(heat_net=None, cold_net=None) -> list:
    """Why a heat/cold network cannot go into the legacy workspace (empty list: it can).  The workspace carries
    only the Demo model (0.11 (k/D)^0.25 law with one rough_mm and alpha, slack at Ts_set); an opt-in friction
    law, slack_mode or per-pipe roughness would be scored by the evaluator with a different law.  The model fields
    are case data (the profile does not change them), so the case networks can be checked before solving."""
    out = []
    for key, net in (("heat", heat_net), ("cold", cold_net)):
        if net is not None and (net.friction != "shifrinson" or net.slack_mode != "pin" or np.ndim(net.rough_mm) != 0):
            out.append(f"the legacy workspace holds only the Demo model; the {key} network uses friction="
                       f"{net.friction!r}, slack_mode={net.slack_mode!r}"
                       + (", per-pipe rough_mm" if np.ndim(net.rough_mm) != 0 else ""))
    return out


def to_legacy_workspace(res, reduce_pruned: bool = True) -> dict:
    """Return a dict with the legacy workspace layout (MAIN.m variable names and units).

    With ``reduce_pruned`` the heat/cold nodes and pipes removed by MH1 (exactly zero flow, undefined
    temperature) are left out and the remaining ones renumbered, so the evaluator scores the active network;
    ``write_label_files`` writes the matching global labels.

    The workspace carries the model of the legacy Demo (rough_mm and alpha of the 0.11 (k/D)^0.25 law, slack at
    Ts_set), which the evaluator re-derives; a heat/cold network with an opt-in friction law or slack_mode
    (iescore.thermal.ThermalNet.friction / slack_mode) cannot be written: ValueError, never a workspace the
    evaluator would score with a different law."""
    case, dev = res.case, res.case.devices
    probs = legacy_workspace_problems(res.heat_net, res.cold_net)
    if probs:
        raise ValueError(probs[0])
    ws = {}
    # electric -------------------------------------------------------------------------------
    enet, er = res.electric_net, res.electric
    on = enet.branch[:, BR_STATUS] > 0            # the evaluator expects in-service branches only
    gen_in = np.zeros((enet.gen.shape[0], 21)); gen_in[:, :enet.gen.shape[1]] = enet.gen[:, :21]
    gen_out = gen_in.copy(); gen_out[:, :er.gen.shape[1]] = er.gen[:, :21]
    bus_out = enet.bus[:, :13].copy(); bus_out[:, 7] = er.Vm; bus_out[:, 8] = er.Va_deg
    ws["E_data"] = _matdict(baseMVA=float(enet.baseMVA), bus=enet.bus[:, :13].copy(), gen=gen_in,
                            branch=enet.branch[on, :13].copy())
    ws["E_results"] = _matdict(baseMVA=float(enet.baseMVA), bus=bus_out, gen=gen_out, branch=er.branch[on, :17].copy(),
                               success=1.0 if er.converged else 0.0, iterations=float(er.iterations))
    ws["Vbus_E"] = er.Vm.copy(); ws["Abus_E"] = er.Va_deg.copy()
    ws["DS_P_E"] = float(er.gen[0, PG]); ws["DS_Q_E"] = float(er.gen[0, 2])
    # gas ---------------------------------------------------------------------------------------
    gn, gr = res.gas_net, res.gas
    gb_load = np.zeros(gn.n)
    for d in dev.gb:
        gb_load[d.gas_node] += d.G_m3h
    nodeG = np.c_[np.arange(1, gn.n + 1), gn.load - gb_load, gn.supply]
    supply_G = gn.supply.copy(); supply_G[gn.slack] = gr.slack_supply
    ws.update(nodeG=nodeG, pipeG=np.c_[np.arange(1, gn.m + 1), gn.fn + 1, gn.tn + 1, gn.L_m, gn.D_mm],
              load_G=gn.load.copy(), supply_G=supply_G, P_GS=float(gn.P_slack), rouG=float(gn.rho), uG=float(gn.nu),
              K_G=float(gn.rough_mm), TG=float(gn.T), T0=float(gn.T0), Pnode_G=gr.P_gauge.copy(), f_pipeG=gr.f.copy(),
              GS1_G=float(gr.slack_supply), lambda_G=gr.lam.copy(), S_G=gr.K.copy(), Iter_G=float(gr.iterations),
              I_ERROR_G=float(gr.max_balance), Tol_ERROR_G=float(res.case.meta.get("tol_gas", 1e-9)))
    # heat / cold (MH1-pruned nodes and pipes are dropped and the rest renumbered when reduce_pruned) ----
    from .results import legacy_cold_loss_formula, legacy_heat_loss_formula
    renum = {}
    for key, net, r in (("H", res.heat_net, res.heat), ("C", res.cold_net, res.cold)):
        base = case.heat if key == "H" else case.cold
        n = net.n
        kn = r.node_active.copy() if reduce_pruned else np.ones(n, bool)
        kp = r.pipe_active.copy() if reduce_pruned else np.ones(net.m, bool)
        new = -np.ones(n, dtype=int)
        new[kn] = np.arange(int(kn.sum()))
        renum[key] = new
        dis = np.zeros(n)
        cchp_sup = np.zeros(n)
        ec = np.zeros(n)
        if key == "H":
            for d in list(dev.eb) + list(dev.ts) + list(dev.gb):
                dis[d.heat_node] += d.H_MW
            for u in dev.cchp:
                if u.heat_node is not None:
                    cchp_sup[u.heat_node] += u.heat_MW
        else:
            for d in dev.ec:
                ec[d.cold_node] += d.C_MW
        phi0 = base.phi.copy(); phi0[base.slack] = 0.0
        load = np.maximum(phi0, 0.0)
        supply = np.maximum(-phi0, 0.0) + cchp_sup
        typ = np.where(supply > 0, 2, np.where(load > 0, 4, 3)).astype(float)
        typ[net.slack] = 1
        nk = int(kn.sum())
        pipe = np.c_[np.arange(1, int(kp.sum()) + 1), new[net.fn[kp]] + 1, new[net.tn[kp]] + 1, net.L_m[kp], net.D_mm[kp],
                     net.U[kp]]
        if key == "H":
            node = np.c_[np.arange(1, nk + 1), typ[kn], load[kn], supply[kn], dis[kn]]
            sup_H = supply.copy(); sup_H[net.slack] = r.slack_nodal
            hs2 = [i for i in range(n) if typ[i] == 2 and cchp_sup[i] == 0 and kn[i]]
            ws.update(nodeH=node, type_H=typ[kn], load_H=load[kn], supply_H=sup_H[kn], dis_power_H=dis[kn],
                      cp=float(net.cp), rou_H=float(net.rho), Ta_H=float(net.Ta), K_H=float(net.rough_mm),
                      alpha_H=float(net.alpha), m_pipeH=r.m_th[kp].copy(), Ts_H=r.Ts[kn].copy(), Tr_H=r.Tr[kn].copy(),
                      HS1_H=float(r.slack_nodal), HS2_H=float(supply[hs2[0]]) if hs2 else 0.0,
                      CCHP_H=float(dev.cchp[0].heat_MW) if dev.cchp else 0.0, pipeH=pipe,
                      Iter_H=float(r.outer_iterations), MAX_mERROR_H=0.0, Tol_ERROR_H=0.0,
                      Q_loss_H=legacy_heat_loss_formula(r.Ts, r.m_th, net.fn, net.tn, net.cp)[kp])
        else:
            node = np.c_[np.arange(1, nk + 1), typ[kn], load[kn], ec[kn]]
            sup_C = ec.copy(); sup_C[net.slack] = r.slack_exact
            ws.update(nodeC=node, type_C=typ[kn], load_C=load[kn], supply_C=sup_C[kn], rou_C=float(net.rho),
                      Ta_C=float(net.Ta), K_C=float(net.rough_mm), alpha_C=float(net.alpha), m_pipeC=r.m_th[kp].copy(),
                      Ts_C=r.Ts[kn].copy(), Tr_C=r.Tr[kn].copy(), CCHP_C=float(r.slack_exact), pipeC=pipe,
                      Iter_C=float(r.outer_iterations), MAX_mERROR_C=0.0, Tol_ERROR_C=0.0,
                      Q_loss_C=legacy_cold_loss_formula(r.Ts, r.Tr, r.m_th, net.fn, net.tn, net.cp)[kp])
        if not (kn.all() and kp.all()):
            ws[f"iescore_mh1_reduced_{key}"] = {"pruned_nodes": (np.where(~kn)[0] + 1).astype(float),
                                               "pruned_pipes": (np.where(~kp)[0] + 1).astype(float)}
    # coupling -----------------------------------------------------------------------------------
    if dev.cchp:
        u, c = dev.cchp[0], res.coupling["cchp"][0]
        ws.update(CCHP_E=c["E"], CCHP_G=c["G"], CCHP_QT=c["QT"], CCHP_QW=c["QW"], CCHP_QH=c["QH"], CCHP_QC=c["QC"],
                  COP_C=u.COP, eta_H_CCHP=u.eta_H, eta_Q=u.eta_Q, eta_cchp_E=u.eta_E, LHV_G=u.LHV)
    if dev.p2g:
        p, o = dev.p2g[0], res.coupling["p2g"][0]
        ws.update(P2G=np.array([[p.bus, p.gas_node + 1, p.P_MW]], float), P2G_E=float(p.P_MW), P2G_G=float(o["G_m3h"]),
                  eta_P2G=float(p.eta))
    # device tables (only the evaluator's informational device map reads them); a device on an MH1-pruned
    # node is listed at the slack node (id 1) with zero output so every table keeps its row count
    H, C = renum["H"], renum["C"]

    def hn(i):
        return (H[i] + 1, True) if H[i] >= 0 else (1, False)

    def cn(i):
        return (C[i] + 1, True) if C[i] >= 0 else (1, False)

    ws["EB"] = np.array([[hn(d.heat_node)[0], d.bus, d.H_MW * hn(d.heat_node)[1], d.E_MW] for d in dev.eb], float).reshape(-1, 4)
    ws["GB"] = np.array([[hn(d.heat_node)[0], d.gas_node + 1, d.H_MW * hn(d.heat_node)[1], d.G_m3h] for d in dev.gb],
                        float).reshape(-1, 4)
    ws["TS"] = np.array([[hn(d.heat_node)[0], d.H_MW * hn(d.heat_node)[1]] for d in dev.ts], float).reshape(-1, 2)
    ws["EC"] = np.array([[cn(d.cold_node)[0], d.bus, d.C_MW * cn(d.cold_node)[1], d.E_MW] for d in dev.ec], float).reshape(-1, 4)
    ws["iescore_profile"] = res.profile.name
    return ws


def write_workspace(res, path, reduce_pruned: bool = True) -> Path:
    import scipy.io as sio
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sio.savemat(str(path), to_legacy_workspace(res, reduce_pruned), do_compression=True, oned_as="column")
    return path


def write_label_files(res, out_dir, reduce_pruned: bool = True) -> Path:
    """Write e_text.m / g_text.m / h_text.m / c_text.m label blocks for the workspace of ``res``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def block(name, labels):
        return f"{name} = [\n" + "\n".join(f'"{x}"' for x in labels) + "\n];\n"

    en = res.electric_net
    on = en.branch[:, BR_STATUS] > 0
    bl = en.bus_labels or [f"bus{int(b)}" for b in en.bus[:, 0]]
    brl = en.branch_labels or [f"E{k + 1}" for k in range(en.branch.shape[0])]
    (out / "e_text.m").write_text(block("Ebus_num_text", bl) + block("Ebranch_num_text", [brl[k] for k in np.where(on)[0]]),
                                  encoding="utf-8")
    gn = res.gas_net
    (out / "g_text.m").write_text(block("Gnode_text", gn.node_labels or [f"G{i + 1}" for i in range(gn.n)])
                                  + block("gpipe_tex", gn.pipe_labels or [f"Gp{k + 1}" for k in range(gn.m)]), encoding="utf-8")
    for fname, nn, pn, net, r in (("h_text.m", "Hnode_text", "Hpipe_text", res.heat_net, res.heat),
                                  ("c_text.m", "Cnode_text", "Cpipe_text", res.cold_net, res.cold)):
        kn = r.node_active if reduce_pruned else np.ones(net.n, bool)
        kp = r.pipe_active if reduce_pruned else np.ones(net.m, bool)
        nl = net.node_labels or [f"n{i + 1}" for i in range(net.n)]
        pl = net.pipe_labels or [f"p{k + 1}" for k in range(net.m)]
        (out / fname).write_text(block(nn, [nl[i] for i in np.where(kn)[0]]) + block(pn, [pl[k] for k in np.where(kp)[0]]),
                                 encoding="utf-8")
    return out




def find_evaluator(evaluator_dir=None):
    """Import ``ies134eval``: from ``evaluator_dir`` or $AI4R_EVALUATOR if given, else the repository copy
    ../evaluator next to the iescore package, else an installed copy.  The module file actually used is
    ``ies134eval.__file__`` (recorded by ``evaluate_t2``)."""
    cands = [evaluator_dir, os.environ.get("AI4R_EVALUATOR"), repo_path("evaluator")]
    for c in cands:
        if c and (Path(c) / "ies134eval" / "__init__.py").exists():
            c = Path(c).resolve()
            if "ies134eval" in sys.modules and not str(Path(sys.modules["ies134eval"].__file__).resolve()).startswith(str(c)):
                for k in [k for k in sys.modules if k == "ies134eval" or k.startswith("ies134eval.")]:
                    del sys.modules[k]
            if str(c) not in sys.path:
                sys.path.insert(0, str(c))
            return importlib.import_module("ies134eval")
    try:
        return importlib.import_module("ies134eval")
    except ImportError:
        raise ImportError("ies134eval not found: pass evaluator_dir, set AI4R_EVALUATOR or pip install ./evaluator") from None


def run_evaluator(ws_path, out_dir, labels_dir=None, evaluator_dir=None, pandapower: bool = False):
    """Run ``ies134eval.run_eval`` on a workspace and return the path of residual_summary.csv."""
    find_evaluator(evaluator_dir)
    run_eval = importlib.import_module("ies134eval.run_eval")
    argv = ["--ws", str(ws_path), "--out", str(out_dir)]
    if labels_dir:
        argv += ["--labels", str(labels_dir)]
    if not pandapower:
        argv.append("--no-pandapower")
    run_eval.main(argv)
    return Path(out_dir) / "residual_summary.csv"


def read_summary(csv_path) -> list:
    with open(csv_path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# ----------------------------------------------------------------------------------- convention rows
def _row(network, check, unit, values, norm_desc="", norm_val=np.nan):
    v = np.asarray(values, float).ravel()
    fin = v[np.isfinite(v)]
    mx = float(np.max(np.abs(fin))) if fin.size else np.nan
    return {"network": network, "check": check, "unit": unit, "n": int(fin.size), "max_abs": mx,
            "normalizer": norm_desc, "normalizer_value": norm_val,
            "max_normalized": mx / norm_val if np.isfinite(norm_val) and norm_val else np.nan,
            "evidence": "[R]", "note": "iescore.evaladapter: ies134eval library recomputation in the state's model convention"}


def convention_rows(ws_path, conv: dict, doc: Optional[dict] = None, evaluator_dir=None) -> list:
    """Rows recomputed by the evaluator's own library in the state's model convention, where it differs from
    the evaluator's default model: the gas pipe law G3 (exact states) and the global energy balances H8/C8
    (legacy_0278 states).  Evaluator settings come from ``model_conventions``, row tags from the gates'
    ``row_convention`` (defaults: 'corrected law', 'legacy 0.278 convention')."""
    doc = doc if doc is not None else load_gates()
    defs = doc.get("model_conventions") or FALLBACK_MODEL_CONVENTIONS
    model = conv.get("model")
    rows = []
    if model not in defs:
        return rows                                   # 'mixed': no convention rows -> such gates are not evaluable
    find_evaluator(evaluator_dir)
    io = importlib.import_module("ies134eval.legacy_io")
    ws = io.load_ws(ws_path)
    d = defs[model]
    gl = d.get("gas_law") or {}
    vk = str((gl.get("evaluator") or {}).get("visc_kind", "legacy"))
    if vk not in _VISC:
        raise ValueError(f"model_conventions.{model}.gas_law.evaluator.visc_kind={vk!r} is not supported by the adapter")
    visc = _VISC[vk]
    if visc != "legacy_rho_over_nu" or float(gl.get("p_offset_kPa", 0.0)) != 0.0:
        tag = row_tag(doc, "T2-G-LAW-DP", model, "corrected law")
        net, load, supply, slack, Ps, st = io.gas_case(ws, visc_kind=visc)
        off = float(gl.get("p_offset_kPa", 0.0))
        P = np.asarray(st["P"], float) + off
        law, lhs, rhs = net.law_residual(P, st["f"])
        Psum = P[net.fn] + P[net.tn]
        scale = np.maximum(np.abs(lhs), np.abs(rhs))
        lab = f"[{tag}: Re {'= v d / nu' if visc == 'kinematic' else '= rho v d / nu'}, pressure + {off:g} kPa]"
        rows.append(_row("gas", f"G3 pipe law residual as equivalent pressure-drop error {lab}", "kPa", law / Psum,
                         "slack pressure in the law (kPa)", Ps + off))
        rows.append(_row("gas", f"G3 pipe law residual relative to own pipe drop (pipes with |dP^2|>1 kPa^2) {lab}", "-",
                         np.where(scale > 1.0, law / np.maximum(scale, 1e-300), np.nan)))
    factor = 3.6 * float(d.get("mass_flow_kg_s_per_t_h", 1.0 / 3.6))
    if abs(factor - 1.0) > 1e-12:
        tag = row_tag(doc, "T2-HC-GLOBAL", model, "legacy 0.278 convention")
        for kind, pre, mk in (("heat", "H", io.heat_case), ("cold", "C", io.cold_case)):
            net, st = mk(ws, exp_mass_scale=factor)
            r = net.residuals(st["m"], st["Ts"], st["Tr"])
            rows.append(_row(kind, f"{pre}8 global energy balance (enthalpy-exact sources, {tag}) "
                             "sum src - sum load - losses", "MW", [r["balance_exact"]], "total load (MW)",
                             float(net.load_P.sum())))
    return rows


def corrected_gas_rows(ws_path, evaluator_dir=None, doc: Optional[dict] = None) -> list:
    """Gas pipe-law rows of an exact-convention state (kinematic Re, gauge + 101.325 kPa, tag 'corrected law');
    name kept for callers of round 1 (gates_v1 convention_rules refer to it)."""
    return [r for r in convention_rows(ws_path, {"model": "exact", "hs1": "nodal"}, doc, evaluator_dir) if r["network"] == "gas"]


# ----------------------------------------------------------------------------------- gate engines
def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _gate_applies(g, conv, dflt):
    mc = g.get("model_convention", dflt["model_convention"]) or "any"
    return mc == "any" or mc == conv.get("model")


def _row_conv(g, check, net):
    rc = g.get("row_convention")
    if not rc or (rc.get("networks") and net not in rc["networks"]):
        return None
    for val, tag in (rc.get("tags") or {}).items():
        if tag and tag in check:
            return rc["dimension"], val
    return rc["dimension"], rc.get("native")


def _value(g, row, dflt):
    if g.get("kind") == "rel_load":
        floor = g.get("load_floor_MW", dflt["load_floor_MW"]) or 0.0
        if floor > 0:
            a, load = _num(row.get("max_abs")), _num(row.get("normalizer_value"))
            if a is None:
                return None, None
            den = max(load, floor) if load is not None else floor
            return a / den, den
        return _num(row.get("max_normalized")), _num(row.get("normalizer_value"))
    if g.get("kind") == "rel":
        return _num(row.get("max_normalized")), _num(row.get("normalizer_value"))
    return _num(row.get("max_abs")), None


def _apply_t2_builtin(rows, doc: dict, conv: dict) -> dict:
    """The gates_v1 convention_rules (same semantics as cases/validate_cases.py::apply_t2_gates)."""
    t2, dflt = t2_list(doc), _defaults(doc)
    checks, unmatched, by_gate = [], [], {}
    for row in rows:
        net, name = row["network"], row["check"]
        g = next((g for g in t2 if net in str(g["network"]).split("|") and any(re.search(p, name) for p in g["applies_to"])), None)
        if g is None:
            unmatched.append(f"{net}: {name}")
            continue
        v, den = _value(g, row, dflt)
        nn = _num(row.get("n"))
        rcv = _row_conv(g, name, net)
        applicable, why = _gate_applies(g, conv, dflt), None
        if not applicable:
            why = f"model_convention {g.get('model_convention')} != state {conv.get('model')}"
        elif rcv is not None and rcv[1] != conv.get(rcv[0]):
            applicable, why = False, f"row in {rcv[0]} convention {rcv[1]}, state {conv.get(rcv[0])}"
        c = {"gate_id": g["id"], "check": name, "network": net, "unit": row.get("unit", ""), "kind": g["kind"], "value": v,
             "threshold": g.get("threshold"), "pass": None, "n": int(nn) if nn is not None else None, "applicable": applicable}
        if rcv is not None:
            c["row_convention"] = f"{rcv[0]}={rcv[1]}"
        if den is not None and g["kind"] == "rel_load":
            c["normalizer"] = den
        if why:
            c["note"] = why
        checks.append(c)
        by_gate.setdefault((g["id"], net), []).append(c)
    not_evaluated = []
    dims = {"model": ("legacy_0278", "exact"), "hs1": ("nodal", "enthalpy_exact")}
    for (gid, net), cs in by_gate.items():
        g = gate_by_id(doc, gid)
        rc = g.get("row_convention")
        if g["kind"] == "info":
            continue
        if not rc or not any("row_convention" in c for c in cs):
            if g.get("model_convention") not in (None, "any") and conv.get("model") not in dims["model"]:
                not_evaluated.append(f"{gid} ({net}): state model convention '{conv.get('model')}' is not determined")
            continue
        dim = rc["dimension"]
        if any(c["applicable"] for c in cs if "row_convention" in c):
            continue
        if conv.get(dim) not in dims.get(dim, ()):
            not_evaluated.append(f"{gid} ({net}): state {dim} convention '{conv.get(dim)}' is not determined")
        elif rc.get("if_missing") == "native" and _gate_applies(g, conv, dflt):
            for c in cs:
                if c.get("row_convention") == f"{dim}={rc.get('native')}":
                    c["applicable"] = True
                    c["note"] = f"no row in the state's {dim} convention {conv.get(dim)}: native row gated (if_missing: native)"
        else:
            not_evaluated.append(f"{gid} ({net}): no residual row in the state's {dim} convention '{conv.get(dim)}' "
                                 f"(rows: {sorted({c['row_convention'] for c in cs})})")
    for c in checks:
        if c["applicable"] and c["kind"] != "info" and c["value"] is not None:
            c["pass"] = bool(abs(c["value"]) <= c["threshold"])
    gated = [c for c in checks if c["kind"] != "info" and c["applicable"]]
    failed = [c for c in gated if c["pass"] is False]
    missing = [c for c in gated if c["pass"] is None and c["n"] != 0]
    status = "fail" if failed else ("not_evaluable" if (missing or not_evaluated) else "pass")
    return {"status": status, "checks": checks, "n_gated": len(gated), "n_failed": len(failed),
            "unmatched_rows": unmatched, "not_evaluated": not_evaluated}


_ENGINE_NAME = "_iescore_shared_validate_cases"
_ENGINE_CACHE = {}


def _shared_engine(doc: Optional[dict] = None, path=None):
    """(module, note): ``apply_t2_gates`` of the repository's own cases/validate_cases.py (or of ``path``, an
    explicit opt-in), or (None, reason) when it is not used.  The directory of the gates file is never used."""
    mode = os.environ.get("IESCORE_GATE_ENGINE", "auto")
    if mode == "builtin" and not path:
        return None, "built-in engine forced by IESCORE_GATE_ENGINE=builtin"
    if path:
        p = Path(path)
    elif _repo_cases_dir() is not None:
        p = _repo_cases_dir() / "validate_cases.py"
    else:
        return None, ("no AI4R-IES134 repository found (iescore installed outside it; set AI4R_REPO to a checkout to "
                      "use cases/validate_cases.py)")
    if not p.exists():
        return None, f"shared engine {public_path(p)} not found"
    key = str(p.resolve())
    if key in _ENGINE_CACHE:
        return _ENGINE_CACHE[key]
    try:
        spec = importlib.util.spec_from_file_location(_ENGINE_NAME, p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as exc:          # recorded, never silent
        out = (None, f"shared engine {public_path(p)} failed to import: {type(exc).__name__}: {exc}")
    else:
        if callable(getattr(mod, "apply_t2_gates", None)):
            out = (mod, f"shared engine {public_path(p)}")
        else:
            out = (None, f"shared engine {public_path(p)} has no apply_t2_gates")
    _ENGINE_CACHE[key] = out
    return out


def apply_t2(rows: list, conv: dict, doc: Optional[dict] = None, engine: str = "auto",
             shared_engine_path=None) -> dict:
    """Gate evaluator residual rows of a state with conventions ``conv`` (``state_conventions``).

    ``engine``: 'auto' (the repository's cases/validate_cases.py if importable, else built-in), 'shared' or
    'builtin' ($IESCORE_GATE_ENGINE overrides 'auto').  ``shared_engine_path``: explicit opt-in to another
    validate_cases.py.  Adds per-gate statuses (PASS / FAIL / NOT_APPLICABLE / NOT_EVALUATED / INFO) and marks
    an applicable, non-info gate without any gated row as NOT_EVALUATED."""
    doc = doc if doc is not None else load_gates()
    rows = [dict(r) for r in rows]
    env = os.environ.get("IESCORE_GATE_ENGINE")
    note = "built-in engine requested (engine='builtin')"
    if engine == "auto" and env in ("builtin", "shared"):
        engine = env
        note = f"engine forced by IESCORE_GATE_ENGINE={env}"
    mod = None
    if engine in ("auto", "shared"):
        mod, note = _shared_engine(doc, shared_engine_path)
    if engine == "shared" and mod is None:
        raise ImportError(f"shared gate engine not available: {note}")
    if mod is not None:
        out = mod.apply_t2_gates(rows, doc, conv)
        out["gate_engine"] = public_path(mod.__file__)
    else:
        out = _apply_t2_builtin(rows, doc, conv)
        out["gate_engine"] = "iescore built-in (gates_v1 convention_rules)"
    out["gate_engine_note"] = note
    dflt = _defaults(doc)
    nets = {r.get("network") for r in rows}
    per = []
    for g in t2_list(doc):
        cs = [c for c in out["checks"] if c["gate_id"] == g["id"]]
        gated = [c for c in cs if c.get("applicable") and c["kind"] != "info"]
        rec = {"id": g["id"], "kind": g["kind"], "threshold": g.get("threshold"), "n_rows": len(cs), "n_gated": len(gated),
               "worst": max((abs(c["value"]) for c in gated if c.get("value") is not None), default=None),
               "model_convention": g.get("model_convention", dflt["model_convention"]),
               "load_floor_MW": g.get("load_floor_MW", dflt["load_floor_MW"])}
        if g["kind"] == "info":
            rec["status"] = "INFO"
        elif any(c.get("pass") is False for c in gated):
            rec["status"] = "FAIL"
        elif not _gate_applies(g, conv, dflt):
            rec["status"] = "NOT_APPLICABLE"
        elif any(m.startswith(g["id"] + " ") for m in out.get("not_evaluated", [])):
            rec["status"] = "NOT_EVALUATED"
        elif not gated:
            g_nets = set(str(g["network"]).split("|"))
            if g_nets & nets:
                rec["status"] = "NOT_EVALUATED"
                out.setdefault("not_evaluated", []).append(f"{g['id']}: applicable gate matched no gated row (vacuous)")
            else:
                rec["status"] = "NOT_APPLICABLE"
        else:
            rec["status"] = "PASS" if all(c.get("pass") for c in gated if c.get("n") != 0) else "NOT_EVALUATED"
        rec["pass"] = {"PASS": True, "FAIL": False}.get(rec["status"])
        per.append(rec)
    if out["status"] == "pass" and any(p["status"] == "NOT_EVALUATED" for p in per):
        out["status"] = "not_evaluable"
    out.update(gates=per, conventions=conv, gates_source=doc.get("_source"), gates_version=doc.get("gates_version"),
               gates_fallback=bool(doc.get("_fallback")), pass_={"pass": True, "fail": False}.get(out["status"]),
               failed=[p["id"] for p in per if p["status"] == "FAIL"],
               not_evaluated_gates=[p["id"] for p in per if p["status"] == "NOT_EVALUATED"])
    out["pass"] = out.pop("pass_")
    return out


def t2_gates(rows: list, profile="legacy", extra_rows: Optional[list] = None, doc: Optional[dict] = None) -> dict:
    """Backward-compatible wrapper: evaluator rows (+ ``extra_rows`` from ``convention_rows``) of ``profile``."""
    doc = doc if doc is not None else load_gates()
    return apply_t2(list(rows) + list(extra_rows or []), state_conventions(profile, doc), doc)


def evaluate_t2(res, out_dir, evaluator_dir=None, gates_path=None, pandapower: bool = False,
                reduce_pruned: bool = True, engine: str = "auto") -> dict:
    """Workspace + labels + unmodified evaluator + convention rows + T2 gates for one solved state."""
    out = Path(out_dir)
    doc = load_gates(gates_path)
    wsp = write_workspace(res, out / "iescore_ws.mat", reduce_pruned)
    labels = write_label_files(res, out / "labels", reduce_pruned)
    ev = find_evaluator(evaluator_dir)
    csvp = run_evaluator(wsp, out / "evaluator", labels, evaluator_dir, pandapower=pandapower)
    conv = state_conventions(res.profile, doc)
    extra = convention_rows(wsp, conv, doc, evaluator_dir)
    g = apply_t2(read_summary(csvp) + extra, conv, doc, engine)
    g["evaluator_module"] = public_path(ev.__file__)
    g["workspace"] = public_path(wsp)
    g["convention_rows"] = [{k: r[k] for k in ("network", "check", "max_abs", "max_normalized", "normalizer_value")} for r in extra]
    return g
