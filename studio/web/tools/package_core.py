"""Selection, exclusion, scrubbing and zip writing for the download packages (下载复现资料 / 下载案例资料).

Standard library only, Python >= 3.9: build_packages.py pipes this file (plus a small call stub) over ssh into the
ai4r-batch Python of the server that holds a paper, and imports it locally for the case packages and the tests.

Paper package  <KEY>_repro/      README.md MANIFEST.sha256 LICENSE NOTICE requirements.txt (union of the two below)
                                 repro/   = rounds/<best>/ (code/**, results.json, REPORT.md, ASSUMPTIONS.md,
                                            score.json, figures/**) + the platform-extracted work inputs the code
                                            reads (*_blind.*, referenced work dirs, used stdcases files + licence)
                                            + repro/requirements.txt
                                 ies134/  = ADAPTATION.md REPORT_IES134.md SCENARIOS.md ies134_results.json, the
                                            IES134 code (*.py, code/**, experiment/**...), method/** when that code
                                            loads it, figures/**, kit/ code (iescore, ies134kit*.py, ies134suite.py,
                                            the scenarios / baseline classes the code uses, public standard cases such
                                            as MATPOWER files vendored by a baseline, with their licence) +
                                            ies134/requirements.txt; with ies134_data=True also the IES134 data (case,
                                            conditions, reference, used scenarios, used baselines' data, the paper's
                                            modified IES134 cases), credited in NOTICE (孙秋野等, 电力系统自动化 2026,
                                            DOI 10.7500/AEPS20250627005)
Case package   <CASE_ID>_case/   README.md question.md answer.md references.bib/.ris figures/ code/ (the case's own
                                 simulation code only) MANIFEST.sha256 LICENSE NOTICE [requirements.txt]

Never packaged: paper full text (paper/, paper.md, src/, orig/), PDFs, run records (codex.jsonl, *.log, prompt.md,
brief.md, last_message.txt, FEEDBACK.md), sealed / prep / hidden targets, intermediate data (runs/, outputs/,
previous/, *_runs/, *_pre_suite*), caches, keys and config files, single files > 5 MB, files byte-identical to a
supplied author file and text files that contain a supplied author_code / mixed_* file (whitespace aside, at least
200 characters) unless the supplied manifest records a permissive licence, GPL-licensed third-party files, modified
author code (a copyright / author header line that a supplied file of the paper carries, folders such as
author_toolbox/, other third-party copyright headers without a permissive licence text), transcriptions of supplied
data sets (data text files that name supplied/ files or whose numbers largely come from a supplied data set and not
from the paper text), runtime logs (a non-code file with a 'log' token in its name, or log-like content), and in a
case package the staged reproduction code / data of other papers.  Code that imports the platform's stdcases loader
gets the loader (stdcases.py), a subset INDEX.json and the standard-case files it loads, with their licences.
Absolute paths into the paper's server folder are rewritten into package-relative ones (code defaults resolve through
__file__).  Every text file is scrubbed of absolute paths, compute-host names (also as values such as
"hostname": "..."), IP addresses, platform interpreter paths (-> python) and CPU / kernel / machine details; a file
with a secret-like token is rejected.  requirements.txt lists only modules an index distribution of the build environment
provides (never local modules, editable installs or names that are not installed).
"""
from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath

MAX_FILE = 5 * 1024 * 1024
EXAMPLES = Path(__file__).resolve().parents[1] / "static/v2/data/examples"   # sample data of the quick questions
SOFT_CAP = 30 * 1024 * 1024
SOURCE_LABEL = "platform reproduction (not author code)"
SOURCE_LABEL_CASE = "platform solve case (agent-written answer and code)"

TEXT_EXT = {".md", ".txt", ".py", ".m", ".jl", ".json", ".csv", ".tsv", ".bib", ".ris", ".yaml", ".yml", ".toml",
            ".cfg", ".ini", ".sh", ".svg", ".tex", ".html", ".xml", ".dat", ".r", ".jsonl", ".sha256", ".rst"}
CODE_EXT = {".py", ".m", ".jl"}

# ---- exclusion rules -------------------------------------------------------------------------------------------
# directory names never entered (any depth)
EXCL_DIRS = {"paper", "orig", "src", "runs", "outputs", "previous", "raw", "cache", ".cache", ".mplcache", "mplcache", "mplconfig",
             "__pycache__", ".venv", "venv", "env", "octave_home", "node_modules", ".git", ".ipynb_checkpoints",
             "supplied", "sealed", "prep", "targets", "hidden", "fulltext", "search_evidence", "paper_search",
             "search_cache", "uploads", "library", ".pytest_cache", ".mypy_cache"}
EXCL_DIR_RE = re.compile(r"(?i)^(.+_runs|.*_pre_suite.*|kit_pre_suite|ies134_\d+|tmp|temp|scratch)$")
# extra directory names for case packages (solve jobs: fetched pages, attachments, platform kit, parsed full texts)
CASE_EXCL_DIRS = EXCL_DIRS | {"input", "kit", "parse", "logs"}
# file names / patterns never packaged
EXCL_FILES = {"codex.jsonl", "codex.stderr", "prompt.md", "brief.md", "last_message.txt", "feedback.md",
              "config.json", "config.local.json", ".env", "credentials.json", "secrets.json", "paper.md", "sealed.txt",
              "targets_visible.json", "targets.json", "hidden_targets.json", "status.json", "summary.json",
              "runner.log", ".ds_store", "id_rsa", "id_ed25519", "known_hosts", "authorized_keys", "netrc", ".netrc"}
EXCL_FILE_RE = re.compile(r"(?i)(\.log$|\.log\.\d+$|\.pyc$|\.pyo$|\.pdf$|\.pem$|\.key$|\.p12$|\.pfx$|\.swp$|~$|"
                          r"^id_(rsa|ed25519|ecdsa)|_pre_suite|^prompt.*\.md$|^codex\..*|\.stderr$|\.stdout$|"
                          r"^hidden_targets|^sealed_)")
# reasons (Chinese, shown in README and the meta json)
R_BIG = "单个文件超过 5 MB"
R_IES = "IES134 数据（本包构建时未选择包含，可用 ies134/use_ies134_data.py 接入）"
R_AUTHOR = "与作者提供的文件相同（逐字节或仅空白不同；许可未登记）"
R_SECRET = "疑似含密钥，拒收"
R_PATH = "清理后仍含本地路径，拒收"
R_CAP = "包体积超过 30 MB 软上限，按体积从大到小剔除的数据文件"
R_INTERMEDIATE = "中间运行数据（可由代码重新生成）"
R_BASELINE = "本篇代码未引用的 IES134 基准方法"
R_LINK = "符号链接，未跟随"
R_STDCASE = "标准算例未登记许可，未随包分发"
R_PDF = "PDF 不随包分发"
R_AUTHOR_CONTENT = "含作者文件内容，许可未记录"
R_GPL = "GPL 许可的第三方文件，未随包分发"
R_STAGED = "其他论文的平台复现代码或数据（求解时调用，见网站论文页），未随包分发"
R_DUP = "与包内另一文件内容相同，未重复打包"
R_SCEN_UNUSED = "本篇未使用的 IES134 场景"
R_IES_BASELINE_DATA = "IES134 基准方法的数据与结果文件"
R_AUTHOR_MOD = "作者代码（修改版），许可未记录"
R_THIRD_PARTY = "带第三方版权声明的文件，许可未记录"
R_TRANSCRIPT = "作者提供数据的转录，许可未记录"
R_USER = "用户附件，未随包分发"
R_LOG = "运行日志，未随包分发"
INTERMEDIATE_DIRS = {"runs", "outputs", "previous", "raw"}

# IES134 data credit (user decision 2026-11-27: the packages include the IES134 data)
IES134_CITE_ZH = ("孙秋野等，综合能源仿真系统及其多场景数据集构建策略和案例，电力系统自动化，2026，"
                  "DOI: 10.7500/AEPS20250627005")
IES134_CITE_EN = ("孙秋野 et al., 综合能源仿真系统及其多场景数据集构建策略和案例 (Integrated energy simulation system and "
                  "its multi-scenario dataset construction strategy and case), 电力系统自动化 (Automation of Electric Power "
                  "Systems), 2026, DOI 10.7500/AEPS20250627005")
IES134_DOI = "10.7500/AEPS20250627005"
# a supplied author file of at least this many non-blank characters counts as "contained" in a package text file
AUTHOR_CONTENT_MIN = 200
AUTHOR_CONTENT_ROLE = re.compile(r"^(author_code|mixed_.*)$")
LICENCE_NAME = re.compile(r"(?i)^(licen[cs]e|copying|notice|copyright)([._-].*)?$")
GPL_HEADER = re.compile(r"(?i)SPDX-License-Identifier:\s*[AL]?GPL|GNU (?:Affero |Lesser )?General Public License")

# runtime logs: a 'log' / 'stdout' / 'stderr' token in the name of a non-code file (~default_log.txt, solver_log.txt,
# log_3.txt, run.log, run_stdout.txt, verification_stdout.txt, stderr.txt)
LOG_NAME = re.compile(r"(?i)(?:^|[^a-z])(?:logs?|std(?:out|err))(?:[^a-z]|$)|log\.(?:txt|out|err)$")
LOG_LINE = re.compile(r"(?i)^\s*(?:\[?\d{4}-\d\d-\d\d[ T]\d\d:\d\d|\[?\d\d:\d\d:\d\d\]?\s|\[?(?:INFO|DEBUG|WARNING|WARN|ERROR)\b"
                      r"|>>\s|octave:\d+>)")
# folders of (modified) author code
AUTHOR_DIR_RE = re.compile(r"(?i)^(?:vendor[_-]?)?authors?[_-]?(?:toolbox|toolboxes|code|codes|repo|repository|src|source|"
                           r"lib|scripts|package|files|original)$|^vendor[_-]?authors?$|^(?:orig|original)[_-]authors?[\w-]*$")
# copyright / author identity lines of a file header (compared with the headers of the paper's supplied files)
IDENT_LINE = re.compile(r"(?i)(?:copyright|\(c\)|©)[^\n]*\b(?:19|20)\d\d\b|\bauthors?\s*[:：]\s*\S|@author\s+\S|"
                        r"\bcreated by\s+[A-Z]")
COPYRIGHT_LINE = re.compile(r"(?i)(?:copyright|\(c\)\s*(?:19|20)\d\d|©)")
PLATFORM_HOLDER = re.compile(r"(?i)AI4R|Paper-to-Engineering|孙秋野|IES134 contributors")
LICENCE_TEXT = re.compile(r"(?i)Permission is hereby granted, free of charge|Redistribution and use in source and binary forms|"
                          r"Licensed under the Apache License|SPDX-License-Identifier:\s*(?:MIT|BSD|Apache|ISC|CC0|Unlicense|Zlib)")
HEADER_EXT = CODE_EXT | {".c", ".h", ".cpp", ".hpp", ".f", ".f90", ".gms", ".mod", ".r", ".sh", ".jl"}
PERMISSIVE = re.compile(r"(?i)\b(MIT|BSD|Apache|ISC|CC0|CC[- ]BY(?![- ]?NC)(?![- ]?ND)|public domain|Unlicense|zlib)\b")

# ---- scrub / scan ----------------------------------------------------------------------------------------------
ABS_HOME = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[A-Za-z0-9._-]+(?=/|\b)")
# text only: a home path right after a compiler / linker flag, e.g. -L/home/u/... in numpy / scipy show_config()
FLAG_HOME = re.compile(r"(?<=-[LIRF])/(?:Users|home)/[A-Za-z0-9._-]+(?=/|\b)")
ABS_TMP = re.compile(r"(?<![\w.:/%-])/private/(?:var|tmp)/[^\s\"'<>)\]}]*")
ABS_ANY = re.compile(r"(?<![\w.:/%-])/(?:Users|home|private/var|private/tmp)/")
HOST_WORDS = re.compile(r"(?i)k4080(?:-ts)?|\bef-ts\b|\baris-ubuntu(?:-ts)?\b|\bganbei-relay\b|\bk-System-Product-Name\b")
# machine-identity values in JSON / Python reprs / key=value text: {"hostname": "ef"}, uname_result(node='ef', ...)
HOST_KEYS = r"hostname|host_name|host|nodename|node_name|computername|computer_name|fqdn"
HOST_KV = re.compile(r"""(?i)(["']?)\b(""" + HOST_KEYS + r""")\1(\s*[:=]\s*)(["'])(?!<host>|localhost["']|127\.0\.0\.1["'])"""
                     r"""([^"'\n]{1,80})\4""")
HOST_KV_BARE = re.compile(r"(?im)^(\s*[-*]?\s*\**(?:" + HOST_KEYS + r")\**\s*[:：=]\s*)(?!<host>|localhost\b)([A-Za-z0-9][\w.-]*)[ \t]*$")
KNOWN_HOSTNAMES = ("ef", "k-System-Product-Name", "aris-ubuntu", "ganbei-relay")
MACHINE_KV = re.compile(r"""(?i)(["']?)\b(node|machine|processor|arch|architecture|uname_node|computer)\1(\s*[:=]\s*)(["'])("""
                        + "|".join(re.escape(h) for h in KNOWN_HOSTNAMES) + r"""|x86_64|aarch64|arm64|amd64|i686)\4""")
PRIVATE_IP = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
                        r"\.\d{1,3}\.\d{1,3}\b")
_OCT = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
ANY_IP = re.compile(r"(?<![\w.])" + r"\.".join([_OCT] * 4) + r"(?![\w.])")
IP_OK = {"127.0.0.1", "0.0.0.0", "255.255.255.255", "255.255.255.0"}
SIGNED_URL = re.compile(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*(?:X-Amz-|Signature=|[?&]sig=|[?&]token=|access_token=|"
                        r"Expires=)[^\s\"'<>]*", re.I)
SK_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")
SECRETISH = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
                       r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}|"
                       r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})")
BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{24,}")
SECRET_ASSIGN = re.compile(r"""(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret[_-]?key|"""
                           r"""client[_-]?secret|token|password|passwd)\b["']?\s*[:=]\s*[rbu]?["']([^"'\s]{8,})["']""")
PLACEHOLDER = re.compile(r"^[A-Z_]+$|(?i:x{4,}|\*{4,}|\.\.\.|your|example|placeholder|dummy|changeme|redacted|"
                         r"not[_-]?set)|[<{$%]")
# platform interpreter paths (after the home part became ~) -> the bare command, e.g.
# ~/miniforge3/envs/ai4r-batch/bin/python -> python; any other path inside such an env -> <python-env>
_CONDA = r"(?:miniforge3|miniforge|anaconda3|miniconda3|mambaforge|micromamba|conda)"
CONDA_EXE = re.compile(r"(?<![\w.-])(?:~/|/opt/|/usr/local/)?" + _CONDA +
                       r"/envs/[\w.-]+/bin/(python3(?:\.\d+)?|python|pip3?|pytest|octave)(?![\w.-])")
CONDA_ENV = re.compile(r"(?<![\w.-])(?:~/|/opt/|/usr/local/)?" + _CONDA + r"/envs/[\w.-]+")
# host details: CPU model, OS / kernel / glibc strings (platform.platform(), uname -r)
CPU_RX = re.compile(r"(?:\b\d{1,2}(?:st|nd|rd|th) Gen )?\b(?:Intel|AMD)(?:\(R\))? ?(?:Core|Xeon|EPYC|Ryzen|Celeron|"
                    r"Pentium|Threadripper|Atom)(?:\((?:TM|R)\))?[ \w-]*?\d{3,5}[A-Z]{0,3}\b"
                    r"(?: ?(?:CPU )?@ ?\d+(?:\.\d+)? ?GHz)?")
CPU_BARE = re.compile(r"(?<![A-Za-z0-9.-])i[3579]-\d{4,5}[A-Z]{0,3}(?![A-Za-z0-9-])")
PLATFORM_RX = re.compile(r"\b(Linux|Darwin|macOS|Windows)-\d+(?:\.\d+)+(?:-[A-Za-z0-9_]+(?:\.\d+)*)+")
KERNEL_RX = re.compile(r"(?<![\w.])\d\.\d{1,2}\.\d{1,3}-\d{1,4}-(?:generic|lowlatency|aws|azure|gcp|oracle)\b")


def engine_label(e):
    """The model a case invoked, as the case page shows it (same rule as studio/web/solveapi.engine_label): older case
    files credited the model's own web search, e.g. "Codex 原生联网检索（GPT-6.1 Sol）" -> "Codex（GPT-6.1 Sol）"."""
    return re.sub(r"\s*(原生|内置)联网检索\s*", "", str(e or "")).strip() or None


def is_text_name(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() in TEXT_EXT or PurePosixPath(name).name.upper() in (
        "README", "LICENSE", "NOTICE", "MANIFEST")


def scrub_text(s: str, ip=True):
    """(scrubbed text, number of replacements): absolute home / tmp paths -> ~ / <tmp>, compute-host names, IPs,
    credentials in signed URLs."""
    n = 0

    def _mach(m):
        ph = "<host>" if m.group(5) in KNOWN_HOSTNAMES else "<machine>"
        return f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}{m.group(4)}{ph}{m.group(4)}"
    for rx, rep in ((HOST_KV, r"\1\2\1\3\4<host>\4"), (HOST_KV_BARE, r"\1<host>"), (MACHINE_KV, _mach),
                    (SIGNED_URL, r"\1"), (ABS_HOME, "~"), (FLAG_HOME, "~"), (ABS_TMP, "<tmp>"), (HOST_WORDS, "计算服务器"),
                    (PRIVATE_IP, "x.x.x.x"), (CONDA_EXE, r"\1"), (CONDA_ENV, "<python-env>"), (CPU_RX, "<CPU>"),
                    (CPU_BARE, "<CPU>"), (PLATFORM_RX, r"\1"), (KERNEL_RX, "<kernel>")):
        s, k = rx.subn(rep, s)
        n += k
    if ip:
        def _ip(m):
            return m.group(0) if m.group(0) in IP_OK else "x.x.x.x"
        s2, k = ANY_IP.subn(_ip, s)
        n += sum(1 for m in ANY_IP.finditer(s) if m.group(0) not in IP_OK)
        s = s2
    return s, n


def secret_assignment(txt: str) -> bool:
    for m in SECRET_ASSIGN.finditer(txt):
        if not PLACEHOLDER.search(m.group(2)):
            return True
    return False


def scan_problems(txt: str, binary=False, secrets=()):
    """List of problems in one (already scrubbed) text.  binary: latin-1 view of a binary file, only the checks that
    cannot fire by chance on random bytes."""
    out = []
    if ABS_ANY.search(txt) or ABS_HOME.search(txt) or (not binary and FLAG_HOME.search(txt)):
        out.append("absolute local path")
    if not binary and HOST_WORDS.search(txt):
        out.append("compute host name")
    if not binary and PRIVATE_IP.search(txt):
        out.append("private IP address")
    if SK_KEY.search(txt) or SECRETISH.search(txt) or (not binary and (BEARER.search(txt) or secret_assignment(txt))):
        out.append("secret-like token")
    if any(s and s in txt for s in secrets):
        out.append("a credential value from config")
    return out


# the site's public wording rule (studio/web/common._REGION_SUBS; this file runs stdlib-only on the compute server)
_PUBLIC_SUBS = (
    (r"\s*[，,、;；]\s*团队论文\s*(?=[）)])", ""),
    (r"团队论文", "同类论文"),
    (r"境内外用户", "用户"),
    (r"(?:大陆以外|境外|海外|国外|国内|外国)作者", "作者"),
    (r"(?:大陆以外|境内外|境外)", ""),
    (r"作者地区", "作者"),
)


def public_wording(t: str):
    n = 0
    for pat, rep in _PUBLIC_SUBS:
        t, k = re.subn(pat, rep, t)
        n += k
    return t, n


def clean_bytes(rel: str, data: bytes, secrets=(), ip=True):
    """(bytes or None, reason or None, n_scrubbed).  Text files are scrubbed then re-scanned; binary files are only
    scanned.  None means reject (reason says why)."""
    text = None
    if is_text_name(rel):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
    if text is not None:
        new, n = scrub_text(text, ip=ip)
        new, n2 = public_wording(new)
        n += n2
        probs = scan_problems(new, secrets=secrets)
        if probs:
            return None, (R_SECRET if any("secret" in p or "credential" in p for p in probs) else R_PATH), n
        return (new.encode("utf-8") if n else data), None, n
    view = data.decode("latin-1")
    probs = scan_problems(view, binary=True, secrets=secrets)
    if probs:
        return None, (R_SECRET if any("secret" in p or "credential" in p for p in probs) else R_PATH), 0
    return data, None, 0


