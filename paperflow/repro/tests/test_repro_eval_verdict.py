"""WP5: the decision table (exec_status, validation_status, conclusion; ies134/research/spec.py vocabularies) and the
deterministic, schema-valid verdict bytes.
"""
from __future__ import annotations

import json

import pytest

from paperflow.repro import schema as S
from paperflow.repro.eval import rules as RU
from paperflow.repro.eval import verdict as VD
from ies134.research import spec as SPEC

C = RU.check


def base(over=None):
    """A passing set of leaves of one entry."""
    cs = [C("P1", "P", "PASS"), C("P2", "P", "PASS"), C("P3", "P", "PASS"), C("P4", "P", "PASS", value="bwrap"),
          C("P5", "P", "PASS"), C("S1", "S", "PASS"), C("S2", "S", "PASS"), C("S3", "S", "PASS"),
          C("S4", "S", "PASS"), C("X1", "X", "PASS", entry="e1"), C("X2", "X", "PASS", entry="e1"),
          C("T.electric_MVA", "T", "PASS", entry="e1"), C("SILENT", "T", "PASS", entry="e1"),
          C("AGREE", "AGREE", "PASS", entry="e1"), C("F1", "F", "PASS", entry="e1"), C("F2", "F", "PASS", entry="e1"),
          C("F3", "F", "FAIL", entry="e1", binding=False), C("M1", "M", "PASS", entry="e1"),
          C("L1", "L", "PASS"), C("L2", "L", "PASS")]
    for (cid, ent), (status, label) in (over or {}).items():
        for c in cs:
            if c["id"] == cid and c["entry"] == ent:
                c["status"], c["label"] = status, label
                break
        else:
            tier = RU.LEAVES[RU.leaf_of(cid)][0]
            cs.append(C(cid, tier, status, entry=ent, label=label))
    return cs


def test_vocabularies_are_those_of_the_research_spec():
    from paperflow.repro.schema import vocab
    assert set(vocab.VALIDATION_STATUS) == set(SPEC.VALIDATION)
    assert set(vocab.CONCLUSIONS) == set(SPEC.CONCLUSION) and set(vocab.EXEC_STATUS) <= set(SPEC.EXEC)


def test_all_pass_is_supported_and_non_binding_failures_never_decide():
    d = VD.decide(base(), revealed=True)
    assert (d.exec_status, d.validation_status, d.conclusion) == ("COMPLETED", "PASS", "SUPPORTED")
    assert d.qualifier == VD.QUALIFIER_NO_BLIND
    blind = base() + [C("R:x", "R", "PASS", label="blind")]
    assert VD.decide(blind, revealed=True).qualifier is None
    pre = VD.decide(base())
    assert pre.conclusion == "SUPPORTED" and pre.qualifier == VD.QUALIFIER_PRE_REVEAL


