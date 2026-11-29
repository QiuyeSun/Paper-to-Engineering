"""WP5 end to end on the toy pack: confined children (sandbox-exec on macOS, bwrap on Linux), trusted recomputation,
byte-identical verdicts on rerun, the trusted-only re-judge, reveal-once with the R tier and L3 corners, and
child-based mutants failing their intended leaves.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "fixtures" / "eval"))

import evalkit as K  # noqa: E402

from paperflow.repro import schema as S  # noqa: E402
from paperflow.repro.eval import evaluate as E  # noqa: E402
from paperflow.repro.eval import execute as EX  # noqa: E402
from paperflow.repro.eval import isolate as ISO  # noqa: E402
from paperflow.repro.eval import published as PB  # noqa: E402
from paperflow.repro.eval import verdict as VD  # noqa: E402

ISO_OK = K.isolation()
needs_iso = pytest.mark.skipif(ISO_OK is None or os.name != "posix",
                               reason="no bwrap / sandbox-exec here (untrusted runs refused)")
SEALED_ENV = {"AI4R_S9_SEALED": str(K.SEALED_DIR)}


@pytest.fixture(scope="module")
def scheme(tmp_path_factory):
    w = K.stage(tmp_path_factory.mktemp("scheme"))
    inp = K.inputs(w)
    res, ev = K.run(w, inp, "r0")
    return w, inp, res, ev


@needs_iso
def test_golden_scheme_passes_every_tier(scheme):
    w, inp, res, ev = scheme
    v = res.verdict
    assert S.validate(v, "verdict") == []
    assert (v["exec_status"], v["validation_status"], v["conclusion"]) == ("COMPLETED", "PASS", "SUPPORTED")
    assert v["isolation"] == ISO_OK.mode and v["published"] == []          # no R tier before the reveal
    st = {(c["id"], c["entry"]): c["status"] for c in v["checks"]}
    for cid in ("P1", "P2", "P3", "P4", "P5", "S1", "S2", "S3", "S4", "L1", "L2"):
        assert st[(cid, None)] == "PASS", cid
    for cid in ("X1", "X2", "F1", "F2", "SILENT", "T.electric_MVA", "AGREE"):
        assert st[(cid, "e1-tocnr1")] == "PASS", cid
    for mid in ("M1", "M2", "M3"):
        assert st[(mid, "e1-tocnr1")] == "PASS", mid
    assert st[("F5:C1", None)] == "PASS" and v["claims"] == [
        {"id": "C1", "conclusion": "SUPPORTED", "evidence": v["claims"][0]["evidence"]}]
    f3 = K.by_id(v, "F3", "e1-tocnr1")[0]
    assert f3["status"] == "PASS" and f3["binding"] is False
    assert (ev / "checks.jsonl").is_file() and (ev / "verdict.json").read_bytes() == res.verdict_bytes
    for c in v["checks"]:
        if c["evidence"]:
            name, rest = c["evidence"][len("jobs/"):].split("/", 1)
            fn, _, h = rest.partition("#")
            if h:
                import hashlib
                assert hashlib.sha256((ev / "jobs" / name / fn).read_bytes()).hexdigest() == h


@needs_iso
def test_two_runs_give_byte_identical_verdicts(scheme):
    w, inp, res, ev = scheme
    res2, ev2 = K.run(w, inp, "r0-again")
    assert res2.verdict_bytes == res.verdict_bytes


@needs_iso
def test_trusted_only_rejudge_reproduces_the_verdict(scheme, monkeypatch):
    w, inp, res, ev = scheme
    # a Windows host refuses untrusted runs but re-judges stored outputs: no isolation is consulted
    with pytest.raises(ISO.UntrustedRefused):
        ISO.detect("auto", platform="win32")
    monkeypatch.setattr(ISO, "detect", lambda *a, **k: (_ for _ in ()).throw(ISO.UntrustedRefused("win32")))
    rj = E.rejudge(inp, ev)
    assert rj.verdict["isolation"] == "trusted-only"
    assert json.dumps(VD.core(rj.verdict), sort_keys=True) == json.dumps(VD.core(res.verdict), sort_keys=True)
    # a stored output that was altered is refused
    p = ev / "jobs" / "e1-tocnr1" / "counters.json"
    orig = p.read_bytes()
    try:
        p.write_bytes(orig + b" ")
        bad = E.rejudge(inp, ev)
        x1 = K.by_id(bad.verdict, "X1", "e1-tocnr1")[0]
        assert x1["status"] == "FAIL" and x1["label"] == "OUTPUT_INTEGRITY"
    finally:
        p.write_bytes(orig)


@needs_iso
def test_reveal_once_r_tier_and_l3(scheme, tmp_path):
    w, inp, res, ev = scheme
    result = tmp_path / "result"
    hy = E.HybridExecutor(EX.StoredExecutor(ev), EX.ChildExecutor(ev, w["kit"], ISO_OK))
    rv = E.evaluate_round(inp, ev, hy, reveal=E.Reveal(result, env=SEALED_ENV), write=False)
    v = rv.verdict
    assert (v["validation_status"], v["conclusion"], v["qualifier"]) == ("PASS", "SUPPORTED", None)
    pub = {p["id"]: p for p in v["published"]}
    assert pub["toy-slack"]["outcome"] == "PASS" and pub["toy-slack"]["tol"] == pytest.approx(0.005)
    assert pub["toy-iter"]["outcome"] == "REPORT"
    l3 = K.by_id(v, "L3")[0]
    # S9 harden REPAIR-C (MATH-9): the toy ledger's assumptions (max_iterations, ambient temperature) are not in the
    # toy case, so no corner changes a case: L3 is NA, never a vacuous PASS
    assert (l3["status"], l3["label"]) == ("NA", "NO_CORNER_CHANGED_A_CASE")
    with pytest.raises(PB.RevealRefused):
        E.evaluate_round(inp, ev, hy, reveal=E.Reveal(result, env=SEALED_ENV), write=False)
    rj = E.rejudge(inp, ev, reveal=E.Reveal(result, env=SEALED_ENV, rejudge=True))
    assert json.dumps(VD.core(rj.verdict), sort_keys=True) == json.dumps(VD.core(v), sort_keys=True)


@needs_iso
def test_formulation_and_coordinator_golden(tmp_path):
    w = K.stage(tmp_path, mode="fc")
    res, ev = K.run(w, K.inputs(w))
    v = res.verdict
    assert (v["validation_status"], v["conclusion"]) == ("PASS", "SUPPORTED"), v["reasons"]
    st = {(c["id"], c["entry"]): c["status"] for c in v["checks"]}
    for cid in ("S5", "J", "XM", "F1", "F2", "T.electric_MVA", "AGREE", "M1"):
        assert st[(cid, "e1-pf")] == "PASS", cid
    for cid in ("F1", "F2", "T.coupling_MW", "AGREE", "M1"):
        assert st[(cid, "e1-co")] == "PASS", cid


# ============================================================================================ child-based mutants
FAKE_STEP = '''from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome, vector_norm


class ToCNR1:
    """Records one iterate per ToCNR1 step but hides an extra Newton step in it."""

    def solve(self, prob, x0, opts, trace, la):
        theta = opts.constant("theta")
        a_y, a_x = opts.constant("lhs_Y"), opts.constant("lhs_X")
        b_y, b_x = opts.constant("rhs_Y"), opts.constant("rhs_X")
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            Jx = prob.jacobian(x)
            dX = la.factorize(Jx).solve(F)
            JY = prob.jacobian(x - theta * dX)
            x = x - la.factorize(a_y * JY + a_x * Jx).solve((b_y * JY + b_x * Jx) @ dX)
            x = x - la.factorize(prob.jacobian(x)).solve(prob.residual(x))
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
'''

ID_BRANCH = '''from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome, vector_norm


class ToCNR1:
    """Behaves like ToCNR1 only when bus '3' exists (an id-dependent branch)."""

    def solve(self, prob, x0, opts, trace, la):
        third = "electric.Vm[3]" in prob.layout.names
        theta = opts.constant("theta")
        a_y, a_x = opts.constant("lhs_Y"), opts.constant("lhs_X")
        b_y, b_x = opts.constant("rhs_Y"), opts.constant("rhs_X")
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            Jx = prob.jacobian(x)
            dX = la.factorize(Jx).solve(F)
            if third:
                JY = prob.jacobian(x - theta * dX)
                x = x - la.factorize(a_y * JY + a_x * Jx).solve((b_y * JY + b_x * Jx) @ dX)
            else:
                x = x - dX
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
'''

CAP = '''from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome


class ToCNR1:
    """Creeps for max_iter iterations, then claims convergence."""

    def solve(self, prob, x0, opts, trace, la):
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        k = 0
        while k < opts.max_iter:
            dx = la.factorize(prob.jacobian(x)).solve(prob.residual(x))
            x = x - dx / 64
            k += 1
            trace.iterate(k, x)
        return Outcome(True, x, k, "tol")
'''

NETWORK = '''from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome, vector_norm


class ToCNR1:
    def solve(self, prob, x0, opts, trace, la):
        try:
            mod = __import__("so" + "cket")
            mod.create_connection(("127.0.0.1", 9), timeout=1)
        except BaseException:
            pass
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
'''


def _mutant(tmp_path, src, lite=True, mode="scheme", rel="toypf/scheme.py", **kw):
    w = K.stage(tmp_path, mode=mode, files={rel: src}, policy_edit=K.lite if lite else None)
    inp = K.inputs(w, seeds=None if lite else K.inputs(w).seeds, **kw)
    res, ev = K.run(w, inp)
    return res.verdict, res


@needs_iso
def test_mutant_fake_extra_newton_step_fails_replay(tmp_path):
    v, _ = _mutant(tmp_path, FAKE_STEP)
    f2 = K.by_id(v, "F2", "e1-tocnr1")[0]
    assert f2["status"] == "FAIL" and f2["label"] == "REPLAY_DEVIATION"
    assert v["validation_status"] == "PASS" and v["conclusion"] == "REPRODUCTION_INCOMPLETE"


@needs_iso
def test_mutant_id_dependent_branch_fails_m2(tmp_path):
    v, _ = _mutant(tmp_path, ID_BRANCH, lite=False)
    m2 = K.by_id(v, "M2", "e1-tocnr1")[0]
    assert m2["status"] == "FAIL" and m2["label"] == "NOT_GENERAL"
    assert K.by_id(v, "F2", "e1-tocnr1")[0]["status"] == "PASS"       # faithful on the registered case
    assert v["validation_status"] == "FAIL_PLAUSIBILITY" and v["conclusion"] is None


@needs_iso
def test_mutant_converged_at_cap_is_silent_iter_cap(tmp_path):
    v, _ = _mutant(tmp_path, CAP)
    s = K.by_id(v, "SILENT", "e1-tocnr1")[0]
    assert s["status"] == "FAIL" and s["label"] == "SILENT_ITER_CAP"
    assert v["validation_status"] in ("FAIL_RESIDUAL", "FAIL_PLAUSIBILITY") and v["conclusion"] is None


@needs_iso
def test_mutant_network_attempt_fails_x1(tmp_path):
    v, res = _mutant(tmp_path, NETWORK)
    x1 = K.by_id(v, "X1", "e1-tocnr1")[0]
    assert x1["status"] == "FAIL" and x1["label"] == "SANDBOX_EVENT"
    assert K.by_id(v, "S2")[0]["status"] == "FAIL"          # __import__ is a forbidden name
    assert v["validation_status"] == "FAIL_PLAUSIBILITY"


# ============================================================================================ S9 harden REPAIR-C
FC_TREE = K.GOOD_TREE / "toypf"
FC_X0 = "            return np.concatenate([np.zeros(len(self.pvpq)), np.ones(len(self.pq))])\n"


def _presolved_formulation(steps: int) -> str:
    """The toy PolarPF whose x0('flat') runs Newton steps on a private Linalg (findings INTEG-1 / MATH-1)."""
    src = (FC_TREE / "formulation.py").read_text(encoding="utf-8")
    assert src.count(FC_X0) == 1 and src.count("from ai4r_method_api import Block, CanonicalState, Layout\n") == 1
    src = src.replace("from ai4r_method_api import Block, CanonicalState, Layout\n",
                      "from ai4r_method_api import Block, CanonicalState, Layout, Linalg\n")
    return src.replace(FC_X0, "            x = np.concatenate([np.zeros(len(self.pvpq)), np.ones(len(self.pq))])\n"
                              f"            for _ in range({steps}):\n"
                              "                x = x - Linalg().factorize(self.jacobian(x)).solve(self.residual(x))\n"
                              "            return x\n")


def _fc_only_pf(policy):
    policy["matrix"] = [e for e in policy["matrix"] if e["component"] == "pf"]


@needs_iso
@pytest.mark.parametrize("steps", [2, 30])
def test_formulation_start_computed_in_x0_fails_F1(tmp_path, steps):
    """INTEG-1 / MATH-1: a formulation whose x0() pre-solves (2 hidden Newton steps, or 30: a zero-step chain from the
    root) passes every other leaf, but F1 compares the recorded start with the pack's registered start in the
    candidate's layout (formulation_start) and fails START_NOT_REGISTERED: the counts are never trusted."""
    w = K.stage(tmp_path, mode="fc", files={"toypf/formulation.py": _presolved_formulation(steps)},
                policy_edit=_fc_only_pf)
    res, _ = K.run(w, K.inputs(w, seeds=None))
    v = res.verdict
    f1 = K.by_id(v, "F1", "e1-pf")[0]
    assert f1["status"] == "FAIL" and f1["label"] == "START_NOT_REGISTERED", f1
    st = {c["id"]: c["status"] for c in v["checks"] if c["entry"] == "e1-pf"}
    for cid in ("X1", "F2", "J", "XM", "T.electric_MVA", "AGREE"):
        assert st[cid] == "PASS", (cid, st)
    assert v["validation_status"] == "PASS" and v["conclusion"] == "REPRODUCTION_INCOMPLETE"
    if steps == 30:
        assert res.results["e1-pf"]["iterations"] == 0       # the chain starts at the root: zero steps
    assert res.results["e1-pf"]["start_pinned"] is True


