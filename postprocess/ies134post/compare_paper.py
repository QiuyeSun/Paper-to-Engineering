"""Compare values digitized from the paper's Fig. E1/E2 with legacy workspaces (R1 and derived cases)."""
from __future__ import annotations

import numpy as np

# series name -> (workspace array, column (0-based), label key, unit)
SERIES_SOURCE = {
    "V_pu": ("Results_E_bus", 1, "ebus", "p.u."),
    "Va_deg": ("Results_E_bus", 2, "ebus", "deg"),
    "P_kPa": ("Results_G_node", 1, "gnode", "kPa"),
    "Ts_H": ("Results_H_node", 1, "hnode", "degC"),
    "Tr_H": ("Results_H_node", 2, "hnode", "degC"),
    "Ts_C": ("Results_C_node", 1, "cnode", "degC"),
    "Tr_C": ("Results_C_node", 2, "cnode", "degC"),
    "P_from": ("Results_E_branch", 3, "ebranch", "MW"),
    "P_to": ("Results_E_branch", 5, "ebranch", "MW"),
    "P_loss": ("Results_E_branch", 7, "ebranch", "MW"),
    "Q_from": ("Results_E_branch", 4, "ebranch", "Mvar"),
    "Q_to": ("Results_E_branch", 6, "ebranch", "Mvar"),
    "Q_loss": ("Results_E_branch", 8, "ebranch", "Mvar"),
    "f_gas": ("Results_G_pipe", 3, "gpipe", "m3/h"),
    "m_heat": ("Results_H_pipe", 3, "hpipe", "t/h"),
    "loss_heat_reported": ("Results_H_pipe", 4, "hpipe", "MW"),
    "m_cold": ("Results_C_pipe", 3, "cpipe", "t/h"),
    "loss_cold_reported": ("Results_C_pipe", 4, "cpipe", "MW"),
}


def ws_series(ws, sname):
    arr, col, _lab, _u = SERIES_SOURCE[sname]
    return ws.mat(arr)[:, col]


def compare(digitized: dict, workspaces: dict, ref: str):
    """Return (per-point rows, per-series summary rows).

    digitized: output of paper_digitize.digitize_all; workspaces: name -> Workspace (labels loaded
    on `ref`).  Values outside the panel's y-limits are clipped in the figure and are excluded."""
    point_rows, summary_rows = [], []
    lab_ws = workspaces[ref]
    for panel, ser in digitized.items():
        for sname, d in ser.items():
            idx, val = d["index"], d["value"]
            lo, hi = d["ylim"]
            res = d["scale_per_pt"] * 1e-4  # value of 1e-4 pt (coordinate rounding in the dump)
            arr, col, labkey, unit = SERIES_SOURCE[sname]
            labels = lab_ws.labels[labkey]
            wsv = {name: ws_series(w, sname) for name, w in workspaces.items()}
            for i, v in zip(idx, val):
                row = {"panel": panel, "series": sname, "unit": unit, "index": int(i),
                       "label": labels[i - 1], "paper_digitized": float(v)}
                for name, a in wsv.items():
                    row[name] = float(a[i - 1])
                    row[f"d_{name}"] = float(v - a[i - 1])
                point_rows.append(row)
            srow = {"panel": panel, "series": sname, "unit": unit, "n": int(len(idx)),
                    "ylim": f"{lo}..{hi}", "resolution_1e-4pt": res}
            for name, a in wsv.items():
                ref_vals = a[idx - 1]
                inside = (ref_vals >= lo - 1e-12) & (ref_vals <= hi + 1e-12)
                diff = np.abs(val[inside] - ref_vals[inside])
                srow[f"maxabs_{name}"] = float(diff.max()) if diff.size else float("nan")
                srow[f"n_clipped_{name}"] = int((~inside).sum())
            names = list(workspaces)
            best = min(names, key=lambda n: srow[f"maxabs_{n}"])
            srow["best_match"] = best
            summary_rows.append(srow)
    return point_rows, summary_rows
