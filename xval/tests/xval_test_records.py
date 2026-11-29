"""xval records: written once, never overwritten, judged with cases/s6/s6_policy.py, flagged complete / partial /
exploratory / invalid / not_run / error. Pure: a synthetic policy, fake compute functions, a provenance stub; no gate
of the registered policy is run and no engine is imported (the registered policy is only read).

Run: python -m xval selftest (or python -m pytest xval/tests/xval_test_*.py). The files are not named test_*.py so
that the root suite's layout check (cases/tests/test_repo_layout.py: no test directory outside the root testpaths)
holds while xval/tests is not a root testpath."""
import base64
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import xval                                                    # noqa: E402
from xval import Blocked, Harness, Result                      # noqa: E402
from xval.policy import PolicyError, PolicySet, helper         # noqa: E402
from xval.provenance import Provenance, files_digest, sha256_file  # noqa: E402
from xval.registered import CASE_STATES, FLOOR_SETTINGS, GATE_EXTRAS, GATE_STATES, SETTING_CHECKS, has_all  # noqa: E402,E501
from xval.store import RecordExists                            # noqa: E402
from xval.testing import (EXT_OK, GAS_TIGHT, TIGHT_M2, StubProvenance, heat_result,  # noqa: E402
                          leg_result, write_synthetic_repo)

S6 = helper()
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def h(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance())


def _lines(h, area):
    return h.store.read_lines(h.store.shard(area))


def test_record_and_shard_line_are_written_with_the_registration(h):
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1e-12), area="heat")
    p = Path(rec["record_path"])
    on_disk = json.loads(p.read_text())
    assert p == h.store.root / "records" / "SYN-A-TESPY" / f"{rec['execution_id']}.json"
    assert hashlib.sha256(p.read_bytes()).hexdigest() == rec["record_sha256"]
    pf = h.policies.current
    assert on_disk["policy"] == {"file": pf.rel, "sha256": pf.sha256, "policy_version": "2.0.0",
                                 "status": "registered", "sidecar_ok": True}
    want = hashlib.sha256(json.dumps(S6.gate_registration(pf.doc, "SYN-A-TESPY"), sort_keys=True,
                                     separators=(",", ":"), ensure_ascii=False, default=str).encode()).hexdigest()
    assert on_disk["registration"]["digest"] == want
    for k in ("stage", "tier", "kind", "label", "report_only", "case", "run_settings", "codes", "env", "host", "repo",
              "command", "started_utc", "ended_utc", "quantities", "gate_verdict", "evidence_class", "flags",
              "outputs", "notes", "compute", "harness"):
        assert k in on_disk, k
    assert on_disk["label"] == {"key": "code_vs_code_public", "text": "code-vs-code, public data"}
    assert on_disk["case"]["case_id"] == "syn/heat_public"
    assert on_disk["case"]["file_sha256"] == sha256_file(h.repo / "cases/benchmarks/syn_heat.json")
    assert on_disk["repo"]["commit"] == "c5" and "diff_sha256" in on_disk["repo"] and "untracked_sha256" in on_disk["repo"]
    assert on_disk["repo_after"]["changed_during_run"] is False
    assert on_disk["codes"]["iescore"]["version"] == "0.0.test"
    assert on_disk["states"]["verified"] and on_disk["states"]["basis"].startswith("case file states")
    assert on_disk["outcome"] == "pass" and on_disk["flags"] == {"complete": True, "partial": False,
                                                                  "exploratory": False, "invalid": None}
    assert on_disk["gate_verdict"]["basis"] == "s6_policy.gate_passes" and on_disk["gate_verdict"]["decides"]
    assert on_disk["env"]["conda_env"] == "stub-env" and on_disk["host"]["alias"] == "stubhost"
    assert on_disk["run_settings"]["iescore_M2_tight"]["values"] == TIGHT_M2
    q = on_disk["quantities"]["heat_m_kg_s"]
    assert q["passed"] and q["n"] == 4 and math.isclose(q["max_abs_diff"], 1e-12, rel_tol=1e-2)
    assert q["tolerance"] == {"abs": 1e-9, "rel_floor": 1.0} and q["n_outside_bound"] == 0
    (line,) = _lines(h, "heat")
    assert line["execution_id"] == rec["execution_id"] and line["record_sha256"] == rec["record_sha256"]
    assert line["record"] == f"records/SYN-A-TESPY/{rec['execution_id']}.json"


