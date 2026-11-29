"""Figure sheet ai4r-s9-figure-sheet/1: the only way a figure-only value enters a chained-mode ledger.

A person reads printed labels off the paper's figures and confirms them; no AI digitising, no value measured off a
plot by an agent.  The sheet lives outside the repository ($AI4R_S9_PRIVATE/<paper_id>/figure_sheet.json) and is
hashed into the ledger provenance.

    {"schema": "ai4r-s9-figure-sheet/1", "paper_id": "liu2016_barry",
     "confirmer": "<person>", "date": "YYYY-MM-DD",
     "method": "printed_label" | "read_by_person",          # never digitised / AI
     "figures": [{"figure": "Fig. 10", "page": 10,
                  "items": [{"key": "heat.node[3].heat_load", "value": 0.107, "unit": "MWth",
                             "label": "0.107" (optional: the printed label as read)}]}],
     "covers": {"heat.nodal_heat_loads": ["heat.node[*].heat_load"]}    # optional: coarse S8 holes it closes
    }

    check(sheet, allow_dev=False) -> ["CODE: message"]
    apply(ledger, sheet, sheet_path=..., allow_dev=False) -> ledger with figure_confirmed entries
    sheet_sha256(sheet)

Rules: confirmer is a person (an agent backend name is refused; the dev reviewer 'claude-dev' only with
allow_dev=True, i.e. in test fixtures, never in a real run dir); method printed_label or read_by_person; each item a
canonical input key (never a result) with a number or id value; a sheet value may fill a hole or add a key, never
override an original, curated or source-filled value (SHEET_OVERRIDES); a `covers` entry removes the named coarse
hole only when the sheet sets at least one key matching each of its patterns.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Mapping

from ..schema.validator import errors as _schema_errors
from . import ledger as LG

SCHEMA_ID = "ai4r-s9-figure-sheet/1"
METHODS = ("printed_label", "read_by_person")
DEV_REVIEWERS = ("claude-dev",)
AGENT_NAMES = re.compile(r"(?i)\b(?:codex|gpt|openai|opencode|deepseek|kimi|qwen|glm|gemini|llm|agent|mock)\b")
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["schema", "paper_id", "confirmer", "date", "method", "figures"],
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "paper_id": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,63}$"},
        "confirmer": {"type": "string", "minLength": 1, "maxLength": 80},
        "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
        "method": {"enum": list(METHODS)},
        "notes": {"type": "string", "maxLength": 2000},
        "figures": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": False, "required": ["figure", "page", "items"],
            "properties": {
                "figure": {"type": "string", "pattern": "^(?:Fig\\.|Figure) ?[0-9]+[a-z]?(?:\\([a-z]\\))?$"},
                "page": {"type": "integer", "minimum": 1},
                "items": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["key", "value", "unit"],
                    "properties": {"key": {"type": "string"},
                                   "value": {"anyOf": [{"type": ["number", "string"]},
                                                       {"type": "array", "minItems": 1,
                                                        "items": {"type": ["number", "string"]}}]},
                                   "unit": {"type": ["string", "null"], "maxLength": 32},
                                   "label": {"type": "string", "maxLength": 80}}}}}}},
        "covers": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"},
                                                              "minItems": 1}},
    },
}


class SheetError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _match(key: str, pattern: str) -> bool:
    """'heat.node[*].heat_load' matches 'heat.node[3].heat_load' (* = one element id)."""
    rx = "^" + re.escape(pattern).replace(r"\*", r"[^\[\]]+") + "$"
    return re.match(rx, key) is not None


def sheet_sha256(sheet: Mapping) -> str:
    return hashlib.sha256(LG.canonical_bytes(sheet)).hexdigest()


def check(sheet, allow_dev: bool = False) -> list:
    out = [f"SCHEMA: {m}" for m in _schema_errors(sheet, SCHEMA)]
    if out:
        return out
    who = sheet["confirmer"]
    if who in DEV_REVIEWERS and not allow_dev:
        out.append(f"DEV_CONFIRMER: {who!r} is the development reviewer: allowed in test fixtures only")
    elif who not in DEV_REVIEWERS and AGENT_NAMES.search(who):
        out.append(f"AGENT_CONFIRMER: {who!r}: figure values are confirmed by a person, never by an agent")
    seen = set()
    for fi, fig in enumerate(sheet["figures"]):
        for ii, it in enumerate(fig["items"]):
            where = f"figures[{fi}].items[{ii}] {it['key']}"
            if not LG.is_input_key(it["key"]):
                out.append(f"KEY: {where}: not a canonical input key (results are never read off figures)")
            if it["key"] in seen:
                out.append(f"DUPLICATE_KEY: {where}")
            seen.add(it["key"])
            if isinstance(it["value"], float) and it["value"] != it["value"]:
                out.append(f"VALUE: {where}: NaN")
    for coarse, pats in (sheet.get("covers") or {}).items():
        if not LG.is_input_key(coarse):
            out.append(f"COVERS: {coarse!r} is not a canonical input key")
        for pat in pats:
            if not any(_match(k, pat) for k in seen):
                out.append(f"COVERS: {coarse}: no sheet item matches {pat!r}")
    return out


def apply(ledger: Mapping, sheet: Mapping, *, sheet_path: str, allow_dev: bool = False) -> dict:
    """The ledger with every sheet item as a figure_confirmed entry (provenance {figure_sheet: '<path>#<sha256>',
    page, confirmer, date}); coarse holes named in covers are removed once covered."""
    errs = check(sheet, allow_dev=allow_dev)
    if errs:
        raise SheetError(errs[0].split(":", 1)[0], "; ".join(errs[:5]))
    if sheet["paper_id"] != ledger["paper_id"]:
        raise SheetError("PAPER", f"sheet for {sheet['paper_id']}, ledger for {ledger['paper_id']}")
    ref = f"{sheet_path}#{sheet_sha256(sheet)}"[:300]
    idx = LG.by_key(ledger)
    updates, new, keys = {}, [], []
    for fig in sheet["figures"]:
        for it in fig["items"]:
            key = it["key"]
            keys.append(key)
            e = idx.get(key)
            rec = {"key": key, "value": it["value"], "unit": it.get("unit"), "status": "figure_confirmed",
                   "provenance": {"figure_sheet": ref, "page": int(fig["page"]), "confirmer": sheet["confirmer"],
                                  "date": sheet["date"]},
                   "note": f"{fig['figure']}, read by a person ({sheet['method']})"
                           + (f"; printed label {it['label']!r}" if it.get("label") else "")}
            if e is None:
                new.append(rec)
            elif e["status"] == "missing":
                rec["class"] = e["class"]
                rec["affects"] = e.get("affects")
                updates[key] = rec
            else:
                raise SheetError("SHEET_OVERRIDES", f"{key} is {e['status']}: a figure reading never replaces it")
    drop = []
    for coarse, pats in (sheet.get("covers") or {}).items():
        e = idx.get(coarse)
        if e is None or e["status"] != "missing":
            continue
        if all(any(_match(k, p) for k in keys) for p in pats):
            drop.append(coarse)
    out = LG.replace_entries(ledger, updates, drop=drop)
    if new:
        out = LG.extend(out, new)
    return out


def dump(sheet: Mapping) -> str:
    return json.dumps(sheet, indent=1, ensure_ascii=False, allow_nan=False) + "\n"


__all__ = ["SCHEMA_ID", "SCHEMA", "METHODS", "DEV_REVIEWERS", "SheetError", "check", "apply", "sheet_sha256", "dump"]
