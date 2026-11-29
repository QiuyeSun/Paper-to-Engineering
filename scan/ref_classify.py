"""Shared classification of ref-v1 results (scan/ref_summarize.py per run, scan/ref_census.py per year census).

census class (first match wins):
  CRASH / TIMEOUT             Octave exited non-zero / saved no workspace (per-run path), or CRASH rows (census)
  FAILED                      an engine guard fired (ref_flags.fail_reasons: *_NOT_CONVERGED, NONFINITE_*,
                              MATPOWER_FAIL, COLD_REVERSED_FLOW); never a silent state
  SILENT_BAD_STATE            the engine reported CONVERGED but a plausibility screen fails: heat T outside
                              [-5, 120] degC or cold T outside [-5, 12] at an active node, or (when the physical
                              heat accounting R09+R11 is on) the heat energy balance misses 0 by more than 0.05 MW
  CONVERGED_DERIVED_INPUT     solved, but the legacy DI-15/16 substitution changed a given power (validity
                              DERIVED_INPUT; patch M1516 off and HS2 = 0 or CCHP_H = 0)
  CONVERGED_DISPATCH_INVALID  solved, but the fixed dispatch is not admissible: HS1 < 0 (slack absorbing surplus
                              heat) or a heat/cold load node with net injection
  CONVERGED_VALID             solved and dispatch-admissible (heat/cold). This is NOT an operating-limit check.

outcome class (cases/gates_v1.yaml outcome_rules): CONVERGED_VALID rows split into OK and
OK_WITH_LIMIT_VIOLATIONS (an enforced T3 limit is violated); the other classes are kept.
Limits: T3 gates of kind 'limit' with enforcement 'enforce', read from cases/gates_v1.yaml; FALLBACK_LIMITS (the
gates_version 1.0.1 values) is used for any id or bound the file does not provide.
"""
import math
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATES = REPO / "cases" / "gates_v1.yaml"
HEAT_BAL_SCREEN_MW = 0.05
HEAT_T = (-5.0, 120.0)
COLD_T = (-5.0, 12.0)
FALLBACK_LIMITS = {          # id: (lo, hi) as in gates_v1.yaml 1.0.1 (enforcement: enforce)
    "T3-L-V": (0.95, 1.05), "T3-L-GASP": (200.0, 400.0), "T3-L-DS-S": (None, 63.0), "T3-L-GS1": (None, 8000.0),
    "T3-L-HS1": (None, 50.0), "T3-L-CCHP-P": (None, 20.0), "T3-L-WT1-Q": (-50.0, 50.0), "T3-L-EB-CAP": (0.0, 4.2),
}
NOT_IN_CENSUS = {"T3-L-EB-CAP": "EB electric input is not a census column (DC-EBM device cases only; EB = 0 in the "
                                "Demo and the dataset rows)"}


def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return v


def _bound(b):
    if b is None:
        return None
    try:
        return float(b)
    except (TypeError, ValueError):
        return "symbolic"


def enforced_limits(gates=None):
    """{gate id: (lo, hi)} for the enforced T3 limits, plus a list of notes on fallbacks used."""
    notes = []
    if gates is None:
        gates = load_gates()
    if gates is None:
        return dict(FALLBACK_LIMITS), ["gates file not readable: fallback limits of gates_version 1.0.1"]
    out = {}
    for g in gates.get("gates", []):
        if g.get("tier") != "T3" or g.get("kind") != "limit" or g.get("enforcement") != "enforce":
            continue
        b = g.get("bounds") or [None, None]
        lo, hi = (_bound(b[0]), _bound(b[1])) if len(b) == 2 else (None, None)
        fb = FALLBACK_LIMITS.get(g["id"], (None, None))
        if lo == "symbolic":
            lo = fb[0]
            notes.append(f"{g['id']}: symbolic lower bound, fallback {lo}")
        if hi == "symbolic":
            hi = fb[1]
            notes.append(f"{g['id']}: symbolic upper bound, fallback {hi}")
        out[g["id"]] = (lo, hi)
    if not out:
        notes.append("no enforced T3 limits in the gates file: fallback limits of gates_version 1.0.1")
        out = dict(FALLBACK_LIMITS)
    return out, notes


