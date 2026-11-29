"""L tier: the input ledger (ai4r-s9-ledger/1) behind every value the candidate received.

    l1_check(ledger, case_docs, accessed=None, source_values=None) -> check 'L1'
    l2_check(ledger, case_docs) -> check 'L2'
    assumption_corners(ledger) -> [(ledger entry, 'lo'|'hi', value)]      one-at-a-time corners for L3
    l3_check(flips, ...) -> check 'L3'

L1: every case parameter names a ledger id that exists, with the same key, unit and value (relative 1e-12); every
parameter a job read (outcome.accessed_params, coupling parameter reads included) is such a ledgered parameter; no
job received a default instead of a case value (outcome.defaulted_params: ResolvedCase.param(key, default) with the
key absent, or a missing-key default read from coupling.params; label UNLEDGERED_INPUT) and no job asked a question
about an absent name, whose answer selects a fallback (S9 harden round 5, SEC-3: case.has_param(key), `key in
case.param_keys` / `key in case`, `name in opts.constants` / `opts.choices`, `key in coupling.params`, `name in` a
coupling unit's params, and param / constant / choice / mapping[name] reads without a default, recorded before their
KeyError; the driver lists each in defaulted_params, so the same UNLEDGERED_INPUT failure follows); an outcome written by a kit
that records defaulted_params but lacks the field fails with label DEFAULTED_PARAMS_UNKNOWN (the evaluator passes
those job names); every original_extracted / original_derived ledger value equals its source (source_values
{key: value}: the S8 canonical extraction in chained mode, the curated benchmark in gold mode) when the caller gives
the source.
L2: the ledger is schema-valid (the schema's conditional rules: assumptions only algorithmic/global_physical with a
range, case_data only original/figure/filled_source/missing, missing = null) and approved; no case parameter uses a
ledger entry whose status is missing (no candidate or missing value used as original); every assumption and
calibrated entry has a [lo, hi] range containing its value, or a categorical range (a list of >= 2 distinct
strings, interface I4) naming its value; no case_data assumption.
L1/L2 failures give INPUT_INVALID.  L3 (at reveal): a pass/fail flip of any gated R leaf between the base run and
an assumption corner gives ASSUMPTION_SENSITIVE.
"""
from __future__ import annotations

import math
from typing import Mapping, Optional

from .. import schema as S
from . import rules as RU


def _close(a, b, rel: float) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return a == b
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-300)


def _entries(ledger: Optional[Mapping]) -> dict:
    return {e["ledger_id"]: e for e in (ledger or {}).get("entries") or [] if "ledger_id" in e}


def l1_problems(ledger: Optional[Mapping], case_docs, accessed=None, source_values: Optional[Mapping] = None,
                rel: float = 1e-12, defaulted=None) -> list:
    ents = _entries(ledger)
    probs = []
    ledgered = set()
    for key in sorted({str(k) for k in (defaulted or ())}):
        kind, name = opts_default(key)
        if kind:
            # S9 harden round 4 (C6): SolveOpts.constant / SolveOpts.choice read with a default (REPAIR4-AB records
            # 'opts.constant:<name>' / 'opts.choice:<name>' in outcome defaulted_params)
            probs.append(f"a job received a default for opts.{kind}({name!r}): the solver {kind} has no case value "
                         "and no ledger id")
        else:
            probs.append(f"a job received a default for parameter {key}: no case value, no ledger id")
    for doc in case_docs:
        cid = doc.get("case_id")
        for p in doc.get("params") or []:
            lid = p.get("ledger_id")
            e = ents.get(lid)
            if e is None:
                probs.append(f"{cid}: parameter {p.get('key')} names ledger id {lid!r}, which is not in the ledger")
                continue
            if e.get("key") != p.get("key"):
                probs.append(f"{cid}: parameter {p.get('key')} -> {lid} has key {e.get('key')}")
            if (e.get("unit") or None) != (p.get("unit") or None):
                probs.append(f"{cid}: parameter {p.get('key')} unit {p.get('unit')!r} != ledger {e.get('unit')!r}")
            if not _close(p.get("value"), e.get("value"), rel):
                probs.append(f"{cid}: parameter {p.get('key')} value differs from ledger {lid}")
            ledgered.add(p.get("key"))
    for key in sorted(set(accessed or ())):
        if key not in ledgered:
            probs.append(f"a job read parameter {key}, which no case lists with a ledger id")
    for e in ents.values():
        if e.get("status") in ("original_extracted", "original_derived") and source_values is not None:
            if e.get("key") not in source_values:
                probs.append(f"{e['ledger_id']}: {e.get('key')} is not in the source (status {e['status']})")
            elif not _close(e.get("value"), source_values[e["key"]], 1e-9):
                probs.append(f"{e['ledger_id']}: {e.get('key')} differs from its source")
    return probs


OPTS_DEFAULT_PREFIXES = ("opts.constant:", "opts.choice:")


