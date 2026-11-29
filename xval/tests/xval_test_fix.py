"""S6a-2c harness fixes: engine convergence (decision D2), the round-off floors iescore_electric_tight_floor and
external_tight_floor (D3), imported executions (D5), private records and the redacted public manifest (D6), the
environment of external interpreters and work logs (D7), and the public-release leak check. Synthetic policies and
fake compute functions only; no gate of the registered policy is run, no engine is imported.
Run: python -m xval selftest."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from xval import Harness                                       # noqa: E402
from xval import floor as FL                                   # noqa: E402
from xval import manifest as M                                 # noqa: E402
from xval.policy import REPO                                   # noqa: E402
from xval.registered import check_setting_values               # noqa: E402
from xval.testing import (EXT_OK, FLOOR_EL_WHAT, FLOOR_EXT_WHAT, TESPY_OK, TIGHT_M2, StubProvenance,  # noqa: E402
                          ext_floor_values, floor_values, heat_result, syn_s_el, syn_shared, write_synthetic_repo,
                          write_synthetic_repo_v3)
from xval.transfer import merge                                # noqa: E402

REG3 = {"policy_v1.yaml": "c1", "policy_v2.yaml": "c2", "policy_v3.yaml": "c3"}


@pytest.fixture
def h(tmp_path):
    repo = write_synthetic_repo(tmp_path / "repo")
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance(commit="c3"))


@pytest.fixture
def h3(tmp_path):
    repo = write_synthetic_repo_v3(tmp_path / "repo")
    return Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                   provenance=StubProvenance(commit="c4", regcommits=REG3))


def _el(settings, d=0.0, **kw):
    kw.setdefault("shared_inputs", syn_shared())
    return dict(engine={"el_Vm_pu": [1.0 + d, 0.99], "el_slack_P_MW": [0.8118]},
                reference={"el_Vm_pu": [1.0, 0.99], "el_slack_P_MW": [0.8118]}, states=["base"], settings=settings, **kw)


def _floor_settings(**over):
    s = {"iescore_electric_tight_floor": floor_values(),
         "matpower_runpf": {"pf.tol": FL.tol_eff(syn_s_el()), "success": 1},
         "external_tight_floor": ext_floor_values()}
    s.update(over)
    return s


# ============================================================================================ D2: engine convergence
def test_engine_not_converged_makes_the_execution_partial(h):
    s = {"iescore_M2_tight": dict(TIGHT_M2, converged=False), "tespy": dict(TESPY_OK), "external_tight": dict(EXT_OK)}
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=s), area="heat")
    assert rec["outcome"] == "pass" and rec["flags"]["partial"] and not rec["flags"]["complete"]
    assert any("decision D2" in r for r in rec["partial_reasons"])
    assert rec["run_settings"]["iescore_M2_tight"]["converged_check"].startswith("not converged")
    s["iescore_M2_tight"]["converged"] = {"legacy/abc1:heat": True, "legacy/abc2:heat": False}
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=s), area="heat")
    assert rec["flags"]["partial"] and "legacy/abc2:heat" in rec["run_settings"]["iescore_M2_tight"]["converged_check"]
    s["iescore_M2_tight"]["converged"] = {"a": True, "b": True}
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=s), area="heat")
    assert rec["flags"]["complete"] and rec["run_settings"]["iescore_M2_tight"]["converged_check"] == "ok"


def test_external_convergence_is_not_the_engine_rule(h):
    """D2 applies to engine settings; an external code's flags are its own setting's business."""
    s = {"iescore_M2_tight": dict(TIGHT_M2, converged=True), "tespy": dict(TESPY_OK, converged=False),
         "external_tight": dict(EXT_OK)}
    rec = h.run_gate("SYN-A-TESPY", lambda: heat_result(settings=s), area="heat")
    assert rec["flags"]["complete"]


# ============================================================================================ D3: floors
def test_floor_formula_and_values():
    assert FL.EPS == 2.220446049250313e-16 and FL.C == 10.0 and FL.TOL_MIN == 1e-12
    assert FL.tol_eff(79.18) == 1e-12                                   # case9-like scale: the floor is 1e-12
    assert abs(FL.tol_eff(14920.10422722876) - 3.3129286485752995e-11) < 1e-25
    ok, _ = FL.floor_ok({"S": 14920.1, "c": 10.0, "eps": FL.EPS, "tol_eff": FL.tol_eff(14920.1)}, "S")
    bad, why = FL.floor_ok({"S": 14920.1, "c": 10.0, "eps": FL.EPS, "tol_eff": 1e-12}, "S")
    assert ok and not bad and "tol_eff" in why


def test_floor_checks_need_their_registered_text():
    applied, problems, _ = check_setting_values("iescore_electric_tight_floor", FLOOR_EL_WHAT, floor_values())
    assert applied and problems == []
    applied, _, _ = check_setting_values("iescore_electric_tight_floor", "a floor (paraphrased)", floor_values())
    assert not applied
    applied, problems, checked = check_setting_values("external_tight_floor", FLOOR_EXT_WHAT, ext_floor_values())
    assert applied and problems == [] and set(checked) == {"matpower"}


def test_complete_run_at_the_floor(h3):
    rec = h3.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings()), area="elec")
    assert rec["flags"]["complete"], rec["partial_reasons"]
    assert rec["outcome"] == "pass"
    ov = rec["run_settings"]["matpower_runpf"]["floor_override"]
    assert ov["pf.tol"][0] == "~=" and ov["pf.tol"][1] == FL.tol_eff(syn_s_el())
    assert rec["run_settings"]["iescore_electric_tight_floor"]["check"]["tol_eff"].startswith("ok")
    sc = rec["floor_scale_check"]
    assert sc["recomputed_S_el"] == syn_s_el() and all(e["equals_recompute"] for e in sc["entries"])
    assert len(sc["entries"]) == 2 and "registered_S_el" not in sc


@pytest.mark.parametrize("what,settings,needle", [
    ("engine stalled above the floor", _floor_settings(iescore_electric_tight_floor=floor_values(
        achieved=6e-11, converged=False)), "achieved_mismatch_pu"),
    ("tol_eff not the formula", _floor_settings(iescore_electric_tight_floor=floor_values(tol_eff=1e-12, tol=1e-12)),
     "tol_eff"),
    ("tol is not tol_eff", _floor_settings(iescore_electric_tight_floor=floor_values(tol=1e-12)), "tol"),
    ("MATPOWER stopped at 1e-12, not at the floor", _floor_settings(matpower_runpf={"pf.tol": 1e-12}), "pf.tol"),
    ("external residual above its floor", _floor_settings(external_tight_floor=ext_floor_values(achieved=5e-11)),
     "achieved_residual"),
    ("external entry missing", _floor_settings(external_tight_floor=ext_floor_values(code="pandapower")),
     "no entry for code 'matpower'"),
    ("S_el of engine and external differ", _floor_settings(external_tight_floor=ext_floor_values(S=14000.0)),
     "differ"),
    ("S not reported", _floor_settings(iescore_electric_tight_floor={k: v for k, v in floor_values().items()
                                                                     if k != "S_el"}), "S_el"),
    ("S_el inflated in both floors (not the case data)", _floor_settings(
        iescore_electric_tight_floor=floor_values(S=2.5e4), external_tight_floor=ext_floor_values(S=2.5e4),
        matpower_runpf={"pf.tol": FL.tol_eff(2.5e4)}), "recompute"),
])
def test_floor_violations_make_the_run_partial(h3, what, settings, needle):
    rec = h3.run_gate("EL-A-MATPOWER", lambda: _el(settings), area="elec")
    assert rec["flags"]["partial"] and not rec["flags"]["complete"], what
    assert any(needle in r for r in rec["partial_reasons"]), (what, rec["partial_reasons"])


def test_floor_scale_needs_the_shared_arrays_and_the_registered_value(h3, monkeypatch):
    """Decision D3 (S6a-2c review): the harness rebuilds S_el from the run's shared arrays with its own makeYbus, and
    checks a registered case value when the floor's text names it."""
    rec = h3.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings(), shared_inputs={}), area="elec")
    assert rec["flags"]["partial"] and any("cannot be recomputed" in r for r in rec["partial_reasons"])
    from xval import registered as RG
    monkeypatch.setitem(RG.CASE_S_EL, "syn/el", {"setting": "iescore_electric_tight_floor",
                                                  "fragments": ["(case data only)"], "S_el": 2.0e4 * (1 + 1e-9),
                                                  "rel": 1e-12})
    rec = h3.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings()), area="elec")
    assert rec["flags"]["partial"] and any("registered" in r for r in rec["partial_reasons"])
    monkeypatch.setitem(RG.CASE_S_EL, "syn/el", dict(RG.CASE_S_EL["syn/el"], S_el=2.0e4))
    rec = h3.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings()), area="elec")
    assert rec["flags"]["complete"], rec["partial_reasons"]
    assert all(e["equals_registered"] for e in rec["floor_scale_check"]["entries"])


