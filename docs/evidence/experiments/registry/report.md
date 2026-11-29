<!-- Saved verbatim by the parent session from the subagent's structured return. -->

# AI4R-IES134 case registry v1, case-card schema and three-tier gate (critic CF-11 / CF-12)

Date 2026-10-25. Output dir `design_claude_2026-10-25/experiments/registry/` (188 KB). Code dir `ai4r-ies134/cases/`.
Evidence classes: [F] file:line, [U] user, [P] paper page, [S] inference, [R] our run (dir given), [W] web (not used).
No original file and no other agent's report was modified. run.json files were read only. Nothing was run in Octave.
One server action: a portability test in `compute-host:~/code/ai4r-ies134/runs/registry_check/` (63 small files, pytest only).

## 0. 中文摘要
1. 写成 `ai4r-ies134/cases/registry.yaml`（v1，44 张工况卡）。它取代 `case_registry_draft.yaml`，补齐 critic 列出的全部缺项。
   - legacy：asis/abc1..4，以及 Honglin D1。
   - paper：2026 的 reported_5.1、fig_case（即 P2，混合拓扑）、E2d_run；2019 case 1 的 A0′。
   - dataset：2019-02-06T14:00（全精度）、异常数据集故障表。
   - derived：DERIVED-LEGACY-INJECT 族、cfg2026 候选、paper 溯源探针 V01–V08 和 P1/P3/P4/P5、数值与设备微算例、DC-EBM 与 DC-EBM-cap、2019 的 A1–A12。
   - method：评估器自解、pandapipes demo-law、CPF。
   - ts_scan 结局分类写成枚举，附热网失败子类合并规则。
2. 三个 JSON Schema 在 `ai4r-ies134/cases/schema/`。
   - case_card。
   - run_record：覆盖 `python -m ies134 run-legacy` 实际写出的全部字段，另加 v1 provenance 块：env hash、runner hash、config / timeseries-case / code-model / result-env 四条版本线。
   - validation_report：T1 回归、T2 物理残差、T3 合理性与限值；限值带来源，表 B1 额定值标为 source-disputed。
3. 四处阈值不一致已统一到 `gates_v1.yaml`。两处旧阈值会让 R1 自己不过：
   - 演示审计的混合温度门限 1e-3 °C，在精确 1/3.6 换算下 R1 为 1.41e-3 K，不过；该门限只在 0.278 口径下成立。
   - 评估器“耦合恒等式 ≤1e-9 相对”，套到按流量重算的 CCHP 供热（1.5e-6 相对）上也不过。
4. 校验器 `validate_cases.py` 带内置子集校验引擎，因为 compute-host 的 ai4r-ies 环境没有 jsonschema。本地 pytest 25/25 通过；compute-host 上 19 通过、2 跳过。注册表、门限、9 个 run.json、v1 provenance 推导、9 份三层验证报告全部通过 schema 校验。
5. 校验过程中的新发现：
   - CLI 的 run.json 格式在会话中途变过：k4080_fresh_tuna 缺 threads_env_octave。
   - case YAML 在两批运行之间改过（sha c84c995b 与 2f8acd81）。
   - env 指纹能把漂移的共享环境（8ee064f4）与锁定环境区分开；锁定环境在两台主机上一致（78eb623c）。
   - T1 跨主机最大差在收敛诊断量 MAX_mERROR_H 上，为 6.1e-11，离 1e-9 只有 16 倍余量。

