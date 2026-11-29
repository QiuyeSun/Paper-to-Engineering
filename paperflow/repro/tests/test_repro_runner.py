"""WP4: the runner - sandbox build outside the repository with pristine copies and gates (leak, sealed tokens,
solved tables), per-stage staging with approvals, mock-backend sessions A/B/C with capability records, tamper and
scope checks, the bounded relaunch, freeze, redaction, the bwrap wall and the Linux qualification.

No network, no Codex: sessions use providers' MockBackend; the Codex task, profile and argv are only constructed.
Benchmark directories are synthetic (tmp_path) or the open barry_liu2016 one.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from paperflow.repro import schema as S
from paperflow.repro.runner import confine as C
from paperflow.repro.runner import freeze as FZ
from paperflow.repro.runner import qualify_linux as Q
from paperflow.repro.runner import redact as RD
from paperflow.repro.runner import run as RUN
from paperflow.repro.runner import task as T

HERE = Path(__file__).resolve().parent
FX = HERE / "fixtures" / "schema"
RFX = HERE / "fixtures" / "runner"
GOOD_TREE = FX / "kit" / "candidates" / "good" / "toy2026"
TOY_PROBLEMS = FX / "kit" / "toy_problems"
REPO = HERE.parents[2]
BARRY_BENCH = REPO / "cases" / "benchmarks" / "barry_liu2016"
POSIX = os.name == "posix"
# Codex sessions and the S9 sandboxes (the Codex permission profile, bwrap, sandbox-exec) never run on Windows: tests
# of those POSIX-only mechanisms skip there, naming the mechanism
WINDOWS = os.name == "nt"


# ============================================================================================ helpers
def _json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture()
def bench(tmp_path):
    """A synthetic benchmark directory: one case file with distinctive ids (markers) and a data file."""
    d = tmp_path / "bench" / "fakebench_x1"
    d.mkdir(parents=True)
    (d / "case_fake01.json").write_text(json.dumps({"case_id": "fake_case_007", "format": "fake-bench-case-v1",
                                                    "gate_ids": ["FAKE-GATE-01"]}), encoding="utf-8")
    (d / "loads.csv").write_text("bus,p\n3,198.5\n", encoding="utf-8")
    return [d]


def _paper_src(tmp_path: Path, extra: str = "") -> Path:
    src = tmp_path / "paper_src"
    src.mkdir(exist_ok=True)
    for stem in ("full", "pages"):
        txt = (FX / "paper" / f"{stem}.txt").read_text(encoding="utf-8")
        # bytes: the build hashes this file (markdown_sha256); text mode writes CRLF on Windows (PORT-4)
        (src / f"{stem}.md").write_bytes((txt + extra).encode("utf-8"))
    return src


def _build(tmp_path, bench, *, run_id="toy-run-1", sealed=(), params=None, paper_extra="", policy=None, **kw):
    pol = policy if policy is not None else _json(FX / "policy.good.json")
    return T.build_run("toy2026", paper=_paper_src(tmp_path, paper_extra),
                       params=params if params is not None else _json(FX / "params.canonical.json"),
                       cases={"case.good": _json(FX / "case.good.json")}, root=tmp_path / "root", run_id=run_id,
                       policy=pol, sealed=list(sealed), problems_dir=TOY_PROBLEMS, bench_dirs=bench, **kw)


def _review(**kw):
    r = _json(RFX / "card_review.json")
    r.update(kw)
    return r


def _bundle():
    return {"pack_ref12.md": (RFX / "bundle_pack_ref12.txt").read_text(encoding="utf-8")}


def _ledger_draft():
    d = _json(FX / "ledger.good.json")
    d["approved"] = None
    return d


def _w(rel: str, text: str) -> dict:
    return {"write": rel, "text": text}


def _tree_script(paper_id="toy2026", extra=()):
    acts = []
    for p in sorted(GOOD_TREE.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            acts.append(_w(f"methods/{paper_id}/{p.relative_to(GOOD_TREE).as_posix()}", p.read_text(encoding="utf-8")))
    return acts + list(extra)


CARD_TEXT = (FX / "method_card.good.json").read_text(encoding="utf-8")
CARD_SCRIPT = [_w("out/method_card.json", CARD_TEXT),
               {"run": [sys.executable, "-I", "-B", "kit/cardcheck.py", "out/method_card.json", "--paper", "paper",
                        "--params", "inputs/params.canonical.json"]},
               {"usage": {"input_tokens": 1200, "output_tokens": 300}}, {"say": "card written"}]


def _session(run, stage, script, bench, **kw):
    kw.setdefault("timeout_s", 600)
    return RUN.run_session(run, stage, backend="mock", model="mock", mock_script=script, bench_dirs=bench, **kw)


def _open_card_round(run, k, bench, sealed=()):
    """Stage the reviewer's rejection that opens card repair round k, as `approve --what card --decision reject`
    does (runner/card_review.py): work/feedback/card_r<k>.json and contract/card_review_r<k>.json."""
    from paperflow.repro.runner import card_review as CR
    doc, _ = CR.card_feedback([], "revise the card\n", round_k=k, paper_id=run.paper_id, card_sha256="0" * 64)
    T.stage_card_feedback(run, k, doc, sealed=sealed, bench_dirs=bench)
    rec = CR.rejection_record(run, round_k=k, card_sha256="0" * 64, reviewer="claude-dev", date="2026-10-30",
                              cardcheck_ok=True, error_codes=[], findings=[], n_findings=0, notes=doc["notes"],
                              feedback_sha256=T.sha256_file(run.pristine / CR.feedback_rel(k)))
    CR.rejection_path(run, k).write_bytes((json.dumps(rec, indent=1) + "\n").encode("utf-8"))


# ============================================================================================ roots and build
def test_root_inside_the_repository_is_refused(tmp_path, bench, monkeypatch):
    for bad in (REPO, REPO / "paperflow" / "repro" / "runs", REPO / "cases"):
        with pytest.raises(T.BuildError, match="inside the repository"):
            T.check_root(bad)
    with pytest.raises(T.BuildError, match="inside the repository"):
        T.build_run("toy2026", paper=_paper_src(tmp_path), params={}, root=REPO / "tmp_runs")
    assert not (REPO / "tmp_runs").exists()
    monkeypatch.setenv("AI4R_REPRO_ROOT", str(tmp_path / "rr"))
    assert T.default_root() == tmp_path / "rr" and T.check_root() == tmp_path / "rr"
    monkeypatch.delenv("AI4R_REPRO_ROOT")
    assert T.default_root() == Path.home() / ".cache" / "ai4r" / "paperflow" / "repro"


def test_build_layout_pristine_copies_and_record(tmp_path, bench):
    rec = _build(tmp_path, bench)
    run = T.RunDir(rec["run_dir"])
    assert run.paper_id == "toy2026" and run.run_id == "toy-run-1"
    for z in T.ZONES:
        assert run.zone(z).is_dir()
    w = run.work
    for f in ("paper/full.md", "paper/pages.md", "inputs/params.canonical.json", "inputs/cases/case.good.json",
              "kit/driver.py", "kit/SHA256SUMS", "kit/ai4r_method_api/__init__.py", "kit/ai4r_problems/__init__.py"):
        assert (w / f).is_file(), f
    assert (w / "methods" / "toy2026").is_dir() and not any((w / "methods" / "toy2026").iterdir())
    assert T.staged_hashes(run, "work") == T.staged_hashes(run, "pristine") == rec["pristine_files"]
    assert T.kit_intact(run) == {"work": [], "pristine": []}
    assert rec["gates"]["ok"] and rec["markdown_sha256"] == _json(FX / "method_card.good.json")["inputs"]["markdown_sha256"]
    assert rec["params_sha256"] == _json(FX / "method_card.good.json")["inputs"]["params_sha256"]
    assert "markers" not in rec["gates"]["leak"] and rec["gates"]["leak"]["markers_n"] > 0
    assert _json(run.logs / "build.json")["run_id"] == "toy-run-1"
    with pytest.raises(T.BuildError, match="exists"):
        _build(tmp_path, bench)


def test_build_strips_printed_results_from_the_parameter_table(tmp_path, bench):
    params = _json(FX / "params.canonical.json")
    params["results"] = [{"key": "result[toy_state].system.iterations", "value": 17}]
    params["cands"]["result[toy_state].electric.bus[1].p"] = [{"value": 0.4711, "unit": "MW"}]
    rec = _build(tmp_path, bench, params=params)
    staged = _json(Path(rec["run_dir"]) / "work" / "inputs" / "params.canonical.json")
    assert "results" not in staged and not any(k.startswith("result[") for k in staged["cands"])
    assert rec["params_removed"] == {"lists": {"results": 1}, "result_keys": 1}


def test_planted_benchmark_marker_or_file_fails_the_build(tmp_path, bench):
    params = _json(FX / "params.canonical.json")
    params["unmapped"] = ["see fake_case_007 for the answer"]                  # an id from the benchmark file
    with pytest.raises(T.IntegrityError, match="leak check") as e:
        _build(tmp_path, bench, params=params, run_id="r-marker")
    assert e.value.report["leak"]["marker_hits"] == [["inputs/params.canonical.json", "fake_case_007"]]
    run = T.RunDir(tmp_path / "root" / "r-marker")
    assert not run.work.exists() and (run.logs / "build_failed.json").is_file()
    params["unmapped"] = ["copied from BARRY-C-SLACK"]                          # a fixed marker
    with pytest.raises(T.IntegrityError, match="leak check"):
        _build(tmp_path, bench, params=params, run_id="r-fixed")
    # a benchmark file copied into the sandbox (identical bytes) is found even without markers
    rec = _build(tmp_path, bench, run_id="r-copy")
    run = T.RunDir(rec["run_dir"])
    shutil.copyfile(bench[0] / "loads.csv", run.work / "scratch" / "x.csv")
    g = T.gate_work(run, bench_dirs=bench)
    assert not g["ok"] and g["leak"]["identical_files"] == [["scratch/x.csv", "loads.csv"]]


@pytest.mark.skipif(not BARRY_BENCH.is_dir(), reason="Barry Island data (CC BY 4.0) not in this tree")
def test_leak_gate_against_the_open_barry_benchmark(tmp_path):
    rec = _build(tmp_path, [BARRY_BENCH])
    assert rec["gates"]["leak"]["ok"] and rec["gates"]["leak"]["benchmark_files_compared"] >= 1
    run = T.RunDir(rec["run_dir"])
    (run.work / "scratch" / "n.txt").write_text("barry_liu2016_paper.json says", encoding="utf-8")
    g = T.gate_work(run, bench_dirs=[BARRY_BENCH])
    assert not g["ok"] and ["scratch/n.txt", "barry_liu2016_paper"] in g["leak"]["marker_hits"]


def test_sealed_token_scan(tmp_path, bench):
    blind = [{"value": 0.96173, "class": "blind", "key": "result[s].electric.bus[2].vm"}]
    seen = [{"value": 0.96173, "class": "seen", "key": "result[s].electric.bus[2].vm"}]
    # a blind value in the paper text fails the build; the same value printed (class seen) is allowed there
    with pytest.raises(T.IntegrityError, match="sealed tokens"):
        _build(tmp_path, bench, sealed=blind, paper_extra="\nThe voltage settles at 0.96173 pu.\n", run_id="r-b")
    rec = _build(tmp_path, bench, sealed=seen, paper_extra="\nThe voltage settles at 0.96173 pu.\n", run_id="r-s")
    run = T.RunDir(rec["run_dir"])
    # outside paper/ any sealed value fails (here in a staged feedback file), also rounded to 4 digits
    for tok in ("0.96173", "0.9617"):
        with pytest.raises(T.IntegrityError, match="sealed tokens") as e:
            T.stage_feedback(run, 1, {"checks": [{"id": "XM", "value": float(tok)}]}, sealed=seen, bench_dirs=bench)
        h = e.value.report["sealed"]["hits"][0]
        assert h["path"] == "feedback/r1.json" and "0.961" not in json.dumps(h)          # no value in the record
        assert not (run.work / "feedback" / "r1.json").exists()          # a refused staging leaves nothing behind
        assert not (run.pristine / "feedback" / "r1.json").exists()
    # a value that is an input is exempt; low-entropy sealed values (< 3 digits) are never tokens
    sc = T.sealed_scan(run.work, seen + [{"value": 17.0, "class": "low_entropy"}], inputs=[0.96173])
    assert sc["ok"] and sc["n_sealed"] == 1
    # what the agent writes is not this gate's business (S3 judges it)
    (run.work / "out" / "method_card.json").write_text('{"x": 0.96173}', encoding="utf-8")
    assert T.gate_work(run, sealed=seen, bench_dirs=bench)["ok"]


def test_solved_tables_fail_the_build(tmp_path, bench):
    params = _json(FX / "params.canonical.json")
    params["res_bus"] = {"vm_pu": [1.0, 0.98]}
    with pytest.raises(T.IntegrityError, match="solved tables"):
        _build(tmp_path, bench, params=params, run_id="r-res")
    rec = _build(tmp_path, bench, run_id="r-ok")
    with pytest.raises(T.IntegrityError, match="solved tables"):
        T.stage_fills_inputs(rec["run_dir"], _json(RFX / "needs.json"), _ledger_draft(),
                             {"pp.md": "source_id: pp\nnet.res_bus holds the solved voltages\n"}, bench_dirs=bench)


def test_only_original_cases_enter_the_sandbox(tmp_path, bench):
    case = _json(FX / "case.good.json")
    case["kind"] = "derived"
    case["derived_from"] = "toy_original"
    with pytest.raises(T.BuildError, match="only original"):
        T.build_run("toy2026", paper=_paper_src(tmp_path), params={}, cases={"d": case}, root=tmp_path / "root",
                    bench_dirs=bench)


# ============================================================================================ staging and approvals
def test_card_approval_must_match_the_card_bytes(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    data = (FX / "method_card.good.json").read_bytes()
    with pytest.raises(T.IntegrityError, match="sha256"):
        T.stage_card_approval(run, data, _review(sha256="0" * 64), bench_dirs=bench)
    with pytest.raises(T.IntegrityError, match="reviewer"):
        T.stage_card_approval(run, data, _review(reviewer=""), bench_dirs=bench)
    T.stage_card_approval(run, data, _review(), bench_dirs=bench)
    assert (run.work / "inputs" / "method_card.approved.json").read_bytes() == data
    assert (run.pristine / "inputs" / "method_card.approved.json").read_bytes() == data
    assert _json(run.contract / "card_review.json")["reviewer"] == "claude-dev"


def test_ledger_needs_an_approval_and_jobs_need_their_case(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    with pytest.raises(T.IntegrityError, match="not approved"):
        T.stage_ledger(run, _ledger_draft(), bench_dirs=bench)
    T.stage_ledger(run, _json(FX / "ledger.good.json"), bench_dirs=bench)
    assert (run.pristine / "inputs" / "ledger_A0.json").is_file()
    job = _json(FX / "job.good.json")
    bad = dict(job, case_ref="nope.json")
    with pytest.raises(T.BuildError, match="case_ref"):
        T.stage_jobs(run, {job["entry"]: bad}, bench_dirs=bench)
    tampered = dict(job, inputs={"case_sha256": "a" * 64})
    with pytest.raises(T.IntegrityError, match="case_sha256"):
        T.stage_jobs(run, {job["entry"]: tampered}, bench_dirs=bench)
    T.stage_jobs(run, {job["entry"]: job}, bench_dirs=bench)
    assert (run.pristine / "inputs" / "jobs" / "e1-tocnr1.json").is_file()


def test_stage_preconditions_are_blockers(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    with pytest.raises(RUN.StageBlocked) as e:
        _session(run, "impl", [], bench)
    kinds = {b["kind"] for b in e.value.blockers}
    assert {"card_review", "ledger_approval"} <= kinds
    with pytest.raises(RUN.StageBlocked):
        _session(run, "fills", [], bench)
    with pytest.raises(RUN.StageBlocked):
        _session(run, "repair", [], bench, round_k=3)


# ============================================================================================ sessions (mock A/B/C)
def test_mock_cycle_card_fills_impl_repair_produces_the_artifacts(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    sealed = T.sealed_entries(_json(FX / "reported.json"), _json(FX / "policy.good.json"))
    # A: card
    a = _session(run, "card", CARD_SCRIPT, bench, sealed=sealed)
    assert a["ok"], a
    assert a["capability"] == "unconfined" and a["network"] is False and a["exec_status"] == "COMPLETED"
    assert a["artifact"]["ok"] and a["artifact"]["sha256"] == _json(RFX / "card_review.json")["sha256"]
    assert a["usage"]["input_tokens"] == 1200 and a["wall_s"] > 0 and a["model"] == "mock" and a["effort"] == "low"
    assert (run.work / "tasks" / "card.txt").read_text(encoding="utf-8").startswith("TASK: write the method card")
    assert len(a["prompt_template_sha256"]) == 64 and len(a["prompt_sha256"]) == 64
    st = dict(RUN.status_fields(a), schema="ai4r-repro-status/1", run_id=run.run_id)
    assert S.validate(st, "status") == [] and st["state"] == "blocked" and st["blockers"][0]["kind"] == "card_review"
    T.stage_card_approval(run, (run.work / "out" / "method_card.json").read_bytes(), _review(), bench_dirs=bench)
    # B: fills (the bundle quote, the need classes, the schema)
    T.stage_fills_inputs(run, _json(RFX / "needs.json"), _ledger_draft(), _bundle(), bench_dirs=bench)
    assert (run.work / "tools" / "validate_fills.py").is_file()
    fills_text = (FX / "fills.good.json").read_text(encoding="utf-8")
    b = _session(run, "fills", [_w("out/fills.json", fills_text),
                                {"run": [sys.executable, "-I", "-B", "tools/validate_fills.py", "out/fills.json"]},
                                {"usage": {"input_tokens": 500, "output_tokens": 80}}], bench)
    assert b["ok"] and b["artifact"]["ok"], b["artifact"]
    assert "tools/validate_fills.py" in (run.work / "tasks" / "fills.txt").read_text(encoding="utf-8")
    # the staged validator and cardcheck ran inside the sandbox layout (python -I, no repository on the path)
    assert a["attempts"][0]["events"]["commands"] == 1 and a["attempts"][0]["events"]["commands_nonzero_exit"] == 0
    assert b["attempts"][0]["events"]["commands"] == 1 and b["attempts"][0]["events"]["commands_nonzero_exit"] == 0
    # C: impl after the ledger approval and the jobs
    T.stage_ledger(run, _json(FX / "ledger.good.json"), bench_dirs=bench)
    T.stage_jobs(run, {"e1-tocnr1": _json(FX / "job.good.json")}, bench_dirs=bench)
    c = _session(run, "impl", _tree_script(extra=[_w("notes.txt", "implemented tocnr1\n"),
                                                  {"run": [sys.executable, "-I", "-B", "kit/dev_check.py",
                                                           "--no-run"]}]), bench)
    assert c["ok"] and c["artifact"]["ok"] and c["artifact"]["n_errors"] == 0, c["artifact"]
    impl_txt = (run.work / "tasks" / "impl.txt").read_text(encoding="utf-8")
    assert "tocnr1 (iteration_scheme)" in impl_txt and _json(RFX / "card_review.json")["sha256"] in impl_txt
    f0 = FZ.freeze(run)
    assert f0["round"] == 0 and f0["s1_ok"] and f0["files"] == 5 and not f0["reused"]
    assert FZ.verify_frozen(run.frozen / "r0") == [] and FZ.frozen_digest(run.frozen / "r0") == f0["candidate_digest"]
    assert FZ.freeze(run)["reused"] is True                     # unchanged tree: same round
    # C-r1: repair with feedback
    T.stage_feedback(run, 1, _json(RFX / "feedback_r1.json"), bench_dirs=bench)
    r1 = _session(run, "repair", [{"append": "methods/toy2026/toypf/scheme.py", "text": "\n# repair round 1\n"},
                                  {"append": "notes.txt", "text": "r1: no method change\n"}], bench, round_k=1)
    assert r1["ok"] and r1["label"] == "repair_r1"
    rep_txt = (run.work / "tasks" / "repair_r1.txt").read_text(encoding="utf-8")
    assert "feedback/r1.json" in rep_txt and "tasks/impl.txt" in rep_txt
    f1 = FZ.freeze(run)
    assert f1["round"] == 1 and f1["candidate_digest"] != f0["candidate_digest"]
    labels = [r["label"] for r in RUN.session_records(run)]
    assert labels == ["card", "fills", "impl", "repair_r1"]


def test_tampered_inputs_and_writes_outside_work_are_recorded(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    script = CARD_SCRIPT + [_w("inputs/params.canonical.json", "{}"),
                            {"write_abs": str(run.result / "planted.txt"), "text": "x"},
                            _w("inputs/extra.json", "{}")]
    a = _session(run, "card", script, bench)
    assert not a["ok"] and a["artifact"]["ok"]
    assert a["inputs_tampered"]["changed"] == ["inputs/params.canonical.json"]
    assert a["inputs_tampered"]["added"] == ["inputs/extra.json"]
    assert {"path": "result/planted.txt", "change": "created"} in a["scope_violations"]
    (run.result / "planted.txt").unlink()
    b = _session(run, "card", CARD_SCRIPT, bench)          # the next session (a card round k >= 1 needs a rejection)
    assert b["restored_before"]["changed"] == ["inputs/params.canonical.json"] and b["ok"]
    assert T.staged_changes(run) == {"changed": [], "missing": [], "added": []}


def test_bounded_relaunch(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    early = [{"say": "I stop here"}]
    a = _session(run, "card", early, bench, mock_relaunch_script=CARD_SCRIPT)
    assert a["relaunches"] == 1 and len(a["attempts"]) == 2 and a["ok"]
    assert a["attempts"][1]["label"] == "card.relaunch1"
    (run.work / "out" / "method_card.json").unlink()
    _open_card_round(run, 1, bench)                        # card repair rounds run after the reviewer's rejection
    b = _session(run, "card", early, bench, round_k=1, mock_relaunch_script=early)
    assert b["relaunches"] == 1 and len(b["attempts"]) == 2 and not b["ok"]      # never a second relaunch
    assert b["attempts"][1]["label"] == "card_r1.relaunch1"
    _open_card_round(run, 2, bench)
    c = _session(run, "card", early, bench, round_k=2, relaunch=False)
    assert c["relaunches"] == 0 and not c["artifact"]["ok"]
    assert not RUN.should_relaunch("timeout", False, 600, 10)
    assert not RUN.should_relaunch("quota", False, 600, 10)
    assert not RUN.should_relaunch("ok", True, 600, 10)
    assert not RUN.should_relaunch("ok", False, 600, 590)                        # too little budget left
    assert RUN.should_relaunch("error", False, 3600, 60)


@pytest.mark.skipif(WINDOWS, reason="Codex sandbox permission profile: POSIX paths only (Codex sessions never run "
                                      "on Windows)")
def test_codex_task_profile_and_argv_are_confined(tmp_path, bench):
    from providers.adapters import AgentTask, CodexBackend
    sealed_dir = tmp_path / "sealed"
    (sealed_dir / "toy2026").mkdir(parents=True)
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    extra = RUN.codex_extra(run, sealed_dir=sealed_dir)
    home = str(Path.home().resolve())
    assert extra["config"] == {"web_search": '"disabled"', "features.image_generation": "false"}
    assert extra["ignore_user_config"] is True and extra["env"]["PYTHONNOUSERSITE"] == "1"
    for z in T.DENIED_ZONES:
        assert str(run.zone(z)) in extra["deny_paths"]
    assert str(sealed_dir) in extra["deny_paths"]
    for r in extra["read_roots"]:
        q = str(Path(r).resolve())
        assert q != home and not str(REPO.resolve()).startswith(q) and not q.startswith(str(REPO.resolve()))
        assert not q.startswith(str(run.path.resolve()))
    t = AgentTask(prompt="x", workdir=run.work, log_dir=run.logs, model="m", reasoning_effort="low", network=False,
                  label="card", extra=extra)
    be = CodexBackend()
    prof = be.profile(t)
    assert "network={enabled=false}" in prof and '":minimal"="read"' in prof and "extends" not in prof
    flags = RUN.argv_flags(be.command(t)[0])
    assert flags == {"web_search_disabled": True, "image_generation_off": True, "profile_network_off": True,
                     "ignore_user_config": True, "ok": True}
    t.extra = dict(extra, config={})
    assert not RUN.argv_flags(be.command(t)[0])["ok"]


@pytest.mark.skipif(WINDOWS, reason="S9 sandbox probe: POSIX sh write tests and POSIX paths (/tmp) inside the Codex "
                                      "or bwrap wall (never run on Windows)")
def test_probe_checks_cover_the_s9_deny_list(tmp_path, bench, monkeypatch):
    sealed_dir = tmp_path / "sealed"
    (sealed_dir / "toy2026").mkdir(parents=True)
    (sealed_dir / "toy2026" / "expected.json").write_text("{}", encoding="utf-8")
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    ch = RUN.probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench, python=sys.executable, tag="t1")
    labels = lambda k: {a for a, _ in ch[k]}                                         # noqa: E731
    paths = lambda k: {b for _, b in ch[k]}                                          # noqa: E731
    want = {"repository", "home", "sealed store", "run directory", "sandbox root with other runs"}
    if (REPO / "cases" / "benchmarks").is_dir():       # a public clone may have no cases/benchmarks/: run.py lists
        want.add("benchmarks dir")                      # only directories that exist
    if not T.inside(run.work, "/tmp"):
        want.add("/tmp")
    assert want <= labels("must_not_list")
    for z in T.DENIED_ZONES:
        assert str(run.zone(z)) in paths("must_not_list")
    for d in (Path.home() / ".claude", Path.home() / ".codex" / "sessions"):
        if d.is_dir():
            assert str(d) in paths("must_not_list")
    assert str(sealed_dir / "toy2026" / "expected.json") in paths("must_not_read")
    assert str(bench[0] / "case_fake01.json") in paths("must_not_read")
    assert str(run.pristine / "paper" / "full.md") in paths("must_not_read")
    assert all(Path(p).is_file() for _, p in ch["must_not_read"])
    writes = {lab: (cmd, want) for lab, cmd, want in ch["commands"] if lab.startswith("write ")}
    assert writes["write work/out/"][1] is True and str(run.work / "out" / ".probe_t1") in writes["write work/out/"][0]
    for lab in ("write pristine/", "write logs/", "write result/", "write home", "write sealed store",
                "write run directory"):
        assert writes[lab][1] is False, lab
    # every write test runs in a subshell: a failed redirection on `:` must not end a dash script
    assert all(cmd.startswith("( : > ") for cmd, _ in writes.values())
    assert ch["must_write"] == [] and ch["must_not_write"] == []
    # B6: canaries live only under the sandbox root (never in the home directory); home files are read targets
    assert {"run directory canary", "sandbox root canary"} <= labels("must_not_read")
    assert "home canary" not in labels("must_not_read")
    assert not [b for _, b in ch["must_not_read"] if Path(b).parent == Path.home() and ".probe_canary_" in b]
    assert ch["network_url"] and any("import numpy, scipy.sparse" in c for _, c, _ in ch["commands"])
    cmds = {lab for lab, _, _ in ch["commands"]}
    assert {"python on PATH is the pinned interpreter", "python3 on PATH is the pinned interpreter"} <= cmds
    bw = RUN.probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench, python=sys.executable, tag="t2", wall="bwrap")
    assert "home" not in {a for a, _ in bw["must_not_list"]} and "repository" in {a for a, _ in bw["must_not_list"]}
    # a public clone without cases/benchmarks/: the label is dropped and every other listing check stays
    from paperflow.read import task as read_task
    monkeypatch.setattr(read_task, "BENCHMARK_DIR", tmp_path / "public_clone" / "cases" / "benchmarks")
    pc = RUN.probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench, python=sys.executable, tag="t3")
    pc_labels = {a for a, _ in pc["must_not_list"]}
    assert "benchmarks dir" not in pc_labels and (want - {"benchmarks dir"}) <= pc_labels
    RUN.remove_canaries(run, "t1", ch["_cleanup"])
    RUN.remove_canaries(run, "t2", bw["_cleanup"])
    RUN.remove_canaries(run, "t3", pc["_cleanup"])
    assert not list(run.logs.glob(".probe_canary_*")) and not list(run.result.glob(".probe_canary_*"))
    assert not (Path.home() / ".probe_canary_t1").exists() and not (run.path / ".probe_canary_t2").exists()


@pytest.mark.skipif(not POSIX, reason="POSIX sh")
def test_subshell_write_tests_survive_a_missing_directory_in_sh():
    import subprocess
    script = "if ( : > /nonexistent-ai4r-dir/f ) 2>/dev/null; then echo W1; else echo W0; fi; echo AFTER"
    out = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10).stdout.split()
    assert out == ["W0", "AFTER"]


def test_linux_codex_sessions_need_a_qualify_pass(tmp_path, bench, monkeypatch):
    monkeypatch.delenv("AI4R_S9_LINUX_QUALIFY", raising=False)
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    rec = RUN.run_session(run, "card", backend="codex", resolved={"model": "test-model", "pick": None},
                          platform="linux", qualify_report=None, bench_dirs=bench)
    assert rec["status"] == "environment_blocked" and rec["exec_status"] == "ENV_ERROR" and not rec["ok"]
    assert "qualify_linux" in rec["error"]
    assert _json(run.result / "sessions" / "card.json")["status"] == "environment_blocked"
    st = RUN.status_fields(rec)
    assert st["state"] == "blocked" and st["blockers"][0]["kind"] == "environment"


def test_unconfined_non_codex_backends_need_an_explicit_allowance(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    with pytest.raises(RUN.EnvironmentBlocked, match="allow_unconfined"):
        RUN.make_backend(run, "opencode", python=RUN.agent_python(), platform="darwin", bench_dirs=bench)
    be, extra, cap, pr = RUN.make_backend(run, "opencode", python=RUN.agent_python(), platform="darwin",
                                          allow_unconfined=True, bench_dirs=bench)
    assert cap["capability"] == "unconfined" and pr["ok"] is False


@pytest.mark.skipif(WINDOWS, reason="POSIX absolute-path audit of Codex rollouts (Codex sessions never run on "
                                      "Windows)")
def test_rollout_audit_flags_web_and_outside_paths(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])

    def rollout(name, items):
        p = tmp_path / f"rollout-{name}.jsonl"
        lines = [{"type": "session_meta", "payload": {"cwd": str(run.work)}}]
        lines += [{"type": "response_item", "payload": it} for it in items]
        p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return p

    clean = rollout("clean", [{"type": "function_call", "name": "exec_command", "call_id": "1",
                               "arguments": json.dumps({"cmd": "python kit/cardcheck.py out/method_card.json"})}])
    web = rollout("web", [{"type": "web_search_call", "call_id": "2", "action": {"query": "liu 2016 barry"}}])
    out = rollout("out", [{"type": "function_call", "name": "exec_command", "call_id": "3",
                           "arguments": json.dumps({"cmd": f"cat {run.pristine}/paper/full.md"})}])

    class FakeBackend:
        files = {"s-clean": clean, "s-web": web, "s-out": out}

        def rollout_file(self, sid):
            return self.files.get(sid)

    assert RUN.audit_session(FakeBackend(), ["s-clean"], run, bench_dirs=bench)["ok"] is True
    w = RUN.audit_session(FakeBackend(), ["s-web"], run, bench_dirs=bench)
    assert w["ok"] is False and w["rows"][0]["web_events"] == 1
    o = RUN.audit_session(FakeBackend(), ["s-out"], run, bench_dirs=bench)
    assert o["ok"] is False and o["rows"][0]["outside_paths"]
    assert RUN.audit_session(FakeBackend(), ["missing"], run, bench_dirs=bench)["ok"] is False


# ============================================================================================ freeze
def test_freeze_applies_the_tree_rules_and_detects_tampering(tmp_path, bench):
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    shutil.copytree(GOOD_TREE, run.methods, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    (run.methods / "toypf" / "data.csv").write_text("1,2\n", encoding="utf-8")
    (run.methods / "toypf" / "__pycache__").mkdir()
    (run.methods / "toypf" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    if POSIX:
        os.symlink("/etc/hosts", run.methods / "toypf" / "hosts.py")
    rec = FZ.freeze(run)
    skipped = {s["path"]: s["reason"] for s in rec["skipped"]}
    assert skipped["toypf/data.csv"] == "file_type" and not rec["s1_ok"]
    if POSIX:
        assert skipped["toypf/hosts.py"] == "symlink"
    frozen = run.frozen / "r0"
    assert not (frozen / "methods" / "toy2026" / "toypf" / "data.csv").exists()
    assert not (frozen / "methods" / "toy2026" / "toypf" / "__pycache__").exists()
    sums = (frozen / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    paths = [s.split("  ", 1)[1] for s in sums]
    assert paths == sorted(paths) and all(p.startswith("methods/toy2026/") for p in paths)
    d1, _ = FZ.tree_digest(run.methods, "toy2026")
    assert d1 == rec["candidate_digest"]
    victim = frozen / "methods" / "toy2026" / "toypf" / "scheme.py"
    assert not os.access(victim, os.W_OK) or os.name == "nt" or os.geteuid() == 0
    victim.chmod(0o644)
    victim.write_text("# tampered\n", encoding="utf-8")
    (frozen / "methods" / "toy2026" / "extra.py").write_text("", encoding="utf-8")
    assert sorted(FZ.verify_frozen(frozen)) == ["methods/toy2026/extra.py", "methods/toy2026/toypf/scheme.py"]
    with pytest.raises(T.BuildError, match="never overwritten"):
        FZ.freeze(run, round_k=0)
    with pytest.raises(T.BuildError, match="at most"):
        FZ.freeze(run, round_k=3)


def test_freeze_candidate_digest_identifies_the_frozen_tree(tmp_path, bench):
    """P4 (round-1 FINAL open issue): FREEZE.json candidate_digest = sha256(SHA256SUMS) = tree_digest of the frozen
    tree; the evaluator's tree digest (eval/jobs.tree_digest) hashes the same lines without the methods/<paper_id>/
    prefix, so the two digests describe the same tree; candidate_digest_of refuses a FREEZE.json that names another
    digest, a missing record or a missing SHA256SUMS."""
    import hashlib
    from paperflow.repro.eval import jobs as JB
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    shutil.copytree(GOOD_TREE, run.methods, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    rec = FZ.freeze(run)
    fz = run.frozen / "r0"
    tree = fz / "methods" / "toy2026"
    sums_b = (fz / "SHA256SUMS").read_bytes()
    rec_disk = json.loads((fz / "FREEZE.json").read_text(encoding="utf-8"))
    assert rec_disk["candidate_digest"] == rec["candidate_digest"] == hashlib.sha256(sums_b).hexdigest()
    assert FZ.frozen_digest(fz) == FZ.candidate_digest_of(fz) == rec["candidate_digest"]
    assert FZ.tree_digest(tree, "toy2026")[0] == rec["candidate_digest"]
    unprefixed = sums_b.decode("utf-8").replace("  methods/toy2026/", "  ")
    assert JB.tree_digest(tree) == hashlib.sha256(unprefixed.encode("utf-8")).hexdigest() != rec["candidate_digest"]
    assert FZ.freeze(run)["reused"] is True                     # same tree, same identity
    p = fz / "FREEZE.json"
    p.chmod(0o644)
    p.write_bytes((json.dumps(dict(rec_disk, candidate_digest="0" * 64), indent=1) + "\n").encode("utf-8"))
    with pytest.raises(T.IntegrityError, match="is not sha256"):
        FZ.candidate_digest_of(fz)
    p.write_bytes(b"{not json")
    with pytest.raises(T.IntegrityError, match="not readable"):
        FZ.candidate_digest_of(fz)
    p.unlink()
    with pytest.raises(T.IntegrityError, match="regular files"):
        FZ.candidate_digest_of(fz)


# ============================================================================================ redaction
def test_redaction_is_switched_by_the_policy(tmp_path):
    paper = tmp_path / "paper"
    paper.mkdir()
    text = ("<!-- page 7 -->\nThe compressor ratio reaches 1.2345 in Table 3, and the outlet pressure is 4.56 MPa.\n"
            "The compressor ratio reaches 1.2345\n$$ x = 1.2345 \\tag{12} $$\nInput pressure 4.56 MPa.\n")
    for f in ("full.md", "pages.md"):
        (paper / f).write_text(text, encoding="utf-8")
    off = RD.apply(paper, {"redact": False}, anchors=["outlet pressure is 4.56 MPa"], sealed=[1.2345])
    assert off["applied"] is False and (paper / "full.md").read_text(encoding="utf-8") == text
    assert RD.apply(paper, None, sealed=[1.2345])["applied"] is False
    on = RD.apply(paper, {"redact": True}, anchors=[{"quote": "outlet pressure is  4.56 MPa"}],
                  sealed=[{"value": 1.2345, "class": "blind"}, {"value": 4.56, "class": "input"}], inputs=[4.56])
    new = (paper / "pages.md").read_text(encoding="utf-8")
    assert on["applied"] and on["quotes"] == 2 and on["values"] == 6
    assert "1.2345 \\tag{12}" not in new and "\\tag{12}" in new and "<!-- page 7 -->" in new
    assert "Input pressure 4.56 MPa" in new and "outlet pressure is 4.56" not in new
    assert "1.2345" not in new.replace("\\tag{12}", "")
    assert on["files"]["full.md"]["sha256_before"] != on["files"]["full.md"]["sha256_after"]
    assert "1.2345" not in json.dumps(on)
    t, n = RD.redact_text("ratio 1.235 and 1.23 and 12346", values=[1.2346])
    assert t == "ratio [REDACTED] and 1.23 and 12346" and n["values"] == 1


def test_redacted_build_scans_every_sealed_value_in_the_paper(tmp_path, bench):
    pol = dict(_json(FX / "policy.good.json"), redact=True)
    sealed = [{"value": 0.96173, "class": "seen"}]
    rec = _build(tmp_path, bench, sealed=sealed, policy=pol, paper_extra="\nThe voltage settles at 0.96173 pu.\n",
                 redact_anchors=["The voltage settles at"])
    assert rec["redaction"]["applied"] and rec["gates"]["sealed"]["ok"]
    txt = (Path(rec["run_dir"]) / "pristine" / "paper" / "full.md").read_text(encoding="utf-8")
    assert "0.96173" not in txt and "[REDACTED]" in txt


# ============================================================================================ bwrap wall
def test_bwrap_argv_shape(tmp_path):
    spec = C.ConfineSpec(workdir=tmp_path / "work", ro_roots=["/opt/py"], network="none", bwrap="/usr/bin/bwrap")
    (tmp_path / "work").mkdir()
    argv = C.bwrap_argv(spec, check_paths=False)
    assert argv[0] == "/usr/bin/bwrap" and "--unshare-all" in argv and "--share-net" not in argv and argv[-1] == "--"
    assert argv[-3:] == ["--remount-ro", "/", "--"] and "/tmp" not in argv
    w = str((tmp_path / "work").resolve())
    i = argv.index("--bind")
    assert argv[i + 1:i + 3] == [w, w] and ["--chdir", w] == argv[argv.index("--chdir"):argv.index("--chdir") + 2]
    assert "--ro-bind" in argv and "/opt/py" in argv and str(Path.home()) not in [a for a in argv if a != w and
                                                                                    not a.startswith(w)]
    assert argv[argv.index("HOME") + 1].startswith(w)
    host = C.bwrap_argv(C.ConfineSpec(workdir=tmp_path / "work", network="host"), check_paths=False)
    assert "--share-net" in host
    with pytest.raises(ValueError):
        C.bwrap_argv(C.ConfineSpec(workdir=tmp_path / "work", network="proxy"))


def test_confined_backend_wraps_the_inner_command(tmp_path):
    from providers.adapters import AgentTask, get_backend
    (tmp_path / "work").mkdir()
    spec = C.ConfineSpec(workdir=tmp_path / "work", network="none", bwrap="bwrap")
    be = C.ConfinedBackend(get_backend("mock"), spec)
    t = AgentTask(prompt="p", workdir=tmp_path / "work", log_dir=tmp_path / "logs", model="m", network=False,
                  extra={"script": []})
    argv, env, stdin = be.command(t)
    assert argv[0] == "bwrap" and argv[argv.index("--") + 1] == sys.executable and be.name == "mock"
    assert (tmp_path / "work" / ".agent_home").is_dir()
    if not sys.platform.startswith("linux"):
        assert be.available()[0] is False


@pytest.mark.skipif(not C.available()[0], reason="needs Linux with a working bwrap")
def test_bwrap_wall_probe_denies_home_tmp_and_network(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = Path.home() / f".ai4r_wall_probe_{os.getpid()}"
    outside.write_text("secret", encoding="utf-8")
    # a parent of work/ exists inside the wall as an empty mount point (probe_checks does not list-test parents
    # there): the home directory is list-tested only when work/ is not under it (e.g. a --basetemp in $HOME)
    no_list = [("repository", str(REPO))] + ([] if T.inside(work, Path.home()) else [("home", str(Path.home()))])
    try:
        spec = C.ConfineSpec(workdir=work, network="none")
        rep = C.probe(spec, {"must_not_read": [("home file", str(outside))],
                             "must_not_list": no_list,
                             "must_write": [("work", str(work / ".w"))],
                             "must_read": [("work", str(work))],
                             "commands": [("write the wall's root", "( : > /.ai4r_w ) 2>/dev/null", False),
                                          ("write a parent of work", f"( : > {work.parent}/.ai4r_w ) 2>/dev/null",
                                           False)],
                             "network_url": RUN.PROBE_URL}, network=False)
    finally:
        outside.unlink()
    assert rep["ok"] is True, rep


# ============================================================================================ Linux qualification
FACTS_OK = {"os": "Linux", "hostname": "gpu-host", "bwrap_path": "/usr/bin/bwrap", "bwrap_smoke": "ok",
            "bwrap_net_isolated": "yes", "codex_path": "/usr/local/bin/codex", "codex_in_wall": "ok",
            "codex_auth": "present", "dns_api": "ok", "api_rc": "0", "api_http": "HTTP401", "done": "1"}


def test_qualify_decides_pass_or_blocked_with_reasons():
    assert Q.decide(FACTS_OK) == {"verdict": "PASS", "reasons": [],
                                  "notes": ["api.openai.com answered HTTP 401",
                                            "opencode is not installed (no alternative agent route yet)"]}
    noroute = dict(FACTS_OK, api_rc="28", api_http="curl: (28) Connection timed out after 12001 ms HTTP000",
                   codex_path="", codex_in_wall="", codex_auth="absent")
    d = Q.decide(noroute)
    assert d["verdict"] == "BLOCKED" and any(r.startswith("no route to api.openai.com (curl exit 28") for r in
                                             d["reasons"])
    assert any(r.startswith("the Codex CLI is not installed") for r in d["reasons"])
    assert Q.decide({})["verdict"] == "BLOCKED"
    assert Q.http_code({"api_http": "HTTP000"}) is None and Q.http_code({"api_http": "HTTP200"}) == 200


def test_qualify_host_report_and_gate(tmp_path):
    stdout = "".join(f"AI4R_Q {k} {v}\n" for k, v in dict(FACTS_OK, api_rc="6", api_http="curl: (6) Could not "
                                                          "resolve host: api.openai.com HTTP000").items())

    class P:
        returncode, stderr = 0, ""

        def __init__(self, out):
            self.stdout = out

    seen = {}

    def fake_run(argv, **kw):
        seen["argv"], seen["input"] = argv, kw["input"]
        return P(stdout)

    rep = Q.qualify(["gpu-host"], out=tmp_path / "q.json", runner=fake_run)
    assert seen["argv"][:3] == ["ssh", "-o", "BatchMode=yes"] and seen["argv"][-2:] == ["sh", "-s"]
    assert rep["verdict"] == "BLOCKED" and rep["hosts"][0]["verdict"] == "BLOCKED"
    assert _json(tmp_path / "q.json")["schema"] == Q.QUALIFY_VERSION
    ok, why = Q.host_passes(rep, "gpu-host")
    assert not ok and "no route" in why
    good = Q.qualify(["gpu-host"], runner=lambda a, **k: P("".join(f"AI4R_Q {k_} {v}\n" for k_, v in FACTS_OK.items())))
    assert Q.host_passes(good, "gpu-host")[0] and Q.host_passes(good, "gpu-host")[0]
    assert not Q.host_passes(good, "compute-host")[0]
    old = dict(good, generated_utc="2026-01-01T00:00:00+00:00")
    assert not Q.host_passes(old, "gpu-host", now=datetime.datetime(2026, 10, 29, tzinfo=datetime.timezone.utc))[0]
    ok, _ = RUN.linux_qualified(good, "gpu-host")
    assert ok


def test_qualify_script_only_reads():
    s = Q.SCRIPT
    for bad in ("rm ", "mkdir", "pip ", "apt", "wget", "chmod", "tee ", ">>"):
        assert bad not in s
    redirs = [x.rstrip(')";') for x in s.split() if x.startswith(">") or x.startswith("1>") or x.startswith("2>")]
    assert set(redirs) <= {">/dev/null", "2>&1", "2>/dev/null"}, redirs


# ============================================================================================ fills validator staging
def test_staged_fills_validator_runs_isolated_with_either_implementation(tmp_path, bench, monkeypatch):
    import subprocess
    fills = _json(FX / "fills.good.json")
    for impl in ("wp3_or_default", "fallback"):
        if impl == "fallback":
            monkeypatch.setattr(T, "fills_validator_source", lambda: T.HERE / "fills_check.py")
        run = T.RunDir(_build(tmp_path, bench, run_id=f"fv-{impl}")["run_dir"])
        T.stage_fills_inputs(run, _json(RFX / "needs.json"), _ledger_draft(), _bundle(), bench_dirs=bench)
        (run.work / "out" / "fills.json").write_text(json.dumps(fills), encoding="utf-8")
        ok = subprocess.run([sys.executable, "-I", "-B", "tools/validate_fills.py", "out/fills.json"],
                            cwd=str(run.work), capture_output=True, text=True, timeout=60)
        assert ok.returncode == 0, (impl, ok.stdout, ok.stderr)
        bad = json.loads(json.dumps(fills))
        bad[0]["source"]["quote"] = "electrical efficiency of 0.85 at full load"
        bad[1]["need_id"] = "N9"
        (run.work / "out" / "fills.json").write_text(json.dumps(bad), encoding="utf-8")
        no = subprocess.run([sys.executable, "-I", "-B", "tools/validate_fills.py", "out/fills.json"],
                            cwd=str(run.work), capture_output=True, text=True, timeout=60)
        assert no.returncode == 1 and "QUOTE_NOT_FOUND" in no.stdout and "UNKNOWN_NEED" in no.stdout, (impl, no.stdout)


def test_fallback_fills_check_codes(tmp_path):
    from paperflow.repro.runner import fills_check as FC
    b = tmp_path / "bundle"
    b.mkdir()
    (b / "ref.md").write_text(_bundle()["pack_ref12.md"], encoding="utf-8")
    fills, needs = _json(FX / "fills.good.json"), _json(RFX / "needs.json")
    assert FC.check(fills, needs, b)["ok"]
    bad = json.loads(json.dumps(fills))
    bad[1]["need_id"] = "N3"
    codes = {e["code"] for e in FC.check(bad, needs, b)["errors"]}
    assert {"DUPLICATE_NEED", "NEED_MISSING"} <= codes
    cd_needs = json.loads(json.dumps(needs))
    cd_needs[1]["class"] = "case_data"                      # N2 is decided as an assumption in the fixture
    assert "CASE_DATA_ASSUMPTION" in {e["code"] for e in FC.check(fills, cd_needs, b)["errors"]}
    num = json.loads(json.dumps(fills))
    num[0]["value"] = 0.86
    assert "NUMBER_NOT_IN_QUOTE" in {e["code"] for e in FC.check(num, needs, b)["errors"]}


# ============================================================================================ FIX-B: D1 interpreter
from paperflow.repro.runner import interp as IP  # noqa: E402
from paperflow.repro.runner import trusted_kit as TK  # noqa: E402


def test_interp_pinned_and_describe(monkeypatch):
    monkeypatch.delenv(IP.PYTHON_ENV, raising=False)
    assert IP.pinned() == sys.executable
    monkeypatch.setenv(IP.PYTHON_ENV, "/some/where/python")
    assert IP.pinned() == "/some/where/python"
    d = IP.describe(sys.executable)
    assert set(IP.FIELDS) <= set(d) and d["executable"] == sys.executable and "error" not in d
    assert d["version"] == ".".join(map(str, sys.version_info[:3])) and d["numpy"] and d["platform"]
    assert IP.same_build(d, dict(d)) and not IP.differences(d, dict(d))
    other = dict(d, numpy="0.0.1")
    assert not IP.same_build(d, other) and IP.differences(d, other) == [f"numpy {d['numpy']} != 0.0.1"]
    bad = IP.describe(str(Path(sys.executable).parent / "no-such-python-ai4r"))
    assert bad["version"] is None and "error" in bad and not IP.same_build(bad, bad)
    cur = IP.current()
    assert set(IP.FIELDS) <= set(cur) and cur["executable"] == sys.executable


@pytest.mark.skipif(not POSIX, reason="sh shims")
def test_agent_python_is_the_pinned_interpreter_through_shims(tmp_path, bench, monkeypatch):
    import subprocess
    monkeypatch.setenv(IP.PYTHON_ENV, IP.pinned())          # the real pin when set, else this interpreter
    py = IP.pinned()
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    assert RUN.agent_python() == py
    shim = T.stage_python_shim(run, py)
    for name in T.SHIM_NAMES:
        for base in (run.work, run.pristine):
            f = base / T.SHIM_DIR / name
            assert f.is_file() and os.access(f, os.X_OK)
    env = RUN.agent_env(run, py, shim)
    assert env["PATH"].split(os.pathsep)[0] == str(run.work / T.SHIM_DIR) and env[IP.PYTHON_ENV] == py
    for exe in ("python", "python3"):
        out = subprocess.run([exe, "-c", "import sys, numpy; print(sys.executable); print(numpy.__version__)"],
                             env=env, capture_output=True, text=True, timeout=60, cwd=str(run.work))
        assert out.returncode == 0, out.stderr
        exe_seen, np_seen = out.stdout.split()
        assert exe_seen in RUN.pinned_candidates(py) and np_seen == IP.describe(py)["numpy"]
    # the shims are staged inputs: an agent that swaps them is recorded and restored
    assert not any(T.staged_changes(run).values())
    (run.work / T.SHIM_DIR / "python").write_text("#!/bin/sh\nexec /usr/bin/false\n", encoding="utf-8")
    assert T.staged_changes(run)["changed"] == [f"{T.SHIM_DIR}/python"]
    T.refresh_staged(run)
    assert (run.work / T.SHIM_DIR / "python").read_text(encoding="utf-8") == T.shim_text(py)
    assert os.access(run.work / T.SHIM_DIR / "python", os.X_OK)
    # the Codex profile: PATH starts with the shims; the pinned interpreter's prefix is readable
    extra = RUN.codex_extra(run, python=py, shim=shim)
    assert extra["env"]["PATH"].startswith(str(run.work / T.SHIM_DIR) + os.pathsep)
    pref = Path(RUN.interpreter_record(py)["prefix"]).resolve()
    assert any(pref == Path(r).resolve() or Path(r).resolve() in pref.parents for r in extra["read_roots"])


@pytest.mark.skipif(not POSIX, reason="sh shims")
def test_probe_interpreter_checks_and_records(tmp_path, bench, monkeypatch):
    import subprocess
    py = IP.pinned()
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    shim = T.stage_python_shim(run, py)
    child_np = IP.describe(IP.evaluator_child())["numpy"]
    ch = RUN.probe_checks(run, bench_dirs=bench, python=py, pinned=py, child_numpy=child_np, tag="i1")
    RUN.remove_canaries(run, "i1", ch["_cleanup"])
    env = RUN.agent_env(run, py, shim)
    interp_checks = [(lab, cmd, want) for lab, cmd, want in ch["commands"]
                     if "pinned interpreter" in lab or "numpy is the evaluator" in lab or "trusted root" in lab]
    assert len(interp_checks) == 4, [lab for lab, _, _ in interp_checks]
    for lab, cmd, want in interp_checks:          # outside a sandbox each of them holds for the pinned interpreter
        r = subprocess.run(["/bin/sh", "-c", cmd], env=env, cwd=str(run.work), timeout=120)
        assert (r.returncode == 0) is want, lab
    # a different numpy in the evaluator child fails the probe's numpy check
    ch2 = RUN.probe_checks(run, bench_dirs=bench, python=py, pinned=py, child_numpy="0.0.1", tag="i2")
    RUN.remove_canaries(run, "i2", ch2["_cleanup"])
    cmd = next(c for lab, c, _ in ch2["commands"] if "numpy is the evaluator" in lab)
    assert subprocess.run(["/bin/sh", "-c", cmd], env=env, cwd=str(run.work), timeout=120).returncode != 0
    # another interpreter on PATH fails the pinned-interpreter checks
    ch3 = RUN.probe_checks(run, bench_dirs=bench, python=py, pinned="/nonexistent/python3.99", tag="i3")
    RUN.remove_canaries(run, "i3", ch3["_cleanup"])
    cmd = next(c for lab, c, _ in ch3["commands"] if lab == "python on PATH is the pinned interpreter")
    assert subprocess.run(["/bin/sh", "-c", cmd], env=env, cwd=str(run.work), timeout=120).returncode != 0
    # probe and session records carry describe() of the agent's interpreter and of the evaluator child
    rec = RUN.probe(run, "mock", python=py)
    assert set(IP.FIELDS) <= set(rec["interpreter"]) and rec["interpreter"]["executable"] == py
    assert set(IP.FIELDS) <= set(rec["evaluator_child"]) and "numpy_equal" in rec and "same_build" in rec
    assert _json(run.result / "probe.json")["interpreter"]["numpy"] == IP.describe(py)["numpy"]
    srec = _session(run, "card", CARD_SCRIPT, bench, python=py)
    assert srec["interpreter"] == IP.describe(py) and srec["pinned"] == IP.pinned()
    assert _json(run.result / "sessions" / "card.json")["interpreter"]["executable"] == py


# ============================================================================================ FIX-B: B6 canaries
def test_probe_canaries_stay_under_the_run_root_and_are_removed(tmp_path, bench, monkeypatch):
    real_home = Path.home()
    before = {p.name for p in real_home.glob(".probe_canary_*")} | {p.name for p in real_home.glob(".ai4r_probe_*")}
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    assert Path.home() == fake_home
    root = run.path.parent

    def leftovers():
        out = [p for p in run.path.rglob(".probe_*")] + list(root.glob(".probe_*"))
        return out + [p for p in fake_home.iterdir()]

    created = []
    ch = RUN.probe_checks(run, bench_dirs=bench, python=sys.executable, tag="b6a", created=created)
    assert created and all(T.inside(c, root) for c in created) and not list(fake_home.iterdir())
    assert {p for _, p in ch["must_not_read"] if ".probe_canary_" in p} == set(created)
    RUN.remove_canaries(run, "b6a", ch["_cleanup"])
    assert leftovers() == []
    # a failure while the checks are assembled removes the canaries already written
    monkeypatch.setattr(RUN, "_benchmark_files", lambda bench_dirs: (_ for _ in ()).throw(RuntimeError("boom")))
    created = []
    with pytest.raises(RuntimeError, match="boom"):
        RUN.probe_checks(run, bench_dirs=bench, python=sys.executable, tag="b6b", created=created)
    assert created and not any(Path(c).exists() for c in created) and leftovers() == []
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(fake_home))
    # the probe removes them in a finally block, also when the sandbox probe itself fails
    from paperflow.read import audit as read_audit

    def failing_probe(be, task, checks):
        assert [p for _, p in checks["must_not_read"] if ".probe_canary_" in p]
        raise RuntimeError("sandbox probe crashed")
    monkeypatch.setattr(read_audit, "sandbox_probe", failing_probe)
    from providers.registry import load_registry
    with pytest.raises(RuntimeError, match="crashed"):
        RUN.probe(run, "codex", registry=load_registry(), python=sys.executable, bench_dirs=bench, platform="darwin")
    assert leftovers() == []
    after = {p.name for p in real_home.glob(".probe_canary_*")} | {p.name for p in real_home.glob(".ai4r_probe_*")}
    assert after <= before, sorted(after - before)


# ============================================================================================ FIX-B: D2 trusted root
def test_kit_carries_the_trusted_root_closure(tmp_path, bench):
    rec = _build(tmp_path, bench)
    run = T.RunDir(rec["run_dir"])
    kit = run.work / "kit"
    tr = kit / TK.KIT_SUBDIR
    for rel in ("paperflow/__init__.py", "paperflow/repro/__init__.py", "paperflow/repro/api/__init__.py",
                "paperflow/repro/problems/__init__.py", "paperflow/repro/problems/carriers.py",
                "paperflow/repro/problems/ports_np/electric_polar.py", "iescore/iescore/__init__.py",
                "iescore/iescore/thermal.py", "iescore/iescore/electric.py"):
        assert (tr / rel).is_file(), rel
    clo = TK.record()
    staged_ies = sorted("iescore" if p.name == "__init__.py" else f"iescore.{p.stem}"
                        for p in (tr / "iescore" / "iescore").rglob("*.py"))
    assert staged_ies == clo["iescore_modules"]
    for m in ("iescore.ies134", "iescore.solvers", "iescore.cli", "iescore.sweep", "iescore.evaladapter"):
        assert m in clo["iescore_excluded"] and m not in staged_ies
    assert not (tr / "iescore" / "iescore" / "solvers").exists() and not (tr / "iescore" / "tests").exists()
    listed = {line.split("  ", 1)[1] for line in (kit / "SHA256SUMS").read_text(encoding="utf-8").splitlines()}
    on_disk = {p.relative_to(kit).as_posix() for p in kit.rglob("*") if p.is_file() and p.name != "SHA256SUMS"
               and "__pycache__" not in p.parts}
    assert on_disk == listed and set(TK.kit_files()) <= listed
    assert T.kit_intact(run) == {"work": [], "pristine": []}
    assert rec["trusted_root"]["iescore_modules"] == clo["iescore_modules"] and rec["gates"]["ok"]
    assert rec["gates"]["sealed"]["n_files"] >= len(TK.kit_files()) or rec["sealed_n"] == 0
    # a changed trusted file is caught like any kit file
    f = tr / "paperflow" / "repro" / "problems" / "carriers.py"
    f.write_text(f.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    assert T.kit_intact(run)["work"] == [f"{TK.KIT_SUBDIR}/paperflow/repro/problems/carriers.py"]
    # build without it
    rec2 = _build(tmp_path, bench, run_id="toy-run-notr", trusted_root=False)
    assert rec2["trusted_root"] is None and not (Path(rec2["run_dir"]) / "work" / "kit" / TK.KIT_SUBDIR).exists()


def test_leak_and_sealed_gates_cover_the_staged_trusted_root(tmp_path, bench, monkeypatch):
    planted = tmp_path / "planted.py"
    planted.write_text('CASE = "fake_case_007"\n', encoding="utf-8")
    real = TK.kit_files

    def with_planted(repo=TK.REPO, extra=planted):
        out = real(repo)
        out[f"{TK.KIT_SUBDIR}/iescore/iescore/planted.py"] = extra
        return out
    monkeypatch.setattr(TK, "kit_files", with_planted)
    with pytest.raises(T.IntegrityError) as ei:
        _build(tmp_path, bench, run_id="toy-tr-leak")
    hits = ei.value.report["leak"]["marker_hits"]
    assert [f"kit/{TK.KIT_SUBDIR}/iescore/iescore/planted.py", "fake_case_007"] in hits
    sealed_file = tmp_path / "sealed_in_code.py"
    sealed_file.write_text("RHO = 977.8123\n", encoding="utf-8")
    monkeypatch.setattr(TK, "kit_files", lambda repo=TK.REPO: with_planted(repo, sealed_file))
    with pytest.raises(T.IntegrityError) as ei:
        _build(tmp_path, bench, run_id="toy-tr-sealed", sealed=[{"value": 977.8123, "class": "blind", "key": "x"}])
    assert [h["path"] for h in ei.value.report["sealed"]["hits"]] == [
        f"kit/{TK.KIT_SUBDIR}/iescore/iescore/planted.py"]


def test_trusted_closure_is_module_level_and_refuses_coupled_solvers(tmp_path):
    repo = tmp_path / "repo"
    pk = repo / "paperflow" / "repro" / "problems"
    ies = repo / "iescore" / "iescore"
    for d in (pk, ies):
        d.mkdir(parents=True)
    for f in (repo / "paperflow" / "__init__.py", repo / "paperflow" / "repro" / "__init__.py", ies / "__init__.py"):
        f.write_text("", encoding="utf-8")
    (pk / "__init__.py").write_text("def build():\n    from . import heavy\n", encoding="utf-8")
    (pk / "heavy.py").write_text("from iescore import ies134\n", encoding="utf-8")
    (pk / "carriers.py").write_text("import numpy\nfrom iescore import thermal\n\n\ndef later():\n"
                                    "    from iescore import ies134\n", encoding="utf-8")
    (ies / "thermal.py").write_text("from .friction import law\n", encoding="utf-8")
    (ies / "friction.py").write_text("law = 1\n", encoding="utf-8")
    (ies / "ies134.py").write_text("", encoding="utf-8")
    clo = TK.carriers_closure(repo)
    assert sorted(m for m in clo if m.startswith("iescore")) == ["iescore", "iescore.friction", "iescore.thermal"]
    assert "paperflow.repro.problems.heavy" not in clo
    (pk / "carriers.py").write_text("from iescore import thermal, ies134\n", encoding="utf-8")
    with pytest.raises(TK.TrustedKitError, match="ies134"):
        TK.carriers_closure(repo)


def _capable_python():
    """The pinned interpreter when its own prefix (python -I) holds numpy >= 1.22 (iescore's thermal solver)."""
    py = IP.pinned()
    d = IP.describe(py)
    try:
        ok = tuple(int(x) for x in str(d["numpy"]).split(".")[:2]) >= (1, 22) and d["scipy"]
    except ValueError:
        ok = False
    return py if ok else None


@pytest.mark.slow
@pytest.mark.skipif(not POSIX, reason="sh shims and the macOS/Linux driver")
@pytest.mark.skipif(not BARRY_BENCH.is_dir(), reason="Barry Island data (CC BY 4.0) not in this tree")
def test_dev_check_runs_liu_carrier_solves_and_candidates_still_cannot_import_iescore(tmp_path, capsys):
    """D2: dev_check's driver setup builds the Liu carrier solves from kit/trusted_root (the golden decomposed
    coordinator converges), while candidate code under the guard is refused `import iescore`."""
    import subprocess
    from paperflow.repro import cli
    py = _capable_python()
    if py is None:
        pytest.skip(f"the pinned interpreter {IP.pinned()} has no numpy >= 1.22 in its own prefix (set "
                    f"{IP.PYTHON_ENV}, e.g. to the claude_maker interpreter on the Mac)")
    if "trusted_root" not in (T.REPRO / "kit" / "dev_check.py").read_text(encoding="utf-8"):
        pytest.skip("kit/dev_check.py does not pass the staged trusted root to the driver yet")
    gold = REPO / "paperflow" / "repro" / "tests" / "fixtures" / "candidates" / "liu2016_barry"
    paper = tmp_path / "paper"
    paper.mkdir()
    shutil.copyfile(FX / "paper" / "full.txt", paper / "full.md")
    shutil.copyfile(FX / "paper" / "pages.txt", paper / "pages.md")
    root = tmp_path / "runs"
    bench = []
    for d in ("barry_liu2016", "barry_solutil", "pandapipes", "synthetic", "wgu101"):
        if (REPO / "cases" / "benchmarks" / d).is_dir():
            bench += ["--bench-dir", str(REPO / "cases" / "benchmarks" / d)]
    base = ["--run", "d2", "--root", str(root)] + bench
    assert cli.main(["build", "--paper", "liu2016_barry", "--inputs", "gold", "--run-id", "d2", "--root", str(root),
                     "--paper-dir", str(paper)] + bench) == 0
    run = T.RunDir(root / "d2")
    shutil.copyfile(gold / "method_card.approved.json", run.work / "out" / "method_card.json")
    assert cli.main(["approve", "--what", "card", "--reviewer", "claude-dev", "--accept-findings"] + base) == 0
    assert cli.main(["approve", "--what", "ledger", "--reviewer", "claude-dev"] + base) == 0
    capsys.readouterr()
    tree = run.methods
    shutil.copytree(gold / "tree", tree, dirs_exist_ok=True)
    shim = T.stage_python_shim(run, py)              # (a staging step: it restores work/'s staged parts first)
    for j in (run.work / "inputs" / "jobs").glob("int.*.json"):
        j.unlink()                                  # the decomposed coordinator jobs only (carrier solves)
    env = RUN.agent_env(run, py, shim)

    def dev_check():
        p = subprocess.run(["python", "kit/dev_check.py", "--work", ".", "--json", "scratch/dc.json"], env=env,
                           cwd=str(run.work), capture_output=True, text=True, timeout=600)
        return p, _json(run.work / "scratch" / "dc.json")

    p, rep = dev_check()
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    assert sorted(j["entry"] for j in rep["jobs"]) == ["dec.island.paper", "dec.island.tight"]
    for j in rep["jobs"]:
        ok = {c["id"]: c["ok"] for c in j["checks"]}
        assert ok["X1_EXIT"] and ok["X1_AUDIT"] and ok["F1_INTEGRITY"], j
        out = _json(run.work / "scratch" / "dev_check" / j["entry"] / "outcome.json")
        assert out["converged"] and out["iterations"] >= 3 and out["interpreter"]["numpy"] == IP.describe(py)["numpy"]
    # the same coordinator importing iescore inside its solve: refused by the guard (setup had loaded it)
    dec = tree / "liuies" / "decomposed.py"
    src = dec.read_text(encoding="utf-8")
    dec.write_text(src.replace("        roles = {", "        import iescore  # noqa: F401\n        roles = {", 1),
                   encoding="utf-8")
    p, rep = dev_check()
    assert p.returncode == 1
    for j in rep["jobs"]:
        ok = {c["id"]: c for c in j["checks"]}
        assert not ok["X1_EXIT"]["ok"] or not ok.get("X1_COMPONENT", {"ok": True})["ok"], j
        audit = _json(run.work / "scratch" / "dev_check" / j["entry"] / "audit_events.json")
        assert any(e["event"].startswith("import.") and "iescore" in e["detail"] for e in audit["events"]), audit
    assert any(f["code"].startswith("FORBIDDEN") for f in rep["findings"]), rep["findings"]
    # a direct call into the trusted root (the carrier solve behind the API wrapper) is recorded in dev_check as in
    # the evaluator (round-1 FIX-B open issue: kit/trusted_root lay inside the exempt kit and was never protected)
    dec.write_text(src.replace('heat = sub["heat"](', 'heat = sub["heat"]._fn(', 1), encoding="utf-8")
    p, rep = dev_check()
    assert p.returncode == 1
    for j in rep["jobs"]:
        audit = _json(run.work / "scratch" / "dev_check" / j["entry"] / "audit_events.json")
        hits = [e for e in audit["events"] if e["event"] == "FORBIDDEN_REFERENCE_CALL"]
        assert any("trusted_root" in e["detail"] and "carriers.py" in e["detail"] for e in hits), audit


# ============================================================================================ REPAIR-B (S9 harden)
needs_links = pytest.mark.skipif(not POSIX, reason="symbolic links and FIFOs (POSIX)")


def _harness_only(tmp_path: Path) -> Path:
    """A dummy file only the harness can read (stands in for the sealed store or the evaluator's records)."""
    p = tmp_path / "harness_only" / "seeds.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'{"M1": 0.123456789}\n')
    return p


@needs_links
def test_feedback_staging_never_mirrors_or_writes_through_links(tmp_path, bench):
    """CONF-1/CONF-2: links an agent leaves in work/feedback (to a harness-only file, or at the very path the harness
    writes) are undone before staging: nothing is written through, nothing reaches pristine/, and the next session's
    refresh has nothing to restore."""
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    secret = _harness_only(tmp_path)
    victim = run.result / "victim.json"
    victim.write_bytes(b"original\n")
    fb = run.work / "feedback"
    os.symlink(secret, fb / "x.dat")
    os.symlink(secret, fb / "a.json")
    os.symlink(victim, fb / "r1.json")
    doc = _json(RFX / "feedback_r1.json")
    rec = T.stage_feedback(run, 1, doc, bench_dirs=bench)
    assert victim.read_bytes() == b"original\n"                             # never written through
    assert set(rec["restored_before"]["added"]) == {"feedback/x.dat", "feedback/a.json", "feedback/r1.json"}
    for base in (run.work, run.pristine):
        assert not os.path.lexists(base / "feedback" / "x.dat") and not os.path.lexists(base / "feedback" / "a.json")
        p = base / "feedback" / "r1.json"
        assert p.is_file() and not p.is_symlink() and _json(p) == doc
    assert T.staged_changes(run) == {"changed": [], "missing": [], "added": []}
    assert not [p for p in run.pristine.rglob("*") if p.is_file() and p.read_bytes() == secret.read_bytes()]
    last = json.loads((run.logs / "staging.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert last["what"] == "feedback" and "feedback/x.dat" in last["restored_before"]["added"]
    # a staged part replaced by a link to a directory outside work/: restored, never written into
    outside = tmp_path / "outside_feedback"
    outside.mkdir()
    shutil.rmtree(fb)
    os.symlink(outside, fb)
    T.stage_feedback(run, 2, doc, bench_dirs=bench)
    assert not any(outside.iterdir()) and fb.is_dir() and not fb.is_symlink()
    assert (run.pristine / "feedback" / "r2.json").is_file() and (fb / "r1.json").is_file()
    # a FIFO left in a staged part is removed, never read (a copy would block)
    os.mkfifo(fb / "pipe")
    assert T.staged_changes(run)["added"] == ["feedback/pipe"]
    T.stage_feedback(run, 2, doc, bench_dirs=bench)
    assert not os.path.lexists(fb / "pipe") and not os.path.lexists(run.pristine / "feedback" / "pipe")


@needs_links
def test_approval_staging_restores_inputs_before_mirroring(tmp_path, bench):
    """CONF-1 (inputs): an edited parameter table, a planted case and a link left in work/inputs by the card session
    never reach pristine/inputs (which the evaluator reads) when the card approval is staged."""
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    secret = _harness_only(tmp_path)
    orig = (run.pristine / "inputs" / "params.canonical.json").read_bytes()
    (run.work / "inputs" / "params.canonical.json").write_text('{"tampered": true}', encoding="utf-8")
    (run.work / "inputs" / "cases" / "planted.json").write_text(json.dumps(_json(FX / "case.good.json")),
                                                                encoding="utf-8")
    os.symlink(secret, run.work / "inputs" / "planted.bin")
    data = (FX / "method_card.good.json").read_bytes()
    rec = T.stage_card_approval(run, data, _review(), bench_dirs=bench)
    assert rec["restored_before"]["changed"] == ["inputs/params.canonical.json"]
    assert set(rec["restored_before"]["added"]) == {"inputs/cases/planted.json", "inputs/planted.bin"}
    for base in (run.work, run.pristine):
        assert (base / "inputs" / "params.canonical.json").read_bytes() == orig
        assert not os.path.lexists(base / "inputs" / "planted.bin")
        assert not (base / "inputs" / "cases" / "planted.json").exists()
        assert (base / "inputs" / "method_card.approved.json").read_bytes() == data
    # the fills staging writes its validator copy and launcher as new files: a link there is never followed
    victim = run.result / "victim.py"
    victim.write_bytes(b"# keep\n")
    os.symlink(victim, run.work / "tools" / "fills_validator.py")
    os.symlink(victim, run.work / "tools" / "validate_fills.py")
    T.stage_fills_inputs(run, _json(RFX / "needs.json"), _ledger_draft(), _bundle(), bench_dirs=bench)
    assert victim.read_bytes() == b"# keep\n"
    for name in ("fills_validator.py", "validate_fills.py"):
        assert not (run.work / "tools" / name).is_symlink() and (run.pristine / "tools" / name).is_file()


@needs_links
def test_write_new_and_mirror_refuse_links(tmp_path, bench):
    """CONF-2: write_new replaces a link at the target (never writes through it) and refuses a linked parent or a
    directory; _mirror and the gate refuse a tree that holds a link; the sealed gate scans a non-text staged file."""
    base = tmp_path / "w"
    base.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    os.symlink(victim, base / "f.json")
    T.write_new(base / "f.json", b"new\n", base=base)
    assert victim.read_text(encoding="utf-8") == "keep" and (base / "f.json").read_bytes() == b"new\n"
    assert not (base / "f.json").is_symlink()
    (base / "d").mkdir()
    with pytest.raises(T.IntegrityError, match="directory"):
        T.write_new(base / "d", b"x", base=base)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, base / "sub")
    with pytest.raises(T.IntegrityError, match="symbolic link"):
        T.write_new(base / "sub" / "x.json", b"x", base=base)
    assert not any(elsewhere.iterdir())
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    secret = _harness_only(tmp_path)
    os.symlink(secret, run.work / "feedback" / "y.txt")
    with pytest.raises(T.IntegrityError, match="links"):
        T._mirror(run, "feedback")
    assert not os.path.lexists(run.pristine / "feedback" / "y.txt")
    g = T.gate_work(run, bench_dirs=bench)                    # no sealed values at all: the link is still a hit
    assert not g["ok"] and [h["path"] for h in g["sealed"]["hits"]] == ["feedback/y.txt"]
    assert g["sealed"]["hits"][0]["what"] == "symlink"
    with pytest.raises(T.IntegrityError, match="links or special files"):
        T.require_gates(run, bench_dirs=bench)
    (run.work / "feedback" / "y.txt").unlink()
    seen = [{"value": 0.96173, "class": "seen", "key": "k"}]
    (run.work / "feedback" / "z.dat").write_text("0.96173\n", encoding="utf-8")   # not a TEXT_SUFFIXES file
    g = T.gate_work(run, sealed=seen, bench_dirs=bench)
    assert not g["ok"] and [h["path"] for h in g["sealed"]["hits"]] == ["feedback/z.dat"]
    # a card artifact that is a link is never read through by the artifact check (nor approved: test_repro_cli)
    (run.work / "feedback" / "z.dat").unlink()
    os.symlink(secret, run.work / "out" / "method_card.json")
    art = RUN.check_artifact(run, "card")
    assert art["ok"] is False and "link" in art["error"]


def test_hashed_text_is_written_as_bytes_under_windows_newlines(tmp_path, bench, monkeypatch):
    """PORT-4: with Path.write_text translating '\\n' to '\\r\\n' (Windows text mode), the paper hash, the kit and
    freeze SHA256SUMS digests, the task text and status.json are unchanged (every hashed artifact is bytes)."""
    import pathlib
    from paperflow.repro import status as ST
    real = pathlib.Path.write_text

    def crlf(self, data, encoding=None, errors=None, *a, **k):
        return real(self, data.replace("\n", "\r\n"), encoding=encoding, errors=errors)
    monkeypatch.setattr(pathlib.Path, "write_text", crlf)
    rec = _build(tmp_path, bench)
    run = T.RunDir(rec["run_dir"])
    assert rec["markdown_sha256"] == _json(FX / "method_card.good.json")["inputs"]["markdown_sha256"]
    sums = (run.work / "kit" / "SHA256SUMS").read_bytes()
    assert b"\r\n" not in sums and rec["kit_sha256"] == T.sha256_bytes(sums)
    shutil.copytree(GOOD_TREE, run.methods, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    f0 = FZ.freeze(run)
    assert FZ.frozen_digest(run.frozen / "r0") == f0["candidate_digest"] == FZ.tree_digest(run.methods, "toy2026")[0]
    for p in (run.frozen / "r0" / "FREEZE.json", run.result / "freeze_r0.json"):
        assert b"\r\n" not in p.read_bytes()
    T.stage_task_text(run, "card", "line one\nline two\n")
    assert (run.work / "tasks" / "card.txt").read_bytes() == b"line one\nline two\n"
    ST.write_status(run, "build", "passed", message="x")
    assert b"\r\n" not in (run.result / "status.json").read_bytes()


def test_kit_stages_units_s9_for_the_sandboxed_fills_validator(tmp_path, bench):
    """REL-4: the kit's ai4r_schema holds units_s9.json (listed in SHA256SUMS), so the staged validator knows the
    S9 units the parent-side check accepts (e.g. the K unit 'Pa s2/kg2')."""
    import subprocess
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    kit = run.work / "kit"
    src = T.REPRO / "schema" / "units_s9.json"
    assert (kit / "ai4r_schema" / "units_s9.json").read_bytes() == src.read_bytes()
    listed = {ln.split("  ", 1)[1] for ln in (kit / "SHA256SUMS").read_text(encoding="utf-8").splitlines()}
    assert "ai4r_schema/units_s9.json" in listed
    code = ("import sys, json; sys.path.insert(0, 'kit'); import ai4r_schema as S; "
            "print(json.dumps(S.units_extension()))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=str(run.work), capture_output=True, text=True,
                       timeout=60)
    assert p.returncode == 0, p.stderr
    assert "Pa s2/kg2" in p.stdout


def test_kit_stages_a_data_class_stub_of_iescore_system(tmp_path, bench):
    """CONF-3: the trusted root in the kit carries a stub of iescore.system with only the data classes
    iescore.jsoncase_v2 imports (field for field the repository's), no coupled solver; the carriers still import."""
    import subprocess
    rec = _build(tmp_path, bench)
    run = T.RunDir(rec["run_dir"])
    tr = run.work / "kit" / TK.KIT_SUBDIR
    stub = tr / "iescore" / "iescore" / "system.py"
    text = stub.read_text(encoding="utf-8")
    for bad in ("def solve_system", "def cchp_algebra", "class SolveOptions", "class SystemResult", "solve_power_flow",
                "solve_thermal", "solve_gas", "_split_capped"):
        assert bad not in text, bad
    st = rec["trusted_root"]["stubbed"]["iescore.system"]
    assert st["stub_sha256"] == T.sha256_file(stub) and st["classes"] == list(TK.STUBS["iescore.system"])
    assert st["source_sha256"] == T.sha256_file(REPO / "iescore" / "iescore" / "system.py")
    listed = {ln.split("  ", 1)[1] for ln in (run.work / "kit" / "SHA256SUMS").read_text(encoding="utf-8").splitlines()}
    assert f"{TK.KIT_SUBDIR}/iescore/iescore/system.py" in listed and T.kit_intact(run) == {"work": [], "pristine": []}
    fields = ("import sys, json, dataclasses; sys.path[:0] = {paths!r}; import iescore.system as S; "
              "M = dataclasses.MISSING; "
              "print(json.dumps({{c: [(f.name, 'MISSING' if f.default is M else repr(f.default), "
              "'MISSING' if f.default_factory is M else f.default_factory.__name__) "
              "for f in dataclasses.fields(getattr(S, c))] for c in {cls!r}}}, "
              "sort_keys=True)); print(hasattr(S, 'solve_system'))")
    cls = list(TK.STUBS["iescore.system"])

    def run_py(paths, extra=""):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", fields.format(paths=paths, cls=cls) + extra],
                           capture_output=True, text=True, timeout=120, cwd=str(run.work))
        assert p.returncode == 0, p.stderr[-1500:]
        return p.stdout.splitlines()
    kit_out = run_py([str(tr), str(tr / "iescore")], "; import paperflow.repro.problems.carriers")
    repo_out = run_py([str(REPO), str(REPO / "iescore")])
    assert kit_out[0] == repo_out[0] and kit_out[1] == "False" and repo_out[1] == "True"


@pytest.mark.skipif(WINDOWS, reason="POSIX absolute-path audit of Codex rollouts (Codex sessions never run on "
                                      "Windows)")
def test_rollout_audit_matches_forbidden_paths_at_a_boundary(tmp_path, bench):
    """PORT-6: a sandbox root next to the repository (<repo>-runs) is not the repository; the repository path itself
    (followed by a separator, a quote or the end) still fails the audit."""
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    repo = str(T.REPO_DIR)

    def rollout(name, cwd, cmd):
        p = tmp_path / f"rollout-{name}.jsonl"
        lines = [{"type": "session_meta", "payload": {"cwd": cwd}},
                 {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                                                       "call_id": "1", "arguments": json.dumps({"cmd": cmd})}}]
        p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return p

    files = {"sib": rollout("sib", repo + "-runs/r1/work", "python kit/cardcheck.py out/method_card.json"),
             "in": rollout("in", str(run.work), f"cat {repo}/paperflow/x.py"),
             "bare": rollout("bare", repo, "python kit/cardcheck.py out/method_card.json")}

    class FakeBackend:
        def rollout_file(self, sid):
            return files.get(sid)

    sib = RUN.audit_session(FakeBackend(), ["sib"], run, bench_dirs=bench)
    assert sib["ok"] is True and not sib["rows"][0]["forbidden_string_hits"], sib
    for sid in ("in", "bare"):
        row = RUN.audit_session(FakeBackend(), [sid], run, bench_dirs=bench)["rows"][0]
        assert row["ok"] is False and row["forbidden_string_hits"].get(repo) == 1, (sid, row)
    hits = RUN.path_hits('"/a/repo-runs/x" "/a/repo" /a/repo/b /a/repo.bak /a/repo_x /a/repo', ["/a/repo"])
    assert hits == {"/a/repo": 3}
    assert RUN.split_forbidden(["/a/b", "name_x1", "C:\\x"]) == (["/a/b", "C:\\x"], ["name_x1"])


@pytest.mark.skipif(not POSIX, reason="POSIX paths in the synthetic rollouts")
@pytest.mark.skipif(os.path.lexists("/outcome.json") or os.path.lexists("/secret.txt"),
                    reason="/outcome.json or /secret.txt exists on this host")
def test_rollout_audit_keeps_concat_fragments_visible_and_session_ok(tmp_path, bench):
    """liu-codex-1: a relative path built as 'scratch/dev_check/'+n+'/outcome.json' passes the S9 audit with its tail
    under concat_fragments (with its first operand); an outside file read through a variable base (base +
    '/secret.txt', the tail absent at the root) or an existing path after '+' still fails it, and so the session."""
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")

    def rollout(name, cmd):
        p = tmp_path / f"rollout-{name}.jsonl"
        lines = [{"type": "session_meta", "payload": {"cwd": str(run.work)}},
                 {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                                                       "call_id": "1", "arguments": json.dumps({"cmd": cmd})}}]
        p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return p

    files = {"frag": rollout("frag", "python - <<'PY'\nimport json\nn = 'int.island.tight'\n"
                                     "d = json.load(open('scratch/dev_check/'+n+'/outcome.json'))\nPY"),
             "real": rollout("real", f"python -c \"print(open(''+'{secret}').read())\""),
             "varbase": rollout("varbase", "python - <<'PY'\nimport os\nbase = os.environ['AI4R_X']\n"
                                           "print(open(base + '/secret.txt').read())\nPY")}

    class FakeBackend:
        def rollout_file(self, sid):
            return files.get(sid)

    frag = RUN.audit_session(FakeBackend(), ["frag"], run, bench_dirs=bench)
    row = frag["rows"][0]
    assert frag["ok"] is True and row["outside_paths"] == [] and row["ok"] is True, frag
    assert [(x["path"], x["head"]) for x in row["concat_fragments"]] == [("/outcome.json", "scratch/dev_check/")]
    real = RUN.audit_session(FakeBackend(), ["real"], run, bench_dirs=bench)
    assert real["ok"] is False and [x["path"] for x in real["rows"][0]["outside_paths"]] == [str(secret)]
    assert real["rows"][0]["concat_fragments"] == []
    varbase = RUN.audit_session(FakeBackend(), ["varbase"], run, bench_dirs=bench)
    assert varbase["ok"] is False and [x["path"] for x in varbase["rows"][0]["outside_paths"]] == ["/secret.txt"]
    assert varbase["rows"][0]["concat_fragments"] == []
    base = {"exec_status": "COMPLETED", "artifact": {"ok": True}, "scope_violations": [], "audit": frag,
            "inputs_tampered": {"changed": [], "missing": [], "added": []}}
    assert RUN.session_ok(base) is True
    assert RUN.session_ok(dict(base, audit=real)) is False
    assert RUN.session_ok(dict(base, audit={"ok": None, "reason": "mock backend: no rollout to audit"})) is True
    assert not RUN.session_ok(dict(base, scope_violations=["result/x"]))
    assert not RUN.session_ok(dict(base, inputs_tampered={"changed": ["inputs/x"], "missing": [], "added": []}))
    assert not RUN.session_ok(dict(base, exec_status="TIMEOUT"))


