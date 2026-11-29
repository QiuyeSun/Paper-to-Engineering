"""The verdict: the decision table into the three status fields of ies134/research/spec.py, and deterministic bytes.

    decide(checks, *, target, evaluable, claims=(), revealed=False, missing=(), method_defect=False,
           ies134_labels=(), exec_override=None) -> Decision(exec_status, validation_status, conclusion, reasons,
                                                            qualifier)
    assemble(meta, checks, decision, claims, published, exports=()) -> verdict dict (ai4r-s9-verdict/1)
    verdict_bytes(verdict) -> bytes      sorted keys, fixed layout, no wall times: identical across same-host reruns
    write_checks(path, checks)           eval/r<k>/checks.jsonl (with the evaluator-side detail)
    core(verdict) -> dict                the verdict without host and isolation (cross-host / trusted-only compare)

exec_status: ENV_ERROR (a binding ENV leaf failed: isolation unavailable, a failed sandbox probe, a harness error
exit 2/5) > TIMEOUT > CRASH (a binding job timed out / crashed) > BUDGET_STOP (exec_override from the runner) >
COMPLETED.
validation_status, first match (only binding leaves decide): exec ENV_ERROR -> NOT_EVALUATED; FAIL_REGRESSION (P);
INPUT_INVALID (L1, L2); FAIL_RESIDUAL (J, XM, T, AGREE); FAIL_PLAUSIBILITY (S2, S3, X1, X2, SILENT_*, M);
NOT_EVALUATED (S1, S4, S5, or no evaluable state); otherwise PASS.
conclusion (null unless PASS).  Original target, first match: REPRODUCTION_INCOMPLETE (a binding F1/F2 leaf fails,
a proposed component is missing, or needed data are missing) > ASSUMPTION_SENSITIVE (L3, or a binding claim whose
decision flips across counting rules: the policies' claim_flip) > DISCREPANCY_DOCUMENTED (a gated R leaf fails while
F passes) > NEGATIVE (a claim is contradicted) > METHOD_DEFECT_FOUND (registered as-printed vs repaired pair) >
REPRODUCTION_INCOMPLETE (a binding claim is neither SUPPORTED nor NEGATIVE: SUPPORTED needs every registered claim;
S9 harden REPAIR-C, finding MATH-2; claims decided by the R tier carry binding False) > SUPPORTED, qualified
'method-faithful, no blind published evidence' when no gated blind value passed.  IES134 target: the mechanical
policy labels (DEGENERATE, METHOD_NOT_APPLICABLE) > INCONCLUSIVE (F1/F2 fail) > NEGATIVE > SUPPORTED (every
evaluable claim) > NO_ADVANTAGE > INCONCLUSIVE.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from .. import schema as S
from . import rules as RU

QUALIFIER_NO_BLIND = "method-faithful, no blind published evidence"
QUALIFIER_PRE_REVEAL = "pre-reveal verdict: published values not yet compared (R tier pending)"


@dataclass
class Decision:
    exec_status: str
    validation_status: str
    conclusion: Optional[str]
    reasons: list = field(default_factory=list)
    qualifier: Optional[str] = None


def _fails(checks, effect) -> list:
    return [c for c in checks if c["binding"] and c["status"] == "FAIL" and RU.effect(c) == effect]


def _reason(c) -> str:
    where = "/".join(x for x in (c.get("state"), c.get("entry")) if x)
    return f"{c['id']} {c['status']}" + (f" ({c['label']})" if c.get("label") else "") + (f" @ {where}" if where else "")


def decide(checks, *, target: str = "original", evaluable: bool = True, claims=(), revealed: bool = False,
           missing=(), method_defect: bool = False, ies134_labels=(), exec_override: Optional[str] = None) -> Decision:
    checks = list(checks)
    reasons = []
    env = _fails(checks, RU.ENV)
    x1 = [c for c in checks if c["binding"] and c["id"] == "X1" and c["status"] == "FAIL"]
    if env or any(c.get("label") == "HARNESS_ERROR" for c in x1):
        ex = "ENV_ERROR"
    elif any(c.get("label") == "TIMEOUT" for c in x1):
        ex = "TIMEOUT"
    elif any(c.get("label") == "CRASH" for c in x1):
        ex = "CRASH"
    elif exec_override:
        ex = exec_override
    else:
        ex = "COMPLETED"
    order = (("FAIL_REGRESSION", RU.REGRESSION), ("INPUT_INVALID", RU.INPUT), ("FAIL_RESIDUAL", RU.RESIDUAL),
             ("FAIL_PLAUSIBILITY", RU.PLAUSIBILITY), ("NOT_EVALUATED", RU.INVALID))
    val = None
    if ex == "ENV_ERROR":
        val = "NOT_EVALUATED"
        reasons += [_reason(c) for c in env + [c for c in x1 if c.get("label") == "HARNESS_ERROR"]][:10]
    else:
        for status, eff in order:
            f = _fails(checks, eff)
            if f:
                val = status
                reasons += [_reason(c) for c in f][:10]
                break
    if val is None and not evaluable:
        val = "NOT_EVALUATED"
        reasons.append("no evaluable state")
    if val is None:
        val = "PASS"
    if val != "PASS":
        return Decision(ex, val, None, reasons)
    claims = list(claims)
    f12 = [c for c in checks if c["binding"] and c["status"] == "FAIL" and RU.leaf_of(c["id"]) in ("F1", "F2")]
    qualifier = None
    if target == "ies134":
        labels = [l for l in ies134_labels if l]
        concl = None
        for lab in ("DEGENERATE", "METHOD_NOT_APPLICABLE"):
            if labels and all(l == lab for l in labels):
                concl = lab
                reasons.append(f"policy rule: {lab}")
                break
        if concl is None and f12:
            concl = "INCONCLUSIVE"
            reasons += [_reason(c) for c in f12][:5]
        cl = [c["conclusion"] for c in claims if c["conclusion"] not in (None, "DEGENERATE", "METHOD_NOT_APPLICABLE")]
        if concl is None:
            if any(c == "NEGATIVE" for c in cl):
                concl = "NEGATIVE"
            elif cl and all(c == "SUPPORTED" for c in cl):
                concl = "SUPPORTED"
            elif cl and all(c in ("SUPPORTED", "NO_ADVANTAGE") for c in cl):
                concl = "NO_ADVANTAGE"
            elif not cl and labels:
                concl = labels[0]
                reasons.append(f"policy rule: {concl} (first registered label of {', '.join(labels)})"[:300])
            else:
                concl = "INCONCLUSIVE"
        return Decision(ex, val, concl, reasons)
    rfail = [c for c in checks if c["tier"] == "R" and c["binding"] and c["status"] == "FAIL"]
    l3 = [c for c in checks if c["id"] == "L3" and c["status"] == "FAIL"]
    bclaims = [c for c in claims if c.get("binding", True) is not False]
    flips = [c for c in bclaims if c["conclusion"] == "ASSUMPTION_SENSITIVE"]
    undecided = [c for c in bclaims if c["conclusion"] not in ("SUPPORTED", "NEGATIVE", "ASSUMPTION_SENSITIVE")]
    if f12 or missing:
        concl = "REPRODUCTION_INCOMPLETE"
        reasons += [_reason(c) for c in f12][:5] + [f"missing: {m}" for m in list(missing)[:5]]
    elif l3 or flips:
        concl = "ASSUMPTION_SENSITIVE"
        reasons += [_reason(c) for c in l3] + [f"claim {c['id']} ASSUMPTION_SENSITIVE" for c in flips]
    elif rfail:
        concl = "DISCREPANCY_DOCUMENTED"
        reasons += [_reason(c) for c in rfail][:5]
    elif any(c["conclusion"] == "NEGATIVE" for c in claims):
        concl = "NEGATIVE"
        reasons += [f"claim {c['id']} NEGATIVE" for c in claims if c["conclusion"] == "NEGATIVE"]
    elif method_defect:
        concl = "METHOD_DEFECT_FOUND"
    elif undecided:
        concl = "REPRODUCTION_INCOMPLETE"
        reasons += [f"claim {c['id']} {c['conclusion']}: SUPPORTED needs every registered claim" for c in undecided]
    else:
        concl = "SUPPORTED"
        blind = [c for c in checks if c["tier"] == "R" and c["binding"] and c["status"] == "PASS"
                 and c.get("label") == "blind"]
        if not revealed:
            qualifier = QUALIFIER_PRE_REVEAL
        elif not blind:
            qualifier = QUALIFIER_NO_BLIND
    if not revealed:
        reasons.append("R tier and L3 pending the reveal")
    return Decision(ex, val, concl, reasons, qualifier)


VERDICT_FIELDS = ("paper_id", "run_id", "round", "target", "candidate_digest", "card_sha256", "ledger_sha256",
                  "policy_sha256", "kit_sha256", "evaluator_sha256", "inputs_sha256", "assumption_set", "host",
                  "isolation", "capability")


# written when the verdict schema declares them (S9 harden round 2, Q6: the evaluator's tree digest next to
# candidate_digest = sha256(SHA256SUMS); the schema edit is the schema owner's)
OPTIONAL_FIELDS = ("tree_digest",)


def schema_fields() -> set:
    try:
        return set((S.load("verdict").get("properties") or {}))
    except Exception:  # noqa: BLE001 - an unreadable schema: only the required fields
        return set()


def assemble(meta: Mapping, checks, decision: Decision, claims=(), published=(), exports=()) -> dict:
    v = {"schema": "ai4r-s9-verdict/1"}
    for k in VERDICT_FIELDS:
        v[k] = meta[k]
    declared = schema_fields()
    for k in OPTIONAL_FIELDS:
        if meta.get(k) is not None and k in declared:
            v[k] = meta[k]
    v.update({"exec_status": decision.exec_status, "validation_status": decision.validation_status,
              "conclusion": decision.conclusion if decision.validation_status == "PASS" else None,
              "reasons": [str(r)[:300] for r in decision.reasons],
              "claims": sorted(({"id": c["id"], "conclusion": c["conclusion"],
                                 "evidence": [str(e)[:300] for e in c.get("evidence", [])]} for c in claims),
                               key=lambda c: c["id"]),
              "checks": [RU.verdict_check(c) for c in sorted(checks, key=RU.sort_key)],
              "published": sorted((dict(p) for p in published), key=lambda p: p["id"]),
              "exports": sorted((dict(e) for e in exports), key=lambda e: e["name"]),
              "qualifier": decision.qualifier})
    errs = S.validate(v, "verdict")
    if errs:
        raise ValueError("verdict does not validate: " + "; ".join(errs[:5]))
    return v


def verdict_bytes(v: Mapping) -> bytes:
    return (json.dumps(v, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def core(v: Mapping) -> dict:
    return {k: val for k, val in v.items() if k not in ("host", "isolation")}


def write_checks(path, checks) -> None:
    lines = [json.dumps(c, sort_keys=True, ensure_ascii=False, default=str) for c in sorted(checks, key=RU.sort_key)]
    Path(path).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