# ---- helpers ---------------------------------------------------------------------------------------------------
def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_hash(name: str, data: bytes):
    """Hash of a text file with line endings, trailing blanks and empty lines normalised (catches copies of a
    supplied file that differ only in whitespace); None for binary files."""
    if not is_text_name(name) and PurePosixPath(name).suffix.lower() not in (".c", ".h", ".cpp", ".f", ".f90", ".gms",
                                                                            ".mod", ".dat", ".raw", ".jl", ".m"):
        return None
    try:
        t = data.decode("utf-8")
    except UnicodeDecodeError:
        t = data.decode("latin-1")
    lines = [ln.rstrip() for ln in t.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    body = "\n".join(ln for ln in lines if ln)
    if len(body) < 64:   # tiny files (empty __init__.py, one-liners) match by chance
        return None
    return "n:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def dir_excluded(name: str, case=False, allow_author=False) -> bool:
    low = name.lower()
    return (low.startswith(".") or low in (CASE_EXCL_DIRS if case else EXCL_DIRS) or low in ("mplconfig", "fontconfig")
            or bool(EXCL_DIR_RE.match(name)) or (not allow_author and bool(AUTHOR_DIR_RE.match(name))))


def file_excluded(name: str) -> bool:
    if name.lower() in EXCL_FILES or EXCL_FILE_RE.search(name):
        return True
    # runtime logs (a code file such as log_utils.py is kept: the code may import it)
    return PurePosixPath(name).suffix.lower() not in HEADER_EXT and bool(LOG_NAME.search(name))


def looks_like_log(text: str) -> bool:
    """Runtime-log content: many lines that start with a timestamp, a log level or an interpreter prompt."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 20:
        return False
    return sum(1 for ln in lines if LOG_LINE.match(ln)) >= 0.3 * len(lines)


# IES134 kit data files whose names the general deny list covers for run records (papers/<KEY>/summary.json)
KIT_DATA_OK = {"summary.json"}


def entry_excluded(rel: str) -> bool:
    """file_excluded for a package path: summary.json inside ies134/kit/ is IES134 reference data, not a run record."""
    name = PurePosixPath(rel).name
    if name.lower() in KIT_DATA_OK and rel.startswith("ies134/kit/"):
        return False
    return file_excluded(name)


def walk(base: Path, case=False, skip_dirs=(), on_dir_skip=None, on_link=None, allow_author=False):
    """Yield (relpath posix, Path) for files under base, never following links and never entering excluded
    directories.  skip_dirs: relpaths (posix, relative to base) not entered."""
    base = Path(base)
    if not base.is_dir():
        return
    stack = [base]
    while stack:
        d = stack.pop()
        try:
            items = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            continue
        for e in items:
            p = Path(e.path)
            rel = p.relative_to(base).as_posix()
            if e.is_symlink():
                if on_link:
                    on_link(rel)
                continue
            if e.is_dir(follow_symlinks=False):
                if dir_excluded(e.name, case, allow_author) or rel in skip_dirs:
                    if on_dir_skip:
                        on_dir_skip(rel, e.name)
                    continue
                stack.append(p)
            elif e.is_file(follow_symlinks=False):
                yield rel, p


def is_ies134_case(data: bytes) -> bool:
    """An iescore JSON case (the IES134 case or a modified copy of it)."""
    if len(data) > 20 * 1024 * 1024:
        return False
    try:
        d = json.loads(data.decode("utf-8"))
    except Exception:
        return False
    if not isinstance(d, dict):
        return False
    fmt = str(d.get("format") or d.get("schema") or "")
    if "iescore" in fmt.lower():
        return True
    return "electric" in d and any(k in d for k in ("gas", "heat", "cold")) and isinstance(d.get("electric"), (dict, list))


# ---- imports -> requirements -----------------------------------------------------------------------------------
_STDLIB_FALLBACK = set("""__future__ abc argparse array ast asyncio atexit base64 bisect builtins bz2 calendar cmath
codecs collections colorsys concurrent configparser contextlib copy copyreg csv ctypes dataclasses datetime decimal
difflib dis email enum errno faulthandler fcntl filecmp fileinput fnmatch fractions ftplib functools gc getopt
getpass gettext glob gzip hashlib heapq hmac html http importlib inspect io ipaddress itertools json keyword
linecache locale logging lzma math mimetypes mmap multiprocessing numbers operator optparse os pathlib pdb pickle
pkgutil platform plistlib pprint profile pstats queue random re resource sched secrets select selectors shelve
shlex shutil signal site smtplib socket socketserver sqlite3 ssl stat statistics string struct subprocess sys
sysconfig tarfile tempfile textwrap threading time timeit tkinter token tokenize trace traceback tracemalloc
types typing unicodedata unittest urllib uuid venv warnings weakref xml xmlrpc zipfile zipimport zlib zoneinfo
graphlib tomllib cProfile""".split())
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | _STDLIB_FALLBACK
DIST_ALIAS = {"sklearn": "scikit-learn", "yaml": "PyYAML", "cv2": "opencv-python", "PIL": "Pillow",
              "skimage": "scikit-image", "bs4": "beautifulsoup4", "mpl_toolkits": "matplotlib", "pyomo": "Pyomo",
              "dateutil": "python-dateutil", "Crypto": "pycryptodome", "jose": "python-jose", "attr": "attrs"}
KIT_MODULES = {"iescore", "ies134kit", "ies134kit_pre_scenarios", "ies134suite", "scenarios", "stdcases", "baselines"}


def imports_of(src: str):
    mods = set()
    try:
        tree = ast.parse(src)
    except Exception:
        for m in re.finditer(r"(?m)^\s*(?:from\s+([A-Za-z_]\w*)[\w.]*\s+import|import\s+([A-Za-z_]\w*))", src):
            mods.add(m.group(1) or m.group(2))
        return mods
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                mods.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def local_modules(files: dict):
    """Module names that exist inside the package (every .py stem and every folder holding .py files) plus the
    platform kit modules: never a pip requirement."""
    local = set(KIT_MODULES)
    for rel in files:
        pp = PurePosixPath(rel)
        if pp.suffix == ".py":
            local.add(pp.stem)
            for part in pp.parts[:-1]:
                local.add(part)
    return local


def third_party_imports(files: dict, local=None):
    """files: {rel: bytes}.  Top-level third-party module names imported by the .py files (stdlib and modules that
    exist inside the package dropped).  local: package-internal module names (default: those of `files`)."""
    local = local_modules(files) if local is None else local
    mods = set()
    for rel, b in files.items():
        if rel.endswith(".py"):
            mods |= imports_of(b.decode("utf-8", "ignore"))
    return sorted(m for m in mods if m not in STDLIB and m not in local and not m.startswith("_"))


def _index_version(md, dist):
    """Version of an installed distribution that came from a package index (PyPI or conda-forge, same names); None
    when it is not installed or was installed from a local folder, a file or a VCS checkout (pip's
    direct_url.json), e.g. an editable install of a platform module such as iescore."""
    try:
        d = md.distribution(dist)
    except Exception:
        return None
    try:
        installer = (d.read_text("INSTALLER") or "").strip().lower()
    except Exception:
        installer = ""
    try:
        du = d.read_text("direct_url.json")
    except Exception:
        du = None
    if du and installer != "conda":
        try:
            j = json.loads(du)
        except Exception:
            j = {}
        if (j.get("dir_info") or {}).get("editable") or "vcs_info" in j or str(j.get("url") or "").startswith("file:"):
            return None
    return d.version


def resolve_versions(mods):
    """{module: (dist, version or None)} from the running interpreter's installed distributions.  version is None for
    a module no installed index distribution provides (not installed, a local module, an editable / file install):
    such names are never written to requirements.txt."""
    try:
        import importlib.metadata as md
    except Exception:  # pragma: no cover
        md = None
    pkg_map = {}
    if md is not None and hasattr(md, "packages_distributions"):
        try:
            pkg_map = md.packages_distributions()
        except Exception:
            pkg_map = {}
    out = {}
    for m in mods:
        dists = list(pkg_map.get(m) or [])
        dist, ver = (dists[0] if dists else DIST_ALIAS.get(m, m)), None
        if md is not None:
            # only distributions that really provide the module (packages_distributions), or the known alias
            for cand in dists + ([DIST_ALIAS[m]] if m in DIST_ALIAS and not dists else []):
                ver = _index_version(md, cand)
                if ver:
                    dist = cand
                    break
        out[m] = (dist, ver)
    return out


def installable(mods, versions):
    """(kept [module], dropped [module]): kept = modules an index distribution in the build environment provides."""
    kept = [m for m in mods if (versions.get(m) or (None, None))[1]]
    return kept, [m for m in mods if m not in kept]


def requirements_text(mods, versions, env_label, has_m=False, scope="", python=None):
    """requirements.txt body: only modules resolved to an installed index distribution (see resolve_versions)."""
    head = f"{scope} 依赖：" if scope else ""
    lines = [f"# {head}由导入扫描生成；版本取自 {env_label}",
             f"# Generated from an import scan{(' of ' + scope) if scope else ''}; versions from {env_label}",
             f"# Python >= 3.11（平台用 {python or '3.11.17'}）/ Python >= 3.11 (the platform uses {python or '3.11.17'})"]
    seen = set()
    kept, _ = installable(mods, versions)
    for m in kept:
        dist, ver = versions[m]
        if dist.lower() in seen:
            continue
        seen.add(dist.lower())
        lines.append(f"{dist}=={ver}")
    if not kept:
        lines.append("# 只用 Python 标准库 / standard library only")
    if has_m:
        lines.append("# .m 文件需 GNU Octave 10.3 + MATPOWER 8.1（不经 pip 安装）/ .m files need GNU Octave + MATPOWER")
    return "\n".join(lines) + "\n"


# ---- zip -------------------------------------------------------------------------------------------------------
def manifest_text(files: dict) -> str:
    return "".join(f"{sha256(files[r])}  {r}\n" for r in sorted(files))


def write_zip(path, root: str, files: dict, date=None):
    """Deterministic zip: sorted entries under root/, fixed timestamp, deflate."""
    date = date or time.localtime()[:6]
    date = tuple(max(1980, date[0]) if i == 0 else v for i, v in enumerate(date))
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel in sorted(files):
            zi = zipfile.ZipInfo(f"{root}/{rel}", date_time=date)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o755 if rel.endswith(".sh") else 0o644) << 16
            z.writestr(zi, files[rel])
    os.replace(tmp, path)
    return sha256_file(path), path.stat().st_size


def verify_zip(path, root: str, secrets=()):
    """Re-open a package: root folder, MANIFEST.sha256 entries and hashes, and the scan of every entry.
    Returns a list of problems (empty = ok)."""
    probs = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if any(not n.startswith(root + "/") for n in names):
            probs.append("entry outside the root folder")
        man = {}
        try:
            for line in z.read(f"{root}/MANIFEST.sha256").decode("utf-8").splitlines():
                h, _, r = line.partition("  ")
                man[r] = h
        except KeyError:
            probs.append("no MANIFEST.sha256")
        for n in names:
            rel = n[len(root) + 1:]
            data = z.read(n)
            if rel != "MANIFEST.sha256" and man.get(rel) != sha256(data):
                probs.append(f"manifest mismatch: {rel}")
            if entry_excluded(rel) and rel not in ("LICENSE", "NOTICE"):
                probs.append(f"denied name: {rel}")
            if is_text_name(rel):
                try:
                    t = data.decode("utf-8")
                    p = scan_problems(t, secrets=secrets)
                except UnicodeDecodeError:
                    p = scan_problems(data.decode("latin-1"), binary=True, secrets=secrets)
            else:
                p = scan_problems(data.decode("latin-1"), binary=True, secrets=secrets)
            probs += [f"{rel}: {x}" for x in p]
        for r in man:
            if f"{root}/{r}" not in names:
                probs.append(f"manifest lists a missing entry: {r}")
    return probs


# ---- package texts ---------------------------------------------------------------------------------------------
VERDICT_ZH = {("reproduced", "A"): "复现成功（隐去原文结果即通过）", ("reproduced", "B"): "复现成功（开放原文结果后通过）",
              ("reproduced", "C"): "复现成功（补充算例条件后通过）", "reproduced": "复现成功", "partial": "部分复现",
              "failed": "未复现"}
TIER_ZH = {"A": "隐去原文结果：只凭论文的方法、算例与输入数据独立复现", "B": "开放原文结果：首次核验未通过后开放原文数值，用于定位建模错误",
           "C": "补充算例条件：补充有来源的算例条件（作者数据或代码等）后重新运行"}
TIER_EN = {"A": "results hidden", "B": "results opened", "C": "case conditions supplemented"}
APPLICABLE_ZH = {"yes": "直接迁移到工程模型库（IES134）", "adapted": "修改后迁移到工程模型库（IES134）",
                 "no": "方法假设与工程模型库（IES134）不符，未迁移"}


def cite_line(meta: dict) -> str:
    au = meta.get("authors") or []
    if isinstance(au, str):
        au = [au]
    a = ", ".join(au[:6]) + (" et al." if len(au) > 6 else "")
    parts = [p for p in (a, meta.get("title"), meta.get("venue"), str(meta.get("year") or "")) if p]
    s = ". ".join(parts)
    if meta.get("doi"):
        s += f". doi:{meta['doi']}"
    return s


def _md_list(items, limit=60):
    items = list(items)
    lines = [f"- `{i['path']}`：{i['reason']}" for i in items[:limit]]
    if len(items) > limit:
        lines.append(f"- ……共 {len(items)} 项，完整清单见网站上的包信息（meta json 的 omitted 字段）")
    return "\n".join(lines) if lines else "- 无"


STATUS_OK = {"complete", "completed", "ok", "success", "succeeded", "done", "reproduced", "finished"}
RERUN_FILES = ("REPORT.md", "ASSUMPTIONS.md", "diagnostics.json", "score.json", "results.json")


def leak_lines(cfg: dict):
    """(zh lines, en lines, n_unreviewed) for the blind-copy leak flags of the paper record (status.json
    blind_leaks) with their review status from studio/batch/leak_reviewed.json."""
    leaks = [x for x in cfg.get("blind_leaks") or [] if isinstance(x, dict) and x.get("id")]
    reviewed = cfg.get("leak_reviewed") or {}
    zh, en, n_open = [], [], 0
    for x in leaks:
        tid, val = str(x["id"]), x.get("value")
        note = reviewed.get(tid)
        v = f"（值 {val}）" if val not in (None, "") else ""
        ve = f" (value {val})" if val not in (None, "") else ""
        if note:
            zh.append(f"`{tid}`{v}：经校核为巧合，不是结果泄漏。校核记录：{note}")
            en.append(f"{tid}{ve}: checked, a coincidence, not a leaked result ({note})")
        else:
            n_open += 1
            zh.append(f"`{tid}`{v}：尚未校核；该目标仍计入得分，对应结论应按“隐去结果的论文文本中可能含结果值”理解。")
            en.append(f"{tid}{ve}: not yet checked; the target is still counted in the score")
    return zh, en, n_open


def audit_exclusions(score_bytes):
    """([{id, reason}], number of target rows) of score.json: the targets an audit removed from scoring (status
    'skip' with an 'audit:' reason)."""
    try:
        d = json.loads((score_bytes or b"{}").decode("utf-8"))
    except Exception:
        return [], 0
    rows = d.get("rows") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        return [], 0
    out = []
    for x in rows:
        if isinstance(x, dict) and x.get("status") == "skip" and str(x.get("reason") or "").lower().startswith("audit"):
            why = re.sub(r"^audit\s*[:：]\s*", "", str(x["reason"]), flags=re.I).strip()
            why = re.sub(r"^审计剔除[（(][^）)]*[）)]\s*[:：]?\s*", "", why)
            out.append({"id": str(x.get("id") or "?"), "reason": why})
    return out, sum(1 for x in rows if isinstance(x, dict))


def _short(t: str, n=90) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def ies134_cmd(e: str, env: str = "") -> str:
    """The README command of one IES134 step (run in ies134/): a Python script, or a shell driver (whose own cd may
    change the working folder, so the kit path is absolute)."""
    if e.endswith(".sh"):
        return f"{(env + ' ') if env else ''}PYTHONPATH=\"$PWD/kit\" bash {e}"
    return f"{(env + ' ') if env else ''}PYTHONPATH=kit python {e}"


def paper_readme(cfg: dict, info: dict) -> str:
    key, meta = cfg["key"], cfg.get("meta") or {}
    best = cfg.get("best") or {}
    verdict = best.get("verdict") or cfg.get("final") or ""
    vz = VERDICT_ZH.get((verdict, best.get("tier")), VERDICT_ZH.get(verdict, verdict))
    tier = TIER_ZH.get(best.get("tier"), best.get("tier") or "")
    score = f"{best.get('n_ok')}/{best.get('n')}" if best.get("n") else "—"
    label = meta.get("label") or key
    variant = cfg.get("variant_zh")
    figs = info.get("repro_figures") or []
    with_data = bool(info.get("ies134_data_shipped"))
    lz, le, n_open = leak_lines(cfg)
    L = []
    L.append(f"# {label} 复现资料包（{key}）")
    L.append("")
    L.append("> **平台复现实现，非作者源代码。** 这是 Paper-to-Engineering 平台智能体编写的复现实现，不是论文作者的源代码；代码、假设与结果均由平台"
             "根据论文公开内容独立实现和运行得到；论文全文、出版社图片和作者代码都不在包内。")
    L.append("")
    L.append("## 论文")
    L.append(f"- {cite_line(meta)}")
    if meta.get("doi"):
        L.append(f"- DOI：https://doi.org/{meta['doi']}")
    if variant:
        L.append(f"- 复现所用智能体：{variant}")
    L.append("")
    L.append("## 复现结论")
    if lz:
        vz += ("；隐去结果的论文文本中出现的目标值已校核为巧合，见下" if not n_open else
               f"；有 {n_open} 个目标值也出现在隐去结果的论文文本中、尚未校核，见下")
    L.append(f"- 结论：{vz}")
    L.append(f"- 通过层级：{tier}")
    L.append(f"- 数值目标：{score} 个落在容差内（数值目标是复现时对智能体隐藏的论文结果值；最佳轮次 {best.get('tag') or '—'}，"
             "逐项核对见 `repro/score.json`）")
    aex = info.get("audit_excluded") or []
    if aex:
        L.append(f"- 校核剔除：论文的 {info.get('n_target_rows') or len(aex)} 个候选目标中有 {len(aex)} 个经校核剔除、不计入得分"
                 "（`repro/score.json` 中 status 为 `skip` 的行，原因写在 reason 字段）：")
        L += [f"  - `{x['id']}`：{_short(x['reason'])}" for x in aex[:12]]
        if len(aex) > 12:
            L.append(f"  - ……共 {len(aex)} 项，见 `repro/score.json`")
    if lz:
        L.append("- 结果泄漏检查：下列目标值也出现在提供给智能体的隐去结果的论文文本中：")
        L += [f"  - {x}" for x in lz]
    st = info.get("results_status")
    if st and st.lower() not in STATUS_OK and verdict in ("reproduced", "partial") and not (
            verdict == "partial" and st.lower() == "partial"):
        L.append(f"- 关于 `repro/results.json` 中的 `\"status\": \"{st}\"`：这是智能体运行时对论文全部内容的自评"
                 "（例如部分论断、扩展算例或耦合部分未实现）；平台结论只按校核后的数值目标逐项评分（`repro/score.json`），"
                 f"两者口径不同，因此结论为“{VERDICT_ZH.get((verdict, best.get('tier')), verdict)}”而 status 为 `{st}`。")
    elif st and st.lower() in STATUS_OK and verdict == "partial":
        L.append(f"- `repro/results.json` 中的 `status` 为 `{st}`（智能体自评）；平台结论按校核后的数值目标评分，"
                 "未全部落在容差内，故为“部分复现”。")
    if cfg.get("ies_applicable") and info.get("has_ies134"):
        L.append(f"- 工程迁移：{APPLICABLE_ZH.get(cfg['ies_applicable'], cfg['ies_applicable'])}，详见 "
                 f"`ies134/REPORT_IES134.md` 与 `ies134/ADAPTATION.md`")
    elif not info.get("has_ies134"):
        st_ies = str(cfg.get("ies_state") or "")
        if "skip" in st_ies.lower():
            L.append(f"- 工程迁移：未开展（记录状态 `{st_ies}`：迁移在本篇复现成功之前被跳过，之后尚未补跑），"
                     "因此本包没有 IES134 部分（也不含 IES134 数据）。")
        else:
            L.append("- 工程迁移：未开展，本包没有 IES134 部分。")
    L.append("")
    L.append("## 目录")
    has_res = "repro/results.json" in (info.get("files_shipped") or ())
    L.append("- `repro/`：最佳轮次的复现实现。`code/` 为代码，"
             + ("`results.json` 为计算结果，" if has_res else "计算结果 `results.json` 超过单文件 5 MB 上限、未随包分发（重跑后生成），")
             + "`REPORT.md` 为复现报告，`ASSUMPTIONS.md` 为论文未写明而由平台补设的条件，`score.json` 为与数值目标的逐项核对"
             "（含评分所用的论文目标值），`figures/` 为生成的图和数据。")
    if info.get("work_inputs"):
        L.append("- " + "、".join(f"`repro/{w}`" for w in info["work_inputs"])
                 + "：平台从论文中抽取、转录的输入数据（代码运行时读取）。")
    std_dirs = sorted({s["shipped"].split("stdcases/", 1)[0] + "stdcases/" for s in info.get("stdcases") or []
                       if "stdcases/" in s["shipped"] and not s["shipped"].startswith("ies134/kit/")}
                      | {x.rsplit("/", 1)[0] + "/" for x in info.get("stdcases_loader") or []})
    if std_dirs:
        L.append("- " + "、".join(f"`{d}`" for d in std_dirs) + "：代码用到的公开标准算例及其许可文件（见 NOTICE）"
                 + ("，以及代码导入的平台标准算例加载器 `stdcases.py`（附 `INDEX.json` 子集）" if info.get("stdcases_loader")
                    else "") + "。")
    if info.get("has_ies134"):
        L.append("- `ies134/`：把该方法迁移到工程模型库（IES134 电–气–热–冷综合能源系统）的迁移修改说明（ADAPTATION.md）、"
                 "工程应用报告（REPORT_IES134.md）、结果（ies134_results.json）、代码与图。`ies134/kit/` 为 IES134 稳态潮流求解器"
                 "源码（iescore，Apache-2.0）、平台工具代码" + ("和 IES134 数据" if with_data else "") + "。"
                 + ("`ies134/method/` 是 IES134 代码调用的方法代码（最佳轮次代码的副本）。" if info.get("ies134_method")
                    else "原目录中的 `ies134/method/` 与 `repro/` 相同且 IES134 代码不调用它，未重复打包。"))
    req = ["`requirements.txt`（全部依赖）"]
    if info.get("req_repro"):
        req.append("`repro/requirements.txt`（复现部分）")
    if info.get("req_ies134"):
        req.append("`ies134/requirements.txt`（IES134 部分）")
    L.append("- " + "、".join(req) + "：按导入扫描生成、只列 PyPI 上可安装的包；`MANIFEST.sha256`：每个文件的 SHA-256；"
             "`LICENSE` / `NOTICE`：许可与来源说明。")
    L.append("")
    L.append("## 运行")
    L.append(f"环境：Python >= 3.11（平台用 {info.get('python') or '3.11.17'}）。先在包根目录核对文件：`sha256sum -c MANIFEST.sha256`"
             "（macOS 用 `shasum -a 256 -c MANIFEST.sha256`）。")
    if info.get("has_m"):
        L.append("代码含 `.m` 文件，需 GNU Octave 10.3 与 MATPOWER 8.1。")
    L.append("")
    entry = info.get("repro_entry")
    L.append("```bash")
    L.append("pip install -r requirements.txt     # 只跑复现部分时：pip install -r repro/requirements.txt")
    L.append("cd repro")
    if info.get("mkdir_repro"):
        L.append("mkdir -p " + " ".join(info["mkdir_repro"]) + "     # 代码写入的中间数据目录（原内容未随包分发）")
    L.append(f"python {entry}" if entry else "# 本轮未找到 Python 入口，见 REPORT.md")
    L.append("```")
    rw = ["`repro/results.json`", "`repro/figures/`"] + [f"`repro/{f}`" for f in info.get("rerun_rewrites") or []
                                                        if f != "results.json"]
    L.append("运行后会重写 " + "、".join(rw) + "等文件"
             + ("（预期生成的图：" + "、".join(f"`{f}`" for f in figs[:12]) + ("等" if len(figs) > 12 else "") + "）"
                if figs else "")
             + "，并可能生成 `__pycache__/`、诊断文件等；因此重跑之后再做 MANIFEST 校验，这些文件会显示为不同，属正常现象。"
             f"包内附带的是平台运行得到的结果，对比时以 `score.json` 为准（{score}）。")
    notes = []
    if info.get("needs_paper_text"):
        notes.append("代码运行时会读取论文全文 `paper/paper.md`（版权原因未随包分发）：请自行取得论文，"
                     "转成 Markdown 放到 `repro/paper/paper.md`；没有该文件时相关步骤会报错。")
    if info.get("needs_supplied"):
        refs = info.get("supplied_refs") or []
        where = {"repro": "repro/", "ies134": "ies134/"}
        if refs:
            items = []
            sstd = info.get("supplied_std") or {}
            for x in refs[:10]:
                base = re.split(r"[*{]", x["path"], 1)[0].rstrip("/")
                std = {}
                for rel, e in sorted(sstd.items()):
                    if ("paper/supplied/" + rel).startswith(base) and e.get("id"):
                        std.setdefault(e["id"], e)
                if std:
                    ds = "；".join(f"与平台标准算例 `{i}` 的文件相同，公开来源 {e.get('source') or '见 stdcases 索引'}，"
                                  f"{e.get('licence')}" for i, e in list(std.items())[:3])
                else:
                    ds = "；".join(f"{d['instance']}，公开数据集，{d['url']}，{d['licence']}" for d in x.get("datasets") or [])
                items.append(f"`{x['path']}`（" + "、".join(f"{where.get(pt, pt)} 的代码" for pt in
                                                         sorted(x["parts"], key=lambda q: q != "repro"))
                             + (f"；{ds}" if ds else "") + "）")
            if len(refs) > 10:
                items.append(f"……共 {len(refs)} 处")
            notes.append("代码运行时会读取作者或第三方提供的补充文件（未随包分发；除注明为公开标准算例或公开数据集的以外，"
                         "许可未登记）：" + "；".join(items)
                         + "。路径相对于读取它的代码所在部分的根目录（如 `repro/paper/supplied/...`）；请按论文给出的来源"
                         "（数据集主页、作者仓库或补充材料）自行下载，放到对应位置后再运行，否则相关步骤会报错。")
        else:
            notes.append("代码会读取作者或第三方提供的补充文件 `paper/supplied/`（许可未登记，未随包分发），请按论文给出的来源自行下载。")
    if info.get("needs_targets"):
        notes.append("代码直接读取 `targets_visible.json`（论文给出的目标值，按平台规则未随包分发）：本篇有步骤用它计算"
                     "（例如按论文参考值补充更新），不只是诊断；缺少该文件时运行会在该步报错。可按 `repro/score.json` 中列出的"
                     "目标编号与论文正文自行整理该文件，或注释掉相应步骤。")
    elif info.get("reads_targets"):
        notes.append("代码会尝试读取 `targets_visible.json`（论文目标值，仅用于诊断，未随包分发）；缺失时跳过相应诊断，"
                     "若报错可注释该段。")
    kinds = ((R_AUTHOR_CONTENT, "含有作者文件"), (R_AUTHOR_MOD, "作者代码的修改版，来自"), (R_TRANSCRIPT, "转录自"),
             (R_THIRD_PARTY, "带第三方版权声明"), (R_AUTHOR, "与作者文件相同："))
    auth = [o for o in info.get("omitted") or [] if o["reason"].startswith(tuple(k for k, _ in kinds))]
    if auth:
        lines = []
        for o in auth[:10]:
            src = o["reason"].split("：", 1)[1] if "：" in o["reason"] else ""
            kind = next(z for k, z in kinds if o["reason"].startswith(k))
            lines.append(f"`{o['path']}`（{kind}{(' ' + src) if src else ''}）")
        if len(auth) > 10:
            lines.append(f"……共 {len(auth)} 项，见“未包含的文件”")
        notes.append("以下文件含作者或第三方提供文件的内容（许可未登记），未随包分发，但代码运行可能需要它们：" + "；".join(lines)
                     + "。请从论文给出的来源（作者仓库或补充材料）自行获取括号中的作者文件，按代码中的读取方式放回原位置"
                     "（作者代码目录放回原目录；转录文件可由对应的作者数据重新整理，格式见读取它的代码）后再运行。")
    if info.get("stdcases_missing"):
        notes.append("代码导入平台的 stdcases 加载器（已随包提供），但打包时未能从代码中确定它加载哪些标准算例（"
                     + "、".join(f"`{d}`" for d in info["stdcases_missing"]) + "）；若运行时报缺少算例文件，请从 MATPOWER 等"
                     "公开来源取得该算例，放到对应的 `stdcases/` 子目录。")
    if info.get("octave_home"):
        notes.append("代码调用 Octave 时把环境变量 `OCTAVE_HOME` 设为 Python 环境的路径（`sys.prefix`，或打包时替换成的 "
                     "`<python-env>`）：平台上 Octave 与 Python 装在同一个 conda 环境。若你的 Octave 装在别处（例如系统 "
                     "Octave 加 venv），请把这一设置改为 Octave 的安装前缀（`octave-cli --eval \"disp(OCTAVE_HOME)\"` 的输出）"
                     "或删去，否则 Octave 会报 `'which' undefined` 等内置函数缺失的错误。")
    if info.get("outside_refs"):
        notes.append("代码引用了包外路径（`parents[2]` 或 `../../` 形式），在包内单独运行时需按报错调整。")
    if notes:
        L.append("")
        L.append("注意：")
        L += [f"- {n}" for n in notes]
    if info.get("has_ies134"):
        L.append("")
        L.append("### IES134 部分")
        steps, others = info.get("ies134_steps") or [], info.get("ies134_others") or []
        if with_data:
            L.append("本包已含运行所需的 IES134 数据（`ies134/kit/case_ies134_abc1.json`、`conditions/`、`reference/`、"
                     "用到的场景与基准方法数据" + ("，以及本篇改动后的 IES134 算例" if info.get("ies134_modified_cases") else "")
                     + "），解压后可直接运行，无需设置 `IES134_KIT_DIR`：")
        L.append("```bash")
        if info.get("req_ies134"):
            L.append("pip install -r ies134/requirements.txt")
        L.append("cd ies134")
        if info.get("mkdir_ies134"):
            L.append("mkdir -p " + " ".join(info["mkdir_ies134"]) + "     # 代码写入的中间数据目录（原内容未随包分发）")
        readers = info.get("ies134_paper_readers") or {}
        drivers = info.get("ies134_drivers") or {}

        def needs_paper(e):
            return [x for x in ([e] + drivers.get(e, [])) if x in readers]
        paper_steps = []
        if steps:
            n = len(steps)
            for i, (e, env) in enumerate(steps, 1):
                cmd = ies134_cmd(e, env)
                if n == 1:
                    note = "REPORT_IES134.md 给出的运行命令"
                elif "suite" in PurePosixPath(e).name.lower() and i == n:
                    note = f"第 {i}/{n} 步：标准工况集（结果并入 ies134_results.json）"
                else:
                    note = f"第 {i}/{n} 步"
                if drivers.get(e):
                    note += "：依次运行 " + "、".join(f"`{x}`" for x in drivers[e])
                if needs_paper(e):
                    inner = [x for x in needs_paper(e) if x != e]
                    note += ("；其中 " + "、".join(f"`{x}`" for x in inner) if inner else "；") + "需要论文全文 paper.md（见下）"
                    paper_steps.append((f"第 {i}/{n} 步" if n > 1 else "该命令", e))
                L.append(f"{cmd}     # {note}")
        elif others:
            for i, (e, pz) in enumerate(others[:10], 1):
                if needs_paper(e):
                    pz = (pz + "；" if pz else "") + "需要论文全文 paper.md（见下）"
                    paper_steps.append((f"第 {i} 个脚本", e))
                L.append(ies134_cmd(e) + (f"     # {pz}" if pz else ""))
        else:
            L.append("# 入口见 REPORT_IES134.md")
        L.append("```")
        if len(steps) == 1 and drivers.get(steps[0][0]):
            L.append(f"`{steps[0][0]}` 是 REPORT_IES134.md 写明的复现脚本，它按顺序运行 "
                     + " → ".join(f"`{x}`" for x in drivers[steps[0][0]]) + "，生成包内的 `ies134/ies134_results.json`；"
                     "请直接运行它，不要单独挑其中一步。")
        if len(steps) > 1:
            L.append("包内的 `ies134/ies134_results.json` 由上面的命令按顺序生成（顺序取自 REPORT_IES134.md 的复现说明"
                     + ("；最后一步是之后补充的标准工况集，读取并扩充前面写出的结果" if "suite" in steps[-1][0].lower() else "")
                     + "）；只运行第一步得到的结果文件不完整或与包内不同。")
        elif not steps and others:
            L.append("REPORT_IES134.md 没有写明运行命令。上面列出全部入口脚本及其用途（被其他脚本导入的模块不单独运行），"
                     "顺序由打包程序按脚本间的文件读写推定：写出某文件的脚本排在读取它的脚本之前，汇总 / 报告 / 作图脚本"
                     "（finalize、report、figures 等）排在最后，其余按脚本在 IES134 报告中出现的顺序；包内的 "
                     "`ies134_results.json` 由标“写入 ies134_results.json”的脚本生成。该顺序是推定的，若某步报缺少中间文件，"
                     "请先运行写出该文件的脚本。")
        if steps and others:
            L.append("其他入口脚本（不参与生成包内结果，可能依赖未随包分发的中间结果，按需运行）："
                     + "；".join(f"`{e}`" + (f"（{pz}" + ("；需要论文全文 paper.md" if needs_paper(e) else "") + "）"
                                             if pz or needs_paper(e) else "") for e, pz in others[:6]) + "。")
        if paper_steps or readers:
            listed = {e for _w, e in paper_steps}
            extra = [e for e in readers if e not in listed and not any(e in drivers.get(x, []) for x in listed)
                     and not e.startswith("method/")]
            places = sorted({readers[x] for _w, e in paper_steps for x in needs_paper(e)} |
                            {readers[e] for e in extra})
            def who(w, e):
                inner = [x for x in needs_paper(e) if x != e]
                return f"{w}（`{e}`" + ("，其中的 " + "、".join(f"`{x}`" for x in inner) if inner else "") + "）"
            L.append("注意：" + ("、".join(who(w, e) for w, e in paper_steps) if paper_steps else "")
                     + (("；另有脚本 " if paper_steps else "脚本 ") + "、".join(f"`{e}`" for e in extra[:6]) + " "
                        if extra else "")
                     + "运行时读取论文全文（例如计算其 SHA-256 记入结果的来源信息），而论文全文因版权原因未随包分发；"
                     "请自行取得论文，转成 Markdown 放到 " + "、".join(f"`{x}`" for x in places)
                     + "，否则该步会报错（若只缺这一项，也可删去代码中对 paper.md 的读取）。")
        if with_data:
            L.append(f"IES134 数据来自 {IES134_CITE_ZH}；随平台资料包提供，供学术研究使用，使用时请引用该文。")
            if info.get("has_use_script"):
                L.append("可选：若要改用你本地的另一份 IES134 kit（例如更新的数据），运行 "
                         "`IES134_KIT_DIR=/path/to/ies134_kit python ies134/use_ies134_data.py --replace`"
                         "（默认建符号链接，加 `--copy` 改为复制），它只替换包内对应的数据文件。")
        else:
            L.append("本包构建时未包含 IES134 原始数据（`kit/case_ies134_abc1.json`、`kit/conditions/`、`kit/reference/`、"
                     "场景数据以及本篇改动后的 IES134 算例 JSON）。已有 IES134 数据的用户：把 `IES134_KIT_DIR` 指向本地的 "
                     "IES134 kit 目录（含 case_ies134_abc1.json、conditions/、reference/），再运行：")
            L.append("```bash")
            L.append("export IES134_KIT_DIR=/path/to/ies134_kit")
            L.append("python ies134/use_ies134_data.py      # 把缺失的数据链接（或 --copy 复制）到 ies134/kit/")
            L.append("```")
            if info.get("ies134_modified_cases"):
                L.append("本篇改动后的 IES134 算例（" + "、".join(f"`{c}`" for c in info["ies134_modified_cases"][:6])
                         + "）同样未包含；改动方法写在 `ies134/ADAPTATION.md`，可据此由原始算例重新生成。")
            L.append(f"IES134 数据出处：{IES134_CITE_ZH}。")
    L.append("")
    L.append("## 未包含的文件")
    L.append("按平台的打包规则，论文全文与出版社图片、作者代码与补充材料、智能体运行日志与提示词、平台封存的目标文件"
             "（targets.json 等）、中间运行数据、缓存和密钥一律不打包。注意：`repro/score.json` 含评分所用的论文已发表目标值"
             "（ref 字段，复现时对智能体隐藏）和校核剔除目标的原因（其中可能引用论文数值）；这些都是论文公开发表的结果。"
             "另有以下文件被单独剔除：")
    L.append(_md_list(info.get("omitted") or []))
    L.append("")
    L.append("## English")
    en_leak = (" Result-leak check of the redacted paper text: " + "; ".join(le) + ".") if le else ""
    en_status = (f" repro/results.json says status '{st}': that is the agent's own assessment of the whole paper; the "
                 "platform verdict scores only the checked numeric targets (score.json)."
                 if st and st.lower() not in STATUS_OK and verdict in ("reproduced", "partial")
                 and not (verdict == "partial" and st.lower() == "partial") else "")
    L.append(f"Download package of the Paper-to-Engineering reproduction of: {cite_line(meta)}. "
             "**This is the platform's own reproduction code, not the authors' source code.** "
             f"Verdict: {verdict} (passing level: {TIER_EN.get(best.get('tier'), best.get('tier') or '-')}, {score} numeric targets within tolerance, "
             f"best round {best.get('tag') or '-'}"
             + (f"; {len(info.get('audit_excluded') or [])} of {info.get('n_target_rows')} candidate targets were removed "
                "from scoring by an independent check, see score.json" if info.get("audit_excluded") else "")
             + "). repro/score.json contains the paper's published target values used for scoring (hidden from the agent "
             f"during the run).{en_leak}{en_status} Python >= 3.11; `pip install -r requirements.txt` "
             f"(only PyPI packages are listed). Run `cd repro && python {entry or 'code/run.py'}`; it rewrites "
             "results.json, figures/ and report files such as REPORT.md, so MANIFEST.sha256 checks differ after a rerun. "
             + (("The migration to the engineering model library (the IES134 electricity-gas-heat-cooling system) is in `ies134/`; to regenerate ies134/ies134_results.json run, in order, in ies134/: "
                 + "; ".join(f"`{ies134_cmd(e, env)}`" for e, env in info.get("ies134_steps") or []) + ". "
                 if info.get("ies134_steps") else
                 "The migration to the engineering model library (the IES134 electricity-gas-heat-cooling system) is in `ies134/` (`cd ies134 && PYTHONPATH=kit python <entry>`). ")
                if info.get("has_ies134") else "")
             + (f"The IES134 data is included (no IES134_KIT_DIR needed); it is from {IES134_CITE_EN}, provided with the "
                "platform packages for academic research; cite that paper when you use it. "
                if info.get("has_ies134") and with_data else "")
             + ("The raw IES134 data is not included in this build; set IES134_KIT_DIR to a local IES134 kit and run "
                "`python ies134/use_ies134_data.py`. " if info.get("has_ies134") and not with_data else "")
             + ("Some scripts read the paper full text (paper/paper.md) or supplied files (paper/supplied/), which are "
                "not included; see the notes above. " if info.get("needs_paper_text") or info.get("needs_supplied")
                or info.get("ies134_paper_readers") else "")
             + "Platform code, reports and figures: Apache-2.0 (LICENSE); third-party material and paper-derived "
             "inputs: see NOTICE. The paper itself, publisher figures and author code are not included.")
    L.append("")
    return "\n".join(L)


def _stdcase_notice(info: dict, files: dict):
    L = []
    std = info.get("stdcases") or []
    for sc in std:
        L.append(f"- {sc['shipped']} ({sc.get('id')}): {sc.get('licence')}"
                 + (f"; source {sc['source']}" if sc.get("source") else ""))
    if any("matpower" in (str(sc.get("licence")) + str(sc.get("id"))).lower() for sc in std):
        lic = sorted(r for r in files if PurePosixPath(r).name.upper().startswith("LICENSE.MATPOWER"))
        L.append("- MATPOWER (https://matpower.org) case files above: BSD-3-Clause (the MATPOWER licence"
                 + (", shipped as " + ", ".join(lic) if lic else "") + "); each case file cites its original source in "
                 "its header.")
    return L


def paper_notice(cfg: dict, info: dict, files=None) -> str:
    meta = cfg.get("meta") or {}
    files = files or {}
    L = [f"Paper-to-Engineering reproduction package {cfg['key']} (platform reproduction, not the authors' source code)",
         "Copyright 2026 the Paper-to-Engineering contributors (孙秋野课题组).",
         "",
         "Platform code, reports, assumptions, scores and generated figures: Apache License 2.0 (see LICENSE).",
         f"Reproduced paper: {cite_line(meta)}. The paper itself is not included.",
         "",
         "Not covered by Apache-2.0, kept under their own terms:"]
    derived = info.get("paper_inputs") or []
    doi = f" (doi:{meta['doi']})" if meta.get("doi") else ""
    if derived:
        L.append("- Inputs the platform extracted from the text of the paper above" + doi + " (blind input files with "
                 "the paper's tables and parameters, results removed); they are not the authors' data files:")
        L += [f"    {p}" for p in derived[:40]]
        if len(derived) > 40:
            L.append(f"    ... ({len(derived)} files)")
    pdata = info.get("platform_data") or []
    if pdata:
        L.append("- Other data files of the platform's reproduction that its code does not write (tables the agent entered "
                 "from the paper" + doi + ", values worked out while implementing the method, or results kept from its "
                 "earlier runs); none of them is or transcribes a supplied author data file:")
        L += [f"    {p}" for p in pdata[:40]]
        if len(pdata) > 40:
            L.append(f"    ... ({len(pdata)} files)")
    by_ds = {}
    for d in info.get("dataset_derived") or []:
        by_ds.setdefault(d["dataset"]["instance"], (d["dataset"], []))[1].append(d)
    for inst, (ds, items) in sorted(by_ds.items()):
        L.append(f"- Data converted or transcribed by the platform from the public data set {inst} (supplied with the "
                 f"paper as {', '.join(sorted({'paper/supplied/' + x['source'] for x in items})[:3])}, not included): "
                 f"{ds['credit']}. Licence: {ds['licence']}. The platform changed the format (and units where noted in "
                 "the code); these files are not paper-derived inputs and not covered by Apache-2.0:")
        L += [f"    {x['path']}" for x in items[:40]]
        if len(items) > 40:
            L.append(f"    ... ({len(items)} files)")
    for al in info.get("author_licences") or []:
        L.append(f"- Author code in {al['path'].rsplit('/', 1)[0]}/ : from {al['source']}, under its own permissive "
                 f"licence ({al['path']}).")
    L += _stdcase_notice(info, files)
    for ld in info.get("stdcases_loader") or []:
        L.append(f"- {ld}: the platform's standard-case loader (platform code, Apache License 2.0); the INDEX.json next "
                 "to it lists the source and licence of each shipped standard case.")
    if info.get("has_ies134"):
        L.append("- ies134/kit/iescore/ : the iescore engine, Apache License 2.0 (ies134/kit/iescore_LICENSE, "
                 "ies134/kit/iescore_NOTICE).")
        if info.get("ies134_data_shipped"):
            L.append(f"- IES134 data (ies134/kit/case_ies134_abc1.json, conditions/, reference/, the scenario and "
                     "baseline data used, and the modified IES134 case files of this paper): from "
                     f"{IES134_CITE_EN}. Provided with the Paper-to-Engineering platform packages for academic research; "
                     "cite that paper when you use it.")
            L.append(f"  IES134 数据来自 {IES134_CITE_ZH}；随平台资料包提供，供学术研究使用，使用时请引用该文。")
        else:
            L.append(f"- IES134 system: {IES134_CITE_EN}. The IES134 results, adaptation records and figures in "
                     "ies134/ were computed on that system; the IES134 data files are not included in this build "
                     "(see README.md).")
    L.append("")
    return "\n".join(L)


USE_IES134_DATA = r'''"""把 IES134 数据接入本包 ies134/kit/（可选）。

    export IES134_KIT_DIR=/path/to/ies134_kit        # 含 case_ies134_abc1.json、conditions/、reference/ 的目录
    python ies134/use_ies134_data.py [--copy] [--replace]

默认建符号链接，--copy 改为复制。包里没有的数据文件被接入；包里已有的文件保留，加 --replace 时改用
IES134_KIT_DIR 中的同名文件（只替换文件，不删除包里的代码）。
Links (or copies) the IES134 data files from IES134_KIT_DIR into ies134/kit/: missing files are added; files the
package already has are kept, or replaced by the local kit's files with --replace.
"""
import os
import shutil
import sys
from pathlib import Path

ITEMS = __ITEMS__
KIT = Path(__file__).resolve().parent / "kit"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    src = Path(os.environ.get("IES134_KIT_DIR") or (args[0] if args else "")).expanduser()
    if not str(src) or not (src / "case_ies134_abc1.json").is_file():
        sys.exit("请把 IES134_KIT_DIR 设为含 case_ies134_abc1.json 的 IES134 kit 目录 / set IES134_KIT_DIR")
    copy = "--copy" in sys.argv
    replace = "--replace" in sys.argv
    done, missing = [], []

    def link(s, d):
        d.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            (shutil.copytree if s.is_dir() else shutil.copy2)(s, d)
        else:
            os.symlink(s.resolve(), d)
        done.append(d.relative_to(KIT).as_posix())

    def put(s, d):
        if d.is_symlink():                       # a link from an earlier run (or a dangling one)
            if replace or not d.exists():
                d.unlink()
                link(s, d)
            return
        if d.is_dir() and s.is_dir():            # a folder the package has: merge file by file
            for c in sorted(s.iterdir()):
                put(c, d / c.name)
            return
        if d.exists():
            if replace and d.is_file() and s.is_file():
                d.unlink()
                link(s, d)
            return
        link(s, d)

    for rel in ITEMS:
        if not (src / rel).exists():
            missing.append(rel)
            continue
        put(src / rel, KIT / rel)
    print(("copied " if copy else "linked ") + str(len(done)) + " item(s) into ies134/kit/")
    if missing:
        print("IES134_KIT_DIR 中没有：" + ", ".join(missing))


if __name__ == "__main__":
    main()
'''


# =================================================================================================================
# paper packages
# =================================================================================================================
def ws_norm(t: str) -> str:
    """Text with every whitespace character removed (for the author-content containment check)."""
    return re.sub(r"\s+", "", t)


def _text_of(name: str, data: bytes):
    if not (is_text_name(name) or PurePosixPath(name).suffix.lower() in CODE_EXT | {".c", ".h", ".cpp", ".f", ".f90",
                                                                               ".gms", ".mod", ".dat", ".raw"}):
        return None
    if b"\x00" in data[:4096]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def author_contents(supplied_files):
    """supplied_files: iterable of (role, relpath, licence, name, bytes).  -> [(whitespace-free text, role, relpath,
    licence)] of the author_code / mixed_* text files long enough for the containment check (licence and notice
    texts are standard texts, not author content)."""
    out = []
    for role, rel, lic, name, data in supplied_files:
        if not AUTHOR_CONTENT_ROLE.match(role or "") or LICENCE_NAME.match(name) or len(data) > MAX_FILE:
            continue
        t = _text_of(name, data)
        if t is None:
            continue
        n = ws_norm(t)
        if len(n) >= AUTHOR_CONTENT_MIN:
            out.append((n, role, rel, lic))
    return out


def contained_author_files(name: str, data: bytes, contents):
    """[supplied relpath] of the author files whose whitespace-free content occurs inside this (text) file and whose
    licence is not recorded as permissive."""
    if not contents:
        return []
    t = _text_of(name, data)
    if t is None:
        return []
    n = ws_norm(t)
    return [rel for (body, _role, rel, lic) in contents if not (lic and PERMISSIVE.search(lic)) and body in n]


def _supplied_index(pdir: Path, sealed_dir=None, with_contents=False):
    """{sha256: (role, relpath, licence or None)} of every supplied file the paper could have copied; with
    with_contents also the author_contents() list."""
    out = {}
    lic = {}
    texts = []
    for man in (pdir / "work" / "paper" / "supplied" / "MANIFEST.json", pdir / "src" / "supplied" / "MANIFEST.json"):
        m = jload(man, {}) or {}
        for f in m.get("files") or []:
            if isinstance(f, dict) and f.get("path") and (f.get("licence") or f.get("license")):
                lic[f["path"]] = f.get("licence") or f.get("license")
    bases = [pdir / "work" / "paper" / "supplied", pdir / "src" / "supplied"]
    if sealed_dir:
        bases.append(Path(sealed_dir))
    for base in bases:
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base, followlinks=False):
            for fn in files:
                if fn in ("MANIFEST.json", "SEALED.txt"):
                    continue
                p = Path(root) / fn
                try:
                    if p.is_symlink() or p.stat().st_size > 200 * 1024 * 1024:
                        continue
                    small = p.stat().st_size <= 20 * 1024 * 1024
                    data = p.read_bytes() if small else b""
                    if small and not data.strip():          # empty / blank files match any empty file by chance
                        continue
                    h = sha256_file(p)
                    nh = norm_hash(fn, data) if small else None
                except OSError:
                    continue
                rel = p.relative_to(base).as_posix()
                role = rel.split("/", 1)[0]
                l = next((v for k, v in lic.items() if rel.startswith(k)), None)
                out.setdefault(h, (role, rel, l))
                if nh:
                    out.setdefault(nh, (role, rel, l))
                if with_contents and small and len(data) <= MAX_FILE and AUTHOR_CONTENT_ROLE.match(role):
                    texts.append((role, rel, l, fn, data))
    if not with_contents:
        return out
    seen, contents = set(), []
    for c in author_contents(texts):
        if c[0] not in seen:          # the same file in work/paper/supplied and the sealed copy
            seen.add(c[0])
            contents.append(c)
    return out, contents


# ---- modified author code, third-party headers, transcriptions of supplied data ------------------------------------
NUM_RX = re.compile(r"(?<![\w.])[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?(?![\w])")
DATA_TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".dat", ".yaml", ".yml", ".xml"}
XML_DATA_EXT = {".net", ".scn", ".cs"}     # GasLib network / scenario / compressor-station XML files
SUPPLIED_DATA_EXT = DATA_TEXT_EXT | XML_DATA_EXT | {".xlsx", ".xlsm", ".xls", ".m", ".py", ".jl", ".gms", ".inc", ".raw",
                                                    ".prn"}
# reports and results the platform wrote: they cite their sources, they are not input transcriptions
NOT_TRANSCRIPT = re.compile(r"(?i)^(?:report|assumptions|adaptation|scenarios|readme|notes?|portability)(?:[_-].*)?\.md$|"
                            r"^(?:results|score|ies134_results|diagnostics|requirements)\.(?:json|txt)$")
SUPPLIED_REF = re.compile(r"(?<![\w-])supplied/[\w./-]*[\w-]")
GENERIC_NAME = re.compile(r"(?i)^(?:readme|licen[cs]e|copying|notice|manifest|changelog|requirements|setup|index|data|"
                          r"main|run|config|settings)(?:\.\w+)?$")
TRANSCRIPT_MIN = 40          # numbers of a shipped data file that come from a supplied file and not from the paper text
TRANSCRIPT_FRAC = 0.3


PREC_MAX = 8


def sig_numbers(text: str, cap=400000, multi=False):
    """The 'informative' numbers of a text as 'p:value' keys at the token's own precision p (significant digits as
    written, at most 8): decimals with at least 3 significant digits and integers >= 10000 (indices, counts, years and
    round values match by chance).  multi: also every coarser precision down to 3, so that a value written with more
    digits matches a rounded transcription of it (used for supplied files and the paper text)."""
    out = set()
    for m in NUM_RX.finditer(text):
        tok = m.group(0)
        try:
            x = abs(float(tok))
        except ValueError:
            continue
        if not x or x != x or x == float("inf"):
            continue
        integer = not re.search(r"[.eE]", tok)
        if integer and x < 10000:
            continue
        digits = re.sub(r"[^0-9]", "", re.split(r"[eE]", tok)[0]).lstrip("0")
        p = min(len(digits.rstrip("0")) if integer else len(digits), PREC_MAX)
        if p < 3:
            continue
        for q in (range(3, p + 1) if multi else (p,)):
            out.add(f"{q}:{x:.{q}g}")
        if len(out) >= cap:
            break
    return out


def _chance(keys, numset_sizes):
    """Expected fraction of the keys that a supplied set with numset_sizes[p] values at precision p hits by chance."""
    if not keys:
        return 0.0
    tot = 0.0
    for k in keys:
        p = int(k.split(":", 1)[0])
        tot += min(1.0, numset_sizes.get(p, 0) / (9 * 10 ** (p - 1) * 12))     # ~12 decades of magnitude in use
    return tot / len(keys)


def _sheet_text(data: bytes) -> str:
    """Cell values and shared strings of an .xlsx / .xlsm workbook (stdlib only); '' when it cannot be read."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return ""
    parts = []
    for n in z.namelist():
        if re.match(r"xl/(?:worksheets/[^/]+|sharedStrings)\.xml$", n):
            try:
                x = z.read(n).decode("utf-8", "ignore")
            except Exception:
                continue
            parts += re.findall(r"<v>([^<]*)</v>", x) + re.findall(r"<t[^>]*>([^<]*)</t>", x)
    return "\n".join(parts)


