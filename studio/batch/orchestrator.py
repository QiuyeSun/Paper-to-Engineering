"""Batch reproduction orchestrator (runs on the compute server).

    python orchestrator.py --root ~/ai4r-batch run [--keys K1,K2] [--prep-workers 2] [--code-workers 5]
    python orchestrator.py --root ~/ai4r-batch run-one --key K [--prompt-file F]
    python orchestrator.py --root ~/ai4r-batch status

Per paper:  prep (reads the full paper; writes sealed targets, a blind copy and a brief)
         -> tier A  blind reproduction           (<= 2 rounds; feedback: pass/fail, missing ids, errors)
         -> tier B  with the paper's targets     (<= 2 rounds; feedback: per-target errors)
         -> tier C  with supplemented conditions (1 round, +1 if promising)
         -> IES134  comparison                   (if reproduced or partial)
The first tier that reaches "reproduced" stops the tier ladder.  Fixed round limits: a paper that
does not reproduce is labelled and the batch moves on.  Scheduling order: after prep,
code workers pick the prepared paper with the highest feasibility, then the most citations.

Layout
  ROOT/papers/<key>/src/{paper.md, images/, meta.json}    staged inputs (private)
  ROOT/papers/<key>/work/                                 coder workspace (blind copy + brief)
  ROOT/papers/<key>/ies134/                               IES134 workspace
  ROOT/papers/<key>/rounds/<tier><n>/                     per-round snapshot + score.json + codex log
  ROOT/papers/<key>/status.json, summary.json
  SEALED/<key>/prep/                                      prep workspace (full paper, targets) - never given to coders
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from studio import compat  # noqa: E402  (POSIX / Windows locks and process trees)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scorer  # noqa: E402

PROMPTS = HERE / "prompts"
HOME = Path.home()
CODEX = shutil.which("codex") or str(HOME / ".local/bin/codex")
PY_CANDIDATES = [HOME / "miniforge3/envs/ai4r-batch/bin/python", HOME / "miniforge3/envs/ai4r-ies-pp/bin/python"]
PYTHON = next((str(p) for p in PY_CANDIDATES if p.exists()), sys.executable)

TIERS = {
    "A": {"name": "blind: the paper's results are hidden", "max": 2},
    "B": {"name": "with the paper's target values visible", "max": 2},
    "C": {"name": "with supplemented parameters/conditions allowed", "max": 1, "bonus": 1},
}
ROUND_TIMEOUT_S = int(os.environ.get("AI4R_ROUND_TIMEOUT", 45 * 60))
PREP_TIMEOUT_S = int(os.environ.get("AI4R_PREP_TIMEOUT", 25 * 60))
RERUN_TIMEOUT_S = int(os.environ.get("AI4R_RERUN_TIMEOUT", 20 * 60))
MODEL = os.environ.get("AI4R_MODEL")  # None -> codex config default
# Coding agent: "codex" (default, Codex CLI) or "claude" (Claude Code CLI against an Anthropic-compatible endpoint:
# Anthropic itself, or DeepSeek / Kimi / Qwen ... via AI4R_AGENT_BASE_URL). Web uploads with a visitor's own API key
# use "claude"; the key arrives in a one-off 0600 file (AI4R_AGENT_KEY_FILE) that is read once and deleted, so it is
# never on a command line, in the environment of this process's parent, or left on disk.
# "codex_api" = Codex CLI with the visitor's own OpenAI API key (CODEX_API_KEY) in a throw-away CODEX_HOME, so the
# server's own Codex login is never used for a visitor's job.
AGENT = os.environ.get("AI4R_AGENT", "codex")
AGENT_BASE_URL = os.environ.get("AI4R_AGENT_BASE_URL") or None
CLAUDE = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
AGENT_KEY = None
_kf = os.environ.pop("AI4R_AGENT_KEY_FILE", None)
if _kf:
    _kf = os.path.expanduser(_kf)  # a ~/ path from an older web runner (it arrives quoted, unexpanded)
    try:
        AGENT_KEY = Path(_kf).read_text().strip() or None
    except OSError:
        AGENT_KEY = None
    finally:
        try:
            Path(_kf).unlink()
        except OSError:
            pass
# reasoning effort -> Claude Code thinking budget (Codex takes the effort name directly)
THINK_BUDGET = {"minimal": 2000, "low": 4000, "medium": 10000, "high": 20000, "xhigh": 32000, "max": 63999}
EFFORT_PREP = os.environ.get("AI4R_EFFORT_PREP", "low")
EFFORT_CODE = os.environ.get("AI4R_EFFORT_CODE", "medium")
# IES134 acceptance gate (ies134_gate.py): the stage's success is the independent equation check of the migrated
# method's solution_base.json; on fail / 未核验 the per-check residuals go back to the same agent, at most 2 retries.
# AI4R_IES_GATE=0 restores the earlier behaviour (stage done as soon as ies134_results.json parses).
IES_GATE = os.environ.get("AI4R_IES_GATE", "1") != "0"
IES_GATE_RETRIES = max(0, min(2, int(os.environ.get("AI4R_IES_GATE_RETRIES", "2"))))

_lock = threading.Lock()
_stop = threading.Event()


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def leak_reviewed(key: str) -> dict:
    """Target ids of paper ``key`` whose blind-copy leak flag an audit found to be a coincidence (leak_reviewed.json)."""
    try:
        d = json.loads((HERE / "leak_reviewed.json").read_text())
    except (OSError, ValueError):
        return {}
    v = d.get(key)
    return {str(k): str(r) for k, r in v.items()} if isinstance(v, dict) else {}


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    tmp.replace(p)


def log(msg):
    line = f"[{now()}] {msg}"
    with _lock:
        print(line, flush=True)


class Paper:
    def __init__(self, root: Path, sealed: Path, key: str):
        self.key = key
        self.dir = root / "papers" / key
        self.src = self.dir / "src"
        self.work = self.dir / "work"
        self.ies = self.dir / "ies134"
        self.rounds = self.dir / "rounds"
        self.sealed = sealed / key
        self.prep = self.sealed / "prep"
        self.status_path = self.dir / "status.json"
        self.meta = jload(self.src / "meta.json", {}) or {}

    # ---- status -------------------------------------------------------------------------------
    def status(self):
        return jload(self.status_path, {}) or {}

    def update(self, **kw):
        with _lock:
            st = self.status()
            st.update(kw)
            st["updated"] = now()
            jdump(self.status_path, st)
            return st

    def event(self, text, **kw):
        with _lock:
            st = self.status()
            ev = st.setdefault("events", [])
            ev.append({"t": now(), "text": text, **kw})
            st["events"] = ev[-200:]
            st["updated"] = now()
            jdump(self.status_path, st)
        log(f"{self.key}: {text}")

    def user_request(self):
        p = self.src / "user_prompt.txt"
        if p.exists() and p.read_text().strip():
            return "\nUser request for this paper (from the web interface; follow it where it does not conflict with the rules):\n> " + p.read_text().strip().replace("\n", "\n> ") + "\n"
        return ""


# ---- codex -------------------------------------------------------------------------------------
NET_ERR = re.compile(r"workspace routing discovery failed|waiting for network|error sending request|stream disconnected|"
                     r"Connection (?:reset|refused)|failed to connect|dns error|tls handshake|timed out waiting for", re.I)
AUTH_ERR = re.compile(r"\b401 Unauthorized|invalid_api_key|Incorrect API key|authentication_error|invalid x-api-key|"
                      r"\b403 Forbidden|insufficient_quota|Insufficient Balance|\b402\b", re.I)
NET_WAIT_MAX_S = int(os.environ.get("AI4R_NET_WAIT_MAX_S", str(24 * 3600)))
_net_lock = threading.Lock()


def _network_failure(logdir: Path, r: dict):
    """Codex exited without doing any work because the model service was unreachable (proxy / network outage).
    Such a run is not a round: the caller waits and runs it again instead of recording a failure."""
    if r["rc"] == 0 or r["timed_out"] or r["tokens"]:
        return False
    tail = ""
    for f in ("codex.jsonl", "codex.stderr"):
        try:
            tail += (logdir / f).read_text(errors="ignore")[-6000:]
        except OSError:
            pass
    if AUTH_ERR.search(tail):  # a rejected API key is not an outage: fail now instead of waiting up to a day
        return False
    return bool(NET_ERR.search(tail))


def codex_run(workdir: Path, prompt: str, logdir: Path, effort: str, timeout_s: int, add_dirs=()):
    """codex_once, repeated (with back-off, up to NET_WAIT_MAX_S) while the model service is unreachable."""
    t0, wait = time.time(), 120
    while True:
        r = codex_once(workdir, prompt, logdir, effort, timeout_s, add_dirs)
        if not _network_failure(logdir, r) or _stop.is_set() or time.time() - t0 > NET_WAIT_MAX_S:
            if time.time() - t0 > r["wall_s"] + 60:
                r["net_wait_s"] = round(time.time() - t0 - r["wall_s"])
            return r
        with _net_lock:
            log(f"Codex 无法连接模型服务（网络/代理中断），{wait} 秒后重试：{logdir}")
        for _ in range(wait // 5):
            if _stop.is_set():
                break
            time.sleep(5)
        wait = min(wait * 2, 900)


def _variant_base(workdir: Path):
    """papers/<base>/ when the paper being worked on (papers/<key>/...) is a re-run of <base> with another model."""
    p = Path(workdir).resolve()
    for d in (p, *p.parents):
        if d.parent.name == "papers":
            try:
                base = json.loads((d / "src" / "meta.json").read_text()).get("variant_of")
            except Exception:
                return None
            return (d.parent / base) if base and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", str(base)) else None
    return None


def claude_once(workdir: Path, prompt: str, logdir: Path, effort: str, timeout_s: int, add_dirs=()):
    """Same contract as codex_once, with Claude Code. The stream goes to codex.jsonl so the integrity checks
    (sealed_access, token count) read it unchanged; the final answer goes to last_message.txt."""
    logdir.mkdir(parents=True, exist_ok=True)
    (logdir / "prompt.md").write_text(prompt)
    if not AGENT_KEY:
        (logdir / "codex.stderr").write_text("no API key for the selected model\n")
        return {"rc": 2, "timed_out": False, "wall_s": 0.0, "tokens": 0}
    sealed = str(Path(os.environ.get("AI4R_SEALED_ROOT") or (HOME / "ai4r-batch-sealed")))
    deny = [f"Read({sealed}/**)", f"Bash(*{sealed}*)", "WebFetch", "WebSearch"]
    base = _variant_base(workdir)
    if base is not None:  # a re-run of a paper with another model must not read the original run next to it
        deny += [f"Read({base}/**)", f"Grep({base}/**)", f"Glob({base}/**)", f"Bash(*{base}*)", f"Bash(*{base.name}/*)"]
    cmd = [*compat.cli_argv(CLAUDE), "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "bypassPermissions", "--disallowedTools", *deny]
    if MODEL:
        cmd += ["--model", MODEL]
    for d in add_dirs:
        cmd += ["--add-dir", str(d)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "OPENAI_"))}
    env["PATH"] = f"{HOME}/.local/bin:{HOME}/.npm-global/bin:{Path(PYTHON).parent}:" + env.get("PATH", "")
    if AGENT_BASE_URL:
        env["ANTHROPIC_BASE_URL"] = AGENT_BASE_URL
        env["ANTHROPIC_AUTH_TOKEN"] = AGENT_KEY
        if MODEL:
            env["ANTHROPIC_MODEL"] = env["ANTHROPIC_SMALL_FAST_MODEL"] = MODEL
    else:
        env["ANTHROPIC_API_KEY"] = AGENT_KEY
    env["MAX_THINKING_TOKENS"] = str(THINK_BUDGET.get(effort, 10000))
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    tmp = logdir / ".tmp"  # per-run scratch: concurrent runs never share /tmp files
    tmp.mkdir(parents=True, exist_ok=True)
    env["TMPDIR"] = str(tmp)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        env.setdefault(k, "2")
    t0 = time.time()
    timed_out = False
    with open(logdir / "codex.jsonl", "wb") as out, open(logdir / "codex.stderr", "wb") as err:
        p = subprocess.Popen(cmd, cwd=str(workdir), stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=env,
                             **compat.group_kwargs())
        while p.poll() is None:
            if time.time() - t0 > timeout_s or _stop.is_set():
                timed_out = True
                try:
                    compat.kill_tree(p.pid, hard=False)
                    time.sleep(5)
                    compat.kill_tree(p.pid, hard=True)
                except Exception:
                    pass
                break
            time.sleep(5)
    final, tokens = "", 0
    try:
        for line in (logdir / "codex.jsonl").read_text(errors="ignore").splitlines():
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "result":
                final = ev.get("result") or final
                u = ev.get("usage") or {}
                tokens = int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0) + \
                    int(u.get("cache_read_input_tokens", 0) or 0) + int(u.get("cache_creation_input_tokens", 0) or 0)
    except OSError:
        pass
    (logdir / "last_message.txt").write_text(final or "")
    for f in ("codex.jsonl", "codex.stderr", "last_message.txt"):  # a key echoed by a tool never stays in the logs
        fp = logdir / f
        try:
            t = fp.read_text(errors="ignore")
            if AGENT_KEY in t:
                fp.write_text(t.replace(AGENT_KEY, "***"))
        except OSError:
            pass
    return {"rc": p.returncode if p.returncode is not None else -9, "timed_out": timed_out,
            "wall_s": round(time.time() - t0, 1), "tokens": tokens}


def codex_once(workdir: Path, prompt: str, logdir: Path, effort: str, timeout_s: int, add_dirs=()):
    if AGENT == "claude":
        return claude_once(workdir, prompt, logdir, effort, timeout_s, add_dirs)
    logdir.mkdir(parents=True, exist_ok=True)
    (logdir / "prompt.md").write_text(prompt)
    cmd = [*compat.cli_argv(CODEX), "exec", "--skip-git-repo-check", "-C", str(workdir), "-s", "workspace-write",
           "-c", f'model_reasoning_effort="{effort}"', "--json", "-o", str(logdir / "last_message.txt")]
    if MODEL:
        cmd += ["-m", MODEL]
    for d in add_dirs:
        cmd += ["--add-dir", str(d)]
    cmd.append(prompt)
    env = dict(os.environ)
    env["PATH"] = f"{HOME}/.local/bin:{Path(PYTHON).parent}:" + env.get("PATH", "")
    api_home = None
    if AGENT == "codex_api":
        if not AGENT_KEY:
            (logdir / "codex.stderr").write_text("no API key for the selected model\n")
            (logdir / "codex.jsonl").write_text("")
            return {"rc": 2, "timed_out": False, "wall_s": 0.0, "tokens": 0}
        import tempfile
        api_home = Path(tempfile.mkdtemp(prefix="ai4r-codex-"))
        src_cfg = HOME / ".codex" / "config.toml"  # proxy / sandbox settings only; never the server's auth.json
        if src_cfg.is_file():
            shutil.copy(src_cfg, api_home / "config.toml")
        for k in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            env.pop(k, None)
        env["CODEX_HOME"] = str(api_home)
        env["CODEX_API_KEY"] = AGENT_KEY
    env.setdefault("OMP_NUM_THREADS", "2")
    env.setdefault("OPENBLAS_NUM_THREADS", "2")
    env.setdefault("MKL_NUM_THREADS", "2")
    t0 = time.time()
    with open(logdir / "codex.jsonl", "wb") as out, open(logdir / "codex.stderr", "wb") as err:
        p = subprocess.Popen(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=env, **compat.group_kwargs())
        timed_out = False
        while p.poll() is None:
            if time.time() - t0 > timeout_s or _stop.is_set():
                timed_out = True
                try:
                    compat.kill_tree(p.pid, hard=False)
                    time.sleep(5)
                    compat.kill_tree(p.pid, hard=True)
                except Exception:
                    pass
                break
            time.sleep(5)
    wall = time.time() - t0
    tokens = codex_tokens(logdir / "codex.jsonl")
    if api_home is not None:
        shutil.rmtree(api_home, ignore_errors=True)
        for f in ("codex.jsonl", "codex.stderr", "last_message.txt"):
            fp = logdir / f
            try:
                t = fp.read_text(errors="ignore")
                if AGENT_KEY and AGENT_KEY in t:
                    fp.write_text(t.replace(AGENT_KEY, "***"))
            except OSError:
                pass
    return {"rc": p.returncode, "timed_out": timed_out, "wall_s": round(wall, 1), "tokens": tokens}


def codex_tokens(path: Path):
    tot = 0
    try:
        for line in path.read_text(errors="ignore").splitlines():
            if '"usage"' not in line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            u = ev.get("usage") or (ev.get("msg") or {}).get("usage") or {}
            if isinstance(u, dict):
                tot += int(u.get("input_tokens", 0) or 0) + int(u.get("output_tokens", 0) or 0)
    except Exception:
        pass
    return tot


def sealed_access(logdir: Path, sealed_root: Path, paper_dir: Path = None):
    """True when the coder's log shows it touched the hidden side: the sealed tree, or -- since the sandbox restricts
    writes, not reads -- the paper's own folders outside work/ (src/ holds the full paper, rounds/ and runs_prev/
    hold earlier transcripts)."""
    try:
        txt = (logdir / "codex.jsonl").read_text(errors="ignore")
    except Exception:
        return False
    if str(sealed_root) in txt or "ai4r-batch-sealed" in txt:
        return True
    pats = [r"\.\./(src|rounds|runs_prev|ies134|orig|notes)\b", r"\.\./\.\./"]  # orig/: website copies of paper figures; notes/: curator logs
    if paper_dir is not None:
        pats.append(re.escape(str(paper_dir)) + r"/(src|rounds|runs_prev|ies134|orig|notes)\b")
    return any(re.search(x, txt) for x in pats)


# ---- stages ------------------------------------------------------------------------------------
def fill(template: str, **kw):
    for k, v in kw.items():
        template = template.replace("{" + k + "}", str(v))
    return template


SUPPLIED_PREP = (
    "Supplementary files supplied by the user with this paper: `supplied/` (list in `supplied/MANIFEST.json`; "
    "supplementary PDFs parsed by MinerU are in `*_mineru/markdown.md`). They are INPUTS the paper itself may not "
    "print (network data, parameters, code, measurements, appendices): use them when judging feasibility and choosing "
    "targets, and name the relevant files in brief.md. If a supplied file contains the paper's own RESULTS (result "
    "tables, solved states, output time series), list it in `supplied_hidden.json` as "
    '{"hide": ["path relative to supplied/"], "why_zh": "..."}: hidden files are withheld from the blind tier and '
    "given from tier B on.\n")
SUPPLIED_CODE = (
    "- `paper/supplied/`: data, code and supplementary material supplied by the user with the paper (see "
    "`paper/supplied/MANIFEST.json`; parsed supplementary PDFs in `*_mineru/markdown.md`). Use these inputs instead of "
    "assumptions where they apply, read them with Python (pandas, openpyxl, scipy.io), and cite the files you used in "
    "ASSUMPTIONS.md.{WITHHELD}\n")
TEXT_EXT = {".csv", ".tsv", ".txt", ".dat", ".json", ".xml", ".md", ".m", ".py", ".yaml", ".yml", ".raw", ".cdf", ".tex", ".html", ".htm"}


SUPPLIED_STUB = "SEALED.txt"

# Standard public test systems (BATCH_ROOT/kit/stdcases, built by build_stdcases.py): linked read-only into the prep
# and coder folders, so a paper is not blocked only because e.g. the IEEE 37 feeder cannot be downloaded offline
STDCASES_PREP = (
    "Standard public test systems are pre-installed in `stdcases/` (read `stdcases/README.md`; `stdcases/INDEX.json` "
    "lists them: MATPOWER cases incl. IEEE 14/30/39/57/118/300 and the IEEE 33/69-bus distribution systems, the IEEE "
    "13/34/37/123 node feeders with line configurations and loads, the Belgian 20-node gas network, GasLib-11/24/40/134/135/582/4197, "
    "Barry Island). They hold inputs only. A result whose CORE inputs are an unmodified system of this library is a "
    "valid target; name the library file in brief.md. An author-modified variant still needs the paper's own data.\n")
STDCASES_CODE = ("- `stdcases/`: pre-installed public standard test systems (inputs only; read `stdcases/README.md`, loaders in "
                 "`stdcases/stdcases.py`). Use them for any standard case the paper builds on and name the file you used "
                 "in ASSUMPTIONS.md. Do not write into this folder.\n")


def link_stdcases(pp: "Paper", dst: Path) -> bool:
    """Symlink BATCH_ROOT/kit/stdcases into dst (copy if symlinks are not possible). False when no library exists."""
    std = pp.dir.parent.parent / "kit" / "stdcases"
    if not (std / "INDEX.json").exists():
        return False
    link = dst / "stdcases"
    if link.is_symlink() or link.exists():
        return True
    compat.link_dir(std, link)
    return True


def _supplied_files(root: Path):
    return sorted(p for p in root.rglob("*") if p.is_file() and p.name not in ("MANIFEST.json", SUPPLIED_STUB)) if root.is_dir() else []


def supplied_dir(pp) -> Path:
    """Where the user-supplied files live: src/supplied/ until the first prep, then SEALED/<key>/src_supplied/ (the
    coder sandbox restricts writes, not reads, so withheld author code must not stay next to work/).  A newly staged
    src/supplied/ with real files wins, so re-staging supplementary data still works."""
    if _supplied_files(pp.src / "supplied"):
        return pp.src / "supplied"
    return pp.sealed / "src_supplied"


_NUM_TOK = re.compile(r"(?<![\w.])-?(\d+)(?:\.(\d+))?(?![\w.])")


def _shape(s: str):
    m = _NUM_TOK.fullmatch(s.lstrip("-")) if s else None
    return (len(m.group(1)), len(m.group(2) or "")) if m else None


class _Chance:
    """How likely a printed number appears in a text by coincidence: a long data table (hourly prices, generator
    outputs) contains most 4-digit values of a given shape, so finding one there says nothing.  For a shape with
    i integer and d decimal digits there are about 9*10**(i+d-1) possible values; a hit is evidence only when the
    text holds few distinct numbers of that shape (expected chance hit < 5 %)."""

    def __init__(self, txt: str):
        self.by = {}
        for m in _NUM_TOK.finditer(txt):
            self.by.setdefault((len(m.group(1)), len(m.group(2) or "")), set()).add(m.group(0).lstrip("-"))

    def likely(self, s: str) -> bool:
        sh = _shape(s)
        if not sh:
            return False
        return len(self.by.get(sh, ())) / (9 * 10 ** (sh[0] + sh[1] - 1)) >= 0.05


def _value_in(s: str, txt: str, chance=None) -> bool:
    if not re.search(r"(?<![\d.])" + re.escape(s) + r"(?![\d])", txt):
        return False
    return not (chance and chance.likely(s))


def _supplied_leaks(f: Path, targets):
    """Target values (>= 4 significant digits, as printed) found in a text file; a file is withheld only when it
    holds at least two different targets, so ordinary input data that share one number with a result stay visible.
    Matches a long table would contain by chance do not count (_Chance)."""
    if f.suffix.lower() not in TEXT_EXT or f.stat().st_size > 20 * 1048576:
        return []
    txt = f.read_text(errors="ignore")
    ch = _Chance(txt)
    hits = []
    for tg in targets:
        v = tg.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            s_ = "%g" % v
            if len(re.sub(r"[^0-9]", "", s_).strip("0")) >= 4 and _value_in(s_, txt, ch):
                hits.append(tg.get("id"))
    return hits if len(set(hits)) >= 2 else []


def supplied_note(pp, withheld=False):
    if not _supplied_files(pp.work / "paper" / "supplied") and not withheld:
        return ""
    w = (" Some supplied files (the paper's results, or the authors' own code) are withheld in this tier." if withheld else "")
    return SUPPLIED_CODE.replace("{WITHHELD}", w)


def stage_prep(pp: Paper):
    st = pp.status()
    if (pp.prep / "targets.json").exists() and (pp.prep / "paper_blind.md").exists() and st.get("prep_done"):
        return True
    pp.update(stage="prep", state="running")
    pp.event("读论文与设定隐藏目标（prep）开始")
    pp.prep.mkdir(parents=True, exist_ok=True)
    full = full_text_dir(pp)
    shutil.copy2(full / "paper.md", pp.prep / "paper.md")
    shutil.copy2(pp.src / "meta.json", pp.prep / "meta.json")
    if (full / "images").is_dir() and not (pp.prep / "images").exists():
        shutil.copytree(full / "images", pp.prep / "images")
    sdir = supplied_dir(pp)
    has_sup = bool(_supplied_files(sdir))
    if has_sup:
        shutil.copytree(sdir, pp.prep / "supplied", dirs_exist_ok=True, ignore=shutil.ignore_patterns(SUPPLIED_STUB))
    # the supplied-files note rides in the USER_REQUEST slot, so the prompt files stay compatible with a batch
    # process started before this feature (it fills only the placeholders it knows)
    has_std = link_stdcases(pp, pp.prep)
    prompt = fill((PROMPTS / "prep.md").read_text(), PYTHON=PYTHON,
                  USER_REQUEST=(SUPPLIED_PREP if has_sup else "") + (STDCASES_PREP if has_std else "") + pp.user_request())
    r = codex_run(pp.prep, prompt, pp.sealed / "prep_logs", EFFORT_PREP, PREP_TIMEOUT_S)  # transcript quotes results
    if _stop.is_set():
        raise SystemExit("stopped")
    t = jload(pp.prep / "targets.json")
    ok = bool(t) and (pp.prep / "paper_blind.md").exists() and (pp.prep / "brief.md").exists()
    ntg = len((t or {}).get("targets", []))
    feas = ((t or {}).get("feasibility") or {}).get("score")
    pp.update(prep_done=ok, prep_run=r, n_targets=ntg, feasibility=feas,
              category=(t or {}).get("category"), state="prepared" if ok else "prep_failed")
    pp.event(f"prep 完成：可行性 {feas}，隐藏目标 {ntg} 个" if ok else f"prep 失败（rc={r['rc']}, timeout={r['timed_out']}）")
    if ok:
        build_work(pp)
        seal_src(pp)
    return ok


STUB = "SEALED: the full text was moved to the sealed tree after prep (coders read paper/paper.md, the blind copy).\n"


def full_text_dir(pp: Paper) -> Path:
    """Where the full paper text lives: src/ until the first prep, then SEALED/<key>/src_full/ (src/paper.md is a
    stub).  A newly staged src/paper.md (not the stub) wins, so re-staging a paper still works."""
    sp = pp.src / "paper.md"
    if sp.exists() and not sp.read_text(errors="ignore").startswith("SEALED:"):
        return pp.src
    return pp.sealed / "src_full"


def seal_supplied(pp: Paper):
    src = pp.src / "supplied"
    if not _supplied_files(src):
        return
    dst = pp.sealed / "src_supplied"
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    src.mkdir()
    (src / SUPPLIED_STUB).write_text("SEALED: the supplied files are kept outside the coder workspace; each tier gets "
                                     "its released copy in work/paper/supplied/.\n")
    man = dst / "MANIFEST.json"
    if man.exists():  # file count for the website without exposing names
        try:
            n = len(_supplied_files(dst))
            (src / "MANIFEST.json").write_text(json.dumps({"sealed": True, "n_files": n}))
        except Exception:  # noqa: BLE001
            pass


def seal_src(pp: Paper):
    """The coder sandbox restricts writes, not reads: move the full text and all page images out of papers/<key>/src
    into the sealed tree once prep has its own copy, and leave a stub so the paper stays listed.  The supplied files
    (incl. withheld author code and reference results) move to SEALED/<key>/src_supplied/ the same way."""
    seal_supplied(pp)
    if full_text_dir(pp) != pp.src:
        return
    dst = pp.sealed / "src_full"
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pp.src / "paper.md", dst / "paper.md")
    if (pp.src / "images").is_dir():
        if (dst / "images").exists():
            shutil.rmtree(dst / "images")
        shutil.move(str(pp.src / "images"), str(dst / "images"))
    (pp.src / "paper.md").write_text(STUB)


def build_work(pp: Paper):
    """Coder workspace: blind paper copy, only the images the blind copy links, and the brief."""
    pp.work.mkdir(parents=True, exist_ok=True)
    (pp.work / "paper").mkdir(exist_ok=True)
    blind = (pp.prep / "paper_blind.md").read_text(errors="ignore")
    (pp.work / "paper" / "paper.md").write_text(blind)
    linked = set(re.findall(r"images/([^)\s\"']+)", blind))
    if linked and (pp.prep / "images").is_dir():
        (pp.work / "paper" / "images").mkdir(exist_ok=True)
        for name in linked:
            s = pp.prep / "images" / name
            if s.is_file():
                shutil.copy2(s, pp.work / "paper" / "images" / name)
    shutil.copy2(pp.prep / "brief.md", pp.work / "brief.md")
    link_stdcases(pp, pp.work)
    # other blind copies prep made (e.g. supplement_blind.md from a supplied appendix): the brief refers to them
    extra = []
    for f in sorted(pp.prep.glob("*_blind.md")):
        if f.name != "paper_blind.md":
            shutil.copy2(f, pp.work / "paper" / f.name)
            shutil.copy2(f, pp.work / f.name)
            extra.append(f.read_text(errors="ignore"))  # leak check covers them too
    # value leak check of the blind copy (numbers formatted as printed); in blind data tables only matches that are
    # unlikely by chance count (_Chance), the paper text itself is always checked
    t = jload(pp.prep / "targets.json", {})
    leaks = []
    chances = [(x, _Chance(x)) for x in extra]
    for tg in t.get("targets", []):
        v = tg.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            s = ("%g" % v)
            if len(re.sub(r"[^0-9]", "", s).strip("0")) >= 3 and (_value_in(s, blind) or any(_value_in(s, x, c) for x, c in chances)):
                leaks.append({"id": tg.get("id"), "value": s})
    blind += "".join("\n" + x for x in extra)
    reviewed = leak_reviewed(pp.key)  # audited coincidences (leak_reviewed.json): flagged, but still counted
    for x in leaks:
        if str(x.get("id")) in reviewed:
            x["reviewed"] = reviewed[str(x["id"])]
    pp.update(blind_leaks=leaks)
    if any(not x.get("reviewed") for x in leaks):  # a target printed in the blind copy is not a blind target: shown, never counted
        ids = {str(x["id"]) for x in leaks if not x.get("reviewed")}
        for tg in t.get("targets", []):
            if str(tg.get("id")) in ids and not tg.get("audit_excluded"):
                tg["audit_excluded"] = "value visible in the blind copy of the paper"
        jdump(pp.prep / "targets.json", t)
        pp.update(n_targets=sum(1 for x in t.get("targets", []) if not x.get("audit_excluded")))
        pp.event(f"盲复现副本中仍可见 {len(ids)} 个目标值，这些目标不计分")
    # user-supplied files: everything except what prep marked as results, or what holds several target values
    sup = pp.prep / "supplied"
    if sup.is_dir():
        hidden = set((jload(pp.prep / "supplied_hidden.json", {}) or {}).get("hide") or [])
        # MANIFEST "withhold": [{"path"|"prefix": ..., "from_tier": "B"|"C"}] -- curator policy (reference results
        # from tier B, author code from tier C), on top of prep's own list and the target-value check
        policy = (jload(sup / "MANIFEST.json", {}) or {}).get("withhold") or []
        withheld = []
        dst = pp.work / "paper" / "supplied"
        for f in _supplied_files(sup):
            rel = f.relative_to(sup).as_posix()
            hits = _supplied_leaks(f, t.get("targets", []))
            pol = next((w for w in policy if rel == w.get("path") or (w.get("prefix") and rel.startswith(w["prefix"]))), None)
            if rel in hidden or hits or pol:
                why = "prep" if rel in hidden else ("targets " + ",".join(sorted(set(hits))) if hits else "manifest " + (pol.get("why") or ""))
                withheld.append({"path": rel, "why": why, "from_tier": (pol or {}).get("from_tier", "B")})
                continue
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / rel)
        if (sup / "MANIFEST.json").exists():
            dst.mkdir(parents=True, exist_ok=True)
            # blind copy of the manifest: no entries for withheld files, no download links or hashes to look them up
            man = jload(sup / "MANIFEST.json", {}) or {}
            wp = [w["path"] for w in withheld]
            files = []
            for e in man.get("files") or []:
                if not isinstance(e, dict):
                    continue
                pth = str(e.get("path") or "")
                if pth and pth in wp:
                    continue
                files.append({k: v for k, v in e.items() if k not in ("source", "sha256", "url", "link", "commit", "license_file")})
            blind = {k: v for k, v in man.items() if k not in ("files", "withhold", "source", "sources", "note", "notes")}  # provenance stays sealed
            blind["files"] = files
            if withheld:
                blind["withheld_note"] = f"{len(withheld)} supplied file(s) are withheld in this tier"
            jdump(dst / "MANIFEST.json", blind)
        pp.update(supplied_withheld=withheld, supplied_n=len(_supplied_files(sup)))
        if withheld:
            pp.event(f"补充材料：{len(withheld)} 个含论文结果的文件在盲复现层暂不提供")


def write_feedback(pp: Paper, tier: str, rnd: int, sc: dict, rerun: dict):
    lines = [f"# Feedback after tier {tier} round {rnd}", ""]
    if rerun and not rerun.get("ok"):
        lines += ["`python code/run.py` failed when re-run by the checker:", "```", rerun.get("tail", "")[-3000:], "```", ""]
    if sc.get("error"):
        lines += [f"Checker: {sc['error']}", ""]
    if sc.get("missing"):
        lines += ["Ids missing from results.json: " + ", ".join(sc["missing"]), ""]
    if tier == "A":
        lines += [f"Hidden check verdict: {'reproduced' if sc['verdict']=='reproduced' else 'not yet reproduced'}.",
                  "You will not see the target values in this tier. Re-check the method against the paper (equations, units, base values, conventions, stopping rule) rather than guessing numbers."]
    else:
        lines += ["| id | quantity | paper | yours | rel. error | status |", "|---|---|---|---|---|---|"]
        for r in sc.get("rows", []):
            re_ = r.get("rel_err")
            lines.append(f"| {r['id']} | {r.get('quantity','')} | {r.get('ref','')} | {r.get('got','')} | "
                         f"{'' if re_ is None else f'{re_:.3%}'} | {r['status']} |")
        lines += ["", "Find the modelling cause of each deviation (units, per-unit bases, conventions, missing terms, stopping rule). Do not hard-code values."]
    if sc.get("hardcode_hits"):
        lines += ["", "WARNING: target values appear as literals in your code: " +
                  ", ".join(f"{h['file']}:{h['line']}" for h in sc["hardcode_hits"][:10]) + ". Compute them instead."]
    (pp.work / "FEEDBACK.md").write_text("\n".join(lines) + "\n")


def rerun(pp: Paper):
    runpy = pp.work / "code" / "run.py"
    if not runpy.exists():
        return {"ok": False, "tail": "code/run.py not found"}
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2", MPLBACKEND="Agg")
    t0 = time.time()
    try:
        p = subprocess.run([PYTHON, "code/run.py"], cwd=pp.work, capture_output=True, text=True,
                           timeout=RERUN_TIMEOUT_S, env=env)
        tail = (p.stdout[-1500:] + "\n" + p.stderr[-3000:])
        return {"ok": p.returncode == 0, "rc": p.returncode, "tail": tail, "wall_s": round(time.time() - t0, 1)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "tail": f"timeout after {RERUN_TIMEOUT_S}s", "wall_s": RERUN_TIMEOUT_S}


def snapshot(pp: Paper, tag: str):
    d = pp.rounds / tag
    d.mkdir(parents=True, exist_ok=True)
    for name in ("results.json", "REPORT.md", "ASSUMPTIONS.md", "FEEDBACK.md"):
        if (pp.work / name).exists():
            shutil.copy2(pp.work / name, d / name)
    if (pp.work / "figures").is_dir():
        shutil.copytree(pp.work / "figures", d / "figures", dirs_exist_ok=True)
    if (pp.work / "code").is_dir():
        shutil.copytree(pp.work / "code", d / "code", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.npz", "*.pkl", "*.h5"))


TIER_RULES = {
    "A": "This is the BLIND tier: the paper's computed results were removed from your copy ([RESULT HIDDEN]). Implement the method from the paper's equations and inputs. Do not try to recall published numbers.",
    "B": "The blind attempt did not reproduce the paper. You may now see the paper's target values (`targets_visible.json`) and your per-target errors (`FEEDBACK.md`). Use them only to find modelling errors (units, bases, conventions, missing terms, stopping rule). Hard-coding or curve-fitting to the targets is forbidden and is checked.",
    "C": "Tiers A and B did not reproduce the paper. You may now SUPPLEMENT missing conditions: add parameters the paper omits, complete formulas by physically justified equivalent forms, choose the most plausible reading of ambiguous statements, and calibrate at most two genuinely unknown parameters against the targets. Record every supplement in ASSUMPTIONS.md with its justification and mark calibrated ones CALIBRATED, and list every target id you fitted against in results.json `calibrated_targets` (those targets are excluded from scoring; at least 3 independent targets must remain).",
}


def run_tier_round(pp: Paper, tier: str, rnd: int, max_rounds: int):
    tag = f"{tier}{rnd}"
    extra = ""
    if tier in ("B", "C"):
        t = jload(pp.prep / "targets.json", {})
        vis = {"targets": [x for x in t.get("targets", []) if not x.get("audit_excluded")], "claims": t.get("claims", [])}
        jdump(pp.work / "targets_visible.json", vis)
        extra = "- `targets_visible.json`: the paper's target values and claims.\n"
    withheld = pp.status().get("supplied_withheld") or []
    released = [w for w in withheld if tier == "C" or (tier == "B" and w.get("from_tier", "B") == "B")]
    still = len(withheld) - len(released)
    if released:  # results-bearing supplied files from tier B on; curator-marked author code from tier C
        for w in released:
            f = pp.prep / "supplied" / w["path"]
            if f.is_file():
                (pp.work / "paper" / "supplied" / w["path"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, pp.work / "paper" / "supplied" / w["path"])
    if (pp.work / "FEEDBACK.md").exists():
        extra += "- `FEEDBACK.md`: the checker's feedback on your previous round. Your previous code is in `code/`; improve it.\n"
    view = "results hidden" if tier == "A" else "results hidden; target values given separately"
    prompt = fill((PROMPTS / "code.md").read_text(), TIER=tier, TIER_NAME=TIERS[tier]["name"], ROUND=rnd,
                  MAX_ROUNDS=max_rounds, TIER_RULES=TIER_RULES[tier], USER_REQUEST=pp.user_request(),
                  PAPER_VIEW=view, EXTRA_INPUTS=supplied_note(pp, withheld=still > 0) + extra
                  + (STDCASES_CODE if link_stdcases(pp, pp.work) else ""),
                  PYTHON=PYTHON, MINUTES=ROUND_TIMEOUT_S // 60 - 5)
    pp.update(stage=f"tier {tier}", state="running", round=tag)
    pp.event(f"复现 {tag} 开始（{TIERS[tier]['name']}）")
    r = codex_run(pp.work, prompt, pp.rounds / tag, EFFORT_CODE, ROUND_TIMEOUT_S)
    if _stop.is_set():
        raise SystemExit("stopped")
    rr = rerun(pp)
    sc = scorer.score(pp.prep / "targets.json", pp.work / "results.json", pp.work)
    sc["tier"], sc["round"], sc["codex"], sc["rerun"] = tier, rnd, r, {k: rr.get(k) for k in ("ok", "rc", "wall_s")}
    sc["sealed_access"] = sealed_access(pp.rounds / tag, pp.sealed.parent, pp.dir)
    snapshot(pp, tag)
    jdump(pp.rounds / tag / "score.json", sc)
    write_feedback(pp, tier, rnd, sc, rr)
    hist = pp.status().get("history", [])
    hist.append({"tag": tag, "tier": tier, "verdict": sc["verdict"], "score": sc["score"], "n_ok": sc["n_ok"],
                 "n": sc["n_targets"], "wall_s": r["wall_s"], "tokens": r["tokens"], "timed_out": r["timed_out"],
                 "rerun_ok": rr.get("ok"), "hardcode": len(sc.get("hardcode_hits", [])), "sealed_access": sc["sealed_access"]})
    pp.update(history=hist)
    pp.event(f"{tag} 结束：{sc['n_ok']}/{sc['n_targets']} 个目标在容差内 → {sc['verdict']}")
    return sc


def tier_cfg(pp: Paper, tier: str):
    """Round limits: defaults from TIERS, overridden per paper by meta.json "rounds" (set from the web composer)."""
    cfg = dict(TIERS[tier])
    r = pp.meta.get("rounds") or {}
    try:
        if tier in r:
            cfg["max"] = max(0, min(5, int(r[tier])))
        if tier == "C" and "Cb" in r:
            cfg["bonus"] = max(0, min(2, int(r["Cb"])))
    except (TypeError, ValueError):
        pass
    return cfg


def stage_reproduce(pp: Paper):
    st = pp.status()
    if st.get("repro_done"):
        return st.get("best")
    best = st.get("best")
    for tier in ("A", "B", "C"):
        cfg = tier_cfg(pp, tier)
        max_r = cfg["max"]
        if max_r <= 0:
            continue
        rnd = 1
        prev = best["score"] if best else None
        while rnd <= max_r:
            if _stop.is_set():
                return best
            if any(h["tag"] == f"{tier}{rnd}" for h in pp.status().get("history", [])):
                sc = jload(pp.rounds / f"{tier}{rnd}" / "score.json", {})
            else:
                sc = run_tier_round(pp, tier, rnd, max_r + cfg.get("bonus", 0))
            if best is None or sc["score"] > best["score"] or (sc["score"] == best["score"] and sc["verdict"] == "reproduced"):
                best = {"tag": f"{tier}{rnd}", "tier": tier, "score": sc["score"], "verdict": sc["verdict"],
                        "n_ok": sc["n_ok"], "n": sc["n_targets"]}
                pp.update(best=best)
            if sc["verdict"] == "reproduced":
                pp.update(repro_done=True, best=best)
                return best
            # promising-prospect bonus round (tier C only): clear progress or close to the line
            if rnd == max_r and cfg.get("bonus") and max_r == cfg["max"]:
                improved = prev is not None and sc["score"] - prev >= 0.15
                if sc["score"] >= 0.45 or improved:
                    max_r += cfg["bonus"]
                    pp.event(f"{tier}{rnd} 前景较好（{sc['score']:.0%}），追加 {cfg['bonus']} 轮")
            prev = sc["score"]
            rnd += 1
    pp.update(repro_done=True, best=best)
    return best


def stage_ies134(pp: Paper, kit: Path):
    st = pp.status()
    if st.get("ies_done"):
        return
    best = st.get("best") or {}
    if best.get("verdict") not in ("reproduced", "partial"):
        pp.update(ies_done=True, ies_state="skipped (not reproduced)")
        return
    pp.update(stage="IES134", state="running")
    pp.event("IES134 对比开始")
    pp.ies.mkdir(parents=True, exist_ok=True)
    # method: the best round's snapshot (code + results + reports); paper: blind copy is enough
    src = pp.rounds / best["tag"]
    if (pp.ies / "method").exists():
        shutil.rmtree(pp.ies / "method")
    shutil.copytree(src, pp.ies / "method", ignore=shutil.ignore_patterns("prompt.md", "codex.jsonl", "codex.stderr", "last_message.txt", "score.json", "FEEDBACK.md"))
    (pp.ies / "paper").mkdir(exist_ok=True)
    shutil.copy2(pp.work / "paper" / "paper.md", pp.ies / "paper" / "paper.md")
    if (pp.work / "paper" / "supplied").is_dir():
        shutil.copytree(pp.work / "paper" / "supplied", pp.ies / "paper" / "supplied", dirs_exist_ok=True)
    if not (pp.ies / "kit").exists():
        shutil.copytree(kit, pp.ies / "kit")
    if IES_GATE:
        return _stage_ies134_gated(pp, kit)
    tries = 0
    while tries < 2 and not _stop.is_set():
        tries += 1
        prompt = fill((PROMPTS / "ies134.md").read_text(), PYTHON=PYTHON, USER_REQUEST=pp.user_request(),
                      MINUTES=ROUND_TIMEOUT_S // 60 - 5)
        if tries > 1:
            prompt += "\nNOTE: a previous attempt in this folder did not produce a valid ies134_results.json. Finish the deliverables.\n"
        r = codex_run(pp.ies, prompt, pp.rounds / f"ies134_{tries}", EFFORT_CODE, ROUND_TIMEOUT_S)
        if _stop.is_set():
            return
        res = jload(pp.ies / "ies134_results.json")
        if res:
            pp.update(ies_done=True, ies_state="done", ies_verdict=res.get("verdict"), ies_applicable=res.get("applicable"), ies_run=r)
            pp.event(f"IES134 对比完成：适用性 {res.get('applicable')}，结论 {res.get('verdict')}")
            return
    if _stop.is_set():
        return
    pp.update(ies_done=True, ies_state="failed")
    pp.event("IES134 对比未产出结果")


def ies134_prompt(pp: Paper, note: str = "") -> str:
    p = fill((PROMPTS / "ies134.md").read_text(), PYTHON=PYTHON, USER_REQUEST=pp.user_request(),
             MINUTES=ROUND_TIMEOUT_S // 60 - 5)
    if IES_GATE:
        p += (PROMPTS / "ies134_gate.md").read_text()
    return p + note


def _stage_ies134_gated(pp: Paper, kit: Path):
    """IES134 stage with the acceptance gate (ies134_gate.py): the stage's success (status ies_ok) is the
    independent check of solution_base.json against the IES134 equations, never the agent's own report.  The case
    and reference are read from ``kit`` (the batch root's kit), not from the agent's writable copy pp.ies/kit."""
    import ies134_gate as G
    runs = []
    # a re-run of the stage must not be judged on an earlier run's solution: keep old gate files aside (renamed)
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    for f in (G.SOLUTION_FILE, G.RECORD_FILE, G.FEEDBACK_FILE):
        if (pp.ies / f).is_file():
            (pp.ies / f).rename(pp.ies / f"{f}.prev_{stamp}")

    def run_session(attempt, note):
        if attempt > 1:
            pp.event(f"IES134 第 {attempt - 1} 次核验反馈重试（上次核验：{runs[-1].get('gate_verdict')}）")
        r = codex_run(pp.ies, ies134_prompt(pp, note), pp.rounds / f"ies134_{attempt}", EFFORT_CODE, ROUND_TIMEOUT_S)
        runs.append(r)
        return r

    def on_gate(g):          # tag the session record with the verdict of its attempt
        if runs:
            runs[-1]["gate_verdict"] = g.get("verdict")

    rec = G.run_gated(pp.ies, kit, run_session, max_retries=IES_GATE_RETRIES, stopped=_stop.is_set, on_gate=on_gate)
    if rec.get("stopped") or _stop.is_set():
        return
    g = rec.get("final") or {"verdict": "no_session", "accepted": False}
    res = jload(pp.ies / "ies134_results.json")
    common = dict(ies_done=True, ies_gate=g.get("verdict"), ies_ok=bool(g.get("accepted")),
                  ies_gate_attempts=rec.get("n_attempts", 0), ies_run=runs[-1] if runs else None,
                  ies_runs=runs)
    if isinstance(res, dict) and res:
        pp.update(ies_state="done", ies_verdict=res.get("verdict"), ies_applicable=res.get("applicable"), **common)
        pp.event(f"IES134 对比完成：适用性 {res.get('applicable')}，结论 {res.get('verdict')}；"
                 f"独立核验 {G.VERDICT_ZH.get(g.get('verdict'), g.get('verdict'))}"
                 f"（{'通过，迁移成立' if g.get('accepted') else '未通过，迁移不计成功'}，共 {rec.get('n_attempts', 0)} 次会话）")
    else:
        pp.update(ies_state="failed", **common)
        pp.event("IES134 对比未产出结果")


def build_summary(pp: Paper):
    st = pp.status()
    t = jload(pp.prep / "targets.json", {}) or {}
    best = st.get("best") or {}
    sc = jload(pp.rounds / best["tag"] / "score.json", {}) if best.get("tag") else {}
    figs = []
    if best.get("tag") and (pp.rounds / best["tag"] / "figures").is_dir():
        figs = sorted(p.relative_to(pp.dir).as_posix() for p in (pp.rounds / best["tag"] / "figures").glob("*.png"))
    ies = jload(pp.ies / "ies134_results.json")
    ies_figs = sorted(p.relative_to(pp.dir).as_posix() for p in (pp.ies / "figures").glob("*.png")) if (pp.ies / "figures").is_dir() else []

    def rd(p):
        try:
            return Path(p).read_text(errors="ignore")[:20000]
        except Exception:
            return None
    tier_label = {"A": "未看结果的盲复现", "B": "参考论文目标值后复现", "C": "补充条件后复现"}
    summ = {
        "key": pp.key, "meta": pp.meta, "status": {k: st.get(k) for k in ("stage", "state", "updated", "feasibility", "n_targets", "category", "blind_leaks", "ies_state", "ies_verdict", "ies_applicable", "ies_gate", "ies_ok", "ies_gate_attempts")},
        "paper": {k: t.get(k) for k in ("summary_zh", "method_zh", "category", "carriers", "case_zh", "feasibility", "ies134")},
        "best": best, "best_label": tier_label.get(best.get("tier"), ""),
        "targets": sc.get("rows", []), "claims": sc.get("claims", []),
        "hardcode_hits": sc.get("hardcode_hits", []), "history": st.get("history", []), "events": st.get("events", [])[-60:],
        "figures": figs, "ies134": ies, "ies134_figures": ies_figs, "ies134_gate": jload(pp.ies / "gate.json"),
        "reports": {"REPORT.md": rd(pp.rounds / best["tag"] / "REPORT.md") if best.get("tag") else None,
                    "ASSUMPTIONS.md": rd(pp.rounds / best["tag"] / "ASSUMPTIONS.md") if best.get("tag") else None,
                    "REPORT_IES134.md": rd(pp.ies / "REPORT_IES134.md"), "ADAPTATION.md": rd(pp.ies / "ADAPTATION.md"),
                    "brief.md": rd(pp.work / "brief.md")},
        "notes": [{"name": p.name, "text": rd(p)} for p in sorted((pp.dir / "notes").glob("*.md"))] if (pp.dir / "notes").is_dir() else [],
        "notes_figures": sorted(p.relative_to(pp.dir).as_posix() for p in (pp.dir / "notes").glob("*.png")) if (pp.dir / "notes").is_dir() else [],
        "built": now(),
    }
    jdump(pp.dir / "summary.json", summ)
    return summ


def process_code(pp: Paper, kit: Path):
    try:
        best = stage_reproduce(pp)
        if _stop.is_set():
            return
        stage_ies134(pp, kit)
        if _stop.is_set():
            return
        st = pp.status()
        final = (st.get("best") or {}).get("verdict", "failed")
        pp.update(stage="done", state=final)
        pp.event(f"完成：{final}")
    except SystemExit:
        return
    except Exception as e:  # noqa: BLE001
        pp.update(state="error", error=f"{e}\n{traceback.format_exc()[-2000:]}")
        pp.event(f"内部错误：{e}")
    finally:
        try:
            build_summary(pp)
        except Exception:
            pass


# ---- scheduling --------------------------------------------------------------------------------
def priority_prep(pp: Paper):
    return -(pp.meta.get("priority", 0) or 0) - math.log10((pp.meta.get("cites") or 0) + 1)


def priority_code(pp: Paper):
    st = pp.status()
    f = st.get("feasibility") or 0
    try:
        f = float(f)
    except Exception:
        f = 0
    return -(pp.meta.get("priority", 0) or 0) * 10 - f * 2 - math.log10((pp.meta.get("cites") or 0) + 1)


def run_batch(root: Path, sealed: Path, kit: Path, keys, prep_workers: int, code_workers: int, min_feas: float, watch: bool):
    """keys empty -> every staged paper with src/READY, rescanned continuously (new papers join the queue)."""
    fixed = list(keys)
    cache = {}

    def papers_now():
        ks = fixed or sorted(p.name for p in (root / "papers").iterdir() if (p / "src" / "READY").exists())
        out = []
        for k in ks:
            if k not in cache:
                cache[k] = Paper(root, sealed, k)
            else:
                cache[k].meta = jload(cache[k].src / "meta.json", {}) or {}
            if (cache[k].src / "paper.md").exists():
                out.append(cache[k])
        return out

    log(f"batch: prep workers {prep_workers}, code workers {code_workers}, python {PYTHON}, watch={watch}")
    taken_prep, taken_code = set(), set()
    for p in papers_now():
        if p.status().get("stage") == "done":
            taken_code.add(p.key)
        if p.status().get("prep_done"):
            taken_prep.add(p.key)
    running_prep, running_code = set(), set()
    q_lock = threading.Lock()

    def next_prep():
        with q_lock:
            # a paper put back by requeue.py (stage "queued", prep not done) is taken again without a restart
            cands = [p for p in papers_now() if not p.status().get("prep_done") and p.key not in running_prep
                     and (p.key not in taken_prep or p.status().get("stage") == "queued")]
            if not cands:
                return None
            cands.sort(key=priority_prep)
            pp = cands[0]
            taken_prep.add(pp.key)
            running_prep.add(pp.key)
            return pp

    def prep_pending():
        with q_lock:
            if running_prep:
                return True
            return any(not p.status().get("prep_done") and p.key not in running_prep
                       and (p.key not in taken_prep or p.status().get("stage") == "queued") for p in papers_now())

    def prep_worker():
        while not _stop.is_set():
            pp = next_prep()
            if pp is None:
                if not watch:
                    return
                time.sleep(30)
                continue
            try:
                stage_prep(pp)
            except SystemExit:
                return
            except Exception as e:  # noqa: BLE001
                pp.update(state="prep_error", error=str(e))
            finally:
                with q_lock:
                    running_prep.discard(pp.key)

    def next_code():
        with q_lock:
            ready = []
            for p in papers_now():
                st = p.status()
                if p.key in taken_code and not (st.get("stage") == "prep" and st.get("state") == "prepared" and p.key not in running_code):
                    continue
                if not st.get("prep_done"):
                    continue
                f = st.get("feasibility") or 0
                try:
                    f = float(f)
                except Exception:
                    f = 0
                ntg = st.get("n_targets") or 0
                if ntg == 0 or (ntg < 3 and not p.meta.get("force")):  # an upload with nothing to score is deferred too
                    taken_code.add(p.key)
                    p.update(stage="done", state="skipped", skip_reason=f"只有 {ntg} 个可核对的数值目标（论文缺数据或无数值结果），待补充后处理")
                    p.event(f"暂缓：只有 {ntg} 个可核对的数值目标，待补充数据后处理")
                    build_summary(p)
                    continue
                if f < min_feas and not p.meta.get("force"):
                    taken_code.add(p.key)
                    p.update(stage="done", state="skipped", skip_reason=f"可行性 {f}：数据或实现条件不足，待补充后处理")
                    p.event(f"暂缓：可行性 {f}（数据或实现条件不足），待补充后处理")
                    build_summary(p)
                    continue
                ready.append(p)
            if not ready:
                return None
            ready.sort(key=priority_code)
            pp = ready[0]
            taken_code.add(pp.key)
            running_code.add(pp.key)
            return pp

    def code_worker():
        while not _stop.is_set():
            pp = next_code()
            if pp is None:
                if not watch and not prep_pending():
                    return
                time.sleep(20)
                continue
            try:
                process_code(pp, kit)
            finally:
                with q_lock:
                    running_code.discard(pp.key)

    threads = [threading.Thread(target=prep_worker, daemon=True) for _ in range(prep_workers)]
    threads += [threading.Thread(target=code_worker, daemon=True) for _ in range(code_workers)]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive():
            t.join(timeout=5)
    log("batch finished")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(HOME / "ai4r-batch"))
    ap.add_argument("--sealed", default=str(HOME / "ai4r-batch-sealed"))
    ap.add_argument("--kit", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--keys", default="")
    r.add_argument("--prep-workers", type=int, default=2)
    r.add_argument("--code-workers", type=int, default=5)
    r.add_argument("--min-feasibility", type=float, default=2)
    r.add_argument("--watch", action="store_true")
    o = sub.add_parser("run-one")
    o.add_argument("--key", required=True)
    sub.add_parser("status")
    s = sub.add_parser("summarize")
    s.add_argument("--keys", default="")
    a = ap.parse_args()
    root, sealed = Path(a.root).expanduser(), Path(a.sealed).expanduser()
    kit = Path(a.kit).expanduser() if a.kit else root / "kit" / "ies134"
    sealed.mkdir(parents=True, exist_ok=True)
    allkeys = sorted(p.name for p in (root / "papers").iterdir() if (p / "src" / "paper.md").exists())

    def on_term(*_):
        _stop.set()
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    if a.cmd == "status":
        for k in allkeys:
            st = Paper(root, sealed, k).status()
            b = st.get("best") or {}
            print(f"{k:24s} {str(st.get('stage')):10s} {str(st.get('state')):14s} feas={st.get('feasibility')} best={b.get('tag')} {b.get('verdict')} {b.get('score')} ies={st.get('ies_verdict')}")
        return
    if a.cmd == "summarize":
        for k in (a.keys.split(",") if a.keys else allkeys):
            build_summary(Paper(root, sealed, k))
        return
    lockf = open(root / (".lock_" + (a.key if a.cmd == "run-one" else "batch")), "w")
    try:
        compat.lock(lockf, blocking=False)
    except OSError:
        print("another orchestrator holds the lock", file=sys.stderr)
        sys.exit(3)
    if a.cmd == "run":
        keys = [k for k in a.keys.split(",") if k]
        run_batch(root, sealed, kit, keys, a.prep_workers, a.code_workers, a.min_feasibility, a.watch)
    elif a.cmd == "run-one":
        pp = Paper(root, sealed, a.key)
        if stage_prep(pp):
            ntg = pp.status().get("n_targets") or 0
            if ntg == 0:  # nothing to score: defer like the batch does (an upload otherwise "fails" 0/0)
                pp.update(stage="done", state="skipped", skip_reason="只有 0 个可核对的数值目标（论文缺数据或无数值结果），待补充后处理")
                pp.event("暂缓：只有 0 个可核对的数值目标，待补充数据后处理")
                build_summary(pp)
            else:
                process_code(pp, kit)
        else:
            pp.update(stage="done", state="prep_failed")
            build_summary(pp)


if __name__ == "__main__":
    main()