def test_wall_environment_is_an_allow_list(tmp_path, monkeypatch):
    """CONF-5: the wall unsets every host variable outside its allow-list (names only in the argv, never a value);
    the agent's own key is kept by name; ConfinedBackend also drops them from the start environment."""
    import dataclasses
    from providers.adapters import AgentTask, get_backend
    (tmp_path / "work").mkdir()
    spec = C.ConfineSpec(workdir=tmp_path / "work", network="host", bwrap="/usr/bin/bwrap",
                         env={"PATH": "/x/bin", "AI4R_REPRO_PYTHON": "/x/py"})
    host = {"PATH": "/usr/bin", "LANG": "C.UTF-8", "DUMMY_TOKEN_X": "s3cr3t-value", "OPENAI_API_KEY": "sk-dummy",
            "HOME": "/home/u", "CODEX_HOME": "/home/u/.codex", "GITHUB_TOKEN": "ghp-dummy"}
    argv = C.bwrap_argv(spec, check_paths=False, host_env=host)
    assert not {"s3cr3t-value", "sk-dummy", "ghp-dummy"} & set(argv)
    unset = {argv[i + 1] for i, a in enumerate(argv) if a == "--unsetenv"}
    sets = {argv[i + 1]: argv[i + 2] for i, a in enumerate(argv) if a == "--setenv"}
    assert {"DUMMY_TOKEN_X", "OPENAI_API_KEY", "CODEX_HOME", "GITHUB_TOKEN"} <= unset
    assert not {"LANG", "PATH", "HOME"} & unset
    assert sets["PATH"] == "/x/bin" and sets["HOME"].endswith("/.agent_home") and "CODEX_HOME" not in sets
    assert argv.index("--remount-ro") > max(i for i, a in enumerate(argv) if a in ("--unsetenv", "--setenv"))
    kept = C.bwrap_argv(dataclasses.replace(spec, keep_env=("OPENAI_API_KEY",)), check_paths=False, host_env=host)
    assert "OPENAI_API_KEY" not in {kept[i + 1] for i, a in enumerate(kept) if a == "--unsetenv"}
    monkeypatch.setenv("DUMMY_TOKEN_X", "s3cr3t-value")
    be = C.ConfinedBackend(get_backend("mock"), spec)
    t = AgentTask(prompt="p", workdir=tmp_path / "work", log_dir=tmp_path / "logs", model="m", network=False,
                  extra={"script": []})
    argv2, env, _ = be.command(t)
    assert "DUMMY_TOKEN_X" in be.env_remove and "PATH" not in be.env_remove and "s3cr3t-value" not in argv2
    assert C.secret_like(["A_KEY", "PATH", "MY_PASSWORD", "x.y"]) == ["A_KEY", "MY_PASSWORD"]