def test_records_are_never_overwritten_and_shards_only_grow(h):
    r1 = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    r2 = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1.0), area="heat")
    assert r1["execution_id"] != r2["execution_id"]
    assert [r1["outcome"], r2["outcome"]] == ["pass", "fail"]
    assert [ln["execution_id"] for ln in _lines(h, "heat")] == [r1["execution_id"], r2["execution_id"]]
    before = Path(r1["record_path"]).read_bytes()
    with pytest.raises(RecordExists):
        h.store.write_record("SYN-A-TESPY", r1["execution_id"], {"tampered": True})
    with pytest.raises(ValueError):                         # xval 1.3.1: a side file is never named like a record
        h.store.write_side("SYN-A-TESPY", r1["execution_id"], "json", b"{}")
    h.store.write_side("SYN-A-TESPY", r1["execution_id"], "out.txt", b"x")
    with pytest.raises(RecordExists):                       # nor is an existing side file replaced
        h.store.write_side("SYN-A-TESPY", r1["execution_id"], "out.txt", b"y")
    assert Path(r1["record_path"]).read_bytes() == before
    h.prov.commit = "c4"
    ids = iter([r1["execution_id"]])
    h.new_id = lambda: next(ids)                              # a colliding id is refused, nothing replaced
    with pytest.raises(RecordExists):
        h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert Path(r1["record_path"]).read_bytes() == before


