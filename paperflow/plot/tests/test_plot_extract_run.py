"""paperflow.plot.extract: an agent session through providers (mock backend), the harness re-check against the
pristine inputs, the audit of view_image, and the render step (one figure at a time, MissingQuantity recorded as
not reproducible, relative package paths in the sidecars).  Synthetic data only."""
import json
from pathlib import Path

import pytest

from paperflow_plot_testkit import REPO  # noqa: E402,F401  (puts the repository on sys.path)

from paperflow.plot import extract as ex  # noqa: E402
from test_plot_extract import good_inventory, good_spec, targets_cfg, write_mineru  # noqa: E402


def _build(tmp_path, run_id="r1"):
    mineru = write_mineru(tmp_path / "mineru")
    cfg = targets_cfg(tmp_path)
    return ex.build_task("mini_paper", cfg, mineru_dir=mineru, root=tmp_path / "runs", run_id=run_id,
                         meta={"citation": "A. Author, A synthetic paper"}), cfg


def _script(spec, inv, extra=()):
    return [{"write": "out/synth.figspec.json", "text": json.dumps(spec)},
            {"write": "out/inventory.json", "text": json.dumps(inv)},
            {"run": ["python3", "tools/check_figspec.py"]}, *extra,
            {"usage": {"input_tokens": 10, "output_tokens": 2}}, {"say": "done"}]


def test_extract_run_mock_agent_good_outputs(tmp_path):
    b, _ = _build(tmp_path)
    rec = ex.run_agent(b, "mock", model="mock-model", effort=None, mock_script=_script(good_spec(), good_inventory()))
    assert rec["status"] == "ok" and rec["checks"]["ok"], rec
    res = Path(b["result"])
    assert sorted(p.name for p in res.iterdir()) == ["checks.json", "inventory.json", "run_record.json",
                                                     "synth.figspec.json"]
    assert rec["outputs"]["other_files_in_out"] == [] and rec["sandbox_inputs_changed"] == []
    assert rec["code"]["task_text_sha256"] == ex.TASK_TEXT_SHA256 and rec["task_text_frozen"]
    assert ex.recheck(b["run_dir"])["ok"]


def test_extract_run_checks_against_pristine_not_the_agents_copy(tmp_path):
    """An agent that edits its own figure index to make a wrong quote pass is caught by the harness re-check."""
    b, _ = _build(tmp_path)
    spec = good_spec()
    spec["figures"][0]["source"]["caption_quote"] = "(a) Return temperature along the main route"
    idx = json.loads((Path(b["work"]) / "figures" / "index.json").read_text())
    idx["figures"][1]["images"][0]["caption_lines"] = ["(a) Return temperature along the main route"]
    rec = ex.run_agent(b, "mock", model="mock-model", effort=None,
                       mock_script=[{"write": "figures/index.json", "text": json.dumps(idx)}] +
                       _script(spec, good_inventory()))
    assert "figures/index.json" in rec["sandbox_inputs_changed"]
    assert not rec["checks"]["ok"]
    errs = json.loads((Path(b["result"]) / "checks.json").read_text())["errors"]
    assert [e["code"] for e in errs] == ["quote"]


def test_extract_run_numbers_in_outputs_fail(tmp_path):
    b, _ = _build(tmp_path)
    spec = good_spec()
    spec["figures"][0]["panels"][0]["series"][0]["legend_label"] = "Supply temperature at 70 degC"
    rec = ex.run_agent(b, "mock", model="mock-model", effort=None, mock_script=_script(spec, good_inventory()))
    assert not rec["checks"]["ok"]
    errs = json.loads((Path(b["result"]) / "checks.json").read_text())["errors"]
    assert {e["code"] for e in errs} == {"numeric_data"}


def test_extract_audit_accepts_view_image_inside_the_sandbox_only(tmp_path):
    work = tmp_path / "work"
    (work / "figures" / "fig1").mkdir(parents=True)

    def rollout(path_arg, extra_tool=None):
        evs = [{"type": "session_meta", "payload": {"cwd": str(work)}},
               {"type": "response_item", "payload": {"type": "function_call", "name": "view_image", "call_id": "c1",
                                                     "arguments": json.dumps({"path": path_arg})}}]
        if extra_tool:
            evs.append({"type": "response_item", "payload": {"type": "function_call", "name": extra_tool,
                                                             "call_id": "c2", "arguments": "{}"}})
        f = tmp_path / f"rollout_{len(list(tmp_path.glob('rollout_*')))}.jsonl"
        f.write_text("\n".join(json.dumps(e) for e in evs), encoding="utf-8")
        return f

    a = ex.audit_session(rollout(str(work / "figures" / "fig1" / "a.jpg")), work, [], [])
    assert a["ok"] and a["view_image_calls"] == 1 and a["risky_tool_uses_not_allowed"] == []
    a = ex.audit_session(rollout("figures/fig1/a.jpg"), work, [], [])
    assert a["ok"]
    a = ex.audit_session(rollout("/Users/someone/secret/fig.png"), work, [], [])
    assert not a["ok"] and a["view_image_outside"]
    a = ex.audit_session(rollout("figures/fig1/a.jpg", extra_tool="web__run"), work, [], [])
    assert not a["ok"] and a["risky_tool_uses_not_allowed"][0]["tool"] == "web__run"
    a = ex.audit_session(rollout("figures/fig1/a.jpg"), work, ["fig1/a.jpg"], [])
    assert not a["ok"]                                    # a benchmark marker anywhere in the rollout


def test_extract_render_run_draws_ours_and_records_missing(tmp_path):
    pytest.importorskip("matplotlib")
    b, cfg = _build(tmp_path)
    rec = ex.run_agent(b, "mock", model="mock-model", effort=None, mock_script=_script(good_spec(), good_inventory()))
    assert rec["checks"]["ok"]
    out = tmp_path / "example"
    idx = ex.render_run(b["run_dir"], cfg, out, formats=("png",))
    figs = idx["targets"]["synth"]["figures"]
    assert figs["fig2a"]["status"] == "rendered" and figs["fig2a"]["check"] == "PASS"
    assert figs["fig2a"]["files"] == ["figures/synth/fig2a.png"] and (out / "figures/synth/fig2a.png").is_file()
    assert figs["fig3"]["status"] == "not_reproducible" and "other_method" in figs["fig3"]["detail"]
    assert not (out / "figures" / "synth" / "fig3.png").exists()           # never a partial figure
    assert figs["fig2a"]["expected"] == "drawable" and figs["fig3"]["needs"] == ["the target has no package "
                                                                                 "'other_method'"]
    assert figs["fig2a"]["agrees_with_checks"] and figs["fig3"]["agrees_with_checks"]
    prov = json.loads((out / "figures/synth/fig2a.provenance.json").read_text())
    assert prov["spec_file"]["path"] == "../../specs/synth.figspec.json"      # relative to the sidecar
    assert [v["path"] for v in prov["packages"].values()] == ["../../pkgs/main_pkg"]
    assert figs["fig2a"]["packages"] == ["pkgs/main_pkg"]                     # relative to the example
    assert str(tmp_path) not in json.dumps(prov) and str(Path.home()) not in json.dumps(prov)
    assert idx["packages"]["pkgs/main_pkg"]["regenerate"] == "testkit write_pkg"
    assert {d["figure"] for d in idx["not_drawn"]} == {"1", "4", "unlabelled_p1"}
    assert (out / "pkgs" / "main_pkg").is_symlink()
    on_disk = json.loads((out / "index.json").read_text())
    assert on_disk["run"]["checks_ok"] and on_disk["run"]["backend"] == "mock"
