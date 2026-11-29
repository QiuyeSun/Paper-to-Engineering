<!-- saved by parent -->

Track xval, round 1: full-year cross-validation of ref-v1 and iescore, and the corrected annual dataset v1
Date: 2026-10-26. Nothing was committed or pushed.
Full report: <ROOT>/design_claude_2026-10-25/experiments/xval_dataset/xval_dataset.report.txt (supporting files: xval_tables.txt, cmp/, branch/, gates/, thirdparty/, sample/, logs/, meta/).
Evidence tags: [R] our run, [F] file, [S] inference.
Same-model-family caveat: iescore, the ref-v1 patches, the evaluator and these scripts were all written by the same model family, and ref-v1 is derived from MAIN.m. Their agreement shows that the same equations are solved consistently. It is not independent truth. Every state is a DERIVED case (derived/legacy-inject 2019, fixed Demo dispatch); no given power was changed.

中文摘要
- 2019 年全部 35,040 个时刻，ref-v1 与 iescore 各算两个 profile，输入逐位相同：
  - legacy：DEMO 拓扑、风光 v2025、Q 规则 qs；
  - corrected：CFG 拓扑、风光 v2026、qs。
  每个 profile 都在默认容差和紧容差下各算一遍，全部收敛。唯一例外是 ref-v1 legacy 紧容差下有 2 个时刻撞到热网 1000 次迭代上限，上限放宽后收敛。
- 默认容差（同一解支）：差值处在 ref-v1 停止准则的量级。
  - 电压 8.8e-11 p.u.；
  - 气流 9.9e-4 m3/h，即 ref-v1 的气网停止准则；
  - 热网流量 ≤6.7e-5 t/h，温度 ≤1.7e-4 K，HS1 ≤4.3e-6 MW。
- 紧容差（全年，同一解支）：所有量 ≤1.2e-8（原生单位），电压 ≤3e-14。600 个分层样本（含全部难例）上 ≤8.1e-9。状态、可行性标志、MH1 剪枝集合、NaN 分布逐时刻一致。
- 离群点逐个归类，引擎方程没有发现错误：
  (1) 多解。每个 profile 有 7 个时刻，两引擎落在不同解支：H9 或 H8 的小流量方向不同，HS1 差 4–18 kW。iescore 以 ref-v1 的解为初值，能收敛到 ref-v1 那一支（≤1.5e-9 t/h）。两支都通过 iescore 自身的残差检查和评价器 T2 门。
      对 14,438 个时刻做了供体初值筛查：legacy 26 个、corrected 29 个时刻有 2–3 个解，共 58+67 个解，全部通过 T2 门。其余时刻只能说没找到第二解，不能算已证明唯一。
  (2) ref-v1 紧容差的热网迭代上限 1000 不够（NREL 把松弛降到 1/16 后要 1239–1616 次）。属数值局限，交 octave 轨处理。
  (3) iescore 在 2019-10-08 12:30 停在失配 9.9999e-11，刚低于容差 1e-10，与 pandapower 差 5e-11 p.u.。属容差约定。
  (4) 与 pandapipes 的气压差来自 Demo 常数 1.27e10（精确值 1.2675e10），按常数换算后差 2e-10 kPa。
- 评价器门：453 个分层状态 × 2 个引擎 × 2 个 profile，全部通过。pandapower 全年 70,080 个时刻全部收敛；pandapipes demo-law 在 133 个时刻上水力一致。
- 数据集 v1 写在 gpu-host 与 compute-host 的 ~/code/ai4r-ies134/datasets/ies134_2019_steady_v1/（580 MB，sha256 已核对）。
  - 格式为压缩 npz：项目环境没有 pyarrow。
  - 数值来自 iescore 0.3.0 紧容差，每个时刻附与 ref-v1 的逐量偏差。
  - 标志：corrected 为 VALID 14,454 / DISPATCH_INVALID 20,557 / ALTERNATE_SOLUTION 29；legacy 为 14,457 / 20,557 / 26。另有强制 T3 限值位。
  - 数据卡、schema、汇总表和 5 张图放在 docs/dataset/（424 KB）。IES-134 数据条款未定，请勿公开。
