"""The worker: `python -m paperflow.app.worker --root DIR [--repo CHECKOUT] [--once]`.

It is the only writer of job records.  Each pass handles the queued requests, then runs the next step of the oldest
runnable job as a subprocess in the repository checkout (stdout and stderr to jobs/<id>/logs/), records the attempt,
the exit code, the run's status.json (stage, state, blockers) and the failure reason, and moves on.  A step that
fails stops its job; `retry` resumes from that step (the pipeline commands are resumable: evaluate continues from
its stored jobs, approve records stay).  Human steps wait for a decision; the worker then runs the matching
`python -m paperflow.repro approve` with the reviewer's name and the decision date, and keeps the time of the decision
in the job record.  A step left running by a killed worker becomes `interrupted` when the next worker starts.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Mapping, Optional

from . import jobqueue as Q
from . import plans as P
from .paths import Root, find_repo, load_secrets, now_utc, read_json, write_json

AGENT_NAME = re.compile(r"(?i)\b(?:codex|gpt|openai|opencode|deepseek|kimi|qwen|glm|gemini|llm|agent|mock)\b")
HUMAN_CHOICES = {"card": ("approve", "approve_with_findings", "reject"), "ledger": ("approve",),
                 "g4": ("keep", "park", "reject")}
CONFINED = re.compile(r"^(probe|card(_r\d+)?|impl|repair_r\d+|evaluate(_r\d+)?|reveal|transfer)$")
RETRY_CTX = ("figure_sheet",)                         # context a retry request may set
EXIT_MEANING = {2: "命令用法错误", 3: "完整性检查拒绝或该步被阻塞", 4: "运行环境不满足（沙箱、探测、隔离或封存数据）",
                5: "评价程序出错"}


class Worker:
    def __init__(self, root: Root, repo: Path, poll: float = 1.0, log=print):
        self.root, self.repo, self.poll, self.log = root, repo, poll, log
        self.current = None
        self.started = now_utc()

    # ---------------------------------------------------------------------------------------- environment
    def heartbeat(self, note: str = "") -> None:
        write_json(self.root.heartbeat, {"pid": os.getpid(), "host": socket.gethostname(), "started": self.started,
                                         "updated": now_utc(), "current": self.current, "note": note,
                                         "repo": str(self.repo), "python": sys.executable})

    def env(self, step: Mapping) -> dict:
        s = self.root.settings()
        py = self.root.compute_python()
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(self.repo)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        env.setdefault("AI4R_REPRO_PYTHON", py)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if s.get("sealed_dir"):                              # else the worker's own environment decides
            env["AI4R_S9_SEALED"] = s["sealed_dir"]          # passed through to the evaluator; never read here
        if s.get("demo_dir"):
            env["IES134_DEMO_DIR"] = s["demo_dir"]
        lit = self.root.literature_dir()
        if lit is not None:
            env["AI4R_LITERATURE_PACK"] = str(lit)
        if step.get("spec", {}).get("env_keys"):
            for k, v in load_secrets().items():
                env.setdefault(k, v)
        return env

    def bench_args(self) -> list:
        out = []
        for d in P.OPEN_BENCH:
            p = self.repo / "cases" / "benchmarks" / d
            if p.is_dir():
                out += ["--bench-dir", str(p)]
        return out

    # ---------------------------------------------------------------------------------------- context
    def ctx(self, job: dict) -> dict:
        c = dict(job.get("ctx") or {})
        s = self.root.settings()
        out = self.root.job_dir(job["id"]) / "out"
        c.update(runs=str(self.root.runs), read_runs=str(self.root.read_runs), out=str(out))
        c.setdefault("mineru_cmd", s.get("mineru_cmd") or "")
        return c

    @staticmethod
    def fill(item: str, ctx: Mapping) -> Optional[str]:
        missing = []

        def rep(m):
            v = ctx.get(m.group(1))
            if v is None or v == "":
                missing.append(m.group(1))
                return ""
            return str(v)
        out = re.sub(r"\{([a-z_]+)\}", rep, item)
        return None if missing else out

    def argv(self, job: dict, step: Mapping) -> list:
        ctx = self.ctx(job)
        spec = step["spec"]
        args = []
        for it in spec.get("argv") or []:
            if isinstance(it, dict):
                vals = [self.fill(x, ctx) for x in it.get("opt") or []]
                if all(v is not None for v in vals):
                    args += vals
                continue
            v = self.fill(it, ctx)
            if v is None:
                need = re.findall(r"\{([a-z_]+)\}", it)
                raise Q.QueueError(f"缺少上一步的输出：{', '.join(need)}（参数 {it}）")
            args.append(v)
        argv = [self.root.compute_python(), "-B", "-m", spec["module"]] + args
        if spec.get("bench"):
            argv += self.bench_args()
        return argv

    # ---------------------------------------------------------------------------------------- requests
    def handle_requests(self) -> int:
        n = 0
        for p in Q.pending_requests(self.root):
            doc = read_json(p)
            if doc is None:
                if time.time() - p.stat().st_mtime > 30:
                    Q.finish_request(self.root, p, False, "unreadable request")
                continue
            try:
                extra = self.handle(doc) or {}
                Q.finish_request(self.root, p, True, **extra)
            except (Q.QueueError, ValueError, KeyError) as e:
                Q.finish_request(self.root, p, False, str(e))
            n += 1
        return n

    def handle(self, doc: Mapping) -> Optional[dict]:
        t = doc.get("type")
        if t == "create":
            return self.create(doc["job"])
        if t == "question":
            return self.question(doc)
        job = Q.load_job(self.root, doc.get("job_id", ""))
        if job is None:
            raise Q.QueueError(f"no job {doc.get('job_id')!r}")
        if t == "retry":
            if job.get("cancelled"):
                job["cancelled"] = False
            for k, v in (doc.get("ctx") or {}).items():
                if k not in RETRY_CTX:
                    raise Q.QueueError(f"a retry may not set {k!r}")
                job.setdefault("ctx", {})[k] = v
            i = Q.reset_from(job, doc.get("step"))
            Q.save_job(self.root, job)
            return {"job_id": job["id"], "step": job["steps"][i]["name"]}
        if t == "decide":
            return self.decide(job, doc)
        if t == "cancel":
            job["cancelled"] = True
            job.setdefault("events", []).append({"at": now_utc(), "event": "cancelled"})
            Q.save_job(self.root, job)
            return {"job_id": job["id"]}
        if t == "extend":
            return self.extend(job, doc)
        raise Q.QueueError(f"unknown request type {t!r}")

    def create(self, spec: Mapping) -> dict:
        kind, params = spec["kind"], dict(spec.get("params") or {})
        s = self.root.settings()
        for k in ("backend", "provider", "model", "effort"):
            params.setdefault(k, s.get(k))
        params.setdefault("timeout", s.get("session_timeout_s"))
        if params.get("backend") == "mock":
            params["model"] = "mock"
        steps = P.plan_for(kind, params)
        jid = spec.get("job_id")
        job = Q.create_job(self.root, kind, spec.get("title") or kind, params, steps, job_id=jid)
        run = params.get("run_id") or re.sub(r"[^A-Za-z0-9_.-]", "-", f"ui-{params.get('paper_id') or 'paper'}-"
                                                                      f"{job['id'][1:]}")[:80]
        job["ctx"] = {"paper_id": params.get("paper_id") or "", "backend": params["backend"],
                      "model": params.get("model") or "auto", "effort": params.get("effort") or "",
                      "timeout": str(int(float(params.get("timeout") or 1800))),
                      "source": json.dumps(params.get("source") or {}, ensure_ascii=False), "run": run,
                      "run_base": run}
        if params.get("run_dir"):                        # rejudge: an existing run of this root
            job["ctx"]["run"] = params["run_dir"]
        Q.save_job(self.root, job)
        return {"job_id": job["id"]}

    def question(self, doc: Mapping) -> dict:
        pid = re.sub(r"[^a-z0-9_]", "", str(doc.get("paper_id") or ""))
        if not pid or not doc.get("qid"):
            raise Q.QueueError("a question decision needs paper_id and qid")
        rev = str(doc.get("reviewer") or "").strip()
        if not rev or AGENT_NAME.search(rev):
            raise Q.QueueError("审阅人必须是一个人的姓名（不能为空或是模型/智能体名）")
        rec = {"at": now_utc(), "paper_id": pid, "qid": str(doc["qid"]), "choice": str(doc.get("choice") or ""),
               "notes": str(doc.get("notes") or "")[:4000], "reviewer": rev}
        p = self.root.decisions / f"questions_{pid}.jsonl"
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return {"recorded": str(p)}

    def decide(self, job: dict, doc: Mapping) -> dict:
        i = Q.step_index(job, doc.get("step"))
        st = job["steps"][i]
        if st["kind"] != "human":
            raise Q.QueueError(f"step {st['name']} is not a human decision")
        if st.get("state") not in ("waiting", "pending") or Q.current_index(job) != i:
            raise Q.QueueError(f"step {st['name']} is not waiting for a decision (state {st.get('state')})")
        rev = str(doc.get("reviewer") or "").strip()
        if not rev or AGENT_NAME.search(rev) or len(rev) > 80:
            raise Q.QueueError("审阅人必须是一个人的姓名（不能为空或是模型/智能体名）")
        d = dict(doc.get("decision") or {})
        what = st["spec"]["what"]
        if d.get("choice") not in HUMAN_CHOICES[what]:
            raise Q.QueueError(f"choice must be one of {HUMAN_CHOICES[what]}")
        if what == "card" and d["choice"] == "reject" and not str(d.get("notes") or "").strip():
            raise Q.QueueError("退回方法卡需要写明理由（智能体会读到这些理由）")
        st["state"] = "waiting"
        st["decision"] = {"choice": d["choice"], "notes": str(d.get("notes") or "")[:8000], "reviewer": rev,
                          "decided_utc": doc.get("at") or now_utc(), "received_utc": now_utc()}
        Q.save_job(self.root, job)
        return {"job_id": job["id"], "step": st["name"]}

    def extend(self, job: dict, doc: Mapping) -> dict:
        if doc.get("what") != "repair":
            raise Q.QueueError("extend supports what=repair")
        i = Q.current_index(job)
        if i is None or not job["steps"][i]["name"].startswith("select") or \
                job["steps"][i]["state"] not in ("failed", "blocked"):
            raise Q.QueueError("修复轮只能在“选定版本”失败后添加")
        k = 1 + sum(1 for s in job["steps"] if re.match(r"^repair_r\d+$", s["name"]))
        if k > 2:
            raise Q.QueueError("已到登记的修复轮数上限（2 轮）")
        sel = job["steps"][i]
        sel["state"] = "skipped"
        sel["message"] = (sel.get("message") or "") + f"；已添加修复第 {k} 轮"
        Q.insert_steps(job, i, P.repair_steps(k, job["params"].get("backend") == "mock"))
        job.setdefault("events", []).append({"at": now_utc(), "event": f"repair round {k} added"})
        Q.save_job(self.root, job)
        return {"job_id": job["id"], "round": k}

    # ---------------------------------------------------------------------------------------- running
    def recover(self) -> None:
        """Steps a previous worker left running (its process gone) become interrupted."""
        for job in Q.list_jobs(self.root):
            changed = False
            for s in job["steps"]:
                if s.get("state") == "running":
                    pid = (s.get("attempts") or [{}])[-1].get("pid") or 0
                    if not (pid and Q.pid_alive(int(pid))):
                        s["state"] = "interrupted"
                        s["message"] = "工作进程在该步运行时退出（已中断）；可从此步重试，评价类命令会从已存作业续跑"
                        changed = True
            if changed:
                Q.save_job(self.root, job)

    def runnable(self) -> Optional[dict]:
        for job in sorted(Q.list_jobs(self.root), key=lambda j: j.get("created", "")):
            if job.get("cancelled"):
                continue
            i = Q.current_index(job)
            if i is None:
                continue
            s = job["steps"][i]
            if s["state"] == "pending" or (s["state"] == "waiting" and s.get("decision")):
                return job
        return None

    def step_once(self) -> bool:
        job = self.runnable()
        if job is None:
            return False
        i = Q.current_index(job)
        s = job["steps"][i]
        if s["kind"] == "human":
            if s["state"] == "pending":
                s["state"] = "waiting"
                s["message"] = "等待人工决定"
                Q.save_job(self.root, job)
                return True
            self.run_human(job, i)
            return True
        self.run_process(job, i)
        return True

    def _attempt(self, job: dict, i: int, argv: list) -> dict:
        s = job["steps"][i]
        n = len([a for a in s.get("attempts") or [] if "started" in a]) + 1
        log = Q.log_path(self.root, job, i, n)
        return {"n": n, "started": now_utc(), "argv": argv, "out": str(log.with_suffix(".out")),
                "err": str(log.with_suffix(".err"))}

    def spawn(self, job: dict, i: int, argv: list, timeout: float, env: dict) -> tuple:
        """Run argv; returns (rc, stdout text, attempt).  Cancel requests and timeouts kill the process group."""
        s = job["steps"][i]
        att = self._attempt(job, i, argv)
        s.setdefault("attempts", []).append(att)
        s["state"] = "running"
        s["message"] = "运行中"
        self.current = {"job": job["id"], "step": s["name"], "since": att["started"]}
        Q.save_job(self.root, job)
        kw = {"start_new_session": True} if os.name != "nt" else \
            {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        with open(att["out"], "wb") as fo, open(att["err"], "wb") as fe:
            proc = subprocess.Popen(argv, cwd=str(self.repo), env=env, stdout=fo, stderr=fe, **kw)
            att["pid"] = proc.pid
            Q.save_job(self.root, job)
            t0, why = time.time(), None
            try:
                while proc.poll() is None:
                    time.sleep(self.poll)
                    self.heartbeat()
                    if time.time() - t0 > timeout:
                        why = f"超时（{int(timeout)} 秒）"
                    elif self.cancel_requested(job["id"]):
                        why = "已取消"
                    if why:
                        self.kill(proc)
                        break
            except KeyboardInterrupt:                    # the worker is being stopped: stop the step with it
                self.kill(proc)
                att.update(ended=now_utc(), rc=proc.wait(), killed="工作进程停止")
                s["state"] = "interrupted"
                s["message"] = "工作进程停止时该步正在运行（已中断）；可从此步重试，评价类命令会从已存作业续跑"
                self.current = None
                Q.save_job(self.root, job)
                raise
            rc = proc.wait()
        att.update(ended=now_utc(), rc=rc, wall_s=round(time.time() - t0, 1))
        if why:
            att["killed"] = why
        self.current = None
        out = Path(att["out"]).read_text(encoding="utf-8", errors="replace")
        return rc, out, att

    @staticmethod
    def kill(proc) -> None:
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
            proc.wait(timeout=20)
        except Exception:  # noqa: BLE001
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def cancel_requested(self, job_id: str) -> bool:
        for p in Q.pending_requests(self.root):
            d = read_json(p) or {}
            if d.get("type") == "cancel" and d.get("job_id") == job_id:
                return True
        return False

    @staticmethod
    def parse_json(out: str) -> dict:
        i = out.find("{")
        if i < 0:
            return {}
        try:
            return json.loads(out[i:])
        except ValueError:
            for ln in reversed(out.splitlines()):
                ln = ln.strip()
                if ln.startswith("{"):
                    try:
                        return json.loads(ln)
                    except ValueError:
                        continue
        return {}

    def run_status(self, job: dict) -> Optional[dict]:
        run = (job.get("ctx") or {}).get("run")
        if not run:
            return None
        return read_json(self.root.runs / run / "result" / "status.json")

    def run_process(self, job: dict, i: int) -> None:
        s = job["steps"][i]
        spec = s["spec"]
        ctx = job.setdefault("ctx", {})
        if spec.get("skip_unless") and not ctx.get(spec["skip_unless"]):
            s["state"], s["message"] = "skipped", f"不需要（无 {spec['skip_unless']}）"
            Q.save_job(self.root, job)
            return
        if os.name == "nt" and CONFINED.match(s["name"]):
            s["state"] = "failed"
            s["message"] = ("Windows 上没有可用的沙箱：智能体会话、评价、揭示和迁移不能在本机运行。"
                            "请在 Linux（bwrap）或 macOS 上运行；Windows 可以查看结果和复判已存的评价作业。")
            Q.save_job(self.root, job)
            return
        if spec.get("module") == "paperflow.repro" and s["name"].startswith("build"):
            n_prev = len([a for a in s.get("attempts") or [] if "started" in a])
            base = ctx.get("run_base") or ctx.get("run")
            ctx["run"] = base if n_prev == 0 else f"{base}-a{n_prev + 1}"
        try:
            argv = self.argv(job, s)
        except Q.QueueError as e:
            s["state"], s["message"] = "failed", str(e)
            Q.save_job(self.root, job)
            return
        rc, out, att = self.spawn(job, i, argv, float(spec.get("timeout") or 1800), self.env(s))
        if spec["module"] == "paperflow.app.tasks":
            res = read_json(Path(self.ctx(job)["out"]) / f"{s['name']}.json", {}) or self.parse_json(out)
            s["result"] = {k: res.get(k) for k in ("ok", "skipped", "message", "details")}
            ctx.update({k: v for k, v in (res.get("ctx") or {}).items() if v is not None})
            if att.get("killed"):
                s["state"], s["message"] = "failed", att["killed"]
            elif rc == 0:
                s["state"] = "skipped" if res.get("skipped") else "passed"
                s["message"] = res.get("message") or ""
            else:
                s["state"] = "blocked" if rc == 3 else "failed"
                s["message"] = res.get("message") or f"退出码 {rc}：{Q.tail(Path(att['err']), 600)}"
        else:
            res = self.parse_json(out)
            s["result"] = res if len(json.dumps(res, default=str)) < 20000 else {"truncated": True,
                                                                                  "keys": sorted(res)}
            if s["name"].startswith("build") and res.get("run_id"):
                ctx["run"] = res["run_id"]
            st = self.run_status(job)
            fresh = st is not None and str(st.get("updated", "")).replace("+00:00", "Z") >= att["started"]
            s["run_status"] = {k: st.get(k) for k in ("stage", "state", "message", "blockers", "notes")} \
                if fresh else None
            blockers = list(st.get("blockers") or []) if fresh else []
            if att.get("killed"):
                s["state"], s["message"] = "failed", att["killed"]
            elif rc in (spec.get("ok_codes") or [0]):
                if spec.get("stop_if_blocked") and fresh and st.get("state") == "blocked":
                    s["state"] = "blocked"
                    s["message"] = st.get("message") or "已建立，但有缺项阻塞"
                else:
                    s["state"] = "passed"
                    s["message"] = (st.get("message") if fresh else None) or self.summary(res)
                s["blockers"] = blockers
            else:
                s["state"] = "blocked" if rc == 3 else "failed"
                why = res.get("error") or (st.get("message") if fresh else None) or Q.tail(Path(att["err"]), 600)
                s["message"] = f"退出码 {rc}（{EXIT_MEANING.get(rc, '失败')}）：{why}"
                s["blockers"] = blockers
        job.setdefault("events", []).append({"at": now_utc(), "event": f"step {s['name']} {s['state']}", "rc": rc})
        Q.save_job(self.root, job)

    @staticmethod
    def summary(res: Mapping) -> str:
        keys = ("validation_status", "conclusion", "selected", "round", "exec_status", "approved", "capability")
        bits = [f"{k}={res[k]}" for k in keys if k in res and res[k] is not None]
        return ", ".join(bits) or "完成"

    def run_human(self, job: dict, i: int) -> None:
        s = job["steps"][i]
        d = s["decision"]
        what = s["spec"]["what"]
        date = d["decided_utc"][:10]
        base = ["approve", "--what", what, "--reviewer", d["reviewer"], "--date", date]
        insert = None
        if what == "card":
            if d["choice"] == "approve_with_findings":
                base.append("--accept-findings")
            elif d["choice"] == "reject":
                k = 1 + sum(1 for x in job["steps"][:i] if x["kind"] == "human" and x["spec"].get("what") == "card"
                            and (x.get("decision") or {}).get("choice") == "reject")
                notes = self.root.job_dir(job["id"]) / "out" / "review" / f"card_notes_r{k}.txt"
                notes.parent.mkdir(parents=True, exist_ok=True)
                notes.write_text(d["notes"], encoding="utf-8")
                base += ["--decision", "reject", "--notes", str(notes)]
                insert = P.card_repair_steps(k, job["params"].get("backend") == "mock")
        elif what == "g4":
            base += ["--decision", d["choice"]]
        argv = [self.root.compute_python(), "-B", "-m", "paperflow.repro"] + base + \
            ["--root", str(self.root.runs), "--run", job["ctx"]["run"]] + self.bench_args()
        rc, out, att = self.spawn(job, i, argv, 1800.0, self.env(s))
        res = self.parse_json(out)
        st = self.run_status(job)
        att["decision"] = dict(d)
        if rc == 0:
            s["state"] = "passed"
            s["message"] = f"{d['reviewer']} 于 {d['decided_utc']} 决定：{d['choice']}"
            s["result"] = res
            d["approval_cli"] = res
            if insert:
                Q.insert_steps(job, i, insert)
        else:
            s["state"] = "waiting"
            s.pop("decision", None)
            att["refused"] = True
            why = res.get("error") or (st or {}).get("message") or Q.tail(Path(att["err"]), 600)
            s["message"] = f"审批命令拒绝（退出码 {rc}）：{why}"
            s["blockers"] = list((st or {}).get("blockers") or [])
        job.setdefault("events", []).append({"at": now_utc(), "event": f"decision {s['name']} {d['choice']}",
                                             "reviewer": d["reviewer"], "rc": rc})
        Q.save_job(self.root, job)

    # ---------------------------------------------------------------------------------------- loop
    def loop(self, once: bool = False, max_steps: Optional[int] = None) -> int:
        self.recover()
        steps = 0
        while True:
            self.heartbeat()
            self.handle_requests()
            did = self.step_once()
            steps += int(did)
            if max_steps is not None and steps >= max_steps:
                return steps
            if not did:
                if once and not Q.pending_requests(self.root):
                    return steps
                time.sleep(self.poll)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.app.worker", description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--repo", default=None)
    ap.add_argument("--once", action="store_true", help="handle the queue and run until nothing is runnable, then exit")
    ap.add_argument("--poll", type=float, default=1.0)
    a = ap.parse_args(argv)
    repo = find_repo(a.repo)
    root = Root(a.root, repo)
    if Q.take_lock(root) is None:
        print(f"another worker holds {root.path / 'worker.lock'}", file=sys.stderr)
        return 1
    w = Worker(root, repo, poll=a.poll)

    def stop(*_):
        raise KeyboardInterrupt
    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), stop)
    print(f"worker {os.getpid()} on {platform.node()}: root {root.path}, repo {repo}", flush=True)
    try:
        w.loop(once=a.once)
    except KeyboardInterrupt:
        pass
    finally:
        Q.release_lock(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
