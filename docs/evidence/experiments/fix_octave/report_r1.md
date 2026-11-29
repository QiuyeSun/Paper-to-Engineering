<!-- saved by parent -->

# Octave reference engine ref-v1, fix round 1 (fix_octave_ref)

Track octave, round 1. Repository: <ROOT>/ai4r-ies134. Nothing was committed or pushed.
Report directory: <ROOT>/design_claude_2026-10-25/experiments/fix_octave_ref/
(acceptance/, census/, gates/, ci_refv1_windows_linux.suggested.yml, this file).
Server results: gpu-host:~/code/ai4r-ies134/work/fix_octave_ref/{acc,year,gate_acc,gate_year}. Repository copies used for the
tests and runs: gpu-host and compute-host ~/code/ai4r-ies134/work/fix_octave_ref/repo (rsync -a --checksum, verified).
Engine: adapters/octave/ref_v1/ref_v1_engine.m, sha256 (LF) 56a1420e98ed223047709660be5f57d6c0f4aa351df58f60778899c59360954e.
Every result records it in ref_meta.engine_sha256. All runs below used this engine.

## 0. 中文摘要
- 独立评审的 12 条意见已全部处理，每条都有自动测试或服务器复核。
  - 删除了 adapters/octave/ref_v1/data/ 下的 10 个 Demo 副本。引擎现在只读访问 legacy/demo_mef，可用 IES134_DEMO_DIR 覆盖。缺少数据时给出明确报错，不会改用别的拷贝。
  - 新增跨平台 Python 驱动 ies134/refv1.py。提供 run_ref() 与 main(argv)，支持单次运行，以及在同一个 Octave 进程内批量运行。超时由 Python 控制，不依赖 bash、flock 或 timeout。
  - bash 脚本仅作为 Linux 服务器工具，统一使用共享槽位 /tmp/ai4r_slots_$USER（AI4R_MAX_JOBS）。
  - scan/ref_gate.py 的门限与模型约定全部从 cases/gates_v1.yaml（1.1.0）读取，规则函数沿用 cases/validate_cases.py 的实现。缺少某个键时走回退值，并逐条记录。
  - 其余修复：zg_gas 现在会传入引擎，未知 JSON 键直接报错；CRLF 不再影响引擎哈希；legacy 档发生 DI-15/16 替换时标为 DERIVED_INPUT；冷网反向流记为 COLD_REVERSED_FLOW；设备输入做了校验；普查与单次运行共用一个分类器；VALID 按强制 T3 限值拆成 OK 与 OK_WITH_LIMIT_VIOLATIONS（legacy 171 行，corrected 181 行）；全 NaN 求和改报 NaN；证据指针改为仓库内公开路径。
- 新发现并修复 3 个缺陷：
  - (1) 热网收敛后报告的是阻尼平均流量，而温度是按最后一次水力解算出来的，两者不一致。2019-03-29 00:15 这一行（NREL 生效）在两个 profile 下都"收敛"，但温度律分别超门限 50 倍（legacy）和 4.8 倍（corrected）。现在并入 NSTOP，改为报告最后一次水力解及其对应温度。不动点不变：紧容差下差 ≤1.9e-12。默认容差下 abc1 的 HS1 与紧容差解相差 1.4e-12，原来相差 1.5e-4。全年热平衡残差由 6.1e-4 降到 3.5e-6 MW。
  - (2) ref_slot.sh 原来用 nproc 计算槽位数。nproc 会读取 OMP_NUM_THREADS=1，结果 N=1。
  - (3) ref_batch_launch.sh 在不保存工作区时，任务行末尾留有空格，xargs -L 1 把所有行拼成了一次调用。结果只跑了一个块，每行都记为 CRASH。这个缺陷第 0 轮就已存在。
  三处都有回归测试。
