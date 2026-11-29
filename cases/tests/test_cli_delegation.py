"""python -m ies134 delegating subcommands (run-ref, iescore, research, registry) and the unchanged own commands.

Kept in cases/tests because the integration track owns ies134/cli.py but not ies134/tests/. No Octave needed:
the delegates are called with --help / info / validation commands only.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from ies134 import cli  # noqa: E402

OWN = ["doctor", "run-legacy", "evaluate", "report", "all"]
DELEGATED = ["run-ref", "iescore", "research", "registry", "results"]


def _subcommands():
    ap = cli.build_parser()
    sub = next(a for a in ap._actions if a.__class__.__name__ == "_SubParsersAction")
    return list(sub.choices)


def test_parser_lists_own_and_delegated_commands_in_order():
    assert _subcommands() == OWN + DELEGATED
    assert set(cli.DELEGATES) == set(DELEGATED)
    assert cli.DELEGATES["run-ref"][0] == "ies134.refv1"
    assert cli.DELEGATES["iescore"][0] == "iescore.cli"
    assert cli.DELEGATES["research"][0] == "ies134.research.cli"
    assert cli.DELEGATES["registry"][0] == "validate_cases"
    assert cli.DELEGATES["results"][0] == "iesresults.cli"


def test_own_commands_unchanged():
    ap = cli.build_parser()
    a = ap.parse_args(["doctor", "--quick"])
    assert a.cmd == "doctor" and a.quick and a.case.endswith("legacy_abc1.yaml")
    a = ap.parse_args(["run-legacy", "--abc", "2", "--out", "x", "--threads", "1", "--allow-derived"])
    assert (a.abc, a.out, a.threads, a.allow_derived) == (2, "x", 1, True)
    a = ap.parse_args(["evaluate", "--run", "r", "--no-pandapower"])
    assert a.no_pandapower and a.run == "r"
    a = ap.parse_args(["all", "--out", "o", "--timeout", "5"])
    assert a.timeout == 5.0
    with pytest.raises(SystemExit):
        ap.parse_args(["run-legacy"])          # --out is still required
    assert "cases/legacy_abc1.yaml" in ap._subparsers._group_actions[0].choices["doctor"].format_help()


def test_registry_delegation_and_validate_alias(capsys):
    assert cli.main(["registry", "gates"]) == 0
    assert "gates (" in capsys.readouterr().out
    assert cli.main(["registry", "validate"]) == 0          # validate == all
    out = capsys.readouterr().out
    assert "registry (" in out and "gates (" in out
    assert cli.main(["registry", "build-report"]) == 1     # no RUN_DIR: an error, not a silent pass
    assert cli.main(["registry", "runs", str(REPO / "no_such_dir")]) == 1


def test_registry_without_arguments_runs_all(capsys):
    assert cli.main(["registry"]) == 0
    assert "registry (" in capsys.readouterr().out


def test_research_delegation_help(capsys):
    if sys.platform == "win32":     # the research harness supports Linux and macOS hosts only: one-line refusal
        assert cli.main(["research", "--help"]) == 2
        err = capsys.readouterr().err
        assert "WSL2" in err and len(err.strip().splitlines()) == 1
        return
    assert cli.main(["research", "--help"]) == 0
    assert "init" in capsys.readouterr().out


def test_iescore_delegation():
    fn, why = cli._load_delegate("iescore")
    if fn is None:
        pytest.skip(f"iescore not importable here: {why}")
    assert cli.main(["iescore", "--help"]) == 0


def test_run_ref_delegation_or_graceful_message(capsys):
    fn, why = cli._load_delegate("run-ref")
    rc = cli.main(["run-ref", "--help"])
    if fn is None:
        assert rc == 2 and "not available" in capsys.readouterr().err
    else:
        assert rc == 0


def test_missing_delegate_is_a_message_not_a_traceback(monkeypatch, capsys):
    monkeypatch.setitem(cli.DELEGATES, "run-ref", ("ies134.no_such_module", "main", "x", None, "nowhere"))
    assert cli.main(["run-ref", "run", "--profile", "corrected"]) == 2
    err = capsys.readouterr().err
    assert "not available" in err and "no_such_module" in err and "Traceback" not in err
    monkeypatch.setitem(cli.DELEGATES, "research", ("ies134.cli", "no_such_function", "x", None, "here"))
    assert cli.main(["research", "status"]) == 2
    assert "no callable no_such_function()" in capsys.readouterr().err


def test_delegate_exit_codes_pass_through(monkeypatch):
    calls = []

    class Fake:
        @staticmethod
        def main(argv):
            calls.append(argv)
            if argv and argv[0] == "exit3":
                raise SystemExit(3)
            if argv and argv[0] == "msg":
                raise SystemExit("bad usage")
            return 7 if argv else None

    monkeypatch.setattr(cli, "_load_delegate", lambda cmd: (Fake.main, None))
    assert cli.main(["iescore", "a", "--b"]) == 7 and calls[-1] == ["a", "--b"]
    assert cli.main(["research"]) == 0
    assert cli.main(["run-ref", "exit3"]) == 3
    assert cli.main(["run-ref", "msg"]) == 1
    assert cli.main(["registry"]) == 7 and calls[-1] == ["all"]


def test_delegates_do_not_load_the_case_file(monkeypatch):
    monkeypatch.setattr(cli, "load_case", lambda *_: (_ for _ in ()).throw(AssertionError("case loaded")))
    monkeypatch.setattr(cli, "_load_delegate", lambda cmd: (lambda argv: 0, None))
    assert cli.main(["research", "status", "--case", "nope.yaml"]) == 0


def test_registry_options_without_a_command_mean_all(capsys):
    """`python -m ies134 registry --check-paths` used to be an argparse usage error (re-review, round 2)."""
    assert cli.registry_argv([]) == ["all"]
    assert cli.registry_argv(["validate", "--check-paths"]) == ["all", "--check-paths"]
    assert cli.registry_argv(["--check-paths"]) == ["all", "--check-paths"]
    assert cli.registry_argv(["--engine", "builtin", "gates"]) == ["--engine", "builtin", "gates"]
    assert cli.registry_argv(["--help"]) == ["--help"] and cli.registry_argv(["-h"]) == ["-h"]
    assert cli.registry_argv(["build-report", "d"]) == ["build-report", "d"]
    # the command may follow options; `validate` is an alias wherever it stands (review: `--check-paths validate`)
    assert cli.registry_argv(["--check-paths", "validate"]) == ["--check-paths", "all"]
    assert cli.registry_argv(["--engine", "builtin", "validate"]) == ["--engine", "builtin", "all"]
    assert cli.registry_argv(["--registry", "validate"]) == ["all", "--registry", "validate"]   # an option value
    assert cli.registry_argv(cli.registry_argv(["--check-paths"])) == ["all", "--check-paths"]  # idempotent
    assert cli.main(["registry", "--engine", "builtin", "validate"]) == 0
    capsys.readouterr()
    import validate_cases as vc                      # the two copies of the rule agree
    assert cli.REGISTRY_VALUE_OPTIONS == vc.VALUE_OPTIONS and cli.REGISTRY_ALIASES == vc.COMMAND_ALIASES
    for argv in ([], ["validate"], ["--check-paths"], ["--check-paths", "validate"], ["-h"], ["gates", "-h"],
                 ["--engine", "builtin", "gates"], ["--out=x", "build-report", "d"], ["--registry", "r.yaml"],
                 ["--", "x"], ["runs", "a", "b"], ["--engine-profile", "iescore/legacy", "build-report", "d"]):
        assert cli.registry_argv(argv) == vc.default_command(argv), argv
    assert cli.main(["registry", "--engine", "builtin"]) == 0
    out = capsys.readouterr().out
    assert "registry (" in out and "gates (" in out


def test_registry_usage_names_the_ies134_command(capsys):
    assert cli.main(["registry", "--help"]) == 0
    out = capsys.readouterr().out
    assert "usage: python -m ies134 registry" in out and "__main__.py" not in out
    assert cli.main(["registry", "no-such-command"]) == 2
    assert "usage: python -m ies134 registry" in capsys.readouterr().err


def test_prog_is_passed_only_to_delegates_that_accept_it(monkeypatch):
    seen = {}

    def with_prog(argv, prog=None):
        seen["with"] = (argv, prog)
        return 0

    def without_prog(argv):
        seen["without"] = argv
        return 0

    monkeypatch.setattr(cli, "_load_delegate", lambda cmd: (with_prog if cmd == "registry" else without_prog, None))
    assert cli.main(["registry", "--check-paths"]) == 0 and seen["with"] == (["all", "--check-paths"], "python -m ies134 registry")
    assert cli.main(["iescore", "info"]) == 0 and seen["without"] == ["info"]


def test_missing_input_data_in_a_delegate_is_a_message_not_a_traceback(monkeypatch, capsys):
    """Public clone without legacy/: `python -m ies134 iescore run --case ies134` must say what is missing (exit 2)."""
    def needs_demo(argv):
        raise FileNotFoundError("legacy Demo directory not found; set IES134_DEMO_DIR")

    def broken(argv):
        raise ValueError("a real bug")

    monkeypatch.setattr(cli, "_load_delegate", lambda cmd: (needs_demo if cmd == "iescore" else broken, None))
    assert cli.main(["iescore", "run", "--case", "ies134"]) == 2
    err = capsys.readouterr().err
    assert "python -m ies134 iescore: legacy Demo directory not found" in err and "Traceback" not in err
    with pytest.raises(ValueError):                  # other exceptions are not hidden
        cli.main(["research", "status"])