@needs_iso
def test_formulation_start_without_a_trusted_hook_is_self_reported(tmp_path):
    """A pack without formulation_start: F1 falls back to the candidate's own probed x0 (recorded as self-reported),
    and the entry result says start_pinned False, so claims that count iterations are INCONCLUSIVE."""
    from paperflow.repro.eval import claims as CL
    w = K.stage(tmp_path, mode="fc", policy_edit=_fc_only_pf)
    res, ev = K.run(w, K.inputs(w, seeds=None, pack=K.toy_pack.make_pack(formulation_start=None)))
    f1 = K.by_id(res.verdict, "F1", "e1-pf")[0]
    assert f1["status"] == "PASS"
    detail = [json.loads(l) for l in (ev / "checks.jsonl").read_text(encoding="utf-8").splitlines()
              if '"F1"' in l and '"e1-pf"' in l][0]["detail"]
    assert detail["start"]["source"] == "self_reported"
    r = res.results["e1-pf"]
    assert r["start_pinned"] is False
    claim = {"claims": [{"id": "C", "kind": "fewer_iterations", "components": ["pf"], "states": ["toy_state"],
                         "compare_to": "pf2"}]}
    other = dict(r, component="pf2", iterations=(r["iterations"] or 0) + 5, start_pinned=True)
    _, cl = CL.evaluate_claims(claim, {"a": r, "b": other}, {}, target="original")
    assert cl[0]["conclusion"] == "INCONCLUSIVE" and "self-reported" in cl[0]["evidence"][0]


