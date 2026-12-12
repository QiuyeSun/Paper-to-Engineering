"""Download packages in the public snapshot (stdlib unittest).

    python -m unittest studio.web.tests.test_snapshot_packages -v      (from the worktree root)

Builds a synthetic package store and a tiny fake studio API, runs tools/export_snapshot.py against it, and checks:
packages are added as /files/<KEY>/package.zip and /files/_cases/<CASE_ID>/package.zip with manifest entries;
oversized, duplicate and server-declined packages and IES134-data packages without the IES134 credit are left out
with "package": null; IES134-data packages with the credit are exported by default (--no-ies134-data opts out); a
privacy hit
inside a zip fails the export; deploy/modelscope_studio/app.py serves the zips with Content-Disposition: attachment.
"""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
REPO = WEB.parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ex = load("ai4r_export_snapshot_t", WEB / "tools" / "export_snapshot.py")
ms_app = load("ai4r_ms_app_t", REPO / "deploy" / "modelscope_studio" / "app.py")


def pkg_bytes(root, files):
    """A package zip <root>/... with README, LICENSE, NOTICE and a MANIFEST.sha256 over the other files."""
    files = {"README.md": "# 平台复现实现（非作者源代码）\n".encode("utf-8"), "LICENSE": b"Apache License 2.0\n",
             "NOTICE": b"DOI 10.1000/xyz\n", **files}
    man = "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in sorted(files.items()))
    files["MANIFEST.sha256"] = man.encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in sorted(files.items()):
            z.writestr(root + "/" + k, v)
    return buf.getvalue()


def put_pkg(store, kind, ident, files, **meta):
    sub = store / ("papers" if kind == "paper" else "cases")
    sub.mkdir(parents=True, exist_ok=True)
    data = pkg_bytes(f"{ident}_{'repro' if kind == 'paper' else 'case'}", files)
    (sub / f"{ident}.zip").write_bytes(data)
    m = {("key" if kind == "paper" else "case"): ident, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
         "built": "2026-11-27T00:00:00", "files": len(files) + 4, "ies134_data": False, "omitted": [],
         "source": "platform reproduction (not author code)", **meta}
    (sub / f"{ident}.json").write_text(json.dumps(m), encoding="utf-8")
    return data


CODE = {"repro/code/run.py": b"import numpy as np\nprint('ok')\n", "repro/results.json": b'{"ok": 1}\n',
        "repro/figures/f1.png": b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4}


def fake_api(packages_in_api):
    cards = [{"key": "AAAABBBB", "final": "reproduced", "cls": {"primary": "heat"}, "show": True},
             {"key": "AAAABBBB_kimi", "final": "reproduced", "meta": {"variant_of": "AAAABBBB"}},
             {"key": "BIGGBIGG", "final": "reproduced", "cls": {"primary": "heat"}, "show": True},
             {"key": "IESSIESS", "final": "reproduced", "cls": {"primary": "heat"}, "show": True},
             {"key": "NULLNULL", "final": "reproduced", "cls": {"primary": "heat"}, "show": True},
             {"key": "GGGGHHHH", "final": "reproduced", "dup_of": "AAAABBBB"},
             {"key": "up_visitor1", "final": "reproduced", "visitor": True, "meta": {"title": "An unpublished manuscript"}}]
    routes = {"/api/health": {"papers": len(cards), "version": "t"}, "/api/overview": {"activity": []},
              "/api/v2/meta": {}, "/api/v2/papers": cards, "/api/v2/showcase": [{"key": "GGGGHHHH"}],
              "/api/compare": [{"key": "AAAABBBB"}, {"key": "up_visitor1"}], "/api/config": {"models": []}, "/api/cases": [{"id": "case_demo", "job": None}],
              "/api/solve": [], "/api/cases/case_demo": {"id": "case_demo", "events": []}}
    for c in cards:
        d = {"key": c["key"], "figures": []}
        if c["key"] in packages_in_api:
            d["package"] = packages_in_api[c["key"]]
        routes["/api/v2/papers/" + c["key"]] = d
    return routes


