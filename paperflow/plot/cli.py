"""python -m paperflow.plot {validate-spec,render,check,list-concepts}

  validate-spec SPEC.json [--json]
        exit 0 valid, 2 invalid (every error with its JSON path and kind: schema / numeric_data / semantic /
        sign_convention)
  render SPEC.json --package [NAME=]DIR [--package NAME=DIR ...] --out DIR [--figure ID ...] [--formats pdf,png,svg]
         [--prefix P] [--allow-flagged]
        writes <prefix><figure_id>.{pdf,png,svg} and <prefix><figure_id>.provenance.json; all-or-nothing.
        exit 0, 2 invalid spec / ambiguous binding, 3 MissingQuantity (nothing written), 4 package problem,
        5 render error
  check FIG.provenance.json [--package NAME=DIR ...] [--rerender | --no-rerender] [--json]
        exit 0 PASS: the figure matches its packages, spec, mapping and image; 1 FAIL: a check failed; 6 PARTIAL:
        nothing failed but something was not verified (the image when the byte re-render is skipped and the tolerant
        comparison cannot decide, or the data digest after a code change)
  list-concepts [--package DIR] [--json]
        the concepts a spec may use, their IES-Results quantities and units; with --package, which are present
"""
from __future__ import annotations

import argparse
import json
import sys

from .errors import (EXIT_CHECK_FAILED, EXIT_MISSING, EXIT_OK, EXIT_PACKAGE, EXIT_PARTIAL, EXIT_RENDER, EXIT_SPEC,
                     BindingError, MissingQuantity, PackageProblem, RenderError)


def _dump(obj) -> str:
    """--json output: ASCII only (non-ASCII as \\u escapes), so it survives any console or redirect encoding."""
    return json.dumps(obj, indent=1, ensure_ascii=True)


def _packages(items) -> dict:
    out = {}
    for it in items or []:
        name, sep, path = it.partition("=")
        if not sep:
            name, path = "main", it
        if name in out:
            raise SystemExit(f"--package {name} given twice")
        out[name] = path
    return out


def cmd_validate(a) -> int:
    from .spec import load_spec, validate_spec
    try:
        doc = load_spec(a.spec)
    except (OSError, ValueError) as exc:
        print(f"INVALID: {a.spec}: not readable JSON ({exc})", file=sys.stderr)
        return EXIT_SPEC
    rep = validate_spec(doc)
    if a.json:
        print(_dump(rep.to_dict()))
    else:
        for e in rep.errors:
            print(f"  {e['path']}: [{e['kind']}] {e['message']}")
        for w in rep.warnings:
            print(f"  warning {w['path']}: {w['message']}")
        figs = [f.get("figure_id") for f in doc.get("figures", [])] if isinstance(doc, dict) else []
        print(("VALID" if rep.valid else "INVALID") + f": {a.spec} ({len(rep.errors)} errors; figures {figs})")
    return EXIT_OK if rep.valid else EXIT_SPEC


def cmd_render(a) -> int:
    from .render import render
    from .spec import SpecError
    pk = _packages(a.package)
    if not pk:
        print("render needs --package [NAME=]DIR", file=sys.stderr)
        return EXIT_SPEC
    try:
        res = render(a.spec, pk, a.out, figure_ids=a.figure or None, formats=a.formats.split(","),
                     allow_flagged=a.allow_flagged, prefix=a.prefix or "")
    except SpecError as exc:
        print(f"INVALID SPEC: {exc}", file=sys.stderr)
        return EXIT_SPEC
    except MissingQuantity as exc:
        print(f"MISSING QUANTITY: {exc}", file=sys.stderr)
        return EXIT_MISSING
    except BindingError as exc:
        print(f"BINDING: {exc}", file=sys.stderr)
        return EXIT_SPEC
    except PackageProblem as exc:
        print(f"PACKAGE: {exc}", file=sys.stderr)
        return EXIT_PACKAGE
    except RenderError as exc:
        print(f"RENDER: {exc}", file=sys.stderr)
        return EXIT_RENDER
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_SPEC
    for r in res:
        print(f"{r['figure_id']}: " + ", ".join(str(p) for p in r["files"].values()) + f", {r['provenance']}")
    return EXIT_OK


