"""Command line of the xval harness (run from the repository root, or a server snapshot's root: python -m xval ...).

  describe GATE [GATE ...]                 what a complete run of a gate must return: entries with their registered
                                           tolerances, registered states, run settings and the values checked
  manifest [--out FILE] [--quiet]          write xval/results/s6/manifest.json (SO-7) and print its summary
  status [GATE ...]                        per gate: status, verdict, executions (from a fresh manifest, not written)
  verify                                   log integrity only; exit 1 on a problem
  import-disclosed                         log the version-1 partial executions policy_v2 discloses (idempotent)
  import-evidence                          log the executions imported from evidence (decision D5: the 9c6fbf7 CI
                                           run, the S6a-2b verifier recomputes; idempotent; xval/imported.py)
  stamp --out FILE                         (Mac) snapshot stamp for a server run; FILE outside the repository
  push HOST NAME [--dry-run]               (Mac) stamp + rsync the tree to HOST:~/code/ai4r-ies134-s6/NAME/ + stamp
  fetch HOST NAME [--into DIR] [--dry-run] (Mac) copy that snapshot's xval/results/s6 back and merge it
  merge DIR                                (Mac) merge a fetched copy of a server's xval/results/s6 tree
  blocked GATE --area A --reason TEXT      log a registered gate that cannot be run as registered (not_run)
  record-fix --gate G [--gate G ...] --commit C --reason TEXT
                                           record an engine or harness fix (rule R3)
  run-check ITEM CHECK -- CMD ...          run a sign-off check command (SO-6) and log it (passed when rc == 0)
  run-pytest --gate G [--gate G ...] [--quantities G=q1,q2] [--tests G=sub1,sub2] --area A --reason TEXT
             -- PYTEST_ARGS ...            run repository test(s) that compute the gates with AI4R_S6_GATE_RUN=1,
                                           logged as one partial execution per gate with pytest's outcome
  selftest [PYTEST_ARGS ...]               run the harness's own tests (xval/tests, no gate is run)
Gate runs with engine arrays go through the Python API (xval.run_gate), not the command line.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

from .provenance import utc_now


def _harness():
    import xval
    return xval.default()


def _pairs(values, what) -> dict:
    out = {}
    for v in values or []:
        if "=" not in v:
            raise SystemExit(f"--{what} expects GATE=a,b,... (got {v!r})")
        g, rest = v.split("=", 1)
        out[g] = [x for x in rest.split(",") if x]
    return out


def describe(h, gate_id: str) -> dict:
    from .registered import SETTING_CHECKS, check_setting_values
    pf = h.policy_file()
    case, gate = h._gate(pf, gate_id)
    try:
        states, basis = h.expected_states(pf, case, gate)
    except ValueError as e:
        states, basis = None, f"ERROR: {e}"
    settings = {}
    for name in gate.get("run_settings") or []:
        rs = (pf.doc.get("run_settings") or {}).get(name) or {}
        applied, _, _ = check_setting_values(name, rs.get("what", ""), {})
        settings[name] = {"lineage": rs.get("lineage"), "carrier": rs.get("carrier"), "purpose": rs.get("purpose"),
                          "checked_values": ({k: f"{op} {v}" for k, (op, v) in SETTING_CHECKS[name]["checks"].items()}
                                             if applied else {})}
    try:
        entries = h.gate_entries(gate_id)
    except ValueError as e:
        entries = {"ERROR": str(e)}
    return {"gate_id": gate_id, "policy_version": pf.version, "stage": gate.get("stage"), "tier": gate.get("tier"),
            "kind": gate.get("kind"), "report_only": bool(gate.get("report_only")),
            "case_id": case["case_id"], "case_file": case.get("file"), "data_status": case["data_status"],
            "public": case["public"], "entries": entries, "fallback": gate.get("fallback"),
            "elements": gate.get("elements", "all"),
            "states": states if states is None or len(states) <= 80 else states[:5] + ["..."],
            "n_states": None if states is None else len(states), "states_basis": basis,
            "run_settings": settings, "run_setting_exception": gate.get("run_setting_exception"),
            "runnable": case["data_status"] != "to_be_imported" and "tolerances" in gate}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    tail = []
    if "--" in argv:
        i = argv.index("--")
        argv, tail = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(prog="python -m xval", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("describe")
    p.add_argument("gates", nargs="+")
    p = sub.add_parser("manifest")
    p.add_argument("--out")
    p.add_argument("--quiet", action="store_true")
    p = sub.add_parser("status")
    p.add_argument("gates", nargs="*")
    sub.add_parser("verify")
    sub.add_parser("import-disclosed")
    sub.add_parser("import-evidence")
    p = sub.add_parser("stamp")
    p.add_argument("--out", required=True)
    p = sub.add_parser("push")
    p.add_argument("host")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("fetch")
    p.add_argument("host")
    p.add_argument("name")
    p.add_argument("--into")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("merge")
    p.add_argument("src")
    p = sub.add_parser("blocked")
    p.add_argument("gate")
    p.add_argument("--area", required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("record-fix")
    p.add_argument("--gate", action="append", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("run-check")
    p.add_argument("item")
    p.add_argument("check")
    p = sub.add_parser("run-pytest")
    p.add_argument("--gate", action="append", required=True)
    p.add_argument("--quantities", action="append")
    p.add_argument("--tests", action="append")
    p.add_argument("--area", required=True)
    p.add_argument("--reason", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("args", nargs="*")
    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        here = Path(__file__).resolve().parent
        files = sorted(str(f) for f in (here / "tests").glob("xval_test_*.py"))
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files, *a.args, *tail]
        return subprocess.run(cmd, cwd=here.parent).returncode

    h = _harness()
    if a.cmd == "describe":
        print(json.dumps([describe(h, g) for g in a.gates], indent=1, default=str))
        return 0
    if a.cmd == "manifest":
        from . import manifest as m
        path, man = m.write(h, a.out)
        if not a.quiet:
            print("\n".join(m.summary_lines(man)))
        print(f"manifest: {path}")
        if man.get("private_supplement"):
            print("private supplement: <results>/private/manifest_private.json (removable RELEASE_LICENSING item)")
        return 0
    if a.cmd == "status":
        from . import manifest as m
        man = m.build(h)
        for gid, g in man["gates"].items():
            if a.gates and gid not in a.gates:
                continue
            print(f"{gid:28s} {g['stage']} {g['tier']} {'R' if g['report_only'] else ' '} {g['status']:15s} "
                  f"verdict={g['verdict']} n={g['n_executions']} earlier={len(g['earlier_entry_executions'])}")
        return 0
    if a.cmd == "verify":
        from . import manifest as m
        man = m.build(h)
        bad = {k: v for k, v in man["integrity"].items() if v and k not in m.INFORMATIONAL}
        print(json.dumps(bad or {"integrity": "ok"}, indent=1))
        return 1 if bad else 0
    if a.cmd == "import-disclosed":
        from .disclosed import import_disclosed
        for eid, what in import_disclosed(h):
            print(f"{what:8s} {eid}")
        return 0
    if a.cmd == "import-evidence":
        from .imported import import_evidence
        for eid, what in import_evidence(h):
            print(f"{what:8s} {eid}")
        return 0
    if a.cmd == "stamp":
        from .transfer import stamp
        print(json.dumps(stamp(h, a.out), indent=1))
        return 0
    if a.cmd == "push":
        from .transfer import push
        print(json.dumps(push(h, a.host, a.name, dry_run=a.dry_run), indent=1))
        return 0
    if a.cmd == "fetch":
        from .transfer import fetch
        rep = fetch(h, a.host, a.name, into=a.into, dry_run=a.dry_run)
        print(json.dumps(rep, indent=1))
        m = rep.get("merge") or {}
        return 1 if (m.get("conflicts") or m.get("lines_without_record") or m.get("sha_mismatch")) else 0
    if a.cmd == "merge":
        from .transfer import merge
        rep = merge(h, a.src)
        print(json.dumps(rep, indent=1))
        return 1 if (rep["conflicts"] or rep["lines_without_record"] or rep["sha_mismatch"]) else 0
    if a.cmd == "blocked":
        rec = h.log_blocked(a.gate, area=a.area, reason=a.reason)
        print(f"{rec['outcome']} {rec['execution_id']} {rec['record_path']}")
        return 0
    if a.cmd == "record-fix":
        rec = h.record_fix(a.gate, commit=a.commit, reason=a.reason)
        print(f"fix {rec['execution_id']} {rec['record_path']}")
        return 0
    if a.cmd == "run-check":
        if not tail:
            ap.error("run-check needs the command after --")
        started = utc_now()
        p = subprocess.run(tail, cwd=h.repo, capture_output=True)
        rec = h.log_check(a.item, a.check, command=" ".join(shlex.quote(x) for x in tail), returncode=p.returncode,
                          output=p.stdout + b"\n--- stderr ---\n" + p.stderr, started_utc=started)
        print(f"check {a.item} {a.check!r}: rc {p.returncode}, passed {rec['passed']} -> {rec['record_path']}")
        return 0 if rec["passed"] else 1
    if a.cmd == "run-pytest":
        if not tail:
            ap.error("run-pytest needs the pytest arguments after --")
        qs, ts = _pairs(a.quantities, "quantities"), _pairs(a.tests, "tests")
        unknown = (set(qs) | set(ts)) - set(a.gate)
        if unknown:
            ap.error(f"--quantities/--tests name gates not given with --gate: {sorted(unknown)}")
        gates = {g: {"quantities": qs.get(g, "all"), "tests": ts.get(g, [])} for g in a.gate}
        recs = h.run_pytest(gates, tail, area=a.area, reason=a.reason)
        for rec in recs:
            print(f"{rec['gate_id']:22s} {rec['outcome']:8s} {rec['execution_id']} "
                  f"{rec['extra'].get('pytest_summary')} -> {rec['record_path']}")
        return 0 if all(r["outcome"] in ("pass", "not_run") for r in recs) else 1
    return 2
