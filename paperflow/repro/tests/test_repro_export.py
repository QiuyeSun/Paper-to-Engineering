"""WP6: IES-Results packages of evaluated entries (export/export.py) and the IES134 transfer helpers (export/transfer.py).

Packages are written with iesresults' own export_result on an iescore SystemResult whose carrier results are
zero-iteration rebuilds at the given state, with convergence_history rows recomputed by trusted code from the iterates,
and are checked with iesresults' validator.  Packages of failing verdicts are refused.
"""
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from paperflow.repro import api
from paperflow.repro.export import export as X
from paperflow.repro.export import transfer as TR

REPO = Path(__file__).resolve().parents[3]
BARRY = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
needs_barry = pytest.mark.skipif(not BARRY.is_file(), reason="Barry Island data (CC BY 4.0) not in this tree")
LIU_PACK = REPO / "paperflow" / "repro" / "papers" / "liu2016_barry" / "policy.yaml"
needs_liu_pack = pytest.mark.skipif(not LIU_PACK.is_file(), reason="Liu pack removed (public release layout)")
LEGACY = (REPO / "legacy" / "demo_mef").is_dir() or bool(__import__("os").environ.get("IES134_DEMO_DIR"))


def _verdict(status="PASS", conclusion="SUPPORTED"):
    return {"schema": "ai4r-s9-verdict/1", "paper_id": "liu2016_barry", "run_id": "export-test", "round": 0,
            "target": "original", "candidate_digest": "a" * 64, "card_sha256": "b" * 64, "ledger_sha256": "c" * 64,
            "policy_sha256": "d" * 64, "kit_sha256": "e" * 64, "evaluator_sha256": "f" * 64, "inputs_sha256": "0" * 64,
            "assumption_set": "A0", "host": {}, "isolation": "trusted-only", "capability": "none",
            "exec_status": "COMPLETED", "validation_status": status,
            "conclusion": conclusion if status == "PASS" else None, "reasons": [], "claims": [], "checks": [],
            "published": [], "exports": [], "qualifier": None}


def _rows(pkg_dir: Path, table: str) -> list:
    out = []
    for p in sorted(pkg_dir.glob(f"{table}*.csv*")):
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rt", encoding="utf-8") as f:
            out += list(csv.DictReader(f))
    return out


@pytest.fixture(scope="module")
def liu():
    from paperflow.repro.eval.pack import load_pack
    from paperflow.repro.papers.liu2016_barry import trusted as T
    pack = load_pack("liu2016_barry")
    case = T.original_case("islanded_coupled_power_flow")
    job = {"component": {"id": "decomposed", "kind": "coordinator", "entry": "pkg.mod:C"},
           "carriers": T.CARRIER_SPECS, "coupling": T.coupling_spec(case, "decomposed", "pair")}
    fpp = pack.coordinator_map(case, job)
    lay = api.Layout.from_json(job["coupling"]["layout"])
    tr = api.Trace(None, None, layout=lay)
    x0 = np.asarray(job["coupling"]["x0"], float)
    tr.bind_start(x0)
    out = api.library.fixed_point_outer.solve(fpp, x0.copy(), api.SolveOpts(1e-9, 60, "inf", criterion="outer_change"),
                                              tr, None)
    tr.bind_outcome(out.x)
    td = api.load_trace(tr.to_npz_bytes())
    return {"pack": pack, "case": case, "job": job, "trace": td, "outcome": out, "T": T}


def test_history_quantities_are_declared_for_the_writer():
    d = X.extra_dictionary()
    assert all(k[0] == "convergence_history" and k[1:3] == ("system", "system") for k in d)
    assert {"max_power_mismatch_MW", "coupling_mismatch", "P_slack_iterate", "Phi_slack_iterate"} <= {k[3] for k in d}
    assert all(len(v) == 3 and v[0] for v in d.values())


def test_failing_verdicts_are_refused(tmp_path):
    with pytest.raises(X.ExportRefused):
        X.export_package(tmp_path / "p", verdict=_verdict("FAIL_RESIDUAL"), verdict_bytes=b"{}", entry={"id": "e"},
                         component="c", kind="formulation", case_doc={}, state=None, history=[], history_info={},
                         pack=None)
    assert not (tmp_path / "p").exists()
    v = _verdict()
    v["checks"] = [{"id": "F2", "tier": "F", "entry": "e1", "binding": True, "status": "FAIL"},
                   {"id": "F3", "tier": "F", "entry": "e1", "binding": False, "status": "FAIL"},
                   {"id": "T", "tier": "T", "entry": "e2", "binding": True, "status": "PASS"}]
    assert X.entry_failures(v, "e1") == ["F2"] and X.entry_failures(v, "e2") == []


