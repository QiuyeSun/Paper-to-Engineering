"""Follow-up turns of a solve job (追问与仿真): after the first answer, the engineer keeps asking -- run the method on my
system, check this case, propose new schemes, review them adversarially -- and the solver agent answers with real
computations.  Open-ended, like a chat assistant, but every agent has the platform's tools:

  library/            method library (reproduced methods, literature pool, WoS pool) -- as in the first answer
  kit/                IES134 kit: ies134kit.py (case, scenarios), class baselines (run / reference), scenarios
  methods/<key>/      code of reproduced methods named in the answer (their IES134 adaptation + reproduction code),
                      staged from whichever compute server holds the paper
  fulltext/           full texts obtained so far; new ones arrive with a turn (user upload or simulated upload)

    python -m studio.solve.turns --root BATCH_ROOT --job SOLVE_ID --turn N [--config CFG]

Modes: ask (answer / compute, the default), explore (>= 10 candidate schemes), review (independent reviewers try to
refute the candidates of the previous explore turn, then the solver selects and verifies one).  External reviews (other
models) dropped into input/turns/T<N>_reviews/*.md before the turn starts are given to the judge as well.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "studio" / "web"))
import common  # noqa: E402
import jobrunner  # noqa: E402
import uploads  # noqa: E402

from studio.solve import biblio, contracts, runner  # noqa: E402

MODES = {"ask": "追问", "compute": "计算", "explore": "生成候选方案", "review": "对抗评审并选定方案"}
LENSES = [("numerics", "数值与收敛性"), ("physics", "物理模型与工程可行性"), ("evidence", "证据与可复现性")]
PAPER_HOSTS = ("ef", "gpu-host")
MAX_METHODS = 8


def turn_rec(job, n):
    return next((t for t in job.get().get("turns") or [] if t.get("n") == n), None)


def set_turn(job, n, **kw):
    def f(j):
        for t in j.get("turns") or []:
            if t.get("n") == n:
                t.update(kw)
    job.mutate(f)


def add_turn(root, sid, message, files, mode="ask", sim=False):
    """Called by the web API: records the user's message (and attachments) as turn N, returns N."""
    d = runner.solve_dir(root, sid)
    holder = {}

    def f(j):
        turns = j.setdefault("turns", [])
        n = len(turns) + 1
        tdir = d / "input" / "turns" / f"T{n}_files"
        saved = []
        for name, data in files or []:
            if data:
                tdir.mkdir(parents=True, exist_ok=True)
                p = uploads.uniq(tdir, uploads.safe_name(name))
                p.write_bytes(data)
                saved.append({"name": p.name, "size": len(data), "kind": uploads.kind_of(p.name)})
        turns.append({"n": n, "user": message, "mode": mode if mode in MODES else "ask", "files": saved, "t": common.now(),
                      "state": "queued", "simulated_user": bool(sim)})
        j["state"] = "turn_queued"
        holder["n"] = n
    runner.locked_mutate(root, sid, f)
    return holder["n"]


