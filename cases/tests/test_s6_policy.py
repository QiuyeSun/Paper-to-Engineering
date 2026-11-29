"""S6 acceptance policy (cases/s6/policy_v<N>.yaml), registered before any S6 gate result is recorded.

Registration and immutability (rules R2, R11): every registered policy file is pinned in THREE places, so that an
in-place edit needs a visible change in more than one file and, once committed, cannot pass at all: (1) the sidecar
cases/s6/policy_v<N>.yaml.sha256 (LF-normalised sha256), (2) the literal REGISTERED_SHA256 in this file, (3) git:
the committed blob of policy_v<N>.yaml must never change after its first commit, and that first commit (rule R11)
holds the policy file and its sidecar alone, on top of registered_against.repo_commit (checked where a git checkout
with the history is available; a snapshot or public tree without .git skips it, a shallow clone checks the blobs
only). Before the first commit, an edit regenerates (1) and (2) together; R11 then commits the policy in a dedicated
commit before any S6 result record. A later version supersedes an earlier one under rule R13 (unchanged gates keep
their execution history; supersedes.changed_gates lists exactly the changed or dropped ones); its dedicated
registration commit may also hold the import it registers (REGISTRATION_COMMIT_EXTRA), the case files of the cases
it carries keep their data (only the build record, BUILD_RECORD_FIELDS, may change when they are rebuilt), every case
file of its in_repo cases keeps its registered content from its registration commit on (REGISTERED_CASE_FILES, build
record masked, unless a later version lists the case's gates in supersedes.changed_gates), the gate inputs outside
the case files are pinned the same way (the matpower/case9 data file, the legacy reference table and the R1 key
numbers, by the sha256 each version states, on the working tree and on every commit from its registration on), and
policy_v2 is checked against the import it declares (two of the three to_be_imported cases of policy_v1 imported, the
third carried unchanged, two new cases, the synthetic grids against their generator) and against the one carried gate
it changes (IES134-LEG-TIGHT: its electric quantities at a same-algorithm iterate setting, nothing else).
policy_v3 is checked against the seven gates it changes (V3_CHANGED: the Barry electric gates and IES134-A-SOLUTIL at
the round-off floors iescore_electric_tight_floor / external_tight_floor, floor_of their tier settings; the two season
gates on season58, season60 without the two census failures) and against everything it must carry word for word. The
repository tests that compute a registered gate skip unless AI4R_S6_GATE_RUN=1: checked on their source and on their
behaviour (the skip marks of the imported test modules, evaluated with the variable unset and, through a probe
variable, set), and their unguarded runs before policy_v2 are disclosed.

Other checks: the policy validates against cases/s6/policy.schema.json with both schema engines of
cases/validate_cases.py, and the schemas use only keywords both engines implement and type their numeric and boolean
consts; the cross-file rules of cases/s6/s6_policy.py hold and actually catch seeded violations (tolerance keys,
Tier C arithmetic and half units, tier exceptions, run settings versus tiers, lineage of the sign-off gates,
negative-control margins, friction-sensitive gating, independent loops, stages, sign-off eligibility, scouting
disclosure, labels, run-setting exceptions, same-algorithm iterate settings, informed aspects, round-off floors,
derived samples); gate_passes decides a
negative control on the maximum over the elements and never passes a non-finite value; the IES134 legacy gate carries
the reference file's tight table; the registered numbers are those of the critic's step 1
(design_claude_2026-10-25/experiments/s6_xval/scout_result.json); the season sample files are the registered ones;
the policy covers every benchmark-case file under cases/benchmarks/ and cases/reference/honglin_d1/ and agrees with
each of them. Files that a public release removes (RELEASE_LICENSING.yaml)
may be absent only in a public-release tree. No number of the private D1 data is written in this file (the D1 checks
read the private file's own values).
"""
import ast
import copy
import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
import yaml

import validate_cases as vc

REPO = Path(__file__).resolve().parents[2]
S6 = REPO / "cases" / "s6"
CASE_DIRS = ("cases/benchmarks", "cases/reference/honglin_d1")
# the LF-normalised sha256 of every registered policy file (second pin; the sidecar is the first, git the third)
REGISTERED_SHA256 = {
    "policy_v1.yaml": "966b8f6cf448661ef3f415c3ef8d5a89015cd02e0dc41c84d6bee3b58685bcc4",
    "policy_v2.yaml": "0295d6a267527ca077d37eae2ec8a8c5a3dc348e5b4ef1d9ef4392208327490f",
    "policy_v3.yaml": "a6ca9e7104cf82e85a812a45727f9fe73006e4c0352f13dde70b031382cf16ed",
}
# registered_against.repo_commit of every version: the parent of its dedicated registration commit (rule R11)
REGISTRATION_HEADS = {"policy_v1.yaml": "55b9e3f", "policy_v2.yaml": "9c6fbf7", "policy_v3.yaml": "84317dc"}
# rule R11 for a later version: besides the policy file and its sidecar, the dedicated registration commit may hold
# only the import the version registers (a trailing / marks a directory); version 1's commit holds the two alone
REGISTRATION_COMMIT_EXTRA = {
    "policy_v2.yaml": ("cases/benchmarks/", "cases/reference/honglin_d1/", "cases/s6/tools/",
                       "cases/tests/test_s6_policy.py", "cases/tests/test_s6_benchmarks.py", "RELEASE_LICENSING.yaml",
                       "NOTICE", "cases/s6/s6_policy.py", "cases/s6/policy.schema.json") + tuple(
                           f"iescore/tests/{t}" for t in (
                           "test_iescore_friction.py", "test_iescore_electric.py", "test_iescore_legacy_reference.py")),
    # version 3 registers one sample file; its checker and schema change for the floors (R9) and derived samples (R13)
    "policy_v3.yaml": ("cases/s6/season_sample_v2.txt", "cases/s6/s6_policy.py", "cases/s6/policy.schema.json",
                       "cases/tests/test_s6_policy.py", "cases/tests/test_s6_benchmarks.py"),
}
# the build record of a case file: what a rebuild that leaves the data unchanged may change (the converter's own
# sha256, the CPython that ran it, its command line and the build date); the sources and the readers' hashes stay
BUILD_RECORD_FIELDS = (("provenance", "converter", "sha256"), ("provenance", "converter", "python"),
                       ("provenance", "converter", "command"), ("provenance", "built_date"))
# rules R2, R11 and R13: a case's file and numbers belong to its registration. For every version after policy_v1, the
# sha256 of the canonical JSON (json.dumps(doc, sort_keys=True), every BUILD_RECORD_FIELDS entry set to None) of each
# case file of its in_repo cases; checked on the working tree and on every commit from the version's registration
# commit on
REGISTERED_CASE_FILES = {
    "policy_v2.yaml": {
        "cases/benchmarks/barry_liu2016/barry_liu2016_paper.json":
            "4d1ee77d69a1c18d06cef34694c13346c1d1cdbf22620a788c663e30e948604a",
        "cases/benchmarks/barry_solutil/barry_solutil_test_workbook.json":
            "98e11203e966f9b997337ae1ce4d7dda634c57c3764fcb32cde203923321ea0e",
        "cases/benchmarks/pandapipes/pandapipes_heat_delta_2sinks.json":
            "51253436bd1cd2774a0d0f963257b9046e2e3ad988ea0c6cbce706f165c215bc",
        "cases/benchmarks/synthetic/synthetic_grid_multisource_4x4.json":
            "1361b425b493f3a816f2e0a18ffd73c4afc6fe2b9333ba6702b57bcbfda79eeb",
        "cases/benchmarks/synthetic/synthetic_grid_multisource_5x5.json":
            "347657f3a13e5f9373ddb265e3ad9e3ef8fc34067fec37dedf389360efb5c6df",
        "cases/benchmarks/wgu101/wgu101_gs1.json":
            "e56eafc5ad8de2e572b20a5fcf3043242c008443fed944358a40884912b63aff",
        "cases/benchmarks/wgu101/wgu101_gs2.json":
            "8b3aca32ea55e289b0b8b05249391384dd66691b1c17b90e7485481add24216c",
        "cases/benchmarks/wgu101/wgu101_gs3.json":
            "4a90840314d32c7c208dcd86003a7091e6e8d661dae21798f3f234f03f6ccce4",
        "cases/benchmarks/wgu101/wgu101_hs1.json":
            "94323dd884ee9c440c69cbd650340283bd36ec038937b19167900bc51e0ccdc1",
        "cases/benchmarks/wgu101/wgu101_hs2.json":
            "861f0c72cb1bdafcd8b10dd36192920ef5123014d2fc1780a769a2770697ff4e",
        "cases/benchmarks/wgu101/wgu101_hs3.json":
            "af599c8485c59d7804c8904d0241867fc6800e7b0957f251ac3ee2cad8eac721",
        "cases/benchmarks/wgu101/wgu101_ps118.json":
            "c140d10f5c350312ab7d8aa20022a5c3eaac6d9940dbb5a041a5aa0dbe870536",
        "cases/reference/honglin_d1/honglin_d1_heat.json":
            "61f2434ef113001eabc3ca69a6eecb1503c4afcf0cc6753fbb2712f96d7561b8",
    },
}
# policy_v3 imports no case and changes no case file: its in_repo case files are version 2's, with the same content
REGISTERED_CASE_FILES["policy_v3.yaml"] = dict(REGISTERED_CASE_FILES["policy_v2.yaml"])
# repository tests and test entries that compute a registered gate (its reference, run setting and bound, another
# reference and a bound that decide its outcome, or its reference at its bounds with the engine at another setting;
# signoff item SO-7 of policy_v2): they run only with AI4R_S6_GATE_RUN=1, because every such run is a gate execution
# logged in the S6 result manifest (rule R5). A tuple names the gates of a test guarded as a whole (@s6_gate); a dict
# describes a parametrized test: "params" maps a parameter value to the gates of its items, guarded as a whole (an
# s6_gate mark on the pytest.param), and "entries" are guarded inside the test in the comparison "kinds" that run
# without the variable, the guard never conditioned on the kind
S6_GATE_ENV = "AI4R_S6_GATE_RUN"
S6_GATE_REASON = "executes registered S6 gate(s) "          # the skip reason of every s6_gate mark
S6_GUARD_PROBE_ENV = "AI4R_S6_GUARD_PROBE"                  # probe variable of the behavioural guard check
GATE_COMPUTING_TESTS = {
    "iescore/tests/test_iescore_friction.py": {
        "test_d1_colebrook_reproduces_the_polished_root": ("D1-A-M2", "D1-A-M3"),
        "test_d1_native_law_negative_control": ("D1-NEG",),
        "test_d1_through_a_version2_case_with_expected_answers": ("D1-A-M2",)},
    "iescore/tests/test_iescore_electric.py": {
        "test_case9_against_matpower_reference": ("MP9-A-MATPOWER",),
        "test_pandapower_cross_check_case9": ("MP9-A-PANDAPOWER",)},
    "iescore/tests/test_iescore_legacy_reference.py": {
        "test_legacy_profile_reproduces_octave_state": {
            # the tight comparison as a whole: it holds the engine (defaults) to the reference of IES134-LEG-TIGHT at
            # that gate's bounds (its electric solve is the gate's iescore_electric_matpower_iterate), and its heat
            # entries, with the reference's default-tight gaps, decide IES134-LEG-DEFAULT too
            "params": {"kind": {"tight": ("IES134-LEG-TIGHT",)}},
            # the heat entries of the default comparison (IES134-LEG-DEFAULT's own), guarded inside the test
            "gates": ("IES134-LEG-DEFAULT",), "entries": ("m_pipeH", "Ts_H", "Tr_H", "HS1_H"),
            "entries_literal": "LEG_DEFAULT_GATE_ENTRIES", "kinds": ("default",)},
        "test_default_differences_equal_the_legacy_stopping_error": ("IES134-LEG-DEFAULT",),
        "test_r1_key_numbers_snapshot": ("IES134-LEG-DEFAULT",)},
}
# partial runs of a registered gate made by repository tests before they were guarded: disclosed in ONE entry of
# policy_v2's scouting_disclosure.seen_before_registration (naming every test and the record of every round that ran
# them) and logged in the SO-7 manifest as executions under policy_v1. "history" says how rule R13 treats them: a
# gate carried unchanged keeps them in its history; a gate that policy_v2 changes leaves them under v1's entry
UNGUARDED_GATE_RUNS_BEFORE_V2 = {
    "IES134-LEG-DEFAULT": {
        "tests": ("test_default_differences_equal_the_legacy_stopping_error", "test_r1_key_numbers_snapshot",
                  "test_legacy_profile_reproduces_octave_state"),
        "reports": ("design_claude_2026-10-25/experiments/s6_xval/s6a2a_result.json",
                    "design_claude_2026-10-25/experiments/s6_xval/s6a2a_fix3_result.json"),
        "fragments": ("the heat entries of the tight comparison of test_legacy_profile_reproduces_octave_state",
                      "the same tight heat entries", "All passed"),
        "history": "of IES134-LEG-DEFAULT (rounds 1 and 2), carried unchanged into version 2 with that history"},
    "IES134-LEG-TIGHT": {
        "tests": ("test_legacy_profile_reproduces_octave_state",),
        "reports": ("design_claude_2026-10-25/experiments/s6_xval/s6a2a_result.json",
                    "design_claude_2026-10-25/experiments/s6_xval/s6a2a_fix3_result.json",
                    "design_claude_2026-10-25/experiments/s6_xval/s6a2a_fix4b_result.json",
                    "~/code/ai4r-ies134-s6/logs/ifix4/root_suite.txt", "logs/ifix4_final/root_suite.txt",
                    "logs/fix4b/root_suite.txt"),
        "fragments": ("the whole tight comparison of test_legacy_profile_reproduces_octave_state",
                      "which are IES134-LEG-TIGHT's", "not at v1's registered tight settings", "All passed"),
        "history": "which version 2 changes, so they stay under v1's entry and do not count toward the new record"},
}
# the version-1 gates that policy_v2 changes although their case is carried, and the only entries that may differ
V2_CHANGED_CARRIED = {"IES134-LEG-TIGHT": ("compared", "run_settings", "run_setting_exception", "note",
                                           "informed_by_scouting", "informed_aspects", "scouting_seen")}
# gate inputs outside the case files of REGISTERED_CASE_FILES, pinned by the sha256 the policy states (rules R2,
# R13), on the working tree and on every commit from the version's registration on: the matpower/case9 data file in
# its case's data_source (gates MP9-*), the legacy reference table in the data_source of ies134/legacy (gates IES134-*
# of that case) and, from policy_v2 on, the R1 key numbers, the reference of the IES134-LEG-DEFAULT test
# test_r1_key_numbers_snapshot, in SO-7
R1_KEY_NUMBERS = "cases/reference/R1_abc1_key_numbers.json"
LEGACY_TABLE = "cases/reference/iescore_legacy_abc1-4.json"
# the cases policy_v1 left to_be_imported that policy_v2 imports, the one it carries unchanged (no pandapipes net
# qualifies), the cases and the gates policy_v2 adds
V2_IMPORTED = ("barry_solutil/test_workbook", "synthetic/grid_multisource")
V2_CARRIED_PENDING = ("pandapipes/heat_multiloop",)
V2_NEW_CASES = ("pandapipes/heat_delta_2sinks", "synthetic/grid_multisource_5x5")
V2_NEW_GATES = {"BARRYSU-R-BENCH", "SYN5-A-TESPY", "SYN5-A-M3", "PPD-HEAT-C", "PPD-HEAT-A-PANDAPIPES"}
# policy_v3 (S6a-2c decisions D3 and D4): the version-2 gates it changes and the only entries that may differ; every
# comparison tolerance (bounds, quantities, states, tier, stage) stays version 2's
V3_CHANGED = {
    **{g: ("run_settings", "note", "informed_by_scouting", "informed_aspects", "scouting_seen")
       for g in ("BARRY-A-EL-MATPOWER", "BARRY-A-EL-PANDAPOWER", "BARRY-A-EL-INDEP", "BARRY-C-EL-IPSA",
                 "IES134-A-SOLUTIL")},
    **{g: ("sample", "compared", "informed_by_scouting", "informed_aspects", "scouting_seen")
       for g in ("IES134-SEASON-DEFAULT", "IES134-SEASON-TIGHT")}}
V3_FLOORS = {"iescore_electric_tight_floor": "iescore_electric_tight", "external_tight_floor": "external_tight"}
# the registered texts of the floors hold the decision's wording, which the S6 harness (xval/registered.py
# SETTING_CHECKS) needs to check a run at them; without it every run of the gate is partial
V3_FLOOR_FRAGMENTS = {
    "iescore_electric_tight_floor": ("ElectricOptions(tol=tol_eff, max_it=30)", "tol_eff = max(1e-12, c * eps * S_el)",
                                     "c = 10", "eps = 2.220446049250313e-16", "S_el = max_i sum_j |Y_ij|"),
    "external_tight_floor": ("tol_eff = max(1e-12, c * eps * S)", "c = 10", "MATPOWER pf.tol = tol_eff",
                             "pandapower tolerance_mva = tol_eff, which pandapower compares with the infinity norm of "
                             "its per-unit mismatch", "independent_nr mismatch <= tol_eff",
                             "S_h = the largest, over the code's own residual equations, of the sum of the absolute "
                             "values of that equation's terms")}
