"""MathML next to the LaTeX of an equation, shown by the page without a script.

Only markup made here is kept: a "mathml" field that came with the data is dropped first, and an equation that the
converter does not know stays LaTeX text."""
import functools
import re

BAD = re.compile(r"<(?!/?(?:math|mi|mn|mo|ms|mtext|mrow|mfrac|msqrt|mroot|msub|msup|msubsup|munder|mover|munderover|mtable|mtr|mtd"
                 r"|mspace|mstyle|mpadded|mphantom|menclose)\b)|\son\w+\s*=|\b(?:href|src|style|actiontype)\s*=|\\\\|javascript|<mi>\\", re.I)


# the formulas of a markdown text; code spans and fences come first in the pattern, so nothing inside them is a formula.
# app.js (MATH_RE) splits the same text with the same pattern and looks each formula up in the table made here.
SPAN = re.compile(r"```.*?```|`[^`\n]+`|\\\[(.+?)\\\]|\\\((.+?)\\\)|\$\$(.+?)\$\$|(?<![\\$\w])\$(?!\s)([^$\n]{1,300}?)(?<!\s)\$(?![\w$])", re.S)
MAX_SPANS = 400


@functools.lru_cache(maxsize=4096)
def one(tex):
    """The MathML of one formula, or None when the converter is absent or does not know the formula."""
    try:
        from latex2mathml.converter import convert
        t = convert(re.sub(r"\\!", "", tex))
    except Exception:  # noqa: BLE001  (ImportError included)
        return None
    return t if t.startswith("<math") and not BAD.search(t) else None


def add(rows):
    for k in rows:
        k.pop("mathml", None)
        t = one(str(k.get("latex") or "").strip().strip("$"))
        if t:
            k["mathml"] = t
    return rows


def table(*texts):
    """{formula: MathML} for every formula in the given markdown texts; blanks in a formula are collapsed to one."""
    out = {}
    for s in texts:
        for m in SPAN.finditer(s if isinstance(s, str) else ""):
            tex = " ".join(next((g for g in m.groups() if g), "").split())
            if tex and tex not in out and len(out) < MAX_SPANS:
                t = one(tex)
                if t:
                    out[tex] = t
    return out
