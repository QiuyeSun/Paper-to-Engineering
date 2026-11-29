"""Redraw MAIN.m figures 1-12 (Demo/多能流计算/MAIN.m L648-964) and the paper's Fig. E1/E2.

Semantics copied from MAIN.m (line numbers refer to MAIN.m, sha256 feee9a28...):
  fig 1  L652-678  bus voltage (top) and angle (bottom) scatter           -> paper Fig. E1(a)
  fig 2  L680-731  bus P stacked bars (index removal list L694) and Q bars (not in the paper appendix)
  fig 3  L734-784  branch from/to injection stacked bars + loss (yyaxis)  -> paper Fig. E2(a)
  fig 4  L790-798  gas node pressure scatter                              -> paper Fig. E1(b)
  fig 5  L801-819  gas source/load stacked bars                           (not in the appendix)
  fig 6  L822-829  gas pipe flow bars                                     -> paper Fig. E2(b)
  fig 7  L834-857  heat Ts (top) / Tr (bottom) scatter                    -> paper Fig. E1(c)
  fig 8  L860-877  heat source/load stacked bars                          (not in the appendix)
  fig 9  L879-896  heat pipe flow + "heat loss" (yyaxis)                  -> paper Fig. E2(c)
  fig 10 L902-927  cold Ts (top) / Tr (bottom) scatter                    -> paper Fig. E1(d)
  fig 11 L930-944  cold source/load stacked bars                          (not in the appendix)
  fig 12 L947-964  cold pipe flow + "loss" (yyaxis)                       -> paper Fig. E2(d)

Rendering choices that MAIN.m does not pin down (marked [S] in the report):
  * MATLAB 'stacked' bars: negative and positive segments are stacked separately from the
    baseline (HG2 behaviour). The paper's PDF vectors confirm this for Fig. E2(a).
  * Automatic y-limits (fig 3 left, fig 6, fig 8, fig 11, fig 12): emulated with "nice" 1-2-5
    steps whose tick count fits the axes height (about one tick per 30 px of a 560x420 figure).
  * Colours: style="main" uses MATLAB's default ColorOrder cycling and the colour specs in
    MAIN.m; style="paper" uses the colours measured from the published PDF (the authors
    recoloured several panels by hand).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402

# ----------------------------------------------------------------------------- style
MATLAB_ORDER = [
    (0.0, 0.4470, 0.7410), (0.8500, 0.3250, 0.0980), (0.9290, 0.6940, 0.1250),
    (0.4940, 0.1840, 0.5560), (0.4660, 0.6740, 0.1880), (0.3010, 0.7450, 0.9330),
    (0.6350, 0.0780, 0.1840),
]
SPEC = {"b": (0, 0, 1), "g": (0, 1, 0), "r": (1, 0, 0), "m": (1, 0, 1), "c": (0, 1, 1), "k": (0, 0, 0)}
AXES_COLOR = (0.15, 0.15, 0.15)

# colours measured from the vector paths of 2026_IES134_system.pdf p.32-33 (see paper_digitize.py)
PAPER = {
    "E1a": [MATLAB_ORDER[0], SPEC["b"]],
    "E1b": [SPEC["g"]],
    "E1c": [SPEC["r"], SPEC["m"]],
    "E1d": [(0.302, 0.745, 0.933), (0.059, 1.0, 1.0)],
    "E2a_top": [MATLAB_ORDER[0], (0.071, 0.62, 1.0), (0.929, 0.694, 0.125)],
    "E2a_bot": [MATLAB_ORDER[0], (0.302, 0.745, 0.933), (0.929, 0.694, 0.125)],
    "E2b": [SPEC["g"]],
    "E2c": [SPEC["r"], (0.8, 0.8, 0.8)],
    "E2d": [(0.059, 1.0, 1.0), (1.0, 0.075, 0.651)],
}

CJK_CANDIDATES = [
    "Noto Serif CJK SC", "Source Han Serif SC", "Songti SC", "SimSun", "STSong",
    "Noto Sans CJK SC", "Source Han Sans SC", "Heiti TC", "STHeiti", "WenQuanYi Zen Hei",
]
LATIN_CANDIDATES = ["Times New Roman", "Liberation Serif", "Nimbus Roman", "DejaVu Serif"]

# figure size of a default MATLAB figure (560 x 420 px at 96 px/in)
FIG_W, FIG_H = 560 / 96, 420 / 96
TOP_POS = (0.1, 0.5, 0.8, 0.4)
BOT_POS = (0.1, 0.1, 0.8, 0.4)
DEFAULT_POS = (0.13, 0.11, 0.775, 0.815)


@dataclass
class FontSetup:
    cjk: str | None
    latin: str

    @property
    def use_cjk(self) -> bool:
        return self.cjk is not None

    def family(self):
        return [self.latin] + ([self.cjk] if self.cjk else [])


def setup_fonts(force_english: bool = False) -> FontSetup:
    names = {f.name for f in font_manager.fontManager.ttflist}
    latin = next((n for n in LATIN_CANDIDATES if n in names), "DejaVu Serif")
    cjk = None if force_english else next((n for n in CJK_CANDIDATES if n in names), None)
    fs = FontSetup(cjk=cjk, latin=latin)
    matplotlib.rcParams.update({
        "font.family": fs.family(),
        "font.size": 10,
        "axes.unicode_minus": False,
        "mathtext.fontset": "custom",
        "mathtext.rm": latin,
        "axes.edgecolor": AXES_COLOR,
        "xtick.color": AXES_COLOR,
        "ytick.color": AXES_COLOR,
        "axes.labelcolor": AXES_COLOR,
        "xtick.direction": "in",
        "ytick.direction": "in",
        "xtick.major.size": 3,
        "ytick.major.size": 3,
        "axes.linewidth": 0.5,
        "xtick.major.width": 0.5,
        "ytick.major.width": 0.5,
        "legend.fontsize": 8,
        "savefig.dpi": 200,
    })
    return fs


# label text: (Chinese as in MAIN.m, English fallback)
L = {
    "e_v": ("节点电压 (p.u.)", "Bus voltage (p.u.)"),
    "e_va": ("节点相角(°)", "Voltage angle (°)"),
    "e_bus": ("配电网节点", "Distribution network bus"),
    "e_p": ("节点有功功率(MW)", "Bus active power (MW)"),
    "e_q": ("节点无功功率(Mvar)", "Bus reactive power (Mvar)"),
    "e_line": ("配电网线路", "Distribution line"),
    "e_pf": ("线路有功传输(MW)", "Line active transfer (MW)"),
    "e_pl": ("线路有功损失(MW)", "Line active loss (MW)"),
    "e_qf": ("线路无功传输(Mvar)", "Line reactive transfer (Mvar)"),
    "e_ql": ("线路无功损失(Mvar)", "Line reactive loss (Mvar)"),
    "g_node": ("燃气网节点", "Gas network node"),
    "g_p": ("节点压力(kPa)", "Node pressure (kPa)"),
    "g_title": ("燃气网节点压力能流计算结果", "Gas network node pressure"),
    "g_sl": ("节点产气/负荷(m³/h)", "Node supply/load (m³/h)"),
    "g_pipe": ("燃气网管道", "Gas network pipe"),
    "g_f": ("燃气管道流量(m³/h)", "Gas pipe flow (m³/h)"),
    "h_node": ("供热网节点", "Heating network node"),
    "h_ts": ("节点供水温度(℃)", "Supply temperature (°C)"),
    "h_tr": ("节点回水温度(℃)", "Return temperature (°C)"),
    "h_sl": ("节点产热/负荷(MW)", "Node heat supply/load (MW)"),
    "h_pipe": ("供热网管道", "Heating network pipe"),
    "h_f": ("供热管道流量(t/h)", "Heating pipe flow (t/h)"),
    "h_loss": ("供热管道热损(MW)", "Heating pipe heat loss (MW)"),
    "flow": ("管道流量", "Pipe flow"),
    "loss": ("管道热损", "Pipe heat loss"),
    "c_node": ("供冷网节点", "Cooling network node"),
    "c_sl": ("节点产冷/负荷(MW)", "Node cooling supply/load (MW)"),
    "c_pipe": ("供冷网管道", "Cooling network pipe"),
    "c_f": ("供冷管道流量(t/h)", "Cooling pipe flow (t/h)"),
    "c_loss": ("供冷管道热损(MW)", "Cooling pipe 'heat loss' (MW)"),
}


def T(key: str, fs: FontSetup) -> str:
    zh, en = L[key]
    return zh if fs.use_cjk else en


# ----------------------------------------------------------------------------- helpers
def _steps(lo, hi):
    span = max(hi - lo, 1e-12)
    e0 = math.floor(math.log10(span)) - 3
    for k in range(e0, e0 + 8):
        for m in (1, 2, 5):
            yield m * 10.0 ** k


def _n_ticks(lo, hi, step):
    return int(math.floor(hi / step + 1e-9) - math.ceil(lo / step - 1e-9)) + 1


def matlab_nice_limits(lo: float, hi: float, axes_px: float, include_zero: bool = False):
    """Emulate MATLAB automatic y-limits [S]: the smallest 1-2-5 step whose outward-rounded
    limits give at most 11 ticks (full-height axes) or 5 ticks (half-height axes).  Calibrated on
    the five auto-limit axes of the paper (Fig. E2 a-top/a-bottom/b/d-left/d-right), all matched."""
    if include_zero:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if hi <= lo:
        hi = lo + 1.0
    nmax = 11 if axes_px > 250 else 5
    for step in _steps(lo, hi):
        a, b = math.floor(lo / step + 1e-9) * step, math.ceil(hi / step - 1e-9) * step
        if round((b - a) / step) + 1 <= nmax:
            return a, b, step
    return lo, hi, (hi - lo) / 4


def matlab_tick_step(lo: float, hi: float, axes_px: float) -> float:
    """Tick spacing inside fixed limits [S]: smallest 1-2-5 step with at most 12 (full-height) or
    7 (half-height) ticks.  Matches 15 of the 16 y-axes of the paper's Fig. E1/E2 (the exception
    is the [-0.5, 0.5] Mvar-loss axis, where MATLAB used 0.5 and this rule gives 0.2)."""
    nmax = 12 if axes_px > 250 else 7
    for step in _steps(lo, hi):
        if _n_ticks(lo, hi, step) <= nmax:
            return step
    return (hi - lo) / 4


def matlab_fmt(v: float, step: float) -> str:
    dec = max(0, -int(math.floor(math.log10(step) + 1e-9)))
    txt = f"{v:.{dec}f}"
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return "0" if txt in ("-0", "") else txt


def finalize_ticks(fig, mat_px_per_in: float = 96.0):
    """Set MATLAB-like y ticks and labels on every axes of the figure."""
    from matplotlib.ticker import FixedLocator, FuncFormatter
    for ax in fig.axes:
        lo, hi = ax.get_ylim()
        px = ax.get_position().height * fig.get_figheight() * mat_px_per_in
        step = matlab_tick_step(lo, hi, px)
        k0, k1 = math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9)
        ticks = [k * step for k in range(k0, k1 + 1)]
        ax.yaxis.set_major_locator(FixedLocator(ticks))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _p, s=step: matlab_fmt(v, s)))
        ax.set_ylim(lo, hi)


def stacked_extents(Y: np.ndarray):
    pos = np.clip(Y, 0, None).sum(axis=1)
    neg = np.clip(Y, None, 0).sum(axis=1)
    return float(neg.min()), float(pos.max())


def stacked_bar(ax, x, Y, width, colors, labels=None, edgecolor="k", lw=0.3):
    """MATLAB bar(...,'stacked'): positive and negative parts stack separately from 0."""
    Y = np.atleast_2d(np.asarray(Y, dtype=float))
    if Y.shape[0] != len(x):
        Y = Y.T
    pos = np.zeros(len(x))
    neg = np.zeros(len(x))
    handles = []
    for k in range(Y.shape[1]):
        v = Y[:, k]
        bottom = np.where(v >= 0, pos, neg)
        ec = colors[k] if edgecolor == "face" else edgecolor
        h = ax.bar(x, v, width, bottom=bottom, color=colors[k], edgecolor=ec, linewidth=lw,
                   label=None if labels is None else labels[k], zorder=2)
        handles.append(h)
        pos += np.clip(v, 0, None)
        neg += np.clip(v, None, 0)
    return handles


def cycle(n: int):
    return [MATLAB_ORDER[k % len(MATLAB_ORDER)] for k in range(n)]


def sub_axes(fig, frame, pos):
    fx, fy, fw, fh = frame
    x, y, w, h = pos
    return fig.add_axes([fx + x * fw, fy + y * fh, w * fw, h * fh])


def box_off(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def set_xticks(ax, ticks, labels=None, rotate=None):
    ax.set_xticks(ticks)
    if labels is None:
        ax.set_xticklabels([])
        return
    labels = list(labels)[: len(ticks)]
    if rotate is None:
        rotate = len(ticks) > 12
    if rotate:
        ax.set_xticklabels(labels, rotation=45, ha="right", rotation_mode="anchor")
    else:
        ax.set_xticklabels(labels)


PAPER_MARKER_TO_AXES = 1.697 / 195.517  # marker diameter / axes width measured in the PDF (Fig. E1)


def scatter(ax, x, y, color):
    """MATLAB scatter(...,100,'filled'), edge = face colour.

    SizeData 100 pt^2 is an absolute size; the paper's markers are 0.87 % of the axes width,
    i.e. the published figure was exported from an enlarged (about 1900 px wide) window.  The
    marker is scaled to that ratio so the redraw has the paper's proportions."""
    fig = ax.figure
    w_pt = ax.get_position().width * fig.get_figwidth() * 72
    d = max(PAPER_MARKER_TO_AXES * w_pt * 1.25, 2.5)  # slightly larger for screen legibility
    ax.scatter(x, y, s=d * d, c=[color], linewidths=0, zorder=3)


