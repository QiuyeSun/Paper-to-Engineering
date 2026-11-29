"""WP6 transfer (R8): the registered IES134 states as ai4r-s9-case files, and the mechanical degeneracy record.

    cases = ies134_case_files(pack, policy, include_hard=None, npz=None)   {case_ref: bytes} of the policy's IES134
                                                                          states the pack can build
    rec = degeneracy_record(pack)                                          the pack's mechanical E-H record

The IES134 cases are trusted-side data (never staged into a sandbox): they are written under eval/ies134/cases of the
run.  The paper pack builds them (papers/<id>/trusted.ies134_cases: iescore.ies134.build_case, then the WP2 carrier
format with K and loss coefficients as data).  The hard states need inputs_year.npz ($AI4R_IES134_YEAR_NPZ); without
it only abc1 is built and the other states are reported by the evaluator as MISSING_DATA (their case is absent).
The mechanical labels themselves (DEGENERATE, METHOD_NOT_APPLICABLE) are decided by the evaluator from the policy's
ies134 rules (eval/evaluate.ies134_labels, pack.ies134_rule); degeneracy_record keeps the evidence for the report.
"""
from __future__ import annotations

import json
import os
from typing import Mapping, Optional

YEAR_NPZ_ENV = "AI4R_IES134_YEAR_NPZ"


class TransferError(RuntimeError):
    pass


def _bytes(doc) -> bytes:
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def ies134_case_files(pack, policy: Mapping, *, include_hard: Optional[bool] = None, npz=None) -> dict:
    fn = pack.extra("ies134_cases") if hasattr(pack, "extra") else None
    if fn is None:
        raise TransferError(f"the pack of {policy.get('paper_id')} builds no IES134 cases")
    if include_hard is None:
        include_hard = bool(npz or os.environ.get(YEAR_NPZ_ENV))
    docs = fn(npz=npz, include_hard=include_hard) if include_hard else fn(include_hard=False)
    refs = {s["id"]: s["case_ref"] for s in policy.get("states") or [] if s.get("kind") == "ies134"}
    out = {}
    for d in docs:
        sid = str(d["case_id"]).split(":", 1)[-1]
        if sid in refs:
            out[refs[sid]] = _bytes(d)
    if not out:
        raise TransferError("no IES134 case matches a registered state")
    return out


def degeneracy_record(pack) -> dict:
    fn = pack.extra("eh_degeneracy") if hasattr(pack, "extra") else None
    if fn is None:
        return {"available": False}
    rec = dict(fn())
    rec["available"] = True
    return json.loads(json.dumps(rec, default=str))


__all__ = ["YEAR_NPZ_ENV", "TransferError", "ies134_case_files", "degeneracy_record"]