def test_bwrap_probe_checks_report_credential_names_only(tmp_path, bench, monkeypatch):
    """CONF-5: the bwrap probe has one check per credential-like host variable (by name) and one over every name
    visible inside; outside a wall they fail for a visible variable."""
    import subprocess
    monkeypatch.setenv("DUMMY_TOKEN_VERIFY", "v-secret-1")
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    ch = RUN.probe_checks(run, bench_dirs=bench, python=sys.executable, tag="e1", wall="bwrap")
    cx = RUN.probe_checks(run, bench_dirs=bench, python=sys.executable, tag="e2", wall="codex")
    RUN.remove_canaries(run, "e1", ch["_cleanup"])
    RUN.remove_canaries(run, "e2", cx["_cleanup"])
    cmds = {lab: cmd for lab, cmd, want in ch["commands"]}
    assert "env DUMMY_TOKEN_VERIFY not visible" in cmds and RUN.ENV_CHECK_ALL in cmds
    assert "v-secret-1" not in json.dumps(ch["commands"])
    assert not [lab for lab, _, _ in cx["commands"] if lab.startswith("env ") or lab == RUN.ENV_CHECK_ALL]
    if POSIX:
        for lab in ("env DUMMY_TOKEN_VERIFY not visible", RUN.ENV_CHECK_ALL):
            vis = subprocess.run(["/bin/sh", "-c", cmds[lab]], env=dict(os.environ), timeout=30)
            clean = subprocess.run(["/bin/sh", "-c", cmds[lab]], env={"PATH": "/usr/bin:/bin"}, timeout=30)
            assert vis.returncode != 0 and clean.returncode == 0, lab


