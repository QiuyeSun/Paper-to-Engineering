<!-- saved by parent -->

fix_runner, round 2 (2026-10-26). All eleven findings of the second re-review are fixed and verified on the code as delivered. Nothing is committed or pushed; the parent commits. The Codex research run itself was not launched.

0. OUTCOME
- Findings: all 11 fixed (2 high, 3 medium, 6 low). Section 1 maps each finding to its fix and its evidence.
- The holdout is now drawn with a secret 256-bit salt (D-H2000 v2). It is published as a commitment now and revealed after the run. DEV, REG30 and smoke40 are byte-identical to v1. The v1 holdout was never evaluated.
- The final evaluation now ships only the frozen paths plus the declared edit zone. Candidate code runs only in separate solve-only processes. Every output the harness accepts is hash-checked after the step's leftover jobs are killed.
- Tests:
  - Mac, root `python3 -m pytest -q`: 551 passed, 44 skipped.
  - compute-host, full suite on the delivered code: 575 passed, 15 skipped. This includes the Linux-only jobrun tests and the real /proc kill test.
  - Runner tests: 116 (ies134/research/tests and providers/tests).
- Evidence on the delivered code. Every code file equals code_freeze_sha256.txt; the evaluator sha256 is 9703099733729bdf... in every run's metrics. [R]
  - Real Codex dry run research/dryrun_r2_20261026 (gpt-6.1-sol, effort low; `.git`, research/rqa, research/*/contract, research/*/logs, scan/rqa_split.py and the evidence tree denied):
    - COMPLETED | PASS | SUPPORTED, agent 84.5 s, 11 commands, 0 nonzero exits;
    - 365,207 tokens, 341,120 of them cached; plan window 19% -> 20%;
    - final tree 59 files, 115 candidate files not shipped; every protocol check ok.
  - Mock-agent harness run of the RQ-A spec on both servers (runs_r2/smoke_r2_20261026; smoke40+reg30 from the DEV view):
    - COMPLETED | PASS | NO_ADVANTAGE, final-eval phase 19.7 s, every protocol check ok;
    - the planted ies134eval/, ref_v1_engine.m and norm.m were not shipped;
    - every detached server process was killed at the freeze;
    - the local detached process was killed when the session ended.
  - Mock dry run of the legacy-chain spec (runs_r2/mockdry_r2_20261026): COMPLETED | PASS | SUPPORTED. The agent planted a shadow ies134eval/; its own server evaluate failed because of it, while the final evaluation from the restricted tree passed.
  - Direct smoke runs with M3 = a stand-in copy of the decoupled solver (direct_runs_r2/):
    - smoke40: compute-host 10.0 s, gpu-host 7.4 s;
    - smoke40 + reg30 + M3: 13.0 s and 9.2 s;
    - DEV 1,000 + reg30, five methods: 83.0 s and 35.9 s, with an identical solved/failed split on the two hosts.

1. ROUND-2 FINDINGS AND FIXES
HIGH-1: agent-written files sat on the final evaluation's code path.
- The final tree is built from an allow-list (cli._build_final_stage).
  - final_repo = the frozen paths, with expected hashes from contract/hashes.json at init, plus `frozen.final_tree_extra`, with expected hashes from the freeze. For RQ-A that is methods/rqa_m3.
  - final_protocol = contract/protocol.
  - The build happens in a fresh temporary directory: copy first, then hash and compare. Symlinks are never shipped. Everything else in the candidate copy is listed as `not_shipped`.
  - validate_spec requires each edit-zone entry to be at least two levels deep, so no top-level package can be added.
  - The same build is pushed to every server (manifest = stage manifest), used by local steps, re-verified after the evaluation and deleted (try/finally). finalize recomputes the expectation.
