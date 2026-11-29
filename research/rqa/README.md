# RQ-A protocol files (D-H2000 v2, frozen 2026-10-26, revealed 2026-10-26)

RQ-A compares heat-network flow methods on the IES134 heating season. The study contract is
`research/templates/spec_rqa_heat_methods.yaml`: methods M0-M3, acceptance criteria A1-A5 and the decision rule.
This directory holds the frozen data definition. The harness copies these files into each run's
`contract/protocol/`, and the final evaluation reads them only from there.

| File | In git | Content |
|---|---|---|
| `split_D-H2000.json` | yes, **revealed** 2026-10-26 after `rqa_20261026b` was finalized (v2 is retired) | The protocol file: parts `dev` (1,000), `dev_known_failures` (21), `dev_random` (979), `holdout` (1,000), `reg30` (30) and `smoke40` (40, all from DEV), the row of every listed timestamp in `inputs_year.npz`, provenance, and the secret holdout salt. sha256 `9ef743961ea8619acf30322108bf5029ab4dd767f75c31f5961006d784bb1197`. |
| `split_D-H2000.json.sha256` | yes | The `sha256sum` line of the split: the pre-registered commitment. |
| `D-H2000_dev.json` | yes | The DEV view, the only split file the agent receives: the DEV parts and their npz rows. It carries no seed, no selection rule, no exclusion counts and no holdout hash. |
| `heat503_timestamps.txt` | yes | The 503 heating-season timestamps of the earlier ts_scan / heat_failures sample, excluded from the holdout. They can be rebuilt from ts_scan `runs.csv`: unique timestamps with `n_H_zero_nodes == 0` and `in_H >= 20.001` (503, all equal). |
| `known_failures_21.txt` | yes | The 20 legacy MAIN.m heat-loop failures plus 2019-11-02 20:45, the failure that the N04 patch alone introduced. |
| `reg30_timestamps.txt` | yes | The REG30 regression timestamps used for A5. |

## How the split is built (`scan/rqa_split.py`)

- **Source:** `inputs_year.npz`, sha256 `6854e89c...47d1` (the copy in `~/code/ai4r-ies134/work/rqa_data/` on both servers).
- **Population:** 14,381 timestamps. A timestamp is in the population when its total heat load, computed with `fsum(H)`, is at least 20.001 MW and no heat load node is at zero demand. No timestamp lies within 1e-9 of the threshold.
- **Selection:** each candidate timestamp gets a sha256 key and the k smallest keys are taken. No library RNG is involved, so the result is identical on every platform.
  - DEV = the 21 known failures plus 979 timestamps from the rest of the population, key `sha256("D-H2000|20261026|dev|<timestamp>")`.
  - HOLDOUT = 1,000 timestamps from population − HEAT503 − DEV (12,929 candidates), key `sha256("D-H2000|20261026|holdout|<salt>|<timestamp>")`, where the salt is a secret 256-bit value drawn once (`--new-salt`).
- **Overlaps:** DEV ∩ HEAT503 = 51 (the 21 known failures plus 30 others). HOLDOUT ∩ (HEAT503 ∪ DEV) = ∅.
- **Reproducibility:** built on the Mac from the server npz; a second build with `--salt-from` gave byte-identical files, and `python -I scan/rqa_split.py verify --npz ... --split research/rqa/split_D-H2000.json` re-derives every part from the npz, the lists and the split's own salt (`"identical": true`).

### Version 2 and commit-reveal

Version 1 (sha256 `a200fc1b...e5048e`) drew the holdout with the public seed. Its DEV view carried the seed, the rule and the holdout's hash, so an agent with the year data could rebuild the holdout exactly (round-2 review). The v1 holdout was never evaluated. Version 2 keeps DEV, REG30 and smoke40 byte-identical and redraws the holdout with the secret salt (70 of the 1,000 v1 holdout timestamps recur, close to the 77 expected by chance).

