"""Problem-solving job runner (方法检索与求解; meeting 2026-11-19 task 1).  stdlib only.

    python -m studio.solve.runner --root BATCH_ROOT --job SOLVE_ID [--config CFG] [--from-step STEP]

New jobs run 统筹 → 执行 → 校验, or stop after the recommendation (advise).
Saved step lists govern retries and legacy jobs. A failed evaluation schedules up to two repair rounds.

Branches (studio/solve/route.py; every decision and the rules it checked are recorded in job.json "route" and
out/route.json): after analyze the scope gate may STOP the job (outside the platform's scope, or physically
ill-posed) with a stated reason, whatever the search scope; after retrieve the controller stops a doubtful problem the
library does not cover, picks the online mode (none / quick / full) and decides full-text requests: only for the
selected (best) method, only when its full text is missing locally, only when an agent says it is needed; with
coverage not_found the online search runs first and the selection is made among the papers found online.  A job
record may set force_continue=true to override a stop.

State: BATCH_ROOT/solve/<id>/job.json.  The job dir is mirrored to <solve.root>/jobs/<id>/ on solve.host, where
`library` links to <solve.root>/library (BATCH_ROOT/solver/library, synced before the first agent step).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "studio" / "web"))
import common  # noqa: E402
import jobrunner  # noqa: E402
import uploads  # noqa: E402
sys.path.insert(0, str(HERE))
import biblio  # noqa: E402
import route  # noqa: E402

from studio.solve import contracts  # noqa: E402
from studio.solve.contracts import AGENTS, DEPTHS, OUTPUTS, STAGES, STEPS  # noqa: E402

EFFORT = {"analyze": "low", "retrieve": "medium", "online": "medium", "synthesize": "medium"}
SCOPES = ("auto", "local", "online", "novel")
SCOPE_ZH = {"auto": "自动（本地优先，必要时联网）", "local": "仅本地方法库", "online": "本地 + 联网检索", "novel": "寻找新思路（组合/改进）"}
MAX_FULLTEXT = 6
DEFAULTS = {"mode": "ssh", "host": "ef", "root": "~/ai4r-solve", "codex": "~/.local/bin/codex", "model": None,
            "effort": None, "timeout_min": 60, "simulate_uploads": False, "max_parallel": 4}


class StepError(Exception):
    def __init__(self, msg, hint=""):
        super().__init__(msg)
        self.msg, self.hint = msg, hint


def scfg(cfg):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg.get("solve") or {}).items() if not k.startswith("_")})
    return out


def solve_dir(root, sid):
    return Path(root) / "solve" / sid


def load(root, sid):
    return common.jload(solve_dir(root, sid) / "job.json") or {}


def save(root, job):
    common.jdump(solve_dir(root, job["id"]) / "job.json", job)


def norm_title(s):
    return re.sub(r"[^a-z0-9一-鿿]", "", (s or "").lower())[:80]


def slug(s, n=40):
    s = re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")
    return (s[:n] or "paper")

def place_md(out: Path, dst: Path) -> bool:
    """Copy a MinerU result (out/markdown.md + out/images/) to dst; the figures go to <dst stem>_images/ beside it and
    the markdown's image links are rewritten, so agents reading dst can open the figures."""
    md = out / "markdown.md"
    if not md.is_file():
        return False
    txt = md.read_text(encoding="utf-8", errors="replace")
    img = out / "images"
    if img.is_dir() and any(img.iterdir()):
        tgt = dst.parent / f"{dst.stem}_images"
        shutil.copytree(img, tgt, dirs_exist_ok=True)
        txt = re.sub(r"\]\((?:\./)?images/", f"]({tgt.name}/", txt)
    dst.write_text(txt, encoding="utf-8")
    return True



def locked_mutate(root, sid, fn):
    """Read-modify-write job.json under an exclusive file lock (runner and web API both write it)."""
    from studio import compat
    d = solve_dir(root, sid)
    with open(d / ".job.lock", "w") as lk:
        compat.lock(lk)
        j = load(root, sid)
        fn(j)
        j["updated"] = common.now()
        save(root, j)
        return j


# ---- creation ----------------------------------------------------------------------------------
def create(root, sid, problem, files, opts, cfg):
    depth = opts.get("depth", "full")
    if depth not in DEPTHS:
        raise ValueError("invalid depth")
    d = solve_dir(root, sid)
    d.mkdir(parents=True, exist_ok=False)
    (d / "input" / "raw").mkdir(parents=True)
    saved = []
    for name, data in files or []:
        if not data:
            continue
        p = uploads.uniq(d / "input" / "raw", uploads.safe_name(name))
        p.write_bytes(data)
        saved.append({"name": p.name, "size": len(data), "kind": uploads.kind_of(p.name)})
    scope = opts.get("scope") if opts.get("scope") in SCOPES else "auto"
    sc = scfg(cfg)
    job = {"id": sid, "kind": "solve", "created": common.now(), "updated": common.now(), "state": "queued",
           "problem": problem, "scope": scope, "scope_zh": SCOPE_ZH[scope], "files": saved,
           "model": opts.get("model") or sc.get("model"), "effort": opts.get("effort") or sc.get("effort"),
           "agent_base_url": opts.get("agent_base_url"), "agent_model": opts.get("agent_model"),
           "agent_key_hint": opts.get("agent_key_hint"), "mineru_key_hint": opts.get("mineru_key_hint"), "server_parse": opts.get("server_parse", True) is not False,
           "simulate_uploads": bool(sc.get("simulate_uploads")), "test_id": opts.get("test_id"), "host": opts.get("host"),
           "depth": depth, "loops": [],
           "steps": [{"name": n, "label": l, "agent": a, "stage": stage, "state": "pending"}
                     for n, l, a, stage in (STEPS[:8] if depth == "advise" else STEPS)],
           "log": [], "fulltext": [], "route": {}, "pid": None, "owner": opts.get("owner")}
    save(root, job)
    return job


