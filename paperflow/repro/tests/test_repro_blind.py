"""Blind-run machinery (meeting 2026-11-04, T1/T3): the blind pack builder, the status-only feedback of AGREE/XM and the
ledger view scrub.  Synthetic inputs only (no paper text)."""
import json

import pytest

from paperflow.repro import cli
from paperflow.repro.eval import feedback as FB
from paperflow.repro.runner import blindpack as BP


def _mineru(tmp_path, blocks, images=()):
    d = tmp_path / "mineru4"
    (d / "images").mkdir(parents=True)
    for name in images:
        (d / "images" / name).write_bytes(b"\xff\xd8fake")
    (d / "content_list.json").write_text(json.dumps(blocks), encoding="utf-8")
    return d


BLOCKS = [
    {"type": "text", "page_idx": 0, "text": "Method: we solve the hydraulic equations by Newton's method."},
    {"type": "equation", "page_idx": 0, "text": "A m = m_q \\tag{1}", "img_path": "images/eq1.jpg"},
    {"type": "image", "page_idx": 0, "img_path": "images/topo.jpg", "image_caption": ["Fig. 1. Network topology."]},
    {"type": "text", "page_idx": 1, "text": "The case has a load of 2.164 MW. The method converged in 14 iterations."},
    {"type": "chart", "page_idx": 1, "img_path": "images/res.jpg", "chart_caption": ["Fig. 2. Results: 4.7977 kg/s."]},
    {"type": "text", "page_idx": 1, "text": "The integrated method needs fewer iterations; flow was 4.7977 kg/s."},
]


def _spec(blocks, entries, exposures=()):
    out = []
    for e in entries:
        e = dict(e)
        e["sha256_prefix"] = BP.sha256_text(BP.block_text(blocks[e["i"]]))[:12]
        out.append(e)
    return {"schema": BP.SCHEMA_SPEC, "paper_id": "toy", "blocks": out, "exposures": list(exposures)}


def test_blindpack_drops_results_keeps_method(tmp_path):
    src = _mineru(tmp_path, BLOCKS, images=("eq1.jpg", "topo.jpg", "res.jpg"))
    spec = _spec(BLOCKS, [
        {"i": 3, "action": "sentences", "class": "result_claim",
         "drop_sentences": ["The method converged in 14 iterations."]},
        {"i": 4, "action": "drop", "class": "result_figure"},
        {"i": 5, "action": "drop", "class": "result_text"},
    ])
    out = tmp_path / "blind"
    m = BP.build(src, spec, out, sealed=[4.7977, 2.164], inputs=[2.164])
    text = (out / "pages.md").read_text()
    assert "Newton" in text and "A m = m_q" in text and "2.164 MW" in text      # method, equation, input kept
    assert "14 iterations" not in text and "4.7977" not in text and "fewer" not in text
    assert "[Fig. 2 withheld" in text
    assert sorted(p.name for p in (out / "images").iterdir()) == ["eq1.jpg", "topo.jpg"]
    assert m["images_withheld"] == ["res.jpg"]
    assert m["counts"]["dropped"] == 2 and m["counts"]["sentence_edited"] == 1
    assert "14 iterations" not in json.dumps(m)                                    # the manifest holds hashes only


def test_blindpack_refuses_residual_sealed_value(tmp_path):
    src = _mineru(tmp_path, BLOCKS)
    spec = _spec(BLOCKS, [{"i": 4, "action": "drop", "class": "result_figure"}])
    with pytest.raises(BP.BlindError, match="still carry sealed"):
        BP.build(src, spec, tmp_path / "blind", sealed=[4.7977])


def test_blindpack_accepts_declared_exposure_and_latex_spacing(tmp_path):
    blocks = [{"type": "text", "page_idx": 0, "text": "The set-up fixes $\\phi = 1 . 0 5 5 3$ MW as input."}]
    src = _mineru(tmp_path, blocks)
    with pytest.raises(BP.BlindError):                       # LaTeX-spaced value is still found
        BP.build(src, _spec(blocks, []), tmp_path / "b1", sealed=[1.0553])
    m = BP.build(src, _spec(blocks, [], exposures=[{"token": "1.0553"}]), tmp_path / "b2", sealed=[1.0553])
    assert m["residual_scan"]["sealed_value_hits"] and not m["residual_scan"]["sealed_value_hits_unaccepted"]


