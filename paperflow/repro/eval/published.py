"""R tier: the paper's printed values, revealed once per selected candidate digest, classified at R0.

    reveal_once(reveal_dir, digest, policy, *, loader=None, env=None) -> {"sha256", "records"}   (RevealRefused on
                                                                                             a second call)
    sealed_records(policy, *, loader=None, env=None) -> (sha256, records)
    match(policy, records) -> {published id: record | None}
    r_checks(policy, matched, ours) -> (checks 'R:<id>', verdict published[])
    sealed_tokens(records) -> [str]          strings of the sealed values (>= 3 significant digits) for scans

Sources (policy.sealed.source): 'benchmark' -> loader(paper_id): the paper's own direct loader (the pack's
sealed_values, e.g. paperflow.read.references.barry_liu2016() for gold Liu, as cli.sealed_loader wires it), never
paperflow.read.references.load (with a name that is not an adapter it globs every benchmark, the sealed blind-test
data too); sha256 = sha256 of the canonical JSON of its 'results' list;
'sealed_store' -> $<policy.sealed.env or AI4R_S9_SEALED>/<paper_id>/expected.json ({"results": [...]} or a list),
sha256 = sha256 of the file bytes; 'none' -> no records.  A registered sha256 must match (SealedMismatch).
The reveal marker <reveal_dir>/<digest>.json is created exclusively BEFORE the values are read, so a crash after
the reveal still consumes it.  Matching: a record's 'id' equal to the published id, else its key; several records
with one key are taken in order of appearance, or by tol.method when the policy names one.
Classes: input, seen, low_entropy, calibration_target, figure_label, blind.  A gated entry (policy gated: true;
never input/seen/low_entropy/calibration_target, the design's report-only classes) is judged with the Tier C rule
s6_policy.tier_c_rule(tol) = max(half unit of the last printed digit, the authors' eps) through s6_policy.within; an
iteration count is compared exactly, and is gated only when its tol declares original_stop {tolerance, criterion,
start, max_iter} all true (the design: 'exact-gated only when tolerance, criterion, start and max_iter are all
original'; S9 harden REPAIR-C, finding MATH-14), else REPORT.  Every other entry is REPORT.  Digitised figure
readings are never gated (the policy does not gate them).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Callable, Mapping, Optional

from . import agree as AG
from . import rules as RU

REPORT_ONLY_CLASSES = ("input", "seen", "low_entropy", "calibration_target")
ORIGINAL_STOP = ("tolerance", "criterion", "start", "max_iter")


class RevealRefused(RuntimeError):
    pass


class SealedMismatch(RuntimeError):
    pass


def _canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sealed_records(policy: Mapping, *, loader: Optional[Callable] = None, env: Optional[Mapping] = None) -> tuple:
    sealed = policy.get("sealed") or {}
    src = sealed.get("source", "none")
    pid = policy["paper_id"]
    if src == "none":
        return None, []
    if src == "benchmark":
        if loader is None:
            raise SealedMismatch("sealed source 'benchmark' needs the paper's direct loader (the pack's sealed_values "
                                 "or paperflow.read.references.<paper>(); never references.load)")
        doc = loader(pid)
        recs = list(doc.get("results") if isinstance(doc, Mapping) else doc)
        h = hashlib.sha256(_canon(recs)).hexdigest()
    elif src == "sealed_store":
        env = os.environ if env is None else env
        var = sealed.get("env") or "AI4R_S9_SEALED"
        if not env.get(var):
            raise SealedMismatch(f"${var} is not set")
        p = Path(env[var]) / pid / "expected.json"
        data = p.read_bytes()
        h = hashlib.sha256(data).hexdigest()
        doc = json.loads(data.decode("utf-8"))
        recs = list(doc.get("results") if isinstance(doc, Mapping) else doc)
    else:
        raise SealedMismatch(f"unknown sealed source {src!r}")
    want = sealed.get("sha256")
    if want and want != h:
        raise SealedMismatch(f"sealed values sha256 {h} != registered {want}")
    return h, recs


def reveal_once(reveal_dir, digest: str, policy: Mapping, *, loader: Optional[Callable] = None,
                env: Optional[Mapping] = None, policy_sha256: Optional[str] = None) -> dict:
    d = Path(reveal_dir)
    d.mkdir(parents=True, exist_ok=True)
    marker = d / f"{digest}.json"
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise RevealRefused(f"the published values were already revealed for candidate digest {digest}") from None
    rec = {"schema": "ai4r-s9-reveal/1", "digest": digest, "paper_id": policy["paper_id"],
           "policy_sha256": policy_sha256, "sealed_sha256": None, "status": "started"}
    try:
        os.write(fd, _canon(rec))
    finally:
        os.close(fd)
    h, recs = sealed_records(policy, loader=loader, env=env)
    rec.update({"sealed_sha256": h, "status": "revealed", "records": len(recs),
                "pinned": bool((policy.get("sealed") or {}).get("sha256"))})
    marker.write_bytes(_canon(rec))
    return {"sha256": h, "records": recs}


def reread(reveal_dir, digest: str, policy: Mapping, *, loader: Optional[Callable] = None,
           env: Optional[Mapping] = None) -> dict:
    """The values of a digest that WAS revealed (trusted-only re-judge of a stored result; never a first reveal)."""
    marker = Path(reveal_dir) / f"{digest}.json"
    if not marker.is_file():
        raise RevealRefused(f"digest {digest} was never revealed: a re-judge cannot be the first reveal")
    rec = json.loads(marker.read_text(encoding="utf-8"))
    if rec.get("status") != "revealed":
        raise RevealRefused(f"the reveal of {digest} did not complete")
    h, recs = sealed_records(policy, loader=loader, env=env)
    if rec.get("sealed_sha256") != h:
        raise SealedMismatch("the sealed values changed since the reveal")
    return {"sha256": h, "records": recs}


def match(policy: Mapping, records) -> dict:
    by_id = {r.get("id"): r for r in records if r.get("id") is not None}
    by_key: dict = {}
    for r in records:
        by_key.setdefault(r.get("key"), []).append(r)
    used: dict = {}
    out = {}
    for e in policy.get("published") or []:
        pid = e["id"]
        if pid in by_id:
            out[pid] = by_id[pid]
            continue
        cands = by_key.get(e.get("key"), [])
        meth = (e.get("tol") or {}).get("method")
        if meth is not None:
            cands = [r for r in cands if r.get("method") == meth]
        i = used.get((e.get("key"), meth), 0)
        out[pid] = cands[i] if i < len(cands) else None
        used[(e.get("key"), meth)] = i + 1
    return out


def _is_iterations(key: Optional[str]) -> bool:
    return bool(key) and key.endswith(".iterations")


def iterations_original(entry: Mapping) -> bool:
    """A published iteration count may be gated only when the run that produced it used the original tolerance,
    criterion, start and iteration cap: the policy entry's tol.original_stop names all four as true."""
    st = (entry.get("tol") or {}).get("original_stop")
    return isinstance(st, Mapping) and all(st.get(k) is True for k in ORIGINAL_STOP)


