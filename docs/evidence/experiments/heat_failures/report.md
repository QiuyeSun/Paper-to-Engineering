<!-- Saved verbatim by the parent session from the subagent's structured return. -->

# Heating-season heat-loop failures and the stage-2 flow-method question (heat_failures; critic FC-03, FC-04, O-07)

Date: 2026-10-25. Output dir: `design_claude_2026-10-25/experiments/heat_failures/` (5.7 MB). Code: `ROOT/ai4r-ies134/scan/hf_*` (10 new files). Server run dirs (kept): `gpu-host:~/code/ai4r-ies134/runs/heat_failures/` (143 MB).
Evidence tags: [F] file:line, [P] paper, [S] inference, [R] our run (server dir above unless stated), [U] user.
Labels: every run is DERIVED-LEGACY-INJECT (ts_scan entry: MAIN.m byte-identical, only row 1 of the 7 time-series matrices replaced). Variants that edit MAIN.m are derived cases (numerical_change, or numerical_change + model_handling); each run dir has MOD_NOTE.txt with the diff. No given power, load or set point was changed anywhere. Same-implementation agreement (legacy variants vs. each other; evaluator vs. legacy equations) is not independent truth (critic O-05).
Note: subagents cannot write report `.md` files; this file is the report (markdown text).

## 0. 中文摘要
- 采暖季失败（20 个时刻：无零负荷热节点、热负荷 ≥ 20.001 MW）在未改引擎下全部复现（20/20，类别与 ts_scan 一致）。插桩显示 20/20 都经历了"负导纳"阶段（G<0，DI-17）。[R]
- N04 反向一致性补丁（派生 numerical_change）修好 16/20（80%，95% CI 58–92%），16–18 次迭代收敛（16:45 为 17 次）。所以 02-06 16:45 的失败由 DI-17 引起：补丁后收敛到 HS1 = 20.1855 MW，与评估器一致。[R]
- 补丁修不好的 4 个（01-03 16:00、12-31 00:30 NaN；03-26 20:15、03-29 16:45 循环/封顶）属于同一设计的第二个缺陷：反向流在被重定向前就进入温度方程（"定向滞后"），且真解里都有一根小流量反向管（|m| 0.08–0.34 t/h）。在全部 503 个采暖季样本上，N04 收敛 498 个，新引入 1 个失败（11-02 20:45，原来收敛，补丁后进入 4 周期）。[R][S]
- 评估器的解耦牛顿法（水力牛顿 + 线性热力 + 外层 Picard）在 20/20 失败时刻、503/503 采暖季时刻都收敛，残差 ≤ 4.4e-11 kg/s、≤ 1.6e-13 K。与 N04 紧容差（1e-9）结果在 16 个共同收敛时刻相差 ≤ 7.2e-10 t/h、≤ 3.2e-9 K、≤ 3.5e-11 MW，说明二者收敛到同一不动点。默认容差下差在停止容差量级（≤ 4.7e-3 t/h，≤ 2.0e-4 MW）。[R]
- 回归：30 个随机已收敛时刻，补丁全部仍收敛。默认容差下解变化 ≤ 7.2e-3 t/h、≤ 2.5e-4 MW，达不到 1e-9（原停止容差 0.01 t/h 所致）；紧容差下与未改引擎相差 ≤ 6.9e-10 t/h、≤ 2.4e-11 MW。即不动点不变，变的只是迭代路径。[R]
- 零负荷（夏季）状态：338/338 都有解，做法是建模处理 MH1：把无源、零需求、经桥管悬挂的子网（流量恒为 0）剔除，其余方程原样求解。不处理时 0/338 能解。未改引擎和 N04 都失败（N04 是"收敛"到温度错误的静默坏态，混温残差 125 K）。加零流保护（ZG）后，3-31 仅 N108 为零的时刻 51/52 可解，并与 MH1 一致到 4.8e-10。夏季主干反向的时刻 ZG/ZG2/ZG3 仍 NaN（第 1 次迭代温度矩阵奇异）。夏季解里 HS1 = −12.9…−19.5 MW（平衡节点吸热）：数学上有解，不等于是有效工况。被搁置的 CCHP 问题仍搁置。[R][S][U]
- 新发现：(i) MAIN.m:391 的 HS1 公式用"当前方向"的 H1 流量，H1 反向时符号错误；805 个 H1 未反向的有限结果全部不受影响，6 个 H1 反向的吸热态误差达 18.8 MW。(ii) 平衡节点作汇时，回水温度在模型中未定义：评估器取 70 °C，legacy 算出 68.07 °C，源管流量差 3.7%。[R][F][S]
- 建议 reference-v1：legacy 环路加 N04 + ZG，外加强制闸门（封顶标志、有限性、评估器残差）；闸门不过时回退到解耦牛顿法；HS1 改用复原方向后的流量计算。stage-2 研究问题、数据规模与验收标准见 §7。

