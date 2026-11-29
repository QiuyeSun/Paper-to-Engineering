"""Read the plotted values of the paper's Fig. E1/E2 back from the PDF vector paths.

Input: page-<n>_drawings.json written by scripts/dump_pdf_vectors.py (PyMuPDF get_drawings()).
The published figures are vector graphics: every scatter marker is a filled Bezier circle and
every bar is a stroked rectangle.  Each MATLAB axes is drawn as a white filled rectangle whose
extent equals [xlim] x [ylim], so the pixel->data map follows from the axes rectangle and the axis
limits (explicit in MAIN.m, or read from the printed tick labels for the five automatic axes).

Evidence class of the output: [P] (paper content), read with an exact geometric transform;
the transform is checked by (i) marker x positions landing on integers, (ii) bar centres landing
on the MAIN.m grid (1:3:333 etc.), and (iii) baselines landing on value 0.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

C = lambda *v: tuple(round(x, 3) for x in v)  # noqa: E731


@dataclass
class Panel:
    name: str
    page: int
    rect: tuple  # axes rectangle in PDF points (x0, y0_top, x1, y1_bottom)
    xlim: tuple
    ylim: tuple
    series: dict  # series name -> (kind, colour, axis_ylim or None, x grid start, x grid step)
    ylim_source: str = "MAIN.m"
    notes: str = ""
    extra: dict = field(default_factory=dict)


PANELS = [
    Panel("E1a_top", 32, (90.705, 477.9046, 286.2224, 526.7996), (0, 112), (0.95, 1.02),
          {"V_pu": ("marker", C(0, .447, .741), None, 1, 1)}),
    Panel("E1a_bot", 32, (90.705, 528.3236, 286.2224, 577.2186), (0, 112), (-2, 6),
          {"Va_deg": ("marker", C(0, 0, 1), None, 1, 1)}),
    Panel("E1b", 32, (325.6048, 479.9366, 521.6987, 576.7106), (0, 101), (270, 325),
          {"P_kPa": ("marker", C(0, 1, 0), None, 1, 1)}),
    Panel("E1c_top", 32, (90.705, 604.5037, 286.2224, 653.3987), (0, 105), (117, 121),
          {"Ts_H": ("marker", C(1, 0, 0), None, 1, 1)}),
    Panel("E1c_bot", 32, (90.705, 656.8277, 286.2224, 705.7227), (0, 105), (68.6, 70.6),
          {"Tr_H": ("marker", C(1, 0, 1), None, 1, 1)}),
    Panel("E1d_top", 32, (326.267, 607.0436, 521.7843, 655.9387), (0, 10), (6.86, 7.02),
          {"Ts_C": ("marker", C(.302, .745, .933), None, 1, 1)}),
    Panel("E1d_bot", 32, (326.267, 659.2402, 521.7843, 708.1352), (0, 10), (11.97, 12.01),
          {"Tr_C": ("marker", C(.059, 1, 1), None, 1, 1)}),
    Panel("E2a_top", 33, (90.7888, 99.1741, 286.9725, 148.423), (0, 334), (-20, 20),
          {"P_from": ("bar", C(0, .447, .741), None, 1, 3),
           "P_to": ("bar", C(.071, .62, 1), None, 1, 3),
           "P_loss": ("bar", C(.929, .694, .125), (-0.3, 0.3), 2, 3)},
          ylim_source="left: auto, read from tick labels (-20..20); right: MAIN.m L752"),
    Panel("E2a_bot", 33, (90.7888, 152.9002, 286.9725, 202.149), (0, 334), (-10, 10),
          {"Q_from": ("bar", C(0, .447, .741), None, 1, 3),
           "Q_to": ("bar", C(.302, .745, .933), None, 1, 3),
           "Q_loss": ("bar", C(.929, .694, .125), (-0.5, 0.5), 2, 3)},
          ylim_source="left: auto, read from tick labels (-10..10); right: MAIN.m L778"),
    Panel("E2b", 33, (326.5344, 102.8838, 522.3966, 200.3581), (0, 104), (-1000, 4000),
          {"f_gas": ("bar", C(0, 0, 0), None, 1, 1)},
          ylim_source="auto, read from tick labels (-1000..4000)",
          notes="bars are green fills with black outlines; outlines are used"),
    Panel("E2c", 33, (92.7011, 229.1407, 287.6469, 326.615), (0, 313), (-20, 520),
          {"m_heat": ("bar", C(1, 0, 0), None, 1, 3),
           "loss_heat_reported": ("bar", C(.8, .8, .8), (-0.0051, 0.1326), 2, 3)}),
    Panel("E2d", 33, (326.6917, 229.1407, 522.3902, 329.4292), (0, 24), (0, 1200),
          {"m_cold": ("bar", C(0, 0, 0), None, 1, 3),
           "loss_cold_reported": ("bar", C(0, 0, 0), (0, 0.02), 2, 3)},
          ylim_source="left auto (0..1200), right auto (0..0.02), read from tick labels",
          notes="cyan/pink fills with black outlines; outlines split by x grid"),
]


def load_drawings(vec_dir: str | Path, page: int):
    p = Path(vec_dir) / f"page-{page}_drawings.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    import gzip
    with gzip.open(str(p) + ".gz", "rt", encoding="utf-8") as f:
        return json.load(f)


def _col(d):
    c = d["fill"] if d["type"] == "f" else d["color"]
    return None if c is None else C(*c)


def _inside(r, P, tol=1.2):
    return r[0] >= P[0] - tol and r[2] <= P[2] + tol and r[1] >= P[1] - tol and r[3] <= P[3] + tol


def check_axes_rect(drawings, P: Panel, tol=0.02) -> bool:
    for d in drawings:
        if d["type"] == "f" and _col(d) == C(1, 1, 1) and len(d["items"]) == 1 and d["items"][0][0] == "re":
            if all(abs(a - b) < tol for a, b in zip(d["items"][0][1], P.rect)):
                return True
    return False


def digitize_panel(drawings, P: Panel) -> dict:
    x0, yt, x1, yb = P.rect
    sx = (P.xlim[1] - P.xlim[0]) / (x1 - x0)
    out = {}
    legend_cut = None
    for sname, (kind, col, ylim_r, g0, gstep) in P.series.items():
        ylim = ylim_r or P.ylim
        sy = (ylim[1] - ylim[0]) / (yb - yt)
        ybase = yb - (0 - ylim[0]) / sy  # PDF y of value 0
        xs, vs, resid, base_off = [], [], [], []
        for d in drawings:
            if _col(d) != col or not _inside(d["rect"], P.rect):
                continue
            if kind == "marker":
                if d["type"] != "f" or not any(it[0] == "c" for it in d["items"]):
                    continue
                r = d["rect"]
                cx, cy = 0.5 * (r[0] + r[2]), 0.5 * (r[1] + r[3])
                xd = P.xlim[0] + (cx - x0) * sx
                yd = ylim[0] + (yb - cy) * sy
                xs.append(xd)
                vs.append(yd)
            else:
                if d["type"] != "s" or len(d["items"]) != 1 or d["items"][0][0] != "re":
                    continue
                rx0, ry0, rx1, ry1 = d["items"][0][1]
                if (rx1 - rx0) > 3 * (gstep * 0.332 if gstep == 3 else 0.7) / sx:
                    continue  # legend box / frame
                cx = 0.5 * (rx0 + rx1)
                xd = P.xlim[0] + (cx - x0) * sx
                # only bars on this series' grid: x = g0, g0+gstep, ...
                k = (xd - g0) / gstep
                if abs(k - round(k)) > 0.2:
                    continue
                # legend patches sit in the upper-right corner and are wider than bars
                if (rx1 - rx0) * sx > 1.5 * (0.332 * 3 if gstep == 3 else 0.7):
                    continue
                if abs(ry1 - ybase) <= abs(ry0 - ybase):  # bar hangs on the baseline from above
                    v = (ybase - ry0) * sy
                    base_off.append(ry1 - ybase)
                else:
                    v = -(ry1 - ybase) * sy
                    base_off.append(ry0 - ybase)
                xs.append(xd)
                vs.append(v)
        xs, vs = np.array(xs), np.array(vs)
        order = np.argsort(xs)
        xs, vs = xs[order], vs[order]
        idx = np.rint((xs - g0) / gstep).astype(int) + 1
        resid = (xs - g0) / gstep - (idx - 1)
        out[sname] = dict(index=idx, value=vs, x_resid=resid,
                          base_offset_pt=np.array(base_off)[order] if base_off else np.array([]),
                          ylim=ylim, scale_per_pt=sy)
    return out


def digitize_all(vec_dir: str | Path) -> dict:
    res = {}
    cache = {}
    for P in PANELS:
        if P.page not in cache:
            cache[P.page] = load_drawings(vec_dir, P.page)
        dr = cache[P.page]
        if not check_axes_rect(dr, P):
            raise RuntimeError(f"axes rectangle of {P.name} not found in page {P.page}")
        res[P.name] = digitize_panel(dr, P)
    return res
