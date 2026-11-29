# Legacy IES134 Demo — independent static and quantitative audit

Date 2026-10-25. Scope: the 11 files of `Demo/多能流计算/`, both configuration workbooks, the round-2 audit files, and the issue claims in `ChatGPT_Pro_第二轮方案_可读版.md` §A/§B. Output directory: `design_claude_2026-10-25/audit/demo/`. Machine-readable register: `demo_issues.json`.

Evidence classes: **[F]** file evidence (path:line, workbook sheet!row, PDF page); **[U]** user statement; **[P]** paper claim; **[S]** static inference; **[R]** result of our own run (run directory given); **[W]** web source.
Paths are relative to `<ROOT>/`. `MAIN` means `Demo/多能流计算/MAIN.m`. Run directories are under `design_claude_2026-10-25/audit/demo/experiments/runs/` locally and are mirrored on compute-host under `~/code/ai4r-ies134/runs/demo_audit/`.

**Status statement.** Except for V00 and A02–A04, every run here used a **modified scratch copy** and is not the legacy case. V00, which is byte-identical to the earlier R1 run, is the legacy Demo under Octave 10.3 + MATPOWER 8.1. It is not a MATLAB acceptance run and not an independent truth. The residual checks in §4 use code written independently of `MAIN.m`, but they read the same inputs. They show whether the legacy numbers satisfy the stated equations. They do not show that the model is physically correct. No original file was modified.

---

## 中文摘要（供上层汇总）

1. **原 Demo 在 abc=1 下数值上自洽**。电网用独立 Ybus 回代，失配为 3.5e-9 MW。气网压降律相对残差 5e-7。热网混温残差 4.6e-4 ℃，冷网残差 1e-5 MW。容差收紧到 1e-9（N01）后，所有打印量的变化都小于 3e-5 MW 或 0.006 m³/h。原停止容差在打印精度下够用 [R V00/N01]。
2. **abc=1 的输入确实是数据集 2019-02-06 14:00**：电有功、气、热、冷四类负荷与 2025、2026 两版年度表第 3514 行一致，冷负荷差异在 5e-4 以内，属于舍入 [R feb06_lookup.json]。但论文 §5.1 打印的结果不是用这组输入算出来的。CCHP 供冷 7.934、冷网最低供水温度 6.89 ℃、CCHP 电 14.178、CCHP 气 3555.2 都只能用 `Cdata.m` 初始冷负荷分布 0.23/1.99/2.78/2.98 复现，见 V02。无功总量 18.271 来自 `Edata.m` 初始 Q 表，见 V01。即使两项都改回初始表（V03），仍有 DS_P（差 0.393 MW）、WT1/CCHP 无功分配（约 0.02 Mvar）、lossQ 末位不符。论文自身有功平衡也不闭合，差 0.393 MW。因此“论文目标”在已提供材料内只能部分复现。
3. **E107**：Demo 写成 55→107（N79→N131），配置、论文表 B1（第 18 页）、图 B1（第 15 页）、冷网 C6 都是 N22→N131。这是 Demo 侧的拓扑录入错误，很可能把 22 写成了 55。它已经嵌入论文结果，但对论文打印的范围值没有影响。
   **E108/E109**：Demo、图 B1 的连线、冷网走廊长度一致，表 B1 和 Excel 与它们相反。这是资料间冲突，不能直接判定 Demo 错误。两者对数值的影响：E107 使 DS_Q 改变 0.28 Mvar、N131 电压改变 0.0045 p.u.；E108/E109 的影响小于 0.004 p.u.
4. **后处理错误已进入论文**：热损公式 L624 把供水温差重复计入、漏掉回水，并用混合后节点温度代替管端温度。Σ=1.242 MW 就是论文打印的“热损 1.242 MW / 3.144%”。按管段物理计算，热损为 0.945 MW（2.39%），论文高估 31%。HS1 公式漏掉 H104 供水段热损，少算 0.018 MW。
5. **WT1/CCHP 汇总变量互换（L565–568）**：WT1_P_E 实为 CCHP 的 14.177，CCHP_P_E 实为 WT1+ES7 的 23.196。这两个变量没有被图表或论文使用，但任何封装器都不得读取它们。
6. **非零设备路径有两个确定的装配错误**（D01 实测）。GB 行序与注入节点错位：GB1 的 0.1 MW 落到 N108，N108 供水温度降到 115.12 ℃。GB 耗气只计入了报表，没有进入气网求解向量，差 11.145 m³/h。EB、TS、EC 路径正确。
7. **热网反向流处理有缺陷，abc=1 已触发**。管 H9（N37→N18）重定向后，流量没有随之换号，导致迭代第 3–12 步出现负导纳（min G 约 −1.5e4）。最终仍收敛到正确不动点：做正确换号修正的 N04 与原结果相差 2e-11 ℃。50% 平均是必要的，去掉后（N03）热网进入三周期振荡，跑满 100 次后静默退出；气网在零负荷支路上出现 NaN，因 `NaN>=tol` 为假而被当作收敛退出。
8. **其他**：气网 Re 多乘了密度，压力范围偏移 0.78 kPa。压降公式要求绝对压力，而论文第 5 页写的是中压 A 级，300 kPa 若为表压，压力范围变为 282.1–315.0 kPa；流量不受影响。Demo 没有线路容量数据，abc=1 下按表 B1 有 11 条线路越限，E111 达 175%。所有机组 Pmax=10 MW 与出力和容量矛盾。冷、热、气的拓扑硬编码，迁移时必须泛化。
9. 能源间按冷→热→CCHP→电→P2G→气一次通过，没有外循环。在当前控制方式下，这是精确的，不是近似：CCHP 以热定电，P2G、EB、GB、EC 都是给定量，各网有各自的平衡节点。

---

## 1. What was run

| Run | Change vs legacy | Purpose | Result dir |
|---|---|---|---|
| V00_legacy_abc1 | none | reproducibility; bitwise identical to R1 (`experiments/R1_abc1_octave/legacy_ws.mat`) except wall-time variables [R] | `runs/V00_legacy_abc1` |
| A02/A03/A04 | none, abc=2/3/4 | other built-in operating points | `runs/A0x_legacy_abcx` |
| V01_Qinit | MAIN L438 disabled → Edata initial Q (18.271) | paper input-identity test | `runs/V01_Qinit` |
| V02_Cinit | MAIN L18 disabled → `nodeC` initial cold allocation | paper input-identity test | `runs/V02_Cinit` |
| V03_QCinit | V01+V02 | paper input-identity test | `runs/V03_QCinit` |
| V04_QCWTinit | V03 + MAIN L435 disabled (WT 2-dp table) | paper input-identity test | `runs/V04_QCWTinit` |
| V05_E107_N22 | Edata L266 `55`→`22` | E107 topology effect | `runs/V05_E107_N22` |
| V06_E108E109_cfg | Edata L267/268 from-bus swap (config endpoints) | E108/E109 effect | `runs/V06_E108E109_cfg` |
| V07_cfg_topology | V05+V06 | config topology | `runs/V07_cfg_topology` |
| V08_cfgtopo_QCinit | V05+V03 | combined | `runs/V08_cfgtopo_QCinit` |
| N01_tight_tol | tol C/H 1e-9 (5000 it), G 1e-8 | stopping-rule adequacy | `runs/N01_tight_tol` |
| N02_Re_no_rho | MAIN L527 without `rouG` | gas Re formula effect | `runs/N02_Re_no_rho` |
| N03_no_damping_instr | remove 50 % averaging (L101, L383, L539), cap gas at 500 it | role of averaging | `runs/N03_no_damping_instr` |
| N04_reversal_fix_instr | flip `m_pipeH(i)`, `m0_H(i)` when a pipe is re-oriented (after L163) | consistent reversal update | `runs/N04_reversal_fix_instr` |
| N05_reversal_fix_HS2zero_instr | N04 + HS2=0 | reversal fix on a latent path | `runs/N05_...` |
| D01_devices_small | EB1 0.1/0.1, GB1 0.1 MW/11.145 m³/h, EC1 0.2/0.05, TS1 0.05 | non-zero device assembly | `runs/D01_devices_small` |
| D02_HS2_zero | Hdata L55 HS2 10.001→0 | HS2 0.114 special case | `runs/D02_HS2_zero` |
| I00/I01/I02 | instrumentation only (rcond, per-iteration history) on V00/D01/D02 | convergence path | `runs/I0x_*` |

