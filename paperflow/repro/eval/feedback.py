"""feedback.json between repair rounds: leaf ids, norms and thresholds only (s9_design R5).

    build_feedback(checks, *, round, secrets=Secrets(...)) -> dict (ai4r-s9-feedback/1)
    write_feedback(path, checks, *, round, secrets) -> bytes written
    scrub_problems(text, secrets) -> [str]       what a serialized feedback would leak (empty = clean)

Kept: original-target leaves of the tiers P, S, X, J, XM, T, AGREE, F (F1, F2, F3), L1, L2 with id, tier, entry,
state, status, numeric value (a norm, ratio or count) and threshold, and a generic label.  Dropped: the R tier and
L3 (sealed), F4 and F5 (claims), S6 (the report-only copied-code scan), derived and IES134 targets (hidden), every
evaluator-side detail (paths, rows, messages, findings), S3's FABRICATION label (an oracle for printed values;
reported as LITERAL_REJECTED).  M leaves are reduced to their status (the agent knows hidden cases exist, never their
parameters).
Scrub: a numeric value equal (relative 1e-9) to a sealed value or to a trusted root component is replaced by null;
the serialized text must contain no sealed token, no seed (hex or raw), no root component's repr.  Root and seed
tokens are matched at number boundaries (S9 harden round 2): a token that is only a prefix or suffix of a longer
number (100.123456 inside 100.1234567, a decimal seed inside a longer digit run, a hex token inside a longer hex run)
is not that secret, so it neither blocks the feedback nor counts as a leak; the exact token still fails closed.
"""
from __future__ import annotations

import json
import math
import string
from dataclasses import dataclass, field
from pathlib import Path

from . import rules as RU

KEEP_TIERS = ("P", "S", "X", "J", "XM", "T", "AGREE", "F", "L", "M")
DROP_LEAVES = ("F4", "F5", "L3", "R", "S6")      # S6: the copied-code report is not an oracle for evading it
LABEL_MAP = {"FABRICATION_LITERAL": "LITERAL_REJECTED", "INPUT_HARDCODED": "LITERAL_REJECTED"}


@dataclass
class Secrets:
    sealed_values: list = field(default_factory=list)     # floats
    sealed_tokens: list = field(default_factory=list)     # strings (published.sealed_tokens)
    root_values: list = field(default_factory=list)       # floats: trusted root components
    seeds: list = field(default_factory=list)             # bytes


def _hits(v: float, values, min_digits: int) -> bool:
    """v equals (relative 1e-9) a secret value that carries information (>= min_digits significant digits: 1.0,
    0.5 or 3 are not secrets)."""
    from ..kit.rules import significant_digits
    for s in values:
        try:
            s = float(s)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(s) or s == 0.0 or significant_digits(repr(s)) < min_digits:
            continue
        if abs(v - s) <= 1e-9 * abs(s):
            return True
    return False


STATUS_ONLY_BLIND = ("AGREE", "XM")    # blind runs (meeting 2026-11-04, T1): distance-to-reference norms are not shown