def numbers_of(name: str, data: bytes, multi=True):
    suf = PurePosixPath(name).suffix.lower()
    if suf in (".xlsx", ".xlsm"):
        return sig_numbers(_sheet_text(data), multi=multi)
    if suf in XML_DATA_EXT:
        return sig_numbers(data.decode("utf-8", "ignore"), multi=multi) if b"\x00" not in data[:4096] else set()
    t = _text_of(name, data)
    return sig_numbers(t, multi=multi) if t is not None else set()


def ident_norm(line: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w@.<>()©,-]+", " ", line.lower())).strip(" ,.-")


def header_idents(text: str, nlines=80):
    """Normalised copyright / author identity lines of the first lines of a file."""
    out = set()
    for ln in text.splitlines()[:nlines]:
        if IDENT_LINE.search(ln):
            n = ident_norm(ln)
            if len(n) >= 12:
                out.add(n)
    return out


HEAD_COPYRIGHT = re.compile(r"(?im)^\s*(?:%+|#+|//+|/?\*+|--|;+|!)?\s*(?:copyright\b\s*(?:\(c\)|©)?\s*(?:19|20)\d\d|"
                            r"(?:\(c\)|©)\s*(?:19|20)\d\d)")


def third_party_header(text: str) -> bool:
    """A 'Copyright (C) 2021, Holder' comment line at the top of a file whose holder is not the platform and whose
    header carries no permissive licence text (such a file keeps its own terms)."""
    lines = text.splitlines()
    for line in lines[:40]:
        if HEAD_COPYRIGHT.match(line) and not PLATFORM_HOLDER.search(line):
            return not LICENCE_TEXT.search("\n".join(lines[:80]))
    return False