The exact diffs are in each run's `MOD_NOTE.txt`, generated by `experiments/make_variants.py`. Analysis scripts: `experiments/analyze_runs.py` (independent residuals) → `experiments/runs_summary.json` and `runs_summary_table.txt`; `experiments/check_mapping_params.py` → `experiments/mapping_params_check.json`; branch loadings → `experiments/branch_loading_check.json`; dataset lookup → `experiments/feb06_lookup.py` / `feb06_lookup.json`.
Environment: compute-host, conda env `ai4r-ies` (Octave 10.3.0, MATPOWER 8.1 pip wheel); runner `~/code/ai4r-ies134/legacy/run_legacy_demo.m` (unchanged). All 22 runs exited 0.
Tooling defect found while running: `run_legacy_demo.m` passes its context through the fixed file `tempdir/ai4r_ctx.mat` (runner L10, L23). Parallel jobs therefore overwrite one another unless each sets its own `TMPDIR`. Our jobs set it per run [F `experiments/R1_abc1_octave/run_legacy_demo.m:10,23`; S]. Any 240-min orchestration that runs several jobs in parallel must keep this per-run `TMPDIR`.

---

## 2. Code map and input-override order

### 2.1 MAIN.m sections

| Lines | Content |
|---|---|
| L5 | `abc=1` hard-coded selector |
| L7 | device tables `EB_GB_TS_EC` |
| L11–109 | cold network: data, L18 overwrite, hydraulics + temperatures loop (L56–107), CCHP_C (L109) |
| L113–412 | heat network: L119–121 HS2 special case, L123 overwrite, L137–139 device injections, loop L153–389, HS1 L391, post-processing L392–412 |
| L416–430 | CCHP conversion chain |
| L433–460 | electric: loadcase, L435–438 overwrites, L441–447 gen set points, L451–453 EB/EC/P2G loads, L458 unused options, L460 `runpf` |
| L463–466 | P2G conversion |
| L477–551 | gas: L485 overwrite, L487–490 coupling injections, L492 solve vector, loop L522–545, pressures L547–551 |
| L553–646 | result collation (labels L565–568; loss formulas L624, L644) |
| L648–965 | plots (cut by the runner; Octave has no `yyaxis`) |

### 2.2 Input sources and overrides at abc=1

| Array | Initial table | Overwritten at | abc=1 row equals initial table? | abc=1 row equals dataset 2019-02-06 14:00 (both versions, sheet row 3514)? |
|---|---|---|---|---|
| Electric P (58 load buses) | `Edata.m:64–121` col 3 | MAIN L437 | yes [R] | yes, max diff 0 [R feb06_lookup.json] |
| Electric Q | `Edata.m:64–121` col 4 (Σ 18.271) | MAIN L438 (`timeloadQ`, Σ 18.140) | no: 57/58 buses differ, max |ΔQ| 0.295 Mvar [R] | dataset has no Q (electric sheet has 58 P columns only) [R] |
| Gas loads | `Gdata.m:52–101` col 2 | MAIN L485 | yes [R] | yes, max diff 0 [R] |
| Heat loads | `Hdata.m:56–107` col 3 | MAIN L123 | yes [R] | yes, max diff 0 [R] |
| Cold loads | `Cdata.m:10–13` = 0.230/1.990/2.780/2.980 (Σ 7.98) | MAIN L18 (`time_cload` row 1 = 1.803/1.739/1.530/2.907, Σ 7.979) | **no**, all 4 differ [F `Cdata.m:10–13,27`] | **yes** (dataset 1.803/1.739/1.5303/2.9075, Σ 7.9798; diff ≤ 5e-4 = rounding) [R] |
| WT | `WT_PV_ES_P2G.m:5–9` (2 dp: 26.20, 0.44 …) | MAIN L435 (`Time_WT` row 1: 26.196 …) | rounded vs 3 dp | n/a (dataset is wind speed) |
| PV | `WT_PV_ES_P2G.m:18–32` | MAIN L436 | yes [R] | n/a (dataset is irradiance) |
| ES, P2G, EB, GB, TS, EC, HS2, CCHP_H | `WT_PV_ES_P2G.m:42–53`, `EB_GB_TS_EC.m`, `Hdata.m:55,108` | no time series | — | — |

Rows 2–4 of `time_cload` keep N84=0.230 and N131=1.990, the same as the initial table. Only row 1 differs [F `Cdata.m:27–30`]. `Cdata.m` also has the latest mtime of the 11 files: 2025-04-18, against 2025-04-13…15 for the others. File mtimes are weak evidence [F, ls].

---

## 3. Issue register (task a)

The flags `(i)`, `(ii)` and `(iii)` mean, in turn: (i) changes the abc=1 numerical solution; (ii) affects only reported or plotted values; (iii) affects only 2026-config migration or other operating points.

