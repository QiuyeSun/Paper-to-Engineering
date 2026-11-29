# IES-134 legacy solution: clean-room residual evaluation of R1 (abc = 1)

Date: 2026-10-25. Evaluator `ies134eval` 0.1.0 (code in `ai4r-ies134/evaluator/`). Runs on compute-host used
Python 3.11.17, numpy 2.4.6, scipy 1.17.1 and pandapower 3.5.6. A local macOS re-run without pandapower
agrees to 1.1e-11.

Evidence classes: [F] file, [U] user statement, [P] paper claim, [S] static inference, [R] our run (run
directory given), [W] web source. Unless marked otherwise, every number below is [R] from
`tables/` (server: `compute-host:~/code/ai4r-ies134/runs/evaluator_R1/`), computed on
`R1_abc1_octave/legacy_ws.mat` (sha256 c6d363f4…, identical on compute-host and locally).

## 0. 摘要 (Chinese summary)

- 我们用自写的独立评估器（电：自建 Ybus、自写牛顿法和 pandapower 交叉求解；气：GB 50028 平方压降律与
  Weymouth；热/冷：按 Liu 2016 写的连续性、回路、温降、混合和负荷方程）复核了 R1 原 Demo 解在各网络的
  物理残差。结论：R1 对它自己的方程**数值上自洽**。电网节点功率失配 ≤3.5e-9 MW；气网节点流量不平衡
  ≤8.2e-4 m³/h（总负荷的 1.4e-7）；热网连续性 ≤1.65e-3 kg/s，温度方程残差 ≤1.4e-3 K，负荷功率恒等式
  ≤1.5e-5 MW；冷网残差更小。耦合恒等式（CCHP 链、P2G、跨网接口）均闭合到 1e-14。
- 旧停止准则（流量变化 ≤0.01 t/h、50% 阻尼；气 ≤0.001 m³/h）对所有打印量的影响低于论文打印精度：
  HS1 +1e-5 MW，CCHP 冷 +3e-5 MW，GS1 +0.006 m³/h，压力 6e-5 kPa。验证方法是把同一 MAIN.m 的容差收紧到
  1e-9 重跑（R1-tight，同工况），并与评估器自己的紧容差求解对比，两者在 3e-10 t/h 和 5e-11 kPa 内一致。
- 发现的非数值问题（需在基线设计中处理）：
  1. 热网管损后处理（MAIN.m:624）把供水温降算了两次。论文 1.242 MW / 3.144% 是这个公式的输出，物理
     管损为 0.946 MW / 2.39%。
  2. 冷网损失后处理（MAIN.m:644）符号错误：报告 +0.046 MW，物理上是 −0.046 MW（环境把冷水进一步降温）。
  3. MAIN.m:565–568 变量名互换：`WT1_*_E` 实为 CCHP（母线 111），`CCHP_*_E` 实为 WT1+ES7（母线 19）。
  4. HS1 平衡节点公式（MAIN.m:391）没有计入 CCHP 来水在 H104 上的温降。要让 N62 保持 120 ℃，HS1 应为
     19.524 MW（出口 120.046 ℃）。
  5. 气网管道方程是 GB 50028 中压 Darcy 形式加 Altshul λ(Re)，不是论文所说的 Weymouth。换成 Weymouth，
     压力最多变化 3.9 kPa，压力区间变为 278.8–315.9 kPa。此外 Re 用了 ρvd/uG，而注释说 uG 是运动黏度；
     公式要求绝对压力，但 300 kPa 是否为表压未知（若为表压，压力最多变化 6.5 kPa）。
- 局限：这是同一组输入下的独立复核，不是独立真值。输入映射错误不会表现为残差（见 §7）。

## 1. Scope, inputs, independence

- System under test: the unmodified `Demo/多能流计算/MAIN.m` run R1 (Octave 10.3 + MATPOWER 8.1;
  `R1_abc1_octave/RUN_NOTE.md`) [R].
- Inputs as used by the run, read from the workspace: E_data/E_results, nodeG/pipeG/load_G/supply_G,
  nodeH/pipeH/load_H/dis_power_H, nodeC/pipeC/load_C/supply_C, and scalar constants. The full list is
  `legacy_io.WS_FIELDS_USED`, and `summary.json` → `ws_fields_used` [F].
