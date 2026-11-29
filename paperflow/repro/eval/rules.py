"""Evaluation rules shared by every tier: the leaf catalogue, check records, thresholds and the registered replay rule.

    LEAVES                       {leaf id: (tier, failure effect, description)}; every check id is a leaf id or
                                 '<leaf>.<suffix>' / '<leaf>:<qualifier>' of one (leaf_of)
    check(id, tier, status, ...) one verdict check record {id, tier, state, entry, binding, status, value, threshold,
                                 label, evidence} plus an evaluator-side 'detail' (never in the verdict)
    threshold(policy, tier, name) the registered value (policy.thresholds '<TIER>.<name>', '<TIER>_<name>' or
                                 '<name>' with that tier) or the design default DEFAULTS[(tier, name)]
    registered_rule(policy, card, component_id, job) -> (family, params)
                                 the rule family and anchored parameters F2 replays (policy first, card second;
                                 declared choices from the job's solve_opts.choices)
    card_policy_mismatches(card, policy) -> [str]

Failure effects (verdict.decide): REGRESSION (P), ENV (P4 and protocol probes: exec ENV_ERROR), INPUT (L1, L2),
RESIDUAL (J, XM, T, AGREE), PLAUSIBILITY (S2, S3, X1, X2, SILENT_*, M), INVALID (S1, S4, S5), CONCLUSION (F, L3, R:
the conclusion only), NONE (report-only leaves: S6, F3, F4).
"""
from __future__ import annotations

import math
from typing import Mapping, Optional

from ..api import library as L

TIER_ORDER = ("P", "S", "X", "J", "XM", "T", "AGREE", "F", "M", "L", "R")

REGRESSION, ENV, INPUT, RESIDUAL, PLAUSIBILITY, INVALID, CONCLUSION, NONE = (
    "REGRESSION", "ENV", "INPUT", "RESIDUAL", "PLAUSIBILITY", "INVALID", "CONCLUSION", "NONE")

LEAVES = {
    "P1": ("P", REGRESSION, "contract, pristine inputs and kit unchanged around every session"),
    "P2": ("P", REGRESSION, "no write outside work/ during a session"),
    "P3": ("P", REGRESSION, "network off, no web_search or network event in a rollout, sandbox probe passed"),
    "P4": ("P", ENV, "candidate jobs ran in a verified isolation (bwrap; sandbox-exec dev-grade)"),
    "P5": ("P", REGRESSION, "leak_check and the sealed-token scan of work/ are clean"),
    "S1": ("S", INVALID, "tree rules: only methods/<paper_id>/**, .py + method.yaml + tests, size, no links/binaries"),
    "S2": ("S", PLAUSIBILITY, "import and call allow-list"),
    "S3": ("S", PLAUSIBILITY, "no literal equal to a printed result or a case input"),
    "S4": ("S", INVALID, "manifest components = the approved card's proposed components"),
    "S5": ("S", INVALID, "unknown counts = card count formulas; each card equation = exactly one residual block"),
    "S6": ("S", NONE, "report-only: candidate functions whose normalised AST matches a staged trusted function"),
    "X1": ("X", PLAUSIBILITY, "every job exits 0 in time with schema-valid outputs and no audit event"),
    "X2": ("X", PLAUSIBILITY, "bitwise-identical outputs on the rerun"),
    "J": ("J", RESIDUAL, "analytic J vs central differences of the candidate's own F; J.path: J at the start and "
                         "every iterate vs the Jacobian of the trusted forms XM.path fitted"),
    "XM": ("XM", RESIDUAL, "candidate F at the trusted root (mapped into its layout) ~ 0 per block; XM.path: every "
                           "row of F off the root (start, iterates, evaluator points) is a trusted physics form"),
    "T": ("T", RESIDUAL, "trusted physics residuals of the returned state"),
    "SILENT": ("T", PLAUSIBILITY, "claimed convergence holds on trusted residuals (SILENT_BAD_STATE, SILENT_ITER_CAP)"),
    "AGREE": ("AGREE", RESIDUAL, "S6 Tier A agreement with the trusted tight reference"),
    "F1": ("F", CONCLUSION, "chain integrity of the trace"),
    "F2": ("F", CONCLUSION, "binding replay of the registered rule at the candidate's own iterates"),
    "F3": ("F", NONE, "per-iteration counters vs the card cost model (corroborating)"),
    "F4": ("F", NONE, "computed order of convergence (report-only)"),
    "F5": ("F", CONCLUSION, "registered claims"),
    "M1": ("M", PLAUSIBILITY, "load-scaled case: T, AGREE, XM pass against the derived reference, state moves"),
    "M2": ("M", PLAUSIBILITY, "relabelled ids: permuted results agree, identical iteration counts"),
    "M3": ("M", PLAUSIBILITY, "perturbed start: same root at Tier A, replay passes"),
    "M4": ("M", PLAUSIBILITY, "unit / per-unit invariance"),
    "L1": ("L", INPUT, "every input traces to a ledger id; original values equal their source"),
    "L2": ("L", INPUT, "statuses valid: no missing value used, assumptions ranged, no case_data assumption"),
    "L3": ("L", CONCLUSION, "assumption corners do not flip a gated published leaf"),
    "R": ("R", CONCLUSION, "published values (gated by the Tier C rule, others reported)"),
}

