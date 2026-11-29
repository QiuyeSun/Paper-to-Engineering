"""The visitor's own model API key and the reasoning-effort choice of an upload.

    python3 -m unittest studio.web.tests.test_agent_key        (from the worktree root)

Checks: a non-Codex model needs an API key; the key reaches the job runner through its environment only (never the
command line, job.json, logs, files or any GET); effort is validated and recorded; the orchestrator environment
selects Claude Code with the provider's endpoint; the orchestrator reads the one-off key file and deletes it.
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent
sys.path.insert(0, str(WEB))

import common  # noqa: E402
import jobrunner  # noqa: E402
import server as server_mod  # noqa: E402

KEY = "sk-AGENT-" + uuid.uuid4().hex + "Zz9Q"
PDF = b"%PDF-1.4\n% paper\n%%EOF\n"
MODELS = [
    {"id": "gpt-6.1-sol", "label": "Codex", "provider": "codex", "configured": True},
    {"id": "deepseek", "label": "DeepSeek", "provider": "deepseek", "api_model": "deepseek-chat",
     "base_url": "https://api.deepseek.com/anthropic"},
    {"id": "custom", "label": "自定义接口", "provider": "custom"},
]


def files_containing(root: Path, needle: str):
    b = needle.encode()
    return [str(p) for p in Path(root).rglob("*") if p.is_file() and b in p.read_bytes()]


class AgentKeyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_agent_"))
        cls.root = cls.tmp / "root"
        cfgp = cls.tmp / "config.json"
        cfgp.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "ssh"},
                                    "models": {"default": "gpt-6.1-sol", "effort_code": "medium", "available": MODELS}}))
        os.environ["AI4R_WEB_QUIET"] = "1"
        cls.launches = []
        cls._popen = server_mod.subprocess.Popen

        def rec_popen(cmd, *a, **kw):
            cls.launches.append({"cmd": list(cmd), "env": dict(kw.get("env") or {})})
            return cls._popen(cmd, *a, **kw)
        server_mod.subprocess.Popen = rec_popen
        cls.srv = server_mod.make_server(cls.root, 0, "127.0.0.1", str(cfgp))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        server_mod.subprocess.Popen = cls._popen
        for p in cls.srv.procs.values():
            try:
                p.wait(10)
            except Exception:  # noqa: BLE001
                p.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        out = (r.status, r.read())
        c.close()
        return out

    def upload(self, **fields):
        b = "----ai4r" + uuid.uuid4().hex
        fields.setdefault("prompt", "复现表 3")
        parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items()]
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"paper.pdf\"\r\n"
                     f"Content-Type: application/pdf\r\n\r\n".encode() + PDF + b"\r\n")
        parts.append(f"--{b}--\r\n".encode())
        return self.req("POST", "/api/jobs", b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"})

    def wait(self, jid, t=30):
        p = self.root / "uploads" / jid / "job.json"
        end = time.time() + t
        while time.time() < end:
            j = common.jload(p) or {}
            if j.get("state") in ("done", "failed") and not self.srv.job_alive(j):
                return j
            time.sleep(0.2)
        self.fail("job did not finish")

    def test_config_lists_efforts_and_key_needs(self):
        st, data = self.req("GET", "/api/config")
        c = json.loads(data)
        self.assertEqual([e["id"] for e in c["efforts"]], ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual(c["effort_default"], "medium")
        need = {m["id"]: m["needs_key"] for m in c["models"]}
        self.assertEqual(need, {"gpt-6.1-sol": False, "deepseek": True, "custom": True})

    def test_validation(self):
        self.assertEqual(self.upload(model="deepseek")[0], 400)                       # key missing
        self.assertEqual(self.upload(model="gpt-6.1-sol", effort="turbo")[0], 400)   # unknown effort
        self.assertEqual(self.upload(model="custom", agent_key=KEY, agent_model="m1")[0], 400)  # no base URL
        st, data = self.upload(model="custom", agent_key=KEY, agent_base_url="http://x.example/a", agent_model="m1")
        self.assertEqual(st, 400)                                                     # not https
        self.assertNotIn(KEY.encode(), data)

    def test_key_reaches_runner_env_only(self):
        n0 = len(self.launches)
        st, data = self.upload(model="deepseek", agent_key=KEY, effort="xhigh")
        self.assertEqual(st, 201, data)
        self.assertNotIn(KEY.encode(), data)
        jid = json.loads(data)["job_id"]
        launch = self.launches[n0]
        self.assertEqual(launch["env"].get(jobrunner.AGENT_KEY_ENV), KEY)
        self.assertFalse(any(KEY in c for c in launch["cmd"]))
        j = self.wait(jid)
        self.assertEqual((j["effort"], j["agent_key_hint"]), ("xhigh", "sk-…Zz9Q"))
        self.assertEqual(files_containing(self.root, KEY), [])
        for path in ("/api/jobs", f"/api/jobs/{jid}", "/api/config"):
            self.assertNotIn(KEY.encode(), self.req("GET", path)[1], path)
        # orchestrator environment for that job: Claude Code, provider endpoint and default model, chosen effort
        cfg = common.load_config(str(self.tmp / "config.json"))
        env = jobrunner._orch_env(jobrunner.Job(self.root, jid, cfg))
        self.assertEqual((env["AI4R_AGENT"], env["AI4R_MODEL"], env["AI4R_AGENT_BASE_URL"], env["AI4R_EFFORT_CODE"]),
                         ("claude", "deepseek-chat", "https://api.deepseek.com/anthropic", "xhigh"))
        self.assertNotIn(KEY, json.dumps(env))

    def test_codex_effort_default(self):
        st, data = self.upload(model="gpt-6.1-sol")
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        j = self.wait(jid)
        self.assertEqual(j["effort"], "medium")
        cfg = common.load_config(str(self.tmp / "config.json"))
        env = jobrunner._orch_env(jobrunner.Job(self.root, jid, cfg))
        self.assertEqual(env, {"AI4R_EFFORT_CODE": "medium", "AI4R_MODEL": "gpt-6.1-sol"})


class OrchestratorKeyFileTest(unittest.TestCase):
    def test_key_file_read_once_and_deleted(self):
        tmp = Path(tempfile.mkdtemp(prefix="ai4r_kf_"))
        try:
            kf = tmp / ".agent_key"
            kf.write_text(KEY)
            env = dict(os.environ, AI4R_AGENT="claude", AI4R_AGENT_KEY_FILE=str(kf))
            code = ("import sys; sys.path.insert(0, %r); import orchestrator as o; "
                    "print(o.AGENT, o.AGENT_KEY == %r, 'AI4R_AGENT_KEY_FILE' in __import__('os').environ)"
                    % (str(WEB.parent / "batch"), KEY))
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.stdout.split(), ["claude", "True", "False"], out.stderr[-500:])
            self.assertFalse(kf.exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