- **Commitment, in git now:** the split's sha256 (`split_D-H2000.json.sha256`, the spec's `data.split_sha256` and every final-eval command's `--expect-sha256`) and the salt commitment `c87fbbeb...a5feb1` = `sha256("D-H2000|salt|<salt>")` (the spec's `data.holdout_salt_commitment`).
- **Secret, out of git:** `split_D-H2000.json` was ignored by the root `.gitignore` until the reveal. A backup copy (mode 600) is in the local evidence tree `design_claude_2026-10-25/experiments/fix_runner/protocol_backup/`, which the agent's sandbox also denies.
- **Reveal:** after `finalize`, commit `split_D-H2000.json` together with the run report; anyone can then run `verify` against the published npz.
- **Revealed (2026-10-26):** both studies on v2 are finalized (`rqa_20261026` stopped at preflight, `rqa_20261026b` SUPPORTED), and the split is now committed beside its commitment. A copy had already been in the private repository's history since commit `b02b217`, pushed before `rqa_20261026b` started: see `research/rqa_20261026b/report/operator_notes.md` for the audit. v2 is retired. The next study draws a fresh holdout with `scan/rqa_split.py build --new-salt --out <new dir>` right before its run, keeps that file out of git until the run is finalized (the root `.gitignore` ignores `split_D-H2000.json` everywhere), and points the spec's `data.split_sha256` and `data.holdout_salt_commitment` at it.

Without the salt, the rule, the seed, the lists and the year data do not determine the holdout. A unit test ranks population − HEAT503 − DEV by the public rule: the overlap with the salted holdout stays at chance level.

## What "pre-registered" means here

- The holdout was never shown to the agent and never lands in the candidate workspace. The candidate copy excludes `scan/rqa_split.py` and gets only `D-H2000_dev.json`.
- The agent's Codex sandbox reads only an allow-list: its workspace, the platform system files, its Python installation, Homebrew / `/usr/local` / the Command Line Tools, `~/.ssh` and the shell rc files. Everything else is unreadable, including `research/rqa`, `.git`, every run's `contract/`, `logs/` and `report/`, the local evidence tree and other agents' session transcripts (`~/.claude`, `~/.codex/sessions`, ...), which are also denied explicitly. Preflight probes the profile with `codex sandbox` (a denied file cannot be read directly or through a symlink, and no hard link to it can be created; Codex 0.164).
- The system temp directories outside `/tmp` (`/var/tmp`, `/private/var/tmp`) are denied too, and the probe checks that a canary there is unreadable, nothing can be written there and `ssh 127.0.0.1` fails.
- Preflight leak-scans every file the agent can read that changed since the salt existed, locally (plus CODEX_HOME's model inputs and the project's `AGENTS.md` files, which Codex itself feeds to the model) and on both servers (whole home, /tmp, /var/tmp, /dev/shm): the salt or a holdout-enriched timestamp list anywhere fails it, and so does an entry owned by the user that the scan cannot read (the agent, as the same user, could chmod it back). Other backends (Claude Code, opencode) have no enumerable read scope and are refused for this study.
- Preflight fails while a copy of `split_D-H2000.json` exists on a server under `~/code/ai4r-ies134` outside the run's own directory (`protocol.server_forbidden_names`), while a local copy lies outside the agent's deny paths, or while `.git` is readable.
- The sync to the servers refuses symbolic links and files with several hard links, so the broker route (which reads with the harness's privileges) cannot carry the split to a server.
- The holdout reaches a server only inside the harness's final tree, after the candidate freeze.
- If the agent's logs contain 25 or more distinct holdout timestamps, the run is void. If the holdout list cannot be read for that check, the check is unverified and the run gets no verdict.

The agent can still read the year data, because it needs the inputs of its DEV timestamps. "No runs outside DEV" is therefore a stop rule, checked through warnings on `inputs_year.npz`, `rqa_split` and `holdout_salt` in its logs, not a technical barrier. With the salt, a year sweep does not reveal which timestamps form the holdout.

The ref-v1 and iescore year censuses had already run M0/M1/M2 on every timestamp before the split was drawn, so aggregate year-level outcomes of those methods were known; holdout-specific numbers were not computed. DEV overlaps earlier studies.

**Before the RQ-A run** (parent):
- delete every copy of `research/rqa/split_D-H2000.json` (v1 or v2) on the servers; on 2026-10-26 v1 copies sat in `~/code/ai4r-ies134/work/fix_octave_ref/repo/research/rqa/` on both servers;
- keep `research/rqa/split_D-H2000.json` out of the repository syncs of other tracks (`--exclude 'split_D-H2000.json'`).

## Final evaluation (`scan/rqa_final_eval.py`, `scan/rqa_heat_batch.m`)

The final tree holds the frozen paths plus `methods/rqa_m3` only. The evaluator runs with `python -I`, and its jobs inherit the isolation. `run` goes through these steps:

1. Check the split's sha256 and that the npz matches the split. Hash every code and input file it uses (`code_manifest`).
2. Build the DERIVED-LEGACY-INJECT input rows: Q rule qs, WT/PV v2025, DEMO topology, fixed dispatch.
3. **Phase 0, NETS (trusted).** Jobs build the iescore ThermalNet of every timestamp and store only the network data. M2, M2p and M3 all solve these stored networks.
4. **Phase 1, trusted methods.** Every trusted job runs before any candidate code:
   - M0/M1: the Octave ref-v1 engine with profile asis or legacy, started in a fresh empty cwd so that a stray `.m` file can never replace an engine function. A watchdog resumes after a stalled row.
   - M2/M2p: iescore on the stored networks.
5. **Phase 2, M3 (untrusted).** Jobs import the candidate and only solve. Each job writes states and its own claims, with a clean environment and a run mark. Calls of the decoupled reference solver (`DecoupledNewtonSolver.solve`, `solve_thermal`, `_hydraulic`, `_temperatures`) during a solve are counted. With `--untrusted-sandbox bwrap` (the RQ-A spec; refused if bubblewrap is unusable) each job runs in a bubblewrap sandbox that starts from an **empty root**: only the system directories (`/usr`, `/etc`, the `/bin`, `/sbin`, `/lib*` links, `/sys`; read-only), a fresh `/dev`, `/proc` and `/tmp`, the trees the job reads (this script, the repositories, the Demo, the interpreter; read-only), its inputs (read-only) and its own output directory (the only writable path) exist inside, with its own user, PID, IPC, UTS and network namespaces, killed with its parent. Inside the home, only the mount points that reach the interpreter and the final tree exist (`~/miniforge3/...`, `~/code/ai4r-ies134/work/<run>/final_repo`); everything else under it is absent - `~/code/ai4r-ies134/datasets` with the year results of M0/M1/M2, earlier runs and work trees, `~/.ssh`, the rc files. No `/data` or other mount, not the evaluation's other outputs (the trusted methods' results), the agent's server outputs or the split: no reference solution can be looked up (final review, harness round 1; before, the sandbox bound the host's whole file system read-only and only hid a few paths). Result trees next to a repository among the bound trees (`datasets`, `work`, `runs`, `results`) and the split inside a bound tree are covered as well. A tree that would expose the home directory or the whole file system is refused. A repository, candidate or interpreter that lies inside one of the hidden paths is refused before phase 0 with an explicit error (round 4: a candidate under /tmp vanished behind the fresh /tmp and the run ended silently as NO_CANDIDATE). It can therefore neither change jobrun.sh, the frozen code or the stored networks, nor see or signal the coordinator.

   After the phase, every process carrying the mark and every process group the coordinator started or a record names (if its members carry the mark) is killed; the coordinator, its process group, session and ancestors are protected against forged records. The code files (jobrun.sh included), inputs and every earlier output are then re-hashed, and any change aborts the evaluation (non-zero exit, no report).
