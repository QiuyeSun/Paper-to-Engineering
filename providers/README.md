# providers: model registry, agent adapters, probe

`providers.yaml` lists the model vendors this toolkit can drive, with endpoints per wire protocol, model ids and
capabilities, a dated price snapshot with its source, harness defaults for retries and concurrency, fallbacks and
policy notes. Fields that could not be checked against a vendor page on 2026-10-25 are listed under `unverified`.

| Provider | Models (API ids) | OpenAI-compatible | Anthropic-compatible | Key variable |
|---|---|---|---|---|
| openai | gpt-6.1-sol, gpt-6-astra, gpt-6-luna | `https://api.openai.com/v1` (Responses, Chat) | - | `OPENAI_API_KEY` or Codex ChatGPT login |
| anthropic | claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5, claude-fable-5-1 | - | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` |
| deepseek | deepseek-flash (V4.1-Flash), deepseek-v4-pro | `https://api.deepseek.com` (Chat, Responses) | `https://api.deepseek.com/anthropic` | `DEEPSEEK_API_KEY` |
| kimi | kimi-k3.1-pro, kimi-k3 | `https://api.moonshot.ai/v1` (Chat, Responses) | `https://api.moonshot.ai/anthropic` | `MOONSHOT_API_KEY` / `KIMI_API_KEY` |
| glm | glm-5.3, glm-5.3-flash | `https://open.bigmodel.cn/api/paas/v4` | `https://open.bigmodel.cn/api/anthropic` | `ZHIPUAI_API_KEY` |
| qwen | qwen3.8-max, qwen3.8-flash, qwen3-coder-next | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `.../apps/anthropic` (unverified) | `DASHSCOPE_API_KEY` |

Keys are read only from environment variables; nothing in this directory stores, prints or logs a key.
`python -m providers validate` walks the whole registry and rejects:

- any field named like a credential (`api_key`, `token`, `secret`, `authorization`, ...);
- any value that looks like a key (`sk-...`, JWTs, GLM `id.secret`, long hex or base64 blobs). A gateway
can replace any base URL with `AI4R_<PROVIDER>_BASE_URL` (for example `AI4R_DEEPSEEK_BASE_URL`); the probe reports
only the variable's name.

```bash
python -m providers validate          # structure check of providers.yaml
python -m providers probe             # keys set/unset, agent CLIs, 1-token check where a key is set
python -m providers probe --no-call   # no network
python -m providers show deepseek
```

## Agent backends (`adapters.py`)

One `AgentTask` (prompt, writable workdir, log dir, provider, model, reasoning effort, timeout) runs on any
backend and returns an `AgentResult` (status, exit code, wall time, token usage, quota telemetry, last message,
command and file-change counts). The research harness (`python -m ies134.research`) uses it.

