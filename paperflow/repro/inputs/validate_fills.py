"""Deterministic checker of session B's fills (ai4r-s9-fills/1); run by the agent in its sandbox and by the harness.

    python validate_fills.py out/fills.json --needs inputs/needs.json --bundle inputs/bundle [--json report.json]
    trusted side, against the pristine origins:  [--trusted --pack <literature_pack> --sources <sources.yaml>]

Inside a sandbox it uses only the standard library plus the staged kit (ai4r_schema with units_s9.json,
pf_read_validate + units.v1.json); in the repository it imports paperflow.repro.schema and paperflow.read.validate.  The quote
normaliser is paperflow.read.validate's (NFKC, HTML table cells, markdown escapes, dashes, whitespace; exact /
loose / LaTeX-free levels), the same one S8 and cardcheck use.

Error codes (one fill can raise several):
  SCHEMA                  the fills JSON schema (a JSON array of {need_id, decision, value, unit, source, rationale,
                          range})
  UNKNOWN_NEED / DUPLICATE_NEED / NEED_UNDECIDED   one decision per need of needs.json, no other need ids
  UNKNOWN_SOURCE          filled_source: the source_id is not a bundle source (trusted: not in the pack manifest
                          or inputs/sources.yaml either)
  SOURCE_SHA              trusted: the bundle's origin no longer has the registered sha256
  FIGURE_VALUE            filled_source whose locator names a figure: values are never read off figures here
  QUOTE_NOT_FOUND         the quote is not in the source (a fabricated quote)
  QUOTE_PAGE              the quote is in the source but not on the cited page
  NUMBER_NOT_IN_QUOTE     the value is neither printed in the quote nor an S8-style derived expression of printed
                          numbers ("derived: <expression>" in the rationale, checked like paperflow.read)
  EXPRESSION_INVALID      the derived expression fails paperflow.read.validate.check_expression
  STRING_NOT_IN_QUOTE     a text / id value that the quote does not contain
  UNIT_INVALID            an unknown unit, or one of another dimension than the need's
  CASE_DATA_ASSUMPTION    an assumption for a case_data need (topology, loads, impedances, ratings: never assumed)
  ASSUMPTION_NO_RANGE     an assumption without a registered range: numeric [lo, hi], or a list of >= 2 distinct
                          strings, its categorical alternatives (interface I4)
  RANGE_INVALID           lo > hi, a numeric value outside its range, or a value that is not one of the categorical
                          alternatives
  ASSUMPTION_NO_RATIONALE an assumption without a rationale
Exit code 0 = no errors, 1 = errors, 2 = usage.  report["accepted"] lists the need ids whose decision may enter the
ledger (inputs/ledger.py apply_fills).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _d in (HERE, HERE.parent, HERE.parent / "kit"):
    if ((_d / "ai4r_schema").is_dir() or (_d / "pf_read_validate.py").is_file()) and str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

CODES = ("SCHEMA", "UNKNOWN_NEED", "DUPLICATE_NEED", "NEED_UNDECIDED", "UNKNOWN_SOURCE", "SOURCE_SHA", "FIGURE_VALUE",
         "QUOTE_NOT_FOUND", "QUOTE_PAGE", "NUMBER_NOT_IN_QUOTE", "EXPRESSION_INVALID", "STRING_NOT_IN_QUOTE",
         "UNIT_INVALID", "CASE_DATA_ASSUMPTION", "ASSUMPTION_NO_RANGE", "RANGE_INVALID", "ASSUMPTION_NO_RATIONALE")
_PAGE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_FIG = re.compile(r"\bfig(?:ure)?s?\.?\s*\d", re.I)
_DERIVED = re.compile(r"derived\s*:\s*([0-9eE+\-*/().^ \t×·]+)")


# ===================================================================================================== imports
def schema_module():
    try:
        from paperflow.repro import schema as S  # type: ignore
        return S
    except ImportError:
        import ai4r_schema as S  # type: ignore
        return S


def normaliser():
    try:
        from paperflow.read import validate as V  # type: ignore
        return V, "paperflow.read.validate"
    except ImportError:
        pass
    try:
        import pf_read_validate as V  # type: ignore
        return V, "pf_read_validate"
    except ImportError:
        return None, "fallback"


def _fallback_norm(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s))).strip().casefold()


# ===================================================================================================== sources
def pages_of(text: str) -> dict:
    """{page: text} of a bundle file with '<!-- page N -->' markers (text before the first marker is page 0)."""
    out, page, buf = {}, 0, []
    for line in text.splitlines():
        m = _PAGE.search(line)
        if m:
            out[page] = out.get(page, "") + "\n".join(buf)
            page, buf = int(m.group(1)), []
        else:
            buf.append(line)
    out[page] = out.get(page, "") + "\n".join(buf)
    return out


def bundle_sources(bundle_dir: Path) -> dict:
    """{source_id: {"text", "pages", "file", "meta"}}: bundle/index.json when present, else each file's
    'source_id:' line."""
    out = {}
    b = Path(bundle_dir)
    if not b.is_dir():
        return out
    idx = b / "index.json"
    if idx.is_file():
        index = json.loads(idx.read_text(encoding="utf-8"))
        for s in index.get("sources") or []:
            f = b / Path(s["file"]).name
            if f.is_file():
                t = f.read_text(encoding="utf-8")
                out[s["source_id"]] = {"text": t, "pages": pages_of(t), "file": f, "meta": s}
        return out
    for f in sorted(b.iterdir()):
        if f.is_file() and f.suffix in (".md", ".txt"):
            t = f.read_text(encoding="utf-8")
            m = re.search(r"^\s*source_id\s*:\s*(\S+)", t, re.M)
            out[m.group(1) if m else f.stem] = {"text": t, "pages": pages_of(t), "file": f, "meta": {}}
    return out


class _Matcher:
    def __init__(self, V):
        self.V = V

    def where(self, quote: str, pages: dict) -> list:
        """Pages whose text contains the quote (normalised: exact, loose or LaTeX-free level)."""
        if not str(quote).strip():
            return []
        if self.V is not None:
            return self.V.Corpus(list(pages.values()), pages).pages_of(quote)
        q = _fallback_norm(quote)
        return sorted(p for p, t in pages.items() if q in _fallback_norm(t))


# ===================================================================================================== checks
def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))


def _categorical(rng) -> bool:
    """Interface I4 (same rule as inputs/ledger.py is_categorical_range): >= 2 distinct non-empty strings."""
    return isinstance(rng, list) and len(rng) >= 2 and all(isinstance(r, str) and r for r in rng) and \
        len(set(rng)) == len(rng)


def check_fills(fills, needs, sources: dict, *, trusted_origin=None) -> dict:
    """Report {ok, errors[{code, need_id, path, message}], warnings, accepted, decisions, normaliser}.
    `sources` = bundle_sources(); `trusted_origin(source_id, meta) -> (pages or None, error code or None)` re-reads
    the pristine origin on the trusted side."""
    S = schema_module()
    V, vname = normaliser()
    M = _Matcher(V)
    units = None
    if V is not None:
        try:
            units = V.Units(V._default_file("units.v1.json"))
            if hasattr(S, "s9_units"):                  # units.v1 + schema/units_s9.json (A9)
                units = S.s9_units(units)
        except (OSError, ValueError, KeyError):
            units = None
    errors, warnings, accepted = [], [], []

    def err(code, nid, path, msg):
        errors.append({"code": code, "need_id": nid, "path": path, "message": msg})

    for m in S.validate(fills, "fills"):
        err("SCHEMA", None, m.split(":", 1)[0], m)
    if not isinstance(fills, list):
        return {"ok": False, "errors": errors, "warnings": warnings, "accepted": [], "decisions": {},
                "normaliser": vname}
    need_by = {n["need_id"]: n for n in needs}
    seen, decisions = set(), {}
    for i, f in enumerate(fills):
        path = f"$[{i}]"
        if not isinstance(f, dict):
            continue
        nid = f.get("need_id")
        dec = f.get("decision")
        decisions[dec] = decisions.get(dec, 0) + 1
        n = need_by.get(nid)
        if n is None:
            err("UNKNOWN_NEED", nid, path, f"need_id {nid!r} is not in needs.json")
            continue
        if nid in seen:
            err("DUPLICATE_NEED", nid, path, f"{nid} decided twice")
            continue
        seen.add(nid)
        before = len(errors)
        if dec == "filled_source":
            _check_source_fill(f, n, path, sources, M, V, units, err, trusted_origin)
        elif dec == "assumption":
            _check_assumption(f, n, path, err)
        if dec in ("filled_source", "assumption") and len(errors) == before and not _schema_bad(S, f):
            accepted.append(nid)
    for nid in need_by:
        if nid not in seen:
            err("NEED_UNDECIDED", nid, "$", f"no decision for {nid} ({need_by[nid].get('key')})")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "accepted": sorted(accepted),
            "decisions": decisions, "normaliser": vname}


def _schema_bad(S, f) -> bool:
    return bool(S.validate([f], "fills"))


def _check_source_fill(f, n, path, sources, M, V, units, err, trusted_origin):
    nid = f.get("need_id")
    src = f.get("source") if isinstance(f.get("source"), dict) else {}
    sid = src.get("source_id")
    if sid not in sources:
        err("UNKNOWN_SOURCE", nid, f"{path}.source.source_id", f"{sid!r} is not a source of the bundle")
        return
    loc = str(src.get("locator") or "")
    if _FIG.search(loc):
        err("FIGURE_VALUE", nid, f"{path}.source.locator", f"{loc!r} names a figure: figure values enter only "
                                                            "through a human-confirmed figure sheet")
    quote = str(src.get("quote") or "")
    pages = sources[sid]["pages"]
    if trusted_origin is not None:
        opages, code = trusted_origin(sid, sources[sid].get("meta") or {})
        if code:
            err(code, nid, f"{path}.source.source_id", f"{sid}: the origin does not verify ({code})")
            return
        if opages is not None:
            pages = opages
    found = M.where(quote, pages)
    page = src.get("page")
    if not found:
        err("QUOTE_NOT_FOUND", nid, f"{path}.source.quote", f"the quote is not in {sid}")
        return
    if page not in found:
        err("QUOTE_PAGE", nid, f"{path}.source.page", f"the quote is on page(s) {found} of {sid}, not page {page}")
    _check_value(f, n, path, quote, V, units, err)


def _check_value(f, n, path, quote, V, units, err):
    nid = f.get("need_id")
    val = f.get("value")
    vals = val if isinstance(val, list) else [val]
    expr = None
    m = _DERIVED.search(str(f.get("rationale") or ""))
    if m:
        expr = m.group(1).strip()
    for v in vals:
        if _num(v):
            nums = V.numbers_in(quote) if V is not None else {float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", quote)}
            hit = V.number_in(float(v), nums) if V is not None else \
                ("ok" if any(abs(x - float(v)) <= 1e-9 * max(1.0, abs(float(v))) for x in nums) else None)
            if hit == "ok":
                continue
            if expr and V is not None:
                issues, _ = V.check_expression(v, expr, quote)
                bad = [i for i in issues if i[0] == "E"]
                if bad:
                    err("EXPRESSION_INVALID", nid, f"{path}.rationale", "; ".join(i[2] for i in bad))
                continue
            err("NUMBER_NOT_IN_QUOTE", nid, f"{path}.value", f"{v!r} is not printed in the quote (and no valid "
                                                            "'derived: <expression>' of printed numbers is given)")
        elif isinstance(v, str):
            ok = V.string_in(v, quote) if V is not None else _fallback_norm(v) in _fallback_norm(quote)
            if not ok:
                err("STRING_NOT_IN_QUOTE", nid, f"{path}.value", f"{v!r} does not occur in the quote")
    unit, nunit = f.get("unit"), n.get("unit")
    if units is not None and unit not in (None, ""):
        cu = units.canon(unit)
        if cu is None:
            err("UNIT_INVALID", nid, f"{path}.unit", f"unknown unit {unit!r} (units.v1.json + units_s9.json)")
        elif nunit not in (None, "") and units.canon(nunit) is not None and \
                not units.dims_compatible(units.dim(cu), units.dim(nunit)):
            err("UNIT_INVALID", nid, f"{path}.unit", f"{unit!r} is not a unit of the need's dimension ({nunit!r})")


def _check_assumption(f, n, path, err):
    nid = f.get("need_id")
    if n.get("class") == "case_data":
        err("CASE_DATA_ASSUMPTION", nid, f"{path}.decision",
            f"{n.get('key')} is case data (topology, loads, impedances, ratings): filled_source or missing, never "
            "an assumption")
    rng = f.get("range")
    if _categorical(rng):
        v = f.get("value")
        for x in (v if isinstance(v, list) else [v]):
            if not isinstance(x, str) or x not in rng:
                err("RANGE_INVALID", nid, f"{path}.value", f"{x!r} is not one of the alternatives {rng}")
    elif not (isinstance(rng, list) and len(rng) == 2 and all(_num(x) for x in rng)):
        err("ASSUMPTION_NO_RANGE", nid, f"{path}.range", "an assumption needs a registered range [lo, hi] or a list "
                                                          "of its categorical alternatives")
    else:
        if rng[0] > rng[1]:
            err("RANGE_INVALID", nid, f"{path}.range", f"lo {rng[0]} > hi {rng[1]}")
        v = f.get("value")
        if _num(v) and not (rng[0] <= v <= rng[1]):
            err("RANGE_INVALID", nid, f"{path}.value", f"{v} outside [{rng[0]}, {rng[1]}]")
    if len(str(f.get("rationale") or "").strip()) < 10:
        err("ASSUMPTION_NO_RATIONALE", nid, f"{path}.rationale", "an assumption needs a rationale")


# ===================================================================================================== trusted
def trusted_origin_checker(pack_root, sources_yaml=None, repo=None):
    """(source_id, bundle meta) -> (origin pages or None, error code or None) on the trusted side: a pack source is
    re-rendered from the pack's content_list (its sha256 checked against the bundle index and the pack manifest);
    a registered open source is checked against inputs/sources.yaml."""
    from paperflow.repro.inputs import search as SR
    pack = SR.Pack(pack_root)
    srcs = SR.load_sources(sources_yaml) if sources_yaml else SR.load_sources()
    rp = Path(repo) if repo else SR.REPO

    def check(sid, meta):
        if sid.startswith("pack:"):
            pid = sid.split(":", 1)[1]
            if pid not in pack.papers:
                return None, "UNKNOWN_SOURCE"
            org = pack.origin(pid)
            want = ((pack.papers[pid].get("files") or {}).get("mineru4_dir") or {}).get("files", {}) \
                .get("content_list.json")
            if (meta.get("origin") or {}).get("sha256") not in (None, org["sha256"]) or \
                    (want and org["path"].endswith("mineru4/content_list.json") and want != org["sha256"]):
                return None, "SOURCE_SHA"
            pages = {}
            for p, _, t in pack.blocks(pid):
                pages[p] = pages.get(p, "") + "\n" + t
            return pages, None
        try:
            s = SR.registered_source(sid, srcs)
            SR.verify_registered(s, rp)
        except SR.BundleError as e:
            return None, e.code
        return None, None

    return check


# ===================================================================================================== CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="check session B's fills.json")
    ap.add_argument("fills")
    ap.add_argument("--needs", default="inputs/needs.json")
    ap.add_argument("--bundle", default="inputs/bundle")
    ap.add_argument("--json", default=None)
    ap.add_argument("--trusted", action="store_true")
    ap.add_argument("--pack", default=None)
    ap.add_argument("--sources", default=None)
    a = ap.parse_args(argv)
    try:
        fills = json.loads(Path(a.fills).read_text(encoding="utf-8"))
        needs = json.loads(Path(a.needs).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"usage error: {e}", file=sys.stderr)
        return 2
    origin = trusted_origin_checker(a.pack, a.sources) if a.trusted else None
    rep = check_fills(fills, needs, bundle_sources(Path(a.bundle)), trusted_origin=origin)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for e in rep["errors"]:
        print(f"E {e['code']} {e['need_id']} {e['path']}: {e['message']}")
    print(f"{'OK' if rep['ok'] else 'FAIL'}: {len(rep['errors'])} error(s); accepted {len(rep['accepted'])} "
          f"(normaliser {rep['normaliser']})")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
