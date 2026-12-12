"""HTTP side of the problem-solving workflow (方法检索与求解).  Called from server.Handler.

GET  /api/solve                      latest solve jobs
GET  /api/solve/<id>                 state, steps, log, and the agents' outputs (problem card, candidates, solution)
POST /api/solve                      multipart: problem (text), scope (auto|local|online|novel), depth (full|advise), files (optional)
POST /api/solve/<id>/upload/<F#>     multipart: the PDF / Markdown the agents asked for (item F1, F2, ...)
POST /api/solve/<id>/continue        JSON {"skip": bool}: resume after uploads (skip = go on with abstracts only)
POST /api/solve/<id>/retry           resume from the failed step
POST /api/solve/<id>/reproduce       JSON {"item": "F1"}: start a normal reproduction job from a delivered full text
POST /api/solve/<id>/ask             multipart: message, mode (ask|explore|review), files (optional): a follow-up turn
GET  /api/solve/<id>/file/<path>     figures / csv / md the agents wrote under out/

Download packages (built offline into BATCH_ROOT/packages/{papers,cases}/<id>.zip + <id>.json): package_info() gives the
"package" field of the paper and case APIs, package_file() the zip that GET /files/<KEY>/package.zip and
GET /files/_cases/<CASE_ID>/package.zip serve.
"""
from __future__ import annotations

import datetime
import email.parser
import email.policy
import json
import math
import os
import re
import secrets
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from studio.solve import contracts, mathml, runner, turns  # noqa: E402

try:
    from . import common, jobrunner, uploads  # type: ignore
except ImportError:
    import common  # type: ignore
    import jobrunner  # type: ignore
    import uploads  # type: ignore

SID_RE = re.compile(r"[A-Za-z0-9_-]{4,64}")
MAX_PROBLEM = 12000


class SolveError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def read_body(h, max_bytes):
    n = h._content_length()
    if n <= 0:
        raise SolveError(400, "请求体为空")
    if n > max_bytes + 65536:
        h.close_connection = True
        raise SolveError(413, f"上传内容过大（上限 {max_bytes // 1048576} MB）")
    return h.rfile.read(n)


def multipart(h, max_bytes):
    body = read_body(h, max_bytes)
    ctype = h.headers.get("Content-Type") or ""
    fields, files = {}, []
    if ctype.lower().startswith("multipart/form-data"):
        msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            b"Content-Type: " + ctype.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
        if not msg.is_multipart():
            raise SolveError(400, "无法解析上传内容")
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            fn = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if fn is not None or name in ("file", "files"):
                if payload:
                    files.append((fn or "file", payload))
            elif name:
                fields[name] = payload.decode("utf-8", errors="replace")
    elif ctype.lower().startswith("application/json"):
        try:
            fields = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            raise SolveError(400, "JSON 格式不正确")
    else:
        raise SolveError(415, "请以 multipart/form-data 或 JSON 提交")
    return fields, files


def jdir(store, sid):
    if not SID_RE.fullmatch(sid or ""):
        raise SolveError(404, "未找到该任务")
    d = Path(store.root) / "solve" / sid
    if d.is_symlink() or (d / "job.json").is_symlink() or not (d / "job.json").is_file():
        raise SolveError(404, "未找到该任务")
    return d


def _lib_index(store):
    p = Path(store.root) / "solver" / "library" / "methods.jsonl"
    try:
        m = p.stat().st_mtime
    except OSError:
        return {}
    c = getattr(store, "_solve_lib", None)
    if c and c[0] == m:
        return c[1]
    idx = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        idx[r["key"]] = {"title_zh": r.get("title_zh"), "tier": r.get("tier"), "class": r.get("class"),
                         "ies": (r.get("ies134") or {}).get("verdict"), "cites": r.get("cites"), "cites_src": r.get("cites_src")}
    store._solve_lib = (m, idx)
    return idx


def _enrich(store, items, key_field):
    idx = _lib_index(store)
    for c in items or []:
        if not isinstance(c, dict):
            continue
        k = str(c.get(key_field) or "")
        if k in idx:
            c["lib"] = dict(idx[k], key=k)
    return items


WORK_EXT = {".py", ".json", ".csv", ".png", ".md"}
WORK_LIMIT = 2 * 1048576
SECRET, public_fields = contracts.SECRET, contracts.public_fields


def output_path(d, rel):
    parts = rel.split("/")
    if any(not part or part.startswith(".") or any(c in part for c in "\\:\0") for part in parts):
        return None
    try:
        base = d / "out"
        if d.is_symlink() or base.is_symlink():
            return None
        p = base
        for part in parts:
            p = p / part
            if p.is_symlink():
                return None
        p.resolve().relative_to(base.resolve())
        if p.is_file() and p.stat().st_nlink == 1:
            return p
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def solve_file(store, sid, rel):
    """Return the allowed output path and content for the solve file route."""
    d = jdir(store, sid)
    p = output_path(d, rel)
    if not p:
        raise SolveError(404, "文件不存在")
    ext = p.suffix.lower()
    if rel.split("/")[0].rstrip(". ").lower() == "rounds":  # figures of a round that was repaired later
        if not re.fullmatch(r"rounds/r\d/figures/[\w.-]+\.(?:png|svg)", rel) or p.stat().st_size > WORK_LIMIT:
            raise SolveError(404, "文件不存在")
    elif rel.split("/")[0].rstrip(". ").lower() == "work":
        if not rel.startswith(("work/code/", "work/figures/", "work/verify/")) or ext not in WORK_EXT or p.stat().st_size > WORK_LIMIT:
            raise SolveError(404, "文件不存在")
    elif ext not in (".png", ".jpg", ".jpeg", ".svg", ".csv", ".md", ".json", ".bib", ".ris"):
        raise SolveError(404, "文件不存在")
    return p, p.read_bytes()