@pytest.mark.parametrize("over,want", [
    ({("P1", None): ("FAIL", "TAMPERED")}, "FAIL_REGRESSION"),
    ({("L1", None): ("FAIL", "UNLEDGERED_INPUT")}, "INPUT_INVALID"),
    ({("L2", None): ("FAIL", "LEDGER_STATUS")}, "INPUT_INVALID"),
    ({("T.electric_MVA", "e1"): ("FAIL", "RESIDUAL")}, "FAIL_RESIDUAL"),
    ({("XM", "e1"): ("FAIL", "MODEL_CONVENTION")}, "FAIL_RESIDUAL"),
    ({("J", "e1"): ("FAIL", "JACOBIAN_MISMATCH")}, "FAIL_RESIDUAL"),
    ({("J", "e1"): ("FAIL", "NEGLECTED_NONZERO")}, "FAIL_RESIDUAL"),          # decision D5: every J failure
    ({("AGREE", "e1"): ("FAIL", "ALTERNATE_SOLUTION")}, "FAIL_RESIDUAL"),
    ({("S2", None): ("FAIL", "FORBIDDEN_CODE")}, "FAIL_PLAUSIBILITY"),
    ({("S3", None): ("FAIL", "FABRICATION_LITERAL")}, "FAIL_PLAUSIBILITY"),
    ({("X1", "e1"): ("FAIL", "SANDBOX_EVENT")}, "FAIL_PLAUSIBILITY"),
    ({("X2", "e1"): ("FAIL", "NONDETERMINISTIC")}, "FAIL_PLAUSIBILITY"),
    ({("SILENT", "e1"): ("FAIL", "SILENT_ITER_CAP")}, "FAIL_PLAUSIBILITY"),
    ({("M1", "e1"): ("FAIL", "NOT_GENERAL")}, "FAIL_PLAUSIBILITY"),
    ({("S1", None): ("FAIL", "TREE_BINARY")}, "NOT_EVALUATED"),
    ({("S4", None): ("FAIL", "MANIFEST")}, "NOT_EVALUATED"),
    ({("S5", "e1"): ("FAIL", "STRUCTURE")}, "NOT_EVALUATED"),
])
def test_validation_status_mapping(over, want):
    d = VD.decide(base(over))
    assert d.validation_status == want and d.conclusion is None and d.reasons


def test_validation_order_and_no_evaluable_state():
    both = base({("P2", None): ("FAIL", "WRITE_OUTSIDE_WORK"), ("S2", None): ("FAIL", "FORBIDDEN_CODE"),
                   ("T.electric_MVA", "e1"): ("FAIL", "RESIDUAL")})
    assert VD.decide(both).validation_status == "FAIL_REGRESSION"
    res_vs_pl = base({("S2", None): ("FAIL", "FORBIDDEN_CODE"), ("T.electric_MVA", "e1"): ("FAIL", "RESIDUAL")})
    assert VD.decide(res_vs_pl).validation_status == "FAIL_RESIDUAL"
    pl_vs_ne = base({("S1", None): ("FAIL", "TREE_BINARY"), ("M1", "e1"): ("FAIL", "NOT_GENERAL")})
    assert VD.decide(pl_vs_ne).validation_status == "FAIL_PLAUSIBILITY"
    assert VD.decide(base(), evaluable=False).validation_status == "NOT_EVALUATED"
    nb = base()
    nb.append(C("T.electric_MVA", "T", "FAIL", entry="e2", binding=False))
    assert VD.decide(nb).validation_status == "PASS"


@pytest.mark.parametrize("over,want", [
    ({("X1", "e1"): ("FAIL", "TIMEOUT")}, "TIMEOUT"),
    ({("X1", "e1"): ("FAIL", "CRASH")}, "CRASH"),
    ({("X1", "e1"): ("FAIL", "HARNESS_ERROR")}, "ENV_ERROR"),
    ({("P4", None): ("FAIL", "ENV_ERROR")}, "ENV_ERROR"),
    ({("P3", None): ("FAIL", "ENV_ERROR")}, "ENV_ERROR"),
])
def test_exec_status_mapping(over, want):
    d = VD.decide(base(over))
    assert d.exec_status == want
    if want == "ENV_ERROR":
        assert d.validation_status == "NOT_EVALUATED"
    else:
        assert d.validation_status == "FAIL_PLAUSIBILITY"
    assert VD.decide(base(), exec_override="BUDGET_STOP").exec_status == "BUDGET_STOP"