| Backend | Command | Confinement | Servers | Usage telemetry |
|---|---|---|---|---|
| `codex` | `codex exec --json -m <model> -c model_reasoning_effort=<e> -C <workdir> -` | OS sandbox profile with a read allow-list (`read_roots`, the harness default): only `:minimal`, the workdir (write) and the listed roots are readable; network on, /tmp and the system temp directories (`/var/tmp`, `/private/var/tmp`, `/dev/shm`) denied, `deny_paths` (protocol zone, holdout, other agents' session stores) denied for reading and writing, TMPDIR inside the workdir; user config ignored. Without `read_roots`: the older profile extending `:workspace` (everything readable except `deny_paths`) | direct ssh | `turn.completed` usage plus the session rollout's `token_count` events (plan rate-limit %) |
| `claude` | `claude -p --output-format json --permission-mode dontAsk --settings <sandbox>` | Claude Code's bash sandbox with no excluded command, plus Read/Edit deny rules for `deny_paths` | harness broker (`AI4R_SRV_MODE=broker`); `server_route: direct` is refused | `usage` and `total_cost_usd` of the result object |
| `opencode` | `opencode run --format json -m <provider>/<model> <prompt>` | none (OPENCODE_PERMISSION only) | direct ssh | JSON events (format undocumented) |
| `mock` | `providers/mock_agent.py` | - | direct or broker | scripted |

The harness re-checks the write scope after every session; a backend sandbox is a first line, not the proof.

Read scope.  For a study with a secret holdout (`protocol.holdout_list` or `server_forbidden_names` in the spec),
the research harness requires an enumerable read scope, which only the Codex allow-list provides: preflight refuses
`claude`, `opencode` and `mock` (and Codex with `read_policy: workspace`) unless the spec sets
`agent.options.allow_unsandboxed_reads: true`.  For Codex it then probes the exact profile with `codex sandbox`
(protocol copies, a canary in `logs/` and in each system temp directory, the repository and every existing
agent-state path such as `~/.claude`, `~/.codex/sessions`, `~/.gemini` unreadable; the workdir writable, `logs/`,
the home and the system temp directories not; `ssh 127.0.0.1` refused) and leak-scans every readable file that
changed since the salt existed, plus what the Codex process itself reads into the model's context: CODEX_HOME
without its transcript and app-state stores (global `AGENTS.md`, memories, rules, skills, plugins) and the
project's `AGENTS.md` files (`ies134/research/secrecy.py`).  `:minimal` alone left `/private/var/tmp` readable
and writable on macOS (review round 4), hence the explicit deny entries.  Network is on, so loopback services are
reachable from the sandbox: a local service that runs as the user and executes or serves files (sshd with key
login, a notebook server, an agent app's local API) would bypass the read allow-list; the probe covers sshd only.  The allow-list for the agent is
built from the `python3`/`python` it finds on PATH (installation prefix and user site), `/opt/homebrew`,
`/usr/local`, the Command Line Tools, `~/.ssh` (direct server route), the shell rc files and `agent.read_roots`.
Verified with `codex sandbox` 0.164 on macOS (seatbelt): python with numpy, ssh to the servers and git work, the
home directory, /tmp and every unlisted path are unreadable.  The Linux sandbox of Codex has not been tried with
the allow-list.

Process control is the same for every backend:

- The agent runs in its own process group (a POSIX session or a Windows process group).
- That group and its whole descendant tree (also children in their own sessions, as Codex starts its commands) are killed on timeout, on SIGINT, SIGTERM or SIGHUP to the harness, on any exception, and at interpreter exit (atexit), so an agent never outlives the harness.
- Processes that left the tree, for example a command backgrounded in its own session that was reparented to init, are found by the session's run mark `AI4R_AGENT_RUN_MARK` in their environment. A process that scrubbed its environment is found instead by a cwd inside the workdir, if it started during the session. Linux reads `/proc`; macOS uses `ps -E` and `lsof`. Either way such processes are killed whenever the session ends, also after a normal exit. The variable name avoids KEY, SECRET and TOKEN, which Codex strips from command environments.
- Codex on macOS: a leftover that scrubbed its environment, left the workdir and its session still runs under the session's sandbox profile. `sandboxed_session_processes` finds such processes with `sandbox_check` (libsandbox): reading the run's `logs/` is denied to them and writing the workdir is allowed, which no app sandbox or browser helper matches. They are killed with the others; anything of the session still alive after the sweep is reported in the result's events (`leftover_processes_alive`), and the research harness then flags the run PROTOCOL_UNVERIFIED. Linux has no equivalent check; there the server-side process audit of the research harness covers the servers.
- A provider usage-limit or quota error gives status `quota`, which the harness reports as BUDGET_STOP.
- A transient provider error ("Selected model is at capacity", overloaded, HTTP 429 without a usage-limit message,
  5xx, provider-side timeouts or dropped streams) gives status `transient`, reported as CRASH like `error`. Only the
  agent CLI's structured provider error events (turn.failed / error) count, never stderr or the last message.
  Retrying is opt-in: `task.extra` `transient_retries` (0-3, default 0) with `transient_backoff_s` retries in the same
  workdir within the session's time budget (logs `<label>.attemptN.*`, `AgentResult.attempts`). paperflow.read.run
  opts in with 3; the research harness keeps one attempt per session, so its exec statuses are unchanged.

### Codex with other vendors

Codex speaks the OpenAI Responses protocol. For a vendor with a Responses endpoint, `CodexBackend` adds
`-c model_provider=<p> -c model_providers.<p>={name, base_url, env_key, wire_api="responses"}` from the registry.
The `env_key` is the key variable that is actually set; for example, Kimi accepts `MOONSHOT_API_KEY` or
`KIMI_API_KEY`. The equivalent `~/.codex/config.toml` entry is:

```toml
[model_providers.deepseek]           # also: kimi -> base_url "https://api.moonshot.ai/v1", env_key "KIMI_API_KEY"
name = "deepseek"
base_url = "https://api.deepseek.com"
env_key = "DEEPSEEK_API_KEY"         # the key stays in the environment
wire_api = "responses"
```

GLM and Qwen document only Chat Completions endpoints; drive them with opencode or Claude Code, or put a gateway
that serves the Responses protocol in front of them.

### Claude Code with Anthropic-compatible vendors

Server access: Claude Code's sandbox sends network traffic through a proxy that cannot carry ssh. Excluding
`python3 tools/srv.py` from the sandbox would also unsandbox arbitrary Python. Server tasks therefore use the
research harness's file-queue broker (see `research/README.md`): srv.py writes each request into
`<workdir>/.srvq`, and the harness runs it outside the sandbox with its own ssh access. Because the harness reads
with its own privileges, the broker's sync refuses symbolic links and files with several hard links, so a link
planted in the candidate cannot carry a protocol file to a server. So far this route has been exercised end to
end only with the mock agent against compute-host. Run one short dry run with `backend: claude` before a long study.
Claude Code's Read/Edit deny rules do not stop a bash `cat` outside its sandbox's read restrictions [S], so a
study with a secret holdout refuses this backend unless `agent.options.allow_unsandboxed_reads` is set.  Use the
Codex backend, whose OS sandbox applies the read allow-list to every process; `codex sandbox` 0.164 also refuses
reads through symlinks and hard-link creation.

`ClaudeCodeBackend` sets, for the child process only, `ANTHROPIC_BASE_URL` (the registry's anthropic endpoint),
`ANTHROPIC_AUTH_TOKEN` (the vendor key), `ANTHROPIC_MODEL` and the `ANTHROPIC_DEFAULT_*_MODEL` /
`CLAUDE_CODE_SUBAGENT_MODEL` aliases. DeepSeek, Kimi, GLM and Qwen each publish such a setup. Anthropic states it
does not support routing Claude Code to non-Claude models through a gateway, so qualify such a combination with the
same harness before relying on it.

### opencode (optional)

Install: `curl -fsSL https://opencode.ai/install | bash`, or `npm install -g opencode-ai`; on Windows WSL is
recommended (`choco install opencode` and `scoop install opencode` also exist). DeepSeek and Moonshot are built-in
providers; GLM and Qwen use a custom provider block in `opencode.json`:

```json
{"provider": {"qwen": {"npm": "@ai-sdk/openai-compatible", "name": "Qwen",
  "options": {"baseURL": "https://dashscope.aliyuncs.com/compatible-mode/v1", "apiKey": "{env:DASHSCOPE_API_KEY}"},
  "models": {"qwen3.8-max": {"name": "Qwen3.8-Max"}}}}}
```

## Policy notes

- Subscription coding plans are for interactive use. Bailian's Coding Plan forbids automation scripts, custom
  backends and non-interactive batch calls; GLM's plan quota applies only inside the listed tools. Unattended
  research runs use pay-as-you-go keys.
- `qwen3-coder-next` has no function calling on Model Studio, so it cannot drive an agent loop there.
- On quota or budget exhaustion the harness stops and saves; it never switches to a paid fallback by itself
  (`policy.auto_fallback: false`).
- The direct client (`http_client.py`) never sends temperature, top_p or top_k: current Anthropic models reject them.
