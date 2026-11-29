"""Regression tests for the 2026-11-23 review fixes of the server track (in-process server on the demo fixtures).

    python -m pytest -q studio/web/tests/test_review_fixes.py      (from the worktree root)

Covers: claim overrides on /api/compare, the warm-view cache key and the cached showcase, stale curated figure
pairs, no internal notes or brief on the v1 detail route (and no mutation of the cached summary), the health
response without the server path, featured-only cases and the solve listing order.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
REPO = WEB.parent.parent
sys.path.insert(0, str(REPO))
from studio.web import server, solveapi  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ReviewFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_review_fix_"))
        cls.root = cls.tmp / "root"
        r = subprocess.run([sys.executable, str(WEB / "fixtures" / "make_fixtures.py"), str(cls.root)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("fixtures failed: " + r.stderr[-2000:])
        cur = cls.root / "curation_v2"
        (cur / "papers").mkdir(parents=True)
        (cur / "claims_override.json").write_text(json.dumps(
            {"sun2020_rapid": {"C1": {"verdict": "not_supported", "reason_zh": "核对后结论不成立"}}}, ensure_ascii=False), encoding="utf-8")
        pd = cls.root / "papers" / "liu2016_barry"
        (pd / "orig").mkdir()
        for n in ("fig3.png", "fig4.png", "fig5.png"):
            (pd / "orig" / n).write_bytes(PNG)
        (pd / "rounds" / "A2" / "figures" / "old_run.png").write_bytes(PNG)  # left over from an earlier run
        (cur / "papers" / "liu2016_barry.json").write_text(json.dumps({"figures": [
            {"repro": "rounds/A2/figures/profile.png", "orig": "fig3.png", "title_zh": "当前", "note_zh": "当前说明"},
            {"repro": "rounds/A1/figures/profile.png", "orig": "fig4.png", "title_zh": "非最佳轮次", "note_zh": "旧说明"},
            {"repro": "rounds/A2/figures/old_run.png", "orig": "fig5.png", "title_zh": "旧运行"},
            {"repro": "ies134/figures/error_map.png", "title_zh": "IES134"},
        ]}, ensure_ascii=False), encoding="utf-8")
        # internal notes in the summary and on disk (v1 must not publish them)
        sp = pd / "summary.json"
        summ = json.loads(sp.read_text(encoding="utf-8"))
        summ["notes"], summ["notes_figures"] = ["brief_append.md"], ["notes/n1.png"]
        summ.setdefault("reports", {})["brief.md"] = "# 编码任务书"
        sp.write_text(json.dumps(summ, ensure_ascii=False), encoding="utf-8")
        (pd / "notes").mkdir(exist_ok=True)
        (pd / "notes" / "brief_append.md").write_text("internal", encoding="utf-8")
        (pd / "notes" / "n1.png").write_bytes(PNG)
        cfg = cls.tmp / "config.json"
        cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"}}))
        cls.srv = server.make_server(str(cls.root), free_port(), "127.0.0.1", str(cfg))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def get_json(self, path):
        st, body = self.get(path)
        self.assertEqual(st, 200, path)
        return json.loads(body.decode("utf-8"))

    # ---- bugs 1/32: compare uses the curated claim verdicts --------------------------------
    def test_compare_applies_claim_overrides(self):
        rows = self.get_json("/api/compare")
        sun = next(r for r in rows if r["key"] == "sun2020_rapid")
        c1 = next(c for c in sun["claims"] if c["id"] == "C1")
        self.assertEqual(c1["verdict"], "not_supported")
        self.assertEqual(c1["verdict_raw"], "supported")
        self.assertTrue(c1["override_zh"])
        card = next(c for c in self.get_json("/api/v2/papers") if c["key"] == "sun2020_rapid")
        n_sup = sum(1 for c in sun["claims"] if c["verdict"] == "supported")
        self.assertEqual(card["claims"].get("supported"), n_sup)

    # ---- bugs 30/34: showcase cached, query strings do not add cache entries ----------------
    def test_view_cache_keys(self):
        for p in ("/api/compare", "/api/compare?zz=1", "/api/compare?r=2", "/api/overview?x=9", "/api/v2/showcase",
                  "/api/v2/showcase?page=3", "/api/v2/papers?bust=1"):
            self.assertEqual(self.get(p)[0], 200, p)
        keys = list(self.srv._view_cache)
        for view in ("compare", "overview", "v2/showcase", "v2/papers"):
            self.assertEqual(sum(1 for k in keys if k[0] == view), 1, (view, keys))
        self.assertEqual(self.get("/api/v2/showcase")[1], self.get("/api/v2/showcase?any=1")[1])

    # ---- bug 31: stale curated figure pairs are dropped -------------------------------------
    def test_stale_pairs_dropped(self):
        d = self.get_json("/api/v2/papers/liu2016_barry")
        reps = [f["repro"] for f in d["v2"]["figure_pairs"]]
        self.assertEqual(reps, ["rounds/A2/figures/profile.png", "ies134/figures/error_map.png"])
        self.assertEqual(d["n_pairs"], 1)
        self.assertEqual(list(d["v2"]["notes"]), ["rounds/A2/figures/profile.png"])
        card = next(c for c in self.get_json("/api/v2/papers") if c["key"] == "liu2016_barry")
        self.assertEqual(card["n_pairs"], 1)

    # ---- bug 33: v1 detail publishes no notes or brief; the cached summary is not edited ---
    def test_v1_detail_has_no_internal_notes(self):
        self.get_json("/api/v2/papers/liu2016_barry")
        d = self.get_json("/api/papers/liu2016_barry")
        self.assertEqual(d["notes"], [])
        self.assertEqual(d["notes_figures"], [])
        self.assertNotIn("brief.md", d["reports"])
        self.assertTrue(d["reports"].get("REPORT.md"))
        for p in ("/files/liu2016_barry/notes/brief_append.md", "/files/liu2016_barry/notes/n1.png"):
            self.assertEqual(self.get(p)[0], 404, p)
        # the cached summary keeps its brief: callers get their own reports dict
        s = self.srv.store
        s.detail("liu2016_barry")["reports"].pop("brief.md", None)
        self.assertTrue(s.detail("liu2016_barry")["reports"].get("brief.md"))

    # ---- bug 37: health without the server path ----------------------------------------------
    def test_health_has_no_root(self):
        h = self.get_json("/api/health")
        self.assertTrue(h["ok"])
        self.assertNotIn("root", h)
        self.assertNotIn(str(self.root), json.dumps(h))


class _Store:
    def __init__(self, root):
        self.root = root


class SolveListingCasesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai4r_solve_fix_"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    # ---- bug 35: only featured cases ---------------------------------------------------------
    def test_case_featured_only(self):
        cdir = self.root / "solver" / "cases"
        cdir.mkdir(parents=True)
        (cdir / "featured.json").write_text(json.dumps(["case_a1"]))
        (cdir / "case_a1.json").write_text(json.dumps({"id": "case_a1", "job": "s0001", "title": "示例"}))
        (cdir / "test_case.json").write_text(json.dumps({"id": "test_case", "job": "t0001"}))
        st = _Store(self.root)
        self.assertEqual(solveapi.case(st, "case_a1")["job"], "s0001")
        for cid in ("featured", "test_case", "nope", "../x"):
            with self.assertRaises(solveapi.SolveError) as e:
                solveapi.case(st, cid)
            self.assertEqual(e.exception.code, 404)

    # ---- bug 36: newest job first, whatever its directory name ------------------------------
    def test_listing_sorted_by_created(self):
        jobs = {"zzz_old": "2026-11-21T12:45:00-05:00", "aaa_new": "2026-11-23T02:12:00-05:00",
                "mmm_mid": "2026-11-22T21:43:00+08:00", "bbb_none": None}
        for jid, created in jobs.items():
            d = self.root / "solve" / jid
            d.mkdir(parents=True)
            (d / "job.json").write_text(json.dumps({"id": jid, "created": created, "state": "done", "problem": "p"}))
        ids = [r["id"] for r in solveapi.listing(_Store(self.root))]
        self.assertEqual(ids, ["aaa_new", "mmm_mid", "zzz_old", "bbb_none"])


if __name__ == "__main__":
    unittest.main()