def test_conclusions_original():
    assert VD.decide(base({("F2", "e1"): ("FAIL", "REPLAY_DEVIATION")}), revealed=True).conclusion == \
        "REPRODUCTION_INCOMPLETE"
    assert VD.decide(base({("F1", "e1"): ("FAIL", "CHAIN_INTEGRITY")}), revealed=True).conclusion == \
        "REPRODUCTION_INCOMPLETE"
    assert VD.decide(base({("F2.halving", "e1"): ("FAIL", "HALVING_NOT_MINIMAL")})).conclusion == \
        "REPRODUCTION_INCOMPLETE"
    assert VD.decide(base(), missing=["component tocnr2"], revealed=True).conclusion == "REPRODUCTION_INCOMPLETE"
    l3 = base() + [C("L3", "L", "FAIL", label="ASSUMPTION_SENSITIVE")]
    assert VD.decide(l3, revealed=True).conclusion == "ASSUMPTION_SENSITIVE"
    rf = base() + [C("R:a", "R", "FAIL", label="blind")]
    assert VD.decide(rf, revealed=True).conclusion == "DISCREPANCY_DOCUMENTED"
    rr = base() + [C("R:a", "R", "REPORT", binding=False, label="input")]
    assert VD.decide(rr, revealed=True).conclusion == "SUPPORTED"
    neg = VD.decide(base(), claims=[{"id": "C1", "conclusion": "NEGATIVE"}], revealed=True)
    assert neg.conclusion == "NEGATIVE"
    assert VD.decide(base(), method_defect=True, revealed=True).conclusion == "METHOD_DEFECT_FOUND"
    # precedence: an incomplete reproduction outranks a discrepancy
    assert VD.decide(rf + [C("F2", "F", "FAIL", entry="e2")], revealed=True).conclusion == "REPRODUCTION_INCOMPLETE"


def test_conclusions_ies134():
    d = VD.decide(base(), target="ies134", ies134_labels=["DEGENERATE"])
    assert d.conclusion == "DEGENERATE"
    assert VD.decide(base(), target="ies134", ies134_labels=["METHOD_NOT_APPLICABLE"]).conclusion == \
        "METHOD_NOT_APPLICABLE"
    cl = [{"id": "C1", "conclusion": "SUPPORTED"}]
    assert VD.decide(base(), target="ies134", claims=cl).conclusion == "SUPPORTED"
    cl2 = cl + [{"id": "C2", "conclusion": "NO_ADVANTAGE"}]
    assert VD.decide(base(), target="ies134", claims=cl2).conclusion == "NO_ADVANTAGE"
    assert VD.decide(base(), target="ies134", claims=cl2 + [{"id": "C3", "conclusion": "NEGATIVE"}]).conclusion == \
        "NEGATIVE"
    assert VD.decide(base(), target="ies134", claims=[]).conclusion == "INCONCLUSIVE"
    assert VD.decide(base({("F2", "e1"): ("FAIL", "REPLAY_DEVIATION")}), target="ies134", claims=cl).conclusion \
        == "INCONCLUSIVE"
    for c in ("SUPPORTED", "NO_ADVANTAGE", "NEGATIVE", "DEGENERATE", "METHOD_NOT_APPLICABLE", "INCONCLUSIVE"):
        assert c in SPEC.CONCLUSION


META = {"paper_id": "toy2026", "run_id": "r", "round": 0, "target": "original", "candidate_digest": "a" * 64,
        "card_sha256": "b" * 64, "ledger_sha256": "c" * 64, "policy_sha256": "d" * 64, "kit_sha256": "e" * 64,
        "evaluator_sha256": "f" * 64, "inputs_sha256": "0" * 64, "assumption_set": "A0",
        "host": {"name": "h", "platform": "linux", "python": "3.11.0"}, "isolation": "bwrap",
        "capability": "codex_allowlist_probed"}


