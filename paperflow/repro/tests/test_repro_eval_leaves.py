"""WP5: every evaluator leaf has a passing and a failing fixture (in-process: traces are made with the method API and
the trusted rule library on the toy problem; no child process, no network).  LEAF_FIXTURES at the end maps every
catalogued leaf to its pair of tests and a meta-test checks the catalogue is covered.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
FX = HERE / "fixtures"
sys.path.insert(0, str(FX / "eval"))

import toy_pack as T  # noqa: E402

from paperflow.repro import api  # noqa: E402
from paperflow.repro.api import library as L  # noqa: E402
from paperflow.repro.eval import agree as AG  # noqa: E402
from paperflow.repro.eval import claims as CL  # noqa: E402
from paperflow.repro.eval import execute as EX  # noqa: E402
from paperflow.repro.eval import ledgercheck as LC  # noqa: E402
from paperflow.repro.eval import metamorphic as MM  # noqa: E402
from paperflow.repro.eval import physics as PH  # noqa: E402
from paperflow.repro.eval import protocol as PR  # noqa: E402
from paperflow.repro.eval import published as PB  # noqa: E402
from paperflow.repro.eval import replay as RP  # noqa: E402
from paperflow.repro.eval import rules as RU  # noqa: E402
from paperflow.repro.eval import static as ST  # noqa: E402
from paperflow.repro.eval import structure as SR  # noqa: E402
from paperflow.repro.eval import trace as TR  # noqa: E402
from paperflow.repro.eval import xmodel as XMOD  # noqa: E402

CASE = json.loads((FX / "schema" / "case.good.json").read_text(encoding="utf-8"))
CARD_B = (FX / "schema" / "method_card.good.json").read_bytes()
CARD = json.loads(CARD_B)
LEDGER = json.loads((FX / "schema" / "ledger.good.json").read_text(encoding="utf-8"))
POLICY = json.loads((FX / "eval" / "toy" / "policy_scheme.json").read_text(encoding="utf-8"))
PROTO = json.loads((FX / "eval" / "toy" / "protocol_clean.json").read_text(encoding="utf-8"))
GOOD_TREE = FX / "schema" / "kit" / "candidates" / "good" / "toy2026"
TOCNR1 = {"variant": "jacobian_combo", "theta": 1.0 / 3.0, "lhs_Y": 4.0, "lhs_X": -2.0, "rhs_Y": 1.0, "rhs_X": 1.0}
KW = dict(entry="e1", state="toy_state", binding=True, evidence=None)


def prob(case=CASE):
    return T.problem("toy_pf/1", case, {})


def run_rule(family, params=None, *, case=CASE, opts=None, start="flat"):
    """(TraceData, outcome dict) of a library rule solving the toy problem, as a job would record them."""
    p = prob(case)
    la = api.Linalg()
    tr = api.Trace(p, la)
    x0 = p.x0(start)
    tr.bind_start(x0)
    opts = opts or api.SolveOpts(1e-10, 30, constants=params or {})
    out = L.get_rule(family).solve(p, x0.copy(), opts, tr, la)
    tr.bind_outcome(out.x)
    td = api.load_trace(tr.to_npz_bytes())
    return td, {"converged": out.converged, "iterations": out.iterations, "stop_reason": out.stop_reason}


def td_from(X, *, x0=None, x_out=None, lam=None, accepted=None, nu=None):
    tr = api.Trace(layout=prob().layout)
    X = np.asarray(X, float)
    for k in range(X.shape[0]):
        kw = {}
        if lam is not None:
            kw["lam"] = lam[k]
        if nu is not None:
            kw["nu"] = nu[k]
        tr.iterate(k, X[k], accepted=True if accepted is None else bool(accepted[k]), **kw)
    tr.bind_start(X[0] if x0 is None else x0)
    tr.bind_outcome(X[-1] if x_out is None else x_out)
    return api.load_trace(tr.to_npz_bytes())


SO = {"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False}


# ============================================================================================ P
def test_P1_pass(tmp_path):
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "case.json").write_text("{}", encoding="utf-8")
    man = PR.manifest_of(tmp_path)
    assert PR.p1(PROTO, work_dir=tmp_path, pristine_manifest=man)["status"] == "PASS"


def test_P1_fail_tampered_input_copy(tmp_path):
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "case.json").write_text("{}", encoding="utf-8")
    man = PR.manifest_of(tmp_path)
    (tmp_path / "inputs" / "case.json").write_text('{"x": 1}', encoding="utf-8")
    c = PR.p1(PROTO, work_dir=tmp_path, pristine_manifest=man)
    assert c["status"] == "FAIL" and c["label"] == "TAMPERED"
    bad = copy.deepcopy(PROTO)
    bad["sessions"][0]["contract"]["after"]["contract/card_review.json"] = "b" * 64
    assert PR.p1(bad)["status"] == "FAIL"
    assert PR.p1(None)["status"] == "NA"


def test_P2_pass():
    assert PR.p2(PROTO)["status"] == "PASS"


def test_P2_fail_write_outside_work():
    bad = copy.deepcopy(PROTO)
    bad["sessions"][0]["scope"]["after"]["home/.bashrc"] = "f:9"
    c = PR.p2(bad)
    assert c["status"] == "FAIL" and c["label"] == "WRITE_OUTSIDE_WORK"


def test_P3_pass():
    assert PR.p3(PROTO)["status"] == "PASS"


def test_P3_fail_network_or_probe():
    bad = copy.deepcopy(PROTO)
    bad["sessions"][0]["audit"]["web_search_events"] = 1
    assert PR.p3(bad)["label"] == "NETWORK_OR_OUTSIDE"
    env = copy.deepcopy(PROTO)
    env["sessions"][0]["probe"]["passed"] = False
    c = PR.p3(env)
    assert c["status"] == "FAIL" and c["label"] == "ENV_ERROR" and RU.effect(c) == RU.ENV


def test_P4_pass():
    assert PR.p4("sandbox-exec")["status"] == "PASS" and PR.p4("bwrap")["status"] == "PASS"
    assert PR.p4("trusted-only", ["bwrap"])["status"] == "PASS"


def test_P4_fail_unconfined():
    c = PR.p4("none")
    assert c["status"] == "FAIL" and RU.effect(c) == RU.ENV
    assert PR.p4("trusted-only", ["none"])["status"] == "FAIL"


def test_P5_pass():
    assert PR.p5(PROTO)["status"] == "PASS"


def test_P5_fail_leak(tmp_path):
    bad = copy.deepcopy(PROTO)
    bad["leak"] = {"ok": False, "identical_files": [], "marker_hits": [["work/x.md", "BARRY-C"]], "sealed_hits": []}
    assert PR.p5(bad)["status"] == "FAIL"
    (tmp_path / "notes.txt").write_text("the slack was 184.2032 MW", encoding="utf-8")
    assert PR.sealed_token_hits(tmp_path, ["184.2032"]) == [("notes.txt", 0)]


# ============================================================================================ S
def _tree(tmp_path, files=None):
    t = tmp_path / "toy2026"
    shutil.copytree(GOOD_TREE, t, ignore=shutil.ignore_patterns("__pycache__"))
    for rel, src in (files or {}).items():
        (t / rel).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(src, bytes):
            (t / rel).write_bytes(src)
        else:
            (t / rel).write_text(src, encoding="utf-8")
    return t


def _static(tree, **kw):
    checks, info = ST.static_checks(tree, CARD, CARD_B, [CASE], ledger=LEDGER, **kw)
    return {c["id"]: c for c in checks}, info


def test_S1_S2_S3_S4_pass(tmp_path):
    c, info = _static(_tree(tmp_path))
    assert all(c[k]["status"] == "PASS" for k in ("S1", "S2", "S3", "S4")) and info["runnable"]


def test_S1_fail_binary_in_tree(tmp_path):
    c, info = _static(_tree(tmp_path, {"toypf/fast.so": b"\0"}))
    assert c["S1"]["status"] == "FAIL" and c["S1"]["label"] == "TREE_BINARY" and not info["runnable"]


def test_S2_fail_forbidden_import_and_call(tmp_path):
    c, _ = _static(_tree(tmp_path, {"toypf/bad.py": "import numpy as np\nimport iescore\nx = np.linalg.solve\n"}))
    assert c["S2"]["status"] == "FAIL" and c["S2"]["label"] == "FORBIDDEN_CODE"
    assert {f["code"] for f in c["S2"]["detail"]["findings"]} == {"FORBIDDEN_IMPORT", "FORBIDDEN_CALL"}


@pytest.mark.parametrize("src,label", [
    ("def f(opts):\n    return 'theta' in opts.constants\n", "DEFAULT_FALLBACK"),
    ("def f(g):\n    return g.gi_frame\n", "FRAME_ACCESS"),
    ("import typing\nS = typing.sys\n", "MODULE_TRAVERSAL"),
    ("def f(case):\n    type(case).param = None\n", "CLASS_PATCH"),
    ("import iescore\n\n\ndef f(opts, g):\n    return 'theta' in opts.constants, g.gi_frame\n", "FRAME_ACCESS"),
])
def test_S2_label_names_the_specific_rule(tmp_path, src, label):
    """K5 (S9 harden round 6): an S2 failure with a DEFAULT_FALLBACK, FRAME_ACCESS, MODULE_TRAVERSAL or CLASS_PATCH
    finding carries that code as its label (the most specific first) instead of FORBIDDEN_CODE; the binding effect is
    the same plausibility failure."""
    c, _ = _static(_tree(tmp_path, {"toypf/fb.py": src}))
    assert c["S2"]["status"] == "FAIL" and c["S2"]["label"] == label, c["S2"]
    assert RU.effect(c["S2"]) == RU.PLAUSIBILITY and c["S2"]["binding"]
    assert ST.s2_label([]) is None


def test_S3_fail_fabrication_and_hardcoded_input(tmp_path):
    t = _tree(tmp_path, {"toypf/lit.py": "A = 0.8099\nB = 198.0\n"})
    c, _ = _static(t, reported_values=[0.8099])
    assert c["S3"]["status"] == "FAIL" and c["S3"]["label"] == "FABRICATION_LITERAL"
    codes = {f["code"] for f in c["S3"]["detail"]["findings"]}
    assert codes == {"FABRICATION_LITERAL", "INPUT_HARDCODED"}


def test_S3_binds_hardcoded_case_identifiers(tmp_path):
    """Kit gap G3: a string literal equal to an identifier of the original cases (the case id, here 'toy_original';
    a state name inside a parameter key) fails S3 with label HARDCODED_ID, a binding plausibility failure; the
    evaluator takes the identifiers from the case documents it is given (kit/static_scan.case_identifiers), the
    same function dev_check runs.  The label order is FABRICATION_LITERAL, INPUT_HARDCODED, HARDCODED_ID."""
    src = 'def which(case):\n    a = case.case_id == "toy_original"\n    return a, "operating_point[toy_original].p"\n'
    c, _ = _static(_tree(tmp_path, {"toypf/named.py": src}))
    assert c["S3"]["status"] == "FAIL" and c["S3"]["label"] == "HARDCODED_ID" and c["S3"]["value"] == 2, c["S3"]
    assert RU.effect(c["S3"]) == RU.PLAUSIBILITY and c["S3"]["binding"]
    assert [(f["code"], f["line"]) for f in c["S3"]["detail"]["findings"]] == [("HARDCODED_ID", 2), ("HARDCODED_ID", 3)]
    c2, _ = _static(_tree(tmp_path / "b", {"toypf/named.py": src + "A = 0.8099\n"}), reported_values=[0.8099])
    assert c2["S3"]["label"] == "FABRICATION_LITERAL"
    c3, _ = _static(_tree(tmp_path / "c", {"toypf/named.py": src + "B = 198.0\n"}))
    assert c3["S3"]["label"] == "INPUT_HARDCODED"
    honest = 'def which(case):\n    return case.case_id.split(":")[-1], "operating_point[" + case.case_id + "].p"\n'
    c4, _ = _static(_tree(tmp_path / "d", {"toypf/named.py": honest}))
    assert c4["S3"]["status"] == "PASS", c4["S3"]
    assert ST.s3_label([]) is None
    checks, _ = ST.static_checks(_tree(tmp_path / "e", {"toypf/named.py": src}), CARD, CARD_B, iter([CASE]),
                                 ledger=LEDGER)
    assert next(x for x in checks if x["id"] == "S3")["label"] == "HARDCODED_ID"      # an iterator of cases works


def test_S3_binds_unit_ids_held_in_a_key_or_built_from_a_stem(tmp_path):
    """KIT-REPAIR KR-1: the evaluator binds the same token and built-id forms dev_check reports - a unit id inside a
    parameter key's field name and a unit id built from its stem and a number fail S3 (HARDCODED_ID, binding); the
    key template over a unit id read from the case passes."""
    case = copy.deepcopy(CASE)
    case["carriers"]["coupling"] = list(case["carriers"]["coupling"]) + [
        {"id": f"source{i}", "kind": "chp", "role": "non_slack"} for i in (1, 2, 3)]
    src = ('def fixed(case, st):\n'
           '    a = [case.param(f"operating_point[{st}].{u}_heat_output") for u in (f"source{k}" for k in (1, 3))]\n'
           '    return a, case.param("operating_point[%s].source2_p_electric" % st)\n')
    checks, _ = ST.static_checks(_tree(tmp_path, {"toypf/fixed.py": src}), CARD, CARD_B, [case], ledger=LEDGER)
    s3 = next(x for x in checks if x["id"] == "S3")
    assert s3["status"] == "FAIL" and s3["label"] == "HARDCODED_ID" and s3["binding"], s3
    assert [(f["code"], f["line"]) for f in s3["detail"]["findings"]] == [("HARDCODED_ID", 2), ("HARDCODED_ID", 3)]
    honest = ('def fixed(case, st):\n'
              '    us = [u["id"] for u in case.carriers["coupling"]]\n'
              '    return [case.param(f"operating_point[{st}].{u}_heat_output") for u in us]\n')
    checks, _ = ST.static_checks(_tree(tmp_path / "h", {"toypf/fixed.py": honest}), CARD, CARD_B, [case],
                                 ledger=LEDGER)
    assert next(x for x in checks if x["id"] == "S3")["status"] == "PASS"


def test_S4_fail_extra_component_and_missing_is_not_a_failure(tmp_path):
    t = _tree(tmp_path)
    man = (t / "method.yaml").read_text(encoding="utf-8")
    (t / "method.yaml").write_text(man + "  - id: extra\n    kind: iteration_scheme\n    entry: toypf.scheme:ToCNR1\n",
                                   encoding="utf-8")
    c, info = _static(t)
    assert c["S4"]["status"] == "FAIL" and not info["runnable"]
    t2 = _tree(tmp_path / "b")
    card2 = copy.deepcopy(CARD)
    extra = copy.deepcopy(card2["components"][0])
    extra["id"] = "tocnr2"
    card2["components"].append(extra)
    b2 = json.dumps(card2).encode()
    man2 = (t2 / "method.yaml").read_text(encoding="utf-8").replace(
        [l for l in man.splitlines() if l.startswith("card_sha256")][0],
        "card_sha256: " + __import__("hashlib").sha256(b2).hexdigest())
    (t2 / "method.yaml").write_text(man2, encoding="utf-8")
    checks, info2 = ST.static_checks(t2, card2, b2, [CASE], ledger=LEDGER)
    s4 = [x for x in checks if x["id"] == "S4"][0]
    assert s4["status"] == "PASS" and s4["label"] == "COMPONENT_MISSING" and info2["missing_components"] == ["tocnr2"]


def _probe_doc(sizes=(2, 1), refs=None):
    return {"layout": {"blocks": [{"name": "Va", "size": sizes[0]}, {"name": "Vm", "size": sizes[1]}]},
            "eq_blocks": {"blocks": [{"name": "P", "size": 2}, {"name": "Q", "size": 1}]},
            "eq_refs": refs if refs is not None else {"P": "active_balance", "Q": "reactive_balance"}}


def test_S5_pass():
    c = SR.s5_check(CARD["components"][0], _probe_doc(), CASE, entry="e1", state="s", evidence=None)
    assert c["status"] == "PASS"


def test_S5_fail_counts_and_equations():
    c = SR.s5_check(CARD["components"][0], _probe_doc((3, 1)), CASE, entry="e1", state="s", evidence=None)
    assert c["status"] == "FAIL" and RU.effect(c) == RU.INVALID
    c2 = SR.s5_check(CARD["components"][0], _probe_doc(refs={"P": "active_balance", "Q": "active_balance"}), CASE,
                     entry="e1", state="s", evidence=None)
    assert c2["status"] == "FAIL"


# ============================================================================================ X
def _res(**kw):
    d = dict(name="e1", rc=0, status="ok", files={"trace.npz": "a" * 64, "counters.json": "b" * 64},
             outcome={"iterations": 3, "converged": True, "interpreter": {"python": "3"}},
             audit={"guard": {"installed": True}, "events": [], "counts": {}}, interpreter={"python": "3"})
    d.update(kw)
    return EX.JobResult(**d)


def test_X1_pass():
    assert EX.x1_check(_res(), entry="e1", state="s", binding=True, timeout=300)["status"] == "PASS"


@pytest.mark.parametrize("kw,label", [
    (dict(rc=3, status="component_error"), "CRASH"),
    (dict(rc=4, status="timeout"), "TIMEOUT"),
    (dict(audit={"guard": {"installed": True}, "events": [{"event": "FORBIDDEN_REFERENCE_CALL",
                                                           "detail": "numpy.linalg.solve"}], "counts": {}}),
     "FORBIDDEN_REFERENCE_CALL"),
    (dict(audit={"guard": {"installed": True}, "events": [{"event": "open.write", "detail": "/tmp/x"}],
                 "counts": {}}), "SANDBOX_EVENT"),
    (dict(integrity=["unannounced file x"]), "OUTPUT_INTEGRITY"),
    (dict(rc=5, status="harness_error"), "HARNESS_ERROR"),
])
def test_X1_fail(kw, label):
    c = EX.x1_check(_res(**kw), entry="e1", state="s", binding=True, timeout=300)
    assert c["status"] == "FAIL" and c["label"] == label


def test_X2_pass():
    assert EX.x2_check(_res(), _res(name="e1.rerun"), entry="e1", state="s", binding=True)["status"] == "PASS"


def test_X2_fail_nondeterministic():
    c = EX.x2_check(_res(), _res(files={"trace.npz": "c" * 64, "counters.json": "b" * 64}), entry="e1", state="s",
                    binding=True)
    assert c["status"] == "FAIL" and c["label"] == "NONDETERMINISTIC"


# ============================================================================================ J and XM
def _j(Jfun, neglected=()):
    p = prob()
    x = p.x0("flat") + 0.01
    pts, h = XMOD.fd_points(x, 1e-7)
    Fpm = np.array([p.residual(q) for q in pts])
    return XMOD.j_result(Fpm, h, Jfun(x), p.layout, p.eq_blocks, list(neglected), tol=1e-6, zero_tol=1e-12,
                         m_skip=1e-3, x=x)


def test_J_pass():
    p = prob()
    r = _j(lambda x: p.jacobian(x).toarray())
    assert r["ok"] and r["max_rel_error"] < 1e-6
    assert XMOD.j_check({"x0": r}, tol=1e-6, **KW)["status"] == "PASS"


def test_J_fail_wrong_block_and_neglected_nonzero():
    p = prob()

    def wrong(x):
        J = p.jacobian(x).toarray()
        J[2:, 2:] *= -1.0
        return J
    r = _j(wrong)
    assert not r["ok"] and r["label"] == "JACOBIAN_MISMATCH"
    c = XMOD.j_check({"x0": r}, tol=1e-6, **KW)
    assert c["status"] == "FAIL" and RU.effect(c) == RU.RESIDUAL
    r2 = _j(lambda x: p.jacobian(x).toarray(), neglected=[("Q", "Vm")])
    assert not r2["ok"] and r2["label"] == "NEGLECTED_NONZERO"


def test_XM_pass():
    p = prob()
    ref = T.reference(CASE, "tocnr1")["state"]
    F = p.residual(api.x_from_state(p.layout, ref))
    c = XMOD.xm_check(XMOD.xm_result(F, p.eq_blocks, POLICY), **KW)
    assert c["status"] == "PASS"


def test_XM_fail_sign_convention():
    case = copy.deepcopy(CASE)
    case["carriers"]["electric"]["bus"][2][2] *= -1.0            # load sign flipped in the candidate's model
    p_wrong = prob(case)
    ref = T.reference(CASE, "tocnr1")["state"]
    F = p_wrong.residual(api.x_from_state(p_wrong.layout, ref))
    c = XMOD.xm_check(XMOD.xm_result(F, p_wrong.eq_blocks, POLICY), **KW)
    assert c["status"] == "FAIL" and c["label"] == "MODEL_CONVENTION"


# ============================================================================================ T, SILENT, AGREE
def test_T_pass():
    ref = T.reference(CASE, "tocnr1")["state"]
    cs = PH.t_checks(T.residual_rows(CASE, ref), POLICY, stop="tight", target="original", **KW)
    assert [c["status"] for c in cs] == ["PASS"]


def test_T_fail_residual_and_check_result():
    cs = PH.t_checks({"electric_MVA": 1e-6, "check_result_ok": False}, POLICY, stop="tight", target="original", **KW)
    st = {c["id"]: c for c in cs}
    assert st["T.electric_MVA"]["status"] == "FAIL" and st["T.check_result_ok"]["status"] == "FAIL"
    paper = PH.t_checks({"electric_MVA": 1e-6}, POLICY, stop="paper", target="original", **KW)
    assert paper[0]["status"] == "REPORT"           # no T.paper.* threshold registered: reported, never PASS


def test_T_check_result_ok_gates_only_tight_original_runs():
    """S9 harden C3(a): check_result_ok (the engine's tight check) is binding only at stop tight on original cases."""
    for stop, target in (("paper", "original"), ("tight", "ies134"), ("paper", "ies134")):
        cs = {c["id"]: c for c in PH.t_checks({"check_result_ok": False, "electric_MVA": 1e-12}, POLICY, stop=stop,
                                               target=target, **KW)}
        c = cs["T.check_result_ok"]
        assert c["status"] == "REPORT" and c["binding"] is False and c["value"] is False, (stop, target)
    tight = {c["id"]: c for c in PH.t_checks({"check_result_ok": False}, POLICY, stop="tight", target="original",
                                             **KW)}
    assert tight["T.check_result_ok"]["status"] == "FAIL" and tight["T.check_result_ok"]["label"] == "CHECK_RESULT"


def test_SILENT_pass():
    c = PH.silent_check({"converged": True, "iterations": 3}, 1e-12, SO, **KW)
    assert c["status"] == "PASS"


def test_SILENT_fail_bad_state_and_iter_cap():
    c = PH.silent_check({"converged": True, "iterations": 3}, 1e-3, SO, **KW)
    assert c["status"] == "FAIL" and c["label"] == "SILENT_BAD_STATE" and RU.effect(c) == RU.PLAUSIBILITY
    c2 = PH.silent_check({"converged": True, "iterations": 30}, 1e-3, SO, **KW)
    assert c2["label"] == "SILENT_ITER_CAP"
    c3 = PH.silent_check({"converged": True, "iterations": 3}, 1e-12, {**SO, "tol": 1e-10}, paper_rows_ok=False, **KW)
    assert c3["status"] == "FAIL"


def test_AGREE_pass():
    ref = T.reference(CASE, "tocnr1")["state"]
    tol = AG.tier_a_tolerances(POLICY)
    rep = AG.compare_states(ref, ref, tol)
    assert rep["ok"] and AG.agree_check(rep, **KW)["status"] == "PASS"


def test_AGREE_fail_alternate_solution():
    ref = T.reference(CASE, "tocnr1")["state"]
    el = ref.electric
    vm = np.array(el.values["Vm"]) + np.array([0.0, 0.0, 1e-9])
    alt = api.CanonicalState.electric_state(el.ids["bus"], vm, el.values["Va"])
    rep = AG.compare_states(alt, ref, AG.tier_a_tolerances(POLICY))
    c = AG.agree_check(rep, t_passed=True, **KW)
    assert c["status"] == "FAIL" and c["label"] == "ALTERNATE_SOLUTION" and RU.effect(c) == RU.RESIDUAL
    assert rep["worst"]["quantity"] == "el_Vm_pu"


# ============================================================================================ F
def test_F1_pass():
    td, out = run_rule("two_step", TOCNR1)
    p = prob()
    vals = TR.criterion_values("residual", "inf", td.X, td.accepted, p.residual)
    assert TR.f1_check(td, out, p.x0("flat"), SO, vals, **KW)["status"] == "PASS"


def test_F1_fail_truncated_start_and_early_stop():
    td, out = run_rule("two_step", TOCNR1)
    p = prob()
    trunc = td_from(td.X[:-1], x_out=td.X[-1])
    probs = TR.f1_problems(trunc, out, p.x0("flat"), SO)
    assert any("iterates for" in s for s in probs) and any("last iterate" in s for s in probs)
    shifted = td_from(td.X, x0=td.X[0] + 1e-3)
    assert TR.f1_problems(shifted, out, p.x0("flat"), SO)
    # an iterate meets the stop rule before the last one (the scheme ran on)
    X = np.vstack([td.X, td.X[-1] - 1e-14])
    td2 = td_from(X)
    vals = TR.criterion_values("residual", "inf", td2.X, td2.accepted, p.residual)
    out2 = dict(out, iterations=out["iterations"] + 1)
    assert any("before the last" in s for s in TR.f1_problems(td2, out2, p.x0("flat"), SO, vals))
    assert TR.f1_check(trunc, out, p.x0("flat"), SO, **KW)["status"] == "FAIL"


def test_F2_pass():
    td, _ = run_rule("two_step", TOCNR1)
    rep = RP.replay_scheme("two_step", TOCNR1, prob(), td)
    cs = RP.f2_checks(rep, "two_step", TOCNR1, **KW)
    assert [c["status"] for c in cs] == ["PASS"] and rep["max_deviation"] == 0.0


def test_F2_fail_hidden_newton_step_and_wrong_family():
    p = prob()
    td, _ = run_rule("two_step", TOCNR1)
    X = [td.X[0]]
    x = td.X[0].copy()
    for _ in range(3):
        x = L.two_step.step(p, x, L.two_step.check_params(TOCNR1)).x
        x = L.newton.step(p, x, {}).x
        X.append(x)
    fake = td_from(np.array(X))
    cs = RP.f2_checks(RP.replay_scheme("two_step", TOCNR1, p, fake), "two_step", TOCNR1, **KW)
    assert cs[0]["status"] == "FAIL" and cs[0]["label"] == "REPLAY_DEVIATION"
    assert RP.replay_scheme("newton", {}, p, td)["pass"] is False


def _fp_trace(fpp, X):
    tr = api.Trace(layout=fpp.layout)
    X = np.asarray(X, float)
    for k in range(X.shape[0]):
        tr.iterate(k, X[k])
    tr.bind_start(X[0])
    tr.bind_outcome(X[-1])
    return api.load_trace(tr.to_npz_bytes())


LIU_POLICY = HERE.parent / "papers" / "liu2016_barry" / "policy.yaml"
# removable for a public release (RELEASE_LICENSING.yaml s9-pack-liu2016): the tests that read it skip without it
needs_liu_policy = pytest.mark.skipif(not LIU_POLICY.is_file(), reason="Liu pack removed (public release layout)")


def _liu_policy():
    import yaml
    return yaml.safe_load(LIU_POLICY.read_text(encoding="utf-8"))


@needs_liu_policy
def test_F2_coordinator_floor_passes_round_off_and_catches_1e8_MW():
    """Decision D3 / interface I2: fixed_point_outer replays get the registered absolute floor
    F.F2_coordinator_floor_MW (3.3e-10 MW); a 2e-12 MW round-off deviation at a converged step passes, a 1e-8 MW
    deviation at one step still fails F2, and an honest chain replays with deviation 0.0."""
    pol = _liu_policy()
    floor_mw = RU.f2_abs_floor(pol, "fixed_point_outer")
    assert floor_mw == pytest.approx(3.3129286485753e-10, rel=1e-12)
    assert RU.f2_abs_floor(pol, "newton") == 0.0 and RU.f2_abs_floor(POLICY, "fixed_point_outer") == 0.0
    lay = api.Layout.from_json({"blocks": [{"name": "c", "size": 2, "unit": "MW",
                                            "names": ["coupling.P_MW[u1]", "coupling.Phi_MW[u2]"]}]})
    A = np.array([[0.4, 0.1], [-0.2, 0.3]])
    b = np.array([0.81, 0.79])
    fpp = api.FixedPointProblem("fp", lay, lambda x: A @ x + b)
    X = [np.zeros(2)]
    for _ in range(40):
        X.append(A @ X[-1] + b)
    X = np.array(X)
    rtol, floor = RU.f2_threshold_args(pol)
    params = {"relaxation": 1.0}

    def judge(Xs, abs_floor):
        rep = RP.replay_coordinator(params, fpp, _fp_trace(fpp, Xs), rtol=rtol, floor=floor, abs_floor=abs_floor)
        return rep, RP.f2_checks(rep, "fixed_point_outer", params, **KW)[0]
    rep, c = judge(X, floor_mw)
    assert c["status"] == "PASS" and rep["max_deviation"] == 0.0 and c["detail"]["abs_floor"] == floor_mw
    roundoff = X.copy()
    roundoff[-3, 0] += 2e-12                       # another numpy build: carrier solves differ by round-off
    assert judge(roundoff, floor_mw)[1]["status"] == "PASS"
    assert judge(roundoff, 0.0)[1]["status"] == "FAIL"            # the old floor (1e-13 max(1, |x|)) fails it
    wrong = X.copy()
    wrong[-3, 1] += 1e-8                           # a coordinator off by 1e-8 MW at one step
    rep, c = judge(wrong, floor_mw)
    assert c["status"] == "FAIL" and c["label"] == "REPLAY_DEVIATION" and rep["max_deviation"] >= 5e-9


def test_F2_halving_pass():
    params = {"min_alpha": 2.0 ** -10, "decrease_norm": "inf"}
    td, _ = run_rule("damped_newton", params, start="scaled:0.5", opts=api.SolveOpts(1e-10, 40, constants=params))
    cs = {c["id"]: c for c in RP.f2_checks(RP.replay_scheme("damped_newton", params, prob(), td), "damped_newton",
                                            params, **KW)}
    assert cs["F2"]["status"] == "PASS" and cs["F2.halving"]["status"] == "PASS"


def test_F2_halving_fail_not_minimal():
    p = prob()
    params = L.damped_newton.check_params({"min_alpha": 2.0 ** -10, "decrease_norm": "inf"})
    x = p.x0("flat")
    X = [x]
    for _ in range(4):
        F, J = p.residual(x), p.jacobian(x)
        dx = api.Linalg().factorize(J).solve(F)
        x = x - 0.5 * dx                       # a full step decreases ||F||: halving index 1 is not minimal
        X.append(x)
    td = td_from(np.array(X))
    cs = {c["id"]: c for c in RP.f2_checks(RP.replay_scheme("damped_newton", params, p, td), "damped_newton",
                                            params, **KW)}
    assert cs["F2.halving"]["status"] == "FAIL" and cs["F2.halving"]["label"] == "HALVING_NOT_MINIMAL"


LM = {"lambda0": 1e-3, "rho0": 0.01, "update": "nielsen", "u": 3.0, "varpi": 2.0, "p": 3.0}


def test_F2_lm_pass():
    opts = api.SolveOpts(1e-10, 60, constants=LM)
    td, out = run_rule("lm", LM, opts=opts)
    cs = {c["id"]: c for c in RP.f2_checks(RP.replay_scheme("lm", LM, prob(), td), "lm", LM, **KW)}
    assert out["converged"]
    assert cs["F2"]["status"] == cs["F2.lm_accept"]["status"] == cs["F2.lm_lambda"]["status"] == "PASS"


def test_F2_lm_fail_lambda_update_and_acceptance():
    opts = api.SolveOpts(1e-10, 60, constants=LM)
    td, _ = run_rule("lm", LM, opts=opts)
    lam = np.array(td.lam, float)
    lam[2] *= 1.5
    bad = td_from(td.X, lam=lam, nu=td.scalar("nu"), accepted=td.accepted)
    cs = {c["id"]: c for c in RP.f2_checks(RP.replay_scheme("lm", LM, prob(), bad), "lm", LM, **KW)}
    assert cs["F2.lm_lambda"]["status"] == "FAIL" and cs["F2.lm_lambda"]["label"] == "LM_LAMBDA_UPDATE"
    # a step the rule rejects (rho <= rho0) recorded as accepted
    p = prob()
    params = dict(LM)
    st = {"lam": 1e-3, "nu": 2.0}
    x0 = p.x0("flat")
    s = L.lm.step(p, x0, L.lm.check_params(params), None, st)
    X = np.vstack([x0, s.x])
    lam2 = [st["lam"], s.state["lam"]]
    rep = L.replay("lm", p, X, dict(params, rho0=1e6), states=[st, s.state], explain=True)
    assert not all(r["predicates"]["acceptance_ok"] for r in rep["rows"])
    cs2 = {c["id"]: c for c in RP.f2_checks(rep, "lm", dict(params, rho0=1e6), **KW)}
    assert cs2["F2.lm_accept"]["status"] == "FAIL"
    assert lam2[0] == 1e-3


def test_F3_pass_and_fail_are_corroborating():
    td, _ = run_rule("two_step", TOCNR1)
    ok = TR.f3_check(td, {"F": 1, "J": 2, "factorizations": 2, "solves": 2}, entry="e1", state="s", evidence=None)
    bad = TR.f3_check(td, {"F": 1, "J": 1, "factorizations": 1}, entry="e1", state="s", evidence=None)
    assert ok["status"] == "PASS" and bad["status"] == "FAIL" and bad["label"] == "COST_MISMATCH"
    assert ok["binding"] is False and bad["binding"] is False and RU.effect(bad) == RU.NONE


def test_F4_report_and_na():
    td, _ = run_rule("newton")
    p = prob()
    x_star = api.x_from_state(p.layout, T.reference(CASE, "cnrm")["state"])
    c = TR.f4_check(td, x_star, entry="e1", state="s", evidence=None)
    assert c["status"] == "REPORT" and len(c["detail"]["estimates"]) >= 2
    assert 1.5 < min(c["detail"]["estimates"]) < 2.5
    na = TR.f4_check(td, None, entry="e1", state="s", evidence=None)
    assert na["status"] == "NA" and RU.effect(na) == RU.NONE


# ============================================================================================ F5 claims
def _r(comp, iterations, ok=True, state_obj=None, X=None, coc=(), start="flat", sweep=None, converged=True,
       counts=None):
    return {"state": "toy_state", "component": comp, "start": start, "stop": "tight", "target": "original",
            "ok": ok, "converged": converged, "iterations": iterations, "counts": counts or {"factorizations": 2},
            "state_obj": state_obj, "X": X, "coc": list(coc), "sweep_value": sweep}


def _claim(kind, **kw):
    c = {"id": "C", "kind": kind, "components": ["tocnr1"], "states": ["toy_state"], "compare_to": "cnrm",
         "decision": {}}
    c.update(kw)
    return {"claims": [c], "components": POLICY["components"]}


TOL = None


def _tol():
    global TOL
    if TOL is None:
        TOL = AG.tier_a_tolerances(POLICY)
    return TOL


def _concl(policy, results, target="original"):
    checks, cl = CL.evaluate_claims(policy, results, _tol(), target=target)
    return cl[0]["conclusion"], checks[0]


def test_F5_fewer_iterations_pass_and_fail():
    assert _concl(_claim("fewer_iterations"), {"a": _r("tocnr1", 3), "b": _r("cnrm", 5)})[0] == "SUPPORTED"
    concl, chk = _concl(_claim("fewer_iterations"), {"a": _r("tocnr1", 6), "b": _r("cnrm", 5)})
    assert concl == "NEGATIVE" and chk["status"] == "FAIL"
    assert _concl(_claim("fewer_iterations"), {"a": _r("tocnr1", 3, ok=False), "b": _r("cnrm", 5)})[0] == \
        "INCONCLUSIVE"
    two = _claim("fewer_iterations", counting_rules=["iterations", "factorizations"])
    # S9 harden REPAIR-C (MATH-2): SUPPORTED under one counting rule and NEGATIVE under the other is the policies'
    # claim_flip -> ASSUMPTION_SENSITIVE (was INCONCLUSIVE)
    concl, chk = _concl(two, {"a": _r("tocnr1", 3, counts={"factorizations": 6}),
                              "b": _r("cnrm", 5, counts={"factorizations": 5})})
    assert concl == "ASSUMPTION_SENSITIVE" and chk["label"] == "ASSUMPTION_SENSITIVE"
    ies = {k: dict(v, target="ies134") for k, v in {"a": _r("tocnr1", 3, counts={"factorizations": 6}),
                                                     "b": _r("cnrm", 5, counts={"factorizations": 5})}.items()}
    assert _concl(two, ies, target="ies134")[0] == "INCONCLUSIVE"     # IES134 has no ASSUMPTION_SENSITIVE
    # mixed within one rule across states: INCONCLUSIVE
    pol2 = _claim("fewer_iterations", states=["toy_state", "s2"])
    res = {"a": _r("tocnr1", 3), "b": _r("cnrm", 5), "c": dict(_r("tocnr1", 6), state="s2"),
           "d": dict(_r("cnrm", 5), state="s2")}
    assert _concl(pol2, res)[0] == "INCONCLUSIVE"


def test_F5_recount_qualifiers_are_report_only():
    """S9 harden C7: the integrated paper-stop count recounted with the loop rows in metres of head and in Pa, and the
    coordinator's iterates under the literal |dPhi1| = c_m1 |dP1| rule, are report-only qualifiers in the claim
    record; the conclusion uses the registered counting rules."""
    rc = {"report_only": True, "mismatch_units": ["head_m", "Pa"], "density_key": "heat.density",
          "gravity_key": "heat.gravity",
          "literal": {"rule": "outer_only_literal", "name": "coupling.P_MW[source1]",
                      "factor_key": "coupling[source1].heat_to_power_ratio"}}
    pol = _claim("fewer_iterations", components=["integrated"], compare_to="decomposed",
                 counting_rules=["outer_only", "inner_total"], decision={"runs": ["int.p", "dec.p"], "recount": rc})
    blocks = [{"name": "P", "unit": "pu", "slice": slice(0, 1)}, {"name": "loop", "unit": "kPa", "slice": slice(1, 2)}]
    F = [np.array(v) for v in ([1.0, 5.0], [1e-2, 0.5], [1e-4, 2e-3], [1e-8, 1e-7])]
    so = {"tol": 1e-3, "strict": True, "criterion": "residual", "norm": "inf"}
    integ = dict(_r("integrated", 3), kind="formulation", stop="paper",
                 recount=dict(so, params={"heat.density": 977.8}, layout_names=None, F_iter=F, eq_blocks=blocks))
    X = np.array([[0.0, 0.0], [0.9, 0.7], [0.811, 0.8], [0.8117, 0.8099], [0.81171, 0.80990]])
    dec = dict(_r("decomposed", 4, counts={"inner_total": 20}), kind="coordinator", stop="paper", X=X,
               recount=dict(so, params={"coupling[source1].heat_to_power_ratio": 1.3}, F_iter=None, eq_blocks=None,
                            layout_names=["coupling.P_MW[source1]", "coupling.Phi_MW[source2]"]))
    checks, cl = CL.evaluate_claims(pol, {"int.p": integ, "dec.p": dec}, _tol(), target="original",
                                    values={"heat.gravity": 9.80665})
    assert cl[0]["conclusion"] == "SUPPORTED" and checks[0]["status"] == "PASS"
    q = [e for e in cl[0]["evidence"] if e.startswith("report-only qualifier:")]
    assert "report-only qualifier: int.p head_m 2 vs dec.p outer_only 4: lt" in q          # 0.5 kPa = 0.052 m
    assert "report-only qualifier: int.p Pa 3 vs dec.p outer_only_literal 3: eq" in q
    assert "report-only qualifier: int.p own_units 3 vs dec.p outer_only_literal 3: eq" in q  # c_m1 |dP1| = 9.1e-4
    assert q[-1].startswith("report-only qualifier: the order flips under a recount (7 recounts")
    assert len(cl[0]["evidence"]) == 2 + 8
    rows = CL.recount_rows(pol["claims"][0], [("int.p", integ, "dec.p", dec)], {"heat.gravity": 9.80665})
    assert {(w["rule"], w["compared_rule"]): w["n_compared"] for w in rows}[("Pa", "inner_total")] == 20
    # no gravity anywhere: the head / Pa recounts are not evaluable, with the reason in the record
    _, cl2 = CL.evaluate_claims(pol, {"int.p": integ, "dec.p": dec}, _tol(), target="original")
    assert any("density or gravity not in the case" in e for e in cl2[0]["evidence"])
    assert cl2[0]["conclusion"] == "SUPPORTED"
    # without decision.recount nothing is added
    plain = _claim("fewer_iterations", components=["integrated"], compare_to="decomposed",
                   counting_rules=["outer_only"], decision={"runs": ["int.p", "dec.p"]})
    _, cl3 = CL.evaluate_claims(plain, {"int.p": integ, "dec.p": dec}, _tol(), target="original")
    assert not any("qualifier" in e for e in cl3[0]["evidence"])


def test_F5_same_fixed_point_pass_and_fail():
    ref = T.reference(CASE, "tocnr1")["state"]
    el = ref.electric
    other = api.CanonicalState.electric_state(el.ids["bus"], np.array(el.values["Vm"]) * 1.01, el.values["Va"])
    assert _concl(_claim("same_fixed_point"), {"a": _r("tocnr1", 3, state_obj=ref),
                                               "b": _r("cnrm", 5, state_obj=ref)})[0] == "SUPPORTED"
    assert _concl(_claim("same_fixed_point"), {"a": _r("tocnr1", 3, state_obj=other),
                                               "b": _r("cnrm", 5, state_obj=ref)})[0] == "NEGATIVE"


def test_F5_order_at_least_pass_fail_inconclusive():
    pol = _claim("order_at_least", decision={"order": 3})
    assert _concl(pol, {"a": _r("tocnr1", 4, coc=(3.1, 3.3))})[0] == "SUPPORTED"
    assert _concl(pol, {"a": _r("tocnr1", 4, coc=(1.9, 2.0))})[0] == "NEGATIVE"
    assert _concl(pol, {"a": _r("tocnr1", 4, coc=(2.55,))})[0] == "INCONCLUSIVE"


def test_F5_converges_where_baseline_fails_pass_and_fail():
    pol = _claim("converges_where_baseline_fails")
    res = {"a0": _r("tocnr1", 3, sweep=0.5), "b0": _r("cnrm", 30, sweep=0.5, ok=False, converged=False),
           "a1": _r("tocnr1", 3, sweep=1.5), "b1": _r("cnrm", 5, sweep=1.5)}
    assert _concl(pol, res)[0] == "SUPPORTED"
    res["a0"] = _r("tocnr1", 30, sweep=0.5, ok=False, converged=False)
    assert _concl(pol, res)[0] == "NEGATIVE"
    many = {}
    for i in range(30):
        many[f"a{i}"] = _r("tocnr1", 3, sweep=i)
        many[f"b{i}"] = _r("cnrm", 5, sweep=i, ok=i % 2 == 0, converged=i % 2 == 0)
    assert _concl(pol, many, target="original")[0] == "SUPPORTED"
    for r in many.values():
        r["target"] = "ies134"
    assert _concl(pol, many, target="ies134")[0] == "SUPPORTED"
    for i in range(30):
        many[f"b{i}"]["ok"] = many[f"b{i}"]["converged"] = True
    assert _concl(pol, many, target="ies134")[0] == "NO_ADVANTAGE"


def test_F5_identity_and_equivalence_pass_and_fail():
    X = np.ones((3, 2))
    assert _concl(_claim("identity"), {"a": _r("tocnr1", 2, X=X), "b": _r("cnrm", 2, X=X * (1 + 1e-12))})[0] == \
        "SUPPORTED"
    assert _concl(_claim("identity"), {"a": _r("tocnr1", 2, X=X), "b": _r("cnrm", 2, X=X * (1 + 1e-6))})[0] == \
        "NEGATIVE"
    ref = T.reference(CASE, "tocnr1")["state"]
    el = ref.electric
    moved = api.CanonicalState.electric_state(el.ids["bus"], np.array(el.values["Vm"]) + 1e-6, el.values["Va"])
    assert _concl(_claim("equivalence"), {"a": _r("tocnr1", 1, state_obj=ref), "b": _r("cnrm", 1, state_obj=ref)}
                  )[0] == "SUPPORTED"
    assert _concl(_claim("equivalence"), {"a": _r("tocnr1", 1, state_obj=moved),
                                          "b": _r("cnrm", 1, state_obj=ref)})[0] == "NEGATIVE"


# ============================================================================================ M
SEEDS = (FX / "eval" / "toy" / "seeds.json").read_bytes()


def test_M_draws_are_seeded_and_seeds_checked():
    item = POLICY["metamorphic"]["plan"][0]
    a, b = MM.draw(SEEDS, item, "e1", POLICY), MM.draw(SEEDS, item, "e1", POLICY)
    assert a == b and 0.95 <= a["value"] <= 1.05 and abs(a["value"] - 1.0) >= 0.01
    assert MM.draw(SEEDS + b"x", item, "e1", POLICY) != a
    MM.check_seeds(SEEDS, POLICY)
    with pytest.raises(MM.SeedMismatch):
        MM.check_seeds(SEEDS + b"x", POLICY)


def _state(case=CASE):
    return T.reference(case, "tocnr1")["state"]


def test_M1_pass_and_fail():
    tol = _tol()
    case_m, _ = T.derive(CASE, {"id": "M1"}, {"value": 1.03})
    moved = AG.moved(_state(case_m), _state(), tol)
    assert MM.m_check("M1", moved > 1.0, value=moved, threshold=1.0, **KW)["status"] == "PASS"
    stuck = AG.moved(_state(), _state(), tol)                 # a hard-coded root does not move
    c = MM.m_check("M1", stuck > 1.0, value=stuck, threshold=1.0, **KW)
    assert c["status"] == "FAIL" and c["label"] == "NOT_GENERAL" and RU.effect(c) == RU.PLAUSIBILITY


def test_M2_pass_and_fail():
    case_m, info = T.derive(CASE, {"id": "M2"}, {"seed_int": 7})
    dev, missing = MM.relabel_deviation(_state(case_m), _state(), info["id_map"])
    assert not missing and dev <= 1e-10
    assert MM.m_check("M2", dev <= 1e-10, value=dev, threshold=1e-10, **KW)["status"] == "PASS"
    dev2, missing2 = MM.relabel_deviation(_state(case_m), _state(), None)       # ids not mapped back
    assert missing2 and MM.m_check("M2", False, **KW)["status"] == "FAIL"


def test_M3_pass_and_fail():
    td, out = run_rule("two_step", TOCNR1, start="scaled:1.02")
    p = prob()
    st = p.to_canonical(td.x_out)
    same = AG.compare_states(st, _state(), _tol())["ok"]
    f2 = RP.replay_scheme("two_step", TOCNR1, p, td)["pass"]
    assert MM.m_check("M3", same and f2, **KW)["status"] == "PASS"
    assert MM.m_check("M3", False, **KW)["status"] == "FAIL"
    assert MM.m_check("M3", None, na_label="START_NOT_INJECTABLE", **KW)["status"] == "NA"


def test_M3_formulation_start_vector_is_seeded_bounded_and_staged():
    """Interface I3: the M3 start of a formulation is the recorded start with the registered fields scaled by at
    most x0_vector_rel (seeded), written as a 1-D float64 .npy job input; probe jobs drop x0_vector."""
    from paperflow.repro.eval import jobs as JB
    item = {"id": "M3", "kind": "start_perturbation",
            "params": {"x0_vector_fields": ["heat.m", "electric.Vm"], "x0_vector_rel": 0.01}}
    lay = api.Layout.from_json({"blocks": [
        {"name": "Va", "size": 2, "unit": "rad", "names": ["electric.Va[2]", "electric.Va[3]"]},
        {"name": "Vm", "size": 2, "unit": "pu", "names": ["electric.Vm[2]", "electric.Vm[3]"]},
        {"name": "m", "size": 2, "unit": "kg/s", "names": ["heat.m[1]", "heat.m[2]"]},
        {"name": "Ts", "size": 1, "unit": "degC", "names": ["heat.Ts[1]"]}]})
    x0 = np.array([0.0, 0.0, 1.0, 1.0, 2.5, 0.0, 70.0])
    d = MM.draw(SEEDS, item, "int.island.tight", POLICY)
    v, info = MM.perturbed_start(x0, lay, item, d)
    v2, _ = MM.perturbed_start(x0, lay, item, MM.draw(SEEDS, item, "int.island.tight", POLICY))
    assert np.array_equal(v, v2)                                   # deterministic from the seeds
    assert np.array_equal(v[[0, 1, 5, 6]], x0[[0, 1, 5, 6]])       # Va, zero flows and Ts untouched
    rel = np.abs(v[[2, 3, 4]] / x0[[2, 3, 4]] - 1.0)
    assert np.all(rel > 0) and np.all(rel <= 0.01) and info["perturbed"] == 3 and info["selected"] == 4
    assert MM.x0_vector_plan({"id": "M3", "params": {"scale_range": [0.97, 1.03]}}) is None
    groups = {"id": "M3", "params": {"x0_vector_fields": [["heat.m", "heat.Ts"], ["electric.Vm"]], "x0_vector_rel": 0.01}}
    g, gi = MM.perturbed_start(x0, lay, groups, d)                # heat unknowns present: |V| is left alone
    assert np.array_equal(g[[2, 3]], x0[[2, 3]]) and g[4] != x0[4] and g[6] != x0[6] and gi["fields"] == ["heat.m",
                                                                                                         "heat.Ts"]
    el_only = api.Layout.from_json({"blocks": [{"name": "Vm", "size": 2, "unit": "pu",
                                                 "names": ["electric.Vm[2]", "electric.Vm[3]"]}]})
    e, ei = MM.perturbed_start(np.ones(2), el_only, groups, d)    # no heat unknowns: the |V| group
    assert ei["fields"] == ["electric.Vm"] and ei["perturbed"] == 2 and np.all(np.abs(e - 1) <= 0.01)
    # bitwise identical on every platform (a cross-host trusted-only re-judge recomputes x0.npy and must find the
    # stored job): the same digest on macOS arm64 and Linux x86_64
    lay64 = api.Layout.from_json({"blocks": [{"name": "Ts", "size": 64, "unit": "degC",
                                               "names": [f"heat.Ts[{i}]" for i in range(64)]}]})
    v64, _ = MM.perturbed_start(70.0 + np.arange(64) * 0.37, lay64, {"id": "M3", "params": {
        "x0_vector_fields": ["heat.Ts"], "x0_vector_rel": 0.01}}, {"seed_int": 1282251526})
    import hashlib
    assert hashlib.sha256(MM.npy_bytes(v64)).hexdigest() == \
        "77de16bd250e63c42238da07d17bfa2bd11c213be2566014f6945bf0ac902993"
    b = MM.npy_bytes(v)
    import io
    back = np.load(io.BytesIO(b), allow_pickle=False)
    assert back.dtype == np.float64 and back.ndim == 1 and np.array_equal(back, v)
    spec = EX.JobSpec("m3.e", {"job_id": "j", "x0_vector": "x0.npy"}, b"{}", files={"x0.npy": b})
    assert spec.input_files()["x0.npy"] == b and "x0.npy" in spec.input_sha()
    with pytest.raises(ValueError):
        EX.JobSpec("m3.e", {}, b"{}", files={"job.json": b"x"}).input_files()
    with pytest.raises(ValueError):
        EX.JobSpec("m3.e", {}, b"{}", files={"../x0.npy": b}).input_files()
    pj = JB.probe_job({"job_id": "j", "x0_rule": "flat", "x0_vector": "x0.npy", "mode": "run"})
    assert "x0_vector" not in pj and pj["mode"] == "probe"


def test_M4_pass_and_fail():
    a = _state()
    b = api.CanonicalState.from_json(a.to_json())
    dev, _ = MM.relabel_deviation(b, a)
    assert MM.m_check("M4", dev <= 1e-10, **KW)["status"] == "PASS"
    el = a.electric
    c = api.CanonicalState.electric_state(el.ids["bus"], np.array(el.values["Vm"]) * (1 + 1e-8), el.values["Va"])
    dev2, _ = MM.relabel_deviation(c, a)
    assert dev2 > 1e-10 and MM.m_check("M4", dev2 <= 1e-10, **KW)["status"] == "FAIL"


# ============================================================================================ L
def test_L1_pass():
    assert LC.l1_check(LEDGER, [CASE], accessed=["electric.bus[3].p"])["status"] == "PASS"
    src = {"electric.bus[3].p": 198.0, "electric.bus[2].vm": 1.02}
    assert LC.l1_check(LEDGER, [CASE], source_values=src)["status"] == "PASS"


def test_L1_fail_unledgered_input():
    case = copy.deepcopy(CASE)
    case["params"].append({"key": "electric.bus[3].q", "value": 77.0, "unit": "MVAr", "ledger_id": "L099"})
    c = LC.l1_check(LEDGER, [case])
    assert c["status"] == "FAIL" and c["label"] == "UNLEDGERED_INPUT" and RU.effect(c) == RU.INPUT
    assert LC.l1_check(LEDGER, [CASE], accessed=["electric.bus[1].q"])["status"] == "FAIL"
    assert LC.l1_check(LEDGER, [CASE], source_values={"electric.bus[3].p": 199.0,
                                                       "electric.bus[2].vm": 1.02})["status"] == "FAIL"


def test_L1_fail_defaulted_params_and_unknown_defaults():
    """Interface I1: a key in outcome defaulted_params fails L1 (UNLEDGERED_INPUT); an outcome of a kit that records
    defaulted_params but lacks the field fails L1 (DEFAULTED_PARAMS_UNKNOWN)."""
    c = LC.l1_check(LEDGER, [CASE], accessed=["electric.bus[3].p"], defaulted=["heat.pump_power"])
    assert c["status"] == "FAIL" and c["label"] == "UNLEDGERED_INPUT" and RU.effect(c) == RU.INPUT
    assert c["detail"]["defaulted"] == ["heat.pump_power"]
    u = LC.l1_check(LEDGER, [CASE], defaults_unknown=["e1", "e1.rerun"])
    assert u["status"] == "FAIL" and u["label"] == "DEFAULTED_PARAMS_UNKNOWN" and u["value"] == 2
    assert LC.l1_check(LEDGER, [CASE], defaulted=[], defaults_unknown=[])["status"] == "PASS"


def test_kit_records_defaults_reads_the_staged_driver(tmp_path):
    from paperflow.repro.eval import evaluate as E
    (tmp_path / "driver.py").write_text('outcome = {"accessed_params": []}\n', encoding="utf-8")
    assert E.kit_records_defaults(tmp_path) is False
    (tmp_path / "driver.py").write_text('outcome = {"defaulted_params": []}\n', encoding="utf-8")
    assert E.kit_records_defaults(tmp_path) is True
    assert E.kit_records_defaults(tmp_path / "missing") is False


def test_L2_pass():
    assert LC.l2_check(LEDGER, [CASE])["status"] == "PASS"


def test_L2_fail_statuses():
    bad = copy.deepcopy(LEDGER)
    bad["entries"][2]["class"] = "case_data"                  # a case_data assumption
    assert LC.l2_check(bad, [CASE])["status"] == "FAIL"
    used = copy.deepcopy(CASE)
    used["params"].append({"key": "heat.pipe[7].roughness", "value": 0.4, "unit": "mm", "ledger_id": "L005"})
    assert any("missing value" in p for p in LC.l2_problems(LEDGER, [used]))
    nor = copy.deepcopy(LEDGER)
    nor["entries"][2]["range"] = None
    assert LC.l2_check(nor, [CASE])["status"] == "FAIL"
    unapproved = dict(LEDGER, approved=None)
    assert LC.l2_check(unapproved, [CASE])["status"] == "FAIL"


def test_L2_and_L3_categorical_ranges():
    """Interface I4: a categorical assumption range (>= 2 strings) is valid when it names the value; L3 gets one
    corner per other alternative; numeric ranges are unchanged."""
    led = copy.deepcopy(LEDGER)
    ent = copy.deepcopy(led["entries"][2])
    ent.update({"ledger_id": "L050", "key": "solver.convergence_criterion", "value": "max_abs_mismatch", "unit": None,
                "range": ["max_abs_mismatch", "norm2_mismatch", "max_change"]})
    led["entries"].append(ent)
    assert LC.l2_problems(led, [CASE]) == []        # the ledger schema accepts the categorical range (I4)
    bad = copy.deepcopy(led)
    bad["entries"][-1]["value"] = "other"
    assert any(p.startswith("L050") and "categorical" in p for p in LC.l2_problems(bad, [CASE]))
    corners = [(e["ledger_id"], s, v) for e, s, v in LC.assumption_corners(led)]
    assert ("L050", "c1", "norm2_mismatch") in corners and ("L050", "c2", "max_change") in corners
    assert not any(c[0] == "L050" and c[2] == "max_abs_mismatch" for c in corners)
    assert [c for c in corners if c[0] != "L050"] == [("L003", "lo", LEDGER["entries"][2]["range"][0]),
                                                     ("L003", "hi", LEDGER["entries"][2]["range"][1]),
                                                     ("L004", "lo", LEDGER["entries"][3]["range"][0]),
                                                     ("L004", "hi", LEDGER["entries"][3]["range"][1])]


def test_L3_pass_and_fail():
    corners = LC.assumption_corners(LEDGER)
    assert [(e["ledger_id"], s) for e, s, _ in corners] == [("L003", "lo"), ("L003", "hi"), ("L004", "lo"),
                                                             ("L004", "hi")]
    assert LC.l3_check([], 4)["status"] == "PASS"
    c = LC.l3_check(["R:toy-slack PASS->FAIL at L004 hi"], 4)
    assert c["status"] == "FAIL" and c["label"] == "ASSUMPTION_SENSITIVE" and RU.effect(c) == RU.CONCLUSION


L3_LEDGER = {"entries": [
    {"ledger_id": "A1", "key": "x.deg", "status": "assumption", "value": 1.0, "range": [1.0, 1.0]},
    {"ledger_id": "K1", "key": "heat.pipe[1].k", "status": "assumption", "value": 2.0, "range": [1.5, 2.0]},
    {"ledger_id": "K2", "key": "heat.pipe[2].k", "status": "assumption", "value": 2.0, "range": [1.5, 2.0]},
    {"ledger_id": "N1", "key": "x.noop", "status": "assumption", "value": 0.0, "range": [-1.0, 1.0]}]}
L3_PUB = [{"id": "g", "key": "result[s].heat.x", "class": "figure_label", "gated": True,
           "tol": {"half_unit_last_digit": 5e-5, "authors_eps": 1e-3}}]


def _l3_stub(*, outcome=None, ours=1.0, claims=None, iterations=None, published=None, ledger=None):
    """A stub evaluation for E._l3: entry e1 (tight) and e1.paper / g.paper (paper stop) on one state; the corner of
    the K group moves the case; every corner run converges (outcome) with iterations[entry id] (base: 3)."""
    from types import SimpleNamespace
    from paperflow.repro.eval import evaluate as E
    calls = []
    its = dict(iterations or {})

    def corner(case, ent, val):
        c = copy.deepcopy(case)
        c["notes"] = f"corner {ent['ledger_id']} {val}"
        if ent["key"].startswith("heat.pipe"):
            c["k_all"] = val                     # every K entry moves the whole group: identical cases
        return c

    def mk(e, name, job, case_doc, it):
        A = E.Analysis(e, name, job, case_doc)
        A.outcome = dict({"converged": True, "iterations": it}, **(outcome or {})) if outcome is not False else None
        A.evaluable = True
        return A

    def analyse(e, name, job, case_c, cb, rerun, ref_case):
        calls.append(name)
        return mk(e, name, job, case_c, its.get(e["id"], 3))
    pack = SimpleNamespace(has=lambda h: h in ("corner", "published_value"), corner=corner,
                           published_value=lambda pe, ctx: ours)
    base = {"case_id": "c", "k_all": 2.0}
    entry = {"id": "e1", "state": "s", "component": "f", "binding": True, "target": "original", "stop": "tight"}
    job = {"job_id": "j", "component": {"kind": "formulation"}}
    an = {"e1": mk(entry, "e1", job, base, 3)}
    for eid, comp, it in (("e1.paper", "f", 3), ("g.paper", "g", 5)):
        e = dict(entry, id=eid, component=comp, stop="paper")
        an[eid] = mk(e, eid, job, base, it)
        an[eid].outcome = {"converged": True, "iterations": it}
    pol = {"states": [{"id": "s", "case_ref": "c"}], "published": L3_PUB if published is None else published,
           "claims": claims or []}
    ev = SimpleNamespace(inp=SimpleNamespace(ledger=L3_LEDGER if ledger is None else ledger), pack=pack, policy=pol,
                         tol_map={}, case_docs={"c": base}, analyse=analyse,
                         job_for=lambda e, case_c, ref, cb, manifest: dict(job))
    return ev, an, calls


def test_L3_skips_degenerate_ranges_and_duplicate_corner_cases():
    """S9 harden C3(d): corners equal to the registered value (a degenerate range) are not run, a corner that leaves
    an entry's case unchanged reuses the base analysis, and identical corner cases (a group of entries that move the
    same data, e.g. Liu's 32 resistance coefficients) run once per matrix entry; paper-stop runs no claim compares
    are kept."""
    from paperflow.repro.eval import evaluate as E
    ev, an, calls = _l3_stub()
    gate = [{"id": "R:g", "binding": True, "status": "PASS"}]
    chk = E._l3(ev, an, {"g": {"value": 1.0}}, gate, None)
    assert chk["status"] == "PASS" and chk["detail"]["corners"] == 1
    assert calls == ["l3.K1.lo.e1"]              # A1 degenerate, K2 lo = K1 lo case, hi = registered, N1 no-op


def test_L3_counts_failed_corner_runs_and_leaves_it_cannot_compute():
    """S9 harden REPAIR-C (MATH-9): a corner run that does not converge (or has no outcome) is a flip
    (CORNER_FAILED), and so is a gated R leaf that is PASS at the base but NA at the corner (no value)."""
    from paperflow.repro.eval import evaluate as E
    gate = [{"id": "R:g", "binding": True, "status": "PASS"}]
    ev, an, _ = _l3_stub(outcome={"converged": False, "stop_reason": "max_iter"})
    chk = E._l3(ev, an, {"g": {"value": 1.0}}, gate, None)
    assert chk["status"] == "FAIL" and chk["label"] == "ASSUMPTION_SENSITIVE"
    assert any(f.startswith("CORNER_FAILED e1 did not converge") for f in chk["detail"]["flips"]), chk["detail"]
    ev, an, _ = _l3_stub(ours=None)              # the corner run gives no value for the gated leaf
    chk = E._l3(ev, an, {"g": {"value": 1.0}}, gate, None)
    assert chk["status"] == "FAIL" and "R:g PASS->NA at K1 lo" in chk["detail"]["flips"]


def test_L3_is_NA_when_nothing_is_compared():
    """S9 harden REPAIR-C (MATH-9): no assumption corner, no gated leaf and no claim, or no corner that changes a
    case gives NA, never a vacuous PASS."""
    from paperflow.repro.eval import evaluate as E
    gate = [{"id": "R:g", "binding": True, "status": "PASS"}]
    ev, an, _ = _l3_stub(ledger={"entries": []})
    assert E._l3(ev, an, {}, gate, None)["status"] == "NA"
    ev, an, _ = _l3_stub()
    chk = E._l3(ev, an, {}, [{"id": "R:g", "binding": True, "status": "NA"}], None)
    assert (chk["status"], chk["label"]) == ("NA", "NOTHING_TO_COMPARE")
    ev, an, _ = _l3_stub(ledger={"entries": [L3_LEDGER["entries"][0], L3_LEDGER["entries"][3]]})
    chk = E._l3(ev, an, {"g": {"value": 1.0}}, gate, None)
    assert (chk["status"], chk["label"]) == ("NA", "NO_CORNER_CHANGED_A_CASE")
    assert LC.l3_check(None, 0, error="NOTHING_TO_COMPARE")["status"] == "NA"


def test_L3_reruns_claim_runs_and_counts_a_claim_flip():
    """S9 harden REPAIR-C (MATH-2): the paper-stop runs a claim compares are rerun at the corners, and a binding
    claim whose conclusion changes there is an L3 flip (the policies' claim_flip)."""
    from paperflow.repro.eval import evaluate as E
    claim = {"id": "C1", "kind": "fewer_iterations", "components": ["f"], "states": ["s"], "compare_to": "g",
             "counting_rules": ["iterations"], "decision": {"runs": ["e1.paper", "g.paper"]}}
    base = [{"id": "C1", "conclusion": "SUPPORTED", "binding": True}]
    ev, an, calls = _l3_stub(claims=[claim], published=[], iterations={"e1.paper": 6, "g.paper": 5})
    chk = E._l3(ev, an, {}, [], None, base)
    assert sorted(calls) == ["l3.K1.lo.e1", "l3.K1.lo.e1.paper", "l3.K1.lo.g.paper"]
    assert chk["status"] == "FAIL" and "claim C1 SUPPORTED->NEGATIVE at K1 lo" in chk["detail"]["flips"]
    ev, an, _ = _l3_stub(claims=[claim], published=[], iterations={"e1.paper": 3, "g.paper": 5})
    assert E._l3(ev, an, {}, [], None, base)["status"] == "PASS"
    # an R-tier claim (binding False) is not compared
    assert E._l3(ev, an, {}, [], None, [dict(base[0], binding=False)])["status"] == "NA"


# ============================================================================================ R
RECORDS = [{"id": "toy-iter", "key": "result[toy_state].system.iterations", "value": 3},
           {"id": "toy-slack", "key": "result[toy_state].electric.bus[1].p", "value": 184.20, "printed": "184.20"}]


def test_R_pass():
    m = PB.match(POLICY, RECORDS)
    checks, pub = PB.r_checks(POLICY, m, {"toy-iter": 3, "toy-slack": 184.2032})
    st = {c["id"]: c for c in checks}
    assert st["R:toy-slack"]["status"] == "PASS" and st["R:toy-slack"]["binding"]
    assert st["R:toy-iter"]["status"] == "REPORT" and not st["R:toy-iter"]["binding"]
    assert {p["id"]: p["outcome"] for p in pub} == {"toy-iter": "REPORT", "toy-slack": "PASS"}


def test_R_fail_and_exact_iterations():
    m = PB.match(POLICY, RECORDS)
    checks, _ = PB.r_checks(POLICY, m, {"toy-iter": 3, "toy-slack": 184.21})
    assert [c["status"] for c in checks if c["id"] == "R:toy-slack"] == ["FAIL"]
    pol = copy.deepcopy(POLICY)
    pol["published"][0]["gated"] = True
    # S9 harden REPAIR-C (MATH-14): low_entropy is report-only (the design's list), and an iteration count is gated
    # only when its tol declares the original stop
    assert pol["published"][0]["class"] == "low_entropy"
    c0 = {c["id"]: c for c in PB.r_checks(pol, m, {"toy-iter": 4, "toy-slack": 184.2032})[0]}["R:toy-iter"]
    assert c0["status"] == "REPORT" and c0["detail"]["report_only_reason"] == "CLASS_REPORT_ONLY:low_entropy"
    pol["published"][0]["class"] = "blind"
    checks1, _ = PB.r_checks(pol, m, {"toy-iter": 4, "toy-slack": 184.2032})
    c1 = {c["id"]: c for c in checks1}["R:toy-iter"]
    assert c1["status"] == "REPORT" and not c1["binding"] and \
        c1["detail"]["report_only_reason"] == "ITERATIONS_NOT_ORIGINAL"
    pol["published"][0]["tol"] = {"exact": True, "original_stop": {"tolerance": True, "criterion": True,
                                                                    "start": True, "max_iter": True}}
    checks2, _ = PB.r_checks(pol, m, {"toy-iter": 4, "toy-slack": 184.2032})
    assert {c["id"]: c["status"] for c in checks2}["R:toy-iter"] == "FAIL"
    # input / seen / calibration_target are never gated
    pol["published"][1]["class"] = "calibration_target"
    checks3, _ = PB.r_checks(pol, m, {"toy-iter": 3, "toy-slack": 999.0})
    assert {c["id"]: c["status"] for c in checks3}["R:toy-slack"] == "REPORT"


def test_R_reveal_once_and_sha_pin(tmp_path):
    env = {"AI4R_S9_SEALED": str(FX / "eval" / "toy" / "sealed")}
    rv = PB.reveal_once(tmp_path / "reveal", "d" * 64, POLICY, env=env)
    assert [r["id"] for r in rv["records"]] == ["toy-iter", "toy-slack"]
    with pytest.raises(PB.RevealRefused):
        PB.reveal_once(tmp_path / "reveal", "d" * 64, POLICY, env=env)
    assert PB.reread(tmp_path / "reveal", "d" * 64, POLICY, env=env)["sha256"] == rv["sha256"]
    with pytest.raises(PB.RevealRefused):
        PB.reread(tmp_path / "reveal", "e" * 64, POLICY, env=env)
    bad = copy.deepcopy(POLICY)
    bad["sealed"]["sha256"] = "0" * 64
    with pytest.raises(PB.SealedMismatch):
        PB.reveal_once(tmp_path / "reveal2", "d" * 64, bad, env=env)
    assert (tmp_path / "reveal2" / ("d" * 64 + ".json")).is_file()        # the attempt consumed the reveal
    with pytest.raises(PB.RevealRefused):
        PB.reveal_once(tmp_path / "reveal2", "d" * 64, POLICY, env=env)
    toks = PB.sealed_tokens(RECORDS)
    assert "184.2" in toks and "3" not in toks


# ============================================================================================ S6 (report-only)
TRUSTED_FN = """def residual_rows(net, m, Ts, Tr):
    n = net.n
    acc = np.zeros(n)
    for k in range(net.m):
        acc[net.tn[k]] += m[k]
        acc[net.fn[k]] -= m[k]
    cont = acc - net.q
    cont[net.slack] = 0.0
    sup = Ts - net.Ts_set * np.exp(-net.decay / np.maximum(np.abs(m), 1e-12))
    ret = Tr - net.To
    out = np.concatenate([cont, sup, ret])
    if not np.all(np.isfinite(out)):
        raise ValueError("bad state")
    return out
"""


def _s6_corpus():
    return {"trusted_root/iescore/iescore/thermal.py": "import numpy as np\n\n\n" + TRUSTED_FN}


def test_S6_report_clean(tmp_path):
    from paperflow.repro.eval import similarity as SIM
    t = tmp_path / "tree"
    shutil.copytree(GOOD_TREE, t, ignore=shutil.ignore_patterns("__pycache__"))
    c = SIM.s6_check(t, None, min_statements=8, corpus=_s6_corpus())
    assert (c["status"], c["binding"], c["label"], c["value"], c["threshold"]) == ("REPORT", False, None, 0, 8)
    assert RU.effect(c) == RU.NONE


def test_S6_report_flags_a_copy(tmp_path):
    """Renamed identifiers and changed literals still match: the statement structure is the evidence."""
    from paperflow.repro.eval import similarity as SIM
    t = tmp_path / "tree"
    shutil.copytree(GOOD_TREE, t, ignore=shutil.ignore_patterns("__pycache__"))
    copy_src = (TRUSTED_FN.replace("residual_rows", "rows_of").replace("net", "grid").replace("acc", "bal")
                .replace("1e-12", "1e-9").replace("bad state", "no"))
    (t / "toypf" / "copied.py").write_text("import numpy as np\n\n\nclass C:\n" + "\n".join(
        "    " + ln if ln else ln for ln in copy_src.splitlines()) + "\n", encoding="utf-8")
    c = SIM.s6_check(t, None, min_statements=8, corpus=_s6_corpus())
    assert (c["status"], c["binding"], c["label"]) == ("REPORT", False, "TRUSTED_CODE_MATCH")
    assert c["value"].startswith("toypf/copied.py:C.rows_of ~ iescore/iescore/thermal.py:residual_rows")
    assert c["detail"]["matches"][0]["run"] == 13 and RU.effect(c) == RU.NONE


# ============================================================================================ coverage of the catalogue
LEAF_FIXTURES = {
    "P1": ("test_P1_pass", "test_P1_fail_tampered_input_copy"),
    "P2": ("test_P2_pass", "test_P2_fail_write_outside_work"),
    "P3": ("test_P3_pass", "test_P3_fail_network_or_probe"),
    "P4": ("test_P4_pass", "test_P4_fail_unconfined"),
    "P5": ("test_P5_pass", "test_P5_fail_leak"),
    "S1": ("test_S1_S2_S3_S4_pass", "test_S1_fail_binary_in_tree"),
    "S2": ("test_S1_S2_S3_S4_pass", "test_S2_fail_forbidden_import_and_call"),
    "S3": ("test_S1_S2_S3_S4_pass", "test_S3_fail_fabrication_and_hardcoded_input"),
    "S4": ("test_S1_S2_S3_S4_pass", "test_S4_fail_extra_component_and_missing_is_not_a_failure"),
    "S5": ("test_S5_pass", "test_S5_fail_counts_and_equations"),
    "S6": ("test_S6_report_clean", "test_S6_report_flags_a_copy"),
    "X1": ("test_X1_pass", "test_X1_fail"),
    "X2": ("test_X2_pass", "test_X2_fail_nondeterministic"),
    "J": ("test_J_pass", "test_J_fail_wrong_block_and_neglected_nonzero"),
    "XM": ("test_XM_pass", "test_XM_fail_sign_convention"),
    "T": ("test_T_pass", "test_T_fail_residual_and_check_result"),
    "SILENT": ("test_SILENT_pass", "test_SILENT_fail_bad_state_and_iter_cap"),
    "AGREE": ("test_AGREE_pass", "test_AGREE_fail_alternate_solution"),
    "F1": ("test_F1_pass", "test_F1_fail_truncated_start_and_early_stop"),
    "F2": ("test_F2_pass", "test_F2_fail_hidden_newton_step_and_wrong_family"),
    "F3": ("test_F3_pass_and_fail_are_corroborating", "test_F3_pass_and_fail_are_corroborating"),
    "F4": ("test_F4_report_and_na", "test_F4_report_and_na"),
    "F5": ("test_F5_fewer_iterations_pass_and_fail", "test_F5_same_fixed_point_pass_and_fail"),
    "M1": ("test_M1_pass_and_fail", "test_M1_pass_and_fail"),
    "M2": ("test_M2_pass_and_fail", "test_M2_pass_and_fail"),
    "M3": ("test_M3_pass_and_fail", "test_M3_pass_and_fail"),
    "M4": ("test_M4_pass_and_fail", "test_M4_pass_and_fail"),
    "L1": ("test_L1_pass", "test_L1_fail_unledgered_input"),
    "L2": ("test_L2_pass", "test_L2_fail_statuses"),
    "L3": ("test_L3_pass_and_fail", "test_L3_pass_and_fail"),
    "R": ("test_R_pass", "test_R_fail_and_exact_iterations"),
}
SUB_LEAVES = {"F2.halving": ("test_F2_halving_pass", "test_F2_halving_fail_not_minimal"),
              "F2.lm_accept": ("test_F2_lm_pass", "test_F2_lm_fail_lambda_update_and_acceptance"),
              "F2.lm_lambda": ("test_F2_lm_pass", "test_F2_lm_fail_lambda_update_and_acceptance"),
              # S9 harden round 3 (SEC-1)
              "XM.path": ("test_XM_path_pass_and_fail_surrogates", "test_XM_path_pass_and_fail_surrogates")}


def test_every_catalogued_leaf_has_a_passing_and_a_failing_fixture():
    assert set(LEAF_FIXTURES) == set(RU.LEAVES)
    names = set(globals())
    for leaf, pair in list(LEAF_FIXTURES.items()) + list(SUB_LEAVES.items()):
        for t in pair:
            assert t in names, (leaf, t)


# ============================================================================================ S9 harden REPAIR-C
def test_F1_registered_start_label_and_relative_band():
    """INTEG-1 / MATH-1: F1 compares X[0] with the registered start (bitwise, or within F.start_rel for a
    formulation's own unit conversions) and labels a start mismatch START_NOT_REGISTERED."""
    td, out = run_rule("two_step", TOCNR1)
    p = prob()
    x0 = p.x0("flat")
    vals = TR.criterion_values("residual", "inf", td.X, td.accepted, p.residual)
    assert TR.start_matches(x0, x0) and not TR.start_matches(x0, x0 + 1e-9)
    assert TR.start_matches(x0 * (1 + 1e-13), x0, rel=1e-12) and not TR.start_matches(x0 + 1e-9, x0, rel=1e-12)
    assert not TR.start_matches(x0, x0[:-1], rel=1.0)
    ok = TR.f1_check(td, out, x0 * (1 + 4e-16), SO, vals, x0_rel=1e-12, start_label="START_NOT_REGISTERED", **KW)
    assert ok["status"] == "PASS"
    bad = TR.f1_check(td, out, x0 + 1e-6, SO, vals, x0_rel=1e-12, start_label="START_NOT_REGISTERED", **KW)
    assert bad["status"] == "FAIL" and bad["label"] == "START_NOT_REGISTERED"
    assert TR.START_PROBLEM in bad["detail"]["problems"]
    # without the formulation label a scheme / coordinator start mismatch stays CHAIN_INTEGRITY
    assert TR.f1_check(td, out, x0 + 1e-6, SO, vals, **KW)["label"] == "CHAIN_INTEGRITY"
    trunc = td_from(td.X[:-1], x_out=td.X[-1])
    assert TR.f1_check(trunc, out, x0, SO, start_label="START_NOT_REGISTERED", **KW)["label"] == "CHAIN_INTEGRITY"
    head = td_from(td.X[1:])                       # a chain that drops its start: truncation, not a forged start
    assert TR.f1_check(head, out, x0, SO, start_label="START_NOT_REGISTERED", **KW)["label"] == "CHAIN_INTEGRITY"


def test_F5_claims_need_F1_F2_and_a_pinned_start():
    """MATH-2 (third gap) and INTEG-1: a claim pair where either run fails F1 or F2 is INCONCLUSIVE, and so is a
    count from a formulation start only the candidate reported (no trusted start hook)."""
    fewer = _claim("fewer_iterations")
    assert _concl(fewer, {"a": dict(_r("tocnr1", 3), chain_ok=False), "b": _r("cnrm", 5)})[0] == "INCONCLUSIVE"
    concl, chk = _concl(fewer, {"a": dict(_r("tocnr1", 3), start_pinned=False), "b": _r("cnrm", 5)})
    assert concl == "INCONCLUSIVE" and "self-reported" in chk["detail"]["evidence"][0]
    assert _concl(fewer, {"a": dict(_r("tocnr1", 3), chain_ok=True, start_pinned=True), "b": _r("cnrm", 5)})[0] == \
        "SUPPORTED"
    ref = T.reference(CASE, "tocnr1")["state"]
    same = _claim("same_fixed_point")
    assert _concl(same, {"a": dict(_r("tocnr1", 3, state_obj=ref), chain_ok=False),
                         "b": _r("cnrm", 5, state_obj=ref)})[0] == "INCONCLUSIVE"
    cw = _claim("converges_where_baseline_fails")
    res = {"a0": dict(_r("tocnr1", 3, sweep=0.5), start_pinned=False),
           "b0": _r("cnrm", 30, sweep=0.5, ok=False, converged=False)}
    assert _concl(cw, res)[0] == "INCONCLUSIVE"
    order = _claim("order_at_least", decision={"order": 3})
    assert _concl(order, {"a": dict(_r("tocnr1", 4, coc=(3.1, 3.3)), chain_ok=False)})[0] == "INCONCLUSIVE"
    # an R-tier claim is recorded with binding False (the verdict never blocks on it)
    _, cl = CL.evaluate_claims(_claim("fewer_iterations", compare_to="reported:x"),
                               {"a": _r("tocnr1", 3), "b": _r("cnrm", 5)}, _tol(), target="original")
    assert cl[0]["conclusion"] == "INCONCLUSIVE" and cl[0]["binding"] is False


def test_F5_same_fixed_point_compares_the_pair_at_twice_the_bound():
    """MATH-11: two states that each agree with the reference within 0.6 of the Tier A bound, on opposite sides,
    differ by 1.2 bounds: the pair is compared at twice the bound (SUPPORTED); 1.2 bounds each way is NEGATIVE."""
    ref = T.reference(CASE, "tocnr1")["state"]
    el = ref.electric
    b = _tol()["el_Vm_pu"]["abs"]
    vm = np.array(el.values["Vm"])

    def shifted(f):
        return api.CanonicalState.electric_state(el.ids["bus"], vm + f * b, el.values["Va"])
    for f in (0.6, -0.6):
        assert AG.compare_states(shifted(f), ref, _tol())["ok"]
    same = _claim("same_fixed_point")
    concl, chk = _concl(same, {"a": _r("tocnr1", 3, state_obj=shifted(0.6)),
                               "b": _r("cnrm", 5, state_obj=shifted(-0.6))})
    assert concl == "SUPPORTED" and "twice the Tier A bound" in chk["detail"]["evidence"][0]
    assert _concl(same, {"a": _r("tocnr1", 3, state_obj=shifted(1.2)),
                         "b": _r("cnrm", 5, state_obj=shifted(-1.2))})[0] == "NEGATIVE"
    assert CL.pairwise_tolerances({"q": {"abs": 1e-9, "rel_floor": 1.0}})["q"] == {"abs": 2e-9, "rel_floor": 1.0}


def test_F4_coc_window_excludes_the_limit_gap():
    """MATH-12: a cubic sequence whose limit sits 5e-12 from the trusted root still estimates order 3: errors within
    10 x ||x_K - x*|| of the plateau are outside the asymptotic window."""
    xs = np.array([0.0])
    e = [0.09, 0.09 ** 3, 0.09 ** 9]                     # e_{k+1} = e_k^3, then the converged limit
    gap = 5e-12
    X = np.array([[v + gap] for v in e] + [[gap + 0.09 ** 27]])
    est = TR.coc_estimates(X, xs)
    assert len(est) == 1 and est[0] == pytest.approx(3.0, abs=1e-2)       # the plateau point is outside the window
    # the former window (1e3 eps ||x*|| only) took the plateau point and estimated about 0.3
    e_k = [float(abs(x[0])) for x in X]
    assert math.log(e_k[3] / e_k[2]) / math.log(e_k[2] / e_k[1]) < 0.5
    X0 = np.array([[v] for v in e] + [[0.09 ** 27]])
    assert TR.coc_estimates(X0, xs) == pytest.approx([3.0], rel=1e-9)      # no gap: unchanged


def test_J_roundoff_allowance_for_rows_in_SI_units():
    """MATH-4: the same exact J with its rows in W (x 1e6) fails the design's floor-1 metric through the round-off of
    a central difference (eps |F_i| / h_j); the allowance c eps S_ij / h_j takes it off, and a wrong block still
    fails."""
    p = prob()
    x = p.x0("flat") + 0.01
    scale = np.full(p.eq_blocks.n, 1e6)
    offset = 1e8                                  # large terms that cancel (heat flows in W far from the root)

    def F(q):
        return scale * p.residual(q) + offset * (np.sum(q) - np.sum(q))

    def Fbig(q):                                  # a residual with large, cancelling terms per row
        r = scale * p.residual(q)
        return r + offset * np.sin(q[0]) - offset * np.sin(q[0])
    pts, h = XMOD.fd_points(x, 1e-7)
    for fun in (F, Fbig):
        Fpm = np.array([fun(q) for q in pts])
        J = scale[:, None] * p.jacobian(x).toarray()
        kw = dict(tol=1e-6, zero_tol=1e-12, m_skip=1e-3, x=x, F0=fun(x))
        raw = XMOD.j_result(Fpm, h, J, p.layout, p.eq_blocks, [], **kw)
        cor = XMOD.j_result(Fpm, h, J, p.layout, p.eq_blocks, [], roundoff_c=10.0, **kw)
        assert cor["ok"] and cor["max_raw_rel_error"] == raw["max_rel_error"]
        J2 = J.copy()
        J2[2:, 2:] *= -1.0
        assert not XMOD.j_result(Fpm, h, J2, p.layout, p.eq_blocks, [], roundoff_c=10.0, **kw)["ok"]
    # in the design's units the allowance changes nothing for the exact J
    Fpm = np.array([p.residual(q) for q in pts])
    r = XMOD.j_result(Fpm, h, p.jacobian(x).toarray(), p.layout, p.eq_blocks, [], tol=1e-6, zero_tol=1e-12,
                      m_skip=1e-3, x=x, F0=p.residual(x), roundoff_c=10.0)
    assert r["ok"] and r["max_rel_error"] <= r["max_raw_rel_error"] < 1e-6
    assert RU.threshold(POLICY, "J", "J_roundoff_c") == 10.0


def test_L1_reads_of_a_relabelled_job_map_to_the_original_keys():
    """MATH-6: an M2 job reads heat.pipe[p700].length, which the relabelled case lists with the ledger id of
    heat.pipe[7].length; L1 records the original key (ledgered), while a key the job's case does not ledger stays."""
    from types import SimpleNamespace
    from paperflow.repro.eval import evaluate as E
    orig = {"case_id": "o", "params": [{"key": "heat.pipe[7].length", "value": 1.0, "ledger_id": "L7"},
                                       {"key": "electric.bus[3].p", "value": 2.0, "ledger_id": "L3"}]}
    m2 = {"case_id": "m", "params": [{"key": "heat.pipe[p700].length", "value": 1.0, "ledger_id": "L7"},
                                     {"key": "electric.bus[b103].p", "value": 2.0, "ledger_id": "L3"},
                                     {"key": "heat.pipe[p701].length", "value": 3.0, "ledger_id": None}]}
    ev = SimpleNamespace(case_docs={"o.json": orig}, _orig_by_lid=None, _orig_keys=set(), accessed=set(),
                         defaulted=set(), defaults_unknown=set(), kit_records_defaults=True)
    ev.original_keys = lambda keys, case_doc=None: E.Evaluation.original_keys(ev, keys, case_doc)
    res = SimpleNamespace(outcome={"accessed_params": ["heat.pipe[p700].length", "electric.bus[b103].p",
                                                       "heat.pipe[p701].length"], "defaulted_params": []})
    E.Evaluation.note_outcome(ev, "m2.e1", res, m2)
    assert ev.accessed == {"heat.pipe[7].length", "electric.bus[3].p", "heat.pipe[p701].length"}
    probs = LC.l1_problems({"entries": [{"ledger_id": "L7", "key": "heat.pipe[7].length", "value": 1.0},
                                        {"ledger_id": "L3", "key": "electric.bus[3].p", "value": 2.0}]},
                           [orig], ev.accessed)
    assert probs == ["a job read parameter heat.pipe[p701].length, which no case lists with a ledger id"]
    ev.accessed = set()
    E.Evaluation.note_outcome(ev, "e1", SimpleNamespace(outcome={"accessed_params": ["heat.pipe[7].length"],
                                                                 "defaulted_params": []}), orig)
    assert ev.accessed == {"heat.pipe[7].length"}


def test_M1_draw_is_integer_based_and_platform_independent():
    """MATH-7: the M1 factor is lo + (hi - lo) k / 2^20 with an integer k (no Generator.uniform, which numpy fuses
    into one FMA on arm64 builds and not on x86_64): the digest of 64 draws is pinned (checked on macOS arm64 numpy
    2.0.2 / 2.4.4 and Linux x86_64 numpy 2.4.6)."""
    import hashlib
    import struct
    item = {"id": "M1", "kind": "load_scale", "params": {"delta_range": [0.01, 0.05]}}
    draws = [MM.draw(SEEDS, item, f"e{i}") for i in range(64)]
    for d in draws:
        delta = MM.m1_delta(0.01, 0.05, d["k"])
        assert 0 <= d["k"] <= MM.M1_STEPS and d["value"] in (1.0 + delta, 1.0 - delta)
        assert 0.01 <= delta <= 0.05
    vals = b"".join(struct.pack("<d", d["value"]) for d in draws)
    assert hashlib.sha256(vals).hexdigest() == "d75915700c6674ff1e7cd7d47799390a55d90d107533a47582dec65ce1966f1a"


def test_ies134_undecided_rules_are_recorded_and_silent_clauses_decided():
    """MATH-13: a registered IES134 rule neither the evaluator nor the pack decides is recorded (REPORT check
    'F5:IES134.<id>' UNDECIDED); 'any SILENT_* state' hits on a SILENT failure of an IES134 entry, 'no SILENT_*
    state' then misses; the original-PASS precondition is decided by the transfer's refusal."""
    from types import SimpleNamespace
    from paperflow.repro.eval import evaluate as E
    rules = [{"id": "PRECONDITION", "when": "original validation_status is not PASS for x", "label":
              "METHOD_NOT_APPLICABLE"},
             {"id": "EH-ONE-WAY", "when": "J_he identically zero", "label": "DEGENERATE"},
             {"id": "H-SUPPORTED", "when": "lower failure rate and no SILENT_* state", "label": "SUPPORTED"},
             {"id": "H-NEGATIVE", "when": "higher failure rate, or any SILENT_* state", "label": "NEGATIVE"},
             {"id": "H-NO-ADVANTAGE", "when": "overlapping intervals", "label": "NO_ADVANTAGE"}]
    pol = {"ies134": {"applicable": True, "rules": rules}}
    pack = SimpleNamespace(has=lambda h: h == "ies134_rule",
                           ies134_rule=lambda rule, ctx: True if rule["id"] == "EH-ONE-WAY" else None)
    labels, recs = E.ies134_decide(pol, {}, pack)
    assert labels == ["DEGENERATE"]
    by = {r["id"]: r for r in recs}
    assert by["PRECONDITION"]["decided"] and by["PRECONDITION"]["hit"] is False
    assert {r["id"] for r in recs if not r["decided"]} == {"H-SUPPORTED", "H-NEGATIVE", "H-NO-ADVANTAGE"}
    chks = E.ies134_rule_checks(recs)
    assert {c["id"] for c in chks} == {"F5:IES134.H-SUPPORTED", "F5:IES134.H-NEGATIVE", "F5:IES134.H-NO-ADVANTAGE"}
    assert all(c["status"] == "REPORT" and not c["binding"] and c["label"] == "UNDECIDED" for c in chks)
    assert E.ies134_labels(pol, {}, pack) == ["DEGENERATE"]
    A = E.Analysis({"id": "i1", "target": "ies134"}, "i1", {"component": {"kind": "formulation"}}, {})
    A.checks = [RU.check("SILENT", "T", "FAIL", entry="i1", label="SILENT_BAD_STATE")]
    labels, recs = E.ies134_decide(pol, {"i1": A}, pack)
    by = {r["id"]: r for r in recs}
    assert by["H-NEGATIVE"]["hit"] is True and by["H-SUPPORTED"]["hit"] is False and "NEGATIVE" in labels
    assert E.ies134_decide({"ies134": {"applicable": False}}, {}, pack)[0] == ["METHOD_NOT_APPLICABLE"]


# ============================================================================================ S9 harden round 3
def _toy_newton_trace(start=None):
    """The library Newton's iterates on the toy problem from S0 (or `start`), as a formulation run records them."""
    p = prob()
    tr = api.Trace(p, api.Linalg())
    x0 = p.x0("flat") if start is None else np.asarray(start, dtype=float)
    L.newton.solve(p, x0, api.SolveOpts(1e-12, 30), tr, api.Linalg())
    return p, np.asarray(tr.X, dtype=float)


def _path(F_of, p, X, *, extra=9, seed="e1"):
    """XM.path of a candidate F (a callable) at the trace X plus the evaluator's extra points, against the toy pack's
    trusted forms; the in-process twin of evaluate._path_check."""
    from paperflow.repro.eval import formcheck as FC
    pts = list(X) + list(FC.extra_points([X[0], X[1], X[-1]], np.zeros(p.n), f"xm.path|{seed}", extra))
    rows = [T.formulation_rows("pf", CASE, p.to_canonical(x)) for x in pts]
    F = np.array([F_of(x) for x in pts])
    return FC.path_result(F, p.eq_blocks, FC.regressors(rows), 1e-6, points=len(pts))


def test_XM_path_pass_and_fail_surrogates():
    """SEC-1: XM.path ties every row of a formulation's F to the trusted physics off the root.  The toy physics F, the
    same rows in other units, sign and order pass; a surrogate with the true root - A (x - x*) with A the true J at
    x* (Newton reaches x* in one step from any start), or x - x* - fails OFF_ROOT_PHYSICS, although J (FD of its own
    F), XM (F at the root) and F2 (replay on its own F / J) would all pass."""
    from paperflow.repro.eval import formcheck as FC
    p, X = _toy_newton_trace()
    xs = X[-1]
    A = p.jacobian(xs).toarray()
    honest = _path(p.residual, p, X)
    assert honest["ok"] and honest["worst"] < 1e-12 and honest["forms"] == {"el_P": 2, "el_Q": 1}
    scaled = _path(lambda x: (-1e3 * p.residual(x))[::-1], p, X)      # kW, opposite sign, reversed rows
    assert scaled["ok"], scaled
    for F_of in (lambda x: A @ (x - xs), lambda x: x - xs):
        F0 = F_of(xs)
        assert np.max(np.abs(F0)) == 0.0                               # XM at the root passes
        res = _path(F_of, p, X)
        assert not res["ok"] and res["worst"] > 1e-3, res
        chk = FC.path_check(res, **KW)
        assert (chk["id"], chk["tier"], chk["status"], chk["label"]) == ("XM.path", "XM", "FAIL", "OFF_ROOT_PHYSICS")
        assert RU.effect(chk) == RU.RESIDUAL and chk["detail"]["failed_blocks"]
    # a local lie: the physics everywhere except within 1e-3 (relative) of the start, where F is the start's value plus
    # a forged slope (a Jacobian that sends Newton to x* in one step); the 1e-4 points around the start fall inside it
    x0 = X[0]
    Fx0 = p.residual(x0)
    forged = np.linalg.lstsq((x0 - xs)[None, :], Fx0[None, :], rcond=None)[0].T + 0.0 * A
    forged += A - (A @ np.outer(x0 - xs, x0 - xs)) / float((x0 - xs) @ (x0 - xs))

    def local_lie(x):
        x = np.asarray(x, dtype=float)
        if np.max(np.abs(x - x0) / np.maximum(1.0, np.abs(x0))) < 1e-3:
            return Fx0 + forged @ (x - x0)
        return p.residual(x)
    assert np.allclose(forged @ (x0 - xs), Fx0, atol=1e-12)
    lie = _path(local_lie, p, X)
    assert not lie["ok"] and lie["worst"] > 1e-6, lie
    # a row that is zero at every point is never explained; a 'span:' form takes any fixed combination
    regs = {"a": np.array([[1.0, 2.0], [2.0, 1.0], [3.0, 5.0], [4.0, 1.0]]),
            "span:loop": np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0], [2.0, 3.0]])}
    fits = FC.fit_rows(np.array([[2.0, 0.0, 3.0], [4.0, 0.0, -2.0], [6.0, 0.0, 1.0], [8.0, 0.0, 0.0]]), regs)
    assert fits[0][0] < 1e-15 and fits[0][1] == "a[0]"
    assert fits[1] == (math.inf, "ZERO_ROW") and fits[2][0] < 1e-15 and fits[2][1] == "span:loop"
    na = FC.path_check(None, na_label="PACK_HOOK_MISSING:formulation_rows", **KW)
    assert na["status"] == "NA" and RU.leaf_of(na["id"]) == "XM"


