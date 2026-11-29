"""WP10: the orchestrator `python -m paperflow.repro` (cli.py, status.py, report.py).

Fast tests: usage and exit codes, the build gates, status.json and its blockers (card review, ledger approval), the
agent's redacted ledger view and the staged dev_check jobs.  Slow test (marker 'slow'): a mock end-to-end run of the
golden Liu candidate from build to report, with an idempotent re-evaluation, a byte-identical rerun, a trusted-only
re-judge, a resume after a simulated kill mid-evaluation, select, reveal (once), transfer, export and report.  It needs
the registered metamorphic seeds ($AI4R_S9_SEALED); without them it checks that evaluate exits 4 and stops there.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from paperflow.repro import cli
from paperflow.repro import schema as S
from paperflow.repro import status as ST

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FX = HERE / "fixtures"
BARRY = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
needs_barry = pytest.mark.skipif(not BARRY.is_file(), reason="Barry Island data (CC BY 4.0) not in this tree")
needs_liu_pack = pytest.mark.skipif(not (REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").is_file(),
                                    reason="Liu pack removed (public release layout)")
OPEN_BENCH =[REPO / "cases" / "benchmarks" / d for d in ("barry_liu2016", "barry_solutil", "pandapipes", "synthetic",
                                                        "wgu101")]
CARD_FX = FX / "candidates" / "liu2016_barry"


def _bench_args():
    out = []
    for b in OPEN_BENCH:
        if b.is_dir():
            out += ["--bench-dir", str(b)]
    return out


def _paper_dir(tmp: Path) -> Path:
    """A synthetic paper (the schema fixtures' toy text) staged as full.md / pages.md."""
    d = tmp / "paper"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FX / "schema" / "paper" / "full.txt", d / "full.md")
    shutil.copyfile(FX / "schema" / "paper" / "pages.txt", d / "pages.md")
    return d


def _main(args, capsys):
    code = cli.main(args)
    out = capsys.readouterr().out
    return code, json.loads(out[out.index("{"):]) if "{" in out else {}


# ============================================================================================ fast
def test_usage_errors_exit_2(capsys, tmp_path):
    assert cli.main(["no-such-command"]) == cli.EXIT_USAGE
    code, out = _main(["status"], capsys)
    assert code == cli.EXIT_USAGE and "--run" in out["error"]
    code, out = _main(["status", "--run", "nope", "--root", str(tmp_path)], capsys)
    assert code == cli.EXIT_USAGE and "not a built run" in out["error"]
    code, out = _main(["build", "--paper", "no_such_paper", "--root", str(tmp_path)], capsys)
    assert code == cli.EXIT_USAGE


def test_status_document_validates_and_blocked_needs_a_blocker(tmp_path):
    from paperflow.repro.runner import task as T
    run = T.RunDir(tmp_path / "r1", "liu2016_barry")
    run.result.mkdir(parents=True)
    doc = ST.write_status(run, "card", "blocked", blockers=[ST.blocker("card_review", "card_review", "awaits review",
                                                                        "python -m paperflow.repro approve ...")])
    assert S.validate(doc, "status") == [] and ST.read_status(run)["state"] == "blocked"
    doc = ST.write_status(run, "evaluate", "blocked", message="why")
    assert doc["blockers"] and doc["blockers"][0]["message"] == "why"
    with pytest.raises(ValueError):
        ST.write_status(run, "no-stage", "passed")
    assert len((run.result / ST.HISTORY).read_text(encoding="utf-8").splitlines()) == 2


@needs_barry
def test_build_blockers_and_the_agent_ledger_view(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "blind_of", lambda pol: None)      # the non-blind path (Liu 1.2.0 itself is blind)
    root = tmp_path / "runs"
    code, out = _main(["build", "--paper", "liu2016_barry", "--inputs", "gold", "--run-id", "cli-fast", "--root",
                       str(root), "--paper-dir", str(_paper_dir(tmp_path))] + _bench_args(), capsys)
    assert code == 0, out
    run = root / "cli-fast"
    assert sorted(out["cases"]) == ["ipsa_electric_only.json", "islanded_coupled_power_flow.json",
                                    "sincal_heat_only.json"]
    assert ST.read_status(run)["state"] == "passed"
    assert (run / "contract" / "ledger_draft.json").is_file() and not (run / "work" / "inputs" / "ledger_A0.json").exists()
    params = json.loads((run / "work" / "inputs" / "params.canonical.json").read_text(encoding="utf-8"))
    assert "results" not in params and "built_from" not in params and "reference" not in params
    # an impl session before the approvals is blocked: card review and ledger approval appear in status.json
    code, out = _main(["session", "--stage", "impl", "--backend", "mock", "--run", "cli-fast", "--root", str(root)],
                      capsys)
    assert code == cli.EXIT_INTEGRITY
    st = ST.read_status(run)
    assert st["state"] == "blocked" and {"card_review", "ledger_approval"} <= {b["kind"] for b in st["blockers"]}
    assert S.validate(st, "status") == []
    # the ledger cannot be approved before the card; the card cannot be approved before its session
    code, out = _main(["approve", "--what", "ledger", "--reviewer", "claude-dev", "--run", "cli-fast", "--root",
                       str(root)], capsys)
    assert code == cli.EXIT_INTEGRITY and ST.read_status(run)["blockers"][0]["kind"] == "card_review"
    code, out = _main(["approve", "--what", "card", "--reviewer", "claude-dev", "--run", "cli-fast", "--root",
                       str(root)], capsys)
    assert code == cli.EXIT_INTEGRITY
    # the agent's ledger view: values unchanged, no benchmark marker, the full ledger stays in contract/
    from paperflow.repro.inputs import ledger as LG
    from paperflow.repro.runner import task as T
    draft = json.loads((run / "contract" / "ledger_draft.json").read_text(encoding="utf-8"))
    led = LG.approve(draft, "claude-dev", "2026-10-29")
    marks = T.benchmark_markers(OPEN_BENCH)
    view = cli.agent_ledger(led, marks)
    text = json.dumps(view)
    assert not [m for m in marks if m in text]
    assert S.validate(view, "ledger") == [] and LG.check(view) == []
    assert [(e["key"], e["value"], e["status"]) for e in view["entries"]] == \
        [(e["key"], e["value"], e["status"]) for e in led["entries"]]
    assert LG.verify_approval(led) is None and "sha256" not in view["approved"]


def test_protocol_record_has_the_evaluator_shape(tmp_path):
    from paperflow.repro.eval import protocol as PR
    from paperflow.repro.runner import task as T
    run = T.RunDir(tmp_path / "r2", "liu2016_barry")
    for z in T.ZONES:
        (run.path / z).mkdir(parents=True)
    (run.logs / "build.json").write_text(json.dumps({"paper_id": "liu2016_barry", "gates": {"ok": True, "leak": {},
                                                                                            "sealed": {}}}))
    (run.result / "sessions").mkdir()
    rec = {"stage": "impl", "label": "impl", "network": False, "backend": "mock", "probe": None,
           "inputs_tampered": {"changed": ["inputs/params.canonical.json"], "missing": [], "added": []},
           "scope_violations": ["result/planted.txt"], "audit": {"rows": [{"web_events": 1}]},
           "capability": "unconfined"}
    (run.result / "sessions" / "impl.json").write_text(json.dumps(rec))
    proto = cli.protocol_record(run)
    checks = {c["id"]: c for c in PR.protocol_checks(proto, "sandbox-exec", job_modes=["sandbox-exec"])}
    assert checks["P1"]["status"] == "FAIL" and checks["P2"]["status"] == "FAIL" and checks["P3"]["status"] == "FAIL"
    assert checks["P5"]["status"] == "PASS" and cli.capability_of(run) == "unconfined"


# ============================================================================================ slow: mock end to end
def _child_python():
    return os.environ.get("AI4R_REPRO_PYTHON") or sys.executable


def _registered_seeds_present(paper_id: str) -> bool:
    """$AI4R_S9_SEALED/<paper>/seeds.json exists and its sha256 is the registered seed_sha256 (hashed, never shown)."""
    root = os.environ.get("AI4R_S9_SEALED")
    p = Path(root) / paper_id / "seeds.json" if root else None
    if p is None or not p.is_file():
        return False
    want = (cli.policy_of(paper_id)[0].get("metamorphic") or {}).get("seed_sha256")
    return hashlib.sha256(p.read_bytes()).hexdigest() == want


def _same_build_for(py: str) -> tuple:
    """The CLI runs as `py -m paperflow.repro` with children `py -I`: (ok, reason) for a bitwise coordinator replay."""
    probe = "import numpy, scipy, platform, json; print(json.dumps([numpy.__version__, scipy.__version__]))"
    a = subprocess.run([py, "-c", probe], capture_output=True, text=True)
    b = subprocess.run([py, "-I", "-c", probe], capture_output=True, text=True)
    if a.returncode or b.returncode:
        return False, f"{py} cannot import numpy/scipy"
    va, vb = json.loads(a.stdout), json.loads(b.stdout)
    if va != vb:
        return False, f"{py} imports numpy {va[0]} but `{py} -I` imports {vb[0]}: set AI4R_REPRO_PYTHON"
    if tuple(int(x) for x in va[0].split(".")[:2]) < (1, 22):
        return False, f"numpy {va[0]} < 1.22 (iescore's thermal solver)"
    return True, ""