- Equations come from the system paper and standard formulations. MAIN.m was consulted only for units,
  constants and conventions, and every consultation is logged in `evaluator_independence_log.md` (C1–C8).
  The evaluator does not reuse MAIN.m's algorithms (no G = 1/(S|f|) substitution, no damping).
- Three levels of evidence are kept separate:
  1. **Residuals at the reported state**: is the R1 state a solution of the stated equations?
  2. **Modified independent solves** (labelled): the same equations and inputs, solved by our own Newton or
     linear code to 1e-12. They quantify the stopping-rule error.
  3. **Variants** (labelled "variant, not the same case"): different physical laws or interpretations
     (Weymouth, kinematic ν, absolute pressure). They show model sensitivity, not reproduction.

## 2. Governing equations used

**Electric** (paper §2.1: AC power flow, PDF p.4 [P]). Branch π-model y_s = 1/(r+jx); the tap equals 1 when
the ratio field is 0; Y_ff = (y_s + jb/2)/|t|², Y_ft = −y_s/t*, Y_tf = −y_s/t; bus shunts are (Gs + jBs)/baseMVA
(MATPOWER manual §3.2). Mismatch: ΔS_i = (S_gen,i − S_load,i)/baseMVA − V_i·conj((Y V)_i). The own Newton–Raphson
uses the complex-matrix Jacobian (MATPOWER Tech. Note 2). Bus types follow the MATPOWER case format, and Q-limits
are not enforced, as in the legacy `runpf` default (MAIN.m:458–460 [F]).

**Gas** (paper: mass conservation + Weymouth, PDF p.4 [P]).
- Node balance: Σf_in − Σf_out = load − supply (m³/h).
- Pipe law, squared-pressure form: P_f² − P_t² = K·f·|f|, with K = 1.27e10·λ·ρ·(L/1000)/d⁵·(T/T0)·Z, P in kPa
  and d in mm. This is the GB 50028-2006 eq. 6.2.6-1 form (recalled, not web-verified). The constant
  re-derives from isothermal Darcy–Weisbach to 0.2 % (`test_gas.py`).
- Friction factor: code law λ = 0.11(Δ/d + 68/Re)^0.25 (Altshul), with the code's Re = ρvd/uG (MAIN.m:527 [F]).
  Variant: Re = vd/ν (MAIN.m:480 comment). Variant: Weymouth λ = 0.009407·D[m]^(−1/3) (Menon 2005).
- Slack GS1: P = 300 kPa at N62 (workspace P_GS).

**Heat / cold** (paper: node mixing + pipe heat-loss equations, ref. [28], PDF p.4 [P]). Formulation of
Liu et al., Applied Energy 162 (2016) 1238–1250:
- Continuity: A·m = q.
- Loop pressure: Σ s_k·K_k·m_k|m_k| = 0, with K = (1+α)·8λL/(π²ρD⁵) (Darcy–Weisbach) and λ = 0.11(k/D)^0.25.
- Loads: Φ = s·cp·q·(Ts − To), with s = +1 for heat and −1 for cooling.
- Sources: Φ = s·cp·(−q)·(Ts − Tr).
- Pipe temperature drop: T_end = Ta + (T_start − Ta)·exp(−U·π·D·L/(cp·|m|)). U is per surface area, as in the
  W/(m²·K) unit of Tables B3/B4, PDF p.21–24 [P].
- Mixing at every node, separately for the supply and return networks.
- Boundary conditions: Ts = 120 °C at every heat source and To = 70 °C at loads; cold 7/12 °C (paper §2.1.3–
  2.1.4, PDF p.5 [P]). Ta = −5 °C from the workspace.

**Coupling** (paper Table C3, PDF p.26 [P]; chain order MAIN.m:416–430 [F]).
- Q_T = G·LHV/1000; E = η_E·Q_T; Q_W = η_Q·Q_T = Q_H + Q_C; H = η_H·Q_H; C = COP·Q_C.
- P2G: G·LHV/1000 = η·P_E.
- LHV = 9.97 kWh/m³ (EB_GB_TS_EC.m:14 comment [F]).

## 3. Implementation and tests

`ai4r-ies134/evaluator/`:
- `ies134eval/electric.py`: Ybus, mismatch, own Newton–Raphson, pandapower cross-solve.
- `ies134eval/gas.py`: laws and Newton solve on (f, P²).
- `ies134eval/thermal.py`: residuals; Newton hydraulics plus linear supply/return temperature solves; cycle
  basis from a BFS spanning tree.
