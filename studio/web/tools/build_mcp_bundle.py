"""Build the downloadable Paper-to-Engineering MCP service bundle (MCP 接入 page, /files/_mcp/p2e-mcp.zip).

    studio/mcp/.venv/bin/python studio/web/tools/build_mcp_bundle.py [--data-root DIR] [--method-packages DIR]
                                                                    [--out-dir DIR] [--with-caches] [--list]

Output (default <workspace>/batch_runs/packages/_mcp, the directory the web server and the snapshot export serve):
    p2e-mcp.zip    one folder p2e-mcp/ (layout below), deterministic entry order and timestamps
    p2e-mcp.json   build record {bytes, sha256, version, built, files, tools, python, mcp_sdk, entry, data_dir,
                    packages_dir, requirements, ies134_data, sizes, excluded, scrubbed}

p2e-mcp/
    pyproject.toml          distribution "p2e-mcp", console script p2e-mcp, extra [exec]
    README.md               Chinese first: what it is, tools, install (uv / pip from the zip), client config
    LICENSE                 Apache-2.0 (the platform code)
    NOTICE                  IES134 data credit, iescore, standard cases (MATPOWER), class-baseline / method-package notes
    MANIFEST.sha256         sha256 of every other entry
    requirements-exec.txt   the exact scientific stack the execution tools were validated with
    licenses/LICENSE.MATPOWER
    p2e_mcp/               the server package (studio/mcp minus the checkout launcher, the evaluation harness, the
                            workspace defaults, tests, caches and virtual environments)
    data/                   the data root: kit/ies134 (case, conditions, reference, iescore), kit_baselines_20261121
                            (scenarios + class-baseline packages without caches, figures, logs or paper texts),
                            solver/library (no wos_pool.jsonl), papers/<key>/ run records the library reads
    method_packages/        the per-paper method packages run_method executes

pyproject maps data/ and method_packages/ into the installed package (p2e_mcp/data, p2e_mcp/method_packages), so the
installed command finds them without configuration (studio/mcp/paths.py: data_root, bundled).

Every text file is reworded (public_wording: no author-region wording, no internal workspace references), scrubbed
(package_core.scrub_text: home / temp paths, compute-host names, private IPs) and then scanned (package_core.scan_problems,
the author-region word list REGION, and the credential values of studio/web/config.json including the key files that
platform_keys points to, kept in memory only); a file that still fails the scan stops the build.  GPL-licensed files stop the build too.  Nothing is uploaded.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
MCP_SRC = REPO / "studio" / "mcp"
WORKSPACE = REPO.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import package_core as pc  # noqa: E402

ROOT = "p2e-mcp"
PKG = "p2e_mcp"
SDK_REQ = "mcp>=1.30,<2"
PYTHON_REQ = ">=3.10"
BASE_DEPS = [SDK_REQ, "numpy>=1.26", "scipy>=1.11"]
EXEC_DEPS = ["numpy>=2.0,<2.5", "scipy>=1.13,<1.17", "pandas>=2.0,<2.4", "matplotlib>=3.8,<3.11", "numba>=0.60,<0.70"]
EXEC_TESTED = ["numpy==2.4.6", "scipy==1.16.3", "pandas==2.3.3", "matplotlib==3.10.9", "numba==0.68.1"]

# ---- code ------------------------------------------------------------------------------------------------------
CODE_SKIP = {"p2e_mcp.py", "eval_contract.py", "_workspace.py"}       # checkout launcher, E-harness, dev defaults
CODE_DATA = {"na_cause_overrides.json"}

# ---- data selection --------------------------------------------------------------------------------------------
SKIP_DIRS = {"__pycache__", "cache", ".cache", "mplconfig", ".mplconfig", "fontconfig", "figures", "paper", "papers_src",
             "fulltext", "validation_stages", ".pytest_cache", ".mypy_cache", ".ipynb_checkpoints", ".git", ".venv",
             "venv", "node_modules", "outputs", "previous", "tmp", "temp", "scratch"}
SKIP_FILE_RE = re.compile(r"(?i)(^paper(_[\w-]+)?\.md$|^paper\.txt$|\.pdf$|\.log$|\.log\.\d+$|\.pyc$|\.pyo$|"
                          r"\.nbi$|\.nbc$|^\.ds_store$|^codex\.|^prompt.*\.md$|^brief\.md$|^last_message\.txt$|"
                          r"\.stderr$|\.stdout$|\.swp$|~$|\.pem$|\.key$|^\.env$|^config(\.local)?\.json$|"
                          r"^credentials\.json$|^secrets\.json$|^id_(rsa|ed25519|ecdsa))")
LIB_SKIP = {"wos_pool.jsonl"}                                          # read by nothing (survey §4)
# reproduction-agent score files (rc, tokens, codex round metadata) inside the baselines' vendor folders: read by
# no baseline code; the vendor provenance / results files stay
VENDOR_SKIP = {"score.json"}
PKG_SKIP = {"RUNS_20261124.json"}                                    # internal run log of the package collection
PAPER_FILES = ("summary.json", "ies134/ies134_results.json", "ies134/ADAPTATION.md", "ies134/REPORT_IES134.md")
MAX_FILE = 25 * 1024 * 1024
DENY_ANY = re.compile(r"(^|/)(__pycache__|\.venv[^/]*|venv|\.pytest_cache|\.git)(/|$)|(^|/)(config\.json|\.env|"
                      r"paper\.md|wos_pool\.jsonl|codex\.jsonl)$|\.(pyc|log|pdf)$")
DENY_CODE = re.compile(r"^p2e_mcp/(tests/|_workspace\.py$|eval_contract\.py$|p2e_mcp\.py$)")
DENY_DATA = re.compile(r"^data/(.*/)?(cache|figures|paper|fulltext)/")


def denied(rel: str, allow_caches=False) -> bool:
    """Names a bundle must never contain (checked again on the finished zip)."""
    m = DENY_DATA.search(rel)
    return bool(DENY_ANY.search(rel) or DENY_CODE.search(rel) or (m and not (allow_caches and m.group(2) == "cache")))


def log(msg):
    print(msg, file=sys.stderr, flush=True)


CRED_KEY = re.compile(r"(?i)key|token|secret|passw|cookie|auth")
KEY_FILE_MAX = 64 * 1024


def _key_file_values(path_str: str) -> list:
    """The credential(s) held in a key file named by a config value (studio/web/common.platform_key reads such files):
    the stripped content and each non-empty line.  Memory only; unreadable or oversized files give nothing."""
    try:
        p = Path(os.path.expanduser(path_str))
        if not p.is_file() or p.stat().st_size > KEY_FILE_MAX:
            return []
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except (OSError, ValueError):
        return []
    vals = [txt.strip()] + [ln.strip() for ln in txt.splitlines()]
    return [v for v in vals if len(v) >= 12]


def config_secrets(cfg_path=None, environ=None):
    """Credential values of studio/web/config.json (memory only, never printed or written): every string leaf whose key
    or any ancestor key looks credential-like (key / token / secret / password / cookie / auth, e.g. platform_keys.kimi).
    A leaf that is a file path (platform_keys stores paths of 0600 key files) contributes the file's content instead;
    plus the AI4R_PLATFORM_KEY_* environment values."""
    out = []
    cfg = pc.jload(Path(cfg_path) if cfg_path else REPO / "studio" / "web" / "config.json", {}) or {}

    def rec(o, cred=False):
        if isinstance(o, dict):
            for kk, v in o.items():
                rec(v, cred or bool(CRED_KEY.search(str(kk))))
        elif isinstance(o, list):
            for v in o:
                rec(v, cred)
        elif isinstance(o, str) and cred:
            s = o.strip()
            if s.startswith(("/", "~")) or re.match(r"[A-Za-z]:[\\/]|\\\\", s):  # POSIX, ~ or Windows path
                out.extend(_key_file_values(s))
            elif len(s) >= 12 and not s.startswith("http") and not re.search(r"\s", s):
                out.append(s)
    rec(cfg)
    env = os.environ if environ is None else environ
    out += [v.strip() for k, v in env.items() if k.startswith("AI4R_PLATFORM_KEY_") and len(v.strip()) >= 12]
    return tuple(dict.fromkeys(out))


def _walk(base: Path, rel_prefix: str, skip_dirs=SKIP_DIRS, skip_names=(), excluded=None):
    """(bundle rel path, Path) of the files under base: no links, no dot dirs, no skipped dirs / names."""
    base = Path(base)
    stack = [base]
    while stack:
        d = stack.pop()
        for e in sorted(os.scandir(d), key=lambda e: e.name):
            p = Path(e.path)
            rel = p.relative_to(base).as_posix()
            out_rel = f"{rel_prefix}/{rel}" if rel_prefix else rel
            if e.is_symlink():
                if excluded is not None:
                    excluded.append((out_rel, "symlink"))
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name.startswith(".") or e.name in skip_dirs:
                    if excluded is not None:
                        excluded.append((out_rel + "/", "skipped directory"))
                    continue
                stack.append(p)
            elif e.is_file(follow_symlinks=False):
                if e.name.startswith(".") or e.name in skip_names or SKIP_FILE_RE.search(e.name):
                    if excluded is not None:
                        excluded.append((out_rel, "skipped file"))
                    continue
                yield out_rel, p


def collect_code(excluded):
    files = {}
    for p in sorted(MCP_SRC.glob("*.py")):
        if p.name in CODE_SKIP:
            excluded.append((f"{PKG}/{p.name}", "checkout-only module"))
            continue
        files[f"{PKG}/{p.name}"] = p.read_bytes()
    for n in sorted(CODE_DATA):
        files[f"{PKG}/{n}"] = (MCP_SRC / n).read_bytes()
    for p in sorted((MCP_SRC / "exec_drivers").glob("*.py")):
        files[f"{PKG}/exec_drivers/{p.name}"] = p.read_bytes()
    # the shipped modules must import each other relatively (no studio.mcp, no checkout path)
    for rel, b in files.items():
        if not rel.endswith(".py"):
            continue
        tree = ast.parse(b.decode("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith("studio"):
                raise SystemExit(f"{rel}: absolute import of {node.module}")
            if isinstance(node, ast.Import) and any(a.name.startswith("studio") for a in node.names):
                raise SystemExit(f"{rel}: absolute import of studio")
        if "_workspace" in b.decode("utf-8") and rel != f"{PKG}/paths.py":
            raise SystemExit(f"{rel}: refers to the checkout-only _workspace module")
    return files


def collect_data(src: Path, with_caches: bool, excluded):
    files = {}
    skip = SKIP_DIRS - ({"cache"} if with_caches else set())
    for rel, p in _walk(src / "kit" / "ies134", "data/kit/ies134", skip, excluded=excluded):
        files[rel] = p
    kb = src / "kit_baselines_20261121"
    files["data/kit_baselines_20261121/ies134kit.py"] = kb / "ies134kit.py"
    for sub in ("scenarios", "baselines"):
        for rel, p in _walk(kb / sub, f"data/kit_baselines_20261121/{sub}", skip,
                            skip_names=VENDOR_SKIP if sub == "baselines" else (), excluded=excluded):
            files[rel] = p
    lib = src / "solver" / "library"
    for rel, p in _walk(lib, "data/solver/library", skip, skip_names=LIB_SKIP, excluded=excluded):
        files[rel] = p
    keys = [json.loads(ln)["key"] for ln in (lib / "methods.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    for k in keys:
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", k):
            raise SystemExit(f"unexpected method key {k!r}")
        for f in PAPER_FILES:
            p = src / "papers" / k / f
            if p.is_file() and not p.is_symlink():
                files[f"data/papers/{k}/{f}"] = p
    return files, keys


def collect_packages(src: Path, excluded):
    """Each package exactly as its method.json registers it (files{rel: sha256}: run_method refuses a package whose
    files differ from the registration), plus the collection README and run log."""
    files = {}
    for n in sorted(PKG_SKIP | {"README.md"}):
        if (src / n).is_file():
            excluded.append((f"method_packages/{n}", "internal collection notes (README replaced by the bundle's)"))
    for mj in sorted(src.glob("*/method.json")):
        key = mj.parent.name
        reg = (json.loads(mj.read_text(encoding="utf-8")).get("files") or {})
        files[f"method_packages/{key}/method.json"] = mj
        for rel in sorted(reg):
            p = mj.parent / rel
            if ".." in PurePosixPath(rel).parts or p.is_symlink() or not p.is_file():
                raise SystemExit(f"method package {key}: registered file {rel} missing or not a plain file")
            files[f"method_packages/{key}/{rel}"] = p
        for rel, _p in _walk(mj.parent, f"method_packages/{key}", skip_dirs={"__pycache__"}):
            if rel not in files:
                excluded.append((rel, "not registered in method.json"))
    return files


def fix_registrations(files: dict, originals: dict) -> int:
    """After scrubbing: replace the old sha256 of every changed method-package file by the new one inside that
    package's method.json (files registry, *_sha256 fields), so the registration matches the shipped bytes."""
    n = 0
    for mj in [r for r in files if re.fullmatch(r"method_packages/[^/]+/method\.json", r)]:
        pre = mj[: -len("method.json")]
        text = files[mj].decode("utf-8")
        for rel, b in files.items():
            if rel.startswith(pre) and rel != mj and rel in originals and originals[rel] != b:
                old, new = pc.sha256(originals[rel]), pc.sha256(b)
                if old in text:
                    text = text.replace(old, new)
                    n += 1
        files[mj] = text.encode("utf-8")
    return n


