"""Canonical paper-target table for CASE-PAPER-5.1 and one scoring rule (critic FC-02, C-01..C-03, O-09).

Paper: planning/round2_2026-10-25/2026_IES134_system.pdf (sha256 d5945483...07c9), section 5.1 text on PDF p.9-10,
Table E1 on p.32, Fig. E1/E2 on p.32-33.

Rule (one rule for every item and every workspace). Printed value v, last printed digit unit u = 10**-decimals,
workspace value x, delta = x - v:
    '='   |delta| <= 0.5u                       (matches by rounding)
    '=t'  not '=', and trunc_u(x) == v          (matches by truncation toward zero only)
    '~'   neither, and |delta| <= 1u            (off by at most one unit in the last printed digit)
    'x'   otherwise
    'na'  item not scoreable (printed quantity has no identified definition)
A float slack of 1e-9 u absorbs binary round-off at exact ties.

Workspace quantities are read from legacy outputs only (no recomputation of network physics).
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from . import textio

PAPER_PDF_SHA256 = "d594548318d7cf5099bbc30551a6e69d79ee4eb2b0d4ba2c3adf6ad332eb07c9"

# kind: 'input_sum'      = a sum of input loads (an input, but it discriminates input variants: Q table, cold table)
#       'setpoint_bound' = range end-point that equals a fixed set point (slack V, source/return temperature set point)
#       'result'         = quantity produced by the energy-flow solution
# (id, key, page, printed, value, decimals, unit, kind, quantity, workspace source, note)
_T = [
    ("T01", "load_P_excl_P2G", 9, "48.857", 48.857, 3, "MW", "input_sum", "electric P load (excl. 3 MW P2G)", "sum E_results.bus(1:109,PD)", ""),
    ("T02", "load_Q", 9, "18.271", 18.271, 3, "Mvar", "input_sum", "electric Q load", "sum E_results.bus(:,QD)", "18.271 = Edata initial Qd; abc=1 timeloadQ gives 18.140 (DI-04)"),
    ("T03", "gas_load_excl_CCHP", 9, "2 538.3", 2538.3, 1, "m3/h", "input_sum", "gas load (excl. CCHP, P2G)", "sum load_G(1:98)", ""),
    ("T04", "heat_load", 9, "38.58", 38.58, 2, "MW", "input_sum", "heat load", "sum load_H", ""),
    ("T05", "cold_load", 9, "7.98", 7.98, 2, "MW", "input_sum", "cold load", "sum load_C", "initial 7.98 vs abc=1 7.979: both round to 7.98"),
    ("T06", "V_min", 9, "0.976", 0.976, 3, "p.u.", "result", "electric bus voltage min", "min E_results.bus(:,VM)", ""),
    ("T07", "V_max", 9, "1.0", 1.0, 1, "p.u.", "setpoint_bound", "electric bus voltage max", "max E_results.bus(:,VM)", "= slack voltage set point (N1)"),
    ("T08", "gasP_min", 9, "275.6", 275.6, 1, "kPa", "result", "gas node pressure min", "min Pnode_G", "gauge"),
    ("T09", "gasP_max", 9, "319.8", 319.8, 1, "kPa", "result", "gas node pressure max", "max Pnode_G", "gauge; at the P2G injection node, source pressure set point is 300"),
    ("T10", "Ts_H_min", 9, "117.39", 117.39, 2, "degC", "result", "heat supply temperature min", "min Ts_H (active nodes)", ""),
    ("T11", "Ts_H_max", 9, "120", 120.0, 0, "degC", "setpoint_bound", "heat supply temperature max", "max Ts_H", "= source supply set point"),
    ("T12", "Tr_H_min", 9, "69.06", 69.06, 2, "degC", "result", "heat return temperature min", "min Tr_H (active nodes)", ""),
    ("T13", "Tr_H_max", 9, "70", 70.0, 0, "degC", "setpoint_bound", "heat return temperature max", "max Tr_H", "= load return set point"),
    ("T14", "Ts_C_min", 10, "6.89", 6.89, 2, "degC", "result", "cold supply temperature min", "min Ts_C", "initial cold table gives 6.892, abc=1 6.986 (DI-05)"),
    ("T15", "Ts_C_max", 10, "7", 7.0, 0, "degC", "setpoint_bound", "cold supply temperature max", "max Ts_C", "= source supply set point"),
    ("T16", "Tr_C_min", 10, "11.98", 11.98, 2, "degC", "result", "cold return temperature min", "min Tr_C", ""),
    ("T17", "Tr_C_max", 10, "12", 12.0, 0, "degC", "setpoint_bound", "cold return temperature max", "max Tr_C", "= load return set point"),
    ("T18", "DS_P", 10, "8.927 6", 8.9276, 4, "MW", "result", "DS (slack N1) P", "E_results.gen(1,PG)", "inferred misprint of 8.5276 [S]; see DS_P_alt"),
    ("T19", "DS_Q", 10, "19.636 4", 19.6364, 4, "Mvar", "result", "DS (slack N1) Q", "E_results.gen(1,QG)", ""),
    ("T20", "CCHP_P", 10, "14.178", 14.178, 3, "MW", "result", "CCHP electric P", "E_results.gen(2,PG) (= CCHP_E)", ""),
    ("T21", "CCHP_Q_absorbed", 10, "5.701", 5.701, 3, "Mvar", "result", "CCHP absorbed Q (printed positive)", "-E_results.gen(2,QG)", "MAIN names it WT1_Q_E (DI-07)"),
    ("T22", "WT1_Q", 10, "5.82", 5.82, 2, "Mvar", "result", "WT1 Q (bus N19 = WT1+ES7)", "E_results.gen(3,QG)", "MAIN names it CCHP_Q_E (DI-07/08)"),
    ("T23", "loss_P", 10, "1.145", 1.145, 3, "MW", "result", "electric P line loss", "sum(PF+PT)", ""),
    ("T24", "loss_Q", 10, "1.48", 1.48, 2, "Mvar", "result", "electric Q line loss", "sum(QF+QT)", ""),
    ("T25", "loss_pct", 10, "3.151%", 3.151, 3, "%", "result", "overall electric power loss rate", "undefined", "definition not identified; not scoreable (case_identity 7.2)"),
    ("T26", "GS1_G", 10, "3 925", 3925.0, 0, "m3/h", "result", "gas source GS1 supply", "GS1_G", ""),
    ("T27", "P2G_G", 10, "168.5", 168.5, 1, "m3/h", "result", "P2G gas output", "P2G_G", "fixed function of the 3 MW P2G set point; non-discriminating"),
    ("T28", "CCHP_G", 10, "3 555.2", 3555.2, 1, "m3/h", "result", "CCHP gas consumption", "CCHP_G", ""),
    ("T29", "HS1_H", 10, "19.506", 19.506, 3, "MW", "result", "heat source HS1 output", "HS1_H", "legacy omits H104 supply loss (DI-11)"),
    ("T30", "heat_loss", 10, "1.242", 1.242, 3, "MW", "result", "heat network loss (legacy formula)", "sum Q_loss_H", "faulty legacy formula (DI-09); physical 0.94594 MW"),
    ("T31", "heat_loss_pct", 10, "3.144%", 3.144, 3, "%", "result", "heat loss rate", "sum Q_loss_H/(HS1_H+HS2_H+CCHP_H)*100", "uses the faulty loss (DI-09)"),
    ("T32", "CCHP_C", 10, "7.934", 7.934, 3, "MW", "result", "CCHP cold output", "CCHP_C", ""),
]
FIELDS = ["id", "key", "page", "printed", "value", "decimals", "unit", "kind", "quantity", "source", "note"]
TARGETS = [dict(zip(FIELDS, t)) for t in _T]
for _t in TARGETS:
    _t["scoreable"] = _t["key"] != "loss_pct"
    _t["evidence"] = f"[P] PDF p.{_t['page']}"
TARGET_BY_KEY = {t["key"]: t for t in TARGETS}

# Alternative reading, scored separately and never inside the main denominator.
ALTERNATES = [dict(key="DS_P_alt", base="DS_P", printed="8.5276", value=8.5276, decimals=4, unit="MW",
                   evidence="[S] inferred misprint 8.9276 -> 8.5276 (legacy_outputs_report 5.4; critic C-01)")]

# Table E1 (PDF p.32): set-point echoes, listed separately; (device, printed, decimals, workspace source)
_E = ([(f"WT{i+1}", p, 2, ("WT", i, 1)) for i, p in enumerate([26.20, 0.44, 0.41, 0.54, 1.03])]
      + [(f"PV{i+1}", p, 3, ("PV", i, 1)) for i, p in enumerate(
          [0.372, 0.272, 0.308, 0.157, 0.061, 0.197, 0.149, 0.118, 0.019, 0.194, 0.482, 0.141, 0.096, 0.059, 0.551])]
      + [("CCHP_heat", 10, 0, ("CCHP_H", None, None)), ("P2G", 3, 0, ("P2G", 2, None))]
      + [(f"EB{i+1}", 0, 0, ("EB", i, 2)) for i in range(2)] + [(f"GB{i+1}", 0, 0, ("GB", i, 2)) for i in range(3)]
      + [(f"EC{i+1}", 0, 0, ("EC", i, 2)) for i in range(2)]
      + [(f"ES{i+1}", p, 1 if p == 0.5 else 0, ("ES", i, 1)) for i, p in enumerate([1, 0.5, 0, 0, 0, 0, -3])]
      + [(f"TS{i+1}", 0, 0, ("TS", i, 1)) for i in range(2)])
INPUT_ECHOES = [dict(id=f"E{k+1:02d}", device=d, printed=p, decimals=n, source=s, evidence="[P] PDF p.32 Table E1")
                for k, (d, p, n, s) in enumerate(_E)]

STATUSES = ("=", "=t", "~", "x")


def match_modes(x, value, decimals, slack=1e-9):
    """(round_ok, trunc_ok): x rounds to the printed value / x truncated toward zero equals the printed value."""
    u = 10.0 ** (-decimals)
    round_ok = abs(x - value) <= 0.5 * u * (1 + slack) + 1e-15
    t = math.copysign(math.floor(abs(x) / u + slack) * u, x)
    trunc_ok = abs(t - value) <= slack * u + 1e-15
    return round_ok, trunc_ok


def classify(x, value, decimals, slack=1e-9):
    """Return '=', '=t', '~', 'x' (see module docstring) or 'na' when x is None/NaN."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "na"
    round_ok, trunc_ok = match_modes(x, value, decimals, slack)
    if round_ok:
        return "="
    if trunc_ok:
        return "=t"
    if abs(x - value) <= 10.0 ** (-decimals) * (1 + slack) + 1e-15:
        return "~"
    return "x"


