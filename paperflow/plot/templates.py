"""Matplotlib templates (Agg, object API, no pyplot) for every chart type of figspec v1.

A template receives a :class:`~paperflow.plot.bind.BoundPanel` (values already read from IES-Results packages by the
binder) and the panel spec (labels, scales, styles); it never reads a file and never receives a number from a paper.

Layout rules: category axes with more than MAX_CATEGORY_LABELS categories label every k-th category (all positions
keep a minor tick); line-type charts over x 'element' draw markers only (unrelated elements are not joined); a legend
whose box covers drawn data is moved to the least covered corner ('best'), and outside the axes when that still covers
data (recorded as a render note); legend entries with the same label are drawn once.
"""
from __future__ import annotations

import math
from datetime import datetime

from matplotlib.figure import Figure

from .errors import RenderError
from .style import (BAR_FACES, CMAPS, COLOR_HINT, GRAYS, HATCHES, LINE_HINT, LINESTYLES, MARKER_HINT, MARKERS,
                    MAX_CATEGORY_LABELS, display_unit, figure_size)

LEGEND_LOC = {"best": "best", "upper left": "upper left", "upper center": "upper center", "upper right": "upper right",
              "center left": "center left", "center": "center", "center right": "center right",
              "lower left": "lower left", "lower center": "lower center", "lower right": "lower right"}
TEXT_POS = {"upper left": (0.03, 0.97, "left", "top"), "upper center": (0.5, 0.97, "center", "top"),
            "upper right": (0.97, 0.97, "right", "top"), "center left": (0.03, 0.5, "left", "center"),
            "center": (0.5, 0.5, "center", "center"), "center right": (0.97, 0.5, "right", "center"),
            "lower left": (0.03, 0.03, "left", "bottom"), "lower center": (0.5, 0.03, "center", "bottom"),
            "lower right": (0.97, 0.03, "right", "bottom")}
UNIT_KIND = {"MW": "Power", "kW": "Power", "W": "Power", "Mvar": "Reactive power", "kvar": "Reactive power",
             "MVA": "Apparent power", "kVA": "Apparent power", "degC": "Temperature", "K": "Temperature",
             "kg/s": "Mass flow", "t/h": "Mass flow", "m3/h": "Gas flow", "m3/s": "Gas flow", "kPa": "Pressure",
             "Pa": "Pressure", "MPa": "Pressure", "bar": "Pressure", "p.u.": "Value", "s": "Time", "ms": "Time"}
X_DEFAULT = {"element": "Element", "route_position": "Position along the route", "time": "Time",
             "time_index": "Step", "iteration": "Iteration", "series": ""}


def _line_style(k, hint):
    hint = hint or {}
    st = {"color": GRAYS[k % len(GRAYS)], "linestyle": LINESTYLES[k % len(LINESTYLES)],
          "marker": MARKERS[k % len(MARKERS)], "linewidth": 1.0, "markerfacecolor": "white"}
    if "color" in hint:
        st["color"] = COLOR_HINT[hint["color"]]
    if "line_style" in hint:
        st["linestyle"] = LINE_HINT[hint["line_style"]]
    if "marker" in hint:
        st["marker"] = MARKER_HINT[hint["marker"]]
    if hint.get("fill") == "solid":
        st["markerfacecolor"] = st["color"]
    if hint.get("emphasis") == "bold":
        st["linewidth"] = 1.6
    return st


def _bar_style(k, hint):
    hint = hint or {}
    st = {"facecolor": BAR_FACES[k % len(BAR_FACES)], "hatch": HATCHES[k % len(HATCHES)] if k >= 3 else "",
          "edgecolor": "0.0", "linewidth": 0.6}
    if "color" in hint:
        st["facecolor"] = COLOR_HINT[hint["color"]]
    if hint.get("fill") == "hatched":
        st["hatch"] = HATCHES[1 + k % (len(HATCHES) - 1)]
    elif hint.get("fill") == "none":
        st["facecolor"], st["hatch"] = "white", ""
    elif hint.get("fill") == "solid":
        st["hatch"] = ""
    if hint.get("emphasis") == "bold":
        st["linewidth"] = 1.2
    return st