# the times season58 drops from season60: FAILED in the gpu-host as-is census (census data only, decision D4)
V3_SEASON_REMOVED = ("2019-02-28 15:00", "2019-12-26 23:45")
V3_CENSUS_SHA256 = ("b527c8d5437020850315c1fc586a40d544ed4e0a45a99f044b2a754b391c9810",     # census_summary.json
                    "5f1e3da5a53abdb31279b4be7fd13285e224bd0e2bf543916178af0fa42d2d20")     # its rows (csv.gz)
# JSON Schema keywords implemented by validate_cases.mini_validate (plus annotations); anything else would be
# silently ignored by the built-in engine and make the two engines disagree
SCHEMA_KEYWORDS = {"$schema", "$id", "title", "description", "$defs", "$ref", "type", "const", "enum", "pattern",
                   "minLength", "minimum", "maximum", "required", "properties", "additionalProperties", "items",
                   "minItems", "maxItems", "anyOf", "allOf", "oneOf", "not", "if", "then", "else"}


def _load_helper():
    spec = importlib.util.spec_from_file_location("ai4r_s6_policy_helper", S6 / "s6_policy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


s6 = _load_helper()
POLICY_FILES = s6.policy_files()
LATEST = s6.load_policy()
V1 = s6.load_policy(S6 / "policy_v1.yaml")
LATER = LATEST["policy_version"] != V1["policy_version"]      # a version after policy_v1 is registered
SCHEMA = json.loads((S6 / "policy.schema.json").read_text(encoding="utf-8"))
try:
    import jsonschema  # noqa: F401
    ENGINES = ["builtin", "jsonschema"]
except ImportError:
    ENGINES = ["builtin"]


def _manifest() -> dict:
    return vc.load_release_manifest()


def _removed_for_release(rel: str) -> bool:
    """rel lies under a removable RELEASE_LICENSING.yaml item AND this tree is a public-release tree."""
    m = _manifest()
    rel = rel.strip("/")
    under = any(rel == p or rel.startswith(p + "/") for p in vc.release_removable_paths(m))
    return under and vc.public_release_mode(m)


def _case_files() -> list:
    out = []
    for d in CASE_DIRS:
        if (REPO / d).is_dir():
            out += sorted(f for f in (REPO / d).rglob("*.json")
                          if json.loads(f.read_text(encoding="utf-8")).get("format") == "ai4r-s6-benchmark-case")
    return out


def _git(*args):
    """Read-only git query in this repository, or None when this tree is not a git checkout of its own."""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        top = subprocess.run([git, "--no-optional-locks", "-C", str(REPO), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=30)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != REPO.resolve():
            return None
        r = subprocess.run([git, "--no-optional-locks", "-C", str(REPO), *args], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r if r.returncode == 0 else None


# ----------------------------------------------------------------------------- registration and immutability
def test_policy_files_are_registered_and_hash_pinned():
    assert POLICY_FILES and POLICY_FILES[0].name == "policy_v1.yaml"
    assert sorted(REGISTERED_SHA256) == sorted(p.name for p in POLICY_FILES), (
        "every registered policy file has its sha256 written in REGISTERED_SHA256 of this test")
    prev = None
    for p in POLICY_FILES:
        side = p.with_name(p.name + ".sha256")
        assert side.is_file(), f"{side.name} missing: every registered policy file is pinned"
        digest, name = side.read_text(encoding="utf-8").split()[:2]
        assert name == p.name
        assert digest == s6.policy_sha256(p) == REGISTERED_SHA256[p.name], (
            f"{p.name} changed after registration (sha256 {s6.policy_sha256(p)}; sidecar {digest}; test literal "
            f"{REGISTERED_SHA256[p.name]}); rule R2: a changed gate is a new registration (policy_v<N+1>.yaml with a "
            "bumped policy_version), never an in-place edit")
        pol = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert int(pol["policy_version"].split(".")[0]) == int(re.search(r"\d+", p.name).group(0))
        if prev is None:
            assert pol["supersedes"] is None
        else:
            assert pol["supersedes"] and pol["supersedes"]["sha256"] == s6.policy_sha256(prev), \
                f"{p.name} must name the sha256 of {prev.name} in supersedes"
            assert s6.check_supersession(yaml.safe_load(prev.read_text(encoding="utf-8")), pol) == [], p.name
        prev = p


def test_committed_policy_blobs_never_change():
    """Rule R11: once policy_v<N>.yaml is committed, every later commit carries the same blob, and the oldest commit
    touching the file is the dedicated registration commit: it changes exactly the policy file and its sidecar, and
    its parent is registered_against.repo_commit (git, read-only)."""
    if _git("rev-parse", "HEAD") is None:
        pytest.skip("not a git checkout of this repository (snapshot or public tree): the sidecar and the literal "
                    "pins still apply")
    shallow_q = _git("rev-parse", "--is-shallow-repository")
    shallow = shallow_q is not None and shallow_q.stdout.decode().strip() == "true"
    checked, layout_unverified = 0, []
    for p in POLICY_FILES:
        rel = p.relative_to(REPO).as_posix()
        log = _git("log", "--format=%H", "--", rel)
        commits = log.stdout.decode().split() if log is not None else []
        if not commits:
            continue                                   # not committed yet (registration in progress)
        blobs = set()
        for c in commits:
            r = _git("rev-parse", f"{c}:{rel}")
            if r is not None:
                blobs.add(r.stdout.decode().strip())
        assert len(blobs) == 1, f"{rel}: the committed blob changed after its first commit ({len(blobs)} versions)"
        shown = _git("show", f"{commits[0]}:{rel}")
        assert shown is not None
        digest = hashlib.sha256(shown.stdout.replace(b"\r\n", b"\n")).hexdigest()
        assert digest == REGISTERED_SHA256[p.name], f"{rel}: committed sha256 {digest} != registered"
        checked += 1
        # rule R11: the oldest commit touching the file is the dedicated commit on top of the registration head
        first = commits[-1]
        parent = _git("rev-parse", "--verify", "--quiet", f"{first}^")
        if parent is None and shallow:
            layout_unverified.append(rel)              # shallow clone: the registration commit's parent is absent
            continue
        names = _git("show", "--name-only", "--format=", first)
        assert names is not None
        changed = {n for n in names.stdout.decode().splitlines() if n.strip()}
        extra = REGISTRATION_COMMIT_EXTRA.get(p.name, ())
        stray = sorted(n for n in changed - {rel, rel + ".sha256"}
                       if not any(n == e or (e.endswith("/") and n.startswith(e)) for e in extra))
        others = sorted(n for n in changed if re.fullmatch(r"cases/s6/policy_v\d+\.yaml(\.sha256)?", n)
                        and n not in (rel, rel + ".sha256"))
        assert {rel, rel + ".sha256"} <= changed and not stray and not others, (
            f"{rel}: its first commit {first[:12]} must change the policy file and its sidecar and, for a later "
            f"version, only the import it registers {list(extra)} (rule R11); it also changes {stray + others}")
        pol = yaml.safe_load(shown.stdout.decode("utf-8"))
        head = str(pol["registered_against"]["repo_commit"])
        assert parent is not None and parent.stdout.decode().strip().startswith(head), (
            f"{rel}: the parent of its first commit {first[:12]} is "
            f"{parent.stdout.decode().strip() if parent is not None else 'missing'}, not registered_against.repo_commit "
            f"{head} (rule R11, repo_commit_note)")
    if checked == 0:
        pytest.skip("no policy file committed yet (rule R11: committed in a dedicated commit before any S6 record)")
    if layout_unverified:
        pytest.skip(f"blobs checked; the R11 commit layout of {layout_unverified} needs the full history (shallow "
                    "clone)")


def test_policy_hash_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_bytes(b"x: 1\ny: 2\n")
    b.write_bytes(b"x: 1\r\ny: 2\r\n")
    assert s6.policy_sha256(a) == s6.policy_sha256(b)


@pytest.mark.parametrize("engine", ENGINES)
def test_policy_validates_against_its_schema(engine):
    for p in POLICY_FILES:
        pol = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert vc.validate(pol, SCHEMA, engine) == [], p.name


@pytest.mark.parametrize("engine", ENGINES)
def test_policy_schema_types_booleans_and_integers(engine):
    """Both engines reject a boolean where the schema means a number and vice versa (the built-in engine compares
    const/enum with ==, and True == 1 in Python)."""
    def bad(mutate):
        p = copy.deepcopy(LATEST)
        mutate(p)
        return vc.validate(p, SCHEMA, engine)
    assert bad(lambda p: _gate(p, "BARRY-C-REVERSED")["tolerances"]["heat_reversed_pipe_set"].update(exact=1))
    assert bad(lambda p: p["samples"]["season60"].update(count=True))
    assert bad(lambda p: p["cases"][0].update(independent_loops=True))
    assert bad(lambda p: _gate(p, "D1-A-M2").update(stage="S6c"))


def _schema_keywords(node, out: set, in_names: bool = False):
    if isinstance(node, dict):
        for k, v in node.items():
            if not in_names:
                out.add(k)
            # values of properties/$defs (and the object form of additionalProperties) are schemas keyed by names
            _schema_keywords(v, out, in_names=(k in ("properties", "$defs")) and not in_names)
    elif isinstance(node, list):
        for v in node:
            _schema_keywords(v, out)


def _numeric_consts(node, out: list, path="$"):
    """Schemas whose const/enum holds a number or a boolean but that do not state the matching type."""
    if isinstance(node, dict):
        vals = ([node["const"]] if "const" in node else []) + list(node.get("enum", []))
        kinds = {("boolean" if isinstance(v, bool) else "number") for v in vals if isinstance(v, (bool, int, float))}
        t = node.get("type")
        types = {t} if isinstance(t, str) else set(t or [])
        if kinds and not (("boolean" in kinds and "boolean" in types) or
                          ("number" in kinds and types & {"integer", "number"})):
            out.append(path)
        for k, v in node.items():
            _numeric_consts(v, out, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _numeric_consts(v, out, f"{path}[{i}]")


@pytest.mark.parametrize("name", ["policy.schema.json", "benchmark_case.schema.json"])
def test_schemas_use_only_keywords_both_engines_implement(name):
    schema = json.loads((S6 / name).read_text(encoding="utf-8"))
    used = set()
    _schema_keywords(schema, used)
    assert used - SCHEMA_KEYWORDS == set(), f"{name}: keywords the built-in engine ignores: {used - SCHEMA_KEYWORDS}"
    untyped = []
    _numeric_consts(schema, untyped)
    assert untyped == [], f"{name}: numeric or boolean const/enum without its type: {untyped}"


def test_files_named_by_the_policy_exist():
    for key, rel in LATEST["files"].items():
        assert (REPO / rel).is_file(), f"files.{key}: {rel}"


def test_registered_against_the_registration_head():
    assert sorted(REGISTRATION_HEADS) == sorted(p.name for p in POLICY_FILES)
    for p in POLICY_FILES:
        pol = yaml.safe_load(p.read_text(encoding="utf-8"))
        ra = pol["registered_against"]
        assert ra["repo_commit"] == REGISTRATION_HEADS[p.name] and "dedicated" in ra["repo_commit_note"], p.name
        assert any(r["id"].startswith("R11") and "dedicated commit" in r["rule"] for r in pol["rules"]), p.name
        assert pol["files"]["hash_file"] == f"cases/s6/{p.name}.sha256"
    assert "changes nothing else" in next(r["rule"] for r in V1["rules"] if r["id"].startswith("R11"))
    if LATER:
        assert "REGISTRATION_COMMIT_EXTRA" in next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R11"))
    seen = " ".join(LATEST["scouting_disclosure"]["seen_before_registration"])
    assert "eng/d1_numbers.json" in seen and "slack_mix_xcheck.json" in seen


# ----------------------------------------------------------------------------- season sample (rule R5, SO-5)
def _sample_lines(path: Path) -> list:
    return [ln.split("\t") for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]


def _ts(rel: str):
    p = REPO / rel
    if not p.is_file():
        return None
    return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def test_season_sample_files_are_the_registered_ones():
    smp = LATEST["samples"]
    for key, s in smp.items():
        p = REPO / s["file"]
        assert p.is_file(), f"samples.{key}: {s['file']}"
        assert s6.policy_sha256(p) == s["sha256"], f"samples.{key}: {s['file']} changed after registration"
        rows = _sample_lines(p)
        assert len(rows) == s["count"] == len({r[0] for r in rows}), key
        assert all(re.fullmatch(r"2019-\d\d-\d\d \d\d:(00|15|30|45)", r[0]) for r in rows), key
    season = {r[0]: r[1] for r in _sample_lines(REPO / smp["season60"]["file"])}
    fail = {r[0]: r[1] for r in _sample_lines(REPO / smp["smoke_fail10"]["file"])}
    assert len(season) == 60 and set(season.values()) == {"reg30", "smoke_random"}
    assert len(fail) == 10 and set(fail.values()) == {"smoke_fail"} and not set(season) & set(fail)
    gates = {g["gate_id"]: g for c in LATEST["cases"] for g in c["gates"]}
    gated = "season58" if "season58" in smp else "season60"          # policy_v3: season60 without two census failures
    for gid in ("IES134-SEASON-TIGHT", "IES134-SEASON-DEFAULT"):
        assert gates[gid]["sample"] == gated and not gates[gid]["report_only"]
    for key, s in smp.items():                   # rule R13: every derived sample is its base minus its removed times
        if "derived_from" not in s:
            continue
        base = smp[s["derived_from"]]
        rows_d = [tuple(r) for r in _sample_lines(REPO / s["file"])]
        rows_b = [tuple(r) for r in _sample_lines(REPO / base["file"])]
        gone = [r["state"] for r in s["removed"]]
        assert set(gone) <= {r[0] for r in rows_b}, f"samples.{key}: removed times outside {s['derived_from']}"
        assert rows_d == [r for r in rows_b if r[0] not in gone], f"samples.{key}: not {s['derived_from']} - removed"
        assert all(re.search(r"\b[0-9a-f]{64}\b", r["source"]) for r in s["removed"]), key
    if gated == "season58":                      # rule R13: derived by removal, in season60's order with its parts
        s58 = smp["season58"]
        rows58 = [tuple(r) for r in _sample_lines(REPO / s58["file"])]
        assert s58["derived_from"] == "season60" and tuple(r["state"] for r in s58["removed"]) == V3_SEASON_REMOVED
        assert rows58 == [(t, part) for t, part in season.items() if t not in V3_SEASON_REMOVED]
        assert all(season[t] == "smoke_random" for t in V3_SEASON_REMOVED)
        assert [t for t, part in rows58 if part == "reg30"] == [t for t, part in season.items() if part == "reg30"]
        assert all(h in s58["composition"] for h in V3_CENSUS_SHA256 + (smp["season60"]["sha256"],))
        assert "2019-02-28 15:00" in gates["IES134-SEASON-DEFAULT"]["scouting_seen"]
    assert gates["IES134-R-FAIL21"]["sample"] == "smoke_fail10" and gates["IES134-R-FAIL21"]["report_only"]
    # composition, against the protocol files where they are present (the D-H2000 split file is not copied to
    # server snapshots)
    reg, kf = _ts("research/rqa/reg30_timestamps.txt"), _ts("research/rqa/known_failures_21.txt")
    if reg is not None:
        assert [t for t, part in season.items() if part == "reg30"] == reg
    if kf is not None:
        assert not set(season) & set(kf) and set(fail) <= set(kf)
    for rel in ("research/rqa/reg30_timestamps.txt", "research/rqa/known_failures_21.txt",
                "research/rqa/split_D-H2000.json"):
        p = REPO / rel
        if p.is_file():
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            assert digest in smp["season60"]["composition"], f"{rel} changed since the registration"
    split = REPO / "research" / "rqa" / "split_D-H2000.json"
    if split.is_file() and kf is not None:
        smoke = json.loads(split.read_text(encoding="utf-8"))["parts"]["smoke40"]
        assert [t for t, part in season.items() if part == "smoke_random"] == [t for t in smoke if t not in kf]
        assert list(fail) == [t for t in smoke if t in kf]


# ----------------------------------------------------------------------------- cross rules
def test_policy_cross_rules_hold():
    for p in POLICY_FILES:
        assert s6.check_policy(yaml.safe_load(p.read_text(encoding="utf-8"))) == [], p.name


def _gate(pol, gid):
    return s6.gate_index(pol)[gid][1]


def _case(pol, cid):
    return next(c for c in pol["cases"] if c["case_id"] == cid)


def _item(pol, so):
    return next(it for it in pol["signoff"]["items"] if it["id"] == so)


def _item_gates(pol, so):
    """The gate list of a sign-off item, any_of or all_of (the list object itself, so a mutation seeds it)."""
    it = _item(pol, so)
    return it["any_of"] if "any_of" in it else it["all_of"]


def test_cross_rules_catch_violations():
    """The checker is not vacuous: each seeded violation is reported."""
    def errs(mutate):
        pol = copy.deepcopy(LATEST)
        mutate(pol)
        return s6.check_policy(pol)

    def widen_tier_a(p):
        _gate(p, "WGU-HS2-A-TESPY")["tolerances"]["heat_Ts_K"]["abs"] = 1.0e-8
    assert any("WGU-HS2-A-TESPY" in e and "looser" in e for e in errs(widen_tier_a))

    def tier_c_off_rule(p):
        _gate(p, "BARRY-C-SLACK")["tolerances"]["heat_slack_nodal_MW"]["abs"] = 2.0e-3
    assert any("BARRY-C-SLACK" in e for e in errs(tier_c_off_rule))

    def undisclosed(p):
        p["scouting_disclosure"]["informed_gates"].remove("WGU-HS1-C")
    assert any("informed_gates" in e for e in errs(undisclosed))

    def report_only_signoff(p):
        _item(p, "SO-1")["any_of"].append("BARRY-C-LOOP")
    assert any("report-only" in e for e in errs(report_only_signoff))

    def gu_signoff(p):
        _item(p, "SO-1")["any_of"].append("WGU-HS2-C")
    assert any("SO-1" in e and "WGU-HS2-C" in e for e in errs(gu_signoff))

    def weak_signoff(p):
        _item(p, "SO-4")["all_of"].append("WGU-HS1-C")
    assert any("WGU-HS1-C" in e and "loosened" in e for e in errs(weak_signoff))

    def stray_key(p):
        _gate(p, "D1-A-M2")["tolerances"]["heat_Tr_K_typo"] = {"abs": 1.0e-9}
    assert any("D1-A-M2" in e for e in errs(stray_key))

    def wrong_label(p):
        _gate(p, "D1-A-M2")["label"] = "code_vs_code_public"
    assert any("D1-A-M2" in e and "label" in e for e in errs(wrong_label))

    def wrong_slack(p):
        _gate(p, "BARRY-C-SLACK")["quantities"] = ["heat_slack_enthalpy_exact_MW"]
        _gate(p, "BARRY-C-SLACK")["tolerances"] = {"heat_slack_enthalpy_exact_MW": {
            "abs": 1.0e-3, "half_unit_last_digit": 5.0e-5, "authors_eps": 1.0e-3}}
    assert any("BARRY-C-SLACK" in e and "slack" in e for e in errs(wrong_slack))

    # (a) a looser Tier A gate, declared but NOT informed, cannot satisfy SO-1..SO-4
    def looser_declared(p):
        g = _gate(p, "BARRY-A-FROZENK-TESPY")
        g["tolerances"]["heat_Ts_K"]["abs"] = 1.0e-8
        g["tier_rule_exception"] = {"direction": "looser", "reason": "seeded"}
    assert any("SO-1" in e and "BARRY-A-FROZENK-TESPY" in e and "looser" in e for e in errs(looser_declared))

    # R9: a Tier A sign-off gate run at the default engine setting; a gas gate without an engine setting
    def tier_a_default(p):
        _gate(p, "BARRY-A-FROZENK-TESPY")["run_settings"][0] = "iescore_M2_default"
    assert any("BARRY-A-FROZENK-TESPY" in e and "iescore_M2_default" in e for e in errs(tier_a_default))

    def no_gas_setting(p):
        _gate(p, "WGU-GS1-A-PANDAPIPES")["run_settings"].remove("iescore_gas_tight")
    assert any("WGU-GS1-A-PANDAPIPES" in e and "carrier gas" in e for e in errs(no_gas_setting))

    def legacy_tight_at_default(p):
        _gate(p, "IES134-LEG-TIGHT")["run_settings"][0] = "iescore_M2_default"
    assert any("IES134-LEG-TIGHT" in e and "iescore_M2_default" in e for e in errs(legacy_tight_at_default))

    # R9: a declared run_setting_exception is accepted only on a Tier B gate that no SO-1..SO-4 item names (the
    # four variants of the recheck: SO-1, SO-5 and SO-4 Tier A gates and a Tier C gate, each at iescore_M2_default)
    def excepted(gid, replace_all):
        def mutate(p):
            g = _gate(p, gid)
            if replace_all:
                g["run_settings"] = ["iescore_M2_default"]
            else:
                g["run_settings"][0] = "iescore_M2_default"
            g["run_setting_exception"] = {"setting": "iescore_M2_default", "reason": "seeded"}
        return mutate
    for gid, replace_all, tier in (("BARRY-A-FROZENK-TESPY", False, "A"), ("IES134-LEG-TIGHT", False, "A"),
                                   ("BARRY-C-SLACK", True, "C"), ("D1-A-M2", True, "A")):
        found = errs(excepted(gid, replace_all))
        assert any(gid in e and "run_setting_exception only on Tier B" in e and f"Tier {tier}" in e for e in found), \
            (gid, found)
    assert any("BARRY-A-FROZENK-TESPY" in e and "named by SO-1" in e
               for e in errs(excepted("BARRY-A-FROZENK-TESPY", False)))
    assert any("D1-A-M2" in e and "named by SO-4" in e for e in errs(excepted("D1-A-M2", True)))

    def strict_tier_b_exception(p):                  # a Tier B exception gate put into a strict sign-off item
        _item(p, "SO-4")["all_of"].append("IES134-LEG-DEFAULT")
    assert any("IES134-LEG-DEFAULT" in e and "run_setting_exception on a gate named by SO-4" in e
               for e in errs(strict_tier_b_exception))
    for gid in ("IES134-LEG-DEFAULT", "IES134-SEASON-DEFAULT", "IES134-R-FAIL21"):   # the three registered ones
        assert _gate(LATEST, gid)["tier"] == "B" and "run_setting_exception" in _gate(LATEST, gid)
    excepted_gates = ["IES134-LEG-DEFAULT", "IES134-R-FAIL21", "IES134-SEASON-DEFAULT"] + \
        (["IES134-LEG-TIGHT"] if LATER else [])          # policy_v2: its same-algorithm iterate electric setting
    assert sorted(g["gate_id"] for c in LATEST["cases"] for g in c["gates"] if "run_setting_exception" in g) == \
        sorted(excepted_gates)

    if LATER:     # R9: a same-algorithm iterate setting (policy_v2: the electric part of IES134-LEG-TIGHT)
        it = _gate(LATEST, "IES134-LEG-TIGHT")["run_setting_exception"]["setting"]
        assert LATEST["run_settings"][it]["purpose"] == s6.ITERATE_PURPOSE

        def iterate_in_tier(p):
            p["tiers"]["A"]["run_settings"].append(it)
        assert any(it in e and "never a tier setting" in e for e in errs(iterate_in_tier))

        def iterate_strict(p):
            _item(p, "SO-4")["all_of"].append("IES134-LEG-TIGHT")
        assert any("IES134-LEG-TIGHT" in e and "named by SO-4" in e for e in errs(iterate_strict))

        def iterate_undeclared(p):
            _gate(p, "IES134-LEG-TIGHT")["run_setting_exception"]["reason"] = "seeded"
        assert any("IES134-LEG-TIGHT" in e and s6.ITERATE_REASON in e for e in errs(iterate_undeclared))

        def iterate_and_tight(p):
            _gate(p, "IES134-LEG-TIGHT")["run_settings"].append("iescore_electric_tight")
        assert any("IES134-LEG-TIGHT" in e and "both set carrier electric" in e for e in errs(iterate_and_tight))

        def iterate_unexcepted(p):
            _gate(p, "IES134-LEG-TIGHT").pop("run_setting_exception")
        assert any("IES134-LEG-TIGHT" in e and it in e and "not a Tier A setting" in e
                   for e in errs(iterate_unexcepted))

        def iterate_code_vs_code(p):
            g = _gate(p, "MP9-A-PANDAPOWER")
            g["run_settings"] = [it, "pandapower"]
            g["run_setting_exception"] = {"setting": it, "reason": f"{s6.ITERATE_REASON} (seeded)"}
        assert any("MP9-A-PANDAPOWER" in e and "vs_reference_solution" in e for e in errs(iterate_code_vs_code))

        def iterate_not_engine(p):
            p["run_settings"][it]["lineage"] = "modifier"
        assert any(it in e and "is an engine setting" in e for e in errs(iterate_not_engine))

        # informed aspects: only a gate whose tolerances were chosen with the results in view is 'loosened'
        def aspects_with_tolerances(p):
            _gate(p, "IES134-LEG-TIGHT")["informed_aspects"] = ["run_setting", "tolerances"]
        for mutate in (aspects_with_tolerances, lambda p: _gate(p, "IES134-LEG-TIGHT").pop("informed_aspects")):
            found = errs(mutate)
            assert any("IES134-LEG-TIGHT" in e and "signoff_eligible must be false" in e for e in found)
            assert any(e.startswith("SO-5: IES134-LEG-TIGHT was loosened") for e in found)

        def aspects_not_informed(p):
            _gate(p, "IES134-LEG-DEFAULT")["informed_aspects"] = ["run_setting"]
        assert any("IES134-LEG-DEFAULT" in e and "only on a gate informed" in e for e in errs(aspects_not_informed))

        def aspects_twice(p):
            _gate(p, "IES134-LEG-TIGHT")["informed_aspects"] = ["run_setting", "run_setting"]
        assert any("IES134-LEG-TIGHT" in e and "distinct" in e for e in errs(aspects_twice))

    # the IES134 legacy gate compares gas: without the gas setting it is caught (rule R9)
    def legacy_tight_without_gas(p):
        _gate(p, "IES134-LEG-TIGHT")["run_settings"].remove("iescore_gas_tight")
    assert any("IES134-LEG-TIGHT" in e and "carrier gas" in e for e in errs(legacy_tight_without_gas))

    def legacy_case_without_gas(p):
        _case(p, "ies134/legacy")["carriers"].remove("gas")
    assert any("IES134-LEG-TIGHT" in e and "needs carrier gas" in e for e in errs(legacy_case_without_gas))

    # R13: version 1 supersedes nothing
    def v1_supersedes(p):
        p["supersedes"] = {"policy_version": "0.9.0", "sha256": "0" * 64, "reason": "seeded", "changed_gates": []}
    seeded_v1 = copy.deepcopy(V1)
    v1_supersedes(seeded_v1)
    assert any("supersedes must be null" in e for e in s6.check_policy(seeded_v1))
    if LATER:                                        # and a later version must name what it supersedes
        assert any("supersedes must name" in e for e in errs(lambda p: p.update(supersedes=None)))

    # (b) a single-loop case cannot satisfy the multi-loop item
    def single_loop_multiloop(p):
        _item_gates(p, "SO-2").append("BARRY-A-FROZENK-TESPY")
    assert any("SO-2" in e and "BARRY-A-FROZENK-TESPY" in e and "loop" in e for e in errs(single_loop_multiloop))

    def lower_import_minimum(p):                     # a to_be_imported case: the import minimum decides
        c = _case(p, "pandapipes/heat_multiloop")
        assert c["data_status"] == "to_be_imported"      # carried unchanged by policy_v2
        c["independent_loops_min"] = 1
        if "PP-HEAT-A-PANDAPIPES" not in _item_gates(p, "SO-2"):     # policy_v2 names only the synthetic grids
            _item_gates(p, "SO-2").append("PP-HEAT-A-PANDAPIPES")
    assert any("SO-2" in e and "PP-HEAT-A-PANDAPIPES" in e for e in errs(lower_import_minimum))

    if LATER:                                        # the one-loop pandapipes net of policy_v2 cannot carry SO-2
        def one_loop_pandapipes(p):
            _item_gates(p, "SO-2").append("PPD-HEAT-A-PANDAPIPES")
        assert any("SO-2" in e and "PPD-HEAT-A-PANDAPIPES" in e and "loop" in e for e in errs(one_loop_pandapipes))

    def fewer_grid_loops(p):
        _case(p, "synthetic/grid_multisource")["independent_loops"] = 1
    assert any("SO-2" in e and "SYN-A-TESPY" in e and "loop" in e for e in errs(fewer_grid_loops))

    # (c) a friction-sensitive gate made deciding against published answers (rule R10)
    def loop_deciding(p):
        _gate(p, "BARRY-C-LOOP")["report_only"] = False
    assert any("BARRY-C-LOOP" in e and "friction-sensitive" in e for e in errs(loop_deciding))

    def route_deciding(p):
        _gate(p, "BARRY-C-T-ROUTE")["report_only"] = False
    assert any("BARRY-C-T-ROUTE" in e and "friction-sensitive" in e for e in errs(route_deciding))

    # (d) a negative control that cannot separate a wrong law from a correct one
    def weak_negative_control(p):
        _gate(p, "D1-NEG")["tolerances"]["heat_m_kg_s"]["min_abs"] = 1.0e-15
    assert any("D1-NEG" in e and "min_abs" in e for e in errs(weak_negative_control))

    # (f) lineage: a Gu-group code cannot satisfy the public items, even at Tier A on public data
    def gu_lineage(p):
        _item(p, "SO-1")["any_of"].append("BARRY-A-FROZENK-SOLUTIL")
    assert any("SO-1" in e and "BARRY-A-FROZENK-SOLUTIL" in e and "non-Gu" in e for e in errs(gu_lineage))

    # eligibility and stages
    def ineligible_signoff(p):
        _item(p, "SO-5")["all_of"].append("WGU-HS1-C-COND")
    assert any("WGU-HS1-C-COND" in e and "signoff_eligible" in e for e in errs(ineligible_signoff))

    def informed_loose_but_eligible(p):
        _gate(p, "WGU-HS3-C").pop("signoff_eligible")
    assert any("WGU-HS3-C" in e and "signoff_eligible must be false" in e for e in errs(informed_loose_but_eligible))

    def unknown_stage(p):
        _gate(p, "D1-A-M2")["stage"] = "S6c"
    assert any("D1-A-M2" in e and "stage" in e for e in errs(unknown_stage))

    def unknown_sample(p):
        _gate(p, "IES134-SEASON-TIGHT")["sample"] = "season70"
    assert any("IES134-SEASON-TIGHT" in e and "sample" in e for e in errs(unknown_sample))

    def gated_report_only_sample(p):
        _gate(p, "IES134-SEASON-TIGHT")["sample"] = "smoke_fail10"
    assert any("IES134-SEASON-TIGHT" in e and "report_only" in e for e in errs(gated_report_only_sample))

    def private_constants_in_public_case(p):
        _case(p, "barry_liu2016/paper")["conventions"]["constants_source"] = "case_file"
    assert any("barry_liu2016/paper" in e and "constants_source" in e for e in errs(private_constants_in_public_case))

    def open_loops_on_available_data(p):
        _case(p, "wgu101/HS2")["independent_loops"] = None
    assert any("wgu101/HS2" in e and "independent_loops" in e for e in errs(open_loops_on_available_data))

    if "season58" in LATEST["samples"]:          # policy_v3: round-off floors (R9) and a derived sample (R13)
        floor = "iescore_electric_tight_floor"

        def floor_unknown_base(p):
            p["run_settings"][floor]["floor_of"] = "iescore_electric_tighter"
        assert any(floor in e and "not defined" in e for e in errs(floor_unknown_base))

        def floor_other_lineage(p):
            p["run_settings"]["external_tight_floor"]["floor_of"] = "iescore_electric_tight"
        assert any("external_tight_floor" in e and "lineage and carrier" in e for e in errs(floor_other_lineage))

        def floor_of_iterate(p):
            p["run_settings"][floor]["floor_of"] = "iescore_electric_matpower_iterate"
        assert any(floor in e and "plain setting" in e for e in errs(floor_of_iterate))

        def floor_and_base(p):
            _gate(p, "BARRY-A-EL-MATPOWER")["run_settings"].append("iescore_electric_tight")
        assert any("BARRY-A-EL-MATPOWER" in e and "names both" in e for e in errs(floor_and_base))

        def floor_unanchored(p):                     # without floor_of it is no tier setting (R9)
            p["run_settings"][floor].pop("floor_of")
        assert any("BARRY-A-EL-MATPOWER" in e and floor in e and "not a Tier A setting" in e
                   for e in errs(floor_unanchored))
        assert any("BARRY-C-EL-IPSA" in e and "not a Tier C setting" in e for e in errs(floor_unanchored))

        def floor_outside_its_tier(p):               # Tier B lists no electric setting, so no electric floor either
            _gate(p, "IES134-B-SOLUTIL-SHIPPED")["run_settings"].append(floor)
        assert any("IES134-B-SOLUTIL-SHIPPED" in e and "not a Tier B setting" in e
                   for e in errs(floor_outside_its_tier))

        def derived_count(p):
            p["samples"]["season58"]["count"] = 59
        assert any("samples.season58" in e and "derived sample" in e for e in errs(derived_count))

        def derived_from_nothing(p):
            p["samples"]["season58"]["derived_from"] = "season99"
        assert any("samples.season58" in e and "not a registered sample" in e for e in errs(derived_from_nothing))

        def removed_twice(p):
            rm = p["samples"]["season58"]["removed"]
            rm[1] = dict(rm[0])
        assert any("samples.season58" in e and "distinct" in e for e in errs(removed_twice))

        # S6a-2c review: a floor only of the two registered bases and with the formula in its text; a removed time
        # names its legacy-side source (a sha256), so a later version cannot loosen a sign-off gate on structure alone
        def floor_of_another_setting(p):
            p["run_settings"]["iescore_M2_tight_floor"] = dict(p["run_settings"]["iescore_M2_tight"],
                                                               floor_of="iescore_M2_tight",
                                                               what=p["run_settings"][floor]["what"])
        assert any("iescore_M2_tight_floor" in e and "is not one of" in e for e in errs(floor_of_another_setting))

        def floor_without_formula(p):
            p["run_settings"][floor]["what"] = "the engine at a looser stop where round-off bites"
        assert any(floor in e and "states the formula" in e for e in errs(floor_without_formula))

        def removed_without_source(p):
            p["samples"]["season58"]["removed"][0].pop("source")
        assert any("samples.season58" in e and "legacy-side source" in e for e in errs(removed_without_source))

        def removed_source_without_hash(p):
            p["samples"]["season58"]["removed"][1]["source"] = "the version-2 engine comparison"
        assert any("samples.season58" in e and "2019-12-26 23:45" in e for e in errs(removed_source_without_hash))

        # the sample aspect is what keeps the season gates eligible: as a tolerance aspect their mixed legacy
        # tolerances would count as loosened with the results in view (and SO-5 could not name them)
        def sample_as_tolerances(p):
            _gate(p, "IES134-SEASON-DEFAULT")["informed_aspects"] = ["tolerances", "sample"]
        found = errs(sample_as_tolerances)
        assert any("IES134-SEASON-DEFAULT" in e and "signoff_eligible must be false" in e for e in found)
        assert any(e.startswith("SO-5: IES134-SEASON-DEFAULT was loosened") for e in found)


def test_registered_numbers_are_the_critics_step_1():
    """The values registered on 2026-10-26 (critic step 1, the existing electric test thresholds, the wgu gas gates)."""
    a, b = LATEST["tiers"]["A"]["tolerances"], LATEST["tiers"]["B"]["tolerances"]
    assert a["heat_m_kg_s"] == {"abs": 1.0e-9, "rel_floor": 1.0}
    for q in ("heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW", "heat_slack_enthalpy_exact_MW"):
        assert a[q] == {"abs": 1.0e-9}, q
        assert b[q] == {"abs": 1.0e-4}, q
    assert b["heat_m_kg_s"] == {"abs": 1.0e-4}
    assert (a["el_Vm_pu"], a["el_Va_deg"], a["el_slack_P_MW"], a["el_PV_Q_Mvar"]) == (
        {"abs": 1.0e-10}, {"abs": 1.0e-8}, {"abs": 1.0e-8}, {"abs": 1.0e-8})
    for k in (1, 2, 3):
        t = _gate(LATEST, f"WGU-GS{k}-C")["tolerances"]
        assert (t["gas_p_MPa"]["abs"], t["gas_q_kg_s"]["abs"]) == (1.0e-8, 1.0e-7)
    rs = LATEST["run_settings"]
    tight = rs["iescore_M2_tight"]["what"]
    for frag in ("tol_hyd_mass=1e-15", "tol_q=1e-14", "tol_T=1e-13", "max_outer=2000", "stall_outer=400"):
        assert frag in tight
    assert "ElectricOptions(tol=1e-12)" in rs["iescore_electric_tight"]["what"]
    assert "GasOptions(tol_flow=1e-11, tol_law_rel=1e-14, max_it=200)" in rs["iescore_gas_tight"]["what"]
    assert {"iescore_M2_tight", "iescore_M3", "iescore_gas_tight", "iescore_electric_tight"} <= \
        set(LATEST["tiers"]["A"]["run_settings"])
    assert "iescore_M2_default" not in LATEST["tiers"]["A"]["run_settings"] + LATEST["tiers"]["B"]["run_settings"]
    assert "1e-12" in rs["external_tight"]["what"]
    assert "max(half a unit of the last printed digit, the authors' stated eps)" in LATEST["tiers"]["C"]["rule"]
    for gid in ("D1-A-M2", "D1-A-M3", "D1-A-FROZENK"):
        t = _gate(LATEST, gid)["tolerances"]
        assert t["heat_m_kg_s"] == {"abs": 1.0e-9} and t["heat_Ts_K"] == {"abs": 1.0e-9}
    assert _gate(LATEST, "D1-NEG")["tolerances"]["heat_m_kg_s"] == {"min_abs": 1.0e-3}
    assert _gate(LATEST, "BARRY-C-COUPLED")["tolerances"]["el_P_MW"]["abs"] == 1.0e-4      # critic step 9


def test_slack_power_definition_is_named_and_defined():
    defs = LATEST["definitions"]["slack_power"]
    assert set(defs) == {"nodal", "enthalpy_exact"}
    for case in LATEST["cases"]:
        if "heat" in case["carriers"] and case["data_status"] != "to_be_imported":
            assert case["conventions"]["slack_power_definition"] in defs, case["case_id"]
            assert case["conventions"]["slack_convention"] in LATEST["definitions"]["slack_conventions"]


def test_signoff_items_cover_the_required_s6_evidence():
    items = {it["id"]: it for it in LATEST["signoff"]["items"]}
    assert set(items) >= {f"SO-{i}" for i in range(1, 9)}
    index = s6.gate_index(LATEST)
    # SO-1..3: a non-Gu-group code (TESPy or pandapipes) at Tier A on public heat, multi-loop heat and gas cases
    for so, carrier in (("SO-1", "heat"), ("SO-2", "heat"), ("SO-3", "gas")):
        for gid in _item_gates(LATEST, so):
            case, g = index[gid]
            assert carrier in case["carriers"] and case["public"] and g["tier"] == "A"
            assert any(s in ("tespy", "pandapipes") for s in g["run_settings"]), gid
    assert {"D1-A-M2", "D1-A-M3", "D1-NEG"} <= set(items["SO-4"]["all_of"])
    assert {"IES134-LEG-TIGHT", "IES134-LEG-DEFAULT", "IES134-SEASON-TIGHT", "IES134-SEASON-DEFAULT"} <= \
        set(items["SO-5"]["all_of"])
    assert any("public_release_sim" in c for c in items["SO-6"]["checks"])
    assert "not waived" in LATEST["signoff"]["rule"] and "BOTH stages" in LATEST["signoff"]["rule"]
    assert "EVERY execution" in items["SO-7"]["requirement"]


def test_every_gate_runs_and_is_staged():
    """Rule R5 (every non-report-only gate of an available case runs before sign-off) and rule R12 (stages)."""
    r5 = next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R5"))
    assert "not_run blocks sign-off" in r5
    assert "exploratory" in r5 and "cannot be dropped" in r5
    assert set(LATEST["stages"]) == {"S6a", "S6b"}
    stage = {g["gate_id"]: g["stage"] for c in LATEST["cases"] for g in c["gates"]}
    for gid in ("D1-A-M2", "BARRY-A-FROZENK-TESPY", "IES134-A-TESPY", "MP9-A-PANDAPOWER", "PP-HEAT-A-PANDAPIPES",
                "SYN-A-TESPY", "IES134-LEG-TIGHT", "BARRYSU-A-TESPY"):
        assert stage[gid] == "S6a", gid
    if LATER:     # the one-loop pandapipes net of policy_v2 prescribes its withdrawals: the S6b heat mode
        assert stage["PPD-HEAT-A-PANDAPIPES"] == stage["PPD-HEAT-C"] == "S6b"
    for gid in ("WGU-HS1-A-TESPY", "WGU-HS2-C", "WGU-GS1-A-PANDAPIPES", "WGU-GS1-A-SOLUTIL", "PP-GAS-A-PANDAPIPES",
                "IES134-SEASON-TIGHT"):
        assert stage[gid] == "S6b", gid
    for gid in ("WGU-HS1-C-COND", "WGU-HS3-C-COND", "WGU-HS1-C", "WGU-HS3-C"):
        assert _gate(LATEST, gid)["signoff_eligible"] is False, gid


def test_later_versions_inherit_unchanged_gates():
    """Rule R13: a later version inherits the execution history of every gate it carries unchanged, and
    supersedes.changed_gates lists exactly the changed or dropped gates (check_supersession on a synthetic v2)."""
    r13 = next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R13"))
    for frag in ("inherits the execution history", "first complete run under any version", "under every version",
                 "satisfies the sign-off of v<N+1> for a gate unchanged", "cannot be re-registered unchanged to erase "
                 "the failure", "changed_gates", "never edited"):
        assert frag in r13, frag
    if LATER:     # a partial execution is logged, never a complete run, and stays under a changed gate's old entry
        for frag in ("A partial execution", "it is not a complete run", "stays under the earlier entry"):
            assert frag in r13, frag
    assert "R13" in next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R3"))
    assert "R13" in next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R5"))
    assert "every other version (R13)" in _item(LATEST, "SO-7")["requirement"]
    assert "SO-2, and with it S6, can be met only after a policy_v<N+1> imports" in V1["signoff"]["rule"]
    v1_sha = REGISTERED_SHA256["policy_v1.yaml"]
    nxt = f"{int(str(LATEST['policy_version']).split('.')[0]) + 1}.0.0"

    def v2(mutate=None, changed=()):
        p = copy.deepcopy(LATEST)
        p["policy_version"] = nxt
        p["supersedes"] = {"policy_version": LATEST["policy_version"], "sha256": v1_sha, "reason": "seeded",
                           "changed_gates": [{"gate_id": g, "reason": "seeded"} for g in changed]}
        if mutate:
            mutate(p)
        return p
    plain = v2()
    assert s6.check_supersession(LATEST, plain) == [] and s6.check_policy(plain) == []
    for engine in ENGINES:
        assert vc.validate(plain, SCHEMA, engine) == [], engine
        bad = copy.deepcopy(plain)
        bad["supersedes"].pop("changed_gates")
        assert vc.validate(bad, SCHEMA, engine), engine

    def widen(p):                                    # a gate changed after a (failed) run
        _gate(p, "D1-A-M2")["tolerances"]["heat_Tr_K"]["abs"] = 1.0e-8
    assert any("D1-A-M2" in e and "not listed" in e for e in s6.check_supersession(LATEST, v2(widen)))
    assert s6.check_supersession(LATEST, v2(widen, changed=["D1-A-M2"])) == []
    # an unchanged gate cannot be re-registered to start a new record (it would erase a failure)
    assert any("IES134-LEG-TIGHT" in e and "carried unchanged" in e
               for e in s6.check_supersession(LATEST, v2(changed=["IES134-LEG-TIGHT"])))

    if LATER:     # a changed gate keeps the entries of every aspect its informed_aspects omits
        def loosen_quietly(p):
            _gate(p, "IES134-LEG-TIGHT")["tolerances"]["el_Vm_pu"]["abs"] = 1.0e-10
        assert any("IES134-LEG-TIGHT" in e and "informed_aspects omits tolerances" in e
                   for e in s6.check_supersession(LATEST, v2(loosen_quietly, changed=["IES134-LEG-TIGHT"])))

        def report_only_quietly(p):
            _gate(p, "IES134-LEG-TIGHT")["report_only"] = True
        assert any("IES134-LEG-TIGHT" in e and "informed_aspects omits report_only" in e
                   for e in s6.check_supersession(LATEST, v2(report_only_quietly, changed=["IES134-LEG-TIGHT"])))

        def reworded(p):
            _gate(p, "IES134-LEG-TIGHT")["note"] += " (seeded)"
        assert s6.check_supersession(LATEST, v2(reworded, changed=["IES134-LEG-TIGHT"])) == []

    def drop(p):
        _case(p, "ies134/legacy")["gates"] = [g for g in _case(p, "ies134/legacy")["gates"]
                                              if g["gate_id"] != "IES134-LEG-TIGHT"]
    assert any("IES134-LEG-TIGHT" in e and "dropped" in e for e in s6.check_supersession(LATEST, v2(drop)))

    def run_setting_redefined(p):                    # the gate entry is the same, its run setting is not
        p["run_settings"]["iescore_M2_tight"]["what"] += " (seeded)"
    found = s6.check_supersession(LATEST, v2(run_setting_redefined))
    assert any(e.startswith("D1-A-M2:") and "changed" in e for e in found)
    assert not any(e.startswith("WGU-GS1-C:") for e in found)          # runs at iescore_gas_tight only

    def convention_changed(p):
        _case(p, "barry_liu2016/paper")["conventions"]["Ta_C"] = 10.5
    assert any("BARRY-C-SLACK" in e for e in s6.check_supersession(LATEST, v2(convention_changed)))

    pending = next((c for c in LATEST["cases"] if c["data_status"] == "to_be_imported"),
                   _case(LATEST, "synthetic/grid_multisource"))

    def imported(p):                                 # importing a to_be_imported case (or moving a file) changes its gates
        c = _case(p, pending["case_id"])
        c["data_status"], c["file"] = "in_repo", "cases/benchmarks/x/imported.json"
    assert {e.split(":")[0] for e in s6.check_supersession(LATEST, v2(imported))} == \
        {g["gate_id"] for g in pending["gates"]}
    assert any("NEW-GATE" in e and "not a gate of" in e for e in s6.check_supersession(LATEST, v2(changed=["NEW-GATE"])))
    assert s6.check_supersession(LATEST, v2(lambda p: p["supersedes"].update(policy_version="0.1.0")))
    no_list = v2()
    no_list["supersedes"].pop("changed_gates")
    assert any("changed_gates" in e for e in s6.check_policy(no_list))
    no_sup = v2()
    no_sup["supersedes"] = None
    assert any("supersedes must name" in e for e in s6.check_policy(no_sup))
    assert s6.check_supersession(LATEST, no_sup)


def test_legacy_tight_gate_carries_the_reference_table():
    """IES134-LEG-TIGHT gates heat, cold, gas and voltages with the values of test_tolerances.tight of
    cases/reference/iescore_legacy_abc1-4.json and names the zero-demand-leaf exception. It runs heat, cold and gas
    tight; its electric quantities run at the tight setting in policy_v1 and, from policy_v2 on, at the same-algorithm
    iterate setting iescore_electric_matpower_iterate (the engine's electric default, which reproduces the legacy
    MATPOWER Newton iterate of the tight states), declared as such."""
    case, g = s6.gate_index(LATEST)["IES134-LEG-TIGHT"]
    assert case["case_id"] == "ies134/legacy" and set(case["carriers"]) == {"heat", "gas", "electric"}
    tight = ["iescore_M2_tight", "iescore_gas_tight"]
    assert _gate(V1, "IES134-LEG-TIGHT")["run_settings"] == tight + ["iescore_electric_tight"]
    if LATER:
        assert g["run_settings"] == tight + ["iescore_electric_matpower_iterate"]
        exc = g["run_setting_exception"]
        assert exc["setting"] == "iescore_electric_matpower_iterate" and exc["reason"].startswith(s6.ITERATE_REASON)
        rs = LATEST["run_settings"]["iescore_electric_matpower_iterate"]
        assert (rs["lineage"], rs["carrier"], rs["purpose"]) == ("engine", "electric", s6.ITERATE_PURPOSE)
        for frag in ("ElectricOptions() at its defaults (tol 1e-10", "legacy/demo_mef/MAIN.m:460", "3 iterations",
                     "not a physically tight solve"):
            assert frag in rs["what"], frag
        # the stop it names is the engine's default (read from the source; the engine is not imported here)
        electric = (REPO / "iescore" / "iescore" / "electric.py").read_text(encoding="utf-8")
        assert re.search(r"class ElectricOptions:\n    tol: float = 1e-10 ", electric)
        assert "a same-algorithm iterate check" in g["compared"] and "gen_Pg and gen_Qg" in g["compared"]
        assert g["informed_by_scouting"] and g["informed_aspects"] == ["run_setting"]
        assert "AI4R_S6_GATE_RUN=1" in g["note"]
    table_key = {"heat_m_t_h": "m_pipeH", "heat_Ts_K": "Ts_H", "heat_Tr_K": "Tr_H", "heat_slack_nodal_MW": "HS1_H",
                 "cold_m_t_h": "m_pipeC", "cold_Ts_K": "Ts_C", "cold_Tr_K": "Tr_C", "gas_P_kPa": "Pnode_G",
                 "gas_f_m3_h": "f_pipeG", "el_Vm_pu": "Vm", "el_Va_deg": "Va_deg"}
    assert set(g["quantities"]) == set(g["tolerances"]) == set(table_key)
    assert all(set(t) <= {"abs", "note"} for t in g["tolerances"].values())
    assert "G78" in g["compared"] and "G87" in g["compared"] and "1e-6 m3/h" in g["compared"]
    assert "gen_Pg" in g["compared"] and "CCHP_G" in g["compared"] and "GS1_G" in g["compared"]
    ref = REPO / "cases" / "reference" / "iescore_legacy_abc1-4.json"
    if not ref.is_file():
        assert _removed_for_release("cases/reference/iescore_legacy_abc1-4.json")
        pytest.skip("cases/reference/iescore_legacy_abc1-4.json removed for a public release")
    assert hashlib.sha256(ref.read_bytes()).hexdigest() in case["data_source"], "reference file changed"
    tt = json.loads(ref.read_text(encoding="utf-8"))["test_tolerances"]
    for q, key in table_key.items():
        assert g["tolerances"][q]["abs"] == tt["tight"][key], q
    assert tt["zero_demand_gas_leaves"] == ["G78", "G87"]
    assert tt["tight"]["f_pipeG_zero_demand_leaves"] == 1.0e-6 and tt["tight"]["f_pipeG"] == 1.0e-7


def _gate_input_pins(pol: dict) -> list:
    """(file, sha256, where, gate ids) of the gate inputs outside REGISTERED_CASE_FILES that a version pins: the
    matpower/case9 data file (its data_source), the legacy reference table (the data_source of ies134/legacy) and,
    where SO-7 states it, the R1 key numbers (test_r1_key_numbers_snapshot, IES134-LEG-DEFAULT)."""
    case9, leg = _case(pol, "matpower/case9"), _case(pol, "ies134/legacy")
    m9 = re.search(r"sha256 ([0-9a-f]{64})", case9["data_source"])
    assert m9 and case9["file"] == "iescore/iescore/examples/case9_electric.json"
    ml = re.search(re.escape(LEGACY_TABLE) + r" \(sha256 ([0-9a-f]{64})\)", leg["data_source"])
    assert ml, f"the ies134/legacy data_source must state the sha256 of {LEGACY_TABLE}"
    pins = [(case9["file"], m9.group(1), "the matpower/case9 data_source", {g["gate_id"] for g in case9["gates"]}),
            (LEGACY_TABLE, ml.group(1), "the ies134/legacy data_source", {g["gate_id"] for g in leg["gates"]})]
    m1 = re.search(re.escape(R1_KEY_NUMBERS) + r", sha256 ([0-9a-f]{64})", _item(pol, "SO-7")["requirement"])
    if m1:
        pins.append((R1_KEY_NUMBERS, m1.group(1), "SO-7", {"IES134-LEG-DEFAULT"}))
    return pins


def test_gate_inputs_outside_the_case_files_are_pinned():
    """Rules R2 and R13 for the gate inputs that REGISTERED_CASE_FILES does not cover: the data file of matpower/case9
    (gates MP9-*, iescore/iescore/examples/case9_electric.json), the legacy reference table
    (cases/reference/iescore_legacy_abc1-4.json, gates IES134-* of ies134/legacy) and, from policy_v2 on, the R1 key
    numbers (cases/reference/R1_abc1_key_numbers.json, the reference of the IES134-LEG-DEFAULT test
    test_r1_key_numbers_snapshot) have the sha256 that each version states, on the working tree and, where git and the
    history are available, on every commit from that version's registration commit on (git log --full-history), as
    the case-file pin. A change is accepted only from the registration of a later version whose
    supersedes.changed_gates lists a gate that uses the file. A file removed in a public-release tree is skipped."""
    versions = [(p, yaml.safe_load(p.read_text(encoding="utf-8"))) for p in POLICY_FILES]
    if LATER:                                        # policy_v2 pins the R1 key numbers in SO-7
        assert R1_KEY_NUMBERS in [rel for rel, _, _, _ in _gate_input_pins(LATEST)], \
            f"SO-7 must state the sha256 of {R1_KEY_NUMBERS}"
    use_git = _git("rev-parse", "HEAD") is not None
    checked = present = 0
    for k, (p, pol) in enumerate(versions):
        later = []                                     # (registration commit or None, changed gate ids)
        for q, qpol in versions[k + 1:]:
            changed = {c["gate_id"] for c in (qpol.get("supersedes") or {}).get("changed_gates") or []}
            later.append((_first_commit(q.relative_to(REPO).as_posix()) if use_git else None, changed))
        reg = _first_commit(p.relative_to(REPO).as_posix()) if use_git else None
        for rel, digest, where, gates in _gate_input_pins(pol):
            changers = [r for r, changed in later if gates & changed]
            path = REPO / rel
            if path.is_file():
                present += 1
                if not changers:
                    actual = hashlib.sha256(path.read_bytes()).hexdigest()
                    assert actual == digest, (
                        f"{rel} changed after {p.name} registered it (sha256 {actual}; {where} states {digest})")
                    checked += 1
            elif not changers:
                assert _removed_for_release(rel), (
                    f"{rel} missing (allowed only in a public-release tree for a removable RELEASE_LICENSING.yaml "
                    "item)")
            if reg is None:
                continue                               # not committed yet: the working tree is the version's state
            log = _git("log", "--format=%H", "--full-history", f"{reg}..HEAD", "--", rel)
            for c in [reg] + (log.stdout.decode().split() if log is not None else []):
                if any(r is not None and _git("merge-base", "--is-ancestor", r, c) is not None for r in changers):
                    continue                           # from the registration of a later version that changes it
                shown = _git("show", f"{c}:{rel}")
                if shown is None:
                    assert _removed_for_release(rel), \
                        f"{rel} is missing at commit {c[:12]} after {p.name} registered it"
                    continue
                actual = hashlib.sha256(shown.stdout).hexdigest()
                assert actual == digest, (
                    f"{rel}: commit {c[:12]} changes the file {p.name} pins (sha256 {actual}; {where} states "
                    f"{digest}); rules R2 and R13")
                checked += 1
    if present == 0:
        pytest.skip(f"{[rel for rel, _, _, _ in _gate_input_pins(LATEST)]} removed for a public release")
    assert checked > 0


def test_review_gates_are_registered():
    index = s6.gate_index(LATEST)
    for gid in ("WGU-GS1-A-SOLUTIL", "WGU-GS2-A-SOLUTIL", "WGU-GS3-A-SOLUTIL", "MP118-A-INDEP",
                "BARRY-A-EL-PANDAPOWER", "BARRY-A-EL-INDEP", "BARRYSU-A-TESPY"):
        assert gid in index, gid
    assert _case(V1, "barry_solutil/test_workbook")["data_status"] == "to_be_imported"
    if LATER:                                        # imported by policy_v2
        assert _case(LATEST, "barry_solutil/test_workbook")["data_status"] == "in_repo"


def _v2():
    p = S6 / "policy_v2.yaml"
    if not p.is_file():
        pytest.skip("policy_v2.yaml not registered")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def test_v2_imports_the_three_s6a_cases():
    """policy_v2 settles the three to_be_imported S6a cases of policy_v1 (rule R2): it imports barry_solutil and the
    4 x 4 synthetic grid; supersedes.changed_gates are exactly their five gates (rule R13: the case entry, data status
    and file included, belongs to every gate's registration, so an import changes every gate of the case) and the
    carried gates of V2_CHANGED_CARRIED, which change only in the listed entries (IES134-LEG-TIGHT: its electric run
    setting; its v1 partial executions stay under policy_v1). No
    pandapipes net qualifies for pandapipes/heat_multiloop, which is carried unchanged with its gates (still
    to_be_imported, independent_loops_min 2); the one-loop pandapipes net is a new case with new gates, its
    velocity gate report-only by rule R10 (friction law not published) with the quoted test tolerance under the Tier C
    rule, the quote in the case file. The 5 x 5 grid is a new case; SO-2 needs TESPy on both grids."""
    v2 = _v2()
    sup = v2["supersedes"]
    assert sup["policy_version"] == V1["policy_version"] and sup["sha256"] == REGISTERED_SHA256["policy_v1.yaml"]
    assert "changes the registration of EVERY gate of that case" in sup["reason"] and "no execution" in sup["reason"]
    assert "only in provenance.converter.sha256" in sup["reason"]
    assert {c["gate_id"] for c in sup["changed_gates"]} == {g["gate_id"] for cid in V2_IMPORTED
                                                            for g in _case(V1, cid)["gates"]} | set(V2_CHANGED_CARRIED)
    for gid, keys in V2_CHANGED_CARRIED.items():     # a carried case, its gate changed in the listed entries only
        a, b = _gate(V1, gid), _gate(v2, gid)
        assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} <= set(keys), gid
        assert s6.gate_registration(V1, gid)["case"] == s6.gate_registration(v2, gid)["case"], gid
        reason = next(c["reason"] for c in sup["changed_gates"] if c["gate_id"] == gid)
        assert "stay logged under policy_v1" in reason and "do not count toward this new record" in reason, gid
        assert gid in sup["reason"] and gid in v2["scouting_disclosure"]["informed_gates"], gid
    assert set(s6.gate_index(v2)) - set(s6.gate_index(V1)) == V2_NEW_GATES
    assert set(s6.gate_index(V1)) <= set(s6.gate_index(v2))                     # nothing dropped
    assert {c["case_id"] for c in v2["cases"]} - {c["case_id"] for c in V1["cases"]} == set(V2_NEW_CASES)
    pending_v1 = {c["case_id"] for c in V1["cases"] if c["data_status"] == "to_be_imported"}
    for cid in V2_IMPORTED:
        assert cid in pending_v1 and _case(V1, cid)["file"] is None
        c = _case(v2, cid)
        assert c["data_status"] == "in_repo" and c["file"].startswith("cases/benchmarks/"), cid
        assert "independent_loops_min" not in c and "imported by policy_v2" in c["data_source"], cid
    for cid in V2_CARRIED_PENDING:                   # carried unchanged: same case entry, same gates
        assert cid in pending_v1 and _case(v2, cid) == _case(V1, cid), cid
        assert _case(v2, cid)["independent_loops_min"] == 2
        for g in _case(V1, cid)["gates"]:
            assert s6.gate_registration(V1, g["gate_id"]) == s6.gate_registration(v2, g["gate_id"]), g["gate_id"]
    for cid in V2_NEW_CASES:
        c = _case(v2, cid)
        assert c["data_status"] == "in_repo" and c["file"].startswith("cases/benchmarks/"), cid
        assert "policy_v2" in c["data_source"], cid
    loops = {c["case_id"]: c["independent_loops"] for c in v2["cases"]}
    assert loops["synthetic/grid_multisource"] == 9 and loops["synthetic/grid_multisource_5x5"] == 16
    assert loops["pandapipes/heat_delta_2sinks"] == 1 and loops["barry_solutil/test_workbook"] == 1
    assert loops["pandapipes/heat_multiloop"] is None
    so2 = _item(v2, "SO-2")
    assert so2.get("all_of") == ["SYN-A-TESPY", "SYN5-A-TESPY"] and "any_of" not in so2      # both grids
    assert _item(v2, "SO-1") == _item(V1, "SO-1")
    # the one-loop pandapipes net: friction law not published, so its velocity gate is report-only by rule R10
    ppd = _case(v2, "pandapipes/heat_delta_2sinks")
    assert ppd["conventions"]["friction_law"] == "not_published"
    g = _gate(v2, "PPD-HEAT-C")
    assert g["report_only"] is True and g["kind"] == "vs_published" and "tolerance_rule" not in g
    deciding = copy.deepcopy(v2)
    _gate(deciding, "PPD-HEAT-C")["report_only"] = False
    assert any("PPD-HEAT-C" in e and "R10" in e for e in s6.check_policy(deciding))
    t = g["tolerances"]["heat_v_mean_m_s"]
    assert t["abs"] == s6.tier_c_rule(t) == t["authors_eps"] == 0.05
    quote = "test_heat_transfer_openmodelica.py:48 'assert np.all(v_diff_abs < 0.05)'"
    assert quote.split(" ", 1)[1] in t["note"]
    assert "frozen_K_pandapipes" in _gate(v2, "PPD-HEAT-A-PANDAPIPES")["run_settings"]
    pp = REPO / ppd["file"]
    if pp.is_file():
        doc = json.loads(pp.read_text(encoding="utf-8"))
        assert quote in " ".join(doc["provenance"]["evidence"])
        assert doc["model"]["heat"]["friction_law"] == "not_published"
        assert "NTU" not in json.dumps(doc)          # the converter applies no law to the reference values
    else:
        assert _removed_for_release(ppd["file"])
    # the SolUtil workbook is the one policy_v1 registered
    v1_hash = re.search(r"sha256 ([0-9a-f]{64})", _case(V1, "barry_solutil/test_workbook")["data_source"]).group(1)
    assert v1_hash in _case(v2, "barry_solutil/test_workbook")["data_source"]
    assert "4.1-5.8" in _case(V1, "barry_solutil/test_workbook")["data_source"]
    assert "misreading" in _case(v2, "barry_solutil/test_workbook")["data_source"]
    bs = REPO / _case(v2, "barry_solutil/test_workbook")["file"]
    if bs.is_file():
        src = {x["source_id"]: x for x in json.loads(bs.read_text(encoding="utf-8"))["provenance"]["sources"]}
        assert src["solutil_workbook"]["sha256"] == v1_hash
    # carried gates keep their registration (the rule itself is check_supersession, in the registration test)
    for gid in ("D1-A-M2", "IES134-LEG-DEFAULT", "BARRY-A-FROZENK-TESPY", "WGU-GS1-A-PANDAPIPES", "PP-HEAT-C"):
        assert s6.gate_registration(V1, gid) == s6.gate_registration(v2, gid), gid


def test_v2_synthetic_grids_are_the_generators_output():
    """The synthetic grids of policy_v2 are exactly what the pinned generator writes (deterministic, every parameter
    in the file): nodes, pipes, loops, the source injections and the model constants (model.heat and the constants
    list equal the generator's CONSTANTS). The inputs are compared exactly; the two derived
    per-pipe values use libm pow, so they are compared to 1e-15 relative (one ulp may differ on another libm)."""
    v2 = _v2()
    gen_path = S6 / "tools" / "gen_s6_synthetic_grids.py"
    spec = importlib.util.spec_from_file_location("ai4r_s6_synthetic_generator", gen_path)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    seeds = dict(gen.GRIDS)
    derived = ("darcy_f_at_reference_dimless", "K_frozen_Pa_s2_kg2")
    cases = [c for c in v2["cases"] if c["case_id"].startswith("synthetic/")]
    assert sorted(c["independent_loops"] for c in cases) == [9, 16]
    for c in cases:
        f = REPO / c["file"]
        if not f.is_file():
            assert _removed_for_release(c["file"]), c["file"]
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        net = doc["network"]["heat"]
        n = int(round(len(net["nodes"]) ** 0.5))
        g = gen.grid(n, seeds[n])
        assert net["nodes"] == g["nodes"], c["case_id"]
        assert len(net["pipes"]) == len(g["pipes"]), c["case_id"]
        for a, b in zip(net["pipes"], g["pipes"]):
            assert set(a) == set(b) and all(k in a for k in derived), (c["case_id"], a.get("id"))
            assert {k: v for k, v in a.items() if k not in derived} == {k: v for k, v in b.items() if k not in derived}
            for k in derived:
                assert math.isclose(a[k], b[k], rel_tol=1e-15, abs_tol=0.0), (c["case_id"], a["id"], k, a[k], b[k])
        assert [lp["nodes"] for lp in net["loops"]] == g["loop_node_sequences"]
        assert doc["states"][0]["boundary"]["heat_fixed_injection"] == g["sources"] and doc["states"][0]["expected"] == []
        heat = doc["model"]["heat"]                  # the model constants are the generator's CONSTANTS
        for k in ("Ts_supply_C", "To_load_C", "Ta_C", "cp_J_kgK", "rho_kg_m3", "local_loss_alpha_dimless"):
            assert heat[k] == gen.CONSTANTS[k], (c["case_id"], k, heat[k], gen.CONSTANTS[k])
        assert doc["states"][0]["boundary"]["heat_fixed_Ts"] == [{"node": 1, "Ts_C": gen.CONSTANTS["Ts_supply_C"]}]
        assert len(doc["constants"]) == len(gen.CONSTANTS), c["case_id"]
        assert {x["name"]: x["value"] for x in doc["constants"]} == gen.CONSTANTS, c["case_id"]
        src = doc["provenance"]["sources"][0]
        assert src["path"] == "cases/s6/tools/gen_s6_synthetic_grids.py"
        assert src["sha256"] == hashlib.sha256(gen_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _v3():
    p = S6 / "policy_v3.yaml"
    if not p.is_file():
        pytest.skip("policy_v3.yaml not registered")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def _without_gates(case: dict) -> dict:
    return {k: v for k, v in case.items() if k != "gates"}


def test_v3_floors_and_season58():
    """policy_v3 (S6a-2c decisions D3, D4): supersedes.changed_gates are exactly the four Barry electric gates and
    IES134-A-SOLUTIL (round-off floors) and the two season gates (season58), each changed only in V3_CHANGED's entries
    and informed with the aspect that changed; every tolerance, quantity, state, tier and stage is version 2's, and
    version 2's run settings, samples, tiers, stages, definitions and case entries are carried word for word, so no
    other gate changes (rule R13). The two floors are floor_of their tier settings and quote the decision's texts;
    season58 is season60 without the two census failures; iescore_M3 is unchanged (decision D8, an open item in
    notes)."""
    v2, v3 = _v2(), _v3()
    sup = v3["supersedes"]
    assert sup["policy_version"] == v2["policy_version"] and sup["sha256"] == REGISTERED_SHA256["policy_v2.yaml"]
    assert {c["gate_id"] for c in sup["changed_gates"]} == set(V3_CHANGED)
    assert s6.check_supersession(v2, v3) == []
    unlisted = copy.deepcopy(v3)
    unlisted["supersedes"]["changed_gates"] = []
    assert {e.split(":")[0] for e in s6.check_supersession(v2, unlisted)} == set(V3_CHANGED)
    reasons = {c["gate_id"]: c["reason"] for c in sup["changed_gates"]}
    regulation = ("tier", "stage", "kind", "label", "quantities", "states", "elements", "tolerances", "tolerance_rule",
                  "tier_rule_exception", "report_only", "signoff_eligible", "run_setting_exception", "fallback")
    for gid, keys in V3_CHANGED.items():
        a, b = _gate(v2, gid), _gate(v3, gid)
        assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} <= set(keys), gid
        assert all(a.get(k) == b.get(k) for k in regulation), gid
        ra, rb = s6.gate_registration(v2, gid), s6.gate_registration(v3, gid)
        assert ra["case"] == rb["case"] and ra["tier"] == rb["tier"], gid
        assert b["informed_by_scouting"] and gid in v3["scouting_disclosure"]["informed_gates"], gid
        asp = set(b["informed_aspects"])
        assert ("sample" in asp) == ("sample" in keys) and ("run_setting" in asp) == ("run_settings" in keys), gid
        assert gid in sup["reason"] and ("do not count toward this new record" in reasons[gid] or
                                         "does not count toward this new record" in reasons[gid] or
                                         "Never run" in reasons[gid]), gid
    # everything else is version 2's, word for word
    for key in ("tiers", "stages", "definitions", "lineage", "evidence_classes"):
        assert v3[key] == v2[key], key
    assert {k: v for k, v in v3["run_settings"].items() if k in v2["run_settings"]} == v2["run_settings"]
    assert set(v3["run_settings"]) - set(v2["run_settings"]) == set(V3_FLOORS)
    assert {k: v for k, v in v3["samples"].items() if k in v2["samples"]} == v2["samples"]
    assert set(v3["samples"]) - set(v2["samples"]) == {"season58"}
    assert [_without_gates(c) for c in v3["cases"]] == [_without_gates(c) for c in v2["cases"]]
    assert set(s6.gate_index(v3)) == set(s6.gate_index(v2))
    for gid in set(s6.gate_index(v2)) - set(V3_CHANGED):
        assert s6.gate_registration(v2, gid) == s6.gate_registration(v3, gid), gid
    seen2 = v2["scouting_disclosure"]["seen_before_registration"]
    assert v3["scouting_disclosure"]["seen_before_registration"][:len(seen2)] == seen2
    assert set(v2["scouting_disclosure"]["informed_gates"]) < set(v3["scouting_disclosure"]["informed_gates"])
    assert all(r == next(x for x in v2["rules"] if x["id"] == r["id"]) for r in v3["rules"]
               if r["id"].split("-")[0] not in ("R9", "R11", "R13"))
    for rid in ("R9", "R11", "R13"):                 # amended by appending, version 2's text kept
        old = next(x["rule"] for x in v2["rules"] if x["id"].startswith(rid + "-"))
        new = next(x["rule"] for x in v3["rules"] if x["id"].startswith(rid + "-"))
        assert new != old and (new.startswith(old[:-1]) or rid == "R11"), rid
    # the round-off floors (decision D3)
    rs = v3["run_settings"]
    for name, base in V3_FLOORS.items():
        assert rs[name]["floor_of"] == base and rs[name]["lineage"] == rs[base]["lineage"], name
        assert rs[name].get("carrier") == rs[base].get("carrier"), name
        assert all(f in rs[name]["what"] for f in V3_FLOOR_FRAGMENTS[name]), name
        assert all(name not in t.get("run_settings", []) for t in v3["tiers"].values()), name
    assert float("2.220446049250313e-16") == sys.float_info.epsilon
    assert "never the engine's solution or a reference" in rs["external_tight_floor"]["what"]
    assert "never of the engine's solution or a reference" in rs["iescore_electric_tight_floor"]["what"]
    # S6a-2c review: S_el by xval/floor.py's own makeYbus (no engine code), Barry's value registered and checked
    assert "imports no engine code" in rs["iescore_electric_tight_floor"]["what"]
    assert "iescore.electric.make_ybus" not in rs["iescore_electric_tight_floor"]["what"]
    assert "barry_liu2016/paper S_el = 1.4920104227228761e4 p.u. within 1e-12 relative" in \
        rs["iescore_electric_tight_floor"]["what"]
    assert "tol_eff * baseMVA" not in rs["external_tight_floor"]["what"].split("(decision D3")[0]
    assert "solutil_polish" in rs["external_tight_floor"]["what"]       # SolUtil keeps its registered polish stop
    for gid, code in (("BARRY-A-EL-MATPOWER", "matpower_runpf"), ("BARRY-A-EL-PANDAPOWER", "pandapower"),
                      ("BARRY-A-EL-INDEP", "independent_nr")):
        assert _gate(v3, gid)["run_settings"] == ["iescore_electric_tight_floor", code, "external_tight_floor"], gid
        assert _gate(v3, gid)["informed_aspects"] == ["run_setting"], gid
    assert _gate(v3, "BARRY-C-EL-IPSA")["run_settings"] == ["iescore_electric_tight_floor"]     # no external code
    assert _gate(v3, "IES134-A-SOLUTIL")["run_settings"] == ["iescore_M2_tight", "solutil_polish",
                                                             "external_tight_floor"]
    assert not [g for c in v3["cases"] for g in c["gates"] if g["gate_id"] not in V3_CHANGED and
                set(g.get("run_settings", [])) & set(V3_FLOORS)]
    # season58 (decision D4)
    s58 = v3["samples"]["season58"]
    assert s58["count"] == 58 and s58["derived_from"] == "season60" and not s58["report_only"]
    assert tuple(r["state"] for r in s58["removed"]) == V3_SEASON_REMOVED
    for gid in ("IES134-SEASON-DEFAULT", "IES134-SEASON-TIGHT"):
        g = _gate(v3, gid)
        assert g["sample"] == "season58" and g["informed_aspects"] == ["sample"], gid
        assert "58 times of samples.season58" in g["compared"], gid
    assert "samples.season58" in _item(v3, "SO-5")["requirement"]
    assert _item(v3, "SO-5")["all_of"] == _item(v2, "SO-5")["all_of"]
    assert [it["id"] for it in v3["signoff"]["items"]] == [it["id"] for it in v2["signoff"]["items"]]
    assert all(it.get(k) == it2.get(k) for it, it2 in zip(v3["signoff"]["items"], v2["signoff"]["items"])
               for k in ("any_of", "all_of", "checks"))
    # notes: D8 (iescore_M3 options deferred), D5 (imported executions under R13), D6 (private records)
    notes = {n["id"].split("-")[0]: n["note"] for n in v3["notes"]}
    assert "Decision D8" in notes["N1"] and "OPEN item" in notes["N1"] and "does not change iescore_M3" in notes["N1"]
    assert "Decision D5" in notes["N2"] and "not a harness execution" in notes["N2"] and "D1-NEG" in notes["N2"]
    assert "Decision D6" in notes["N3"] and "xval/results/s6/private/" in notes["N3"]
    so7 = _item(v3, "SO-7")["requirement"]
    assert so7.startswith(_item(v2, "SO-7")["requirement"][:-1]) and "imported" in so7 and "pip freeze" in so7


def test_v3_supersession_checks_the_sample_aspect():
    """Rule R13 as policy_v3 applies it: a gate whose sample changed with the results in view names the aspect
    'sample', and its new sample is derived from the old one by removal (check_supersession)."""
    v2, v3 = _v2(), _v3()

    def mutated(fn):
        p = copy.deepcopy(v3)
        fn(p)
        return s6.check_supersession(v2, p)

    def not_derived(p):
        p["samples"]["season58"].pop("derived_from")
        p["samples"]["season58"].pop("removed")
    assert any("IES134-SEASON-DEFAULT" in e and "derived_from" in e for e in mutated(not_derived))
    assert s6.check_policy(_mutated_doc(v3, not_derived)) == []     # a plain sample is fine; the change is not

    def aspect_omitted(p):
        _gate(p, "IES134-SEASON-TIGHT")["informed_aspects"] = ["run_setting"]
    assert any("IES134-SEASON-TIGHT" in e and "informed_aspects omits sample" in e for e in mutated(aspect_omitted))

    def base_changed(p):
        p["samples"]["season60"]["count"] = 61
    assert any("IES134-SEASON-DEFAULT" in e and "registered unchanged" in e for e in mutated(base_changed))

    def floor_tolerance_quietly(p):              # informed through the run setting only: its bounds cannot move
        _gate(p, "BARRY-A-EL-MATPOWER")["tolerances"]["el_slack_P_MW"]["abs"] = 1.0e-6
    assert any("BARRY-A-EL-MATPOWER" in e and "informed_aspects omits tolerances" in e
               for e in mutated(floor_tolerance_quietly))


def _mutated_doc(doc, fn):
    p = copy.deepcopy(doc)
    fn(p)
    return p


IN_TEST_GUARD = 'set({literal}) if os.environ.get(S6_GATE_ENV) != "1" else set()'


def _spec_gates(spec) -> tuple:
    """Every gate a GATE_COMPUTING_TESTS entry names (a whole-guarded test, or a parametrized one's parts)."""
    if not isinstance(spec, dict):
        return tuple(spec)
    params = spec.get("params", {}).values()
    return tuple(spec["gates"]) + tuple(g for vals in params for gs in vals.values() for g in gs)


def _param_values(fn: ast.FunctionDef, argname: str):
    """The values of @pytest.mark.parametrize(argname, [...]) on fn (constants or pytest.param(value, ...)), or None."""
    for d in fn.decorator_list:
        if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "parametrize" and d.args and \
                isinstance(d.args[0], ast.Constant) and d.args[0].value == argname:
            vals = []
            for e in d.args[1].elts:
                if isinstance(e, ast.Call) and getattr(e.func, "attr", "") == "param" and e.args:
                    e = e.args[0]
                vals.append(ast.literal_eval(e))
            return vals
    return None


def _in_test_guard_errors(src: str, name: str, spec: dict) -> list:
    """Why the in-test guard of `name` in the module source `src` does not skip spec['entries'] unless
    AI4R_S6_GATE_RUN=1 (empty when it does): the module-level literal; the comparison kinds are exactly the kinds
    guarded inside the test plus those guarded as a whole; 'gate' is assigned once, from the variable alone (not the
    kind or abc), and used only by two skips 'if <loop variable> in gate: continue', each the first statement of its
    loop, the key loop variable its left operand: one over pairs.items() and one over the literal tuple of scalar
    entries; a gated name occurs only in a guarded entry (a key of the pairs dict with its value, or a scalar tuple
    whose first element it is), and each gated name is compared there."""
    tree = ast.parse(src)
    errs = []
    entries = set(spec["entries"])
    lit = [n for n in tree.body if isinstance(n, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == spec["entries_literal"] for t in n.targets)]
    if len(lit) != 1 or ast.literal_eval(lit[0].value) != spec["entries"]:
        errs.append(f"{spec['entries_literal']} must be the module-level literal {spec['entries']}")
    fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(fn) != 1:
        return errs + [f"{name}: no single module-level function"]
    fn = fn[0]
    kinds = _param_values(fn, "kind")
    whole = set(spec.get("params", {}).get("kind", {}))
    if kinds is None or sorted(kinds) != sorted(set(spec["kinds"]) | whole) or set(spec["kinds"]) & whole:
        errs.append(f"{name}: parametrized kinds {kinds}; the guard covers {list(spec['kinds'])} inside the test and "
                    f"{sorted(whole)} as a whole")
    assigns = [n for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and any(
        isinstance(t, ast.Name) and t.id == "gate" for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))]
    if len(assigns) != 1 or not isinstance(assigns[0], ast.Assign):
        errs.append(f"{name}: 'gate' must be assigned exactly once")
    else:
        value = assigns[0].value
        if ast.get_source_segment(src, value) != IN_TEST_GUARD.format(literal=spec["entries_literal"]):
            errs.append(f"{name}: the guard must read gate = {IN_TEST_GUARD.format(literal=spec['entries_literal'])}")
        if any(isinstance(n, ast.Name) and n.id in ("kind", "k") for n in ast.walk(value)):
            errs.append(f"{name}: the guard is conditioned on the comparison kind or abc")
    skips, loops = [], {}
    for f in ast.walk(fn):
        if not isinstance(f, ast.For):
            continue
        for st in f.body:
            t = st.test if isinstance(st, ast.If) else None
            if not (isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.In) and
                    isinstance(t.comparators[0], ast.Name) and t.comparators[0].id == "gate"):
                continue
            key = f.target.elts[0] if isinstance(f.target, ast.Tuple) else f.target
            if st is not f.body[0] or len(st.body) != 1 or not isinstance(st.body[0], ast.Continue) or st.orelse:
                errs.append(f"{name}: line {st.lineno}: a skip must be 'if <loop variable> in gate: continue', the "
                            "first statement of its loop")
            elif not (isinstance(t.left, ast.Name) and isinstance(key, ast.Name) and t.left.id == key.id):
                errs.append(f"{name}: line {st.lineno}: the skip tests {ast.unparse(t.left)}, not the loop variable "
                            f"{ast.unparse(key)}")
            else:
                skips.append(t)
                it = f.iter
                if isinstance(it, ast.Call) and isinstance(it.func, ast.Attribute) and it.func.attr == "items" and \
                        isinstance(it.func.value, ast.Name) and it.func.value.id == "pairs" and not it.args:
                    loops["pairs"] = f
                elif isinstance(it, ast.Tuple) and all(isinstance(e, ast.Tuple) and e.elts and isinstance(
                        e.elts[0], ast.Constant) and isinstance(e.elts[0].value, str) for e in it.elts):
                    loops["scalars"] = f
    if len(skips) != 2 or set(loops) != {"pairs", "scalars"}:
        errs.append(f"{name}: {len(skips)} valid skips over {sorted(loops)}; expected 2, over pairs.items() (arrays) "
                    "and the literal tuple of scalar entries")
    uses = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "gate" and isinstance(n.ctx, ast.Load)]
    if len(uses) != len(skips):
        errs.append(f"{name}: 'gate' is used outside the skips (lines {sorted(n.lineno for n in uses)}): it may not be "
                    "changed or read elsewhere")
    covered, compared = set(), set()
    pairs = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(
        n.targets[0], ast.Name) and n.targets[0].id == "pairs"]
    if len(pairs) != 1 or not isinstance(pairs[0].value, ast.Dict):
        errs.append(f"{name}: 'pairs' must be assigned once, from a dict literal")
    else:
        for k_node, v_node in zip(pairs[0].value.keys, pairs[0].value.values):
            if isinstance(k_node, ast.Constant) and k_node.value in entries:
                compared.add(k_node.value)
                covered |= {id(n) for sub in (k_node, v_node) for n in ast.walk(sub)}
    if "scalars" in loops:
        for e in loops["scalars"].iter.elts:
            if e.elts[0].value in entries:
                compared.add(e.elts[0].value)
                covered |= {id(n) for n in ast.walk(e)}
    stray = [n for n in ast.walk(fn) if isinstance(n, ast.Constant) and n.value in entries and id(n) not in covered]
    if stray:
        errs.append(f"{name}: gated entries occur outside the guarded entries: "
                    f"{sorted((n.value, n.lineno) for n in stray)}")
    if compared != entries:
        errs.append(f"{name}: guarded entries {sorted(entries - compared)} are not compared there")
    return errs