HEX64 = re.compile(rb"\b[0-9a-f]{64}\b")
PROV_FILE = re.compile(r"^data/kit_baselines_20261121/baselines/[^/]+/(PROVENANCE|reuse_provenance)\.json$")


def pinned_hashes(raws: dict) -> set:
    """sha256 values recorded in the shipped JSON records other than the copy-provenance files (validation records,
    method.json registrations, cache identities): source files with these hashes are left byte-for-byte (scrub only)."""
    out = set()
    for rel, b in raws.items():
        if rel.endswith((".json", ".jsonl")) and not PROV_FILE.match(rel):
            out.update(h.decode() for h in HEX64.findall(b))
    return out


def fix_provenance(files: dict, originals: dict) -> int:
    """The class baselines' copy-provenance records (PROVENANCE.json, reuse_provenance.json) name the sha256 of each
    copied vendor file; after scrubbing / rewording, the old hash of a changed file is replaced by the shipped one."""
    old2new, clash = {}, set()
    for rel, raw in originals.items():
        if rel.startswith("data/") and rel in files:
            o, nw = pc.sha256(raw), pc.sha256(files[rel])
            if old2new.get(o, nw) != nw:
                clash.add(o)
            old2new[o] = nw
    n = 0
    for rel in [r for r in files if PROV_FILE.match(r)]:
        text = files[rel].decode("utf-8")
        for o, nw in old2new.items():
            if o not in clash and o in text:
                text = text.replace(o, nw)
                n += 1
        files[rel] = text.encode("utf-8")
    return n