class FakeStudio(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, routes):
        self.routes = routes

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(h):
                obj = self.routes.get(h.path.split("?")[0])
                body = json.dumps(obj if obj is not None else {"error": "nf"}).encode()
                h.send_response(200 if obj is not None else 404)
                h.send_header("Content-Type", "application/json; charset=utf-8")
                h.send_header("Content-Length", str(len(body)))
                h.end_headers()
                h.wfile.write(body)
        super().__init__(("127.0.0.1", 0), H)


class SnapshotPackageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ai4r_snap_pkg_"))
        self.store = self.tmp / "packages"
        self.out = self.tmp / "out" / "snap" / "x"
        self.srv = None

    def tearDown(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, routes):
        self.srv = FakeStudio(routes)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def export(self, base, *extra):
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            return ex.main(["--base", base, "--out", str(self.out), "--package-store", str(self.store),
                            "--workers", "2", *extra])

    def test_packages_exported_filtered_and_served(self):
        good = put_pkg(self.store, "paper", "AAAABBBB", CODE)
        put_pkg(self.store, "paper", "AAAABBBB_kimi", CODE)
        put_pkg(self.store, "paper", "BIGGBIGG", {**CODE, "repro/big.npy": os.urandom(300_000)})
        put_pkg(self.store, "paper", "IESSIESS", {**CODE, "ies134/case_ies134_abc1.json": b"{}"})
        put_pkg(self.store, "paper", "NULLNULL", CODE)
        put_pkg(self.store, "paper", "GGGGHHHH", CODE)
        case = put_pkg(self.store, "case", "case_demo", {"question.md": b"Q\n", "code/sim.py": b"print(1)\n"})
        api_pkg = {"url": "/files/AAAABBBB/package.zip", "bytes": len(good), "sha256": hashlib.sha256(good).hexdigest(),
                   "built": "2026-11-27T00:00:00", "ies134_data": False}
        base = self.start(fake_api({"AAAABBBB": api_pkg, "NULLNULL": None}))
        self.assertEqual(self.export(base, "--max-package-mb", "0.2"), 0)

        man = json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]
        rep = json.loads((self.out / "export_report.json").read_text(encoding="utf-8"))
        r = man["/files/AAAABBBB/package.zip"]
        self.assertEqual(r["file"], "files/AAAABBBB/package.zip")
        self.assertEqual(r["type"], "application/zip")
        self.assertEqual(r["sha256"], hashlib.sha256(good).hexdigest())
        self.assertEqual(r["download"], "P2E_AAAABBBB_repro.zip")
        self.assertIn("/files/AAAABBBB_kimi/package.zip", man)
        self.assertEqual(man["/files/_cases/case_demo/package.zip"]["sha256"], hashlib.sha256(case).hexdigest())
        for k in ("BIGGBIGG", "IESSIESS", "NULLNULL", "GGGGHHHH"):
            self.assertNotIn(f"/files/{k}/package.zip", man, k)
        left = {x["id"]: x["reason"] for x in rep["packages"]["left_out"]}
        self.assertIn("max-package-mb", left["BIGGBIGG"])
        self.assertIn("IES134", left["IESSIESS"])
        self.assertNotIn("NULLNULL", left)   # declined by the server: not a skip
        self.assertEqual(rep["packages"]["included"], 3)
        self.assertEqual(rep["privacy_problems"], [])
        self.assertIn("packages", rep["by_kind"])

        site = self.out / "snapshot" / "site"
        d = json.loads((site / "api/v2/papers/AAAABBBB.json").read_text(encoding="utf-8"))
        self.assertEqual(d["package"]["url"], "/files/AAAABBBB/package.zip")
        self.assertEqual(d["package"]["bytes"], len(good))
        self.assertEqual(d["package"]["built"], "2026-11-27T00:00:00")
        self.assertIs(d["package"]["ies134_data"], False)
        dk = json.loads((site / "api/v2/papers/AAAABBBB_kimi.json").read_text(encoding="utf-8"))
        self.assertEqual(dk["package"]["url"], "/files/AAAABBBB_kimi/package.zip")   # store fallback (no API field)
        for k in ("BIGGBIGG", "IESSIESS", "NULLNULL", "GGGGHHHH"):
            self.assertIsNone(json.loads((site / f"api/v2/papers/{k}.json").read_text(encoding="utf-8"))["package"], k)
        cd = json.loads((site / "api/cases/case_demo.json").read_text(encoding="utf-8"))
        self.assertEqual(cd["package"]["url"], "/files/_cases/case_demo/package.zip")

        # the deployed server: attachment download, same bytes, HEAD works; the Gradio front forwards /files/
        self.assertIn("files", ms_app.SNAPSHOT_PREFIXES)
        snap = ms_app.Snapshot(self.out / "snapshot.zip")
        self.assertEqual(snap.verify(), 0)
        srv = ms_app.Server(("127.0.0.1", 0), snap, quiet=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            for route, name, body in (("/files/AAAABBBB/package.zip", "P2E_AAAABBBB_repro.zip", good),
                                      ("/files/_cases/case_demo/package.zip", "P2E_case_demo_case.zip", case)):
                for method in ("GET", "HEAD"):
                    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
                    c.request(method, route)
                    resp = c.getresponse()
                    data = resp.read()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.getheader("Content-Disposition"), f'attachment; filename="{name}"')
                    self.assertEqual(resp.getheader("Content-Type"), "application/zip")
                    self.assertNotIn("sandbox", resp.getheader("Content-Security-Policy") or "")  # would block it
                    self.assertEqual(int(resp.getheader("Content-Length")), len(body))
                    self.assertEqual(data, body if method == "GET" else b"")
                    c.close()
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request("GET", "/api/v2/papers/AAAABBBB")
            resp = c.getresponse()
            resp.read()
            self.assertIsNone(resp.getheader("Content-Disposition"))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()
            snap.zip.close()

    def test_visitor_upload_is_not_published(self):
        self.export(self.start(fake_api({})))
        for p in (self.out / "snapshot").rglob("*"):
            if p.is_file():
                self.assertNotIn(b"up_visitor1", p.read_bytes(), p.name)
                self.assertNotIn(b"unpublished manuscript", p.read_bytes(), p.name)

    def test_withdrawn_paper_in_the_mcp_bundle(self):
        (self.tmp / "curation_v2").mkdir()
        (self.tmp / "curation_v2/withdrawn.json").write_text('{"GONEKEY1": "withdrawn"}')
        self.assertEqual(ex.common_withdrawn(self.store), {"GONEKEY1"})
        (self.store / "_mcp").mkdir(parents=True)
        with zipfile.ZipFile(self.store / "_mcp" / ex.MCP_DOWNLOAD, "w") as z:
            z.writestr("p2e-mcp/data/solver/library/methods/GONEKEY1.md", "x")
        self.export(self.start(fake_api({})))
        self.assertFalse(list((self.out / "snapshot").rglob("*p2e-mcp.zip")))

    def test_privacy_hit_inside_a_zip_fails_the_export(self):
        put_pkg(self.store, "paper", "AAAABBBB", {**CODE, "repro/REPORT.md": b"data in /Users/someone/x\n"})
        base = self.start(fake_api({}))
        with self.assertRaises(SystemExit) as cm:
            self.export(base)
        self.assertIn("privacy", str(cm.exception))
        rep = json.loads((self.out / "export_report.json").read_text(encoding="utf-8"))
        self.assertIn(["/files/AAAABBBB/package.zip!AAAABBBB_repro/repro/REPORT.md", "absolute local path"],
                      rep["privacy_problems"])
        self.assertFalse((self.out / "snapshot.zip").exists())

    def test_ies134_data_packages_exported_by_default(self):
        ies = {**CODE, "ies134/kit/case_ies134_abc1.json": b'{"electric": {}, "gas": {}}\n',
               "ies134/kit/conditions/base/case.json": b"{}\n", "ies134/kit/reference/results.csv": b"a,b\n1,2\n"}
        credit = ("IES134 data: 孙秋野等, 综合能源仿真系统及其多场景数据集构建策略和案例, 电力系统自动化, 2026, "
                  "DOI 10.7500/AEPS20250627005. For academic research; cite that paper.\n").encode("utf-8")
        data = pkg_bytes("IESSIESS_repro", {**ies, "NOTICE": credit})
        sub = self.store / "papers"
        sub.mkdir(parents=True, exist_ok=True)
        (sub / "IESSIESS.zip").write_bytes(data)
        (sub / "IESSIESS.json").write_text(json.dumps({"key": "IESSIESS", "bytes": len(data), "ies134_data": True,
                                                       "sha256": hashlib.sha256(data).hexdigest(),
                                                       "built": "2026-11-27T00:00:00"}), encoding="utf-8")
        # the strict scan of every entry still runs on these packages
        probs, skip, _ = ex.check_package(data, "paper", "IESSIESS", set(), label="L")
        self.assertEqual((probs, skip), ([], None))
        self.assertIn("--no-ies134-data", ex.check_package(data, "paper", "IESSIESS", set(), allow_ies134=False)[1])
        base = self.start(fake_api({}))
        self.assertEqual(self.export(base), 0)
        man = json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]
        self.assertIn("/files/IESSIESS/package.zip", man)
        d = json.loads((self.out / "snapshot" / "site" / "api/v2/papers/IESSIESS.json").read_text(encoding="utf-8"))
        self.assertIs(d["package"]["ies134_data"], True)
        # opt-out
        self.assertEqual(self.export(base, "--no-ies134-data"), 0)
        man = json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]
        self.assertNotIn("/files/IESSIESS/package.zip", man)
        rep = json.loads((self.out / "export_report.json").read_text(encoding="utf-8"))
        self.assertIn("--no-ies134-data", {x["id"]: x["reason"] for x in rep["packages"]["left_out"]}["IESSIESS"])
        # a privacy hit inside an IES134-data package still fails the export
        bad = pkg_bytes("IESSIESS_repro", {**ies, "NOTICE": credit, "ies134/kit/reference/x.md": b"/Users/someone/x\n"})
        self.assertTrue(ex.check_package(bad, "paper", "IESSIESS", set(), label="L")[0])

    def test_no_packages_flag(self):
        put_pkg(self.store, "paper", "AAAABBBB", CODE)
        base = self.start(fake_api({}))
        self.assertEqual(self.export(base, "--no-packages"), 0)
        man = json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]
        self.assertFalse(any(u.endswith("/package.zip") for u in man))

    def test_check_package_rules(self):
        def chk(files, ident="AAAABBBB", raw=None):
            data = raw if raw is not None else pkg_bytes(ident + "_repro", files)
            return ex.check_package(data, "paper", ident, set(), label="L")
        probs, skip, n = chk(CODE)
        self.assertEqual((probs, skip), ([], None))
        self.assertEqual(n, len(CODE) + 4)
        hits = {
            "repro/code/k.py": b"API_KEY = 'sk-" + b"A1b2C3d4E5f6G7h8J9" + b"'\n",
            "repro/code/t.py": b'token = "q8Zr1pW7xK2mN5vB"\n',
            "repro/code/h.py": b"HOST = 'k4080-ts'\n",
            "repro/code/i.py": b"ip = '192.168.1.20'\n",
            "repro/code/e.py": b"ssh ef-ts\n",
            "repro/prompt.md": b"hello\n",
            "repro/run.log": b"x\n",
            "repro/w.npy": b"\x93NUMPY" + b"\x00" * 8 + b"/home/ef/ai4r-batch",
        }
        for rel, body in hits.items():
            probs, _, _ = chk({**CODE, rel: body})
            self.assertTrue(probs, rel)
        # placeholders and environment lookups are not secrets
        for body in (b'api_key = os.environ.get("KEY")\n', b'token = "YOUR_TOKEN_HERE"\n', b'max_tokens = 4096\n'):
            probs, _, _ = chk({**CODE, "repro/code/ok.py": body})
            self.assertEqual(probs, [], body)
        # layout / manifest problems leave the package out without failing the export
        self.assertIn("root folder", chk(CODE, raw=pkg_bytes("OTHER_repro", CODE))[1])
        bad = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(pkg_bytes("AAAABBBB_repro", CODE))) as zi, zipfile.ZipFile(bad, "w") as zo:
            for i in zi.infolist():
                b = zi.read(i)
                zo.writestr(i.filename, b + b"#" if i.filename.endswith("run.py") else b)
        self.assertIn("MANIFEST.sha256 mismatch", chk(None, raw=bad.getvalue())[1])
        self.assertIn("not a readable zip", chk(None, raw=b"not a zip")[1])
        self.assertIn("archive inside", chk({**CODE, "repro/inner.zip": b"PK\x05\x06" + b"\x00" * 18})[1])
        unsafe = io.BytesIO()
        with zipfile.ZipFile(unsafe, "w") as z:
            z.writestr("AAAABBBB_repro/../evil.py", b"x")
        self.assertTrue(chk(None, raw=unsafe.getvalue())[0])

    def test_download_name(self):
        self.assertEqual(ms_app.download_name("/files/X1_kimi/package.zip", {}), "P2E_X1_kimi_repro.zip")
        self.assertEqual(ms_app.download_name("/files/_cases/case_a/package.zip", {}), "P2E_case_a_case.zip")
        self.assertEqual(ms_app.download_name("/files/K/package.zip", {"download": "P2E_K_repro.zip"}), "P2E_K_repro.zip")
        self.assertEqual(ms_app.download_name("/files/K/package.zip", {"download": 'a"b.zip'}), "P2E_K_repro.zip")