# ----------------------------------------------------------------------------- data (pure)
def fig_data(ws) -> dict:
    """All plotted arrays, built exactly as MAIN.m L648-964 builds them (1-based -> 0-based)."""
    lab = ws.labels
    rb = ws.mat("Results_E_bus")
    rbr = ws.mat("Results_E_branch")
    rgn = ws.mat("Results_G_node")
    rgp = ws.mat("Results_G_pipe")
    rhn = ws.mat("Results_H_node")
    rhp = ws.mat("Results_H_pipe")
    rcn = ws.mat("Results_C_node")
    rcp = ws.mat("Results_C_pipe")
    WT, PV, ES = ws.mat("WT"), ws.mat("PV"), ws.mat("ES")
    EB, EC, GB, TS = ws.mat("EB"), ws.mat("EC"), ws.mat("GB"), ws.mat("TS")
    nE = ws.n("Ebus_num")
    i0 = lambda v: np.asarray(v, dtype=int) - 1  # noqa: E731

    d = {}
    # fig 1
    d["f1"] = dict(x=np.arange(1, nE + 1), V=rb[:, 1].copy(), Va=rb[:, 2].copy(),
                   xticks=np.arange(1, 112, 5), xlabels=lab["ebus"][0::5])
    # fig 2 (L681-695): Gen_load_MW_E grows from 8 to 10 columns when columns 9 and 10 are assigned
    G = np.zeros((111, 10))
    G[:, 0] = np.arange(1, 112)
    G[0, 1] = ws.scalar("DS_P_E")
    G[i0(WT[:, 0]), 2] = WT[:, 1]
    G[i0(PV[:, 0]), 3] = PV[:, 1]
    G[i0(ES[:, 0]), 4] = ES[:, 1]
    G[110, 5] = ws.scalar("CCHP_E")
    G[109, 6] = -rb[109, 5]
    G[i0(EB[:, 1]), 7] = -EB[:, 3]
    G[i0(EC[:, 1]), 8] = -EC[:, 3]
    G[51:109, 9] = -rb[51:109, 5]
    G[i0(EB[:, 1]), 9] = G[i0(EB[:, 1]), 9] + EB[:, 3]
    G[i0(EC[:, 1]), 9] = G[i0(EC[:, 1]), 9] + EC[:, 3]
    index = np.r_[2:7, 8:19, 20:32, 33:38, 39:43, 44:52]  # MATLAB 1-based list of L694
    keep = np.setdiff1d(np.arange(1, 112), index)
    Gk = G[keep - 1]
    Q = np.zeros((66, 4))
    Q[0, 0] = ws.scalar("DS_Q_E")
    Q[2, 1] = rb[18, 4]
    Q[6:64, 3] = -rb[51:109, 6]
    Q[65, 2] = rb[110, 4]
    d["f2"] = dict(kept_bus=keep, MW=Gk[:, 1:10], Mvar=Q,
                   MW_legend=["DS", "WT", "PV", "ES", "CCHP-E", "P2G-E", "EB-E", "EC-E", "Load-E"],
                   Mvar_legend=["DS", "WT1", "CCHP-E", "Load-E"],
                   xticks=np.arange(1, 67, 3), xlabels=lab["egenload"][0::3])
    # fig 3
    d["f3"] = dict(x_inj=np.arange(1, 334, 3), x_loss=np.arange(2, 334, 3),
                   P_from=rbr[:, 3], P_to=rbr[:, 5], P_loss=rbr[:, 7],
                   Q_from=rbr[:, 4], Q_to=rbr[:, 6], Q_loss=rbr[:, 8],
                   xticks=np.arange(1.5, 333, 12), xlabels=lab["ebranch"][0::4])
    # fig 4
    nG = ws.n("Gnode_num")
    d["f4"] = dict(x=np.arange(1, nG + 1), P=rgn[:, 1], xticks=np.arange(1, 101, 3),
                   xlabels=lab["gnode"][0::3])
    # fig 5
    Gs = np.zeros((54, 5))
    Gs[[0, 1], 0] = rgn[[0, 44], 2]
    Gs[52, 1] = rgn[98, 2]
    Gs[53, 2] = -rgn[99, 3]
    Gs[i0([32, 41, 9]), 3] = -GB[:, 3]
    Gs[2:52, 4] = -rgn[48:98, 3]
    d["f5"] = dict(Y=Gs, legend=["GS", "P2G-G", "CCHP-G", "GB-G", "Load-G"],
                   xticks=np.arange(1, 55, 3), xlabels=lab["gsload"][0::3])
    # fig 6
    d["f6"] = dict(f=rgp[:, 3], xticks=np.arange(1, 104, 4), xlabels=lab["gpipe"][0::4])
    # fig 7
    nH = ws.n("Hnode_num")
    d["f7"] = dict(x=np.arange(1, nH + 1), Ts=rhn[:, 1], Tr=rhn[:, 2],
                   xticks=np.arange(1, 105, 4), xlabels=lab["hnode"][0::4])
    # fig 8
    Hs = np.zeros((55, 6))
    Hs[[0, 1], 0] = rhn[[0, 50], 3]
    Hs[54, 1] = rhn[103, 3]
    Hs[i0([28, 46]), 2] = EB[:, 2]
    Hs[i0([33, 42, 9]), 3] = GB[:, 2]
    Hs[i0([28, 46]), 4] = TS[:, 1]
    Hs[2:54, 5] = -rhn[51:103, 4]
    d["f8"] = dict(Y=Hs, legend=["HS", "CCHP-H", "EB-H", "GB-H", "TS", "Load-H"],
                   xticks=np.arange(1, 56, 3), xlabels=lab["hsload"][0::3])
    # fig 9
    d["f9"] = dict(x_f=np.arange(1, 313, 3), x_l=np.arange(2, 313, 3), m=rhp[:, 3], loss=rhp[:, 4],
                   xticks=np.arange(1.5, 312, 12), xlabels=lab["hpipe"][0::4])
    # fig 10
    nC = ws.n("Cnode_num")
    d["f10"] = dict(x=np.arange(1, nC + 1), Ts=rcn[:, 1], Tr=rcn[:, 2], xticks=np.arange(1, 10),
                    xlabels=lab["cnode"])
    # fig 11
    Cs = np.zeros((5, 3))
    Cs[0, 0] = rcn[0, 3]
    Cs[[1, 2], 1] = EC[:, 2]
    Cs[1:5, 2] = -rcn[5:9, 4]
    d["f11"] = dict(Y=Cs, legend=["CCHP-C", "EC-C", "Load-C"], xticks=np.arange(1, 6),
                    xlabels=lab["cload"])
    # fig 12
    d["f12"] = dict(x_f=np.arange(1, 25, 3), x_l=np.arange(2, 25, 3), m=rcp[:, 3], loss=rcp[:, 4],
                    xticks=np.arange(1.5, 24, 3), xlabels=lab["cpipe"])
    return d