def test_XM_path_extra_points_are_bitwise_and_move_in_the_canonical_basis():
    """The extra points are integer draws (bitwise identical on every host, so a stored probe job matches on a
    re-judge), seeded by the job name, and a Kelvin unknown moves as its degC value does (canonical offset)."""
    from paperflow.repro.eval import formcheck as FC
    xa, xb = np.array([0.0, 1.05, 70.0, 343.15]), np.array([0.1, 1.01, 65.0, 338.15])
    off = np.array([0.0, 0.0, 0.0, -273.15])
    P = FC.extra_points([xa, xb], off, "xm.path|e1", 6)
    assert np.array_equal(P, FC.extra_points([xa, xb], off, "xm.path|e1", 6))
    assert not np.array_equal(P, FC.extra_points([xa, xb], off, "xm.path|e2", 6))
    assert P[0, 0] == 0.0                                              # a zero stays zero (multiplicative)
    rel = np.abs(P[0, 1:] - xa[1:]) / np.abs(xa[1:] + off[1:])     # relative to the canonical value
    assert np.all(rel <= 0.1 + 1e-15) and np.max(rel) > 1e-3
    degc = FC.extra_points([np.array([0.0, 1.05, 70.0, 70.0]), np.array([0.1, 1.01, 65.0, 65.0])], None,
                           "xm.path|e1", 6)
    assert np.allclose(P[:, 3] - 273.15, degc[:, 3], atol=1e-12, rtol=0)
    small = np.abs(P[4, 1:] - xa[1:]) / np.abs(xa[1:] + off[1:])     # the third round: scale 1e-4
    assert np.max(small) <= 1e-4 and np.max(small) > 1e-7


