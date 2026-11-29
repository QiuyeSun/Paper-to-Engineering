"""User-supplied files in the batch orchestrator: what the blind coder sees, what is withheld until tier B,
and that the prompts carry the note only when there are supplied files.

    python -m unittest studio.web.tests.test_batch_supplied -v      (from the worktree root)
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

BATCH = Path(__file__).resolve().parents[2] / "batch"
sys.path.insert(0, str(BATCH))
import orchestrator as O  # noqa: E402


class SuppliedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ai4r_sup_"))
        self.pp = O.Paper(self.tmp / "root", self.tmp / "sealed", "k1")
        prep = self.pp.prep
        (prep / "supplied" / "case").mkdir(parents=True)
        (prep / "paper_blind.md").write_text("# Paper\n[RESULT HIDDEN]\n")
        (prep / "brief.md").write_text("brief")
        O.jdump(prep / "targets.json", {"targets": [{"id": "T1", "value": 1.0473}, {"id": "T2", "value": 352.91},
                                                    {"id": "T3", "value": 1.05}]})
        (prep / "supplied" / "case" / "network.csv").write_text("bus,v_set\n1,1.05\n2,1.0473\n")  # one target only: kept
        (prep / "supplied" / "results_table.csv").write_text("T1,1.0473\nT2,352.91\n")            # two targets: withheld
        (prep / "supplied" / "outputs.json").write_text("{}")                                       # prep says: results
        (prep / "supplied" / "MANIFEST.json").write_text('{"files": []}')
        O.jdump(prep / "supplied_hidden.json", {"hide": ["outputs.json"], "why_zh": "求解结果"})
        self.pp.dir.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_blind_workspace_and_tier_b(self):
        O.build_work(self.pp)
        sup = self.pp.work / "paper" / "supplied"
        self.assertTrue((sup / "case" / "network.csv").is_file())
        self.assertTrue((sup / "MANIFEST.json").is_file())
        self.assertFalse((sup / "results_table.csv").exists())
        self.assertFalse((sup / "outputs.json").exists())
        st = self.pp.status()
        self.assertEqual({w["path"] for w in st["supplied_withheld"]}, {"results_table.csv", "outputs.json"})
        note = O.supplied_note(self.pp, withheld=True)
        self.assertIn("paper/supplied/", note)
        self.assertIn("withheld", note)
        # tier B: the withheld files are added before the coder starts (stop codex right there)
        calls = {}

        def fake_codex(workdir, prompt, logdir, effort, timeout_s, add_dirs=()):
            calls["prompt"] = prompt
            raise SystemExit("stop")
        orig = O.codex_run
        O.codex_run = fake_codex
        try:
            with self.assertRaises(SystemExit):
                O.run_tier_round(self.pp, "B", 1, 2)
        finally:
            O.codex_run = orig
        self.assertTrue((sup / "results_table.csv").is_file())
        self.assertTrue((sup / "outputs.json").is_file())
        self.assertIn("paper/supplied/", calls["prompt"])
        self.assertNotIn("{SUPPLIED}", calls["prompt"])
        self.assertNotIn("are withheld in this tier", calls["prompt"])

    def test_manifest_policy_code_until_tier_c(self):
        sup0 = self.pp.prep / "supplied"
        (sup0 / "author").mkdir()
        (sup0 / "author" / "solve.jl").write_text("println(1)")
        (sup0 / "author" / "ref_out.csv").write_text("x\n1\n")
        O.jdump(sup0 / "MANIFEST.json", {"files": [], "withhold": [
            {"path": "author/solve.jl", "from_tier": "C", "why": "author code"},
            {"prefix": "author/ref_", "from_tier": "B", "why": "results"}]})
        O.build_work(self.pp)
        sup = self.pp.work / "paper" / "supplied"
        self.assertFalse((sup / "author" / "solve.jl").exists())
        self.assertFalse((sup / "author" / "ref_out.csv").exists())
        orig = O.codex_run
        prompts = {}

        def fake_codex(workdir, prompt, logdir, effort, timeout_s, add_dirs=()):
            prompts[len(prompts)] = prompt
            raise SystemExit("stop")
        O.codex_run = fake_codex
        try:
            with self.assertRaises(SystemExit):
                O.run_tier_round(self.pp, "B", 1, 2)
            self.assertTrue((sup / "author" / "ref_out.csv").is_file())
            self.assertFalse((sup / "author" / "solve.jl").exists())
            self.assertIn("are withheld in this tier", prompts[0])
            with self.assertRaises(SystemExit):
                O.run_tier_round(self.pp, "C", 1, 1)
            self.assertTrue((sup / "author" / "solve.jl").is_file())
            self.assertNotIn("are withheld in this tier", prompts[1])
        finally:
            O.codex_run = orig

    def test_blind_manifest_and_extra_blind_files(self):
        O.jdump(self.pp.prep / "supplied" / "MANIFEST.json", {"files": [
            {"path": "results_table.csv", "source": "https://example.org/r.csv", "sha256": "ab"},
            {"path": "case/network.csv", "source": "https://example.org/n.csv"}], "withhold": []})
        (self.pp.prep / "supplement_blind.md").write_text("appendix inputs only")
        O.build_work(self.pp)
        man = json.loads((self.pp.work / "paper" / "supplied" / "MANIFEST.json").read_text())
        self.assertEqual([e["path"] for e in man["files"]], ["case/network.csv"])
        self.assertNotIn("source", man["files"][0])
        self.assertNotIn("example.org", json.dumps(man))
        self.assertTrue((self.pp.work / "paper" / "supplement_blind.md").is_file())

    def test_audit_excluded_target_not_counted(self):
        sys.path.insert(0, str(BATCH))
        import scorer
        tp = self.tmp / "t.json"; rp = self.tmp / "r.json"
        O.jdump(tp, {"targets": [{"id": "T1", "value": 1.0, "tol_rel": 0.05}, {"id": "T2", "value": 2.0, "tol_rel": 0.05,
                                  "audit_excluded": "core input missing"}]})
        O.jdump(rp, {"targets": {"T1": 1.0, "T2": 9.0}})
        sc = scorer.score(tp, rp)
        self.assertEqual((sc["n_ok"], sc["n_targets"]), (1, 1))

    def test_no_supplied_files_no_note(self):
        shutil.rmtree(self.pp.prep / "supplied")
        O.build_work(self.pp)
        self.assertEqual(O.supplied_note(self.pp), "")
        for name in ("prep.md", "code.md", "ies134.md"):  # no new placeholders: old batch processes stay compatible
            self.assertNotIn("{SUPPLIED}", (O.PROMPTS / name).read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