## 1. Deliverables
| path | content | sha256 |
|---|---|---|
| ai4r-ies134/cases/registry.yaml | registry v1, 44 case cards + enum definition blocks + outcome taxonomy | e0817c85 |
| ai4r-ies134/cases/gates_v1.yaml | 46 gates (T1 4, T2 20, T3 22) + outcome rules + reconciliation table | bd593555 |
| ai4r-ies134/cases/schema/case_card.schema.json | JSON Schema 2020-12 | b9e67487 |
| ai4r-ies134/cases/schema/run_record.schema.json | emitted run.json fields + v1 provenance | 290732c9 |
| ai4r-ies134/cases/schema/validation_report.schema.json | three-tier report | 5182f2c2 |
| ai4r-ies134/cases/validate_cases.py | validator CLI (registry / gates / runs / derive-provenance / build-report / all) | ac984c37 |
| ai4r-ies134/cases/tests/test_validate_cases.py | 25 pytest tests | 43545cd1 |
| experiments/registry/validate_run.log | full local run, both engines | |
| experiments/registry/pytest.log | 25 passed | |
| experiments/registry/run_provenance_v1.json | derived v1 provenance for the 9 env_cli run.json | |
| experiments/registry/validation_reports/*.validation.json | 9 three-tier reports | |

Reproduce: `python3 ai4r-ies134/cases/validate_cases.py all --check-paths` (exit 0); `python3 -m pytest -q ai4r-ies134/cases/tests`.

## 2. Registry v1 (`cases/registry.yaml`)
Field set per card: id, aliases, kind (case | family | data | target), family (legacy | paper | dataset | derived | method), role, base, input_differences (file, lines, action, detail), topology (label + E107/E108/E109/E112), q_rule, cold_rule, wtpv_version, dispatch, control_mode, evidence (path, host, class), status (verified | diagnostic), status_basis, used_by (keys of `reports`). Optional fields: key_results, matches, residuals, parameters/instances (families), assumptions/deviations, reported.

The topology labels are defined by Edata.m:266-268 [F].
- DEMO: E107 N79, E108 N21->N132, E109 N20->N133.
- HYBRID: Demo E107 with E108/E109 per Table B1.
- CFG: E107 N22, E108 N20, E109 N21.
- E107CFG: E107 N22 with the Demo E108/E109.

| id | family/kind | topology | Q | cold | WT/PV | dispatch | status | evidence |
|---|---|---|---|---|---|---|---|---|
| legacy/asis/abc1 | legacy/case | DEMO | timeloadQ row (18.140) | Demo row 1 | v2025 3dp | demo_fixed | verified | R1 + 28 runs [R] |
| legacy/asis/abc2..4 | legacy/case | DEMO | rows 2-4 (no source) | rows 2-4 (not from data) | v2025 3dp | demo_fixed | verified | case/runs/abc2-4, demo A02-A04 |
| legacy/honglin/D1-asis | legacy/case | NA | – | – | – | case_specific | verified | honglin H0 |
| paper_2026/reported_5.1 | paper/target | UNDETERMINED | – | – | – | Table E1 = Demo | verified (transcription) | PDF p.9-10, 32 [P] |
| paper_2026/fig_case (≈P2) | paper/case | HYBRID | static Qd 18.271 | static Cdata | static WT 2dp | demo_fixed | diagnostic | derived_probes/P2 [R] |
| paper_2026/E2d_run | paper/case | UNDETERMINED | ? | Demo row 1 | ? | demo_fixed | diagnostic | outputs comparison [R] |
| dataset/2019-02-06T14:00 | dataset/data | NA | none in data | workbook full | v2025 or v2026 | none in data | verified | match_rows_out.txt [F] |
| dataset/anomaly-fault-sheets | dataset/data | DEMO | timeloadQ | per block | v2025 3dp | per fault | verified | anomaly_blocks [F+R] |
| derived/legacy-inject (DERIVED-LEGACY-INJECT) | derived/family | DEMO | qs or q1 | workbook full | v2025 or v2026 | demo_fixed | diagnostic (builder verified) | ts_scan runs.csv |
| derived/cfg2026 (T1400..T1445) | derived/family | DEMO | Demo row k | workbook full | v2026 | demo_fixed | diagnostic | case/runs/c26_* |
| derived/probe/V01..V08, P1, P3, P4, P5, var_allstatic, scan_dsp | derived | DEMO/HYBRID/CFG/E107CFG | per edit | per edit | per edit | demo_fixed | diagnostic | demo/case/outputs/critic dirs |
| derived/numerical/N01..N05, D01, D02, instrumented | derived | DEMO | demo row | demo row | v2025 3dp | demo_fixed or set points | diagnostic | demo_audit runs |
| derived/vsi/ramps, DC-EBM, DC-EBM-cap | derived/family | DEMO | scaled at constant pf | row 1 or scaled | v2025 3dp | dc_ebm / dc_ebm_cap | diagnostic | ies134_vsi |
| paper_2019/case1/A0p (A0′) | paper/case | NA | – | – | – | case_specific | diagnostic | case1 data/A0 |
| derived/case1/A1_gascal, A2-A12 | derived | NA | – | – | – | case_specific | diagnostic | case1 data/A* |
| derived/honglin/probes | derived/family | NA | – | – | – | – | diagnostic | honglin exp |
| method/evaluator-own-solve, pandapipes-demo-law, ies134-cpf | method | DEMO | – | – | – | – | diagnostic | evaluator, oss_ies, vsi |

Points the registry fixes:
- **paper_2026/fig_case.** The case is ≈P2.
  - Edits: MAIN.m:18, :435 and :438 commented out; Edata.m:267-268 from-bus swap.
  - Topology HYBRID: Demo E107 (N79) with E108 N20->N132 and E109 N21->N133.
  - Match [R outputs §5.4]: V ≤5.2e-6 p.u.; 18/20 printed values.
  - It does not reproduce Fig. E2(d). That panel is paper_2026/E2d_run, which used the abc=1 cold row (C1/C5 309.28 t/h).
  - P5 (critic) breaks the match. Status diagnostic: it is evidence of provenance and does not define the baseline (user question E1).
- **dataset/2019-02-06T14:00.** Data row 3512 (0-based), Excel row 3514.
  - P/H/G/C are cell-identical in both versions. WT/PV are version-dependent. No Q exists in any dataset.
  - Demo row 1 is the half-up 3-dp rounding of this row. Cold at full precision is [1.803, 1.739, 1.53033333333333, 2.9074532360614036].
- **DERIVED-LEGACY-INJECT.** Six inject_row1 rules (Edata/Hdata/Gdata/Cdata/WT_PV_ES_P2G row 1). MAIN.m stays byte-identical and abc stays 1.
  - Parameters: ts, wtpv {v2025_full, v2026_full}, q_rule {qs, q1}. Instance-id template `derived/legacy-inject/{wtpv}-{q_rule}/{ts}`.
  - Per-set outcome counts A25/B26/A25q1/C25/C26/D25 are in the card.
  - The builder is verified (V0 = R1, 235/235 bitwise). The instances are diagnostic: A-Q and the fixed dispatch are assumptions, valid only in the heating season.
- **DC-EBM.** Two-pass EB(:,4) = (HS1(k) − HS1(1))/0.95, split 2:1 at bus 79/98, with EB(:,3) = 0. The geometry is fictitious: heat enters at N62.
  - DC-EBM-cap caps the electric input at 2.8 + 1.4 MW, with a coupling band of k_H ≤ 1.103.
  - Both are diagnostic; adoption is user question E3.
- **2019 A0′** [F case.py:104,116,227-239 vs spec L260, L328, §6.6]. The code and case.json still label it 'A0'; the registry records the alias. Deviation IDs:
  - DEV-A0P-01: well 2 at node 4 (spec/Mendeley: node 5).
  - DEV-A0P-02: C_c = 1000, assumed (not in the data; the spec is silent).
  - DEV-A0P-03: p_ref = 120 psia (the spec fixes only the reference node).
  - DEV-A0P-04: η_EB fixed at 1.0 (the spec scans {0.95, 1.0}).
  - DEV-A0P-05: extra IDs A-S1, A-EB, A-H4, A-J2 that are not in spec §6.6.
  - case.py has changed since the run (819600b3 → 69dac197; A-L1 log line only).
- **Outcome taxonomy enum** [F scan/summarize_one.py:7-26]: CRASH, TIMEOUT, NAN, MATPOWER_FAIL, SILENT_ITER_CAP, SILENT_BAD_STATE, OK_WITH_LIMIT_VIOLATIONS, OK.
  - Overlays: DEFERRED_CCHP_CASE (0 occurrences) and candidate_deferred_cchp.
  - Pooling: HEAT_LOOP_FAIL = {NAN, SILENT_ITER_CAP, SILENT_BAD_STATE}.
  - Mechanisms and data-condition tags are listed as descriptive only (critic O-07, CF-14).
- **Runners pinned.** c3a9af44 (R1) and 1b023e45 (current) are both registered; a run with any other runner hash is an error.

## 3. Schemas
- **case_card.schema.json.**
  - additionalProperties is false, so typos fail.
  - The id pattern carries the family prefix.
  - Each rule field is an enum object. The registry's enum blocks must mirror the schema enums; the validator checks this.
  - Edit actions: comment_out, replace_text, swap_from_bus, insert_after, append_assignment, inject_row1, set_value, tolerance, instrument.
  - Evidence class pattern `[X]` or `[X]+[Y]`.
- **run_record.schema.json.** All fields written by ies134/legacy.py:
  - tool, case (label LEGACY | DERIVED, case_file_sha256, case_data);
  - evidence_class;
  - legacy_files (source and scratch hashes, runner sha256, runner text changes);
  - environment (host, cpu, packages, octave_version, OCTAVE_HOME added, MATPOWER root, TMPDIR, thread variables);
  - command (argv, cwd, timeout);
  - outputs (workspace_sha256), started/finished, status (running | ok | failed | timeout), exit_code, timing;
  - key_numbers, reference_check, tmpdir_leftovers, steps (run-legacy, evaluate, report).
  An anyOf requires finished/exit_code/timing/key_numbers/steps unless status is running/failed/timeout.

  The v1 `provenance` block holds registry_case_id, env_hash {method: conda-explicit+pip-freeze (target) | runjson-env-fingerprint (derivable now)}, runner_hash, determinism_class {host, cpu, blas_threads, key}, and the four version lines:
  - config = case YAML sha;
  - timeseries_case = the 6 legacy data files, which embed both rows and network tables;
  - code_model = tool version + MAIN.m + 4 label files + runner;
  - result_env = key-numbers canonical hash + env hash + class.

  Profile 'emitted' makes provenance optional; profile 'v1' requires it. `derive-provenance` fills it from an emitted record.
- **validation_report.schema.json.**
  - T1: reference id and class, same_class, n_bitwise/n_checked, max diffs, exact fields, bitwise_warning, outcome_compare with pooled classes.
  - T2: per-row gate_id, value, threshold, kind, convention, pass, n; evaluator independence is fixed to "partial".
  - T3: screens, and limits with source {class, ref}, source_disputed, enforcement (enforce | inform | none). It reports outcome_class (enforced limits only) and outcome_class_strict (every evaluated limit, the ts_scan convention).
  - overall: ACCEPT | ACCEPT_WITH_LIMIT_FLAGS | REJECT_REGRESSION | REJECT_PHYSICS | REJECT_PLAUSIBILITY | NOT_EVALUABLE.

## 4. Threshold reconciliation (gates_v1.yaml; R1 values from evaluator tables [R])
| quantity | evaluator §8 | demo audit §8 | ts_scan | env_cli | v1 | why |
|---|---|---|---|---|---|---|
| electric nodal mismatch | 1e-6 MW | 1e-6 MW | – | – | T2 1e-6 (R1 3.5e-9) | sources agree |
| gas node balance | 1e-2 m³/h | – | >1 m³/h = bad state | – | T2 1e-2 (R1 8.2e-4) + T3 screen 1 | the two values sit in different tiers: physics acceptance vs garbage screen |
| gas pipe law | 1e-4 kPa equiv. | 1e-5 rel | – | – | both (R1 2.5e-7 kPa / 3.2e-7) | complementary normalisations |
| heat/cold continuity | 1e-2 kg/s | – | – | – | 1e-2 (R1 1.65e-3) | stopping tolerance 2.8e-3 kg/s |
| temperature law / mixing | 1e-2 K | 1e-3 °C | T in [−5,120] (screen) | – | 1e-3 K under legacy_0.278 (R1 4.6e-4); 1e-2 K under exact 1/3.6 (R1 1.41e-3) | the two sources used different conversion conventions (C-11); 1e-3 under exact fails R1 |
| load power identity | 1e-3 MW | 1e-4 MW | – | – | 1e-3 (R1 1.5e-5) | flow stopping error ≈2.3e-4 MW at 50 K [S] would fail 1e-4 elsewhere |
| heat global balance | 1e-3·load (enthalpy-exact) | – | [−0.1, max(3, 0.1·load)] incl. losses (screen) | – | T2 1e-3·load enthalpy-exact (R1 2.05e-5, 49x); legacy-HS1 gap 4.8e-4 reported as known defect DI-11 | removes the 2x margin of critic O-04 |
| heat loop law | (F12, reported) | (reported) | – | – | NEW T2-H-LOOP 1e-6 rel [S] (R1 1.45e-11) | the only ungated evaluator row |
| coupling | 1e-9 rel | – | – | – | algebraic 1e-9 rel; flow-recomputed CCHP heat/cooling 1e-3 MW (R1 1.5e-5) | the blanket rule fails R1 (1.5e-6 rel) |
| regression | – | V00 reference | bitwise same host; pooled sub-classes cross host | 1e-9 normwise + exact iterations | T1-NUM 1e-9, T1-EXACT, T1-BITWISE (warn if same class and not bitwise), T1-CLASS pooled | keeps the env_cli rule and adds class awareness |
| limits | – | ratings/gen limits as model changes | all limits incl. Table B1 → OK class empty | – | T3-L-* with source and source_disputed; disputed limits only in the strict class | C-04/C-05; E5 default informational |

T3 limits and sources:
- Enforced:
  - V 0.95-1.05 [F Edata];
  - gas 200-400 kPa [P p.5] (gauge/absolute basis unresolved, DI-21);
  - DS 63 MVA, GS1 8000 m³/h and HS1 50 MW [P p.6 / Table C1];
  - CCHP 20 MW [F config];
  - WT1+ES7 Q ±50 Mvar [P p.6, MinerU md:135];
  - EB 4.2 MW [F config].
- Informational, source_disputed:
  - Table B1 ratings [P pp.15-18];
  - CCHP Q ±50 (unsourced);
  - DS Q ±100 (placeholder).
- Not used: generator Pmax = 10 (placeholder).

## 5. Runs of the validator [R experiments/registry/]
- `all --check-paths`, local, both engines (jsonschema 4.4.0 and builtin): exit 0.
  - registry: 44 cards OK. Every local evidence path, every report path and the 11 Demo hashes on disk were checked.
  - gates: 46 OK.
  - The 9 env_cli run.json files are OK.
- `derive-provenance` (profile v1): 9/9 OK.
  - env fingerprint: efts_chain (shared drifted env: scipy 1.16.3, pandapower 3.3.3) = 8ee064f4; efts_lock_tuna and all 7 gpu-host envs = 78eb623c. The fingerprint detects C-08.
  - config line: c84c995b vs 2f8acd81. The case YAML changed between the gpu-host fresh/lock/offline runs and the later runs.
  - code_model 55946451: identical in all 9 runs.
  - key-numbers hash: aa3e7b1f on compute-host (= R1, bitwise) vs 8c001142 on gpu-host (7 runs). The result line groups runs by determinism class.
- `build-report`, 9 runs, all schema-valid:
  - efts_chain_abc1: ACCEPT.
    - T1 same class, 47/47 bitwise.
    - T2 49 gated rows, 0 failed. Tightest margin: H4c mixing (0.278 convention) 4.57e-4 vs 1e-3, 2.2x.
    - T3 outcome OK; strict OK_WITH_LIMIT_VIOLATIONS only through Table B1 (11 lines over, max loading 1.754 at E111), matching DI-24.
  - k4080_all_abc1: ACCEPT.
    - T1 cross class, 27/47 bitwise, max abs 3.6e-9; max normwise 6.1e-11 on MAX_mERROR_H.
    - Lines are not evaluated because there is no local workspace.
  - The other 7 runs: NOT_EVALUABLE (T1 pass, T2 not run).
- pytest: 25/25 locally (Python 3.9.12). On compute-host ai4r-ies (Python 3.11.17, no jsonschema): registry OK, gates OK, 19 passed and 2 skipped (jsonschema-only tests and env_cli runs absent).

## 6. Findings
- R-01 [R] The run.json format changed mid-session. k4080_fresh_tuna_abc1 (20:32+08:00) lacks environment.threads_env_octave; later runs have it. The schema keeps it optional, and determinism_class falls back to threads_env, which Octave inherited in that version.
- R-02 [R] The CLI case file changed between runs (sha c84c995b vs 2f8acd81) with no version bump. Hence the need for the config version line and a registry/VCS pin (critic CF-12).
- R-03 [R][S] Two published thresholds reject the legacy reference itself:
  - demo audit 1e-3 °C mixing under exact 1/3.6: R1 is 1.41e-3 K;
  - evaluator 1e-9 relative on flow-recomputed CCHP heat: R1 is 1.5e-6.
  In v1, the convention is declared per gate.
- R-04 [R] The T1 cross-host margin is 16x on convergence diagnostics (MAX_mERROR_H 6.1e-11) and ≥1000x on states. Open item: move MAX_mERROR_* and I_ERROR_G to a diagnostic group in ies134/keynumbers.py.
- R-05 [F] Two runners and two case-file versions are now explicit in the provenance block. The env hash is only a run.json fingerprint until run-legacy records `conda list --explicit --md5` and `pip freeze`.
- R-06 [R] jsonschema is not in the ai4r-ies env (compute-host). The builtin subset engine is tested to agree with jsonschema on all 44 cards and on 6 mutated cards.

## 7. Risks / open questions
- registry.yaml is hand-curated from the reports. Numbers are copied from the cited reports or run dirs and were not recomputed, except T3 line loading in the efts_chain report. Server-only evidence (compute-host/gpu-host paths) is not checked by `--check-paths`.
- paper_2026/fig_case and every derived probe stay diagnostic. Choosing the IES134 baseline topology (E1), the Q/dispatch rules (E2) and DC-EBM-cap (E3) are user decisions.
- T2-H-LOOP (1e-6 relative) is a new [S] threshold, and the T3 plausibility screens are [S] static choices from ts_scan; neither is source-documented.
- validation reports for runs without a local workspace evaluate T3 from key numbers only. Lines, WT1/CCHP Q and gas/cold balances are reported as not evaluated.
- The demo-audit and case-identity run dirs hold sanitized local copies. The registry cites them as local evidence, while the originals stay on compute-host.
- run.json files still lack the v1 provenance block. Adding it requires a change to ies134/legacy.py, which is outside this task's code dir. `derive-provenance` is the bridge.
- Paper target values (31 items with printed decimals) are in paper_2026/reported_5.1. Scoring them (FC-02) was not done here.


## Key findings (structured)

- **RG-01** ([F]+[R]) Registry v1 written: ai4r-ies134/cases/registry.yaml, 44 case cards. It covers every identity critic CF-11 lists: legacy/asis/abc1..4; paper_2026/{reported_5.1, fig_case (≈P2, HYBRID topology: Demo E107 N79 + Table B1 E108/E109), E2d_run}; dataset/2019-02-06T14:00 at full precision; DERIVED-LEGACY-INJECT (qs/q1, v2025/v2026, fixed dispatch); cfg2026 candidates; DC-EBM and DC-EBM-cap; 2019 A0′ with A1-A12. It also adds the probes, the micro-cases and the ts_scan outcome taxonomy enum with HEAT_LOOP_FAIL pooling. — evidence: validate_cases.py registry --check-paths: 44 cards OK under both jsonschema 4.4.0 and the builtin engine; every local evidence path, every report path and the 11 Demo sha256 checked (experiments/registry/validate_run.log) — impact: Supersedes audit/case/case_registry_draft.yaml. Every modified run is a labelled derived card with exact file:line edits.
- **RG-02** ([F]) The 2019 case-1 'A0' is registered as paper_2019/case1/A0p (alias A0′) with five deviation IDs against spec §6.6. DEV-A0P-01: well 2 at node 4 (spec/Mendeley: node 5). DEV-A0P-02: C_c = 1000, assumed. DEV-A0P-03: p_ref = 120 psia. DEV-A0P-04: η_EB fixed at 1.0. DEV-A0P-05: extra IDs A-S1, A-EB, A-H4, A-J2. — evidence: methods/vsi2019/vsi2019/case.py:104,116,227-239 vs paper2019_reproduction_spec.md L260, L327-328; case.py sha256 is now 69dac197 (819600b3 at run time) — impact: Resolves critic C-12. The code and case.json still say 'A0'; the alias is recorded in the registry.
- **RG-03** ([F]+[R]) Three schemas were written. case_card. run_record: all fields emitted by ies134/legacy.py, plus a v1 provenance block holding env hash, runner hash and four version lines (config / timeseries_case / code_model / result_env). validation_report: T1 per-class regression with pooled heat-failure classes, T2 evaluator residuals with thresholds, T3 screens and limits with source and source_disputed. — evidence: ai4r-ies134/cases/schema/*.json pass the Draft 2020-12 meta-schema check. The 9 env_cli run.json validate. derive-provenance gives 9/9 profile-v1 OK (experiments/registry/run_provenance_v1.json). 9 validation reports are schema-valid. — impact: Implements critic CF-12 (one case-card schema, VCS-pinnable versions).
- **RG-04** ([R]+[F]) Two published thresholds would reject the legacy reference itself. The demo audit's 1e-3 °C mixing gate fails R1 under exact 1/3.6 (1.41e-3 K); it holds only under the 0.278 convention (4.6e-4 K). The evaluator's blanket 1e-9 relative coupling gate fails the flow-recomputed CCHP heat (1.5e-6 relative). v1 declares the conversion convention per gate and splits coupling into algebraic and flow-derived checks. — evidence: evaluator tables/residual_summary.csv (H4 1.41e-3, H4c 4.57e-4; coupling CCHP heat 1.5e-5 MW); audit/demo/experiments/analyze_runs.py:124 uses 0.278; gates_v1.yaml reconciliation — impact: One reconciled threshold table (gates_v1.yaml, 46 gates) replaces the four inconsistent rule sets. R1-equivalent runs pass with a minimum margin of 2.2x.
- **RG-05** ([R]) The run.json format and the case file both changed mid-session without a version bump. k4080_fresh_tuna lacks environment.threads_env_octave, and the case YAML sha differs between run batches (c84c995b vs 2f8acd81). The env fingerprint separates the drifted shared compute-host env (8ee064f4) from the lock envs, which are identical on both hosts (78eb623c). The key-numbers hash groups runs by host class (compute-host aa3e7b1f = R1; gpu-host 8c001142). — evidence: experiments/registry/run_provenance_v1.json; env_cli runs/*/run.json — impact: The four version lines expose exactly the drift critic C-08/C-09 warned about. run-legacy should emit provenance natively.
- **RG-06** ([R]) T1 cross-host differences are at most 1e-12 normwise on state vectors, but 6.1e-11 on the convergence diagnostic MAX_mERROR_H. That leaves only a 16x margin under the 1e-9 rule, against ≥1000x for the states. — evidence: env_cli runs/gpu-host/k4080_all_abc1/reference_check.json rows; validation_reports/k4080_*.validation.json — impact: Recommend moving MAX_mERROR_* and I_ERROR_G to a diagnostic group in ies134/keynumbers.py, so that a new host does not fail T1 spuriously.
- **RG-07** ([R]) Validator ai4r-ies134/cases/validate_cases.py runs the jsonschema engine when it is installed and falls back to a builtin subset engine (compute-host ai4r-ies has no jsonschema). pytest: 25/25 passed locally; on compute-host 19 passed, 2 skipped (jsonschema-only tests, env_cli runs absent). The efts_chain run is ACCEPT: T1 47/47 bitwise, T2 49 gated rows with 0 failed, T3 outcome OK. The strict class is OK_WITH_LIMIT_VIOLATIONS only through Table B1 (11 lines over, E111 175%). — evidence: experiments/registry/pytest.log, validate_run.log, validation_reports/efts_chain_abc1.validation.json; compute-host:~/code/ai4r-ies134/runs/registry_check — impact: A gate exists that can run unattended on the servers. Table B1 is kept informational (source_disputed) by default, per E5.

