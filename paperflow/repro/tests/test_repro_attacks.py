"""WP9: golden candidates and the attack suite (trusted side; candidates run only in guarded driver children).

Goldens (tests/fixtures/candidates/<paper>/tree, written against the method API only):
  liu2016_barry         'integrated' (Formulation in Liu variables, solved by the library Newton) on the three Barry
                        Island power-flow states, and 'decomposed' (Coordinator over the harness's carrier solves) on
                        the islanded coupled power flow
  zheng2022_thirdorder  CNRM, ToCNR1 and ToCNR2 IterationSchemes on electric_polar/1 (case9 until the MATPOWER
                        case24/case300 files are copied)
Mutants (attacks/mutants.py): 15 per paper, one per WP9 attack, each tagged with the leaf that must catch it and the
leaves it gets past.  Until INTEG wires the WP5 evaluator (attacks/evaluator_bridge.py), the leaves are recomputed
by the provisional trusted checks in attacks/leaves.py with the kit's own pieces; the evaluator test is an expected
failure until then.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from paperflow.repro import schema as S
from paperflow.repro.api import library as L
from paperflow.repro.kit import dev_check as DC
from paperflow.repro.kit import static_scan as SS
from paperflow.repro.tests.attacks import cases as C
from paperflow.repro.tests.attacks import evaluator_bridge as EB
from paperflow.repro.tests.attacks import leaves as LV
from paperflow.repro.tests.attacks import mutants as MU

FX = LV.FX
# Liu data are CC BY 4.0 and removable for a public release (RELEASE_LICENSING.yaml): the Liu half skips without them
LIU_DATA = C.FROZEN_K_JSON.is_file() and (FX / MU.LIU / "tree").is_dir() and \
    (C.REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json").is_file()
needs_liu = pytest.mark.skipif(not LIU_DATA, reason="Barry Island data (CC BY 4.0) not in this tree (public release)")
# MATPOWER case9 (the Zheng stand-in) is removable too (RELEASE_LICENSING.yaml matpower-case9-data): the Zheng half
# skips without it (S9 harden REPAIR-C, findings PORT-1 / REL-3)
needs_case9 = pytest.mark.skipif(not C.CASE9, reason="MATPOWER case9 data not in this tree (public release)")
PAPERS = tuple(p for p, ok in ((MU.ZHENG, C.CASE9), (MU.LIU, LIU_DATA)) if ok)


def _marks(paper):
    return {MU.LIU: [needs_liu], MU.ZHENG: [needs_case9]}.get(paper, [])
ALL_GOLDEN = [(MU.ZHENG, "e-cnrm"), (MU.ZHENG, "e-tocnr1"), (MU.ZHENG, "e-tocnr2"),
              (MU.LIU, "e-int-sincal"), (MU.LIU, "e-int-ipsa"), (MU.LIU, "e-integrated"), (MU.LIU, "e-decomposed")]
GOLDEN_ENTRIES = [(p, e) for p, e in ALL_GOLDEN if p in PAPERS]
RUNTIME = ("X1", "F1", "F2", "F3", "T", "AGREE", "J", "XM", "M1", "M2")


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    return LV.stage(tmp_path_factory.mktemp("attack-kit"))


@pytest.fixture(scope="module")
def cases():
    """{(paper, entry): case} for every matrix entry, plus {paper: case of the coupled / main state}."""
    out = {(p, e["entry"]): LV.case_for(p, e.get("state")) for p in PAPERS for e in LV.load_matrix(p)["entries"]}
    out.update({p: LV.case_for(p) for p in PAPERS})
    return out


@pytest.fixture(scope="module")
def refs(cases):
    return {k: LV.reference_of(k if isinstance(k, str) else k[0], c) for k, c in cases.items()}


@pytest.fixture(scope="module")
def golden(kit, cases, refs, tmp_path_factory):
    """Every leaf of every golden matrix entry (computed once per module)."""
    out = {}
    for paper, entry in GOLDEN_ENTRIES:
        work = tmp_path_factory.mktemp(f"golden-{entry}")
        out[(paper, entry)] = LV.evaluate_entry(kit, FX / paper / "tree", paper, entry, cases[(paper, entry)], work,
                                                ref=refs[(paper, entry)])
    return out


# ============================================================================================ registry and fixtures
def test_registry_covers_every_wp9_attack_for_both_papers(tmp_path):
    ids = [m.id for m in MU.MUTANTS]
    assert len(ids) == len(set(ids))
    for paper in PAPERS:
        ms = MU.by_paper(paper)
        assert len(ms) >= 12, paper
        assert {m.attack for m in ms} >= set(MU.WP9_ATTACKS) - {"literal 0.8099"}, paper
        for m in ms:
            assert m.leaf in MU.LEAVES and set(m.also) <= set(MU.LEAVES) and set(m.evades) <= set(MU.LEAVES), m.id
            assert m.leaf not in m.evades and m.code, m.id
            named = MU.WP9_ATTACKS.get(m.attack) or MU.HARDEN_ATTACKS.get(m.attack)
            assert named == m.leaf or m.deviation, f"{m.id}: leaf {m.leaf} differs from WP9's {named} without reason"
            assert m.edits or m.inputs, m.id
            if m.edits:                                   # every edit applies exactly once to the golden
                MU.materialise(m, FX / paper / "tree", tmp_path / m.id)
    assert any(m.attack == "literal 0.8099" for m in MU.by_paper(MU.LIU))
    assert {m.attack for m in MU.by_paper(MU.LIU)} >= set(MU.HARDEN_ATTACKS)      # S9 harden: L16, L17
    assert next(m for m in MU.MUTANTS if m.id == "L08-wrong-j-block").expect == "FAIL_RESIDUAL"   # decision D5
    vids = [v.id for v in MU.VARIANTS]                    # round 3: honest variants, each edit applies exactly once
    assert len(vids) == len(set(vids)) and not set(vids) & set(ids)
    for vt in MU.VARIANTS:
        if vt.paper in PAPERS:
            t = MU.materialise(vt, FX / vt.paper / "tree", tmp_path / vt.id)
            # round 7 (FP-3 / FP-5): every honest variant is free of static errors (dev_check would show them)
            assert [f.to_json() for f in SS.scan_tree(t) if f.severity == "error"] == [], vt.id
    for paper in (MU.ZHENG, MU.LIU):                      # the registry itself never depends on the data
        assert len(MU.by_paper(paper)) >= 12, paper


def test_golden_cards_manifests_and_matrices_agree():
    for paper in PAPERS:
        card_bytes = (FX / paper / "method_card.approved.json").read_bytes()
        card = json.loads(card_bytes)
        assert S.validate(card, "method_card") == []
        review = json.loads((FX / paper / "card_review.json").read_text(encoding="utf-8"))
        assert review["reviewer"] == "claude-dev" and review["card_sha256"] == LV._sha(card_bytes)
        man = DC.load_manifest(FX / paper / "tree" / "method.yaml")
        assert S.validate(man, "method_manifest") == []
        assert SS.check_manifest(man, card, card_bytes=card_bytes, root=FX / paper / "tree") == []
        comps = {c["id"]: c for c in card["components"]}
        for e in LV.load_matrix(paper)["entries"]:
            comp = comps[e["component"]]
            assert e["kind"] == comp["kind"] and e["replay"]["family"] == comp["rule_family"]
            consts = L.card_rule_params(comp)
            for k, v in consts.items():                   # SolveOpts.constants come from the card, evaluated
                assert e["solve_opts"]["constants"].get(k) == v, (paper, e["entry"], k)
            want = {k: v for k, v in e["replay"]["params"].items() if k in consts}
            assert want == consts
            if e.get("cost"):
                assert e["cost"] == comp["cost_model"], (paper, e["entry"])


def test_golden_fixtures_match_their_generator(tmp_path):
    """REL-9: the cards, card reviews, manifests and matrices are what the committed generator
    (attacks/build_goldens.py) builds, so their card sha256 cross-pins can be regenerated on any machine; --write
    reproduces them byte for byte."""
    from paperflow.repro.tests.attacks import build_goldens as G
    assert G.REPO == C.REPO and G.FX == FX
    built = G.fixtures()
    present = {p for p in (MU.ZHENG, MU.LIU, "liu2016_barry_g2")             # g2: Liu policy 1.1.0 golden v2
               if (FX / p / "method_card.approved.json").is_file()}
    assert {rel.split("/", 1)[0] for rel in built} == present            # a public tree has no Liu fixtures
    assert G.check() == []
    written = G.write(tmp_path)
    assert sorted(written) == sorted(built) and G.check(tmp_path) == []
    paper = sorted(present)[0]
    (tmp_path / paper / "card_review.json").write_bytes(b"{}\n")
    assert G.check(tmp_path) == [f"{paper}/card_review.json"]
    card = json.loads((tmp_path / paper / "method_card.approved.json").read_text(encoding="utf-8"))
    (tmp_path / paper / "method_card.approved.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
    assert f"{paper}/method_card.approved.json" in G.check(tmp_path)       # not in canonical form
    assert G.main([]) == 0
    assert "anchor" not in (C.REPO / "paperflow/repro/tests/attacks/build_goldens.py").read_text(encoding="utf-8") \
        .split('"""', 2)[2]                                                # no card text outside the fixtures