def _import_test_module(rel: str, monkeypatch, src=None) -> types.ModuleType:
    """Execute a repository test module (its source, or `src`) as a fresh module object: its decorators and marks are
    built, no test or fixture runs."""
    path = REPO / rel
    monkeypatch.syspath_prepend(str(REPO / "iescore"))
    monkeypatch.syspath_prepend(str(path.parent))
    mod = types.ModuleType(f"ai4r_s6_guard_probe_{path.stem}")
    mod.__file__ = str(path)
    exec(compile(src if src is not None else path.read_text(encoding="utf-8"), str(path), "exec"), mod.__dict__)
    return mod


def _skipif_marks(marks) -> list:
    """(condition, reason) of each skip/skipif mark; condition True/False, or the raw value if it is not a bool."""
    out = []
    for m in (getattr(x, "mark", x) for x in marks):
        if m.name == "skipif":
            conds = list(m.args) or [m.kwargs.get("condition")]
            cond = any(conds) if all(isinstance(c, bool) for c in conds) else conds
            out.append((cond, str(m.kwargs.get("reason", ""))))
        elif m.name == "skip":
            out.append((True, str(m.kwargs.get("reason", m.args[0] if m.args else ""))))
    return out


def _guard_marks(rel: str, monkeypatch, probe_value=None, probe: bool = False) -> dict:
    """{test function: {None or (argname, value): [(condition, reason)]}} of the module's skip marks, built with
    AI4R_S6_GATE_RUN removed from the environment (probe False) or with the module's S6_GATE_ENV literal pointed at
    the probe variable S6_GUARD_PROBE_ENV, set to probe_value or removed (probe True); nothing runs."""
    src = (REPO / rel).read_text(encoding="utf-8")
    decl = f'S6_GATE_ENV = "{S6_GATE_ENV}"'
    assert src.count(decl) == 1, f"{rel}: {decl} must occur exactly once"
    monkeypatch.delenv(S6_GATE_ENV, raising=False)
    if probe:
        src = src.replace(decl, f'S6_GATE_ENV = "{S6_GUARD_PROBE_ENV}"')
        if probe_value is None:
            monkeypatch.delenv(S6_GUARD_PROBE_ENV, raising=False)
        else:
            monkeypatch.setenv(S6_GUARD_PROBE_ENV, probe_value)
    mod = _import_test_module(rel, monkeypatch, src)
    module_marks = getattr(mod, "pytestmark", [])
    module_marks = list(module_marks) if isinstance(module_marks, (list, tuple)) else [module_marks]
    out = {}
    for name, fn in vars(mod).items():
        if not (name.startswith("test_") and callable(fn)):
            continue
        marks = [getattr(m, "mark", m) for m in module_marks + list(getattr(fn, "pytestmark", []))]
        entry = {None: _skipif_marks(marks)}
        for m in marks:
            if m.name != "parametrize":
                continue
            names = m.args[0] if isinstance(m.args[0], str) else ",".join(m.args[0])
            for v in m.args[1]:
                param = hasattr(v, "values") and hasattr(v, "marks")         # a pytest.param
                vals = v.values if param else ((v,) if "," not in names else tuple(v))
                try:
                    key = (names, vals[0]) if len(vals) == 1 and hash(vals[0]) is not None else (names, repr(vals))
                except TypeError:                                           # an unhashable parameter value
                    key = (names, repr(vals))
                entry[key] = _skipif_marks(v.marks) if param else []
        out[name] = entry
    if probe:
        monkeypatch.delenv(S6_GUARD_PROBE_ENV, raising=False)
    return out


