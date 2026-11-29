"""WP0: the S9 JSON schemas, their validator and the frozen session prompts.

Each schema validates its good fixture and rejects every planted bad one (at least four per schema) for the intended
reason; jsonschema (when installed) agrees.  The prompts are frozen (prompts.sha256 pinned here) and hold no paper
numbers.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from paperflow.repro import prompts as P
from paperflow.repro import schema as S
from paperflow.repro.api import library as L
from paperflow.repro.api import opts as O
from paperflow.repro.kit import cardcheck as C
from paperflow.repro.schema import validator as V
from paperflow.repro.schema import vocab

FX = Path(__file__).resolve().parent / "fixtures" / "schema"
PROMPTS_SHA256_PIN = "7195b571f7ce32397ba697ec679b617cf6575064e3e9ac66c6dfaa23f142c488"

try:
    import jsonschema
except ImportError:                                     # pragma: no cover - not installed on every server env
    jsonschema = None


def _load(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


def apply_ops(doc, ops):
    d = copy.deepcopy(doc)
    for op, path, *val in ops:
        node = d
        for p in path[:-1]:
            node = node[p]
        if op == "set":
            node[path[-1]] = val[0]
        elif op == "del":
            del node[path[-1]]
        elif op == "append":
            node[path[-1]].append(val[0])
        else:                                           # pragma: no cover
            raise ValueError(op)
    return d


def _bad_cases():
    out = []
    for name in sorted(S.SCHEMAS):
        for case in _load(f"{name}.bad.json"):
            out.append(pytest.param(name, case, id=f"{name}:{case['id']}"))
    return out


# ============================================================================================ schemas
def test_every_schema_is_registered_with_its_identifier():
    assert set(S.SCHEMAS) == {"method_card", "method_manifest", "ledger", "fills", "case", "policy", "job", "trace",
                              "verdict", "status"}
    for name, (fname, sid) in S.SCHEMAS.items():
        s = S.load(name)
        assert (S.HERE / fname).is_file()
        if name == "fills":
            assert s["type"] == "array" and sid in s["title"]
        elif name == "job":
            consts = [b["properties"]["schema"]["const"] for b in s["oneOf"]]
            assert consts == list(S.JOB_DOCUMENTS)
        else:
            assert s["properties"]["schema"]["const"] == sid
        assert S.name_for(sid) == name
    assert S.name_for("ai4r-s9-outcome/1") == "job"


@pytest.mark.skipif(jsonschema is None, reason="jsonschema not installed")
def test_schema_files_are_valid_draft_2020_12():
    for name in S.SCHEMAS:
        jsonschema.Draft202012Validator.check_schema(S.load(name))


@pytest.mark.parametrize("name", sorted(S.SCHEMAS))
def test_good_fixture_validates(name):
    good = _load(f"{name}.good.json")
    assert S.validate(good, name) == []
    if jsonschema is not None:
        assert list(jsonschema.Draft202012Validator(S.load(name)).iter_errors(good)) == []


def test_job_output_documents_validate():
    for doc in _load("job.outputs.good.json"):
        assert S.validate(doc, "job") == [], doc["schema"]
        assert S.validate_document(doc) == []


@pytest.mark.parametrize("name", sorted(S.SCHEMAS))
def test_at_least_four_planted_bad_fixtures(name):
    assert len(_load(f"{name}.bad.json")) >= 4


@pytest.mark.parametrize("name,case", _bad_cases())
def test_bad_fixture_rejected_for_its_reason(name, case):
    bad = apply_ops(_load(f"{name}.good.json"), case["ops"])
    errs = S.validate(bad, name)
    assert errs, case["id"]
    assert any(case["expect"] in e for e in errs), (case["id"], errs[:4])
    if jsonschema is not None:
        assert list(jsonschema.Draft202012Validator(S.load(name)).iter_errors(bad)), case["id"]


def test_bad_job_outputs_rejected():
    goods = _load("job.outputs.good.json")
    for case in _load("job.outputs.bad.json"):
        bad = apply_ops(goods[case["doc"]], case["ops"])
        errs = S.validate(bad, "job")
        assert any(case["expect"] in e for e in errs), (case["id"], errs[:3])


def test_design_bad_cases_are_covered():
    """The WP0 acceptance list: numeric literal in a claim, case_data assumption, missing anchor, unknown component
    kind or rule family (schemas), and a reported value inside the card (cardcheck, below)."""
    ids = {c["id"] for c in _load("method_card.bad.json")} | {c["id"] for c in _load("ledger.bad.json")}
    assert {"numeric_literal_in_claim", "case_data_assumption", "missing_anchor", "unknown_component_kind",
            "unknown_rule_family"} <= ids


def test_reported_value_inside_the_card_is_rejected():
    card = _load("method_card.good.json")
    card["notes"] = "the slack power settles at 0.4711 in the paper"
    rep = C.check_card(card, reported=_load("reported.json"))
    assert not rep["ok"] and [e["code"] for e in rep["errors"]] == ["REPORTED_VALUE"]
    card["notes"] = "converges after 17 steps"                   # low entropy: a warning, not an error
    rep = C.check_card(card, reported=_load("reported.json"))
    assert rep["ok"] and any(w["code"] == "REPORTED_LOW_ENTROPY" for w in rep["warnings"])


def test_validate_document_dispatches_on_the_schema_field():
    assert S.validate_document(_load("ledger.good.json")) == []
    assert S.validate_document(_load("fills.good.json")) == []
    assert S.validate_document({"schema": "nope/1"})[0].startswith("$.schema")
    with pytest.raises(S.SchemaError):
        S.check({"schema": "ai4r-s9-ledger/1"}, "ledger")


# ============================================================================================ vocabularies
def _enum_at(schema, *path):
    node = schema
    for p in path:
        node = node[p]
    return node["enum"]


def test_schema_enums_match_vocab():
    mc = S.load("method_card")
    comp = mc["$defs"]["component"]["properties"]
    assert _enum_at(comp, "kind") == list(vocab.COMPONENT_KINDS)
    assert _enum_at(comp, "rule_family") == list(vocab.RULE_FAMILIES)
    assert _enum_at(mc["$defs"]["claim"]["properties"], "kind") == list(vocab.CLAIM_KINDS)
    led = S.load("ledger")["$defs"]["entry"]["properties"]
    assert _enum_at(led, "status") == list(vocab.LEDGER_STATUSES)
    assert _enum_at(led, "class") == list(vocab.LEDGER_CLASSES)
    ver = S.load("verdict")["properties"]
    assert _enum_at(ver, "validation_status") == list(vocab.VALIDATION_STATUS)
    assert _enum_at(ver, "exec_status") == list(vocab.EXEC_STATUS)


def test_verdict_vocabularies_follow_research_spec():
    from ies134.research import spec
    assert vocab.VALIDATION_STATUS == spec.VALIDATION
    assert vocab.CONCLUSIONS == spec.CONCLUSION
    assert set(vocab.EXEC_STATUS) <= set(spec.EXEC)
    assert set(vocab.CONCLUSIONS_ORIGINAL) <= set(spec.CONCLUSION) and set(vocab.CONCLUSIONS_IES134) <= set(spec.CONCLUSION)


def test_api_copies_of_the_vocabulary_agree():
    assert set(L.FAMILIES) == set(L.RULES) == set(vocab.RULE_FAMILIES) - {"none"}
    assert O.STOP_REASONS == vocab.STOP_REASONS
    assert O.NORMS == vocab.NORMS
    assert O.CRITERIA == vocab.STOP_CRITERIA


def test_input_key_pattern_follows_the_read_key_grammar():
    from paperflow.read import score
    from paperflow.repro.kit import rules as R
    keys = ["electric.bus[3].p", "heat.ambient_temperature", "coupling[chp1].efficiency", "solver.tolerance",
            "operating_point[op1].heat_load", "gas.pipe[4].length"]
    for k in keys:
        assert score.parse_key(k)["form"] not in score.RESULT_FORMS
        assert R.INPUT_KEY.match(k)
    for k in ["result[s1].system.iterations", "result[s1].heat.source[source1].heat_output"]:
        assert score.parse_key(k)["form"] in score.RESULT_FORMS
        assert not R.INPUT_KEY.match(k) and R.RESULT_KEY.match(k)
    pat = re.compile(S.load("ledger")["$defs"]["entry"]["properties"]["key"]["pattern"])
    assert all(pat.match(k) for k in keys) and not pat.match("result[s1].system.iterations")


# ============================================================================================ validator
def test_validator_resolves_oneof_by_schema_field_and_recursion():
    sch = {"oneOf": [{"type": "object", "properties": {"schema": {"const": "a/1"}, "x": {"type": "integer"}},
                      "required": ["x"]},
                     {"type": "object", "properties": {"schema": {"const": "b/1"}}}],
           "$defs": {"t": {"anyOf": [{"type": "number"}, {"type": "array", "items": {"$ref": "#/$defs/t"}}]}}}
    assert V.errors({"schema": "a/1", "x": 1}, sch) == []
    assert "missing required property 'x'" in V.errors({"schema": "a/1"}, sch)[0]
    assert "is not one of" in V.errors({"schema": "c/1"}, sch)[0]
    rec = {"$ref": "#/$defs/t", "$defs": sch["$defs"]}
    assert V.errors([1, [2, [3.5]]], rec) == []
    assert V.errors([1, ["x"]], rec)


def test_validator_keywords():
    assert V.errors([1, 1], {"type": "array", "uniqueItems": True})
    assert V.errors(True, {"type": "integer"})
    assert V.errors(1.0, {"type": "integer"}) == []
    assert V.errors("ab", {"type": "string", "pattern": "^a+$"})
    assert V.errors(0, {"type": "number", "exclusiveMinimum": 0})
    assert V.errors({"a": 1}, {"type": "object", "propertyNames": {"pattern": "^b"}})
    assert V.errors(5, {"not": {"type": "integer"}})


# ============================================================================================ prompts
def test_prompts_are_frozen_and_pinned():
    assert P.check_frozen() == P.frozen()
    assert set(P.frozen()) == {f"{s}.txt" for s in P.TEMPLATES}
    assert P.TEMPLATES == P.STAGES + ("card_repair",)
    import hashlib
    assert hashlib.sha256(P.SHA_FILE.read_bytes()).hexdigest() == PROMPTS_SHA256_PIN, \
        "a prompt changed: re-freeze prompts.sha256 and update PROMPTS_SHA256_PIN deliberately"


def test_freeze_test_fails_when_a_prompt_changes(tmp_path, monkeypatch):
    for f in P.HERE.glob("*.txt"):
        shutil.copyfile(f, tmp_path / f.name)
    shutil.copyfile(P.SHA_FILE, tmp_path / "prompts.sha256")
    monkeypatch.setattr(P, "HERE", tmp_path)
    monkeypatch.setattr(P, "SHA_FILE", tmp_path / "prompts.sha256")
    assert P.load("impl")
    with open(tmp_path / "impl.txt", "a", encoding="utf-8") as fh:
        fh.write("\nHint: the answer is close to the case data.\n")
    with pytest.raises(P.PromptNotFrozen):
        P.load("impl")
    with pytest.raises(P.PromptNotFrozen):
        P.check_frozen()


BARRY_PAPER = (Path(__file__).resolve().parents[3] / "cases" / "benchmarks" / "barry_liu2016"
               / "barry_liu2016_paper.json")


def _liu_reported():
    """Liu's printed values; [] in a public-release tree (cases/benchmarks/barry_liu2016 is removable)."""
    if not BARRY_PAPER.is_file():
        return []
    from paperflow.read import references
    return [float(r["value"]) for r in references.barry_liu2016()["results"]]


