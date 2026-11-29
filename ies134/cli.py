"""python -m ies134 <command> ...  (see ies134/README.md).

Own commands: doctor, run-legacy, evaluate, report, all.  Delegating commands pass every following argument to
another entry point and return its exit code:
  run-ref   -> ies134.refv1.main(argv)            Octave reference engine ref-v1 (needs GNU Octave + MATPOWER)
  iescore   -> iescore.cli.main(argv)             pure-Python engine (pip only: numpy + scipy)
  research  -> ies134.research.cli.main(argv)     240-minute research harness
  registry  -> cases/validate_cases.py main(argv) case registry, gates, run records, validation reports
               (no argument, options only such as `--check-paths`, or `validate` = `all`)
  results   -> iesresults.cli.main(argv)         IES-Results v1 result packages (export, validate, info, to-xlsx,
               from-sweep, from-legacy; opt-in, writes nothing unless asked)
A delegate that is not installed, or that stops because input data are missing (FileNotFoundError, e.g. the legacy
Demo files in a public clone), gives a one-line message and exit code 2, never a traceback.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import inspect
import os
import sys
from pathlib import Path

from .config import DEFAULT_CASE, load_case
from .envinfo import THREAD_VARS

# The evaluator and post-processor solve small systems; a multi-threaded BLAS only adds overhead and, with
# the pip scipy wheel (bundled scipy-openblas) on a loaded 16-core host, made `evaluate` 45x slower
# (82 s vs 1.8 s on compute-host, load 20).  These commands default to 1 BLAS thread unless the user set one.
# run-legacy never inherits this default (see legacy.py), so Octave keeps the R1 threading.
SMALL_BLAS_CMDS = {"evaluate", "report", "all"}

REPO = Path(__file__).resolve().parents[1]
# command -> (module, function, help, extra sys.path entry relative to the repo, where it comes from)
DELEGATES = {
    "run-ref": ("ies134.refv1", "main", "Octave reference engine ref-v1 (profiles asis/legacy/corrected); needs GNU Octave",
                None, "adapters/octave/ref_v1 + ies134/refv1"),
    "iescore": ("iescore.cli", "main", "pure-Python engine iescore (run/compare/sweep/export-json/info); pip only",
                "iescore", "iescore/ (pip install ./iescore)"),
    "research": ("ies134.research.cli", "main", "240-minute research harness (init/preflight/run/finalize/status)",
                 None, "ies134/research"),
    "registry": ("validate_cases", "main", "case registry, gates, run records, validation reports (default: all)",
                 "cases", "cases/validate_cases.py"),
    "results": ("iesresults.cli", "main", "IES-Results v1 result packages (export/validate/info/to-xlsx/from-sweep/"
                "from-legacy)", ".", "iesresults/"),
}


def _load_delegate(cmd: str):
    """Import a delegate's entry function; (function, None) or (None, reason)."""
    mod_name, func, _help, extra, origin = DELEGATES[cmd]
    try:
        if mod_name == "validate_cases":       # a script in cases/, loaded by path (no package)
            path = REPO / "cases" / "validate_cases.py"
            if not path.exists():
                return None, f"{path} not found"
            spec = importlib.util.spec_from_file_location("ies134_cli_validate_cases", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        else:
            try:
                mod = importlib.import_module(mod_name)
            except ImportError:
                # not installed: use the in-repo source (e.g. iescore/iescore). From the repository root the bare
                # directory iescore/ would otherwise be imported as an empty namespace package.
                if not (extra and (REPO / extra).is_dir()):
                    raise
                top = mod_name.split(".")[0]
                for k in [k for k in sys.modules if k == top or k.startswith(top + ".")]:
                    del sys.modules[k]
                sys.path.insert(0, str(REPO / extra))
                mod = importlib.import_module(mod_name)
    except ImportError as e:
        return None, f"{type(e).__name__}: {e} (provided by {origin})"
    fn = getattr(mod, func, None)
    if not callable(fn):
        return None, f"{mod_name} has no callable {func}() (provided by {origin})"
    return fn, None


REGISTRY_COMMANDS = ("registry", "gates", "runs", "derive-provenance", "build-report", "all")


REGISTRY_ALIASES = {"validate": "all"}
REGISTRY_VALUE_OPTIONS = ("--registry", "--gates", "--profile", "--engine", "--out", "--engine-profile")


def registry_argv(argv: list) -> list:
    """The rule of cases/validate_cases.py default_command() (kept identical; cases/tests checks both): the first
    positional token is the command wherever it stands (`--check-paths validate`), `validate` = `all`, no command
    (no arguments, or options only such as `--check-paths`) = `all`; -h/--help and option values (`--engine builtin
    gates`) are left alone. Idempotent."""
    argv = list(argv)
    if argv[:1] in (["-h"], ["--help"]):
        return argv
    i = 0
    while i < len(argv):
        t = argv[i]
        if t == "--":
            break
        if t.startswith("-"):
            i += 2 if t in REGISTRY_VALUE_OPTIONS else 1
            continue
        if t in REGISTRY_ALIASES:
            argv[i] = REGISTRY_ALIASES[t]
        return argv
    return ["all"] + argv


def _call_delegate(fn, cmd: str, argv: list):
    """Call the entry point; give it the prog name `python -m ies134 <cmd>` when it accepts one, so usage text
    does not show `__main__.py`."""
    try:
        takes_prog = "prog" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        takes_prog = False
    return fn(argv, prog=f"python -m ies134 {cmd}") if takes_prog else fn(argv)


def run_delegate(cmd: str, argv: list) -> int:
    fn, why = _load_delegate(cmd)
    if fn is None:
        print(f"python -m ies134 {cmd}: not available here - {why}", file=sys.stderr)
        return 2
    if cmd == "registry":
        argv = registry_argv(argv)
    try:
        rc = _call_delegate(fn, cmd, list(argv))
    except SystemExit as e:                     # argparse --help / usage errors inside the delegate
        rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if not isinstance(e.code, (int, type(None))):
            print(e.code, file=sys.stderr)
    except FileNotFoundError as e:              # missing input data (e.g. the legacy Demo files of a public clone)
        print(f"python -m ies134 {cmd}: {e}", file=sys.stderr)
        return 2
    return int(rc or 0)


def _single_thread_blas() -> None:
    injected = [v for v in THREAD_VARS if v not in os.environ]
    for v in injected:
        os.environ[v] = "1"
    os.environ["IES134_INJECTED_THREAD_VARS"] = ",".join(injected)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--case", default=str(DEFAULT_CASE),
                        help="case YAML (default: cases/legacy_abc1.yaml)")
    common.add_argument("--demo-fallbacks", action="store_true", default=None,
                        help="also try the case file's legacy.demo_dir_fallbacks when neither $IES134_DEMO_DIR nor "
                             "legacy/demo_mef exists (same as IES134_DEMO_FALLBACKS=1)")
    ap = argparse.ArgumentParser(prog="python -m ies134",
                                 description="AI4R-IES134 command-line entry: legacy run, evaluation, report; "
                                             "run-ref / iescore / research / registry delegate to their own CLIs "
                                             "(python -m ies134 <command> --help).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", parents=[common], help="check Octave, MATPOWER, Python deps, writable dirs")
    p.add_argument("--quick", action="store_true", help="skip the Octave/MATPOWER execution test")
    p.add_argument("--json", default=None, help="also write the checks to this JSON file")
    p.add_argument("--out-root", default=None, help="directory that must be writable (default: cwd)")

    p = sub.add_parser("run-legacy", parents=[common], help="run the unmodified legacy Demo in Octave")
    p.add_argument("--abc", type=int, default=None, help="legacy dataset row (default: from the case file)")
    p.add_argument("--out", required=True, help="run directory (created)")
    p.add_argument("--timeout", type=float, default=None, help="seconds before the Octave process group is killed")
    p.add_argument("--threads", type=int, default=None, help="set OMP/OPENBLAS/MKL_NUM_THREADS (default: inherit)")
    p.add_argument("--force", action="store_true", help="overwrite an existing run directory")
    p.add_argument("--allow-derived", action="store_true",
                   help="run even if legacy files differ from the registry (labelled DERIVED)")

    p = sub.add_parser("evaluate", parents=[common], help="clean-room residuals with evaluator/ies134eval")
    p.add_argument("--run", required=True, help="run directory written by run-legacy")
    p.add_argument("--no-pandapower", action="store_true", help="skip the pandapower cross-solve")
    p.add_argument("--tight-ws", default=None, help="optional tight-tolerance workspace for the stopping-rule table")

    p = sub.add_parser("report", parents=[common], help="figures/tables/CSVs with postprocess/ies134post")
    p.add_argument("--run", required=True)
    p.add_argument("--english", action="store_true", default=None, help="English axis labels")
    p.add_argument("--csv-only", action="store_true", help="skip figures, export CSVs only")

    p = sub.add_parser("all", parents=[common], help="doctor -> run-legacy -> evaluate -> report")
    p.add_argument("--abc", type=int, default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--force", action="store_true")

    for cmd, (mod, _f, hlp, _x, _o) in DELEGATES.items():
        target = "cases/validate_cases.py main" if mod == "validate_cases" else f"{mod}.main"
        p = sub.add_parser(cmd, help=f"{hlp} [delegates to {target}]", add_help=False)
        p.add_argument("args", nargs=argparse.REMAINDER, help=f"arguments for {target}")
    return ap


def main(argv=None) -> int:
    from .textio import safe_stdio
    safe_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in DELEGATES:          # everything after the command belongs to the delegate (incl. --help)
        return run_delegate(argv[0], argv[1:])
    a = build_parser().parse_args(argv)
    if a.cmd in SMALL_BLAS_CMDS:
        _single_thread_blas()  # before numpy/scipy are imported
    case, err = None, None
    try:
        case = load_case(a.case, demo_fallbacks=a.demo_fallbacks)
    except Exception as e:  # noqa: BLE001
        err = repr(e)
    if a.cmd == "doctor":
        from .doctor import doctor
        return doctor(case, err, quick=a.quick, json_out=a.json, out_root=a.out_root)
    if case is None:
        print(f"cannot load case {a.case}: {err}")
        return 2
    if a.cmd == "run-legacy":
        from .legacy import run_legacy
        return run_legacy(case, Path(a.out), a.abc, a.timeout, a.threads, a.force, a.allow_derived)
    if a.cmd == "evaluate":
        from .evaluate import evaluate
        return evaluate(a.run, a.no_pandapower, a.tight_ws)
    if a.cmd == "report":
        from .report import report
        return report(a.run, a.english, a.csv_only)
    if a.cmd == "all":
        from .doctor import doctor
        from .evaluate import evaluate
        from .legacy import run_legacy
        from .report import report
        out = Path(a.out)
        steps = [lambda: doctor(case, out_root=out.parent),
                 lambda: run_legacy(case, out, a.abc, a.timeout, None, a.force, False),
                 lambda: evaluate(out), lambda: report(out)]
        for name, f in zip(("doctor", "run-legacy", "evaluate", "report"), steps):
            print(f"== {name}")
            rc = f()
            if rc:
                print(f"chain stopped at {name} (exit {rc})")
                return rc
        return 0
    return 2
