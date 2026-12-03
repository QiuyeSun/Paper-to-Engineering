"""Public wording of the migration step (2026-12-03 revision): the job pipeline names the step 工程迁移（IES134）
and reports the migration status only, never a verdict against the benchmark method."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from studio.web import server


class _Store(server.Store):
    """A store over an empty temporary root whose status() returns the given record."""
    def __init__(self, st):
        self._tmp = tempfile.TemporaryDirectory()
        super().__init__(Path(self._tmp.name), {})
        self.st = st

    def status(self, key):
        return self.st


class MigrationStepWording(unittest.TestCase):
    def step(self, st):
        store = _Store(st)
        self.addCleanup(store._tmp.cleanup)
        view = server.job_view(store, {"id": "j1", "key": "up_j1", "steps": []})
        return next(s for s in view["pipeline"] if s["name"] == "IES134")

    def test_done_shows_status_without_verdict(self):
        s = self.step({"stage": "done", "state": "reproduced", "ies_state": "done", "ies_applicable": "adapted",
                       "ies_verdict": "disadvantage", "history": []})
        self.assertEqual(s["label_zh"], "工程迁移（IES134）")
        self.assertEqual(s["detail"], "修改后适用")
        for word in ("结论", "劣势", "优势", "持平", "对比"):
            self.assertNotIn(word, s["detail"] or "")

    def test_running_and_skipped(self):
        s = self.step({"stage": "IES134", "state": "running", "history": []})
        self.assertEqual(s["state"], "running")
        self.assertNotIn("Newton", s["detail"])
        s = self.step({"stage": "done", "state": "failed", "ies_state": "skipped_not_reproduced", "history": []})
        self.assertEqual(s["detail"], "未复现，未开展迁移")


if __name__ == "__main__":
    unittest.main()