## 1. Setup
- **Selection** (`hf_select.py`, seed 20261025) from ts_scan `runs.csv`, one representative run per unique timestamp (preference D25 > C25 > A25; the heat loop reads only the heat-load row, so heat outcomes do not depend on set/WT/PV/Q [ts_scan §6]):
  - FAIL = 20 timestamps with primary_class ∉ OK*, n_H_zero_nodes = 0, in_H ≥ 20.001 (01-03 16:00, 01-17 22:00, 02-06 16:45, 03-26 20:15, 03-27 18:00/20:15, 03-29 16:45/21:00, 03-30 20:30/21:00, 11-02 17:45/18:15/18:30, 11-03 17:00/17:15/19:15, 11-09 22:00, 11-17 00:00, 12-17 08:00, 12-31 00:30);
  - REG30 = 30 random of the 483 converged heating-season timestamps;
  - ZERO5 = 03-31 02:00 (N108-only zero, no surplus), 04-09 14:00, 07-21 14:15, 08-12 19:00, 10-17 08:00 (51 zero nodes);
  - extensions: HEAT503 (all 503 sampled heating-season timestamps), N108 (52 timestamps with only N108 at zero), ZEROALL (all 338 zero-demand timestamps).
- **Inputs rebuilt** with `prepare_runs.py` from the ts_scan manifests on gpu-host. All rebuilt `inputs.json` are byte-identical to the ts_scan originals: C25/D25 against gpu-host run dirs; the 5 A25 timestamps against compute-host by sha256 [R].
- **Variants** (`hf_variants.py`; every edit is a single exact-match regex; MOD_NOTE.txt per run):

| id | edits to MAIN.m | label |
|---|---|---|
| a | none | unmodified engine |
| ai | heat instrumentation (rcond, nrevH, minG_H, nnegm, hist_dmH, maxFai) | instrumentation |
| b | ai + N04 (L163: `m_pipeH(i)=-m_pipeH(i); m0_H(i)=-m0_H(i)`, byte-identical to audit N04 REV_FIX) | numerical_change |
| bt / at | b / ai + Tol_ERROR_H 1e-9, cap 1000 | numerical_change |
| zg (zgt) | b + zero-flow guard: where \|m\|<1e-3 t/h, use m=1e-3 in G (L183) and in the pipe exponent (L195) | numerical_change + model_handling |
| zg2, zg3 | zg + no flip for \|m\|<1e-3 + zero (zg2) or \|m\| (zg3) mixing weights for stagnant pipes (L161, L196, 6 weight sites L223–332) | numerical_change + model_handling (1-case probe) |

- **Isolation:** each run gets its own scratch Demo copy, its own TMPDIR and OPENBLAS/OMP = 1 thread. Octave runs out of process under `timeout -k 10 600` (2400 s for tight variants), 24 concurrent jobs on gpu-host (`hf_run_variant.sh`, `hf_launch.sh`). Afterwards `summarize_one.py` (ts_scan taxonomy) and `hf_extract.py` run.
- **Clean-room solve** (`hf_heat_solve.py`): `ies134eval.thermal.ThermalNet.solve`, tol 1e-12, maxit 200, as in run_eval. A subclass copies `hydraulic_solve` verbatim to add counters only; its HS1 equals run_eval's own HS1 to all digits (e.g. 20.1863978277695) [R]. The method is **decoupled**: a full Newton on hydraulics (continuity + loop law), a direct linear solve of the supply/return temperatures for the given flows, and an outer Picard loop on temperatures. It is not a unified Newton [F thermal.py:223–304]. Two conventions are solved: `exact` (1/3.6) and `c0278` (legacy 0.278 in the exponent, i.e. MAIN.m's equations). (b) vs (c) comparisons use c0278.
- FC-04 standard path: `scan/eval_sample.sh` (full run_eval) was also run on all 20 FAIL/a workspaces → `evaluator_fail20_digest.csv`. On the 5 overlapping timestamps it reproduces ts_scan's `aux/evaluator_sample_digest.csv` (own_HS1 and iterations identical) [R].
- Env on gpu-host at run time: Octave 10.3.0, MATPOWER 8.1.0.2.3.0, numpy 2.4.6, scipy 1.16.3, pandapower 3.3.3. So gpu-host also carries the post-pandapipes scipy/pandapower, not only compute-host. The evaluator results that overlap with ts_scan are unchanged [R].