| ID | Issue | Class | (i) | (ii) | (iii) | Severity |
|---|---|---|---|---|---|---|
| DI-01 | E107 endpoint N79 (local 55) instead of N22 | INPUT | yes, electric only | — | yes | medium |
| DI-02 | E108/E109 upstream N20/N21 conflict | INPUT (source conflict) | yes, negligible | — | decision needed | low |
| DI-03 | E112 omitted (normally open) | INPUT (representation) | no | — | representation | info |
| DI-04 | Q overwrite 18.271 → 18.140 | INPUT (case identity) | yes, electric Q | — | — | medium |
| DI-05 | Cold spatial allocation: initial ≠ abc=1 row; paper used initial | INPUT (case identity) | yes, cold, CCHP, gas | — | — | medium |
| DI-06 | Paper DS_P and Q split not reproducible; paper P balance off by 0.393 MW | INPUT/reference | n/a | paper | — | medium |
| DI-07 | WT1/CCHP summary-variable swap (L565–568) | LABEL | no | yes | wrapper risk | low (legacy) / high (wrapper) |
| DI-08 | Same-bus aggregation WT1+ES7, WT2+ES1, WT5+ES2 | LABEL/POSTPROCESSING | no | attribution | — | low |
| DI-09 | Heat-loss formula L624 duplicates supply ΔT and uses node temperatures | POSTPROCESSING | no | yes (paper 1.242 MW) | — | medium-high |
| DI-10 | Cold "loss" L644 is a cold gain with the sign lost | POSTPROCESSING/LABEL | no | semantics | sign-dependent | low |
| DI-11 | HS1 formula L391 ignores the supply loss on H104 | POSTPROCESSING | no | −0.0177 MW | — | low |
| DI-12 | GB row-order permutation (L138, L490, plots L806, L865) | INPUT (assembly) | no (GB=0) | — | yes | high |
| DI-13 | GB gas excluded from the gas solve vector (L490 vs L492) | INPUT (assembly) | no (GB=0) | report inconsistent | yes | high |
| DI-14 | EB/TS/EC paths correct, but injection only reduces net load at a load node | MODEL (latent) | no | — | yes | low-medium |
| DI-15 | HS2==0 → 0.114 MW substitution and relabelling | NUMERICAL-ALGORITHM + POSTPROCESSING | no | — | yes | medium |
| DI-16 | CCHP_H==0 post-hoc zeroing | NUMERICAL-ALGORITHM + POSTPROCESSING | no | — | deferred | deferred |
| DI-17 | Heat flow-reversal update inconsistent (negative G) | NUMERICAL-ALGORITHM | path only | — | robustness | high |
| DI-18 | No convergence/success checks; NaN exits gas loop; `shut` unused; no Q limits | NUMERICAL-ALGORITHM (execution) | no | — | yes | high (wrapper) |
| DI-19 | Stopping on flow increments under 50 % averaging | NUMERICAL-ALGORITHM | ≤ tol | — | — | info/low |
| DI-20 | Gas Re multiplies density (L527) | MODEL | yes (P ±0.8 kPa) | — | — | low-medium |
| DI-21 | Gas pressure basis: GB 50028 formula needs absolute P | MODEL (unit convention) | pressures only | — | — | medium |
| DI-22 | Hard-coded topology indices (cold mixing, CCHP_C, HS1, GS1, pipes 48/104) | NUMERICAL-ALGORITHM/MODEL | no | — | yes | medium |
| DI-23 | 0.278 ≈ 1/3.6 rounding | NUMERICAL | ≤ 0.010 °C | — | — | negligible |
| DI-24 | No branch ratings (rateA=0); 11 lines over Table B1 ratings at abc=1 | INPUT (missing limits) | no | feasibility claims | yes | medium |
| DI-25 | Generator limits: Pmax=10 on all units; Q ±50/±100; ES Pg<Pmin | INPUT | no (runpf ignores) | — | yes (OPF, 2019 PV→PQ) | medium |
| DI-26 | Zero loads at N108 (E, G) and N117 (G) in all rows; zero-flow leaf pipes | INPUT (data) | conditioning | — | — | low |
| DI-27 | Paper says "NR decomposed"; code is NR only for electric | MODEL (description) | no | description | 2019 Jacobian | low |
| DI-28 | One-pass coupling without an outer loop | MODEL | exact for this control | — | needs a loop if control changes | info |
| DI-29 | Slack quantities vs network balances | — | consistent within tol (except DI-11) | — | — | info |
| DI-30 | Ta = −5 °C for buried cold and heat pipes; config cold U unit typo | MODEL/INPUT | modelling choice | — | — | info |

Details follow.

### DI-01 E107 endpoint
- Evidence: Demo branch row 107 `55 107 0.063 0.04092` [F `Edata.m:266`]. Local 55 = N79 and local 107 = N131 [F `e_text.m:58,110`]. Local 22 = N22 [F `e_text.m:25`]. Both workbooks give `E107 N22 N131 440 m 0.063 0.04092 150mm²` [F `IES134系统节点、管线配置数据.xlsx` 管线配置!/管线参数! row 109, both versions]. Paper Table B1 gives E107 N22–N131 [F 2026_IES134_system.pdf p.18]. Figure B1 draws E107 from N22 to N131 [F pdf p.15, image crop checked]. The cold pipe C6 runs N22→N131 with the same 440 m length [F `Cdata.m:22`; config row 339]. N79 is a residential leaf bus fed through E55 (N28→N79, 50 mm², 2.44 MVA) [F `Edata.m:214`; pdf p.18 Table B1].
- Inference: in Demo rows 107–110 the from-buses read 55, 21, 20, 19, whereas the intended pattern is 22, 21, 20, 19. The 55 is therefore almost certainly a typing error for 22 [S]. Four sources disagree with the Demo [F].
- Quantification, V05 vs V00 [R]: DS_Q 19.850 → 19.574 Mvar (−0.277); WT1-bus Q 5.458 → 5.811 (+0.353); CCHP Q −5.684 → −5.761; P loss 1.1439 → 1.1419 MW; V(N131) 0.99141 → 0.98687 (−0.0045 p.u., Va −0.34°); V_min 0.97625 → 0.97567. Heat, gas and cold are unchanged: the electric result feeds nothing downstream [R; S]. The paper's printed range (0.976–1.0 p.u.) is unchanged at printed precision. The paper's results were generated with the Demo topology [S, from DI-05/06 matches].
- Recommendation: keep `55` in the as-received legacy baseline. Use N22 in the canonical-configuration case, registered as a model/input change with a new case identity.
- Pro claim (A2.1 table) **confirmed**. The physical-plausibility evidence (cold pipe length, conductor size, figure) is added here.

### DI-02 E108/E109 upstream swap
- Demo: row 108 `21 108 0.148 0.0624` = N21→N132 (the 0.148/650 m parameters). Row 109 `20 109 0.151 0.06336` = N20→N133 (0.151/660 m) [F `Edata.m:267–268`; `e_text.m:23–24,111–112`].
- Config/Table B1: E108 N20→N132 650 m 0.148; E109 N21→N133 660 m 0.151 [F config rows 110–111; pdf p.18].
- Figure B1 connects **N20–N133** (labelled "E108") and **N21–N132** (labelled "E109") [F pdf p.15, zoomed crop]. Cold pipes: C7 N21→N132 650 m; C8 N20→N133 660 m [F `Cdata.m:23–24`; config rows 340–341].
- Reading: the Demo's connectivity and length/impedance assignment match the cold corridor. Its connectivity also matches Figure B1. Table B1 and the Excel files are the odd ones out, so this is a source conflict and not a confirmed Demo error [S]. The Pro text says "按新版 Excel 优先", but no user decision with that content exists in `planning/round2_2026-10-25/用户决策与证据状态.md` or `用户四组回答.json` [F].
- Quantification, V06 vs V00 [R]: DS_Q −0.0024 Mvar; V(N132) 0.99018 → 0.99360; V(N133) 0.99414 → 0.99032; P loss −0.0005 MW.
- Recommendation: canonical config needs one explicit choice. The numerical impact is small either way. The default should follow the cold-corridor/figure evidence, or the user/author can confirm.
- Pro claim **modified**: the conflict is confirmed, but the suggested resolution ("Excel first") has no recorded user authority and goes against three of the five sources.

### DI-03 E112
- Config row 114 `E112 N37 N35 570 2 2` [F]. The Demo has 111 branches and no E112 [F `Edata.m:160–270`]. The user confirmed it is normally open with r=x=2 kept [U]. Adding the branch with status 0 changes nothing [S]. Info only.

### DI-04 Reactive load overwrite
- `Edata.m` initial bus Q sums to 18.271 Mvar. MAIN L438 overwrites buses 52–109 with `timeloadQ(1,:)` (Σ 18.140) [F `Edata.m:64–121,279`; MAIN:438]. 57 of 58 entries differ (max 0.295 Mvar); only N108 (=0) is unchanged [R]. The paper prints 18.271 [P pdf p.9].
- V01 (initial Q) vs V00 [R]: DS_Q 19.850 → 19.635 (paper 19.6364); WT1-bus Q 5.458 → 5.803 (paper 5.82); CCHP Q −5.684 → −5.682 (paper −5.701); Q loss 1.4836 → 1.4850. The paper's Q-side numbers are consistent with the initial Q table and not with abc=1 [R].
- The annual dataset has no Q [R]. The origin of both Q vectors is unknown.
- Pro claim **confirmed and quantified**.