def test_independent_ybus_matches_matpower_semantics():
    """xval.floor's makeYbus: a line with charging, a phase-shifting tap transformer, a bus shunt, an out-of-service
    branch and an isolated bus, against the hand-written MATPOWER formulas."""
    import cmath
    bus = [[1, 3, 0, 0, 0.0, 0.0, 1, 1, 0, 1, 1, 1, 1], [2, 1, 0, 0, 2.0, -5.0, 1, 1, 0, 1, 1, 1, 1],
           [3, 1, 0, 0, 0.0, 0.0, 1, 1, 0, 1, 1, 1, 1], [9, 4, 0, 0, 7.0, 7.0, 1, 1, 0, 1, 1, 1, 1]]
    br = [[1, 2, 0.01, 0.1, 0.02, 0, 0, 0, 0, 0, 1, -360, 360],
          [2, 3, 0.0, 0.05, 0.0, 0, 0, 0, 0.95, 10.0, 1, -360, 360],
          [1, 3, 0.02, 0.2, 0.0, 0, 0, 0, 0, 0, 0, -360, 360],
          [3, 9, 0.02, 0.2, 0.0, 0, 0, 0, 0, 0, 1, -360, 360]]
    Y = FL.ybus_matrix(100.0, bus, br)
    assert Y.shape == (3, 3)
    ys1, ys2 = 1 / complex(0.01, 0.1), 1 / complex(0.0, 0.05)
    tap = 0.95 * cmath.exp(1j * cmath.pi / 180 * 10.0)
    want = [[ys1 + 0.01j, -ys1, 0], [-ys1, ys1 + 0.01j + ys2 / (tap * tap.conjugate()) + complex(2.0, -5.0) / 100.0,
                                       -ys2 / tap.conjugate()], [0, -ys2 / tap, ys2]]
    for i in range(3):
        for j in range(3):
            assert abs(Y[i, j] - want[i][j]) <= 1e-12 * max(1.0, abs(want[i][j])), (i, j)
    assert FL.s_el_arrays(100.0, bus, None, br) == max(sum(abs(Y[i, j]) for j in range(3)) for i in range(3))
    assert "iescore" not in open(FL.__file__, encoding="utf-8").read().split('"""', 2)[2]   # no engine import