def library_readme(files: dict) -> str:
    """The user-facing README of data/solver/library: what the shipped files are (computed from the shipped copies)."""
    def rows(rel):
        b = files.get(rel)
        return [json.loads(ln) for ln in b.decode("utf-8").splitlines() if ln.strip()] if b else []
    meth, lit = rows("data/solver/library/methods.jsonl"), rows("data/solver/library/literature.jsonl")
    tiers = {}
    for r in meth:
        tiers[r.get("tier")] = tiers.get(r.get("tier"), 0) + 1
    n_dos = sum(1 for r in files if re.fullmatch(r"data/solver/library/methods/[^/]+\.md", r))
    has_bl = "data/solver/library/baselines.json" in files
    return f"""# 方法库

p2e-mcp 的检索与档案工具（`search_methods`、`get_method_card`、`check_applicability`、`get_class_baseline`）读取本目录。
文件均为只读的平台输出，可以直接查看，但不要修改。

| 文件 | 内容 |
|---|---|
| `methods.jsonl` | 平台已尝试复现的潮流 / 能流论文，{len(meth)} 条（复现成功 {tiers.get('reproduced', 0)}、部分复现 {tiers.get('partial', 0)}、未复现 {tiers.get('failed', 0)}）。每行一篇：`key`、`tier`、题目（英文与 `title_zh`）、作者、年份、期刊、DOI、引用数、`class`（问题类别）、`mode`（steady / dynamic / quasi_dynamic）、`carriers`（能流种类）、方法与结论摘要、复现得分、IES134 上的适配结论 |
| `methods/<key>.md` | 每篇论文的复现档案，{n_dos} 份：方法、复现报告、补充条件、IES134 结果与适配改动 |
| `literature.jsonl` | 尚未复现的相关文献，{len(lit)} 条：题录（题目、作者、年份、期刊、DOI）、类别标注与平台写的中文概要（`summary_zh`），不含出版方摘要和全文 |
{"| `baselines.json` | 各问题类别的对比基准方法登记（类别基准包在 `../../kit_baselines_20261121/baselines/`） |" if has_bl else ""}

使用方式：通过上述工具按问题描述（问题类别、稳态 / 动态、能流种类、网络规模与症状）检索并读取档案；也可以直接用
`grep` / `rg` 在 `methods.jsonl`、`literature.jsonl` 中查找中英文关键词。已复现的方法带有复现证据与 IES134 结论，
文献条目只是线索，没有复现证据，不能直接用于计算。论文全文、PDF 与复现运行日志不随本包分发；题录数据归各出版方所有。
"""


# ---- public views of the shipped records ---------------------------------------------------------------------------
# summary.json (papers/<key>/): the MCP reads status.state only; the website never publishes the agent brief or the
# internal working notes (studio/web/server.py, /api/papers and /api/v2/papers/<key>), and the bundle goes further:
# no agent token counts / wall times, no event history, no full-text bookkeeping, dates without the server's offset.
SUMMARY_DROP = ("events", "notes", "notes_figures", "figures", "ies134_figures")
HISTORY_KEEP = ("tag", "tier", "verdict", "score", "n_ok", "n", "rerun_ok")
META_KEEP = ("key", "title", "year", "doi", "venue", "authors", "cites")
REPORT_DROP = re.compile(r"(?i)^(brief|prompt)[^/]*\.md$")
LIT_DROP = ("abstract",)                     # publisher abstracts are not redistributed (titles / authors / DOI stay)
# ISO timestamps with a UTC offset -> UTC "Z" (keeps the instant, drops the machine's time zone)
ISO_OFFSET = re.compile(r"\b(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(\.\d+)?([+-]\d{2}):?(\d{2})\b")
# a home path right after an escaped newline / tab inside a JSON string ("...\\n/home/u/...") escapes the
# look-behind of package_core.ABS_HOME; caught here
ESC_HOME = re.compile(r"(?<=\\[ntr])/(?:Users|home)/[A-Za-z0-9._-]+(?=/|\b)")
HOME_IN_STR = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[A-Za-z0-9._-]+(?=/|\b)")
TZ_FILES = re.compile(r"^(data/papers/[^/]+/(summary\.json|ies134/ies134_results\.json)|"
                      r"method_packages/[^/]+/src/ies134/[^/]+_run\.json)$")