def _zheng_sealed():
    root = os.environ.get("AI4R_S9_SEALED")
    p = Path(root) / "zheng2022_thirdorder" / "expected.json" if root else None
    if p is None or not p.is_file():
        return []
    return C.reported_numbers(json.loads(p.read_text(encoding="utf-8")))


def test_prompts_hold_no_paper_numbers():
    liu = _liu_reported()
    assert len(liu) >= 20 or not BARRY_PAPER.is_file()
    forbidden = liu + _zheng_sealed()
    for st in P.TEMPLATES:
        text = P.load(st)
        toks = P.numbers_in(text)
        assert set(toks) <= {"0"}, (st, sorted(set(toks)))
        for t in toks:
            assert not any(abs(abs(float(t)) - abs(f)) <= 1e-9 * max(abs(f), 1e-300) for f in forbidden), (st, t)


def test_render_checks_values():
    vals = {"paper_id": "toy2026", "time_budget": "sixty minutes"}
    out = P.render("card", vals)
    assert "toy2026" in out and "{{" not in out
    with pytest.raises(KeyError):
        P.render("card", {"paper_id": "toy2026"})
    with pytest.raises(KeyError):
        P.render("card", dict(vals, extra="x"))
    with pytest.raises(ValueError, match="printed values"):
        P.render("card", dict(vals, time_budget="0.4711 hours"), forbidden_numbers=[0.4711])
    assert P.placeholders("impl") == ["card_sha256", "components", "paper_id", "time_budget"]
    assert P.placeholders("repair") == ["feedback_file", "impl_task_file", "paper_id", "round", "time_budget"]
    assert P.placeholders("card_repair") == ["card_task_file", "feedback_file", "paper_id", "round", "time_budget"]
    with pytest.raises(KeyError):
        P.template_for("card_repair", 1)                # a template, not a stage