## 2. Heating-season failures: causes (FC-03)
| ts | H MW | a class (Iter) | iters with G<0 in ai | b (N04) | bt | evaluator outer/Newton | HS1 eval (MW) | Ts_min °C |
|---|---|---|---|---|---|---|---|---|
| 01-03 16:00 | 35.77 | CAP | 75 | NAN | NAN | 13/20 | 16.6842 | 117.97 |
| 01-17 22:00 | 44.39 | NAN | 7 | OK 17 | OK 41 | 13/19 | 25.3153 | 112.25 |
| 02-06 16:45 | 39.26 | BAD (28) | 11 | OK 17 | OK 40 | 9/15 | 20.1864 | 117.96 |
| 03-26 20:15 | 22.49 | CAP | 82 | CAP | NAN | 106/148 | 3.3539 | 115.15 |
| 03-27 18:00 | 21.89 | CAP | 99 | OK 16 | OK 39 | 16/23 | 2.7965 | 110.20 |
| 03-27 20:15 | 22.01 | CAP | 99 | OK 18 | OK 42 | 20/30 | 2.9229 | 109.15 |
| 03-29 16:45 | 20.25 | CAP | 99 | CAP | CAP | 12/20 | 1.1687 | 115.33 |
| 03-29 21:00 | 22.41 | CAP | 99 | OK 16 | OK 39 | 20/29 | 3.3267 | 109.62 |
| 03-30 20:30 | 21.93 | CAP | 99 | OK 16 | OK 39 | 21/31 | 2.8391 | 108.78 |
| 03-30 21:00 | 22.51 | CAP | 99 | OK 16 | OK 39 | 18/27 | 3.4268 | 110.25 |
| 11-02 17:45 | 21.46 | CAP | 99 | OK 16 | OK 39 | 21/31 | 2.3737 | 108.88 |
| 11-02 18:15 | 21.49 | CAP | 99 | OK 16 | OK 39 | 21/31 | 2.4064 | 108.82 |
| 11-02 18:30 | 21.70 | CAP | 99 | OK 16 | OK 39 | 20/29 | 2.6101 | 109.32 |
| 11-03 17:00 | 22.84 | CAP | 99 | OK 16 | OK 39 | 17/25 | 3.7468 | 110.71 |
| 11-03 17:15 | 22.55 | BAD (24) | 13 | OK 37 | OK 74 | 57/82 | 3.4189 | 114.42 |
| 11-03 19:15 | 22.86 | CAP | 88 | OK 16 | OK 39 | 22/38 | 3.7712 | 108.10 |
| 11-09 22:00 | 32.06 | CAP | 99 | OK 17 | OK 40 | 9/15 | 12.9833 | 117.33 |
| 11-17 00:00 | 41.56 | CAP | 85 | OK 17 | OK 41 | 9/15 | 22.4852 | 117.67 |
| 12-17 08:00 | 43.24 | NAN | 9 | OK 17 | OK 40 | 9/15 | 24.1642 | 118.13 |
| 12-31 00:30 | 42.50 | BAD (39) | 16 | NAN | NAN | 9/15 | 23.4200 | 117.07 |
CAP = SILENT_ITER_CAP at 100 iterations (1000 for bt); BAD = SILENT_BAD_STATE; OK = OK_WITH_LIMIT_VIOLATIONS (Table B1 lines only; the heat solution is fine). HS1 eval = exact convention. Source: `fail_table.csv`.

- **(a) Confirmation.** 20/20 fail again on gpu-host, and the class equals ts_scan in 20/20. `ai` is bitwise-neutral: identical class and Iter_H in 20/20, and an identical heat state in 30/30 REG30 runs. Garbage values differ across hosts as expected; for 16:45, HS1 is 4.1739e51 on gpu-host vs 4.1731e51 on compute-host [R].
- **DI-17 causes the failures (O-07 resolved).**
  - Every failing unmodified run has a negative-conductance phase: min diag(G_H) between −595 and −2.4e5, in 7–99 of the iterations.
  - The pipe-exponent factor Fai exceeds 1 in 20/20 runs (a physically impossible heat gain) and reaches ≥ 1e3 in 8/20 (up to 3.2e235; 16:45: 4.1e41, matching its Tr ±1e52).
  - With N04, G stays > 0 throughout (b: 0/20 runs with G<0), and 16/20 converge in 16–18 iterations (37 for 11-03 17:15).
  - For 02-06 16:45, N04 gives HS1 20.18551 MW in 17 iterations; tight N04 gives 20.18567399702, against evaluator c0278 20.18567399705 (Δ 2.9e-11). The true state has a single reversed pipe, H9 (−0.51 t/h). The "5 reversed pipes" in ts_scan were an artefact of the garbage state [R].
  - Mechanism [F MAIN:158–165, 183, 195, 383] [S]: the orientation is swapped but m keeps its old sign. So G = 1/(S·m) < 0 on the next pass. The 50% averaging then mixes iterates from the two orientations (it can drive m → 0, so G → ∞), and exp(−c/(0.278·m)) with m < 0 blows up.
- **What N04 does not fix (4/20).** The cause is a second defect of the same design, "orientation lag" (proposed DI-17b) [R][S]:
  - a flow that turns negative in the hydraulic step enters the temperature step in the not-yet-swapped orientation. Fai = exp(+c/|m|) reaches 6.6e66 on 01-03 16:00 and 5.5e65 on 12-31 00:30, and the next iteration turns NaN;
  - 03-29 16:45 locks into a period-2 orientation cycle (nrev 5/6, dm stuck at 0.319 t/h, 0.27 t/h from the true solution; the tight run caps at 1000);
  - 03-26 20:15 does not settle at all;
  - all four have a small reversed flow in the true solution (H9 −0.075, −0.343, −0.168 t/h; H12 −0.209 t/h). Small reversed flows also occur in some fixed cases (03-30 20:30, H9 −0.12), so they are a risk factor, not a sufficient condition;
  - 03-26 20:15 is also the hardest case for the evaluator: 106 outer Picard iterations and 148 Newton steps, vs a median of 10 / 16.
