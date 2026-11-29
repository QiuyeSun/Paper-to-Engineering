# Legacy IES-134 outputs in the paper's figure and table format: run determinism and timing

Date: 2026-10-25. Scope: Readme Stage-1 step 3, "output results in the target paper's chart/table format".
Every number is read from the R1 workspace. Nothing is solved again, apart from the four labelled
derived-case probes in §5.4. The run's determinism and timing are also characterised.

Evidence classes: [F] file (path:line or PDF page), [U] user statement, [P] paper claim or paper content,
[S] static inference, [R] our run result (run directory given), [W] web source.
R1 is the run of the unmodified legacy Demo. **All other workspaces named here (V0x, P1–P4) are derived
cases, i.e. modified copies.** None of them is the legacy case. When R1 agrees with the paper, that is
same-implementation agreement, not independent truth.

---

## 中文摘要

1. **Stage-1 第 3 步已完成。** 从 R1 工作区（`legacy_ws.mat`，sha256 `c6d363f4…`）重画了 MAIN.m 的 12 张图，并按论文版式拼成图 E1(a–d) 和图 E2(a–d)。重画严格按 MAIN.m L648–964 的语义：L694 删行表、10 列自动扩展、分正负的堆叠柱、e/g/h/c_text 标签、各轴的显式 ylim。表 E1 的 38 项与论文第 32 页逐项一致，38/38 [R]。另外导出了 8 张全精度 CSV，带全局 N 标号；`results_manifest.json` 记录哈希、运行 ID、环境，并列出已知有错的量。
2. **论文图 E1/E2 是矢量图，已逐点读回数值。** 用 PyMuPDF 取出 PDF 第 32–33 页的矢量路径：每个散点、每根柱都还原成数据值，坐标标定误差 <5e-4 个刻度单位 [P+R]。结论如下：
   - 热网面板 E1(c)/E2(c) 与 R1 在 PDF 坐标精度内完全一致（≤1.1e-4 ℃、≤0.005 t/h、热损 ≤1.2e-6 MW）。
   - 论文**冷网温度图 E1(d) 不是 abc=1 算的**，而是用 `Cdata.m` 初始冷负荷分布算的：N2/N84 供水温度 6.900/6.892 ℃，R1 为 6.987/6.986 ℃；初始冷分布的派生算例与论文的差 ≤3e-6 ℃。可是同一篇论文的**冷网管流图 E2(d) 与 abc=1（R1）一致**，差 ≤0.01 t/h；初始冷分布的算例在这张图上差 271 t/h。**图 E1(d) 和图 E2(d) 出自两次不同的计算。**
   - 电网面板 E1(a)/E2(a) 与 R1 的差：N132/N133 电压 ±0.0035 p.u.，E20 有功 0.24 MW，无功最大 0.29 Mvar。派生探针 P2 与论文的差：电压 ≤5e-6 p.u.，有功 ≤1.1e-3 MW，无功 ≤6.4e-4 Mvar。P2 的改动是：初始 Q 表（18.271）、初始冷表、初始 WT 表，再把 E108/E109 上游按配置改为 N20→N132、N21→N133。P2 还复现了论文 §5.1 的 18/20 个打印量，包括 DS_Q 19.6364、CCHP Q −5.701、WT1 母线 Q 5.82。剩下两项里，DS_P 论文印 8.9276，P2 为 8.5276；按论文自己图 E2(a) 的潮流反推，N1 注入为 8.5295 MW。**8.9276 很可能是 8.5276 的笔误（第一位小数 5→9）**，这也解释了 DI-06 的 0.393 MW 有功不平衡 [S]。
   - 气网：E1(b) 只有 N64 一个节点低 0.086 kPa，所有算例都解释不了；E2(b) 的差 ≤0.14 m³/h。