def _track_label(bs, tr):
    if tr.key is None:
        return bs.label
    return f"{bs.label} ({tr.key})"


def _finite(vals):
    return [v for v in vals if isinstance(v, (int, float)) and not math.isnan(v)]


def _check_scale(scale, values, what):
    if scale == "log" and any(v <= 0 for v in _finite(values)):
        raise RenderError(f"{what}: non-positive values cannot be drawn on a logarithmic axis (use scale 'symlog' "
                          "or 'linear')")


def _apply_scale(ax, axis, scale):
    if scale in ("log", "symlog"):
        (ax.set_xscale if axis == "x" else ax.set_yscale)(scale)


def _axes_for(ax, bp, pan):
    axes = {"y": ax}
    if any(bs.axis == "y2" for bs in bp.series):
        axes["y2"] = ax.twinx()
    return axes


def _axes_width_in(ax) -> float:
    """Approximate width of an axes in inches before layout: the figure width per grid column, less decorations."""
    ncols = ax.get_subplotspec().get_gridspec().ncols if ax.get_subplotspec() else 1
    return ax.figure.get_size_inches()[0] / ncols * 0.75


def _thin(n: int, room_in: float = None) -> int:
    """Label every k-th of n categories: at most MAX_CATEGORY_LABELS labels, and (given the room along the axis in
    inches) at most one label per 0.15 in."""
    cap = MAX_CATEGORY_LABELS if room_in is None else max(2, min(MAX_CATEGORY_LABELS, int(room_in / 0.15)))
    return 1 if n <= cap else math.ceil(n / cap)


def _group_text(g: str) -> str:
    t = g.replace("_", " ")
    return t[:1].upper() + t[1:]


def _category_ticks(ax, bp, pan):
    if not bp.categories:
        return
    labels = (pan.get("x") or {}).get("tick_labels") or {}
    groups = {bs.spec.get("group") for bs in bp.series} - {None}
    pos = [p for p, _c in bp.categories]
    txt = [labels.get(str(c), _group_text(c) if c in groups else str(c)) for _p, c in bp.categories]
    width_in = _axes_width_in(ax)
    k = _thin(len(pos), width_in)
    if k > 1:
        ax.set_xticks(pos, minor=True)
        pos_l, txt = pos[::k], txt[::k]
    else:
        pos_l = pos
    ax.set_xticks(pos_l)
    longest = max((len(t) for t in txt), default=0)
    per_label = width_in / max(1, len(pos)) * k                        # room per drawn label
    rot = 90 if len(txt) > 1 and longest * 0.06 > per_label * 0.9 else 0     # ~0.06 in per character at 7 pt
    ax.set_xticklabels(txt, rotation=rot)
    ax.set_xlim(min(pos) - 0.6, max(pos) + 0.6)


def _draw_lines(ax, bp, pan, step=False, markers=True):
    axes = _axes_for(ax, bp, pan)
    unrelated = (pan.get("x") or {}).get("concept") == "element"    # elements in selection order: never joined
    r = 0
    for bs in bp.series:
        a = axes[bs.axis]
        _check_scale((pan.get(bs.axis) or {}).get("scale"), [v for t in bs.tracks for v in t.y], bs.label)
        for tr in bs.tracks:
            st = _line_style(r, (bs.spec.get("style") or {}))
            if not markers and "marker" not in (bs.spec.get("style") or {}):
                st["marker"] = ""
            if unrelated:
                st["linestyle"] = "none"
                if not st["marker"]:
                    st["marker"] = MARKERS[r % len(MARKERS)]
            kw = dict(st, label=_track_label(bs, tr))
            if step:
                kw["drawstyle"] = "steps-post"
            a.plot(tr.x, tr.y, **kw)
            r += 1
    return axes