def artifact(d, key, rel=None):
    path = output_path(d, rel or f"{key}.json")
    if not path or path.stat().st_size > WORK_LIMIT:
        return None
    return contracts.public(common.jload(path), key)


def output_text(d, rel, size=60000):
    path = output_path(d, rel)
    if path:
        with path.open(encoding="utf-8", errors="replace") as f:
            return SECRET.sub("***", f.read(size))
    return None


def view(store, sid, alive=None):
    d = jdir(store, sid)
    j = common.jload(d / "job.json") or {}
    out = {k: j.get(k) for k in ("id", "kind", "created", "updated", "finished", "state", "problem", "scope", "scope_zh", "depth",
                                 "files", "steps", "fulltext", "error", "simulate_uploads", "test_id", "repro_jobs")}
    out["log"] = (j.get("log") or [])[-80:]
    out["alive"] = alive
    out["pdfs"] = pdf_index(d, sid in featured_jobs(store))
    # which model ran this job (the visitor's own key is shown only as its masked hint)
    spec = runner.model_spec(store.cfg, j.get("model") or "") or {}
    out["model_label"] = (j.get("agent_model") or spec.get("label") or j.get("model") or None) if j.get("model") else None
    out["agent_key_hint"] = j.get("agent_key_hint")
    out["result_url"] = f"/api/solve/{sid}/result.zip" if output_path(d, "solution.md") else None
    card = artifact(d, "analyze", "problem_card.json")
    loc = artifact(d, "retrieve", "local_candidates.json")
    onl = artifact(d, "online", "online_candidates.json")
    sol = artifact(d, "synthesize", "solution.json")
    for key in ("plan", "environment", "mapping", "build", "migrate", "verify", "report"):
        rel = contracts.OUTPUTS[key].removeprefix("out/")
        out[Path(rel).stem] = artifact(d, key, rel)
    if out.get("algorithm"):
        mathml.add(out["algorithm"].get("equations") or [])
    out.update(loops=public_fields(j.get("loops", [])[:2], contracts.SCHEMAS["loops"]),
               record=artifact(d, "record"), rerun=artifact(d, "rerun"), report_md=output_text(d, "report.md"))
    if loc:
        _enrich(store, loc.get("candidates"), "key")
    if sol:
        _enrich(store, sol.get("ranking"), "ref")
    out.update(problem_card=card, local=loc, online=onl, solution=sol)
    tl = []
    for t in j.get("turns") or []:
        x = dict(t)
        td = d / "out" / "turns" / f"T{t.get('n')}"
        rel = f"turns/T{t.get('n')}"
        x["answer"] = artifact(d, "followup", f"{rel}/answer.json")
        x["answer_md"] = output_text(d, f"{rel}/answer.md", 40000)
        x["reviews"] = {p.stem.removeprefix("review_"): artifact(d, "review", f"{rel}/{p.name}")
                        for p in sorted(td.glob("review_*.json"))[:10]} or None
        tl.append(x)
    out["turns"] = tl
    out["solution_md"] = output_text(d, "solution.md")
    out["bib"] = output_text(d, "online.bib")
    out["math"] = mathml.table(out["report_md"], out["solution_md"], *(x["answer_md"] for x in tl))
    return out


RESULT_EXT = {".md", ".json", ".csv", ".png", ".jpg", ".jpeg", ".svg", ".bib", ".ris", ".py", ".m", ".txt"}
RESULT_MAX = 60 * 1024 * 1024


def result_zip(store, sid):
    """The results of one solve job as a zip: what the agents wrote under out/ (answer, ranking, problem card,
    candidates, follow-up turns, figures, simulation code), never the logs, inputs or keys.  Built on request."""
    import io
    import zipfile
    d = jdir(store, sid)
    base = (d / "out").resolve()
    if not output_path(d, "solution.md"):
        raise SolveError(404, "该任务尚未给出结果")
    j = common.jload(d / "job.json") or {}
    buf, total = io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        readme = (f"# 方法检索与求解任务 {sid}\n\n- 提交时间：{j.get('created') or ''}\n- 模型：{j.get('agent_model') or j.get('model') or ''}\n"
                  f"- 检索范围：{j.get('scope') or ''}\n\n## 问题\n\n{j.get('problem') or ''}\n\n"
                  "## 文件\n\n- solution.md：推荐方案、选用依据与适用条件\n- solution.json：方法排名（结构化）\n"
                  "- problem_card.json：问题卡\n- local_candidates.json / online_candidates.json：候选方法\n- turns/：追问各轮的回答、图与代码\n")
        z.writestr(f"{sid}/README.md", readme)
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.is_symlink() or f.suffix.lower() not in RESULT_EXT or f.name.startswith("."):
                continue
            try:
                rel = f.resolve().relative_to(base)
            except ValueError:
                continue
            total += f.stat().st_size
            if total > RESULT_MAX:
                break
            z.write(f, f"{sid}/{rel.as_posix()}")
    return buf.getvalue()


PDF_REL = re.compile(r"(?:(?:supplied|raw|fulltext_pdf)/[^/]+|turns/T\d{1,2}_files/[^/]+)\.pdf", re.I)


def featured_jobs(store):
    """Solve-job ids behind the featured engineering cases (public showcases)."""
    cdir = Path(store.root) / "solver" / "cases"
    out = set()
    for cid in common.jload(cdir / "featured.json") or []:
        c = common.jload(cdir / f"{cid}.json") if SID_RE.fullmatch(str(cid)) else None
        if isinstance(c, dict) and c.get("job"):
            out.add(str(c["job"]))
    return out


