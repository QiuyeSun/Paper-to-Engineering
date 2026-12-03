"""Multi-file uploads: the paper plus supplementary data, code and archives (stdlib only).

One upload = one paper.  Accepted:
  paper text   .pdf (MinerU)  .md .markdown .tex .txt .html .htm .docx (converted here)
  data / code  tables, matrices, scripts, notebooks, case files, figures (see DATA_EXT)
  archives     .zip .tar .tar.gz .tgz .tar.bz2 .tbz2 .tar.xz .txz .gz  (.7z / .rar if `7z` or `bsdtar` exists)
The main paper is the file the user marked, else the first PDF, else the first other paper-text file, else a PDF
(or paper-text file) found inside an archive.  Every other file goes to <job>/supplied/ with MANIFEST.json;
archives are unpacked into supplied/<archive name>/ with path, size and member-count limits (no links, no
absolute or parent paths, no device files).  Supplementary PDFs are parsed by the job runner as well.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

PAPER_EXT = {".pdf", ".md", ".markdown", ".tex", ".txt", ".html", ".htm", ".docx"}
DATA_EXT = {
    # tables and structured text
    ".csv", ".tsv", ".txt", ".dat", ".json", ".jsonl", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log",
    ".xlsx", ".xlsm", ".xls", ".ods", ".parquet", ".feather", ".arrow", ".sqlite", ".db", ".sql",
    # numerical
    ".mat", ".npy", ".npz", ".h5", ".hdf5", ".hdf", ".nc", ".pkl", ".pickle",
    # code / models
    ".m", ".py", ".ipynb", ".r", ".jl", ".gms", ".gdx", ".mod", ".run", ".lp", ".mps", ".ampl", ".c", ".cpp",
    ".h", ".java", ".js", ".ts", ".sh", ".f90", ".f", ".slx", ".mdl", ".fmu", ".mo", ".tex", ".bib", ".md",
    # power / energy case formats
    ".raw", ".dyr", ".cdf", ".epc", ".pwf", ".dss", ".bus", ".aux", ".glm", ".inp", ".cas", ".uct",
    # GasLib network/scenario/compressor XML; GIS layers (district and pipeline maps)
    ".net", ".scn", ".cs", ".geojson", ".gpkg", ".shp", ".shx", ".dbf", ".prj", ".cpg",
    # documents and figures
    ".pdf", ".docx", ".doc", ".pptx", ".rtf", ".odt", ".html", ".htm", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".tif", ".tiff", ".bmp", ".webp", ".eps",
}
ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".txz", ".zip", ".tar", ".gz", ".7z", ".rar")
NOT_SUPP = re.compile(r"(supp|appendix|annex|si[_\-. ]|supplement|附录|补充)", re.I)

LIMITS = {"max_files": 60, "max_members": 5000, "max_unpacked_mb": 2048, "max_member_mb": 1024, "max_supp_pdfs": 5}


class UploadError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def suffix(name: str) -> str:
    n = name.lower()
    for s in ARCHIVE_SUFFIXES:
        if n.endswith(s):
            return s
    return Path(n).suffix


def kind_of(name: str) -> str:
    s = suffix(name)
    if s in ARCHIVE_SUFFIXES:
        return "archive"
    if s in PAPER_EXT or s in DATA_EXT:
        return "file"
    return "unknown"


def safe_name(name: str, fallback="file") -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(name or "")).replace("\\", "/")
    name = PurePosixPath(name).name.strip().strip(".") or fallback
    name = re.sub(r"[<>:\"|?*]", "_", name)[:180]
    return name or fallback


def safe_rel(name: str):
    """Archive member path -> safe relative POSIX path, or None (absolute, parent refs, empty)."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if parts[0] == "__MACOSX" or parts[-1] in (".DS_Store", "Thumbs.db") or parts[-1].startswith("._"):
        return None
    parts = [re.sub(r"[<>:\"|?*]", "_", p)[:180] for p in parts]
    return "/".join(parts)