def load_gates(path=None):
    p = Path(path or os.environ.get("AI4R_GATES_FILE") or GATES)
    try:
        import yaml
        return yaml.safe_load(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - classification still works with the fallback limits
        return None


def _out(v, lo, hi):
    if not math.isfinite(v):
        return False
    return (lo is not None and v < lo) or (hi is not None and v > hi)


def limit_flags(vals: dict, limits: dict):
    """Violated enforced limits for one converged result. vals: census columns (V_min, V_max, gasP_min, gasP_max,
    DS_P, DS_Q, GS1_G, HS1_H, CCHP_E, WT1bus_Q). Returns (violated ids, not-evaluated ids)."""
    v = {k: fnum(x) for k, x in vals.items()}
    checks = {
        "T3-L-V": lambda lo, hi: _out(v.get("V_min", math.nan), lo, None) or _out(v.get("V_max", math.nan), None, hi),
        "T3-L-GASP": lambda lo, hi: _out(v.get("gasP_min", math.nan), lo, None) or _out(v.get("gasP_max", math.nan), None, hi),
        "T3-L-DS-S": lambda lo, hi: _out(math.hypot(v.get("DS_P", math.nan), v.get("DS_Q", math.nan)), lo, hi),
        "T3-L-GS1": lambda lo, hi: _out(v.get("GS1_G", math.nan), lo, hi),
        "T3-L-HS1": lambda lo, hi: _out(v.get("HS1_H", math.nan), lo, hi),
        "T3-L-CCHP-P": lambda lo, hi: _out(v.get("CCHP_E", math.nan), lo, hi),
        "T3-L-WT1-Q": lambda lo, hi: _out(v.get("WT1bus_Q", math.nan), lo, hi),
    }
    bad, skipped = [], []
    for gid, (lo, hi) in limits.items():
        fn = checks.get(gid)
        if fn is None:
            skipped.append(gid)
        elif fn(lo, hi):
            bad.append(gid)
    return bad, skipped


def classify(converged: bool, validity: str, heat_T_oob: float, cold_T_oob: float, heat_bal_resid: float,
             phys: bool, crashed=False) -> str:
    """Census class of one result (see module docstring)."""
    if crashed:
        return "CRASH"
    if not converged:
        return "FAILED"
    if fnum(heat_T_oob) > 0 or fnum(cold_T_oob) > 0:
        return "SILENT_BAD_STATE"
    if phys and not abs(fnum(heat_bal_resid)) <= HEAT_BAL_SCREEN_MW:
        return "SILENT_BAD_STATE"
    if validity == "DERIVED_INPUT":
        return "CONVERGED_DERIVED_INPUT"
    if validity == "DISPATCH_INVALID":
        return "CONVERGED_DISPATCH_INVALID"
    return "CONVERGED_VALID"


def screens_failed(heat_T_oob, cold_T_oob, heat_bal_resid, phys) -> list:
    out = []
    if fnum(heat_T_oob) > 0:
        out.append("heat_T")
    if fnum(cold_T_oob) > 0:
        out.append("cold_T")
    if phys and not abs(fnum(heat_bal_resid)) <= HEAT_BAL_SCREEN_MW:
        out.append("heat_balance")
    return out


VALIDITY_CODES = {0: "VALID", 1: "DISPATCH_INVALID", 2: "DERIVED_INPUT"}


def classify_census_row(x: dict, phys: bool) -> str:
    """Census class of one ref_v1_batch.m CSV row (status 0/1/2, validity -1/0/1/2)."""
    s = int(fnum(x.get("status")))
    if s == 2:
        return "CRASH"
    va = int(fnum(x.get("validity"))) if math.isfinite(fnum(x.get("validity"))) else -1
    return classify(s == 0, VALIDITY_CODES.get(va, ""), x.get("heat_T_oob"), x.get("cold_T_oob"),
                    x.get("heat_bal_resid"), phys)


def outcome(cls: str, violated: list) -> str:
    if cls == "CONVERGED_VALID":
        return "OK_WITH_LIMIT_VIOLATIONS" if violated else "OK"
    return cls


def phys_accounting(patches_on) -> bool:
    """True when the reported HS1 and losses follow the physical definitions (patches R09 and R11)."""
    return "R09" in patches_on and "R11" in patches_on