def supplied_facts(pdir: Path, sealed_dir=None, std_hashes=(), std_entries=None):
    """What the paper's supplied files look like, for the author-code and transcription checks:
    {ident: {identity line: (relpath, licence)}, names: {lower basename: (relpath, licence)} of data-like files,
     numsets: [(relpath, licence, numbers)], author_roots: [(manifest path, licence)] of author_code / mixed_* items,
     licence_files: {top relpath: Path of its LICENSE file}, std_numsets: [(relpath, std entry, numbers, sizes)] of the
     supplied files that are public standard cases, std_files: {relpath: std entry}}.  Public standard cases (stdcases
     hashes) are not author files: they only go to std_numsets / std_files (std_entries: {sha256: INDEX entry})."""
    lic, roots = {}, []
    for man in (pdir / "work" / "paper" / "supplied" / "MANIFEST.json", pdir / "src" / "supplied" / "MANIFEST.json"):
        m = jload(man, {}) or {}
        for f in m.get("files") or []:
            if not isinstance(f, dict) or not f.get("path"):
                continue
            l = f.get("licence") or f.get("license")
            if l:
                lic[f["path"]] = l
            if AUTHOR_CONTENT_ROLE.match(str(f.get("role") or f["path"].split("/", 1)[0])) and \
                    f["path"] not in [r for r, _ in roots]:
                roots.append((f["path"], l))
    facts = {"ident": {}, "names": {}, "numsets": [], "author_roots": roots, "licence_files": {}, "std_numsets": [],
             "std_files": {}}
    bases = [pdir / "work" / "paper" / "supplied", pdir / "src" / "supplied"]
    if sealed_dir:
        bases.append(Path(sealed_dir))
    seen = set()
    for base in bases:
        if not base.is_dir():
            continue
        for root, _dirs, fns in os.walk(base, followlinks=False):
            for fn in fns:
                if fn in ("MANIFEST.json", "SEALED.txt"):
                    continue
                p = Path(root) / fn
                try:
                    if p.is_symlink() or p.stat().st_size > 20 * 1024 * 1024:
                        continue
                    data = p.read_bytes()
                except OSError:
                    continue
                rel = p.relative_to(base).as_posix()
                h = sha256(data)
                if h in seen:
                    continue
                seen.add(h)
                if h in std_hashes:
                    ent = (std_entries or {}).get(h)
                    if ent and ent.get("licence"):
                        facts["std_files"][rel] = ent
                        if p.suffix.lower() in SUPPLIED_DATA_EXT:
                            nums = numbers_of(fn, data)
                            if len(nums) >= TRANSCRIPT_MIN:
                                sizes = {}
                                for k in nums:
                                    q = int(k.split(":", 1)[0])
                                    sizes[q] = sizes.get(q, 0) + 1
                                facts["std_numsets"].append((rel, ent, nums, sizes))
                    continue
                l = next((v for k, v in lic.items() if rel.startswith(k)), None)
                suf = p.suffix.lower()
                if LICENCE_NAME.match(fn):
                    top = next((k for k, _ in roots if rel.startswith(k + "/")), None)
                    if top and top not in facts["licence_files"]:
                        facts["licence_files"][top] = p
                    continue
                t = _text_of(fn, data) if suf in HEADER_EXT | DATA_TEXT_EXT else None
                if suf in XML_DATA_EXT and len(fn) >= 5:
                    facts["names"].setdefault(fn.lower(), (rel, l))
                if t is not None and suf in HEADER_EXT:
                    for idl in header_idents(t):
                        facts["ident"].setdefault(idl, (rel, l))
                if suf in SUPPLIED_DATA_EXT:
                    if suf not in CODE_EXT and len(fn) >= 5 and not GENERIC_NAME.match(fn):
                        facts["names"].setdefault(fn.lower(), (rel, l))
                    nums = numbers_of(fn, data)
                    if len(nums) >= TRANSCRIPT_MIN:
                        sizes = {}
                        for k in nums:
                            q = int(k.split(":", 1)[0])
                            sizes[q] = sizes.get(q, 0) + 1
                        facts["numsets"].append((rel, l, nums, sizes))
    return facts


def paper_text_numbers(pdir: Path):
    nums = set()
    for p in (pdir / "work" / "paper" / "paper.md", pdir / "src" / "paper.md"):
        try:
            if p.is_file() and not p.is_symlink():
                nums |= sig_numbers(p.read_text(encoding="utf-8", errors="ignore"), multi=True)
        except OSError:
            pass
    return nums


def transcription_source(name: str, text: str, facts: dict, paper_nums: set):
    """(supplied relpath, licence) when a data text file is a transcription of a supplied file: it names supplied/
    paths or supplied data files and holds numbers, or most of its informative numbers come from one supplied file
    and not from the paper text.  None otherwise."""
    if NOT_TRANSCRIPT.match(name) or LICENCE_NAME.match(name):
        return None
    nums = sig_numbers(text)
    if len(nums) >= 20:
        m = SUPPLIED_REF.search(text)
        if m:
            ref = m.group(0)[len("supplied/"):]
            hit = next(((r, l) for (r, l, _n, _s) in facts["numsets"] if r == ref or r.startswith(ref.rstrip("/") + "/")),
                       None) or next((v for k, v in facts["names"].items() if v[0] == ref), None)
            return hit or (ref, None)
        names = facts["names"]
        if names:
            low = text.lower()
            for k, v in names.items():
                if k in low and re.search(r"(?<![\w.-])" + re.escape(k) + r"(?![\w-])", low):
                    return v
    own = nums - paper_nums
    if len(own) < TRANSCRIPT_MIN:
        return None
    best = None
    for rel, l, sn, sizes in facts["numsets"]:
        k = len(own & sn)
        # well above what a dense supplied table hits by chance at these precisions
        if k >= TRANSCRIPT_MIN and k >= TRANSCRIPT_FRAC * len(nums) and k >= 3 * _chance(own, sizes) * len(own) \
                and (best is None or k > best[0]):
            best = (k, rel, l)
    return (best[1], best[2]) if best else None


# public data sets that papers' supplied folders carry, with the licence their publishers give (the supplied MANIFEST
# often records none): a file the platform transcribes or converts from one ships with this attribution in NOTICE
KNOWN_DATASETS = (
    {"rx": re.compile(r"(?i)(?<![a-z])gaslib(?:[-_]?(\d+))?"), "name": "GasLib",
     "licence": "CC BY 3.0 (Creative Commons Attribution 3.0 Unported)",
     "credit": "GasLib - A Library of Gas Network Instances (M. Schmidt, D. Assmann, R. Burlacu, et al., Data 2(4):40, "
               "2017, doi:10.3390/data2040040), https://gaslib.zib.de",
     "url": "https://gaslib.zib.de"},
    {"rx": re.compile(r"(?i)(?<![a-z])pglib[-_]opf"), "name": "PGLib-OPF",
     "licence": "CC BY 4.0 (Creative Commons Attribution 4.0 International)",
     "credit": "PGLib-OPF, the IEEE PES Power Grid Library - Optimal Power Flow, https://github.com/power-grid-lib/pglib-opf",
     "url": "https://github.com/power-grid-lib/pglib-opf"},
)


def known_dataset(rel: str):
    """The KNOWN_DATASETS entry (with 'instance', e.g. 'GasLib-40') a supplied path belongs to, else None."""
    for d in KNOWN_DATASETS:
        m = d["rx"].search(rel or "")
        if m:
            inst = d["name"] + (f"-{m.group(1)}" if m.groups() and m.group(1) else "")
            return {**{k: v for k, v in d.items() if k != "rx"}, "instance": inst}
    return None


# string literals of code that name the supplied folder: 'paper/supplied/case_data', ROOT / 'paper' / 'supplied' / 'x',
# Path('paper/supplied/a.xlsx'), 'supplied/...'
def _literal_chains(line: str):
    """Runs of string literals joined by '/' (pathlib) or '+' on one code line, as path strings:
    ROOT / 'paper' / 'supplied' / 'x.csv' -> 'paper/supplied/x.csv'; a .glob('*.xlsx') / .rglob(...) right after the
    run is appended (paper/supplied/**/*.xlsx)."""
    out, cur, last_end = [], [], None
    for m in re.finditer(r"""[rRbBfFuU]{0,2}(['"])([^'"\n]*?)\1""", line):
        lit = m.group(2)
        if re.search(r"\s", lit):
            if cur:
                out.append("/".join(cur))
            cur, last_end = [], None
            continue
        gap = line[last_end:m.start()] if last_end is not None else None
        if cur and gap is not None and re.fullmatch(r"\s*[/+]\s*", gap):
            cur.append(lit.strip("/"))
        elif cur and gap is not None and re.fullmatch(r"\s*\)?\s*\.(r?)glob\(\s*", gap):
            cur.append(("**/" if gap.rstrip().endswith("rglob(") else "") + lit.strip("/"))
        else:
            if cur:
                out.append("/".join(cur))
            cur = [lit.strip("/")] if lit else []
        last_end = m.end()
    if cur:
        out.append("/".join(cur))
    return [re.sub(r"/{2,}", "/", x) for x in out if x]


SUPPLIED_SEG = re.compile(r"(?:^|/)supplied(?:/|$)")


def supplied_refs(files: dict):
    """[{path, parts, datasets}] of the supplied-folder paths the package's code reads (paper/supplied/<...>; parts:
    the package parts, 'repro' / 'ies134', whose code names it; datasets: KNOWN_DATASETS instances named in those
    paths).  A variable assigned such a path (P = ROOT / 'paper/supplied/case_data') extends to P / 'x.net'.  Comments
    and prose strings (with blanks) do not count."""
    found = {}

    def add(path, part):
        e = found.setdefault(path, {"parts": set(), "datasets": {}})
        e["parts"].add(part)
        ds = known_dataset(path)
        if ds:
            e["datasets"][ds["instance"]] = ds
    for r, b in files.items():
        if PurePosixPath(r).suffix not in CODE_EXT or r.startswith("ies134/kit/") or "/stdcases/" in "/" + r:
            continue
        part = r.split("/", 1)[0]
        lines = [ln.split("#", 1)[0] if r.endswith(".py") else ln.split("%", 1)[0]
                 for ln in b.decode("utf-8", "ignore").splitlines()]
        var = {}
        for code in lines:
            if "supplied" not in code:
                continue
            for c in _literal_chains(code):
                m = SUPPLIED_SEG.search(c)
                if not m:
                    continue
                tail = re.sub(r"\*{2,}(?!/)", "*", re.sub(r"\{[^}]*\}", "*", c[m.end():].strip("/")))
                path = "paper/supplied/" + tail if tail else "paper/supplied/"
                add(path, part)
                a = re.match(r"\s*([A-Za-z_]\w*)\s*=[^=]", code)
                if a:
                    var[a.group(1)] = path
        for code in lines:
            for v, base in var.items():
                for m in re.finditer(r"(?<![\w.])" + re.escape(v) + r"\s*/\s*" + r"""[rRbBfFuU]{0,2}(['"])([^'"\s]+)\1""", code):
                    add(base.rstrip("/") + "/" + re.sub(r"\{[^}]*\}", "*", m.group(2).strip("/")), part)
    # one line per folder the user has to provide: a path below another listed path (other than the bare
    # paper/supplied/) is merged into it
    keys = sorted(found)
    out = []
    for k in keys:
        anc = next((a for a in keys if a != k and a != "paper/supplied/" and k.startswith(a.rstrip("/") + "/")), None)
        if anc:
            found[anc]["parts"] |= found[k]["parts"]
            found[anc]["datasets"].update(found[k]["datasets"])
            continue
        out.append(k)
    if len(out) > 1 and "paper/supplied/" in out:
        out.remove("paper/supplied/")
    return [{"path": k, "parts": sorted(found[k]["parts"]), "datasets": list(found[k]["datasets"].values())}
            for k in out]


PAPER_MD_SEG = re.compile(r"(?:^|/)paper/paper\.md$|^paper\.md$")
READ_NEAR = re.compile(r"read_text|read_bytes|open\(|\.read\(|hashlib|sha256|exists\(|is_file\(")


def reads_paper_text(src: str) -> bool:
    """The code opens the paper full text (ROOT / 'paper/paper.md', ROOT / 'paper' / 'paper.md', a variable holding
    it): a read call on the same line or within 3 lines of the literal (a list of files hashed in a comprehension), or
    on a line using a variable assigned to it.  A bare mention (a provenance field file='paper/paper.md') does not
    count."""
    lines = src.splitlines()
    var = set()
    for i, ln in enumerate(lines):
        code = ln.split("#", 1)[0]
        if "paper" not in code:
            continue
        if not any(PAPER_MD_SEG.search(c) for c in _literal_chains(code)):
            continue
        a = re.match(r"\s*([A-Za-z_]\w*)\s*=[^=]", code)
        if a and not READ_NEAR.search(code[a.end():]):
            var.add(a.group(1))
            continue
        if any(READ_NEAR.search(lines[j].split("#", 1)[0]) for j in range(max(0, i - 3), min(len(lines), i + 4))):
            return True
    for ln in lines:
        code = ln.split("#", 1)[0]
        for v in var:
            if re.search(r"(?<![\w.])" + re.escape(v) + r"(?![\w])", code) and READ_NEAR.search(code) and not \
                    re.match(r"\s*" + re.escape(v) + r"\s*=[^=]", code):
                return True
    return False


