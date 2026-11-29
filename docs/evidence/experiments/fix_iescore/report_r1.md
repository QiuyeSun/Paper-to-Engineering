<!-- saved by parent -->

iescore round 2: fixes of the independent review (track fix_iescore)
Date: 2026-10-25/26.

Code: <ROOT>/ai4r-ies134/iescore/ (package iescore 0.2.0). Not committed; the parent commits.
Reference data: <ROOT>/ai4r-ies134/cases/reference/iescore_legacy_abc1-4.json (118,608 bytes).
Report dir: <ROOT>/design_claude_2026-10-25/experiments/fix_iescore/
  scripts/ (make_reference, validate_legacy, t2_sample, year_census, lowload_gating, slotrun, run_year.sh),
  legacy_compare/, t2_sample/, year_sweep/, server_tests/.
Evidence tags: [F] file, [R] our run, [S] inference. Same-implementation caveat: agreement with the legacy Demo or the evaluator shows that the same equations are solved, not that they are physically true. The evaluator is only partially independent.

0. 中文摘要
- 独立评审的全部发现均已修复。
  - 每个结果都显式记录是否用了热/冷松弛阶梯及所在级别，不再从迭代次数推断。
  - 工况身份改为求解时按内容计算。任何给定功率、设定值、控制、拓扑或数据行与基准不同，即为 derived/<base>+<hash>，export-json 往返也适用。
  - 带上游来水的定功率热源改为混合节点（注入水温 Ts_set），能量守恒，并加了标志。
  - 门限与约定从 cases/gates_v1.yaml 读取，按其 1.1.0 的 convention_rules 执行，不再在适配器里写死。
  - 库内参考数据 119 KB，含 abc1–4 的默认和紧容差状态；公开克隆中（保留 legacy/ 时）legacy 回归测试不再跳过。
  - 其余中、低级问题也已修复：dc_ebm_local 收敛与饱和、提升平衡节点的有功、空门、BLAS 设置、npz 句柄、主机名、case9 来源说明。
- M3 扩展点已写成精确接口规范（HeatFlowSolver 文档、StateLayout、residual_vector、assemble_result、check_result）。测试中的 dummy 求解器只用 residual_vector 加 scipy root，就在四种变体下复现了解耦解，说明残差方程组是完整的。
- 复跑结果：
  - legacy abc1–4 与上一轮逐位一致（差值变化为 0）。
  - 分层抽样 200 时刻 × 两档做 T2：400/400 通过，最差比值 0.052。
  - 全年两档在 gpu-host 上 35,040/35,040 收敛。阶梯使用：legacy 8 次（L1 7、L2 1），corrected 14 次（L1 8、L2 6），冷网 0 次。关掉阶梯后，纯 M2 恰好在这 8/14 个时刻失败，全部是供暖季外循环停滞。
- 上一轮报告的错误陈述已更正（见 §2），包括：阶梯使用次数 3/10 应为 8/14；"T2 96/96 通过"只是样本结果；case9 不是 BSD-3。
- 上一轮遗留的 compute-hostode/gpu-host-tsode 杂散目录，根因已查明：zsh 把 "$h:code/..." 中的 ":c" 当作参数修饰符。本轮我同样误建了一次，已删除，之后改用 "${h}:" 写法。

1. Findings of the review and what was done

[medium] F1. Ladder use was under-reported, inferred from iteration counts, and could not be switched off.
- solve_thermal now records ThermalResult.ladder for every result: applicable, enabled, used, level (0 = requested strategy, k = LADDER[k-1], None = every level failed), strategy, outer_iterations_total, and one record per attempt.
- SystemResult.thermal_fallback holds this per carrier, including first-attempt convergence, iterations and message. Under dc_ebm_local it also counts over all heat solves.
- The record also appears in summary.json["thermal_fallback"], in the sweep columns h_/c_fallback_{enabled,used,level,strategy}, h_first_converged, h_outer_first and h_outer_total, and in the sweep's thermal_fallback_census.
- New switch: SolveOptions(thermal_fallback=False), CLI --no-thermal-fallback.
- Tests (test_iescore_fallback.py):
  - two synthetic rings that need level 1 and level 3;
  - ladder off;
  - all levels failed;
  - the system, summary and sweep columns;
  - other solvers (no ladder);
  - the year states with IESCORE_NPZ.

