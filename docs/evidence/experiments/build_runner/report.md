<!-- Saved by parent from subagent return. -->

build_runner: multi-model agent runner, 240-minute research harness, real Codex dry run (2026-10-25). Nothing committed; parent commits.

0. OUTCOME
- providers/: registry for 6 vendors (openai, anthropic, deepseek, kimi, glm, qwen); runner-agnostic adapters (codex, claude, opencode, mock); a stdlib HTTP client for single calls; and a probe. Entry point: `python -m providers probe|validate|show`.
- ies134/research/: `python -m ies134.research init|preflight|run|finalize|status`, implementing C_整体执行设计 §5-§7. It covers:
  - the protocol zone and the candidate zone, with contract hashes;
  - the 240-minute schedule scaled to the budget, with a hard stop;
  - telemetry;
  - flock job slots on the servers;
  - a deterministic final evaluation;
  - the three-field status, and a report.
- research/: templates (a generic spec, the RQ-A 240-minute spec with A1-A5, the dry-run spec, the task prompt, jobrun.sh), plus a README and a .gitignore. The run directory research/dryrun_20261025/ is 320 KB.
- Real dry run (Codex gpt-6.1-sol, reasoning effort low, Mac driving compute-host):
  - result: exec COMPLETED | validation PASS | conclusion SUPPORTED;
  - the agent ran for 65.3 s and used 227,030 tokens (201,856 of them cached input);
  - zero write-scope breaches, and all contract hashes were equal before and after.
- Codex sessions used: 2 in total. Session 1 found two harness defects; both are fixed, and session 2 re-verified them.
- Tests: 32 unit tests (14 providers, 18 harness, no network). They pass on the Mac (Python 3.9.12) and on compute-host (Python 3.11.17, env ai4r-ies-core).

1. PROVIDERS
Registry fields:
- per provider: key_env (variable names only), endpoints by protocol (openai-chat, openai-responses, anthropic), alt_endpoints, and how Codex, Claude Code and opencode reach the provider;
- per model: context, max_output, tools, structured_output, and a price snapshot with its source and date;
- also: fallback, notes on plan terms, sources, and a list of unverified fields.

Global settings:
- `policy.auto_fallback: false`: on budget or quota exhaustion the harness stops; it never switches to a paid fallback.
- `harness_defaults`: these are our own retry and concurrency settings, not vendor limits.
- `AI4R_<PROVIDER>_BASE_URL`: overrides a base URL for a gateway. The probe reports only the variable name, never its value.

Facts verified on 2026-10-25 [W]:
- OpenAI
  - gpt-6.1-sol, gpt-6-astra and gpt-6-luna: 1.05M context, 128K output; $2/$10, $10/$50 and $0.10/$0.50 per million tokens.
  - There is no gpt-6-sol model id; I kept it as an alias of gpt-6.1-sol.