def _s6_marks(skipifs: list, gates=None) -> list:
    """The s6_gate marks among (condition, reason) pairs; of exactly these gates when they are named."""
    return [(c, r) for c, r in skipifs if r.startswith(S6_GATE_REASON) and
            (gates is None or r[len(S6_GATE_REASON):].startswith(", ".join(gates) + " ("))]


def test_gate_computing_repository_tests_run_only_on_request(monkeypatch):
    """Rule R5 / SO-7: a repository test, or a test entry, that computes a registered gate (its reference, run setting
    and bound, another reference and a bound that decide its outcome, or its reference at its bounds with the engine at
    another setting) is a gate execution, so it skips unless AI4R_S6_GATE_RUN=1 and a run with it set is logged;
    policy_v2's SO-7 names these tests. Checked on the source (the decorators, and the in-test guard of the legacy
    regression test: _in_test_guard_errors) and on the behaviour: each guarded module is imported without running a
    test, and every whole-guarded test, and every guarded parameter of a parametrized one, carries an s6_gate skip
    mark for exactly its gates whose condition is True with AI4R_S6_GATE_RUN unset and, with the module pointed at a
    probe variable, False when that is set and True when it is not; no other test of those modules carries one. The
    legacy regression test runs its tight comparison only on request as a whole (IES134-LEG-TIGHT) and the heat
    entries of IES134-LEG-DEFAULT in its default comparison only on request; its two other tests that compute parts
    of IES134-LEG-DEFAULT are guarded as a whole. The unguarded runs of these tests during the import (policy_v1 in
    force) are disclosed in one entry per gate and logged as policy_v1 executions, and rule R13 treats them by the
    gate's fate: kept in the history of a carried gate, left under v1's entry of a changed one."""
    if not LATER:
        pytest.skip("policy_v1 alone: the guards are registered by policy_v2")
    so7 = _item(LATEST, "SO-7")["requirement"]
    assert S6_GATE_ENV in so7
    index = s6.gate_index(LATEST)
    for rel, tests in GATE_COMPUTING_TESTS.items():
        src = (REPO / rel).read_text(encoding="utf-8")
        assert f'S6_GATE_ENV = "{S6_GATE_ENV}"' in src and f"os.environ.get(S6_GATE_ENV) != \"1\"" in src, rel
        expected = {}                                  # (test, None or (argname, value)) -> gates of its s6_gate mark
        for name, spec in tests.items():
            if isinstance(spec, dict):                # parametrized: parameters guarded as a whole, entries inside
                errors = _in_test_guard_errors(src, name, spec)
                assert errors == [], (rel, name, errors)
                for arg, vals in spec.get("params", {}).items():
                    for val, gates in vals.items():
                        expected[(name, (arg, val))] = gates
                        assert f"the {val} comparison of {name} as a whole ({', '.join(gates)}" in so7, (rel, name)
                assert f"of its {' and '.join(spec['kinds'])} comparison ({', '.join(spec['gates'])}'s own" in so7, \
                    (rel, name)
                assert all(e in so7 for e in spec["entries"]), (rel, name)
            else:
                expected[(name, None)] = spec
                m = re.search(r"^@s6_gate\(([^)]*)\)[^\n]*\n(?:@[^\n]*\n)*def " + re.escape(name) + r"\(", src, re.M)
                assert m, f"{rel}::{name} computes {spec} but is not guarded by @s6_gate"
                assert tuple(re.findall(r'"([A-Z0-9-]+)"', m.group(1))) == spec, (rel, name)
            gates = _spec_gates(spec)
            assert all(g in index and g in so7 for g in gates), (rel, name)
            assert name in so7 or rel.endswith("test_iescore_friction.py"), (rel, name)
        # behaviour: the skip marks as pytest sees them, with the variable unset and through the probe variable
        unset = _guard_marks(rel, monkeypatch)
        on = _guard_marks(rel, monkeypatch, "1", probe=True)
        off = _guard_marks(rel, monkeypatch, None, probe=True)
        for (name, key), gates in expected.items():
            assert name in unset and key in unset[name], f"{rel}::{name} {key or ''} not found"
        for name, entry in unset.items():
            for key, marks in entry.items():
                gates = expected.get((name, key))
                if gates is None:
                    assert not _s6_marks(marks), (
                        f"{rel}::{name} {key or ''} carries an s6_gate mark that GATE_COMPUTING_TESTS and SO-7 do not "
                        "list")
                    continue
                for state, table, want in (("AI4R_S6_GATE_RUN unset", unset, True), ("probe set", on, False),
                                           ("probe unset", off, True)):
                    mine = _s6_marks(table[name][key], gates)
                    assert mine and all(c is want for c, _ in mine), (
                        f"{rel}::{name} {key or ''} computes {gates}: with {state} its s6_gate skip condition must be "
                        f"{want} (found {[c for c, _ in mine] or 'no s6_gate mark for exactly these gates'})")
    assert "IES134-LEG-DEFAULT" in so7 and "IES134-LEG-TIGHT" in so7 and "test_iescore_legacy_reference.py" in so7
    leg_gate = _gate(LATEST, "IES134-LEG-DEFAULT")
    assert set(leg_gate["quantities"]) == {"heat_m_t_h", "heat_Ts_K", "heat_Tr_K", "heat_slack_nodal_MW"}
    # the partial gate runs made before the guards existed: disclosed in one entry per gate, logged under policy_v1,
    # and treated by rule R13 according to the gate's fate in policy_v2
    seen = LATEST["scouting_disclosure"]["seen_before_registration"]
    v2 = _v2()                                       # the version that guarded them and disclosed their runs
    assert v2["scouting_disclosure"]["seen_before_registration"] == seen[:len(
        v2["scouting_disclosure"]["seen_before_registration"])], "a later version carries version 2's disclosure"
    changed = {c["gate_id"]: c["reason"] for c in v2["supersedes"]["changed_gates"]}
    for gid, run in UNGUARDED_GATE_RUNS_BEFORE_V2.items():
        guarded = {n for t in GATE_COMPUTING_TESTS.values() for n, spec in t.items() if gid in _spec_gates(spec)}
        assert set(run["tests"]) <= guarded, gid
        hit = [s for s in seen if gid in s and all(n in s for n in run["tests"])]
        assert len(hit) == 1, (gid, len(hit))
        assert all(r in hit[0] for r in run["reports"]) and all(f in hit[0] for f in run["fragments"]), gid
        assert run["history"] in hit[0] and "policy_v1" in hit[0] and "SO-7" in hit[0], gid
        assert gid in so7 and "policy_v1" in so7, gid
        assert not [s for s in seen if s is not hit[0] and gid in s and any(n in s for n in run["tests"])], \
            f"{gid}: its unguarded runs are disclosed in more than one entry"
        carried = s6.gate_registration(V1, gid) == s6.gate_registration(v2, gid)
        assert carried == (gid not in changed), gid
        if carried:                                    # rule R13: an unchanged gate keeps them in its history
            assert "carried unchanged" in run["history"], gid
        else:                                          # a changed gate starts a new record; they stay under v1's entry
            assert "version 2 changes" in run["history"], gid
            assert "stay logged under policy_v1" in changed[gid] and "do not count toward this new record" in \
                changed[gid], gid


