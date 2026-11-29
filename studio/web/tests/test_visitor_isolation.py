"""2026-11-27: a visitor's own task never changes the public counts, charts or featured lists, and visitors get no
platform model key (they bring their own)."""
import json
import tempfile
import unittest
from pathlib import Path

from studio.web import server, v2data


def _paper(root, key, meta, status):
    d = root / "papers" / key
    (d / "src").mkdir(parents=True)
    (d / "src" / "meta.json").write_text(json.dumps(meta))
    (d / "status.json").write_text(json.dumps(status))


class VisitorIsolationTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        done = {"stage": "done", "state": "done", "best": {"tag": "A1", "tier": "A", "verdict": "reproduced", "score": 10, "n_ok": 3, "n": 3}}
        _paper(self.root, "CURATED1", {"title": "curated"}, done)
        _paper(self.root, "up_curatedupload", {"title": "old test upload", "user_upload": True}, done)
        _paper(self.root, "up_visitor000001", {"title": "visitor", "user_upload": True}, done)
        cur = self.root / "curation_v2"
        cur.mkdir()
        cls = {"CURATED1": {"primary": "power_flow", "mode": "steady", "carriers": ["electric"]},
               "up_curatedupload": {"primary": "power_flow", "mode": "steady", "carriers": ["electric"]}}
        (cur / "classes_v2.json").write_text(json.dumps(cls))
        self.store = server.Store(self.root, {"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}})

    def tearDown(self):
        self.td.cleanup()

    def test_overview_skips_uncurated_upload(self):
        o = self.store.overview()
        self.assertEqual(o["counts"]["reproduced"], 2)  # the curated paper and the curated (classified) upload

    def test_card_fields_hide_visitor_task(self):
        v = self.store.v2
        f = v.card_fields("up_visitor000001", "reproduced", meta={"user_upload": True})
        self.assertTrue(f["visitor"])
        self.assertFalse(f["show"])
        self.assertIsNotNone(f["cls"])  # the front end then reads `show` instead of falling back to "attempted"
        g = v.card_fields("up_curatedupload", "reproduced", meta={"user_upload": True})
        self.assertFalse(g["visitor"])

    def test_compare_skips_uncurated_upload(self):
        keys = {r["key"] for r in self.store.compare()}
        self.assertIn("CURATED1", keys)
        self.assertNotIn("up_visitor000001", keys)


if __name__ == "__main__":
    unittest.main()


class DispatchAndResultTest(unittest.TestCase):
    def test_dispatch_command_sealed(self):
        from studio.web import jobrunner
        cmd = jobrunner.dispatch_command("~/py", "~/orch.py", "~/root", "up_x", {"A": "1"}, "~/root/papers/up_x/runner.log",
                                         "/home/u/test-sealed")
        self.assertIn("--sealed /home/u/test-sealed run-one", cmd)
        self.assertNotIn("--sealed", jobrunner.dispatch_command("~/py", "~/orch.py", "~/root", "up_x", {}, "~/l"))

    def test_result_zip_only_out_files(self):
        import io
        import zipfile
        from studio.web import solveapi
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / "solve" / "s2611281200001234"
            (d / "out" / "turns" / "T1").mkdir(parents=True)
            (d / "logs").mkdir()
            (d / "job.json").write_text(json.dumps({"id": d.name, "problem": "p", "model": "deepseek"}))
            (d / "out" / "solution.md").write_text("# answer")
            (d / "out" / "turns" / "T1" / "fig.png").write_bytes(b"\x89PNG")
            (d / "out" / ".k").write_text("secret")
            (d / "logs" / "codex.jsonl").write_text("log")
            store = server.Store(root, {"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}})
            names = zipfile.ZipFile(io.BytesIO(solveapi.result_zip(store, d.name))).namelist()
            self.assertIn(f"{d.name}/solution.md", names)
            self.assertIn(f"{d.name}/turns/T1/fig.png", names)
            self.assertFalse(any(n.endswith(".k") or "codex.jsonl" in n for n in names))