# ---- job handle --------------------------------------------------------------------------------
class SolveJob:
    """Also quacks like jobrunner.Job for jobrunner.mineru_pdf (cfg, log, scrub, key fields)."""

    def __init__(self, root, sid, cfg):
        self.root, self.id, self.cfg = Path(root), sid, cfg
        self.dir = solve_dir(root, sid)
        self.sc = scfg(cfg)
        h = (load(root, sid) or {}).get("host")
        if h:  # per-job compute host (test rounds spread jobs over both servers)
            self.sc["host"] = h
        # the visitor's MinerU / model API keys arrive in this process's environment only (server memory -> here)
        self.mineru_key = (os.environ.pop(jobrunner.KEY_ENV, "") or "").strip()
        self.operator_key = (os.environ.pop(jobrunner.OPERATOR_KEY_ENV, "") or "").strip()
        self.agent_key = (os.environ.pop(jobrunner.AGENT_KEY_ENV, "") or "").strip()
        self.api_failed = None
        self.vias = []

    def scrub(self, t):
        t = str(t or "")
        for k in (self.mineru_key, self.operator_key, self.agent_key):
            if k:
                t = t.replace(k, "***")
        return t

    def get(self):
        return load(self.root, self.id)

    def mutate(self, fn):
        return locked_mutate(self.root, self.id, fn)

    def log(self, text, level="info"):
        text = self.scrub(text)
        print(f"[{common.now()}] {text}", flush=True)
        self.mutate(lambda j: j["log"].append({"t": common.now(), "text": str(text), "level": level}))

    def step(self, name, **kw):
        def f(j):
            for s in j["steps"]:
                if s["name"] == name:
                    s.update(kw)
        self.mutate(f)

    def out(self, rel):
        return common.jload(self.dir / rel)


# ---- remote execution --------------------------------------------------------------------------
def rroot(sc):
    return sc["root"].rstrip("/")


def sync_library(job: SolveJob):
    sc = job.sc
    lib = job.root / "solver" / "library"
    if not (lib / "methods.jsonl").is_file():
        raise StepError("方法库尚未生成", "先运行 python -m studio.solve.build_library --root <batch_root> --zotero <zotero.sqlite 副本>")
    if sc["mode"] == "local":
        return str(lib)
    host = sc["host"]
    from studio import compat
    stamp = job.root / "solver" / f".synced_{host}"
    ver = str(max(p.stat().st_mtime_ns for p in lib.glob("*.json*")))
    with open(job.root / "solver" / f".sync_{host}.lock", "w") as lk:  # one sync per host at a time
        compat.lock(lk)
        if stamp.is_file() and stamp.read_text().strip() == ver:
            return f"{rroot(sc)}/library"
        rc, _, err = jobrunner.ssh(host, f"mkdir -p {common.rq(rroot(sc))}/library {common.rq(rroot(sc))}/jobs", 60)
        if rc != 0:
            raise StepError(f"无法连接计算服务器 {host}：{err.strip()[-200:]}", f"检查 `ssh {host}`")
        rc, _, err = jobrunner.sh(["rsync", "-a", "--delete", *common.RSYNC_SAFE, str(lib) + "/", f"{host}:{rroot(sc)}/library/"], 900)
        if rc != 0:
            raise StepError(f"同步方法库失败：{err.strip()[-200:]}", "检查网络后重试")
        stamp.write_text(ver)
    return f"{rroot(sc)}/library"


def push(job: SolveJob):
    sc = job.sc
    if sc["mode"] == "local":
        return
    host = sc["host"]
    rc, _, err = jobrunner.sh(["rsync", "-ac", *common.RSYNC_SAFE, "--exclude", ".k", "--exclude", "job.json", "--exclude", "input/raw/",
                               "--exclude", "runner.log", str(job.dir) + "/", f"{host}:{rroot(sc)}/jobs/{job.id}/"], 600)
    if rc != 0:
        raise StepError(f"上传任务目录失败：{err.strip()[-200:]}", "检查网络后重试")


def pull(job: SolveJob, mirror=False):
    delete = ["--delete"] if mirror else []
    sc = job.sc
    if sc["mode"] == "local":
        return
    host = sc["host"]
    rc, _, err = jobrunner.sh(["rsync", "-ac", *delete, *common.RSYNC_SAFE,
                               f"{host}:{rroot(sc)}/jobs/{job.id}/out/", str(job.dir / "out") + "/"], 600)
    if rc:
        raise StepError(f"同步结果失败：{err[-200:]}")
    jobrunner.sh(["rsync", "-a", *common.RSYNC_SAFE, "--exclude", ".k", f"{host}:{rroot(sc)}/jobs/{job.id}/logs/", str(job.dir / "logs") + "/"], 600)


SCRUB_SCRIPT = """import os,sys
from pathlib import Path
key = os.environ.get('K','').encode()
for p in [*map(Path,sys.argv[1:]), *Path('out').rglob('*')]:
    try:
        if key and not p.is_symlink() and p.is_file():
            data = p.read_bytes()
            if key in data:
                p.write_bytes(data.replace(key,b'***'))
    except OSError:
        pass
"""


