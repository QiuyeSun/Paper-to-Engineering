"""The task text is frozen; every run record names the task, validator and scorer by sha256; `run --repeat`
resolves the model once per batch (no model calls)."""
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from paperflow.read import cli, run, task

FIX = Path(__file__).resolve().parent / "fixtures"
FROZEN_TASK_SHA256 = "189786ebcedf2a4d70bfce2ea0c4e9811a3d48abca519e1d3fb1d65435cddf1b"
META = {"short_id": "toy2026", "title": "A toy district heating case", "authors": ["Doe, J."], "year": "2026"}


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def test_task_text_is_frozen():
    assert _sha(task.TASK_TEXT) == FROZEN_TASK_SHA256 == task.frozen_task_sha()
    assert task.check_frozen() == FROZEN_TASK_SHA256


def test_builder_refuses_an_unfrozen_task_text(tmp_path, monkeypatch):
    changed = tmp_path / "task_text.md"
    shutil.copyfile(task.TASK_TEXT, changed)
    with open(changed, "a", encoding="utf-8") as f:
        f.write("\nAn extra hint tuned to the next paper.\n")
    monkeypatch.setattr(task, "TASK_TEXT", changed)
    with pytest.raises(RuntimeError, match="frozen"):
        task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", meta=META)


def test_checker_scorer_and_reference_loader_are_frozen():
    """code.sha256 pins validate.py, score.py and references.py: a change to them needs a new freeze (and the runs
    scored before it are re-scored)."""
    fz = task.frozen_code()
    assert set(fz) == {"validator", "scorer", "references"}
    assert fz["validator"] == _sha(task.HERE / "validate.py") and fz["scorer"] == _sha(task.HERE / "score.py")
    assert fz["references"] == _sha(task.HERE / "references.py") and task.code_frozen()


def test_run_record_names_task_validator_and_scorer(tmp_path):
    b = task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", run_id="hash_run", meta=META)
    assert b["task_text_sha256"] == FROZEN_TASK_SHA256 and b["code"]["validator_sha256"] == _sha(task.HERE / "validate.py")
    good = (FIX / "mini_extraction_good.json").read_text(encoding="utf-8")
    rec = run.run_extraction(b, backend_name="mock", model="mock-1", effort=None, probe=False,
                             mock_script=[{"write": "out/paper_params.json", "text": good}],
                             resolved={"model": "mock-1", "pick": None})
    saved = json.loads((Path(b["result"]) / "run_record.json").read_text(encoding="utf-8"))
    for r in (rec, saved):
        assert r["task_text_sha256"] == FROZEN_TASK_SHA256 and r["task_text_frozen"] is True
        assert r["validator_sha256"] == _sha(task.HERE / "validate.py")
        assert r["scorer_sha256"] == _sha(task.HERE / "score.py")
        assert r["code"]["schema_sha256"] == _sha(task.SCHEMA_DIR / "paper_params.v1.schema.json")
        assert r["model_resolved_for"] == "batch"
        assert r["code_frozen"] is True and r["code"]["scorer_frozen_sha256"] == _sha(task.HERE / "score.py")
    assert rec["validation"]["ok"]
    assert rec["agent"]["status"] == "ok" and "reference" not in rec


def test_run_record_names_the_reference_file(tmp_path):
    """--reference: the run record says which reference file scored the run (name, path, sha256)."""
    from paperflow.read import references
    ref = references.load(str(FIX / "mini_reference.json"))
    b = task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", run_id="ref_run", meta=META)
    good = (FIX / "mini_extraction_good.json").read_text(encoding="utf-8")
    rec = run.run_extraction(b, backend_name="mock", model="mock-1", effort=None, probe=False,
                             mock_script=[{"write": "out/paper_params.json", "text": good}],
                             resolved={"model": "mock-1", "pick": None}, reference=ref)
    assert rec["reference"]["sha256"] == _sha(FIX / "mini_reference.json") == ref["built_from"]["sha256"]
    assert rec["reference"]["name"] == "toy2026"
    saved = json.loads((Path(b["result"]) / "run_record.json").read_text(encoding="utf-8"))
    assert saved["reference"] == rec["reference"]


def test_run_repeat_resolves_the_model_once(tmp_path, monkeypatch):
    calls, seen = [], []

    def fake_resolve(backend, model, effort, provider="openai", registry=None):
        calls.append((backend, model, effort))
        return {"model": "gpt-test", "pick": {"model": "gpt-test", "tried": []}}

    def fake_run(build, backend, model, effort, provider, timeout, probe=True, resolved=None, reference=None):
        seen.append(resolved)
        return {"status": "ok", "model": resolved["model"], "wall_s": 0.0, "usage": {}, "agent": {"attempts": []}}

    monkeypatch.setattr(run, "resolve_model", fake_resolve)
    monkeypatch.setattr(run, "run_extraction", fake_run)
    rc = cli.main(["run", "--mineru-dir", str(FIX / "mini_paper"), "--root", str(tmp_path / "runs"), "--repeat", "3",
                   "--backend", "codex", "--no-probe", "--summary-json", str(tmp_path / "s.json")])
    assert rc == 0 and len(calls) == 1 and len(seen) == 3 and all(r["model"] == "gpt-test" for r in seen)
    rows = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert [r["model"] for r in rows] == ["gpt-test"] * 3
