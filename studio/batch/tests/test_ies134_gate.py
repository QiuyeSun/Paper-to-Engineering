"""Unit tests of the IES134 acceptance gate (ies134_gate.py) and of its use in orchestrator.stage_ies134.

Synthetic solutions are built from the stored base reference of the kit:
  good            the reference moved along exact or near-exact invariances of the equations (uniform voltage-angle
                  rotation, uniform hydraulic-pressure shift, 1e-7 shifts of gas pressure and temperatures): every
                  network equation still holds within tolerance, but no value equals the reference
  bad             every 7th value of every field perturbed by 1 % + 0.01
  reference copy  the reference itself (satisfies the equations, must not be accepted)
  missing field   required field / elements / carriers absent, non-finite values, ids that are not global ids
"""
import copy
import json
import math

import pytest

import ies134_gate as G
from conftest import KIT

SUITE = list(G.SUITE_KEYS)


@pytest.fixture(scope="module")
def V():
    return G.load_verifier()


@pytest.fixture(scope="module")
def ref(V):
    spec = V.rows_to_table(G._read_rows(G.kit_reference_path(KIT, "base")))
    return V.solution_from_table(spec)


def good_from(ref):
    s = copy.deepcopy(ref)
    s["electric"]["Va_deg"] = {k: v + 1e-6 for k, v in s["electric"]["Va_deg"].items()}   # slack angle not checked
    s["gas"]["P_gauge_kPa"] = {k: v + 1e-7 for k, v in s["gas"]["P_gauge_kPa"].items()}
    for car in ("heat", "cold"):
        for f in ("Ts_degC", "Tr_degC"):
            s[car][f] = {k: v + 1e-7 for k, v in s[car][f].items()}
        s[car]["p_Pa"] = {k: v + 10.0 for k, v in s[car]["p_Pa"].items()}
    return s


def bad_from(ref):
    s = copy.deepcopy(ref)
    for car in s:
        for f in s[car]:
            for i in list(s[car][f])[1::7]:
                s[car][f][i] = s[car][f][i] * 1.01 + 0.01
    return s


def results(carriers, applicable="yes", keys=SUITE):
    return {"applicable": applicable, "carriers": carriers, "verdict": "parity",
            "cases": {k: {"proposed": {"converged": True}} for k in keys}}


def write_ws(tmp_path, res=None, sol=None):
    d = tmp_path / "ies"
    d.mkdir(exist_ok=True)
    if res is not None:
        (d / G.RESULTS_FILE).write_text(json.dumps(res))
    if sol is not None:
        (d / G.SOLUTION_FILE).write_text(json.dumps(sol) if not isinstance(sol, str) else sol)
    return d


# ------------------------------------------------------------------------------------------------- in-memory gate
def test_good_solution_passes(V, ref):
    g = G.check_solution_gate(good_from(ref), KIT, verifier=V)
    assert g["verdict"] == "pass", g["problems_zh"]
    assert g["accepted"] is True
    assert g["carriers"] == ["electric", "gas", "heat", "cold"]
    assert all(c["passed"] is True for c in g["checks"])
    assert not any(g["reference_copy"].values())


@pytest.mark.parametrize("carriers", [["electric"], ["gas"], ["heat"], ["electric", "heat"]])
def test_good_single_carrier_passes(V, ref, carriers):
    sol = {c: good_from(ref)[c] for c in carriers}
    g = G.check_solution_gate(sol, KIT, carriers=carriers, verifier=V)
    assert g["verdict"] == "pass" and g["accepted"]
    assert {c["name"].split(".")[0] for c in g["checks"]} == set(carriers)


def test_bad_solution_fails_with_residuals(V, ref):
    g = G.check_solution_gate(bad_from(ref), KIT, verifier=V)
    assert g["verdict"] == "fail" and not g["accepted"]
    failed = [c for c in g["checks"] if c["passed"] is False]
    assert failed and all(c["value"] is not None and c["value"] > c["tolerance"] for c in failed)
    assert all(c["worst"] for c in failed)
    md = G.feedback_md(g, 1, 3)
    for c in failed:
        assert c["name"] in md and str(c["worst"]) in md
    assert "不通过" in md


def test_reference_copy_not_accepted(V, ref):
    g = G.check_solution_gate(copy.deepcopy(ref), KIT, verifier=V)
    assert all(c["passed"] is True for c in g["checks"])      # the equations hold ...
    assert g["verdict"] == "reference_copy" and not g["accepted"]   # ... but it is the stored reference
    assert all(g["reference_copy"].values())


