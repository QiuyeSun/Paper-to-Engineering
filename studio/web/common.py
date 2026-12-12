"""Shared helpers for the AI4R Studio web layer (stdlib only)."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import shlex
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent  # worktree root (contains studio/)
if str(REPO) not in __import__('sys').path:
    __import__('sys').path.insert(1, str(REPO))  # for `from studio import compat`

DEFAULT_CONFIG = {
    "compute": {
        "mode": "dry",                     # ssh | local | dry | demo
        "host": "compute-host",
        "root": "~/ai4r-batch",
        "python": "~/miniforge3/envs/ai4r-batch/bin/python",
        "orchestrator": "{root}/studio/batch/orchestrator.py",
        "launch": "run-one",               # run-one: start a dedicated orchestrator; watch: let a running `run --watch` batch pick it up
        "poll_s": 15,
        "max_hours": 12,
    },
    "mineru": {
        "mode": "dry",                     # ssh | local | api | skip_if_md | dry
        "api_model": "vlm",                # MinerU cloud API model (vlm | pipeline); jobs with a user key always use the API
        "host": "gpu-host",
        "script": "bash ~/ai4r-mineru/scripts/run_mineru.sh {pdf} {outdir} standard",
        "remote_dir": "~/ai4r-mineru/uploads",
        "command": "",                     # local mode: shell command with {pdf} {outdir}
        "timeout_s": 1800,
    },
    "models": {
        "coder": "gpt-6.1-sol",
        "effort_code": "medium",
        "default": "gpt-6.1-sol",
        "available": [
            {"id": "gpt-6.1-sol", "label": "Codex · GPT-6.1 Sol", "provider": "codex", "configured": True},
            {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "provider": "anthropic", "configured": False},
            {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "provider": "anthropic", "configured": False},
            {"id": "deepseek-v4.1", "label": "DeepSeek V4.1", "provider": "deepseek", "configured": False},
            {"id": "qwen-3.8", "label": "Qwen 3.8", "provider": "qwen", "configured": False},
            {"id": "kimi-k3", "label": "Kimi K3", "provider": "moonshot", "configured": False},
        ],
    },
    "upload": {"max_mb": 300},
}


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


# ---- public wording: no author-region / own-team labels in anything public (rule 2026-11-21) -----------------------
# Older run records (e.g. summary.json synced from the compute server) may still name a class baseline
# "（Huang 等，团队论文）"; the registry itself now says "（Huang 等）".  Everything the site shows passes through
# public_wording(); export_snapshot.py and build_mcp_bundle.py scan their output for REGION_WORDS and fail on a hit.
REGION_WORDS = r"大陆以外|境外|境内外|海外作者|国外作者|国内作者|外国作者|作者地区|团队论文"
_REGION_SUBS = (
    (r"\s*[，,、;；]\s*团队论文\s*(?=[）)])", ""),             # （Huang 等，团队论文） -> （Huang 等）
    (r"团队论文", "同类论文"),
    (r"境内外用户", "用户"),
    (r"(?:大陆以外|境外|海外|国外|国内|外国)作者", "作者"),
    (r"(?:大陆以外|境内外|境外)", ""),
    (r"作者地区", "作者"),
)


def public_text(s: str) -> str:
    import re as _re
    if not isinstance(s, str) or not _re.search(REGION_WORDS, s):
        return s
    for pat, rep in _REGION_SUBS:
        s = _re.sub(pat, rep, s)
    return s


JOB_DIR = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[\w.-]+/ai4r-solve/jobs/\w+(/(?=[\w.*]))?")
HOME_DIR = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[\w.-]+")


# how the command-line agent wraps a long output: a note with the path of its own copy, then the first lines
CLI_WRAP = re.compile(r"<persisted-output>\s*(?:Output too large[^\n]*\n+)?(?:Preview \(first [^)\n]*\):\n)?|(?:\n\.\.\.)?\n?</persisted-output>")

CLI_COPY = re.compile(r"(?:/home/[\w.-]+|/Users/[\w.-]+|~)/\.claude/projects/[\w./-]*?(?=tool-results/)")


def public_paths(obj):
    """obj for a public replay: the job folder is the current folder and a home folder is ~ (no account names)."""
    if isinstance(obj, str):
        if "persisted-output>" in obj:
            obj = CLI_WRAP.sub("", obj)
        if "/.claude/" in obj:
            obj = CLI_COPY.sub("", obj)
        return HOME_DIR.sub("~", JOB_DIR.sub(lambda m: "" if m[1] else ".", obj)) if "/home/" in obj or "/Users/" in obj else obj
    if isinstance(obj, dict):
        return {k: public_paths(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [public_paths(v) for v in obj]
    return obj


def public_wording(obj):
    """obj with every string passed through public_text (a new object only where something changed)."""
    if isinstance(obj, str):
        return public_text(obj)
    if isinstance(obj, dict):
        return {k: public_wording(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [public_wording(v) for v in obj]
    return obj


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=None):
    """Defaults <- config file. Without a config file the runner is in safe `dry` mode."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cands = [Path(path)] if path else [HERE / "config.json"]
    for c in cands:
        if c and c.exists():
            data = jload(c, {}) or {}
            data = {k: v for k, v in data.items() if not k.startswith("_")}
            cfg = _merge(cfg, data)
            cfg["_path"] = str(c)
            break
    return apply_model_catalog(cfg)


