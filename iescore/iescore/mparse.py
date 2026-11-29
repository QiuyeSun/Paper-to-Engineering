"""Read numeric matrices and label blocks from MATLAB/Octave ``.m`` data files.

The matrix parser follows ``scan/demo_io.py`` (``_find_matrix``/``parse_matrix``) and the label parser
follows ``evaluator/ies134eval/legacy_io.py`` (``parse_label_block``), both in this repository; they are
copied here, lightly generalised, so that iescore installs with ``pip`` alone and never imports the
scan scripts.  Only literal numeric blocks of the form ``name = [ ... ];`` are supported, which is all
the IES134 legacy data files use.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np


def read_text(path) -> str:
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", errors="surrogateescape")


def _find_matrix(text: str, name: str):
    """Return (index after '[', index of the closing ']') of ``name = [ ... ]``."""
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s*=\s*\[", text)
    if not m:
        raise KeyError(f"matrix '{name}' not found")
    s = m.end()
    e = text.find("]", s)
    if e < 0:
        raise ValueError(f"matrix '{name}' is not closed")
    return s, e


def parse_matrix(text: str, name: str) -> np.ndarray:
    """Parse ``name = [ ... ]`` into a 2-D float array.  Rows end at newlines or ';'; '%' starts a comment."""
    s, e = _find_matrix(text, name)
    rows = []
    for line in text[s:e].replace("\r", "").split("\n"):
        line = line.split("%")[0]
        for part in line.split(";"):
            vals = part.replace(",", " ").split()
            if vals:
                rows.append([float(v) for v in vals])
    if not rows:
        return np.zeros((0, 0))
    width = {len(r) for r in rows}
    if len(width) != 1:
        raise ValueError(f"matrix '{name}': ragged rows {sorted(width)}")
    return np.array(rows, dtype=float)


def parse_scalar(text: str, name: str) -> float:
    """Parse ``name = <number>;`` (first occurrence at the start of a line)."""
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s*=\s*([-+0-9.eE]+)\s*;", text)
    if not m:
        raise KeyError(f"scalar '{name}' not found")
    return float(m.group(1))


def parse_label_block(path, name: str) -> list:
    """Parse a string-array block ``name = [ "N1" "N2" ... ];`` from a ``*_text.m`` file."""
    txt = Path(path).read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"{re.escape(name)}\s*=\s*\[(.*?)\]", txt, flags=re.S)
    if not m:
        return []
    return re.findall(r'"([^"]*)"', m.group(1))
