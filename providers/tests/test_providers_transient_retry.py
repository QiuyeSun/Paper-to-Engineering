"""Transient provider errors in providers.adapters: classification from the agent's structured provider error
events only, retry with backoff within the time budget only when the caller opts in (paperflow.read.run does; the
research harness does not), and no change for quota, plain errors and timeouts (no network: the mock agent)."""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from providers import adapters  # noqa: E402
from providers.registry import load_registry  # noqa: E402

CAPACITY = [{"error_event": "Selected model is at capacity. Please try a different model."}, {"exit": 1}]
OK = [{"write": "out.txt", "text": "done"}, {"usage": {"input_tokens": 10, "output_tokens": 2}}, {"say": "ok"}]


@pytest.fixture
def sleeps(monkeypatch):
    seen = []
    monkeypatch.setattr(adapters, "_sleep", lambda s: seen.append(s))
    return seen


def _task(tmp_path, **kw):
    wd, logs = tmp_path / "candidate", tmp_path / "logs"
    wd.mkdir(exist_ok=True)
    logs.mkdir(exist_ok=True)
    args = dict(prompt="x", workdir=wd, log_dir=logs, model="m", provider="mock", timeout_s=120.0, label="agent")
    args.update(kw)
    return adapters.AgentTask(**args)


@pytest.mark.parametrize("text,expect", [
    ("Selected model is at capacity. Please try a different model.", True),
    ('{"type":"error","status":503,"message":"Service Unavailable"}', True),
    ("unexpected status 429 Too Many Requests: Rate limit reached for gpt", False),     # 'too many requests' = quota
    ("unexpected status 429: rate limit reached for requests", True),
    ("stream disconnected before completion: error sending request", True),
    ("request timed out", True),
    ("HTTP 502 Bad Gateway", True),
    ("API Error: 529 overloaded_error", True),
    ("unexpected status 503", True),
    ("did not converge in 504 iterations", False),                     # bare numbers are not status codes
    ("429 rows expected, 428 found", False),
    ("You've hit your usage limit. Try again later.", False),
    ("insufficient_quota: You exceeded your current quota", False),
    ("model_not_found: the model does not exist", False),
    ("Traceback: KeyError 'x'", False),
])
def test_transient_classifier(text, expect):
    assert (adapters.transient_error([text]) is not None) is expect


def test_retry_is_opt_in(tmp_path, sleeps):
    """Without transient_retries one attempt, as the research harness has always had (no dirty-workdir restart, the
    status maps to CRASH as before)."""
    assert adapters.TRANSIENT_DEFAULT_RETRIES == 0
    r = adapters.MockBackend(load_registry()).run(_task(tmp_path, extra={"script_attempts": [CAPACITY, OK]}))
    assert r.status == "transient" and r.attempts == [] and sleeps == []
    assert not (tmp_path / "candidate" / "out.txt").exists()


def test_only_provider_error_events_count(tmp_path, sleeps):
    """A transient-looking text on stderr or in the last message (a command's or a test's output) is a plain
    error; only a turn.failed / error event of the agent CLI is a provider error."""
    be = adapters.MockBackend(load_registry())
    for i, script in enumerate(([{"stderr": "pytest: test_x timed out after 500 s"}, {"exit": 1}],
                                [{"stderr": "ssh: connect to host compute-host port 22: Connection refused"}, {"exit": 255}],
                                [{"say": "Selected model is at capacity"}, {"exit": 1}])):
        r = be.run(_task(tmp_path, label=f"s{i}", extra={"script": script, "transient_retries": 3}))
        assert r.status == "error" and r.attempts == [], script
    assert sleeps == []


def test_capacity_error_is_retried_and_then_succeeds(tmp_path, sleeps):
    t = _task(tmp_path, extra={"script_attempts": [CAPACITY, OK], "transient_backoff_s": [7, 8, 9],
                               "transient_retries": 3})
    r = adapters.MockBackend(load_registry()).run(t)
    assert r.status == "ok" and r.exit_code == 0 and sleeps == [7]
    assert [a["status"] for a in r.attempts] == ["transient", "ok"]
    assert [a["label"] for a in r.attempts] == ["agent", "agent.attempt2"]
    assert r.attempts[0]["retry"].startswith("retried after 7")
    assert r.events["transient_retries"] == 1 and r.usage["total_tokens"] == 12
    assert (tmp_path / "logs" / "agent.stdout.jsonl").is_file()
    assert (tmp_path / "logs" / "agent.attempt2.stdout.jsonl").is_file()   # 'agent.*': the harness's own agent logs
    assert (tmp_path / "candidate" / "out.txt").read_text(encoding="utf-8") == "done"
    assert r.wall_s >= r.attempts[0]["wall_s"]


def test_persistent_capacity_errors_stop_after_three_retries(tmp_path, sleeps):
    t = _task(tmp_path, extra={"script": CAPACITY, "transient_backoff_s": [1, 2, 4], "transient_retries": 3})
    r = adapters.MockBackend(load_registry()).run(t)
    assert r.status == "transient" and "transient provider error" in r.error and "at capacity" in r.error
    assert len(r.attempts) == 1 + adapters.TRANSIENT_MAX_RETRIES and sleeps == [1, 2, 4]
    assert "retry" not in r.attempts[-1]


def test_retries_can_be_switched_off_and_respect_the_time_budget(tmp_path, sleeps):
    r = adapters.MockBackend(load_registry()).run(_task(tmp_path, extra={"script": CAPACITY, "transient_retries": 0}))
    assert r.status == "transient" and r.attempts == [] and sleeps == []
    # 30 s budget, 25 s backoff: under half the budget would remain, so no retry
    r = adapters.MockBackend(load_registry()).run(
        _task(tmp_path, timeout_s=30.0, label="b", extra={"script": CAPACITY, "transient_backoff_s": [25],
                                                          "transient_retries": 3}))
    assert r.status == "transient" and r.attempts == [] and sleeps == []


def test_quota_plain_errors_and_timeouts_are_not_retried(tmp_path, sleeps):
    be = adapters.MockBackend(load_registry())
    r = be.run(_task(tmp_path, label="q", extra={"script": [{"error_event": "You've hit your usage limit."},
                                                            {"exit": 1}]}))
    assert r.status == "quota" and r.attempts == []
    r = be.run(_task(tmp_path, label="e", extra={"script": [{"stderr": "Traceback: KeyError 'x'"}, {"exit": 2}]}))
    assert r.status == "error" and r.attempts == []
    r = be.run(_task(tmp_path, label="t", timeout_s=1.0, extra={"script": [{"sleep": 20}]}))
    assert r.status == "timeout" and r.attempts == []
    assert sleeps == []


def test_research_harness_reads_transient_like_an_error():
    """The research harness maps agent statuses to exec statuses; an exhausted transient error stays a CRASH, as a
    plain error was before (no other change for the harness)."""
    report = pytest.importorskip("ies134.research.report")
    assert report.AGENT_TO_EXEC.get("transient", "CRASH") == report.AGENT_TO_EXEC["error"] == "CRASH"
