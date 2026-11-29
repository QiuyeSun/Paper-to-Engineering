"""Fallback fills validator staged as work/tools/validate_fills.py when WP3's paperflow/repro/inputs/validate_fills.py
is not present.  Standard library only; imports ai4r_schema from the staged kit next to it (../kit).

    python tools/validate_fills.py out/fills.json [--needs inputs/needs.json] [--bundle inputs/bundle] [--json f]

Checks (exit 0 = no errors, 1 = errors, 2 = usage): the ai4r-s9-fills/1 schema; one decision per need of
needs.json and no unknown need_id; an assumption only for a need whose class is algorithmic or global_physical; a
filled_source quote that contains the number and is found in the bundle file of its source_id (whitespace- and
case-insensitive).  The trusted side re-checks every fill with WP3's validator before the ledger is approved.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
_NUM = re.compile(r"(?<![A-Za-z_\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _schema():
    for base in (HERE.parent / "kit", HERE.parent):
        if (base / "ai4r_schema" / "__init__.py").is_file():
            sys.path.insert(0, str(base))
            break
    try:
        import ai4r_schema as S  # type: ignore
        return S
    except ImportError:
        from paperflow.repro import schema as S  # type: ignore
        return S


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s))).strip().casefold()


def _bundle_texts(bundle: Path) -> dict:
    """{source_id: text} from bundle files (a 'source_id: <id>' line names the source; else the file stem)."""
    out = {}
    if not bundle or not bundle.is_dir():
        return out
    for p in sorted(bundle.iterdir()):
        if not p.is_file():
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^\s*source_id\s*:\s*(\S+)", t, re.M)
        out[m.group(1) if m else p.stem] = t
    return out


def _number_in(value, quote: str) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    for tok in _NUM.findall(quote):
        try:
            if abs(float(tok) - float(value)) <= 1e-9 * max(abs(float(value)), 1e-300):
                return True
        except ValueError:
            continue
    return False


def check(fills, needs=None, bundle: Path = None) -> dict:
    S = _schema()
    errors = [{"code": "SCHEMA", "message": e} for e in S.validate(fills, "fills")]
    if errors:
        return {"ok": False, "errors": errors}
    by_need = {}
    for i, f in enumerate(fills):
        if f["need_id"] in by_need:
            errors.append({"code": "DUPLICATE_NEED", "message": f"$[{i}]: need {f['need_id']} decided twice"})
        by_need[f["need_id"]] = f
    if needs is not None:
        known = {n.get("need_id"): n for n in needs if isinstance(n, dict)}
        for nid in sorted(set(known) - set(by_need)):
            errors.append({"code": "NEED_MISSING", "message": f"need {nid} has no decision"})
        for nid in sorted(set(by_need) - set(known)):
            errors.append({"code": "UNKNOWN_NEED", "message": f"need {nid} is not in needs.json"})
        for nid, f in by_need.items():
            cls = (known.get(nid) or {}).get("class")
            if f["decision"] == "assumption" and cls == "case_data":
                errors.append({"code": "CASE_DATA_ASSUMPTION", "message": f"need {nid}: case data cannot be assumed"})
    texts = _bundle_texts(bundle) if bundle else {}
    for nid, f in sorted(by_need.items()):
        if f["decision"] != "filled_source":
            continue
        src = f.get("source") or {}
        if not _number_in(f.get("value"), src.get("quote", "")):
            errors.append({"code": "NUMBER_NOT_IN_QUOTE", "message": f"need {nid}: the value is not in the quote"})
        if bundle:
            t = texts.get(src.get("source_id"))
            if t is None:
                errors.append({"code": "UNKNOWN_SOURCE", "message": f"need {nid}: source {src.get('source_id')!r} "
                                                                    "is not in the bundle"})
            elif _norm(src.get("quote", "")) not in _norm(t):
                errors.append({"code": "QUOTE_NOT_FOUND", "message": f"need {nid}: the quote is not in its source"})
    return {"ok": not errors, "errors": errors, "n": len(fills)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="validate_fills.py")
    ap.add_argument("fills")
    ap.add_argument("--needs", default="inputs/needs.json")
    ap.add_argument("--bundle", default="inputs/bundle")
    ap.add_argument("--json", default=None)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        fills = json.loads(Path(a.fills).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"validate_fills: cannot read {a.fills}: {e}", file=sys.stderr)
        return 2
    needs = None
    if a.needs and Path(a.needs).is_file():
        needs = json.loads(Path(a.needs).read_text(encoding="utf-8"))
    rep = check(fills, needs, Path(a.bundle) if a.bundle and Path(a.bundle).is_dir() else None)
    if a.json:
        Path(a.json).write_bytes((json.dumps(rep, indent=1) + "\n").encode("utf-8"))
    for e in rep["errors"]:
        print(f"E {e['code']:<22} {e['message']}")
    print(f"validate_fills: {len(rep['errors'])} error(s)" + ("" if rep["ok"] else " - fix them"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
