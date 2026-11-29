<!-- saved by parent -->

iescore round 2b: fixes of the second review (track fix_iescore)
Date: 2026-10-26.

Code: <ROOT>/ai4r-ies134/iescore/ (package iescore 0.3.0; was 0.2.0). Not committed; the parent commits.
Reference data: <ROOT>/ai4r-ies134/cases/reference/iescore_legacy_abc1-4.json (118,877 bytes; states unchanged).
Report dir: <ROOT>/design_claude_2026-10-25/experiments/fix_iescore/
  this file (fix_iescore_r2b.report.txt); legacy_compare/rev2/, t2_sample/rev2/, year_sweep/rev2/, control_sweep_rev2/, server_tests/rev2/;
  scripts/make_reference.py and scripts/year_census.py updated. The round-2 report fix_iescore.report.txt is kept; a note at its top points
  here, and section 3 below lists its statements that this round changes.
Evidence tags: [F] file, [R] our run, [S] inference. Same-implementation caveat: agreement with the legacy Demo or the
evaluator shows that the same equations are solved, not that they are physically true.

0. 中文摘要
- 二审 9 条意见中，属本轨的 7 条（2 条中、5 条低）已全部修复；另 2 条属集成轨（根 NOTICE）和总控（杂散目录），见 F8、F9。
- 工况身份改由输入行内容决定：
  - 与原始 abc 第 k 行逐位相同才是 legacy/asis/abck；
  - 数据集注入点的身份带行内容摘要：derived/legacy-inject/<ts>/<wtpv>/<q>@<12位摘要>，缩放或编辑过的行各有自己的身份；
  - 无元数据的数组为 unregistered/IES134-arrays+<hash>；
  - JSON 导出带输入行，导入时按行重建并核验；无法核验时标 "(unverified)"。
- check_result 的停滞判定改由流量决定；凡有通流的节点出现 NaN 温度即判失败；solve_thermal 对所有求解器的"已收敛"结果做结构检查，NaN 状态不能再自证收敛。
- 门限引擎只从本仓库 cases/ 加载，加载失败会记录原因；门限文件环境变量统一为 AI4R_GATES_FILE（旧名 AI4R_GATES 仍兼容）。
- 槽位默认数与 jobrun.sh 一致（≥32 核 24、≥16 核 12）。
- dc_ebm_local 下多次热求解的阶梯记录改为全量汇总。
- 导出文件与摘要中不再含绝对路径；参考数据里去掉了主机名。
- 复跑：
  - legacy abc1–4：225 行逐行与上一轮一致；
  - T2 分层 200 时刻 × 2 档：400/400 通过，各门最差比值与上一轮完全相同；
  - 全年 5 组 × 35,040：统计量、阶梯普查（legacy 8 次 L1 7/L2 1，corrected 14 次 L1 8/L2 6）和迭代统计与上一轮完全相同；
  - 新增普查：身份格式与摘要全部正确且互不相同，全部已核验；所有已收敛状态都通过 check_result。
- 测试：
  - 本地 iescore 132 通过 / 2 跳过，根目录 518 通过 / 40 跳过；
  - 模拟删除 legacy/：73 通过 / 61 跳过 / 0 失败；
  - compute-host：iescore 134 通过 / 0 跳过，根目录 541 通过 / 12 跳过。

