"""Tests for cases/validate_cases.py: registry, gates, run records, provenance and three-tier reports.

Self-contained: synthetic run records are built here; the env_cli and env_split run.json files are validated only
if present (they live outside the repository, under design_claude_2026-10-25/experiments).
"""
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import validate_cases as vc  # noqa: E402

HAVE_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None
ENGINES = ["builtin"] + (["jsonschema"] if HAVE_JSONSCHEMA else [])
REG = vc.load_registry()
GATES = yaml.safe_load(vc.GATES.read_text(encoding="utf-8"))
CARD = vc.load_schema("case_card.schema.json")
RUNS = vc.load_schema("run_record.schema.json")
REPORT = vc.load_schema("validation_report.schema.json")
R1_CLASS = GATES["determinism"]["references"]["legacy/asis/abc1"]["class"]
R1_REL = GATES["determinism"]["references"]["legacy/asis/abc1"]["key_numbers"]      # as written in gates_v1.yaml
HAVE_R1 = (vc.HERE / R1_REL).exists()
SHA = "0" * 64


def synthetic_key_numbers() -> dict:
    """Stand-in for the R1 snapshot in a tree without it (public release: RELEASE_LICENSING.yaml r1-key-numbers).
    Same keys as ies134.keynumbers.extract, INVENTED values (plausible ranges so that T3 screens pass); the
    synthetic run records copy it, so T1 compares the stand-in with itself. Never a reference for real runs."""
    sys.path.insert(0, str(vc.REPO))
    from ies134 import keynumbers as kn
    scal = dict.fromkeys(kn.SCALARS, 1.0)
    scal.update(abc=1.0, Iter_C=12.0, Iter_H=12.0, Iter_G=15.0, MAX_mERROR_C=0.005, MAX_mERROR_H=0.005,
                I_ERROR_G=0.0005, HS1_H=20.0, HS2_H=10.0, GS1_G=4000.0, CCHP_E=14.0, CCHP_G=3500.0, CCHP_H=10.0,
                CCHP_C=8.0, P2G_E=3.0, P2G_G=170.0, DS_P_E=8.0, DS_Q_E=20.0)
    der = {"runpf_success": 1.0, "runpf_iterations": 3.0, "electric_Pd_total_MW": 50.0, "electric_Qd_total_Mvar": 18.0,
           "V_min": 0.97, "V_max": 1.0, "gas_P_kPa_min": 280.0, "gas_P_kPa_max": 320.0, "heat_Ts_min": 117.0,
           "heat_Ts_max": 120.0, "heat_Tr_min": 69.0, "heat_Tr_max": 70.0, "cold_Ts_min": 7.0, "cold_Ts_max": 7.0,
           "cold_Tr_min": 12.0, "cold_Tr_max": 12.0, "gas_load_total_m3h": 6000.0, "heat_load_total_MW": 40.0,
           "cold_load_total_MW": 8.0}
    vec = {k: [0.5 + (i % 7) for i in range(9)] for k in kn.VECTORS}
    return {"reference_run": "SYNTHETIC stand-in (R1 snapshot not present)", "abc": 1,
            "evidence_class": "[S] invented test values", "scalars": scal, "derived": der, "vectors": vec}


@pytest.fixture(scope="module", autouse=True)
def _r1_or_stand_in(tmp_path_factory):
    """Point the module's GATES at an invented stand-in when the R1 snapshot was removed, so the synthetic run
    records and reports below still run in a public tree (they only need a snapshot with the R1 keys)."""
    ref = GATES["determinism"]["references"]["legacy/asis/abc1"]
    if HAVE_R1:
        yield
        return
    p = tmp_path_factory.mktemp("r1_stand_in") / "synthetic_key_numbers.json"
    p.write_text(json.dumps(synthetic_key_numbers()), encoding="utf-8")
    ref["key_numbers"] = str(p)
    yield
    ref["key_numbers"] = R1_REL


def card(cid):
    return copy.deepcopy(next(c for c in REG["cases"] if c["id"] == cid))


def reg_with(cards):
    r = copy.deepcopy(REG)
    r["cases"] = cards
    return r


# ---------------------------------------------------------------- schema engines
@pytest.mark.parametrize("engine", ENGINES)
def test_schemas_are_valid_and_registry_passes(engine):
    if HAVE_JSONSCHEMA:
        import jsonschema
        for s in (CARD, RUNS, REPORT):
            jsonschema.Draft202012Validator.check_schema(s)
    errs, _ = vc.check_registry(REG, check_paths=False, engine=engine)
    assert errs == []


def test_required_identities_present():
    ids = {c["id"] for c in REG["cases"]}
    for need in ["legacy/asis/abc1", "legacy/asis/abc2", "legacy/asis/abc3", "legacy/asis/abc4",
                 "paper_2026/fig_case", "paper_2026/E2d_run", "dataset/2019-02-06T14:00", "derived/legacy-inject",
                 "derived/cfg2026", "derived/vsi/DC-EBM", "derived/vsi/DC-EBM-cap", "paper_2019/case1/A0p"]:
        assert need in ids, need
    fig = card("paper_2026/fig_case")
    assert fig["topology"]["label"] == "HYBRID" and fig["q_rule"]["id"] == "static_Qd"
    assert fig["cold_rule"]["id"] == "static_Cdata" and fig["wtpv_version"]["id"] == "demo_static_WT_2dp"
    a0p = card("paper_2019/case1/A0p")
    assert "A0′" in a0p["aliases"]
    devs = {d["id"]: d for d in a0p["deviations"]}
    assert "well2_node=4" in devs["DEV-A0P-01"]["code"] and "1000" in devs["DEV-A0P-02"]["code"]
    assert devs["DEV-A0P-01"]["assumption_id"] == "A0′-W2N4" and devs["DEV-A0P-02"]["assumption_id"] == "A0′-CC1000"
    assert {"A0′-W2N4", "A0′-CC1000"} <= set(a0p["assumptions"])
    assert {a["id"]: a["preregistered"] for a in a0p["acceptance"] if a["id"] in ("V1", "V2", "V3")} == \
        {"V1": False, "V2": False, "V3": False}
    assert set(REG["outcome_taxonomy"]) == set(CARD["$defs"]["outcome_class"]["enum"])


def test_registry_v2_planned_cards_and_decisions():
    ids = {c["id"]: c for c in REG["cases"]}
    for need in ["derived/cfg2026-cfgtopo", "research/RQ-A"]:
        assert ids[need]["status"] == "planned", need
        assert "key_results" not in ids[need]
    assert ids["derived/cfg2026-cfgtopo"]["topology"]["label"] == "CFG"
    for cid in ("ref-v1/legacy", "ref-v1/corrected", "iescore/legacy", "iescore/corrected"):
        assert ids[cid]["engine"]["profile"] == cid.split("/")[1]
        assert all("change_class" in d for d in ids[cid]["input_differences"])          # v2.1: no exempt edit left
    classes = {c for d in ids["ref-v1/legacy"]["input_differences"] for c in
               ([d["change_class"]] if isinstance(d.get("change_class"), str) else d.get("change_class", []))}
    assert classes == {"reporting", "assembly", "numerical", "model_handling"}
    assert {d["change_class"] for d in ids["ref-v1/corrected"]["input_differences"]} == {"model"}
    rqa = ids["research/RQ-A"]
    assert [a["id"] for a in rqa["acceptance"]] == ["A1", "A2", "A3", "A4", "A5", "H1"]
    assert set(rqa["parameters"]["methods"]) >= {"M0", "M1", "M2", "M3"}
    q = REG["user_questions"]
    assert sorted(q) == ["E-Q1", "E-Q2", "E-Q3", "E-Q4", "E-Q5"] and all(v["status"] == "answered" for v in q.values())
    assert "route (b)" in q["E-Q1"]["answer"] and "CFG" in q["E-Q3"]["answer"]
    # no critic-era question labels left in the cards
    text = vc.REGISTRY.read_text(encoding="utf-8")
    assert "user question E" not in text and "(E1)" not in text
    # canonical D31 scoring of the paper reconstruction (experiments/paper_target)
    assert "29/1/0/1" in ids["paper_2026/fig_case"]["matches"] and "20/1/1/9" in ids["paper_2026/fig_case"]["matches"]
    assert "20/1/1/9" in ids["legacy/asis/abc1"]["matches"]
    # V08 changes only E107: renamed, old id kept as alias
    v08 = ids["derived/probe/V08_E107N22_QCinit"]
    assert "derived/probe/V08_cfgtopo_QCinit" in v08["aliases"] and v08["topology"]["label"] == "E107CFG"
    assert "derived/probe/V08_cfgtopo_QCinit" not in ids


def test_engines_agree_on_good_and_bad_cards():
    if not HAVE_JSONSCHEMA:
        pytest.skip("jsonschema not installed")
    bad = []
    c = card("legacy/asis/abc1"); c["family"] = "lineage"; bad.append(c)
    c = card("derived/probe/V05_E107_N22"); del c["evidence"]; bad.append(c)
    c = card("paper_2026/fig_case"); c["topology"]["label"] = "hybrid"; bad.append(c)
    c = card("derived/cfg2026"); c["input_differences"][0]["action"] = "edit"; bad.append(c)
    c = card("dataset/2019-02-06T14:00"); c["evidence"][0]["class"] = "R"; bad.append(c)
    c = card("legacy/asis/abc2"); c["extra_field"] = 1; bad.append(c)
    c = card("ref-v1/legacy"); del c["input_differences"][0]["change_class"]; bad.append(c)   # v2: class required
    c = card("ref-v1/legacy"); c["input_differences"][0]["change_class"] = "cosmetic"; bad.append(c)
    c = card("research/RQ-A"); c["key_results"] = {"x": 1}; bad.append(c)                     # planned: no results
    c = card("derived/vsi/DC-EBM"); c["assumptions"] = ["A_IES_M1"]; bad.append(c)
    c = card("derived/cfg2026-cfgtopo"); c["limits"][0]["source_disputed"] = "no"; bad.append(c)
    for c in REG["cases"] + bad:
        a = vc.validate(c, CARD, "builtin")
        b = vc.validate(c, CARD, "jsonschema")
        assert bool(a) == bool(b), (c["id"], a, b)
    assert all(vc.validate(c, CARD, "builtin") for c in bad)