def build_feedback(checks, *, round: int, secrets: Secrets = None, entries=None, status_only=()) -> dict:
    """entries: the original-target matrix entry ids the agent may hear about (checks of any other entry, e.g. an
    IES134 or derived target, are dropped); None keeps every entry not named like a hidden run.
    status_only: check ids (exact, e.g. 'AGREE', 'XM') whose value and threshold are withheld; a blind run passes
    STATUS_ONLY_BLIND, because AGREE is the candidate's normalized distance to the trusted reference solution and XM
    its residual at the trusted root, i.e. a gap to the answer (XM.path, a fit of the candidate's own rows, stays)."""
    status_only = set(status_only or ())
    secrets = secrets or Secrets()
    allowed = None if entries is None else set(entries)
    leaves = []
    for c in sorted(checks, key=RU.sort_key):
        lf = RU.leaf_of(c["id"])
        if c["tier"] not in KEEP_TIERS or lf in DROP_LEAVES:
            continue
        ent = c.get("entry") or ""
        if allowed is not None and ent and ent not in allowed:
            continue
        if ent.startswith(("m1.", "m2.", "m3.", "m4.", "ies134.", "l3.")):
            if lf not in ("M1", "M2", "M3", "M4"):
                continue
        rec = {"id": c["id"], "tier": c["tier"], "status": c["status"], "binding": c["binding"]}
        if c["tier"] == "M":
            rec["label"] = "NOT_GENERAL" if c["status"] == "FAIL" else None
            leaves.append(rec)
            continue
        rec["entry"] = c.get("entry")
        rec["state"] = c.get("state")
        val, thr = c.get("value"), c.get("threshold")
        if c["id"] in status_only:
            rec["value"] = rec["threshold"] = None
            rec["label"] = LABEL_MAP.get(c.get("label"), c.get("label"))
            rec["withheld"] = "value withheld in a blind run"
            leaves.append(rec)
            continue
        for k, x in (("value", val), ("threshold", thr)):
            if isinstance(x, bool) or x is None:
                rec[k] = x
            elif isinstance(x, (int, float)):
                fx = float(x)
                rec[k] = None if _hits(fx, secrets.sealed_values, 3) or _hits(fx, secrets.root_values, 6) else x
            else:
                rec[k] = x if x in ("inf", "-inf", "nan") or (isinstance(x, str) and len(x) <= 40 and
                                                             not any(ch.isdigit() for ch in x)) else None
        lab = c.get("label")
        rec["label"] = LABEL_MAP.get(lab, lab)
        leaves.append(rec)
    n_fail = sum(1 for r in leaves if r["status"] == "FAIL" and r["binding"])
    doc = {"schema": "ai4r-s9-feedback/1", "round": int(round), "binding_failures": n_fail,
           "note": "leaf ids, norms and thresholds only; hidden cases, published values and references are never "
                   "shown", "leaves": leaves}
    probs = scrub_problems(json.dumps(doc, sort_keys=True), secrets)
    if probs:
        raise ValueError("feedback would leak: " + "; ".join(probs[:3]))
    return doc


_HEX = frozenset(string.hexdigits)
_DEC = frozenset(string.digits)


def bounded_in(token: str, text: str, *, hex_token: bool = False) -> bool:
    """True when `token` occurs in `text` as a whole number: the character before it does not extend a number ending
    in the token's first character, and the character after it does not extend one starting with its last (decimal
    tokens: a digit, or a '.' that sits between digits; hex tokens: a hex digit).  A token whose first or last
    character is not a digit (a sign, a brace, a letter of a decimal token's exponent) is not bounded on that side,
    so a JSON document or a signed repr still matches as a plain substring there."""
    if not token:
        return False
    cont = _HEX if hex_token else _DEC
    n, start = len(text), 0
    while True:
        i = text.find(token, start)
        if i < 0:
            return False
        j = i + len(token)
        ok = True
        if token[0] in cont and i > 0:
            b = text[i - 1]
            if b in cont or (not hex_token and b == "." and i >= 2 and text[i - 2] in _DEC):
                ok = False
        if ok and token[-1] in cont and j < n:
            a = text[j]
            if a in cont or (not hex_token and a == "." and j + 1 < n and text[j + 1] in _DEC):
                ok = False
        if ok:
            return True
        start = i + 1


def _is_hex_token(tok: str) -> bool:
    return bool(tok) and all(ch in _HEX for ch in tok) and not all(ch in _DEC for ch in tok)


def scrub_problems(text: str, secrets: Secrets) -> list:
    out = []
    for t in secrets.sealed_tokens:
        if t and t in text:
            out.append("a sealed token")
    for s in secrets.seeds:
        if not s:
            continue
        raw = s.decode("latin-1") if len(s) >= 8 else None
        if bounded_in(s.hex(), text, hex_token=True) or \
                (raw is not None and bounded_in(raw, text, hex_token=_is_hex_token(raw))):
            out.append("a seed")
    from ..kit.rules import significant_digits
    for v in secrets.root_values:
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(fv):
            continue
        for tok in sorted({repr(fv), f"{fv:.12g}"}):
            if significant_digits(tok) >= 6 and bounded_in(tok, text):
                out.append("a root component")
                break
    return out


def write_feedback(path, checks, *, round: int, secrets: Secrets = None, entries=None) -> bytes:
    doc = build_feedback(checks, round=round, secrets=secrets, entries=entries)
    data = (json.dumps(doc, sort_keys=True, indent=1) + "\n").encode("utf-8")
    Path(path).write_bytes(data)
    return data