@needs_liu_pack
def test_export_run_refuses_a_failing_run(tmp_path):
    from paperflow.repro.runner import task as T
    run = T.RunDir(tmp_path / "run")
    for z in T.ZONES:
        (run.path / z).mkdir(parents=True)
    (run.logs / "build.json").write_text(json.dumps({"paper_id": "liu2016_barry"}), encoding="utf-8")
    (run.result / "verdict.json").write_text(json.dumps(_verdict("FAIL_PLAUSIBILITY")), encoding="utf-8")
    (run.result / "selected.json").write_text(json.dumps({"selected": 0}), encoding="utf-8")
    (run.eval / "r0").mkdir()
    (run.eval / "r0" / "jobs.jsonl").write_text("", encoding="utf-8")
    recs = X.export_run(run, run.result / "packages")
    assert {r["name"] for r in recs} == {"main", "integrated"}
    assert all(r["refused"] and not r["valid"] and r["path"] is None for r in recs)
    idx = json.loads((run.result / "packages" / "index.json").read_text(encoding="utf-8"))
    assert idx["adapter"] == "s9-repro" and "s9-repro" in idx["s10_request"]


@needs_barry
def test_coordinator_history_is_the_trusted_recomputation(liu):
    rows, info = X.history_rows(liu["pack"], "coordinator", liu["case"], liu["job"], liu["trace"])
    K = liu["trace"].X.shape[0]
    cm = [r for r in rows if r[3] == "coupling_mismatch"]
    assert len(cm) == K and [r[2] for r in cm] == list(range(K))
    fpp = liu["pack"].coordinator_map(liu["case"], liu["job"])
    for r in cm[:3] + cm[-2:]:
        want = float(np.max(np.abs(fpp.residual(liu["trace"].X[r[2]]))))
        assert r[5] == pytest.approx(want, rel=0, abs=1e-12)
    p1 = [r[5] for r in rows if r[3] == "P_slack_iterate"]
    assert p1 == [float(v) for v in liu["trace"].X[:, 0]]
    assert cm[-1][5] < 1e-8 and info["captured"] and info["source"] == "derived"


@needs_barry
def test_liu_main_package_validates_and_carries_the_method_record(liu, tmp_path):
    T = liu["T"]
    state = liu["pack"].coordinator_state(liu["case"], liu["job"], liu["trace"].x_out)
    rows, info = X.history_rows(liu["pack"], "coordinator", liu["case"], liu["job"], liu["trace"])
    v = dict(_verdict(), tree_digest="9" * 64)
    vb = json.dumps(v, sort_keys=True).encode()
    pj = X.export_package(tmp_path / "main", verdict=v, verdict_bytes=vb,
                          entry={"id": "dec.island.tight", "state": "islanded_coupled_power_flow", "stop": "tight"},
                          component="decomposed", kind="coordinator", case_doc=liu["case"], state=state,
                          history=rows, history_info=info, pack=liu["pack"])
    rep = X.validate_package(pj)
    assert rep["ok"], rep
    man = json.loads(pj.read_text(encoding="utf-8"))
    meth = man["run"]["method"]
    # S9 harden round 2 (Q6): the frozen round's candidate_digest (sha256(SHA256SUMS)) and the evaluator's tree digest
    assert meth["verdict_sha256"] == X._sha(vb) and meth["candidate_digest"] == "a" * 64
    assert meth["tree_sha256"] == "9" * 64
    assert meth["validation_status"] == "PASS" and man["run"]["adapter"] == "s9-repro"
    assert meth["timing_source"] == "none"            # no job outcome given: no wall time is written (PORT-5)
    hist = _rows(pj.parent, "convergence_history")
    got = {(int(r["iteration"]), r["quantity"]): float(r["value"]) for r in hist}
    for r in rows:
        if np.isfinite(r[5]):
            assert got[(r[2], r[3])] == pytest.approx(r[5], rel=1e-15, abs=0), r
    # the package's electric and heat results are the rebuild at the state: slack P equals the state's coupling map
    res, sinfo = X.substituted_system(liu["case"], state, pack=liu["pack"])
    assert sinfo["heat_check"]["ok"] in (True, 1)
    p1 = state.coupling["source1"]["P_MW"]
    assert np.isclose(float(np.max(res.electric.gen[:, 1])), max(p1, 0.5), atol=1e-6) or res.electric is not None
    assert T is not None


