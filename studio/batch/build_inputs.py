"""Stage the batch inputs from the private literature pack (runs on the Mac).

    python build_inputs.py --pack LITERATURE_PACK --cites cites.json --mineru-batch DIR --out BATCH_ROOT

For every candidate paper it writes BATCH_ROOT/papers/<key>/src/{paper.md, images/, meta.json}.
Text source, best first: a MinerU 4 parse with images (pack papers/<id>/mineru4, or the batch parse
of the supplied PDFs), else the Zotero MinerU cache full.md (no images).
Copyrighted text stays private: BATCH_ROOT is outside git and only goes to the project servers.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

# not reproducible as methods for this batch: reviews, tool/AI papers, books, the IES134 paper itself,
# duplicates (98LAES3I = sun2020_rapid; WDY52IF4 = the thesis entry), the thesis
EXCLUDE = {
    "mancarella2014_mes", "cho2014_cchp", "KVWQA6RP", "zhang2024_review", "zimmerman2011_matpower",
    "thurner2018_pandapower", "lohmeier2020_pandapipes", "starace2025_paperbench", "seo2026_paper2code",
    "li2026_autosota", "miao2026_paper2agent", "niu2025_mineru25", "8G5V4HEA", "sun2026_ies134",
    "98LAES3I", "WDY52IF4", "liu2013_thesis", "EZIJX6E3",
}
# priority boost: the project's anchor papers (Liu baseline, Sun 2020, the 2019 VSI method)
PRIORITY = {"liu2016_barry": 3, "sun2020_rapid": 2, "huang2019_vsi": 1}


def short_label(authors, year, title):
    if authors:
        last = authors[0].split()[-1]
        return f"{last} {year}" if len(authors) == 1 else (f"{last} & {authors[1].split()[-1]} {year}" if len(authors) == 2 else f"{last} et al. {year}")
    return f"{title[:24]} {year}"


def pick_text(pack: Path, mb: Path, key: str):
    """Return (markdown_path, images_dir or None, source_label)."""
    p = pack / "papers" / key / "mineru4"
    if (p / "markdown.md").exists():
        return p / "markdown.md", (p / "images" if (p / "images").is_dir() else None), "mineru4"
    for tier in ("standard", "pipeline"):
        q = mb / key / "paper" / tier
        if (q / "markdown.md").exists():
            return q / "markdown.md", (q / "images" if (q / "images").is_dir() else None), f"mineru4-{tier}"
    cands = [d / key / "mineru" / "full.md" for d in sorted(pack.glob("supplied_*")) if d.is_dir()]
    for z in cands + [pack / "papers" / key / "mineru" / "full.md"]:
        if z.exists():
            return z, None, "zotero-mineru-cache"
    return None, None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--cites", required=True)
    ap.add_argument("--mineru-batch", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    pack, out = Path(a.pack), Path(a.out)
    mb = Path(a.mineru_batch) if a.mineru_batch else Path("/nonexistent")
    cites = {c["key"]: c for c in json.loads(Path(a.cites).read_text())}
    rows = []
    only = set(filter(None, a.only.split(",")))
    for key, c in cites.items():
        if key in EXCLUDE or (only and key not in only):
            continue
        md, img, srclabel = pick_text(pack, mb, key)
        if md is None:
            print("no text:", key)
            continue
        d = out / "papers" / key / "src"
        d.mkdir(parents=True, exist_ok=True)
        txt = md.read_text(errors="ignore")
        (d / "paper.md").write_text(txt)
        if img is not None:
            if (d / "images").exists():
                shutil.rmtree(d / "images")
            shutil.copytree(img, d / "images")
        authors = []
        for x in c.get("authors") or []:
            w = x.split()
            if len(w) % 2 == 0 and w[: len(w) // 2] == w[len(w) // 2:]:
                x = " ".join(w[: len(w) // 2])  # OpenAlex sometimes doubles a display name
            authors.append(x)
        authors = list(dict.fromkeys(authors))
        c["authors"] = authors
        meta = {
            "key": key, "title": c.get("title"), "year": c.get("year"), "doi": c.get("doi"),
            "venue": c.get("venue"), "authors": c.get("authors") or [], "cites": c.get("cites") or 0,
            "label": short_label(c.get("authors") or [], c.get("year"), c.get("title") or key),
            "priority": PRIORITY.get(key, 0), "text_source": srclabel, "chars": len(txt),
        }
        old = d / "meta.json"
        if old.exists():
            prev = json.loads(old.read_text())
            for k in ("force", "user_upload"):
                if k in prev:
                    meta[k] = prev[k]
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        rows.append(meta)
    rows.sort(key=lambda m: (-m["priority"], -(m["cites"] or 0)))
    (out / "manifest.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    for m in rows:
        print(f"{m['key']:24s} {m['cites']:5d} {m['text_source']:22s} {m['label']}")
    print(len(rows), "papers staged")


if __name__ == "__main__":
    main()
