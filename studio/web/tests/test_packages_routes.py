"""Download-package routes and API fields (stdlib unittest; also runs under pytest).

    python -m unittest studio.web.tests.test_packages_routes -v      (from the worktree root)

Builds the usual fixture mirror plus a fake package store (<root>/packages/{papers,cases}/<id>.zip + .json) in a temp
dir, starts the server, and checks:
  GET /files/<KEY>/package.zip and /files/_cases/<CASE_ID>/package.zip  (attachment, application/zip, no CSP sandbox)
  the "package" field of GET /api/v2/papers/<KEY> and GET /api/cases/<id>
  strict id validation (traversal, dots, encoded slashes, symlinks, non-zip files, unlisted cases, duplicates).
No real package zip is needed.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import shutil
import socket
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


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_zip(root_name, files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(f"{root_name}/{name}", text)
    return buf.getvalue()


def put_package(base, ident, data, kind_key="key", meta_over=None):
    base.mkdir(parents=True, exist_ok=True)
    (base / f"{ident}.zip").write_bytes(data)
    meta = {kind_key: ident, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "built": "2026-11-27T01:02:03+08:00",
            "files": 3, "ies134_data": False, "omitted": [], "source": "platform reproduction (not author code)"}
    meta.update(meta_over or {})
    (base / f"{ident}.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


class PackageRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_pkg_test_"))
        cls.root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(cls.root)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        root = cls.root
        # a variant run (another model) of a paper, a duplicate and a dispatch paper
        (root / "papers" / "ABCD1234_kimi").mkdir()
        (root / "papers" / "ABCD1234_kimi" / "status.json").write_text(json.dumps({"key": "ABCD1234_kimi", "state": "reproduced"}))
        cur = root / "curation_v2"
        cur.mkdir(exist_ok=True)
        (cur / "duplicates.json").write_text(json.dumps({"huang2019_vsi": "liu2016_barry"}))
        (cur / "classes_v2.json").write_text(json.dumps({"sun2020_rapid": {"primary": "dispatch", "carriers": []}}))
        # featured cases: case_demo_one is listed, case_hidden is not
        cdir = root / "solver" / "cases"
        cdir.mkdir(parents=True)
        (cdir / "featured.json").write_text(json.dumps(["case_demo_one", "case_demo_two"]))
        for cid, job in (("case_demo_one", "sjob0001"), ("case_demo_two", "sjob0002"), ("case_hidden", "sjob0003")):
            (cdir / f"{cid}.json").write_text(json.dumps({"id": cid, "job": job, "title": "示例案例", "path": "1", "engine": "Codex"}))
        # the package store
        pk = root / "packages" / "papers"
        cls.paper_zip = make_zip("liu2016_barry_repro", {"README.md": "# 平台复现实现\n", "MANIFEST.sha256": "", "repro/code/run.py": "print(1)\n"})
        cls.paper_meta = put_package(pk, "liu2016_barry", cls.paper_zip)
        cls.variant_zip = make_zip("ABCD1234_kimi_repro", {"README.md": "x"})
        put_package(pk, "ABCD1234_kimi", cls.variant_zip)
        put_package(pk, "huang2019_vsi", make_zip("huang2019_vsi_repro", {"README.md": "dup"}))
        put_package(pk, "sun2020_rapid", make_zip("sun2020_rapid_repro", {"README.md": "dispatch"}))
        # stale record: the zip was rebuilt but the .json not -> sha256/built dropped, still served
        cls.stale_zip = make_zip("gao2021_sequence_repro", {"README.md": "new"})
        put_package(pk, "gao2021_sequence", cls.stale_zip, meta_over={"bytes": 7, "sha256": "0" * 64, "ies134_data": True})
        # not a zip at all
        (pk / "zeng2016_bidirectional.zip").write_bytes(b"this is not a zip file, just text " * 4)
        # a symlinked zip pointing at a real zip elsewhere
        outside = cls.tmp / "outside.zip"
        outside.write_bytes(make_zip("x", {"secret.txt": "nope"}))
        try:
            (pk / "yang2024_cfd.zip").symlink_to(outside)
            cls.have_symlink = True
        except OSError:
            cls.have_symlink = False
        ck = root / "packages" / "cases"
        cls.case_zip = make_zip("case_demo_one_case", {"README.md": "# 案例\n", "answer.md": "答"})
        put_package(ck, "case_demo_one", cls.case_zip, kind_key="case", meta_over={"ies134_data": False})
        put_package(ck, "case_hidden", make_zip("case_hidden_case", {"README.md": "hidden"}), kind_key="case")
        # a zip outside the store, reachable only by traversal
        (root / "packages" / "evil.zip").write_bytes(make_zip("evil", {"a": "b"}))
        (root / "papers" / "liu2016_barry" / "package.zip").write_bytes(make_zip("inner", {"a": "b"}))

        cls.cfg = cls.tmp / "config.json"
        cls.cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}}))
        cls.port = free_port()
        env = dict(os.environ, AI4R_WEB_QUIET="1")
        cls.log = open(cls.tmp / "server.log", "wb")
        cls.proc = subprocess.Popen([sys.executable, "-m", "studio.web.server", "--root", str(root), "--port", str(cls.port),
                                     "--config", str(cls.cfg)], cwd=str(REPO), env=env, stdout=subprocess.DEVNULL, stderr=cls.log)
        for _ in range(100):
            try:
                if cls.req("GET", "/api/health")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(5)
        except Exception:
            cls.proc.kill()
        cls.log.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def req(cls, method, path):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        c.putrequest(method, path, skip_accept_encoding=True)  # raw path, no normalisation
        c.endheaders()
        r = c.getresponse()
        data = r.read()
        out = (r.status, data, {k.lower(): v for k, v in r.getheaders()})
        c.close()
        return out

    def get_json(self, path, code=200):
        st, data, h = self.req("GET", path)
        self.assertEqual(st, code, f"{path}: {data[:300]}")
        self.assertIn("application/json", h.get("content-type", ""))
        return json.loads(data.decode("utf-8"))

    def assert_zip_response(self, path, body, filename):
        st, data, h = self.req("GET", path)
        self.assertEqual(st, 200, f"{path}: {data[:200]}")
        self.assertEqual(data, body)
        self.assertEqual(h.get("content-type"), "application/zip")
        self.assertEqual(h.get("content-length"), str(len(body)))
        self.assertEqual(h.get("content-disposition"), f'attachment; filename="{filename}"')
        self.assertNotIn("sandbox", h.get("content-security-policy", ""))  # a sandboxed response cannot download
        self.assertEqual(h.get("x-content-type-options"), "nosniff")
        zipfile.ZipFile(io.BytesIO(data)).testzip()

    def assert_404(self, path):
        st, data, h = self.req("GET", path)
        self.assertEqual(st, 404, f"{path} -> {st}")
        self.assertNotEqual(h.get("content-type"), "application/zip", path)
        self.assertFalse(data.startswith(b"PK"), path)

    # ---- paper packages --------------------------------------------------------------------
    def test_paper_api_package_field(self):
        d = self.get_json("/api/v2/papers/liu2016_barry")
        p = d["package"]
        self.assertEqual(p, {"url": "/files/liu2016_barry/package.zip", "bytes": len(self.paper_zip),
                             "sha256": hashlib.sha256(self.paper_zip).hexdigest(), "built": self.paper_meta["built"],
                             "ies134_data": False})

    def test_paper_api_package_null(self):
        self.assertIsNone(self.get_json("/api/v2/papers/boghetti2024_pydhn")["package"])        # none built
        self.assertIsNone(self.get_json("/api/v2/papers/zeng2016_bidirectional")["package"])    # not a zip
        self.assertIsNone(self.get_json("/api/v2/papers/huang2019_vsi")["package"])             # duplicate
        self.assertIsNone(self.get_json("/api/v2/papers/sun2020_rapid")["package"])             # dispatch paper
        if self.have_symlink:
            self.assertIsNone(self.get_json("/api/v2/papers/yang2024_cfd")["package"])          # symlinked zip

    def test_paper_api_stale_meta(self):
        p = self.get_json("/api/v2/papers/gao2021_sequence")["package"]
        self.assertEqual(p["bytes"], len(self.stale_zip))
        self.assertIsNone(p["sha256"])
        self.assertIsNone(p["built"])
        self.assertFalse(p["ies134_data"])
        self.assert_zip_response("/files/gao2021_sequence/package.zip", self.stale_zip, "P2E_gao2021_sequence_repro.zip")

    def test_paper_download(self):
        self.assert_zip_response("/files/liu2016_barry/package.zip", self.paper_zip, "P2E_liu2016_barry_repro.zip")
        self.assert_zip_response("/files/ABCD1234_kimi/package.zip", self.variant_zip, "P2E_ABCD1234_kimi_repro.zip")

    def test_paper_download_head(self):
        st, data, h = self.req("HEAD", "/files/liu2016_barry/package.zip")
        self.assertEqual(st, 200)
        self.assertEqual(data, b"")
        self.assertEqual(h.get("content-length"), str(len(self.paper_zip)))
        self.assertTrue(h.get("content-disposition", "").startswith("attachment;"))

    def test_paper_download_refused(self):
        for path in ("/files/boghetti2024_pydhn/package.zip",          # none built
                     "/files/huang2019_vsi/package.zip",               # duplicate
                     "/files/sun2020_rapid/package.zip",               # dispatch
                     "/files/zeng2016_bidirectional/package.zip",      # not a zip
                     "/files/yang2024_cfd/package.zip",                # symlink (or absent)
                     "/files/nosuchpaper/package.zip",
                     "/files/liu2016_barry/package.zip/x",
                     "/files/liu2016_barry/Package.zip",
                     "/files/liu2016_barry/rounds/package.zip",
                     "/files/liu2016_barry.json/package.zip",
                     "/files/..%2Fevil/package.zip",
                     "/files/%2e%2e/package.zip",
                     "/files/../packages/evil/package.zip",
                     "/files/..%2Fpackages%2Fevil/package.zip",
                     "/files/liu2016_barry%2F..%2F..%2Fpackages%2Fevil/package.zip",
                     "/files/liu2016_barry%00/package.zip",
                     "/files/_cases/package.zip",
                     "/files/-x/package.zip",
                     "/files//package.zip"):
            self.assert_404(path)

    # ---- case packages ---------------------------------------------------------------------
    def test_case_api_package_field(self):
        c = self.get_json("/api/cases/case_demo_one")
        self.assertEqual(c["package"]["url"], "/files/_cases/case_demo_one/package.zip")
        self.assertEqual(c["package"]["bytes"], len(self.case_zip))
        self.assertEqual(c["package"]["sha256"], hashlib.sha256(self.case_zip).hexdigest())
        self.assertIsNone(self.get_json("/api/cases/case_demo_two")["package"])
        self.get_json("/api/cases/case_hidden", 404)

    def test_case_download(self):
        self.assert_zip_response("/files/_cases/case_demo_one/package.zip", self.case_zip, "P2E_case_demo_one_case.zip")

    def test_case_download_refused(self):
        for path in ("/files/_cases/case_hidden/package.zip",        # zip exists, case not featured
                     "/files/_cases/case_demo_two/package.zip",      # featured, none built
                     "/files/_cases/featured/package.zip",
                     "/files/_cases/..%2Fevil/package.zip",
                     "/files/_cases/..%2Fpapers%2Fliu2016_barry/package.zip",
                     "/files/_cases/../evil/package.zip",
                     "/files/_cases/case_demo_one.json/package.zip",
                     "/files/_cases/case_demo_one/package.zip/x",
                     "/files/_cases/case_demo_one/x/package.zip",
                     "/files/_cases/_x_/package.zip"):
            self.assert_404(path)

    # ---- existing /files allow-list is unchanged ----------------------------------------------
    def test_files_allow_list_untouched(self):
        self.assert_404("/files/liu2016_barry/src/paper.md")
        st, _, h = self.req("GET", "/files/liu2016_barry/rounds/A1/REPORT.md")
        if st == 200:
            self.assertIn("sandbox", h.get("content-security-policy", ""))

    # ---- front end -------------------------------------------------------------------------
    def test_front_end_buttons(self):
        js = (WEB / "static" / "v2" / "app.js").read_text(encoding="utf-8")
        self.assertIn('"下载复现资料"', js)
        self.assertIn('"下载案例资料"', js)
        self.assertIn("平台复现实现（非作者源代码）：代码、运行入口、依赖、输入、假设、结果与核验报告", js)
        self.assertIn("题目、回答、参考文献题录、图表与仿真代码", js)
        self.assertIn('class="btn sm pkg-btn" href="${esc(pk.url)}" download', js)
        st, data, _ = self.req("GET", "/v2/app.js")
        self.assertEqual(st, 200)
        self.assertIn("下载复现资料".encode("utf-8"), data)


if __name__ == "__main__":
    unittest.main()
