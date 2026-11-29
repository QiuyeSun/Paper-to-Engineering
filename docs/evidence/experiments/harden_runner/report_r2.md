<!-- saved by parent -->

harden_runner, round 2 (2026-10-26), answering the review round-4 findings on the round-3 (harden round 1) code. Nothing is committed or pushed. The real RQ-A study was not started.

0. OUTCOME
All 4 findings are fixed: 1 high, 2 medium, 1 low. Each has a regression test, and the high and both mediums were also checked end to end on the real servers.

Tests:
- Mac, `python3 -m pytest -q` at the repository root: 590 passed, 47 skipped.
- compute-host, full suite on the synced tree with the default TMPDIR (/tmp, so pytest's basetemp is in /tmp): 615 passed, 17 skipped in 136 s. This covers the two runner tests that used to fail under /tmp, the bubblewrap tests and the real-conda test.

Real Codex dry run on the final code: research/dryrun_r4_20261026 (gpt-6.1-sol, effort low, 15-minute budget, Mac -> compute-host).
- Result: COMPLETED | PASS | SUPPORTED. Every protocol check was ok and the agent's claim matched the evaluation.
- Preflight: 3.06 s, including a 78-check `codex sandbox` probe. The new checks passed: /private/var/tmp cannot be read or written, and `ssh 127.0.0.1` is refused.
- Agent: 77.3 s, 9 commands, 0 nonzero exits.
- Tokens: 342,059 total. Input 340,384 (311,424 cached), output 1,675, reasoning 51. The plan window stayed at 4% (plan prolite, 10,080-minute window).
- Final evaluation: 6.29 s. The reevaluate step on compute-host took 4.13 s and now runs under `env -i` with the env's absolute prefix.
- Report: 0.54 s. Total: 1.79 of 15 minutes.
- Final tree: 78 files; 128 candidate files were not shipped.
- Three warnings, under policy warn: NOTICE, README.md and RELEASE_LICENSING.yaml changed at 06:31:28. These are another track's edits; the agent's sandbox cannot write the repository.
- The run directory is pruned and redacted (488 KB).

Mock-agent RQ-A run, end to end, on the 40-timestamp mini split on both servers: harden_runner/runs/harden2_mock_rqa40b_20261026.
- Result: COMPLETED | PASS | NO_ADVANTAGE; every protocol check ok.
- Preflight 47.8 s:
  - content-hash baselines: gpu-host 5.7 s (211,542 entries, 7.83 GB), compute-host 3.6 s (92,333 entries, 3.57 GB);
  - leak scans, in parallel: gpu-host 331,651 files (19.8 GB) in 28.5 s, compute-host 157,924 files (8.05 GB) in 12.8 s.
- Agent 8.9 s.
- Final evaluation 26.9 s. Evaluator on gpu-host 8.1 s, on compute-host 11.5 s.
- Report 13.1 s.
- metrics.json shows the new final environment:
  - the executable is <conda root>/envs/ai4r-ies-core/bin/python, run with -I (isolated);
  - the environment holds only the harness's own variables plus those set by the env's activate.d scripts (OCTAVE_HOME, GSETTINGS_SCHEMA_DIR, XML_CATALOG_FILES);
  - there is no CONDARC, no SSH_* and nothing else from the login shell.
- Octave M0/M1 ran normally in that environment.
- The 200 rows per host are identical in all 26 non-timing columns to round 3's run, which used `conda activate`.
- The candidate's sandbox probes are unchanged.
- On each server the leak scan skipped 21 permission errors on entries owned by other users and found no unreadable entry owned by the user.

Negative run: runs/harden2_neg_unreadable_20261026.
- Setup: a mode-000 file owned by ef, holding the mini split's test salt, in the compute-host home.
- Result: preflight FAIL with "unverifiable: 1 entries owned by this user ... could not be read". Round 3 reported this host clean.

1. FINDINGS AND FIXES

HIGH: conda configuration could choose the final interpreter.
- Fix in servers.py: run_script(final=True) no longer activates the env by name.
  - final_wrap runs the whole job script as `exec /usr/bin/env -i HOME USER LOGNAME LANG/LC_ALL=C.UTF-8 PATH=<prefix>/bin:/usr/bin:/bin [AI4R_SLOT_DIR AI4R_MAX_JOBS] /bin/bash --noprofile --norc -c <script>`.
  - final_env_lines takes the absolute prefix from env_prefix_path: servers.<name>.env_prefix, or env when it is already a path, or else <conda root>/envs/<env> derived from conda_sh.
  - It sets CONDA_PREFIX and sources only the env's own activate.d scripts, which lie inside the watched prefix. Octave needs OCTAVE_HOME from them.
  - Then it runs `cd <final_repo> || exit 70`, then the MATPOWER probe with "$P/bin/python" -I.
  - jobrun and the no-jobrun wrapper use /bin/bash in final mode.
  - No conda code and no conda configuration file is read.
  - validate_spec refuses a final-eval server whose env prefix cannot be derived.
- Watch list in spec_rqa_heat_methods.yaml, both servers:
  - Added: <root>/.condarc, <root>/condarc, <root>/condarc.d, ~/.condarc, ~/.conda/.condarc, ~/.conda/condarc, ~/.conda/condarc.d and ~/.config/conda.
  - Not added, on purpose: <root>/envs as a whole (31 GB and 117 GB), since name activation is no longer used; ~/.conda/environments.txt, which other sessions change and activation does not consult.
  - No symlink in either server's env points outside the prefix, so the prefix's content hashes cover everything the final interpreter loads from the conda tree.
- Tests:
  - test_final_evaluation_ignores_conda_configuration: a stand-in conda honours envs_dirs, so the attack works in the test. The final script still runs the genuine env, and scope_check reports "~/.condarc (created)".
  - test_final_evaluation_with_real_conda_ignores_a_planted_condarc: passed on compute-host. It uses the real conda with a temporary HOME. Name activation picks the planted env; the final script picks the genuine one.
  - test_rqa_spec_watches_conda_configuration.
  - Two existing tests updated for the new final script.

MEDIUM (secrecy.py): the leak scan passed on entries the user owns but it could not read.
- Fix in hostscan.leaks:
  - Each unreadable entry is now recorded with its owner uid, covering roots, directory listings, stat calls and opens.
  - An archive that cannot be opened is now an error. Before, it was swallowed as a note.
  - A file with an archive suffix that does not decompress is now scanned raw too, so a plain-text x.gz can no longer hide the salt.
- Fix in secrecy.judge: the result is unverifiable (None, which fails preflight) for any unreadable entry the scanning uid owns, or any non-permission error. Permission errors on other users' entries are skipped.
- cli._leak_detail explains the failure and what to do.
- Test: test_leak_scan_fails_closed_on_unreadable_entries_the_user_owns, covering a mode-000 file, a mode-000 directory, a directory without search permission and a misnamed .gz, both locally and through the server path.

MEDIUM (rqa_final_eval.py): bwrap's fresh `--tmpfs /tmp` hid every tree under /tmp.
- Fix:
  - sandbox_trees() lists what an untrusted job reads: this script, the repository, the candidate, the Demo and the interpreter.
  - Trees under /tmp are re-bound read-only after the fresh /tmp and before the hidden paths, so a hidden path always wins.
  - sandbox_problem() refuses before phase 0 with an explicit error when a needed tree lies inside a hidden path. A silent NO_CANDIDATE can no longer happen.
- Tests:
  - New: test_sandbox_rebinds_trees_under_tmp_and_refuses_hidden_ones.
  - The sandbox test is now TMPDIR-independent. It also checks the explicit refusal and that the host's jobrun.sh is unchanged.
  - Both previously failing tests pass on compute-host with TMPDIR unset.
- metrics.json `environment` now records executable, isolated and env_var_names.

LOW (adapters.py): /private/var/tmp, CODEX_HOME and localhost.
- Confirmed first: /private/var/tmp was readable and writable under the harness's profile.
- Fix:
  - /var/tmp, /private/var/tmp and /dev/shm are now deny entries wherever they exist.
  - The probe places a canary in each system temp directory. The canary must be unreadable, nothing may be written there, and `ssh 127.0.0.1` must fail. The probe cleans up after itself.
- CODEX_HOME: secrecy.codex_inputs() adds to the local leak scan what Codex itself feeds to the model:
  - CODEX_HOME minus its transcript and app-state stores (global AGENTS.md, memories, rules, skills, plugins);
  - the project's AGENTS.md and AGENTS.override.md files from the git root down to candidate/.
  - I chose this over a private CODEX_HOME because ChatGPT refresh tokens rotate: a private copy of auth.json that refreshed would break the user's main login.
- Localhost exposure is documented in research/README.md and providers/README.md.
- Tests: profile deny entries; the real `codex sandbox` probe (system temp read and write denied, ssh refused, no canary left); test_codex_model_inputs_are_leak_scanned.

2. FOR THE PARENT
Before the real RQ-A run:
- Run init and preflight, then read logs/leak_scan.json and logs/sandbox_probe.json.
- The real server scans include ~/.claude and ~/.codex; my test runs excluded them.
- The local scan now reads CODEX_HOME's non-transcript files whose ctime is after the scan's cutoff.
- A user-owned entry that cannot be read now fails preflight. None exist on either server today.

The final environment passes only AI4R_SLOT_DIR and AI4R_MAX_JOBS through from the login environment. IES134_DEMO_DIR is not passed; the final tree carries legacy/demo_mef.

Open issues, unchanged:
- Same-user limit: rc-file tampering is detectable, not impossible.
- The allow-list is verified on macOS only.
- The /dev/shm deny is untested on a Linux Codex host; the probe decides there.

Outside this track's directories, not fixed: the vsi2019 Mendeley guard, AI4R_SLOT_HELD inheritance in refv1, and the integration and iescore items.

3. HYGIENE
- compute-host: work/harden2 deleted, and the planted test file removed.
- work/research is empty on both hosts. Neither host has rqa_*, ai4r_pyc.* or ai4r_final_* files in /tmp, and no split_D-H2000.json exists under ~/code/ai4r-ies134 on either.
- Local: deleted harden_runner/probe_scratch, the aborted run harden2_mock_rqa40_20261026 (a spec-generator deny-entry issue, now fixed in make_mock_spec.py) and the scratchpad probe script. Nothing is left in /private/var/tmp.
- Left in place: pytest's own /tmp/pytest-of-ef on compute-host. Pytest rotates it and other sessions may share it.

## Tests

Mac: python3 -m pytest -q (repo root) 590 passed, 47 skipped. compute-host, full suite on the synced tree with default TMPDIR (/tmp): 615 passed, 17 skipped in 136 s. That includes test_final_evaluation_with_real_conda_ignores_a_planted_condarc (real conda), the bwrap sandbox tests and test_run_phases_isolation_and_integrity, which previously failed under /tmp. End to end: real Codex dry run research/dryrun_r4_20261026 COMPLETED/PASS/SUPPORTED (342,059 tokens, 311,424 cached; agent 77.3 s; total 1.79 of 15 min; 78-check probe). Mock RQ-A mini40 run on both servers harden2_mock_rqa40b_20261026 COMPLETED/PASS/NO_ADVANTAGE; final evaluation under env -i with the absolute prefix, rows identical in all 26 non-timing columns to round 3. Negative run harden2_neg_unreadable_20261026: preflight FAIL (unverifiable mode-000 user-owned salt file on compute-host).

## Not fixed

- Not added to watch, on purpose: <root>/envs as a whole (31 GB / 117 GB) and ~/.conda/environments.txt. The final mode no longer resolves envs by name, and other sessions change these files. The precise conda config entries are watched instead
- Private CODEX_HOME not adopted (rotating ChatGPT refresh tokens would break the user's main login); CODEX_HOME inputs are leak-scanned instead. Generic localhost services cannot be probed; only sshd is checked
- Same-user limit on the servers (rc-file tampering detectable, not impossible); Codex allow-list verified on macOS only; /dev/shm deny untested on a Linux Codex host
- Outside this track's directories: methods/vsi2019 Mendeley guard, AI4R_SLOT_HELD inheritance in ies134/refv1.py, integration and iescore items