def run_agent(job: SolveJob, step: str, web=False, prompt=None, logname=None, outrel=None, agent=None, effort=None,
              timeout_min=None):
    """One Codex call for an agent step; waits for it (remote nohup + polling, robust to a dropped ssh).
    Follow-up turns (studio/solve/turns.py) pass their own prompt, log folder, output file, agent name and limits."""
    sc = job.sc
    agent = agent or AGENTS.get(step, step)
    outrel = outrel or OUTPUTS[step]
    prompt = prompt if prompt is not None else step_prompt(job, step)
    j = job.get()
    if step == "online" and j.get("quick_online"):
        prompt += ("\n\nQUICK CHECK: the local library already covers this problem (see out/local_candidates.json). Run only 3-5 queries, "
                   "focused on (a) the problem card's related_fields_en (methods proven in other industries) and (b) any method clearly "
                   "better than the local top candidate. Return at most 6 candidates and at most 2 fulltext_wanted.\n")
    if j.get("scope") == "novel" and step in ("retrieve", "synthesize"):
        prompt += "\n\nThe user explicitly asked for NEW approaches: besides existing methods, propose a combined or improved method.\n"
    logrel = f"logs/{logname or step}"
    (job.dir / logrel).mkdir(parents=True, exist_ok=True)
    (job.dir / logrel / "prompt.md").write_text(prompt, encoding="utf-8")
    for f in ("rc", "codex.jsonl", "codex.stderr", "last.txt"):
        (job.dir / logrel / f).unlink(missing_ok=True)
    effort = effort or ("low" if (step == "online" and j.get("quick_online")) else (j.get("effort") or sc.get("effort") or EFFORT.get(step, "medium")))
    model = j.get("model") or sc.get("model")
    mdl = model_spec(job.cfg, model)
    if mdl and mdl.get("provider") not in ("codex", "openai"):  # Claude Code against an Anthropic-compatible endpoint
        if not job.agent_key:
            raise StepError("缺少所选模型的 API Key（网页服务重启后内存中的密钥会丢失）", "重新提交问题并填写 API Key，或改用 Codex 模型")
        inner = claude_inner(job, logrel, mdl, effort, web)
    else:
        codex = sc["codex"]
        args = [codex, "exec", "--skip-git-repo-check", "-C", ".", "-s", "workspace-write",
                "-c", f'model_reasoning_effort="{effort}"', "--json", "-o", f"{logrel}/last.txt"]
        if web:
            args += ["-c", 'web_search="live"', "-c", "sandbox_workspace_write.network_access=true"]
        api = bool(mdl and mdl.get("provider") == "openai")
        name = (j.get("agent_model") or mdl.get("api_model")) if api else (mdl.get("api_model") if mdl else None) or model
        if api and not job.agent_key:
            raise StepError("缺少所选模型的 API Key（网页服务重启后内存中的密钥会丢失）", "重新提交问题并填写 API Key")
        if name and str(name).startswith(("gpt", "o")):
            args += ["-m", name]
        quoted = " ".join(a if a.startswith("~/") else shlex.quote(a) for a in args)
        if api:
            # the visitor's OpenAI key in a throw-away CODEX_HOME (only the server's config.toml is copied, never its
            # login); the key file is read and deleted first, the home removed and the key scrubbed from the logs after
            inner = (f'echo $$ > {logrel}/pid; K="$(cat {logrel}/.k 2>/dev/null)"; : > {logrel}/.k; /bin/rm -f -- {logrel}/.k; '
                     f'unset OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; CH="$(mktemp -d)"; '
                     f'[ -f "$HOME/.codex/config.toml" ] && cp "$HOME/.codex/config.toml" "$CH/"; '
                     f'CODEX_HOME="$CH" CODEX_API_KEY="$K" {quoted} "$(cat {logrel}/prompt.md)" > {logrel}/codex.jsonl 2> {logrel}/codex.stderr; echo $? > {logrel}/rc.tmp; '
                     f'/bin/rm -rf -- "${{CH:?}}"; K="$K" {helper_python(sc)} -c {shlex.quote(SCRUB_SCRIPT)} {logrel}/codex.jsonl {logrel}/codex.stderr {logrel}/last.txt; '
                     f'mv {logrel}/rc.tmp {logrel}/rc')
        else:
            inner = (f'echo $$ > {logrel}/pid; {quoted} "$(cat {logrel}/prompt.md)" > {logrel}/codex.jsonl 2> {logrel}/codex.stderr; echo $? > {logrel}/rc')
    keyed = bool(mdl and mdl.get("provider") != "codex")
    timeout = int(timeout_min or sc.get("timeout_min", 60)) * 60
    t0 = time.time()
    if sc["mode"] == "local":
        wd = job.dir
        lib = job.root / "solver" / "library"
        if not (wd / "library").exists():
            from studio import compat
            compat.link_dir(lib, wd / "library")
        if keyed:
            kf = wd / logrel / ".k"
            fd = os.open(str(kf), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(job.agent_key)
        from studio import compat
        p = subprocess.Popen([compat.bash(), "-lc", compat.home_path(inner)], cwd=str(wd), **compat.group_kwargs())
        while p.poll() is None and time.time() - t0 < timeout:
            time.sleep(5)
        if p.poll() is None:
            compat.kill_tree(p.pid)  # the bash wrapper leads codex's process group / tree
            p.wait()
            raise StepError(f"{agent}超时（{timeout // 60} 分钟）", "点击「从此步重试」")
    else:
        push(job)
        host, rd = sc["host"], f"{rroot(sc)}/jobs/{job.id}"
        if keyed:  # the key goes over ssh stdin into a 0600 file that the wrapper reads once and deletes
            rc, _, err = jobrunner.sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host,
                                       f"umask 077 && mkdir -p {common.rq(rd)}/{logrel} && cat > {common.rq(rd)}/{logrel}/.k"], 60, input_=job.agent_key)
            if rc != 0:
                raise StepError(f"无法把 API Key 交给 {host}", "点击「从此步重试」")
        stale = " ".join(f"{logrel}/{f}" for f in ("rc", "pid", "last.txt", "codex.jsonl", "codex.stderr")) + f" {outrel}"
        launch = (f"cd {common.rq(rd)} && ln -sfn {common.rq(rroot(sc))}/library library && mkdir -p {logrel} && rm -f {stale} && "
                  f"export PATH=$HOME/.local/bin:$PATH && {(sc.get('host_env') or {}).get(host, 'true')} && (setsid nohup bash -c {shlex.quote(inner)} > /dev/null 2>&1 < /dev/null &) && echo started")
        rc, so, err = jobrunner.ssh(host, launch, 60)
        if rc != 0 or "started" not in so:
            raise StepError(f"无法在 {host} 上启动{agent}：{(err or so).strip()[-200:]}", "检查 ssh 与 codex 登录状态")
        while True:
            time.sleep(10)
            rc, so, _ = jobrunner.ssh(host, f"cat {common.rq(rd)}/{logrel}/rc 2>/dev/null", 40)
            if rc == 0 and so.strip():
                break
            if time.time() - t0 > timeout:
                jobrunner.ssh(host, f"cd {common.rq(rd)} && p=$(cat {logrel}/pid 2>/dev/null); [ -n \"$p\" ] && kill -TERM -- -$p; sleep 2; [ -n \"$p\" ] && kill -KILL -- -$p 2>/dev/null; true", 30)
                pull(job)
                raise StepError(f"{agent}超时（{timeout // 60} 分钟）", "点击「从此步重试」")
        pull(job, mirror=step == "verify")
    wall = round(time.time() - t0, 1)
    tokens = codex_tokens(job.dir / logrel / "codex.jsonl")
    return {"wall_s": wall, "tokens": tokens, "last": _read(job.dir / logrel / "last.txt")[:400]}


def _read(p):
    try:
        return Path(p).read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return ""


def codex_tokens(path: Path):
    tot = 0
    for line in _read(path).splitlines():
        if '"usage"' not in line:
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        u = ev.get("usage") or (ev.get("msg") or {}).get("usage") or {}
        if isinstance(u, dict):
            tot += int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0)
    return tot


