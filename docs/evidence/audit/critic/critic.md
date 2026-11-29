<!-- Saved verbatim by the parent session from the subagent's structured return (subagents could not write .md files). -->

# AI4R-IES134 critic: cross-report consistency and completeness (2026-10-25)

## Header
- **Reports reviewed.**
  - Phase 1: R1 RUN_NOTE, case_identity + case_registry_draft, demo_static_audit, evaluator_report, honglin_audit, paper2019_reproduction_spec, pro_recommendations.
  - Phase 2: demo_issues.json + demo_audit_verification.md, legacy_outputs_report, oss_ies_survey, oss_ai4r_survey, aris_lessons.
  - Phase 2, summary text only (their report.md was never written): paper2019_case1, ies134_vsi, ts_scan, env_cli.
  - Also read: A_Pro方案复审报告.md and A1_Pro逐条裁决表.md (deliverable A, 07:51), the handover doc, Readme.md, and the paper MinerU text.
- **Evidence classes.** [F] file, [U] user, [P] paper, [S] static inference, [R] run (dir given), [W] web.
- **What I ran myself.** No original file and no other agent's report was modified. Nothing was written inside ROOT.
  1. One derived probe on compute-host, P5 = P2 + E107→N22. One Octave run, about 15 s. Dir: `compute-host:~/code/ai4r-ies134/runs/critic/P5_QCWT_E108cfg_E107N22/`.
  2. Read-only recomputation of DS/CCHP/WT1/loss from the saved workspaces of R1, V04, V05 and P2, using local scipy 1.7.3.
  3. A recount of `experiments/ts_scan/runs.csv`.
  4. A comparison of the two Table B1 rating extractions, plus a conductor→rating tabulation.
  5. A read-only package metadata check of `ai4r-ies` on compute-host.
  6. A static read of `ai4r-ies134/methods/vsi2019/vsi2019/model.py`.
  7. Header reads of the config workbook (planning copy) and of paper MinerU md lines 135 and 362 and Table C1.

## 中文摘要
1. **最大矛盾。** DS_P 与无功分配“不可复现”（DI-06、demo-finalize KF-02、case_identity §7、A §0.2.3）已被 exp:outputs 的派生 P2 推翻。我从工作区复算：DS_Q 19.63636、CCHP Q −5.70099、WT1 Q 5.81990、网损 1.14460，与论文 19.6364、−5.701、5.82、1.145 吻合。DS_P 8.9276 很可能是 8.5276 的笔误 [S]。
2. **新实测 P5（P2 + E107→N22）。** 匹配被打破：DS_Q 19.357、WT1 Q 6.177、CCHP Q −5.778。说明论文结果用的是混合拓扑：E107 取 Demo 的 N79，E108/E109 取表 B1/Excel 的方向。DI-01 的 [S]“论文用 Demo 拓扑”只对一半；DI-02 建议的默认方向缺这条证据。
3. **论文匹配计分口径不一致。** 四份报告分别用 31、20、16、20 项作分母；HS1 的判定各不相同；evaluator §6 有 3 项按印刷精度并不相等。
4. **表 B1 容量。** 额定值严格按截面取值（25→1.68 … 400→8.71 MVA），像单根电缆载流量 [S]。冲突在于单回路拓扑与负荷/DS/CCHP 容量不匹配，不是单位错误。ies134_vsi “任何电压稳定裕度物理上不可采纳”的结论应改为有条件结论。WT1 的 Q 能力：论文 p.6 写明配 50 Mvar 无功发生器，ies134_vsi 称 ±50 不物理、取 ±15.78，与论文矛盾。
5. **交付物 B/C/D/E 均未成文。** A 早于第二阶段结果，引用了不存在的 report.md 和“B/C/E 文件”。4 份第二阶段 report.md 未落盘。

---

## 1. Contradictions between reports

### C-01 Paper DS_P / Q-split reproducibility (highest impact)
- **Claim A: not reproducible.**
  - demo_static_audit DI-06 (L161 "No tested variant reproduces DS_P … the WT1/CCHP Q split"; L164 "cannot serve as acceptance targets").
  - demo-finalize KF-02.
  - case_identity §7 L240 ("仍未解释的残差… 无法同时复现这些无功量").
  - A_Pro方案复审报告 §0.2.3 L49–53.
  - pro_recommendations §1.5.
- **Claim B: reproduced by a derived input set.** legacy_outputs_report L21, L192–202: P2 = initial Q + initial cold + initial WT tables + E108/E109 per config; it matches 18/20 printed quantities, and DS_P is a likely misprint.
- **My recomputation [R]** (paper values: DS P 8.9276, DS Q 19.6364, CCHP Q −5.701, WT1-bus Q 5.82, P loss 1.145):

| run | DS P | DS Q | CCHP Q | WT1-bus Q | P loss |
|---|---|---|---|---|---|
| R1 | 8.53459 | 19.85042 | −5.68438 | 5.45755 | 1.14386 |
| V04 (QCWT init, Demo E108/E109) | 8.52833 | 19.64064 | −5.68234 | 5.79829 | 1.14530 |
| P2 | 8.52762 | 19.63636 | −5.70099 | 5.81990 | 1.14460 |
| P5 (P2 + E107→N22) | 8.52579 | 19.35665 | −5.77776 | 6.17699 | 1.14276 |

  Sources: local workspaces `experiments/R1_abc1_octave/legacy_ws.mat`, `audit/demo/experiments/runs/V04_QCWTinit/`, `experiments/outputs/derived_probes/P2_QCWT_E108cfg/`. P5 is on compute-host.
- **Resolution.** The Q split and losses are reproduced by P2 at printed precision. DI-06, KF-02 and A §0.2.3 are superseded. DS_P 8.5276 vs the printed 8.9276 is a one-digit difference; with 8.5276 the P balance closes to −0.007 MW [S, outputs F5].
- **Residuals still unexplained.** N64 gas pressure (−0.086 kPa) and voltage angles (≤0.014°).