def _draw_bars(ax, bp, pan, mode):
    """Bars over categories.  Without groups, grouped bars put series k at slot k of every category and stacked bars
    stack the series of a category.  With series.group (x 'series'), the series of a group share its category: side
    by side (grouped) or stacked; a legend label repeated across groups keeps one style."""
    axes = _axes_for(ax, bp, pan)
    n = len(bp.series)
    members = {}
    for k, bs in enumerate(bp.series):
        if bs.spec.get("group") is not None:
            members.setdefault(bs.spec["group"], []).append(k)
    by_group = bool(members)
    labels = list(dict.fromkeys(bs.label for bs in bp.series))
    slots = max((len(v) for v in members.values()), default=1) if by_group else n
    width = 0.8 / (slots if mode == "grouped" else 1)
    pos_base, neg_base = {}, {}
    for k, bs in enumerate(bp.series):
        a = axes[bs.axis]
        if (pan.get(bs.axis) or {}).get("scale") == "log":
            _check_scale("log", [v for t in bs.tracks for v in t.y], bs.label)
        tr = bs.tracks[0]
        st = _bar_style(labels.index(bs.label) if by_group else k, bs.spec.get("style"))
        if mode == "grouped":
            if by_group:
                mem = members[bs.spec["group"]]
                off = (mem.index(k) - (len(mem) - 1) / 2.0) * width
                xs = [x + off for x in tr.x]
            else:
                xs = [x - 0.4 + width * (k + 0.5) for x in tr.x]
            a.bar(xs, tr.y, width=width, label=bs.label, **st)
        elif mode == "stacked":
            bottoms = []
            for x, y in zip(tr.x, tr.y):
                base = pos_base if (not math.isnan(y) and y >= 0) else neg_base
                bottoms.append(base.get((bs.axis, x), 0.0))
                if not math.isnan(y):
                    base[(bs.axis, x)] = base.get((bs.axis, x), 0.0) + y
            a.bar(tr.x, tr.y, width=width, bottom=bottoms, label=bs.label, **st)
        else:
            a.bar(tr.x, tr.y, width=width, label=bs.label, **st)
    ax.axhline(0.0, color="0.0", linewidth=0.6)
    return axes


def _draw_scatter(ax, bp, pan, identity=False):
    r = 0
    xs_all, ys_all = [], []
    for bs in bp.series:
        for tr in bs.tracks:
            st = _line_style(r, bs.spec.get("style"))
            ax.plot(tr.x, tr.y, linestyle="none", marker=st["marker"] or "o", color=st["color"],
                    markerfacecolor=st["markerfacecolor"], label=_track_label(bs, tr))
            xs_all += _finite(tr.x)
            ys_all += _finite(tr.y)
            r += 1
    _check_scale((pan.get("x") or {}).get("scale"), xs_all, "x")
    _check_scale((pan.get("y") or {}).get("scale"), ys_all, "y")
    if identity and xs_all and ys_all:
        lo, hi = min(xs_all + ys_all), max(xs_all + ys_all)
        ax.plot([lo, hi], [lo, hi], color="0.5", linewidth=0.6, linestyle="--", label="_identity")
    return {"y": ax}