THINK_BUDGET = {"minimal": 2000, "low": 4000, "medium": 10000, "high": 20000, "xhigh": 32000, "max": 63999}


def model_spec(cfg, model_id):
    """The composer's model entry (config models.available) for a model id, or None."""
    for m in ((cfg.get("models") or {}).get("available") or []):
        if m.get("id") == model_id:
            return m
    return None


def helper_python(sc):
    """Interpreter for the small stdlib helper scripts inside an agent wrapper: the web server's own Python when the
    job runs on this machine (on Windows `python3` in Git Bash is the Microsoft Store stub), python3 on a remote host."""
    if sc.get("mode") == "local":
        return shlex.quote(sys.executable.replace("\\", "/"))
    return "python3"


def claude_inner(job, logrel, mdl, effort, web):
    """Shell for one agent step with Claude Code (non-Codex models): same files as the Codex call (prompt.md in,
    codex.jsonl stream + last.txt answer + rc out).  The key is read from logrel/.k and that file is deleted first;
    the key is scrubbed from the logs before the wrapper exits."""
    j = job.get()
    name = j.get("agent_model") or mdl.get("api_model") or mdl.get("id")
    base = j.get("agent_base_url") or mdl.get("base_url")
    env = [f"MAX_THINKING_TOKENS={THINK_BUDGET.get(effort, 10000)}", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1"]
    if base:
        env += [f"ANTHROPIC_BASE_URL={shlex.quote(base)}", 'ANTHROPIC_AUTH_TOKEN="$K"',
                f"ANTHROPIC_MODEL={shlex.quote(name)}", f"ANTHROPIC_SMALL_FAST_MODEL={shlex.quote(name)}"]
    else:
        env += ['ANTHROPIC_API_KEY="$K"']
    args = ["claude", "-p", '"$(cat ' + logrel + '/prompt.md)"', "--output-format", "stream-json", "--verbose",
            "--permission-mode", "bypassPermissions", "--model", shlex.quote(name)]
    if not web:
        args += ["--disallowedTools", "WebSearch", "WebFetch"]
    last = ("import json,sys\nr=''\nfor l in open(sys.argv[1],errors='ignore'):\n try:\n  e=json.loads(l)\n except Exception:\n  continue\n"
            " if e.get('type')=='result': r=e.get('result') or r\nopen(sys.argv[2],'w').write(r)\n")
    unset = "unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL ANTHROPIC_MODEL OPENAI_API_KEY"
    py = helper_python(getattr(job, "sc", None) or {})
    return (f'echo $$ > {logrel}/pid; K="$(cat {logrel}/.k 2>/dev/null)"; : > {logrel}/.k; /bin/rm -f -- {logrel}/.k; {unset}; '
            f'export PATH=$HOME/.local/bin:$HOME/.npm-global/bin:$PATH; '
            f'env {" ".join(env)} {" ".join(args)} < /dev/null > {logrel}/codex.jsonl 2> {logrel}/codex.stderr; echo $? > {logrel}/rc.tmp; '
            f'{py} -c {shlex.quote(last)} {logrel}/codex.jsonl {logrel}/last.txt; '
            f'K="$K" {py} -c {shlex.quote(SCRUB_SCRIPT)} {logrel}/codex.jsonl {logrel}/codex.stderr {logrel}/last.txt; '
            f'mv {logrel}/rc.tmp {logrel}/rc')


def solve_python(job):
    if job.sc["mode"] == "local":
        return Path(sys.executable).as_posix()
    return (job.sc.get("host_python") or {}).get(job.sc["host"], "python3")


def host_run(job, action):
    """Run the same isolated helper with the interpreter the agents use on the solve host."""
    sc, host = job.sc, job.sc["host"]
    source = (HERE / "host.py").read_text(encoding="utf-8")
    timeout = 630 if action == "rerun" else 180
    t0 = time.monotonic()
    try:
        if sc["mode"] == "local":
            p = subprocess.run([solve_python(job), "-I", "-", action], cwd=job.dir, input=source,
                               capture_output=True, encoding="utf-8", timeout=timeout, check=True)
            raw = p.stdout
        else:
            push(job)
            rd = common.rq(f"{rroot(sc)}/jobs/{job.id}")
            env = (sc.get("host_env") or {}).get(host, "true")
            cmd = f"cd {rd} && {env} && {common.rq(solve_python(job))} -I - {action}"
            rc, raw, _ = jobrunner.sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, cmd], timeout, input_=source)
            if rc:
                raise ValueError("host execution failed")
        data = json.loads(raw.strip().splitlines()[-1])
        if action == "rerun":
            contracts.check(data, contracts.SCHEMAS["rerun"], action)
        elif not isinstance(data, dict) or not all(k in data for k in contracts.probe):
            raise ValueError("incomplete host probe")
        return data
    except (ValueError, IndexError, OSError, subprocess.SubprocessError, StepError) as e:
        if action == "probe":
            raise StepError("计算服务器环境探测失败", "检查 Python 环境与服务器连接") from e
        return {"ok": False, "max_rel_diff": None, "wall_s": round(time.monotonic() - t0, 2)}


def step_prompt(job, step, n=0):
    template = "replan" if step == "plan" and n else step
    p = (HERE / "prompts" / f"{template}.md").read_text(encoding="utf-8")
    p = p.replace("{PYTHON}", solve_python(job)).replace("{TIME}", str(job.sc["timeout_min"])).replace("{K}", str(n))
    if step == "plan" and not n:
        p += "\nAvailable steps and owners: " + ", ".join(f"{s['name']}={AGENTS[s['name']]}" for s in job.get()["steps"] if s["name"] in AGENTS)
    if n and step in contracts.REPAIRS:
        p += f"\nRepair round {n}: read out/plan_r{n}.json and out/evaluation.json first. Apply the requested changes."
    return p


def scrub_outputs(job):
    keys = [k.encode() for k in (job.agent_key, job.operator_key, job.mineru_key) if k]
    if not keys:
        return
    for p in (job.dir / "out").rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        data = p.read_bytes()
        if any(k in data for k in keys):
            for k in keys:
                data = data.replace(k, b"***")
            p.write_bytes(data)


