<!-- Saved verbatim by the parent session from the subagent's structured return. -->

# CASE-PAPER-5.1 canonical paper-target table and one-rule scoring (critic FC-02, C-01..C-03, O-09, FC-10)

Date: 2026-10-25. Output dir: `design_claude_2026-10-25/experiments/paper_target/`. Code: `ai4r-ies134/ies134/papertarget.py`
(+ `ies134/tests/test_papertarget.py`, 18 tests pass), driver `paper_target/scripts/score_workspaces.py`, server probe script
`paper_target/scripts/run_p2_checks.sh`.
Evidence classes: [F] file:line / PDF page, [U] user, [P] paper, [S] inference, [R] our run (dir), [W] web.
Every workspace other than R1, V00 and abc1..4 is a **derived case (modified copy)**. Agreement between any of them and the paper is
same-implementation agreement, not independent truth. No original file and no other agent's report was modified.

## 中文摘要
1. **统一口径。** 论文 §5.1 正文（PDF p.9–10）共印出 32 个数值 [P]。其中 31 个可计分；损耗率 3.151% 找不到定义，不计分（试了 17 种定义，没有一种得到 3.151%）[R]。这 31 项再分三类：5 个负荷合计、5 个等于设定值的区间端点、21 个潮流结果。分母固定为两档：D31（全部可计分项）和 D21（只算结果项）。表 E1 的 38 项全部是设定值回显，单独列出，不进分母 [P p.32]。
2. **计分规则。** u 为论文所印末位的单位。|Δ|≤0.5u 记 `=`（四舍五入相等）；只有截断后相等记 `=t`；|Δ|≤1u 记 `~`；其余记 `x`。四舍五入和截断的命中数分开统计。
3. **排名第一：P2**（初始 Q 表 + 初始冷负荷表 + 初始 WT 表 + E108/E109 取表 B1/Excel 方向，E107 保持 Demo 的 N79）。D31 上 29 `=`、1 `=t`（HS1）、0 `~`、1 `x`（DS_P）。D21 上 19/1/0/1。图级电气面板误差的几何平均为 R1 的 0.0071 倍。在 27 个 abc=1 系工作区中，能区分输入集的只有 10 项，P2 这 10 项全中。R1 为 20/1/1/9（D31）。P5（P2 再把 E107 改到 N22）掉到 25/1/0/5。
4. **残差。** DS_P 8.527622 若按 8.5276 计就是 `=`（Δ=+0.22u），而且只有 P2 系能做到。“8.9276 是 8.5276 的笔误”仍记为推断 [S]。HS1 19.50653 只能靠截断对上：它超出四舍五入边界 0.027u。P2 的 30 个命中项中，29 项可由四舍五入解释，21 项可由截断解释；其中 9 项只有四舍五入才对得上。由此判断论文用的是四舍五入，HS1 是唯一例外 [S]。图级残差有两处：N64 气压 −0.0845 kPa（只此一个节点，其余 ≤7.3e-4）；电压相角系统性偏移，均值 +0.0036°，最大 0.014°（也在 N64）。图 E2(d) 冷管流来自 abc=1 冷负荷的另一次计算（271 t/h），任何单次运行都解释不了全部附录图。
5. **跨机复核（critic 的开放风险）。** 在 gpu-host 上重跑 P2，单线程和默认线程各一次。31 项状态与 compute-host 原 P2 完全一致，项值最大差 5.9e-9u，电网差 ≤3.3e-13，气网管流差 ≤3.6e-9 m³/h，迭代次数同为 19/19/23 [R]。
6. **FC-10 紧容差。** 把 N01 的容差改动加到 P2 上，两台机器结果一致：N64 气压只移动 3.5e-5 kPa（残差的 1/2400），相角只移动 ≤4.4e-6°（残差的 1/3200），没有任何一项改变状态。N64 和相角残差**不是**停止准则噪声，可按 critic 建议停止追查。紧容差反而让 E2(c) 热损与论文的差从 1.2e-6 增大到 1.6e-5 MW，说明论文用的是默认容差 [R+S]。另外，1e-8 的气网容差已到舍入地板，迭代次数随机器和线程变化（209/1488/143），结果差 ≤3e-7 m³/h。
7. **对旧报告的更正。** evaluator §6 的三个 “yes”（L319、L321、L324）按统一口径分别是 R1 网损 `x`（−1.14u）、CCHP P `~`（−0.73u）、HS1 `=t`。case_identity 的 20=/4~/7x 改为 20/1/1/9。outputs 的 “P2 18/20” 改为 D31 29/1/0/1，HS1 记 `=t`，不算未命中。demo-audit 的 V08 名为 “cfgtopo”，但实际只改了 E107（加 Q、C），E108/E109 未改 [R 工作区 branch 表]。

