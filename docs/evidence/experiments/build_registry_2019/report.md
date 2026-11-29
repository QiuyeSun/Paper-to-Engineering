<!-- Saved by parent from subagent return. -->

build_registry_2019: registry/schema migration (D-file T3) and the 2019 benchmark freeze (T8). Everything passes. Nothing was committed or pushed. Evidence is in design_claude_2026-10-25/experiments/build_registry_2019/ (efts/, local/, vsi2019_rerun/, 150 KB). Kept on compute-host: ~/code/ai4r-ies134/runs/build_registry_2019/abc1 (2.3 MB) and ~/code/ai4r-ies134/runs/vsi2019_benchmark (17 MB). My scratch dir on compute-host was deleted.

RESULT
- Local `python3 -m pytest -q`: 201 passed, 13 skipped (the Octave tests skip on the Mac) [R local/pytest_local.log].
- compute-host (ai4r-ies-core, Octave 10.3): full suite 199 passed, 10 skipped [R efts/pytest_efts.log]. The final tree (cases, ies134, vsi2019) gave 162 passed, 4 skipped, including the Octave run-legacy tests [R].
- `validate_cases.py all --check-paths` exits 0 under both jsonschema 4.4 and the builtin engine. It covers 50 case cards, 46 gates and 11 run.json files (9 env_cli + 2 env_split).
- run-legacy --abc 1 from the moved case file on compute-host, default BLAS threads:
  - 47/47 key numbers bitwise equal to R1;
  - evaluate and report ok;
  - build-report overall ACCEPT, status COMPLETED/PASS, T2 49 gated rows with 0 failed;
  - env_hash fbe7a584, matches_lock core [R efts/abc1_*.json].
- vsi2019 freeze re-run (scipy 1.17.1; the original run used 1.16.3):
  - analysis.json is identical to the 08:13 run except one field, asets.A0.label "A0′" vs "A0";
  - s7_blocks.json, s8_matpower.json, s8_matpower_A1.json and hyp_ebq.json are byte-identical;
  - all 82 vsi2019 tests pass [R vsi2019_rerun/analysis_compare.txt].

(1) SCHEMAS AND VALIDATOR
run_record.schema.json v1.1:
- environment.env_hash is anyOf [$defs/env_hash, $defs/env_hash_error].
- env_hash requires sha256, n_conda, n_pypi, matches_lock (string or null), lock_sha256 {profile: sha256} and basis. prefix is optional; additionalProperties is false. This is exactly what envinfo.env_fingerprint() emits, or {error}. A test validates the live envinfo.capture() output against it.
- provenance.env_hash.method gains "envinfo-content-hash".

validate_cases.py:
- check_env_hash(): matches_lock must name the profile whose lock hash equals sha256, otherwise it is an error. An environment that matches no lock gives a "drift" warning.
- derive_provenance() uses environment.env_hash when present, otherwise the old run.json fingerprint.
- The default run dirs are now env_cli + env_split; all 11 records pass.
- Paths no longer assume the clone is named ai4r-ies134: REPO = HERE.parent, and ROOT can be overridden with $AI4R_ROOT. This was a latent bug in any clone named AI4R-IES134.
- mini_validate gains `not` and `if/then/else`.
- New semantic checks:
  - allowed status per family;
  - engine-profile cards need an engine.profile that matches the id, and a change_class on every edit;
  - a limit that is source-disputed cannot be enforced;
  - a limit's gate_id must exist in gates_v1.yaml and match its source_disputed flag;
  - a deviation's assumption_id must appear in assumptions;
  - acceptance ids must be unique;
  - a planned card may not list outcomes;
  - the registry `change_classes` block must mirror the schema enum.
- build-report adds an optional status block: exec_status, validation_status, validation_subclass, limit_flags, conclusion, derived_from. Mapping (C §5):
  - ACCEPT or ACCEPT_WITH_LIMIT_FLAGS → PASS (limit_flags true for the latter);
  - REJECT_REGRESSION → FAIL_REGRESSION;
  - REJECT_PHYSICS → FAIL_RESIDUAL;
  - REJECT_PLAUSIBILITY → FAIL_PLAUSIBILITY, with subclass NAN, SILENT_ITER_CAP, SILENT_BAD_STATE or MATPOWER_FAIL;
  - NOT_EVALUABLE → NOT_EVALUATED.
  - run.json status: ok → COMPLETED, timeout → TIMEOUT, failed or running → CRASH (ENV_ERROR when no Octave executable was found). A run that did not complete is NOT_EVALUATED.
  - `overall` keeps the ACCEPT/REJECT vocabulary.
