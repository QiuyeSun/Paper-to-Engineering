"""T6 interface: the Streamlit pages, headless (streamlit.testing AppTest): every page renders, the progress page
shows a failed step's reason with a retry button that writes a retry request, the review page turns a decision into a
decide request with the reviewer's name, and the settings page refuses an API key in settings.json."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1", reason="streamlit is not installed (pip install '.[ui]')")
from paperflow.app import jobqueue as Q   # noqa: E402
from paperflow.app import paths as PA     # noqa: E402

REPO = Path(__file__).resolve().parents[3]
UI = REPO / "paperflow" / "app" / "ui.py"


@pytest.fixture
def app(tmp_path, monkeypatch):
    root = PA.Root(tmp_path / "root", REPO)
    monkeypatch.setenv("AI4R_UI_ROOT", str(root.path))
    monkeypatch.setenv("AI4R_REPO", str(REPO))
    monkeypatch.setenv("AI4R_UI_SECRETS", str(tmp_path / "secrets.json"))

    def make():
        at = st_testing.AppTest.from_file(str(UI), default_timeout=60)
        at.run()
        assert not at.exception, at.exception
        return at
    return root, make


def goto(at, page):
    at.sidebar.radio(key="page").set_value(page).run()
    assert not at.exception, at.exception
    return at


def _job(root, state="failed"):
    steps = [Q.new_step("build", "建立运行目录", "cli", {"module": "paperflow.repro", "argv": []}),
             Q.new_step("evaluate", "原算例评价", "cli", {"module": "paperflow.repro", "argv": []}),
             Q.new_step("approve_ledger", "人工审核输入账本", "human", {"what": "ledger"})]
    job = Q.create_job(root, "repro", "复现 toy", {"backend": "mock", "paper_id": "toy"}, steps, job_id="j-ui")
    job["steps"][0].update(state="passed", message="built", attempts=[{"started": "t", "rc": 0}])
    if state == "failed":
        job["steps"][1].update(state="failed", attempts=[{"started": "t", "rc": 4}],
                               message="退出码 4（运行环境不满足）：no metamorphic seeds: AI4R_S9_SEALED is unset",
                               blockers=[{"id": "metamorphic_seeds", "kind": "environment", "message": "seeds missing"}])
    else:
        job["steps"][1].update(state="passed", attempts=[{"started": "t", "rc": 0}])
        job["steps"][2].update(state="waiting", message="等待人工决定")
    job["ctx"] = {"run": "run-ui"}
    Q.save_job(root, job)
    return job


def test_every_page_renders(app):
    root, make = app
    at = make()
    assert any("论文复现平台" in h.value for h in at.header)
    for page in ("论文", "提取与缺项", "人工审核", "科学问题", "运行与进度", "结果", "设置", "总览"):
        goto(at, page)
    assert any("工作进程没有运行" in e.value for e in at.error)       # no worker in this test


def test_progress_page_shows_the_failure_reason_and_retry_writes_a_request(app):
    root, make = app
    _job(root, "failed")
    at = goto(make(), "运行与进度")
    msgs = " ".join(e.value for e in at.error)
    assert "原算例评价" in msgs and "AI4R_S9_SEALED" in msgs and "metamorphic_seeds" in msgs
    btn = next(b for b in at.button if "重试" in b.label)
    btn.click().run()
    reqs = [json.loads(p.read_text(encoding="utf-8")) for p in Q.pending_requests(root)]
    assert [(r["type"], r["job_id"], r["step"]) for r in reqs] == [("retry", "j-ui", "evaluate")]


def test_review_page_turns_a_decision_into_a_request(app):
    root, make = app
    _job(root, "waiting")
    at = goto(make(), "人工审核")
    next(t for t in at.text_input if t.label.startswith("审阅人")).set_value("Wang Yifan")
    form_btn = [b for b in at.button if "提交决定" in str(b.label)]
    form_btn[0].click().run()
    reqs = [json.loads(p.read_text(encoding="utf-8")) for p in Q.pending_requests(root)]
    assert reqs and reqs[-1]["type"] == "decide" and reqs[-1]["step"] == "approve_ledger"
    assert reqs[-1]["reviewer"] == "Wang Yifan" and reqs[-1]["decision"]["choice"] == "approve"


def test_questions_page_lists_the_registered_questions(app):
    root, make = app
    if not (REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").is_file():
        pytest.skip("Liu pack removed (public release layout)")
    at = goto(make(), "科学问题")
    labels = [e.label for e in at.expander]
    assert any(lb.startswith("Q1 ") for lb in labels) and any(lb.startswith("Q4 ") for lb in labels)


def test_settings_page_saves_settings_and_keeps_keys_out_of_them(app):
    root, make = app
    at = goto(make(), "设置")
    model = next(t for t in at.text_input if t.label.startswith("模型"))
    model.set_value("sk-" + "x" * 40)
    next(b for b in at.button if b.label == "保存设置").click().run()
    assert any("API key" in e.value or "密钥" in e.value for e in at.error)
    assert root.settings()["model"] == "auto"
    at = goto(make(), "设置")
    next(t for t in at.text_input if t.label.startswith("默认审阅人")).set_value("Wang Yifan")
    next(b for b in at.button if b.label == "保存设置").click().run()
    assert root.settings()["reviewer"] == "Wang Yifan"