# ---------------------------------------------------------------- semantic registry checks
@pytest.mark.parametrize("mutate,expect", [
    (lambda c: c.update(family="legacy"), "id prefix"),
    (lambda c: c.update(status="verified"), "must be 'diagnostic'"),
    (lambda c: c.update(base="derived/nope"), "not in registry"),
    (lambda c: c.update(used_by=["no_such_report"]), "not a key of `reports`"),
    (lambda c: c["topology"].update(E107="N79-N131"), "expects E107 from N22"),
    (lambda c: c.update(input_differences=[]), "without input_differences"),
])
def test_semantic_errors_detected(mutate, expect):
    cards = copy.deepcopy(REG["cases"])
    target = next(c for c in cards if c["id"] == "derived/probe/V07_cfg_topology")
    mutate(target)
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any(expect in e for e in errs), errs


def test_v1_cards_stay_valid_and_v2_fields_are_optional():
    v1 = card("derived/probe/V05_E107_N22")
    assert "card_version" not in v1 and "change_class" not in v1["input_differences"][0]
    for engine in ENGINES:
        assert vc.validate(v1, CARD, engine) == []
        v2 = copy.deepcopy(v1); v2["card_version"] = 2
        assert vc.validate(v2, CARD, engine)                        # v2 needs a change_class per edit
        v2["input_differences"][0]["change_class"] = "model"
        assert vc.validate(v2, CARD, engine) == []
        v2["input_differences"][0]["change_class"] = ["numerical", "model_handling"]
        assert vc.validate(v2, CARD, engine) == []


@pytest.mark.parametrize("aid,ok", [("A-E1", True), ("A-IES-M1", True), ("A0′-W2N4", True), ("A0'-CC1000", True),
                                    ("A-G3cal", True), ("A-E1v", True), ("A12′-X", True),       # IDs the vsi2019 code logs
                                    ("A0′", False), ("B-E1", False), ("A-", False), ("A′-X", False), ("A0-X", False),
                                    ("A-G3 cal", False)])
def test_assumption_id_pattern(aid, ok):
    c = card("derived/vsi/DC-EBM"); c["assumptions"] = [aid]
    for engine in ENGINES:
        assert (vc.validate(c, CARD, engine) == []) is ok, (engine, aid)


@pytest.mark.parametrize("mutate,expect", [
    (lambda c: c["limits"][4].update(enforcement="enforce"), "cannot be enforced"),
    (lambda c: c["limits"][0].update(source_disputed=True), "differs from the gate"),
    (lambda c: c["limits"][0].update(gate_id="T3-L-NOPE"), "is not a gate"),
    (lambda c: c.update(status="verified"), "must be 'diagnostic' or 'planned'"),
    (lambda c: c.update(instances=[{"ts": "x", "outcomes": {"OK": 1}}]), "planned card lists instance outcomes"),
])
def test_v2_semantic_errors(mutate, expect):
    cards = copy.deepcopy(REG["cases"])
    mutate(next(c for c in cards if c["id"] == "derived/cfg2026-cfgtopo"))
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any(expect in e for e in errs), errs


def test_engine_profile_cards_need_profile_and_classes():
    cards = copy.deepcopy(REG["cases"])
    c = next(c for c in cards if c["id"] == "iescore/corrected")
    c["engine"]["profile"] = "legacy"
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("id profile segment" in e for e in errs)
    cards = copy.deepcopy(REG["cases"])
    c = next(c for c in cards if c["id"] == "ref-v1/legacy")
    c.pop("card_version")                      # without v2 the schema is silent, the semantic rule still holds
    del c["input_differences"][0]["change_class"]
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("needs a change_class" in e for e in errs)
    cards = copy.deepcopy(REG["cases"])
    next(c for c in cards if c["id"] == "paper_2019/case1/A0p")["deviations"][0]["assumption_id"] = "A0′-XX"
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("not in assumptions" in e for e in errs)


def test_enum_block_must_mirror_schema():
    r = copy.deepcopy(REG)
    r["topology_labels"].pop("E107CFG")
    errs, _ = vc.check_registry(r, engine="builtin")
    assert any("topology_labels" in e for e in errs)


def test_instance_outcomes_use_taxonomy():
    cards = copy.deepcopy(REG["cases"])
    fam = next(c for c in cards if c["id"] == "derived/legacy-inject")
    fam["instances"][0]["outcomes"] = {"DIVERGED": 1}
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("DIVERGED" in e for e in errs)


def test_base_cycle_detected():
    cards = copy.deepcopy(REG["cases"])
    next(c for c in cards if c["id"] == "derived/probe/V03_QCinit")["base"] = "derived/probe/V04_QCWTinit"
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("cycle" in e for e in errs)


# ---------------------------------------------------------------- gates
def test_gates_ok_and_disputed_limit_cannot_be_enforced():
    assert vc.check_gates(GATES) == []
    g = copy.deepcopy(GATES)
    next(x for x in g["gates"] if x["id"] == "T3-L-LINE")["enforcement"] = "enforce"
    assert any("source-disputed" in e for e in vc.check_gates(g))


# ---------------------------------------------------------------- run records
def synthetic_run(status="ok", label="LEGACY", host="ef", cpu="11th Gen Intel(R) Core(TM) i7-11700K @ 3.60GHz"):
    leg = dict(REG["legacy_code"]["files_sha256"])
    fc = {"dir": "/x", "sha256": leg, "mismatch": [], "missing": [], "unregistered_files": [], "all_match": True}
    thr = {"OMP_NUM_THREADS": None, "OPENBLAS_NUM_THREADS": None, "MKL_NUM_THREADS": None}
    rec = {
        "tool": {"name": "ies134", "version": "0.1.0", "command": "run-legacy"},
        "case": {"case_id": "IES134-LEGACY-DEMO-abc1", "label": label, "abc": 1, "case_file": "/x/legacy_abc1.yaml",
                 "case_file_sha256": SHA, "case_data": {"case_id": "IES134-LEGACY-DEMO-abc1", "legacy": {}}},
        "evidence_class": "[R] same-implementation run of the legacy Demo (not independent truth)",
        "legacy_files": {"source": fc, "scratch_copy": copy.deepcopy(fc),
                         "runner": {"source": "/x/run_legacy_demo.m",
                                    "sha256": "1b023e4540d7e2f518c83b60f94d5167b68bd8cea8508b9e953ab6492157bdd6"},
                         "main_text_changes_by_runner": ["clear all", "cut"]},
        "environment": {"host": host, "platform": "Linux", "machine": "x86_64", "cpu": cpu, "n_cpu": 16, "python": "3.11.17",
                        "python_executable": "/x/python", "conda_prefix": None, "conda_env": None,
                        "packages": {"numpy": "2.4.6", "scipy": "1.17.1"}, "threads_env": thr,
                        "octave_executable": "/x/octave", "octave_version": "GNU Octave, version 10.3.0",
                        "octave_env_added": {}, "matpower_root": "/x/mp", "matpower_root_source": "python package matpower 8.1.0.2.3.0",
                        "TMPDIR": "/x/tmp", "threads_set_by_cli": None, "threads_env_octave": dict(thr)},
        "command": {"argv": ["octave", "--no-gui", "--norc", "--eval", "run"], "cwd": "/x", "timeout_s": 900.0},
        "outputs": {"workspace": "legacy_ws.mat", "stdout": "octave.log", "stderr": "octave.err.log"},
        "started": "2026-10-25T09:03:06-04:00",
        "status": status,
    }
    if status != "running":
        ref = json.loads((vc.HERE / GATES["determinism"]["references"]["legacy/asis/abc1"]["key_numbers"]).read_text(encoding="utf-8"))
        rec.update({"finished": "2026-10-25T09:03:45-04:00", "exit_code": 0, "timing": {"process_wall_s": 38.6},
                    "key_numbers": ref["scalars"] | ref["derived"], "tmpdir_leftovers": [],
                    "steps": {"run-legacy": {"status": status if status != "timeout" else "timeout"}}})
    return rec


@pytest.mark.parametrize("engine", ENGINES)
def test_synthetic_run_record_profiles(engine):
    rec = synthetic_run()
    errs, _ = vc.check_run(rec, REG, "emitted", engine)
    assert errs == []
    errs, _ = vc.check_run(rec, REG, "v1", engine)
    assert any("provenance" in e for e in errs)
    prov = vc.derive_provenance(rec, REG)
    errs, _ = vc.check_run(rec | {"provenance": prov}, REG, "v1", engine)
    assert errs == []
    assert prov["registry_case_id"] == "legacy/asis/abc1"
    assert set(prov["versions"]) == {"config", "timeseries_case", "code_model", "result_env"}
    assert prov["determinism_class"]["key"] == R1_CLASS


@pytest.mark.parametrize("engine", ENGINES)
def test_run_record_negative(engine):
    assert vc.check_run(synthetic_run("running"), REG, "emitted", engine)[0] == []
    rec = synthetic_run(); del rec["key_numbers"]
    assert vc.check_run(rec, REG, "emitted", engine)[0]           # ok status needs key_numbers
    rec = synthetic_run(); rec["legacy_files"]["source"]["sha256"]["MAIN.m"] = SHA
    rec["legacy_files"]["scratch_copy"]["sha256"]["MAIN.m"] = SHA
    assert any("LEGACY" in e for e in vc.check_run(rec, REG, "emitted", engine)[0])
    rec = synthetic_run(); rec["legacy_files"]["runner"]["sha256"] = SHA
    assert any("registered runner" in e for e in vc.check_run(rec, REG, "emitted", engine)[0])


def test_provenance_detects_env_drift_and_class():
    a = vc.derive_provenance(synthetic_run(), REG)
    rec = synthetic_run(); rec["environment"]["packages"]["scipy"] = "1.16.3"
    b = vc.derive_provenance(rec, REG)
    assert a["env_hash"]["sha256"] != b["env_hash"]["sha256"]
    assert a["versions"]["code_model"]["sha256"] == b["versions"]["code_model"]["sha256"]
    rec = synthetic_run(); del rec["environment"]["threads_env_octave"]      # pre-fix record format
    assert vc.det_class(rec)["key"] == R1_CLASS