def load_ws(path):
    import scipy.io as sio
    return sio.loadmat(str(path), squeeze_me=True, struct_as_record=False)


def extract(W) -> dict:
    """Workspace values for every target key (None where not defined) plus convergence diagnostics."""
    E = W["E_results"]
    gen = np.asarray(E.gen, float)
    br = np.asarray(E.branch, float)
    bus = np.asarray(E.bus, float)
    V = bus[:, 7]
    Ts = np.asarray(W["Ts_H"], float)
    Tr = np.asarray(W["Tr_H"], float)
    act = np.ones_like(Ts, bool)
    act[[50, 103]] = Ts[[50, 103]] != 0
    f = lambda k: float(np.asarray(W[k], float).ravel()[0])
    heat_loss = float(np.sum(W["Q_loss_H"]))
    v = dict(
        load_P_excl_P2G=float(bus[:109, 2].sum()), load_Q=float(bus[:, 3].sum()),
        gas_load_excl_CCHP=float(np.sum(np.asarray(W["load_G"], float)[:98])),
        heat_load=float(np.sum(W["load_H"])), cold_load=float(np.sum(W["load_C"])),
        V_min=float(V.min()), V_max=float(V.max()),
        gasP_min=float(np.min(W["Pnode_G"])), gasP_max=float(np.max(W["Pnode_G"])),
        Ts_H_min=float(Ts[act].min()), Ts_H_max=float(Ts[act].max()),
        Tr_H_min=float(Tr[act].min()), Tr_H_max=float(Tr[act].max()),
        Ts_C_min=float(np.min(W["Ts_C"])), Ts_C_max=float(np.max(W["Ts_C"])),
        Tr_C_min=float(np.min(W["Tr_C"])), Tr_C_max=float(np.max(W["Tr_C"])),
        DS_P=float(gen[0, 1]), DS_Q=float(gen[0, 2]), CCHP_P=float(gen[1, 1]), CCHP_Q_absorbed=float(-gen[1, 2]),
        WT1_Q=float(gen[2, 2]),
        loss_P=float(np.sum(br[:, 13] + br[:, 15])), loss_Q=float(np.sum(br[:, 14] + br[:, 16])), loss_pct=None,
        GS1_G=f("GS1_G"), P2G_G=f("P2G_G"), CCHP_G=f("CCHP_G"), HS1_H=f("HS1_H"),
        heat_loss=heat_loss, heat_loss_pct=heat_loss / (f("HS1_H") + f("HS2_H") + f("CCHP_H")) * 100,
        CCHP_C=f("CCHP_C"),
    )
    diag = dict(Iter_C=int(f("Iter_C")), Iter_H=int(f("Iter_H")), Iter_G=int(f("Iter_G")),
                runpf_success=int(np.asarray(E.success).ravel()[0]),
                Tol_C=f("Tol_ERROR_C"), Tol_H=f("Tol_ERROR_H"), Tol_G=f("Tol_ERROR_G"),
                gen1_bus=int(gen[0, 0]), gen2_bus=int(gen[1, 0]), gen3_bus=int(gen[2, 0]))
    return {"values": v, "diag": diag}


