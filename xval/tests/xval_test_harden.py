"""S6a-2c hardening (xval 1.3.1): records are recognised by name only (a work log whose name ends in .json is a side
file, never a record), per-state run-setting entries must cover every state of the gate, the SO-6 check records count
only under the policy in force at a commit descending from its registration commit on a clean tree (and check and fix
records are held to R11), pandapower's reported generator powers are checked against its own internal solution within
an absolute bound (a PV generator's P against its set point), the legacy loops must stop before the registered cap of
the MAIN.m that ran, and the SolUtil term-scale diagnostic ignores single-term rows. Synthetic trees and policies, fake
compute functions and a fake pandapower module only; no gate of the registered policy is run, no engine and no
external code is imported.
Run: python -m xval selftest."""
import importlib.util
import json
import math
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from xval import Harness                                       # noqa: E402
from xval import manifest as M                                 # noqa: E402
from xval.harness import XVAL_VERSION, per_state_coverage, state_of_label   # noqa: E402
from xval.policy import POLICY_DIR, REPO, PolicySet            # noqa: E402
from xval.store import GENERATED_ID_RE, is_execution_id, is_record_name, side_suffix   # noqa: E402
from xval.testing import (EXT_OK, TESPY_OK, TIGHT_M2, StubProvenance, heat_result, s_h_entry,  # noqa: E402
                          write_synthetic_repo, write_synthetic_repo_v3)
from xval.transfer import merge                                # noqa: E402

REG3 = {"policy_v1.yaml": "c1", "policy_v2.yaml": "c2", "policy_v3.yaml": "c3"}
EID = "20261029T205839Z-gpuhost-a7ed90df"


@pytest.fixture
def h(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance(commit="c3"))


@pytest.fixture
def hf(tmp_path):
    """policy_v3 with SYN-A-SOLUTIL at external_tight_floor (one S_h entry per state, as IES134-A-SOLUTIL)."""
    repo = write_synthetic_repo_v3(tmp_path / "repo", heat_floor=True)
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance(commit="c4", regcommits=REG3))


def _problems(m) -> dict:
    return {k: v for k, v in m["integrity"].items() if v and k not in M.INFORMATIONAL}


def test_version():
    assert XVAL_VERSION == "1.3.1"


# ============================================================================================ 1. records by name only
def test_execution_ids_record_names_and_side_suffixes(h):
    for _ in range(3):
        assert GENERATED_ID_RE.match(h.new_id()) and is_execution_id(h.new_id())
    for named in ("import-verify-elec-BARRY-A-EL-INDEP", "import-ci40392195847-ubuntu-D1-NEG",
                  "v1disclosed-IES134-LEG-TIGHT-round3-ifix4_final", "v1-x"):
        assert is_execution_id(named) and is_record_name(named + ".json")
    for bad in ("", ".hidden", "a.b", "a/b", "-x", None):
        assert not is_execution_id(bad)
    assert is_record_name(f"{EID}.json")
    assert not is_record_name(f"{EID}.log1.verifier_andes_out.json")      # the S6a-2c side file
    assert not is_record_name(f"{EID}.diff") and not is_record_name(f"{EID}.pytest.txt")
    assert side_suffix("log1.verifier_andes_out.json") == "log1.verifier_andes_out.json.txt"
    assert side_suffix("log0.OUT.JSON") == "log0.OUT.JSON.txt" and side_suffix("json") == "json.txt"
    assert side_suffix("pytest.txt") == "pytest.txt" and side_suffix("log2.x.jsonl") == "log2.x.jsonl"


def test_a_work_log_named_json_is_copied_as_txt_and_never_read_as_a_record(h, tmp_path):
    log = tmp_path / "verifier_andes_out.json"
    log.write_text('{"converged": true}')
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(logs=[str(log), {"name": "x.JSON", "data": "{}"}]),
                     area="heat")
    names = [w["copied_as"] for w in rec["work_logs"]]
    assert names == ["log0.verifier_andes_out.json.txt", "log1.x.JSON.txt"]
    d = Path(rec["record_path"]).parent
    assert sorted(p.name for p in d.iterdir()) == sorted([f"{rec['execution_id']}.json"]
                                                         + [f"{rec['execution_id']}.{n}" for n in names])
    assert set(rec["side_files"]) == set(names)
    assert h.store.record_files() == [Path(rec["record_path"])]
    m = M.build(h)
    assert m["summary"]["executions"] == 1 and m["summary"]["integrity_ok"] and not _problems(m)
    # log_imported's own side files get the same rule
    imp = h.log_imported("SYN-A-TESPY", area="imported_verify", outcome="pass", quantities=["heat_m_kg_s"],
                         policy="2.0.0", execution_id="import-verify-heat-SYN-A-TESPY", import_kind="verifier_recompute",
                         reason="verifier", exploratory=True, caveat="c", source={}, repo={"commit": "c3"},
                         side={"out.json": b"{}"})
    assert list(imp["side_files"]) == ["out.json.txt"]
    m = M.build(h)
    assert m["summary"]["executions"] == 2 and m["summary"]["integrity_ok"]


