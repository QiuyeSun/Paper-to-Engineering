<!-- saved by parent -->

release_hygiene, round 2 (2026-10-26). Track: release. Nothing was committed or pushed (the parent commits).

Repository: <ROOT>/ai4r-ies134
Report dir: <ROOT>/design_claude_2026-10-25/experiments/release_hygiene/
  - this file, release_hygiene_r2.report.txt (round 1: release_hygiene.report.txt, unchanged);
  - scan_ref_slot.patch (revised) and slot_patch_check.sh (its Linux check);
  - encoding_scan_methods.patch (now applied), enc_scan.py and enc_fix.py;
  - efts_r2/ (compute-host logs) and local_r2/ (local simulation summary, Windows collection emulation, counts-only leak
    scan script).

RESULT
- All 8 findings of the re-review are fixed or answered. Two parts need the parent; the reasons are under each
  finding:
  - the remaining encodings in the runner track's files (the runner track was editing them during this round);
  - applying the bash slot patch to scan/ref_slot.sh.
- Tests on the final tree, all with 0 failures and 0 errors:
  - local suite;
  - pip-only suite;
  - compute-host with Octave 10.3;
  - public-release simulation (local and compute-host);
  - a Windows collection emulation;
  - the bash slot check on compute-host (5 of 5 scenarios).
  Numbers are under TESTS.
- Windows CI has still not run. The README says so: Windows becomes CI-tested only when the first windows-latest run
  passes.

FINDINGS AND FIXES

R2-1 (medium) The Windows CI leg would fail at collection (signal.SIGHUP), and some research tests call bash
     without a guard.
   - providers/tests/test_providers.py: the parameter list is now
     [getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, n)].
   - ies134/research/tests/test_protocol.py:
     - new HAVE_BASH = os.name != "nt" and shutil.which("bash"), and a needs_bash marker;
     - test_matpower_probe_never_imports_from_the_session_cwd: @needs_bash;
     - test_ref_slot_host_count_uses_getconf_like_jobrun: needs bash and getconf;
     - test_run_script_final_tree_and_caps, test_jobrun_shell_syntax and
       test_kill_jobs_script_sweeps_environment_and_cwd: only their `bash -n` line is conditional, so their static
       checks still run on Windows.
     - test_sync_verifies_remote_manifest does not call bash: the bash at old line 158 belongs to the
       _local_remote helper, whose three callers already skip on Windows.
     - The runner track, editing the same file at the same time, already uses HAVE_BASH/needs_bash in its new tests.
   - adapters/octave/ref_v1/tests/test_refv1_gate.py: the two bash tests also skip when os.name == "nt". Git's
     usr/bin can provide split, xargs and bash, but CreateProcess would start System32\bash.exe (WSL).
   - A collection emulation of Windows runs on macOS: the POSIX-only names in signal and os are deleted, and fcntl,
     resource, pwd, grp, termios and pty are blocked, before pytest collects. Result: 636 tests collected, 0
     errors. Before the fix: a collection ERROR in providers/tests/test_providers.py. The script is
     local_r2/winsim_collect.py.
   - Correction of round 1: the round-1 report said the runner-track tests "carry POSIX skips". That was not
     accurate for these tests.