def echo_values(W) -> dict:
    out = {}
    for e in INPUT_ECHOES:
        var, i, j = e["source"]
        a = np.asarray(W[var], float)
        out[e["device"]] = float(a.ravel()[0] if i is None else (a[i] if j is None else a[i, j]))
    return out


def score(values: dict) -> dict:
    """Per-item status and summary counts for the explicit denominators."""
    items = {}
    for t in TARGETS:
        x = values.get(t["key"])
        st = classify(x, t["value"], t["decimals"]) if t["scoreable"] else "na"
        ro, tr = match_modes(x, t["value"], t["decimals"]) if (t["scoreable"] and x is not None) else (False, False)
        items[t["key"]] = dict(x=x, status=st, round_ok=ro, trunc_ok=tr, delta=None if x is None else x - t["value"],
                               delta_units=None if x is None else (x - t["value"]) * 10 ** t["decimals"])
    alt = {}
    for a in ALTERNATES:
        x = values.get(a["base"])
        alt[a["key"]] = dict(x=x, status=classify(x, a["value"], a["decimals"]))
    return {"items": items, "alternates": alt, "summary": summarize(items)}


DENOMINATORS = {
    "D31_all_scoreable": lambda t: t["scoreable"],
    "D21_results": lambda t: t["scoreable"] and t["kind"] == "result",
}


