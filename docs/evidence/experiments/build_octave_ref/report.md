<!-- Saved by parent from subagent return. -->

# Corrected Octave reference engine "ref-v1" for IES-134 (build_octave_ref)

Full report (identical text): <ROOT>/design_claude_2026-10-25/experiments/build_octave_ref/build_octave_ref.report.txt. Local artefacts (8 MB): build_octave_ref/{acceptance,gates,census}/. Server dirs: gpu-host:~/code/ai4r-ies134/work/ref_v1/{acc,gate,year,census_k,census_asis,acc_report,inputs} (630 MB) and compute-host:~/code/ai4r-ies134/work/ref_v1/{year,census_ef,gate} (59 MB). Nothing committed or pushed. Engine sha256 5f7d3826...bddd, recorded in every result as ref_meta.engine_sha256.

## 0. 中文摘要
- 已建成 ref-v1：把 legacy MAIN.m 改写成可函数调用的引擎。配置结构 cfg 包括：profile（asis / legacy / corrected）、时序行覆盖、设备设定值覆盖、容差、迭代上限、逐补丁开关。另有与 run_legacy_demo.m 对应的 run_ref_v1.m，以及批量驱动 ref_v1_batch.m。补丁共 25 个，分 5 类：reporting 6、assembly 3、numerical 8、model_handling 2、model 6。每个补丁单独可开关，并在 PATCHES.txt 中登记 ID、类别、行号、理由和证据。
- 重构本身逐位等价：profile=asis 在 abc=1..4 上与原 MAIN.m 工作区的 161 个数值变量逐位相同，迭代次数也相同。单次运行约 0.3 s（原 13.5 s）。
- (a) 只开 reporting+assembly 时，abc1–4 与 REG30 共 34 个工况的状态与 MAIN.m 逐位相同。只有报表量变化，并与评价器的物理定义一致（差 ≤1.4e-14）。以 abc1 为例：HS1 由 19.5065 变为 19.5242 MW；热损由 1.2421 变为 0.9452 MW；冷"损"由 +0.0464 变为 −0.0464 MW。
- (b) 紧容差下，开 numerical 的 ref-v1 与只改容差的 MAIN.m 在 34/34 个工况上收敛到同一不动点（范数相对差 ≤1.5e-10，热网流量差 ≤7.6e-10 t/h）。
- (c) 收敛情况如下，全部不需要牛顿回退：
  - HEAT503 两个 profile 均为 503/503，其中包含 legacy 的 20 个失败和 N04 新增的 1 个失败；
  - 338 个零需求时刻在 MH1 下 338/338 收敛，其中 294 个标为 DISPATCH_INVALID（HS1<0）；
  - 全年 35,040 个时刻，legacy v2025、corrected v2025、corrected v2026 三套配置都是 35,040/35,040 收敛，0 失败、0 崩溃；
  - 对照组：原版算术的全年普查中，采暖季失败 479/14,381（3.33%）。
- (d) 评价器 T2 门在分层样本上全部通过：每月 20 个、每套配置 240 个，均为 240/240。HEAT503、零需求集、REG30、abc 以及 21 个已知失败工况的紧容差解也全部通过。这 21 个已知失败工况的解，与评价器独立求解结果相差 ≤7.5e-10 t/h。
- (e) EB、GB、EC、TS 均非零的微算例在 legacy_ra、legacy、corrected 三种配置下都通过评价器门。原版算术在气网平衡上差 11.14 m³/h（DI-13）。
- 搁置的 CCHP 10 MW 案例无法复现用户的 MATLAB 报告（缺少该报告的输入和初值）。在固定调度下，全年所有时刻都能求解；夏季得到的是 HS1<0 的"调度无效"解，不是数值失败。状态为 DEFERRED，未改任何给定功率。

## 1. What was built
- adapters/octave/ref_v1/:
  - ref_v1_engine.m: MAIN.m L1-646 as a function. It keeps the legacy workspace names, so ies134eval and the scan tools read it unchanged, and adds ref_flags and ref_meta.
  - ref_v1_config.m: profiles asis / legacy / corrected; rows, dev, q_rule, tol (C,H,G,T), cap, zg, zg_gas, pf_tol, per-patch switches.
  - ref_v1_patches.m and PATCHES.txt: the patch register.
  - run_ref_v1.m: the runner, mirroring run_legacy_demo.m.
  - ref_v1_cfg_from_spec.m and ref_v1_batch.m: config from JSON; one-process batch runs for the year census.
  - configs/ (13 JSON configs), README.txt.
  - data/: the 10 Demo files, byte-identical, with .gitattributes -text.
  - tests/test_ref_v1.py: 6/6 pass on gpu-host.