def test_s_h_entries_carry_their_row_table():
    from xval.floor import external_entry
    ok = external_entry("solutil", 3.0e4, "S_h", 1.8e-12, True, S_rows=[["Ts_1", 3.0e4], ["Tr_1", 1.0e4]],
                        reconstruction_ok=True)
    applied, problems, checked = check_setting_values("external_tight_floor", FLOOR_EXT_WHAT, {"codes": {"s@1": ok}})
    assert applied and problems == [] and checked["s@1"]["S_rows"] == "ok"
    for bad, needle in ((dict(ok, S_rows=None), "per-row table"), (dict(ok, S=4.0e4, tol_eff=FL.tol_eff(4.0e4)),
                                                                    "not the maximum"),
                        (dict(ok, reconstruction_ok=False), "reconstruction_ok")):
        _, problems, _ = check_setting_values("external_tight_floor", FLOOR_EXT_WHAT, {"codes": {"s@1": bad}})
        assert any(needle in x for x in problems), (needle, problems)


def test_pandapower_floor_is_tol_eff_in_its_per_unit_mismatch(h3):
    from xval.registered import FLOOR_OVERRIDES, floor_overrides
    assert FLOOR_OVERRIDES["pandapower"][1] == {"tolerance_mva": ("~=", "tol_eff")}
    ov, prob = floor_overrides("pandapower", {"codes": {"pandapower": dict(ext_floor_values()["codes"]["matpower"],
                                                                           code="pandapower", baseMVA=100.0)}})
    assert prob is None and ov["tolerance_mva"] == ("~=", FL.tol_eff(syn_s_el()))      # not tol_eff * baseMVA