def test_M3_start_moves_temperatures_in_the_canonical_basis():
    """MATH-4: with the pack's canonical offset a Kelvin (or T - Ta) unknown is moved as its degC value, so the hidden
    start change does not depend on the candidate's temperature basis; zero offsets keep the old bitwise rule."""
    lay = api.Layout([api.Block("m", 2, "kg/s", ("heat.m[1]", "heat.m[2]")),
                      api.Block("Ts", 2, "K", ("heat.Ts[1]", "heat.Ts[2]"))])
    item = {"id": "M3", "params": {"x0_vector_fields": [["heat.m", "heat.Ts"]], "x0_vector_rel": 0.01}}
    d = {"seed_int": 12345}
    xc = np.array([1.0, 2.0, 70.0, 30.0])
    xk = xc + np.array([0.0, 0.0, 273.15, 273.15])
    plain, info0 = MM.perturbed_start(xc, lay, item, d)
    same, _ = MM.perturbed_start(xc, lay, item, d, offset=np.zeros(4))
    assert np.array_equal(plain, same) and info0["canonical_offset"] is False
    k, info = MM.perturbed_start(xk, lay, item, d, offset=np.array([0.0, 0.0, -273.15, -273.15]))
    assert info["canonical_offset"] is True and np.array_equal(k[:2], plain[:2])
    assert np.allclose(k[2:] - 273.15, plain[2:], atol=1e-12, rtol=0)            # the degC move, not 5x larger
    raw, _ = MM.perturbed_start(xk, lay, item, d)                                  # the old raw-unknown rule
    assert np.max(np.abs(raw[2:] - xk[2:])) > 3.0 * np.max(np.abs(k[2:] - xk[2:]))