- 测试：本地 580 通过 / 46 跳过；compute-host 606 通过 / 15 跳过 / 0 失败。服务器上的临时文件已删除，数据集与证据保留。

1. Runs (gpu-host; 20-24 host-wide slots, one BLAS thread per process, own TMPDIR, timeouts)
- inputs:
  - year_Y25.mat and year_Y26.mat built from inputs_year.npz (sha256 6854e89c…8d47d1);
  - rows equal to the round-0 inputs bit for bit [R].
- ref-v1, default tolerance: 35,040/35,040 converged in each profile (291 s / 295 s) [R].
- iescore, default tolerance: 35,040/35,040 in each profile (66 s each) [R].
- ref-v1, tight tolerance ({"tight": true, "pf_tol": 1e-12}):
  - corrected 35,040/35,040;
  - legacy 35,038/35,040: the other 2 rows stop at the heat cap (O3), and a rerun of those 2 rows with cap H = 50000 converges [R].
- iescore, tight tolerance (--tight: electric 1e-12 p.u., gas 1e-11 m3/h, heat 1e-13 kg/s and 1e-12 K): 35,040/35,040 in each profile [R].
- Evaluator gates: 1,812/1,812 pass [R].
- pandapower 3.3.3: 70,080/70,080 converged [R].
- pandapipes 0.16 demo-law: 133 timestamps per profile, no errors [R].
- Multiple-solution screen: 14,438 timestamps per profile, 227 s each [R].
- ref-v1 at tight tolerance:
  - cost 0.26 s per row (0.17 s at default);
  - NREL activates on 139/145 rows (6/8 at default).

2. Agreement: max |ref-v1 − iescore| per field, native units (tables in xval_tables.txt and docs/dataset/tables/xval_*.csv)
- Default tolerance, rows on the same solution branch:
  - V 8.8e-11 p.u.;
  - electric P 3.3e-7 MW;
  - gas P 2.8e-5 kPa (legacy) / 1.8e-5 kPa (corrected); gas f 9.9e-4 m3/h;
  - heat m 5.9e-5 / 6.7e-5 t/h; Ts 1.5e-4 / 1.7e-4 K; HS1 3.4e-6 / 4.3e-6 MW;
  - cold m 4.4e-5 t/h.
  These are ref-v1's stopping errors [F/R]:
  - gas: increments of 1e-3 m3/h; the evaluator measures T2-G-LAW-REL at 0.44-0.48 of the gate for ref-v1 and 1e-5 for iescore;
  - electric: ref-v1's cold-loop stop passes through CCHP_C → CCHP_E → DS_P;
  - heat: NSTOP part (b) reports the last hydraulic solve.
- Tight tolerance, full year, same branch:
  - every field ≤ 1.2e-8: GS1 1.16e-8 m3/h (relative 3.4e-12), gas f 1.0e-8 m3/h, Ts 1.07e-8 K, heat m 3.8e-9 t/h, HS1 2.9e-10 MW, gas P 6e-10 kPa;
  - V ≤ 2.9e-14 p.u.;
  - MH1 summer states with sink slack: heat m ≤ 2.7e-10 t/h, HS1 ≤ 1.3e-11 MW.
- Tight, stratified subset of 600 timestamps (21 known failures, 2019-03-01 08:15, 2019-03-29 00:15, ZERO5, every relaxation row, the surplus and low-load rows, one MH1 state per day, month × class strata): ≤ 8.1e-9.
- Structural agreement on every timestamp [R]: the validity class, the MH1 pruned sets (79 nodes on 20,544 rows, 1 node on 96) and the NaN pattern are identical. Heat-flow directions are identical except on the 7 branch rows.
- One convention differs: iescore's corrected profile uses load_return 'mix', ref-v1 keeps Tr = To at load nodes. The 1e-8 agreement confirms that the two are identical on IES-134, where every load is a leaf.

