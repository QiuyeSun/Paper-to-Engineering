"""Job runner for papers uploaded through AI4R Studio (stdlib only).

    python studio/web/jobrunner.py --root BATCH_ROOT --job JOB_ID [--config CFG] [--from-step parse|stage|dispatch|track]

Steps (recorded in BATCH_ROOT/uploads/<id>/job.json):
  parse     paper -> markdown + images (MinerU for PDF; .md/.tex/.txt/.html/.docx converted here); supplementary PDFs too
  stage     BATCH_ROOT/papers/up_<id>/src/{paper.md, images/, supplied/, meta.json, user_prompt.txt, READY}
  dispatch  send src to the compute server and start the orchestrator (or run it locally)
  track     poll status.json and mirror the safe result files until stage == done (or the orchestrator
            reports an error / is no longer alive)

compute.mode = ssh | local | dry (record steps only) | demo (simulated progress, clearly labelled)
mineru.mode  = ssh | local | api | skip_if_md | dry

MinerU cloud API (mineru.net v4, mineru_api.py): used for every PDF of a job that was submitted with the user's
own key (env AI4R_MINERU_KEY, set by the server for this subprocess only), whatever mineru.mode says; and with
mineru.mode = api, where a job without a user key falls back to the operator key in $MINERU_API_KEY.  Both
variables are removed from os.environ at start-up, so the orchestrator, ssh and the local MinerU command never
see them.  The key is never written to job.json, logs or the job dir: job.json only gets mineru_request
("api"|"server"), mineru_key_hint (masked, e.g. "sk-…zCkL") and, after parsing, mineru_via ("api"|"server").
If the API fails and mineru.mode is ssh / local, that server MinerU parses the PDF instead (logged).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if str(HERE.parents[1]) not in sys.path:
    sys.path.insert(1, str(HERE.parents[1]))
from studio import compat as _compat  # noqa: E402
try:
    from . import common  # type: ignore
    from . import mineru_api  # type: ignore
    from . import uploads  # type: ignore
except ImportError:
    import common  # type: ignore
    import mineru_api  # type: ignore
    import uploads  # type: ignore

STEPS = [("parse", "解析论文与附件"), ("stage", "登记论文"), ("dispatch", "派发任务"), ("track", "跟踪复现进度")]
ERROR_STATES = ("error", "prep_failed", "prep_error")
_LOCAL_PROCS = {}  # key -> Popen of a locally started orchestrator (same jobrunner process)
KEY_ENV = "AI4R_MINERU_KEY"        # the user's MinerU API key for this job (server -> this subprocess only)
OPERATOR_KEY_ENV = "MINERU_API_KEY"  # optional operator key for mineru.mode = api
AGENT_KEY_ENV = "AI4R_AGENT_KEY"     # the visitor's own model API key for this job (server -> this subprocess only)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
EFFORT_ZH = {"low": "低", "medium": "中", "high": "高", "xhigh": "超高", "max": "极高"}
_AGENT_KEY = {"v": ""}               # filled in main() and popped from the environment before any child starts
SERVER_MINERU = ("ssh", "local")    # modes that can take over when the cloud API fails


def mask_key(key):
    """Short masked hint for display ("sk-…zCkL"); never enough to reconstruct the key."""
    key = (key or "").strip()
    if not key:
        return None
    if len(key) < 12:
        return "…" + key[-2:]
    return key[:3] + "…" + key[-4:]


def take_keys(environ=None):
    """Remove the MinerU keys from the environment (children must not inherit them) and return them."""
    env = os.environ if environ is None else environ
    return (env.pop(KEY_ENV, "") or "").strip(), (env.pop(OPERATOR_KEY_ENV, "") or "").strip()


class StepError(Exception):
    def __init__(self, msg, hint=""):
        super().__init__(msg)
        self.msg, self.hint = msg, hint


# ---- job record --------------------------------------------------------------------------------
def job_dir(root, jid):
    return Path(root) / "uploads" / jid


def load_job(root, jid):
    return common.jload(job_dir(root, jid) / "job.json")


def save_job(root, job):
    common.jdump(job_dir(root, job["id"]) / "job.json", job)


def create_job(root, jid, filename, data: bytes, prompt, model, cfg, rounds=None, files=None, main=None,
               mineru_key_hint=None, effort=None, agent_base_url=None, agent_model=None, agent_key_hint=None,
               server_parse=True, owner=None):
    """files: [(name, bytes)] (paper + supplementary data / archives); filename + data = the single-file form.
    mineru_key_hint: masked hint of the user's MinerU API key (the key itself never reaches this function)."""
    d = job_dir(root, jid)
    d.parent.mkdir(parents=True, exist_ok=True)
    d.mkdir(exist_ok=False)  # job ids are unique; never overwrite an existing job
    try:
        info = uploads.store(d, files if files is not None else [(filename, data)], main,
                             (cfg.get("upload") or {}).get("limits"))
    except BaseException:
        if d.parent == job_dir(root, jid).parent and d.name == jid:
            shutil.rmtree(d, ignore_errors=True)
        raise
    m = info["main"]
    ext = m["ext"]
    shutil.copyfile(d / m["path"], d / ("paper" + ext))
    (d / "prompt.txt").write_text(prompt or "", encoding="utf-8")
    models = {x["id"]: x for x in (cfg.get("models") or {}).get("available", [])}
    sup = info["supplied"]
    total = sum(f["size"] for f in info["files"])
    job = {
        "id": jid, "created": common.now(), "updated": common.now(), "state": "queued",
        "filename": m["name"], "ext": ext, "size": m["size"], "prompt": prompt or "",
        "paper_from": m["from"], "files": info["files"], "supplied": sup, "total_size": total,
        "model": model, "model_label": (models.get(model) or {}).get("label", model),
        "compute_mode": cfg["compute"]["mode"], "mineru_mode": cfg["mineru"]["mode"],
        "dry": cfg["compute"]["mode"] == "dry", "demo": cfg["compute"]["mode"] == "demo",
        "rounds": rounds or {"A": 2, "B": 2, "C": 1, "Cb": 1},
        "effort": effort or (cfg.get("models") or {}).get("effort_code", "medium"),
        "agent_base_url": agent_base_url, "agent_model": agent_model, "agent_key_hint": agent_key_hint,
        "mineru_request": "api" if mineru_key_hint else "server", "mineru_key_hint": mineru_key_hint, "mineru_via": None,
        "server_parse": bool(server_parse),  # False: a visitor's job never uses the group's own MinerU servers
        "key": None, "error": None, "hint": None, "owner": owner,  # hash of the submitting browser's visitor id
        "steps": [{"name": n, "label_zh": l, "state": "pending", "started": None, "ended": None, "detail": None} for n, l in STEPS],
        "log": [{"t": common.now(), "text": f"收到论文 {m['name']}（{m['size'] / 1048576:.2f} MB" +
                 (f"，取自压缩包 {m['from']}" if m["from"] != "upload" else "") + "）", "level": "info"}],
    }
    if sup["n_files"]:
        job["log"].append({"t": common.now(), "level": "info",
                           "text": f"附带补充材料 {sup['n_files']} 个文件（{sup['bytes'] / 1048576:.2f} MB" +
                                   (f"，其中 PDF {sup['n_pdf']} 个" if sup.get("n_pdf") else "") +
                                   (f"，跳过 {sup['n_skipped']} 个不支持或不安全的条目" if sup.get("n_skipped") else "") + "）"})
    if mineru_key_hint:
        job["log"].append({"t": common.now(), "level": "info",
                           "text": f"PDF 解析：使用你提供的 MinerU API Key（{mineru_key_hint}，云端解析，密钥不落盘）"})
    save_job(root, job)
    return job