- rqa_final_eval.add_paths adds only repo/iescore and repo/evaluator, never the repository root.
- Octave workers start with cwd = a fresh empty temp dir.
- Final steps get PYTHONSAFEPATH=1, PYTHONNOUSERSITE=1 and PYTHONPATH = the final tree. The RQ-A evaluator runs with `python -I`, and its jobs inherit the isolation and use -B.
- Server watch lists (RQ-A) now include what every harness ssh session and the final evaluation execute besides the final tree: ~/.bashrc, ~/.profile, ~/.bash_profile, ~/.bash_login, ~/.ssh, ~/.local/lib, ~/.octaverc, and the conda env plus base bin/lib/etc/condabin. A change there voids the run (server_scope).
- Tests:
  - test_final_tree_ships_only_frozen_paths_and_edit_zone: a planted ies134eval/, ref_v1_engine.m, norm.m and a symlink are not shipped; a tampered frozen file is caught against the init hashes;
  - test_local_steps_run_on_the_final_tree, test_add_paths_never_puts_the_repository_root_first, test_octave_worker_starts_in_an_empty_cwd, test_spec_rejects_top_level_edit_zone. [F,R]
- Real runs: smoke_r2 shipped 152 files and left 94 unshipped; mockdry_r2 shipped 59 and left 116. [R]
- A new defect was found and fixed by the restricted tree:
  - `validate_cases.py build-report` reads scan/table_b1_ratings.csv, which was not frozen in spec_dryrun_legacy_chain or spec_template. The old full-copy tree hid this undeclared dependency.
  - The file is now a frozen path in both specs. runs_r2/mockdry_r2_undeclared_dep shows the failure. [R]

HIGH-2: the agent could rebuild the holdout.
- Salted holdout (scan/rqa_split.py v2):
  - key sha256("D-H2000|20261026|holdout|<salt>|<ts>"), salt from secrets.token_hex(32);
  - split sha256 9ef743961ea8619acf30322108bf5029ab4dd767f75c31f5961006d784bb1197;
  - salt commitment c87fbbebc0aeaea8787ddb2837dba9908958da626244f4f23508688701a5feb1 = sha256("D-H2000|salt|<salt>").
- Reproducibility:
  - built twice with `--salt-from`: byte-identical;
  - `verify` re-derives every part from the npz, the lists and the split's own salt: identical true;
  - DEV, REG30 and smoke40 are identical to v1, and DEV rows are identical;
  - 70 of 1,000 v1 holdout timestamps recur (77 expected by chance). [R]
- The DEV view (D-H2000_dev.json) carries only the parts, counts, rows, source, population and notes. There is no seed, selection, exclusions or holdout hash. test_dev_view_does_not_determine_the_holdout shows the public rule recovers the holdout only at chance level. [F]
- Commit-reveal:
  - research/rqa/split_D-H2000.json is listed in research/.gitignore;
  - the commitment lives in split_D-H2000.json.sha256 and the spec (data.split_sha256, data.holdout_salt_commitment, --expect-sha256);
  - backup (mode 600) in design_claude_2026-10-25/experiments/fix_runner/protocol_backup/;
  - the only two copies of the salted split are these. A search of the repository and the evidence tree confirms this, and the split has never been on a server. [R]