### C-02 Topology of the paper's computed run
- **Claims.**
  - DI-01 L132: "[S] paper's results were generated with the Demo topology".
  - DI-02 L142: default should follow the cold-corridor/figure evidence, i.e. the Demo orientation.
  - A M4 L162 and A §4 L183: 2026 config defaults to Excel (no evidence cited).
  - demo-finalize KF-03: needs a decision.
- **New evidence [R].** P2 needs E108/E109 per Table B1/Excel. P5 shows that also moving E107 to N22 breaks the match (table above). The paper's electric case is therefore a hybrid: Demo E107 (N79) + Table B1/Excel E108/E109 + initial Q/cold/WT tables. It matches neither the as-received Demo nor the configuration.
- **Updated source count.** E108/E109 is now 3 vs 3: {Demo, Figure B1, cold corridor} vs {Table B1, Excel, the paper's own computed results}. For E107, four documents say N22, but the paper's numbers were computed with N79.

### C-03 Paper-match scoring rules differ
- **Four denominators.**
  - case_identity: 31 items (abc1 20=/4~/7x; RECON 25/2/4) [F L235].
  - demo audit: 20 items (V00 10, V02–V04 14).
  - pro audit: 16 scalars (8 → 12).
  - outputs: P2 18/20.
- **HS1 19.50653 is judged four ways.** "~" in case_identity; "yes" in evaluator L324; a "miss" in outputs L200; "rounds to 19.507" in the demo audit.
- **The paper mixes rounding and truncation.**
  - P2 loss 1.14460 → 1.145 needs rounding; so does CCHP Q −5.70099 → −5.701.
  - HS1 19.50653 → 19.506 and lossQ 1.48516 → 1.48 look truncated [case_identity L241].
- **Fix.** One canonical paper-target table (FC-02).

### C-04 Table B1 ratings as operating limits
- **Treated as binding.** DI-24 L246 (11 overloads). ies134_vsi F6/§5.4: "any IES134 voltage-stability margin is physically irrelevant unless…" and "no IES134 voltage-stability margin is physically admissible".
- **Treated as unusable.** ts_scan F8: "cannot serve as operating limits as printed"; the OK class is empty.
- **Treated as separate.** A §4: limit checks listed separately, not a power-flow acceptance item.
- **My checks.**
  - Ratings are a pure function of conductor cross-section in both extractions, identical for E1–E111 [R]: 25→1.68, 35→2.03, 50→2.44, 70→3.03, 95→3.65, 120→4.19, 150→4.73, 185→5.40, 240→6.32, 300→7.29, 400→8.71 MVA. That is 97–503 A at 10 kV, i.e. per-cable ampacity values [S].
  - N1 outgoing capacity: E1 + E29 + E30 = 23.74 MVA vs DS 2×31.5 MVA [P Table C1]. E111 (400 mm², 8.71 MVA) vs CCHP 20 MW [F config 耦合设备配置].
  - The paper says YJLV22 (aluminium) [P MinerU md:362]; the config header says YJV22-3* (copper) [F 管线参数!G2].
- **Resolution.** The ratings are internally consistent. The single-circuit model cannot carry the dataset loads. ies134_vsi's admissibility statements must be made conditional on the limit source (see E5).

### C-05 WT1 reactive capability
- **ies134_vsi** §5.4(3): "±50 Mvar on 20–48 MW units is not physical (DI-25)". Its "cap" set uses WT1+ES7 ±15.78 Mvar.
- **Paper p.6** [P MinerU md:135]: WT1 is 48 MW in PV mode, "配置有容量为50 Mvar的无功发生器".
- **DI-25** only lists the limits.
- **Resolution.** WT1 ±50 Mvar is source-backed. Only the CCHP ±50 Mvar has no source; the config gives 20 MW electric only.

### C-06 Role of pandapower/pandapipes
- **A §2 and A1 PRO-012 (L20):** delete, because the equation family differs.
- **oss_ies K3 and L288:** a demo-law patch reproduces legacy gas to 8.2e-4 m³/h / 0.051 kPa and heat hydraulics to 0.0032 t/h, so it is recommended as the generic engine (role c). Heat thermal is blocked (K4).
- **Readme stage-1 step 2** requires arbitrary-topology tools.
- **Verdict.** This should be "modify", not "delete": keep it as a non-fidelity generic engine with an explicit law profile.

### C-07 Batch scalability
- **A §0.2.4 L55:** all 35,040 timestamps can be batch-generated; the bottleneck is not numerics.
- **ts_scan F2/F3/F12:**
  - 653 of 1,553 runs fail in the heat loop.
  - With fixed Demo dispatch, Apr–Oct is 100% failure and summer timestamps are not valid cases.
  - A full year is about 770 job-hours, roughly 21 h on 36 slots.

### C-08 Shared environment state
- **oss_ies L7:** "Nothing was installed into the shared ai4r-ies env."
- **env_cli K4:** the env has drifted.
- **My check [R]** (compute-host `ai4r-ies`): scipy 1.16.3 (pypi), pandapower 3.3.3, pandapipes 0.16.0. All three dist-info dirs have mtime 10-25 07:44 (server clock). pandapipes 0.16.0 requires pandapower==3.3.3.
- **Which reports ran on which state.** The evaluator and Honglin reports recorded pandapower 3.5.6 / scipy 1.17.1, i.e. before the change. paper2019_case1 recorded scipy 1.16.3, i.e. after.
- **Lock conflict.** The env_cli lock pins pandapower 3.5.6, so it cannot also host pandapipes 0.16, which role (c) assumes "in the existing ai4r-ies env".

### C-09 Runner version
- The demo audit §1 describes a fixed `tempdir/ai4r_ctx.mat`. That is the R1 runner, sha256 c3a9af44 (local copy `experiments/R1_abc1_octave/run_legacy_demo.m`).
- The current `ai4r-ies134/adapters/octave/run_legacy_demo.m` is sha256 1b023e45. It writes the context file next to out_mat, which requires an absolute out_mat (ies134_vsi §4.8.1).
- outputs F7 shows the two versions give bitwise-equal results. The design must pin the runner hash.

### C-10 Reporting basis of the gas pressure effect
- DI-21 / evaluator F7: ≤6.5 kPa (282.1–315.0 kPa, gauge).
- oss_ies K2 / L13: +100 to 109 kPa. That is an absolute-value comparison from naive pandapipes physics.
- The numbers are not comparable. Every report should state both gauge and absolute values.

### C-11 Physical heat loss
- 0.9452 MW (demo audit, 0.278 factor); 0.94594 (evaluator, exact 1/3.6); 0.946 (A).
- Erratum A6 reconciles them. The registry must record the conversion-factor convention.

### C-12 2019 case-1 "A0" ≠ spec A0
- The spec's A-G1 (spec L328; Mendeley well 2 at node 5, L260) differs from what case1 calls "A0": well 2 at node 4 and C_c = 1000 assumed.
- It should be renamed A0′ with deviation IDs.
- Spec §1.7 and A §7 still quote 1.25 pu / about 1.65 (electric-only E1). The unified-model result is 1.23 / 1.6017. A is stale here.

### C-13 "DC-EBM maps 1:1 onto 2019 case 1" (ies134_vsi §0.7, §5.3)
- **case1 §8:** in case 1, literal multi-energy maps are exactly 0. Constructed maps have an undetermined sign and move J_R away from the paper.
- **ies134_vsi's −25% term** comes from load co-variation under A-IES-M1: co-located heat loads grow with electric load. Bus 7 in the paper's Fig. 2 has no co-located heat load, so the term has no counterpart in the paper's experiment.
- **Scope of the "1:1".** It holds for the device placement (EB at the heat slack, so J_Pm and J_PTr ≠ 0), not for the J_R term being measured.

### C-14 ts_scan "58.7% exactly equals 58.74%"
- **My recount [R runs.csv], C25:** 284 of 494 samples (57.5%) have H < 20.001 MW, and all 284 failed. Of the 210 with H ≥ 20.001, 6 failed.
- The equality with the annual share is a coincidence. The correct statement is the conditional one: every sample below 20.001 MW failed, and 6/210 above it failed.

### C-15 Stray directories
- ts_scan says stray copies were removed from `ai4r-ies134/scan`.
- `ai4r-ies134/compute-hostode/` and `ai4r-ies134/gpu-host-tsode/` (488 KB each, containing scan/ and runs/env_cli/repo) still exist. env_cli disowns them.
- The names fit ts_scan's zsh `$h:c` mistake. Ask the owner before deleting.

### C-16 Honglin audit internal inconsistency
- Summary L26 says "须先修 6 处缺陷"; §11 L301 lists 10 IDs (B5, B6, B7, B9, B11–B14, B16, B19).

### C-17 Author records
- demo audit §9 L429 says the author's records would settle the open DS_P / Q-split question. The handover says not to ask the user again.
- With C-01 this is moot. Drop it from the questions; keep the N64 and angle residuals only as optional.

---

## 2. Unsupported or overstated claims

### (a) Run results described as reproduction or independent truth
- **O-01 "R1 reproduces the paper."**
  - Where: oss_ies L14 and L286 ("proven"); honglin §11 L296 ("已实测复现论文"); A1 PRO-012 L20; A §0.2.1 ("各项区间"); the task brief.
  - Facts:
    - R1 matches the printed V, gas and heat ranges and the heat panels.
    - It does not match the cold Ts range (6.986 vs 6.89).
    - The electric panels differ by ±0.0035 p.u. at N132/N133, 0.24 MW on E20, and up to 0.29 Mvar.
    - The Q split differs.
    - The paper-figure case needs derived P2.
- **O-02 "Table E1 38/38" is an input echo.** All 38 entries are set points (WT, PV, CCHP heat 10, P2G 3, EB/GB/EC/TS 0, ES), so this is not a result check. Affects outputs F1, R1 RUN_NOTE and A §0.2.1.
- **O-03 case1 "two independent implementations confirm it."**
  - True only for the electric blocks (MATPOWER makeJac/runpf).
  - The heat/gas checks (independent.py, complex-step on the same F) re-implement the same equations; S8's caveat is missing from the bottom line.
  - A1 is fitted to Fig. 4 p6, so the Q2/Q3 results under A1 are circular.
- **O-04 A §0.2.5 "门限有实测依据."**
  - The gates are calibrated on one same-implementation run.
  - The heat global-balance gate (1e-3 × load) passes with a margin of about 2× because of DI-11 (4.8e-4).
  - The gates cannot detect input-mapping or model errors (evaluator §7).
- **O-05 Evaluator independence is partial.**
  - It was written by the same model family in the same session and consulted MAIN.m for conventions (independence log C1–C8).
  - Its heat Newton solve also fails on zero-demand cases (ts_scan F6), so it cannot adjudicate the 338 zero-node timestamps.

### (b) Static or derived-path findings presented as legacy runtime failures
- **O-06 DI-18 "gas NaN accepted as converged".**
  - Demonstrated only in N03, which is modified code (damping removed).
  - Never observed on unmodified MAIN.m: across 1,553 ts_scan runs the gas loop never exited on NaN, and ies134_vsi saw complex pressures, not NaN.
  - Legacy-code silent failures that are demonstrated: heat NaN 520, iteration cap 102 and bad state 31 (ts_scan); complex gas pressure (ies134_vsi E, k ≥ 2.5); negative HS1 (−0.55 MW in ts_scan; k_H < 0.49 in ies134_vsi).
- **O-07 ts_scan attributions are co-occurrence only.**
  - 02-06 16:45 had "5 reversed pipes (DI-17)", but no N04-patched rerun tested causation.
  - "Zero-flow leaf → G → ∞" is [S]. Whether those states have a solution is undetermined, since both solvers fail.
- **O-08 ies134_vsi "J_r is classical under every control where the grid is slack".** This is overgeneral. It fails for voltage-dependent EB/P2G load models and for any non-electric output that depends on V/θ. The correct restriction: J_r is classical when no non-electric injection depends on electric states.

### (c) Paper matches claimed beyond print precision
- **O-09 Evaluator §6 (L319, L321, L324).** Three "yes" matches are wrong at printed precision:
  - line loss 1.14386 → 1.144 vs 1.145;
  - CCHP P 14.17727 → 14.177 vs 14.178;
  - HS1 19.5065 → 19.507 by rounding.
- **O-10 Spec V1–V3 ±10% bands were set after the results were known.** Spec L500–502 cite the E1 values inside the criteria. So case1's "pass" (−5.3%, +2.3%, +0.6 to +3.1%) is not a pre-registered test.
- **O-11 ts_scan F11 "Q = 18.271 equals paper".** True by construction of rule qs at 14:00; not evidence.
- **O-12 outputs F5: "DS_P usable as an acceptance target with caveat".** This conflicts with DI-06. An inferred misprint should only be a secondary check.
- **O-13 A §0.2.3 "论文工况已能精确定义" (25/31).**
  - Superseded by C-01/C-02.
  - The appendix mixes runs: E1(d) uses the initial cold allocation, E2(d) uses abc=1 cold (outputs F3).
  - Residuals remain.

### (d) Other
- **O-14** ies134_vsi admissibility verdicts depend on C-04/C-05.
- **O-15** outputs results_manifest lists Q 18.140 (DI-04) as "known-faulty". It is a case-identity difference, not a fault.
- **O-16** oss_ai4r prices and model availability are single-date [W] snapshots. aris_lessons quantitative postmortem numbers come from AI-authored files. Both reports acknowledge this. Re-verify before any purchase.

---

## 3. Coverage gaps against the final deliverables

### A — Pro plan review
- **Status.** Exists (A_Pro方案复审报告.md + A1, 137 rows) but predates the phase-2 outputs.
- **Dangling references.** `experiments/paper2019_case1/report.md` and `experiments/ies134_vsi/report.md` were never written, and "B/C/E 文件" do not exist.
- **Must revise:**
  - PRO-012 (C-06);
  - PRO-066/067 and M4 (C-02 evidence);
  - §0.2.3 (C-01) and §0.2.4 (C-07);
  - §7 numbers (1.23 / 1.6017; A0′);
  - PRO-083: now confirmed DEGENERATE, with one cold path (ies134_vsi F1/F3).
- **Must add:** ts_scan failure statistics, the env_cli CLI, and the Readme model-list corrections (oss_ai4r K11).

### B — Final plan for the Readme's three stages (mainland clients): no file
- **Stage 1 step 1** (search, download, extract, auto-complete parameters):
  - No component has been exercised.
  - Literature acquisition is IP-bound and has to stay a human step (aris open; CTBRI:93).
  - "Auto-complete missing parameters" must become "propose, provenance-tag, derived case" (aris K9, REQ-09).
- **Stage 1 step 2** (arbitrary topology):
  - The legacy code hard-codes the topology (DI-22).
  - pandapipes heat thermal is blocked (oss_ies K4).
  - The evaluator's Newton solvers could serve as the generic engine, but using them as the engine would destroy their validator independence. This tension is unresolved.
- **Stage 1 step 3:** done for IES134 (postprocess); not generic.
- **Stage 2:**
  - One paper→code instance exists (vsi2019). It was built by a Claude subagent from a detailed spec, not through the mainland or Codex channel, and nobody measured its time or tokens.
  - The Readme titles stage 2 "验证潮流方法性能" (validating power-flow method performance). The 2019 paper is a stability-index method, and on IES134 under legacy control it is DEGENERATE.
  - An evidence-backed stage-2 question is unanalysed: unified/decoupled Newton energy flow vs the legacy fixed point on the IES134 heating-season failure set. The evaluator's Newton solved 6/6 sampled legacy failures (ts_scan F6) [S].
- **Stage 3:** no runs; only aris REQ-01..49. No milestone has been sized for one 240-min run.
- **Mainland:**
  - The client model channel and budget are undecided.
  - The Readme's overseas priority models conflict with OpenAI/Anthropic regional policies (oss_ai4r K8).
  - The Readme model list needs corrections (K11).

### C — Executable design: code exists in parts, but there is no design document
- **Directory.** ai4r-ies134/{adapters, env, evaluator, ies134, methods, postprocess, scan} plus stray dirs.
  - Not a git repo (verified: `git rev-parse` fails).
  - No root pyproject.
  - The private GitHub repo was never pushed.
- **Module contracts.** None written.
  - Four separate derived-case builders: `audit/demo/experiments/make_variants.py`, `experiments/outputs/derived_probes/run_paper_case_probes.sh`, `scan/demo_io.py`, `methods/ies134_vsi/scenarios.py`.
  - Three flag/collect paths: `scan/summarize_one.py`, ies134_vsi `collect.py`, and the ies134 CLI keynumbers/evaluate.
- **Case registry.** `audit/case/case_registry_draft.yaml` is stale. It lacks:
  - the P2 paper-figure case;
  - the E2(d)-run object;
  - DERIVED-LEGACY-INJECT with A-Q and fixed-dispatch flags;
  - DC-EBM(-cap);
  - the 2019 A-sets;
  - the ts_scan taxonomy.
- **Versioning.**
  - The runner hash changed mid-session (C-09).
  - The env drifted (C-08).
  - openrsync silently skipped files (env_cli open).
  - Needed: git plus sha256 manifest verification.
- **Entry points.** `python -m ies134 {doctor,run-legacy,evaluate,report,all}` exists. scan, ies134_vsi and vsi2019 each have their own entry.
- **Environment.**
  - linux-64 lock only; Windows, macOS and MATLAB untested.
  - The pandapipes/pandapower pin conflict (C-08).
  - OCTAVE_HOME must be set when the env is not activated (env_cli K3).
  - CPF needs the eigs shim (ies134_vsi F10).
- **Independent validation.**
  - Gate thresholds differ between reports:
    - evaluator §8: heat ≤ 1e-2 K, load/source ≤ 1e-3 MW, gas balance ≤ 1e-2 m³/h;
    - demo audit §8: heat mixing ≤ 1e-3 °C, load ≤ 1e-4 MW, gas law relative ≤ 1e-5;
    - ts_scan plausibility: gas balance > 1 m³/h flags a failure;
    - env_cli regression: ≤ 1e-9 relative.
  - Needed: one three-tier gate:
    1. regression to reference (same implementation, per host and BLAS setting, failure sub-classes pooled);
    2. physics residual (evaluator);
    3. plausibility and limits with declared sources.
- **240-min orchestration.** Not designed and not dry-run. Constraints already found:
  - api.openai.com is unreachable from both servers (oss_ai4r), so Codex must run on the user's Mac and drive the servers over ssh. Local disk has 37 GiB free (92% used) [R df].
  - GitHub is intermittent from the servers.
  - Concurrency incidents (ts_scan duplicate queue; ies134_vsi throttled by another agent's 24 jobs) mean a job lock or queue is needed.
  - Every run needs absolute paths, its own TMPDIR, OPENBLAS_NUM_THREADS=1 and an out-of-process timeout (the gas loop is uncapped).
  - Failing heat runs take a median of about 126 s, against 13 s for solved runs.
- **Zero new payment.**
  - Whether the authorized dev-side Codex channel may be used for a client project is unconfirmed (oss_ai4r open #3).
  - Client side: Bailian Coding Plan bans automation (oss_ai4r K8), which contradicts aris REQ-30's assumption of token plans. Unattended domestic runs therefore imply new payment unless CTBRI provides compute.

### D — First implementation tasks: not written. Proposed order
1. Persist verbatim the four unwritten reports: `experiments/{paper2019_case1,ies134_vsi,ts_scan,env_cli}/report.md`.
2. Revise A (items listed under A above).
3. Case registry v1:
   - legacy/abc1..4;
   - paper_2026/fig_case (≈P2, hybrid topology);
   - paper_2026/E2d_run;
   - dataset/2019-02-06T14:00;
   - the derived families;
   - the canonical paper-target table.
4. git init plus private push, root pyproject, one test command, pinned runner hash, stray-dir cleanup after owner OK.
5. Two locked envs: core (pandapower 3.5.6) and pp (pandapipes 0.16 + pandapower 3.3.3). Retire or rebuild the shared ai4r-ies.
6. One `run-derived` builder with MOD_NOTE and manifest.
7. One guard set: iteration cap, `any(~isfinite)`, complex values, runpf success, rcond log, energy balance, Q limits, ratings flagged as "source-disputed".
8. Gate spec plus tests.
9. A 240-min dry run (local Codex → ssh).
10. Choose the 240-min research question after the E answers.

### E — Minimal user questions: not written. Proposed set

Blocking:
1. **E1.** Canonical E108/E109 endpoints for the config case: Table B1/Excel (= the paper's computed run) or Demo/Figure B1/cold corridor? The legacy case stays unchanged either way.
2. **E2.** Dispatch and Q rule for any timestamp other than 2019-02-06 14:00 (CCHP heat 10 MW, HS2 10.001, GS2, ES, P2G; Q from the static Qd/Pd ratio): keep the Demo fixed values (heating season only), or provide a rule?
3. **E3.** IES134 migration: accept DC-EBM-cap as a labelled derived control, or stop at DEGENERATE? If stopping, what should the 240 min go to?
4. **E4.** May the authorized Codex channel run unattended for this client project? Will CTBRI provide client-side compute or API access?

Non-blocking, with defaults:
5. **E5.** Table B1 ratings: enforce or keep informational? (default: informational) CCHP Q capability? (default: ±50 flagged unknown; WT1 ±50 [P])

Defaults without asking:
- Gas pressure basis = code convention, with the gauge variant reported.
- MinerU local only.
- Mendeley data used for research only (CC BY-NC).

---

## 4. Follow-up checks
- **FC-01 (done) P5 probe.**
  - Commands (compute-host, env `ai4r-ies`; `LEGACY=~/code/ai4r-ies134/legacy`; `W` = absolute scratch copy of `$LEGACY/demo_mef`):
    ```
    sed -i '438s/^/% [DERIVED-MOD] /;18s/^/% [DERIVED-MOD] /;435s/^/% [DERIVED-MOD] /' $W/MAIN.m
    sed -i '266s/^55\t107/22\t107/;267s/^21\t108/20\t108/;268s/^20\t109/21\t109/' $W/Edata.m
    OPENBLAS_NUM_THREADS=1 TMPDIR=$W.tmp timeout -k 10 600 octave --no-gui --norc --eval "addpath('$LEGACY');run_legacy_demo('$W','<abs R>/legacy_ws.mat')"
    ```
  - Result: see C-01/C-02. Dir: `compute-host:~/code/ai4r-ies134/runs/critic/P5_QCWT_E108cfg_E107N22/`.
- **FC-02 Canonical paper-target scoring.**
  - Scope: the 31 items of case_identity §7.1.
  - Rule: '=' if |Δ| ≤ 0.5 unit in the last printed digit, '~' if ≤ 1 unit, 'x' otherwise; report rounding and truncation separately.
  - Workspaces to score: `experiments/R1_abc1_octave`, `audit/demo/experiments/runs/V0*`, `audit/case/runs/{abc1,var_*}`, `experiments/outputs/derived_probes/P1–P4`, and P5.
- **FC-03 Does DI-17 cause the heating-season failures?**
  - Timestamps: A25 2019-02-06T16:45; C25 01-03 16:00, 01-17 22:00, 12-17 08:00, 11-09 22:00, 12-31 00:30.
  - Steps: `scan/prepare_runs.py`, then apply the N04 patch from `audit/demo/experiments/runs/N04_reversal_fix_instr/MOD_NOTE.txt`, then `~/code/ai4r-ies134/scan/run_one.sh <dir> 600`.
  - Compare against the evaluator's HS1 (`experiments/ts_scan/aux/evaluator_sample_digest.csv`).
  - Label: derived numerical_change.
- **FC-04 Evaluator Newton on all heating-season legacy failures.**
  - Run `scan/eval_sample.sh` on every runs.csv row with primary_class ∉ OK*, n_H_zero_nodes == 0 and in_H ≥ 20.001 (only 6 of these were sampled before).
  - This sizes the stage-2 "flow-method" question.
- **FC-05 Env reconciliation, both servers.**
  - `conda list -n ai4r-ies --explicit --md5` and `pip freeze`, diffed against `ai4r-ies134/env/locks/*`.
  - Then in each env: rerun `pytest -q` in `ai4r-ies134/evaluator`, and `python -m ies134eval.run_eval --ws ~/code/ai4r-ies134/runs/R1_abc1/legacy_ws.mat --labels ~/code/ai4r-ies134/legacy/demo_mef --out <dir>`; diff residual_summary.csv.
- **FC-06 Table B1 ratings.** Check the catalogue ampacity of 8.7/15 kV YJLV22 vs YJV22 3×{25…400} (web). Ask the authors whether branches are multi-circuit; the config says YJV22, the paper YJLV22.
- **FC-07 ies134_vsi CPF with source-based limits.** Rerun with WT1 ±50 Mvar [P] and CCHP ±12.39 (assumed), using `vsi_cpf.m` in `gpu-host:~/code/ai4r-ies134/runs/ies134_vsi/cpf/`. Report the PV→PQ points.
- **FC-08 (optional) MATLAB-vs-Octave regression on all networks.** Extend `audit/case/analysis/anomaly_blocks.py` to all 44 columns of the fault-sheet blocks that can be rebuilt as derived cases. Only cold/CCHP has been compared so far (1e-14).
- **FC-09 vsi2019 A0′.** `grep -n A-G1 ai4r-ies134/methods/vsi2019/vsi2019/case.py` vs spec L328. Add deviation IDs: well 2 at node 4, C_c = 1000.
- **FC-10 P2 at tight tolerance.** Apply the N01 diff to P2 to test whether the N64 −0.086 kPa and angle residuals are stopping-rule noise. N01 moved pressures by only 6e-5 kPa, so "no" is expected; if so, stop pursuing.
- **FC-11 Server disk.** `ssh gpu-host 'du -sh ~/code/ai4r-ies134/runs/*'` and `ssh compute-host 'df -h ~'`. Apply env_cli's cleanup (it keeps fresh_tuna, the bundle and the tarball) only after user OK.
- **FC-12 240-min dry run.** From the Mac, `codex exec` with a contract that runs `ssh compute-host 'cd ~/code/ai4r-ies134 && python -m ies134 all --abc 1 --out <abs>'`. Record wall time, token telemetry and reference_check.
- **FC-13 Dangling references.** `ls design_claude_2026-10-25/experiments/*/report.md` (currently absent), then fix the links in A.

## 5. Consistencies confirmed (do not redo)
- **Inputs and mapping.**
  - Column→node mapping agrees across case_identity §4, demo audit §5 and the ts_scan asserts.
  - abc=1 = 2019-02-06 14:00 in case_identity, the demo audit and ts_scan (V0 bitwise equal to R1).
  - Table B1 extractions are identical.
- **Demo defects.** The heat-loss artefact appears consistently in the demo audit, the evaluator and the outputs digitisation (1.2e-6 MW). The WT1/CCHP name swap and the GB permutation are likewise confirmed.
- **Coupling.**
  - One-pass coupling is exact: DI-28 agrees with ies134_vsi's invariance tests, which give exactly 0.0.
  - The cold CCHP path is the only cross-carrier block feeding the electric grid, so keeping cold is load-bearing (ies134_vsi F3).
  - J_r is classical QV in 2019 case 1 (spec item 3, case1 §7) and in IES134 (ies134_vsi).
- **Legacy heat loop and implementation.**
  - Zero net heat demand breaks the legacy heat loop: ts_scan 338/338, ies134_vsi D1 s=1.0, and the DI-15 0.114 MW workaround.
  - vsi2019 does not inherit Honglin B11/B13: source mixing uses the realized direction (model.py:291–338) and load rows are keyed on heat_load > 0 (model.py:120, 386–396) [F, read].
  - Determinism holds per host and BLAS setting (outputs F7 = ts_scan F1 = env_cli K2).

## Key findings (structured)

- **CF-01** (R+P+S) The claim that DS_P and the WT1/CCHP reactive split cannot be reproduced (DI-06, demo-finalize KF-02, case_identity §7, A §0.2.3) is contradicted by the derived probe P2. P2 uses the initial Q, cold and WT tables plus E108/E109 oriented as in the config. It reproduces DS_Q 19.63636, CCHP Q -5.70099, WT1 Q 5.81990 and P loss 1.14460 against the paper's 19.6364, -5.701, 5.82 and 1.145. DS_P 8.9276 is most likely a misprint of 8.5276. — evidence: Recomputed from experiments/outputs/derived_probes/P2_QCWT_E108cfg/legacy_ws.mat, R1 and audit/demo/experiments/runs/V04_QCWTinit. The contradicted text: demo_static_audit.md L161 and L164, case_identity.md L240, A_Pro方案复审报告.md L49-53. Source of the misprint inference: legacy_outputs_report.md L21 and L200-202. — impact: Phase-1 and phase-2 reports and deliverable A state the opposite. The case registry and the paper-target acceptance list must be rebuilt around P2. The question about author records can be dropped.
- **CF-02** (R) The paper's computed electric case used a hybrid topology: E107 from N79 as in the Demo, and E108/E109 oriented as in Table B1/Excel. When the critic's own probe P5 also moves E107 to N22, the match breaks. — evidence: compute-host:~/code/ai4r-ies134/runs/critic/P5_QCWT_E108cfg_E107N22: DS_Q 19.35665, WT1 Q 6.17699, CCHP Q -5.77776, loss 1.14276. Compare P2 at 19.63636, 5.81990 and -5.70099. — impact: DI-01's static claim that the paper used the Demo topology is only half right, and DI-02's default lacks this evidence. On E108/E109 the sources now split three against three, so the canonical endpoints are a user question (E1).
- **CF-03** (F) Paper-match scoring is inconsistent across reports. The denominators are 31, 20, 16 and 20 items. HS1 is judged four different ways. Evaluator §6 counts three items as matching that do not match at printed precision: P loss 1.14386 vs 1.145, CCHP P 14.17727 vs 14.178, and HS1 19.5065. — evidence: case_identity.md L235 and L241; demo_static_audit §6; pro_recommendations §1.5; legacy_outputs_report.md L192-200; evaluator_report.md L319, L321 and L324. — impact: A single canonical paper-target table with a fixed list of items and an explicit tolerance in the last printed digit is needed (FC-02).
- **CF-04** (R+P+F+S) Table B1 ratings are a pure function of conductor size (25 mm2 gives 1.68 MVA, 400 mm2 gives 8.71 MVA), which is consistent with per-cable ampacity. The conflict is with the single-circuit topology and with the capacities: N1 has 23.74 MVA of outgoing lines against a DS of 2x31.5 MVA, and E111 is rated 8.71 MVA against a 20 MW CCHP. It is not a unit error. The paper says YJLV22 cable while the config says YJV22. ies134_vsi's claim that no voltage-stability margin is admissible depends on treating these ratings as limits, and ts_scan says they cannot be used as printed. — evidence: methods/ies134_vsi/ies134_branch_ratings_tableB1.csv and scan/table_b1_ratings.csv, identical for E1-E111; paper MinerU md:362 and Table C1; config 管线参数!G2 and 耦合设备配置. — impact: Make the ies134_vsi admissibility statements conditional. Ratings stay an informational flag unless the user decides otherwise (E5).
- **CF-05** (P) ies134_vsi calls WT1's ±50 Mvar 'not physical' and uses a cap of ±15.78 Mvar. The paper (p.6) states that WT1 is equipped with a 50 Mvar reactive generator. Only the CCHP's ±50 Mvar has no source. — evidence: planning/round2_2026-10-25/2026_IES134_system_MinerU.md:135; ies134_vsi summary §4.1 and §5.4(3). — impact: Any PV->PQ study on IES134 should use WT1 ±50 Mvar. The CCHP reactive capability remains an open assumption.
- **CF-06** (F+R) Deliverable A deletes the pandapower/pandapipes route on the grounds of a different equation family. oss_ies shows that a demo-law patch reproduces legacy gas to 8.2e-4 m3/h and heat hydraulics to 0.0032 t/h; only the heat temperature solve fails to converge. — evidence: A1_Pro逐条裁决表.md L20 (PRO-012); oss_ies_survey.md L16-18 and L288; gpu-host runs/oss_ies scale_out/ies134_scale_check.json. — impact: The verdict should be 'modify' rather than 'delete': keep it as a non-fidelity generic engine with an explicit law profile. This covers Readme stage-1's arbitrary-topology requirement.
- **CF-07** (R) The shared ai4r-ies env on compute-host was changed at 10-25 07:44 (server clock). Installing pandapipes 0.16.0, which pins pandapower==3.3.3, replaced pandapower 3.5.6 and the conda scipy 1.17.1 with a PyPI scipy 1.16.3. So the evaluator and Honglin reports ran on a different env than paper2019_case1, and the env_cli lock (pandapower 3.5.6) cannot host pandapipes. — evidence: compute-host importlib.metadata: pandapipes requires ['pandapower==3.3.3']; dist-info mtimes 07:44; env versions recorded in evaluator_report.md (3.5.6 / 1.17.1) and in case1 (scipy 1.16.3); oss_ies L7 says nothing was installed into the env. — impact: Two locked envs are needed, and every run.json should record an env hash.
- **CF-08** (F+R) Overstated reproduction claims. 'R1 reproduces the paper' appears in oss_ies, honglin §11, A1 PRO-012 and A §0.2.1. In fact R1 matches only the V/gas/heat ranges and the heat panels; the cold Ts range, the electric panels and the Q split need the derived P2. 'Table E1 38/38' is an input echo of set points, not a result check. The spec's V1-V3 ±10% bands were set after the results were known. — evidence: oss_ies_survey.md L14 and L286; honglin_audit.md L296; A1 L20; legacy_outputs_report.md L138-146; paper2019_reproduction_spec.md L500-502. — impact: Rewrite the claims as 'reproduces legacy abc=1 and these printed ranges'. Treat case1's V1-V3 passes as weak evidence.
- **CF-09** (F+R+S) Findings shown only on modified code are presented as legacy failures. The 'gas NaN accepted as converged' path was demonstrated only in N03, where damping was removed. In 1,553 runs of unmodified MAIN.m the gas loop never exited on NaN. ts_scan's attribution of the 16:45 failure to DI-17 and of zero-node failures to G->inf rests on co-occurrence or static inference only. — evidence: demo_audit_verification V-6 (N03); ts_scan summary §5 (gas 1553/1553 converged, never NaN) and §4/§6; ies134_vsi §4.8.3 (complex pressures, not NaN). — impact: Keep DI-18's NaN path labelled as demonstrated on a modified path. Run FC-03 (N04 patch on the failing timestamps) before claiming that DI-17 causes the failures.
- **CF-10** (F+S) ies134_vsi says DC-EBM 'maps 1:1 onto 2019 case 1'. In case 1, the multi-energy J_R maps are either exactly zero or of undetermined sign, and they move J_R away from the paper. The -25% term in ies134_vsi is a load co-variation term under assumption A-IES-M1, which has no counterpart in the paper's Fig. 2. — evidence: paper2019_case1 summary §8 and KF4; ies134_vsi summary §0.7, §2.5 and §5.3. — impact: Any IES134 migration research question must state that the J_R term is a construct of this project, and report J_R(a) alongside it.
- **CF-11** (F) Deliverables B, C, D and E do not exist. A predates phase 2 and points to report.md files and B/C/E files that are absent. The four phase-2 report.md files were never written. The case registry draft is stale: it lacks P2, the E2(d) run, DERIVED-LEGACY-INJECT, DC-EBM and the 2019 assumption sets. — evidence: ls design_claude_2026-10-25 lists only A_Pro方案复审报告.md and A1_Pro逐条裁决表.md; experiments/{paper2019_case1,ies134_vsi,ts_scan,env_cli} contain no report.md; audit/case/case_registry_draft.yaml L124-147. — impact: Before synthesis: save the four reports verbatim, revise A, then write B-E using sections 3-4 of this critic.
- **CF-12** (R+F) Executable-design gaps. ai4r-ies134 is not a git repo and has no root pyproject. There are four separate builders for derived cases and three separate flagging paths. Gate thresholds are inconsistent across the evaluator, the demo audit, ts_scan and env_cli. The runner hash changed mid-session (c3a9af44 to 1b023e45). Stray directories compute-hostode and gpu-host-tsode remain. — evidence: git rev-parse fails; shasum of adapters/octave/run_legacy_demo.m vs experiments/R1_abc1_octave/run_legacy_demo.m; evaluator_report §8 vs demo_static_audit §8 vs the ts_scan taxonomy vs the env_cli reference rule. — impact: Deliverable C must define one case-card schema, one run-derived builder, one three-tier gate and VCS-pinned versions.
- **CF-13** (R+F+W) Constraints for the 240-minute orchestration. api.openai.com is unreachable from both servers, so Codex has to run on the user's Mac (37 GiB free, 92% used) and drive the servers over ssh. Concurrency incidents occurred: a duplicate ts_scan queue, and contention with another agent. Runs need absolute paths, the eigs shim for CPF, OPENBLAS_NUM_THREADS=1 and an out-of-process timeout. On the client side, coding plans forbid automation, which conflicts with ARIS REQ-30's assumption of token plans. — evidence: oss_ai4r K8 and K10; df on the Mac; ts_scan §10 incident 1; ies134_vsi §4.1 and §4.8; aris_lessons REQ-30 (L229); oss_ai4r L48. — impact: Design and dry-run the orchestration (FC-12). Ask the user about the scope of the Codex channel and the client-side budget (E4).
- **CF-14** (R) ts_scan says the 58.7% failure rate 'exactly equals' the 58.74% annual share of hours with heat below 20.001 MW. That is a coincidence. In the C25 sample, all 284 points below 20.001 MW (57.5% of 494) failed, and 6 of the 210 points above it failed. — evidence: Recount of experiments/ts_scan/runs.csv (set=C25, in_H, primary_class). — impact: State the mechanism as conditional failure rates, not as an identity of percentages.
- **CF-15** (R+S) Cross-report consistency that a stage-2 decision can rely on. J_r reduces to the classical QV Jacobian both in 2019 case 1 and in IES134. The cold path through the CCHP is the only electric cross-carrier block in IES134. The evaluator's Newton solver handles heating-season states on which the legacy loop fails. A question nobody has analysed fits the Readme's stage-2 title 'flow-method performance': unified/decoupled Newton vs the legacy fixed point on IES134. — evidence: spec item 3; case1 §7; ies134_vsi F1/F3; ts_scan F6 (6/6 sampled cases solvable). — impact: This is an alternative for the 240-minute research run if DC-EBM-cap is rejected. FC-04 sizes it.

## Risks / open questions

- E1 (blocking): canonical E108/E109 endpoints for the config case. Option one is Table B1/Excel, which matches the paper's own computed run. Option two is Demo/Figure B1/cold corridor. The legacy case stays as received either way.
- E2 (blocking): dispatch rule and Q rule for timestamps other than 2019-02-06 14:00 and for the 2026 config. Is the fixed Demo dispatch valid only in the heating season? Is the Q-to-P ratio a declared assumption?
- E3 (blocking): accept DC-EBM-cap as a labelled derived control for the IES134 migration, or stop at the DEGENERATE verdict? If it stops, choose the 240-minute research question: the unified-Newton vs fixed-point flow question, or a stage-3 mini milestone.
- E4 (blocking): may the authorized Codex channel run unattended for this client project? Will CTBRI supply client-side compute or API access? Without it, zero new payment rules out unattended runs on domestic models.
- E5 (non-blocking): should Table B1 ratings be enforced as limits or kept informational, and are the branches multi-circuit? (The paper says YJLV22, the config says YJV22.) What is the CCHP reactive capability? WT1's ±50 Mvar is backed by the paper.
- Unexplained paper residuals remain in every case: N64 gas pressure -0.086 kPa and voltage angles up to 0.014°. DS_P 8.9276 -> 8.5276 is an inference, not confirmed by the authors.
- The P5 probe is a single run on compute-host. Its conclusion (E107 = N79 in the paper's run) rests on a shift of about 0.28 Mvar in DS_Q and 0.36 Mvar in WT1 Q, far above print precision, but it has not been repeated on gpu-host.
- Whether the 338 zero-demand heat states have any physical solution is undetermined, because the legacy loop and the evaluator's Newton both fail. A generic heat engine needs an explicit rule for zero-flow pipes.
- If the evaluator's Newton solvers are reused as the generic engine, they lose their role as the independent validator. A separate validator would then be needed.
- The cause of the shared-env change is attributed to the pandapipes 0.16 install from package metadata and timestamps. Who ran that install is not recorded.
- The stray directories ai4r-ies134/compute-hostode and gpu-host-tsode (488 KB each) and about 24 GB of env_cli artifacts on gpu-host should be cleaned up only with owner or user approval.
- The four phase-2 reports exist only as subagent return text. Until they are saved, deliverable A and any synthesis cite files that do not exist.
- This critic report itself was not written to disk because of the harness rule against subagent report files. The orchestrator should save the summary to audit/critic/critic.md.