# ----------------------------------------------------------------------------- drawers
# Every drawer takes (fig, frame, data, fs, colors, px) where frame = [x, y, w, h] in figure
# fractions and px = frame height in pixels of a 96-dpi MATLAB figure (420 for a standalone figure).

def draw_f1(fig, frame, D, fs, colors=None, px=420):
    c = colors or [MATLAB_ORDER[0], SPEC["b"]]
    a1 = sub_axes(fig, frame, TOP_POS)
    scatter(a1, D["x"], D["V"], c[0])
    a1.set_xlim(0, len(D["x"]) + 1)
    a1.set_ylim(0.95, 1.02)
    set_xticks(a1, D["xticks"])
    a1.set_ylabel(T("e_v", fs))
    box_off(a1)
    a2 = sub_axes(fig, frame, BOT_POS)
    scatter(a2, D["x"], D["Va"], c[1])
    a2.set_xlim(0, len(D["x"]) + 1)
    a2.set_ylim(-2, 6)
    a2.set_xlabel(T("e_bus", fs))
    set_xticks(a2, D["xticks"], D["xlabels"])
    a2.set_ylabel(T("e_va", fs))
    box_off(a2)
    return [a1, a2]


def draw_f2(fig, frame, D, fs, colors=None, px=420):
    a1 = sub_axes(fig, frame, TOP_POS)
    x = np.arange(1, 67)
    stacked_bar(a1, x, D["MW"], 0.7, colors or cycle(9), D["MW_legend"])
    a1.set_xlim(0, 67)
    a1.set_ylim(-5, 3)
    set_xticks(a1, D["xticks"])
    a1.legend(loc="upper right", ncol=1, fontsize=6, frameon=True, edgecolor=AXES_COLOR)
    a1.set_ylabel(T("e_p", fs))
    box_off(a1)
    a2 = sub_axes(fig, frame, BOT_POS)
    stacked_bar(a2, x, D["Mvar"], 0.7, cycle(4), D["Mvar_legend"])
    a2.set_xlabel(T("e_bus", fs))
    a2.set_xlim(0, 67)
    a2.set_ylim(-6, 6)
    set_xticks(a2, D["xticks"], D["xlabels"])
    a2.legend(loc="upper right", fontsize=6, edgecolor=AXES_COLOR)
    a2.set_ylabel(T("e_q", fs))
    box_off(a2)
    return [a1, a2]