def test_reference_copy_within_tolerance_and_partial(V, ref):
    near = copy.deepcopy(ref)
    near["electric"]["Vm_pu"] = {k: v + 5e-10 for k, v in near["electric"]["Vm_pu"].items()}
    g = G.check_solution_gate({"electric": near["electric"]}, KIT, verifier=V)
    assert g["verdict"] == "reference_copy"
    mixed = {"electric": copy.deepcopy(ref["electric"]), "heat": good_from(ref)["heat"]}   # one carrier copied
    g = G.check_solution_gate(mixed, KIT, verifier=V)
    assert g["verdict"] == "reference_copy" and g["reference_copy"] == {"electric": True, "heat": False}


def test_missing_required_field_unverified(V, ref):
    s = good_from(ref)
    del s["heat"]["Tr_degC"]
    g = G.check_solution_gate({"heat": s["heat"]}, KIT, verifier=V)
    assert g["verdict"] == "unverified" and not g["accepted"]
    assert g["fields"]["heat"]["Tr_degC"]["given"] is False


def test_missing_elements_unverified(V, ref):
    s = good_from(ref)
    for k in list(s["electric"]["Vm_pu"])[:2]:
        del s["electric"]["Vm_pu"][k]
    g = G.check_solution_gate({"electric": s["electric"]}, KIT, verifier=V)
    assert g["verdict"] == "unverified"
    assert g["fields"]["electric"]["Vm_pu"]["n_missing"] == 2


@pytest.mark.parametrize("n_nan", [3, None])      # some / all supply temperatures NaN
def test_nonfinite_values_unverified(V, ref, n_nan):
    s = good_from(ref)
    ids = list(s["heat"]["Ts_degC"])
    for k in ids[1:1 + n_nan] if n_nan else ids:
        s["heat"]["Ts_degC"][k] = float("nan")
        s["heat"]["Tr_degC"][k] = float("nan")
    g = G.check_solution_gate({"heat": s["heat"]}, KIT, verifier=V)
    # all-NaN: the unfixed checker drops every non-finite residual and reports all heat checks passed; the gate's
    # completeness rule makes it 未核验.  Some NaN: a check may also fail on them; either way not accepted.
    assert g["verdict"] == "unverified" if n_nan is None else g["verdict"] in ("unverified", "fail")
    assert not g["accepted"]
    assert g["fields"]["heat"]["Ts_degC"]["n_nonfinite"] == (n_nan or len(ids))


def test_local_ids_rejected_with_hint(V, ref):
    s = good_from(ref)
    e = {f: {str(n): v for n, v in enumerate(vals.values(), 1)} for f, vals in s["electric"].items()}
    g = G.check_solution_gate({"electric": e}, KIT, verifier=V)
    assert g["verdict"] == "unverified"
    assert g["fields"]["electric"]["Vm_pu"]["n_unknown_ids"] > 0
    assert "global_id" in G.feedback_md(g, 1, 3)


def test_field_without_unit_suffix_unverified(V, ref):
    s = good_from(ref)
    e = {"Vm": s["electric"]["Vm_pu"], "Va_deg": s["electric"]["Va_deg"]}
    g = G.check_solution_gate({"electric": e}, KIT, verifier=V)
    assert g["verdict"] == "unverified" and g["rejected"]


def test_declared_carrier_absent_unverified(V, ref):
    g = G.check_solution_gate({"electric": good_from(ref)["electric"]}, KIT, carriers=["electric", "heat"], verifier=V)
    assert g["verdict"] == "unverified" and g["fields"]["heat"] == {"present": False}


def test_undeclared_carrier_ignored(V, ref):
    sol = {"electric": good_from(ref)["electric"], "gas": bad_from(ref)["gas"]}
    g = G.check_solution_gate(sol, KIT, carriers=["electric"], verifier=V)
    assert g["verdict"] == "pass" and g["ignored_carriers"] == ["gas"]


def test_incomplete_optional_pressure_falls_back_to_loop_law(V, ref):
    s = good_from(ref)
    k0 = next(iter(s["heat"]["p_Pa"]))
    s["heat"]["p_Pa"][k0] = float("nan")
    g = G.check_solution_gate({"heat": s["heat"]}, KIT, verifier=V)
    assert g["verdict"] == "pass"
    assert any(c["name"] == "heat.loop_law" for c in g["checks"])


def test_empty_solution_missing(V):
    for sol in (None, {}, [], "x"):
        g = G.check_solution_gate(sol, KIT, verifier=V)
        assert g["verdict"] == "missing" and not g["accepted"]