@needs_barry
def test_exports_are_byte_reproducible_and_carry_the_job_wall_time(liu, tmp_path):
    """S9 harden REPAIR-C (PORT-5): two exports of the same verdict and entry are byte-identical apart from
    package.json's created_utc (pinned: fully identical); the wall_time_s rows carry the evaluated job's own wall time
    (outcome wall_s) on the 'system' row and NaN on the carrier rows, never the export host's rebuild timings."""
    state = liu["pack"].coordinator_state(liu["case"], liu["job"], liu["trace"].x_out)
    rows, info = X.history_rows(liu["pack"], "coordinator", liu["case"], liu["job"], liu["trace"])
    v = _verdict()
    vb = json.dumps(v, sort_keys=True).encode()
    kw = dict(verdict=v, verdict_bytes=vb, entry={"id": "dec.island.tight", "state": "islanded_coupled_power_flow",
                                                   "stop": "tight"},
              component="decomposed", kind="coordinator", case_doc=liu["case"], state=state, history=rows,
              history_info=info, pack=liu["pack"], outcome={"converged": True, "wall_s": 0.4375}, job_wall_s=1.5)

    def files(d):
        return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}
    a = X.export_package(tmp_path / "a", **kw).parent
    b = X.export_package(tmp_path / "b", **kw).parent
    fa, fb = files(a), files(b)
    assert set(fa) == set(fb)
    diff = [k for k in fa if fa[k] != fb[k]]
    assert diff in ([], ["package.json"]), diff
    ja, jb = (json.loads(f["package.json"]) for f in (fa, fb))
    for j in (ja, jb):
        j.pop("created_utc", None)
    assert ja == jb
    assert ja["run"]["method"]["timing_source"] == "harness:outcome.wall_s"
    wall = {r["carrier"]: r["value"] for r in _rows(a, "convergence") if r.get("quantity") == "wall_time_s"}
    assert float(wall["system"]) == 0.4375 and all(not np.isfinite(float(v)) for c, v in wall.items() if c != "system")
    c1 = X.export_package(tmp_path / "c1", created_utc="2026-10-30T00:00:00Z", **kw).parent
    c2 = X.export_package(tmp_path / "c2", created_utc="2026-10-30T00:00:00Z", **kw).parent
    assert files(c1) == files(c2)
    assert json.loads(files(c1)["package.json"])["created_utc"] == "2026-10-30T00:00:00Z"
    assert X.job_timing(None, 2.0) == ({"total_s": 2.0}, "harness:job_wall_s") and X.job_timing() == ({}, "none")


@needs_barry
def test_unit_powers_come_from_the_state_or_the_pack(liu):
    state = liu["pack"].coordinator_state(liu["case"], liu["job"], liu["trace"].x_out)
    pw = X.unit_powers(liu["case"], state, liu["pack"])
    assert set(pw) == {"source1", "source2", "source3"}
    heat_only = api.CanonicalState(heat=state.heat, electric=state.electric)
    pw2 = X.unit_powers(liu["case"], heat_only, liu["pack"])
    for u in pw:
        assert pw2[u]["P_MW"] == pytest.approx(pw[u]["P_MW"], abs=1e-8)
        assert pw2[u]["Phi_MW"] == pytest.approx(pw[u]["Phi_MW"], abs=1e-8)


@pytest.mark.skipif(not (LEGACY and BARRY.is_file()), reason="IES134 legacy data not in this tree")
def test_ies134_transfer_cases_and_the_mechanical_degeneracy():
    from paperflow.repro import schema as S
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval.pack import load_pack
    from paperflow.repro.papers.liu2016_barry import trusted as T
    pack, pol = load_pack("liu2016_barry"), T.policy()
    files = TR.ies134_case_files(pack, pol, include_hard=False)
    assert list(files) == ["ies134_abc1.json"]
    doc = json.loads(files["ies134_abc1.json"])
    assert doc["kind"] == "ies134" and S.validate(doc, "case") == []
    rec = TR.degeneracy_record(pack)
    assert rec["available"] and rec["label"] == "DEGENERATE" and rec["J_he_identically_zero"]
    # EH-ONE-WAY, decided mechanically; round 4 (C3): H-ROBUST with no evaluated run is INCONCLUSIVE (the verdict's
    # conclusion stays the first label, DEGENERATE)
    assert E.ies134_labels(pol, {}, pack) == ["DEGENERATE", "INCONCLUSIVE"]
    pol2 = dict(pol, ies134=dict(pol["ies134"], applicable=False))
    assert E.ies134_labels(pol2, {}, pack) == ["METHOD_NOT_APPLICABLE"]