3. Outliers, all classified
- O1, multiple solutions [R]: 7 branch rows per profile.
  - legacy: 2019-01-02 12:30, 01-05 06:45, 01-21 14:00, 03-01 08:15, 03-11 07:15, 03-14 04:45, 12-29 00:15;
  - corrected: the same, except 2019-01-01 23:45 in place of 03-14 04:45.
  - In every one, ref-v1 has H9 (or H8) forward at 0.05-0.15 t/h, and iescore has a small reversed flow of 0.002-0.016 t/h.
  - Both states are solutions:
    - iescore warm-started from the ref-v1 temperatures converges to the ref-v1 state (≤ 1.5e-9 t/h);
    - both states pass check_result and the evaluator T2 gates.
  - 2019-03-01 08:15 (fix_runner F1) is confirmed: HS1 22.9664 MW on one branch, 22.9499 MW on the other.
  - Full screen with donor warm starts:
    - 26 (legacy) / 29 (corrected) timestamps have 2-3 solutions;
    - all 58/67 solutions pass T2;
    - the pattern fits an S-shaped curve of the H9 flow [S];
    - the other timestamps are not proven unique.
  - 2019-03-29 00:15 has a single solution found; the period-2 behaviour there is an iteration difficulty.
- O3, engine limitation, ref-v1: the tight heat cap of 1000 is too low for 2019-01-01 23:45 and 2019-02-05 19:45 (NREL omega 1/16, 1616/1239 iterations needed).
  - Reproduction: scan/xval_2019/xval_ref_run.py --spec '{"profile":"legacy","tight":true}' on row 3440 of year_Y25.mat.
  - With cap H = 50000 both rows converge, to iescore's state.
  - Not fixed: it is not this track's code.
- O4, tolerance convention, iescore: at 2019-10-08 12:30 its Newton power flow stops at a mismatch of 9.99989e-11 p.u., just below tol 1e-10 (5.2e-8 MW vs pandapower). With tol 1e-13 it agrees.
- O5, formula constant: gas pressure differs from pandapipes by 0.10-0.16 kPa. The cause is the Demo constant 1.27e10 against the exact 1.2675e10. After rescaling, iescore differs by 4e-10 kPa and ref-v1 by 9e-7 kPa.
- No engine equation bug was found.

4. Gates and third-party checks [R]
- Evaluator T2 on 453 states per engine and profile (199 heating, 235 MH1, 19 surplus): all pass.
  - Worst ratio, ref-v1: gas law 0.48 (its stopping tolerance).
  - Worst ratio, iescore: T2-E-GLOBAL 0.062, the same value as ref-v1 (it comes from the evaluator).
- pandapower: template network converted once, template check 0.0 against a fresh conversion.
  - vs iescore: Vm ≤ 3.4e-14 p.u. (except O4);
  - vs ref-v1: Vm ≤ 8.8e-11 p.u.
- pandapipes demo-law: node withdrawals from each engine's own flows.
  - iescore: gas f ≤ 4.5e-8 m3/h, heat m ≤ 5.7e-13 t/h;
  - ref-v1: gas f 1.7e-6 m3/h, heat m 5.4e-8 t/h;
  - only hydraulics are checked; the pandapipes thermal solve does not converge on IES134.

5. Dataset ies134_2019_steady_v1 (gpu-host and compute-host ~/code/ai4r-ies134/datasets/ies134_2019_steady_v1/, 580 MB, sha256 verified)
- Files per profile:
  - electric.npz, gas.npz, heat.npz, cold.npz: node, branch and generator quantities, float64, with labels;
  - system.npz: slacks, losses, CCHP, flags (0 VALID, 1 DISPATCH_INVALID, 2 ALTERNATE_SOLUTION), limit_bits (enforced T3 limits from gates_v1.yaml), MH1 and reversal counts, identity, and per-field deviations from ref-v1 [35040 × 31] at default and at tight tolerance.
