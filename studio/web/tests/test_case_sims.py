"""Engineering-case simulations (仿真验证): the "sim" field of the case APIs and the figure route.

    python -m pytest -q studio/web/tests/test_case_sims.py          (from the worktree root)

1. Every committed simulation under cases/engineering_sims/ passes the server's validation (status, metrics, checks,
   figures that exist) — so the case page never silently loses a section.
2. A server on a fixture root with a fake simulation tree (AI4R_SIM_ROOT) checks:
   GET /api/cases (brief "sim": status + title), GET /api/cases/<id> (full whitelisted "sim"),
   GET /files/_cases/<id>/sim/<name>.png (image/png, cache + CSP headers), and the refusals: unlisted case, file not
   named in results.json, traversal / encoded slashes, non-PNG bytes, symlinks, bad results.json, wrong case id.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
REPO = WEB.parent.parent
sys.path.insert(0, str(REPO))

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sim_results(cid, status="pass", figures=("figures/a.png",), **over):
    r = {"case": cid, "status": status, "title_zh": "示例仿真验证", "system_zh": "33 节点配电网", "method_zh": "牛顿法",
         "baseline_zh": "前推回代", "assumptions_zh": ["负荷按 50%% 缩放", 7, ""],
         "metrics": [{"name_zh": "迭代次数", "value": 4, "unit": "次", "note_zh": "平启动"},
                     {"name_zh": "出力", "value": [0.62, 0.54], "unit": "MW, Mvar", "note_zh": "[P, Q]"},
                     {"name_zh": "比值", "value": "0.75 / 1.00", "unit": "", "note_zh": ""},
                     {"name_zh": "坏值", "value": {"x": 1}, "unit": "", "note_zh": ""},
                     {"name_zh": "布尔", "value": True}],
         "checks": [{"name_zh": "收敛", "ok": True, "detail_zh": "4 次"}, {"name_zh": "坏项", "ok": "yes"}],
         "conclusion_zh": "结论。", "figures": list(figures), "runtime_s": 1.23, "python": "3.9.12",
         "packages": {"numpy": "2.0.2", "bad key!": "1"}, "details": {"secret": "not exported"}}
    r.update(over)
    return r


class RepoSimsValidTest(unittest.TestCase):
    def test_every_committed_sim_validates(self):
        from studio.web import solveapi
        root = REPO / "cases" / "engineering_sims"
        cids = sorted(d.name for d in root.iterdir() if d.is_dir()) if root.is_dir() else []
        self.assertTrue(cids, "no simulations committed")
        for cid in cids:
            s = solveapi._sim_load(cid)
            self.assertIsNotNone(s, cid)
            self.assertIn(s["status"], ("pass", "partial", "fail"), cid)
            self.assertTrue(s["metrics"] and s["checks"] and s["conclusion"] and s["system"] and s["method"], cid)
            self.assertGreaterEqual(len(s["figures"]), 1, cid)
            for f in s["figures"]:
                self.assertTrue((root / cid / "figures" / f["name"]).is_file(), f)
                self.assertTrue(f["caption"], f"{cid}: README has no ![caption](figures/{f['name']})")
            self.assertNotIn("%%", json.dumps(s, ensure_ascii=False), cid)
            for name in ("sim.py", "README.md", "requirements.txt", "results.json"):
                self.assertTrue((root / cid / name).is_file(), f"{cid}/{name}")


class SolvePromptsTest(unittest.TestCase):
    def test_answer_prompts_ask_for_a_verification_simulation_plan(self):
        syn = (REPO / "studio" / "solve" / "prompts" / "synthesize.md").read_text(encoding="utf-8")
        self.assertIn('"verification_sim"', syn)
        self.assertIn("验证仿真方案", syn)
        fol = (REPO / "studio" / "solve" / "prompts" / "followup.md").read_text(encoding="utf-8")
        self.assertIn("verification", fol)


class SimRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="p2e_sim_test_"))
        cls.root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(cls.root)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        cdir = cls.root / "solver" / "cases"
        cdir.mkdir(parents=True, exist_ok=True)
        listed = ["case_sim_ok", "case_sim_partial", "case_sim_badjson", "case_sim_wrongid", "case_sim_link", "case_nosim"]
        (cdir / "featured.json").write_text(json.dumps(listed))
        for i, cid in enumerate(listed + ["case_sim_hidden"]):
            (cdir / f"{cid}.json").write_text(json.dumps({"id": cid, "job": f"sjob{i:04d}", "title": "示例案例", "path": "1", "engine": "Codex"}))
        sims = cls.tmp / "sims"
        cls.sims = sims

        def put(cid, results, figs=("a.png",), data=PNG):
            d = sims / cid
            (d / "figures").mkdir(parents=True)
            (d / "results.json").write_text(json.dumps(results, ensure_ascii=False) if isinstance(results, dict) else results)
            for f in figs:
                (d / "figures" / f).write_bytes(data)
            return d
        put("case_sim_ok", sim_results("case_sim_ok", figures=["figures/a.png", "figures/missing.png", "../x.png", "figures/a.png"]),
            figs=("a.png", "extra.png"))
        (sims / "case_sim_ok" / "figures" / "notpng.png").write_bytes(b"<svg></svg>")
        (sims / "case_sim_ok" / "sim.py").write_text("print(1)\n")
        (sims / "case_sim_ok" / "README.md").write_text("# x\n![收敛过程](figures/a.png)\n![<b>](figures/extra.png)\n", encoding="utf-8")
        put("case_sim_partial", sim_results("case_sim_partial", status="partial", figures=["figures/a.png", "figures/fake.png"]),
            figs=("a.png",))
        (sims / "case_sim_partial" / "figures" / "fake.png").write_bytes(b"not a png at all")
        put("case_sim_badjson", "{not json")
        put("case_sim_wrongid", sim_results("someone_else"))
        put("case_sim_hidden", sim_results("case_sim_hidden"))
        outside = cls.tmp / "outside"
        put("outside_real", sim_results("case_sim_link"))
        try:
            (sims / "case_sim_link").symlink_to(sims / "outside_real", target_is_directory=True)
            (sims / "case_sim_ok" / "figures" / "lnk.png").symlink_to(sims / "case_sim_ok" / "figures" / "a.png")
            cls.have_symlink = True
        except OSError:
            cls.have_symlink = False
        outside.mkdir()
        (outside / "secret.png").write_bytes(PNG)

        cls.cfg = cls.tmp / "config.json"
        cls.cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}}))
        cls.port = free_port()
        env = dict(os.environ, AI4R_WEB_QUIET="1", AI4R_SIM_ROOT=str(sims))
        cls.log = open(cls.tmp / "server.log", "wb")
        cls.proc = subprocess.Popen([sys.executable, "-m", "studio.web.server", "--root", str(cls.root), "--port", str(cls.port),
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
        c.putrequest(method, path, skip_accept_encoding=True)
        c.endheaders()
        r = c.getresponse()
        data = r.read()
        out = (r.status, data, {k.lower(): v for k, v in r.getheaders()})
        c.close()
        return out

    def get_json(self, path):
        st, data, h = self.req("GET", path)
        self.assertEqual(st, 200, f"{path}: {data[:300]}")
        return json.loads(data.decode("utf-8"))

    def assert_404(self, path):
        st, data, _h = self.req("GET", path)
        self.assertEqual(st, 404, f"{path} -> {st}")
        self.assertFalse(data.startswith(b"\x89PNG"), path)

    def test_case_full_sim(self):
        s = self.get_json("/api/cases/case_sim_ok")["sim"]
        self.assertEqual(s["status"], "pass")
        self.assertEqual(s["assumptions"], ["负荷按 50% 缩放"])  # printf-escaped %% fixed, non-strings dropped
        self.assertEqual([m["name"] for m in s["metrics"]], ["迭代次数", "出力", "比值"])  # dict / bool values dropped
        self.assertEqual(s["metrics"][1]["value"], [0.62, 0.54])
        self.assertEqual(s["checks"], [{"name": "收敛", "ok": True, "detail": "4 次"}])
        self.assertEqual(s["figures"], [{"name": "a.png", "url": "/files/_cases/case_sim_ok/sim/a.png", "caption": "收敛过程"}])
        self.assertEqual(s["runtime_s"], 1.2)
        self.assertEqual(s["packages"], {"numpy": "2.0.2"})
        self.assertNotIn("details", s)
        self.assertEqual(set(s), {"status", "title", "system", "method", "baseline", "assumptions", "metrics", "checks",
                                  "conclusion", "figures", "runtime_s", "python", "packages"})

    def test_case_without_or_invalid_sim(self):
        for cid in ("case_nosim", "case_sim_badjson", "case_sim_wrongid", "case_sim_link"):
            self.assertIsNone(self.get_json(f"/api/cases/{cid}")["sim"], cid)

    def test_case_list_brief(self):
        rows = {r["id"]: r for r in self.get_json("/api/cases")}
        self.assertEqual(rows["case_sim_ok"]["sim"], {"status": "pass", "title": "示例仿真验证"})
        self.assertEqual(rows["case_sim_partial"]["sim"]["status"], "partial")
        self.assertIsNone(rows["case_nosim"]["sim"])
        self.assertNotIn("case_sim_hidden", rows)

    def test_figure_served(self):
        st, data, h = self.req("GET", "/files/_cases/case_sim_ok/sim/a.png")
        self.assertEqual(st, 200)
        self.assertEqual(data, PNG)
        self.assertEqual(h["content-type"], "image/png")
        self.assertEqual(h["cache-control"], "public, max-age=120")
        self.assertIn("sandbox", h["content-security-policy"])
        self.assertEqual(h["x-content-type-options"], "nosniff")
        st, data, _h = self.req("HEAD", "/files/_cases/case_sim_ok/sim/a.png")
        self.assertEqual((st, data), (200, b""))

    def test_figure_refusals(self):
        for p in ("/files/_cases/case_sim_ok/sim/extra.png",        # on disk, not named in results.json
                  "/files/_cases/case_sim_ok/sim/missing.png",      # named, not on disk
                  "/files/_cases/case_sim_ok/sim/notpng.png",
                  "/files/_cases/case_sim_partial/sim/fake.png",    # named, but not PNG bytes
                  "/files/_cases/case_sim_ok/sim/lnk.png",
                  "/files/_cases/case_sim_hidden/sim/a.png",        # simulation exists, case not featured
                  "/files/_cases/case_sim_link/sim/a.png",          # symlinked simulation folder
                  "/files/_cases/case_sim_wrongid/sim/a.png",
                  "/files/_cases/case_sim_ok/sim/..%2F..%2Foutside%2Fsecret.png",
                  "/files/_cases/case_sim_ok/sim/%2E%2E%2Fresults.json",
                  "/files/_cases/case_sim_ok/sim/results.json",
                  "/files/_cases/case_sim_ok/sim/sim.py",
                  "/files/_cases/case_sim_ok/sim/figures%2Fa.png",
                  "/files/_cases/..%2Fsims%2Fcase_sim_ok/sim/a.png",
                  "/files/_cases/case_sim_ok/sim/a.png/x",
                  "/files/_cases/case_sim_ok/sim/A.PNG",
                  "/files/_cases/case_sim_ok/sim/.png"):
            self.assert_404(p)

    def test_partial_figure_list(self):
        s = self.get_json("/api/cases/case_sim_partial")["sim"]
        self.assertEqual(s["status"], "partial")
        self.assertEqual([f["name"] for f in s["figures"]], ["a.png"])  # fake.png (not PNG bytes) is never listed
        st, data, _h = self.req("GET", "/files/_cases/case_sim_partial/sim/a.png")
        self.assertEqual((st, data), (200, PNG))


if __name__ == "__main__":
    unittest.main()
