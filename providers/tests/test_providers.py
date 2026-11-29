"""Registry, direct HTTP client, agent adapters and probe (no network: HTTP goes through a fake opener)."""
import io
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
import urllib.error
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from providers import adapters, http_client, probe  # noqa: E402
from providers.registry import load_registry  # noqa: E402

# The Codex permission profile is the sandbox of the research harness, which supports Linux and macOS hosts only
# (POSIX sandbox paths; on native Windows `python -m ies134 research` refuses). The registry and the HTTP client stay
# tested on Windows.
posix_sandbox = pytest.mark.skipif(sys.platform == "win32", reason="Codex sandbox profile: POSIX paths (research "
                                   "harness: Linux and macOS hosts only)")
SECRET = "sk-test-0123456789abcdef"
KEY_VARS = ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "DEEPSEEK_API_KEY", "MOONSHOT_API_KEY",
            "KIMI_API_KEY", "ZHIPUAI_API_KEY", "GLM_API_KEY", "DASHSCOPE_API_KEY", "ANTHROPIC_BASE_URL",
            "AI4R_DEEPSEEK_BASE_URL"]


@pytest.fixture
def reg(monkeypatch):
    for v in KEY_VARS:
        monkeypatch.delenv(v, raising=False)
    return load_registry()


# ----------------------------------------------------------------------------- registry
def test_registry_valid_and_complete(reg):
    assert reg.validate() == []
    assert set(reg.providers) == {"openai", "anthropic", "deepseek", "kimi", "glm", "qwen"}
    for name, p in reg.providers.items():
        assert p["key_env"] and p["sources"], name
        assert all(ep["base_url"].startswith("https://") for ep in p["endpoints"].values())


def test_resolve_model_and_alias(reg):
    assert reg.resolve_model("gpt-6-sol") == ("openai", "gpt-6.1-sol")
    assert reg.resolve_model("deepseek/deepseek-flash") == ("deepseek", "deepseek-flash")
    assert reg.resolve_model("claude-opus-5-5")[0] == "anthropic"
    with pytest.raises(KeyError):
        reg.resolve_model("no-such-model")


