"""T6 interface: request files, job records, retry semantics, the worker lock, settings and secrets (stdlib only)."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from paperflow.app import jobqueue as Q
from paperflow.app import paths as PA

REPO = Path(__file__).resolve().parents[3]


def _root(tmp_path):
    return PA.Root(tmp_path / "root", REPO)


def _steps():
    return [Q.new_step("a", "A", "cli", {"module": "m", "argv": []}),
            Q.new_step("b", "B", "human", {"what": "card"}),
            Q.new_step("c", "C", "task", {"module": "m", "argv": []})]


def test_root_refuses_a_directory_inside_the_repository():
    with pytest.raises(PA.RootError):
        PA.Root(REPO / "some_ui_root", REPO, create=False)


def test_requests_are_files_consumed_in_order(tmp_path):
    root = _root(tmp_path)
    p1 = Q.submit(root, "cancel", job_id="j1")
    p2 = Q.submit(root, "cancel", job_id="j2")
    assert Q.pending_requests(root) == sorted([p1, p2])
    with pytest.raises(Q.QueueError):
        Q.submit(root, "rm-rf")
    Q.finish_request(root, p1, False, "no job j1")
    assert Q.pending_requests(root) == [p2] and not p1.exists()
    done = Q.handled_requests(root)
    assert done[0]["ok"] is False and done[0]["error"] == "no job j1" and done[0]["job_id"] == "j1"


def test_job_state_follows_the_first_unfinished_step(tmp_path):
    root = _root(tmp_path)
    job = Q.create_job(root, "repro", "t", {}, _steps(), job_id="j-state")
    assert job["state"] == "queued" and Q.current_index(job) == 0
    job["steps"][0]["state"] = "passed"
    job["steps"][1]["state"] = "waiting"
    assert Q.job_state(job) == "waiting"
    job["steps"][1]["state"] = "passed"
    job["steps"][2]["state"] = "failed"
    assert Q.job_state(job) == "failed"
    job["steps"][2]["state"] = "skipped"
    assert Q.job_state(job) == "done"
    job["cancelled"] = True
    assert Q.job_state(job) == "cancelled"
    Q.save_job(root, job)
    assert Q.load_job(root, "j-state")["state"] == "cancelled" and Q.list_jobs(root)[0]["id"] == "j-state"
    with pytest.raises(Q.QueueError):
        Q.create_job(root, "repro", "t", {}, _steps(), job_id="j-state")
    with pytest.raises(PA.RootError):
        root.job_dir("../escape")


def test_retry_resets_the_step_and_later_ones_but_never_a_recorded_decision(tmp_path):
    root = _root(tmp_path)
    job = Q.create_job(root, "repro", "t", {}, _steps(), job_id="j-retry")
    job["steps"][0].update(state="failed", message="exit 4", blockers=[{"id": "x"}],
                           attempts=[{"started": "t0", "rc": 4}])
    i = Q.reset_from(job, "a")
    assert i == 0 and job["steps"][0]["state"] == "pending" and job["steps"][0]["blockers"] == []
    assert job["steps"][0]["attempts"] == [{"started": "t0", "rc": 4}]          # history kept
    job["steps"][0]["state"] = "passed"
    job["steps"][1].update(state="passed", decision={"choice": "approve", "reviewer": "R"})
    with pytest.raises(Q.QueueError):
        Q.reset_from(job, "b")
    job["steps"][2]["state"] = "running"
    with pytest.raises(Q.QueueError):
        Q.reset_from(job, 2)
    job["steps"][2]["state"] = "failed"
    Q.reset_from(job, 0)                                  # an earlier retry supersedes the later decision
    assert job["steps"][1]["state"] == "pending" and "decision" not in job["steps"][1]
    assert job["steps"][1]["attempts"][-1]["superseded_decision"]["reviewer"] == "R"
    with pytest.raises(Q.QueueError):
        Q.step_index(job, "zz")


def test_insert_steps_keeps_names_unique(tmp_path):
    root = _root(tmp_path)
    job = Q.create_job(root, "repro", "t", {}, _steps(), job_id="j-ins")
    Q.insert_steps(job, "a", [Q.new_step("c", "C again", "cli", {}), Q.new_step("c", "C third", "cli", {})])
    assert [s["name"] for s in job["steps"]] == ["a", "c_2", "c_3", "b", "c"]


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX pid 1 (init / launchd) as a process that is always alive")
def test_one_worker_per_root_and_a_stale_lock_is_taken_over(tmp_path):
    root = _root(tmp_path)
    assert Q.take_lock(root) == os.getpid()
    (root.path / "worker.lock").write_text("1")              # pid 1 is alive (init/launchd): someone else's lock
    assert Q.take_lock(root) is None
    (root.path / "worker.lock").write_text("999999")         # no such process: stale
    assert Q.take_lock(root) == os.getpid()
    Q.release_lock(root)
    assert not (root.path / "worker.lock").exists()


def test_settings_reject_unknown_keys_and_anything_that_looks_like_a_key(tmp_path):
    root = _root(tmp_path)
    assert root.settings()["backend"] == "mock"
    root.save_settings({"model": "gpt-6.1-sol", "readonly_runs": ["/x/runs"]})
    assert PA.read_json(root.settings_file)["model"] == "gpt-6.1-sol"
    with pytest.raises(PA.RootError):
        root.save_settings({"OPENAI_API_KEY": "x"})
    with pytest.raises(PA.RootError):
        root.save_settings({"model": "sk-" + "a" * 30})
    with pytest.raises(PA.RootError):
        root.save_settings({"backend": "telnet"})


def test_secrets_live_outside_repo_and_root_with_mode_600(tmp_path, monkeypatch):
    root = _root(tmp_path)
    monkeypatch.setenv("AI4R_UI_SECRETS", str(tmp_path / "home" / "secrets.json"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = PA.save_secret("DEEPSEEK_API_KEY", "dummy-value", repo=REPO, root=root.path)
    assert json.loads(p.read_text())["DEEPSEEK_API_KEY"] == "dummy-value"
    if os.name != "nt":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert PA.key_status(["DEEPSEEK_API_KEY", "KIMI_API_KEY"]) == {"DEEPSEEK_API_KEY": "secrets file",
                                                                    "KIMI_API_KEY": None}
    PA.save_secret("DEEPSEEK_API_KEY", None)
    assert "DEEPSEEK_API_KEY" not in PA.load_secrets()
    monkeypatch.setenv("AI4R_UI_SECRETS", str(root.path / "s.json"))
    with pytest.raises(PA.RootError):
        PA.save_secret("DEEPSEEK_API_KEY", "v", repo=REPO, root=root.path)
    monkeypatch.setenv("AI4R_UI_SECRETS", str(REPO / "s.json"))
    with pytest.raises(PA.RootError):
        PA.save_secret("DEEPSEEK_API_KEY", "v", repo=REPO, root=root.path)
    with pytest.raises(PA.RootError):
        PA.save_secret("bad name", "v")


def test_find_repo_prefers_the_explicit_checkout(tmp_path, monkeypatch):
    monkeypatch.delenv("AI4R_REPO", raising=False)
    assert PA.find_repo(str(REPO)) == REPO.resolve()
    assert PA.find_repo(None) == REPO.resolve()          # the checkout holding the module
    fake = tmp_path / "co"
    (fake / "paperflow" / "repro").mkdir(parents=True)
    (fake / "paperflow" / "repro" / "cli.py").write_text("")
    monkeypatch.setenv("AI4R_REPO", str(fake))
    assert PA.find_repo(None) == fake.resolve()
