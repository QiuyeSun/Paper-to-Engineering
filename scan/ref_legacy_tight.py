"""Tolerance-only edit of a scratch copy of legacy MAIN.m (reference for the ref-v1 fixed-point check).

usage: python -I ref_legacy_tight.py <scratch MAIN.m> <MOD_NOTE.txt>

Edits (each regex must match exactly once): cold and heat flow tolerance 0.01 -> 1e-9 t/h with loop caps
100 -> 5000 / 1000, gas tolerance 0.001 -> 1e-8 m3/h, and runpf called with pf.tol = 1e-10 p.u. (MATPOWER
default 1e-8). No equation, input or iteration formula changes: the iteration converges further towards
the same fixed point. Label: derived (numerical tolerance), not the legacy case.
"""
import difflib
import re
import sys

EDITS = [
    (r"(?m)^Tol_ERROR_C=0\.01;", "Tol_ERROR_C=1e-9;"),
    (r"(?m)^for Iter_C=1:100\b", "for Iter_C=1:5000"),
    (r"(?m)^Tol_ERROR_H=0\.01;", "Tol_ERROR_H=1e-9;"),
    (r"(?m)^for Iter_H=1:100\b", "for Iter_H=1:1000"),
    (r"(?m)^Tol_ERROR_G=0\.001;", "Tol_ERROR_G=1e-8;"),
    (r"(?m)^E_results=runpf\(E_data\);", "E_results=runpf(E_data, mpoption('pf.tol', 1e-10));"),
]


def main():
    path, note = sys.argv[1:3]
    old = open(path, encoding="utf-8", errors="surrogateescape").read()
    new = old
    for pat, rep in EDITS:
        new, n = re.subn(pat, rep, new)
        if n != 1:
            sys.exit(f"pattern {pat!r} matched {n} times")
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(new)
    lines = ["variant tight: legacy MAIN.m with tolerance-only edits (derived: numerical tolerance)",
             "given powers / inputs / equations: unchanged"]
    lines += list(difflib.unified_diff(old.splitlines(), new.splitlines(), "a/MAIN.m", "b/MAIN.m", n=0, lineterm=""))
    open(note, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("tight edits", len(EDITS))


if __name__ == "__main__":
    main()
