"""A paper put back by batch/requeue.py (stage "queued") is prepped and coded again by a running orchestrator."""
import json, shutil, sys, tempfile, threading, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "batch"))
import orchestrator as O  # noqa: E402


class HotRequeueTest(unittest.TestCase):
    def test_requeued_paper_runs_again(self):
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_rq_"))
        root = tmp / "root"
        for k in ("p1", "p2"):
            d = root / "papers" / k / "src"; d.mkdir(parents=True)
            for n in ("READY", "paper.md"):
                (d / n).write_text("x")
            (d / "meta.json").write_text("{}")
        O.jdump(root / "papers/p1/status.json", {"stage": "done", "state": "skipped", "prep_done": True})
        preps, codes = [], []

        def fake_prep(pp):
            preps.append(pp.key); pp.update(stage="prep", prep_done=True, n_targets=5, feasibility=3, state="prepared"); return True

        def fake_code(pp, kit):
            codes.append(pp.key); pp.update(stage="done", state="reproduced")
        saved = (O.stage_prep, O.process_code, O.time.sleep)
        real_sleep = time.sleep
        O.stage_prep, O.process_code = fake_prep, fake_code
        O.time.sleep = lambda s: real_sleep(0.05)
        O._stop.clear()
        try:
            threading.Thread(target=O.run_batch, args=(root, tmp / "sealed", tmp, [], 1, 1, 2, True), daemon=True).start()
            real_sleep(0.6)
            self.assertEqual((preps, codes), (["p2"], ["p2"]))
            O.jdump(root / "papers/p1/status.json", {"stage": "queued", "state": "queued"})
            real_sleep(0.9)
            self.assertEqual((preps, codes), (["p2", "p1"], ["p2", "p1"]))
        finally:
            O._stop.set(); real_sleep(0.2)
            O.stage_prep, O.process_code, O.time.sleep = saved
            O._stop.clear()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class AccessFlagTest(unittest.TestCase):
    def test_paper_folders_outside_work_are_flagged(self):
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_acc_"))
        try:
            log = tmp / "log"; log.mkdir()
            pdir = tmp / "papers" / "K1"
            (log / "codex.jsonl").write_text('{"command": "ls code && cat paper/paper.md"}')
            self.assertFalse(O.sealed_access(log, tmp / "sealed", pdir))
            for cmd in ("cat ../src/paper.md", f"rg 158.6 {pdir}/rounds/prep", "ls ../../", "cat ../runs_prev/1/x"):
                (log / "codex.jsonl").write_text('{"command": "%s"}' % cmd)
                self.assertTrue(O.sealed_access(log, tmp / "sealed", pdir), cmd)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SealSrcTest(unittest.TestCase):
    def test_full_text_moves_to_sealed_and_blind_leak_excluded(self):
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_seal_"))
        try:
            pp = O.Paper(tmp / "root", tmp / "sealed", "K1")
            (pp.src / "images").mkdir(parents=True)
            (pp.src / "paper.md").write_text("full text with result 352.91")
            (pp.src / "images" / "fig.jpg").write_bytes(b"x")
            self.assertEqual(O.full_text_dir(pp), pp.src)
            pp.prep.mkdir(parents=True)
            O.seal_src(pp)
            self.assertTrue((pp.src / "paper.md").read_text().startswith("SEALED:"))
            self.assertFalse((pp.src / "images").exists())
            self.assertEqual(O.full_text_dir(pp), pp.sealed / "src_full")
            self.assertIn("352.91", (pp.sealed / "src_full" / "paper.md").read_text())
            # blind copy still printing a target value -> that target is excluded
            (pp.prep / "paper_blind.md").write_text("inputs ... the loss is 352.91 kW")
            (pp.prep / "brief.md").write_text("b")
            O.jdump(pp.prep / "targets.json", {"targets": [{"id": "T1", "value": 352.91}, {"id": "T2", "value": 1.234}]})
            pp.dir.mkdir(parents=True, exist_ok=True)
            O.build_work(pp)
            t = json.loads((pp.prep / "targets.json").read_text())
            self.assertTrue(t["targets"][0].get("audit_excluded"))
            self.assertFalse(t["targets"][1].get("audit_excluded"))
            self.assertEqual(pp.status()["n_targets"], 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_supplied_files_sealed_after_prep(self):
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_sealsup_"))
        try:
            pp = O.Paper(tmp / "root", tmp / "sealed", "K3")
            (pp.src / "supplied" / "author_code").mkdir(parents=True)
            (pp.src / "paper.md").write_text("full text")
            (pp.src / "supplied" / "author_code" / "solve.py").write_text("print(1)")
            (pp.src / "supplied" / "MANIFEST.json").write_text("{}")
            self.assertEqual(O.supplied_dir(pp), pp.src / "supplied")
            pp.prep.mkdir(parents=True)
            O.seal_src(pp)
            self.assertFalse((pp.src / "supplied" / "author_code").exists())
            self.assertTrue((pp.sealed / "src_supplied" / "author_code" / "solve.py").exists())
            self.assertEqual(O.supplied_dir(pp), pp.sealed / "src_supplied")
            self.assertEqual(O._supplied_files(pp.src / "supplied"), [])
            self.assertEqual(json.loads((pp.src / "supplied" / "MANIFEST.json").read_text())["n_files"], 1)
            # re-staging new supplementary data into src/supplied wins again
            (pp.src / "supplied" / "case.csv").write_text("1,2")
            self.assertEqual(O.supplied_dir(pp), pp.src / "supplied")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_chance_matches_in_long_tables_do_not_count(self):
        # a long hourly price table holds most 4-digit prices; finding 30.54 there is not a leak
        rows = "\n".join(f"01/01 {h}:00,ZONE{z},{(h * 37 + z * 13) % 9000 / 100 + 10:.2f}" for h in range(400) for z in range(30))
        rows += "\n01/02 00:00,NPX,30.54\n01/02 01:00,HQ,31.82"
        tg = [{"id": "T1", "value": 30.54}, {"id": "T2", "value": 31.82}]
        self.assertFalse(O._Chance(rows).by == {})
        self.assertTrue(O._Chance(rows).likely("30.54"))
        self.assertFalse(O._value_in("30.54", rows, O._Chance(rows)))
        # a short result table with the same two values is still a leak
        small = "case,cost\nA,30.54\nB,31.82\n"
        self.assertFalse(O._Chance(small).likely("30.54"))
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_chance_"))
        try:
            (tmp / "prices.csv").write_text(rows)
            (tmp / "results.csv").write_text(small)
            self.assertEqual(O._supplied_leaks(tmp / "prices.csv", tg), [])
            self.assertEqual(sorted(O._supplied_leaks(tmp / "results.csv", tg)), ["T1", "T2"])
            pp = O.Paper(tmp / "root", tmp / "sealed", "K2")
            pp.prep.mkdir(parents=True)
            (pp.prep / "paper_blind.md").write_text("the paper text, results hidden")
            (pp.prep / "prices_blind.md").write_text(rows)
            (pp.prep / "brief.md").write_text("b")
            O.jdump(pp.prep / "targets.json", {"targets": tg + [{"id": "T3", "value": 7.5}]})
            pp.dir.mkdir(parents=True, exist_ok=True)
            O.build_work(pp)
            t = json.loads((pp.prep / "targets.json").read_text())
            self.assertFalse(any(x.get("audit_excluded") for x in t["targets"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