1. Findings of the second review and what was done
[medium] F1 Identity taken from a stored label (iescore/iescore/ies134.py)
  - The base of an IES134 case is now chosen from the CONTENT of the seven input rows (P, Q, H, G, C, WT, PV) in
    ies134._assign_base, never from _meta:
    - match_abc_row: rows equal bit for bit (canonical float64, -0.0 = 0.0) to the as-received abc row k -> base
      legacy/asis/abck, whatever the label says. A stale label is kept as input_label_stale and meta.input is set to
      abc=k.
    - Rows that match no abc row but carry the label abc=k -> base legacy/asis/abck, always rebuilt from the legacy files
      (_abc_rows(raw, k)); the case is then derived/legacy/asis/abck+<hash of the changed components>. The as_base
      shortcut is removed.
    - Dataset rows (family derived/legacy-inject, set by dataset_inputs/npz_inputs) -> base
      derived/legacy-inject/<point>/<wtpv>/<q label>@<rows_sha>.
      - rows_sha is the 12-hex sha256 of all seven rows, computed by build_case from the arrays it is given.
      - The q label is the declared rule only if Q equals P x q_ratio(rule) bit for bit, else 'q-custom'.
      - dataset_inputs no longer writes a base_identity, and build_case drops any stored base_identity.
    - Bare arrays without a family -> no base, identity unregistered/IES134-arrays+<hash of the whole case>.
  - The stored row digests are now information only (edited_input_rows).
  - JSON:
    - export-json writes meta.input_rows (242 numbers).
    - ies134.rebuild_base_fingerprint rebuilds a legacy/asis/abcK base from row K, and a dataset base from the stored
      rows, which must reproduce both the digest and the name; otherwise the fingerprint is empty, so verification
      fails.
    - A tampered content plus fingerprint pair is therefore detected for both families when the legacy files are
      present.
  - The four reproductions of the review, after the fix [R]:
    (a) abc_inputs(raw,1), row_digests deleted, H x 1.1 -> derived/legacy/asis/abc1+5747af018ee5 (changes heat.phi)
    (b) abc3 rows under _meta {'input': 'abc=1'} -> legacy/asis/abc3 (input abc=3, input_label_stale 'abc=1'); the same
        rows with H + 0.01 -> derived/legacy/asis/abc1+<hash>
    (c) dataset_inputs(P, ...) and dataset_inputs(P x 1.1, ...) at '2019-03-29 00:15', v2025 ->
        derived/legacy-inject/2019-03-29T00:15/v2025/qs@b04ee0831de8 vs ...@29a0b1d00d05;
        scale factors 1.0/1.05/1.1/1.2 -> 4 distinct identities
    (d) bare arrays equal to abc row 2 -> legacy/asis/abc2 (content); other bare arrays ->
        unregistered/IES134-arrays+<hash>, and different arrays give different hashes
  - Tests: test_iescore_identity.py adds
    - test_identity_comes_from_the_row_content_not_from_the_label (a, b, d);
    - test_scaled_dataset_points_get_distinct_identities (c, q-custom);
    - test_dataset_case_json_round_trip_is_verified_from_its_rows (content + fingerprint tampering; edited stored rows);
    - test_unverifiable_base_is_marked;
    - test_exports_hold_no_absolute_paths.
    Older tests are updated to the new dataset identity format.
  - Year census [R gpu-host]: every one of 5 x 35,040 identities has the form
    derived/legacy-inject/<ts>/v20xx/qs@<12 hex> (CFG topology: plus +<12 hex>, changes electric.branch). All are
    distinct within a configuration, and all are verified.
  - Cost: build_case about 1.0 ms instead of 0.6 ms (base rebuild and row match) [R local]; negligible next to about
    34 ms per solve.
  - The identity format changed, so the version is now 0.3.0. No code outside iescore parses these strings
    [F grep: scan/rqa_final_eval.py writes its own label].
[medium] F2 check_result accepted an all-NaN state (iescore/iescore/thermal.py)
  - Stagnancy is now a property of the flows. thermal.flow_stagnant(net, m, node_active, pipe_active, tol_flow=0) marks
    an active non-slack node whose active pipes all carry m = 0 (through_flow gives the per-node sum of |m|).
  - check_result now checks:
    - continuity at EVERY active non-slack node;
    - the law on every active pipe;
    - both temperature equations at every node with through-flow and at the slack. A NaN or infinite residual counts
      as infinite.
    - state_problems must be empty: finite m on active pipes and finite p at active nodes, no undefined Ts/Tr at a node
      with through-flow, finite slack_exact and slack_nodal, and the reported stagnant mask consistent with the flows.
    - Pruned nodes have NaN Ts AND Tr.
  - assemble_result's default stagnant mask is flow_stagnant (argument stagnant_tol), never isnan.
  - solve_thermal applies _reject_nonconforming to every solver's result and to every ladder attempt. A result that
    claims convergence but has a structural problem becomes converged=False, with flags['nonconforming_state'], a
    message, and the last ladder attempt set to converged False. A diverging M3 that returns NaN therefore cannot
    certify itself, and solve_system reports converged=False.
  - Reproduction [R]: ring network, flows halved, Ts = Tr = NaN -> ok False; continuity, supply and return inf;
    problems: Ts undefined at 6 nodes, Tr undefined at 6 nodes, non-finite slack power.
  - Tests in test_iescore_m3_interface.py:
    - test_all_nan_state_fails_the_conformance_check (full and halved flows; one NaN Tr);
    - test_exactly_stagnant_node_is_allowed_undefined_temperatures (symmetric network, exact zero flow at the junction,
      NaN temperatures there: ok; the same node flagged stagnant with flow: fails);
    - test_solve_thermal_rejects_a_converged_claim_with_nan_state (registered NaN solver: solve_thermal and solve_system
      not converged).
  - Year census [R gpu-host]: new sweep columns h_conform / c_conform (check_result at default tolerances). 0
    non-conforming converged states in all 5 configurations.
  - A near-stagnant path (1.2e-15 kg/s on the symmetric test network) gives T -> Ta, the continuous limit of exp(-c/|m|).
    It counts as through-flow, consistently with the decoupled solver [R].
  - The HeatFlowSolver docstring and the README table ("Stagnancy", "Acceptance" rows) give the precise contract for
    M3.