- **Silent legacy errors on capped runs** (a vs the evaluator, exact). HS1 is too high by +0.98 MW on 03-26 20:15 (+29%) and +0.45 MW on 03-30 21:00; 01-03 16:00 reads 16.707 vs 16.684. The heat global-balance residual of the capped states is 0.0013–0.65 MW (`evaluator_fail20_digest.csv` H8) [R].

## 3. Clean-room Newton on all failures (FC-04) and agreement with N04
- Evaluator: 20/20 converged in both conventions (with and without the 0.278 factor). Residuals at the solution, max over 20: continuity 4.4e-11 kg/s, loop 1.3e-16 (relative), supply mixing 1.6e-13 K, return mixing 7.1e-14 K, load power 8.9e-12 MW. Outer iterations 9–106, Newton steps 15–148, wall 0.014–0.143 s (Python, 1 thread) [R].
- Over the full heating-season sample (HEAT503) the evaluator converged on 503/503: outer iterations 8/10/106 and Newton steps 13/16/148 (min/median/max), wall time 0.016 s median, 0.15 s max [R].
- **(b) vs (c) where both converge (16 FAIL timestamps).**
  - Default tolerance: max |Δm| 4.7e-3 t/h, |ΔTs| 0.023 K, |ΔTr| 0.011 K, |ΔHS1| 2.0e-4 MW. This is the stopping-rule level: reported flows are the average of the last two iterates, and the tolerance is 0.01 t/h.
  - Tight N04 (bt) vs c0278: 7.2e-10 t/h, 3.2e-9 K, 1.5e-9 K, 3.5e-11 MW. This is the same fixed point of the same equations, as in the evaluator's own R1 check H12 (3.2e-10 t/h).
  - HEAT503 (498 pairs): max |Δm| 5.0e-3 t/h, |ΔTs| 0.023 K, |ΔHS1| 2.2e-4 MW [R].
- Reproducibility: the HEAT503 N04 reruns are bitwise identical to the FAIL/REG30 N04 runs of the same timestamps (50/50, same host) [R].

## 4. Regression of the N04 patch (step 3)
- **REG30** (30 random converged heating-season timestamps):
  - b converges 30/30. It is bitwise equal to a in 0/30, because every unmodified run passes through a reorientation phase with G<0 (30/30), so N04 always changes the iteration path.
  - Default tolerance, b − a: max |Δm| 7.2e-3 t/h, |ΔTs| 1.5e-5 K, |ΔTr| 3.7e-6 K, |ΔHS1| 2.5e-4 MW. The ~1e-9 target is therefore **not met at default tolerance**, by construction of the 0.01 t/h stopping rule (demo audit N04 at abc=1: 1.4e-4 MW).
  - Tight tolerance, bt − at: 6.9e-10 t/h, 9.7e-12 K, 8.1e-13 K, 2.4e-11 MW. **The fixed point is unchanged**; only the stopping point inside the tolerance band moves.
  - Iterations: a 16–30 (median 18), b 16–18 (17), at 39–53 (42), bt 39–41 (40).
  - zg is bitwise equal to b in 30/30: the guard is inactive in the heating season [R].
- **HEAT503 extension:**
  - b converges on 498/503 (99.0%; failure 1.0%, 95% CI 0.4–2.3%), against 483/503 unmodified (failure 4.0%, CI 2.6–6.1%).
  - **One new failure:** D25 2019-11-02 20:45 converged unmodified in 20 iterations. With N04 it enters a 4-cycle (dm 1.83/5.36/3.98/0.45 t/h) and caps at 100. The true solution has H12 at −0.50 t/h, the same small-reversed-flow mechanism. Regression rate 1/483 = 0.2% (CI 0.04–1.2%) [R].

## 5. Zero-demand (summer) states (step 4)
- **ZERO5, legacy side** [R]:
  - a fails 5/5: 4 NaN, and 04-09 14:00 BAD with HS1 −1.5e6 MW.
  - b (N04): N108-only case NaN. The 4 summer cases stop by the flow criterion in 16 iterations, but in a **silent wrong state**:
    - Fai = Inf at every iteration on stagnant leaves;
    - the evaluator's residuals of that state are 125 K (supply mixing) and 75 K (return);
    - Ts = 120 °C at every active node;
    - it is classified BAD only because of the HS1 orientation bug (§6).
  - zg (N04 + zero-flow guard): N108-only case OK in 19 iterations; tight zgt matches MH1 to 4.8e-10 t/h. The 4 summer cases are NaN.
  - zg2/zg3, probed on 08-12 19:00 only: NaN. The cause is a singular supply-temperature matrix at iteration 1. Pass-through node 10 is classed as "mixing" in the stale orientation; its two inflow weights ±77.68·0.278 cancel, so Cs(10,10) ≈ 0 and the smallest singular value of Cs is 1.7e-16 [R `/tmp` debug dump, removed after use]. This is orientation lag again (the main trunk H1–H14 reverses when the slack absorbs), not G → ∞.