def mark_retry(root, jid, from_step, mineru_key_hint=None):
    """mineru_key_hint: set when the retry request carried a (new) MinerU API key."""
    job = load_job(root, jid)
    if mineru_key_hint:
        job.update(mineru_request="api", mineru_key_hint=mineru_key_hint)
    names = [s["name"] for s in job["steps"]]
    i = names.index(from_step) if from_step in names else 0
    for s in job["steps"][i:]:
        s.update(state="pending", started=None, ended=None, detail=None)
    job.update(state="queued", error=None, hint=None, updated=common.now())
    job["log"].append({"t": common.now(), "text": f"从「{dict(STEPS).get(from_step, from_step)}」重新开始", "level": "info"})
    save_job(root, job)


class Job:
    def __init__(self, root, jid, cfg, mineru_key="", operator_key=""):
        self.root, self.id, self.cfg = Path(root), jid, cfg
        self.dir = job_dir(root, jid)
        # in memory only (never saved): the user's key for this job, the operator key for mineru.mode = api
        self.mineru_key, self.operator_key = mineru_key or "", operator_key or ""
        self.api_failed = None  # first cloud-API error of this run: later PDFs go straight to the fallback
        self.vias = []          # parser used per PDF in this run ("api" | "server")

    def scrub(self, text):
        """Replace any occurrence of a key in a message with its masked hint."""
        text = str(text or "")
        for k in (self.mineru_key, self.operator_key):
            if k and k in text:
                text = text.replace(k, mask_key(k) or "***")
        return text

    def get(self):
        return load_job(self.root, self.id)

    def mutate(self, fn):
        j = self.get()
        fn(j)
        j["updated"] = common.now()
        save_job(self.root, j)
        return j

    def log(self, text, level="info"):
        text = self.scrub(text)
        print(f"[{common.now()}] {text}", flush=True)
        self.mutate(lambda j: j["log"].append({"t": common.now(), "text": text, "level": level}))

    def step(self, name, **kw):
        def f(j):
            for s in j["steps"]:
                if s["name"] == name:
                    s.update(kw)
        self.mutate(f)


def sh(cmd, timeout=120, input_=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, input=input_)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except FileNotFoundError as e:
        return 127, "", str(e)


def ssh(host, remote_cmd, timeout=120):
    return sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, remote_cmd], timeout=timeout)


# ---- steps -------------------------------------------------------------------------------------
def _dry_md(pdf: Path, out: Path):
    (out / "markdown.md").write_text(f"# {pdf.stem.replace('_', ' ')}\n\n(dry run: PDF not parsed)\n", encoding="utf-8")
    return "dry 模式：未调用 MinerU"