---

## 1. Canonical target table [P PDF p.9–10]

The printed text was checked directly with `pdftotext -f 9 -l 10` on `planning/round2_2026-10-25/2026_IES134_system.pdf`
(sha256 d5945483…07c9) [P]. It matches `audit/case/case_identity.md` §7.1 (L202–205) and `audit/case/analysis/paper_compare.py`.

Files: `canonical_paper_targets.json` / `.csv` (32 items; kind, decimals, workspace source, notes, evidence) and
`input_echoes.csv` (Table E1, 38 set points, p.32).

| id | quantity | p. | printed | u | kind | R1 | | P2 | | P2 Δ/u |
|---|---|---|---|---|---|---|---|---|---|---|
| T01 | electric P load (excl. 3 MW P2G) | 9 | 48.857 | 1e-3 | input_sum | 48.85700 | = | 48.85700 | = | +0.00 |
| T02 | electric Q load | 9 | 18.271 | 1e-3 | input_sum | 18.14000 | x | 18.27100 | = | 0.00 |
| T03 | gas load (excl. CCHP, P2G) | 9 | 2 538.3 | 1e-1 | input_sum | 2538.300 | = | 2538.300 | = | 0.00 |
| T04 | heat load | 9 | 38.58 | 1e-2 | input_sum | 38.5800 | = | 38.5800 | = | 0.00 |
| T05 | cold load | 9 | 7.98 | 1e-2 | input_sum | 7.9790 | = | 7.9800 | = | 0.00 |
| T06 | V min | 9 | 0.976 | 1e-3 | result | 0.97625 | = | 0.97626 | = | +0.26 |
| T07 | V max | 9 | 1.0 | 1e-1 | setpoint_bound | 1.000 | = | 1.000 | = | 0 |
| T08 | gas pressure min | 9 | 275.6 | 1e-1 | result | 275.616 | = | 275.616 | = | +0.16 |
| T09 | gas pressure max | 9 | 319.8 | 1e-1 | result | 319.803 | = | 319.803 | = | +0.03 |
| T10 | heat Ts min | 9 | 117.39 | 1e-2 | result | 117.3945 | = | 117.3945 | = | +0.45 |
| T11 | heat Ts max | 9 | 120 | 1 | setpoint_bound | 120 | = | 120 | = | 0 |
| T12 | heat Tr min | 9 | 69.06 | 1e-2 | result | 69.0630 | = | 69.0630 | = | +0.30 |
| T13 | heat Tr max | 9 | 70 | 1 | setpoint_bound | 70 | = | 70 | = | 0 |
| T14 | cold Ts min | 10 | 6.89 | 1e-2 | result | 6.9864 | x | 6.8920 | = | +0.20 |
| T15 | cold Ts max | 10 | 7 | 1 | setpoint_bound | 7 | = | 7 | = | 0 |
| T16 | cold Tr min | 10 | 11.98 | 1e-2 | result | 11.9829 | = | 11.9829 | = | +0.29 |
| T17 | cold Tr max | 10 | 12 | 1 | setpoint_bound | 12 | = | 12 | = | 0 |
| T18 | DS P | 10 | 8.927 6 | 1e-4 | result | 8.534595 | x | 8.527622 | x | −3999.78 |
| T19 | DS Q | 10 | 19.636 4 | 1e-4 | result | 19.850416 | x | 19.636359 | = | −0.41 |
| T20 | CCHP P | 10 | 14.178 | 1e-3 | result | 14.17727 | ~ | 14.17797 | = | −0.03 |
| T21 | CCHP absorbed Q (= −gen Q) | 10 | 5.701 | 1e-3 | result | 5.68438 | x | 5.70099 | = | −0.01 |
| T22 | WT1 Q (gen 3 at bus N19 = WT1+ES7) | 10 | 5.82 | 1e-2 | result | 5.4576 | x | 5.8199 | = | −0.01 |
| T23 | P line loss | 10 | 1.145 | 1e-3 | result | 1.14386 | x | 1.14460 | = | −0.40 |
| T24 | Q line loss | 10 | 1.48 | 1e-2 | result | 1.4836 | = | 1.4843 | = | +0.43 |
| T25 | electric loss rate | 10 | 3.151% | 1e-3 | result | — | na | — | na | — |
| T26 | GS1 | 10 | 3 925 | 1 | result | 3924.78 | = | 3924.95 | = | −0.05 |
| T27 | P2G gas | 10 | 168.5 | 1e-1 | result | 168.506 | = | 168.506 | = | +0.06 |
| T28 | CCHP gas | 10 | 3 555.2 | 1e-1 | result | 3554.982 | x | 3555.159 | = | −0.41 |
| T29 | HS1 | 10 | 19.506 | 1e-3 | result | 19.50653 | =t | 19.50653 | =t | +0.53 |
| T30 | heat loss (legacy formula, DI-09) | 10 | 1.242 | 1e-3 | result | 1.24210 | = | 1.24210 | = | +0.10 |
| T31 | heat loss rate | 10 | 3.144% | 1e-3 | result | 3.14395 | = | 3.14395 | = | −0.05 |
| T32 | CCHP cold | 10 | 7.934 | 1e-3 | result | 7.93257 | x | 7.93363 | = | −0.37 |