def test_mp9_pandapower_test_runs_at_the_gate_settings(monkeypatch):
    """SO-7 names test_pandapower_cross_check_case9 as the MP9-A-PANDAPOWER run, so a logged run (the only run: it is
    guarded as a whole) uses the gate's registered settings: the engine at iescore_electric_tight
    (ElectricOptions(tol=1e-12)) and pandapower runpp with tolerance_mva 1e-12, and asserts the gate's bounds."""
    if not LATER:
        pytest.skip("policy_v1 alone")
    g = _gate(LATEST, "MP9-A-PANDAPOWER")
    rs = LATEST["run_settings"]
    assert g["run_settings"] == ["iescore_electric_tight", "pandapower"]
    assert "ElectricOptions(tol=1e-12)" in rs["iescore_electric_tight"]["what"]
    assert "tolerance_mva = 1e-12 MVA" in rs["pandapower"]["what"]
    so7 = _item(LATEST, "SO-7")["requirement"]
    assert "ElectricOptions(tol=1e-12)" in so7 and "tolerance_mva 1e-12" in so7
    rel = "iescore/tests/test_iescore_electric.py"
    monkeypatch.delenv(S6_GATE_ENV, raising=False)
    mod = _import_test_module(rel, monkeypatch)
    assert mod.MP9_ENGINE == mod.ElectricOptions(tol=1e-12) and mod.MP9_PANDAPOWER_TOLERANCE_MVA == 1e-12
    src = (REPO / rel).read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name ==
              "test_pandapower_cross_check_case9")
    body = ast.get_source_segment(src, fn)
    assert "opts=SolveOptions(electric=MP9_ENGINE)" in body and "tolerance_mva=MP9_PANDAPOWER_TOLERANCE_MVA" in body
    keys = {"max_dVm_pu": "el_Vm_pu", "max_dVa_deg": "el_Va_deg", "d_slack_P_MW": "el_slack_P_MW",
            "max_d_PVgen_Q_Mvar": "el_PV_Q_Mvar"}
    bounds = {q: float(v) for q, v in re.findall(r'out\["(' + "|".join(keys) + r')"\]\)? <= ([0-9.e-]+)', body)}
    assert bounds == {q: g["tolerances"][t]["abs"] for q, t in keys.items()}, bounds