MODEL_CATALOG = HERE / "models_catalog.json"


def apply_model_catalog(cfg):
    """models.available <- models_catalog.json (vendor list + every model) when config sets models.catalog=true.
    Entries of the config's own list whose id the catalog lacks are kept (after the catalog), and a config entry
    with the same id may override single fields (e.g. a different base_url on a local deployment)."""
    m = cfg.setdefault("models", {})
    if m.get("catalog") is not True:
        return cfg
    cat = jload(MODEL_CATALOG, {}) or {}
    if not cat.get("models"):
        return cfg
    own = {x.get("id"): x for x in (m.get("available") or []) if isinstance(x, dict)}
    vend = {v["id"]: v for v in cat.get("vendors") or []}
    out = []
    for x in cat["models"]:
        y = dict(x)
        v = vend.get(y.get("vendor")) or {}
        y.setdefault("group", v.get("group"))
        y.update({k: val for k, val in (own.pop(y["id"], None) or {}).items() if k in ("base_url", "api_model", "configured")})
        out.append(y)
    out += list(own.values())
    m["available"] = out
    m["vendors"] = cat.get("vendors") or []
    return cfg


def rq(p: str) -> str:
    """Quote a remote path for a POSIX shell, keeping a leading ~/ expandable."""
    p = str(p)
    if p == "~":
        return "~"
    if p.startswith("~/"):
        return "~/" + shlex.quote(p[2:])
    return shlex.quote(p)


# Files that may leave the compute server.  Relative to one paper directory.
# Never: src/ text (only the bibliographic src/meta.json), work/ (blind copy), ies134/paper, ies134/kit,
# rounds/*/codex.* or prompt.md.  Rules are first-match: every include is a precise path, then "*" excludes the rest.
PAPER_INCLUDES = [
    "/status.json", "/summary.json",
    "/src/", "/src/meta.json",
    "/notes/", "/notes/*.md", "/notes/*.png",
    "/rounds/", "/rounds/*/", "/rounds/*/figures/***", "/rounds/*/score.json",
    "/rounds/*/REPORT.md", "/rounds/*/ASSUMPTIONS.md",
    "/ies134/", "/ies134/figures/***", "/ies134/*.md", "/ies134/ies134_results.json",
]


# rsync safety flags shared by sync.py and the job runner: never copy symlinks (a link could point at src/),
# and cap single files (figures) at 25 MB.
RSYNC_SAFE = ["--no-links", "--max-size=25m"]


def rsync_filter_args(prefix=""):
    """rsync --include/--exclude arguments. prefix='' for one paper dir, 'papers/*' for the batch root."""
    args = []
    if prefix:
        args += ["--include=/papers/", "--include=/papers/*/", "--include=/manifest.json"]
    for inc in PAPER_INCLUDES:
        args.append("--include=" + ("/" + prefix.strip("/") + inc if prefix else inc))
    args.append("--exclude=*")
    return args


def safe_key(key: str) -> bool:
    import re
    return bool(key) and bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}", key)) and ".." not in key