def test_floor_without_its_registered_text_is_partial(tmp_path):
    repo = write_synthetic_repo_v3(tmp_path / "repo", floor_text=False)
    h = Harness(repo=repo, results=tmp_path / "results", policy_dir=repo / "cases" / "s6",
                provenance=StubProvenance(commit="c4", regcommits=REG3))
    rec = h.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings()), area="elec")
    assert rec["flags"]["partial"]
    assert any("decision D3" in r and "iescore_electric_tight_floor" in r for r in rec["partial_reasons"])


# ============================================================================================ D6: private records
def test_private_case_goes_to_the_private_tree_and_the_public_manifest_is_redacted(h3):
    pub = h3.run_gate("EL-A-MATPOWER", lambda: _el(_floor_settings()), area="elec")
    priv = h3.run_gate("D1-SYN", lambda: heat_result(states=["d1_base"], settings={
        "iescore_M2_tight": dict(TIGHT_M2, converged=True)}, dm=1e-12), area="leg_d1")
    root = h3.store.root
    assert Path(priv["record_path"]).parent.parent.parent == root / "private"
    assert (root / "private" / "executions_leg_d1.jsonl").is_file() and not (root / "executions_leg_d1.jsonl").exists()
    assert Path(pub["record_path"]).parent.parent.parent == root
    m = M.build(h3)
    assert m["summary"]["integrity_ok"], m["integrity"]
    path, man = M.write(h3)
    text = path.read_text()
    assert "private/records" not in text and priv["execution_id"] not in text
    ex = [x for x in man["executions"] if x["gate_id"] == "D1-SYN"]
    assert ex and set(ex[0]) == {"gate_id", "outcome", "flags", "record_sha256", "private"}
    g = man["gates"]["D1-SYN"]
    assert g["private"] and g["verdict"] == "pass" and "metrics" not in json.dumps(g)
    assert g["first_complete_run"] == {"outcome": "pass", "record_sha256": priv["record_sha256"]}
    sup = json.loads((root / "private" / "manifest_private.json").read_text())
    assert sup["executions"][0]["execution_id"] == priv["execution_id"] and sup["executions"][0]["metrics"]


def test_merge_brings_the_private_tree_along(h3, tmp_path):
    server = Harness(repo=h3.repo, results=tmp_path / "server", policy_dir=h3.policy_dir, provenance=h3.prov)
    a = server.run_gate("D1-SYN", lambda: heat_result(states=["d1_base"], settings={
        "iescore_M2_tight": dict(TIGHT_M2)}), area="leg_d1")
    rep = merge(h3, server.store.root)
    assert not rep["conflicts"] and any(x.startswith("private/") for x in rep["appended_lines"])
    assert (h3.private_store.record_path("D1-SYN", a["execution_id"])).is_file()
    assert M.build(h3)["summary"]["integrity_ok"]