def test_impl_prompt_states_the_start_units_and_default_rules():
    """S9 harden round 2 (P1; round-1 REPAIR-C open issue, MATH-4 tight-stop half, interface I1): the impl prompt
    tells a formulation that x0('flat' / 'registered:S0') is the case start S0 unchanged (F1 START_NOT_REGISTERED
    otherwise), that residual rows are in the natural units the tight stop is set in, and that every input is read
    without a default argument (L1 DEFAULTED otherwise).  card / fills / repair do not contradict these lines."""
    text = " ".join(P.load("impl").split())
    form = text[text.index("Formulation a class built as"):text.index("Coordinator a class with")]
    assert 'x0 of the flat (or registered:S0) rule returns exactly the case start case.starts["S0"]' in form
    assert "no solve and no adjustment" in form and "checks the recorded start against it" in form
    assert "residual rows in MW, kPa or metres of head, K, kg/s and per unit" in form
    assert "the tight stop applies in these units" in form
    assert ("Every input comes from case.param(key), coupling.param(key) or coupling.params[key] with no default "
            "argument") in text and "fails the ledger check" in text
    # round 3: opts reads take no default either; values the case lists are used as given (transfer cases list
    # only those, e.g. IES134 gives pipe resistance coefficients and no roughness)
    assert "opts.constant(name) and opts.choice(name) take no default either" in text
    assert "Use a value the case lists" in text and "transfer cases that list only such values" in text
    # S9 harden round 3 (FP-4, SEC-3): S0 names the unknowns that have a registered start; membership tests,
    # has_param checks, try/except and copies of the parameters may not pick a fallback (S2 DEFAULT_FALLBACK),
    # and frames, inspect and sys are forbidden (S2 FRAME_ACCESS / MODULE_TRAVERSAL)
    assert "an unknown it does not list has no registered start" in form
    assert ("no membership test, has_param check, try/except or copy of these parameters may choose a "
            "fallback") in text
    assert "frames, inspect or sys" in text
    # S9 harden round 4 (FIX4 K3/K6, REPAIR6 SEC-1/FP-5): canonical names, names bound to the parameters, the
    # case view without parameter records, class/module patching, dev_check's S5 preview; card: count formulas
    assert "Name each unknown state.py has a field for as state.py does" in form
    assert "X.params, X.constants, X.choices, X.param_keys and X[\"params\"] count as these parameters" in text
    assert "a try/except that re-raises is allowed" in text and "read each value with case.param(key)" in text
    assert "assigning or deleting attributes or items of objects you did not define" in text
    assert "case.derive(case_id=..., carriers=..., params=...)" in text and "(S5_STRUCTURE)" in text
    assert "COUNT_NEGATIVE" in " ".join(P.load("card").split())
    # kit gap G3 (2026-10-30): case names and element or unit ids are never typed in (S3 HARDCODED_ID)
    assert ("printed results, case inputs, case or state names, or element or unit ids typed in (take names and ids "
            "from case.case_id, case.carriers and the coupling units, also inside a parameter key)") in text
    # the other stages: the start is a declared choice whose value the harness registers (fills: assumption with a
    # range), the repair round keeps every impl rule; none of them offers a default read or a self-chosen start
    card = " ".join(P.load("card").split())
    assert "declared_choices everything the method needs that the paper does not state (start," in card
    assert "never guess a value" in card
    assert "algorithmic choices (start," in " ".join(P.load("fills").split())
    assert "Every rule of the implementation task still holds" in " ".join(P.load("repair").split())
    for st in P.TEMPLATES:
        low = P.load(st).lower()
        assert "default argument" not in low or st == "impl", st
        assert "choose your own start" not in low and "pick a start" not in low, st