@pytest.mark.parametrize("engine", ENGINES)
def test_env_hash_schema_and_consistency(engine):
    rec = synthetic_run()
    rec["environment"]["env_hash"] = env_hash_block()
    errs, warns = vc.check_run(rec, REG, "emitted", engine)
    assert errs == [] and not any("drift" in w for w in warns)
    prov = vc.derive_provenance(rec, REG)
    assert prov["env_hash"] == {"method": "envinfo-content-hash", "sha256": "f" * 64, "matches_lock": "core"}
    assert vc.check_run(rec | {"provenance": prov}, REG, "v1", engine)[0] == []
    bad = copy.deepcopy(rec); bad["environment"]["env_hash"]["matches_lock"] = "pp"
    assert any("differs from that lock" in e for e in vc.check_run(bad, REG, "emitted", engine)[0])
    bad = copy.deepcopy(rec); bad["environment"]["env_hash"]["matches_lock"] = None
    assert any("matches_lock is null" in e for e in vc.check_run(bad, REG, "emitted", engine)[0])
    drift = copy.deepcopy(rec); drift["environment"]["env_hash"].update(sha256="e" * 64, matches_lock=None)
    errs, warns = vc.check_run(drift, REG, "emitted", engine)
    assert errs == [] and any("drift" in w for w in warns)
    bad = copy.deepcopy(rec); bad["environment"]["env_hash"]["n_conda"] = -1
    assert vc.check_run(bad, REG, "emitted", engine)[0]
    bad = copy.deepcopy(rec); bad["environment"]["env_hash"]["extra"] = 1
    assert vc.check_run(bad, REG, "emitted", engine)[0]
    err = copy.deepcopy(rec); err["environment"]["env_hash"] = {"error": "OSError('x')"}
    errs, warns = vc.check_run(err, REG, "emitted", engine)
    assert errs == [] and any("not captured" in w for w in warns)


def env_hash_block():
    """environment.env_hash exactly as ies134/envinfo.py env_fingerprint() emits it."""
    return {"sha256": "f" * 64, "n_conda": 229, "n_pypi": 18, "prefix": "/x/envs/ai4r-ies-core", "matches_lock": "core",
            "lock_sha256": {"core": "f" * 64, "pp": "5" * 64},
            "basis": "sha256 of sorted lines 'conda <file name>#<md5>' and 'pypi <name>==<version>'"}


def test_envinfo_capture_matches_run_record_schema():
    """The live ies134.envinfo.capture() output (whatever this host has) must satisfy the environment schema."""
    sys.path.insert(0, str(vc.REPO))
    from ies134 import envinfo
    env = envinfo.capture() | {"matpower_root_source": "x", "TMPDIR": "/x/tmp"}
    env_schema = copy.deepcopy(RUNS["properties"]["environment"]) | {"$defs": RUNS["$defs"]}
    assert vc.validate(env, env_schema, "builtin") == [], env.get("env_hash")
    assert set(env["env_hash"]) <= set(RUNS["$defs"]["env_hash"]["properties"]) | {"error"}


def test_existing_runs_validate():
    """env_cli (pre-env_hash) and env_split (with environment.env_hash) run.json files must all pass."""
    present = [d for d in vc.DEFAULT_RUN_DIRS if d.exists()]
    if not present:
        pytest.skip("env_cli / env_split runs not present on this host")
    runs = vc.find_runs(present)
    assert runs
    for p in runs:
        rec = json.loads(p.read_text(encoding="utf-8"))
        errs, _ = vc.check_run(rec, REG, "emitted")
        assert errs == [], (p, errs)
        prov = vc.derive_provenance(rec, REG)
        assert vc.check_run(rec | {"provenance": prov}, REG, "v1")[0] == []
    if vc.ENV_SPLIT_RUNS.exists():
        split = vc.find_runs([vc.ENV_SPLIT_RUNS])
        assert split and all("env_hash" in json.loads(p.read_text(encoding="utf-8"))["environment"] for p in split)


# ---------------------------------------------------------------- validation reports
def make_run_dir(tmp_path, residual_rows, status="ok"):
    rec = synthetic_run(status)
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    ref = vc.HERE / GATES["determinism"]["references"]["legacy/asis/abc1"]["key_numbers"]
    (tmp_path / "key_numbers.json").write_text(ref.read_text(encoding="utf-8"), encoding="utf-8")
    if residual_rows is not None:
        (tmp_path / "eval").mkdir()
        hdr = "network,check,unit,n,max_abs,rms,location_of_max,normalizer,normalizer_value,max_normalized,evidence,note\n"
        (tmp_path / "eval" / "residual_summary.csv").write_text(hdr + "".join(residual_rows), encoding="utf-8")
    return tmp_path


GOOD_ROWS = [
    "electric,E1 nodal active-power mismatch,MW,111,3.4e-09,0,N27,total Pd,51.857,6.7e-11,[R],\n",
    "heat,H4 supply mixing (nodes with >=2 inflows),K,2,0.0014,0,N37,dT,50,2.8e-05,[R],\n",
    "heat,H8 global energy balance (enthalpy-exact sources),MW,1,0.00079,0,,total load (MW),38.58,2.05e-05,[R],\n",
    "cold,C4 supply mixing (nodes with >=2 inflows),K,0,nan,nan,,dT,5,nan,[R],\n",
    "coupling,CCHP E = eta_E*Q_T,MW,1,0,0,,rhs,14.17,0,[R],\n",
    "coupling,heat delivered by CCHP node recomputed from flows/temps = CCHP_H,MW,1,1.5e-05,0,,rhs,10,1.5e-06,[R],\n",
    "heat,H9 reported pipe losses minus physical losses,MW,1,0.296,0,,physical,0.946,0.313,[R],\n",
]


@pytest.mark.parametrize("engine", ENGINES)
def test_report_accept(tmp_path, engine):
    rep = vc.build_report(make_run_dir(tmp_path, GOOD_ROWS), REG, GATES)
    assert vc.validate(rep, REPORT, engine) == []
    assert rep["T1"]["status"] == "pass" and rep["T1"]["same_class"] and rep["T1"]["n_bitwise_equal"] == rep["T1"]["n_checked"]
    assert rep["T2"]["status"] == "pass" and rep["T2"]["unmatched_rows"] == []
    gates = {c["check"].split(" ")[0]: c["gate_id"] for c in rep["T2"]["checks"]}
    assert gates["H4"] == "T2-HC-TEMP-EXACT" and gates["H9"] == "T2-HC-KNOWN-DEFECT"
    cpl = {c["check"]: c["gate_id"] for c in rep["T2"]["checks"] if c["network"] == "coupling"}
    assert set(cpl.values()) == {"T2-CPL-ALG", "T2-CPL-FLOW"}
    assert rep["overall"] == "ACCEPT"
    assert rep["status"] == {"exec_status": "COMPLETED", "validation_status": "PASS", "validation_subclass": None,
                             "limit_flags": False, "conclusion": None, "derived_from": "overall ACCEPT; run.json status ok"}


def test_report_physics_failure_and_not_run(tmp_path):
    bad = GOOD_ROWS + ["heat,H6 load power identity,MW,52,0.01,0,N96,total load (MW),38.58,2.6e-4,[R],\n"]
    rep = vc.build_report(make_run_dir(tmp_path / "a", bad), REG, GATES)
    assert rep["T2"]["status"] == "fail" and rep["overall"] == "REJECT_PHYSICS"
    assert rep["status"]["validation_status"] == "FAIL_RESIDUAL"
    rep = vc.build_report(make_run_dir(tmp_path / "b", None), REG, GATES)
    assert rep["T2"]["status"] == "not_run" and rep["overall"] == "NOT_EVALUABLE"
    assert rep["status"]["validation_status"] == "NOT_EVALUATED"


@pytest.mark.parametrize("overall,expect", [("ACCEPT", "PASS"), ("ACCEPT_WITH_LIMIT_FLAGS", "PASS"),
                                            ("REJECT_REGRESSION", "FAIL_REGRESSION"), ("REJECT_PHYSICS", "FAIL_RESIDUAL"),
                                            ("REJECT_PLAUSIBILITY", "FAIL_PLAUSIBILITY"), ("NOT_EVALUABLE", "NOT_EVALUATED")])
def test_status_block_mapping(overall, expect):
    """C file §5: the ACCEPT/REJECT vocabulary maps onto the three-field status."""
    st = vc.status_block({"status": "ok"}, overall, {"outcome_class": "SILENT_ITER_CAP"})
    assert st["exec_status"] == "COMPLETED" and st["validation_status"] == expect
    assert st["limit_flags"] is (overall == "ACCEPT_WITH_LIMIT_FLAGS")
    assert st["validation_subclass"] == ("SILENT_ITER_CAP" if expect == "FAIL_PLAUSIBILITY" else None)
    for engine in ENGINES:
        assert vc.validate(st, REPORT["$defs"]["status_v2"] | {"$defs": REPORT["$defs"]}, engine) == []
    assert vc.status_block({"status": "timeout"}, overall, {})["exec_status"] == "TIMEOUT"
    assert vc.status_block({"status": "running"}, overall, {})["validation_status"] == "NOT_EVALUATED"
    env_err = {"status": "failed", "environment": {"octave_executable": None}}
    assert vc.status_block(env_err, overall, {})["exec_status"] == "ENV_ERROR"


def test_report_crash_is_plausibility_reject_and_pooled(tmp_path):
    rep = vc.build_report(make_run_dir(tmp_path, GOOD_ROWS, status="failed"), REG, GATES)
    assert rep["T3"]["outcome_class"] == "CRASH"
    assert rep["overall"] in ("REJECT_REGRESSION", "REJECT_PLAUSIBILITY")
    assert rep["status"]["exec_status"] == "CRASH" and rep["status"]["validation_status"] == "NOT_EVALUATED"
    assert vc._pool("SILENT_ITER_CAP") == vc._pool("NAN") == "HEAT_LOOP_FAIL"
    assert vc._pool("OK_WITH_LIMIT_VIOLATIONS") == "SOLVED"