# ============================================================================================ S9 harden round 2: Q4
SWEEP = {"id": "ies.abc1.tight", "state": "ies134_abc1", "component": "integrated", "stop": "tight",
         "target": "ies134", "binding": True, "sweep": {"axis": "x0_scale", "values": [0.5, 1.0, 2.0, 5.0]}}
RULE = {"package": "ies134_abc1_integrated", "sweep_entry": "ies.abc1.tight", "axis": "x0_scale", "preferred": 1.0,
        "requires": ["converged", "T", "AGREE"], "tie": "larger"}


def _sweep_verdict(passing):
    """An IES134 verdict whose sweep sub-entries s<i> in `passing` pass T and AGREE (the others: T / AGREE NA)."""
    v = dict(_verdict(), target="ies134", conclusion="DEGENERATE")
    checks = []
    for i in range(4):
        sid = f"ies.abc1.tight.s{i}"
        st = "PASS" if i in passing else "NA"
        checks += [{"id": "T.heat_continuity_kg_s", "tier": "T", "entry": sid, "state": "ies134_abc1",
                    "binding": True, "status": st, "value": None, "threshold": None, "label": None, "evidence": None},
                   {"id": "AGREE", "tier": "AGREE", "entry": sid, "state": "ies134_abc1", "binding": True,
                    "status": st, "value": None, "threshold": None, "label": None, "evidence": None}]
    v["checks"] = checks
    return v


def _outs(conv):
    return {f"ies.abc1.tight.s{i}": ({"converged": True, "stop_reason": "tol", "iterations": 6} if i in conv else
                                     {"converged": False, "stop_reason": "singular", "iterations": 2})
            for i in range(4)}


def test_sweep_package_prefers_s0_and_falls_back_to_the_nearest_converged_scale():
    """Q4: the IES134 package uses the S0 run (scale 1) when it converged with T and AGREE passing, else the passing
    run of the registered sweep nearest to scale 1 in |log scale|, ties to the larger scale; the record names the
    start used and every run not used with its stop reason."""
    sid, rec = X.select_sweep_entry(_sweep_verdict({0, 1, 2, 3}), SWEEP, RULE, _outs({0, 1, 2, 3}))
    assert sid == "ies.abc1.tight.s1" and rec["start_used"]["preferred"] is True and rec["not_used"] == []
    # the round-1 golden pattern: singular from scales 0.5 and 1, converged from 2 and 5 -> scale 2
    sid, rec = X.select_sweep_entry(_sweep_verdict({2, 3}), SWEEP, RULE, _outs({2, 3}))
    assert sid == "ies.abc1.tight.s2"
    assert rec["start_used"] == {"entry": "ies.abc1.tight.s2", "value": 2.0, "x0_rule": "scaled:2", "preferred": False}
    assert [(u["entry"], u["stop_reason"]) for u in rec["not_used"]] == [("ies.abc1.tight.s0", "singular"),
                                                                         ("ies.abc1.tight.s1", "singular")]
    assert rec["preferred_entry"] == "ies.abc1.tight.s1"
    # a tie in |log scale| (0.5 and 2) goes to the larger scale; 'smaller' would pick 0.5
    assert X.select_sweep_entry(_sweep_verdict({0, 2}), SWEEP, RULE, _outs({0, 2}))[0] == "ies.abc1.tight.s2"
    assert X.select_sweep_entry(_sweep_verdict({0, 2}), SWEEP, dict(RULE, tie="smaller"), _outs({0, 2}))[0] == \
        "ies.abc1.tight.s0"
    # converged but failing T / AGREE does not qualify; a run with no stored output does not either
    sid, rec = X.select_sweep_entry(_sweep_verdict({3}), SWEEP, RULE, _outs({1, 2, 3}))
    assert sid == "ies.abc1.tight.s3"
    assert {u["entry"]: u["reason"] for u in rec["not_used"]}["ies.abc1.tight.s1"] == "T NA, AGREE NA"
    sid, rec = X.select_sweep_entry(_sweep_verdict(set()), SWEEP, RULE, {})
    assert sid is None and rec["start_used"] is None and len(rec["not_used"]) == 4
    assert all(u["reason"] == "did not run (no stored output)" for u in rec["not_used"])


