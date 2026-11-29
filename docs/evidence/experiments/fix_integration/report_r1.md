<!-- saved by parent -->

fix_integration — integration track, round 1 (2026-10-25)
=========================================================

Nothing was committed or pushed. Evidence is in design_claude_2026-10-25/experiments/fix_integration/ (local/, efts/, vsi2019_mendeley_policy.patch). Evidence tags: [F] file, [R] our run, [S] inference.

0. RESULT
---------
Status: done. Both test suites are green, and the CLI and the gates were checked end to end on compute-host.

Test runs:
- Local full suite (Mac, Python 3.9.12, pytest 7.1.1): 518 passed, 40 skipped, 0 failed [R local/pytest_local.log]. The skips are Octave tests, absent design data and the year npz.
- compute-host full suite (ai4r-ies-core, Python 3.11.17, pytest 9.1.1; one host-wide slot, own TMPDIR, 1 BLAS thread): 540 passed, 13 skipped, 0 failed. This includes the Octave tests of ies134 and ref-v1 [R efts/pytest_efts.log].
- The repo snapshot was synced with rsync -a --checksum and checked against a full sha256 manifest: 401 files identical [R efts/manifest.sha256].

compute-host end-to-end check, default BLAS threads [R efts/e2e.log, abc1_validation.json]:
- `python -m ies134 all --abc 1`: run-legacy is labelled LEGACY; 47/47 key numbers are bitwise equal to R1.
- `registry build-report`: gates 1.1.0, ACCEPT, COMPLETED/PASS.
  - T2: 42 gated rows, 0 failed, judged as legacy/MAIN.m, model legacy_0278, hs1 nodal.
  - Worst ratio: T2-HC-TEMP-LEGACY at 0.457 of its threshold.
- `registry all`: OK. `registry --check-paths`: OK, with one "not checked" warning, because the design tree is absent on the server.
- `run-ref info`, `iescore --help` and `research --help`: all exit 0.

Validator checks:
- `validate_cases.py all --check-paths` exits 0 under both jsonschema and the builtin engine: 50 cards, 46 gates, 11 run.json files.
- The R1-class env_cli run with `--require-all-gates` gives ACCEPT.

Clean-up: compute-host `~/code/ai4r-ies134/work/fix_integration` was deleted (35 MB, including its copy of research/rqa/split_D-H2000.json). The shared slot dir `/tmp/ai4r_slots_ef` was kept. gpu-host was not used.

1. REGISTRY (registry.yaml v2.1.0, case_card schema v2.1, validate_cases.py)
----------------------------------------------------------------------------
Each independent-review finding of build_registry_2019, with its fix.

Medium findings:
- **M1 RQ-A preregistration.**
  - A1–A5 are now `preregistered: false`. Each has a note: written after the 503-sample results, so not strictly preregistered (B file §S5).
  - New criterion H1 is the D-H2000 HOLDOUT defined by the runner track, and it is `preregistered: true`. It records research/rqa/split_D-H2000.json from scan/rqa_split.py: seed 20261026; 1,000 stamps disjoint from HEAT503 and from dev; rank selection by sha256; the agent only gets D-H2000_dev.json.
  - New `parameters.prior_outcomes_known`: M0, ref-v1/legacy and iescore have already run every heating-season stamp. The holdout therefore protects only the tuning of the candidate (M3).
  - The 2019 V1–V3 bands stay `false`, so the flag means the same everywhere (tested).
- **M2 G18 and the patch table.**
  - G18 is now change_class numerical (replace_text). The raised caps are written out: heat 100→1000, gas Inf→10000; at tight tolerance cold 5000, heat 1000, gas 20000; plus the break on non-finite values.
  - NPF is registered, and ZG is numerical as in the patch table.
  - The newton_fallback edit is removed: it was never implemented and is not needed.
  - Each ref-v1 edit carries `patch: <ID>` (new schema field).
  - New `check_patch_table()` parses ref_v1_patches.m. It requires every patch exactly once, on the right card, with the same class, and no unknown IDs. An edit with a patch is never exempt from change_class. All 25 patches match.
