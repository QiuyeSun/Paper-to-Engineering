# ies134post: legacy IES-134 outputs in the paper's figure/table format

Readme Stage-1 step 3. Takes the sanitized Octave workspace that `run_legacy_demo.m` saves. It redraws
MAIN.m figures 1-12 and the paper's Fig. E1/E2 and Table E1, and exports full-precision CSVs with global
N-labels. It also checks the redraw against the published PDF and measures run determinism. Nothing is
solved again: every number comes from the workspace.

| file | role |
|---|---|
| `ies134post/workspace.py` | load `legacy_ws.mat`; parse the N/E/G/H/C label blocks of `e_text.m`…`c_text.m` |
| `ies134post/legacy_figs.py` | `fig_data()` builds the plotted arrays exactly as MAIN.m L648-964 (index list L694, stacking, label slices); drawers for figs 1-12; `composite()` for Fig. E1/E2 |
| `ies134post/exports.py` | E/G/H/C node and branch CSVs (`%.17g`), Table E1 (+ supplement), manifest helpers |
| `ies134post/paper_digitize.py` | reads plotted values back from the PDF vector paths (axes rectangle → data map) |
| `ies134post/compare_paper.py` | digitized paper values vs workspaces (R1 and derived cases) |
| `ies134post/determinism.py` | per-variable canonical hashes, numeric diffs, `/usr/bin/time -v` parsing |
| `scripts/make_legacy_outputs.py` | figures + tables + CSVs + `results_manifest.json` |
| `scripts/compare_with_paper.py` | 300-dpi crops, side-by-side panels, digitized comparison, derived E2(c) panel |
| `scripts/dump_pdf_vectors.py` | PyMuPDF dump of drawings/text (run on a server; PyMuPDF is not installed locally) |
| `scripts/run_det.sh`, `startup_timing.sh`, `profile_legacy.m` | repeat runs, start-up cost, Octave profiler (servers) |
| `scripts/run_paper_case_probes.sh` | DERIVED-case probes P1-P4 (modified copies, never the legacy case) |
| `scripts/determinism_report.py` | timing table, hash classes, cross-class diffs |
| `tests/test_postprocess.py` | semantics, tick rules, Table E1, CSV round trip, digitizer calibration |

Typical use (from the AI_for_Research root):

```
python3 ai4r-ies134/postprocess/scripts/make_legacy_outputs.py --ws <legacy_ws.mat> --demo Demo/多能流计算 --out <OUT> [--english]
python3 ai4r-ies134/postprocess/scripts/compare_with_paper.py --pdf <paper.pdf> --vec <OUT>/paper_extract/vec --figs <OUT>/figures \
        --out <OUT> --ws R1=<legacy_ws.mat> --demo Demo/多能流计算 [--variant NAME=<ws.mat> ...] [--evaluator-heat-pipe heat_pipe.csv]
IES134_WS=<ws> IES134_DEMO=Demo/多能流计算 IES134_VEC=<OUT>/paper_extract/vec python3 -m pytest -q ai4r-ies134/postprocess/tests
```

Fonts: a CJK serif font (Noto Serif CJK SC, Source Han Serif SC, Songti SC, ...) is used when one is
installed, otherwise English labels. `--english` forces English labels.
Known-faulty plotted quantities (DI-09 heat loss, DI-10 cold "loss", DI-11 HS1) are reproduced as the
legacy code computes them and are flagged in `results_manifest.json`.