def _draw_heatmap(fig, ax, bp, pan):
    bs = bp.series[0]
    rows = [tr for tr in bs.tracks]
    cats = bs.categories or []
    if not rows or not cats:
        raise RenderError("heatmap: nothing to draw")
    M = []
    for tr in rows:
        rowmap = dict(zip(tr.x, tr.y))
        M.append([rowmap.get(c, float("nan")) for c in cats])
    z = pan.get("z") or {}
    _check_scale(z.get("scale"), [v for r_ in M for v in r_], bs.label)
    norm = None
    if z.get("scale") == "log":
        from matplotlib.colors import LogNorm
        norm = LogNorm()
    im = ax.imshow(M, aspect="auto", interpolation="nearest", cmap=CMAPS[z.get("colormap", "greys")], norm=norm,
                   origin="upper")
    cb = fig.colorbar(im, ax=ax)
    cb.set_label(z.get("label") or f"{bs.label} ({display_unit(bs.unit)})")
    k = _thin(len(rows), ax.figure.get_size_inches()[1] / ax.get_subplotspec().get_gridspec().nrows * 0.7)
    if k > 1:
        ax.set_yticks(range(len(rows)), minor=True)
    ax.set_yticks(range(0, len(rows), k))
    ax.set_yticklabels([tr.key if tr.key is not None else bs.label for tr in rows][::k])
    step = max(1, len(cats) // 12)
    ax.set_xticks(range(0, len(cats), step))
    txt = [_fmt_cat(c) for c in cats[::step]]
    ax.set_xticklabels(txt, rotation=90 if (len(txt) > 6 or max(len(t) for t in txt) > 8) else 0)
    return {"y": ax}


def _fmt_cat(c):
    if isinstance(c, datetime):
        return c.strftime("%Y-%m-%d %H:%M")
    if isinstance(c, float):
        return f"{c:g}"
    return str(c)


def _draw_box(ax, bp, pan):
    xc = (pan.get("x") or {}).get("concept")
    data, positions, labels = [], [], []
    if xc == "series":
        for k, bs in enumerate(bp.series):
            data.append(_finite(bs.tracks[0].y))
            positions.append(k)
            labels.append(bs.label)
    else:
        bs = bp.series[0]
        tr = bs.tracks[0]
        groups = {}
        for x, y in zip(tr.x, tr.y):
            groups.setdefault(x, []).append(y)
        for k, (x, ys) in enumerate(groups.items()):
            data.append(_finite(ys))
            positions.append(k)
            labels.append(_fmt_cat(x))
    if any(not d for d in data):
        raise RenderError("box: a group has no finite value")
    _check_scale((pan.get("y") or {}).get("scale"), [v for d in data for v in d], "y")
    ax.boxplot(data, positions=positions, widths=0.6, patch_artist=True,
               boxprops={"facecolor": "0.85", "edgecolor": "0.0", "linewidth": 0.6},
               medianprops={"color": "0.0", "linewidth": 1.0}, whiskerprops={"color": "0.0", "linewidth": 0.6},
               capprops={"color": "0.0", "linewidth": 0.6},
               flierprops={"marker": "o", "markersize": 2.5, "markerfacecolor": "white", "markeredgecolor": "0.0"})
    ax.set_xticks(positions)
    ax.set_xticklabels(labels, rotation=90 if (len(labels) > 8 or max(len(t) for t in labels) > 10) else 0)
    return {"y": ax}


def _fit(text: str, room_in: float, char_in: float = 0.075) -> str:
    """Break a label that is longer than the room along its axis (8 pt: ~0.075 in per character) into two lines, at the
    space or '/' nearest to its middle."""
    if not text or "\n" in text or len(text) * char_in <= room_in:
        return text
    mid = len(text) / 2.0
    cuts = [i for i, ch in enumerate(text) if ch in " /"]
    if not cuts:
        return text
    i = min(cuts, key=lambda j: abs(j - mid))
    return text[:i + 1].rstrip() + "\n" + text[i + 1:].lstrip() if text[i] == "/" else text[:i] + "\n" + text[i + 1:]


def _labels(ax, axes, bp, pan, mapping):
    x = pan.get("x") or {}
    xc = x.get("concept")
    xu = display_unit(bp.x_unit)
    if x.get("label"):
        ax.set_xlabel(x["label"])
    elif mapping.is_quantity(xc) if xc else False:
        ax.set_xlabel(f"{mapping.concept(xc)['label_en']} ({xu})")
    elif xc == "scenario_parameter":
        ax.set_xlabel(f"Scenario parameter ({xu})" if bp.x_unit and bp.x_unit != "-" else "Scenario parameter")
    elif bp.chart_type == "parity" and bp.series:
        ax.set_xlabel(f"{bp.series[0].label}, reference ({xu})")
    elif xc in X_DEFAULT:
        ax.set_xlabel(X_DEFAULT[xc])
    gs = ax.get_subplotspec().get_gridspec() if ax.get_subplotspec() else None
    room = ax.figure.get_size_inches()[1] / (gs.nrows if gs else 1) * 0.8
    for axis, a in axes.items():
        spec = pan.get(axis) or {}
        if spec.get("label"):
            a.set_ylabel(_fit(spec["label"], room))
        else:
            unit = bp.y_units.get(axis)
            ss = [bs for bs in bp.series if bs.axis == axis]
            names = list(dict.fromkeys(mapping.concept(bs.concept)["label_en"] + _sign_suffix(bs) for bs in ss))
            base = names[0] if len(names) == 1 else UNIT_KIND.get(unit, "Value")
            a.set_ylabel(f"{base} ({display_unit(unit)})" if unit and unit != "-" else base)
        _apply_scale(a, "y", spec.get("scale"))
    _apply_scale(ax, "x", x.get("scale"))


def _sign_suffix(bs):
    sign = ((bs.spec.get("transform") or {}).get("sign"))
    return f" ({sign})" if sign in ("negated", "magnitude") else ""


def _legend(ax, axes, pan):
    """Draw the panel legend (one entry per label); returns (legend, handles, labels, position) or None."""
    leg = pan.get("legend") or {}
    handles, labels = [], []
    for a in axes.values():
        h, lab = a.get_legend_handles_labels()
        for hh, ll in zip(h, lab):
            if not ll.startswith("_") and ll not in labels:
                handles.append(hh)
                labels.append(ll)
    show = leg.get("show", len(handles) > 1)
    if not show or not handles:
        return None
    pos = leg.get("position", "best")
    return _place_legend(ax, handles, labels, pos), handles, labels, pos


def _place_legend(ax, handles, labels, pos, axes=None, renderer=None):
    """Place a legend.  Outside the axes ('outside right', 'below') it is padded past the axes' own decorations (the
    secondary y axis, the x tick labels and label), measured on a drawn figure when a renderer is given."""
    if pos in ("outside right", "below"):
        pad = 0.5
        if renderer is not None:
            fs_px = ax.figure.dpi / 72.0 * float(LEGEND_FONTSIZE())
            if pos == "outside right" and axes and "y2" in axes:
                bb = axes["y2"].yaxis.get_tightbbox(renderer)
                if bb is not None:
                    pad += max(0.0, bb.x1 - ax.bbox.x1) / fs_px
            elif pos == "below":
                bb = ax.xaxis.get_tightbbox(renderer)
                if bb is not None:
                    pad += max(0.0, ax.bbox.y0 - bb.y0) / fs_px
        if pos == "outside right":
            return ax.legend(handles, labels, loc="center left", bbox_to_anchor=(1.0, 0.5), borderaxespad=pad)
        return ax.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.0), borderaxespad=pad,
                         ncol=min(len(handles), 3))
    return ax.legend(handles, labels, loc=LEGEND_LOC[pos])


