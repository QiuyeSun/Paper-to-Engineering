"""Windows deployment fixes (2026-12-03 Windows 11 test of the public repository): UTF-8 mode, npm .cmd shims,
Git Bash lookup, Windows key-file paths, helper interpreter of local solve jobs, and the deploy page's Windows steps.
Platform-independent: the Windows branches are exercised with compat.WINDOWS patched."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from studio import compat  # noqa: E402

APP_JS = REPO / "studio" / "web" / "static" / "v2" / "app.js"

NPM_SHIM = r"""@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@openai\codex\bin\codex.js" %*
"""
NATIVE_SHIM = "@ECHO off\r\nSETLOCAL\r\nCALL :find_dp0\r\n\"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe\"   %*\r\n"


class Utf8ModeTest(unittest.TestCase):
    def test_noop_on_posix_or_when_already_utf8(self):
        with mock.patch.object(compat, "WINDOWS", False), mock.patch.object(compat.subprocess, "Popen") as po:
            compat.ensure_utf8_mode()
        po.assert_not_called()
        fake = types.SimpleNamespace(flags=types.SimpleNamespace(utf8_mode=1), executable="py", orig_argv=["py"], argv=[])
        with mock.patch.object(compat, "WINDOWS", True), mock.patch.object(compat, "sys", fake), \
                mock.patch.object(compat.subprocess, "Popen") as po:
            compat.ensure_utf8_mode()
        po.assert_not_called()

    def test_windows_reruns_with_x_utf8_and_exits_with_child_code(self):
        def _exit(rc):
            raise SystemExit(rc)
        fake = types.SimpleNamespace(flags=types.SimpleNamespace(utf8_mode=0), executable=r"C:\py\python.exe",
                                     orig_argv=["python", "-m", "studio.web.server", "--port", "8780"], argv=[], exit=_exit)
        child = mock.Mock()
        child.wait.return_value = 3
        with mock.patch.object(compat, "WINDOWS", True), mock.patch.object(compat, "sys", fake), \
                mock.patch.object(compat.subprocess, "Popen", return_value=child) as po, \
                mock.patch.dict(compat.os.environ, {}, clear=False):
            with self.assertRaises(SystemExit) as cm:
                compat.ensure_utf8_mode()
            self.assertEqual(compat.os.environ.get("PYTHONUTF8"), "1")  # inherited by every job the server starts
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(po.call_args[0][0], [r"C:\py\python.exe", "-X", "utf8", "-m", "studio.web.server", "--port", "8780"])

    def test_server_main_enters_utf8_mode_and_prints_the_v2_url(self):
        src = (REPO / "studio" / "web" / "server.py").read_text(encoding="utf-8")
        main = src[src.index("def main():"):]
        self.assertLess(main.index("ensure_utf8_mode()"), main.index("make_server("))
        self.assertIn("/v2/   root=", main)


class CliArgvTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="p2e_shim_"))

    def _shim(self, name, text, target):
        (self.d / name).write_text(text, encoding="utf-8")
        t = self.d / target
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("x", encoding="utf-8")
        return self.d / name

    def test_posix_and_plain_executables_unchanged(self):
        self.assertEqual(compat.cli_argv("/usr/local/bin/codex"), ["/usr/local/bin/codex"])
        with mock.patch.object(compat, "WINDOWS", True):
            self.assertEqual(compat.cli_argv(r"C:\tools\codex.exe"), [r"C:\tools\codex.exe"])

    def test_npm_node_shim_becomes_node_and_script(self):
        shim = self._shim("codex.cmd", NPM_SHIM, "node_modules/@openai/codex/bin/codex.js")
        with mock.patch.object(compat, "WINDOWS", True), mock.patch.object(compat.shutil, "which", return_value="NODE"):
            argv = compat.cli_argv(shim)
        self.assertEqual(argv[0], "NODE")  # not the %dp0%\node.exe probe of the shim (absent here)
        self.assertTrue(argv[1].replace("\\", "/").endswith("node_modules/@openai/codex/bin/codex.js"), argv)
        (self.d / "node.exe").write_text("x", encoding="utf-8")  # node next to the shim wins
        with mock.patch.object(compat, "WINDOWS", True):
            self.assertEqual(compat.cli_argv(shim)[0], str(self.d / "node.exe"))

    def test_native_exe_shim_and_missing_target(self):
        shim = self._shim("claude.cmd", NATIVE_SHIM, "node_modules/@anthropic-ai/claude-code/bin/claude.exe")
        with mock.patch.object(compat, "WINDOWS", True):
            argv = compat.cli_argv(shim)
        self.assertEqual(len(argv), 1)
        self.assertTrue(argv[0].replace("\\", "/").endswith("claude-code/bin/claude.exe"), argv)
        (self.d / "node_modules/@anthropic-ai/claude-code/bin/claude.exe").unlink()
        with mock.patch.object(compat, "WINDOWS", True):
            self.assertEqual(compat.cli_argv(shim), [str(shim)])  # cannot resolve: keep the shim

    def test_orchestrator_starts_agents_through_cli_argv(self):
        src = (REPO / "studio" / "batch" / "orchestrator.py").read_text(encoding="utf-8")
        self.assertIn("[*compat.cli_argv(CODEX), \"exec\"", src)
        self.assertIn("[*compat.cli_argv(CLAUDE), \"-p\"", src)

    def test_bash_found_next_to_git(self):
        git = self.d / "Git" / "cmd" / "git.exe"
        bash = self.d / "Git" / "bin" / "bash.exe"
        for f in (git, bash):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("x", encoding="utf-8")
        which = {"git": str(git)}.get
        with mock.patch.object(compat, "WINDOWS", True), mock.patch.object(compat.shutil, "which", side_effect=which), \
                mock.patch.dict(compat.os.environ, {"ProgramFiles": str(self.d / "none"), "LocalAppData": str(self.d / "none")}):
            self.assertEqual(Path(compat.bash()), bash.resolve())


class WindowsPathsTest(unittest.TestCase):
    def test_secret_values_treats_windows_paths_as_key_files(self):
        from studio.web.tools import export_snapshot as ex
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.json"
            cfg.write_text(json.dumps({"platform_keys": {"kimi": r"C:\Users\someone\keys\kimi.key",
                                                         "unc": r"\\server\share\deepseek.key"}}), encoding="utf-8")
            got = ex.secret_values(cfg, environ={})
        self.assertEqual(got, set())  # missing key files contribute nothing; the paths are not credentials

    def test_local_solve_helpers_use_the_server_interpreter(self):
        from studio.solve import runner
        self.assertEqual(runner.helper_python({"mode": "ssh"}), "python3")
        self.assertIn(Path(sys.executable).name, runner.helper_python({"mode": "local"}))
        self.assertNotIn("\\", runner.helper_python({"mode": "local"}))

    def test_runtime_relative_paths_use_forward_slashes(self):
        for f in ("studio/web/server.py", "studio/web/uploads.py", "studio/batch/orchestrator.py"):
            src = (REPO / f).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"str\([\w.\[\]\"/ ]+?\.relative_to\([^()]*\)\)", src), f)


class DeployPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = APP_JS.read_text(encoding="utf-8")
        cls.steps = js[js.index("const DEPLOY_STEPS = ["):js.index("const DEPLOY_FAQ = [")]
        cls.page = js[js.index("async function pageDeploy("):js.index("async function pageAlgorithms(")]
        cls.faq = js[js.index("const DEPLOY_FAQ = ["):js.index("async function pageDeploy(")]

    def test_windows_steps(self):
        s = self.steps
        self.assertIn("winget install Git.Git Python.Python.3.11 OpenJS.NodeJS.LTS", s)
        win1 = s[s.index('["获取代码"'):s.index('["准备 Python 环境"')]
        self.assertLess(win1.index("winget install Git.Git"), win1.rindex("git clone"))  # Git before the clone
        self.assertIn("py -m venv .venv", s)
        self.assertIn("Set-ExecutionPolicy -Scope Process RemoteSigned -Force", s)  # Activate.ps1 / npm.ps1 under Restricted
        self.assertLess(s.index("Set-ExecutionPolicy"), s.index(".venv\\\\Scripts\\\\Activate.ps1"))
        self.assertEqual(s.count("sympy pyyaml"), 2)  # both pip lines carry pyyaml (the test suite and pipeline need it)
        self.assertIn("Invoke-WebRequest https://github.com/QiuyeSun/Paper-to-Engineering-MCP/releases/latest/download/p2e-mcp.zip", s)
        self.assertIn("data\\\\solver\\\\library p2e_data\\\\solver\\\\", s)
        self.assertIn("data/solver/library p2e_data/solver/", s)

    def test_windows_tab_tested(self):
        self.assertNotIn("待测试", self.page)
        self.assertNotIn("待测试", self.faq)

    def test_example_config_runs_everything_locally(self):
        cfg = json.loads((REPO / "studio" / "web" / "config.example.json").read_text(encoding="utf-8"))
        # compute / mineru are set to local / api by the public-release filter; solve has to be local in the source
        self.assertEqual(cfg["solve"]["mode"], "local")
        self.assertEqual(cfg["solve"]["codex"], "codex")
        self.assertNotIn("ef", cfg["solve"]["host_python"])


if __name__ == "__main__":
    unittest.main()