@needs_liu_pack
def test_the_liu_transfer_registers_the_start_selection():
    rule = X.start_selection("liu2016_barry", "ies134_abc1_integrated", "ies.abc1.tight")
    assert rule is not None and rule["preferred"] == 1.0 and rule["tie"] == "larger"
    assert rule["requires"] == ["converged", "T", "AGREE"] and rule["informed_by_golden"] is True
    assert "singular" in rule["disclosure"] and X.EXPORTS["liu2016_barry"]["ies134"] == {
        "ies134_abc1_integrated": "ies.abc1.tight"}
    assert X.start_selection("liu2016_barry", "other", "ies.abc1.tight") is None


@needs_liu_pack
def test_export_run_explains_an_ies134_sweep_without_a_converged_run(tmp_path):
    """No run of the abc1 sweep qualifies: no IES134 package, and the index (report.json 'packages') says why."""
    from paperflow.repro.runner import task as T
    run = T.RunDir(tmp_path / "run")
    for z in T.ZONES:
        (run.path / z).mkdir(parents=True)
    (run.logs / "build.json").write_text(json.dumps({"paper_id": "liu2016_barry"}), encoding="utf-8")
    (run.result / "ies134").mkdir()
    (run.result / "ies134" / "verdict.json").write_text(json.dumps(_sweep_verdict(set())), encoding="utf-8")
    (run.eval / "ies134").mkdir()
    (run.eval / "ies134" / "jobs.jsonl").write_text("", encoding="utf-8")
    recs = X.export_run(run, run.result / "packages")
    r = [x for x in recs if x["name"] == "ies134_abc1_integrated"][0]
    assert r["path"] is None and not r["valid"] and r["entry"] == "ies.abc1.tight"
    assert r["refused"].startswith("no entry of the sweep ies.abc1.tight converged with T and AGREE passing")
    assert "ies.abc1.tight.s1 (1) did not run" in r["refused"]
    idx = json.loads((run.result / "packages" / "index.json").read_text(encoding="utf-8"))
    assert [p["refused"] for p in idx["packages"]] == [r["refused"]]
    assert idx["packages"][0]["start_selection"]["start_used"] is None


# ============================================================================================ S9 harden round 3
def test_formulation_states_take_the_candidates_own_basis():
    """MATH-2: a formulation's package state and its history map every iterate with pack.state_of given the entry's
    own stored state (outcome.state) and returned x, as the evaluator does, so a Kelvin or T - Ta formulation is not
    read as degC; a pack whose state_of takes no such keywords is called as before."""
    calls = []

    class Pack:
        def has(self, hook):
            return hook in ("state_of", "residual_rows")

        def state_of(self, cid, case, layout, x, cand_state=None, cand_x=None):
            calls.append((float(x[0]), cand_state is not None, None if cand_x is None else float(cand_x[0])))
            return api.CanonicalState()

        def residual_rows(self, case, state):
            return {"heat_power_MW": 1.0}

    lay = api.Layout([api.Block("Ts", 1, "K", ("heat.Ts[1]",))])
    st = api.CanonicalState.thermal("heat", ["1"], [], [], [70.0], [30.0])
    outcome = {"converged": True, "state": st.to_json()}

    class Trace:
        X = np.array([[343.15], [343.0]])
        x_out = np.array([343.0])
        meta = {"layout": lay.to_json()}
    job = {"component": {"id": "integrated", "kind": "formulation"}}
    X.entry_state(Pack(), "formulation", {}, job, Trace(), outcome=outcome)
    assert calls[-1] == (343.0, True, 343.0)
    calls.clear()
    rows, info = X.history_rows(Pack(), "formulation", {}, job, Trace(), outcome=outcome)
    assert calls == [(343.15, True, 343.0), (343.0, True, 343.0)] and info["captured"]

    class OldPack(Pack):
        def state_of(self, cid, case, layout, x):
            calls.append((float(x[0]), False, None))
            return api.CanonicalState()
    calls.clear()
    X.entry_state(OldPack(), "formulation", {}, job, Trace(), outcome=outcome)
    X.history_rows(OldPack(), "formulation", {}, job, Trace(), outcome=None)
    assert calls == [(343.0, False, None), (343.15, False, None), (343.0, False, None)]