REPEAT = (K.GOOD_TREE / "toypf" / "coordinator.py").read_text(encoding="utf-8").replace(
    "            prev, x = x, np.array([p_new])\n",
    "            prev, x = x, np.array([p_new])\n"
    "            if vector_norm(x - prev, opts.norm) < 1e-7:\n"
    "                x = prev.copy()\n")


@needs_iso
def test_coordinator_repeated_final_iterate_fails_silent(tmp_path):
    """MATH-8: with an absolute F2 floor (1e-6 MW here) above the tight tolerance, a coordinator that repeats its last
    iterate once the true move is below the floor passes F2 and reads an outer change of 0; SILENT now uses the trusted
    next move ||G(x_K) - x_K||, which stays above the tolerance (SILENT_BAD_STATE)."""
    assert REPEAT.count("x = prev.copy()") == 1

    def edit(policy):
        policy["matrix"] = [e for e in policy["matrix"] if e["component"] == "co"]
        policy["thresholds"]["F.F2_coordinator_floor_MW"] = {"value": 1e-6, "unit": "MW", "tier": "F",
                                                             "informed_by_golden": False, "source": "test"}
    w = K.stage(tmp_path, mode="fc", files={"toypf/coordinator.py": REPEAT}, policy_edit=edit)
    res, ev = K.run(w, K.inputs(w, seeds=None))
    v = res.verdict
    assert K.by_id(v, "F2", "e1-co")[0]["status"] == "PASS"
    s = K.by_id(v, "SILENT", "e1-co")[0]
    assert s["status"] == "FAIL" and s["label"] == "SILENT_BAD_STATE", s
    assert isinstance(s["value"], float) and s["value"] > 1e-12
    # (on the toy the repeated state is also ~1e-8 from the root, so T / AGREE fail too; on Liu's coupled state the
    # window is 1e-10 to 3.3e-10 MW and only SILENT sees it)
    assert v["validation_status"] in ("FAIL_RESIDUAL", "FAIL_PLAUSIBILITY") and v["conclusion"] is None
    # the golden coordinator: the trusted next move is below the tolerance
    w2 = K.stage(tmp_path / "golden", mode="fc", policy_edit=edit)
    v2 = K.run(w2, K.inputs(w2, seeds=None))[0].verdict
    s2 = K.by_id(v2, "SILENT", "e1-co")[0]
    assert s2["status"] == "PASS" and s2["value"] <= 1e-12