def mineru_pdf(job: Job, pdf: Path, out: Path, rdir: str):
    """Parse one PDF into out/markdown.md (+ out/images): the MinerU cloud API when the job has a user key (or
    mineru.mode = api), else the configured server MinerU.  Returns a detail string; raises StepError."""
    mc = job.cfg["mineru"]
    mode = mc.get("mode")
    out.mkdir(parents=True, exist_ok=True)
    if job.cfg["compute"]["mode"] in ("dry", "demo"):
        return _dry_md(pdf, out)  # dry / demo runs never contact any parser (nor spend the user's API quota)
    key = job.mineru_key or (job.operator_key if mode == "api" else "")
    server_ok = (job.get() or {}).get("server_parse", True) is not False
    if not key and not server_ok:
        raise StepError("PDF 需要解析为文本：请在「PDF 解析」中填写自己的 MinerU API Key（mineru.net 可免费申请），或改为上传 Markdown / LaTeX / Word", "重新上传时在「PDF 解析」中填入 MinerU API Key；重试时也可以填入")
    if key or mode == "api":
        if not key:
            raise StepError("mineru.mode = api，但这次运行没有可用的 MinerU API Key",
                            "在上传框「PDF 解析」中选择「我的 MinerU API Key」并填入密钥；重试时也可以重新填入")
        if job.api_failed is None:
            try:
                detail = _mineru_api_parse(job, pdf, out, key)
                job.vias.append("api")
                return detail
            except mineru_api.MinerUError as e:
                msg, hint = job.scrub(e.msg), job.scrub(e.hint or "")
                if mode not in SERVER_MINERU or not server_ok:
                    raise StepError(msg, hint or "检查 MinerU API Key 与网络后点击「从此步重试」")
                job.api_failed = msg
                job.log(f"MinerU 云端 API 未能解析 {pdf.name}（{msg[:160]}），改用服务器 MinerU（{mode}）", "warn")
        elif mode not in SERVER_MINERU or not server_ok:
            raise StepError(job.api_failed, "检查 MinerU API Key 与网络后点击「从此步重试」")
        else:
            job.log(f"{pdf.name}：MinerU 云端 API 本次已失败，直接用服务器 MinerU（{mode}）解析")
    detail = _mineru_server(job, pdf, out, rdir, mode)
    if mode not in ("dry", "demo"):
        job.vias.append("server")
    return detail


def _mineru_api_parse(job: Job, pdf: Path, out: Path, key: str):
    mc = job.cfg["mineru"]
    model = mc.get("api_model") or "vlm"
    job.log(f"MinerU 云端 API 正在解析 {pdf.name}（{model} 模型）")
    try:
        return mineru_api.parse(pdf, out, key, model=model, timeout_s=int(mc.get("timeout_s", 1800)), log=job.log)
    except mineru_api.MinerUError:
        raise
    except Exception as e:  # noqa: BLE001  (bad zip, missing field, network error while downloading...)
        raise mineru_api.MinerUError(f"MinerU 云端结果处理失败：{type(e).__name__}: {str(e)[:200]}",
                                     "稍后「从此步重试」；也可以改用服务器上的 MinerU")


def _mineru_server(job: Job, pdf: Path, out: Path, rdir: str, mode: str):
    """The configured (non-API) MinerU: ssh / local / skip_if_md / dry."""
    mc = job.cfg["mineru"]
    if mode in ("dry", "demo"):
        return _dry_md(pdf, out)
    if mode == "skip_if_md":
        raise StepError("当前配置只接受 Markdown，未配置 PDF 解析服务",
                        "请先用 MinerU 把 PDF 转成 Markdown 后上传 .md 文件，或在 config.json 中把 mineru.mode 设为 ssh / local")
    if mode == "ssh":
        host = mc["host"]
        rc, _, err = ssh(host, f"mkdir -p {common.rq(rdir)}", 60)
        if rc != 0:
            raise StepError(f"无法连接 MinerU 服务器 {host}：{err.strip()[-200:] or 'ssh 失败'}",
                            f"检查 `ssh {host}` 是否可用；也可以在本地解析 PDF 后直接上传 Markdown（.md）")
        rc, _, err = sh(["scp", "-q", "-o", "BatchMode=yes", str(pdf), f"{host}:{rdir}/paper.pdf"], 600)
        if rc != 0:
            raise StepError(f"上传 PDF 到 {host} 失败：{err.strip()[-200:]}", "检查网络与磁盘空间后点击「从此步重试」")
        # A retry may find a finished result from an earlier attempt (e.g. the ssh call timed out while MinerU
        # kept running): reuse it.  Otherwise parse into a fresh output dir, because run_mineru.sh refuses a
        # non-empty one and a failed attempt leaves files behind.
        def find_md(pattern):
            rc_, so_, _ = ssh(host, f"find {common.rq(rdir)} -path '*/out*' -name {pattern} 2>/dev/null | sort | tail -1", 60)
            return so_.strip() if rc_ == 0 else ""
        md = find_md("markdown.md")
        if md:
            job.log(f"发现 {host} 上已有的 MinerU 解析结果，直接取回（{pdf.name}）")
        else:
            outdir = f"{rdir}/out_{time.strftime('%H%M%S')}"
            script = mc["script"].replace("{pdf}", f"{rdir}/paper.pdf").replace("{outdir}", outdir)
            job.log(f"MinerU 正在 {host} 上解析 {pdf.name}（standard 模式）")
            rc, so, err = ssh(host, "AI4R_MINERU_FORCE=1 " + script, int(mc.get("timeout_s", 1800)))
            if rc != 0:
                hint = ("解析可能仍在服务器上进行；稍后「从此步重试」会直接取回已完成的结果" if rc == 124 else
                        "可能是扫描版或加密 PDF。可在本地解析后上传 Markdown，或稍后「从此步重试」")
                raise StepError(f"MinerU 解析失败（rc={rc}）：{(err or so).strip()[-300:]}", hint)
            md = find_md("markdown.md") or find_md("'*.md'")
        if not md:
            raise StepError("MinerU 没有产出 Markdown", "请检查 PDF 是否可复制文字，或上传 Markdown 文件")
        mddir = str(Path(md).parent)
        rc, _, err = sh(["rsync", "-a", *common.RSYNC_SAFE, f"{host}:{md}", str(out / "markdown.md")], 600)
        sh(["rsync", "-a", *common.RSYNC_SAFE, f"{host}:{mddir}/images", str(out) + "/"], 600)
        if rc != 0 or not (out / "markdown.md").exists():
            raise StepError(f"取回解析结果失败：{err.strip()[-200:]}", "点击「从此步重试」")
        return f"MinerU 解析完成（{(out / 'markdown.md').stat().st_size // 1024} KB 文本）"
    if mode == "local":
        cmdt = mc.get("command") or ""
        if not cmdt:
            raise StepError("未配置本地解析命令 mineru.command", "在 config.json 中设置 mineru.command，或上传 Markdown")
        cmd = cmdt.replace("{pdf}", shlex.quote(str(pdf))).replace("{outdir}", shlex.quote(str(out)))
        from studio import compat
        rc, so, err = sh([compat.bash(), "-lc", cmd], int(mc.get("timeout_s", 1800)))
        if rc != 0:
            raise StepError(f"本地解析失败（rc={rc}）：{(err or so).strip()[-300:]}", "上传 Markdown 或检查本地 MinerU 环境")
        mds = sorted(out.rglob("markdown.md")) or sorted(p for p in out.rglob("*.md") if p.name != "markdown.md")
        if not mds:
            raise StepError("解析没有产出 Markdown", "上传 Markdown 文件")
        if mds[0] != out / "markdown.md":
            shutil.copy2(mds[0], out / "markdown.md")
            if (mds[0].parent / "images").is_dir() and not (out / "images").exists():
                shutil.copytree(mds[0].parent / "images", out / "images")
        return "本地解析完成"
    raise StepError(f"未知的 mineru.mode：{mode}", "可选 ssh / local / api / skip_if_md / dry")