- **Kinds.** The five setpoint bounds were checked in R1: V max = slack N1; Ts_H max at the source; Tr_H max at a load; Ts_C max = 7 at the source; Tr_C max = 12 at loads [R]. The five input sums are inputs, but T02 and T05 discriminate the Q and cold tables. T27 is a fixed function of the 3 MW P2G set point and has the same value in every workspace.
- **Not scoreable: T25 (3.151%).** None of 17 candidate definitions reproduces it on P2 or R1, and no subset of ≤3 generator outputs falls in the denominator window 36.316–36.359 MW [R]. Definitions tried: loss / Σgen P, / load P, / load P excl P2G, / Σ|P_from|, / (DS+CCHP), / (DS+CCHP+WT1), S_loss / S_gen, S_loss / S_load, (P+Q loss) / (P+Q load), and others. The nearest are S_loss/S_gen at 3.314% and S_loss/S_load at 3.409%.
- **Input echoes (Table E1, 38 items).** All 38 equal the printed values in every abc=1-family workspace. abc2–4 match 18/38. These are set-point echoes, not result checks (critic O-02).
- **Alternate, kept outside every denominator.** DS_P_alt = 8.5276, the [S] misprint reading.

## 2. Rule and denominators

Printed v, last-digit unit u = 10^−d, Δ = x − v, float slack 1e-9·u:
- `=` |Δ| ≤ 0.5u (rounding match);
- `=t` not `=` and trunc_u(x) (toward zero) = v;
- `~` neither and |Δ| ≤ 1u;
- `x` otherwise;
- `na` not scoreable.

Rounding and truncation are also counted independently (`round_ok`, `trunc_ok`, `round_only`, `trunc_only`), because an item can satisfy both.

**Denominators:**
- **D31** = all scoreable text items (31 = 32 − T25).
- **D21** = result items only (D31 minus 5 input sums and 5 setpoint bounds).
- Table E1 is scored separately (/38).

Implementation: `papertarget.classify`, `match_modes` and `summarize`.

## 3. Scores and ranking [R] (`scores.csv`, `item_status_matrix.csv`, `scores_full.json`)

**Ranking key:**
1. D31 matches (`=` + `=t`), descending;
2. D31 `x`, ascending;
3. D31 `=`, descending;
4. figure geometric-mean deviation ratio vs R1 over all 18 digitized series (2 decimals), ascending.