def test_mini_validator_keywords():
    s = {"$defs": {"x": {"type": "integer", "minimum": 1}}, "type": "object", "required": ["a"],
         "properties": {"a": {"$ref": "#/$defs/x"}, "b": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": "^q"}]}},
         "additionalProperties": False}
    assert vc.mini_validate({"a": 2, "b": None}, s, s) == []
    assert vc.mini_validate({"a": 2, "b": "qq"}, s, s) == []
    assert vc.mini_validate({"a": 0}, s, s)
    assert vc.mini_validate({"a": 2, "b": "x"}, s, s)
    assert vc.mini_validate({"a": 2, "c": 1}, s, s)
    s2 = {"if": {"required": ["v"], "properties": {"v": {"const": 2}}}, "then": {"required": ["c"]},
          "else": {"not": {"required": ["c"]}}}
    assert vc.mini_validate({"v": 2, "c": 1}, s2, s2) == []
    assert vc.mini_validate({"v": 2}, s2, s2)
    assert vc.mini_validate({"v": 1}, s2, s2) == []
    assert vc.mini_validate({"c": 1}, s2, s2)


@pytest.mark.parametrize("engine", ENGINES)
def test_const_and_enum_keep_booleans_and_numbers_apart(engine):
    """JSON Schema equality: True is not 1 and False is not 0, although Python says so; 1 and 1.0 are equal."""
    c1, e1 = {"const": 1}, {"enum": [1, -1]}
    assert vc.validate(True, c1, engine) and vc.validate(True, e1, engine)
    assert vc.validate(False, {"const": 0}, engine) and vc.validate(False, {"enum": [0, 1]}, engine)
    assert vc.validate(1, {"const": True}, engine) and vc.validate(0.0, {"enum": [False]}, engine)
    assert vc.validate(1, c1, engine) == [] and vc.validate(1.0, c1, engine) == [] and vc.validate(-1, e1, engine) == []
    assert vc.validate(True, {"const": True}, engine) == [] and vc.validate(False, {"enum": [False, 2]}, engine) == []
    assert vc.validate([True, 2], {"const": [1, 2]}, engine) and vc.validate([1.0, 2], {"const": [1, 2]}, engine) == []
    assert vc.validate({"a": True}, {"const": {"a": 1}}, engine) and vc.validate({"a": 1}, {"const": {"a": 1}}, engine) == []
    assert vc.validate("1", c1, engine) and vc.validate(None, {"enum": [0, False]}, engine)
    assert vc.validate(None, {"enum": [None, 1]}, engine) == [] and vc.validate("x", {"enum": ["x"]}, engine) == []


def test_case_file_moved_to_cases_dir():
    """The CLI case file and the R1 snapshot live in cases/; gates and the validator point there."""
    assert vc.CLI_CASE == vc.HERE / "legacy_abc1.yaml"
    assert (vc.HERE / R1_REL).resolve() == (vc.HERE / "reference" / "R1_abc1_key_numbers.json").resolve()
    assert not (vc.REPO / "ies134" / "cases" / "legacy_abc1.yaml").exists()


# ================================================================ registry v2.1 (integration round 1)
def test_rqa_a1_a5_not_strictly_preregistered_holdout_is():
    """B file §S5: A1-A5 were written after the 503-sample results; the D-H2000 holdout criterion is preregistered."""
    rqa = card("research/RQ-A")
    acc = {a["id"]: a for a in rqa["acceptance"]}
    for k in ("A1", "A2", "A3", "A4", "A5"):
        assert acc[k]["preregistered"] is False and "503-sample" in acc[k]["note"], k
    assert acc["H1"]["preregistered"] is True and "holdout" in acc["H1"]["rule"]
    assert "M1 (N04+ZG) was never run on the 503 samples" in rqa["parameters"]["expected_from_prior_runs"]
    assert "ref-v1 Octave engine, profile legacy" in rqa["parameters"]["methods"]["M1"]
    assert "N04 only ~1.0 %" in rqa["parameters"]["expected_from_prior_runs"]
    assert "prior_outcomes_known" in rqa["parameters"]
    # the flag means the same everywhere: post-hoc 2019 bands are false as well
    a0p = {a["id"]: a for a in card("paper_2019/case1/A0p")["acceptance"]}
    assert not any(a0p[k]["preregistered"] for k in ("V1", "V2", "V3"))


def test_engine_families_registered_with_verification_results():
    for cid, rep in (("ref-v1/legacy", "build_octave_ref"), ("ref-v1/corrected", "build_octave_ref"),
                     ("iescore/legacy", "build_python_engine"), ("iescore/corrected", "build_python_engine")):
        c = card(cid)
        assert c["status"] == "diagnostic" and c["key_results"] and c["verification"], cid
        assert rep in c["used_by"] and any(rep in e["path"] for e in c["evidence"]), cid
        assert c["family"] == "derived" and "E112" in c["topology"] and "open" in c["topology"]["E112"]
    assert "35,040/35,040" in card("ref-v1/legacy")["key_results"]["year_v2025"]
    assert "171" in card("ref-v1/legacy")["key_results"]["year_v2025"]          # VALID != no enforced-limit violation
    assert "282.675" in card("ref-v1/corrected")["key_results"]["abc1_corrected_vs_legacy"]["gas_P_kPa_gauge"]
    assert "4.8e-10" in card("iescore/legacy")["key_results"]["vs_MAIN_tight_abc1_4"]
    assert "8 stamps" in card("iescore/legacy")["key_results"]["year_v2025_DEMO"]       # review recount, not 3


def test_g18_is_numerical_and_patch_table_matches():
    leg = {d.get("patch"): d for d in card("ref-v1/legacy")["input_differences"]}
    assert leg["G18"]["change_class"] == "numerical" and leg["G18"]["action"] != "instrument"
    assert "1000" in leg["G18"]["detail"] and "10000" in leg["G18"]["detail"]
    assert leg["NPF"]["change_class"] == "numerical" and leg["ZG"]["change_class"] == "numerical"
    assert "newton_fallback" not in json.dumps(card("ref-v1/legacy")["input_differences"])
    if not vc.PATCH_TABLE.exists():
        pytest.skip("ref-v1 patch register not present")
    table = vc.load_patch_table()
    assert table and vc.check_patch_table(REG, table) == []
    registered = {d["patch"] for cid in ("ref-v1/legacy", "ref-v1/corrected") for d in card(cid)["input_differences"]
                  if "patch" in d}
    assert registered == set(table)


def test_patch_table_mismatches_are_errors():
    table = {"R07": "reporting", "G18": "numerical", "M20": "model"}
    leg = card("ref-v1/legacy")
    cor = card("ref-v1/corrected")
    leg["input_differences"] = [d for d in leg["input_differences"] if d.get("patch") in ("R07", "G18")]
    cor["input_differences"] = [d for d in cor["input_differences"] if d.get("patch") == "M20"]
    assert vc.check_patch_table(reg_with([leg, cor]), table) == []
    bad = copy.deepcopy(leg); bad["input_differences"][1]["change_class"] = "reporting"
    assert any("register class 'numerical'" in e for e in vc.check_patch_table(reg_with([bad, cor]), table))
    assert any("not registered" in e for e in vc.check_patch_table(reg_with([leg, cor]), table | {"NEW": "numerical"}))
    bad = copy.deepcopy(leg); bad["input_differences"][0]["patch"] = "R99"
    assert any("not in the ref-v1 patch register" in e for e in vc.check_patch_table(reg_with([bad, cor]), table))
    bad = copy.deepcopy(cor); bad["input_differences"].append(copy.deepcopy(leg["input_differences"][0]))
    errs = vc.check_patch_table(reg_with([leg, bad]), table)
    assert any("registered twice" in e for e in errs) and any("belongs on ref-v1/legacy" in e for e in errs)


def test_patch_table_parser(tmp_path):
    f = tmp_path / "ref_v1_patches.m"
    f.write_text("function T = ref_v1_patches()\nT = {\n  'R07',   'reporting',      'DI-07 x'\n"
                 "  'MH1',   'model_handling', 'prune'\n};\nend\n", encoding="utf-8")
    assert vc.load_patch_table(f) == {"R07": "reporting", "MH1": "model_handling"}


def test_edit_with_patch_is_never_exempt_from_change_class():
    cards = copy.deepcopy(REG["cases"])
    c = next(c for c in cards if c["id"] == "ref-v1/legacy")
    g18 = next(d for d in c["input_differences"] if d.get("patch") == "G18")
    g18["action"] = "instrument"
    del g18["change_class"]
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin", patch_table={})
    assert any("never exempt" in e for e in errs)


def test_repo_prefix_paths_are_clone_independent(tmp_path):
    text = vc.REGISTRY.read_text(encoding="utf-8")
    assert "path: ai4r-ies134/" not in text and ": ai4r-ies134/docs" not in text
    assert vc.resolve_path("repo:cases/gates_v1.yaml") == vc.REPO / "cases" / "gates_v1.yaml"
    assert vc.resolve_path("design_claude_2026-10-25/x", tmp_path) == tmp_path / "design_claude_2026-10-25" / "x"
    # an empty ROOT (a public clone): repo-internal paths are checked, the absent design tree is a warning only
    errs, warns = vc.check_registry(REG, check_paths=True, engine="builtin", root=tmp_path)
    assert errs == [] and any("not checked" in w and "design_claude_2026-10-25" in w for w in warns)
    # the design tree present but files missing: errors, and still none for repo: paths
    (tmp_path / "design_claude_2026-10-25").mkdir()
    errs, _ = vc.check_registry(REG, check_paths=True, engine="builtin", root=tmp_path)
    assert errs and not any("repo:" in e for e in errs), [e for e in errs if "repo:" in e]
    r = copy.deepcopy(REG)
    next(c for c in r["cases"] if c["id"] == "ref-v1/legacy")["evidence"].append(
        {"path": "repo:no/such/file.txt", "host": "local", "class": "[F]"})
    assert any("repo:no/such/file.txt" in e for e in vc.check_registry(r, check_paths=True, engine="builtin", root=tmp_path)[0])
    assert REG["legacy_code"]["path"] == "repo:legacy/demo_mef"
    assert vc._rel(vc.HERE / "reference" / "R1_abc1_key_numbers.json") == "repo:cases/reference/R1_abc1_key_numbers.json"


def test_external_data_policy_registered():
    m = REG["external_data"]["mendeley_rs6gw95g9y_v1"]
    assert m["lookup"][:2] == ["$AI4R_MENDELEY_DIR", "repo:data/external/mendeley_rs6gw95g9y_v1"]
    assert "CC BY-NC" in m["licence"] and m["doi"] == "10.17632/rs6gw95g9y.1"
    assert "AI4R_MENDELEY_DIR" in card("paper_2019/case1/A0p")["data_ref"]
    assert "removable" in REG["user_questions"]["E-Q5"]["policy"]


def test_cfgtopo_limits_cover_every_t3_limit_gate_and_bounds_are_checked():
    lim = card("derived/cfg2026-cfgtopo")["limits"]
    want = {g["id"] for g in GATES["gates"] if g.get("kind") == "limit"}
    assert want <= {x["gate_id"] for x in lim}
    cards = copy.deepcopy(REG["cases"])
    c = next(c for c in cards if c["id"] == "derived/cfg2026-cfgtopo")
    next(x for x in c["limits"] if x["gate_id"] == "T3-L-HS1")["bounds"] = [None, 60]
    next(x for x in c["limits"] if x["gate_id"] == "T3-L-GEN-PMAX")["enforcement"] = "inform"
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("T3-L-HS1: bounds" in e for e in errs) and any("T3-L-GEN-PMAX: enforcement" in e for e in errs)


def test_deviation_assumption_id_checked_without_assumptions():
    cards = copy.deepcopy(REG["cases"])
    c = next(c for c in cards if c["id"] == "paper_2019/case1/A0p")
    c["assumptions"] = []
    errs, _ = vc.check_registry(reg_with(cards), engine="builtin")
    assert any("DEV-A0P-01" in e and "not in assumptions" in e for e in errs)


@pytest.mark.parametrize("eh", ["sha", 5, {"sha256": "f" * 64, "lock_sha256": ["core"]}, ["x"]])
def test_malformed_env_hash_reports_schema_error_without_crash(eh):
    rec = synthetic_run()
    rec["environment"]["env_hash"] = eh
    assert vc.check_env_hash(eh) == ([], [])
    errs, _ = vc.check_run(rec, REG, "emitted", "builtin")
    assert errs                                   # the schema error, not a traceback


def test_runs_command_reports_missing_or_empty_inputs(tmp_path, capsys):
    assert vc.main(["runs", str(tmp_path / "missing")]) == 1
    assert "path not found" in capsys.readouterr().out
    assert vc.main(["runs", str(tmp_path)]) == 1
    assert "no run.json" in capsys.readouterr().out
    assert vc.main(["derive-provenance", str(tmp_path)]) == 1


# ================================================================ gates 1.1.0: convention-aware gating
def gate(gid, gates=GATES):
    return next(g for g in gates["gates"] if g["id"] == gid)


def row(net, check, max_abs, normalizer_value="nan", n=1, max_normalized=None):
    if max_normalized is None:
        try:
            max_normalized = float(max_abs) / float(normalizer_value)
        except (ValueError, ZeroDivisionError):
            max_normalized = "nan"
    return {"network": net, "check": check, "unit": "x", "n": str(n), "max_abs": str(max_abs),
            "normalizer_value": str(normalizer_value), "max_normalized": str(max_normalized)}


LEG = vc.state_conventions(GATES)                                   # unmodified Demo
EXACT = vc.state_conventions(GATES, "ref-v1/corrected")
H8 = "H8 global energy balance (enthalpy-exact sources) sum src - sum load - losses"
G3 = "G3 pipe law residual as equivalent pressure-drop error"
G3R = "G3 pipe law residual relative to own pipe drop (pipes with |dP^2|>1 kPa^2)"
H7 = "H7 source power: set/reported minus cp q (Ts - Tr) from flows"


def test_gates_110_convention_blocks():
    assert GATES["gates_version"] == "1.1.0" and vc.check_gates(GATES) == []
    ex = GATES["model_conventions"]["exact"]["gas_law"]
    assert ex["evaluator"]["visc_kind"] == "kinematic" and ex["pressure_in_law"] == "absolute"
    assert ex["p_offset_kPa"] == 101.325 and "v d / nu" in ex["reynolds"]
    assert GATES["model_conventions"]["legacy_0278"]["gas_law"]["p_offset_kPa"] == 0.0
    assert GATES["model_conventions"]["legacy_0278"]["mass_flow_kg_s_per_t_h"] == 0.278
    assert gate("T2-HC-TEMP-LEGACY")["model_convention"] == "legacy_0278"
    assert gate("T2-HC-TEMP-EXACT")["model_convention"] == "exact"
    assert gate("T2-HC-GLOBAL")["load_floor_MW"] == 1.0
    for gid in ("T2-G-LAW-DP", "T2-G-LAW-REL"):
        assert gate(gid)["row_convention"]["tags"] == {"exact": "corrected law"}
    assert set(GATES["profile_conventions"]) == set(vc.FALLBACK_PROFILE_CONVENTIONS)
    assert GATES["profile_conventions"] == vc.FALLBACK_PROFILE_CONVENTIONS     # the code fallback mirrors the file
    assert {g["id"]: g["threshold"] for g in GATES["gates"] if g["tier"] == "T2" and g["kind"] != "info"} == {
        "T2-E-NODAL": 1e-6, "T2-E-BRANCH": 1e-6, "T2-E-GLOBAL": 1e-6, "T2-G-BAL": 1e-2, "T2-G-LAW-DP": 1e-4,
        "T2-G-LAW-REL": 1e-5, "T2-HC-CONT": 1e-2, "T2-H-LOOP": 1e-6, "T2-HC-TEMP-LEGACY": 1e-3,
        "T2-HC-TEMP-EXACT": 1e-2, "T2-HC-LOADNODE-T": 1e-6, "T2-HC-LOAD": 1e-3, "T2-HC-SRC": 1e-3,
        "T2-HC-GLOBAL": 1e-3, "T2-CPL-FLOW": 1e-3, "T2-CPL-ALG": 1e-9}            # no threshold changed in 1.1.0
    assert sum("(v1.1)" in r["quantity"] for r in GATES["reconciliation"]) == 4


@pytest.mark.parametrize("mutate,expect", [
    (lambda g: gate("T2-HC-TEMP-EXACT", g).update(model_convention="exakt"), "model_convention 'exakt'"),
    (lambda g: gate("T2-E-NODAL", g).update(load_floor_MW=1.0), "only applies to kind rel_load"),
    (lambda g: gate("T2-HC-GLOBAL", g).update(load_floor_MW=-1), "must be a number >= 0"),
    (lambda g: gate("T2-G-LAW-DP", g)["row_convention"].update(dimension="gas"), "row_convention.dimension"),
    (lambda g: gate("T2-G-LAW-DP", g)["row_convention"].update(if_missing="pass"), "if_missing"),
    (lambda g: gate("T2-HC-SRC", g)["row_convention"].update(native="exact"), "native/tags"),
    (lambda g: g["model_conventions"]["exact"]["gas_law"].update(p_offset_kPa=0.0), "absolute pressure"),
    (lambda g: g["model_conventions"]["exact"]["gas_law"]["evaluator"].update(visc_kind="legacy"), "kinematic"),
    (lambda g: g["model_conventions"]["legacy_0278"]["gas_law"].pop("reynolds"), "needs 'reynolds'"),
    (lambda g: g["profile_conventions"].update({"x/y": {"model": "exact", "hs1": "?"}}), "profile_conventions.x/y"),
])
def test_check_gates_rejects_bad_convention_fields(mutate, expect):
    g = copy.deepcopy(GATES)
    mutate(g)
    assert any(expect in e for e in vc.check_gates(g)), vc.check_gates(g)


def test_state_conventions():
    assert LEG == {"engine_profile": "legacy/MAIN.m", "model": "legacy_0278", "hs1": "nodal", "source": "default"}
    assert (EXACT["model"], EXACT["hs1"]) == ("exact", "enthalpy_exact")
    c = vc.state_conventions(GATES, "iescore/legacy")
    assert (c["model"], c["hs1"]) == ("legacy_0278", "nodal")
    c = vc.state_conventions(GATES, "corrected")                    # bare name: engines disagree on hs1
    assert (c["model"], c["hs1"]) == ("exact", "mixed")
    c = vc.state_conventions(GATES, "nonsense/profile")
    assert (c["model"], c["hs1"]) == ("mixed", "mixed")
    c = vc.state_conventions(GATES, "ref-v1/legacy", patches_on=["R07", "M36"])          # mixed model patch set
    assert (c["model"], c["hs1"]) == ("mixed", "nodal")
    c = vc.state_conventions(GATES, "ref-v1/legacy", patches_on=["R11", "M20", "M21", "M36"])
    assert (c["model"], c["hs1"]) == ("exact", "enthalpy_exact")
    assert vc.state_conventions({}, "iescore/corrected")["model"] == "exact"           # code fallback
    assert vc.normalize_engine_profile("ref-v1-octave", "corrected") == "ref-v1/corrected"
    assert vc.normalize_engine_profile("legacy-MAIN.m") == "legacy/MAIN.m"
    assert vc.normalize_engine_profile("iescore/legacy") == "iescore/legacy"


def test_load_floor_judges_low_load_states_on_an_absolute_floor():
    g = gate("T2-HC-GLOBAL")
    summer = row("heat", H8, 4.4e-4, 0.30)                          # legacy-profile summer state [R review]
    assert summer["max_normalized"] and float(summer["max_normalized"]) > 1e-3       # 1.0.1 rule: fail
    v, den = vc.gate_value(g, summer, GATES)
    assert den == 1.0 and v == pytest.approx(4.4e-4)
    res = vc.apply_t2_gates([summer], GATES, LEG)
    assert res["status"] == "pass" and res["checks"][0]["normalizer"] == 1.0
    winter = row("heat", H8, 7.9e-4, 38.58)                          # R1: floor inactive
    assert vc.gate_value(g, winter, GATES)[0] == pytest.approx(7.9e-4 / 38.58)
    assert vc.gate_value(g, row("heat", H8, 4e-4, 0.0), GATES) == (pytest.approx(4e-4), 1.0)      # zero load
    assert vc.gate_value(g, row("heat", H8, 4e-4, "nan"), GATES) == (pytest.approx(4e-4), 1.0)    # no load
    assert vc.apply_t2_gates([row("heat", H8, 2e-3, 0.3)], GATES, LEG)["status"] == "fail"       # above the floor
    nofloor = copy.deepcopy(GATES); gate("T2-HC-GLOBAL", nofloor).pop("load_floor_MW")
    assert vc.apply_t2_gates([summer], nofloor, LEG)["status"] == "fail"                       # fallback = 1.0.1


def test_temperature_gates_follow_the_state_convention():
    rows = [row("heat", "H4 supply mixing (nodes with >=2 inflows)", 0.05, 50, n=2),
            row("heat", "H4c supply mixing with legacy 0.278 factor", 2e-4, 50, n=2)]
    res = vc.apply_t2_gates(rows, GATES, LEG)        # exact row is the convention shift: information
    assert res["status"] == "pass"
    ex = next(c for c in res["checks"] if c["gate_id"] == "T2-HC-TEMP-EXACT")
    assert ex["applicable"] is False and ex["pass"] is None and "model_convention" in ex["note"]
    res = vc.apply_t2_gates(rows, GATES, EXACT)      # the exact state is judged by the exact row
    assert res["status"] == "fail"
    assert next(c for c in res["checks"] if c["gate_id"] == "T2-HC-TEMP-LEGACY")["applicable"] is False
    mixed = vc.state_conventions(GATES, "nonsense")
    res = vc.apply_t2_gates(rows[1:], GATES, mixed)
    assert res["status"] == "not_evaluable" and any("not determined" in x for x in res["not_evaluated"])


def test_exact_gas_law_needs_rows_in_the_exact_convention():
    raw = [row("gas", G3, 0.5), row("gas", G3R, 0.01)]             # evaluator rows: legacy law at a corrected state
    res = vc.apply_t2_gates(raw, GATES, EXACT)
    assert res["status"] == "not_evaluable" and res["n_failed"] == 0
    assert any("T2-G-LAW-DP" in x and "exact" in x for x in res["not_evaluated"])
    tagged = raw + [row("gas", G3 + " [corrected law: Re = v d/nu, absolute P]", 2e-11),
                    row("gas", G3R + " (corrected law; pipes with |dP^2|>1 kPa^2)", 3e-9)]
    res = vc.apply_t2_gates(tagged, GATES, EXACT)
    assert res["status"] == "pass" and res["n_gated"] == 2
    assert all(c["applicable"] is (c["row_convention"] == "model=exact") for c in res["checks"])
    res = vc.apply_t2_gates(tagged, GATES, LEG)      # a legacy state: the legacy-law rows count, and they fail here
    assert res["status"] == "fail" and {c["gate_id"] for c in res["checks"] if c["pass"] is False} == {"T2-G-LAW-DP", "T2-G-LAW-REL"}


def test_heat_slack_element_follows_the_reported_hs1_definition():
    ref_legacy = vc.state_conventions(GATES, "ref-v1/legacy")
    raw = [row("heat", H7, 0.0177, 38.58, n=3), row("cold", "C7 source power: set/reported minus cp q (Ts - Tr) from flows", 1e-6, 8)]
    res = vc.apply_t2_gates(raw, GATES, ref_legacy)
    assert res["status"] == "not_evaluable" and res["n_failed"] == 0          # never a false reject, never a pass
    assert next(c for c in res["checks"] if c["network"] == "cold")["applicable"] is True
    adapted = raw + [row("heat", "H7 source power: reported minus enthalpy-exact (slack) / cp q (Ts - Tr) (fixed sources)", 3e-5, 38.58, n=3)]
    res = vc.apply_t2_gates(adapted, GATES, ref_legacy)
    assert res["status"] == "pass"
    assert vc.apply_t2_gates(raw, GATES, LEG)["status"] == "fail"             # nodal HS1 engine: the raw row counts


def test_balance_row_in_state_convention_preferred():
    rows = [row("heat", H8, 7.9e-4, 0.5),
            row("heat", "H8 global energy balance (enthalpy-exact sources, legacy 0.278 convention) sum src - sum load - losses", 1e-6, 0.5)]
    res = vc.apply_t2_gates(rows, GATES, LEG)
    assert [c["applicable"] for c in res["checks"]] == [False, True] and res["status"] == "pass"
    res = vc.apply_t2_gates(rows, GATES, EXACT)
    assert [c["applicable"] for c in res["checks"]] == [True, False]


def test_gates_without_convention_keys_fall_back_to_101_behaviour():
    g = copy.deepcopy(GATES)
    for k in ("model_conventions", "profile_conventions", "convention_defaults", "patch_rules", "convention_rules"):
        g.pop(k, None)
    for x in g["gates"]:
        for k in ("model_convention", "row_convention", "load_floor_MW"):
            x.pop(k, None)
    conv = vc.state_conventions(g)
    assert (conv["model"], conv["hs1"]) == ("legacy_0278", "nodal")
    rows = [row("heat", "H4 supply mixing (nodes with >=2 inflows)", 0.05, 50, n=2), row("gas", G3, 1e-7)]
    res = vc.apply_t2_gates(rows, g, conv)
    assert res["status"] == "fail" and all(c["applicable"] for c in res["checks"])


def test_build_report_reads_conventions_from_run_json_and_override(tmp_path):
    rows = GOOD_ROWS + ["gas,G3 pipe law residual as equivalent pressure-drop error,kPa,104,2.5e-07,0,G1,,nan,nan,[R],\n"]
    d = make_run_dir(tmp_path / "a", rows)
    rep = vc.build_report(d, REG, GATES)
    assert rep["T2"]["conventions"]["engine_profile"] == "legacy/MAIN.m" and rep["T2"]["status"] == "pass"
    for engine in ENGINES:
        assert vc.validate(rep, REPORT, engine) == []
    rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
    rec["engine"] = {"id": "ref-v1", "profile": "corrected"}
    (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    rep = vc.build_report(d, REG, GATES)
    assert rep["T2"]["conventions"]["model"] == "exact" and rep["T2"]["status"] == "not_evaluable"
    assert rep["overall"] == "NOT_EVALUABLE" and any("T2 not evaluated" in n for n in rep["notes"])
    for engine in ENGINES:
        assert vc.validate(rep, REPORT, engine) == []
    rep = vc.build_report(d, REG, GATES, engine_profile="iescore/legacy")
    assert rep["T2"]["conventions"]["source"] == "override" and rep["T2"]["status"] == "pass"
    assert vc.run_engine_profile({"engine": "ref-v1/legacy"})[0] == "ref-v1/legacy"      # ies134.refv1 record style
    assert vc.run_engine_profile({"engine_profile": "iescore/corrected"})[0] == "iescore/corrected"
    assert vc.run_engine_profile({})[0] is None


def test_engine_profile_from_workspace_ref_meta(tmp_path):
    sio = pytest.importorskip("scipy.io")
    d = make_run_dir(tmp_path / "w", GOOD_ROWS)
    sio.savemat(str(d / "legacy_ws.mat"), {"ref_meta": {"profile": "corrected", "patches_on": ["R11", "M20", "M21", "M36"]}})
    ep, pon, src = vc.run_engine_profile(json.loads((d / "run.json").read_text(encoding="utf-8")), d)
    assert ep == "ref-v1/corrected" and set(pon) == {"R11", "M20", "M21", "M36"} and "ref_meta" in src


def test_r1_class_run_reports_42_gated_rows():
    run = vc.DEFAULT_RUNS / "efts_chain_abc1"
    if not (run / "eval" / "residual_summary.csv").exists():
        pytest.skip("env_cli R1-class run not present on this host")
    rep = vc.build_report(run, REG, GATES)
    assert rep["overall"] == "ACCEPT" and rep["T2"]["n_gated"] == 42 and rep["T2"]["n_failed"] == 0
    # n_gated counts exactly the checks with a Boolean pass (fix_runner F8: 43 vs 42 before)
    assert rep["T2"]["n_gated"] == sum(isinstance(c["pass"], bool) for c in rep["T2"]["checks"])
    info = [c for c in rep["T2"]["checks"] if c["gate_id"] == "T2-HC-TEMP-EXACT"]
    assert len(info) == 6 and not any(c["applicable"] for c in info)


def test_report_and_evidence_mirrors(tmp_path):
    """Reports and evidence that have byte-identical copies under docs/ resolve in a clone without the design tree."""
    (tmp_path / "design_claude_2026-10-25").mkdir()
    errs, _ = vc.check_registry(REG, check_paths=True, engine="builtin", root=tmp_path)
    assert not any("report 'critic'" in e or "report 'A_review'" in e for e in errs)
    assert not any("heat_failures/report.md" in e for e in errs)
    for k, m in REG["report_mirrors"].items():     # a public release may remove a mirror inside a removable item
        assert k in REG["reports"] and (vc.resolve_path(m).exists()
                                        or (vc.public_release_mode() and vc.removed_for_release(m))), k
    r = copy.deepcopy(REG)
    r["report_mirrors"]["no_such_report"] = "repo:README.md"
    assert any("report_mirrors.no_such_report" in e for e in vc.check_registry(r, engine="builtin")[0])
    # a differing copy is reported as a warning when both exist
    (tmp_path / "x.md").write_text("a", encoding="utf-8")
    r = copy.deepcopy(REG)
    r["reports"]["critic"] = "x.md"
    _, warns = vc.check_registry(r, check_paths=True, engine="builtin", root=tmp_path)
    assert any("report 'critic': repository copy" in w for w in warns)


def test_gates_without_rows_are_listed_and_optionally_enforced(tmp_path):
    res = vc.apply_t2_gates([row("heat", H8, 1e-4, 38.58)], GATES, LEG)
    assert res["status"] == "pass" and "T2-E-NODAL" in res["gates_without_rows"]
    assert "T2-HC-TEMP-EXACT" not in res["gates_without_rows"]          # not applicable to a legacy state
    res = vc.apply_t2_gates([row("heat", H8, 1e-4, 38.58)], GATES, LEG, require_rows=True)
    assert res["status"] == "not_evaluable" and any("T2-E-NODAL" in x for x in res["not_evaluated"])
    d = make_run_dir(tmp_path / "s", GOOD_ROWS)
    rep = vc.build_report(d, REG, GATES)
    assert rep["T2"]["status"] == "pass" and any("no residual row" in n for n in rep["notes"])
    assert vc.build_report(d, REG, GATES, require_all_gates=True)["overall"] == "NOT_EVALUABLE"
    for engine in ENGINES:
        assert vc.validate(rep, REPORT, engine) == []


# ---------------------------------------------------------------- round 2: encoding, CLI defaults, versions, policy
def _non_ascii_gate_text():
    refs = [g.get("source", {}).get("ref", "") for g in GATES["gates"]]
    txt = next((r for r in refs if any(ord(ch) > 127 for ch in r)), None)
    assert txt, "gates_v1.yaml has no non-ASCII source text any more; pick another probe"
    return txt


def test_json_outputs_are_written_as_utf8(tmp_path, monkeypatch):
    """build-report / derive-provenance --out must not depend on the locale (cp1252 cannot encode the T3 source refs,
    cp936 writes bytes that a UTF-8 reader rejects): every text write names its encoding."""
    import builtins
    import pathlib
    d = make_run_dir(tmp_path / "r", GOOD_ROWS)
    real_open, real_write_text = builtins.open, pathlib.Path.write_text

    def strict_open(file, mode="r", *a, **k):
        if any(m in mode for m in "wax") and "b" not in mode:
            assert (len(a) >= 2 and a[1]) or k.get("encoding"), f"text write without encoding: {file}"
        return real_open(file, mode, *a, **k)

    def strict_write_text(self, data, encoding=None, *a, **k):
        assert encoding, f"Path.write_text without encoding: {self}"
        return real_write_text(self, data, encoding, *a, **k)

    monkeypatch.setattr(vc, "open", strict_open, raising=False)            # module global shadows the builtin
    monkeypatch.setattr(pathlib.Path, "write_text", strict_write_text)
    out = tmp_path / "rep.json"
    assert vc.main(["build-report", str(d), "--out", str(out), "--engine", "builtin"]) == 0
    text = out.read_bytes().decode("utf-8")                                  # strict: raises on non-UTF-8 bytes
    assert _non_ascii_gate_text() in text and json.loads(text)["overall"] == "ACCEPT"
    outd = tmp_path / "many"
    assert vc.main(["build-report", str(d), str(make_run_dir(tmp_path / "r2", GOOD_ROWS)), "--out", str(outd),
                    "--engine", "builtin"]) == 0
    assert all(json.loads(p.read_bytes().decode("utf-8")) for p in outd.glob("*.validation.json"))
    prov = tmp_path / "prov.json"
    vc.main(["derive-provenance", str(d), "--out", str(prov), "--engine", "builtin"])
    assert json.loads(prov.read_bytes().decode("utf-8"))[0]["run_json"].endswith("run.json")


@pytest.mark.parametrize("loc", ["zh_CN.GBK", "en_US.ISO8859-1", "C.ISO-8859-1"])
def test_build_report_under_a_non_utf8_locale(tmp_path, loc):
    """The re-review's reproduction: a Western (cp1252-like) or Chinese (cp936) locale. Skips where the locale is
    not installed (most Linux servers), since Python then falls back to UTF-8."""
    import os
    import subprocess
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LC_", "PYTHONUTF8"))} | \
        {"LC_ALL": loc, "LANG": loc, "PYTHONUTF8": "0", "PYTHONIOENCODING": "utf-8"}
    enc = subprocess.run([sys.executable, "-c", "import locale; print(locale.getpreferredencoding(False))"],
                         env=env, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace").stdout.strip()
    if enc.lower().replace("-", "") in ("utf8", "") or "ascii" in enc.lower():
        pytest.skip(f"locale {loc} not available here (preferred encoding {enc!r})")
    d = make_run_dir(tmp_path / "r", GOOD_ROWS)
    out = tmp_path / "rep.json"
    p = subprocess.run([sys.executable, str(vc.HERE / "validate_cases.py"), "build-report", str(d), "--out", str(out),
                        "--engine", "builtin"], env=env, capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace")
    assert p.returncode == 0 and "Traceback" not in p.stderr, (enc, p.stderr[-2000:])
    assert _non_ascii_gate_text() in out.read_bytes().decode("utf-8")


def test_default_command_and_prog(capsys):
    assert vc.default_command([]) == ["all"]
    assert vc.default_command(["--check-paths"]) == ["all", "--check-paths"]
    assert vc.default_command(["--engine", "builtin", "gates"]) == ["--engine", "builtin", "gates"]   # command kept
    assert vc.default_command(["--help"]) == ["--help"] and vc.default_command(["gates"]) == ["gates"]
    assert vc.default_command(["--check-paths", "validate"]) == ["--check-paths", "all"]
    assert vc.default_command(["validate"]) == ["all"] and vc.default_command(["--out=x.json"]) == ["all", "--out=x.json"]
    assert vc.default_command(["--gates", "g.yaml", "build-report", "d"]) == ["--gates", "g.yaml", "build-report", "d"]
    assert vc.main(["--engine", "builtin"]) == 0                       # options only = all
    out = capsys.readouterr().out
    assert "registry (" in out and "gates (" in out
    with pytest.raises(SystemExit) as e:
        vc.main(["--help"], prog="python -m ies134 registry")
    assert e.value.code == 0 and "usage: python -m ies134 registry" in capsys.readouterr().out


def test_engine_cards_name_the_current_package_version(tmp_path):
    vers = vc.engine_versions()
    init = vc.REPO / "iescore" / "iescore" / "__init__.py"
    if init.exists():
        assert vers.get("iescore") and f'"{vers["iescore"]}"' in init.read_text(encoding="utf-8")
        for cid in ("iescore/legacy", "iescore/corrected"):
            assert f"iescore {vers['iescore']}" in card(cid)["engine"]["version"]
    errs, _ = vc.check_registry(REG, engine="builtin", versions={"iescore": "9.9.9"})
    assert sorted(e.split(":")[0] for e in errs if "current package version" in e) == ["iescore/corrected", "iescore/legacy"]
    assert not [e for e in vc.check_registry(REG, engine="builtin", versions={})[0] if "package version" in e]
    f = tmp_path / "__init__.py"
    f.write_text('"""x"""\n__version__ = "1.2.3"\n', encoding="utf-8")
    assert vc.engine_versions({"x": f, "y": tmp_path / "missing.py"}) == {"x": "1.2.3"}


def test_missing_t1_reference_is_not_run(tmp_path):
    g = copy.deepcopy(GATES)
    g["determinism"]["references"]["legacy/asis/abc1"]["key_numbers"] = "reference/no_such_snapshot.json"
    rep = vc.build_report(make_run_dir(tmp_path / "r", GOOD_ROWS), REG, g)
    assert rep["T1"]["status"] == "not_run" and "not present" in rep["T1"]["failures"][0]
    assert vc.validate(rep, REPORT, "builtin") == []


def test_release_policy_is_stated_as_required_and_licences_pending():
    q5 = REG["user_questions"]["E-Q5"]
    assert q5["policy"].startswith("REQUIRED") and "policy_status" in q5 and "licence_status" in q5
    rl = REG["release_licensing"]
    assert rl["manifest"] == "repo:RELEASE_LICENSING.yaml" and "pending" not in rl     # one manifest, no copy here
    m = vc.load_release_manifest()
    by_path = {it["path"]: it for it in m["items"]}
    for need, decision in (("adapters/octave/ref_v1/ref_v1_engine.m", "undecided"),
                           ("cases/reference/iescore_legacy_abc1-4.json", "undecided"),
                           ("adapters/octave/ref_v1/tests/fixtures/", "undecided"),
                           ("cases/reference/R1_abc1_key_numbers.json", "undecided"),
                           ("legacy/", "remove"), ("data/external/mendeley_rs6gw95g9y_v1/", "remove"),
                           ("iescore/iescore/examples/case9_electric.json", "keep_notice")):
        assert by_path[need]["decision"] == decision, need
    errs, warns = vc.check_release_manifest(m)
    assert errs == [] and all("removed for the public release" in w for w in warns)   # warnings only in a public tree
    assert m.get("release_tree") in ("private", "public") and (warns == [] or vc.public_release_mode(m))
    assert by_path["adapters/octave/ref_v1/ref_v1_engine.m"]["removable_for_public_release"] is False
    assert "/Users/" not in str(REG.get("root"))                     # no personal absolute root in the public file


def test_release_manifest_checks_and_removed_evidence_is_a_warning_only_in_a_public_tree(tmp_path, monkeypatch):
    """A missing removable item, or a missing repo: path inside one, is a warning only in the explicit public-release
    mode (--public-release, $AI4R_PUBLIC_RELEASE=1, or `release_tree: public` in the manifest, which
    public_release_sim writes into its copy). In the private repository it is an error (review, round 2: an
    accidentally deleted cases/reference/iescore_legacy_abc1-4.json no longer failed `registry --check-paths`)."""
    monkeypatch.delenv(vc.PUBLIC_RELEASE_ENV, raising=False)
    m = vc.load_release_manifest()
    assert vc.removed_for_release("repo:cases/reference/iescore_legacy_abc1-4.json", m)
    assert vc.removed_for_release("repo:legacy/demo_mef/MAIN.m", m) == "legacy"
    assert vc.removed_for_release("repo:adapters/octave/ref_v1/ref_v1_engine.m", m) is None   # not removable
    assert vc.removed_for_release("design_claude_2026-10-25/x", m) is None
    bad = {"release_tree": "staging",
           "items": [{"id": "a", "path": "/abs", "what": "w", "terms": "t", "decision": "maybe",
                      "removable_for_public_release": "yes"},
                     {"id": "b", "path": "no/such/thing", "what": "w", "terms": "t", "decision": "remove",
                      "removable_for_public_release": False}]}
    e, _w = vc.check_release_manifest(bad)
    joined = " | ".join(e)
    for token in ("decision 'maybe'", "true or false", "repository-relative", "why_not_removable", "not present",
                  "release_tree 'staging'"):
        assert token in joined, token
    # a removable item that is absent: error in the private tree, warning in the public tree
    gone = {"items": [{"id": "g", "path": "no/such/removable/", "what": "w", "terms": "t", "decision": "remove",
                       "removable_for_public_release": True, "when_removed": ["nothing"]}]}
    e, w = vc.check_release_manifest(gone, public_release=False)
    assert any("not a public-release tree" in x for x in e) and w == []
    e, w = vc.check_release_manifest(gone, public_release=True)
    assert e == [] and any("removed for the public release" in x for x in w)
    assert not vc.public_release_mode(gone) and vc.public_release_mode(dict(gone, release_tree="public"))
    monkeypatch.setenv(vc.PUBLIC_RELEASE_ENV, "1")
    assert vc.public_release_mode(gone) and not vc.public_release_mode(gone, flag=False)
    monkeypatch.delenv(vc.PUBLIC_RELEASE_ENV)
    # a card whose repo: evidence lies in a removable item that is missing
    reg = copy.deepcopy(REG)
    card = next(c for c in reg["cases"] if c["id"].startswith("iescore/"))
    card.setdefault("evidence", []).append({"path": "repo:cases/reference/no_such_removed_snapshot.json",
                                            "host": "local", "class": "[R]"})
    m2 = copy.deepcopy(m)
    m2["release_tree"] = "private"
    m2["items"].append({"id": "x", "path": "cases/reference/no_such_removed_snapshot.json", "what": "w", "terms": "t",
                        "decision": "remove", "removable_for_public_release": True, "when_removed": ["nothing"]})
    monkeypatch.setattr(vc, "load_release_manifest", lambda path=vc.RELEASE_MANIFEST: m2)

    def run(**kw):
        return vc.check_registry(reg, check_paths=True, engine="builtin", root=tmp_path, **kw)
    for errs, warns in (run(), run(public_release=False)):          # private repository: an accidental deletion
        assert any("no_such_removed_snapshot" in x and "evidence path missing" in x for x in errs)
        assert not any("removed for the public release" in w and "no_such_removed_snapshot" in w for w in warns)
    monkeypatch.setenv(vc.PUBLIC_RELEASE_ENV, "1")
    variants = [run(), run(public_release=True)]
    monkeypatch.delenv(vc.PUBLIC_RELEASE_ENV)
    m2["release_tree"] = "public"
    variants.append(run())
    for errs, warns in variants:                                     # public tree: removed on purpose
        assert not any("no_such_removed_snapshot" in x for x in errs)
        assert any("removed for the public release" in w and "no_such_removed_snapshot" in w for w in warns)


def test_registry_cli_public_release_flag(tmp_path, monkeypatch):
    """`registry --public-release` is accepted wherever it stands and is not mistaken for the command."""
    monkeypatch.delenv(vc.PUBLIC_RELEASE_ENV, raising=False)
    assert vc.default_command(["--public-release", "--check-paths"]) == ["all", "--public-release", "--check-paths"]
    assert vc.default_command(["--public-release", "validate"]) == ["--public-release", "all"]
    seen = {}
    real = vc.check_registry
    monkeypatch.setattr(vc, "check_registry", lambda *a, **k: seen.update(k) or real(*a, **k))
    assert vc.main(["registry", "--engine", "builtin", "--public-release"]) == 0
    assert seen["public_release"] is True
    assert vc.main(["registry", "--engine", "builtin"]) == 0 and seen["public_release"] is None


def test_rqa_card_names_the_frozen_split_commitment():
    """The H1 holdout criterion must name the split the frozen spec commits to (D-H2000 v2 since 2026-10-26; the split
    file is out of git, so the evidence points at its .sha256 commitment, which every clone holds)."""
    spec_p = vc.REPO / "research" / "templates" / "spec_rqa_heat_methods.yaml"
    sha_p = vc.REPO / "research" / "rqa" / "split_D-H2000.json.sha256"
    if not (spec_p.exists() and sha_p.exists()):
        pytest.skip("RQ-A spec or split commitment not present")
    m = __import__("re").search(r"^\s*split_sha256:\s*([0-9a-f]{64})", spec_p.read_text(encoding="utf-8"), __import__("re").M)
    assert m, "spec has no split_sha256"
    committed = sha_p.read_text(encoding="utf-8").split()[0]
    assert committed == m.group(1), "spec and .sha256 commitment disagree"
    rqa = card("research/RQ-A")
    h1 = next(a for a in rqa["acceptance"] if a["id"] == "H1")
    assert committed[:8] in h1["rule"] and committed[:8] in rqa["status_basis"] and committed[:8] in rqa["data_ref"]
    ev = {e["path"] for e in rqa["evidence"]}
    assert "repo:research/rqa/split_D-H2000.json.sha256" in ev and "repo:research/rqa/split_D-H2000.json" not in ev


def test_legacy_inject_identity_template_matches_iescore():
    """Review (iescore/registry): the registry template for dataset-injection identities must be the format that
    iescore >= 0.3.0 computes from the row content. Built from synthetic rows (no legacy data needed)."""
    import re as _re
    np = pytest.importorskip("numpy")
    try:
        from iescore import ies134 as ie
    except ImportError:
        pytest.skip("iescore not importable")
    card = next(c for c in REG["cases"] if c["id"] == "derived/legacy-inject")
    tpl = card["instance_id_template"]
    assert set(_re.findall(r"\{(\w+)\}", tpl)) <= set(card["parameters"]) | {"ts"}
    pat = {"ts": r"2019-\d\d-\d\dT\d\d:\d\d", "wtpv": "|".join(card["parameters"]["wtpv"]),
           "q_rule": "|".join(_re.escape(q) for q in card["parameters"]["q_rule"]), "rows_sha12": r"[0-9a-f]{12}"}
    rx = _re.compile("^" + _re.sub(r"\\\{(\w+)\\\}", lambda m: f"(?:{pat[m.group(1)]})", _re.escape(tpl)) + "$")
    raw = {"bus": np.zeros((133, 13))}                 # Pd = 0 -> qs ratio 0 -> Q = 0 follows the declared rule
    sizes = {"P": 58, "Q": 58, "H": 52, "G": 50, "C": 4, "WT": 5, "PV": 15}
    rows = {k: np.linspace(0.1, 1.0, n) for k, n in sizes.items()}
    rows["Q"] = np.zeros(58)
    meta = {"q_rule": "qs", "point": "2019-03-29T00:15", "wtpv": "v2025"}
    ident = ie.inject_base_identity(raw, rows, meta)
    assert rx.match(ident), (ident, tpl)
    rows["Q"] = np.ones(58)                            # Q not from the rule -> q-custom, still the same template
    assert rx.match(ie.inject_base_identity(raw, rows, meta))
    assert ie.INJECT_FAMILY == card["id"]


def test_redaction_never_rewrites_normal_text():
    """Release round 3: a path is rewritten only where it starts a path. URLs, relative paths, CLI flags, prose and
    placeholders stay as they are; host:path, file://, brackets and non-ASCII text right before a path still count."""
    keep = ["see https://example.com/home/page and https://github.com/Users/guide",
            "relative docs/home/x, ./Users/y, ~/home/z and a/b/home/c",
            "use --home-dir and a -home-made flag; --Users-only is not a path either",
            "the /home and /Users directories; host:/homeless; /home/<user>/code is a placeholder",
            "C:/tmp/claude-x and /tmp/ai4r_slots_k and ~/.claude/projects (bare deny root)",
            "<HOME>/code, <ROOT>/x and -<HOME>-ARIS are already redacted"]
    for t in keep:
        assert vc.redact_local_paths(t) == t, t
    cases = {"file:///Users/someone/x.html": "file://<HOME>/x.html",
             "\u89c1/Users/someone/ARIS/research/AI_for_Research/x": "\u89c1<ROOT>/x",
             "(/home/user/code) [/Users/a.b/x] `/home/user`": "(<HOME>/code) [<HOME>/x] `<HOME>`",
             "/var/folders/ab/cdef/T/ai4r_final_x and /private/var/folders/ab/cd/T": "<TMP>/ai4r_final_x and <TMP>",
             "projects/-home-ef and -home-ef-code and -Users-someone": "projects/-<HOME> and -<HOME>-code and -<HOME>"}
    for t, want in cases.items():
        assert vc.redact_local_paths(t) == want, t
        assert vc.redact_local_paths(want) == want
    assert not vc.LOCAL_PATH_RESIDUAL.search(" ".join(keep))
    assert all(vc.LOCAL_PATH_RESIDUAL.search(t) for t in ("x /Users/a", "h:/home/b/c", "/private/tmp/claude-501/x",
                                                          "/var/folders/ab/"))


def test_report_copies_are_redacted_and_still_match(tmp_path):
    """docs/evidence copies carry no absolute local paths (user names); a redacted copy matches its original."""
    t = ("see /Users/someone/ARIS/research/AI_for_Research/ai4r-ies134/cases and compute-host:/home/user/code/x, "
         "gpu-host:/home/user/, /private/tmp/claude-501/-Users-someone/abc/scratch and /tmp/ai4r_slots_k")
    r = vc.redact_local_paths(t)
    assert r == ("see <ROOT>/ai4r-ies134/cases and compute-host:<HOME>/code/x, gpu-host:<HOME>/, <TMP>/abc/scratch and "
                 "/tmp/ai4r_slots_k")
    # agent-CLI state is redacted as a whole (no session file names, no user name in Claude's encoded directories)
    t2 = ("excerpt in /Users/someone/.claude/projects/-Users-someone/0a1b-2c3d/tool-results/abc123.txt; also "
          "<HOME>/.claude/projects/-Users-someone/<session>/tool-results/x.txt, ~/.codex/sessions/2026/10/r.jsonl "
          "and /home/user/.codex/archived_sessions/x (deny paths ~/.claude/projects, ~/.codex/sessions); project dir "
          "-Users-someone-ARIS; /Users/someone/.claude/settings.json stays a home path")
    r2 = vc.redact_local_paths(t2)
    assert r2 == ("excerpt in <AGENT_STATE>; also <AGENT_STATE>, <AGENT_STATE> and <AGENT_STATE> (deny paths "
                  "~/.claude/projects, ~/.codex/sessions); project dir -<HOME>-ARIS; <HOME>/.claude/settings.json "
                  "stays a home path")
    assert vc.redact_local_paths(r2) == r2 and "someone" not in r2 and "tool-results" not in r2
    a, b, c = tmp_path / "orig.md", tmp_path / "copy.md", tmp_path / "other.md"
    a.write_text(t, encoding="utf-8")
    b.write_text(r, encoding="utf-8")
    c.write_text(r + " changed", encoding="utf-8")
    assert vc.same_report_copy(a, b) and vc.same_report_copy(a, a) and not vc.same_report_copy(a, c)
    import importlib.util as ilu
    spec = ilu.spec_from_file_location("ai4r_copy_reports", vc.REPO / "docs" / "evidence" / "copy_reports.py")
    cr = ilu.module_from_spec(spec)
    spec.loader.exec_module(cr)
    assert cr.residual_paths() == []                     # every file under docs/evidence/ is redacted