# ============================================================================================ FIX-A: I3, I4, A9
REPO = Path(__file__).resolve().parents[3]
LIU_LEDGER = REPO / "paperflow" / "repro" / "papers" / "liu2016_barry" / "ledger_A0.json"


def test_job_x0_vector_and_outcome_fields_validate():
    """Interfaces I1 and I3: job.x0_vector (a plain .npy file name); outcome defaulted_params and x0_source."""
    job = _load("job.good.json")
    assert S.validate(dict(job, x0_vector="start.npy"), "job") == []
    for bad in ("../start.npy", "start.json", "/tmp/start.npy", "a/b.npy"):
        assert S.validate(dict(job, x0_vector=bad), "job"), bad
    out = _load("job.outputs.good.json")[0]
    assert out["defaulted_params"] == [] and out["x0_source"] == "rule"
    for src in ("vector", "rule", None):
        assert S.validate(dict(out, x0_source=src, defaulted_params=["x"]), "job") == []
    # round 3 (U1): opts and coupling-unit defaults sit next to the case and coupling keys
    every = ["case.carriers.coupling[u1].params:z", "coupling.units[u1].params:p", "coupling[u1].k",
             "opts.choice:min_alpha", "opts.constant:relaxation", "x"]
    assert S.validate(dict(out, defaulted_params=every), "job") == []
    assert S.validate(dict(out, defaulted_params=["x", "x"]), "job")          # unique entries
    desc = S.load("job")["$defs"]["outcome"]["properties"]["defaulted_params"]["description"]
    assert "opts.constant:<name>" in desc and "opts.choice:<name>" in desc and "params:<name>" in desc
    assert "has_param" in desc and "membership tests" in desc and "KeyError" in desc      # round 5 (SEC-3)
    assert S.load("job")["oneOf"][1]["properties"]["defaulted_params"]["description"] == desc   # both copies agree
    old = {k: v for k, v in out.items() if k not in ("defaulted_params", "x0_source")}
    assert S.validate(old, "job") == []                      # stored outcomes of earlier runs stay readable
    if jsonschema is not None:
        assert list(jsonschema.Draft202012Validator(S.load("job")).iter_errors(dict(job, x0_vector="s.npy"))) == []


