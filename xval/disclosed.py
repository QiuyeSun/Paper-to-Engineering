"""The partial executions under policy_v1 that policy_v2 discloses (scouting_disclosure.seen_before_registration,
the entry 'import for policy_v2, verification runs of the import's fix rounds ...'; signoff item SO-7: "logged as
executions under policy_v1").

Repository regression tests that were not yet guarded ran parts of two version-1 gates with the engine at its
defaults. Each run below is imported as one record, flagged partial, with the outcome the disclosure reports
(passed; pytest reported no metric value), under policy_v1 and the gate's version-1 registration digest, with
evidence class F (the policy text, file:line; the harness did not observe the runs). Every record quotes the
fragments of the disclosure it rests on, and the import refuses to write anything unless every fragment occurs in
the disclosure entry of the policy file. Rule R13 then places them: IES134-LEG-DEFAULT is carried unchanged into
version 2 (same registration digest), so its two runs belong to its history; IES134-LEG-TIGHT is changed by version 2,
so its runs stay under its version-1 entry.

The runs: round 1 (IMPORT-fix, Mac) and round 2 (next fix round, Mac) of both gates; for IES134-LEG-TIGHT also the
two compute-host root-suite runs of the interrupted round 3 (logs ifix4 and ifix4_final, "960 passed and 36 skipped each":
two executions of the test, so two records; the disclosure counts them as one round) and the compute-host root-suite run of
round 4 (fix4b). The repository was at 9c6fbf7 with the import uncommitted (the reports name HEAD 9c6fbf7); the diff
of those trees was not recorded. Each record names the quantities the disclosure says the run evaluated, with their
tolerances under version 1 (the extra entries of IES134-LEG-TIGHT at the pinned table's values), and the states the
tests compare (abc 1-4).
"""
from __future__ import annotations

AREA = "policy_v1_disclosed"
POLICY_FILE = "policy_v2.yaml"          # the disclosing file
RUN_POLICY_VERSION = "1.0.0"            # the version in force when the runs were made
ENTRY_START = "import for policy_v2, verification runs of the import's fix rounds"
COMMON_FRAGMENTS = ("All passed; pytest reported only the outcome, no metric value.",
                    "The SO-7 manifest logs these runs as partial executions under policy_v1 (passed)",
                    "with the engine at its defaults (profile legacy, topology DEMO)")
THREE_FILES = ("iescore/tests/test_iescore_friction.py iescore/tests/test_iescore_electric.py "
               "iescore/tests/test_iescore_legacy_reference.py")
REPO_AT_RUN = {"source": "disclosure", "commit": "9c6fbf7",
               "commit_basis": "HEAD of the repository during the policy_v2 import (s6a2a_fix3_result.json and "
                               "s6a2a_fix4b_result.json record HEAD 9c6fbf7), the import uncommitted on top of it",
               "dirty": True, "diff_sha256": None, "untracked": None, "untracked_sha256": None,
               "note": "the diff and the untracked files of the tree that ran were not recorded"}
LEG_TIGHT_ALL = ("heat_m_t_h", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW", "cold_m_t_h", "cold_Ts_K",
                 "cold_Tr_K", "gas_P_kPa", "gas_f_m3_h", "gas_f_m3_h@zero_demand_leaves", "el_Vm_pu", "el_Va_deg",
                 "table:gen_Pg", "table:gen_Qg", "table:CCHP_C", "table:CCHP_E", "table:CCHP_G", "table:GS1_G")