class SharedMembersTest(unittest.TestCase):
    def test_repeated_members_are_stored_once_and_every_file_comes_back_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root, kit, fig = Path(d), os.urandom(60_000), b"a,b\n1,2\n" * 3000
            want = {}
            for k in ("AAAA1111", "BBBB2222"):
                b = io.BytesIO()
                with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
                    z.writestr(f"{k}_repro/kit/data.bin", kit)
                    z.writestr(f"{k}_repro/empty.txt", b"")
                    z.writestr(f"{k}_repro/figures/f.csv", fig)
                want[f"files/{k}/package.zip"] = b.getvalue()
            want["files/AAAA1111/f.csv"], want["files/AAAA1111/other.csv"], want["v2/app.js"] = fig, b"x\n", b"js"
            for rel, b in want.items():
                (root / "snapshot/site" / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / "snapshot/site" / rel).write_bytes(b)
            (root / "snapshot/manifest.json").write_text(json.dumps({"routes": {}}))
            ex.write_zip(root / "snapshot", root / "snapshot.zip")
            self.assertLess((root / "snapshot.zip").stat().st_size, 75_000)  # the 60 kB member is there once
            snap = ms_app.Snapshot(root / "snapshot.zip")
            for rel, b in want.items():
                self.assertEqual(snap.read(rel), b, rel)
            self.assertIn("site/files/AAAA1111/f.csv", snap.inflate)
            whole = (root / "snapshot.zip").read_bytes()  # cut into parts as redeploy.sh does
            for n in range(0, len(whole), 7001):
                (root / f"snapshot.part{n // 7001:02d}.zip").write_bytes(whole[n:n + 7001])
            snap = ms_app.Snapshot(root / "snapshot.part00.zip")
            for rel, b in want.items():
                self.assertEqual(snap.read(rel), b, rel)


if __name__ == "__main__":
    unittest.main()