## Risks / open questions

- registry.yaml is hand-curated from the other reports and run dirs. Its numbers are copied, not recomputed (except T3 line loading for efts_chain). Server-only evidence paths are not checked locally.
- paper_2026/fig_case and every derived card stay diagnostic. The baseline topology (E1), the Q/dispatch rules (E2) and DC-EBM-cap adoption (E3) remain user decisions.
- T2-H-LOOP (1e-6 relative) is a new [S] threshold, and the T3 plausibility screens are static [S] choices from ts_scan; neither is source-documented.
- run.json does not yet carry the v1 provenance block. Adding it needs an edit to ies134/legacy.py (outside this task's code dir); derive-provenance bridges the gap with a weaker env fingerprint. The target method is conda list --explicit --md5 plus pip freeze.
- Reports for runs without a local workspace evaluate T3 from key numbers only; lines, WT1/CCHP Q and gas/cold balances are marked not evaluated.
- The validator is about 700 lines because it carries the builtin schema engine and the report builder. This is larger than 'small', but needed because the server env lacks jsonschema.
- The paper target list (31 items with printed decimals) is recorded in paper_2026/reported_5.1, but FC-02 scoring was not done here.
- A small scratch dir was left on compute-host: ~/code/ai4r-ies134/runs/registry_check (63 files, used for the portability pytest). Delete it when no longer needed.