| rank | workspace | mods | D31 = / =t / ~ / x | D21 = / =t / ~ / x | round-ok / trunc-ok (D31) | DS_P vs 8.5276 | fig gm all / elec (R1=1) |
|---|---|---|---|---|---|---|---|
| 1 | P2_QCWT_E108cfg (outputs) | Q C WT E108 | 29 / 1 / 0 / 1 | 19 / 1 / 0 / 1 | 29 / 21 | = | 0.112 / 0.00713 |
| 1 | P2_efts_st, P2_k4080_st, P2_k4080_default (this task) | same | 29 / 1 / 0 / 1 | 19 / 1 / 0 / 1 | 29 / 21 | = | 0.112 / 0.00713 |
| 5 | P2tight_efts_st, P2tight_k4080_st (this task) | + TOL | 29 / 1 / 0 / 1 | 19 / 1 / 0 / 1 | 29 / 22 | = | 0.129 / 0.00711 |
| 7 | P1_QC_E108cfg | Q C E108 | 27 / 1 / 1 / 2 | 17 / 1 / 1 / 2 | 27 / 22 | x | 0.208 / 0.029 |
| 8 | V03_QCinit = var_coldq_static | Q C | 25 / 2 / 0 / 4 | 15 / 2 / 0 / 4 | 25 / 21 | x | 0.903 / 0.786 |
| 8 | V04_QCWTinit = var_allstatic | Q C WT | 25 / 2 / 0 / 4 | 15 / 2 / 0 / 4 | 25 / 22 | x | 0.899 / 0.777 |
| 12 | P5_QCWT_E108cfg_E107N22 (critic) | Q C WT E108 E107 | 25 / 1 / 0 / 5 | 15 / 1 / 0 / 5 | 25 / 20 | x | 1.27 / 1.71 |
| 13 | V08_cfgtopo_QCinit | Q C E107 (no E108) | 24 / 2 / 0 / 5 | 14 / 2 / 0 / 5 | 24 / 20 | x | 1.48 / 2.38 |
| 14 | P4_QWT_E108cfg | Q WT E108 | 24 / 1 / 1 / 5 | 14 / 1 / 1 / 5 | 24 / 19 | x | 0.133 / 0.0106 |
| 15 | V02_Cinit = var_coldstatic | C | 24 / 1 / 0 / 6 | 15 / 1 / 0 / 5 | 24 / 20 | x | 1.00 / 0.996 |
| 17 | P3_Q_E108cfg | Q E108 | 23 / 1 / 2 / 5 | 13 / 1 / 2 / 5 | 23 / 20 | x | 0.213 / 0.0307 |
| 18 | V01_Qinit = var_qstatic | Q | 21 / 2 / 1 / 7 | 11 / 2 / 1 / 7 | 21 / 19 | x | 0.899 / 0.786 |
| 20 | V07_cfg_topology | E107 E108 | 20 / 2 / 1 / 8 | 11 / 2 / 1 / 7 | 20 / 18 | x | 1.23 / 1.58 |
| 21 | V05_E107_N22 | E107 | 20 / 1 / 2 / 8 | 11 / 1 / 2 / 7 | 20 / 17 | x | 1.42 / 2.19 |
| 22 | V06_E108E109_cfg | E108 | 20 / 1 / 1 / 9 | 11 / 1 / 1 / 8 | 20 / 18 | x | 0.536 / 0.246 |
| 23 | R1 = V00_legacy_abc1 = abc1 (legacy) | – | 20 / 1 / 1 / 9 | 11 / 1 / 1 / 8 | 20 / 18 | x | 1 / 1 |
| 26 | N01_tight_tol = R1tight_efts_st | TOL | 20 / 1 / 1 / 9 | 11 / 1 / 1 / 8 | 20 / 19 | x | 1.16 / 1.00 |
| 28 | abc2 (legacy, 14:15) | abc=2 | 10 / 0 / 0 / 21 | 5 / 0 / 0 / 16 | 10 / 10 | x | 43.9 / 16.0 |
| 29 | abc3 (legacy, 14:30) | abc=3 | 9 / 0 / 0 / 22 | 4 / 0 / 0 / 17 | 9 / 8 | x | 58.7 / 12.5 |
| 30 | abc4 (legacy, 14:45) | abc=4 | 8 / 1 / 0 / 22 | 3 / 1 / 0 / 17 | 8 / 9 | x | 105 / 29.5 |

Mods:
- Q = MAIN L438 off (Edata initial Qd, 18.271).
- C = MAIN L18 off (Cdata initial cold 0.23/1.99/2.78/2.98).
- WT = MAIN L435 off (static WT 26.20/0.44/…).
- E108 = Edata L267–268 from-bus 21↔20 (E108 N20→N132, E109 N21→N133).
- E107 = Edata L266 55→22.
- TOL = N01 tolerance change.

Rows joined with "=" are identical at every printed status and figure ratio. The full list of 30 workspaces with paths and sha256 is in `scores.csv`.

- **Discriminating items.** Across the 27 abc=1-family workspaces only 10 items ever change status: load_Q, Ts_C_min, DS_Q, CCHP_P, CCHP_Q, WT1_Q, loss_P, loss_Q, CCHP_G and CCHP_C. DS_P is `x` everywhere; every other item is `=` (HS1 `=t`) everywhere [R]. **P2 is the only input set that hits all 10.**
- **What each P2 ingredient is needed for** [R]:
  - Dropping WT (P1): DS_Q −49.0u, loss_P −0.76u (`~`).
  - Dropping C (P4): Ts_C_min +9.6u, CCHP_G −2.2u, CCHP_C −1.4u, CCHP_P −0.73u (`~`), DS_Q −6.3u.
  - Dropping E108 (V04): DS_Q +42.4u, CCHP_Q −18.7u, WT1_Q −2.2u, loss_Q +0.56u (`=t`).
  - Adding E107→N22 (P5): DS_Q −2797u, WT1_Q +35.7u, CCHP_Q +76.8u, loss_P −2.2u.
  - In P2 every one of the 10 discriminating items is within ±0.43u.