# public wording (rule 2026-11-21): no author-region / own-team labels anywhere in the bundle.  Text records are
# rewritten (older run records still call a class baseline "（Huang 等，团队论文）"; the registry now says
# "（Huang 等）"), and clean() fails the build on any hit left in any entry (code included).  Same word list as
# studio/web/common.REGION_WORDS and export_snapshot.REGION.
REGION = re.compile(r"大陆以外|境外|境内外|海外作者|国外作者|国内作者|外国作者|作者地区|团队论文")
REGION_SUBS = (
    (re.compile(r"\s*[，,、;；]\s*团队论文\s*(?=[）)])"), ""),
    (re.compile(r"团队论文"), "同类论文"),
    (re.compile(r"境内外用户"), "用户"),
    (re.compile(r"(?:大陆以外|境外|海外|国外|国内|外国)作者"), "作者"),
    (re.compile(r"大陆以外|境内外|境外"), ""),
    (re.compile(r"作者地区"), "作者"),
)
# references to the platform's internal workspace -> what they mean for a bundle user
_HOME = r"(?:~|/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+)"
INTERNAL_SUBS = (
    # dossiers: the reproduction code lives in the platform's run records, which the bundle does not ship
    (re.compile(r"复现代码目录（计算服务器同路径镜像）：papers/[A-Za-z0-9_]+/rounds/([^/\s）)`]+)/?"),
     r"最佳复现轮次：\1（复现代码不随本包分发）"),
    (re.compile(r"从本机 docs/design/IES134_condition_suite\.md (找回|恢复)规范"), r"从平台的 IES134 工况规范文档（IES134_condition_suite）\1规范"),
    (re.compile(r"ai4r-batch\s*环境"), "Python 环境"),
    (re.compile(_HOME + r"/(?:miniforge3|anaconda3|miniconda3|mambaforge)/envs/ai4r-batch/bin/(python3?)\b"), r"\1"),
    (re.compile(_HOME + r"/ai4r-batch/"), ""),                      # paths relative to the platform data root
    (re.compile(r"\bthe supplied ai4r-batch Python environment\b"), "the platform's Python environment"),
)
# method-package run records: agent bookkeeping that says nothing about the method
RUN_DROP = ("tokens", "rc", "net_wait_s")
RUN_JSON = re.compile(r"^method_packages/[^/]+/src/ies134/[^/]+_run\.json$")
# power_flow.distribution was re-validated on 2026-11-27 on a laptop; the record says so in the shipped copy
PFD = "data/kit_baselines_20261121/baselines/power_flow.distribution/"
PFD_NOTE_ZH = ("2026-11-27 的复验在 macOS（Apple M2）上运行。validate.py 读取 Linux 接口 /proc/cpuinfo 与 "
               "os.sched_getaffinity，复验时用一个只替代这两项系统信息读取的兼容垫片（Linux-API shim）运行；"
               "其余类别基准在 Linux 计算服务器上验证，本包的计时与它们不宜直接横比。")
PFD_NOTE_EN = ("The 2026-11-27 re-validation ran on macOS (Apple M2) with a Linux-API shim standing in for /proc/cpuinfo "
               "and os.sched_getaffinity, which validate.py reads; the other class baselines were validated on a Linux "
               "compute server, so timings are not directly comparable.")


def public_wording(text: str, code=False) -> str:
    """Region wording and internal workspace references rewritten (code files: workspace references only)."""
    if not code:
        for pat, rep in REGION_SUBS:
            text = pat.sub(rep, text)
    for pat, rep in INTERNAL_SUBS:
        text = pat.sub(rep, text)
    return text


def _utc(m) -> str:
    import datetime as _dt
    try:
        t = _dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{m.group(4)}:{m.group(5)}")
    except ValueError:
        return m.group(0)
    return t.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + (m.group(3) or "") + "Z"


def _strings(o, f):
    if isinstance(o, dict):
        return {k: _strings(v, f) for k, v in o.items()}
    if isinstance(o, list):
        return [_strings(v, f) for v in o]
    return f(o) if isinstance(o, str) else o


def public_summary(d: dict) -> dict:
    d = {k: v for k, v in d.items() if k not in SUMMARY_DROP}
    d["reports"] = {k: v for k, v in (d.get("reports") or {}).items() if not REPORT_DROP.search(k)}
    d["history"] = [{k: h.get(k) for k in HISTORY_KEEP if k in h} for h in (d.get("history") or []) if isinstance(h, dict)]
    if isinstance(d.get("meta"), dict):
        d["meta"] = {k: d["meta"][k] for k in META_KEEP if k in d["meta"]}
    st = d.get("status")
    if isinstance(st, dict):
        d["status"] = {k: (v[:10] if k == "updated" and isinstance(v, str) else v) for k, v in st.items()}
    if isinstance(d.get("built"), str):
        d["built"] = d["built"][:10]
    return d


def public_method_json(d: dict, key: str) -> dict:
    """method.json wording about the internal workspace -> its meaning inside the bundle (files / sha256 untouched)."""
    d = json.loads(json.dumps(d))
    src = d.get("source") if isinstance(d.get("source"), dict) else None
    if src and isinstance(src.get("copied_from"), str):
        m = re.search(r"\{[^}]*\}", src["copied_from"])
        src["copied_from"] = f"平台复现记录 papers/{key}/{m.group(0) if m else ''}（只读复制，2026-11-24）"
    dep = d.get("dependencies") if isinstance(d.get("dependencies"), dict) else None
    if dep and isinstance(dep.get("note_zh"), str):
        dep["note_zh"] = "验证时为 Python 3.11 与 requirements-exec.txt 所列版本；执行解释器默认为服务端自身的 Python（P2E_EXEC_PYTHON 可改）"
    vr = d.get("verification_requirements") if isinstance(d.get("verification_requirements"), dict) else None
    if vr and isinstance(vr.get("verifier"), str):
        vr["verifier"] = vr["verifier"].replace("repo:studio/mcp/", f"{PKG}/")
    sel = d.get("selection") if isinstance(d.get("selection"), dict) else None
    if sel and isinstance(sel.get("display_set"), str):
        sel["display_set"] = re.sub(r"^T01\s*|（AI4R-STATS-[^）]*）", "", sel["display_set"])
    return d


def transform(rel: str, data: bytes, code_ok=False) -> bytes:
    """The bundle's public form of one source file (before scrubbing): JSON / JSONL records reduced to their public
    fields, and every text file through public_wording (source code only when code_ok: a file no validation record or
    method-package registration pins by hash)."""
    if not pc.is_text_name(rel):
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    code = _is_code_like(rel)
    if code and not code_ok:
        return data
    text = public_wording(text, code=code)
    if rel == PFD + "VALIDATION.md" and "Linux-API shim" not in text:
        text = text.rstrip("\n") + f"\n\n## 复验环境说明\n\n{PFD_NOTE_ZH}\n\n{PFD_NOTE_EN}\n"
    if not rel.endswith((".json", ".jsonl")):
        out = text.encode("utf-8")
        return data if out == data else out
    if rel == PFD + "validation.json":
        d = json.loads(text)
        if isinstance(d.get("provenance"), dict):
            d["provenance"]["environment_note_zh"] = PFD_NOTE_ZH
            d["provenance"]["environment_note"] = PFD_NOTE_EN
            text = json.dumps(d, ensure_ascii=False, indent=1) + "\n"
    elif RUN_JSON.match(rel):
        d = json.loads(text)
        if isinstance(d.get("run"), dict):
            d["run"] = {k: v for k, v in d["run"].items() if k not in RUN_DROP}
        text = json.dumps(d, ensure_ascii=False, indent=1) + "\n"
    if rel == "data/solver/library/literature.jsonl":
        rows = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        text = "".join(json.dumps({k: v for k, v in r.items() if k not in LIT_DROP}, ensure_ascii=False) + "\n"
                       for r in rows)
    elif re.fullmatch(r"data/papers/[^/]+/summary\.json", rel):
        d = _strings(public_summary(json.loads(text)), lambda x: HOME_IN_STR.sub("~", x))
        text = json.dumps(d, ensure_ascii=False, indent=1)
    elif re.fullmatch(r"method_packages/[^/]+/method\.json", rel):
        text = json.dumps(public_method_json(json.loads(text), rel.split("/")[1]), ensure_ascii=False, indent=1) + "\n"
    if TZ_FILES.match(rel):
        text = ISO_OFFSET.sub(_utc, text)
    text = ESC_HOME.sub("~", text)
    out = text.encode("utf-8")
    return data if out == data else out


