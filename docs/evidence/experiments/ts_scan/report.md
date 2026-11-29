<!-- Saved verbatim by the parent session from the subagent's structured return (subagents could not write .md files). -->

# Dataset-scale baseline scan with the legacy engine (ts_scan)

Date: 2026-10-25. Output dir: `design_claude_2026-10-25/experiments/ts_scan/` (3.1 MB). Code: `ROOT/ai4r-ies134/scan/` (19 files). Server run dirs, kept on the servers: `compute-host:~/code/ai4r-ies134/runs/ts_scan/` (111 MB) and `gpu-host:~/code/ai4r-ies134/runs/ts_scan/` (158 MB).
Evidence tags: [F] file, [P] paper, [S] static inference, [R] our run (run dir as above unless stated), [U] user.
Every scan run is a **derived case, DERIVED-LEGACY-INJECT** (legacy engine + injected inputs, fixed Demo dispatch). None of them is the legacy case. Where results agree with each other, they come from the same implementation, so the agreement is not independent truth.
Note: `report.md` could not be written because the harness refuses report `.md` files from subagents. This text is the report.

## 0. 中文摘要
- 新建派生入口 DERIVED-LEGACY-INJECT：MAIN.m 一字不改（sha256 feee9a28…）。只在 5 个数据文件中把 7 个时序矩阵的第 1 行换成工作簿值，abc=1 保持不变。注入是精确的：同一环境（OpenBLAS 默认线程，与 R1 相同）下回灌 Demo 自身第 1 行，与 R1 的 235 个工作区叶变量逐位相同。扫描环境（单线程 BLAS）下与未改 Demo 逐位相同，与 R1 的差在舍入级（≤4.3e-12 归一相对差）。[R]
- 共跑 1553 个派生工况（2/6 全天 ×3 组、全年分层样本 494×2、热负荷过渡带 277），全部正常退出，无超时、无崩溃。电网 MATPOWER 1553/1553 收敛（NR 3–4 次），气网 1553/1553 有限且收敛，冷网 1553/1553（Iter_C≤19）。**所有失败都在热网环路**：653/1553，其中 NaN 520、静默到达 100 次上限 102、"判据已满足但状态荒谬" 31。[R]
- 全年分层样本失败率 58.7%（290/494），恰好等于 2019 年热负荷 <20.001 MW 的时刻占比 58.74%，即 4–10 月全部失败。这几个月 52 个热负荷节点中有 51 个负荷为 0。冬季另有约 4% 的失败。独立评估器能把这类冬季算例解出来，所以它们属于 legacy 算法失败，不是无解。[R][F]
- 被搁置的 CCHP 不收敛问题：按严格定义（冷网/CCHP 链导致的失败）出现 0 次。夏季失败中，固定的 CCHP 供热 10 MW 加 HS2 10.001 MW 超过热需求，同时零负荷节点也在场，两者无法分离。证据显示零负荷节点单独出现就足以导致失败（32/32），供热过剩单独出现则不足以导致失败（3/19）。只作描述，未作任何修正。[R][S]
- legacy 输出会静默出错。达到迭代上限或满足停止判据后，HS1 可能是 4e51 MW，也可能是看起来合理的 16.707 MW（真解 16.684）。失败的子类（NaN/上限/荒谬态）在两台服务器之间会翻转（53/200），说明处于舍入混沌区。[R]
- 表 B1 线路容量与系统规模不匹配：每次运行都越限，E111 为 1553/1553，E30 为 1550/1553。平衡节点 N1 出线的额定容量合计只有 23.74 MVA，而 DS 容量 63 MVA、峰荷 81.4 MW。[P][F][S]

## 1. Derived entry DERIVED-LEGACY-INJECT
- A scratch copy of the 11 Demo files is made. In it, only the text of row 1 of the 7 time-series matrices is replaced. MAIN.m keeps `abc=1;`, so the unmodified code reads the injected rows [F MAIN.m:18,123,435-438,485]:
  - `mpc.timeloadP` (Edata, 4x58): workbook 电 P(t) at N76..N133.
  - `mpc.timeloadQ` (Edata): set by Q rule A-Q.
  - `time_hload` (Hdata, 4x52), `time_gload` (Gdata, 4x50), `time_cload` (Cdata, 4x4: N84/N131/N132/N133).
  - `Time_WT` (5) and `Time_PV` (15) from WT_PV_ES_P2G.m.
