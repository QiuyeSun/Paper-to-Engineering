<!-- saved by parent -->

fix_runner (round 1), 2026-10-26: every finding from the build_runner review is fixed, and the real RQ-A protocol is ready. Nothing is committed or pushed; the Codex research run was not launched. Full report: <ROOT>/design_claude_2026-10-25/experiments/fix_runner/fix_runner.report.txt

OUTCOME
- All review findings are fixed: 2 high, 6 medium, 8 low and the info item.
- A real Codex session found a new defect, now fixed [R]:
  - Codex starts each shell command in a new process group, so killing the agent's own group left `sleep 597` running as an orphan of init.
  - `kill_tree` now freezes the whole descendant tree with SIGSTOP, then SIGKILLs every group and pid in it. The re-run left no process behind.
- Dry run on the final code (research/dryrun_20261026, Codex gpt-6.1-sol, effort low, Mac to compute-host) [R]:
  - COMPLETED | PASS | SUPPORTED;
  - agent 118 s, 392,440 tokens (342,144 cached), 10 commands, 0 nonzero exits;
  - final tree verified on compute-host (174 files); all protocol checks ok.
- RQ-A is prepared:
  - spec with M0 (ref-v1 asis), M1 (ref-v1 legacy), M2 (iescore decoupled Newton), M3 (candidate unified Newton), plus a diagnostic M2p, and A1–A5 pre-registered;
  - D-H2000 frozen, split sha256 a200fc1ba1a4f902d46921b0cb7dcdf3e1db4d75182fed530a2ede4a95e5048e;
  - new scripts `scan/rqa_split.py`, `scan/rqa_final_eval.py` and `scan/rqa_heat_batch.m`;
  - smoke tests passed on both servers.
- Tests:
  - Mac, root `pytest -q`: 506 passed, 40 skipped.
  - compute-host, full suite: 525 passed, 13 skipped.
  - Runner tests on compute-host: 95 passed, 1 skipped (the git-attribute check needs a git checkout).

FIXES
- **High 1 (final evaluation on the frozen candidate only):**
  - After the freeze, the harness re-checks the candidate against its freeze manifest and the frozen paths against their init hashes.
  - It then pushes `final_repo` (the frozen candidate) and `final_protocol` (contract/protocol plus jobrun.sh from the templates) and verifies every file by sha256.
  - A server that fails verification gets no final evaluation (step `refused`); a tree that differs from the freeze voids the run.
  - Steps run from those trees with a fresh `final_out`, and the trees are re-verified afterwards.
  - The spec check rejects final-eval commands that would run code outside the protocol files or frozen paths.
- **High 2 (RQ-A protocol zone):**
  - The final-eval scripts and split files are copied into contract/protocol and hashed; the final evaluation reads only those copies.
  - The agent gets only `D-H2000_dev.json`: `research/` is not copied, and `rqa_split.py` and `ies134/research` are excluded.
  - Codex sandbox deny rules (tested with `codex sandbox`) cover contract, logs, report, `research/rqa` and the local evidence tree.
  - A new preflight guard fails if a copy of the split file sits on a server outside the run.
  - 25 or more distinct holdout timestamps in the agent's logs void the run.
- **Medium (6 findings):**
  - A failed final-eval step now gives CRASH (or TIMEOUT) and NOT_EVALUATED, never PASS.
  - The agent tree is killed on timeout, on an exception, on SIGINT, SIGTERM or SIGHUP, and at interpreter exit.
  - Only one agent session per run: an `agent_started` checkpoint is written first. Server jobs record their process group and are stopped at the freeze.
  - Server scope and listing checks now fail closed: an unreachable check gives NOT_EVALUATED with the flag PROTOCOL_UNVERIFIED.
  - `jobrun.sh` follows the host-wide slot convention. A second bug was fixed here: `nproc` follows OMP_NUM_THREADS, which had collapsed the slot count to 1; `getconf` is used now.
  - `.gitattributes` forces LF for code and keeps `legacy/**` and `data/external/**` byte-identical; sync also ships `*.sh` with LF.
  - Claude Code now reaches the servers through a file-queue broker run by the harness, with nothing excluded from its sandbox; `server_route: direct` is refused with a clear error.
- **Low (8 findings):**
  - `preflight --force` is refused once an agent has started.
  - Final-eval timeouts are capped at the time left before the hard stop.
  - Codex `env_key` is the key variable actually set.
  - The registry key-leak check walks every field and value.
  - `finalize --force` after a prune now works.
  - The dry run was re-run on the final code, and the old one is labelled as pre-fix.
  - The rollout path is stored relative to CODEX_HOME, and `finalize --redact` exists (applied to both dry runs).
  - New tests cover servers, jobrun, the final-eval server branch, cleanup, the broker and real-process kill paths.