def method_packages_readme(keys: list) -> str:
    rows = "\n".join(f"| `{k}` |" for k in keys)
    return f"""# 论文方法包

本目录是 p2e-mcp 的 `run_method(method_key, condition)` 执行的逐篇论文方法包。每个包是平台复现并迁移到 IES134
的论文方法（不是作者代码），登记为一个算法对象：

| 方法键 |
|---|
{rows}

每个包：

```
<key>/
  method.json      算法对象登记：题录与 DOI、复现结论、入口、输入输出与单位、模型假设、依赖、每个文件的 sha256、
                   IES134 迁移改动、支持的工况与核验要求
  entry.py         平台写的统一入口：调用迁移版本中的论文求解器，不改任何方程
  src/ies134/      迁移脚本、方法快照、ADAPTATION.md、ies134_results.json 与 kit/（iescore 与工况副本）
  src/rounds/<tag>/code/   最佳复现轮次的代码
```

`run_method` 在系统临时目录复制整个包，以子进程运行 `entry.py`；包内文件与 `method.json` 登记的 sha256 不一致时拒绝
执行，所以不要修改包内文件。返回方法身份（实际导入模块的 sha256、论文求解器调用次数）、按能流归属分列的独立核验
（`{PKG}/verify.py`，不导入 iescore）、与迁移记录的复跑一致性，以及数据目录运行前后的指纹比对。

脱离服务单独运行（需要 `requirements-exec.txt` 中的科学计算库）：

```sh
cp -R method_packages/5YKDTVBI /tmp/pk && cd /tmp/pk
python -B entry.py --case src/ies134/kit/conditions/load_1.2/case.json --condition load_1.2 --out out.json
```

`out.json` 含 `paper_method`（收敛、迭代）、`rows`（每行带单位的长表）、`trace` 与 `modules`。单独运行时不做独立核验。
IES134 数据的署名与条款见上级目录的 NOTICE。
"""


# ---- texts -----------------------------------------------------------------------------------------------------
_TOOLS_PROBE = """
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from studio.mcp.server import make_server
srv = make_server("contract")
def first(d):
    t = "".join(x.strip() for x in (d or "").strip().splitlines())
    return t.split("。")[0].rstrip("：:，,；;") + "。"
tools = [(t.name, first(t.description)) for t in srv._tool_manager.list_tools()]
res = srv._resource_manager.list_resources() + srv._resource_manager.list_templates()
print(json.dumps({"tools": tools, "resources": [getattr(r, "uri_template", None) or str(r.uri) for r in res]}))
"""


def tool_table(python=None):
    """([(name, first docstring line)], [resource uris]) of the default (contract) variant, read from the server in a
    clean subprocess (the caller's sys.modules may hold another `mcp`); (None, None) when the SDK is missing."""
    import subprocess
    try:
        r = subprocess.run([python or sys.executable, "-I", "-c", _TOOLS_PROBE, str(REPO)], capture_output=True,
                           text=True, timeout=120)
        d = json.loads(r.stdout.strip().splitlines()[-1])
        return [tuple(t) for t in d["tools"]], d["resources"]
    except Exception as exc:                                  # pragma: no cover
        log(f"[mcp-bundle] tool list unavailable ({type(exc).__name__}); README lists none")
        return None, None


def pyproject(version: str) -> str:
    deps = ",\n    ".join(f'"{d}"' for d in BASE_DEPS)
    ex = ", ".join(f'"{d}"' for d in EXEC_DEPS)
    return f'''# p2e-mcp: Paper-to-Engineering MCP server with its data (IES134 kit, class baselines, method library, method packages).
# Install from the unzipped folder:  uv tool install "./p2e-mcp[exec]"   or   pip install "./p2e-mcp[exec]"
# data/ and method_packages/ are installed as package data (p2e_mcp/data, p2e_mcp/method_packages).
[build-system]
requires = ["setuptools>=77"]
build-backend = "setuptools.build_meta"

[project]
name = "p2e-mcp"
version = "{version}"
description = "Paper-to-Engineering MCP server: paper-method library, class baselines and the IES134 integrated-energy case for LLM agents"
readme = "README.md"
license = "Apache-2.0"
license-files = ["LICENSE", "NOTICE", "licenses/*"]
requires-python = "{PYTHON_REQ}"
dependencies = [
    {deps},
]

[project.optional-dependencies]
# the scientific stack the execution tools (run_method, run_class_baseline) run with; tested: requirements-exec.txt
exec = [{ex}]

[project.scripts]
p2e-mcp = "p2e_mcp.server:main"

[tool.setuptools]
packages = ["p2e_mcp", "p2e_mcp.exec_drivers", "p2e_mcp.data", "p2e_mcp.method_packages"]
include-package-data = false

[tool.setuptools.package-dir]
"p2e_mcp.data" = "data"
"p2e_mcp.method_packages" = "method_packages"

[tool.setuptools.package-data]
"p2e_mcp" = ["na_cause_overrides.json"]
"p2e_mcp.data" = ["**/*"]
"p2e_mcp.method_packages" = ["**/*"]
'''


