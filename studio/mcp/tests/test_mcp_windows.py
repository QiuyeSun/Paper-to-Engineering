"""Windows fixes of the MCP server (2026-12-03 Windows 11 test of p2e-mcp 0.4.0): run_ies134_powerflow hung because
scipy's BLAS DLL was first loaded in a tool worker thread while the stdio reader blocked on stdin; run_class_baseline
hung because the package child inherited that stdin pipe, and then failed because the child wrote out.json in the
ANSI code page.  The Windows branches are exercised with execution.WINDOWS patched; no data root needed."""
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from studio.mcp import execution as X
from studio.mcp import server as S


def _tmp():
    t = Path(tempfile.mkdtemp(prefix="ai4r_wintest_"))
    for d in ("work", "home", "home/tmp"):
        (t / d).mkdir(parents=True, exist_ok=True)
    return t


def test_child_env_windows_variables():
    t = _tmp()
    posix = X.child_env(t)
    with mock.patch.object(X, "WINDOWS", True):
        win = X.child_env(t)
    assert {k: v for k, v in win.items() if k in posix} == posix          # POSIX variables unchanged
    assert win["PYTHONUTF8"] == "1" and win["PYTHONIOENCODING"] == "utf-8"
    assert win["USERPROFILE"] == str(t / "home") and win["TEMP"] == win["TMP"] == str(t / "home" / "tmp")
    assert win["SYSTEMROOT"]
    if not X.WINDOWS:
        assert "PYTHONUTF8" not in posix


def test_run_sandboxed_closes_stdin_and_decodes_utf8():
    t = _tmp()
    code = ("import sys; data = sys.stdin.read(); "
            "sys.stdout.buffer.write(('stdin=%d 潮流' % len(data)).encode('utf-8'))")
    with mock.patch.object(subprocess, "run", wraps=subprocess.run) as run:
        r = X.run_sandboxed([sys.executable, "-c", code], t, 30)
    kw = run.call_args.kwargs
    assert kw["stdin"] is subprocess.DEVNULL and kw["encoding"] == "utf-8"
    assert r["returncode"] == 0 and "stdin=0 潮流" in r["stdout_tail"]


def test_baseline_driver_writes_utf8():
    src = (Path(X.__file__).parent / "exec_drivers" / "baseline_driver.py").read_text(encoding="utf-8")
    assert 'allow_nan=False), encoding="utf-8")' in src


def test_stdio_preloads_native_modules_before_the_loop():
    S._preload_native_modules(force=True)
    for m in ("numpy", "scipy.sparse.linalg"):
        assert m in sys.modules
    src = Path(S.__file__).read_text(encoding="utf-8")
    main = src[src.index("def main("):]
    assert main.index("_preload_native_modules()") < main.index("mcp.run(")
