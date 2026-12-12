#!/usr/bin/env python3
"""Export a read-only public snapshot of the Paper-to-Engineering v2 site (for ModelScope Studio / 魔搭创空间).

The exporter crawls the *running* local studio server (default http://127.0.0.1:8780) with GET requests only and
writes what the public pages need into a snapshot tree:

    <out>/snapshot/manifest.json           url path -> {file, type, sha256, bytes}
    <out>/snapshot/site/...                 the responses (API JSON stored as <url path>.json)
    <out>/snapshot.zip                      the same tree, read directly by deploy/modelscope_studio/app.py
    <out>/upload_gradio/                    flat folder to upload for the Gradio-SDK route (app.py + snapshot.zip)
    <out>/upload_static/                    optional (--static-site): tree for the Static-SDK route (nginx, git push)
    <out>/export_report.json                counts, sizes, skipped/missing files, privacy-scan result

Static files (index.html, /assets, /v2/**) are copied from studio/web/static at export time, so a re-export picks
up front-end changes.  Nothing is written to the studio itself.

Excluded by construction: visitor jobs (/api/jobs is exported as []), solve jobs other than the featured cases,
uploads (except the PDFs a featured case lists for preview), logs, codex jsonl, config.json, sealed/prep/targets
directories, paper full texts and PDFs (only /files
routes the server already whitelists are fetched, and solve-job files under search_evidence/, paper_search/,
search_cache/, fulltext/ are never fetched).  Absolute local paths are scrubbed; the export fails if any remain.

Download packages (下载复现资料 / 下载案例资料): for every exported paper and featured case that has a package in the
package store (batch_runs/packages/papers/<KEY>.zip|.json, batch_runs/packages/cases/<CASE_ID>.zip|.json), the zip is
added as the route /files/<KEY>/package.zip or /files/_cases/<CASE_ID>/package.zip.  Every entry inside each zip is
opened and privacy-scanned with the page rules (plus a deny list of entry names such as prompts, logs, paper text);
a hit fails the export.  Packages with the IES134 data (meta ies134_data=true, or raw IES134 files inside) are exported
by default: the user approved their redistribution on 2026-11-27, provided NOTICE carries the credit (DOI
10.7500/AEPS20250627005; a package without it is left out); --no-ies134-data leaves them all out.  Packages larger
than --max-package-mb, a broken zip, a wrong root folder or a MANIFEST.sha256 mismatch are left out with a report
entry, and the exported paper / case JSON then carries "package": null so the page hides the button.

MCP service bundle (MCP 接入 page): when the store holds _mcp/p2e-mcp.zip (+ p2e-mcp.json), or the server offers one
at GET /api/mcp/bundle, the zip is added as /files/_mcp/p2e-mcp.zip and /api/mcp/bundle carries its record; otherwise
/api/mcp/bundle is exported as null and the page shows no download button.  Every entry is scanned as for the
packages (root folder p2e-mcp/, README.md / LICENSE / NOTICE / MANIFEST.sha256, IES134 credit in NOTICE), with a deny
list fitted to a server bundle (the method library .jsonl files and baseline logs / run records are allowed and are
content-scanned).  --max-mcp-mb (default 400) and --no-mcp-bundle leave it out.

Usage:
    python3 tools/export_snapshot.py [--base http://127.0.0.1:8780] [--out DIR] [--static-site] [--png-opt]
                                     [--package-store DIR] [--max-package-mb 30] [--no-packages] [--no-ies134-data]
                                     [--max-mcp-mb 400] [--no-mcp-bundle]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import io
import json
import zlib
import os
import re
import shutil
import subprocess
import stat
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve()
WEB = HERE.parents[1]                       # studio/web
STATIC = WEB / "static"
REPO = HERE.parents[3]                      # ai4r-ies134-batch
DEPLOY = REPO / "deploy" / "modelscope_studio"
DEFAULT_OUT = HERE.parents[4] / "dist" / "modelscope_studio_snapshot"
DEFAULT_PKG_STORE = HERE.parents[4] / "batch_runs" / "packages"

UA = "ai4r-snapshot-exporter/1.0"
READONLY_MSG = "只读演示版，不支持提交"

# solve-job sub-directories that hold fetched web pages / paper texts: never exported
SOLVE_DENY = re.compile(r"^(?:(?:search_evidence|paper_search|search_cache|fulltext|input|library|kit)/|work/(?!figures/[\w.-]+$)|"
                        r"rounds/(?!r\d/figures/[\w.-]+$))", re.I)
SOLVE_EXT = re.compile(r"\.(png|jpe?g|svg|csv|md|json|bib|ris)$", re.I)
FILES_EXT = re.compile(r"\.(png|jpe?g|svg|csv|json|md)$", re.I)
# a paper-relative path the /files route serves (mirrors server.serve_file's whitelist)
FILES_OK = re.compile(r"^(rounds/[^/]+/figures/.+|rounds/[^/]+/(REPORT|ASSUMPTIONS)\.md|ies134/figures/.+|ies134/[^/]+\.md|refined/figures/[^/]+\.png|"
                      r"orig/[^/]+\.(png|jpe?g))$", re.I)
KEY_RE = re.compile(r"\b[A-Z0-9]{8}\b")

# API endpoints the exporter handles itself; any other literal api("/api/...") in app.js is fetched as-is
HANDLED = {"/api/overview", "/api/v2/meta", "/api/v2/papers", "/api/v2/showcase", "/api/compare", "/api/cases",
           "/api/config", "/api/solve", "/api/jobs", "/api/mcp/bundle", "/api/history"}
NEVER = re.compile(r"^/api/(jobs|uploads?|logs?|config|admin|sync|supp-links|history/)\b")
# the only PDFs that may be published: those listed for a featured case (/api/cases/<id> "pdfs"), under these folders
CASE_PDF = re.compile(r"/api/solve/[A-Za-z0-9_]+/upload/(?:(?:supplied|raw|fulltext_pdf)/[^/]+|turns/T\d{1,2}_files/[^/]+)\.pdf", re.I)

# ---- privacy -------------------------------------------------------------------------------------------------
# absolute paths of a local machine or a server account (not URL paths: the char before must not be URL-ish)
ABS_PATH = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[A-Za-z0-9._-]+(?=/|\b)")
ABS_PATH_ANY = re.compile(r"(?<![\w.:/%-])/(?:Users|private/var|private/tmp)/")
HOST_WORDS = re.compile(r"k4080(?:-ts)?|\bef-ts\b", re.I)
PRIVATE_IP = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b")
SECRETISH = re.compile(r"(sk-[A-Za-z0-9_-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16})")
DROP_KEYS = {"host", "compute_host", "mineru_host"}
# package entries only (stricter than the page scan, which keeps its rules unchanged)
SK_KEY = re.compile(r"\bsk-[A-Za-z0-9]{16,}")
SECRET_ASSIGN = re.compile(r"""(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret[_-]?key|client[_-]?secret|"""
                           r"""token|password|passwd)\b["']?\s*[:=]\s*[rbu]?["']([^"'\s]{8,})["']""")
PLACEHOLDER = re.compile(r"^[A-Z_]+$|(?i:x{4,}|\*{4,}|\.\.\.|your|example|placeholder|dummy|changeme|redacted|not[_-]?set)|[<{$%]")


# public wording (rule 2026-11-21): no author-region / own-team labels on any page or in any package (same list as
# studio/web/common.REGION_WORDS and build_mcp_bundle.REGION)
REGION = re.compile(r"大陆以外|境外|境内外|海外作者|国外作者|国内作者|外国作者|作者地区|团队论文")