def _yy_panel(fig, frame, pos, x1, Y1, x2, y2, w, cols, ylabel_l, ylabel_r, ylim_r, legend, px,
              edge="k", xticks=None, xlabels=None, xlabel=None, ylim_l=None, xlim=None):
    axl = sub_axes(fig, frame, pos)
    hs = stacked_bar(axl, x1, Y1, w, cols[: Y1.shape[1]], edgecolor=edge)
    if ylim_l is None:
        lo, hi = stacked_extents(Y1)
        a, b, _ = matlab_nice_limits(lo, hi, pos[3] * px, include_zero=True)
        ylim_l = (a, b)
    axl.set_ylim(*ylim_l)
    axl.set_ylabel(ylabel_l)
    axr = axl.twinx()
    hr = axr.bar(x2, y2, w, color=cols[Y1.shape[1]],
                 edgecolor=cols[Y1.shape[1]] if edge == "face" else edge, linewidth=0.3, zorder=2)
    if ylim_r is None:
        a, b, _ = matlab_nice_limits(float(np.min(y2)), float(np.max(y2)), pos[3] * px, include_zero=True)
        ylim_r = (a, b)
    axr.set_ylim(*ylim_r)
    axr.set_ylabel(ylabel_r)
    for ax in (axl, axr):
        ax.set_xlim(*xlim)
        ax.axhline(0, color="k", lw=0.4, zorder=1)
    set_xticks(axl, xticks, xlabels)
    if xlabel:
        axl.set_xlabel(xlabel)
    axl.legend([*(h for h in hs), hr], legend, loc="upper right", edgecolor=AXES_COLOR,
               handlelength=1.4, borderpad=0.3, labelspacing=0.2)
    return axl, axr


