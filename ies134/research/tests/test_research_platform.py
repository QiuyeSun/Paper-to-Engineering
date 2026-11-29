"""Supported hosts of the research harness (product decision, 2026-10-26): Linux and macOS only.

On native Windows `python -m ies134 research ...` and `python -m ies134.research ...` refuse with one line (use WSL2
or a Linux/macOS host) and exit code 2: the leak scan's "changed since the secret existed" filter needs POSIX ctime
(on Windows st_ctime is the creation time), and the harness needs bash, ssh, flock and the POSIX agent sandboxes.
The other harness test modules skip on Windows; this one runs everywhere (on Windows against the real platform).
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import ies134.cli as top  # noqa: E402
from ies134.research import cli  # noqa: E402

ON_WINDOWS = sys.platform == "win32"


def _assert_refusal(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    assert len(lines) == 1, text
    assert "WSL2" in lines[0] and "Linux/macOS" in lines[0] and "Windows" in lines[0], lines[0]
    assert "Traceback" not in text


def test_platform_rule():
    assert cli.platform_refusal("win32") == cli.UNSUPPORTED_PLATFORM
    for ok in ("linux", "darwin"):
        assert cli.platform_refusal(ok) is None, ok
    assert (cli.platform_refusal() is not None) == ON_WINDOWS


def test_both_entry_points_refuse_on_native_windows(monkeypatch, capsys, tmp_path):
    """Runs on every platform: elsewhere the host is made to look like native Windows."""
    if not ON_WINDOWS:
        monkeypatch.setattr(cli, "_host_platform", lambda: "win32")
    for argv in (["init", "r1", "--root", str(tmp_path)], ["status", "r1", "--root", str(tmp_path)], ["--help"], []):
        assert cli.main(argv) == 2, argv
        out = capsys.readouterr()
        assert out.out == "", argv
        _assert_refusal(out.err)
        assert top.main(["research", *argv]) == 2, argv
        out = capsys.readouterr()
        _assert_refusal(out.err)
    assert list(tmp_path.iterdir()) == []                       # nothing was created


def test_cli_subprocess_refuses_only_on_windows():
    for cmd in ([sys.executable, "-m", "ies134", "research", "--help"],
                [sys.executable, "-m", "ies134.research", "--help"]):
        p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=120)
        if ON_WINDOWS:
            assert p.returncode == 2, p.stdout + p.stderr
            _assert_refusal(p.stderr)
        else:
            assert p.returncode == 0 and "WSL2" not in p.stderr and "preflight" in p.stdout, p.stdout + p.stderr