- `ies134eval/coupling.py`.
- `ies134eval/legacy_io.py`: workspace and label reading.
- `ies134eval/run_eval.py`: CLI that writes all tables.

pytest: 19 tests pass on compute-host (`tables/pytest.log`) and locally.
- Electric: analytic 2-bus receiving-end voltage (u² + (2(RP+XQ) − V1²)u + (R²+X²)(P²+Q²) = 0) with slack
  P = load + I²R; π-model with tap, shift, charging and shunt; ratio 0 equivalent to tap 1; a 3-bus case with a PV bus.
- Gas: the 1.27e10 constant derived from isothermal Darcy; Altshul hand value; Weymouth metric/imperial
  equivalence; a 3-node tree checked analytically for Weymouth and Altshul; a 3-node loop against a scalar
  brentq loop equation.
- Heat: φ hand value; single pipe with known temperature drop (brentq on cp·m·(Ta + 125e^{−k/m} − 70) = 1 MW),
  checking supply/return temperatures, losses and the energy balance; cooling mode; a 4-node ring (loop flow
  against brentq) with mixing; a secondary fixed-power source.
- Coupling: CCHP chain, perturbation detection, range flags, P2G.

Reproduce on compute-host:
```
source ~/miniforge3/etc/profile.d/conda.sh; conda activate ai4r-ies
cd ~/code/ai4r-ies134/evaluator && python -m pytest -q
python -m ies134eval.run_eval --ws ~/code/ai4r-ies134/runs/R1_abc1/legacy_ws.mat \
  --labels ~/code/ai4r-ies134/legacy/demo_mef \
  --tight-ws ~/code/ai4r-ies134/runs/evaluator_R1tight/legacy_ws_tight.mat \
  --out ~/code/ai4r-ies134/runs/evaluator_R1
```
The server copy is an rsync of the local package; the local package is the master. Without pandapower, add
`--no-pandapower`.

## 4. Results (R1 state)

The full per-check table is `tables/residual_summary.csv` (93 rows: max_abs, rms, location, normalizer).
Per-element tables: `electric_bus.csv`, `electric_branch.csv`, `gas_node.csv`, `gas_pipe.csv`,
`heat_node.csv`, `heat_pipe.csv`, `cold_node.csv`, `cold_pipe.csv`, `coupling_identities.csv`,
`coupling_device_map.csv`, `global_balance.csv` and `stopping_rule_R1_vs_tight.csv`.

### 4.1 Electric (111 buses, 111 branches, baseMVA 100, 10 kV)

| Check | max abs | location | normalized |
|---|---|---|---|
| E1 nodal ΔP at reported V,θ (own Ybus) | 3.46e-9 MW | N27 | 6.7e-11 of ΣPd (51.857 MW) |
| E2 nodal ΔQ | 3.30e-9 Mvar | N28 | 6.4e-11 |
| E3 branch flows recomputed vs reported | 1.4e-12 MW/Mvar | E13 | – |
| E6 global ΣPg − ΣPd − losses | 9.1e-9 MW | – | 1.8e-10 |
| E6 global Q balance | 1.0e-8 Mvar | – | 5.7e-10 |
| E4 own NR vs MATPOWER \|ΔVm\| | 9.9e-12 p.u. | N131 | own NR: 4 iterations, mismatch 2.8e-14 p.u. |
| E4 own NR vs MATPOWER \|Δθ\| | 2.2e-9 deg | N64 | – |
| E4 own NR vs MATPOWER slack P, PV Q | 8.5e-9 MW/Mvar | slack P | – |
| E5 pandapower vs MATPOWER \|ΔVm\| | 1.7e-15 p.u. | – | converted: 1 ext_grid (bus 1), 2 gen (buses 111, 19), 23 sgen, 111 lines, 58 loads |
| E5 pandapower vs MATPOWER \|Δθ\| | 3.4e-13 deg | – | – |
| E5 slack P/Q and PV-gen Q | 4.8e-12 | – | – |
| E5 total line losses | 8e-14 | – | – |

Input integrity [R]:
- The E_data and E_results inputs are identical (max difference 0, excluding the Vm/Va columns).
- All 111 branches are in service, with ratio 0 and no charging. The tie line E112 (N37–N35) is not in the
  data, which is equivalent to it being open [F, consistent with U].