- **V08 label.** V08 is named "cfgtopo" but changes only E107 (+Q, C). Its branch table has E108 from-bus 21, i.e. Demo [R workspace E_results.branch rows 107–108; F audit/demo/experiments/runs/V08_cfgtopo_QCinit/MOD_NOTE.txt].

## 4. Rounding vs truncation [R+S]

- **P2 on D31.** 30 items match. 29 match by rounding and 21 by truncation. 9 match **only** by rounding: DS_Q −0.41u, CCHP_P −0.03u, CCHP_Q −0.01u, WT1_Q −0.01u, loss_P −0.40u, GS1 −0.05u, CCHP_G −0.41u, heat-loss-rate −0.05u, CCHP_C −0.37u. 1 matches **only** by truncation: HS1, +0.527u, i.e. 0.027u beyond the rounding boundary.
- **Inference [S].** The paper rounds. HS1 is the single exception: either a truncated print, or the authors' HS1 is ≥2.7e-5 MW lower. Tight tolerance moves HS1 by only 0.0097u, so the stopping rule does not explain it.
- **Earlier "truncation" examples.** case_identity L241 cites lossQ 1.48516 → 1.48 as truncation. That value is from the Q+C variants (V03/V04/var_coldq_static), where loss_Q is indeed `=t`. P2 gives 1.4843, which rounds.

## 5. Best explanation of the paper and remaining residuals

**Best derived input set.** P2 = initial Q + initial cold + initial (static) WT + E108/E109 per Table B1/Excel, with Demo E107 (N55→N107, i.e. N79) kept [R]. This confirms critic C-01/C-02: a hybrid topology that matches neither the as-received Demo nor the configuration workbook.

Residuals for P2:

| residual | value | status |
|---|---|---|
| DS_P | 8.527622 vs printed 8.9276 (Δ −3999.8u) | `x`. Against 8.5276 it is `=` (Δ +0.22u). Only the P2 family matches 8.5276 at 4 decimals; V04 is +7.3u, P4 +6.4u, P1 +66.6u, R1 +69.9u. The printed value differs from P2's in exactly one digit (5→9 in the first decimal). The outputs report found the N1 injection implied by the paper's Fig. E2(a) to be 8.5295 MW. **Misprint: inference [S], not confirmed by the authors.** |
| HS1 | 19.50653 → 19.506 by truncation only | `=t` (Section 4) |
| loss rate 3.151% | definition unknown | `na` |
| Fig E1(b) N64 gas pressure | paper 281.1328 vs P2 281.2173 kPa (−0.0845) | Isolated: every other node ≤7.3e-4 kPa (resolution 5.7e-5 kPa per 1e-4 pt). Not explained by any input set or by the stopping rule (Section 7) |
| Fig E1(a) angles | max 0.0140° at N64; signed mean +0.0036°, median +0.0032°, all one sign | A systematic offset. Not stopping-rule noise (Section 7). Cause unidentified. The two largest residuals both sit at N64 (CCHP coupling node), which hints at an unstated CCHP-branch difference [S] |
| Fig E2(d) cold pipe flows | 271 t/h off for P2 (C1/C5) | Paper E2(d) matches abc=1 cold (R1/P3/P4 ≤0.0097 t/h). The appendix mixes two runs (outputs §5.2). No single workspace explains every panel |
| Fig E2(b) loop pipes G6/G33/G28/G99 | 0.066 m³/h | Within the effective digitization precision (≈1.5e-3 pt ≈ 0.077 m³/h) |

## 6. Figure-level max deviations [R] (`figure_max_deviation_table.csv`, `figure_deviations.csv`)

Paper values come from the PDF-vector digitization in `experiments/outputs/comparison/digitized_vs_runs_points.csv`. Clipped points are excluded. My recomputation reproduces the outputs summary for R1 and P2 to rel 1e-9 (test).

