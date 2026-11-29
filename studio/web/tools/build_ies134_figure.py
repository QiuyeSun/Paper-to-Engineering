"""Web copy of the original IES134 system-structure figure (Visio SVG export from the IES-134 paper's authors).

    python studio/web/tools/build_ies134_figure.py SRC.svg [OUT.svg]
    (default OUT: studio/web/static/v2/data/ies134_structure.svg)

Keeps the drawing exactly as drawn; only for the web:
  * drops Visio metadata (<v:*> elements and attributes, <title>, <desc>), comments, doctype;
  * crops the viewBox to the drawing (the A3 page margin is removed) and makes the figure scale with its container;
  * tags every line / symbol with its energy carrier (c-elec / c-gas / c-heat / c-cold, from the stroke or fill colour
    class) so the page can bring one network to the front;
  * marks node labels N1..N134 (data-n) so the page can show the base-case power-flow results on hover;
  * replaces the Times New Roman / SimSun font names with a cross-platform serif stack.
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(sys.argv[1])
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE.parent / "static" / "v2" / "data" / "ies134_structure.svg"
VIEWBOX = "180 26 994 948"  # content box of the drawing (page frame and empty margin removed)

COLOUR_CARRIER = {"#1705ba": "c-elec", "#0070c0": "c-elec", "#002060": "c-elec",
                  "#00b050": "c-gas",
                  "#c00000": "c-heat", "#ff0000": "c-heat", "#c05046": "c-heat",
                  "#03a0bc": "c-cold"}

s = SRC.read_text(encoding="utf-8")
s = re.sub(r"<\?xml[^>]*\?>|<!DOCTYPE[^>]*>|<!--.*?-->", "", s, flags=re.S)
s = re.sub(r"<v:(\w+)\b[^>]*/>", "", s)
for _ in range(3):  # nested v: blocks
    s = re.sub(r"<v:(\w+)\b[^>]*>.*?</v:\1>", "", s, flags=re.S)
s = re.sub(r"<title>.*?</title>|<desc>.*?</desc>", "", s, flags=re.S)
s = re.sub(r'\s+v:[\w-]+="[^"]*"', "", s)
s = re.sub(r'\s+xmlns:(v|ev)="[^"]*"', "", s)

# carrier of each style class, from the colour it strokes or fills
carrier = {}
for cls, body in re.findall(r"\.(st\d+)\s*\{([^}]*)\}", s):
    for prop in ("stroke", "fill"):
        m = re.search(prop + r":(#[0-9a-fA-F]{6})", body)
        if m and m.group(1).lower() in COLOUR_CARRIER:
            carrier[cls] = COLOUR_CARRIER[m.group(1).lower()]
            break


def tag(m):
    classes = m.group(1).split()
    extra = sorted({carrier[c] for c in classes if c in carrier})
    return f'class="{" ".join(classes + extra)}"'


s = re.sub(r'class="([^"]*)"', tag, s)
s = s.replace("font-family:Times New Roman", "font-family:'Times New Roman',Times,'Nimbus Roman',serif")
s = s.replace("font-family:宋体", "font-family:'Songti SC','SimSun','Noto Serif CJK SC',serif")


def label(m):
    inner = re.sub(r"<[^>]+>", "", m.group(2)).strip()
    if re.fullmatch(r"N\d{1,3}", inner):
        return f'<text data-n="{inner}"{m.group(1)}>{m.group(2)}</text>'
    return m.group(0)


s = re.sub(r"<text(\b[^>]*)>(.*?)</text>", label, s, flags=re.S)
s = re.sub(r'<svg\b([^>]*?)\swidth="[^"]*"\s+height="[^"]*"', r"<svg\1", s, count=1)
s = re.sub(r'viewBox="[^"]*"', f'viewBox="{VIEWBOX}"', s, count=1)
s = re.sub(r"<svg\b", '<svg role="img" aria-label="IES134 综合能源系统结构图" preserveAspectRatio="xMidYMid meet"', s, count=1)
s = re.sub(r"\n\s*\n+", "\n", s).strip() + "\n"
OUT.write_text(s, encoding="utf-8")
n_lab = len(re.findall(r"data-n=", s))
print(f"{OUT}: {len(s) // 1024} KB, {n_lab} node labels, carrier classes for {len(carrier)} styles")
