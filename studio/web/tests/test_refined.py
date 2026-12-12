"""Refined figures: only charts that passed the source audit are shown; public data is sent compressed."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tools"))

import collect_refined  # noqa: E402
from studio.batch import audit_sources as audit  # noqa: E402
import server as server_mod  # noqa: E402
import v2data  # noqa: E402


class AuditGateTest(unittest.TestCase):
    def test_only_audited_charts_are_pairs(self):
        ok = v2data.V2Index._computed
        for verdict, shown in (("simulation", True), ("calibrated", True), ("input_only", False), ("traced", False), (None, False)):
            self.assertEqual(ok({"audit": verdict, "series": [{"source": "simulation"}]}), shown, verdict)
        self.assertFalse(ok({"audit": "simulation", "series": [{"source": "paper_input"}]}))

    def test_paper_without_result_charts(self):
        root = Path(tempfile.mkdtemp(prefix="ai4r_refined_"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "curation_v2").mkdir()
        (root / "curation_v2/no_charts.json").write_text(json.dumps({"K1": "results in tables"}))
        idx = v2data.V2Index(root)
        self.assertTrue(idx.no_charts("K1") and not idx.no_charts("K2"))
        d = idx.detail_fields("K1")
        self.assertEqual((d["no_charts"], d["figure_pairs"]), (True, []))
        self.assertFalse(idx.detail_fields("K2")["no_charts"])

    def test_package_gets_the_refined_charts(self):
        root = Path(tempfile.mkdtemp(prefix="ai4r_refined_"))
        self.addCleanup(shutil.rmtree, root, True)
        base = {"README.md": b"# P\n", "LICENSE": b"L\n", "NOTICE": b"N\n", "repro/code/a.py": b"print(1)\n"}
        collect_refined.pc.write_zip(root / "PKGKEY01.zip", "PKGKEY01_repro", {**base, "MANIFEST.sha256": collect_refined.pc.manifest_text(base).encode()})
        ref = root / "paper/refined"
        (ref / "code").mkdir(parents=True)
        (ref / "code/run.py").write_text("import numpy\nprint(1)\n")
        (ref / "code/.cache").mkdir()
        (ref / "code/.cache/fonts.json").write_text("{}")
        pair = {"orig_label": "Fig. 1", "title_zh": "t", "note_zh": ""}
        for pairs in ([pair], [pair], []):     # added, added again, taken away
            (ref / "refined.json").write_text(json.dumps({"pairs": pairs}))
            if not pairs:
                shutil.rmtree(ref / "code")
            self.assertEqual(collect_refined.package(root, root / "paper", "PKGKEY01"), "ok")
            with zipfile.ZipFile(root / "PKGKEY01.zip") as z:
                names, readme = z.namelist(), z.read("PKGKEY01_repro/README.md").decode()
            self.assertEqual(collect_refined.pc.verify_zip(root / "PKGKEY01.zip", "PKGKEY01_repro"), [])
            self.assertEqual("PKGKEY01_repro/refined/code/run.py" in names, bool(pairs))
            self.assertFalse([x for x in names if ".cache" in x])
            self.assertEqual(readme.count("逐图复现"), len(pairs))

    def test_withdrawn_paper_is_nowhere(self):
        root = Path(tempfile.mkdtemp(prefix="ai4r_refined_"))
        self.addCleanup(shutil.rmtree, root, True)
        for k in ("KEEPKEY1", "GONEKEY1"):
            (root / "papers" / k).mkdir(parents=True)
            (root / "papers" / k / "status.json").write_text("{}")
        (root / "curation_v2").mkdir()
        (root / "curation_v2/withdrawn.json").write_text(json.dumps({"GONEKEY1": "withdrawn"}))
        st = next(c for c in vars(server_mod).values() if isinstance(c, type) and hasattr(c, "pdir") and hasattr(c, "keys"))
        s = st.__new__(st)
        s.papers_dir, s.v2 = root / "papers", v2data.V2Index(root)
        self.assertEqual(s.keys(), ["KEEPKEY1"])
        with self.assertRaises(server_mod.ApiError):
            s.pdir("GONEKEY1")
        self.assertTrue(s.pdir("KEEPKEY1").is_dir())

    def paper(self, state="done"):
        """A batch root with one paper, its server folder with two accepted charts, and a verdict for both."""
        from PIL import Image
        root = Path(tempfile.mkdtemp(prefix="ai4r_refined_"))
        self.addCleanup(shutil.rmtree, root, True)
        src, dst = root / "raw/K1", root / "papers/K1"
        for d in ("code", "best/figures", "figures", "paper/images"):
            (src / d).mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "code/run.py").write_text("print(1)\n")
        (src / "code/net.cpp").write_text("int x;\n")
        best = {}
        for i in "ab":
            for f in (f"best/figures/{i}.png", f"figures/{i}.png", f"paper/images/o{i}.png"):
                Image.new("RGB", (40, 30), "white").save(src / f)
            for f in (f"best/figures/{i}.csv", f"figures/{i}.csv"):
                (src / f).write_text("x,y\n1,2\n")
            best[f"paper/images/o{i}.png"] = {"pass": True, "round": 1, "judge": {"layout": 9}, "map": {
                "id": i, "repro": f"figures/{i}.png", "data": f"figures/{i}.csv", "orig_label": f"Fig. {i}", "deviation_zh": ["甲", "乙"]}}
        (src / "best/best.json").write_text(json.dumps(best))
        (src / "refine_status.json").write_text(json.dumps({"state": state}))
        (root / "curation_v2/provenance").mkdir(parents=True)
        self.judge(root, src, a="simulation", b="calibrated")
        return root, src, dst

    def judge(self, root, src, **verdict):
        maps = {v["map"]["id"]: v["map"] for v in audit.best(src).values()}
        (root / "curation_v2/provenance/K1.json").write_text(json.dumps({"code": audit.code_sha(src), "charts": [
            {"id": i, "verdict": v, "free": 0, "data": audit.data_sha(src, maps[i])} for i, v in verdict.items()]}))

    def ids(self, dst):
        f = dst / "refined/refined.json"
        return [p["id"] for p in json.loads(f.read_text())["pairs"]] if f.is_file() else None

    def test_verdict_holds_for_the_judged_code_only(self):
        root, src, dst = self.paper()
        self.assertEqual(collect_refined.collect(src, dst), 2)
        pair = json.loads((dst / "refined/refined.json").read_text())["pairs"][0]
        self.assertEqual((pair["note_zh"], pair["size"], pair["orig_size"]), ("甲；乙", [40, 30], [40, 30]))
        self.assertTrue((dst / "refined/code/net.cpp").is_file())
        (src / "code/checks.py").write_text("# added by the evaluation step\n")
        self.assertEqual(len(audit.verdicts(root / "curation_v2/provenance/K1.json", src)), 2)
        (src / "code/run.py").write_text("print(2)\n")  # the code was changed after the audit
        self.assertEqual(audit.verdicts(root / "curation_v2/provenance/K1.json", src), {})
        self.assertIsNone(collect_refined.collect(src, dst))
        self.assertEqual(self.ids(dst), ["a", "b"])  # the version that was judged stays

    def test_rejected_chart_is_taken_away(self):
        for state in ("running", "done"):
            root, src, dst = self.paper()
            collect_refined.collect(src, dst)
            (src / "refine_status.json").write_text(json.dumps({"state": state}))
            self.judge(root, src, a="traced", b="simulation")
            if state == "done":
                (src / "code/run.py").write_text("print(3)\n")
            self.assertEqual(collect_refined.collect(src, dst), 0)
            self.assertEqual(self.ids(dst), ["b"])
            self.assertEqual(json.loads((dst / "refined/refined.json").read_text())["n"], 1)
            self.assertFalse((dst / "refined/figures/a.png").exists() or (dst / "refined/figures/a.csv").exists())
            self.judge(root, src, a="traced", b="traced")
            self.assertEqual(collect_refined.collect(src, dst), 0)
            self.assertIsNone(self.ids(dst))

    def test_chart_can_be_left_out_by_hand(self):
        root, src, dst = self.paper()
        (root / "curation_v2/crops.json").write_text(json.dumps({"K1": {"oa.png": False, "ob.png": [0, 0, 20, 30]}}))
        self.assertEqual(collect_refined.collect(src, dst), 1)
        self.assertEqual(self.ids(dst), ["b"])
        self.assertEqual(json.loads((dst / "refined/refined.json").read_text())["pairs"][0]["orig_size"], [20, 30])

    def test_lost_verdict_file_changes_nothing(self):
        root, src, dst = self.paper()
        collect_refined.collect(src, dst)
        (root / "curation_v2/provenance/K1.json").write_text("{")
        self.assertIsNone(collect_refined.collect(src, dst))
        self.assertEqual(self.ids(dst), ["a", "b"])

    def test_count_of_tuned_numbers(self):
        for free, ok in ((0, True), (audit.MAX_FREE, True), (audit.MAX_FREE + 1, False), (None, False), ("3", False), (True, False), (-1, False)):
            self.assertEqual(audit.shown({"verdict": "calibrated", "free": free}), ok, free)


class CompressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["AI4R_WEB_QUIET"] = "1"
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_gzip_"))
        root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(root)], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        cfg = cls.tmp / "config.json"
        cfg.write_text(json.dumps({"compute": {"mode": "dry"}}))
        cls.srv = server_mod.make_server(str(root), 0, "127.0.0.1", str(cfg))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get(self, path, enc=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(method, path, headers={"Accept-Encoding": enc} if enc else {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def test_same_content_compressed(self):
        for path in ("/v2/app.js", "/api/v2/papers"):
            plain, a = self.get(path)
            packed, b = self.get(path, "gzip, deflate, br")
            self.assertEqual((plain.status, packed.status), (200, 200), path)
            self.assertIsNone(plain.getheader("Content-Encoding"))
            self.assertEqual(packed.getheader("Vary"), "Accept-Encoding")
            if packed.getheader("Content-Encoding") == "gzip":
                self.assertEqual(int(packed.getheader("Content-Length")), len(b))
                b = gzip.decompress(b)
            self.assertEqual(json.loads(a) if path.startswith("/api") else a, json.loads(b) if path.startswith("/api") else b)
        self.assertEqual(self.get("/v2/app.js", "gzip")[0].getheader("Content-Encoding"), "gzip")

    def test_negotiation(self):
        for h, ok in (("gzip", True), ("GZIP, identity;q=0", True), ("br, gzip;q=0.5", True), ("*", True), ("gzip;Q=0", False),
                      ("gzip;q=0.0, *", False), ("foo-gzip", False), ("identity", False), ("", False), (None, False), ("gzip;q=x", False)):
            self.assertEqual(server_mod.takes_gzip(h), ok, h)

    def test_not_compressed(self):
        self.assertIsNone(self.get("/v2/app.js", "gzip;q=0")[0].getheader("Content-Encoding"))
        self.assertIsNone(self.get("/api/config", "gzip")[0].getheader("Content-Encoding"))  # private views stay plain
        r, body = self.get("/v2/app.js", "gzip", "HEAD")
        self.assertEqual((r.status, body), (200, b""))


if __name__ == "__main__":
    unittest.main()
