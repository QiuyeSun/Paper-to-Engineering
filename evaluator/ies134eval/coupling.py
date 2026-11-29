"""Coupling-device identities (CCHP, P2G, EB, GB, EC, TS).

Device data: system paper Table C3 (PDF p.26): CCHP electric efficiency 0.3-0.5,
heat 0.8-0.9, cooling 1.2; P2G 0.5-0.6; EB 0.95-1; GB 0.75-0.9; EC COP 4.
Lower heating value 9.97 kWh/m3 (data file EB_GB_TS_EC.m:14 comment).

CCHP energy chain used for the identity checks (gas turbine + waste-heat
boiler + absorption chiller, sec. 3.3 PDF p.6-7):
    Q_T  = G * LHV / 1000                        fuel power, MW (G in m3/h)
    E    = eta_E * Q_T                           electric output
    Q_W  = eta_Q * Q_T                           recoverable waste heat
    Q_W  = Q_H + Q_C                             split to boiler / chiller
    H    = eta_H * Q_H ,  C = COP_C * Q_C        heat and cooling outputs
First-law bound: E + Q_W <= Q_T.
"""
from __future__ import annotations

import numpy as np


def rows_cchp(c: dict):
    """c: dict with keys G, QT, E, QW, QH, QC, H, C, eta_E, eta_Q, eta_H, COP, LHV."""
    r = []

    def add(name, lhs, rhs, unit, note=""):
        r.append({"identity": name, "lhs": lhs, "rhs": rhs, "residual": lhs - rhs,
                  "rel": (lhs - rhs) / max(abs(rhs), 1e-12), "unit": unit, "note": note})

    add("CCHP Q_T = G*LHV/1000", c["QT"], c["G"] * c["LHV"] / 1000.0, "MW")
    add("CCHP E = eta_E*Q_T", c["E"], c["eta_E"] * c["QT"], "MW")
    add("CCHP Q_W = eta_Q*Q_T", c["QW"], c["eta_Q"] * c["QT"], "MW")
    add("CCHP Q_W = Q_H + Q_C", c["QW"], c["QH"] + c["QC"], "MW")
    add("CCHP H = eta_H*Q_H", c["H"], c["eta_H"] * c["QH"], "MW")
    add("CCHP C = COP*Q_C", c["C"], c["COP"] * c["QC"], "MW")
    add("CCHP first law slack Q_T-(E+Q_W) >= 0", c["QT"] - (c["E"] + c["QW"]), 0.0, "MW",
        "non-negative required; equals (1-eta_E-eta_Q)*Q_T")
    add("CCHP total output (E+H+C)/Q_T", (c["E"] + c["H"] + c["C"]) / c["QT"], 0.0, "-",
        "fuel utilisation incl. COP>1 cooling; informative")
    return r


def range_checks(c: dict):
    out = []
    for name, val, lo, hi in [
        ("CCHP eta_E", c["eta_E"], 0.3, 0.5),
        ("CCHP eta_H (waste-heat recovery)", c["eta_H"], 0.8, 0.9),
        ("CCHP COP_C", c["COP"], 1.2, 1.2),
        ("P2G eta", c.get("eta_P2G", np.nan), 0.5, 0.6),
    ]:
        out.append({"identity": f"range {name} in [{lo},{hi}] (Table C3)", "lhs": val, "rhs": np.nan,
                    "residual": 0.0 if lo - 1e-12 <= val <= hi + 1e-12 else min(abs(val - lo), abs(val - hi)),
                    "rel": np.nan, "unit": "-", "note": "PASS" if lo - 1e-12 <= val <= hi + 1e-12 else "OUT OF RANGE"})
    return out


def rows_p2g(P_E, G, eta, LHV):
    gas_power = G * LHV / 1000.0
    return [{"identity": "P2G G*LHV/1000 = eta*P_E", "lhs": gas_power, "rhs": eta * P_E,
             "residual": gas_power - eta * P_E, "rel": (gas_power - eta * P_E) / max(eta * P_E, 1e-12),
             "unit": "MW", "note": ""}]