def summarize(items: dict) -> dict:
    out = {}
    for name, sel in DENOMINATORS.items():
        keys = [t["key"] for t in TARGETS if sel(t)]
        c = {s: sum(items[k]["status"] == s for k in keys) for s in STATUSES}
        c["n"] = len(keys)
        c["match_round_or_trunc"] = c["="] + c["=t"]
        # rounding and truncation reported separately (an item can satisfy both)
        c["round_ok"] = sum(items[k]["round_ok"] for k in keys)
        c["trunc_ok"] = sum(items[k]["trunc_ok"] for k in keys)
        c["round_only"] = sum(items[k]["round_ok"] and not items[k]["trunc_ok"] for k in keys)
        c["trunc_only"] = sum(items[k]["trunc_ok"] and not items[k]["round_ok"] for k in keys)
        c["round_and_trunc"] = sum(items[k]["round_ok"] and items[k]["trunc_ok"] for k in keys)
        c["round_only_items"] = [k for k in keys if items[k]["round_ok"] and not items[k]["trunc_ok"]]
        c["x_items"] = [k for k in keys if items[k]["status"] == "x"]
        c["near_items"] = [k for k in keys if items[k]["status"] == "~"]
        c["trunc_items"] = [k for k in keys if items[k]["status"] == "=t"]
        out[name] = c
    return out


def score_echoes(W) -> dict:
    ev = echo_values(W)
    st = {e["device"]: classify(ev[e["device"]], float(e["printed"]), e["decimals"]) for e in INPUT_ECHOES}
    return {"values": ev, "status": st, "n": len(st), "n_eq": sum(s == "=" for s in st.values())}