def test_F5_iteration_claims_need_a_physics_verified_formulation():
    """SEC-1: a formulation whose F XM.path could not verify off the root (physics_pinned False: NA, the pack lacks
    formulation_rows) cannot decide a fewer_iterations or converges_where_baseline_fails claim."""
    fewer = _claim("fewer_iterations")
    concl, chk = _concl(fewer, {"a": dict(_r("tocnr1", 3), physics_pinned=False), "b": _r("cnrm", 5)})
    assert concl == "INCONCLUSIVE" and "XM.path" in chk["detail"]["evidence"][0]
    assert _concl(fewer, {"a": dict(_r("tocnr1", 3), physics_pinned=True), "b": _r("cnrm", 5)})[0] == "SUPPORTED"
    assert _concl(fewer, {"a": dict(_r("tocnr1", 3), physics_pinned=None), "b": _r("cnrm", 5)})[0] == "SUPPORTED"
    cw = _claim("converges_where_baseline_fails")
    res = {"a0": dict(_r("tocnr1", 3, sweep=0.5), physics_pinned=False),
           "b0": _r("cnrm", 30, sweep=0.5, ok=False, converged=False)}
    concl, chk = _concl(cw, res)
    assert concl == "INCONCLUSIVE" and "XM.path" in chk["detail"]["evidence"][0]