def draw_f3(fig, frame, D, fs, colors=None, px=420, edge="k"):
    ct = colors[0] if colors else [MATLAB_ORDER[0], MATLAB_ORDER[1], MATLAB_ORDER[2]]
    cb = colors[1] if colors else ct
    w = 0.332 * 3
    a1 = _yy_panel(fig, frame, TOP_POS, D["x_inj"], np.c_[D["P_from"], D["P_to"]], D["x_loss"],
                   D["P_loss"], w, ct, T("e_pf", fs), T("e_pl", fs), (-0.3, 0.3),
                   ["From Bus Injection MW", "To Bus Injection MW", "Loss MW"], px, edge=edge,
                   xticks=D["xticks"], xlabels=None, xlim=(0, 334))
    a2 = _yy_panel(fig, frame, BOT_POS, D["x_inj"], np.c_[D["Q_from"], D["Q_to"]], D["x_loss"],
                   D["Q_loss"], w, cb, T("e_qf", fs), T("e_ql", fs), (-0.5, 0.5),
                   ["From Bus Injection Mvar", "To Bus Injection Mvar", "Loss Mvar"], px, edge=edge,
                   xticks=D["xticks"], xlabels=D["xlabels"], xlabel=T("e_line", fs), xlim=(0, 334))
    return [*a1, *a2]


