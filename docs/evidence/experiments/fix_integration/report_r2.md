<!-- saved by parent -->

fix_integration - integration track, round 2 (2026-10-26). Nothing was committed or pushed.

RESULT: all 7 re-review findings are handled. Five are fixed in this track's files. Two are waiting on the parent or the user:
- applying the vsi2019 and postprocess patches;
- the release-licence decision (a draft NOTICE.patch is ready).

Test results on the final tree. The other tracks had made no edits since 00:28; this was checked at 00:34 and again after the runs.
- Local full suite (macOS, Python 3.9.12): 551 passed, 44 skipped, 0 failed.
- compute-host full suite (ai4r-ies-core, Python 3.11.17, pytest 9.1.1, Octave tests included): 575 passed, 15 skipped, 0 failed.
  - The snapshot was checked with a sha256 manifest: 434 files identical.
  - The holdout file research/rqa/split_D-H2000.json was deliberately left off the server, as the RQ-A protocol requires. The tests that need it skip.
- README pip-only test selection, with matplotlib, openpyxl, pandas, pandapower and jsonschema hidden:
  - compute-host: 474 passed, 10 skipped;
  - local: 445 passed, 39 skipped.
- Public-release layout run (a copy without legacy/ and data/external/):
  - The opt-in test passes on compute-host and locally.
  - Inside the copy, the only errors are the 82 methods/vsi2019 tests (the pending patch): compute-host 408 passed, 100 skipped; local 399 passed, 114 skipped.
  - With both patches applied, 0 errors: the layout run gives 399 passed, 197 skipped, and the pip-only whole suite 440 passed, 128 skipped.
- compute-host end to end: all 9 steps exit 0.
  - `all --abc 1` gives LEGACY, with 47/47 key numbers bitwise equal to R1.
  - `build-report` gives ACCEPT, and its JSON is valid UTF-8.
  - `registry` with no arguments, and `registry --check-paths`, are OK.
  - `registry --help` now shows "usage: python -m ies134 registry".
- Clean-up: the compute-host work directory (123 MB) and the local scratch were deleted; gpu-host was not used.

FINDINGS
- F1 (medium), non-UTF-8 output:
  - New write_json() writes UTF-8 with LF line ends; it is used for both derive-provenance --out and build-report --out.
  - The review's reproduction now passes: under en_US.ISO8859-1 and zh_CN.GBK, rc is 0 and the file decodes as strict UTF-8.
  - Two new tests: a strict-encoding in-process test, and a subprocess test per locale that skips where the locale is not installed. With the old writer restored, 3 of them fail.
  - build-report now gives T1 not_run, instead of a traceback, when the T1 reference snapshot is missing.
- F2 (medium), README pip-only path:
  - The README now runs only the 7 test directories that work with numpy, scipy, pyyaml and pytest, and says that the whole suite also needs matplotlib, openpyxl and the Mendeley data.
  - Patches for files outside this track:
    - postprocess_optional_matplotlib.patch (importorskip matplotlib);
    - vsi2019_mendeley_policy.patch, updated so the tests also skip without openpyxl.
  - New test test_readme_pip_only_test_selection.
- F3 (medium), legacy-free / Mendeley-free layout:
  - The runner track fixed test_rqa at 00:04 ($IES134_DEMO_DIR, else legacy/demo_mef, else skip).
  - vsi2019 is still open until the parent applies the patch.
  - Registry E-Q5 policy now reads "REQUIRED (not yet achieved)", with a measured policy_status.
  - New in test_repo_layout.py:
    - an AST check over every test file for hard-coded legacy/demo_mef paths, and for legacy or Mendeley reads without a skip guard;
    - a DATA_PACKAGES guard for packages that read data inside library code;
    - a PENDING_LAYOUT list kept consistent with the registry wording;
    - the opt-in full run in a copy without legacy/ and data/external/ (AI4R_LAYOUT_TEST=1).
- F4 (low), registry CLI:
  - In ies134/cli.py, registry_argv() maps `validate`, no arguments, or options only to `all`. A command given after options is kept, and -h is passed through.
  - The delegate receives prog="python -m ies134 registry" when it accepts a `prog` argument. validate_cases.main(argv, prog) uses the same rule when run on its own.
  - 4 new tests. The round-1 report's compute-host wording was corrected: that script ran `registry registry --check-paths`.
- F5 (low), iescore version:
  - Both iescore cards now name package 0.3.0, and say the results came from 0.2.0 and were re-run with 0.3.0 with identical results (fix_iescore_r2b, now added as evidence).
  - The identity, AI4R_GATES_FILE and gate-engine notes were updated.
  - New validator check: engine.version must contain "iescore <__version__>", read from iescore/iescore/__init__.py. It caught both stale cards. Tested.