def test_moved_private_record_is_an_integrity_problem(h3):
    rec = h3.run_gate("D1-SYN", lambda: heat_result(states=["d1_base"], settings={
        "iescore_M2_tight": dict(TIGHT_M2)}), area="leg_d1")
    src = Path(rec["record_path"])
    dst = h3.store.root / "records" / "D1-SYN" / src.name
    dst.parent.mkdir(parents=True)
    dst.write_bytes(src.read_bytes())
    src.chmod(0o644)
    src.unlink()
    m = M.build(h3)
    assert not m["summary"]["integrity_ok"]
    assert m["integrity"]["private_routing_mismatch"] or m["integrity"]["records_without_shard_line"]


# ============================================================================================ D5: imported executions
def test_imported_complete_run_is_the_first_complete_run_with_its_caveat(h):
    later = h.run_gate("SYN-NEG", lambda: dict(engine={"heat_m_kg_s": [0.0, 0.0412]},
                                                reference={"heat_m_kg_s": [0.0, 0.0]}, states=["s1", "s2"],
                                                settings={"iescore_M2_tight": dict(TIGHT_M2)}), area="d1")
    imp = h.log_imported("SYN-NEG", area="imported_ci", outcome="pass", quantities=["heat_m_kg_s"], policy="1.0.0",
                         execution_id="import-ci-1-SYN-NEG", import_kind="ci_run", complete=True,
                         caveat="imported from a CI log (evidence class S)", source={"ci_run": 1},
                         started_utc="2020-01-01T00:00:00.000000Z", repo={"commit": "c1"}, evidence_class="S")
    assert imp["flags"]["complete"] and imp["flags"]["imported"] and imp["record_kind"] == "imported_execution"
    m = M.build(h)
    g = m["gates"]["SYN-NEG"]
    assert g["first_complete_run"]["execution_id"] == "import-ci-1-SYN-NEG" and g["first_complete_run"]["imported"]
    assert "IMPORTED" in g["first_complete_run_caveat"] and g["verdict"] == "pass"
    assert later["execution_id"] in g["executions"]
    with pytest.raises(ValueError):                         # a complete import must cover every registered entry
        h.log_imported("SYN-A-TESPY", area="imported_ci", outcome="pass", quantities=["heat_m_kg_s"], policy="2.0.0",
                       execution_id="x", import_kind="ci_run", complete=True, caveat="c", source={})


def test_verifier_recompute_is_exploratory_and_never_decides(h):
    rec = h.log_imported("SYN-A-TESPY", area="imported_verify", outcome="fail", quantities=["heat_m_kg_s"],
                         policy="2.0.0", execution_id="import-verify-heat-SYN-A-TESPY", import_kind="verifier_recompute",
                         reason="verifier recompute outside the harness", exploratory=True, caveat="verifier",
                         source={"file": "x"}, metrics={"heat_m_kg_s": 2e-9}, ended_utc="2026-10-29T17:49:57Z",
                         repo={"commit": "c3"})
    assert rec["flags"] == {"complete": False, "partial": True, "exploratory": True, "invalid": None, "imported": True,
                            "verifier_recompute": True}
    assert rec["gate_verdict"]["decides"] is False and rec["quantities"]["heat_m_kg_s"]["metric"] == 2e-9
    assert M.build(h)["gates"]["SYN-A-TESPY"]["verdict"] is None


def test_real_imports_are_well_formed():
    """The D5 import plan against the registered policies (no record is written): every CI import cites version 1,
    every verifier import version 2; only D1-NEG's CI imports are complete; D1 imports are private."""
    from xval.imported import CI_GATES, VERIFY, _ci_records
    recs = _ci_records()
    assert len(recs) == 2 * len(CI_GATES) == 10
    assert {r["gate_id"] for r in recs if r["complete"]} == {"D1-NEG"}
    assert all(r["policy"] == "1.0.0" and r["repo"]["commit"].startswith("9c6fbf7") for r in recs)
    if VERIFY.is_dir():
        from xval.imported import plan
        import xval
        p = plan(xval.default())
        assert len(p) == 53 and {r["policy"] for r in p if r["import_kind"] == "verifier_recompute"} == {"2.0.0"}
        assert not any(r["complete"] for r in p if r["import_kind"] == "verifier_recompute")
        assert not [r for r in p if r["import_kind"] == "verifier_recompute" and r["gate_id"].endswith("-INDEP")
                    and "heat" in r["execution_id"]]                     # stand-in references are not gate runs


