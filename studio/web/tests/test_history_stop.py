"""2026-12-01 meeting: conversation history (owner-scoped by an anonymous visitor cookie) and the stop button.

A real server runs on a temp root; "running" jobs are stand-in processes whose command lines carry the job id (as the
real runners' do), each with a child in its own session (as the agent wrappers are).  Visitors are made non-internal
with an X-Forwarded-For header; requests without it count as the server machine itself.
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from studio.web import history

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
PY = sys.executable
SLEEPER = ("import subprocess, sys, time\n"
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)\n"
           "open(sys.argv[-1], 'w').write(str(c.pid))\n"
           "time.sleep(120)\n")


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


@unittest.skipIf(os.name == "nt", "process-tree checks use ps")
class HistoryStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="p2e_hist_test_"))
        cls.root = cls.tmp / "root"
        (cls.root / "solve").mkdir(parents=True)
        (cls.root / "uploads").mkdir(parents=True)
        (cls.root / "papers").mkdir(parents=True)
        cls.cfg = cls.tmp / "config.json"
        # solve.mode local with a codex that does not exist: a retried job fails fast inside the temp root
        cls.cfg.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "dry"},
                                       "solve": {"mode": "local", "codex": str(cls.tmp / "no-codex")}}))
        cls.port = free_port()
        cls.log = open(cls.tmp / "server.log", "wb")
        cls.proc = subprocess.Popen([PY, "-m", "studio.web.server", "--root", str(cls.root), "--port", str(cls.port),
                                     "--config", str(cls.cfg)], cwd=str(REPO), env=dict(os.environ, AI4R_WEB_QUIET="1"),
                                    stdout=subprocess.DEVNULL, stderr=cls.log)
        for _ in range(100):
            try:
                if cls.req("GET", "/api/health")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        cls.sleepers = []

    @classmethod
    def tearDownClass(cls):
        for p in cls.sleepers:
            try:
                p.kill()
            except OSError:
                pass
        cls.proc.terminate()
        try:
            cls.proc.wait(5)
        except Exception:
            cls.proc.kill()
        cls.log.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def req(cls, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=20)
        hdrs = dict(headers or {})
        if body is not None:
            hdrs["Content-Length"] = str(len(body))
        c.request(method, path, body=body, headers=hdrs)
        r = c.getresponse()
        data = r.read()
        out = (r.status, data, dict(r.getheaders()))
        c.close()
        return out

    def visitor(self):
        """A fresh browser seen through the reverse proxy: its cookie header."""
        st, data, h = self.req("GET", "/api/history", headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(data)["items"], [])
        sc = h.get("Set-Cookie", "")
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Lax", sc)
        tok = sc.split(";")[0].split("=", 1)[1]
        return {"Cookie": f"{history.COOKIE}={tok}", "X-Forwarded-For": "203.0.113.9"}, history.owner_of(tok)

    def sleeper(self, *needles):
        pidfile = self.tmp / f"child_{len(self.sleepers)}.pid"
        p = subprocess.Popen([PY, "-c", SLEEPER, *needles, str(pidfile)], start_new_session=True)
        self.sleepers.append(p)
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text():
                break
            time.sleep(0.05)
        return p, int(pidfile.read_text())

    def solve_job(self, sid, owner, state="running", pid=None, turns=None):
        d = self.root / "solve" / sid
        (d / "out").mkdir(parents=True, exist_ok=True)
        steps = [{"name": "intake", "label": "整理问题与附件", "state": "done"},
                 {"name": "analyze", "label": "问题分析", "state": "running" if state == "running" else "done"},
                 {"name": "retrieve", "label": "本地方法库检索", "state": "pending" if state == "running" else "done"}]
        j = {"id": sid, "kind": "solve", "created": "2026-12-03T09:00:00+08:00", "updated": "2026-12-03T09:00:00+08:00",
             "state": state, "problem": "研究对象：环状热网。求解断管后的潮流。", "scope": "auto", "steps": steps, "log": [],
             "fulltext": [], "pid": pid, "owner": owner, "turns": turns or []}
        (d / "job.json").write_text(json.dumps(j, ensure_ascii=False))
        return d

    def repro_job(self, jid, owner, pid=None):
        d = self.root / "uploads" / jid
        d.mkdir(parents=True, exist_ok=True)
        steps = [{"name": n, "label_zh": n, "state": "done"} for n in ("parse", "stage", "dispatch")]
        steps.append({"name": "track", "label_zh": "跟踪复现进度", "state": "running"})
        j = {"id": jid, "created": "2026-12-03T10:00:00+08:00", "updated": "2026-12-03T10:00:00+08:00", "state": "running",
             "filename": "heat paper.md", "ext": ".md", "prompt": "", "steps": steps, "log": [], "pid": pid, "owner": owner,
             "key": None, "dry": True}
        (d / "job.json").write_text(json.dumps(j, ensure_ascii=False))
        return d

    def post(self, path, hdrs=None, body=b""):
        st, data, _ = self.req("POST", path, body, dict(hdrs or {}, **{"Content-Type": "application/json", "X-AI4R": "1"}))
        return st, (json.loads(data) if data else None)

    def test_history_is_owner_scoped(self):
        a, oa = self.visitor()
        b, ob = self.visitor()
        self.assertNotEqual(oa, ob)
        self.solve_job("s26120301000001aa", oa, state="done")
        self.repro_job("2612030100000aaa01", oa)
        self.solve_job("s26120301000002bb", ob, state="done")
        self.solve_job("s26120301000003cc", None, state="done")  # created before owners were recorded
        ids = lambda h: [(x["kind"], x["id"]) for x in json.loads(self.req("GET", "/api/history", headers=h)[1])["items"]]
        mine = ids(a)
        self.assertIn(("solve", "s26120301000001aa"), mine)
        self.assertIn(("repro", "2612030100000aaa01"), mine)
        self.assertNotIn(("solve", "s26120301000002bb"), mine)
        self.assertNotIn(("solve", "s26120301000003cc"), mine)
        self.assertEqual(ids(b), [("solve", "s26120301000002bb")])
        # the server machine itself (no proxy headers) also lists the owner-less job
        self.assertIn(("solve", "s26120301000003cc"), ids({}))
        # listings and views never carry the owner hash; visitors' task lists are scoped the same way
        st, data, _ = self.req("GET", "/api/jobs", headers=b)
        self.assertEqual(json.loads(data), [])
        st, data, _ = self.req("GET", "/api/solve", headers=b)
        self.assertEqual([r["id"] for r in json.loads(data)], ["s26120301000002bb"])
        st, data, _ = self.req("GET", "/api/jobs/2612030100000aaa01", headers=a)
        self.assertNotIn(oa.encode(), data)
        self.assertTrue(json.loads(data)["mine"])
        self.assertFalse(json.loads(self.req("GET", "/api/jobs/2612030100000aaa01", headers=b)[1])["mine"])
        # hide: only one's own items, only from one's own list
        st, _ = self.post("/api/history/hide", b, json.dumps({"kind": "solve", "id": "s26120301000001aa"}).encode())
        self.assertEqual(st, 404)
        st, _ = self.post("/api/history/hide", a, json.dumps({"kind": "solve", "id": "s26120301000001aa"}).encode())
        self.assertEqual(st, 200)
        self.assertNotIn(("solve", "s26120301000001aa"), ids(a))
        self.assertTrue((self.root / "solve" / "s26120301000001aa" / "job.json").is_file())  # nothing is deleted
        st, _ = self.post("/api/history/hide", a, b'{"kind": "x", "id": "../.."}')
        self.assertEqual(st, 400)

    def test_stop_solve_owner_only(self):
        a, oa = self.visitor()
        b, _ = self.visitor()
        sid = "s26120302000001aa"
        p, child = self.sleeper("studio.solve", sid)
        self.solve_job(sid, oa, pid=p.pid)
        item = next(x for x in json.loads(self.req("GET", "/api/history", headers=a)[1])["items"] if x["id"] == sid)
        self.assertEqual(item["state"], "running")
        self.assertEqual(self.post(f"/api/solve/{sid}/stop", b)[0], 403)
        self.assertEqual(self.post(f"/api/solve/{sid}/stop", {"X-Forwarded-For": "203.0.113.9"})[0], 403)
        self.assertEqual(self.post(f"/api/solve/{sid}/ask", b)[0], 403)  # follow-ups too: owner only
        self.assertTrue(alive(p.pid))
        st, r = self.post(f"/api/solve/{sid}/stop", a)
        self.assertEqual((st, r["state"]), (200, "stopped"))
        p.wait(5)
        for _ in range(50):
            if not alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(alive(child), "the agent in its own session must be stopped too")
        j = json.loads((self.root / "solve" / sid / "job.json").read_text())
        self.assertEqual(j["state"], "stopped")
        self.assertEqual([s["state"] for s in j["steps"]], ["done", "stopped", "pending"])
        self.assertEqual(j["user_stopped"]["step"], "analyze")
        v = json.loads(self.req("GET", f"/api/solve/{sid}", headers=a)[1])
        self.assertTrue(v["mine"])
        self.assertFalse(json.loads(self.req("GET", f"/api/solve/{sid}", headers=b)[1])["mine"])
        item = next(x for x in json.loads(self.req("GET", "/api/history", headers=a)[1])["items"] if x["id"] == sid)
        self.assertEqual(item["state"], "stopped")
        self.assertEqual(self.post(f"/api/solve/{sid}/stop", a)[0], 409)  # nothing is running any more
        # continue from the stopped step (the stand-in runner then fails fast: no method library in the temp root)
        self.assertEqual(self.post(f"/api/solve/{sid}/retry", b)[0], 403)
        st, r = self.post(f"/api/solve/{sid}/retry", a)
        self.assertEqual((st, r["from_step"]), (200, "analyze"))
        for _ in range(100):
            j = json.loads((self.root / "solve" / sid / "job.json").read_text())
            if j["state"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        self.assertNotIn("user_stopped", j)

    def test_stop_turn_and_retry_turn(self):
        a, oa = self.visitor()
        sid = "s26120303000001aa"
        p, _ = self.sleeper("studio.solve", sid)
        d = self.solve_job(sid, oa, state="turn_running", pid=p.pid,
                           turns=[{"n": 1, "user": "负荷增至 1.5 倍时能否收敛", "mode": "ask", "state": "running"}])
        (d / "out" / "solution.json").write_text("{}")
        st, r = self.post(f"/api/solve/{sid}/stop", a)
        self.assertEqual(st, 200)
        j = json.loads((d / "job.json").read_text())
        self.assertEqual((j["state"], j["turns"][0]["state"], j["user_stopped"]["turn"]), ("stopped", "stopped", 1))
        st, r = self.post(f"/api/solve/{sid}/retry", a)
        self.assertEqual((st, r.get("turn")), (200, 1))

    def test_stop_repro_job(self):
        a, oa = self.visitor()
        b, _ = self.visitor()
        jid = "2612030400000aaa01"
        p, child = self.sleeper("jobrunner.py", jid)
        self.repro_job(jid, oa, pid=p.pid)
        self.assertEqual(self.post(f"/api/jobs/{jid}/stop", b)[0], 403)
        self.assertEqual(self.post(f"/api/jobs/{jid}/retry", b)[0], 403)
        st, r = self.post(f"/api/jobs/{jid}/stop", a)
        self.assertEqual((st, r["state"]), (200, "stopped"))
        p.wait(5)
        for _ in range(50):
            if not alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(alive(child))
        v = json.loads(self.req("GET", f"/api/jobs/{jid}", headers=a)[1])
        self.assertEqual(v["state"], "stopped")
        self.assertEqual(v["steps"][-1]["state"], "stopped")
        self.assertEqual(self.post(f"/api/jobs/{jid}/stop", a)[0], 409)
        st, r = self.post(f"/api/jobs/{jid}/retry", a)
        self.assertEqual((st, r["from_step"]), (200, "dispatch"))  # the orchestrator is started again

    def test_stop_unknown_and_foreign_pid(self):
        a, oa = self.visitor()
        self.assertEqual(self.post("/api/solve/nojob99/stop", a)[0], 404)
        self.assertEqual(self.post("/api/jobs/nojob99/stop", a)[0], 404)
        # a pid that does not belong to the job (reused) is never signalled
        other = subprocess.Popen([PY, "-c", "import time; time.sleep(60)"])
        self.sleepers.append(other)
        sid = "s26120305000001aa"
        self.solve_job(sid, oa, pid=other.pid)
        self.assertEqual(self.post(f"/api/solve/{sid}/stop", a)[0], 200)
        self.assertTrue(alive(other.pid))

    def test_ownerless_job_refuses_remote_actions(self):
        """Older jobs and featured cases have no owner: remote visitors may not ask, retry or reproduce on them."""
        a, _ = self.visitor()
        sid = "s26120307000001aa"
        self.solve_job(sid, None, state="done")
        for act in ("ask", "retry", "continue", "reproduce"):
            self.assertEqual(self.post(f"/api/solve/{sid}/{act}", a, b'{"message": "x"}')[0], 403, act)
        jid = "26120307000001bb"
        self.repro_job(jid, None)
        self.assertEqual(self.post(f"/api/jobs/{jid}/retry", a)[0], 403)

    def test_stale_agent_pid_file_removed_and_not_signalled(self):
        """A stopped step never writes rc: its pid file is removed, and a pid running elsewhere is never signalled."""
        a, oa = self.visitor()
        sid = "s26120308000001aa"
        d = self.solve_job(sid, oa)
        other = subprocess.Popen([PY, "-c", "import time; time.sleep(60)  # logs/T2/pid"], cwd=str(self.tmp))
        self.sleepers.append(other)
        (d / "logs" / "T2").mkdir(parents=True)
        (d / "logs" / "T2" / "pid").write_text(str(other.pid))
        self.assertEqual(self.post(f"/api/solve/{sid}/stop", a)[0], 200)
        self.assertTrue(alive(other.pid), "a process outside the job directory must not be stopped")
        self.assertFalse((d / "logs" / "T2" / "pid").exists())

    def test_remote_agent_stop_checks_cwd(self):
        cmd = history.REMOTE_AGENTS.replace("SIG", "KILL")
        self.assertIn("/proc/", cmd)
        self.assertIn('rm -f "$f"', cmd)
        self.assertNotIn('rm -f', history.REMOTE_AGENTS.replace("SIG", "TERM").replace('[ TERM = KILL ] && rm -f', ''))

    def test_cross_site_stop_refused(self):
        a, oa = self.visitor()
        sid = "s26120306000001aa"
        self.solve_job(sid, oa)
        st, _ = self.post(f"/api/solve/{sid}/stop", dict(a, Origin="https://evil.example"))
        self.assertEqual(st, 403)


class OwnerHelpersTest(unittest.TestCase):
    def test_cookie_and_owner(self):
        t = history.new_token()
        self.assertEqual(history.token_from_cookie(f"a=1; {history.COOKIE}={t}; b=2"), t)
        self.assertIsNone(history.token_from_cookie(f"{history.COOKIE}=../../x"))
        self.assertEqual(len(history.owner_of(t)), 32)
        self.assertNotIn(t, history.owner_of(t))
        self.assertIsNone(history.owner_of("short"))
        self.assertIn("Secure", history.cookie_header(t, True))
        self.assertTrue(history.visible({"owner": "x"}, "x", False))
        self.assertFalse(history.visible({"owner": "x"}, "y", True))
        self.assertTrue(history.visible({}, None, True))
        self.assertFalse(history.visible({}, "x", False))
        self.assertTrue(history.controllable({"owner": "x"}, None, True))

    def test_states(self):
        self.assertEqual(history.solve_state({"state": "turn_running"}, None), "running")
        self.assertEqual(history.solve_state({"state": "running"}, False), "error")
        self.assertEqual(history.solve_state({"state": "waiting_fulltext"}, None), "waiting")
        self.assertEqual(history.job_state({"state": "failed"}, None), "error")
        self.assertEqual(history.job_state({"state": "running"}, True), "running")


if __name__ == "__main__":
    unittest.main(verbosity=2)
