<!-- saved by parent -->

harden_runner, round 1 (2026-10-26). Track "harden": every RUNNER finding of the last review plus scan/ref_slot.sh. Nothing is committed or pushed (the parent commits). The real RQ-A study was not started.

0. OUTCOME
- All 8 RUNNER findings are fixed (2 high, 2 medium, 4 low), and scan/ref_slot.sh now takes the core count from getconf. Section 1 maps each finding to its fix, test and run evidence.
- Not fixed, because the code is outside this track's directories: the vsi2019/Mendeley item (methods/), the AI4R_SLOT_HELD inheritance in ies134/refv1.py, and the integration and iescore items.
- Tests:
  - Mac, `python3 -m pytest -q` at the repository root: 580 passed, 46 skipped. Runner tests (ies134/research/tests and providers/tests): 128 passed, 5 skipped.
  - compute-host, full suite on the synced tree: 605 passed, 16 skipped in 136 s. This includes the Linux-only bubblewrap test, the /proc kill-script test and the jobrun tests.
- Real Codex dry run on the final code: research/dryrun_r3_20261026. gpt-6.1-sol, effort low, 15-minute budget, Codex under the new read allow-list.
  - Result: COMPLETED | PASS | SUPPORTED; every protocol check ok; the agent's claim matched the evaluation.
  - Agent: 125.4 s, 9 commands, 0 nonzero exits.
  - Tokens: 332,247 (306,688 cached, 1,658 output, 41 reasoning). Plan window 3% -> 3% (plan prolite).
  - Phases: preflight 2.9 s (including a 68-check `codex sandbox` probe), agent 125.6 s, final evaluation 6.6 s, report 0.5 s. Total 2.39 of 15 minutes.
  - Final tree: 78 files; 127 candidate files not shipped.
- An earlier Codex attempt failed: harden_runner/runs/dryrun_r3a_no_legacy_20261026, 101.6 s, 198,876 tokens of which 169,600 cached.
  - The spec did not copy legacy/. The integration track's uncommitted ies134/config.py change now reads the Demo only from legacy/demo_mef or $IES134_DEMO_DIR, so run-legacy failed on the server. The Codex/sandbox/ssh path itself worked.
  - Fix: spec_dryrun_legacy_chain.yaml now copies and freezes legacy/. A mock dry run (runs/harden_mockdry_20261026, COMPLETED/PASS/SUPPORTED) confirmed it before the second Codex session.
- Both Codex sessions together used 531,123 tokens, 476,288 of them cached.
- Mock-agent RQ-A run, end to end, on a 40-timestamp mini split: runs/harden_mock_rqa40_20261026.
  - Split: holdout = 40 DEV timestamps outside smoke40/REG30, reg30 = 10 of them, fresh test salt; built only from the public DEV view, sha256 85826bb2...ddaa. Run on both servers.
  - Result: COMPLETED | PASS | NO_ADVANTAGE; every protocol check ok.
  - Timings:
    - preflight 56.2 s: content-hash baselines gpu-host 6.6 s (211,542 entries, 7.83 GB) and compute-host 3.6 s (92,333 entries, 3.57 GB); leak scans in parallel, gpu-host 335,375 files / 22.7 GB in 35.7 s and compute-host 143,610 files / 6.9 GB in 9.3 s;
    - agent 8.9 s;
    - final evaluation 29.1 s, including the scope pre-checks and the push; evaluator gpu-host 8.2 s, compute-host 11.5 s;
    - report 13.1 s.
  - The candidate ran under bubblewrap. Its harmless probes found: `jobrun=denied30 engine=denied30 home=ro M2chunks=0 agent_out=0 split_bytes=0 pids=2 net=no`.
  - The planted ies134eval/, ref_v1_engine.m and norm.m were not shipped. Detached server and local processes were killed. The coordinator was non-dumpable.
