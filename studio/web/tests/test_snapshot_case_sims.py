"""仿真验证 in the read-only snapshot: the case JSON keeps its "sim" field, the figures it names are exported as
/files/_cases/<CASE_ID>/sim/<name>.png (missing / non-PNG / foreign-route figures dropped from the JSON), and the
ModelScope app serves them as image/png.

    python -m unittest studio.web.tests.test_snapshot_case_sims -v      (from the worktree root)
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from studio.web.tests.test_snapshot_packages import ex, ms_app

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 2


def routes():
    sim = {"status": "pass", "title": "示例仿真验证", "metrics": [{"name": "迭代次数", "value": 4, "unit": "次", "note": ""}],
           "checks": [{"name": "收敛", "ok": True, "detail": ""}], "conclusion": "结论。",
           "figures": [{"name": "a.png", "url": "/files/_cases/case_demo/sim/a.png", "caption": "收敛过程"},
                       {"name": "gone.png", "url": "/files/_cases/case_demo/sim/gone.png", "caption": None},
                       {"name": "txt.png", "url": "/files/_cases/case_demo/sim/txt.png", "caption": None},
                       {"name": "x.png", "url": "/files/_cases/case_other/sim/x.png", "caption": None}]}
    return {"/api/health": {"papers": 0, "version": "t"}, "/api/overview": {"activity": []}, "/api/v2/meta": {},
            "/api/v2/papers": [], "/api/v2/showcase": [], "/api/compare": {}, "/api/config": {"models": []},
            "/api/cases": [{"id": "case_demo", "job": None, "sim": {"status": "pass", "title": "示例仿真验证"}},
                           {"id": "case_bad", "job": None, "sim": None}],
            "/api/solve": [], "/api/cases/case_demo": {"id": "case_demo", "events": [], "sim": sim},
            "/api/cases/case_bad": {"id": "case_bad", "events": [], "sim": {"status": "weird"}},
            "/files/_cases/case_demo/sim/a.png": PNG, "/files/_cases/case_demo/sim/txt.png": b"not a png",
            "/files/_cases/case_other/sim/x.png": PNG}


class FakeStudio(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, table):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(h):
                obj = table.get(h.path.split("?")[0])
                if isinstance(obj, bytes):
                    body, ct = obj, "image/png"
                else:
                    body, ct = json.dumps(obj if obj is not None else {"error": "nf"}).encode(), "application/json; charset=utf-8"
                h.send_response(200 if obj is not None else 404)
                h.send_header("Content-Type", ct)
                h.send_header("Content-Length", str(len(body)))
                h.end_headers()
                h.wfile.write(body)
        super().__init__(("127.0.0.1", 0), H)


class SnapshotCaseSimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p2e_snap_sim_"))
        self.out = self.tmp / "out"
        self.srv = FakeStudio(routes())
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sim_figures_exported_and_served(self):
        base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ex.main(["--base", base, "--out", str(self.out), "--no-packages", "--no-mcp-bundle", "--workers", "2"])
        self.assertEqual(rc, 0)
        man = json.loads((self.out / "snapshot" / "manifest.json").read_text(encoding="utf-8"))["routes"]
        self.assertEqual(man["/files/_cases/case_demo/sim/a.png"]["type"], "image/png")
        for r in ("/files/_cases/case_demo/sim/gone.png", "/files/_cases/case_demo/sim/txt.png",
                  "/files/_cases/case_other/sim/x.png"):
            self.assertNotIn(r, man)
        site = self.out / "snapshot" / "site"
        cd = json.loads((site / "api/cases/case_demo.json").read_text(encoding="utf-8"))
        self.assertEqual([f["name"] for f in cd["sim"]["figures"]], ["a.png"])
        self.assertEqual(cd["sim"]["status"], "pass")
        self.assertIsNone(json.loads((site / "api/cases/case_bad.json").read_text(encoding="utf-8"))["sim"])
        lst = json.loads((site / "api/cases.json").read_text(encoding="utf-8"))
        self.assertEqual(lst[0]["sim"], {"status": "pass", "title": "示例仿真验证"})

        snap = ms_app.Snapshot(self.out / "snapshot.zip")
        self.assertEqual(snap.verify(), 0)
        srv = ms_app.Server(("127.0.0.1", 0), snap, quiet=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
            c.request("GET", "/files/_cases/case_demo/sim/a.png")
            resp = c.getresponse()
            data = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Type"), "image/png")
            self.assertEqual(data, PNG)
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()
            snap.zip.close()


if __name__ == "__main__":
    unittest.main()