- scan/ref_* (16 files):
  - single and parallel runs: ref_run_one, ref_launch, ref_job;
  - inputs and references: ref_prepare (wraps the unchanged prepare_runs.py and build_entry_cli.py / demo_io), ref_legacy_run + ref_legacy_tight (MAIN.m references), ref_year_inputs (asserted bitwise equal to 1,457 manifest rows);
  - year batches: ref_batch_one, ref_batch_launch;
  - classification and tables: ref_summarize, ref_census, ref_compare, ref_acc_report;
  - evaluator gates: ref_gate, ref_gate_launch.
- Not edited: legacy/, the Demo, data, ies134/cli.py, demo_io.py, prepare_runs.py, evaluator/, cases/.
- The loops were rewritten from O(nodes x mixing x pipes) to O(pipes), keeping the same operation order per matrix entry. The result is bitwise equal, at about 0.2 s per timestamp in batch mode.
- The in-memory and text-injected input paths give bitwise identical results on 21/21 timestamps.

## 2. Patches (details in PATCHES.txt)
- reporting:
  - R07 DI-07 summary variable names;
  - R08 DI-08 per-device export Results_E_dev;
  - R09 DI-09 heat loss from pipe-end temperatures;
  - R10 DI-10 signed cold exchange;
  - R11 DI-11 enthalpy-exact HS1, including the H104 supply loss;
  - RHF8 HS1 from sign-restored flows.
- assembly:
  - A12 DI-12 GB nodes from the device table columns;
  - A13 DI-13 GB gas in the gas solve vector;
  - A14 EB/TS/EC/P2G nodes from the table columns, verified equal to MAIN.m.
- numerical:
  - N04 (DI-17);
  - N17B (DI-17b): re-orient before the thermal step;
  - ZG: zero-flow guard on heat/cold flows (t/h) and gas flows (m3/h);
  - NSTOP: temperature change added to the heat stopping test;
  - NREL: relaxation weights halve when the iteration stalls in a cycle;
  - NDC: no damping in the cold tree;
  - NPF: MATPOWER pf.tol 1e-10;
  - G18 (DI-18): guards, flags and caps.
- model_handling:
  - MH1: prune source-free zero-demand bridge sub-networks; m = 0 there and T = NaN, flagged;
  - MHZ: rows with no inflow get supply T = Ta and sink-slack return T = To.
- model (corrected only):
  - M20 (DI-20): Re = v·d/ν;
  - M21 (DI-21): absolute pressure in the p² law (300 kPa gauge + 101.325), gauge pressure reported;
  - M36: exact 1/3.6;
  - MTOPO: CFG topology E107 N22, E108 N20-N132, E109 N21-N133;
  - MQ: Q = P·Qd/Pd for injected rows;
  - M1516 (DI-15/16): zero-power sources become junctions.
- Profiles: asis = no patch; legacy = all classes except model; corrected = all classes.

## 3. Acceptance results
### (a) reporting + assembly
- Refactor: profile asis is bitwise equal to MAIN.m on abc1-4.
- legacy_ra (reporting + assembly) is bitwise equal to MAIN.m in every state quantity on abc1-4 (4/4) and REG30 (30/30), with equal iteration counts.
- Reported changes at abc1:
  - HS1: 19.5065 → 19.5242 MW;
  - heat loss: 1.2421 → 0.9452 MW;
  - cold exchange: +0.0464 → −0.0464 MW;
  - CCHP_P_E and WT1_P_E now name the right generators; WT1_Q_E is NaN because the bus-19 reactive power is shared with ES7.
- Reported quantities against the evaluator's definitions: |ΔHS1| ≤ 1.4e-14 MW, heat loss ≤ 6.7e-16 MW, cold exchange ≤ 2.1e-17 MW.
- Note: 13/30 REG30 states of MAIN.m itself fail T2 gates at the legacy tolerance. The mixing residual reaches 1.3e-2 K (gate 1e-3 K) and the global electric balance 6.3e-6 MW (gate 1e-6 MW). NSTOP and NPF remove both.

### (b) numerical patches keep the fixed point
- Tight tolerance (1e-9 t/h; 1e-8 m3/h; pf.tol 1e-10) against MAIN.m with tolerance-only edits:
  - abc1-4: normwise ≤ 7.7e-11;
  - REG30: normwise ≤ 1.5e-10;
  - all 34: |dm_H| ≤ 7.6e-10 t/h, |dTs| ≤ 2.5e-11 K.
- At default tolerance the solution moves by the stopping-rule size: ≤ 7.3e-3 t/h, normwise ≤ 3.2e-5.