- deny_read: research/rqa, research/*/contract, research/*/logs, research/*/report, scan/rqa_split.py, .git and the evidence tree.
  - Glob patterns are expanded by the harness.
  - The contract/logs/report directories of every sibling run under the same root are denied automatically.
  - A deny entry that would contain candidate/ is dropped, and preflight FAILs on it.
- Preflight local check: with protocol.server_forbidden_names set, preflight fails while a copy of such a file lies outside the deny paths, or while .git is readable (test_deny_paths_sibling_runs_globs_and_local_copies). [F]
- Links:
  - servers.make_tar and sync refuse symbolic links (files and directories) and files with more than one hard link. Broker sync returns the error.
  - contract.hash_paths records links as "symlink:<sha256 of target text>" without following them.
  - Test: test_sync_and_broker_refuse_links. [F]
- Codex sandbox, checked with `codex sandbox` 0.164 [R]:
  - a denied file cannot be read directly (Operation not permitted) or through a symlink;
  - creating a hard link to it is refused.
- server_forbidden_names stays [split_D-H2000.json]. With the salt, rqa_split.py, heat503_timestamps.txt and D-H2000_dev.json do not reveal the holdout, so I did not add them; forbidding them would only block preflight on other tracks' copies.

MEDIUM: untrusted M3 inside the evaluator process; the cost criterion could be fooled.
- scan/rqa_final_eval.py now runs in three phases.
  - Phase 0 NETS (trusted): builds and stores only the ThermalNet data.
  - Phase 1 M3 (untrusted): solve-only jobs in fresh cwds with a run mark in the environment.
    - Afterwards the coordinator kills the recorded groups and every process carrying the mark (kill_untrusted).
    - It then re-hashes the code manifest, the inputs and the phase-0 outputs; a change aborts with no report (IntegrityError, exit != 0).
  - Phase 2 (trusted): M0/M1/M2/M2p and the gate evaluation of the M3 states.
    - The gate evaluation never imports candidate code and reads the input rows from the coordinator's memory.
    - It accepts only type-checked claims (_clean_claims).
- No method result exists on disk while M3 runs. Every job's outputs are hashed as it finishes and verified before combining.
- Job stderr goes to a file, because an inherited pipe let a leftover stall the coordinator for 300 s; found while testing. [R]
- Calls of DecoupledNewtonSolver.solve, solve_thermal, _hydraulic and _temperatures during an M3 solve are traced. Any call gives verdict CANDIDATE_INVALID (overall NOT_EVALUABLE, conclusion INCONCLUSIVE).
- SolveCounter now counts:
  - numpy/scipy solve, inv, pinv, lstsq, tensorsolve;
  - triangular, banded, LU and Cholesky solves;
  - sparse spsolve, splu/spilu().solve, factorized()(), inv;
  - cg, gmres, bicgstab, minres, lgmres, gcrotmk, qmr, tfqmr, lsqr and lsmr, also through scipy's private module paths.
  - Calls with fewer than 8 unknowns are small_solves; this keeps M2's Anderson least squares (at most 4 unknowns) out, so M2's count is unchanged at 31.66. Factorizations are counted separately.
- Cost per solve = max(instrumented, factorizations, self-reported). Disagreements are reported.
- Implausible counts (cost < max(1, Newton iterations)) block the cost criterion.
- The cost criterion is paired (see section 4, F1).
- A static scan of the candidate's sources (reference solver, evaluator internals, code loading, low-level LAPACK, process or file access) is reported in metrics and notes. It is not decisive.
- Tests: test_solve_counter_counts_all_solve_routines (inv@b, lstsq, scipy inv, lsqr, lsmr, the private linsolve.spsolve), test_python_methods_end_to_end_on_demo_rows (delegating candidate -> CANDIDATE_INVALID; garbled claims -> CRASH), test_run_phases_isolation_and_integrity (a candidate that tampers with the stored networks aborts the run; a detached process is killed), test_decision_rule, test_paired_cost_does_not_reward_failing_the_hard_cases. [F,R]
- Honest limit [S]: same-process instrumentation is evidence, not proof. A deliberately evasive candidate could hide solves or launder a copy of the reference solver (the stand-in candidate does exactly that; the static scan flags it). The candidate's sources are in the final tree for review.

MEDIUM: A5 failed open.
- finaleval collects outputs only after the group's leftover server jobs are stopped (kill_jobs final=True).
- These fail the step:
  - a fetch error;
  - a declared validation or metrics report that is missing or unreadable;
  - a fetched or local file whose sha256 differs from the step's `AI4R_SHA256 <hex> <path>` line.
- `verify_outputs: true` (set on all three RQ-A steps) also requires those declarations.
- combine:
  - judges A5 on {M1, M2, target} only; M0 and M2p are reported;
  - a missing secondary, a judged method missing on a host, n_common < n, or different evaluator, Octave-driver, gates, npz, code manifest, candidate or split on the two hosts gives A5_NOT_EVALUABLE (NOT_EVALUABLE, INCONCLUSIVE), never an unchanged ACCEPT;
  - a negative verdict stays negative, with a failing A5 check.
- Tests: test_fetch_errors_missing_reports_and_changed_outputs_fail_the_step and test_combine_cross_host (same, flip, missing, no M1, short, code mismatch, negative). [F]

MEDIUM: detached processes survived the freeze.
- jobrun.sh and the --no-jobrun path keep the <pgid>.pgid record while any member of the group lives.
- kill_jobs also sweeps the user's own processes (Linux /proc) whose environment carries AI4R_JOB_DIR or AI4R_RUN_OUT of the run, or whose cwd lies in the run's tree (final_* excluded at the freeze). final=True covers the final tree.
- Real servers (smoke_r2) [R]:
  - compute-host: the `nohup sleep 901` inside a job was terminated through its kept record, and the `setsid nohup sleep 900` was swept;
  - gpu-host: the setsid'd sleep was swept;
  - no `sleep 90x` was left on either host.
- Linux test: test_detached_processes_are_found_and_killed_on_linux, run on compute-host. [R]
- Local: every agent session gets AI4R_AGENT_RUN_MARK (the name avoids KEY/SECRET/TOKEN, which Codex strips).
  - Processes carrying it, or with a cwd in candidate/ and started during the session (Linux /proc; macOS ps -E and lsof), are killed whenever the session ends, also after a normal exit.
  - Test: test_detached_leftover_killed_after_a_normal_exit. smoke_r2 recorded leftover_processes_killed = 1. [R]
- A Linux subreaper was not used: the mark covers orphans, and a subreaper could not tell orphans from the broker's ssh children.

LOW findings:
- Holdout scan fail-open: a holdout_list error now gives ok None, so holdout_access is None, the run is flagged PROTOCOL_UNVERIFIED and gets NOT_EVALUATED (test_holdout_scan_error_is_unverified). [F]
- require_completed: set to false in the RQ-A spec, so the frozen candidate's verdict stands even at BUDGET_STOP. The task now tells the agent to finish 10 minutes before the freeze mark (@{agent_minutes}). The parent may flip it; the comment in the spec says how.
- reg30_check: no nanmax. A non-finite entry, a missing state or an unconverged REG30 row fails A5 (test_reg30_check_fails_closed_on_nonfinite_and_unconverged). [F]
- Windows local steps:
  - an argv list, or a string without shell syntax, runs without a shell; $VAR/${VAR} are expanded in Python and python/python3 becomes sys.executable;
  - shell syntax is refused on Windows with a clear error;
  - numpy is optional for `combine` (try-import) (test_local_argv_without_a_shell). [F]
- Evidence and code:
  - metrics.json records the sha256 of rqa_final_eval.py, rqa_heat_batch.m, the gates, the split, the npz, the code manifest and the candidate files;
  - all evidence runs above used the delivered code (code_freeze_sha256.txt);
  - dryrun_20261026 is relabelled in research/README.md as round-1 evidence.
- Hygiene: the gpu-host stray trees compute-hostode/ and gpu-host-tsode/ under work/fix_octave_ref/repo are gone (checked). The F6 split copies are still there; see section 6.

2. RQ-A PROTOCOL (ready; not launched)
- Spec research/templates/spec_rqa_heat_methods.yaml:
  - the header records the v2 split, commit-reveal and the honest limits;
  - data: split_sha256 9ef74396..., holdout_salt_commitment, split_version 2;
  - A3 adds CANDIDATE_INVALID, A5_NOT_EVALUABLE and the paired cost;
  - A4 defines a linear solve; A5 restricts the judged methods and adds code identity;
  - frozen.final_tree_extra [methods/rqa_m3];
  - final-eval commands use `python -I` and `verify_outputs: true`;
  - the conclusion map adds CANDIDATE_INVALID and A5_NOT_EVALUABLE -> INCONCLUSIVE; require_completed false;
  - the task tells the agent to put all helpers in methods/rqa_m3, run M3 solve-only, never call the decoupled solver, report flags["linear_solves"] honestly, and finish early.
- Templates: task_prompt.txt explains the final tree (@{final_extra}), the link refusal and the detached-job kills.
- research/rqa/README.md is rewritten: v2, commit-reveal, the phases and the timings below.
- Timings on the delivered code (direct, DEV 1,000 + reg30 = 1,028 timestamps, five methods incl. M3 copy):
  - compute-host 83.0 s (12 slots), gpu-host 35.9 s (24 slots);
  - the holdout final evaluation (1,030 timestamps) needs about 1.5 min per host against a 35-min window;
  - a 100x slower M3 adds about 3 min on compute-host.
- DEV results, identical classes to round 1:

  | Method | Failures | Notes |
  |---|---|---|
  | M0 | 90 | compute-host 47 flagged / 43 silent; gpu-host 48 / 42 (chaotic sub-classes) |
  | M1 | 1 | ALTERNATE_SOLUTION, 2019-03-01 08:15 |
  | M2 | 0 | mean 31.66 linear solves |
  | M2p | 1 | |
  | M3 copy | 1 | REG30 agreement 0.0 |

  The decision for the M3 copy is CANDIDATE_NO_GAIN (paired cost equal).

3. VERIFICATION SUMMARY
- Mac root suite: 551 passed, 44 skipped. Runner tests: 113 passed, 3 skipped (Linux-only).
- compute-host root suite: 575 passed, 15 skipped. The only runner skips are "not a git checkout" and "split file kept out of git".
- Harness runs on the delivered code: dryrun_r2_20261026 (real Codex), smoke_r2_20261026 and mockdry_r2_20261026 (mock, real servers); their statuses are in section 0.
- Servers after the runs: work/research is empty and no process of these runs is left.

4. NEW FINDINGS
- F1 (R): the cost criterion rewarded failing the hard cases.
  - Before the fix, the DEV run gave ADOPT_CANDIDATE for the M3 stand-in, a copy of the decoupled solver without the ladder.
  - It failed 2019-03-18 22:00, the one expensive timestamp (356 solves in M2), so its mean over its own converged solves was 31.34 < 31.66.
  - The cost criterion is now paired (rqa_final_eval.paired_cost: the timestamps both the target and M2 solve). The verdict is now CANDIDATE_NO_GAIN. Pre-registered in A3 before any M3 exists.
- F2 (R): a candidate's leftover process holding an inherited stderr pipe stalled the coordinator until the process exited (300 s in the test). Job stderr now goes to a file, and leftovers are killed after the phase.
- F3 (R): the restricted final tree exposed an undeclared dependency of the legacy-chain final evaluation (scan/table_b1_ratings.csv). Fixed in both dry-run specs (see HIGH-1).
- F4 (R): under `python -I`, the Mac's python3 uses the anaconda numpy 1.21.5 instead of the user-site numpy 2.0.2. Jobs therefore inherit the coordinator's isolation flags instead of always adding -I. The servers' conda envs are unaffected.
- F5 (R): the zsh `$h:code` pitfall (F7 of round 1) hit me again with rsync and scp.
  - I created and immediately deleted ROOT/compute-hostode and ROOT/gpu-host-tsode (copies of my filtered staging repo, without the split).
  - The final syncs used a bash script with literal "${H}:code/..." destinations.
- F6 (W): Claude Code's Read/Edit deny rules do not stop a bash `cat` outside its sandbox's read restrictions [S]. For studies with a secret holdout, prefer Codex; documented in providers/README.md.

5. HYGIENE
- Servers:
  - deleted ~/code/ai4r-ies134/work/fix_runner on both hosts (repo copy, runs, stand-in candidate, scripts);
  - every harness run used --cleanup-remote, so work/research is empty;
  - work/rqa_data/inputs_year.npz is kept on purpose (needed by the run, listed in the spec).
- Local:
  - scratchpad emptied (the 32 MB npz copy, staging repos, the b1/b2 split builds);
  - 14 stale ai4r_final_* stage dirs from early test runs removed; current tests leave none;
  - harness runs pruned and redacted; the mock runs were moved to design_claude_2026-10-25/experiments/fix_runner/runs_r2/.
- No secret in git: research/rqa/split_D-H2000.json is gitignored and was never committed.

6. OPEN ISSUES / PARENT ACTIONS
- Before preflight, delete the v1 split copies on both servers: ~/code/ai4r-ies134/work/fix_octave_ref/repo/research/rqa/split_D-H2000.json (and .sha256) on compute-host and on gpu-host.
  - Preflight fails while any file of that name exists there, even though v1 is harmless now.
  - Ask the other tracks to sync with --exclude 'split_D-H2000.json'.
- Commit:
  - do not `git add -f` research/rqa/split_D-H2000.json; commit its .sha256, D-H2000_dev.json, README.md and the lists;
  - commit research/dryrun_r2_20261026/ (416 KB, redacted) if dry-run evidence should stay in the repository;
  - after the RQ-A run is finalized, commit the split file with the report (reveal).
- Decision: require_completed false (recommended, set) or true. See the comment in the spec.
- Run: `python -m ies134.research init <id> --spec research/templates/spec_rqa_heat_methods.yaml`, then preflight, run, finalize. Preflight will also fail if .git is readable or if a local copy of the split lies outside research/rqa.
- Integration track: cases/registry.yaml was already updated for v2 by that session (split .sha256 as evidence path; salted selection), and the test_rqa layout entry was resolved. Recheck the data_ref text against research/rqa/README.md.
- The Claude Code broker route is still tested only with the mock agent [S].

## Tests

Mac, root `python3 -m pytest -q`: 551 passed, 44 skipped. Runner tests: 116 collected; 113 passed, 3 skipped (Linux-only). compute-host, full suite on the delivered code: 575 passed, 15 skipped; this includes the Linux jobrun tests and the real /proc detached-process kill test. Real-server evidence on the delivered code (all files equal code_freeze_sha256.txt): real Codex dry run dryrun_r2_20261026 COMPLETED/PASS/SUPPORTED; mock harness RQ-A smoke on both hosts (smoke_r2_20261026) COMPLETED/PASS/NO_ADVANTAGE with every protocol check ok; mock legacy-chain dry run COMPLETED/PASS/SUPPORTED. Direct evaluator runs: smoke40 took compute-host 10.0 s / gpu-host 7.4 s; DEV 1,000 + reg30 with five methods took 83.0 s / 35.9 s, with an identical solved/failed split on the two hosts.

## Not fixed

- v1 split copies remain in other tracks' server trees (~/code/ai4r-ies134/work/fix_octave_ref/repo/research/rqa/split_D-H2000.json on compute-host and gpu-host); the parent must delete them before preflight, which fails while they exist
- rqa_split.py, heat503_timestamps.txt and D-H2000* were not added to server_forbidden_names: with the salt they do not reveal the holdout
- Linux subreaper not implemented: orphans are found by the env run mark and a cwd match instead; a process that scrubs its environment, changes cwd and leaves its session cannot be attributed (same-user limit; final-tree and output hashes are verified for that reason)
- Instrumented solve counts in the candidate's own process are evidence, not proof (an evasive candidate could hide solves or launder a copy of the reference solver); the static scan only flags such code for review
- Claude Code backend: broker route still tested only with the mock agent; its Read/Edit deny rules do not stop bash cat outside its sandbox restrictions [S]
- Year sweeps by the agent are a stop rule (warning patterns in its logs), not technically prevented, because it needs the year data for DEV