- **N108 extension:** zg converges on 51/52 timestamps of 2019-03-31, including 19 of the 20 with heat surplus (H < 20.001 MW). The 52nd (23:45, H 6.24 MW, surplus) converges in 15 iterations and is flagged BAD only by the HS1 orientation formula; its restored HS1 −12.9248 equals MH1's −12.9248 within 6.4e-4 MW [R].
- **Does any solution exist? Yes, for all 338** zero-demand timestamps, under model-handling variant **MH1** (`hf_heat_solve.py --mh prune`):
  - Pipes on a bridge whose source-free side has zero total demand carry exactly zero flow (continuity; there is no driving injection in any loop inside). MH1 removes them and solves the remaining, unaltered equations; the removed pipes are re-inserted with m = 0 and T undefined (the m → 0+ limit is T → Ta, carrying no enthalpy).
  - MH1 removes 79 nodes in the 51-zero-node cases and 1 node (N108) in the 03-31 cases.
  - Converged: 338/338 in both conventions, vs 0/338 without MH1 (singular matrix, as in ts_scan). Outer iterations 9–18; mixing residual ≤ 1.4e-13 K; Ts_min 110.6–117.9 °C.
  - **HS1 < 0 in 294/338** (nodal −19.46 … +3.84 MW). The fixed CCHP 10 MW + HS2 10.001 MW exceed demand, so the slack absorbs heat [R][S].
  - Physically this is not an admissible operating point for a heat plant. A solution existing is not a valid case. The deferred CCHP/dispatch issue stays deferred; no given power was changed [U].
- Undetermined/caveats [S]:
  - Temperatures of stagnant nodes are undefined; any value is a convention.
  - In slack-absorbing states the return temperature at the slack is undefined in the model (no return inflow). The evaluator sets 70 °C; legacy (zg, 03-31 23:45) computes 68.07 °C. That moves the source-pipe flows by up to 6.4 t/h (3.7%), while HS1 agrees within 6.4e-4 MW. This convention needs a decision before summer states can become cases.

## 6. Other findings
- **HS1 orientation bug** (new; suggest DI-31): MAIN.m:391 computes HS1 from `m_pipeH(1)` in the *current* orientation, before the sign restore at L408–412 [F].
  - When pipe H1 is reversed (slack absorbing), the sign of the H1 term is wrong: 08-12 19:00 b gives HS1_H −0.589 vs restored −19.411 (MH1 −19.157).
  - In all 805 finite runs without a reversed H1 (every finite FAIL/REG30/HEAT503 run, 51 N108 runs, 2 ZERO5 runs), HS1_H equals the restored value exactly. All 6 discrepancies are slack-absorbing states with H1 reversed (5 ZERO5, N108 03-31 23:45). So the bug has never affected a heating-season result [R].
- Nodal vs enthalpy-exact slack power (DI-11 class):
  - in slack-absorbing states the nodal formula (Ts fixed at 120 °C) differs from the enthalpy-exact value by up to 0.32 MW (08-12 19:00: −19.157 vs −18.842);
  - in the heating season the difference is ~0.018 MW, as in DI-11 [R].
- The evaluator's "Newton" is decoupled (Newton hydraulics inside Picard on temperatures). Its outer loop has a heavy tail (106 iterations on 03-26 20:15). Its hydraulic Newton has a silent 50-step cap; it was never hit here (counted by the subclass) [R][F].

## 7. Conclusions
- **Fraction fixed by the reversal patch:** 16/20 = 80% (95% CI 58–92%) of the heating-season failures. On the whole heating-season sample, failures go 20/503 → 5/503, including 1 new failure (11-02 20:45).
- **Fraction solvable by the clean-room Newton:** 20/20 (CI 84–100%) of the failures and 503/503 of the heating-season sample. With MH1 zero-flow handling, also 338/338 zero-demand states, but those are not valid cases under fixed dispatch.
- **Recommended reference-v1 numerical change** [S]:
  1. Legacy heat loop + N04 (numerical_change) + ZG zero-flow guard (model_handling). ZG is bitwise-neutral in the heating season (30/30) and covers the 03-31 N108-only transition (51/52).
  2. Keep the default tolerance for comparability with the paper: the change vs the unmodified engine is ≤ 2.5e-4 MW HS1, below the 3-decimal print.
  3. A mandatory gate after every solve: cap flag, finiteness, and evaluator residuals (continuity ≤ 1e-3 kg/s and mixing ≤ 1e-2 K at default tolerance).
  4. On a gate failure, fall back to the decoupled Newton and label the result `solver=newton_fallback`. Expected coverage on the heating-season sample: 498 via the legacy loop + 5 via fallback = 503/503.
  5. Reporting fix: compute HS1 from sign-restored flows (MAIN.m:391 after L408–412).
  - Do not ship N04 alone: it leaves 4/20 failures and creates 1 new one.
  - Summer timestamps need the user's dispatch decision and a return-temperature convention for a sink slack before any solver result is a case.