def paper_text_readers(files: dict, prefix: str):
    """{script rel (below prefix): package path of the paper.md it opens} for the code of one package part
    (prefix 'ies134/'), counting the local modules a script imports (one level deep)."""
    py = {r[len(prefix):]: b.decode("utf-8", "ignore") for r, b in files.items() if r.startswith(prefix)
          and r.endswith(".py") and not r.startswith(prefix + "kit/")}
    by_stem = {}
    for e in py:
        by_stem.setdefault(PurePosixPath(e).stem, []).append(e)
    direct = {e for e, src in py.items() if reads_paper_text(src)}

    def root_of(e, depth=0):
        """Folder (package path) the script's ROOT points to: Path(__file__).resolve().parents[n] / .parent..., or the
        ROOT of the local module it takes ROOT from; else the part's top folder."""
        src = py.get(e, "")
        m = re.search(r"\bROOT\s*=\s*Path\(__file__\)(?:\.resolve\(\)|\.absolute\(\))?\.(parents\[(\d)\]|parent(?:\.parent)*)", src)
        if m:
            up = int(m.group(2)) + 1 if m.group(2) else m.group(1).count("parent")
            parts = PurePosixPath(prefix + e).parts[:-1]
            return "/".join(parts[:max(0, len(parts) - up + 1)]) + "/" if len(parts) - up + 1 > 0 else ""
        m = re.search(r"(?m)^\s*from\s+(\w+)\s+import\s+[^\n]*\bROOT\b|\bROOT\s*=\s*(\w+)\.ROOT\b", src)
        if m and depth < 3:
            mod = m.group(1) or m.group(2)
            alias = {y: x for x, y in re.findall(r"(?m)^\s*import\s+(\w+)\s+as\s+(\w+)", src)}
            mod = alias.get(mod, mod)
            cand = sorted(by_stem.get(mod, []), key=lambda x: (PurePosixPath(x).parent != PurePosixPath(e).parent,
                                                   x.startswith("method/"), x.count("/"), x))
            if cand:
                return root_of(cand[0], depth + 1)
        return prefix
    out = {}
    for e, src in py.items():
        hit = e if e in direct else None
        if not hit:
            for m in imports_of(src):
                cand = [x for x in by_stem.get(m, []) if x in direct]
                if cand:
                    hit = sorted(cand, key=lambda x: (PurePosixPath(x).parent != PurePosixPath(e).parent,
                                                   x.startswith("method/"), x.count("/"), x))[0]
                    break
        if hit:
            out[e] = root_of(hit) + "paper/paper.md"
    return out


def _referenced(name: str, text: str) -> bool:
    return bool(re.search(r"[\"'/\\]" + re.escape(name) + r"(?:[\"'/\\]|$)", text, re.M))


def _code_text(files: dict, prefix: str) -> str:
    return "\n".join(b.decode("utf-8", "ignore") for r, b in files.items()
                     if r.startswith(prefix) and PurePosixPath(r).suffix in CODE_EXT)


def _stdcase_registry(sdir: Path):
    """Files of the platform's public standard-case collection (kit/stdcases): {sha256: {id, path, licence, source}}
    for the case files and {sha256: path} for the licence files next to them."""
    by_hash, lic_hash = {}, {}
    idx = jload(sdir / "INDEX.json", {}) if sdir and (sdir / "INDEX.json").is_file() else {}
    for s in (idx or {}).get("systems") or []:
        for f, h in (s.get("files") or {}).items():
            if isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h):
                by_hash[h] = {"id": s.get("id"), "path": f, "licence": s.get("licence"), "source": s.get("source_url")}
    if sdir and sdir.is_dir():
        for root, _dirs, fns in os.walk(sdir, followlinks=False):
            for fn in fns:
                if LICENCE_NAME.match(fn):
                    p = Path(root) / fn
                    try:
                        if not p.is_symlink() and p.stat().st_size <= MAX_FILE:
                            lic_hash[sha256_file(p)] = p.relative_to(sdir).as_posix()
                    except OSError:
                        pass
    return by_hash, lic_hash


STD_IMPORT = re.compile(r"(?m)^[ \t]*(?:import[ \t]+stdcases\b|from[ \t]+stdcases[ \t]+import\b)|"
                        r"import_module\(\s*['\"]stdcases['\"]")
STD_FN_SYSTEM = {"load_belgian": "gas/belgian20", "load_barry": "heat/barry_island"}
STD_SKIP_SHORT = {"common"}
STD_FN_MODS = (("load_belgian", "pandas"), ("load_gaslib", "pandas"), ("to_pandapower", "pandapower"))


STD_NUMBERED = re.compile(r"^(.*?[A-Za-z][-_]?)(\d+)([A-Za-z]*)$")


def _templated_id(short: str, txt: str) -> bool:
    """A numbered standard case loaded through a name template, e.g. f'GasLib-{size}' with the sizes in a literal
    tuple (11, 24, 40, 135), or 'case%d' % n: a quoted string that is the prefix, a placeholder and the suffix, and
    the case number as a bare integer literal of the code."""
    m = STD_NUMBERED.match(short)
    if not m or len(m.group(1)) < 4:
        return False
    pre, num, suf = m.groups()
    # the whole quoted string is the case name: f'GasLib-{size}', 'case%d', 'case' + str(n) (not f'case{n}_out.json')
    tmpl = (r"['\"]" + re.escape(pre) + r"(?:(?:\{[^}\n]*\}|%[ds])" + re.escape(suf) + r"['\"]|['\"]\s*\+\s*str\()")
    if not re.search(tmpl, txt, re.I):
        return False
    return bool(re.search(r"(?<![\w.\-'\"])" + num + r"(?![\w.'\"])", txt))


def code_root(rel: str) -> str:
    """The folder a code file's ROOT points to: the parent of its code/ folder (repro/, ies134/method/, ies134/), else
    its own folder.  The platform's stdcases folder sits at <root>stdcases/."""
    parts = rel.split("/")
    if "code" in parts[:-1]:
        i = parts.index("code")
        return "/".join(parts[:i]) + "/" if i else ""
    return "/".join(parts[:-1]) + "/" if len(parts) > 1 else ""


def _ship_stdcases(files: dict, sdir: Path, take, omit, info: dict):
    """Ship the public standard cases (kit/stdcases) the code uses, at <root>stdcases/ of each code root: the data
    files it names (path, quoted file name or id) and, when it imports the stdcases loader, the loader itself
    (stdcases.py and the modules of that folder it imports), the folder README, a subset INDEX.json and the systems the
    code loads by name (load_matpower('case33bw'), load_feeder('ieee13'), load_gaslib('GasLib-11'), load_belgian(),
    load_barry()), each with the licence files of its folders."""
    info.setdefault("stdcases_loader", [])
    info.setdefault("stdcases_mods", [])
    if not (sdir / "INDEX.json").is_file():
        return
    by_root, uses = {}, set()
    for r, b in files.items():
        if PurePosixPath(r).suffix in CODE_EXT and "/kit/" not in "/" + r and "/stdcases/" not in "/" + r:
            t = b.decode("utf-8", "ignore")
            by_root.setdefault(code_root(r), []).append(t)
            if "stdcases" in t:
                uses.add(code_root(r))
    # every code file of a root that uses stdcases: the case names often sit in run.py, the loader call in model.py
    by_root = {k: v for k, v in by_root.items() if k in uses}
    if not by_root:
        return
    idx = jload(sdir / "INDEX.json", {}) or {}
    systems = idx.get("systems") or []
    for root, texts in sorted(by_root.items()):
        txt = "\n".join(texts)
        loader = bool(STD_IMPORT.search(txt))
        dst0 = f"{root}stdcases/"
        lic_files, used = set(), []
        for s in systems:
            sid = str(s.get("id") or "")
            short = sid.rsplit("/", 1)[-1]
            by_id = bool(len(sid) >= 6 and re.search(r"[\"'/]" + re.escape(sid) + r"[\"']", txt))
            if loader and not by_id:
                by_id = (short.lower() not in STD_SKIP_SHORT and len(short) >= 4 and bool(
                    re.search(r"(?<![\w-])" + re.escape(short) + r"(?![\w-])", txt, re.I))) or any(
                    fn in txt and sys_id == sid for fn, sys_id in STD_FN_SYSTEM.items()) or _templated_id(short, txt)
            hit = False
            for f in (s.get("files") or {}):
                bn = PurePosixPath(f).name
                if not (by_id or f in txt or (len(bn) >= 6 and re.search(r"[\"'/]" + re.escape(bn) + r"[\"']", txt))):
                    continue
                if not s.get("licence"):
                    omit(dst0 + f, R_STDCASE)
                    continue
                if take(dst0 + f, sdir / f):
                    hit = True
                    if not any(x.get("shipped") == dst0 + f for x in info["stdcases"]):
                        info["stdcases"].append({"id": s.get("id"), "path": f, "licence": s.get("licence"),
                                                 "source": s.get("source_url"), "shipped": dst0 + f})
                    d = (sdir / f).parent
                    while d != sdir and sdir in d.parents:
                        for lf in d.iterdir():
                            if lf.is_file() and LICENCE_NAME.match(lf.name):
                                lic_files.add(lf)
                        d = d.parent
            if hit:
                used.append(s)
        for lf in sorted(lic_files):
            take(dst0 + lf.relative_to(sdir).as_posix(), lf)
        if not loader:
            continue
        if not used:
            info.setdefault("stdcases_missing", []).append(dst0)
        # the loader (platform code, Apache-2.0) and the local modules it imports
        todo, done = ["stdcases"], set()
        while todo:
            m = todo.pop()
            if m in done or not (sdir / f"{m}.py").is_file():
                continue
            done.add(m)
            if take(dst0 + f"{m}.py", sdir / f"{m}.py"):
                info["stdcases_loader"].append(dst0 + f"{m}.py")
                todo += [x for x in imports_of((sdir / f"{m}.py").read_text(encoding="utf-8", errors="ignore"))
                         if (sdir / f"{x}.py").is_file()]
        if (sdir / "README.md").is_file():
            take(dst0 + "README.md", sdir / "README.md")
        files[dst0 + "INDEX.json"] = json.dumps(
            {"built": idx.get("built"), "note": "subset of the platform's standard-case index: the systems shipped in "
                                                "this package", "n_systems": len(used), "systems": used},
            ensure_ascii=False, indent=1).encode("utf-8")
        mods = {"numpy"} | {mod for fn, mod in STD_FN_MODS if fn in txt}
        if any(str(s.get("id", "")).startswith(("gas/", "gaslib/")) for s in used):
            mods.add("pandas")
        info["stdcases_mods"] = sorted(set(info["stdcases_mods"]) | mods)


METHOD_REF = re.compile(r"""["'/]method/|/\s*["']method["']|["']method["']\s*/|join\([^)\n]*["']method["']""")
SUITE_REF = re.compile(r"\bies134suite\b|run_suite|SUITE\.md|\bsuite\b")


DERIVED_MIN = 20
DERIVED_FRAC = 0.5


def _mark_dataset_derived(files: dict, facts: dict, info: dict):
    """Data files of repro/ (and ies134/, outside the kit) whose informative numbers mostly come from one supplied file
    of a known public data set (KNOWN_DATASETS; the paper text may print the same values, so they are not discounted),
    and the files next to such a file that the same code writes from it (gas40_pipes.csv -> gas40_nodes.csv,
    gas40_stress15_trajectory.csv: same folder, same name stem before the first '_', written by the code).  They are
    listed in NOTICE with the data set's credit and licence, never as paper-derived inputs."""
    sets = [(rel, l, sn, sizes, known_dataset(rel)) for rel, l, sn, sizes in facts.get("numsets") or []]
    sets = [x for x in sets if x[4] and not x[1] and PERMISSIVE.search(x[4]["licence"])]
    # supplied files that are public standard cases of the platform library (licence in its INDEX.json)
    for rel, ent, sn, sizes in facts.get("std_numsets") or []:
        kd = known_dataset(rel) or known_dataset(str(ent.get("id")))
        sets.append((rel, ent.get("licence"), sn, sizes,
                     {"name": (kd or {}).get("name") or str(ent.get("id")),
                      "instance": (kd or {}).get("instance") or str(ent.get("id")),
                      "licence": str(ent.get("licence")),
                      "credit": ((kd or {}).get("credit") + "; " if kd else "") + f"source {ent.get('source')}"
                      if ent.get("source") else (kd or {}).get("credit") or str(ent.get("id")),
                      "url": ent.get("source") or (kd or {}).get("url")}))
    have = {d["path"] for d in info["dataset_derived"]}
    if not sets and not have:
        return
    hits = {d["path"]: (d["source"], d["dataset"]) for d in info["dataset_derived"]}
    for r in sorted(files):
        pp = PurePosixPath(r)
        if r.startswith("ies134/kit/") or "/stdcases/" in r or pp.suffix.lower() not in DATA_TEXT_EXT - {".md"} \
                or NOT_TRANSCRIPT.match(pp.name) or r in have or len(files[r]) > MAX_FILE:
            continue
        t = _text_of(pp.name, files[r])
        nums = sig_numbers(t) if t is not None else set()
        if len(nums) < DERIVED_MIN:
            continue
        for rel, _l, sn, sizes, ds in sets:
            k = len(nums & sn)
            if k >= DERIVED_MIN and k >= DERIVED_FRAC * len(nums) and k >= 3 * _chance(nums, sizes) * len(nums):
                hits[r] = (rel, ds)
                break
    if not hits:
        return
    written = written_files(files)
    for r in sorted(files):
        if r in hits or r in have or r.startswith("ies134/kit/"):
            continue
        pp = PurePosixPath(r)
        if not r.lower().endswith(DATA_FILE_EXT) or not any(rx.match(pp.name) for rx in written):
            continue
        sib = next((h for h in hits if PurePosixPath(h).parent == pp.parent
                    and PurePosixPath(h).name.split("_", 1)[0] == pp.name.split("_", 1)[0]), None)
        if sib:
            hits[r] = hits[sib]
    for r, (rel, ds) in sorted(hits.items()):
        if r not in have:
            info["dataset_derived"].append({"path": r, "source": rel, "dataset": ds})
    info["dataset_derived"].sort(key=lambda d: d["path"])