def test_blindpack_stale_spec_is_refused(tmp_path):
    src = _mineru(tmp_path, BLOCKS)
    spec = _spec(BLOCKS, [{"i": 5, "action": "drop", "class": "result_text"}])
    spec["blocks"][0]["i"] = 4                                # the hash belongs to block 5
    with pytest.raises(BP.BlindError, match="text hash"):
        BP.build(src, spec, tmp_path / "blind")
    bad = _spec(BLOCKS, [{"i": 3, "action": "sentences", "class": "x", "drop_sentences": ["not in the block"]}])
    with pytest.raises(BP.BlindError, match="sentence not found"):
        BP.build(src, bad, tmp_path / "blind2")


def _chk(cid, tier, value, status="PASS"):
    return {"id": cid, "tier": tier, "status": status, "binding": True, "entry": "int.x.tight", "state": "s",
            "value": value, "threshold": 1.0, "label": None}


def test_feedback_status_only_in_blind_run():
    checks = [_chk("AGREE", "AGREE", 0.00643), _chk("XM", "XM", 4.5e-4), _chk("XM.path", "XM", 2e-12)]
    normal = {r["id"]: r for r in FB.build_feedback(checks, round=1, entries=["int.x.tight"])["leaves"]}
    assert normal["AGREE"]["value"] == 0.00643
    blind = {r["id"]: r for r in FB.build_feedback(checks, round=1, entries=["int.x.tight"],
                                                   status_only=FB.STATUS_ONLY_BLIND)["leaves"]}
    assert blind["AGREE"]["value"] is None and blind["AGREE"]["threshold"] is None
    assert blind["XM"]["value"] is None and blind["AGREE"]["status"] == "PASS"
    assert blind["XM.path"]["value"] == 2e-12                 # the fit of the candidate's own rows stays


def test_agent_ledger_blind_scrub():
    led = {"entries": [
        {"ledger_id": "L1", "key": "heat.ambient_temperature", "value": 10.0, "unit": "degC", "status": "calibrated",
         "calibration_target": "BARRY-C-SLACK", "provenance": {"rationale": "fitted to the printed slack heat"},
         "note": "curated"},
        {"ledger_id": "L2", "key": "heat.supply_temperature", "value": 70.0, "unit": "degC",
         "status": "original_extracted", "note": "held at heat node 1"}], "approved": {"reviewer": "r", "date": "d"}}
    normal = cli.agent_ledger(led, ["BARRY-C"])
    assert normal["entries"][0]["provenance"]["rationale"] == "fitted to the printed slack heat"
    blind = cli.agent_ledger(led, ["BARRY-C"], blind=True)
    e0, e1 = blind["entries"]
    assert e0["value"] == 10.0 and e0["status"] == "calibrated"
    assert e0["provenance"]["rationale"] == cli.BLIND_WITHHELD
    assert e0["calibration_target"] == "withheld in a blind run"
    assert e1["note"] == "held at heat node 1"


def test_blind_of_switch():
    assert cli.blind_of({"blind_pack": {"spec": "blind_spec.json"}}) == {"spec": "blind_spec.json"}
    assert cli.blind_of({"redact": True}) is None and cli.blind_of(None) is None


def test_held_states_and_ledger_filter():
    pol = {"blind_pack": {"spec": "blind_spec.json"},
           "states": [{"id": "island", "kind": "original", "case_ref": "island.json"},
                      {"id": "sincal_heat_only", "kind": "original", "case_ref": "sincal.json", "stage": "post_freeze"}]}
    assert [s["id"] for s in cli.held_states(pol)] == ["sincal_heat_only"]
    assert cli.held_states({"states": pol["states"]}) == []           # no blind switch: nothing is held
    led = {"entries": [
        {"ledger_id": "L1", "key": "operating_point[sincal_heat_only].source1_heat_output", "value": 1.0553},
        {"ledger_id": "L2", "key": "heat.supply_temperature", "value": 70.0}]}
    view = cli.agent_ledger(led, [], blind=True, held=["sincal_heat_only"])
    assert [e["ledger_id"] for e in view["entries"]] == ["L2"]


def test_policy_schema_accepts_blind_fields():
    from paperflow.repro import schema as S
    import yaml
    from pathlib import Path
    pol = yaml.safe_load(Path("paperflow/repro/papers/liu2016_barry/policy.yaml").read_text())
    pol["blind_pack"] = {"spec": "blind_spec.json"}
    pol["states"][0]["stage"] = "post_freeze"
    assert S.validate(pol, "policy") == []


