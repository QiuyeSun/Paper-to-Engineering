"""House style of paperflow.plot: fixed rcParams (grayscale-friendly, one bundled font), figure sizes, and a saver
that strips every volatile metadata field so that the same spec + package + code + matplotlib version give the same
bytes (PDF, PNG, SVG).

Reproducibility rules: matplotlib's own DejaVu Sans (shipped with matplotlib, so every machine with the same matplotlib
has the same glyphs); SVG text as paths with a fixed hash salt (ids do not depend on memory addresses); PDF
CreationDate / Producer / Creator and SVG Date / Creator and PNG Software removed; no pyplot (no global state), the
Agg canvas only; rcParams are reset to matplotlib's defaults first, so a user's matplotlibrc never leaks in.
A label with CJK characters adds, as a fallback, the first installed font whose character map covers every CJK
character of the figure's text (CJK_CANDIDATES first, then any font, in a fixed order); its name, file and sha256 are
recorded in the provenance (the bytes then depend on that font file as well).  No covering font: RenderError, never
boxes.
"""
from __future__ import annotations

import contextlib
import hashlib
import re

import matplotlib

matplotlib.use("Agg", force=False)

from matplotlib import rcParams  # noqa: E402

FONT = "DejaVu Sans"
CJK_CANDIDATES = ("Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Heiti SC", "STHeiti",
                  "SimHei", "Microsoft YaHei", "WenQuanYi Zen Hei", "Arial Unicode MS")
DPI = 300
SIZES = {"single_column": (3.5, 2.6), "double_column": (7.16, 2.6), "square": (3.5, 3.5), "wide": (7.16, 2.3)}
NATURAL_COLS = {"single_column": 1, "double_column": 2, "square": 1, "wide": 2}    # panel columns a size holds
MAX_CATEGORY_LABELS = 25           # a category axis with more categories labels every k-th one
# unit tokens of IES-Results / figspec as drawn in default labels
DISPLAY_UNIT = {"degC": "°C", "deg": "°", "m3/h": "m³/h", "m3/s": "m³/s", "kg/m3": "kg/m³", "m2/s": "m²/s",
                "kWh/m3": "kWh/m³", "W/(m2 K)": "W/(m² K)", "Pa/(kg/s)2": "Pa/(kg/s)²", "kPa2/(m3/h)2": "kPa²/(m³/h)²"}


def display_unit(u):
    return DISPLAY_UNIT.get(u, u)

# grayscale cycles (series k uses entry k mod n of each)
GRAYS = ["0.0", "0.45", "0.7", "0.25", "0.55", "0.82"]
LINESTYLES = ["-", "--", ":", "-.", (0, (5, 1, 1, 1, 1, 1)), (0, (1, 2))]
MARKERS = ["o", "s", "^", "D", "v", "x", "+", "*"]
BAR_FACES = ["0.2", "0.55", "0.85", "1.0", "0.4", "0.7"]
HATCHES = ["", "////", "....", "xxxx", "\\\\\\\\", "++++"]
COLOR_HINT = {"black": "0.0", "dark_gray": "0.3", "gray": "0.5", "light_gray": "0.75", "white": "1.0"}
LINE_HINT = {"solid": "-", "dashed": "--", "dotted": ":", "dashdot": "-.", "none": "none"}
MARKER_HINT = {"none": "", "circle": "o", "square": "s", "triangle": "^", "diamond": "D", "cross": "x", "plus": "+",
               "star": "*"}
CMAPS = {"greys": "Greys", "cividis": "cividis", "viridis": "viridis"}

RC = {
    "font.family": [FONT],
    "font.size": 8.0,
    "axes.titlesize": 8.0,
    "axes.labelsize": 8.0,
    "legend.fontsize": 7.0,
    "xtick.labelsize": 7.0,
    "ytick.labelsize": 7.0,
    "axes.linewidth": 0.6,
    "lines.linewidth": 1.0,
    "lines.markersize": 3.5,
    "xtick.major.width": 0.6,
    "ytick.major.width": 0.6,
    "xtick.minor.width": 0.4,
    "ytick.minor.width": 0.4,
    "xtick.direction": "in",
    "ytick.direction": "in",
    "axes.grid": False,
    "axes.axisbelow": True,
    "grid.linewidth": 0.4,
    "grid.color": "0.85",
    "legend.frameon": False,
    "figure.dpi": 100.0,
    "savefig.dpi": DPI,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "svg.fonttype": "path",
    "svg.hashsalt": "paperflow-plot-v1",
    "pdf.compression": 6,
    "mathtext.fontset": "dejavusans",
    "axes.unicode_minus": True,
    "hatch.linewidth": 0.5,
    "image.cmap": "Greys",
    "axes.formatter.useoffset": False,
    "axes.formatter.use_mathtext": True,
    "figure.constrained_layout.use": False,
    "savefig.bbox": None,
    "savefig.transparent": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
}

SAVE_METADATA = {"pdf": {"Creator": None, "Producer": None, "CreationDate": None},
                 "svg": {"Creator": None, "Date": None},
                 "png": {"Software": None}}

_CJK = re.compile(r"[　-〿㐀-䶿一-鿿＀-￯]")


def needs_cjk(texts) -> bool:
    return any(_CJK.search(t or "") for t in texts)


def cjk_chars(texts) -> list:
    return sorted({c for t in texts for c in (t or "") if _CJK.match(c)})


_FONT_CACHE = {}


def _file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_cjk_font(texts=None, name=None):
    """{'name', 'file', 'sha256'} of the first installed font (CJK_CANDIDATES first, then every other font by name and
    file) whose character map covers every CJK character of ``texts``; with ``name``, only fonts of that family.
    None when no font covers them."""
    from matplotlib import font_manager
    from matplotlib.ft2font import FT2Font
    need = cjk_chars(texts or ["中"])
    key = (tuple(need), name)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    order = {n: k for k, n in enumerate(CJK_CANDIDATES)}
    fonts = sorted(font_manager.fontManager.ttflist, key=lambda f: (order.get(f.name, len(order)), f.name, f.fname))
    found = None
    for f in fonts:
        if name is not None and f.name != name:
            continue
        try:
            cmap = FT2Font(f.fname).get_charmap()
        except (OSError, RuntimeError, ValueError):
            continue
        if all(ord(c) in cmap for c in need):
            found = {"name": f.name, "file": f.fname, "sha256": _file_sha256(f.fname)}
            break
    _FONT_CACHE[key] = found
    return found


@contextlib.contextmanager
def house_style(cjk_font=None):
    """Matplotlib defaults + RC (+ a CJK fallback font) inside the block; the caller's rcParams afterwards."""
    with matplotlib.rc_context():
        matplotlib.rcdefaults()
        rcParams.update(RC)
        if cjk_font:
            rcParams["font.family"] = [FONT, cjk_font]
        yield


def figure_size(layout: dict) -> tuple:
    """(width, height) in inches: the size's panel width times the columns beyond those the size holds (single_column
    and square hold one, double_column and wide two), the size's row height times the rows."""
    cols, rows = layout.get("cols", 1), layout.get("rows", 1)
    size = layout.get("size", "single_column" if cols == 1 else "double_column")
    w, h = SIZES[size]
    return (w * max(1.0, cols / NATURAL_COLS[size]), h * rows)


def save(fig, path, fmt: str):
    kw = {"format": fmt, "metadata": SAVE_METADATA[fmt]}
    if fmt == "png":
        kw["dpi"] = DPI
    fig.savefig(path, **kw)