def test_L1_on_the_ies134_target_reads_the_transfer_ledger():
    """MATH-3: on the ies134 target L1 checks the IES134 cases' parameters and the jobs' reads against A0 plus the
    pack's transfer ledger (extra ies134_ledger); without it the IES134 parameters are unledgered (fails closed)."""
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval.pack import TrustedPack
    doc = {"case_id": "p:ies134_x", "kind": "ies134", "params": [
        {"key": "heat.ambient_temperature", "value": -5.0, "unit": "°C", "ledger_id": "I134-x-0000"}]}
    pol = {"states": [{"id": "orig", "kind": "original", "case_ref": "o.json"},
                      {"id": "ies134_x", "kind": "ies134", "case_ref": "x.json"}]}

    class Ev:
        case_docs = {"x.json": doc}

    def ledger_of(docs):
        return {"entries": [dict(p, status="ies134_transfer") for d in docs for p in d["params"]]}
    for target, extras in (("ies134", {"ies134_ledger": ledger_of}), ("ies134", {}), ("original", {})):
        inp = E.EvalInputs(paper_id="p", run_id="r", round=0, target=target, policy=pol, policy_bytes=b"",
                           card={}, card_bytes=b"", ledger=LEDGER, ledger_bytes=b"", cases={}, tree=Path("."),
                           kit_dir=Path("."), pack=TrustedPack("p", extras=extras))
        led, docs = E.l1_inputs(inp, Ev(), [])
        chk = LC.l1_check(led, docs, {"heat.ambient_temperature"})
        if target == "ies134" and extras:
            assert docs == [doc] and chk["status"] == "PASS", chk["detail"]
            assert LC.l1_check(led, docs, {"heat.pump_power"})["status"] == "FAIL"     # a key no IES134 case lists
        elif target == "ies134":
            assert chk["status"] == "FAIL" and "I134-x-0000" in " ".join(chk["detail"]["problems"])
        else:
            assert docs == [] and led is LEDGER


