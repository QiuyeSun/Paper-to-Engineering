"""The MCP service bundle in the public snapshot (stdlib unittest).

    python -m unittest studio.web.tests.test_snapshot_mcp_bundle -v      (from the worktree root)

Runs tools/export_snapshot.py against the tiny fake studio API of test_snapshot_packages with a fake bundle in the
package store (_mcp/p2e-mcp.zip + p2e-mcp.json) and checks: the zip becomes the route /files/_mcp/p2e-mcp.zip
(manifest entry with the download name) and /api/mcp/bundle carries its record; without a bundle, with
--no-mcp-bundle, too large, a stale record, a wrong root folder or IES134 data without the credit, /api/mcp/bundle is
null and the zip is absent; a privacy hit inside the bundle fails the export; deploy/modelscope_studio/app.py serves
the zip as an attachment and the record as JSON.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import shutil
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from studio.web.tests import test_snapshot_packages as T

ex, ms_app = T.ex, T.ms_app
# the bundle studio/web/tools/build_mcp_bundle.py writes (default output directory)
REAL_BUNDLE = Path(__file__).resolve().parents[4] / "batch_runs" / "packages" / "_mcp" / "p2e-mcp.zip"

CREDIT = ("IES134 data: 孙秋野等, 综合能源仿真系统及其多场景数据集构建策略和案例, 电力系统自动化, 2026, "
          "DOI 10.7500/AEPS20250627005.\n").encode("utf-8")
FILES = {
    "p2e_mcp/server.py": b"def main():\n    return 0\n",
    "p2e_mcp/__main__.py": b"from .server import main\n",
    "pyproject.toml": b'[project]\nname = "p2e-mcp"\nversion = "0.2.0"\n',
    "data/solver/library/methods.jsonl": b'{"key": "AAAABBBB"}\n',
    "data/kit/ies134/case_ies134_abc1.json": b'{"electric": {}}\n',
    "data/kit/ies134/conditions/base/case.json": b"{}\n",
    "data/kit_baselines_20261121/baselines/x/validation_run.log": b"ok\n",
    "data/kit_baselines_20261121/baselines/x/runs/base.json": b"{}\n",
    "method_packages/8HQM34H2/method.json": b'{"key": "8HQM34H2"}\n',
}


def bundle_bytes(files=None, notice=CREDIT, root="p2e-mcp"):
    files = {"README.md": "# Paper-to-Engineering MCP 服务包\n".encode("utf-8"), "LICENSE": b"Apache License 2.0\n", "NOTICE": notice,
             **(FILES if files is None else files)}
    man = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in sorted(files.items()))
    files["MANIFEST.sha256"] = man.encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in sorted(files.items()):
            z.writestr(root + "/" + k, v)
    return buf.getvalue()


class SnapshotMcpBundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ai4r_snap_mcp_"))
        self.store = self.tmp / "packages"
        self.out = self.tmp / "out" / "snap" / "x"
        self.srv = None

    def tearDown(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, extra_routes=None):
        routes = T.fake_api({})
        routes.update(extra_routes or {})
        self.srv = T.FakeStudio(routes)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def export(self, base, *extra):
        with contextlib.redirect_stdout(io.StringIO()):
            return ex.main(["--base", base, "--out", str(self.out), "--package-store", str(self.store), "--workers", "2", *extra])

    def put_bundle(self, data, **meta):
        d = self.store / "_mcp"
        d.mkdir(parents=True, exist_ok=True)
        (d / "p2e-mcp.zip").write_bytes(data)
        m = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "built": "2026-11-27T00:00:00",
             "version": "0.2.0", "tools": 12, "python": ">=3.10", "ies134_data": True, **meta}
        (d / "p2e-mcp.json").write_text(json.dumps(m), encoding="utf-8")
        return data

    def manifest(self):
        return json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]

    def record(self):
        return json.loads((self.out / "snapshot" / "site" / "api" / "mcp" / "bundle.json").read_text(encoding="utf-8"))

    def report(self):
        return json.loads((self.out / "export_report.json").read_text(encoding="utf-8"))

    def test_bundle_exported_and_served(self):
        data = self.put_bundle(bundle_bytes())
        base = self.start({"/api/mcp/bundle": {"url": "/files/_mcp/p2e-mcp.zip", "bytes": len(data),
                                               "sha256": hashlib.sha256(data).hexdigest(), "version": "0.2.0",
                                               "built": "2026-11-27T00:00:00", "ies134_data": True}})
        self.assertEqual(self.export(base), 0)
        man = self.manifest()
        r = man["/files/_mcp/p2e-mcp.zip"]
        self.assertEqual((r["file"], r["type"], r["download"]), ("files/_mcp/p2e-mcp.zip", "application/zip", "p2e-mcp.zip"))
        self.assertEqual(r["sha256"], hashlib.sha256(data).hexdigest())
        self.assertIn("/api/mcp/bundle", man)
        rec = self.record()
        self.assertEqual(rec["url"], "/files/_mcp/p2e-mcp.zip")
        self.assertEqual(rec["bytes"], len(data))
        self.assertEqual(rec["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(rec["version"], "0.2.0")
        self.assertEqual(rec["files"], len(FILES) + 4)
        self.assertIs(rec["ies134_data"], True)
        rep = self.report()
        self.assertEqual(rep["mcp_bundle"]["route"], "/files/_mcp/p2e-mcp.zip")
        self.assertIn("mcp bundle", rep["by_kind"])
        self.assertEqual(rep["privacy_problems"], [])

        snap = ms_app.Snapshot(self.out / "snapshot.zip")
        self.assertEqual(snap.verify(), 0)
        self.assertEqual(ms_app.download_name("/files/_mcp/p2e-mcp.zip", r), "p2e-mcp.zip")
        self.assertEqual(ms_app.download_name("/files/_mcp/p2e-mcp.zip", {}), "p2e-mcp.zip")
        srv = ms_app.Server(("127.0.0.1", 0), snap, quiet=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            for method in ("GET", "HEAD"):
                c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
                c.request(method, "/files/_mcp/p2e-mcp.zip")
                resp = c.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.getheader("Content-Disposition"), 'attachment; filename="p2e-mcp.zip"')
                self.assertEqual(resp.getheader("Content-Type"), "application/zip")
                self.assertNotIn("sandbox", resp.getheader("Content-Security-Policy") or "")
                self.assertEqual(int(resp.getheader("Content-Length")), len(data))
                self.assertEqual(body, data if method == "GET" else b"")
                c.close()
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request("GET", "/api/mcp/bundle")
            resp = c.getresponse()
            self.assertEqual(json.loads(resp.read())["url"], "/files/_mcp/p2e-mcp.zip")
            self.assertIsNone(resp.getheader("Content-Disposition"))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()
            snap.zip.close()

    def assert_left_out(self, reason_part=None):
        self.assertNotIn("/files/_mcp/p2e-mcp.zip", self.manifest())
        self.assertIsNone(self.record())
        if reason_part:
            self.assertIn(reason_part, (self.report()["mcp_bundle"] or {}).get("left_out", ""))

    def test_no_bundle(self):
        base = self.start()                          # the fake server has no /api/mcp/bundle (404, older server)
        self.assertEqual(self.export(base), 0)
        self.assert_left_out()
        self.assertIsNone(self.report()["mcp_bundle"])

    def test_opt_outs_and_limits(self):
        self.put_bundle(bundle_bytes())
        base = self.start()
        self.assertEqual(self.export(base, "--no-mcp-bundle"), 0)
        self.assert_left_out()
        self.assertEqual(self.export(base, "--max-mcp-mb", "0.0001"), 0)
        self.assert_left_out("max-mcp-mb")
        self.assertEqual(self.export(base, "--no-ies134-data"), 0)
        self.assert_left_out("--no-ies134-data")

    def test_stale_record(self):
        self.put_bundle(bundle_bytes(), sha256="0" * 64)
        self.assertEqual(self.export(self.start()), 0)
        self.assert_left_out("sha256")

    def test_wrong_root_and_missing_credit(self):
        self.put_bundle(bundle_bytes(root="other"))
        self.assertEqual(self.export(self.start()), 0)
        self.assert_left_out("root folder")
        self.srv.shutdown()
        self.srv.server_close()
        self.put_bundle(bundle_bytes(notice=b"no credit here\n"))
        self.assertEqual(self.export(self.start()), 0)
        self.assert_left_out("IES134 credit")

    def test_privacy_hit_fails_the_export(self):
        self.put_bundle(bundle_bytes({**FILES, "p2e_mcp/paths.py": b"ROOT = '/Users/someone/batch_runs'\n"}))
        with self.assertRaises(SystemExit) as cm:
            self.export(self.start())
        self.assertIn("privacy", str(cm.exception))
        probs = self.report()["privacy_problems"]
        self.assertIn(["/files/_mcp/p2e-mcp.zip!p2e-mcp/p2e_mcp/paths.py", "absolute local path"], probs)
        self.assertFalse((self.out / "snapshot.zip").exists())

    def test_code_path_patterns_are_not_hits(self):
        # a regex for macOS home / temp paths in shipped code is not a local path; a real one still is
        code = (b"import re\nU = re.compile(r\"/Users/[^/]+\")\nT = re.compile(r\"(?:/private)?/var/folders/x\")\n"
                b"P = '/private/var/folders'\n")
        probs, why, _ = ex.check_package(bundle_bytes({**FILES, "p2e_mcp/execution.py": code}), "mcp", "p2e-mcp",
                                         set(), label="L", root=ex.MCP_ROOT, deny=ex.MCP_DENY, code_patterns_ok=True)
        self.assertEqual((probs, why), ([], None))
        for rel, body in (("p2e_mcp/paths.py", code + b"ROOT = '/Users/someone/x'\n"),
                          ("data/solver/library/notes.json", b'{"p": "/Users/[^/]+"}\n')):
            probs, _, _ = ex.check_package(bundle_bytes({**FILES, rel: body}), "mcp", "p2e-mcp", set(), label="L",
                                           root=ex.MCP_ROOT, deny=ex.MCP_DENY, code_patterns_ok=True)
            self.assertIn(("L!p2e-mcp/" + rel, "absolute local path"), probs)

    @unittest.skipUnless(REAL_BUNDLE.is_file(), "the real bundle has not been built (studio/web/tools/build_mcp_bundle.py)")
    def test_real_bundle_exports(self):
        # the bundle the builder actually produced passes the exporter's privacy scan and is published
        d = self.store / "_mcp"
        d.mkdir(parents=True)
        shutil.copyfile(REAL_BUNDLE, d / "p2e-mcp.zip")
        shutil.copyfile(REAL_BUNDLE.with_name("p2e-mcp.json"), d / "p2e-mcp.json")
        self.assertEqual(self.export(self.start(), "--max-mcp-mb", "400"), 0)
        rep = self.report()
        self.assertEqual(rep["privacy_problems"], [])
        self.assertEqual(rep["mcp_bundle"]["route"], "/files/_mcp/p2e-mcp.zip")
        rec = self.record()
        self.assertEqual(rec["sha256"], hashlib.sha256(REAL_BUNDLE.read_bytes()).hexdigest())
        self.assertIn("/files/_mcp/p2e-mcp.zip", self.manifest())

    def test_bundle_deny_rules(self):
        def chk(extra):
            return ex.check_package(bundle_bytes({**FILES, **extra}), "mcp", "p2e-mcp", set(), label="L",
                                    root=ex.MCP_ROOT, deny=ex.MCP_DENY)
        self.assertEqual(chk({})[:2], ([], None))            # library .jsonl, logs and run records are allowed
        for rel in ("p2e_mcp/__pycache__/server.cpython-311.pyc", ".venv/bin/python", "data/papers/K/codex.jsonl",
                    "data/papers/K/prompt.md", "data/papers/K/src/paper.md", "data/papers/K/paper.pdf", "config.json",
                    "data/papers/K/sealed/t.json", ".env", "x/.cache/fontconfig/a"):
            self.assertTrue(chk({rel: b"x\n"})[0], rel)
        self.assertTrue(chk({"p2e_mcp/k.py": b"api_key = 'q8Zr1pW7xK2mN5vBq8Zr'\n"})[0])


if __name__ == "__main__":
    unittest.main()