- All three voltage-controlling units are within their Q limits, so not enforcing the limits changes nothing:
  DS 19.850 Mvar within ±100; CCHP (bus 111) −5.684 within ±50; WT1+ES7 (bus 19) +5.458 within ±50.
- Losses 1.14386 MW / 1.48358 Mvar (own Ybus = reported = pandapower). V range 0.97625 (N129) to 1.0.

pandapower's Newton solver descends from MATPOWER through PYPOWER. Its 1e-15 agreement shows the same iterate,
so it validates the case conversion. The own Newton–Raphson is the algorithmically independent check.

### 4.2 Gas (100 nodes, 103 pipes → 4 independent loops; 21 pipes flow against data orientation)

| Check | max abs | location | normalized |
|---|---|---|---|
| G1 node balance (non-slack) | 8.24e-4 m³/h | N64 (CCHP node) | 1.4e-7 of total load 6093.28 m³/h |
| G2 GS1 reported vs implied by balance | 0 | – | – |
| G3 code law P_f²−P_t²−K(f)f\|f\| | 1.47e-4 kPa² | G103 | 1.3e-8 of max pipe ΔP² |
| G3 the same as equivalent ΔP error | 2.5e-7 kPa | G103 | 8.4e-10 of 300 kPa |
| G3 relative to own pipe ΔP² (\|ΔP²\| > 1) | 3.2e-7 | G85 | – |
| G3b own λ, K vs workspace λ_G, S_G (\|f\| > 1 m³/h) | 5.3e-7 rel. | G5 | λ_G is stored at the previous iterate |
| G6 own tight solve vs legacy: P | 8.5e-6 kPa | N64 | modified independent solve |
| G6 own tight solve vs legacy: f | 8.2e-4 m³/h | G103 | modified independent solve |
| G8 own tight solve vs R1-tight Octave (same inputs) | 5.1e-11 kPa; 1.3e-7 m³/h | – | cross-check |

The pressure formulation enforces loop consistency by construction. The global balance (sources − loads)
is −8.9e-4 m³/h. G78 and G87 feed zero-load nodes (|f| about 2e-5 m³/h). G5 runs at Re = 1063 (laminar)
with the turbulent Altshul formula; it carries 9.5 m³/h, so the effect is negligible [R].

Variants. Each is solved by our own Newton solve to 1e-12 with the same loads, supplies and slack pressure. A
variant is a different model, not a reproduction.

| Variant | P min (node) | P max (node) | max \|ΔP\| vs R1 | max \|Δf\| vs R1 |
|---|---|---|---|---|
| code law (R1 model) | 275.616 (N77) | 319.803 (N134) | 8.5e-6 kPa | 8.2e-4 m³/h |
| Re = v·d/ν (uG read as kinematic, MAIN.m:480) | 276.395 | 319.249 | 0.78 kPa | 1.76 |
| Weymouth λ (paper §2.1 wording) | 278.796 | 315.919 | 3.88 kPa | 7.03 |
| code law, absolute pressure (300 kPa gauge + 101.325) | 282.115 | 315.011 | 6.50 kPa | 8e-4 |
| kinematic ν + absolute pressure | 282.675 | 314.585 | 7.06 kPa | 1.76 |
| Weymouth + absolute pressure | 284.407 | 312.035 | 8.79 kPa | 7.03 |

At the R1 flows, Weymouth λ is 0.32–0.91 times the code λ (median 0.81). The paper's printed range,
275.6–319.8 kPa (PDF p.9 [P]), belongs to the code law. Every variant stays inside the 0.2–0.4 MPa band.

### 4.3 Heat (104 nodes, 104 pipes)

Topology [R]: there is exactly one independent loop, the ring H2–H18 (N61→N63→…→N37 and N61→N60→…→N18).
H9 (N37–N18) carries −15.91 t/h against its data orientation. The CCHP source pipe H104 (N64→N62, 170.36 t/h)
and the HS2 feeder H48–H51 (N58→N24) are radial; they are not part of the loop. Sources N62 (HS1, slack),
N58 (HS2), N64 (CCHP); 52 loads.