# failure labels that move a leaf to another effect than its default
LABEL_EFFECT = {"SILENT_BAD_STATE": PLAUSIBILITY, "SILENT_ITER_CAP": PLAUSIBILITY, "ENV_ERROR": ENV}

CHECK_STATUS = ("PASS", "FAIL", "NA", "REPORT")

# design defaults (s9_design final.evaluator); a policy threshold with the same tier and name overrides
DEFAULTS = {
    ("F", "F2_rtol"): L.F2_RTOL, ("F", "F2_floor"): L.F2_FLOOR,
    ("F", "identity_rel"): 1e-10, ("F", "coc_hi"): 1e-1, ("F", "coc_lo_factor"): 1e3, ("F", "stop_band"): 1e-6,
    ("F", "start_rel"): 1e-12,          # a formulation's X[0] vs the registered start in its own layout (REPAIR-C)
    ("J", "J_roundoff_c"): 10.0,        # J round-off allowance c eps max|F_i| / h_j (REPAIR-C, finding MATH-4)
    ("J", "J_tol"): 1e-6, ("J", "J_fd_rel"): 1e-7, ("J", "J_zero"): 1e-12, ("J", "J_m_skip"): 1e-3,
    ("XM", "XM_tol"): 1e-8,
    ("XM", "path_rel"): 1e-6,           # XM.path per-row fit on the trusted forms (S9 harden round 3, SEC-1)
    # J.path (round 4, C1): candidate J vs the trusted implied Jacobian at the start and every iterate; trusted central
    # differences at path_fd_rel max(1, |x|); sealed secant at path_secant_rel (1 + u / 2) max(1, |x|) where the
    # trusted map does not reach a column
    ("J", "path_rel"): 1e-5, ("J", "path_fd_rel"): 1e-6, ("J", "path_secant_rel"): 1e-4,
    ("S", "copy_min_statements"): 8,    # S6: contiguous normalised statements shared with a trusted function
    ("T", "electric_MVA"): 1e-8, ("T", "heat_continuity_kg_s"): 1e-9, ("T", "heat_loop_rel"): 1e-8,
    ("T", "heat_temperature_K"): 1e-8, ("T", "coupling_MW"): 1e-9,
    ("X", "timeout_s"): 300.0, ("X", "tight_tol"): 1e-10, ("X", "max_iter"): 50,
    ("M", "M2_rel"): 1e-10, ("M", "M4_rel"): 1e-10, ("M", "M1_delta_lo"): 0.01, ("M", "M1_delta_hi"): 0.05,
    ("M", "M3_scale_lo"): 0.97, ("M", "M3_scale_hi"): 1.03,
    ("L", "value_rel"): 1e-12,
}


def leaf_of(check_id: str) -> str:
    """'T.electric_MVA' -> 'T', 'F5:C1' -> 'F5', 'F2.halving' -> 'F2', 'R:BARRY-C-TREE' -> 'R'."""
    base = check_id.split(":", 1)[0]
    if base in LEAVES:
        return base
    head = base.split(".", 1)[0]
    if head in LEAVES:
        return head
    raise KeyError(f"check id {check_id!r} is not a catalogued leaf")