- F6 (low), NOTICE / licences:
  - New registry block release_licensing:
    - decided: case9_electric.json;
    - pending (UNDECIDED): ref_v1_engine.m (derived from MAIN.m), iescore_legacy_abc1-4.json, R1_abc1_key_numbers.json, the ref-v1 test fixtures, research/dryrun_20261026 and research/dryrun_r2_20261026.
    - Each entry gives the reason, whether it can be removed without breaking code, and options (a)/(b)/(c).
  - E-Q5 licence_status is UNDECIDED. The README licence section lists the same files.
  - NOTICE.patch is a draft. Tested.
- F7 (low), report accuracy:
  - The round-1 report was corrected in place: 94 tests, not 110; the 23:12 snapshot did not cover the final tree; the --check-paths wording.
  - The registry `root` is now "$AI4R_ROOT" instead of a personal absolute path. Tested.
  - The full suite was re-run on compute-host after the other tracks settled.

FOUND WHILE COORDINATING
- RQ-A split v2 (runner track): new sha256 9ef74396, a salted commit-reveal holdout, and the split file kept out of git and off the servers.
  - The registry still named v1 (a200fc1b) and listed the split file as local evidence. That broke --check-paths and one of this track's tests in a clone without the file; it was one of the review's 3 compute-host failures.
  - Fixed: the card now names v2 and points its evidence at the tracked split_D-H2000.json.sha256 and D-H2000_dev.json. A new test checks the card against the spec's split_sha256 and the .sha256 file.
- M0 year baseline: 477/14,381 (3.32 %) when run entirely on gpu-host, against 479 on mixed hosts in round 0 (17 borderline class flips at round-off level). Updated in the registry and README; the ref-v1 test count is now 56.
- Registry is now v2.1.1 with a new report key fix_integration_r2.
- The runner track added a nested research/.gitignore. The shared convention reserves .gitignore edits for this track; I left it in place for the parent to decide.
- gates_v1.yaml and the schemas are unchanged. The ref_gate and evaladapter suites still pass on both hosts.

TESTS IN cases/tests (pytest-collected): test_validate_cases.py 103 (94 + 9 new), test_cli_delegation.py 13 (10 + 3), test_repo_layout.py 10 (6 + 4). Total 126: locally 124 passed, 2 skipped.

FOR THE PARENT / USER
1. Apply vsi2019_mendeley_policy.patch and postprocess_optional_matplotlib.patch with `git apply -p1`; `--check` is clean on the final tree. Then:
   - remove methods/vsi2019/tests/ from PENDING_LAYOUT;
   - set registry E-Q5 policy to achieved;
   - update the README paragraphs.
   The static test warns until this is done.
2. The user decides the licence for release_licensing.pending, then the NOTICE is updated (NOTICE.patch is a draft).
3. These files outside this track write text without an explicit encoding and can carry non-ASCII (same risk as F1): ies134/legacy.py:37 (run.json), ies134/doctor.py:150, evaluator/ies134eval/run_eval.py:558, postprocess/scripts/dump_pdf_vectors.py:63.
4. Still open from round 1: Windows untested (CI yml not installed), docs/evidence copies of the reports, policy questions.
5. On compute-host, doctor took the Demo from ~/code/ai4r-ies134/legacy/demo_mef, outside the work copy. It is hash-identical, so the run is still LEGACY; this comes from the candidate search in ies134/config.py.

Full report: <ROOT>/design_claude_2026-10-25/experiments/fix_integration/fix_integration_r2.report.txt. Evidence: the same directory, under round2/ and in the *.patch files.

## Tests

Local full suite (macOS, Python 3.9.12, pytest 7.1.1): 551 passed, 44 skipped, 0 failed. compute-host full suite (ai4r-ies-core, Python 3.11.17, pytest 9.1.1): 575 passed, 15 skipped, 0 failed, on a snapshot verified by sha256 manifest (434 files), with the holdout split file left off the server. README pip-only selection with the optional packages hidden: compute-host 474 passed, 10 skipped; local 445 passed, 39 skipped. Opt-in public-layout run (no legacy/, no data/external/) passes on compute-host and locally. Its only inner errors are the 82 vsi2019 tests waiting on the patch; with both patches applied it gives 0 errors (399 passed, 197 skipped). compute-host end-to-end CLI: 9/9 steps exit 0 (LEGACY 47/47 bitwise, build-report ACCEPT with UTF-8 JSON, registry --check-paths OK). cases/tests: 126 collected, 124 passed and 2 skipped locally.

## Not fixed

- methods/vsi2019 Mendeley/openpyxl skip guard: patch ready (vsi2019_mendeley_policy.patch), not applied (outside this track; parent applies it, then removes it from PENDING_LAYOUT and updates registry E-Q5)
- postprocess/tests matplotlib guard: patch ready (postprocess_optional_matplotlib.patch), not applied (outside this track)
- Licence decision for release_licensing.pending files and the root NOTICE update: user/parent decision; NOTICE.patch is a draft
- Text writes without explicit encoding in other tracks' files (ies134/legacy.py:37, ies134/doctor.py:150, evaluator/ies134eval/run_eval.py:558, postprocess/scripts/dump_pdf_vectors.py:63)
- Windows still untested; docs/evidence report copies; nested research/.gitignore left for the parent to accept or move into the root .gitignore