- 测试：ref-v1 共 56 项。本地 Mac 32 项通过，24 项按设计跳过（无 Octave，或无 GNU flock/split）。compute-host 与 gpu-host 均为 56/56。全库：compute-host 与 gpu-host 均为 541 通过、13 跳过；本地 517 通过、41 跳过、1 失败。这个失败是 runner 轨道正在修改的 ies134/research/tests/test_protocol.py，与 ref-v1 无关。
- gpu-host 复核（验收共 4548 次运行，耗时 76 s）：
  - 不启用新报告方式的配置，以及 asis、legacy_ra，与第 0 轮的工作区逐位相同，覆盖状态、报表量和迭代次数，涉及 abc、REG30、HEAT503、零需求、FAIL21、微算例；
  - (a) asis 与 legacy_ra 的状态和 MAIN.m 逐位相同；
  - (b) 紧容差下与 MAIN.m 的不动点相差 ≤1.5e-10；
  - (c) HEAT503 为 503/503，零需求为 338/338，FAIL21 紧容差为 21/21。
- 全年普查：legacy、corrected 各 35,040/35,040。不启用新报告方式时，与第 0 轮 35,040 行全部逐位相同；启用后分类完全不变，数值变化 ≤6.5e-4 MW。
- asis 改为全部在 gpu-host 上计算：采暖季失败 477/14,381（3.32%）。第 0 轮在 gpu-host 上算过的 13,432 行全部逐位相同。
- 门检查：1,872 个全年工作区全部通过；验收中所有带补丁的配置也全部通过。
- 需要父会话处理的事项：
  - registry 中 NSTOP 的文字需要补上 (b)；
  - tests/fixtures 中 6 行 IES-134 数据的公开许可；
  - Windows 尚未实跑，建议的 CI 已附上；
  - 把本报告复制到 docs/evidence。

