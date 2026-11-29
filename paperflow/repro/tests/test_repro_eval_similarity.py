"""S9 harden round 2 (Q5, CONF-3 remainder): the report-only S6 leaf flags candidate functions whose normalised AST
matches a function of the staged trusted root over at least S.copy_min_statements statements; the golden candidates
are not flagged, and the leaf never blocks (effect NONE, binding false, dropped from feedback.json).

The transcription is generated at test time from the trusted corpus (every identifier renamed, the class layout
changed), so no copy of iescore code is checked in.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "fixtures" / "eval"))

import evalkit as K  # noqa: E402

from paperflow.repro.eval import feedback as FB  # noqa: E402
from paperflow.repro.eval import rules as RU  # noqa: E402
from paperflow.repro.eval import similarity as SIM  # noqa: E402
from paperflow.repro.eval import verdict as VD  # noqa: E402

FX = HERE / "fixtures"
GOLDENS = {"liu2016_barry": FX / "candidates" / "liu2016_barry" / "tree",
           "zheng2022_thirdorder": FX / "candidates" / "zheng2022_thirdorder" / "tree",
           "toy2026": FX / "schema" / "kit" / "candidates" / "good" / "toy2026"}
THERMAL = "trusted_root/iescore/iescore/thermal.py"
ISO_OK = K.isolation()
needs_iso = pytest.mark.skipif(ISO_OK is None or os.name != "posix",
                               reason="no bwrap / sandbox-exec here (untrusted runs refused)")


@pytest.fixture(scope="module")
def corpus():
    c, origin = SIM.trusted_corpus(None)
    if THERMAL not in c:
        pytest.skip("iescore thermal module not in the dev kit's trusted root here")
    return c, origin


class _Rename(ast.NodeTransformer):
    def visit_Name(self, n):
        n.id = "q_" + n.id
        return n

    def visit_arg(self, n):
        n.arg = "a_" + n.arg
        return n

    def visit_Attribute(self, n):
        self.generic_visit(n)
        n.attr = "f_" + n.attr
        return n

    def visit_Constant(self, n):
        if isinstance(n.value, float):
            n.value = n.value * 2.0 + 1.0                  # literals are abstracted too
        return n


def transcription(source: str, fn_name: str, *, chunk=None) -> str:
    """The trusted function `fn_name` with every identifier renamed, as a method of a candidate class; chunk=(i, j):
    only top-level body statements i..j-1, between statements of the candidate's own."""
    mod = ast.parse(source)
    fn = [n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == fn_name][0]
    fn = _Rename().visit(fn)
    fn.name = "heat_rows"
    if chunk is not None:
        own = ast.parse("total = 0\nfor item in range(3):\n    total += item\nreturn total\n").body
        fn.body = own[:2] + fn.body[chunk[0]:chunk[1]] + own[2:]
    body = ast.unparse(fn)
    return "class Borrowed:\n    def other(self):\n        return 1\n\n" + \
        "\n".join("    " + ln if ln else ln for ln in body.splitlines()) + "\n"


def _tree_with(tmp_path, src: str) -> Path:
    """S9 harden round 3 (PORT-1): a copy of the toy golden (never removed for the public release, unlike the Liu
    golden of RELEASE_LICENSING item s9-golden-liu2016) with the transcription as toypf/borrowed.py."""
    t = tmp_path / "tree"
    shutil.copytree(GOLDENS["toy2026"], t, ignore=shutil.ignore_patterns("__pycache__"))
    (t / "toypf" / "borrowed.py").write_text(src, encoding="utf-8")
    return t


def test_the_transcription_tree_needs_no_removable_golden(tmp_path, monkeypatch):
    """S9 harden round 3 (PORT-1): the public-release layout removes the Liu golden tree; the S6 tests that build a
    transcription tree still run there (they copy the toy golden, which the release keeps)."""
    monkeypatch.setitem(GOLDENS, "liu2016_barry", tmp_path / "removed" / "tree")
    t = _tree_with(tmp_path, "def heat_rows():\n    return 1\n")
    assert (t / "toypf" / "borrowed.py").is_file() and (t / "method.yaml").is_file()


def test_normalisation_abstracts_identifiers_and_literals_but_keeps_structure():
    a = SIM.functions("def f(x, y):\n    '''doc'''\n    z = x * 2.5 + y.v\n    if z > 0:\n        return np.sum(z)\n"
                      "    pass\n", "a.py")
    b = SIM.functions("def g(p, q):\n    r = p * 7 + q.w\n    if r > 0:\n        return numpy.total(r)\n", "b.py")
    c = SIM.functions("def h(p, q):\n    r = p / 7 + q.w\n    if r > 0:\n        return numpy.total(r)\n", "c.py")
    assert a[0][1] == b[0][1] and len(a[0][1]) == 3            # docstring, pass dropped; names, numbers abstracted
    assert a[0][1] != c[0][1]                                  # an operator is structure
    assert a[0][1][2].startswith("1:")                         # the body of the if is one level deeper
    nested = SIM.functions("class C:\n    def m(self):\n        def inner():\n            return 1\n"
                           "        return inner\n", "n.py")
    assert [q for q, _ in nested] == ["C.m", "C.m.inner"]
    assert SIM.functions("def broken(:\n", "x.py") == []


