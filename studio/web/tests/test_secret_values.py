"""Credential values and public wording in the snapshot exporter (stdlib unittest).

    python -m unittest studio.web.tests.test_secret_values -v      (from the worktree root)

export_snapshot.secret_values reads config.json leaves under credential-like keys, including key files named by
platform_keys (their content, in memory only) and AI4R_PLATFORM_KEY_* values; text_problems flags those values and the
author-region word list.  No value is printed.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from studio.web.tests import test_snapshot_packages as T

ex = T.ex


class SecretValuesTest(unittest.TestCase):
    def test_key_files_and_credential_leaves(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            kf = td / "kimi.key"
            kf.write_text("kimiplain0123456789abcdef\n", encoding="utf-8")
            cfg = td / "config.json"
            cfg.write_text(json.dumps({
                "platform_keys": {"kimi": str(kf), "gone": str(td / "missing.key")},
                "models": {"available": [{"id": "m", "api_token": "tok-0123456789abcdef",
                                          "base_url": "https://example.org/v1"}]},
                "mineru": {"client_secret": "sec-0123456789abcdef", "host": "somehost"},
                "compute": {"root": "~/ai4r-batch", "python": "~/miniforge3/bin/python"},
            }), encoding="utf-8")
            got = ex.secret_values(cfg, environ={"AI4R_PLATFORM_KEY_KIMI2": "envplain0123456789abcdef", "PATH": "/bin"})
            self.assertEqual(got, {"kimiplain0123456789abcdef", "tok-0123456789abcdef", "sec-0123456789abcdef",
                                   "envplain0123456789abcdef"})
            self.assertIn("a credential value from studio config",
                          ex.text_problems("x kimiplain0123456789abcdef y", got))
            self.assertEqual(ex.secret_values(td / "nope.json", environ={}), set())

    def test_region_wording_is_a_page_problem(self):
        self.assertIn("author-region wording", ex.text_problems("多速率动态能流法（Huang 等，团队论文）", set()))
        self.assertIn("author-region wording", ex.text_problems("面向境内外用户", set()))
        self.assertNotIn("author-region wording", ex.text_problems("多速率动态能流法（Huang 等）", set()))

    def test_site_display_copy_is_reworded(self):
        from studio.web import common
        d = {"class_baseline": {"name_zh": "多速率动态能流法（Huang 等，团队论文）+ SAInt 准动态耦合模型（Pambour 等）"},
             "reports": ["电压稳定分析（黄雨佳等，团队论文）。", "面向境内外用户"], "n": 3}
        out = common.public_wording(d)
        self.assertEqual(out["class_baseline"]["name_zh"], "多速率动态能流法（Huang 等）+ SAInt 准动态耦合模型（Pambour 等）")
        self.assertEqual(out["reports"][0], "电压稳定分析（黄雨佳等）。")
        self.assertIsNone(ex.REGION.search(json.dumps(out, ensure_ascii=False)))
        self.assertEqual(out["n"], 3)


if __name__ == "__main__":
    unittest.main()