- **Stage-2 research question (Readme "flow-method performance").** RQ-S2: on the IES134 heat network (104 nodes, 104 pipes, 1 loop) with DERIVED-LEGACY-INJECT inputs and fixed Demo dispatch, how do four methods compare in robustness, iteration count and time at equal accuracy?
  - Methods:
    - M0: legacy fixed point (unmodified);
    - M1: legacy + N04 + ZG;
    - M2: decoupled Newton (evaluator);
    - M3: unified Newton on (m, Ts, Tr) with an analytic Jacobian (to be written, about 150 lines).
  - Datasets:
    - D-H (primary): all 14,457 heating-season timestamps of 2019 (H ≥ 20.001 MW, no zero-demand node; 41.26% of 35,040). One run per timestamp, since heat is independent of WT/PV and Q.
    - Cost of D-H: M1 ≈ 14,457 × ~15 s / 24 slots ≈ 2.5 h on gpu-host; M0 ≈ 3+ h, because failures take 100–250 s; M2 ≈ 5 min single core.
    - Inside a 240-min run: D-H2000 = the 25 known failures (20 + 5 N04 failures) + 1,975 random timestamps (fixed seed). M0/M1 take ≈ 25 min each on 24 slots; M2/M3 under 2 min.
    - Stress set D-S, labelled model_handling MH1 and reported separately, not cases: 500 random summer timestamps, M2/M3 only.
  - Expected from this work: M0 failure ≈ 4.0% (CI 2.6–6.1%), M1 ≈ 1.0% (0.4–2.3%), M2 0/503 (upper CI 0.76%).
  - Pre-registered acceptance criteria:
    - A1 (per-solve correctness gate): finite; evaluator residuals continuity ≤ 1e-6 kg/s, mixing ≤ 1e-6 K on non-stagnant nodes, load power ≤ 1e-6 MW, loop ≤ 1e-9 relative. Tolerance-matched agreement with the M2 tight reference: |ΔHS1| ≤ 1e-6 MW and |Δm| ≤ 1e-6 t/h at tight tolerance (≤ 1e-3 MW / 1e-2 t/h for default-tolerance legacy runs).
    - A2 (robustness): failure rate with a Wilson 95% CI. Zero silent failures (gate fails without a flag) for any method proposed for reference-v1.
    - A3 (decision): adopt the Newton family as the reference-v1 heat solver if its upper CI is below M1's lower CI and it passes A1 on ≥ 99.9% of D-H. Otherwise keep M1 + gate + Newton fallback.
    - A4 (cost): report iterations and linear solves per solve (language-neutral), plus single-thread wall time within one language. Today's Octave loop costs ≈ 0.6 s per heat iteration because of O(n·m) interpreted loops, against 0.02 s per whole M2 solve in NumPy, so cross-language times are not evidence.
    - A5 (reproducibility/independence): the solved/failed split must agree on both servers. M3 must agree with M2 on REG30 to ≤ 1e-9 before use. M2 and the gate share code (O-05), so M3 is the independent check.

## 8. Artifacts and reproduction
- Output dir:
  - `hf_selection.json`;
  - tables `fail_table.csv`, `regression_table.csv`, `zero5_table.csv`, `zeroall_table.csv`, `heat503_table.csv`, `n108_table.csv`, `evaluator_fail20_digest.csv`;
  - `hf_summary.json`;
  - `data_heat_failures.tgz` (4.7 MB): every `hf_heat.json`, summary.json, MOD_NOTE.txt and exit.txt, the eval JSONs, the eval_sample residual summaries, job lists and launch logs.
- Code: `hf_select.py`, `hf_prepare.sh`, `hf_variants.py`, `hf_run_variant.sh`, `hf_launch.sh`, `hf_extract.py`, `hf_heat_solve.py`, `hf_eval_all.sh`, `hf_eval_ext.sh`, `hf_aggregate.py`. The HEAT503/N108 lists were made with the same prepare_runs.py call inline.
- Reproduce on gpu-host:
  1. `bash scan/hf_prepare.sh runs/heat_failures/hf_selection.json`
  2. `bash scan/hf_launch.sh runs/heat_failures/lists/all1.txt 24`
  3. `bash scan/hf_eval_all.sh`
  4. locally: `python -I hf_aggregate.py <extracted data> <out>`