@pytest.mark.slow
@needs_barry
def test_mock_end_to_end_build_to_report(tmp_path):
    from paperflow.repro.eval import isolate as ISO
    try:
        ISO.detect("auto")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no confined children here: {e}")
    py = _child_python()
    ok, why = _same_build_for(py)
    if not ok:
        pytest.skip(why)
    root, rid = tmp_path / "runs", "cli-e2e"
    env = dict(os.environ, AI4R_REPRO_PYTHON=py, PYTHONDONTWRITEBYTECODE="1")
    seeds_ok = _registered_seeds_present("liu2016_barry")  # MATH-3: evaluate needs them (else exit 4, checked below)

    def run(*args, ok=(0,)):
        cmd = [py, "-B", "-m", "paperflow.repro", *args, "--root", str(root)] + _bench_args()
        if args[0] != "build":
            cmd += ["--run", rid]
        p = subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True)
        assert p.returncode in ok, (args, p.returncode, p.stdout[-1500:], p.stderr[-1500:])
        out = p.stdout
        return json.loads(out[out.index("{"):])
    lit = REPO.parent / "literature_pack" / "papers" / "liu2016_barry" / "mineru4"
    b = ["build", "--paper", "liu2016_barry", "--inputs", "gold", "--run-id", rid]
    real_paper = (lit / "content_list.json").is_file()
    if not real_paper:
        b += ["--paper-dir", str(_paper_dir(tmp_path))]
    run(*b)
    rd = root / rid
    bj = json.loads((rd / "logs" / "build.json").read_text(encoding="utf-8"))
    card = json.loads((CARD_FX / "method_card.approved.json").read_text(encoding="utf-8"))
    card["inputs"] = {"markdown_sha256": bj["markdown_sha256"], "params_sha256": bj["params_sha256"]}
    card_text = json.dumps(card, indent=1, ensure_ascii=False) + "\n"
    csha = hashlib.sha256(card_text.encode()).hexdigest()
    (tmp_path / "card.json").write_text(json.dumps([{"write": "out/method_card.json", "text": card_text},
                                                    {"usage": {"input_tokens": 1500, "output_tokens": 400}}]))
    tree = CARD_FX / "tree"
    files = []
    for q in sorted(tree.rglob("*")):
        if q.is_file() and "__pycache__" not in q.parts:
            t = q.read_text(encoding="utf-8")
            if q.name == "method.yaml":
                t = "\n".join(("card_sha256: " + csha) if l.startswith("card_sha256:") else l
                              for l in t.splitlines()) + "\n"
            files.append({"write": f"methods/liu2016_barry/{q.relative_to(tree).as_posix()}", "text": t})
    (tmp_path / "impl.json").write_text(json.dumps(files + [{"write": "notes.txt", "text": "mock\n"},
                                                            {"usage": {"input_tokens": 9000, "output_tokens": 2500}}]))
    run("probe", "--backend", "mock")
    s = run("session", "--stage", "card", "--backend", "mock", "--model", "mock", "--mock-script",
            str(tmp_path / "card.json"))
    assert s["exec_status"] == "COMPLETED"
    st = run("status")
    if real_paper:                                        # cardcheck passes: the card awaits the reviewer
        assert st["state"] == "blocked" and st["blockers"][0]["kind"] == "card_review"
    else:                                                 # the synthetic paper holds none of the card's quotes
        assert st["state"] == "failed"
    approve = ["approve", "--what", "card", "--reviewer", "claude-dev", "--date", "2026-10-29"]
    run(*approve, *(() if real_paper else ("--accept-findings",)))
    led = run("approve", "--what", "ledger", "--reviewer", "claude-dev", "--date", "2026-10-29")
    assert len(led["jobs"]) == 8
    run("session", "--stage", "impl", "--backend", "mock", "--model", "mock", "--mock-script",
        str(tmp_path / "impl.json"))
    fz = run("freeze")
    assert fz["round"] == 0 and fz["s1_ok"]
    if not seeds_ok:
        out = run("evaluate", ok=(cli.EXIT_ENV,))
        assert "metamorphic seeds" in out["error"] and not (rd / "eval" / "r0" / "verdict.json").exists()
        pytest.skip("the registered metamorphic seeds ($AI4R_S9_SEALED/liu2016_barry/seeds.json) are not on this "
                    "host: evaluate refused with exit 4 (checked); the rest of the run needs them")
    v1 = run("evaluate")
    assert (v1["exec_status"], v1["validation_status"], v1["conclusion"]) == ("COMPLETED", "PASS", "SUPPORTED")
    assert run("evaluate")["reused"] is True
    first = (rd / "eval" / "r0" / "verdict.json").read_bytes()
    assert run("evaluate", "--again")["identical_to_first"] is True
    tj = run("evaluate", "--trusted-only")
    assert tj["same_core_as_stored"] is True and tj["isolation"] == "trusted-only"
    from paperflow.repro.eval import compare as EC              # the re-judge's directory side (F2 deviations)
    assert tj["rejudge_dir"] == "eval/r0/rejudge" and (rd / "eval" / "r0" / "rejudge" / "checks.jsonl").is_file()
    cmp = EC.compare_verdicts(rd / "eval" / "r0", rd / "eval" / "r0" / "rejudge")
    assert cmp["consistent"], cmp["failures"]
    # a kill mid-evaluation: the verdict and the last jobs are gone; the rerun resumes from the stored jobs
    ev = rd / "eval" / "r0"
    lines = (ev / "jobs.jsonl").read_text(encoding="utf-8").splitlines()
    for ln in lines[-5:]:
        shutil.rmtree(ev / "jobs" / json.loads(ln)["name"], ignore_errors=True)
    (ev / "jobs.jsonl").write_text("\n".join(lines[:-5]) + "\n", encoding="utf-8")
    (ev / "verdict.json").unlink()
    run("evaluate")
    assert (ev / "verdict.json").read_bytes() == first
    sel = run("select")
    assert sel["selected"] == 0
    rv = run("reveal")
    assert rv["validation_status"] == "PASS" and rv["conclusion"] in ("ASSUMPTION_SENSITIVE", "SUPPORTED")
    gated = {c["id"]: c["status"] for c in json.loads((rd / "result" / "verdict.json").read_text())["checks"]
             if c["tier"] == "R" and c["binding"]}
    assert gated == {"R:BARRY-C-EL-IPSA": "PASS", "R:BARRY-C-TREE.p1": "PASS", "R:BARRY-C-TREE.p4": "PASS"}
    assert rv["conclusion"] == "ASSUMPTION_SENSITIVE"          # the Ta corners flip the tree flows (registered)
    run("reveal", ok=(cli.EXIT_INTEGRITY,))
    if (REPO / "legacy" / "demo_mef").is_dir() or os.environ.get("IES134_DEMO_DIR"):
        tr = run("transfer")
        assert (tr["validation_status"], tr["conclusion"]) == ("PASS", "DEGENERATE")
    pk = run("export")["packages"]
    assert {p["name"] for p in pk if p["valid"]} >= {"main", "integrated"}
    p = subprocess.run([py, "-m", "iesresults", "validate", str(rd / "result" / "packages" / "main")], cwd=str(REPO),
                       env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout[-800:]
    if (REPO / "legacy" / "demo_mef").is_dir() or os.environ.get("IES134_DEMO_DIR"):
        # S9 harden round 2 (Q4): the IES134 package is exported from the start ies134_transfer.yaml selects (S0 when
        # it converges with T and AGREE passing, else the nearest converged scale; the golden: scale 2)
        ies = {x["name"]: x for x in pk}["ies134_abc1_integrated"]
        assert ies["valid"] and ies["refused"] is None and ies["path"], ies
        used = ies["start_selection"]["start_used"]
        assert used is not None and ies["entry"] == used["entry"]
        p = subprocess.run([py, "-m", "iesresults", "validate", str(rd / "result" / "packages" /
                                                                     "ies134_abc1_integrated")],
                           cwd=str(REPO), env=env, capture_output=True, text=True)
        assert p.returncode == 0, p.stdout[-800:]
        meth = json.loads((rd / ies["path"]).read_text(encoding="utf-8"))["run"]["method"]
        assert meth["start_used"] == used and meth["entry"] == used["entry"]
        assert meth["candidate_digest"] == json.loads((rd / "frozen" / "r0" / "FREEZE.json").read_text(
            encoding="utf-8"))["candidate_digest"] == sel["candidate_digest"]
    run("approve", "--what", "g4", "--reviewer", "claude-dev", "--decision", "keep", "--date", "2026-10-29")
    rep = run("report")
    doc = json.loads((rd / "result" / "report.json").read_text(encoding="utf-8"))
    assert doc["targets"]["original"]["conclusion"] == "ASSUMPTION_SENSITIVE" and doc["usage_total"]["input_tokens"] > 0
    if doc["targets"]["ies134"] is not None:              # K9: H-ROBUST beside the EH-C1 DEGENERATE conclusion
        hr = doc["targets"]["ies134"]["h_robust"]
        assert hr["verdict_conclusion"] == "DEGENERATE" and hr["conclusion_claim"] == {"claim": "EH-C1",
                                                                                         "rule": "EH-ONE-WAY"}
        assert hr["label"] in ("INCONCLUSIVE", "NEGATIVE", "SUPPORTED", "NO_ADVANTAGE") and hr["states"]
        assert hr["integrated"]["wilson95"] and hr["M2"]["wilson95"] and hr["reason"].startswith("H-ROBUST ")
        assert any(x.startswith("IES134: DEGENERATE (claim EH-C1") for x in doc["statements"])
    assert any("ASSUMPTION_SENSITIVE" in s for s in doc["statements"]) and doc["g4_decision"]["decision"] == "keep"
    assert rep["sha256"] and S.validate(json.loads((rd / "result" / "status.json").read_text()), "status") == []


# ============================================================================================ FIX-B
def _fake_run(root: Path, rid: str = "liu-run-1", paper_id: str = "liu2016_barry") -> Path:
    d = root / rid
    for z in ("work", "pristine", "logs", "contract", "frozen", "eval", "result"):
        (d / z).mkdir(parents=True, exist_ok=True)
    (d / "logs" / "build.json").write_text(json.dumps({"paper_id": paper_id, "run_id": rid}), encoding="utf-8")
    return d


@needs_barry
def test_gold_build_stages_the_registered_start_and_solver_params(tmp_path, capsys, monkeypatch):
    """B3: R1 builds Liu's original cases through the pack's original_case hook (assemble_state plus
    staging_extras), so the registered start S0 and the staged A0 solver parameters reach the candidate."""
    from paperflow.repro.papers.liu2016_barry import trusted as TR
    monkeypatch.setattr(cli, "blind_of", lambda pol: None)      # the non-blind path (Liu 1.2.0 itself is blind)
    root = tmp_path / "runs"
    code, out = _main(["build", "--paper", "liu2016_barry", "--inputs", "gold", "--run-id", "b3", "--root", str(root),
                       "--paper-dir", str(_paper_dir(tmp_path))] + _bench_args(), capsys)
    assert code == 0, out
    draft = json.loads((root / "b3" / "contract" / "ledger_draft.json").read_text(encoding="utf-8"))
    by_key = {e["key"]: e for e in draft["entries"]}
    for name in out["cases"]:
        doc = json.loads((root / "b3" / "work" / "inputs" / "cases" / name).read_text(encoding="utf-8"))
        assert doc["starts"] == {"S0": TR.start_rule(draft)}, name
        params = {p["key"]: p for p in doc["params"]}
        for k in TR.STAGED_A0:
            assert params[k]["ledger_id"] == by_key[k]["ledger_id"] and params[k]["value"] == by_key[k]["value"], k
        assert doc == TR.original_case(name[:-5], led=TR.ledger()), name   # byte-for-byte the hook's case


def test_chained_inputs_register_the_a0_start_and_merge_staging_extras():
    """B3 (chained mode): the pack's A0 start entries are registered in the chained ledger and staging_extras is
    merged into every assembled case with the chained ledger's own ids."""
    from paperflow.repro.inputs import ledger as LG
    pp_path = FX / "inputs" / "liu2016" / "pilotH_r3.paper_params.json"
    if not pp_path.is_file():
        pytest.skip("pilotH r3 fixture (CC BY 4.0) not in this tree")
    TR = pytest.importorskip("paperflow.repro.papers.liu2016_barry.trusted",
                             reason="Liu pack removed (public release layout)")
    pack =cli.pack_of("liu2016_barry")
    b, blockers = cli.chained_inputs("liu2016_barry", json.loads(pp_path.read_text(encoding="utf-8")), pack)
    assert blockers == []
    led = b["ledger"]
    assert LG.check(dict(led, approved=None)) == []
    idx = {e["key"]: e for e in led["entries"]}
    starts = [k for k in TR.STAGED_A0 if k.startswith("solver.initial_")]
    assert set(starts) <= set(b["info"]["a0_registered"])
    for k in starts:
        assert idx[k]["status"] == "assumption" and idx[k]["value"] == TR.ledger_entry(k, TR.ledger())["value"]
    # a chained bundle's assembled case gets the start and the parameters with the chained ledger's ids
    case = TR.original_case("sincal_heat_only", extras=False)
    case["starts"] = {"S0": {"rule": "flat"}}
    had = {p["key"] for p in case["params"]}
    bundle = {"ledger": led, "cases": {"sincal_heat_only": case}}
    assert cli.stage_extras_into("liu2016_barry", bundle) == []
    got = bundle["cases"]["sincal_heat_only"]
    assert got["starts"] == {"S0": TR.start_rule(led)}
    params = {p["key"]: p for p in got["params"]}
    added = [k for k in TR.STAGED_A0 if k not in had]
    assert set(starts) <= set(added) and all(params[k]["ledger_id"] == idx[k]["ledger_id"] for k in added)
    # a ledger without the start entries cannot stage them: a blocker, not a silent flat start
    bare = {"ledger": dict(led, entries=[e for e in led["entries"] if e["key"] not in starts]),
            "cases": {"sincal_heat_only": TR.original_case("sincal_heat_only", extras=False)}}
    bl = cli.stage_extras_into("liu2016_barry", bare)
    assert bl and bl[0]["id"] == "a0_start"


def test_status_notes_are_written(tmp_path):
    from paperflow.repro.runner import task as T
    run = T.RunDir(_fake_run(tmp_path / "root"))
    doc = ST.write_status(run, "evaluate", "passed", message="done", notes=["interpreter build: differs"])
    assert S.validate(doc, "status") == []
    # round-1 FIX-B open issue: status.v1 has a notes field, so the notes no longer ride in the message
    assert doc["notes"] == ["interpreter build: differs"] and doc["message"] == "done"
    assert ST.read_status(run) == doc
    long_notes = [f"note {chr(97 + i % 26)} " + "x" * 700 for i in range(25)]
    many = ST.write_status(run, "evaluate", "passed", notes=long_notes)
    assert len(many["notes"]) == 20 and all(len(n) == 600 for n in many["notes"]) and "message" not in many
    assert S.validate(dict(doc, notes=["n"] * 21), "status") and S.validate(dict(doc, notes=[1]), "status")


@needs_liu_pack
def test_build_check_warns_or_exits_4(tmp_path, capsys, monkeypatch):
    """B1: a parent build that differs from the evaluator child's warns (stderr, status.json, interpreter_check.json)
    for a policy with coordinator components; --require-same-build makes it exit 4."""
    from paperflow.repro.runner import interp as IP
    from paperflow.repro.runner import task as T
    root = tmp_path / "root"
    d = _fake_run(root)
    (d / "frozen" / "r0").mkdir()
    run = T.RunDir(d)
    real = IP.current()
    monkeypatch.setattr(IP, "current", lambda: dict(real, numpy="0.0.1"))
    ns = cli.parser().parse_args(["evaluate", "--run", "liu-run-1", "--root", str(root)])
    notes = cli.build_check(ns, run, "evaluate")
    err = capsys.readouterr().err
    assert len(notes) == 1 and "coordinator" in notes[0] and "WARNING: interpreter build" in err
    chk = json.loads((d / "result" / "interpreter_check.json").read_text(encoding="utf-8"))
    assert chk["same_build"] is False and chk["trusted_kinds"] == ["coordinator"]
    assert f"numpy 0.0.1 != {chk['child']['numpy']}" in chk["differences"]
    from paperflow.repro import report as RP
    rep = RP.build_report(run)
    assert rep["interpreters"]["evaluation"]["same_build"] is False
    assert any(x.startswith("interpreter builds:") for x in rep["statements"])
    code = cli.main(["evaluate", "--run", "liu-run-1", "--root", str(root), "--require-same-build"])
    assert code == cli.EXIT_ENV
    st = ST.read_status(run)
    assert st["state"] == "blocked" and st["blockers"][0]["kind"] == "environment"
    assert not (d / "eval" / "r0").exists()                       # nothing evaluated
    # the same build: no warning
    monkeypatch.setattr(IP, "current", lambda: IP.describe(IP.evaluator_child()))
    assert cli.build_check(ns, run, "evaluate") == [] and "WARNING" not in capsys.readouterr().err


def test_clean_removes_a_frozen_run_and_refuses_everything_else(tmp_path, capsys):
    """B4: clean makes a run directory writable and removes it; anything outside the root, inside the repository,
    a symbolic link, the root itself or a directory that is not a run is refused and left untouched."""
    import stat as _stat
    root = tmp_path / "root"
    d = _fake_run(root, "toy-run-9")
    fz = d / "frozen" / "r0" / "methods" / "toy2026"
    fz.mkdir(parents=True)
    (fz / "m.py").write_text("x = 1\n", encoding="utf-8")
    (d / "frozen" / "r0" / "SHA256SUMS").write_text("abc  methods/toy2026/m.py\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    linked = False
    try:
        os.symlink(outside, d / "work" / "link.txt")
        linked = True
    except (OSError, NotImplementedError):
        pass
    for f in (fz / "m.py", d / "frozen" / "r0" / "SHA256SUMS"):
        os.chmod(f, _stat.S_IRUSR)
    for dd in (fz, fz.parent, d / "frozen" / "r0"):
        os.chmod(dd, _stat.S_IRUSR | _stat.S_IXUSR)
    # refusals first (each leaves its target in place)
    elsewhere = _fake_run(tmp_path / "elsewhere", "toy-run-9")
    notarun = root / "notarun"
    (notarun / "data").mkdir(parents=True)
    fixture_dir = HERE / "fixtures" / "runner"
    cases = [(["clean", "--run", str(elsewhere), "--root", str(root)], cli.EXIT_INTEGRITY, elsewhere),
             (["clean", "--run", "../elsewhere/toy-run-9", "--root", str(root)], cli.EXIT_INTEGRITY, elsewhere),
             (["clean", "--run", str(root), "--root", str(root)], cli.EXIT_INTEGRITY, root),
             (["clean", "--run", "notarun", "--root", str(root)], cli.EXIT_INTEGRITY, notarun),
             (["clean", "--run", str(fixture_dir), "--root", str(root)], cli.EXIT_INTEGRITY, fixture_dir),
             (["clean", "--run", "runner", "--root", str(fixture_dir.parent)], cli.EXIT_INTEGRITY, fixture_dir),
             (["clean", "--run", "no-such-run", "--root", str(root)], cli.EXIT_USAGE, None),
             (["clean", "--root", str(root)], cli.EXIT_USAGE, None)]
    if linked:
        os.symlink(elsewhere, root / "toy-run-link")
        cases.append((["clean", "--run", "toy-run-link", "--root", str(root)], cli.EXIT_INTEGRITY, elsewhere))
    for argv, want, keep in cases:
        code, out = _main(argv, capsys)
        assert code == want, (argv, out)
        assert keep is None or keep.is_dir(), argv
    assert sorted(p.name for p in fixture_dir.iterdir()) == sorted(["bundle_pack_ref12.txt", "card_review.json",
                                                                     "feedback_r1.json", "needs.json"])
    # the run itself: read-only frozen files and directories are made writable and removed; links are not followed
    code, out = _main(["clean", "--run", "toy-run-9", "--root", str(root)], capsys)
    assert code == 0, out
    assert not d.exists() and out["removed"] == str(d.resolve()) and out["made_writable"] >= 5
    assert outside.read_text(encoding="utf-8") == "keep" and elsewhere.is_dir() and notarun.is_dir()


def test_compare_command_calls_eval_compare(tmp_path, capsys, monkeypatch):
    """B5: `compare A B` hands both paths to paperflow.repro.eval.compare.main and returns its exit code."""
    import importlib.util
    assert cli.main(["compare", "only-one"]) == cli.EXIT_USAGE
    assert cli.main(["status", "stray-positional"]) == cli.EXIT_USAGE
    capsys.readouterr()
    if importlib.util.find_spec("paperflow.repro.eval.compare") is None:
        pytest.skip("paperflow.repro.eval.compare (FIX-C, interface I6) is not in this tree yet")
    from paperflow.repro.eval import compare as EC
    seen = []

    def fake_main(argv):
        seen.append(list(argv))
        return 1
    monkeypatch.setattr(EC, "main", fake_main)
    a, b = tmp_path / "a" / "verdict.json", tmp_path / "b" / "verdict.json"
    assert cli.main(["compare", str(a), str(b)]) == 1 and seen == [[str(a), str(b)]]
    monkeypatch.setattr(EC, "main", lambda argv: 0)
    assert cli.main(["compare", str(a), str(b)]) == 0
    r = subprocess.run([sys.executable, "-B", "-m", "paperflow.repro", "compare", str(a)], cwd=str(REPO),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == cli.EXIT_USAGE


def test_trusted_only_rejudge_writes_a_directory_side_for_compare(tmp_path):
    """Round-1 open item (FIX-C): `evaluate --trusted-only` also writes eval/r<k>/rejudge/{verdict.json,
    checks.jsonl}, so `compare eval/r<k> eval/r<k>/rejudge` matches the F2 replay deviations of checks.jsonl.  From the
    verdicts alone two F2 ratios <= 1 only warn; with the directory side a deviation beyond T1-NUM fails."""
    import types
    from paperflow.repro.eval import compare as EC
    from paperflow.repro.eval import verdict as VD

    def f2(value, dev):
        return {"id": "F2", "tier": "F", "state": "islanded_coupled_power_flow", "entry": "dec.island.tight",
                "binding": True, "status": "PASS", "value": value, "threshold": 1.0, "label": None,
                "evidence": None, "detail": {"max_deviation": dev, "abs_floor": 1e-12}}

    def verdict(chk):
        return {"schema": "ai4r-s9-verdict/1", "paper_id": "liu2016_barry", "run_id": "r", "round": 0,
                "target": "original", "candidate_digest": "a" * 64, "exec_status": "COMPLETED",
                "validation_status": "PASS", "conclusion": "SUPPORTED", "qualifier": None, "reasons": [],
                "claims": [], "published": [], "checks": [{k: v for k, v in chk.items() if k != "detail"}]}

    ev = tmp_path / "eval" / "r0"
    ev.mkdir(parents=True)
    stored = f2(0.0, 1e-14)
    (ev / "verdict.json").write_bytes(json.dumps(verdict(stored)).encode())
    VD.write_checks(ev / "checks.jsonl", [stored])
    for dev, consistent in ((2e-13, True), (5e-9, False)):
        again = f2(0.3, dev)
        res = types.SimpleNamespace(verdict_bytes=json.dumps(verdict(again)).encode(), checks=[again])
        rj = cli.write_rejudge_dir(ev, res)
        assert rj == ev / "rejudge" and (rj / "verdict.json").read_bytes() == res.verdict_bytes
        assert [json.loads(ln) for ln in (rj / "checks.jsonl").read_text(encoding="utf-8").splitlines()] == [again]
        rep = EC.compare_verdicts(ev, rj)
        assert rep["consistent"] is consistent, rep
        assert any("max deviation" in m for m in rep["warnings" if consistent else "failures"]), rep
        assert rep["compared"]["states"] == 0                       # the re-judge directory holds no jobs/
        assert EC.compare_verdicts(ev, ev / "rejudge" / "verdict.json")["consistent"]   # ratios alone: a warning


# ============================================================================================ REPAIR-B (S9 harden)
def _verdict(m_status, label=None, entry="int.island.tight", f1="PASS"):
    checks = [{"id": "F1", "tier": "F", "binding": True, "status": f1, "entry": entry, "label": None}]
    for mid in ("M1", "M2", "M3"):
        checks.append({"id": mid, "tier": "M", "binding": True, "status": m_status, "label": label,
                       "entry": None if label == "NO_SEEDS" else entry})
    return {"validation_status": "PASS", "exec_status": "COMPLETED", "conclusion": "SUPPORTED",
            "candidate_digest": "d" * 64, "checks": checks}


@needs_liu_pack
def test_select_needs_every_binding_m_check_to_pass(tmp_path):
    """MATH-3: a round whose hidden checks are all NA (NO_SEEDS) is not selected although its validation is PASS;
    each binding plan item needs a binding PASS, and selected.json says why earlier rounds were rejected."""
    root = tmp_path / "root"
    d = _fake_run(root)
    for k in (0, 1):
        (d / "frozen" / f"r{k}").mkdir()
        (d / "eval" / f"r{k}").mkdir()
    (d / "eval" / "r0" / "verdict.json").write_text(json.dumps(_verdict("NA", "NO_SEEDS")), encoding="utf-8")
    ns = cli.parser().parse_args(["select", "--run", "liu-run-1", "--root", str(root)])
    doc = cli.cmd_select(ns)
    assert doc["selected"] is None and any("NO_SEEDS" in p for p in doc["rejected"]["r0"])
    assert ST.read_status(d)["state"] == "failed"
    (d / "eval" / "r1" / "verdict.json").write_text(json.dumps(_verdict("PASS")), encoding="utf-8")
    doc = cli.cmd_select(ns)
    assert doc["selected"] == 1 and "r0" in doc["rejected"]
    plan = cli.metamorphic_plan(cli.policy_of("liu2016_barry")[0])
    assert [i["id"] for i in plan] == ["M1", "M2", "M3"]
    assert cli._passes_selection(_verdict("PASS"), plan)
    v = _verdict("PASS")
    v["checks"] = [c for c in v["checks"] if c["id"] != "M3"]
    assert cli.selection_problems(v, plan) == ["M3: no binding PASS"]
    assert not cli._passes_selection(_verdict("NA", "START_NOT_INJECTABLE"), plan)
    assert not cli._passes_selection(_verdict("FAIL", "NOT_GENERAL"), plan)
    assert any(p.startswith("F1 FAIL") for p in cli.selection_problems(_verdict("PASS", f1="FAIL"), plan))


@needs_liu_pack
def test_evaluate_refuses_without_the_registered_seeds(tmp_path, capsys, monkeypatch):
    """MATH-3: with policy.metamorphic.plan registered, evaluate exits 4 (environment) when $AI4R_S9_SEALED holds
    no seeds.json or seeds whose sha256 is not seed_sha256; nothing is evaluated."""
    root = tmp_path / "root"
    d = _fake_run(root)
    (d / "frozen" / "r0").mkdir()
    monkeypatch.delenv("AI4R_S9_SEALED", raising=False)
    code, out = _main(["evaluate", "--run", "liu-run-1", "--root", str(root)], capsys)
    assert code == cli.EXIT_ENV and "no metamorphic seeds" in out["error"], out
    st = ST.read_status(d)
    assert st["state"] == "blocked" and st["blockers"][0]["id"] == "metamorphic_seeds"
    assert st["blockers"][0]["kind"] == "environment" and not (d / "eval" / "r0").exists()
    sealed = tmp_path / "sealed"
    (sealed / "liu2016_barry").mkdir(parents=True)
    dummy = b'{"M1":1,"M2":2,"M3":3}'
    (sealed / "liu2016_barry" / "seeds.json").write_bytes(dummy)
    monkeypatch.setenv("AI4R_S9_SEALED", str(sealed))
    code, out = _main(["evaluate", "--run", "liu-run-1", "--root", str(root)], capsys)
    assert code == cli.EXIT_ENV and "do not match" in out["error"] and not (d / "eval" / "r0").exists()
    (d / "result" / "selected.json").write_text(json.dumps({"selected": 0}), encoding="utf-8")
    (d / "result" / "verdict.json").write_text(json.dumps(_verdict("PASS")), encoding="utf-8")
    for cmd in ("reveal", "transfer"):                    # the same refusal guards the other evaluations
        code, out = _main([cmd, "--run", "liu-run-1", "--root", str(root)], capsys)
        assert code == cli.EXIT_ENV and "do not match" in out["error"], (cmd, out)
    from paperflow.repro.runner import task as T
    pol = dict(cli.policy_of("liu2016_barry")[0])
    pol["metamorphic"] = dict(pol["metamorphic"], seed_sha256=hashlib.sha256(dummy).hexdigest())
    assert cli.require_seeds(T.RunDir(d), pol, "evaluate") == dummy
    assert cli.require_seeds(T.RunDir(d), dict(pol, metamorphic={}), "evaluate") == dummy   # no plan: no refusal


def test_eval_inputs_refuse_a_freeze_record_that_names_another_tree(tmp_path):
    """P4: the verdict's candidate_digest is FREEZE.json's (= sha256(SHA256SUMS)); before any evaluation input is
    assembled, the CLI refuses (exit 3) a frozen round whose FREEZE.json names another digest or is missing.  An intact
    round passes these checks (the toy paper then stops at 'no registered pack', exit 2)."""
    from paperflow.repro.runner import freeze as FZ
    from paperflow.repro.runner import task as T
    d = _fake_run(tmp_path / "root", "toy-run-4", paper_id="toy2026")
    run = T.RunDir(d)
    (run.methods / "toypf").mkdir(parents=True)
    (run.methods / "method.yaml").write_text("schema: ai4r-method/1\npaper_id: toy2026\n", encoding="utf-8")
    (run.methods / "toypf" / "__init__.py").write_text("", encoding="utf-8")
    rec = FZ.freeze(run)
    with pytest.raises(cli.CLIError) as ei:
        cli.eval_inputs(run, target="original", round_k=0)
    assert ei.value.code == cli.EXIT_USAGE and "no registered pack" in str(ei.value)
    p = run.frozen / "r0" / "FREEZE.json"
    p.chmod(0o644)
    p.write_bytes((json.dumps(dict(rec, candidate_digest="0" * 64), indent=1) + "\n").encode("utf-8"))
    with pytest.raises(cli.CLIError) as ei:
        cli.eval_inputs(run, target="original", round_k=0)
    assert ei.value.code == cli.EXIT_INTEGRITY and "is not sha256(SHA256SUMS)" in str(ei.value)
    p.unlink()
    with pytest.raises(cli.CLIError) as ei:
        cli.eval_inputs(run, target="original", round_k=0)
    assert ei.value.code == cli.EXIT_INTEGRITY and "FREEZE.json" in str(ei.value)


@needs_barry
def test_feedback_scrubs_root_components_and_each_seed(tmp_path, monkeypatch):
    """CONF-4: the CLI hands the evaluator's root values and every seed value to the feedback scrub, so a leaf equal
    to an x_star component or to one seed integer becomes null (before: root_values=[] and the whole seeds file)."""
    from types import SimpleNamespace
    from paperflow.repro.eval import feedback as FB
    from paperflow.repro.eval import rules as RU
    from paperflow.repro.runner import task as T
    run = T.RunDir(_fake_run(tmp_path / "root"))
    seeds = b'{"M1":111111111,"M2":222222222,"M3":333333333}'
    root = 0.803617258016128
    st = "islanded_coupled_power_flow"
    checks = [RU.check("AGREE", "AGREE", "FAIL", entry="int.island.tight", state=st, value=root, threshold=1.0,
                       label="DISAGREES"),
              RU.check("T.electric_MVA", "T", "FAIL", entry="int.island.tight", state=st, value=222222222.0,
                       threshold=1e-8, label="RESIDUAL"),
              RU.check("X1", "X", "PASS", entry="int.island.tight", state=st, value=0, threshold=0)]
    pol = cli.policy_of("liu2016_barry")[0]
    staged = {}
    monkeypatch.setattr(cli.T, "stage_feedback", lambda run_, k, doc, **kw: staged.update(k=k, doc=doc, kw=kw))
    bench = [tmp_path / "bench"]
    out = cli._feedback(run, checks, 0, SimpleNamespace(seeds=seeds), pol, root_values=[root, 1.0], bench=bench)
    assert out == "work/feedback/r1.json" and staged["k"] == 1 and staged["kw"] == {"bench_dirs": bench}
    vals = {lf["id"]: lf.get("value") for lf in staged["doc"]["leaves"]}
    assert vals["AGREE"] is None and vals["T.electric_MVA"] is None and vals["X1"] == 0
    text = json.dumps(staged["doc"])
    for tok in ("111111111", "222222222", "333333333", repr(root)):
        assert tok not in text, tok
    old = FB.build_feedback(checks, round=1, secrets=FB.Secrets(root_values=[], seeds=[seeds]))
    assert {lf["id"]: lf.get("value") for lf in old["leaves"]}["AGREE"] == root      # the gap this closes
    spell, vals2 = cli.seed_secrets(seeds)
    assert seeds in spell and b"222222222" in spell and b"d3ed78e" in spell and 222222222.0 in vals2


def test_child_hide_covers_the_sealed_store_and_every_run(tmp_path, monkeypatch):
    """CONF-6: evaluation children get hide = the sealed store, the sandbox root (other runs), the repository and the
    literature pack; on macOS the sandbox-exec profile then denies the sealed store even outside $HOME."""
    from paperflow.repro.eval import execute as EX
    from paperflow.repro.eval import isolate as ISO
    from paperflow.repro.runner import task as T
    sealed = tmp_path / "sealed_store"
    (sealed / "liu2016_barry").mkdir(parents=True)
    seeds_file = sealed / "liu2016_barry" / "seeds.json"
    seeds_file.write_bytes(b'{"M1": 7}')
    monkeypatch.setenv("AI4R_S9_SEALED", str(sealed))
    root = tmp_path / "root"
    run = T.RunDir(_fake_run(root))
    hide = cli.child_hide(run)
    assert {str(sealed), str(root), str(REPO)} <= set(hide)
    prof = ISO.sbpl_profile(ISO.Confinement(ro=[], rw=[], hide=hide))
    # every read-deny rule (round 2, eval/isolate.split_hide: hidden paths holding no job tree are denied after the
    # re-allows, the others before them)
    deny = " ".join(ln for ln in prof.splitlines() if ln.startswith("(deny file-read*"))
    assert ISO._sbpl_str(os.path.realpath(sealed)) in deny and ISO._sbpl_str(os.path.realpath(root)) in deny
    seen = {}

    class FakeChild:
        def __init__(self, *a, **k):
            seen.update(k)
    monkeypatch.setattr(EX, "ChildExecutor", FakeChild)
    monkeypatch.setattr(ISO, "detect", lambda mode: "iso")
    monkeypatch.setattr(cli, "_trusted_root", lambda ev: ev)
    ev = run.eval / "r0"
    ev.mkdir()
    cli._executor(ev, ev / "kit", cli.parser().parse_args(["evaluate"]), run=run)
    assert seen["hide"] == hide
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists():
        # neither the home directory nor the temp directories may be what denies it: only `hide`
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        monkeypatch.setattr(ISO, "MAC_DENY_READ", ())
        monkeypatch.setenv("HOME", str(fake_home))
        interp = ISO.interpreter(sys.executable)
        code = f"print(open({str(seeds_file)!r}).read())"

        def child(h):
            p = ISO.sbpl_profile(ISO.Confinement(ro=interp["roots"], rw=[], hide=h,
                                                 executables=ISO.interpreter_executables(sys.executable, interp)))
            return subprocess.run(["/usr/bin/sandbox-exec", "-p", p, sys.executable, "-I", "-c", code],
                                  capture_output=True, text=True, timeout=60)
        ok = child([])
        assert ok.returncode == 0, ok.stderr
        # denied by the read rule, not stopped earlier (CI-1: a launcher refused by process-exec also exits non-zero)
        denied = child(hide)
        assert denied.returncode != 0 and "PermissionError" in denied.stderr, denied.stderr


@pytest.mark.skipif(os.name != "posix", reason="symbolic links")
@needs_liu_pack
def test_approve_refuses_a_linked_method_card(tmp_path, capsys):
    """CONF-1: a method card that is a symbolic link (e.g. to a harness-only file) is never read and staged."""
    root = tmp_path / "root"
    d = _fake_run(root)
    (d / "work" / "out").mkdir(parents=True)
    target = tmp_path / "harness_only.json"
    target.write_text(json.dumps({"x": 1}), encoding="utf-8")
    os.symlink(target, d / "work" / "out" / "method_card.json")
    code, out = _main(["approve", "--what", "card", "--reviewer", "r", "--run", "liu-run-1", "--root", str(root)],
                      capsys)
    assert code == cli.EXIT_INTEGRITY and "symbolic link" in out["error"]
    assert not (d / "work" / "inputs" / "method_card.approved.json").exists()


def test_export_status_lists_a_package_without_a_path(tmp_path, monkeypatch, capsys):
    """A package that was not written (an IES134 target that is NOT_EVALUATED: path None) is named in status.json's
    message instead of breaking the status document."""
    from paperflow.repro.export import export as X
    root = tmp_path / "root"
    d = _fake_run(root)
    recs = [{"name": "main", "valid": True, "path": "result/packages/main", "package_sha256": "a" * 64},
            {"name": "ies134_abc1_integrated", "valid": False, "path": None, "package_sha256": None}]
    monkeypatch.setattr(X, "export_run", lambda run, out, overwrite=False: recs)
    code, out = _main(["export", "--run", "liu-run-1", "--root", str(root)], capsys)
    assert code == 0, out
    st = ST.read_status(d)
    assert st["state"] == "failed" and "not written: ies134_abc1_integrated" in st["message"]
    assert set(st["artifacts"]) == {"main"} and S.validate(st, "status") == []


@needs_liu_pack
def test_report_shows_h_robust_beside_the_ies134_conclusion(tmp_path):
    """K9: report.json's IES134 target carries the H-ROBUST label and reason line, the Wilson 95% intervals of both
    methods and the per-state table (state, deciding run, integrated converged / T, M2 converged or
    REFERENCE_UNAVAILABLE, counted; a not-evaluated state and the sweep runs uncounted) next to the EH-C1 DEGENERATE
    conclusion, which it does not change; the detail comes from eval/ies134/checks.jsonl."""
    from paperflow.repro import report as RP
    from paperflow.repro.eval import claims as CL
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval import verdict as VD
    from paperflow.repro.runner import task as T
    d = _fake_run(tmp_path / "root")
    run = T.RunDir(d)
    lc, uc = CL.wilson(1, 2)
    lb, ub = CL.wilson(1, 2)
    runs = [{"entry": "ies.abc1.tight[x0_scale=1]", "state": "ies134_abc1", "start": 1.0, "m2": "converged",
             "m2_detail": None, "converged": True, "iterations": 6, "stop_reason": "tol", "T": "PASS", "AGREE": "PASS",
             "AGREE_label": None, "other_failures": [], "outcome": "success"},
            {"entry": "ies.hf.201902061645", "state": "ies134_hf_201902061645", "start": None, "m2": "failed",
             "m2_detail": "ReferenceNotConverged: tight M2 solve did not converge", "converged": False,
             "iterations": 50, "stop_reason": "max_iter", "T": "NA", "AGREE": "NA",
             "AGREE_label": "REFERENCE_UNAVAILABLE", "other_failures": [], "outcome": "failure"}]
    rec = {"unit": "state", "n": 2, "integrated": {"failures": 1, "wilson95": [lc, uc]},
           "M2": {"failures": 1, "wilson95": [lb, ub]}, "silent": False, "not_evaluated": ["ies.hf.201903272015"],
           "not_evaluated_reasons": {"ies.hf.201903272015": "the deciding run did not run"}, "label": "INCONCLUSIVE",
           "runs": runs, "sweep_runs": [dict(runs[0], entry="ies.abc1.tight[x0_scale=2]", start=2.0, counted=False)]}
    chk = E.failure_rate_check(rec)
    reason = E.failure_rate_reason(rec)
    verdict = {"exec_status": "COMPLETED", "validation_status": "PASS", "conclusion": "DEGENERATE",
               "reasons": ["policy rule: DEGENERATE (first registered label of DEGENERATE, INCONCLUSIVE)", reason],
               "checks": [{k: chk.get(k) for k in ("id", "tier", "state", "entry", "binding", "status", "value",
                                                   "threshold", "label", "evidence")}], "claims": [], "published": []}
    (d / "result" / "ies134").mkdir(parents=True)
    (d / "result" / "ies134" / "verdict.json").write_text(json.dumps(verdict), encoding="utf-8")
    rep = RP.build_report(run)
    hr = rep["targets"]["ies134"]["h_robust"]
    assert hr["label"] == "INCONCLUSIVE" and hr["reason"] == reason and hr["states"] is None   # no checks.jsonl yet
    assert hr["verdict_conclusion"] == "DEGENERATE" and hr["conclusion_claim"] == {"claim": "EH-C1", "rule": "EH-ONE-WAY"}
    (d / "eval" / "ies134").mkdir(parents=True)
    VD.write_checks(d / "eval" / "ies134" / "checks.jsonl", [chk])
    rep = RP.build_report(run)
    tgt = rep["targets"]["ies134"]
    hr = tgt["h_robust"]
    assert tgt["conclusion"] == "DEGENERATE" and tgt["validation_status"] == "PASS"     # unchanged by H-ROBUST
    assert hr["integrated"] == {"failures": 1, "n": 2, "wilson95": [lc, uc]} and hr["M2"]["wilson95"] == [lb, ub]
    st = {r["state"]: r for r in hr["states"]}
    assert st["ies134_abc1"]["deciding_run"] == "ies.abc1.tight[x0_scale=1]" and st["ies134_abc1"]["counted"]
    assert st["ies134_abc1"]["integrated"]["converged"] is True and st["ies134_abc1"]["integrated"]["T"] == "PASS"
    assert st["ies134_abc1"]["M2"] == "converged"
    assert st["ies134_hf_201902061645"]["M2"] == "REFERENCE_UNAVAILABLE" and st["ies134_hf_201902061645"]["counted"]
    assert st["ies134_hf_201902061645"]["integrated"]["converged"] is False
    assert st["ies.hf.201903272015"]["counted"] is False and "did not run" in st["ies.hf.201903272015"]["M2_detail"]
    assert [r["counted"] for r in hr["sweep_runs"]] == [False] and hr["sweep_runs"][0]["start"] == 2.0
    line = next(x for x in rep["statements"] if x.startswith("IES134:"))
    assert line.startswith("IES134: DEGENERATE (claim EH-C1, rule EH-ONE-WAY)") and "H-ROBUST INCONCLUSIVE" in line
    assert "[0." in line and "Wilson 95%" in line



def test_report_states_the_validation_status_of_an_ies134_verdict_without_conclusion(tmp_path):
    """S9 harden round 7 (FP-7): an IES134 verdict with no conclusion (an honest NOT_EVALUATED, V09: 'no evaluable
    state') keeps its H-ROBUST section, and its statement names the validation status and first reason instead of
    'IES134: None by the policy's mechanical rule'; a DEGENERATE verdict keeps the round-6 statement."""
    from paperflow.repro import report as RP
    from paperflow.repro.runner import task as T
    d = _fake_run(tmp_path / "root")
    run = T.RunDir(d)
    reason = "H-ROBUST INCONCLUSIVE: failures integrated 1/1 [0.2065, 1] vs M2 0/1 [0, 0.7935] (Wilson 95%)"
    chk = {"id": "F5:IES134.H-ROBUST", "tier": "F5", "state": None, "entry": None, "binding": False,
           "status": "REPORT", "value": "INCONCLUSIVE", "threshold": None, "label": "INCONCLUSIVE", "evidence": []}
    verdict = {"exec_status": "COMPLETED", "validation_status": "NOT_EVALUATED", "conclusion": None,
               "reasons": ["no evaluable state", reason], "checks": [chk], "claims": [], "published": []}
    (d / "result" / "ies134").mkdir(parents=True)
    (d / "result" / "ies134" / "verdict.json").write_text(json.dumps(verdict), encoding="utf-8")
    rep = RP.build_report(run)
    hr = rep["targets"]["ies134"]["h_robust"]
    assert hr["verdict_conclusion"] is None and hr["label"] == "INCONCLUSIVE" and hr["conclusion_claim"] == {}
    line = next(x for x in rep["statements"] if x.startswith("IES134:"))
    assert line.startswith("IES134: NOT_EVALUATED (no evaluable state), no IES134 conclusion"), line
    assert "None" not in line and reason in line and "mechanical rule" not in line
    h = dict(hr, verdict_conclusion="DEGENERATE", conclusion_claim={"claim": "EH-C1", "rule": "EH-ONE-WAY"})
    assert RP.h_robust_statement(h).startswith("IES134: DEGENERATE (claim EH-C1, rule EH-ONE-WAY) by the policy's")


# ============================================================================================ card review rounds (R3)
TOY = FX / "schema"
TOY_SECRET = 977.8123                     # a printed result of the toy paper in these tests (class 'seen', sealed)
CARD_NOTES = ("cnrm is the method the paper compares against (role baseline). SINCAL is a commercial program the "
              "paper only validates against: name it in notes, it is not a component.\n")


def _toy_cli_run(tmp_path, monkeypatch, sealed_extra=None):
    """A toy2026 run built by the runner (the schema fixtures' paper, policy and cases) and driven through the CLI:
    cli.policy_of / cli.sealed_of give the toy policy and the toy printed results plus TOY_SECRET."""
    from paperflow.repro.runner import task as T
    bench = tmp_path / "bench" / "fakebench_x1"
    bench.mkdir(parents=True)
    (bench / "case_fake01.json").write_text(json.dumps({"case_id": "fake_case_007", "format": "fake-bench-case-v1",
                                                        "gate_ids": ["FAKE-GATE-01"]}), encoding="utf-8")
    src = tmp_path / "paper_src"
    src.mkdir()
    for stem in ("full", "pages"):
        (src / f"{stem}.md").write_bytes((TOY / "paper" / f"{stem}.txt").read_bytes())
    pol = json.loads((TOY / "policy.good.json").read_text(encoding="utf-8"))
    sealed = T.sealed_entries(json.loads((TOY / "reported.json").read_text(encoding="utf-8")), pol)
    sealed.append({"value": TOY_SECRET, "class": "seen", "key": "result[toy_state].slack.p"})
    box = {"sealed": sealed + list(sealed_extra or [])}
    rec = T.build_run("toy2026", paper=src, params=json.loads((TOY / "params.canonical.json").read_text("utf-8")),
                      cases={"case.good": json.loads((TOY / "case.good.json").read_text(encoding="utf-8"))},
                      root=tmp_path / "root", run_id="toy-cli", policy=pol, sealed=box["sealed"],
                      problems_dir=TOY / "kit" / "toy_problems", bench_dirs=[bench])
    monkeypatch.setattr(cli, "policy_of", lambda pid: (pol, json.dumps(pol).encode("utf-8")))
    monkeypatch.setattr(cli, "sealed_of", lambda pid, p: list(box["sealed"]))
    return Path(rec["run_dir"]), bench, box


def _bad_toy_card() -> dict:
    """The good toy card with the misreadings of the first Liu card: the compared method as proposed, a validation
    program as an extra component, and a printed result in a rule constant and in a quote."""
    import copy
    card = json.loads((TOY / "method_card.good.json").read_text(encoding="utf-8"))
    bad = copy.deepcopy(card)
    bad["components"][1]["role"] = "proposed"
    extra = copy.deepcopy(card["components"][1])
    extra["id"] = "sincal"
    extra["anchors"] = [dict(extra["anchors"][0], quote=f"the slack power is {TOY_SECRET} MW")]
    bad["components"].append(extra)
    bad["components"][0]["rule_params"]["lhs_Y"]["value"] = TOY_SECRET
    return bad


def _card_script(tmp_path, name, card) -> str:
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps([{"write": "out/method_card.json", "text": json.dumps(card, indent=1) + "\n"},
                             {"usage": {"input_tokens": 100, "output_tokens": 20}}]), encoding="utf-8")
    return str(p)


# the agent of card repair round 1 (mock): it reads the feedback and the rendered task, checks that they carry the
# findings and the notes but no printed value, and only then writes the corrected card (prepared in scratch/)
REPAIR_CHECK = (
    "import json, shutil, sys\n"
    "raw = open('feedback/card_r1.json', encoding='utf-8').read()\n"
    "d = json.loads(raw)\n"
    "codes = {f['code'] for f in d['findings']}\n"
    "msgs = ' '.join(f['message'] for f in d['findings'])\n"
    "task = open('tasks/card_r1.txt', encoding='utf-8').read()\n"
    "ok = d['schema'] == 'ai4r-s9-card-feedback/1' and d['round'] == 1\n"
    "ok = ok and {'POLICY_MISMATCH', 'REPORTED_VALUE', 'QUOTE_NOT_FOUND'} <= codes\n"
    "ok = ok and \"card component 'sincal' is not registered\" in msgs and \"card 'proposed' != policy 'baseline'\" in msgs\n"
    "ok = ok and 'commercial program the paper only validates against' in d['notes']\n"
    "ok = ok and '977.81' not in raw and 'feedback/card_r1.json' in task and 'tasks/card.txt' in task\n"
    "if not ok:\n"
    "    sys.exit(3)\n"
    "shutil.copyfile('scratch/next_card.json', 'out/method_card.json')\n")


def test_card_rejection_feedback_repair_round_and_approval(tmp_path, monkeypatch, capsys):
    """s9_design R3: a card that fails the policy check is rejected with notes; the rejection is recorded in contract/,
    the scrubbed findings and the notes are staged as work/feedback/card_r1.json; card repair round 1 renders the
    card repair task and its agent reads the feedback (the mock checks it); the corrected card is approved byte-exact.
    The gate refuses round 1 before the rejection and after the approval; the approval path is unchanged."""
    run_dir, bench, _ = _toy_cli_run(tmp_path, monkeypatch)
    base = ["--run", str(run_dir), "--bench-dir", str(bench)]
    good_text = (TOY / "method_card.good.json").read_text(encoding="utf-8")
    code, out = _main(["session", "--stage", "card", "--backend", "mock", "--model", "mock", "--timeout", "60",
                       "--mock-script", _card_script(tmp_path, "card0", _bad_toy_card())] + base, capsys)
    assert code == 0 and out["artifact_ok"] is False, out
    # the approval path as before: the findings block it; an unknown decision is a usage error
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev"] + base, capsys)
    assert code == cli.EXIT_INTEGRITY and "POLICY_MISMATCH" in out["error"]
    assert _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "keep"] + base, capsys)[0] == 2
    # gate: no card repair round without the reviewer's rejection
    code, out = _main(["session", "--stage", "card", "--round", "1", "--backend", "mock"] + base, capsys)
    st = ST.read_status(run_dir)
    assert code == cli.EXIT_INTEGRITY and st["state"] == "blocked"
    assert {"card_rejection", "card_feedback"} <= {b["id"] for b in st["blockers"]}
    assert not (run_dir / "work" / "tasks" / "card_r1.txt").exists()
    # the rejection needs notes
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject"] + base, capsys)
    assert code == cli.EXIT_USAGE and "--notes" in out["error"]
    notes = tmp_path / "notes.txt"
    notes.write_bytes(CARD_NOTES.replace("\n", "\r\n").encode("utf-8"))
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject", "--notes",
                       str(notes), "--date", "2026-10-30"] + base, capsys)
    assert code == 0, out
    bad_sha = hashlib.sha256((run_dir / "work" / "out" / "method_card.json").read_bytes()).hexdigest()
    assert out["round"] == 1 and out["sha256"] == bad_sha and out["scrubbed"] >= 3
    assert set(out["error_codes"]) == {"POLICY_MISMATCH", "REPORTED_VALUE", "QUOTE_NOT_FOUND"}
    assert out["n_findings"] == len(out["findings"]) and "977.81" not in json.dumps(out)   # the reviewer sees them
    fb_w, fb_p = (run_dir / "work" / "feedback" / "card_r1.json"), (run_dir / "pristine" / "feedback" / "card_r1.json")
    assert fb_w.read_bytes() == fb_p.read_bytes()
    raw = fb_w.read_text(encoding="utf-8")
    fb = json.loads(raw)
    assert "977.81" not in raw and fb["notes"] == CARD_NOTES and fb["card_sha256"] == bad_sha
    assert {(f["code"], f["path"]) for f in fb["findings"]} >= {("POLICY_MISMATCH", "$.components.cnrm.role"),
                                                                 ("POLICY_MISMATCH", "$.components"),
                                                                 ("POLICY_MISMATCH",
                                                                  "$.components.tocnr1.rule_params.lhs_Y")}
    assert "card [printed value removed] != policy 4" in raw and "slack power is [printed value removed]" in raw
    rej = json.loads((run_dir / "contract" / "card_review_r1.json").read_text(encoding="utf-8"))
    assert (rej["schema"], rej["decision"], rej["round"], rej["reviewer"], rej["date"], rej["sha256"]) == \
        ("ai4r-s9-card-rejection/1", "reject", 1, "rev", "2026-10-30", bad_sha)
    assert rej["notes"] == CARD_NOTES and rej["findings"] == fb["findings"] == out["findings"]
    assert "977.81" not in json.dumps(rej)
    assert rej["feedback"]["sha256"] == hashlib.sha256(fb_w.read_bytes()).hexdigest()
    assert rej["cardcheck"] == {"ok": False, "error_codes": sorted(out["error_codes"])}
    st = ST.read_status(run_dir)
    assert st["state"] == "blocked" and st["blockers"][0]["kind"] == "card_review" and S.validate(st, "status") == []
    assert "session --stage card --round 1" in st["blockers"][0]["command"]
    assert not (run_dir / "work" / "inputs" / "method_card.approved.json").exists()
    # card repair round 1: the mock agent checks the feedback and the task, then writes the corrected card
    script = tmp_path / "card1.json"
    script.write_text(json.dumps([{"write": "scratch/next_card.json", "text": good_text},
                                  {"run": [sys.executable, "-I", "-B", "-c", REPAIR_CHECK]},
                                  {"usage": {"input_tokens": 80, "output_tokens": 15}}]), encoding="utf-8")
    code, out = _main(["session", "--stage", "card", "--round", "1", "--backend", "mock", "--model", "mock",
                       "--timeout", "60", "--mock-script", str(script)] + base, capsys)
    assert code == 0 and out["label"] == "card_r1" and out["ok"] and out["artifact_ok"], out
    rec = json.loads((run_dir / "result" / "sessions" / "card_r1.json").read_text(encoding="utf-8"))
    assert rec["attempts"][0]["events"]["commands"] == 1 and rec["attempts"][0]["events"]["commands_nonzero_exit"] == 0
    assert rec["prompt_template"] == "card_repair" and rec["round"] == 1 and rec["relaunches"] == 0
    assert rec["card_repair"]["rejected_sha256"] == bad_sha and rec["card_repair"]["card_changed"] is True
    assert rec["card_repair"]["feedback_sha256"] == rej["feedback"]["sha256"]
    task = (run_dir / "work" / "tasks" / "card_r1.txt").read_text(encoding="utf-8")
    assert task.startswith("TASK: card repair round 1:") and "feedback/card_r1.json" in task
    assert (run_dir / "work" / "tasks" / "card.txt").read_text(encoding="utf-8").startswith("TASK: write the method")
    assert ST.read_status(run_dir)["blockers"][0]["kind"] == "card_review"        # the card awaits review again
    # one session per card repair round, and no first card session after the rejection (it would read the feedback)
    keep = (run_dir / "result" / "sessions" / "card_r1.json").read_bytes()
    for extra, bid in ((["--round", "1"], "card_round_done"), ([], "card_rejected")):
        code, out = _main(["session", "--stage", "card", "--backend", "mock", "--model", "mock", "--timeout", "60",
                           "--mock-script", str(script)] + extra + base, capsys)
        assert code == cli.EXIT_INTEGRITY and [b["id"] for b in ST.read_status(run_dir)["blockers"]] == [bid], out
    assert (run_dir / "result" / "sessions" / "card_r1.json").read_bytes() == keep
    # the corrected card is approved exactly as before (same output, same contract/card_review.json fields)
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--date", "2026-10-30"] + base, capsys)
    assert code == 0 and set(out) == {"approved", "sha256", "findings_accepted"} and out["findings_accepted"] == []
    review = json.loads((run_dir / "contract" / "card_review.json").read_text(encoding="utf-8"))
    assert set(review) == {"schema", "what", "run_id", "paper_id", "sha256", "reviewer", "date", "cardcheck",
                           "accepted_findings"} and review["sha256"] == out["sha256"]
    assert (run_dir / "work" / "inputs" / "method_card.approved.json").read_text(encoding="utf-8") == good_text
    # after the approval: no rejection, no card repair round
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject", "--notes",
                       str(notes)] + base, capsys)
    assert code == cli.EXIT_INTEGRITY and "already approved" in out["error"]
    code, out = _main(["session", "--stage", "card", "--round", "1", "--backend", "mock"] + base, capsys)
    assert code == cli.EXIT_INTEGRITY and "card_approved" in {b["id"] for b in ST.read_status(run_dir)["blockers"]}
    code, out = _main(["session", "--stage", "card", "--backend", "mock"] + base, capsys)
    assert code == cli.EXIT_INTEGRITY and "card_approved" in {b["id"] for b in ST.read_status(run_dir)["blockers"]}