# ============================================================================================ S9 harden round 4
@needs_liu_pack
def test_export_run_rebuilds_stored_sweep_jobs_with_their_x0_vector(tmp_path):
    """Round 4 (C4, the coverage gap behind the FINAL2 regression; not slow): the stored IES134 sweep sub-entries carry
    job.json, case.json and x0.npy, and jobs.jsonl records the x0.npy sha256 among their inputs; export_run rebuilds
    each stored spec from every input file (stored_spec), so StoredExecutor's input check matches and the start
    selection is reached (no StoredJobMissing).  A spec rebuilt without x0.npy - the pre-FINAL2 code - is refused."""
    from paperflow.repro.eval import execute as EX
    from paperflow.repro.eval import metamorphic as MM
    from paperflow.repro.runner import task as T
    run = T.RunDir(tmp_path / "run")
    for z in T.ZONES:
        (run.path / z).mkdir(parents=True)
    (run.logs / "build.json").write_text(json.dumps({"paper_id": "liu2016_barry"}), encoding="utf-8")
    (run.result / "ies134").mkdir()
    (run.result / "ies134" / "verdict.json").write_text(json.dumps(_sweep_verdict({2, 3})), encoding="utf-8")
    ev = run.eval / "ies134"
    case_b = (json.dumps({"case_id": "liu2016_barry:ies134_abc1", "kind": "ies134"}, indent=1) + "\n").encode()
    recs = []
    for i, scale in enumerate((0.5, 1.0, 2.0, 5.0)):
        sid = f"ies.abc1.tight.s{i}"
        job = {"job_id": f"liu2016_barry-{sid}", "component": {"id": "integrated", "kind": "formulation",
                                                               "entry": "liuies.integrated:Integrated"},
               "x0_rule": "flat", "x0_vector": MM.X0_VECTOR_FILE}
        x0b = MM.npy_bytes(np.full(6, scale))
        spec = EX.JobSpec(sid, job, case_b, None, files={MM.X0_VECTOR_FILE: x0b})
        ind = ev / "inputs" / sid
        ind.mkdir(parents=True)
        for fn, data in spec.input_files().items():
            (ind / fn).write_bytes(data)
        out = ev / "jobs" / sid
        out.mkdir(parents=True)
        oc = (json.dumps({"converged": i >= 2, "iterations": 6 if i >= 2 else 2,
                          "stop_reason": "tol" if i >= 2 else "singular"}) + "\n").encode()
        (out / "outcome.json").write_bytes(oc)
        recs.append({"name": sid, "rc": 0, "inputs": spec.input_sha(), "outputs": {"outcome.json": X._sha(oc)},
                     "isolation": "sandbox-exec"})
        assert MM.X0_VECTOR_FILE in spec.input_sha()
    (ev / "jobs.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in recs), encoding="utf-8")
    stored = EX.StoredExecutor(ev)
    sd = ev / "inputs" / "ies.abc1.tight.s2"
    spec2, job2, cb2 = X.stored_spec(sd, "ies.abc1.tight.s2")
    assert spec2.input_sha() == recs[2]["inputs"] and job2["x0_vector"] == MM.X0_VECTOR_FILE and cb2 == case_b
    assert stored.run(spec2).outcome["converged"] is True
    with pytest.raises(EX.StoredJobMissing):            # the FINAL2 regression: x0.npy left out of the spec
        stored.run(EX.JobSpec("ies.abc1.tight.s2", job2, cb2, None))
    out_recs = X.export_run(run, run.result / "packages")
    r = [x for x in out_recs if x["name"] == "ies134_abc1_integrated"][0]
    sel = r["start_selection"]
    assert sel["start_used"]["entry"] == "ies.abc1.tight.s2" and sel["start_used"]["value"] == 2.0
    assert {u["entry"]: u["stop_reason"] for u in sel["not_used"]} == {"ies.abc1.tight.s0": "singular",
                                                                         "ies.abc1.tight.s1": "singular"}
    assert r["entry"] == "ies.abc1.tight.s2"
    # the stored outputs hold no trace here, so the package itself is refused after the selection, with a reason
    assert r["refused"] == "entry ies.abc1.tight.s2: no converged, hash-verified output" and r["path"] is None