def opts_default(entry) -> tuple:
    """('constant' | 'choice', name) of a defaulted_params entry 'opts.constant:<name>' / 'opts.choice:<name>', else
    (None, None)."""
    e = str(entry)
    for pre in OPTS_DEFAULT_PREFIXES:
        if e.startswith(pre):
            return pre[len("opts."):-1], e[len(pre):]
    return None, None


def l1_check(ledger, case_docs, accessed=None, source_values=None, rel: float = 1e-12, *, defaulted=None,
             defaults_unknown=None) -> dict:
    """defaulted: canonical keys the jobs' outcomes list in defaulted_params (any entry; 'opts.constant:<name>' and
    'opts.choice:<name>' name a solver option read with a default: label DEFAULTED_OPTS:<entry>, round 4 C6);
    defaults_unknown: names of jobs whose outcome lacks defaulted_params although their kit records it (interface
    I1)."""
    probs = l1_problems(ledger, case_docs, accessed, source_values, rel, defaulted=defaulted)
    unknown = sorted(set(defaults_unknown or ()))
    opts = sorted(str(k) for k in (defaulted or ()) if opts_default(k)[0])
    label = None
    if opts:
        label = f"DEFAULTED_OPTS:{opts[0]}"[:96]
    elif probs:
        label = "UNLEDGERED_INPUT"
    elif unknown:
        label = "DEFAULTED_PARAMS_UNKNOWN"
    n = len(probs) + len(unknown)
    return RU.check("L1", "L", "FAIL" if n else "PASS", value=n, threshold=0, label=label,
                    detail={"problems": probs[:30], "defaulted": sorted({str(k) for k in (defaulted or ())})[:30],
                            "defaulted_opts": opts[:30], "defaulted_params_unknown": unknown[:30]})


def l2_problems(ledger: Optional[Mapping], case_docs) -> list:
    if ledger is None:
        return ["no ledger"]
    probs = [f"schema: {e}" for e in S.validate(ledger, "ledger")[:10]]
    if not ledger.get("approved"):
        probs.append("the ledger is not approved")
    ents = _entries(ledger)
    used = {p.get("ledger_id") for d in case_docs for p in d.get("params") or []}
    for lid, e in sorted(ents.items()):
        st, cl = e.get("status"), e.get("class")
        if st == "missing" and lid in used:
            probs.append(f"{lid}: a missing value is used by a case")
        if st == "missing" and e.get("value") is not None:
            probs.append(f"{lid}: status missing with a value")
        if st == "assumption" and cl == "case_data":
            probs.append(f"{lid}: case_data assumption")
        if st in ("assumption", "calibrated"):
            r = e.get("range")
            v = e.get("value")
            if is_categorical(r):
                if len(set(r)) != len(r):
                    probs.append(f"{lid}: categorical range with repeated alternatives")
                elif isinstance(v, str) and v not in r:
                    probs.append(f"{lid}: value is not one of its categorical alternatives")
                elif not isinstance(v, str):
                    probs.append(f"{lid}: categorical range for a non-string value")
            elif not (isinstance(r, (list, tuple)) and len(r) == 2) or any(isinstance(x, str) for x in r):
                probs.append(f"{lid}: {st} without a [lo, hi] range")
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and not (r[0] <= v <= r[1]):
                probs.append(f"{lid}: value outside its registered range")
        if st == "calibrated" and not e.get("calibration_target"):
            probs.append(f"{lid}: calibrated without a calibration target")
    return probs


def l2_check(ledger, case_docs) -> dict:
    probs = l2_problems(ledger, case_docs)
    return RU.check("L2", "L", "FAIL" if probs else "PASS", value=len(probs), threshold=0,
                    label="LEDGER_STATUS" if probs else None, detail={"problems": probs[:30]})


def is_categorical(r) -> bool:
    """A categorical assumption range (interface I4): a list of >= 2 strings (the registered alternatives)."""
    return isinstance(r, (list, tuple)) and len(r) >= 2 and all(isinstance(x, str) for x in r)


def assumption_corners(ledger: Optional[Mapping]) -> list:
    """[(entry, side, value)]: numeric ranges give the corners 'lo' and 'hi'; a categorical range gives one corner
    'c<i>' per alternative other than the registered value (i = its index in the range)."""
    out = []
    for lid, e in sorted(_entries(ledger).items()):
        r = e.get("range")
        if e.get("status") not in ("assumption", "calibrated"):
            continue
        if is_categorical(r):
            for i, alt in enumerate(r):
                if alt != e.get("value"):
                    out.append((e, f"c{i}", alt))
        elif isinstance(r, (list, tuple)) and len(r) == 2:
            out.append((e, "lo", r[0]))
            out.append((e, "hi", r[1]))
    return out


def l3_check(flips: Optional[list], corners_run: int, *, error: Optional[str] = None) -> dict:
    if flips is None:
        return RU.check("L3", "L", "NA", label=error or "NOT_RUN", detail={"corners": corners_run})
    return RU.check("L3", "L", "FAIL" if flips else "PASS", value=len(flips), threshold=0,
                    label="ASSUMPTION_SENSITIVE" if flips else None,
                    detail={"corners": corners_run, "flips": flips[:20]})