3. **重画沿用了已知错误的量，必须标注。** 图 E2(c) 灰柱"管道热损"是 MAIN.m L624 的错误公式（DI-09），合计 1.2421 MW，等于论文印的 1.242；物理值是 0.94594 MW。图 E2(d) 粉柱是去掉符号的冷增益（DI-10）。图 8 的 HS1 少算 0.0177 MW（DI-11）。Q 用的是 18.140（timeloadQ），论文印 18.271（DI-04）。WT1/CCHP 变量名互换（DI-07），但这两个变量不进图。
4. **确定性。** 共比较 19 个工作区：compute-host 12 个，gpu-host 7 个，含 R1 和审计的 V00；跨两个运行器版本，分默认线程和单线程两种设置。**同一台机器、同一 BLAS 线程设置下，239 个数值变量逐位一致。** 换机器（OpenBLAS SkylakeX 内核对 Haswell 内核），或在 compute-host 上把多线程改为单线程，结果只在舍入层面不同：最大 4.3e-9 m³/h，相对 1.2e-12。电网和冷网的结果与线程数无关，气网和热网的结果与线程数有关。迭代次数（18/19/23，潮流 3 次）以及 §5.1 的 16 个打印量在所有运行中完全相同。跨机器时，MATPOWER 打印表里有一位数字翻转：E79 的 Qt 真值为 −0.355±1.5e-13，打印成 −0.36 或 −0.35。
5. **耗时。** Octave 启动 0.065 s（加载 MATPOWER 路径后 0.077 s）。MAIN 数值段：compute-host 14.13±0.05 s（OpenBLAS 多线程，CPU 274%），单线程 13.45 s；gpu-host 10.4–10.5 s，单线程 10.02 s。MAIN 以外的开销（启动、保存）只有 0.10–0.15 s。runpf 只占 0.09–0.125 s。耗时主要在 MAIN.m 的解释型循环和 `inv`（59 次调用）。批量运行建议设 `OPENBLAS_NUM_THREADS=1`：单线程更快，而且能多进程并行。

---

## 1. Inputs and what was used

| item | value |
|---|---|
| workspace | `experiments/R1_abc1_octave/legacy_ws.mat`, sha256 `c6d363f4a9c9d54ba36d539573ac5a9f7c67a003e63b8c9716de7b4ded0d4a50`. Produced on compute-host by runner sha256 `c3a9af44…` with Octave 10.3.0 and MATPOWER 8.1, abc=1. Iterations: cold 18, heat 19, gas 23, runpf 3 [R R1_abc1_octave/RUN_NOTE.md] |
| legacy code | `Demo/多能流计算/*.m` (MAIN.m sha256 `feee9a28…`). The plotting block is MAIN.m L648–964, figures 1–12. The label functions are `e_text.m`, `g_text.m`, `h_text.m` and `c_text.m` [F] |
| paper | `planning/round2_2026-10-25/2026_IES134_system.pdf`, sha256 `d5945483…07c9`. Table E1, Fig. E1 and Fig. E2 are on PDF p.32–33. `pdfimages` lists no raster images on these pages, so the figures are vector graphics [F] |
| physical heat loss | `experiments/evaluator/tables/heat_pipe.csv` (evaluator, clean-room): Σ supply+return = 0.94594 MW [R evaluator] |
| derived audit cases | V01_Qinit, V02_Cinit, V03_QCinit, V04_QCWTinit and V06_E108E109_cfg from `compute-host:~/code/ai4r-ies134/runs/demo_audit/<V>/legacy_ws.mat`. They were copied to scratch for the comparison; their sha256 values are in `comparison/comparison_info.json` [R demo_audit] |

The interrupted earlier instance of this task had left the following: two 200-dpi page renders
(`paper_extract/page-3{2,3}.png`), `scripts/run_det.sh`, and repeat runs on both servers
(`runs/legacy_outputs/det/`, 5+2 on compute-host and 3+1 on gpu-host, runner `c3a9af44`). They were kept and are
reused below. A fresh batch was also run with the current runner (`det2/`, runner `1b023e45`, which uses a
per-run context file).

## 2. Code (ROOT/ai4r-ies134/postprocess/)

| file | content |
|---|---|
| `ies134post/workspace.py` | loads the mat file; parses the 12 label blocks (111 E-bus, 111 E-branch, 66 gen/load, 100 G-node, 54 G source/load, 103 G-pipe, 104 H-node, 55 H source/load, 104 H-pipe, 9 C-node, 5 C source/load, 8 C-pipe) |
| `ies134post/legacy_figs.py` | `fig_data()` holds the exact plotted arrays; 12 drawers; `composite()` builds Fig. E1/E2; tick and limit emulation; font fallback |
| `ies134post/exports.py` | network CSVs (`%.17g`), Table E1 and its supplement, manifest helpers |
| `ies134post/paper_digitize.py`, `compare_paper.py` | PDF vector read-back and the comparison against workspaces |
| `ies134post/determinism.py` | flattens every workspace variable (struct fields dotted), computes canonical per-variable sha256 and numeric diffs |
| `scripts/make_legacy_outputs.py`, `compare_with_paper.py`, `determinism_report.py`, `index_outputs.py` | drivers |
| `scripts/dump_pdf_vectors.py` (PyMuPDF, server), `run_det.sh`, `startup_timing.sh`, `profile_legacy.m`, `run_paper_case_probes.sh` | server-side helpers |
| `tests/test_postprocess.py` | 24 tests, all pass (`outputs/pytest.log`) [R] |

### 2.1 MAIN.m semantics replicated [F MAIN.m L648–964]