# ============================================================================================ D7: envs and work logs
def test_work_logs_and_external_env_identity(h, tmp_path):
    log = tmp_path / "stdout.txt"
    log.write_bytes(b"solver says hello\n")
    res = heat_result(logs=[str(log), {"name": "octave out", "data": "runpf ok"}])
    rec = h.run_gate("SYN-A-TESPY", lambda: dict(res, codes={"tespy": {"version": "0.11.3",
                                                                        "executable": "/opt/x/bin/python"}}),
                     area="heat")
    assert rec["flags"]["complete"]
    wl = rec["work_logs"]
    assert [w["name"] for w in wl] == ["stdout.txt", "octave out"] and all(len(w["sha256"]) == 64 for w in wl)
    side = Path(rec["record_path"]).with_name(f"{rec['execution_id']}.{wl[0]['copied_as']}")
    assert side.read_bytes() == b"solver says hello\n"
    assert rec["codes"]["tespy"]["env_identity"]["pip_freeze_sha256"] == "3" * 64
    assert rec["codes"]["tespy"]["env_identity"]["conda_list_explicit_sha256"] == "2" * 64


def test_work_logs_on_the_failure_paths(h, tmp_path):
    """Decision D7 on the paths where logs matter most (S6a-2c review): an execution logged invalid keeps the side
    files its work_logs name, and a compute function that raises (or blocks) after writing a log hands it over with
    xval.attach_logs."""
    import xval
    log = tmp_path / "stdout.txt"
    log.write_bytes(b"external solver output\n")
    res = heat_result(logs=[str(log)])
    res["states"] = 5                                   # not a list of states: the evaluation raises
    rec = h.run_gate("SYN-A-TESPY", lambda: res, area="heat")
    assert rec["outcome"] == "invalid" and rec["work_logs"][0]["copied_as"]
    side = Path(rec["record_path"]).with_name(f"{rec['execution_id']}.{rec['work_logs'][0]['copied_as']}")
    assert side.read_bytes() == b"external solver output\n" and rec["side_files"]

    def boom():
        (tmp_path / "stdout2.txt").write_bytes(b"solver crashed: details\n")
        raise xval.attach_logs(RuntimeError("external code failed"), [str(tmp_path / "stdout2.txt")])
    rec = h.run_gate("SYN-A-TESPY", boom, area="heat")
    assert rec["outcome"] == "error" and rec["work_logs"][0]["name"] == "stdout2.txt"
    side = Path(rec["record_path"]).with_name(f"{rec['execution_id']}.{rec['work_logs'][0]['copied_as']}")
    assert side.read_bytes() == b"solver crashed: details\n"

    def blocked():
        raise xval.attach_logs(xval.Blocked("no solver"), [{"name": "probe.txt", "data": "not found"}])
    rec = h.run_gate("SYN-A-TESPY", blocked, area="heat")
    assert rec["outcome"] == "not_run" and rec["work_logs"][0]["sha256"]


def test_logs_of_a_case_that_is_not_public_are_hashed_only(h, tmp_path):
    """A server log can print the case's data: for a case that is not public, outside the private tree, the record
    keeps the log's sha256 and size only (decision D7 asks for a hash or a copy)."""
    from xval.testing import leg_result
    log = tmp_path / "octave_legacy.err"
    log.write_bytes(b"legacy state values\n")
    rec = h.run_gate("IES134-LEG-TIGHT", lambda: leg_result(logs=[str(log), str(tmp_path / "missing.log")]),
                     area="legacy")
    wl = rec["work_logs"]
    assert rec["flags"]["complete"] and not rec["case"]["public"] and not rec["private"]
    assert wl[0]["copied_as"] is None and "hash only" in wl[0]["note"] and len(wl[0]["sha256"]) == 64
    assert wl[1]["missing"] is True and not rec.get("side_files")