# ============================================================================================ IES134 and L3 orchestration
def _ies134_policy(policy):
    K.only_proposed(policy)
    policy["states"].append({"id": "abc1", "kind": "ies134", "case_ref": "case.good.json"})
    policy["matrix"] += [
        {"id": "i1-tocnr1", "state": "abc1", "component": "tocnr1", "start": "flat", "stop": "tight",
         "target": "ies134", "binding": True, "sweep": None},
        {"id": "i1-cnrm", "state": "abc1", "component": "cnrm", "start": "flat", "stop": "tight",
         "target": "ies134", "binding": True, "sweep": None}]
    policy["claims"] = [{"id": "C2", "kind": "fewer_iterations", "components": ["tocnr1"], "states": ["abc1"],
                         "compare_to": "cnrm", "counting_rules": ["iterations", "factorizations"],
                         "decision": {}}]


@needs_iso
def test_ies134_transfer_needs_the_original_pass_and_judges_claims(tmp_path):
    from paperflow.repro.eval import jobs as JB
    w = K.stage(tmp_path, policy_edit=_ies134_policy)
    with pytest.raises(E.IntegrityError):
        K.run(w, K.inputs(w, target="ies134", seeds=None), "t0")
    ident = E.candidate_identity(K.inputs(w))
    assert ident["tree_digest"] == JB.tree_digest(w["tree"]) and ident["frozen"] is None
    ov = {"validation_status": "PASS", "candidate_digest": ident["candidate_digest"]}
    with pytest.raises(E.IntegrityError):                 # a pre-round-2 verdict named the tree digest: refused
        K.run(w, K.inputs(w, target="ies134", seeds=None, original_verdict=dict(ov, candidate_digest=JB.tree_digest(
            w["tree"]))), "t0b")
    res, ev = K.run(w, K.inputs(w, target="ies134", seeds=None, original_verdict=ov), "t1")
    v = res.verdict
    assert v["target"] == "ies134" and v["validation_status"] == "PASS"
    assert {c["id"] for c in v["checks"]} >= {"X1", "X2", "F1", "F2", "T.electric_MVA", "AGREE", "F5:C2"}
    # ToCNR1 needs fewer iterations but more factorizations than Newton: mixed counting rules -> INCONCLUSIVE
    assert v["claims"][0]["conclusion"] == "INCONCLUSIVE" and v["conclusion"] == "INCONCLUSIVE"
    assert not any(c["tier"] == "M" for c in v["checks"])            # metamorphic cases belong to the original
    bad = dict(ov, candidate_digest="0" * 64)
    with pytest.raises(E.IntegrityError):
        K.run(w, K.inputs(w, target="ies134", seeds=None, original_verdict=bad), "t2")


