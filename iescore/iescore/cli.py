"""Command line: ``python -m iescore <command>``.

  run          solve one operating point and write results.csv (long format), summary.json and,
               optionally, the evaluator workspace / T2 gate report
  compare      solve and compare with a legacy MAIN.m workspace (.mat)
  sweep        batch solves over the year-long dataset (multiprocessing)
  export-json  write the built case in the generic JSON format (version 1, or 2 with --format-version 2)
  info         version, profiles, registered and optional heat solvers

``--results-package [DIR]`` (run, sweep; opt-in, default off: nothing else changes) also writes an IES-Results v1
result package to DIR (default <out>/results_package); ``--results-xlsx`` adds results.xlsx, ``--results-quantities``
declares a quantity subset and ``--results-compress`` writes gzip shards.  run: the package of the solved point
(topology, inputs and results in separate tables).  sweep: a full-state time-series package of the same rows,
written by iesresults.adapters.series.export_npz_series (it solves the rows a second time with the sweep's recipe;
records.csv and summary.json are unchanged).  It needs the repository's iesresults package (not part of the iescore
wheel): without it the command refuses before solving.  See iesresults/README.md of the repository.

``--thermal-solver`` (run, compare, sweep) selects the heat/cold solver: 'decoupled' (default, M2) or 'unified'
(RQ-A M3, a hash-verified copy loaded on first use, iescore.solvers); a non-default solver and its sha256 are
recorded in summary.json, the default outputs are unchanged.  ``--strict-case`` makes the JSON loader refuse
unknown keys of a version-1 case (default: a warning naming them, and summary.json records them under
case.ignored_keys_v1; version 2 is always strict).

Profile overrides (run, compare; export-json parses them like --profile and does not use them; all opt-in, default
None = the --profile object unchanged, so the default outputs are unchanged; an overridden profile is labelled
'modified' in summary.json): --thermal-mass-factor,
--load-return, --sink-slack-tr, --gas-re, --gas-pressure, --gas-friction, --p-atm.  Together they set every profile
field a case can state in meta.profile_requirements (:data:`REQUIREMENT_FLAGS`), so every valid requirements block
can be satisfied from the command line.  ``--profile-requirements flag`` solves a contradicting case anyway and
lists the conflicts in summary.json flags.profile_mismatch (default 'refuse').

Refusals are one line on stderr and exit status 2, and nothing is written: a JSON case that does not load (a format
error, an unknown key under --strict-case, a feature iescore cannot solve), a profile that contradicts the case's
meta.profile_requirements (the message names the overrides that satisfy them), ``run --workspace`` / ``--evaluate``
on a case with an opt-in heat/cold model (friction law, slack_mode, per-pipe roughness), which the legacy workspace
cannot hold, and ``export-json --format-version 1`` of a case with a feature only version 2 can hold.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

from . import __version__
from .pathutil import public_path


class Refused(Exception):
    """A request the CLI refuses before writing anything: :func:`main` prints one line and returns 2."""


def _single_thread_blas():
    for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(v, "1")


def _one_line(exc) -> str:
    return " ".join(str(exc).split())


def _pos_float(s: str) -> float:
    """argparse type: a finite number > 0 (the profile requirements' rule for mass factor and P_atm)."""
    try:
        v = float(s)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {s!r}") from None
    if not (math.isfinite(v) and v > 0):
        raise argparse.ArgumentTypeError(f"expected a finite number > 0, got {s!r}")
    return v


# profile override flag -> (argparse dest, Profile field); every one defaults to None = no override
PROFILE_OVERRIDES = {"--thermal-mass-factor": ("thermal_mass_factor", "thermal_mass_factor"),
                     "--load-return": ("load_return", "load_return"),
                     "--sink-slack-tr": ("sink_slack_tr", "sink_slack_Tr"),
                     "--gas-re": ("gas_re", "gas_re"),
                     "--gas-pressure": ("gas_pressure", "gas_pressure"),
                     "--gas-friction": ("gas_friction", "gas_friction"),
                     "--p-atm": ("p_atm", "P_atm")}
# meta.profile_requirements key -> the override flag that sets its Profile field (iescore.profiles.REQUIREMENTS)
REQUIREMENT_FLAGS = {"thermal_mass_factor": "--thermal-mass-factor", "load_return": "--load-return",
                     "sink_slack_Tr_C": "--sink-slack-tr", "gas_re_convention": "--gas-re",
                     "gas_pressure_basis": "--gas-pressure", "gas_friction": "--gas-friction", "P_atm_kPa": "--p-atm"}


def _case_args(p):
    p.add_argument("--case", default="ies134", help="'ies134' (legacy Demo data) or a path to an iescore JSON case")
    p.add_argument("--legacy-dir", default=None, help="legacy Demo directory (default: $IES134_DEMO_DIR or <repo>/legacy/demo_mef)")
    p.add_argument("--abc", type=int, default=1, help="embedded Demo row 1..4 (ignored with --timestamp)")
    p.add_argument("--timestamp", default=None, help="dataset timestamp, e.g. 2019-02-06T14:00 (needs --npz)")
    p.add_argument("--npz", default=None, help="inputs_year.npz with the year-long rows")
    p.add_argument("--wtpv", default="v2025", choices=["v2025", "v2026"])
    p.add_argument("--q-rule", default="qs", choices=["qs", "q1"])
    p.add_argument("--q-source", default="row", choices=["row", "static"], help="abc mode: Q row or static Edata Qd (derived)")
    p.add_argument("--cold-source", default="row", choices=["row", "static"], help="abc mode: cold row or static Cdata (derived)")
    p.add_argument("--wt-source", default="row", choices=["row", "static"], help="abc mode: WT row or static 2-dp WT (derived)")
    p.add_argument("--topology", default="DEMO", choices=["DEMO", "HYBRID", "CFG", "E107CFG"])
    p.add_argument("--profile", default="legacy", choices=["legacy", "corrected"])
    p.add_argument("--control", default="demo", choices=["demo", "dc_ebm", "dc_ebm_cap", "dc_ebm_local"])
    p.add_argument("--hs1-base", type=float, default=None, help="MW, HS1 frozen output for the dc_ebm controls (e.g. 19.507)")
    p.add_argument("--gas-friction", default=None, choices=["altshul", "weymouth"], help="override the profile's friction law")
    p.add_argument("--sink-slack-tr", type=float, default=None, help="return temperature of a heat slack acting as sink (default To)")
    p.add_argument("--thermal-mass-factor", type=_pos_float, default=None,
                   help="override the profile's heat/cold mass factor c in exp(-U pi D L / (cp |m| c)) "
                        "(1.0 exact; legacy 3.6*0.278 = 1.0008)")
    p.add_argument("--load-return", default=None, choices=["fixed", "mix"],
                   help="override the profile's return temperature at load nodes (fixed: To; mix: mixed with return inflows)")
    p.add_argument("--gas-re", default=None, choices=["legacy", "kinematic"],
                   help="override the profile's gas Reynolds number (legacy: rho v d / nu; kinematic: v d / nu)")
    p.add_argument("--gas-pressure", default=None, choices=["gauge_as_absolute", "absolute"],
                   help="override the profile's pressure basis of the gas P^2 law")
    p.add_argument("--p-atm", type=_pos_float, default=None,
                   help="kPa, override the profile's atmospheric pressure (gas pressure basis 'absolute')")
    p.add_argument("--profile-requirements", default="refuse", choices=["refuse", "flag"],
                   help="a profile that contradicts the case's meta.profile_requirements: refuse (default) or flag "
                        "(solve anyway; summary.json flags.profile_mismatch lists the conflicts)")
    p.add_argument("--enforce-q-lims", action="store_true", help="PV->PQ switching at generator Q limits")
    p.add_argument("--e-tol", type=float, default=1e-10, help="electric Newton tolerance (p.u. mismatch)")
    p.add_argument("--no-thermal-fallback", action="store_true",
                   help="disable the relaxation ladder of the decoupled heat/cold outer loop (plain M2)")
    p.add_argument("--strict-case", action="store_true",
                   help="JSON case: refuse unknown keys (version 1 warns by default; version 2 is always strict)")


def _results_args(p):
    p.add_argument("--results-package", nargs="?", const=RESULTS_PACKAGE_AUTO, default=None, metavar="DIR",
                   help="opt-in: also write an IES-Results v1 result package to DIR (default <out>/results_package); "
                        "needs the repository's iesresults package")
    p.add_argument("--results-xlsx", action="store_true", help="with --results-package: also write results.xlsx")
    p.add_argument("--results-quantities", default=None, help="with --results-package: declared quantity subset "
                                                              "(comma-separated names or table:name)")
    p.add_argument("--results-compress", action="store_true", help="with --results-package: gzip shards (long series)")


def _solver_arg(p):
    p.add_argument("--thermal-solver", default="decoupled", choices=["decoupled", "unified"],
                   help="heat/cold solver: decoupled (M2, default) or unified (RQ-A M3, hash-verified, loaded on first use)")


def build_from_args(a):
    from . import ies134
    from .jsoncase import load_json
    from .system import Control
    ctrl = Control(mode=a.control, hs1_base=a.hs1_base)
    if a.case != "ies134":
        try:
            case = load_json(a.case, strict=getattr(a, "strict_case", False))
        except (OSError, ValueError, NotImplementedError, KeyError, TypeError) as exc:   # unreadable / invalid file
            raise Refused(f"case {public_path(a.case)} not loaded: {type(exc).__name__}: {_one_line(exc)}") from exc
        case.control = ctrl if a.control != "demo" or a.hs1_base is not None else case.control
        return case
    raw = ies134.load_legacy(a.legacy_dir)
    if a.timestamp:
        if not a.npz:
            raise SystemExit("--timestamp needs --npz")
        inp = ies134.npz_inputs(raw, a.npz, a.timestamp, wtpv=a.wtpv, q_rule=a.q_rule)
    else:
        inp = ies134.abc_inputs(raw, a.abc, q_source=a.q_source, cold_source=a.cold_source, wt_source=a.wt_source)
    return ies134.build_case(inp, topology=a.topology, raw=raw, control=ctrl)


def profile_from_args(a):
    """The --profile object, with the override flags that were given (:data:`PROFILE_OVERRIDES`); without any
    override the PROFILES object itself (default outputs unchanged)."""
    from .profiles import get_profile
    prof = get_profile(a.profile)
    kw = {field: getattr(a, dest) for dest, field in PROFILE_OVERRIDES.values() if getattr(a, dest, None) is not None}
    return prof.with_(**kw) if kw else prof


def opts_from_args(a):
    from .electric import ElectricOptions
    from .system import SolveOptions
    return SolveOptions(electric=ElectricOptions(tol=a.e_tol, enforce_q_lims=a.enforce_q_lims),
                        thermal_fallback=not a.no_thermal_fallback,
                        thermal_solver=getattr(a, "thermal_solver", "decoupled"),
                        profile_requirements=getattr(a, "profile_requirements", "refuse"))


def requirement_fixes(req, prof, thermal_nets=()) -> list:
    """The override flags that make ``prof`` satisfy the profile-requirements block ``req``: [(flag, value), ...] in
    the order of the block, value a command-line string, or None = omit the flag (a requirement sink_slack_Tr_C
    null means each network's To, which is the profile default None).  Requirements ``prof`` already satisfies,
    and 'any', need no flag.  An invalid block raises :class:`iescore.profiles.ProfileRequirementError`."""
    from .profiles import ANY, profile_conflicts
    out = []
    for k, want in (req or {}).items():
        if (isinstance(want, str) and want == ANY) or not profile_conflicts({k: want}, prof, thermal_nets):
            continue
        flag = REQUIREMENT_FLAGS[k]
        if want is None:
            out.append((flag, None))
        else:
            out.append((flag, want if isinstance(want, str) else repr(float(want))))
    return out


def _requirement_refusal(case, prof, exc) -> str:
    """One-line CLI text of a profile-requirements refusal: the conflicts and the flags that resolve them."""
    from .profiles import ProfileRequirementError, profile_conflicts
    req = (case.meta or {}).get("profile_requirements") or {}
    nets = (("heat", case.heat), ("cold", case.cold))
    try:
        conflicts = profile_conflicts(req, prof, nets)
        fixes = requirement_fixes(req, prof, nets)
    except ProfileRequirementError:             # an invalid block: the library message names the problem
        return _one_line(exc)
    if not conflicts:
        return _one_line(exc)
    add = " ".join(f"{f} {v}" for f, v in fixes if v is not None)
    omit = " ".join(f for f, v in fixes if v is None)
    how = " and ".join(x for x in (add and f"with {add}", omit and f"without {omit}") if x)
    return _one_line(f"case {case.name!r}: profile {prof.name!r} contradicts meta.profile_requirements: "
                     + "; ".join(conflicts) + f" ({f'satisfy them {how}, or ' if how else ''}pass --profile-requirements "
                     "flag to solve anyway and record the conflicts in summary.json flags.profile_mismatch)")


def _solve(case, a):
    from .profiles import ProfileRequirementError
    from .system import solve_system
    prof = profile_from_args(a)
    try:
        return solve_system(case, prof, opts_from_args(a))
    except ProfileRequirementError as exc:
        raise Refused(_requirement_refusal(case, prof, exc)) from exc


RESULTS_PACKAGE_AUTO = "<out>/results_package"


def _iesresults(flag: str = "--results-package"):
    """The repository's iesresults package (IES-Results v1; not part of the iescore wheel), imported only for the
    opt-in --results-package; :class:`Refused` when it cannot be found (installed, or <repo>/iesresults)."""
    try:
        import iesresults
        if getattr(iesresults, "__file__", None):
            return iesresults
    except ImportError:
        pass
    from .pathutil import repo_root
    root = repo_root()
    if root is not None and (root / "iesresults" / "__init__.py").is_file():
        sys.modules.pop("iesresults", None)
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        import iesresults
        return iesresults
    raise Refused(f"{flag} needs the iesresults package of the AI4R-IES134 repository (run from a checkout or set "
                  "$AI4R_REPO)")


def _results_dir(a) -> Path:
    v = getattr(a, "results_package", None)
    return Path(a.out) / "results_package" if v == RESULTS_PACKAGE_AUTO else Path(v)


def _results_kw(a) -> dict:
    q = getattr(a, "results_quantities", None)
    kw = {"xlsx": a.results_xlsx, "overwrite": True,
          "quantities": [x.strip() for x in q.split(",") if x.strip()] if q else None}
    if getattr(a, "results_compress", False):
        kw["compress"] = True
    return kw


def cmd_run(a):
    from . import results
    out = Path(a.out)
    if getattr(a, "results_package", None):      # opt-in: refuse before solving when iesresults is missing
        _iesresults()
    t_build = time.perf_counter()
    case = build_from_args(a)
    t_build = time.perf_counter() - t_build
    if a.workspace or a.evaluate:                # checked on the case, before solving and before any output
        from .evaladapter import legacy_workspace_problems
        probs = legacy_workspace_problems(case.heat, case.cold)
        if probs:
            raise Refused(f"--{'evaluate' if a.evaluate else 'workspace'}: {'; '.join(probs)} (run without "
                          "--workspace/--evaluate; the opt-in model is recorded in summary.json)")
    res = _solve(case, a)
    out.mkdir(parents=True, exist_ok=True)
    results.write_long_csv(res, out / "results.csv")
    summ = results.summary(res, record_host=a.record_host)
    extra = {}
    if a.workspace or a.evaluate:
        from . import evaladapter
        if a.evaluate:
            gates = evaladapter.evaluate_t2(res, out, a.evaluator_dir, a.gates, pandapower=a.pandapower)
            (out / "t2_gates.json").write_text(json.dumps(gates, indent=1, default=float), encoding="utf-8")
            extra.update(workspace=gates["workspace"], t2_status=gates["status"], t2_pass=gates["pass"],
                         t2_gates_source=gates["gates_source"])
        else:
            extra["workspace"] = public_path(evaladapter.write_workspace(res, out / "iescore_ws.mat"))
    if a.pandapower:
        from .xcheck import pandapower_electric
        extra["pandapower"] = pandapower_electric(res)
    summ.update(extra)
    (out / "summary.json").write_text(json.dumps(summ, indent=1, default=results._json_default, ensure_ascii=False),
                                      encoding="utf-8")
    s = summ["slacks"]
    print(f"iescore {__version__}: {case.name} {case.meta.get('input', '')} profile={res.profile.name} "
          f"topology={case.meta.get('topology', '-')} converged={res.converged} "
          f"DS_P={s.get('DS_P', float('nan')):.6f} MW GS1={s.get('GS1', float('nan')):.4f} m3/h "
          f"HS1={s.get('HS1', float('nan')):.6f} MW time={res.timing['total_s'] * 1e3:.1f} ms -> {out}")
    fb = ", ".join(f"{k} ladder level {v['level']}" for k, v in res.thermal_fallback.items() if v.get("used"))
    print(f"identity: {res.identity.get('label', res.identity.get('identity'))}"
          + (f"; thermal fallback used: {fb}" if fb else "; thermal fallback: not used"))
    if extra.get("t2_status") is not None:
        print(f"T2 gates: {extra['t2_status'].upper()} ({out / 't2_gates.json'}; gates from {extra['t2_gates_source']})")
    if "thermal_solver" in summ:
        print(f"thermal solver: {summ['thermal_solver']}")
    if getattr(a, "results_package", None):      # opt-in IES-Results v1 package (results.csv / summary.json unchanged)
        from iesresults.adapters.iescore_result import export_result
        from iesresults.spec import IES134_ABC_TIMESTAMPS
        ts = ""                                 # the same timestamp rule as 'iesresults export'
        if a.case == "ies134" and not a.timestamp:
            if (case.meta or {}).get("input_rows_match") == f"abc row {a.abc} (as received)":
                ts = IES134_ABC_TIMESTAMPS.get(a.abc, "")
        elif a.timestamp:
            ts = a.timestamp.replace(" ", "T")[:16]
        pkg = export_result(res, _results_dir(a), opts=opts_from_args(a), label=f"iescore run {out.name}", timestamp=ts,
                            wall_build_s=t_build, record_host=a.record_host, **_results_kw(a))
        print(f"results package: {pkg.parent}")
    return 0 if res.converged else 2


def cmd_compare(a):
    from .compare import compare_with_workspace, load_ws, stopping_info
    case = build_from_args(a)
    res = _solve(case, a)
    ws = load_ws(a.ws)
    rows = compare_with_workspace(res, ws)
    rep = {"ws": public_path(a.ws), "case": case.meta.get("input"), "identity": res.identity.get("identity"),
           "identity_verified": res.identity.get("base_verified"), "profile": res.profile.name,
           "topology": case.meta.get("topology"), "thermal_fallback": res.thermal_fallback,
           "legacy_stopping": stopping_info(ws), "rows": rows}
    from .results import nondefault_thermal_record
    rep.update(nondefault_thermal_record(res))       # empty for the default solver and model
    text = json.dumps(rep, indent=1, default=float)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
    for r in rows:
        mx = "-" if r["max_abs"] is None else f"{r['max_abs']:.3e}"
        print(f"{r['quantity']:<52s} {r['unit']:>8s}  max|d| {mx:>10s}  at {r.get('where')}")
    return 0


def cmd_sweep(a):
    from .sweep import run_sweep
    if getattr(a, "results_package", None):      # opt-in: refuse before the sweep when iesresults is missing
        _iesresults()
    rows = None
    if a.rows:
        lo, hi = (int(x) for x in a.rows.split(":"))
        rows = range(lo, hi)
    control = {"mode": a.control, "hs1_base": a.hs1_base} if a.control != "demo" else None
    s = run_sweep(a.npz, a.out, profile=a.profile, topology=a.topology, wtpv=a.wtpv, q_rule=a.q_rule, rows=rows,
                  workers=a.workers, legacy_dir=a.legacy_dir, control=control, thermal_fallback=not a.no_thermal_fallback,
                  use_slots=a.use_slots, slot_wait_s=a.slot_wait, thermal_solver=a.thermal_solver)
    cen = {k: v["by_level"] for k, v in s["thermal_fallback_census"].items()}
    print(json.dumps({**{k: s[k] for k in ("n", "n_converged", "n_failed", "workers", "wall_total_s", "wall_solve_s")},
                      "fallback_by_level": cen}, default=float))
    if getattr(a, "results_package", None):      # opt-in: full states of the same rows (records.csv unchanged)
        from iesresults.adapters.series import export_npz_series
        pkg = export_npz_series(a.npz, _results_dir(a), rows=list(rows) if rows is not None else None, profile=a.profile,
                                topology=a.topology, wtpv=a.wtpv, q_rule=a.q_rule, control=control,
                                legacy_dir=a.legacy_dir, thermal_fallback=not a.no_thermal_fallback,
                                thermal_solver=a.thermal_solver, workers=max(1, int(s.get("workers") or a.workers)),
                                label=f"iescore sweep {Path(a.out).name}", **_results_kw(a))
        print(f"results package: {pkg.parent}")
    return 0 if s["n_failed"] == 0 else 2


def cmd_export(a):
    from .jsoncase import dump_json, v2_only_features
    case = build_from_args(a)
    if a.format_version == 1:                    # checked before anything is written (dump_json would raise too)
        bad = v2_only_features(case)
        if bad:
            raise Refused(f"--format-version 1 cannot represent {', '.join(bad)} of case {case.name!r} "
                          "(write version 2: --format-version 2)")
    try:
        p = dump_json(case, a.out, version=a.format_version)
    except ValueError as exc:                    # the writers raise before dump_json creates the directory
        raise Refused(_one_line(exc)) from exc
    print(p)
    return 0


def cmd_info(_a):
    from . import ies134
    from .evaladapter import find_gates_file
    from .profiles import PROFILES
    from .solvers import available
    from .thermal import LADDER, THERMAL_SOLVERS
    try:
        gates = str(find_gates_file())
    except FileNotFoundError as exc:
        gates = f"error: {exc}"
    print(json.dumps({"iescore": __version__, "python": sys.version.split()[0],
                      "profiles": {k: v.to_dict() for k, v in PROFILES.items()},
                      "heat_solvers": sorted(THERMAL_SOLVERS), "optional_heat_solvers": available(),
                      "thermal_ladder": [list(x) for x in LADDER],
                      "legacy_demo_available": ies134.legacy_available(), "gates_file": gates}, indent=1))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m iescore", description="iescore multi-energy flow engine")
    ap.add_argument("--version", action="version", version=f"iescore {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="solve one operating point")
    _case_args(p)
    _solver_arg(p)
    p.add_argument("--out", required=True)
    p.add_argument("--workspace", action="store_true", help="also write iescore_ws.mat (legacy workspace layout)")
    p.add_argument("--evaluate", action="store_true", help="run the independent evaluator and the T2 gates")
    p.add_argument("--evaluator-dir", default=None)
    p.add_argument("--gates", default=None,
                   help="gates file (default: $AI4R_GATES_FILE, alias $AI4R_GATES, else <repo>/cases/gates_v1.yaml)")
    p.add_argument("--pandapower", action="store_true", help="electric cross-check with pandapower")
    p.add_argument("--record-host", action="store_true", help="record the host name in summary.json")
    _results_args(p)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("compare", help="solve and compare with a legacy workspace")
    _case_args(p)
    _solver_arg(p)
    p.add_argument("--ws", required=True)
    p.add_argument("--out", default=None, help="JSON report path")
    p.set_defaults(func=cmd_compare)
    p = sub.add_parser("sweep", help="year-long batch over inputs_year.npz")
    p.add_argument("--npz", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", default="legacy", choices=["legacy", "corrected"])
    p.add_argument("--topology", default="DEMO", choices=["DEMO", "HYBRID", "CFG", "E107CFG"])
    p.add_argument("--wtpv", default="v2025", choices=["v2025", "v2026"])
    p.add_argument("--q-rule", default="qs", choices=["qs", "q1"])
    p.add_argument("--rows", default=None, help="lo:hi row range (0-based, hi exclusive)")
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--legacy-dir", default=None)
    p.add_argument("--control", default="demo", choices=["demo", "dc_ebm", "dc_ebm_cap", "dc_ebm_local"])
    p.add_argument("--hs1-base", type=float, default=None)
    p.add_argument("--no-thermal-fallback", action="store_true", help="plain decoupled solver, no relaxation ladder")
    p.add_argument("--use-slots", action="store_true",
                   help="hold host-wide job slots ($AI4R_SLOT_DIR, $AI4R_MAX_JOBS); workers = slots obtained")
    p.add_argument("--slot-wait", type=float, default=0.0, help="seconds to wait for a first free slot")
    _solver_arg(p)
    _results_args(p)
    p.set_defaults(func=cmd_sweep)
    p = sub.add_parser("export-json", help="write the case in the generic JSON format")
    _case_args(p)
    p.add_argument("--out", required=True)
    p.add_argument("--format-version", type=int, default=1, choices=[1, 2],
                   help="iescore-case version to write (default 1; version 1 refuses a case with a version-2-only "
                        "feature: friction law, slack_mode, per-pipe roughness)")
    p.set_defaults(func=cmd_export)
    p = sub.add_parser("info", help="version and configuration")
    p.set_defaults(func=cmd_info)
    return ap


def main(argv=None) -> int:
    _single_thread_blas()
    a = build_parser().parse_args(argv)
    try:
        return int(a.func(a) or 0)
    except Refused as exc:
        print(f"iescore {a.cmd}: refused: {exc}", file=sys.stderr)
        return 2
