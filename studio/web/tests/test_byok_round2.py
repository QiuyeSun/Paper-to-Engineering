"""2026-11-28 (11-27 meeting, round 2): vendor model catalog, OpenAI keys run through Codex CLI in a throw-away
home, PDF parsing with the visitor's own MinerU key, the paper code viewer and a visitor's own result package."""
import io
import json
import tempfile
import os
import unittest
from unittest import mock
import zipfile
from pathlib import Path

from studio.web import common, jobpkg, server


class CatalogTest(unittest.TestCase):
    def test_opt_in_catalog_keeps_old_ids_and_lists_vendors(self):
        cfg = {"models": {"catalog": True, "available": [{"id": "kimi", "label": "old", "base_url": "https://x.example/anthropic"},
                                                          {"id": "extra", "label": "Extra", "provider": "custom"}]}}
        out = common.apply_model_catalog(cfg)["models"]
        ids = [m["id"] for m in out["available"]]
        for k in ("kimi", "deepseek", "qwen", "claude-opus-5-5", "custom", "gpt-6.1-sol", "openai-gpt-6.2-sol", "glm-5.3"):
            self.assertIn(k, ids)
        self.assertEqual(ids[-1], "extra")                                     # config-only entries kept, after the catalog
        kimi = next(m for m in out["available"] if m["id"] == "kimi")
        self.assertEqual(kimi["base_url"], "https://x.example/anthropic")      # a field override from the config
        self.assertEqual(kimi["label"], "Kimi K3.1 Pro")                       # the label comes from the catalog
        self.assertEqual({v["group"] for v in out["vendors"]}, {"国内", "国外", "自定义通用", "本地部署"})
        self.assertTrue(all(m.get("vendor") for m in out["available"][:-1]))
        local = [m for m in out["available"] if m.get("provider") == "codex"]
        self.assertTrue(local and all(m.get("beta") for m in local))          # Codex CLI: local deployment only

    def test_catalog_off_by_default(self):
        cfg = {"models": {"available": [{"id": "a"}]}}
        self.assertEqual([m["id"] for m in common.apply_model_catalog(cfg)["models"]["available"]], ["a"])

    def test_server_parse_only_internal(self):
        ssh = {"mineru": {"mode": "ssh"}}
        self.assertTrue(common.server_parse_ok(ssh, True))
        self.assertFalse(common.server_parse_ok(ssh, False))
        self.assertTrue(common.server_parse_ok({"mineru": {"mode": "ssh", "server_scope": "public"}}, False))
        # no parser of this deployment's own: never offered (api without an operator key, dry, skip_if_md)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MINERU_API_KEY", None)
            self.assertFalse(common.server_parse_ok({"mineru": {"mode": "api"}}, True))
        self.assertFalse(common.server_parse_ok({"mineru": {"mode": "skip_if_md"}}, True))


class JobPackageTest(unittest.TestCase):
    def test_host_entry_follows_compute_root(self):
        prod = jobpkg._host_entry({"compute": {"root": "~/ai4r-batch", "python": "/py"}})
        self.assertEqual(prod["papers"], "ai4r-batch/papers")
        self.assertEqual(prod["sealed"], "ai4r-batch-sealed/{key}/src_supplied")
        test = jobpkg._host_entry({"compute": {"root": "~/ai4r-byok-20261128/batch", "sealed": "/home/ef/ai4r-byok-20261128/sealed", "python": "/py"}})
        self.assertEqual(test["papers"], "ai4r-byok-20261128/batch/papers")
        self.assertEqual(test["sealed"], "/home/ef/ai4r-byok-20261128/sealed/{key}/src_supplied")
        self.assertEqual(test["stdcases"], "ai4r-byok-20261128/batch/kit/stdcases")

    def test_can_build(self):
        ssh = {"compute": {"mode": "ssh"}}
        self.assertIsNone(jobpkg.can_build(ssh, {"key": "up_x"}, "reproduced"))
        self.assertIsNotNone(jobpkg.can_build(ssh, {"key": "up_x"}, "running"))
        self.assertIsNotNone(jobpkg.can_build({"compute": {"mode": "dry"}}, {"key": "up_x"}, "reproduced"))
        self.assertIsNotNone(jobpkg.can_build(ssh, {}, "reproduced"))

    def test_zip_kept_inside_the_job(self):
        p = jobpkg.zip_path(Path("/r"), "j1", "up_x")
        self.assertEqual(p, Path("/r/uploads/j1/package/papers/up_x.zip"))   # never <root>/packages (public store)


class PaperCodeTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.z = Path(self.td.name) / "K.zip"
        with zipfile.ZipFile(self.z, "w") as z:
            z.writestr("K_repro/repro/code/run.py", "print(1)\n")
            z.writestr("K_repro/ies134/code/run_ies134.py", "print(2)\n")
            z.writestr("K_repro/ies134/method/code/run.py", "dup\n")
            z.writestr("K_repro/ies134/kit/iescore/code/x.py", "kit\n")
            z.writestr("K_repro/repro/results.json", "{}")

    def tearDown(self):
        self.td.cleanup()

    def test_lists_only_own_code(self):
        files = server.paper_code(self.z)["files"]
        self.assertEqual(sorted(f["path"] for f in files), ["ies134/code/run_ies134.py", "repro/code/run.py"])
        self.assertEqual({f["path"]: f["stage"] for f in files}["repro/code/run.py"], "repro")

    def test_reads_listed_file_only(self):
        self.assertEqual(server.paper_code(self.z, "repro/code/run.py")["text"], "print(1)\n")
        with self.assertRaises(server.ApiError):
            server.paper_code(self.z, "ies134/kit/iescore/code/x.py")
        with self.assertRaises(server.ApiError):
            server.paper_code(self.z, "../../etc/passwd")


if __name__ == "__main__":
    unittest.main()