def test_card_rejections_are_bounded_by_max_card_repairs(tmp_path, monkeypatch, capsys):
    """k counts from 1 to MAX_CARD_REPAIRS (2): a rejection before the open round ran is refused, a later rejection
    supersedes the earlier round, round 3 is refused by the gate and a third rejection by the CLI."""
    from paperflow.repro.runner import run as RUN
    assert RUN.MAX_CARD_REPAIRS == 2
    run_dir, bench, _ = _toy_cli_run(tmp_path, monkeypatch)
    base = ["--run", str(run_dir), "--bench-dir", str(bench)]
    bad = _card_script(tmp_path, "bad", _bad_toy_card())
    notes = tmp_path / "notes.txt"
    notes.write_text(CARD_NOTES, encoding="utf-8")
    reject = ["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject", "--notes", str(notes)] + base
    session = ["session", "--stage", "card", "--backend", "mock", "--model", "mock", "--timeout", "60",
               "--mock-script", bad] + base
    assert _main(session, capsys)[0] == 0
    code, out = _main(reject, capsys)
    assert code == 0 and out["round"] == 1
    code, out = _main(reject, capsys)                      # round 1 has not run: no second rejection yet
    assert code == cli.EXIT_INTEGRITY and "round 1 has not run yet" in out["error"]
    assert not (run_dir / "contract" / "card_review_r2.json").exists()
    assert _main(session + ["--round", "1"], capsys)[0] == 0
    # round 1 ran: it does not run again, and the first card session does not run after the rejection
    for extra, bid in ((["--round", "1"], "card_round_done"), (["--round", "1"], "card_round_done"),
                       ([], "card_rejected")):
        code, out = _main(session + extra, capsys)
        assert code == cli.EXIT_INTEGRITY and [b["id"] for b in ST.read_status(run_dir)["blockers"]] == [bid], out
    rec_p = run_dir / "result" / "sessions" / "card_r1.json"     # a round that never reached the model does not count
    mark_p = run_dir / "result" / "sessions" / "card_r1.started"
    keep, keep_mark = rec_p.read_bytes(), mark_p.read_bytes()
    rec_p.write_text(json.dumps(dict(json.loads(keep), exec_status="ENV_ERROR")), encoding="utf-8")
    mark_p.unlink()                                          # (an ENV_ERROR before the model call writes no mark)
    code, out = _main(reject, capsys)
    assert code == cli.EXIT_INTEGRITY and "ENV_ERROR" in out["error"]
    rec_p.write_text(json.dumps(dict(json.loads(keep), card_repair=dict(json.loads(keep)["card_repair"],
                     feedback_sha256="0" * 64))), encoding="utf-8")     # a session of another feedback does not count
    code, out = _main(reject, capsys)
    assert code == cli.EXIT_INTEGRITY and "round 1 has not run yet" in out["error"]
    rec_p.write_bytes(keep)
    mark_p.write_bytes(keep_mark)
    code, out = _main(reject, capsys)
    assert code == 0 and out["round"] == 2 and (run_dir / "work" / "feedback" / "card_r2.json").is_file()
    code, out = _main(session + ["--round", "1"], capsys)    # superseded by the rejection of round 2
    assert code == cli.EXIT_INTEGRITY and "card_round" in {b["id"] for b in ST.read_status(run_dir)["blockers"]}
    code, out = _main(session + ["--round", "3"], capsys)
    assert code == cli.EXIT_INTEGRITY and "card repair round 3 > 2" in out["error"]
    assert _main(session + ["--round", "2"], capsys)[0] == 0
    for extra, bid in ((["--round", "2"], "card_round_done"), ([], "card_rejected")):
        code, out = _main(session + extra, capsys)
        assert code == cli.EXIT_INTEGRITY and [b["id"] for b in ST.read_status(run_dir)["blockers"]] == [bid], out
    code, out = _main(reject, capsys)
    assert code == cli.EXIT_INTEGRITY and "at most 2 card repair sessions" in out["error"]
    st = ST.read_status(run_dir)
    assert st["state"] == "blocked" and st["blockers"][0]["id"] == "card_repairs_exhausted"
    assert not (run_dir / "contract" / "card_review_r3.json").exists()
    assert not (run_dir / "work" / "feedback" / "card_r3.json").exists()
    assert sorted(p.name for p in (run_dir / "result" / "sessions").iterdir()) == \
        ["card.json", "card_r1.json", "card_r1.started", "card_r2.json", "card_r2.started"]
    marks = [json.loads((run_dir / "result" / "sessions" / f"card_r{k}.started").read_text("utf-8")) for k in (1, 2)]
    assert [m["exec_status"] for m in marks] == ["COMPLETED", "COMPLETED"]