# ------------------------------------------------------------------------------------------------- workspace gate
def test_workspace_verdicts(V, ref, tmp_path):
    cases = [
        (None, None, "no_results"),
        ("not json", None, "no_results"),
        (results(["electric"]), None, "missing"),
        (results(["electric"]), "{", "missing"),
        (results(["electric"]), {"electric": good_from(ref)["electric"]}, "pass"),
        (results(["electric"]), {"electric": copy.deepcopy(ref["electric"])}, "reference_copy"),
        (results(["electric"]), {"electric": bad_from(ref)["electric"]}, "fail"),
        (results(["electric"], keys=SUITE[:7]), {"electric": good_from(ref)["electric"]}, "incomplete_results"),
        (results([], applicable="no", keys=[]), {}, "not_applicable"),
        (results(["heat"], applicable="adapted"), {}, "adapted_only"),
        (results(["heat"], applicable="adapted"), {"heat": good_from(ref)["heat"]}, "pass"),
        (results([]), {"gas": good_from(ref)["gas"]}, "pass"),               # no declaration: carriers present
    ]
    for i, (res, sol, want) in enumerate(cases):
        d = tmp_path / f"w{i}"
        d.mkdir()
        if res is not None:
            (d / G.RESULTS_FILE).write_text(res if isinstance(res, str) else json.dumps(res))
        if sol is not None:
            (d / G.SOLUTION_FILE).write_text(sol if isinstance(sol, str) else json.dumps(sol))
        g = G.gate_workspace(d, KIT, verifier=V)
        assert g["verdict"] == want, (i, g["verdict"], g.get("problems_zh"))
        assert g["accepted"] is (want == "pass")
        assert G.needs_retry(g) is (want in G.RETRYABLE)


def test_workspace_uses_given_kit_not_agent_copy(V, ref, tmp_path):
    """An agent that edits ies134/kit/reference cannot turn a failing state into a passing one."""
    d = write_ws(tmp_path, results(["electric"]), {"electric": bad_from(ref)["electric"]})
    (d / "kit" / "reference").mkdir(parents=True)
    (d / "kit" / "reference" / "results.csv").write_text("carrier,local_id,global_id,quantity,unit,value,source\n")
    assert G.gate_workspace(d, KIT, verifier=V)["verdict"] == "fail"


# ------------------------------------------------------------------------------------------------- bounded loop
def _session_writer(d, ref, plan):
    """Fake agent: attempt n writes plan[n-1] as its solution; records the notes it was given."""
    notes = []

    def run_session(attempt, note):
        notes.append(note)
        if attempt > 1:     # what the agent reads at the start of a retry
            notes.append((d / G.FEEDBACK_FILE).read_text())
        kind = plan[min(attempt, len(plan)) - 1]
        sol = {"bad": bad_from(ref), "good": good_from(ref), "copy": copy.deepcopy(ref), "none": None}[kind]
        (d / G.RESULTS_FILE).write_text(json.dumps(results(["electric", "gas", "heat", "cold"])))
        if sol is None:
            (d / G.SOLUTION_FILE).unlink(missing_ok=True)
        else:
            (d / G.SOLUTION_FILE).write_text(json.dumps(sol))
        return {"attempt": attempt, "kind": kind}
    return run_session, notes


def test_retry_with_feedback_then_accept(V, ref, tmp_path):
    d = write_ws(tmp_path)
    run, notes = _session_writer(d, ref, ["bad", "good"])
    seen = []
    rec = G.run_gated(d, KIT, run, verifier=V, on_gate=lambda g: seen.append(g["verdict"]))
    assert [h["verdict"] for h in rec["history"]] == ["fail", "pass"] == seen
    assert rec["final"]["accepted"] is True and rec["n_attempts"] == 2
    assert notes[0] == "" and G.FEEDBACK_FILE in notes[1]
    assert "attempt 1 of 3" in notes[2] and "`fail`" in notes[2] and "| 不通过 |" in notes[2]
    assert "`pass`" in (d / G.FEEDBACK_FILE).read_text()          # no stale failure feedback is left behind
    assert json.loads((d / G.RECORD_FILE).read_text())["final"]["verdict"] == "pass"


def test_retries_bounded_and_final_verdict_recorded(V, ref, tmp_path):
    d = write_ws(tmp_path)
    run, notes = _session_writer(d, ref, ["copy", "none", "bad"])
    rec = G.run_gated(d, KIT, run, max_retries=5, verifier=V)       # capped at MAX_RETRIES = 2
    assert len(rec["sessions"]) == 3
    assert [h["verdict"] for h in rec["history"]] == ["reference_copy", "missing", "fail"]
    assert rec["final"]["accepted"] is False
    assert "last attempt" in (d / G.FEEDBACK_FILE).read_text()


def test_terminal_verdict_no_retry(V, tmp_path):
    d = write_ws(tmp_path)
    calls = []

    def run(attempt, note):
        calls.append(attempt)
        (d / G.RESULTS_FILE).write_text(json.dumps(results([], applicable="no", keys=[])))
        (d / G.SOLUTION_FILE).write_text("{}")
    rec = G.run_gated(d, KIT, run, verifier=V)
    assert calls == [1] and rec["final"]["verdict"] == "not_applicable" and not rec["final"]["accepted"]