| Check | max abs | location | normalized / note |
|---|---|---|---|
| H1 continuity (non-slack) | 1.65e-3 kg/s (5.9e-3 t/h) | N37 | 8.8e-6 of source flow (187 kg/s) |
| H2 loop Σ s·K·m\|m\| | 1.7e-6 Pa | ring | 1.4e-11 of Σ\|K m²\| = 1.20e5 Pa: the reversed H9 is handled consistently |
| H3 supply drop law (single-inflow nodes, exact 1/3.6) | 6.2e-4 K | N26 | 1.2e-5 of 50 K |
| H4 supply mixing (2 nodes) | 1.41e-3 K | N37 | 2.8e-5 |
| H5 return drop + mixing | 3.4e-4 K | N59 | 6.7e-6 |
| H5b Tr at loads − To | 0 | – | boundary condition |
| H3c/H4c/H5c the same with the legacy 0.278 factor | 4.8e-6 / 4.6e-4 / 6.4e-6 K | N108 / N37 / N18 | isolates the stopping-rule effect |
| H6 load identity Φ − cp·q·(Ts − To) | 1.53e-5 MW | N96 | 4.0e-7 of 38.58 MW |
| H7 sources: set − recomputed | 3.1e-5 MW | N58 | HS2 10.000969 vs 10.001; CCHP 9.999985 vs 10; HS1 recomputed by the nodal formula = reported 19.506527 |
| H7b HS1 enthalpy-exact − nodal formula | +0.01767 MW | N62 | HS1 outlet must be 120.0457 °C because CCHP water arrives through H104 at 119.91 °C |
| H8 global balance (exact sources) | −7.9e-4 MW | – | 2.1e-5 of load |
| H8b global balance with reported HS1 | −0.0184 MW | – | 4.8e-4 of load |
| H9 reported pipe losses − physical | +0.2962 MW | – | +31.3 %; see §5 F1 |
| H10 own tight solve (exact 1/3.6) vs legacy | f 9.5e-3 t/h; Ts 1.95e-3 K; Tr 7.2e-4 K | H1 / N96 / N59 | HS1 19.507278 (+7.5e-4 MW) |
| H11 own tight solve (0.278 factor) vs legacy | f 3.2e-3 t/h; Ts 1.0e-11 K; Tr 1.3e-12 K | H8 / N96 | HS1 +9.7e-6 MW |
| H12 own tight solve (0.278) vs R1-tight Octave | f 3.2e-10 t/h; Ts 2.9e-12 K | – | cross-check |