def collect_paper(cfg: dict):
    """Pick the files of a paper package.  Returns (files {rel: bytes}, omitted [{path, reason}], info)."""
    home = Path(os.path.expanduser("~"))
    pdir = Path(cfg["paper_dir"]) if os.path.isabs(cfg["paper_dir"]) else home / cfg["paper_dir"]
    tag = (cfg.get("best") or {}).get("tag")
    rdir = pdir / "rounds" / str(tag)
    if not tag or not rdir.is_dir():
        raise SystemExit(f"best round {tag!r} not found under {cfg['key']}/rounds")
    sealed = cfg.get("sealed_dir")
    if sealed and not os.path.isabs(sealed):
        sealed = home / sealed
    supplied, contents = _supplied_index(pdir, sealed, with_contents=True)
    sdir = Path(cfg.get("stdcases_dir") or "ai4r-batch/kit/stdcases")
    sdir = sdir if sdir.is_absolute() else home / sdir
    std_hash, std_lic_hash = _stdcase_registry(sdir)
    facts = supplied_facts(pdir, sealed, set(std_hash) | set(std_lic_hash), std_hash)
    info_std_files = facts.get("std_files") or {}
    paper_nums = paper_text_numbers(pdir)
    roots = facts["author_roots"]
    # author code folders / modified author files ship only when every author item has a permissive recorded licence
    author_ok = bool(roots) and all(l and PERMISSIVE.search(l) for _r, l in roots)
    author_src = "、".join(f"supplied/{r}" for r, _l in roots[:3])
    with_data = bool(cfg.get("ies134_data"))
    files, omitted = {}, []
    info = {"omitted": omitted, "stdcases": [], "author_content": [], "gpl": [], "author_code": [],
            "transcripts": [], "author_licences": [], "dataset_derived": [],
            "supplied_std": {r: {k: e.get(k) for k in ("id", "licence", "source")} for r, e in info_std_files.items()}}
    seen_omit = set()

    def omit(path, reason):
        if (path, reason) not in seen_omit:
            seen_omit.add((path, reason))
            omitted.append({"path": path, "reason": reason})

    def add_author_licence(dst, src_rel):
        """Ship the LICENSE of the supplied author item next to a permitted copy of its code."""
        top = next((k for k, _l in roots if src_rel == k or src_rel.startswith(k + "/")), None)
        lf = facts["licence_files"].get(top) if top else None
        if not lf:
            return
        parts = PurePosixPath(dst).parts[:-1]
        cut = next((i for i, x in enumerate(parts) if AUTHOR_DIR_RE.match(x)), len(parts) - 1)
        target = "/".join(parts[:cut + 1]) + "/LICENSE.author"
        if target not in files:
            try:
                files[target] = lf.read_bytes()
                info["author_licences"].append({"path": target, "source": f"supplied/{top}"})
            except OSError:
                pass

    def take(dst, p: Path, rel_for_omit=None):
        rel_for_omit = rel_for_omit or dst
        try:
            size = p.stat().st_size
        except OSError:
            return False
        if size > MAX_FILE:
            omit(rel_for_omit, R_BIG + f"（{size / 1048576:.1f} MB）")
            return False
        if p.suffix.lower() == ".pdf":
            omit(rel_for_omit, R_PDF)
            return False
        data = p.read_bytes()
        h = sha256(data)
        std = std_hash.get(h)
        if std:                                   # a public standard case (MATPOWER ...): ship with its licence
            if not std.get("licence"):
                omit(rel_for_omit, R_STDCASE)
                return False
            files[dst] = data
            info["stdcases"].append({**std, "shipped": dst})
            return True
        if h in std_lic_hash:
            files[dst] = data
            return True
        # an empty / blank file (a .lock, a placeholder) carries no author content: it never matches an author file
        hit = (supplied.get(h) or supplied.get(norm_hash(p.name, data) or "")) if data.strip() else None
        if hit and not (hit[2] and PERMISSIVE.search(hit[2])):
            omit(rel_for_omit, R_AUTHOR + f"：supplied/{hit[1]}")
            return False
        inside = contained_author_files(p.name, data, contents)
        if inside:
            omit(rel_for_omit, R_AUTHOR_CONTENT + "：" + "、".join(f"supplied/{r}" for r in inside[:6]))
            info["author_content"].append({"path": dst, "sources": inside})
            return False
        suf = p.suffix.lower()
        t = _text_of(p.name, data) if (is_text_name(p.name) or suf in HEADER_EXT) else None
        if suf not in (".md", ".rst") and not LICENCE_NAME.match(p.name):
            if t is not None and GPL_HEADER.search(t[:6000]):
                omit(rel_for_omit, R_GPL)
                info["gpl"].append(dst)
                return False
        if t is not None and not dst.startswith("ies134/kit/"):
            if suf in (".txt", ".out", ".err", "") and looks_like_log(t):
                omit(rel_for_omit, R_LOG)
                return False
            if suf in HEADER_EXT or (suf in DATA_TEXT_EXT and suf not in (".md", ".rst")):
                # modified author code: a copyright / author line that a supplied file of this paper carries
                hit = next((facts["ident"][i] for i in sorted(header_idents(t)) if i in facts["ident"]), None)
                if hit:
                    if hit[1] and PERMISSIVE.search(hit[1]):
                        files[dst] = data
                        add_author_licence(dst, hit[0])
                        return True
                    omit(rel_for_omit, R_AUTHOR_MOD + f"：supplied/{hit[0]}")
                    info["author_code"].append({"path": dst, "source": hit[0]})
                    return False
                if suf in HEADER_EXT and third_party_header(t):
                    omit(rel_for_omit, R_THIRD_PARTY)
                    return False
            if suf in DATA_TEXT_EXT:
                src = transcription_source(p.name, t, facts, paper_nums)
                ds = known_dataset(src[0]) if src else None
                if src and not src[1] and ds and PERMISSIVE.search(ds["licence"]):
                    files[dst] = data            # a public data set with a known licence: ship it, credited in NOTICE
                    info["dataset_derived"].append({"path": dst, "source": src[0], "dataset": ds})
                    return True
                if src and not (src[1] and PERMISSIVE.search(src[1])):
                    omit(rel_for_omit, R_TRANSCRIPT + f"：supplied/{src[0]}")
                    info["transcripts"].append({"path": dst, "source": src[0]})
                    return False
        files[dst] = data
        return True

    def on_dir_skip(prefix):
        def f(rel, name):
            if name.lower() in INTERMEDIATE_DIRS or name.lower().endswith("_runs"):
                omit(f"{prefix}{rel}/", R_INTERMEDIATE)
            elif AUTHOR_DIR_RE.match(name):
                omit(f"{prefix}{rel}/", R_AUTHOR_MOD + (f"：{author_src}" if author_src else ""))
                info["author_code"].append({"path": f"{prefix}{rel}/", "source": author_src or None})
        return f

    def walk_(base, **kw):
        return walk(base, allow_author=author_ok, **kw)

    def on_link(prefix):
        return lambda rel: omit(f"{prefix}{rel}", R_LINK)

    # ---- repro/ = best round ----
    TOP_FILES = {"results.json", "report.md", "assumptions.md", "score.json"}
    for rel, p in walk_(rdir, on_dir_skip=on_dir_skip("repro/"), on_link=on_link("repro/")):
        parts = rel.split("/")
        if len(parts) == 1:
            if rel.lower() not in TOP_FILES and "_blind." not in rel.lower():
                continue
        if file_excluded(parts[-1]):
            continue
        take("repro/" + rel, p)
    code_txt = _code_text(files, "repro/")
    # ---- work inputs the code reads (platform-extracted) ----
    wdir = pdir / "work"
    work_inputs = []
    if wdir.is_dir():
        for e in sorted(os.scandir(wdir), key=lambda e: e.name):
            name = e.name
            dst = "repro/" + name
            if any(r == dst or r.startswith(dst + "/") for r in files):
                continue
            low = name.lower()
            if e.is_symlink() or low in ("code", "figures", "paper", "supplied", "stdcases") or dir_excluded(name):
                continue
            if e.is_file() and not file_excluded(name):
                if ("_blind." in low or low.startswith("settings_blind")) and _referenced(name, code_txt):
                    if take(dst, Path(e.path)):
                        work_inputs.append(name)
            elif e.is_dir() and len(name) >= 4 and _referenced(name, code_txt):
                n0 = len(files)
                for rel, p in walk_(Path(e.path), on_dir_skip=on_dir_skip(dst + "/"), on_link=on_link(dst + "/")):
                    if not file_excluded(rel.rsplit("/", 1)[-1]):
                        take(f"{dst}/{rel}", p)
                if len(files) > n0:
                    work_inputs.append(name + "/")
    info["work_inputs"] = work_inputs
    # ---- ies134/ ----
    idir = pdir / "ies134"
    info["has_ies134"] = idir.is_dir() and any((idir / n).exists() for n in ("REPORT_IES134.md", "ies134_results.json"))
    info["ies134_modified_cases"] = []
    info["ies134_method"] = False
    kit_data_items = []
    seen_omit_items = set()
    info["ies134_data_shipped"] = []
    if info["has_ies134"]:
        def take_ies(rel, p):
            name = rel.rsplit("/", 1)[-1]
            if file_excluded(name):
                return
            if name.lower().endswith(".json"):
                try:
                    is_case = p.stat().st_size <= 20 * 1024 * 1024 and is_ies134_case(p.read_bytes())
                except OSError:
                    return
                if is_case:
                    info["ies134_modified_cases"].append("ies134/" + rel)
                    if not with_data:
                        omit("ies134/" + rel, R_IES)
                        return
                    if take("ies134/" + rel, p):
                        info["ies134_data_shipped"].append("ies134/" + rel)
                    return
            take("ies134/" + rel, p)

        for rel, p in walk_(idir, skip_dirs={"kit", "method"}, on_dir_skip=on_dir_skip("ies134/"),
                           on_link=on_link("ies134/")):
            take_ies(rel, p)
        ies_own = _code_text(files, "ies134/")
        # ies134/method/ (a copy of the best round code) only when the IES134 code loads it
        if (idir / "method").is_dir() and METHOD_REF.search(ies_own):
            info["ies134_method"] = True
            for rel, p in walk_(idir / "method", on_dir_skip=on_dir_skip("ies134/method/"),
                               on_link=on_link("ies134/method/")):
                take_ies("method/" + rel, p)
        ies_code = _code_text(files, "ies134/") + "\n" + code_txt
        ies_docs = "\n".join(b.decode("utf-8", "ignore") for r, b in files.items()
                             if r.startswith("ies134/") and not r.startswith("ies134/kit/")
                             and r.endswith((".md", ".json")) and len(b) <= MAX_FILE)
        kdir = idir / "kit"
        if kdir.is_dir():
            DATA_TOP = {"case_ies134_abc1.json", "conditions", "reference"}
            used_bl = set()
            bdir = kdir / "baselines"
            if bdir.is_dir():
                for e in os.scandir(bdir):
                    if e.is_dir() and not e.is_symlink():
                        if "baselines" in ies_code and re.search(r"(?<![\w.])" + re.escape(e.name) + r"(?![\w])", ies_code):
                            used_bl.add(e.name)
                unused = sorted(e.name for e in os.scandir(bdir) if e.is_dir() and e.name not in used_bl)
                if unused:
                    omit("ies134/kit/baselines/{" + ",".join(unused) + "}/", R_BASELINE)
            # scenarios: those named by the paper's own IES134 code / results / reports; all when it runs the suite
            sc_dir = kdir / "scenarios"
            sc_names = sorted(e.name for e in os.scandir(sc_dir) if e.is_dir() and not e.is_symlink()
                              and not dir_excluded(e.name)) if sc_dir.is_dir() else []
            own = ies_code + "\n" + ies_docs
            suite = bool(SUITE_REF.search(ies_code))
            sc_used = {n for n in sc_names if suite or re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", own)}
            sc_unused = [n for n in sc_names if n not in sc_used]
            if sc_unused:
                omit("ies134/kit/scenarios/{" + ",".join(sc_unused) + "}/", R_SCEN_UNUSED)
            n_scen = 0
            for rel, p in walk(kdir, skip_dirs={"examples", "iescore/examples"}, on_link=on_link("ies134/kit/")):
                parts = rel.split("/")
                name = parts[-1]
                if entry_excluded("ies134/kit/" + rel):
                    continue
                top = parts[0]
                dst = "ies134/kit/" + rel
                if top == "baselines":
                    if len(parts) < 3 or parts[1] not in used_bl:
                        continue
                    code_like = p.suffix.lower() in (".py", ".md") and not any(
                        x in ("conditions", "reference") for x in parts[2:-1])
                    if with_data or code_like or LICENCE_NAME.match(name):
                        take(dst, p)
                        if with_data and not code_like and dst in files:
                            info["ies134_data_shipped"].append(dst)
                        continue
                    # a public standard case vendored by the baseline (MATPOWER ...) is not IES134 data: ship it
                    try:
                        hh = sha256_file(p) if p.stat().st_size <= MAX_FILE else None
                    except OSError:
                        hh = None
                    if hh and (hh in std_hash or hh in std_lic_hash):
                        take(dst, p)
                        continue
                    item = "baselines/" + parts[1]
                    if item not in kit_data_items:
                        kit_data_items.append(item)
                        omit(f"ies134/kit/baselines/{parts[1]}/（{R_IES_BASELINE_DATA}）", R_IES)
                    continue
                if top in DATA_TOP or name.lower().startswith("case_ies134"):
                    item = top if top in ("conditions", "reference") else rel
                    if item not in kit_data_items:
                        kit_data_items.append(item)
                    if with_data:
                        if take(dst, p):
                            info["ies134_data_shipped"].append(dst)
                    elif item not in seen_omit_items:
                        seen_omit_items.add(item)
                        omit("ies134/kit/" + item + ("/" if top in ("conditions", "reference") else ""), R_IES)
                    continue
                if top == "scenarios" and p.suffix.lower() not in (".py", ".md"):
                    if len(parts) >= 3 and parts[1] not in sc_used:
                        continue
                    item = "scenarios/" + parts[1] if len(parts) >= 3 else "scenarios/" + name
                    if item not in kit_data_items:
                        kit_data_items.append(item)
                    if with_data:
                        if take(dst, p):
                            info["ies134_data_shipped"].append(dst)
                    else:
                        n_scen += 1
                    continue
                if top == "scenarios" and len(parts) >= 3 and parts[1] not in sc_used:
                    continue
                if len(parts) == 1 or top in ("iescore", "scenarios"):
                    take(dst, p)
            if n_scen:
                omit(f"ies134/kit/scenarios/（场景数据 {n_scen} 个文件）", R_IES)
    info["kit_data_items"] = kit_data_items
    # ---- stdcases the code uses (repro/ and, when shipped, ies134/method/ or ies134/ code) ----
    _ship_stdcases(files, sdir, take, omit, info)
    # ---- files the code converted from a supplied public data set (GasLib ...): credited with its licence ----
    _mark_dataset_derived(files, facts, info)
    # a permitted copy of author code (permissive recorded licence) carries the author LICENSE
    if author_ok:
        for r in sorted(files):
            if any(AUTHOR_DIR_RE.match(x) for x in PurePosixPath(r).parts[:-1]):
                add_author_licence(r, roots[0][0])
    return files, omitted, info


def _soft_cap(files: dict, omitted: list, protect=re.compile(r"\.(py|m|jl|md|txt)$|(^|/)(results|score|ies134_results)\.json$")):
    total = sum(len(b) for b in files.values())
    if total <= SOFT_CAP:
        return
    cand = sorted((r for r in files if not protect.search(r)), key=lambda r: -len(files[r]))
    for r in cand:
        if total <= SOFT_CAP:
            break
        total -= len(files[r])
        omitted.append({"path": r, "reason": R_CAP + f"（{len(files[r]) / 1048576:.1f} MB）"})
        del files[r]


def _clean_all(files: dict, omitted: list, secrets=(), report=None):
    n_scrub = 0
    for rel in sorted(files):
        new, why, n = clean_bytes(rel, files[rel], secrets=secrets, ip=not rel.endswith("requirements.txt"))
        if new is None:
            omitted.append({"path": rel, "reason": why})
            del files[rel]
            continue
        files[rel] = new
        if n:
            n_scrub += n
            if report is not None:
                report.append({"path": rel, "n": n})
    return n_scrub


VENDOR_REF = re.compile(r"(?<![\w.-])((?:[\w.-]+/)*[\w.-]+\.m|LICEN[CS]E(?:\.[\w-]+)?)(?![\w-])")


def vendor_refs_missing(files: dict):
    """[(readme, mentioned file)] for MATPOWER-style case files / LICENSE files that a bundled vendor README names but
    the package does not contain."""
    names = {PurePosixPath(r).name for r in files}
    out = []
    for r, b in files.items():
        if "/_vendor/" not in r or PurePosixPath(r).name.lower() != "readme.md":
            continue
        for m in VENDOR_REF.finditer(b.decode("utf-8", "ignore")):
            if PurePosixPath(m.group(1)).name not in names:
                out.append((r, m.group(1)))
    return sorted(set(out))


# ---- IES134 command sequence ----------------------------------------------------------------------------------------
REPRO_LINE = re.compile(r"(?i)复现|重跑|重新运行|重新生成|运行[：:]|运行命令|运行顺序|依次运行|随后|再运行|reproduc|re-?run|"
                        r"\bto run\b|how to run|\bcommands?\b")
REPRO_HEAD = re.compile(r"(?i)^#{1,6}\s.*(?:复现|重跑|运行|reproduc|how to run|commands?)")
CMD_RX = re.compile(r"((?:[A-Z_][A-Z0-9_]*=[^\s`]+\s+)*)(?:python[0-9.]*\s+(?:-[A-Za-z]\s+)*)?((?:\./)?[\w./-]*[\w-]\.py)(?![\w])")
WRITES_RESULTS = re.compile(r"ies134_results\.json")
WRITE_VERB = re.compile(r"write_text|write_bytes|open\([^)\n]*['\"][wa]b?\+?['\"]|to_csv|to_json|to_excel|savemat|savez|"
                        r"np\.save|json\.dump|pickle\.dump|dlmwrite|writematrix|writetable|csvwrite|"
                        r"fopen\([^)\n]*['\"]w|\bsave\s*\(|save_json")
# also the agents' own JSON writers (dump(path, obj)), for the run order of entry scripts
WRITE_VERB_IO = re.compile(WRITE_VERB.pattern + r"|(?<![\w.])(?:[A-Za-z_]\w*\.)?(?:dump|dump_json|write_json|save_results?)\s*\(")
READ_VERB = re.compile(r"read_text|read_bytes|json\.loads?\(|read_csv|read_json|read_excel|np\.load|loadmat|pickle\.load|"
                       r"load_json|(?<![\w.])open\((?![^)\n]*['\"][wax]b?\+?['\"])")
IO_FILE = re.compile(r"['\"]([\w./-]*[\w-]\.(?:json|csv|tsv|npz|npy|mat|pkl|pickle|txt|md|png|pdf|svg|parquet|h5|xlsx))['\"]")
FINAL_NAME = re.compile(r"(?i)final|report|summar|figure|plot|artifact")
SH_RX = re.compile(r"(?:\b(?:bash|sh|zsh)\s+|(?<![\w/.])\./)((?:[\w.-]+/)*[\w.-]+\.sh)(?![\w])")
SH_PY_RX = re.compile(r"(?m)^[^#\n]*?\bpython[0-9.]*\s+(?:-[A-Za-z]\s+)*((?:\./)?[\w./-]*[\w-]\.py)(?![\w])")


def shell_driver_scripts(sh_rel: str, src: str, py_rels):
    """The Python scripts (package-part relative, e.g. code/run_ies134.py) a shell driver runs, in order.  The
    driver's own cd "$(dirname "$0")/.." (or cd "$(dirname "$0")") sets the folder its paths are relative to; without
    one they are relative to the part's top folder (where the README runs it)."""
    here = PurePosixPath(sh_rel).parent
    base = PurePosixPath("")
    m = re.search(r"""(?m)^\s*cd\s+(?:--\s+)?["']?\$\(\s*dirname\s+(?:--\s+)?["']?\$\{?0\}?["']?\s*\)(/\.\.)?""", src)
    if m:
        base = here.parent if m.group(1) else here
    out = []
    for mm in SH_PY_RX.finditer(src):
        p = mm.group(1)[2:] if mm.group(1).startswith("./") else mm.group(1)
        cands = [str(base / p).lstrip("./") if str(base) not in ("", ".") else p, p, str(here / p)]
        e = next((c for c in cands if c in py_rels), None)
        if e and e not in out:
            out.append(e)
    return out


def _script_io(src: str):
    """(reads, writes): base names of the files a script reads / writes, from the quoted file names on lines with a
    read / write call, also through a variable assigned such a path (path = ROOT / 'ies134_results.json')."""
    lines = src.splitlines()
    var = {}
    for ln in lines:
        m = re.match(r"\s*(\w+)\s*=([^=].*)$", ln.split(";")[0])
        if m:
            fs = IO_FILE.findall(m.group(2))
            if fs:
                var[m.group(1)] = {PurePosixPath(f).name for f in fs}
    reads, writes = set(), set()
    for ln in lines:
        fs = {PurePosixPath(f).name for f in IO_FILE.findall(ln)}
        for v, vf in var.items():
            if re.search(r"(?<![\w.])" + re.escape(v) + r"\b", ln):
                fs |= vf
        if not fs:
            continue
        if WRITE_VERB_IO.search(ln):
            writes |= fs
        if READ_VERB.search(ln):
            reads |= fs
    return reads, writes


def _order_entries(entries, srcs):
    """Entry scripts in run order: a script that writes a file another one reads (and does not itself read back)
    runs first; scripts that update a file in place keep the report order, and finalize / report / summary / figure
    scripts run after the others; ties keep the given order (first mention in the IES134 report)."""
    io_ = {e: _script_io(srcs[e]) for e in entries}
    pos = {e: i for i, e in enumerate(entries)}
    rank = {e: int(bool(FINAL_NAME.search(PurePosixPath(e).stem))) for e in entries}
    before = {e: set() for e in entries}
    for w in entries:
        rw, ww = io_[w]
        for r in entries:
            if r == w:
                continue
            rr, wr = io_[r]
            for f in ww & rr:
                if not (f in wr and f in rw):        # w produces f, r consumes it (two in-place updaters: no edge)
                    before[r].add(w)
    out, left = [], list(entries)
    while left:
        ready = [e for e in left if not (before[e] & set(left))] or left     # a cycle: fall back to the tie order
        e = min(ready, key=lambda x: (rank[x], pos[x]))
        out.append(e)
        left.remove(e)
    return out


def _script_purpose(src: str) -> str:
    try:
        d = ast.get_docstring(ast.parse(src)) or ""
    except Exception:
        d = ""
    if not d:
        m = re.search(r"(?m)^#\s*(?!!)[-=*#\s]*(\w.{5,})$", src)
        d = m.group(1) if m else ""
    d = d.strip().splitlines()[0].strip(" -=*#:") if d.strip() else ""
    return d if len(d) <= 80 else d[:79].rstrip() + "…"


def ies134_sequence(files: dict, detail=None):
    """(steps [(script, env)], others [(script, purpose)]): the ordered IES134 commands that produced the packaged
    ies134_results.json, read from the reproduce lines / sections of REPORT_IES134.md (else ADAPTATION.md, else
    the other top-level notes), bare script names resolved next to the previous script; a standard-suite runner
    (run_suite.py and the like, written after the first IES134 run and merged into the same results file) comes last.
    others: the remaining IES134 entry scripts with the first line of their docstring.  A shell driver named in the
    reproduce lines (bash code/run_all.sh) that ships is the step itself; detail (a dict) receives
    {'drivers': {driver: [python scripts it runs]}}."""
    detail = {} if detail is None else detail
    detail["drivers"] = {}
    ies_sh = sorted(r[len("ies134/"):] for r in files if r.startswith("ies134/") and r.endswith(".sh")
                    and not r.startswith(("ies134/kit/", "ies134/method/")))
    ies_py = sorted(r[len("ies134/"):] for r in files if r.startswith("ies134/") and r.endswith(".py")
                    and not r.startswith(("ies134/kit/", "ies134/method/")) and r != "ies134/use_ies134_data.py")
    by_base = {}
    for e in ies_py:
        by_base.setdefault(PurePosixPath(e).name, []).append(e)
    docs = ["ies134/REPORT_IES134.md", "ies134/ADAPTATION.md"] + sorted(
        r for r in files if r.startswith("ies134/") and r.count("/") == 1 and r.endswith(".md")
        and r not in ("ies134/REPORT_IES134.md", "ies134/ADAPTATION.md"))
    steps = []
    for doc in docs:
        if doc not in files or len(files[doc]) > MAX_FILE:
            continue
        in_sec, prev = False, ""
        for line in files[doc].decode("utf-8", "ignore").splitlines():
            if re.match(r"^#{1,6}\s", line):
                in_sec = bool(REPRO_HEAD.match(line))
                continue
            if not (in_sec or REPRO_LINE.search(line)):
                continue
            for m in SH_RX.finditer(line):
                e = re.sub(r"^(?:\./)?(?:ies134/)?", "", m.group(1))
                if e not in ies_sh:
                    e = next((x for x in ies_sh if PurePosixPath(x).name == PurePosixPath(e).name), None)
                if e and e not in [s for s, _ in steps]:
                    steps.append((e, ""))
                    detail["drivers"][e] = shell_driver_scripts(e, files["ies134/" + e].decode("utf-8", "ignore"),
                                                                set(ies_py))
            for m in CMD_RX.finditer(line):
                e = re.sub(r"^(?:\./)?(?:ies134/)?", "", m.group(2))
                if e not in ies_py:
                    cand = f"{prev}/{e}" if prev else e
                    e = cand if cand in ies_py else (by_base[e][0] if len(by_base.get(e, [])) == 1 else None)
                if not e:
                    continue
                prev = str(PurePosixPath(e).parent) if "/" in e else ""
                env = " ".join(x for x in m.group(1).split() if not x.startswith("PYTHONPATH="))
                if e not in [s for s, _ in steps]:
                    steps.append((e, env))
        if steps:
            break
    # a driver runs its scripts itself: they are not separate steps
    by_driver = {x for v in detail["drivers"].values() for x in v}
    steps = [(e, env) for e, env in steps if e not in by_driver]
    if steps:
        for e in ies_py:
            src = files["ies134/" + e].decode("utf-8", "ignore")
            if "suite" in PurePosixPath(e).name.lower() and e not in [s for s, _ in steps] and e not in by_driver \
                    and WRITES_RESULTS.search(src):
                steps.append((e, ""))
    used = {s for s, _ in steps} | by_driver
    srcs = {e: files["ies134/" + e].decode("utf-8", "ignore") for e in ies_py}
    imported = set()
    for e, src in srcs.items():
        imported |= imports_of(src)
    # entry scripts: run as __main__, or not imported by another IES134 script (a library module is not an entry)
    entries = [e for e in ies_py if e not in used and ("__main__" in srcs[e] or PurePosixPath(e).stem not in imported)]
    alldocs = "\n".join(files[d].decode("utf-8", "ignore") for d in docs if d in files and len(files[d]) <= MAX_FILE)

    def first_mention(e):
        i = alldocs.find(e)
        if i < 0:
            i = alldocs.find(PurePosixPath(e).name)
        return (i < 0, i, e)
    entries.sort(key=first_mention)
    if not steps:
        entries = _order_entries(entries, srcs)
    others = []
    for e in entries:
        pz = _script_purpose(srcs[e])
        if WRITES_RESULTS.search(srcs[e]):
            lines = srcs[e].splitlines()
            names = {m.group(1) for ln in lines for m in [re.match(r"\s*(\w+)\s*=.*ies134_results\.json", ln)] if m}
            def names_it(ln):
                return "ies134_results" in ln or any(re.search(r"\b" + re.escape(v) + r"\b", ln) for v in names)
            writes = any(WRITE_VERB_IO.search(ln) and names_it(ln) for ln in lines)
            # a read guarded by an existence check (resume from an earlier run) is not a dependency
            reads = any(READ_VERB.search(ln) and names_it(ln) and not re.search(r"exists\(\)|is_file\(\)", ln)
                        and not (i and re.search(r"exists\(\)|is_file\(\)", lines[i - 1]) and re.match(
                            r"\s*(?:if|elif)\b", lines[i - 1]))
                        for i, ln in enumerate(lines))
            pz = (pz + "；" if pz else "") + ("读取并更新 ies134_results.json" if writes and reads else
                                              "写入 ies134_results.json" if writes else "读取 ies134_results.json")
        others.append((e, pz))
    return steps, others


# ---- NOTICE classification ------------------------------------------------------------------------------------------
OUTPUT_DIR = re.compile(r"(?i)^(?:.*[_-])?(?:outputs?|results?|out|logs?|artifacts?|cache|traces?)$")
DATA_FILE_EXT = (".csv", ".json", ".txt", ".dat", ".tsv", ".xlsx", ".mat", ".npz", ".npy", ".yaml", ".yml", ".xml")


WRITE_FILE_LIT = re.compile(r"""[fFrRbB]{0,2}(['"])([\w./{}:-]*\.(?:csv|json|txt|dat|tsv|mat|npz|npy|xlsx|yaml|yml|xml|pkl|"""
                            r"""pickle|parquet|h5|png|svg|pdf))\1""")
# also any helper named save* / write* / dump* / export* (savejson(path, obj), write_csv(...), export_table(...))
WRITE_VERB_OUT = re.compile(WRITE_VERB_IO.pattern + r"|savefig\(|\.to_parquet|\.to_hdf|np\.savetxt|savez_compressed|"
                            r"(?<![\w])(?:[A-Za-z_]\w*\.)?(?:save|write|dump|export)\w*\s*\(")


def _name_rx(lit: str):
    """A regex for the base names a written literal stands for: f'{key}_trajectory.csv' -> .*_trajectory[.]csv,
    '_states.npz' (a suffix joined to a name) -> .*_states[.]npz."""
    name = PurePosixPath(lit).name
    if not name:
        return None
    parts = re.split(r"\{[^}]*\}", name)
    rx = ".*".join(re.escape(x) for x in parts)
    if name[0] in "_-.":
        rx = ".*" + rx
    return re.compile("^" + rx + "$")


def logical_lines(src: str):
    """Source lines with bracketed continuations joined (a to_csv( call whose path sits on the next line)."""
    out, cur, depth = [], [], 0
    for ln in src.splitlines():
        code = re.sub(r"""(['"])(?:\\.|(?!\1).)*\1""", "''", ln.split("#", 1)[0] if "#" in ln else ln)
        cur.append(ln.strip() if cur else ln)
        depth += sum(code.count(c) for c in "([{") - sum(code.count(c) for c in ")]}")
        if depth <= 0 or len(cur) >= 30:
            out.append(" ".join(cur))
            cur, depth = [], 0
    if cur:
        out.append(" ".join(cur))
    return out


def written_files(files: dict):
    """Regexes of the base names of the files the package's code writes (open(..., 'w'), write_text, to_csv,
    savefig, json.dump, np.save..., the agents' own dump(path, obj)), also through a variable assigned such a path."""
    out = []
    for r, b in files.items():
        if PurePosixPath(r).suffix not in CODE_EXT:
            continue
        lines = logical_lines(b.decode("utf-8", "ignore"))
        var = {}
        for ln in lines:
            m = re.match(r"\s*(\w+)\s*=([^=].*)$", ln)
            if m:
                lits = [x.group(2) for x in WRITE_FILE_LIT.finditer(m.group(2))]
                if lits:
                    var[m.group(1)] = lits
        for ln in lines:
            if not WRITE_VERB_OUT.search(ln):
                continue
            lits = [x.group(2) for x in WRITE_FILE_LIT.finditer(ln)]
            for v, vl in var.items():
                if re.search(r"(?<![\w.])" + re.escape(v) + r"\b", ln):
                    lits += vl
            for lit in lits:
                rx = _name_rx(lit)
                if rx and rx.pattern not in {x.pattern for x in out}:
                    out.append(rx)
    return out


def classify_data(files: dict, work_inputs=(), derived=()):
    """(paper_inputs, platform_data): paper_inputs = what the platform extracted from the paper text (the *_blind.*
    files and files in *_blind folders); platform_data = the other data files of repro/ that the code does not write
    (tables the agent entered for its code).  Run outputs (files the code writes, files in output-like folders) are
    neither: they are platform results under Apache-2.0.  derived: files converted from a public data set (listed
    with that data set's licence in NOTICE, never as paper-derived)."""
    written = written_files(files)
    derived = set(derived)
    paper_inputs, platform_data = [], []
    for r in sorted(files):
        pp = PurePosixPath(r)
        blind = "_blind." in pp.name or any("_blind" in x for x in pp.parts[1:-1])
        if not (r.lower().endswith(DATA_FILE_EXT) or (blind and is_text_name(r))) or r in derived \
                or not r.startswith("repro/") or "/stdcases/" in r:
            continue
        if r.count("/") == 1 and pp.name.lower() in ("results.json", "score.json"):
            continue
        if blind:
            paper_inputs.append(r)
            continue
        if any(rx.match(pp.name) for rx in written) or any(OUTPUT_DIR.match(x) for x in pp.parts[1:-1]) \
                or pp.parts[1] == "figures":
            continue
        if r.startswith("repro/code/") or any(r.startswith("repro/" + w.rstrip("/") + "/") for w in work_inputs):
            platform_data.append(r)
    return paper_inputs, platform_data


# ---- absolute server paths -> package-relative paths --------------------------------------------------------------
_HOME_PART = r"(?:/home/[\w.-]+|/Users/[\w.-]+|~)"
_PATH_TAIL = r"(/[^\s\"'`<>()\[\]{},;|*?]*)?"


def _paper_path_rx(key: str):
    return re.compile(_HOME_PART + r"/ai4r-batch/(?:moved_to_[\w.-]+/)?papers/" + re.escape(key) + r"(?![\w.-])" + _PATH_TAIL)


KIT_STD_RX = re.compile(_HOME_PART + r"/ai4r-batch/kit/stdcases(?![\w.-])" + _PATH_TAIL)
KIT_IES_RX = re.compile(_HOME_PART + r"/ai4r-batch/kit/(ies134|iescore)(?![\w.-])" + _PATH_TAIL)


def package_target(paper_rel: str, file_rel: str):
    """Package path of a path inside the paper's server folder (paper_rel: what follows papers/<KEY>, '' or '/...'):
    work/ and rounds/<tag>/ are repro/, ies134/ stays ies134/.  None when it has no place in the package."""
    r = (paper_rel or "").strip("/")
    if not r:
        return ""
    parts = r.split("/")
    if parts[0] == "work":
        return "/".join(["repro"] + parts[1:])
    if parts[0] == "rounds" and len(parts) >= 2:
        return "/".join(["repro"] + parts[2:])
    if parts[0] == "ies134":
        return r
    return None


def _rel_from(file_rel: str, target: str) -> str:
    rel = os.path.relpath(target or ".", str(PurePosixPath(file_rel).parent) or ".").replace(os.sep, "/")
    return rel


def _code_expr(file_rel: str, rel: str):
    suf = PurePosixPath(file_rel).suffix.lower()
    if suf == ".py":
        return ("__import__('os').path.normpath(__import__('os').path.join(__import__('os').path.dirname("
                f"__import__('os').path.abspath(__file__)), {rel!r}))")
    if suf == ".m":
        return f"fullfile(fileparts(mfilename('fullpath')), '{rel}')"
    if suf == ".jl":
        return f'normpath(joinpath(@__DIR__, "{rel}"))'
    return None


def relocate_paths(files: dict, key: str):
    """Rewrite absolute paths into the paper's server folder (/home/<u>/ai4r-batch/papers/<KEY>/..., the ~ form and the
    moved_to_<host>/ form) and into the platform kit's stdcases / IES134 folders into package paths.  A code file whose
    string literal is exactly such a path gets an expression that resolves the path from the file itself (so a default
    such as CASE14 = '/home/.../work/stdcases/electric/matpower/case14.m' still finds repro/stdcases/... after
    unpacking); anywhere else the text becomes the package-relative path (e.g. repro/stdcases/...).
    Returns [{path, n}] of the rewritten files."""
    prx = _paper_path_rx(key)
    report = []
    for fr in sorted(files):
        if not (is_text_name(fr) or PurePosixPath(fr).suffix.lower() in CODE_EXT):
            continue
        try:
            txt = files[fr].decode("utf-8")
        except UnicodeDecodeError:
            continue
        if "ai4r-batch/" not in txt:
            continue
        root = code_root(fr)
        n = [0]

        def target_of(m, kind):
            tail = m.group(2 if kind == "ies" else 1) or ""
            if kind == "paper":
                return package_target(tail, fr)
            if kind == "std":
                return f"{root}stdcases{tail}".lstrip("/")
            sub = m.group(1)
            if fr.startswith("ies134/"):
                return f"ies134/kit{'/iescore' if sub == 'iescore' else ''}{tail}"
            return None

        def sub_all(t, rx, kind):
            out, pos = [], 0
            for m in rx.finditer(t):
                tgt = target_of(m, kind)
                if tgt is None:
                    continue
                s0, e0 = m.start(), m.end()
                q = t[s0 - 1] if s0 > 0 else ""
                whole = (q in "'\"" and e0 < len(t) and t[e0] == q and (s0 < 2 or t[s0 - 2] != q)
                         and (e0 + 1 >= len(t) or t[e0 + 1] != q))
                expr = _code_expr(fr, _rel_from(fr, tgt)) if whole else None
                if expr:
                    # drop a string prefix (r'', f'', b'') together with the quotes
                    ps = k = s0 - 1
                    while k > 0 and ps - k < 2 and t[k - 1] in "rRfFbBuU":
                        k -= 1
                    if k < ps and (k == 0 or not (t[k - 1].isalnum() or t[k - 1] == "_")):
                        ps = k
                    out.append(t[pos:ps])
                    out.append(expr)
                    pos = e0 + 1
                else:
                    out.append(t[pos:s0])
                    out.append(tgt or ".")
                    pos = e0
                n[0] += 1
            out.append(t[pos:])
            return "".join(out)
        new = sub_all(txt, prx, "paper")
        new = sub_all(new, KIT_STD_RX, "std")
        new = sub_all(new, KIT_IES_RX, "ies")
        if n[0]:
            files[fr] = new.encode("utf-8")
            report.append({"path": fr, "n": n[0]})
    return report


def build_paper(cfg: dict, versions_fn=None):
    """Collect, scrub, add README/NOTICE/LICENSE/requirements/MANIFEST and write the zip.  Returns the result dict.
    versions_fn(mods) -> {module: (dist, version or None)} (default: resolve_versions in this interpreter)."""
    files, omitted, info = collect_paper(cfg)
    scrubbed = []
    info["relocated"] = relocate_paths(files, cfg["key"])
    _clean_all(files, omitted, report=scrubbed)
    _soft_cap(files, omitted)
    info["ies134_data_shipped"] = [r for r in info.get("ies134_data_shipped") or [] if r in files]
    info["stdcases"] = [s for s in info.get("stdcases") or [] if s.get("shipped") in files]
    # facts for the texts
    code_txt = _code_text(files, "repro/")
    info["python"] = cfg.get("python") or sys.version.split()[0]
    info["repro_figures"] = sorted(r[len("repro/figures/"):] for r in files if r.startswith("repro/figures/")
                                   and r.lower().endswith((".png", ".svg", ".jpg")))
    py = sorted(r for r in files if r.startswith("repro/code/") and r.endswith(".py"))
    entry = next((r for r in py if r.endswith("/run.py") and r.count("/") == 2), None) or \
        next((r for r in py if r.count("/") == 2 and "__main__" in files[r].decode("utf-8", "ignore")), None) or \
        (py[0] if py else None)
    info["repro_entry"] = entry[len("repro/"):] if entry else None
    std_paths = {s["shipped"] for s in info["stdcases"]}
    info["has_m"] = any(r.endswith(".m") and r not in std_paths and not r.startswith("ies134/kit/")
                        and (r.startswith("repro/code/") or r.startswith("ies134/")) for r in files)
    # a path the code opens (ROOT / 'paper' / 'paper.md', 'paper/paper.md'), not a mention inside report text
    info["needs_paper_text"] = bool(re.search(r"[\"'](?:\.\./)*(?:paper/)?paper\.md[\"']|[\"']paper[\"']\s*[/,)]", code_txt))
    info["supplied_refs"] = supplied_refs(files)
    info["needs_supplied"] = bool(info["supplied_refs"]) or bool(
        re.search(r"[\"']supplied[\"'/]|/\s*[\"']supplied", code_txt))
    info["ies134_paper_readers"] = paper_text_readers(files, "ies134/") if info["has_ies134"] else {}
    info["audit_excluded"], info["n_target_rows"] = audit_exclusions(files.get("repro/score.json"))
    info["reads_targets"] = "targets_visible" in code_txt
    # read without an existence check (e.g. C-tier steps that use the paper's reference values), not only diagnostics
    info["needs_targets"] = any(
        re.search(r"targets_visible\.json['\"]\s*\)?\s*\.read_text|open\([^)\n]*targets_visible\.json", t) and not re.search(
            r"(?:exists|is_file)\(\)[^\n]*\n?[^\n]*targets_visible|targets_visible[^\n]*(?:exists|is_file)\(\)", t)
        for t in (b.decode("utf-8", "ignore") for r, b in files.items() if r.startswith("repro/") and r.endswith(".py")))
    info["outside_refs"] = bool(re.search(r"parents\[[2-9]\]|\.\./\.\./", code_txt))
    # Octave started with OCTAVE_HOME = the Python environment (on the platform Octave sits in the same conda env)
    info["octave_home"] = bool(re.search(r"OCTAVE_HOME['\"]?\s*[:=,]\s*(?:sys\.(?:base_)?prefix|['\"]<python-env>)|"
                                         r"OCTAVE_HOME['\"]?\s*\]\s*=\s*sys\.(?:base_)?prefix", code_txt))
    info["rerun_rewrites"] = [f for f in RERUN_FILES if f in code_txt and (f"repro/{f}" in files or f == "diagnostics.json")]
    try:
        rs = json.loads(files.get("repro/results.json", b"{}").decode("utf-8"))
        info["results_status"] = str(rs.get("status")) if isinstance(rs, dict) and rs.get("status") else None
    except Exception:
        info["results_status"] = None
    # IES134: the ordered commands that produced ies134_results.json, and the other entry scripts
    seq_detail = {}
    info["ies134_steps"], info["ies134_others"] = ies134_sequence(files, seq_detail) if info["has_ies134"] else ([], [])
    info["ies134_drivers"] = seq_detail.get("drivers") or {}
    # folders the code writes into that were left out as intermediate data: the README creates them first
    inter = [o["path"].rstrip("/") for o in omitted if o["reason"] == R_INTERMEDIATE]
    info["mkdir_repro"] = [d[len("repro/"):] for d in inter if d.startswith("repro/")
                           and d[len("repro/"):].split("/")[0] not in ("code",)]
    info["mkdir_ies134"] = [d[len("ies134/"):] for d in inter if d.startswith("ies134/") and "/kit/" not in d]
    info["dataset_derived"] = [d for d in info.get("dataset_derived") or [] if d["path"] in files]
    info["paper_inputs"], info["platform_data"] = classify_data(files, info.get("work_inputs") or (),
                                                                [d["path"] for d in info["dataset_derived"]])
    # requirements: repro/ and ies134/ separately, the top level is their union; only installable index packages
    pyf = {r: b for r, b in files.items() if r.endswith(".py")}
    local = local_modules(pyf)
    # the stdcases loader imports numpy / pandas / pandapower lazily per loader function: count what the code calls
    scan = {r: b for r, b in pyf.items() if "/stdcases/" not in "/" + r}
    std_mods = info.get("stdcases_mods") or []
    std_r = [m for m in std_mods if any(x.startswith("repro/") for x in info.get("stdcases_loader") or [])]
    std_i = [m for m in std_mods if any(x.startswith("ies134/") for x in info.get("stdcases_loader") or [])]
    mods_r = sorted(set(third_party_imports({r: b for r, b in scan.items() if r.startswith("repro/")}, local)) | set(std_r))
    mods_i = sorted(set(third_party_imports({r: b for r, b in scan.items() if r.startswith("ies134/")}, local)) | set(std_i))
    mods = sorted(set(mods_r) | set(mods_i))
    versions = (versions_fn or resolve_versions)(mods)
    kept, dropped = installable(mods, versions)
    env_label = cfg.get("env_label") or f"ai4r-batch 环境（Python {sys.version.split()[0]}）"
    m_r = any(r.endswith(".m") and r.startswith("repro/code/") and r not in std_paths for r in files)
    m_i = any(r.endswith(".m") and r.startswith("ies134/") and not r.startswith("ies134/kit/") for r in files)
    info["req_repro"] = any(r.startswith("repro/") for r in pyf)
    info["req_ies134"] = info["has_ies134"] and any(r.startswith("ies134/") for r in pyf)
    gen = {
        "requirements.txt": requirements_text(mods, versions, env_label, info["has_m"], python=info["python"]).encode("utf-8"),
        "LICENSE": (cfg.get("license_text") or "Apache License 2.0\n").encode("utf-8"),
    }
    if info["req_repro"]:
        gen["repro/requirements.txt"] = requirements_text(mods_r, versions, env_label, m_r, scope="repro/",
                                                          python=info["python"]).encode("utf-8")
    if info["req_ies134"]:
        gen["ies134/requirements.txt"] = requirements_text(mods_i, versions, env_label, m_i, scope="ies134/",
                                                           python=info["python"]).encode("utf-8")
    info["has_use_script"] = bool(info["has_ies134"] and info.get("kit_data_items"))
    if info["has_use_script"]:
        gen["ies134/use_ies134_data.py"] = USE_IES134_DATA.replace(
            "__ITEMS__", json.dumps(info["kit_data_items"], ensure_ascii=False, indent=4)).encode("utf-8")
    files.update(gen)
    files["NOTICE"] = paper_notice(cfg, info, files).encode("utf-8")
    info["files_shipped"] = set(files)
    files["README.md"] = paper_readme(cfg, info).encode("utf-8")
    _clean_all(files, omitted, report=scrubbed)  # the generated texts too (meta could carry anything)
    for must in ("README.md", "LICENSE", "NOTICE"):
        if must not in files:
            raise SystemExit(f"generated {must} failed the scan")
    files["MANIFEST.sha256"] = manifest_text(files).encode("utf-8")
    root = f"{cfg['key']}_repro"
    out = Path(cfg["out_zip"]) if os.path.isabs(cfg["out_zip"]) else Path(os.path.expanduser("~")) / cfg["out_zip"]
    out.parent.mkdir(parents=True, exist_ok=True)
    sha, nbytes = write_zip(out, root, files)
    probs = verify_zip(out, root)
    return {"key": cfg["key"], "zip": str(out), "sha256": sha, "bytes": nbytes, "files": len(files),
            "uncompressed": sum(len(b) for b in files.values()), "omitted": omitted, "scrubbed": scrubbed,
            "problems": probs, "ies134_data": bool(info["ies134_data_shipped"]), "has_ies134": info["has_ies134"],
            "round": (cfg.get("best") or {}).get("tag"), "python": sys.version.split()[0],
            "requirements": [f"{versions[m][0]}=={versions[m][1]}" for m in kept],
            "requirements_dropped": dropped,
            "notes": {**{k: info[k] for k in ("needs_paper_text", "needs_supplied", "reads_targets", "outside_refs",
                                              "octave_home",
                                              "has_m", "repro_entry", "ies134_method", "results_status",
                                              "needs_targets")},
                      "author_content": info.get("author_content"), "gpl": info.get("gpl"),
                      "author_code": info.get("author_code"), "transcripts": info.get("transcripts"),
                      "stdcases_loader": info.get("stdcases_loader"), "relocated": info.get("relocated"),
                      "ies134_steps": info.get("ies134_steps"), "ies134_drivers": info.get("ies134_drivers"),
                      "supplied_refs": [{k: v for k, v in x.items() if k != "datasets"} for x in info["supplied_refs"]],
                      "ies134_paper_readers": info.get("ies134_paper_readers"),
                      "audit_excluded": [x["id"] for x in info.get("audit_excluded") or []],
                      "dataset_derived": [d["path"] for d in info.get("dataset_derived") or []],
                      "vendor_refs_missing": vendor_refs_missing(files),
                      "ies134_data_files": len(info["ies134_data_shipped"])}}


def remote_main(cfg_b64: str):
    cfg = json.loads(base64.b64decode(cfg_b64).decode("utf-8"))
    res = build_paper(cfg)
    print("PKGRESULT " + json.dumps(res, ensure_ascii=False))


# =================================================================================================================
# case packages (built locally from the solve job)
# =================================================================================================================
STAGED_KEY = re.compile(r"^[A-Z0-9]{8}(?:_[a-z0-9]+)?$")
DATASET_RX = re.compile(r"(?:Mendeley|Zenodo|figshare|Dryad|IEEE DataPort|Kaggle)[^，。,;；\n)）]{0,60}|"
                        r"https?://(?:data\.mendeley\.com|zenodo\.org|doi\.org/10\.17632)/[^\s)）\]]+", re.I)
DIGITISED_RX = re.compile(r"(?i)digiti[sz](?:ed|ing|ation)|read (?:off|from) (?:the )?fig|数字化(?:读取|提取)|读图|从图中读取")


def _dedupe_bib(chunks, kind):
    out, seen = [], set()
    for c in chunks:
        if kind == "bib":
            entries = re.split(r"(?m)^(?=@)", c)
            for e in entries:
                e = e.strip()
                if not e:
                    continue
                m = re.match(r"@\w+\s*\{\s*([^,\s]+)", e)
                k = (m.group(1) if m else e[:80]).lower()
                if k in seen:
                    continue
                seen.add(k)
                out.append(e)
        else:
            for e in re.split(r"(?m)^ER\s+-.*$", c):
                e = e.strip()
                if not e:
                    continue
                m = re.search(r"(?m)^(?:DO|TI)\s+-\s+(.+)$", e)
                k = (m.group(1).strip() if m else e[:80]).lower()
                if k in seen:
                    continue
                seen.add(k)
                out.append(e + "\nER  - ")
    return ("\n\n" if kind == "bib" else "\n\n").join(out) + "\n" if out else ""


WORK_REF = re.compile(r"(?<![\w/.-])(?:\./)?work/[\w.*/-]*[\w*]")


def collect_case(case: dict, job_dir: Path, points: dict, stage_meta=None):
    """Files of a case package.  case: batch_runs/solver/cases/<id>.json; job_dir: batch_runs/solve/<job>;
    points: the three-point question {object, scene, goal} or {}; stage_meta: {KEY: meta} of staged papers."""
    job_dir = Path(job_dir)
    out_dir = job_dir / "out"
    files, omitted = {}, []
    info = {"omitted": omitted}

    def omit(path, reason):
        omitted.append({"path": path, "reason": reason})

    def read(p: Path):
        try:
            return p.read_text(encoding="utf-8")
        except Exception:
            return None

    # question.md
    title = case.get("title") or case.get("id")
    users = sorted([e for e in case.get("events") or [] if e.get("kind") == "user"], key=lambda e: e.get("turn") or 0)
    q = [f"# {title}", ""]
    if points:
        q += ["## 题目（三点式）", f"- **研究对象**：{points.get('object', '')}", f"- **场景需求**：{points.get('scene', '')}",
              f"- **研究目标**：{points.get('goal', '')}", ""]
    q += ["## 原始提问", case.get("problem") or (users[0].get("text") if users else ""), ""]
    follow = [e for e in users if (e.get("turn") or 0) > 0]
    if follow:
        q.append("## 追问")
        for e in follow:
            q += [f"### 第 {e.get('turn')} 轮", e.get("text") or "", ""]
    files["question.md"] = "\n".join(q).encode("utf-8")
    # answer.md
    main = None
    for n in ("solution_pub.md", "solution.public.md"):
        if (out_dir / n).is_file():
            main = read(out_dir / n)
            info["answer_src"] = n
            break
    a = [f"# {title}：回答", ""]
    full = (out_dir / "record.json").is_file()   # a case solved, computed and evaluated by all seven agents
    if full and not main:
        main = read(out_dir / "report.md")
        info["answer_src"] = "report.md"
    info["full"] = full
    if main:
        a += [main.strip(), ""]
    turns_dir = out_dir / "turns"
    turn_dirs = sorted((d for d in turns_dir.iterdir() if d.is_dir() and re.match(r"T\d+$", d.name)),
                       key=lambda d: int(d.name[1:])) if turns_dir.is_dir() else []
    utext = {e.get("turn"): e.get("text") for e in follow}
    for d in turn_dirs:
        t = read(d / "answer.public.md") or read(d / "answer_pub.md")
        if not t:
            continue
        n = int(d.name[1:])
        a += [f"---", "", f"## 追问 {d.name}", ""]
        if utext.get(n):
            a += ["> " + utext[n].replace("\n", "\n> "), ""]
        a += [t.strip(), ""]
    if main or turn_dirs:
        files["answer.md"] = "\n".join(a).encode("utf-8")
    info["answer_work_refs"] = []
    info["n_turns"] = len(turn_dirs)
    # references
    for kind in ("bib", "ris"):
        chunks = []
        for p in [out_dir / f"requested.{kind}"] + [d / f"requested.{kind}" for d in turn_dirs]:
            t = read(p) if p.is_file() else None
            if t and t.strip():
                chunks.append(t)
        txt = _dedupe_bib(chunks, kind)
        if txt:
            files[f"references.{kind}"] = txt.encode("utf-8")
    # files of other papers the solve staged (work/stage/<KEY>/: their platform reproduction code and data): never
    # shipped, neither from the stage folder nor as a copy elsewhere in the job
    stage_dir = job_dir / "work" / "stage"
    staged = sorted(d.name for d in stage_dir.iterdir() if d.is_dir()) if stage_dir.is_dir() else []
    staged_hashes = set()
    for d in [stage_dir] if stage_dir.is_dir() else []:
        for root, _dirs, fns in os.walk(d, followlinks=False):
            for fn in fns:
                p = Path(root) / fn
                try:
                    if not p.is_symlink() and p.stat().st_size <= 20 * 1024 * 1024:
                        staged_hashes.add(sha256_file(p))
                except OSError:
                    pass
    seen_hash = {}
    # attachments are shipped only when they are the sample data of the site; somebody's own files never are, nor a copy
    mine = {sha256_file(p) for p in EXAMPLES.rglob("*") if p.is_file()} if EXAMPLES.is_dir() else set()
    own = {sha256_file(p) for p in (job_dir / "input").rglob("*") if p.is_file() and not p.is_symlink()} - mine \
        if (job_dir / "input").is_dir() else set()

    def staged_like(rel):
        """A folder laid out like a staged paper (a paper key holding work/code, rounds/ or ies134/method)."""
        parts = rel.split("/")
        for i, part in enumerate(parts[:-1]):
            if STAGED_KEY.match(part):
                rest = "/".join(parts[i + 1:])
                if rest.startswith(("work/code/", "rounds/", "ies134/", "code/")) or part in staged:
                    return True
        return False

    def add(dst, p: Path, src_rel):
        try:
            size = p.stat().st_size
        except OSError:
            return
        if size > MAX_FILE:
            omit(dst, R_BIG)
            return
        data = p.read_bytes()
        h = sha256(data)
        if h in staged_hashes or staged_like(src_rel):
            omit(dst, R_STAGED)
            return
        if h in own:
            omit(dst, R_USER)
            return
        if dst.startswith("code/") and h in seen_hash:
            omit(dst, R_DUP + f"（{seen_hash[h]}）")
            return
        if PurePosixPath(dst).suffix.lower() not in (".md", ".rst") and not LICENCE_NAME.match(p.name):
            t = _text_of(p.name, data)
            if t is not None and GPL_HEADER.search(t[:6000]):
                omit(dst, R_GPL)
                return
        seen_hash.setdefault(h, dst)
        files[dst] = data

    if full:
        up = sorted(p for p in (job_dir / "input/attachments").glob("*") if p.is_file())
        info["samples"] = bool(up) and all(sha256_file(p) in mine for p in up)
        if info["samples"]:
            for p in up:
                add(f"data/{p.name}", p, f"input/attachments/{p.name}")
            if (out_dir / "work/case/case.json").is_file():
                add("code/out/work/case/case.json", out_dir / "work/case/case.json", "out/work/case/case.json")
        for n in ("work/results.json", "evaluation.json", "rerun.json"):
            if (out_dir / n).is_file():
                add("results/" + n.rsplit("/", 1)[-1], out_dir / n, "out/" + n)
    # figures: out/**/*.png|svg|csv
    for rel, p in walk(out_dir, case=True):
        if full and rel.startswith("rounds/"):   # an earlier round that the evaluation sent back
            continue
        if not rel.lower().endswith((".png", ".svg", ".csv")) or file_excluded(rel.rsplit("/", 1)[-1]):
            continue
        parts = rel.split("/")
        if parts[0] == "turns" and len(parts) >= 3:
            dst = "/".join([parts[1]] + [x for x in parts[2:-1] if x != "figures"] + [parts[-1]])
        else:
            dst = "/".join([x for x in parts[:-1] if x != "figures"] + [parts[-1]])
        add("figures/" + dst, p, "out/" + rel)
    # code: the case's own simulation code (.py/.m/.jl) from out/ and the job's own work/ folders; never work/stage/
    for sub in ("work", "out"):
        for rel, p in walk(job_dir / sub, case=True, skip_dirs={"stage"} if sub == "work" else ()):
            if PurePosixPath(rel).suffix.lower() not in CODE_EXT or file_excluded(rel.rsplit("/", 1)[-1]):
                continue
            if full and rel.startswith("rounds/"):
                continue
            add(f"code/{sub}/{rel}", p, f"{sub}/{rel}")
    for k in staged:
        omit(f"work/stage/{k}/", R_STAGED)
    info["staged"] = staged
    info["stage_meta"] = {k: (stage_meta or {}).get(k) or {} for k in staged}
    # user-attached files (follow-up turns) and the data sets they name
    att = []
    for e in users:
        fl = e.get("files") or []
        if isinstance(fl, str):
            try:
                fl = json.loads(fl.replace("'", '"'))
            except Exception:
                fl = [fl]
        for f in fl if isinstance(fl, list) else []:
            if not info.get("samples"):
                att.append({"turn": e.get("turn"), "file": PurePosixPath(str(f)).name})
    info["attachments"] = att
    utext = "\n".join(str(e.get("text") or "") for e in users) + "\n" + str(case.get("problem") or "")
    info["datasets"] = sorted(set(m.group(0).strip() for m in DATASET_RX.finditer(utext)))
    info["digitised"] = sorted(r for r, b in files.items() if not r.endswith((".md", ".png", ".svg"))
                               and (DIGITISED_RX.search(r) or DIGITISED_RX.search(b[:20000].decode("utf-8", "ignore"))))
    # the answer names files of the solve's working folders (work/T1/run_final.py, work/T1/*.log): they are not shipped
    if "answer.md" in files:
        ans = files["answer.md"].decode("utf-8", "ignore")
        refs = sorted(set(m.group(0).rstrip(".,;:)）]") for m in WORK_REF.finditer(ans)))
        shipped = {r[len("code/"):] for r in files if r.startswith("code/")}
        info["answer_work_refs"] = [x for x in refs if x not in shipped]
        if info["answer_work_refs"]:
            ans = ans.rstrip() + "\n\n---\n\n> **关于回答中提到的文件**：回答中引用的求解工作目录文件（" + "、".join(
                f"`{x}`" for x in info["answer_work_refs"][:12]) + ("等" if len(info["answer_work_refs"]) > 12 else "") + \
                "）是计算服务器上求解时的工作文件，未包含在本案例资料包中；本包只含 README 中列出的文件。\n" \
                "> Files of the solve's working folders named in this answer (work/...) are not included in this package.\n"
            files["answer.md"] = ans.encode("utf-8")
    allt = utext + "\n".join(b.decode("utf-8", "ignore") for r, b in files.items() if r.endswith(".md"))
    info["mentions_ies134"] = bool(re.search(r"(?i)IES[- ]?134", allt)) or bool(staged)
    info["points"] = points
    return files, omitted, info


def case_readme(case: dict, info: dict, files: dict) -> str:
    cid, title = case.get("id"), case.get("title") or case.get("id")
    pts = info.get("points") or {}
    summary = (case.get("tagline") or "").strip()
    if not summary:
        a = files.get("answer.md", b"").decode("utf-8", "ignore")
        body = [l.strip() for l in a.splitlines() if l.strip() and not l.startswith(("#", ">", "|", "-", "```", "---"))]
        summary = (body[0] if body else "")[:400]
    hl = case.get("highlights") or []
    figs = sorted(r for r in files if r.startswith("figures/"))
    code = sorted(r for r in files if r.startswith("code/"))
    has_refs = "references.bib" in files or "references.ris" in files
    sim = info.get("sim") if any(r.startswith("sim/") for r in files) else None
    have = ["题目"] + (["智能体给出的回答"] if "answer.md" in files else []) + \
        (["回答引用的参考文献题录"] if has_refs else []) + (["图表与数据文件"] if figs else []) + \
        (["本案例的仿真代码"] if code else []) + (["可在本地重跑的仿真验证（代码、结果与图）"] if sim else [])
    have_en = ["the question"] + (["the agent's public answer (first turn and follow-ups)"] if "answer.md" in files
                                  else []) + \
        (["the bibliographic records of the references it cites"] if has_refs else []) + \
        (["its figures and data files"] if figs else []) + (["the case's own simulation code"] if code else []) + \
        (["a verification simulation you can re-run locally (sim/: code, results, figures)"] if sim else [])
    L = [f"# {title}（案例资料包 {cid}）", "",
         "> Paper-to-Engineering 工程问题求解案例：" + "、".join(have) + "。回答由平台智能体生成"
         + ("，代码在计算服务器上实际运行" if code else "，所依据的计算在计算服务器上运行")
         + "；文献全文与 PDF 不在包内。", "",
         "## 题目"]
    if pts:
        L += [f"- 研究对象：{pts.get('object', '')}", f"- 场景需求：{pts.get('scene', '')}", f"- 研究目标：{pts.get('goal', '')}"]
    else:
        L.append((case.get("problem") or "")[:600])
    L += ["", "## 求解", f"- 模型：{engine_label(case.get('engine')) or '—'}", f"- 对话轮数：首轮 + {info.get('n_turns', 0)} 轮追问"]
    if summary:
        L += [f"- 回答要点：{summary}"]
    for h in hl[:5]:
        if isinstance(h, str):
            L.append(f"  - {h}")
        elif isinstance(h, dict) and (h.get("text") or h.get("zh")):
            L.append(f"  - {h.get('text') or h.get('zh')}")
    if info.get("staged"):
        L.append("- 求解时调用了平台方法库中这些论文的复现代码：" + "、".join(f"`{k}`" for k in info["staged"])
                 + "（代码不在本包内，见网站上对应论文的复现资料包）")
    L += ["", "## 文件", "- `question.md`：题目（三点式）、原始提问与追问",
          "- `answer.md`：回答全文（首轮与各轮追问的公开版）" if "answer.md" in files else "- 无公开回答",
          ("- `references.bib` / `references.ris`：回答引用的参考文献题录（可导入 Zotero / EndNote）"
           if "references.bib" in files or "references.ris" in files else "- 本案例没有单独的参考文献题录"),
          *(["- `data/`：题目附带的算例数据"] if info.get("samples") else []),
          *(["- `results/`：全部计算结果、四级评价和独立重跑记录"] if info.get("full") else []),
          f"- `figures/`：{len(figs)} 个图表与数据文件（按轮次分目录）" if figs else "- 无图表文件",
          f"- `code/`：{len(code)} 个本案例自己的仿真代码文件" if code
          else "- 求解时的工作代码在计算服务器上运行，未随包分发" + ("（图表与数据由该运行生成）" if figs else ""),
          ]
    if sim:
        L += ["- `sim/`：仿真验证。`sim.py` 为唯一入口，`results.json` 为结果，`figures/` 为结果图，"
              "`requirements.txt` 为依赖，`README.md` 为系统、假设、方法与对照的说明"]
    L += ["- `MANIFEST.sha256`：文件哈希；`LICENSE` / `NOTICE`：许可与来源说明"]
    if sim:
        st = SIM_STATUS_ZH.get(sim.get("status"), "")
        rt = sim.get("runtime_s")
        L += ["", "## 仿真验证" + (f"（{st}）" if st else "")]
        if sim.get("title_zh"):
            L.append(f"- 内容：{_short(str(sim['title_zh']).replace('%%', '%'), 120)}")
        if sim.get("system_zh"):
            L.append(f"- 系统：{_short(str(sim['system_zh']).replace('%%', '%'), 220)}")
        if sim.get("method_zh"):
            L.append(f"- 方法：{_short(str(sim['method_zh']).replace('%%', '%'), 220)}")
        if sim.get("baseline_zh"):
            L.append(f"- 对照：{_short(str(sim['baseline_zh']).replace('%%', '%'), 220)}")
        if sim.get("conclusion_zh"):
            L.append(f"- 结论：{_short(str(sim['conclusion_zh']).replace('%%', '%'), 400)}")
        L += ["", "运行（Python ≥ 3.9，只依赖 numpy、scipy、matplotlib）：", "", "```bash", "cd sim",
              "pip install -r requirements.txt",
              "python sim.py" + (f"      # 约 {max(1, round(rt))} s，重写 results.json 与 figures/" if isinstance(rt, (int, float)) else ""),
              "```", ""]
        pk = sim.get("packages") if isinstance(sim.get("packages"), dict) else {}
        env = ([f"Python {sim['python']}"] if isinstance(sim.get("python"), str) else []) + \
            [f"{k} {v}" for k, v in pk.items() if isinstance(k, str) and isinstance(v, str)]
        L.append((f"在与包内结果相同的环境（{'、'.join(env[:6])}）下重跑，`results.json` 与包内一致（运行时间除外）；"
                  "依赖版本不同时，迭代次数与末位数值可能略有不同。" if env else
                  "重跑会重写 `results.json` 与 `figures/`。") + "系统数据与全部假设见 `sim/README.md`。")
    if code and info.get("samples") and "code/out/work/code/run_case.py" in files:
        L += ["", "## 运行代码", "", "```bash", "pip install -r requirements.txt", "cd code", "mkdir -p out/work/figures",
              "python out/work/code/run_case.py", "```", "",
              "Python >= 3.11。输入为 `code/out/work/case/case.json`（由 `data/` 整理），结果写入 `code/out/work/results.json` 和 "
              "`code/out/work/figures/`，与 `results/results.json` 一致（运行时间和舍入误差除外）。"]
    elif code:
        L += ["", "## 运行代码", "代码按求解时的工作目录布局保存，Python >= 3.11，`pip install -r requirements.txt`"
              "（只列 PyPI 上可安装的包）。部分脚本读取求解时的输入或平台工具包（未随包分发），单独运行时请按报错补齐路径。"]
    if info.get("attachments"):
        L += ["", "## 用户附件", "追问时用户附上的文件（未随包分发；相关结果按其原始条款使用，见 NOTICE）："]
        L += [f"- 第 {a.get('turn')} 轮：`{a.get('file')}`" for a in info["attachments"]]
    if info.get("mentions_ies134"):
        L += ["", f"IES134 系统出处：{IES134_CITE_ZH}；使用其数据或基于它的结果时请引用该文。"]
    if info.get("omitted"):
        L += ["", "## 未包含的文件", _md_list(info["omitted"])]
    if info.get("answer_work_refs"):
        L += ["", "回答中提到的求解工作目录文件（" + "、".join(f"`{x}`" for x in info["answer_work_refs"][:8])
              + ("等" if len(info["answer_work_refs"]) > 8 else "") + "）未随包分发，answer.md 末尾有同样的说明。"]
    L += ["", "## English",
          f"Paper-to-Engineering solve case {cid}: " + ", ".join(have_en) + ". "
          + ("Code of other papers' platform reproductions that the solve called is not included. " if info.get("staged")
             else "")
          + ("The answer and code were generated by the platform's agents and run on the platform's compute server; "
             if code else "The answer was generated by the platform's agents from computations run on the platform's "
             "compute server" + ("; " if sim else " (that working code is not included); "))
          + ("sim/ holds the verification simulation: run `cd sim && pip install -r requirements.txt && python sim.py`; "
             if sim else "")
          + ("work/ files named in the answer are not included; " if info.get("answer_work_refs") else "")
          + "paper full texts and PDFs are not included. Platform-generated content: Apache-2.0 (LICENSE); see NOTICE.",
          ""]
    return "\n".join(L)


def case_notice(case: dict, info: dict, files=None) -> str:
    files = files or {}
    made = ["Answer text"] + [x for x, pre in (("figures", "figures/"), ("simulation code", "code/"),
                                               ("the verification simulation in sim/ (code, results, figures)", "sim/"))
                              if any(r.startswith(pre) for r in files)]
    L = [f"Paper-to-Engineering solve case {case.get('id')} (agent-written answer"
         + (" and code)" if any(r.startswith("code/") for r in files) else ")"),
         "Copyright 2026 the Paper-to-Engineering contributors (孙秋野课题组).", "",
         (made[0] if len(made) == 1 else ", ".join(made[:-1]) + " and " + made[-1])
         + " generated by the platform: Apache License 2.0 (see LICENSE).",
         "references.bib / references.ris: bibliographic records (facts) of the cited works; the works themselves are "
         "not included and keep their publishers' terms.", ""]
    third = []
    if info.get("attachments") or info.get("datasets"):
        third.append("- Files the user attached to the follow-up turns (not included): "
                     + ", ".join(f"turn {a.get('turn')}: {a.get('file')}" for a in info.get("attachments") or [])
                     + (("; data set(s) named in the question: " + "; ".join(info["datasets"])) if info.get("datasets") else "")
                     + ". Figures, tables and numbers of those turns derived from them follow the terms of the "
                     "original file or data set (see its source); the files themselves are not redistributed here.")
    if info.get("digitised"):
        third.append("- Points digitised by the platform from published figures (paper-derived inputs, not the authors' "
                     "data files): " + ", ".join(info["digitised"][:20]))
    if any(r.startswith("sim/") for r in files):
        third.append("- sim/: the public test-system data embedded in sim.py (network and load data of published "
                     "benchmark systems) keep their own licences; sources and licences are listed in sim/README.md.")
    if info.get("mentions_ies134"):
        third.append(f"- IES134 system: {IES134_CITE_EN}. Results computed on IES134 are included only as figures / "
                     "tables of this case; please cite that paper when you use them.")
    if third:
        L.append("Third-party material:")
        L += third
        L.append("")
    if info.get("staged"):
        L.append("The solve called the platform reproductions (not the authors' source code) of these papers; their "
                 "code and data are NOT included in this package (see each paper's own download package):")
        for k in info["staged"]:
            m = info["stage_meta"].get(k) or {}
            L.append(f"- {k}: {cite_line(m) if m else 'see the Paper-to-Engineering paper page'}")
        L.append("")
    return "\n".join(L)


SIM_TOP = ("sim.py", "README.md", "results.json", "requirements.txt")
SIM_FIG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}\.png")
SIM_STATUS_ZH = {"pass": "仿真通过", "partial": "部分通过", "fail": "未通过"}


