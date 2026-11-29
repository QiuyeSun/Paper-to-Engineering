"""Compare an iescore result with a legacy MAIN.m workspace (.mat saved by adapters/octave/run_legacy_demo.m).

Every node and pipe quantity the workspace reports is compared in its native unit; the maximum absolute
difference, its location (global label) and the number of compared values are returned per quantity.
Quantities whose legacy value is a known reporting defect are compared against the iescore value computed
with the same (legacy) formula: HS1 (MAIN.m:391, nodal, sign-restored) and the loss columns.
"""
from __future__ import annotations

import numpy as np

from .electric import PG, QG
from .results import legacy_cold_loss_formula, legacy_heat_loss_formula


def load_ws(path) -> dict:
    import scipy.io as sio
    d = sio.loadmat(str(path), squeeze_me=True, struct_as_record=False)
    return {k: v for k, v in d.items() if not k.startswith("__")}


def _f(ws, k):
    return float(np.asarray(ws[k]).ravel()[0])


def _row(name, unit, mine, ref, labels=None, mask=None):
    mine = np.asarray(mine, float).ravel()
    ref = np.asarray(ref, float).ravel()
    n = min(mine.size, ref.size)
    d = mine[:n] - ref[:n]
    if mask is not None:
        d = np.where(np.asarray(mask)[:n], d, np.nan)
    fin = np.isfinite(d)
    if not np.any(fin):
        return {"quantity": name, "unit": unit, "n": 0, "max_abs": None, "where": None}
    i = int(np.nanargmax(np.abs(d)))
    return {"quantity": name, "unit": unit, "n": int(fin.sum()), "max_abs": float(np.abs(d[i])),
            "where": (labels[i] if labels and i < len(labels) else int(i + 1)), "mine": float(mine[i]), "legacy": float(ref[i])}


def compare_with_workspace(res, ws) -> list:
    """Rows of max |iescore - legacy| per quantity."""
    if not isinstance(ws, dict):
        ws = load_ws(ws)
    rows = []
    er, en = res.electric, res.electric_net
    Er = ws["E_results"]
    nb = Er.bus.shape[0]
    bl = en.bus_labels
    rows.append(_row("electric Vm", "p.u.", er.Vm[:nb], Er.bus[:, 7], bl))
    rows.append(_row("electric Va", "deg", er.Va_deg[:nb], Er.bus[:, 8], bl))
    rows.append(_row("electric gen Pg", "MW", er.gen[:, PG], Er.gen[:, 1]))
    rows.append(_row("electric gen Qg", "Mvar", er.gen[:, QG], Er.gen[:, 2]))
    nl = Er.branch.shape[0]
    for j, q in enumerate(("Pf", "Qf", "Pt", "Qt")):
        rows.append(_row(f"electric branch {q}", "MW/Mvar", er.branch[:nl, 13 + j], Er.branch[:, 13 + j], en.branch_labels))
    gr, gn = res.gas, res.gas_net
    rows.append(_row("gas P", "kPa", gr.P_gauge, ws["Pnode_G"], gn.node_labels))
    rows.append(_row("gas f", "m3/h", gr.f, ws["f_pipeG"], gn.pipe_labels))
    rows.append(_row("gas GS1", "m3/h", [gr.slack_supply], [_f(ws, "GS1_G")]))
    hr, hn = res.heat, res.heat_net
    rows.append(_row("heat m", "t/h", hr.m_th, ws["m_pipeH"], hn.pipe_labels))
    act = hr.node_active & ~hr.stagnant
    rows.append(_row("heat Ts", "degC", hr.Ts, ws["Ts_H"], hn.node_labels, act))
    rows.append(_row("heat Tr", "degC", hr.Tr, ws["Tr_H"], hn.node_labels, act))
    rows.append(_row("heat HS1 (legacy nodal formula, sign-restored)", "MW", [hr.slack_nodal], [_f(ws, "HS1_H")]))
    if "Q_loss_H" in ws:
        rows.append(_row("heat Q_loss_H (legacy formula MAIN.m:624)", "MW",
                         legacy_heat_loss_formula(hr.Ts, hr.m_th, hn.fn, hn.tn, hn.cp), ws["Q_loss_H"], hn.pipe_labels))
    cr, cn = res.cold, res.cold_net
    rows.append(_row("cold m", "t/h", cr.m_th, ws["m_pipeC"], cn.pipe_labels))
    rows.append(_row("cold Ts", "degC", cr.Ts, ws["Ts_C"], cn.node_labels))
    rows.append(_row("cold Tr", "degC", cr.Tr, ws["Tr_C"], cn.node_labels))
    rows.append(_row("cold CCHP_C", "MW", [cr.slack_exact], [_f(ws, "CCHP_C")]))
    if "Q_loss_C" in ws:
        rows.append(_row("cold Q_loss_C (legacy formula MAIN.m:644)", "MW",
                         legacy_cold_loss_formula(cr.Ts, cr.Tr, cr.m_th, cn.fn, cn.tn, cn.cp), ws["Q_loss_C"], cn.pipe_labels))
    c = res.coupling["cchp"][0]
    for k, wk, u in (("E", "CCHP_E", "MW"), ("G", "CCHP_G", "m3/h"), ("QT", "CCHP_QT", "MW")):
        rows.append(_row(f"coupling CCHP_{k}", u, [c[k]], [_f(ws, wk)]))
    p = res.coupling["p2g"][0]
    rows.append(_row("coupling P2G_G", "m3/h", [p["G_m3h"]], [_f(ws, "P2G_G")]))
    return rows


def stopping_info(ws) -> dict:
    out = {}
    for k in ("Iter_C", "Iter_H", "Iter_G", "MAX_mERROR_C", "MAX_mERROR_H", "I_ERROR_G", "Tol_ERROR_C", "Tol_ERROR_H",
              "Tol_ERROR_G"):
        if k in ws:
            out[k] = _f(ws, k)
    return out


def legacy_gas_balance(res, ws) -> np.ndarray:
    """Node balance residual of the legacy gas state under the same loads (m3/h); slack entry 0."""
    gn = res.gas_net
    r = gn.incidence() @ np.asarray(ws["f_pipeG"], float) - (gn.load - gn.supply)
    r[gn.slack] = 0.0
    return r