- The column→node mapping follows case_identity.md §4 and is asserted in code against the workbook headers [F].
- Values are written with Python `repr`. `build_entry()` then parses the files back and asserts four things:
  1. row 1 holds exactly the intended doubles;
  2. rows 2-4 and every other file are unchanged (sha256);
  3. only the row-1 lines differ;
  4. MAIN.m sha256 still equals the legacy hash.
  `entry_manifest.json` in every run dir records this [R].
- **Fixed dispatch, unchanged from the Demo and labelled as such** [F]:
  - CCHP heat 10 MW (nodeH(104,4)); HS2 10.001 MW; GS2 2000 m³/h; P2G 3 MW.
  - ES1/ES2/ES7 = +1/+0.5/−3 MW; ES3-ES6, EB, GB, TS and EC = 0; Ta = −5 °C.
  - Demo topology, including DI-01 (E107) and DI-02 (E108/E109); E112 not modelled.
  - CCHP_E and CCHP_G are not fixed: they follow the cold load through MAIN.m:416-430.
- **Assumption A-Q** [S, declared]:
  - `qs` (default): Q_j = P_j·Qd_j/Pd_j, using the static Edata bus table. Ratios are 0.323-0.417.
  - `q1` (sensitivity): Q_j = P_j·timeloadQ(1,j)/timeloadP(1,j).
  - Both rules give Q = 0 at N108, whose static P is 0. The workbook has P(N108) ≠ 0 in 26 022 of 35 040 rows (max 1.05 MW) [F], so N108 runs at unity power factor.
- **Data** [F][R]:
  - Loads: 2025-8-8 workbook, full precision. The 2026 load workbook was re-checked for P and is cell-identical.
  - WT/PV: 2025 or 2026 workbooks.
  - The server workbook copies were used (sha256-verified by the case_identity audit); none were copied into ROOT. They were parsed once into `inputs_year.npz` (31 MB, server only).
  - All 8 series sit on the exact 35 040-step 15-min grid. The 2025 wind Sheet1 has one trailing empty row (Excel row 35042), which is ignored.
  - Demo row 1 equals the half-up rounding of the 2019-02-06 14:00 row in all 58+52+50+4+5+15 columns.

## 2. Verification against R1 [R]
- **V0** re-injects the Demo's own row-1 values. On compute-host with default OpenBLAS threads (the R1 environment), it is identical to R1 (`legacy_ws.mat`, sha256 c6d363f4…) in **235/235 workspace leaves, bitwise**.
- **V1** uses workbook 14:00 values rounded half-up, plus Demo timeloadQ row 1. Its scratch copy is byte-identical to V0's (all 11 sha256 equal).
- **Scan setting (1 BLAS thread, chosen for 36 concurrent jobs):**
  - On each host, V0 = V1 = the unmodified Demo, bitwise. Only the ctx_file path string differs.
  - Against R1 on compute-host, 43 heat/gas intermediate leaves differ. Over key outputs the maximum normwise relative difference is 2.8e-12 (Q_loss_H). f_pipeG differs by 1.2e-12, HS1 by 1.9e-13, Pnode_G by 2.5e-15. Electric and cold outputs are bitwise identical, and iteration counts are equal.
  - gpu-host (i9-14900KF vs compute-host i7-11700K) gives a maximum of 4.3e-12.
- **Cause isolated:** the same entry run under `timeout`, `/usr/bin/time`, or a long TMPDIR stays bitwise equal to R1. Only `OPENBLAS_NUM_THREADS=1` changes the roundoff.
- Files: `aux/verify_R1/<host>/cmp_*.json`, `key_*.json`.
- **2019-02-06 14:00 under the scan rule** (A25, full precision + qs) [R vs P p.9-10]:
  - Q = 18.271, which equals the paper.
  - DS P/Q = 8.532/19.637 (paper 8.9276/19.6364). The 0.396 MW DS P residual matches case_identity.
  - WT1 Q 5.802 (paper 5.82); CCHP absorbs 5.683 Mvar (paper 5.701); loss 1.1450 (paper 1.145).
  - V_min 0.97615; gas 275.616-319.803 kPa; CCHP gas 3555.11 (paper 3555.2).

## 3. Scan design and execution
| set | timestamps | WT/PV | Q | n | host |
|---|---|---|---|---|---|
| A25 | 2019-02-06, 96 points | 2025 | qs | 96 | compute-host |
| B26 | same | 2026 | qs | 96 | compute-host |
| A25q1 | same | 2025 | q1 | 96 | compute-host |
| C25 | stratified, 494 | 2025 | qs | 494 | gpu-host |
| C26 | same 494 | 2026 | qs | 494 | gpu-host 294 / compute-host 200 |
| D25 | all 277 timestamps with 4<H<23 MW | 2025 | qs | 277 | gpu-host |