def test_the_diff_of_the_tree_is_stored_next_to_the_record(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    h = Harness(repo=repo, results=tmp_path / "res", policy_dir=repo / "cases/s6",
                provenance=StubProvenance(diff=b"diff --git a/x b/x\n+1\n"))
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    diff = h.store.root / rec["repo"]["diff_file"]
    assert diff.read_bytes() == b"diff --git a/x b/x\n+1\n"
    assert rec["repo"]["diff_sha256"] == hashlib.sha256(diff.read_bytes()).hexdigest()


def test_the_verdict_comes_from_s6_policy_gate_passes(h, monkeypatch):
    calls = []
    real = h.s6.gate_passes

    def spy(tol, e, r):
        calls.append(dict(tol))
        return real(tol, e, r)
    monkeypatch.setattr(h.s6, "gate_passes", spy)
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert rec["outcome"] == "pass"
    assert {"heat_m_kg_s": {"abs": 1e-9, "rel_floor": 1.0}, "heat_Ts_K": {"abs": 1e-9}} in calls
    monkeypatch.setattr(h.s6, "gate_passes", lambda tol, e, r: False)       # the harness follows the checker
    assert h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")["outcome"] == "fail"


def test_tolerance_semantics_rel_floor_nan_and_exact(h):
    # rel_floor: 1e-9 * max(1, |ref|): a 3e-8 error on a 40 kg/s flow passes, the same error on -3 kg/s fails
    m = np.array([-3.0, 40.0])
    t = np.array([60.0, 70.0])
    ok = h.run_gate("SYN-A-TESPY", lambda: Result(engine={"heat_m_kg_s": m + [0, 3e-8], "heat_Ts_K": t},
                                                   reference={"heat_m_kg_s": m, "heat_Ts_K": t}, states=["s1", "s2"],
                                                   settings=heat_result()["settings"]), area="heat")
    bad = h.run_gate("SYN-A-TESPY", lambda: Result(engine={"heat_m_kg_s": m + [3e-8, 0], "heat_Ts_K": t},
                                                    reference={"heat_m_kg_s": m, "heat_Ts_K": t}, states=["s1", "s2"],
                                                    settings=heat_result()["settings"]), area="heat")
    assert ok["outcome"] == "pass" and bad["outcome"] == "fail"
    assert bad["quantities"]["heat_m_kg_s"]["n_outside_bound"] == 1
    assert bad["quantities"]["heat_m_kg_s"]["worst"]["index"] == 0
    nan = h.run_gate("SYN-A-TESPY", lambda: heat_result(dT=float("nan")), area="heat")
    assert nan["outcome"] == "fail" and nan["quantities"]["heat_Ts_K"]["nonfinite"] == 4
    ex = dict(states=["s1", "s2"], settings={"iescore_M2_tight": dict(TIGHT_M2)})
    same = h.run_gate("SYN-C-REV", lambda: dict(engine={"heat_reversed_pipe_set": {6, 24, 27}},
                                                reference={"heat_reversed_pipe_set": {27, 24, 6}}, **ex), area="heat")
    diff = h.run_gate("SYN-C-REV", lambda: dict(engine={"heat_reversed_pipe_set": {6, 24}},
                                                reference={"heat_reversed_pipe_set": {6, 24, 27}}, **ex), area="heat")
    assert same["outcome"] == "pass" and diff["outcome"] == "fail"
    assert diff["quantities"]["heat_reversed_pipe_set"]["reference_only"] == [27]


def test_negative_control_is_judged_at_gate_level(h):
    """min_abs: the gate passes when the MAXIMUM difference is at least min_abs, although most elements agree
    (element by element it would fail), and never on a non-finite value."""
    ref = np.zeros(10)
    eng = ref.copy()
    eng[3] = 0.0363
    st = dict(states=["s1", "s2"], settings={"iescore_M2_tight": dict(TIGHT_M2)})
    neg = h.run_gate("SYN-NEG", lambda: dict(engine={"heat_m_kg_s": eng}, reference={"heat_m_kg_s": ref}, **st),
                     area="d1")
    assert neg["outcome"] == "pass" and neg["flags"]["complete"]
    assert math.isclose(neg["quantities"]["heat_m_kg_s"]["ratio_to_min_abs"], 36.3)
    with pytest.raises(ValueError):
        S6.within({"min_abs": 1e-3}, 0.0, 0.0)                # the checker refuses element-wise min_abs
    small = h.run_gate("SYN-NEG", lambda: dict(engine={"heat_m_kg_s": ref + 1e-6}, reference={"heat_m_kg_s": ref},
                                               **st), area="d1")
    assert small["outcome"] == "fail"
    inf = eng.copy()
    inf[0] = float("inf")
    assert h.run_gate("SYN-NEG", lambda: dict(engine={"heat_m_kg_s": inf}, reference={"heat_m_kg_s": ref}, **st),
                      area="d1")["outcome"] == "fail"


def test_partial_runs_are_logged_but_not_complete(h):
    st = heat_result()
    only_m = h.run_gate("SYN-A-TESPY", lambda: dict(engine={"heat_m_kg_s": st["engine"]["heat_m_kg_s"]},
                                                    reference={"heat_m_kg_s": st["reference"]["heat_m_kg_s"]},
                                                    states=["s1", "s2"], settings=st["settings"]), area="heat")
    assert only_m["outcome"] == "pass" and only_m["flags"]["partial"] and not only_m["flags"]["complete"]
    assert only_m["not_evaluated"] == ["heat_Ts_K"] and not only_m["gate_verdict"]["decides"]
    one_state = h.run_gate("SYN-A-TESPY", lambda: heat_result(states=["s1"]), area="heat")
    assert one_state["flags"]["partial"] and one_state["states"]["missing"] == ["s2"]
    no_states = h.run_gate("SYN-A-TESPY", lambda: heat_result(states=None), area="heat")
    assert no_states["flags"]["partial"]
    loose = dict(heat_result()["settings"], iescore_M2_tight=dict(TIGHT_M2, tol_q=1e-11))
    at_defaults = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=loose), area="heat")
    assert at_defaults["flags"]["partial"]
    assert any("tol_q" in r for r in at_defaults["partial_reasons"])
    missing_setting = {k: v for k, v in heat_result()["settings"].items() if k != "tespy"}
    r = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=missing_setting), area="heat")
    assert r["flags"]["partial"] and "run setting tespy not reported" in r["partial_reasons"]
    unreg = dict(heat_result()["settings"], pandapipes={})
    assert h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=unreg), area="heat")["flags"]["partial"]
    residual = dict(heat_result()["settings"], external_tight={"achieved_residual": 1e-9})
    assert h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=residual), area="heat")["flags"]["partial"]
    declared = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat", partial="engine at its defaults")
    assert declared["flags"]["partial"] and declared["partial_reasons"] == ["declared partial: engine at its defaults"]
    # settings declared up front count as reported
    up = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings={}), area="heat", settings=heat_result()["settings"])
    assert up["flags"]["complete"]


def test_exploratory_label_does_not_exempt_a_complete_run(h):
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1.0), area="heat", exploratory=True)
    assert rec["outcome"] == "fail"
    assert rec["flags"]["exploratory"] and rec["flags"]["complete"]