def tier_c_tol(entry: Mapping, record: Optional[Mapping]):
    tol = dict(entry.get("tol") or {})
    if "half_unit_last_digit" not in tol and record is not None:
        if "half_unit_last_digit" in record:
            tol["half_unit_last_digit"] = record["half_unit_last_digit"]
        elif isinstance(record.get("printed"), str) and "." in record["printed"]:
            dec = len(record["printed"].split(".", 1)[1].rstrip())
            tol["half_unit_last_digit"] = 0.5 * 10.0 ** (-dec)
    tol.setdefault("authors_eps", 0.0)
    if "half_unit_last_digit" not in tol:
        return None
    return AG.s6().tier_c_rule({"half_unit_last_digit": float(tol["half_unit_last_digit"]),
                                "authors_eps": float(tol["authors_eps"])})


def r_checks(policy: Mapping, matched: Mapping, ours: Mapping) -> tuple:
    S6 = AG.s6()
    checks, pub = [], []
    for e in policy.get("published") or []:
        pid, cls = e["id"], e["class"]
        rec = matched.get(pid)
        paper = rec.get("value") if rec else None
        mine = ours.get(pid)
        gated = bool(e.get("gated")) and cls not in REPORT_ONLY_CLASSES
        why = None
        if gated and _is_iterations(e.get("key")) and not iterations_original(e):
            gated, why = False, "ITERATIONS_NOT_ORIGINAL"
        elif bool(e.get("gated")) and not gated:
            why = f"CLASS_REPORT_ONLY:{cls}"
        tol = None
        if not gated:
            outcome = "REPORT"
        elif paper is None or mine is None or not isinstance(paper, (int, float)):
            outcome = "NA"
        elif _is_iterations(e.get("key")):
            tol = 0.0
            outcome = "PASS" if S6.within({"exact": True}, int(round(float(mine))), int(paper)) else "FAIL"
        else:
            tol = tier_c_tol(e, rec)
            if tol is None:
                outcome = "NA"
            else:
                outcome = "PASS" if S6.within({"abs": tol}, float(mine), float(paper)) else "FAIL"
        fm = float(mine) if isinstance(mine, (int, float)) and math.isfinite(float(mine)) else None
        fp = float(paper) if isinstance(paper, (int, float)) else None
        pub.append({"id": pid, "class": cls, "ours": fm, "paper": fp, "tol": tol, "outcome": outcome})
        status = {"PASS": "PASS", "FAIL": "FAIL", "NA": "NA", "REPORT": "REPORT"}[outcome]
        checks.append(RU.check(f"R:{pid}", "R", status, binding=gated, value=fm, threshold=tol, label=cls,
                               detail={"key": e.get("key"), "gate_id": e.get("gate_id"), "report_only_reason": why}))
    return checks, sorted(pub, key=lambda p: p["id"])


def sealed_tokens(records, min_digits: int = 3) -> list:
    """Text forms of sealed values with >= min_digits significant digits (for leak and feedback scans)."""
    from ..kit.rules import significant_digits
    out = []
    for r in records or []:
        v = r.get("value") if isinstance(r, Mapping) else r
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            continue
        for t in {repr(float(v)), repr(v), f"{float(v):g}", str(r.get("printed", "")) if isinstance(r, Mapping)
                  else ""}:
            t = t.strip()
            if t and significant_digits(t) >= min_digits and t not in out:
                out.append(t)
    return sorted(out)