def pdf_index(d, public=False):
    """PDFs a user handed to a solve job (initial attachments, requested full texts, follow-up files, and the original
    PDFs of supplied full texts), as paths under input/ that GET /api/solve/<id>/upload/<path> serves for preview.
    A test job whose full texts were delivered from the local library (simulate_uploads) shows them only when it is
    the job behind a featured case (public=True), where the replay presents them as the supplied full texts."""
    inp = Path(d) / "input"
    if not public and (common.jload(Path(d) / "job.json") or {}).get("simulate_uploads"):
        return []
    out = []
    for sub in ("raw", "supplied", "fulltext_pdf"):
        out += [f"{sub}/{p.name}" for p in sorted((inp / sub).glob("*")) if p.is_file() and p.suffix.lower() == ".pdf"]
    for td in sorted((inp / "turns").glob("T*_files")) if (inp / "turns").is_dir() else []:
        out += [f"turns/{td.name}/{p.name}" for p in sorted(td.glob("*")) if p.is_file() and p.suffix.lower() == ".pdf"]
    return [r for r in out if PDF_REL.fullmatch(r)]


def upload_file(store, sid, rel):
    """(path, bytes) of one previewable PDF of a solve job, or SolveError 404."""
    if not SID_RE.fullmatch(sid or "") or not PDF_REL.fullmatch(rel or "") or ".." in rel:
        raise SolveError(404, "文件不存在")
    base = (Path(store.root) / "solve" / sid / "input").resolve()
    try:
        target = (base / rel).resolve()
        target.relative_to(base)
    except Exception:
        raise SolveError(404, "文件不存在")
    if not target.is_file() or rel not in pdf_index(Path(store.root) / "solve" / sid, sid in featured_jobs(store)) \
            or target.stat().st_size > 80 * 1048576:
        raise SolveError(404, "文件不存在")
    data = target.read_bytes()
    if not uploads.is_pdf(data):
        raise SolveError(404, "文件不存在")
    return target, data


# ---- download packages ---------------------------------------------------------------------
PKG_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}")  # paper keys incl. variants (JTZTDV3I_kimi); no dots
PKG_KINDS = ("papers", "cases")
PKG_MAX = 256 * 1048576  # never serve anything larger (the builder caps packages at about 30 MB)
SHA_RE = re.compile(r"[0-9a-f]{64}")


def _pkg_id_ok(kind, ident):
    ident = str(ident or "")
    if kind == "papers":
        return bool(PKG_KEY_RE.fullmatch(ident)) and common.safe_key(ident)
    if kind == "cases":
        return bool(SID_RE.fullmatch(ident)) and not ident.startswith(("-", "_"))
    return False


def package_file(store, kind, ident):
    """Path of the built package zip of a paper (kind "papers") or case ("cases"), or None.  The id is validated
    against a strict pattern before any path is built; symlinks and anything resolving outside the store are refused."""
    if kind not in PKG_KINDS or not _pkg_id_ok(kind, ident):
        return None
    top = Path(store.root) / "packages"
    base = top / kind
    p = base / f"{ident}.zip"
    try:
        if top.is_symlink() or base.is_symlink() or p.is_symlink() or not p.is_file():
            return None
        p.resolve().relative_to(base.resolve())
        st = p.stat()
        if st.st_size < 22 or st.st_size > PKG_MAX:  # 22 B = an empty zip's end-of-central-directory record
            return None
        with p.open("rb") as f:
            if f.read(4) not in (b"PK\x03\x04", b"PK\x05\x06"):
                return None
    except (OSError, ValueError):
        return None
    return p


def package_url(kind, ident):
    return f"/files/{ident}/package.zip" if kind == "papers" else f"/files/_cases/{ident}/package.zip"


def package_name(kind, ident):
    return f"P2E_{ident}_repro.zip" if kind == "papers" else f"P2E_{ident}_case.zip"


def package_info(store, kind, ident):
    """{"url", "bytes", "sha256", "built", "ies134_data"} of a built package, or None.  bytes is the zip's real size;
    sha256 / built come from the builder's <id>.json and are dropped when that record does not match the zip."""
    p = package_file(store, kind, ident)
    if p is None:
        return None
    try:
        size = p.stat().st_size
    except OSError:
        return None
    meta = common.jload(p.with_name(f"{ident}.json"))
    if not isinstance(meta, dict) or str(meta.get("key" if kind == "papers" else "case") or ident) != ident:
        meta = {}
    sha = str(meta.get("sha256") or "").lower()
    fresh = meta.get("bytes") == size and bool(SHA_RE.fullmatch(sha))
    built = meta.get("built") if fresh and isinstance(meta.get("built"), str) else None
    return {"url": package_url(kind, ident), "bytes": size, "sha256": sha if fresh else None,
            "built": built[:40] if built else None, "ies134_data": bool(meta.get("ies134_data")) if fresh else False}


def case_package(store, cid):
    """Package of a featured case only (unlisted case ids are never served, as in case())."""
    feat = common.jload(Path(store.root) / "solver" / "cases" / "featured.json") or []
    if not isinstance(feat, list) or str(cid) not in [str(x) for x in feat]:
        return None
    return package_info(store, "cases", cid)


# ---- AI4R MCP service bundle (MCP 接入 page) ------------------------------------------------------------------------
# One prebuilt zip with the MCP server code, its data subset and the method packages, built outside the web server:
#   <store>/packages/_mcp/p2e-mcp.zip    the bundle      (served as /files/_mcp/p2e-mcp.zip, attachment)
#   <store>/packages/_mcp/p2e-mcp.json   its build record (GET /api/mcp/bundle returns a whitelisted view, or null)
MCP_BUNDLE_URL = "/files/_mcp/p2e-mcp.zip"
MCP_BUNDLE_NAME = "p2e-mcp.zip"
MCP_MAX = 1024 * 1048576
MCP_TEXT_RE = re.compile(r"[\w.+:<>=~!, -]{1,40}")