def test_invalid_executions_are_logged(h, tmp_path):
    mis = h.run_gate("SYN-A-TESPY", lambda: dict(engine={"heat_m_kg_s": [1.0, 2.0], "heat_Ts_K": [1.0]},
                                                 reference={"heat_m_kg_s": [1.0], "heat_Ts_K": [1.0]},
                                                 states=["s1", "s2"], settings=heat_result()["settings"]), area="heat")
    assert mis["outcome"] == "invalid" and "engine values" in mis["flags"]["invalid"]
    unk = h.run_gate("SYN-A-TESPY", lambda: dict(engine={"heat_Tr_K": [1.0]}, reference={"heat_Tr_K": [1.0]}),
                     area="heat")
    assert unk["outcome"] == "invalid" and "not registered" in unk["flags"]["invalid"]
    junk = h.run_gate("SYN-A-TESPY", lambda: 42, area="heat")
    assert junk["outcome"] == "invalid"
    unreadable = h.run_gate("SYN-A-TESPY", lambda: heat_result(shared_inputs={"K": {"array": ["a"], "origin": "x"}}),
                            area="heat")
    assert unreadable["outcome"] == "invalid" and "not evaluable" in unreadable["flags"]["invalid"]
    two_d = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=np.zeros((4, 1))), area="heat")
    assert two_d["outcome"] == "invalid"
    repo = write_synthetic_repo(tmp_path / "repo2")
    noprov = Harness(repo=repo, results=tmp_path / "r2", policy_dir=repo / "cases/s6",
                     provenance=StubProvenance(invalid="no repository provenance"))
    r = noprov.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert r["outcome"] == "invalid" and not r["flags"]["complete"] and r["gate_verdict"]["passed"] is True
    for x in (mis, unk, junk, r):
        assert Path(x["record_path"]).is_file()


def test_blocked_error_and_to_be_imported_are_logged(h):
    called = []
    pend = h.run_gate("PEND-A-PANDAPIPES", lambda: called.append(1), area="pp")
    assert pend["outcome"] == "not_run" and "to_be_imported" in pend["blocked_reason"] and not called
    def blocked():
        raise Blocked("pandapipes cannot express constant lambda")
    b = h.run_gate("GAS-A-PANDAPIPES", blocked, area="gas")
    assert b["outcome"] == "not_run" and b["blocked_reason"] == "pandapipes cannot express constant lambda"
    assert h.run_gate("GAS-A-PANDAPIPES", lambda: Blocked("returned"), area="gas")["blocked_reason"] == "returned"
    lb = h.log_blocked("SYN-A-SEASON", area="legacy", reason="tight legacy states not produced")
    assert lb["outcome"] == "not_run" and not lb["flags"]["complete"]

    def boom():
        raise RuntimeError("solver diverged")
    e = h.run_gate("SYN-A-TESPY", boom, area="heat")
    assert e["outcome"] == "error" and e["error"]["type"] == "RuntimeError" and "solver diverged" in e["error"]["traceback"]
    assert {ln["outcome"] for ln in _lines(h, "heat")} == {"error"}


def test_report_only_gate_never_decides(h):
    rec = h.run_gate("SYN-R-OWN", lambda: dict(engine={"heat_Ts_K": [1.0]}, reference={"heat_Ts_K": [1.0]},
                                               states=["s1", "s2"], settings=heat_result()["settings"]), area="heat")
    assert rec["outcome"] == "pass" and rec["flags"]["complete"] and not rec["gate_verdict"]["decides"]
    assert rec["report_only"]