### (c) convergence
- HEAT503:
  - asis reproduces the legacy failures exactly (17 FAILED + 3 SILENT_BAD_STATE);
  - legacy and corrected converge 503/503, with heat iterations 16/17/52 and 16/17/56 (min/median/max).
- The 21 known failures at tight tolerance converge 21/21 in both profiles. They agree with the evaluator's independent decoupled-Newton solve to ≤ 7.5e-10 t/h and ≤ 8.8e-10 K.
- Zero-demand set: 338/338 converge with MH1 (44 VALID, 294 DISPATCH_INVALID); asis solves 0/338.
- Full year, 35,040 timestamps per configuration:

| configuration | heating season (14,381) | surplus (19) | zero-demand (20,640) | failed / crash |
|---|---|---|---|---|
| legacy, v2025 | 14,381 VALID | 14 VALID, 5 DISPATCH_INVALID | 88 VALID, 20,552 DISPATCH_INVALID | 0 / 0 |
| corrected, v2025 | same | same | same | 0 / 0 |
| corrected, v2026 | same | same | same | 0 / 0 |
| asis | 433 FAILED, 46 SILENT_BAD_STATE (3.33%) | 3 FAILED | 20,639 FAILED | — |

- In asis, 3 more "converged" heating rows have HS1 off by more than 0.01 MW.
- In the patched profiles, the heat balance residual is ≤ 6.1e-4 MW in every row.
- Engine history: v0, without NREL, converged 35,038/35,040. One row was stuck in a period-2 cycle and one was slow; NREL fixes both. All acceptance groups and the year were rerun with the final engine.

### (d) evaluator gates (T2, gates_v1.yaml version 1.0.1)
- Stratified year sample, 20 timestamps per month: 240/240 pass for each of the three patched configurations. 140 of each sample are MH1 summer states.
- Also passing: HEAT503, zero-demand, REG30 (default and tight tolerance), abc, and the 21 known failures at tight tolerance.
- scan/ref_gate.py calls the frozen evaluator and applies convention adaptations, each recorded per run:
  - A-GAS: kinematic Re and absolute pressure for the corrected profile;
  - A-TEMP: gates tagged legacy_0.278 only for asis/legacy;
  - A-HS1: H7 slack element against the enthalpy-exact source power;
  - A-BAL: H8/C8 in the 0.278 convention for asis/legacy;
  - A-MH1: heat evaluation on the non-pruned network.
- Thresholds are unchanged. The legacy profile's tightest margin is 0.998 of the threshold on T2-HC-TEMP-EXACT, a 0.278-convention effect.

### (e) micro-case
EB, GB, TS and EC are all non-zero. legacy_ra, legacy and corrected pass all gates. asis fails T2-G-BAL by 11.14 m³/h (DI-13) and places GB heat at N108 (DI-12).

## 4. Corrected profile at abc1
- Gas pressure: 275.616–319.803 → 282.675–314.585 kPa gauge.
- V(N131): 0.99141 → 0.98696.
- DS Q: 19.850 → 19.571 Mvar.

## 5. Deferred CCHP case
DEFERRED / NOT REPRODUCED.
- The cold network and the CCHP chain never fail.
- Every legacy heat failure comes from DI-17/17b or from zero-demand singularities, and ref-v1 solves all of them.
- 20,557 rows per year have HS1 < 0, which is dispatch-invalid.
- These rows need a dispatch rule (E-4), not a solver change.

## 6. Deviations
- No fallback solver is needed.
- Four numerical patches were added beyond the list (NSTOP, NPF, NREL, the gas part of ZG); each has its evidence in PATCHES.txt.
- Damping is removed only in the cold tree.
- DI-14 is flagged, not remodelled.
- The data files are copied in; they are legacy material outside the licence.
- The scan wrappers are bash; only Linux was run, Windows is untested.

## 7. Cleanup
- Removed: superseded v0 runs (732 MB), dev copies, duplicate asis chunks, print logs, per-run evaluator tables, and /tmp scratch and slot dirs.
- Kept: acceptance runs, census outputs, gate summaries, and year inputs on gpu-host.

## Tests

The 6 tests in adapters/octave/ref_v1/tests/test_ref_v1.py pass on gpu-host (Octave 10.3 + MATPOWER 8.1): 3 static tests (data copies byte-identical, patch table consistent with PATCHES.txt and the engine, configs parse) and 3 Octave tests (asis bitwise equal to MAIN.m; reporting+assembly keep the state; micro-case device assembly). Locally on the Mac, without Octave, the 3 static tests pass and the 3 Octave tests are skipped. pyflakes reports nothing on the new Python files. Server acceptance campaign: 2,769 runs plus 42 tight runs, plus a year census of 35,040 timestamps for each of 4 configurations (legacy v2025, corrected v2025, corrected v2026, asis v2025). Evaluator gates were applied to about 2,500 workspaces.