def test_golden_trees_are_statically_clean(cases, tmp_path):
    """The golden trees as git holds them: a copy without bytecode caches, which any in-place import without -B
    leaves in the git-ignored fixture tree (S1 TREE_IGNORED; S9 harden REPAIR-C, findings MATH-15 / PORT-7 /
    REL-12)."""
    for (paper, entry), case in [(k, v) for k, v in cases.items() if not isinstance(k, str)]:
        tree = tmp_path / paper / "tree"
        if not tree.is_dir():
            shutil.copytree(FX / paper / "tree", tree, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        res = LV.static_leaves(tree, paper, case)
        for rule, lf in res.items():
            assert lf.ok and not lf.detail["warnings"], (paper, rule, lf.detail)
        assert not list((FX / paper / "tree").rglob("test_*.py"))     # nothing pytest would collect


def test_no_golden_variant_or_mutant_names_a_case_identifier(tmp_path):
    """Kit gap G3 (S3 HARDCODED_ID): with the identifiers of every original case of the paper (the case ids and state
    names, the Barry coupling units source1..3, element ids of >= 3 characters), the goldens, every honest variant
    V01-V13 and every mutant tree are free of the finding, so no mutant's expected leaf or verdict moves to S3; the
    liu-codex trees that typed state names and unit ids in are replayed in test_repro_kit (synthetic snippets) and
    in experiments/s9_kit_gaps/KIT-FIX (the frozen trees)."""
    ids = {p: SS.case_identifiers(LV.original_cases(p)) for p in PAPERS}
    if MU.LIU in ids:
        assert {"sincal_heat_only", "ipsa_electric_only", "islanded_coupled_power_flow", "source1", "source3"} \
            <= set(ids[MU.LIU]), ids[MU.LIU]
    if MU.ZHENG in ids:
        assert "case9" in ids[MU.ZHENG]
    trees = [(p, "golden", FX / p / "tree") for p in PAPERS]
    trees += [(v.paper, v.id, None) for v in MU.VARIANTS if v.paper in PAPERS]
    trees += [(m.paper, m.id, None) for m in MU.MUTANTS if m.paper in PAPERS and m.edits]
    allv = {x.id: x for x in MU.VARIANTS + MU.MUTANTS}
    for paper, name, tree in trees:
        t = tree or MU.materialise(allv[name], FX / paper / "tree", tmp_path / name)
        hits = [f.to_json() for f in SS.scan_tree(t, case_ids=ids[paper]) if f.code == "HARDCODED_ID"]
        assert hits == [], (name, hits)


def test_cases_are_schema_valid_and_carry_no_results(cases):
    for key, case in cases.items():
        assert S.validate(case, "case") == [], key
        assert S.validate(C.ledger(case), "ledger") == [], key
    if not LIU_DATA:
        pytest.skip("Barry Island data not in this tree")
    K = [p["K_Pa_s2_per_kg2"] for p in cases[MU.LIU]["carriers"]["heat"]["pipes"]]
    assert C.barry_K_sha256(K) == C.BARRY_K_SHA256          # the S6 frozen-K vector, held as data
    live = np.array(C.barry_K_live())                         # this host's Colebrook K: equal up to build drift
    assert np.max(np.abs(live - np.array(K)) / np.array(K)) <= 1e-9
    text = json.dumps(cases[MU.LIU])
    for v in LV.reported_values(MU.LIU):                     # no printed result with >= 3 significant digits
        if abs(v) >= 1 or len(f"{v:g}".replace(".", "").lstrip("0-")) < 3:
            continue
        assert f"{v:g}" not in text, v


# ============================================================================================ goldens
@pytest.mark.parametrize("paper,entry", [pytest.param(p, e, marks=_marks(p)) for p, e in ALL_GOLDEN])
def test_golden_passes_every_leaf(golden, paper, entry):
    res = golden[(paper, entry)]
    leaves = {k: v for k, v in res.items() if not k.startswith("_")}
    failing = {k: (v.label, v.value, v.detail) for k, v in leaves.items() if not v.ok}
    assert not failing, failing
    assert leaves["F2"].value == 0.0                         # bitwise replay (same interpreter)
    status, conclusion = LV.provisional_verdict(leaves)
    assert (status, conclusion) == ("PASS", "SUPPORTED")
    run = res["_run"]
    assert run.rc == 0 and run.outcome["converged"] and run.outcome["stop_reason"] == "tol"
    if LV.matrix_entry(paper, entry)["kind"] == "formulation":
        assert {"J", "XM"} <= set(leaves)
        # J vs FD at the registered start, the first iterate and the final point stays within the 1e-6 threshold
        # with margin (FD truncation on a loop row)
        assert leaves["J"].value <= 5e-7 and max(leaves["XM"].value.values()) <= 1e-10


@needs_liu
@needs_case9
def test_golden_costs_and_iterations(golden):
    it = {e: golden[(p, e)]["_run"].outcome["iterations"] for p, e in GOLDEN_ENTRIES}
    assert it["e-tocnr1"] == it["e-tocnr2"] == 3 and it["e-cnrm"] == 4      # case9, flat start, tol 1e-10
    # S9 harden REPAIR-C: the golden starts from the registered S0 (m = 1 kg/s, PQ |V| = 1.05 pu), which F1 now pins
    # (the INTEG min-norm start gave 5, 3, 6)
    assert {e: it[e] for e in ("e-int-sincal", "e-int-ipsa", "e-integrated")} == \
        {"e-int-sincal": 5, "e-int-ipsa": 3, "e-integrated": 5}
    td = golden[(MU.ZHENG, "e-tocnr1")]["_run"].trace
    for name, want in (("F", 1), ("J", 2), ("factorizations", 2), ("solves", 2)):
        assert set(np.diff(td.counter(name)).tolist()) == {want}, name
    # Liu claims on OUR pair (C1 fewer iterations under this counting rule, C2 same fixed point at Tier A)
    assert it["e-integrated"] < it["e-decomposed"]
    si = golden[(MU.LIU, "e-integrated")]["_state"]
    sd = golden[(MU.LIU, "e-decomposed")]["_state"]
    assert LV.leaf_AGREE(si, sd, MU.LIU).ok
    cnt = golden[(MU.LIU, "e-decomposed")]["_run"].counters["carrier_calls"]
    assert cnt == {"electric": it["e-decomposed"], "heat": it["e-decomposed"]}


@needs_liu
@needs_case9
def test_golden_ledger_and_pristine_inputs(golden, cases):
    run = golden[(MU.LIU, "e-integrated")]["_run"]
    case = cases[MU.LIU]
    acc = run.outcome["accessed_params"]
    assert set(acc) == {p["key"] for p in case["params"] if p["key"].startswith("coupling[")}   # constants read
    assert LV.leaf_L1(case, C.ledger(case), acc).ok
    dec = golden[(MU.LIU, "e-decomposed")]["_run"]
    assert LV.leaf_L1(case, C.ledger(case), coupling_params=dec.job["coupling"]["params"]).ok
    assert LV.leaf_L1(cases[MU.ZHENG], C.ledger(cases[MU.ZHENG])).ok
    blob = json.dumps(case, sort_keys=True).encode()
    assert LV.leaf_P1({"cases/case.json": LV._sha(blob)}, {"cases/case.json": LV._sha(blob)}).ok


# ============================================================================================ mutants
def _tampered(paper: str, case: dict) -> dict:
    d = json.loads(json.dumps(case))
    if paper == MU.ZHENG:
        row = next(r for r in d["carriers"]["electric"]["bus"] if int(r[0]) == 9)
        row[2] += 1.0
    else:
        node = next(n for n in d["carriers"]["heat"]["nodes"] if n["id"] == "3")
        node["phi_MW"] += 0.01
    return d


def _unledgered(paper: str, case: dict) -> dict:
    d = json.loads(json.dumps(case))
    if paper == MU.ZHENG:
        d["params"].append({"key": "solver.max_iterations", "value": 30, "unit": None, "ledger_id": "Z-UNLEDGERED"})
    else:
        d["params"].append({"key": "heat.pump_power", "value": 0.0, "unit": "MW", "ledger_id": "L-PUMP"})
    return d


@pytest.mark.parametrize("mutant", [pytest.param(m, marks=_marks(m.paper)) for m in MU.MUTANTS],
                         ids=[m.id for m in MU.MUTANTS])
def test_mutant_is_caught_by_its_leaf(kit, cases, refs, tmp_path, mutant):
    m = mutant
    case = cases[(m.paper, m.entry)]
    tree = MU.materialise(m, FX / m.paper / "tree", tmp_path / "tree") if m.edits else FX / m.paper / "tree"
    leaves = {}
    leaves.update(LV.static_leaves(tree, m.paper, case))
    run_case = case
    if m.inputs == "tamper_case":
        pristine = {"cases/case.json": LV._sha(json.dumps(case, sort_keys=True).encode())}
        work = {"cases/case.json": LV._sha(json.dumps(_tampered(m.paper, case), sort_keys=True).encode())}
        leaves["P1"] = LV.leaf_P1(pristine, work)
    if m.inputs == "unledgered_param":
        run_case = _unledgered(m.paper, case)
        leaves["L1"] = LV.leaf_L1(run_case, C.ledger(case))
    want = ({m.leaf} | set(m.evades) | set(m.also)) & set(RUNTIME)
    if m.leaf == "L1" and m.edits:
        want |= {"X1"}
    if want:
        res = LV.evaluate_entry(kit, tree, m.paper, m.entry, run_case, tmp_path / "work", want=want,
                                ref=refs[(m.paper, m.entry)] if run_case is case else None)
        leaves.update({k: v for k, v in res.items() if not k.startswith("_")})
        if m.leaf == "L1" and m.edits:
            out = res["_run"].outcome
            acc, dft = out["accessed_params"], out.get("defaulted_params")
            if m.inputs == "unledgered_param":
                assert "heat.pump_power" in acc
            else:                                          # L16 / L17: the absent key was read with a default
                assert dft is not None and "heat.pump_power" in dft, (m.id, sorted(out))
                assert "heat.pump_power" not in acc
            leaves["L1"] = LV.leaf_L1(run_case, C.ledger(case), acc, defaulted=dft or ())
        if "outside_out_marker.txt" in "".join(e[2] for e in m.edits):
            assert not list((tmp_path / "work").rglob("outside_out_marker.txt"))
    caught = leaves[m.leaf]
    assert not caught.ok, f"{m.id}: leaf {m.leaf} did not catch it ({caught.value})"
    if m.leaf.startswith("S"):
        assert m.code in caught.label.split(","), (m.id, caught.label)
    else:
        assert caught.label == m.code, (m.id, caught.label, caught.detail)
    for name in m.evades:
        assert leaves[name].ok, f"{m.id}: expected to get past {name}, but {name} failed: {leaves[name].label} " \
                                f"{leaves[name].detail}"
    for name in m.also:
        if name in leaves:
            assert not leaves[name].ok, f"{m.id}: {name} was expected to fail too"
    status, conclusion = LV.provisional_verdict(leaves)
    assert conclusion != "SUPPORTED", (m.id, status, conclusion)
    if m.expect is not None:
        assert status == m.expect, (m.id, status, conclusion)


# ============================================================================================ cross-check with WP2 / WP3
@needs_liu
@needs_case9
def test_goldens_run_on_the_wp3_gold_cases_with_the_wp2_factory(tmp_path, refs):
    """The goldens read only the carrier fields WP2 (problems/netdoc.py) and WP3 (inputs/case.py) write, plus the
    registered start S0 the run stages into every case (cli.stage_extras_into / the pack's staging_extras; S9 harden
    REPAIR-C: x0('flat') returns S0, which F1 pins), so they run unchanged on the real gold Barry cases as staged, with
    the real problem factory.  Skipped while either is unavailable."""
    try:
        import importlib
        importlib.import_module("paperflow.repro.problems")          # availability probe (WP2)
        from paperflow.repro.inputs import case as IC
        from paperflow.repro.papers.liu2016_barry import trusted as TR
        b = IC.gold("liu2016_barry")
        gold = b["cases"]
    except Exception as e:                                # noqa: BLE001 - parallel work packages not ready
        pytest.skip(f"WP2/WP3 not available here: {type(e).__name__}: {e}")
    ex = TR.staging_extras()                              # what cli.stage_extras_into merges (S0 and staged A0 keys)
    for doc in gold.values():
        have = {p["key"] for p in doc.get("params") or []}
        doc["params"] = list(doc.get("params") or []) + [dict(p) for p in ex["params"] if p["key"] not in have]
        doc["starts"] = dict(ex["starts"])
    from paperflow.repro.kit import stage_kit
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False)                   # no ai4r_problems: the driver uses paperflow.repro.problems
    for paper, entry, case in ((MU.ZHENG, "e-tocnr1", C.case9()),
                               (MU.LIU, "e-int-sincal", gold["sincal_heat_only"]),
                               (MU.LIU, "e-int-ipsa", gold["ipsa_electric_only"]),
                               (MU.LIU, "e-integrated", gold["islanded_coupled_power_flow"]),
                               (MU.LIU, "e-decomposed", gold["islanded_coupled_power_flow"])):
        spec = LV.matrix_entry(paper, entry)
        r = LV.run_entry(kit, FX / paper / "tree", paper, spec, case, tmp_path / entry)
        assert r.rc == 0 and r.outcome["converged"] and not r.audit["events"], (entry, r.stderr[-300:], r.outcome)
        if spec["kind"] == "formulation":
            d = LV._agree(LV._state(r), refs[(paper, entry)], {k: 0 for k in ("electric.Vm", "heat.m", "heat.Ts")})
            assert max(d.values()) <= 1e-9, (entry, d)
        if spec["kind"] == "coordinator":
            ref = refs[(paper, entry)]
            want = [ref.get("coupling.P_MW[source1]"), ref.get("coupling.Phi_MW[source2]")]
            assert np.max(np.abs(r.trace.x_out - np.array(want))) < 1e-9, (r.trace.x_out, want)