Physical losses 0.94594 MW = supply 0.59125 + return 0.35469. Exact source total 39.5251 MW, so the loss
ratio is 2.39 %. The reported value is 1.24210 MW / 3.144 %, the paper's number (PDF p.10 [P]).
Temperature ranges: Ts 117.3945–120 °C, Tr 69.0630–70 °C (the paper's ranges at the printed precision).

### 4.4 Cold (9 nodes, 8 pipes, radial)

| Check | max abs | location | note |
|---|---|---|---|
| C1 continuity | 5.3e-4 kg/s | N133 | 1.4e-6 of source flow |
| C3 supply drop law | 1.0e-5 K (0.278 factor: 4.8e-8 K) | N2 | – |
| C5 return drop + mixing | 8.5e-6 K (0.278 factor: 4.0e-8 K) | N64 | – |
| C6 load identity | 1.1e-5 MW | N133 | 1.4e-6 of 7.979 MW |
| C7 CCHP_C recomputed vs reported | 0 | N64 | same formula, same state |
| C8 global balance | 6.9e-6 MW | – | – |
| C9 reported losses − physical | +0.0928 MW | – | physical −0.04644 MW (supply −0.01922, return −0.02722) vs reported +0.04640 |
| C10 own tight solve (exact) vs legacy | f 2.1e-3 t/h; T 1.4e-5 K | – | CCHP_C 7.932562 (−6.9e-6 MW) |
| C11 own tight solve (0.278 factor) vs legacy | f 4.0e-3 t/h; T 4e-15 K | – | CCHP_C +3.0e-5 MW |
| C12 own tight solve (0.278) vs R1-tight Octave | f 4.8e-10 t/h | – | cross-check |

### 4.5 Coupling (`coupling_identities.csv`, `coupling_device_map.csv`)

- All identities close to ≤7e-15. The CCHP chain gives Q_T = 35.4432 MW, E = 14.1773, Q_W = 17.7216,
  Q_H = 11.1111, Q_C = 6.6105, H = 10, C = 7.9326, G = 3554.98 m³/h. P2G: 168.5055 m³/h × 9.97/1000 = 1.68 MW
  = 0.56 × 3 MW.
- Cross-network interfaces are exact:
  - gen at bus 111 Pg = CCHP_E.
  - bus 110 Pd = P2G_E = 3 MW.
  - Gnode 99 supply = P2G_G.
  - Gnode 100 load = CCHP_G.
  - Hnode 104 fixed source = 10 MW.
  - Heat actually delivered by N64, recomputed from flows and temperatures: 9.999985 MW (−1.5e-5).
  - Cold slack recomputed = CCHP_C.
- Range checks against Table C3 pass: η_E = 0.4, η_H = 0.9 (used as waste-heat recovery efficiency [S]),
  COP 1.2, η_P2G = 0.56. η_Q = 0.5 is not in the paper. The first-law margin Q_T − (E + Q_W) is 3.544 MW
  (10 %), and the fuel utilisation (E + H + C)/Q_T is 0.906.
- Zero-output devices map to consistent N-labels across networks, matching Tables C3/C4 [P]:
  - EB1 N103 (H77/E79) and EB2 N122 (H95/E98)
  - GB1 N84, GB2 N108, GB3 N117
  - EC1 N84 and EC2 N131
  - TS1 N103 and TS2 N122

### 4.6 Global balances (`global_balance.csv`)

| Carrier | sources | loads | losses | residual |
|---|---|---|---|---|
| electric P | 53.00086 MW | 51.857 | 1.14386 | −9.1e-9 MW |
| electric Q | 19.62358 Mvar | 18.140 | 1.48358 | −1.0e-8 Mvar |
| gas | 6093.28104 m³/h | 6093.28193 | 0 | −8.9e-4 m³/h |
| heat (enthalpy-exact HS1) | 39.52515 MW | 38.58 | 0.94594 | −7.9e-4 MW |
| heat (reported HS1) | 39.50753 MW | 38.58 | 0.94594 | −0.0184 MW |
| cold (reported CCHP_C) | 7.93257 MW | 7.979 | −0.04644 | +6.9e-6 MW |

### 4.7 Effect of the legacy stopping rule

The legacy run stops on max|Δm| ≤ 0.01 t/h (heat, cold) or max|Δf| < 0.001 m³/h (gas), with 50 % damping,
and reports the damped flows [F MAIN.m:98–106, 380–388, 519–545]. R1-tight is the same MAIN.m with tolerances
1e-9/1e-9/1e-8 (`R1tight_octave/RUN_NOTE.md`, same case). Comparison (`stopping_rule_R1_vs_tight.csv`):

| Quantity | R1 | R1-tight | Δ |
|---|---|---|---|
| iterations C / H / G | 18 / 19 / 23 | 41 / 42 / 143 | – |
| HS1 | 19.5065272 MW | 19.5065369 | +9.7e-6 |
| CCHP_C | 7.9325686 MW | 7.9325988 | +3.0e-5 |
| CCHP_E | 14.1772679 MW | 14.1772881 | +2.0e-5 |
| CCHP_G | 3554.98193 m³/h | 3554.98698 | +0.0050 |
| GS1 | 3924.77552 m³/h | 3924.78146 | +0.0059 |
| DS P / Q | 8.5345946 / 19.8504159 | 8.5345771 / 19.8504327 | −1.7e-5 / +1.7e-5 |
| max\|Δ\| heat flow / Ts / Tr | – | – | 3.2e-3 t/h / 7e-12 K / 2e-13 K |
| max\|Δ\| cold flow / T | – | – | 4.0e-3 t/h / 4e-15 K |
| max\|Δ\| gas flow / pressure | – | – | 5.9e-3 m³/h / 6.2e-5 kPa |
| max\|Δ\| V / θ | – | – | 2.3e-9 p.u. / 8.8e-6 deg |

Interpretation:
- The reported temperatures come from the last undamped flow solve through an exact linear temperature
  update, so they are converged to 1e-11 K. The reported flows are damped averages and carry ≤0.004 t/h
  (heat, cold) and ≤0.006 m³/h (gas) of stopping error.
- The difference between the evaluator's exact-constant tight solve and R1 in temperatures (≤1.95e-3 K)
  comes entirely from the legacy 0.278 versus 1/3.6 t/h→kg/s factor in the exponent (MAIN.m:77, 195). With
  the factor reproduced, the difference falls to 1e-11 K.
- Every stopping-rule effect is below the paper's printed precision.

## 5. Findings beyond numerical residuals (classified)

| # | Class | Finding | Evidence | Impact |
|---|---|---|---|---|
| F1 | post-processing | Heat pipe loss `Q_loss_H = (|ΔTs| + |ΔTs|)·|m|·cp` counts the supply drop twice and omits the return drop | [F] MAIN.m:624; [R] reported 1.24210 MW vs physical 0.94594 MW (supply 0.59125 + return 0.35469) | The paper's "热损 1.242 MW, 3.144 %" (PDF p.10 [P]) equals the formula output. The physical value is 0.946 MW / 2.39 %. The IES134 baseline should report the physical loss and flag the paper figure |
| F2 | post-processing | Cold loss formula `abs(ΔTs + |ΔTr|)·m·cp` loses the sign | [F] MAIN.m:644; [R] reported +0.04640 MW vs physical −0.04644 MW | With −5 °C ambient the network gains cooling; the CCHP_C < load relation (7.9326 < 7.979) is correct. Only the loss column is wrong |
| F3 | labels | `WT1_P_E/WT1_Q_E` read gen row 2 = bus 111 (CCHP, Edata.m:130); `CCHP_P_E/CCHP_Q_E` read row 3 = bus 19 (WT1+ES7, Edata.m:131) | [F] MAIN.m:565–568; [R] workspace WT1_Q_E = −5.684 is CCHP | Any downstream use of these names (plots, exports, the R1 RUN_NOTE wording) must swap them |
| F4 | model convention | Slack heat HS1 = cp·(m1 − m104)·(Ts1 − Tr1) ignores that CCHP water reaches N62 below 120 °C | [F] MAIN.m:391; [R] H7b +0.01767 MW, outlet 120.046 °C, heat balance gap −0.0184 MW | Small (0.05 % of load), but it is a real energy-balance gap. A Python baseline should use the enthalpy-exact slack |
| F5 | model vs paper | The gas pipe law is the GB 50028 medium-pressure Darcy form with Altshul λ(Re), not Weymouth | [F] MAIN.m:527–531; [P] PDF p.4; [R] §4.2 variants | "Same-case reproduction" must use the code law. Weymouth shifts pressures by up to 3.9 kPa |
| F6 | constant/convention | Re = ρ·v·d/uG while uG is commented as kinematic viscosity (m²/s) | [F] MAIN.m:480 vs 527 | ≤0.78 kPa, ≤1.76 m³/h. Keep the code convention for reproduction and note it as a known deviation |
| F7 | interpretation (open) | GB 50028's law uses absolute pressure. Medium-pressure A (0.2–0.4 MPa) is a gauge class, but whether P_GS = 300 kPa is gauge is not stated | [S]; [R] ≤6.5 kPa effect | Ask the data author if it matters; otherwise keep the code convention |
| F8 | numerical constant | 0.278 vs 1/3.6 (t/h → kg/s) in the temperature exponent | [F] MAIN.m:77, 195; [R] ≤1.95e-3 K | Negligible. Reproduce the 0.278 factor only for bit-level comparison |
| F9 | numerical | Stopping rule plus 50 % damping | [R] §4.7 | Negligible at printed precision |
| F10 | model regime | Altshul λ used in laminar flow (G5, Re = 1063) | [R] | Negligible |
| F11 | paper vs run | DS 8.9276 MW / 19.6364 Mvar printed vs 8.5346 / 19.8504 in the run; WT1 Q 5.82 vs 5.458; CCHP Q −5.701 vs −5.684; cold supply lower bound 6.89 °C printed vs 6.986 °C; CCHP cooling 7.934 vs 7.9326 MW; CCHP gas 3555.2 vs 3554.98 m³/h; Q load 18.271 vs 18.140 Mvar | [P] PDF p.9–10; [R] | The run is self-consistent (§4), so these are input or version differences between the paper and the Demo, or typos (6.89 vs 6.98) [S]. They are not solver errors |
| F12 | info | The heat loop flow law uses G = 1/(S·m) without abs, together with a direction swap | [F] MAIN.m:160–165, 183 | No error in the converged R1 state: the signed loop law holds to 1.4e-11 |

## 6. Paper §5.1 headline values vs R1 (context)

| Quantity | Paper [P] (PDF p.9–10, Table E1 p.32) | R1 [R] | Match at printed precision? |
|---|---|---|---|
| V range | 0.976–1.0 p.u. | 0.97625–1.0 | yes |
| Gas pressure range | 275.6–319.8 kPa | 275.616–319.803 | yes |
| Ts / Tr heat | 117.39–120 / 69.06–70 °C | 117.3945–120 / 69.0630–70 | yes |
| Ts / Tr cold | 6.89–7 / 11.98–12 °C | 6.9864–7 / 11.9829–12 | Tr yes; Ts lower bound no |
| Line losses | 1.145 MW / 1.48 Mvar | 1.14386 / 1.48358 | yes |
| DS output | 8.9276 MW / 19.6364 Mvar | 8.53459 / 19.85042 | no |
| CCHP electric | 14.178 MW, absorbs 5.701 Mvar | 14.17727 MW, −5.68438 Mvar | P yes; Q no |
| WT1 reactive | 5.82 Mvar | 5.45755 | no |
| GS1 / P2G / CCHP gas | 3925 / 168.5 / 3555.2 m³/h | 3924.78 / 168.51 / 3554.98 | first two yes; third 0.22 off |
| HS1 / heat loss | 19.506 MW / 1.242 MW (3.144 %) | 19.5065 / reported 1.2421; physical 0.9459 (2.39 %) | HS1 yes; loss equals the formula output, not the physics (F1) |
| CCHP cooling | 7.934 MW | 7.93257 | 0.0014 off |

## 7. Limits (what this does NOT show)

1. **Same inputs.** All tables and loads come from the run's workspace. A data-mapping error made before
   solving (for example a wrong P/Q row or node mapping) would not appear here. That belongs to the
   data-alignment audit.
2. **Not an independent truth.** "Own tight solve" means the same equations solved by different code.
   Agreement shows numerical consistency, not physical validity. Physical validity questions are in F5–F7.
3. **pandapower lineage.** pandapower is algorithmically close to MATPOWER (PYPOWER lineage). Its
   agreement proves the case conversion, not algorithmic independence.
4. **Scope.** One operating point (abc = 1). The other abc rows, the 2026-10-10 configuration data, and the
   deferred CCHP non-convergence cases were not evaluated.
5. **Standard not verified online.** The GB 50028 formula and constants are recalled. The constant is
   re-derived from first principles, but the code text was not retrieved online.

## 8. Proposed acceptance gates for the IES134 baseline (derived from R1) [S]

Accept a baseline steady state when all of the following hold:
- Electric: max nodal |ΔP|, |ΔQ| ≤ 1e-6 MW.
- Gas: node balance ≤ 1e-2 m³/h, and pipe-law equivalent ΔP error ≤ 1e-4 kPa.
- Heat/cold: continuity ≤ 1e-2 kg/s; temperature-law and mixing residuals ≤ 1e-2 K; load and source power
  identities ≤ 1e-3 MW; global balance ≤ 1e-3 × load, using the enthalpy-exact slack.
- Coupling identities ≤ 1e-9 relative.

R1 passes every gate. The smallest margin is the heat global balance computed with the legacy HS1 formula:
−0.0184 MW, or 4.8e-4 of load, passes the 1e-3 gate but would fail a 1e-4 gate. With the enthalpy-exact
slack the balance is 2.1e-5 of load. Losses must be computed physically, not with MAIN.m:624/644.

## 9. File index

- `evaluator_report.md` (this file) and `evaluator_independence_log.md`.
- `tables/`: residual_summary.csv, electric_bus.csv, electric_branch.csv, gas_node.csv, gas_pipe.csv,
  heat_node.csv, heat_pipe.csv, cold_node.csv, cold_pipe.csv, coupling_identities.csv,
  coupling_device_map.csv, global_balance.csv, stopping_rule_R1_vs_tight.csv, summary.json, pytest.log,
  run_eval.log.
- `R1tight_octave/`: legacy_ws_tight.mat, MAIN_tight.diff, octave.log, RUN_NOTE.md.
- Code: `<ROOT>/ai4r-ies134/evaluator/` (pyproject.toml, ies134eval/*.py,
  tests/*.py).