[low] F3 Unverifiable base looked verified (iescore/iescore/identity.py)
  - case_identity returns 'label' = identity plus " (unverified)" whenever a stored base could not be verified
    (base_verified None).
  - It is shown in:
    - summary.json result_label ("legacy/asis/abc1 (unverified) | model profile=...");
    - summary case.identity_verified;
    - the sweep column identity_verified and the summary counter n_identity_unverified;
    - the CLI identity line.
  - Dataset bases are now verifiable too (F1).
  - Choice: the marker, not a forced 'derived'. The identity string itself is unchanged, so an exact-match check on the
    string alone does not see the marker. If the project prefers the strict policy (unverifiable = derived unless
    trusted), that needs a decision.
  - Test: test_unverifiable_base_is_marked (legacy loader patched to "removed").
[low] F4 Shared gate engine executed from the gates file's directory (iescore/iescore/evaladapter.py)
  - _shared_engine loads cases/validate_cases.py only from the repository's own cases/ directory (next to this iescore
    package). The directory of a --gates / environment gates file is never used. Another engine file needs the
    explicit API argument apply_t2(..., shared_engine_path=...).
  - Load failures are recorded:
    - gate_engine_note: not found / failed to import: <type: message> / no apply_t2_gates / forced;
    - gate_engine: the public path or "iescore built-in".
  - IESCORE_GATE_ENGINE=builtin|shared forces one engine.
  - Gates path variable: $AI4R_GATES_FILE, the name scan/ref_classify.py already uses. $AI4R_GATES stays as a
    deprecated alias. Precedence: explicit path > AI4R_GATES_FILE > AI4R_GATES > <repo>/cases/gates_v1.yaml.
  - Tests:
    - test_shared_engine_is_never_loaded_from_the_gates_directory: a planted validate_cases.py next to a gates copy
      writes a marker on import, and the marker is not created;
    - test_shared_engine_failure_is_recorded_and_opt_in_is_explicit;
    - test_gates_path_environment_variable.
  - T2 re-run: gate engine = cases/validate_cases.py on 400/400 runs, and the built-in engine agrees on 400/400 [R].
[low] F5 Slot default not capped (iescore/iescore/slots.py)
  - max_jobs() uses exactly the jobrun.sh rule: AI4R_MAX_JOBS if numeric, 12 if non-numeric; else host_slots(online
    CPUs) = 24 for >= 32, 12 for >= 16, else 3/4 (at least 1).
  - online_cpus() reads sysconf(SC_NPROCESSORS_ONLN), like `getconf _NPROCESSORS_ONLN`, else os.cpu_count().
  - Test: 64 -> 24, 128 -> 24, 32 -> 24, 31 -> 12, 16 -> 12, 15 -> 11, 8 -> 6, 1 -> 1; non-numeric -> 12.
  - Remaining difference: AI4R_MAX_JOBS=0 gives 1 slot here, and in jobrun.sh no slot at all, so it waits forever.
    Irrelevant in practice.
[low] F6 Sweep fallback columns from the last heat solve only (iescore/iescore/system.py, sweep.py)
  - system._fallback_record aggregates over ALL heat/cold solves of a carrier:
    - used = any solve; level = highest level (None if some solve failed at every level), with the strategy of that
      solve;
    - first_attempt_converged = the requested strategy converged in every solve;
    - n_first_attempt_failed; first_attempt_outer_iterations summed; the first failing first-attempt message;
    - n_solves, n_solves_with_ladder, n_attempts, outer_iterations_total, last_solve_level.
  - New sweep columns: h_/c_n_solves, h_/c_n_solves_with_ladder, h_/c_n_first_failed. Census totals: n_solves_total,
    n_solves_with_ladder_total, n_first_failed_solves_total.
  - Test: test_several_heat_solves_aggregate_first_attempt_failures (synthetic three-solve record, columns and census).
  - Real control sweep [R gpu-host, control_sweep_rev2/]: dc_ebm_local, hs1_base 19.507 MW, the day 2019-03-14 (rows
    6912-7007), both profiles, ladder on/off.
    - 96 rows, 234 heat solves.
    - Ladder on: 96/96 converged; the ladder was used on 1 row (08:45; legacy level 1, corrected level 2; first
      attempt failed).
    - Ladder off: 95/96 (08:45 stalls).
    - At 08:45 the control loop needed only one heat solve, so a solve with the ladder followed by further solves is
      exercised by the unit test only [S].