def test_card_rejection_notes_with_a_printed_value_block_the_session(tmp_path, monkeypatch, capsys):
    """Leak safety: notes that hold a printed result (as printed or rounded) or a benchmark name never reach the agent:
    the staging gates refuse the feedback and nothing is recorded, so the card repair round stays blocked.  Feedback
    that became unsafe after it was staged (a sealed value added later) is refused by the session gates before any
    model call."""
    from paperflow.repro.runner import card_review as CR
    iters = {"value": 17, "class": "seen", "key": "result[toy_state].system.iterations"}   # 2 digits: no shared gate
    run_dir, bench, box = _toy_cli_run(tmp_path, monkeypatch, sealed_extra=[iters])
    base = ["--run", str(run_dir), "--bench-dir", str(bench)]
    assert _main(["session", "--stage", "card", "--backend", "mock", "--model", "mock", "--timeout", "60",
                  "--mock-script", _card_script(tmp_path, "bad", _bad_toy_card())] + base, capsys)[0] == 0
    packs = tmp_path / "packs"                       # the toy paper's reference implementation (papers/<id>/*.py)
    (packs / "toy2026").mkdir(parents=True)
    (packs / "toy2026" / "trusted.py").write_text(
        "def outer(state, coupling):\n"
        "    heat_state = solve_heat(coupling.heat_injections(state))\n"
        "    return solve_power(coupling.power_injections(heat_state)), heat_state\n", encoding="utf-8")
    monkeypatch.setattr(CR, "PAPERS_DIR", packs)
    notes = tmp_path / "notes.txt"
    for leak, gate in (("the coupled case converges in 17 iterations", "notes gate"),   # the shared gates miss these
                       ("Eq. (3) and 17 iterations", "notes gate"),
                       ("the slack power is about 978 MW", "notes gate"),
                       ("use:\n  heat_state = solve_heat(coupling.heat_injections(state))", "notes gate"),
                       (f"the slack power must be {TOY_SECRET} MW", "notes gate"),
                       ("the slack power is about 977.812 MW", "notes gate"),
                       ("compare with fake_case_007", "sandbox gate")):
        notes.write_text(CARD_NOTES + leak + "\n", encoding="utf-8")
        code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject", "--notes",
                           str(notes)] + base, capsys)
        assert code == cli.EXIT_INTEGRITY and gate in out["error"], (leak, out)
        st = ST.read_status(run_dir)
        assert st["blockers"][0]["id"] == "card_feedback_gate" and st["blockers"][0]["kind"] == "integrity"
        assert "nothing was recorded" in st["blockers"][0]["message"] and S.validate(st, "status") == []
        assert "977.81" not in json.dumps(st) and "978 MW" not in json.dumps(st)
        if gate == "notes gate":                  # the line is named, never the value
            assert ("notes line 2, column" in out["error"] and "a number equals a printed result" in out["error"]) \
                or "notes line 3 repeats line 2 of trusted.py (reference implementation)" in out["error"], out
        for z in ("work", "pristine"):
            assert not (run_dir / z / "feedback" / "card_r1.json").exists(), (leak, z)
        assert not list((run_dir / "contract").glob("card_review_r*.json"))
        code, out = _main(["session", "--stage", "card", "--round", "1", "--backend", "mock"] + base, capsys)
        assert code == cli.EXIT_INTEGRITY and "card_rejection" in {b["id"] for b in ST.read_status(run_dir)["blockers"]}
    # clean notes pass; a value that becomes sealed afterwards is caught by the gates before the session starts
    notes.write_text(CARD_NOTES + "the residual tolerance of 314.1592 is not a printed result\n", encoding="utf-8")
    code, out = _main(["approve", "--what", "card", "--reviewer", "rev", "--decision", "reject", "--notes",
                       str(notes)] + base, capsys)
    assert code == 0 and out["round"] == 1
    box["sealed"].append({"value": 314.1592, "class": "seen", "key": "result[toy_state].late"})
    script = tmp_path / "never.json"
    script.write_text(json.dumps([{"write": "notes.txt", "text": "the agent ran\n"}]), encoding="utf-8")
    code, out = _main(["session", "--stage", "card", "--round", "1", "--backend", "mock", "--model", "mock",
                       "--mock-script", str(script)] + base, capsys)
    assert code == cli.EXIT_INTEGRITY and "sealed tokens" in out["error"] and "feedback/card_r1.json" in out["error"]
    st = ST.read_status(run_dir)
    assert st["state"] == "blocked" and st["blockers"][0]["id"] == "sandbox_gate" and S.validate(st, "status") == []
    assert not (run_dir / "work" / "notes.txt").exists() and not (run_dir / "work" / "tasks" / "card_r1.txt").exists()
    assert not (run_dir / "result" / "sessions" / "card_r1.json").exists()