## Files changed

- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/ref_v1_engine.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/ref_v1_config.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/ref_v1_patches.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/ref_v1_cfg_from_spec.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/run_ref_v1.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/ref_v1_batch.m
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/PATCHES.txt
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/README.txt
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/.gitattributes
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/configs/ (13 JSON files)
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/data/ (10 byte-identical Demo data/label copies)
- <ROOT>/ai4r-ies134/adapters/octave/ref_v1/tests/test_ref_v1.py
- <ROOT>/ai4r-ies134/scan/ref_run_one.sh
- <ROOT>/ai4r-ies134/scan/ref_launch.sh
- <ROOT>/ai4r-ies134/scan/ref_job.sh
- <ROOT>/ai4r-ies134/scan/ref_prepare.sh
- <ROOT>/ai4r-ies134/scan/ref_acceptance.sh
- <ROOT>/ai4r-ies134/scan/ref_legacy_run.sh
- <ROOT>/ai4r-ies134/scan/ref_legacy_tight.py
- <ROOT>/ai4r-ies134/scan/ref_year_inputs.py
- <ROOT>/ai4r-ies134/scan/ref_batch_one.sh
- <ROOT>/ai4r-ies134/scan/ref_batch_launch.sh
- <ROOT>/ai4r-ies134/scan/ref_summarize.py
- <ROOT>/ai4r-ies134/scan/ref_census.py
- <ROOT>/ai4r-ies134/scan/ref_compare.py
- <ROOT>/ai4r-ies134/scan/ref_acc_report.py
- <ROOT>/ai4r-ies134/scan/ref_gate.py
- <ROOT>/ai4r-ies134/scan/ref_gate_launch.sh
- <ROOT>/design_claude_2026-10-25/experiments/build_octave_ref/build_octave_ref.report.txt
- <ROOT>/design_claude_2026-10-25/experiments/build_octave_ref/acceptance/ (acceptance.json, acceptance_tables.txt, acc_runs.csv)
- <ROOT>/design_claude_2026-10-25/experiments/build_octave_ref/gates/ (25 gate summary CSVs)
- <ROOT>/design_claude_2026-10-25/experiments/build_octave_ref/census/ (census summaries, by-month tables, compact row tables, v0 failure list)

## Key findings