RQ-A DATA, PROTOCOL AND TIMINGS
- Population: 14,381 heating-season timestamps.
- DEV: the 21 known failures plus 979 random timestamps.
- HOLDOUT: 1,000 timestamps drawn only from population minus HEAT503 minus DEV, chosen by sha256 rank (platform-independent).
- HEAT503 matches its rebuild from ts_scan runs.csv.
- Smoke40 run directly: compute-host 14.3 s, gpu-host 11.2 s.
- Smoke40 through the full harness (mock agent, trees pushed and verified on both hosts in parallel, local combine): final-eval phase 18.6 s.
- Full DEV (1,000 timestamps, M0/M1/M2/M2p): compute-host 81 s, gpu-host 50 s. The solved/failed split is identical on both hosts.

| Method | DEV failures | Detail |
|---|---|---|
| M0 | 90 / 1,000 | 47 flagged, 43 silent gate failures |
| M1 | 1 / 1,000 | an alternate solution (see F1) |
| M2 | 0 / 1,000 | mean 31.7 linear solves per solve |
| M2p | 1 / 1,000 | stall without the relaxation ladder (see F2) |

- The holdout evaluation should take about 2–4 minutes per host, against a 35-minute window.

NEW FINDINGS
- **F1:** at 2019-03-01 08:15 there are two solution branches. M1 has pipe H9 forward (HS1 22.9664 MW); M2 has H9 reversed (22.9499 MW). Both satisfy the equations to within 1e-6. Such states are classified ALTERNATE_SOLUTION and count as A1 failures; this is pre-registered.
- **F2:** without its relaxation ladder, M2 stalls at 2019-03-18 22:00.
- **F3:** M0 at default tolerance fails the legacy temperature gate on about 4% of DEV, because MAIN.m stops on flow changes only.
- **F6:** other tracks' repository copies on the servers (compute-host and gpu-host, under `work/fix_*/repo`) contain `research/rqa/split_D-H2000.json`. Preflight will fail until they are deleted.

OPEN ITEMS FOR THE PARENT
- Delete the server copies of the split file from F6, then commit `research/rqa` and the `scan/rqa_*` files before running RQ-A.
- `scan/ref_slot.sh` (octave track) still uses `nproc` and needs the same `getconf` fix.
- The Claude broker route has only been exercised with the mock agent; run one short dry run with backend=claude before a study.
- A real `claude -p` run has not been done.

HYGIENE
- My server scratch is deleted on both hosts. The sha-verified `work/rqa_data/inputs_year.npz` copies are kept on purpose for the run.
- The stray local directories `compute-hostode/` and `gpu-host-tsode/` (my mistyped rsync) are deleted.
- Evidence is kept under `design_claude_2026-10-25/experiments/fix_runner/{runs,direct_runs}`.

## Tests

Local Mac, `python3 -m pytest -q` from the repository root: 506 passed, 40 skipped. The runner tests are 96, and the root testpaths include them:
- ies134/research/tests: test_research.py, test_protocol.py (new) and test_rqa.py (new);
- providers/tests.

compute-host, conda env ai4r-ies-core, run from scratch copies that were deleted afterwards:
- full suite: 525 passed, 13 skipped (Octave present);
- final runner tests: 95 passed, 1 skipped (the .gitattributes test needs a git checkout).
- The Linux-only jobrun tests ran there: slots, pgid record, exit codes 75/124/7, the slot cap and the OMP_NUM_THREADS regression.

Real-system checks [R]:
- smoke_direct harness run, mock agent:
  - both servers, final trees pushed and verified (253 files each), parallel host steps, local combine;
  - every protocol check ok;
  - a 300 s server job was stopped at the freeze.
- smoke_broker: the broker route ran info, run and fetch against compute-host.
- Direct smoke40 and DEV-1000 evaluations on both hosts, with identical solved/failed splits.
- Codex kill test 1 left an orphaned `sleep 597`, the new bug. Kill test 2, after the fix, left nothing behind.
- Codex dry run research/dryrun_20261026 on the final code: COMPLETED/PASS/SUPPORTED, 0 failed commands, final tree verified.

## Not fixed

- Other tracks' server repo copies (compute-host and gpu-host work/fix_*/repo/research/rqa/split_D-H2000.json) still hold the holdout split. They are outside my writable scope and must be deleted before the RQ-A run; preflight enforces this.
- scan/ref_slot.sh (octave track) still computes N with plain nproc, which collapses to 1 under OMP_NUM_THREADS=1. It needs the getconf fix.
- The Claude Code backend broker route was exercised only with the mock agent; there was no real `claude -p` session. Claude's Read/Edit deny rules do not stop a bash `cat` [S], and opencode has no sandbox.
- The Codex RQ-A research run itself was not launched, as instructed.
- The validate_cases build-report n_gated (43) vs Boolean-pass rows (42) discrepancy observed by the dry-run agent is left to the integration track.