def test_key_status_names_only_and_override(reg, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    monkeypatch.setenv("AI4R_DEEPSEEK_BASE_URL", "https://gateway.invalid/v1")
    assert reg.key_status("deepseek") == {"DEEPSEEK_API_KEY": True}
    ep = reg.endpoint("deepseek", "openai-chat")
    assert ep.base_url == "https://gateway.invalid/v1" and ep.overridden_by == "AI4R_DEEPSEEK_BASE_URL"
    res = probe.probe(reg, do_call=False)
    text = json.dumps(res)
    assert SECRET not in text and "gateway.invalid" not in text
    row = next(r for r in res["providers"] if r["provider"] == "deepseek")
    assert row["call"] == "skipped (--no-call)" and "value hidden" in row["base_url_override"]


def test_validate_flags_written_key(reg):
    reg.providers["deepseek"]["notes"].append(f"key {SECRET}")
    assert any("key" in e for e in reg.validate())


@pytest.mark.parametrize("where,value", [
    ("api_key", "abc123"),                                                   # a key field, any value
    ("token", "plain-looking-value"),
    ("notes", ["0123456789abcdef0123456789abcdef.AbCdEfGhIjKl"]),             # GLM id.secret form
    ("notes", ["eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig"]),       # JWT
    ("notes", ["Bearer abcdefghijklmnopqrstuv"]),
])
def test_validate_flags_key_fields_and_patterns(reg, where, value):
    """Review finding 12: the old check never matched `api_key` fields or non-sk- keys."""
    reg.providers["kimi"][where] = value
    errs = reg.validate()
    assert any(e.startswith("kimi.") and "key" in e for e in errs), errs
    assert "abc123" not in " ".join(errs) and "AbCdEf" not in " ".join(errs)      # values never echoed


def test_registry_has_no_false_positives(reg):
    assert reg.validate() == []


# ----------------------------------------------------------------------------- http client
def test_build_request_shapes():
    url, h, body = http_client.build_request("openai-chat", "https://x.invalid/v1", SECRET, "m", "hi", 1)
    b = json.loads(body)
    assert url == "https://x.invalid/v1/chat/completions" and h["Authorization"] == f"Bearer {SECRET}"
    assert b["max_tokens"] == 1 and "temperature" not in b
    url, h, body = http_client.build_request("anthropic", "https://api.deepseek.com/anthropic", SECRET, "m", "hi", 1)
    b = json.loads(body)
    assert url == "https://api.deepseek.com/anthropic/v1/messages"
    assert h["x-api-key"] == SECRET and h["anthropic-version"] == "2023-06-01"
    assert not {"temperature", "top_p", "top_k"} & set(b)


class FakeResp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_call_parses_usage_and_retries(reg, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    monkeypatch.setattr(http_client.time, "sleep", lambda s: None)
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "busy", {}, io.BytesIO(b"rate limited"))
        payload = {"choices": [{"message": {"content": "OK"}, "finish_reason": "length"}],
                   "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6,
                             "prompt_cache_hit_tokens": 0}}
        return FakeResp(json.dumps(payload).encode())

    r = http_client.call("deepseek", "deepseek-flash", "Reply with OK.", max_tokens=1, registry=reg, opener=opener)
    assert r.ok and r.text == "OK" and r.attempts == 2
    assert r.usage == {"input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 1, "total_tokens": 6}


def test_call_without_key_does_not_touch_network(reg):
    def opener(*a, **k):
        raise AssertionError("network used")
    r = http_client.call("glm", "glm-5.3", "x", registry=reg, opener=opener)
    assert not r.ok and "ZHIPUAI_API_KEY" in r.error


def test_call_anthropic_parse_and_key_masking(reg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", SECRET)
    seen = {}

    def opener(req, timeout):
        seen.update({k.lower(): v for k, v in req.header_items()})
        raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(f"bad key {SECRET}".encode()))

    r = http_client.call("anthropic", "claude-haiku-5-5", "x", registry=reg, opener=opener, retries=0)
    assert seen["authorization"] == f"Bearer {SECRET}"      # AUTH_TOKEN -> Bearer
    assert not r.ok and SECRET not in r.error and "<key>" in r.error


# ----------------------------------------------------------------------------- adapters
def _task(tmp_path, **kw):
    wd, logs = tmp_path / "candidate", tmp_path / "logs"
    wd.mkdir(exist_ok=True)
    base = dict(prompt="do it", workdir=wd, log_dir=logs, model="gpt-6.1-sol", provider="openai",
                reasoning_effort="low", timeout_s=30)
    base.update(kw)
    return adapters.AgentTask(**base)


def test_codex_command_sandbox_and_effort(reg, tmp_path):
    argv, env, stdin = adapters.CodexBackend(reg).command(_task(tmp_path))
    s = " ".join(argv)
    assert argv[1] == "exec" and "--json" in argv and argv[-1] == "-" and stdin == "do it"
    assert "-m gpt-6.1-sol" in s and 'model_reasoning_effort="low"' in s and 'approval_policy="never"' in s
    assert 'default_permissions="ai4r_candidate"' in s and "network={enabled=true}" in s and ":slash_tmp" in s
    assert "-s" not in argv and "--sandbox" not in argv          # --sandbox would revert to legacy settings
    assert argv[argv.index("-C") + 1] == str(tmp_path / "candidate") and "--ignore-user-config" in argv
    assert Path(env["TMPDIR"]).parent == tmp_path / "candidate"
    assert Path(env["TMPPREFIX"]).parent == Path(env["TMPDIR"])     # zsh here-documents stay in the workspace


def test_codex_other_vendor_uses_env_key(reg, tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    argv, env, _ = adapters.CodexBackend(reg).command(_task(tmp_path, provider="deepseek", model="deepseek-flash"))
    s = " ".join(argv)
    assert 'model_provider="deepseek"' in s and 'env_key="DEEPSEEK_API_KEY"' in s
    assert 'base_url="https://api.deepseek.com"' in s and 'wire_api="responses"' in s
    assert SECRET not in s and SECRET not in json.dumps(env)


def test_codex_env_key_is_the_variable_actually_set(reg, tmp_path, monkeypatch):
    """Review finding 11: kimi lists MOONSHOT_API_KEY first; with only KIMI_API_KEY set Codex must use that."""
    monkeypatch.setenv("KIMI_API_KEY", SECRET)
    argv, _, _ = adapters.CodexBackend(reg).command(_task(tmp_path, provider="kimi", model="kimi-k3"))
    assert 'env_key="KIMI_API_KEY"' in " ".join(argv)


@posix_sandbox
def test_codex_denies_protocol_paths(reg, tmp_path):
    deny = [str(tmp_path / "run" / "contract"), str(tmp_path / "repo" / "research" / "rqa")]
    argv, _, _ = adapters.CodexBackend(reg).command(_task(tmp_path, extra={"deny_paths": deny}))
    prof = next(x for x in argv if x.startswith("permissions.ai4r_candidate="))
    assert all(f'"{d}"="deny"' in prof for d in deny) and '":slash_tmp"="deny"' in prof
    with pytest.raises(ValueError):
        adapters.CodexBackend(reg).command(_task(tmp_path, extra={"deny_paths": ['/x"y']}))


def test_codex_parse_events_and_rollout(reg, tmp_path, monkeypatch):
    home = tmp_path / "codex_home"
    rd = home / "sessions" / "2026" / "10" / "25"
    rd.mkdir(parents=True)
    tc = lambda inp, out, pct: {"type": "event_msg", "payload": {  # noqa: E731
        "type": "token_count", "info": {"total_token_usage": {"input_tokens": inp, "output_tokens": out}},
        "rate_limits": {"primary": {"used_percent": pct, "window_minutes": 10080}, "plan_type": "pro"}}}
    (rd / "rollout-2026-10-25T12-00-00-th123.jsonl").write_text(
        "\n".join(json.dumps(e) for e in (tc(10, 1, 9.0), tc(30, 4, 10.0))), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    events = [{"type": "thread.started", "thread_id": "th123"},
              {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 0}},
              {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 2}},
              {"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": "notes.txt"}]}},
              {"type": "turn.completed", "usage": {"input_tokens": 30, "cached_input_tokens": 20, "output_tokens": 4}}]
    task = _task(tmp_path)
    task.log_dir.mkdir(exist_ok=True)
    out = adapters.CodexBackend(reg).parse(task, "\n".join(json.dumps(e) for e in events), "")
    assert out["usage"]["input_tokens"] == 30 and out["usage"]["total_tokens"] == 34
    assert out["events"]["commands"] == 2 and out["events"]["commands_nonzero_exit"] == 1
    assert out["events"]["file_changes"] == ["notes.txt"] and out["session_id"] == "th123"
    assert out["quota"]["rate_limit_used_percent_first"] == 9.0 and out["quota"]["rate_limit_used_percent_last"] == 10.0


