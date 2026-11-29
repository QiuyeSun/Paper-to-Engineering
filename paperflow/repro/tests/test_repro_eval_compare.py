"""S9 harden C4 (decision D4, interface I6): A7 cross-host consistency of two verdicts, eval/compare.py.

Identical statuses, labels, bindings, claims and digests; states, T rows and the F1/F2/S/X/SILENT/M values within
gates_v1 T1-NUM; the diagnostic ratios (AGREE, J, XM, F4) by status only (numeric differences are warnings).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from paperflow.repro.eval import compare as CMP


def _chk(cid, tier, status, value=None, threshold=None, *, entry="int.island.tight",
         state="islanded_coupled_power_flow", label=None, evidence=None, binding=True):
    return {"id": cid, "tier": tier, "state": state, "entry": entry, "binding": binding, "status": status,
            "value": value, "threshold": threshold, "label": label, "evidence": evidence}


def verdict() -> dict:
    return {
        "schema": "ai4r-s9-verdict/1", "paper_id": "liu2016_barry", "run_id": "r-mac", "round": 0,
        "target": "original", "candidate_digest": "a" * 64, "card_sha256": "b" * 64, "ledger_sha256": "c" * 64,
        "policy_sha256": "d" * 64, "kit_sha256": "e" * 64, "evaluator_sha256": "f" * 64, "inputs_sha256": "0" * 64,
        "assumption_set": "A0", "host": {"name": "mac", "platform": "darwin"}, "isolation": "sandbox-exec",
        "capability": "codex_allowlist_probed", "exec_status": "COMPLETED", "validation_status": "PASS",
        "conclusion": "SUPPORTED", "qualifier": "pre-reveal verdict: published values not yet compared (R tier pending)",
        "reasons": ["R tier and L3 pending the reveal"],
        "claims": [{"id": "C1", "conclusion": "SUPPORTED", "evidence": ["int.island.paper vs dec.island.paper "
                                                                        "outer_only: 4 vs 6"]}],
        "checks": [
            _chk("P4", "P", "PASS", "sandbox-exec", "bwrap|sandbox-exec", entry=None, state=None),
            _chk("X1", "X", "PASS", 0, 0, evidence="jobs/int.island.tight/trace.npz#" + "1" * 64),
            _chk("T.coupling_MW", "T", "PASS", 6.8e-12, 1e-9),
            _chk("T.electric_MVA", "T", "PASS", 3.1e-12, 1e-8),
            _chk("SILENT", "T", "PASS", 4.2e-11, 1e-10),
            _chk("AGREE", "AGREE", "PASS", 0.0123, 1.0),
            _chk("J", "J", "PASS", 1.27e-7, 1e-6),
            _chk("XM", "XM", "PASS", 4.9e-4, 1.0),
            _chk("F2", "F", "PASS", 0.0, 1.0, entry="dec.island.tight"),
            _chk("F4", "F", "REPORT", 1.39, None),
            _chk("M2", "M", "PASS", 3.2e-15, 1e-10),
        ],
        "published": [{"id": "BARRY-C-EL-IPSA", "class": "figure_label", "ours": 0.8118167447816148, "paper": None,
                       "tol": None, "outcome": "NA"}],
        "exports": []}


def _write(tmp: Path, name: str, v: dict) -> Path:
    p = tmp / name
    p.write_text(json.dumps(v, indent=1, sort_keys=True), encoding="utf-8")
    return p


def _set(v, cid, **kw):
    for c in v["checks"]:
        if c["id"] == cid:
            c.update(kw)
    return v


def test_identical_verdicts_from_two_hosts_are_consistent(tmp_path):
    a = verdict()
    b = copy.deepcopy(a)
    b.update(host={"name": "gpu-host", "platform": "linux"}, isolation="bwrap", run_id="r-gpu-host")
    _set(b, "P4", value="bwrap")                                   # host-specific isolation mode: a warning
    _set(b, "X1", evidence="jobs/int.island.tight/trace.npz#" + "2" * 64)   # other build, other trace bytes
    _set(b, "T.coupling_MW", value=7.4e-12)                        # round-off: within T1-NUM's floor
    _set(b, "M2", value=1.1e-14)
    rep = CMP.compare_verdicts(_write(tmp_path, "a.json", a), _write(tmp_path, "b.json", b))
    assert rep["consistent"], rep["failures"]
    assert any("P4" in w for w in rep["warnings"]) and any("evidence" in w for w in rep["warnings"])
    assert any("run_id" in w for w in rep["warnings"])
    assert CMP.compare_verdicts(_write(tmp_path, "c.json", a), tmp_path / "c.json")["warnings"] == []


def test_a_status_flip_is_inconsistent(tmp_path):
    a = verdict()
    b = _set(copy.deepcopy(a), "T.coupling_MW", status="FAIL", label="RESIDUAL")
    rep = CMP.compare_verdicts(_write(tmp_path, "a.json", a), _write(tmp_path, "b.json", b))
    assert not rep["consistent"]
    assert any("T.coupling_MW" in f and "status" in f for f in rep["failures"])
    assert any("label" in f for f in rep["failures"])
    c = copy.deepcopy(a)
    c["validation_status"], c["conclusion"] = "FAIL_RESIDUAL", None
    assert not CMP.compare_verdicts(tmp_path / "a.json", _write(tmp_path, "c.json", c))["consistent"]
    d = copy.deepcopy(a)
    d["claims"][0]["conclusion"] = "NEGATIVE"
    assert not CMP.compare_verdicts(tmp_path / "a.json", _write(tmp_path, "d.json", d))["consistent"]
    e = copy.deepcopy(a)
    e["policy_sha256"] = "9" * 64
    assert any("policy_sha256" in f for f in
               CMP.compare_verdicts(tmp_path / "a.json", _write(tmp_path, "e.json", e))["failures"])
    f = copy.deepcopy(a)
    f["checks"] = f["checks"][:-1]
    assert any("one side only" in x for x in
               CMP.compare_verdicts(tmp_path / "a.json", _write(tmp_path, "f.json", f))["failures"])


def _run_dir(tmp: Path, name: str, v: dict, state_vm, f2_dev=None) -> Path:
    d = tmp / name
    (d / "jobs" / "int.island.tight").mkdir(parents=True)
    _write(d, "verdict.json", v)
    state = {"electric": {"ids": {"bus": ["1", "2"]}, "values": {"Vm": list(state_vm), "Va": [0.0, -0.01]}}}
    (d / "jobs" / "int.island.tight" / "outcome.json").write_text(json.dumps({"state": state}), encoding="utf-8")
    if f2_dev is not None:
        rows = [dict(c, detail=({"max_deviation": f2_dev, "abs_floor": 3.3129286485753e-10} if c["id"] == "F2"
                                else {})) for c in v["checks"]]
        (d / "checks.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return d


def test_a_1e6_relative_state_difference_is_inconsistent(tmp_path):
    a = verdict()
    b = copy.deepcopy(a)
    b["published"][0]["ours"] = a["published"][0]["ours"] * (1 + 1e-6)     # a state-derived value
    rep = CMP.compare_verdicts(_write(tmp_path, "a.json", a), _write(tmp_path, "b.json", b))
    assert not rep["consistent"] and any("BARRY-C-EL-IPSA" in f for f in rep["failures"])
    # stored candidate states of two run directories: 1e-6 relative on |V| is beyond T1-NUM, 1e-13 is not
    da = _run_dir(tmp_path, "mac", a, [1.0, 0.99])
    db = _run_dir(tmp_path, "gpu-host", a, [1.0, 0.99 * (1 + 1e-6)])
    rep2 = CMP.compare_verdicts(da, db)
    assert not rep2["consistent"] and any(f.startswith("state int.island.tight") for f in rep2["failures"])
    assert rep2["compared"]["states"] == 1
    dc = _run_dir(tmp_path, "k4080b", a, [1.0, 0.99 + 1e-13])
    assert CMP.compare_verdicts(da, dc)["consistent"]


def test_an_agree_ratio_difference_is_only_a_warning(tmp_path):
    a = verdict()
    b = copy.deepcopy(a)
    _set(b, "AGREE", value=0.00523)                # gates_v1: diagnostic ratios of round-off differences
    _set(b, "J", value=1.18e-7)
    _set(b, "XM", value=7.9e-4)
    _set(b, "F4", value=1.46)
    rep = CMP.compare_verdicts(_write(tmp_path, "a.json", a), _write(tmp_path, "b.json", b))
    assert rep["consistent"], rep["failures"]
    flagged = {w.split()[1].split("/")[0] for w in rep["warnings"] if "diagnostic" in w}
    assert flagged == {"AGREE", "J", "XM", "F4"}
    c = _set(copy.deepcopy(a), "AGREE", status="FAIL", label="ALTERNATE_SOLUTION")
    assert not CMP.compare_verdicts(tmp_path / "a.json", _write(tmp_path, "c.json", c))["consistent"]


def test_f2_ratios_of_a_cross_build_replay_compare_on_their_deviations(tmp_path):
    """A trusted-only re-judge on another build (gpu-host re-judging the Mac's stored Liu jobs): the F2 ratio moves
    from 0.0 to 9.8e-3.  From verdicts alone both ratios are <= 1 (deviations within the registered floor of their
    thresholds): a warning.  With checks.jsonl on both sides the max deviations (0 vs 2e-12 MW) are compared with the
    replay's registered floor (D3); a 1e-8 MW deviation is beyond it.  Failing ratios are compared by T1-NUM."""
    a = verdict()
    b = _set(copy.deepcopy(a), "F2", value=9.839046979994666e-3)
    rep0 = CMP.compare_verdicts(_write(tmp_path, "a.json", a), _write(tmp_path, "b.json", b))
    assert rep0["consistent"] and any("F2 ratio" in w for w in rep0["warnings"]), rep0
    fa = _set(copy.deepcopy(a), "F2", value=2.0, status="FAIL", label="REPLAY_DEVIATION")
    fb = _set(copy.deepcopy(a), "F2", value=2000.0, status="FAIL", label="REPLAY_DEVIATION")
    assert not CMP.compare_verdicts(_write(tmp_path, "fa.json", fa), _write(tmp_path, "fb.json", fb))["consistent"]
    da = _run_dir(tmp_path, "mac", a, [1.0, 0.99], f2_dev=0.0)
    db = _run_dir(tmp_path, "linux", b, [1.0, 0.99], f2_dev=2e-12)
    rep = CMP.compare_verdicts(da, db)
    assert rep["consistent"], rep["failures"]
    assert any("F2 ratio" in w for w in rep["warnings"])
    dc = _run_dir(tmp_path, "bad", b, [1.0, 0.99], f2_dev=1e-8)
    assert not CMP.compare_verdicts(da, dc)["consistent"]


def test_main_exit_codes_and_rejudge_documents(tmp_path, capsys):
    a = _write(tmp_path, "a.json", verdict())
    flip = _set(verdict(), "SILENT", status="FAIL", label="SILENT_BAD_STATE")
    b = _write(tmp_path, "b.json", flip)
    rj = _write(tmp_path, "rejudge.json", {"same_core_as_stored": True, "verdict": verdict()})
    assert CMP.main([str(a), str(rj)]) == 0
    assert CMP.main([str(a), str(b), "--out", str(tmp_path / "rep.json")]) == 1
    assert json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))["consistent"] is False
    assert CMP.main([str(a), str(tmp_path / "missing.json")]) == 2
    _write(tmp_path, "notverdict.json", {"x": 1})
    assert CMP.main([str(a), str(tmp_path / "notverdict.json")]) == 2
    assert CMP.main([str(a)]) == 2
    capsys.readouterr()