[medium] F2. "T2 96/96" was generalised, and legacy low-load summer states fail T2-HC-GLOBAL.
- Cause confirmed [R]: all 18 legacy timestamps with heat load < 0.44 MW (0.30–0.43 MW) fail under the committed 1.0.1 gates.
  - The exact-convention balance is 4.38e-4 MW. That is the 0.278 vs 1/3.6 loss gap.
  - In the legacy convention the same states balance to ≤ 3.4e-14 MW.
- Fix: convention-aware gating.
  - convention_rows recomputes H8/C8 with the evaluator's own library in the 0.278 convention for legacy states, and the gas pipe law in the corrected convention for exact states.
  - The 200-timestamp sample now passes 400/400.

[medium] F3. Case identity survived changed powers, controls, JSON edits and API edits.
- New module identity.py with a per-component sha256 fingerprint. It covers:
  - the electric bus/gen/branch tables;
  - gas nodes, pipes and parameters;
  - heat/cold phi (slack entry ignored), pipes and parameters;
  - every device list (names excluded);
  - the control.
- Identity is computed at solve time (res.identity) and used in summary.json, result_label, the sweep and compare.
- Identity rules:
  - The base identity holds only if every component equals the base. Otherwise the case is derived/<base>+<12-hex hash of the changed components>, with the list of changes.
  - On JSON load, a stored "identity" field is dropped.
  - For legacy/asis/abcK, the base fingerprint is rebuilt from the legacy files, and a tampered stored fingerprint is ignored.
  - Input rows edited after abc_inputs()/dataset_inputs() are detected.
  - A dataset point has base derived/legacy-inject/<ts>/<wtpv>/<q_rule>. A JSON case without a base is unregistered/<name>+<hash>.
- Tests: 21 identity tests.

[medium] F4. Stray compute-hostode/gpu-host-tsode directories.
- They were already gone when this round started.
- Root cause: zsh's ":c" modifier in "$h:code/...". I recreated them once (outside the repo) and deleted them.
- All later syncs use "${h}:" and were checked with an rsync --checksum dry run.

[medium] F5. A fixed-power source with supply inflow lost energy.
- Such a source is now a mixing node with its injection at Ts_set. Sources without supply inflow stay pinned at Ts_set, unchanged.
- Flag: source_with_supply_inflow.
- Ring tests: energy gap ≤ 1e-9 MW.
- IES-134 is unaffected: no such state over the year, and abc1–4 are bitwise unchanged.

[medium] F6. Regression tests depended on .mat files outside the repo.
- New in-repo file cases/reference/iescore_legacy_abc1-4.json (119 KB) with provenance, terms and tolerance basis. It equals its source .mat files bitwise.
- Newly tested:
  - MH1 on a derived summer state, with the reduced evaluator workspace;
  - the ladder;
  - sweep with 1 and 2 workers, the npz path and slots, using a tiny npz built at test time;
  - compare.py.
- No workbook rows were vendored into the repo.

[low]
- dc_ebm_local: the loop's convergence is part of `converged`; saturated, HS1_minus_base_MW and control_saturated are reported.
- Promoted slack now takes the P balance: case9 gives 71.641 MW instead of 72.3.
- Vacuous gates are reported as NOT_EVALUATED.
- IE4 reworded, and analysis.json regenerated.
- BLAS thread settings applied before the pool is created; npz files closed after reading.
- Host name is opt-in.
- MATPOWER notice: MATPOWER's own licence says its case files are not BSD. Added examples/NOTICE-case9.txt with provenance; the root NOTICE should point to it.
- pkill check: the ref_v1 code has no Python multiprocessing, and its legacy_Y25 census around 01:00–01:45 is complete (35,040 rows, EXIT=0). No evidence that anything was hit.

[info] thermal_residuals is now the complete equation set: supply and return pins, mixing, and supply_kind/return_kind. The _hydraulic docstring is fixed.