[low] F7 Absolute paths and host aliases in exported data (iescore/iescore/jsoncase.py, results.py, ...)
  - New iescore/iescore/pathutil.py: public_path() returns a path relative to the repository root, else
    '<external>/<file name>'.
  - What is written:
    - case.meta.legacy_dir = 'legacy/demo_mef'. The absolute directory lives only in meta['_legacy_dir'], and '_' keys
      are never exported.
    - load_json: source_json is public.
    - case_to_dict drops '_' keys and base_fingerprint_origin.
    - summary.json drops input_rows and '_' keys.
    - Sweep summary: npz is public ('<external>/inputs_year.npz').
    - t2_gates.json: gates_source, gate_engine, evaluator_module and workspace are public.
    - CLI summary workspace and the compare report's ws are public.
  - Reference JSON:
    - provenance.host is now "Linux x86_64 compute server of the project (host name not recorded in shipped data)";
    - a note says the source paths are relative to the private research archive and the sha256 identifies each file;
    - the terms now say that the values are not covered by Apache-2.0.
    - Regenerated by scripts/make_reference.py; the states and tolerances are identical to the previous file (JSON
      comparison) [R]. No 'compute-host' / 'gpu-host' string remains.
  - Checks: test_exports_hold_no_absolute_paths; the year, control and T2 outputs contain no '/home/' [R grep]; a CLI smoke
    run (run, export-json, run from JSON) wrote no '/Users/' path [R].
[low] F8 Root NOTICE (integration track)
  - Not my file.
  - Added iescore/NOTICE (package level; setuptools ships NOTICE* in the dist-info). It lists case9_electric.json as an
    exception (MATPOWER case data, not BSD; NOTICE-case9.txt), and says that the IES-134 data and
    cases/reference/iescore_legacy_abc1-4.json are not part of the package and keep their own terms.
  - The README licence section says the same.
  - REQUEST to the integration track: list both iescore/iescore/examples/case9_electric.json (with NOTICE-case9.txt) and
    cases/reference/iescore_legacy_abc1-4.json as exceptions to Apache-2.0 in the root NOTICE.
[low] F9 Stray compute-hostode/ gpu-host-tsode/ (parent)
  - Absent when this step started.
  - They appeared again at 23:07 EDT as ai4r-ies134/{ef,gpu-host}-tsode/ai4r-ies134/work/fix_octave_ref/repo, the same zsh
    ':c' mistake made by the fix_octave_ref track. They were gone again at the end of this step; someone else removed
    them.
  - My syncs (23:08 onwards) used "${h}:code/..." and wrote only into work/fix_iescore. A dry run after each sync showed
    0 differing entries.
  - I did not touch these directories (outside my track). Parent: check before committing, and tell fix_octave_ref to
    brace host variables.

2. Re-runs with iescore 0.3.0
2.1 Legacy abc1-4, profile legacy, DEMO, Demo control, against the Octave workspaces [R local; legacy_compare/rev2/]
  - 225 comparison rows, 0 differences from round 2 (max_by_class identical).
  - Identity legacy/asis/abcK, ladder level 0 (heat and cold) on all 9 runs.
  - The in-repo reference matches its source .mat files bitwise (8/8).
  - Headline numbers as before:
    - tight: V 1.2e-14 p.u., heat m 4.8e-10 t/h, Ts 1.2e-11 K, gas P 5.1e-11 kPa, HS1 3.3e-12 MW, gen Pg 6.3e-12 MW;
    - default: the legacy stopping error.
2.2 Evaluator T2, stratified 200-timestamp sample, both profiles [R gpu-host, 20 slots; t2_sample/rev2/]
  - The same sample (seed 20261025; sample.json identical): 106 MH1, 75 heating, 19 surplus states. It holds all 16
    ladder timestamps and all 18 with heat load < 0.44 MW.
  - Legacy 200/200 pass, corrected 200/200 pass, no failures. Built-in engine agrees 400/400. Gate engine: the
    repository's cases/validate_cases.py.
  - Worst ratio per gate identical to round 2 in both profiles: T2-E-GLOBAL 0.0518, T2-E-NODAL 0.0099, all thermal gates
    <= 1.3e-6.
  - All 400 identities carry the row digest. Mean 0.39 s per evaluation.
