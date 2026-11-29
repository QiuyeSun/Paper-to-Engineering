"""Dump vector drawings and text spans of selected PDF pages to JSON (needs PyMuPDF).

Usage: python dump_pdf_vectors.py <pdf> <out_dir> <page1> [<page2> ...]   (1-based page numbers)
Writes page-<n>_drawings.json (fill/stroke colour, bbox, path items) and page-<n>_text.json
(span text, bbox, font, size), plus page-<n>_<dpi>dpi.png renders.
The paper's Fig. E1/E2 are vector graphics (pdfimages lists no raster images on p.32-33), so bar
heights and marker centres can be read back in data units once the axes are calibrated from the
tick labels.
"""
import json
import sys
from pathlib import Path

import pymupdf


def _write(path, text):
    """UTF-8, LF line ends on every platform."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def pt(p):
    return [round(p.x, 4), round(p.y, 4)]


def item_to_list(it):
    kind = it[0]
    out = [kind]
    for x in it[1:]:
        if hasattr(x, "x") and hasattr(x, "y"):
            out.append(pt(x))
        elif hasattr(x, "x0"):
            out.append([round(x.x0, 4), round(x.y0, 4), round(x.x1, 4), round(x.y1, 4)])
        elif hasattr(x, "ul"):  # quad
            out.append([pt(x.ul), pt(x.ur), pt(x.ll), pt(x.lr)])
        else:
            out.append(x if isinstance(x, (int, float, str)) else str(x))
    return out


def main():
    pdf, out_dir, pages = sys.argv[1], Path(sys.argv[2]), [int(p) for p in sys.argv[3:]]
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf)
    for pno in pages:
        page = doc[pno - 1]
        drawings = []
        for d in page.get_drawings():
            drawings.append({
                "type": d.get("type"),
                "fill": d.get("fill"),
                "color": d.get("color"),
                "width": d.get("width"),
                "fill_opacity": d.get("fill_opacity"),
                "closePath": d.get("closePath"),
                "rect": [round(v, 4) for v in d["rect"]],
                "items": [item_to_list(it) for it in d["items"]],
            })
        _write(out_dir / f"page-{pno}_drawings.json", json.dumps(drawings))
        spans = []
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                for s in line["spans"]:
                    spans.append({"text": s["text"], "bbox": [round(v, 3) for v in s["bbox"]],
                                  "font": s["font"], "size": round(s["size"], 3),
                                  "dir": [round(v, 4) for v in line.get("dir", (1, 0))],
                                  "origin": [round(v, 3) for v in s.get("origin", (0, 0))]})
        _write(out_dir / f"page-{pno}_text.json", json.dumps(spans, ensure_ascii=False))
        print(pno, "drawings", len(drawings), "spans", len(spans), "page rect", page.rect)
    doc.close()


if __name__ == "__main__":
    main()