Also fixed:
- Tests renamed to test_iescore_*.py. The old names collided with evaluator/tests basenames.
- conftest.py replaced by iescore_testkit.py. A conftest here shadowed methods/vsi2019's conftest in root runs.
- The legacy Demo path is now $IES134_DEMO_DIR, then $AI4R_LEGACY_DIR, then <repo>/legacy/demo_mef; legacy_available() reports whether it is there.
- find_evaluator search order: explicit, env, repository, installed.
- iescore.slots.SlotPool implements the host-wide slot convention; sweep --use-slots.

2. Corrections to the round-1 report

a. Ladder use: 8 legacy (L1 7, L2 1) and 14 corrected (L1 8, L2 6; the same in CFG v2026), cold 0. Not 3/10. 2019-01-08 00:00 used the ladder only in the corrected profile. The old code gives identical results on these states, so this was a counting error, not a different solver.

b. IE1 (the 2019-03-29 00:15 failure) holds for the legacy profile only; the corrected profile converges there at level 0 (15 iterations).
- Plain M2 fails on these 8 legacy timestamps: 01-04 01:45, 01-16 15:00, 03-14 08:45, 03-18 22:00, 03-29 00:15, 11-12 12:30, 12-01 03:45, 12-02 04:00.
- Plain M2 fails on these 14 corrected timestamps: 01-04 01:45, 01-08 00:00, 03-03 10:30, 03-14 08:45, 03-18 15:45, 03-18 22:00, 11-02 06:30, 11-10 14:30, 11-12 12:30, 12-01 03:45, 12-02 04:00, 12-06 22:15, 12-19 05:00, 12-24 15:45.
- All are heating-season stalls detected by the stall detector.

c. "T2 96/96" was a sample result. The "1.35x margin" was a convention mismatch, not a margin.

d. "HS1 > 0 in the heating season" holds by construction of the classifier. It is a consistency check; the minimum is 1.147/1.148 MW.

e. The README identity claim was false (now fixed by F3).

f. The thermal_residuals claim was incomplete (now fixed).

g. case9 is not BSD-3.

h. The legacy tests no longer skip.

i. The 41 ms vs 34 ms timing difference comes from host load.

j. The source energy conservation claim was not general (now fixed by F5).

3. Re-runs

3.1 Legacy abc1–4 vs Octave: identical to round 1.
- Default tolerance: heat 4.0e-3 t/h, gas f 5.9e-3 m3/h, HS1 3.6e-5 MW, V 2.3e-9. These differences are the legacy stopping error.
- Tight tolerance: V 1.2e-14, θ 1.0e-12°, heat m 4.8e-10 t/h, T 1.2e-11 K, gas P 5.1e-11 kPa, gas f 5.3e-9 m3/h. The exceptions G78/G87 (1.6e-7) match the legacy state's own residual.

3.2 T2 on 200 stratified timestamps (gpu-host, gates_v1 1.1.0).
- Strata: 16 ladder states, 18 low-load, 19 surplus, 147 by month × class.
- Result: 400/400 pass; worst ratio 0.052 (T2-E-GLOBAL). No failures, so no failure causes to report.
- The shared and built-in gate engines agree on 400/400.
- For comparison, the 1.0.1 gates fail 18/18 low-load legacy states, from the convention gap.

3.3 Full year on gpu-host (≤ 24 processes, slots):

| Configuration | Converged | Ladder used | Plain M2 converged |
|---|---|---|---|
| legacy DEMO v2025 | 35,040 | 8 | 35,032 |
| corrected DEMO v2025 | 35,040 | 14 | 35,026 |
| corrected CFG v2026 | 35,040 | 14 | – |

- The plain-M2 failures are exactly the first-attempt failures.
- MH1: 20,640.
- Dispatch-invalid: 20,557 (20,552 MH1 + 5 surplus).
- Heating classifier: 14,381.
- Source inflow: 0.
- All identities are derived/legacy-inject.
- Solve time: 34 ms mean, 54 ms p99, 0.55 s max.
- A re-run with the final code is identical on 3 × 35,040 rows.