- **M3 Mendeley path policy.**
  - New block `external_data.mendeley_rs6gw95g9y_v1`: DOI, licence, sha256, and the lookup order $AI4R_MENDELEY_DIR → repo:data/external → skip with a clear error.
  - E-Q5 gains a `policy` line, and the A0p data_ref follows it.
  - The code fix sits in methods/vsi2019, outside this track's directories. It is delivered as vsi2019_mendeley_policy.patch, tested in a scratch copy (83 pass with the data, 82 skip without it, 83 pass via AI4R_MENDELEY_DIR). `git apply --check` is clean.
    - case.py: new find_xlsx/require_xlsx.
    - conftest: skip guard when the data are missing.
    - DEV-A0P-03 dropped for the gas-calibrated sets, with a test.
    - BENCHMARK.txt: PowerShell block and hash note.

Low findings:
- **Clone-independent paths.**
  - New `repo:` prefix for paths inside the repository; legacy_code.path is now repo:legacy/demo_mef.
  - `_rel()` now writes `repo:cases/...`.
  - New `report_mirrors` (19 docs/evidence copies plus A_review) and `evidence_mirrors`, so these files resolve in any clone.
  - A ROOT-relative path whose design tree is absent (89 such paths on compute-host) gives one "not checked" warning instead of one error each.
- `check_env_hash` no longer crashes on malformed input.
- The deviation assumption_id check now runs even when a card has no assumptions.
- `runs` and `derive-provenance` exit 1 on a missing path or when given paths contain no run.json; `build-report` without RUN_DIR is an error.
- RQ-A expected rates are relabelled: N04 only ~1.0 %; the registry-v2 M1 (N04+ZG) was never run on the 503 samples.
- Assumption-ID pattern is now `^A(-|[0-9]+[′']-)[A-Za-z0-9]+(-[A-Za-z0-9]+)*$`: A-G3cal and A-E1v are valid, A′-X and A0-X are rejected.
- DEV-A0P-03: fixed in the vsi2019 patch.

Info findings:
- cfg2026-cfgtopo lists all 12 T3-L gates plus T3-I-DS-REV; bounds and enforcement are checked against the gates.
- run.json is read as UTF-8.
- READMEs updated (50 cards).
- compute-host logs are archived this time.
- The `--case` help text is fixed, and `python -m ies134 registry [validate]` runs `main(["all"])`.

Engine families now carry verification results (status planned → diagnostic):
- **ref-v1/legacy and ref-v1/corrected.**
  - Engine sha256 56a1420e…954e (fix_octave_ref); round 0 was 5f7d3826.
  - The legacy card has 19 patch IDs and the corrected card 6.
  - The NSTOP text now includes part (b): the reported state is the last hydraulic solve, not the damped average.
  - Results: refactor bitwise equal to MAIN.m; reporting+assembly leave the state bitwise unchanged (34/34); tight fixed point ≤1.5e-10; HEAT503 503/503; FAIL21 21/21; zero-demand 338/338.
  - Full year: 35,040/35,040, with HEAT = 14,210 OK + 171 OK_WITH_LIMIT_VIOLATIONS (corrected 14,200 + 181). Gates 1.1.0 pass 936/936 per profile. M0 baseline 479/14,381.
- **iescore/legacy and iescore/corrected (iescore 0.2.0).**
  - Tight agreement with MAIN.m: V 1.2e-14 p.u., heat flow 4.8e-10 t/h.
  - T2 1.1.0: 200/200 per profile.
  - Year 35,040/35,040; fallback ladder used on 8 stamps (7 at level 1, 1 at level 2) in legacy and 14 (8/6) in corrected.
  - In-repo reference cases/reference/iescore_legacy_abc1-4.json; case identity is computed at solve time.
  - No state comparison against ref-v1 yet [S].
- Every card says that agreement between our own implementations is regression evidence, not independent truth.