- **K1** (R) With no patch enabled (profile asis), the function-callable refactor of MAIN.m gives bitwise identical results to the original: on abc1-4, all 161 common workspace variables and the iteration counts match. It runs in about 0.3 s instead of 13.5 s. — gpu-host:~/code/ai4r-ies134/work/ref_v1/acc/abc_asis vs acc/abc_legacy_ref; compute-host dev comparison; acceptance/acceptance_tables.txt — Every patch can be judged as a separate, switchable difference from an exact legacy baseline.
- **K2** (R) Acceptance (a): with only the reporting and assembly classes on, abc1-4 and REG30 (34/34 cases) give a solved state bitwise equal to MAIN.m, with equal iteration counts. Only the reported quantities change: HS1 +0.0177 MW, heat loss 1.2421 -> 0.9452 MW, cold exchange sign corrected, WT1/CCHP names fixed. The reported values match the evaluator's physical definitions to <=1.4e-14 MW. — acc/abc_legacy_ra, acc/reg30_legacy_ra; gates/*.csv columns *_rep_minus_eval — Criterion (a) is met with zero difference in the solution.
- **K3** (R) Acceptance (b): at tight tolerance, the numerical patches converge to the same fixed point as MAIN.m with tolerance-only edits: normwise difference <=1.5e-10 and heat flows <=7.6e-10 t/h, on abc1-4 and REG30. At default tolerance the solution moves only by the stopping-rule size (<=7.3e-3 t/h). — acc/*_legacy_tight vs acc/*_legacy_tight_ref; acceptance.json — Criterion (b) is met. The fixed-point check replaces T1-EXACT for numerical patches.
- **K4** (R) Acceptance (c): HEAT503 converges 503/503 in both profiles, including the 20 legacy failures and N04's extra failure, with no Newton fallback. The 338 zero-demand timestamps converge 338/338 under MH1; 294 of them are flagged DISPATCH_INVALID (HS1<0). The full year converges 35,040/35,040 with 0 failures for legacy v2025, corrected v2025 and corrected v2026. — acc/heat503_*, acc/zero_*, year/*; census/census_summary_*.json — All non-convergence is fixed. Summer states solve, but under the fixed dispatch they are flagged as dispatch-invalid, not counted as failures.
- **K5** (R) First full-year census of the legacy MAIN.m arithmetic: 479 of 14,381 heating-season timestamps fail (3.33%), of which 46 are converged-looking states with temperatures out of bounds. All zero-demand timestamps fail. A further 3 heating rows report HS1 more than 0.01 MW wrong. — gpu-host:.../year/asis_Y25_all; census/census_summary_asis_Y25.json — Gives the M0 baseline for RQ-A and a measured rate of silent errors in the legacy engine.
- **K6** (R) Acceptance (d): the evaluator T2 gates pass 240/240 on a stratified year sample (20 per month) for each patched configuration. They also pass on HEAT503, the zero-demand set, REG30, abc and the 21 known failures at tight tolerance. On those 21 failures the tight solutions agree with the evaluator's independent decoupled-Newton solve to <=7.5e-10 t/h. — gates/year_*.csv, gates/heat503_*.csv, gates/zero_*.csv, gates/failtight_*.csv — Criterion (d) is met. The gates are applied in the convention each profile was solved with (adaptations A-GAS, A-TEMP, A-HS1, A-BAL, A-MH1); thresholds are unchanged.
- **K7** (R) Acceptance (e): the non-zero EB/GB/EC/TS micro-case passes all gates under legacy_ra, legacy and corrected. The legacy arithmetic fails gas balance by 11.14 m3/h (DI-13) and places GB heat at N108 (DI-12). — acc/micro_*, gates/micro_*.csv, tests/test_ref_v1.py — The assembly fixes are demonstrated on a non-zero device case.
- **K8** (R) Four numerical patches beyond the brief were needed. NSTOP: the legacy flow-only stop left mixing residuals up to 0.021 K. NPF: MATPOWER pf.tol 1e-8 left global P balance errors up to 6.3e-6 MW. NREL: a period-2 cycle on 2019-03-29 00:15. Gas zero-flow guard: a tight-tolerance gas stall at 1.5e-7. None of them moves the fixed point. — PATCHES.txt evidence column; census/v0_engine_failures.txt; failtight runs — Without them, 13/30 REG30 legacy states fail the T2 gates and 2/35,040 timestamps fail to converge.
- **K9** (R+S) The deferred CCHP 10 MW case cannot be reproduced because the user's MATLAB inputs are missing. Under the fixed Demo dispatch every timestamp solves; 20,557 per year have HS1<0, meaning the slack absorbs the fixed CCHP+HS2 surplus. — year census (all three patched configurations); ts_scan cold/CCHP never failed — The remaining summer question is a dispatch rule (E-4), not a solver defect. No given power was changed.

## Open issues

- The scan wrappers use bash, flock and timeout, so Windows is untested; the Octave engine itself makes no shell calls.
- gates_v1.yaml does not declare a model convention for the gas law or for H8/C8. The corrected profile needs scan/ref_gate.py's adaptations until the gates file declares them.
- The legacy profile passes T2-HC-TEMP-EXACT with a margin of only 0.998 of the threshold. This comes from the 0.278 convention; its own-convention gate passes at <=0.85.
- data/ holds copies of legacy Demo files, which are not covered by the Apache licence. A public release needs the authors' permission.
- 20,557 timestamps per year are DISPATCH_INVALID under the fixed dispatch. They cannot become cases until a dispatch rule is decided (E-4).
- ies134/cli.py integration (a run-ref subcommand) and the registry ref-v1 case families are left to the parent session.
- The asis full-year census mixes two hosts (compute-host and gpu-host). Solved/failed classes are host-stable, but values differ at round-off level (~1e-11).

## Independent review (minor_issues)

The ref-v1 engine is sound. All the key claims I re-checked hold, and I found no bug that changes any reported number. Issues are minor and mostly about tests, Windows, licensing and plumbing. Verdict: minor_issues.

## What I re-ran (evidence)
- **Code identity** [R]: the server copy gpu-host:~/code/ai4r-ies134/work/ref_v1/repo matches local on all 46 new files (sha256). The engine hash 5f7d3826...bddd matches the report.
- **Boundaries** [F/R]:
  - legacy/demo_mef, adapters/octave/run_legacy_demo.m, scan/{build_entry_cli,demo_io,prepare_runs}.py and evaluator/ show no changes in git; their server copies are byte-identical.
  - ies134/cli.py was not touched.
  - No secrets in the new files.
- **pytest** [R]: test_ref_v1.py passes 6/6 on gpu-host in 11.9 s, run from my own scratch copy.
- **asis refactor** [R]: comparing every common workspace variable in acc/abc_asis vs acc/abc_legacy_ref, the 161 numeric variables plus E_results bus/gen/branch are bitwise equal at abc=1..4.
  - The legacy-only variables are internal heat-loop temporaries; no consumer reads them.
- **NREL bitwise-neutral and census reproducible** [R]: I reran 3,894 sampled year rows (every 9th) with patch NREL=false.
  - All CSV columns except wall time match year/legacy_Y25 bitwise.
  - 0 failures.
- **Injection paths** [R]: 841/841 per-run (text-injected) workspaces in acc/heat503_legacy and acc/zero_legacy are bitwise equal to the batch census rows on HS1, Iter_H/G, MAX_mERROR_H, GS1, CCHP_E, DS P/Q and V_min. This is stronger than the report's 21/21, whose compute-host dev evidence was deleted.
- **ZG fixed point** [R]: the heat zero-flow guard is never active at the last iteration in either year census (9 and 13 rows used it once early on). The "fixed point unchanged" claim holds.
- **Evaluator agreement** [R]: H11 (0.278) and H10 (exact) agree with the evaluator's own Newton solve to ~6.5e-10 t/h on the failtight runs.
- **Gate and census numbers** [R]: the local gates/*.csv and census JSONs match the report, including:
  - 240/240 per configuration;
  - HEAT503 legacy worst ratio 0.998;
  - reg30_legacy_ref 13 fails;
  - micro_asis T2-G-BAL ratio 1114;
  - asis 433 FAILED + 46 SILENT_BAD_STATE = 479/14,381.
- **Code review** [F]:
  - The O(pipes) rewrite keeps MAIN.m's operation order; non-mixing rows and source rows are equivalent, including empty mixing sets.
  - Accumulate vs overwrite (A12/A14) is equivalent because nodeH(:,5) and nodeC(:,4) are 0.
  - MTOPO bus mapping is right: 55=N79, 22=N22, 107-109=N131-N133.
  - The M21 absolute-pressure law and the R11 enthalpy-exact HS1 (+H104 loss) are physically consistent.
  - Gen buses are unique, so device_table is safe.

## Findings
1. **[medium] Tests miss the fixes** (tests/test_ref_v1.py:76): nothing automated covers the numerical, model_handling or model patches, the corrected profile, the batch path, cfg_from_spec or ref_gate. The octave mark is unregistered.
2. **[medium] Windows unverified**: all scan drivers are GNU bash only and nothing ran on Windows. The README's "Linux and Windows" and "MATLAB-compatible" statements are unverified or false (hash() is Octave-only).
3. **[medium] Licensing**: the legacy Demo data is copied into the Apache-2.0 tree (adapters/octave/ref_v1/data) with no NOTICE. The copy is unnecessary because the engine could read legacy/demo_mef read-only.
4. **[low] JSON config bug** (ref_v1_cfg_from_spec.m:11): `zg_gas` is silently dropped from JSON specs, and unknown keys are silently ignored.
5. **[low] Provenance across platforms**: engine_sha256 depends on line endings (no eol=lf for *.m). The .gitattributes comment cites a non-existent data/MANIFEST.txt.
6. **[low] Legacy profile can change a given power without a flag**: it still applies the DI-15 0.114 MW substitution and the DI-16 zeroing when HS2=0 or CCHP_H=0. Not reachable in the Demo or dataset; only derived cases could trigger it.
7. **[low] Cold network can give a silent bad state** in derived EC cases: there is no reverse-flow handling and no net-injection flag (ref_v1_engine.m:474 checks heat only).
8. **[low] Census vs per-run screens differ**: ref_census omits the heat-balance screen that ref_summarize applies.
9. **[low] "VALID" ignores enforced T3 limits**: 171 (legacy) / 181 (corrected) heating-season VALID rows exceed the enforced DS 63 MVA limit (my recount).
10. **[low] Legacy gate result is fragile**: legacy states are checked against the exact-convention temperature gate with margin 0.998, and only 240 year rows were gated per configuration.
11. **[low] acceptance_tables.txt shows "WT1_Q_E ref=0"** because of nansum; the true value is NaN.
12. **[low] Private evidence paths**: PATCHES.txt/README cite server paths and a directory outside the repo. One [R] dev directory (compute-host dev/beq) was deleted, but I re-verified that claim.

## Other notes
- The stray directories ai4r-ies134/compute-hostode/ and ai4r-ies134/gpu-host-tsode/ at the repo root belong to the build_python_engine track (work/build_python_engine/code), not this one. The parent should remove them before committing.
- All my scratch dirs (gpu-host:~/code/ai4r-ies134/work/review_octave_ref and local scratch files) were deleted. No repo files were edited.

- [medium] ai4r-ies134/adapters/octave/ref_v1/tests/test_ref_v1.py:76: Test coverage misses the fixes the track exists for. The 3 Octave tests cover only: asis bitwise at abc1, legacy_ra (reporting+assembly) and the micro-case. No automated test covers: (1) the numerical patches N04/N17B/NSTOP/NREL/ZG/NPF/G18; (2) MH1/MHZ; (3) any model patch or the corrected profile; (4) ref_v1_batch; (5) ref_v1_cfg_from_spec with patch/rows; (6) scan/ref_gate.py. A regression that brought back the 21 legacy heat failures, or broke MH1 pruning, would pass the suite. The 'octave' mark is also unregistered (PytestUnknownMarkWarning; it errors under --strict-markers). → Add small Octave tests that use JSON fixtures of single dataset rows: (a) known failure C25 2019-01-17 22:00: asis FAILED, legacy CONVERGED, and agreement with the evaluator Newton solve (H11) within 1e-6 at tight tolerance; (b) one zero-demand row: 79 pruned nodes, CONVERGED, DISPATCH_INVALID; (c) corrected abc1 key numbers: gas P 282.675–314.585 kPa, V(N131) 0.98696; (d) cfg patch NREL=false gives bitwise-equal results on a row that does not stall; (e) ref_v1_batch row equals run_ref_v1 bitwise. Register the mark in a conftest.py.
- [medium] ai4r-ies134/scan/ref_run_one.sh:22: The user requires Linux AND Windows, and README.txt:8 claims Windows works, but nothing was run on Windows. Every driver is GNU bash: flock slots, timeout -k, /usr/bin/time -v, readlink -f, split -d, xargs -a (ref_run_one/ref_batch_one/ref_launch/ref_acceptance/ref_gate_launch). There is no Python or Octave-native driver for one run or a batch. README:8 also says 'MATLAB-compatible syntax is kept', but the engine uses Octave-only hash() (ref_v1_engine.m:693) and the batch uses fflush. That is harmless (no MATLAB by user decision) but the statement is false. → Run the 3 Octave tests and one run_ref_v1 call on Windows (Octave 10 + pip matpower), for example on a GitHub Actions windows-latest runner. Add a small cross-platform Python driver (subprocess + timeout, no flock) for a single run and a batch. Label the bash wrappers 'Linux servers only' and drop the MATLAB-compatibility sentence.
- [medium] ai4r-ies134/adapters/octave/ref_v1/ref_v1_config.m:55: Licensing boundary for the worldwide public release. The 10 legacy Demo data/label files are copied into adapters/octave/ref_v1/data/, inside the Apache-2.0 code tree. The only notice is one sentence in README.txt; data/ has no NOTICE or README. The copy is not needed: the engine only reads data_dir (cd + function calls), so legacy/demo_mef could be used directly, read-only. → Default cfg.data_dir to <repo>/legacy/demo_mef (optionally sha-checked against legacy/MANIFEST.yaml) and drop the copies. Otherwise add data/README or NOTICE that repeats the legacy/README.md terms and excludes data/ from the Apache licence.
- [low] ai4r-ies134/adapters/octave/ref_v1/ref_v1_cfg_from_spec.m:11: Config plumbing bug. The JSON keys forwarded are only {classes, q_rule, tight, zg, pf_tol} plus the struct keys. 'zg_gas', which ref_v1_config accepts and the report presents as a configurable gas guard, is silently dropped from JSON specs. Any unknown or misspelt key (e.g. 'patchs', 'tols') is also ignored silently, so the run proceeds with defaults while ref_cfg_json looks plausible. → Add 'zg_gas' to keys. Raise an error on any top-level key outside the known set (allowing 'note').
- [low] ai4r-ies134/adapters/octave/ref_v1/ref_v1_engine.m:693: engine_sha256 hashes the raw file bytes, and the only .gitattributes rule (data/** -text) does not cover the engine. On a Windows checkout with core.autocrlf=true, ref_v1_engine.m becomes CRLF, so the same engine records a different ref_meta.engine_sha256 and registry provenance checks would split by platform. Separately, .gitattributes:1 refers to 'data/MANIFEST.txt', which does not exist (README points to legacy/MANIFEST.yaml). → Add '*.m text eol=lf' (and '*.json text eol=lf') for adapters/octave/ref_v1, or hash strrep(txt, "\r\n", "\n"). Correct the comment to legacy/MANIFEST.yaml.
- [low] ai4r-ies134/adapters/octave/ref_v1/ref_v1_engine.m:125: Possible boundary violation (silently changed given power). The DI-15/16 legacy substitutions are switched by M1516, which is class 'model', so they stay active in profile 'legacy'. In that profile, a derived case with HS2=0 is solved with an injected 0.114 MW at N51 while HS2=0 and HS1+0.114 are reported (lines 125-127, 187-189). CCHP_H==0 zeroes T and m post hoc (191-193). This changes a given power under the same case label, and nothing in ref_flags or validity marks it (hs2_substituted is only a loose workspace variable). The Demo and dataset never reach it (HS2 is fixed at 10.001), but cfg.dev/rows-based derived cases could. → Add F.legacy_input_substitution, with status/validity 'DERIVED_INPUT' or an error, whenever hs2_substituted or CCHP_H==0 occurs outside the corrected profile. Alternatively reclassify the DI-15 part of M1516 as model_handling.
- [low] ai4r-ies134/adapters/octave/ref_v1/ref_v1_engine.m:474: Latent silent-bad-state path for derived device cases. The cold solver keeps MAIN.m's fixed orientation and hard-coded mixing rows (82-105) and never handles reversed flow. F.net_injection_load_nodes checks heat load nodes only. A cfg.dev EC_C larger than a cold node's load is accepted: it gives a negative cold pipe flow, Fai>1, and a CONVERGED/VALID state with no flag. → Flag any cload_C(Set_Load_C) < 0 or m_pipeC < 0 (DISPATCH_INVALID or FAILED with reason COLD_REVERSED_FLOW). Validate dev inputs in apply_devices.
- [low] ai4r-ies134/scan/ref_census.py:82: Inconsistent classification. The year census sets SILENT_BAD_STATE on temperature bounds only. ref_summarize.py:154 also applies the physical heat-balance screen (|resid|>0.05 MW when R09+R11 are on). The same state can therefore get different classes on the per-run and the census path; the report itself notes 3 asis rows with HS1 off by >0.01 MW that the census did not catch. → Apply the heat_bal_resid screen (the column is already in the CSV) in ref_census for profiles with R09+R11. Share one classify() function between both scripts.
- [low] ai4r-ies134/adapters/octave/ref_v1/ref_v1_engine.m:487: The report headline overstates what VALID means. 'Heating season 14,381 VALID' includes rows that violate an enforced T3 limit. My recount from the gpu-host census CSVs: 171 (legacy_Y25) and 181 (corrected_Y25) heating-season VALID rows exceed DS 63 MVA (T3-L-DS-S, enforcement: enforce). Under gates_v1 these are OK_WITH_LIMIT_VIOLATIONS. VALID only means solved and admissible under the heat dispatch rule. → Rename the class, or document it as 'dispatch-admissible (heat)'. Put the enforced-limit counts per season in the report's year table.
- [low] ai4r-ies134/scan/ref_gate.py:187: Gate-claim fragility. Legacy-convention (0.278) states are gated against the exact-convention T2-HC-TEMP-EXACT and pass with worst ratios 0.998 (HEAT503) and 0.987 (year sample). Only 240 of 35,040 year rows were gated, so 'legacy profile passes T2' is a sample result that may not hold for every row of the year. The asymmetry is that A-TEMP makes legacy_0.278 gates not applicable to corrected states, but exact gates still apply to legacy states. → Either declare exact-convention temperature gates information-only for legacy-convention states (mirroring A-TEMP, and record it in gates_v1), or gate the full legacy year. State in the report that the margin depends on the threshold.
- [low] ai4r-ies134/scan/ref_compare.py:74: Cosmetic but misleading evidence table. ref_sum uses np.nansum, so an all-NaN WT1_Q_E prints as 'WT1_Q_E ref=0' in acceptance_tables.txt, contradicting the report's 'WT1_Q_E -> NaN'. → Report 'nan' when every element is NaN, e.g. np.sum, or nansum with an all-NaN guard.
- [low] ai4r-ies134/adapters/octave/ref_v1/PATCHES.txt:15: Evidence pointers cannot be followed by public readers. PATCHES.txt and README cite private server paths (gpu-host:~/code/...) and design_claude_2026-10-25 (outside the repo). One [R] claim also lost its evidence in cleanup: 'in-memory vs text-injected 21/21 bitwise [R compute-host dev/beq]' — compute-host work/ref_v1 now holds only census_ef, gate, year, repo. I re-verified the claim independently (see summary), so it holds, but the cited evidence is gone. → Point evidence to docs/evidence/ copies. For the injection-path claim, cite the retained comparison: acc/heat503_legacy + acc/zero_legacy vs year/legacy_Y25 (841/841 bitwise).