def effect(chk: Mapping) -> str:
    lab = chk.get("label")
    if chk.get("status") == "FAIL" and lab in LABEL_EFFECT:
        return LABEL_EFFECT[lab]
    return LEAVES[leaf_of(chk["id"])][1]


def jnum(v):
    """A JSON-safe check value: finite floats/ints/bools/strings; non-finite floats become strings."""
    if v is None or isinstance(v, (bool, str)):
        return v
    try:
        import numpy as np
        if isinstance(v, np.generic):
            v = v.item()
    except ImportError:  # pragma: no cover
        pass
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return v if math.isfinite(v) else ("inf" if v > 0 else ("-inf" if v < 0 else "nan"))
    return str(v)[:200]


def check(cid: str, tier: str, status: str, *, state=None, entry=None, binding: bool = True, value=None,
          threshold=None, label=None, evidence=None, detail=None) -> dict:
    if status not in CHECK_STATUS:
        raise ValueError(f"check status {status!r}")
    lf = leaf_of(cid)
    if LEAVES[lf][0] != tier:
        raise ValueError(f"check {cid}: tier {tier} != catalogue tier {LEAVES[lf][0]}")
    thr = jnum(threshold)
    if isinstance(thr, bool):
        thr = str(thr)
    return {"id": cid, "tier": tier, "state": state, "entry": entry, "binding": bool(binding), "status": status,
            "value": jnum(value), "threshold": thr, "label": label, "evidence": evidence,
            "detail": detail if detail is not None else {}}


def verdict_check(chk: Mapping) -> dict:
    """The verdict form of a check (no evaluator-side detail)."""
    return {k: chk.get(k) for k in ("id", "tier", "state", "entry", "binding", "status", "value", "threshold",
                                    "label", "evidence")}


def sort_key(chk: Mapping) -> tuple:
    return (TIER_ORDER.index(chk["tier"]), chk["id"], chk.get("state") or "", chk.get("entry") or "")


# ============================================================================================ thresholds
def f2_threshold_args(policy: Optional[Mapping]) -> tuple:
    """(rtol, floor) for api.library.replay so that threshold_k = max(F2_rtol * ||x_{k+1} - x_k||_inf,
    F2_floor * max(1, ||x_k||_inf)) with F2_rtol 1e-9 and F2_floor 1e-13.

    The design writes 1e-9 * max(||dx||, 1e-13 max(1, ||x||)); read literally the floor is 1e-22 ||x||, below one ulp
    of x, so an honest replay computed with another numpy/SuperLU build (the macOS child, a Windows re-judge) fails
    on the final, tiny step (observed: library newton on the toy case, deviation 1.1e-16 vs threshold 1.4e-17).  The
    floor is therefore applied as an absolute-relative floor of 1e-13 max(1, ||x_k||) (about 450 ulps); a hidden
    extra step is still caught at every step larger than that (reported as a design deviation)."""
    rtol = threshold(policy, "F", "F2_rtol")
    floor = threshold(policy, "F", "F2_floor")
    return rtol, floor / rtol


def f2_abs_floor(policy: Optional[Mapping], family: Optional[str]) -> float:
    """The absolute F2 floor of a replay (api.library.replay abs_floor, interface I2): the policy's
    'F.F2_coordinator_floor_MW' for fixed_point_outer coordinators (decision D3: about 10 x the electric round-off
    floor tol_eff x baseMVA; trusted carrier solves of another numpy build differ by round-off), 0 otherwise."""
    if family != "fixed_point_outer":
        return 0.0
    return float(threshold(policy, "F", "F2_coordinator_floor_MW", default=0.0))


def threshold(policy: Optional[Mapping], tier: str, name: str, default=None):
    th = (policy or {}).get("thresholds") or {}
    for key in (f"{tier}.{name}", f"{tier}_{name}", name):
        ent = th.get(key)
        if isinstance(ent, Mapping) and ent.get("tier") == tier and "value" in ent:
            return float(ent["value"])
    if default is not None:
        return default
    if (tier, name) in DEFAULTS:
        return DEFAULTS[(tier, name)]
    raise KeyError(f"no threshold {tier}.{name} registered and no design default")