# ---- staging ------------------------------------------------------------------------------------
def method_keys(job):
    """Reproduced / partial methods named in the first answer (ranking, then local candidates)."""
    keys = []
    sol = job.out("out/solution.json") or {}
    loc = job.out("out/local_candidates.json") or {}
    lib = {}
    try:
        for line in (job.root / "solver" / "library" / "methods.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            lib[r["key"]] = r
    except OSError:
        pass
    for c in (sol.get("ranking") or []) + (loc.get("candidates") or []):
        if not isinstance(c, dict):
            continue
        k = str(c.get("ref") or c.get("key") or "")
        if k in lib and lib[k].get("tier") in ("reproduced", "partial") and k not in keys:
            keys.append(k)
    for k in job.get().get("extra_methods") or []:
        if k in lib and k not in keys:
            keys.append(k)
    return keys[:MAX_METHODS]


def stage_tools(job):
    """kit/ and methods/<key>/ in the remote job dir (once per job; new keys are added later)."""
    sc = job.sc
    if sc["mode"] == "local":
        return []
    host = sc["host"]
    rd = f"{runner.rroot(sc)}/jobs/{job.id}"
    keys = method_keys(job)
    have = set(job.get().get("staged") or [])
    rc, _, err = jobrunner.ssh(host, f"mkdir -p {common.rq(rd)}/methods && cd {common.rq(rd)} && ln -sfn ~/ai4r-batch/kit/ies134 kit", 60)
    if rc != 0:
        raise runner.StepError(f"无法在 {host} 上准备工具目录：{err.strip()[-200:]}")
    staged = []
    tmp = job.dir / "work" / "stage"
    for k in keys:
        if k in have:
            staged.append(k)
            continue
        src_host = None
        for h in [host] + [x for x in PAPER_HOSTS if x != host]:
            rc, so, _ = jobrunner.ssh(h, f"test -d ~/ai4r-batch/papers/{k}/ies134 && echo yes", 30)
            if rc == 0 and "yes" in so:
                src_host = h
                break
        if not src_host:
            continue
        parts = "ies134/method ies134/ADAPTATION.md ies134/REPORT_IES134.md ies134/ies134_results.json work/code work/REPORT.md work/ASSUMPTIONS.md"
        if src_host == host:
            cmd = (f"mkdir -p {common.rq(rd)}/methods/{k} && cd ~/ai4r-batch/papers/{k} && "
                   f"for p in {parts}; do [ -e $p ] && mkdir -p {common.rq(rd)}/methods/{k}/$(dirname $p) && cp -r $p {common.rq(rd)}/methods/{k}/$(dirname $p)/; done; true")
            jobrunner.ssh(host, cmd, 300)
        else:  # relay through this machine
            dst = tmp / k
            dst.mkdir(parents=True, exist_ok=True)
            for p in parts.split():
                (dst / Path(p).parent).mkdir(parents=True, exist_ok=True)
                jobrunner.sh(["rsync", "-a", "--exclude", "__pycache__", f"{src_host}:ai4r-batch/papers/{k}/{p}", str(dst / Path(p).parent) + "/"], 600)
            jobrunner.sh(["rsync", "-a", str(dst) + "/", f"{host}:{rd}/methods/{k}/"], 600)
        staged.append(k)
    job.mutate(lambda j: j.update(staged=staged))
    return staged


def prep_turn_files(job, n):
    """input/turns/T<n>.md (the message) and parsed attachments; PDFs go through MinerU like the first question."""
    j = job.get()
    t = turn_rec(job, n)
    tdir = job.dir / "input" / "turns"
    tdir.mkdir(parents=True, exist_ok=True)
    notes = []
    fdir = tdir / f"T{n}_files"
    for f in t.get("files") or []:
        src = fdir / f["name"]
        if src.suffix.lower() == ".pdf":
            out = job.dir / "work" / "parse" / f"T{n}_{runner.slug(src.stem)}"
            try:
                jobrunner.mineru_pdf(job, src, out, f"~/ai4r-mineru/uploads/solve_{job.id}_T{n}_{runner.slug(src.stem, 20)}")
                ft = job.dir / "fulltext"
                ft.mkdir(exist_ok=True)
                if runner.place_md(out, ft / f"T{n}_{runner.slug(src.stem)}.md"):
                    notes.append(f"{src.name} → fulltext/T{n}_{runner.slug(src.stem)}.md")
            except Exception as e:  # noqa: BLE001
                notes.append(f"{src.name}：解析失败（{getattr(e, 'msg', e)}）")
        else:
            notes.append(f"{src.name} → input/turns/T{n}_files/{src.name}")
    hist = []
    for x in j.get("turns") or []:
        if x["n"] < n:
            hist.append(f"- T{x['n']}（{MODES.get(x.get('mode'), '')}）：{x.get('user', '')[:300]}  → 回答见 out/turns/T{x['n']}/answer.md")
    txt = [f"# 第 {n} 轮追问（{MODES.get(t.get('mode'), '')}）", "", t.get("user", "").strip(), ""]
    if notes:
        txt += ["## 本轮附件", *[f"- {x}" for x in notes], ""]
    if hist:
        txt += ["## 之前的对话", *hist, ""]
    (tdir / f"T{n}.md").write_text("\n".join(txt), encoding="utf-8")
    return notes


def turn_agent(mode):
    return runner.AGENTS["plan" if mode == "ask" else "build"]


def prompt_for(job, n, mode, extra=""):
    py = runner.solve_python(job)
    p = (HERE / "prompts" / "followup.md").read_text(encoding="utf-8")
    p = p.replace("{N}", str(n)).replace("{PYTHON}", py).replace("{MODE}", mode).replace("{MODE_ZH}", MODES[mode])
    p = p.replace("{TIME}", str(job.sc.get("turn_timeout_min", 120))).replace("{AGENT}", turn_agent(mode))
    p = p.replace("{STAGE}", "统筹" if mode == "ask" else "执行")
    if mode == "explore":
        p += "\n\nMODE explore: produce at least 10 genuinely different candidate schemes (not parameter variants) in answer.json \"candidates\" " \
             "(id C1.., name_zh, idea_zh, builds_on [library keys / full texts], novelty_zh, expected_gain_zh, risk_zh, cost_zh, quick_check " \
             "{done, result_zh}). Run a quick numerical check for the most promising 3-5 where it takes minutes, not hours.\n"
    if mode == "review":
        p += "\n\nMODE review: the candidates are in the previous explore turn's out/turns/T*/answer.json. Independent reviewers tried to " \
             f"refute them: {extra}. Weigh every objection; drop refuted candidates; select one scheme (answer.json \"selected\": " \
             "{id, why_zh, objections_answered_zh}); implement it and verify it on the user's case and the relevant IES134 scenario " \
             "against the class baseline (kit/baselines); report the numbers.\n"
    return p


def review_prompt(job, n, lens, lens_zh):
    p = (HERE / "prompts" / "review.md").read_text(encoding="utf-8")
    p = p.replace("{PYTHON}", runner.solve_python(job)).replace("{TIME}", str(job.sc.get("turn_timeout_min", 120)))
    return p.replace("{N}", str(n)).replace("{LENS}", lens).replace("{LENS_ZH}", lens_zh)


def turn_agent_step(job, step, prompt, log, rel, agent, effort, tmo):
    out = job.dir / rel
    cost = dict(tokens=0, wall_s=0)
    for attempt in range(2):
        out.unlink(missing_ok=True)
        try:
            r = runner.run_agent(job, step, web=True, prompt=prompt, logname=log, outrel=rel, agent=agent,
                                 effort=effort, timeout_min=tmo)
        finally:
            runner.scrub_outputs(job)
        for key in cost:
            cost[key] += r.get(key) or 0
        data = common.jload(out)
        try:
            contracts.check(data, contracts.SCHEMAS[step], step)
            if step == "followup":
                contracts.require(out.with_suffix(".md"))
            return data, cost
        except ValueError as exc:
            error = job.scrub(exc)
            prompt += f"\nValidation error: {error}. Correct the output and write it again."
            job.log(f"{agent}输出无效（第 {attempt + 1} 次）：{error}", "warn")
    raise runner.StepError(f"{agent}未产出有效结果：{error}", "点击「重试本轮」")


# ---- driver -------------------------------------------------------------------------------------
def run_turn(root, sid, n, cfg):
    job = runner.SolveJob(root, sid, cfg)
    t = turn_rec(job, n)
    if not t:
        return 2
    mode = t.get("mode") or "ask"
    agent = turn_agent(mode)
    set_turn(job, n, agent=agent, state="running", started=common.now(), error=None)
    job.mutate(lambda j: (j.update(state="turn_running", pid=__import__("os").getpid()), j.pop("user_stopped", None)))
    job.log(f"第 {n} 轮追问开始（{MODES[mode]}）")
    tmo = int(job.sc.get("turn_timeout_min", 120))
    try:
        notes = prep_turn_files(job, n)
        if notes:
            job.log("本轮附件：" + "；".join(notes))
        runner.sync_library(job)
        runner.push(job)
        staged = stage_tools(job)
        if staged:
            job.log(f"已为{agent}准备 IES134 工具包和 {len(staged)} 个已复现方法的代码：{', '.join(staged)}")
        outdir = f"out/turns/T{n}"
        (job.dir / outdir).mkdir(parents=True, exist_ok=True)
        extra = ""
        if mode == "review":
            res = {}

            def one(lens, lz):
                try:
                    res[lens], _ = turn_agent_step(job, "review", review_prompt(job, n, lens, lz), f"T{n}_review_{lens}",
                                                   f"{outdir}/review_{lens}.json", f"合规校验智能体（{lz}）", "high", tmo)
                except runner.StepError as e:
                    res[lens] = {"error": e.msg}
            job.log(f"{len(LENSES)} 个合规校验智能体独立评审候选方案：" + "、".join(z for _, z in LENSES))
            ths = [threading.Thread(target=one, args=lz) for lz in LENSES]
            for th in ths:
                th.start()
                time.sleep(3)
            for th in ths:
                th.join()
            ext = sorted((job.dir / "input" / "turns" / f"T{n}_reviews").glob("*.md")) if (job.dir / "input" / "turns" / f"T{n}_reviews").is_dir() else []
            extra = (f"{outdir}/review_{{{','.join(l for l, _ in LENSES)}}}.json"
                     + (f" and other models' reviews in input/turns/T{n}_reviews/ ({', '.join(p.name for p in ext)})" if ext else ""))
            for lens, z in LENSES:
                r = res.get(lens) or {}
                job.log(f"合规校验智能体（{z}）：" + (r.get("error") or r.get("summary_zh") or "已完成"))
            runner.push(job)
        job.log(f"{agent}开始第 {n} 轮：{MODES[mode]}")
        out = job.dir / outdir / "answer.json"
        a, r = turn_agent_step(job, "followup", prompt_for(job, n, mode, extra), f"T{n}", f"{outdir}/answer.json",
                               agent, "high" if mode != "ask" else "medium", tmo)
        reqs = [x for x in a.get("fulltext_wanted") or [] if isinstance(x, dict) and (x.get("doi") or x.get("title"))]
        if reqs:  # papers the engineer is asked to supply next: full record + BibTeX / RIS next to the answer
            try:
                reqs = biblio.enrich(reqs, job.root / "solver" / "library")
                biblio.write(reqs, job.dir / outdir, "requested")
                a["fulltext_wanted"] = reqs
                out.write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                job.log(f"整理所需论文题录失败：{e}", "warn")
        set_turn(job, n, state="done", finished=common.now(), wall_s=r["wall_s"], tokens=r["tokens"], summary=a.get("summary_zh"))
        job.mutate(lambda j: j.update(state="done"))
        job.log(f"第 {n} 轮完成：{(a.get('summary_zh') or '')[:120]}")
        return 0
    except runner.StepError as e:
        set_turn(job, n, state="error", finished=common.now(), error=job.scrub(e.msg))
        job.mutate(lambda j: j.update(state="done"))
        job.log(f"第 {n} 轮出错：{e.msg}", "error")
        return 1
    except Exception as e:  # noqa: BLE001
        msg = job.scrub(f"{type(e).__name__}: {str(e)[:300]}")
        set_turn(job, n, state="error", finished=common.now(), error=msg)
        job.mutate(lambda j: j.update(state="done"))
        job.log(f"第 {n} 轮出错：{msg}", "error")
        return 1


def main():
    ap = argparse.ArgumentParser(description="AI4R solve job follow-up turn")
    ap.add_argument("--root", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--turn", type=int, required=True)
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    sys.exit(run_turn(a.root, a.job, a.turn, common.load_config(a.config)))


if __name__ == "__main__":
    main()