def test_season_gate_reads_the_sample_of_the_policy_in_force(tmp_path):
    """IES134-SEASON-DEFAULT's compute reads the sample the policy in force registers (S6a-2c review): season60 while
    policy_v2 is the newest file, the newest version's sample otherwise; the harness expects the same states."""
    import shutil
    from xval.gates import leg
    from xval.policy import POLICY_DIR, PolicySet
    v12 = tmp_path / "s6"
    v12.mkdir()
    for n in ("policy_v1.yaml", "policy_v1.yaml.sha256", "policy_v2.yaml", "policy_v2.yaml.sha256"):
        shutil.copy(POLICY_DIR / n, v12 / n)
    s2 = leg.season_sample(v12)
    assert (s2["name"], s2["count"], s2["policy_version"]) == ("season60", 60, "2.0.0")
    assert len(leg.season_list(v12)) == 60
    cur = PolicySet(POLICY_DIR, REPO).current
    smp = cur.doc["samples"][cur.index["IES134-SEASON-DEFAULT"][1]["sample"]]
    times = leg.season_list()
    assert leg.season_sample()["name"] == cur.index["IES134-SEASON-DEFAULT"][1]["sample"]
    assert len(times) == smp["count"]
    h = Harness(repo=REPO, results=tmp_path / "res", policy_dir=POLICY_DIR, provenance=StubProvenance())
    case, gate = cur.index["IES134-SEASON-DEFAULT"]
    assert h.expected_states(cur, case, gate)[0] == times
    if cur.version != "2.0.0":                      # the newest version removed times from season60: none is read
        assert set(times) < set(leg.season_list(v12))


def test_manifest_notes_the_external_env_of_the_v2_heat_records(h):
    m = M.build(h)
    note = m["external_env_notes"][0]
    assert note["conda_list_explicit_sha256"].startswith("4ed00211b2a7") and len(note["conda_list_explicit_sha256"]) == 64
    assert note["pip_freeze_sha256"].startswith("8c8898a7f14d") and len(note["pip_freeze_sha256"]) == 64


# ============================================================================================ public-release leak check
def _sim():
    spec = importlib.util.spec_from_file_location("ai4r_prs_xval_test", REPO / "cases" / "public_release_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_public_release_leak_check(tmp_path):
    sim = _sim()
    item = {"id": "s6-xval-private-records", "path": "xval/results/s6/private/", "removable_for_public_release": True,
            "public_leak_check": {"root": "xval/results/s6/", "record_dir_prefixes": ["D1-"],
                                  "forbidden_text": ["private/records/"],
                                  "redacted_manifest": {"file": "manifest.json", "gate_prefixes": ["D1-"],
                                                        "allowed_execution_keys": ["gate_id", "outcome", "flags",
                                                                                   "record_sha256", "private"]}}}
    root = tmp_path / "xval" / "results" / "s6"
    (root / "records" / "MP9-A-MATPOWER").mkdir(parents=True)
    good = {"executions": [{"gate_id": "D1-NEG", "outcome": "pass", "flags": {}, "record_sha256": "a", "private": True}],
            "gates": {"D1-NEG": {"executions": [{"gate_id": "D1-NEG", "outcome": "pass", "flags": {},
                                                 "record_sha256": "a", "private": True}],
                                 "first_complete_run": {"outcome": "pass", "record_sha256": "a"}}}}
    (root / "manifest.json").write_text(json.dumps(good))
    assert sim.check_leaks(tmp_path, [item]) == []
    bad = json.loads(json.dumps(good))
    bad["executions"][0]["metrics"] = {"heat_m_kg_s": 5e-12}
    bad["gates"]["D1-NEG"]["first_complete_run"]["record"] = "private/records/D1-NEG/x.json"
    (root / "manifest.json").write_text(json.dumps(bad))
    (root / "records" / "D1-NEG").mkdir()
    probs = sim.check_leaks(tmp_path, [item])
    assert any("record directory" in p for p in probs) and any("metrics" in p for p in probs)
    assert any("private/records/" in p for p in probs) and any("first_complete_run" in p for p in probs)