def test_a_json_side_file_written_before_1_3_1_is_not_a_record(h):
    """The tree as S6a-2c left it: records/BARRY-A-EL-INDEP/<id>.log1.verifier_andes_out.json, named in its record's
    work_logs. It stays as it is; the store, the manifest and verify no longer read it as a record."""
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    side = Path(rec["record_path"]).with_name(f"{rec['execution_id']}.log1.verifier_andes_out.json")
    h.store._create(side, b'{"Vm": [1.0]}')
    assert h.store.record_files() == [Path(rec["record_path"])]
    assert h.store.files_without_record() == []
    m = M.build(h)
    assert m["summary"]["executions"] == 1 and m["summary"]["by_outcome"] == {"pass": 1}
    assert m["summary"]["integrity_ok"] and m["signoff"]["S6a"]["items"]["SO-7"]["reason"].find("log problems") < 0
    # what 1.3.0 did: every */*.json a record (the phantom execution with outcome None)
    old = sorted(p for p in (h.store.root / "records").glob("*/*.json"))
    assert len(old) == 2


def test_files_under_records_that_belong_to_no_record_are_integrity_problems(h):
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(), area="heat")
    d = Path(rec["record_path"]).parent
    h.store._create(d / "stray.copy.json", b"{}")                    # not a record name, no record 'stray'
    h.store._create(d / "20261029T000000Z-host-00000000.diff", b"")  # a side file whose record is missing
    h.store._create(d / ".DS_Store", b"")                            # hidden files are ignored
    m = M.build(h)
    assert sorted(m["integrity"]["files_without_record"]) == [
        "records/SYN-A-TESPY/20261029T000000Z-host-00000000.diff", "records/SYN-A-TESPY/stray.copy.json"]
    assert not m["summary"]["integrity_ok"] and m["signoff"]["S6a"]["items"]["SO-7"]["status"] == "not_met"
    assert m["summary"]["executions"] == 1


def test_fix_and_check_records_are_listed_by_name(h):
    fx = h.record_fix(["SYN-A-TESPY"], commit="c3", reason="x")
    ck = h.log_check("SO-6", "cases/public_release_sim.py", command="sim", returncode=0, output=b"PASS")
    h.store._create(h.store.root / "records" / "_checks" / f"{ck['execution_id']}.log0.out.json", b"{}")
    assert [p.name for p in h.store.record_files("_checks")] == [f"{ck['execution_id']}.json"]
    assert [p.name for p in h.store.record_files("_fixes")] == [f"{fx['execution_id']}.json"]
    m = M.build(h)
    assert len(m["checks"]) == 1 and len(m["fixes"]) == 1 and m["summary"]["integrity_ok"]


def test_merge_counts_records_by_name(h, tmp_path):
    server = Harness(repo=h.repo, results=tmp_path / "server", policy_dir=h.policy_dir,
                     provenance=StubProvenance(commit="c3", host="gpu-host"))
    rs = server.run_gate("SYN-A-TESPY", lambda: heat_result(), area="verify_elec")
    side = Path(rs["record_path"]).with_name(f"{rs['execution_id']}.log1.verifier_andes_out.json")
    server.store._create(side, b"{}")
    rep = merge(h, server.store.root)
    assert rep["copied_records"] == [f"records/SYN-A-TESPY/{rs['execution_id']}.json"]
    assert rep["copied_side_files"] == [f"records/SYN-A-TESPY/{side.name}"] and not rep["conflicts"]
    assert rep["appended_lines"] == [rs["execution_id"]]
    m = M.build(h)
    assert m["summary"]["executions"] == 1 and m["summary"]["integrity_ok"]


def test_named_ids_must_be_record_names(h):
    with pytest.raises(ValueError, match="execution id"):
        h.log_partial("SYN-A-SOLUTIL", area="disclosed", outcome="pass", quantities=["heat_m_kg_s"], reason="x",
                      policy="1.0.0", execution_id="v1.x", capture=False)
    with pytest.raises(ValueError, match="execution id"):
        h.log_imported("SYN-A-TESPY", area="imported_ci", outcome="pass", quantities=["heat_m_kg_s"], policy="2.0.0",
                       execution_id="import.ci", import_kind="ci_run", reason="r", caveat="c", source={})
    assert not list((h.store.root).rglob("*.json"))                   # nothing written


# ============================================================================================ 2. per-state coverage
def _sol_floor(states, **over):
    codes = {f"solutil@{s}": s_h_entry() for s in states}
    codes.update(over)
    return {"iescore_M2_tight": dict(TIGHT_M2), "solutil_polish": {"ite_tol": 1e-10},
            "external_tight_floor": {"codes": codes}}


def test_state_labels_and_coverage():
    sts = ["2019-03-25 19:00", "legacy/abc1", "base", "s1"]
    assert state_of_label("2019-03-25 19:00:heat", sts) == "2019-03-25 19:00"
    assert state_of_label("legacy/abc1:heat", sts) == "legacy/abc1" and state_of_label("base", sts) == "base"
    assert state_of_label("s10:heat", sts) is None and state_of_label("heat", sts) is None
    c = per_state_coverage(["s1", "s3"], ["s1", "s2"])
    assert (c["expected"], c["covered"], c["missing"], c["outside"]) == (2, 1, ["s2"], ["s3"])
    assert per_state_coverage(["x"], None)["checked"] is False