def LEGEND_FONTSIZE():
    from matplotlib import rcParams
    from matplotlib.font_manager import FontProperties
    return FontProperties(size=rcParams["legend.fontsize"]).get_size_in_points()


def _covers_data(leg, axes, renderer) -> bool:
    """True when the legend box covers a drawn data point, a data line segment or a bar."""
    from matplotlib.path import Path as MPath
    bb = leg.get_window_extent(renderer)
    for a in axes.values():
        for line in a.get_lines():
            if line.get_label().startswith("_"):
                continue
            xy = line.get_transform().transform(line.get_xydata())
            pts = [(float(x), float(y)) for x, y in xy if math.isfinite(x) and math.isfinite(y)]
            if line.get_marker() not in (None, "", "None", "none", " ") and any(bb.contains(x, y) for x, y in pts):
                return True
            if line.get_linestyle() not in ("None", "none", "", " "):
                seg = []
                for x, y in xy:
                    if math.isfinite(x) and math.isfinite(y):
                        seg.append((x, y))
                        continue
                    if len(seg) > 1 and MPath(seg).intersects_bbox(bb, filled=False):
                        return True
                    seg = []
                if len(seg) > 1 and MPath(seg).intersects_bbox(bb, filled=False):
                    return True
        for patch in a.patches:
            pb = patch.get_window_extent(renderer)
            if pb.width > 0 and pb.height > 0 and pb.overlaps(bb):
                return True
    return False