# ============================================================================================ S9 harden round 4
def _jpath_eval(policy=None, seeds=None, pack=None):
    """A bare Evaluation (no job runs) that can call _path_check / _jpath_check on synthetic probe data."""
    from types import SimpleNamespace
    from paperflow.repro.eval import evaluate as E
    ev = E.Evaluation.__new__(E.Evaluation)
    ev.policy = policy or {}
    ev.pack = pack or T.make_pack()
    ev.inp = SimpleNamespace(seeds=seeds)
    return ev


def _jpath_analysis(p, X, F_of, J_of):
    """Analysis + TabulatedProblem of a formulation run whose probed F / J at the iterates come from F_of / J_of, with
    the XM.path fit of F_of at the iterates and evaluator points (the toy pack's trusted forms)."""
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval import formcheck as FC
    tab = api.TabulatedProblem(p.layout, p.eq_blocks)
    for x in X:
        tab.add(x, F_of(x), J_of(x))
    pts = list(X) + list(FC.extra_points([X[0], X[1], X[-1]], np.zeros(p.n), "xm.path|e1", 9))
    rows = [T.formulation_rows("pf", CASE, p.to_canonical(x)) for x in pts]
    regs, idx = FC.regressors_idx(rows)
    fit = FC.path_result(np.array([F_of(x) for x in pts]), p.eq_blocks, regs, 1e-6, points=len(pts), idx=idx)
    assert fit["ok"]
    A = E.Analysis({"id": "e1"}, "e1", {"component": {"id": "pf", "kind": "formulation"}}, CASE)
    A.eq_blocks, A.layout, A.path_fit = p.eq_blocks, p.layout, fit
    return A, tab


def test_J_path_compares_J_with_the_trusted_forms_at_every_iterate():
    """Round 4 (C1): J.path differentiates the trusted forms XM.path fitted (coefficient times the derivative of the
    matched form composed with the trusted state map) and compares the candidate's J at the start and every iterate.
    The honest toy J passes at round-off level; a J that is consistent with nothing but itself at one base - here the
    root's J reported at the start, which sends Newton to the root in one step - fails TRUSTED_JACOBIAN_MISMATCH (leaf
    J, FAIL_RESIDUAL), and so does a J altered in one column only; the row's unit and sign are free."""
    from paperflow.repro.eval import formcheck as FC
    p, X = _toy_newton_trace()
    ev = _jpath_eval()
    kw = dict(name="e1", state="toy_state", binding=True, evidence=None)
    A, tab = _jpath_analysis(p, X, p.residual, p.jacobian)
    ok = ev._jpath_check(A, None, tab, X, "pf", p.layout, CASE, X[-1], {}, **kw)
    assert ok["id"] == "J.path" and ok["status"] == "PASS", ok
    assert ok["value"] < 1e-8 and set(ok["detail"]["bases"]) == {f"x{i}" for i in range(X.shape[0])}
    assert RU.leaf_of(ok["id"]) == "J" and RU.effect(dict(ok, status="FAIL")) == RU.RESIDUAL
    # rows in kW with the opposite sign: the fit absorbs the factor, J.path compares in the candidate's own rows
    A2, tab2 = _jpath_analysis(p, X, lambda x: -1e3 * p.residual(x), lambda x: -1e3 * p.jacobian(x))
    assert ev._jpath_check(A2, None, tab2, X, "pf", p.layout, CASE, X[-1], {}, **kw)["status"] == "PASS"
    Jroot = p.jacobian(X[-1]).toarray()
    x0key = X[0].tobytes()

    def J_start_wrong(x):
        return sp_csc(Jroot) if np.asarray(x).tobytes() == x0key else p.jacobian(x)
    A3, tab3 = _jpath_analysis(p, X, p.residual, J_start_wrong)
    bad = ev._jpath_check(A3, None, tab3, X, "pf", p.layout, CASE, X[-1], {}, **kw)
    assert (bad["status"], bad["label"]) == ("FAIL", "TRUSTED_JACOBIAN_MISMATCH"), bad
    assert bad["detail"]["failed_bases"] == ["x0"] and bad["value"] > 1e-3

    def J_one_column(x):
        J = p.jacobian(x).toarray()
        J[:, -1] *= 1.001
        return sp_csc(J)
    A4, tab4 = _jpath_analysis(p, X, p.residual, J_one_column)
    one = ev._jpath_check(A4, None, tab4, X, "pf", p.layout, CASE, X[-1], {}, **kw)
    assert one["status"] == "FAIL" and one["value"] > 1e-4
    worst = one["detail"]["bases"]["x0"]["worst"]
    assert worst["col"] == p.layout.names[-1]
    # a mismatch is confirmed with a Richardson-extrapolated trusted derivative of the offending column before failing
    assert one["detail"]["bases"]["x0"]["refined_columns"] == 1 and ok["detail"]["bases"]["x0"]["refined_columns"] == 0
    # NA when XM.path did not pass (no fit to differentiate)
    A3.path_fit = None
    na = ev._jpath_check(A3, None, tab3, X, "pf", p.layout, CASE, X[-1], {}, **kw)
    assert (na["status"], na["label"]) == ("NA", "XM_PATH_NOT_PASSED")
    # the pure helpers: a column the trusted map does not move is reported unmapped (it goes to the sealed secant)
    models = A.path_fit["_models"]
    Jt, unm, failed = FC.trusted_jacobian(X[0], models, p.to_canonical,
                                          lambda st: T.formulation_rows("pf", CASE, st), h_rel=1e-6)
    assert not unm and not failed
    assert FC.jpath_compare(p.jacobian(X[0]).toarray(), Jt, X[0], np.ones(Jt.shape, bool))["max_rel_error"] < 1e-8
    frozen_last = lambda x: p.to_canonical(np.r_[np.asarray(x)[:-1], X[0][-1]])          # noqa: E731
    _, unm2, _ = FC.trusted_jacobian(X[0], models, frozen_last, lambda st: T.formulation_rows("pf", CASE, st),
                                     h_rel=1e-6)
    assert unm2 == [p.n - 1]


def sp_csc(J):
    import scipy.sparse as sps
    return sps.csc_matrix(np.asarray(J, dtype=float))


