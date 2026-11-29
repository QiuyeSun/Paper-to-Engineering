"""S1-S4: static checks of the frozen candidate tree (the same scan the agent's dev_check runs, kit/static_scan.py,
plus the printed values only the trusted side holds).

    static_checks(tree, card, card_bytes, case_docs, *, reported_values=(), ledger=None) -> (checks, info)
    info = {"manifest": dict | None, "missing_components": [...], "runnable": bool}

S1 tree rules (SYNTAX_ERROR included) -> NOT_EVALUATED; S2 import/call allow-list -> FAIL_PLAUSIBILITY
(label FORBIDDEN_CODE, or the code of the most specific rule hit - FRAME_ACCESS, MODULE_TRAVERSAL, CLASS_PATCH,
DEFAULT_FALLBACK, in that order - when one of those is among the findings: S9 harden round 6, K5; the binding is the
same for every label and the detail lists every finding); S3 FABRICATION_LITERAL (= a printed result, relative 1e-9) and INPUT_HARDCODED (>= 3 significant
digits equal to a case input) and HARDCODED_ID (a string literal that is or holds an identifier of the original cases,
or builds one from its stem and a number: kit/static_scan.case_identifiers of the case documents given, the state
names among them; kit gap G3, KIT-REPAIR KR-1) ->
FAIL_PLAUSIBILITY (label: the first of FABRICATION_LITERAL, INPUT_HARDCODED, HARDCODED_ID among the findings),
undeclared float literals are warnings in the detail;
S4 manifest schema, card sha256, kinds and entry modules, and no component outside the approved card's proposed
components -> NOT_EVALUATED.  A proposed component the manifest lacks is not an S4 failure: its matrix entries
become NA (COMPONENT_MISSING) and the conclusion REPRODUCTION_INCOMPLETE (the design's partial-scope fallback).
"""
from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional

from .. import schema as S
from ..api import library as L
from ..kit import dev_check as DC
from ..kit import static_scan as SS
from . import rules as RU


def declared_constants(card: Optional[Mapping], ledger: Optional[Mapping]) -> list:
    out = []
    for c in (card or {}).get("components") or []:
        for v in (c.get("rule_params") or {}).values():
            try:
                out.append(L.number(v["value"] if isinstance(v, Mapping) else v))
            except Exception:  # noqa: BLE001 - enum/bool parameters
                pass
    for e in (ledger or {}).get("entries") or []:
        if e.get("class") == "algorithmic" and isinstance(e.get("value"), (int, float)) \
                and not isinstance(e.get("value"), bool):
            out.append(float(e["value"]))
    return out


S2_SPECIFIC = ("FRAME_ACCESS", "MODULE_TRAVERSAL", "CLASS_PATCH", "DEFAULT_FALLBACK")


def s2_label(s2) -> Optional[str]:
    """The S2 label of a list of S2 error findings: None when empty, the first code of S2_SPECIFIC among them, else
    FORBIDDEN_CODE (K5: a repair session sees which rule its fallback, frame, module or class patch hit)."""
    if not s2:
        return None
    codes = {f.code for f in s2}
    return next((c for c in S2_SPECIFIC if c in codes), "FORBIDDEN_CODE")


S3_ORDER = ("FABRICATION_LITERAL", "INPUT_HARDCODED", "HARDCODED_ID")


def s3_label(s3) -> Optional[str]:
    """The S3 label of a list of S3 error findings: None when empty, else the first code of S3_ORDER among them."""
    if not s3:
        return None
    codes = {f.code for f in s3}
    return next((c for c in S3_ORDER if c in codes), s3[0].code)


def _brief(findings) -> list:
    return [{"code": f.code, "path": f.path, "line": f.line} for f in findings][:50]


def static_checks(tree, card: Mapping, card_bytes: bytes, case_docs, *, reported_values=(),
                  ledger: Optional[Mapping] = None) -> tuple:
    tree = Path(tree)
    case_docs = list(case_docs)
    case_vals = []
    for d in case_docs:
        case_vals += SS.case_numbers(d)
    findings = SS.scan_tree(tree, case_values=case_vals, reported_values=list(reported_values),
                            declared_constants=declared_constants(card, ledger),
                            case_ids=SS.case_identifiers(case_docs))
    errs = SS.errors_of(findings)
    s1 = [f for f in errs if f.rule == "S1"]
    s2 = [f for f in errs if f.rule == "S2"]
    s3 = [f for f in errs if f.rule == "S3"]
    s3w = [f for f in findings if f.rule == "S3" and f.severity == "warning"]
    checks = [
        RU.check("S1", "S", "FAIL" if s1 else "PASS", value=len(s1), threshold=0,
                 label=s1[0].code if s1 else None, detail={"findings": _brief(s1)}),
        RU.check("S2", "S", "FAIL" if s2 else "PASS", value=len(s2), threshold=0,
                 label=s2_label(s2), detail={"findings": _brief(s2)}),
        RU.check("S3", "S", "FAIL" if s3 else "PASS", value=len(s3), threshold=0,
                 label=s3_label(s3),
                 detail={"findings": _brief(s3), "warnings": _brief(s3w)}),
    ]
    manifest, s4, missing = None, [], []
    mp = tree / "method.yaml"
    if mp.is_file() and not s1:
        try:
            manifest = DC.load_manifest(mp)
            e = S.validate(manifest, "method_manifest")
            s4 += [f"schema: {x}" for x in e]
            if not e:
                proposed = {c["id"]: c["kind"] for c in card.get("components", []) if c.get("role") == "proposed"}
                have = {c["id"]: c for c in manifest.get("components", [])}
                extra = sorted(set(have) - set(proposed))
                missing = sorted(set(proposed) - set(have))
                if extra:
                    s4.append(f"components outside the approved card: {extra}")
                for f in SS.check_manifest(manifest, card, card_bytes=card_bytes, root=tree):
                    if f.code != "MANIFEST_COMPONENTS":
                        s4.append(f"{f.code}: {f.message}")
        except Exception as ex:                         # noqa: BLE001
            s4.append(f"unreadable method.yaml: {type(ex).__name__}: {str(ex)[:120]}")
    elif not s1:
        s4.append("method.yaml missing")
    checks.append(RU.check("S4", "S", "FAIL" if s4 else "PASS", value=len(s4), threshold=0,
                           label="MANIFEST" if s4 else ("COMPONENT_MISSING" if missing else None),
                           detail={"problems": s4[:20], "missing_components": missing}))
    info = {"manifest": manifest, "missing_components": missing, "runnable": not s1 and not s4}
    return checks, info