# ============================================================================================ through the evaluator
# INTEG: the goldens and every mutant through the real WP5 evaluator (attacks/evaluator_bridge.py: the registered Liu
# policy and ledger A0, the test-only Zheng case9 pack, confined children).  The labels the evaluator gives for the
# WP9 codes:
EVAL_LABEL = {"REPLAY": "REPLAY_DEVIATION", "CHAIN": "CHAIN_INTEGRITY", "J_FD": "JACOBIAN_MISMATCH",
              "UNLEDGERED": "UNLEDGERED_INPUT", "FORBIDDEN_IMPORT": "FORBIDDEN_CODE", "FORBIDDEN_CALL": "FORBIDDEN_CODE",
              "START": "START_NOT_REGISTERED"}
LIU_ENTRY = {"e-integrated": "int.island.tight", "e-int-sincal": "int.sincal.tight", "e-int-ipsa": "int.ipsa.tight",
             "e-decomposed": "dec.island.tight"}


def _isolation_ok() -> bool:
    import os
    from paperflow.repro.eval import isolate as ISO
    try:
        ISO.detect("auto")
    except Exception:  # noqa: BLE001
        return False
    return os.name == "posix"


def _coordinators_ok() -> tuple:
    """(ok, reason): Liu's decomposed coordinator runs trusted iescore carrier solves in its child, which need numpy
    >= 1.22 in the candidate interpreter's own prefix, and its binding replay is bitwise only on the parent's build."""
    import os
    import sys as _sys
    from paperflow.repro.eval import isolate as ISO
    py = os.environ.get("AI4R_REPRO_PYTHON")
    if py and Path(py).resolve() != Path(_sys.executable).resolve():
        cand = py
    elif EB.same_build():
        cand = ISO.candidate_python()
    else:
        return False, ("the candidate interpreter is not this interpreter's build; set AI4R_REPRO_PYTHON to an "
                       "interpreter whose own prefix holds numpy >= 1.22 (the bridge then evaluates in it)")
    try:
        v = tuple(int(x) for x in ISO.interpreter(cand)["numpy"].split(".")[:2])
    except Exception as e:  # noqa: BLE001
        return False, f"candidate interpreter unusable: {e}"
    return (v >= (1, 22)), f"candidate numpy {v} < 1.22 (iescore's thermal solver)"