- Negative end-to-end run: runs/harden_mock_attack40_20261026, an evasive mock agent.
  - It made an edit to a watched compute-host file that keeps the mtime, and put the salt in its own messages.
  - The content-hash pre-check refused the final evaluation on compute-host ("data.txt (modified)").
  - server_scope False; holdout_access False (the salt in the agent's logs).
  - Result: CRASH | FAIL_REGRESSION | INCONCLUSIVE, flags FINAL_TREE_UNVERIFIED and PROTOCOL_UNVERIFIED. The report does not repeat the salt.

1. FINDINGS -> FIXES
HIGH-1: env_prefix ran `python -c 'import matpower'` before the cd, in the ssh start directory ($HOME), so a matpower.py the agent left there would run.
- Fix:
  - env_prefix(srv, cwd) does the conda activation, then `cd <tree> || exit 70`, then the probe with `python -I`.
  - In final mode, run_script also exports a fresh PYTHONPYCACHEPREFIX (removed by a trap), so a planted .pyc is never read and nothing is written into the final tree. Local final steps get one too.
  - Final trees are verified after the evaluation including __pycache__/.pyc files, links and non-regular entries.
- Test: test_matpower_probe_never_imports_from_the_session_cwd. A planted ~/matpower.py is not imported by the new prefix; the round-2 line, run the same way, does import it.

HIGH-2: the holdout salt could reach the agent through other agents' transcripts.
- Read scope, Codex:
  - Default read_policy allowlist. The profile no longer extends `:workspace`.
  - Readable: `:minimal`, the workspace (write), and these roots: the python3 prefix and user site, /opt/homebrew, /usr/local, the Command Line Tools, ~/.ssh, the shell rc files, and agent.read_roots.
  - Roots that open $HOME, the repository or the run directory are refused.
  - Everything else is unreadable: ~/.claude*, ~/.codex/sessions, archived_sessions, history, logs, ~/.gemini, ~/.kimi*, ~/.oracle*, opencode stores, shell histories, the repository with research/rqa and .git, the design_* evidence trees (fix_runner included) and /tmp. These paths are also explicit deny entries.
- Probe: preflight runs `codex sandbox` with exactly the session's profile. 68 checks ok on this Mac. Python with numpy, ssh and git work inside the allow-list.
- Leak scan (new ies134/research/hostscan.py, standard library only, plus secrecy.py):
  - What it reads: every file the agent can read whose ctime is at or after `since` (default: the split's mtime minus one day).
  - What fails: the salt (also inside gz/bz2/xz/zip/npz/tar members), or a holdout-enriched list (at least fail_at holdout timestamps that make up at least 25% of the file's timestamps).
  - Local scope: the writable read roots plus candidate/.
  - Server scope: the whole home, /tmp, /var/tmp and /dev/shm. The scan runs as `env -i /usr/bin/python3 -I -S -` with the program on stdin.
  - Only a 16-digit salt prefix and the commitment reach a server, never the full salt; timestamps come back as bitmaps.
  - Any hit, or a scan that cannot run, fails the preflight.
  - The salt in the agent's logs now voids the run.
- Tests:
  - test_preflight_refuses_when_a_readable_transcript_holds_the_salt (also a .gz copy and an enriched list);
  - test_server_leak_scan_finds_the_salt_without_sending_it;
  - test_salt_in_the_agent_logs_voids_the_run;
  - test_read_roots_refuse_the_home_and_the_repository;
  - test_codex_read_allowlist_profile;
  - test_codex_sandbox_probe_denies_transcripts_protocol_and_repository (the real codex sandbox).

MEDIUM-1: the untrusted M3 phase could modify jobrun.sh, which later trusted phases ran.
- Phase order now: networks, then all trusted methods (M0/M1/M2/M2p), then the untrusted candidate, then the candidate gates evaluated in-process with modules warmed before. No trusted process starts after candidate code ran.
- Re-hashing:
  - jobrun.sh is in the code manifest.
  - Before every job, the files it executes are re-hashed; a change refuses all later jobs and aborts.
  - Full manifest and outputs are re-checked at each phase boundary.
  - Workers print in-memory output hashes, which are compared when the job ends.
  - Outputs are written with unlink plus O_EXCL.
- `--untrusted-sandbox bwrap` (required by the RQ-A spec; a host without usable bubblewrap refuses to run the candidate): read-only file system, fresh /tmp, trusted results, agent outputs and agent repository copy hidden, split replaced by an empty file, only its own output directory writable, own user/PID/IPC/UTS/network namespaces, clean environment, dies with its parent.
- Bytecode: a cache prefix under "/" (a user cannot create it) plus dont_write_bytecode, so a planted .pyc never runs.
- The coordinator is non-dumpable (prctl), and candidate outputs above 64 MB are refused.
- The harness fails a step on conflicting AI4R_SHA256 declarations.
- Tests:
  - test_jobrun_modified_by_the_candidate_is_caught;
  - test_job_is_refused_when_its_executable_changed;
  - updated test_run_phases_isolation_and_integrity (trusted jobs run first);
  - test_candidate_sandbox_is_read_only_and_hides_the_trusted_results (Linux + bwrap; passed on compute-host);
  - test_planted_pyc_is_never_loaded;
  - test_conflicting_output_declarations_fail_the_step.

MEDIUM-2: scope_check compared mtimes of regular files only.
- Now a content-hash manifest of every entry: mode, size and sha256, link targets, directory modes, absent roots, __pycache__ included. It is taken by the system interpreter.
- The baseline is stored locally in logs/scope_baseline/*.json.gz (digest in remote_frozen.json; ignored by git; pruned).
- Compared before the final evaluation (a changed or unverifiable host is refused) and in finalize. The local snapshot is content-hash based too.
- Test: test_scope_manifest_catches_mtime_preserving_edits_symlink_swaps_deletions_and_modes (also a created ~/.ssh and a planted .pyc). The negative run shows the same end to end.

LOW-1: kill_untrusted and KILL_SCRIPT could kill the coordinator or its callers through a forged .pgid.
- Protected: the coordinator or the script itself, its group and session, every ancestor with group and session, pid 0/1.
- A record is honoured only for groups the coordinator started or whose members carry the mark.
- Tests: test_kill_untrusted_never_touches_the_coordinator; test_kill_script_never_stops_its_callers (Linux).

LOW-2: fixtures named split_D-H2000.json. They are now split_fixture.json; none is left on either server.

LOW-3: backends without a read sandbox are refused for secret-holdout studies (claude, opencode, mock, Codex with read_policy workspace) unless agent.options.allow_unsandboxed_reads is set (then WARN). Test: test_preflight_refuses_a_backend_without_a_read_sandbox.

ref_slot.sh: getconf _NPROCESSORS_ONLN and the same tiers as jobrun.sh. Test: test_ref_slot_host_count_uses_getconf_like_jobrun.

Other changes:
- frozen.protocol_files accepts {path, from}.
- RQ-A spec: read_policy allowlist, --untrusted-sandbox bwrap, protocol.leak_scan.
- The generic spec template documents the new options.
- research/README, research/rqa/README and providers/README are updated with measured timings.

2. PARENT ACTIONS / OPEN ISSUES
- Before the real RQ-A run: `init` + `preflight` with spec_rqa_heat_methods.yaml, then read logs/leak_scan.json and logs/sandbox_probe.json.
  - The real server scans read ~/.claude/projects (both servers) and ~/.codex/sessions (compute-host). My test runs excluded them (rule: do not read other agents' transcripts); the RQ-A spec has server_exclude [].
  - A hit fails the preflight: remove the copy and start a new run_id.
  - No split_D-H2000.json is left under ~/code/ai4r-ies134 on either server (checked by name).
- Commit candidates: the code and docs, and research/dryrun_r3_20261026/ (476 KB, pruned and redacted).
- Same-user limit, still present: the agent has a shell on the servers as the same user. A tampered rc file runs in every later ssh session, and a process that scrubbed its environment and left its session cannot be attributed. The checks make this detectable, not impossible. A forced-command ssh key would need an authorized_keys change (user decision).
- The Codex allow-list is verified on macOS only. Elsewhere the preflight probe decides (fail closed).
- Leak-scan limits: it relies on ctime; zstd, 7z and git packs are not decompressed; a holdout leak below fail_at (25) timestamps is not flagged.
- If a later kernel restricts unprivileged user namespaces, bwrap refuses and the evaluation aborts (fail closed).
- Outside this track, not fixed: the vsi2019 Mendeley guard, the refv1 AI4R_SLOT_HELD inheritance, and the integration, iescore and octave items.

3. FILES
- Changed: ies134/research/{cli,servers,contract,finaleval,spec}.py, ies134/research/tests/{test_protocol,test_rqa}.py, providers/{adapters.py,README.md,tests/test_providers.py}, research/{README.md,.gitignore,rqa/README.md}, research/templates/{spec_rqa_heat_methods,spec_dryrun_legacy_chain,spec_template}.yaml, scan/rqa_final_eval.py, scan/ref_slot.sh.
- New: ies134/research/hostscan.py, ies134/research/secrecy.py, research/dryrun_r3_20261026/.
- Evidence (harden_runner/): runs/ (4 runs, pruned and redacted), the mock specs and their generators, build_mini_split.py, split_mini40.json (test salt, public DEV timestamps) and its .sha256, sync_server.sh, code_freeze_sha256.txt.

4. HYGIENE
- ~/code/ai4r-ies134/work/harden deleted on both servers; work/research is empty; no temp or leftover processes remain.
- Local scratch (scratchpad/hs, scratchpad/sbx) deleted.
- The split was never synced.
- Other tracks edited the repository concurrently; their in-progress state is recorded as repo_frozen warnings.

## Tests

Local (Mac): python3 -m pytest -q at the repository root gives 580 passed, 46 skipped. The runner tests alone (ies134/research/tests, providers/tests) give 128 passed, 5 skipped. The real codex-sandbox probe test passed on macOS.

compute-host (synced tree, conda ai4r-ies-core): full suite 605 passed, 16 skipped in 136 s, including the Linux-only tests (bubblewrap sandbox, /proc kill-script protection, jobrun).

Real Codex dry run research/dryrun_r3_20261026 (gpt-6.1-sol, effort low, 15-minute budget): COMPLETED/PASS/SUPPORTED. The agent ran 125.4 s and used 332,247 tokens, 306,688 of them cached. An earlier attempt failed because the spec lacked legacy/; it used 198,876 tokens and is kept in harden_runner/runs.

Mock RQ-A run on the mini40 split, both servers: COMPLETED/PASS/NO_ADVANTAGE. Preflight took 56 s, the agent 8.9 s, the final evaluation 29 s and the report 13 s. The candidate ran under bubblewrap.

Mock attack run: an mtime-preserving server edit and the salt in the agent's log were both caught; the run was void.

Mock legacy-chain dry run: COMPLETED/PASS/SUPPORTED.

## Not fixed

- methods/vsi2019 tests without the Mendeley data: outside this track's writable directories (integration patch vsi2019_mendeley_policy.patch); the local suite passes now
- AI4R_SLOT_HELD inheritance in ies134/refv1.py (iescore/octave finding): outside this track; ref_slot.sh keeps the same reuse rule
- Integration/iescore/octave findings (case-file paths, UTF-8 writes, registry argv, iescore LICENSE, evaladapter root detection, progress newline, test isolation): other tracks
- Same-user limit on the servers: a tampered rc file runs in every later ssh session (including the check itself) and a process that scrubbed its environment and left its session cannot be attributed; detectable by the content-hash pre-check, not prevented (a forced-command ssh key would need an authorized_keys change)
- Codex read allow-list verified on macOS only; on Linux/Windows the preflight probe decides (fail closed)
- Leak scan limits: relies on ctime; zstd/7z/git packs not decompressed; holdout leaks below fail_at timestamps not flagged; my test runs excluded ~/.claude and ~/.codex on the servers (the RQ-A spec scans them) - the parent should run init+preflight of the real spec and inspect logs/leak_scan.json before starting the study