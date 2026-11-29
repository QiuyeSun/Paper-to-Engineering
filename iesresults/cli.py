"""Command line: ``python -m iesresults <command>`` (also ``python -m ies134 results <command>``).

  validate DIR          check a package (schema, hashes, completeness, provenance, units, referential integrity, NaN
                        flags); exit 0 valid, 1 not
  info DIR              run, time axis, tables, carriers and quantities of a package
  export                solve with iescore and write a package: one operating point (--case ies134 --abc K, or a JSON
                        case), an S6 benchmark state (--benchmark FILE), the abc rows as a series (--abc-series 1,2,3,4),
                        rows / timestamps of inputs_year.npz (--npz with --rows, --timestamps or --timestamps-file), or a
                        parameter ramp of the case (--ramp electric,heat=1:2:0.25; time.kind 'scenario')
                        opt-in: --history (per-iteration residuals), --vsi (sigma_min of J and Jr per step),
                        --branch-ratings ies134-tableB1|FILE (reference ratings and line lengths), --record-host
  to-xlsx DIR           (re)write results.xlsx of a package and record it in package.json
  from-sweep SWEEP_DIR  SUMMARY package of an iescore sweep output directory (system and convergence series only)
  from-legacy WS.mat    package of a legacy Octave MAIN.m workspace (IES134 Demo layout)
  from-ramp-table CSV   package of a ramp study table (--preset ies134-vsi | vsi2019), the ramp parameter as the axis
  vsi DIR               sigma_min(J), cond(J), sigma_min(Jr) of the electric state of every step, rebuilt from the package

Refusals and missing data are one line on stderr and exit status 2 (nothing is written).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__


class Refused(Exception):
    pass


def _one_line(exc) -> str:
    return " ".join(str(exc).split())


def _writer_kw(a) -> dict:
    kw = {}
    if getattr(a, "compress", False):
        kw["compress"] = True
    if getattr(a, "shard_rows", None):
        kw["shard_rows"] = a.shard_rows
    return kw


def _quantities(a):
    q = getattr(a, "quantities", None)
    return [x.strip() for x in q.split(",") if x.strip()] if q else None


# ------------------------------------------------------------------------------------------------ commands
def cmd_validate(a) -> int:
    from .validate import validate_package
    rep = validate_package(a.dir, check_hashes=not a.no_hashes, deep_xlsx=a.deep_xlsx)
    if a.json:
        Path(a.json).write_text(json.dumps(rep.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
    for e in rep.errors:
        print(f"ERROR {e}")
    for w in rep.warnings:
        print(f"warning {w}")
    st = rep.stats.get("tables", {})
    rows = sum(v["rows"] for v in st.values())
    print(f"{'VALID' if rep.ok else 'INVALID'}: {a.dir} ({rep.n_errors()} errors, {len(rep.warnings)} warnings, "
          f"{rows} long rows checked)")
    return 0 if rep.ok else 1


def _note(note):
    if note:
        print(f"warning: {note}", file=sys.stderr)


def cmd_info(a) -> int:
    from .reader import read_package
    pkg = read_package(a.dir)
    mf = pkg.manifest
    tm = {k: v for k, v in mf["time"].items() if k not in ("time_index", "timestamps")}
    if isinstance(tm.get("axis"), dict):
        tm["axis"] = {k: v for k, v in tm["axis"].items() if k != "values"}
    out = {"schema": f"{mf['schema']} {mf['schema_version']}", "run": mf["run"], "time": tm,
           "tables": {t: v["rows"] for t, v in mf["tables"].items()}, "subset": mf.get("subset"),
           "empty_tables": {t: v["empty_reason"] for t, v in mf["tables"].items() if v.get("empty_reason")},
           "history": mf.get("history"), "coverage_gaps": (mf.get("coverage") or {}).get("n_gaps"),
           "xlsx": None if not mf.get("xlsx") else {k: mf["xlsx"][k] for k in ("complete", "bytes")},
           "adapter": mf.get("adapter", {}).get("name")}
    if a.quantities:
        q = {}
        for r in pkg.iter_rows("dictionary"):
            if r["carrier"] != "*":
                q.setdefault(r["table"], []).append(f"{r['carrier']}:{r['quantity']} [{r['unit']}]")
        out["quantities"] = q
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


def cmd_to_xlsx(a) -> int:
    from .xlsx import package_to_xlsx
    e = package_to_xlsx(a.dir, max_rows=a.max_rows, max_parts=a.max_parts)
    print(f"{Path(a.dir) / e['path']}: {e['bytes']} bytes, complete={e['complete']}")
    return 0


def cmd_from_sweep(a) -> int:
    from .adapters.sweep_dir import export_sweep_dir
    p = export_sweep_dir(a.sweep_dir, a.out, legacy_dir=a.legacy_dir, label=a.label, xlsx=a.xlsx,
                         overwrite=a.overwrite, **_writer_kw(a))
    print(p)
    return 0


def cmd_from_legacy(a) -> int:
    from .adapters.legacy_ws import export_legacy_workspace
    from .overlay import load_branch_overlay
    ov = load_branch_overlay(a.branch_ratings) if a.branch_ratings else None
    p = export_legacy_workspace(a.ws, a.out, demo_dir=a.demo_dir, label=a.label, xlsx=a.xlsx, overwrite=a.overwrite,
                                branch_overlay=ov, timestamp=a.timestamp or "", **_writer_kw(a))
    print(p)
    return 0


def cmd_from_ramp_table(a) -> int:
    from .adapters.ramp_table import export_ramp_table
    p = export_ramp_table(a.table, a.out, preset=a.preset, group=a.group, label=a.label, xlsx=a.xlsx,
                          overwrite=a.overwrite, axis_name=a.axis_name, **_writer_kw(a))
    print(p)
    return 0


def cmd_vsi(a) -> int:
    from .analysis.vsi import indices_from_package
    from .reader import read_package
    pkg = read_package(a.dir)
    steps = [s for s in pkg.steps() if not s["failed"]]
    if a.time_index is not None:
        steps = [s for s in steps if s["time_index"] == a.time_index]
        if not steps:
            raise ValueError(f"time_index {a.time_index} is not a good step of {a.dir}")
    out = []
    for s in steps:
        ix = indices_from_package(pkg, s["time_index"])
        ix.update(timestamp=s["timestamp"], axis_value=s["axis_value"])
        out.append(ix)
    text = json.dumps({"package": str(a.dir), "run_id": pkg.run_id, "axis": pkg.axis(), "steps": out}, indent=1,
                      allow_nan=True)
    if a.json:
        Path(a.json).write_text(text, encoding="utf-8")
    print(text)
    return 0


def _parse_rows(spec: str) -> list:
    out = []
    for part in spec.split(","):
        part = part.strip()
        if ":" in part:
            lo, hi = (int(x) for x in part.split(":"))
            out.extend(range(lo, hi))
        elif part:
            out.append(int(part))
    return out


def _abc_timestamp(a, case) -> str:
    from .spec import IES134_ABC_TIMESTAMPS
    if a.case == "ies134" and not a.timestamp:
        if (case.meta or {}).get("input_rows_match") == f"abc row {a.abc} (as received)":
            return IES134_ABC_TIMESTAMPS.get(a.abc, "")
        return ""
    return a.timestamp.replace(" ", "T")[:16] if a.timestamp else ""


def cmd_export(a) -> int:
    from .adapters import iescore_result as A          # noqa: F401  (makes iescore importable)
    from iescore import cli as icli
    from .overlay import load_branch_overlay
    common = dict(xlsx=a.xlsx, quantities=_quantities(a), overwrite=a.overwrite, **_writer_kw(a))
    if a.xlsx and (a.xlsx_max_rows or a.xlsx_max_parts):
        common.pop("xlsx")
    ov = load_branch_overlay(a.branch_ratings) if a.branch_ratings else None
    opt_in = dict(branch_overlay=ov, vsi=a.vsi)
    if a.history and a.benchmark:
        raise Refused("--history is not offered with --benchmark (export the converted case as JSON and use --case)")
    try:
        if a.benchmark:
            from iescore.system import solve_system
            from .adapters.s6bench import benchmark_profile, case_from_benchmark
            case, notes = case_from_benchmark(a.benchmark, a.state)
            prof = benchmark_profile(case)
            opts = icli.opts_from_args(a)
            res = solve_system(case, prof, opts)
            p = A.export_result(res, a.out, opts=opts, label=a.label or notes["case_id"],
                                extra_meta={f"benchmark.{k}": v for k, v in notes.items()}, record_host=a.record_host,
                                **opt_in, **common)
        elif a.abc_series:
            from iescore.system import Control
            from .adapters.series import export_abc_series
            abcs = [int(x) for x in a.abc_series.split(",") if x.strip()]
            prof = icli.profile_from_args(a)
            p = export_abc_series(a.out, abcs, profile=prof, topology=a.topology,
                                  control=Control(mode=a.control, hs1_base=a.hs1_base), legacy_dir=a.legacy_dir,
                                  opts=icli.opts_from_args(a), label=a.label, history=a.history,
                                  record_host=a.record_host, **opt_in, **common)
        elif a.npz and (a.rows or a.timestamps or a.timestamps_file):
            from .adapters.series import export_npz_series, read_timestamps_file
            ts = None
            if a.timestamps_file:
                ts = read_timestamps_file(a.timestamps_file)
            elif a.timestamps:
                ts = [t.strip() for t in a.timestamps.split(",") if t.strip()]
            control = {"mode": a.control, "hs1_base": a.hs1_base} if a.control != "demo" else None
            p = export_npz_series(a.npz, a.out, rows=_parse_rows(a.rows) if a.rows else None, timestamps=ts,
                                  profile=icli.profile_from_args(a), topology=a.topology, wtpv=a.wtpv, q_rule=a.q_rule,
                                  control=control, legacy_dir=a.legacy_dir, thermal_fallback=not a.no_thermal_fallback,
                                  thermal_solver=a.thermal_solver, workers=a.workers, label=a.label, history=a.history,
                                  record_host=a.record_host, **opt_in, **common)
        elif a.ramp:
            from .adapters.series import export_ramp, parse_ramp
            targets, values = parse_ramp(a.ramp)
            buses = [int(x) for x in a.ramp_buses.split(",") if x.strip()] if a.ramp_buses else None
            base = icli.build_from_args(a)
            base_label = (f"ies134 abc {a.abc} {a.topology}" if a.case == "ies134" and not a.timestamp else
                          f"{Path(a.case).name if a.case != 'ies134' else 'ies134 ' + str(a.timestamp)}")
            p = export_ramp(lambda: icli.build_from_args(a), a.out, values, targets, profile=icli.profile_from_args(a),
                            opts=icli.opts_from_args(a), buses=buses, timestamp=_abc_timestamp(a, base),
                            base_label=base_label, label=a.label, history=a.history, record_host=a.record_host,
                            run_key_extra={"case_args": _case_key(a)}, **opt_in, **common)
        else:
            import time
            t0 = time.perf_counter()
            case = icli.build_from_args(a)
            t1 = time.perf_counter()
            hrows = hinfo = None
            if a.history:
                from .history import solve_with_history
                res, hrows, hinfo = solve_with_history(icli._solve, case, a)
            else:
                res = icli._solve(case, a)
            p = A.export_result(res, a.out, opts=icli.opts_from_args(a), label=a.label, timestamp=_abc_timestamp(a, case),
                                wall_build_s=t1 - t0, history_rows=hrows, history_info=hinfo, record_host=a.record_host,
                                **opt_in, **common)
            _note(getattr(A.export_result, "publish_note", None))
    except icli.Refused as exc:
        raise Refused(str(exc)) from exc
    if a.xlsx and (a.xlsx_max_rows or a.xlsx_max_parts):
        from .spec import XLSX_DEFAULT_MAX_PARTS, XLSX_DEFAULT_MAX_ROWS
        from .xlsx import package_to_xlsx
        package_to_xlsx(Path(p).parent, max_rows=a.xlsx_max_rows or XLSX_DEFAULT_MAX_ROWS,
                        max_parts=a.xlsx_max_parts or XLSX_DEFAULT_MAX_PARTS)
    print(p)
    return 0


def _case_key(a) -> dict:
    """The case flags of an export (part of the run key of a ramp)."""
    skip = {"func", "cmd", "out", "overwrite", "label", "xlsx", "compress", "shard_rows", "xlsx_max_rows",
            "xlsx_max_parts", "record_host", "workers", "_iescore_missing"}
    return {k: v for k, v in sorted(vars(a).items()) if k not in skip and not callable(v)}


# ------------------------------------------------------------------------------------------------ parser
def _out_args(p, out_required=True):
    p.add_argument("--out", required=out_required, help="package directory (created; must be empty unless --overwrite)")
    p.add_argument("--overwrite", action="store_true", help="replace an existing package directory (one with package.json)")
    p.add_argument("--label", default=None, help="free-text run label recorded in package.json")
    p.add_argument("--xlsx", action="store_true", help="also write results.xlsx")
    p.add_argument("--compress", action="store_true", help="write the long tables as gzip shards (large series)")
    p.add_argument("--shard-rows", type=int, default=None, help="rows per shard of a long table (default 1,000,000)")


def build_parser(prog="python -m iesresults", with_engine: bool = True):
    ap = argparse.ArgumentParser(prog=prog, description="IES-Results v1 result packages: export, validate, inspect")
    ap.add_argument("--version", action="version", version=f"iesresults {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate", help="validate a package directory")
    p.add_argument("dir")
    p.add_argument("--no-hashes", action="store_true", help="skip the sha256 check (faster on large packages)")
    p.add_argument("--deep-xlsx", action="store_true", help="also compare every cell of results.xlsx with the CSV")
    p.add_argument("--json", default=None, help="also write the report as JSON")
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("info", help="summarise a package")
    p.add_argument("dir")
    p.add_argument("--quantities", action="store_true", help="list the quantities of every table")
    p.set_defaults(func=cmd_info)
    p = sub.add_parser("export", help="solve with iescore and write a package (single point or time series)")
    try:                                             # the iescore case flags (only when export is the command)
        if not with_engine:
            raise ImportError("not loaded")
        from .adapters import iescore_result  # noqa: F401
        from iescore import cli as icli
        icli._case_args(p)
        icli._solver_arg(p)
    except ImportError as exc:                       # iescore not available: export refuses at run time
        p.set_defaults(_iescore_missing=str(exc))
    _out_args(p)
    p.add_argument("--benchmark", default=None, help="S6 benchmark case file (ai4r-s6-benchmark-case) instead of --case")
    p.add_argument("--state", default=None, help="state_id of the benchmark file (default: its first state)")
    p.add_argument("--abc-series", default=None, help="IES134 abc rows as a time series, e.g. 1,2,3,4")
    p.add_argument("--rows", default=None, help="with --npz: rows (0-based), e.g. 96:192 or 5,17,40")
    p.add_argument("--timestamps", default=None, help="with --npz: comma-separated 'YYYY-MM-DD HH:MM' timestamps")
    p.add_argument("--timestamps-file", default=None, help="with --npz: list file, e.g. cases/s6/season_sample_v1.txt")
    p.add_argument("--workers", type=int, default=1, help="with --npz: worker processes")
    p.add_argument("--quantities", default=None, help="declared subset kept in inputs and results_* (comma-separated "
                                                      "names or table:name); system and convergence stay complete")
    p.add_argument("--xlsx-max-rows", type=int, default=None, help="rows per sheet of results.xlsx (default 300000); a "
                                                                   "larger table is split over several sheets")
    p.add_argument("--xlsx-max-parts", type=int, default=None, help="sheets per table before a table is reduced to its "
                                                                    "first time step in results.xlsx (default 4)")
    p.add_argument("--ramp", default=None, help="parameter ramp of the case: TARGETS=VALUES with TARGETS from electric, "
                                                "heat, cold, gas (e.g. electric=1:2:0.25 or electric,heat=1,1.5,2)")
    p.add_argument("--ramp-buses", default=None, help="with --ramp electric: bus numbers to scale (default: all)")
    p.add_argument("--history", action="store_true", help="opt-in: record the per-iteration residuals of every solver "
                                                          "call (convergence_history; replays cost extra solver work)")
    p.add_argument("--vsi", action="store_true", help="opt-in: system rows smin_J, cond_J, smin_Jr of the solved "
                                                      "electric state of every step")
    p.add_argument("--branch-ratings", default=None, help="opt-in: reference branch ratings and line lengths "
                                                          "(ies134-tableB1 or a CSV label,from,to,rate_MVA,length_m)")
    p.add_argument("--record-host", action="store_true", help="record the host name in run.environment")
    p.set_defaults(func=cmd_export)
    p = sub.add_parser("to-xlsx", help="write results.xlsx of a package")
    p.add_argument("dir")
    p.add_argument("--max-rows", type=int, default=300_000, help="rows per sheet (default 300000)")
    p.add_argument("--max-parts", type=int, default=4, help="sheets per table before the first-step fallback")
    p.set_defaults(func=cmd_to_xlsx)
    p = sub.add_parser("from-sweep", help="package of an iescore sweep directory (records.csv + summary.json)")
    p.add_argument("sweep_dir")
    p.add_argument("--legacy-dir", default=None, help="legacy Demo directory (default: $IES134_DEMO_DIR or legacy/demo_mef)")
    _out_args(p)
    p.set_defaults(func=cmd_from_sweep)
    p = sub.add_parser("from-legacy", help="package of a legacy Octave MAIN.m workspace (.mat)")
    p.add_argument("ws")
    p.add_argument("--demo-dir", default=None, help="Demo directory with the label files (default: $IES134_DEMO_DIR or "
                                                    "legacy/demo_mef)")
    p.add_argument("--timestamp", default=None, help="timestamp of the operating point (e.g. 2019-02-06T14:00 for a "
                                                     "plain abc=1 run); never inferred from the workspace")
    p.add_argument("--branch-ratings", default=None, help="reference branch ratings (ies134-tableB1 or a CSV)")
    _out_args(p)
    p.set_defaults(func=cmd_from_legacy)
    p = sub.add_parser("from-ramp-table", help="package of a ramp study table (ramp parameter = step axis)")
    p.add_argument("table", help="e.g. experiments/ies134_vsi/ramp_points.csv or <vsi2019 out>/A0/fig2.csv")
    p.add_argument("--preset", required=True, choices=["ies134-vsi", "vsi2019"])
    p.add_argument("--group", default=None, help="ies134-vsi: the ramp group (A, B, C, Cc, D1, D2, E, G, ...)")
    p.add_argument("--axis-name", default=None, help="name of the step axis (default lambda / dS / dPhi)")
    _out_args(p)
    p.set_defaults(func=cmd_from_ramp_table)
    p = sub.add_parser("vsi", help="static voltage stability indices of a package's electric states (needs numpy)")
    p.add_argument("dir")
    p.add_argument("--time-index", type=int, default=None)
    p.add_argument("--json", default=None, help="also write the result as JSON")
    p.set_defaults(func=cmd_vsi)
    return ap


def main(argv=None, prog="python -m iesresults") -> int:
    from .reader import PackageReadError
    from .writer import PackageError
    argv = list(sys.argv[1:] if argv is None else argv)
    # validate / info / to-xlsx stay stdlib-only: iescore (numpy, scipy) is imported only for export
    a = build_parser(prog, with_engine=bool(argv) and argv[0] == "export").parse_args(argv)
    if getattr(a, "_iescore_missing", None) and a.cmd == "export":
        print(f"iesresults export: refused: iescore not available ({a._iescore_missing})", file=sys.stderr)
        return 2
    try:
        return int(a.func(a) or 0)
    except (Refused, PackageError, PackageReadError, NotImplementedError, KeyError, ValueError) as exc:
        print(f"iesresults {a.cmd}: refused: {type(exc).__name__}: {_one_line(exc)}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"iesresults {a.cmd}: missing input: {_one_line(exc)}", file=sys.stderr)
        return 2
    except OSError as exc:                         # e.g. a file of the package is locked (Excel on Windows)
        print(f"iesresults {a.cmd}: refused: {type(exc).__name__}: {_one_line(exc)}", file=sys.stderr)
        return 2