def uniq(dirp: Path, name: str) -> Path:
    p = dirp / name
    stem, ext, i = Path(name).stem, Path(name).suffix, 2
    while p.exists():
        p = dirp / f"{stem}_{i}{ext}"
        i += 1
    return p


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def is_pdf(b: bytes) -> bool:
    return b[:1024].lstrip().startswith(b"%PDF")


# ---- archives ----------------------------------------------------------------------------------
class _Budget:
    def __init__(self, lim):
        self.lim, self.members, self.bytes = lim, 0, 0

    def take(self, n):
        self.members += 1
        self.bytes += max(0, n)
        if self.members > self.lim["max_members"]:
            raise UploadError(f"压缩包内文件过多（上限 {self.lim['max_members']} 个）")
        if n > self.lim["max_member_mb"] * 1048576:
            raise UploadError(f"压缩包内单个文件过大（上限 {self.lim['max_member_mb']} MB）")
        if self.bytes > self.lim["max_unpacked_mb"] * 1048576:
            raise UploadError(f"压缩包解压后过大（上限 {self.lim['max_unpacked_mb']} MB）")


def _copy_limited(src, dst: Path, cap: int):
    n = 0
    with dst.open("wb") as f:
        while True:
            b = src.read(1 << 20)
            if not b:
                break
            n += len(b)
            if n > cap:
                raise UploadError("压缩包内文件解压后超出声明大小（可能是压缩炸弹）")
            f.write(b)
    return n


def extract_archive(data: bytes, name: str, dest: Path, budget: _Budget):
    """Unpack into dest. Returns (members, skipped). Raises UploadError on corrupt or oversized archives."""
    dest.mkdir(parents=True, exist_ok=True)
    s = suffix(name)
    members, skipped = [], []

    def place(rel, size_hint, opener):
        r = safe_rel(rel)
        if r is None:
            skipped.append({"name": rel[:200], "why": "不安全或无用的路径"})
            return
        if kind_of(r) == "unknown" and suffix(r) != "":
            skipped.append({"name": r, "why": "不支持的文件类型"})
            return
        budget.take(size_hint)
        out = dest / r
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():
            out = uniq(out.parent, out.name)
        with opener() as fh:
            n = _copy_limited(fh, out, min(budget.lim["max_member_mb"] * 1048576, max(size_hint, 0) + 1048576))
        members.append({"path": out.relative_to(dest).as_posix(), "size": n})

    try:
        if s == ".zip":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for zi in z.infolist():
                    if zi.is_dir():
                        continue
                    mode = (zi.external_attr >> 16) & 0o170000
                    if mode == 0o120000:  # symlink
                        skipped.append({"name": zi.filename[:200], "why": "符号链接"})
                        continue
                    if zi.flag_bits & 0x1:
                        raise UploadError("压缩包已加密，请先解密")
                    place(zi.filename, zi.file_size, lambda zi=zi: z.open(zi))
        elif s in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"):
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
                for ti in t:
                    if ti.isdir():
                        continue
                    if not ti.isreg():
                        skipped.append({"name": ti.name[:200], "why": "链接或设备文件"})
                        continue
                    place(ti.name, ti.size, lambda ti=ti: t.extractfile(ti))
        elif s == ".gz":
            import gzip
            inner = name[:-3] or "data"
            budget.take(0)
            out = uniq(dest, safe_name(inner, "data"))
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
                n = _copy_limited(g, out, budget.lim["max_member_mb"] * 1048576)
            budget.bytes += n
            if budget.bytes > budget.lim["max_unpacked_mb"] * 1048576:
                raise UploadError("压缩包解压后过大")
            members.append({"path": out.name, "size": n})
        elif s in (".7z", ".rar"):
            return _extract_external(data, name, dest, budget)
        else:
            raise UploadError(f"不支持的压缩格式：{s}")
    except UploadError:
        raise
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError) as e:
        raise UploadError(f"压缩包 {name} 无法解压：{type(e).__name__}")
    return members, skipped