def test_per_state_floor_entries_must_cover_every_state(hf):
    ok = hf.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings=_sol_floor(["s1", "s2"])), area="heat")
    assert ok["outcome"] == "pass" and ok["flags"]["complete"], ok["partial_reasons"]
    cov = ok["run_settings"]["external_tight_floor"]["state_coverage"]["solutil"]
    assert (cov["expected"], cov["covered"], cov["missing"], cov["outside"]) == (2, 2, [], [])
    one = hf.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings=_sol_floor(["s1"])), area="heat")
    assert one["flags"]["partial"] and not one["flags"]["complete"]
    assert any("1 of 2 states" in r and "'s2'" in r for r in one["partial_reasons"]), one["partial_reasons"]
    extra = hf.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings=_sol_floor(["s1", "s2", "s9"])), area="heat")
    assert extra["flags"]["partial"] and any("outside" in r and "s9" in r for r in extra["partial_reasons"])
    # one floor for the whole run (no '@'): not a per-state report, nothing to cover
    flat = _sol_floor([])
    flat["external_tight_floor"]["codes"]["solutil"] = s_h_entry()
    rec = hf.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings=flat), area="heat")
    assert rec["flags"]["complete"] and "state_coverage" not in rec["run_settings"]["external_tight_floor"]
    # a per-state entry still has every value check of its own
    bad = _sol_floor(["s1"], **{"solutil@s2": s_h_entry(achieved=1.0)})
    rec = hf.run_gate("SYN-A-SOLUTIL", lambda: heat_result(settings=bad), area="heat")
    assert rec["flags"]["partial"] and any("[solutil@s2]" in r for r in rec["partial_reasons"])


def test_per_state_engine_convergence_flags_must_cover_every_state(h):
    def run(conv):
        s = {"iescore_M2_tight": dict(TIGHT_M2, converged=conv), "tespy": dict(TESPY_OK),
             "external_tight": dict(EXT_OK)}
        return h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=s), area="heat")
    rec = run({"s1:heat": True, "s2:heat": True})
    assert rec["flags"]["complete"]
    assert rec["run_settings"]["iescore_M2_tight"]["state_coverage"]["covered"] == 2
    rec = run({"s1:heat": True})
    assert rec["flags"]["partial"] and any("cover 1 of 2 states" in r for r in rec["partial_reasons"])
    assert rec["run_settings"]["iescore_M2_tight"]["state_coverage"]["missing"] == ["s2"]
    rec = run({"a": True, "b": True})                 # keys that name no state: recorded as before, not judged
    assert rec["flags"]["complete"] and "state_coverage" not in rec["run_settings"]["iescore_M2_tight"]
    rec = run(True)
    assert rec["flags"]["complete"]


# ============================================================================================ 3. SO-6 freshness
def _checks(h):
    for c in ("cases/public_release_sim.py", "evaluator-independence grep test"):
        h.log_check("SO-6", c, command=c, returncode=0)


def _so6(h):
    m = M.build(h)
    return m["signoff"]["S6a"]["items"]["SO-6"], m


def test_so6_check_counts_only_under_the_policy_in_force_at_a_descending_commit(h, tmp_path):
    # under policy_v1 (the only file of its directory then), at c3: the policy in force is now v2
    v1dir = tmp_path / "v1only"
    v1dir.mkdir()
    for n in ("policy_v1.yaml", "policy_v1.yaml.sha256"):
        shutil.copy(h.policy_dir / n, v1dir / n)
    hv1 = Harness(repo=h.repo, results=h.results_root, policy_dir=v1dir, provenance=StubProvenance(commit="c3"))
    _checks(hv1)
    it, m = _so6(h)
    assert it["status"] == "not_met" and "stale" in it["reason"]
    assert {c["freshness"] for c in m["checks"]} == {"stale_policy"}
    assert all(c["latest"] is None and c["latest_any"]["freshness"] == "stale_policy" for c in it["checks"])
    # under v2 but at c1, before v2's registration commit c2
    hc1 = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir, provenance=StubProvenance(commit="c1"))
    _checks(hc1)
    it, m = _so6(h)
    assert it["status"] == "not_met" and "stale" in it["reason"]
    assert all(c["latest_any"]["freshness"] == "stale_commit" for c in it["checks"])
    # at the registration commit itself and at a descendant: fresh
    hc2 = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir, provenance=StubProvenance(commit="c2"))
    _checks(hc2)
    it, m = _so6(h)
    assert it["status"] == "met", it["reason"]
    assert all(c["latest"]["freshness"] == "fresh" for c in it["checks"])
    # a failing fresh run after them decides
    h.log_check("SO-6", "evaluator-independence grep test", command="grep", returncode=1)
    it, _ = _so6(h)
    assert it["status"] == "not_met" and "latest run failed: evaluator-independence grep test" in it["reason"]