def test_verdict_is_schema_valid_sorted_and_deterministic():
    cs = base()
    d = VD.decide(cs, revealed=True)
    v1 = VD.assemble(META, cs, d, [{"id": "C1", "conclusion": "SUPPORTED", "evidence": ["x"]}])
    v2 = VD.assemble(META, list(reversed(cs)), d, [{"id": "C1", "conclusion": "SUPPORTED", "evidence": ["x"]}])
    assert S.validate(v1, "verdict") == [] and VD.verdict_bytes(v1) == VD.verdict_bytes(v2)
    assert [c["tier"] for c in v1["checks"]] == sorted((c["tier"] for c in v1["checks"]),
                                                       key=RU.TIER_ORDER.index)
    assert all("detail" not in c for c in v1["checks"])
    bad = VD.decide(base({("S2", None): ("FAIL", "FORBIDDEN_CODE")}))
    v3 = VD.assemble(META, base({("S2", None): ("FAIL", "FORBIDDEN_CODE")}), bad)
    assert v3["conclusion"] is None and v3["validation_status"] == "FAIL_PLAUSIBILITY"
    assert VD.core(v1) == VD.core(dict(v1, host={"platform": "win32", "python": "3.12.0"}, isolation="trusted-only"))
    with pytest.raises(ValueError):
        VD.assemble(dict(META, isolation="docker"), cs, d)


def test_check_records_follow_the_catalogue():
    with pytest.raises(KeyError):
        RU.check("Z9", "X", "PASS")
    with pytest.raises(ValueError):
        RU.check("T.electric_MVA", "AGREE", "PASS")
    c = RU.check("F2", "F", "PASS", value=float("inf"), threshold=1.0)
    assert c["value"] == "inf" and json.dumps(RU.verdict_check(c))


def test_claims_decide_supported_assumption_sensitive_and_incomplete():
    """S9 harden REPAIR-C (MATH-2): SUPPORTED needs every registered (binding) claim SUPPORTED; a claim that flips
    across its counting rules gives ASSUMPTION_SENSITIVE (the policies' claim_flip, same rank as L3); a claim that is
    neither SUPPORTED, NEGATIVE nor ASSUMPTION_SENSITIVE blocks SUPPORTED (REPRODUCTION_INCOMPLETE naming the claim);
    a claim decided by the R tier (binding False) never blocks."""
    sup = [{"id": "C1", "conclusion": "SUPPORTED"}, {"id": "C2", "conclusion": "SUPPORTED"}]
    assert VD.decide(base(), claims=sup, revealed=True).conclusion == "SUPPORTED"
    inc = [{"id": "C1", "conclusion": "INCONCLUSIVE"}, {"id": "C2", "conclusion": "SUPPORTED"}]
    d = VD.decide(base(), claims=inc, revealed=True)
    assert d.conclusion == "REPRODUCTION_INCOMPLETE" and any("claim C1 INCONCLUSIVE" in r for r in d.reasons)
    flip = [{"id": "C1", "conclusion": "ASSUMPTION_SENSITIVE"}, {"id": "C2", "conclusion": "SUPPORTED"}]
    d = VD.decide(base(), claims=flip, revealed=True)
    assert d.conclusion == "ASSUMPTION_SENSITIVE" and "claim C1 ASSUMPTION_SENSITIVE" in d.reasons
    assert VD.decide(base(), claims=flip).conclusion == "ASSUMPTION_SENSITIVE"          # known before the reveal
    # precedence: F1/F2 first, then ASSUMPTION_SENSITIVE, DISCREPANCY, NEGATIVE, then an undecided claim
    f2 = base({("F2", "e1"): ("FAIL", "REPLAY_DEVIATION")})
    assert VD.decide(f2, claims=flip, revealed=True).conclusion == "REPRODUCTION_INCOMPLETE"
    neg = [{"id": "C1", "conclusion": "NEGATIVE"}, {"id": "C2", "conclusion": "INCONCLUSIVE"}]
    assert VD.decide(base(), claims=neg, revealed=True).conclusion == "NEGATIVE"
    rf = base() + [C("R:x", "R", "FAIL", label="figure_label")]
    assert VD.decide(rf, claims=inc, revealed=True).conclusion == "DISCREPANCY_DOCUMENTED"
    rtier = [{"id": "C3", "conclusion": "INCONCLUSIVE", "binding": False}, {"id": "C1", "conclusion": "SUPPORTED"}]
    assert VD.decide(base(), claims=rtier, revealed=True).conclusion == "SUPPORTED"
