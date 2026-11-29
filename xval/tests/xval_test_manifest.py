"""xval manifest (SO-7): every execution under every policy version, R13 inheritance, R3 first complete run and
fixes, R5 coverage, the S6a sign-off evaluation and the log's integrity checks; plus the disclosed version-1 partial
executions of the registered policy_v2. Pure: synthetic policy and fake compute functions (the registered policy is
only read), a provenance stub; no gate is run. Run: python -m xval selftest."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from xval import Harness                                       # noqa: E402
from xval import manifest as M                                 # noqa: E402
from xval.disclosed import RUNS, import_disclosed              # noqa: E402
from xval.policy import POLICY_DIR, REPO                       # noqa: E402
from xval.testing import (EXT_OK, GAS_TIGHT, TIGHT_M2, StubProvenance, heat_result,  # noqa: E402
                          write_synthetic_repo)
from xval.transfer import merge                                # noqa: E402


def _unchanged_in(gid) -> list:
    """The registered versions whose registration of gid equals the one in force (rule R13), computed from the
    policy files themselves, so the tests hold for every later version in cases/s6 (S6a-2c review)."""
    from xval.policy import PolicySet
    pols = PolicySet(POLICY_DIR, REPO)
    cur = pols.current.digest(gid)
    return [pf.version for pf in pols.files if gid in pf.index and pf.digest(gid) == cur]

TIMES = ["2019-01-01 00:00", "2019-01-01 00:15", "2019-01-01 00:30"]


@pytest.fixture
def h(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance(commit="c3"))


def _neg(h, miss=0.0363):
    ref = np.zeros(5)
    eng = ref.copy()
    eng[2] = miss
    return h.run_gate("SYN-NEG", lambda: dict(engine={"heat_m_kg_s": eng}, reference={"heat_m_kg_s": ref},
                                              states=["s1", "s2"], settings={"iescore_M2_tight": dict(TIGHT_M2)}),
                      area="d1")


def _solutil(h, dm=0.0):
    s = {"iescore_M2_tight": dict(TIGHT_M2), "solutil_polish": {"ite_tol": 1e-10}, "external_tight": dict(EXT_OK)}
    return h.run_gate("SYN-A-SOLUTIL", lambda: heat_result(dm=dm, settings=s), area="heat")


def _season(h, deviations=None):
    return h.run_gate("SYN-A-SEASON", lambda: dict(engine={"heat_Ts_K": [1.0] * 3}, reference={"heat_Ts_K": [1.0] * 3},
                                                   states=TIMES, settings={"iescore_M2_tight": dict(TIGHT_M2)},
                                                   deviations=deviations or []), area="legacy")


def test_every_execution_is_listed_with_its_policy_version(h):
    a = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    b = h.run_gate("SYN-A-TESPY", lambda: heat_result(states=["s1"]), area="heat", exploratory=True)
    c = h.log_blocked("GAS-A-PANDAPIPES", area="gas", reason="no gas mode yet")
    d = h.run_gate("SYN-A-TESPY", lambda: (_ for _ in ()).throw(RuntimeError("x")), area="heat")
    e = h.log_partial("SYN-A-SOLUTIL", area="disclosed", outcome="pass", quantities=["heat_m_kg_s"], reason="v1 test",
                      policy="1.0.0", execution_id="v1-a", repo={"commit": "c1"}, capture=False, run_date="2026-01-01")
    m = M.build(h)
    ids = {x["execution_id"]: x for x in m["executions"]}
    assert set(ids) == {r["execution_id"] for r in (a, b, c, d, e)}
    assert ids["v1-a"]["policy_version"] == "1.0.0" and ids[a["execution_id"]]["policy_version"] == "2.0.0"
    assert ids[b["execution_id"]]["flags"]["partial"] and ids[c["execution_id"]]["outcome"] == "not_run"
    assert ids[d["execution_id"]]["outcome"] == "error"
    for x in m["executions"]:
        for k in ("gate_id", "stage", "tier", "kind", "label", "outcome", "evidence_class", "metrics", "source_hashes",
                  "policy_version", "policy_sha256", "repo_commit", "env", "host", "commit_descends_from_registration"):
            assert k in x, k
    assert m["summary"]["integrity_ok"] and m["summary"]["by_policy_version"] == {"1.0.0": 1, "2.0.0": 4}
    path, _ = M.write(h)
    assert json.loads(path.read_text())["manifest_schema"] == "ai4r-s6-xval-manifest"


def test_r13_inheritance_and_changed_gates(h):
    """A gate carried unchanged keeps its v1 runs (they count, the first complete one is its verdict); a gate that v2
    changes leaves its v1 runs under its earlier entry."""
    v1 = Harness(repo=h.repo, results=h.store.root, policy_dir=h.policy_dir, provenance=h.prov)
    v1.policies.files = v1.policies.files[:1]                          # a harness that still sees only v1
    old_t = v1.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1.0), area="heat")       # a v1 FAIL
    old_s = v1.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings={
        "iescore_M2_tight": dict(TIGHT_M2), "solutil_polish": {"ite_tol": 1e-10}, "external_tight": dict(EXT_OK)}),
        area="heat")
    assert old_t["policy"]["policy_version"] == "1.0.0"
    new_t = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")               # a v2 pass, later
    new_s = _solutil(h)
    m = M.build(h)
    gt, gs = m["gates"]["SYN-A-TESPY"], m["gates"]["SYN-A-SOLUTIL"]
    assert gt["registration_unchanged_in"] == ["1.0.0", "2.0.0"]
    assert gt["executions"] == [old_t["execution_id"], new_t["execution_id"]]
    assert gt["first_complete_run"]["execution_id"] == old_t["execution_id"]
    assert gt["verdict"] == "fail" and gt["status"] == "failed"       # the v1 failure stays the verdict (R3, R13)
    assert gs["registration_unchanged_in"] == ["2.0.0"]
    assert [x["execution_id"] for x in gs["earlier_entry_executions"]] == [old_s["execution_id"]]
    assert gs["executions"] == [new_s["execution_id"]] and gs["verdict"] == "pass"
    ex = {x["execution_id"]: x for x in m["executions"]}
    assert ex[old_s["execution_id"]]["counts_for_current"] is False and ex[old_t["execution_id"]]["counts_for_current"]


def test_first_complete_run_decides_until_a_recorded_fix(h):
    partial = h.run_gate("SYN-A-TESPY", lambda: heat_result(states=["s1"]), area="heat")    # partial: never decides
    first = h.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1.0), area="heat")             # first complete: fail
    later = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")                   # pass, no fix: no effect
    g = M.build(h)["gates"]["SYN-A-TESPY"]
    assert partial["flags"]["partial"]
    assert g["first_complete_run"]["execution_id"] == first["execution_id"] and g["verdict"] == "fail"
    assert later["execution_id"] in g["executions"] and g["latest"]["outcome"] == "pass"
    h.record_fix(["SYN-A-TESPY"], commit="c4", reason="engine fix in c4")
    g = M.build(h)["gates"]["SYN-A-TESPY"]
    assert g["verdict"] == "fail" and g["fixes"][0]["commit"] == "c4"   # no run after the fix at a descendant yet
    h.prov.commit = "c5"
    after = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    g = M.build(h)["gates"]["SYN-A-TESPY"]
    assert g["verdict_run"]["execution_id"] == after["execution_id"] and g["verdict"] == "pass"
    assert g["verdict_chain"] == [first["execution_id"], after["execution_id"]]
    assert g["first_complete_run"]["execution_id"] == first["execution_id"]          # still recorded


def test_coverage_lists_forced_gates_without_a_complete_run(h):
    h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    h.run_gate("SYN-A-SOLUTIL", lambda: heat_result(states=["s1"], settings={
        "iescore_M2_tight": dict(TIGHT_M2), "solutil_polish": {"ite_tol": 1e-10}, "external_tight": dict(EXT_OK)}),
        area="heat")                                                                    # partial only
    h.log_blocked("SYN-A-SEASON", area="legacy", reason="no legacy states")
    cov = M.build(h)["coverage"]
    a = cov["S6a"]
    assert set(a["forced"]) == {"SYN-A-TESPY", "SYN-A-SOLUTIL", "SYN-NEG", "SYN-C-REV", "SYN-A-SEASON"}
    assert a["passed"] == ["SYN-A-TESPY"] and not a["complete"]
    assert set(a["missing_complete_run"]) == {"SYN-A-SOLUTIL", "SYN-NEG", "SYN-C-REV", "SYN-A-SEASON"}
    assert a["missing_by_status"]["SYN-A-SOLUTIL"] == "partial_only"
    assert a["missing_by_status"]["SYN-A-SEASON"] == "blocked" and a["blocked"] == ["SYN-A-SEASON"]
    why = {x["gate_id"]: x["why"] for x in a["not_forced"]}
    assert why["SYN-R-OWN"].startswith("report_only") and "to_be_imported" in why["PEND-A-PANDAPIPES"]
    assert "to_be_imported" in why["PEND-C"]
    assert cov["S6b"]["forced"] == ["GAS-A-PANDAPIPES", "IES134-LEG-TIGHT"]   # SYN-C-COUPLED is report-only


def test_s6a_signoff_evaluation(h):
    m = M.build(h)
    it = m["signoff"]["S6a"]["items"]
    assert it["SO-1"]["status"] == "not_met" and it["SO-1"]["deciding"] == ["SYN-A-TESPY"]
    assert it["SO-3"]["status"] == "blocked"                             # its only gate is S6b
    assert it["SO-6"]["status"] == "not_met" and "no check record" in it["SO-6"]["reason"]
    assert it["SO-7"]["status"] == "not_met"                             # forced gates missing
    assert it["SO-8"]["status"] == "met" and "NOT in" in m["scope_statement"]["statement"]
    assert m["scope_statement"]["gates"][0]["gate_id"] == "SYN-C-COUPLED"
    h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    _neg(h)
    _solutil(h, dm=1.0)                                                  # SO-4 gate fails
    _season(h, deviations=[{"state": TIMES[0], "reason": "legacy loop not converged"}])
    h.run_gate("SYN-C-REV", lambda: dict(engine={"heat_reversed_pipe_set": {1}}, reference={"heat_reversed_pipe_set": {1}},
                                         states=["s1", "s2"], settings={"iescore_M2_tight": dict(TIGHT_M2)}), area="heat")
    h.log_check("SO-6", "cases/public_release_sim.py", command="python cases/public_release_sim.py", returncode=0)
    it = M.build(h)["signoff"]["S6a"]["items"]
    assert it["SO-1"]["status"] == "met" and it["SO-2"]["status"] == "met"
    assert it["SO-4"]["status"] == "not_met" and it["SO-4"]["deciding"] == ["SYN-A-SOLUTIL"]
    assert it["SO-5"]["status"] == "blocked" and "deviation" in it["SO-5"]["reason"]
    assert it["SO-6"]["status"] == "not_met" and "evaluator-independence" in it["SO-6"]["reason"]
    h.log_check("SO-6", "evaluator-independence grep test", command="pytest -k grep", returncode=0)
    m = M.build(h)
    assert m["signoff"]["S6a"]["items"]["SO-6"]["status"] == "met"
    # SO-7 is about the log: every forced gate has a complete run (a failed one is not missing), the log is sound
    assert m["signoff"]["S6a"]["items"]["SO-7"]["status"] == "met"
    assert m["coverage"]["S6a"]["failed"] == ["SYN-A-SOLUTIL"] and not m["coverage"]["S6a"]["complete"]
    assert not m["signoff"]["S6a"]["stage_complete"]


def test_signoff_never_counts_report_only_ineligible_or_fallback_runs(h):
    cur = h.policies.current
    # SO-3 any_of [GAS-A-PANDAPIPES] (S6b): even a passing run under the fallback never satisfies it
    st = {"iescore_gas_tight": dict(GAS_TIGHT), "pandapipes": {}, "external_tight": dict(EXT_OK)}
    h.run_gate("GAS-A-PANDAPIPES", lambda: dict(engine={"gas_p_MPa": [5.0]}, reference={"gas_p_MPa": [5.0]},
                                                states=["g1"], settings=st, fallback="no constant lambda"), area="gas")
    m = M.build(h)
    assert m["gates"]["GAS-A-PANDAPIPES"]["verdict"] == "pass"
    assert m["signoff"]["S6a"]["items"]["SO-3"]["status"] == "blocked"
    assert not M._usable("GAS-A-PANDAPIPES", m["gates"], "SO-3")
    # a gate with signoff_eligible false or report_only never satisfies an item
    gates = dict(m["gates"])
    gates["X"] = dict(gates["GAS-A-PANDAPIPES"], verdict_fallback=None, signoff_eligible=False)
    gates["Y"] = dict(gates["GAS-A-PANDAPIPES"], verdict_fallback=None, report_only=True)
    gates["Z"] = dict(gates["GAS-A-PANDAPIPES"], verdict_fallback=None)
    assert not M._usable("X", gates, "SO-1") and not M._usable("Y", gates, "SO-1") and M._usable("Z", gates, "SO-1")
    # a verdict under a fallback that counts as no tier satisfies no item at all
    assert not M._usable("GAS-A-PANDAPIPES", m["gates"], "SO-1")
    assert cur.version == "2.0.0"


def test_all_signoff_items_met_when_everything_passes(h):
    for g in ("SYN-A-TESPY",):
        h.run_gate(g, lambda: heat_result(), area="heat")
    _neg(h)
    _solutil(h)
    _season(h)
    h.run_gate("SYN-C-REV", lambda: dict(engine={"heat_reversed_pipe_set": {1}}, reference={"heat_reversed_pipe_set": {1}},
                                         states=["s1", "s2"], settings={"iescore_M2_tight": dict(TIGHT_M2)}), area="heat")
    for c in ("cases/public_release_sim.py", "evaluator-independence grep test"):
        h.log_check("SO-6", c, command=c, returncode=0)
    m = M.build(h)
    s = m["signoff"]["S6a"]
    assert m["coverage"]["S6a"]["complete"] and s["stage_complete"]
    assert s["met"] == ["SO-1", "SO-2", "SO-4", "SO-5", "SO-6", "SO-7", "SO-8"] and s["blocked"] == ["SO-3"]


def test_integrity_detects_tampering_deletion_and_foreign_commits(h, tmp_path):
    r = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert M.build(h)["summary"]["integrity_ok"]
    p = Path(r["record_path"])
    data = p.read_bytes()
    p.chmod(0o644)
    p.write_bytes(data.replace(b'"pass"', b'"fail"', 1))
    m = M.build(h)
    assert m["integrity"]["record_sha256_mismatch"] and not m["summary"]["integrity_ok"]
    assert m["gates"]["SYN-A-TESPY"]["verdict"] is None              # a tampered record never counts
    p.unlink()
    assert M.build(h)["integrity"]["shard_lines_without_record"]
    repo = write_synthetic_repo(tmp_path / "other")
    h2 = Harness(repo=repo, results=tmp_path / "res2", policy_dir=repo / "cases/s6",
                 provenance=StubProvenance(commit="c0", history=("c0", "c1", "c2", "c3", "c4", "c5"),
                                           regcommits={"policy_v1.yaml": "c1", "policy_v2.yaml": "c2"}))
    h2.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")    # c0 does not descend from c2
    m2 = M.build(h2)
    assert m2["integrity"]["commit_not_descending"] and m2["signoff"]["S6a"]["items"]["SO-7"]["status"] == "not_met"
    h2.prov.commit = "zz"                                             # unknown commit: unchecked
    h2.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    assert M.build(h2)["integrity"]["commit_unchecked"]


def test_merge_brings_server_records_without_overwriting(h, tmp_path):
    repo = h.repo
    server = Harness(repo=repo, results=tmp_path / "server_results", policy_dir=h.policy_dir,
                     provenance=StubProvenance(commit="c3", host="compute-host"))
    local = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    rs = server.run_gate("SYN-A-TESPY", lambda: heat_result(dm=1e-12), area="heat")
    rep = merge(h, server.store.root)
    assert rep["appended_lines"] == [rs["execution_id"]] and not rep["conflicts"]
    ids = [x["execution_id"] for x in M.build(h)["executions"]]
    assert set(ids) == {local["execution_id"], rs["execution_id"]} and M.build(h)["summary"]["integrity_ok"]
    assert merge(h, server.store.root)["appended_lines"] == []        # idempotent
    p = Path(rs["record_path"])
    assert not p.stat().st_mode & 0o222                               # records are written read-only
    p.chmod(0o644)
    p.write_bytes(p.read_bytes().replace(b"compute-host", b"ef-tz"))         # a different file of the same name
    rep = merge(h, server.store.root)
    assert rep["conflicts"]


def test_disclosed_v1_partials_of_the_registered_policy(tmp_path):
    """policy_v2 discloses partial runs of IES134-LEG-DEFAULT and IES134-LEG-TIGHT under policy_v1: imported as v1
    records, partial, passed; LEG-DEFAULT is carried unchanged (its runs count in its history, never as a complete
    run), LEG-TIGHT is changed (its runs stay under the v1 entry). Re-importing writes nothing."""
    prov = StubProvenance(history=("625f616", "9c6fbf7", "6e83098", "6e61ab2"), commit="6e61ab2",
                          regcommits={"policy_v1.yaml": "625f616", "policy_v2.yaml": "6e83098"})
    h = Harness(repo=REPO, results=tmp_path / "res", policy_dir=POLICY_DIR, provenance=prov)
    out = import_disclosed(h)
    assert [w for _, w in out] == ["written"] * len(RUNS) and len(RUNS) == 7
    assert [w for _, w in import_disclosed(h)] == ["present"] * len(RUNS)
    m = M.build(h)
    assert m["summary"]["integrity_ok"] and m["summary"]["by_policy_version"] == {"1.0.0": 7}
    for x in m["executions"]:
        assert x["flags"] == {"complete": False, "partial": True, "exploratory": False, "invalid": None}
        assert x["outcome"] == "pass" and x["evidence_class"] == "F" and x["commit_descends_from_registration"]
    d, t = m["gates"]["IES134-LEG-DEFAULT"], m["gates"]["IES134-LEG-TIGHT"]
    assert d["registration_unchanged_in"] == _unchanged_in("IES134-LEG-DEFAULT") and d["n_executions"] == 2
    assert d["registration_unchanged_in"][:2] == ["1.0.0", "2.0.0"]          # carried unchanged since version 1
    assert d["first_complete_run"] is None and d["status"] == "partial_only"
    assert t["registration_unchanged_in"] == _unchanged_in("IES134-LEG-TIGHT") and t["n_executions"] == 0
    assert t["registration_unchanged_in"][0] == "2.0.0"                      # changed in version 2
    assert len(t["earlier_entry_executions"]) == 5
    rec = json.loads((h.store.root / "records/IES134-LEG-TIGHT/v1disclosed-IES134-LEG-TIGHT-round4.json").read_text())
    assert rec["policy"]["policy_version"] == "1.0.0" and rec["repo"]["commit"] == "9c6fbf7"
    assert rec["evidence"][0].startswith("[F] cases/s6/policy_v2.yaml:")
    assert "el_Vm_pu" in rec["quantities"] and "heat_m_t_h" not in rec["quantities"]
    assert rec["quantities"]["gas_f_m3_h@zero_demand_leaves"]["tolerance"] == {"abs": 1e-6}
    assert rec["quantities"]["table:gen_Qg"]["tolerance"] == {"abs": 1e-9}
    assert rec["states"]["declared"] == ["abc1", "abc2", "abc3", "abc4"]
    assert "heat_m_t_h" in rec["not_evaluated"] and rec["gate_verdict"]["decides"] is False
    d1 = json.loads((h.store.root / "records/IES134-LEG-DEFAULT/v1disclosed-IES134-LEG-DEFAULT-round1.json").read_text())
    assert set(d1["quantities"]) == {"heat_m_t_h", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW"}
    assert d1["registration"]["digest"] == h.policies.current.digest("IES134-LEG-DEFAULT")   # carried unchanged


def test_real_policy_manifest_on_an_empty_log(tmp_path):
    """With nothing run, every S6a gate R5 forces is listed missing, and the S6a items are not met or blocked."""
    prov = StubProvenance(history=("625f616", "9c6fbf7", "6e83098", "6e61ab2"), commit="6e61ab2",
                          regcommits={"policy_v1.yaml": "625f616", "policy_v2.yaml": "6e83098"})
    h = Harness(repo=REPO, results=tmp_path / "res", policy_dir=POLICY_DIR, provenance=prov)
    m = M.build(h)
    a = m["coverage"]["S6a"]
    assert a["n_forced"] == len(a["missing_complete_run"]) == 38
    assert "PP-HEAT-C" not in a["forced"] and "BARRYSU-R-BENCH" not in a["forced"]
    assert {"D1-A-M2", "IES134-LEG-TIGHT", "SYN5-A-TESPY", "MP118-A-INDEP"} <= set(a["forced"])
    it = m["signoff"]["S6a"]["items"]
    assert it["SO-3"]["status"] == "blocked" and it["SO-5"]["status"] == "blocked"   # S6b gates
    assert it["SO-1"]["status"] == "not_met" and it["SO-1"]["deciding"] == ["BARRY-A-FROZENK-TESPY"]
    assert it["SO-2"]["status"] == "not_met" and it["SO-4"]["status"] == "not_met"
    assert it["SO-8"]["status"] == "met" and m["scope_statement"]["gates"][0]["gate_id"] == "BARRY-C-COUPLED"
    assert all(p["check_policy"] == [] and p["check_supersession_with_previous"] == [] for p in m["policies"])
    assert it["SO-7"]["status"] == "not_met" and m["summary"]["S6a_missing_complete_run"] == a["missing_complete_run"]
    assert m["gates"]["PP-HEAT-A-PANDAPIPES"]["status"] == "to_be_imported"
    assert m["gates"]["IES134-LEG-TIGHT"]["registration_unchanged_in"] == _unchanged_in("IES134-LEG-TIGHT")
    assert m["gates"]["IES134-LEG-TIGHT"]["registration_unchanged_in"][0] == "2.0.0"
    assert m["gates"]["IES134-LEG-DEFAULT"]["registration_unchanged_in"] == _unchanged_in("IES134-LEG-DEFAULT")
    assert m["gates"]["IES134-LEG-DEFAULT"]["registration_unchanged_in"][:2] == ["1.0.0", "2.0.0"]
