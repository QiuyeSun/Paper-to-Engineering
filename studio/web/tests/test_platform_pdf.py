"""Platform-key quota, PDF preview whitelist and case engine label (stdlib unittest).

    python -m unittest studio.web.tests.test_platform_pdf -v      (from the worktree root)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common  # noqa: E402
import solveapi  # noqa: E402

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class Store:
    def __init__(self, root, cfg=None):
        self.root = root
        self.cfg = cfg or {}


class QuotaTest(unittest.TestCase):
    def test_cap_refund_and_key_file(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {"platform_quota": {"per_day": 2}}
            self.assertIsNone(common.platform_quota_take(td, cfg, "repro"))
            self.assertIsNone(common.platform_quota_take(td, cfg, "solve"))
            self.assertIn("已用完", common.platform_quota_take(td, cfg, "solve_turn"))
            common.platform_quota_refund(td, "solve")
            self.assertIsNone(common.platform_quota_take(td, cfg, "solve"))
            common.platform_quota_refund(td, "nothing-taken")  # no unit to give back: a no-op
            self.assertIn("已用完", common.platform_quota_take(td, cfg, "repro"))
            kf = Path(td) / "k.key"
            kf.write_text("sk-test-0123456789abcdef\n")
            pk = {"platform_keys": {"kimi": str(kf)}}
            # 2026-11-27: no free model access for visitors; the platform key serves only the group's own machine
            self.assertIsNone(common.platform_key(pk, "kimi"))
            self.assertEqual(common.platform_key(pk, "kimi", internal=True), "sk-test-0123456789abcdef")
            self.assertEqual(common.platform_key({**pk, "platform_keys_scope": "public"}, "kimi"), "sk-test-0123456789abcdef")
            self.assertIsNone(common.platform_key(pk, "deepseek", internal=True))
            kf.write_text("short")
            self.assertIsNone(common.platform_key(pk, "kimi", internal=True))

    def test_retry_after_a_restart_gets_the_platform_key_again(self):
        import types
        from studio.web import solveapi as sa
        with tempfile.TemporaryDirectory() as td:
            kf = Path(td) / "k"
            kf.write_text("platform-test-value")
            cfg = {"platform_keys": {"kimi": str(kf)}, "platform_quota": {"per_day": 5}}
            for internal, want in ((True, "platform-test-value"), (False, None)):
                held = {}
                srv = types.SimpleNamespace(solve_agent_key=held.get, set_solve_keys=lambda sid, agent_key=None: held.update({sid: agent_key}))
                h = types.SimpleNamespace(server=srv, store=types.SimpleNamespace(root=td, cfg=cfg), is_internal=lambda: internal)
                sa._platform_charge(h, {"id": "s1", "model": "kimi", "agent_key_hint": "平台提供"}, "solve_retry")
                self.assertEqual(held.get("s1"), want)

    def test_env_key_is_removed_from_environment(self):
        self.assertFalse(any(k.startswith("AI4R_PLATFORM_KEY_") for k in os.environ))


class PdfPreviewTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.store = Store(str(root))
        d = root / "solve" / "s2611250000001abc"
        for rel, data in (("input/supplied/F1.pdf", PDF), ("input/supplied/F2.md", b"# text"), ("input/turns/T2_files/a b.pdf", PDF),
                          ("input/raw/fake.pdf", b"not a pdf"), ("input/fulltext_pdf/F3.pdf", PDF), ("out/x.pdf", PDF)):
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        (d / "job.json").write_text(json.dumps({"id": "s2611250000001abc"}))
        self.d = d

    def tearDown(self):
        self.td.cleanup()

    def test_index_and_whitelist(self):
        idx = solveapi.pdf_index(self.d)
        self.assertIn("supplied/F1.pdf", idx)
        self.assertIn("turns/T2_files/a b.pdf", idx)
        self.assertIn("fulltext_pdf/F3.pdf", idx)
        self.assertNotIn("supplied/F2.md", idx)
        _, data = solveapi.upload_file(self.store, "s2611250000001abc", "supplied/F1.pdf")
        self.assertTrue(data.startswith(b"%PDF-"))
        for bad in ("../job.json", "supplied/../../job.json", "out/x.pdf", "raw/fake.pdf", "supplied/F2.md", "turns/T2_files/../../x.pdf"):
            with self.assertRaises(solveapi.SolveError, msg=bad):
                solveapi.upload_file(self.store, "s2611250000001abc", bad)
        with self.assertRaises(solveapi.SolveError):
            solveapi.upload_file(self.store, "../etc", "supplied/F1.pdf")

    def test_simulated_uploads_only_for_featured_cases(self):
        (self.d / "job.json").write_text(json.dumps({"id": "s2611250000001abc", "simulate_uploads": True}))
        self.assertEqual(solveapi.pdf_index(self.d), [])
        with self.assertRaises(solveapi.SolveError):
            solveapi.upload_file(self.store, "s2611250000001abc", "supplied/F1.pdf")
        cdir = Path(self.store.root) / "solver" / "cases"
        cdir.mkdir(parents=True)
        (cdir / "featured.json").write_text(json.dumps(["case_x"]))
        (cdir / "case_x.json").write_text(json.dumps({"id": "case_x", "job": "s2611250000001abc"}))
        self.assertIn("supplied/F1.pdf", solveapi.pdf_index(self.d, True))
        _, data = solveapi.upload_file(self.store, "s2611250000001abc", "supplied/F1.pdf")
        self.assertTrue(data.startswith(b"%PDF-"))


class EngineLabelTest(unittest.TestCase):
    def test_label(self):
        self.assertEqual(solveapi.engine_label("Codex 原生联网检索（GPT-6.1 Sol）"), "Codex（GPT-6.1 Sol）")
        self.assertEqual(solveapi.engine_label("Kimi 内置联网检索（Kimi K3.1 Pro）"), "Kimi（Kimi K3.1 Pro）")
        self.assertIsNone(solveapi.engine_label(None))


if __name__ == "__main__":
    unittest.main()