def readme(version: str, built: str, tools, resources, stats: dict) -> str:
    rows = "\n".join(f"| `{n}` | {d} |" for n, d in (tools or []))
    res = "、".join(f"`{r}`" for r in (resources or []))
    return f"""# Paper-to-Engineering MCP 服务（p2e-mcp {version}）

Paper-to-Engineering 平台的 MCP（Model Context Protocol）服务端，供 WorkBuddy、CodeBuddy、TRAE、通义灵码、Qwen Code、Kimi Code、Cherry Studio、Claude Code、Cursor、Codex 等大模型智能体调用：
论文方法库检索与适用性判定、类别基准、IES134 电-气-热-冷综合能源算例的参考解与计算引擎、独立核验器，以及在本机
临时副本中执行已登记的方法包和类别基准包。每个工具都返回统一信封：结果、单位、来源（文件 sha256、论文 DOI）、
复现证据、适用性和本次运行的独立核验。

本包自带全部所需数据，安装后无需另外下载：`data/` 下 {stats['data_files']} 个数据文件（方法库 {stats['methods']} 篇已尝试复现的
论文及其运行记录、IES134 算例、类别基准包），`method_packages/` 下 {stats['method_packages']} 个方法包（{stats['package_files']} 个文件）；
连同代码与说明，压缩包共 {stats['entries']} 个文件。构建时间 {built}。

## 工具（默认 contract 版本）

| 工具 | 说明 |
|---|---|
{rows}

资源：{res or '（见服务端 p2e://contract）'}；提示词：`solve_flow_problem`。
`run_method`、`run_class_baseline` 在本机子进程中执行代码（临时副本、超时、数据目录前后指纹比对），需要 `[exec]`
依赖，目前支持 macOS 与 Linux。

## 安装

要求 Python {PYTHON_REQ}。先解压 `p2e-mcp.zip`，得到 `p2e-mcp/` 目录，然后任选一种：

```bash
# uv（推荐）：安装为独立命令 p2e-mcp
uv tool install "./p2e-mcp[exec]"

# 或 pip（建议在虚拟环境中）
python3 -m venv .venv && . .venv/bin/activate
pip install "./p2e-mcp[exec]"
```

Debian / Ubuntu 的系统 Python 默认不带 venv 模块，`python3 -m venv` 报 ensurepip 缺失时先安装对应版本的
`python3.X-venv`（例如 `sudo apt install python3.10-venv`），或改用上面的 uv。

只需检索与参考解、不执行代码时可去掉 `[exec]`。执行工具验证所用的确切版本见 `requirements-exec.txt`
（`pip install -r p2e-mcp/requirements-exec.txt`）。不安装也可直接运行：
`cd p2e-mcp && python -m p2e_mcp`（需已装 `{SDK_REQ}`、numpy、scipy）。

## 运行

```bash
p2e-mcp                 # stdio（客户端启动它，默认方式）
p2e-mcp --version
p2e-mcp --transport http --host 127.0.0.1 --port 8765   # 可流式 HTTP：http://127.0.0.1:8765/mcp
```

HTTP 模式没有身份认证和限流，只在本机 127.0.0.1 使用，不要绑定 0.0.0.0 或暴露到公网。
数据目录默认是安装包自带的 `data/`，可用 `--data-root` 或环境变量 `P2E_DATA_ROOT` 改为其他目录；
方法包目录同理（`--method-packages` / `P2E_METHOD_PACKAGES`）；执行工具默认用服务端本身的 Python，
可用 `P2E_EXEC_PYTHON` 指定另一个装有 `[exec]` 依赖的解释器。

## 客户端配置

下面的配置写的是命令 `p2e-mcp`，按安装方式替换：

- uv 安装：命令就是 `p2e-mcp`（uv 默认装到 `~/.local/bin`）；该目录不在 PATH 上、或客户端找不到命令时，用
  `"$(uv tool dir --bin)/p2e-mcp"` 的绝对路径。
- pip + 虚拟环境：用该环境里 `.venv/bin/p2e-mcp` 的绝对路径。按上面的命令，`.venv` 建在 `p2e-mcp/` 所在的目录，
  即 `/path/to/.venv/bin/p2e-mcp`（`/path/to` 换成解压目录）；在已激活该环境的终端里 `which p2e-mcp` 可查。
  Windows（待测试）上为 `.venv\\Scripts\\p2e-mcp.exe`，写进 JSON 时反斜杠要写成 `\\\\`。

下面的 JSON 都是同一段 `mcpServers` 配置：

```json
{{
  "mcpServers": {{
    "p2e": {{ "command": "p2e-mcp", "args": [] }}
  }}
}}
```

### 国产智能体

**WorkBuddy**（腾讯）：左侧栏「专家·技能·连接器」→「连接器」→ 右上角「自定义连接器」，按引导填入上面的 MCP 配置。

**CodeBuddy**（腾讯云代码助手）：IDE 中输入框左下角「+」→「MCP」→「配置 MCP」，在打开的 `mcp.json`
（`~/.codebuddy/mcp.json`）的 `mcpServers` 中加入 `"p2e": {{ "type": "stdio", "command": "p2e-mcp", "args": [] }}`；
命令行版本：

```bash
codebuddy mcp add --scope user p2e -- p2e-mcp
```

**TRAE**（字节跳动）：设置 → MCP → 添加 → 手动添加，粘贴上面的配置。命令路径中不能有空格；计算类工具耗时较长，
可在 `p2e` 下加 `"env": {{ "RUN_MCP_TIMEOUT_MS": "600000" }}`（单次工具调用超时，毫秒）。

**通义灵码**（阿里云，插件 2.5.0 及以上，智能体模式）：头像 → 个人设置 → MCP 服务 → 右上角「+」→ 手工添加，
类型 STDIO，名称 `p2e`，命令 `p2e-mcp`，参数留空；也可选择配置文件添加，粘贴上面的配置。

**Qwen Code**（写入 `~/.qwen/settings.json`）：

```bash
qwen mcp add p2e p2e-mcp
```

**Kimi Code**（`~/.kimi-code/mcp.json`，也可在会话中用 `/mcp-config` 添加）：上面的配置，`p2e` 下可加
`"toolTimeoutMs": 600000`。

**DeepSeek、智谱 GLM 等模型**：通过支持 MCP 的客户端使用，例如在 Cherry Studio 中选用这些模型；或按各自官方说明
让 Claude Code 改用其 Anthropic 兼容接口（DeepSeek：`ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic`；
智谱 GLM：`https://open.bigmodel.cn/api/anthropic`；`ANTHROPIC_AUTH_TOKEN` 填各自的 API Key），再按下面的
Claude Code 方式添加 p2e。

### 其他智能体

**Claude Code**

```bash
claude mcp add p2e -- p2e-mcp
```

或在项目根目录的 `.mcp.json`：

```json
{{
  "mcpServers": {{
    "p2e": {{ "command": "p2e-mcp", "args": [] }}
  }}
}}
```

**Cursor**（`~/.cursor/mcp.json`，或项目内 `.cursor/mcp.json`）

```json
{{
  "mcpServers": {{
    "p2e": {{ "command": "p2e-mcp", "args": [] }}
  }}
}}
```

**Cherry Studio**：设置 → MCP 服务器 → 添加服务器，类型选 STDIO，命令填 `p2e-mcp`，参数留空；
若用 HTTP 模式，类型选“可流式传输的 HTTP”，地址填 `http://127.0.0.1:8765/mcp`（先在本机运行上面的 HTTP 命令）。

**Codex**（`~/.codex/config.toml`）

```toml
[mcp_servers.p2e]
command = "p2e-mcp"
args = []
tool_timeout_sec = 600   # 计算类工具单次可能需要数分钟（Codex 默认 60 秒）
```

## 使用规则（摘要）

先用 `search_methods` 带上问题描述（problem_class、mode、carriers、network）检索；模型不适用的方法不要用于计算；
要用某篇论文的方法计算调用 `run_method`，要类别基准结果调用 `run_class_baseline`；引用数值时带上 `units` 中的单位和
`provenance` 中的来源；数值能否作为结论只看 `verification.conclusion.allowed`，标注用 `conclusion.label_zh`：
“已独立核验”（pass）可作结论；“未独立核验”（未核验）可作结论但须标注并写明原因；“核验未通过”（fail）、
“无可用结论”（status 为 refused / error）以及有阻断项时的“不能作为结论”（allowed=false）都不作结论。
契约全文见资源 `p2e://contract`。

## 许可

平台代码采用 Apache-2.0（`LICENSE`）。IES134 数据、iescore、标准算例（MATPOWER 算例文件）与方法包的来源和条款见
`NOTICE`；使用 IES134 数据请引用 NOTICE 中的文献。

---

# Paper-to-Engineering MCP server (p2e-mcp {version}), English summary

An MCP server for LLM agents: paper-method library search with applicability decisions, class baselines, reference
solutions and engines for the IES134 integrated electricity-gas-heat-cooling case, an independent verifier, and
sandboxed local execution of registered method and baseline packages. All data ship in this bundle.
Install: `uv tool install "./p2e-mcp[exec]"` or `pip install "./p2e-mcp[exec]"`; run `p2e-mcp` (stdio) and register
it in your client as shown above (command `p2e-mcp` after the uv install, `"$(uv tool dir --bin)/p2e-mcp"` if it is
not on PATH; the absolute path of `.venv/bin/p2e-mcp` after the pip + venv install). HTTP mode (`--transport http`) has no authentication: bind 127.0.0.1 only.
Code under Apache-2.0; data credits and terms in NOTICE.
"""


