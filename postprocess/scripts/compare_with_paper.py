#!/usr/bin/env python3
"""Side-by-side panels (paper vs redraw) and a quantitative check of the paper's Fig. E1/E2.

1. Renders PDF pages 32-33 at 300 dpi (pdftoppm) and crops the eight sub-figures.
2. Builds side-by-side panels: paper crop | redraw from the R1 workspace (paper palette).
3. Reads the plotted values back from the PDF vector paths (paper_digitize.py, input = the JSON
   dumps of scripts/dump_pdf_vectors.py) and compares them with R1 and with derived cases.
4. Draws a DERIVED E2(c) panel with the physical heat loss next to the legacy (faulty) one.

Usage:
  compare_with_paper.py --pdf PAPER.pdf --vec VEC_DIR --figs OUT/figures --out OUT
      --ws R1=legacy_ws.mat --demo Demo/多能流计算 [--variant V01_Qinit=path ...]
      [--evaluator-heat-pipe heat_pipe.csv]
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ies134post import legacy_figs as lf  # noqa: E402
from ies134post.compare_paper import compare  # noqa: E402
from ies134post.exports import write_csv  # noqa: E402
from ies134post.paper_digitize import PANELS, digitize_all  # noqa: E402
from ies134post.textio import write_text  # noqa: E402
from ies134post.workspace import load_workspace, sha256_file  # noqa: E402

# crop boxes in PDF points (x0, y0, x1, y1) around each sub-figure, caption excluded
CROPS_PT = {
    "E1a": (32, (73.5, 473.5, 292.5, 592.5)), "E1b": (32, (307.0, 475.0, 525.5, 592.5)),
    "E1c": (32, (73.5, 600.0, 292.5, 721.5)), "E1d": (32, (305.0, 603.0, 525.5, 717.0)),
    "E2a": (33, (75.5, 95.5, 302.5, 216.5)), "E2b": (33, (307.0, 99.0, 525.5, 216.5)),
    "E2c": (33, (75.5, 225.0, 299.0, 342.0)), "E2d": (33, (307.0, 225.5, 541.0, 341.5)),
}
TITLES = {
    "E1a": "Fig. E1(a) bus voltage / angle", "E1b": "Fig. E1(b) gas node pressure",
    "E1c": "Fig. E1(c) heat Ts / Tr", "E1d": "Fig. E1(d) cold Ts / Tr",
    "E2a": "Fig. E2(a) line P / Q transfer", "E2b": "Fig. E2(b) gas pipe flow",
    "E2c": "Fig. E2(c) heat pipe flow / 'loss'", "E2d": "Fig. E2(d) cold pipe flow / 'loss'",
}


def render_pages(pdf: Path, out_dir: Path, dpi=300):
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", str(dpi), "-f", "32", "-l", "33", "-png", str(pdf), f"{td}/p"], check=True)
        pages = {}
        for n in (32, 33):
            src = Path(td) / f"p-{n}.png"
            pages[n] = src.read_bytes()
    return pages


def crop_panels(pdf: Path, out_dir: Path, dpi=300) -> dict:
    from io import BytesIO

    from PIL import Image
    pages = render_pages(pdf, out_dir, dpi)
    k = dpi / 72.0
    files = {}
    for name, (pg, (x0, y0, x1, y1)) in CROPS_PT.items():
        im = Image.open(BytesIO(pages[pg]))
        box = tuple(int(round(v * k)) for v in (x0, y0, x1, y1))
        p = out_dir / f"paper_{name}.png"
        im.crop(box).save(p, optimize=True)
        files[name] = p
    return files


def side_by_side(paper_png: Path, redraw_png: Path, title: str, out: Path, note: str = ""):
    from PIL import Image
    plt = lf.plt
    A, B = Image.open(paper_png), Image.open(redraw_png)
    fig, ax = plt.subplots(1, 2, figsize=(13.0, 4.6), gridspec_kw={"wspace": 0.02})
    for a, im, t in ((ax[0], A, f"PAPER {title} (PDF p.{CROPS_PT[out.stem[4:]][0]}, 300 dpi)"),
                     (ax[1], B, "REDRAW from R1 legacy workspace (abc=1), MAIN.m semantics")):
        a.imshow(im)
        a.set_title(t, fontsize=9)
        a.axis("off")
    if note:
        fig.text(0.5, 0.01, note, ha="center", va="bottom", fontsize=8, color=(0.6, 0, 0), wrap=True)
    fig.savefig(out, dpi=130, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)


def sheet(names, cmp_files, out: Path, title: str):
    from PIL import Image
    ims = [Image.open(cmp_files[n]) for n in names]
    w = max(i.width for i in ims)
    h = sum(i.height for i in ims)
    canvas = Image.new("RGB", (w, h), "white")
    y = 0
    for im in ims:
        canvas.paste(im, (0, y))
        y += im.height
    canvas.save(out, optimize=True)


NOTES = {
    "E1a": "Paper vs R1: +/-3.5e-3 p.u. at N132/N133 (E108/E109 upstream swapped), <=2.6e-4 elsewhere (Q table). "
           "Derived probe P2 (initial Q/cold/WT tables + E108/E109 per config) matches to 5e-6 p.u.",
    "E1b": "All nodes agree to <=1e-3 kPa except N64 (paper 0.086 kPa lower).",
    "E1c": "Agrees with R1 to the PDF coordinate precision (<=1.2e-4 degC).",
    "E1d": "Paper drawn from the Cdata initial cold allocation (V02-type case), NOT abc=1: N2/N84 Ts differ by 0.09 degC.",
    "E2a": "Paper vs R1: 0.24 MW on E20 (E108/E109 endpoints), up to 0.29 Mvar (E60; Q 18.140 vs 18.271). "
           "Derived probe P2 matches to 1.1e-3 MW / 6.4e-4 Mvar.",
    "E2b": "Agrees with R1 to <=0.14 m3/h (CCHP gas 3554.98 vs initial-cold case 3555.16).",
    "E2c": "Grey 'heat loss' bars = MAIN.m L624 faulty formula (DI-09): sum 1.242 MW, physical 0.946 MW.",
    "E2d": "Matches abc=1 (R1) flows to 0.01 t/h; pink 'loss' is a cold gain with the sign removed (DI-10).",
}


def residual_figure(points, summary, panels, out: Path, variants_order):
    plt = lf.plt
    series = [(r["panel"], r["series"]) for r in summary if r["panel"] in panels]
    n = len(series)
    ncol = 3
    nrow = int(np.ceil(n / ncol))
    fig, axs = plt.subplots(nrow, ncol, figsize=(13, 2.4 * nrow), squeeze=False)
    for ax, (pnl, ser) in zip(axs.ravel(), series):
        rows = [r for r in points if r["panel"] == pnl and r["series"] == ser]
        idx = np.array([r["index"] for r in rows])
        for name, mk in zip(variants_order, ["o", "s", "^", "v", "D", "x", "+", "*", "<", ">", "p", "h"]):
            d = np.array([r[f"d_{name}"] for r in rows])
            ax.plot(idx, d, mk, ms=2.5, lw=0, label=name)
        unit = rows[0]["unit"]
        ax.axhline(0, color="k", lw=0.5)
        ax.set_title(f"{pnl} {ser}: paper - case ({unit})", fontsize=8)
        ax.tick_params(labelsize=7)
        ax.set_yscale("symlog", linthresh=max(1e-6, float(np.nanmedian([abs(r["d_R1"]) for r in rows]) or 1e-6)))
    for ax in axs.ravel()[n:]:
        ax.axis("off")
    axs.ravel()[0].legend(fontsize=6, ncol=2)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)


def derived_e2c(ws, D, fs, heat_pipe_csv: Path, out: Path):
    rows = list(csv.DictReader(open(heat_pipe_csv, encoding="utf-8")))
    phys = np.array([float(r["loss_supply_MW"]) + float(r["loss_return_MW"]) for r in rows])
    rep = np.array([float(r["loss_reported_MW"]) for r in rows])
    assert np.allclose(rep, D["f9"]["loss"], atol=1e-9), "evaluator reported loss != workspace Q_loss_H"
    plt = lf.plt
    fig = plt.figure(figsize=(lf.FIG_W * 1.3, lf.FIG_H))
    ax = lf.sub_axes(fig, [0, 0, 1, 1], lf.DEFAULT_POS)
    x = D["f9"]["x_l"]
    ax.bar(x - 0.5, rep, 0.996, color=(0.8, 0.8, 0.8), label=f"legacy MAIN.m L624 (faulty), sum {rep.sum():.4f} MW")
    ax.bar(x + 0.5, phys, 0.996, color=(0.2, 0.2, 0.2), label=f"physical supply+return (evaluator), sum {phys.sum():.4f} MW")
    ax.set_xlim(0, 313)
    lf.set_xticks(ax, D["f9"]["xticks"], D["f9"]["xlabels"])
    ax.set_ylabel("pipe heat loss (MW)")
    ax.set_xlabel(lf.T("h_pipe", fs))
    ax.legend(fontsize=7, loc="upper right")
    ax.set_title("DERIVED post-processing (not the legacy figure): heat-pipe loss, legacy vs physical", fontsize=9,
                 color=(0.6, 0, 0))
    fig.savefig(out, dpi=150, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    return float(rep.sum()), float(phys.sum())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--vec", required=True)
    ap.add_argument("--figs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ws", required=True, help="label=path of the reference workspace (R1)")
    ap.add_argument("--demo", required=True)
    ap.add_argument("--variant", action="append", default=[], help="label=path (derived cases)")
    ap.add_argument("--evaluator-heat-pipe", default=None)
    a = ap.parse_args()
    out = Path(a.out)
    pe = out / "paper_extract"
    cmpd = out / "comparison"
    cmpd.mkdir(parents=True, exist_ok=True)
    fs = lf.setup_fonts()

    crops = crop_panels(Path(a.pdf), pe)
    cmp_files = {}
    for name in CROPS_PT:
        p = cmpd / f"cmp_{name}.png"
        side_by_side(crops[name], Path(a.figs) / f"redraw_{name}.png", TITLES[name], p, NOTES[name])
        cmp_files[name] = p
    sheet(["E1a", "E1b", "E1c", "E1d"], cmp_files, cmpd / "cmp_E1_sheet.png", "Fig. E1")
    sheet(["E2a", "E2b", "E2c", "E2d"], cmp_files, cmpd / "cmp_E2_sheet.png", "Fig. E2")

    ref_label, ref_path = a.ws.split("=", 1)
    wss = {ref_label: load_workspace(ref_path, a.demo)}
    for v in a.variant:
        lbl, pth = v.split("=", 1)
        wss[lbl] = load_workspace(pth)
    dig = digitize_all(a.vec)
    pts, summ = compare(dig, wss, ref_label)
    names = list(wss)
    hdr = ["panel", "series", "unit", "index", "label", "paper_digitized"] + names + [f"d_{n}" for n in names]
    write_csv(cmpd / "digitized_vs_runs_points.csv", hdr, [[r[k] for k in hdr] for r in pts],
              ["paper_digitized = value read back from the PDF vector path [P]; other columns = workspace values [R].",
               f"{ref_label} = unmodified legacy run; " + ", ".join(n for n in names if n != ref_label) +
               " = DERIVED cases (modified copies from the demo audit), never the legacy case."])
    hs = list(summ[0].keys())
    write_csv(cmpd / "digitized_vs_runs_summary.csv", hs, [[r[k] for k in hs] for r in summ],
              ["maxabs_X = max |paper - X| over points whose X value lies inside the panel y-limits."])
    residual_figure(pts, summ, [p.name for p in PANELS if p.name.startswith("E1")], cmpd / "digit_residuals_E1.png", names)
    residual_figure(pts, summ, [p.name for p in PANELS if p.name.startswith("E2")], cmpd / "digit_residuals_E2.png", names)

    extra = {}
    if a.evaluator_heat_pipe:
        D = lf.fig_data(wss[ref_label])
        rep, phys = derived_e2c(wss[ref_label], D, fs, Path(a.evaluator_heat_pipe), out / "figures" / "derived_E2c_physical_loss.png")
        extra["heat_loss_reported_MW"] = rep
        extra["heat_loss_physical_MW"] = phys
    info = {"pdf": a.pdf, "pdf_sha256": sha256_file(a.pdf), "crop_boxes_pt": CROPS_PT,
            "workspaces": {k: {"path": str(w.path), "sha256": w.sha256} for k, w in wss.items()},
            "panels": [{"name": p.name, "page": p.page, "axes_rect_pt": p.rect, "xlim": p.xlim, "ylim": p.ylim,
                        "ylim_source": p.ylim_source} for p in PANELS],
            "summary": summ, **extra}
    write_text(cmpd / "comparison_info.json", json.dumps(info, indent=1, default=str))
    print(json.dumps({r["panel"] + ":" + r["series"]: (r["best_match"], r[f"maxabs_{ref_label}"]) for r in summ}, indent=0))


if __name__ == "__main__":
    main()
