"""Protocol hardening of the research harness (review of build_runner, 2026-10-25): final evaluation only on the
verified frozen candidate, fail-closed server checks, failed steps never PASS, one agent session, signals,
host-wide job slots, broker route, spec checks, redaction.  ssh is stubbed; no network, no servers."""
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
# The research harness supports Linux and macOS orchestrator hosts only (ies134/research/cli.py platform_refusal):
# on native Windows `python -m ies134 research` refuses, so its tests do not run there (test_research_platform.py
# checks the refusal on every platform).
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="research harness: Linux and macOS hosts only (POSIX "
                                "ctime, bash, ssh, flock, POSIX sandboxes); on Windows use WSL2")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ies134.research import cli, contract, finaleval, report, servers, spec as specmod  # noqa: E402

TEMPLATES = REPO / "research" / "templates"
JOBRUN = TEMPLATES / "jobrun.sh"
# The generated server scripts are checked with a local bash. Not on Windows: CreateProcess searches System32 before
# PATH, so `bash` may start the WSL launcher instead of Git Bash.
HAVE_BASH = os.name != "nt" and shutil.which("bash") is not None
needs_bash = pytest.mark.skipif(not HAVE_BASH, reason="needs a POSIX bash (not on Windows)")
VR = {"schema_version": "validation_report/1", "gates_version": "1.1.0", "overall": "ACCEPT",
      "T1": {"status": "not_run"}, "T3": {"outcome_class": "OK", "outcome_class_strict": "OK"},
      "T2": {"status": "pass", "n_gated": 1, "n_failed": 0, "checks": [
          {"gate_id": "T2-HC-CONT", "check": "H1", "kind": "abs", "value": 1e-9, "threshold": 1e-2, "pass": True}]}}


def cp(rc=0, out=b"", err=b""):
    return subprocess.CompletedProcess(["ssh"], rc, out, err)


# ----------------------------------------------------------------------------- status mapping
def _statuses(fe, protocol=None, agent=None):
    return report.statuses(preflight_ok=True, agent=agent or {"status": "ok"}, final_eval=fe,
                           protocol=protocol or {"contract": True}, claim=None,
                           conclusion_rule={"source": "validation_status", "map": {"PASS": "SUPPORTED"}},
                           budget_exceeded=False)


@pytest.mark.parametrize("fe_status", ["failed", "timeout", "refused", "budget"])
def test_failed_final_eval_never_passes(fe_status):
    """Review finding 3: a stale or partial report next to a failed step was accepted as PASS."""
    fe = {"status": fe_status, "validation": {"overall": "ACCEPT", "T2": {"status": "pass"}},
          "steps": [{"name": "s", "status": fe_status}]}
    s = _statuses(fe)
    assert s["validation_status"] == "NOT_EVALUATED" and s["conclusion"] == "INCONCLUSIVE"
    assert s["exec_status"] == ("TIMEOUT" if fe_status == "timeout" else "CRASH")
    assert any("final evaluation" in r for r in s["reasons"])


def test_unverified_protocol_fails_closed():
    fe = {"status": "ok", "validation": {"overall": "ACCEPT", "T2": {"status": "pass"}}, "steps": []}
    s = _statuses(fe, protocol={"contract": True, "server_scope": None, "remote_frozen": True})
    assert s["validation_status"] == "NOT_EVALUATED" and "PROTOCOL_UNVERIFIED" in s["flags"]
    s = _statuses(fe, protocol={"contract": True, "final_tree": False})
    assert s["validation_status"] == "FAIL_REGRESSION"
    s = _statuses(fe, protocol={"contract": True, "holdout_access": False})
    assert s["validation_status"] == "FAIL_REGRESSION" and s["conclusion"] == "INCONCLUSIVE"


def test_quota_and_interrupt_statuses():
    fe = {"status": "ok", "validation": {"overall": "ACCEPT", "T2": {"status": "pass"}}, "steps": []}
    assert _statuses(fe, agent={"status": "quota"})["exec_status"] == "BUDGET_STOP"
    assert _statuses(fe, agent={"status": "interrupted"})["exec_status"] == "CRASH"


# ----------------------------------------------------------------------------- servers.py (ssh stubbed)
def test_rpath_quoting_and_rel_checks():
    assert servers.rpath("~/a b/c") == '"$HOME/a b/c"' and servers.rpath("/x") == '"/x"'
    for bad in ('a"b', "a$b", "a`b", "a\\b", "a\nb"):
        with pytest.raises(ValueError):
            servers.rpath(bad)
    for bad in ("/etc/passwd", "../x", "out/../../x", "~/x", 'a"b'):
        with pytest.raises(ValueError):
            servers.check_rel(bad)
    servers.check_rel("final_out/x/validation_report.json")


def test_safe_extract_refuses_traversal_and_links(tmp_path):
    def tar_with(member: tarfile.TarInfo, data=b"x"):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            tf.addfile(member, io.BytesIO(data) if member.isfile() else None)
        return buf.getvalue()
    ok = tarfile.TarInfo("out/a.txt")
    ok.size = 1
    assert servers.safe_extract(tar_with(ok), tmp_path / "d") == ["out/a.txt"]
    evil = tarfile.TarInfo("../evil.txt")
    evil.size = 1
    with pytest.raises(ValueError):
        servers.safe_extract(tar_with(evil), tmp_path / "d")
    link = tarfile.TarInfo("out/link")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    with pytest.raises(ValueError):
        servers.safe_extract(tar_with(link), tmp_path / "d")
    assert not (tmp_path / "evil.txt").exists()


def test_parse_sha256sum_and_manifests(tmp_path):
    h = "a" * 64
    txt = f"{h}  ai4r-ies134/x.py\nnot a line\n{'b' * 63}  short\n{'c' * 64}  ai4r-ies134/sub dir/y.txt\n"
    assert servers.parse_sha256sum(txt) == {"ai4r-ies134/x.py": h, "ai4r-ies134/sub dir/y.txt": "c" * 64}
    c = servers.compare_manifests({"a": "1", "b": "2"}, {"a": "1", "b": "3", "c": "4"})
    assert not c["equal"] and c["mismatched"] == ["b"] and c["extra_remote"] == ["c"]


def test_shell_scripts_shipped_with_lf(tmp_path):
    """Review finding 7: a CRLF jobrun.sh (Windows checkout) must not reach the server."""
    d = tmp_path / "tools"
    d.mkdir()
    (d / "jobrun.sh").write_bytes(b"#!/bin/bash\r\nset -u\r\necho ok\r\n")
    (d / "data.txt").write_bytes(b"a\r\nb\r\n")
    data = servers.make_tar({"tools": d})
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        sh = tf.extractfile("tools/jobrun.sh").read()
        txt = tf.extractfile("tools/data.txt").read()
    assert b"\r" not in sh and txt == b"a\r\nb\r\n"
    man = servers.local_manifest({"tools": d})
    import hashlib
    assert man["tools/jobrun.sh"] == hashlib.sha256(sh).hexdigest()


def test_sync_verifies_remote_manifest(tmp_path, monkeypatch):
    d = tmp_path / "repo"
    (d / "pkg").mkdir(parents=True)
    (d / "pkg" / "a.py").write_text("print(1)\n", encoding="utf-8")
    srv = {"host": "h", "root": "~/w/run1", "conda_sh": "~/c.sh", "env": "e"}
    local = servers.local_manifest({"final_repo": d})
    calls = []

    def fake_ssh(host, script, timeout=None, data=None, ssh_exe="ssh"):
        calls.append(script)
        if "tar -xzf" in script:
            return cp(0)
        lines = "".join(f"{h}  {p}\n" for p, h in local.items())
        return cp(0, lines.encode())
    monkeypatch.setattr(servers, "ssh", fake_ssh)
    res = servers.sync(srv, {"final_repo": d})
    assert res["ok"] and res["manifest"] == local
    # a tampered remote file fails the sync
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(0, ("0" * 64 + "  final_repo/pkg/a.py\n").encode())
                        if "sha256sum" in a[1] else cp(0))
    res = servers.sync(srv, {"final_repo": d})
    assert not res["ok"] and res["mismatched"] == ["final_repo/pkg/a.py"]
    # an unreachable host: the manifest is unknown, not empty-and-equal
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(255, b"", b"ssh: connect refused"))
    res = servers.sync(srv, {"final_repo": d})
    assert not res["ok"] and res.get("error")


def _local_remote(monkeypatch, home):
    """servers.ssh replaced by a local bash with HOME=home: the 'remote' system-interpreter scans run for real."""
    def fake(host, script, timeout=None, data=None, ssh_exe="ssh"):
        return subprocess.run(["bash", "-c", script], input=data, capture_output=True, timeout=timeout,
                              env=dict(os.environ, HOME=str(home)), cwd=str(home))
    monkeypatch.setattr(servers, "ssh", fake)


def test_scope_check_fails_closed(monkeypatch, tmp_path):
    """Review finding 5: ssh failure used to report a clean server write scope.  Round 3: the scope is a
    content-hash manifest (no mtime marker)."""
    srv = {"host": "h", "root": "~/w/r", "watch": ["~/code/legacy"]}
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(255, b"", b"Connection timed out"))
    base, err = servers.scope_manifest(srv)
    assert base is None and "timed out" in err
    r = servers.scope_check(srv, {"version": 1, "roots": {"~/code/legacy": {".": "absent"}}})
    assert r["ok"] is None and r["violations"] == [] and "timed out" in r["error"]
    assert servers.scope_check(srv, None)["ok"] is None
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(0, b"garbage without a result line"))
    assert servers.scope_manifest(srv)[0] is None
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(255))
    man, err, ok = servers.remote_manifest(srv, ["ai4r-ies134"])
    assert ok is False and man == {}


def test_fetch_validates_paths(monkeypatch, tmp_path):
    srv = {"host": "h", "root": "~/w/r"}
    with pytest.raises(ValueError):
        servers.fetch(srv, ["../../.ssh/id_rsa"], tmp_path)
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(2, b"", b"tar: no such file"))
    with pytest.raises(RuntimeError):
        servers.fetch(srv, ["final_out/x.json"], tmp_path)


def test_run_script_final_tree_and_caps():
    srv = {"host": "h", "root": "~/w/r1", "conda_sh": "~/miniforge3/etc/profile.d/conda.sh", "env": "core",
           "max_jobs": 12, "inputs_npz": "~/data/inputs_year.npz"}
    s = servers.run_script(srv, "python x.py", 300, final=True, wait_s=120)
    assert 'cd "$HOME/w/r1/final_repo"' in s and 'AI4R_RUN_OUT="$HOME/w/r1/final_out"' in s
    assert '/bin/bash "$HOME/w/r1/final_protocol/tools/jobrun.sh" --timeout 300 --wait 120' in s
    assert 'AI4R_PROTOCOL_DIR="$HOME/w/r1/final_protocol"' in s and "AI4R_INPUTS_NPZ" in s
    assert 'AI4R_JOB_DIR="$HOME/w/r1/final_out/.jobs"' in s and "AI4R_REQ_JOBS=12" in s
    # final mode: a fresh environment and the env by absolute prefix, never conda or its configuration
    assert s.startswith("exec /usr/bin/env -i ") and 'PATH="$HOME/miniforge3/envs/core/bin":/usr/bin:/bin' in s
    assert 'P="$HOME/miniforge3/envs/core"' in s and "conda activate" not in s and "conda.sh" not in s
    assert subprocess.run(["bash", "-n"], input=s.encode()).returncode == 0
    assert servers.env_prefix_path({"conda_sh": "~/x/etc/profile.d/conda.sh", "env": "e", "env_prefix": "/opt/e"}) \
        == "/opt/e"
    for bad in ({"conda_sh": "~/c.sh", "env": "e"}, {"conda_sh": "~/x/etc/profile.d/conda.sh", "env": "../e"},
                {"conda_sh": "~/x/etc/profile.d/conda.sh", "env": "e", "env_prefix": "rel/e"}):
        with pytest.raises(ValueError):
            servers.env_prefix_path(bad)
    s = servers.run_script(srv, "python x.py", 300)
    assert 'cd "$HOME/w/r1/ai4r-ies134"' in s and 'bash "$HOME/w/r1/tools/jobrun.sh"' in s
    s = servers.run_script(srv, "python x.py", 300, jobrun=False)
    assert "setsid timeout -k 10 300 bash -c" in s and '.pgid"' in s
    if HAVE_BASH:
        assert subprocess.run(["bash", "-n"], input=s.encode()).returncode == 0


def test_find_named_holdout_copies_fail_closed(monkeypatch):
    srv = {"host": "h", "root": "~/code/ai4r-ies134/work/research/r1"}
    seen = {}
    monkeypatch.setattr(servers, "ssh", lambda h, script, **k: seen.update(s=script) or
                        cp(0, b"/home/u/code/ai4r-ies134/work/other/repo/research/rqa/split_D-H2000.json\n"))
    r = servers.find_named(srv, ["split_D-H2000.json"])
    assert r["ok"] is False and r["found"][0].endswith("split_D-H2000.json")
    assert '-path "$HOME/code/ai4r-ies134/work/research/r1"' in seen["s"] and "-prune" in seen["s"]
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(0, b""))
    assert servers.find_named(srv, ["split_D-H2000.json"])["ok"] is True
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(255, b"", b"no route"))
    assert servers.find_named(srv, ["split_D-H2000.json"])["ok"] is None
    with pytest.raises(ValueError):
        servers.find_named(srv, ["a/b"])


def test_kill_jobs_only_recorded_groups(monkeypatch):
    seen = {}

    def fake(host, script, timeout=None, data=None, ssh_exe="ssh"):
        seen["s"] = script
        return cp(0, b"term=4242\nkill=4242\ndone=1\n")
    monkeypatch.setattr(servers, "ssh", fake)
    r = servers.kill_jobs({"host": "h", "root": "~/w/r"})
    assert r["terminated"] == ["4242"] and r["killed"] == ["4242"]
    assert "pkill" not in seen["s"] and '"$HOME/w/r/out/.jobs"' in seen["s"] and "*.pgid" in seen["s"]


# ----------------------------------------------------------------------------- jobrun.sh
def test_jobrun_shell_syntax():
    if HAVE_BASH:
        assert subprocess.run(["bash", "-n", str(JOBRUN)]).returncode == 0
    txt = JOBRUN.read_text(encoding="utf-8")
    assert '${AI4R_SLOT_DIR:-/tmp/ai4r_slots_' in txt and "slot_$i" in txt and "flock -n 9" in txt
    assert b"\r" not in JOBRUN.read_bytes()


HAVE_LINUX_TOOLS = all(shutil.which(t) for t in ("flock", "setsid", "timeout"))


@pytest.mark.skipif(not HAVE_LINUX_TOOLS, reason="needs flock, setsid, timeout (Linux servers)")
def test_jobrun_slots_pgid_and_exit_codes(tmp_path):
    env = dict(os.environ, AI4R_SLOT_DIR=str(tmp_path / "slots"), AI4R_MAX_JOBS="1",
               AI4R_JOB_DIR=str(tmp_path / "jobs"), AI4R_TMP_ROOT=str(tmp_path))
    a = subprocess.Popen(["bash", str(JOBRUN), "--timeout", "30", "--", "sleep", "3"], env=env,
                         stderr=subprocess.PIPE)
    time.sleep(1.0)
    pg = list((tmp_path / "jobs").glob("*.pgid"))
    assert len(pg) == 1                                       # the running job's process group is recorded
    b = subprocess.run(["bash", str(JOBRUN), "--wait", "0", "--", "true"], env=env, capture_output=True)
    assert b.returncode == 75                                  # the only host slot is taken
    assert a.wait(timeout=30) == 0 and not list((tmp_path / "jobs").glob("*.pgid"))
    c = subprocess.run(["bash", str(JOBRUN), "--timeout", "1", "--", "sleep", "20"], env=env, capture_output=True)
    assert c.returncode == 124
    d = subprocess.run(["bash", str(JOBRUN), "--slots", "50", "--", "bash", "-c", "exit 7"], env=env,
                       capture_output=True)
    assert d.returncode == 7 and b"slot 1/1" in d.stderr      # --slots never raises the host's N
    assert sorted(p.name for p in (tmp_path / "slots").iterdir()) == ["slot_1"]


