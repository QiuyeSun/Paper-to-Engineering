"""Branch rules of the solve chain (studio/solve/route.py) and their wiring in runner.py, without servers or Codex.

    python -m unittest discover -s studio/solve/tests -t .        (from the repository root)
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from studio.solve import route, runner  # noqa: E402


def card(task="power_flow", carriers=("electric",), nc=True, wp=True, reason="", legacy=False):
    c = {"title_zh": "t", "task_type": task, "system": {"carriers": list(carriers)}}
    if not legacy:
        c["scope_check"] = {"network_computation": nc, "well_posed": wp, "reason_zh": reason}
    return c


def cand(key, fit, tier="reproduced", rank=1, **kw):
    return dict({"rank": rank, "key": key, "tier": tier, "fit": fit, "title": f"Paper about {key} method in detail"}, **kw)


def req(key=None, doi=None, title=None):
    return {"key": key, "doi": doi, "title": title or f"Paper about {key} method in detail", "why_zh": "w"}


DOSSIER = {"R1", "R2", "R3"}


def local(cov, cands, reqs=(), need_online=False):
    return {"coverage": cov, "candidates": list(cands), "fulltext_wanted": list(reqs), "need_online": need_online}


class ScopeGateTest(unittest.TestCase):
    def test_ill_posed_stops_with_card_reason(self):
        g = route.scope_gate(card(wp=False, reason="能量不守恒"))
        self.assertEqual((g["decision"], g["code"], g["reason_zh"]), ("stop", "ill_posed", "能量不守恒"))

    def test_two_signals_stop(self):
        g = route.scope_gate(card(task="other", nc=False))
        self.assertEqual((g["decision"], g["code"]), ("stop", "out_of_scope"))
        self.assertTrue(g["reason_zh"])  # default reason when the card gives none
        g = route.scope_gate(card(task="other", carriers=(), legacy=True))  # older cards without scope_check
        self.assertEqual(g["decision"], "stop")
        g = route.scope_gate(card(task="power_flow", carriers=(), nc=False))
        self.assertEqual(g["decision"], "stop")

    def test_single_signal_is_doubt(self):
        for c in (card(task="other"), card(nc=False), card(carriers=()), card(task=None)):
            self.assertEqual(route.scope_gate(c)["decision"], "doubt", c)

    def test_in_scope_continues(self):
        for c in (card(), card(legacy=True), card(task="optimal_flow", carriers=("Electricity", "thermal")),
                  card(task="energy_flow", carriers=("gas", "heat"), nc=None, wp=None)):
            self.assertEqual(route.scope_gate(c)["decision"], "continue", c)
        self.assertEqual(route.carriers(card(carriers=("Power", "cooling", "x"))), ["electric", "cold"])

    def test_bad_inputs(self):
        self.assertEqual(route.scope_gate(None)["decision"], "stop")  # no task type, no carrier
        self.assertEqual(route.scope_gate({"task_type": "power_flow", "system": {"carriers": ["electric"]},
                                           "scope_check": "yes"})["decision"], "continue")


class AfterRetrieveTest(unittest.TestCase):
    def r(self, c, loc, scope="auto"):
        return route.route_after_retrieve(c, loc, scope, dossier_keys=DOSSIER)

    def test_stop_for_every_scope(self):
        for scope in route_scopes():
            x = self.r(card(task="other", nc=False), local("solved", [cand("R1", 95)]), scope)
            self.assertEqual(x["branch"], "stop", scope)
            self.assertEqual(x["stop"]["code"], "out_of_scope")
            self.assertEqual(x["fulltext_now"], [])

    def test_doubt_stops_only_when_library_has_nothing(self):
        x = self.r(card(task="other"), local("not_found", [cand("L1", 20, "literature")], [req("L1")]))
        self.assertEqual((x["branch"], x["stop"]["code"]), ("stop", "out_of_scope_not_covered"))
        x = self.r(card(task="other"), local("partial", []))
        self.assertEqual(x["branch"], "stop")
        x = self.r(card(task="other"), local("partial", [cand("L1", 60, "literature")]))
        self.assertEqual((x["branch"], x["online"]), ("online", "full"))

    def test_solved_with_dossier_requests_nothing(self):
        loc = local("solved", [cand("R1", 92), cand("L1", 80, "literature", 2), cand("W1", 70, "wos_pool", 3)],
                    [req("L1"), req("W1")])
        x = self.r(card(), loc)
        self.assertEqual((x["branch"], x["online"], x["fulltext_now"]), ("local", "quick", []))
        self.assertEqual(len(x["dropped"]), 2)
        self.assertEqual([t["rule"] for t in x["trace"]], ["R1", "R2", "R5", "R5a"])

    def test_solved_literature_top_requests_only_it(self):
        loc = local("solved", [cand("L1", 90, "literature"), cand("R1", 85, rank=2), cand("L2", 70, "literature", 3)],
                    [req("L2"), req("L1")])
        x = self.r(card(), loc)
        self.assertEqual(x["branch"], "fulltext")
        self.assertEqual([q["key"] for q in x["fulltext_now"]], ["L1"])
        self.assertEqual([d["key"] for d in x["dropped"]], ["L2"])

    def test_solved_literature_top_not_requested(self):
        x = self.r(card(), local("solved", [cand("L1", 90, "literature")], [req("L9")]))
        self.assertEqual((x["branch"], x["fulltext_now"]), ("local", []))

    def test_weak_solved_is_partial(self):
        for loc in (local("solved", [cand("R1", 70)]), local("solved", [cand("R1", 90)], need_online=True),
                    local("unknown", [cand("R1", 90)])):
            x = self.r(card(), loc)
            self.assertEqual((x["branch"], x["online"], x["deferred"]), ("online", "full", True))

    def test_not_found_goes_online_first(self):
        x = self.r(card(), local("not_found", [cand("L1", 30, "literature")], [req("L1")]))
        self.assertEqual((x["branch"], x["online"], x["fulltext_now"]), ("online", "full", []))
        self.assertEqual(x["dropped"][0]["key"], "L1")
        x = self.r(card(), local("not_found", [cand("L1", 30, "literature")], [req("L1")]), "local")
        self.assertEqual((x["branch"], x["online"], x["fulltext_now"]), ("local", "none", []))

    def test_partial_local_scope_selects_now(self):
        x = self.r(card(), local("partial", [cand("L1", 70, "literature")], [req("L1")]), "local")
        self.assertEqual((x["branch"], [q["key"] for q in x["fulltext_now"]]), ("fulltext", ["L1"]))

    def test_online_scope_full_search(self):
        x = self.r(card(), local("solved", [cand("R1", 95)]), "online")
        self.assertEqual((x["branch"], x["online"]), ("online", "full"))

    def test_dossier_keys_beat_tier_labels(self):
        loc = local("solved", [cand("X9", 95, "reproduced")], [req("X9")])  # labelled reproduced, not in methods.jsonl
        self.assertEqual(self.r(card(), loc)["branch"], "fulltext")
        self.assertEqual(route.route_after_retrieve(card(), loc, "auto")["branch"], "local")  # no library: tier label


def route_scopes():
    return ("auto", "local", "online", "novel")


class PlanFulltextTest(unittest.TestCase):
    def p(self, loc, onl=None, scope="auto", **kw):
        return route.plan_fulltext(loc, onl, scope, DOSSIER, **kw)

    def test_not_found_selects_among_online(self):
        loc = local("not_found", [cand("L1", 40, "literature")], [req("L1")])
        onl = {"candidates": [{"rank": 1, "doi": "10.1/a", "title": "Online paper number one", "fit": 80},
                              {"rank": 2, "doi": "10.1/b", "title": "Online paper number two", "fit": 60}],
               "fulltext_wanted": [req("doi:10.1/b", "10.1/b", "Online paper number two"),
                                   req("doi:10.1/a", "10.1/a", "Online paper number one")]}
        x = self.p(loc, onl)
        self.assertEqual([q["doi"] for q in x["requests"]], ["10.1/a"])
        self.assertEqual({d["key"] for d in x["dropped"]}, {"L1", "doi:10.1/b"})
        self.assertEqual(self.p(loc, {"candidates": onl["candidates"]})["requests"], [])  # not requested
        self.assertEqual(self.p(loc, None)["requests"], [])  # nothing found online

    def test_solved_available_needs_clear_margin(self):
        loc = local("solved", [cand("R1", 85)], [])
        onl = {"candidates": [{"doi": "10.1/a", "title": "Online paper number one", "fit": 94}],
               "fulltext_wanted": [{"key": "doi:10.1/a", "title": "Online paper number one"}]}
        x = self.p(loc, onl)
        self.assertEqual((x["requests"], x["selected"][0]["key"]), ([], "R1"))
        onl["candidates"][0]["fit"] = 95
        x = self.p(loc, onl)
        self.assertEqual([q["key"] for q in x["requests"]], ["doi:10.1/a"])

    def test_partial_best_of_both_ties_local(self):
        loc = local("partial", [cand("L1", 80, "literature")], [req("L1")])
        onl = {"candidates": [{"doi": "10.1/a", "title": "Online paper number one", "fit": 80}],
               "fulltext_wanted": [{"doi": "10.1/a", "title": "Online paper number one"}]}
        x = self.p(loc, onl)
        self.assertEqual(([q["key"] for q in x["requests"]], x["selected"][0]["source"]), (["L1"], "local"))
        onl["candidates"][0]["fit"] = 81
        self.assertEqual([q["doi"] for q in self.p(loc, onl)["requests"]], ["10.1/a"])

    def test_partial_reproduced_best_needs_nothing(self):
        loc = local("partial", [cand("R2", 70), cand("L1", 65, "literature", 2)], [req("L1")])
        x = self.p(loc, {})
        self.assertEqual(x["requests"], [])
        self.assertEqual(x["dropped"][0]["reason_zh"], "不是选定方法的论文")

    def test_novel_selects_two_and_dedupes(self):
        loc = local("partial", [cand("L1", 80, "literature"), cand("L2", 75, "literature", 2), cand("L3", 70, "literature", 3)],
                    [req("L1"), req("L2"), req("L3")])
        onl = {"candidates": [], "fulltext_wanted": [req(None, None, "Paper about L1 method in detail")]}
        x = self.p(loc, onl, "novel")
        self.assertEqual([q["key"] for q in x["requests"]], ["L1", "L2"])
        self.assertEqual(sorted(d["reason_zh"] for d in x["dropped"]), ["不是选定方法的论文", "重复请求"])

    def test_delivered_counts_as_present_and_stopped(self):
        loc = local("solved", [cand("L1", 90, "literature")], [req("L1")])
        self.assertEqual(self.p(loc, delivered=[{"key": "L1", "state": "delivered_user"}])["requests"], [])
        self.assertEqual(self.p(loc, stopped=True)["requests"], [])
        self.assertEqual(len(self.p(loc)["requests"]), 1)


class RunnerWiringTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai4r_route_test_"))
        lib = self.root / "solver" / "library"
        lib.mkdir(parents=True)
        (lib / "methods.jsonl").write_text("".join(json.dumps({"key": k, "tier": "reproduced"}) + "\n" for k in sorted(DOSSIER)))
        self.cfg = {"solve": {"mode": "local", "simulate_uploads": False}}

    def make(self, sid, scope="auto"):
        runner.create(self.root, sid, "测试问题描述足够长", [], {"scope": scope}, self.cfg)
        # These routing fixtures supply the original six-step job and its four agent outputs.
        names = ("intake", "analyze", "retrieve", "online", "fulltext", "synthesize")
        runner.locked_mutate(self.root, sid, lambda j: j.update(steps=[s for s in j["steps"] if s["name"] in names]))
        return runner.solve_dir(self.root, sid)

    def fake(self, outputs):
        calls = []

        def agent_step(job, step, web=False):
            calls.append(step)
            data = outputs[step]
            p = job.dir / runner.OUTPUTS[step]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data, {"wall_s": 0, "tokens": 0}
        saved = (runner.agent_step, runner.sync_library)
        runner.agent_step, runner.sync_library = agent_step, (lambda job: "lib")
        self.addCleanup(lambda: setattr(runner, "agent_step", saved[0]) or setattr(runner, "sync_library", saved[1]))
        return calls

    def test_out_of_scope_stops_after_analyze(self):
        d = self.make("rt001", scope="novel")
        calls = self.fake({"analyze": card(task="other", nc=False, reason="不涉及网络潮流计算")})
        self.assertEqual(runner.run(self.root, "rt001", self.cfg), 0)
        j = runner.load(self.root, "rt001")
        self.assertEqual(calls, ["analyze"])
        self.assertEqual((j["state"], j["stopped"]["code"], j["stopped"]["after"]), ("done", "out_of_scope", "analyze"))
        st = {s["name"]: s for s in j["steps"]}
        self.assertEqual([st[n]["state"] for n in ("retrieve", "online", "fulltext", "synthesize")], ["skipped"] * 4)
        self.assertIn("不涉及网络潮流计算", st["synthesize"]["detail"])
        self.assertEqual(json.loads((d / "out" / "route.json").read_text())["after_analyze"]["branch"], "stop")
        self.assertFalse((d / "out" / "solution.json").exists())

    def test_doubt_not_found_stops_after_retrieve(self):
        self.make("rt002")
        calls = self.fake({"analyze": card(task="other"), "retrieve": local("not_found", [])})
        runner.run(self.root, "rt002", self.cfg)
        j = runner.load(self.root, "rt002")
        self.assertEqual(calls, ["analyze", "retrieve"])
        self.assertEqual((j["stopped"]["code"], j["route"]["after_retrieve"]["branch"]), ("out_of_scope_not_covered", "stop"))

    def test_force_continue_overrides_stop(self):
        self.make("rt003")
        runner.locked_mutate(self.root, "rt003", lambda j: j.update(force_continue=True))
        calls = self.fake({"analyze": card(task="other", nc=False), "retrieve": local("solved", [cand("R1", 95)]),
                           "online": {"candidates": []}, "synthesize": {"answer_type": "existing_method"}})
        runner.run(self.root, "rt003", self.cfg)
        j = runner.load(self.root, "rt003")
        self.assertEqual(calls, ["analyze", "retrieve", "online", "synthesize"])
        self.assertNotIn("stopped", j)
        self.assertEqual(j["route"]["after_analyze"]["overridden_stop"]["code"], "out_of_scope")

    def test_solved_runs_to_the_end_without_requests(self):
        self.make("rt004")
        calls = self.fake({"analyze": card(), "retrieve": local("solved", [cand("R1", 92), cand("L1", 80, "literature", 2)], [req("L1")]),
                           "online": {"candidates": [], "fulltext_wanted": []}, "synthesize": {"answer_type": "existing_method"}})
        self.assertEqual(runner.run(self.root, "rt004", self.cfg), 0)
        j = runner.load(self.root, "rt004")
        self.assertEqual(calls, ["analyze", "retrieve", "online", "synthesize"])
        self.assertEqual((j["state"], j["fulltext"], j["quick_online"]), ("done", [], True))
        self.assertEqual(j["route"]["after_retrieve"]["branch"], "local")
        self.assertEqual(j["route"]["fulltext"]["dropped"][0]["key"], "L1")

    def test_waiting_for_the_selected_paper_only_and_plan_is_stable(self):
        self.make("rt005")
        self.fake({"analyze": card(), "retrieve": local("partial", [cand("L1", 80, "literature"), cand("L2", 60, "literature", 2)],
                                                       [req("L1"), req("L2")]),
                   "online": {"candidates": [], "fulltext_wanted": []}, "synthesize": {"answer_type": "existing_method"}})
        runner.run(self.root, "rt005", self.cfg)
        j = runner.load(self.root, "rt005")
        self.assertEqual(j["state"], "waiting_fulltext")
        self.assertEqual([(x["id"], x["key"], x["state"]) for x in j["fulltext"]], [("F1", "L1", "requested")])
        plan_t = j["route"]["fulltext"]["t"]
        runner.locked_mutate(self.root, "rt005", lambda jj: jj.update(state="queued", skip_fulltext=True))
        runner.run(self.root, "rt005", self.cfg, "fulltext")
        j = runner.load(self.root, "rt005")
        self.assertEqual((j["state"], j["route"]["fulltext"]["t"]), ("done", plan_t))  # the plan was reused

    def test_legacy_job_keeps_every_request(self):
        d = self.make("rt006")
        runner.locked_mutate(self.root, "rt006", lambda j: j.pop("route"))
        (d / "out").mkdir(exist_ok=True)
        (d / "out" / "local_candidates.json").write_text(json.dumps(local("solved", [cand("R1", 95)], [req("L1"), req("L2")])))
        job = runner.SolveJob(self.root, "rt006", self.cfg)
        self.assertEqual([x["key"] for x in runner.fulltext_requests(job, job.get())], ["L1", "L2"])

    def test_need_online_unchanged(self):
        d = self.make("rt007")
        (d / "out").mkdir(exist_ok=True)
        job = runner.SolveJob(self.root, "rt007", self.cfg)
        for loc, quick in ((local("solved", [cand("R1", 80)]), True), (local("solved", [cand("R1", 74)]), False),
                           (local("partial", [cand("R1", 99)]), False)):
            (d / "out" / "local_candidates.json").write_text(json.dumps(loc))
            self.assertTrue(runner.need_online(job))
            self.assertEqual(job.get()["quick_online"], quick)
        runner.locked_mutate(self.root, "rt007", lambda j: j.update(scope="local"))
        self.assertFalse(runner.need_online(job))


if __name__ == "__main__":
    unittest.main()