- Top-level files:
  - manifest.json: provenance and the solutions of every multiple-solution timestamp; no host names or absolute paths;
  - schema.json: JSON Schema of the manifest plus the array layout.
- Flag counts:
  - corrected: 14,454 / 20,557 / 29;
  - legacy: 14,457 / 20,557 / 26.
- Enforced T3 limit violations:
  - T3-L-V: 694 (corrected) / 269 (legacy);
  - T3-L-DS-S: 2,418 / 2,861.
- Cross-check evidence: gpu-host ~/code/ai4r-ies134/datasets/ies134_2019_steady_v1_xval/ (1.2 GB, README.txt, SHA256SUMS.txt).
- docs/dataset/:
  - README.md: data card with provenance, conventions, units, flags, cross-validation, limitations and the licence note "IES-134 terms unresolved, do not publish";
  - schema.json, dataset_sha256.txt;
  - 6 CSV tables and 5 PNG figures.

6. Tests: local 580 passed / 46 skipped; compute-host 606 passed / 15 skipped / 0 failed. The compute-host snapshot was rsync-verified and excludes only research/rqa/split_D-H2000.json.

7. Hand-offs
- a. Octave track: raise the tight cap.H (O3).
- b. RQ-A: the 26/29 multiple-solution states conflict with the pre-registered ALTERNATE_SOLUTION = A1-failure rule, so a branch rule or separate reporting needs a decision. The split files were not opened.
- c. Licence: add docs/dataset/ to release_licensing.pending.
- d. Registry/README: record the full-year cross-validation and the existence of multiple solutions.
- e. iescore: the default electric tolerance allows 5e-8 MW at the boundary (O4).

8. Cleanup: work/xval_dataset deleted on both servers (2.8 GB and 85 MB) and the local relay copy deleted. The split file was never copied; the slot directories were left in place.

## Tests

Local (macOS, Python 3.9.12), python3 -m pytest -q from the repository root: 580 passed, 46 skipped, 0 failed. compute-host (ai4r-ies-core, Python 3.11, IESCORE_NPZ set, rsync-verified snapshot without research/rqa/split_D-H2000.json): 606 passed, 15 skipped, 0 failed. No new test files were added: cases/tests/test_repo_layout.py rejects test directories outside the root testpaths, and pyproject.toml is not this track's file. The new scripts were exercised by the full-year runs: 4 × 35,040 default solves, 4 × 35,040 tight solves, 1,812 evaluator gate runs, 70,080 pandapower solves, 266 pandapipes cases and 2 × 14,438 multiple-solution probes.

## Not fixed

- ref-v1 tight configuration: heat cap 1000 too low under NREL omega 1/16 (2019-01-01 23:45 and 2019-02-05 19:45, legacy). Engine code, octave track: raise cap.H for tight runs or allow further halving. Results here use a cap-50000 rerun of those 2 rows.
- Multiple solutions: 26 (legacy) / 29 (corrected) timestamps have 2-3 solutions. The RQ-A pre-registered ALTERNATE_SOLUTION = A1-failure rule needs a parent decision (branch rule or separate reporting). Uniqueness of the other timestamps is not proven; the screen is a warm-start probe, not continuation or deflation.
- Licence: docs/dataset/ holds IES-134-derived tables and figures. The parent should add it to release_licensing.pending; it is removable without breaking code.
- iescore default electric tolerance 1e-10 p.u. allows 5e-8 MW slack-power error at the stopping boundary (2019-10-08 12:30). Documented; no change made (not this track's code).
- Windows not run for the scan/xval_2019 scripts (Linux servers only).