def draw_f4(fig, frame, D, fs, colors=None, px=420, title=True):
    c = colors or [SPEC["g"]]
    ax = sub_axes(fig, frame, DEFAULT_POS)
    scatter(ax, D["x"], D["P"], c[0])
    ax.set_xlim(0, len(D["x"]) + 1)
    ax.set_ylim(270, 325)
    set_xticks(ax, D["xticks"], D["xlabels"])
    ax.set_xlabel(T("g_node", fs))
    ax.set_ylabel(T("g_p", fs))
    box_off(ax)
    if title:  # title('...','position',[50.5 218]): placed in data units below the x axis (L798)
        ax.text(50.5, 218, T("g_title", fs), ha="center", va="bottom", fontsize=11, clip_on=False)
    return [ax]


def _stacked_fig(fig, frame, D, fs, width, xlim, ylabel, xlabel, px, ylim=None, legend_fs=7):
    ax = sub_axes(fig, frame, DEFAULT_POS)
    Y = D["Y"]
    x = np.arange(1, Y.shape[0] + 1)
    stacked_bar(ax, x, Y, width, cycle(Y.shape[1]), D["legend"])
    ax.set_xlim(*xlim)
    if ylim is None:
        lo, hi = stacked_extents(Y)
        a, b, _ = matlab_nice_limits(lo, hi, DEFAULT_POS[3] * px, include_zero=True)
        ylim = (a, b)
    ax.set_ylim(*ylim)
    set_xticks(ax, D["xticks"], D["xlabels"])
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.legend(loc="upper right", fontsize=legend_fs, edgecolor=AXES_COLOR)
    box_off(ax)
    return [ax]