2.3 Full year, 5 configurations x 35,040 timestamps [R gpu-host, iescore sweep --use-slots, 24 processes, about 56 s
    each; year_sweep/rev2/{*/summary.json, analysis.json}]
  | configuration                  | converged | heat ladder (L1/L2) | first attempt failed | non-conforming |
  | legacy DEMO v2025              | 35,040    | 8 (7/1)             | 8                    | 0 |
  | corrected DEMO v2025           | 35,040    | 14 (8/6)            | 14                   | 0 |
  | legacy DEMO v2025, no ladder   | 35,032    | -                   | 8                    | 0 |
  | corrected DEMO v2025, no ladder| 35,026    | -                   | 14                   | 0 |
  | corrected CFG v2026            | 35,040    | 14 (8/6)            | 14                   | 0 |
  - The cold network never needed the ladder. The plain-M2 failure sets equal the first-attempt failure sets of the
    ladder runs (checked; the same 8 / 14 timestamps as in round 2).
  - Comparison with the round-2 summaries (year_census.py, comparison_with_previous_run): in every configuration no
    summary statistic differs (n, converged, MH1 20,640, dispatch-invalid 20,557, heating season 14,381, sink slack,
    source inflow 0, HS1/V_min/P_gas_min/heat_Ts_min statistics, self-residual maxima). The ladder census is identical
    by level and per timestamp, and the iteration statistics are identical. The second-review changes did not touch
    the numerics.
  - New census: identities in the expected format 35,040/35,040 per configuration (CFG: all derived of the dataset
    base); all distinct; 0 unverified; heat solves 35,040 per configuration (Demo control), with the ladder 8 / 14.
  - Self-residuals (max over the year): electric 1.0e-10 p.u., gas balance 8.5e-13 m3/h, heat continuity 3.4e-10 kg/s,
    mixing 1.3e-12 K.
  - Solve time 34 ms mean, 54 ms p99, 0.55 s max.
2.4 Control sweep: section 1, F6.
2.5 Tests
  - Local (macOS, Python 3.9.12, from <ROOT>/ai4r-ies134):
    - iescore/tests: 132 passed, 2 skipped (pandapower broken in the local conda; year data not set);
    - python3 -m pytest -q from the repository root: 518 passed, 40 skipped;
    - with IES134_DEMO_DIR set to an empty directory (simulated public release without legacy/), iescore/tests:
      73 passed, 61 skipped, 0 failed.
  - compute-host (ai4r-ies-core, Python 3.11.17, snapshot verified by an rsync --checksum dry run with 0 differences,
    IESCORE_NPZ set; server_tests/rev2/):
    - iescore/tests: 134 passed, 0 skipped;
    - repository root: 541 passed, 12 skipped.

3. Corrections to statements of the round-2 report (fix_iescore.report.txt)
  a. F3 "Dataset base: derived/legacy-inject/<timestamp>/<wtpv>/<q_rule>" and "Input rows edited after
     abc_inputs()/dataset_inputs() are detected by per-row digests" no longer hold.
     - The base now carries @<row digest> and is computed from the row content. The digests are information only.
     - The round-2 claim that identity is "never taken from a stored label" was not true: the abc base and the dataset
       name came from _meta. It is true now (section 1, F1).
  b. Section 4 "check_result is the conformance check" was weaker than stated: it accepted NaN states (F2). It is now
     strict, and solve_thermal enforces state_problems.
  c. Section 5 "Gate engine: cases/validate_cases.py ... when importable next to the gates file" is replaced by "only
     from the repository's own cases/" (F4). The gates variable is AI4R_GATES_FILE (AI4R_GATES deprecated).
  d. "iescore.slots.SlotPool ... N = $AI4R_MAX_JOBS or 3/4 of the CPUs" is replaced by the jobrun.sh rule (F5).
  e. "Under dc_ebm_local it also counts over all heat solves" was true for used/level only; the first-attempt fields came
     from the last solve (F6). They are now aggregated.
  f. Reference provenance "compute-host" and the absolute legacy_dir in exports are removed (F7).