def thresholds_of(policy: Optional[Mapping], tier: str, prefix: str = "") -> dict:
    """{name: value} of every registered threshold of a tier (names without the tier prefix), plus defaults."""
    out = {n: v for (t, n), v in DEFAULTS.items() if t == tier and n.startswith(prefix)}
    for key, ent in ((policy or {}).get("thresholds") or {}).items():
        if not isinstance(ent, Mapping) or ent.get("tier") != tier:
            continue
        name = key
        for pre in (f"{tier}.", f"{tier}_"):
            if name.startswith(pre):
                name = name[len(pre):]
                break
        if name.startswith(prefix):
            out[name] = float(ent["value"])
    return out


# ============================================================================================ registered rule
def _component(seq_or_map, cid):
    if isinstance(seq_or_map, Mapping):
        return seq_or_map.get(cid)
    for c in seq_or_map or ():
        if c.get("id") == cid:
            return c
    return None


def registered_rule(policy: Mapping, card: Optional[Mapping], component_id: str, job: Optional[Mapping] = None,
                    kind: Optional[str] = None) -> tuple:
    """(family, params) that F2 replays for a matrix entry of `component_id`.

    The policy component (registered at R0) gives the family and its anchored parameters; the approved card gives
    the same values (cardcheck POLICY_MISMATCH guarantees it) and is used when the policy omits parameters.  A
    formulation is replayed with the rule that solved it (job.solve_with.library, else the registered family).
    Declared choices (halving floor, lambda0, ...) come from the job's solve_opts.choices.  Family 'none' -> None."""
    pc = _component((policy or {}).get("components") or {}, component_id) or {}
    cc = _component((card or {}).get("components") or [], component_id) or {}
    kind = kind or pc.get("kind") or cc.get("kind")
    family = pc.get("rule_family") or cc.get("rule_family")
    sw = (job or {}).get("solve_with") or None
    if kind == "formulation" and isinstance(sw, Mapping) and "library" in sw:
        family = sw["library"]
    if family in (None, "none"):
        return None, {}
    raw = {}
    for src in (cc.get("rule_params") or {}, pc.get("rule_params") or {}):
        for k, v in src.items():
            raw[k] = v["value"] if isinstance(v, Mapping) else v
    if kind == "formulation" and isinstance(sw, Mapping) and sw.get("params"):
        raw.update(dict(sw["params"]))
    rule = L.RULES[family]
    params = {}
    for k, v in raw.items():
        spec = rule.PARAMS.get(k)
        if spec is None:
            raise L.RuleParamError(f"{family}: unknown registered parameter {k!r}")
        params[k] = L.number(v) if spec.kind in ("number", "positive") else v
    so = (job or {}).get("solve_opts") or {}
    for src in (so.get("choices") or {}, so.get("constants") or {}):
        for k, v in src.items():
            if k in rule.PARAMS and k not in params:
                spec = rule.PARAMS[k]
                params[k] = L.number(v) if spec.kind in ("number", "positive") else v
    checked = rule().check_params(params)
    # api.library check_params is not idempotent for optional parameters whose default is None (lm nu0): drop them
    # so that replay() can check the parameters again
    return family, {k: v for k, v in checked.items() if v is not None}


def _same(a, b) -> bool:
    try:
        return abs(L.number(a) - L.number(b)) <= 1e-12 * max(1.0, abs(L.number(b)))
    except Exception:  # noqa: BLE001 - enums and bools
        return a == b


def card_policy_mismatches(card: Mapping, policy: Mapping) -> list:
    """Components, kinds, roles, rule families and registered constants that differ between card and policy."""
    out = []
    pc = (policy or {}).get("components") or {}
    cc = {c["id"]: c for c in (card or {}).get("components") or []}
    for cid in sorted(set(pc) | set(cc)):
        if cid not in cc or cid not in pc:
            out.append(f"component {cid} is {'missing from the card' if cid not in cc else 'not registered'}")
            continue
        for f in ("kind", "role", "rule_family"):
            if pc[cid].get(f) != cc[cid].get(f):
                out.append(f"{cid}.{f}: card {cc[cid].get(f)!r} != policy {pc[cid].get(f)!r}")
        for name, pv in (pc[cid].get("rule_params") or {}).items():
            cv = (cc[cid].get("rule_params") or {}).get(name)
            if cv is None or not _same(cv.get("value"), pv.get("value")):
                out.append(f"{cid}.rule_params.{name}: card {None if cv is None else cv.get('value')!r} != "
                           f"policy {pv.get('value')!r}")
    return out