def test_fallback_tolerances_and_sample_states(h):
    st = {"iescore_gas_tight": dict(GAS_TIGHT), "pandapipes": {"version": "0.16.0"}, "external_tight": dict(EXT_OK)}
    p = np.array([5.0, 4.9])
    rec = h.run_gate("GAS-A-PANDAPIPES", lambda: dict(engine={"gas_p_MPa": p * (1 + 5e-7)}, reference={"gas_p_MPa": p},
                                                      states=["g1"], settings=st, fallback="no constant lambda"),
                     area="gas")
    assert rec["outcome"] == "pass" and rec["fallback"]["counts_as_tier"] == "none"
    assert rec["quantities"]["gas_p_MPa"]["tolerance"] == {"rel": 1e-6}
    tight = h.run_gate("GAS-A-PANDAPIPES", lambda: dict(engine={"gas_p_MPa": p * (1 + 5e-7)},
                                                        reference={"gas_p_MPa": p}, states=["g1"], settings=st),
                       area="gas")
    assert tight["outcome"] == "fail"
    times = ["2019-01-01 00:00", "2019-01-01 00:15", "2019-01-01 00:30"]
    s = {"iescore_M2_tight": dict(TIGHT_M2)}
    full = h.run_gate("SYN-A-SEASON", lambda: dict(engine={"heat_Ts_K": [1.0] * 3}, reference={"heat_Ts_K": [1.0] * 3},
                                                   states=times, settings=s,
                                                   deviations=[{"state": times[1], "reason": "not converged"}]),
                      area="legacy")
    assert full["flags"]["complete"] and full["states"]["verified"] and full["deviations"]
    short = h.run_gate("SYN-A-SEASON", lambda: dict(engine={"heat_Ts_K": [1.0]}, reference={"heat_Ts_K": [1.0]},
                                                    states=times[:1], settings=s), area="legacy")
    assert short["flags"]["partial"] and short["states"]["missing"] == times[1:]


def test_shared_inputs_are_hashed_and_private_values_are_not_written(h):
    K = np.array([1.5, 2.5, 3.5])
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(shared_inputs={"K": {"array": K, "origin": "engine Colebrook"}}),
                     area="heat")
    assert rec["shared_inputs"]["K"]["sha256"] == hashlib.sha256(K.astype("<f8").tobytes()).hexdigest()
    assert "engine" in rec["quantities"]["heat_m_kg_s"]["worst"]
    no_origin = h.run_gate("SYN-A-TESPY", lambda: heat_result(shared_inputs={"K": {"array": K}}), area="heat")
    assert no_origin["flags"]["partial"]
    h.policies.current.index["SYN-A-TESPY"][0]["public"] = False       # as for a private case (D1, IES134)
    priv = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1e-12), area="heat")
    w = priv["quantities"]["heat_m_kg_s"]["worst"]
    assert "engine" not in w and "reference" not in w and "abs_diff" in w


def test_gate_env_is_set_only_inside_the_execution(h, monkeypatch):
    monkeypatch.delenv(xval.GATE_ENV, raising=False)
    seen = []

    def compute():
        import os
        seen.append(os.environ.get(xval.GATE_ENV))
        return heat_result()
    rec = h.run_gate("SYN-A-TESPY", compute, area="heat", gate_env=True)
    import os
    assert seen == ["1"] and os.environ.get(xval.GATE_ENV) is None and rec["gate_env"]["set_by_harness"]
    h.run_gate("SYN-A-TESPY", compute, area="heat")
    assert seen == ["1", None]


def test_policy_problems_refuse_before_running(h):
    with pytest.raises(PolicyError):
        h.run_gate("NO-SUCH-GATE", lambda: heat_result(), area="heat")
    side = h.policy_dir / "policy_v2.yaml.sha256"
    side.write_text("0" * 64 + "  policy_v2.yaml\n")
    h2 = Harness(repo=h.repo, results=h.store.root, policy_dir=h.policy_dir, provenance=h.prov)
    called = []
    with pytest.raises(PolicyError):
        h2.run_gate("SYN-A-TESPY", lambda: called.append(1), area="heat")
    assert not called and not h.store.shard("heat").exists()
    with pytest.raises(ValueError):
        h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="Bad Area")


def test_registered_gates_run_only_into_the_official_results_tree(tmp_path):
    """No preview runs: a gate of the registered policy cannot be executed into another results tree."""
    h = Harness(repo=REPO, results=tmp_path / "elsewhere", policy_dir=REPO / "cases/s6", provenance=StubProvenance())
    called = []
    with pytest.raises(PolicyError):
        h.run_gate("SYN-A-TESPY", lambda: called.append(1), area="heat")
    with pytest.raises(PolicyError):
        h.run_pytest({"SYN-A-TESPY": {}}, ["x"], area="heat", reason="x")
    assert not called and not (tmp_path / "elsewhere").exists()