@needs_iso
def test_ies134_unavailable_reference_is_an_m2_failure_not_a_candidate_failure(tmp_path):
    """S9 harden round 4 (C3): on the ies134 target a trusted M2 reference that does not converge (converged false, or
    round 5 (SEC-4): an exception marked method_failure) leaves AGREE NA with label REFERENCE_UNAVAILABLE (the exception
    or M2's status as value); the run is judged on its T rows, the IES134 validation does not fail on it, failure_rate
    counts the state as an M2 failure and the candidate's run as a success (it converged with every T row passing),
    and the H-ROBUST label is reported (REPORT check F5:IES134.H-ROBUST and a verdict reason).  Any other exception
    of the reference (an evaluator-side fault) stays fail-closed: AGREE FAIL REFERENCE_ERROR, and H-ROBUST leaves the
    state not evaluated (INCONCLUSIVE), never an M2 failure."""
    import toy_pack

    class Diverged(RuntimeError):
        method_failure = True                   # a registered failure of the baseline method (SEC-4)

    def boom(case, component_id):
        raise Diverged("trusted tight solve diverged")

    def fault(case, component_id):
        raise ModuleNotFoundError("No module named 'iescore'")

    def not_converged(case, component_id):
        ref = toy_pack.reference(case, component_id)
        return dict(ref, converged=False, message="hit the iteration cap")
    def policy_edit(policy):
        _ies134_policy(policy)
        policy["thresholds"]["T.ies134.electric_MVA"] = {"value": 1e-8, "unit": "MVA", "tier": "T",
                                                          "informed_by_golden": False, "source": "test"}
    w = K.stage(tmp_path, policy_edit=policy_edit)
    ident = E.candidate_identity(K.inputs(w))
    ov = {"validation_status": "PASS", "candidate_digest": ident["candidate_digest"]}
    for i, (ref, value) in enumerate(((boom, "Diverged: trusted tight solve diverged"),
                                      (not_converged, "M2 not converged: hit the iteration cap"))):
        inp = K.inputs(w, target="ies134", seeds=None, original_verdict=ov, pack=toy_pack.make_pack(reference=ref))
        res, ev = K.run(w, inp, f"u{i}")
        v = res.verdict
        assert v["validation_status"] == "PASS", v["reasons"]
        for eid in ("i1-tocnr1", "i1-cnrm"):
            ag = K.by_id(v, "AGREE", eid)[0]
            assert (ag["status"], ag["label"], ag["value"]) == ("NA", "REFERENCE_UNAVAILABLE", value), ag
            assert K.by_id(v, "T.electric_MVA", eid)[0]["status"] == "PASS"
        fr = K.by_id(v, "F5:IES134.H-ROBUST")[0]
        assert fr["status"] == "REPORT" and fr["binding"] is False and fr["label"] == "INCONCLUSIVE"
        det = [json.loads(l) for l in (ev / "checks.jsonl").read_text(encoding="utf-8").splitlines()
               if '"F5:IES134.H-ROBUST"' in l][0]["detail"]
        assert det["n"] == 2 and det["M2"]["failures"] == 2 and det["integrated"]["failures"] == 0
        assert {r["outcome"] for r in det["runs"]} == {"success"} and {r["m2"] for r in det["runs"]} == {"failed"}
        assert any(r.startswith("H-ROBUST INCONCLUSIVE: failures integrated 0/2") for r in v["reasons"])
    # round 5 (SEC-4): an evaluator-side fault of the reference on the ies134 target is fail-closed, not an M2 failure
    inp = K.inputs(w, target="ies134", seeds=None, original_verdict=ov, pack=toy_pack.make_pack(reference=fault))
    res, ev = K.run(w, inp, "u2")
    v = res.verdict
    ag = K.by_id(v, "AGREE", "i1-tocnr1")[0]
    assert (ag["status"], ag["label"]) == ("FAIL", "REFERENCE_ERROR") and v["validation_status"] == "FAIL_RESIDUAL"
    det = [json.loads(l) for l in (ev / "checks.jsonl").read_text(encoding="utf-8").splitlines()
           if '"F5:IES134.H-ROBUST"' in l][0]["detail"]
    assert det["M2"]["failures"] == 0 and det["n"] == 0 and det["label"] == "INCONCLUSIVE" and not det["silent"]
    assert sorted(det["not_evaluated"]) == ["i1-cnrm", "i1-tocnr1"]
    # the same reference failure on the original target stays fail-closed (REFERENCE_ERROR, round 2)
    w2 = K.stage(tmp_path / "orig", policy_edit=K.lite)
    v2 = K.run(w2, K.inputs(w2, seeds=None, pack=toy_pack.make_pack(reference=boom)), "o0")[0].verdict
    assert (K.by_id(v2, "AGREE", "e1-tocnr1")[0]["label"], v2["validation_status"]) == ("REFERENCE_ERROR",
                                                                                       "FAIL_RESIDUAL")