6. **Phase 3, gates of the M3 states (in-process).** The coordinator evaluates the candidate's states itself, with modules imported before phase 2: no process is started and no file is executed after candidate code ran. It never imports candidate code, reads the input rows from its own memory, accepts only type-checked claims and refuses candidate outputs above 64 MB.
   - Before every job, the files it executes (this script, `rqa_heat_batch.m`, jobrun.sh) are re-hashed against the start manifest. Every job's outputs are hashed when it finishes and compared with the hashes the worker computed in memory, and all are verified, with the code manifest, at every phase boundary and before combining. No `.pyc` is read from or written into any `__pycache__` (cache prefix under `/`, which a user cannot create); the coordinator is non-dumpable on Linux (no ptrace, no `/proc/<pid>/fd`).
7. Evaluate every state with the independent evaluator (ies134eval thermal residuals) and the heat T2 gates of `cases/gates_v1.yaml`, in the legacy_0278 convention. Apply A1 and the M2 agreement, then classify each solve:

   | Class | Meaning |
   |---|---|
   | OK | Passes A1 |
   | FLAGGED_FAIL | The method reports a failure itself |
   | CRASH, TIMEOUT | The worker crashed or ran out of time |
   | SILENT_NONFINITE, SILENT_GATE_FAIL | The method claims convergence, but the state is non-finite or fails a gate |
   | INACCURATE | Converged, but fails the accuracy criteria |
   | ALTERNATE_SOLUTION | Satisfies the equations to A1-tight, but on another branch than M2 |