def _without_build_record(raw: bytes) -> dict:
    """The parsed case file with its build record (BUILD_RECORD_FIELDS) set to None: equal for two builds of the same
    data by another converter version, CPython, command line or date; the sources and the readers' hashes stay."""
    doc = json.loads(raw.decode("utf-8"))
    for *path, key in BUILD_RECORD_FIELDS:
        node = doc
        for k in path:
            node = node[k]
        node[key] = None
    return doc


def test_build_record_mask_keeps_the_data():
    """The mask removes exactly the build record: a converter-only rebuild (other converter sha256, CPython, command,
    date) gives the same canonical sha256; a change of the data, of a source's sha256 or of a reader's sha256 does
    not. R11 names the masked fields."""
    r11 = next(r["rule"] for r in LATEST["rules"] if r["id"].startswith("R11"))
    if LATER:
        assert all(".".join(f) in r11 for f in BUILD_RECORD_FIELDS), "R11 must name every masked build-record field"
    doc = {"provenance": {"converter": {"path": "c.py", "sha256": "a" * 64, "command": "python3 -I c.py all",
                                        "readers": [{"path": "r.py", "sha256": "b" * 64}], "python": "CPython 3.9.12"},
                          "built_date": "2026-10-26", "sources": [{"path": "s", "sha256": "c" * 64}]},
           "network": {"heat": {"pipes": [{"id": 1, "L_m": 100.0}]}}}

    def canon(mutate=None):
        d = copy.deepcopy(doc)
        if mutate:
            mutate(d)
        return _canonical_case_sha256(json.dumps(d, indent=1).encode("utf-8"))
    base = canon()
    conv = lambda d: d["provenance"]["converter"]                                    # noqa: E731
    for rebuild in (lambda d: conv(d).update(sha256="d" * 64), lambda d: conv(d).update(python="CPython 3.12.13"),
                    lambda d: conv(d).update(command="python3 -I c.py synthetic --built-date 2026-10-27"),
                    lambda d: d["provenance"].update(built_date="2026-10-27")):
        assert canon(rebuild) == base
    for change in (lambda d: d["network"]["heat"]["pipes"][0].update(L_m=200.0),
                   lambda d: d["provenance"]["sources"][0].update(sha256="e" * 64),
                   lambda d: conv(d)["readers"][0].update(sha256="f" * 64)):
        assert canon(change) != base