## Risks / open questions
- REG30 tested only 30 converged timestamps; HEAT503 (483) found 1 regression that REG30 missed. A full-year N04 run could find more 4-cycles of the same small-reversed-flow type.
- ZG neutrality was shown on REG30 (30/30 bitwise). ZG was not run on FAIL/HEAT503; the zg2 job lists were prepared but not run.
- zg2/zg3 were probed on one summer case only. The claim "the legacy loop cannot be patched minimally for summer reversal patterns" is [S] from that probe plus the iteration-1 singularity analysis.
- The evaluator is the same-session clean-room code (O-05). Agreement to 7e-10 shows the same fixed point of the same equations, not physical truth.
- MH1 states have undefined stagnant-node temperatures. The return temperature of a sink slack is a convention (70 °C evaluator vs 68.07 °C legacy). The summer HS1 < 0 shows fixed dispatch is not a case; user decisions are needed.
- The gpu-host env now carries scipy 1.16.3 / pandapower 3.3.3, i.e. pandapipes changed it too, not only compute-host. The evaluator results that overlap with ts_scan are unchanged, but FC-05 env reconciliation should cover gpu-host as well.
- Server footprint: +143 MB in `gpu-host:~/code/ai4r-ies134/runs/heat_failures/`. It includes two probe dirs (ZERO5/zg2, ZERO5/zg3) and prepared but unrun dirs for FAIL/REG30 zg2.


## Key findings (structured)