def cmd_check(a) -> int:
    from .render import check
    rr = None if a.rerender is None else a.rerender
    rep = check(a.provenance, packages=_packages(a.package) or None, rerender=rr)
    if a.json:
        print(_dump(rep.to_dict()))
    else:
        for name, ok, detail in rep.checks:
            mark = "ok  " if ok else ("n/v " if ok is None else "FAIL")
            print(f"  {mark} {name}{(': ' + detail) if detail and (not ok or name.startswith('rerender') or 'informational' in detail) else ''}")
        tail = {"PASS": "", "PARTIAL": " (nothing failed; not verified: " + ", ".join(n for n, ok, _d in rep.checks
                                                                                      if ok is None) + ")", "FAIL": ""}
        print(f"{rep.status}: {a.provenance}{tail[rep.status]}")
    return {"PASS": EXIT_OK, "PARTIAL": EXIT_PARTIAL, "FAIL": EXIT_CHECK_FAILED}[rep.status]


def cmd_list(a) -> int:
    from .mapping import default_mapping
    m = default_mapping()
    rows = m.listing()
    if a.package:
        from .bind import PackageAccess
        acc = PackageAccess("main", a.package)
        for r in rows:
            avail = []
            for alt in m.alternatives(r["concept"], r["carrier"]):      # full terms (phrase: adapter terms' meaning)
                et = r["element_type"]
                avail.append(all(acc.holds_term(t, et, r["carrier"]) for t in alt["terms"]))
            r["available"] = any(avail)
    if a.json:
        print(_dump({"mapping": m.record(), "axis_concepts": m.doc["axis_concepts"], "units": m.units, "concepts": rows}))
        return EXIT_OK
    print(f"mapping {m.version} ({m.concepts_file.name}); axis concepts: {', '.join(m.doc['axis_concepts'])}")
    for r in rows:
        alts = " | ".join(" + ".join(f"{'-' if alt['sign'] < 0 else ''}{t['table']}:{t['quantity']} [{t['unit']}]"
                                     + (f" ({t['adapter']})" if "adapter" in t else "")
                                     for t in alt["terms"]) for alt in r["alternatives"])
        mark = "" if "available" not in r else ("  [present]" if r["available"] else "  [absent]")
        print(f"  {r['concept']:<30} {r['carrier']:<8} {r['element_type']:<7} {alts}{mark}")
    return EXIT_OK


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):       # a console / redirect in a legacy code page never crashes the CLI
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="python -m paperflow.plot", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-spec", help="validate a figure spec (no numeric data, schema, semantics)")
    p.add_argument("spec")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("render", help="render figures from IES-Results packages (+ provenance sidecars)")
    p.add_argument("spec")
    p.add_argument("--package", action="append", help="[NAME=]DIR (NAME defaults to main); repeatable")
    p.add_argument("--out", required=True)
    p.add_argument("--figure", action="append", help="figure_id to render (default: all); repeatable")
    p.add_argument("--formats", default="pdf,png,svg")
    p.add_argument("--prefix", default="")
    p.add_argument("--allow-flagged", action="store_true",
                   help="draw values flagged undefined (stagnant, pruned, ...) as gaps instead of refusing")
    p.set_defaults(fn=cmd_render)
    p = sub.add_parser("check", help="re-verify a figure against its packages via its provenance sidecar")
    p.add_argument("provenance")
    p.add_argument("--package", action="append", help="NAME=DIR overriding the recorded path; repeatable")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--rerender", dest="rerender", action="store_true", default=None)
    g.add_argument("--no-rerender", dest="rerender", action="store_false")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("list-concepts", help="concepts a spec may use and their IES-Results quantities")
    p.add_argument("--package", default=None, help="mark which concepts this package holds")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_list)
    a = ap.parse_args(argv)
    return a.fn(a)