SIGNED_URL = re.compile(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*(?:X-Amz-|Signature=|[?&]sig=|[?&]token=|access_token=|Expires=)[^\s\"'<>]*", re.I)


def scrub_text(s: str) -> str:
    s = SIGNED_URL.sub(r"\1", s)   # pre-signed download links picked up during web search: keep the URL, drop the credential
    s = ABS_PATH.sub("~", s)
    s = HOST_WORDS.sub("计算服务器", s)
    return PRIVATE_IP.sub("x.x.x.x", s)


def scrub(obj):
    if isinstance(obj, dict):
        return {k: (None if k in DROP_KEYS else scrub(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    if isinstance(obj, str):
        return scrub_text(obj)
    return obj


CRED_KEY = re.compile(r"(?i)key|token|secret|pass|cookie|auth")
KEY_FILE_MAX = 64 * 1024


def _key_file_values(path_str):
    """The credential(s) in a key file named by a config value (platform_keys holds paths of 0600 key files, read by
    studio/web/common.platform_key): the stripped content and each non-empty line.  Memory only."""
    try:
        f = Path(os.path.expanduser(path_str))
        if not f.is_file() or f.stat().st_size > KEY_FILE_MAX:
            return []
        txt = f.read_text(encoding="utf-8", errors="ignore")
    except (OSError, ValueError):
        return []
    return [v for v in [txt.strip()] + [ln.strip() for ln in txt.splitlines()] if len(v) >= 12]


def secret_values(cfg_path=None, environ=None):
    """Credential values of the studio's config.json -- used only to check that none of them appears in the snapshot.
    Every string leaf whose key or any ancestor key looks credential-like (key / token / secret / pass / cookie / auth,
    e.g. platform_keys.kimi); a leaf that is a file path contributes the key file's content instead; plus the
    AI4R_PLATFORM_KEY_* environment values.  The values are never printed or written anywhere."""
    p = Path(cfg_path) if cfg_path else WEB / "config.json"
    out = set()
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}

    def walk(x, cred=False):
        if isinstance(x, dict):
            for kk, v in x.items():
                walk(v, cred or bool(CRED_KEY.search(str(kk))))
        elif isinstance(x, list):
            for v in x:
                walk(v, cred)
        elif isinstance(x, str) and cred:
            v = x.strip()
            if v.startswith(("/", "~")) or re.match(r"[A-Za-z]:[\\/]|\\\\", v):  # POSIX, ~ or Windows path
                out.update(_key_file_values(v))
            elif len(v) >= 12 and not v.startswith("http") and not re.search(r"\s", v):
                out.add(v)
    walk(cfg)
    env = os.environ if environ is None else environ
    out.update(v.strip() for k, v in env.items() if k.startswith("AI4R_PLATFORM_KEY_") and len(v.strip()) >= 12)
    return out


# ---- http ----------------------------------------------------------------------------------------------------
class Fetcher:
    def __init__(self, base, timeout=120):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def get(self, path):
        """GET path (already URL-encoded) -> (status, bytes, content-type)."""
        req = urllib.request.Request(self.base + path, headers={"User-Agent": UA, "Accept": "*/*", "X-AI4R": "1"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read(), r.headers.get("Content-Type") or ""
            except urllib.error.HTTPError as e:
                return e.code, e.read(), e.headers.get("Content-Type") or ""
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 2:
                    raise
                time.sleep(1.5 * (attempt + 1))

    def json(self, path):
        st, body, _ = self.get(path)
        if st != 200:
            raise RuntimeError(f"GET {path} -> HTTP {st}")
        return json.loads(body.decode("utf-8"))


def q(s):
    return urllib.parse.quote(str(s), safe="")


def qpath(rel):
    return "/".join(urllib.parse.quote(p, safe="") for p in str(rel).split("/"))


def norm_rel(base_dir, p):
    """Join a relative link onto base_dir; None for absolute, URL, parent-escaping or odd paths."""
    p = str(p or "").strip().split("#")[0].split("?")[0]
    if not p or "://" in p or p.startswith(("/", "data:", "mailto:")) or "\\" in p or "\x00" in p:
        return None
    parts = []
    for seg in (base_dir + p).split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            return None
        parts.append(seg)
    return "/".join(parts) or None


# ---- the snapshot ------------------------------------------------------------------------------------------------
class Snapshot:
    def __init__(self, out: Path):
        self.out = out
        self.site = out / "snapshot" / "site"
        self.routes = {}
        self.missing = []      # (url, status, why) of speculative or referenced files that the server did not give
        self.skipped = []      # refused by the privacy rules
        self.public_pdfs = set()  # unquoted routes of the featured cases' PDFs (allowed by privacy_scan)
        self.packages = []     # {"route", "kind", "id", "bytes", "files"} of the download packages included
        self.pkg_skipped = []  # {"kind", "id", "reason"} of packages in the store that were left out
        self.pkg_problems = []  # (route!entry, why): privacy hits inside a package zip (fail the export)
        self.mcp = None         # {"route", "bytes", "files"} of the MCP bundle included, or {"left_out": reason}
        self.lock = threading.Lock()

    @staticmethod
    def file_for(url_path):
        p = urllib.parse.unquote(url_path)
        if p == "/" or p == "":
            return "index.html"
        if p.endswith("/"):
            return p.lstrip("/") + "index.html"
        if p.startswith("/api/") and "/file/" not in p and "/upload/" not in p:  # /upload/: a PDF a user handed in
            return p.lstrip("/") + ".json"
        return p.lstrip("/")

    def put(self, url_path, data: bytes, ctype: str, **extra):
        rel = self.file_for(url_path)
        dst = self.site / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        self.routes[urllib.parse.unquote(url_path)] = {"file": rel, "type": ctype, "sha256": hashlib.sha256(data).hexdigest(),
                                                       "bytes": len(data), **extra}

    def put_json(self, url_path, obj):
        self.put(url_path, json.dumps(scrub(obj), ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                 "application/json; charset=utf-8")

    def has(self, url_path):
        return urllib.parse.unquote(url_path) in self.routes


TEXT_TYPES = ("text/", "application/json", "image/svg")


def fetch_file(fx: Fetcher, snap: Snapshot, url, why, speculative=False):
    if snap.has(url):
        return True
    st, body, ct = fx.get(url)
    if st != 200:
        if not speculative:
            snap.missing.append((urllib.parse.unquote(url), st, why))
        return False
    ct = ct or "application/octet-stream"
    if any(ct.startswith(t) for t in TEXT_TYPES):
        body = scrub_text(body.decode("utf-8", errors="replace")).encode("utf-8")
    snap.put(url, body, ct)
    return True


# 仿真验证 figures of a featured case: /files/_cases/<CASE_ID>/sim/<name>.png (server.serve_file whitelists them)
SIM_FIG_ROUTE = re.compile(r"^/files/_cases/([A-Za-z0-9_-]{4,64})/sim/([A-Za-z0-9][A-Za-z0-9_-]{0,80}\.png)$")


def export_case_sim(fx: Fetcher, snap: Snapshot, cid, cd):
    """Fetch the figures named in a case's "sim" field into the snapshot.  A figure the server does not give (or whose
    URL is not the standard route of this case) is dropped from the exported JSON, so the page never shows a broken
    image; a "sim" field without a valid status is exported as null."""
    s = cd.get("sim")
    if not isinstance(s, dict) or s.get("status") not in ("pass", "partial", "fail"):
        if "sim" in cd:
            cd["sim"] = None
        return
    keep = []
    for f in s.get("figures") or []:
        url = f.get("url") if isinstance(f, dict) else None
        m = SIM_FIG_ROUTE.match(url or "")
        if not m or m.group(1) != cid:
            snap.skipped.append((str(url)[:200], "sim figure outside the standard route"))
            continue
        st, body, ct = fx.get(url)
        if st != 200 or not body.startswith(b"\x89PNG\r\n\x1a\n"):
            snap.missing.append((url, st, f"case {cid} sim figure"))
            continue
        snap.put(url, body, "image/png")
        keep.append(f)
    s["figures"] = keep


def md_links(text):
    """Relative image and file links in a markdown answer (what mdWithImgs / reportMd turn into URLs)."""
    out = re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", text)
    out += re.findall(r"\]\(([\w][\w./-]*\.(?:csv|json|md|png|txt|jpe?g|svg))\)", text)
    return out


def paper_files(d):
    """Paper-relative file paths a v2 paper detail payload can make the front end request."""
    rels = set()
    figs = list(d.get("figures") or [])
    rels.update(figs)
    rels.update(d.get("ies134_figures") or [])
    v2 = d.get("v2") or {}
    for p in v2.get("figure_pairs") or []:
        for k in ("repro", "orig"):
            r = p.get(k)
            if not r:
                continue
            if "/" not in r:
                r = next((f for f in figs if f.split("/").pop() == r), None)
            if r:
                rels.add(r)
    topo = v2.get("topology") or {}
    if topo.get("img"):
        rels.add(topo["img"])
    for name, src in (d.get("reports") or {}).items():
        if name in ("REPORT_IES134.md", "ADAPTATION.md") and isinstance(src, str):
            for p in re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", src):
                if re.match(r"^figures/[\w./-]+\.(png|jpe?g|svg)$", p, re.I) and ".." not in p:
                    rels.add("ies134/" + p)
            for p in re.findall(r"\]\(([\w][\w./-]*\.\w{1,5})\)", src):
                if re.match(r"^[\w-]+\.md$", p):
                    rels.add("ies134/" + p)
    return {r for r in rels if isinstance(r, str) and ".." not in r and FILES_OK.match(r) and FILES_EXT.search(r)}


def all_strings(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from all_strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from all_strings(v)
    elif isinstance(x, str):
        yield x


def display_set(cards):
    """Mirror of app.js inDisplay(): the papers the library, dashboard and compare pages show."""
    def leaf(c):
        return (c.get("cls") or {}).get("primary") or ""

    def attempted(c):
        return c.get("final") in ("reproduced", "partial", "failed")
    out = []
    for c in cards:
        if (c.get("meta") or {}).get("dry") or (c.get("meta") or {}).get("variant_of") or c.get("dup_of"):
            continue
        if (c.get("cls") and c.get("show")) or (not c.get("cls") and attempted(c) and leaf(c) != "dispatch"):
            out.append(c["key"])
    return out


def literal_apis(app_js: str):
    return sorted(p for p in set(re.findall(r"""api\(\s*["'](/api/[A-Za-z0-9_./-]+)["']""", app_js)) if not p.endswith("/"))


def copy_static(snap: Snapshot):
    n = 0
    for p in sorted(STATIC.rglob("*")):
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(STATIC).parts) or p.suffix in (".map", ".pyc"):
            continue
        rel = p.relative_to(STATIC).as_posix()
        url = "/" + rel
        if rel == "index.html":
            url = "/"
        elif rel.endswith("/index.html"):
            url = "/" + rel[: -len("index.html")]
        data = p.read_bytes()
        ext = p.suffix.lower()
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
                 ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".woff2": "font/woff2", ".ico": "image/x-icon"}.get(ext, "application/octet-stream")
        snap.put(url, data, ctype)
        if url.endswith("/") and url != "/":
            snap.routes[url.rstrip("/") + "/index.html"] = dict(snap.routes[url])
        n += 1
    return n


def secret_assignment(txt: str) -> bool:
    for m in SECRET_ASSIGN.finditer(txt):
        v = m.group(2)
        if not PLACEHOLDER.search(v):
            return True
    return False


def text_problems(txt: str, secrets, binary=False, strict=False):
    """The page privacy rules applied to one text.  For binary data (decoded as latin-1) only the checks that cannot
    fire by chance on random bytes are run: absolute paths, key-like tokens and the config credential values.
    strict (package entries): also shorter sk- keys and literal api_key / token / password assignments."""
    out = []
    if ABS_PATH_ANY.search(txt) or ABS_PATH.search(txt):
        out.append("absolute local path")
    if not binary and HOST_WORDS.search(txt):
        out.append("compute host name")
    if not binary and PRIVATE_IP.search(txt):
        out.append("private IP address")
    if SECRETISH.search(txt) or (strict and SK_KEY.search(txt)) or (strict and not binary and secret_assignment(txt)):
        out.append("secret-like token")
    if any(s in txt for s in secrets):
        out.append("a credential value from studio config")
    if not binary and REGION.search(txt):
        out.append("author-region wording")
    return out


def privacy_scan(snap: Snapshot, secrets):
    problems = []
    for url, r in snap.routes.items():
        if not any(r["type"].startswith(t) for t in TEXT_TYPES) and not r["type"].startswith("text/javascript"):
            continue
        txt = (snap.site / r["file"]).read_text(encoding="utf-8", errors="replace")
        problems += [(url, why) for why in text_problems(txt, secrets)]
    for url in snap.routes:
        low = url.lower()
        if url in snap.public_pdfs and CASE_PDF.fullmatch(url):
            continue  # a PDF handed to a featured case's job: public on purpose (user decision 2026-11-25)
        if re.search(r"(\.pdf|\.jsonl|/uploads?/|/sealed/|/prep/|/targets?/|/logs?/|config\.json|/fulltext/)", low):
            problems.append((url, "private route"))
    return problems


# ---- download packages ---------------------------------------------------------------------------------------------
MISSING = object()   # the server's JSON has no "package" field at all (older server): fall back to the store
PKG_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$")
PKG_REQUIRED = ("README.md", "MANIFEST.sha256", "LICENSE", "NOTICE")
PKG_ENTRY_MAX = 64 * 1048576          # one entry, uncompressed (the builder caps single files at 5 MB)
# entry names the package policy excludes: paper text and publisher figures, agent prompts and transcripts, logs,
# sealed / prep / hidden-target material, run caches, keys and config
PKG_DENY = re.compile(r"(?i)(\.pdf$|\.jsonl$|\.log$|(^|/)(prompt|brief|FEEDBACK)\.md$|(^|/)last_message\.txt$|"
                      r"(^|/)(sealed|prep|targets?|hidden|logs?|uploads?|fulltext|orig|search_evidence|paper_search|"
                      r"search_cache|runs|outputs|previous|__pycache__|\.cache|\.mplcache|mplconfig|\.venv|octave_home|"
                      r"\.git|\.ssh)/|(^|/)src/paper\.md$|(^|/)src/images/|(^|/)work/paper/|(^|/)config\.json$|"
                      r"(^|/)\.env$|(^|/)(id_rsa|id_ed25519|id_ecdsa)\b|\.(pem|key|p12|pfx)$|_pre_suite)")
# raw IES134 system data: exported by default (approved 2026-11-27) when NOTICE carries the credit; --no-ies134-data
PKG_IES134_RAW = re.compile(r"(?i)((^|/)case_ies134[^/]*\.json$|(^|/)ies134/(kit/)?(conditions|reference)/)")
IES134_CREDIT_DOI = "10.7500/AEPS20250627005"
PKG_STRICT_HOST = re.compile(r"(?i)\bef-ts\b|\bef@[\w.-]+")
CODE_EXT = {".py", ".m", ".jl", ".sh"}
PKG_ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst"}
PKG_BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".npy", ".npz", ".mat",
                  ".pkl", ".pickle", ".h5", ".hdf5", ".xlsx", ".xls", ".docx", ".parquet", ".feather", ".woff",
                  ".woff2", ".ttf", ".otf", ".eps"}


def pkg_route(kind, ident):
    return f"/files/{q(ident)}/package.zip" if kind == "paper" else f"/files/_cases/{q(ident)}/package.zip"


def pkg_download_name(kind, ident):
    return f"P2E_{ident}_repro.zip" if kind == "paper" else f"P2E_{ident}_case.zip"


def _is_text(rel, data: bytes):
    ext = os.path.splitext(rel)[1].lower()
    if ext in PKG_BINARY_EXT:
        return False
    if b"\x00" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def check_package(data: bytes, kind, ident, secrets, allow_ies134=True, label="", root=None, deny=None,
                  code_patterns_ok=False):
    """Open a package zip in memory and check every entry.

    Returns (problems, skip_reason, n_files).  problems are privacy hits [(label!entry, why)] that fail the export;
    skip_reason (str or None) leaves the package out without failing (broken zip, layout, manifest, IES134 data with
    --no-ies134-data or without the IES134 credit in NOTICE).  root / deny override the package root folder and the
    entry deny list (the MCP bundle uses MCP_ROOT / MCP_DENY).  code_patterns_ok (the MCP bundle, as its builder
    does): in source code (.py .m .jl .sh) a path *pattern* such as a regex for /private/var/folders is not a hit when
    the file names no actual home directory (ABS_PATH: /Users/<name>, /home/<name>) and not this machine's home."""
    root = root or f"{ident}_{'repro' if kind == 'paper' else 'case'}/"
    deny = deny or PKG_DENY
    problems = []
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        bad = z.testzip()
    except Exception as e:  # BadZipFile, LargeZipFile, CRC / decompression errors
        return [], f"not a readable zip ({type(e).__name__})", 0
    if bad:
        return [], f"CRC error in entry {bad!r}", 0
    hashes, skip = {}, None
    ies_hits = []
    total = 0
    for i in z.infolist():
        n = i.filename
        where = f"{label}!{n}"
        if n.startswith("/") or "\\" in n or "\x00" in n or ".." in n.split("/") or re.match(r"^[A-Za-z]:", n):
            problems.append((where, "unsafe entry name"))
            continue
        if stat.S_ISLNK(i.external_attr >> 16):
            problems.append((where, "symbolic link in package"))
            continue
        problems += [(where, "entry name: " + why) for why in text_problems(n, secrets, strict=True)]
        if PKG_STRICT_HOST.search(n):
            problems.append((where, "entry name: compute host name"))
        if not n.startswith(root):
            skip = skip or f"entry outside the root folder {root}: {n[:80]}"
            continue
        if i.is_dir():
            continue
        rel = n[len(root):]
        if deny.search(rel):
            problems.append((where, "file excluded by the package policy"))
        if PKG_IES134_RAW.search(rel):
            ies_hits.append(rel)
        if i.file_size > PKG_ENTRY_MAX:
            skip = skip or f"entry larger than {PKG_ENTRY_MAX >> 20} MB: {rel[:80]}"
            continue
        total += i.file_size
        if rel in hashes:
            skip = skip or f"duplicate entry {rel[:80]}"
        body = z.read(i)
        hashes[rel] = hashlib.sha256(body).hexdigest()
        ext = os.path.splitext(rel)[1].lower()
        if ext in PKG_ARCHIVE_EXT:
            skip = skip or f"archive inside the package (cannot be scanned): {rel[:80]}"
            continue
        if _is_text(rel, body):
            txt = body.decode("utf-8")
            whys = text_problems(txt, secrets, strict=True)
            if (code_patterns_ok and "absolute local path" in whys and ext in CODE_EXT and not ABS_PATH.search(txt)
                    and os.path.expanduser("~") not in txt):
                whys.remove("absolute local path")
            if PKG_STRICT_HOST.search(txt):
                whys.append("compute host name")
        else:
            whys = text_problems(body.decode("latin-1"), secrets, binary=True, strict=True)
        problems += [(where, why) for why in whys]
    if ies_hits and not allow_ies134:
        skip = skip or f"--no-ies134-data: contains IES134 data ({len(ies_hits)} file(s), e.g. {ies_hits[0][:80]})"
    elif ies_hits and "NOTICE" in hashes:
        notice = z.read(root + "NOTICE").decode("utf-8", errors="replace")
        if IES134_CREDIT_DOI not in notice:
            skip = skip or (f"IES134 data ({len(ies_hits)} file(s)) without the IES134 credit "
                            f"(DOI {IES134_CREDIT_DOI}) in NOTICE")
    for need in PKG_REQUIRED:
        if need not in hashes:
            skip = skip or f"missing {need}"
    man = z.read(root + "MANIFEST.sha256").decode("utf-8", errors="replace") if "MANIFEST.sha256" in hashes else ""
    listed = 0
    for line in man.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if not m:
            continue
        listed += 1
        p = m.group(2)
        p = p[len(root):] if p.startswith(root) else p[2:] if p.startswith("./") else p
        if p not in hashes:
            skip = skip or f"MANIFEST.sha256 lists a file the zip lacks: {p[:80]}"
        elif hashes[p] != m.group(1).lower():
            skip = skip or f"MANIFEST.sha256 mismatch for {p[:80]}"
    if man and not listed:
        skip = skip or "MANIFEST.sha256 has no sha256 lines"
    return problems, skip, len(hashes)


class Packages:
    """Adds the download packages of the exported papers / cases to the snapshot (see the module docstring)."""

    def __init__(self, store, max_bytes, secrets, fx: Fetcher, allow_ies134=True):
        self.store = Path(store) if store else None
        self.max_bytes = max_bytes
        self.secrets = secrets
        self.fx = fx
        self.allow_ies134 = allow_ies134

    def _skip(self, snap, kind, ident, reason):
        with snap.lock:
            snap.pkg_skipped.append({"kind": kind, "id": ident, "reason": reason})

    def offer(self, snap: Snapshot, kind, ident, api_pkg=MISSING, eligible=True):
        """-> the value for the exported JSON's "package" field (a dict, or None when no package is included)."""
        if self.store is None or api_pkg is None or not eligible or not isinstance(ident, str):
            return None
        if not PKG_ID.match(ident):
            self._skip(snap, kind, ident, "id not usable in a route")
            return None
        route = pkg_route(kind, ident)
        api = api_pkg if isinstance(api_pkg, dict) else {}
        zp = self.store / ("papers" if kind == "paper" else "cases") / f"{ident}.zip"
        meta = {}
        try:
            mp = zp.with_suffix(".json")
            meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
        except (OSError, ValueError):
            meta = {}
        if zp.is_file():
            size = zp.stat().st_size
            if size > self.max_bytes:
                self._skip(snap, kind, ident, f"{mb(size)} MB > --max-package-mb {mb(self.max_bytes)}")
                return None
            data = zp.read_bytes()
        elif api:
            # the server offers a package the local store does not have: take it from the server itself
            if api.get("url") not in (route, urllib.parse.unquote(route)):
                self._skip(snap, kind, ident, f"server package url is not the standard route {route}")
                return None
            if int(api.get("bytes") or 0) > self.max_bytes:
                self._skip(snap, kind, ident, f"{mb(int(api['bytes']))} MB > --max-package-mb {mb(self.max_bytes)}")
                return None
            st, data, _ = self.fx.get(route)
            if st != 200:
                self._skip(snap, kind, ident, f"not in the store and the server gave HTTP {st}")
                return None
            if len(data) > self.max_bytes:
                self._skip(snap, kind, ident, f"{mb(len(data))} MB > --max-package-mb {mb(self.max_bytes)}")
                return None
            meta = {**api, **meta}
        else:
            return None   # no package for this paper / case
        sha = hashlib.sha256(data).hexdigest()
        want = (meta.get("sha256") or api.get("sha256") or "").lower()
        if want and want != sha:
            self._skip(snap, kind, ident, "zip does not match the sha256 in its .json / the API (stale build?)")
            return None
        problems, skip, n_files = check_package(data, kind, ident, self.secrets, self.allow_ies134, label=route)
        if problems:
            with snap.lock:
                snap.pkg_problems.extend(problems)
            return None
        if skip:
            self._skip(snap, kind, ident, skip)
            return None
        if bool(meta.get("ies134_data")) and not self.allow_ies134:
            self._skip(snap, kind, ident, "--no-ies134-data (meta ies134_data=true)")
            return None
        snap.put(route, data, "application/zip", download=pkg_download_name(kind, ident))
        with snap.lock:
            snap.packages.append({"route": urllib.parse.unquote(route), "kind": kind, "id": ident, "bytes": len(data),
                                  "files": n_files})
        out = dict(api)
        out.update(url=route, bytes=len(data), sha256=sha, built=meta.get("built") or api.get("built"),
                   ies134_data=bool(meta.get("ies134_data", api.get("ies134_data", False))))
        return out


# ---- MCP service bundle --------------------------------------------------------------------------------------------
MCP_ROUTE = "/files/_mcp/p2e-mcp.zip"
MCP_API = "/api/mcp/bundle"
MCP_ROOT = "p2e-mcp/"
MCP_DOWNLOAD = "p2e-mcp.zip"
# a server bundle legitimately holds the method library (.jsonl), baseline validation logs and run records: those are
# content-scanned instead of refused by name.  Everything else the package policy refuses stays refused.
MCP_DENY_RE = re.compile(r"(?i)(\.pdf$|(^|/)(prompt|brief|FEEDBACK)\.md$|(^|/)last_message\.txt$|"
                         r"(^|/)(sealed|prep|targets?|hidden|uploads?|fulltext|orig|search_evidence|paper_search|"
                         r"search_cache|previous|__pycache__|\.cache|\.mplcache|mplconfig|\.venv[^/]*|octave_home|\.git|"
                         r"\.ssh|\.pytest_cache)/|(^|/)src/paper\.md$|(^|/)src/images/|(^|/)work/paper/|(^|/)config\.json$|"
                         r"(^|/)\.env$|(^|/)(id_rsa|id_ed25519|id_ecdsa)\b|\.(pem|key|p12|pfx)$|\.pyc$)")
MCP_JSONL_OK = re.compile(r"(?i)(^|/)solver/library/[^/]+\.jsonl$")   # the method library itself; transcripts are .jsonl too


class _McpDeny:
    """Entry deny rule of the MCP bundle (same interface as a compiled pattern: .search(rel))."""
    @staticmethod
    def search(rel):
        return MCP_DENY_RE.search(rel) or (rel.lower().endswith(".jsonl") and not MCP_JSONL_OK.search(rel))


MCP_DENY = _McpDeny()


def common_withdrawn(store):
    """Keys of papers withdrawn by their publisher (curation_v2/withdrawn.json next to the package store)."""
    try:
        return set(json.loads((Path(store).parent / "curation_v2" / "withdrawn.json").read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        return set()


def offer_mcp_bundle(snap: Snapshot, store, fx: Fetcher, secrets, max_bytes, allow_ies134=True):
    """-> the value exported as /api/mcp/bundle (the record dict, or None when no bundle is included)."""
    st, body, ct = fx.get(MCP_API)
    api = None
    if st == 200 and ct.startswith("application/json"):
        try:
            api = json.loads(body.decode("utf-8"))
        except ValueError:
            api = None
    api = api if isinstance(api, dict) else {}

    def skip(reason):
        snap.mcp = {"left_out": reason}
        return None
    zp = Path(store) / "_mcp" / MCP_DOWNLOAD if store else None
    meta = {}
    if zp is not None and zp.is_file() and not zp.is_symlink():
        try:
            mp = zp.with_name("p2e-mcp.json")
            meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
        except (OSError, ValueError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        size = zp.stat().st_size
        if size > max_bytes:
            return skip(f"{mb(size)} MB > --max-mcp-mb {mb(max_bytes)}")
        data = zp.read_bytes()
    elif api:
        if api.get("url") != MCP_ROUTE:
            return skip(f"server bundle url is not the standard route {MCP_ROUTE}")
        if int(api.get("bytes") or 0) > max_bytes:
            return skip(f"{mb(int(api['bytes']))} MB > --max-mcp-mb {mb(max_bytes)}")
        st, data, _ = fx.get(MCP_ROUTE)
        if st != 200:
            return skip(f"not in the store and the server gave HTTP {st}")
        if len(data) > max_bytes:
            return skip(f"{mb(len(data))} MB > --max-mcp-mb {mb(max_bytes)}")
    else:
        return None   # no bundle built
    gone = common_withdrawn(store)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            old = sorted(k for k in gone if any(k in n for n in z.namelist()))
    except zipfile.BadZipFile:
        return skip("the bundle is not a zip file")
    if old:
        return skip(f"holds withdrawn papers {', '.join(old)}: rebuild it (build_mcp_bundle.py)")
    sha = hashlib.sha256(data).hexdigest()
    want = str(meta.get("sha256") or api.get("sha256") or "").lower()
    if want and want != sha:
        return skip("zip does not match the sha256 in p2e-mcp.json / the API (stale build?)")
    problems, why, n_files = check_package(data, "mcp", "p2e-mcp", secrets, allow_ies134, label=MCP_ROUTE,
                                           root=MCP_ROOT, deny=MCP_DENY, code_patterns_ok=True)
    if problems:
        with snap.lock:
            snap.pkg_problems.extend(problems)
        snap.mcp = {"left_out": "privacy hits (export fails)"}
        return None
    if why:
        return skip(why)
    if (meta.get("ies134_data") is True or api.get("ies134_data") is True) and not allow_ies134:
        return skip("--no-ies134-data (meta ies134_data=true)")
    snap.put(MCP_ROUTE, data, "application/zip", download=MCP_DOWNLOAD)
    snap.mcp = {"route": MCP_ROUTE, "bytes": len(data), "files": n_files}
    out = dict(api)
    for k in ("built", "version", "python", "mcp_sdk", "tools"):
        if out.get(k) is None and meta.get(k) is not None:
            out[k] = meta.get(k)
    out.update(url=MCP_ROUTE, name=MCP_DOWNLOAD, bytes=len(data), sha256=sha, files=n_files,
               ies134_data=bool(meta.get("ies134_data", api.get("ies134_data", False))))
    return out


def optimise_pngs(snap: Snapshot, min_bytes=200_000):
    """Lossless recompression of large PNGs with zopflipng when it is installed (pixels unchanged)."""
    tool = shutil.which("zopflipng")
    if not tool:
        return 0, 0
    saved = n = 0
    for url, r in snap.routes.items():
        if r["type"] != "image/png" or r["bytes"] < min_bytes:
            continue
        p = snap.site / r["file"]
        tmp = p.with_suffix(".opt.png")
        try:
            subprocess.run([tool, "-y", "--lossy_transparent=false", str(p), str(tmp)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        except Exception:
            tmp.unlink(missing_ok=True)
            continue
        if tmp.exists() and tmp.stat().st_size < p.stat().st_size:
            saved += p.stat().st_size - tmp.stat().st_size
            tmp.replace(p)
            data = p.read_bytes()
            r.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
            n += 1
        else:
            tmp.unlink(missing_ok=True)
    return n, saved


# a fetch shim for the Static-SDK route (nginx serves files only): GET /api/X -> /api/X.json, writes refused locally
STATIC_SHIM = """<script>/* Paper-to-Engineering public snapshot (static) */(function(){var f=window.fetch.bind(window);
window.fetch=function(u,o){o=o||{};var m=String(o.method||"GET").toUpperCase(),s=typeof u==="string"?u:(u&&u.url)||"";
if(m!=="GET"&&m!=="HEAD")return Promise.resolve(new Response(JSON.stringify({error:"%s"}),{status:403,headers:{"Content-Type":"application/json"}}));
var a=document.createElement("a");a.href=s;if(a.origin===location.origin&&a.pathname.indexOf("/api/")===0&&a.pathname.indexOf("/file/")<0&&a.pathname.indexOf("/upload/")<0){s=a.pathname.replace(/\\/$/,"")+".json";}
return f(s,o);};var X=window.XMLHttpRequest&&window.XMLHttpRequest.prototype;if(X){var op=X.open,sd=X.send;X.open=function(m){this.__ro=String(m||"").toUpperCase()!=="GET";return op.apply(this,arguments);};
X.send=function(){if(this.__ro){var x=this;setTimeout(function(){try{Object.defineProperty(x,"status",{value:403});Object.defineProperty(x,"readyState",{value:4});Object.defineProperty(x,"responseText",{value:JSON.stringify({error:"%s"})});}catch(e){}if(x.onload)x.onload();if(x.onloadend)x.onloadend();},0);return;}return sd.apply(this,arguments);};}})();</script>
""" % (READONLY_MSG, READONLY_MSG)


def notice_snippet():
    p = DEPLOY / "notice.html"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def build_static_site(snap: Snapshot, dst: Path, exported: str):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(snap.site, dst)
    inj = STATIC_SHIM + notice_snippet().replace("{{EXPORTED}}", exported[:10])
    for rel in ("v2/index.html",):
        p = dst / rel
        html = p.read_text(encoding="utf-8")
        html = html.replace("<script src=\"/v2/app.js\"></script>", inj + "<script src=\"/v2/app.js\"></script>", 1) \
            if "<script src=\"/v2/app.js\"></script>" in html else html.replace("</body>", inj + "</body>", 1)
        p.write_text(html, encoding="utf-8")
    (dst / "ms_deploy.json").write_text(json.dumps({
        "$schema": "https://modelscope.cn/api/v1/studios/deploy_schema.json",
        "sdk_type": "static", "resource_configuration": "platform/2v-cpu-8g-mem",
        "base_image": "ubuntu22.04-py311-torch2.9.1-modelscope1.35.0"}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def split_zip(data: bytes):
    """[(start, end)] of every member's stored bytes in a zip file, in file order."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in sorted(z.infolist(), key=lambda i: i.header_offset):
            o = i.header_offset
            at = o + 30 + int.from_bytes(data[o + 26:o + 28], "little") + int.from_bytes(data[o + 28:o + 30], "little")
            if i.compress_size:
                out.append((at, at + i.compress_size, i))
    return out


def write_zip(src_dir: Path, zpath: Path):
    """snapshot.zip.  The download packages repeat many files (the IES134 kit is in every paper's package), so equal
    compressed members are kept once under blobs/, and parts.json says how to join them: app.py returns every package
    byte for byte, and a site file that is also a package member is inflated from the same blob."""
    tmp = zpath.with_suffix(".zip.tmp")
    files = [p for p in sorted(src_dir.rglob("*")) if p.is_file()]
    parts = {"packages": {}, "inflate": {}}
    seen, member = set(), {}
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        def blob(b):
            h = hashlib.sha256(b).hexdigest()[:32]
            if h not in seen:
                seen.add(h)
                z.writestr("blobs/" + h, b, compress_type=zipfile.ZIP_STORED)
            return h

        rest = []
        for p in files:
            rel = p.relative_to(src_dir).as_posix()
            if not rel.endswith("/package.zip"):
                rest.append((p, rel))
                continue
            data, at, head, seg = p.read_bytes(), 0, [], []
            for lo, hi, i in split_zip(data):
                h = blob(data[lo:hi])
                head.append(data[at:lo])
                seg.append([lo - at, h])
                at = hi
                if i.compress_type == zipfile.ZIP_DEFLATED:
                    member.setdefault((i.CRC, i.file_size), h)
            head.append(data[at:])
            parts["packages"][rel] = [blob(b"".join(head)), seg]
        for p, rel in rest:
            if rel.startswith("site/files/") and not rel.endswith(".zip"):
                b = p.read_bytes()
                h = member.get((zlib.crc32(b), len(b)))
                if h:
                    parts["inflate"][rel] = h
                    continue
            stored = p.suffix.lower() in (".png", ".jpg", ".jpeg", ".zip", ".gz", ".woff2")
            z.write(p, rel, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
        z.writestr("parts.json", json.dumps(parts))
    tmp.replace(zpath)


def mb(n):
    return round(n / 1048576, 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default="http://127.0.0.1:8780", help="the running local studio server")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--workers", type=int, default=4, help="parallel GETs (the live site keeps serving visitors)")
    ap.add_argument("--static-site", action="store_true", help="also build upload_static/ for the Static-SDK route")
    ap.add_argument("--png-opt", action="store_true", help="lossless zopflipng pass over PNGs >= 200 kB (slow)")
    ap.add_argument("--extra-api", action="append", default=[], help="extra GET endpoint to include, e.g. /api/v2/framework")
    ap.add_argument("--package-store", default=os.environ.get("AI4R_PACKAGE_STORE") or str(DEFAULT_PKG_STORE),
                    help="download-package store (papers/<KEY>.zip|.json, cases/<CASE_ID>.zip|.json)")
    ap.add_argument("--max-package-mb", type=float, default=30.0,
                    help="leave out (and report) packages larger than this; default 30")
    ap.add_argument("--no-packages", action="store_true", help="export no download packages (buttons hidden)")
    ap.add_argument("--no-ies134-data", action="store_true",
                    help="leave out every package with IES134 data (default: export them; approved 2026-11-27)")
    ap.add_argument("--allow-ies134-data", action="store_true", help=argparse.SUPPRESS)   # old flag, now the default
    ap.add_argument("--max-mcp-mb", type=float, default=400.0,
                    help="leave out (and report) the MCP service bundle when larger than this; default 400")
    ap.add_argument("--no-mcp-bundle", action="store_true", help="export no MCP service bundle (download button hidden)")
    a = ap.parse_args(argv)

    out = Path(a.out).resolve()
    if out == Path("/") or len(out.parts) < 4:
        sys.exit("refusing an output directory this short: " + str(out))
    snap_root = out / "snapshot"
    if snap_root.exists():
        shutil.rmtree(snap_root)
    snap = Snapshot(out)
    snap.site.mkdir(parents=True)
    fx = Fetcher(a.base)
    t0 = time.time()
    secrets = secret_values()
    pkg_store = None if a.no_packages else Path(a.package_store).expanduser()
    if pkg_store is not None and not pkg_store.is_dir():
        print(f"[export] package store not found ({pkg_store}): packages only from the server's own offers")
    pkgs = Packages(pkg_store, int(a.max_package_mb * 1048576), secrets, fx, allow_ies134=not a.no_ies134_data)
    case_pkg = {}      # case id -> the "package" value written into the exported case JSON

    health = fx.json("/api/health")
    print(f"[export] source {a.base}: {health.get('papers')} papers in the store")
    n_static = copy_static(snap)
    print(f"[export] static files: {n_static}")

    # ---- whole-site views -----------------------------------------------------------------------------------
    overview = fx.json("/api/overview")
    overview["active"] = {"papers": 0, "jobs": 0, "ies_running": 0}
    snap.put_json("/api/overview", overview)
    meta = fx.json("/api/v2/meta")
    snap.put_json("/api/v2/meta", meta)
    everything = fx.json("/api/v2/papers")
    cards = [c for c in everything if not c.get("visitor")]   # a visitor's own upload is never published
    hidden = {c["key"] for c in everything} - {c["key"] for c in cards}
    snap.put_json("/api/v2/papers", cards)
    showcase = fx.json("/api/v2/showcase")
    snap.put_json("/api/v2/showcase", showcase)
    compare = [r for r in fx.json("/api/compare") if r.get("key") not in hidden]
    snap.put_json("/api/compare", compare)
    cfg = fx.json("/api/config")
    cfg.update(compute_host=None, mineru_host=None, compute_mode="snapshot", mineru_mode="snapshot", mineru_fallback=False,
               readonly=True)
    for m in cfg.get("models") or []:
        m.pop("base_url", None)
        m.pop("api_model", None)
    snap.put_json("/api/config", cfg)
    snap.put_json("/api/jobs", [])
    snap.put_json("/api/history", {"items": [], "readonly": True})  # read-only copy: the sidebar history block stays hidden
    cases = fx.json("/api/cases")
    snap.put_json("/api/cases", cases)
    featured_jobs = [c.get("job") for c in cases if c.get("job")]
    solve_list = [s for s in fx.json("/api/solve") if s.get("id") in set(featured_jobs)]
    snap.put_json("/api/solve", solve_list)

    app_js = (STATIC / "v2" / "app.js").read_text(encoding="utf-8")
    extra = [p for p in literal_apis(app_js) if p not in HANDLED and not NEVER.match(p)] + list(a.extra_api)
    for p in sorted(set(extra)):
        if NEVER.match(p):
            snap.skipped.append((p, "private endpoint"))
            continue
        st, body, ct = fx.get(p)
        if st == 200 and ct.startswith("application/json"):
            snap.put_json(p, json.loads(body.decode("utf-8")))
            print(f"[export] extra endpoint {p}")
        else:
            snap.missing.append((p, st, "literal api() in app.js"))

    # ---- featured engineering cases and the solve jobs behind them --------------------------------------------
    case_keys = set()
    pdf_todo = []      # (url, why): PDFs users handed to the featured cases' jobs, previewable by every visitor
    solve_files = []   # (job, rel, why, speculative)
    md_queue = []      # (job, rel)
    for c in cases:
        cid, job = c.get("id"), c.get("job")
        cd = fx.json("/api/cases/" + q(cid))
        case_pkg[cid] = cd["package"] = pkgs.offer(snap, "case", cid, cd.get("package", MISSING))
        export_case_sim(fx, snap, cid, cd)
        snap.put_json("/api/cases/" + q(cid), cd)
        for s in all_strings(cd):
            case_keys.update(KEY_RE.findall(s))
        if not job:
            continue
        sv = fx.json("/api/solve/" + q(job))
        snap.put_json("/api/solve/" + q(job), sv)
        for s in all_strings(sv):
            case_keys.update(KEY_RE.findall(s))
        pdf_todo += [(f"/api/solve/{q(job)}/upload/{qpath(rel)}", f"case {cid} pdf") for rel in cd.get("pdfs") or []]
        snap.public_pdfs.update(f"/api/solve/{job}/upload/{rel}" for rel in cd.get("pdfs") or [])
        solve_files += [(job, "requested.bib", "solve bib", True), (job, "requested.ris", "solve ris", True),
                        (job, "online.bib", "online bib", True), (job, "solution.public.md", "solution", True)]
        for e in cd.get("events") or []:
            if e.get("kind") == "figure" and e.get("file"):
                solve_files.append((job, e["file"], f"case {cid} figure", False))
            if e.get("kind") in ("answer", "report") and e.get("md"):
                md_queue.append((job, e["md"]))
            if e.get("bib"):
                d0 = e.get("bib_dir") or ""
                if e.get("kind") == "ranking":
                    solve_files.append((job, "online.bib", f"case {cid} bib", True))
                else:
                    solve_files += [(job, d0 + "requested.bib", f"case {cid} bib", True), (job, d0 + "requested.ris", f"case {cid} ris", True)]
        for t in sv.get("turns") or []:
            tb = f"turns/T{t.get('n')}/"
            solve_files += [(job, tb + "requested.bib", "turn bib", True), (job, tb + "requested.ris", "turn ris", True)]
            for f in ((t.get("answer") or {}).get("figures") or []):
                if isinstance(f, dict) and f.get("file"):
                    r = norm_rel(tb, f["file"])
                    if r:
                        solve_files.append((job, r, "turn figure", True))
            for link in md_links(t.get("answer_md") or ""):
                r = norm_rel(tb, link)
                if r:
                    solve_files.append((job, r, "turn answer link", True))
        for f in (sv.get("migration") or {}).get("figures") or []:
            solve_files.append((job, "work/figures/" + f["file"], "migration figure", False))
        for link in md_links(sv.get("report_md") or ""):
            r = norm_rel("", link)
            if r:
                solve_files.append((job, r, "report link", True))
        for link in md_links(sv.get("solution_md") or ""):
            r = norm_rel("", link)
            if r:
                solve_files.append((job, r, "solution link", True))

    # answer markdown the case replay fetches, and the images / files it links
    for job, rel in md_queue:
        url = f"/api/solve/{q(job)}/file/{qpath(rel)}"
        if fetch_file(fx, snap, url, "case answer"):
            txt = (snap.site / snap.routes[urllib.parse.unquote(url)]["file"]).read_text(encoding="utf-8", errors="replace")
            for s in KEY_RE.findall(txt):
                case_keys.add(s)
            base_dir = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
            for link in md_links(txt):
                r = norm_rel(base_dir, link)
                if r:
                    solve_files.append((job, r, f"link in {rel}", False))

    seen = set()
    jobs_todo = []
    for job, rel, why, spec in solve_files:
        if (job, rel) in seen:
            continue
        seen.add((job, rel))
        if SOLVE_DENY.match(rel) or not SOLVE_EXT.search(rel):
            snap.skipped.append((f"/api/solve/{job}/file/{rel}", "outside the public solve files"))
            continue
        jobs_todo.append((f"/api/solve/{q(job)}/file/{qpath(rel)}", why, spec))
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda t: fetch_file(fx, snap, t[0], t[1], speculative=t[2]), jobs_todo))
        list(ex.map(lambda t: fetch_file(fx, snap, t[0], t[1]), pdf_todo))
    print(f"[export] case PDFs: {sum(1 for u in snap.routes if '/upload/' in u)}")
    print(f"[export] cases: {len(cases)}, solve jobs: {len(featured_jobs)}, solve files: "
          f"{sum(1 for u in snap.routes if '/file/' in u)}")

    # ---- papers ------------------------------------------------------------------------------------------------
    by_key = {c["key"]: c for c in cards}
    keys = set(display_set(cards))
    n_disp = len(keys)
    keys.update(c.get("key") for c in showcase if c.get("key"))
    keys.update(x.get("key") for x in overview.get("activity") or [] if x.get("key"))
    keys.update(k for k in case_keys if k in by_key)
    keys.update(by_key[k].get("dup_of") for k in list(keys) if k in by_key and by_key[k].get("dup_of"))
    # domestic-model re-runs listed on an exported paper's page (meta.variant_of)
    keys.update(c["key"] for c in cards if (c.get("meta") or {}).get("variant_of") in keys)
    keys = sorted(k for k in keys if k in by_key)
    print(f"[export] paper details: {len(keys)} (display set {n_disp})")

    paper_pkg = {}   # key -> the "package" value written into the exported paper JSON

    def one_paper(k):
        d = fx.json("/api/v2/papers/" + q(k))
        c = by_key.get(k) or {}
        # no package button for duplicates or dispatch (non-paper) entries
        eligible = not (c.get("dup_of") or d.get("dup_of")) and ((c.get("cls") or {}).get("primary") or "") != "dispatch"
        paper_pkg[k] = d["package"] = pkgs.offer(snap, "paper", k, d.get("package", MISSING), eligible)
        snap.put_json("/api/v2/papers/" + q(k), d)
        if d.get("package"):  # 生成的代码: the file list and each file, read from the same public package
            try:
                cl = fx.json("/api/v2/papers/" + q(k) + "/code")
                snap.put_json("/api/v2/papers/" + q(k) + "/code", cl)
                for f in cl.get("files") or []:
                    route = "/api/v2/papers/" + q(k) + "/code/" + qpath(f["path"])
                    snap.put_json(route, fx.json(route))
            except Exception as e:  # noqa: BLE001 - the viewer falls back to the package download
                print(f"[export] code list of {k} skipped: {e}")
        return k, paper_files(d)
    file_jobs = []
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for k, rels in ex.map(one_paper, keys):
            file_jobs += [(f"/files/{q(k)}/{qpath(r)}", f"paper {k}") for r in sorted(rels)]
    # list views that carry a "package" field too: keep them consistent with what the snapshot holds
    if any(isinstance(c, dict) and "package" in c for c in cards):
        for c in cards:
            if isinstance(c, dict) and "package" in c:
                c["package"] = paper_pkg.get(c.get("key"))
        snap.put_json("/api/v2/papers", cards)
    if any(isinstance(c, dict) and "package" in c for c in cases):
        for c in cases:
            if isinstance(c, dict) and "package" in c:
                c["package"] = case_pkg.get(c.get("id"))
        snap.put_json("/api/cases", cases)
    print(f"[export] download packages: {len(snap.packages)} "
          f"({mb(sum(p['bytes'] for p in snap.packages))} MB), left out {len(snap.pkg_skipped)}, "
          f"privacy hits {len(snap.pkg_problems)}")
    # ---- MCP service bundle (MCP 接入 page) ------------------------------------------------------------------------
    mcp_store = None if a.no_packages else pkg_store
    mcp_rec = None if a.no_mcp_bundle else offer_mcp_bundle(snap, mcp_store, fx, secrets, int(a.max_mcp_mb * 1048576),
                                                            allow_ies134=not a.no_ies134_data)
    snap.put_json(MCP_API, mcp_rec)
    print(f"[export] MCP bundle: " + (f"{mb(mcp_rec['bytes'])} MB" if mcp_rec else
                                      (snap.mcp or {}).get("left_out", "none built")))
    for c in showcase:
        for fld in ("orig", "repro"):
            if c.get("key") and c.get(fld):
                file_jobs.append((f"/files/{q(c['key'])}/{qpath(c[fld])}", f"showcase {c['key']}"))
    file_jobs = list(dict.fromkeys(file_jobs))
    with cf.ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda t: fetch_file(fx, snap, t[0], t[1]), file_jobs))
    print(f"[export] paper files: {sum(1 for u in snap.routes if u.startswith('/files/'))} "
          f"(missing on the server: {sum(1 for m in snap.missing if m[0].startswith('/files/'))})")

    png = (0, 0)
    if a.png_opt:
        png = optimise_pngs(snap)
        print(f"[export] zopflipng: {png[0]} files, {mb(png[1])} MB saved")

    # ---- privacy scan, manifest, zip -----------------------------------------------------------------------------
    problems = privacy_scan(snap, secrets) + list(snap.pkg_problems)
    manifest = {"format": 1, "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source_version": health.get("version"),
                "readonly_message": READONLY_MSG, "routes": dict(sorted(snap.routes.items()))}
    (snap_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=0), encoding="utf-8")
    total = sum(r["bytes"] for r in snap.routes.values())
    by_kind = {}
    for u, r in snap.routes.items():
        kind = "static" if not (u.startswith("/api/") or u.startswith("/files/")) else \
            "packages" if u.startswith("/files/") and u.endswith("/package.zip") else \
            "mcp bundle" if u == MCP_ROUTE else \
            "solve files" if "/file/" in u else "paper files" if u.startswith("/files/") else "api json"
        by_kind.setdefault(kind, [0, 0])
        by_kind[kind][0] += 1
        by_kind[kind][1] += r["bytes"]
    report = {"exported_at": manifest["exported_at"], "seconds": round(time.time() - t0, 1), "routes": len(snap.routes),
              "bytes": total, "mb": mb(total), "by_kind": {k: {"files": v[0], "mb": mb(v[1])} for k, v in by_kind.items()},
              "papers": len(keys), "display_set": n_disp, "cases": len(cases), "png_optimised": png[0],
              "packages": {"included": len(snap.packages), "mb": mb(sum(p["bytes"] for p in snap.packages)),
                           "max_package_mb": a.max_package_mb, "store": None if pkg_store is None else pkg_store.name,
                           "items": sorted(snap.packages, key=lambda p: p["route"]),
                           "left_out": sorted(snap.pkg_skipped, key=lambda p: (p["kind"], p["id"]))},
              "mcp_bundle": snap.mcp,
              "missing": [list(m) for m in snap.missing], "skipped": [list(s) for s in snap.skipped],
              "privacy_problems": [list(p) for p in problems]}
    (out / "export_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    if problems:
        for u, why in problems[:40]:
            print(f"[privacy] {why}: {u}", file=sys.stderr)
        sys.exit(f"[export] FAILED privacy scan: {len(problems)} problem(s); nothing packaged (see export_report.json)")

    zpath = out / "snapshot.zip"
    write_zip(snap_root, zpath)
    up = out / "upload_gradio"
    if up.exists():
        shutil.rmtree(up)
    up.mkdir(parents=True)
    for name in ("app.py", "requirements.txt", "ms_deploy.json", "notice.html"):
        if (DEPLOY / name).is_file():
            shutil.copy2(DEPLOY / name, up / name)
    # The space card is public: use the short SPACE_README.md, never the deploy notes (they hold local paths).
    if (DEPLOY / "SPACE_README.md").is_file():
        shutil.copy2(DEPLOY / "SPACE_README.md", up / "README.md")
    shutil.copy2(zpath, up / "snapshot.zip")
    if a.static_site:
        build_static_site(snap, out / "upload_static", manifest["exported_at"])
    print(f"[export] {len(snap.routes)} routes, {mb(total)} MB raw, snapshot.zip {mb(zpath.stat().st_size)} MB, "
          f"missing {len(snap.missing)}, skipped {len(snap.skipped)}, {report['seconds']} s")
    print(f"[export] upload folder: {up}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
