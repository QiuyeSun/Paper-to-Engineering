"""MathML next to the LaTeX of an equation, shown by the page without a script.

Only markup made here is kept: a "mathml" field that came with the data is dropped first, and an equation that the
converter does not know stays LaTeX text."""
import re

BAD = re.compile(r"<(?!/?(?:math|m[a-z]+)\b)|\son\w+\s*=|\b(?:href|src|style|actiontype)\s*=|\\\\|javascript|<mi>\\", re.I)


def add(rows):
    try:
        from latex2mathml.converter import convert
    except ImportError:
        convert = None
    for k in rows:
        k.pop("mathml", None)
        if convert is None:
            continue
        try:
            t = convert(str(k.get("latex") or "").strip().strip("$"))
        except Exception:  # noqa: BLE001
            continue
        if t.startswith("<math") and not BAD.search(t):
            k["mathml"] = t
    return rows