# ---------------------------------------------------------------- figure level (digitized Fig. E1/E2 series)
# Same mapping as postprocess/ies134post/compare_paper.SERIES_SOURCE: series -> (array, 0-based column)
SERIES_SOURCE = {
    "V_pu": ("Results_E_bus", 1), "Va_deg": ("Results_E_bus", 2), "P_kPa": ("Results_G_node", 1),
    "Ts_H": ("Results_H_node", 1), "Tr_H": ("Results_H_node", 2), "Ts_C": ("Results_C_node", 1),
    "Tr_C": ("Results_C_node", 2), "P_from": ("Results_E_branch", 3), "P_to": ("Results_E_branch", 5),
    "P_loss": ("Results_E_branch", 7), "Q_from": ("Results_E_branch", 4), "Q_to": ("Results_E_branch", 6),
    "Q_loss": ("Results_E_branch", 8), "f_gas": ("Results_G_pipe", 3), "m_heat": ("Results_H_pipe", 3),
    "loss_heat_reported": ("Results_H_pipe", 4), "m_cold": ("Results_C_pipe", 3),
    "loss_cold_reported": ("Results_C_pipe", 4),
}


def read_digitized(points_csv, summary_csv) -> dict:
    """{(panel, series): dict(index, label, paper, ylim, unit)} from experiments/outputs/comparison CSVs."""
    rows = [r for r in csv.DictReader(l for l in open(points_csv, encoding="utf-8") if not l.startswith("#"))]
    lims = {}
    for r in csv.DictReader(l for l in open(summary_csv, encoding="utf-8") if not l.startswith("#")):
        lo, hi = r["ylim"].split("..")
        lims[(r["panel"], r["series"])] = (float(lo), float(hi), r["unit"])
    out = {}
    for r in rows:
        k = (r["panel"], r["series"])
        d = out.setdefault(k, dict(index=[], label=[], paper=[], ylim=lims[k][:2], unit=lims[k][2]))
        d["index"].append(int(r["index"]))
        d["label"].append(r["label"])
        d["paper"].append(float(r["paper_digitized"]))
    for d in out.values():
        d["index"] = np.asarray(d["index"])
        d["paper"] = np.asarray(d["paper"])
    return out


def figure_deviation(W, digitized: dict) -> dict:
    """max |paper - ws| per series over points whose ws value lies inside the panel y-limits (clipped excluded)."""
    out = {}
    for (panel, series), d in digitized.items():
        arr, col = SERIES_SOURCE[series]
        a = np.asarray(W[arr], float)[:, col][d["index"] - 1]
        lo, hi = d["ylim"]
        inside = (a >= lo - 1e-12) & (a <= hi + 1e-12)
        diff = np.abs(d["paper"] - a)
        di = diff[inside]
        j = int(np.argmax(np.where(inside, diff, -1))) if inside.any() else -1
        out[f"{panel}:{series}"] = dict(maxabs=float(di.max()) if di.size else float("nan"),
                                        meanabs=float(di.mean()) if di.size else float("nan"),
                                        argmax_label=d["label"][j] if j >= 0 else "",
                                        n=int(len(a)), n_clipped=int((~inside).sum()), unit=d["unit"])
    return out


def write_targets(out_dir):
    """canonical_paper_targets.json/.csv and input_echoes.csv."""
    out_dir = Path(out_dir)
    doc = dict(case="CASE-PAPER-5.1", paper_pdf_sha256=PAPER_PDF_SHA256,
               rule=__doc__.split("Rule")[1].split("Workspace quantities")[0].strip(),
               denominators={k: sum(sel(t) for t in TARGETS) for k, sel in DENOMINATORS.items()},
               targets=TARGETS, alternates=ALTERNATES,
               input_echoes=[{k: (list(v) if isinstance(v, tuple) else v) for k, v in e.items()} for e in INPUT_ECHOES])
    textio.write_json(out_dir / "canonical_paper_targets.json", doc)
    cols = FIELDS + ["scoreable", "evidence"]
    with open(out_dir / "canonical_paper_targets.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for t in TARGETS:
            w.writerow([t[c] for c in cols])
    with open(out_dir / "input_echoes.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "device", "printed", "decimals", "workspace_source", "evidence"])
        for e in INPUT_ECHOES:
            var, i, j = e["source"]
            src = var if i is None else (f"{var}({i+1})" if j is None else f"{var}({i+1},{j+1})")
            w.writerow([e["id"], e["device"], e["printed"], e["decimals"], src, e["evidence"]])