def notice(stats: dict) -> str:
    mat = "\n".join(f"  - {r}" for r in stats["matpower_files"]) or "  - (none)"
    return f"""p2e-mcp (Paper-to-Engineering MCP server bundle)
Copyright 2026 the Paper-to-Engineering (p2e) contributors.

The platform code (p2e_mcp/) is licensed under the Apache License, Version 2.0 (LICENSE).

IES134 data
-----------
data/kit/ies134 (the IES134 case, its operating conditions and reference solutions), the IES134 scenarios under
data/kit_baselines_20261121/scenarios and the IES134 inputs inside method_packages/*/src/ies134 are redistributed with
the permission of the data owners. When you use them, cite:

  孙秋野 等. 电力系统自动化, 2026. DOI: 10.7500/AEPS20250627005

iescore
-------
data/kit/ies134/iescore and the copies under method_packages/*/src/ies134/kit/iescore are iescore (part of Paper-to-Engineering),
Apache-2.0; see data/kit/ies134/iescore_LICENSE and iescore_NOTICE. The IEEE 9-bus example
(iescore/examples/case9_electric.json) is MATPOWER case data, not covered by Apache-2.0 (iescore/examples/NOTICE-case9.txt).

Standard cases (MATPOWER)
-------------------------
These files are MATPOWER case files or data converted from them:
{mat}
MATPOWER's code is BSD-3-Clause; its case files are not covered by the BSD licence (most are public test-system data,
included with permission or converted from public sources). The MATPOWER licence notice is in
licenses/LICENSE.MATPOWER; the data comments inside each case file keep their provenance.

Class baselines and method packages
-----------------------------------
data/kit_baselines_20261121/baselines/* are platform-written class-baseline packages; their _vendor / vendor folders hold
platform re-implementations of the cited papers' methods (written by the platform, not the authors' code), with the
provenance recorded in each package's README / PROVENANCE files. method_packages/* are platform reproductions of the
cited papers' methods (method.json names the paper and DOI); they are not the authors' code. Paper full texts, PDFs and
run logs are not included.

Method library
--------------
data/solver/library (method records, dossiers, literature metadata) and data/papers/*/ (run records) are platform
outputs about the cited papers; bibliographic data belong to their publishers.
"""


# ---- build -----------------------------------------------------------------------------------------------------
def _is_code_like(rel: str) -> bool:
    return PurePosixPath(rel).suffix.lower() in (".py", ".m", ".jl", ".sh")


def clean(rel: str, data: bytes, secrets):
    """(bytes, n_scrubbed).  Raises SystemExit when a file still fails the scan or is GPL-licensed."""
    if pc.is_text_name(rel):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None:
            if pc.GPL_HEADER.search(text):
                raise SystemExit(f"GPL-licensed file: {rel}")
            new, n = pc.scrub_text(text, ip=not rel.endswith(".csv"))
            probs = pc.scan_problems(new, secrets=secrets)
            if ESC_HOME.search(new):
                probs.append("absolute local path (after an escaped newline)")
            if _is_code_like(rel) and probs == ["absolute local path"] and not pc.ABS_HOME.search(new) \
                    and str(Path.home()) not in new:
                probs = []                     # path patterns inside code (regexes, /private/var handling)
            if REGION.search(new):
                probs.append(f"author-region wording ({REGION.search(new).group(0)})")
            if probs:
                raise SystemExit(f"scan failed for {rel}: {probs}")
            return (new.encode("utf-8") if n else data), n
    probs = pc.scan_problems(data.decode("latin-1"), binary=True, secrets=secrets)
    if probs:
        raise SystemExit(f"scan failed for binary {rel}: {probs}")
    return data, 0


def verify_zip(path: Path, secrets=(), allow_caches=False) -> list:
    """Problems of a built bundle (empty = ok): root folder, manifest, denied names, scan of every entry."""
    probs = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if any(not n.startswith(ROOT + "/") or ".." in n.split("/") for n in names):
            probs.append("entry outside the root folder")
        man = {}
        for line in z.read(f"{ROOT}/MANIFEST.sha256").decode("utf-8").splitlines():
            h, _, r = line.partition("  ")
            man[r] = h
        for n in names:
            rel = n[len(ROOT) + 1:]
            data = z.read(n)
            if rel != "MANIFEST.sha256" and man.get(rel) != pc.sha256(data):
                probs.append(f"manifest mismatch: {rel}")
            if denied(rel, allow_caches):
                probs.append(f"denied name: {rel}")
            try:
                clean(rel, data, secrets)
            except SystemExit as exc:
                probs.append(str(exc))
        for r in man:
            if f"{ROOT}/{r}" not in names:
                probs.append(f"manifest lists a missing entry: {r}")
    return probs