- **HF1** (R) All 20 heating-season legacy heat-loop failures recur on the unmodified engine with the same class as ts_scan (15 CAP, 3 BAD, 2 NAN). The bitwise-neutral instrumentation shows a negative-conductance (G<0) phase in 20/20, and the pipe factor Fai > 1 in 20/20 (up to 3.2e235). — evidence: fail_table.csv; data_heat_failures.tgz FAIL/a, FAIL/ai hf_heat.json; gpu-host:~/code/ai4r-ies134/runs/heat_failures/FAIL/ — impact: Ties every heating-season failure to the DI-17 reorientation path (O-07).
- **HF2** (R) The N04 reversal-consistency patch (derived numerical_change) fixes 16/20 = 80% (95% CI 58-92%), each in 16-18 iterations (37 for 11-03 17:15). 02-06 16:45 converges in 17 iterations to HS1 20.18551 MW; tight N04 matches the evaluator to 2.9e-11 MW. DI-17 therefore causes the 16:45 failure. Its true state has only H9 reversed; the 5 reversed pipes reported by ts_scan came from the garbage state. — evidence: fail_table.csv b_/bt_ columns; eval/FAIL/A25_20190206T1645.json; MOD_NOTE.txt per run — impact: Causation for FC-03 is established. N04 is the main fix for heating-season failures.
- **HF3** (R+S) N04 leaves 4/20 failures (01-03 16:00 and 12-31 00:30 NaN with Fai up to 6.6e66; 03-29 16:45 a period-2 orientation cycle; 03-26 20:15 never settles). Across 503 heating-season timestamps it adds 1 new failure: 11-02 20:45 converged unmodified but N04 locks into a 4-cycle. Each of these has a small reversed flow in the true solution (0.08-0.50 t/h). Proposed cause, DI-17b: a negative flow enters the temperature step before the pipe is re-oriented ('orientation lag'). — evidence: hf_heat.json hist (hist_dmH, nrevH, maxFai_H); heat503_table.csv; evaluator smallest-|m| per case — impact: N04 alone is not sufficient for reference-v1: heating-season failures fall from 4.0% (2.6-6.1%) to 1.0% (0.4-2.3%), with 1/483 regression.
- **HF4** (R) The clean-room evaluator solver (decoupled: hydraulic Newton + linear thermal solve + outer Picard, not a unified Newton) converges on 20/20 failures and 503/503 heating-season timestamps. Residuals are <= 4.4e-11 kg/s and <= 1.6e-13 K. Outer iterations 8/10/106 and Newton steps 13/16/148 (min/median/max); wall time median 0.016 s. — evidence: eval/FAIL/*.json, eval/HEAT503/*.json, evaluator_fail20_digest.csv (eval_sample.sh path; reproduces the ts_scan digest for the 5 overlapping timestamps) — impact: These are algorithmic failures on solvable states. The evaluator solver is a viable fallback and the baseline for stage 2.
- **HF5** (R) Where N04 and the evaluator both converge, they agree at the stopping-rule level with default tolerance (<= 4.7e-3 t/h, 2.0e-4 MW; 498 HEAT503 pairs <= 5.0e-3 t/h, 2.2e-4 MW). With tight tolerance (1e-9) they agree to <= 7.2e-10 t/h, 3.2e-9 K and 3.5e-11 MW: the same fixed point. — evidence: hf_summary.json FAIL.b_vs_c0278_max / bt_vs_c0278_max; HEAT503.max_* — impact: Same equations, same solution. Not independent truth (O-05).
- **HF6** (R) Regression check: on 30 random converged timestamps N04 stays converged in 30/30. Because every unmodified run has a G<0 phase, N04 changes the iteration path in all 30: the converged state moves by <= 7.2e-3 t/h and 2.5e-4 MW, so the ~1e-9 target is not met at default tolerance. At tight tolerance N04 and the unmodified engine differ by <= 6.9e-10 t/h and 2.4e-11 MW (the fixed point is unchanged). Iterations: 16-18 with N04 vs 16-30 unmodified. ZG is bitwise equal to N04 in 30/30. — evidence: regression_table.csv; hf_summary.json REG30 — impact: N04 keeps the fixed point and moves results only by tolerance-level amounts (below the 3-decimal print).
- **HF7** (R+S+U) Zero-demand states: 338/338 have a solution under model-handling variant MH1, which removes source-free zero-demand bridge subnetworks (exactly zero flow) and leaves the remaining equations unaltered. Without MH1, 0/338 solve. In 294/338 the solution has HS1 < 0 (down to -19.46 MW): the slack absorbs the fixed CCHP + HS2 surplus. On the legacy side, N04 alone stops in a silent wrong state (125 K mixing residual). N04+ZG solves 51/52 of the N108-only 03-31 timestamps (zgt matches MH1 to 4.8e-10) but 0/4 summer cases. ZG2/ZG3 also give NaN: the temperature matrix is singular at iteration 1 (pass-through node 10, cancelling weights). — evidence: zeroall_table.csv, zero5_table.csv, n108_table.csv; eval/ZEROALL, eval/ZERO5, eval/N108 — impact: Resolves the 'undetermined' question in O-05/O-07: a solution exists, but under fixed dispatch it is not a valid case. The deferred CCHP issue stays deferred; no given power was changed.
- **HF8** (F+R) New legacy defect: MAIN.m:391 computes HS1 from m_pipeH(1) in the current orientation, before the sign restore at L408-412. HS1 is therefore wrong whenever H1 is reversed (08-12 19:00: -0.589 vs restored -19.411). It is exact in all 805 finite runs where H1 is not reversed. — evidence: MAIN.m:391, 408-412; hf_heat.json HS1_H vs HS1_restored across all runs — impact: Postprocessing fix for reference-v1; it matters only in slack-absorbing (summer/surplus) states.
- **HF9** (R+S) When the slack acts as a sink, its return temperature is undefined in the model. The evaluator uses 70 C; legacy computes 68.07 C. Source-pipe flows then differ by up to 6.4 t/h (3.7%) while HS1 agrees within 6.4e-4 MW. — evidence: N108 D25_20190331T2345 zg vs MH1 (Tr node 1, pipe 104 flows) — impact: A convention must be decided before summer or surplus states become cases.
- **HF10** (S) Recommended reference-v1 change: N04 + ZG in the legacy loop at default tolerance; a mandatory gate (cap flag, finiteness, evaluator residuals) with fallback to the decoupled Newton; and HS1 computed from sign-restored flows. Stage-2 question RQ-S2 compares M0 legacy, M1 N04+ZG, M2 decoupled Newton and M3 unified Newton on all 14,457 heating-season timestamps (or a 2,000-timestamp stratified set inside 240 min), with pre-registered gates A1-A5. — evidence: Sections 7 and 4 of the report; failure rates with Wilson CIs from heat503_table.csv — impact: Sizes the stage-2 'flow-method performance' alternative named in critic CF-15.

## Risks / open questions

- The ~1e-9 regression target is not met at default tolerance (<= 7.2e-3 t/h, 2.5e-4 MW). It holds only at tight tolerance. Whether tolerance-level shifts are acceptable for reference-v1 needs a decision.
- N04 introduced 1 new failure in 483 converged heating-season timestamps (11-02 20:45). A full-year run may reveal more 4-cycles of the same small-reversed-flow type; REG30 (30 timestamps) would not have caught this one.
- ZG neutrality was verified on REG30 only (30/30 bitwise). ZG was not run on FAIL/HEAT503. zg2/zg3 were probed on a single summer case; their job lists are prepared on the server but were not run.
- Summer/zero-demand solutions exist only under model handling MH1. Stagnant-node temperatures and the return temperature of a sink slack (70 vs 68.07 C) are conventions. HS1 < 0 in 294/338 shows fixed dispatch is not a valid case, so the user must decide on dispatch before summer timestamps are registered.
- The evaluator is same-session clean-room code (O-05). Agreement to 7e-10 shows the same fixed point of the same equations, not physical truth. A separately written unified Newton (M3) is needed as the independent check.
- The gpu-host ai4r-ies env also carries scipy 1.16.3 / pandapower 3.3.3 after the pandapipes install, not only compute-host. Evaluator results that overlap with ts_scan were unchanged, but FC-05 should reconcile gpu-host too.
- Server footprint +143 MB at gpu-host:~/code/ai4r-ies134/runs/heat_failures/ (legacy_ws.mat files, two zg2/zg3 probe dirs, prepared but unrun zg2 dirs). Local output 5.7 MB, of which data_heat_failures.tgz is 4.7 MB.