def test_claude_vendor_env_and_parse(reg, tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    b = adapters.ClaudeCodeBackend(reg)
    argv, env, _ = b.command(_task(tmp_path, provider="deepseek", model="deepseek-v4-pro"))
    assert env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic" and env["ANTHROPIC_AUTH_TOKEN"] == SECRET
    assert env["ANTHROPIC_MODEL"] == "deepseek-v4-pro" and SECRET not in " ".join(argv)
    assert "--permission-mode" in argv and "dontAsk" in argv
    settings = json.loads(argv[argv.index("--settings") + 1])
    # servers through the harness broker: nothing is excluded from the sandbox (review finding 8)
    assert settings["sandbox"]["enabled"] and settings["sandbox"]["excludedCommands"] == []
    assert env["AI4R_SRV_MODE"] == "broker"
    res = {"type": "result", "result": "done", "session_id": "s1", "total_cost_usd": 0.01, "num_turns": 3,
           "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 7}}
    out = b.parse(_task(tmp_path), json.dumps(res), "")
    assert out["usage"]["total_tokens"] == 157 and out["last_message"] == "done"


def test_claude_direct_route_refused_and_deny_rules(reg, tmp_path):
    b = adapters.ClaudeCodeBackend(reg)
    with pytest.raises(ValueError, match="broker"):
        b.command(_task(tmp_path, provider="anthropic", model="claude-sonnet-5-5", extra={"server_route": "direct"}))
    argv, env, _ = b.command(_task(tmp_path, provider="anthropic", model="claude-sonnet-5-5",
                                   extra={"deny_paths": ["/r/run/contract"]}))
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert "Read(//r/run/contract/**)" in settings["permissions"]["deny"]
    r = b.run(_task(tmp_path, provider="anthropic", model="claude-sonnet-5-5", extra={"server_route": "direct"}))
    assert r.status in ("error", "unavailable")


def test_mock_backend_runs_and_times_out(reg, tmp_path):
    b = adapters.MockBackend(reg)
    script = [{"write": "notes.txt", "text": "T2_ALL_PASS: yes\n"},
              {"usage": {"input_tokens": 11, "output_tokens": 3}}, {"say": "done"}]
    r = b.run(_task(tmp_path, extra={"script": script}))
    assert r.status == "ok" and r.exit_code == 0 and r.usage["total_tokens"] == 14
    assert (tmp_path / "candidate" / "notes.txt").read_text(encoding="utf-8") == "T2_ALL_PASS: yes\n"
    r = b.run(_task(tmp_path, timeout_s=1.0, label="slow", extra={"script": [{"sleep": 20}]}))
    assert r.status == "timeout" and r.wall_s < 15


def test_unknown_backend_and_unavailable_cli(reg, tmp_path):
    with pytest.raises(KeyError):
        adapters.get_backend("nope")
    r = adapters.get_backend("opencode", reg, exe="definitely-not-installed-xyz").run(_task(tmp_path))
    assert r.status == "unavailable"


def test_quota_error_maps_to_quota_status(reg, tmp_path):
    script = [{"error_event": "You've hit your usage limit. Try again later."}, {"exit": 1}]
    r = adapters.MockBackend(reg).run(_task(tmp_path, extra={"script": script}))
    assert r.status == "quota" and "quota" in r.error


HARNESS = textwrap.dedent("""
    import json, sys
    sys.path.insert(0, {repo!r})
    from providers import adapters
    from providers.registry import load_registry
    script = [{{"run": ["sh", "-c", "sleep 120 & echo $! > {pidfile}; wait"]}}]
    t = adapters.AgentTask(prompt="x", workdir={wd!r}, log_dir={logs!r}, model="m", provider="mock",
                           timeout_s=300, extra={{"script": script}})
    r = adapters.MockBackend(load_registry()).run(t)
    print(json.dumps({{"status": r.status, "error": r.error}}), flush=True)
""")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    return bool(out) and not out.startswith("Z")


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
# built from the names this platform has: signal.SIGHUP does not exist on Windows, and a decorator argument is
# evaluated at import (a collection error that the skipif above cannot stop)
@pytest.mark.parametrize("sig", [getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, n)])
def test_agent_group_killed_when_harness_is_signalled(tmp_path, sig):
    """Review finding 4: the agent (and its children) must not outlive the harness."""
    wd, logs, pidfile = tmp_path / "wd", tmp_path / "logs", tmp_path / "grandchild.pid"
    wd.mkdir()
    code = HARNESS.format(repo=str(Path(__file__).resolve().parents[2]), pidfile=str(pidfile), wd=str(wd),
                          logs=str(logs))
    h = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    t0 = time.time()
    while not pidfile.exists() and time.time() - t0 < 30:
        time.sleep(0.1)
    assert pidfile.exists(), h.stderr.read() if h.poll() is not None else "grandchild did not start"
    time.sleep(0.3)
    gpid = int(pidfile.read_text(encoding="utf-8").strip())
    assert _pid_alive(gpid)
    h.send_signal(sig)
    out, err = h.communicate(timeout=30)
    t0 = time.time()
    while _pid_alive(gpid) and time.time() - t0 < 15:
        time.sleep(0.2)
    assert not _pid_alive(gpid), f"grandchild {gpid} survived {sig!r}"
    assert json.loads(out.strip().splitlines()[-1])["status"] == "interrupted", (out, err)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_atexit_kills_active_agents(tmp_path):
    """An exception escaping the harness (here SystemExit from a thread-less exit) still kills the agent."""
    wd, logs, pidfile = tmp_path / "wd", tmp_path / "logs", tmp_path / "gc.pid"
    wd.mkdir()
    code = textwrap.dedent(f"""
        import sys, threading, time, os
        sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
        from providers import adapters
        from providers.registry import load_registry
        script = [{{"run": ["sh", "-c", "sleep 120 & echo $! > {pidfile}; wait"]}}]
        t = adapters.AgentTask(prompt="x", workdir={str(wd)!r}, log_dir={str(logs)!r}, model="m", provider="mock",
                               timeout_s=300, extra={{"script": script}})
        th = threading.Thread(target=lambda: adapters.MockBackend(load_registry()).run(t), daemon=True)
        th.start()
        while not os.path.exists({str(pidfile)!r}):
            time.sleep(0.1)
        time.sleep(0.3)
        sys.exit(3)          # interpreter exit while the agent runs in a worker thread
    """)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    assert p.returncode == 3, p.stderr
    gpid = int(pidfile.read_text(encoding="utf-8").strip())
    t0 = time.time()
    while _pid_alive(gpid) and time.time() - t0 < 15:
        time.sleep(0.2)
    assert not _pid_alive(gpid)


@pytest.mark.skipif(os.name == "nt", reason="POSIX sessions")
def test_kill_reaches_children_in_new_sessions(reg, tmp_path):
    """Codex runs each shell command in its own process group/session; a timeout must still kill it (in the
    2026-10-26 real-Codex check, `sleep` survived as an orphan of init before kill_tree walked the tree)."""
    pidfile = tmp_path / "orphan.pid"
    code = ("import subprocess; p = subprocess.Popen(['sleep', '120'], start_new_session=True); "
            f"open({str(pidfile)!r}, 'w').write(str(p.pid)); p.wait()")
    t = _task(tmp_path, timeout_s=4.0, extra={"script": [{"run": [sys.executable, "-c", code]}]})
    r = adapters.MockBackend(reg).run(t)
    assert r.status == "timeout"
    gpid = int(pidfile.read_text(encoding="utf-8"))
    t0 = time.time()
    while _pid_alive(gpid) and time.time() - t0 < 10:
        time.sleep(0.2)
    assert not _pid_alive(gpid), "a child in its own session survived the agent kill"


@pytest.mark.skipif(os.name == "nt", reason="POSIX sessions")
def test_detached_leftover_killed_after_a_normal_exit(reg, tmp_path):
    """Review (round 2) MEDIUM: a command that backgrounds a process in its own session and returns left it running
    (reparented to init) after the agent exited normally; the run mark in its environment finds it."""
    pidfile = tmp_path / "detached.pid"
    code = ("import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(303)'], "
            "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
            f"open({str(pidfile)!r}, 'w').write(str(p.pid))")
    t = _task(tmp_path, timeout_s=60, extra={"script": [{"run": [sys.executable, "-c", code]}, {"say": "done"}]})
    r = adapters.MockBackend(reg).run(t)
    assert r.status == "ok"
    gpid = int(pidfile.read_text(encoding="utf-8"))
    t0 = time.time()
    while _pid_alive(gpid) and time.time() - t0 < 10:
        time.sleep(0.2)
    assert not _pid_alive(gpid), "a detached leftover survived the end of the agent session"
    assert r.events.get("leftover_processes_killed", 0) >= 1
    assert adapters.MARK_VAR not in " ".join(r.env_set)                 # the mark is not reported as a setting


def test_run_mark_name_survives_codex_env_filter():
    """Codex drops variables whose names contain KEY, SECRET or TOKEN from command environments."""
    assert not any(w in adapters.MARK_VAR for w in ("KEY", "SECRET", "TOKEN"))


@posix_sandbox
def test_codex_read_allowlist_profile(reg, tmp_path):
    """Round 3 (holdout secrecy): with read roots the profile has no `:workspace` base, so only `:minimal`, the
    workspace and the listed roots are readable; deny paths and /tmp stay denied."""
    roots = [str(tmp_path / "py"), str(tmp_path / ".ssh")]
    t = _task(tmp_path, extra={"read_roots": roots, "deny_paths": [str(tmp_path / "home" / ".claude")]})
    argv, _, _ = adapters.CodexBackend(reg).command(t)
    prof = next(x for x in argv if x.startswith("permissions.ai4r_candidate="))
    assert "extends" not in prof and '":minimal"="read"' in prof and '":workspace_roots"="write"' in prof
    assert all(f'"{r}"="read"' in prof for r in roots) and f'"{tmp_path / "home" / ".claude"}"="deny"' in prof
    assert '":slash_tmp"="deny"' in prof
    for d in adapters.CodexBackend.system_tmp():                       # review round 4: /private/var/tmp was r/w
        assert f'"{d}"="deny"' in prof
    if sys.platform == "darwin":
        assert '"/private/var/tmp"="deny"' in prof and '"/var/tmp"="deny"' in prof
    sb = adapters.CodexBackend(reg).sandbox_argv(t)
    assert sb[1] == "sandbox" and sb[-1] == "--" and "-P" in sb and any(x.startswith("permissions.") for x in sb)
    legacy = adapters.CodexBackend(reg).profile(_task(tmp_path))
    assert legacy.startswith('{extends=":workspace"')                  # read_policy workspace (old behaviour)


CODEX_OK = adapters.CodexBackend().available()[0] and sys.platform == "darwin"


@pytest.mark.skipif(not CODEX_OK, reason="needs the codex CLI (macOS seatbelt sandbox)")
def test_codex_sandbox_probe_denies_transcripts_protocol_and_repository(reg, tmp_path):
    """The real `codex sandbox` with the run's allow-list profile: protocol copies, a logs/ canary, the repository
    and the agent-state paths are unreadable; the candidate is writable, logs/ and the home are not."""
    from ies134.research import secrecy
    run = tmp_path / "run"
    for d in ("candidate", "logs", "contract/protocol/research/rqa"):
        (run / d).mkdir(parents=True)
    (run / "contract" / "protocol" / "research" / "rqa" / "split_fixture.json").write_text('{"salt": "x"}', encoding="utf-8")
    spec = {"agent": {"backend": "codex", "options": {}}, "servers": {"s": {}}}
    rr = secrecy.read_roots(spec, run, REPO)
    assert not rr["errors"] and rr["roots"]
    deny = [str(run / "contract"), str(run / "logs"), str(REPO)] + secrecy.agent_state_paths()
    t = adapters.AgentTask(prompt="", workdir=run / "candidate", log_dir=run / "logs", model="m",
                           extra={"read_roots": rr["roots"], "deny_paths": deny})
    res = secrecy.codex_probe(adapters.CodexBackend(reg), t, run, rr, deny)
    assert res["ok"] is True, res
    assert any(c["check"].startswith("read protocol copy") and c["got"] == "denied" for c in res["checks"])
    # review round 4: /private/var/tmp was readable and writable under :minimal; a local sshd would be an escape
    tmp_checks = [c for c in res["checks"] if "system temp /private/var/tmp" in c["check"]]
    assert {c["check"].split()[0] for c in tmp_checks} == {"read", "write"}, res["checks"]
    assert all(c["got"] == "denied" for c in tmp_checks)
    assert any(c["check"].startswith("ssh to this machine") and c["got"] == "denied" for c in res["checks"])
    assert not list(Path("/private/var/tmp").glob(".ai4r_probe_*"))     # the probe cleans up after itself


@pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"),
                    reason="macOS sandbox_check (the Codex seatbelt sandbox)")