R2-2 (medium) Holdout hygiene: per-timestamp rows in docs/dataset/tables/*.csv (xval track).
   - Counts-only rescan over all git-visible files, docs/evidence copies included: 526 files, and 544 at the final
     re-check with the same result. Only counts were printed, never a timestamp or the salt:
     - salt: 0 files;
     - RQ-A holdout timestamps: 4 files, all in docs/dataset/tables/. Distinct holdout timestamps per file, and the
       number expected by chance (the holdout is 1,000 of 35,040 slots):
       - annual_summary.csv: 1 of 24 timestamps (0.7 expected);
       - xval_corrected_default.csv: 2 of 14 (0.4 expected);
       - xval_corrected_tight.csv: 1 of 18 (0.5 expected);
       - xval_legacy_default.csv: 2 of 12 (0.3 expected).
     - The reviewer's 18 counts occurrences, not distinct timestamps.
     - Together: 6 distinct-per-file hits where about 1.9 are expected by chance. These tables list the hardest
       or most deviating states, and the holdout seems to over-represent such states. No file reaches the
       harness's own leak criterion (>= 25 holdout timestamps and >= 25 % of the file's timestamps).
   - Parent: do not commit docs/dataset/tables/*.csv until the xval track drops or aggregates the per-timestamp
     rows, or you judge the holdout unaffected.
   - RELEASE_LICENSING.yaml: new item ies134-2019-dataset-card (docs/dataset/, decision undecided, removable;
     documentation only, nothing reads it). NOTICE names it.
   - New test cases/tests/test_repo_layout.py::test_no_holdout_secret_in_repository_files:
     - checks every git-visible file;
     - fails on the salt (full value or its 16-hex-digit prefix);
     - fails on a holdout-enriched file, using the criterion of the RQ-A spec;
     - reads the protocol file only where it exists (the design machine; git-ignored, never on a server), so it
       skips in CI and on the servers;
     - its message names files and counts only, and the timestamps and the salt never leave the helper.
   - Runner preflight leak scan, checked in ies134/research/cli.py:
     - docs/ is not in the RQ-A spec's candidate.copy_repo, so in the allow-list sandbox docs/dataset is not
       readable at all;
     - in read policies without an enumerable scope, the local scan roots include the whole repository (REPO_DIR);
     - on the servers the scan covers the whole home.
     So docs/dataset is already in scope. I did not edit the runner's files for it: the runner track was editing
     them during this round.

R2-3 (low) The Claude project directory leaked the user name; the public copy named the tool-results file.
   - cases/validate_cases.py LOCAL_PATH_REDACTIONS, two new rules:
     - any path below ~/.claude/projects, ~/.codex/sessions or ~/.codex/archived_sessions becomes <AGENT_STATE>
       (absolute, ~ or <HOME> form). The bare directory names stay readable (deny-path lists);
     - "-Users-<name>" and "-home-<name>" become "-<HOME>".
   - Re-ran docs/evidence/copy_reports.py. The public copy of the round-1 report now reads "<AGENT_STATE>" where the
     path stood: no user name and no file name. The design-tree report keeps the pointer.
   - `copy_reports.py --check`: rc 0. A test covers both rules and their idempotence.

R2-4 (low) The README claimed UTF-8/LF everywhere.
   - README CLI row narrowed to what holds:
     - UTF-8 in the CLI, registry, evaluator, postprocess, iescore and ref-v1 code;
     - byte-identical outputs for the ies134 commands, the registry and postprocess (LF, and CRLF rows from
       Python's csv module on every platform: all csv outputs are opened with newline="");
     - iescore and run-ref outputs use the platform's line ends;
     - explicit encodings are still missing in the research harness and in the frozen vsi2019 scripts.
   - encoding_scan_methods.patch applied: 27 files in scan/ and methods/ies134_vsi/, encoding-only, all compile.
     None of these files had other edits. Their hashes appear only in the historical candidate manifests of
     research/dryrun_*. The xval dataset hashes iescore, ref_v1 *.m and scan/xval_2019 only, so this patch does
     not touch them.
   - Not done: enc_fix.py on ies134/research (151 sites), providers (15) and scan/rqa_final_eval.py (8). The runner
     track was editing exactly these files during this round. Run this when it lands:
       python enc_fix.py FILE...
   - methods/vsi2019 (23 sites) is frozen; the tests do not run those scripts.
   - Remaining AST scan: 210 sites. Besides the above, 13 are false positives (binary Image/pymupdf/tarfile opens,
     including the copied srv.py in the dry-run records).

R2-5 (low) iescore honoured $AI4R_LEGACY_DIR without an opt-in.
   - iescore/iescore/ies134.py default_legacy_dir():
     - $IES134_DEMO_DIR (when set, the only candidate), else <repo>/legacy/demo_mef;
     - the deprecated alias only with IES134_DEMO_FALLBACKS=1, only after legacy/demo_mef, with a
       DeprecationWarning;
     - without the opt-in the alias is ignored, and the FileNotFoundError says so.
   - LEGACY_ENV = ("IES134_DEMO_DIR",). iescore/README.md updated.
   - Test test_default_legacy_dir_follows_the_shared_convention.
   - Provenance note: iescore/iescore/ies134.py is among the files whose sha256 the xval dataset manifest records.
     This change touches only the Demo lookup, not the solver. A recorded hash refers to the version used when the
     dataset was built.

R2-6 (low) refv1 slot token: a stale token n > N, and a claim that could not be passed down.
   - ies134/refv1.py Slot (same files and flock as before):
     - AI4R_SLOT_HELD=<n> plus a new AI4R_SLOT_LEVEL=<k>, default 1. The claim lock is slot_<n>.nested for k = 1
       (unchanged name) and slot_<n>.nested<k> for k > 1;
     - genuine token (slot_n held): the one claimant per level rides on it, also when n > N;
     - stale token with n <= N: the claimant holds slot n;
     - stale token with n > N: dropped, and a pool slot is taken, so the pool never exceeds N;
     - env() hands level k+1 to a claimant's children and level 1 to a fresh holder's, so exactly one descendant
       per level can reuse the slot.
     This also fixes a case the reviewer did not name: the round-1 stale-token claimant kept slot_n.nested, so its
     own child could not ride.
   - Test test_slot_token_outside_the_pool_and_claim_handed_down_one_level:
     - stale out of the pool; genuine out of the pool;
     - holder -> rider -> child, with a sibling and a second child taking their own slots;
     - a stale token at level 2.
     The conftest also unsets AI4R_SLOT_LEVEL.
   - scan_ref_slot.patch (revised, against scan/ref_slot.sh sha256 d9c4bd51...; git apply --check clean) has the
     same rule in bash:
     - the claim stays on fd 8 for the shell's lifetime;
     - children inherit fd 8 harmlessly, because they claim level k+1, a different file;
     - fresh slots export AI4R_SLOT_LEVEL=1.
   - slot_patch_check.sh on compute-host (pool of 3), all PASS (efts_r2/slot_patch_check.log):
     - A: holder 1/1 -> bash rider 1/2 -> refv1 driver rides at level 2; its second Slot takes slot 2;
     - B: four parallel children under one holder give 1/2, 2/1, 3/1 and a timeout (rc 124);
     - C: a stale token 2 is held at level 2, and its refv1 child rides;
     - D: a stale token 7 gives slot 1, and slot_7 stays free;
     - E: a refv1 holder's bash child rides at level 2.
   - The patch is NOT applied: scan/ref_slot.sh is another track's file, and the finding asked for the patch to be
     fixed. The README states that the bash helper does not follow the rule yet.

R2-7 (low) Nothing enforced that research records and docs/dataset have a manifest item.
   - test_release_manifest_covers_the_licence_boundary has a new coverage rule: every git-visible research/<dir>/
     (except templates/ and rqa/) and docs/dataset/ must be covered by a RELEASE_LICENSING.yaml item. The rule
     itself is tested (test_record_directory_coverage_rule).
   - New item dryrun-record-r3-20261026. Its "what" notes the absolute local paths in logs/final_eval.json,
     logs/final_tree.json and report/report.json. Those are runner-track records; I did not redact them.
   - The rule worked at once: during this round the runner track started research/dryrun_r4_20261026/, the test
     failed, and the record got its own item (dryrun-record-r4-20261026, undecided, removable).
   - The manifest has 15 items, 14 removable. NOTICE names them all.

R2-8 (low) Under --check-paths, a missing removable file was only a warning, even in the private repository.
   - Explicit public-release mode: validate_cases.public_release_mode(). It is on with any one of:
     - the flag `registry --public-release`;
     - $AI4R_PUBLIC_RELEASE=1;
     - `release_tree: public` in RELEASE_LICENSING.yaml.
   - The repository manifest says `release_tree: private`. cases/public_release_sim.py writes `release_tree: public`
     into its copy (mark_public_tree), which is what a real public tree carries. It also clears AI4R_PUBLIC_RELEASE,
     so the simulation tests the marker. The CI public-release job runs the simulation.
   - Only in public mode is a missing removable item (check_release_manifest) or a missing repo: path inside one
     (reports and card evidence) a warning. Otherwise it is an error that names the opt-in.
   - Checked on a built public tree:
     - with the marker: registry OK, 13 warnings;
     - marker set back to private: errors for every removed item;
     - private plus --public-release, or AI4R_PUBLIC_RELEASE=1: OK again.
   - New option `public_release_sim.py --tree-only --workdir DIR` builds the public tree without tests.
   - Tests: test_release_manifest_checks_and_removed_evidence_is_a_warning_only_in_a_public_tree and
     test_registry_cli_public_release_flag.
   - Registry v2.1.3:
     - header note and E-Q5 policy_status;
     - reports harden_runner, xval_dataset and release_hygiene_r2 with redacted repository copies (report_mirrors).

ALSO UPDATED
- README:
  - status heading round 2; iescore Demo rule; Registry v2.1.3; CLI UTF-8 sentence;
  - CI row: Windows not yet run, POSIX-only tests skip there, collection emulation;
  - licence-boundary row (coverage rule, release_tree);
  - pip-only count; simulation numbers and the public/private rule; licence list (docs/dataset);
  - slot rule, stating that the bash helper does not follow it yet.
- ies134/README.md registry row. NOTICE (dryrun_r3, dryrun_r4, docs/dataset).
- docs/evidence/experiments: copies of harden_runner.report.txt, xval_dataset.report.txt and this report;
  everything re-copied with the new redaction.
- .github/workflows/ci.yml is unchanged. It does not need changes: the simulation sets the public mode itself, and
  the private registry step needs every manifest item present.

FILES CHANGED IN ROUND 2
- This track: cases/validate_cases.py, cases/public_release_sim.py, cases/registry.yaml,
  cases/tests/test_validate_cases.py, cases/tests/test_repo_layout.py, RELEASE_LICENSING.yaml, NOTICE, README.md,
  ies134/README.md, ies134/refv1.py, adapters/octave/ref_v1/tests/{conftest.py,test_refv1_driver.py,
  test_refv1_gate.py}, iescore/iescore/ies134.py, iescore/README.md, iescore/tests/test_iescore_ies134.py,
  docs/evidence/experiments/** (copies).
- Other tracks' files, edited because a round-2 finding named them:
  - providers/tests/test_providers.py (1 parameter list);
  - ies134/research/tests/test_protocol.py (bash guards);
  - the 27 files of encoding_scan_methods.patch in scan/ and methods/ies134_vsi/ (encoding only).

TESTS
- Local, macOS, Python 3.9.12, live tree (every track's current edits), last run after every change of this round:
  590 passed, 47 skipped, 0 failed.
- Local pip-only (fresh venv with numpy, scipy, pyyaml and pytest only; Python 3.9): 484 passed, 125 skipped,
  0 failed.
- compute-host (ai4r-ies-core, Python 3.11.17, GNU Octave 10.3.0):
  - setup: jobrun.sh slot, own TMPDIR, BLAS 1 thread, timeout 1500 s; synced with rsync -a --checksum (533 files,
    dry run 0 differences, the holdout split file absent);
  - suite: 615 passed, 17 skipped, 0 failed, 138 s.
- Public-release simulation (copy marked public, 4 of 4 entry points ok):
  - local, after the dryrun_r4 item (14 of 14 removable items removed): 428 passed, 209 skipped, 0 failed,
    0 errors;
  - compute-host, before that item existed (13 of 13 removed): 430 passed, 202 skipped, 0 failed, 0 errors.
- Windows collection emulation: 636 collected, 0 errors.
- `python -m ies134 registry --check-paths --engine builtin`: OK, 0 warnings.
- docs/evidence/copy_reports.py --check: rc 0.
- Leak scan: counts as in R2-2.
- Logs:
  - efts_r2/suite.log, efts_r2/sim.log, efts_r2/sim_efts.json, efts_r2/slot_patch_check.log;
  - local_r2/sim_live.json.

FOR THE PARENT
- Commit docs/dataset/ (at least its README and schema), research/dryrun_r3_20261026/ and
  research/dryrun_r4_20261026/ together with this RELEASE_LICENSING.yaml, or drop their items. In the private tree
  a manifest item whose path is missing is now a registry error, so the CI step "Registry, gates and licensing
  manifest" would fail.
- Hold docs/dataset/tables/*.csv until the holdout decision (R2-2). Run test_no_holdout_secret_in_repository_files
  and the counts-only scan (local_r2/leak_counts.py REPO) just before committing.
- After the runner track lands: run enc_fix.py on ies134/research/*.py, ies134/research/tests/*.py,
  providers/*.py, providers/tests/*.py and scan/rqa_final_eval.py. Then run the suite.
- Apply scan_ref_slot.patch when scan/ref_slot.sh is free. Then delete the README sentence saying the bash helper
  does not follow the rule yet.
- Push and look at the windows-latest leg before calling Windows CI-tested. The Octave-job risk from round 1
  (apt Octave 8.4 against the 10.3 R1 numbers) still stands.
- research/dryrun_r3_20261026 holds absolute local paths (runner track). docs/design/A1_Pro逐条裁决表.md still has
  one (not this track).

CLEAN-UP
- compute-host: work/release_hygiene_r2 deleted after copying the logs. gpu-host was not used.
- Local scratch deleted: simulation copies, the pip-only venv, the patch trees and the emulation copy. The kept
  scripts are in local_r2/. Two items in the session scratch directory predate this round and were left alone:
  rv/ and h2_probe.py.

## Tests

Local macOS Python 3.9.12, live tree: 590 passed, 47 skipped, 0 failed. Local pip-only venv (numpy, scipy, pyyaml, pytest): 484 passed, 125 skipped, 0 failed. compute-host (ai4r-ies-core, Python 3.11.17, GNU Octave 10.3.0; jobrun slot, own TMPDIR, BLAS 1, rsync --checksum with 533 files, 0 differences, holdout split absent): 615 passed, 17 skipped, 0 failed, 138 s. Public-release simulation (copy marked release_tree: public, 4 of 4 entry points ok): local 428 passed, 209 skipped, 0 failed, 0 errors (14 of 14 removable items removed); compute-host 430 passed, 202 skipped, 0 failed, 0 errors (13 of 13; run before the dryrun_r4 item existed). Windows collection emulation (POSIX-only names removed): 636 collected, 0 errors. Bash slot patch check on compute-host: 5 of 5 scenarios PASS. registry --check-paths: OK, 0 warnings. copy_reports.py --check: rc 0. Counts-only leak scan: salt in 0 files; holdout timestamps in 4 docs/dataset/tables/*.csv files (6 distinct-per-file hits where about 1.9 are expected by chance; no file meets the harness leak criterion).

## Not fixed

- Explicit encodings in the runner track's files (ies134/research 151 sites, providers 15, scan/rqa_final_eval.py 8): not applied because the runner track was editing these files during this round; run enc_fix.py on them after it lands
- scan_ref_slot.patch is revised and verified but not applied to scan/ref_slot.sh (another track's file); the README states that the bash helper does not follow the rule yet
- The holdout decision for docs/dataset/tables/*.csv (xval track) is the parent's: do not commit these files until the per-timestamp rows are dropped or aggregated, or the holdout is judged unaffected
- Windows CI has not run yet (the parent pushes); Windows is not called CI-tested until the windows-latest leg passes
- docs/dataset/, research/dryrun_r3_20261026/ and research/dryrun_r4_20261026/ must be committed together with the manifest (or their items dropped); otherwise the private-mode registry step errors
- Absolute local paths in the research/dryrun_r3 records (runner track) and in docs/design/A1_Pro逐条裁决表.md are not redacted
- The frozen methods/vsi2019 scripts (23 sites) are left without explicit encodings (frozen hashes; the tests do not run them)