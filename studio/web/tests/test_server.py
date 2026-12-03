"""AI4R Studio server tests (stdlib unittest).

    python -m unittest studio.web.tests.test_server -v      (from the worktree root)

Generates fixtures into a temp dir, starts the server on a free port in dry mode, and checks every
API route, the /files allow-list (path traversal, src/ and blind copies refused), uploads and retry.
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import uuid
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


class StudioServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_web_test_"))
        cls.root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(cls.root)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        cls.cfg = cls.tmp / "config.json"
        cls.cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}}))
        cls.port = free_port()
        env = dict(os.environ, AI4R_WEB_QUIET="1")
        # symlink escape planted in a figures dir (rsync uses --no-links, the server must refuse it anyway)
        link = cls.root / "papers" / "liu2016_barry" / "rounds" / "A2" / "figures" / "leak.png"
        try:
            link.symlink_to("../../../src/paper.md")
        except OSError:
            pass
        cls.log = open(cls.tmp / "server.log", "wb")
        cls.proc = subprocess.Popen([sys.executable, "-m", "studio.web.server", "--root", str(cls.root), "--port", str(cls.port),
                                     "--config", str(cls.cfg)], cwd=str(REPO), env=env, stdout=subprocess.DEVNULL, stderr=cls.log)
        for _ in range(100):
            try:
                if cls.get("/api/health")[0] == 200:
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

    # ---- helpers ----------------------------------------------------------------------------
    @classmethod
    def req(cls, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        hdrs = dict(headers or {})
        c.putrequest(method, path, skip_accept_encoding=True, skip_host="Host" in hdrs)  # raw path, no normalisation
        if body is not None:
            hdrs["Content-Length"] = str(len(body))
        for k, v in hdrs.items():
            c.putheader(k, v)
        c.endheaders()
        if body is not None:
            c.send(body)
        r = c.getresponse()
        data = r.read()
        out = (r.status, data, dict(r.getheaders()))
        c.close()
        return out

    @classmethod
    def get(cls, path):
        return cls.req("GET", path)

    def get_json(self, path, code=200):
        st, data, h = self.get(path)
        self.assertEqual(st, code, f"{path}: {data[:300]}")
        self.assertIn("application/json", h.get("Content-Type", ""))
        return json.loads(data.decode("utf-8"))

    # ---- routes -----------------------------------------------------------------------------
    def test_health_and_config(self):
        h = self.get_json("/api/health")
        self.assertTrue(h["ok"])
        self.assertEqual(h["compute_mode"], "dry")
        c = self.get_json("/api/config")
        self.assertTrue(any(m["provider"] == "codex" for m in c["models"]))
        self.assertTrue(any(not m["configured"] for m in c["models"]))

    def test_overview(self):
        o = self.get_json("/api/overview")
        self.assertEqual(o["total"], 14)
        self.assertEqual(o["counts"]["reproduced"], 4)
        self.assertEqual(o["counts"]["skipped"], 1)
        self.assertEqual(o["counts"]["error"], 2)  # prep failure + mid-tier crash: not in the denominator
        self.assertEqual(o["attempted"], 6)
        self.assertEqual(o["tiers"], {"A": 2, "B": 1, "C": 1})
        self.assertAlmostEqual(o["pass_rate"], 4 / 6)
        self.assertEqual(o["ies134"]["applicable"]["adapted"], 2)
        self.assertEqual(o["ies134"]["verdicts"]["disadvantage"], 1)
        self.assertGreater(o["tokens"], 0)
        self.assertTrue(o["demo"])
        self.assertTrue(o["activity"])
        self.assertIn("no-cache", self.get("/api/overview")[2].get("Cache-Control", ""))

    def test_papers_list(self):
        cards = self.get_json("/api/papers")
        by = {c["key"]: c for c in cards}
        self.assertEqual(by["liu2016_barry"]["label_zh"], "盲复现成功")
        self.assertEqual(by["sun2020_rapid"]["label_zh"], "参考目标后复现")
        self.assertEqual(by["boghetti2024_pydhn"]["label_zh"], "补充条件后复现")
        self.assertEqual(by["huang2019_vsi"]["final"], "partial")
        self.assertEqual(by["2LANHA6N"]["final"], "failed")
        self.assertEqual(by["yang2024_cfd"]["final"], "skipped")
        self.assertEqual(by["zeng2016_bidirectional"]["final"], "running")
        self.assertEqual(by["gao2021_sequence"]["final"], "queued")
        self.assertEqual(by["demo_prep_failed"]["final"], "error")
        self.assertEqual(by["demo_error_midtier"]["final"], "error")
        self.assertIn("KeyError", by["demo_error_midtier"]["error"])
        self.assertEqual(by["demo_reset_stale"]["final"], "queued")
        self.assertIsNone(by["demo_reset_stale"]["best"])  # the live status wins over the stale summary
        self.assertEqual(by["demo_reset_stale"]["claims"]["n"], 0)
        self.assertIsNone(by["demo_placeholder"]["updated"])  # placeholder summaries do not count as updates
        self.assertFalse(by["demo_placeholder"]["has_summary"])
        self.assertEqual(len(by["liu2016_barry"]["pipeline"]), 8)
        self.assertEqual(by["zeng2016_bidirectional"]["pipeline"][3]["s"], "running")
        self.assertTrue(by["liu2016_barry"]["figure"].startswith("rounds/"))
        for c in cards:
            self.assertNotIn("paper.md", json.dumps(c))

    def test_paper_detail(self):
        d = self.get_json("/api/papers/liu2016_barry")
        for k in ("meta", "best", "targets", "claims", "history", "ies134", "reports", "audit", "pipeline", "final"):
            self.assertIn(k, d)
        self.assertEqual(d["ies134"]["applicable"], "adapted")
        self.assertTrue(d["ies134"]["adaptations"])
        self.assertTrue(d["reports"]["ADAPTATION.md"])
        self.assertNotIn("MUST NEVER BE SERVED", json.dumps(d, ensure_ascii=False))
        live = self.get_json("/api/papers/zeng2016_bidirectional")
        self.assertTrue(live["partial_view"])
        self.assertTrue(live["targets"])
        vsi = self.get_json("/api/papers/huang2019_vsi")
        self.assertTrue(vsi["audit"]["hardcode_hits"])
        # live status newer than summary.json: progress fields from status, paper fields kept from the old summary
        rs = self.get_json("/api/papers/demo_reset_stale")
        self.assertEqual(rs["history"], [])
        self.assertEqual(rs["targets"], [])
        self.assertEqual(rs["figures"], [])
        self.assertTrue(rs["paper"]["summary_zh"])
        self.assertEqual(rs["paper"]["feasibility"]["solver_needs"], ["none"])  # string normalised to a list
        self.assertNotIn("brief.md", rs["reports"])  # the agent brief is internal, also on the v1 route
        self.assertEqual(rs["notes"], [])
        err = self.get_json("/api/papers/demo_error_midtier")
        self.assertEqual(err["final"], "error")
        self.assertTrue(err["live"]["error"].startswith("KeyError"))

    def test_ies_shapes(self):
        """Real ies134_results.json shapes reach the client unchanged (dict iterations, null-heavy max_err, extra
        method keys, original_base case); list fields are always lists."""
        d = self.get_json("/api/papers/liu2016_barry")
        cases = d["ies134"]["cases"]
        self.assertEqual(list(cases)[0], "original_base")
        self.assertIsInstance(cases["base"]["iescore_newton"]["iterations"], dict)
        self.assertTrue(any(v is None for v in cases["base"]["proposed"]["max_err"].values()))
        self.assertEqual(cases["original_base"]["proposed"]["status"], "failed_as_is")
        vsi = self.get_json("/api/papers/huang2019_vsi")
        self.assertIn("plain_simultaneous_newton", vsi["ies134"]["cases"]["base"])
        for k in ("strengths_zh", "weaknesses_zh", "adaptations", "carriers"):
            self.assertIsInstance(d["ies134"][k], list)

    def test_compare(self):
        rows = self.get_json("/api/compare")
        keys = {r["key"] for r in rows}
        self.assertIn("sun2020_rapid", keys)
        self.assertNotIn("gao2021_sequence", keys)
        sun = next(r for r in rows if r["key"] == "sun2020_rapid")
        self.assertEqual(sun["ies134"]["verdict"], "advantage")
        self.assertGreater(sun["ies134"]["speedup_vs_newton"], 1)
        self.assertTrue(all("verdict" in c for c in sun["claims"]))
        self.assertNotIn("demo_reset_stale", keys)

    def test_unknown_routes(self):
        e = self.get_json("/api/papers/does_not_exist", 404)
        self.assertIn("error", e)
        self.get_json("/api/nope", 404)
        self.get_json("/api/jobs/zzzzzz", 404)
        self.get_json("/api/papers/..%2F..%2Fetc", 404)
        st, data, _ = self.req("DELETE", "/api/papers")
        self.assertEqual(st, 405)
        st, data, h = self.req("OPTIONS", "/api/jobs")
        self.assertEqual(st, 405)
        self.assertIn("application/json", h.get("Content-Type", ""))

    # ---- files ------------------------------------------------------------------------------
    def test_files_allowed(self):
        st, data, h = self.get("/files/liu2016_barry/rounds/A2/figures/convergence.png")
        self.assertEqual(st, 200)
        self.assertEqual(h["Content-Type"], "image/png")
        self.assertIn("sandbox", h.get("Content-Security-Policy", ""))
        self.assertTrue(data.startswith(b"\x89PNG"))
        st, _, h = self.get("/files/liu2016_barry/rounds/A2/REPORT.md")
        self.assertTrue(h["Content-Type"].startswith("text/plain"))
        for p in ("/files/liu2016_barry/rounds/A2/figures/convergence.csv", "/files/liu2016_barry/rounds/A2/REPORT.md",
                  "/files/liu2016_barry/rounds/A2/ASSUMPTIONS.md", "/files/liu2016_barry/ies134/ADAPTATION.md",
                  "/files/liu2016_barry/ies134/REPORT_IES134.md", "/files/sun2020_rapid/ies134/figures/error_map.png"):
            self.assertEqual(self.get(p)[0], 200, p)

    def test_files_refused(self):
        bad = [
            "/files/liu2016_barry/../src/paper.md", "/files/liu2016_barry/src/paper.md", "/files/liu2016_barry/src/meta.json",
            "/files/liu2016_barry/rounds/../src/paper.md", "/files/liu2016_barry/rounds/A2/figures/../../../src/paper.md",
            "/files/liu2016_barry/%2e%2e/src/paper.md", "/files/liu2016_barry/rounds%2F..%2F..%2Fsrc%2Fpaper.md",
            "/files/liu2016_barry//etc/passwd", "/files/liu2016_barry/%2Fetc%2Fpasswd", "/files/../../etc/passwd",
            "/files/liu2016_barry/ies134/paper/paper.md", "/files/liu2016_barry/rounds/A2/prompt.md",
            "/files/liu2016_barry/rounds/A2/codex.jsonl", "/files/liu2016_barry/rounds/A2/score.json",
            "/files/liu2016_barry/work/brief.md", "/files/liu2016_barry/status.json", "/files/x/../liu2016_barry/src/paper.md",
            "/files/liu2016_barry/" + urllib.parse.quote(str(self.root / "papers/liu2016_barry/src/paper.md")),
            "/files/liu2016_barry/rounds/A2/figures/leak.png",  # symlink to src/paper.md
        ]
        for p in bad:
            st, data, _ = self.get(p)
            self.assertEqual(st, 404, p)
            self.assertNotIn(b"MUST NEVER BE SERVED", data, p)

    def test_static(self):
        st, data, h = self.get("/")
        self.assertEqual(st, 200)
        self.assertIn(b"Paper-to-Engineering", data)
        self.assertIn("text/html", h["Content-Type"])
        self.assertEqual(self.get("/v2/app.js")[0], 200)   # the site lives under /v2/; / redirects there
        self.assertEqual(self.get("/v2/app.css")[0], 200)
        self.assertIn(b"Paper-to-Engineering", self.get("/v2/")[1])
        self.assertNotIn(b"vtoggle", self.get("/v2/")[1])       # the old view and its switch were removed
        self.assertEqual(self.get("/v1/app.js")[0], 404)
        self.assertEqual(self.get("/../server.py")[0], 404)
        self.assertEqual(self.get("/%2e%2e/server.py")[0], 404)
        self.assertNotIn(b"cdn", self.get("/")[1].lower())

    # ---- jobs -------------------------------------------------------------------------------
    def wait_job(self, jid, states=("done", "failed"), timeout=20):
        t0 = time.time()
        while time.time() - t0 < timeout:
            j = self.get_json(f"/api/jobs/{jid}")
            if j["state"] in states:
                return j
            time.sleep(0.3)
        self.fail(f"job {jid} stuck: {j}")

    def test_upload_multipart(self):
        b = "----ai4r" + uuid.uuid4().hex
        pdf = b"%PDF-1.4\n% test\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
        parts = [
            f"--{b}\r\nContent-Disposition: form-data; name=\"prompt\"\r\n\r\n复现表 3 并与牛顿法比较\r\n".encode(),
            f"--{b}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\ngpt-6.1-sol\r\n".encode(),
            f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test paper.pdf\"\r\nContent-Type: application/pdf\r\n\r\n".encode() + pdf + b"\r\n",
            f"--{b}--\r\n".encode(),
        ]
        st, data, _ = self.req("POST", "/api/jobs", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait_job(jid)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual([s["state"] for s in j["steps"]], ["done"] * 4)
        self.assertEqual(j["prompt"], "复现表 3 并与牛顿法比较")
        up = self.root / "uploads" / jid
        self.assertEqual((up / "paper.pdf").read_bytes(), pdf)
        self.assertTrue((self.root / "papers" / f"up_{jid}" / "src" / "READY").exists())
        meta = json.loads((self.root / "papers" / f"up_{jid}" / "src" / "meta.json").read_text())
        self.assertTrue(meta["user_upload"] and meta["force"])
        self.assertEqual((self.root / "papers" / f"up_{jid}" / "src" / "user_prompt.txt").read_text(encoding="utf-8"), "复现表 3 并与牛顿法比较")
        self.assertEqual(len(j["pipeline"]), 9)
        self.assertTrue(any(x["id"] == jid for x in self.get_json("/api/jobs")))
        # the staged paper shows up as queued, flagged dry, and is not counted in the KPIs
        cards = {c["key"]: c for c in self.get_json("/api/papers")}
        self.assertEqual(cards[f"up_{jid}"]["final"], "queued")
        self.assertTrue(cards[f"up_{jid}"]["meta"]["dry"])
        self.assertEqual(self.get_json("/api/overview")["total"], 14)
        # a finished job cannot be "retried"
        st, _, _ = self.req("POST", f"/api/jobs/{jid}/retry", b"")
        self.assertEqual(st, 409)

    def test_upload_raw_markdown(self):
        md = "# Rapid heat flow method for district heating networks\n\nSome text 2021.\n".encode()
        st, data, _ = self.req("POST", "/api/jobs", md, {"X-Filename": urllib.parse.quote("heat paper.md"),
                                                          "X-Prompt": urllib.parse.quote("复现热网温度"), "Content-Type": "application/octet-stream"})
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait_job(jid)
        self.assertEqual(j["state"], "done")
        meta = json.loads((self.root / "papers" / f"up_{jid}" / "src" / "meta.json").read_text())
        self.assertEqual(meta["title"], "Rapid heat flow method for district heating networks")
        self.assertEqual(meta["year"], "2021")
        self.assertEqual(meta["rounds"], {"A": 2, "B": 2, "C": 1, "Cb": 1})  # defaults when not given

    def test_upload_custom_rounds(self):
        md = "# Some energy flow paper\n\ntext\n".encode()
        st, data, _ = self.req("POST", "/api/jobs", md, {"X-Filename": "p.md", "X-Rounds": urllib.parse.quote('{"A":3,"B":1,"C":0,"Cb":0}'),
                                                          "Content-Type": "application/octet-stream"})
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait_job(jid)
        self.assertEqual(j["rounds"], {"A": 3, "B": 1, "C": 0, "Cb": 0})
        meta = json.loads((self.root / "papers" / f"up_{jid}" / "src" / "meta.json").read_text())
        self.assertEqual(meta["rounds"], {"A": 3, "B": 1, "C": 0, "Cb": 0})
        for bad in ('{"A":9}', '{"A":0,"B":0,"C":0}', 'nope'):
            st, data, _ = self.req("POST", "/api/jobs", md, {"X-Filename": "p.md", "X-Rounds": urllib.parse.quote(bad),
                                                              "Content-Type": "application/octet-stream"})
            self.assertEqual(st, 400, bad)

    def multipart(self, files, fields=None):
        b = "----ai4r" + uuid.uuid4().hex
        parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in (fields or {}).items()]
        for name, data in files:
            parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        return self.req("POST", "/api/jobs", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})

    @staticmethod
    def zipbytes(members, links=()):
        import io, zipfile
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as z:
            for n, d in members.items():
                z.writestr(n, d)
            for n, target in links:
                zi = zipfile.ZipInfo(n)
                zi.external_attr = (0o120777 << 16)
                z.writestr(zi, target)
        return bio.getvalue()

    def test_upload_paper_with_data_and_archive(self):
        pdf = b"%PDF-1.4\n% main\n%%EOF\n"
        supp = b"%PDF-1.4\n% supporting information\n%%EOF\n"
        z = self.zipbytes({"case/network.csv": b"from,to,r\n1,2,0.01\n", "case/README.txt": b"case data", "../evil.txt": b"x",
                           "__MACOSX/._junk": b"x", "tool.exe": b"MZ"}, links=[("case/link.csv", "/etc/passwd")])
        st, data, _ = self.multipart([("Supplementary_SI.pdf", supp), ("paper.pdf", pdf), ("loads.xlsx", b"PK fake xlsx"),
                                      ("case_data.zip", z), ("model/run.m", b"disp(1)")],
                                     {"prompt": "复现并使用附带数据", "main": "1"})
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait_job(jid)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(j["filename"], "paper.pdf")
        roles = {f["name"]: f["role"] for f in j["files"]}
        self.assertEqual(roles["paper.pdf"], "paper")
        self.assertEqual(roles["Supplementary_SI.pdf"], "supplement")
        self.assertEqual(j["supplied"]["n_files"], 5)  # SI pdf, xlsx, 2 from the zip, run.m; nothing unsafe
        src = self.root / "papers" / f"up_{jid}" / "src"
        sup = src / "supplied"
        self.assertTrue((sup / "case_data" / "case" / "network.csv").is_file())
        self.assertTrue((sup / "model" / "run.m").is_file())
        self.assertTrue((sup / "loads.xlsx").is_file())
        self.assertFalse((sup / "case_data" / "case" / "link.csv").exists())
        self.assertFalse(any(p.name in ("evil.txt", "tool.exe", "._junk") for p in sup.rglob("*")))
        self.assertFalse((self.root / "uploads" / jid / "evil.txt").exists() or (self.root / "uploads" / "evil.txt").exists())
        man = json.loads((sup / "MANIFEST.json").read_text())
        self.assertEqual({x["why"] for x in man["skipped"]} >= {"符号链接"}, True)
        # the supplementary PDF was parsed too (dry MinerU writes a stub)
        self.assertTrue((sup / "Supplementary_SI_mineru" / "markdown.md").is_file())
        meta = json.loads((src / "meta.json").read_text())
        self.assertEqual(meta["supplied"]["n_files"], 5)
        # supplied files are private: never served
        st, _, _ = self.req("GET", f"/files/up_{jid}/src/supplied/loads.xlsx")
        self.assertEqual(st, 404)

    def test_upload_archive_only_and_docx(self):
        pdf = b"%PDF-1.4\n% inside\n%%EOF\n"
        z = self.zipbytes({"pkg/Appendix.pdf": b"%PDF-1.4 a", "pkg/main_paper.pdf": pdf + b" " * 200, "pkg/data/gas.csv": b"a,b\n"})
        st, data, _ = self.multipart([("bundle.zip", z)])
        self.assertEqual(st, 201, data)
        j = self.wait_job(json.loads(data)["job_id"])
        self.assertEqual(j["state"], "done", j)
        self.assertEqual(j["filename"], "main_paper.pdf")
        self.assertEqual(j["paper_from"], "bundle.zip")
        # a Word manuscript as the paper
        import io, zipfile
        W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        doc = (f'<w:document {W}><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Fast heat flow for district heating</w:t></w:r></w:p>'
               '<w:p><w:r><w:t>Body text 2020.</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>pipe</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>L</w:t></w:r></w:p></w:tc></w:tr>'
               '<w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>400</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as zz:
            zz.writestr("word/document.xml", doc)
        st, data, _ = self.multipart([("manuscript.docx", bio.getvalue()), ("pipes.csv", b"id,L\n1,400\n")])
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait_job(jid)
        self.assertEqual(j["state"], "done", j)
        md = (self.root / "papers" / f"up_{jid}" / "src" / "paper.md").read_text()
        self.assertIn("# Fast heat flow for district heating", md)
        self.assertIn("| 1 | 400 |", md)
        self.assertEqual(j["title"], "Fast heat flow for district heating")

    def test_upload_multi_rejections(self):
        st, data, _ = self.multipart([("data.csv", b"a,b\n")])  # no paper
        self.assertEqual(st, 400)
        self.assertIn("论文正文", json.loads(data)["error"])
        st, data, _ = self.multipart([("paper.pdf", b"%PDF-1.4 x"), ("virus.exe", b"MZ")])
        self.assertEqual(st, 400)
        st, data, _ = self.multipart([("paper.pdf", b"%PDF-1.4 x"), ("broken.zip", b"PK\x03\x04 not a zip")])
        self.assertEqual(st, 400)
        self.assertIn("无法解压", json.loads(data)["error"])
        st, data, _ = self.multipart([("paper.pdf", b"%PDF-1.4 x"), ("d.csv", b"1")], {"main": "1"})  # csv cannot be the paper
        self.assertEqual(st, 400)
        before = set(os.listdir(self.root / "uploads"))
        st, data, _ = self.multipart([("paper.pdf", b"%PDF-1.4 x"), ("broken.tgz", b"\x1f\x8b garbage")])
        self.assertEqual(st, 400)
        self.assertEqual(set(os.listdir(self.root / "uploads")), before)  # no half-created job left behind

    def test_supp_links_api(self):
        reg = {"built": "2026-11-13 10:00", "papers": [
            {"key": "liu2016_barry", "would_unblock": True, "summary_zh": "热网数据见引用文献", "judged": True,
             "leads": [{"kind": "repository", "url": "https://zenodo.org/record/1", "what_zh": "管网数据", "http": 200},
                       {"kind": "other", "url": "javascript:alert(1)", "what_zh": "坏链接"},
                       {"kind": "cited_source", "ref": "[12] Some paper", "what_zh": "算例"}]},
            {"key": "../etc", "leads": [{"kind": "other", "url": "https://x"}]}]}
        (self.root / "supp_links.json").write_text(json.dumps(reg, ensure_ascii=False))
        try:
            v = self.get_json("/api/supp-links")
            self.assertEqual(v["n_papers"], 1)
            self.assertEqual(v["n_leads"], 3)
            self.assertEqual(v["n_links"], 1)
            leads = v["papers"][0]["leads"]
            self.assertNotIn("url", leads[1])  # only http(s) links survive
            d = self.get_json("/api/papers/liu2016_barry")
            self.assertTrue(d["supp_leads"]["would_unblock"])
            card = {c["key"]: c for c in self.get_json("/api/papers")}["liu2016_barry"]
            self.assertEqual(card["supp"], {"n": 3, "unblock": True})
        finally:
            (self.root / "supp_links.json").unlink()

    def test_upload_rejections(self):
        st, data, _ = self.req("POST", "/api/jobs", b"MZ\x90\x00", {"X-Filename": "x.exe"})
        self.assertEqual(st, 400)
        st, data, _ = self.req("POST", "/api/jobs", b"not a pdf", {"X-Filename": "x.pdf"})
        self.assertEqual(st, 400)
        st, data, _ = self.req("POST", "/api/jobs", b"%PDF-1.4 x", {"X-Filename": "x.pdf", "X-Model": "kimi-k3"})
        self.assertEqual(st, 400)
        self.assertIn("API", json.loads(data)["error"])
        st, data, _ = self.req("POST", "/api/jobs", b"", {"X-Filename": "x.pdf"})
        self.assertEqual(st, 400)
        # NUL / control characters in the filename cannot change the file type
        st, data, _ = self.req("POST", "/api/jobs", b"%PDF-1.4 x", {"X-Filename": "x.PDF%00.md"})
        self.assertEqual(st, 400)

    def test_bad_requests(self):
        st, data, h = self.req("POST", "/api/jobs", None, {"Content-Length": "abc", "X-Filename": "x.pdf"})
        self.assertEqual(st, 400)
        self.assertIn("application/json", h.get("Content-Type", ""))
        # a body larger than the limit: JSON 413 and the connection is closed, not reset mid-stream
        st, data, h = self.req("POST", "/api/jobs", None, {"Content-Length": str(500 * 1048576), "X-Filename": "x.pdf"})
        self.assertEqual(st, 413)
        self.assertEqual(h.get("Connection", "").lower(), "close")

    def test_csrf_and_host(self):
        st, data, _ = self.req("POST", "/api/jobs", b"%PDF-1.4 x", {"X-Filename": "x.pdf", "Origin": "https://evil.example",
                                                                     "Content-Type": "text/plain"})
        self.assertEqual(st, 403)
        st, _, _ = self.req("POST", "/api/jobs/1112101544c3d4/retry", b"", {"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, _, _ = self.req("POST", "/api/jobs", b"%PDF-1.4 x", {"X-Filename": "x.pdf", "Host": "evil.example"})
        self.assertEqual(st, 403)
        # same-origin POST from the page itself is accepted
        st, data, _ = self.req("POST", "/api/jobs", b"%PDF-1.4 same origin", {"X-Filename": "same.pdf",
                                                                             "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(st, 201, data)
        self.wait_job(json.loads(data)["job_id"])

    def test_retry_failed_job(self):
        jid = "1112101544c3d4"  # fixture job that failed at parse
        j = self.get_json(f"/api/jobs/{jid}")
        self.assertEqual(j["state"], "failed")
        self.assertTrue(j["hint"])
        st, data, _ = self.req("POST", f"/api/jobs/{jid}/retry", b"")
        self.assertEqual(st, 200, data)
        self.assertEqual(json.loads(data)["from_step"], "parse")
        j = self.wait_job(jid)
        self.assertEqual(j["state"], "done")
        st, _, _ = self.req("POST", "/api/jobs/nojob99/retry", b"")
        self.assertEqual(st, 404)


class HelperTest(unittest.TestCase):
    """Offline checks of the sync rules and the remote dispatch command."""

    def test_rsync_rules(self):
        rsync = shutil.which("rsync")
        if not rsync:
            self.skipTest("rsync not installed")
        sys.path.insert(0, str(WEB))
        import common  # noqa: E402
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_rsync_"))
        try:
            src = tmp / "remote"
            p = src / "papers" / "k1"
            files = {
                "status.json": True, "summary.json": True, "src/meta.json": True, "rounds/A1/figures/a.png": True,
                "rounds/A1/score.json": True, "rounds/A1/REPORT.md": True, "ies134/ies134_results.json": True,
                "ies134/figures/b.png": True, "ies134/REPORT_IES134.md": True, "notes/n.md": True,
                "src/paper.md": False, "src/images/x.png": False, "work/brief.md": False, "work/code/run.py": False,
                "rounds/A1/prompt.md": False, "rounds/A1/codex.jsonl": False, "ies134/paper/paper.md": False,
                "ies134/kit/k.py": False, "rounds/A1/results.json": False,
            }
            for f in files:
                (p / f).parent.mkdir(parents=True, exist_ok=True)
                (p / f).write_text("x")
            (p / "rounds" / "A1" / "figures" / "leak.png").symlink_to("../../../src/paper.md")
            dest = tmp / "mirror"
            r = subprocess.run([rsync, "-a", "--prune-empty-dirs", *common.RSYNC_SAFE, *common.rsync_filter_args("papers/*"),
                                str(src) + "/", str(dest) + "/"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for f, want in files.items():
                self.assertEqual((dest / "papers" / "k1" / f).exists(), want, f)
            self.assertFalse((dest / "papers" / "k1" / "rounds" / "A1" / "figures" / "leak.png").is_symlink())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_dispatch_returns_at_once(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash not installed")
        sys.path.insert(0, str(WEB))
        import jobrunner  # noqa: E402
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_dispatch_"))
        try:
            py = tmp / "fakepy"
            py.write_text("#!/bin/sh\nsleep 6\n")
            py.chmod(0o755)
            cmd = jobrunner.dispatch_command(str(py), str(tmp / "orch.py"), str(tmp), "k1", {"AI4R_EFFORT_CODE": "medium"}, str(tmp / "runner.log"))
            t0 = time.time()
            r = subprocess.run([bash, "-c", cmd], capture_output=True, text=True, timeout=20)
            self.assertLess(time.time() - t0, 2.0, "dispatch command must not wait for the orchestrator")
            self.assertRegex(r.stdout, r"started \d+")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_track_stops_on_orchestrator_error(self):
        sys.path.insert(0, str(WEB))
        import common  # noqa: E402
        import jobrunner  # noqa: E402
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_track_"))
        try:
            cfg = common.load_config(str(tmp / "none.json"))
            cfg["compute"].update(mode="local", poll_s=3)
            jobrunner.create_job(tmp, "t1", "p.md", b"# T", "", "", cfg)
            jobrunner.Job(tmp, "t1", cfg).mutate(lambda j: j.update(key="k1"))
            common.jdump(tmp / "papers" / "k1" / "status.json", {"stage": "tier B", "state": "error", "error": "KeyError: 'pipes'\nTraceback"})
            with self.assertRaises(jobrunner.StepError) as cm:
                jobrunner.step_track(jobrunner.Job(tmp, "t1", cfg))
            self.assertIn("KeyError", cm.exception.msg)
            with self.assertRaises(FileExistsError):  # job ids are never reused
                jobrunner.create_job(tmp, "t1", "p.md", b"# T", "", "", cfg)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