2. GATES (gates_v1.yaml 1.1.0; no threshold changed — a test pins all 16 T2 thresholds)
---------------------------------------------------------------------------------------
New blocks:
- `model_conventions`:
  - legacy_0278: factor 0.278; gas Re = ρvd/ν; gauge pressure used as absolute; evaluator visc_kind legacy.
  - exact: factor 1/3.6; gas Re = vd/ν; absolute pressure = gauge + 101.325 kPa; visc_kind kinematic; pressures reported as gauge.
- `hs1_definitions`: nodal or enthalpy_exact.
- `profile_conventions` for legacy/MAIN.m, ref-v1/{asis, legacy_ra, legacy, corrected} and iescore/{legacy, corrected}.
- `patch_rules` (from M20/M21/M36 and R11), `convention_defaults` (reproduce 1.0.1) and `convention_rules`.

Per-gate fields:
- T2-HC-TEMP-LEGACY: model_convention legacy_0278.
- T2-HC-TEMP-EXACT: model_convention exact. On legacy states it is now information, not gated.
- T2-G-LAW-*: row_convention with tag "corrected law" and if_missing not_evaluable.
- T2-HC-SRC: row_convention on hs1 (tag "enthalpy-exact (slack)").
- T2-HC-GLOBAL: load_floor_MW 1.0. The value is |balance| / max(load, 1 MW), so the absolute floor is 1e-3 MW. It also has row_convention with tag "legacy 0.278 convention" and if_missing native.
- Four reconciliation rows are marked v1.1.

validate_cases.py exposes the shared reading, and both engine tracks adopted it: load_gates, state_conventions, gate_applies, row_convention_of, gate_value, `apply_t2_gates(..., require_rows=False)` and run_engine_profile.

build-report:
- Takes the state's conventions from `--engine-profile`, the run.json engine block or string, or the workspace ref_meta.
- validation_report schema v1.2 adds T2.conventions, not_evaluated and gates_without_rows, plus per-check applicable, model_convention, row_convention, normalizer and note.
- `--require-all-gates` stops a gate with no rows from passing vacuously.
- n_gated no longer counts n = 0 rows (fix_runner F8).
- R1-class reports gate 42 rows instead of 49 and still ACCEPT.

3. CLI (ies134/cli.py)
----------------------
New delegating subcommands:
- `run-ref` → ies134.refv1.main
- `iescore` → iescore.cli.main (installed package, else iescore/ in the repo; the bare-directory namespace trap is handled)
- `research` → ies134.research.cli.main
- `registry` → cases/validate_cases.py main (no argument or `validate` means `all`)

Behaviour:
- All following arguments pass through, and exit codes and SystemExit are propagated.
- The case file is not loaded for these commands.
- A missing delegate prints one line and exits 2, with no traceback.
- The existing subcommands are unchanged.
- 10 tests in cases/tests/test_cli_delegation.py.

4. ROOT FILES AND ENV
---------------------
- **pyproject.toml.**
  - testpaths add ies134/research, iescore, providers and adapters/octave/ref_v1 tests; pythonpath adds iescore.
  - Default import mode is kept: importlib mode breaks under pytest 9.1 because the bare iescore/ directory shadows the package.
  - cases/tests/conftest.py ConftestRouter: points `from conftest import` at each test module's own conftest.
  - test_repo_layout.py guards this setup: unique test basenames, testpaths coverage, no legacy copies outside legacy/.
- **.gitignore.** Adds `!cases/reference/*.npz`, env/setup_env.log, and the stray /compute-hostode/ and /gpu-host-tsode/ dirs.
- **Root README.** Status table; quick start with pip only (Octave optional) for Linux, macOS and Windows; full stack on Linux and Windows; a command table for run-ref, iescore, research and registry; data locations.
- **ies134/README** updated.
- **env/setup_env.sh.** The default profile is now core (env ai4r-ies-core); env/README updated.

