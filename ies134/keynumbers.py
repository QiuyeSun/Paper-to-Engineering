"""Key numbers of a legacy workspace and comparison against a reference run (R1).

Only quantities that the legacy code computes are read; nothing is recomputed here.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

SCALARS = ["abc", "Iter_C", "Iter_H", "Iter_G", "MAX_mERROR_C", "MAX_mERROR_H", "I_ERROR_G",
           "HS1_H", "HS2_H", "GS1_G", "CCHP_E", "CCHP_G", "CCHP_H", "CCHP_C", "P2G_E", "P2G_G",
           "DS_P_E", "DS_Q_E"]
EXACT = ["abc", "Iter_C", "Iter_H", "Iter_G", "runpf_success", "runpf_iterations"]
VECTORS = ["Vbus_E", "Abus_E", "Pnode_G", "f_pipeG", "m_pipeH", "Ts_H", "Tr_H", "m_pipeC", "Ts_C", "Tr_C"]


def _f(x) -> float:
    return float(np.asarray(x, dtype=float).ravel()[0])


def extract(ws_path) -> dict:
    import scipy.io as sio
    d = sio.loadmat(str(ws_path), squeeze_me=True, struct_as_record=False)
    out = {"scalars": {}, "derived": {}, "vectors": {}}
    for k in SCALARS:
        if k in d:
            out["scalars"][k] = _f(d[k])
    for k in VECTORS:
        if k in d:
            out["vectors"][k] = np.asarray(d[k], dtype=float).ravel().tolist()
    E = d.get("E_results")
    der = out["derived"]
    if E is not None:
        bus = np.asarray(E.bus, dtype=float)
        der["runpf_success"] = _f(E.success)
        der["runpf_iterations"] = _f(E.iterations)
        der["electric_Pd_total_MW"] = float(bus[:, 2].sum())
        der["electric_Qd_total_Mvar"] = float(bus[:, 3].sum())
    for name, k in [("V", "Vbus_E"), ("gas_P_kPa", "Pnode_G"), ("heat_Ts", "Ts_H"), ("heat_Tr", "Tr_H"),
                    ("cold_Ts", "Ts_C"), ("cold_Tr", "Tr_C")]:
        if k in d:
            v = np.asarray(d[k], dtype=float)
            der[f"{name}_min"], der[f"{name}_max"] = float(v.min()), float(v.max())
    for name, k in [("gas_load_total_m3h", "load_G"), ("heat_load_total_MW", "load_H"),
                    ("cold_load_total_MW", "load_C")]:
        if k in d:
            der[name] = float(np.asarray(d[k], dtype=float).sum())
    if "legacy_wall_s" in d:
        out["legacy_wall_s"] = _f(d["legacy_wall_s"])
    return out


def compare(run: dict, ref: dict, rtol: float = 1e-9) -> dict:
    """Tolerance rule.

    scalars : |a - b| <= rtol * max(1, |b|)
    vectors : max|a - b| <= rtol * max(1, max|b|)   (normwise; element-wise relative error is meaningless
              for near-zero entries such as the 2.4e-5 m3/h flow in gas pipe 87, which sits inside the
              legacy stopping tolerance of 1e-3 m3/h)
    exact   : iteration counts, runpf success flag, abc
    Bitwise-equal counts are reported separately so the strict view stays visible.
    """
    rows, fails = [], []
    max_abs = max_norm = 0.0

    def check(group, name, a, b):
        nonlocal max_abs, max_norm
        a = np.asarray(a, dtype=float).ravel()
        b = np.asarray(b, dtype=float).ravel()
        if a.shape != b.shape:
            fails.append(f"{group}.{name}: shape {a.shape} vs {b.shape}")
            return
        diff = np.abs(a - b)
        da = float(diff.max()) if diff.size else 0.0
        scale = max(1.0, float(np.abs(b).max())) if b.size else 1.0
        dn = da / scale
        ok = da == 0.0 if name in EXACT else dn <= rtol
        max_abs, max_norm = max(max_abs, da), max(max_norm, dn)
        rows.append({"group": group, "name": name, "n": int(a.size), "n_differ": int((diff > 0).sum()),
                     "max_abs_diff": da, "argmax": int(diff.argmax()) if diff.size else -1,
                     "normwise_rel_diff": dn, "ok": bool(ok)})
        if not ok:
            fails.append(f"{group}.{name}: max |diff| {da:.3e} (normwise {dn:.3e})")

    for group in ("scalars", "derived", "vectors"):
        for name, b in ref.get(group, {}).items():
            if name not in run.get(group, {}):
                fails.append(f"{group}.{name}: missing in run")
                continue
            check(group, name, run[group][name], b)
    n_bitwise = sum(1 for r in rows if r["max_abs_diff"] == 0.0)
    return {"rtol": rtol, "rule": "scalars |a-b|<=rtol*max(1,|ref|); vectors max|a-b|<=rtol*max(1,max|ref|); "
                                  "exact for " + ",".join(EXACT),
            "n_checked": len(rows), "n_bitwise_equal": n_bitwise, "max_abs_diff": max_abs,
            "max_normwise_rel_diff": max_norm, "pass": not fails, "failures": fails, "rows": rows}


def load(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