def test_categorical_assumption_ranges_validate():
    """Interface I4: an assumption's range may list >= 2 distinct strings (its alternatives); numeric ranges stay
    [lo, hi]; a calibrated range stays numeric."""
    led = _load("ledger.good.json")
    assert led["entries"][2]["status"] == "assumption"
    cat = copy.deepcopy(led)
    cat["entries"][2].update(value="colebrook", range=["colebrook", "shifrinson", "swamee_jain"])
    assert S.validate(cat, "ledger") == []
    num3 = copy.deepcopy(led)
    num3["entries"][2]["range"] = [1, 2, 3]
    assert S.validate(num3, "ledger")
    fills = _load("fills.good.json")
    assert fills[1]["decision"] == "assumption"
    fc = copy.deepcopy(fills)
    fc[1].update(value="flat", range=["flat", "case"])
    assert S.validate(fc, "fills") == []
    if jsonschema is not None:
        assert list(jsonschema.Draft202012Validator(S.load("ledger")).iter_errors(cat)) == []
        assert list(jsonschema.Draft202012Validator(S.load("fills")).iter_errors(fc)) == []


def test_units_s9_extends_units_v1_without_redefining_it():
    """A9: units_s9.json adds the pipe resistance K ('Pa s2/kg2', dimension pipe_resistance) to units.v1; names of
    units.v1 are never redefined, and every units.v1 unit resolves as before."""
    from paperflow.read.validate import Units, _default_file
    base = Units(_default_file("units.v1.json"))
    ext = S.units_extension()
    assert ext["present"] and ext["canonical"] == {"Pa s2/kg2": {"dim": "pipe_resistance", "factor": 1}}
    assert not (set(ext["canonical"]) | set(ext["aliases"])) & (set(base.canonical) | set(base.aliases))
    U = S.s9_units(base)
    assert S.s9_units(U) is U and isinstance(S.s9_units(), S.S9Units)
    for u in list(base.canonical) + list(base.aliases):
        assert U.canon(u) == base.canon(u) and U.dim(u) == base.dim(u)
    for spelling in ("Pa s2/kg2", "Pa s^2/kg^2", "Pa·s²/kg²", "Pa/(kg/s)^2", "Pa s2 kg-2"):
        assert base.canon(spelling) is None and U.canon(spelling) == "Pa s2/kg2", spelling
        assert U.dim(spelling) == "pipe_resistance"
    assert U.convert(2.5, "Pa s2/kg2", "Pa/(kg/s)^2") == 2.5 and U.convert(1.0, "Pa s2/kg2", "Pa") is None
    assert U.canon_ci("pa s2/kg2") == "Pa s2/kg2" and U.canon("bogus unit") is None
    with pytest.raises(ValueError):
        S.S9Units(base, {"canonical": {"MW": {"dim": "power", "factor": 1e6}}, "aliases": {}})