3.4 Tests
- Local iescore: 120 passed, 2 skipped. Local root: 504 passed, 37 skipped.
- compute-host iescore (with IESCORE_NPZ): 122 passed, 0 skipped. compute-host root: 522 passed, 12 skipped.

4. M3 interface
- HeatFlowSolver contract: active_network, StateLayout (n_p + 3n_a − 1 unknowns), thermal_residuals/residual_vector (a square system), assemble_result, check_result, no_ladder, register_solver/unregister_solver, SolveOptions(thermal_solver=...). The ladder applies to 'decoupled' only.
- A dummy scipy-root solver in the tests reproduces the decoupled solution to < 1e-8 in four variants: mix, fixed with 0.278, a pass-through source, and cooling. It also runs through SolveOptions on the toy case.
- check_result passes at 1e-9 on IES134 abc1 (both profiles) and on an MH1 state.

5. Gates
- Read from cases/gates_v1.yaml (or --gates / AI4R_GATES). The embedded 1.1.0 mirror is used only if the file is unavailable, and the result is labelled when it is.
- State conventions come from profile_conventions, or from matching model_conventions. Anything that matches neither is 'mixed' and is reported not evaluable.
- Convention rows take their evaluator settings and tags from the YAML.
- The engine is the shared validate_cases.apply_t2_gates, with a built-in copy of the same rules as fallback.
- An applicable gate with no rows is NOT_EVALUATED.
- No hard-coded adaptations remain.

6. Server cleanup
- My work/fix_iescore directories were deleted on both servers (32 MB and 201 MB). Summaries are kept in the report directory.
- Slot files were left in place.
- build_python_engine on gpu-host was left untouched.

7. Open
- Windows is untested.
- The legacy 'fixed' convention at non-leaf loads is kept intentionally, and flagged.
- The ladder thresholds are heuristics.
- gates_v1 1.1.0 is still being edited by the integration track.

## Tests

Local macOS (Python 3.9.12):
- iescore/: 120 passed, 2 skipped. pandapower is broken in the local conda, and IESCORE_NPZ is not set. With IESCORE_NPZ set: 120 passed, 1 skipped.
- Repository root (python3 -m pytest -q): 504 passed, 37 skipped.

compute-host (ai4r-ies-core, Python 3.11.17; repository snapshot verified by rsync checksum, run under host slots):
- iescore/tests with IESCORE_NPZ: 122 passed, 0 skipped.
- Root: 522 passed, 12 skipped.

Validation runs:
- Legacy abc1–4 vs Octave (default and tight tolerance): identical to round 1.
- T2 on 200 stratified timestamps × 2 profiles: 400/400 pass, worst ratio 0.052. The shared and built-in gate engines agree on 400/400. Under the convention-blind 1.0.1 gates, 18/18 low-load legacy states fail (cause: the convention gap).
- Full year on gpu-host: 35,040/35,040 converged in each of legacy/DEMO, corrected/DEMO and corrected/CFG v2026.
  - Ladder census: legacy 8 (L1 7, L2 1), corrected 14 (L1 8, L2 6).
  - Plain M2: 35,032 / 35,026 converged; the failures are exactly the ladder states.
  - A re-run with the final code is identical on 3 × 35,040 rows.

## Not fixed

- Windows still untested (pure Python; slots module has an msvcrt branch)
- legacy 'fixed' load-return convention still non-conservative at non-leaf loads by design (flagged; IES134 loads are leaves)
- ladder/stall-detector thresholds remain heuristics; plain M2 fails on 8 legacy / 14 corrected heating-season states (RQ-A baseline)
- root NOTICE (outside this track's directories) should reference iescore/iescore/examples/NOTICE-case9.txt - left to the integration track
- gates_v1.yaml 1.1.0 is an in-progress working-tree edit of the integration track; the built-in gate engine implements the 1.1.0 field names, the shared engine follows later changes
- gpu-host work/build_python_engine (previous round, 95 MB incl. the only gpu-host npz copy) left untouched for the parent to decide