5. COORDINATION WITH THE OTHER TRACKS
-------------------------------------
- scan/ref_gate.py (octave track) uses validate_cases' gating functions: 936/936 pass, no fallback used.
- iescore/evaladapter.py uses apply_t2_gates when it can import it, with a builtin mirror: 400/400 pass.
- All entry points exist.
- The patch cross-check passes on the final patch table.
- RQ-A mirrors the frozen spec: M1 = ref-v1 legacy, M2p added, A1 extended, A3 rewritten (still not preregistered); the H1 holdout split sha256 is a200fc1b….
- The runner track added the .gitattributes eol rules.

6. TESTS
--------
- test_validate_cases.py: 110 tests (51 before this round).
- test_cli_delegation.py: 10 tests.
- test_repo_layout.py: 6 tests.
- conftest router.
- Results are in §0.

7. NOT FIXED HERE (outside this track's directories) — for the parent
----------------------------------------------------------------------
1. Apply vsi2019_mendeley_policy.patch.
2. Root NOTICE: add the MATPOWER case9 notice and the status of the ref-v1 test fixtures (6 IES-134 dataset rows).
3. Install the suggested Windows+Linux CI workflow (fix_octave_ref/ci_refv1_windows_linux.suggested.yml); Windows is still untested.
4. Copy the build_*/fix_* reports to docs/evidence and add mirrors for them. C_整体执行设计 §1/§3 are stale.
5. Optionally move the CLI tests to ies134/tests.
6. compute-host work/fix_octave_ref/repo and work/fix_iescore/repo still hold copies of split_D-H2000.json, which block the RQ-A preflight.
7. ies134/legacy.py writes run.json without an explicit encoding.
8. Policy decisions: tighten T2-HC-TEMP-EXACT to 1e-3; make `--require-all-gates` the default; dispatch rule E-4.

Full text: <ROOT>/design_claude_2026-10-25/experiments/fix_integration/fix_integration.report.txt

## Tests

Local (Mac, Python 3.9.12, pytest 7.1.1), `python3 -m pytest -q` from the repo root: 518 passed, 40 skipped, 0 failed (fix_integration/local/pytest_local.log).

compute-host (ai4r-ies-core, Python 3.11.17, pytest 9.1.1): 540 passed, 13 skipped, 0 failed, including the Octave tests (fix_integration/efts/pytest_efts.log). The snapshot was synced with rsync --checksum and verified by sha256 manifest (401 files identical).

compute-host end-to-end check: `python -m ies134 all --abc 1` gives LEGACY with 47/47 key numbers bitwise equal to R1. `registry build-report` then gives gates 1.1.0, ACCEPT, COMPLETED/PASS, T2 42 gated with 0 failed. `registry all`, `--check-paths`, `run-ref info`, `iescore --help` and `research --help` all exit 0.

`validate_cases.py all --check-paths` exits 0 with both jsonschema and the builtin engine.

The cases tests went from 51 to 126: test_validate_cases 110, test_cli_delegation 10, test_repo_layout 6.

The vsi2019 patch was tested in a scratch copy: 83 passed with the data, 82 skipped without it, 83 passed with AI4R_MENDELEY_DIR.

## Not fixed

- methods/vsi2019 code (Mendeley skip guard, find_xlsx, DEV-A0P-03, BENCHMARK PowerShell block) is outside this track's directories; delivered as fix_integration/vsi2019_mendeley_policy.patch, not applied
- Root NOTICE (MATPOWER case9 notice, status of the ref-v1 test fixtures with 6 IES-134 dataset rows) is not this track's file
- Windows CI workflow (fix_octave_ref/ci_refv1_windows_linux.suggested.yml) not installed; Windows still untested
- docs/evidence copies of the build_* and fix_* reports and stale docs/design C sections 1 and 3 are not this track's files
- Copies of split_D-H2000.json remain in compute-host work/fix_octave_ref/repo and work/fix_iescore/repo (other tracks); they block the RQ-A preflight
- ies134/legacy.py writes run.json without an explicit encoding (another track's file)
- Policy choices left open: tighten T2-HC-TEMP-EXACT to 1e-3 K; make --require-all-gates the default; summer dispatch rule (E-4)