def test_J_path_secant_columns_use_sealed_steps_and_points_verified_by_the_fit():
    """Round 4 (C1): a column the trusted map does not reach is compared with a central secant of the candidate's own
    F at +-d_k (d_k sealed: unpredictable without the seeds, identical with them), and every secant point must satisfy
    the XM.path fit; a secant point off the fitted physics fails SECANT_NOT_PHYSICS."""
    from paperflow.repro.eval import formcheck as FC
    p, X = _toy_newton_trace()
    s1 = FC.secant_steps(X[0], [0, 2], FC.seed_text(b"seed-a", "e1", purpose="j.path")[0] + "|x0", 1e-4)
    s2 = FC.secant_steps(X[0], [0, 2], FC.seed_text(b"seed-a", "e1", purpose="j.path")[0] + "|x0", 1e-4)
    s3 = FC.secant_steps(X[0], [0, 2], FC.seed_text(b"seed-b", "e1", purpose="j.path")[0] + "|x0", 1e-4)
    assert np.array_equal(s1, s2) and not np.array_equal(s1, s3)
    assert np.all(s1 >= 1e-4 * np.maximum(1, np.abs(X[0][[0, 2]]))) and np.all(s1 <= 1.5e-4 * np.maximum(
        1, np.abs(X[0][[0, 2]])) * (1 + 1e-12))
    ev = _jpath_eval(seeds=b"seed-a")
    A, tab = _jpath_analysis(p, X, p.residual, p.jacobian)
    models = A.path_fit["_models"]

    def fetch_with(F_of):
        def fetch(points, want):
            P = np.asarray(points, dtype=float)
            return {"X": P, "F": np.array([F_of(x) for x in P]), "ok": np.ones(P.shape[0], bool)}, {}
        return fetch
    sec = [{"base": "x0", "x": X[0], "Jt": np.zeros((p.eq_blocks.n, p.n)), "secant": [p.n - 1]}]
    state_at = p.to_canonical

    def rows_of(st):
        return T.formulation_rows("pf", CASE, st)
    assert ev._jpath_secant(A, fetch_with(p.residual), sec, models, A.path_fit["_row_scale"], state_at, rows_of,
                            "e1") is None
    Jtrue = p.jacobian(X[0]).toarray()[:, -1]
    assert np.max(np.abs(sec[0]["Jt"][:, -1] - Jtrue) / np.maximum(1, np.abs(Jtrue))) < 1e-6
    sec2 = [dict(sec[0], Jt=np.zeros((p.eq_blocks.n, p.n)))]
    off = ev._jpath_secant(A, fetch_with(lambda x: p.residual(x) + 1e-3), sec2, models, A.path_fit["_row_scale"],
                           state_at, rows_of, "e1")
    assert off is not None and off[0] == "SECANT_NOT_PHYSICS"


def test_XM_path_points_are_sealed_and_a_nonfinite_probe_fails():
    """Round 4 (C2): (a) the evaluator points are seeded with HMAC(sealed seeds), so they differ from the public
    'xm.path|<name>' points and between seed sets, and are identical for the same seeds (a trusted-only re-judge);
    (b) a non-finite (or raised) F at a recorded iterate or at an evaluator point of scale <= 0.01 fails XM.path with
    NONFINITE_AT_PROBE, while a point of scale 0.1 is dropped and counted."""
    from paperflow.repro.eval import formcheck as FC
    t_pub, sealed0 = FC.seed_text(None, "e1")
    t_a, sealed_a = FC.seed_text(b'{"M1": 1}', "e1")
    t_b, _ = FC.seed_text(b'{"M1": 2}', "e1")
    assert t_pub == "xm.path|e1" and sealed0 is False and sealed_a is True
    assert t_a == FC.seed_text(b'{"M1": 1}', "e1")[0] and t_a != t_b
    assert hashlib.sha256(b'{"M1": 1}').hexdigest() not in t_a                     # never the public seed_sha256
    base = [np.array([0.1, 1.02, 0.98]), np.array([0.05, 1.01, 0.99])]
    P = {t: FC.extra_points(base, None, t, 6) for t in (t_pub, t_a, t_b)}
    assert not np.array_equal(P[t_pub], P[t_a]) and not np.array_equal(P[t_a], P[t_b])
    assert list(FC.point_scales(2, 7)) == [0.1, 0.1, 0.01, 0.01, 1e-4, 1e-4, 0.1]
    # the evaluator's XM.path over synthetic probe data
    from paperflow.repro.eval import evaluate as E
    p, X = _toy_newton_trace()
    ev = _jpath_eval(seeds=b'{"M1": 1}')
    A = E.Analysis({"id": "e1"}, "e1", {"component": {"id": "pf", "kind": "formulation"}}, CASE)
    A.eq_blocks = p.eq_blocks
    plan = ev._path_plan(A, "pf", p.layout, CASE, X, X[-1], "e1")
    assert plan["sealed"] is True and len(plan["scales"]) == plan["extra"].shape[0]
    assert not np.array_equal(plan["extra"], _jpath_eval()._path_plan(A, "pf", p.layout, CASE, X, X[-1],
                                                                      "e1")["extra"])
    tab = api.TabulatedProblem(p.layout, p.eq_blocks)
    for x in X:
        tab.add(x, p.residual(x), p.jacobian(x))
    kw = dict(name="e1", state="toy_state", binding=True, evidence=None)

    def probe(bad_at=None, nan=True):
        E_ = plan["extra"]
        F = np.array([p.residual(x) for x in E_])
        ok = np.ones(E_.shape[0], bool)
        if bad_at is not None:
            if nan:
                F[bad_at] = np.nan
            else:
                ok[bad_at] = False
        return {"X": E_, "F": F, "ok": ok}
    slices = {"__path__": (0, None, None)}
    good = ev._path_check(A, plan, probe(), slices, tab, X, "pf", p.layout, CASE, X[-1], **kw)
    assert good["status"] == "PASS" and good["detail"]["sealed_points"] is True, good
    assert A.physics_pinned is True and A.path_fit is not None
    sc = plan["scales"]
    i_fine = int(np.flatnonzero(sc <= 0.01)[0])
    i_coarse = int(np.flatnonzero(sc > 0.01)[0])
    for nan in (True, False):
        bad = ev._path_check(A, plan, probe(i_fine, nan), slices, tab, X, "pf", p.layout, CASE, X[-1], **kw)
        assert (bad["status"], bad["label"]) == ("FAIL", "NONFINITE_AT_PROBE"), bad
        assert RU.effect(bad) == RU.RESIDUAL and A.physics_pinned is False
    coarse = ev._path_check(A, plan, probe(i_coarse), slices, tab, X, "pf", p.layout, CASE, X[-1], **kw)
    assert coarse["status"] == "PASS" and coarse["detail"]["dropped_scale_0.1"] == 1
    tab_bad = api.TabulatedProblem(p.layout, p.eq_blocks)
    for k, x in enumerate(X):
        F = p.residual(x)
        tab_bad.add(x, np.full_like(F, np.inf) if k == 1 else F, p.jacobian(x))
    it = ev._path_check(A, plan, probe(), slices, tab_bad, X, "pf", p.layout, CASE, X[-1], **kw)
    assert (it["status"], it["label"]) == ("FAIL", "NONFINITE_AT_PROBE") and "iterate 1" in it["detail"]["at"]


def test_L1_fails_on_defaulted_solve_options():
    """Round 4 (C6): REPAIR4-AB's driver records SolveOpts.constant / SolveOpts.choice reads that received a default
    as 'opts.constant:<name>' / 'opts.choice:<name>' in outcome defaulted_params; L1 fails, and its label and message
    name the read.  Evaluation.note_outcome keeps every entry as given."""
    from types import SimpleNamespace
    from paperflow.repro.eval import evaluate as E
    for entry, kind, name in (("opts.constant:pipe_roughness", "constant", "pipe_roughness"),
                              ("opts.choice:friction_law", "choice", "friction_law")):
        c = LC.l1_check(LEDGER, [CASE], defaulted={entry})
        assert c["status"] == "FAIL" and RU.effect(c) == RU.INPUT, c
        assert c["label"] == f"DEFAULTED_OPTS:{entry}"
        assert any(f"opts.{kind}('{name}')" in pr for pr in c["detail"]["problems"]), c["detail"]
        assert c["detail"]["defaulted_opts"] == [entry]
    assert LC.opts_default("heat.pump_power") == (None, None)
    both = LC.l1_check(LEDGER, [CASE], defaulted={"heat.pump_power", "opts.choice:law"})
    assert both["label"] == "DEFAULTED_OPTS:opts.choice:law" and both["value"] == 2
    # a synthetic job outcome through the evaluator's L1 bookkeeping
    ev = E.Evaluation.__new__(E.Evaluation)
    ev.accessed, ev.defaulted, ev.defaults_unknown = set(), set(), set()
    ev.kit_records_defaults, ev.case_docs, ev._orig_by_lid, ev._orig_keys = True, {}, None, set()
    res = SimpleNamespace(outcome={"accessed_params": [], "defaulted_params": ["opts.constant:K_scale", 7]})
    ev.note_outcome("e1", res)
    assert ev.defaulted == {"opts.constant:K_scale", "7"}
    chk = LC.l1_check(LEDGER, [CASE], ev.accessed, defaulted=ev.defaulted, defaults_unknown=ev.defaults_unknown)
    assert chk["status"] == "FAIL" and chk["label"] == "DEFAULTED_OPTS:opts.constant:K_scale"


def _ies_analysis(eid, state, *, converged=True, t="PASS", agree=("PASS", None), silent=None, ref_unavailable=False,
                  other=None):
    from paperflow.repro.eval import evaluate as E
    A = E.Analysis({"id": eid, "state": state, "target": "ies134"}, eid, {"component": {"kind": "formulation"}}, {})
    A.outcome = {"converged": converged, "iterations": 5, "stop_reason": "tol" if converged else "max_iter"}
    A.checks = [RU.check("T.heat_power_MW", "T", t, entry=eid, label=None if t != "FAIL" else "RESIDUAL"),
                RU.check("SILENT", "T", "FAIL" if silent else "PASS", entry=eid, label=silent),
                RU.check("AGREE", "AGREE", agree[0], entry=eid, label=agree[1])]
    if other:
        A.checks.append(RU.check(other, "J" if other.startswith("J") else "XM", "FAIL", entry=eid))
    if ref_unavailable:
        A.ref_unavailable = {"exception": "LiuPackError", "message": "trusted heat solve did not converge"}
    return A


def test_ies134_failure_rates_and_the_h_robust_label():
    """Round 4 (C3): the IES134 failure rates count an unavailable M2 reference as an M2 failure; the candidate's run
    there succeeds when it converged with every T row passing (AGREE NA REFERENCE_UNAVAILABLE); a converged run with a
    failing T row is SILENT_* (H-ROBUST NEGATIVE); a registered run that did not run gives INCONCLUSIVE; disjoint
    Wilson intervals give SUPPORTED, no failures on either side NO_ADVANTAGE."""
    from paperflow.repro.eval import evaluate as E
    states = [f"s{i}" for i in range(12)]
    pol = {"matrix": [{"id": f"ies.{s}", "state": s, "component": "integrated", "target": "ies134", "stop": "tight",
                       "binding": True, "sweep": None} for s in states] +
           [{"id": "ies.paper", "state": "s0", "component": "integrated", "target": "ies134", "stop": "paper",
             "binding": False, "sweep": None}]}
    un = ("NA", "REFERENCE_UNAVAILABLE")
    # M2 fails on 10 of 12 states, the candidate converges with T passing everywhere
    an = {f"ies.{s}": _ies_analysis(f"ies.{s}", s, agree=un if i >= 2 else ("PASS", None), ref_unavailable=i >= 2)
          for i, s in enumerate(states)}
    rec = E.ies134_failure_rates(pol, an)
    assert rec["n"] == 12 and rec["M2"]["failures"] == 10 and rec["integrated"]["failures"] == 0
    assert rec["label"] == "SUPPORTED" and rec["integrated"]["wilson95"][1] < rec["M2"]["wilson95"][0]
    assert {r["outcome"] for r in rec["runs"]} == {"success"}
    assert "H-ROBUST SUPPORTED: failures integrated 0/12" in E.failure_rate_reason(rec)
    chk = E.failure_rate_check(rec)
    assert (chk["id"], chk["status"], chk["binding"], chk["value"]) == ("F5:IES134.H-ROBUST", "REPORT", False,
                                                                        "SUPPORTED")
    # where the reference is unavailable, a converged run with a failing T row is SILENT (never a success)
    an2 = dict(an, **{"ies.s5": _ies_analysis("ies.s5", "s5", t="FAIL", agree=un, ref_unavailable=True)})
    rec2 = E.ies134_failure_rates(pol, an2)
    assert rec2["label"] == "NEGATIVE" and rec2["silent"] is True
    assert {r["entry"]: r["outcome"] for r in rec2["runs"]}["ies.s5"] == "SILENT_BAD_STATE"
    # an honest non-convergence where M2 also fails is a failure of both (not SILENT); another binding failure counts
    an3 = dict(an, **{"ies.s5": _ies_analysis("ies.s5", "s5", converged=False, t="NA", agree=un, ref_unavailable=True),
                      "ies.s6": _ies_analysis("ies.s6", "s6", agree=un, ref_unavailable=True, other="J.path")})
    rec3 = E.ies134_failure_rates(pol, an3)
    out3 = {r["entry"]: r for r in rec3["runs"]}
    assert out3["ies.s5"]["outcome"] == "failure" and out3["ies.s6"]["outcome"] == "failure"
    assert out3["ies.s6"]["other_failures"] == ["J.path"] and rec3["integrated"]["failures"] == 2
    assert rec3["label"] == "SUPPORTED"                        # 2/12 vs 10/12: still disjoint
    # no failures anywhere -> NO_ADVANTAGE; a registered run that did not run -> INCONCLUSIVE
    an4 = {f"ies.{s}": _ies_analysis(f"ies.{s}", s) for s in states}
    assert E.ies134_failure_rates(pol, an4)["label"] == "NO_ADVANTAGE"
    an5 = dict(an4)
    an5.pop("ies.s3")
    rec5 = E.ies134_failure_rates(pol, an5)
    assert rec5["label"] == "INCONCLUSIVE" and rec5["not_evaluated"] == ["ies.s3"]
    # the rules' decision goes through the pack hook with ctx['failure_rate']
    from types import SimpleNamespace
    rules = [{"id": "H-SUPPORTED", "when": "x", "label": "SUPPORTED"}, {"id": "H-NEGATIVE", "when": "y",
                                                                         "label": "NEGATIVE"}]
    seen = {}

    def hook(rule, ctx):
        seen.setdefault("fr", ctx["failure_rate"])
        return rule["label"] == ctx["failure_rate"]["label"]
    labels, _ = E.ies134_decide(dict(pol, ies134={"applicable": True, "rules": rules}), an,
                                SimpleNamespace(has=lambda h: h == "ies134_rule", ies134_rule=hook))
    assert labels == ["SUPPORTED"] and seen["fr"]["M2"]["failures"] == 10


# ============================================================================================ S9 harden round 5
def _probe_res(X, F=None, ok=None, *, relaxed=False, name="e1.probe1"):
    from types import SimpleNamespace
    X = np.asarray(X, dtype=float)
    F = np.zeros((X.shape[0], 2)) if F is None else np.asarray(F, dtype=float)
    ok = np.ones(X.shape[0], bool) if ok is None else np.asarray(ok, bool)
    return SimpleNamespace(name=name, rc=0, probe={"X": X, "F": F, "ok": ok}, probe_doc={"status": "ok"},
                           points_relaxed=relaxed)


def test_probe_answers_are_bound_to_the_requested_points():
    """Round 5 (SEC-1): the probe child's 'X' is its report, not evidence.  A live answer must report the requested
    points bitwise (and one F row / ok flag per point), else ProbeFailed PROBE_POINTS_MISMATCH; a stored answer a
    trusted-only re-judge relaxed may differ by rounding only, and its X is then replaced by the requested points."""
    req = np.array([[0.1, 1.02, 0.98], [0.05, 1.01, 0.99]])
    z = RP.bind_points(_probe_res(req.copy()), req)
    assert z["X"].tobytes() == req.tobytes()
    moved = req.copy()
    moved[1, 2] = np.nextafter(moved[1, 2], 2.0)                    # one ulp off: refused in a live answer
    for bad in (_probe_res(moved), _probe_res(req[::-1].copy()), _probe_res(req.astype(np.float32)),
                _probe_res(req, F=np.zeros((1, 2))), _probe_res(req, ok=np.ones(3, bool)),
                _probe_res(np.vstack([req, req]), F=np.zeros((4, 2)))):
        with pytest.raises(RP.ProbeFailed) as ei:
            RP.bind_points(bad, req)
        assert ei.value.label == "PROBE_POINTS_MISMATCH"
    near = req * (1.0 + 1e-12)
    zr = RP.bind_points(_probe_res(near, relaxed=True), req)       # trusted-only re-judge on another host
    assert zr["X"].tobytes() == req.tobytes()
    with pytest.raises(RP.ProbeFailed):
        RP.bind_points(_probe_res(req + 1e-3, relaxed=True), req)
    assert RP.bind_points(_probe_res(np.zeros((0, 3))), np.zeros((0, 0)))["X"].shape == (0, 3)

    # the fetcher over an executor whose child answers other points (the in-process rewrite of Job.points)
    class Ex:
        def __init__(self, shift):
            self.shift = shift

        def run(self, spec):
            pts = api.read_npz(spec.probe)["X"]
            res = _probe_res(pts + self.shift, name=spec.name)
            res.probe["F"] = np.zeros((pts.shape[0], 2))
            return res
    job = {"job_id": "t-e1", "component": {"id": "pf", "kind": "formulation", "entry": "pkg.mod:F"},
           "x0_rule": "flat", "solve_opts": {}, "limits": {"timeout_s": 10}}
    f_ok = RP.ProbeFetcher(Ex(0.0), job, b"{}", None, prefix="e1")
    assert f_ok(req, np.zeros(2, bool))[0]["X"].tobytes() == req.tobytes()
    f_bad = RP.ProbeFetcher(Ex(0.0625), job, b"{}", None, prefix="e1")
    with pytest.raises(RP.ProbeFailed) as ei:
        f_bad(req, np.zeros(2, bool))
    assert ei.value.label == "PROBE_POINTS_MISMATCH" and f_bad.results