def mcp_bundle_file(store):
    """Path of the bundle zip, or None (missing, symlinked, outside the store, too small/large, not a zip)."""
    top = Path(store.root) / "packages"
    base = top / "_mcp"
    p = base / MCP_BUNDLE_NAME
    try:
        if top.is_symlink() or base.is_symlink() or p.is_symlink() or not p.is_file():
            return None
        p.resolve().relative_to(base.resolve())
        st = p.stat()
        if st.st_size < 22 or st.st_size > MCP_MAX:
            return None
        with p.open("rb") as f:
            if f.read(4) not in (b"PK\x03\x04", b"PK\x05\x06"):
                return None
    except (OSError, ValueError):
        return None
    return p


def mcp_bundle_info(store):
    """{"url", "bytes", "sha256", "built", "version", ...} of the bundle, or None.  Only whitelisted, validated fields
    of p2e-mcp.json are passed on; sha256 / built / version are dropped when the record does not match the zip."""
    p = mcp_bundle_file(store)
    if p is None:
        return None
    try:
        size = p.stat().st_size
    except OSError:
        return None
    meta = common.jload(p.with_name("p2e-mcp.json"))
    if not isinstance(meta, dict):
        meta = {}
    sha = str(meta.get("sha256") or "").lower()
    fresh = meta.get("bytes") == size and bool(SHA_RE.fullmatch(sha))
    out = {"url": MCP_BUNDLE_URL, "name": MCP_BUNDLE_NAME, "bytes": size, "sha256": sha if fresh else None,
           "built": None, "version": None, "files": None, "python": None, "mcp_sdk": None, "tools": None,
           "ies134_data": False}
    if not fresh:
        return out
    for k in ("built", "version", "python", "mcp_sdk"):
        v = meta.get(k)
        if isinstance(v, str) and MCP_TEXT_RE.fullmatch(v):
            out[k] = v
    for k in ("files", "tools"):
        v = meta.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10_000_000:
            out[k] = v
    out["ies134_data"] = meta.get("ies134_data") is True
    return out


# ---- engineering-case simulations (仿真验证) ------------------------------------------------------------------------
# Verification simulations of the featured cases live in the repository, one folder per case:
#   cases/engineering_sims/<case_id>/{sim.py, README.md, results.json, requirements.txt, figures/*.png}
# sim_summary() turns results.json into a whitelisted, size-capped view ("sim" field of /api/cases and /api/cases/<id>);
# sim_figure_file() is the only way a figure reaches the web (GET /files/_cases/<id>/sim/<name>.png): the case must be
# featured, its results.json valid, and the file named in its "figures" list.
SIM_ROOT = Path(os.environ.get("AI4R_SIM_ROOT") or common.REPO / "cases" / "engineering_sims")  # env: tests only
SIM_STATUS = ("pass", "partial", "fail")
SIM_FIG_RE = re.compile(r"figures/([A-Za-z0-9][A-Za-z0-9_-]{0,80}\.png)")
SIM_FIG_MAX = 8 * 1048576
SIM_JSON_MAX = 2 * 1048576
SIM_PKG_RE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
SIM_CAP_RE = re.compile(r"!\[([^\]\n<>]{1,60})\]\(figures/([A-Za-z0-9][A-Za-z0-9_-]{0,80}\.png)\)")
_sim_cache = {}   # case id -> (mtime_ns, size, summary or None)


def _sim_text(v, n):
    if not isinstance(v, str):
        return None
    v = v.replace("%%", "%").strip()  # a few results files carry printf-escaped percent signs
    return v[:n] if v else None


