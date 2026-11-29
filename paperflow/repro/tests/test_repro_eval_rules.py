"""WP5: no providers (or any model SDK) import anywhere in eval/; thresholds, registered replay rules, the S6 pin and
the evaluator digest.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from paperflow.repro.eval import agree as AG
from paperflow.repro.eval import evaluate as E
from paperflow.repro.eval import jobs as JB
from paperflow.repro.eval import rules as RU

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent / "eval"
FX = HERE / "fixtures"
POLICY = json.loads((FX / "eval" / "toy" / "policy_scheme.json").read_text(encoding="utf-8"))
CARD = json.loads((FX / "schema" / "method_card.good.json").read_text(encoding="utf-8"))
FORBIDDEN_TOP = {"providers", "openai", "anthropic", "httpx", "requests", "urllib3", "aiohttp"}


def _imports(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mod = ("." * n.level) + (n.module or "")
            out.add(mod)
            out |= {f"{mod}.{a.name}" for a in n.names}
    return out


def test_no_providers_import_anywhere_in_eval():
    files = sorted(EVAL.glob("*.py"))
    assert len(files) >= 16
    for f in files:
        for name in _imports(f):
            top = name.lstrip(".").split(".")[0]
            assert top not in FORBIDDEN_TOP, (f.name, name)
            assert "providers" not in name.split("."), (f.name, name)
        text = f.read_text(encoding="utf-8")
        assert "import_module(\"providers" not in text and "get_backend" not in text, f.name


def test_design_file_layout_is_present():
    for m in ("isolate", "jobs", "static", "structure", "execute", "xmodel", "physics", "agree", "trace", "replay",
              "rules", "metamorphic", "ledgercheck", "published", "verdict", "feedback"):
        assert (EVAL / f"{m}.py").is_file(), m


def test_thresholds_policy_first_then_design_defaults():
    assert RU.threshold(POLICY, "F", "F2_rtol") == 1e-9
    assert RU.threshold(POLICY, "T", "electric_MVA") == 1e-8
    assert RU.threshold(POLICY, "J", "J_tol") == 1e-6 and RU.threshold(POLICY, "XM", "XM_tol") == 1e-8
    pol = json.loads(json.dumps(POLICY))
    pol["thresholds"]["T.coupling_MW"] = {"value": 1e-8, "unit": "MW", "tier": "T", "informed_by_golden": True}
    pol["thresholds"]["AGREE.coupling_MW"] = {"value": 2e-8, "unit": "MW", "tier": "AGREE", "informed_by_golden": True}
    assert RU.threshold(pol, "T", "coupling_MW") == 1e-8
    assert AG.tier_a_tolerances(pol)["coupling_MW"] == {"abs": 2e-8}
    with pytest.raises(KeyError):
        RU.threshold(POLICY, "T", "no_such_row")
    rtol, floor = RU.f2_threshold_args(POLICY)
    assert rtol == 1e-9 and rtol * floor == pytest.approx(1e-13)


def test_tier_a_comes_from_the_pinned_s6_policy():
    tol = AG.tier_a_tolerances(POLICY)
    assert tol["el_Vm_pu"] == {"abs": 1e-10} and tol["heat_m_kg_s"] == {"abs": 1e-9, "rel_floor": 1.0}
    assert tol["el_Va_deg"] == {"abs": 1e-8} and tol["gas_p_MPa"] == {"abs": 1e-8}
    assert AG.s6().policy_sha256(AG.S6_DIR / AG.S6_TIER_A_FILE) == AG.S6_TIER_A_SHA256


def test_registered_rule_from_policy_and_card():
    fam, p = RU.registered_rule(POLICY, CARD, "tocnr1")
    assert fam == "two_step" and p["theta"] == pytest.approx(1 / 3) and p["lhs_Y"] == 4.0 and p["halving"] is False
    assert RU.registered_rule(POLICY, CARD, "cnrm") == ("newton", {})
    job = {"solve_opts": {"choices": {"min_alpha": 2 ** -10, "decrease_norm": "inf"}, "constants": {}}}
    pol = json.loads(json.dumps(POLICY))
    pol["components"]["tocnr2"] = dict(pol["components"]["tocnr1"])
    pol["components"]["tocnr2"]["rule_params"] = dict(pol["components"]["tocnr1"]["rule_params"],
                                                      halving={"value": True})
    fam2, p2 = RU.registered_rule(pol, None, "tocnr2", job)
    assert p2["halving"] is True and p2["min_alpha"] == 2 ** -10
    form = RU.registered_rule({"components": {"pf": {"kind": "formulation", "rule_family": "none"}}}, None, "pf",
                              {"solve_with": {"library": "newton", "params": {}}})
    assert form == ("newton", {})
    lm = {"components": {"lm1": {"kind": "iteration_scheme", "rule_family": "lm", "rule_params": {
        k: {"value": v} for k, v in {"lambda0": 1e-3, "rho0": 0.01, "update": "nielsen", "u": 3, "varpi": 2,
                                     "p": 3}.items()}}}}
    fam3, p3 = RU.registered_rule(lm, None, "lm1")
    from paperflow.repro.api import library as L
    assert "nu0" not in p3 and L.lm.check_params(p3)["nu0"] is None      # replay can re-check the parameters


def test_card_policy_cross_check():
    assert RU.card_policy_mismatches(CARD, POLICY) == []
    card = json.loads(json.dumps(CARD))
    card["components"][0]["rule_params"]["theta"]["value"] = "1/2"
    assert any("theta" in m for m in RU.card_policy_mismatches(card, POLICY))


def test_job_documents_validate_and_take_constants_from_the_card():
    from paperflow.repro import schema as S
    case = json.loads((FX / "schema" / "case.good.json").read_text(encoding="utf-8"))
    ledger = json.loads((FX / "schema" / "ledger.good.json").read_text(encoding="utf-8"))
    e = POLICY["matrix"][0]
    job = JB.build_job(policy=POLICY, entry=e, card=CARD, ledger=ledger, manifest={"components": [
        {"id": "tocnr1", "kind": "iteration_scheme", "entry": "toypf.scheme:ToCNR1"}]}, case_doc=case,
        case_ref="case.good.json", spec={"problem": {"family": "toy_pf/1", "options": {}}}, case_sha256="a" * 64)
    assert S.validate(job, "job") == []
    assert job["solve_opts"]["constants"]["theta"] == pytest.approx(1 / 3) and job["solve_opts"]["tol"] == 1e-10
    pj = JB.probe_job(job)
    assert pj["mode"] == "probe" and S.validate(pj, "job") == []
    base = JB.build_job(policy=POLICY, entry=POLICY["matrix"][1], card=CARD, ledger=ledger, manifest=None,
                        case_doc=case, case_ref="case.good.json", spec={"problem": {"family": "toy_pf/1",
                                                                                    "options": {}}})
    assert base["component"]["entry"] == "library:newton"


def test_evaluator_digest_is_stable_and_covers_every_module():
    assert E.evaluator_sha256() == E.evaluator_sha256()
    assert {p.name for p in E.evaluator_files()} >= {"verdict.py", "replay.py", "isolate.py", "feedback.py"}


def test_tree_digest_ignores_bytecode(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    d = JB.tree_digest(tmp_path)
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.cpython-39.pyc").write_bytes(b"\0")
    assert JB.tree_digest(tmp_path) == d
    (tmp_path / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert JB.tree_digest(tmp_path) != d