### DI-05 Cold-load spatial allocation
- Evidence: see §2.2. abc=1 equals the dataset row for 2019-02-06 14:00 (the paper's stated input time [P pdf p.9]) [R feb06_lookup.json]. Yet the paper's cold-related results reproduce only with the initial `nodeC` allocation [R V02]: CCHP_C 7.9336 (paper 7.934; abc=1 gives 7.9326); Ts_C min 6.892 °C (paper 6.89; abc=1 gives 6.986); CCHP_P 14.1780 (paper 14.178; abc=1 gives 14.1773); CCHP gas 3555.16 m³/h (paper 3555.2; abc=1 gives 3554.98). The legacy plot axis is preset to 6.86–7.02 °C [F MAIN:906], which fits a minimum near 6.89, not 6.99 [S].
- Effects of V02 vs V00 [R]: cold pipe flows change up to 271 t/h, Ts_C up to 0.094 °C, GS1 +0.18 m³/h; electric changes are below 1e-3.
- Conclusion: there are three distinct objects, the Demo abc=1 input (= dataset), the paper's computed case (≈ initial tables), and the paper's stated time label. They must stay separate [S]. Pro's A2.3 cold table is **confirmed**. What is added here: abc=1 is the dataset value, and the paper results are the ones that deviate.

### DI-06 Paper balance numbers not fully reproducible
- Printed-precision matches out of 20 printed §5.1 quantities [R, `experiments/runs_summary.json`]: V00 10/20; V02 14/20; V03 14/20. The full matrix is in §6.
- No tested variant reproduces DS_P = 8.9276 MW (all give 8.528–8.536), the WT1/CCHP Q split (5.80/−5.682 vs 5.82/−5.701), or lossQ together with lossP.
- Using only the paper's own numbers: DS_P + CCHP_P + WT + PV + ES − (P_load + P2G) − P_loss = 8.9276 + 14.178 + 28.613 + 3.176 − 1.5 − 51.857 − 1.145 = **+0.393 MW**. The paper's P balance does not close [P pdf p.9–10, p.32; S]. Its Q balance closes: 19.6364 + 5.82 − 5.701 − 18.271 − 1.48 = 0.004.
- The 3.151 % "total power loss" could not be derived from any printed quantity [S].
- Consequence: DS_P, the Q split and the loss percentage cannot serve as acceptance targets. Use them only as "reported, inconsistent".

### DI-07 WT1/CCHP summary-variable swap
- `WT1_P_E=E_results.gen(2,2)`, `WT1_Q_E=gen(2,3)`, `CCHP_P_E=gen(3,2)`, `CCHP_Q_E=gen(3,3)` [F MAIN:565–568]. gen 2 is at bus 111 (CCHP) and gen 3 at bus 19 (WT1+ES7) [F `Edata.m:130–131`; MAIN:441–445].
- R1/V00 values: WT1_P_E = 14.177 (CCHP), CCHP_P_E = 23.196 (WT1 26.196 + ES7 −3) [R].
- These variables are not used by `Results_*` arrays or plots: plots use `Results_E_bus(19,5)` and `(111,5)` [F MAIN:713,715]. The paper attributes correctly (CCHP 14.178 MW / −5.701 Mvar; WT1 Q 5.82) [P p.10].
- LABEL; reported values only. Any wrapper or exporter must read generator rows by bus, never these names. Pro claim **confirmed**.

### DI-08 Aggregation
- gen 3 = WT1+ES7, gen 4 = WT2+ES1, gen 7 = WT5+ES2 [F `Edata.m:131–135` comments; MAIN:442–447]. Each pair sits at the same bus, so the power flow is unchanged [S]. Per-device Q cannot be attributed: the paper's "WT1 provides 5.82 Mvar" includes the ES7 converter. `Results_E_bus(gen_bus,4:5)` is filled with `=` per generator [F MAIN:574–577], so without aggregation, co-located units would overwrite each other [S].
- LABEL/POSTPROCESSING. Pro claim **confirmed**.

### DI-09 Heat-loss post-processing
- `Q_loss_H(i)=(abs(Ts(fn)-Ts(tn))+abs(Ts(fn)-Ts(tn)))*abs(m)*cp/3.6/1000` [F MAIN:624]. The supply term appears twice and the return term is missing. It uses node temperatures after mixing rather than pipe-end temperatures.
- V00 [R]: Σ Q_loss_H = **1.2421 MW**, which is exactly the paper's "热损 1.242 MW, 3.144 %" (1.242 / 39.507) [P p.10]. Physical pipe losses computed independently: supply 0.5908 + return 0.3544 = **0.9452 MW (2.39 %)**. Code-source energy balance: 19.5065 + 10.001 + 10 − 38.58 = 0.9275 MW; the 0.0177 gap is DI-11. The paper overstates heat loss by 31 %.
- POSTPROCESSING; reported values only. Pro claim **confirmed**; the error is shown to have propagated into the paper.

### DI-10 Cold "loss"
- `Q_loss_C(i)=abs(ΔTs + abs(ΔTr))*m*cp/3.6/1000` [F MAIN:644]. At abc=1, Σ = 0.046401 MW, equal to the independently computed environmental cold gain (0.046401) and to load − CCHP_C (0.046431; equal under tight tolerance) [R V00/N01]. The quantity is a gain (ambient −5 °C < 7/12 °C water) shown as "热损" with the sign removed. It would be wrong wherever the supply ΔT changes sign [S]. The paper explains it qualitatively as low-ambient compensation [P p.10].

### DI-11 HS1 slack formula
- `HS1=(m(1)-m(104))*cp*(Ts(1)-Tr(1))` [F MAIN:391]. This omits the supply-side heat loss of pipe H104 (CCHP N64 → N62, 1000 m) [F `Hdata.m:216`]. Physical node-1 source heat = 19.5242 MW vs code 19.5065 (Δ0.0177 MW) [R V00]. With the physical HS1, the energy balance closes to 5e-5 MW. The paper's 19.506 inherits the underestimate.

### DI-12 GB row-order permutation
- GB table rows: (Hnode 58, Gnode 55) = N84 = GB1; (82, 78) = N108 = GB2; (91, 87) = N117 = GB3 [F `EB_GB_TS_EC.m:11–13`; `h_text.m:61,85,94`; `g_text.m:58,81,90`]. These match config 耦合设备配置 GB1 N84, GB2 N108, GB3 N117 [F].
- Assignment: `dis_power_H([82 91 58])=GB(:,3)` [F MAIN:138]; `load_G([78 87 55])=…+GB(:,4)` [F MAIN:490]; plot indices `[33 42 9]` / `[32 41 9]` [F MAIN:865,806]. As a result GB1→N108, GB2→N117 and GB3→N84, with the H–G pairing kept.
- D01 [R]: GB1 = 0.1 MW landed at Hnode 82 (N108, load 0.12 MW → net 0.02 MW). Supply temperature at N108 fell to **115.12 °C**, against a network minimum of 117.39 °C in V00. Two pipes reversed (H8, H9).
- INPUT (assembly); latent while GB=0, as at abc=1 (Table E1 lists GB=0 [P p.32]). Pro claim **confirmed and demonstrated**.

### DI-13 GB gas omitted from solve
- `load_G` is modified at L490 but the solve vector `f_loadG=nodeG(2:end,2)-nodeG(2:end,3)` is built from `nodeG` [F MAIN:489–492]. GB gas therefore never enters flows, pressures or GS1. It appears only in `Results_G_node(:,4)` [F MAIN:600].
- D01 [R]: reported load − solved load = 11.145 m³/h, and GS1 excludes it. Pro claim **confirmed and demonstrated**.

### DI-14 EB/TS/EC paths
- `dis_power_H([77 95])=EB(:,3)+TS(:,2)` [F MAIN:137]; `bus([79 98],3)+=EB(:,4)` [F MAIN:451]; `supply_C([6 7])=EC(:,3)` [F MAIN:31]; `bus([60 107],3)+=EC(:,4)` [F MAIN:452]. All ports match config (EB1/TS1 N103, EB2/TS2 N122, EC1 N84, EC2 N131) [R mapping_params_check.json].
- D01 confirmed placement [R]: dis_power_H(77)=0.15, bus79 Pd +0.1, supply_C(6)=0.2, bus60 Pd +0.05.
- Latent model limits [S]: these devices only reduce net load at a load-type node. If an injection exceeds the local load, the node still has a fixed return temperature (Tr=70 °C / 12 °C), which is invalid for a net source. EB and EC have no reactive power.

### DI-15 HS2 = 0 special case
- `if nodeH(51,4)==0, nodeH(51,4)=0.114` [F MAIN:119–121]. After solving: `if HS2_H==0.114 → Ts/Tr(51)=0, HS1+=0.114, HS2=0, m_pipeH(48)=0` [F MAIN:394–401]. This avoids a zero-flow leaf (G = 1/(S·0)) and avoids reversed feed of nodes 48–50 [S].
- D02 [R]: the solved network still contains a 0.114 MW injection at N58. Pipes H49–H51 reversed (−7.78, −52.81, −81.51 t/h); H48 was zeroed only in the report. Reported HS1 = 29.5078 vs physical node-1 source 29.4114. The reported state has a supply-mixing residual of 0.736 °C, so the reported "HS2=0" state is not a solution of the HS2=0 network. The exact float test also means a genuine HS2 setting of 0.114 MW would be misreported as 0.
- Not active at abc=1 (HS2 = 10.001 [F `Hdata.m:55`]).

### DI-16 CCHP_H = 0 handling (documented only)
- `if CCHP_H==0 → Ts/Tr(104)=0, m_pipeH(104)=0` [F MAIN:402–407]. With zero CCHP heat, pipe H104 becomes a zero-load leaf whose flow only decays under averaging [S, by analogy with the gas leaves in DI-19]. This lies inside the user-deferred CCHP non-convergence boundary [U], so it was **not run**.

### DI-17 Heat flow-reversal update
- Code: if `m_pipeH(i)<0`, swap `Rfn/Rtn` [F MAIN:158–165]. The magnitudes `m_pipeH(i)` and `m0_H(i)` keep the old orientation's sign, so the next `G_H(i,i)=1/(S·m)` is negative [F MAIN:183]. Averaging then mixes orientations [F MAIN:383]. The final sign is restored for reporting [F MAIN:408–412].
- I00 (legacy abc=1, instrumented) [R]: pipe H9 (N37→N18) flow history 13.7, −34.2, −21.7, −19.6, −2.6, −9.3, +6.1, …, converging to 15.91 in the flipped orientation (reported −15.91). `min diag(G_H)` is negative in iterations 3–12, down to −1.5e4. The flip count alternates 2/0/2/1. Cs/Cr rcond in D01/D02 hit 0, which produced Octave's "singular matrix" warnings in those runs [R].
- N04 (orientation-consistent update) [R]: no negative conductance; monotone convergence in 17 iterations instead of 19. The solution is the same within 2e-11 °C and 0.0035 t/h, and HS1 differs by 1.4e-4 MW (tolerance level). N05 gives the same result for HS2=0.
- Verdict: at abc=1 and HS2=0 the legacy path reaches the correct fixed point, but through non-physical transients. This is a robustness risk at other operating points. Whether it relates to the deferred CCHP non-convergence is **not investigated** (user boundary).

### DI-18 Execution and acceptance gaps
- Heat and cold run `for Iter=1:100` and exit without any flag when unconverged [F MAIN:56,153]. N03 demonstrated this: Iter_H=100, MAX_mERROR_H=247 t/h, and the script carried on [R].
- The gas `while I_ERROR_G>=Tol_ERROR_G` has no iteration cap [F MAIN:522], and NaN makes the condition false. In N03 the gas flows became NaN in iteration 2 and the loop exited as if converged [R].
- `runpf` success is not checked [F MAIN:460]. `shut=mpoption(...)` is created but not passed [F MAIN:458], so MATPOWER prints its full report (see `octave.log`). `pf.enforce_q_lims` is commented out [F MAIN:459]. At abc=1, success=1 and all Q values are within limits [R].
- Pro claim **confirmed**; the NaN false-convergence path and the 100-iteration silent exit are demonstrated here.

### DI-19 Stopping rule and damping
- Each loop stops on the maximum absolute flow increment: cold/heat dm ≤ 0.01 t/h computed before averaging [F MAIN:98–106,380–388]; gas ≤ 0.001 m³/h computed after averaging, i.e. raw increment ≤ 0.002 [F MAIN:539–543]. Temperatures are not part of the stopping test.
- I00 histories [R]: all three loops contract by **exactly 0.5** per iteration in the tail. Convergence is set by the 50 % averaging, not by the underlying map. The cold network is a tree (9 nodes, 8 pipes), so its flows are fixed by mass balance in one step: without damping (N03) cold converges in 3 iterations. The heat network has 1 loop (104/104) and gas has 4 loops (100/103) [R].
- Damping is load-bearing. Without it, heat cycles with period 3 and gas produces NaN, because the zero-load leaves at N108/N117 (gas pipes 78, 87) reach f=0 and G=1/(S·0) [R N03; F `Gdata.m:185,194`; `time_gload` cols 30, 39 = 0].
- Adequacy, N01 vs V00 [R]: DS_P 1.8e-5 MW, CCHP_C 3e-5 MW, HS1 1e-5 MW, GS1 0.006 m³/h, temperatures < 1e-11 °C, pressures 6e-5 kPa, V 2e-9 p.u. Legacy tolerances are adequate at printed precision. The reported flows are the average of the last two iterates (error about tol/2), while temperatures come from the un-averaged iterate. The mismatch is negligible (supply-mixing residual 4.6e-4 °C).

### DI-20 Gas Reynolds number
- `Re=D*v*rouG/(1000*uG)` with `uG=1.5e-5` described as kinematic viscosity (m²/s) [F MAIN:480,527]. Re = vD/ν should not contain ρ, so Re is underestimated by a factor of 0.715 [S]. In the Altshul λ (`0.11(K/D+68/Re)^0.25`, L530) this raises λ by up to 8.1 % [R].
- N02 [R]: P range 276.40–319.25 kPa vs 275.62–319.80 (min +0.78, max −0.55 kPa); loop flows change by up to 1.76 m³/h; nothing else changes. The paper's printed range embeds the factor.

### DI-21 Gas pressure basis
- S formula `1.27e10*λ*ρ/D^5*L/1000*TG/T0` [F MAIN:531] matches the GB 50028 medium/high-pressure formula (P1²−P2²)/L = 1.27·10¹⁰ λ Q²/d⁵ ρ T/T0 (Z omitted), with P in kPa **absolute**, L in km, Q in m³/h (standard), d in mm [S, standard-formula recognition; not re-fetched from the web in this audit].
- The paper calls the network "中压 A 级 … 0.2~0.4 MPa" [P pdf p.5], which in Chinese practice is a gauge-pressure class [S]. `P_GS=300` [F MAIN:478] is used directly. If it is gauge, the absolute recomputation with the same pressure-square drops gives 282.11–315.01 kPa (gauge) instead of 275.62–319.80 [R V00 post-hoc]. Flows are unaffected, because the P² formulation is linear in P² [S].
- Classification: MODEL convention, unresolved. It belongs in the model card. It does not change the route.

### DI-22 Hard-coded topology
- Cold: `mixrnode_C=[4 3 1]` with explicit `Tr_C(4/3/1)` formulas [F MAIN:88–96]; supply propagation assumes pipes in topological order and no reversal [F MAIN:82–84]; CCHP_C uses pipes 1+2 [F MAIN:109]. Heat: HS1 uses pipes 1 and 104 [F MAIN:391]; special cases use node 51 / pipe 48 / node 104 [F MAIN:119,394–407]. Gas: GS1 uses pipes 1+103 [F MAIN:593]. Injection indices are hard-coded throughout [F MAIN:31,137–138,451–453,487–490].
- All of these are correct for the current topology [R residuals]. They must be generalised before any topology or config migration [S].

### DI-23 0.278 factor
- `m*0.278` converts t/h to kg/s (exact value 1/3.6 = 0.27778) [F MAIN:77,195,223…]. It cancels in mixing equations and matters only in the Fai exponent. The largest pipe-end temperature effect at abc=1 is 0.010 °C [R]. Negligible.

### DI-24 Branch ratings
- All `rateA=0` in the Demo [F `Edata.m:160–270`]. Paper Table B1 gives maximum transmission capacities (MVA) [F pdf pp.15–18].
- V00 [R `experiments/branch_loading_check.json`]: 11 branches exceed rating: E111 15.27/8.71 MVA (175 %), E27–E29 147–150 % (6.32 MVA), E18 143 %, E30 121 %, E13–E17 102–124 %. A02–A04 show 5–11 overloads each.
- The paper states that node quantities are within limits [P p.10]; it makes no line-limit claim. This matters for feasibility statements and for any stability or margin study (the 2019 method).

### DI-25 Generator limit data
- All gens have Pmax = 10 MW [F `Edata.m:129–154` col 9], yet set points reach 23.196 (gen 3) and 14.18 (gen 2) MW, and DS reaches 22.09 MW at abc=4 [R]. Config capacities: WT1 48 MW, CCHP 20 MW [F 风机、光伏配置, 耦合设备配置]. Q limits: ±50 Mvar for CCHP/WT1 and ±100 for DS; ES7 Pg = −3 < Pmin = 0.
- `runpf` ignores these limits. OPF, limit-enforcing PF and the 2019 PV→PQ switching logic would not [S].

### DI-26 Zero-load nodes
- Electric N108 (bus 84) Pd = 0 in all rows [F `Edata.m:96,274–277` col 33]. Gas N108/N117 (Gnodes 78/87) = 0 in all rows [F `Gdata.m:81,90,213–216`]. Config gives nonzero capacities [F 负荷节点配置]. The dataset row at 14:00 equals Demo row 1, so it is also 0 there [R].
- These zero-flow gas leaves dominate the conditioning of Y_G (rcond down to 1.5e-7) [R I00] and rely on damping (DI-19).

### DI-27 Method description
- The paper describes the method as "基于牛顿-拉夫逊的分立式计算方法" [P pdf p.9]. The code uses Newton–Raphson only through MATPOWER for the electric network. Heat, cold and gas hydraulics use successive-linearisation fixed points (G = 1/(S·|m|)) with 50 % averaging, and heat temperatures are solved as linear systems each iteration [F MAIN:56–107,153–389,522–545].
- No Jacobian of the heat or gas equations exists in the legacy code. The 2019 unified-Jacobian work must build its own [S].

### DI-28 Coupling order
- The order is cold → heat (independent of cold) → CCHP algebra → electric → P2G (uses the input `bus(110,3)`, not PF results) → gas [F MAIN:11–551]. The dependency graph is acyclic: CCHP follows heat and cold (fixed heat 10 MW, cold = network slack); P2G, EB, GB and EC are given; each network has its own slack (DS, GS1, HS1, CCHP-cold).
- A single pass is therefore exact under this control [S]. An outer loop would be needed if CCHP were electric-led, P2G followed an electric signal, or EB/EC/GB depended on network states. Pro B3 **confirmed**.

### DI-29 Slack consistency
- DS: own-Ybus mismatch 3.5e-9 MW [R]. GS1 = f(G1)+f(G103) = 3924.7755 vs the mass balance 3924.7764: the 9e-4 m³/h residue is the initial guess decaying under averaging [R].
- HS1: see DI-11. Cold slack: CCHP_C = 7.93257 vs load − environmental gain = 7.93260 (equal under tight tolerance) [R].
- HS2 (10.00097) and CCHP heat (9.99998) agree with their fixed values within tolerance [R].

### DI-30 Ambient and units
- `Ta_C=-5`, `Ta_H=Ta_C` [F MAIN:25,130] is used as the environment for buried pipes. This is a modelling choice: it produces cold gain in winter.
- The config cold-pipe header reads "总传热系数（W/m2）" without ·K, whereas the heat header has W/m²·K [F 管线参数 headers]. Units in code are consistent: U·π·D/1000 gives W/(m·K) per metre [S].

---

## 4. Numerical-method review (task b)

### 4.1 Cold network (tree)
- Friction: Shifrinson λ = 0.11(K/D)^0.25, Re-independent [F MAIN:64]. S = 6.25e-2·λ/ρ/D⁵·L·(1+α)/1000 gives kPa with m in t/h, matching the district-heating formula R = 6.25e-2 λ G²/(ρd⁵) Pa/m with α = 0.3 local-loss ratio [F MAIN:65; S].
- Linearisation: G = 1/(S·m) [F MAIN:66]; Y = A_R G A_Rᵀ; `inv(Y)` [F MAIN:68–69]. For a tree, A_R is square, so m = A_R⁻¹ m_load regardless of G. The hydraulics are exact after one solve, and iteration exists only for the load-flow/temperature coupling [S; R N03: 3 iterations]. rcond(Y_C) ≥ 0.0099 [R].
- Temperatures: excess-over-ambient propagation `(T−Ta)·Fai+Ta` with a hard-coded order and mixing (DI-22). The 0.278 factor is covered in DI-23.
- Stop: dm ≤ 0.01 t/h; 18 iterations; contraction 0.5 [R].
- Residuals at V00: supply 0, return mixing 0, load cold 1.1e-5 MW [R].

### 4.2 Heat network (1 loop, 3 sources)
- Hydraulics: as for cold, but with orientation updates (DI-17). `inv(Y_H)`, rcond down to 1.2e-8 [R I00], which still leaves about 8 significant digits. Using `\` would be cleaner [S].
- Temperatures: supply and return mixing matrices Cs/Cr are built from the current flows. Source rows are removed for supply and load rows for return; the update `T−C\(C·T−b)` equals the direct solve C⁻¹b [F MAIN:199–378; S]. Temperatures are relative to Ta (Ts=125, Tr=75) [F MAIN:131–133].
- Edge cases [S]: if there are no mixing nodes, the loops never execute and Cs is all zeros, i.e. singular (MAIN:218–243). Off-diagonals are assigned with `=`, which is wrong only for parallel pipes; none exist.
- Stop: dm ≤ 0.01 t/h, 19 iterations [R].
- Residuals at V00: supply mixing 4.6e-4 °C, return 6e-6 °C, load heat 1.5e-5 MW, loop pressure law exactly satisfied (least-squares potential residual 0.0 kPa) [R].
- Energy: sources (code) 39.5075 MW; physical pipe losses 0.9452 MW; the code balance shows 0.9275 MW, and the gap is DI-11 [R].

### 4.3 Gas network (4 loops)
- Friction: Altshul λ with Re; Re includes ρ (DI-20). S follows GB 50028 with T/T0 (DI-21). G = 1/(S·|f|), which is correct for reversal [F MAIN:526–532].
- Initial guess f=100 on every pipe [F MAIN:515–517]. Averaging [F MAIN:539]. No iteration cap; NaN exits the loop (DI-18).
- Pressures `sqrt(P_GS²−AP)` come from the last un-averaged solve [F MAIN:547–551]. GS2 at N54 (2000 m³/h) is a fixed injection, not a pressure source, which is why P_max = 319.8 kPa exceeds P_GS = 300 [S].
- Iterations: 23 at tol 0.001 [R].
- Residuals at V00: node mass 8.2e-4 m³/h (initial-guess residue); pressure-square law relative residual 5.3e-7 for |f| > 1 m³/h; pipes 78 and 87 carry about 1e-5 m³/h (zero-load leaves) [R].

### 4.4 Electric network
- MATPOWER AC NR with default options (tol 1e-8 p.u.), 3 iterations [F octave.log]. `success` is not checked by the code; it is 1 here [R].
- Own-Ybus recomputation from `E_results`: max |ΔP| 3.5e-9 MW, |ΔQ| 3.3e-9 Mvar [R].
- PV buses: 19 (WT1+ES7) and 111 (CCHP), Vset = 1.0; slack bus 1 at V = 1.0 [F `Edata.m:13,31,123,129–131`].
- No Q-limit enforcement; no line or P limits (DI-24/25). P2G bus 110 is a PQ load of 3 MW with Q = 0, connected through E110 N19→N134 as in config [F `Edata.m:122,269`; MAIN:453].
- The paper's load total (48.857) excludes P2G; the run's Pd is 51.857 [R].

### 4.5 Coupling and units
- One-pass ordering is exact for this control mode (DI-28).
- Units: heat and cold use t/h, kPa, °C, MW; gas uses m³/h (standard), kPa, km. CCHP: QT [MW] → gas m³/h via ×1000/LHV (kWh/m³) [F MAIN:430]. P2G: 3 MW × 0.56 × 1000/9.97 = 168.51 m³/h [F MAIN:466; R].
- CCHP efficiencies (0.4 electric, 0.5 recovery, boiler 0.9, absorption COP 1.2) lie inside the config ranges (gas turbine 0.3–0.5, boiler 0.8–0.9, chiller 1.2) [F MAIN:416–427; config 耦合设备配置].
- The CCHP set point is within capacity (14.18 / 20 MW electric; 10 / 22.5 MW heat; 7.93 / 30 MW cold) [R].

### 4.6 Convergence experiments (summary)

| Run | Cold it. | Heat it. | Gas it. | Outcome |
|---|---|---|---|---|
| V00 legacy | 18 | 19 | 22 | converged; heat path has negative G at iterations 3–12 |
| N01 tight tol | 41 | 42 | 142 | same solution within 3e-5 MW |
| N03 no damping | 3 | 100 (not converged, dm=247) | NaN at 2 | heat period-3 cycle; gas NaN accepted as converged |
| N04 reversal fix | 18 | 17 | 22 | same fixed point; monotone; G > 0 throughout |
| D01 devices | 18 | 25 | 22 | converged; 2 reversed pipes; rcond(Cs)=0 at one iteration |
| D02 HS2=0 | 18 | 19 | 22 | converged; 3 reversed pipes; reported state ≠ HS2=0 solution |
| A02/A03/A04 | 19 | 19 | 22 | converged; 1 reversed pipe each |

The gas iteration counter `Iter_G` exceeds the iteration count by 1 [F MAIN:521,544].

---

## 5. Local↔global mapping audit (task c)

Results come from the independent script `experiments/check_mapping_params.py`, with output in `experiments/mapping_params_check.json`. They agree with the round-2 `explicit_map_consistency.json`.

- **Label lists** [F `e_text.m:3–115`, `g_text.m:3–104`, `h_text.m:3–108`, `c_text.m:3–13`]: E 111, G 100, H 104, C 9. All are unique, and their sizes equal the Demo node counts.
- **Node sets** equal the config endpoint sets exactly for E, G, H and C (111/100/104/9) [R].
- **Edges and parameters**: every r/x (E, 111 rows), L/D (G, 103) and L/D/U (H 104, C 8) value matches the config [R]. The only endpoint differences are E107, E108 and E109 (DI-01/02). E112 is missing from the Demo (DI-03). The two workbooks differ in a single cell, the unit text 负荷节点配置!E2 'm3/h' → 'm³/h' [R].
- **Device ports**: all 38 configured devices (WT1–5, PV1–15, CCHP, P2G, EB1–2, GB1–3, EC1–2, ES1–7, TS1–2) have Demo table ports at the configured global node [R]. The **MAIN injection ports** match for every device except GB1–3, which are permuted (DI-12).
- **Key shared positions**: N64 CCHP = E111/G100/H104/C1; N134 P2G = E110/G99; N62 GS1+HS1 = G1/H1; N54 GS2 = G45; N58 HS2 = H51 [F label files; P pdf p.5 for the source locations].
- **Load-node sets**: E 58, G 50, H 52, C 4, all equal to the config load nodes. No Demo load in any row exceeds the configured capacity [R]. N108 (E, G) and N117 (G) are zero in all rows (DI-26).
- **Plot index arithmetic** [F MAIN:694; `e_text.m` GEN_load_num_tex (66); `h_text.m` HS_load_text (55); `g_text.m` gs_load_tex (54); `c_text.m` cchp_load_text (5)]: consistent with the label lists, except for the GB permutation carried into plot indices L806/L865.
- **Deprecated row-order mapping** (`planning/round2_2026-10-25/static_consistency_checks.json`, built by `static_checks.py`): it assumed Demo branch row i is config Ei and inferred node identities from endpoints. Where the Demo endpoints really differ (E107–E109), that method relabels local nodes and produces conflicts: local 55→N22 (two local buses mapped to N22), local 20→N21 and local 21→N20. This contradicts the authoritative Demo labels in `e_text.m`. It conflates "edge endpoint differs" with "node identity differs". For G, H and C, where no endpoints differ, it coincides with the explicit map [R comparison]. Deprecation is justified. Use only the explicit `*_text.m` map, keyed by (carrier, local_id).

---

## 6. Paper §5.1 reproduction matrix

The paper values are at printed precision [P pdf p.9–10]. Run values come from `experiments/runs_summary.json` [R].

| quantity | paper | V00 abc=1 | V01 Qinit | V02 Cinit | V03 Q+C init | V04 +WT init | V05 E107→N22 | V07 cfg topo |
|---|---|---|---|---|---|---|---|---|
| V min (p.u.) | 0.976 | 0.9762 | 0.9762 | 0.9762 | 0.9762 | 0.9762 | 0.9757 | 0.9757 |
| P gas (kPa) | 275.6–319.8 | 275.616–319.803 | same | same | same | same | same | same |
| Ts/Tr heat min (°C) | 117.39 / 69.06 | 117.395 / 69.063 | same | same | same | same | same | same |
| Ts cold min (°C) | 6.89 | **6.986** | 6.986 | 6.892 | 6.892 | 6.892 | 6.986 | 6.986 |
| Tr cold min (°C) | 11.98 | 11.983 | same | same | same | same | same | same |
| DS P (MW) | 8.9276 | 8.5346 | 8.5356 | 8.5340 | 8.5350 | 8.5283 | 8.5326 | 8.5321 |
| DS Q (Mvar) | 19.6364 | 19.8504 | 19.6352 | 19.8510 | 19.6358 | 19.6406 | 19.5736 | 19.5711 |
| CCHP P (MW) | 14.178 | 14.1773 | 14.1773 | 14.1780 | 14.1780 | 14.1780 | 14.1773 | 14.1773 |
| CCHP Q (Mvar) | −5.701 | −5.6844 | −5.6819 | −5.6849 | −5.6823 | −5.6823 | −5.7605 | −5.7747 |
| WT1 bus Q (Mvar) | 5.82 | 5.4576 | 5.8027 | 5.4576 | 5.8027 | 5.7983 | 5.8110 | 5.8265 |
| loss P / Q | 1.145 / 1.48 | 1.1439 / 1.4836 | 1.1449 / 1.4850 | 1.1440 / 1.4837 | 1.1449 / 1.4852 | 1.1453 / 1.4856 | 1.1419 / 1.4841 | 1.1414 / 1.4830 |
| GS1 (m³/h) | 3925 | 3924.78 | 3924.78 | 3924.95 | 3924.95 | 3924.95 | 3924.78 | 3924.78 |
| P2G gas | 168.5 | 168.51 | same | same | same | same | same | same |
| CCHP gas | 3555.2 | 3554.98 | 3554.98 | 3555.16 | 3555.16 | 3555.16 | 3554.98 | 3554.98 |
| HS1 (MW) | 19.506 | 19.5065 | same | same | same | same | same | same |
| heat loss reported | 1.242 | 1.2421 | same | same | same | same | same | same |
| CCHP cold (MW) | 7.934 | 7.9326 | 7.9326 | 7.9336 | 7.9336 | 7.9336 | 7.9326 | 7.9326 |

Matches at printed precision: V00 10/20; V01 10/20; V02 14/20; V03 14/20; V04 14/20 [R]. HS1 19.5065 rounds to 19.507. The difference is within the solver's tolerance noise: N04 stopped on a different path and gives 19.5064.

Paper-internal checks [P + S]: the Q balance closes (0.004 Mvar) and the gas balance closes (0.0 m³/h); the heat balance does not close against "热损 1.242" (sources − loads = 0.927, see DI-09); **the P balance does not close (+0.393 MW, DI-06)**; cold load − CCHP = 0.046 MW, consistent with environmental compensation.

---

## 7. Disposition of Pro §A/§B Demo-related claims

| Pro claim (file section) | Verdict | Basis |
|---|---|---|
| A1: four `*_text.m` files give the complete local→global map; Codex can automate checks | keep | §5; labels unique and complete [R] |
| A1/A2.1: two workbook versions are value-identical except the unit text | keep | [R mapping_params_check.json] |
| A2.1: E107–E109 differ; other 108 E branches and all r/x, G/H/C params match | keep | [R]; DI-01/02 |
| A2.1: "按新版 Excel 优先建立规范配置" | **modify** | no recorded user decision [F]; for E108/E109, 3 of 5 sources side with the Demo (DI-02); for E107, all non-Demo sources agree (DI-01) |
| A2.1: Figure B1 conflicts with the table for N132/N133 | keep, with precision added | the figure draws N20–N133 ("E108") and N21–N132 ("E109") [F p.15] |
| A2.2: key-port table (N64, N134, N62, N54, N58, N84) | keep | [R] |
| A2.3: abc=1 is not the "paper case"; Q 18.271 vs 18.140; 57/58 differ | keep, sharpened | abc=1 equals the dataset 02-06 14:00 for P/G/H/C; the paper's results correspond to the initial Q and cold tables and still disagree on DS_P/Q split (DI-04/05/06) |
| A2.3: cold allocation table | keep | DI-05 |
| A2.3: "年份、时区、时序行和生成代码仍应通过原材料寻找" | modify | the time row is found: dataset row 3514, 2019-02-06 14:00, in both versions [R]; generation code for the paper's numbers remains unknown |
| A2.4: WT1/CCHP label swap, post-runpf | keep | DI-07 |
| A2.4: gen(3) = WT1+ES7, aggregation | keep | DI-08 |
| A2.4: heat-loss formula duplicates Ts | keep and extend | the error also propagated into the paper (DI-09) |
| A2.4: GB order mismatch; GB gas not in solve vector | keep | demonstrated in D01 (DI-12/13) |
| A2.4: no success checks; heat/cold only flow change; gas no cap | keep and extend | NaN false-convergence and silent 100-iteration exit demonstrated (DI-18) |
| A2.4: "inv、固定混温索引……不能仅凭写法宣布原算法不可用" | keep | residuals OK at abc=1; the reversal path is the real robustness risk (DI-17) |
| B1: `shut` not passed to runpf; Q limits commented out | keep | MAIN:458–460 |
| B1: Octave compatibility unverified | superseded | V00/R1 run under Octave 10.3 (numerical section only; plots cut) [R] |
| B3: one-pass order; no global outer loop required | keep, with reason | DAG under the current control (DI-28) |
| B3: CCHP chain formula | keep | MAIN:416–430 |
| B3: cold network cannot simply be deleted | keep | CCHP electric and gas output depend on CCHP_C |
| B3: "CCHP 供冷 7.934 … 低温补偿" | modify | 7.934 reproduces only with the initial cold allocation; abc=1 gives 7.9326 (DI-05) |
| B3: 0.01 initial flow vs 10 MW CCHP vs HS2 10.001 | keep | [F MAIN:150; `Hdata.m:55,108`] |
| B6: residual checks must not reuse the legacy loss formulas or labels | keep | DI-07/09/11 |
| B6: "热冷达到 100 次上限不能默认成功；气网需要进程外硬超时" | keep | demonstrated in N03 |

---

## 8. Consequences for the design (for the parent synthesis)

1. **Three case identities** are needed and must not be merged:
   - `legacy_demo/as_received/abc1`: the V00 values above.
   - `paper_2026/feb06_1400_reported`: printed values plus their known inconsistencies.
   - `dataset/2019-02-06T14:00`: equal to abc=1 for P/G/H/C. Q is not in the dataset.

   Use V03 only to explain the paper; it is not a canonical case.
2. **Legacy acceptance** (fidelity gate) can be automated today with the V00 reference and the residual checks in `analyze_runs.py`: electric ≤ 1e-6 MW, gas pressure-square law relative ≤ 1e-5, heat mixing ≤ 1e-3 °C, load heat/cold ≤ 1e-4 MW. The wrapper must add success, NaN, iteration-cap and Q-limit flags and must read generators by bus (DI-07/18).
3. **Reference/canonical model changes**, each with its own change class and case ID:
   - E107→N22 (input).
   - E108/E109 decision (input).
   - GB permutation and GB gas (assembly).
   - Heat-loss and HS1 accounting (reporting).
   - Reversal update (numerical; N04 shows the same fixed point).
   - Re without ρ (model).
   - Pressure basis (model, needs a convention).
   - Ratings and generator limits (input, from Table B1 and config capacities).
   - Generalised topology handling (numerical).
4. **Regression micro-cases to keep**: D01 (devices), D02 (HS2=0), A02–A04 (other rows), N01 (tolerance), N03 (damping guard).
5. **For the 2019 method on IES134**: no heat/gas Jacobian exists in the legacy code (DI-27). Q limits are unrealistic (DI-25). Line overloads exist at the base point (DI-24). The applicability report must state these.

## 9. Open points (not resolvable from local material)

- The origin of the paper's DS_P = 8.9276 MW and of the WT1/CCHP Q split; the paper's own P balance is off by 0.393 MW. The author's run records ("应该有，我会去要" [U]) would settle this. The answer changes the paper-target acceptance list, not the route.
- E108/E109 canonical endpoints: Table B1/Excel vs Figure B1/cold corridor/Demo. The numerical impact is small (< 0.004 p.u.).
- Whether `P_GS = 300 kPa` is gauge or absolute (DI-21). It affects pressures only.
- The source of the two Q vectors; the dataset has no Q.