def agent_step(job: SolveJob, step: str, web=False, n=0):
    replan = step == "plan" and n
    rel = f"out/plan_r{n}.json" if replan else OUTPUTS[step]
    out = job.dir / rel
    out.parent.mkdir(exist_ok=True)
    logname = f"{step}_r{n}" if n else step
    prompt = step_prompt(job, step, n)
    cost = {"tokens": 0, "wall_s": 0}
    for attempt in (1, 2):
        out.unlink(missing_ok=True)
        log = logname if attempt == 1 else logname + "_retry"
        (job.dir / "logs" / log).mkdir(parents=True, exist_ok=True)
        try:
            r = run_agent(job, step, web=web, prompt=prompt, logname=log, agent=AGENTS[step], outrel=rel)
        finally:
            scrub_outputs(job)
        for key in cost:
            cost[key] += r.get(key) or 0
        data = common.jload(out)
        try:
            contracts.validate("replan" if replan else step, data, out.parent)
            if step == "plan":
                available = {s["name"] for s in job.get()["steps"]}
                proposed = data["rerun"] if replan else [t["step"] for t in data["tasks"]]
                if not set(proposed) <= available:
                    raise ValueError("plan includes unavailable steps")
            if replan:
                common.jdump(out, data)
            return data, cost
        except (ValueError, OSError, OverflowError) as exc:
            error = job.scrub(f"{rel}: {exc}")[:500]
            if out.is_file() and not out.is_symlink():  # a rejected file is kept with the log, never shown as a result
                out.replace(job.dir / "logs" / log / "rejected.json")
            job.log(f"{AGENTS[step]}输出无效（第 {attempt} 次）：{error}", "warn")
            prompt += f"\nValidation error: {error}. Correct the output and write it again."
    account(job, step, n, cost)
    raise StepError(f"{AGENTS[step]}未产出有效结果：{error}", "点击「从此步重试」")


def account(job, step, n, cost):
    def update(j):
        st = next(s for s in j["steps"] if s["name"] == step)
        st.setdefault("runs", []).append(dict(n=n, **cost))
        for k in ("tokens", "wall_s"):
            st[k] = round((st.get(k) or 0) + cost[k], 3)
    job.mutate(update)


PROTECTED = ("problem_card.json", "work/case", "work/code", "work/results.json")


