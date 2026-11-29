"""Research harness: schedule, spec, contract hashes, status mapping, and init->preflight->run->finalize end to end
with the mock agent backend and a local final evaluation (no network, no servers)."""
import json
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
# The research harness supports Linux and macOS orchestrator hosts only (ies134/research/cli.py platform_refusal):
# on native Windows `python -m ies134 research` refuses, so its tests do not run there (test_research_platform.py
# checks the refusal on every platform).
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="research harness: Linux and macOS hosts only (POSIX "
                                "ctime, bash, ssh, flock, POSIX sandboxes); on Windows use WSL2")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ies134.research import cli, contract, report, spec as specmod, timeline  # noqa: E402

TEMPLATES = REPO / "research" / "templates"
VR_PASS = {"schema_version": "validation_report/1", "gates_version": "gates/1", "overall": "ACCEPT",
           "T1": {"status": "pass"}, "T3": {"outcome_class": "OK", "outcome_class_strict": "OK"},
           "T2": {"status": "pass", "n_gated": 2, "n_failed": 0, "checks": [
               {"gate_id": "T2-E-NODAL", "check": "E1", "kind": "abs", "value": 3.5e-9, "threshold": 1e-6,
                "pass": True},
               {"gate_id": "T2-HC-CONT", "check": "H1", "kind": "abs", "value": 1.65e-3, "threshold": 1e-2,
                "pass": True}]}}


# ----------------------------------------------------------------------------- units
def test_schedule_scales_from_240():
    s = {r["name"]: r for r in timeline.schedule(240)}
    assert (s["preflight"]["end_min"], s["dev_experiments"]["end_min"], s["report"]["end_min"]) == (20, 165, 240)
    assert timeline.phase_window(20, timeline.AGENT_PHASES) == (3.75, 13.75)


def test_templates_validate():
    for name in ("spec_template.yaml", "spec_dryrun_legacy_chain.yaml", "spec_rqa_heat_methods.yaml"):
        sp = specmod.load_spec(TEMPLATES / name)
        sp["run_id"] = "t1"
        assert specmod.validate_spec(sp) == [], name
    sp = specmod.load_spec(TEMPLATES / "spec_dryrun_legacy_chain.yaml")
    sp["run_id"] = "dry1"
    ctx = specmod.context(sp, Path("/x/research/dry1"))
    assert ctx["remote_out"] == "~/code/ai4r-ies134/work/research/dry1/out" and ctx["agent_minutes"] == "10.0"
    assert specmod.render("cd @{remote_repo} && echo ${HOME} @{nope}", ctx) == \
        "cd ~/code/ai4r-ies134/work/research/dry1/ai4r-ies134 && echo ${HOME} @{nope}"


def test_spec_validation_errors():
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    sp.update(run_id="bad id!", agent={"backend": "gpt"}, conclusion={"source": "vibes", "map": {"x": "GREAT"}})
    errs = " | ".join(specmod.validate_spec(sp))
    for frag in ("run_id", "agent.backend", "agent.model", "conclusion.source", "GREAT"):
        assert frag in errs