| series (unit) | res (1e-4 pt) | R1 | V04 | P1 | **P2** | P4 | P5 | P2 tight |
|---|---|---|---|---|---|---|---|---|
| E1a V (p.u.) | 1.4e-7 | 3.5e-3 | 3.6e-3 | 8.9e-6 | **5.2e-6** | 5.3e-6 | 4.6e-3 | 5.2e-6 |
| E1a Va (°) | 1.6e-5 | 0.0502 | 0.0426 | 0.0149 | **0.0140** | 0.0143 | 0.344 | 0.0140 |
| E1b P (kPa) | 5.7e-5 | 0.0864 | 0.0845 | 0.0845 | **0.0845** | 0.0864 | 0.0845 | 0.0844 |
| E1c Ts/Tr heat (°C) | 8e-6 / 4e-6 | 1.1e-4 / 5.7e-5 | same | same | same | same | same | same |
| E1d Ts cold (°C) | 3.3e-7 | 0.0945 | 3.0e-6 | 3.0e-6 | **3.0e-6** | 0.0945 | 3.0e-6 | 3.0e-6 |
| E2a P_from (MW) | 8.1e-5 | 0.244 | 0.244 | 5.5e-3 | **1.1e-3** | 1.8e-3 | 0.078 | 1.1e-3 |
| E2a P_loss (MW) | 1.2e-6 | 1.5e-3 | 1.0e-3 | 1.3e-4 | **1.1e-5** | 3.8e-5 | 7.1e-3 | 1.1e-5 |
| E2a Q_from (Mvar) | 4.1e-5 | 0.295 | 0.130 | 3.6e-3 | **6.4e-4** | 7.9e-4 | 0.545 | 6.4e-4 |
| E2a Q_loss (Mvar) | 2.0e-6 | 1.4e-3 | 1.6e-3 | 1.4e-4 | **3.5e-5** | 7.9e-5 | 6.9e-3 | 3.4e-5 |
| E2b gas flow (m³/h) | 5.1e-3 | 0.138 | 0.066 | 0.066 | **0.066** | 0.138 | 0.066 | 0.066 |
| E2c heat flow (t/h) / loss (MW) | 5.5e-4 / 1.4e-7 | 4.7e-3 / 1.2e-6 | same | same | 4.7e-3 / 1.2e-6 | same | same | 4.8e-3 / **1.6e-5** |
| E2d cold flow (t/h) | 1.2e-3 | **0.0097** | 271 | 271 | 271 | 0.0097 | 271 | 271 |

The effective coordinate precision is about 15 × "res" (1.5e-3 pt; outputs §5.1).

## 7. Cross-host stability and FC-10 tight tolerance [R] (`p2_stability_and_tight_tol.csv`)

**Runs:**
- `gpu-host:~/code/ai4r-ies134/runs/paper_target/`: P2_k4080_st, P2_k4080_default, P2tight_k4080_st.
- `compute-host:~/code/ai4r-ies134/runs/paper_target/`: P2_efts_st, P2tight_efts_st, R1tight_efts_st.

**Setup.** Runner sha256 1b023e45; Octave 10.3.0; per-run scratch copy and TMPDIR; `timeout -k 10 600`; OPENBLAS_NUM_THREADS=1 except "default". All exits were 0. Wall times: 10.1–13.5 s standard, 24.6–30.1 s tight. Workspaces are copied to `paper_target/workspaces/`, 0.7 MB in total.

**Cross-host results (base = compute-host P2):**
- P2 on gpu-host (1 thread / default) and compute-host (1 thread): all 31 statuses are identical, and the max item difference is ≤5.9e-9 u.
- Results_E_bus ≤3.3e-13, E_branch ≤2.8e-12, G_pipe ≤3.6e-9 m³/h, H_pipe ≤1.1e-10, C_pipe ≤2.3e-12.
- Iterations are identical: 19/19/23, runpf 3.
- **The critic's open risk (P2 single-host) is closed.**

**FC-10 tight tolerance:**