def _fix_legend_overlaps(fig, placed) -> list:
    """On a drawn figure: pad legends outside the axes past the axes' decorations; move legends inside an axes that
    cover data, first to 'best' (unless already there), then outside right.  Returns notes."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    notes = []
    if not placed:
        return notes
    FigureCanvasAgg(fig)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    todo = []
    for ax, axes, handles, labels, pos, pid in placed:
        if pos in ("outside right", "below"):
            ax.get_legend().remove()
            _place_legend(ax, handles, labels, pos, axes, renderer)
        else:
            todo.append([ax, axes, handles, labels, pos, pid, (["best"] if pos != "best" else []) + ["outside right"]])
    while todo:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        nxt = []
        for ax, axes, handles, labels, pos, pid, cands in todo:
            leg = ax.get_legend()
            if leg is None or not cands or not _covers_data(leg, axes, renderer):
                continue
            new = cands[0]
            if new == "outside right" and leg.get_window_extent(renderer).width > 0.35 * ax.bbox.width:
                new = "below"                   # a wide legend beside a narrow axes would squeeze it
            leg.remove()
            _place_legend(ax, handles, labels, new, axes, renderer)
            notes.append(f"panel {pid}: the legend ({pos!r}) covered drawn data; moved to {new!r}")
            nxt.append([ax, axes, handles, labels, new, pid, cands[1:]])
        todo = [t for t in nxt if t[6]]
    return notes


def _annotations(ax, axes, bp, pan):
    for a in pan.get("annotations", []):
        anc = a["anchor"]
        if "position" in anc:
            x, y, ha, va = TEXT_POS[anc["position"]]
            ax.text(x, y, a["text"], transform=ax.transAxes, ha=ha, va=va)
            continue
        bs = bp.series[anc.get("series_index", 0)]
        on = axes.get(bs.axis, ax)              # the axes the series is drawn on (y or y2)
        lo, hi = on.get_ylim()
        if on.get_yscale() == "log" and lo > 0 and hi > 0:
            mid = math.sqrt(lo * hi)
        else:
            mid = (lo + hi) / 2.0
        for tr in bs.tracks:
            for xv, yv, e in zip(tr.x, tr.y, tr.elements):
                if e == anc["element"] and not (isinstance(yv, float) and math.isnan(yv)):
                    up = yv <= mid          # place the text away from the nearer axes edge
                    x0, x1 = ax.get_xlim()
                    fx = (xv - x0) / (x1 - x0) if isinstance(xv, (int, float)) and x1 != x0 else 0.5
                    ha = "right" if fx > 0.75 else ("left" if fx < 0.25 else "center")     # stay inside the axes
                    on.annotate(a["text"], xy=(xv, yv), xytext=(0, 14 if up else -14), textcoords="offset points",
                                ha=ha, va="bottom" if up else "top",
                                arrowprops={"arrowstyle": "-", "color": "0.3", "linewidth": 0.5})
                    break
            else:
                continue
            break
        else:
            raise RenderError(f"annotation {a['text']!r}: element {anc['element']!r} has no drawn point")


def draw_panel(fig, ax, bp, pan, mapping):
    ct = bp.chart_type
    if ct in ("line", "network_profile"):
        axes = _draw_lines(ax, bp, pan)
    elif ct == "step":
        axes = _draw_lines(ax, bp, pan, step=True, markers=False)
    elif ct == "convergence":
        axes = _draw_lines(ax, bp, pan)
        if "scale" not in (pan.get("y") or {}):
            _check_scale("log", [v for bs in bp.series for t in bs.tracks for v in t.y], "convergence")
            ax.set_yscale("log")
    elif ct == "bar":
        axes = _draw_bars(ax, bp, pan, "single")
    elif ct == "grouped_bar":
        axes = _draw_bars(ax, bp, pan, "grouped")
    elif ct == "stacked_bar":
        axes = _draw_bars(ax, bp, pan, "stacked")
    elif ct == "scatter":
        axes = _draw_scatter(ax, bp, pan, identity="identity" in pan.get("reference_lines", []))
    elif ct == "parity":
        axes = _draw_scatter(ax, bp, pan, identity=True)
    elif ct == "heatmap":
        axes = _draw_heatmap(fig, ax, bp, pan)
    elif ct == "box":
        axes = _draw_box(ax, bp, pan)
    else:
        raise RenderError(f"no template for chart type {ct!r}")
    if bp.x_kind == "numeric" and (pan.get("x") or {}).get("concept") in ("iteration", "time_index"):
        from matplotlib.ticker import MaxNLocator
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    if bp.x_kind == "category" and ct not in ("heatmap", "box"):
        _category_ticks(ax, bp, pan)
    if bp.x_kind == "datetime":
        from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
        loc = AutoDateLocator()
        ax.xaxis.set_major_locator(loc)
        ax.xaxis.set_major_formatter(ConciseDateFormatter(loc))
    if "zero" in pan.get("reference_lines", []) and ct not in ("bar", "grouped_bar", "stacked_bar"):
        ax.axhline(0.0, color="0.5", linewidth=0.6, linestyle=":")
    if ct != "heatmap":
        _labels(ax, axes, bp, pan, mapping)
    else:
        x = pan.get("x") or {}
        ax.set_xlabel(x.get("label") or X_DEFAULT.get(x.get("concept"), ""))
        if (pan.get("y") or {}).get("label"):
            ax.set_ylabel(pan["y"]["label"])
    if pan.get("grid"):
        ax.grid(True)
    title = pan.get("title")
    pid = pan.get("panel_id")
    if pid or title:
        ax.set_title(" ".join(t for t in (f"({pid})" if pid else "", title or "") if t), loc="left")
    _annotations(ax, axes, bp, pan)
    if ct not in ("heatmap", "box"):
        return axes, _legend(ax, axes, pan)
    return axes, None


def draw_figure(fig_spec: dict, panels: list, mapping) -> Figure:
    lay = fig_spec["layout"]
    rows, cols = lay["rows"], lay["cols"]
    fig = Figure(figsize=figure_size(lay), layout="constrained")
    grid = fig.subplots(rows, cols, sharex=bool(lay.get("shared_x")), sharey=bool(lay.get("shared_y")), squeeze=False)
    used = set()
    k = 0
    cells = []
    for pan in fig_spec["panels"]:
        if "position" in pan:
            cell = (pan["position"]["row"] - 1, pan["position"]["col"] - 1)
        else:
            while (k // cols, k % cols) in used or any((k // cols, k % cols) == (p["position"]["row"] - 1,
                                                                                   p["position"]["col"] - 1)
                                                         for p in fig_spec["panels"] if "position" in p):
                k += 1
            cell = (k // cols, k % cols)
            k += 1
        used.add(cell)
        cells.append(cell)
    placed = []
    for k, (pan, bp, cell) in enumerate(zip(fig_spec["panels"], panels, cells)):
        ax = grid[cell[0]][cell[1]]
        axes, leg = draw_panel(fig, ax, bp, pan, mapping)
        if leg is not None:
            _l, handles, labels, pos = leg
            placed.append((ax, axes, handles, labels, pos, pan.get("panel_id") or str(k)))
    for r in range(rows):
        for c in range(cols):
            if (r, c) not in used:
                grid[r][c].set_axis_off()
    if fig_spec.get("title"):
        fig.suptitle(fig_spec["title"])
    fig._paperflow_notes = _fix_legend_overlaps(fig, placed)
    return fig
