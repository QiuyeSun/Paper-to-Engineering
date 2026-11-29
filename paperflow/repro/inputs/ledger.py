"""Input ledger ai4r-s9-ledger/1: every value a candidate receives, with a status, a class and its provenance.

    build(paper_id, mode, records)            -> ledger draft (version A0, approved null)
    check(ledger)                             -> ["CODE: message", ...]  schema + the status/class rules below
    needs(ledger)                             -> holes for the retrieval bundle (inputs/needs.json)
    apply_fills(ledger, fills, accepted_ids)  -> new draft with the validated session-B decisions
    apply_open_repo(ledger, direct)           -> new draft with deterministic fills from registered open sources
    approve(ledger, reviewer, date)           -> approved copy (sha256 of the entries recorded)
    sha256(ledger), entries_sha256(ledger), by_key(ledger), value_of(ledger, key)

A record (the input of build) is a dict:
    {key, value, unit, status, provenance, class?, range?, calibration_target?, affects?, note?}
status is one of the eight ledger statuses (vocab.LEDGER_STATUSES); class defaults to classify(key).

Rules (missing-params policy of the S9 design; enforced by check() beyond the JSON schema):
  STATUS_ORDER   original_extracted > original_derived > figure_curated > figure_confirmed > filled_source >
                 assumption > calibrated > missing (strongest first; status_rank)
  CASE_DATA      a case_data value is original_*, figure_*, filled_source or missing: never assumed or calibrated
  ASSUMPTION     only class algorithmic or global_physical, with a rationale and a registered range: numeric
                 [lo, hi] (lo <= hi; a numeric value lies inside) or, for an assumption only, a list of >= 2
                 distinct strings, its categorical alternatives (a string value is one of them; interface I4);
                 a calibrated value has a numeric range and names its calibration target
  MISSING        value null, with a rationale or where_to_find; a missing value is never used as original
  CANDIDATE      an S8 'candidate' never counts as original (records.py maps it to missing)
  KEYS           canonical input keys only (paperflow.read.score.parse_key), result[...] keys refused, each key and
                 each ledger id once
Categorical assumptions (a friction law, a start rule, a counting rule, a COC norm) are registered with their
alternatives as the range, e.g. ["colebrook", "shifrinson"] (CATEGORICAL_RANGE; ledger.v1 and fills.v1 accept it).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Iterable, Mapping, Optional, Sequence

from .. import schema as S
from ..schema import vocab

SCHEMA_ID = vocab.SCHEMA_IDS["ledger"]
STATUS_ORDER = vocab.LEDGER_STATUSES
ORIGINAL = ("original_extracted", "original_derived")
FIGURE = ("figure_curated", "figure_confirmed")
CASE_DATA_OK = vocab.CASE_DATA_STATUSES
# a categorical assumption's corners are its alternative values (interface I4: ledger.v1 / fills.v1 accept a list of
# >= 2 distinct strings as an assumption's range; numeric ranges stay [lo, hi])
CATEGORICAL_RANGE = True
_LEDGER_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,47}$")
_INPUT_KEY = re.compile(S.load("ledger")["$defs"]["entry"]["properties"]["key"]["pattern"])

# --------------------------------------------------------------------------------------------- classification
ALGORITHMIC_FIELDS = ("tolerance", "max_iterations", "initial_guess", "method", "damping", "convergence_criterion",
                      "norm", "counting_rule", "start", "halving_floor", "lambda0", "coc_norm")
GLOBAL_PHYSICAL_FIELDS = ("ambient_temperature", "density", "kinematic_viscosity", "dynamic_viscosity", "gravity",
                          "friction_model", "specific_heat", "gas_constant", "compressibility", "base_temperature",
                          "gas_temperature", "calorific_value", "specific_gravity", "local_loss_factor",
                          "resistance_coefficient", "friction_factor")


class LedgerError(ValueError):
    """A ledger operation was refused; .code names the rule."""

    def __init__(self, code: str, message: str, codes=None):
        self.code = code
        self.codes = sorted(set(codes or []) | {code})
        super().__init__(f"{code}: {message}")


def _codes(errs) -> list:
    return [e.split(":", 1)[0] for e in errs]


def parse(key: str) -> dict:
    """{form, carrier, family, id, field, ...} of a canonical key (paperflow.read.score grammar, ids as written)."""
    from paperflow.read.score import parse_key
    return parse_key(key, strict=False)


def classify(key: str) -> str:
    """case_data | global_physical | algorithmic of a canonical input key."""
    p = parse(key)
    f = p.get("field") or ""
    if p["form"] == "solver" or f in ALGORITHMIC_FIELDS:
        return "algorithmic"
    if f in GLOBAL_PHYSICAL_FIELDS:
        return "global_physical"
    return "case_data"


def status_rank(status: str) -> int:
    return STATUS_ORDER.index(status)


def is_input_key(key) -> bool:
    if not isinstance(key, str) or not _INPUT_KEY.match(key):
        return False
    try:
        return parse(key)["form"] not in ("result", "result_system", "result_solver", "result_network")
    except ValueError:
        return False


# --------------------------------------------------------------------------------------------- build
def _entry(rec: Mapping, ledger_id: str) -> dict:
    key = rec["key"]
    status = rec["status"]
    cls = rec.get("class") or classify(key)
    value = None if status == "missing" else rec.get("value")
    e = {"ledger_id": ledger_id, "key": key, "value": value, "unit": rec.get("unit"), "status": status,
         "class": cls, "provenance": dict(rec.get("provenance") or {}),
         "range": list(rec["range"]) if rec.get("range") is not None else None,
         "calibration_target": rec.get("calibration_target"), "affects": list(rec.get("affects") or [])}
    if rec.get("note"):
        e["note"] = str(rec["note"])[:500]
    return e


def build(paper_id: str, mode: str, records: Sequence[Mapping], *, version: str = "A0",
          inputs_sha256: Optional[str] = None, notes: Optional[str] = None, id_prefix: str = "L",
          start: int = 1) -> dict:
    """Ledger draft from records, in record order; ledger ids <prefix><4 digits>.  Raises LedgerError when the
    result breaks a rule (check())."""
    if mode not in vocab.INPUT_MODES:
        raise LedgerError("MODE", f"mode {mode!r} is not one of {vocab.INPUT_MODES}")
    seen = set()
    entries = []
    for n, rec in enumerate(records):
        key = rec.get("key")
        if key in seen:
            raise LedgerError("DUPLICATE_KEY", f"record {n}: key {key!r} listed twice")
        seen.add(key)
        entries.append(_entry(rec, f"{id_prefix}{start + n:04d}"))
    doc = {"schema": SCHEMA_ID, "paper_id": paper_id, "version": version, "mode": mode, "entries": entries,
           "approved": None}
    if inputs_sha256:
        doc["inputs_sha256"] = inputs_sha256
    if notes:
        doc["notes"] = notes[:2000]
    errs = check(doc)
    if errs:
        raise LedgerError(errs[0].split(":", 1)[0], f"{len(errs)} problem(s): " + "; ".join(errs[:8]), _codes(errs))
    return doc


def extend(ledger: Mapping, records: Sequence[Mapping], *, id_prefix: str = "L") -> dict:
    """A copy of the ledger with records appended (new ledger ids continue the numbering; approval dropped)."""
    out = copy.deepcopy(dict(ledger))
    keys = {e["key"] for e in out["entries"]}
    nums = [int(m.group(1)) for e in out["entries"] for m in [re.fullmatch(rf"{re.escape(id_prefix)}(\d+)",
                                                                           e["ledger_id"])] if m]
    nxt = max(nums, default=0) + 1
    for rec in records:
        if rec["key"] in keys:
            raise LedgerError("DUPLICATE_KEY", f"key {rec['key']!r} is already in the ledger")
        keys.add(rec["key"])
        out["entries"].append(_entry(rec, f"{id_prefix}{nxt:04d}"))
        nxt += 1
    out["approved"] = None
    errs = check(out)
    if errs:
        raise LedgerError(errs[0].split(":", 1)[0], "; ".join(errs[:8]), _codes(errs))
    return out


def replace_entries(ledger: Mapping, updates: Mapping[str, Mapping], *, drop: Iterable[str] = ()) -> dict:
    """A copy with entries replaced by key (ledger id kept) and keys in `drop` removed; approval dropped."""
    out = copy.deepcopy(dict(ledger))
    drop = set(drop)
    ents = []
    for e in out["entries"]:
        if e["key"] in drop:
            continue
        if e["key"] in updates:
            ents.append(_entry(dict(updates[e["key"]], key=e["key"]), e["ledger_id"]))
        else:
            ents.append(e)
    out["entries"] = ents
    out["approved"] = None
    errs = check(out)
    if errs:
        raise LedgerError(errs[0].split(":", 1)[0], "; ".join(errs[:8]), _codes(errs))
    return out


# --------------------------------------------------------------------------------------------- rules
def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def is_categorical_range(rng) -> bool:
    """A categorical range (interface I4): a list of >= 2 distinct non-empty strings, the alternative values."""
    return isinstance(rng, list) and len(rng) >= 2 and all(isinstance(r, str) and r for r in rng) and \
        len(set(rng)) == len(rng)


def range_corners(rng) -> list:
    """The corners of a registered range: [lo, hi] for a numeric range, the alternatives for a categorical one."""
    if is_categorical_range(rng):
        return list(rng)
    if isinstance(rng, list) and len(rng) == 2 and all(_num(r) for r in rng):
        return [float(rng[0]), float(rng[1])]
    raise LedgerError("RANGE", f"not a registered range: {rng!r}")


def entry_problems(e: Mapping) -> list:
    """Rule problems of one entry ("CODE: message"), beyond the JSON schema."""
    out = []
    key, st, cls = e.get("key"), e.get("status"), e.get("class")
    where = f"{e.get('ledger_id')} {key}"
    if not is_input_key(key):
        out.append(f"KEY: {where}: not a canonical input key (result[...] keys are never inputs)")
    if cls == "case_data" and st not in CASE_DATA_OK:
        out.append(f"CASE_DATA_ASSUMED: {where}: case data can only be original, figure, filled_source or missing, "
                   f"not {st}")
    rng = e.get("range")
    if st in ("assumption", "calibrated"):
        if cls not in ("algorithmic", "global_physical"):
            out.append(f"ASSUMPTION_CLASS: {where}: {st} needs class algorithmic or global_physical, not {cls}")
        if is_categorical_range(rng):
            if not CATEGORICAL_RANGE or st != "assumption":
                out.append(f"RANGE: {where}: {st} needs a numeric range [lo, hi], not categorical alternatives")
            else:
                v = e.get("value")
                for x in (v if isinstance(v, list) else [v]):
                    if not isinstance(x, str) or x not in rng:
                        out.append(f"RANGE: {where}: value {x!r} is not one of the alternatives {rng}")
        elif not (isinstance(rng, list) and len(rng) == 2):
            out.append(f"RANGE: {where}: {st} needs a registered range [lo, hi]"
                       + (" or categorical alternatives" if st == "assumption" and CATEGORICAL_RANGE else ""))
        elif not all(_num(r) for r in rng):
            out.append(f"RANGE: {where}: range {rng!r} is neither numeric [lo, hi] nor categorical alternatives")
        else:
            if rng[0] > rng[1]:
                out.append(f"RANGE: {where}: lo {rng[0]} > hi {rng[1]}")
            v = e.get("value")
            vals = v if isinstance(v, list) else [v]
            for x in vals:
                if _num(x) and not (rng[0] <= x <= rng[1]):
                    out.append(f"RANGE: {where}: value {x} outside [{rng[0]}, {rng[1]}]")
        if not (e.get("provenance") or {}).get("rationale"):
            out.append(f"RATIONALE: {where}: {st} needs a rationale")
        if e.get("value") is None:
            out.append(f"VALUE: {where}: {st} needs a value")
    if st == "calibrated" and not e.get("calibration_target"):
        out.append(f"CALIBRATION: {where}: a calibrated value names its calibration target")
    if st == "missing":
        if e.get("value") is not None:
            out.append(f"MISSING_VALUE: {where}: a missing value is null")
        pv = e.get("provenance") or {}
        if not (pv.get("rationale") or pv.get("where_to_find")):
            out.append(f"MISSING_WHERE: {where}: a missing value says why or where it could be found")
    elif st != "missing" and e.get("value") is None:
        out.append(f"VALUE: {where}: status {st} with a null value")
    return out


def check(ledger: Mapping) -> list:
    """Schema errors ("SCHEMA: ...") and rule problems of a ledger; [] = valid."""
    out = [f"SCHEMA: {m}" for m in S.validate(ledger, "ledger")]
    if not isinstance(ledger, Mapping) or not isinstance(ledger.get("entries"), list):
        return out
    ids, keys = set(), set()
    for e in ledger["entries"]:
        if not isinstance(e, Mapping):
            continue
        lid, key = e.get("ledger_id"), e.get("key")
        if lid in ids:
            out.append(f"DUPLICATE_ID: {lid}")
        if key in keys:
            out.append(f"DUPLICATE_KEY: {key}")
        ids.add(lid)
        keys.add(key)
        out.extend(entry_problems(e))
    return out


# --------------------------------------------------------------------------------------------- access
def by_key(ledger: Mapping) -> dict:
    return {e["key"]: e for e in ledger["entries"]}


def by_id(ledger: Mapping) -> dict:
    return {e["ledger_id"]: e for e in ledger["entries"]}


def value_of(ledger: Mapping, key: str, default=None):
    e = by_key(ledger).get(key)
    return default if e is None or e["status"] == "missing" else e["value"]


def counts(ledger: Mapping) -> dict:
    out: dict = {}
    for e in ledger["entries"]:
        out[e["status"]] = out.get(e["status"], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: status_rank(kv[0])))


def usable(entry: Mapping) -> bool:
    """A value a case may use: any status but missing (assumption/calibrated values are used as registered, never
    reported as the paper's)."""
    return entry["status"] != "missing" and entry.get("value") is not None


# --------------------------------------------------------------------------------------------- holes
def where_text(where) -> Optional[str]:
    """'kind: locator; ...' of S8 where_to_find items (<= 300 chars), or None."""
    if not where:
        return None
    if isinstance(where, str):
        return where[:300]
    parts = []
    for w in where:
        if isinstance(w, Mapping):
            parts.append(f"{w.get('kind') or 'unknown'}: {w.get('locator') or ''}".strip())
        else:
            parts.append(str(w))
    return "; ".join(parts)[:300] or None


def where_kinds(entry: Mapping) -> list:
    """Kinds named by an entry's where_to_find ('figure', 'thesis', 'author', 'reference', ...)."""
    t = (entry.get("provenance") or {}).get("where_to_find") or ""
    return [p.split(":", 1)[0].strip() for p in t.split(";") if p.strip()]


def is_figure_hole(entry: Mapping) -> bool:
    return entry["status"] == "missing" and "figure" in where_kinds(entry)


def needs(ledger: Mapping) -> list:
    """Holes of a ledger as session-B needs: [{need_id, key, unit, class, where_to_find, figure_only}]; need_id =
    ledger id.  Figure-only holes are listed but flagged: they close only through a figure sheet."""
    out = []
    for e in ledger["entries"]:
        if e["status"] != "missing":
            continue
        out.append({"need_id": e["ledger_id"], "key": e["key"], "unit": e.get("unit"), "class": e["class"],
                    "where_to_find": (e.get("provenance") or {}).get("where_to_find"),
                    "figure_only": is_figure_hole(e) and where_kinds(e) == ["figure"]})
    return out


# --------------------------------------------------------------------------------------------- fills
def apply_fills(ledger: Mapping, fills: Sequence[Mapping], accepted: Optional[Iterable[str]] = None) -> dict:
    """New draft with session-B decisions applied: filled_source (provenance = the fill's source) and assumption
    (rationale + range) replace a missing entry with the same ledger id; 'missing' leaves it.  Only need ids in
    `accepted` (validate_fills' accepted list; default all) are applied, only to entries that are holes, and the
    status/class rules are re-checked (a case_data assumption raises LedgerError CASE_DATA_ASSUMED)."""
    idx = by_id(ledger)
    acc = None if accepted is None else set(accepted)
    updates = {}
    for f in fills:
        nid = f.get("need_id")
        if acc is not None and nid not in acc:
            continue
        e = idx.get(nid)
        if e is None:
            raise LedgerError("UNKNOWN_NEED", f"fill for {nid!r}: no such ledger entry")
        if e["status"] != "missing":
            raise LedgerError("NOT_A_HOLE", f"fill for {nid} ({e['key']}): the entry is {e['status']}, not a hole")
        dec = f.get("decision")
        if dec == "missing":
            continue
        if dec == "filled_source":
            src = f.get("source") or {}
            rec = {"value": f.get("value"), "unit": f.get("unit") or e.get("unit"), "status": "filled_source",
                   "class": e["class"],
                   "provenance": {k: src[k] for k in ("source_id", "page", "locator", "quote") if k in src},
                   "affects": e.get("affects"), "note": f"session B fill; {f.get('rationale') or ''}".strip()}
        elif dec == "assumption":
            rec = {"value": f.get("value"), "unit": f.get("unit") or e.get("unit"), "status": "assumption",
                   "class": e["class"], "provenance": {"rationale": f.get("rationale") or ""},
                   "range": f.get("range"), "affects": e.get("affects"), "note": "session B assumption"}
        else:
            raise LedgerError("DECISION", f"fill for {nid}: unknown decision {dec!r}")
        updates[e["key"]] = rec
    return replace_entries(ledger, updates)


def apply_open_repo(ledger: Mapping, direct: Sequence[Mapping]) -> dict:
    """New draft with deterministic fills from registered open sources (search.direct_fills): each
    {key, value, unit, snapshot_id, path, sha256, locator} replaces a missing entry of that key as filled_source."""
    idx = by_key(ledger)
    updates = {}
    for d in direct:
        e = idx.get(d["key"])
        if e is None or e["status"] != "missing":
            continue
        updates[d["key"]] = {"value": d["value"], "unit": d.get("unit") or e.get("unit"), "status": "filled_source",
                             "class": e["class"],
                             "provenance": {"snapshot_id": d["snapshot_id"], "path": d["path"], "sha256": d["sha256"],
                                            "locator": d["locator"]},
                             "affects": e.get("affects"), "note": "deterministic fill from a registered open source"}
    return replace_entries(ledger, updates)


# --------------------------------------------------------------------------------------------- hashing / approval
def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def entries_sha256(ledger: Mapping) -> str:
    """sha256 of the canonical JSON of (paper_id, version, mode, entries): what an approval freezes."""
    core = {k: ledger.get(k) for k in ("paper_id", "version", "mode", "entries")}
    return hashlib.sha256(canonical_bytes(core)).hexdigest()


def sha256(ledger: Mapping) -> str:
    """sha256 of the whole ledger document in canonical JSON (the ledger_sha256 of verdicts and packages)."""
    return hashlib.sha256(canonical_bytes(ledger)).hexdigest()


def approve(ledger: Mapping, reviewer: str, date: str) -> dict:
    """Approved copy: approved = {reviewer, date, sha256 = entries_sha256}.  Refuses a ledger with problems."""
    errs = [x for x in check(dict(ledger, approved=None))]
    if errs:
        raise LedgerError("NOT_APPROVABLE", "; ".join(errs[:5]))
    out = copy.deepcopy(dict(ledger))
    out["approved"] = {"reviewer": str(reviewer), "date": str(date), "sha256": entries_sha256(out)}
    errs = check(out)
    if errs:
        raise LedgerError(errs[0].split(":", 1)[0], "; ".join(errs[:5]))
    return out


def verify_approval(ledger: Mapping) -> Optional[str]:
    """None when the ledger is approved and unchanged since, else the reason."""
    ap = ledger.get("approved")
    if not ap:
        return "not approved"
    if ap.get("sha256") != entries_sha256(ledger):
        return "entries changed after approval"
    return None


def dump(ledger: Mapping) -> str:
    return json.dumps(ledger, indent=1, ensure_ascii=False, allow_nan=False) + "\n"


__all__ = ["SCHEMA_ID", "STATUS_ORDER", "LedgerError", "build", "extend", "replace_entries", "check",
           "entry_problems", "classify", "status_rank", "is_input_key", "by_key", "by_id", "value_of", "counts",
           "usable", "needs", "is_figure_hole", "where_kinds", "where_text", "apply_fills", "apply_open_repo",
           "entries_sha256", "sha256", "approve", "verify_approval", "dump", "canonical_bytes"]