def test_sandboxed_leftovers_of_the_session_are_found_by_their_profile(tmp_path):
    """Final review HIGH (local side): a command that scrubbed its environment (no run mark), left the workdir and
    its session survived the local sweep, and could still reach the servers over ssh after the freeze.  On macOS
    the agent's processes keep the session's sandbox profile: a process for which reading the run's logs/ is denied
    and writing the candidate is allowed belongs to this session.  Unsandboxed processes and processes under other
    profiles are never matched.  Only processes this test starts are signalled."""
    logs, cand = tmp_path / "logs", tmp_path / "candidate"
    logs.mkdir()
    cand.mkdir()

    def sbx(profile):
        return subprocess.Popen(["/usr/bin/sandbox-exec", "-p", profile, "/usr/bin/env", "-i", "/bin/sleep", "60"],
                                cwd="/", start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    ours = sbx(f'(version 1)(allow default)(deny file-read* file-write* (subpath "{logs.resolve()}"))')
    other = sbx(f'(version 1)(allow default)(deny file-read* file-write* (subpath "{logs.resolve()}"))'
                f'(deny file-write* (subpath "{cand.resolve()}"))')
    plain = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    try:
        time.sleep(0.5)
        sig = (str(logs.resolve()), str(cand.resolve()))
        found = adapters.sandboxed_session_processes(sig[0], sig[1], 30)
        assert found is not None and ours.pid in found and other.pid not in found and plain.pid not in found, found
        task = adapters.AgentTask(prompt="", workdir=cand, log_dir=logs, model="m", provider="p",
                                  extra={"deny_paths": [str(logs.resolve())]})
        assert adapters.CodexBackend().sandbox_signature(task)[0] == sig[0]
        fake = object()
        adapters._MARKS[fake] = (os.urandom(8).hex(), cand, time.time() - 5, sig)
        try:
            swept = adapters._sweep_marked(fake)
        finally:
            adapters._MARKS.pop(fake, None)
        assert ours.pid in swept and other.pid not in swept and plain.pid not in swept
        assert ours.wait(timeout=10) != 0 and other.poll() is None and plain.poll() is None
    finally:
        for p in (ours, other, plain):
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)