def test_log_partial_writes_a_partial_record_under_the_cited_version(h):
    rec = h.log_partial("SYN-A-SOLUTIL", area="disclosed", outcome="pass", quantities=["heat_m_kg_s"],
                        reason="a test held the engine at its defaults", policy="1.0.0", execution_id="v1-x",
                        command="pytest x", run_date="2026-01-02", repo={"source": "disclosure", "commit": "c1"},
                        host={"alias": "Mac"}, evidence_class="F", evidence=["[F] policy:1"], capture=False)
    assert rec["policy"]["policy_version"] == "1.0.0"
    assert rec["registration"]["digest"] == h.policies.files[0].digest("SYN-A-SOLUTIL")
    assert rec["registration"]["digest"] != h.policies.current.digest("SYN-A-SOLUTIL")
    assert rec["flags"] == {"complete": False, "partial": True, "exploratory": False, "invalid": None}
    assert rec["outcome"] == "pass" and rec["evidence_class"] == "F" and rec["not_evaluated"] == ["heat_Ts_K"]
    with pytest.raises(ValueError):
        h.log_partial("SYN-A-SOLUTIL", area="disclosed", outcome="maybe", quantities=[], reason="x")
    with pytest.raises(ValueError):
        h.log_partial("SYN-A-SOLUTIL", area="disclosed", outcome="pass", quantities=["heat_Tr_K"], reason="x")


def test_registered_setting_fragments_are_in_the_registered_policy():
    """Every concrete-value check, extra entry and registered state list quotes text of the registered policy in
    force (applied, not silently skipped), and the extra entries apply to version 1's entry too."""
    pols = PolicySet()
    cur = pols.current
    for name, spec in SETTING_CHECKS.items():
        if name in FLOOR_SETTINGS and name not in cur.doc["run_settings"]:
            continue            # decision D3: registered by policy_v3; once registered, its text must hold the fragments
        what = cur.doc["run_settings"][name]["what"]
        assert has_all(what, spec["fragments"]), name
    spec = GATE_EXTRAS["IES134-LEG-TIGHT"]
    for pf in pols.files:
        case, gate = pf.index["IES134-LEG-TIGHT"]
        assert has_all(gate["compared"], spec["entries_fragments"] + spec["subsets_fragments"]), pf.version
    for cid, sp in CASE_STATES.items():
        case = next(c for c in cur.doc["cases"] if c["case_id"] == cid)
        assert has_all(case["data_source"], sp["fragments"]), cid
    for gid, sp in GATE_STATES.items():
        assert has_all(cur.index[gid][1]["compared"], sp["fragments"]), gid


def test_leg_tight_extras_follow_the_pinned_table(tmp_path):
    """IES134-LEG-TIGHT: the table entries and the zero-demand-leaf exception come from the pinned legacy table."""
    from xval.registered import gate_extras
    cur = PolicySet().current
    case, gate = cur.index["IES134-LEG-TIGHT"]
    table = REPO / "cases/reference/iescore_legacy_abc1-4.json"
    if not table.exists():
        pytest.skip("legacy reference table removed (public release layout)")
    ex = gate_extras(gate, case, REPO, sha256_file)
    assert ex["gas_f_m3_h@zero_demand_leaves"]["tolerance"] == {"abs": 1e-6}
    assert ex["table:CCHP_G"]["tolerance"] == {"abs": 1e-7} and len(ex) == 7
    fake = tmp_path / "cases/reference"
    fake.mkdir(parents=True)
    (fake / "iescore_legacy_abc1-4.json").write_text(table.read_text().replace("1e-06", "1e-05", 1))
    with pytest.raises(ValueError):
        gate_extras(gate, case, tmp_path, sha256_file)