@pytest.mark.skipif(not LIU_LEDGER.is_file(), reason="Liu pack ledger absent")
def test_the_32_liu_K_entries_pass_the_s9_unit_check():
    """A9: the 32 heat.pipe[i].resistance_coefficient entries of the Liu ledger carry 'Pa s2/kg2', unknown to
    units.v1 and known to the S9 table; every unit of that ledger is known to the S9 check."""
    led = json.loads(LIU_LEDGER.read_text(encoding="utf-8"))
    U = S.s9_units()
    K = [e for e in led["entries"] if re.fullmatch(r"heat\.pipe\[[^\]]+\]\.resistance_coefficient", e["key"])]
    assert len(K) == 32
    assert all(U.canon(e["unit"]) == "Pa s2/kg2" and U.dim(e["unit"]) == "pipe_resistance" for e in K)
    assert all(U.base.canon(e["unit"]) is None for e in K)
    unknown = sorted({e["unit"] for e in led["entries"] if e.get("unit") not in (None, "") and U.canon(e["unit"]) is None})
    assert unknown == []


def test_card_prompts_after_the_first_liu_card():
    """The first real Codex card (liu-codex-1) passed its in-session cardcheck but failed the policy: the compared
    method was a baseline although the paper develops both methods, the formulation's rule family was none although
    the paper solves it by Newton-Raphson, validation programs and sub-solvers were components, and the experiment
    matrix named states without a case.  card.txt now says, in general terms, what a component is, what rule_family
    a formulation takes and what a state is (every earlier rule kept); card_repair.txt (session --stage card --round k)
    makes the agent read the reviewer's feedback and keep every rule of the card task."""
    card = " ".join(P.load("card").split())
    assert ('every component the paper contributes (role "proposed"; a paper that develops several methods and '
            "compares them with each other contributes each of them)") in card
    assert 'every method of other work it re-implements and compares against (role "baseline")' in card
    assert ("Not components: commercial programs, measurements and published results the paper only validates "
            "against (name them in notes), sub-solvers used inside a component (they are part of that component), "
            "and a method that no experiment on the given cases runs (an extension: name it in notes).") in card
    assert "The same method run on a case with fewer carriers is the same component." in card
    assert "for a formulation, the rule the paper solves its system of equations with (for example newton" in card
    assert "none only for a component that no iteration solves" in card
    assert "or none when the component is not an iteration" not in card
    assert "state (the name of a case in inputs/cases/, its file name without .json)" in card
    assert "an experiment that no case covers (another system, an extension, a worked example) goes to notes" in card
    for kept in ("Write exactly one file: out/method_card.json", "Never write a printed result",
                 "Tolerances and other inputs are referenced by key, never typed in", "COUNT_NEGATIVE",
                 ("rule_params holds every constant of that rule the paper fixes, printed or stated in words, each "
                  "anchored to the sentence that fixes it"),
                 "Do not read or write outside this directory", "never guess a value"):
        assert kept in card, kept
    fix = " ".join(P.load("card_repair").split())
    assert fix.startswith("TASK: card repair round {{round}}: revise the method card of one paper ({{paper_id}})")
    assert "{{feedback_file}} says why: findings" in fix and "notes the reviewer's notes" in fix
    assert "It holds no printed result and no reference solution." in fix
    assert "addresses every finding and every point of the notes" in fix
    assert "Every rule of the card task still holds ({{card_task_file}})" in fix
    assert ("Where a finding or a note disagrees with the card task, the finding or the note decides; the card "
            "format, the ban on printed results and inputs referenced by key always hold.") in fix
    assert ("python kit/cardcheck.py out/method_card.json --paper paper --params inputs/params.canonical.json"
            in fix) and "Write only out/method_card.json." in fix
    out = P.render("card_repair", {"paper_id": "toy2026", "time_budget": "twenty minutes", "round": "1",
                                   "feedback_file": "feedback/card_r1.json", "card_task_file": "tasks/card.txt"})
    assert "feedback/card_r1.json says why" in out and "(tasks/card.txt)" in out and "{{" not in out