def build(data_src: Path, pkg_src: Path, out_dir: Path, with_caches=False, list_only=False, date=None) -> dict:
    from importlib import util as _u
    spec = _u.spec_from_file_location("_ai4r_init", MCP_SRC / "__init__.py")
    m = _u.module_from_spec(spec)
    spec.loader.exec_module(m)
    version = m.__version__
    excluded = []
    code = collect_code(excluded)
    data_paths, keys = collect_data(data_src, with_caches, excluded)
    pkg_paths = collect_packages(pkg_src, excluded)
    if list_only:
        for rel, p in sorted({**data_paths, **pkg_paths}.items()):
            print(f"{p.stat().st_size:>10}  {rel}")
        return {}
    secrets = config_secrets()
    files, scrubbed, sizes = {}, [], {}
    for rel, b in code.items():
        files[rel], n = clean(rel, b, secrets)
        if n:
            scrubbed.append(rel)
    originals, raws = {}, {}
    for rel, p in sorted({**data_paths, **pkg_paths}.items()):
        st = p.stat()
        if st.st_size > MAX_FILE:
            raise SystemExit(f"{rel}: {st.st_size} bytes > {MAX_FILE} (exclude it or raise MAX_FILE)")
        raws[rel] = p.read_bytes()
    pinned = pinned_hashes(raws)
    for rel, raw in raws.items():
        code_ok = rel.startswith("data/") and pc.sha256(raw) not in pinned
        pub = transform(rel, raw, code_ok=code_ok)
        files[rel], n = clean(rel, pub, secrets)
        if n or pub is not raw:
            scrubbed.append(rel)
            if files[rel] != raw:
                originals[rel] = raw
    n_reg = fix_registrations(files, {r: b for r, b in originals.items() if r.startswith("method_packages/")})
    n_reg += fix_provenance(files, originals)
    lib_readme = "data/solver/library/README.md"
    if lib_readme in files:
        files[lib_readme] = library_readme(files).encode("utf-8")
        clean(lib_readme, files[lib_readme], secrets)
    pkg_keys = sorted({r.split("/")[1] for r in files if re.fullmatch(r"method_packages/[^/]+/method\.json", r)})
    files["method_packages/README.md"] = method_packages_readme(pkg_keys).encode("utf-8")
    for rel in list(files):
        if rel.startswith(("data/", "method_packages/")):
            top = rel.split("/")[0] if rel.startswith("method_packages") else "/".join(rel.split("/")[:2])
            sizes[top] = sizes.get(top, 0) + len(files[rel])
    mat = sorted(r for r in files if re.search(r"(?i)(^|/)matpower/[^/]+\.m$|/fixtures/case\d+\w*\.json$", r)
                 or r.endswith("iescore/examples/case9_electric.json"))
    lic = data_src / "kit_baselines_20261121" / "baselines" / "probabilistic" / "_vendor" / "stdcases" / "electric" / \
        "matpower" / "LICENSE.MATPOWER"
    files["licenses/LICENSE.MATPOWER"] = lic.read_bytes()
    tools, resources = tool_table()
    built = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())      # UTC: the record names no machine time zone
    stats = {"data_files": sum(1 for r in files if r.startswith("data/")), "methods": len(keys),
             "package_files": sum(1 for r in files if r.startswith("method_packages/")),
             "method_packages": len({r.split("/")[1] for r in files if r.startswith("method_packages/") and
                                     r.endswith("/method.json")}), "matpower_files": mat}
    files["pyproject.toml"] = pyproject(version).encode("utf-8")
    # entries = everything in the zip: the files so far, README, LICENSE, NOTICE, requirements-exec.txt, MANIFEST
    stats["entries"] = len(files) + 5
    files["README.md"] = readme(version, built, tools, resources, stats).encode("utf-8")
    files["LICENSE"] = (REPO / "LICENSE").read_bytes()
    files["NOTICE"] = notice(stats).encode("utf-8")
    files["requirements-exec.txt"] = ("# exact versions the execution tools (run_method, run_class_baseline) were "
                                      "validated with\n" + SDK_REQ + "\n" + "\n".join(EXEC_TESTED) + "\n").encode()
    for r in ("pyproject.toml", "README.md", "NOTICE", "requirements-exec.txt"):
        clean(r, files[r], secrets)
    files["MANIFEST.sha256"] = pc.manifest_text(files).encode("utf-8")
    assert len(files) == stats["entries"], (len(files), stats["entries"])
    out_dir.mkdir(parents=True, exist_ok=True)
    zpath = out_dir / "p2e-mcp.zip"
    sha, size = pc.write_zip(zpath, ROOT, files, date=date)
    probs = verify_zip(zpath, secrets, allow_caches=with_caches)
    if probs:
        zpath.unlink()
        raise SystemExit("bundle check failed:\n  " + "\n  ".join(probs[:40]))
    meta = {"name": "p2e-mcp.zip", "bytes": size, "sha256": sha, "version": version, "built": built,
            "files": len(files), "tools": len(tools) if tools else None, "python": PYTHON_REQ, "mcp_sdk": SDK_REQ,
            "entry": "p2e-mcp", "data_dir": f"{ROOT}/data", "packages_dir": f"{ROOT}/method_packages",
            "requirements": f"{ROOT}/pyproject.toml", "ies134_data": True,
            "uncompressed_bytes": sum(len(b) for b in files.values()),
            "sizes": dict(sorted(sizes.items())), "methods": len(keys),
            "method_packages": stats["method_packages"], "with_caches": with_caches,
            "scrubbed": len(scrubbed), "registrations_updated": n_reg, "excluded": len(excluded)}
    tmp = out_dir / "p2e-mcp.json.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out_dir / "p2e-mcp.json")
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-root", default=os.environ.get("P2E_DATA_ROOT") or str(WORKSPACE / "batch_runs"))
    ap.add_argument("--method-packages", default=os.environ.get("P2E_METHOD_PACKAGES")
                    or str(WORKSPACE / "method_packages_20261124"))
    ap.add_argument("--out-dir", default=str(WORKSPACE / "batch_runs" / "packages" / "_mcp"))
    ap.add_argument("--with-caches", action="store_true", help="keep the class baselines' reference caches (+~140 MB)")
    ap.add_argument("--list", action="store_true", help="print the selected data files and sizes, build nothing")
    a = ap.parse_args(argv)
    meta = build(Path(a.data_root).resolve(), Path(a.method_packages).resolve(), Path(a.out_dir).resolve(),
                 with_caches=a.with_caches, list_only=a.list)
    if meta:
        print(json.dumps({k: meta[k] for k in ("bytes", "sha256", "version", "files", "tools", "uncompressed_bytes",
                                               "sizes", "scrubbed")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