- **C sample:** 12 months × days {1,9,17,25} × hours {0,3,6,8,11,14,17,19,22} = 432, plus 48 random timestamps (seed 20261025), plus 14 data-driven extremes:
  - winter peak electric 01-03 16:00;
  - maximum heat 01-21 03:00;
  - summer peak electric 08-12 19:00 (81.447 MW, the paper's peak);
  - low-load night 12-31 00:30;
  - maximum cold 07-21 14:15 and maximum gas 12-30 10:15;
  - maximum WT1 11-24 17:45 and maximum PV 08-31 11:30;
  - minimum net load 12-16 23:30 (v2025) and 12-18 04:15 (v2026);
  - the paper point.
- **Execution:** one Octave process per run, each with its own TMPDIR and its own scratch Demo copy (deleted afterwards). Each run uses `timeout -k 10 600` and `/usr/bin/time -v`. Concurrency was ≤24 on gpu-host and ≤12 on compute-host, with the exception in §10.
- **Extras:** 6 verification runs and 24 repeat runs (12 timestamps × 2 hosts).

## 4. Failure taxonomy
Primary class, first match wins:
- CRASH: non-zero exit or no workspace saved.
- TIMEOUT: killed at 600 s (the gas loop is an uncapped while-loop).
- NAN: any NaN, Inf or complex value in the state.
- MATPOWER_FAIL: runpf `success = 0`.
- SILENT_ITER_CAP: the cold or heat loop stopped at 100 iterations with the increment above tolerance.
- **SILENT_BAD_STATE** (added): every legacy stopping rule is met and all values are finite, but a plausibility check [S] fails:
  - heat or cold temperatures outside [−5, 120] / [−5, 12] °C;
  - heat balance HS1+HS2+CCHP_H−load outside [−0.1, max(3, 0.1·load)] MW (OK runs ≈ 0.93);
  - cold balance off by more than 0.5 MW;
  - gas node balance off by more than 1 m³/h;
  - V outside [0.5, 1.5].
- OK_WITH_LIMIT_VIOLATIONS. The limits come from sources:
  - V 0.95-1.05 [F Edata];
  - gas 0.2-0.4 MPa [P];
  - Table B1 ratings [P pp.15-18], parsed with all 111 r/x values matching the Demo rows;
  - DS 63 MVA, GS1 8000 m³/h, HS1 50 MW [P];
  - CCHP 20 MW electric [F config];
  - gen Q limits [F].
- OK.
- **Overlay DEFERRED_CCHP_CASE**, strict reading: the failure originates in the cold network or the CCHP coupling.
- Each run also carries a descriptive `failure_mechanism` and a `candidate_deferred_cchp` flag.

Why SILENT_BAD_STATE was needed: run A25 02-06 16:45 meets every legacy stopping rule (Iter_H 28, dm 0.0055), yet reports HS1 = 4.17e51 MW and Tr between −3.4e52 and 7.8e52 °C.
- Clean-room evaluator: continuity residual 5e-4 kg/s, but the supply temperature-law residual is 7.3e56 K.
- The evaluator's own Newton solve of the same equations converges in 9 iterations to HS1 = 20.186 MW, Ts_min 117.96 °C.
- So this state is solvable and the legacy loop failed. It had 5 reversed pipes (H17/H18/H49/H50/H51, DI-17) [R].

## 5. Outcome frequencies [R] (`summary_tables.json`)
| set | n | OK | OK_W_VIOL | BAD_STATE | ITER_CAP | NAN | MP_FAIL/TIMEOUT/CRASH/DEFERRED (strict) |
|---|---|---|---|---|---|---|---|
| A25 | 96 | 0 | 95 | 1 | 0 | 0 | 0 |
| B26 | 96 | 0 | 95 | 1 | 0 | 0 | 0 |
| A25q1 | 96 | 0 | 95 | 1 | 0 | 0 | 0 |
| C25 | 494 | 0 | 204 | 17 | 39 | 234 | 0 |
| C26 | 494 | 0 | 204 | 9 | 48 | 233 | 0 |
| D25 | 277 | 0 | 207 | 2 | 15 | 53 | 0 |

- Totals: 900 solved and 653 failed. Every failure is in the heat loop: NaN 520, cap 102, bad state 31.
- Per network:
  - cold 1553/1553 OK (Iter_C 17-19);
  - electric 1553/1553 OK (NR 3-4);
  - gas 1553/1553 OK (Iter_G 23-24; never exited by NaN).
- The clean-room evaluator confirms that electric and gas stay valid in heat-failed runs. On C25 08-12 19:00: P mismatch 4e-12 MW, gas node balance 7e-4 m³/h. Reason: in the one-pass coupling nothing downstream reads heat results [F MAIN.m:402-552].
- **Zero OK runs:** every solved run violates Table B1 (E111 in 1553/1553 runs, E30 in 1550/1553).
- **C25 by month (failed/n):**
  - Jan 2/42, Feb 0/41, Mar 0/41;
  - Apr-Oct 284/284;
  - Nov 2/41, Dec 2/45.
- Sample failure rate 58.7%. The share of 2019 timestamps with heat < 20.001 MW is 58.74% (monthly mean heat in Apr-Oct is 1.1-2.2 MW) [F].

## 6. Failure mechanisms (described only; nothing fixed)
Heat outcomes do not depend on WT/PV or Q, and they were identical on the same host. The table counts 860 unique timestamps [R]:

| condition | n | converged | failed |
|---|---|---|---|
| no zero-demand heat node, H ≥ 20.001 | 503 | 483 | 20 (4.0%) |
| N108 heat = 0, no surplus (all on 2019-03-31, H 20.06-22.9) | 32 | 0 | 32 |
| surplus (H < 20.001), no zero node (03-29/30, H 18.4-20) | 19 | 16 | 3 (SILENT_ITER_CAP) |
| surplus + zero nodes (Apr-Oct: 51 of 52 heat nodes at 0, demand only at N84) | 306 | 0 | 306 |

- **(i) Zero-demand heat nodes.** All 338 such timestamps failed.
  - Mechanism [S]: a zero-flow leaf pipe drives G = 1/(S·m) toward ∞ at MAIN.m:183/186. Failed runs log 209-297 "singular" warnings.
  - The evaluator's own heat solver also fails on all 10 sampled cases of this kind, so whether these states have a solution is undetermined.
- **(ii) Fixed-heat surplus.** This is the HS1 slack absorbing heat. It converged down to HS1 = −0.55 MW; the evaluator's own solve gives −0.549 MW. Surplus alone was therefore not sufficient for failure in this sample.
- **(iii) Other failures** (20; 7 of them at H ≥ 25 MW):
  - 01-03 16:00 cap; 01-17 22:00 NaN; 02-06 16:45 bad state; 11-09 22:00 cap; 11-17 00:00 cap; 12-17 08:00 NaN; 12-31 00:30 bad state.
  - The evaluator's own solve converged on all 6 sampled cases. Example: 01-03 16:00 gives HS1 16.684, while legacy stopped at the cap with a plausible-looking 16.707. Example: 01-17 22:00 gives 25.315 where legacy produced NaN.
  - These are algorithmic failures of the legacy fixed-point loop on solvable states [R][S].
- **Failure profile by heat band** (no-zero-node runs, failed/n): 18-19 MW 3/5; 19-20 MW 0/14; 20-20.5 MW 1/7; 21-22 MW 5/69; 22-25 MW 7/109; 30+ MW 7/285.

## 7. Deferred CCHP non-convergence
- **Strict reading: it does not appear (0 occurrences).**
  - The cold loop always converged (≤19 iterations).
  - CCHP_C 3.56-13.98 MW; CCHP_E 11.26-18.21 MW (below the 20 MW limit); CCHP gas 2824-4566 m³/h.
  - No failure starts in the cold/CCHP chain [R].
- **Candidate, not attributable:** 309 heat-loop failures under surplus, where the fixed CCHP heat 10 MW plus HS2 exceeds demand.
  - In 306 of them, zero-demand nodes co-occur.
  - Zero-demand nodes alone are sufficient for failure (32/32); surplus alone is not (3/19).
  - Separating the role of the CCHP set point would require changing given powers. The boundary forbids that, so it was not done.
  - Where it occurs: April through October (100%) and the late-March transition. These runs are flagged `candidate_deferred_cchp` in runs.csv [U boundary][S].

## 8. Physical results where the network solved [R]
- **2019-02-06 (A25 vs B26):**
  - 95/96 runs converge. 16:45 fails in all three sets because heat is identical across them.
  - A25: DS P 0.29-55.79 MW; V_min 0.9645-0.9866 (N129); GS1 1591-4627 m³/h; HS1 18.41-30.83 MW; gas 255.4-338.1 kPa; maximum loading 155-359% (E111 or E1).
  - B26 − A25: DS P −9.68 MW on average (down to −17.66). DS is reversed in 27/96 points (minimum −14.33 MW at 23:45). WT1 absorbs up to −9.97 Mvar. Losses rise by 0.45 MW on average (up to +2.60). Heat, gas and cold are identical.
  - A25q1 − A25 (Q-rule sensitivity): DS Q +0.13…+0.24 Mvar; WT1 Q −0.19…−0.50; |ΔV_min| ≤ 2.3e-4 p.u. The Q assumption matters little.
- **Year sample (C25 / C26):**
  - Voltage: V_min 0.9468-0.9897 p.u. Below 0.95 in 7 (C25) and 6 (C26) runs, all summer 17:00/19:00 at N129. V_max is 1.0, except 1.0013 at N131 in C26.
  - DS: above 63 MVA in 52 / 38 runs (maximum 81.14 MVA at 08-12 19:00; mostly 17-19 h in Jun-Sep). Reversed in 4 / 26 runs (minimum −22.46 MW in C26).
  - Gas: 229.1 kPa (N128, 01-01 08:00) to 339.4 kPa. GS1 maximum 5323 m³/h.
  - Heat (solved): Ts_min 108.0-118.2 °C; HS1 1.81-31.42 MW.
  - Generator Q limits were never exceeded.
  - Median 28 lines over rating; maximum loading 509% (E1).
- **Structural limit problem:** the slack bus N1 connects only through E1, E29 and E30, rated 8.71 + 6.32 + 8.71 = 23.74 MVA. The DS is rated 63 MVA and the peak load is 81.4 MW. Table B1 "最大传输容量" therefore cannot serve as an operating limit as printed [P][F][S].

## 9. Reproducibility of outcome classes [R]
- **Same host:**
  - A25/B26 ran twice by accident (§10); 192/192 runs are identical on 13 key outputs.
  - 12/12 repeat runs on gpu-host are identical.
- **Cross host:**
  - Converged runs agree to roundoff.
  - The solved/failed split agrees in 12/12 repeats and in 200/200 failure-regime pairs.
  - The failure sub-class differs in 53/200 C25/C26 pairs and in 6/8 surplus repeats (e.g. SILENT_ITER_CAP→NAN, BAD_STATE→NAN). The garbage values differ too (e.g. HS1 −5e167 vs 9e200).
  - Heat-failure sub-classes are therefore roundoff-chaotic and should be pooled when comparing across platforms.
- Files: `aux/repro_same_vs_cross_host.json`, `aux/determinism_same_host_A25_B26.json`.

## 10. Run time, cost, incidents
- **Run time (gpu-host):** solved runs median 13.3 s (p95 22.9); failed runs median 125.8 s (max 248).
- No timeouts and no crashes.
- **Cost:** 33 job-hours in total, about 75 minutes of wall time. A full year (35 040 points) would take about 770 job-hours, roughly 21 h on 36 slots, about 90% of it in failing heat loops.
- **Incident 1 (concurrency limit exceeded):** a backgrounded local launch command started a second copy of the A25/B26/A25q1 queue at about 08:54 EDT. compute-host then ran up to 24 concurrent jobs for about 15 minutes, against a limit of 12.
  - It was killed, and the 11 interrupted A25q1 runs were re-run.
  - The second pass reproduced the first exactly.
  - compute-host wall times for those runs are inflated (solved median 43.5 s).
- **Incident 2 (stray files):** stray script copies created by a zsh `$h:c` modifier mistake were removed from `ai4r-ies134/scan`.
- **Housekeeping:** runs were moved between hosts using SKIP markers, and all server scratch directories were deleted.

## 11. Implications for the design
1. Readme stage 1 scales for electric and gas: 100% of 1553 diverse inputs converged.
2. The legacy heat loop is the binding failure mode. With fixed dispatch it fails on about 59% of the year, plus about 4% of heating-season points. Its outputs are silent: NaN never stops the program, capped results can look plausible, and some states that "converged" are absurd. Any wrapper needs:
   - a cap flag;
   - finiteness checks;
   - plausibility checks (energy balance, temperature bounds);
   - an independent residual check (the evaluator).
3. Failure taxonomy:
   - add SILENT_BAD_STATE;
   - add data-condition tags ZERO_DEMAND_NODE and FIXED_HEAT_SURPLUS;
   - pool the heat sub-classes when comparing platforms;
   - TIMEOUT, CRASH, MATPOWER_FAIL and cold/CCHP failures were never observed.
4. Fixed Demo dispatch is not a valid case outside the heating season. A user decision on the CCHP heat and HS2 dispatch rule is needed before summer timestamps can be called cases.
5. Table B1 ratings need clarification before they are used as limits.

## 12. Artifacts and reproduction
- **Output dir:**
  - `runs.csv`: compact, 51 columns × 1553 runs.
  - `runs_full.csv`: 126 columns.
  - `summary_tables.json`: counts, mechanisms, ranges, violations, paired differences, heat-band tables.
  - Figures:
    - `fig1_feb06_slacks.png`: DS P/Q, GS1, HS1 over 2019-02-06;
    - `fig2_feb06_limits.png`: V_min, maximum loading, gas P_min;
    - `fig3_failure_map_2019.png`: outcome map by day × hour for C25 and C26;
    - `fig4_heat_demand_vs_outcome.png`: outcome vs heat demand by condition;
    - `fig5_violation_frequencies.png`.
  - `aux/`: `verify_R1/`, `evaluator_sample_digest.csv`, `inputs_year_checks.json`, `year_input_stats.json`, `manifest_info.json`, `table_b1_ratings.csv`, and the repro/determinism JSONs.
- **Code (`ai4r-ies134/scan/`):**
  - `demo_io.py`: entry builder;
  - `extract_inputs.py`, `make_manifest.py`, `make_manifest_transition.py`, `prepare_runs.py`;
  - `run_one.sh`, `launch.sh`;
  - `summarize_one.py`, `resummarize.sh`, `aggregate.py`, `collect_local.sh`;
  - `verify_r1.py`, `verify_key.py`;
  - `eval_sample.sh`, `eval_eg_only.py`, `eval_digest.py`;
  - `parse_b1.py`, `table_b1_ratings.csv`.
- **Reproduce one run:** `~/code/ai4r-ies134/scan/run_one.sh <run_dir with inputs.json> 600`
- **Reproduce a set:** `python -I make_manifest.py inputs_year.npz legacy/demo_mef manifests`, then `prepare_runs.py manifests/manifest_C25.jsonl runs > list`, then `launch.sh list 24 600`.

## Key findings (structured)

- **F1** ([R]) The derived entry DERIVED-LEGACY-INJECT (MAIN.m byte-identical, only row 1 of the 7 time-series matrices replaced) is exact. Re-injecting the Demo's own row 1 reproduces R1 bitwise in 235/235 workspace leaves under R1's environment (default OpenBLAS threads). With the scan's 1-thread BLAS it is bitwise equal to the unmodified Demo, and differs from R1 by at most 4.3e-12 (normwise relative, key outputs). — evidence: aux/verify_R1/compute-host/cmp_R1_vs_V0_blasdefault.json (235 identical); cmp_legacyplain_vs_V0_blas1.json; key_R1_vs_V0_blas1.json (ef 2.8e-12, gpu-host 4.3e-12); thread effect isolated by timeout/time/TMPDIR/plain runs that stay bitwise and an OPENBLAS_NUM_THREADS=1 run that does not (compute-host:~/code/ai4r-ies134/runs/ts_scan/test/e_*) — impact: Scan results are legacy-engine results on injected inputs; any differences from R1 are roundoff only.
- **F2** ([R]) All 1553 derived runs exited normally: 0 TIMEOUT, 0 CRASH, 0 MATPOWER_FAIL. Electric (NR 3-4 iterations), gas (Iter_G 23-24) and cold (Iter_C 17-19, never capped) were finite and converged in 100% of runs. Every failure (653/1553 = 42%) is in the heat loop: NAN 520, SILENT_ITER_CAP 102, SILENT_BAD_STATE 31. — evidence: summary_tables.json network_status / taxonomy_counts; runs_full.csv (exit_code all 0, mp_success all 1, cap_C all False, nonfinite only in heat) — impact: Stage-1 scales for electric and gas; the heat loop is the binding failure mode for the design's taxonomy.
- **F3** ([R]+[F]) Stratified-year failure rate (C25) is 290/494 = 58.7%: 100% in Apr-Oct, about 2% in Nov-Mar. This matches the 58.74% share of 2019 timestamps whose heat demand is below the fixed heat injections (CCHP 10 MW + HS2 10.001 MW). In Apr-Oct, 51 of 52 heat load nodes have zero demand and the whole demand (0.3-4 MW) sits at N84. — evidence: summary_tables.json monthly.C25; aux/year_input_stats.json (frac_heat_below_20.001 = 0.5874; monthly mean heat 1.1-2.2 MW Apr-Oct); runs_full.csv n_H_zero_nodes = 51 in all 284 Apr-Oct C25 runs — impact: With the fixed Demo dispatch the legacy engine cannot give a heat solution for most of the year; summer timestamps are not valid cases.
- **F4** ([R]+[S]) Zero-demand heat nodes alone were sufficient for failure: 338/338 unique timestamps failed, including 32/32 with only N108 = 0 and no heat surplus (all on 2019-03-31). Heat surplus alone was not sufficient: 16/19 converged, down to HS1 = -0.55 MW. Heating-season timestamps with no zero node and no surplus failed in 20/503 (4.0%). — evidence: Unique-timestamp cross-tab from runs_full.csv (D25 > C25 > A25 preference); fig4_heat_demand_vs_outcome.png; mechanism via G = 1/(S*m) at MAIN.m:183/186 and 209-297 'singular' warnings per failed run — impact: Failure triggers are data conditions (zero flows) and slack-flow stagnation, not only the CCHP set point. The design needs data-condition tags.
- **F5** ([R]+[S]+[U]) The deferred CCHP non-convergence did not appear in its strict form: 0 failures originate in the cold network or CCHP chain (CCHP_E 11.26-18.21 MW, below the 20 MW limit). 309 heat failures occurred while the fixed CCHP heat 10 MW (+ HS2) exceeded demand. They are flagged candidate_deferred_cchp but are not attributable, because zero-demand nodes co-occur in 306 of them. Nothing was fixed or re-dispatched. — evidence: summary_tables.json mechanism_counts (no COLD_CCHP_PATH; HEAT_SURPLUS+ZERO_LOAD_NODES 284+284+22, HEAT_SURPLUS_ONLY 3); runs.csv candidate_deferred_cchp — impact: The user-deferred issue stays deferred. Separating it would require changing given powers, which is outside the boundary.
- **F6** ([R]) Legacy outputs are silently wrong. SILENT_BAD_STATE: A25 2019-02-06 16:45 meets every stopping rule (Iter_H 28) but reports HS1 = 4.17e51 MW and Tr of +/-1e52 degC, while the evaluator's own solve of the same equations converges to HS1 20.186 MW. SILENT_ITER_CAP: 2019-01-03 16:00 returns a plausible HS1 of 16.707 MW against a converged value of 16.684. NaN never stops the program. — evidence: aux/evaluator_sample_digest.csv (6/6 sampled heating-season heat failures solvable by the evaluator's own Newton; 10/10 zero-demand cases fail in both solvers); eval residuals H3 7.3e56 K, H8 4.1e51 MW for 16:45 — impact: A baseline wrapper must check iteration caps, finiteness, energy balance and temperature bounds, and run independent residuals. Hence the added class SILENT_BAD_STATE.
- **F7** ([R]) Heat-failure sub-classes are platform-chaotic. Same host: 192/192 and 12/12 repeats were identical. Cross host (i7-11700K vs i9-14900KF): solved/failed agreed in 212/212 cases, but the sub-class flipped in 53/200 failure pairs and in 6/8 surplus repeats (e.g. SILENT_ITER_CAP to NAN). — evidence: aux/repro_same_vs_cross_host.json; aux/determinism_same_host_A25_B26.json; summary_tables.json heat_identical_across_sets (60 differing timestamps, 0 on the same host) — impact: The taxonomy should pool heat-loop failure sub-classes when comparing platforms; only the failed/solved split is reproducible.
- **F8** ([P]+[F]+[R]+[S]) Every solved run violates paper Table B1 ratings: E111 (the CCHP tie line, 8.71 MVA, carrying 11-18 MW) in 1553/1553 runs, E30 in 1550/1553, median 28 lines over rating, maximum 509% on E1. The slack bus N1 has only 23.74 MVA of rated outgoing lines against a 63 MVA DS and an 81.4 MW peak load. — evidence: aux/table_b1_ratings.csv (111/111 r,x match Demo rows); summary_tables.json line_over_freq; runs_full.csv lines_over — impact: Table B1 'max transmission capacity' cannot serve as operating limits as printed, so the OK class is empty. A clarification is needed before limits enter acceptance.
- **F9** ([R]) Other source limits: V < 0.95 occurred in 7 (C25) / 6 (C26) runs, all summer 17:00/19:00 at N129 (minimum 0.9468). DS exceeded 63 MVA in 52/38 runs (maximum 81.14 MVA at 2019-08-12 19:00). Gas pressure stayed at 229-339 kPa, GS1 at most 5323 m3/h, and no generator Q limit was exceeded. — evidence: summary_tables.json violation_freq_by_network, ranges_by_network_ok; fig5_violation_frequencies.png — impact: Electric-side limit problems are concentrated in summer evening peaks.
- **F10** ([R]) With the 2026 WT/PV data, DS power reverses in 27/96 points of 2019-02-06 (minimum -14.33 MW) and in 26/494 year-sample runs (minimum -22.46 MW). The WT1 bus absorbs reactive power (down to -13.05 Mvar) and losses rise by up to +3.67 MW. Heat, gas and cold are unchanged. — evidence: summary_tables.json paired_B26_minus_A25, paired_C26_minus_C25; fig1_feb06_slacks.png — impact: The 2026 configuration case needs reverse-flow-aware acceptance checks.
- **F11** ([R]+[P]+[F]) The Q assumption (qs = static Qd/Pd ratio vs q1 = timeloadQ row-1 ratio) changes the 2019-02-06 results only slightly: DS Q +0.13 to +0.24 Mvar, WT1 Q -0.19 to -0.50 Mvar, |dV_min| <= 2.3e-4 p.u. Under qs, the 14:00 point has Q = 18.271 (equal to the paper) and DS Q 19.637 (paper 19.6364). N108 runs at unity power factor under both rules, while P(N108) is nonzero in 26 022 rows. — evidence: summary_tables.json paired_A25q1_minus_A25; runs_full.csv A25_20190206T1400; aux/manifest_info.json — impact: The Q rule is a declared assumption (A-Q) with small effect; DS P still differs from the paper by 0.396 MW, as in case_identity.
- **F12** ([R]) Run cost on gpu-host: solved runs median 13.3 s, failed runs median 125.8 s (maximum 248). The scan used 33 job-hours (about 75 min wall on both servers). A full-year scan would take about 770 job-hours (about 21 h on 36 slots), dominated by failing heat loops. — evidence: runs_full.csv wall_s by host and class — impact: Planning number for dataset-scale baselines; filtering out known-failing conditions first would cut the cost about 10x.