- Anthropic
  - claude-opus-5-5 $4/$20, claude-sonnet-5-5 $2/$10, claude-haiku-5-5 $0.10/$0.50, claude-fable-5-1 $10/$50 (source: the claude-api skill's model table [F]).
  - temperature, top_p and top_k are rejected since 2026-10-21, so the HTTP client never sends them.
- DeepSeek
  - deepseek-flash (V4.1-Flash-1017) and deepseek-v4-pro: 1M context, 384K output.
  - Base URL https://api.deepseek.com; Anthropic-compatible endpoint /anthropic; the Responses API is supported.
  - Peak and off-peak USD prices are recorded in the yaml.
- Kimi
  - kimi-k3.1-pro and kimi-k3, 1M context.
  - Base URL https://api.moonshot.ai/v1 (Chat and Responses); Anthropic-compatible endpoint /anthropic.
  - Prices are unverified.
- GLM
  - glm-5.3: 1M context, 128K output, function calling and structured output.
  - Base URL https://open.bigmodel.cn/api/paas/v4; Anthropic-compatible endpoint /api/anthropic.
  - Prices are unverified.
- Qwen
  - qwen3.8-max and qwen3.8-flash exist; there is no bare "qwen3.8" API id.
  - qwen3-coder-next has no function calling on Model Studio.
  - The Bailian Coding Plan bans automation (the clause is quoted in the yaml).

Adapters:
- codex
  - Command: `codex exec --json --skip-git-repo-check -C <candidate> -m M -o ... --ignore-user-config -c approval_policy="never" -c default_permissions="ai4r_candidate" -c permissions.ai4r_candidate={extends=":workspace", network={enabled=true}, filesystem={":slash_tmp"="deny"}} -c model_reasoning_effort=... -`
  - TMPDIR and TMPPREFIX point inside the candidate.
  - `--sandbox` is not passed because it would revert to the legacy sandbox settings. The user config is ignored because it sets full-access defaults.
  - I checked the confinement with `codex sandbox` (ssh works; /tmp and $HOME writes are denied) and with `codex debug prompt-input`.
  - Other vendors are wired through `[model_providers]` entries with `env_key`.
  - Usage comes from turn.completed events plus the session rollout's token_count events, which include the plan rate-limit percentage.
- claude
  - `claude -p --output-format json --permission-mode dontAsk --settings <sandbox>`, with vendors routed through ANTHROPIC_BASE_URL and AUTH_TOKEN.
  - ssh is excluded from the bash sandbox, whose proxy cannot carry raw TCP.
- opencode: optional.
- mock: used by the tests.
- Probe on the Mac: no key variables are set, so no 1-token calls were made. ANTHROPIC_BASE_URL is set and is shown as "value hidden". Installed CLIs: codex 0.164 (logged in via ChatGPT), claude 2.1.263, gemini 0.44.1.

2. HARNESS
- init
  - Creates research/<run_id>/{contract, candidate, logs, report}.
  - Renders the spec and the prompt; @{placeholders} are used so shell ${VAR} survives.
  - Copies the repository subset into candidate/ai4r-ies134 and writes the tools (srv.py, jobrun.sh, servers.json).
  - Hashes three groups into contract/hashes.json: contract, candidate_frozen and repo_frozen. repo_frozen has a fail|warn|off policy.
- preflight
  - Starts the clock.
  - Checks the spec, hashes, backend, login or key, model, and each server (env, flock, timeout, load, disk).
  - Ships the code as a tar stream over ssh and verifies every file by sha256 (no rsync, so openrsync's silent skips are avoided).
  - Records the server's frozen hashes and a scope marker, then makes contract/ read-only.
- run
  - One agent session, killed at the 165/240 mark.
  - Takes a local scope snapshot before and after, freezes the candidate by hash, re-checks the server's frozen copy, then runs the deterministic final evaluation.
- finalize
  - Re-checks the hashes, the candidate after freeze, local and server scope, and the server's frozen copy.
  - Computes the three-field status and writes report.json and report.md.
  - It records once: later calls only do housekeeping (--prune-candidate-copy, --cleanup-remote) unless --force.
- Mapping to the three fields
  - ACCEPT and ACCEPT_WITH_LIMIT_FLAGS → PASS; REJECT_REGRESSION → FAIL_REGRESSION; REJECT_PHYSICS → FAIL_RESIDUAL; REJECT_PLAUSIBILITY → FAIL_PLAUSIBILITY; NOT_EVALUABLE → NOT_EVALUATED.
  - Agent ok, timeout, error, unavailable → COMPLETED, BUDGET_STOP, CRASH, ENV_ERROR.
  - Any protocol breach → FAIL_REGRESSION and INCONCLUSIVE.
  - The conclusion comes from the spec rule (T2, overall, validation_status or decision). The agent's claim is only checked for consistency.
- jobrun.sh: N flock slots in ~/.ai4r_locks, its own TMPDIR, BLAS threads (default 1), `timeout -k 10`.

3. DRY RUNS [R]
Mock backend driving real compute-host commands (scratch run):
- The five steps took 19.4 s; the final evaluation took 2.4 s.
- Result: COMPLETED | PASS | SUPPORTED.
- repo_frozen raised a warning because another session edited cases/registry.yaml during the run.

Codex session 1 (archived in design_claude_2026-10-25/experiments/build_runner/session1_dryrun_20261025):
- Agent time 82.1 s; 281,373 tokens (244,352 of them cached).
- Two defects found:
  - zsh writes here-documents under /tmp, which the sandbox denies. Fixed with TMPPREFIX.
  - A housekeeping re-finalize flagged WALL_BUDGET_EXCEEDED. finalize is now record-once.

Codex session 2 = research/dryrun_20261025:
- Result: COMPLETED | PASS | SUPPORTED. The agent's claim (T2_ALL_PASS: yes) matches the evaluation.
- Time: 1.654 of 20 min elapsed at report.
  - Phases: preflight 1.7 s, agent 65.5 s (of 816 s allowed), final evaluation 2.4 s, report 0.4 s.
- Tokens: input 225,468 (201,856 cached), output 1,562, total 227,030.
- Commands: 9, all with exit code 0.
- Plan window: 15% → 15%.
- Files the agent wrote: notes.txt and results/out/legacy_abc1/validation_report.json.
- Hashes: all groups equal; the candidate was unchanged after freeze; the server's frozen copy was unchanged.
- Write scope: 0 breaches. There were 3 warn-policy changes in the live repository, all my own harness edits.
- Final evaluation (fresh evaluate plus build-report on a copy of the agent's run):
  - overall ACCEPT;
  - T1 pass: 36 of 47 bitwise equal, max absolute difference 4.27e-9, max normwise relative difference 2.30e-10;
  - T2 pass: 49 gated checks, 0 failed. Worst margin is T2-HC-TEMP-LEGACY at 4.57e-4 K against a 1e-3 K threshold (ratio 0.457);
  - T3 OK (strict: OK_WITH_LIMIT_VIOLATIONS).

4. FINDINGS
- F1: Codex confinement needs a -c permission profile plus --ignore-user-config.
- F2: Sandboxed zsh needs TMPPREFIX.
- F3: A low-effort Codex run of this task takes about 1 minute and about 225-280K input tokens, roughly 90% cached.
- F4: jobrun's default of 1 BLAS thread breaks bitwise equality with R1. T1 still passes; `--threads inherit` is needed for the T1 "bitwise" criterion.
- F5: Repository drift from concurrent sessions forces the warn policy until evaluator/ and cases/ are tagged.
- F6: Vendor facts that change the plan: no gpt-6-sol id; no function calling on qwen3-coder-next; the Bailian ban on automation; GLM and Qwen have no documented Responses endpoint; Claude Code's sandbox blocks raw ssh.

5. HYGIENE
- On compute-host, work/build_runner/ was deleted entirely; no /tmp/ai4r_* directories are left.
- ~/.ai4r_locks/slot.1 (0 bytes) was kept on purpose as the shared slot directory.
- gpu-host was not touched.

6. OPEN ISSUES
- Add providers/tests and ies134/research/tests to pyproject testpaths. Optionally add a research subcommand to ies134/cli.py.
- The dry-run artifacts contain local absolute paths (<HOME>, <HOME>). A scan found no keys, IPs or email addresses. Scrub them before the public release.
- RQ-A still needs the frozen D-H2000 split and the deterministic holdout script (scan/rqa_final_eval.py).
- Not exercised: claude and opencode end to end, provider 1-token calls, gpu-host, Windows.
- Kimi, GLM and Qwen prices are unverified.
- One agent session per run.

## Tests

32 unit tests, none of them needing the network: 14 in providers/tests/test_providers.py and 18 in ies134/research/tests/test_research.py.
- Results: all 32 pass on the Mac (Python 3.9.12, `python3 -m pytest -q providers/tests ies134/research/tests`) and on compute-host (Python 3.11.17, conda env ai4r-ies-core; staged copy, then removed). pyflakes reports nothing on the new packages.
- Integration, mock backend driving real compute-host commands: COMPLETED/PASS/SUPPORTED.
- Real Codex dry runs: session 1 COMPLETED/PASS/SUPPORTED, and it found two defects, both fixed. Session 2 (research/dryrun_20261025) COMPLETED/PASS/SUPPORTED: agent 65.3 s, 227,030 tokens, 0 failed commands, 0 scope breaches, all hashes equal.
- What the unit tests cover:
  - `providers.yaml` validates, models and aliases resolve, and probe output never contains a key or an overridden URL.
  - Request shapes for both protocols, with no sampling parameters sent; retry on 429; key masking.
  - The Codex command keeps the sandbox profile, effort and env_key and never passes `--sandbox`; TMPPREFIX is set.
  - Parsing of the Codex event stream and session rollout, and of Claude Code's JSON result.
  - Mock agent run and timeout kill.
  - Schedule scaling; all templates validate; spec errors are reported; hash-group policies; per-root snapshot excludes; every validation-report verdict maps to the right status.
  - End to end init → preflight → run → finalize: the normal pass, a write outside candidate/, tampering with the frozen evaluator copy, the deadline kill (BUDGET_STOP), an edit after freeze, refusals (no preflight, a second session), and a second finalize keeping the recorded report.

## Files changed

- <ROOT>/ai4r-ies134/providers/__init__.py
- <ROOT>/ai4r-ies134/providers/__main__.py
- <ROOT>/ai4r-ies134/providers/providers.yaml
- <ROOT>/ai4r-ies134/providers/registry.py
- <ROOT>/ai4r-ies134/providers/http_client.py
- <ROOT>/ai4r-ies134/providers/adapters.py
- <ROOT>/ai4r-ies134/providers/mock_agent.py
- <ROOT>/ai4r-ies134/providers/probe.py
- <ROOT>/ai4r-ies134/providers/README.md
- <ROOT>/ai4r-ies134/providers/tests/test_providers.py
- <ROOT>/ai4r-ies134/ies134/research/__init__.py
- <ROOT>/ai4r-ies134/ies134/research/__main__.py
- <ROOT>/ai4r-ies134/ies134/research/cli.py
- <ROOT>/ai4r-ies134/ies134/research/spec.py
- <ROOT>/ai4r-ies134/ies134/research/timeline.py
- <ROOT>/ai4r-ies134/ies134/research/contract.py
- <ROOT>/ai4r-ies134/ies134/research/servers.py
- <ROOT>/ai4r-ies134/ies134/research/finaleval.py
- <ROOT>/ai4r-ies134/ies134/research/report.py
- <ROOT>/ai4r-ies134/ies134/research/tests/test_research.py
- <ROOT>/ai4r-ies134/research/README.md
- <ROOT>/ai4r-ies134/research/.gitignore
- <ROOT>/ai4r-ies134/research/templates/spec_template.yaml
- <ROOT>/ai4r-ies134/research/templates/spec_rqa_heat_methods.yaml
- <ROOT>/ai4r-ies134/research/templates/spec_dryrun_legacy_chain.yaml
- <ROOT>/ai4r-ies134/research/templates/task_prompt.txt
- <ROOT>/ai4r-ies134/research/templates/jobrun.sh
- <ROOT>/ai4r-ies134/research/dryrun_20261025/ (contract/, candidate/{TASK.txt,notes.txt,results/,tools/}, logs/, report/ incl. report.md, report.json, final_eval/)
- <ROOT>/design_claude_2026-10-25/experiments/build_runner/build_runner.report.txt
- <ROOT>/design_claude_2026-10-25/experiments/build_runner/session1_dryrun_20261025/ (archived Codex session 1 run dir)

## Key findings

- **F1** (R+W) With codex 0.164, writes are confined by a -c permission profile (extends :workspace, network on, :slash_tmp denied) plus --ignore-user-config. Passing --sandbox would silently fall back to the legacy settings, and the user's global config defaults to :danger-full-access. — `codex sandbox -P ai4r` test: workspace write OK, ssh to compute-host OK, /tmp and $HOME writes denied; `codex debug prompt-input` shows workspace-write, network enabled, approval never; learn.chatgpt.com/docs/permissions; ~/.codex/config.toml default_permissions — The harness's Codex backend uses this profile. The dry run made 0 writes outside candidate/.
- **F2** (R) Sandboxed zsh puts here-documents under /tmp/zsh*, which the sandbox denies. Setting TMPPREFIX inside the workspace fixes it. — Codex session 1 logs show 'can't create temp file for here document'; reproduced with codex sandbox outside /tmp; with the fix, session 2 had 0 failed commands — All backends now set TMPDIR and TMPPREFIX to candidate/.tmp.
- **F3** (R) Real dry run on compute-host, judged by the deterministic final evaluation: COMPLETED/PASS/SUPPORTED. The agent ran 65.3 s of the 816 s it was allowed. T2: 49 gated checks, 0 failed; worst margin T2-HC-TEMP-LEGACY 4.57e-4 K against 1e-3 K. T1 pass, T3 OK. — research/dryrun_20261025/report/report.md, report.json, logs/agent_result.json, report/final_eval/reevaluate/out/final_eval/validation_report.json — The harness and Codex run end to end within budget. The agent's claim matches the deterministic verdict.
- **F4** (R) Codex telemetry for one low-effort session: 225-281K input tokens, about 88-90% cached; 1.6-2.0K output tokens. The weekly plan window stayed at 15%. Telling the agent to print only the fields it needs cut tokens by 19%. — logs/agent_result.json in session 1 (archived) and session 2 — Gives the baseline for budgeting 240-minute runs; quota consumption is negligible.
- **F5** (R) jobrun's default of OPENBLAS_NUM_THREADS=1 makes run-legacy differ from R1 by up to 4.27e-9 (36 of 47 key numbers bitwise equal). T1 still passes (normwise 2.3e-10 <= 1e-9). — validation_report T1 block (same_class false) and run.json threads_env_octave=1 in report/final_eval — The D-T1 'bitwise with R1 under default threads' criterion needs `srv.py run --threads inherit`.
- **F6** (R) Other sessions edit the live repository during runs (for example cases/registry.yaml mid-run), so the live-repo frozen check reports external drift. — Mock integration run warning; session 2 watch_local warnings — Run on a frozen candidate copy with repo_policy warn. Switch it to fail once evaluator and cases are tagged.
- **F7** (W) Vendor facts that change the plan: there is no gpt-6-sol id (the model is gpt-6.1-sol). qwen3-coder-next has no function calling on Model Studio. The Bailian Coding Plan bans automation. GLM and Qwen document no Responses endpoint, which Codex needs. Claude Code's sandbox cannot carry ssh. Anthropic does not support Claude Code with non-Claude models. — developers.openai.com/api/docs/models; help.aliyun.com (qwen3-coder-next, coding-plan-quickstart); docs.bigmodel.cn; code.claude.com sandboxing and llm-gateway pages — Recorded in providers.yaml and the adapters. Client-side agents should use DeepSeek or Kimi through Codex, or GLM and Qwen through opencode or Claude Code.
- **F8** (R) Defect found and fixed: re-running finalize for housekeeping recomputed the report and flagged WALL_BUDGET_EXCEEDED. finalize is now record-once. — The archived session1_dryrun_20261025/report/report.json carries the flag; a unit test covers the fix — Committed reports reflect the run's actual report phase.

## Open issues

- Parent: add "providers/tests" and "ies134/research/tests" to pyproject.toml testpaths. Optionally add a `research` subcommand to ies134/cli.py that delegates to ies134.research.cli.main; I did not edit cli.py.
- Several files in research/dryrun_20261025 contain local absolute paths (<HOME>/..., <HOME>/...): TASK.txt, task_prompt.txt, agent_result.json, scope_local.json and report.json. A scan found no keys, IPs or email addresses. Scrub these files or exclude research/dryrun_* before the public release.
- The RQ-A template has TODOs: the frozen D-H2000 dev/holdout split (T7), and a deterministic holdout script (scan/rqa_final_eval.py) that writes a validation_report-like JSON with overall and decision.
- Not exercised: the Claude Code and opencode backends end to end; provider 1-token probes (no key variables are set locally); gpu-host; Windows. The code paths are written to be portable, and jobrun.sh is Linux-server-only by design.
- Kimi, GLM and Qwen prices and several of their capability fields are unverified, because the vendor pages did not render or were blocked.
- Only one agent session per run; agent.max_sessions is validated but not used for separate repair sessions.
- ~/.ai4r_locks/slot.1 (0 bytes) was left on compute-host on purpose as the shared job-slot directory.

## Independent review (major_issues)

build:runner review: read-only, nothing edited. Verdict: major issues.

What checks out [R, rerun by me]:
- The 32 unit tests pass on the Mac (Python 3.9.12).
- `python -m providers validate` is OK (6 providers).
- The dry-run numbers in research/dryrun_20261025 match the artifacts:
  - agent 65.306 s; tokens 227,030 total, 201,856 cached; 9 commands, all exit 0; plan 15%→15%;
  - T1: 47 checked, 36 bitwise equal, max abs diff 4.27e-9, normwise 2.30e-10;
  - T2: 49 gated, 0 failed; worst margin T2-HC-TEMP-LEGACY at 4.57e-4 against 1e-3;
  - T3: OK / OK_WITH_LIMIT_VIOLATIONS.
- The archived Codex session 1 matches the report: 82.1 s, 281,373 tokens, the zsh here-document /tmp denial, and the WALL_BUDGET_EXCEEDED flag.
- compute-host cleanup is confirmed: work/build_runner is gone, no /tmp/ai4r_* directories, only ~/.ai4r_locks/slot.1 left.
- Codex confinement, tested with `codex sandbox -P ai4r_candidate` and the adapter's exact profile:
  - the workspace is writable;
  - $HOME, /tmp, ~/ARIS and ~/.codex are denied;
  - the macOS per-user temp dir is denied only when TMPDIR is redirected into the workspace, so the adapter's tmp_env is load-bearing.
- The Anthropic prices and the temperature/top_p/top_k rejection match the claude-api skill table.
- The Claude CLI flags used (--effort, --permission-mode dontAsk, --settings, --allowedTools) exist.
- F4 (1-thread BLAS differs from R1) has supporting provenance in cases/reference/R1 ("1-thread BLAS runs differ by <=3.6e-9").
- Boundaries: legacy/ and Demo/ are untouched, ies134/cli.py is untouched, and there are no secrets in the new source files.

HIGH:
1. The final evaluation is not tied to the frozen candidate (cli.py:293; finaleval.py:68; servers.py:76).
   - The harness never re-syncs or verifies the server copy after the freeze. The final eval runs the agent-synced <root>/ai4r-ies134 and <root>/tools/jobrun.sh; only the frozen subtrees are hash-checked.
   - The final-eval path relies on code that is not frozen: ies134/evaluate.py (the dry-run spec calls `python -m ies134 evaluate`), scan/, and jobrun.sh.
   - This contradicts research/README.md:26 ("final evaluation ... on the frozen candidate only").
2. The RQ-A template's protocol zone is incomplete (spec_rqa_heat_methods.yaml:101/128/97).
   - scan/rqa_final_eval.py is not frozen, and the task allows writes under scan/.
   - The holdout split is read from the agent's repo copy (cases/dataset is not frozen and is copied into the candidate), so the agent can read and edit the holdout. The contract/data copy is never used.

MEDIUM:
3. A failed final-eval step still yields COMPLETED / PASS / SUPPORTED (finaleval.py:80, report.py:56; reproduced).
4. The agent survives harness interruption (adapters.py:187).
   - Only TimeoutExpired is handled, and start_new_session detaches the agent from Ctrl-C and SIGHUP.
   - The one-session guard checks only the candidate_frozen checkpoint, so a second `run` starts a second agent.
   - Remote jobs are not stopped at the freeze.
   - The kill path was tested only with the mock backend.
5. The server_scope check fails open on ssh failure: ssh_rc is ignored (servers.py:231; reproduced).
6. The slot semaphore is not host-wide. jobrun uses ~/.ai4r_locks, while scan/ref_run_one.sh:22 uses /tmp/ai4r_ref_v1_slots_$USER, so compute-host can run 12+12 jobs.
7. Windows: there is no `*.sh eol=lf` in .gitattributes. A CRLF jobrun.sh shipped verbatim would break every server job.
8. The Claude backend likely cannot reach the servers: only `ssh *` is excluded from the sandbox, but the prompt requires `python3 tools/srv.py`, whose ssh child stays sandboxed (adapters.py:339). [S]

LOW:
9. `preflight --force` after the run resets the remote baselines and the scope marker, hiding earlier tampering (cli.py:169).
10. The hard stop is enforced for the agent only: hard_stop() is unused, and ssh timeout +960 s plus jobrun's 900 s slot wait allow about a 16-minute overrun.
11. The Codex env_key uses key_env[0], not the variable actually set (adapters.py:240; affects Kimi and GLM).
12. The registry key-leak check misses `api_key` fields and keys not starting with sk- (registry.py:117; reproduced).
13. `finalize --force` after `--prune-candidate-copy` voids the run.
14. The delivered harness code differs from the code that produced dryrun_20261025.
    - cli, contract, report, servers and test_research hashes differ from the init manifest.
    - contract.py was edited mid-run; the other files were edited at 20:38:08, after finalize.
    - The servers.py diff is cosmetic; the others were not shown.
15. Run artifacts contain local absolute paths: the codex rollout path, <HOME> (10 times), <HOME> (41 times). There are no secrets.
16. Test gaps: testpaths omits both new test dirs. servers.py (sync, manifest parsing, rpath, safe_extract, fetch, scope_check), jobrun.sh, the server branch of final_eval and cleanup_remote have no tests.

INFO: auto_fallback and max_sessions are declarative only; quota exhaustion shows up as CRASH.

Recommended before the RQ-A run:
- Run the final eval from a harness-owned tree pushed by the harness and verified file by file: the frozen candidate, frozen paths taken from the contract, tools from the templates.
- Freeze or move out of the candidate the RQ-A eval script and the split.
- Gate validation on step success.
- Add try/finally kill handling and an agent_started checkpoint.
- Make server_scope fail closed.
- Unify the lock directory.
- Add .gitattributes eol rules.
- Re-run the dry run on the final code.

Files reviewed:
- <ROOT>/ai4r-ies134/providers/{registry,adapters,http_client,probe,mock_agent}.py and providers.yaml
- <ROOT>/ai4r-ies134/ies134/research/{cli,contract,servers,finaleval,report,spec,timeline}.py
- <ROOT>/ai4r-ies134/research/templates/*
- <ROOT>/ai4r-ies134/research/dryrun_20261025/
- <ROOT>/design_claude_2026-10-25/experiments/build_runner/session1_dryrun_20261025/

- [high] ies134/research/cli.py:293: The final evaluation is not tied to the frozen candidate, although research/README.md:26 says "the final evaluation and the report run on the frozen candidate only". _final_eval (cli.py:293-306) never re-syncs or re-verifies the server copy after the freeze. finaleval.py:68-69 runs servers.run() on whatever <root>/ai4r-ies134 and <root>/tools the agent last pushed with `srv.py sync`. Only the frozen subtrees are compared (_remote_frozen, cli.py:60-64). So the agent controls code that is not frozen but sits on the final-eval path: the ies134/evaluate.py wrapper (the dry-run spec calls `python -m ies134 evaluate` at spec_dryrun_legacy_chain.yaml:105, and ies134 is not in frozen.paths at line 71), scan/, and the server tools/jobrun.sh that wraps every final-eval command (servers.py:76-79). Also, if the agent edits code locally and never syncs, the code evaluated is not the frozen code. [F] In the dry run this did not matter because the agent edited no code [R]. → Before the final evaluation, push a harness-owned tree to a separate remote directory (e.g. <root>/final/) and verify it per file. That tree is: the frozen candidate snapshot (candidate_freeze.json), with frozen paths overwritten from the contract copy, plus tools/ copied from research/templates and ies134/research/servers.py, never from candidate/tools. Run the final eval from there. Record the remote manifest and compare it with candidate_freeze in finalize; a mismatch means a protocol breach.
- [high] research/templates/spec_rqa_heat_methods.yaml:101: The RQ-A protocol zone is incomplete. (1) The final-eval script scan/rqa_final_eval.py (lines 128-129) is not in frozen.paths (line 101), and the task explicitly allows writing under ai4r-ies134/scan/ (line 20). The header comment and research/README.md:31 both say the script must be frozen. (2) The holdout split is read from "$AI4R_RUN_OUT/../ai4r-ies134/cases/dataset/DH2000_split.json", inside the agent-synced repo copy. cases/dataset is not frozen. copy_repo (line 97) ships all of cases/ into the candidate, so the agent can read and edit the holdout list, against "never used before the freeze". contract_files copies the split into contract/data, but the final eval never reads that copy. The build_runner report lists the script as missing but does not flag this gap. → Add scan/rqa_final_eval.py (and any helper it imports) and the split to frozen.paths, or better, keep the holdout out of candidate/ entirely. Ship contract/data/DH2000_split.json to the server through the harness-owned final-eval tree, and pass that path to the script. Exclude cases/dataset/*holdout* from copy_repo, and have validate_spec reject a final_eval command that references non-frozen repo paths.
- [medium] ies134/research/finaleval.py:80: A failed final-evaluation step still produces PASS/SUPPORTED. The validation report is used whenever the file exists, whatever the step's exit code (lines 80-86). report.statuses only reacts to a final_eval status of "timeout" (report.py:56-58). Reproduced [R]: statuses(final_eval={status: failed, validation: {overall: ACCEPT, T2: pass}}) returns COMPLETED / PASS / SUPPORTED with no reason. A stale or partly written report, e.g. build-report succeeds and a later command fails, is accepted silently. → Use a step's validation report only when the step status is ok. Otherwise set validation_status=NOT_EVALUATED (or exec_status=CRASH) with a reason. Add a unit test for a failed step that still has a report.
- [medium] providers/adapters.py:187: The agent can outlive the harness, and a second session is then possible. run() handles only subprocess.TimeoutExpired (lines 189-193). popen_group starts the agent in a new session (start_new_session=True, line 77). On Ctrl-C, SIGTERM or SIGHUP to the harness, the agent therefore keeps running unsupervised past the freeze mark and keeps writing candidate/. cmd_run's one-session guard checks only the candidate_frozen checkpoint (cli.py:248-250), so re-running `run` starts a second agent. Separately, nothing stops remote jobs at the freeze: the jobs the agent started keep running under their own timeout (up to 600-2100 s in RQ-A), holding slots and writing out/ while the final eval runs. The kill path was only tested with the mock backend, never with real codex children. → Wrap launch and communicate in try/finally with kill_tree on any exception. Write an `agent_started` checkpoint before Popen and refuse `run` when it exists. At the freeze, kill the run's remote jobs: e.g. have jobrun record PIDs under <root>/out/.jobs and kill those process groups. Avoid broad `pkill -f`.
- [medium] ies134/research/servers.py:231: The server write-scope check fails open. scope_check returns violations=[] when ssh fails, because ssh_rc is recorded but never evaluated (lines 237-240). finalize then reports server_scope ok (cli.py:369-375). Reproduced [R] with ssh stubbed to return rc 255. remote_manifest also returns {} on failure. remote_frozen then reports every file as removed (fail-closed, but mislabelled as tampering instead of ENV_ERROR). → When ssh_rc != 0 (or find fails), mark server_scope as None/unverified with a reason. Treat that as a protocol warning or ENV_ERROR rather than ok. Distinguish an unreachable host from changed files in the remote_frozen check.
- [medium] research/templates/jobrun.sh:12: The job-slot semaphore is not host-wide. jobrun uses ~/.ai4r_locks/slot.N, and its comment at line 6 says the slots are "shared by every job of this user on this host". The ref_v1 scripts in the same repository use /tmp/ai4r_ref_v1_slots_$USER/slot_N (scan/ref_run_one.sh:22, scan/ref_batch_one.sh:13). Harness jobs and ref_v1 jobs can therefore run 12+12 at once on compute-host, a 16-core host, breaking the <=12 / <=24 rule. → Agree on one lock directory for every job script, e.g. AI4R_LOCK_DIR defaulting to ~/.ai4r_locks, and change the scan/ref_* scripts, or have jobrun honour REF_SLOTS's directory. Document it in env/README.
- [medium] .gitattributes:1: Windows portability: the harness ships research/templates/jobrun.sh byte for byte (cli.py:134 copies it; servers.py:146 tars it) and runs it with `bash` on Linux. Nothing forces LF for *.sh: .gitattributes only covers legacy/** and *.xlsx. A Git-for-Windows checkout (core.autocrlf=true by default) produces CRLF, and `set -u\r` / `$'\r'` errors break every server job. The Windows path was never exercised. → Add `*.sh text eol=lf` (and `*.py text eol=lf`) to .gitattributes. As a safeguard, have servers.sync normalise CRLF to LF for *.sh, or have jobrun be written from a Python string.
- [medium] providers/adapters.py:339: The Claude Code backend most likely cannot reach the servers. Only commands starting with ssh/rsync/scp are excluded from the bash sandbox (lines 339-341). The task prompt requires `python3 tools/srv.py ...` as the only route (task_prompt.txt:16-21). srv.py's ssh child would therefore run inside the sandbox, whose proxy cannot carry raw TCP, as the adapter's own docstring says (line 333). [S] The claude backend was not run end to end. → Add `python3 tools/srv.py *` (and `python tools/srv.py *`) to excludedCommands, or configure sandbox network/unix-socket access for ssh. Run one mock-task dry run with backend=claude before offering it.
- [low] ies134/research/cli.py:169: `preflight --force` is allowed after the agent has run. It re-syncs the server (rm -rf ai4r-ies134, then re-extract) and rewrites logs/remote_frozen.json and the scope marker (lines 213-219). That resets the baselines that finalize compares against, so earlier server-side tampering is hidden. → Refuse preflight (even with --force) once an agent_started or candidate_frozen checkpoint exists.
- [low] ies134/research/timeline.py:86: The "hard stop" is enforced only for the agent. hard_stop() is never called. Final-eval steps cap the remote timeout, but servers.run adds 960 s to the ssh timeout (servers.py:88), and jobrun waits up to 900 s for a slot (jobrun.sh:11). The final eval can therefore overrun the budget by about 16 min, and an overrun is only flagged as WALL_BUDGET_EXCEEDED afterwards. → Pass `--wait` derived from the remaining time to jobrun, and cap the ssh timeout at st.remaining_s(budget). Or state in the README that the hard stop applies to the agent only.
- [low] providers/adapters.py:240: For other vendors, the Codex backend sets env_key to key_env[0], not to the variable that is actually set. With only KIMI_API_KEY (kimi lists MOONSHOT_API_KEY first) or only GLM_API_KEY set, preflight passes (registry.key_env_set finds the key) but Codex looks for the unset variable, so authentication fails. → Use `self.reg.key_env_set(task.provider) or key_env[0]`.
- [low] providers/registry.py:117: The check for keys written into the registry is ineffective. It searches repr(p) for "api_key:", but repr renders "'api_key': ...", so that never matches; it only catches "sk-" strings. Verified [R]: adding providers.kimi.api_key='abc123' or a GLM-style token yields no error. → Walk the dict: reject keys named api_key/token/secret/authorization, and values matching common key patterns (sk-, eyJ, long hex/base64).
- [low] ies134/research/cli.py:344: Running `finalize --force` after `--prune-candidate-copy` voids a valid run. candidate_after_freeze re-hashes candidate/, whose ai4r-ies134 copy has been deleted (lines 410-415), so it reports removed files and FAIL_REGRESSION. → When the candidate copy has been pruned, compare candidate_repo_manifest.json plus the remaining files against candidate_freeze.json.
- [low] research/dryrun_20261025/logs/candidate_repo_manifest.json:1: The delivered harness code is not the code that produced the published dry run. The sha256 of ies134/research/{cli,contract,report,servers}.py and tests/test_research.py differ from the manifest recorded at init (20:35:09). contract.py was edited mid-run (20:35:39, during the agent phase). cli/report/servers/adapters.py were edited at 20:38:08, after the finalized checkpoint at 20:36:48. The servers.py diff is cosmetic (a line wrap); the others were not shown. The claim that session 2 re-verified the fixes therefore applies to an intermediate version, and the run's own report lists these edits as watch0 warnings. → Re-run the 20-minute Codex dry run (or at least the mock dry run against compute-host) on the final code before committing research/dryrun_20261025 as evidence, or label it as produced by the pre-lint revision.
- [low] providers/adapters.py:322: Run artifacts embed local absolute paths. agent_result.json and report.json store the codex rollout path (<AGENT_STATE>), the argv with /opt/homebrew and <HOME>, and the agent notes with <HOME>/... A scan of research/dryrun_20261025 found <HOME> 10 times and <HOME> 41 times. No keys, emails or IPs were found (8.1.0.2 is a MATPOWER version string). The report acknowledges this, but nothing scrubs it automatically, and the repository is to be published worldwide. → Store the rollout path relative to CODEX_HOME. Add a finalize --redact step, or a pre-publish scrub, that replaces $HOME and remote home prefixes with <HOME>/<REMOTE_HOME>.
- [low] pyproject.toml:6: Test-coverage gaps. testpaths omits providers/tests and ies134/research/tests, so `pytest -q` at the root runs none of the 32 new tests (the report mentions this). These have no tests at all: servers.py (rpath quoting, sync manifest comparison, remote_manifest parsing, safe_extract path-traversal refusal, fetch path validation, scope_check), jobrun.sh, the final-eval server branch, --cleanup-remote, and the real-CLI kill path. These are the security- and resource-critical parts. → Add both test directories to testpaths. Add unit tests with ssh stubbed (subprocess fake) for sync, remote_manifest, scope_check and fetch; a safe_extract test with ../ and symlink members; and a shellcheck or `bash -n` test for jobrun.sh.
- [info] providers/providers.yaml:18: policy.auto_fallback, the fallback lists and agent.max_sessions are declarations only. No code reads auto_fallback; there is simply no fallback code path. validate_spec accepts max_sessions>1 (spec.py:104), but the harness supports exactly one session. Quota exhaustion is not detected and surfaces as CRASH, not as a budget or quota stop. → Have validate_spec reject max_sessions != 1 until multi-session support exists. Map a Codex usage-limit error (from turn.failed/error events) to BUDGET_STOP with a quota reason.