def test_so6_without_git_is_unchecked_and_never_met(h):
    hz = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir, provenance=StubProvenance(commit="zz"))
    _checks(hz)                                       # a commit the provenance cannot place (no git here)
    it, m = _so6(h)
    assert it["status"] == "not_met" and "unchecked" in it["reason"]
    assert {c["freshness"] for c in m["checks"]} == {"unchecked"}
    hn = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir,
                 provenance=StubProvenance(commit="c3", regcommits={"policy_v1.yaml": "c1"}))   # v2 not committed
    it, _ = _so6(hn)
    assert it["status"] == "not_met" and "unchecked" in it["reason"]


def test_so6_check_on_a_dirty_tree_is_fresh_dirty_and_never_counts(h):
    """FIX (REV-CORRECT, REV-POLICY): a check at the right policy and commit on a tree with uncommitted changes outside
    the results tree did not examine any commit: 'fresh_dirty', not counted; its brief shows the dirty state."""
    hd = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir,
                 provenance=StubProvenance(commit="c3", diff=b"diff --git a/x b/x\n"))
    _checks(hd)
    it, m = _so6(h)
    assert it["status"] == "not_met" and "fresh_dirty" in it["reason"], it["reason"]
    assert {c["freshness"] for c in m["checks"]} == {"fresh_dirty"}
    b = it["checks"][0]["latest_any"]
    assert b["repo_dirty"] is True and b["diff_sha256"] and b["n_untracked"] == 0 and it["checks"][0]["latest"] is None
    _checks(h)                                        # the same checks on the clean tree at c3: fresh, met
    it, m = _so6(h)
    assert it["status"] == "met", it["reason"]
    assert all(c["latest"]["freshness"] == "fresh" and c["latest"]["repo_dirty"] is False for c in it["checks"])


def test_tree_clean_rule():
    assert M._tree_clean({"source": "git", "dirty": False})[0]
    assert not M._tree_clean({"source": "git", "dirty": True, "untracked": [{"path": "x"}]})[0]
    assert not M._tree_clean({"source": "git"})[0]                     # unknown: not shown to be a commit
    assert M._tree_clean({"source": "stamp", "dirty": False, "tree_verified": True})[0]
    assert not M._tree_clean({"source": "stamp", "dirty": False, "tree_verified": False})[0]


def test_check_and_fix_records_are_held_to_r11(h):
    """FIX (REV-POLICY): a check or fix record citing a policy at a commit that does not descend from that policy's
    registration commit is an integrity problem (SO-7), as an execution record is; undecidable descent is unchecked."""
    m = M.build(h)
    assert m["summary"]["integrity_ok"]
    hc1 = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir, provenance=StubProvenance(commit="c1"))
    ck = hc1.log_check("SO-6", "cases/public_release_sim.py", command="sim", returncode=0)   # v2 registered at c2
    m = M.build(h)
    assert m["integrity"]["commit_not_descending"] == [f"records/_checks/{ck['execution_id']}.json"]
    assert not m["summary"]["integrity_ok"] and m["signoff"]["S6a"]["items"]["SO-7"]["status"] == "not_met"
    fx = h.record_fix(["SYN-A-TESPY"], commit="c2", reason="x")      # written at head c3: descends from c2
    m = M.build(h)
    assert f"records/_fixes/{fx['execution_id']}.json" not in m["integrity"]["commit_not_descending"] + \
        m["integrity"]["commit_unchecked"]
    hz = Harness(repo=h.repo, results=h.results_root, policy_dir=h.policy_dir, provenance=StubProvenance(commit="zz"))
    fz = hz.record_fix(["SYN-A-TESPY"], commit="c2", reason="y")     # head 'zz': descent undecidable
    m = M.build(h)
    assert m["integrity"]["commit_unchecked"] == [f"records/_fixes/{fz['execution_id']}.json"]