def draw_f5(fig, frame, D, fs, colors=None, px=420):
    return _stacked_fig(fig, frame, D, fs, 0.7, (0, 55), T("g_sl", fs), T("g_node", fs), px, ylim=(-200, 200))


def draw_f6(fig, frame, D, fs, colors=None, px=420):
    c = colors or [SPEC["g"]]
    ax = sub_axes(fig, frame, DEFAULT_POS)
    x = np.arange(1, len(D["f"]) + 1)
    ax.bar(x, D["f"], 0.7, color=c[0], edgecolor="k", linewidth=0.3, zorder=2)
    ax.set_xlim(0, 104)
    a, b, _ = matlab_nice_limits(float(D["f"].min()), float(D["f"].max()), DEFAULT_POS[3] * px, True)
    ax.set_ylim(a, b)
    set_xticks(ax, D["xticks"], D["xlabels"])
    ax.set_xlabel(T("g_pipe", fs))
    ax.set_ylabel(T("g_f", fs))
    return [ax]


def draw_f7(fig, frame, D, fs, colors=None, px=420):
    c = colors or [SPEC["r"], SPEC["m"]]
    a1 = sub_axes(fig, frame, TOP_POS)
    scatter(a1, D["x"], D["Ts"], c[0])
    a1.set_xlim(0, len(D["x"]) + 1)
    a1.set_ylim(117, 121)
    set_xticks(a1, D["xticks"])
    a1.set_ylabel(T("h_ts", fs))
    box_off(a1)
    a2 = sub_axes(fig, frame, BOT_POS)
    scatter(a2, D["x"], D["Tr"], c[1])
    a2.set_xlim(0, len(D["x"]) + 1)
    a2.set_ylim(68.6, 70.6)
    set_xticks(a2, D["xticks"], D["xlabels"])
    a2.set_xlabel(T("h_node", fs))
    a2.set_ylabel(T("h_tr", fs))
    box_off(a2)
    return [a1, a2]


def draw_f8(fig, frame, D, fs, colors=None, px=420):
    return _stacked_fig(fig, frame, D, fs, 0.7, (0, 56), T("h_sl", fs), T("h_node", fs), px)


def _flow_loss(fig, frame, D, fs, cols, ylim_l, ylim_r, xlim, keys, px, edge="k"):
    axl = sub_axes(fig, frame, DEFAULT_POS)
    w = 0.332 * 3
    h1 = axl.bar(D["x_f"], D["m"], w, color=cols[0], edgecolor=cols[0] if edge == "face" else edge,
                 linewidth=0.3, zorder=2)
    if ylim_l is None:
        a, b, _ = matlab_nice_limits(float(D["m"].min()), float(D["m"].max()), DEFAULT_POS[3] * px, True)
        ylim_l = (a, b)
    axl.set_ylim(*ylim_l)
    axl.set_ylabel(T(keys[0], fs))
    axr = axl.twinx()
    h2 = axr.bar(D["x_l"], D["loss"], w, color=cols[1], edgecolor=cols[1] if edge == "face" else edge,
                 linewidth=0.3, zorder=2)
    if ylim_r is None:
        a, b, _ = matlab_nice_limits(float(D["loss"].min()), float(D["loss"].max()),
                                     DEFAULT_POS[3] * px, True)
        ylim_r = (a, b)
    axr.set_ylim(*ylim_r)
    axr.set_ylabel(T(keys[1], fs))
    for ax in (axl, axr):
        ax.set_xlim(*xlim)
    set_xticks(axl, D["xticks"], D["xlabels"])
    axl.set_xlabel(T(keys[2], fs))
    axl.legend([h1, h2], [T("flow", fs), T("loss", fs)], loc="upper right", edgecolor=AXES_COLOR,
               handlelength=1.4, borderpad=0.3, labelspacing=0.2)
    return [axl, axr]


def draw_f9(fig, frame, D, fs, colors=None, px=420, edge="k"):
    return _flow_loss(fig, frame, D, fs, colors or [SPEC["r"], SPEC["m"]], (-20, 520), (-0.0051, 0.1326),
                      (0, 313), ("h_f", "h_loss", "h_pipe"), px, edge=edge)