def test_pick_codex_model_takes_the_first_that_answers():
    """agent.model auto (2026-10-26: the ids a ChatGPT plan serves change; `gpt-6` gave model_not_found)."""
    seen = []

    def check(m, effort):
        seen.append((m, effort))
        return {"model": m, "ok": m == "b", "detail": "answered" if m == "b" else "model_not_found"}
    r = probe.pick_codex_model(["a", "b", "c"], "low", check=check)
    assert r["model"] == "b" and [t["model"] for t in r["tried"]] == ["a", "b"] and seen[0] == ("a", "low")
    assert probe.pick_codex_model(["a"], check=check) == {"model": None, "tried": [check("a", "low")]}


def test_codex_candidates_are_registered_and_the_environment_replaces_them(monkeypatch):
    reg = load_registry()
    monkeypatch.delenv("AI4R_CODEX_MODEL", raising=False)
    cands = reg.codex_candidates()
    assert cands and all(m in reg.models("openai") for m in cands)
    monkeypatch.setenv("AI4R_CODEX_MODEL", "gpt-x")
    assert reg.codex_candidates() == ["gpt-x"]


@posix_sandbox
def test_codex_model_check_reads_the_event_stream(tmp_path, monkeypatch):
    fake = tmp_path / "codex"
    fake.write_text(f"#!{sys.executable}\n" + textwrap.dedent('''
        import json, sys
        if "good" in sys.argv:
            print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 5}}))
        else:
            body = {"type": "error", "status": 400, "error": {"message": "not supported", "code": "model_not_found"}}
            print(json.dumps({"type": "error", "message": json.dumps(body)}))
            print(json.dumps({"type": "turn.failed", "error": {"message": json.dumps(body)}}))
    '''), encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    ok, bad = probe.codex_model_check("good"), probe.codex_model_check("bad")
    assert ok["ok"] and ok["usage"] == {"input_tokens": 5} and ok["detail"] == "answered"
    assert not bad["ok"] and bad["detail"] == "not supported" and bad["usage"] is None
