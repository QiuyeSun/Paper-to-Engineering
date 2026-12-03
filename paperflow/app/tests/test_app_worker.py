"""T6 interface: the worker on a stand-in checkout (a fake `python -m paperflow.repro` whose behaviour a control
directory sets per command): step results from exit codes and status.json, failure reasons, retry from the failed
step, human decisions through `approve`, refused approvals, cancel, timeout, interrupted steps, repair rounds."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from paperflow.app import jobqueue as Q
from paperflow.app import paths as PA
from paperflow.app import plans as P
from paperflow.app.worker import Worker

# the worker runs agent, evaluation, reveal and migration steps only inside a sandbox (bwrap / macOS); on Windows it
# refuses them by design (worker.CONFINED), so these step-running tests do not apply there
pytestmark = pytest.mark.skipif(os.name == "nt", reason="sandboxed steps are refused on Windows by design")

FAKE_CLI = r'''
import json, os, sys, time
from pathlib import Path
a = sys.argv[1:]
cmd = a[0]
def opt(n, d=None):
    return a[a.index(n) + 1] if n in a else d
root, run = Path(opt("--root")), opt("--run") or opt("--run-id")
ctl = Path(os.environ["FAKE_CTL"])
mf = ctl / (cmd + ".mode")
mode = mf.read_text().strip() if mf.exists() else "ok"
with open(ctl / "calls.jsonl", "a") as f:
    f.write(json.dumps(a) + "\n")
def status(state, msg, blockers=()):
    d = root / run / "result"
    d.mkdir(parents=True, exist_ok=True)
    (d / "status.json").write_text(json.dumps({"stage": cmd, "state": state, "message": msg,
        "blockers": list(blockers), "updated": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())}))
if mode == "once_env":
    flag = ctl / (cmd + ".flag")
    mode = "ok" if flag.exists() else "env"
    flag.write_text("1")
if mode == "ok":
    status("passed", cmd + " ok"); print(json.dumps({"run_id": run, "validation_status": "PASS"})); sys.exit(0)
if mode == "env":
    status("blocked", "no seeds", [{"id": "metamorphic_seeds", "kind": "environment", "message": "seeds missing"}])
    print(json.dumps({"error": "no metamorphic seeds: AI4R_S9_SEALED is unset"})); sys.exit(4)
if mode == "blocked":
    status("blocked", "built with holes", [{"id": "incomplete_s1", "kind": "figure_sheet", "message": "s1: a; b"}])
    print(json.dumps({"run_id": run})); sys.exit(0)
if mode == "refuse":
    status("blocked", "cardcheck findings", [{"id": "card_review", "kind": "card_review", "message": "findings"}])
    print(json.dumps({"error": "cardcheck findings ['QUOTE_NOT_FOUND']"})); sys.exit(3)
if mode == "sleep":
    time.sleep(30); sys.exit(0)
sys.exit(9)
'''


@pytest.fixture
def env(tmp_path, monkeypatch):
    co = tmp_path / "checkout"
    (co / "paperflow" / "repro").mkdir(parents=True)
    (co / "paperflow" / "__init__.py").write_text("")
    (co / "paperflow" / "repro" / "__init__.py").write_text("")
    (co / "paperflow" / "repro" / "cli.py").write_text("")
    (co / "paperflow" / "repro" / "__main__.py").write_text(FAKE_CLI)
    ctl = tmp_path / "ctl"
    ctl.mkdir()
    monkeypatch.setenv("FAKE_CTL", str(ctl))
    root = PA.Root(tmp_path / "root", co)
    w = Worker(root, co, poll=0.05, log=lambda *a: None)
    return root, w, ctl


def mode(ctl, cmd, m):
    (ctl / f"{cmd}.mode").write_text(m)


def calls(ctl):
    p = ctl / "calls.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def make_job(root, steps, jid="j1", run="run-1"):
    job = Q.create_job(root, "repro", "test", {"backend": "mock"}, steps, job_id=jid)
    job["ctx"] = {"run": run, "run_base": run, "paper_id": "toy"}
    Q.save_job(root, job)
    return job


def drain(w, n=20):
    for _ in range(n):
        w.handle_requests()
        if not w.step_once():
            break


def test_a_failed_step_shows_its_reason_and_a_retry_resumes_from_it(env):
    root, w, ctl = env
    make_job(root, [P.repro("build", "--run-id", "{run}", label="B", name="build", run_arg=False),
                    P.repro("evaluate", label="E", name="evaluate"),
                    P.repro("select", label="S", name="select")])
    mode(ctl, "evaluate", "once_env")
    drain(w)
    job = Q.load_job(root, "j1")
    st = {s["name"]: s for s in job["steps"]}
    assert st["build"]["state"] == "passed" and st["evaluate"]["state"] == "failed" and job["state"] == "failed"
    assert "退出码 4" in st["evaluate"]["message"] and "AI4R_S9_SEALED" in st["evaluate"]["message"]
    assert st["evaluate"]["blockers"][0]["id"] == "metamorphic_seeds" and st["select"]["state"] == "pending"
    assert [c[0] for c in calls(ctl)] == ["build", "evaluate"]          # select never ran after the failure
    Q.submit(root, "retry", job_id="j1", step="evaluate")
    drain(w)
    job = Q.load_job(root, "j1")
    assert job["state"] == "done" and [c[0] for c in calls(ctl)] == ["build", "evaluate", "evaluate", "select"]
    ev = next(s for s in job["steps"] if s["name"] == "evaluate")
    assert [a["rc"] for a in ev["attempts"]] == [4, 0] and Path(ev["attempts"][0]["err"]).is_file()
    assert all("--root" in c and str(root.runs) in c for c in calls(ctl))


def test_stop_if_blocked_and_the_build_run_id_of_a_retry(env):
    root, w, ctl = env
    make_job(root, [P.repro("build", "--run-id", "{run}", label="B", name="build", run_arg=False,
                            stop_if_blocked=True), P.repro("probe", label="P", name="probe")])
    mode(ctl, "build", "blocked")
    drain(w)
    job = Q.load_job(root, "j1")
    b = job["steps"][0]
    assert b["state"] == "blocked" and b["blockers"][0]["id"] == "incomplete_s1" and job["steps"][1]["state"] == "pending"
    mode(ctl, "build", "ok")
    Q.submit(root, "retry", job_id="j1", step="build")
    drain(w)
    job = Q.load_job(root, "j1")
    assert job["state"] == "done" and job["ctx"]["run"] == "run-1-a2"      # a rebuild gets a fresh run id
    assert calls(ctl)[-1][-1] == "run-1-a2"


def test_human_steps_wait_record_the_reviewer_and_survive_a_refusal(env):
    root, w, ctl = env
    make_job(root, [P.human("approve_card", "card", "card"), P.repro("impl", label="I", name="impl")])
    drain(w)
    job = Q.load_job(root, "j1")
    assert job["state"] == "waiting" and job["steps"][0]["state"] == "waiting"
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="codex", decision={"choice": "approve"})
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="Wang Yifan", decision={"choice": "maybe"})
    drain(w)
    errs = [r["error"] for r in Q.handled_requests(root)]
    assert any("审阅人" in e for e in errs) and any("choice must be" in e for e in errs) and not calls(ctl)
    mode(ctl, "approve", "refuse")
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="Wang Yifan", decision={"choice": "approve"})
    drain(w)
    job = Q.load_job(root, "j1")
    s = job["steps"][0]
    assert s["state"] == "waiting" and "decision" not in s and "QUOTE_NOT_FOUND" in s["message"]
    assert s["attempts"][-1]["refused"] is True and s["attempts"][-1]["decision"]["reviewer"] == "Wang Yifan"
    mode(ctl, "approve", "ok")
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="Wang Yifan",
             decision={"choice": "approve_with_findings"})
    drain(w)
    job = Q.load_job(root, "j1")
    s = job["steps"][0]
    assert job["state"] == "done" and s["decision"]["reviewer"] == "Wang Yifan" and s["decision"]["decided_utc"]
    ap = [c for c in calls(ctl) if c[0] == "approve"][-1]
    assert ap[:5] == ["approve", "--what", "card", "--reviewer", "Wang Yifan"] and "--accept-findings" in ap
    assert ap[ap.index("--date") + 1] == s["decision"]["decided_utc"][:10]


def test_a_card_rejection_needs_notes_and_adds_a_card_repair_round(env):
    root, w, ctl = env
    make_job(root, [P.human("approve_card", "card", "card"), P.repro("impl", label="I", name="impl")])
    drain(w)
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="Wang Yifan", decision={"choice": "reject"})
    drain(w)
    assert "退回方法卡需要写明理由" in Q.handled_requests(root)[0]["error"]
    Q.submit(root, "decide", job_id="j1", step="approve_card", reviewer="Wang Yifan",
             decision={"choice": "reject", "notes": "anchor of component 2 is on the wrong page"})
    w.handle_requests()
    w.step_once()
    job = Q.load_job(root, "j1")
    names = [s["name"] for s in job["steps"]]
    assert names[:4] == ["approve_card", "mock_card_r1", "card_r1", "approve_card_r1"]
    ap = [c for c in calls(ctl) if c[0] == "approve"][-1]
    notes = Path(ap[ap.index("--notes") + 1])
    assert "--decision" in ap and notes.read_text() == "anchor of component 2 is on the wrong page"


def test_cancel_and_timeout_kill_the_running_step(env):
    root, w, ctl = env
    make_job(root, [P.repro("evaluate", label="E", name="evaluate")])
    mode(ctl, "evaluate", "sleep")
    Q.submit(root, "cancel", job_id="j1")
    w.step_once()                                       # the request is still queued: the running step sees it
    job = Q.load_job(root, "j1")
    assert job["steps"][0]["state"] == "failed" and job["steps"][0]["message"] == "已取消"
    w.handle_requests()
    assert Q.load_job(root, "j1")["state"] == "cancelled" and w.runnable() is None
    make_job(root, [P.repro("evaluate", label="E", name="evaluate", timeout=0.3)], jid="j2", run="run-2")
    w.step_once()
    s = Q.load_job(root, "j2")["steps"][0]
    assert s["state"] == "failed" and s["message"].startswith("超时")


def test_a_step_left_running_by_a_dead_worker_becomes_interrupted(env):
    root, w, ctl = env
    job = make_job(root, [P.repro("evaluate", label="E", name="evaluate")])
    job["steps"][0].update(state="running", attempts=[{"started": "2026-01-01T00:00:00Z", "pid": 999999}])
    Q.save_job(root, job)
    w.recover()
    job = Q.load_job(root, "j1")
    assert job["state"] == "interrupted" and "中断" in job["steps"][0]["message"]
    Q.submit(root, "retry", job_id="j1", step="evaluate")
    drain(w)
    assert Q.load_job(root, "j1")["state"] == "done"


def test_extend_adds_a_repair_round_only_after_a_failed_selection(env):
    root, w, ctl = env
    make_job(root, [P.repro("select", label="S", name="select"), P.repro("reveal", label="R", name="reveal")])
    Q.submit(root, "extend", job_id="j1", what="repair")
    w.handle_requests()
    assert "修复轮只能" in Q.handled_requests(root)[0]["error"]
    mode(ctl, "select", "refuse")
    w.step_once()
    Q.submit(root, "extend", job_id="j1", what="repair")
    w.handle_requests()
    names = [s["name"] for s in Q.load_job(root, "j1")["steps"]]
    assert names == ["select", "mock_repair_r1", "repair_r1", "freeze_r1", "evaluate_r1", "select_r1", "reveal"]
    assert Q.load_job(root, "j1")["steps"][0]["state"] == "skipped"


def test_argv_placeholders_and_optional_items(env):
    root, w, ctl = env
    job = make_job(root, [P.repro("build", "--run-id", "{run}", {"opt": ["--paper-dir", "{blind_dir}"]},
                                  label="B", name="build", run_arg=False)])
    argv = w.argv(job, job["steps"][0])
    assert "--paper-dir" not in argv and argv[argv.index("--run-id") + 1] == "run-1"
    job["ctx"]["blind_dir"] = "/x/blind"
    argv = w.argv(job, job["steps"][0])
    assert argv[argv.index("--paper-dir") + 1] == "/x/blind" and argv[argv.index("--root") + 1] == str(root.runs)
    bad = P.repro("build", "--paper-params", "{paper_params}", label="B", name="b2", run_arg=False)
    with pytest.raises(Q.QueueError):
        w.argv(job, bad)


def test_question_decisions_are_appended_with_reviewer_and_time(env):
    root, w, ctl = env
    Q.submit(root, "question", paper_id="liu2016_barry", qid="Q1", choice="同意现行做法", notes="ok", reviewer="Wang Yifan")
    Q.submit(root, "question", paper_id="liu2016_barry", qid="Q1", choice="x", reviewer="")
    w.handle_requests()
    rows = (root.decisions / "questions_liu2016_barry.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["reviewer"] == "Wang Yifan" and json.loads(rows[0])["at"]


def test_the_worker_passes_settings_to_the_environment_only(env, monkeypatch, tmp_path):
    root, w, ctl = env
    monkeypatch.setenv("AI4R_UI_SECRETS", str(tmp_path / "sec.json"))
    PA.save_secret("OPENAI_API_KEY", "dummy-key-value")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    root.save_settings({"sealed_dir": "/somewhere/sealed"})
    plain = w.env({"spec": {}})
    sess = w.env({"spec": {"env_keys": True}})
    assert plain["AI4R_S9_SEALED"] == "/somewhere/sealed" and "OPENAI_API_KEY" not in plain
    assert sess["OPENAI_API_KEY"] == "dummy-key-value"
    root.save_settings({"sealed_dir": ""})
    monkeypatch.delenv("AI4R_S9_SEALED", raising=False)
    assert "AI4R_S9_SEALED" not in w.env({"spec": {}})
    monkeypatch.setenv("AI4R_S9_SEALED", "/from/shell")
    assert w.env({"spec": {}})["AI4R_S9_SEALED"] == "/from/shell"     # an empty setting keeps the shell's value


def test_stopping_the_worker_stops_the_running_step_and_marks_it_interrupted(env, monkeypatch):
    root, w, ctl = env
    make_job(root, [P.repro("evaluate", label="E", name="evaluate")])
    mode(ctl, "evaluate", "sleep")
    calls_n = {"n": 0}
    real = w.heartbeat

    def hb(*a, **k):                                   # the second heartbeat inside the wait loop: a SIGTERM arrives
        calls_n["n"] += 1
        if calls_n["n"] == 2:
            raise KeyboardInterrupt
        return real(*a, **k)
    monkeypatch.setattr(w, "heartbeat", hb)
    with pytest.raises(KeyboardInterrupt):
        w.step_once()
    s = Q.load_job(root, "j1")["steps"][0]
    assert s["state"] == "interrupted" and s["attempts"][-1]["killed"] == "工作进程停止"
    assert not Q.pid_alive(s["attempts"][-1]["pid"]) or os.name == "nt"