def test_blindpack_links_kept_figures_and_keeps_manifest_outside(tmp_path):
    src = _mineru(tmp_path, BLOCKS, images=("eq1.jpg", "topo.jpg", "res.jpg"))
    spec = _spec(BLOCKS, [
        {"i": 3, "action": "sentences", "class": "set_up",
         "replace": [{"old": "The case has a load of 2.164 MW.", "new": "The case load is given in the case file."}],
         "drop_sentences": ["The method converged in 14 iterations."]},
        {"i": 4, "action": "drop", "class": "result_figure", "insert_text": "Fig. 1 arrows are the initial guess."},
        {"i": 5, "action": "drop", "class": "result_text"}])
    out = tmp_path / "pack"
    BP.build(src, spec, out, sealed=[4.7977, 2.164])
    text = (out / "pages.md").read_text()
    assert "![Fig. 1](images/topo.jpg)" in text and "Network topology" in text
    assert "2.164" not in text and "given in the case file" in text and "initial guess" in text
    assert sorted(p.name for p in out.iterdir()) == ["full.md", "images", "pages.md"]
    assert BP.manifest_path(out).is_file() and (tmp_path / "pack.source_map.json").is_file()
    assert all("reason" not in r for r in json.loads(BP.manifest_path(out).read_text())["blocks"])


def test_agent_ledger_blind_scrubs_top_level_notes_and_affects():
    led = {"schema": "x", "version": "A0", "notes": "Ta 10 degC calibrated, corners 9 and 11; claim C1 counting rule",
           "entries": [{"ledger_id": "L1", "key": "solver.loop_mismatch_in_head", "value": 1, "affects": ["C1"],
                        "note": "C1 is evaluated under both; evaluator-side, not staged"},
                       {"ledger_id": "L2", "key": "heat.pipe[1].length", "value": 257.6, "affects": ["T"],
                        "note": "from the network diagram data"}],
           "approved": {"reviewer": "r", "date": "d"}}
    v = cli.agent_ledger(led, [], blind=True)
    assert v["notes"] == cli.BLIND_WITHHELD and v["version"] == "A0"
    assert all(e["affects"] == [] for e in v["entries"])
    assert v["entries"][0]["note"] == cli.BLIND_WITHHELD
    assert v["entries"][1]["note"] == "from the network diagram data"
    assert cli.agent_ledger(led, [])["entries"][0]["affects"] == ["C1"]          # normal runs unchanged


def test_blind_scrub_keeps_input_provenance_withholds_result_figures():
    rx = cli.blind_rx(["Fig. 12", "Fig. 13"])
    assert cli.blind_scrub("curated availability table; Table 4", rx) == "curated availability table; Table 4"
    assert cli.blind_scrub("curated availability figure; Fig. 10 labels", rx) == "curated availability figure; Fig. 10 labels"
    assert cli.blind_scrub("Fig. 12(a) is consistent with Pp = 0", rx) == cli.BLIND_WITHHELD
    assert cli.blind_scrub("see Fig.13", rx) == cli.BLIND_WITHHELD
    assert cli.blind_scrub("Fig. 1 schematic", rx) == "Fig. 1 schematic"


def _audit(view_paths_class):
    calls = [{"name": "exec", "nested": ["view_image"], "command": "tools.view_image(...)",
              "paths": [{"path": "work/paper/images/a.jpg", "class": c} for c in view_paths_class]}]
    return {"ok": False, "n_tool_calls": 1, "tool_call_names": {"exec": 1}, "outside_paths": [],
            "outside_workdirs": [], "sandbox_denials": [], "benchmark_marker_hits": {}, "forbidden_string_hits": {},
            "risky_tool_uses": [{"tool": "view_image", "command": "x"}], "risky_tools_offered": [], "calls": calls,
            "tools_offered": []}


def test_view_image_inside_sandbox_is_accepted_outside_is_not():
    from paperflow.repro.runner import run as RUN
    from paperflow.repro.runner import reaudit as RA
    ok = RUN.summarize_audit(_audit(["inside"]), "s1")
    assert ok["ok"] is True and ok["risky_tool_uses"] and ok["view_image_calls"] == 1
    bad = RUN.summarize_audit(_audit(["inside", "outside"]), "s1")
    assert bad["ok"] is False and bad["view_image_outside"]
    old = dict(ok, ok=False)
    assert RA.view_image_explains(old, ok) is True
    assert RA.view_image_explains(old, bad) is False
    worse = dict(old, outside_paths=["/etc/passwd"])
    assert RA.view_image_explains(worse, ok) is False
    other = dict(old, risky_tool_uses=[{"tool": "web_search", "command": "y"}])
    assert RA.view_image_explains(other, ok) is False