## 1. Review findings and what was done
| # | finding | fix | evidence |
|---|---|---|---|
| 1 | tests miss the fixes; `octave` mark unregistered | 56 tests in adapters/octave/ref_v1/tests (4 files, unique basenames): every numerical patch (N04, N17B, ZG gas guard, NSTOP a+b, NREL, NDC, NPF, G18) and MH1/MHZ on a timestamp that needs it, corrected profile key numbers, cfg_from_spec, batch paths, ref_gate, census classifier, driver; marker registered in tests/conftest.py (and root pyproject) | [T] §4 |
| 2 | Windows unverified; bash-only drivers; MATLAB claim false | ies134/refv1.py: stdlib-only driver (subprocess, per-job timeout by polling, process-tree kill via killpg / taskkill, msvcrt slot lock), single run and in-process batch (ref_v1_jobs.m), census; bash scripts labelled Linux server tools; README says Octave only | [T] driver tests with a stand-in Octave; [R] Linux; Windows [S] (not run, §8) |
| 3 | legacy Demo data copied into the Apache tree | data/ removed; engine default data_dir = $IES134_DEMO_DIR else <repo>/legacy/demo_mef (read-only; core dumps disabled so a killed Octave cannot write there); driver checks the sha256 of the Demo files (legacy/MANIFEST.yaml) and labels a mismatch DERIVED | [T] test_no_legacy_copies_in_the_engine_tree, test_demo_dir_default_override_and_missing; [R] legacy/demo_mef unchanged (11 files) after about 180,000 runs, including killed ones |
| 4 | zg_gas dropped from JSON; unknown keys ignored | zg_gas (and new nstop_report) forwarded; unknown top-level keys and unknown rows/dev/tol/cap/patch fields are errors in Octave and in Python | [T] test_spec_errors_and_zg_gas_reach_octave, test_load_spec_forms_and_validation |
| 5 | engine_sha256 depends on line endings; wrong MANIFEST comment | .gitattributes `*.m/*.json/*.txt/*.py text eol=lf`; engine hashes the text with CRLF normalised; comment fixed | [T] test_provenance_and_crlf_insensitive_engine_hash (CRLF copy gives the same hash as Python's) |
| 6 | legacy profile silently changes a given power (DI-15/16) | flags legacy_input_substitution, hs2_substituted; validity DERIVED_INPUT | [T] test_derived_hs2_zero_is_labelled_not_silent (derived Demo copy with HS2 = 0: legacy and asis DERIVED_INPUT, corrected not) |
| 7 | cold network silent bad state (reversed flow) | status FAILED with COLD_REVERSED_FLOW when a cold pipe flow < -zg; cold load node with net injection -> DISPATCH_INVALID; device set points validated (shape, finite, >= 0 except TS) | [T] test_cold_reversed_flow_is_flagged, test_invalid_device_set_point_is_an_error; [R] census: 0 rows with n_rev_C > 0 |
| 8 | census and per-run screens differ | scan/ref_classify.py shared by ref_summarize.py and ref_census.py (heat-balance screen when R09+R11, read from the batch config line) | [T] test_classify_and_outcome, test_census_end_to_end_with_shared_classifier |
| 9 | "VALID" ignores enforced T3 limits | VALID documented as "solved and dispatch-admissible"; census outcome_by_season splits CONVERGED_VALID into OK / OK_WITH_LIMIT_VIOLATIONS with the enforced T3 limits read from gates_v1.yaml; limit_violations_by_season | [R] legacy HEAT 14,210 OK + 171 OK_WITH_LIMIT_VIOLATIONS (T3-L-DS-S), corrected 14,200 + 181 (the reviewer's recount) |
| 10 | legacy gate result fragile (0.998 margin, 240 rows) | ref_gate.py applies gates in the state's model convention from gates_v1.yaml 1.1.0 (T2-HC-TEMP-EXACT is information on legacy states); NSTOP (b) makes reported temperatures consistent; year gate sample enlarged to 936 rows per profile | [R] legacy year sample: T2-HC-TEMP-LEGACY worst 5.7e-11 of the threshold, corrected T2-HC-TEMP-EXACT 4.3e-12; all 1,872 pass |
| 11 | WT1_Q_E ref=0 from nansum | ref_compare.nan_sum returns NaN when every element is NaN | [T] test_compare_sums_all_nan_as_nan, test_reporting_assembly_keep_state_and_fix_reports |
| 12 | private evidence paths | PATCHES.txt/README cite repository paths (docs/evidence/experiments/build_octave_ref, fix_octave_ref, heat_failures, audit/demo) and [T] tests; line index generated by scan/ref_patch_index.py | [T] test_evidence_pointers_are_public, test_patches_txt_line_index_is_current |
| - | ref_gate hard-coded adaptations | rebuilt on cases/validate_cases.py (load_gates, state_conventions, apply_t2_gates) and gates_v1.yaml model_convention / row_convention / load_floor_MW / model_conventions; ref_gate only supplies rows tagged with the tags the file declares; `convention` -> model_convention fallback for older files; every fallback listed in ref_gate.json | [T] test_gates_file_is_the_source, test_temperature_gates_follow_the_state_convention, test_global_balance_load_floor_and_row_tags, test_older_gates_file_falls_back_to_the_convention_key |
| - | shared slot convention | scan/ref_slot.sh (${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, slot_1..N, flock -n, N = AI4R_MAX_JOBS or 3/4 of the cores) used by every bash tool; same files and rule in ies134.refv1.Slot; AI4R_SLOT_HELD prevents double slots; REF_SLOTS removed | [T] test_slots_shared_convention, test_bash_slot_helper_uses_all_cores_and_shares_slots_with_python, test_gate_launch_and_slot_tools_use_the_shared_convention; [R] the iescore track's sweeps and these jobs shared the 24 gpu-host slots |

## 2. Defects found in this round (all fixed, all with a regression test)
D1 (engine, numerical) [R][T] Inconsistent reported heat state. MAIN.m, and ref-v1 up to now, report the damped flow average
   (omega*m_new + (1-omega)*m_old) together with temperatures computed from m_new. The gap is up to (1-omega)*tol.
   With NREL active (omega down to 1/8), the converged state of 2019-03-29 00:15 misses the temperature law:
   T2-HC-TEMP-LEGACY is 50.2x the threshold in legacy, and T2-HC-TEMP-EXACT is 4.83x in corrected. The round-0 gate
   sample (240 rows) did not include this row.
   Fix: second part of patch NSTOP (DI-19 stopping rule). The converged state now reports the flows of the last
   hydraulic solve and the temperatures of its thermal step. It is folded into NSTOP rather than given a new ID, because
   the registry cross-check test (cases/tests, integration track) requires every patch ID to be registered.
   cfg.nstop_report = false reproduces the old reporting, and was used for the bitwise regression checks below.
   Effect:
   - fixed point unchanged: tight-tolerance states agree with the old ones to <= 1.93e-12 normwise (abc, REG30, FAIL21);
   - at default tolerance the reported heat state moves by the stopping-rule size (|dm_H| <= 5.0e-3 t/h, |dHS1| <=
     2.9e-4 MW) towards the fixed point: abc1 HS1 is 19.52418791078718 vs tight 19.5241879107858 (1.4e-12), was
     19.524033776674322 (1.5e-4 off);
   - year heat-balance residual max 3.1e-6 (legacy) / 3.5e-6 MW (corrected), was 6.1e-4 / 5.9e-4 MW;
   - no class changes in 35,040 x 2 rows.
D2 (scan/ref_slot.sh, new in this round) [R][T] N was computed with `nproc`, which honours OMP_NUM_THREADS=1 (exported
   by the job scripts), so every bash job considered slot_1 only. Found when bash census chunks never started while
   12 slots were free. Fixed with getconf _NPROCESSORS_ONLN.
D3 (scan/ref_batch_launch.sh, from round 0) [R][T] With no save-rows file each job line ended in a blank, and
   `xargs -L 1` joins such a line with the next. All chunks therefore became one invocation: one chunk ran, with the
   inputs .mat as save_file, and every row was written once as a result and once as CRASH. Fixed: no trailing blank;
   the launcher checks that every chunk logged EXIT=0 ("REF BATCH INCOMPLETE" and exit 1 otherwise); ref_v1_batch.m
   rejects row files that are not text lists of positive integers. The round-0 asis census has all 240 chunks, so it
   was run another way and is unaffected. The legacy/corrected census always passed save rows and was not affected.
   The first round-1 asis run hit the bug and was discarded and rerun.
Also: the Python census threads re-acquired their slot immediately after a chunk, which starved bash pollers on a
shared host. A 0.5-2.5 s jittered pause between chunks fixes this ([R] bash chunks then started).

## 3. Changes by file (all inside the track's directories)
- adapters/octave/ref_v1/
  - ref_v1_engine.m: hash with CRLF normalisation; cold reversed-flow and net-injection flags; DERIVED_INPUT validity;
    input validation; NSTOP (b) with flag heat_m_damped_gap; meta.nstop_report.
  - ref_v1_config.m: data_dir default $IES134_DEMO_DIR, else legacy/demo_mef, with a clear error; field validation;
    nstop_report.
  - ref_v1_cfg_from_spec.m: accepts a struct or JSON text and an `extra` struct; zg_gas and nstop_report forwarded;
    unknown keys are an error; exact float transport.
  - ref_v1_patches.m: NSTOP summary.
  - run_ref_v1.m: uses ref_v1_setup and ref_v1_save.
  - ref_v1_batch.m: columns from ref_v1_summary; header written first; validity codes 0/1/2; row-file check.
  - new: ref_v1_jobs.m (in-process batch, JSONL progress), ref_v1_setup.m (MATPOWER path, core dumps off,
    endianness), ref_v1_save.m, ref_v1_summary.m (census columns, incl. n_rev_C, cold_net_injection, legacy_subst,
    omega_min, dT_last_H, V_N131), ref_v1_dehex.m (exact IEEE-754 transport: Octave's jsondecode is not correctly
    rounded; on gpu-host 19,525 of 200,004 random doubles came back 1 ulp off), ref_v1_jsonline.m (exact %.17g JSON
    output; jsonencode failed to round-trip 2 of 200,004).
  - PATCHES.txt (rewritten: public evidence, NSTOP a+b, flags, generated line index), README.txt (rewritten),
    .gitattributes, tests/ (conftest.py, refv1_testutil.py, 4 test files, fixtures/ with 6 dataset rows + README.txt).
  - data/ (10 files) and tests/test_ref_v1.py deleted.
- ies134/refv1.py (new): run_ref, run_batch, run_census, census_parallel, patch_table, demo_dir, check_demo, Slot,
  main(argv) with the subcommands info, patches, run, batch, census. Python >= 3.9, standard library plus
  ies134.envinfo only.
- scan/: ref_gate.py (rebuilt; gate_workspace() library entry; --id-depth); ref_classify.py (new);
  ref_patch_index.py (new); ref_slot.sh (new); ref_census.py and ref_summarize.py (shared classifier, outcome and
  limits); ref_compare.py (nan_sum); ref_run_one.sh, ref_batch_one.sh, ref_legacy_run.sh, ref_launch.sh,
  ref_batch_launch.sh, ref_gate_launch.sh, ref_job.sh, ref_prepare.sh, ref_acceptance.sh (script-relative REPO,
  shared slots, IES134_DEMO_DIR, headers).

## 4. Tests
- ref-v1 suite (adapters/octave/ref_v1/tests, 56 tests):
  - test_refv1_static.py: 10;
  - test_refv1_driver.py: 12, including a stand-in Octave that hangs and crashes (timeout -> TIMEOUT, crash ->
    CRASH, restart behind the job, set-up failure reported);
  - test_refv1_gate.py: 13 (gates, conventions, classifier, census end to end, slot helper, batch launcher);
  - test_refv1_octave.py: 21, run as one batch of 36 jobs in one Octave process plus separate processes for MAIN.m,
    the census path, text injection, CRLF and the timeout test.
- Fixture rows in tests/fixtures (each bitwise equal to the year inputs) and what they check:
  - C25 2019-01-17 22:00: N04, ZG gas, G18, evaluator Newton agreement;
  - D25 2019-11-02 20:45: N17B;
  - D25 2019-03-26 20:15: NSTOP a;
  - C25 2019-01-25 17:00: NPF;
  - Y25 2019-03-29 00:15: NREL, NSTOP b;
  - C25 2019-04-01 00:00: MH1, MHZ, zero-demand.
- Results:
  - local Mac (no Octave, no GNU flock/split): 32 passed, 24 skipped with reasons;
  - gpu-host: 56/56 (53 s);
  - compute-host: 56/56 (146 s);
  - full repository suite: compute-host and gpu-host 541 passed / 13 skipped each. Local Mac 517 passed / 41 skipped /
    1 failed. The failure is ies134/research/tests/test_protocol.py::test_push_final_trees_refuses_on_mismatch
    (KeyError 'equals_freeze'): the runner track's file, edited concurrently in the local tree; it does not involve
    ref-v1.
  - The final code is identical on all three hosts (sha256 checked after rsync).
- Key assertions, all observed:
  - asis is bitwise equal to MAIN.m at abc1;
  - legacy_ra state is bitwise equal to asis, with HS1 +0.0177, losses 0.9452 MW, cold exchange < 0, WT1_Q_E NaN;
  - C25 01-17 22:00:
    - asis FAILED;
    - N04/N17B/NREL off FAILED, N04 on CONVERGED;
    - tight without the gas guard GAS_NOT_CONVERGED (3001 iterations), with it 40;
    - G18 breaks on NaN after 31 iterations, MAIN.m runs to the cap of 100;
    - H11 agreement with the evaluator's Newton solve: 3.6e-10 t/h, 8.8e-10 K;
  - D25 11-02 20:45: N17B and NREL off FAILED, with N17B CONVERGED;
  - D25 03-26 20:15: without NSTOP a 0.065 K temperature step and T2-HC-TEMP-LEGACY at 19.8x; with it the gates pass;
  - C25 01-25 17:00: without NPF T2-E-GLOBAL at 6.42x;
  - Y25 03-29 00:15: without NREL FAILED (cap 1000); NREL omega 0.125; old reporting fails at 50x, new passes;
  - C25 04-01 00:00: 79 pruned nodes, DISPATCH_INVALID; without MH1 NONFINITE; without MHZ rcond(Cr) = 0 (singular);
  - corrected abc1: gas 282.675-314.585 kPa, V(N131) 0.98696, DS Q 19.571 Mvar, all gates pass;
  - census path (ref_v1_batch from .mat), text-injection path (build_entry_cli + run_ref_v1) and driver path (hex
    injection) give bitwise-identical states;
  - NDC: abc1 cold loop 3 iterations instead of 18; flows within 1.4e-5 t/h of the tight solve;
  - the timeout test kills a 10^7-iteration job after 3 s, the next job converges, and legacy/demo_mef still holds
    exactly its 11 files.

## 5. Acceptance re-run on gpu-host (ies134.refv1, 20 parallel one-process batches, 4,548 runs in 76 s)
"old" = round-0 workspaces (work/ref_v1/acc, same host, 1 BLAS thread); "MAIN.m" = round-0 MAIN.m references.
| group / config | n | outcome | vs old | vs MAIN.m |
|---|---|---|---|---|
| abc asis | 4 | VALID 4 | bitwise 4/4 incl. reported | state bitwise 4/4, iterations equal |
| abc legacy_ra | 4 | VALID 4 | bitwise 4/4 | state bitwise 4/4 (a) |
| REG30 legacy_ra | 30 | VALID 30 | bitwise 30/30 | state bitwise 30/30 (a) |
| abc / REG30 legacy_tight | 4 / 30 | VALID | <= 9.5e-13 / 1.9e-12 normwise (NSTOP b at tight tol.) | <= 7.7e-11 / 1.49e-10 normwise (b) |
| FAIL21 legacy_tight, corrected_tight | 21 + 21 | VALID 42 | <= 1.93e-12 normwise | - |
| HEAT503 asis | 503 | 486 converged, 17 FAILED (+3 silent, census screen) | bitwise 503/503 | - |
| HEAT503 legacy, corrected | 503 + 503 | VALID 1006 | stopping-rule size: max |dm_H| 5.0e-3 t/h, |dHS1| 2.2e-4 MW | - |
| zero asis | 338 | FAILED 338 | bitwise | - |
| zero legacy, corrected | 338 + 338 | 294 DISPATCH_INVALID + 44 VALID each | |dm_H| <= 3.8e-3 t/h, |dHS1| <= 2.9e-4 MW | - |
| every *_oldreport config (abc, REG30, HEAT503, zero, FAIL21-tight) | 1,805 | as round 0 | bitwise, incl. reported and iterations | - |
| micro asis / legacy_ra | 1 + 1 | VALID | bitwise | - |
| micro legacy / corrected | 1 + 1 | VALID | stopping-rule size | - |
=> The refactor (data from legacy/, set-up, flags, validation, driver and its exact injection) changes nothing.
   (a), (b) and (c) hold as in round 0; NSTOP (b) moves default-tolerance states only, towards the fixed point.
Acceptance gates (4,548 workspaces, gates_v1.yaml 1.1.0, no fallback used). Every patched configuration passes on all
its workspaces:
- HEAT503 legacy/corrected (+ oldreport) 2,012/2,012; zero-demand 1,352/1,352;
- REG30 legacy/corrected/tight (+ oldreport) 210/210; FAIL21 tight 63/63;
- abc, all 9 configurations, 36/36; micro legacy, corrected and legacy_ra 3/3.
With NSTOP part (b) the heat-gate worst ratios on HEAT503 legacy fall from 0.474 (TEMP-LEGACY), 0.156 (SRC) and
0.074 (CONT) to <= 1e-3. The worst gate overall is now the gas pipe law at 0.45.
Expected failures, all MAIN.m arithmetic:
- heat503_asis 209/503, incl. the 17 NaN states; T2-E-GLOBAL 114 (pf.tol 1e-8) and T2-HC-TEMP-LEGACY 127;
- reg30_legacy_ra 13/30: these states are bitwise MAIN.m and fail as in round 0;
- micro_asis T2-G-BAL 1114x (DI-13);
- zero_asis is not evaluable (NaN states).

## 6. Full-year census on gpu-host (year_Y25.mat of round 0: 35,040 timestamps, v2025 WT/PV, Q rule qs)
Drivers:
- legacy, legacy_oldreport and corrected_oldreport: portable driver (python -m ies134.refv1 census, chunks of 146);
- corrected and asis: Linux server tooling (ref_batch_launch.sh).
| config | converged | HEAT 14,381 | SURPL 19 | ZERO 20,640 | failed / crash | heat-balance resid max | vs round 0 |
|---|---|---|---|---|---|---|---|
| legacy | 35,040 | VALID 14,381 = OK 14,210 + OK_WITH_LIMIT_VIOLATIONS 171 (T3-L-DS-S) | 14 VALID + 5 DI | 88 VALID + 20,552 DI | 0 / 0 | 3.1e-6 MW | same class for all 35,040 rows; values move <= 6.5e-4 MW (heat loss), <= 2.9e-4 MW (HS1) |
| corrected | 35,040 | VALID 14,381 = OK 14,200 + 181 (T3-L-DS-S) | same | same | 0 / 0 | 3.5e-6 MW | same class for all rows; <= 6.2e-4 MW |
| legacy, nstop_report=false | 35,040 | as legacy | | | 0 / 0 | 6.1e-4 MW | 35,040/35,040 rows bitwise equal to round 0 (all numeric columns) |
| corrected, nstop_report=false | 35,040 | as corrected | | | 0 / 0 | 5.9e-4 MW | 35,040/35,040 bitwise |
| asis (gpu-host only; round 0 mixed hosts) | 13,965 | 13,904 VALID (OK 13,741 + 163 limit) + 432 FAILED + 45 SILENT_BAD_STATE = 477 failures (3.32%) | 14 VALID + 2 DI + 3 FAILED | 20,640 FAILED | 21,075 / 0 | - | rows round 0 ran on gpu-host: 13,432/13,432 bitwise, 0 class changes; rows it ran on compute-host: 21,608 differ at round-off, 17 class flips in borderline states (round 0: 479 = 433 + 46) |
Iter_H of converged rows: min 16, median 16, p99 18, max 142 (legacy) / 56 (corrected). Engine wall time per row is
about 0.13-0.15 s. Screens: no COLD_REVERSED_FLOW, cold net injection or DERIVED_INPUT row. T3-L-V is violated in 269
converged legacy rows (all dispatch-invalid summer rows, none in HEAT VALID).
Gates on 936 saved year workspaces per profile (round-0 stratified 240 plus every 50th row): 936/936 pass for each
profile. Worst ratios to the threshold:
- legacy: gas law (relative) 0.455, gas balance 0.10, E global 0.065, T2-HC-TEMP-LEGACY 5.7e-11;
- corrected: gas law (relative) 0.450, T2-HC-TEMP-EXACT 4.3e-12.
No fallback was used: gates_v1.yaml 1.1.0 carries every convention key.

## 7. Decisions and deviations
- NSTOP part (b) is a behaviour change at the stopping-rule level for the legacy and corrected profiles: reported
  numbers at default tolerance differ from round 0 by up to 2.9e-4 MW (HS1). Round-0 results are reproducible with
  "nstop_report": false. The asis and legacy_ra profiles are unaffected.
- No new patch ID (see D1). The registry text of NSTOP needs part (b) (integration track; the ID/class test passes
  unchanged).
- The fixtures are six rows of the IES-134 2019 data in the repository. The task asked for in-repo rows, but NOTICE
  says IES-134 data are not distributed. tests/fixtures/README.txt states the status, and deleting the directory only
  skips those tests.
- ref_gate.py now relies on cases/validate_cases.py (integration track) for the gate rules, so there is one
  implementation. If that module's API changes, test_refv1_gate.py fails.
- Octave-side text paths (run_ref_v1 with a JSON file) still parse numbers with jsondecode. That is consistent between
  the bash and Python file paths (the driver passes JSON config files to Octave unparsed), and dataset rows always go
  through exact paths (.mat, text injection, hex).

## 8. Open issues for the parent / other tracks
1. Registry (integration): update the NSTOP edit text on ref-v1/legacy to "stops on flow AND temperature change; the
   converged state reports the last hydraulic solve and its thermal step (not the damped average); nstop_report=false
   reproduces round 0". Case cards that quote ref-v1/legacy or corrected default-tolerance numbers from round 0
   (e.g. HS1 19.5242 at abc1) are unchanged to 4 digits; the year class counts are identical.
2. Windows: not run (no Windows host). ci_refv1_windows_linux.suggested.yml is a windows-2022 + ubuntu job for the
   integration track to install. Until then, "Windows" remains [S].
3. Public release: tests/fixtures (6 IES-134 rows) need the data owners' decision; legacy/ removal is handled (every
   entry point gives a clear DemoDataMissing message, and the tests skip).
4. docs/evidence: copy this report to docs/evidence/experiments/fix_octave_ref/ (PATCHES.txt points there and to
   docs/evidence/experiments/build_octave_ref/, which also still needs copying).
5. The deferred CCHP 10 MW case is unchanged (DEFERRED; needs the user's MATLAB inputs). The 20,557 dispatch-invalid
   summer rows per year need a dispatch rule (E-4), not a solver change.

## 9. Cleanup and operations
- gpu-host:
  - removed: scratch/ (driver work dirs left by the census processes I stopped, experiment and debug runs), the bash
    smoke runs, one leftover /tmp/ref_v1_k chunk dir, and the per-network evaluator tables in gate_acc/ and gate_year/
    (residual_summary.csv and ref_gate.json kept);
  - kept (1.3 GB): acc/ (4,548 workspaces, compare.json, runs.json), year/ (5 census configurations, 1,872 saved
    workspaces), gate_acc/, gate_year/, the run scripts, fixtures/ source and the repo copy.
- compute-host: scratch/ removed; the repo copy (9 MB) kept. Both servers' repo copies equal the local tree (sha256 checked
  after the last rsync).
- Round-0 directories (work/ref_v1 on both hosts) were only read. The shared slot directory /tmp/ai4r_slots_k stays
  (all tracks use it).
- Local: a zsh `$h:c` modifier in one sync loop of mine made rsync write two copies of the repository into
  ai4r-ies134/compute-hostode/ and gpu-host-tsode/. I deleted both (round 0's stray directories of the same names probably had
  the same cause). Nothing else outside the track directories was written.
- Process control: I stopped only my own jobs. One `pkill -f` pattern also matched the ssh shell that ran it; only
  that session ended. The iescore track's sweeps shared the 24 slots throughout, as the convention intends.


## Tests

ref-v1 suite (adapters/octave/ref_v1/tests, 56 tests):
- local Mac (no Octave, no GNU flock/split): 32 passed, 24 skipped cleanly;
- gpu-host (Octave 10.3 + MATPOWER 8.1): 56/56;
- compute-host: 56/56.
Full repository suite (python -m pytest -q):
- compute-host and gpu-host: 541 passed, 13 skipped each;
- local Mac: 517 passed, 41 skipped, 1 failed. The failure is ies134/research/tests/test_protocol.py::test_push_final_trees_refuses_on_mismatch (KeyError 'equals_freeze'), a runner-track file being edited concurrently; it does not involve ref-v1.
Server re-runs on gpu-host:
- acceptance: 4,548 runs (abc, REG30, HEAT503, zero-demand, FAIL21-tight, micro) through ies134.refv1, compared with round 0 and with the MAIN.m references, and evaluator-gated;
- full-year census per profile (legacy, corrected, asis), plus legacy/corrected with nstop_report=false for bitwise regression against round 0;
- 1,872 year workspaces gated.

## Not fixed

- Windows not executed (no Windows host); a suggested CI workflow is in the report dir for the integration track
- Registry text for NSTOP must gain part (b) (cases/registry.yaml is integration-owned; the ID/class test passes)
- tests/fixtures holds 6 IES-134 data rows: public-release licensing decision needed (deleting the directory only skips those tests)
- docs/evidence copy of build_octave_ref and fix_octave_ref reports (docs/ is outside this track)
- Deferred CCHP 10 MW case and the 20,557 dispatch-invalid summer rows per year need a dispatch rule (E-4), not a solver change