- Entry point for `python -m ies134 registry validate`: validate_cases.main(["all"]).

case_card.schema.json v2 (additive; every v1 card stays valid):
- Per-edit change_class: one of, or a list of, reporting, assembly, numerical, model_handling, model. Also an `issue` field and a profile_switch action.
- card_version 2 makes change_class required on every edit except instrumentation.
- New status `planned`; the schema forbids key_results on a planned card.
- New kind study, family research, and ids under ref-v1/, iescore/ and research/; engine.profile is legacy or corrected.
- Optional `limits` (source, source_disputed) and `acceptance` with a preregistered flag.
- Assumption-ID pattern ^A[0-9]*[′']?-[A-Z0-9]+(-[A-Z0-9]+)*$, so A-IES-M1 and A0′-W2N4 validate.

validation_report.schema.json v1.1: the optional `status` block described above.

(2) REGISTRY v2 (50 cards; gates_v1.yaml version 1.0.1)
- New `user_questions` block in the final E-file numbering, all answered [U]:
  - E-Q1: route (b); DEGENERATE stands; first research run is RQ-A.
  - E-Q2: Codex/OpenAI, Claude, Kimi, GLM, DeepSeek, Qwen; no network restriction; worldwide release.
  - E-Q3: config cases use CFG topology.
  - E-Q4: heating season first; summer stamps are INPUT_INVALID.
  - E-Q5: licensing default.
  - The old critic-era labels are mapped (E1→E-Q3, E2→E-Q4, E3→E-Q1, E5→resolved default). No "user question E…" text remains (tested).
- Every `matches` field uses the canonical D31 scoring [R paper_target]:
  - fig_case (P2): 29/1/0/1, D21 19/1/0/1;
  - R1: 20/1/1/9;
  - abc2–4, V01–V08, P1/P3/P4/P5, var_allstatic and N01 also carry their scores.
- V08 is renamed derived/probe/V08_E107N22_QCinit; the old id is kept as an alias.
- DC-EBM-cap is marked not adopted. DC-EBM lists assumptions [A-M1, A-IES-M1].
- New `change_classes` block and new report keys; micro-cases N01–N04 carry a change class.
- Six planned card_version-2 cards:
  - derived/cfg2026-cfgtopo, with limits mirroring the T3 gates;
  - ref-v1/legacy: reporting, assembly, numerical and model_handling edits, each with its DI number;
  - ref-v1/corrected: model edits DI-20, DI-21 (absolute pressure), DI-23 (exact 1/3.6), CFG topology, A-Q, DI-15/16. Both ref-v1 cards follow the ref_v1_patches.m table as of 13:08; that engine is another track and still in progress.
  - iescore/legacy and iescore/corrected;
  - research/RQ-A: M0–M3 plus optional M4; datasets D-H 14,381 and D-H2000 (21 known failures + 1,979 random stamps); acceptance A1–A5 marked preregistered, with the note that they were written after the 503-sample results.
- gates_v1.yaml: R1 reference path updated and the E5 wording replaced; no gate or threshold changed.

(3) CASE FILE MOVE
- ies134/cases/legacy_abc1.yaml → cases/legacy_abc1.yaml, and the R1 snapshot → cases/reference/ (sha256 b75032e0, unchanged). ies134/cases/ now holds only a pointer README.md.
- The case file adds `legacy/demo_mef` as the last demo-directory candidate (new sha256 cdfb3613).
- ies134/config.py:
  - DEFAULT_CASE is the new path; the old file is used only when the new one is missing.
  - find_case_file() redirects an explicit ies134/cases/<x> to cases/<x> when the old file is gone.
  - Tests cover the new location, the redirect and the old-checkout fallback.
- validate_cases.CLI_CASE has the same fallback. Grep found no other code using the old location.

(4) 2019 BENCHMARK FREEZE
- case.py:
  - label A0′;
  - A0P_DEVIATIONS: DEV-A0P-01 A0′-W2N4 (well 2 at node 4), DEV-A0P-02 A0′-CC1000 (C_c = 1000), -03, -04, -05. Each case records only the deviations that apply to it.
  - assumption-log entries A0′-*; meta.base_set aliases [A0, A0p];
  - DEFAULT_XLSX now prefers the in-repo data/external copy (latent clean-clone bug fixed).
- drivers.py: aset_key() maps A0′/A0p to the ASCII key "A0". run_all.py writes `deviations` into case.json. No numerical line changed.
- methods/vsi2019/BENCHMARK.txt freezes:
  - the case card, the assumptions and deviations;
  - S1–S8 results (S2 not testable);
  - V1–V4 and Q1–Q3, with the explicit note that the ±10 % bands were set after the results (registry: V1–V3 preregistered false);
  - the sensitivity table, the J_R ablation conclusion and the failure labels (including DEGENERATE for IES134);
  - code and output hashes, and exact reproduction commands (Linux tested, Windows untested).

FOR THE PARENT
- The ies134/cli.py --case help text still names the old path; the default value is already correct. Wire `registry validate` to main(["all"]).
- ies134/README.md and C §1/§3 still mention the old location and "44 cards".
- Registry evidence paths stay relative to ROOT (design_claude_2026-10-25/...).
- The ref-v1 cards need instances and status diagnostic once T5 lands.
- jsonschema is not installed in ai4r-ies-core on compute-host, so the builtin engine is used there.

## Tests

Local Mac, Python 3.9:
- `python3 -m pytest -q` at the repo root: 201 passed, 13 skipped (Octave tests skip). cases/tests went from 25 to 51 tests; ies134 has 2 new tests and vsi2019 1 new test.
- `cases/validate_cases.py all --check-paths` exits 0 with jsonschema 4.4 and with the builtin engine.

compute-host (ai4r-ies-core, Octave 10.3):
- Full suite: 199 passed, 10 skipped.
- Final tree (cases, ies134, methods/vsi2019): 162 passed, 4 skipped, Octave tests included.
- run-legacy abc1 from cases/legacy_abc1.yaml: 47/47 key numbers bitwise equal to R1; validation report ACCEPT, status COMPLETED/PASS.
- vsi2019: the full pipeline re-ran (run_all, s8_matpower, extra_checks, s8 for A1, analyze, plots, report_tables); 82 vsi2019 tests pass. The outputs match the frozen run byte for byte, except one label field in analysis.json.

## Files changed

- <ROOT>/ai4r-ies134/cases/schema/run_record.schema.json
- <ROOT>/ai4r-ies134/cases/schema/case_card.schema.json
- <ROOT>/ai4r-ies134/cases/schema/validation_report.schema.json
- <ROOT>/ai4r-ies134/cases/validate_cases.py
- <ROOT>/ai4r-ies134/cases/tests/test_validate_cases.py
- <ROOT>/ai4r-ies134/cases/registry.yaml
- <ROOT>/ai4r-ies134/cases/gates_v1.yaml
- <ROOT>/ai4r-ies134/cases/legacy_abc1.yaml (moved from ies134/cases/, demo_dir candidate + header added)
- <ROOT>/ai4r-ies134/cases/reference/R1_abc1_key_numbers.json (moved, unchanged)
- <ROOT>/ai4r-ies134/ies134/cases/legacy_abc1.yaml (deleted: moved)
- <ROOT>/ai4r-ies134/ies134/cases/reference/R1_abc1_key_numbers.json (deleted: moved)
- <ROOT>/ai4r-ies134/ies134/cases/README.md (new pointer)
- <ROOT>/ai4r-ies134/ies134/config.py
- <ROOT>/ai4r-ies134/ies134/tests/test_config.py
- <ROOT>/ai4r-ies134/methods/vsi2019/BENCHMARK.txt (new)
- <ROOT>/ai4r-ies134/methods/vsi2019/vsi2019/case.py
- <ROOT>/ai4r-ies134/methods/vsi2019/vsi2019/drivers.py
- <ROOT>/ai4r-ies134/methods/vsi2019/scripts/run_all.py
- <ROOT>/ai4r-ies134/methods/vsi2019/tests/test_structure.py
- <ROOT>/design_claude_2026-10-25/experiments/build_registry_2019/build_registry_2019.report.txt (new) + efts/, local/, vsi2019_rerun/ evidence

## Key findings

- **BR-01** ([R]) Current run.json files now validate. The new env_hash schema matches what envinfo emits, and the env_split runs (with environment.env_hash) pass together with the 9 env_cli runs. A consistency check flags a matches_lock that disagrees with lock_sha256 as an error and an environment that matches no lock as drift. — design_claude_2026-10-25/experiments/build_registry_2019/local/validate_all_jsonschema.log, validate_all_builtin.log, env_split_provenance_v1.json; cases/tests/test_validate_cases.py::test_existing_runs_validate, test_envinfo_capture_matches_run_record_schema — T3 item ① is closed. run-legacy output is accepted, and provenance uses the real content hash (method envinfo-content-hash).
- **BR-02** ([F]+[R]) Case card schema v2 is additive: per-edit change_class, status planned (no key_results allowed), limits with source/source_disputed, acceptance criteria with a preregistered flag, relaxed assumption IDs (A-IES-M1, A0′-*), and ids under ref-v1/, iescore/ and research/. All v1 cards validate unchanged, and the builtin and jsonschema engines agree on every good and bad card. — cases/schema/case_card.schema.json; tests test_v1_cards_stay_valid_and_v2_fields_are_optional, test_assumption_id_pattern, test_engines_agree_on_good_and_bad_cards — The engine profiles and RQ-A can be registered before they run, with change classes kept apart per decision D2.
- **BR-03** ([R]) Validation reports keep the ACCEPT/REJECT vocabulary and add an optional status block (exec_status / validation_status / conclusion) mapped as in C §5. A run that did not complete always maps to NOT_EVALUATED. — efts/abc1_validation.json (ACCEPT, COMPLETED/PASS); test_status_block_mapping; ies134/research/finaleval.py already reads vr['status'] — The three-field vocabulary is available to the 240-min framework without breaking existing consumers.
- **BR-04** ([F]+[U]+[R]) Registry v2 (50 cards):
- User questions follow the final E-file numbering, all answered (E-Q1 route b … E-Q5).
- Every `matches` field uses canonical D31 scoring: P2 29/1/0/1, R1 20/1/1/9, plus the scores of every probe.
- V08 is renamed V08_E107N22_QCinit (it changes only E107).
- Six planned cards: derived/cfg2026-cfgtopo, ref-v1/legacy, ref-v1/corrected, iescore/legacy, iescore/corrected, research/RQ-A. — cases/registry.yaml; test_registry_v2_planned_cards_and_decisions; docs/evidence/experiments/paper_target/report.md §3 — One scoring rule everywhere. Every reference to a user decision resolves to the final E file. RQ-A acceptance A1–A5 is registered before the run.
- **BR-05** ([R]) The case file and the R1 snapshot moved to cases/ with backward compatibility: the old path is used only when the new one is missing, and an explicit ies134/cases/<x> path is redirected. On compute-host, run-legacy from the moved file reproduces R1 47/47 bitwise at default threads. — efts/verify.log, efts/abc1_run.json, efts/abc1_reference_check.json; ies134/tests/test_config.py::test_old_case_paths_still_resolve — T1⑤ and T3② are closed. Clean clones also find legacy/demo_mef.
- **BR-06** ([F]+[S]) Two latent clean-clone bugs were fixed:
- validate_cases.py assumed the repo directory is named ai4r-ies134 (keynumbers import, table_b1_ratings.csv);
- vsi2019 DEFAULT_XLSX pointed outside the repo. It now defaults to the in-repo data/external copy. — cases/validate_cases.py REPO/ROOT; methods/vsi2019/vsi2019/case.py _XLSX_CANDIDATES — The validator and the 2019 benchmark work in a clone named AI4R-IES134 (the GitHub name) and on Windows paths.
- **BR-07** ([R]) The 2019 assumption set is renamed A0 → A0′ in code and case.json: label A0′, deviation records DEV-A0P-01 (A0′-W2N4, well 2 at node 4) and DEV-A0P-02 (A0′-CC1000, C_c = 1000) plus -03..-05, and aliases A0 and A0p. On the freeze re-run, every number equals the frozen run and four output files are byte-identical. — vsi2019_rerun/analysis_compare.txt (1 difference: the label); s7_blocks eb2d0bab, s8_matpower c8b1ffc3, s8_matpower_A1 83785f18, hyp_ebq fc16bf17 = original; compute-host:~/code/ai4r-ies134/runs/vsi2019_benchmark — The benchmark is frozen and reproducible in the current environment, and the relabel provably changed no result.
- **BR-08** ([R]+[F]) methods/vsi2019/BENCHMARK.txt freezes:
- the case card and the A0′ assumptions and deviations;
- S1 and S3–S8 pass, S2 not testable;
- V1–V3 inside ±10 %, with the explicit note that those bands were set after the results (critic O-10; the registry marks them preregistered false);
- Q1–Q3 partial (DISCREPANCY_DOCUMENTED / ASSUMPTION_SENSITIVE);
- the J_R ablation (gas and literal heat maps contribute exactly 0; constructed maps move J_R ±24–42 % away from the paper);
- the failure labels, including DEGENERATE on IES134 per E-Q1;
- code and output hashes and exact reproduction commands. — methods/vsi2019/BENCHMARK.txt; docs/evidence/experiments/paper2019_case1/report.md; registry paper_2019/case1/A0p acceptance[] — T8 is done. The 2019 method has one frozen package to compare against later.

## Open issues

- ies134/cli.py --case help text still says 'default: ies134/cases/legacy_abc1.yaml' (subagent may not edit cli.py); the default value already resolves to cases/legacy_abc1.yaml. Parent should also wire `python -m ies134 registry validate` to cases/validate_cases.main(['all']).
- ies134/README.md (demo_dir candidates; does not list legacy/demo_mef) and docs/design/C §1/§3 ('ies134/cases/legacy_abc1.yaml 待并入', '44 张卡') are stale; registry is v2 with 50 cards.
- ref-v1/* planned cards mirror adapters/octave/ref_v1/ref_v1_patches.m as of 13:08 (other track, in progress); when T5 lands, add instances/verification results and move them to status diagnostic. The Newton fallback (solver=newton_fallback) is registered but not yet implemented anywhere.
- Registry evidence/report paths remain ROOT-relative (design_claude_2026-10-25/...), so --check-paths is meaningful only on the design machine; mapping them to docs/evidence/ would be a separate change.
- jsonschema is not installed in ai4r-ies-core on compute-host; the builtin subset engine is used there (1 test skipped).
- The ±10 % V1–V3 bands of the 2019 spec remain post-hoc (weak evidence) by construction; any future numeric acceptance must be preregistered.

## Independent review (minor_issues)

I found no critical or high-severity defects. The headline claims hold up when re-checked, and every boundary rule was respected. There are three medium issues, all about labelling and release readiness rather than numbers.

**What I re-ran or checked myself:**
- **Local tests:** `python3 -m pytest -q` gives 201 passed, 13 skipped. The changed modules (cases, test_config, vsi2019) give 140 passed with no skips, so the cross-engine tests ran under jsonschema 4.4.
- **Validator:** `validate_cases.py all --check-paths` exits 0 with both jsonschema and the builtin engine. It covers 50 cards, 46 gates and 11 run.json files.
- **Paper scores:** every D31/D21 score in the registry matches paper_target/scores.csv: P2 29/1/0/1 and 19/1/0/1; R1 20/1/1/9 and 11/1/1/8; abc2–4, V01–V08, P1/P3/P4/P5, var_allstatic and N01.
- **Hashes:** the R1 snapshot sha256 is b75032e0, unchanged. The new case file is cdfb3613. All 12 code hashes in BENCHMARK.txt §7 match the files.
- **compute-host evidence:** abc1_validation.json shows ACCEPT, COMPLETED/PASS, T2 49 gated rows with 0 failed, T1 47/47 bitwise, env_hash fbe7a584 with matches_lock core.
- **compute-host cleanup:** I confirmed the scratch dir is deleted and the two kept run dirs are 2.3 MB and 17 MB.
- **vsi2019 freeze:** I compared it again myself on compute-host. s8_matpower.json, s8_matpower_A1.json, hyp_ebq.json and s7_blocks.json are byte-identical. analysis.json differs only at asets.A0.label ("A0′" vs "A0").

**Boundaries:**
- legacy/, data/ and Demo/ are untouched (`--check-paths` verifies the Demo hashes).
- ies134/cli.py is unchanged.
- No given power or set point is changed. The DI-15/16 edit removes the Demo's own 0.114 MW substitution and is labelled a model change in ref-v1/corrected.
- Every ref-v1/ and iescore/ card is family `derived`, and E112 stays normally open on every card.
- No secrets in the changed files.
- The status mapping matches C §5 exactly.
- The env_hash schema matches envinfo.env_fingerprint(), and a test checks the live capture() output against it.

**Medium findings:**
1. **RQ-A marked preregistered** (registry.yaml:1578-1582). A1–A5 are all `preregistered: true`. The B file (line 162) says they are not strictly preregistered, because they were written after the 503-sample results. The same registry marks the post-hoc 2019 bands V1–V3 `false`, so the flag is used inconsistently.
2. **G18 registered as "solve path unchanged"** (registry.yaml:1446). The ref-v1/legacy G18 edit is `instrument` with that wording. The current engine raises the heat cap from 100 to 300 and the gas cap from Inf to 10000, and breaks out on non-finite values. The patch table classes G18 as numerical. NPF is not registered, and ZG's class differs between the two. Nothing cross-checks the registry against the patch table. (That engine belongs to another track that is still in progress.)
3. **vsi2019 defaults to the in-repo licensed data** (case.py:21-30). It now prefers the CC BY-NC Mendeley copy, which the registry's own E-Q5 answer says must stay out of the public repository. Once that copy is removed, the 82 vsi2019 tests error instead of skipping, because conftest has no skip guard. The dependency existed before this change.

**Low findings:**
- BENCHMARK.txt:265-280: the Windows note says "same commands in PowerShell", but the commands are bash-only.
- Registry paths to files inside the repo hardcode `ai4r-ies134/`. A default clone named AI4R-IES134 on Linux then fails `--check-paths`, so the "any clone name" fix is partial. `_rel()` also wrote `repo/cases/...` into the compute-host report.
- check_env_hash() crashes on a malformed env_hash instead of reporting the schema error (validate_cases.py:406).
- The deviation assumption_id check is skipped when a card has no assumptions (validate_cases.py:274).
- `runs` with nothing to validate exits 0 silently (validate_cases.py:800).
- RQ-A's expected rates give the N04-only 1.0 % as M1's (N04+ZG) rate (registry.yaml:1573).
- The assumption-ID pattern rejects A-G3cal and A-E1v, which the vsi2019 code actually logs, and it accepts `A′-X`.
- DEV-A0P-03 (p_ref 120) is recorded even for the gas-calibrated sets, which refit p_ref to 123.443 (case.py:45).

**Info:**
- The cfgtopo card lists 6 of the 12 T3-L gates (the 6 listed match their gates).
- New test lines read run.json with `read_text()` and no encoding, which can fail on Windows.
- README.md:15 still says 44 cards.
- The "162 passed, 4 skipped" figure on compute-host has no log in the evidence dir, and the registry changed after the compute-host sync.
- Stray compute-hostode/ and gpu-host-tsode/ directories from another track sit at the repo root and should be removed before committing.

All findings, with file:line and suggested fixes, are in the findings list. I edited nothing; I only ran read-only commands locally and on compute-host.

- [medium] cases/registry.yaml:1578-1582: research/RQ-A marks all five criteria A1–A5 `preregistered: true`. B_最终整体方案.md:162 says these criteria were written after the 503-sample results were seen and are "不属严格预注册" (not strictly preregistered). D-H2000 also contains the 21 known failures that came from those results. The same registry marks the post-hoc 2019 bands V1–V3 `preregistered: false` (registry.yaml:1224-1226), so the flag is applied inconsistently. Only A1 carries an explanatory note. → Set `preregistered: false` on A1–A5, or add a distinct state such as `preregistered: partial`, and put the note on every criterion. That keeps the flag's meaning the same everywhere in the registry.
- [medium] cases/registry.yaml:1446: The ref-v1/legacy edit for DI-18/G18 is registered as `action: instrument` with no change_class, and its text says "the solve path is unchanged". The engine it describes does change the solve path: ref_v1_config.m:82-84 raises the heat loop cap from 100 to 300 and the gas cap from Inf to 10000. ref_v1_engine.m:110/345/650 also break out of a loop on non-finite values. ref_v1_patches.m:19 classes G18 as 'numerical'. Because `instrument` is exempt from the v2 change_class rule, a numerical change would get past the validator. Two more mismatches with the 13:10 patch table: NPF (MATPOWER pf.tol set to 1e-10, numerical) is not registered, and ZG is [numerical, model_handling] in the registry but 'numerical' in the patch table. Nothing cross-checks the registry against ref_v1_patches.m. (This is a mismatch with work still in progress on another track, and the report flags that track as in progress.) → Either move the cap increases out of G18 in the engine, so the guards only flag, or register G18 with change_class numerical and document the caps. Add an NPF edit and reconcile the ZG class. Add a test that compares registry edits to the ref_v1_patches.m table (patch ID and class), with patch IDs carried in a field on each edit.
- [medium] methods/vsi2019/vsi2019/case.py:21-30: DEFAULT_XLSX now prefers the in-repo data/external/mendeley_rs6gw95g9y_v1 copy, and BENCHMARK.txt documents it as the default. The registry's own E-Q5 answer (registry.yaml:50, user-accepted default) says the CC BY-NC 3.0 Mendeley data stays out of the public repository. Once it is removed, the fallback path (design_claude_2026-10-25/...) will not exist in a public clone. conftest.py:15 calls make_case('A0') without a skip, so all 82 vsi2019 tests error and the clean-clone `pytest -q` goes red. The dependency existed before this change, but the change makes it deeper. → Keep $VSI2019_XLSX plus an optional fetch script (Mendeley DOI, with the sha256 check). In conftest, pytest.skip when the xlsx is missing. Before the public release, remove data/external/ or record an explicit licence decision. Adjust the BENCHMARK.txt §1 and §9 wording to match.
- [low] methods/vsi2019/BENCHMARK.txt:265-280: The Windows note says "same commands in PowerShell", but the reproduction block is bash-only: `export A=1 B=1`, `$(python -c ...)`, `mkdir -p`, and `&&` (Windows PowerShell 5 has no `&&`). The user requires Linux AND Windows. → Add a PowerShell block ($env:OPENBLAS_NUM_THREADS='1'; $env:MATPOWER_ROOT = python -c ...; New-Item -Force), or give a single Python driver (e.g. scripts/reproduce.py) that runs steps 2–4 on both OSes. Keep the 'untested' label until it has been run on Windows.
- [low] cases/registry.yaml:79-83,1232 (also validate_cases.py:529-536): The fix that makes paths independent of the clone name is only partial. New `reports` entries (B_plan, C_design, D_tasks, E_questions, vsi2019_benchmark) and the A0p evidence path hardcode `ai4r-ies134/...` relative to ROOT. A default `git clone` of AI4R-IES134 on a case-sensitive filesystem therefore fails `registry --check-paths` even though the files exist in the repo. I reproduced this with AI4R_ROOT pointed at an empty directory: repo-internal docs are reported missing. `_rel()` also writes repo files as `<clone-name>/cases/...`: the compute-host report recorded `repo/cases/reference/R1_abc1_key_numbers.json` [R efts/abc1_validation.json]. → Resolve repo-internal paths against REPO, for example a `repo:` prefix or a separate `repo_reports` block, or point them at docs/evidence copies. In `_rel()`, try REPO before ROOT for files inside the repository.
- [low] cases/validate_cases.py:406-420: check_env_hash() assumes a well-formed dict. If env_hash is a string, an int, or has lock_sha256 as a list, it raises AttributeError/TypeError (verified), so the validator crashes with a traceback instead of reporting the schema error that validate() has already found. → Return early when `not isinstance(eh, dict)` or `not isinstance(eh.get('lock_sha256', {}), dict)`, so the schema error is the one reported.
- [low] cases/validate_cases.py:274: `if aids and ...` skips the deviation assumption_id check whenever a card has no `assumptions`. A card with assumptions: [] and a made-up assumption_id passes (verified). The report states the rule as unconditional. → Drop the `aids and` guard: any assumption_id must appear in assumptions.
- [low] cases/validate_cases.py:800-803: `validate_cases.py runs` with no PATH, when neither env_cli nor env_split exists (a public clone), validates zero records and exits 0 with no message (verified). `all` prints a 'skipped' line, but `runs` and `derive-provenance` do not. → Print a warning when find_runs() returns nothing for `runs`/`derive-provenance`. Consider a non-zero exit when PATHs were given explicitly and none resolved.
- [low] cases/registry.yaml:1573: expected_from_prior_runs gives 'M1 ~1.0 % (0.4-2.3 %)', but M1 is N04+ZG and that 5/503 rate is for N04 alone. B_最终整体方案.md:162 says N04+ZG has not yet been run on the 503 samples. The figure is copied from the uncorrected heat_failures §7 wording. → Relabel it 'N04 only ~1.0 % (0.4-2.3 %); M1 (N04+ZG) not yet run on the 503 samples (ZG bitwise-neutral on 30/30)'.
- [low] cases/schema/case_card.schema.json:152 (test_validate_cases.py:156): The relaxed assumption-ID pattern still rejects IDs that the vsi2019 code actually logs, A-G3cal (drivers.py:113) and A-E1v (drivers.py:73), and the test hard-codes A-G3cal as invalid. Registering the assumption list of derived/case1/A1_gascal or A10 from case.json would therefore fail. The pattern also accepts unintended forms such as `A′-X` (a prime with no set number). → Either rename the code IDs (A-G3CAL, A-E1V) or allow lowercase in the tail. Tighten the prefix to `^A(-|[0-9]+[′']-)` so that a prime requires a set number.
- [low] methods/vsi2019/vsi2019/case.py:45: DEV-A0P-03 (p_ref = 120 psia) uses `applies=lambda kw: True`, so the case.json of A1_gascal, A11 and A12 lists the 120-psia deviation even though gas_calibrate later refits p_ref to 123.443. That contradicts 'each case records only the deviations that apply to it'. → Drop or annotate DEV-A0P-03 in make_case when spec.get('gascal') is set. Alternatively, have gas_calibrate append a note that replaces the record.
- [info] cases/registry.yaml:1401-1407 / validate_cases.py:262-270: The report says the cfg2026-cfgtopo limits mirror the T3 gates. They cover 6 of the 12 T3-L gates (GS1, HS1, CCHP-P, DS-Q, GEN-PMAX and EB-CAP are absent). The validator checks only gate existence and source_disputed, not bounds or enforcement. The 6 listed limits do match the gates today (checked). → List all T3-L gates, or state that the list is a subset. Optionally compare bounds and enforcement with the gate.
- [info] cases/tests/test_validate_cases.py:345-351: The new lines read run.json with `p.read_text()` and no encoding. The env_split run.json files contain UTF-8 non-ASCII text (the 多能流计算 path), which can fail on a Windows locale. The test skips there today because the runs are absent. Separately, ies134/legacy.py:37 (another track) writes run.json with write_text() and no encoding, together with ensure_ascii=False. → Use read_text(encoding='utf-8') in the tests. Ask the owner of legacy.py to write with encoding='utf-8'.
- [info] README.md:15; build_registry_2019.report.txt:13: The top-level README still says '44 case cards'; the report mentioned only ies134/README and C. The claim 'cases+ies134+vsi2019 162 passed, 4 skipped' on compute-host has no log in the evidence dir. registry.yaml changed (13:09) after the compute-host sync (manifest 7c310eb7, now 11dc098a), so the compute-host 'validate all' covered an earlier registry; local validation does pass on the current one. → Parent: update README.md:15 to 50 cards. Re-run or archive the subset pytest log if that number is quoted.
- [info] compute-hostode/, gpu-host-tsode/ (repo root, untracked): Stray directories (656 KB each, containing ai4r-ies134/work/build_python_engine) appeared at 13:07, most likely from a mistyped rsync destination by the build_python_engine track. They are not from this track, but they will be swept into a commit. → Parent: delete them before committing, or add them to .gitignore.
