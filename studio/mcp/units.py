"""Units: declared per result field, inferred from field-name suffixes, and normalised on input.

IES134 conventions (kit/ies134/README.md): electric quantities per unit on baseMVA = 100 MVA (voltage p.u. of the
10 kV bus base), angles in degrees, powers MW / Mvar; gas pressure kPa (gauge as stored; the pipe law uses absolute
pressure = gauge + 101.325 kPa), gas flow m3/h (standard volume); heat/cold mass flow kg/s (the column ``m`` of the
reference is t/h!), temperatures degC, heat power MW, hydraulic pressure Pa.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache

P_ATM_KPA = 101.325

# suffix -> unit, longest match first (field names of the platform's records and of iescore summaries)
_SUFFIX = [
    ("_kPa2", "kPa^2"), ("_kpa2", "kPa^2"), ("_kPa", "kPa"), ("_kpa", "kPa"), ("_MPa", "MPa"), ("_Pa", "Pa"),
    ("_m3h", "m3/h"), ("_m3_h", "m3/h"), ("_kg_s", "kg/s"), ("_kgs", "kg/s"), ("_t_h", "t/h"),
    ("_MW", "MW"), ("_Mvar", "Mvar"), ("_MVAr", "Mvar"), ("_MVAR", "Mvar"), ("_MVA", "MVA"), ("_pu", "p.u."), ("_deg", "deg"), ("_rad", "rad"),
    ("_degC", "degC"), ("_C", "degC"), ("_K", "K"), ("_Hz", "Hz"), ("_s", "s"), ("_ms", "ms"), ("_kg", "kg"),
    ("_m", "m"), ("_mm", "mm"),
]
_EXACT = {
    # iescore summary keys (results.summary)
    "V_min": "p.u.", "V_max": "p.u.", "Va_min_deg": "deg", "Va_max_deg": "deg",
    "P_gas_min_kPa": "kPa", "P_gas_max_kPa": "kPa",
    "heat_Ts_min": "degC", "heat_Ts_max": "degC", "heat_Tr_min": "degC", "heat_Tr_max": "degC",
    "cold_Ts_min": "degC", "cold_Ts_max": "degC", "cold_Tr_min": "degC", "cold_Tr_max": "degC",
    "DS_P": "MW", "DS_Q": "Mvar", "GS1": "m3/h", "HS1": "MW", "HS1_nodal": "MW", "HS1_outlet_T": "degC",
    "CCHP_C_cold_slack": "MW", "CCHP_E": "MW", "CCHP_G": "m3/h", "CCHP_H": "MW", "CCHP_C": "MW",
    "CCHP_QT": "MW", "CCHP_QW": "MW", "CCHP_QH": "MW", "CCHP_QC": "MW", "P2G_E": "MW", "P2G_G": "m3/h",
    "electric_P_MW": "MW", "electric_Q_Mvar": "Mvar", "gas_max_node_m3h": "m3/h", "heat_MW": "MW", "cold_MW": "MW",
    "electric": "-", "gas": "-", "heat_outer": "-", "heat_newton": "-", "cold_outer": "-", "cold_newton": "-",
    "electric_max_mismatch_pu": "p.u.",
    "iterations": "-", "outer_iterations": "-", "newton_iterations": "-", "n": "-", "n_ok": "-", "score": "-",
    "load_factor": "-", "cites": "-", "year": "-", "count": "-", "rank": "-", "relevance": "-",
    "cond": "-", "cond_equilibrated": "-", "sigma_min": "-", "time_s": "s", "wall_s": "s",
}

# quantity names of results.csv rows -> canonical client keys with explicit units (used by verify_ies134_solution)
CANONICAL = {
    "electric": {"Vm": ("Vm_pu", "p.u."), "Va": ("Va_deg", "deg")},
    "gas": {"P_gauge": ("P_gauge_kPa", "kPa"), "f": ("f_m3h", "m3/h")},
    "heat": {"m_kgs": ("m_kgs", "kg/s"), "Ts": ("Ts_degC", "degC"), "Tr": ("Tr_degC", "degC"), "p": ("p_Pa", "Pa")},
    "cold": {"m_kgs": ("m_kgs", "kg/s"), "Ts": ("Ts_degC", "degC"), "Tr": ("Tr_degC", "degC"), "p": ("p_Pa", "Pa")},
}

# accepted client field names -> (canonical key, factor, offset): canonical = value * factor + offset
_INPUT_ALIASES = {
    "electric": {
        "Vm_pu": ("Vm_pu", 1.0, 0.0),
        "Va_deg": ("Va_deg", 1.0, 0.0), "Va_rad": ("Va_deg", 180.0 / math.pi, 0.0),
    },
    "gas": {
        "P_gauge_kPa": ("P_gauge_kPa", 1.0, 0.0), "P_gauge_MPa": ("P_gauge_kPa", 1000.0, 0.0),
        "P_gauge_bar": ("P_gauge_kPa", 100.0, 0.0), "P_gauge_Pa": ("P_gauge_kPa", 1e-3, 0.0),
        "P_abs_kPa": ("P_gauge_kPa", 1.0, -P_ATM_KPA), "P_abs_MPa": ("P_gauge_kPa", 1000.0, -P_ATM_KPA),
        "f_m3h": ("f_m3h", 1.0, 0.0), "f_m3s": ("f_m3h", 3600.0, 0.0),
    },
    "heat": {
        "m_kgs": ("m_kgs", 1.0, 0.0), "m_t_h": ("m_kgs", 1.0 / 3.6, 0.0),
        "Ts_degC": ("Ts_degC", 1.0, 0.0), "Ts_K": ("Ts_degC", 1.0, -273.15),
        "Tr_degC": ("Tr_degC", 1.0, 0.0), "Tr_K": ("Tr_degC", 1.0, -273.15),
        "p_Pa": ("p_Pa", 1.0, 0.0), "p_kPa": ("p_Pa", 1000.0, 0.0),
    },
}
_INPUT_ALIASES["cold"] = _INPUT_ALIASES["heat"]


def infer_unit(key: str) -> str | None:
    if key in _EXACT:
        return _EXACT[key]
    for suf, unit in _SUFFIX:
        if key.endswith(suf):
            return unit
    return None


def normalise_carrier(carrier: str, fields: dict) -> tuple[dict, list, list]:
    """Map client fields to canonical keys.  Returns (canonical {key: {id: value}}, notes_zh, rejected_zh).
    A field without an explicit, known unit suffix is rejected (never guessed)."""
    table = _INPUT_ALIASES.get(carrier, {})
    out, notes, rejected = {}, [], []
    for name, values in (fields or {}).items():
        if name not in table:
            rejected.append(f"{carrier}.{name}：字段名未带可识别的单位后缀，拒绝猜测单位；可用字段：{sorted(table)}")
            continue
        key, fac, off = table[name]
        if not isinstance(values, dict):
            rejected.append(f"{carrier}.{name}：应为 {{元件编号: 数值}} 字典")
            continue
        conv = {}
        for k, v in values.items():
            try:
                conv[str(k)] = float(v) * fac + off
            except (TypeError, ValueError):
                rejected.append(f"{carrier}.{name}[{k}]：不是数值")
        if key in out:
            rejected.append(f"{carrier}.{name}：与已给出的同一物理量重复（{key}）")
            continue
        out[key] = conv
        if (fac, off) != (1.0, 0.0):
            notes.append(f"{carrier}.{name} 已换算为 {key}（×{fac:g}{'，' + format(off, '+g') if off else ''}）")
    return out, notes, rejected


# ------------------------------------------------------------------------------------------- contract check
def numeric_leaves(obj, prefix=""):
    """Yield (dotted path, value) for every int/float leaf (bools excluded)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from numeric_leaves(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from numeric_leaves(v, f"{prefix}[{i}]")
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        yield prefix, obj


def _norm(path: str) -> str:
    return re.sub(r"\[\d+\]", "[*]", path)


@lru_cache(maxsize=4096)
def _glob(pat: str):
    """Glob on dotted paths: '*' matches any run of characters; brackets are literal ('[*]' = any list index)."""
    return re.compile(re.escape(pat).replace(r"\*", ".*") + r"\Z")


def unit_of(path: str, units: dict) -> str | None:
    p = _norm(path)
    if p in units:
        return units[p]
    for pat, u in units.items():
        if "*" in pat and _glob(pat).match(p):
            return u
    return None


def uncovered(result, units: dict, limit: int = 20) -> list:
    """Numeric fields of result without a declared unit ('-' counts as declared dimensionless)."""
    miss = []
    for path, _v in numeric_leaves(result):
        if unit_of(path, units) is None:
            miss.append(path)
            if len(miss) >= limit:
                break
    return miss


def auto_units(result, prefix_pattern: str = "") -> dict:
    """Infer units for numeric leaves from their key suffix; returns {normalised path: unit} for those found."""
    out = {}
    for path, _v in numeric_leaves(result):
        key = re.sub(r"(\[\d+\])+$", "", path).split(".")[-1]
        u = infer_unit(key)
        if u is not None:
            out[_norm(path)] = u
    return out