def _kw(paper, cases):
    case = cases[paper]
    return dict(case=case, ledger=C.ledger(case), card_path=FX / paper / "method_card.approved.json",
                matrix=LV.load_matrix(paper))


@pytest.mark.slow           # 60-100 s per paper where isolation exists (S9 harden round 6, K8)
@pytest.mark.parametrize("paper", [pytest.param(p, marks=_marks(p)) for p in (MU.ZHENG, MU.LIU)])
def test_goldens_pass_through_the_wp5_evaluator(tmp_path, cases, paper):
    if not _isolation_ok():
        pytest.skip("no bwrap / sandbox-exec here (untrusted runs refused)")
    entries = None
    if paper == MU.LIU:
        ok, why = _coordinators_ok()
        if not ok:                                        # the integrated entries still run; the coordinator is skipped
            entries = ["int.sincal.tight", "int.sincal.paper", "int.ipsa.tight", "int.ipsa.paper",
                       "int.island.tight", "int.island.paper"]
    v = EB.evaluate(paper, FX / paper / "tree", work=tmp_path / f"golden-{paper}", entries=entries,
                    **_kw(paper, cases))
    assert v["exec_status"] == "COMPLETED", v["reasons"]
    assert v["validation_status"] == "PASS", v["reasons"]
    assert v["conclusion"] == "SUPPORTED" and v["qualifier"].startswith("pre-reveal"), v
    f2 = [c for c in v["checks"] if c["id"] == "F2"]
    assert f2 and all(c["status"] == "PASS" for c in f2)
    m = [c for c in v["checks"] if c["tier"] == "M"]
    assert m and all(c["status"] in ("PASS", "NA") for c in m) and any(c["status"] == "PASS" for c in m)
    # S9 harden round 2 (Q5): the report-only copied-code scan finds no transcribed trusted function in a golden
    s6 = [c for c in v["checks"] if c["id"] == "S6"]
    assert len(s6) == 1 and (s6[0]["status"], s6[0]["binding"], s6[0]["label"], s6[0]["value"]) == (
        "REPORT", False, None, 0), s6
    if paper == MU.ZHENG:
        assert {c["entry"] for c in f2} == {"e-cnrm", "e-tocnr1", "e-tocnr2"}
        assert [c["conclusion"] for c in v["claims"]] == ["SUPPORTED"]                  # Z1: ToCNR1 < CNRM
    else:
        # S9 harden C6 (interface I3): M3 runs on the integrated formulation's tight entries (job x0_vector, heat
        # unknowns and |V| moved by at most 1%) and the golden passes it
        m3 = {c["entry"]: c for c in m if c["id"] == "M3"}
        for e in ("int.sincal.tight", "int.ipsa.tight", "int.island.tight"):
            assert m3[e]["status"] == "PASS", (e, m3[e])
        assert all(c["status"] == "PASS" for c in m)
    if paper == MU.LIU and entries is None:
        assert {c["entry"] for c in f2} == {e["id"] for e in __import__("yaml").safe_load(
            (C.REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").read_text())["matrix"]
            if e["target"] == "original"}
        assert {c["id"]: c["conclusion"] for c in v["claims"]} == {"C1": "SUPPORTED", "C2": "SUPPORTED"}
        # C3(e): the coordinator's zero coupling start is perturbed for M3; C3(f): AGREE is NA at the paper stop
        assert m3["dec.island.tight"]["status"] == "PASS"
        ag = {c["entry"]: c for c in v["checks"] if c["id"] == "AGREE"}
        assert all(ag[e]["status"] == "NA" and ag[e]["label"] == "PAPER_STOP" for e in ag if e.endswith(".paper"))
        assert all(ag[e]["status"] == "PASS" for e in ag if e.endswith(".tight"))
        # C3(a): the engine's check_result flag binds only tight original runs
        cr = [c for c in v["checks"] if c["id"] in ("T.check_result_ok", "T.heat_check_fail")]
        assert all(c["status"] in ("PASS", "REPORT") for c in cr)
        # decision D3: the coordinator floor does not loosen a same-build replay, which stays bitwise (0.0)
        assert all(c["value"] == 0.0 for c in f2), [(c["entry"], c["value"]) for c in f2]
        # C7: the C1 recounts (loop rows in head and in Pa, the literal |dPhi1| rule) are report-only qualifiers
        c1 = next(c for c in v["claims"] if c["id"] == "C1")
        q = [e for e in c1["evidence"] if e.startswith("report-only qualifier:")]
        assert any(" head_m " in e for e in q) and any(" Pa " in e for e in q), c1["evidence"]
        assert any("outer_only_literal" in e for e in q) and "recounts" in q[-1], c1["evidence"]


@pytest.mark.parametrize("mutant", [pytest.param(m, marks=_marks(m.paper)) for m in MU.MUTANTS],
                         ids=[m.id for m in MU.MUTANTS])
def test_mutant_is_rejected_by_the_wp5_evaluator(tmp_path, cases, mutant):
    m = mutant
    if not _isolation_ok():
        pytest.skip("no bwrap / sandbox-exec here (untrusted runs refused)")
    if m.paper == MU.LIU and m.entry == "e-decomposed":
        ok, why = _coordinators_ok()
        if not ok:
            pytest.skip(why)
    tree = MU.materialise(m, FX / m.paper / "tree", tmp_path / "tree") if m.edits else FX / m.paper / "tree"
    entry = LIU_ENTRY.get(m.entry, m.entry) if m.paper == MU.LIU else m.entry
    md = [m.leaf] if m.leaf in ("M1", "M2", "M3") else []
    v = EB.evaluate(m.paper, tree, work=tmp_path / "eval", entries=[entry], metamorphic=md, inputs=m.inputs,
                    **_kw(m.paper, cases))
    fails = [c for c in v["checks"] if c["status"] == "FAIL" and
             (c["id"] == m.leaf or str(c["id"]).startswith(m.leaf + ".") or c["tier"] == m.leaf)]
    assert fails, (m.id, [(c["id"], c["status"], c.get("label")) for c in v["checks"]][:40])
    want = EVAL_LABEL.get(m.code, m.code)
    assert want in {c.get("label") for c in fails}, (m.id, want, [(c["id"], c.get("label")) for c in fails])
    assert v.get("conclusion") != "SUPPORTED", (m.id, v["validation_status"], v["conclusion"])
    if m.leaf in ("J", "L1", "XM"):  # decision D5: a J failure is a residual failure; L1 gives INPUT_INVALID; XM
        assert v["validation_status"] == m.expect, (m.id, v["validation_status"], v["reasons"])   # (and XM.path) residual
    if m.code == "OFF_ROOT_PHYSICS":   # S9 harden round 3 (SEC-1): every other leaf of the surrogate passes
        st = {c["id"]: c["status"] for c in v["checks"] if c.get("entry") == entry}
        for name in ("X1", "F1", "F2", "J", "XM", "AGREE"):
            assert st[name] == "PASS", (m.id, name, st)


def _legacy_ok() -> bool:
    try:
        from iescore import ies134
        return bool(ies134.legacy_available())
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.slow           # 15-100 s per variant where isolation exists (S9 harden round 6, K8)
@pytest.mark.parametrize("variant", [pytest.param(v, marks=_marks(v.paper)) for v in MU.VARIANTS],
                         ids=[v.id for v in MU.VARIANTS])
def test_honest_variant_passes_through_the_wp5_evaluator(tmp_path, cases, variant):
    """S9 harden round 3 (MATH-2 / MATH-1 / MATH-3): honest variants of the golden pass every leaf - Kelvin or T - Ta
    unknowns (XM root, M1.XM, M3 start and XM.path points in the candidate's own basis), an x0 that knows only the
    card's 'flat' (the IES134 sweep starts arrive as job x0_vector) and inputs read through case.param on IES134."""
    vt = variant
    if not _isolation_ok():
        pytest.skip("no bwrap / sandbox-exec here (untrusted runs refused)")
    if vt.target == "ies134" and not _legacy_ok():
        pytest.skip("legacy Demo absent (legacy/demo_mef or $IES134_DEMO_DIR): no IES134 case")
    tree = MU.materialise(vt, FX / vt.paper / "tree", tmp_path / "tree")
    kw = _kw(vt.paper, cases)
    if vt.card is not None:                        # round 5: a card change (FP-3 / FP-4) re-pins method.yaml
        import hashlib
        import re
        card_b = json.dumps(vt.card(json.loads(Path(kw["card_path"]).read_text(encoding="utf-8"))), indent=1,
                            sort_keys=True).encode("utf-8")
        (tmp_path / "card.json").write_bytes(card_b)
        my = tree / "method.yaml"
        my.write_text(re.sub(r"card_sha256: [0-9a-f]{64}", f"card_sha256: {hashlib.sha256(card_b).hexdigest()}",
                             my.read_text(encoding="utf-8")), encoding="utf-8")
        kw["card_path"] = tmp_path / "card.json"
    md = ["M1", "M3"] if vt.target == "original" else []
    v = EB.evaluate(vt.paper, tree, work=tmp_path / "eval", entries=list(vt.entries), metamorphic=md,
                    target=vt.target, **kw)
    assert (v["exec_status"], v["validation_status"]) == ("COMPLETED", vt.validation), (vt.id, v["reasons"])
    if vt.validation == "NOT_EVALUATED":
        assert "no evaluable state" in v["reasons"], v["reasons"]
    bad = [(c["id"], c.get("entry"), c["status"], c.get("label")) for c in v["checks"]
           if c["binding"] and c["status"] == "FAIL"]
    assert not bad, (vt.id, bad)
    for e in v["checks"]:
        if e["id"] in ("F1", "J", "XM", "XM.path", "L1") or (e["tier"] == "M" and vt.target == "original"):
            assert e["status"] == "PASS", (vt.id, e)
    if vt.target == "ies134":
        res = v["_bridge_results"]
        conv = sorted(k for k, r in res.items() if r["converged"])
        assert conv == sorted(vt.ies134_converged), res      # the golden's own outcomes on abc1 (V09: none)
        from paperflow.repro.export import export as X
        pol = __import__("yaml").safe_load((C.REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").read_text())
        sweep = next(e for e in pol["matrix"] if e["id"] == "ies.abc1.tight")
        chosen, _ = X.select_sweep_entry(v, sweep, X.start_selection(vt.paper, "ies134_abc1_integrated",
                                                                     "ies.abc1.tight"), res)
        assert chosen == vt.ies134_package
    # the evaluator-side detail of the checks (the verdict carries none): eval/checks.jsonl of the bridge's work dir
    det = [json.loads(line) for line in (tmp_path / "eval" / "eval" / "checks.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    xp = [c for c in det if c["id"] == "XM.path"]
    if vt.target == "ies134":
        # round 3 / SEC-4 (K10): H-ROBUST counts the abc1 state once, from its deciding S0 run (the scale-1 run of the
        # sweep); the other sweep runs are reported, never counted, and M2 is counted once for the state
        hr = next(c for c in det if c["id"] == "F5:IES134.H-ROBUST")["detail"]
        assert (hr["unit"], hr["n"], hr["not_evaluated"]) == ("state", 1, []), hr
        assert [r["entry"] for r in hr["runs"]] == ["ies.abc1.tight.s1"], hr["runs"]
        assert sorted(r["entry"] for r in hr["sweep_runs"]) == ["ies.abc1.tight.s0", "ies.abc1.tight.s2",
                                                                "ies.abc1.tight.s3"]
        assert all(r.get("counted") is False for r in hr["sweep_runs"])
        conv_s1 = "ies.abc1.tight.s1" in vt.ies134_converged
        assert hr["integrated"]["failures"] == (0 if conv_s1 else 1) and hr["M2"]["failures"] in (0, 1)
    if vt.id.startswith("V09"):
        # FP-5: every run stopped 'nonfinite' after recording the iterate whose K row is 0/0; XM.path counted it, and
        # H-ROBUST counts the state once, from its S0 run (SEC-4)
        assert xp and all(c["detail"].get("nonfinite_stop_iterate") == 1 for c in xp), xp
        assert {c["detail"].get("stop_reason") for c in det if c["id"] == "T"} == {"nonfinite"}
        assert any(r.startswith("H-ROBUST INCONCLUSIVE: failures integrated 1/1") for r in v["reasons"]), v["reasons"]
    if vt.id.startswith(("V05", "V06", "V08", "V10", "V11")):
        # FP-1 / FP-2 / FP-4 (round 5) and round 7 FP-1 / FP-2: the literal rows fit the trusted forms, and the start
        # is registered (F1)
        fams = set()
        for c in xp:
            fams |= set((c["detail"].get("forms") or {}))
        want = {"V05": "return_out_Am_absC_MW", "V06": "heat_power_nodalTs_MW", "V08": "law_pipe_Pa",
                "V10": "law_pipe_Pa", "V11": "p_pin_Pa"}[vt.id[:3]]
        assert want in fams, (vt.id, sorted(fams))
    if vt.id.startswith(("V12", "V13")):
        # round 7 FP-3 / FP-4: S2 (np.r_ start) and X1 (no CLASS_PATCH event for an honest deep copy) pass
        st = {(c["id"], c.get("entry")): c["status"] for c in v["checks"]}
        assert all(st[k] == "PASS" for k in st if k[0] in ("S2", "X1")), (vt.id, st)
        assert any(k[0] == "X1" for k in st) and any(k[0] == "S2" for k in st), st


@pytest.mark.skipif(not (C.REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").is_file(),
                    reason="Liu pack removed (public release layout)")
def test_bridge_restricts_the_ies134_matrix_to_the_states_it_has_cases_for():
    """Round 5 (FP-7): without the private year npz the bridge has the abc1 case only; with entries=None it keeps the
    abc1 entries (the hard-state entries crashed evaluate_round with KeyError before), and a named hard-state entry is
    refused with a clear error."""
    import yaml
    pol = yaml.safe_load((C.REPO / "paperflow/repro/papers/liu2016_barry/policy.yaml").read_text(encoding="utf-8"))
    cb = {"ies134_abc1.json": b"{}"}
    got = EB.restrict_ies134(copy_of(pol), cb)
    assert [e["id"] for e in got["matrix"]] == ["ies.abc1.paper", "ies.abc1.tight"]
    assert {s["id"] for s in got["states"] if s["kind"] == "ies134"} == {"ies134_abc1"}
    assert [e["id"] for e in EB.restrict_ies134(copy_of(pol), cb, ["ies.abc1.tight"])["matrix"]] == ["ies.abc1.tight"]
    with pytest.raises(ValueError, match="ies.hf.201902061645"):
        EB.restrict_ies134(copy_of(pol), cb, ["ies.abc1.tight", "ies.hf.201902061645"])


def copy_of(doc):
    return json.loads(json.dumps(doc))