## Risks / open questions

- report.md could not be written in the output dir: the subagent harness rejects report .md files. The full report is in `summary`. The orchestrator or user may want to save it as experiments/ts_scan/report.md.
- Concurrency limit exceeded: for about 15 min (from about 08:54 EDT) compute-host ran up to 24 concurrent Octave jobs against a limit of 12. The cause was a backgrounded local launch command that re-launched the A25/B26/A25q1 queue. It was detected and killed, and the 11 interrupted runs were re-run. The duplicate pass reproduced 192/192 results exactly, but compute-host wall times for those runs are inflated.
- Separating the deferred-CCHP role from the zero-demand-node mechanism in the Apr-Oct failures would need runs with changed given powers or loads. The user boundary forbids that, so the attribution stays a candidate, not a finding.
- The zero-demand-node evidence without surplus comes from a single day (2019-03-31, 32 runs). The surplus-only evidence comes from 2019-03-29/30 (19 runs). Both are small, date-clustered samples.
- The added SILENT_BAD_STATE thresholds (heat balance, temperature bounds) are static choices [S], not source-documented limits. They catch states like 4e51 MW but are not calibrated on borderline cases.
- Table B1 ratings conflict with the DS capacity and the load level, so they make every run 'violating'. The user or the paper authors need to say whether these values are per-cable ratings, are in different units, or should not be used as limits.
- The SILENT_ITER_CAP / NAN / SILENT_BAD_STATE split in heat-failure regimes depends on the platform (CPU kernel, BLAS threads). Counts per sub-class are not reproducible across hosts; only failed/solved is.
- Q rule A-Q is an assumption with no data source. N108 gets Q = 0 under both candidate rules, although its P is nonzero in 74% of rows.
- Fixed Demo dispatch (CCHP heat 10 MW, HS2 10.001 MW, ES/P2G set points) is clearly not meaningful outside the heating season. A dispatch rule needs a user decision before summer timestamps can be registered as cases.
- The clean-room evaluator's own heat solver also fails (singular matrix) on zero-demand cases, so we cannot tell whether those states have a physical solution in the stated model.