- **Fig 1 / E1(a).** Voltage scatter in the top axes [0.1 0.5 0.8 0.4]: ylim [0.95 1.02], ticks at 1:5:111, labels removed, box off. Angle scatter in the bottom axes [0.1 0.1 0.8 0.4]: ylim [−2 6], labels `Ebus_num_text(1:5:end)`.
- **Fig 2.** `Gen_load_MW_E=zeros(111,8)` grows to 10 columns when columns 9 and 10 are assigned (L690–691). Load-E is −Pd + EB + EC. The L694 removal list `[2:6,8:18,20:31,33:37,39:42,44:51]` (45 rows) leaves 66 bars: N1, N7, N19, N33, N40, N47 and buses 52–111. These equal `GEN_load_num_tex` (test). Nine stacked series feed the legend. The Mvar panel has 4 series, and its 'WT1' bar is bus N19, i.e. WT1+ES7 (DI-08).
- **Fig 3 / E2(a).** From/to injections are stacked at x = 1:3:333 with width 0.332·3. Loss is on yyaxis right at 2:3:333, ylim ±0.3 MW and ±0.5 Mvar. Ticks are at 1.5:12:333 with labels `Ebranch_num_text(1:4:end)` (28 labels).
- **Fig 4 / E1(b).** ylim [270 325], ticks at 1:3:100. MAIN places the title at data position [50.5 218], below the axes. The title is kept in `legacy_fig04.png` and dropped in the composite, as in the paper.
- **Fig 5.** 54×5 matrix: GS (N62, N54), P2G-G (N134), CCHP-G (N64), GB-G at rows [32 41 9] (DI-12 permutation, zero at abc=1), and Load-G. ylim ±200, so GS1 3925 and CCHP 3555 are clipped, as in MATLAB.
- **Fig 6 / E2(b).** Bars of width 0.7 in 'g', ticks at 1:4:103.
- **Fig 7 / E1(c).** Ts in 'r' with ylim [117 121]; Tr in 'm' with ylim [68.6 70.6]; ticks at 1:4:104.
- **Fig 8.** 55×6 matrix: HS (N62 = HS1, N58 = HS2), CCHP-H (N64), EB/GB/TS rows, and Load-H.
- **Fig 9 / E2(c).** Flow in 'r' at 1:3:312 with ylim [−20 520]; "heat loss" in 'm' at 2:3:312 with ylim [−0.0051 0.1326] (= `Q_loss_H`, DI-09).
- **Fig 10 / E1(d).** Ts with ylim [6.86 7.02] and Tr with ylim [11.97 12.01]. Labels are `Cnode_text`.
- **Fig 11.** 5×3 matrix, width 0.2.
- **Fig 12 / E2(d).** Flow at 1:3:24 and "loss" at 2:3:24, both on automatic limits.

### 2.2 Rendering decisions that MAIN.m does not fix [S], and how they were checked