# ============================================================================================ 4. pandapower powers
def _elec():
    spec = importlib.util.spec_from_file_location("xval_gates_elec_t", REPO / "xval" / "gates" / "elec.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Tab:
    """The pandas accessors pandapower_solve and pandapower_power_check use (index, at[row, column], iterrows, len)."""

    def __init__(self, rows):
        self.rows, self.index, self.at = rows, list(rows), self

    def __getitem__(self, key):
        return self.rows[key[0]][key[1]]

    def __len__(self):
        return len(self.rows)

    def iterrows(self):
        for k, r in self.rows.items():
            yield k, SimpleNamespace(**r)


def _two_bus(ang_deg=2.0, base=1.0, pd2=0.3, qd2=0.05):
    """Bus 0 slack, bus 1 a PV generator with a load (pd2 / qd2 in MW / Mvar) and a shunt (inside Ybus, as in
    pandapower). Returns Y, V, base, pd, qd and S, the generation at each bus (MW / Mvar)."""
    y = 1.0 / complex(0.01, 0.1)
    Y = np.array([[y, -y], [-y, y + 0.02j]])
    V = np.array([1.0 + 0j, 0.98 * np.exp(-1j * math.radians(ang_deg))])
    pd, qd = np.array([0.0, pd2]), np.array([0.0, qd2])
    S = V * np.conj(Y @ V) * base + pd + 1j * qd
    return Y, V, base, pd, qd, S


def _big():
    """The PV generator at |S| = 84.6 MVA on a 100 MVA base (as case9's gens: |S| 86-163 MVA)."""
    return _two_bus(ang_deg=5.0, base=100.0, pd2=170.0, qd2=20.0)


def test_reported_power_deviation_catches_float32_rounded_q():
    el = _elec()
    Y, V, base, pd, qd, S = _two_bus()
    exact = [("ext_grid", 0, 0, S[0].real, S[0].imag), ("gen", 0, 1, S[1].real, S[1].imag, S[1].real)]
    r = el.reported_power_deviation(V, Y, base, pd, qd, exact)
    assert r["ok"] and r["n_checked"] == 2 and r["max_ratio"] < 1e-2
    q32 = float(np.float32(S[1].imag))
    assert abs(q32 - S[1].imag) > el.power_bound(S[1])          # the float32 rounding exceeds the bound here
    r = el.reported_power_deviation(V, Y, base, pd, qd, [exact[0], ("gen", 0, 1, S[1].real, q32, S[1].real)])
    assert not r["ok"] and r["worst"] == "gen0" and r["max_ratio"] > 1
    r = el.reported_power_deviation(V, Y, base, pd, qd, [exact[0], ("gen", 0, 1, float("nan"), S[1].imag, 0.0)])
    assert not r["ok"]
    with pytest.raises(RuntimeError, match="two generating elements"):
        el.reported_power_deviation(V, Y, base, pd, qd, [exact[0], ("gen", 1, 0, 0.0, 0.0, 0.0)])


def test_the_bound_is_absolute_and_below_the_gate_tolerances():
    """FIX (REV-CORRECT, major): at |S| = 85 MVA a Q off by 4.66e-8 Mvar (case9 with NaN Q limits, compute-host) exceeds
    el_PV_Q_Mvar's 1e-8 on its own; the 1.3.1 IMPL bound 1e-9 |S| = 8.5e-8 let it pass, the absolute bound does not."""
    el = _elec()
    Y, V, base, pd, qd, S = _big()
    assert 80 < abs(S[1]) < 90 and abs(S[0]) > 80
    dq = 4.66e-8
    assert dq < 1e-9 * abs(S[1])                                 # what the relative bound would have accepted
    ok = [("ext_grid", 0, 0, S[0].real, S[0].imag), ("gen", 1, 1, S[1].real, S[1].imag, S[1].real)]
    assert el.reported_power_deviation(V, Y, base, pd, qd, ok)["ok"]
    r = el.reported_power_deviation(V, Y, base, pd, qd, [ok[0], ("gen", 1, 1, S[1].real, S[1].imag + dq, S[1].real)])
    assert not r["ok"] and r["worst"] == "gen1" and r["max_ratio"] > 100
    r = el.reported_power_deviation(V, Y, base, pd, qd, [("ext_grid", 0, 0, S[0].real + 2e-9, S[0].imag), ok[1]])
    assert not r["ok"] and r["worst"] == "ext_grid0"             # slack P: 2e-9 MW, a fifth of el_slack_P_MW
    # the bound stays at least 50x below every tolerance it protects (up to |S| = 10 GVA), on every pandapower gate
    # of the policy in force
    cur = PolicySet(POLICY_DIR, REPO).current
    tols = [g["tolerances"][q]["abs"] for gid, (_c, g) in cur.index.items() if gid.endswith("-PANDAPOWER")
            for q in ("el_PV_Q_Mvar", "el_slack_P_MW")]
    assert len(tols) == 8 and el.power_bound(1e4) * 50 <= min(tols)
    assert el.power_bound(0.5) == el.power_bound(1.0) and el.power_bound(1e4) < 1.4e-10


def test_a_pv_generator_p_is_its_set_point_and_its_mismatch_is_the_solvers():
    """FIX (REV-CORRECT): pandapower reports a PV gen's P as its set point; its internal P differs from it by the bus P
    mismatch, bounded by tolerance_mva * baseMVA, not by the reporting bound."""
    el = _elec()
    Y, V, base, pd, qd, S = _big()
    mis = 3e-11                                                  # MW: below tol 1e-12 p.u. * 100 MVA = 1e-10 MW
    slack = ("ext_grid", 0, 0, S[0].real, S[0].imag)
    pv = ("gen", 1, 1, S[1].real + mis, S[1].imag, S[1].real + mis)   # reported P = set point, off the state by mis
    r = el.reported_power_deviation(V, Y, base, pd, qd, [slack, pv], tol_mw=1e-12 * base)
    assert r["ok"], r["rows"]
    row = r["rows"][1]
    assert row["p_compared_with"] == "set point" and row["dev_p_MW"] == 0.0
    assert math.isclose(row["dev_p_internal_MW"], mis, rel_tol=1e-3) and row["p_internal_bound_MW"] > 1e-10
    r = el.reported_power_deviation(V, Y, base, pd, qd, [slack, ("gen", 1, 1, S[1].real + 2e-9, S[1].imag,
                                                                 S[1].real)], tol_mw=1e-10)
    assert not r["ok"]                                           # reported P not the set point
    r = el.reported_power_deviation(V, Y, base, pd, qd, [slack, ("gen", 1, 1, S[1].real + 5e-9, S[1].imag,
                                                                 S[1].real + 5e-9)], tol_mw=1e-10)
    assert not r["ok"] and r["rows"][1]["dev_p_MW"] == 0.0     # the state misses the set point by more than tol
    r = el.reported_power_deviation(V, Y, base, pd, qd, [slack, ("gen", 1, 1, S[1].real + 5e-9, S[1].imag,
                                                                 S[1].real + 5e-9)])
    assert r["ok"] and "p_internal_bound_MW" not in r["rows"][1]   # without tol_mva the mismatch is recorded only


def _net(S, Y, V, base, pd, qd, q_gen=None, p_set=None):
    bus = np.zeros((2, 13))
    bus[:, 0] = [0, 1]
    bus[:, 1] = [3, 2]
    bus[:, 2], bus[:, 3] = pd, qd
    q = S[1].imag if q_gen is None else q_gen
    ps = S[1].real if p_set is None else p_set
    return SimpleNamespace(
        _ppc={"internal": {"V": V, "Ybus": Y, "bus": bus, "baseMVA": base}, "iterations": 3},
        _pd2ppc_lookups={"bus": np.array([0, 1])}, converged=True, sn_mva=base,
        bus=SimpleNamespace(index=np.array([0, 1])),
        res_bus=SimpleNamespace(loc=_Loc({"vm_pu": np.abs(V), "va_degree": np.degrees(np.angle(V))})),
        ext_grid=_Tab({0: {"bus": 0, "in_service": True}}),
        gen=_Tab({7: {"bus": 1, "in_service": True, "p_mw": ps, "scaling": 1.0, "slack": False}}),
        sgen=_Tab({}), line=_Tab({0: {}}), trafo=_Tab({}),
        res_ext_grid=_Tab({0: {"p_mw": S[0].real, "q_mvar": S[0].imag}}),
        res_gen=_Tab({7: {"p_mw": ps, "q_mvar": q}}))


class _Loc:
    def __init__(self, cols):
        self.cols = cols

    def __getitem__(self, key):
        rows, col = key
        vals = np.asarray(self.cols[col])[list(rows)]
        return SimpleNamespace(to_numpy=lambda dtype=float: np.asarray(vals, dtype))


def test_pandapower_power_check_reads_the_internal_state():
    el = _elec()
    Y, V, base, pd, qd, S = _big()
    r = el.pandapower_power_check(_net(S, Y, V, base, pd, qd), tol_mva=1e-12)
    assert r["ok"] and r["n_checked"] == 2 and [x["p_compared_with"] for x in r["rows"]] == ["internal", "set point"]
    r = el.pandapower_power_check(_net(S, Y, V, base, pd, qd, q_gen=float(np.float32(S[1].imag))))
    assert not r["ok"] and r["worst"] == "gen7"
    r = el.pandapower_power_check(_net(S, Y, V, base, pd, qd, q_gen=S[1].imag + 4.66e-8))
    assert not r["ok"] and r["worst"] == "gen7"


def _mpc_two_bus(base):
    bus = np.zeros((2, 13))
    bus[:, 0], bus[:, 1], bus[:, 7], bus[:, 9], bus[:, 11], bus[:, 12] = [1, 2], [3, 2], 1.0, 110.0, 1.1, 0.9
    gen = np.zeros((2, 21))
    gen[:, 0], gen[:, 5], gen[:, 6], gen[:, 7], gen[:, 8] = [1, 2], 1.0, base, 1, 999.0
    branch = np.zeros((1, 13))
    branch[0, :5] = [1, 2, 0.01, 0.1, 0.0]
    branch[0, 10] = 1
    return {"baseMVA": base, "bus": bus, "gen": gen, "branch": branch}


def _fake_pandapower(monkeypatch, net):
    """pandapower as pandapower_solve imports it: runpp leaves `net` solved (its internal state and result tables)."""
    pp = SimpleNamespace(__version__="0.0.fake", runpp=lambda n, **kw: None)
    conv = SimpleNamespace(from_ppc=lambda ppc, **kw: net)
    monkeypatch.setitem(sys.modules, "pandapower", pp)
    monkeypatch.setitem(sys.modules, "pandapower.converter", conv)


def test_pandapower_solve_runs_the_power_check(monkeypatch):
    """FIX (REV-CORRECT, test gap): the check is wired into the gates' adapter: a float32-rounded or offset Q makes
    pandapower_solve raise with pandapower_power_check.txt attached; an exact report passes and is recorded."""
    el = _elec()
    Y, V, base, pd, qd, S = _big()
    mpc = _mpc_two_bus(base)
    _fake_pandapower(monkeypatch, _net(S, Y, V, base, pd, qd))
    sol, setting, code, _c, _l = el.pandapower_solve(mpc, tol_mva=1e-12)
    chk = setting["reported_power_check"]
    assert chk["ok"] and chk["n_checked"] == 2 and code["version"] == "0.0.fake"
    assert sol["Qg"][1] == S[1].imag and sol["Pg"][0] == S[0].real
    for bad in (float(np.float32(S[1].imag)), S[1].imag + 4.66e-8):
        _fake_pandapower(monkeypatch, _net(S, Y, V, base, pd, qd, q_gen=bad))
        with pytest.raises(RuntimeError, match="reported generator powers differ") as ei:
            el.pandapower_solve(mpc, tol_mva=1e-12)
        logs = getattr(ei.value, "xval_logs", None) or []
        assert [lg["name"] for lg in logs] == ["pandapower_power_check.txt"]
        det = json.loads(logs[0]["data"])
        assert det["worst"] == "gen7" and det["max_ratio"] > 1


# ============================================================================================ 5. legacy loop cap
def test_legacy_loop_caps_from_the_registered_text():
    from xval.gates import leg
    cur = PolicySet(POLICY_DIR, REPO).current
    smp = cur.doc["samples"][cur.index["IES134-SEASON-DEFAULT"][1]["sample"]]
    caps = leg.legacy_loop_caps(smp["converged"])
    assert (caps["Iter_H"], caps["Iter_C"]) == (100, 100)
    assert "for Iter_H=1:100" in caps["basis"]["Iter_H"] and "for Iter_C=1:100" in caps["basis"]["Iter_C"]
    s = leg.season_sample()
    assert s["loop_caps"]["Iter_H"] == 100 and s["converged_source"].startswith(cur.rel)
    assert leg.legacy_loop_caps("breaks before its cap of 7 iterations")["Iter_C"] == 7
    fb = leg.legacy_loop_caps("no cap named", "samples.x.converged")
    assert fb["Iter_H"] == leg.LEGACY_LOOP_CAP == 100 and "samples.x.converged names no cap" in fb["basis"]["Iter_H"]
    assert "policy_v3.yaml:354" not in fb["basis"]["Iter_H"]          # no policy version hard-coded at run time
    sc = {"MAX_mERROR_H": 0.004, "Tol_ERROR_H": 0.01, "Iter_H": 30.0,
          "MAX_mERROR_C": 0.002, "Tol_ERROR_C": 0.01, "Iter_C": 19.0}
    assert leg.legacy_loops_converged(sc, caps) == (True, True)
    assert leg.legacy_loops_converged(dict(sc, Iter_H=100.0), caps) == (False, True)   # broke on the cap-th pass
    assert leg.legacy_loops_converged(dict(sc, Iter_H=99.0), caps) == (True, True)
    assert leg.legacy_loops_converged(dict(sc, Iter_C=100.0), caps) == (True, False)
    assert leg.legacy_loops_converged(dict(sc, MAX_mERROR_H=16.86), caps) == (False, True)
    assert leg.legacy_loops_converged({k: v for k, v in sc.items() if k != "Iter_H"}, caps) == (False, True)


def test_converged_text_references_are_followed():
    """FIX (REV-POLICY): smoke_fail10's text 'as samples.season60.converged' names the cap by reference."""
    from xval.gates import leg
    cur = PolicySet(POLICY_DIR, REPO).current
    text, src = leg.sample_converged_text(cur.doc["samples"], "smoke_fail10")
    assert src == "samples.season60.converged (by reference from samples.smoke_fail10)"
    assert leg.legacy_loop_caps(text, src)["basis"]["Iter_C"].endswith("'for Iter_C=1:100'")
    samples = {"a": {"converged": "as samples.b.converged; more"}, "b": {"converged": "for Iter_H=1:7 for Iter_C=1:8"},
               "x": {"converged": "as samples.y.converged"}, "y": {"converged": "as samples.x.converged"}}
    t, s = leg.sample_converged_text(samples, "a")
    assert leg.legacy_loop_caps(t, s)["Iter_H"] == 7 and s.startswith("samples.b.converged")
    with pytest.raises(RuntimeError, match="circular"):
        leg.sample_converged_text(samples, "x")
    assert leg.main_loop_caps("for Iter_C=1:100\n x\nfor Iter_H=1:1000\n") == {"Iter_H": 1000, "Iter_C": 100}
    assert leg.main_loop_caps("% for Iter_H=1:5\nfor Iter_C=1:100\n")["Iter_H"] is None   # a comment is no loop
    shipped = leg.main_loop_caps(leg.LEGACY_MAIN.read_text(encoding="utf-8", errors="replace"))
    assert shipped == {"Iter_H": 100, "Iter_C": 100}


def _legacy_run(d: Path, iter_h=30.0, err_h=0.004, exit_line="EXIT=0 host=t tlim=900 blas_threads=1 variant=asis"):
    sio = pytest.importorskip("scipy.io")
    d.mkdir(parents=True, exist_ok=True)
    sio.savemat(str(d / "legacy_ws.mat"), {
        "Iter_H": iter_h, "Iter_C": 19.0, "Iter_G": 23.0, "MAX_mERROR_H": err_h, "MAX_mERROR_C": 0.002,
        "Tol_ERROR_H": 0.01, "Tol_ERROR_C": 0.01, "Tol_ERROR_G": 0.001, "I_ERROR_G": 1e-4,
        "m_pipeH": np.ones(4), "Ts_H": np.full(4, 90.0), "Tr_H": np.full(4, 60.0)})
    (d / "exit_legacy.txt").write_text(exit_line + "\n")
    (d / "entry_manifest_legacy.json").write_text(json.dumps({"main_sha256_equals_legacy": True}))
    return d


def test_legacy_state_applies_the_cap_and_the_main_m_that_ran(tmp_path):
    """FIX (REV-CORRECT, test gap and cap source): legacy_state itself applies Iter < cap, checks the registered caps
    against the loop bounds of the MAIN.m that ran, and refuses a tight run (other bounds than the text states)."""
    from xval.gates import leg
    main = tmp_path / "MAIN.m"
    main.write_text("Tol_ERROR_C=0.01;\nfor Iter_C=1:100\n  x=1;\nend\nTol_ERROR_H=0.01;\nfor Iter_H=1:100\nend\n")
    caps = leg.legacy_loop_caps("for Iter_H=1:100 ... for Iter_C=1:100", "test text")
    ok = leg.legacy_state(_legacy_run(tmp_path / "ok"), caps=caps, legacy_main=main)
    assert ok["heat_loop_converged"] and ok["cold_loop_converged"] and ok["converged"]
    assert ok["loop_caps"]["Iter_H"] == 100 and ok["loop_caps"]["main_file"] == str(main)
    cap = leg.legacy_state(_legacy_run(tmp_path / "cap", iter_h=100.0), caps=caps, legacy_main=main)
    assert not cap["heat_loop_converged"] and cap["cold_loop_converged"] and not cap["converged"]
    out = leg.legacy_state(_legacy_run(tmp_path / "out", iter_h=100.0, err_h=16.86), caps=caps, legacy_main=main)
    assert not out["heat_loop_converged"] and not out["converged"]
    with pytest.raises(RuntimeError, match="modified MAIN.m loops"):
        leg.legacy_state(_legacy_run(tmp_path / "tight", exit_line="EXIT=0 host=t variant=tight"), caps=caps,
                         legacy_main=main)
    note = _legacy_run(tmp_path / "note")
    (note / "MOD_NOTE_legacy.txt").write_text("+for Iter_H=1:1000\n")
    with pytest.raises(RuntimeError, match="modified MAIN.m loops"):
        leg.legacy_state(note, caps=caps, legacy_main=main)
    other = tmp_path / "MAIN_other.m"
    other.write_text("for Iter_C=1:100\nfor Iter_H=1:200\n")
    with pytest.raises(RuntimeError, match="no longer describes the MAIN.m that ran"):
        leg.legacy_state(_legacy_run(tmp_path / "other"), caps=caps, legacy_main=other)
    assert leg.legacy_state(tmp_path / "missing", caps=caps, legacy_main=main)["workspace"] is False


# ============================================================================================ 6. term-scale diagnostic
def test_term_scale_diagnostic_ignores_single_term_rows():
    spec = importlib.util.spec_from_file_location("xval_heat_ext_solutil_t",
                                                  REPO / "xval" / "drivers" / "heat_ext_solutil.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    eps = 2.220446049250313e-16
    F, S, nnz = [1e-13, 5e-13, 2e-12], [1e-13, 1e3, 4e4], [1, 3, 2]
    d = mod.row_ratio_diag(F, S, nnz, ["phi_2", "Ts_1", "Tr_1"])
    assert d["row_of_max_F_over_eps_S"] == "Ts_1" and d["n_rows_multi_term"] == 2
    assert math.isclose(d["max_row_F_over_eps_S"], 5e-13 / (eps * 1e3))
    d = mod.row_ratio_diag([1e-13], [1e-13], [1], ["phi_2"])
    assert d["max_row_F_over_eps_S"] is None and d["row_of_max_F_over_eps_S"] is None


def test_docstrings_and_skip_messages_name_the_policy_in_force():
    for rel in ("iescore/tests/test_iescore_electric.py", "iescore/tests/test_iescore_friction.py",
                "iescore/tests/test_iescore_legacy_reference.py"):
        src = (REPO / rel).read_text(encoding="utf-8")
        assert "(the policy in force, cases/s6/policy_v<N>.yaml)" in src and \
            "(cases/s6/policy_v2.yaml): a gate execution" not in src, rel
    for rel in ("xval/gates/elec.py", "xval/gates/heat.py", "xval/gates/leg.py", "xval/drivers/elec_run.py",
                "xval/drivers/elec_andes_worker.py", "xval/drivers/leg_run.py"):
        head = (REPO / rel).read_text(encoding="utf-8").split('"""')[1][:300]
        assert "policy in force" in head and "policy_v2.yaml" not in head.split("\n")[0], rel