def test_stamp_provenance_detects_a_changed_snapshot(tmp_path):
    """A server snapshot cites the stamped commit and diff only while its files equal the stamp."""
    repo = tmp_path / "snap"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text("x = 1\n")
    (repo / "data.json").write_text("{}")
    diff = b"diff --git a/pkg/a.py b/pkg/a.py\n"
    tree = {p: sha256_file(repo / p) for p in ("pkg/a.py", "data.json")}
    stamp = {"stamp_schema": "ai4r-s6-xval-stamp", "stamp_version": 1, "created_utc": "t",
             "repo": {"commit": "abc1234", "commit_short": "abc1234", "dirty": True,
                      "diff_sha256": hashlib.sha256(diff).hexdigest(), "untracked": [],
                      "untracked_sha256": files_digest([])},
             "diff_b64": base64.b64encode(diff).decode(), "tree": tree,
             "tree_sha256": files_digest([{"path": k, "sha256": v} for k, v in tree.items()])}
    (repo / ".xval_stamp.json").write_text(json.dumps(stamp))
    prov = Provenance(repo, repo / "xval" / "results" / "s6")
    state, d, bad = prov.repo_state()
    assert bad is None and state["source"] == "stamp" and state["commit"] == "abc1234" and d == diff
    (repo / "extra.py").write_text("y = 2\n")
    state, _, bad = prov.repo_state()
    assert bad is None and state["n_unstamped_py_files"] == 1
    (repo / "pkg" / "a.py").write_text("x = 2\n")
    state, _, bad = prov.repo_state()
    assert bad and state["tree_mismatch"] == ["pkg/a.py"] and not state["tree_verified"]
    (repo / ".xval_stamp.json").unlink()
    state, _, bad = prov.repo_state()
    assert state["source"] == "none" and "no repository provenance" in bad


def test_registered_states_of_the_registered_policy():
    """Gates of cases without a state list are checked against the registered states (rule R3); sample gates
    against the registered sample file."""
    h = Harness(repo=REPO, results=Path("/nonexistent-xval-results"), policy_dir=REPO / "cases/s6",
                provenance=StubProvenance())
    pf = h.policies.current

    def exp(gid):
        case, gate = pf.index[gid]
        return h.expected_states(pf, case, gate)[0]
    assert exp("IES134-LEG-TIGHT") == exp("IES134-LEG-DEFAULT") == ["abc1", "abc2", "abc3", "abc4"]
    assert exp("IES134-A-TESPY") == [f"{p}/abc{k}" for p in ("legacy", "corrected") for k in (1, 2, 3, 4)]
    reg30 = exp("IES134-M3-REG30")
    assert len(reg30) == 30 and reg30[0] == "2019-01-17 19:00"
    season = pf.doc["samples"][pf.index["IES134-SEASON-DEFAULT"][1]["sample"]]       # season60 (v2), season58 (v3)
    assert len(exp("IES134-SEASON-DEFAULT")) == season["count"] >= 58 and len(exp("IES134-R-FAIL21")) == 10
    assert exp("MP9-A-MATPOWER") == exp("MP118-A-INDEP") == ["base"]
    assert exp("BARRY-C-SLACK") == ["sincal_heat_only"] and exp("SYN-A-TESPY") == ["base"]
    if (REPO / "cases/reference/honglin_d1/honglin_d1_heat.json").is_file():      # private file, removable
        assert exp("D1-A-M2") == ["d1_base"]
    from xval.cli import describe
    d = describe(h, "IES134-LEG-TIGHT")
    assert d["states"] == ["abc1", "abc2", "abc3", "abc4"] and d["entries"]["gas_f_m3_h@zero_demand_leaves"] == {"abs": 1e-6}
    assert d["run_settings"]["iescore_electric_matpower_iterate"]["checked_values"] == {"tol": "== 1e-10",
                                                                                       "max_it": "== 30"}
    assert describe(h, "PP-HEAT-C")["runnable"] is False


def test_element_exception_and_table_entries(h):
    """IES134-LEG-TIGHT's registered element exception: only the table's zero-demand leaves are gated at the
    table's looser bound; the table entries are required for a complete run."""
    ok = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(), area="legacy")
    assert ok["outcome"] == "pass" and ok["flags"]["complete"], ok["partial_reasons"]
    q = ok["quantities"]["gas_f_m3_h@zero_demand_leaves"]
    assert q["tolerance"] == {"abs": 1e-6} and q["members"] == ["G78", "G87"]
    assert q["tolerance_source"].endswith("test_tolerances.tight.f_pipeG_zero_demand_leaves")
    assert ok["quantities"]["table:CCHP_G"]["tolerance"] == {"abs": 1e-7}
    assert ok["states"]["verified"] and ok["states"]["basis"].startswith("case data_source")
    # the same 5e-7 error on an ordinary pipe fails (1e-7)
    assert h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(d_main=5e-7), area="legacy")["outcome"] == "fail"
    stray = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(leaf_labels=("G78", "G87", "G5")), area="legacy")
    assert stray["outcome"] == "invalid" and "not registered members" in stray["flags"]["invalid"]
    short = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(leaf_labels=("G78",)), area="legacy")
    assert short["outcome"] == "invalid" and "missing from the exception" in short["flags"]["invalid"]
    leak = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(main_labels=("G1", "G87")), area="legacy")
    assert leak["outcome"] == "invalid" and "stricter bound" in leak["flags"]["invalid"]
    nolab = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(labels=False), area="legacy")
    assert nolab["outcome"] == "pass" and nolab["flags"]["partial"]
    notab = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(table=False), area="legacy")
    assert notab["flags"]["partial"] and "table:gen_Pg" in notab["not_evaluated"]
    one = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(states=["abc1"]), area="legacy")
    assert one["flags"]["partial"] and one["states"]["missing"] == ["abc2", "abc3", "abc4"]
    (h.repo / "cases/reference/iescore_legacy_abc1-4.json").write_text('{"changed": true}')
    moved = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(), area="legacy")
    assert moved["outcome"] == "invalid" and "is not the pinned" in moved["flags"]["invalid"]