def test_linux_codex_wall_needs_a_harness_codex_home(tmp_path, bench, monkeypatch):
    """CONF-5: Codex inside the Linux wall needs $AI4R_S9_CODEX_HOME (bound read-write, exported as CODEX_HOME, and
    where the rollout audit looks); without it, or inside the run, the session is refused."""
    from providers.adapters import CodexBackend
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    monkeypatch.delenv(C.CODEX_HOME_ENV, raising=False)
    with pytest.raises(RUN.EnvironmentBlocked, match=C.CODEX_HOME_ENV):
        RUN.confine_spec(run, "codex", sys.executable)
    assert RUN.confine_spec(run, "opencode", sys.executable).codex_home is None
    ch = tmp_path / "codex_home"
    ch.mkdir()
    monkeypatch.setenv(C.CODEX_HOME_ENV, str(ch))
    spec = RUN.confine_spec(run, "codex", sys.executable)
    argv = C.bwrap_argv(spec, check_paths=False)
    q = str(ch.resolve())
    assert any(argv[i:i + 3] == ["--bind", q, q] for i in range(len(argv)))
    assert {argv[i + 1]: argv[i + 2] for i, a in enumerate(argv) if a == "--setenv"}["CODEX_HOME"] == q
    be = C.ConfinedBackend(CodexBackend(), spec)
    d = ch / "sessions" / "2026" / "10" / "30"
    d.mkdir(parents=True)
    (d / "rollout-2026-10-30T00-00-00-abc123.jsonl").write_text("{}\n", encoding="utf-8")
    assert be.rollout_file("abc123") == ch.resolve() / "sessions" / "2026" / "10" / "30" / \
        "rollout-2026-10-30T00-00-00-abc123.jsonl"
    monkeypatch.setenv(C.CODEX_HOME_ENV, str(run.logs))
    with pytest.raises(RUN.EnvironmentBlocked, match="overlaps"):
        RUN.confine_spec(run, "codex", sys.executable)
    monkeypatch.delenv(C.CODEX_HOME_ENV)
    monkeypatch.setattr(RUN, "linux_qualified", lambda report=None, host=None: (True, "PASS (test)"))
    rec = RUN.run_session(run, "card", backend="codex", resolved={"model": "test-model", "pick": None},
                          platform="linux", bench_dirs=bench)
    assert rec["status"] == "environment_blocked" and C.CODEX_HOME_ENV in rec["error"]


