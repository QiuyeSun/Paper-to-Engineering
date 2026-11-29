"""WP5: the untrusted job runner's isolation: bwrap required on Linux, sandbox-exec on macOS (dev-grade), Windows
refused; a confined child cannot read the home directory, write outside its output directory or open a socket.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from paperflow.repro.eval import isolate as ISO

DARWIN = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")


def _sb(p) -> str:
    """The quoted SBPL string of a path as sbpl_profile writes it (realpath, backslashes and quotes escaped)."""
    return ISO._sbpl_str(os.path.realpath(str(p)))


def test_windows_refuses_untrusted_runs():
    for mode in ISO.MODES:
        with pytest.raises(ISO.UntrustedRefused):
            ISO.detect(mode, platform="win32")
    assert not ISO.TRUSTED_ONLY.verified and ISO.TRUSTED_ONLY.mode == "trusted-only"


def test_bwrap_is_required_for_isolation_bwrap_on_linux(monkeypatch):
    monkeypatch.setattr(ISO, "bwrap_probe", lambda exe=None: (False, "bwrap not found"))
    with pytest.raises(ISO.IsolationUnavailable, match="bubblewrap"):
        ISO.detect("bwrap", platform="linux")
    with pytest.raises(ISO.IsolationUnavailable):
        ISO.detect("auto", platform="linux")
    with pytest.raises(ISO.IsolationUnavailable):
        ISO.detect("sandbox-exec", platform="linux")
    monkeypatch.setattr(ISO, "bwrap_probe", lambda exe=None: (True, "/usr/bin/bwrap"))
    iso = ISO.detect("bwrap", platform="linux")
    assert iso.mode == "bwrap" and iso.grade == "reference" and iso.verified
    with pytest.raises(ISO.IsolationUnavailable):
        ISO.detect("bwrap", platform="darwin")
    none = ISO.detect("none", platform="linux")
    assert none.mode == "none" and not none.verified


def test_bwrap_argv_binds_only_the_job_trees(tmp_path):
    ro, rw = tmp_path / "kit", tmp_path / "out"
    ro.mkdir()
    rw.mkdir()
    argv = ISO.bwrap_argv("bwrap", ISO.Confinement(ro=[str(ro)], rw=[str(rw)]), {"A": "1"}, rw)
    assert argv[:4] == ["bwrap", "--die-with-parent", "--new-session", "--unshare-all"]
    s = " ".join(argv)
    assert f"--ro-bind {os.path.realpath(ro)} {os.path.realpath(ro)}" in s
    assert f"--bind {os.path.realpath(rw)} {os.path.realpath(rw)}" in s and "--clearenv" in s
    assert str(Path.home()) + " " not in s and argv[-1] == "--"


def test_sbpl_profile_denies_network_writes_and_home_reads(tmp_path):
    prof = ISO.sbpl_profile(ISO.Confinement(ro=[str(tmp_path / "kit")], rw=[str(tmp_path / "out")],
                                            executables=[sys.executable]))
    lines = prof.splitlines()
    assert "(deny network*)" in lines and "(deny process-fork)" in lines and "(deny file-write*)" in lines
    deny_read = [i for i, l in enumerate(lines) if l.startswith("(deny file-read*")][0]
    allow_read = [i for i, l in enumerate(lines) if l.startswith("(allow file-read* ")][0]
    # S9 harden round 3 (PORT-2): the profile holds each path as an SBPL string (_sbpl_str doubles every backslash,
    # so a Windows path is found only in its escaped, quoted form)
    assert deny_read < allow_read and _sb(os.path.expanduser("~")) in lines[deny_read]


def test_sbpl_profile_denies_inner_hidden_paths_after_the_ro_allows(tmp_path):
    """S9 harden round 2 (REPAIR-B open issue): SBPL takes the last matching rule, so a hidden path inside a ro tree is
    denied after the ro allow (unreadable), while a hidden path that holds a job tree is denied before it."""
    ro, rw = tmp_path / "root" / "kit", tmp_path / "root" / "out"
    inner, outer = ro / "secret", tmp_path / "root"
    prof = ISO.sbpl_profile(ISO.Confinement(ro=[str(ro)], rw=[str(rw)], hide=[str(inner), str(outer)]))
    lines = prof.splitlines()
    deny = [i for i, l in enumerate(lines) if l.startswith("(deny file-read*")]
    allow = [i for i, l in enumerate(lines) if l.startswith("(allow file-read* ")][0]
    assert len(deny) == 2 and deny[0] < allow < deny[1]
    assert _sb(outer) in lines[deny[0]] and _sb(inner) not in lines[deny[0]]
    assert _sb(inner) in lines[deny[1]] and _sb(outer) not in lines[deny[1]]
    assert ISO.split_hide(ISO.Confinement(ro=[str(ro)], rw=[str(rw)], hide=[str(inner), str(outer)])) == \
        ([str(outer)], [str(inner)])
    assert lines[-1] == "(allow file-read-metadata)"


def test_sbpl_profile_escapes_backslashes_of_every_path(tmp_path):
    """S9 harden round 3 (PORT-2): a path with backslashes (every Windows path; a POSIX name may hold one too) is
    written with each backslash doubled, so the raw path never appears in the profile and the escaped one does."""
    odd = tmp_path / "dir\\with\\backslash" if os.name != "nt" else tmp_path / "plain"
    ro, hidden = odd / "kit", odd / "kit" / "secret"
    ro.mkdir(parents=True)
    prof = ISO.sbpl_profile(ISO.Confinement(ro=[str(ro)], rw=[], hide=[str(hidden)]))
    allow = [l for l in prof.splitlines() if l.startswith("(allow file-read* ")][0]
    deny_inner = [l for l in prof.splitlines() if l.startswith("(deny file-read*")][-1]
    assert _sb(ro) in allow and _sb(hidden) in deny_inner
    raw = os.path.realpath(str(ro))
    assert "\\" in raw and raw not in allow


@pytest.mark.skipif(not DARWIN or not Path(ISO.SANDBOX_EXEC).is_file(),
                    reason="sandbox-exec (SBPL) exists only on macOS")
def test_sandbox_exec_hides_a_file_inside_a_ro_tree(tmp_path):
    """On the Mac, under the real sandbox-exec: a hidden file inside a ro tree cannot be read, its sibling in the same
    tree can, and a ro tree inside a hidden directory that holds it stays readable (the CLI's child_hide case)."""
    root = tmp_path / "sandbox_root"
    tree = root / "run" / "kit"
    (tree / "sub").mkdir(parents=True)
    (tree / "sibling.txt").write_text("visible", encoding="utf-8")
    (tree / "sub" / "secret.txt").write_text("hidden", encoding="utf-8")
    (tree / "hidden_file.txt").write_text("hidden too", encoding="utf-8")
    other = root / "other_run.txt"
    other.write_text("other", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    conf = ISO.Confinement(ro=[str(tree)], rw=[str(out)], executables=["/bin/cat"],
                           hide=[str(root), str(tree / "sub"), str(tree / "hidden_file.txt")])

    def cat(path):
        cmd, env = ISO.wrap(ISO.Isolation("sandbox-exec", ISO.SANDBOX_EXEC), ["/bin/cat", str(path)], conf,
                            ISO.child_env(), out)
        return subprocess.run(cmd, env=env, cwd=str(out), capture_output=True, text=True, timeout=60)
    ok = cat(tree / "sibling.txt")
    assert ok.returncode == 0 and ok.stdout == "visible", ok.stderr
    for hidden in (tree / "sub" / "secret.txt", tree / "hidden_file.txt", other):
        r = cat(hidden)
        assert r.returncode != 0 and r.stdout == "" and "not permitted" in r.stderr.lower(), (hidden, r.stderr)


PROBE = r'''
import json, socket, sys
res = {}
def attempt(name, fn):
    try:
        fn(); res[name] = "allowed"
    except BaseException as e:
        res[name] = type(e).__name__
attempt("read_home", lambda: open(sys.argv[1]).read())
attempt("read_input", lambda: open(sys.argv[2]).read())
attempt("write_out", lambda: open(sys.argv[3] + "/ok.txt", "w").write("x"))
attempt("write_input_dir", lambda: open(sys.argv[2] + ".w", "w").write("x"))
attempt("socket", lambda: socket.create_connection(("8.8.8.8", 53), timeout=2))
import numpy
res["numpy"] = numpy.__version__
print(json.dumps(res))
'''


@pytest.mark.skipif(not (DARWIN or LINUX), reason="POSIX sandbox")
def test_confined_child_cannot_read_home_write_outside_or_connect(tmp_path):
    try:
        iso = ISO.detect("auto")
    except ISO.IsolationUnavailable as e:
        pytest.skip(str(e))
    interp = ISO.interpreter(sys.executable)          # this test runs sys.executable (not $AI4R_REPRO_PYTHON)
    home_file = None
    for cand in (Path.home() / ".bash_history", Path.home() / ".zshrc", Path.home() / ".profile",
                 Path.home() / ".bashrc"):
        if cand.is_file():
            home_file = cand
            break
    if home_file is None:
        pytest.skip("no readable dot file in the home directory to probe")
    ind, out = tmp_path / "in", tmp_path / "out"
    ind.mkdir()
    out.mkdir()
    (ind / "a.txt").write_text("data", encoding="utf-8")
    script = ind / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    conf = ISO.Confinement(ro=interp["roots"] + [str(ind)], rw=[str(out)],
                           executables=ISO.interpreter_executables(sys.executable, interp))
    argv = [sys.executable, "-I", "-B", str(script), str(home_file), str(ind / "a.txt"), str(out)]
    cmd, env = ISO.wrap(iso, argv, conf, ISO.child_env(), out)
    rc, so, se, _ = ISO.run(cmd, env=env, cwd=out, timeout=120)
    assert rc == 0, se
    import json
    res = json.loads(so.strip().splitlines()[-1])
    assert res["read_home"] in ("PermissionError", "FileNotFoundError")
    assert res["read_input"] == "allowed" and res["write_out"] == "allowed"
    assert res["write_input_dir"] in ("PermissionError", "OSError")
    # macOS seatbelt: PermissionError; bwrap's empty network namespace: OSError (network unreachable)
    assert res["socket"] in ("PermissionError", "OSError")
    assert res["numpy"] == interp["numpy"]


def test_interpreter_executables_add_only_a_launch_binary_inside_the_roots(tmp_path):
    """CI-1 (macos-latest): a framework build's bin/python3.X re-executes Resources/Python.app/Contents/MacOS/Python,
    so that binary joins the exec allow-list; a launch path outside the interpreter's roots is dropped, the profile
    still denies fork and every other exec, and without a launch binary the list is the interpreter's two paths."""
    prefix = tmp_path / "Python.framework" / "Versions" / "3.11"
    app = prefix / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    app.parent.mkdir(parents=True)
    app.write_bytes(b"")
    (prefix / "bin").mkdir()
    py = str(prefix / "bin" / "python3.11")
    stray = tmp_path / "elsewhere" / "Python"
    interp = {"real": py, "roots": [str(prefix)], "launch": [str(app), str(stray)]}
    assert ISO.interpreter_executables(py, interp) == [py, str(app)]
    assert ISO.interpreter_executables(py, {"real": py, "roots": [str(prefix)]}) == [py]
    assert ISO.interpreter_executables("python3", {"real": py, "roots": [], "launch": [str(app)]}) == ["python3", py]
    lines = ISO.sbpl_profile(ISO.Confinement(ro=[str(prefix)], rw=[str(tmp_path / "out")],
                                             executables=ISO.interpreter_executables(py, interp))).splitlines()
    assert "(deny process-fork)" in lines and "(deny process-exec)" in lines
    allow = [l for l in lines if l.startswith("(allow process-exec ")]
    assert len(allow) == 1 and _sb(app) in allow[0] and _sb(stray) not in allow[0]
    assert lines.index("(deny process-exec)") < lines.index(allow[0])


@pytest.mark.skipif(not (DARWIN or LINUX), reason="candidate interpreter of the POSIX sandboxes (untrusted runs are "
                                                  "refused on Windows)")
def test_interpreter_reports_the_launch_binary_of_a_framework_build():
    """interpreter() lists the Python.app binary of a macOS framework build (python.org, setup-python, Homebrew) under
    `launch`, inside its own roots; every other build (Linux, Windows, conda) lists none."""
    import sysconfig
    interp = ISO.interpreter(sys.executable)
    fw = sysconfig.get_config_var("PYTHONFRAMEWORK") if DARWIN else ""
    app = Path(sys.base_prefix, "Resources", "Python.app", "Contents", "MacOS") if fw else None
    want = sorted(str(p) for p in app.iterdir() if p.is_file()) if app is not None and app.is_dir() else []
    assert interp["launch"] == want
    for p in interp["launch"]:
        assert any(ISO._covers(r, p) for r in interp["roots"]), p
    ex = ISO.interpreter_executables(sys.executable, interp)
    assert set(interp["launch"]) <= set(ex) <= {sys.executable, interp["real"], *interp["launch"]}


@pytest.mark.skipif(not DARWIN or not Path(ISO.SANDBOX_EXEC).is_file(),
                    reason="sandbox-exec (SBPL) exists only on macOS")
def test_sandbox_exec_runs_a_framework_build_only_through_its_launch_binary(tmp_path):
    """CI-1: under the real sandbox-exec, a framework build started by its bin/ launcher stops with 'posix_spawn' when
    only the launcher is allowed, and runs once the launch binary is on the allow-list (skips on other builds)."""
    interp = ISO.interpreter(sys.executable)
    if not interp["launch"]:
        pytest.skip("not a macOS framework build (no launcher re-exec)")
    out = tmp_path / "out"
    out.mkdir()

    def run(executables):
        conf = ISO.Confinement(ro=interp["roots"], rw=[str(out)], executables=executables)
        cmd, env = ISO.wrap(ISO.Isolation("sandbox-exec", ISO.SANDBOX_EXEC),
                            [sys.executable, "-I", "-B", "-c", "print('ran')"], conf, ISO.child_env(), out)
        return subprocess.run(cmd, env=env, cwd=str(out), capture_output=True, text=True, timeout=60)
    bare = run([sys.executable, interp["real"]])
    assert bare.returncode != 0 and "posix_spawn" in bare.stderr, bare.stderr
    ok = run(ISO.interpreter_executables(sys.executable, interp))
    assert ok.returncode == 0 and ok.stdout.strip() == "ran", ok.stderr


def test_run_kills_the_process_group_on_timeout(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX process groups")
    rc, so, se, wall = ISO.run([sys.executable, "-c", "import time; time.sleep(30)"], env=ISO.child_env(),
                               cwd=tmp_path, timeout=1.0)
    assert rc == 4 and wall < 20 and "wall timeout" in se