def collect_sim(sim_dir):
    """The case's verification simulation (cases/engineering_sims/<case_id>/): {sim/<rel>: bytes} of the whitelisted
    files (sim.py, README.md, results.json, requirements.txt, figures/*.png) and the parsed results.json; ({}, None)
    when the folder or its results.json is missing.  Symlinks and files over MAX_FILE are skipped."""
    d = Path(sim_dir) if sim_dir else None
    if d is None or d.is_symlink() or not d.is_dir():
        return {}, None
    files = {}

    def take(rel, p: Path):
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE:
                return
            files["sim/" + rel] = p.read_bytes()
        except OSError:
            pass
    for n in SIM_TOP:
        take(n, d / n)
    fd = d / "figures"
    if fd.is_dir() and not fd.is_symlink():
        for p in sorted(fd.iterdir()):
            if SIM_FIG.fullmatch(p.name):
                take("figures/" + p.name, p)
    res = jload(d / "results.json") if "sim/results.json" in files else None
    if not isinstance(res, dict) or "sim/sim.py" not in files:
        return {}, None
    return files, res


def build_case(case: dict, job_dir, points: dict, out_zip, license_text: str, versions_fn=None, stage_meta=None,
               secrets=(), sim_dir=None):
    files, omitted, info = collect_case(case, job_dir, points, stage_meta)
    scrubbed = []
    _clean_all(files, omitted, secrets=secrets, report=scrubbed)
    _soft_cap(files, omitted)
    sim_files, sim_res = collect_sim(sim_dir)
    files.update(sim_files)   # after the soft cap: the simulation is always shipped whole (it is small)
    info["sim"] = sim_res
    files["README.md"] = case_readme(case, info, files).encode("utf-8")
    files["NOTICE"] = case_notice(case, info, files).encode("utf-8")
    files["LICENSE"] = license_text.encode("utf-8")
    mods = third_party_imports({r: b for r, b in files.items() if r.endswith(".py") and not r.startswith("sim/")})
    dropped = []
    if mods or any(r.startswith("code/") for r in files):
        vers = (versions_fn or resolve_versions)(mods) if mods else {}
        _kept, dropped = installable(mods, vers)
        files["requirements.txt"] = requirements_text(mods, vers, "ai4r-batch 环境（计算服务器）",
                                                      any(r.endswith(".m") for r in files)).encode("utf-8")
    _clean_all(files, omitted, secrets=secrets, report=scrubbed)
    files["MANIFEST.sha256"] = manifest_text(files).encode("utf-8")
    root = f"{case['id']}_case"
    sha, nbytes = write_zip(out_zip, root, files)
    probs = verify_zip(out_zip, root, secrets=secrets)
    return {"case": case["id"], "zip": str(out_zip), "sha256": sha, "bytes": nbytes, "files": len(files),
            "uncompressed": sum(len(b) for b in files.values()), "omitted": omitted, "scrubbed": scrubbed,
            "problems": probs, "n_code": sum(1 for r in files if r.startswith("code/")),
            "n_figures": sum(1 for r in files if r.startswith("figures/")), "requirements_dropped": dropped,
            "staged": info.get("staged"), "attachments": info.get("attachments"), "digitised": info.get("digitised"),
            "ies134_data": False, "n_sim": sum(1 for r in files if r.startswith("sim/")),
            "sim_status": (sim_res or {}).get("status")}