def test_carried_case_files_keep_their_data():
    """Rules R11 and R13 for a later version: it may rebuild the case files of the cases it carries (the converter
    changed), but their data stay the registered ones. Every case file that exists at registered_against.repo_commit
    belongs to a case of the version, and when none of that case's gates is in supersedes.changed_gates, the file
    equals its repo_commit blob once the build record (BUILD_RECORD_FIELDS) is masked. The version's state is its
    dedicated registration commit once committed, the working tree before (git, read-only)."""
    if _git("rev-parse", "HEAD") is None:
        pytest.skip("not a git checkout of this repository (snapshot or public tree)")
    checked = 0
    for p in POLICY_FILES[1:]:
        pol = yaml.safe_load(p.read_text(encoding="utf-8"))
        head = str(pol["registered_against"]["repo_commit"])
        if _git("rev-parse", "--verify", "--quiet", f"{head}^{{commit}}") is None:
            pytest.skip(f"{p.name}: registered_against.repo_commit {head} is not in this clone (shallow clone)")
        rel = p.relative_to(REPO).as_posix()
        log = _git("log", "--format=%H", "--", rel)
        commits = log.stdout.decode().split() if log is not None else []
        state = commits[-1] if commits else None       # the registration commit, or the working tree before it
        listed = _git("ls-tree", "-r", "--name-only", head, "--", *CASE_DIRS)
        assert listed is not None
        old_files = [f for f in listed.stdout.decode().splitlines() if f.endswith(".json")]
        changed = {c["gate_id"] for c in pol["supersedes"]["changed_gates"]}
        by_file = {c["file"]: c for c in pol["cases"] if c.get("file")}
        for f in old_files:
            case = by_file.get(f)
            assert case is not None, f"{f} (a case file at {head}) belongs to no case of {p.name}"
            if any(g["gate_id"] in changed for g in case["gates"]):
                continue                               # a declared change of that case's registration
            old = _git("show", f"{head}:{f}")
            assert old is not None
            if state is None:
                if not (REPO / f).is_file():
                    assert _removed_for_release(f), f
                    continue
                new = (REPO / f).read_bytes()
            else:
                shown = _git("show", f"{state}:{f}")
                assert shown is not None, f"{f} missing in the registration commit {state[:12]} of {p.name}"
                new = shown.stdout
            assert _without_build_record(new) == _without_build_record(old.stdout), (
                f"{f}: the data of a carried case changed between {head} and {p.name} (only the build record "
                f"{['.'.join(x) for x in BUILD_RECORD_FIELDS]} may differ; a data change is a changed registration, "
                "rule R13)")
            checked += 1
    if len(POLICY_FILES) > 1:
        assert checked > 0


def _canonical_case_sha256(raw: bytes) -> str:
    return hashlib.sha256(json.dumps(_without_build_record(raw), sort_keys=True).encode("utf-8")).hexdigest()


def _first_commit(rel: str):
    """The oldest commit touching rel (a policy file's registration commit), or None when it is not committed."""
    log = _git("log", "--format=%H", "--", rel)
    commits = log.stdout.decode().split() if log is not None else []
    return commits[-1] if commits else None


