<!-- saved by parent -->

release_hygiene, round 1 (2026-10-26). Track: release. Nothing was committed or pushed (the parent commits).

Full report: <ROOT>/design_claude_2026-10-25/experiments/release_hygiene/release_hygiene.report.txt
(patches, logs and tools in the same directory)

RESULT
- Every INTEGRATION and every IESCORE/OCTAVE finding of the last review is fixed in this track's files.
  - Exception: scan/ref_slot.sh is outside this track. Another track has since fixed its nproc rule; the slot-token part is left as a patch.
- The repository is release-ready in structure:
  - explicit UTF-8 everywhere in this track, with LF for generated outputs;
  - one licensing manifest (RELEASE_LICENSING.yaml) plus a public-release simulation: 0 failures, 0 errors;
  - skip guards for vsi2019 and postprocess;
  - strict Demo lookup;
  - GitHub Actions CI (ubuntu, windows and macOS pure-Python jobs, an Octave job and a release job; actionlint passes);
  - redacted report copies in docs/evidence;
  - refreshed README and NOTICE.
- Tests on the final state are green: locally, pip-only, on compute-host with Octave, and in the public-release simulation (local and compute-host).
- Windows is covered by the CI matrix but has not run yet (the parent pushes).

DISCLOSURE (holdout hygiene)
- While checking for holdout leaks, I printed the key structure of research/rqa/split_D-H2000.json. The output preview included an excerpt of its row index: 48 unlabelled split timestamps, some of them holdout stamps. The salt was not shown.
- The excerpt is now in this session's transcript and in the harness file <AGENT_STATE> I did not delete harness files.
- No further detail is given here on purpose, because this text may be copied into docs/evidence.
- Parent: make sure the research agents' deny rules and the preflight leak scan cover this session's directory under ~/.claude/projects (already a runner-track finding), or decide whether more is needed.
- All later checks printed counts only. Leak scan over the 515 git-visible files:
  - the salt is in 0 files;
  - holdout timestamps are in 0 files of this track;
  - one new file of the xval track contains 1 holdout timestamp: docs/dataset/tables/annual_summary.csv (untracked). Decide before committing it.

FIXES
- I1, default Demo lookup:
  - cases/legacy_abc1.yaml demo_dir is now [${IES134_DEMO_DIR}, legacy/demo_mef].
  - The ../Demo and ~/code copies are now demo_dir_fallbacks, tried only with IES134_DEMO_FALLBACKS=1 or --demo-fallbacks.
  - A set IES134_DEMO_DIR is strict: a wrong value is reported, not replaced.
  - ies134/config.py resolve_demo_dir does this; doctor shows the source. Tests added.
- I2, licence status of the reference snapshots:
  - RELEASE_LICENSING.yaml is now the single source; registry release_licensing only points to it.
  - validate_cases.check_release_manifest checks it.
  - With --check-paths, repo: evidence inside a removable item is a warning, not an error.
  - T3-L-LINE is "not evaluated" when Table B1 is absent (it used to crash).
- I3, encoding: ies134/legacy.py run.json, doctor, evaluate, report and papertarget, evaluator run_eval.py:558 and :36, and the postprocess writers now write UTF-8 + LF.
  - The helpers are ies134/textio.py and postprocess/ies134post/textio.py.
  - The CLI escapes characters that a Windows pipe code page cannot print, instead of crashing.
- I4, registry argv: the first positional token is the command wherever it stands, and `validate` = `all`, so `registry --check-paths validate` now exits 0.
  - The rule lives in validate_cases.default_command and an identical copy in ies134/cli.py; a test compares them.
  - A delegate that raises FileNotFoundError now gives a one-line message and exit code 2.
- O1, identity format: the registry derived/legacy-inject template is now derived/legacy-inject/{ts}/{wtpv}/{q_rule}@{rows_sha12}, the iescore 0.3.0 format.
  - The 2026-10-25 scan records map one to one onto it.
  - A test builds an iescore identity from synthetic rows and matches it. Registry is now 2.1.2.
- O2, iescore licence: iescore/LICENSE added (tested identical to the root LICENSE). A wheel carries LICENSE and NOTICE (checked).
- O3, repository detection:
  - iescore pathutil.repo_root() uses this package's own checkout, else $AI4R_REPO; both are validated and cached.
  - evaladapter (gates, shared engine, evaluator) and ies134.default_legacy_dir use it, never guessing next to site-packages.
  - Test: a planted cases/validate_cases.py next to an installed copy is not executed.