@pytest.mark.skipif(not HAVE_LINUX_TOOLS, reason="needs flock, setsid, timeout (Linux servers)")
def test_jobrun_host_slots_ignore_omp_threads(tmp_path):
    """`nproc` follows OMP_NUM_THREADS=1 (set in job environments): the host's N must not collapse to 1."""
    env = {k: v for k, v in os.environ.items() if k != "AI4R_MAX_JOBS"}
    env.update(AI4R_SLOT_DIR=str(tmp_path / "slots"), OMP_NUM_THREADS="1", AI4R_TMP_ROOT=str(tmp_path))
    p = subprocess.run(["bash", str(JOBRUN), "--", "true"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    c = os.cpu_count() or 4
    expect = 24 if c >= 32 else (12 if c >= 16 else max(1, c * 3 // 4))
    assert p.returncode == 0 and f"/{expect} (" in p.stderr, p.stderr


# ----------------------------------------------------------------------------- final evaluation (server branch)
def _fe_spec(tmp_path, where="srv1", **step):
    st = {"name": "holdout", "where": where, "timeout_s": 60, "command": "python $AI4R_PROTOCOL_DIR/scan/x.py",
          "fetch": ["final_out/vr.json"], "validation_report": "final_out/vr.json", **step}
    return {"run_id": "r1", "servers": {"srv1": {"work_root": "~/w", "conda_sh": "~/c.sh", "env": "e"}},
            "final_eval": [st]}


def test_final_eval_refused_without_verified_tree(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(servers, "run", lambda *a, **k: called.append(1) or cp(0))
    fe = finaleval.run_final_eval(_fe_spec(tmp_path), tmp_path, time.time() + 600, {"srv1": {"ok": False,
                                                                                          "reason": "mismatch"}})
    assert fe["status"] == "refused" and not called and fe["validation"] is None


def test_final_eval_server_ok_and_failed(tmp_path, monkeypatch):
    def fake_fetch(srv, paths, dest, base=None):
        (Path(dest) / "final_out").mkdir(parents=True, exist_ok=True)
        (Path(dest) / "final_out" / "vr.json").write_text(json.dumps(VR), encoding="utf-8")
        return ["final_out/vr.json"]
    seen = {}
    monkeypatch.setattr(servers, "fetch", fake_fetch)
    monkeypatch.setattr(servers, "run", lambda srv, cmd, *a, **k: seen.update(k) or cp(0))
    fe = finaleval.run_final_eval(_fe_spec(tmp_path), tmp_path, time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "ok" and fe["validation"]["overall"] == "ACCEPT"
    assert seen["final"] is True and seen["ssh_timeout"] <= 600
    monkeypatch.setattr(servers, "run", lambda *a, **k: cp(1, b"", b"Traceback"))
    fe = finaleval.run_final_eval(_fe_spec(tmp_path), tmp_path, time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "failed" and fe["validation"] is None
    assert "not used" in fe["steps"][0]["validation_error"]


def test_final_eval_respects_hard_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(servers, "run", lambda *a, **k: pytest.fail("must not run past the hard stop"))
    fe = finaleval.run_final_eval(_fe_spec(tmp_path), tmp_path, time.time() + 20, {"srv1": {"ok": True}})
    assert fe["status"] == "budget"


# ----------------------------------------------------------------------------- spec checks
def test_spec_rejects_unfrozen_final_eval_code_and_sessions():
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    sp["run_id"] = "t1"
    sp["frozen"]["paths"] = ["evaluator", "cases"]
    sp["frozen"]["protocol_files"] = ["scan/rqa_final_eval.py"]
    sp["final_eval"] = [{"name": "a", "where": "local", "command": "python scan/rqa_final_eval.py"},
                        {"name": "b", "where": "local", "command": "python $AI4R_PROTOCOL_DIR/scan/other.py"},
                        {"name": "c", "where": "local", "command": "python -m ies134 evaluate"},
                        {"name": "d", "where": "local", "command": "bash $AI4R_AGENT_OUT/run.sh"},
                        {"name": "e", "where": "local", "command": "python $AI4R_PROTOCOL_DIR/scan/rqa_final_eval.py "
                                                                  "&& python cases/validate_cases.py"}]
    sp["agent"]["max_sessions"] = 2
    errs = " | ".join(specmod.validate_spec(sp))
    assert "final_eval[0]: scan/rqa_final_eval.py" in errs and "final_eval[1]" in errs
    assert "python -m ies134" in errs and "final_eval[3]" in errs and "final_eval[4]" not in errs
    assert "max_sessions must be 1" in errs
    sp["agent"].update(backend="claude", max_sessions=1, options={"server_route": "direct"})
    assert any("server_route direct" in e for e in specmod.validate_spec(sp))


# ----------------------------------------------------------------------------- broker
def test_broker_roundtrip_and_path_checks(tmp_path, monkeypatch):
    cand = tmp_path / "candidate"
    (cand / "tools").mkdir(parents=True)
    (cand / "ai4r-ies134").mkdir()
    cfg = {"default": "s1", "local_parts": {"ai4r-ies134": "../ai4r-ies134", "tools": "."}, "_dir": str(cand / "tools"),
           "servers": {"s1": {"host": "h", "root": "~/w/r", "conda_sh": "~/c.sh", "env": "e"}}}
    monkeypatch.setattr(servers, "run", lambda srv, cmd, *a, **k: cp(0, f"ran {cmd}".encode()))
    got = {}
    monkeypatch.setattr(servers, "fetch", lambda srv, paths, dest, base=None: got.update(dest=dest) or ["x"])
    b = servers.Broker(cand / ".srvq", cand, cfg).start()
    try:
        out = servers.broker_request(cand / ".srvq", {"op": "run", "args": {"command": "echo hi"}}, 20)
        assert out["rc"] == 0 and out["stdout"] == "ran echo hi"
        out = servers.broker_request(cand / ".srvq", {"op": "fetch", "args": {"paths": ["out/a"], "to": "results"}}, 20)
        assert out["rc"] == 0 and Path(got["dest"]) == (cand / "results").resolve()
        out = servers.broker_request(cand / ".srvq", {"op": "fetch", "args": {"paths": ["out/a"], "to": "../../x"}}, 20)
        assert out["rc"] == 2 and "outside the candidate" in out["stderr"]
        out = servers.broker_request(cand / ".srvq", {"op": "shell", "args": {}}, 20)
        assert out["rc"] == 2 and "not allowed" in out["stderr"]
    finally:
        b.stop()
    assert b.n_served == 4 and not list((cand / ".srvq").glob("req_*"))


def test_srv_py_broker_client(tmp_path, monkeypatch):
    """tools/srv.py in broker mode talks only to the queue directory (no ssh)."""
    cand = tmp_path / "candidate"
    (cand / "tools").mkdir(parents=True)
    shutil.copy2(servers.__file__, cand / "tools" / "srv.py")
    cfg = {"default": "s1", "mode": "broker", "broker_dir": "../.srvq",
           "local_parts": {"ai4r-ies134": "../ai4r-ies134", "tools": "."},
           "servers": {"s1": {"host": "h", "root": "~/w/r", "conda_sh": "~/c.sh", "env": "e"}}}
    (cand / "tools" / "servers.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(servers, "run", lambda srv, cmd, *a, **k: cp(3, b"remote out\n", b"remote err\n"))
    hcfg = dict(cfg, _dir=str(cand / "tools"))
    b = servers.Broker(cand / ".srvq", cand, hcfg).start()
    try:
        p = subprocess.run([sys.executable, str(cand / "tools" / "srv.py"), "run", "--", "echo", "x"], cwd=cand,
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, PATH=os.environ["PATH"]), encoding="utf-8", errors="replace")
    finally:
        b.stop()
    assert p.returncode == 3 and p.stdout == "remote out\n" and "remote err" in p.stderr


# ----------------------------------------------------------------------------- end to end (mock agent)
def _spec(tmp_path, script, final_cmd=None, agent_options=None, **extra):
    vr = json.dumps(VR)
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    cmd = final_cmd or [sys.executable, "-c", f"open('vr.json','w').write({vr!r})"]
    sp.update({
        "title": "mock", "question_id": "SELFTEST", "hypothesis": "h", "budget": {"wall_minutes": 20},
        "agent": {"backend": "mock", "provider": "mock", "model": "mock-1",
                  "options": {"script": script, **(agent_options or {})}},
        "servers": {}, "default_server": None, "allowed_edit_scope": {"local": "candidate/ only", "watch_local": []},
        "candidate": {"copy_repo": ["evaluator", "pyproject.toml"]},
        "frozen": {"candidate_repo": "ai4r-ies134", "paths": ["evaluator"], "repo_policy": "warn"},
        "task": "t", "deliverables": ["notes.txt"],
        "final_eval": [{"name": "local_eval", "where": "local", "timeout_s": 60, "command": cmd,
                        "validation_report": "vr.json"}],
        "conclusion": {"source": "T2", "map": {"pass": "SUPPORTED", "fail": "NEGATIVE"}, "default": "INCONCLUSIVE"}})
    sp.update(extra)
    p = tmp_path / "spec.yaml"
    p.write_text(yaml.safe_dump(sp, sort_keys=False), encoding="utf-8")
    return p


def test_failed_step_with_stale_report_is_not_evaluated(tmp_path):
    vr = json.dumps(VR)
    cmd = [sys.executable, "-c", f"open('vr.json','w').write({vr!r}); raise SystemExit(1)"]
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}], final_cmd=cmd)
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    s = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))["status"]
    assert (s["exec_status"], s["validation_status"], s["conclusion"]) == ("CRASH", "NOT_EVALUATED", "INCONCLUSIVE")


def test_one_session_guard_and_preflight_lock(tmp_path):
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}])
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    st = cli.RunState(root / "r1")
    st.checkpoint("agent_started", backend="mock")          # an earlier harness died mid-session
    assert cli.main(["run", "r1", "--root", str(root)]) == 2
    assert cli.main(["preflight", "r1", "--root", str(root), "--force"]) == 2   # baselines cannot be reset
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    s = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))["status"]
    assert s["exec_status"] == "CRASH" and s["conclusion"] == "INCONCLUSIVE"


def test_finalize_force_after_prune_and_redaction(tmp_path):
    root = tmp_path / "research"
    home = str(Path.home())
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": f"T2_ALL_PASS: yes\nread {home}/secret/path\n"}])
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root), "--prune-candidate-copy"]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root), "--force"]) == 0          # review finding 13
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["candidate_after_freeze"] is True and rep["status"]["validation_status"] == "PASS"
    assert cli.main(["finalize", "r1", "--root", str(root), "--redact"]) == 0
    txt = (root / "r1" / "report" / "report.json").read_text(encoding="utf-8")
    assert home not in txt and "<HOME>" in txt or "<RUN_DIR>" in txt
    assert home not in (root / "r1" / "candidate" / "notes.txt").read_text(encoding="utf-8")
    before = (root / "r1" / "report" / "report.json").read_text(encoding="utf-8")
    assert cli.main(["finalize", "r1", "--root", str(root), "--force"]) == 0          # redacted: record stands
    assert (root / "r1" / "report" / "report.json").read_text(encoding="utf-8") == before


def test_holdout_reference_in_agent_logs_voids_run(tmp_path):
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"say": "I read research/rqa/split_D-H2000.json"}, {"write": "notes.txt", "text": "x"}],
               protocol={"agent_log_forbidden": ["split_D-H2000"]})
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["holdout_access"] is False
    assert rep["status"]["validation_status"] == "FAIL_REGRESSION"


def test_holdout_timestamps_in_agent_logs(tmp_path, monkeypatch):
    fake = tmp_path / "repo"                 # a stand-in repository so that nothing is written into the real one
    shutil.copytree(REPO / "evaluator", fake / "evaluator", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(REPO / "pyproject.toml", fake / "pyproject.toml")
    ho = [f"2019-01-{d:02d} 10:15" for d in range(1, 31)]
    (fake / "split.json").write_text(json.dumps({"parts": {"holdout": ho, "dev": ["2019-02-01 00:00"]}}), encoding="utf-8")
    monkeypatch.setattr(cli, "REPO_DIR", fake)
    root = tmp_path / "research"
    for n, expect in ((3, True), (26, False)):
        sp = _spec(tmp_path, [{"say": " ".join(ho[:n])}, {"write": "notes.txt", "text": "x"}],
                   protocol={"holdout_list": {"file": "split.json", "key": "parts.holdout", "fail_at": 25}},
                   agent_options={"allow_unsandboxed_reads": True})
        y = yaml.safe_load(sp.read_text(encoding="utf-8"))
        y["frozen"]["protocol_files"] = ["split.json"]
        y["agent"]["deny_read"] = ["split.json"]          # else the leak scan finds the holdout list itself
        sp.write_text(yaml.safe_dump(y), encoding="utf-8")
        rid = f"h{n}"
        assert cli.main(["init", rid, "--root", str(root), "--spec", str(sp)]) == 0
        assert cli.main(["preflight", rid, "--root", str(root)]) == 0
        assert cli.main(["run", rid, "--root", str(root)]) == 0
        assert cli.main(["finalize", rid, "--root", str(root)]) == 0
        rep = json.loads((root / rid / "report" / "report.json").read_text(encoding="utf-8"))
        assert rep["protocol"]["holdout_access"] is expect
        assert any("holdout timestamp" in w for w in rep["protocol"]["warnings"])
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    sp["run_id"] = "x"
    sp["frozen"]["protocol_files"] = ["../outside.json"]
    assert any("relative path inside" in e for e in specmod.validate_spec(sp))


def test_protocol_files_copied_and_candidate_exclusions(tmp_path):
    root = tmp_path / "research"
    sp = _spec(tmp_path, [], candidate={"copy_repo": ["evaluator", "research"], "exclude": ["research/templates",
                                                                                          "research/rqa"],
                                        "files": {"data/dev.txt": "pyproject.toml"}})
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["frozen"]["protocol_files"] = ["research/templates/jobrun.sh"]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    r = root / "r1"
    assert (r / "contract" / "protocol" / "research" / "templates" / "jobrun.sh").is_file()
    assert not (r / "candidate" / "ai4r-ies134" / "research" / "templates").exists()
    assert (r / "candidate" / "data" / "dev.txt").read_text(encoding="utf-8") == (REPO / "pyproject.toml").read_text(encoding="utf-8")
    h = json.loads((r / "contract" / "hashes.json").read_text(encoding="utf-8"))
    assert any(k.startswith("protocol/") for k in h["groups"]["contract"])


def test_push_final_trees_refuses_on_mismatch(tmp_path, monkeypatch):
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}],
               servers={"s1": {"work_root": "~/w", "conda_sh": "~/c/etc/profile.d/conda.sh", "env": "e"}})
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["final_eval"] = [{"name": "srv", "where": "s1", "timeout_s": 30, "command": "true"}]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    run_dir = root / "r1"
    spec = specmod.load_spec(run_dir / "contract" / "spec.yaml")
    st = cli.RunState(run_dir)
    st.start_clock()
    cand = contract.hash_paths(run_dir / "candidate", ["."])
    (run_dir / "logs" / "candidate_freeze.json").write_text(json.dumps(cand), encoding="utf-8")
    monkeypatch.setattr(servers, "kill_jobs", lambda *a, **k: {"terminated": [], "killed": []})
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: cp(0))

    def fake_sync(srv, parts):
        man = servers.local_manifest(parts)
        return {"ok": True, "n_files": len(man), "manifest": man, "manifest_sha256": "x", "mismatched": [],
                "missing_remote": [], "extra_remote": []}
    monkeypatch.setattr(servers, "sync", fake_sync)
    trees = cli._push_final_trees(spec, run_dir, st)
    assert trees["s1"]["ok"] and trees["s1"]["equals_stage"] and trees["_stage"]["ok"]
    cli._verify_final_trees(spec, {"_stage": trees["_stage"]})
    assert trees["_stage"]["verified_after"] is True and not Path(trees["_stage"]["path"]).exists()
    # the candidate changes after the freeze -> no final evaluation
    (run_dir / "candidate" / "ai4r-ies134" / "evaluator" / "x.py").write_text("tamper\n", encoding="utf-8")
    trees = cli._push_final_trees(spec, run_dir, st)
    assert not trees["s1"]["ok"] and "changed since the freeze" in trees["s1"]["reason"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_harness_sigterm_kills_agent_and_freezes(tmp_path):
    """End to end: SIGTERM to `python -m ies134.research run` kills the agent group, freezes, exits 130."""
    root = tmp_path / "research"
    pidfile = tmp_path / "gc.pid"
    sp = _spec(tmp_path, [{"run": ["sh", "-c", f"sleep 120 & echo $! > {pidfile}; wait"]}])
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    h = subprocess.Popen([sys.executable, "-m", "ies134.research", "run", "r1", "--root", str(root)], cwd=REPO,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    t0 = time.time()
    while not pidfile.exists() and time.time() - t0 < 30:
        time.sleep(0.1)
    time.sleep(0.3)
    gpid = int(pidfile.read_text(encoding="utf-8").strip())
    h.send_signal(signal.SIGTERM)
    out, err = h.communicate(timeout=60)
    assert h.returncode == 130, (out, err)
    t0 = time.time()
    while time.time() - t0 < 15:
        try:
            os.kill(gpid, 0)
            time.sleep(0.2)
        except ProcessLookupError:
            break
    with pytest.raises(ProcessLookupError):
        os.kill(gpid, 0)
    res = json.loads((root / "r1" / "logs" / "agent_result.json").read_text(encoding="utf-8"))
    assert res["status"] == "interrupted" and (root / "r1" / "logs" / "candidate_freeze.json").exists()
    assert cli.main(["run", "r1", "--root", str(root)]) == 2                          # no second session
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    s = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))["status"]
    assert s["exec_status"] == "CRASH" and s["conclusion"] == "INCONCLUSIVE"