LEG_TIGHT_GUARDED = tuple(q for q in LEG_TIGHT_ALL if not q.startswith("heat_"))
LEG_DEFAULT_HEAT = ("heat_m_t_h", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW")
ABC_STATES = ("abc1", "abc2", "abc3", "abc4")    # the tests compare abc 1-4 (test_r1_key_numbers_snapshot: abc 1)
R1_REPORT = "design_claude_2026-10-25/experiments/s6_xval/s6a2a_result.json, third entry"
R2_REPORT = "design_claude_2026-10-25/experiments/s6_xval/s6a2a_fix3_result.json, first entry"
R4_REPORT = "design_claude_2026-10-25/experiments/s6_xval/s6a2a_fix4b_result.json, first entry"

RUNS = [
    {"execution_id": "v1disclosed-IES134-LEG-DEFAULT-round1", "gate_id": "IES134-LEG-DEFAULT", "round": "1",
     "host": {"alias": "Mac"}, "command": f"python3 -m pytest {THREE_FILES} (AI4R_S6_GATE_RUN unset)",
     "summary": "69 passed, 6 skipped", "report": R1_REPORT,
     "tests": ["test_default_differences_equal_the_legacy_stopping_error", "test_r1_key_numbers_snapshot",
               "test_legacy_profile_reproduces_octave_state (heat entries m_pipeH, Ts_H, Tr_H, HS1_H of its tight "
               "comparison)"],
     "quantities": LEG_DEFAULT_HEAT,
     "reason": "partial execution under policy_v1 (rule R13): the engine at its defaults held to the default legacy "
               "heat states through two unguarded regression tests (heat flows abc 1-4; abc 1 heat flows and HS1) and "
               "through the heat entries of the tight comparison at bounds that, with the reference's default-tight "
               "gaps, decide the gate; not the gate's own comparison, so not a complete run",
     "fragments": ["(1) The IMPORT-fix round (its report: design_claude_2026-10-25/experiments/s6_xval/s6a2a_result.json, "
                   "third entry; Mac, pytest on iescore/tests/test_iescore_friction.py, test_iescore_electric.py and "
                   "test_iescore_legacy_reference.py, run(s) recorded there: 69 passed, 6 skipped)",
                   "test_default_differences_equal_the_legacy_stopping_error", "test_r1_key_numbers_snapshot",
                   "of IES134-LEG-DEFAULT (rounds 1 and 2), carried unchanged into version 2 with that history"]},
    {"execution_id": "v1disclosed-IES134-LEG-DEFAULT-round2", "gate_id": "IES134-LEG-DEFAULT", "round": "2",
     "host": {"alias": "Mac"}, "command": f"python3 -m pytest {THREE_FILES} (AI4R_S6_GATE_RUN unset)",
     "summary": "67 passed, 8 skipped", "report": R2_REPORT,
     "tests": ["test_legacy_profile_reproduces_octave_state (heat entries m_pipeH, Ts_H, Tr_H, HS1_H of its tight "
               "comparison)"],
     "quantities": LEG_DEFAULT_HEAT,
     "reason": "partial execution under policy_v1 (rule R13): the heat entries of the tight comparison of "
               "test_legacy_profile_reproduces_octave_state, with the engine at its defaults, at bounds that decide "
               "the gate with the reference's default-tight gaps; not the gate's own comparison",
     "fragments": ["(2) The next fix round (its report: design_claude_2026-10-25/experiments/s6_xval/"
                   "s6a2a_fix3_result.json, first entry; Mac, the same three files, run(s) recorded there: 67 passed, "
                   "8 skipped, the first two tests guarded by then)",
                   "the same tight heat entries of test_legacy_profile_reproduces_octave_state again"]},
    {"execution_id": "v1disclosed-IES134-LEG-TIGHT-round1", "gate_id": "IES134-LEG-TIGHT", "round": "1",
     "host": {"alias": "Mac"}, "command": f"python3 -m pytest {THREE_FILES} (AI4R_S6_GATE_RUN unset)",
     "summary": "69 passed, 6 skipped", "report": R1_REPORT,
     "tests": ["test_legacy_profile_reproduces_octave_state (its whole tight comparison)"],
     "quantities": LEG_TIGHT_ALL,
     "reason": "partial execution under policy_v1 (rule R13): the whole tight comparison held the engine at its "
               "defaults, not at v1's registered tight settings, to the gate's reference at its bounds",
     "fragments": ["the whole tight comparison of test_legacy_profile_reproduces_octave_state (abc 1-4 against the "
                   "tight states at the bounds of test_tolerances.tight, which are IES134-LEG-TIGHT's)",
                   "of IES134-LEG-TIGHT (rounds 1 to 4; the engine at its defaults, not at v1's registered tight "
                   "settings, so none is a complete run of that gate)"]},
    {"execution_id": "v1disclosed-IES134-LEG-TIGHT-round2", "gate_id": "IES134-LEG-TIGHT", "round": "2",
     "host": {"alias": "Mac"}, "command": f"python3 -m pytest {THREE_FILES} (AI4R_S6_GATE_RUN unset)",
     "summary": "67 passed, 8 skipped", "report": R2_REPORT,
     "tests": ["test_legacy_profile_reproduces_octave_state (its whole tight comparison)"],
     "quantities": LEG_TIGHT_ALL,
     "reason": "partial execution under policy_v1 (rule R13): the whole tight comparison, the engine at its defaults",
     "fragments": ["the same tight heat entries of test_legacy_profile_reproduces_octave_state again, with the rest "
                   "of its tight comparison"]},
    {"execution_id": "v1disclosed-IES134-LEG-TIGHT-round3-ifix4", "gate_id": "IES134-LEG-TIGHT", "round": "3",
     "host": {"alias": "compute-host"}, "command": "compute-host root suite on a snapshot (python -m pytest -q, AI4R_S6_GATE_RUN "
                                           "unset); log ~/code/ai4r-ies134-s6/logs/ifix4/root_suite.txt",
     "summary": "960 passed, 36 skipped", "report": None,
     "tests": ["test_legacy_profile_reproduces_octave_state (tight comparison, heat entries guarded: its cold, gas, "
               "electric, CCHP and GS1 entries)"],
     "quantities": LEG_TIGHT_GUARDED,
     "reason": "partial execution under policy_v1 (rule R13): the cold, gas, electric, CCHP and GS1 entries of the "
               "tight comparison, the engine at its defaults; first of the two root-suite runs of the interrupted "
               "round 3 (no report)",
     "fragments": ["(3) The interrupted attempt of the following round (no report; compute-host root suite on a snapshot, "
                   "logs ~/code/ai4r-ies134-s6/logs/ifix4/root_suite.txt and logs/ifix4_final/root_suite.txt, 960 "
                   "passed and 36 skipped each",
                   "the tight comparison of test_legacy_profile_reproduces_octave_state with its heat entries guarded, "
                   "i.e. its cold, gas, electric, CCHP and GS1 entries"]},
    {"execution_id": "v1disclosed-IES134-LEG-TIGHT-round3-ifix4_final", "gate_id": "IES134-LEG-TIGHT", "round": "3",
     "host": {"alias": "compute-host"}, "command": "compute-host root suite on a snapshot (python -m pytest -q, AI4R_S6_GATE_RUN "
                                           "unset); log ~/code/ai4r-ies134-s6/logs/ifix4_final/root_suite.txt",
     "summary": "960 passed, 36 skipped", "report": None,
     "tests": ["test_legacy_profile_reproduces_octave_state (tight comparison, heat entries guarded: its cold, gas, "
               "electric, CCHP and GS1 entries)"],
     "quantities": LEG_TIGHT_GUARDED,
     "reason": "partial execution under policy_v1 (rule R13): as the ifix4 run; second of the two root-suite runs of "
               "the interrupted round 3",
     "fragments": ["logs/ifix4_final/root_suite.txt, 960 passed and 36 skipped each"]},
    {"execution_id": "v1disclosed-IES134-LEG-TIGHT-round4", "gate_id": "IES134-LEG-TIGHT", "round": "4",
     "host": {"alias": "compute-host"}, "command": "compute-host root suite on a snapshot (pytest -q -m \"not slow and not server\", "
                                           "AI4R_S6_GATE_RUN unset); log ~/code/ai4r-ies134-s6/logs/fix4b/root_suite.txt",
     "summary": "947 passed, 28 skipped, 21 deselected", "report": R4_REPORT,
     "tests": ["test_legacy_profile_reproduces_octave_state (tight comparison, heat entries guarded: its cold, gas, "
               "electric, CCHP and GS1 entries)"],
     "quantities": LEG_TIGHT_GUARDED,
     "reason": "partial execution under policy_v1 (rule R13): the cold, gas, electric, CCHP and GS1 entries of the "
               "tight comparison, the engine at its defaults",
     "fragments": ["(4) the round after it (its report: design_claude_2026-10-25/experiments/s6_xval/"
                   "s6a2a_fix4b_result.json, first entry; compute-host root suite, logs/fix4b/root_suite.txt: 947 passed, "
                   "28 skipped, 21 deselected)"]},
]


def disclosure_entry(pf) -> str:
    """The disclosure entry of seen_before_registration that the runs rest on."""
    entries = [e for e in pf.doc["scouting_disclosure"]["seen_before_registration"] if ENTRY_START in e]
    if len(entries) != 1:
        raise ValueError(f"{pf.rel}: expected one disclosure entry starting {ENTRY_START!r}, found {len(entries)}")
    return entries[0]


def check_fragments(pf) -> list:
    """Fragments of RUNS (and the common ones) missing from the disclosure entry (empty = the import may run)."""
    entry = disclosure_entry(pf)
    missing = [f for f in COMMON_FRAGMENTS if f not in entry]
    for r in RUNS:
        missing += [f"{r['execution_id']}: {f}" for f in r["fragments"] if f not in entry]
    return missing


def import_disclosed(harness) -> list:
    """Write the disclosed version-1 partial executions (idempotent: an identical existing record is kept, a
    different one is an error, nothing is ever overwritten). Returns [(execution_id, 'written' | 'present')]."""
    from .store import RecordExists, same_import

    disclosing = harness.policies.by_version("2.0.0") or next(
        f for f in harness.policies.files if f.path.name == POLICY_FILE)
    missing = check_fragments(disclosing)
    if missing:
        raise ValueError(f"the disclosure in {disclosing.rel} does not contain: {missing}")
    run_pf = harness.policies.by_version(RUN_POLICY_VERSION)
    if run_pf is None:
        raise ValueError(f"policy version {RUN_POLICY_VERSION} is not registered in {harness.policy_dir}")
    line = disclosing.text_line(ENTRY_START)
    out = []
    shard = harness.store.shard(AREA)
    logged = {ln.get("execution_id") for ln in harness.store.read_lines(shard)}
    for r in RUNS:
        evidence = [f"[F] {disclosing.rel}:{line} (scouting_disclosure.seen_before_registration)"]
        if r["report"]:
            evidence.append(f"[F] {r['report']}")
        kwargs = dict(area=AREA, outcome="pass", quantities=list(r["quantities"]), reason=r["reason"],
                      policy=RUN_POLICY_VERSION, execution_id=r["execution_id"], command=r["command"],
                      run_date="2026-10-26 (local date the disclosure states)", repo=dict(REPO_AT_RUN),
                      host=dict(r["host"]),
                      env={"note": "not recorded by the disclosure"}, evidence_class="F", evidence=evidence,
                      settings={"engine": "the engine at its defaults (profile legacy, topology DEMO); "
                                          "AI4R_S6_GATE_RUN unset (tests not yet guarded)"},
                      tests=list(r["tests"]), states=list(ABC_STATES),
                      notes=f"disclosed round {r['round']}; pytest summary: {r['summary']}; "
                            f"disclosed in {disclosing.rel} (policy_version {disclosing.version}, sha256 "
                            f"{disclosing.sha256}); imported by xval.disclosed",
                      extra={"disclosed_round": r["round"], "pytest_summary": r["summary"],
                             "fragments": list(r["fragments"])},
                      capture=False)
        path = harness.store.record_path(r["gate_id"], r["execution_id"])
        if path.exists():
            probe = _render(harness, r["gate_id"], kwargs)
            if not same_import(path.read_bytes(), probe):
                raise RecordExists(f"{path} exists with other content; records are never overwritten")
            if r["execution_id"] not in logged:
                raise ValueError(f"{path} exists but has no line in {shard.name}")
            out.append((r["execution_id"], "present"))
            continue
        harness.log_partial(r["gate_id"], **kwargs)
        out.append((r["execution_id"], "written"))
    return out


def _render(harness, gate_id, kwargs) -> bytes:
    """The bytes log_partial would write for kwargs (to recognise an identical earlier import)."""
    import tempfile
    from pathlib import Path

    from .harness import Harness

    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(repo=harness.repo, results=Path(tmp), policy_dir=harness.policy_dir, provenance=harness.prov)
        h.log_partial(gate_id, **kwargs)
        return h.store.record_path(gate_id, kwargs["execution_id"]).read_bytes()
