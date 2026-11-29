"""MCP service bundle routes (stdlib unittest; also runs under pytest).

    python -m unittest studio.web.tests.test_mcp_bundle_routes -v      (from the worktree root)

Starts the server twice on the fixture mirror: once without a bundle (GET /api/mcp/bundle -> null, the zip route 404),
once with a fake bundle in <root>/packages/_mcp/ (p2e-mcp.zip + p2e-mcp.json), and checks the attachment download,
the whitelisted record (unknown or malformed fields never reach the page; a stale record drops sha256 / version) and
that only the exact route serves the zip.  No real bundle is needed.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
REPO = WEB.parent.parent
sys.path.insert(0, str(REPO))


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def bundle_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("p2e-mcp/README.md", "# Paper-to-Engineering MCP\n")
        z.writestr("p2e-mcp/p2e_mcp/server.py", "print('x')\n")
    return buf.getvalue()


class _Server:
    def __init__(self, root, tmp):
        self.port = free_port()
        cfg = tmp / f"config_{self.port}.json"
        cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}}))
        self.log = open(tmp / f"server_{self.port}.log", "wb")
        self.proc = subprocess.Popen([sys.executable, "-m", "studio.web.server", "--root", str(root), "--port", str(self.port),
                                      "--config", str(cfg)], cwd=str(REPO), env=dict(os.environ, AI4R_WEB_QUIET="1"),
                                     stdout=subprocess.DEVNULL, stderr=self.log)
        for _ in range(100):
            try:
                if self.req("GET", "/api/health")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("server did not start")

    def req(self, method, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest(method, path, skip_accept_encoding=True)
        c.endheaders()
        r = c.getresponse()
        data = r.read()
        out = (r.status, data, {k.lower(): v for k, v in r.getheaders()})
        c.close()
        return out

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except Exception:
            self.proc.kill()
        self.log.close()


class McpBundleRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="p2e_mcp_bundle_"))
        cls.root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(cls.root)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        cls.zip = bundle_zip()
        d = cls.root / "packages" / "_mcp"
        d.mkdir(parents=True)
        (d / "p2e-mcp.zip").write_bytes(cls.zip)
        cls.meta = {"bytes": len(cls.zip), "sha256": hashlib.sha256(cls.zip).hexdigest(), "built": "2026-11-27T01:02:03+08:00",
                    "version": "0.2.0", "files": 2, "tools": 12, "python": ">=3.10", "mcp_sdk": "mcp>=1.30,<2",
                    "ies134_data": True, "source_dir": "/Users/someone/secret", "note": "<script>x</script>"}
        (d / "p2e-mcp.json").write_text(json.dumps(cls.meta), encoding="utf-8")
        (cls.root / "packages" / "evil.zip").write_bytes(cls.zip)
        cls.srv = _Server(cls.root, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_bundle_record(self):
        st, data, h = self.srv.req("GET", "/api/mcp/bundle")
        self.assertEqual(st, 200)
        self.assertIn("application/json", h.get("content-type", ""))
        d = json.loads(data)
        self.assertEqual(d["url"], "/files/_mcp/p2e-mcp.zip")
        self.assertEqual(d["name"], "p2e-mcp.zip")
        self.assertEqual(d["bytes"], len(self.zip))
        self.assertEqual(d["sha256"], self.meta["sha256"])
        for k in ("built", "version", "files", "tools", "python", "mcp_sdk"):
            self.assertEqual(d[k], self.meta[k], k)
        self.assertIs(d["ies134_data"], True)
        self.assertNotIn("source_dir", d)                      # whitelist: nothing else leaves the server
        self.assertNotIn("note", d)
        self.assertNotIn("/Users/", data.decode("utf-8"))

    def test_bundle_download(self):
        for method in ("GET", "HEAD"):
            st, data, h = self.srv.req(method, "/files/_mcp/p2e-mcp.zip")
            self.assertEqual(st, 200, method)
            self.assertEqual(h.get("content-type"), "application/zip")
            self.assertEqual(h.get("content-length"), str(len(self.zip)))
            self.assertEqual(h.get("content-disposition"), 'attachment; filename="p2e-mcp.zip"')
            self.assertNotIn("sandbox", h.get("content-security-policy", ""))   # a sandboxed response cannot download
            self.assertEqual(h.get("x-content-type-options"), "nosniff")
            self.assertEqual(data, self.zip if method == "GET" else b"")

    def test_only_the_exact_route(self):
        for path in ("/files/_mcp/p2e-mcp.json", "/files/_mcp/other.zip", "/files/_mcp/../evil.zip",
                     "/files/_mcp/%2e%2e%2fevil.zip", "/files/_mcp/p2e-mcp.zip/x", "/files/_mcp/", "/files/_mcp",
                     "/files/_mcp/AI4R-MCP.ZIP"):
            st, data, h = self.srv.req("GET", path)
            self.assertEqual(st, 404, path)
            self.assertFalse(data.startswith(b"PK"), path)


class McpBundleAbsentTest(unittest.TestCase):
    """No bundle, a stale record, and a non-zip / symlinked file (solveapi only; no server needed)."""

    def setUp(self):
        from studio.web import solveapi
        self.sa = solveapi
        self.tmp = Path(tempfile.mkdtemp(prefix="p2e_mcp_bundle_none_"))

        class S:
            root = self.tmp
        self.store = S()
        self.d = self.tmp / "packages" / "_mcp"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_none(self):
        self.assertIsNone(self.sa.mcp_bundle_info(self.store))
        self.d.mkdir(parents=True)
        (self.d / "p2e-mcp.zip").write_bytes(b"not a zip at all, just some text bytes")
        self.assertIsNone(self.sa.mcp_bundle_info(self.store))

    def test_stale_record(self):
        self.d.mkdir(parents=True)
        z = bundle_zip()
        (self.d / "p2e-mcp.zip").write_bytes(z)
        (self.d / "p2e-mcp.json").write_text(json.dumps({"bytes": 5, "sha256": "0" * 64, "version": "9", "ies134_data": True}))
        d = self.sa.mcp_bundle_info(self.store)
        self.assertEqual(d["bytes"], len(z))
        self.assertIsNone(d["sha256"])
        self.assertIsNone(d["version"])
        self.assertIs(d["ies134_data"], False)

    def test_malformed_fields_dropped(self):
        self.d.mkdir(parents=True)
        z = bundle_zip()
        (self.d / "p2e-mcp.zip").write_bytes(z)
        (self.d / "p2e-mcp.json").write_text(json.dumps({
            "bytes": len(z), "sha256": hashlib.sha256(z).hexdigest(), "version": "<b>1</b>", "files": True, "tools": "12",
            "built": "x" * 80, "ies134_data": "yes"}))
        d = self.sa.mcp_bundle_info(self.store)
        self.assertEqual(d["sha256"], hashlib.sha256(z).hexdigest())
        for k in ("version", "files", "tools", "built"):
            self.assertIsNone(d[k], k)
        self.assertIs(d["ies134_data"], False)

    def test_symlink_refused(self):
        self.d.mkdir(parents=True)
        outside = self.tmp / "outside.zip"
        outside.write_bytes(bundle_zip())
        try:
            (self.d / "p2e-mcp.zip").symlink_to(outside)
        except OSError:
            self.skipTest("no symlinks")
        self.assertIsNone(self.sa.mcp_bundle_file(self.store))


class McpBundleServerNoneTest(unittest.TestCase):
    def test_api_null_and_404(self):
        tmp = Path(tempfile.mkdtemp(prefix="p2e_mcp_bundle_srv_"))
        try:
            root = tmp / "root"
            r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(root)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            srv = _Server(root, tmp)
            try:
                st, data, _ = srv.req("GET", "/api/mcp/bundle")
                self.assertEqual((st, json.loads(data)), (200, None))
                st, data, h = srv.req("GET", "/files/_mcp/p2e-mcp.zip")
                self.assertEqual(st, 404)
                self.assertIn("application/json", h.get("content-type", ""))
            finally:
                srv.stop()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