def pid_alive(pid):
    """True/False on POSIX; None when it cannot be known safely (on Windows os.kill would terminate the process)."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# ---- platform-provided model keys (reviewers and visitors test with the platform's own Kimi key) ------------------
# config.json: "platform_keys": {"<model id>": "<path to a 0600 file holding the key>"}, "platform_quota": {"per_day": N}
# or the environment variable AI4R_PLATFORM_KEY_<MODEL ID IN UPPER CASE>.  The key never reaches the browser, the job
# record or a log: the server hands it to the job's runner exactly like a visitor's own key.
def _take_platform_env():
    """Read AI4R_PLATFORM_KEY_* once and remove them from the environment, so no runner or agent child inherits them."""
    import os
    got = {k: v for k, v in os.environ.items() if k.startswith("AI4R_PLATFORM_KEY_")}
    for k in got:
        os.environ.pop(k, None)
    return got


_PLATFORM_ENV = _take_platform_env()


def server_parse_ok(cfg, internal=False):
    """May this request's PDFs go to the group's own MinerU servers?  Since 2026-11-27 visitors parse with their own
    MinerU API key (or upload Markdown); config ``mineru.server_scope: "public"`` restores server parsing for all.
    Only offered when this deployment has a parser of its own: mineru.mode ssh / local (or dry, which only records the steps), or api with $MINERU_API_KEY."""
    mc = (cfg or {}).get("mineru") or {}
    mode = str(mc.get("mode") or "dry")
    has = mode in ("ssh", "local", "dry") or (mode == "api" and bool(os.environ.get("MINERU_API_KEY")))
    return has and (bool(internal) or str(mc.get("server_scope") or "internal") == "public")


def platform_key(cfg, model_id, internal=False):
    """The platform's own key for a model, or None.  Since 2026-11-27 the platform offers no free model access: visitors
    bring their own key, and a configured platform key serves only the group's own machine (``internal``) unless
    config ``platform_keys_scope`` is "public"."""
    import os
    import re as _re
    if not internal and str((cfg or {}).get("platform_keys_scope") or "internal") != "public":
        return None
    env = _PLATFORM_ENV.get("AI4R_PLATFORM_KEY_" + _re.sub(r"[^A-Z0-9]", "_", str(model_id).upper()))
    if env and env.strip():
        return env.strip()
    path = ((cfg or {}).get("platform_keys") or {}).get(model_id)
    if not path:
        return None
    try:
        p = Path(os.path.expanduser(str(path)))
        k = p.read_text(encoding="utf-8").strip()
        return k if _re.fullmatch(r"[\x21-\x7e]{16,512}", k) else None
    except OSError:
        return None


def platform_quota_take(root, cfg, what):
    """Count one job run on a platform key; returns None when allowed, else a Chinese reason.  Per-day cap over all
    visitors (config platform_quota.per_day, default 10), kept in <batch root>/platform_key_usage.json."""
    import datetime
    from studio import compat
    cap = int(((cfg or {}).get("platform_quota") or {}).get("per_day", 10))
    f = Path(root) / "platform_key_usage.json"
    day = datetime.date.today().isoformat()
    with open(str(f) + ".lock", "w") as lk:
        compat.lock(lk)
        st = jload(f) or {}
        used = st.get(day, {}) if isinstance(st.get(day), dict) else {}
        n = sum(int(v) for v in used.values())
        if n >= cap:
            return f"平台提供的模型接口今日试用额度（{cap} 次）已用完，请明天再试，或填写自己的 API Key"
        used[what] = int(used.get(what, 0)) + 1
        st = {day: used}  # only today's counts are kept
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
    return None


def platform_quota_refund(root, what):
    """Give back one unit taken by platform_quota_take for a request that failed before any agent ran."""
    import datetime
    from studio import compat
    f = Path(root) / "platform_key_usage.json"
    day = datetime.date.today().isoformat()
    with open(str(f) + ".lock", "w") as lk:
        compat.lock(lk)
        st = jload(f) or {}
        used = st.get(day) if isinstance(st.get(day), dict) else {}
        if int(used.get(what, 0)) > 0:
            used[what] = int(used[what]) - 1
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({day: used}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