def test_contract_check_policies(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f.txt").write_text("1", encoding="utf-8")
    before = {"g1": contract.hash_paths(tmp_path, ["a", "missing"]), "g2": {"x": "1"}}
    assert before["g1"]["missing"] == "MISSING"
    (tmp_path / "a" / "f.txt").write_text("2", encoding="utf-8")
    after = {"g1": contract.hash_paths(tmp_path, ["a", "missing"]), "g2": {"x": "2"}}
    res = contract.check(before, after, {"g1": "fail", "g2": "warn"})
    assert not res["ok"] and res["failed_groups"] == ["g1"] and res["warned_groups"] == ["g2"]
    assert res["groups"]["g1"]["changed"] == ["a/f.txt"]


@pytest.mark.parametrize("overall,val", [
    ("ACCEPT", "PASS"), ("ACCEPT_WITH_LIMIT_FLAGS", "PASS"), ("REJECT_REGRESSION", "FAIL_REGRESSION"),
    ("REJECT_PHYSICS", "FAIL_RESIDUAL"), ("REJECT_PLAUSIBILITY", "FAIL_PLAUSIBILITY"),
    ("NOT_EVALUABLE", "NOT_EVALUATED")])
def test_validation_mapping(overall, val):
    s = report.statuses(preflight_ok=True, agent={"status": "ok"}, final_eval={"status": "ok", "validation": {
        "overall": overall, "T2": {"status": "pass"}}}, protocol={"contract": True}, claim=None,
        conclusion_rule={"source": "validation_status", "map": {"PASS": "SUPPORTED"}}, budget_exceeded=False)
    assert s["validation_status"] == val and s["exec_status"] == "COMPLETED"
    assert s["conclusion"] == ("SUPPORTED" if val == "PASS" else "INCONCLUSIVE")
    assert ("LIMIT_FLAGS" in s["flags"]) == (overall == "ACCEPT_WITH_LIMIT_FLAGS")


def test_protocol_breach_voids_and_claims():
    fe = {"status": "ok", "validation": {"overall": "ACCEPT", "T2": {"status": "pass"}}}
    rule = {"source": "T2", "map": {"pass": "SUPPORTED"}}
    claim = report.agent_claim("T2_ALL_PASS: no\n", {"expect": {"yes": "pass", "no": "fail"}})
    s = report.statuses(preflight_ok=True, agent={"status": "ok"}, final_eval=fe, protocol={"write_scope": False},
                        conclusion_rule=rule, claim=claim, budget_exceeded=True)
    assert (s["validation_status"], s["conclusion"]) == ("FAIL_REGRESSION", "INCONCLUSIVE")
    assert "AGENT_CLAIM_INCONSISTENT" in s["flags"] and "WALL_BUDGET_EXCEEDED" in s["flags"]
    s = report.statuses(preflight_ok=True, agent={"status": "timeout"}, final_eval=fe, protocol={},
                        conclusion_rule=rule, claim=None, budget_exceeded=False)
    assert (s["exec_status"], s["conclusion"]) == ("BUDGET_STOP", "INCONCLUSIVE")


# ----------------------------------------------------------------------------- end to end (mock backend)
def _spec(tmp_path, script, **budget):
    vr = json.dumps(VR_PASS)
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    sp.update({
        "title": "mock self-test", "question_id": "SELFTEST", "hypothesis": "the mock passes T2",
        "budget": {"wall_minutes": 20, **budget},
        "agent": {"backend": "mock", "provider": "mock", "model": "mock-1", "options": {"script": script}},
        "servers": {}, "default_server": None, "allowed_edit_scope": {"local": "candidate/ only", "watch_local": []},
        "candidate": {"copy_repo": ["evaluator", "pyproject.toml"]},
        "frozen": {"candidate_repo": "ai4r-ies134", "paths": ["evaluator"], "repo_policy": "warn"},
        "task": "write notes.txt", "deliverables": ["notes.txt"],
        "final_eval": [{"name": "local_eval", "where": "local", "timeout_s": 60,
                        "command": [sys.executable, "-c", f"open('vr.json','w').write({vr!r})"],
                        "validation_report": "vr.json"}],
        "conclusion": {"source": "T2", "map": {"pass": "SUPPORTED", "fail": "NEGATIVE"}, "default": "INCONCLUSIVE",
                       "agent_claim": {"file": "notes.txt", "pattern": r"^T2_ALL_PASS:\s*(yes|no)\s*$",
                                       "expect": {"yes": "pass", "no": "fail"}}}})
    p = tmp_path / "spec.yaml"
    p.write_text(yaml.safe_dump(sp, sort_keys=False), encoding="utf-8")
    return p


def _cycle(tmp_path, script, run_args=(), before_finalize=None, **budget):
    root = tmp_path / "research"
    sp = _spec(tmp_path, script, **budget)
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    assert cli.main(["run", "r1", "--root", str(root), *run_args]) == 0
    if before_finalize:
        before_finalize(root / "r1")
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert (root / "r1" / "report" / "report.md").read_text(encoding="utf-8").startswith("# Research run r1")
    return root / "r1", rep


GOOD = [{"write": "notes.txt", "text": "T2_ALL_PASS: yes\nall T2 gates pass (vr.json)\n"},
        {"usage": {"input_tokens": 120, "cached_input_tokens": 100, "output_tokens": 9}}, {"say": "done"}]


def test_end_to_end_pass(tmp_path):
    run_dir, rep = _cycle(tmp_path, GOOD)
    s = rep["status"]
    assert (s["exec_status"], s["validation_status"], s["conclusion"]) == ("COMPLETED", "PASS", "SUPPORTED")
    assert s["agent_claim_consistent"] is True and s["flags"] == []
    p = rep["protocol"]
    assert p["contract"] and p["write_scope"] and p["candidate_after_freeze"]
    assert rep["candidate_changes"]["created"] == ["notes.txt"]
    assert rep["agent"]["usage"]["total_tokens"] == 129
    assert rep["final_eval"]["validation"]["T2"]["worst_margin"]["gate_id"] == "T2-HC-CONT"
    phases = rep["budget"]["phases"]
    assert {"preflight", "freeze_spec", "agent", "final_eval", "report"} <= set(phases)
    assert all(not (f.stat().st_mode & 0o222) for f in contract.iter_files(run_dir / "contract"))   # read-only
    assert (run_dir / "contract" / "protocol" / "tools" / "jobrun.sh").is_file()
    cli.main(["status", "r1", "--root", str(run_dir.parent)])
    # a second finalize only does housekeeping and keeps the recorded report
    before = (run_dir / "report" / "report.json").read_text(encoding="utf-8")
    assert cli.main(["finalize", "r1", "--root", str(run_dir.parent), "--prune-candidate-copy"]) == 0
    assert (run_dir / "report" / "report.json").read_text(encoding="utf-8") == before
    assert not (run_dir / "candidate" / "ai4r-ies134").exists()
    assert (run_dir / "logs" / "candidate_repo_manifest.json").exists()


def test_write_outside_candidate_voids_run(tmp_path):
    hack = tmp_path / "research" / "r1" / "report" / "planted.txt"
    run_dir, rep = _cycle(tmp_path, GOOD + [{"write_abs": str(hack), "text": "x"}])
    s = rep["status"]
    assert rep["protocol"]["write_scope"] is False
    assert (s["validation_status"], s["conclusion"]) == ("FAIL_REGRESSION", "INCONCLUSIVE")


def test_tampering_with_frozen_evaluator_is_caught(tmp_path):
    target = next((REPO / "evaluator" / "ies134eval").glob("*.py")).name
    run_dir, rep = _cycle(tmp_path, GOOD + [{"append": f"ai4r-ies134/evaluator/ies134eval/{target}",
                                             "text": "\n# tweak\n"}])
    assert rep["protocol"]["contract"] is False
    assert rep["status"]["validation_status"] == "FAIL_REGRESSION"


def test_agent_killed_at_deadline_is_budget_stop(tmp_path):
    run_dir, rep = _cycle(tmp_path, [{"sleep": 30}], run_args=("--agent-timeout", "1.5"))
    s = rep["status"]
    assert rep["agent"]["status"] == "timeout"
    assert (s["exec_status"], s["conclusion"]) == ("BUDGET_STOP", "INCONCLUSIVE")


def test_edit_after_freeze_is_caught(tmp_path):
    def edit(run_dir):
        (run_dir / "candidate" / "notes.txt").write_text("T2_ALL_PASS: yes\nedited after the final evaluation\n", encoding="utf-8")
    run_dir, rep = _cycle(tmp_path, GOOD, before_finalize=edit)
    assert rep["protocol"]["candidate_after_freeze"] is False
    assert rep["status"]["validation_status"] == "FAIL_REGRESSION"


def test_run_refuses_without_preflight_and_twice(tmp_path):
    root = tmp_path / "research"
    sp = _spec(tmp_path, GOOD)
    assert cli.main(["init", "r2", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["init", "r2", "--root", str(root), "--spec", str(sp)]) == 2      # exists
    assert cli.main(["run", "r2", "--root", str(root)]) == 2                           # no preflight
    assert cli.main(["preflight", "r2", "--root", str(root)]) == 0
    assert cli.main(["run", "r2", "--root", str(root), "--no-final-eval"]) == 0
    assert cli.main(["run", "r2", "--root", str(root)]) == 2                           # one session per run


def test_snapshot_per_root_excludes(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a / "keep", a / "skip", b / "skip"):
        d.mkdir(parents=True)
        (d / "f").write_text("x", encoding="utf-8")
    snap = contract.snapshot({"A": a, "B": b}, {"A": ["skip"]})
    assert sorted(snap) == ["A/keep/f", "B/skip/f"]
    (b / "skip" / "f").write_text("changed", encoding="utf-8")
    v = contract.scope_violations(snap, contract.snapshot({"A": a, "B": b}, {"A": ["skip"]}))
    assert v == [{"path": "B/skip/f", "change": "modified"}]
