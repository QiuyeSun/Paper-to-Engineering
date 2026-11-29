#!/usr/bin/env python3
"""Readme Stage-1 step 3: output the legacy results in the target paper's chart/table format.

Reads a legacy workspace (legacy_ws.mat from run_legacy_demo.m) and writes
  figures/legacy_figNN.png        MAIN.m figures 1-12 (MAIN.m colours)
  figures/figE1_redraw.png        paper Fig. E1 (a-d) layout, paper palette
  figures/figE2_redraw.png        paper Fig. E2 (a-d) layout, paper palette
  figures/redraw_E1a.png ...      each paper sub-panel alone (paper palette), for side-by-side panels
  tables/table_E1.{csv,md}, tables/table_E1_supplement.csv
  csv/{E_bus,E_branch,G_node,G_pipe,H_node,H_pipe,C_node,C_pipe}.csv   full precision, global N-labels
  csv/plotted/figNN_*.csv         exact arrays plotted by each MAIN.m figure
  results_manifest.json           hashes, run id, environment, known-faulty quantities

Usage: make_legacy_outputs.py --ws legacy_ws.mat --demo Demo/多能流计算 --out OUT [--run-note RUN_NOTE.md]
       [--english] [--run-id R1_abc1_octave]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ies134post import __version__  # noqa: E402
from ies134post import exports as ex  # noqa: E402
from ies134post import legacy_figs as lf  # noqa: E402
from ies134post.workspace import load_workspace, sha256_file  # noqa: E402

KNOWN_FAULTY = [
    {"quantity": "heat pipe 'heat loss' (MAIN fig 9 right axis; paper Fig. E2(c) grey bars; H_pipe.csv "
                 "Q_loss_legacy_MW_FAULTY)", "issue": "DI-09", "status": "FAULTY post-processing",
     "detail": "MAIN.m L624 uses (|dTs|+|dTs|)*|m|*cp: supply drop counted twice, return drop omitted, mixed node "
               "temperatures instead of pipe-end temperatures. Sum 1.2421 MW = paper '1.242 MW / 3.144 %'; physical "
               "0.94594 MW (supply 0.59125 + return 0.35469), 2.39 %."},
    {"quantity": "cold pipe 'heat loss' (MAIN fig 12 right axis; paper Fig. E2(d) pink bars; C_pipe.csv)",
     "issue": "DI-10", "status": "sign/semantics",
     "detail": "MAIN.m L644 is an ambient cold gain (-5 degC ambient) with the sign removed; sum 0.046401 MW."},
    {"quantity": "HS1 source (MAIN fig 8 'HS' bar at N62; H_node.csv supply at N62)", "issue": "DI-11",
     "status": "underestimate", "detail": "nodal formula omits the H104 supply-side loss: 19.5065 vs 19.5242 MW."},
    {"quantity": "GB bars (fig 5 'GB-G', fig 8 'GB-H')", "issue": "DI-12/DI-13", "status": "latent (GB=0 at abc=1)",
     "detail": "GB rows assembled at permuted nodes; GB gas not in the gas solve."},
    {"quantity": "variables WT1_P_E/WT1_Q_E/CCHP_P_E/CCHP_Q_E", "issue": "DI-07", "status": "mislabelled, not plotted",
     "detail": "names swapped (gen 2 = CCHP at N64, gen 3 = WT1+ES7 at N19). Plots and exports read buses 19/111."},
    {"quantity": "fig 2 Mvar legend 'WT1' (bus N19)", "issue": "DI-08", "status": "aggregation",
     "detail": "N19 Q is WT1+ES7 together; per-device Q is not attributable."},
    {"quantity": "electric Q loads (fig 2 bottom, fig 3 bottom; E_bus.csv Qd)", "issue": "DI-04",
     "status": "case identity", "detail": "run uses timeloadQ row 1 (18.140 Mvar); paper text prints the Edata initial "
                                          "table (18.271)."},
    {"quantity": "cold network values (fig 10/11/12)", "issue": "DI-05", "status": "case identity",
     "detail": "run uses time_cload row 1 (abc=1 dataset); the paper's Fig. E1(d) was drawn from the Cdata initial "
               "allocation (see comparison), while its Fig. E2(d) matches abc=1."},
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ws", required=True)
    ap.add_argument("--demo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--run-id", default="R1_abc1_octave")
    ap.add_argument("--run-note", default=None)
    ap.add_argument("--english", action="store_true")
    ap.add_argument("--dpi", type=int, default=200)
    a = ap.parse_args()

    out = Path(a.out)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    ws = load_workspace(a.ws, a.demo)
    fs = lf.setup_fonts(force_english=a.english)
    D = lf.fig_data(ws)
    produced = []

    for k in range(1, 13):
        fig = lf.standalone(k, D, fs)
        p = out / "figures" / f"legacy_fig{k:02d}.png"
        fig.savefig(p, dpi=a.dpi, bbox_inches="tight", pad_inches=0.06)
        lf.plt.close(fig)
        produced.append(p)
    for w in ("E1", "E2"):
        fig = lf.composite(w, D, fs, style="paper")
        p = out / "figures" / f"fig{w}_redraw.png"
        fig.savefig(p, dpi=a.dpi, bbox_inches="tight", pad_inches=0.06)
        lf.plt.close(fig)
        produced.append(p)
    # single paper sub-panels in the paper palette (for side-by-side comparisons)
    panel_map = {"E1a": (1, lf.PAPER["E1a"]), "E1b": (4, lf.PAPER["E1b"]), "E1c": (7, lf.PAPER["E1c"]),
                 "E1d": (10, lf.PAPER["E1d"]), "E2a": (3, [lf.PAPER["E2a_top"], lf.PAPER["E2a_bot"]]),
                 "E2b": (6, lf.PAPER["E2b"]), "E2c": (9, lf.PAPER["E2c"]), "E2d": (12, lf.PAPER["E2d"])}
    for name, (k, cols) in panel_map.items():
        fig = lf.plt.figure(figsize=(lf.FIG_W, lf.FIG_H))
        kw = {}
        if k in (3, 9):
            kw["edge"] = "face"
        if k == 4:
            kw["title"] = False
        lf.DRAWERS[k](fig, [0, 0, 1, 1], D[f"f{k}"], fs, cols, **kw)
        lf.finalize_ticks(fig)
        p = out / "figures" / f"redraw_{name}.png"
        fig.savefig(p, dpi=a.dpi, bbox_inches="tight", pad_inches=0.06)
        lf.plt.close(fig)
        produced.append(p)

    csv_files = ex.export_network_csvs(ws, out / "csv")
    plot_files = ex.export_plotted_series(D, out / "csv" / "plotted")
    t = ex.write_table_e1(ws, out / "tables")
    produced += list(csv_files.values()) + list(plot_files.values())
    produced += [t["table_E1.csv"], t["table_E1.md"], t["table_E1_supplement.csv"]]

    demo = Path(a.demo)
    legacy_hashes = {f.name: sha256_file(f) for f in sorted(demo.glob("*.m"))}
    code_dir = HERE.parent
    code_hashes = {str(f.relative_to(code_dir)): sha256_file(f)
                   for f in sorted(list(code_dir.glob("ies134post/*.py")) + list(code_dir.glob("scripts/*")))
                   if f.is_file()}
    run_info = {"run_id": a.run_id, "workspace": str(Path(a.ws).resolve()), "workspace_sha256": ws.sha256,
                "abc": int(ws.scalar("abc")), "octave": ws["legacy_env"].get("octave"),
                "matpower": ws["legacy_env"].get("matpower"), "legacy_wall_s_in_ws": ws.scalar("legacy_wall_s"),
                "workspace_out_path_at_run": ws["ctx_out_mat"], "scratch_dir_at_run": ws["demo_dir"],
                "matpower_path_at_run": ws["mp"],
                "iterations": {"cold": int(ws.scalar("Iter_C")), "heat": int(ws.scalar("Iter_H")),
                               "gas": int(ws.scalar("Iter_G")), "runpf": int(float(__import__("numpy").asarray(ws["E_results"]["iterations"]).ravel()[0]))},
                "evidence_class": "[R] same-implementation run of the unmodified legacy Demo (not independent truth)"}
    if a.run_note:
        rn = Path(a.run_note)
        run_info["run_note"] = str(rn.resolve())
        run_info["run_note_sha256"] = sha256_file(rn)
        runner = rn.parent / "run_legacy_demo.m"
        if runner.exists():
            run_info["runner_sha256"] = sha256_file(runner)
    manifest = {
        "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": {"package": "ies134post", "version": __version__, "code_dir": str(code_dir),
                      "code_sha256": code_hashes},
        "run": run_info,
        "legacy_code": {"demo_dir": str(demo.resolve()), "sha256": legacy_hashes,
                        "plot_semantics_source": "MAIN.m L648-964 (figures 1-12); label functions e_text/g_text/h_text/c_text"},
        "environment": ex.env_info(fs),
        "table_E1_matches": f"{t['n_match']}/{t['n_rows']}",
        "known_faulty_or_case_dependent_quantities": KNOWN_FAULTY,
        "files": [ex.file_entry(p, out) for p in produced],
    }
    ex.write_manifest(out / "results_manifest.json", manifest)
    print(json.dumps({"n_files": len(produced), "table_E1": manifest["table_E1_matches"], "fonts": manifest["environment"]["fonts"]}))


if __name__ == "__main__":
    main()
