"""MinerU output -> the agent's paper files.

    full.md   MinerU's markdown, copied byte for byte.
    pages.md  a deterministic re-rendering of MinerU's content_list.json: `<!-- page N -->` markers (N = PDF page,
              1-based), the printed page label as a comment, text and equations in reading order, tables as pipe
              rows under `<!-- table label="Table 4" page=12 cols=7 merged=0 -->` and their caption, figures as
              their caption with a note that the image is not included.  Same words as full.md, plus page numbers.
              Tables are the expanded grid: a cell with rowspan/colspan is repeated in every row and column it
              covers (`merged` counts such cells), so every pipe row has `cols` cells and a value's column is the
              same in every row.

Inputs are either a MinerU directory (full.md, content_list.json, optional images/) or a MinerU cache zip (as the
Zotero plug-in stores it), unpacked after a member-name check.
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path

from .validate import expand_table_html

RENDER_VERSION = "paperflow-mineru-pages/2"


def table_rows(table_html: str) -> list:
    """The table's expanded grid (rowspan/colspan cells repeated; see validate.expand_table_html)."""
    return expand_table_html(table_html)


def merged_cells(table_html: str) -> int:
    return len(re.findall(r"<t[dh][^>]*\b(?:rowspan|colspan)\s*=\s*[\"']?(?:[2-9]|\d{2,})", str(table_html), flags=re.I))


def _label(captions: list) -> str:
    for c in captions or []:
        m = re.match(r"\s*(Table\s+[A-Za-z]?\d+[a-z]?)\b", c)
        if m:
            return m.group(1)
    return ""


def render_pages(blocks: list) -> str:
    out, page = [f"<!-- rendered from MinerU content_list.json by {RENDER_VERSION} -->"], None
    for b in blocks:
        p = int(b.get("page_idx", 0)) + 1
        if p != page:
            page = p
            out += ["", f"<!-- page {p} -->", ""]
        t = b.get("type")
        if t == "page_number":
            out.append(f"<!-- printed page label: {str(b.get('text', '')).strip()} -->")
        elif t in ("text", "header", "footer", "page_footnote", "ref_text", "aside_text", "list"):
            txt = str(b.get("text", "")).strip()
            if not txt and isinstance(b.get("list_items"), list):
                txt = "\n".join(str(x) for x in b["list_items"])
            if txt:
                lvl = b.get("text_level")
                out.append(("#" * int(lvl) + " " if isinstance(lvl, int) and lvl > 0 else "") + txt)
                out.append("")
        elif t == "equation":
            txt = str(b.get("text", "")).strip()
            if txt:
                out += [txt, ""]
        elif t == "table":
            caps = [str(c) for c in b.get("table_caption") or []]
            body = str(b.get("table_body", ""))
            grid = table_rows(body)
            ncol = max((len(r) for r in grid), default=0)
            out.append(f'<!-- table label="{_label(caps)}" page={p} cols={ncol} merged={merged_cells(body)} -->')
            if caps:
                out.append(" ".join(caps))
            for row in grid:
                out.append("| " + " | ".join(row) + " |")
            for f in b.get("table_footnote") or []:
                out.append(str(f))
            out.append("")
        elif t in ("image", "chart"):
            caps = [str(c) for c in (b.get("image_caption") or b.get("chart_caption") or [])]
            foot = [str(c) for c in (b.get("image_footnote") or b.get("chart_footnote") or [])]
            out.append(f"[{t}: image not included] " + " ".join(caps + foot))
            if str(b.get("content", "")).strip():
                out.append(str(b["content"]).strip())
            out.append("")
        else:
            txt = str(b.get("text", "")).strip()
            if txt:
                out += [txt, ""]
    return "\n".join(out).rstrip() + "\n"


def _safe_members(z: zipfile.ZipFile) -> list:
    names = []
    for n in z.namelist():
        p = Path(n)
        if n.startswith("/") or ".." in p.parts or ":" in n or "\\" in n:
            raise ValueError(f"unsafe member name in MinerU zip: {n!r}")
        names.append(n)
    return names


def unpack_zip(zip_path: Path, dest: Path) -> Path:
    """Unpack a MinerU cache zip into dest (refusing absolute or parent paths); returns the folder with full.md."""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for n in _safe_members(z):
            if n.endswith("/"):
                continue
            target = dest / n
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(n) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    hits = sorted(dest.rglob("full.md"))
    if not hits:
        raise FileNotFoundError(f"no full.md in {zip_path}")
    return hits[0].parent


def write_paper_files(mineru_dir: Path, dest: Path) -> dict:
    """full.md (+ pages.md, images/) of one paper into dest; returns {name: description}."""
    mineru_dir, dest = Path(mineru_dir), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    full = mineru_dir / "full.md"
    if not full.is_file() and (mineru_dir / "markdown.md").is_file():
        full = mineru_dir / "markdown.md"  # MinerU 4 (env/mineru; literature_pack papers/<id>/mineru4/)
    if not full.is_file():
        raise FileNotFoundError(f"{mineru_dir}/full.md or markdown.md not found")
    shutil.copyfile(full, dest / "full.md")
    made = {"full.md": "MinerU markdown (verbatim)"}
    cl = mineru_dir / "content_list.json"
    if cl.is_file():
        blocks = json.loads(cl.read_text(encoding="utf-8"))
        (dest / "pages.md").write_bytes(render_pages(blocks).encode("utf-8"))    # bytes: no CRLF on Windows (hashed)
        made["pages.md"] = f"paginated rendering of content_list.json ({RENDER_VERSION})"
    img = mineru_dir / "images"
    if img.is_dir():
        n = 0
        for f in sorted(img.iterdir()):
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
                (dest / "images").mkdir(exist_ok=True)
                shutil.copyfile(f, dest / "images" / f.name)
                n += 1
        if n:
            made["images/"] = f"{n} MinerU figure/table images"
    return made