def test_gitattributes_line_endings():
    """Review finding 7: shell scripts and code are LF on every checkout; legacy material stays byte-identical."""
    if not shutil.which("git") or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "check-attr", "text", "eol", "--", "research/templates/jobrun.sh",
                          "scan/rqa_heat_batch.m", "legacy/demo_mef/MAIN.m", "data/external/x.json"],
                         cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    assert "research/templates/jobrun.sh: text: set" in out and "research/templates/jobrun.sh: eol: lf" in out
    assert "scan/rqa_heat_batch.m: eol: lf" in out
    assert "legacy/demo_mef/MAIN.m: text: unset" in out and "data/external/x.json: text: unset" in out


def test_cleanup_remote_stops_jobs_then_deletes(tmp_path, monkeypatch):
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}],
               servers={"s1": {"work_root": "~/w", "conda_sh": "~/c.sh", "env": "e"}})
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["final_eval"] = [{"name": "loc", "where": "local", "timeout_s": 30,
                        "command": [sys.executable, "-c", "print(1)"]}]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    st = cli.RunState(root / "r1")
    st.start_clock()
    st.data["preflight_ok"] = True
    st.checkpoint("spec_frozen")
    calls = []
    monkeypatch.setattr(servers, "kill_jobs", lambda srv, final=False, **k: calls.append(("kill", final)) or
                        {"ok": True, "terminated": [], "killed": []})
    monkeypatch.setattr(servers, "ssh", lambda host, script, **k: calls.append(("ssh", script)) or cp(0))
    monkeypatch.setattr(servers, "remote_manifest", lambda *a, **k: ({}, "", True))
    monkeypatch.setattr(servers, "scope_check", lambda *a, **k: {"checked": [], "violations": [], "ok": True})
    _clean_process_audit(monkeypatch)
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    calls.clear()
    assert cli.main(["finalize", "r1", "--root", str(root), "--cleanup-remote"]) == 0
    kinds = [c[0] for c in calls]
    assert ("kill", False) in calls and ("kill", True) in calls
    rm = [c[1] for c in calls if c[0] == "ssh" and "rm -rf" in c[1]]
    assert rm and rm[-1] == 'rm -rf "$HOME/w/r1"' and kinds.index("ssh") > kinds.index("kill")


def _clean_process_audit(monkeypatch, survivors=None, persist_after=None):
    """servers.process_mark / process_audit stubbed: a window mark and audits with the given survivors."""
    persist = {"crontab": "empty", "atq": "absent", "linger": False, "files": {}}
    monkeypatch.setattr(servers, "process_mark", lambda srv: ({"boot_id": "b1", "uptime": 100.0, "persist": persist},
                                                              ""))
    monkeypatch.setattr(servers, "process_audit", lambda srv, w, **k: (
        {"boot_ok": True, "uptime_now": 200.0, "killed": [], "survivors": list(survivors or []),
         "n_survivors": len(survivors or []), "errors": [], "persist": persist_after or persist}, ""))


# ----------------------------------------------------------------------------- round 2 review fixes
def _stage_run(tmp_path, extra_files):
    """A run with frozen paths [evaluator] and edit zone [methods/x]; the agent's files planted after init."""
    root = tmp_path / "research"
    sp = _spec(tmp_path, [], candidate={"copy_repo": ["evaluator", "pyproject.toml"]})
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["frozen"]["final_tree_extra"] = ["methods/x"]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    run_dir = root / "r1"
    rc = run_dir / "candidate" / "ai4r-ies134"
    for rel, txt in extra_files.items():
        (rc / rel).parent.mkdir(parents=True, exist_ok=True)
        (rc / rel).write_text(txt, encoding="utf-8")
    return run_dir, specmod.load_spec(run_dir / "contract" / "spec.yaml")


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_final_tree_ships_only_frozen_paths_and_edit_zone(tmp_path):
    """Review (round 2) HIGH-1: the whole candidate copy was shipped, so a planted <repo>/ies134eval/ or
    <repo>/ref_v1_engine.m sat on the final evaluation's import / Octave path."""
    run_dir, spec = _stage_run(tmp_path, {"ies134eval/__init__.py": "raise SystemExit('shadow')\n",
                                          "ref_v1_engine.m": "function S = ref_v1_engine(c)\nS = 0;\nend\n",
                                          "norm.m": "function y = norm(x)\ny = 0;\nend\n",
                                          "methods/x/a.py": "A = 1\n"})
    secret = tmp_path / "secret.json"
    secret.write_text('{"holdout": ["2019-02-02 02:00"]}', encoding="utf-8")
    os.symlink(secret, run_dir / "candidate" / "ai4r-ies134" / "methods" / "x" / "link.json")
    (run_dir / "logs" / "candidate_freeze.json").write_text(json.dumps(contract.hash_paths(run_dir / "candidate",
                                                                                           ["."])), encoding="utf-8")
    st = cli._build_final_stage(spec, run_dir)
    try:
        assert st["ok"], st.get("reason")
        files = {k for k in st["manifest_raw"]}
        assert "final_repo/methods/x/a.py" in files and any(k.startswith("final_repo/evaluator/") for k in files)
        assert not files & {f"final_repo/{x}" for x in ("ies134eval/__init__.py", "ref_v1_engine.m", "norm.m",
                                                         "methods/x/link.json", "pyproject.toml")}
        assert not any(k.startswith("final_repo/ies134eval") for k in files)
        assert st["links_refused"] == ["methods/x/link.json"] and st["not_shipped_n"] >= 4
        assert all(k.startswith(("final_repo/", "final_protocol/")) for k in files)
    finally:
        shutil.rmtree(st["path"], ignore_errors=True)
    # a frozen file changed in the candidate (and frozen that way) is caught against the init hashes
    ev = next((run_dir / "candidate" / "ai4r-ies134" / "evaluator").rglob("*.py"))
    ev.write_text(ev.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    (run_dir / "logs" / "candidate_freeze.json").write_text(json.dumps(contract.hash_paths(run_dir / "candidate",
                                                                                           ["."])), encoding="utf-8")
    st = cli._build_final_stage(spec, run_dir)
    shutil.rmtree(st["path"], ignore_errors=True)
    assert not st["ok"] and "differs from the frozen paths" in st["reason"]


def test_spec_rejects_top_level_edit_zone():
    sp = specmod.load_spec(TEMPLATES / "spec_template.yaml")
    sp["run_id"] = "t1"
    sp["frozen"]["final_tree_extra"] = ["ies134eval"]
    assert any("two levels deep" in e for e in specmod.validate_spec(sp))
    sp["frozen"]["final_tree_extra"] = ["methods/rqa_m3"]
    assert not any("final_tree_extra" in e for e in specmod.validate_spec(sp))


def test_local_steps_run_on_the_final_tree(tmp_path):
    """End to end (mock agent): the local final step sees AI4R_FINAL_REPO = the built final tree (no planted shadow
    package), PYTHONSAFEPATH/PYTHONNOUSERSITE are set, and finalize verifies the tree."""
    vr = json.dumps(VR)
    probe = ("import json, os; r = os.environ['AI4R_FINAL_REPO']; "
             f"open('vr.json', 'w').write({vr!r}); "
             "json.dump({'top': sorted(os.listdir(r)), 'safe': os.environ.get('PYTHONSAFEPATH'), "
             "'nouser': os.environ.get('PYTHONNOUSERSITE'), 'path': os.environ.get('PYTHONPATH') == r}, "
             "open('probe.json', 'w'))")
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "ai4r-ies134/ies134eval/__init__.py", "text": "raise SystemExit(9)\n"},
                          {"write": "ai4r-ies134/methods/x/m.py", "text": "M = 3\n"},
                          {"write": "notes.txt", "text": "x"}], final_cmd=[sys.executable, "-c", probe])
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["frozen"]["final_tree_extra"] = ["methods/x"]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    pr = json.loads((root / "r1" / "report" / "final_eval" / "local_eval" / "probe.json").read_text(encoding="utf-8"))
    assert pr["top"] == ["evaluator", "methods"] and pr["safe"] == "1" and pr["nouser"] == "1" and pr["path"]
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["final_tree"] is True and "not shipped" in rep["protocol"]["final_tree_detail"]
    assert rep["status"]["validation_status"] == "PASS"


def _srv_step(**kw):
    return {"name": "h", "where": "srv1", "timeout_s": 60, "command": "python -I $AI4R_PROTOCOL_DIR/scan/x.py",
            "fetch": ["final_out/vr.json", "final_out/m.json"], "validation_report": "final_out/vr.json",
            "metrics_report": "final_out/m.json", **kw}