8. Compute the Wilson 95% intervals, the cost and the A3 decision.
   - A linear solve is one numpy/scipy solve, inverse, pseudo-inverse, least-squares, triangular, LU/Cholesky, sparse direct or iterative call on a system with at least 8 unknowns. Smaller ones, such as M2's Anderson mixing, are reported as small solves, and factorizations are counted separately.
   - The cost per solve is max(instrumented, factorizations, self-reported). Disagreements and implausible counts (cost < max(1, Newton iterations)) are reported, and an implausible count never passes the cost criterion.
   - The cost criterion compares M3 and M2 on the timestamps both solve.
   - The candidate's sources are scanned for patterns that deserve a review (reference solver, evaluator internals, code loading, low-level LAPACK, process or file access). The scan is reported, not decisive.
9. Write `validation_report.json` (validation_report/1, ACCEPT/REJECT vocabulary), `metrics.json` (with the sha256 of the evaluator, the Octave driver, the gates, the split, the npz, the code manifest and the candidate files) and `rows.csv`. Print `AI4R_SHA256 <hex> <path>` for each; the harness checks the fetched files against these lines.

`combine`, the decisive local step, needs only the standard library. It judges A5 on M1, M2 and the target; M0 and M2p are reported only. The result is A5_NOT_EVALUABLE, never an unchanged ACCEPT, when a host's results are missing, when a judged method lacks rows on a host, or when the two hosts evaluated different code, inputs or splits.

## Smoke tests and timings (round 2, 2026-10-26, code as delivered)

The split was the DEV view `D-H2000_dev.json`, so no holdout reached the servers. "M3 copy" is a stand-in candidate: a private copy of the decoupled solver without the ladder. It escapes the runtime trace, and the static scan flags it.

| Run | compute-host (12 slots) | gpu-host (24 slots) | Result |
|---|---|---|---|
| smoke40, M0/M1/M2/M2p, direct | 9.9 s | 7.4 s | M0 13/40 failures (9 flagged, 4 silent gate failures); M1, M2 and M2p 0/40; identical on both hosts |
| smoke40 + reg30, + M3 copy, direct | 13.0 s | 9.1 s | M3 0/40, REG30 agreement 0.0, CANDIDATE_NO_GAIN |
| DEV 1,000 + reg30 (1,028 timestamps), 5 methods incl. M3 copy, direct | 83.2 s | 35.5 s | M0 90 failures (compute-host 47 flagged / 43 silent, gpu-host 48 / 42), M1 1 (ALTERNATE_SOLUTION), M2 0 (mean 31.66 solves), M2p 1, M3 copy 1 |
| full harness, mock agent, smoke40 + reg30 on both hosts in parallel, local combine | final-eval phase 19.8 s | | COMPLETED / PASS / NO_ADVANTAGE; every protocol check ok |
| round 3: full harness, mock agent, 40-timestamp mini split (DEV, fresh test salt), candidate under bubblewrap | evaluator 11.5 s | evaluator 8.2 s | COMPLETED / PASS / NO_ADVANTAGE; final-eval phase 29 s (with the content-hash scope pre-check), preflight 56 s (leak scans and baselines); `harden_runner/runs/harden_mock_rqa40_20261026` |

The full-harness run is `design_claude_2026-10-25/experiments/fix_runner/runs_r2/smoke_r2_20261026`. In it the mock agent planted `ies134eval/`, `ref_v1_engine.m` and `norm.m` at its repository root; they were not shipped (94 candidate files not shipped). It also left a `setsid nohup sleep` on each server and a `nohup sleep` inside a job; all were killed at the freeze. A process it detached locally was killed when the session ended.

Two findings from these runs:

- The DEV run first gave ADOPT_CANDIDATE for the M3 copy. Without the ladder it fails 2019-03-18 22:00, the one expensive timestamp (356 solves in M2), so its mean over its own converged solves was lower (31.34 < 31.66). The cost criterion is now paired, comparing only timestamps both methods solve.
- Direct-run classes for M0/M1/M2/M2p equal round 1. M2's count is unchanged, because the Anderson least squares have at most 4 unknowns.

**Budget:** the holdout evaluation covers 1,030 timestamps and five methods, about 1.5 minutes per host when M3 costs about as much as M2. The window is 35 minutes. An M3 a hundred times slower than M2 per solve would add about 3 minutes on compute-host. The harness caps the step and ssh timeouts at the time left before the hard stop.
