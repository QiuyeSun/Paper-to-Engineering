#!/usr/bin/env python3
"""Copy the design tree's experiment reports into docs/evidence/experiments/ (same sub-directory names), with
absolute local paths redacted to <ROOT>, <HOME> and <TMP> (cases/validate_cases.py redact_local_paths).

    python docs/evidence/copy_reports.py [--root DIR] [--pattern build_* --pattern fix_* ...] [--redact-existing]
                                         [--check]

--root       the directory holding design_claude_2026-10-25/ (default $AI4R_ROOT, else the directory above the
             repository); reports = top-level *.md and *.report.txt of experiments/<pattern>/
--pattern    experiment directories to copy (default: build_* fix_* harden_* xval_* release_* final_*)
--redact-existing  also redact the copies already under docs/evidence/ in place
--check      copy nothing; exit 1 if any file under docs/evidence/ still holds an absolute local path, or (when the
             design tree is present) a report of the patterns has no copy or a copy that does not match it
Copies are UTF-8 with the original line ends. The registry's report_mirrors accept a redacted copy as matching
its original (validate_cases.same_report_copy).
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent
REPO = EVIDENCE.parents[1]
DEFAULT_PATTERNS = ("build_*", "fix_*", "harden_*", "xval_*", "release_*", "final_*")


def _vc():
    spec = importlib.util.spec_from_file_location("ai4r_validate_cases", REPO / "cases" / "validate_cases.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:       # keep the original line ends
        fh.write(text)


def source_reports(root: Path, patterns) -> list:
    """(source, copy) pairs: the top-level *.md and *.report.txt of design_claude_2026-10-25/experiments/<pattern>/."""
    exp = Path(root) / "design_claude_2026-10-25" / "experiments"
    out = []
    for pat in patterns:
        for d in sorted(p for p in exp.glob(pat) if p.is_dir()):
            for f in sorted(d.iterdir()):
                if f.is_file() and (f.suffix == ".md" or f.name.endswith(".report.txt")):
                    out.append((f, EVIDENCE / "experiments" / d.name / f.name))
    return out


def copy_reports(root: Path, patterns, redact) -> list:
    out = []
    for f, dst in source_reports(root, patterns):
        with open(f, encoding="utf-8", newline="") as fh:
            text = fh.read()
        _write(dst, redact(text))
        out.append(dst.relative_to(REPO).as_posix())
    return out


def missing_or_stale(root: Path, patterns) -> list:
    """Reports of the patterns without a matching copy (empty when the design tree is absent, e.g. in a clone)."""
    vc = _vc()
    return [f"{dst.relative_to(REPO).as_posix()} ({'missing' if not dst.exists() else 'differs from its source'})"
            for f, dst in source_reports(root, patterns) if not dst.exists() or not vc.same_report_copy(f, dst)]


def residual_paths() -> list:
    rx = _vc().LOCAL_PATH_RESIDUAL
    bad = []
    for f in sorted(EVIDENCE.rglob("*")):
        if f.is_file() and f.suffix in (".md", ".txt") and f.name != Path(__file__).name:
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    bad.append(f"{f.relative_to(REPO).as_posix()}:{i}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python docs/evidence/copy_reports.py", description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.environ.get("AI4R_ROOT") or str(REPO.parent))
    ap.add_argument("--pattern", action="append", default=None)
    ap.add_argument("--redact-existing", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if not a.check:
        vc = _vc()
        done = copy_reports(Path(a.root), a.pattern or DEFAULT_PATTERNS, vc.redact_local_paths)
        print(f"copied {len(done)} reports")
        for d in done:
            print("  " + d)
        if a.redact_existing:
            n = 0
            for f in sorted(EVIDENCE.rglob("*")):
                if f.is_file() and f.suffix in (".md", ".txt"):
                    with open(f, encoding="utf-8", newline="") as fh:
                        text = fh.read()
                    new = vc.redact_local_paths(text)
                    if new != text:
                        _write(f, new)
                        n += 1
            print(f"redacted {n} existing copies")
    bad = residual_paths()
    for b in bad:
        print("absolute local path left:", b)
    stale = missing_or_stale(Path(a.root), a.pattern or DEFAULT_PATTERNS)
    for b in stale:
        print("report copy", b)
    return 1 if bad or stale else 0


if __name__ == "__main__":
    sys.exit(main())
