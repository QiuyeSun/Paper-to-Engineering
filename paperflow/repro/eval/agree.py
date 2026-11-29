"""AGREE: S6 Tier A agreement of a candidate state with the trusted tight reference, through cases/s6/s6_policy.py.

    s6()                                  cases/s6/s6_policy.py as a module (loaded by path, as xval/policy.py does)
    tier_a_tolerances(policy) -> {quantity: tolerance entry}
    compare_states(cand, ref, tol_map, derived_c=None, derived_r=None) -> report
    agree_check(report, ...) -> check

Quantities (S6 names; Tier A of cases/s6/policy_v2.yaml, sha256 pinned in S6_TIER_A_SHA256): electric Vm el_Vm_pu
(1e-10 pu), Va el_Va_deg (1e-8 deg; canonical rad converted), heat/cold m heat_m_kg_s (1e-9, rel_floor 1), Ts/Tr
heat_Ts_K / heat_Tr_K (1e-9 K), gas p gas_p_MPa (1e-8 MPa; canonical kPa converted), derived quantities the pack
computes (el_slack_P_MW 1e-8, heat_slack_nodal_MW 1e-9, ...).  Quantities S6 has no Tier A entry for take the S9
policy threshold 'AGREE.<quantity>' (value = abs bound; 'AGREE.<quantity>.rel_floor' adds a floor): coupling_MW
(design default 1e-8 MW for the coupled Barry state), heat_p_Pa, gas_f_m3_h.  A policy threshold overrides S6.
Every element is judged by s6_policy.within and the state by s6_policy.gate_passes; NaN on either side fails.
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import Mapping, Optional

from ..api import parse_canonical_name
from . import rules as RU

REPO = Path(__file__).resolve().parents[3]
S6_DIR = REPO / "cases" / "s6"
S6_TIER_A_FILE = "policy_v2.yaml"
S6_TIER_A_SHA256 = "0295d6a267527ca077d37eae2ec8a8c5a3dc348e5b4ef1d9ef4392208327490f"
DESIGN_DEFAULTS = {"coupling_MW": {"abs": 1e-8}}

FIELD_QUANTITY = {
    ("electric", "Vm"): ("el_Vm_pu", 1.0), ("electric", "Va"): ("el_Va_deg", 180.0 / math.pi),
    ("heat", "m"): ("heat_m_kg_s", 1.0), ("heat", "Ts"): ("heat_Ts_K", 1.0), ("heat", "Tr"): ("heat_Tr_K", 1.0),
    ("heat", "p"): ("heat_p_Pa", 1.0),
    ("cold", "m"): ("heat_m_kg_s", 1.0), ("cold", "Ts"): ("heat_Ts_K", 1.0), ("cold", "Tr"): ("heat_Tr_K", 1.0),
    ("cold", "p"): ("heat_p_Pa", 1.0),
    ("gas", "p"): ("gas_p_MPa", 1e-3), ("gas", "f"): ("gas_f_m3_h", 1.0),
    ("coupling", "P_MW"): ("coupling_MW", 1.0), ("coupling", "Phi_MW"): ("coupling_MW", 1.0),
}
_S6 = None
_TIER_A: dict = {}


class S6PinMismatch(RuntimeError):
    pass


def s6():
    global _S6
    if _S6 is None:
        spec = importlib.util.spec_from_file_location("ai4r_s9_eval_s6_policy", S6_DIR / "s6_policy.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _S6 = mod
    return _S6


def s6_tier_a() -> dict:
    if not _TIER_A:
        p = S6_DIR / S6_TIER_A_FILE
        h = s6().policy_sha256(p)
        if h != S6_TIER_A_SHA256:
            raise S6PinMismatch(f"{p} sha256 {h} != pinned {S6_TIER_A_SHA256}")
        _TIER_A.update({k: dict(v) for k, v in s6().load_policy(p)["tiers"]["A"]["tolerances"].items()})
    return {k: dict(v) for k, v in _TIER_A.items()}


def tier_a_tolerances(policy: Optional[Mapping], state: Optional[str] = None) -> dict:
    """{quantity: {abs, rel_floor?}}: design defaults, then S6 Tier A, then the policy's 'AGREE.<quantity>'
    thresholds, then (INTEG) 'AGREE.<state>.<quantity>' for the given state (a registered per-state analogue, e.g.
    the coupled Barry state); names registered for other states are ignored."""
    tol = {**{k: dict(v) for k, v in DESIGN_DEFAULTS.items()}, **s6_tier_a()}
    reg = RU.thresholds_of(policy, "AGREE")
    states = {s.get("id") for s in ((policy or {}).get("states") or [])}

    def put(name, v):
        ent = {"abs": float(v)}
        if f"{name}.rel_floor" in reg:
            ent["rel_floor"] = float(reg[f"{name}.rel_floor"])
        return ent
    for name, v in reg.items():
        if name.endswith(".rel_floor") or name.split(".", 1)[0] in states:
            continue
        tol[name] = put(name, v)
    if state:
        for name, v in reg.items():
            if name.startswith(state + ".") and not name.endswith(".rel_floor"):
                ent = {"abs": float(v)}
                if f"{name}.rel_floor" in reg:
                    ent["rel_floor"] = float(reg[f"{name}.rel_floor"])
                tol[name[len(state) + 1:]] = ent
    return tol


def quantity_of(name: str):
    p = parse_canonical_name(name)
    if p is None:
        return None, 1.0
    return FIELD_QUANTITY.get((p[0], p[1]), (None, 1.0))


def compare_states(cand, ref, tol_map: Mapping, derived_c: Optional[Mapping] = None,
                   derived_r: Optional[Mapping] = None) -> dict:
    """Element-wise Tier A comparison of every reference component that has a tolerance."""
    S = s6()
    eng: dict = {}
    rf: dict = {}
    names: dict = {}
    missing, uncompared = [], set()
    for name in (ref.names() if ref is not None else []):
        q, fac = quantity_of(name)
        if q is None or q not in tol_map:
            uncompared.add(q or name)
            continue
        r = ref.get(name)
        if r is None or (isinstance(r, float) and math.isnan(r)):
            continue
        try:
            c = cand.get(name) if cand is not None else math.nan
        except Exception:  # noqa: BLE001 - the candidate state lacks the component
            missing.append(name)
            c = math.nan
        eng.setdefault(q, []).append(c * fac)
        rf.setdefault(q, []).append(r * fac)
        names.setdefault(q, []).append(name)
    for q, r in sorted((derived_r or {}).items()):
        if q not in tol_map:
            uncompared.add(q)
            continue
        c = (derived_c or {}).get(q, math.nan)
        eng.setdefault(q, []).append(float(c))
        rf.setdefault(q, []).append(float(r))
        names.setdefault(q, []).append(q)
    worst, max_ratio, per_q = None, 0.0, {}
    for q in sorted(eng):
        tol = tol_map[q]
        qmax, qratio = 0.0, 0.0
        for nm, c, r in zip(names[q], eng[q], rf[q]):
            ok = math.isfinite(c) and math.isfinite(r)
            d = abs(c - r) if ok else math.inf
            b = S.bound(tol, r) if math.isfinite(r) else 0.0
            ratio = d / b if b > 0 else (0.0 if d == 0 else math.inf)
            if ratio > qratio:
                qratio = ratio
            qmax = max(qmax, d)
            if ratio >= max_ratio:
                max_ratio, worst = ratio, {"name": nm, "quantity": q, "deviation": d, "bound": b}
        per_q[q] = {"n": len(eng[q]), "max_abs": qmax, "max_ratio": qratio}
    ok = bool(eng) and not missing and S.gate_passes({q: tol_map[q] for q in eng}, eng, rf)
    return {"ok": ok, "compared": sum(len(v) for v in eng.values()), "max_ratio": max_ratio, "worst": worst,
            "per_quantity": per_q, "missing": missing[:20], "uncompared": sorted(str(u) for u in uncompared)}


def agree_check(rep: Optional[Mapping], *, entry, state, binding, evidence, cid: str = "AGREE",
                tier: str = "AGREE", t_passed: Optional[bool] = None, error: Optional[str] = None) -> dict:
    if rep is None:
        return RU.check(cid, tier, "NA" if not error else "FAIL", state=state, entry=entry, binding=binding,
                        label=error or "NO_REFERENCE", evidence=evidence)
    if not rep["compared"]:
        return RU.check(cid, tier, "NA", state=state, entry=entry, binding=binding, label="NOTHING_COMPARED",
                        evidence=evidence, detail=rep)
    ok = rep["ok"]
    label = None
    if not ok:
        label = "MISSING_COMPONENTS" if rep["missing"] else ("ALTERNATE_SOLUTION" if t_passed else "DISAGREES")
    return RU.check(cid, tier, "PASS" if ok else "FAIL", state=state, entry=entry, binding=binding,
                    value=rep["max_ratio"], threshold=1.0, label=label, evidence=evidence,
                    detail={k: rep[k] for k in ("compared", "worst", "per_quantity", "missing", "uncompared")})


def moved(a, b, tol_map: Mapping) -> float:
    """max over compared components of |a - b| / Tier A bound (> 1: the state moved beyond agreement noise)."""
    rep = compare_states(a, b, tol_map)
    return rep["max_ratio"]