def test_a_tree_that_changes_during_the_run_is_recorded(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    h = Harness(repo=repo, results=tmp_path / "res", policy_dir=repo / "cases/s6",
                provenance=StubProvenance(diffs=[b"", b"diff --git a/x b/x\n"]))
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert rec["repo_after"]["changed_during_run"] is True and rec["outcome"] == "pass"
    from xval import manifest as M
    m = M.build(h)
    assert m["integrity"]["tree_changed_during_run"] and m["summary"]["integrity_ok"]


def test_a_case_file_must_carry_the_sha256_its_data_source_pins(h):
    case = h.policies.current.index["SYN-A-TESPY"][0]
    case["data_status"] = "in_repo_elsewhere"
    case["data_source"] = "synthetic (sha256 " + sha256_file(h.repo / case["file"]) + ")"
    ok = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert ok["outcome"] == "pass" and ok["case"]["file_pin"]["matches"]
    case["data_source"] = "synthetic (sha256 " + "a" * 64 + ")"
    bad = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert bad["outcome"] == "invalid" and "data_source pins" in bad["flags"]["invalid"]


FAKE_TESTS = """import os
import pytest


def test_gate_a_pass():
    assert os.environ.get("AI4R_S6_GATE_RUN") == "1"


def test_gate_b_fail():
    assert False


@pytest.mark.skip(reason="guarded")
def test_gate_c_skip():
    pass
"""


def test_run_pytest_logs_every_gate_a_run_computes(h, monkeypatch):
    """One pytest run that computes several gates writes one partial record per gate, each with the outcome of
    its own test items; AI4R_S6_GATE_RUN is set for the subprocess only."""
    monkeypatch.delenv(xval.GATE_ENV, raising=False)
    (h.repo / "faketests").mkdir()
    (h.repo / "faketests" / "test_fake_gates.py").write_text(FAKE_TESTS)
    recs = h.run_pytest({"SYN-A-TESPY": {"tests": ["test_gate_a_pass"]},
                         "SYN-NEG": {"tests": ["test_gate_b_fail"], "quantities": ["heat_m_kg_s"]},
                         "SYN-R-OWN": {"tests": ["test_gate_c_skip"]},
                         "SYN-A-SEASON": {}},
                        ["faketests/test_fake_gates.py"], area="pytest", reason="unit test of run_pytest")
    out = {r["gate_id"]: r for r in recs}
    assert [out[g]["outcome"] for g in ("SYN-A-TESPY", "SYN-NEG", "SYN-R-OWN", "SYN-A-SEASON")] == \
        ["pass", "fail", "not_run", "fail"]
    for r in recs:
        assert not r["flags"]["complete"] and r["gate_env"]["set_by_harness"]
        assert Path(h.store.root / r["side_files"]["pytest.txt"]).is_file()
    assert out["SYN-A-TESPY"]["flags"]["partial"] and out["SYN-A-TESPY"]["extra"]["other_gates_of_this_run"]
    assert set(out["SYN-A-TESPY"]["quantities"]) == {"heat_m_kg_s", "heat_Ts_K"}
    import os
    assert os.environ.get(xval.GATE_ENV) is None
    with pytest.raises(ValueError):
        h.run_pytest({"SYN-NEG": {"quantities": ["heat_Tr_K"]}}, ["faketests"], area="pytest", reason="x")