def _extract_external(data, name, dest, budget):
    """.7z / .rar through 7z or bsdtar into a scratch dir, then copy regular files through the same checks."""
    # bsdtar (libarchive) first: it refuses absolute / parent paths and does not write through links
    tool = shutil.which("bsdtar") or shutil.which("7zz") or shutil.which("7z")
    if not tool:
        return None, [{"name": name, "why": "服务器没有 7z / bsdtar，压缩包原样保存"}]
    scratch = dest.parent / (".x_" + dest.name)
    scratch.mkdir(parents=True, exist_ok=True)
    arc = scratch / safe_name(name)
    arc.write_bytes(data)
    out = scratch / "out"
    out.mkdir()
    cmd = [tool, "-xf", str(arc), "-C", str(out)] if Path(tool).name == "bsdtar" else [tool, "x", "-y", f"-o{out}", str(arc)]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=600)
        if p.returncode != 0:
            raise UploadError(f"压缩包 {name} 无法解压（{Path(tool).name} rc={p.returncode}）")
        members, skipped = [], []
        for f in sorted(out.rglob("*")):
            if f.is_symlink() or not f.is_file():
                if f.is_symlink():
                    skipped.append({"name": f.relative_to(out).as_posix(), "why": "符号链接"})
                continue
            rel = safe_rel(f.relative_to(out).as_posix())
            if rel is None or (kind_of(rel) == "unknown" and suffix(rel) != ""):
                skipped.append({"name": f.relative_to(out).as_posix()[:200], "why": "不安全路径或不支持的类型"})
                continue
            budget.take(f.stat().st_size)
            t = dest / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, t)
            members.append({"path": rel, "size": t.stat().st_size})
        return members, skipped
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# ---- paper-text conversion --------------------------------------------------------------------
def docx_to_md(data: bytes, img_dir: Path) -> str:
    """Minimal .docx -> Markdown: headings, paragraphs, tables (pipe), OMML formulas as text, embedded images."""
    import xml.etree.ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        root = ET.fromstring(z.read("word/document.xml"))
    except Exception as e:  # noqa: BLE001
        raise UploadError(f"Word 文件无法读取：{type(e).__name__}")
    rels = {}
    try:
        rr = ET.fromstring(z.read("word/_rels/document.xml.rels"))
        for r in rr:
            rels[r.get("Id")] = r.get("Target")
    except Exception:  # noqa: BLE001
        pass

    def text_of(el):
        out = []
        for n in el.iter():
            if n.tag in (W + "t", M + "t") and n.text:
                out.append(n.text)
            elif n.tag == W + "tab":
                out.append("\t")
            elif n.tag == W + "br":
                out.append("\n")
            elif n.tag.endswith("}blip"):
                rid = n.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                tgt = rels.get(rid or "")
                if tgt:
                    src = "word/" + tgt.lstrip("/") if not tgt.startswith("word/") else tgt
                    try:
                        b = z.read(src)
                        img_dir.mkdir(parents=True, exist_ok=True)
                        nm = safe_name(Path(tgt).name, "image.png")
                        (img_dir / nm).write_bytes(b)
                        out.append(f"\n![](images/{nm})\n")
                    except KeyError:
                        pass
        return "".join(out)

    lines = []
    body = root.find(W + "body")
    for el in list(body if body is not None else []):
        if el.tag == W + "p":
            style = el.find(f"{W}pPr/{W}pStyle")
            sv = (style.get(W + "val") if style is not None else "") or ""
            t = text_of(el).strip()
            if not t:
                continue
            m = re.match(r"(?i)heading\s*(\d)|^(\d)$|title", sv)
            if m:
                lvl = int(m.group(1) or m.group(2) or 1)
                lines.append("#" * min(4, lvl) + " " + t)
            else:
                lines.append(t)
        elif el.tag == W + "tbl":
            rows = []
            for tr in el.iter(W + "tr"):
                rows.append([text_of(tc).strip().replace("|", "/").replace("\n", " ") for tc in tr.iter(W + "tc")])
            if rows:
                w = max(len(r) for r in rows)
                rows = [r + [""] * (w - len(r)) for r in rows]
                lines.append("| " + " | ".join(rows[0]) + " |")
                lines.append("|" + "---|" * w)
                lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def html_to_md(raw: str) -> str:
    import html as H
    raw = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<h([1-4])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", raw)
    raw = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|table)>|<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)<li[^>]*>", "- ", raw)
    raw = re.sub(r"(?i)</t[dh]>", " | ", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = H.unescape(raw)
    return re.sub(r"\n{3,}", "\n\n", raw).strip() + "\n"


def paper_text(name: str, data: bytes, parsed: Path):
    """Non-PDF paper file -> parsed/markdown.md (+ images). Returns a short description."""
    s = suffix(name)
    parsed.mkdir(parents=True, exist_ok=True)
    if s in (".md", ".markdown", ".txt", ".tex"):
        txt = data.decode("utf-8", errors="replace")
        if s == ".tex":
            txt = f"<!-- LaTeX source uploaded as the paper ({name}) -->\n\n" + txt
        (parsed / "markdown.md").write_text(txt, encoding="utf-8")
        return {".tex": "使用上传的 LaTeX 源文件", ".txt": "使用上传的纯文本"}.get(s, "使用上传的 Markdown，跳过 MinerU")
    if s in (".html", ".htm"):
        (parsed / "markdown.md").write_text(html_to_md(data.decode("utf-8", errors="replace")), encoding="utf-8")
        return "HTML 已转为 Markdown"
    if s == ".docx":
        (parsed / "markdown.md").write_text(docx_to_md(data, parsed / "images"), encoding="utf-8")
        return "Word 文档已转为 Markdown（公式为纯文本）"
    raise UploadError(f"{name} 不能作为论文正文")


# ---- the whole upload ----------------------------------------------------------------------------
def plan(files, main_hint=None):
    """files: [(filename, bytes)] in upload order. Returns (main_index or None, list of checked entries)."""
    if not files:
        raise UploadError("没有收到文件：请拖入论文 PDF（可同时附加数据或压缩包）")
    if len(files) > LIMITS["max_files"]:
        raise UploadError(f"一次最多上传 {LIMITS['max_files']} 个文件，可先打成压缩包")
    entries = []
    for i, (fn, data) in enumerate(files):
        name = safe_name(fn, f"file{i + 1}")
        k = kind_of(name)
        if k == "unknown":
            raise UploadError(f"不支持的文件类型：{name}（支持论文 PDF/Markdown/LaTeX/Word、数据表、代码、算例文件与压缩包）")
        if not data:
            raise UploadError(f"文件为空：{name}")
        s = suffix(name)
        if s == ".pdf" and not is_pdf(data):
            raise UploadError(f"{name} 不是有效的 PDF")
        if s in (".md", ".markdown", ".txt", ".tex") and is_pdf(data):
            raise UploadError(f"{name} 实为 PDF 文件，请以 .pdf 上传")
        entries.append({"i": i, "name": name, "ext": s, "kind": k, "size": len(data)})
    main = None
    if main_hint not in (None, ""):
        hint = str(main_hint)
        for e in entries:
            if hint == str(e["i"]) or hint == e["name"] or safe_name(hint) == e["name"]:
                if e["ext"] not in PAPER_EXT:
                    raise UploadError(f"{e['name']} 不能作为论文正文（请选 PDF、Markdown、LaTeX、Word 或 HTML）")
                main = e["i"]
    if main is None:
        pdfs = [e for e in entries if e["ext"] == ".pdf"]
        pref = [e for e in pdfs if not NOT_SUPP.search(e["name"])] or pdfs
        if pref:
            main = pref[0]["i"]
        else:
            texts = [e for e in entries if e["ext"] in PAPER_EXT - {".pdf", ".txt"}] or [e for e in entries if e["ext"] == ".txt"]
            main = texts[0]["i"] if texts else None
    if main is None and not any(e["kind"] == "archive" for e in entries):
        raise UploadError("没有找到论文正文：请同时上传论文 PDF（或 Markdown / LaTeX / Word）")
    return main, entries


def store(job_dir: Path, files, main_hint=None, limits=None):
    """Write the upload into job_dir. Returns a dict for job.json:
    {"main": {"name","ext","size","from"}, "files": [...], "supplied": {"n_files","bytes","manifest"}}"""
    lim = dict(LIMITS, **(limits or {}))
    main, entries = plan(files, main_hint)
    up = job_dir / "files"
    sup = job_dir / "supplied"
    up.mkdir(parents=True, exist_ok=True)
    sup.mkdir(parents=True, exist_ok=True)
    budget = _Budget(lim)
    manifest, skipped = [], []
    main_info = None
    for e in entries:
        data = files[e["i"]][1]
        p = uniq(up, e["name"])
        p.write_bytes(data)
        e["stored"] = p.name
        e["sha256"] = sha256(data)
        if e["i"] == main:
            e["role"] = "paper"
            main_info = {"name": e["name"], "ext": e["ext"], "size": e["size"], "from": "upload", "path": f"files/{p.name}"}
            continue
        e["role"] = "supplement"
        if e["kind"] == "archive":
            target = uniq(sup, re.sub(r"(\.tar)?\.(gz|bz2|xz|zip|tar|tgz|tbz2|txz|7z|rar)$", "", e["name"], flags=re.I) or "archive")
            members, sk = extract_archive(data, e["name"], target, budget)
            if members is None:  # kept as is
                q = uniq(sup, e["name"])
                q.write_bytes(data)
                manifest.append({"path": q.name, "size": e["size"], "from": e["name"], "kind": "archive"})
                skipped += [dict(x, archive=e["name"]) for x in sk]
                continue
            e["members"] = len(members)
            for m in members:
                manifest.append({"path": f"{target.name}/{m['path']}", "size": m["size"], "from": e["name"]})
            skipped += [dict(x, archive=e["name"]) for x in sk]
        else:  # keep the folder structure of a dropped folder
            rel = safe_rel(files[e["i"]][0]) or e["name"]
            q = sup / rel
            q.parent.mkdir(parents=True, exist_ok=True)
            if q.exists():
                q = uniq(q.parent, q.name)
            shutil.copyfile(p, q)
            e["path"] = q.relative_to(sup).as_posix()
            manifest.append({"path": e["path"], "size": e["size"], "from": "upload"})
    if main_info is None:  # look for the paper inside the unpacked archives
        cands = [m for m in manifest if suffix(m["path"]) == ".pdf"]
        cands = [m for m in cands if not NOT_SUPP.search(Path(m["path"]).name)] or cands
        if not cands:
            cands = [m for m in manifest if suffix(m["path"]) in PAPER_EXT - {".pdf", ".txt", ".html", ".htm"}]
        if not cands:
            raise UploadError("压缩包中没有找到论文正文：请单独上传论文 PDF")
        cands.sort(key=lambda m: (m["path"].count("/"), -m["size"]))
        m = cands[0]
        data = (sup / m["path"]).read_bytes()
        if suffix(m["path"]) == ".pdf" and not is_pdf(data):
            raise UploadError(f"{m['path']} 不是有效的 PDF")
        manifest.remove(m)
        (sup / m["path"]).unlink()
        q = uniq(up, safe_name(Path(m["path"]).name))
        q.write_bytes(data)
        main_info = {"name": Path(m["path"]).name, "ext": suffix(m["path"]), "size": len(data), "from": m["from"], "path": f"files/{q.name}"}
    n_pdf = sum(1 for m in manifest if suffix(m["path"]) == ".pdf")
    doc = {"files": manifest, "skipped": skipped,
           "note": "Files supplied by the user with the paper (data, code, supplementary material). Archives are unpacked into sub-folders."}
    (sup / "MANIFEST.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    if not manifest:
        shutil.rmtree(sup, ignore_errors=True)
    return {"main": main_info,
            "files": [{k: e.get(k) for k in ("name", "path", "ext", "kind", "size", "role", "members", "sha256")} for e in entries],
            "supplied": {"n_files": len(manifest), "bytes": sum(m["size"] for m in manifest), "n_pdf": n_pdf,
                         "n_skipped": len(skipped), "top": [m["path"] for m in manifest[:12]]}}