- O4, ref-v1 slot token:
  - An inherited AI4R_SLOT_HELD serves one claimant at a time (lock on slot_<n>.nested), and only while slot n is really held.
  - A stale token makes the claimant hold slot n itself; parallel launches take their own slots.
  - max_jobs() now uses the jobrun.sh rule. Tests added.
- O5, progress files after a kill:
  - _append_line terminates a line cut by a kill before appending (TIMEOUT record, census EXIT line).
  - The progress reader skips corrupt lines and keeps a complete record that only lost its newline.
  - The resume check is line-anchored. Tested with a stand-in Octave killed mid-line.
- O6, test isolation: an autouse fixture in the ref_v1 tests unsets AI4R_SLOT_HELD.
- O7, scan/ref_slot.sh (not this track):
  - Another track fixed nproc. One difference remains: a non-numeric AI4R_MAX_JOBS falls back to the CPU rule instead of 12.
  - scan_ref_slot.patch adds the single-claimant token rule in bash.
  - Tested on compute-host: the parent holds slot 1; of 3 children one rides on slot 1 and the others get 2 and 3; a 4th waits. A stale token gives slots 2, 1, 3.

RELEASE ITEMS
1. UTF-8: 104 call sites in 31 files of this track, found and fixed with an AST scanner and fixer. csv readers use newline=""; subprocess decoding uses errors="replace".
   - The frozen vsi2019 scripts were left unchanged: they write ASCII JSON.
   - encoding_scan_methods.patch covers 27 files in scan/ and methods/ies134_vsi. ies134/research, providers and scan/rqa_final_eval.py are in progress by the runner track; run enc_fix.py on them later.
2. RELEASE_LICENSING.yaml has 12 items, each with terms, decision, removable flag and what changes when removed.
   - All are removable except ref_v1_engine.m (undecided; options recorded).
   - Removals only skip tests: cases/tests use an invented stand-in when the R1 snapshot is gone; the case-9 and R1 tests skip.
   - cases/public_release_sim.py copies the git tree, deletes the removable items, clears the data variables and runs the suite. It also checks 4 entry points for exit code and no traceback.
   - NOTICE is rewritten from the manifest; registry E-Q5 is marked achieved.
3. Skip guards: vsi2019 find_xlsx/require_xlsx plus a conftest skip without the Mendeley data or openpyxl. The drivers.py change in the old patch (DEV-A0P-03) was NOT applied: no deviation ID or frozen result changed. postprocess tests skip without matplotlib.
4. Demo lookup: see I1.
5. .github/workflows/ci.yml and ci-requirements.txt:
   - python job on ubuntu, windows and macOS, Python 3.11, pip cache, -m "not slow and not server";
   - octave job with apt Octave and pip matpower 8.1;
   - public-release job;
   - 15-minute limit per job. Markers slow and server registered; actionlint 1.7.12 exit 0; a test guards the workflow structure.
6. docs/evidence/copy_reports.py copied 23 build_*, fix_* and release_* reports, redacting paths to <ROOT>, <HOME> and <TMP>. 9 existing copies were redacted too.
   - report_mirrors accept redacted copies (same_report_copy).
   - harden_runner and xval_dataset had no reports yet; re-run the script later.
7. README: CI badge placeholder; status table (iescore LICENSE and AI4R_REPO, CI row with Windows = CI-tested once CI passes, licence-boundary row); pip-only quick start now runs the whole suite; Windows section; data-location rules; licence section.