def _sim_value(v):
    """A metric value: a finite number, a short string, or a short list of those."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v if v == v and abs(v) != float("inf") else None
    if isinstance(v, str):
        return _sim_text(v, 120)
    if isinstance(v, list) and 0 < len(v) <= 12:
        out = [_sim_value(x) for x in v]
        return out if all(x is not None and not isinstance(x, list) for x in out) else None
    return None


def _sim_dir(cid):
    if not SID_RE.fullmatch(str(cid or "")) or str(cid).startswith(("-", "_")):
        return None
    root = Path(SIM_ROOT)
    d = root / cid
    try:
        if root.is_symlink() or d.is_symlink() or not d.is_dir():
            return None
        d.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    return d


def _sim_load(cid):
    """Validated summary of cases/engineering_sims/<cid>/results.json (cached by mtime), or None."""
    d = _sim_dir(cid)
    if d is None:
        return None
    p = d / "results.json"
    try:
        if p.is_symlink() or not p.is_file():
            return None
        st = p.stat()
        if st.st_size > SIM_JSON_MAX:
            return None
        hit = _sim_cache.get(cid)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        r = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out = None
    if isinstance(r, dict) and r.get("case") == cid and r.get("status") in SIM_STATUS:
        metrics = []
        for m in r.get("metrics") if isinstance(r.get("metrics"), list) else []:
            if not isinstance(m, dict):
                continue
            name, val = _sim_text(m.get("name_zh"), 80), _sim_value(m.get("value"))
            if name and val is not None:
                metrics.append({"name": name, "value": val, "unit": _sim_text(m.get("unit"), 24) or "",
                                "note": _sim_text(m.get("note_zh"), 200) or ""})
        checks = []
        for c in r.get("checks") if isinstance(r.get("checks"), list) else []:
            if isinstance(c, dict) and _sim_text(c.get("name_zh"), 80) and isinstance(c.get("ok"), bool):
                checks.append({"name": _sim_text(c.get("name_zh"), 80), "ok": c["ok"],
                               "detail": _sim_text(c.get("detail_zh"), 200) or ""})
        figs, caps = [], {}
        try:  # figure captions: the alt text of the README's ![caption](figures/<name>.png) lines
            rd = d / "README.md"
            if not rd.is_symlink() and rd.is_file() and rd.stat().st_size <= SIM_JSON_MAX:
                for cap, name in SIM_CAP_RE.findall(rd.read_text(encoding="utf-8")):
                    caps.setdefault(name, cap.strip())
        except (OSError, UnicodeDecodeError):
            pass
        for f in r.get("figures") if isinstance(r.get("figures"), list) else []:
            mm = SIM_FIG_RE.fullmatch(f) if isinstance(f, str) else None
            if mm and mm.group(1) not in [x["name"] for x in figs]:
                fp = d / "figures" / mm.group(1)
                try:
                    ok = not fp.is_symlink() and fp.is_file() and 0 < fp.stat().st_size <= SIM_FIG_MAX
                    if ok:
                        with fp.open("rb") as fh:
                            ok = fh.read(8) == b"\x89PNG\r\n\x1a\n"
                except OSError:
                    ok = False
                if ok:
                    figs.append({"name": mm.group(1), "url": f"/files/_cases/{cid}/sim/{mm.group(1)}",
                                 "caption": caps.get(mm.group(1)) or None})
        rt = r.get("runtime_s")
        pk = r.get("packages") if isinstance(r.get("packages"), dict) else {}
        out = {"status": r["status"], "title": _sim_text(r.get("title_zh"), 120),
               "system": _sim_text(r.get("system_zh"), 800), "method": _sim_text(r.get("method_zh"), 800),
               "baseline": _sim_text(r.get("baseline_zh"), 600),
               "assumptions": [x for x in (_sim_text(a, 400) for a in (r.get("assumptions_zh") or [])
                                           if isinstance(r.get("assumptions_zh"), list)) if x][:12],
               "metrics": metrics[:30], "checks": checks[:20], "conclusion": _sim_text(r.get("conclusion_zh"), 2000),
               "figures": figs[:6],
               "runtime_s": round(float(rt), 1) if isinstance(rt, (int, float)) and not isinstance(rt, bool)
               and 0 <= rt < 1e6 else None,
               "python": r.get("python") if isinstance(r.get("python"), str) and SIM_PKG_RE.fullmatch(r["python"]) else None,
               "packages": {k: v for k, v in list(pk.items())[:12] if isinstance(k, str) and isinstance(v, str)
                            and SIM_PKG_RE.fullmatch(k) and SIM_PKG_RE.fullmatch(v)}}
    _sim_cache[cid] = (st.st_mtime_ns, st.st_size, out)
    return out


def sim_summary(cid, brief=False):
    """The "sim" field of a case: the full validated view, or (brief, for the case list) status + title only."""
    s = _sim_load(cid)
    if s is None:
        return None
    if brief:
        return {"status": s["status"], "title": s["title"]}
    return json.loads(json.dumps(s))  # a copy: callers may annotate it


def _featured(store, cid):
    feat = common.jload(Path(store.root) / "solver" / "cases" / "featured.json") or []
    return isinstance(feat, list) and str(cid) in [str(x) for x in feat]


def sim_figure_file(store, cid, name):
    """Path of a figure of a featured case's simulation, or None (id / name not whitelisted, symlink, too large)."""
    if not isinstance(name, str) or not SIM_FIG_RE.fullmatch("figures/" + name) or not _featured(store, cid):
        return None
    s = _sim_load(cid)
    if s is None or name not in [f["name"] for f in s["figures"]]:
        return None
    d = _sim_dir(cid)
    p = d / "figures" / name if d else None
    try:
        if p is None or (d / "figures").is_symlink() or p.is_symlink() or not p.is_file():
            return None
        p.resolve().relative_to(d.resolve())
        if not 0 < p.stat().st_size <= SIM_FIG_MAX:
            return None
        with p.open("rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
    except (OSError, ValueError):
        return None
    return p


def engine_label(e):
    """The model a case invoked, e.g. "Codex（GPT-6.1 Sol）"; older case files credited the model's own web search."""
    return re.sub(r"\s*(原生|内置)联网检索\s*", "", str(e or "")).strip() or None


def _problem_points():
    """Three-point rewrites of the featured case questions (研究对象 / 场景与需求 / 目标), newest curation file wins;
    the recorded question itself stays as it was asked."""
    files = sorted((common.REPO / "studio" / "solve" / "curation").glob("problem_points_*.json"))
    return (common.jload(files[-1]) or {}) if files else {}


def _case_titles():
    """Standardised case titles (研究对象/场景：计算方法), newest curation file wins; the case records keep their own."""
    files = sorted((common.REPO / "studio" / "solve" / "curation").glob("case_titles_*.json"))
    return (common.jload(files[-1]) or {}) if files else {}


def cases(store):
    """Featured engineering cases for the home page (solver/cases/featured.json lists ids in order)."""
    cdir = Path(store.root) / "solver" / "cases"
    feat = common.jload(cdir / "featured.json") or []
    out = []
    for cid in feat:
        c = common.jload(cdir / f"{cid}.json") if SID_RE.fullmatch(str(cid)) else None
        if c:
            row = {k: c.get(k) for k in ("id", "job", "title", "path", "path_zh", "problem", "engine", "answer_type", "real_s", "counts", "turns", "tagline", "highlights", "evaluation")}
            row["engine"] = engine_label(row.get("engine"))
            row["title"] = _case_titles().get(str(cid)) or row.get("title")
            pts = _problem_points().get(str(cid))
            if isinstance(pts, dict):
                row["problem_points"] = pts
            row["sim"] = sim_summary(str(cid), brief=True)
            out.append(row)
    return out


def case(store, cid):
    """One featured case.  Only ids listed in featured.json are served (not featured.json itself, nor unlisted files)."""
    cdir = Path(store.root) / "solver" / "cases"
    feat = common.jload(cdir / "featured.json") or []
    if not SID_RE.fullmatch(cid or "") or not isinstance(feat, list) or cid not in [str(x) for x in feat]:
        raise SolveError(404, "未找到该案例")
    c = common.jload(cdir / f"{cid}.json")
    if not isinstance(c, dict) or str(c.get("id")) != cid or not c.get("job"):
        raise SolveError(404, "未找到该案例")
    c = common.public_paths(c)
    pts = _problem_points().get(cid)
    if isinstance(pts, dict):
        c["problem_points"] = pts
    c["engine"] = engine_label(c.get("engine"))
    c["title"] = _case_titles().get(cid) or c.get("title")
    c["pdfs"] = pdf_index(Path(store.root) / "solve" / str(c["job"]), True) if SID_RE.fullmatch(str(c["job"])) else []
    c["package"] = case_package(store, cid)
    c["sim"] = sim_summary(cid)
    for e in c.get("events") or []:
        if e.get("kind") in ("think", "list"):  # the replay shows neither private drafts nor folder listings: not served
            e.pop("text", None)
            e.pop("out", None)
    texts = [e.get("text") for e in c.get("events") or [] if e.get("kind") == "say"]
    if SID_RE.fullmatch(str(c["job"])):
        d = Path(store.root) / "solve" / str(c["job"])
        texts += [output_text(d, str(e["md"])) for e in c.get("events") or [] if e.get("md")]
    c["math"] = mathml.table(*texts)
    return c


def _created_ts(j):
    """Sort key of a job: its creation time (ISO 8601, any offset); unparsable or missing times sort last."""
    try:
        return datetime.datetime.fromisoformat(str(j.get("created"))).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return float("-inf")


def listing(store, owner=None, internal=True):
    """Latest solve jobs; a visitor (not internal) gets only the jobs submitted from their own browser."""
    root = Path(store.root) / "solve"
    if not root.is_dir():
        return []
    jobs = []
    for d in root.iterdir():
        j = common.jload(d / "job.json")
        if isinstance(j, dict) and j.get("id") and (internal or (owner and j.get("owner") == owner)):
            jobs.append((d, j))
    jobs.sort(key=lambda x: (_created_ts(x[1]), str(x[1]["id"])), reverse=True)  # newest first, then cap
    rows = []
    for d, j in jobs[:60]:
        card = artifact(d, "analyze", "problem_card.json") or {}
        sol = artifact(d, "synthesize", "solution.json") or {}
        rows.append({"id": j["id"], "created": j.get("created"), "state": j.get("state"), "title": card.get("title_zh"),
                     "problem": (j.get("problem") or "")[:160], "answer_type": sol.get("answer_type"), "test_id": j.get("test_id")})
    return rows


def model_opts(h, fields, opts):
    """Model and PDF-parser choice of a solve job (same choices as the reproduction composer).  Returns the keys,
    which never touch the disk: the server keeps them in memory and hands them to the runner's environment."""
    keys = {}
    model = str(fields.get("model") or "").strip()
    if model:
        spec = runner.model_spec(h.store.cfg, model)
        if not spec:
            raise SolveError(400, "未知的模型")
        if spec.get("beta") and not (hasattr(h, "is_internal") and h.is_internal()):
            raise SolveError(403, f"{spec.get('label', model)} 只在本地部署时可用（使用本机已登录的 Codex CLI），网页版请选择填写自己 API Key 的模型")
        opts["model"] = model
        if spec.get("provider") != "codex":
            ak = str(fields.get("agent_key") or "").strip()
            internal = hasattr(h, "is_internal") and h.is_internal()
            if not ak and spec.get("provider") != "custom" and common.platform_key(h.store.cfg, model, internal):
                ak = common.platform_key(h.store.cfg, model, internal)  # the quota is taken in create(), after every check passed
                opts["platform_key"] = True
            if not re.fullmatch(r"[A-Za-z0-9._\-]{16,512}", ak):
                raise SolveError(400, f"请填写 {spec.get('label', model)} 的 API Key")
            keys["agent"] = ak
            opts["agent_key_hint"] = "平台提供" if opts.get("platform_key") else jobrunner.mask_key(ak)
            name = str(fields.get("agent_model") or "").strip()
            if name and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", name):
                raise SolveError(400, "模型名称格式不正确")
            opts["agent_model"] = None if opts.get("platform_key") else (name or None)  # the platform key runs only its configured model
            if spec.get("provider") == "custom":
                base = str(fields.get("agent_base_url") or "").strip()
                if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?", base):
                    raise SolveError(400, "自定义接口地址须为 https 地址")
                if not name:
                    raise SolveError(400, "自定义接口须填写模型名称")
                opts["agent_base_url"] = base
    opts["server_parse"] = common.server_parse_ok(h.store.cfg, hasattr(h, "is_internal") and h.is_internal())
    mk = str(fields.get("mineru_key") or "").strip()
    if mk:
        if not re.fullmatch(r"[A-Za-z0-9._\-]{8,4096}", mk):
            raise SolveError(400, "MinerU API Key 格式不正确")
        keys["mineru"] = mk
        opts["mineru_key_hint"] = jobrunner.mask_key(mk)
    return keys


def create(h):
    s = h.store
    max_bytes = int(s.cfg.get("upload", {}).get("max_mb", 300)) * 1024 * 1024
    fields, files = multipart(h, max_bytes)
    problem = str(fields.get("problem") or fields.get("prompt") or "").strip()[:MAX_PROBLEM]
    if len(problem) < 8 and not files:
        raise SolveError(400, "请描述要解决的潮流问题（可附上资料）")
    opts = {"scope": fields.get("scope") or "auto", "effort": fields.get("effort") or None, "test_id": fields.get("test_id") or None,
            "owner": h.owner(create=True) if hasattr(h, "owner") else None}
    opts["depth"] = fields.get("depth", "full")
    if opts["depth"] not in runner.DEPTHS:
        raise SolveError(400, "求解深度须为 full 或 advise")
    if opts["effort"] and opts["effort"] not in jobrunner.EFFORTS:
        raise SolveError(400, "推理强度无效")
    keys = model_opts(h, fields, opts)
    for key in keys.values():
        problem = problem.replace(key, "***")
        for field in ("test_id", "agent_model", "agent_base_url"):
            if key in str(opts.get(field) or ""):
                raise SolveError(400, "请勿在任务参数中填写密钥")
    if opts.get("platform_key"):
        why = common.platform_quota_take(s.root, s.cfg, "solve")
        if why:
            raise SolveError(429, why)
    try:
        for _ in range(5):
            sid = "s" + time.strftime("%y%m%d%H%M%S") + secrets.token_hex(2)
            try:
                job = runner.create(s.root, sid, problem, files, opts, s.cfg)
                break
            except FileExistsError:
                continue
        else:
            raise SolveError(500, "无法分配任务编号，请重试")
    except Exception:
        if opts.get("platform_key"):
            common.platform_quota_refund(s.root, "solve")  # a request that never became a job costs nothing
        raise
    h.server.set_solve_keys(sid, keys.get("mineru"), keys.get("agent"))
    h.server.launch_solve(sid, None)
    return {"id": sid, "state": job["state"]}


def upload(h, sid, item):
    d = jdir(h.store, sid)
    if not re.fullmatch(r"F\d{1,2}", item or ""):
        raise SolveError(404, "未知的文献编号")
    _, files = multipart(h, 80 * 1024 * 1024)
    if not files:
        raise SolveError(400, "没有收到文件")
    name, data = files[0]
    ext = Path(name).suffix.lower()
    if ext not in (".pdf", ".md", ".txt", ".tex"):
        raise SolveError(400, "请上传 PDF 或 Markdown / TeX 文本")
    if ext == ".pdf" and not uploads.is_pdf(data):
        raise SolveError(400, "文件不是有效的 PDF")
    sup = d / "input" / "supplied"
    sup.mkdir(parents=True, exist_ok=True)
    for old in sup.glob(f"{item}.*"):
        old.unlink()
    (sup / f"{item}{ext}").write_bytes(data)
    def mark(j):
        for x in j.get("fulltext") or []:
            if x.get("id") == item:
                x["state"] = "uploaded"
                x["upload_name"] = uploads.safe_name(name)
    runner.locked_mutate(h.store.root, sid, mark)
    return {"ok": True, "item": item}


def ask(h, sid):
    """A follow-up turn: the engineer's next question (optionally with files, e.g. the PDFs the agent asked for)."""
    d = jdir(h.store, sid)
    fields, files = multipart(h, 80 * 1024 * 1024)
    msg = str(fields.get("message") or "").strip()[:MAX_PROBLEM]
    mode = str(fields.get("mode") or "ask")
    if len(msg) < 2 and not files:
        raise SolveError(400, "请输入追问内容")
    if mode not in turns.MODES:
        raise SolveError(400, "未知的追问类型")
    with h.server.job_lock("solve:" + sid):
        j = runner.load(h.store.root, sid)
        if j.get("state") in ("running", "queued", "turn_running", "turn_queued") and h.server.solve_alive(j):
            raise SolveError(409, "上一步仍在进行，请稍候再追问")
        if not (d / "out" / "solution.json").is_file():
            raise SolveError(409, "首轮回答完成后才能追问")
        mk = str(fields.get("mineru_key") or "").strip()
        if mk:  # PDFs attached to this turn parsed with the visitor's own MinerU API key
            if not re.fullmatch(r"[A-Za-z0-9._\-]{8,4096}", mk):
                raise SolveError(400, "MinerU API Key 格式不正确")
            h.server.set_solve_keys(sid, mk, None)
            runner.locked_mutate(h.store.root, sid, lambda jj: jj.update(mineru_key_hint=jobrunner.mask_key(mk)))
        charged = _platform_charge(h, j, "solve_turn")  # every follow-up turn on the platform key counts against the quota
        try:
            n = turns.add_turn(h.store.root, sid, msg, files, mode, sim=str(fields.get("simulated") or "") in ("1", "true"))
        except Exception:
            if charged:
                common.platform_quota_refund(h.store.root, "solve_turn")
            raise
        h.server.launch_turn(sid, n)
    return {"ok": True, "turn": n}


def _platform_charge(h, j, what):
    """A job that runs on the platform key pays one quota unit for each further agent run; raises 429 when spent."""
    if j.get("agent_key_hint") != "平台提供":
        return False
    why = common.platform_quota_take(h.store.root, h.store.cfg, what)
    if why:
        raise SolveError(429, why)
    _platform_rekey(h, j)
    return True


def _platform_rekey(h, j):
    """Keys live in server memory only: after a restart a job on the platform key gets that key again (own machine)."""
    srv = h.server
    if not hasattr(srv, "set_solve_keys") or srv.solve_agent_key(j.get("id")):
        return
    key = common.platform_key(h.store.cfg, j.get("model"), hasattr(h, "is_internal") and h.is_internal())
    if key:
        srv.set_solve_keys(j["id"], agent_key=key)


def cont(h, sid, skip=False):
    jdir(h.store, sid)
    with h.server.job_lock("solve:" + sid):  # one launch per click storm
        j = runner.load(h.store.root, sid)
        if j.get("state") != "waiting_fulltext":
            raise SolveError(409, "任务当前不在等待上传全文状态")
        runner.locked_mutate(h.store.root, sid, lambda jj: jj.update(state="queued", **({"skip_fulltext": True} if skip else {})))
        h.server.launch_solve(sid, "fulltext")
    return {"ok": True}


def retry(h, sid):
    jdir(h.store, sid)
    with h.server.job_lock("solve:" + sid):
        j = runner.load(h.store.root, sid)
        if j.get("state") in ("running", "queued") and h.server.solve_alive(j):
            raise SolveError(409, "任务仍在运行")
        step = ((j.get("cycle") or {}).get("todo") or [None])[0] or next((st["name"] for st in j.get("steps") or [] if st.get("state") in ("error", "stopped", "running", "pending", "waiting")), None)
        if not step:
            last = (j.get("turns") or [None])[-1]
            if isinstance(last, dict) and last.get("state") in ("stopped", "error"):
                if j.get("state") in ("turn_running", "turn_queued") and h.server.solve_alive(j):
                    raise SolveError(409, "本轮仍在进行")
                n = last.get("n")
                _platform_charge(h, j, "solve_turn")

                def requeue(jj):
                    for t in jj.get("turns") or []:
                        if t.get("n") == n:
                            t.update(state="queued", error=None, finished=None)
                    jj.update(state="turn_queued")
                runner.locked_mutate(h.store.root, sid, requeue)
                h.server.launch_turn(sid, n)
                return {"ok": True, "turn": n}
            raise SolveError(409, "任务已完成")
        _platform_charge(h, j, "solve_retry")
        runner.locked_mutate(h.store.root, sid, lambda jj: jj.update(state="queued"))
        h.server.launch_solve(sid, step)
    return {"ok": True, "from_step": step}


def _start_repro(h, sid, name, data):
    """A reproduction job started from a solve job runs on the solve job's own model and key (the visitor's key, kept
    in server memory); a platform key or the internal Codex model is used only on the group's own machine."""
    s = h.store
    prompt = f"复现论文潮流结果，并在 IES134 上与该类问题的基准方法比较（来自方法检索任务 {sid}）。"
    mcfg = s.cfg.get("models") or {}
    internal = hasattr(h, "is_internal") and h.is_internal()
    sj = runner.load(s.root, sid) or {}
    own = h.server.solve_agent_key(sid) if hasattr(h.server, "solve_agent_key") else None
    key, hint, agent_model, agent_base = None, None, None, None
    if own and sj.get("model"):
        model, key, hint = sj["model"], own, sj.get("agent_key_hint")
        agent_model, agent_base = sj.get("agent_model"), sj.get("agent_base_url")
    else:
        model = mcfg.get("default") or ""
        spec = runner.model_spec(s.cfg, model) or {}
        if spec.get("provider") not in (None, "codex", "custom"):
            key = common.platform_key(s.cfg, model, internal)
            why = None if key else ("该方法检索任务的 API Key 已不在服务器内存中（服务器重启后需重新填写），"
                                    "请在工作台上传该论文并填写自己的 API Key")
            if key:
                why, hint = common.platform_quota_take(s.root, s.cfg, "repro"), "平台提供"
            if why:
                if not internal:
                    raise SolveError(400 if not key else 429, why)
                key, hint, model = None, None, mcfg.get("coder") or ""  # group's own machine: internal Codex model
    for _ in range(5):
        jid = time.strftime("%y%m%d%H%M%S") + secrets.token_hex(3)
        try:
            jobrunner.create_job(s.root, jid, None, None, prompt, model, s.cfg, files=[(name, data)],
                                 agent_key_hint=hint if key else None, agent_model=agent_model, agent_base_url=agent_base,
                                 owner=sj.get("owner") or (h.owner(create=True) if hasattr(h, "owner") else None))
            break
        except FileExistsError:
            continue
    else:
        raise SolveError(500, "无法分配任务编号")
    if key:
        h.server.set_agent_key(jid, key)
    h.server.launch_job(jid, None)
    return jid


def reproduce(h, sid, item):
    """Start a normal reproduction job from a full text this solve job obtained."""
    d = jdir(h.store, sid)
    j = runner.load(h.store.root, sid)
    m = re.fullmatch(r"T(\d{1,2})/([^/\\]{1,200})", item or "")
    if m:  # a paper the engineer attached to a follow-up turn
        src = d / "input" / "turns" / f"T{m.group(1)}_files" / m.group(2)
        if not src.is_file() or src.suffix.lower() not in (".pdf", ".md"):
            raise SolveError(400, "找不到该附件")
        done = next((x for x in j.get("repro_jobs") or [] if x.get("item") == item), None)
        if done:
            return {"job_id": done["job"]}
        jid = _start_repro(h, sid, src.name, src.read_bytes())
        runner.locked_mutate(h.store.root, sid, lambda jj: jj.setdefault("repro_jobs", []).append(
            {"item": item, "job": jid, "name": src.name, "turn": int(m.group(1)), "t": common.now()}))
        return {"job_id": jid}
    it = next((x for x in j.get("fulltext") or [] if x.get("id") == item), None)
    if not it or not str(it.get("state", "")).startswith("delivered"):
        raise SolveError(400, "该论文的全文尚未取得")
    if it.get("repro_job"):
        return {"job_id": it["repro_job"]}
    md = next(iter(sorted((d / "fulltext").glob(f"{item}_*.md"))), None)
    if not md:
        raise SolveError(400, "找不到该论文的全文文本")
    jid = _start_repro(h, sid, md.name, md.read_bytes())

    def mark(jj):
        for x in jj.get("fulltext") or []:
            if x.get("id") == item:
                x["repro_job"] = jid
    runner.locked_mutate(h.store.root, sid, mark)
    return {"job_id": jid}