def test_budget_and_stop(V, ref, tmp_path):
    d = write_ws(tmp_path)
    run, _ = _session_writer(d, ref, ["bad"])
    rec = G.run_gated(d, KIT, run, verifier=V, can_start=lambda: False)
    assert len(rec["sessions"]) == 1 and rec["budget_exhausted_before_attempt"] == 2
    rec = G.run_gated(d, KIT, run, verifier=V, stopped=lambda: True)
    assert rec["stopped"] and rec["final"] is None


def test_verifier_load_failure_fails_closed(ref, tmp_path):
    d = write_ws(tmp_path)
    run, _ = _session_writer(d, ref, ["good"])
    rec = G.run_gated(d, KIT, run, verifier=ImportError("no checker"))
    assert rec["final"]["verdict"] == "gate_error" and not rec["final"]["accepted"]


# ------------------------------------------------------------------------------------------------- orchestrator
def test_orchestrator_stage_success_comes_from_gate(ref, tmp_path, monkeypatch):
    """The agent's own report says 'advantage' and its CLAIM says ok; the stage records the gate's verdict."""
    import orchestrator as O
    monkeypatch.setattr(O, "IES_GATE", True)
    plans = {"P1": ["copy", "copy", "copy"], "P2": ["bad", "good"]}
    for key, plan in plans.items():
        pp = O.Paper(tmp_path / "root", tmp_path / "sealed", key)
        (pp.rounds / "A1").mkdir(parents=True)
        (pp.rounds / "A1" / "REPORT.md").write_text("method")
        (pp.work / "paper").mkdir(parents=True)
        (pp.work / "paper" / "paper.md").write_text("paper")
        pp.update(best={"tag": "A1", "verdict": "reproduced", "score": 1.0})
        prompts = []

        def fake_codex(workdir, prompt, logdir, effort, timeout_s, add_dirs=(), _plan=plan, _p=prompts):
            _p.append(prompt)
            n = len(_p)
            kind = _plan[min(n, len(_plan)) - 1]
            sol = {"bad": bad_from(ref), "good": good_from(ref), "copy": copy.deepcopy(ref)}[kind]
            (workdir / G.RESULTS_FILE).write_text(json.dumps({**results(["electric", "gas", "heat", "cold"]),
                                                              "verdict": "advantage"}))
            (workdir / G.SOLUTION_FILE).write_text(json.dumps(sol))
            (workdir / "CLAIM_IES134.json").write_text(json.dumps({"ies134_ok": True}))
            return {"rc": 0, "wall_s": 1.0, "tokens": 10}
        monkeypatch.setattr(O, "codex_run", fake_codex)
        O.stage_ies134(pp, KIT)
        st = pp.status()
        assert st["ies_state"] == "done" and st["ies_verdict"] == "advantage"
        assert "solution_base.json" in prompts[0] and "Acceptance gate" in prompts[0]
        if key == "P1":
            assert st["ies_gate"] == "reference_copy" and st["ies_ok"] is False and len(prompts) == 3
        else:
            assert st["ies_gate"] == "pass" and st["ies_ok"] is True and len(prompts) == 2
            assert "GATE_FEEDBACK.md" in prompts[1]
        assert (pp.ies / G.RECORD_FILE).is_file()
        assert st["ies_gate_attempts"] == len(prompts)


def test_orchestrator_gate_off_keeps_v1_behaviour(ref, tmp_path, monkeypatch):
    import orchestrator as O
    monkeypatch.setattr(O, "IES_GATE", False)
    pp = O.Paper(tmp_path / "root", tmp_path / "sealed", "P0")
    (pp.rounds / "A1").mkdir(parents=True)
    (pp.work / "paper").mkdir(parents=True)
    (pp.work / "paper" / "paper.md").write_text("paper")
    pp.update(best={"tag": "A1", "verdict": "reproduced", "score": 1.0})
    prompts = []

    def fake_codex(workdir, prompt, logdir, effort, timeout_s, add_dirs=()):
        prompts.append(prompt)
        (workdir / G.RESULTS_FILE).write_text(json.dumps(results(["electric"])))
        return {"rc": 0, "wall_s": 1.0, "tokens": 10}
    monkeypatch.setattr(O, "codex_run", fake_codex)
    O.stage_ies134(pp, KIT)
    st = pp.status()
    assert st["ies_state"] == "done" and "ies_gate" not in st and len(prompts) == 1
    assert "Acceptance gate" not in prompts[0]