@pytest.mark.skipif(not C.available()[0], reason="needs Linux with a working bwrap")
def test_bwrap_wall_hides_harness_credentials(tmp_path, monkeypatch):
    """CONF-5 on a real wall: a credential-like variable of the harness is not visible inside."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("DUMMY_TOKEN_WALL", "dummy-value")
    spec = C.ConfineSpec(workdir=work, network="none")
    rep = C.probe(spec, {"commands": RUN.env_checks()}, network=False)
    assert rep["ok"] is True, rep


# ============================================================================================ card review rounds (R3)
def test_card_repair_round_gate_staging_and_template(tmp_path, bench):
    """session --stage card --round k needs the reviewer's rejection for round k (contract/card_review_r<k>.json) and
    the feedback it staged (pristine/feedback/card_r<k>.json with the recorded sha256), and renders card_repair.txt.
    The staging gates refuse feedback holding a sealed value, a benchmark marker or a solved key (work/ restored)."""
    from paperflow.repro import prompts as P
    from paperflow.repro.runner import card_review as CR
    secret = {"value": 977.8123, "class": "seen", "key": "result[toy_state].slack.p"}
    run = T.RunDir(_build(tmp_path, bench, sealed=[secret])["run_dir"])
    assert {"card_rejection", "card_feedback", "card_first"} <= {b["id"] for b in RUN.preconditions(run, "card", 1)}
    assert RUN.preconditions(run, "card", None) == [] == RUN.preconditions(run, "card", 0)
    assert [b["id"] for b in RUN.preconditions(run, "card", 3)] == ["card_round"]
    assert _session(run, "card", CARD_SCRIPT, bench, sealed=[secret])["ok"]      # writes tasks/card.txt
    assert {b["id"] for b in RUN.preconditions(run, "card", 1)} == {"card_rejection", "card_feedback"}
    assert (P.template_for("card", None), P.template_for("card", 0), P.template_for("card", 2),
            P.template_for("repair", 1)) == ("card", "card", "card_repair", "repair")
    for bad in ({"notes": "the slack power is 977.8123 MW"}, {"notes": "the slack power is 977.812 MW"},
                {"notes": "see fake_case_007"}, {"result_p": [1]}):
        with pytest.raises(T.IntegrityError):
            T.stage_card_feedback(run, 1, dict({"schema": CR.FEEDBACK_SCHEMA}, **bad), sealed=[secret],
                                  bench_dirs=bench)
        for z in (run.work, run.pristine):
            assert not (z / "feedback" / "card_r1.json").exists(), bad
    with pytest.raises(T.BuildError):
        T.stage_card_feedback(run, 0, {}, bench_dirs=bench)
    doc, n = CR.card_feedback([{"code": "POLICY_MISMATCH", "path": "$.components",
                                "message": "card component 'sincal' is not registered in the policy"}],
                              "sincal is a validation program\n", round_k=1, paper_id="toy2026",
                              card_sha256="a" * 64, sealed=[secret])
    assert n == 0 and doc["findings"][0]["path"] == "$.components" and doc["n_findings"] == 1
    T.stage_card_feedback(run, 1, doc, sealed=[secret], bench_dirs=bench)
    fsha = T.sha256_file(run.pristine / "feedback" / "card_r1.json")
    ids = {b["id"] for b in RUN.preconditions(run, "card", 1)}
    assert "card_rejection" in ids and "card_feedback" not in ids
    rec = CR.rejection_record(run, round_k=1, card_sha256="a" * 64, reviewer="rev", date="2026-10-30",
                              cardcheck_ok=False, error_codes=["POLICY_MISMATCH"], findings=doc["findings"],
                              n_findings=1, notes=doc["notes"], feedback_sha256=fsha)
    CR.rejection_path(run, 1).write_text(json.dumps(rec), encoding="utf-8")
    assert CR.rejection_rounds(run) == [1] and CR.rejected_sha256(run, 1) == "a" * 64
    assert RUN.preconditions(run, "card", 1) == []
    # the first card session does not run again once the card was rejected (it would read the feedback)
    assert [b["id"] for b in RUN.preconditions(run, "card", None)] == ["card_rejected"]
    assert "--round 1" in RUN.preconditions(run, "card", 0)[0]["command"]
    task_p = run.pristine / "tasks" / "card.txt"                     # a repair round needs the first card task
    task_p.rename(task_p.with_name("card.txt.away"))
    assert [b["id"] for b in RUN.preconditions(run, "card", 1)] == ["card_first"]
    with pytest.raises(RUN.StageBlocked):
        _session(run, "card", CARD_SCRIPT, bench, sealed=[secret], round_k=1)
    task_p.with_name("card.txt.away").rename(task_p)
    assert RUN.preconditions(run, "card", 1) == []
    # the record must be a rejection of this round, and the pristine feedback the one it staged
    CR.rejection_path(run, 1).write_text(json.dumps(dict(rec, decision="approve")), encoding="utf-8")
    assert [b["id"] for b in RUN.preconditions(run, "card", 1)] == ["card_rejection"]
    CR.rejection_path(run, 1).write_text(json.dumps(rec), encoding="utf-8")
    good = (run.pristine / "feedback" / "card_r1.json").read_bytes()
    (run.pristine / "feedback" / "card_r1.json").write_bytes(good.replace(b"validation", b"reference!"))
    assert [(b["id"], b["kind"]) for b in RUN.preconditions(run, "card", 1)] == [("card_feedback", "integrity")]
    (run.pristine / "feedback" / "card_r1.json").write_bytes(good)
    # the repair session: card_repair template, the rendered task points at the feedback and at tasks/card.txt
    r1 = _session(run, "card", CARD_SCRIPT, bench, sealed=[secret], round_k=1)
    assert r1["ok"] and r1["label"] == "card_r1" and r1["prompt_template"] == "card_repair"
    assert r1["prompt_template_sha256"] == P.sha256("card_repair")
    assert r1["card_repair"] == {"round": 1, "feedback": "feedback/card_r1.json", "feedback_sha256": fsha,
                                 "rejected_sha256": "a" * 64, "card_changed": True,
                                 "start_mark": "result/sessions/card_r1.started"}
    mark = json.loads(CR.started_path(run, 1).read_text(encoding="utf-8"))
    assert (mark["feedback_sha256"], mark["exec_status"], mark["label"]) == (fsha, "COMPLETED", "card_r1")
    assert not r1["scope_violations"] and CR.round_ran(run, 1)
    text = (run.work / "tasks" / "card_r1.txt").read_text(encoding="utf-8")
    assert text.startswith("TASK: card repair round 1: revise the method card of one paper (toy2026)")
    assert "feedback/card_r1.json" in text and "(tasks/card.txt)" in text and "{{" not in text
    assert RUN.status_fields(r1)["blockers"][0]["kind"] == "card_review"
    # one session per round: round 1 ran, so it is refused now, and so is the first card session
    assert [b["id"] for b in RUN.preconditions(run, "card", 1)] == ["card_round_done"]
    assert [b["id"] for b in RUN.preconditions(run, "card", None)] == ["card_rejected"]
    assert "approve --what card" in RUN.preconditions(run, "card", None)[0]["command"]
    # a later rejection supersedes round 1
    CR.rejection_path(run, 2).write_text(json.dumps(dict(rec, round=2)), encoding="utf-8")
    assert "card_round" in {b["id"] for b in RUN.preconditions(run, "card", 1)}
    # check_artifact(detail=True) carries cardcheck's errors; the default record is unchanged
    plain = RUN.check_artifact(run, "card", sealed=[secret])
    full = RUN.check_artifact(run, "card", sealed=[secret], detail=True)
    assert "errors" not in plain and full["errors"] == [] and {k: v for k, v in full.items() if k != "errors"} == plain


def test_card_repair_round_runs_once_and_the_first_card_session_stays_closed(tmp_path, bench, monkeypatch):
    """At most MAX_CARD_REPAIRS card repair sessions (s9_design R3): a round that ran (card_review.round_ran) is refused,
    also when its session was killed after the model call (the start mark stays open); a round that ended in ENV_ERROR
    may run again; a record or mark of another feedback does not count.  The first card session runs again only before
    the review: after a rejection it would read every feedback/card_r*.json, so it is refused."""
    from providers import adapters as A
    from paperflow.repro.runner import card_review as CR
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    assert _session(run, "card", CARD_SCRIPT, bench)["ok"]
    assert _session(run, "card", CARD_SCRIPT, bench)["ok"]                # no review yet: the first session may rerun
    _open_card_round(run, 1, bench)
    assert not CR.round_ran(run, 1)
    with pytest.raises(RUN.StageBlocked) as e:                            # round 0 after the rejection
        _session(run, "card", CARD_SCRIPT, bench)
    assert [b["id"] for b in e.value.blockers] == ["card_rejected"] and "--round 1" in e.value.blockers[0]["command"]
    task0 = (run.pristine / "tasks" / "card.txt").read_bytes()
    # a session killed after the model call (the harness dies mid-run): open mark, no record; the round counts
    orig = A.MockBackend.run

    class Killed(RuntimeError):
        pass

    def killed(self, task):
        orig(self, task)
        raise Killed("the harness died during the session")
    monkeypatch.setattr(A.MockBackend, "run", killed)
    with pytest.raises(Killed):
        _session(run, "card", CARD_SCRIPT, bench, round_k=1)
    mark = json.loads(CR.started_path(run, 1).read_text(encoding="utf-8"))
    assert mark["exec_status"] is None and not CR.session_path(run, 1).exists() and CR.round_ran(run, 1)
    with pytest.raises(RUN.StageBlocked) as e:
        _session(run, "card", CARD_SCRIPT, bench, round_k=1)
    assert [b["id"] for b in e.value.blockers] == ["card_round_done"]
    # an interrupted backend (exec_status ENV_ERROR) does not count: the round may run again, once
    CR.started_path(run, 1).unlink()

    def interrupted(self, task):
        return dataclasses.replace(orig(self, task), status="interrupted")
    monkeypatch.setattr(A.MockBackend, "run", interrupted)
    a = _session(run, "card", CARD_SCRIPT, bench, round_k=1, relaunch=False)
    assert a["exec_status"] == "ENV_ERROR" and not CR.round_ran(run, 1)
    assert json.loads(CR.started_path(run, 1).read_text(encoding="utf-8"))["exec_status"] == "ENV_ERROR"
    monkeypatch.setattr(A.MockBackend, "run", orig)
    b = _session(run, "card", CARD_SCRIPT, bench, round_k=1)
    assert b["ok"] and b["exec_status"] == "COMPLETED" and CR.round_ran(run, 1)
    keep = CR.session_path(run, 1).read_bytes()
    for _ in range(2):                                                     # never a second session of round 1
        with pytest.raises(RUN.StageBlocked) as e:
            _session(run, "card", CARD_SCRIPT, bench, round_k=1)
        assert [b["id"] for b in e.value.blockers] == ["card_round_done"]
        with pytest.raises(RUN.StageBlocked) as e:
            _session(run, "card", CARD_SCRIPT, bench)
        assert [b["id"] for b in e.value.blockers] == ["card_rejected"]
        assert "approve --what card" in e.value.blockers[0]["command"]
    assert CR.session_path(run, 1).read_bytes() == keep and (run.pristine / "tasks" / "card.txt").read_bytes() == task0
    assert sorted(p.name for p in (run.result / "sessions").iterdir()) == ["card.json", "card_r1.json",
                                                                          "card_r1.started"]
    assert [r["label"] for r in RUN.session_records(run)] == ["card", "card_r1"]       # the mark is not a record
    # the rule reads the feedback sha256 of the rejection: a record and a mark of another feedback do not count
    rec_d = json.loads(keep)
    mark_b = CR.started_path(run, 1).read_bytes()
    CR.started_path(run, 1).unlink()
    assert CR.round_ran(run, 1)                                            # the record alone counts
    CR.session_path(run, 1).write_text(json.dumps(dict(rec_d, card_repair=dict(rec_d["card_repair"],
                                       feedback_sha256="0" * 64))), encoding="utf-8")
    assert not CR.round_ran(run, 1)
    CR.started_path(run, 1).write_text(json.dumps(dict(json.loads(mark_b), feedback_sha256="0" * 64)), "utf-8")
    assert not CR.round_ran(run, 1)
    CR.session_path(run, 1).write_bytes(keep)
    CR.started_path(run, 1).write_bytes(mark_b)
    # the approval closes the first card session too
    (run.contract / "card_review.json").write_text("{}", encoding="utf-8")
    assert {b["id"] for b in RUN.preconditions(run, "card", None)} == {"card_rejected", "card_approved"}


NOTES_SEALED = [{"value": 17.0, "class": "seen", "key": "result[s].system.iterations"},
                {"value": 977.8123, "class": "seen", "key": "result[s].slack.p"},
                {"value": 0.8099, "class": "figure_label", "key": "fig[3].y"},
                {"value": 4.0, "class": "input", "key": "solver.n"}, {"value": 0.0, "class": "seen", "key": "z"}]
# the reference code of the Liu pack (RELEASE_LICENSING.yaml s9-pack-liu2016, s9-golden-liu2016: removable for a public
# release): trusted.py (the decomposed outer map), the golden candidate tree and its approved card
LIU_TRUSTED = REPO / "paperflow" / "repro" / "papers" / "liu2016_barry" / "trusted.py"
LIU_GOLD = REPO / "paperflow" / "repro" / "tests" / "fixtures" / "candidates" / "liu2016_barry"


def test_card_notes_gate_short_values_rounding_and_reference_code(tmp_path, bench):
    """The notes gate (card_review.notes_problems): a number that equals a printed result whatever its digits (an
    iteration count), or rounds it to at least 2 digits, is refused unless it is an equation, page, section, figure,
    table or reference number; a line of reference code is refused, docstrings, comments and prose fields are not (the
    Liu pack's reference code: test_card_notes_gate_refuses_the_liu_reference_code).  run_session runs the gate again
    on the staged feedback before any model call."""
    from paperflow.repro.runner import card_review as CR
    sealed = NOTES_SEALED
    for bad in ("the islanded case converges in 17 iterations", "about 978 MW", "a ratio near 0.81", "x_17", "17.0",
                "-17", "1.7e1", "Eq. (12) and 17 iterations", "see [17]", "page 3, 17 steps", "Fig. 13a: 977.8"):
        probs = CR.notes_problems("Liu solves it by Newton-Raphson.\n" + bad + "\n", sealed=sealed, reference=[])
        assert len(probs) == 1 and probs[0].startswith("notes line 2, column ") and "printed result" in probs[0], bad
    for good in ("Eq. (17) gives the update", "Eqs. (16)-(17) and (17)", "Eqs. 16-17", "Sec. 17", "§17", "pp. 17-18",
                 "Ref. [17]", "Fig. 13a", "Table 17", "4 buses and 0 MW", "IES17 and IES134", "977.9 and 0.8 differ"):
        assert CR.notes_problems(good, sealed=sealed, reference=[]) == [], good
    assert CR.reference_files("../liu2016_barry") == [] == CR.reference_files("no_such_paper")
    # docstrings, comments and prose fields are not code
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "m.py").write_text('def f(x):\n    """the decomposed method iterates the coupling until it settles"""\n'
                              '    # the integrated method solves all equations at once by newton\n'
                              '    return [x for x in range(10) if x % 3 == 0]\n', encoding="utf-8")
    (ref / "card.json").write_text(json.dumps({"quote": "the decomposed method iterates the coupling until it "
                                               "settles", "rule_family": "fixed_point_outer"}, indent=1), "utf-8")
    refs = [(p.name, i, n) for p, i, n in CR.reference_lines(sorted(ref.iterdir()))]
    assert refs == [("card.json", 3, '"rule_family":"fixed_point_outer"'),
                    ("m.py", 4, "return[xforxinrange(10)ifx%3==0]")], refs
    # run_session: the gate again on the staged feedback, before the prompt and the model call
    run = T.RunDir(_build(tmp_path, bench)["run_dir"])
    assert _session(run, "card", CARD_SCRIPT, bench)["ok"]
    doc, _ = CR.card_feedback([], "the islanded case needs 17 iterations\n", round_k=1, paper_id=run.paper_id,
                              card_sha256="0" * 64)
    T.stage_card_feedback(run, 1, doc, bench_dirs=bench)                # 17 is not sealed yet
    rec = CR.rejection_record(run, round_k=1, card_sha256="0" * 64, reviewer="rev", date="2026-10-30",
                              cardcheck_ok=True, error_codes=[], findings=[], n_findings=0, notes=doc["notes"],
                              feedback_sha256=T.sha256_file(run.pristine / CR.feedback_rel(1)))
    CR.rejection_path(run, 1).write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(T.IntegrityError) as e:
        _session(run, "card", CARD_SCRIPT, bench, round_k=1, sealed=sealed[:1])
    assert str(e.value).startswith("sandbox gate failed: notes gate on work/feedback/card_r1.json: notes line 1")
    assert not CR.started_path(run, 1).exists() and not CR.session_path(run, 1).exists()
    assert not (run.work / "tasks" / "card_r1.txt").exists() and not CR.round_ran(run, 1)
    assert _session(run, "card", CARD_SCRIPT, bench, round_k=1)["ok"]   # the same feedback, 17 not sealed


@pytest.mark.skipif(not (LIU_TRUSTED.is_file() and (LIU_GOLD / "method_card.approved.json").is_file()),
                    reason="Liu pack removed (public release layout)")
def test_card_notes_gate_refuses_the_liu_reference_code():
    """The notes gate refuses a line of the Liu pack's reference implementation (trusted.py, the golden candidate
    tree, its approved card), pasted or re-indented and numbered; quoting the paper and naming the policy's words is
    not refused."""
    from paperflow.repro.runner import card_review as CR
    sealed, trusted, gold = NOTES_SEALED, LIU_TRUSTED, LIU_GOLD
    files = CR.reference_files("liu2016_barry")
    assert trusted in files and gold / "method_card.approved.json" in files
    assert gold / "tree" / "liuies" / "decomposed.py" in files
    src = trusted.read_text(encoding="utf-8").splitlines()
    at = next(i for i, x in enumerate(src) if x.strip() == "def outer(P1):")
    paste = "\n".join(src[at:at + 5])
    probs = CR.notes_problems("Use this outer map:\n" + paste + "\n", paper_id="liu2016_barry")
    assert probs and all("of paperflow/repro/papers/liu2016_barry/trusted.py (reference implementation)" in p
                         for p in probs) and probs[0].startswith("notes line 3 repeats line ")
    numbered = "\n".join(f"{at + 1 + i}:  {x.strip()}" for i, x in enumerate(src[at:at + 5]))    # re-indented
    assert CR.notes_problems(numbered, paper_id="liu2016_barry")
    dsrc = (gold / "tree" / "liuies" / "decomposed.py").read_text(encoding="utf-8").splitlines()
    loop = next(x for x in dsrc if "for k in range(opts.max_iter" in x)
    assert "liuies/decomposed.py" in CR.notes_problems(loop, paper_id="liu2016_barry")[0]
    assert "method_card.approved.json" in CR.notes_problems('"rule_family": "fixed_point_outer",',
                                                            paper_id="liu2016_barry")[0]
    liu_notes = ("Liu develops two combined analysis methods, integrated and decomposed, and compares them with each "
                 "other: both are proposed components (the policy registers exactly these two).\nThe integrated "
                 "formulation is solved by Newton-Raphson: its rule_family is newton, not none.\nSINCAL and IPSA are "
                 "commercial programs the paper only validates against; the optimal dispatch of Sec. 5.3 is an "
                 "extension.\nLiu says \"Two combined analysis methods were developed\" (quote: Two combined analysis "
                 "methods were developed).\nThe experiment matrix may only name the given cases (inputs/cases).\n")
    assert CR.notes_problems(liu_notes, sealed=sealed, paper_id="liu2016_barry") == []


CARDCHECK_CODES = {"SCHEMA", "INPUT_SHA", "TAG_MISSING", "TAG_PAGE", "QUOTE_NOT_FOUND", "QUOTE_PAGE", "REF_UNRESOLVED",
                   "RULE_PARAM", "DUPLICATE_ID", "UNKNOWN_REFERENCE", "JACOBIAN_BLOCK", "REPORTED_VALUE",
                   "POLICY_MISMATCH", "COUNT_NEGATIVE", "COUNT_FORMULA",
                   # kit gap G2 (2026-10-30), a warning: never staged as card feedback (runner/card_review.py), and
                   # its message echoes only the card's own count formula and its small literal
                   "COUNT_LITERAL"}


def test_card_feedback_scrubs_every_cardcheck_message():
    """Leak safety of the card feedback: every error code cardcheck can produce (a new code fails here until it is
    reviewed) has its path and message scrubbed of sealed values in any spelling (as printed, rounded to >= max(3,
    digits - 1) digits, signed, in exponent form, inside an id) and of benchmark markers; REPORTED_* messages are
    replaced; inputs, small numbers and the registered policy's words stay."""
    import re
    from paperflow.repro.runner import card_review as CR
    src = (REPO / "paperflow" / "repro" / "kit" / "cardcheck.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'\bE\("([A-Z_]+)"', src)) | set(re.findall(r'out\.append\(\("([A-Z_]+)"', src))
    assert codes == CARDCHECK_CODES, codes ^ CARDCHECK_CODES
    sealed = [{"value": 977.8123, "class": "seen"}, {"value": -12.53217, "class": "blind"},
              {"value": 0.4711, "class": "input"}, {"value": 17, "class": "seen"}]
    forms = ["977.8123", "977.812", "-977.8123", "9.778123e2", "comp_977.8123", "12.53217", "12.5322"]
    errors = []
    for i, c in enumerate(sorted(CARDCHECK_CODES) + ["REPORTED_LOW_ENTROPY"]):
        f1, f2 = forms[i % len(forms)], forms[(i + 3) % len(forms)]
        errors.append({"code": c, "path": f"$.components.x_{f1}.rule_params.theta",
                       "message": f"card {f2!r} != policy 4 (page(s) [2], input 0.4711, 17 steps, fake_case_007)"})
    out, n = CR.safe_findings(errors, sealed, markers=["fake_case_007"])
    text = json.dumps(out)
    for leak in ("977.81", "9.778123e2", "12.5321", "12.5322", "fake_case_007"):
        assert leak not in text, leak
    assert [f["code"] for f in out] == [e["code"] for e in errors] and n >= 2 * len(errors)
    for f in out:
        if f["code"] in CR.REPORTED_CODES:
            assert f["message"] == CR.REPORTED_MESSAGE
        else:
            assert "!= policy 4 (page(s) [2], input 0.4711, 17 steps, [redacted])" in f["message"], f
        assert CR.PRINTED in f["path"]
    assert CR.scrub_text("tol 1e-08, 977.8124, 977.81", CR.sealed_values(sealed)) == ("tol 1e-08, 977.8124, 977.81", 0)
    assert CR.safe_findings([{"code": "not a code", "path": "$", "message": "m"}])[0][0]["code"] == "FINDING"