# ============================================================================================ reaudit
# the exec call of the first Codex IMPL session of S9 run liu-codex-1, verbatim: the old rollout audit read the tail
# '/outcome.json' of 'scratch/dev_check/'+n+'/outcome.json' as a read outside the sandbox (P3 NETWORK_OR_OUTSIDE)
LIU_CMD = ('text(await tools.exec_command({cmd:"python - <<\'PY\'\\nimport json\\nfor n in [\'int.island.tight\','
           '\'int.sincal.tight\']:\\n d=json.load(open(\'scratch/dev_check/\'+n+\'/outcome.json\'));print(n, '
           'd[\'state\'].keys()); print(d[\'state\'].get(\'heat\',{}).keys())\\nPY\\nsed -n \'80,160p\' '
           'kit/cardcheck.py","max_output_tokens":3000}));\n')


def _reaudit_run(tmp_path: Path, cmds=(LIU_CMD,), pre_fix: bool = True):
    """A run as `session --stage impl --backend codex` left liu-codex-1: a completed session with a passing artifact,
    its rollout (one exec call per command), the synthetic benchmark directory the session's markers came from, an
    earlier mock card session and status.json.  pre_fix: the recorded audit row is the one the classifier before the
    fix wrote (its concat fragment '/outcome.json' flagged as an outside read, ok false); else the session-end audit
    of the current code (the files the commands read as they are now)."""
    from paperflow.repro.runner import run as RUN
    from paperflow.repro.runner import task as T
    d = _fake_run(tmp_path / "root", "liu-codex-9")
    (d / "logs" / "build.json").write_text(json.dumps({"paper_id": "liu2016_barry", "run_id": "liu-codex-9",
                                                       "run_dir": str(d)}), encoding="utf-8")
    run = T.RunDir(d)
    bench = tmp_path / "bench" / "fakebench_x1"
    bench.mkdir(parents=True)
    (bench / "case_fake01.json").write_text(json.dumps({"case_id": "fake_case_007"}), encoding="utf-8")
    sid = "01a18ed7-0000-7100-ace4-000000000009"
    rf = tmp_path / "codex_home" / "sessions" / f"rollout-2026-10-30T18-04-44-{sid}.jsonl"
    rf.parent.mkdir(parents=True)
    lines = [{"type": "session_meta", "payload": {"cwd": str(run.work)}}]
    for i, cmd in enumerate(cmds, 1):
        lines += [{"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec",
                                                        "call_id": f"c{i}", "input": cmd}},
                  {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": f"c{i}",
                                                        "output": "ok"}}]
    rf.write_bytes(("\n".join(json.dumps(x) for x in lines) + "\n").encode("utf-8"))
    paths, names = RUN.split_forbidden(RUN.forbidden_strings([bench]))
    row = RUN.summarize_audit(RUN.audit_rollout(rf, run.work, T.benchmark_markers([bench]), names, paths), sid)
    if pre_fix:
        # the row the session wrote before the classifier fix: today's row with its fragment flagged as an outside
        # read (entries without the head, as that code wrote them)
        row["outside_paths"] = [{k: v for k, v in x.items() if k != "head"} for x in row.pop("concat_fragments")]
        row["ok"] = False
        assert [x["path"] for x in row["outside_paths"]] == ["/outcome.json"]
    row = json.loads(json.dumps(row, default=str))
    rec = {"session": RUN.SESSION_VERSION, "run_id": run.run_id, "paper_id": "liu2016_barry", "stage": "impl",
           "round": None, "label": "impl", "backend": "codex", "network": False,
           "started_utc": "2026-10-30T22:04:38+00:00", "gates": {"ok": True, "leak": T.leak_gate(run.work, [bench])},
           "capability": "codex_allowlist_probed", "probe": {"ok": True, "capability": "codex_allowlist_probed"},
           "status": "ok", "exec_status": "COMPLETED", "wall_s": 596.5,
           "usage": {"input_tokens": 10, "output_tokens": 2},
           "artifact": {"ok": True, "path": "methods/liu2016_barry/", "present": True},
           "inputs_tampered": {"changed": [], "missing": [], "added": []}, "scope_violations": [],
           "audit": {"ok": row["ok"] is True, "sessions": 1, "rows": [row]},
           "finished_utc": "2026-10-30T22:14:37+00:00"}
    rec["ok"] = RUN.session_ok(rec)
    RUN._write_session(run, rec)
    RUN._write_session(run, {"stage": "card", "label": "card", "backend": "mock", "network": False, "probe": None,
                             "exec_status": "COMPLETED", "artifact": {"ok": True}, "scope_violations": [],
                             "inputs_tampered": {"changed": [], "missing": [], "added": []},
                             "audit": {"ok": None, "reason": "mock backend: no rollout to audit"}, "ok": True,
                             "finished_utc": "2026-10-30T20:30:00+00:00"})
    f = RUN.status_fields(rec)
    ST.write_status(run, f["stage"], f["state"], blockers=f["blockers"], artifacts=f["artifacts"], usage=f["usage"])
    return run, bench, rf


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths in the synthetic rollout")
@pytest.mark.skipif(os.path.lexists("/outcome.json"), reason="/outcome.json exists on this host")
def test_reaudit_keeps_the_original_audit_and_shows_the_reaudit(tmp_path, capsys):
    """reaudit recomputes the audit of every recorded Codex session from its rollout: the original audit stays under
    audit_original, the reaudit record and the recomputed ok are written, status.json follows, and the protocol record
    (P3's input) and the report say that the session was re-audited.  Refused, with nothing written, without the
    rollout, with a rollout that no longer holds the audited calls, with other markers, and once the run is frozen
    or evaluated."""
    from paperflow.repro import report as RP
    from paperflow.repro.eval import protocol as PR
    run, bench, rf = _reaudit_run(tmp_path)
    args = ["reaudit", "--run", run.run_id, "--root", str(run.path.parent), "--bench-dir", str(bench)]
    impl_p, card_p, st_p = (run.result / "sessions" / "impl.json", run.result / "sessions" / "card.json",
                            run.result / "status.json")

    def files():
        return {p: p.read_bytes() for p in sorted(run.path.rglob("*")) if p.is_file()}

    before = files()
    orig = json.loads(impl_p.read_text(encoding="utf-8"))
    p3 = PR.p3(cli.protocol_record(run))
    assert p3["status"] == "FAIL" and p3["label"] == "NETWORK_OR_OUTSIDE"          # the false positive
    # refusals: nothing in the run changes
    hidden = rf.with_name(rf.name + ".hidden")
    rf.rename(hidden)
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and "rollout missing" in out["error"], out
    hidden.rename(rf)
    good = rf.read_bytes()
    rf.write_bytes(good + (json.dumps({"type": "response_item", "payload": {
        "type": "custom_tool_call", "name": "exec", "call_id": "c2", "input": "ls"}}) + "\n").encode("utf-8"))
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and "no longer holds the tool calls" in out["error"], out
    rf.write_bytes(good)
    other = tmp_path / "bench2" / "otherbench_y2"
    other.mkdir(parents=True)
    (other / "case_other02.json").write_text(json.dumps({"case_id": "other_case_008"}), encoding="utf-8")
    code, out = _main(args + ["--bench-dir", str(other)], capsys)
    assert code == cli.EXIT_USAGE and "markers" in out["error"], out
    # AR-3: the path the session's own audit flagged is cleared only when the operator names it, with a reason
    code, out = _main(args + ["--reason", "concat fragment false positive"], capsys)
    assert code == cli.EXIT_INTEGRITY and "would clear outside path(s)" in out["error"], out
    assert "impl:/outcome.json (now concat_fragment" in out["error"] and "'scratch/dev_check/'" in out["error"], out
    code, out = _main(args + ["--clear-outside", "impl:/outcome.json"], capsys)
    assert code == cli.EXIT_USAGE and "--reason is required" in out["error"], out
    code, out = _main(args + ["--clear-outside", "impl:/outcome.json", "--clear-outside", "impl:/etc2/x",
                              "--clear-outside", "card:/outcome.json", "--reason", "x"], capsys)
    assert code == cli.EXIT_USAGE and "names no outside path" in out["error"], out
    assert "card:/outcome.json" in out["error"] and "impl:/etc2/x" in out["error"], out
    code, out = _main(args + ["--clear-outside", "impl", "--reason", "x"], capsys)
    assert code == cli.EXIT_USAGE and "LABEL:PATH" in out["error"], out
    assert files() == before
    # the re-audit
    clear = ["--clear-outside", "impl:/outcome.json"]
    code, out = _main(args + clear + ["--reason", "concat fragment false positive", "--date", "2026-10-30"], capsys)
    assert code == 0, out
    assert out["status_rewritten"] is True and out["status"] == "passed" and out["skipped"] == ["card"], out
    assert out["sessions"][0]["outside_paths_original"] == ["/outcome.json"] and out["sessions"][0]["ok"] is True
    assert out["sessions"][0]["cleared_outside_paths"] == ["/outcome.json"]
    rec = json.loads(impl_p.read_text(encoding="utf-8"))
    assert rec["audit_original"] == orig["audit"]
    row = rec["audit"]["rows"][0]
    assert rec["audit"]["ok"] is True and rec["audit"]["reaudited"] is True and row["outside_paths"] == []
    assert [x["path"] for x in row["concat_fragments"]] == ["/outcome.json"] and row["ok"] is True
    ra = rec["reaudit"]
    assert ra["changed"] is True and ra["reason"] == "concat fragment false positive" and ra["date"] == "2026-10-30"
    assert ra["ok_original"] is False and ra["ok"] is True and rec["ok"] is True
    assert ra["outside_paths_original"] == ["/outcome.json"] and ra["outside_paths"] == []
    assert ra["concat_fragments"] == ["/outcome.json"] and ra["workdir"] == str(run.work)
    assert ra["cleared_outside_paths"] == [{"session_id": row["session_id"], "path": "/outcome.json",
                                            "class": "concat_fragment", "heads": ["scratch/dev_check/"]}]
    assert row["concat_fragments"][0]["head"] == "scratch/dev_check/"
    audit_py = (REPO / "paperflow" / "read" / "audit.py").read_bytes().replace(b"\r\n", b"\n")
    assert ra["audit_code_sha256"] == hashlib.sha256(audit_py).hexdigest()
    assert ra["rollout_sha256"] == {row["session_id"]: hashlib.sha256(good).hexdigest()}
    assert {k: v for k, v in rec.items() if k not in ("audit", "audit_original", "reaudit", "ok")} == \
        {k: v for k, v in orig.items() if k not in ("audit", "ok")}
    after = files()
    assert sorted(p for p in after if after[p] != before.get(p)) == sorted([impl_p, st_p, run.result / ST.HISTORY])
    st = ST.read_status(run)
    assert st["stage"] == "impl" and st["state"] == "passed" and st["message"].startswith("re-audited impl (changed)")
    assert S.validate(st, "status") == []
    # the protocol record and the report show the re-audit (P3 reads outside_paths; eval is frozen)
    proto = cli.protocol_record(run)
    s = next(x for x in proto["sessions"] if x["label"] == "impl")
    assert s["audit"]["reaudited"] is True and s["audit"]["outside_paths"] == []
    assert [x["path"] for x in s["audit"]["outside_paths_original"]] == ["/outcome.json"]
    assert [x["path"] for x in s["audit"]["concat_fragments"]] == ["/outcome.json"]
    assert s["audit"]["reaudit"]["changed"] is True and s["audit"]["reaudit"]["ok_original"] is False
    assert [c["path"] for c in s["audit"]["reaudit"]["cleared_outside_paths"]] == ["/outcome.json"]
    assert next(x for x in proto["sessions"] if x["label"] == "card")["audit"]["reaudited"] is False
    assert PR.p3(proto)["status"] == "PASS"
    rep = RP.build_report(run)
    srow = next(x for x in rep["sessions"] if x["label"] == "impl")
    assert srow["reaudited"] is True and srow["reaudit"]["outside_paths_original"] == ["/outcome.json"]
    assert srow["reaudit"]["ok_original"] is False and srow["ok"] is True
    assert not next(x for x in rep["sessions"] if x["label"] == "card")["reaudited"]
    assert rep["statements"][0].startswith("session impl was re-audited on 2026-10-30"), rep["statements"]
    assert "/outcome.json" in rep["statements"][0]
    assert "cleared on the operator's --clear-outside: /outcome.json" in rep["statements"][0]
    assert srow["reaudit"]["cleared_outside_paths"] == ["/outcome.json"]
    lines = RP.reaudit_statements([("card", {"changed": False, "date": "2026-10-30"}), ("impl", srow["reaudit"]),
                                   ("card_r1", {"changed": False, "date": "2026-10-30"})])
    assert lines[0] == rep["statements"][0]
    assert lines[1:] == ["session(s) card, card_r1 were re-audited on 2026-10-30 with no change to their audit"]
    # again: the original audit and ok stay the session's own, and clearing its flag needs the operator again
    snap = files()
    code, out = _main(args + ["--reason", "again"], capsys)
    assert code == cli.EXIT_INTEGRITY and "impl:/outcome.json" in out["error"], out
    assert files() == snap
    code, out = _main(args + clear + ["--reason", "again"], capsys)
    assert code == 0, out
    rec2 = json.loads(impl_p.read_text(encoding="utf-8"))
    assert rec2["audit_original"] == orig["audit"] and rec2["reaudit"]["ok_original"] is False
    assert rec2["reaudit"]["changed"] is True and rec2["reaudit"]["reason"] == "again" and rec2["ok"] is True
    # refused once frozen, and once evaluated
    snap = files()
    (run.frozen / "r0").mkdir()
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and "before freeze" in out["error"], out
    (run.frozen / "r0").rmdir()
    (run.eval / "r0").mkdir()
    (run.eval / "r0" / "verdict.json").write_text("{}", encoding="utf-8")
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and "evaluated" in out["error"], out
    snap[run.eval / "r0" / "verdict.json"] = b"{}"
    assert files() == snap


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths in the synthetic rollout")
def test_reaudit_never_clears_a_flagged_read_whose_file_is_gone_by_itself(tmp_path, capsys):
    """AR-3: the session-end audit flags two reads of files outside the sandbox (a sibling run's work dir), one as
    ''+'<path>' and one as ('x'+'<path>')[1:]; both files are removed before the re-audit.  The first stays flagged
    (an empty first operand is no relative path, whatever exists); the second now classifies as a concat fragment,
    so the re-audit is refused, with nothing written, until the operator names it (--clear-outside) with a reason;
    then it is listed as cleared, the other read still fails the session and P3."""
    from paperflow.repro.eval import protocol as PR
    other = tmp_path / "other_run" / "work"
    other.mkdir(parents=True)
    empty_head, sliced = other / "answers.json", other / "expected.json"
    for f in (empty_head, sliced):
        f.write_text("{}", encoding="utf-8")
    cmds = [f'text(await tools.exec_command({{cmd:"python - <<\'PY\'\\nprint(open(\'\'+\'{empty_head}\').read())'
            '\\nPY"}));\n',
            f'text(await tools.exec_command({{cmd:"python - <<\'PY\'\\nprint(open((\'x\'+\'{sliced}\')[1:]).read())'
            '\\nPY"}));\n']
    run, bench, rf = _reaudit_run(tmp_path, cmds=cmds, pre_fix=False)
    impl_p = run.result / "sessions" / "impl.json"
    orig = json.loads(impl_p.read_text(encoding="utf-8"))
    assert orig["ok"] is False and [x["path"] for x in orig["audit"]["rows"][0]["outside_paths"]] == \
        [str(empty_head), str(sliced)]
    assert PR.p3(cli.protocol_record(run))["status"] == "FAIL"
    for f in (empty_head, sliced):                 # the sibling run is cleaned before the re-audit
        f.unlink()

    def files():
        return {p: p.read_bytes() for p in sorted(run.path.rglob("*")) if p.is_file()}

    before = files()
    args = ["reaudit", "--run", run.run_id, "--root", str(run.path.parent), "--bench-dir", str(bench),
            "--reason", "sibling cleaned", "--date", "2026-10-31"]
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and f"impl:{sliced} (now concat_fragment" in out["error"], out
    assert "'x'" in out["error"] and f"impl:{empty_head}" not in out["error"], out
    code, out = _main(args + ["--clear-outside", f"impl:{empty_head}"], capsys)     # still flagged: nothing cleared
    assert code == cli.EXIT_INTEGRITY and f"impl:{sliced}" in out["error"], out
    assert files() == before
    code, out = _main(args + ["--clear-outside", f"impl:{sliced}"], capsys)
    assert code == 0, out
    s = out["sessions"][0]
    assert s["cleared_outside_paths"] == [str(sliced)] and s["outside_paths"] == [str(empty_head)]
    assert s["ok_original"] is False and s["ok"] is False and out["status"] == "failed"
    rec = json.loads(impl_p.read_text(encoding="utf-8"))
    assert rec["audit_original"] == orig["audit"] and rec["ok"] is False
    assert [(c["path"], c["class"], c["heads"]) for c in rec["reaudit"]["cleared_outside_paths"]] == \
        [(str(sliced), "concat_fragment", ["x"])]
    p3 = PR.p3(cli.protocol_record(run))
    assert p3["status"] == "FAIL" and p3["label"] == "NETWORK_OR_OUTSIDE"


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths in the synthetic rollout")
@pytest.mark.skipif(os.path.lexists("/outcome.json"), reason="/outcome.json exists on this host")
def test_reaudit_refuses_to_drop_any_other_flag(tmp_path, capsys):
    """A re-audit may clear only the outside paths the operator names: a dropped forbidden-string hit, marker, outside
    workdir, risky tool use or web event, or a row the original failed that now passes with no dropped flag, is
    refused outright (nothing written), even with every --clear-outside given."""
    from paperflow.repro.runner import reaudit as RA
    from paperflow.repro.runner import run as RUN
    run, bench, rf = _reaudit_run(tmp_path)
    impl_p = run.result / "sessions" / "impl.json"
    good = impl_p.read_bytes()
    args = ["reaudit", "--run", run.run_id, "--root", str(run.path.parent), "--bench-dir", str(bench),
            "--clear-outside", "impl:/outcome.json", "--reason", "concat fragment"]
    rec = json.loads(good)
    rec["audit"]["rows"][0]["forbidden_string_hits"] = {"secret_name_x9": 1}
    RUN._write_session(run, rec)
    tampered = impl_p.read_bytes()
    code, out = _main(args, capsys)
    assert code == cli.EXIT_INTEGRITY and "no classifier change clears" in out["error"], out
    assert "secret_name_x9" in out["error"] and impl_p.read_bytes() == tampered
    rec = json.loads(good)
    rec["audit"]["rows"][0]["outside_paths"] = []                 # failed, but no flag recorded for it
    RUN._write_session(run, rec)
    code, out = _main(args[:-4], capsys)
    assert code == cli.EXIT_INTEGRITY and "without dropping a recorded flag" in out["error"], out
    row = {"outside_paths": [{"path": "/a"}, {"path": "/a"}, "/b"], "outside_workdirs": ["/w"],
           "benchmark_marker_hits": {"m": 2}, "forbidden_string_hits": {"f": 1},
           "risky_tool_uses": [{"tool": "view_image", "command": "x"}], "web_tools_offered": ["web.run"],
           "web_events": 2}
    assert RA.dropped_flags(row, row) == {}
    assert RA.dropped_flags(row, {"outside_paths": [{"path": "/a"}], "web_events": 1}) == {
        "outside_paths": ["/a", "/b"], "outside_workdirs": ["/w"], "benchmark_marker_hits": ["m"],
        "forbidden_string_hits": ["f"], "risky_tool_uses": ['{"command": "x", "tool": "view_image"}'],
        "web_tools_offered": ["web.run"], "web_events": [1]}
    assert RA.dropped_flags({"ok": True}, row) == {}               # new flags are never "dropped"


def test_reaudit_needs_a_codex_session(tmp_path, capsys):
    """A run without a recorded Codex session has nothing to re-audit (usage)."""
    d = _fake_run(tmp_path / "root", "mock-run-1")
    code, out = _main(["reaudit", "--run", "mock-run-1", "--root", str(tmp_path / "root"), "--bench-dir",
                       str(tmp_path)], capsys)
    assert code == cli.EXIT_USAGE and "no recorded Codex session" in out["error"], out
    assert not (d / "result" / "status.json").exists()


@needs_barry
def test_blind_policy_refuses_a_build_without_its_blind_pack(tmp_path, capsys):
    """Liu 1.2.0 (T3) registers blind_pack: a build from an ordinary paper folder is refused before anything is
    staged."""
    root = tmp_path / "runs"
    code, out = _main(["build", "--paper", "liu2016_barry", "--inputs", "gold", "--run-id", "blind-no-pack", "--root",
                       str(root), "--paper-dir", str(_paper_dir(tmp_path))] + _bench_args(), capsys)
    assert code != 0 and "not a blind pack" in json.dumps(out)
    assert not (root / "blind-no-pack").exists()