TESTS
- Local, macOS, Python 3.9:
  - release tree (HEAD + this track; other tracks' in-progress edits reverted): 559 passed, 50 skipped, 0 failed;
  - live tree (all tracks' current edits): 580 passed, 46 skipped, 0 failed.
- Pip-only venv (numpy, scipy, pyyaml, pytest only): 453 passed, 128 skipped.
- compute-host (Python 3.11.17, Octave 10.3, jobrun slot, own TMPDIR, BLAS 1 thread):
  - release tree: 589 passed, 15 skipped, 0 failed in 122 s (rsync --checksum dry run 0 differences; holdout file not on the server);
  - live tree, earlier snapshot: 2 failures, both in the runner track's test_rqa.py bwrap tests.
- Public-release simulation, all with 0 failed and 0 errors, 11 of 11 items removed, 4 of 4 entry points correct:
  - local release tree: 403 passed, 204 skipped;
  - local live tree: 417 passed, 207 skipped;
  - compute-host: 406 passed, 198 skipped.
- `registry --check-paths`: OK, exit code 0.

RISKS / FOR THE PARENT
- CI has not run yet. The Octave job uses Ubuntu's apt Octave 8.4; two R1 comparisons were recorded on 10.3 and may differ at round-off. If so, mark them as server tests or use Octave 10 from conda-forge.
- Patches to apply (outside this track): scan_ref_slot.patch and encoding_scan_methods.patch.
- User decisions: the undecided manifest items, ref_v1_engine.m in particular.
- New directories need manifest entries: docs/dataset (xval), research/harden_* and research/dryrun_r3_20261026 (runner).
- docs/design still has one absolute path; it is not this track's file.
- Clean-up: the compute-host work/release_hygiene directory and the local scratch are deleted; gpu-host was not used.

## Tests

Local, macOS, Python 3.9.12:
- release tree (HEAD plus this track; the other tracks' in-progress edits reverted): 559 passed, 50 skipped, 0 failed;
- live tree (all tracks' current edits): 580 passed, 46 skipped, 0 failed.

Local pip-only venv (numpy, scipy, pyyaml, pytest only): 453 passed, 128 skipped, 0 failed.

compute-host (ai4r-ies-core, Python 3.11.17, GNU Octave 10.3.0; jobrun slot, own TMPDIR, BLAS 1 thread):
- release tree: 589 passed, 15 skipped, 0 failed in 122 s. The rsync --checksum dry run showed 0 differences, and the holdout split file was not on the server.
- live tree (earlier snapshot): 601 passed, 16 skipped, 2 failed. Both failures are in the runner track's ies134/research/tests/test_rqa.py bwrap tests.

Public-release simulation (cases/public_release_sim.py): PASS everywhere, 0 failed and 0 errors. 11 of 11 removable items were removed, and 4 of 4 entry points gave the right exit code with no traceback.
- local release tree: 403 passed, 204 skipped;
- local live tree: 417 passed, 207 skipped;
- compute-host: 406 passed, 198 skipped.

Other checks:
- `python -m ies134 registry --check-paths --engine builtin`: OK, exit code 0.
- actionlint 1.7.12 on .github/workflows/ci.yml: exit 0; yaml.safe_load: OK.
- iescore wheel build: contains LICENSE and NOTICE in dist-info.
- Bash slot-token patch: concurrency tested on compute-host.

GitHub Actions CI has not run yet; the parent pushes.

## Not fixed

- scan/ref_slot.sh is outside this track. Another track fixed its nproc rule; its AI4R_SLOT_HELD bypass remains, and scan_ref_slot.patch (tested on compute-host) is ready for the parent.
- Encoding in other tracks' files: encoding_scan_methods.patch covers scan/ and methods/ies134_vsi (27 files). ies134/research, providers/adapters.py and scan/rqa_final_eval.py are being edited by the runner track; run enc_fix.py after it lands.
- The frozen methods/vsi2019 scripts were deliberately not edited. They write ASCII-only JSON.
- GitHub Actions CI has not run yet; Windows counts as CI-tested only after the first green run. The Octave job uses apt Octave 8.4, while the R1 comparisons were recorded on Octave 10.3.
- Licence decisions for the undecided manifest items (ref_v1_engine.m in particular) are the user's.
- New directories from other tracks still need manifest entries: docs/dataset (xval), research/harden_* and research/dryrun_r3_20261026.
- docs/dataset/tables/annual_summary.csv (xval track) contains one RQ-A holdout timestamp.
- Holdout hygiene: an excerpt of 48 unlabelled split timestamps from research/rqa/split_D-H2000.json (some of them holdout) was printed into this session's transcript and the tool-results file btnb0gmiu.txt. The salt was not exposed. The parent should check that the deny rules cover this session directory.
- docs/design/A1_Pro逐条裁决表.md (not this track) still has one absolute local path; research/.gitignore (runner track) is still a nested ignore file.