| decision | basis |
|---|---|
| Stacked bars stack positive and negative parts separately from 0 | In the PDF vectors every "to" bar of E2(a) starts on the baseline (offset ≤0.0014 pt), not on top of the "from" bar [P+R] |
| Automatic y-limits: smallest 1-2-5 step with ≤11 ticks (full-height axes) or ≤5 ticks (half-height axes) | Reproduces all 5 automatic axes of the paper: E2(a) ±20 and ±10, E2(b) −1000..4000, E2(d) 0..1200 and 0..0.02 (test) |
| Tick spacing inside fixed limits: smallest step with ≤12 or ≤7 ticks | Matches 15 of the paper's 16 y-axes. The exception is the E2(a) Mvar-loss axis: the paper uses 0.5, the rule gives 0.2 |
| Marker size = 0.87 % of axes width (×1.25) | The paper's markers are 1.697 pt on a 195.5 pt axes. The published figures were exported from an enlarged (~1900 px) window, so MAIN's absolute `SizeData=100` is not proportional [P] |
| Colours | `legacy_figNN.png` uses MAIN.m colour specs and MATLAB's default ColorOrder. The composites and `redraw_E*.png` use the paper palette measured from the PDF vectors |
| Fonts | Times New Roman + Songti SC locally (Song typeface as in MAIN's `\fontname{宋体}`). Priority list: Noto Serif CJK SC → Source Han Serif → Songti → SimSun → Noto Sans CJK → Source Han Sans → Heiti. Without a CJK font the labels switch to English (`--english`, tested) |

## 3. Outputs (all under `experiments/outputs/`, 7.3 MB)

| path | content |
|---|---|
| `figures/legacy_fig01.png … legacy_fig12.png` | MAIN figures 1–12 in MAIN.m colours |
| `figures/figE1_redraw.png`, `figE2_redraw.png` | paper Fig. E1(a–d) and Fig. E2(a–d) layout in the paper palette |
| `figures/redraw_E1a … E2d.png` | single sub-panels used for the side-by-side panels |
| `figures/derived_E2c_physical_loss.png` | **DERIVED** post-processing: legacy (faulty) vs physical heat-pipe loss |
| `tables/table_E1.csv`, `table_E1.md`, `table_E1_supplement.csv` | Table E1 at full precision, with paper value and match flag; supplement of run outputs quoted in §5.1 |
| `csv/E_bus.csv, E_branch.csv, G_node.csv, G_pipe.csv, H_node.csv, H_pipe.csv, C_node.csv, C_pipe.csv` | full-precision results with global N/E/G/H/C labels; header comments name source arrays and faults |
| `csv/plotted/fig01…fig12_*.csv` | exact arrays each MAIN figure plots (after row removal and stacking assembly) |
| `paper_extract/paper_E1a … E2d.png` (300 dpi), `page-32/33.png` (200 dpi), `vec/*.json.gz` | paper crops and PyMuPDF vector and text dumps |
| `comparison/cmp_E1a … cmp_E2d.png`, `cmp_E1_sheet.png`, `cmp_E2_sheet.png` | side-by-side panels: paper vs redraw |
| `comparison/digitized_vs_runs_points.csv`, `digitized_vs_runs_summary.csv`, `digit_residuals_E1/E2.png`, `comparison_info.json` | paper values read back from the vectors vs R1 and derived cases |
| `derived_probes/P1…P4/` | **DERIVED** probe workspaces, MOD_NOTE diffs, log tails, `run_paper_case_probes.sh` |
| `determinism/run_table.csv`, `hash_classes_key_results.csv`, `class_diffs_key_results.csv`, `determinism_summary.json`, `profile_top_efts.csv`, `env/` | determinism and timing |
| `results_manifest.json` | hashes of every output file, run ID, environment, code hashes, known-faulty quantities, server directories |

## 4. Table E1 [R vs P p.32]

All **38/38** set points equal the printed values at the paper's printed precision (`tables/table_E1.md`):

- WT1–5: 26.196, 0.438, 0.409, 0.537, 1.033, printed as 26.20, 0.44, 0.41, 0.54, 1.03.
- PV1–15: as printed.
- CCHP: 10 MW heat.
- P2G: 3 MW electric.
- EB, GB, EC: 0.
- ES: 1 / 0.5 / 0 / 0 / 0 / 0 / −3.
- TS: 0.

Rows are attributed by bus or node, never by the swapped MAIN variable names (DI-07). The supplement lists the §5.1 quantities with their sources. In R1, DS P/Q = 8.5346 / 19.8504; CCHP P = 14.1773 MW; CCHP Q = −5.6844 Mvar at N64; N19 Q = 5.4576 Mvar (WT1+ES7); P load = 51.857 MW (incl. 3 MW P2G); Q load = 18.140 Mvar; losses = 1.1439 MW / 1.4836 Mvar; reported heat loss = 1.2421 MW (faulty).

## 5. Redraw vs paper

### 5.1 Method of the quantitative check [P+R]

PyMuPDF 2.0 / MuPDF 1.28.5 (pip `--target` on compute-host, not installed into the shared env) dumped 914 drawings on p.32 and
1557 on p.33. Each MATLAB axes appears in the PDF as a white filled rectangle whose extent is
[xlim]×[ylim]. Each marker is a filled Bézier circle, and each bar is a stroked rectangle. Mapping
rectangle → limits gives data values. The limits come from MAIN.m, or for the 5 automatic axes from the
printed tick labels. Checks:

- all 18 series have the expected counts (111/111/100/104/104/9/9 markers; 111×3, 111×3, 103, 104×2 and 8×2 bars);
- marker and bar x-positions land on the MAIN grid within 5e-4 grid units;
- every bar starts on the value-0 baseline within 0.0014 pt.

The effective coordinate precision is about 1.5e-3 pt, inferred from the exactly matching heat panels.
That gives a value resolution of about 2e-6 p.u., 2e-4°, 1e-3 kPa, 1e-4 °C, 0.08 m³/h on the gas bars
(51 m³/h per pt), 0.01 t/h and 2e-6 MW.

### 5.2 Per-panel agreement (max |paper − case| over all points; `comparison/digitized_vs_runs_summary.csv`)

| panel | series | R1 (legacy) | best derived case | interpretation |
|---|---|---|---|---|
| E1(a) top | V (p.u.) | 3.5e-3 (N132 +0.0035, N133 −0.0035; elsewhere ≤2.6e-4) | P2 5.2e-6 | E108/E109 upstream swapped + initial Q table |
| E1(a) bottom | Va (°) | 0.050 (N132) | P2 0.014 (N64), mean 0.0036 | small residual angle offset unexplained |
| E1(b) | P (kPa) | 0.086 at N64 only; all other nodes ≤7.3e-4 | 0.084 (every case) | N64 pressure unexplained by every case |
| E1(c) | Ts / Tr (°C) | 1.1e-4 / 5.7e-5 | same in all cases | **identical** at PDF precision |
| E1(d) | Ts / Tr (°C) | **0.094 / 0.010** (N84 6.892 vs 6.986, N2 6.900 vs 6.987; Tr N2 11.988 vs 11.999) | V02/V03/V04/P1/P2: 3.0e-6 / 8.5e-7 | **paper drawn with the Cdata initial cold allocation** |
| E2(a) top | P_from / P_to (MW) | 0.244 (E20: 3.905 vs 4.149) | P2 1.1e-3 | E108/E109 per config |
| E2(a) top | P loss (MW) | 1.5e-3 | P2 1.1e-5 | — |
| E2(a) bottom | Q_from / Q_to (Mvar) | 0.29 (E60), 0.16 (E18, E98), 0.15 (E1, E43) | P2 6.4e-4 | Q table 18.271 (initial) vs 18.140 |
| E2(a) bottom | Q loss (Mvar) | 1.4e-3 | P2 3.5e-5 | — |
| E2(b) | gas flow (m³/h) | 0.14 (G103: 3555.12 vs 3554.98) | initial-cold cases 0.066 (loop pipes G6/G33/G28/G99) | CCHP gas of the initial-cold case; loop pipes within the gas stopping tolerance |
| E2(c) | flow (t/h) / "loss" (MW) | 4.7e-3 / 1.2e-6 | same | **identical**; grey bars = faulty DI-09 values |
| E2(d) | flow (t/h) / "loss" (MW) | **9.7e-3 / 1.8e-7** | initial-cold cases: 271 / 5.4e-3 | **paper drawn with abc=1 cold loads (= R1)** |

**Internal inconsistency of the paper [P+R+S]:**

- Fig. E1(d) (cold temperatures) comes from the initial cold allocation 0.23/1.99/2.78/2.98 MW.
- Fig. E2(d) (cold pipe flows and "loss") comes from the abc=1 cold row 1.803/1.739/1.530/2.907 MW. For example, C1 and C5 carry 309.28 t/h in the paper, as in R1; the initial allocation gives 38.72 t/h.
- The electric panels E1(a)/E2(a) and the gas panel E2(b) fit the initial-cold cases better: P2 vs P4 on P loss 1.1e-5 vs 3.8e-5; G103 3555.12 is closer to 3555.16 than to 3554.98.
- So the published appendix mixes at least two runs.
- The audit already showed (DI-05) that the paper's *text* (Ts_cold min 6.89, CCHP cold 7.934) follows the initial allocation. This check adds that one appendix figure does not.

### 5.3 Visible differences of the redraw from the published figure

The panels are in `comparison/cmp_*.png`.

Data differences, because R1 is the Demo as shipped at abc=1:

1. **E1(a):** N132/N133 voltages swapped by ±0.0035 p.u. (E108/E109 upstream; DI-02). All other buses are within 2.6e-4 p.u., which is not visible at plot scale.
2. **E2(a):** E20 P bar 0.24 MW longer. Mvar bars differ by up to 0.29 Mvar, visible on E1, E18, E43, E60 and E98. Cause: Q 18.140 (`timeloadQ` row 1, MAIN L438) vs the paper's 18.271 (DI-04).
3. **E1(d):** the two low points of the paper (N2 6.90 °C, N84 6.89 °C) sit at about 6.99 °C in the redraw. The Tr profile differs at N2 (11.988 vs 11.999).
4. **E1(b), E2(b), E1(c), E2(c), E2(d):** no difference visible at plot scale. E1(b) N64 is 0.086 kPa lower in the paper (0.16 pt).

Styling differences, introduced by hand edits in the published figure:

5. **Colours.** E1(d) top/bottom use light blue (0.302, 0.745, 0.933) and cyan (0.059, 1, 1); MAIN gives default blue for both. E2(a) "to" bars are light blue, in two different shades in the two panels, and loss is yellow. E2(c) loss bars are grey 0.8; MAIN uses 'm' magenta. E2(d) is cyan/pink; MAIN uses default blue/orange. The composites follow the paper; `legacy_fig09/12` follow MAIN.
6. **Panel gaps.** The paper's two-panel figures have 1.5–4.5 pt gaps between the axes. MAIN.m positions [0.1 0.5 0.8 0.4]/[0.1 0.1 0.8 0.4] make the axes touch, so the junction tick labels overlap in the redraw, e.g. "−20"/"10" in E2(a).
7. **Title.** The fig 4 title is absent in the paper and kept only in `legacy_fig04.png`.
8. **Marker size, fonts and legend box sizes** differ slightly. The E2(a) Mvar-loss axis ticks every 0.2 instead of 0.5.

Not plotted, and therefore not a figure difference:

- the **WT1/CCHP summary-variable swap** (MAIN L565–568, DI-07);
- the fig 2 Mvar 'WT1' bar, which is N19 = WT1+ES7 (DI-08) and is not in the paper appendix.

### 5.4 Derived-case probes: which inputs reproduce the paper's electric panels [R compute-host:runs/legacy_outputs/probes]

These are four **modified copies, never the legacy case**. Each diff is in `derived_probes/<P>/MOD_NOTE.txt`.
Mods: Q = MAIN L438 off (Edata initial Q 18.271); C = MAIN L18 off (Cdata initial cold); WT = MAIN L435 off
(WT table 26.20/0.44/0.41/0.54/1.03); E108 = Edata L267–268 from-buses 21→20 and 20→21 (E108 N20→N132,
E109 N21→N133, as in the configuration workbook and Table B1).

| probe | mods | E1(a) V | E2(a) P | E2(a) Q | E1(d) | E2(d) | §5.1 printed matches |
|---|---|---|---|---|---|---|---|
| P1_QC_E108cfg | Q C E108 | 8.9e-6 | 5.5e-3 | 3.6e-3 | ✓ | ✗ | 16/20 |
| **P2_QCWT_E108cfg** | Q C WT E108 | **5.2e-6** | **1.1e-3** | **6.4e-4** | ✓ | ✗ | **18/20** |
| P3_Q_E108cfg | Q E108 | 8.9e-6 | 5.8e-3 | 3.8e-3 | ✗ | ✓ | 12/20 |
| P4_QWT_E108cfg | Q WT E108 | 5.3e-6 | 1.8e-3 | 8.8e-4 | ✗ | ✓ | — |
| R1 (legacy) | none | 3.5e-3 | 0.24 | 0.29 | ✗ | ✓ | 10/20 |

P2 vs the paper's printed values [P p.9–10]:

- DS_Q 19.63636 (paper 19.6364), CCHP Q −5.7010 (−5.701), N19 Q 5.820 (5.82), CCHP P 14.1780 (14.178), CCHP gas 3555.16 (3555.2), CCHP cold 7.9336 (7.934), Ts_cold min 6.892 (6.89), P loss 1.1446 (1.145). This resolves the "WT1/CCHP Q split not reproducible" item of DI-06.
- The remaining two misses are HS1, 19.50653 vs 19.506 (a half-unit rounding), and **DS_P, 8.52762 vs the printed 8.9276**.
- The slack injection implied by the paper's own Fig. E2(a) is 8.5295 MW (Σ flows at N1 from the digitized bars).
- The printed 8.9276 and P2's 8.5276 differ in one digit only. **The printed 8.9276 is very likely a misprint of 8.5276 [S].** With 8.5276 the paper's P balance closes to −0.007 MW (rounding), instead of the +0.393 MW imbalance noted in DI-06.

The residual angle offsets (≤0.014°, largest at N64) and the N64 gas pressure (−0.086 kPa) stay
unexplained. These probes are evidence about the paper's provenance only. They do not define the IES134
baseline case, which is the user's decision (cf. DI-02 "decision needed").

### 5.5 Known-faulty plotted quantities (reproduced as legacy-computed; flagged in `results_manifest.json`)

| quantity | where | issue | numbers |
|---|---|---|---|
| heat-pipe "热损" | fig 9 right axis = paper E2(c) grey bars; `H_pipe.csv:Q_loss_legacy_MW_FAULTY` | DI-09: MAIN L624 counts \|ΔTs\| twice, omits ΔTr, uses mixed node temperatures | Σ 1.24210 MW = paper "1.242 MW / 3.144 %"; physical **0.94594 MW** (supply 0.59125 + return 0.35469), 2.39 % [R evaluator]. 102 of 104 pipes are overstated (H51 0.0997 vs 0.0360; H14 0.0479 vs 0.0053). 2 are understated (H104 0 vs 0.0282; H8 0.0021 vs 0.0101). The paper's grey bars equal the faulty values to 1.2e-6 MW. See `figures/derived_E2c_physical_loss.png` (DERIVED) |
| cold-pipe "热损" | fig 12 right axis = paper E2(d) pink bars; `C_pipe.csv` | DI-10: an ambient cold gain with the sign removed | Σ 0.046401 MW |
| HS1 bar | fig 8 'HS' at N62; `H_node.csv` | DI-11: omits the H104 supply loss | 19.5065 vs physical 19.5242 MW |
| GB bars | fig 5 / fig 8 | DI-12/13: permuted rows, GB gas not solved | latent, GB = 0 |
| Q loads | fig 2 bottom, fig 3 bottom | DI-04 case identity | 18.140 vs 18.271 Mvar |
| cold values | fig 10–12 | DI-05 case identity | R1 uses the abc=1 row; paper E1(d) uses the initial allocation |

## 6. Determinism and timing

### 6.1 Runs [R]

| group | host / BLAS | runner | runs | directory |
|---|---|---|---|---|
| efts_default | compute-host, i7-11700K, OpenBLAS 0.3.34 SkylakeX kernel, default threads | c3a9af44 (5 runs) + 1b023e45 (3 runs) | 8 | `compute-host:~/code/ai4r-ies134/runs/legacy_outputs/det/efts_{1..5}`, `det2/efts_v2_{1..3}` |
| efts_1thread | same, `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1` | c3a9af44 | 2 | `det/efts_st_{1,2}` |
| k4080_default | gpu-host, i9-14900KF, OpenBLAS 0.3.34 Haswell kernel | c3a9af44 (3) + 1b023e45 (3) | 6 | `gpu-host:~/code/ai4r-ies134/runs/legacy_outputs/det/k4080_{1..3}`, `det2/k4080_v2_{1..3}` |
| k4080_1thread | same, single thread | c3a9af44 | 1 | `det/k4080_st_1` |
| references | compute-host: R1 (06:47) and audit V00 (07:03) | c3a9af44 / audit runner | 2 | `R1_abc1_octave/`, `runs/demo_audit/V00_legacy_abc1` |

Every run used its own scratch copy of `demo_mef` and its own TMPDIR, and ran sequentially. The legacy
file sha256 values were identical on both hosts (`determinism/env/legacy_sha256_*.txt`). All exits were 0.

### 6.2 Bitwise identity [R]

The comparison flattens 248 workspace variables, with struct fields dotted. Nine of them are run-specific
and excluded: `t0` (tic stamp), `legacy_wall_s`, `E_results.et`, `ctx_out_mat`, `out_mat`, `demo_dir`,
`ctx_file`, `mp` (install path) and `abc_override` (runner argument). That leaves 239 variables, compared
by canonical sha256 of dtype, shape and bytes:

- **Within each (machine × BLAS-thread) class all 239 variables are bitwise identical.** The efts_default class holds 10 workspaces, including R1, V00 and both runner versions; efts_1thread holds 2 and k4080_default holds 6. k4080_1thread is a single run.
- **160 variables are identical across all 19 workspaces.** These include DS_P/Q, CCHP_G, Iter_C/H/G (18/19/23) and I_ERROR_G.
- **79 variables differ between classes, at round-off level only:**
  - 36 electric and cold variables differ between machines only and are thread-invariant. Examples: Results_E_bus max 1.7e-13, Results_E_branch 2.8e-12, Results_C_pipe 9.1e-13, CCHP_E 1.8e-15.
  - 43 gas and heat variables also depend on the thread count. Examples: Results_G_pipe max 4.3e-9 m³/h (relative 1.2e-12), Results_H_pipe 1.2e-10, HS1 5.9e-12 MW, GS1 7e-11 m³/h.
- **All 16 printed §5.1 quantities are identical across all 19 runs at printed precision.**
- **Logs.** The text is identical within a machine (any thread setting). Across machines exactly one MATPOWER printout digit differs: branch 79 Qt is −0.35500000000015 on compute-host and −0.35499999999989 on gpu-host, printed as −0.36 and −0.35. This is a rounding tie, so printed tables must not serve as a bitwise reproducibility criterion.
- `.mat` file bytes differ in every run, because the files are compressed and carry paths and timestamps. File hashes are therefore not a determinism criterion; the per-variable canonical hashes are.

### 6.3 Wall-time split [R]

| group | process wall (s) | MAIN numerical section (s) | outside MAIN (s) | user CPU (s) | CPU % | runpf `et` (s) |
|---|---|---|---|---|---|---|
| efts_default (n=8) | 14.28 ± 0.05 | 14.13 ± 0.05 | 0.146 | 38.9 | 274 | 0.125 |
| efts_1thread (n=2) | 13.55 | 13.45 | 0.103 | 13.4 | 100 | 0.125 |
| k4080_default (n=6) | 10.60 ± 0.13 | 10.48 ± 0.13 | 0.125 | 66.6 | 630 | 0.09 |
| k4080_1thread (n=1) | 10.12 | 10.02 | 0.100 | 10.0 | 99 | 0.09 |

- **Octave start-up.** A bare `octave --no-gui --norc --eval '1;'` takes **0.065 s** (median of 5) on both hosts. Adding the MATPOWER addpath and `mpver` makes it **0.077 s**. "Outside MAIN" (0.10–0.15 s) is start-up plus addpath plus workspace sanitise/save; the MAIN numerical section is **≥99 %** of the wall time.
- **Profile** (`determinism/profile_top_efts.csv`, Octave profiler, which inflates times to 18.5 s):
  - `inv`: 4.29 s over 59 calls;
  - `ismember`: 1.89 s over 30,867 calls;
  - element-wise `==`: 0.83 s over 11.9 M calls;
  - the rest is self-time of the interpreted MAIN.m loops;
  - `runpf` is 0.02–0.12 s.
- **Threading.** Multi-threaded OpenBLAS burns 2.7–6.3 cores and is still slower than one thread. For batch or parallel use, `OPENBLAS_NUM_THREADS=1` is recommended: 16 or 32 concurrent runs then fit on the hosts. Note that results are bitwise reproducible only within a fixed (machine, thread-setting) class.
- Run-to-run spread is 0.05 s (compute-host) and 0.13 s (gpu-host), at load averages 0.1–3.0.

## 7. Server-side artefacts (bulky outputs stay on the servers)

- `compute-host:~/code/ai4r-ies134/runs/legacy_outputs/`:
  - `det/`, `det2/` (repeat runs with full workspaces, logs and `time -v`);
  - `probes/P1–P4/`;
  - `profile/`;
  - `vec/` (uncompressed PyMuPDF dumps);
  - `paper_pdf/` (a copy of the paper PDF, same sha256);
  - `pylib/` (PyMuPDF target install);
  - the scripts.
- `gpu-host:~/code/ai4r-ies134/runs/legacy_outputs/det/`, `det2/`.
- The legacy runner on both servers (`~/code/ai4r-ies134/legacy/run_legacy_demo.m`) now has sha256 `1b023e45…`. It was changed by another agent at 07:43; the change concerns the context file only. Workspaces from runners `c3a9af44` and `1b023e45` are bitwise identical in all compared variables.

## 8. Reproduce

```
cd <ROOT>
python3 ai4r-ies134/postprocess/scripts/make_legacy_outputs.py --ws design_claude_2026-10-25/experiments/R1_abc1_octave/legacy_ws.mat \
   --demo Demo/多能流计算 --out design_claude_2026-10-25/experiments/outputs --run-note design_claude_2026-10-25/experiments/R1_abc1_octave/RUN_NOTE.md
python3 ai4r-ies134/postprocess/scripts/compare_with_paper.py --pdf planning/round2_2026-10-25/2026_IES134_system.pdf \
   --vec design_claude_2026-10-25/experiments/outputs/paper_extract/vec --figs design_claude_2026-10-25/experiments/outputs/figures \
   --out design_claude_2026-10-25/experiments/outputs --ws R1=<R1 ws> --demo Demo/多能流计算 --variant <name>=<ws> ... \
   --evaluator-heat-pipe design_claude_2026-10-25/experiments/evaluator/tables/heat_pipe.csv
# servers: run_det.sh <run_root> <n> <label>; startup_timing.sh <json> 5; run_paper_case_probes.sh <root> [P1 P2 P3 P4]
python3 ai4r-ies134/postprocess/scripts/determinism_report.py --out .../determinism --ref R1=... --group <name>=<dir,dir,...> ...
python3 ai4r-ies134/postprocess/scripts/index_outputs.py --out design_claude_2026-10-25/experiments/outputs
```

## 9. Open points

1. **Which case is "the paper case".** The paper's appendix mixes runs: E1(d) uses the initial cold allocation, E2(d) uses abc=1. The electric panels need four input changes (P2). This should be recorded in the case registry as three objects: the Demo abc=1 case (R1), the paper-figure case (≈P2 for E/G/H and E1(d)), and the paper's E2(d) run (abc=1 cold). Fixing the IES134 baseline is the user's call (E108/E109 is DI-02 "decision needed").
2. **DS_P misprint.** The 8.9276 → 8.5276 reading is an inference [S]. It is strongly supported by the paper's own Fig. E2(a) and by the P balance, but not confirmed by the authors.
3. **Unexplained residuals.** The N64 gas pressure (−0.086 kPa in every case) and the Va offsets (≤0.014°) remain. They may come from another unstated input difference, or from a different iteration stop in the authors' MATLAB run. Not pursued.
4. **Emulated details.** Tick and limit choices and colour handling under `yyaxis` emulate MATLAB [S] and were calibrated on the paper. The Octave runner cannot draw the original MATLAB figures, because Octave lacks `yyaxis`, so a true MATLAB rendering was not available as reference.
5. **Single-thread repeats on gpu-host.** Only one run was made. Its class identity rests on n=1. The compute-host single-thread class has n=2.