4. Server activity and clean-up
  - Snapshots of the repository and of scripts/ went to ~/code/ai4r-ies134/work/fix_iescore/{repo,scripts} on compute-host and
    gpu-host. Each was synced with rsync -a --checksum to "${h}:code/..." and verified by a dry run (0 entries).
  - Hygiene:
    - absolute paths;
    - own TMPDIR per job;
    - OPENBLAS/OMP/MKL_NUM_THREADS=1;
    - external timeout;
    - host-wide slots /tmp/ai4r_slots_$USER (sweeps: iescore --use-slots, 24 on gpu-host; T2: scripts/slotrun.py with 20
      slots; tests on compute-host: 1 slot).
  - Year data: the existing gpu-host copy work/build_python_engine/inputs_year.npz, sha256 6854e89c...47d1, which equals the
    compute-host copies; nothing was copied.
  - Clean-up: ~/code/ai4r-ies134/work/fix_iescore was deleted on both servers after the last job (compute-host 54 MB, gpu-host
    150 MB, including the year records.csv files). Summaries, analyses, the T2 sample and the control sweep are kept in
    this report directory. The shared slot files were left. My local scratch files were deleted.

5. Open / for other tracks
  - Integration:
    - root NOTICE exceptions (F8);
    - registry/README texts: iescore 0.3.0, identity format derived/legacy-inject/<ts>/<wtpv>/<q>@<digest>[+<hash>],
      gates variable AI4R_GATES_FILE.
  - Octave track: scan/ref_gate.py has only --gates. Reading $AI4R_GATES_FILE too would give all three adapters one
    variable.
  - The <ts>/<wtpv>/<q> parts of a dataset identity are descriptive: the digest identifies the content, and the q label
    is checked. Rows from npz_inputs are the npz rows by construction, but a timestamp given to dataset_inputs with
    arbitrary arrays is not checked against an npz at identity time.
  - Unverifiable bases are marked, not forced to derived (F3; policy decision open).
  - Windows is still untested; the code is pure Python, and slots.py has an msvcrt branch.
  - The ladder and the stall detector remain heuristics. M3 should beat plain M2 on the 8 / 14 timestamps listed in the
    round-2 report section 2b, and is to be implemented against the HeatFlowSolver contract and check_result above.

## Tests

Local (macOS, Python 3.9.12): iescore/tests 132 passed, 2 skipped (pandapower is broken in the local conda; no year data). Repository root (python3 -m pytest -q): 518 passed, 40 skipped. Simulated public release without legacy/ (IES134_DEMO_DIR set to an empty dir): iescore/tests 73 passed, 61 skipped, 0 failed. compute-host (ai4r-ies-core, Python 3.11.17, IESCORE_NPZ set, snapshot verified by checksum): iescore/tests 134 passed, 0 skipped; repository root 541 passed, 12 skipped. Re-runs with 0.3.0: legacy abc1-4 vs Octave matches round 2 on all 225 rows. T2 on the stratified 200-timestamp sample, both profiles: 400/400 pass, built-in engine agrees 400/400, worst ratios identical. Full year on gpu-host, 5 configs x 35,040, 24 slots: summary statistics, ladder census (legacy 8: L1 7 / L2 1; corrected 14: L1 8 / L2 6; cold 0) and iteration statistics identical to round 2. Identities: 100% in the new format, distinct and verified. 0 non-conforming thermal states. dc_ebm_local one-day control sweep: 96/96 with the ladder, 95/96 without.

## Not fixed

- F8 root NOTICE belongs to the integration track. Request: list iescore/iescore/examples/case9_electric.json (with NOTICE-case9.txt) and cases/reference/iescore_legacy_abc1-4.json as Apache-2.0 exceptions.
- F9 stray dirs belong to the parent. They reappeared at 23:07 EDT, created by the fix_octave_ref track (ai4r-ies134/{ef,gpu-host}-tsode/ai4r-ies134/work/fix_octave_ref/repo), and were already removed by someone else at the end of this step. I did not touch them. The parent should check before committing and tell fix_octave_ref to write "${h}:".
- Policy choice: unverifiable bases get a marker rather than being forced to derived. The identity string itself is unchanged, so an exact string match alone does not see the marker. The strict policy needs a project decision.
- The timestamp/wtpv part of a dataset identity is descriptive (the digest identifies the content). Arbitrary arrays given to dataset_inputs with a timestamp are not checked against an npz at identity time.
- Integration and octave tracks still need to update the registry/README texts (iescore 0.3.0, new identity format) and to adopt AI4R_GATES_FILE in scan/ref_gate.py.
- Windows still untested; the relaxation ladder and stall detector remain heuristics (M3 target).