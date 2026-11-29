"""MinerU cloud API in the upload pipeline, and the handling of the user's own MinerU API key.

    python3 -m pytest -q studio/web/tests/test_mineru_key.py        (from the worktree root)

mineru_api.parse is monkeypatched (no network).  Checks: api mode / a per-job key parse the paper and the
supplementary PDFs through the API; the key never reaches job.json, logs, any file of the job or any GET
response; a failing API falls back to the server MinerU (ssh / local) or fails the step with the hint; the
`mineru_key` form field reaches the job runner through its environment only (and survives a retry while the
server lives).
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
import mineru_api  # noqa: E402
import server as server_mod  # noqa: E402

KEY = "sk-TESTKEY-" + uuid.uuid4().hex + "zCkL"
KEY2 = "sk-OTHERKEY-" + uuid.uuid4().hex + "Q9x2"
PDF = b"%PDF-1.4\n% main paper\n%%EOF\n"
SUPP = b"%PDF-1.4\n% supporting information\n%%EOF\n"


def files_containing(root: Path, needle: str):
    b = needle.encode()
    return [str(p) for p in Path(root).rglob("*") if p.is_file() and b in p.read_bytes()]


class FakeParse:
    """Stand-in for mineru_api.parse: records the call and writes the MinerU output layout."""

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, pdf, outdir, key, model="vlm", timeout_s=1800, log=None, poll_s=10):
        self.calls.append({"pdf": Path(pdf).name, "key": key, "model": model})
        if self.fail:
            raise self.fail
        outdir = Path(outdir)
        (outdir / "images").mkdir(parents=True, exist_ok=True)
        (outdir / "markdown.md").write_text(f"# Cloud parsed {Path(pdf).stem}\n\ntext 2021\n", encoding="utf-8")
        (outdir / "images" / "f1.png").write_bytes(b"\x89PNG fake")
        if log:
            log("MinerU 云端状态：done")
        return f"MinerU 云端 API 解析完成（{model}，1 秒）"


class RunnerApiModeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ai4r_mineru_api_"))
        self.cfg = common.load_config(str(self.tmp / "none.json"))
        self.cfg["compute"]["mode"] = "local"  # not dry: parsing really runs (only step_parse is called)
        self._orig = mineru_api.parse

    def tearDown(self):
        mineru_api.parse = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, jid, hint=True):
        jobrunner.create_job(self.tmp, jid, None, None, "p", "", self.cfg,
                             files=[("paper.pdf", PDF), ("Supplementary_SI.pdf", SUPP)], main="0",
                             mineru_key_hint=jobrunner.mask_key(KEY) if hint else None)

    def assert_no_key(self, *keys):
        for k in keys or (KEY,):
            self.assertEqual(files_containing(self.tmp, k), [], "key written to disk")

    def test_user_key_parses_paper_and_supplementary_pdfs(self):
        self.cfg["mineru"]["mode"] = "ssh"  # a per-job key overrides the configured server MinerU
        fake = mineru_api.parse = FakeParse()
        self.make("j1")
        detail = jobrunner.step_parse(jobrunner.Job(self.tmp, "j1", self.cfg, mineru_key=KEY))
        self.assertEqual([c["pdf"] for c in fake.calls], ["paper.pdf", "Supplementary_SI.pdf"])
        self.assertTrue(all(c["key"] == KEY and c["model"] == "vlm" for c in fake.calls))
        self.assertIn("云端", detail)
        self.assertIn("补充 PDF 解析 1/1", detail)
        d = jobrunner.job_dir(self.tmp, "j1")
        self.assertTrue((d / "parsed" / "markdown.md").is_file() and (d / "parsed" / "images" / "f1.png").is_file())
        self.assertTrue((d / "supplied" / "Supplementary_SI_mineru" / "markdown.md").is_file())
        j = jobrunner.load_job(self.tmp, "j1")
        self.assertEqual((j["mineru_via"], j["mineru_request"]), ("api", "api"))
        self.assertEqual(j["mineru_key_hint"], "sk-…zCkL")
        self.assert_no_key()

    def test_api_mode_with_operator_key_and_model(self):
        self.cfg["mineru"].update(mode="api", api_model="pipeline")
        fake = mineru_api.parse = FakeParse()
        self.make("j2", hint=False)
        jobrunner.step_parse(jobrunner.Job(self.tmp, "j2", self.cfg, operator_key=KEY2))
        self.assertEqual([(c["key"], c["model"]) for c in fake.calls], [(KEY2, "pipeline")] * 2)
        self.assertEqual(jobrunner.load_job(self.tmp, "j2")["mineru_via"], "api")
        self.assert_no_key(KEY2)
        # mode api without any key: the step fails with a hint, nothing is called
        fake.calls.clear()
        self.make("j3", hint=False)
        with self.assertRaises(jobrunner.StepError) as cm:
            jobrunner.step_parse(jobrunner.Job(self.tmp, "j3", self.cfg))
        self.assertIn("API Key", cm.exception.hint)
        self.assertEqual(fake.calls, [])

    def test_fallback_to_local_mineru_when_api_fails(self):
        if not shutil.which("bash"):
            self.skipTest("bash not installed")
        self.cfg["mineru"].update(mode="local", command="printf '# Local parse\\n' > {outdir}/markdown.md")
        # the error text even quotes the key: it must be scrubbed before it reaches the job log
        fake = mineru_api.parse = FakeParse(fail=mineru_api.MinerUError("MinerU API 拒绝了这个密钥 " + KEY, "检查密钥"))
        self.make("j4")
        detail = jobrunner.step_parse(jobrunner.Job(self.tmp, "j4", self.cfg, mineru_key=KEY))
        self.assertEqual(len(fake.calls), 1, "after one API failure the other PDFs go straight to the fallback")
        self.assertIn("本地解析完成", detail)
        d = jobrunner.job_dir(self.tmp, "j4")
        self.assertIn("Local parse", (d / "parsed" / "markdown.md").read_text())
        self.assertTrue((d / "supplied" / "Supplementary_SI_mineru" / "markdown.md").is_file())
        j = jobrunner.load_job(self.tmp, "j4")
        self.assertEqual(j["mineru_via"], "server")
        self.assertTrue(any("改用服务器 MinerU" in l["text"] and l["level"] == "warn" for l in j["log"]))
        self.assertTrue(any("sk-…zCkL" in l["text"] for l in j["log"]))
        self.assert_no_key()

    def test_fallback_to_ssh_mineru_when_api_fails(self):
        self.cfg["mineru"]["mode"] = "ssh"
        mineru_api.parse = FakeParse(fail=mineru_api.MinerUError("无法连接 MinerU API：timeout"))
        seen = []
        orig = jobrunner._mineru_server

        def fake_server(job, pdf, out, rdir, mode):
            seen.append((pdf.name, mode))
            (out / "markdown.md").write_text("# ssh parse\n", encoding="utf-8")
            return "MinerU 解析完成（1 KB 文本）"
        jobrunner._mineru_server = fake_server
        try:
            self.make("j5")
            jobrunner.step_parse(jobrunner.Job(self.tmp, "j5", self.cfg, mineru_key=KEY))
        finally:
            jobrunner._mineru_server = orig
        self.assertEqual(seen, [("paper.pdf", "ssh"), ("Supplementary_SI.pdf", "ssh")])
        self.assertEqual(jobrunner.load_job(self.tmp, "j5")["mineru_via"], "server")

    def test_api_failure_without_server_fallback_fails_the_step(self):
        self.cfg["mineru"]["mode"] = "skip_if_md"
        mineru_api.parse = FakeParse(fail=mineru_api.MinerUError("MinerU API 拒绝了这个密钥 " + KEY, "请检查 MinerU API Key"))
        self.make("j6")
        rc = jobrunner.run(self.tmp, "j6", self.cfg, mineru_key=KEY)
        self.assertEqual(rc, 1)
        j = jobrunner.load_job(self.tmp, "j6")
        self.assertEqual((j["state"], j["failed_step"]), ("failed", "parse"))
        self.assertIn("拒绝", j["error"])
        self.assertEqual(j["hint"], "请检查 MinerU API Key")
        self.assert_no_key()

    def test_retry_without_key_uses_configured_mode(self):
        if not shutil.which("bash"):
            self.skipTest("bash not installed")
        self.cfg["mineru"].update(mode="local", command="printf '# Local\\n' > {outdir}/markdown.md")
        fake = mineru_api.parse = FakeParse()
        self.make("j7")  # submitted with a key, but this runner (e.g. after a server restart) got none
        jobrunner.step_parse(jobrunner.Job(self.tmp, "j7", self.cfg))
        self.assertEqual(fake.calls, [])
        j = jobrunner.load_job(self.tmp, "j7")
        self.assertEqual(j["mineru_via"], "server")
        self.assertTrue(any("没有收到你的 MinerU API Key" in l["text"] for l in j["log"]))

    def test_take_keys_and_mask(self):
        env = {jobrunner.KEY_ENV: " " + KEY + " ", jobrunner.OPERATOR_KEY_ENV: KEY2, "PATH": "/bin"}
        self.assertEqual(jobrunner.take_keys(env), (KEY, KEY2))
        self.assertEqual(env, {"PATH": "/bin"}, "children must not inherit the keys")
        self.assertEqual(jobrunner.mask_key(KEY), "sk-…zCkL")
        self.assertIsNone(jobrunner.mask_key(""))
        self.assertNotIn("TESTKEY", jobrunner.mask_key(KEY))


class ServerKeyTest(unittest.TestCase):
    """In-process server (dry config) with a recording wrapper around the job-runner launch."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ai4r_mineru_srv_"))
        cls.root = cls.tmp / "root"
        cfgp = cls.tmp / "config.json"
        cfgp.write_text(json.dumps({"compute": {"mode": "dry"}, "mineru": {"mode": "ssh"}}))
        os.environ["AI4R_WEB_QUIET"] = "1"
        cls.launches = []
        cls._popen = server_mod.subprocess.Popen

        def rec_popen(cmd, *a, **kw):
            cls.launches.append({"cmd": list(cmd), "env": dict(kw.get("env") or {})})
            return cls._popen(cmd, *a, **kw)
        server_mod.subprocess.Popen = rec_popen
        cls.srv = server_mod.make_server(cls.root, 0, "127.0.0.1", str(cfgp))
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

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

    def upload(self, key=None):
        b = "----ai4r" + uuid.uuid4().hex
        fields = {"prompt": "复现表 3", "model": "gpt-6.1-sol"}
        if key is not None:
            fields["mineru_key"] = key
        parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields.items()]
        for name, data in (("paper.pdf", PDF), ("Supplementary_SI.pdf", SUPP)):
            parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{name}\"\r\n"
                         f"Content-Type: application/pdf\r\n\r\n".encode() + data + b"\r\n")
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

    def fail_parse(self, jid):
        p = self.root / "uploads" / jid / "job.json"
        j = common.jload(p)
        j["state"], j["failed_step"] = "failed", "parse"
        for s in j["steps"]:
            s["state"] = "failed" if s["name"] == "parse" else "pending"
        common.jdump(p, j)

    def gets_without_key(self, jid, *keys):
        for path in ("/api/jobs", f"/api/jobs/{jid}", "/api/config", "/api/health", "/api/overview"):
            st, data = self.req("GET", path)
            self.assertEqual(st, 200, path)
            for k in keys:
                self.assertNotIn(k.encode(), data, path)

    def test_form_key_reaches_runner_env_only(self):
        n0 = len(self.launches)
        st, data = self.upload(KEY)
        self.assertEqual(st, 201, data)
        self.assertNotIn(KEY.encode(), data)
        jid = json.loads(data)["job_id"]
        launch = self.launches[n0]
        self.assertEqual(launch["env"].get(jobrunner.KEY_ENV), KEY)
        self.assertFalse(any(KEY in c for c in launch["cmd"]), "the key must not be on the command line")
        j = self.wait(jid)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual((j["mineru_request"], j["mineru_key_hint"]), ("api", "sk-…zCkL"))
        self.assertEqual(files_containing(self.root, KEY), [])  # job.json, runner.log, uploads, staged src
        self.assertTrue((self.root / "uploads" / jid / "runner.log").is_file())
        self.gets_without_key(jid, KEY)
        # the runner's view of that environment: it takes the key, and its children get none
        env = dict(launch["env"])
        user_key, _ = jobrunner.take_keys(env)
        self.assertEqual(user_key, KEY)
        self.assertNotIn(jobrunner.KEY_ENV, env)
        orig = mineru_api.parse
        fake = mineru_api.parse = FakeParse()
        try:
            cfg = common.load_config(str(self.tmp / "none.json"))
            cfg["compute"]["mode"] = "local"
            cfg["mineru"]["mode"] = "ssh"
            jobrunner.step_parse(jobrunner.Job(self.root, jid, cfg, mineru_key=user_key))
        finally:
            mineru_api.parse = orig
        # (the supplementary PDF already has the dry run's markdown, so only the paper is parsed again)
        self.assertEqual([(c["pdf"], c["key"]) for c in fake.calls], [("paper.pdf", KEY)])
        self.assertEqual(files_containing(self.root, KEY), [])

        # retry while the server lives: the key from memory is passed again
        self.fail_parse(jid)
        n1 = len(self.launches)
        st, data = self.req("POST", f"/api/jobs/{jid}/retry", b"")
        self.assertEqual(st, 200, data)
        self.assertNotIn(KEY.encode(), data)
        self.assertEqual(self.launches[n1]["env"].get(jobrunner.KEY_ENV), KEY)
        self.wait(jid)
        # a retry may carry a new key (JSON body); job.json gets only its masked hint
        self.fail_parse(jid)
        st, data = self.req("POST", f"/api/jobs/{jid}/retry", json.dumps({"mineru_key": KEY2}).encode(),
                            {"Content-Type": "application/json"})
        self.assertEqual(st, 200, data)
        self.assertEqual(self.launches[-1]["env"].get(jobrunner.KEY_ENV), KEY2)
        j = self.wait(jid)
        self.assertEqual(j["mineru_key_hint"], "sk-…Q9x2")
        # "server restart": the key is gone, the retry runs without one (the runner then uses the configured mode)
        self.srv._mineru_keys.clear()
        self.fail_parse(jid)
        st, data = self.req("POST", f"/api/jobs/{jid}/retry", b"")
        self.assertEqual(st, 200, data)
        self.assertNotIn(jobrunner.KEY_ENV, self.launches[-1]["env"])
        self.wait(jid)
        self.assertEqual(files_containing(self.root, KEY) + files_containing(self.root, KEY2), [])
        self.gets_without_key(jid, KEY, KEY2)

    def test_no_key_and_no_inherited_key(self):
        os.environ[jobrunner.KEY_ENV] = "sk-inherited-should-not-pass"
        try:
            st, data = self.upload()
        finally:
            os.environ.pop(jobrunner.KEY_ENV, None)
        self.assertEqual(st, 201, data)
        jid = json.loads(data)["job_id"]
        self.assertNotIn(jobrunner.KEY_ENV, self.launches[-1]["env"])
        j = self.wait(jid)
        self.assertEqual((j["mineru_request"], j["mineru_key_hint"]), ("server", None))

    def test_bad_key_rejected(self):
        st, data = self.upload("has space " + KEY)
        self.assertEqual(st, 400)
        self.assertNotIn(KEY.encode(), data)
        st, data = self.req("POST", "/api/jobs/nojob99/retry", b"{bad", {"Content-Type": "application/json"})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