def draw_f10(fig, frame, D, fs, colors=None, px=420):
    c = colors or [MATLAB_ORDER[0], MATLAB_ORDER[0]]
    a1 = sub_axes(fig, frame, TOP_POS)
    scatter(a1, D["x"], D["Ts"], c[0])
    a1.set_xlim(0, len(D["x"]) + 1)
    a1.set_ylim(6.86, 7.02)
    a1.set_xticks(D["xticks"])  # MAIN leaves the auto ticks; labels are removed (L909)
    a1.set_xticklabels([])
    a1.set_ylabel(T("h_ts", fs))
    box_off(a1)
    a2 = sub_axes(fig, frame, BOT_POS)
    scatter(a2, D["x"], D["Tr"], c[1])
    a2.set_xlim(0, len(D["x"]) + 1)
    a2.set_ylim(11.97, 12.01)
    set_xticks(a2, D["xticks"], D["xlabels"], rotate=False)
    a2.set_xlabel(T("c_node", fs))
    a2.set_ylabel(T("h_tr", fs))
    box_off(a2)
    return [a1, a2]


def draw_f11(fig, frame, D, fs, colors=None, px=420):
    return _stacked_fig(fig, frame, D, fs, 0.2, (0, 6), T("c_sl", fs), T("c_node", fs), px)


def draw_f12(fig, frame, D, fs, colors=None, px=420, edge="k"):
    return _flow_loss(fig, frame, D, fs, colors or [MATLAB_ORDER[0], MATLAB_ORDER[1]], None, None,
                      (0, 24), ("c_f", "c_loss", "c_pipe"), px, edge=edge)


DRAWERS = {1: draw_f1, 2: draw_f2, 3: draw_f3, 4: draw_f4, 5: draw_f5, 6: draw_f6, 7: draw_f7,
           8: draw_f8, 9: draw_f9, 10: draw_f10, 11: draw_f11, 12: draw_f12}


def standalone(k: int, D: dict, fs: FontSetup):
    fig = plt.figure(figsize=(FIG_W, FIG_H))
    DRAWERS[k](fig, [0, 0, 1, 1], D[f"f{k}"], fs)
    finalize_ticks(fig)
    return fig


CAPTIONS = {
    "E1": [("(a)", "配电网节点电压与相角计算结果", "distribution-network bus voltage and angle"),
           ("(b)", "燃气网节点压力计算结果", "gas-network node pressure"),
           ("(c)", "供热网节点供/回水温度计算结果", "heating-network supply/return temperature"),
           ("(d)", "供冷网节点供/回水温度计算结果", "cooling-network supply/return temperature")],
    "E2": [("(a)", "配电网节点有功/无功线路传输计算结果", "distribution-line active/reactive transfer"),
           ("(b)", "燃气网管道流量计算结果", "gas-pipe flow"),
           ("(c)", "供热网管道流量计算结果", "heating-pipe flow"),
           ("(d)", "供冷网管道流量计算结果", "cooling-pipe flow")],
}


def composite(which: str, D: dict, fs: FontSetup, style: str = "paper", suptitle: str | None = None):
    """Fig. E1 (figs 1, 4, 7, 10) or Fig. E2 (figs 3, 6, 9, 12) in the paper's 2x2 layout."""
    fig = plt.figure(figsize=(2 * FIG_W, 2 * FIG_H + 0.9))
    H = 2 * FIG_H + 0.9
    qh = FIG_H / H
    frames = [[0.0, 0.5 * 0.9 / H + qh + 0.35 / H, 0.5, qh], [0.5, 0.5 * 0.9 / H + qh + 0.35 / H, 0.5, qh],
              [0.0, 0.5 * 0.9 / H, 0.5, qh], [0.5, 0.5 * 0.9 / H, 0.5, qh]]
    P = PAPER if style == "paper" else None
    if which == "E1":
        draw_f1(fig, frames[0], D["f1"], fs, P and P["E1a"])
        draw_f4(fig, frames[1], D["f4"], fs, P and P["E1b"], title=False)
        draw_f7(fig, frames[2], D["f7"], fs, P and P["E1c"])
        draw_f10(fig, frames[3], D["f10"], fs, P and P["E1d"])
    else:
        edge = "face" if style == "paper" else "k"
        draw_f3(fig, frames[0], D["f3"], fs, P and [P["E2a_top"], P["E2a_bot"]], edge=edge)
        draw_f6(fig, frames[1], D["f6"], fs, P and P["E2b"])
        draw_f9(fig, frames[2], D["f9"], fs, P and P["E2c"], edge=edge)
        draw_f12(fig, frames[3], D["f12"], fs, P and P["E2d"])
    for k, (fr, cap) in enumerate(zip(frames, CAPTIONS[which])):
        txt = f"{cap[0]} {cap[1] if fs.use_cjk else cap[2]}"
        fig.text(fr[0] + 0.5 * fr[2], fr[1] - 0.012, txt, ha="center", va="top", fontsize=10)
    if suptitle:
        fig.text(0.5, 0.995, suptitle, ha="center", va="top", fontsize=10)
    finalize_ticks(fig)
    return fig