def test_fetch_errors_missing_reports_and_changed_outputs_fail_the_step(tmp_path, monkeypatch):
    """Review (round 2) MEDIUM: a fetch error kept the step ok, so a missing secondary host passed silently."""
    spec = {"run_id": "r1", "servers": {"srv1": {"work_root": "~/w", "conda_sh": "~/c.sh", "env": "e"}},
            "final_eval": [_srv_step()]}
    order = []
    monkeypatch.setattr(servers, "kill_jobs", lambda srv, final=False, **k: order.append(("kill", final)) or
                        {"ok": True, "terminated": [], "swept": [], "killed": []})
    vr_txt = json.dumps(VR)
    m_txt = json.dumps({"decision": {"verdict": "ADOPT_CANDIDATE"}})
    import hashlib

    def h(t):
        return hashlib.sha256(t.encode()).hexdigest()

    def fetch_ok(srv, paths, dest, base=None, vr=vr_txt):
        order.append(("fetch",))
        (Path(dest) / "final_out").mkdir(parents=True, exist_ok=True)
        (Path(dest) / "final_out" / "vr.json").write_text(vr, encoding="utf-8")
        (Path(dest) / "final_out" / "m.json").write_text(m_txt, encoding="utf-8")
        return list(paths)
    out = (f"AI4R_SHA256 {h(vr_txt)} /home/u/w/r1/final_out/vr.json\n"
           f"AI4R_SHA256 {h(m_txt)} /home/u/w/r1/final_out/m.json\n").encode()
    monkeypatch.setattr(servers, "run", lambda *a, **k: cp(0, out))
    monkeypatch.setattr(servers, "fetch", fetch_ok)
    fe = finaleval.run_final_eval(spec, tmp_path, time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "ok" and fe["steps"][0]["decision"] == "ADOPT_CANDIDATE"
    assert order[0] == ("kill", True) and order[1] == ("fetch",)          # leftovers stopped before collection
    assert all(fe["steps"][0]["declared_checked"].values())
    # 1. fetch error -> failed, no verdict
    monkeypatch.setattr(servers, "fetch", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tar: no such file")))
    fe = finaleval.run_final_eval(spec, tmp_path / "a", time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "failed" and fe["validation"] is None and "fetch failed" in fe["steps"][0]["post_errors"][0]
    # 2. a file changed after the step declared it -> failed
    monkeypatch.setattr(servers, "fetch", lambda *a, **k: fetch_ok(*a, vr=vr_txt.replace("ACCEPT", "ACCEPT ")))
    fe = finaleval.run_final_eval(spec, tmp_path / "b", time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "failed" and "differs from the step's declaration" in " ".join(fe["steps"][0]["post_errors"])
    # 3. verify_outputs without declarations -> failed; 4. declared report missing -> failed
    spec["final_eval"] = [_srv_step(verify_outputs=True)]
    monkeypatch.setattr(servers, "run", lambda *a, **k: cp(0, b"no hashes"))
    monkeypatch.setattr(servers, "fetch", fetch_ok)
    fe = finaleval.run_final_eval(spec, tmp_path / "c", time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "failed" and "verify_outputs" in " ".join(fe["steps"][0]["post_errors"])
    spec["final_eval"] = [_srv_step(fetch=["final_out/vr.json"])]
    monkeypatch.setattr(servers, "fetch", lambda srv, paths, dest, base=None: [])
    fe = finaleval.run_final_eval(spec, tmp_path / "d", time.time() + 600, {"srv1": {"ok": True}})
    assert fe["status"] == "failed" and fe["validation"] is None


def test_local_argv_without_a_shell(monkeypatch):
    """Review (round 2) LOW: local steps ran through shell=True, which is cmd.exe on Windows."""
    env = {"AI4R_PROTOCOL_DIR": "/p r", "AI4R_FINAL_EVAL_DIR": "/f"}
    a = finaleval.local_argv('python3 -I "$AI4R_PROTOCOL_DIR/scan/x.py" combine --primary "${AI4R_FINAL_EVAL_DIR}/a" '
                             '--out .', env)
    assert a == [sys.executable, "-I", "/p r/scan/x.py", "combine", "--primary", "/f/a", "--out", "."]
    assert finaleval.local_argv(["python", "$AI4R_FINAL_EVAL_DIR/y.py"], env) == [sys.executable, "/f/y.py"]
    assert finaleval.local_argv("set -e; python x.py | tee log", env) is None
    monkeypatch.setattr(finaleval, "_on_windows", lambda: True)
    rc, _, err, status = finaleval._run_local("a | b", Path("."), {}, 10)
    assert status == "failed" and b"Windows" in err


def test_holdout_scan_error_is_unverified(tmp_path):
    """Review (round 2) LOW: an unreadable holdout list left holdout_access True (fail open).  Round 3: preflight
    already refuses (the leak scan needs the list); a list that disappears after preflight is still unverified."""
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}],
               protocol={"holdout_list": {"file": "missing/split.json", "key": "parts.holdout", "fail_at": 25}},
               agent_options={"allow_unsandboxed_reads": True})
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 2
    pf = json.loads((root / "r1" / "logs" / "preflight.json").read_text(encoding="utf-8"))
    assert any(c["status"] == "FAIL" and "holdout list readable" in c["check"] for c in pf["checks"])
    st = cli.RunState(root / "r1")                  # as if the list had been readable at preflight
    st.data["preflight_ok"] = True
    st.checkpoint("spec_frozen")
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["holdout_access"] is None and "PROTOCOL_UNVERIFIED" in rep["status"]["flags"]
    assert rep["status"]["validation_status"] == "NOT_EVALUATED"


def test_deny_paths_sibling_runs_globs_and_local_copies(tmp_path, monkeypatch):
    """Review (round 2) HIGH-2: other runs' contract/protocol copies and stray local copies were readable."""
    fake = tmp_path / "repo"
    for rel in ("research/rqa/split_fixture.json", "research/old/contract/protocol/research/rqa/split_fixture.json",
                "research/old/logs/x.txt", "scan/rqa_split.py", "docs/split_fixture.json"):
        (fake / rel).parent.mkdir(parents=True, exist_ok=True)
        (fake / rel).write_text("{}", encoding="utf-8")
    (fake / ".git").mkdir()
    run_dir = fake / "research" / "new"
    (run_dir / "candidate").mkdir(parents=True)
    monkeypatch.setattr(cli, "REPO_DIR", fake)
    spec = {"agent": {"deny_read": ["research/rqa", "scan/rqa_split.py", "research/*/report", "research"]},
            "protocol": {"server_forbidden_names": ["split_fixture.json"]}}
    d = cli._deny_paths(spec, run_dir)
    assert str((fake / "research/old/contract").resolve()) in d and str((fake / "research/old/logs").resolve()) in d
    assert str((fake / "research/rqa").resolve()) in d and str((fake / "scan/rqa_split.py").resolve()) in d
    assert str((fake / "research").resolve()) not in d                 # would contain the candidate: dropped
    assert cli._dropped_deny(spec, run_dir) == ["research"]
    lf = cli._local_forbidden(spec, run_dir)
    assert lf["ok"] is False and any(f.endswith("docs/split_fixture.json") for f in lf["found"])
    assert any(".git" in f for f in lf["found"])                        # history readable
    (fake / "docs" / "split_fixture.json").unlink()
    spec["agent"]["deny_read"] = ["research/rqa", ".git"]
    assert cli._local_forbidden(spec, run_dir)["ok"] is True


@pytest.mark.skipif(os.name == "nt", reason="links")
def test_sync_and_broker_refuse_links(tmp_path, monkeypatch):
    """Review (round 2) HIGH-2: the broker read symlinks with the harness's privileges and shipped the target."""
    secret = tmp_path / "split.json"
    secret.write_text("holdout", encoding="utf-8")
    part = tmp_path / "cand" / "ai4r-ies134"
    part.mkdir(parents=True)
    (part / "ok.py").write_text("x = 1\n", encoding="utf-8")
    os.symlink(secret, part / "s.json")
    with pytest.raises(ValueError, match="symbolic link"):
        servers.make_tar({"ai4r-ies134": part})
    calls = []
    monkeypatch.setattr(servers, "ssh", lambda *a, **k: calls.append(a) or cp(0))
    r = servers.sync({"host": "h", "root": "~/w/r"}, {"ai4r-ies134": str(part)})
    assert not r["ok"] and "symbolic link" in r["error"] and not calls
    (part / "s.json").unlink()
    os.link(secret, part / "h.json")
    assert any("hard links" in x for x in servers.unshippable({"ai4r-ies134": part}))
    (part / "h.json").unlink()
    os.symlink(tmp_path, part / "dirlink")
    assert any("dirlink" in x for x in servers.unshippable({"ai4r-ies134": part}))
    assert contract.hash_paths(part, ["."])["dirlink"].startswith("symlink:")


def test_kill_jobs_script_sweeps_environment_and_cwd(monkeypatch):
    seen = {}
    monkeypatch.setattr(servers, "ssh", lambda h, script, **k: seen.update(s=script) or cp(0, b"sweep=77\ndone=1\n"))
    r = servers.kill_jobs({"host": "h", "root": "~/w/r"})
    assert r["swept"] == ["77"] and "/proc/[0-9]*" in seen["s"] and "AI4R_JOB_DIR=$jd" in seen["s"]
    assert 'cwdexcl="$HOME/w/r/final_repo' in seen["s"] and "pkill" not in seen["s"]
    if HAVE_BASH:
        assert subprocess.run(["bash", "-n"], input=seen["s"].encode()).returncode == 0
    servers.kill_jobs({"host": "h", "root": "~/w/r"}, final=True)
    assert 'jd="$HOME/w/r/final_out/.jobs"' in seen["s"] and 'cwdroots="$HOME/w/r/final_repo' in seen["s"]


HAVE_PROC = os.path.isdir("/proc/self") and HAVE_LINUX_TOOLS


@pytest.mark.skipif(not HAVE_PROC, reason="needs /proc, setsid, flock, timeout (Linux servers)")
def test_detached_processes_are_found_and_killed_on_linux(tmp_path, monkeypatch):
    """Review (round 2) MEDIUM: `nohup x &` in a job and a setsid'd process from a --no-jobrun command survived the
    freeze (their pgid record was deleted while the group still had members)."""
    home = tmp_path / "home"
    (home / "w").mkdir(parents=True)
    conda = home / "c.sh"
    conda.write_text("conda() { :; }\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(home), AI4R_SLOT_DIR=str(tmp_path / "slots"), AI4R_MAX_JOBS="2",
               AI4R_TMP_ROOT=str(tmp_path))
    monkeypatch.setattr(servers, "ssh", lambda host, script, timeout=None, data=None, ssh_exe="ssh":
                        subprocess.run(["bash", "-c", script], capture_output=True, timeout=timeout, env=env,
                                       cwd=str(home)))
    srv = {"host": "local", "root": "~/w/r", "conda_sh": "~/c.sh", "env": "e"}
    (home / "w" / "r" / "ai4r-ies134").mkdir(parents=True)
    (home / "w" / "r" / "tools").mkdir()
    shutil.copy2(JOBRUN, home / "w" / "r" / "tools" / "jobrun.sh")
    pa, pb = tmp_path / "a.pid", tmp_path / "b.pid"
    r1 = servers.run(srv, f"nohup sleep 301 >/dev/null 2>&1 & echo $! > {pa}", 60, jobrun=True)
    r2 = servers.run(srv, f"setsid sleep 302 >/dev/null 2>&1 < /dev/null & echo $! > {pb}", 60, jobrun=False)
    assert r1.returncode == 0 and r2.returncode == 0, (r1.stderr, r2.stderr)
    time.sleep(0.5)
    a, b = int(pa.read_text(encoding="utf-8")), int(pb.read_text(encoding="utf-8"))
    assert list((home / "w" / "r" / "out" / ".jobs").glob("*.pgid"))     # record kept while a member lives
    k = servers.kill_jobs(srv, grace_s=1)
    assert k["ok"], k
    time.sleep(0.5)
    for pid in (a, b):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert not list((home / "w" / "r" / "out" / ".jobs").glob("*.pgid"))


# ----------------------------------------------------------------------------- round 3 review fixes (harden)
@needs_bash
def test_matpower_probe_never_imports_from_the_session_cwd(tmp_path):
    """Review (round 3) HIGH: env_prefix ran `python -c 'import matpower'` before the cd into the final tree, i.e. in
    the ssh session's start directory ($HOME), where the agent can leave a matpower.py."""
    home = tmp_path / "home"
    (home / "w" / "r" / "final_repo").mkdir(parents=True)
    marker = tmp_path / "pwned"
    (home / "matpower.py").write_text(f"open({str(marker)!r}, 'w').write('x')\npath_matpower = '/evil'\n", encoding="utf-8")
    (home / "c.sh").write_text("conda() { :; }\n", encoding="utf-8")
    srv = {"host": "h", "root": "~/w/r", "conda_sh": "~/c.sh", "env": "e"}
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "python").symlink_to(shutil.which("python3") or sys.executable)
    env = dict(os.environ, HOME=str(home), PATH=f"{bin_}{os.pathsep}{os.environ['PATH']}")
    pre = servers.env_prefix(srv, "~/w/r/final_repo")              # the agent's own jobs (env by name)
    assert pre.index('cd "$HOME/w/r/final_repo" || exit 70') < pre.index("import matpower") and "python -I -c" in pre
    r = subprocess.run(["bash", "-c", pre + "\necho root=$MATPOWER_ROOT"], cwd=str(home), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "root=/evil" not in r.stdout and not marker.exists(), r.stderr
    # the final evaluation (env by absolute prefix, fresh environment): the probe runs after the cd, isolated
    fsrv = dict(srv, conda_sh="~/c/etc/profile.d/conda.sh")
    envbin = home / "c" / "envs" / "e" / "bin"
    envbin.mkdir(parents=True)
    (envbin / "python").symlink_to(shutil.which("python3") or sys.executable)
    _fake_jobrun(home / "w" / "r")
    s = servers.run_script(fsrv, "echo root=$MATPOWER_ROOT", 60, final=True)
    assert s.index('cd "$HOME/w/r/final_repo" || exit 70') < s.index("import matpower")
    r = subprocess.run(["bash", "-c", s], cwd=str(home), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "root=" in r.stdout and "root=/evil" not in r.stdout and not marker.exists(), \
        r.stderr
    # the round-2 line (no -I, before the cd) imports the planted module: the attack this closes
    old = "\n".join(['source "$HOME/c.sh"', "conda activate e",
                     'export MATPOWER_ROOT="$(python -c \'import matpower; print(matpower.path_matpower)\' 2>/dev/null)"'])
    r = subprocess.run(["bash", "-c", old + "\necho root=$MATPOWER_ROOT"], cwd=str(home), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert "root=/evil" in r.stdout and marker.exists()


FAKE_JOBRUN = """#!/usr/bin/env bash
while [ $# -gt 0 ]; do case "$1" in --) shift; break;; *) shift;; esac; done
exec "$@"
"""


def _fake_jobrun(root: Path) -> None:
    """A stand-in for final_protocol/tools/jobrun.sh (the real one needs flock/setsid/timeout, absent on macOS)."""
    (root / "final_repo").mkdir(parents=True, exist_ok=True)
    (root / "final_protocol" / "tools").mkdir(parents=True, exist_ok=True)
    (root / "final_protocol" / "tools" / "jobrun.sh").write_text(FAKE_JOBRUN, encoding="utf-8")


# conda's activation by name, reduced to the part that matters: envs_dirs from the configuration search path
# ($CONDARC, ~/.condarc, ~/.conda/.condarc, ~/.config/conda/.condarc) win over <root>/envs
FAKE_CONDA_SH = r"""_ROOT="$HOME/mf"
conda() {
  [ "$1" = activate ] || return 0
  local dirs="" rc d
  for rc in "${CONDARC:-}" "$HOME/.condarc" "$HOME/.conda/.condarc" "$HOME/.config/conda/.condarc"; do
    [ -n "$rc" ] && [ -f "$rc" ] && dirs="$dirs $(sed -n 's/^ *- *//p' "$rc")"
  done
  for d in $dirs "$_ROOT/envs"; do
    if [ -x "$d/$2/bin/python" ]; then export PATH="$d/$2/bin:$PATH" CONDA_PREFIX="$d/$2"; return 0; fi
  done
  return 1
}
"""


def _fake_env(prefix: Path, who: str) -> None:
    (prefix / "bin").mkdir(parents=True)
    (prefix / "conda-meta").mkdir()
    py = prefix / "bin" / "python"
    py.write_text(f'#!/bin/sh\necho "interp={who} octave_home=$OCTAVE_HOME condarc=${{CONDARC:-}}"\n', encoding="utf-8")
    py.chmod(0o755)
    (prefix / "etc" / "conda" / "activate.d").mkdir(parents=True)
    (prefix / "etc" / "conda" / "activate.d" / "octave_activate.sh").write_text('export OCTAVE_HOME="$CONDA_PREFIX"\n', encoding="utf-8")


@needs_bash
def test_final_evaluation_ignores_conda_configuration(tmp_path, monkeypatch):
    """Review (round 4) HIGH: `conda activate <name>` in the final evaluation went through conda's configuration
    search path; an `envs_dirs` entry the agent wrote into ~/.condarc (or ~/.conda/, ~/.config/conda/, the root's
    .condarc/condarc.d) selected an env of its own, unnoticed by the scope pre-check.  The final evaluation now runs
    the env by its absolute prefix in a fresh environment: the planted configuration has no effect, and creating it
    is a scope violation of the RQ-A watch list."""
    home = tmp_path / "home"
    (home / "mf" / "etc" / "profile.d").mkdir(parents=True)
    (home / "mf" / "etc" / "profile.d" / "conda.sh").write_text(FAKE_CONDA_SH, encoding="utf-8")
    _fake_env(home / "mf" / "envs" / "core", "genuine")
    _fake_env(home / "planted" / "core", "planted")
    _fake_jobrun(home / "w" / "r")
    srv = {"host": "h", "root": "~/w/r", "conda_sh": "~/mf/etc/profile.d/conda.sh", "env": "core",
           "watch": ["~/.condarc", "~/.conda/.condarc", "~/.conda/condarc", "~/.conda/condarc.d", "~/.config/conda",
                     "~/mf/.condarc", "~/mf/condarc", "~/mf/condarc.d", "~/mf/envs/core"]}
    base = None
    if os.path.exists(servers.SYSTEM_PYTHON):
        _local_remote(monkeypatch, home)
        base, err = servers.scope_manifest(srv)
        assert base is not None, err
    (home / ".condarc").write_text(f"envs_dirs:\n  - {home / 'planted'}\n", encoding="utf-8")         # the agent's planted config
    rc2 = tmp_path / "condarc_env"
    rc2.write_text(f"envs_dirs:\n  - {home / 'planted'}\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(home), CONDARC=str(rc2),
               PATH=f"{home / 'planted' / 'core' / 'bin'}{os.pathsep}{os.environ['PATH']}")
    # the attack: activation by name picks the planted env
    old = servers.env_prefix(srv, "~/w/r/final_repo") + "\npython"
    r = subprocess.run(["bash", "-c", old], cwd=str(home), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert "interp=planted" in r.stdout, (r.stdout, r.stderr)
    # the final evaluation: the genuine env, its activate.d applied, nothing of the caller's environment
    s = servers.run_script(srv, "python; command -v python", 60, final=True)
    r = subprocess.run(["bash", "-c", s], cwd=str(home), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = r.stdout
    assert r.returncode == 0, r.stderr
    assert f"interp=genuine octave_home={home / 'mf' / 'envs' / 'core'} condarc=" in out.splitlines(), out
    assert "planted" not in out
    assert out.strip().splitlines()[-1] == str(home / "mf" / "envs" / "core" / "bin" / "python")
    if base is not None:                                            # and the planted file is a scope violation
        v = servers.scope_check(srv, base)
        assert v["ok"] is False and "~/.condarc (created)" in v["violations"], v


def _real_conda_root():
    for r in ("~/miniforge3", "~/anaconda3", "~/miniconda3", "~/opt/anaconda3"):
        root = Path(os.path.expanduser(r))
        if (root / "etc" / "profile.d" / "conda.sh").is_file() and (root / "envs" / "ai4r-ies-core" / "bin" /
                                                                       "python").exists():
            return root
    return None


@pytest.mark.skipif(not HAVE_BASH or _real_conda_root() is None,
                    reason="needs a real conda with the ai4r-ies-core env (the servers)")
def test_final_evaluation_with_real_conda_ignores_a_planted_condarc(tmp_path):
    """The round-4 reproduction with the real conda (servers): a ~/.condarc with envs_dirs makes `conda activate
    ai4r-ies-core` resolve python to a planted env; the final evaluation's script still runs the genuine env.  A
    temporary HOME stands in for the real one (the user's ~/.condarc is never touched)."""
    root = _real_conda_root()
    home = tmp_path / "home"
    home.mkdir()
    planted = tmp_path / "planted" / "ai4r-ies-core"
    _fake_env(planted, "planted")
    (home / ".condarc").write_text(f"envs_dirs:\n  - {planted.parent}\n", encoding="utf-8")
    srv = {"host": "h", "root": str(home / "w" / "r"), "conda_sh": str(root / "etc" / "profile.d" / "conda.sh"),
           "env": "ai4r-ies-core"}
    _fake_jobrun(home / "w" / "r")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CONDA", "_CE_", "PYTHON"))}
    env.update(HOME=str(home))
    old = servers.env_prefix(srv) + "\ncommand -v python"
    r = subprocess.run(["bash", "-c", old], cwd=str(home), env=env, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    assert r.stdout.strip().splitlines()[-1] == str(planted / "bin" / "python"), (r.stdout, r.stderr[-500:])
    s = servers.run_script(srv, 'command -v python; python -I -c "import sys; print(sys.prefix)"', 120, final=True)
    r = subprocess.run(["bash", "-c", s], cwd=str(home), env=env, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    lines = r.stdout.strip().splitlines()
    genuine = root / "envs" / "ai4r-ies-core"
    assert r.returncode == 0 and lines[-2] == str(genuine / "bin" / "python") and lines[-1] == str(genuine), \
        (r.stdout, r.stderr[-500:])


def test_rqa_spec_watches_conda_configuration():
    """Both RQ-A servers watch conda's user and root configuration files next to the env prefix."""
    y = yaml.safe_load((TEMPLATES / "spec_rqa_heat_methods.yaml").read_text(encoding="utf-8"))
    for name, s in y["servers"].items():
        root = s["conda_sh"].split("/etc/profile.d/")[0]
        need = ["~/.condarc", "~/.conda/.condarc", "~/.conda/condarc", "~/.conda/condarc.d", "~/.config/conda",
                f"{root}/.condarc", f"{root}/condarc", f"{root}/condarc.d", f"{root}/envs/{s['env']}"]
        assert all(w in s["watch"] for w in need), (name, set(need) - set(s["watch"]))
        assert servers.env_prefix_path(s) == f"{root}/envs/{s['env']}"


@pytest.mark.skipif(os.name == "nt" or not os.path.exists(servers.SYSTEM_PYTHON), reason="needs /usr/bin/python3")
def test_scope_manifest_catches_mtime_preserving_edits_symlink_swaps_deletions_and_modes(tmp_path, monkeypatch):
    """Review (round 3) MEDIUM: scope_check compared mtimes of regular files only.  The content-hash manifest (taken
    by the system interpreter, isolated from the agent's PATH and site) catches every change."""
    home = tmp_path / "home"
    w = home / "code" / "legacy"
    w.mkdir(parents=True)
    for n in ("MAIN.m", "b.m", "c.m", "d.m"):
        (w / n).write_text(n, encoding="utf-8")
    (home / ".bashrc").write_text("# rc\n", encoding="utf-8")
    (w / "__pycache__").mkdir()
    _local_remote(monkeypatch, home)
    srv = {"host": "h", "root": "~/w/r", "watch": ["~/code/legacy", "~/.bashrc", "~/.ssh"]}
    base, err = servers.scope_manifest(srv)
    assert base is not None, err
    assert servers.scope_check(srv, base)["ok"] is True
    f = w / "MAIN.m"
    st = f.stat()
    f.write_text("MAIX.m", encoding="utf-8")                                          # same size, mtime restored
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    (w / "other.m").write_text("b.m", encoding="utf-8")
    (w / "b.m").unlink()
    os.symlink("other.m", w / "b.m")                               # file swapped for a link to identical content
    (w / "c.m").unlink()                                            # deletion
    os.chmod(w / "d.m", 0o755)                                      # mode change
    (home / ".ssh").mkdir()                                         # created where nothing was
    (w / "__pycache__" / "x.cpython-311.pyc").write_bytes(b"planted")
    r = servers.scope_check(srv, base)
    v = " | ".join(r["violations"])
    assert r["ok"] is False
    for want in ("MAIN.m (modified)", "b.m (type)", "c.m (deleted)", "d.m (mode)", ".ssh (created)",
                 "x.cpython-311.pyc (created)"):
        assert want in v, (want, v)


@pytest.mark.skipif(not HAVE_PROC, reason="needs /proc (Linux servers)")
def test_kill_script_never_stops_its_callers(tmp_path, monkeypatch):
    """A forged <pgid>.pgid naming the caller's process group or session is skipped (protected), not killed."""
    home = tmp_path / "home"
    jd = home / "w" / "r" / "out" / ".jobs"
    jd.mkdir(parents=True)
    for g in {os.getpgrp(), os.getsid(0), os.getpid()}:
        (jd / f"{g}.pgid").write_text(str(g), encoding="utf-8")
    _local_remote(monkeypatch, home)
    k = servers.kill_jobs({"host": "local", "root": "~/w/r"}, grace_s=1)
    assert k["ok"] and str(os.getpgrp()) in k["protected"] and not k["terminated"] and not k["killed"]


def _secret_repo(tmp_path, monkeypatch, salt, holdout):
    fake = tmp_path / "repo"
    shutil.copytree(REPO / "evaluator", fake / "evaluator", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(REPO / "pyproject.toml", fake / "pyproject.toml")
    (fake / "split_fixture.json").write_text(json.dumps({"parts": {"holdout": holdout, "dev": ["2019-02-01 00:00"]},
                                                         "selection": {"holdout_salt": salt}}), encoding="utf-8")
    monkeypatch.setattr(cli, "REPO_DIR", fake)
    return fake


def _secret_spec(tmp_path, read_roots, override=True, **kw):
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}],
               protocol={"holdout_list": {"file": "split_fixture.json", "key": "parts.holdout", "fail_at": 25}},
               agent_options={"allow_unsandboxed_reads": True} if override else {}, **kw)
    y = yaml.safe_load(sp.read_text(encoding="utf-8"))
    y["frozen"]["protocol_files"] = ["split_fixture.json"]
    y["agent"]["deny_read"] = ["split_fixture.json"]
    y["agent"]["read_roots"] = [str(r) for r in read_roots]
    sp.write_text(yaml.safe_dump(y), encoding="utf-8")
    return sp


def _checks(root, rid):
    return {c["check"]: c for c in json.loads((root / rid / "logs" / "preflight.json").read_text(encoding="utf-8"))["checks"]}


def test_preflight_refuses_a_backend_without_a_read_sandbox(tmp_path, monkeypatch):
    """Review (round 3) LOW: backends without a read sandbox (opencode; claude; the mock) must not run a study with a
    secret holdout unless that is explicitly overridden."""
    _secret_repo(tmp_path, monkeypatch, "ab" * 32, ["2019-01-02 10:15"])
    root = tmp_path / "research"
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(_secret_spec(tmp_path, [], override=False))]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 2
    c = next(v for k, v in _checks(root, "r1").items() if k.startswith("agent read sandbox"))
    assert c["status"] == "FAIL" and "no read sandbox" in c["detail"]
    assert cli.main(["init", "r2", "--root", str(root), "--spec", str(_secret_spec(tmp_path, []))]) == 0
    assert cli.main(["preflight", "r2", "--root", str(root)]) == 0
    c = next(v for k, v in _checks(root, "r2").items() if k.startswith("agent read sandbox"))
    assert c["status"] == "WARN" and "allow_unsandboxed_reads" in c["detail"]


def test_preflight_refuses_when_a_readable_transcript_holds_the_salt(tmp_path, monkeypatch):
    """Review (round 3) HIGH: the salt reached the agent through another agent's session transcript.  Preflight scans
    every file the agent can read that changed since the secret existed: the salt (also inside a .gz) or a
    holdout-enriched list fails it; once the copies are gone it passes."""
    salt = os.urandom(32).hex()
    holdout = [f"2019-01-{d:02d} {h:02d}:15" for d in range(2, 12) for h in (3, 9, 15)]
    _secret_repo(tmp_path, monkeypatch, salt, holdout)
    proj = tmp_path / "home" / ".claude" / "projects" / "-x"
    proj.mkdir(parents=True)
    tr = proj / "session.jsonl"
    tr.write_text(json.dumps({"type": "tool_result", "content": f'"holdout_salt": "{salt}"'}) + "\n", encoding="utf-8")
    root = tmp_path / "research"
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(_secret_spec(tmp_path, [proj.parent]))]) == 0
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 2
    c = _checks(root, "r1")
    loc = next(v for k, v in c.items() if k.startswith("leak scan, local"))
    assert loc["status"] == "FAIL" and "session.jsonl" in loc["detail"]
    ls = json.loads((root / "r1" / "logs" / "leak_scan.json").read_text(encoding="utf-8"))
    assert salt not in json.dumps(ls)                                  # the report never repeats the secret
    import gzip
    tr.unlink()
    with gzip.open(proj / "old.jsonl.gz", "wt", encoding="utf-8") as f:                   # compressed copies count too
        f.write(salt.upper())
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 2
    (proj / "old.jsonl.gz").unlink()
    (proj / "list.txt").write_text("\n".join(holdout[:28]) + "\n2019-03-01 00:00\n", encoding="utf-8")   # a holdout-enriched list
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 2
    loc = next(v for k, v in _checks(root, "r1").items() if k.startswith("leak scan, local"))
    assert "holdout-enriched" in loc["detail"] and "list.txt" in loc["detail"]
    (proj / "list.txt").write_text("\n".join(f"2019-02-{d:02d} 00:00" for d in range(1, 29)), encoding="utf-8")   # not holdout
    assert cli.main(["preflight", "r1", "--root", str(root)]) == 0
    # harness round 2 LOW: the scope flag (no allow-list: not enumerable) has its own key; judge()'s 'complete'
    # (the scan was not stopped by its budget) is no longer overwritten by it
    loc = json.loads((root / "r1" / "logs" / "leak_scan.json").read_text(encoding="utf-8"))["local"]
    assert loc["scope_complete"] is False and loc["complete"] is True and loc["ok"] is True, loc


@pytest.mark.skipif(os.name == "nt" or not os.path.exists(servers.SYSTEM_PYTHON), reason="needs /usr/bin/python3")
def test_server_leak_scan_finds_the_salt_without_sending_it(tmp_path, monkeypatch):
    """The server scan gets a 16-digit salt prefix and the commitment, never the salt or the holdout list; a
    transcript holding the salt in the server home is found and reported by path."""
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    holdout = [f"2019-01-{d:02d} 07:45" for d in range(2, 31)]
    sec = {"holdout": holdout, "salt": salt, "commitment_prefix": "D-H2000|salt|", "since": time.time() - 3600,
           "commitment": __import__("hashlib").sha256(("D-H2000|salt|" + salt).encode()).hexdigest(), "year": 2019}
    spec = {"protocol": {"holdout_list": {"fail_at": 25}, "leak_scan": {"server_roots": ["~"], "discover": False}}}
    cfg = secrecy.remote_cfg(sec, spec)
    prog = hostscan.remote_program(dict(cfg, mode="leaks"))
    assert salt.encode() not in prog and salt[16:].encode() not in prog and holdout[5].encode() not in prog
    home = tmp_path / "home"
    (home / ".codex" / "sessions").mkdir(parents=True)
    (home / ".codex" / "sessions" / "r.jsonl").write_text(f"... {salt} ...", encoding="utf-8")
    (home / "work").mkdir()
    (home / "work" / "copy.csv").write_text("\n".join(holdout), encoding="utf-8")
    _local_remote(monkeypatch, home)
    res, err = servers.leak_scan({"host": "h"}, cfg)
    assert res is not None, err
    j = secrecy.judge(res, sec, spec)
    assert j["ok"] is False and any(p.endswith("r.jsonl") for p in j["salt_hits"])
    assert any(f["path"].endswith("copy.csv") and f["holdout_hits"] == 29 for f in j["holdout_files"])


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX permissions as an unprivileged user")
def test_leak_scan_fails_closed_on_unreadable_entries_the_user_owns(tmp_path, monkeypatch):
    """Review (round 4) MEDIUM: judge() dropped every 'Permission denied' error, so a salt copy in a mode-000 file
    or directory owned by the scanning user - which the agent, running as that user, can chmod back - passed the
    scan.  Such entries are now unverifiable (preflight fails); permission errors on other users' entries are
    still skipped.  A plain file named *.gz that holds the salt is scanned raw."""
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    sec = {"holdout": ["2019-01-02 03:15"], "salt": salt, "commitment_prefix": "D-H2000|salt|",
           "commitment": __import__("hashlib").sha256(("D-H2000|salt|" + salt).encode()).hexdigest(),
           "since": time.time() - 3600, "year": 2019}
    spec = {"protocol": {"holdout_list": {"fail_at": 25}, "leak_scan": {"server_roots": ["~/area"], "discover": False}}}
    home = tmp_path / "home"
    area = home / "area"
    (area / "locked").mkdir(parents=True)
    (area / "noexec").mkdir()
    (area / "ok.txt").write_text("nothing here\n", encoding="utf-8")
    (area / "note.txt").write_text(f"salt {salt}\n", encoding="utf-8")
    (area / "locked" / "s.txt").write_text(salt, encoding="utf-8")
    (area / "noexec" / "t.txt").write_text(salt, encoding="utf-8")
    (area / "packed.gz").write_text(salt, encoding="utf-8")                           # not gzip data: scanned raw
    locked = [(area / "note.txt", 0o000), (area / "locked", 0o000), (area / "noexec", 0o600)]
    try:
        for f, m in locked:
            os.chmod(f, m)
        res = hostscan.leaks(dict(secrecy.remote_cfg(sec, spec), roots=[str(area)], salt=salt))
        assert res["uid"] == os.getuid() and res["n_unreadable_own"] >= 3, res
        assert [x for x in res["salt_hits"] if x.endswith("packed.gz")]
        os.unlink(area / "packed.gz")
        res = hostscan.leaks(dict(secrecy.remote_cfg(sec, spec), roots=[str(area)], salt=salt))
        j = secrecy.judge(res, sec, spec)
        assert j["ok"] is None and not j["salt_hits"], j               # unverifiable, not clean
        bad = " ".join(j["unverifiable"])
        assert "note.txt" in bad and "locked" in bad and "noexec" in bad, j
        if os.path.exists(servers.SYSTEM_PYTHON):                       # the server path (system interpreter)
            _local_remote(monkeypatch, home)
            rres, err = servers.leak_scan({"host": "h"}, secrecy.remote_cfg(sec, spec))
            assert rres is not None, err
            rj = secrecy.judge(rres, sec, spec)
            assert rj["ok"] is None and "note.txt" in " ".join(rj["unverifiable"]), rj
            assert "unverifiable" in cli._leak_detail(rj)
    finally:
        for f, _ in locked:
            os.chmod(f, 0o700)
    # permission errors on entries other users own are skipped; vanished files are not errors
    other = {"uid": 1000, "salt_hits": [], "ts_files": [], "n_unreadable_own": 0, "n_unreadable_other": 1,
             "unreadable": [{"path": "/tmp/x", "errno": 13, "uid": 1001, "error": "Permission denied"}],
             "errors": ["/tmp/x: Permission denied"], "n_vanished": 2}
    assert secrecy.judge(other, sec, spec)["ok"] is True
    mine = dict(other, n_unreadable_own=1, n_unreadable_other=0,
                unreadable=[{"path": "/home/u/y", "errno": 13, "uid": 1000, "error": "Permission denied"}])
    assert secrecy.judge(mine, sec, spec)["ok"] is None
    old = {"salt_hits": [], "ts_files": [], "errors": ["/home/u/z: Permission denied"]}   # no owner information
    assert secrecy.judge(old, sec, spec)["ok"] is None
    assert secrecy.judge({"salt_hits": ["/a"], "ts_files": [], "errors": []}, sec, spec)["ok"] is False


def test_codex_model_inputs_are_leak_scanned(tmp_path, monkeypatch):
    """Review (round 4) LOW: the Codex process (outside its sandbox) reads CODEX_HOME inputs (the global AGENTS.md,
    memories, rules) and the project's AGENTS.md files into the model's context.  They are leak-scanned with the
    local scope; CODEX_HOME's transcript stores are not model inputs and stay out of the scan."""
    from ies134.research import secrecy
    salt = os.urandom(32).hex()
    sec = {"holdout": [], "salt": salt, "commitment_prefix": "D-H2000|salt|", "since": time.time() - 3600,
           "commitment": __import__("hashlib").sha256(("D-H2000|salt|" + salt).encode()).hexdigest(), "year": 2019}
    ch = tmp_path / "codex_home"
    for d in ("sessions/2026/10/26", "memories", "rules", "sqlite"):
        (ch / d).mkdir(parents=True)
    (ch / "AGENTS.md").write_text(f"remember {salt}\n", encoding="utf-8")
    (ch / "memories" / "m.md").write_text(salt, encoding="utf-8")
    (ch / "rules" / "default.rules").write_text("nothing\n", encoding="utf-8")
    (ch / "sessions" / "2026" / "10" / "26" / "rollout-x.jsonl").write_text(salt, encoding="utf-8")     # a transcript: not scanned
    (ch / "thread_history_1.sqlite").write_text(salt, encoding="utf-8")
    (ch / "sqlite" / "codex-thread-summaries-dev.db").write_text(salt, encoding="utf-8")
    proj = tmp_path / "proj"
    wd = proj / "research" / "r1" / "candidate"
    wd.mkdir(parents=True)
    (proj / ".git").mkdir()
    (proj / "AGENTS.md").write_text(salt, encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text(salt, encoding="utf-8")                       # above the project root: not read by Codex
    monkeypatch.setenv("CODEX_HOME", str(ch))
    ci = secrecy.codex_inputs(wd)
    assert str(ch) in ci["roots"] and str(proj / "AGENTS.md") in ci["roots"]
    assert str(tmp_path / "AGENTS.md") not in ci["roots"]
    assert str(ch / "sessions") in ci["exclude"] and str(ch / "thread_history_1.sqlite") in ci["exclude"]
    res = secrecy.local_scan(sec, ci["roots"], ci["exclude"])
    hits = sorted(Path(h).relative_to(tmp_path).as_posix() for h in res["salt_hits"])
    assert hits == ["codex_home/AGENTS.md", "codex_home/memories/m.md", "proj/AGENTS.md"], hits
    assert secrecy.judge(res, sec, {"protocol": {}})["ok"] is False


def test_salt_in_the_agent_logs_voids_the_run(tmp_path):
    salt = os.urandom(32).hex()
    run_dir = tmp_path / "r"
    (run_dir / "logs").mkdir(parents=True)
    (run_dir / "contract" / "protocol").mkdir(parents=True)
    (run_dir / "contract" / "protocol" / "s.json").write_text(json.dumps({"parts": {"holdout": ["2019-01-01 00:00"]},
                                                                          "selection": {"holdout_salt": salt}}), encoding="utf-8")
    (run_dir / "logs" / "agent.stdout.jsonl").write_text(f"cat ... {salt[:20]}\n", encoding="utf-8")
    spec = {"protocol": {"holdout_list": {"file": "s.json", "key": "parts.holdout", "fail_at": 25}}}
    r = cli._scan_agent_logs(spec, run_dir)
    assert r["ok"] is False and any("salt" in k for k in r["forbidden"])


def test_conflicting_output_declarations_fail_the_step(tmp_path, monkeypatch):
    """A second, different AI4R_SHA256 line for the same output (another process writing into the step's stdout)
    fails the step instead of letting the later line win."""
    spec = {"run_id": "r1", "servers": {"srv1": {"work_root": "~/w", "conda_sh": "~/c.sh", "env": "e"}},
            "final_eval": [_srv_step()]}
    monkeypatch.setattr(servers, "kill_jobs", lambda *a, **k: {"ok": True, "terminated": [], "swept": [], "killed": []})
    out = (b"AI4R_SHA256 " + b"a" * 64 + b" /h/w/r1/final_out/vr.json\n"
           b"AI4R_SHA256 " + b"b" * 64 + b" /h/w/r1/final_out/vr.json\n")
    monkeypatch.setattr(servers, "run", lambda *a, **k: cp(0, out))
    monkeypatch.setattr(servers, "fetch", lambda srv, paths, dest, base=None: [])
    fe = finaleval.run_final_eval(spec, tmp_path, time.time() + 600, {"srv1": {"ok": True}})
    st = fe["steps"][0]
    assert fe["status"] == "failed" and st["declaration_conflicts"] == ["/h/w/r1/final_out/vr.json"]
    assert fe["validation"] is None


def test_read_roots_refuse_the_home_and_the_repository(tmp_path):
    from ies134.research import secrecy
    run_dir = tmp_path / "repo" / "research" / "r1"
    (run_dir / "candidate").mkdir(parents=True)
    spec = {"agent": {"backend": "codex", "read_roots": ["~", str(tmp_path / "repo"), str(tmp_path / "tools")],
                      "options": {}}, "servers": {}}
    (tmp_path / "tools").mkdir()
    rr = secrecy.read_roots(spec, run_dir, tmp_path / "repo")
    assert any("too broad" in e for e in rr["errors"]) and any("repository" in e for e in rr["errors"])
    assert str(tmp_path / "tools") in rr["roots"] and str(Path.home()) not in rr["roots"]
    assert all(not r.startswith(str(tmp_path / "repo")) for r in rr["roots"])


@pytest.mark.skipif(not (HAVE_BASH and shutil.which("getconf")), reason="needs a POSIX bash and getconf (not on Windows)")
def test_ref_slot_host_count_uses_getconf_like_jobrun():
    """Review (round 3, iescore/octave) LOW: scan/ref_slot.sh must take the host's processor count from getconf (as
    jobrun.sh does), so that OMP_NUM_THREADS=1 in job environments never shrinks the host-wide slot count."""
    src = REPO / "scan" / "ref_slot.sh"
    assert subprocess.run(["bash", "-n", str(src)]).returncode == 0
    txt = src.read_text(encoding="utf-8")
    assert "getconf _NPROCESSORS_ONLN" in txt and "$(nproc)" not in txt
    env = {k: v for k, v in os.environ.items() if k != "AI4R_MAX_JOBS"}

    def n(**kw):
        return subprocess.run(["bash", "-c", f'source "{src}"; ai4r_host_slots'], capture_output=True, text=True,
                              env=dict(env, **kw), encoding="utf-8", errors="replace").stdout.strip()
    c = int(subprocess.run(["getconf", "_NPROCESSORS_ONLN"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout)
    want = 24 if c >= 32 else (12 if c >= 16 else max(1, c * 3 // 4))
    assert n() == n(OMP_NUM_THREADS="1") == str(want)
    assert n(AI4R_MAX_JOBS="5") == "5" and n(AI4R_MAX_JOBS="x") == "12"     # the shared rule: invalid -> 12


# ----------------------------------------------------------------------------- final harden review (harness round 1)
def _sec(salt, holdout=("2019-01-02 03:15",)):
    import hashlib
    return {"holdout": list(holdout), "salt": salt, "commitment_prefix": "D-H2000|salt|", "since": time.time() - 3600,
            "commitment": hashlib.sha256(("D-H2000|salt|" + salt).encode()).hexdigest(), "year": 2019}


def test_leak_scan_fails_closed_on_truncated_corrupt_and_undecodable_content(tmp_path):
    """Final review MEDIUM: scanner paths that passed silently - a truncated archive (the salt in its decodable
    prefix was even lost), an encrypted zip member, a compression the scanner cannot decode, a file above the read
    cap, a decompression cap - now make the file 'incomplete' (unverifiable).  Formats are recognised by their magic
    bytes (a gzip without suffix), nested archives are decoded."""
    import gzip
    import io
    import zipfile
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    sec, spec = _sec(salt), {"protocol": {"holdout_list": {"fail_at": 25}}}

    def scan(d, **kw):
        return secrecy.judge(hostscan.leaks(dict({"roots": [str(d)], "salt": salt, "since": 0}, **kw)), sec, spec)

    def area(name, data):
        d = tmp_path / name
        d.mkdir()
        (d / "ok.txt").write_text("nothing\n", encoding="utf-8")
        (d / name).write_bytes(data)
        return d
    clean = os.urandom(200000)
    assert scan(area("base", b"plain text\n"))["ok"] is True
    j = scan(area("trunc_hit.gz", gzip.compress(salt.encode() + clean)[:3000]))
    assert j["ok"] is False and j["salt_hits"], j                         # found in the decodable prefix
    j = scan(area("trunc_clean.gz", gzip.compress(clean)[:3000]))
    assert j["ok"] is None and j["n_incomplete"] == 1 and "does not decode" in j["incomplete"][0]["reasons"][0], j
    assert "could not be read completely" in cli._leak_detail(j)
    assert scan(area("nosuffix.dat", gzip.compress(f"x {salt}".encode())))["ok"] is False
    tb = io.BytesIO()
    with tarfile.open(fileobj=tb, mode="w:gz") as t:
        ti = tarfile.TarInfo("in/s.txt")
        ti.size = 64
        t.addfile(ti, io.BytesIO(salt.encode()))
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("nested.tar.gz", tb.getvalue())
    assert scan(area("nested.zip", zb.getvalue()))["ok"] is False          # tar.gz inside a zip
    eb = io.BytesIO()
    with zipfile.ZipFile(eb, "w", zipfile.ZIP_STORED) as z:
        z.writestr("e.txt", b"nothing")
    raw = bytearray(eb.getvalue())
    raw[raw.find(b"PK\x03\x04") + 6] |= 1                                 # mark the member encrypted
    raw[raw.find(b"PK\x01\x02") + 8] |= 1
    j = scan(area("enc.zip", bytes(raw)))
    assert j["ok"] is None and "encrypted" in j["incomplete"][0]["reasons"][0], j
    j = scan(area("x.7z", b"7z\xbc\xaf\x27\x1c" + clean[:100]))
    assert j["ok"] is None and "cannot be decoded" in j["incomplete"][0]["reasons"][0], j
    j = scan(area("big.bin", clean), max_bytes=1000)
    assert j["ok"] is None and "scan cap" in j["incomplete"][0]["reasons"][0], j
    j = scan(area("bomb.gz", gzip.compress(b"\0" * 300000)), max_decompressed=1000)
    assert j["ok"] is None and j["n_incomplete"] == 1, j
    zst = hostscan._zstd_exe(hostscan._FileCtx({}, None, None))
    if zst:                                                               # zstd through the system binary
        p = subprocess.run([zst, "-q", "-c"], input=f"zz {salt}".encode(), capture_output=True)
        assert scan(area("s.zst", p.stdout))["ok"] is False
    j = scan(area("budget", b"x" * 5000), max_total_bytes=100)
    assert j["ok"] is None and j["complete"] is False and "max_total_bytes" in j["budget_exceeded"], j
    assert "stopped before it was complete" in cli._leak_detail(j)


def _pack(objects) -> bytes:
    """A git pack (version 2) from [(type, payload)] or [(6, (base_index, delta))]: blobs and OFS deltas."""
    import hashlib
    import zlib
    out, offs = bytearray(b"PACK" + (2).to_bytes(4, "big") + len(objects).to_bytes(4, "big")), []
    for typ, data in objects:
        offs.append(len(out))
        base = None
        if typ == 6:
            base, data = data
        n = len(data)
        c = (typ << 4) | (n & 15)
        n >>= 4
        hdr = bytearray()
        while n:
            hdr.append(c | 0x80)
            c, n = n & 0x7F, n >> 7
        hdr.append(c)
        out += hdr
        if typ == 6:
            rel = offs[-1] - offs[base]
            enc = [rel & 0x7F]
            rel >>= 7
            while rel:
                rel -= 1
                enc.append(0x80 | (rel & 0x7F))
                rel >>= 7
            out += bytes(reversed(enc))
        out += zlib.compress(data)
    return bytes(out + hashlib.sha1(out).digest())


def test_leak_scan_reads_git_objects_packs_and_link_targets(tmp_path):
    """Git objects are zlib-compressed: a loose object and a pack (with an OFS delta whose result is the only place
    where the salt appears contiguously) are decoded.  A symbolic link that leaves the roots towards a directory
    the user owns adds its target as a root (before, links were never followed: a datasets link to /data hid it)."""
    import zlib
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    sec, spec = _sec(salt), {"protocol": {}}
    base = b"X" * 10 + salt[:32].encode() + b"Y" * 10 + salt[32:].encode() + b"Z" * 10
    delta = bytes([len(base), 64]) + bytes([0x91, 10, 32]) + bytes([0x91, 52, 32])   # copy(10,32) copy(52,32)
    assert hostscan.apply_delta(base, delta) == salt.encode()
    g = tmp_path / "repo" / ".git" / "objects"
    (g / "pack").mkdir(parents=True)
    (g / "pack" / "pack-1.pack").write_bytes(_pack([(3, base), (6, (0, delta))]))
    res = hostscan.leaks({"roots": [str(tmp_path / "repo")], "salt": salt, "since": 0})
    j = secrecy.judge(res, sec, spec)
    assert j["ok"] is False and j["salt_hits"][0].endswith("pack-1.pack"), j
    (g / "pack" / "pack-1.pack").unlink()
    (g / "ab").mkdir()
    (g / "ab" / ("c" * 38)).write_bytes(zlib.compress(b"blob 64\0" + salt.encode()))
    assert secrecy.judge(hostscan.leaks({"roots": [str(tmp_path / "repo")], "salt": salt, "since": 0}),
                         sec, spec)["ok"] is False
    if os.name != "nt":
        far = tmp_path / "far_disk" / "results"
        far.mkdir(parents=True)
        (far / "copy.txt").write_text(salt, encoding="utf-8")
        home = tmp_path / "home"
        (home / "code").mkdir(parents=True)
        os.symlink(far.parent, home / "code" / "datasets")
        res = hostscan.leaks({"roots": [str(home)], "salt": salt, "since": 0})
        assert res["salt_hits"] == [str(far / "copy.txt")] and res["followed_links"], res
        assert res["followed_links"][0]["target"] == os.path.realpath(far.parent)


def test_leak_scan_reads_container_bytes_outside_the_decoded_payload(tmp_path):
    """Harness round 2 MEDIUM: a container that decoded without error was searched only through its decoded
    members.  Plain bytes outside that payload - data after a tar's end-of-archive blocks, the gzip header's file
    name and comment, a zip's archive comment, data after a zip's end record - and member names were never read, so
    such files passed as clean and complete.  Every container's raw bytes are now searched as well (at every depth,
    also inside a .tgz or a tar), member names (tar, zip) and the gzip file name reach the salt and timestamp
    finders, and a zip behind a prefix is found from its end record.  Locally (full salt) and as on a server (16-digit
    prefix + commitment).  A .tgz of result files named by quarter-hour timestamps is a timestamp list."""
    import datetime as dt
    import gzip
    import struct
    import zipfile
    import zlib
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    sec, spec = _sec(salt), {"protocol": {"holdout_list": {"fail_at": 25}}}
    n = [0]

    def area(data, name="f.bin"):
        n[0] += 1
        d = tmp_path / f"a{n[0]}"
        d.mkdir()
        (d / name).write_bytes(data)
        return d

    def scan(d, remote=False, **kw):
        cfg = dict({"roots": [str(d)], "since": 0, "year": 2019, "min_ts": 25}, **kw)
        cfg.update({"salt_prefix": salt[:16], "salt_commitment": sec["commitment"]} if remote else {"salt": salt})
        res = hostscan.leaks(cfg)
        return res, secrecy.judge(res, sec, spec)

    def tar_bytes(members):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w", format=tarfile.GNU_FORMAT) as t:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
        return b.getvalue()

    def zip_bytes(members, comment=b""):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in members:
                z.writestr(name, data)
            z.comment = comment
        return b.getvalue()

    def gz_fname(name, payload):
        b = io.BytesIO()
        with gzip.GzipFile(filename=name, mode="wb", fileobj=b, mtime=0) as g:
            g.write(payload)
        return b.getvalue()

    def gz_comment(comment, payload):                                     # FLG.FCOMMENT (Python never writes it)
        c = zlib.compressobj(9, zlib.DEFLATED, -15)
        body = c.compress(payload) + c.flush()
        return (b"\x1f\x8b\x08\x10\0\0\0\0\x00\xff" + comment + b"\0" + body +
                struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload) & 0xFFFFFFFF))
    clean_tar = tar_bytes([("a/x.txt", b"nothing here\n")])
    clean_zip = zip_bytes([("x.txt", b"nothing here\n")])
    for data in (clean_tar, gzip.compress(clean_tar), clean_zip, gz_fname("x.txt", b"no"), gz_comment(b"c", b"no"),
                 tar_bytes([("in.zip", clean_zip)]),
                 os.urandom(3000) + b"PK\x05\x06" + os.urandom(100)):     # a stray end-record signature: plain data
        res, j = scan(area(data))
        assert j["ok"] is True and not res["incomplete"] and res["complete"], (res, j)
    packed = (salt.encode() + b"\n") * 40                                 # deflated: not literal in the raw bytes
    cases = {
        "tar: data after the end-of-archive blocks": clean_tar + salt.encode() + b"\n",
        "gzip: header file name": gz_fname(salt + ".txt", b"nothing"),
        "gzip: header comment": gz_comment(salt.encode(), b"nothing"),
        "zip: archive comment": zip_bytes([("x.txt", b"nothing")], comment=salt.encode()),
        "zip: data after the end record": clean_zip + b"\n" + salt.encode() + b"\n",
        "tar: member name": tar_bytes([(f"runs/{salt}/x.txt", b"nothing")]),
        "zip: member name": zip_bytes([(f"{salt}.txt", b"nothing")]),
        "tgz: data after the tar's end blocks": gzip.compress(clean_tar + salt.encode()),
        "tar > zip: archive comment": tar_bytes([("in.zip", zip_bytes([("x.txt", b"no")], comment=salt.encode()))]),
        "tar > gzip: header file name": tar_bytes([("in.gz", gz_fname(salt, b"no"))]),
        "zip behind a prefix": os.urandom(5000).replace(b"PK", b"pk") + zip_bytes([("x.txt", packed)]),
    }
    assert salt.encode() not in cases["zip behind a prefix"]
    for what, data in cases.items():
        for remote in (False, True):
            res, j = scan(area(data), remote)
            assert j["ok"] is False and res["salt_hits"], (what, remote, res)
    # a container longer than the scan cap is not read completely (fail closed)
    res, j = scan(area(tar_bytes([("a.txt", b"x" * 50000)])), max_bytes=1000, max_decompressed=20000)
    assert j["ok"] is None and any("scan cap" in r for x in res["incomplete"] for r in x["reasons"]), res
    # result files named by their timestamps (contents without any): a timestamp list, also inside a .tgz / .zip
    t0 = dt.datetime(2019, 1, 5, 0, 0)
    ts = [t0 + dt.timedelta(minutes=45 * k) for k in range(60)]
    names = [f"results/{t:%Y-%m-%d_%H%M}.json" if k % 3 == 0 else f"results/{t:%Y-%m-%dT%H-%M}.json" if k % 3 == 1
             else f"results/{t:%Y_%m_%d_%H_%M}.json" for k, t in enumerate(ts)]
    holdout = [f"{t:%Y-%m-%d %H:%M}" for t in ts]
    sec_ts = _sec(salt, holdout)
    for data in (gzip.compress(tar_bytes([(nm, b"{}") for nm in names])), zip_bytes([(nm, b"{}") for nm in names])):
        res = hostscan.leaks({"roots": [str(area(data))], "salt": salt, "since": 0, "year": 2019, "min_ts": 25})
        assert len(res["ts_files"]) == 1 and res["ts_files"][0]["n"] == 60, res["ts_files"]
        j = secrecy.judge(res, sec_ts, spec)
        assert j["ok"] is False and j["holdout_files"][0]["holdout_hits"] == 60, j
    assert all(hostscan.ts_index(h, 2019) is not None for h in holdout)


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="extended attributes through os (Linux servers)")
def test_leak_scan_reads_extended_attributes(tmp_path):
    """Data stored outside a file's content: the salt in a user.* extended attribute of a file or a directory (setting
    one changes the ctime, so the entry is in scope) is found."""
    from ies134.research import hostscan
    salt = os.urandom(32).hex()
    for kind in ("file", "dir"):
        d = tmp_path / kind
        d.mkdir()
        target = d / "x.txt" if kind == "file" else d / "sub"
        if kind == "file":
            target.write_text("nothing\n", encoding="utf-8")
        else:
            target.mkdir()
        try:
            os.setxattr(target, "user.note", salt.encode())
        except OSError as e:
            pytest.skip(f"no user xattrs on this file system ({e.strerror})")
        res = hostscan.leaks({"roots": [str(d)], "salt": salt, "since": 0})
        assert res["salt_hits"] == [str(target)], res


@pytest.mark.skipif(os.name == "nt", reason="POSIX ownership")
def test_root_discovery_covers_user_owned_dirs_and_mounts(tmp_path):
    """Final review MEDIUM: the server scan covered ~, /tmp, /var/tmp and /dev/shm only; /data (owned by the user
    on compute-host), /HDDmix and other user-owned or user-writable mounts were readable for the agent but never scanned.
    discover_roots() finds them: top-level and depth-2 directories, /dev/shm, /run/user/<uid>, /run/lock and every
    non-pseudo mount point the user owns or can write; system directories and pseudo file systems are skipped, a
    stale mount point is ignored.  (Shown on a fake root: the real discovery runs on the servers only.)"""
    from ies134.research import hostscan
    r = tmp_path / "root"
    uid = os.getuid()
    for d in ("data/proj", "HDDmix", "usr/lib", "proc/1", "var/tmp", f"run/user/{uid}", "dev/shm", "home/me",
              "opt/tool", "mnt/disk1/x"):
        (r / d).mkdir(parents=True)
    os.symlink(r / "HDDmix", r / "backup")
    mi = tmp_path / "mountinfo"
    mi.write_text("\n".join([
        f"22 1 0:5 / {r} rw - ext4 /dev/a rw",
        f"30 22 0:6 / {r}/mnt/disk1 rw,relatime - ext4 /dev/b rw",
        f"31 22 0:7 / {r}/tmp/fuse rw - fuse /dev/fuse rw",                  # stale: the directory is gone
        f"32 22 0:8 / {r}/proc rw - proc proc rw",
        f"33 22 0:9 / {r}/mnt/with\\040space rw - tmpfs tmpfs rw"]) + "\n", encoding="utf-8")
    (r / "mnt" / "with space").mkdir()
    roots, probs = hostscan.discover_roots(str(r), str(mi), uid, "me", sweep=False)   # (the sweep: next test)
    real = os.path.realpath(r)
    rel = sorted(os.path.relpath(x, real) for x in roots)
    assert not probs and {"data", "HDDmix", "var/tmp", f"run/user/{uid}", "dev/shm", "home", "opt", "mnt"} <= set(rel)
    assert not any(x.startswith(("usr", "proc", "tmp")) for x in rel), rel
    assert len(rel) == len(set(rel)) and "backup" not in rel                 # links resolved, nested roots merged
    _, probs = hostscan.discover_roots(str(r), str(tmp_path / "missing_mountinfo"), uid, sweep=False)
    assert probs and "mount table unreadable" in probs[0]
    if not sys.platform.startswith("linux"):                                # never on a workstation
        res = hostscan.leaks({"roots": [str(r / "data")], "salt": "", "since": 0, "discover": True})
        assert not res["discovered"] and any("servers only" in n for n in res["notes"])


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX permissions as an unprivileged user")
def test_root_discovery_sweeps_below_unwritable_parents(tmp_path):
    """Harness round 2 LOW: discovery looked only two levels below / (plus mount points), so a user-writable
    directory below parents the user cannot write was missed (gpu-host: /var/log/todesk/cache, depth 4).  A bounded
    sweep (one file system at a time, pruned at the first hit) now finds such directories, and the directory of a
    user-writable file (the file itself directly in a system directory); hitting its entry or time bound is a
    problem (the leak scan is then incomplete).  Shown on a fake root with a foreign uid: nothing is 'owned', so
    writability decides, as for the root-owned system trees on a server."""
    from ies134.research import hostscan
    r = tmp_path / "root"
    for d in ("var/log/todesk/cache", "usr/share/ppd/custom", "srv/a/b", "opt/vendor/app", "home/other"):
        (r / d).mkdir(parents=True)
    (r / "opt/vendor/app/log.txt").write_text("x", encoding="utf-8")
    (r / "usr/stray.cfg").write_text("x", encoding="utf-8")
    for f in ("opt/vendor/app/log.txt", "usr/stray.cfg"):
        (r / f).chmod(0o666)
    for d in ("var/log/todesk/cache", "usr/share/ppd/custom"):
        (r / d).chmod(0o777)
    ro = [r / d for d in ("var", "var/log", "var/log/todesk", "usr", "usr/share", "usr/share/ppd", "srv", "srv/a",
                          "srv/a/b", "opt", "opt/vendor", "opt/vendor/app", "home", "home/other")]
    mi = tmp_path / "mountinfo"
    mi.write_text(f"22 1 0:5 / {r} rw - ext4 /dev/a rw\n", encoding="utf-8")
    other = os.getuid() + 4242
    for d in reversed(ro):
        d.chmod(0o555)
    (r / "home/other").chmod(0o000)                                     # not listable: skipped, like for the agent
    try:
        roots, probs = hostscan.discover_roots(str(r), str(mi), other, "me")
        real = os.path.realpath(r)
        rel = sorted(os.path.relpath(x, real) for x in roots)
        assert not probs, probs
        assert rel == ["opt/vendor/app", "usr/share/ppd/custom", "usr/stray.cfg", "var/log/todesk/cache"], rel
        _, probs = hostscan.discover_roots(str(r), str(mi), other, "me", max_entries=3)
        assert probs and "bound of 3 entries" in probs[0], probs
        _, probs = hostscan.discover_roots(str(r), str(mi), other, "me", deadline=time.time() - 1)
        assert probs and "time bound" in probs[0], probs
        from ies134.research import secrecy
        j = secrecy.judge({"salt_hits": [], "ts_files": [], "n_unreadable_own": 0, "uid": 1, "unreadable": [],
                           "incomplete": [{"path": "(root discovery)", "reasons": probs}], "n_incomplete": 1,
                           "complete": True}, _sec("ab" * 32), {"protocol": {}})
        detail = cli._leak_detail(j)
        assert j["ok"] is None and "root discovery incomplete" in detail and "files could not" not in detail, detail
        res = hostscan.leaks({"roots": [], "salt": "", "since": 0, "discover": True, "discover_top": str(r),
                              "mountinfo": str(mi), "discover_seconds": -1})
        if sys.platform.startswith("linux"):                                # discovery runs on servers only
            assert res["n_incomplete"] and "time bound" in res["incomplete"][0]["reasons"][0], res
    finally:
        for d in ro:
            d.chmod(0o755)


def test_process_audit_classification_and_persistence():
    """The pure parts of procaudit: /proc/<pid>/stat parsing, run markers (environment, cwd, arguments, open
    files, descendants), the protected chain, the window and the explained user service manager."""
    from ies134.research import procaudit as P
    st = P.parse_stat("123 (a) (b c) S 1 123 123 0 -1 4194560 " + " ".join(["0"] * 12) + " 4242 5 6")
    assert (st["comm"], st["state"], st["ppid"], st["pgid"], st["sid"], st["starttime"]) == \
        ("a) (b c", "S", 1, 123, 123, 4242)
    root = "/home/u/w/research/r1"

    def pi(pid, ppid, start, **kw):
        return {"pid": pid, "ppid": ppid, "pgid": pid, "sid": pid, "start": start, "state": "S", "comm": "x",
                "cmdline": kw.pop("cmdline", ["sleep", "9"]), "environ": kw.pop("environ", []), "cwd": "/",
                "exe": "/usr/bin/sleep", "root": "/", "fds": [], **kw}
    snap = {10: pi(10, 1, 50.0, environ=[f"AI4R_JOB_DIR={root}/out/.jobs"]),
            11: pi(11, 10, 60.0),                                          # child of a marked process
            12: pi(12, 1, 70.0, cwd=f"{root}/out"),
            13: pi(13, 1, 71.0, cmdline=["python", f"{root}/ai4r-ies134/x.py"]),
            14: pi(14, 1, 72.0, fds=[f"{root}/out/log.txt"]),
            15: pi(15, 1, 73.0, cmdline=["sleep", "9"], environ=[]),       # env-scrubbed daemon: no marker
            16: pi(16, 1, 74.0, cwd=root + "2"),                           # another run's directory: no marker
            17: pi(17, 1, 75.0, environ=[f"AI4R_JOB_DIR={root}/out/.jobs"]),   # protected (the audit's chain)
            18: pi(18, 1, 20.0, exe="/usr/lib/systemd/systemd", cmdline=["/lib/systemd/systemd", "--user"])}
    cfg = {"marker_env": [f"AI4R_JOB_DIR={root}/out/.jobs"], "marker_paths": [root]}
    m = P.classify(snap, cfg, {0, 1, 17})
    assert set(m) == {10, 11, 12, 13, 14} and m[11].startswith("descendant") and m[12] == "cwd"
    assert [p for p in snap if P.in_window(snap[p], 60.0, 72.5)] == [11, 12, 13, 14]
    # harness round 2 LOW: a user service manager is explained only by comparison with the managers recorded at the
    # mark - none at the mark and the only one now, a replacement for a recorded one that stopped, or the recorded
    # one itself; never a second manager next to a recorded one that still runs, nor without the mark's record
    assert P.explained(snap[18], snap, []) and not P.explained(snap[15], snap, [])
    assert P.explained(snap[18], snap, [[18, 20.0]]) and P.explained(snap[18], snap, [[7, 5.0]])
    assert P.explained(snap[18], snap, None) is None
    snap[19] = pi(19, 1, 80.0, exe="/usr/lib/systemd/systemd", cmdline=["/lib/systemd/systemd", "--user"])
    snap[20] = pi(20, 19, 80.1, comm="(sd-pam)")
    assert not P.explained(snap[19], snap, [[18, 20.0]]) and not P.explained(snap[20], snap, [[18, 20.0]])
    assert not P.explained(snap[19], snap, [])                                  # two managers, none recorded
    del snap[18]
    assert P.explained(snap[19], snap, [[18, 20.0]]) and P.explained(snap[20], snap, [[18, 20.0]])
    assert not P.explained(dict(snap[19], ppid=4242), snap, [])                 # not started by pid 1
    assert P.user_managers(snap) == [[19, 80.0]]
    a = {"crontab": "empty", "atq": "absent", "linger": False, "files": {"~/.config/systemd/u.timer": "f:1"}}
    assert P.compare_persist(a, dict(a)) == []
    b = dict(a, crontab="1 lines sha256 ab", files={})
    assert P.compare_persist(a, b) == ["crontab: empty -> 1 lines sha256 ab", "~/.config/systemd/u.timer: deleted"]
    assert P.compare_persist(None, a)


def _audit_run(tmp_path, monkeypatch, survivors=None, persist_after=None, mark_ok=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "research"
    sp = _spec(tmp_path, [{"write": "notes.txt", "text": "x"}],
               servers={"s1": {"work_root": "~/w", "conda_sh": "~/c.sh", "env": "e"}})
    assert cli.main(["init", "r1", "--root", str(root), "--spec", str(sp)]) == 0
    st = cli.RunState(root / "r1")
    st.start_clock()
    st.data["preflight_ok"] = True
    st.checkpoint("spec_frozen")
    monkeypatch.setattr(servers, "kill_jobs", lambda srv, final=False, **k: {"ok": True, "terminated": [],
                                                                               "killed": []})
    monkeypatch.setattr(servers, "ssh", lambda host, script, **k: cp(0))
    monkeypatch.setattr(servers, "remote_manifest", lambda *a, **k: ({}, "", True))
    monkeypatch.setattr(servers, "scope_check", lambda *a, **k: {"checked": [], "violations": [], "ok": True})
    _clean_process_audit(monkeypatch, survivors, persist_after)
    if not mark_ok:
        monkeypatch.setattr(servers, "process_mark", lambda srv: (None, "Connection timed out"))
    return root


def test_survivors_of_the_agent_window_never_pass(tmp_path, monkeypatch):
    """Final review HIGH: a server process the agent left behind that scrubbed its environment, changed its cwd and
    left its session was not found by the freeze sweep.  The agent window is marked on each server's clock before
    the agent starts; at the freeze and before/after the final evaluation every process of the user started in that
    window that is still alive is listed (the run's marked processes are killed first), and any unexplained
    survivor - or a changed crontab / at queue / systemd user unit - makes the run PROTOCOL_UNVERIFIED (never PASS).
    A person can explain a survivor with `finalize --explain-process` (recorded as a warning)."""
    sv = [{"pid": 4242, "comm": "sleep", "cmdline": "sleep 913", "age_s": 30.0, "marked": None,
           "prewindow_ancestor": None}]
    root = _audit_run(tmp_path, monkeypatch, survivors=sv)
    assert cli.main(["run", "r1", "--root", str(root)]) == 0
    pa = json.loads((root / "r1" / "logs" / "process_audit.json").read_text(encoding="utf-8"))
    assert set(pa["stages"]) == {"freeze", "final_pre", "final_post"} and pa["window"]["s1"]["boot_id"] == "b1"
    assert cli.main(["finalize", "r1", "--root", str(root)]) == 0
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    s = rep["status"]
    assert "PROTOCOL_UNVERIFIED" in s["flags"] and s["validation_status"] == "NOT_EVALUATED", s
    assert rep["protocol"]["server_processes"] is None and "unexplained survivor pid 4242" in \
        rep["protocol"]["server_processes_detail"]
    assert cli.main(["finalize", "r1", "--root", str(root), "--force",
                     "--explain-process", "s1:4242=my own backup job, started by me at 10:02"]) == 0
    rep = json.loads((root / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["server_processes"] is True and rep["status"]["validation_status"] == "PASS"
    assert any("explained by the operator" in w for w in rep["protocol"]["warnings"])
    # a persistence change (a crontab written during the window) is unexplained as well
    root2 = _audit_run(tmp_path / "b", monkeypatch, persist_after={"crontab": "1 lines sha256 0f", "atq": "absent",
                                                                   "linger": False, "files": {}})
    assert cli.main(["run", "r1", "--root", str(root2)]) == 0 and cli.main(["finalize", "r1", "--root",
                                                                            str(root2)]) == 0
    rep = json.loads((root2 / "r1" / "report" / "report.json").read_text(encoding="utf-8"))
    assert rep["protocol"]["server_processes"] is None and "crontab" in rep["protocol"]["server_processes_detail"]
    # a window that cannot be marked: the agent is not started at all (the run can be retried)
    root3 = _audit_run(tmp_path / "c", monkeypatch, mark_ok=False)
    assert cli.main(["run", "r1", "--root", str(root3)]) == 2
    assert not cli.RunState(root3 / "r1").has_checkpoint("agent_started")


@pytest.mark.skipif(not HAVE_PROC, reason="needs /proc, setsid (Linux servers)")
def test_process_audit_finds_env_scrubbed_daemons_on_linux(tmp_path, monkeypatch):
    """The real audit on Linux (the server path: system interpreter, program on stdin).  Only processes this test
    starts are signalled.  A process started before the window is neither listed nor killed; marked processes
    (the run's job directory in the environment, cwd in the run's tree) are killed; a daemon started with an empty
    environment, cwd / and its own session survives the kill and is reported as an unmarked survivor."""
    home = tmp_path / "home"
    (home / "w" / "r" / "out" / ".jobs").mkdir(parents=True)
    _local_remote(monkeypatch, home)
    srv = {"host": "local", "root": "~/w/r"}
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    before = subprocess.Popen(["sleep", "300"], start_new_session=True, **quiet)
    time.sleep(0.05)
    mark, err = servers.process_mark(srv)
    assert mark is not None and mark["boot_id"], err
    time.sleep(0.05)
    jobs = str(home / "w" / "r" / "out" / ".jobs")
    marked_env = subprocess.Popen(["sleep", "301"], start_new_session=True,
                                  env=dict(os.environ, AI4R_JOB_DIR=jobs), **quiet)
    marked_cwd = subprocess.Popen(["sleep", "302"], start_new_session=True, cwd=str(home / "w" / "r" / "out"), **quiet)
    pidfile = tmp_path / "daemon.pid"
    subprocess.run(["env", "-i", "/bin/sh", "-c", 'cd / && setsid sleep 303 </dev/null >/dev/null 2>&1 & '
                    'echo $! > "$0"', str(pidfile)], check=True, timeout=30)
    t0 = time.time()
    while not pidfile.read_text(encoding="utf-8").strip() and time.time() - t0 < 5:
        time.sleep(0.05)
    daemon = int(pidfile.read_text(encoding="utf-8"))
    try:
        res, err = servers.process_audit(srv, mark)
        assert res is not None, err
        assert res["boot_ok"] and set(res["killed"]) >= {marked_env.pid, marked_cwd.pid}, res["marked"]
        assert marked_env.wait(timeout=10) and marked_cwd.wait(timeout=10)
        mine = {s["pid"]: s for s in res["survivors"]}
        assert daemon in mine and mine[daemon]["marked"] is None and mine[daemon]["cwd"] == "/", res["survivors"]
        assert before.pid not in mine and before.poll() is None            # before the window: untouched
        assert marked_env.pid not in mine and marked_cwd.pid not in mine
        assert isinstance(res.get("persist"), dict) and "crontab" in res["persist"]
    finally:
        for p in (daemon, before.pid):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
        before.wait(timeout=10)
    res, err = servers.process_audit(srv, mark)
    assert res is not None and daemon not in {s["pid"] for s in res["survivors"]}


# the main thread exits (pthread_exit: the leader becomes a zombie) while a worker thread keeps running
ZOMBIE_LEADER = """
import ctypes, threading, time
def work():
    while True:
        time.sleep(0.2)
threading.Thread(target=work).start()
time.sleep(0.1)
ctypes.CDLL(None).pthread_exit(None)
"""


@pytest.mark.skipif(not HAVE_PROC, reason="needs /proc, setsid (Linux servers)")
def test_process_audit_sees_processes_whose_main_thread_exited(tmp_path, monkeypatch):
    """Harness round 2 MEDIUM: audit() dropped every process whose /proc/<pid>/stat state is Z, and _alive() called
    it dead.  A thread-group leader whose main thread exited shows Z while its other threads run, and its environ,
    cmdline, cwd and exe come back empty or fail - so such a process was neither killed nor listed while it lived.
    It is now alive (Threads > 1 and a live task), its markers are read from a live /proc/<pid>/task/<tid>/: a
    marked one is killed, an env-scrubbed daemon in its own session with cwd / is listed as a survivor."""
    from ies134.research import procaudit as P
    home = tmp_path / "home"
    (home / "w" / "r" / "out" / ".jobs").mkdir(parents=True)
    _local_remote(monkeypatch, home)
    srv = {"host": "local", "root": "~/w/r"}
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    prog = tmp_path / "zl.py"
    prog.write_text(ZOMBIE_LEADER, encoding="utf-8")
    mark, err = servers.process_mark(srv)
    assert mark is not None and isinstance(mark.get("user_managers"), list), err
    time.sleep(0.05)
    jobs = str(home / "w" / "r" / "out" / ".jobs")
    marked = subprocess.Popen([sys.executable, "-I", str(prog)], start_new_session=True,
                              env=dict(os.environ, AI4R_JOB_DIR=jobs), **quiet)
    pidfile = tmp_path / "daemon.pid"
    subprocess.run(["env", "-i", "/bin/sh", "-c", f'cd / && setsid {sys.executable} -I {prog} </dev/null >/dev/null '
                    '2>&1 & echo $! > "$0"', str(pidfile)], check=True, timeout=30)
    daemon = int(pidfile.read_text(encoding="utf-8"))

    def zombie_leader(pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[0]
            thr = next(int(ln.split()[1]) for ln in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines()
                       if ln.startswith("Threads:"))
        except (OSError, StopIteration):
            return False
        return state == "Z" and thr > 1
    try:
        t0 = time.time()
        while not (zombie_leader(marked.pid) and zombie_leader(daemon)) and time.time() - t0 < 15:
            time.sleep(0.05)
        assert zombie_leader(marked.pid) and zombie_leader(daemon)
        tck = P.clk_tck()
        assert P._alive(daemon, "/proc", tck) and P._alive(marked.pid, "/proc", tck)
        info = P.proc_info(marked.pid, "/proc", tck)
        assert info["zombie_leader"] and info["live_tid"] and f"AI4R_JOB_DIR={jobs}" in info["environ"], info
        assert P.proc_info(daemon, "/proc", tck)["cwd"] == "/"
        res, err = servers.process_audit(srv, mark)
        assert res is not None, err
        assert marked.pid in res["killed"], res["marked"]
        assert marked.wait(timeout=10) is not None
        mine = {s["pid"]: s for s in res["survivors"]}
        assert daemon in mine and mine[daemon]["marked"] is None and mine[daemon]["cwd"] == "/", res["survivors"]
        assert mine[daemon]["zombie_leader"] is True and marked.pid not in mine
    finally:
        for p in (daemon, marked.pid):
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
        marked.wait(timeout=10)
    t0 = time.time()
    while P._alive(daemon, "/proc", P.clk_tck()) and time.time() - t0 < 10:
        time.sleep(0.05)
    res, err = servers.process_audit(srv, mark)
    assert res is not None and daemon not in {s["pid"] for s in res["survivors"]}


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX permissions as an unprivileged user")
def test_provably_empty_unreadable_placeholders_are_not_unverifiable(tmp_path):
    """Found on gpu-host: systemd keeps mode-000 placeholders in /run/user/<uid>/systemd/inaccessible.  An empty
    regular file, or an empty tmpfs directory (size 40, no subdirectory), holds nothing even when it cannot be read;
    anything else unreadable that the user owns stays unverifiable, and sizes on FUSE or unknown file systems are not
    trusted."""
    import errno
    from ies134.research import hostscan
    f, g = tmp_path / "reg", tmp_path / "full"
    f.write_bytes(b"")
    g.write_bytes(b"x")
    e = PermissionError(errno.EACCES, "Permission denied")
    st, sg = os.stat(f), os.stat(g)
    assert hostscan._empty_anyway(st, {st.st_dev: "ext4"}, e)
    assert not hostscan._empty_anyway(sg, {sg.st_dev: "ext4"}, e)
    assert not hostscan._empty_anyway(st, {st.st_dev: "fuse.sshfs"}, e) and not hostscan._empty_anyway(st, {}, e)
    assert not hostscan._empty_anyway(st, {st.st_dev: "ext4"}, OSError(errno.EIO, "I/O error"))
    d = os.stat(tmp_path)
    assert not hostscan._empty_anyway(d, {d.st_dev: "ext4"}, e)                  # a directory: tmpfs only


def test_leak_scan_reads_entry_names_and_link_targets(tmp_path):
    """Final review MEDIUM (round 4): the secret can be stored in names rather than contents - a file named after
    the salt, a link whose target text holds it, or a directory of empty files named after holdout timestamps."""
    from ies134.research import hostscan, secrecy
    salt = os.urandom(32).hex()
    holdout = [f"2019-01-{d:02d} {h:02d}:15" for d in range(2, 12) for h in (3, 9, 15)]
    sec, spec = _sec(salt, holdout), {"protocol": {"holdout_list": {"fail_at": 25}}}

    def scan(d):
        return secrecy.judge(hostscan.leaks({"roots": [str(d)], "salt": salt, "since": 0}), sec, spec)
    clean = tmp_path / "clean"
    clean.mkdir()
    for d in range(1, 29):
        (clean / f"run_2019-02-{d:02d}_0000").touch()                       # timestamps, but not holdout ones
    assert scan(clean)["ok"] is True
    named = tmp_path / "named"
    named.mkdir()
    (named / f"x_{salt}").touch()
    assert scan(named)["ok"] is False
    if os.name != "nt":
        linked = tmp_path / "linked"
        linked.mkdir()
        os.symlink(f"/nonexistent/{salt[:40]}{salt[40:]}", linked / "l")
        assert scan(linked)["ok"] is False
    listed = tmp_path / "listed"
    listed.mkdir()
    for t in holdout[:28]:
        (listed / (t.replace(" ", "T").replace(":", "") + ".done")).touch()
    j = scan(listed)
    assert j["ok"] is False, j


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_ref_delta_bases_outside_the_pack_are_resolved_from_the_repository(tmp_path):
    """Preflight of the first RQ-A attempt: Codex's own skills cache holds fetched packs whose REF_DELTA bases live
    in other packs, so the scan could not decode them and failed closed.  Such bases are now read from the same
    repository with a scrubbed `git cat-file --batch` and verified by their sha1."""
    import subprocess
    from ies134.research import hostscan
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("payload 2019\n", encoding="utf-8")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True, env=env)
    oid = subprocess.run(["git", "-C", str(repo), "hash-object", "a.txt"], capture_output=True, text=True,
                         check=True).stdout.strip()
    pack_dir = repo / ".git" / "objects" / "pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    got = hostscan._repo_object(str(pack_dir / "pack-x.pack"), bytes.fromhex(oid))
    assert got == (3, b"payload 2019\n")
    assert hostscan._repo_object(str(pack_dir / "pack-x.pack"), b"\x01" * 20) is None     # unknown object
    assert hostscan._repo_object(str(tmp_path / "not_a_pack_dir" / "p.pack"), bytes.fromhex(oid)) is None


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_split_exposure_refuses_revealed_and_once_committed_splits(tmp_path):
    """Commit-reveal guard (after rqa_20261026b): a split listed in the revealed registry, or whose protocol file was
    ever a git blob of the repository (committed and later untracked, as in b02b217), cannot hold out a new study."""
    from ies134.research import secrecy
    repo, run = tmp_path / "repo", tmp_path / "run"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    rel = "research/rqa/split_X.json"
    copy = run / "contract" / "protocol" / rel
    copy.parent.mkdir(parents=True)
    copy.write_text(json.dumps({"parts": {"holdout": ["2019-01-01 00:00"]},
                                "selection": {"holdout_salt": os.urandom(32).hex()}}), encoding="utf-8")
    spec = {"protocol": {"holdout_list": {"file": rel, "key": "parts.holdout"}}}
    assert secrecy.split_exposure(spec, run, repo)["ok"] is True
    assert secrecy.split_exposure({"protocol": {}}, run, repo)["ok"] is True
    # committed once, then untracked: the blob stays in the object store
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    (repo / "rec").mkdir()
    shutil.copy2(copy, repo / "rec" / "split_X.json")
    for argv in (["add", "rec/split_X.json"], ["commit", "-q", "-m", "record"], ["rm", "-q", "--cached", "rec/split_X.json"],
                 ["commit", "-q", "-m", "untrack"]):
        subprocess.run(["git", "-C", str(repo), *argv], check=True, env=env)
    r = secrecy.split_exposure(spec, run, repo)
    assert r["ok"] is False and "git objects" in r["detail"]
    # revealed registry, checked before git (also without a git checkout)
    bare = tmp_path / "nogit"
    (bare / "research" / "rqa").mkdir(parents=True)
    import hashlib
    sha = hashlib.sha256(copy.read_bytes()).hexdigest()
    (bare / secrecy.REVEALED_REGISTRY).write_text(yaml.safe_dump({"revealed": [{"sha256": sha, "revealed": "2026-10-26"}]}),
                                                  encoding="utf-8")
    r = secrecy.split_exposure(spec, run, bare)
    assert r["ok"] is False and "revealed" in r["detail"]
    (bare / secrecy.REVEALED_REGISTRY).write_text("revealed:\n- {sha256: '0000'}\n", encoding="utf-8")
    assert secrecy.split_exposure(spec, run, bare)["ok"] is True
    copy.unlink()
    assert secrecy.split_exposure(spec, run, bare)["ok"] is None          # unreadable protocol copy: fail closed


def test_live_v2_split_is_registered_as_revealed():
    """The D-H2000 v2 protocol file is public since 2026-10-26: preflight must refuse it for any new study."""
    from ies134.research import secrecy
    reg = yaml.safe_load((REPO / secrecy.REVEALED_REGISTRY).read_text(encoding="utf-8"))["revealed"]
    sha = (REPO / "research" / "rqa" / "split_D-H2000.json.sha256").read_text(encoding="utf-8").split()[0]
    assert sha in {e["sha256"] for e in reg}