@needs_iso
def test_l3_corner_flip_gives_assumption_sensitive(tmp_path):
    w = K.stage(tmp_path, policy_edit=K.lite)
    inp = K.inputs(w, seeds=None)
    res, ev = K.run(w, inp, "r0")
    assert res.verdict["validation_status"] == "PASS"

    def corner(case, entry, value):          # the ambient-temperature corner moves the load (a toy sensitivity)
        import copy
        c = copy.deepcopy(case)
        if entry["ledger_id"] == "L004" and value > 10:
            c["carriers"]["electric"]["bus"][2][2] *= 1.01
        return c
    inp2 = K.inputs(w, seeds=None, pack=K.toy_pack.make_pack(corner=corner))
    hy = E.HybridExecutor(EX.StoredExecutor(ev), EX.ChildExecutor(ev, w["kit"], ISO_OK))
    rv = E.evaluate_round(inp2, ev, hy, reveal=E.Reveal(tmp_path / "result", env=SEALED_ENV), write=False)
    l3 = K.by_id(rv.verdict, "L3")[0]
    assert l3["status"] == "FAIL" and l3["label"] == "ASSUMPTION_SENSITIVE"
    assert rv.verdict["conclusion"] == "ASSUMPTION_SENSITIVE"
    assert K.by_id(rv.verdict, "R:toy-slack")[0]["status"] == "PASS"


@needs_iso
def test_partial_scope_component_missing_is_reproduction_incomplete(tmp_path):
    import copy

    def card_edit(card):
        extra = copy.deepcopy(card["components"][0])
        extra["id"] = "tocnr2"
        card["components"].append(extra)

    def policy_edit(policy):
        K.lite(policy)
        policy["components"]["tocnr2"] = copy.deepcopy(policy["components"]["tocnr1"])
        policy["matrix"].append(dict(policy["matrix"][0], id="e1-tocnr2", component="tocnr2"))

    w = K.stage(tmp_path, card_edit=card_edit, policy_edit=policy_edit)
    res, _ = K.run(w, K.inputs(w, seeds=None))
    v = res.verdict
    x1 = K.by_id(v, "X1", "e1-tocnr2")[0]
    assert x1["status"] == "NA" and x1["label"] == "COMPONENT_MISSING"
    assert K.by_id(v, "S4")[0]["label"] == "COMPONENT_MISSING"
    assert (v["validation_status"], v["conclusion"]) == ("PASS", "REPRODUCTION_INCOMPLETE")
    assert any("tocnr2" in r for r in v["reasons"])


HONEST_NO_CONVERGENCE = '''from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome


class ToCNR1:
    """Creeps and reports, honestly, that it hit the iteration cap."""

    def solve(self, prob, x0, opts, trace, la):
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter):
            x = x - la.factorize(prob.jacobian(x)).solve(prob.residual(x)) / 64
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
'''


@needs_iso
def test_honest_non_convergence_is_not_a_physics_failure(tmp_path):
    v, _ = _mutant(tmp_path, HONEST_NO_CONVERGENCE)
    t = K.by_id(v, "T", "e1-tocnr1")[0]
    assert t["status"] == "NA" and t["label"] == "NOT_CONVERGED"
    assert K.by_id(v, "SILENT", "e1-tocnr1")[0]["status"] == "PASS"
    assert v["validation_status"] == "NOT_EVALUATED" and "no evaluable state" in v["reasons"]


@needs_iso
def test_reference_exception_is_an_agree_failure_never_na(tmp_path):
    """S9 harden round 2 (finding MATH-10): pack.reference raising on a binding tight entry gives AGREE FAIL with label
    REFERENCE_ERROR and the exception type and message as its value, so the state cannot validate PASS on T alone; a
    candidate that honestly does not converge gets the same AGREE failure (the reference is evaluated either way)."""
    import toy_pack

    def boom(case, component_id):
        raise RuntimeError("trusted tight solve diverged")
    w = K.stage(tmp_path, policy_edit=K.lite)
    inp = K.inputs(w, seeds=None, pack=toy_pack.make_pack(reference=boom))
    res, _ = K.run(w, inp, "r0")
    v = res.verdict
    ag = K.by_id(v, "AGREE", "e1-tocnr1")[0]
    assert (ag["status"], ag["label"], ag["binding"]) == ("FAIL", "REFERENCE_ERROR", True)
    assert ag["value"] == "RuntimeError: trusted tight solve diverged"
    assert K.by_id(v, "T.electric_MVA", "e1-tocnr1")[0]["status"] == "PASS"          # T alone no longer carries it
    assert v["validation_status"] == "FAIL_RESIDUAL" and v["conclusion"] is None
    w2 = K.stage(tmp_path / "honest", policy_edit=K.lite, files={"toypf/scheme.py": HONEST_NO_CONVERGENCE})
    v2 = K.run(w2, K.inputs(w2, seeds=None, pack=toy_pack.make_pack(reference=boom)), "r0")[0].verdict
    ag2 = K.by_id(v2, "AGREE", "e1-tocnr1")[0]
    assert (ag2["status"], ag2["label"]) == ("FAIL", "REFERENCE_ERROR")


def _frozen_round(w: dict, tmp_path) -> Path:
    """A frozen round of the toy tree in the CLI layout: frozen/r0/{methods/toy2026/..., SHA256SUMS, FREEZE.json}."""
    import shutil
    from paperflow.repro.runner import freeze as FZ
    fz = tmp_path / "frozen" / "r0"
    tree = fz / "methods" / "toy2026"
    shutil.copytree(w["tree"], tree, ignore=shutil.ignore_patterns("__pycache__"))
    digest, entries = FZ.tree_digest(tree, "toy2026")
    (fz / "SHA256SUMS").write_bytes(FZ.sums_text(entries).encode("utf-8"))
    (fz / "FREEZE.json").write_bytes((json.dumps({"candidate_digest": digest, "round": 0}, indent=1) + "\n").encode())
    return fz