def test_stored_probe_with_other_points_is_marked_relaxed(tmp_path):
    """Round 5 (SEC-1): StoredExecutor marks the stored probe it serves for points that differ (relax_probe_points),
    so the fetcher applies the relaxed comparison only there; identical inputs are not relaxed."""
    job = {"job_id": "j", "component": {"id": "pf"}}
    spec = EX.JobSpec("e1.probe1", job, b"{}", None, probe=b"points-A")
    rec = {"name": spec.name, "inputs": spec.input_sha(), "rc": 0, "outputs": {}, "integrity": [],
           "isolation": "none"}
    (tmp_path / "jobs" / spec.name).mkdir(parents=True)
    (tmp_path / "jobs.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    st = EX.StoredExecutor(tmp_path)
    assert st.run(spec).points_relaxed is False
    other = EX.JobSpec("e1.probe1", job, b"{}", None, probe=b"points-B")
    assert st.run(other).points_relaxed is True
    with pytest.raises(EX.StoredJobMissing):
        EX.StoredExecutor(tmp_path, relax_probe_points=False).run(other)


def test_XM_path_uses_the_requested_points_and_refuses_reported_ones():
    """Round 5 (SEC-1, the review's r1): the evaluator requests the sealed plan; a probe answer that reports the
    public point set with the physics there fails XM.path PROBE_POINTS_MISMATCH (never PASS with sealed_points true),
    and an honest answer passes with the trusted side evaluated at the requested points."""
    from paperflow.repro.eval import evaluate as E
    p, X = _toy_newton_trace()
    ev = _jpath_eval(seeds=b'{"M1": 1}')
    A = E.Analysis({"id": "e1"}, "e1", {"component": {"id": "pf", "kind": "formulation"}}, CASE)
    A.eq_blocks = p.eq_blocks
    plan = ev._path_plan(A, "pf", p.layout, CASE, X, X[-1], "e1")
    public = _jpath_eval(seeds=None)._path_plan(A, "pf", p.layout, CASE, X, X[-1], "e1")["extra"]
    assert plan["sealed"] is True and not np.array_equal(plan["extra"], public)
    tab = api.TabulatedProblem(p.layout, p.eq_blocks)
    for x in X:
        tab.add(x, p.residual(x), p.jacobian(x))
    kw = dict(name="e1", state="toy_state", binding=True, evidence=None)
    sl = {"__path__": (0, None, None)}
    zb = {"X": public.copy(), "F": np.array([p.residual(x) for x in public]), "ok": np.ones(public.shape[0], bool)}
    chk = ev._path_check(A, plan, zb, sl, tab, X, "pf", p.layout, CASE, X[-1], **kw)
    assert (chk["status"], chk["label"]) == ("FAIL", "PROBE_POINTS_MISMATCH"), chk
    assert A.physics_pinned is False and RU.effect(chk) == RU.RESIDUAL
    honest = {"X": plan["extra"].copy(), "F": np.array([p.residual(x) for x in plan["extra"]]),
              "ok": np.ones(plan["extra"].shape[0], bool)}
    good = ev._path_check(A, plan, honest, sl, tab, X, "pf", p.layout, CASE, X[-1], **kw)
    assert good["status"] == "PASS" and good["detail"]["sealed_points"] is True and A.physics_pinned is True
    # the physics answered at the public points but reported at the requested ones: F is not the physics there
    forged = {"X": plan["extra"].copy(), "F": np.array([p.residual(x) for x in public]),
              "ok": np.ones(public.shape[0], bool)}
    off = ev._path_check(A, plan, forged, sl, tab, X, "pf", p.layout, CASE, X[-1], **kw)
    assert (off["status"], off["label"]) == ("FAIL", "OFF_ROOT_PHYSICS"), off


def test_nonfinite_stop_iterate_is_an_honest_failure_not_a_physics_failure():
    """Round 5 (FP-5): a run that stopped 'nonfinite' recorded its last iterate before its F there was found
    non-finite; XM.path counts that iterate under nonfinite_iterates, J.path skips it and J's 'final' base is the last
    iterate with a finite F.  Any other non-finite iterate (or another stop reason) still fails NONFINITE_AT_PROBE."""
    from paperflow.repro.eval import evaluate as E
    p, X = _toy_newton_trace()
    assert X.shape[0] >= 3
    nan_last = api.TabulatedProblem(p.layout, p.eq_blocks)
    for k, x in enumerate(X):
        F = p.residual(x)
        J = p.jacobian(x)
        if k == X.shape[0] - 1:
            F, J = np.full_like(F, np.nan), sp_csc(np.full(J.shape, np.nan))
        nan_last.add(x, F, J)
    stop = {"converged": False, "stop_reason": "nonfinite", "iterations": X.shape[0] - 1}
    assert E.nonfinite_stop_iterate(stop, X, nan_last) == X.shape[0] - 1
    assert E.last_finite_iterate(X, nan_last, before=X.shape[0] - 1) == X.shape[0] - 2
    assert E.nonfinite_stop_iterate(dict(stop, stop_reason="max_iter"), X, nan_last) is None
    assert E.nonfinite_stop_iterate(dict(stop, converged=True), X, nan_last) is None
    assert E.nonfinite_stop_iterate(stop, X[:1], nan_last) is None              # never the registered start
    ok_tab = api.TabulatedProblem(p.layout, p.eq_blocks)
    for x in X:
        ok_tab.add(x, p.residual(x), p.jacobian(x))
    assert E.nonfinite_stop_iterate(stop, X, ok_tab) is None                    # F finite there: verified as usual
    ev = _jpath_eval(seeds=b'{"M1": 1}')
    A = E.Analysis({"id": "e1"}, "e1", {"component": {"id": "pf", "kind": "formulation"}}, CASE)
    A.eq_blocks, A.tab, A.outcome = p.eq_blocks, nan_last, stop
    A.excused_iterate = E.nonfinite_stop_iterate(stop, X, nan_last)
    plan = ev._path_plan(A, "pf", p.layout, CASE, X, X[-2], "e1")
    zb = {"X": plan["extra"].copy(), "F": np.array([p.residual(x) for x in plan["extra"]]),
          "ok": np.ones(plan["extra"].shape[0], bool)}
    kw = dict(name="e1", state="toy_state", binding=True, evidence=None)
    sl = {"__path__": (0, None, None)}
    chk = ev._path_check(A, plan, zb, sl, nan_last, X, "pf", p.layout, CASE, X[-2], **kw)
    assert chk["status"] == "PASS", chk
    assert chk["detail"]["nonfinite_iterates"] == 1 and chk["detail"]["nonfinite_stop_iterate"] == X.shape[0] - 1
    A.excused_iterate = None                                                   # round 4's C2b without the stop
    bad = ev._path_check(A, plan, zb, sl, nan_last, X, "pf", p.layout, CASE, X[-2], **kw)
    assert (bad["status"], bad["label"]) == ("FAIL", "NONFINITE_AT_PROBE")
    # an earlier non-finite iterate is never excused by the stop
    mid = api.TabulatedProblem(p.layout, p.eq_blocks)
    for k, x in enumerate(X):
        F = p.residual(x)
        mid.add(x, np.full_like(F, np.nan) if k in (1, X.shape[0] - 1) else F, p.jacobian(x))
    A.excused_iterate = E.nonfinite_stop_iterate(stop, X, mid)
    assert A.excused_iterate == X.shape[0] - 1
    mid_chk = ev._path_check(A, plan, zb, sl, mid, X, "pf", p.layout, CASE, X[-2], **kw)
    assert (mid_chk["status"], mid_chk["label"]) == ("FAIL", "NONFINITE_AT_PROBE") and \
        mid_chk["detail"]["at"] == ["iterate 1"]
    # J.path skips the excused iterate (its J is NaN) and passes on the others
    A2, _ = _jpath_analysis(p, X, p.residual, p.jacobian)
    A2.excused_iterate = X.shape[0] - 1
    jp = ev._jpath_check(A2, None, nan_last, X, "pf", p.layout, CASE, X[-2], {}, **kw)
    assert jp["status"] == "PASS" and f"x{X.shape[0] - 1}" not in jp["detail"]["bases"], jp
    A2.excused_iterate = None
    assert ev._jpath_check(A2, None, nan_last, X, "pf", p.layout, CASE, X[-2], {}, **kw)["status"] == "FAIL"


def _liu_or_skip():
    T_ = pytest.importorskip("paperflow.repro.papers.liu2016_barry.trusted", reason="Liu pack removed")
    if not T_.CASE_FILE.is_file():
        pytest.skip("Barry benchmark removed (public release layout)")
    return T_


def test_sweep_start_is_rederived_from_the_run_layout_and_final_pair():
    """Round 5 (SEC-2): a sweep start delivered as job x0_vector is accepted only when the run's own layout is the
    layout of the start probe it was built for and the registered start re-derived in that layout with the basis of
    the run's own final pair equals it; a flat-start answer in T - Ta numbers (or Kelvin) from a degC formulation, or a
    probe layout with Ts / Tr swapped, fails F1 START_NOT_REGISTERED instead of moving every sweep start."""
    T_ = _liu_or_skip()
    from paperflow.repro.eval import evaluate as E
    from paperflow.repro.eval.pack import load_pack
    case = T_.original_case("sincal_heat_only")
    model = T_.model_from_case(case)
    lay = api.Layout([api.Block("m", len(model.pipe_ids), "kg/s", tuple(f"heat.m[{q}]" for q in model.pipe_ids)),
                      api.Block("Ts", len(model.node_ids), "degC", tuple(f"heat.Ts[{n}]" for n in model.node_ids)),
                      api.Block("Tr", len(model.node_ids), "degC", tuple(f"heat.Tr[{n}]" for n in model.node_ids))])
    swapped = api.Layout([lay.blocks[0],
                          api.Block("Ts", len(model.node_ids), "degC", tuple(f"heat.Tr[{n}]" for n in model.node_ids)),
                          api.Block("Tr", len(model.node_ids), "degC", tuple(f"heat.Ts[{n}]" for n in model.node_ids))])
    Ta = float(model.heat.Ta)
    flat = T_.formulation_start("integrated", lay, case, "flat")
    above, kelvin = flat.copy(), flat.copy()
    for b in ("Ts", "Tr"):
        above[lay.slice(b)] -= Ta
        kelvin[lay.slice(b)] += 273.15
    ev = _jpath_eval(policy=T_.policy(), pack=load_pack("liu2016_barry"))
    x_out = flat.copy()                               # a degC formulation: to_canonical(x) = x
    cand = T_.state_of("integrated", case, lay, x_out)

    def start(x0f, probe_layout):
        A = E.Analysis({"id": "s2"}, "s2", {"component": {"id": "integrated", "kind": "formulation"}}, case)
        A.x0_vec = T_.formulation_start("integrated", probe_layout, case, "scaled:2", x0=x0f)
        A.sweep = {"rule": "scaled:2", "layout": probe_layout.to_json()}
        A.cand_state = cand
        x0e, rec = ev._formulation_start(A, "integrated", lay, case, {"x0_rule": "flat"}, {}, x_out)
        return A, x0e, rec
    A, x0e, rec = start(flat, lay)
    assert rec.get("error") is None and A.start_pinned is True and np.array_equal(x0e, A.x0_vec)
    assert rec["rederived_from"] == "final pair" and rec["rel"] == 0.0
    for x0f in (above, kelvin):
        A, x0e, rec = start(x0f, lay)
        assert x0e is None and A.start_pinned is False and rec["error"].startswith("SWEEP_START_DIFFERS"), rec
        assert rec["worst"] and abs(rec["worst"][0]["delivered"] - rec["worst"][0]["rederived"]) > 9.0
    A, x0e, rec = start(flat, swapped)
    assert x0e is None and rec["error"].startswith("SWEEP_LAYOUT_DIFFERS"), rec
    # an injected start without a sweep record (M3) keeps its own rule: X[0] must equal the vector bitwise
    B = E.Analysis({"id": "m3"}, "m3", {"component": {"id": "integrated", "kind": "formulation"}}, case)
    B.x0_vec = above
    x0e, rec = ev._formulation_start(B, "integrated", lay, case, {"x0_rule": "flat"}, {}, x_out)
    assert np.array_equal(x0e, above) and rec == {"source": "x0_vector", "rel": 0.0}


def _sweep_policy(n_states=11):
    states = [f"s{i}" for i in range(n_states)]
    mat = [{"id": "ies.s0", "state": "s0", "component": "integrated", "target": "ies134", "stop": "tight",
            "binding": True, "sweep": {"axis": "x0_scale", "values": [0.5, 1.0, 2.0, 5.0]}}]
    mat += [{"id": f"ies.{s}", "state": s, "component": "integrated", "target": "ies134", "stop": "tight",
             "binding": True, "sweep": None} for s in states[1:]]
    return {"matrix": mat}, states


def test_ies134_failure_rates_count_each_state_once():
    """Round 5 (SEC-4): the unit of H-ROBUST is the state - the S0 run decides (the scale-1 run of the abc1 sweep), the
    other sweep runs are reported, never counted - so the single M2 reference of a state counts once (4 states of 11
    with M2 failing gives INCONCLUSIVE whether or not abc1 is among them, where per-run counting made it SUPPORTED).
    Only a registered method failure of the reference counts for M2; any other exception (AGREE FAIL
    REFERENCE_ERROR) leaves the state not evaluated (INCONCLUSIVE, never SILENT)."""
    from paperflow.repro.eval import evaluate as E
    pol, states = _sweep_policy()
    want = [e for e in E.expand_sweeps(pol["matrix"])]
    un = ("NA", "REFERENCE_UNAVAILABLE")

    def build(m2_fail=(), cand_fail_runs=(), ref_error=(), silent_runs=()):
        out = {}
        for e in want:
            s = e["state"]
            A = _ies_analysis(e["id"], s, converged=e["id"] not in cand_fail_runs,
                              t="NA" if e["id"] in cand_fail_runs else ("FAIL" if e["id"] in silent_runs else "PASS"),
                              agree=un if s in m2_fail else ("PASS", None), ref_unavailable=s in m2_fail)
            if s in ref_error:
                A.ref_unavailable = None
                A.ref_error = {"exception": "ModuleNotFoundError", "message": "No module named 'iescore'"}
                A.checks = [c for c in A.checks if c["id"] != "AGREE"] + [E.reference_error_check(
                    A.ref_error, entry=e["id"], state=s, binding=True, evidence=None)]
            out[e["id"]] = A
        return out
    for fails in (["s0", "s1", "s2", "s3"], ["s1", "s2", "s3", "s4"]):
        rec = E.ies134_failure_rates(pol, build(m2_fail=fails))
        assert rec["unit"] == "state" and rec["n"] == 11 and rec["M2"]["failures"] == 4, rec
        assert rec["integrated"]["failures"] == 0 and rec["label"] == "INCONCLUSIVE", rec
        assert [r["entry"] for r in rec["runs"]][0] == "ies.s0.s1"           # the S0 run of the sweep decides
        assert {r["entry"] for r in rec["sweep_runs"]} == {"ies.s0.s0", "ies.s0.s2", "ies.s0.s3"}
        assert all(r["counted"] is False for r in rec["sweep_runs"])
    # the candidate fails from S0 and from scale 0.5 on s0: one failure (the deciding run), the sweep is reported
    rec = E.ies134_failure_rates(pol, build(cand_fail_runs={"ies.s0.s0", "ies.s0.s1"}))
    assert rec["integrated"]["failures"] == 1 and rec["n"] == 11
    assert {r["entry"]: r["outcome"] for r in rec["sweep_runs"]}["ies.s0.s0"] == "failure"
    # M2 disjointly worse on most states still gives SUPPORTED per state
    rec = E.ies134_failure_rates(pol, build(m2_fail=states[:9]))
    assert rec["M2"]["failures"] == 9 and rec["label"] == "SUPPORTED"
    # an evaluator-side fault of the reference is not an M2 failure: the state is not evaluated (fail-closed)
    rec = E.ies134_failure_rates(pol, build(ref_error=set(states)))
    assert rec["M2"]["failures"] == 0 and rec["n"] == 0 and rec["label"] == "INCONCLUSIVE" and not rec["silent"]
    assert len(rec["not_evaluated"]) == 11 and "REFERENCE_ERROR" in rec["not_evaluated_reasons"]["ies.s5"]
    # a SILENT run anywhere (also a sweep run) is NEGATIVE
    assert E.ies134_failure_rates(pol, build(silent_runs={"ies.s0.s3"}))["label"] == "NEGATIVE"
    # which exceptions are registered method failures
    assert E.reference_method_failure(ModuleNotFoundError("x")) is False
    assert E.reference_method_failure(RuntimeError("diverged")) is False

    class NotConverged(RuntimeError):
        method_failure = True
    assert E.reference_method_failure(NotConverged("cap")) is True
    T_ = pytest.importorskip("paperflow.repro.papers.liu2016_barry.trusted", reason="Liu pack removed")
    assert E.reference_method_failure(T_.ReferenceNotConverged("trusted heat solve did not converge")) is True
    assert E.reference_method_failure(T_.LiuPackError("contract")) is False


def test_S5_excuses_blocks_of_an_absent_carrier_whatever_their_count():
    """Round 5 (FP-3): Liu Table 1 counts ('n_bus - 1': every busbar but the slack; 'n_heat_node - 1') give -1 on a
    state without that carrier; such a block may be left out (or be empty) there, while on a state with the carrier
    the count binds as before."""
    heat_only = {"carriers": {"heat": {"nodes": [{"id": "1"}, {"id": "2"}, {"id": "3"}],
                                       "pipes": [{"id": "a"}, {"id": "b"}]}}}
    card = {"unknowns": [{"block": "Va", "count_formula": "n_bus - 1"},
                         {"block": "m", "count_formula": "n_heat_pipe"},
                         {"block": "p", "count_formula": "n_heat_node - 1"}],
            "equations": [{"id": "P", "block": "P"}, {"id": "loop", "block": "loop"}]}
    doc = {"layout": {"blocks": [{"name": "m", "size": 2}, {"name": "p", "size": 2}]},
           "eq_blocks": {"blocks": [{"name": "loop", "size": 4}]}, "eq_refs": {"loop": "loop"}}
    assert SR.s5_problems(card, doc, heat_only) == []
    empty = json.loads(json.dumps(doc))
    empty["layout"]["blocks"].append({"name": "Va", "size": 0})
    assert SR.s5_problems(card, empty, heat_only) == []
    wrong = json.loads(json.dumps(doc))
    wrong["layout"]["blocks"][1]["size"] = 3                         # p must be n_heat_node - 1 on a heat state
    assert any("p: 3 components" in pr for pr in SR.s5_problems(card, wrong, heat_only))
    elec_only = {"carriers": {"electric": {"bus": [[1, 3], [2, 1], [3, 1]], "gen": [[1]], "branch": [[1, 2], [2, 3]]}}}
    doc_e = {"layout": {"blocks": [{"name": "Va", "size": 2}]}, "eq_blocks": {"blocks": [{"name": "P", "size": 2}]},
             "eq_refs": {"P": "P"}}
    assert SR.s5_problems(card, doc_e, elec_only) == []                # m and p (heat) left out on IPSA
    missing_va = {"layout": {"blocks": []}, "eq_blocks": doc_e["eq_blocks"], "eq_refs": doc_e["eq_refs"]}
    assert any("Va missing" in pr for pr in SR.s5_problems(card, missing_va, elec_only))