| quantity | effect |
|---|---|
| P2 tight vs P2 | No status change. Max item shift 0.087u (DS_P/DS_Q). Max Δ gas pressure 3.5e-5 kPa, ΔVa 4.4e-6°, ΔV 1.2e-9 p.u. |
| N64 gas pressure | 281.217267 → 281.217232 kPa. The paper residual −0.0845 kPa is about 2400× this shift |
| Angle max residual | 0.01400° → 0.01400°. About 3200× the shift |
| R1tight / N01 vs R1 (reference) | Δ gas pressure 6.2e-5 kPa (critic's 6e-5 confirmed); Va 8.8e-6° |
| Fig E2(c) heat loss vs paper | Default tolerance 1.2e-6 MW; tight 1.6e-5 MW. Heat flow 4.70e-3 → 4.84e-3 t/h |
| Gas iteration count at Tol_G 1e-8 | 209 (compute-host 1 thread), 1488 (gpu-host 1 thread), 143 (N01, compute-host default threads). Results still agree to 3.1e-7 m³/h / 4e-11 kPa |

- **Conclusion.** The N64 gas pressure and angle residuals are not stopping-rule noise. Per FC-10, stop pursuing them.
- **Tolerance used for the paper.** The paper's heat panels are reproduced better at the default tolerance, so the paper used the default stopping rule [S].
- **Tight gas tolerance is at the round-off floor.** Do not use Tol_G = 1e-8 as a reference setting: the iteration count is host- and thread-dependent [R+S].

## 8. Corrections to earlier reports under the canonical rule (C-03, O-09)

- **evaluator_report.md L319, L321, L324** [F]: the three "yes" become R1 loss_P `x` (1.14386, −1.14u), CCHP P `~` (14.17727, −0.73u) and HS1 `=t` (19.50653 rounds to 19.507).
- **case_identity §7.2 L235** [F]. It reported abc1 at 20=/4~/7x and RECON (var_coldq_static) at 25/2/4, but its `~` meant ≤1.5u. Canonical: abc1 20/1/1/9; var_coldq_static 25/2/0/4.
- **legacy_outputs_report L192, L200** [F]. "P2 18/20, HS1 a miss" becomes P2 D31 29 `=` / 1 `=t` (HS1) / 1 `x` (DS_P). On the canonical rule HS1 is a truncation match, not a miss.
- **demo audit** "V02–V04 14/20" and **pro audit** 16 scalars: superseded by D31/D21. Use `canonical_paper_targets.json` as the single target list.
- **Legacy workspaces.** All 3 legacy abc=1 workspaces (R1, V00, abc1) score identically: 20/1/1/9.

## 9. Reproduce

```
cd <ROOT>
python3 design_claude_2026-10-25/experiments/paper_target/scripts/score_workspaces.py      # local, read-only inputs
cd ai4r-ies134 && IES134_SKIP_OCTAVE_TESTS=1 python3 -m pytest ies134/tests/test_papertarget.py -q   # 18 passed
# servers (derived probes): run_p2_checks.sh <run_root> <name> <threads|default> Q C WT E108 [TOL]
```

The module also passes in the compute-host server env (`ai4r-ies`: 16 passed, 2 data tests skipped because the design workspaces are not on the server).

## 10. Open points

1. **DS_P misprint** remains [S]. Only the authors can confirm it. Keep DS_P_alt as a secondary check, never in the main denominator (O-12).
2. **3.151% loss rate** has no identified definition. It stays `na`.
3. **N64 residuals are unexplained** (−0.0845 kPa pressure; angle maximum also at N64) after all input variants and the tolerance test. Not pursued further.
4. **Registry entry.** The registry should record CASE-PAPER-5.1 with these components: P2 inputs for the text, E1(a–d) and E2(a–c); abc=1 cold for E2(d); D31/D21 as the acceptance denominators; HS1 `=t` accepted. Fixing the IES134 baseline topology (E107/E108/E109) remains the user's decision (DI-02).
5. **Env drift.** gpu-host `ai4r-ies` also reports scipy 1.16.3 / numpy 2.4.6 (MOD_NOTE). Octave runs do not depend on it.

## Key findings (structured)

- **PT-01** (P+R) There is now one canonical CASE-PAPER-5.1 target table. Paper §5.1 prints 32 values; 31 are scoreable and the 3.151% loss rate is excluded because no definition was found (17 candidates tried). The two fixed denominators are D31 (all scoreable items) and D21 (21 result items, i.e. D31 minus 5 input sums and 5 setpoint bounds). The 38 Table E1 entries are listed separately as input echoes. — evidence: pdftotext of PDF p.9-10; design_claude_2026-10-25/experiments/paper_target/canonical_paper_targets.json, input_echoes.csv; code ai4r-ies134/ies134/papertarget.py — impact: Replaces the four inconsistent denominators (31/20/16/20) with a single target list (C-03).
- **PT-02** (R) P2 ranks first and is the only input set that hits all 10 discriminating items. P2 = initial Q + initial cold + static WT + E108/E109 per Table B1/Excel, with Demo E107 kept. Scores: D31 29 '=' / 1 '=t' (HS1) / 0 '~' / 1 'x' (DS_P); D21 19/1/0/1. Its electric-figure geometric-mean deviation is 0.0071 of R1's. R1 scores 20/1/1/9 and P5 scores 25/1/0/5. — evidence: paper_target/scores.csv, item_status_matrix.csv; workspaces experiments/outputs/derived_probes/P2_QCWT_E108cfg, paper_target/workspaces/P5_QCWT_E108cfg_E107N22 — impact: Confirms critic C-01/C-02: the paper's electric case uses a hybrid topology. P2 is the best explanation of the paper's text and Fig E1(a-d)/E2(a-c).
- **PT-03** (R+S) DS_P 8.527622 matches the alternate reading 8.5276 by rounding (Δ +0.22u), and only the P2 family achieves this. Other runs miss it: V04 +7.3u, P4 +6.4u, P1 +66.6u, R1 +69.9u. The printed 8.9276 differs from it in one digit only. — evidence: scores.csv column DS_P_alt_8.5276 — impact: Misprint stays an inference. DS_P_alt is a secondary check outside the denominators.
- **PT-04** (R+S) Rounding and truncation, counted separately on P2 (D31): 29 items match by rounding, 21 by truncation. Nine match only by rounding (DS_Q, CCHP P/Q, WT1 Q, loss P, GS1, CCHP gas, heat-loss rate, CCHP cold). Only HS1 (+0.527u) matches by truncation alone. — evidence: scores_full.json ranking[].D31.round_only_items / trunc_items — impact: The paper prints rounded values and HS1 is the only exception. This settles the four different judgements of HS1.
- **PT-05** (R) P2 rerun on gpu-host, once single-thread and once with default threads, is identical to the compute-host P2 at printed precision. All 31 statuses are the same and the max item difference is 5.9e-9 units. Electric results agree to ≤3.3e-13 and gas pipe flows to ≤3.6e-9 m3/h. Iterations are identical (19/19/23). — evidence: gpu-host:~/code/ai4r-ies134/runs/paper_target/P2_k4080_{st,default}; paper_target/p2_stability_and_tight_tol.csv — impact: Closes the critic's open risk that P2 had been run on one host only.
- **PT-06** (R+S) FC-10: P2 with the N01 tight tolerance moves the N64 gas pressure by 3.5e-5 kPa against a paper residual of -0.0845 kPa, and the voltage angles by ≤4.4e-6 deg against a residual of 0.014 deg. No item changes status. Tight tolerance makes the Fig E2(c) heat-loss fit worse (1.2e-6 → 1.6e-5 MW). — evidence: compute-host/gpu-host runs/paper_target/P2tight_*; p2_stability_and_tight_tol.csv; figure_deviations.csv — impact: The N64 and angle residuals are not stopping-rule noise; stop pursuing them. The paper was computed with the default tolerance.
- **PT-07** (R) At Tol_G=1e-8 the gas loop is at the round-off floor. The iteration count depends on host and thread setting (209, 1488 and 143), while results agree to 3.1e-7 m3/h. — evidence: Iter_G in scores.csv for P2tight_efts_st, P2tight_k4080_st, N01_tight_tol — impact: Do not use 1e-8 gas tolerance as a reference setting.
- **PT-08** (F+R) Corrections to earlier reports under the canonical rule:
- Evaluator §6 (L319/321/324): R1 loss_P is 'x', CCHP P is '~', HS1 is '=t'.
- case_identity abc1: 20/4/7 becomes 20/1/1/9.
- outputs report: 'P2 18/20' becomes 29/1/0/1.
- Demo audit V08 ('cfgtopo') changes only E107 (+Q,C), not E108/E109. — evidence: experiments/evaluator/evaluator_report.md L319,L321,L324; audit/case/case_identity.md L235; experiments/outputs/legacy_outputs_report.md L192,L200; V08 workspace E_results.branch rows 107-108 — impact: Fixes the O-09 overclaims. The V08 label is misleading.
- **PT-09** (R+S) Figure-level residuals that remain for P2:
- N64 gas pressure -0.0845 kPa, isolated (other nodes ≤7.3e-4).
- A systematic angle offset (mean +0.0036 deg, max 0.014 deg at N64).
- Fig E2(d) cold flows off by 271 t/h because the paper drew E2(d) from an abc=1-cold run, so no single run explains every panel.
- E2b loop-pipe residuals of 0.066 m3/h, within digitization precision. — evidence: figure_max_deviation_table.csv, figure_deviations.csv — impact: The registry should record P2 for text/E1/E2(a-c) and abc=1 cold for E2(d).

## Risks / open questions

- The DS_P 8.9276→8.5276 misprint reading is an inference [S]; only the authors can confirm it.
- The 3.151% electric loss rate has no identified definition; it is not scoreable.
- N64 gas pressure (-0.0845 kPa) and the systematic angle offset remain unexplained after every input variant and the tolerance test. Both peak at the CCHP node N64, which suggests an unstated CCHP-branch difference [S].
- HS1 matches only by truncation (+0.527u). Either the paper truncated this one value, or the authors' HS1 is ≥2.7e-5 MW lower.
- The IES134 baseline topology (E107/E108/E109) is still the user's decision (DI-02). P2 is evidence about how the paper's numbers were produced, not a baseline definition.
- ai4r-ies on gpu-host also shows scipy 1.16.3 / numpy 2.4.6 (drift). Octave runs are unaffected.
- Server artefacts were left in compute-host and gpu-host ~/code/ai4r-ies134/runs/paper_target/ (6 small run dirs). The scratch copies were deleted.
