"""Unit tests for the problem-solving workflow (studio/solve, studio/web/solveapi.py) without servers or Codex."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent.parent))
import solveapi  # noqa: E402
from studio.solve import runner, testround, trace, turns  # noqa: E402


class FakeServer:
    def __init__(self):
        self.launched = []
        self._l = threading.Lock()

    def job_lock(self, _):
        return self._l

    def launch_solve(self, sid, step):
        self.launched.append((sid, step))

    def solve_alive(self, _job):
        return False


class FakeStore:
    def __init__(self, root):
        self.root = root
        self.cfg = {"upload": {"max_mb": 10}}


class FakeHandler:
    def __init__(self, root):
        self.store = FakeStore(root)
        self.server = FakeServer()


class SolveTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai4r_solve_test_"))
        (self.root / "solver" / "library").mkdir(parents=True)
        (self.root / "solver" / "library" / "methods.jsonl").write_text(json.dumps({"key": "K1", "title_zh": "示例", "tier": "reproduced"}) + "\n")
        self.cfg = {"solve": {"simulate_uploads": False}}

    def test_create_view_listing(self):
        runner.create(self.root, "sid001", "孤岛微网无平衡节点潮流怎么算", [("data.csv", b"a,b\n1,2\n")], {"scope": "auto"}, self.cfg)
        d = self.root / "solve" / "sid001"
        (d / "out").mkdir()
        (d / "out" / "local_candidates.json").write_text(json.dumps({"coverage": "solved", "candidates": [{"rank": 1, "key": "K1"}]}))
        v = solveapi.view(FakeStore(self.root), "sid001")
        self.assertEqual(v["state"], "queued")
        self.assertEqual(v["local"]["candidates"][0]["lib"]["title_zh"], "示例")
        self.assertEqual(solveapi.listing(FakeStore(self.root))[0]["id"], "sid001")
        with self.assertRaises(solveapi.SolveError):
            solveapi.view(FakeStore(self.root), "../etc")

    def test_continue_only_when_waiting(self):
        runner.create(self.root, "sid002", "问题描述足够长的测试文本", [], {}, self.cfg)
        h = FakeHandler(self.root)
        with self.assertRaises(solveapi.SolveError):
            solveapi.cont(h, "sid002")
        runner.locked_mutate(self.root, "sid002", lambda j: j.update(state="waiting_fulltext"))
        solveapi.cont(h, "sid002", skip=True)
        j = runner.load(self.root, "sid002")
        self.assertEqual(j["state"], "queued")
        self.assertTrue(j["skip_fulltext"])
        with self.assertRaises(solveapi.SolveError):  # a second click finds it queued
            solveapi.cont(h, "sid002")
        self.assertEqual(h.server.launched, [("sid002", "fulltext")])

    def test_scoring_matches_key_doi_title_and_ignores_empty(self):
        (self.root / "solver" / "fulltext_index.json").write_text(json.dumps({"Z1": {"title": "Paper One", "doi": "10.1/abc"}, "Z2": {"title": "Paper One", "doi": ""}}))
        gts = testround.gt_index(self.root, [{"ref": "Z2", "title": ""}])
        self.assertEqual(testround.first_hit([{"rank": 3, "ref": "doi:10.1/abc"}], gts), {"Z2": 3})
        self.assertEqual(testround.first_hit([{"rank": 1, "ref": "", "title": ""}], gts), {})


class TurnsTraceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai4r_turn_test_"))
        (self.root / "solver" / "library").mkdir(parents=True)
        runner.create(self.root, "sid003", "孤岛微网潮流怎么算才对", [], {}, {"solve": {}})

    def test_add_turn_and_view(self):
        n = turns.add_turn(self.root, "sid003", "在 IES134 上算一下", [("a.csv", b"x,y\n")], "explore")
        self.assertEqual(n, 1)
        j = runner.load(self.root, "sid003")
        self.assertEqual(j["turns"][0]["mode"], "explore")
        self.assertTrue((self.root / "solve" / "sid003" / "input" / "turns" / "T1_files" / "a.csv").is_file())
        td = self.root / "solve" / "sid003" / "out" / "turns" / "T1"
        td.mkdir(parents=True)
        (td / "answer.json").write_text(json.dumps({"summary_zh": "结论", "figures": []}))
        v = solveapi.view(FakeStore(self.root), "sid003")
        self.assertEqual(v["turns"][0]["answer"]["summary_zh"], "结论")

    def test_trace_events(self):
        d = self.root / "solve" / "sid003"
        (d / "logs" / "retrieve").mkdir(parents=True)
        evs = [{"type": "item.completed", "item": {"type": "agent_message", "text": "开始检索"}},
               {"type": "item.completed", "item": {"type": "command_execution", "command": "/bin/bash -lc \"rg -n droop library/methods.jsonl\"", "exit_code": 0}},
               {"type": "item.completed", "item": {"type": "web_search", "query": "q", "action": {"type": "search", "queries": ["q1", "q2"]}, "results": []}},
               {"type": "item.completed", "item": {"type": "agent_message", "text": "top-3: A, B"}}]
        (d / "logs" / "retrieve" / "codex.jsonl").write_text("\n".join(json.dumps(e) for e in evs))
        runner.locked_mutate(self.root, "sid003", lambda j: [s.update(state="done") for s in j["steps"] if s["name"] == "retrieve"])
        c = trace.build(self.root, "sid003", "case_t")
        kinds = [e["kind"] for e in c["events"]]
        self.assertIn("search_lib", kinds)
        self.assertIn("web_search", kinds)
        self.assertNotIn("top-3: A, B", [e.get("text") for e in c["events"]])  # final one-line reply dropped
        self.assertEqual(c["counts"]["queries"], 2)


if __name__ == "__main__":
    unittest.main()


class PlaceMdTest(unittest.TestCase):
    def test_images_follow_markdown(self):
        import tempfile
        from studio.solve import runner
        with tempfile.TemporaryDirectory() as d:
            out, ft = Path(d) / "parse", Path(d) / "fulltext"
            (out / "images").mkdir(parents=True); ft.mkdir()
            (out / "markdown.md").write_text("# T\n![](images/p1_b2.png)\nFig. 1\n", encoding="utf-8")
            (out / "images" / "p1_b2.png").write_bytes(b"png")
            self.assertTrue(runner.place_md(out, ft / "F1_x.md"))
            self.assertIn("](F1_x_images/p1_b2.png)", (ft / "F1_x.md").read_text(encoding="utf-8"))
            self.assertTrue((ft / "F1_x_images" / "p1_b2.png").is_file())
            self.assertFalse(runner.place_md(Path(d) / "none", ft / "F2.md"))


class BiblioTest(unittest.TestCase):
    def test_records_and_files(self):
        import tempfile
        from studio.solve import biblio
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "lib"
            lib.mkdir()
            (lib / "wos_pool.jsonl").write_text(json.dumps({"key": "WOS:1", "title": "A gas flow method", "authors": ["Smith, John", "Doe, Jane"],
                                                            "year": 2020, "venue": "Proc. PowerTech", "doi": "10.1/abc", "type": "Proceedings Paper"}) + "\n")
            r = biblio.enrich([{"key": "doi:10.1/abc", "title": "A gas flow method"}], lib, online=False)[0]
            self.assertEqual(r["authors"], ["John Smith", "Jane Doe"])
            self.assertEqual((r["year"], r["type"], r["url"]), ("2020", "inproceedings", "https://doi.org/10.1/abc"))
            names = biblio.write([r], Path(td) / "out")
            bib = (Path(td) / "out" / names[0]).read_text()
            ris = (Path(td) / "out" / names[1]).read_text()
            self.assertIn("@inproceedings{Smith2020Flow", bib)
            self.assertIn("author = {John Smith and Jane Doe}", bib)
            self.assertIn("TY  - CONF", ris)
            self.assertIn("DO  - 10.1/abc", ris)


class SolveModelTest(unittest.TestCase):
    def test_claude_wrapper_never_carries_the_key(self):
        from studio.solve import runner

        class J:
            def get(self):
                return {"agent_model": None, "agent_base_url": None}
        sh = runner.claude_inner(J(), "logs/x", {"id": "deepseek", "provider": "deepseek", "api_model": "deepseek-chat",
                                                 "base_url": "https://api.deepseek.com/anthropic"}, "medium", False)
        self.assertIn('K="$(cat logs/x/.k', sh)
        self.assertIn("/bin/rm -f -- logs/x/.k", sh)
        self.assertIn("--disallowedTools WebSearch WebFetch", sh)
        self.assertIn("ANTHROPIC_AUTH_TOKEN=\"$K\"", sh)
        self.assertTrue(sh.rstrip().endswith("mv logs/x/rc.tmp logs/x/rc"))
        web = runner.claude_inner(J(), "logs/x", {"id": "claude-opus-5-5", "provider": "anthropic", "api_model": "claude-opus-5-5"}, "low", True)
        self.assertNotIn("WebSearch", web)
        self.assertIn('ANTHROPIC_API_KEY="$K"', web)

    def test_model_spec(self):
        from studio.solve import runner
        cfg = {"models": {"available": [{"id": "gpt-6.1-sol", "provider": "codex"}, {"id": "kimi", "provider": "moonshot"}]}}
        self.assertEqual(runner.model_spec(cfg, "kimi")["provider"], "moonshot")
        self.assertIsNone(runner.model_spec(cfg, "nope"))


class SevenApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.h = FakeHandler(self.root)
        self.h.server.set_solve_keys = lambda *args: None

    def submit(self, depth):
        from unittest.mock import patch
        fields = {"depth": depth, "problem": "孤岛微网无平衡节点潮流怎么算"}
        with patch.object(solveapi, "multipart", return_value=(fields, [])):
            return solveapi.create(self.h)["id"]

    def test_depth(self):
        for bad in ("partial", "", None, []):
            with self.assertRaises(solveapi.SolveError) as e:
                self.submit(bad)
            self.assertEqual(e.exception.code, 400)
        sid = self.submit("advise")
        solveapi.retry(self.h, sid)
        v = solveapi.view(self.h.store, sid)
        self.assertEqual((v["depth"], len(v["steps"])), ("advise", 8))

    def test_work_files_and_projection(self):
        sid = self.submit("full")
        out = runner.solve_dir(self.root, sid) / "out"
        for rel in ("work/code/model/run.py", "work/verify/test.py", "work/figures/x.png", "work/verify/check.csv",
                    "work/verify/read.md", "work/code/values.json", "work/case/data.json", "work/code/log.txt"):
            path = out / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"data")
            if rel.endswith(("data.json", "log.txt")):
                continue
            self.assertEqual(solveapi.solve_file(self.h.store, sid, rel)[1], b"data")
        (out / "work/code/big.py").write_bytes(b"x" * (2 * 1048576 + 1))
        try:
            (out / "work/code/link.py").symlink_to(out / "work/case/data.json")
        except OSError:
            pass  # Windows without symlink privileges
        for rel in ("work/code/../case/data.json", "work/code/link.py", "work/code/big.py", "work/code/log.txt",
                    "work/case/data.json", "work/code/../../../job.json", "/work/code/model/run.py", "work\\code\\model\\run.py"):
            with self.assertRaises(solveapi.SolveError):
                solveapi.solve_file(self.h.store, sid, rel)
        (out / "problem_card.json").write_text(json.dumps({"objective": {"object_zh": "电网", "secret": "leak"}}))
        (out / "plan.json").write_text(json.dumps({"tasks": [{"name_zh": "sk-test1234567890123456", "api_key": "leak"}],
                                                   "extra": "leak"}))
        (out / "report.json").write_bytes(b" " * (2 * 1048576) + b"{}")
        v = solveapi.view(self.h.store, sid)
        self.assertEqual(v["problem_card"]["objective"], {"object_zh": "电网"})
        self.assertEqual(v["plan"], {"tasks": [{"name_zh": "***"}]})
        self.assertIsNone(v["report"])