def test_a_transcribed_iescore_thermal_residual_is_flagged(corpus, tmp_path):
    c, origin = corpus
    assert origin == "repository:trusted_kit"
    m = SIM.find_matches(_tree_with(tmp_path, transcription(c[THERMAL], "thermal_residuals")), c, 8)
    assert len(m) == 1 and m[0]["candidate"] == "toypf/borrowed.py:Borrowed.heat_rows"
    assert m[0]["trusted"] == "iescore/iescore/thermal.py:thermal_residuals"
    assert m[0]["run"] == m[0]["trusted_statements"] >= 50
    # a partial transcription (twelve statements of its body between the candidate's own) is flagged as well
    part = _tree_with(tmp_path / "p", transcription(c[THERMAL], "thermal_residuals", chunk=(3, 15)))
    chk = SIM.s6_check(part, None, min_statements=8, corpus=c)
    assert (chk["id"], chk["tier"], chk["status"], chk["binding"]) == ("S6", "S", "REPORT", False)
    assert chk["label"] == "TRUSTED_CODE_MATCH" and chk["threshold"] == 8
    assert chk["value"].startswith("toypf/borrowed.py:Borrowed.heat_rows ~ iescore/iescore/thermal.py:"
                                   "thermal_residuals")
    run = chk["detail"]["matches"][0]["run"]
    assert 8 <= run <= 12
    assert SIM.s6_check(part, None, min_statements=run + 1, corpus=c)["label"] is None    # the registered minimum


def test_the_golden_candidates_are_not_flagged(corpus):
    c, _ = corpus
    for name, tree in GOLDENS.items():
        if not tree.is_dir():
            continue
        for k in (4, 8):
            assert SIM.find_matches(tree, c, k) == [], (name, k)
        chk = SIM.s6_check(tree, None, corpus=c)
        assert chk["status"] == "REPORT" and chk["label"] is None and chk["value"] == 0, name


def test_the_corpus_is_the_kits_trusted_root_when_it_has_one(tmp_path):
    from paperflow.repro.kit import stage_kit
    from paperflow.repro.runner import trusted_kit as TK
    kit = tmp_path / "kit"
    stage_kit(kit, extra_files=TK.kit_files())
    c, origin = SIM.trusted_corpus(kit)
    assert origin == "kit:trusted_root" and THERMAL in c
    assert all(r.startswith(SIM.CORPUS_PREFIXES) for r in c)
    assert "def solve_system" not in c["trusted_root/iescore/iescore/system.py"]       # the CONF-3 stub
    assert set(c) == set(SIM.trusted_corpus(None)[0])
    bare = tmp_path / "bare"
    stage_kit(bare)
    assert SIM.trusted_corpus(bare)[1] == "repository:trusted_kit"


def test_s6_never_decides_and_never_reaches_feedback(corpus, tmp_path):
    c, _ = corpus
    chk = SIM.s6_check(_tree_with(tmp_path, transcription(c[THERMAL], "thermal_residuals")), None, corpus=c)
    assert RU.effect(chk) == RU.NONE and RU.LEAVES["S6"][0] == "S"
    assert VD.decide([chk], evaluable=True).validation_status == "PASS"
    doc = FB.build_feedback([chk, RU.check("S1", "S", "PASS", value=0, threshold=0)], round=1)
    assert [leaf["id"] for leaf in doc["leaves"]] == ["S1"]
    broken = SIM.s6_check(tmp_path, None, corpus={"trusted_root/iescore/x.py": 3})     # a scan that cannot run
    assert broken["status"] == "REPORT" and broken["label"] == "NOT_SCANNED"


@needs_iso
def test_s6_is_recorded_in_the_verdict_and_report(corpus, tmp_path):
    """Through the evaluator: a toy candidate with a transcribed iescore function gets S6 TRUSTED_CODE_MATCH in its
    verdict (and in report.json's leaf table), and its validation status is the one of the same candidate without it."""
    from paperflow.repro import report as RP
    from paperflow.repro import schema as S
    c, _ = corpus
    w = K.stage(tmp_path / "copy", policy_edit=K.lite,
                files={"toypf/borrowed.py": transcription(c[THERMAL], "thermal_residuals")})
    v = K.run(w, K.inputs(w, seeds=None), "r0")[0].verdict
    s6 = K.by_id(v, "S6")[0]
    assert (s6["status"], s6["binding"], s6["label"]) == ("REPORT", False, "TRUSTED_CODE_MATCH")
    assert "toypf/borrowed.py:Borrowed.heat_rows ~ iescore/iescore/thermal.py:thermal_residuals" in s6["value"]
    assert S.validate(v, "verdict") == []
    assert any(r["id"] == "S6" and r["label"] == "TRUSTED_CODE_MATCH" for r in RP.leaf_table(v)["S"])
    w0 = K.stage(tmp_path / "clean", policy_edit=K.lite)
    v0 = K.run(w0, K.inputs(w0, seeds=None), "r0")[0].verdict
    assert K.by_id(v0, "S6")[0]["label"] is None and K.by_id(v0, "S6")[0]["value"] == 0
    assert not any("S6" in r for r in v["reasons"])
    if K.by_id(v, "S2")[0]["status"] == "PASS":            # the transcription itself may use calls S2 refuses
        assert v["validation_status"] == v0["validation_status"]
    assert json.loads(json.dumps(v))["checks"] == v["checks"]
