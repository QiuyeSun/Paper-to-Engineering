"""T6 interface: page logic without Streamlit (platform text, plans, ledger and verdict views, package data for the
plots, read-only result listing, uploads, the plain-Chinese summary)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from paperflow.app import jobqueue as Q
from paperflow.app import paths as PA
from paperflow.app import plans as P
from paperflow.app import views as V

REPO = Path(__file__).resolve().parents[3]


def test_platform_text_per_system():
    lin = V.platform_caps("Linux", which=lambda n: "/usr/bin/bwrap" if n == "bwrap" else None)
    assert lin["level"] == "full" and lin["can_run"] and "bwrap" in lin["text"]
    nob = V.platform_caps("Linux", which=lambda n: None)
    assert nob["level"] == "view" and not nob["can_run"] and "bubblewrap" in nob["text"]
    mac = V.platform_caps("Darwin", which=lambda n: "/usr/bin/sandbox-exec")
    assert mac["level"] == "dev" and "开发级" in mac["text"]
    win = V.platform_caps("Windows")
    assert win["level"] == "view" and not win["can_run"] and "复判" in win["text"] and "WSL2" in win["text"]


def test_plans_have_unique_names_and_the_mock_steps_only_with_the_mock_agent():
    for kind in ("extract", "repro"):
        for backend in ("mock", "codex"):
            steps = P.plan_for(kind, {"paper_id": "liu2016_barry", "backend": backend})
            names = [s["name"] for s in steps]
            assert len(set(names)) == len(names)
            assert any(n.startswith("mock_") for n in names) == (backend == "mock" and kind == "repro")
    rp = [s["name"] for s in P.plan_for("repro", {"paper_id": "liu2016_barry", "backend": "mock"})]
    for a, b in (("build", "probe"), ("card", "approve_card"), ("approve_card", "approve_ledger"),
                 ("approve_ledger", "impl"), ("freeze", "evaluate"), ("evaluate", "select"), ("select", "reveal"),
                 ("reveal", "transfer"), ("transfer", "export"), ("export", "plot"), ("g4", "report"),
                 ("report", "bundle")):
        assert rp.index(a) < rp.index(b), (a, b)
    humans = [s["spec"]["what"] for s in P.plan_for("repro", {"backend": "codex"}) if s["kind"] == "human"]
    assert humans == ["card", "ledger", "g4"]
    codex_card = next(s for s in P.plan_for("repro", {"backend": "codex"}) if s["name"] == "card")
    assert {"opt": ["--effort", "{effort}"]} in codex_card["spec"]["argv"] and "--mock-script" not in \
        codex_card["spec"]["argv"]
    ex = [s["name"] for s in P.plan_for("extract", {"paper_id": None, "backend": "mock"})]
    assert "chained" not in ex and "blindpack" not in ex          # an unregistered paper stops at the extraction
    with pytest.raises(ValueError):
        P.plan_for("deploy", {})


def _ledger():
    return {"mode": "gold", "version": "A0", "approved": None, "entries": [
        {"ledger_id": "L1", "key": "heat.pipe[1].length", "value": 1.0, "unit": "m", "status": "original_extracted"},
        {"ledger_id": "L2", "key": "heat.friction_model", "value": None, "status": "missing",
         "provenance": {"where_to_find": "thesis [34]"}},
        {"ledger_id": "L3", "key": "heat.ambient_temperature", "value": 10.0, "unit": "°C", "status": "calibrated",
         "range": [9.0, 11.0], "provenance": {"rationale": "fitted"}},
        {"ledger_id": "L4", "key": "solver.tolerance", "value": 1e-8, "status": "assumption", "range": [1e-10, 1e-6],
         "provenance": {"rationale": "standard"}}]}


def test_ledger_view_lists_missing_first_then_calibrated_and_assumptions(tmp_path):
    rd = tmp_path / "run"
    (rd / "contract").mkdir(parents=True)
    (rd / "contract" / "ledger_draft.json").write_text(json.dumps(_ledger()), encoding="utf-8")
    v = V.ledger_view(rd)
    assert v["present"] and v["n_entries"] == 4 and v["approved"] is None
    assert [r["参数"] for r in v["notable"]] == ["heat.friction_model", "heat.ambient_temperature", "solver.tolerance"]
    assert v["notable"][0]["依据/在哪里找"] == "thesis [34]" and v["counts_zh"]["缺失"] == 1
    assert V.ledger_view(tmp_path / "nothing") == {"present": False}


def test_missing_items_from_build_blockers():
    st = {"blockers": [{"id": "incomplete_sincal_heat_only", "kind": "figure_sheet",
                        "message": "sincal_heat_only: coupling[source3].heat_node; heat.pipe[1].resistance"},
                       {"id": "card_review", "kind": "card_review", "message": "x"}]}
    rows = V.missing_from_status(st)
    assert rows == [{"工况": "sincal_heat_only", "类型": "需要图读数表（人工从图上读数并确认）",
                     "缺少": "coupling[source3].heat_node; heat.pipe[1].resistance"}]


def _verdict(status="PASS", conclusion="SUPPORTED"):
    return {"exec_status": "COMPLETED", "validation_status": status, "conclusion": conclusion, "reasons": ["r"],
            "checks": [{"id": "P1", "tier": "P", "status": "PASS", "binding": True},
                       {"id": "L3", "tier": "L", "status": "FAIL", "binding": True, "label": "ASSUMPTION_SENSITIVE",
                        "value": 4, "threshold": 0},
                       {"id": "T.heat", "tier": "T", "status": "PASS", "state": "ies134_abc1", "binding": True},
                       {"id": "T.heat", "tier": "T", "status": "NA", "state": "ies134_hf_1", "binding": True}]}


def _csv(p: Path, header: str, rows):
    p.write_text("﻿" + header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")


def _run(tmp_path, name="run-a"):
    rd = tmp_path / "runs" / name
    for z in ("logs", "result/ies134", "result/packages/integrated", "contract"):
        (rd / z).mkdir(parents=True, exist_ok=True)
    (rd / "logs" / "build.json").write_text(json.dumps({"paper_id": "toy", "inputs_mode": "gold",
                                                        "inputs_info": {"run_type": "blind"}}))
    (rd / "result" / "status.json").write_text(json.dumps({"stage": "report", "state": "passed"}))
    (rd / "result" / "verdict.json").write_text(json.dumps(_verdict("PASS", "ASSUMPTION_SENSITIVE")))
    (rd / "result" / "ies134" / "verdict.json").write_text(json.dumps(_verdict("PASS", "DEGENERATE")))
    pk = rd / "result" / "packages" / "integrated"
    (pk / "package.json").write_text("{}")
    _csv(pk / "convergence_history.csv", "run_id,time_index,timestamp,carrier,stage,iteration,quantity,unit,value,flag",
         ["r,0,,system,1,0,max_power_mismatch_MW,MW,2.5,", "r,0,,system,1,1,max_power_mismatch_MW,MW,-0.01,",
          "r,0,,system,1,2,max_power_mismatch_MW,MW,1e-9,", "r,0,,heat,2,0,loop,kPa,bad,"])
    _csv(pk / "results_nodes.csv", "run_id,time_index,timestamp,carrier,element_type,element_id,local_id,quantity,unit,"
         "value,source,flag", ["r,0,,heat,node,N1,1,Ts,degC,70.0,solved,", "r,0,,heat,node,N2,2,Ts,degC,68.5,solved,"])
    (rd / "result" / "packages" / "index.json").write_text(json.dumps({"packages": [
        {"name": "integrated", "target": "original", "valid": True, "refused": None},
        {"name": "ies134_abc1_integrated", "target": "ies134", "valid": False, "refused": "FAIL_RESIDUAL"}]}))
    (rd / "result" / "report.json").write_text(json.dumps({"paper_id": "toy", "statements": ["s1"],
                                                           "sessions": {"card": {"backend": "mock"}}}))
    return rd


def test_verdict_and_package_views_use_saved_data_only(tmp_path):
    rd = _run(tmp_path)
    vs = V.verdict_summary(V.verdict_of(rd))
    assert vs["conclusion"] == "ASSUMPTION_SENSITIVE" and "敏感" in vs["conclusion_zh"] and vs["n_checks"] == 4
    assert vs["fails"][0]["检查"] == "L3" and {r["层级"].split()[0] for r in vs["tiers"]} == {"P", "L", "T"}
    assert V.ies134_states(rd) == [{"工况": "ies134_abc1", "PASS": 1, "FAIL": 0, "NA": 0, "REPORT": 0},
                                   {"工况": "ies134_hf_1", "PASS": 0, "FAIL": 0, "NA": 1, "REPORT": 0}]
    pk = V.packages(rd)
    assert [p["name"] for p in pk] == ["integrated", "ies134_abc1_integrated"] and pk[1]["dir"] is None
    conv = V.convergence_series(Path(pk[0]["dir"]))
    assert conv == {"system:max_power_mismatch_MW [MW]": [(0, 2.5), (1, 0.01), (2, 1e-9)]}   # 'bad' skipped
    nq = V.node_quantities(Path(pk[0]["dir"]))
    assert nq[("heat", "Ts", "degC")] == [("N1", 70.0), ("N2", 68.5)]
    import zipfile, io
    z = zipfile.ZipFile(io.BytesIO(V.package_zip_bytes([Path(pk[0]["dir"])])))
    assert "packages/integrated/results_nodes.csv" in z.namelist()
    md = V.summary_markdown(rd)
    assert "模拟智能体" in md and "DEGENERATE" in md and "结果包" in md


def test_read_only_runs_are_listed_and_never_written(tmp_path):
    root = PA.Root(tmp_path / "root", REPO)
    ro = _run(tmp_path / "elsewhere", "liu-codex-x")
    before = {p: p.stat().st_mtime_ns for p in ro.rglob("*")}
    root.save_settings({"readonly_runs": [str(ro.parent)]})
    runs = V.list_runs(root)
    assert [(r["run_id"], r["readonly"]) for r in runs] == [("liu-codex-x", True)]
    rows = V.comparison_rows(runs)
    assert rows[0]["原算例"] == "PASS / ASSUMPTION_SENSITIVE" and rows[0]["只读"] == "是"
    V.summary_markdown(ro)
    V.package_zip_bytes([ro / "result" / "packages" / "integrated"])
    assert {p: p.stat().st_mtime_ns for p in ro.rglob("*")} == before


def test_uploads_keep_only_paper_files(tmp_path):
    root = PA.Root(tmp_path / "root", REPO)
    meta = V.save_upload(root, [("paper.pdf", b"%PDF-1.4"), ("mineru.zip", b"PK")], "Wang Yifan")
    assert [f["name"] for f in meta["files"]] == ["paper.pdf", "mineru.zip"] and V.uploads(root)[0]["id"] == meta["id"]
    with pytest.raises(ValueError):
        V.save_upload(root, [("run.sh", b"rm")])
    meta = V.save_upload(root, [("../../evil.pdf", b"%PDF")])
    assert meta["files"][0]["name"] == "evil.pdf" and (root.uploads / meta["id"] / "evil.pdf").is_file()


def test_timeline_marks_the_current_step_and_what_can_be_retried(tmp_path):
    root = PA.Root(tmp_path / "root", REPO)
    steps = [Q.new_step("a", "A", "cli", {}), Q.new_step("b", "B", "human", {"what": "card"}),
             Q.new_step("c", "C", "cli", {})]
    job = Q.create_job(root, "repro", "t", {}, steps, job_id="j1")
    job["steps"][0].update(state="failed", message="退出码 4", attempts=[{"started": "t", "rc": 4,
                                                                       "argv": ["py", "OPENAI_API_KEY=x"]}],
                           blockers=[{"id": "metamorphic_seeds", "kind": "environment", "message": "no seeds",
                                      "command": "set AI4R_S9_SEALED"}])
    rows = V.timeline(root, job)
    assert rows[0]["current"] and rows[0]["can_retry"] and not rows[1]["can_retry"] and rows[0]["rc"] == 4
    assert "[redacted]" in rows[0]["argv"]
    txt = V.failure_text(rows[0])
    assert "退出码 4" in txt and "metamorphic_seeds" in txt and "AI4R_S9_SEALED" in txt


def test_registered_papers_and_questions_of_the_example():
    regs = {r["paper_id"]: r for r in V.registered_papers(REPO)}
    if "liu2016_barry" not in regs:
        pytest.skip("Liu pack removed (public release layout)")
    assert regs["liu2016_barry"]["blind"] and "Liu" in (regs["liu2016_barry"]["citation"] or "")
    qs = V.questions("liu2016_barry")
    assert [q["id"] for q in qs] == ["Q1", "Q2", "Q3", "Q4"] and all(len(q["options"]) >= 2 for q in qs)


def test_model_channels_name_key_variables_only():
    ch = V.model_channels(REPO)
    if not ch:
        pytest.skip("providers.yaml not readable (pyyaml missing)")
    keys = {k for c in ch for k in c["key_env"]}
    assert "OPENAI_API_KEY" in keys and all(PA.KEY_NAME.match(k) for k in keys)