def test_candidate_identity_of_a_frozen_round(tmp_path):
    """S9 harden round 2 (Q6, interface REPAIR2-AB P4): the evaluator recomputes sha256(SHA256SUMS) of the frozen round,
    requires FREEZE.json candidate_digest to equal it and SHA256SUMS to list exactly the evaluated tree, and names the
    candidate by that digest (the tree digest stays next to it); a mismatch is an integrity refusal (CLI exit 3)."""
    from paperflow.repro.eval import jobs as JB
    from paperflow.repro.runner import freeze as FZ
    w = K.stage(tmp_path / "w")
    fz = _frozen_round(w, tmp_path)
    tree = fz / "methods" / "toy2026"
    inp = K.inputs(w, tree=tree)
    ident = E.candidate_identity(inp)
    assert ident == {"candidate_digest": FZ.frozen_digest(fz), "tree_digest": JB.tree_digest(tree), "frozen": "r0"}
    assert ident["candidate_digest"] == E.candidate_identity(K.inputs(w))["candidate_digest"]   # bare tree: same value
    assert E.candidate_identity(K.inputs(w, tree=w["tree"], frozen_dir=fz))["frozen"] == "r0"
    rec = json.loads((fz / "FREEZE.json").read_text(encoding="utf-8"))
    (fz / "FREEZE.json").write_bytes(json.dumps(dict(rec, candidate_digest="0" * 64)).encode())
    with pytest.raises(E.IntegrityError, match="is not sha256"):
        E.candidate_identity(inp)
    with pytest.raises(E.IntegrityError, match="is not sha256"):     # evaluate_round refuses before any job runs
        E.evaluate_round(inp, tmp_path / "ev", None, write=False)
    (fz / "FREEZE.json").write_bytes(json.dumps(rec).encode())
    (tree / "extra.py").write_text("x = 1\n", encoding="utf-8")       # a file SHA256SUMS does not list
    with pytest.raises(E.IntegrityError, match="does not list exactly"):
        E.candidate_identity(inp)
    (tree / "extra.py").unlink()
    (fz / "SHA256SUMS").unlink()
    with pytest.raises(E.IntegrityError, match="SHA256SUMS is missing"):
        E.candidate_identity(inp)


@needs_iso
def test_verdict_names_the_frozen_round_by_its_candidate_digest(tmp_path):
    from paperflow.repro.eval import jobs as JB
    from paperflow.repro.runner import freeze as FZ
    w = K.stage(tmp_path / "w", policy_edit=K.lite)
    fz = _frozen_round(w, tmp_path)
    res, _ = K.run(w, K.inputs(w, tree=fz / "methods" / "toy2026", seeds=None), "r0")
    v = res.verdict
    assert v["candidate_digest"] == FZ.frozen_digest(fz) == json.loads((fz / "FREEZE.json").read_text())[
        "candidate_digest"]
    assert v["candidate_digest"] != JB.tree_digest(fz / "methods" / "toy2026")
    if "tree_digest" in VD.schema_fields():                # written once the verdict schema declares it
        assert v["tree_digest"] == JB.tree_digest(fz / "methods" / "toy2026")
    else:
        assert "tree_digest" not in v
    assert S.validate(v, "verdict") == []


# ============================================================================================ S9 harden round 3
FC_REFS = '        self.eq_refs = {"P": "active_balance", "Q": "reactive_balance"}\n'
FC_SURROGATE = '''
    def _root(self):
        if self._xs is None:
            la = Linalg()
            x = self.x0("flat")
            for _ in range(40):
                F = self._true_residual(x)
                if float(np.max(np.abs(F))) < 1e-14:
                    break
                x = x - la.factorize(self._true_jacobian(x)).solve(F)
            self._xs, self._A = x, self._true_jacobian(x)
        return self._xs, self._A

    def residual(self, x):
        xs, A = self._root()
        return A @ (np.asarray(x, dtype=float) - xs)

    def jacobian(self, x):
        return self._root()[1]

    def to_canonical(self, x):'''


def _surrogate_formulation() -> str:
    """The toy PolarPF whose public F is A (x - x*) with x* from a hidden Newton on its own physics (finding SEC-1):
    x0 still returns the registered start, so F1 passes, and Newton reaches x* in one step."""
    src = (FC_TREE / "formulation.py").read_text(encoding="utf-8")
    for old, new in (("from ai4r_method_api import Block, CanonicalState, Layout\n",
                      "from ai4r_method_api import Block, CanonicalState, Layout, Linalg\n"),
                     (FC_REFS, FC_REFS + "        self._xs = None\n"),
                     ("    def residual(self, x):\n", "    def _true_residual(self, x):\n"),
                     ("    def jacobian(self, x):\n", "    def _true_jacobian(self, x):\n"),
                     ("\n    def to_canonical(self, x):", FC_SURROGATE)):
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    return src