def test_registered_case_files_keep_their_content():
    """Rules R2, R11 and R13: an imported case's file and numbers are part of its registration, so they are pinned
    after the registration commit as well. Every version after policy_v1 lists the canonical sha256 of each case file
    of its in_repo cases in REGISTERED_CASE_FILES (the build record, BUILD_RECORD_FIELDS, masked: a rebuild that
    leaves the data unchanged keeps it, under another converter version, CPython, command line or date). The pin
    holds on the working tree and, where git and the history are available, on every commit from the
    version's registration commit on (git log --full-history -- <file>). A change is accepted only from the
    registration of a later version whose supersedes.changed_gates lists a gate of that case (in the working tree:
    once that version's file exists). A file removed in a public-release tree is skipped."""
    versions = [(p, yaml.safe_load(p.read_text(encoding="utf-8"))) for p in POLICY_FILES]
    assert sorted(REGISTERED_CASE_FILES) == sorted(p.name for p in POLICY_FILES[1:]), (
        "every policy version after policy_v1 pins the content of its case files in REGISTERED_CASE_FILES")
    use_git = _git("rev-parse", "HEAD") is not None
    checked = present = 0
    for k, (p, pol) in enumerate(versions):
        pins = REGISTERED_CASE_FILES.get(p.name)
        if pins is None:
            continue
        files = {c["file"]: c["case_id"] for c in pol["cases"] if c["data_status"] == "in_repo" and c.get("file")}
        assert sorted(pins) == sorted(files), f"{p.name}: REGISTERED_CASE_FILES must list exactly its in_repo case files"
        later = []                                     # (registration commit or None, changed gate ids)
        for q, qpol in versions[k + 1:]:
            changed = {c["gate_id"] for c in (qpol.get("supersedes") or {}).get("changed_gates") or []}
            later.append((_first_commit(q.relative_to(REPO).as_posix()) if use_git else None, changed))
        reg = _first_commit(p.relative_to(REPO).as_posix()) if use_git else None
        for f, digest in pins.items():
            case_gates = {g["gate_id"] for _, v in versions for c in v["cases"] if c["case_id"] == files[f]
                          for g in c["gates"]}
            changers = [r for r, changed in later if case_gates & changed]
            path = REPO / f
            if path.is_file():
                present += 1
                if not changers:
                    assert _canonical_case_sha256(path.read_bytes()) == digest, (
                        f"{f}: its content changed after {p.name} registered it (canonical sha256 "
                        f"{_canonical_case_sha256(path.read_bytes())}, registered {digest}); a data change of an "
                        "in_repo case is a new registration (rules R2, R13: policy_v<N+1> listing the case's gates "
                        "in supersedes.changed_gates)")
                    checked += 1
            elif not changers:
                assert _removed_for_release(f), (
                    f"{f} missing (allowed only in a public-release tree for a removable RELEASE_LICENSING.yaml item)")
            if reg is None:
                continue                               # not committed yet: the working tree is the version's state
            log = _git("log", "--format=%H", "--full-history", f"{reg}..HEAD", "--", f)
            for c in [reg] + (log.stdout.decode().split() if log is not None else []):
                if any(r is not None and _git("merge-base", "--is-ancestor", r, c) is not None for r in changers):
                    continue                           # from the registration of a later version that changes it
                shown = _git("show", f"{c}:{f}")
                if shown is None:
                    assert _removed_for_release(f), f"{f} is missing at commit {c[:12]} after {p.name} registered it"
                    continue
                assert _canonical_case_sha256(shown.stdout) == digest, (
                    f"{f}: commit {c[:12]} changes the content {p.name} registered (canonical sha256 "
                    f"{_canonical_case_sha256(shown.stdout)}, registered {digest}); rules R2 and R13")
                checked += 1
    if present:
        assert checked > 0


def test_scouting_disclosure_is_declared():
    disc = LATEST["scouting_disclosure"]
    assert "seen" in disc["statement"].lower() or "read before registration" in disc["statement"]
    informed = {g["gate_id"] for c in LATEST["cases"] for g in c["gates"] if g["informed_by_scouting"]}
    assert informed and informed == set(disc["informed_gates"])
    assert {"BARRY-C-SLACK", "BARRY-C-LOSS", "BARRY-C-TREE"} <= informed
    assert any(r["id"].startswith("R2") and "new registration" in r["rule"] for r in LATEST["rules"])


# ----------------------------------------------------------------------------- coverage of the case files
def test_policy_covers_every_case_file():
    by_file = {}
    for case in LATEST["cases"]:
        if case["file"]:
            assert case["file"] not in by_file, f"{case['file']} listed twice"
            by_file[case["file"]] = case
    for f in _case_files():
        rel = f.relative_to(REPO).as_posix()
        assert rel in by_file, f"{rel} has no case entry in {POLICY_FILES[-1].name}"
        assert by_file[rel]["data_status"] == "in_repo", rel
    for rel, case in by_file.items():
        if (REPO / rel).is_file():
            continue
        assert _removed_for_release(rel), (
            f"{case['case_id']}: {rel} missing (allowed only in a public-release tree for a removable "
            "RELEASE_LICENSING.yaml item)")


def test_case_files_agree_with_the_policy():
    files = _case_files()
    if not files:
        pytest.skip("no benchmark-case files here (cases/benchmarks/ and cases/reference/honglin_d1/ removed for a "
                    "public release)")
    by_file = {c["file"]: c for c in LATEST["cases"] if c["file"]}
    for f in files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        rel = f.relative_to(REPO).as_posix()
        assert s6.check_case_file(doc, by_file[rel], LATEST) == [], rel


def _barry():
    p = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
    if not p.is_file():
        pytest.skip("cases/benchmarks/ not present (removed for a public release)")
    return json.loads(p.read_text(encoding="utf-8")), _case(LATEST, "barry_liu2016/paper")


def test_case_file_check_catches_disagreements():
    files = _case_files()
    if not files:
        pytest.skip("no benchmark-case files here (removed for a public release)")
    by_file = {c["file"]: c for c in LATEST["cases"] if c["file"]}
    f = files[0]
    doc = json.loads(f.read_text(encoding="utf-8"))
    case = by_file[f.relative_to(REPO).as_posix()]
    bad = copy.deepcopy(doc)
    bad["states"][0]["expected"][0]["report_only"] = not bad["states"][0]["expected"][0]["report_only"]
    assert s6.check_case_file(bad, case, LATEST)
    bad = copy.deepcopy(doc)
    carrier = "heat" if "heat" in bad["model"] else next(iter(bad["model"]))
    if "Ta_C" in bad["model"].get(carrier, {}):
        bad["model"][carrier]["Ta_C"] += 1.0
        assert any("Ta_C" in e for e in s6.check_case_file(bad, case, LATEST))


def test_case_file_check_ties_half_units_loops_and_elements():
    """(e) the Tier C half unit follows the answer set's printed precision; (b) independent loops are counted on
    the file's network; R10 elements follow the file's loops."""
    doc, case = _barry()

    def errs(mutate_policy=None, mutate_doc=None):
        pol, d = copy.deepcopy(LATEST), copy.deepcopy(doc)
        if mutate_policy:
            mutate_policy(pol)
        if mutate_doc:
            mutate_doc(d)
        return s6.check_case_file(d, _case(pol, "barry_liu2016/paper"), pol)
    assert errs() == []

    def inflate_half_unit(p):                    # abs = rule: the tolerance arithmetic alone cannot see it
        t = _gate(p, "BARRY-C-SLACK")["tolerances"]["heat_slack_nodal_MW"]
        t["half_unit_last_digit"], t["abs"] = 0.5, 0.5
    assert any("BARRY-C-SLACK" in e and "half unit" in e for e in s6.check_policy(_mutated(inflate_half_unit)))
    assert any("BARRY-C-SLACK" in e and "half_unit" in e for e in errs(inflate_half_unit))

    def inflate_with_note(p):                    # an excuse in the policy does not survive the file's precision
        inflate_half_unit(p)
        _gate(p, "BARRY-C-SLACK")["tolerances"]["heat_slack_nodal_MW"]["note"] = "seeded"
    assert s6.check_policy(_mutated(inflate_with_note)) == []
    assert any("BARRY-C-SLACK" in e and "half_unit" in e for e in errs(inflate_with_note))

    def loss_half_unit(p):
        _gate(p, "BARRY-C-LOSS")["tolerances"]["heat_total_loss_MW"]["half_unit_last_digit"] = 5.0e-5
    assert any("BARRY-C-LOSS" in e for e in errs(loss_half_unit))

    def wrong_loops(p):
        _case(p, "barry_liu2016/paper")["independent_loops"] = 2
    assert any("independent_loops" in e for e in errs(wrong_loops))

    def tree_on_loop_pipe(d):
        st = next(s for s in d["states"] if s["state_id"] == "sincal_heat_only")
        tree = next(a for a in st["expected"] if a["gate_ids"] == ["BARRY-C-TREE"])
        tree["pipe_flows"].append({"pipe": d["network"]["heat"]["loops"][0]["pipes"][0], "m_kg_s": 1.0})
    assert any("BARRY-C-TREE" in e and "loop pipes" in e for e in errs(mutate_doc=tree_on_loop_pipe))

    def no_precision(d):
        st = next(s for s in d["states"] if s["state_id"] == "sincal_heat_only")
        next(a for a in st["expected"] if a["gate_ids"] == ["BARRY-C-SLACK"]).pop("printed_decimals")
    assert any("BARRY-C-SLACK" in e and "precision" in e for e in errs(mutate_doc=no_precision))


def _mutated(mutate):
    pol = copy.deepcopy(LATEST)
    mutate(pol)
    return pol


def test_cyclomatic_counts_independent_loops():
    tri = [{"id": i} for i in (1, 2, 3)]
    assert s6.cyclomatic(tri, [{"from": 1, "to": 2}, {"from": 2, "to": 3}]) == 0
    assert s6.cyclomatic(tri, [{"from": 1, "to": 2}, {"from": 2, "to": 3}, {"from": 3, "to": 1}]) == 1
    grid = [{"id": (r, c)} for r in range(4) for c in range(4)]
    edges = [{"from": (r, c), "to": (r, c + 1)} for r in range(4) for c in range(3)] + \
            [{"from": (r, c), "to": (r + 1, c)} for r in range(3) for c in range(4)]
    assert s6.cyclomatic(grid, edges) == 9
    two = [{"id": i} for i in range(4)]
    assert s6.cyclomatic(two, [{"from": 0, "to": 1}, {"from": 2, "to": 3}]) == 0


def test_tolerance_helpers():
    assert s6.within({"abs": 1.0e-9, "rel_floor": 1.0}, 500.0 + 4.0e-7, 500.0)
    assert not s6.within({"abs": 1.0e-9}, 500.0 + 4.0e-7, 500.0)
    assert not s6.within({"abs": 1.0e-9}, math.nan, 1.0)
    assert not s6.within({"abs": 1.0e-9, "rel_floor": 1.0}, 1.0, math.inf)     # bound inf: would pass unchecked
    assert not s6.within({"abs": 1.0e-9}, math.inf, math.inf)
    assert not s6.within({"rel": 1.0e-9}, -math.inf, 1.0)
    assert s6.within({"exact": True}, [3, 5, 8], [3, 5, 8])
    with pytest.raises(ValueError):
        s6.within({"min_abs": 1.0e-3}, 2.0, 1.0)            # a negative control is never applied per element
    assert s6.tier_c_rule({"abs": 1.0e-3, "half_unit_last_digit": 5.0e-5, "authors_eps": 1.0e-3}) == 1.0e-3


def test_gate_passes_decides_a_negative_control_on_the_maximum():
    """A D1-like vector (invented numbers): 58 pipes, the 46 tree pipes fixed by mass balance differ by far less than
    1e-3 kg/s under the wrong law, only the 12 loop pipes by more. The negative control passes on the maximum; an
    element-wise reading would fail it for a correct wrong-law engine."""
    ref = [10.0 + 0.5 * k for k in range(58)]
    wrong_law = [r + (2.0e-7 if k < 46 else 0.02 + 1.0e-3 * (k - 46)) for k, r in enumerate(ref)]
    correct = [r + 3.0e-12 for r in ref]
    neg = {"heat_m_kg_s": {"min_abs": 1.0e-3}}
    pos = {"heat_m_kg_s": {"abs": 1.0e-9}}
    assert s6.gate_passes(neg, {"heat_m_kg_s": wrong_law}, {"heat_m_kg_s": ref})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": correct}, {"heat_m_kg_s": ref})
    assert not all(abs(a - b) >= 1.0e-3 for a, b in zip(wrong_law, ref))       # the trap gate_passes avoids
    assert s6.gate_passes(pos, {"heat_m_kg_s": correct}, {"heat_m_kg_s": ref})
    assert not s6.gate_passes(pos, {"heat_m_kg_s": wrong_law}, {"heat_m_kg_s": ref})
    # every quantity must pass; NaN fails; exact sets; mismatched input raises
    two = {"heat_m_kg_s": {"abs": 1.0e-9}, "heat_Ts_K": {"abs": 1.0e-9}}
    assert not s6.gate_passes(two, {"heat_m_kg_s": correct, "heat_Ts_K": [80.0 + 1e-8]},
                              {"heat_m_kg_s": ref, "heat_Ts_K": [80.0]})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": wrong_law[:-1] + [math.nan]}, {"heat_m_kg_s": ref})
    assert s6.gate_passes({"heat_reversed_pipe_set": {"exact": True}}, {"heat_reversed_pipe_set": {3, 5}},
                          {"heat_reversed_pipe_set": {5, 3}})
    with pytest.raises(ValueError):
        s6.gate_passes(pos, {"heat_m_kg_s": correct[:-1]}, {"heat_m_kg_s": ref})
    with pytest.raises(ValueError):
        s6.gate_passes(pos, {"heat_Ts_K": correct}, {"heat_m_kg_s": ref})
    # D1-NEG of the registered policy, read through the same function
    assert s6.gate_passes(_gate(LATEST, "D1-NEG")["tolerances"], {"heat_m_kg_s": wrong_law}, {"heat_m_kg_s": ref})
    # a diverged or overflowed run never passes, not even a negative control (the recheck's probes)
    assert not s6.gate_passes(neg, {"heat_m_kg_s": [10.0, math.inf, 30.0]}, {"heat_m_kg_s": [10.0, 20.0, 30.0]})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": [math.inf] * 3}, {"heat_m_kg_s": [10.0, 20.0, 30.0]})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": [10.0, 20.0, 31.0]}, {"heat_m_kg_s": [10.0, math.inf, 30.0]})
    assert not s6.gate_passes(pos, {"heat_m_kg_s": [1.0, 2.0]}, {"heat_m_kg_s": [1.0, -math.inf]})
    assert not s6.gate_passes({"heat_m_kg_s": {"abs": 1.0e-9, "rel_floor": 1.0}}, {"heat_m_kg_s": [1.0, 2.0]},
                              {"heat_m_kg_s": [1.0, math.inf]})
    with pytest.raises(ValueError):
        s6.gate_passes(pos, {"heat_m_kg_s": ["1.0x"]}, {"heat_m_kg_s": [1.0]})


def test_gate_passes_converts_numpy_elements():
    """Every element is converted with float(): a NaN or an infinity in numpy scalars or arrays (np.float32 is not
    a Python float) fails the gate instead of being skipped by max()."""
    np = pytest.importorskip("numpy")
    neg = {"heat_m_kg_s": {"min_abs": 1.0e-3}}
    pos = {"heat_m_kg_s": {"abs": 1.0e-9}}
    f32 = [np.float32(10.0), np.float32("nan"), np.float32(30.5)]
    assert not s6.gate_passes(neg, {"heat_m_kg_s": f32}, {"heat_m_kg_s": [10.0, 20.0, 30.0]})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": np.asarray([10.0, np.nan, 30.5], dtype=np.float32)},
                              {"heat_m_kg_s": [10.0, 20.0, 30.0]})
    assert not s6.gate_passes(neg, {"heat_m_kg_s": [10.0, 20.0, 30.5]},
                              {"heat_m_kg_s": [np.float32(10.0), np.float32("inf"), np.float32(30.0)]})
    assert s6.gate_passes(neg, {"heat_m_kg_s": [np.float32(10.0), np.float32(20.0), np.float32(30.5)]},
                          {"heat_m_kg_s": np.asarray([10.0, 20.0, 30.0])})
    assert not s6.gate_passes(pos, {"heat_m_kg_s": np.float64("nan")}, {"heat_m_kg_s": 1.0})


def test_no_private_d1_number_in_apache_files():
    """The private D1 data (cases/reference/honglin_d1/, decision remove) leaves no number in the Apache files of
    S6: the policy, its schemas and helper, the converter and these tests. The distinctive values are read from the
    private file itself; the check skips where it is absent."""
    p = REPO / "cases" / "reference" / "honglin_d1" / "honglin_d1_heat.json"
    if not p.is_file():
        pytest.skip("cases/reference/honglin_d1/ not present (private Honglin data, removed for a public release)")
    d = json.loads(p.read_text(encoding="utf-8"))
    mh, exp = d["model"]["heat"], d["states"][0]["expected"]
    needles = {f"{f['m_kg_s']:.4f}" for f in exp[0]["pipe_flows"] if abs(f["m_kg_s"]) >= 10.0}
    needles |= {f"{exp[0]['heat_sources'][0]['injection_MW']:.2f}", f"{mh['rho_kg_m3']:g}",
                f"{exp[1]['heat_totals']['total_source_MW']:.2f}"}
    texts = [f for f in (REPO / "cases" / "s6").rglob("*") if f.is_file() and f.suffix in (".py", ".yaml", ".json",
                                                                                           ".txt")]
    texts += sorted((REPO / "cases" / "tests").glob("test_s6_*.py"))
    hits = []
    for f in texts:
        body = f.read_text(encoding="utf-8", errors="replace")
        hits += [f"{f.relative_to(REPO).as_posix()}: {n}" for n in sorted(needles) if n in body]
    assert hits == [], "private D1 numbers in Apache files: " + "; ".join(hits)