def hashes(out, paths):
    rows = []
    for rel in paths:
        path = out / rel
        for p in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if p.is_symlink():
                raise StepError("受保护目录中不能使用符号链接")
            if p.is_file():
                h = hashlib.sha256()
                with p.open("rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(block)
                rows.append({"path": p.relative_to(out).as_posix(), "sha256": h.hexdigest()})
    return rows


def verify(job, n):
    out = job.dir / "out"
    rerun = host_run(job, "rerun")
    common.jdump(out / "rerun.json", rerun)
    before = hashes(out, PROTECTED)
    with tempfile.TemporaryDirectory() as td:
        for rel in PROTECTED:
            src, dst = out / rel, Path(td) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
        try:
            data, cost = agent_step(job, "verify", n=n)
        finally:
            try:
                intact = hashes(out, PROTECTED) == before
            except (OSError, StepError):
                intact = False
            if not intact:
                (out / "work").mkdir(exist_ok=True, parents=True)
                for rel in PROTECTED:
                    src, dst = Path(td) / rel, out / rel
                    if dst.is_symlink() or dst.is_file():
                        dst.unlink()
                    elif dst.exists():
                        shutil.rmtree(dst)
                    (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst)
                job.log("校验期间受保护数据发生变化，已恢复原件，本轮未通过", "warn")
    levels = [[sum(c["pass"] for c in x["checks"]), len(x["checks"])] for x in data["levels"]]
    converged = (job.out("out/migration.json") or {}).get("converged") is True
    checks = [c for x in data["levels"] for c in x["checks"]]
    passed = intact and rerun["ok"] and converged and data["pass"] and all(contracts.settled(c) for c in checks)
    found = sum(c.get("finding") is True for c in checks)
    claimed = data["pass"]
    data.update({"pass": passed, "protected_ok": intact, "rerun_ok": rerun["ok"]})
    failures = ([] if intact else ["受保护数据发生变化"]) + ([] if rerun["ok"] else ["复算失败"]) + ([] if converged else ["计算未收敛"])
    if claimed and not failures and not passed:   # the agent's sentence would contradict its own checks
        failures = [f"{sum(not contracts.settled(c) for c in checks)} 项检查未满足"]
    if failures:
        data["conclusion_zh"] = "未通过：" + "、".join(failures)
    common.jdump(out / "rerun.json", rerun)
    common.jdump(out / "evaluation.json", data)
    return data, cost, {"pass": passed, "levels": levels, **({"findings": found} if found else {})}


def record(job, report):
    out, j = job.dir / "out", job.get()
    rec = dict(code=[x for x in hashes(out, ["work/code"]) if "__pycache__" not in x["path"]], inputs=hashes(out, ["problem_card.json", "work/case"]),
               environment=job.out("out/env_probe.json"), key_results=report["key_results"],
               engine=j.get("agent_model") or j.get("model") or "codex", finished=common.now())
    common.jdump(out / "record.json", rec)


# ---- steps -------------------------------------------------------------------------------------
def step_intake(job: SolveJob):
    j = job.get()
    inp = job.dir / "input"
    att = inp / "attachments"
    att.mkdir(parents=True, exist_ok=True)
    notes = []
    for f in j.get("files") or []:
        src = inp / "raw" / f["name"]
        if not src.is_file():
            continue
        kind = uploads.kind_of(src.name)
        if src.suffix.lower() == ".pdf":
            out = job.dir / "work" / "parse" / slug(src.stem)
            detail = jobrunner.mineru_pdf(job, src, out, f"~/ai4r-mineru/uploads/solve_{job.id}_{slug(src.stem, 20)}")
            place_md(out, att / f"{slug(src.stem)}.md")
            notes.append(f"{src.name}：{detail}")
        elif kind == "archive":
            uploads.extract_archive(src.read_bytes(), src.name, att / slug(src.stem), uploads._Budget(200 * 1024 * 1024, 2000))
            notes.append(f"{src.name}：已解压")
        elif src.suffix.lower() == ".docx":
            (att / f"{slug(src.stem)}.md").write_text(uploads.docx_to_md(src.read_bytes(), att / "images"), encoding="utf-8")
            notes.append(f"{src.name}：已转为 Markdown")
        else:
            shutil.copy2(src, att / src.name)
            notes.append(f"{src.name}：已附上")
    scope = j.get("scope", "auto")
    txt = ["# 用户问题", "", (j.get("problem") or "").strip(), "", "## 检索选项", f"- 检索范围：{SCOPE_ZH.get(scope, scope)}"]
    if j.get("files"):
        txt += ["", "## 附件", *[f"- {f['name']}（{f['kind']}，{f['size']} 字节）" for f in j["files"]]]
    (inp / "problem.md").write_text("\n".join(txt) + "\n", encoding="utf-8")
    return "；".join(notes) or "无附件，只有问题描述"


def wanted(job: SolveJob):
    """Full texts the agents asked for, deduplicated, best-ranked first."""
    req = []
    for rel in ("out/local_candidates.json", "out/online_candidates.json"):
        for x in (job.out(rel) or {}).get("fulltext_wanted") or []:
            if isinstance(x, dict) and (x.get("key") or x.get("doi") or x.get("title")):
                req.append(x)
    seen, out = set(), []
    for x in req:
        k = (x.get("doi") or "").lower() or norm_title(x.get("title")) or x.get("key")
        if k in seen:
            continue
        seen.add(k)
        out.append(x)
    return out[:MAX_FULLTEXT]


def find_local(job: SolveJob, req: dict):
    """Locate a requested paper in the local store (used only for simulated uploads)."""
    idx = common.jload(job.root / "solver" / "fulltext_index.json") or {}
    key = (req.get("key") or "").replace("doi:", "")
    if key in idx:
        return idx[key]
    doi = (req.get("doi") or (key if key.startswith("10.") else "")).lower()
    t = norm_title(req.get("title"))
    for v in idx.values():
        if (doi and (v.get("doi") or "").lower() == doi) or (t and norm_title(v.get("title")) == t):
            return v
    return None


def dossier_keys(job: SolveJob):
    """Keys of the reproduced library (methods.jsonl): papers whose dossier and code the agents already have."""
    keys = set()
    try:
        for line in (job.root / "solver" / "library" / "methods.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                k = (json.loads(line) or {}).get("key")
            except ValueError:
                continue
            if k:
                keys.add(str(k))
    except OSError:
        return None  # no library file: fall back to the candidates' tier labels
    return keys


def delivered(j):
    return [x for x in j.get("fulltext") or [] if str(x.get("state", "")).startswith("delivered")]


def record_route(job: SolveJob, stage, rec):
    """Store one branch decision (with its rule trace) in job.json "route" and mirror the whole record to out/route.json."""
    rec = dict(rec, stage=stage, t=common.now())
    j = job.mutate(lambda jj: jj.setdefault("route", {}).update({stage: rec}))
    try:
        (job.dir / "out").mkdir(exist_ok=True)
        (job.dir / "out" / "route.json").write_text(json.dumps(j.get("route") or {}, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return rec


def drop_route(job: SolveJob, stage):
    j = job.get()
    if stage in (j.get("route") or {}):
        j = job.mutate(lambda jj: jj["route"].pop(stage, None))
        try:
            (job.dir / "out" / "route.json").write_text(json.dumps(j.get("route") or {}, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass


def check_route(job: SolveJob, name):
    """After analyze / retrieve: the explicit branch decision.  Returns the stop record, or None to go on."""
    j = job.get()
    card = job.out("out/problem_card.json") or {}
    local = job.out("out/local_candidates.json") or {}

    def decide(gate):
        if name == "analyze":
            rec = dict(gate, branch="stop" if gate["decision"] == "stop" else "continue", stop=None)
            if gate["decision"] == "stop":
                rec["stop"] = {"code": gate["code"], "reason_zh": gate["reason_zh"]}
            return rec
        return route.route_after_retrieve(card, local, j.get("scope", "auto"), gate, dossier_keys(job), delivered(j))

    for later in (("after_retrieve", "fulltext") if name == "analyze" else ("fulltext",)):  # decisions of an earlier run
        drop_route(job, later)
    gate = route.scope_gate(card)
    rec = decide(gate)
    if rec["branch"] == "stop" and j.get("force_continue"):  # operator override, recorded with the stop it replaced
        rec = dict(decide(dict(gate, decision="continue")), overridden_stop=rec["stop"])
    record_route(job, "after_" + name, rec)
    if rec.get("overridden_stop"):
        job.log(f"按任务设置 force_continue 继续（原判定停止：{rec['overridden_stop'].get('reason_zh')}）", "warn")
    elif name == "retrieve":
        lab = {"stop": "停止", "fulltext": "索取选定方法的全文", "online": "联网检索", "local": "本地方法库"}.get(rec["branch"], rec["branch"])
        job.log(f"分支判定：{lab}——{rec.get('reason_zh') or ''}")
    elif gate["decision"] == "doubt":
        job.log(f"问题范围存疑（{'；'.join(gate['signals'])}），检索本地方法库后再判定是否停止", "warn")
    return rec["stop"] if rec["branch"] == "stop" else None


def finish_stopped(job: SolveJob, name, stop):
    """Stop the job with a stated reason: the remaining steps are skipped, the job ends as done with job["stopped"]."""
    names = [s["name"] for s in job.get()["steps"]]
    later = names[names.index(name) + 1:]
    why = stop.get("reason_zh") or route.STOP_ZH.get(stop.get("code"), "")
    for n in later:
        job.step(n, state="skipped", finished=common.now(), detail=f"已停止：{why}")
    job.mutate(lambda jj: jj.update(state="done", finished=common.now(),
                                    stopped={"after": name, "code": stop.get("code"), "reason_zh": why}))
    job.log(f"停止：{route.STOP_ZH.get(stop.get('code'), '超出平台范围')}——{why}", "warn")


def fulltext_requests(job: SolveJob, j):
    """The full texts to ask for, in order.  The plan is made once per search result (stored in route["fulltext"], so
    item ids F1.. stay stable while the user uploads) and recomputed after retrieve / online run again.  Jobs created
    before the route record existed keep the earlier rule (every agent request, deduplicated)."""
    if "route" not in j:
        return wanted(job)
    plan = (j.get("route") or {}).get("fulltext")
    if not plan:
        plan = route.plan_fulltext(job.out("out/local_candidates.json") or {}, job.out("out/online_candidates.json") or {},
                                   j.get("scope", "auto"), dossier_keys(job), delivered(j), stopped=bool(j.get("stopped")))
        plan = record_route(job, "fulltext", plan)
        sel = "、".join((x.get("title") or x.get("key") or "")[:40] for x in plan["selected"]) or "无"
        job.log(f"全文判定：选定方法 {sel}；索取 {len(plan['requests'])} 篇，未索取 {len(plan['dropped'])} 篇（{plan.get('why_zh') or ''}）")
    return [x for x in plan.get("requests") or [] if isinstance(x, dict)][:MAX_FULLTEXT]


def step_fulltext(job: SolveJob):
    j = job.get()
    reqs = fulltext_requests(job, j)
    ft = job.dir / "fulltext"
    ft.mkdir(exist_ok=True)
    sup = job.dir / "input" / "supplied"
    have = {x.get("id"): x for x in j.get("fulltext") or []}
    items = []
    for i, r in enumerate(reqs, 1):
        rid = f"F{i}"
        it = dict(have.get(rid) or {})
        it.update({"id": rid, "key": r.get("key"), "title": r.get("title"), "doi": r.get("doi"), "why_zh": r.get("why_zh")})
        for f in ("authors", "venue", "year", "url"):
            if r.get(f) and not it.get(f):
                it[f] = r[f]
        dst = ft / f"{rid}_{slug(r.get('title'))}.md"
        user = sorted(sup.glob(f"{rid}.*")) if sup.is_dir() else []
        if dst.is_file() and it.get("state", "").startswith("delivered"):
            pass
        elif user:
            src = user[0]
            dst.unlink(missing_ok=True)
            try:
                if src.suffix.lower() == ".pdf":
                    out = job.dir / "work" / "fulltext" / rid
                    jobrunner.mineru_pdf(job, src, out, f"~/ai4r-mineru/uploads/solve_{job.id}_{rid}")
                    place_md(out, dst)
                else:
                    shutil.copy2(src, dst)
            except Exception as e:  # noqa: BLE001
                job.log(f"解析用户上传的 {src.name} 失败：{getattr(e, 'msg', e)}", "warn")
            it["state"] = "delivered_user" if dst.is_file() else "parse_failed"
            job.log(f"已收到用户上传的全文：{r.get('title')}" if dst.is_file() else f"用户上传的全文未能解析：{r.get('title')}")
        elif j.get("simulate_uploads"):
            # Test mode stands in for the user: the PDF the user would download is taken from the local store and
            # handled exactly like an upload (copied to input/supplied, converted with MinerU).  It is shown as a user
            # upload; only the item's "via" field records where the file came from.
            loc = find_local(job, r)
            src_md = Path(loc["md"]) if loc and loc.get("md") and Path(loc["md"]).is_file() else None
            src_pdf = Path(loc["pdf"]) if loc and loc.get("pdf") and Path(loc["pdf"]).is_file() else None
            how = ""
            if src_pdf:
                sup.mkdir(parents=True, exist_ok=True)
                up = sup / f"{rid}.pdf"
                shutil.copy2(src_pdf, up)
                out = job.dir / "work" / "fulltext" / rid
                try:
                    jobrunner.mineru_pdf(job, up, out, f"~/ai4r-mineru/uploads/solve_{job.id}_{rid}")
                    if place_md(out, dst):
                        how = "MinerU 转换"
                except Exception as e:  # noqa: BLE001
                    job.log(f"MinerU 转换 {up.name} 未成功（{str(getattr(e, 'msg', e))[:120]}），改用该 PDF 已有的 MinerU 解析文本", "warn")
            if not dst.is_file() and src_md:
                shutil.copy2(src_md, dst)
                how = "该 PDF 已有的 MinerU 解析文本"
            if dst.is_file():
                it["state"] = "delivered_user"
                it["via"] = "local_store"
                job.log(f"已收到用户上传的全文：{r.get('title')}（{how}）")
            else:
                it["state"] = "missing"
                job.log(f"尚无该论文全文，需要用户下载上传：{r.get('title')}", "warn")
        else:
            it["state"] = "requested"
        items.append(it)
    # full bibliographic record + citation files for every requested paper (shown with the request)
    try:
        rich = biblio.enrich(items, job.root / "solver" / "library")
        for x, y in zip(items, rich):
            x.update({f: y.get(f) for f in ("authors", "title", "venue", "year", "doi", "url") if y.get(f)})
        if items:
            biblio.write(rich, job.dir / "out", "requested")
    except Exception as e:  # noqa: BLE001 -- metadata is best effort
        job.log(f"整理所需论文题录失败：{e}", "warn")
    index = {f"{x['id']}_{slug(x.get('title'))}.md": {k: x.get(k) for k in ("key", "title", "doi", "state")}
             for x in items if x.get("state", "").startswith("delivered")}
    (ft / "INDEX.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    job.mutate(lambda jj: jj.update(fulltext=items))
    waiting = [x for x in items if x["state"] == "requested"]
    if waiting and not j.get("skip_fulltext"):
        return None, waiting
    n = sum(1 for x in items if x["state"].startswith("delivered"))
    return f"需要全文 {len(items)} 篇，已获得 {n} 篇" + ("" if n == len(items) else f"，{len(items) - n} 篇缺全文（只依据摘要）"), []


def need_online(job: SolveJob):
    """auto: full web search when the library does not solve it; a quick, low-effort check (other industries, clearly
    better methods) when it does -- skipping the web entirely lost cross-domain answers in test round 2."""
    j = job.get()
    scope = j.get("scope", "auto")
    if scope == "local":
        return False
    if scope in ("online", "novel"):
        job.mutate(lambda jj: jj.update(quick_online=False))
        return True
    solved = route.online_mode(job.out("out/local_candidates.json") or {}, scope) == "quick"
    job.mutate(lambda jj: jj.update(quick_online=solved))
    return True


# ---- driver ------------------------------------------------------------------------------------
def advance(job, name, n, data, evaluation, detail):
    """Checkpoint both the completed step and the remaining repair sequence under one lock."""
    if evaluation and not evaluation["pass"] and n < 2:
        out = job.dir / "out"
        for key in ("evaluation", "rerun", "mapping", "algorithm", "migration"):
            shutil.copy2(out / f"{key}.json", out / f"{key}_r{n}.json")
        kept = out / "rounds" / f"r{n}"  # the repair writes over code, data and figures: keep what this round computed
        shutil.rmtree(kept, ignore_errors=True)
        for rel in ("figures", "code", "case"):
            if (out / "work" / rel).is_dir():
                shutil.copytree(out / "work" / rel, kept / rel, ignore=shutil.ignore_patterns("__pycache__"))
        if (out / "work/results.json").is_file():
            shutil.copy2(out / "work/results.json", kept / "results.json")

    def finish(j):
        st = next(s for s in j["steps"] if s["name"] == name)
        st.update(state="done", finished=common.now(), detail=detail)
        if n and name == "plan":
            j["loops"].append({**{k: data[k] for k in contracts.repair}, "n": n, "pass": False})
            j["cycle"]["todo"] = data["rerun"] + ["verify"]
        elif evaluation:
            j["evaluation"] = evaluation
            if n:
                j["loops"][-1]["pass"] = evaluation["pass"]
            if not evaluation["pass"] and n < 2:
                j["cycle"] = {"n": n + 1, "todo": ["plan"]}
            else:
                j.pop("cycle", None)
        elif n:
            j["cycle"]["todo"].pop(0)
    job.mutate(finish)


def run(root, sid, cfg, from_step=None):
    job = SolveJob(root, sid, cfg)
    j = job.get()
    steps = {s["name"]: s for s in j["steps"]}
    names = list(steps)
    start = names.index(from_step) if from_step in names else 0
    if j.get("cycle"):
        start = names.index("verify") + 1
    queue = [s for s in names[start:] if from_step or steps[s].get("state") not in ("done", "skipped")]
    job.mutate(lambda j: (j.update(state="running", pid=os.getpid(), error=None), j.pop("stopped", None), j.pop("user_stopped", None)))
    if start == 0:
        job.log("开始：方法检索与求解")
    while queue or job.get().get("cycle"):
        cycle = job.get().get("cycle")
        n = cycle["n"] if cycle else 0
        name = cycle["todo"][0] if cycle else queue.pop(0)
        label = steps[name]["label"] + (f"（第 {n} 轮调整）" if n else "")
        job.step(name, state="running", started=common.now(), finished=None, detail=None)
        data = evaluation = None
        try:
            if name == "intake":
                detail = step_intake(job)
            elif name == "fulltext":
                detail, waiting = step_fulltext(job)
                if waiting:
                    job.step(name, state="waiting", detail=f"等待用户上传 {len(waiting)} 篇论文全文")
                    job.mutate(lambda jj: jj.update(state="waiting_fulltext"))
                    job.log(f"需要用户上传 {len(waiting)} 篇论文的 PDF（或选择「跳过，仅依据摘要继续」）")
                    return 0
            elif name == "online" and not need_online(job):
                job.step(name, state="skipped", finished=common.now(), detail="仅检索本地方法库")
                job.log("按检索范围跳过联网检索")
                continue
            else:
                if name == "analyze":
                    lib = sync_library(job)
                    job.log(f"方法库已同步到计算服务器（{lib}）")
                if name == "environment":
                    common.jdump(job.dir / "out/env_probe.json", host_run(job, "probe"))
                job.log(f"{AGENTS[name]}开始：{label}")
                if name in ("retrieve", "online"):
                    drop_route(job, "fulltext")
                if name == "online" and job.get().get("quick_online"):
                    job.log("本地方法库已能解决；联网做快速核查（其他行业方法、明显更优的方法）")
                if name == "verify":
                    data, cost, evaluation = verify(job, n)
                elif n:
                    data, cost = agent_step(job, name, n=n)
                else:
                    data, cost = agent_step(job, name, web=(name == "online"))
                account(job, name, n, cost)
                if name == "report":
                    record(job, data)
                detail = summarize(name, data)
            job.log(f"完成：{label}——{detail}")
            # the branch decision comes before the checkpoint: an interruption between them repeats the step, never skips the gate
            stop = check_route(job, name) if name in ("analyze", "retrieve") else None
            advance(job, name, n, data, evaluation, detail)
            if stop:
                finish_stopped(job, name, stop)
                return 0
        except Exception as e:  # noqa: BLE001
            msg = job.scrub(e.msg if isinstance(e, StepError) else f"{type(e).__name__}: {str(e)[:300]}")
            hint = job.scrub(getattr(e, "hint", "点击「从此步重试」"))
            job.step(name, state="error", finished=common.now(), detail=msg, hint=hint)
            job.mutate(lambda jj: jj.update(state="error", error={"step": name, "msg": msg, "hint": hint}))
            job.log(f"出错（{label}）：{msg}", "error")
            return 1
    j = job.mutate(lambda j: j.update(state="done", finished=common.now()))
    if j.get("evaluation"):
        job.log("完成：四级评价" + verdict_zh(j["evaluation"]["pass"], j["evaluation"].get("findings")))
    else:
        job.log("完成：已给出方法排名与解决方案")
    return 0


def verdict_zh(ok, findings=0):
    return ("通过" if ok else "未通过") + (f"，发现 {findings} 项运行越限" if findings else "")


def summarize(step, d):
    if step == "analyze":
        return d.get("title_zh") or "问题卡已生成"
    if step == "retrieve":
        cs = d.get("candidates") or []
        cov = {"solved": "本地库可直接解决", "partial": "本地库可部分解决", "not_found": "本地库未找到对口方法"}.get(d.get("coverage"), d.get("coverage"))
        return f"{cov}；候选 {len(cs)} 个"
    if step == "online":
        return f"联网找到候选 {len(d.get('candidates') or [])} 篇"
    if step == "synthesize":
        t = {"existing_method": "已有方法可解决", "transferred_method": "迁移已有方法", "combined_method": "组合多篇论文的方法",
             "new_method": "提出新方法"}.get(d.get("answer_type"), d.get("answer_type"))
        return f"{t}；置信度 {d.get('confidence', '—')}"
    if step == "verify":
        return verdict_zh(d["pass"], sum(c.get("finding") is True for x in d["levels"] for c in x["checks"]))
    return d.get("action_zh") or d.get("summary_zh") or d.get("method_zh") or "已完成"


def main():
    ap = argparse.ArgumentParser(description="AI4R problem-solving job runner")
    ap.add_argument("--root", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--from-step", default=None, choices=[s[0] for s in STEPS])
    a = ap.parse_args()
    cfg = common.load_config(a.config)
    sys.exit(run(a.root, a.job, cfg, a.from_step))


if __name__ == "__main__":
    main()