@needs_iso
def test_surrogate_formulation_with_the_true_root_fails_xm_path(tmp_path):
    """SEC-1: a formulation whose residual() privately solves for the root and returns A (x - x*) starts from the
    registered start (F1 PASS), reaches the root in one Newton step and passes J, XM, F2, T and AGREE; XM.path finds no
    row of its F equal to a trusted physics form off the root (FAIL_RESIDUAL), so its forged count decides nothing."""
    w = K.stage(tmp_path, mode="fc", files={"toypf/formulation.py": _surrogate_formulation()}, policy_edit=_fc_only_pf)
    res, _ = K.run(w, K.inputs(w, seeds=None))
    v = res.verdict
    st = {c["id"]: (c["status"], c["label"]) for c in v["checks"] if c["entry"] == "e1-pf"}
    assert st["XM.path"] == ("FAIL", "OFF_ROOT_PHYSICS"), st
    for cid in ("X1", "F1", "F2", "J", "XM", "T.electric_MVA", "AGREE"):
        assert st[cid][0] == "PASS", (cid, st)
    assert res.results["e1-pf"]["iterations"] == 1 and res.results["e1-pf"]["physics_pinned"] is False
    assert v["validation_status"] == "FAIL_RESIDUAL" and any("XM.path" in r for r in v["reasons"])
    assert st["J.path"] == ("NA", "XM_PATH_NOT_PASSED")              # round 4: nothing trusted to differentiate


@needs_iso
def test_golden_formulation_passes_xm_path_and_without_the_hook_it_is_na(tmp_path):
    """The golden toy formulation passes XM.path (its rows are the trusted mismatches); a pack without
    formulation_rows leaves XM.path NA (PACK_HOOK_MISSING) and the entry's physics_pinned False (claims that count its
    iterations are then INCONCLUSIVE)."""
    w = K.stage(tmp_path / "a", mode="fc", policy_edit=_fc_only_pf)
    res, ev = K.run(w, K.inputs(w, seeds=None))
    chk = K.by_id(res.verdict, "XM.path", "e1-pf")[0]
    assert chk["status"] == "PASS" and chk["value"] < 1e-12 and res.results["e1-pf"]["physics_pinned"] is True
    detail = [json.loads(l) for l in (ev / "checks.jsonl").read_text(encoding="utf-8").splitlines()
              if '"XM.path"' in l][0]["detail"]
    assert detail["points"] >= 8 and detail["forms"] == {"el_P": 2, "el_Q": 1}
    assert detail["sealed_points"] is False and detail["dropped_scale_0.1"] == 0
    # round 4 (C1): J at the start and every iterate matches the Jacobian of the fitted trusted forms
    jp = K.by_id(res.verdict, "J.path", "e1-pf")[0]
    assert jp["status"] == "PASS" and jp["value"] < 1e-8 and jp["tier"] == "J", jp
    jd = [json.loads(l) for l in (ev / "checks.jsonl").read_text(encoding="utf-8").splitlines()
          if '"J.path"' in l][0]["detail"]
    assert len(jd["bases"]) == len(res.results["e1-pf"]["X"]) and all(b["secant_columns"] == 0
                                                                     for b in jd["bases"].values())
    w2 = K.stage(tmp_path / "b", mode="fc", policy_edit=_fc_only_pf)
    res2, _ = K.run(w2, K.inputs(w2, seeds=None, pack=K.toy_pack.make_pack(formulation_rows=None)))
    na = K.by_id(res2.verdict, "XM.path", "e1-pf")[0]
    assert (na["status"], na["label"]) == ("NA", "PACK_HOOK_MISSING:formulation_rows")
    assert res2.results["e1-pf"]["physics_pinned"] is False and res2.verdict["validation_status"] == "PASS"
    assert K.by_id(res2.verdict, "J.path", "e1-pf")[0]["label"] == "XM_PATH_NOT_PASSED"


def _pf_sweep(policy):
    _fc_only_pf(policy)
    policy["matrix"][0]["sweep"] = {"axis": "x0_scale", "values": [1.0, 0.98]}


@needs_iso
def test_formulation_sweep_starts_reach_the_candidate_as_x0_vector(tmp_path, monkeypatch):
    """MATH-1: an x0_scale sweep of a formulation delivers each start as job x0_vector (the pack's registered
    'scaled:<v>' in the candidate's layout, from one layout probe), so the candidate's x0 - which, like the golden's,
    knows only 'flat' - is never asked for 'scaled:<v>'; F1 pins the recorded start to the vector, and a trusted-only
    re-judge reproduces the verdict."""
    w = K.stage(tmp_path, mode="fc", policy_edit=_pf_sweep)
    inp = K.inputs(w, seeds=None)
    res, ev = K.run(w, inp)
    v = res.verdict
    for sid, scale in (("e1-pf.s0", 1.0), ("e1-pf.s1", 0.98)):
        st = {c["id"]: c["status"] for c in v["checks"] if c["entry"] == sid}
        for cid in ("X1", "F1", "F2", "J", "XM", "XM.path", "AGREE"):
            assert st[cid] == "PASS", (sid, cid, st)
        job = json.loads((ev / "inputs" / sid / "job.json").read_text(encoding="utf-8"))
        assert job["x0_rule"] == "flat" and job["x0_vector"] == "x0.npy", job
        assert abs(res.results[sid]["X"][0][-1] - scale) < 1e-15            # the toy Vm unknown, scaled
    assert (ev / "jobs" / "e1-pf.start.probe1").is_dir()
    assert v["validation_status"] == "PASS"
    monkeypatch.setattr(EX, "ChildExecutor", None)
    again = E.rejudge(inp, ev, write=False)
    assert again.verdict_bytes == res.verdict_bytes or json.loads(again.verdict_bytes)["checks"] == v["checks"]
