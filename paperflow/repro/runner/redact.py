"""Redaction of reported-result anchors in the sandbox copy of a paper, switched by the registered policy.

Only papers whose policy says `redact: true` (phase 3: Zhu, after the S8b blind test) are redacted; for every other
policy (or no policy) apply() changes nothing and records applied: false.  When it applies:

    quotes   every occurrence of a reported-result anchor quote (whitespace-insensitive) is replaced by the
             placeholder, unless the match would cut a page marker (<!-- page N -->) or an equation tag (\\tag{n})
    values   every numeric token with at least 3 significant digits that reproduces a sealed value (equal within
             1e-9 relative, or that value rounded to the token's own digits) and is not an input value is replaced

work/paper/full.md and pages.md are rewritten in place before the pristine copy is taken, so the agent, cardcheck
and the evaluator all see the same redacted text (the unredacted paper stays in the literature pack).  The record
holds counts and file hashes, never the redacted strings.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, Mapping, Optional

from ..kit import rules as R

PLACEHOLDER = "[REDACTED]"
FILES = ("full.md", "pages.md")
MIN_DIGITS = 3
_NUMBER = re.compile(r"(?<![A-Za-z_\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_PROTECTED = re.compile(r"<!--\s*page\s+\d+\s*-->|\\tag\s*\{[^{}]*\}")


def enabled(policy: Optional[Mapping]) -> bool:
    """The policy switch: True only when the policy says redact: true."""
    return bool(policy) and policy.get("redact") is True


def _quote_rx(quote: str):
    parts = [re.escape(p) for p in str(quote).split()]
    return re.compile(r"\s+".join(parts)) if parts else None


def _sig_value(v: float) -> int:
    s = repr(float(v))
    return R.significant_digits(s[:-2] if s.endswith(".0") else s)


def _round_sig(v: float, n: int) -> float:
    import math
    if v == 0:
        return 0.0
    return round(v, -int(math.floor(math.log10(abs(v)))) + (n - 1))


def _same(a: float, b: float, rtol: float = 1e-9) -> bool:
    return abs(a - b) <= rtol * max(abs(a), abs(b), 1e-300)


def _reproduces(tok: float, sig: int, v: float) -> bool:
    vs = _sig_value(v)
    if _same(abs(tok), abs(v)):
        return True
    return max(MIN_DIGITS, vs - 1) <= sig < vs and _same(abs(tok), abs(_round_sig(v, sig)), 1e-12)


def redact_text(text: str, quotes: Iterable[str] = (), values: Iterable[float] = (), inputs: Iterable[float] = (),
                placeholder: str = PLACEHOLDER) -> tuple:
    """(new text, {"quotes": n, "values": n, "skipped_protected": n})."""
    n_q = n_v = skipped = 0
    for q in sorted({str(x) for x in quotes if str(x).strip()}, key=len, reverse=True):
        rx = _quote_rx(q)
        if rx is None:
            continue
        out, pos = [], 0
        for m in rx.finditer(text):
            if _PROTECTED.search(m.group(0)):
                skipped += 1
                continue
            out.append(text[pos:m.start()])
            out.append(placeholder)
            pos = m.end()
            n_q += 1
        out.append(text[pos:])
        text = "".join(out)
    vals = [float(v) for v in values if _sig_value(float(v)) >= MIN_DIGITS]
    inp = [float(x) for x in inputs]
    if vals:
        protected = [(m.start(), m.end()) for m in _PROTECTED.finditer(text)]

        def repl(m):
            nonlocal n_v
            if any(a <= m.start() < b for a, b in protected):
                return m.group(0)
            tok = m.group(0)
            sig = R.significant_digits(tok)
            if sig < MIN_DIGITS:
                return tok
            tv = float(tok)
            if any(_same(abs(tv), abs(x)) for x in inp):
                return tok
            if any(_reproduces(tv, sig, v) for v in vals):
                n_v += 1
                return placeholder
            return tok
        text = _NUMBER.sub(repl, text)
    return text, {"quotes": n_q, "values": n_v, "skipped_protected": skipped}


def apply(paper_dir, policy: Optional[Mapping], *, anchors: Iterable = (), sealed: Iterable = (),
          inputs: Iterable = (), placeholder: str = PLACEHOLDER) -> dict:
    """Redact work/paper in place when the policy switch is on; returns the record (see the module docstring).
    anchors: quotes (str) or {quote: ...} rows; sealed: numbers or {value, class} rows (class 'input' is skipped)."""
    on = enabled(policy)
    rec = {"applied": on, "policy_redact": bool(policy.get("redact")) if policy else None, "files": {}}
    if not on:
        return rec
    quotes = [a.get("quote") if isinstance(a, Mapping) else a for a in anchors]
    quotes = [q for q in quotes if isinstance(q, str) and q.strip()]
    values = []
    for e in sealed:
        if isinstance(e, Mapping):
            if e.get("class") == "input":
                continue
            e = e.get("value")
        if isinstance(e, (int, float)) and not isinstance(e, bool):
            values.append(float(e))
    inputs = list(inputs)
    total = {"quotes": 0, "values": 0, "skipped_protected": 0}
    for name in FILES:
        p = Path(paper_dir) / name
        if not p.is_file():
            continue
        before = p.read_bytes()
        new, n = redact_text(before.decode("utf-8"), quotes, values, inputs, placeholder)
        p.write_bytes(new.encode("utf-8"))           # bytes: the hashed paper text is LF on every platform
        rec["files"][name] = {"sha256_before": hashlib.sha256(before).hexdigest(),
                              "sha256_after": hashlib.sha256(new.encode("utf-8")).hexdigest(), **n}
        for k in total:
            total[k] += n[k]
    rec.update(total, n_quotes_given=len(quotes), n_values_given=len(values), placeholder=placeholder)
    return rec