def test_repair_prompt_explains_the_feedback_labels():
    """liu-codex-1 repair round 1 read NEGLECTED_NONZERO as 'a neglected derivative is not zero' and made J exact in the
    card's declared neglected blocks, the opposite of what the label means.  repair.txt now says that the approved card
    is fixed and what each feedback label means; the feedback itself (eval/feedback.py) is unchanged."""
    text = " ".join(P.load("repair").split())
    assert "The approved card is fixed: where a check compares the code with the card, change the code." in text
    assert ("NEGLECTED_NONZERO J has nonzero entries in a block the approved card declares neglected; J must be zero "
            "in every entry of each declared neglected block") in text
    for label in ("JACOBIAN_MISMATCH", "TRUSTED_JACOBIAN_MISMATCH", "OFF_ROOT_PHYSICS", "NONFINITE_AT_PROBE",
                  "START_NOT_REGISTERED", "STRUCTURE", "UNLEDGERED_INPUT", "DEFAULTED_OPTS", "NOT_CONVERGED",
                  "NOT_GENERAL (M1 to M4)"):
        assert label in text, label
    assert "Every rule of the implementation task still holds ({{impl_task_file}})" in text
    # liu-codex-2: the M2 relabel variant listed the buses in another order than the visible case; the label line
    # says so without showing any variant value or seed
    assert "node, pipe and bus ids relabelled and listed in another order (M2)" in text