def step_parse(job: Job):
    j = job.get()
    out = job.dir / "parsed"
    out.mkdir(exist_ok=True)
    rbase = f"{job.cfg['mineru'].get('remote_dir', '~/ai4r-mineru/uploads').rstrip('/')}/{job.id}"
    sup = job.dir / "supplied"
    pdfs = sorted(p for p in sup.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf") if sup.is_dir() else []
    mode = job.cfg["mineru"].get("mode")
    job.vias = []
    if (j["ext"] == ".pdf" or pdfs) and j.get("mineru_request") == "api" and not job.mineru_key \
            and job.cfg["compute"]["mode"] not in ("dry", "demo"):
        alt = ("服务器配置的 MinerU API 密钥" if mode == "api" and job.operator_key else
               f"服务器 MinerU（{mode}）" if mode in SERVER_MINERU else f"配置的解析方式（mineru.mode = {mode}）")
        job.log(f"这次运行没有收到你的 MinerU API Key（密钥只保存在服务器内存中，服务器重启后需要重新填入），改用{alt}", "warn")
    if j["ext"] == ".pdf":
        detail = mineru_pdf(job, job.dir / "paper.pdf", out, rbase)
    else:
        try:
            detail = uploads.paper_text(j["filename"], (job.dir / ("paper" + j["ext"])).read_bytes(), out)
        except uploads.UploadError as e:
            raise StepError(e.msg, "请改为上传论文 PDF 或 Markdown")
    # supplementary PDFs (supporting information, appendices, data sheets): parsed too, best effort
    lim = uploads.LIMITS["max_supp_pdfs"]
    done = 0
    for i, pdf in enumerate(pdfs[:lim]):
        target = pdf.parent / (pdf.stem + "_mineru")
        if (target / "markdown.md").exists():
            done += 1
            continue
        try:
            mineru_pdf(job, pdf, target, f"{rbase}_supp{i + 1}")
            done += 1
        except StepError as e:
            job.log(f"补充 PDF {pdf.name} 未能解析（{e.msg[:120]}），以原文件提供给 Agent", "warn")
    if pdfs:
        detail += f"；补充 PDF 解析 {done}/{len(pdfs)} 个" + (f"（只解析前 {lim} 个）" if len(pdfs) > lim else "")
    if job.vias:
        via = job.vias[0]  # the main paper when it is a PDF, else the first supplementary PDF
        job.mutate(lambda x: x.update(mineru_via=via))
    return detail


def guess_title(md: str, fallback: str):
    for line in md.splitlines()[:80]:
        m = re.match(r"^\s*#{1,2}\s+(.+?)\s*$", line)
        if m:
            t = re.sub(r"[*_`]", "", m.group(1)).strip()
            if 6 <= len(t) <= 300 and not re.match(r"(?i)^(abstract|摘要|introduction|keywords)", t):
                return t
    return fallback


def step_stage(job: Job):
    j = job.get()
    key = "up_" + job.id
    src = job.root / "papers" / key / "src"
    src.mkdir(parents=True, exist_ok=True)
    parsed = job.dir / "parsed"
    md = (parsed / "markdown.md").read_text(encoding="utf-8", errors="ignore")
    shutil.copy2(parsed / "markdown.md", src / "paper.md")
    if (parsed / "images").is_dir():
        shutil.copytree(parsed / "images", src / "images", dirs_exist_ok=True)
    sup = job.dir / "supplied"
    if sup.is_dir() and any(sup.iterdir()):
        shutil.copytree(sup, src / "supplied", dirs_exist_ok=True)
    title = guess_title(md, Path(j["filename"]).stem)
    year = ""
    m = re.search(r"\b(19[89]\d|20[0-4]\d)\b", md[:4000])
    if m:
        year = m.group(1)
    label = title if len(title) <= 28 else title[:26].rstrip() + "…"
    meta = {"key": key, "title": title, "year": year, "doi": None, "venue": None, "authors": [], "cites": 0,
            "label": label, "priority": 5, "user_upload": True, "force": True, "uploaded": j["created"],
            "filename": j["filename"], "model": j.get("model"), "job_id": job.id}
    if j.get("rounds"):
        meta["rounds"] = j["rounds"]
    if (j.get("supplied") or {}).get("n_files"):
        meta["supplied"] = {k: j["supplied"].get(k) for k in ("n_files", "bytes", "n_pdf")}
    if j.get("demo"):
        meta["demo"] = True
    if j.get("dry") or job.cfg["compute"]["mode"] == "dry":
        meta["dry"] = True  # dry runs are shown in the library but not counted in the KPIs
    common.jdump(src / "meta.json", meta)
    (src / "user_prompt.txt").write_text(j.get("prompt") or "", encoding="utf-8")
    (src / "READY").write_text(common.now(), encoding="utf-8")
    job.mutate(lambda x: x.update(key=key, title=title))
    extra = f"（附补充材料 {j['supplied']['n_files']} 个文件）" if (j.get("supplied") or {}).get("n_files") else ""
    return f"已登记为 {key}：{label}{extra}"


def _remote_root(cfg):
    return cfg["compute"]["root"].rstrip("/")


def _orch_env(job: Job):
    j = job.get()
    models = {m["id"]: m for m in (job.cfg.get("models") or {}).get("available", [])}
    eff = j.get("effort") if j.get("effort") in EFFORTS else job.cfg["models"].get("effort_code", "medium")
    env = {"AI4R_EFFORT_CODE": eff}
    if eff in ("high", "xhigh", "max"):  # reading the paper and setting targets gets a step more, never less
        env["AI4R_EFFORT_PREP"] = {"high": "medium", "xhigh": "high", "max": "high"}[eff]
    mdl = models.get(j.get("model") or "") or {}
    if mdl.get("provider") == "codex":
        env["AI4R_MODEL"] = mdl.get("api_model") or j["model"]
    elif mdl.get("provider") == "openai":  # Codex CLI with the visitor's own OpenAI API key (never the server login)
        env["AI4R_AGENT"] = "codex_api"
        env["AI4R_MODEL"] = j.get("agent_model") or mdl.get("api_model") or j["model"]
    elif mdl:  # any other provider: Claude Code against an Anthropic-compatible endpoint with the visitor's key
        env["AI4R_AGENT"] = "claude"
        env["AI4R_MODEL"] = j.get("agent_model") or mdl.get("api_model") or j["model"]
        base = j.get("agent_base_url") or mdl.get("base_url")
        if base:
            env["AI4R_AGENT_BASE_URL"] = base
    return env


def step_dispatch(job: Job):
    j = job.get()
    cc = job.cfg["compute"]
    key = j["key"]
    mode = cc["mode"]
    if mode == "dry":
        return "dry 模式：只记录步骤，未派发"
    if mode == "demo":
        return "演示模式：使用模拟进度（不会调用计算服务器）"
    env = _orch_env(job)
    if mode == "ssh":
        host, root = cc["host"], _remote_root(job.cfg)
        rsrc = f"{root}/papers/{key}/src"
        rc, _, err = ssh(host, f"mkdir -p {common.rq(rsrc)}", 60)
        if rc != 0:
            raise StepError(f"无法连接计算服务器 {host}：{err.strip()[-200:]}", f"检查 `ssh {host}` 后点击「从此步重试」")
        excl = [] if cc.get("launch") == "watch" else ["--exclude=READY"]
        rc, _, err = sh(["rsync", "-a", *excl, str(job.root / "papers" / key / "src") + "/", f"{host}:{rsrc}/"], 900)
        if rc != 0:
            raise StepError(f"同步论文到 {host} 失败：{err.strip()[-200:]}", "点击「从此步重试」")
        if cc.get("launch") == "watch":
            return f"已同步到 {host}，等待正在运行的批处理（--watch）接手"
        py = cc["python"]
        orch = cc.get("orchestrator", "{root}/studio/batch/orchestrator.py").replace("{root}", root)
        if cc.get("sealed"):  # a separate sealed tree (test roots): the coder sandbox must deny reads of this one
            if not str(cc["sealed"]).startswith("/"):
                raise StepError("compute.sealed 须为计算服务器上的绝对路径", "修改 config.json 后「从此步重试」")
            env["AI4R_SEALED_ROOT"] = str(cc["sealed"])
        if env.get("AI4R_AGENT") in ("claude", "codex_api"):
            if not _AGENT_KEY["v"]:
                raise StepError("缺少所选模型的 API Key（服务器重启后内存中的密钥会丢失）", "重新上传并填写 API Key")
            if env["AI4R_AGENT"] == "codex_api":
                # fail closed: an orchestrator that predates codex_api would ignore it and run Codex on the server's
                # own login (2026-11-28 test) -- never dispatch a visitor's OpenAI job to one
                rc, _, _ = ssh(host, f"grep -q 'AGENT == \"codex_api\"' {common.rq(orch)}", 60)
                if rc != 0:
                    raise StepError("计算服务器上的编排器版本过旧，尚不支持用您自己的 OpenAI API Key 运行", "请管理员更新计算服务器上的 orchestrator.py 后「从此步重试」，或改用其他模型")
            rc, _, _ = ssh(host, 'test -x "$HOME/.local/bin/claude" || command -v claude >/dev/null', 60) if env["AI4R_AGENT"] == "claude" else (0, "", "")
            if rc != 0:
                raise StepError("计算服务器尚未安装运行该模型所需的智能体程序（Claude Code）", "请管理员在计算服务器上安装后「从此步重试」，或改用 Codex 模型")
            # the orchestrator receives the path inside single quotes, where a leading ~ is not expanded: resolve it
            # on the host first (2026-11-28: a literal ~/... path left the key file unread and undeleted)
            kf = f"{root}/papers/{key}/.agent_key"
            if kf.startswith("~/"):
                rc, home, err = ssh(host, 'printf %s "$HOME"', 60)
                if rc != 0 or not (home or "").startswith("/"):
                    raise StepError("无法确定计算服务器的用户目录", "检查 `ssh " + host + "` 后点击「从此步重试」")
                kf = home.strip().rstrip("/") + kf[1:]
            rc, _, err = sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host,
                             f"umask 077 && cat > {common.rq(kf)}"], 60, input_=_AGENT_KEY["v"])
            if rc != 0:
                raise StepError("无法把 API Key 交给计算服务器", "点击「从此步重试」")
            env["AI4R_AGENT_KEY_FILE"] = kf
        envs = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        logf = f"{root}/papers/{key}/runner.log"
        cmd = dispatch_command(py, orch, root, key, env, logf, cc.get("sealed"))
        rc, so, err = ssh(host, cmd, 60)
        m = re.search(r"started\s+(\d+)", so or "")
        if rc != 0 or not m:
            raise StepError(f"启动编排器失败：{(err or so).strip()[-200:]}", "检查服务器上的 python 与 orchestrator 路径（config.json compute.*）")
        pid = int(m.group(1))
        time.sleep(3)  # a wrong python/orchestrator path dies at once: catch it here instead of in track
        rc2, so2, _ = ssh(host, f"kill -0 {pid} 2>/dev/null && echo alive || echo dead", 60)
        if rc2 == 0 and "dead" in so2:
            _, tail, _ = ssh(host, f"tail -5 {common.rq(logf)} 2>/dev/null", 60)
            last = (tail.strip().splitlines() or ["（runner.log 为空）"])[-1][:200]
            if "holds the lock" not in tail:
                raise StepError("编排器启动后立即退出：" + last, "检查服务器上的 python 与 orchestrator 路径（config.json compute.*），然后「从此步重试」")
            # an orchestrator from an earlier attempt is still working on this paper: track that one
            job.mutate(lambda x: x.update(remote_pid=None, remote_host=host))
            return f"{host} 上已有编排器在处理该论文，继续跟踪它"
        job.mutate(lambda x: x.update(remote_pid=pid, remote_host=host))
        return f"已在 {host} 启动编排器（PID {pid}，模型 {env.get('AI4R_MODEL', '默认')}，推理强度 {EFFORT_ZH.get(env['AI4R_EFFORT_CODE'], env['AI4R_EFFORT_CODE'])}）"
    if mode == "local":
        orch = common.REPO / "studio" / "batch" / "orchestrator.py"
        if env.get("AI4R_AGENT") in ("claude", "codex_api"):
            if not _AGENT_KEY["v"]:
                raise StepError("缺少所选模型的 API Key（服务器重启后内存中的密钥会丢失）", "重新上传并填写 API Key")
            kf = job.root / "papers" / key / ".agent_key"
            fd = os.open(str(kf), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(_AGENT_KEY["v"])
            env["AI4R_AGENT_KEY_FILE"] = str(kf)
        logf = open(job.dir / "orchestrator.log", "ab")
        p = subprocess.Popen([cc.get("local_python") or sys.executable, str(orch), "--root", str(job.root), "run-one", "--key", key],
                             stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env={**os.environ, **env, "PYTHONIOENCODING": "utf-8"}, **_compat.group_kwargs())
        logf.close()
        _LOCAL_PROCS[key] = p
        job.mutate(lambda x: x.update(local_pid=p.pid))
        return f"已在本机启动编排器（PID {p.pid}）"
    raise StepError(f"未知的 compute.mode：{mode}", "可选 ssh / local / dry / demo")


def dispatch_command(py, orch, root, key, env, logf, sealed=None):
    """Remote shell command that starts the orchestrator detached and prints `started <pid>` at once.
    Only `nohup ... &` goes to the background (a `cd && nohup ... &` list would background a subshell that
    keeps ssh's pipes open until the orchestrator exits)."""
    envs = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    sl = f"--sealed {common.rq(sealed)} " if sealed else ""  # compute.sealed: a test root keeps its own sealed tree
    return (f"cd ~ || exit 1; nohup env {envs} {common.rq(py)} {common.rq(orch)} --root {common.rq(root)} {sl}"
            f"run-one --key {shlex.quote(key)} > {common.rq(logf)} 2>&1 < /dev/null & echo started $!")


def mirror_paper(cfg, root: Path, key: str):
    host, rroot = cfg["compute"]["host"], _remote_root(cfg)
    dest = root / "papers" / key
    dest.mkdir(parents=True, exist_ok=True)
    return sh(["rsync", "-a", "--prune-empty-dirs", *common.RSYNC_SAFE, *common.rsync_filter_args(""),
               f"{host}:{rroot}/papers/{key}/", str(dest) + "/"], 900)


def _alive(job: Job, j, key):
    """True / False / None (unknown) for the orchestrator of this job."""
    cc = job.cfg["compute"]
    if cc["mode"] == "ssh":
        if cc.get("launch") == "watch":
            return None  # a shared `run --watch` batch owns it
        pid = j.get("remote_pid")
        probe = (f"kill -0 {int(pid)} 2>/dev/null && echo alive || echo dead" if pid else
                 f"pgrep -f {shlex.quote('run-one --key ' + key)} >/dev/null && echo alive || echo dead")
        rc, so, _ = ssh(cc["host"], probe, 60)
        if rc != 0:
            return None
        return "alive" in so
    p = _LOCAL_PROCS.get(key)
    if p is not None:
        return p.poll() is None
    return common.pid_alive(j.get("local_pid"))


def _first_line(x, n=200):
    lines = [l for l in str(x or "").splitlines() if l.strip()]
    return (lines[0] if lines else "")[:n]


def step_track(job: Job):
    j = job.get()
    cc = job.cfg["compute"]
    key, mode = j["key"], cc["mode"]
    if mode == "dry":
        return "dry 模式：不跟踪"
    if mode == "demo":
        return simulate(job)
    poll = max(3, int(cc.get("poll_s", 15)))
    deadline = time.time() + float(cc.get("max_hours", 12)) * 3600
    status_path = job.root / "papers" / key / "status.json"
    rlog = _remote_root(job.cfg) + "/papers/" + key + "/runner.log"
    fails = n = dead = 0
    last_stage = None
    mirror_warned = False

    def read_status():
        nonlocal fails
        if mode != "ssh":
            return common.jload(status_path)
        rc, so, _ = ssh(cc["host"], f"cat {common.rq(_remote_root(job.cfg) + '/papers/' + key + '/status.json')} 2>/dev/null", 60)
        if rc == 0 and so.strip():
            try:
                s = json.loads(so)
                common.jdump(status_path, s)
                fails = 0
                return s
            except Exception:  # noqa: BLE001
                return None
        if rc == 255:
            fails += 1
            if fails >= 20:
                raise StepError(f"与 {cc['host']} 的连接持续中断", "服务器上的复现仍在继续；网络恢复后点击「从此步重试」继续跟踪")
        return None

    def mirror(detail):
        nonlocal mirror_warned
        if mode != "ssh":
            return
        rc, _, err = mirror_paper(job.cfg, job.root, key)
        if rc != 0 and not mirror_warned:
            mirror_warned = True
            job.step("track", detail=detail + " · 结果同步失败：" + (err or "").strip()[-120:])

    def log_tail():
        if mode == "ssh":
            _, tail, _ = ssh(cc["host"], f"tail -20 {common.rq(rlog)} 2>/dev/null", 60)
        else:
            try:
                tail = "\n".join((job.dir / "orchestrator.log").read_text(encoding="utf-8", errors="replace").splitlines()[-20:])
            except OSError:
                tail = ""
        lines = [l for l in tail.splitlines() if l.strip()]
        return lines[-1][:200] if lines else "（日志为空）"

    while time.time() < deadline:
        n += 1
        st = read_status()
        if st:
            stage = st.get("stage")
            detail = f"{stage} · {st.get('state')}" + (f" · {st.get('round')}" if st.get("round") else "")
            if stage != last_stage or n % 4 == 0:
                last_stage = stage
                job.step("track", detail=detail)
                mirror(detail)
            if stage == "done":
                if mode == "ssh":
                    time.sleep(2)
                    mirror(detail)
                return f"复现流程结束：{st.get('state')}"
            if st.get("state") in ERROR_STATES:
                mirror(detail)
                why = _first_line(st.get("error")) or ("prep 未产出隐藏目标" if st.get("state") != "error" else "未知错误")
                raise StepError("编排器内部错误：" + why, "查看服务器上的 runner.log 后「从派发重试」")
        # liveness: a dead orchestrator must not look like a 12-hour wait
        if n % 4 == 0 or (st is None and n >= 3):
            alive = _alive(job, job.get(), key)
            if alive is False:
                dead += 1
                st2 = read_status()
                if st2 and st2.get("stage") == "done":
                    mirror("done")
                    return f"复现流程结束：{st2.get('state')}"
                if dead >= 2:
                    raise StepError("编排器已退出：" + log_tail(), "查看 runner.log 后「从派发重试」")
            elif alive:
                dead = 0
        time.sleep(poll)
    raise StepError("跟踪超时", "复现可能仍在服务器上运行；点击「从此步重试」继续跟踪")


# ---- demo simulation (clearly labelled, never presented as real results) -------------------------
def simulate(job: Job):
    j = job.get()
    key = j["key"]
    p = job.root / "papers" / key
    st = {"stage": "prep", "state": "running", "events": [], "history": [], "demo": True}

    def put(**kw):
        st.update(kw)
        st["updated"] = common.now()
        common.jdump(p / "status.json", st)

    def ev(text):
        st["events"].append({"t": common.now(), "text": "[演示] " + text})
        put()

    put()
    ev("读论文与设定隐藏目标（prep）开始")
    time.sleep(5)
    put(prep_done=True, n_targets=8, feasibility=4, category="heat_flow", state="prepared", blind_leaks=[],
        prep_run={"rc": 0, "timed_out": False, "wall_s": 412.0, "tokens": 182000})
    ev("prep 完成：可行性 4，隐藏目标 8 个")
    plan = [("A", 1, "partial", 0.375, 3), ("A", 2, "partial", 0.5, 4), ("B", 1, "reproduced", 0.75, 6)]
    best = None
    for tier, rnd, verdict, score, nok in plan:
        tag = f"{tier}{rnd}"
        put(stage=f"tier {tier}", state="running", round=tag)
        ev(f"复现 {tag} 开始")
        time.sleep(6)
        st["history"].append({"tag": tag, "tier": tier, "verdict": verdict, "score": score, "n_ok": nok, "n": 8,
                              "wall_s": 900.0 + rnd * 120, "tokens": 240000 + rnd * 30000, "timed_out": False,
                              "rerun_ok": True, "hardcode": 0, "sealed_access": False})
        if best is None or score > best["score"]:
            best = {"tag": tag, "tier": tier, "score": score, "verdict": verdict, "n_ok": nok, "n": 8}
        put(best=best)
        ev(f"{tag} 结束：{nok}/8 个目标在容差内 → {verdict}")
    put(repro_done=True, stage="IES134", state="running")
    ev("IES134 对比开始")
    time.sleep(6)
    put(ies_done=True, ies_state="done", ies_verdict="parity", ies_applicable="yes",
        ies_run={"rc": 0, "timed_out": False, "wall_s": 1300.0, "tokens": 260000})
    ev("IES134 对比完成：适用性 yes，结论 parity")
    put(stage="done", state="reproduced")
    ev("完成：reproduced")
    return "演示流程结束（模拟数据）"


STEP_FUNCS = {"parse": step_parse, "stage": step_stage, "dispatch": step_dispatch, "track": step_track}


def run(root, jid, cfg, from_step=None, mineru_key="", operator_key=""):
    job = Job(root, jid, cfg, mineru_key, operator_key)
    j = job.get()
    if not j:
        raise SystemExit(f"job {jid} not found")
    names = [s["name"] for s in j["steps"]]
    start = names.index(from_step) if from_step in names else 0
    if from_step is None:  # resume at the first step not done
        start = next((i for i, s in enumerate(j["steps"]) if s["state"] != "done"), len(names))
    job.mutate(lambda x: (x.update(state="running", error=None, hint=None, pid=os.getpid()), x.pop("user_stopped", None)))
    for name in names[start:]:
        label = dict(STEPS)[name]
        job.step(name, state="running", started=common.now(), ended=None, detail=None)
        job.log(f"{label}：开始")
        try:
            detail = STEP_FUNCS[name](job)
        except StepError as e:
            e.msg, e.hint = job.scrub(e.msg), job.scrub(e.hint)
            job.step(name, state="failed", ended=common.now(), detail=e.msg)
            job.mutate(lambda x: x.update(state="failed", error=e.msg, hint=e.hint, failed_step=name))
            job.log(f"{label}失败：{e.msg}", "error")
            return 1
        except Exception as e:  # noqa: BLE001
            msg = job.scrub(f"{type(e).__name__}: {e}")
            job.step(name, state="failed", ended=common.now(), detail=msg[:300])
            job.mutate(lambda x: x.update(state="failed", error=f"内部错误：{msg[:300]}", hint="点击「从此步重试」；如反复失败请查看 uploads/<id>/runner.log", failed_step=name))
            job.log(f"{label}出现内部错误：{msg[:300]}", "error")
            return 1
        job.step(name, state="done", ended=common.now(), detail=detail)
        job.log(f"{label}：{detail}")
    job.mutate(lambda x: x.update(state="done", failed_step=None))
    return 0


def run_safe(root, jid, cfg, from_step=None, mineru_key="", operator_key=""):
    """run() plus a last-resort handler: a crash outside the step loop must not leave the job 'running'."""
    try:
        return run(root, jid, cfg, from_step, mineru_key, operator_key)
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001
        try:
            j = load_job(root, jid) or {}
            cur = next((s["name"] for s in j.get("steps", []) if s.get("state") == "running"), None)
            for s in j.get("steps", []):
                if s["name"] == cur:
                    s.update(state="failed", ended=common.now(), detail=f"{type(e).__name__}: {e}"[:300])
            j.update(state="failed", error=f"任务进程异常退出：{type(e).__name__}: {e}"[:300],
                     hint="点击「从此步重试」；如反复失败请查看 uploads/<id>/runner.log", failed_step=cur, updated=common.now())
            save_job(root, j)
        except Exception:  # noqa: BLE001
            pass
        return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--from-step", default=None)
    a = ap.parse_args()
    user_key, operator_key = take_keys()  # before any child process is started
    _AGENT_KEY["v"] = (os.environ.pop(AGENT_KEY_ENV, "") or "").strip()
    cfg = common.load_config(a.config)
    sys.exit(run_safe(Path(a.root).expanduser().resolve(), a.job, cfg, a.from_step, user_key, operator_key))


if __name__ == "__main__":
    main()
