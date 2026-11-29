<!-- Saved verbatim by the parent session from the subagent's structured return (subagents could not write .md files). -->

# IES134 applicability of the 2019 static-voltage-stability method: feasibility study

## Front matter

- **Date and step.** 2026-10-25. This is step 3 of the user's method order (IES134 applicability / migration) [U], done early as a feasibility check.
- **Locations.**
  - Output dir: `design_claude_2026-10-25/experiments/ies134_vsi/`.
  - Code: `ai4r-ies134/methods/ies134_vsi/`.
  - Server run dir: `gpu-host:~/code/ai4r-ies134/runs/ies134_vsi/` (244 job dirs, 60 MB). Each job dir holds `MOD_NOTE.txt`, `spec.json`, `legacy_ws.mat` and `octave.log`.
- **Status statement.**
  - Only job `base` is the legacy case (unmodified Demo, abc=1, rerun on gpu-host).
  - Every other job is a derived case. Its input arrays were changed in a scratch copy. MAIN.m and every numerical line stay byte-identical.
  - DC-EBM (§2.6) is a new labelled derived control case. It is never "the IES134 case".
  - The numpy and MATPOWER index codes are two implementations of the same formulas on the same states. Their agreement checks the arithmetic, not physical truth.
- **Evidence classes.** [F] file, [U] user, [P] paper, [S] inference, [R] our run, [W] web.
- **Path conventions.** Paths are relative to `<ROOT>/`. `MAIN` = `Demo/多能流计算/MAIN.m`. `spec` = `design_claude_2026-10-25/audit/paper2019/paper2019_reproduction_spec.md`. `DI-xx` = the register in `audit/demo/demo_static_audit.md`.

---

## 0. 结论摘要

1. **结论：DEGENERATE（原样 IES134，abc=1）。** 若想让多能项起作用，须走 NEEDS_CONTROL_CHANGE。但即使改了控制，J_r 仍是经典 QV 降阶雅可比，J_R 只等价于"带多能负荷增长方向的经典指标"。

2. **结构原因 [F][S][R]。** 现有控制下，没有任何热、气、冷方程依赖电网 θ、V：
   - 电网平衡节点是上级电网 DS。
   - CCHP 以热定电，热出力固定 10 MW。
   - P2G 用输入功率 3 MW。
   - EB/GB/EC/TS 均为给定量，各网各有平衡节点。

   因此统一雅可比是块上三角，2019 式 (22) 的修正项全部乘到零块上，J_r 严格等于经典 QV Schur 补。数值上：
   - 热负荷扰动（52 个 FD 加 8 个爬坡点）对电网状态的差值严格为 0.0。
   - 气负荷爬坡同样为 0.0 [R data/invariance.json]。

3. **唯一非零的跨能流块 [R]。**
   - 路径：冷网平衡 CCHP → CCHP 电出力 → PV 母线 111 的 P。
   - 灵敏度：∂CCHP_E/∂C = 0.6667 = η_E/(η_Q·COP)。
   - 它只在"冷负荷随电负荷同步增长"的假设下进入 J_R，使 σ_min(J_R) 增加 +0.16%（0.10868 → 0.10885）。

4. **R1 点指标 [R]。** numpy 极坐标实现与 MATPOWER makeJac 在 211 个运行点上的最大相对差 ≤1.8e-12。

   | 指标 | ∂V | V∂V |
   |---|---|---|
   | σ_min(J_PF)（218 阶） | 0.04107 | 0.04106 |
   | σ_min(J_r)（108 阶） | 0.23275 | 0.22956 |
   | σ_min(J_R0)（只含 M_{P→Q}） | 0.10868 | 0.10655 |
   | σ_min(J_R)（含冷项） | 0.10885 | – |
   | σ_min(J_R)（DC-EBM 热项，假设性） | 0.08139（−25%） | – |

   这些是 10 kV、100 MVA 基准下的局部矩阵性质，不可与 2019 的 6.13 比较，也不是 MW 裕度。

5. **爬坡与鼻点 [R]。** 运行点由 legacy 引擎在 gpu-host 求解，鼻点由 MATPOWER CPF 独立确定。

   | 场景 | 鼻点 k | 备注 |
   |---|---|---|
   | 全部电负荷等比 | 5.07 | runpf 收敛至 5.06，5.10 失败；V=0.9 在 k=3.38 |
   | N55 支线（含 105=N129） | 13.6 | V=0.9 在 k=4.86 |
   | 电热冷气同步（原控制） | 5.54 | 比纯电 +0.46，来自 CCHP 冷项 |
   | 同步 + DC-EBM 不封顶 | 2.64 | 压力测试构造 |
   | 同步 + DC-EBM 按 EB 额定 2.8+1.4 MW 封顶 | 5.37 | – |

   其他约束早得多就已越限：
   - 线路热稳定：基态已有 11 条超表 B1 容量（DI-24）；k=2 时 34 条；V=0.9 时约 55 条，最大负载约 870%。
   - 气网：同步增长下 k≈2.25–2.5 时压力平方变负（复数压力），legacy 不报错。
   - WT1 无功：按 Demo ±50 Mvar 在 k≈2.9 越限；按 ±15.8 Mvar 的容量假设在 k≈1.5 越限。

   IES134 的电压崩溃裕度远在其他物理约束之外。

6. **J_r 与 J_R0 指向不同弱区 [R]。**
   - J_r 最弱模态始终在电气距离最远的 N39–N43 支线（N97/N43/N100/N42/N102），即全网等比增长时的崩溃区。
   - J_R0 在中等负荷时指向电压最低的 N55 支线（N129），接近鼻点才转到 N39–N43。
   - N55 支线加载到 k=6 时，σ_min(J_r) 几乎不变（0.2328 → 0.2322）。只看 J_r 会漏掉电压先越限的区域。

7. **让耦合有意义的最小控制改变（新标签算例）：DC-EBM。** EB1/EB2 承担边际热负荷，相当于电锅炉位于热网平衡节点，对应 2019 算例 1，J_Pm、J_PTr 非零。本研究已用 one-pass 引擎精确模拟。
   - 不封顶：热负荷进入电网，σ_min(J_R) 降 25%，鼻点 5.54 → 2.64。
   - 按配置容量 4.2 MW 封顶：耦合只存在于 k_H ≤ 1.10 的窄带；EB 饱和后耦合消失，等同"多能设备版 PV→PQ 切换"。鼻点只降 3%（5.54 → 5.37）。
   - 局部 J_R 多能项（−25%）显著高估了容量受限下的实际裕度变化（−3%）。

8. **建议。**
   - 只有在用户接受标签化派生控制（建议 DC-EBM-cap）时，IES134 上的 2019 方法研究才有意义；研究问题见 §5.5。
   - 否则 IES134 部分的诚实结论是"退化为经典 QV/J_R0 分析、且被热稳定约束主导"（本报告已给出）。此时 240 分钟应优先用于 2019 9–6–7 原算例。

---

## 1. Inputs, scope, labelling

### 1.1 What was read

- spec §2–§5 and §12.5. This covers equations, J_r/J_R, the generic definitions J_r⁻¹=E_VᵀJ⁻¹E_Q and J_R⁻¹=E_VᵀJ⁻¹T, and the (a)–(d) ablation.
- The demo audit: DI-28 coupling order, DI-12/13/14 device paths, DI-24 ratings, DI-25 Q limits, DI-18 execution gaps.
- The evaluator report and code (`ai4r-ies134/evaluator/ies134eval/electric.py`, `legacy_io.py`).
- The R1 workspace `experiments/R1_abc1_octave/legacy_ws.mat`.
- MAIN.m and the data files, read only for line references.

### 1.2 User boundaries respected [U]

- The scope is the step-3 feasibility check only.
- E112 is open, as received.
- The CCHP initial-value issue is untouched. No CCHP_H change was made; the cold ramp changes the cold load, not the CCHP set point.
- No given power was changed while still calling the case legacy.

### 1.3 Derived-case labels

| Label | Change (input arrays only) | Control |
|---|---|---|
| base | none (legacy abc=1) | legacy |
| A | `mpc.timeloadP/Q(1,:)` × k for all 58 electric load buses, constant pf | legacy |
| B | the same for the 6 load buses of the N55 lateral (N125–N130 = buses 101–106) | legacy |
| C | `time_hload(1,:)` × k_H | legacy |
| Cc | `time_cload(1,:)` × k_C | legacy |
| G | `time_gload(1,:)` × k_G | legacy |
| D1 | EB1/EB2 heat = s × local heat load (N103 2.0 MW, N122 1.3 MW); EB electric = heat/0.95 | legacy with non-zero EB set points |
| D2 | C plus EB1/EB2 supplying 90 % of their local heat | legacy with non-zero EB set points |
| D3 / D3c | C plus EB electric = ΔHS1/0.95, EB heat column 0 (§2.6). D3 uncapped, D3c capped at 2.8+1.4 MW | derived control DC-EBM |
| E | A+C+Cc+G at the same k (all-carrier growth) | legacy |
| E3 / E3c | E plus DC-EBM, uncapped / capped | derived control DC-EBM |
| FDc / FDh | +5 % on one cold / heat load node (finite-difference sensitivities) | legacy |

---

## 2. Mapping the 2019 unified formulation onto IES134 (task 1)

### 2.1 Devices and control modes at abc=1

| Device / role | Location | Control in the Demo | Evidence |
|---|---|---|---|
| Electric slack DS (upstream grid) | bus 1 = N1, type 3, V=1.0, ±100 Mvar | slack | [F Edata.m:13, 129] |
| WT1+ES7 | bus 19 = N19, PV, V=1.0, ±50 Mvar, P = 26.196−3 MW | PV | [F Edata.m:31, 131; MAIN:442–445] |
| CCHP (electric) | bus 111 = N64, PV, V=1.0, ±50 Mvar | P = CCHP_E | [F Edata.m:123, 130; MAIN:441] |
| Other WT/PV/ES | generators at PQ buses | fixed P | [F MAIN:442–447] |
| CCHP heat | heat node 104 = N64, fixed 10 MW | heat-led | [F Hdata.m:108; MAIN:402] |
| CCHP cold | cold node 1 = N64 | cold-network slack | [F MAIN:109] |
| CCHP chain | Q_T=(C/COP+H/η_H)/η_Q; E=0.4·Q_T; G=Q_T·1000/LHV | algebraic | [F MAIN:416–430] |
| HS1 | heat node 1 = N62 (N62 has no electric bus) | heat slack | [F Hdata.m:5; MAIN:391] |
| HS2 | N58, 10.001 MW | fixed | [F Hdata.m:55] |
| GS1 / GS2 | GS1 = N62 at 300 kPa; GS2 = N54 fixed injection | pressure slack / fixed | [F MAIN:478] |
| P2G | bus 110 load 3 MW | gas output computed from the input `bus(110,3)`, not from PF results | [F MAIN:453, 463–466, 487] |
| EB1/EB2 | heat nodes 77/95, buses 79/98 | given, 0 at abc=1 | [F EB_GB_TS_EC.m:5–6; MAIN:137, 451] |
| GB | ports permuted (DI-12); gas not in the solve vector (DI-13) | given, 0 | [F MAIN:138, 490–492] |
| EC / TS | – | given, 0 | [F MAIN:31, 137, 452] |
| Pumps, compressors | – | not modelled | [F MAIN; DI-27] |
| Configured capacities (not used by the code) | CCHP 20 MW electric / 22.5 heat / 30 cold; EB1 2.8, EB2 1.4 MW; P2G 500 m³/h; EC1 4, EC2 3 MW | – | [F planning/round2_2026-10-25/IES134_configuration_2026-10-10.xlsx, sheet 耦合设备配置] |

### 2.2 Dependency graph and block pattern

**Order.** The legacy code runs one pass: cold → heat → CCHP algebra → electric → P2G → gas [F MAIN:11–551; DI-28].

**Two consequences:**
- Everything that enters the electric case is either an input or a function of cold and heat only. CCHP_E depends on CCHP_C and the fixed CCHP_H.
- Nothing computed by runpf is read later. P2G reads the input `E_data.bus(110,3)` [F MAIN:463].

**Block pattern** of the unified Jacobian (rows = equations, columns = state groups):

```
             e(θ,V)   g(Π)   h(ṁ,Ts,Tr)   c(ṁ,Ts,Tr)
ΔP,ΔQ      [ J_ee     0      0            J_ec ]   J_ec ≠ 0 only in the P-row of bus 111 (CCHP_E ← CCHP_C)
Δf         [ 0        J_gg   0            J_gc ]   J_gc ≠ 0 only in the row of gas node 100 (CCHP_G ← CCHP_C)
Δφσ,ΔT     [ 0        0      J_hh         0    ]   heat isolated (CCHP_H fixed, HS1 slack)
cold       [ 0        0      0            J_cc ]
```

**Numerical evidence** [R data/invariance.json]. Each entry is the maximum absolute difference against base, on the same host, compared as exact floats.

| Perturbation | Effect on the electric state (max \|ΔVm\|, \|ΔVa\|, \|ΔPg\|, \|ΔQg\|) |
|---|---|
| Heat ramp C (8 jobs, k_H 0.5–3.0) | 0.0, 0.0, 0.0, 0.0 |
| Heat FD (53 jobs) | 0.0 for all four |
| Gas ramp G (3 jobs) | 0.0 for all four |
| Cold ramp Cc (6 jobs) | 1.0e-3 p.u., 5.6°, 13.3 MW, 11.1 Mvar |
| Cold FD (5 jobs) | 3.0e-5 p.u., 0.12°, 0.27 MW, 0.22 Mvar |

In the other direction, the electric ramps A (20 runpf-success jobs) and B (9 jobs) leave every heat, cold and gas state (Ts/Tr/ṁ/HS1, cold Ts/ṁ/CCHP_C, gas P/f/CCHP_G) with a difference of exactly 0.0.

### 2.3 Block-by-block mapping (2019 eq. 18 conditions from spec §2.5 lines 116–123 [P])

| 2019 block | 2019 condition | IES134 device / situation | abc=1 | With non-zero EB/GB set points | Derived control that would activate it |
|---|---|---|---|---|---|
| J_Pθ, J_PV, J_Qθ, J_QV | always | electric network | nonzero, 218×218 | same | – |
| J_PΠ | electric compressor | no compressor | 0 | 0 | P2G as gas balancing (row of bus 110) |
| J_Pm, J_PTʳ (heat) | EB or pump at the heat slack | HS1 is a boiler with no electric bus; EB set points sit at load nodes; pumps not modelled | 0 | 0 (set points are constants) | DC-EBM (rows of buses 79/98) |
| J_P(ṁ,Tʳ)_cold | electric device at a thermal slack (no cold network in 2019) | CCHP = cold slack → CCHP_E → P at PV bus 111 | nonzero, one row | same | EC as cold slack would add rows 60/107 |
| J_fθ, J_fV | gas-fired electric slack | slack is the grid | 0 | 0 | CCHP as electric balancing (islanded only) |
| J_f,cold | – | CCHP_G at gas node 100 | nonzero, one row | same | – |
| J_fm, J_fTʳ (heat) | gas boiler at the heat slack | HS1 fuel not on the gas network; GB given and faulty (DI-12/13) | 0 | 0 | GB as heat slack, after fixing DI-12/13 |
| J_φθ, J_φV | electric-led CCHP | CCHP is heat-led, fixed | 0 | 0 | CCHP electric-led and electric-balancing (needs an outer loop, DI-28) |

**Consequences for the 2019 coefficients:**
- M1 = 0.
- M2 = M3 = 0 for heat.
- The corrected M4 (from spec §3.2) is 0 for heat.
- The cold analogues of M2 and M4 are nonzero in the bus-111 row.
- J_Fθ = J_Qθ and J_FV = J_PV, because every correction term contains J_φθ, J_φV, J_fθ or J_fV.

### 2.4 State and equation counts

Convention: spec §6.4. Source: `structure_counts.json` [R].

| Network | Topology | States |
|---|---|---|
| Electric | 111 buses, 111 branches (one ring N1-…-N27-N28-N30-N1); 1 slack, 2 PV, 108 PQ | 110 θ + 108 V = 218 |
| Gas | 100 nodes, 103 pipes, 4 loops | 99 Π |
| Heat | 104 nodes, 104 pipes, 1 loop, 3 sources | 104 ṁ + 101 Ts + 101 Tr = 306 |
| Cold | 9 nodes, 8 pipes, tree | 8 ṁ + 8 Ts + 8 Tr = 24 |

**Totals:**
- Unified electric–gas–heat system: 110θ+108V+99Π+104ṁ+101Ts+101Tr = **623**.
- With cold (needed because CCHP_E depends on the cold slack): **647**.
- J_r and J_R are 108×108. They grow to 109/110 after PV→PQ switching at buses 19/111.
- For comparison, the 2019 case-1 decomposition is 33 = 8+6+5+6+4+4.

### 2.5 What actually has to be computed

**J_r.** Write x = (e, y) with y the non-electric states. Since J_ye = 0:
- J_r⁻¹ = E_VᵀJ⁻¹E_Q = (J_ee⁻¹)_{V,Q}.
- So J_r is exactly the classical Schur complement J_QV − J_QθJ_Pθ⁻¹J_PV [S].

**J_R.**
- J_R⁻¹ = E_VᵀJ_ee⁻¹(T_e − J_eyJ_yy⁻¹T_y) [S].
- The multi-energy content is therefore only an effective electric right-hand side: the change in a device's electric injection caused by a non-electric RHS change. Here it is obtained by finite differences of the legacy thermal solver.
- The 306-state heat Jacobian is not needed for J_r or J_R on IES134. It would only be needed for δ_min of the full matrix, which is unit-dependent and not reproducible anyway (spec §4).
- This stays true under DC-EBM, because J_he = 0 still holds.
- Hence J_r of IES134 remains classical under every control in which the grid is the electric slack [S]. Only J_R can carry multi-energy content, and only through the load direction T.

**T terms.** Convention: injection; column j = RHS response to unit ΔQ injection at PQ bus j.

| Term | Definition | Assumption / status |
|---|---|---|
| T0 = [M_{P→Q}; I] | cotφ_j = P/Q of the load at base; P2G bus 110 and EB excluded; 57 nonzero entries, range 2.39–3.11 | spec A-M1 (constant pf) |
| T_cold | P-row of bus 111 gets −(∂CCHP_E/∂C_k)·C_k/Q_j for the bus j co-located with cold load k. Pairs: N84, N131, N132, N133 with C/Q = 1.09, 3.22, 3.21, 7.07 | A-IES-M1: co-located non-electric loads grow with the electric load at a constant energy-mix ratio, the analogue of constant pf |
| T_heatEBM | P-rows of buses 79/98 get +w·(∂HS1/∂H_k)·H_k/(Q_j·η_EB), w = 2/3 and 1/3 by capacity. 51 co-located heat loads, H/Q median 2.86 (range 1.01–5.63) | zero under legacy control; nonzero only under DC-EBM |
| T_gas | – | zero under every control considered |
| T_ebloc | 0.9·H/(Q·η) at the EB's own bus | D1/D2 set-point following |

**FD sensitivities** [R data/sens.json]:
- ∂CCHP_E/∂C_k = 0.66666 at all four cold nodes, which equals 0.4/(0.5·1.2). ∂CCHP_C/∂C_k = 0.99999.
- ∂HS1/∂H_k = 0.9996 ± 0.0065 (range 0.985–1.013). Uniform-direction check: 1.00034, against 0.99878 from the sum of columns. The ±1.5 % scatter is noise from the legacy stopping rule.

### 2.6 DC-EBM definition and emulation

**Definition.**
- Electric boilers supply the marginal heat; the HS1 boiler is frozen at its base output of 19.507 MW.
- P_EB = (HS1(k) − HS1(1))/η_EB, with η_EB = 0.95 (system paper Table C3 gives 0.95–1).
- The EB is fed at bus 79 (N103) and bus 98 (N122), split 2:1 by capacity.

**Emulation.** The emulation is exact because the heat solve does not depend on electric quantities [S]:
1. Take HS1(k) from the legacy run with the same heat and cold loads.
2. Enter P_EB as the EB electric input `EB(:,4)`, with EB heat `EB(:,3)` = 0.

**Geometry and side effects.**
- Thermally the EB sits at the HS1 station (N62); electrically it is fed at N103/N122. N62 has no electric bus, so this geometry is fictitious. It is stated as part of the case definition.
- The EB heat path is bypassed entirely, so DI-14 does not apply. No GB path was used, so DI-12/13 do not apply.

**Capped variant (DC-EBM-cap).** The EB saturates at 4.2 MW electric, i.e. ΔHS1 = 3.99 MW at k_H = 1.103. Beyond that, HS1 covers the rest.

---

## 3. Indices at the R1 point (task 2)

### 3.1 Values (base job = R1 state; `r1_indices.json`)

| Index | Order | ∂V | V∂V | Note |
|---|---|---|---|---|
| σ_min(J_PF) | 218 | 0.041066 | 0.041061 | cond(J) = 6656 |
| σ_min(J_r) | 108 | 0.232746 | 0.229555 | 2nd singular value 0.2825 |
| σ_min(J_R0), only M_{P→Q} (ablation a) | 108 | 0.108680 | 0.106548 | J_R0/J_r = 0.467; 2019 case 1 had 0.68 (3.95/5.80) |
| σ_min(J_R), + cold/CCHP (b) | 108 | 0.108850 (+0.16 %) | 0.106710 | the only nonzero multi-energy term under legacy control; requires A-IES-M1 |
| σ_min(J_R), + heat via EB (c), DC-EBM only | 108 | 0.081395 (−25.1 %) | 0.080065 | hypothetical at R1 |
| σ_min(J_R), all (d) | 108 | 0.081452 | 0.080121 | gas term = 0 |
| σ_min(J_R), EB local following (D1/D2) | 108 | 0.106353 (−2.1 %) | – | set-point coupling only |

### 3.2 Implementations and agreement

**numpy** (`vsi_core.py`):
- Ybus comes from the clean-room evaluator.
- The Jacobian uses the classical polar element formulas, not MATPOWER's complex-matrix dSbus_dV.
- Checked against a central finite difference: relative error 1.1e-9.

**MATPOWER**: `makeJac` in Octave 10.3 with MATPOWER 8.1 on gpu-host (`vsi_octave_indices.m`).

**Agreement** over 211 converged points: every σ_min agrees to ≤1.8e-12 relative, and bus orderings are identical (`agreement_numpy_vs_matpower.csv`).

**Formula checks** (S4/S5 analogues):
- Generic J_r vs closed form: ≤1.0e-13.
- Generic J_R0 vs closed form (I − J_QθJ_Pθ⁻¹M)⁻¹J_r: ≤7.2e-14.
- log det J = log det J_Pθ + log det J_r: ≤1.0e-12.

**Cross-host check.** The gpu-host base run reproduces R1 (computed on compute-host) to ≤1.1e-9 in every state and 2.2e-14 p.u. in V. It is not bitwise identical because the CPU/BLAS differ.

### 3.3 Weakest-mode locations (largest entries of the smallest right singular vector)

| Point | J_r weakest mode | J_R0 weakest mode | min-V bus |
|---|---|---|---|
| R1 | N97, N43, N100, N42, N102 (≈0.21 each): the N39–N43 lateral with spurs N95/N97/N100/N102 | N129, N130, N127, N57, N128: the N55 lateral | N129 |
| A k=3 | N39–N43 lateral | N55 lateral | N129 |
| A k=4.5 | N39–N43 lateral | N100, N97, N43, N102, N95 | N129 |
| A k=5.06 (nose 5.07) | N39–N43 lateral | N39–N43 lateral | N100 |
| B k=6 | N39–N43 lateral (σ 0.2322, unchanged) | N55 lateral | N129 |
| B k=8–12 | switches to the N55 lateral | N55 lateral | N129 |
| E3 k=2.6, D3 k=3 | N39–N43 lateral | N39–N43 lateral | N129 / N103 |

**Two weak areas** [S]:
- The **N55 lateral** is the voltage-magnitude-limited area. It reaches 0.9 p.u. first, and the drop there is dominated by P·R.
- The **N39–N43 lateral** sits at the end of the long N1–N8 trunk and its 240 mm² cables, with 25–35 mm² spurs (E73, E76, E78). It has the largest Thevenin reactance and is where the uniform-growth collapse happens.

**What each index sees:**
- J_r (pure QV stiffness) always points to the collapse area.
- J_R0, which includes the constant-pf P co-variation, points to the voltage-limited area until near the nose.
- IES134 R/X ranges 0.55–7.25 (median 1.54) [F Table B1].

### 3.4 Scale

- σ_min(J_r) = 0.23 here versus 6.13 in 2019 case 1 [P]. These are not comparable.
- IES134 is a 10 kV cable network on a 100 MVA base, with impedances of 0.005–0.6 p.u. and loads of about 0.005 p.u. per bus.
- σ_min is a local matrix property, not an MW margin.

---

## 4. Load-ramp study (task 3)

### 4.1 Harness

**Scenario generation.** `scenarios.py` makes a scratch copy of `legacy/demo_mef` per job and appends assignment statements to the data functions. For EB_GB_TS_EC.m the statements go before the final `end`. Example from `mod_notes/A_elec_2.000.MOD_NOTE.txt`:

```
mpc.timeloadP(1,:) = 2.0*mpc.timeloadP(1,:);  % [VSI-DERIVED]
mpc.timeloadQ(1,:) = 2.0*mpc.timeloadQ(1,:);
```

MAIN.m is untouched.

**Execution.** `run_jobs.sh` runs the unchanged `run_legacy_demo.m` with:
- a private TMPDIR and a private scratch copy per job;
- a 900 s timeout, because the gas loop has no iteration cap (DI-18);
- single-thread BLAS;
- `xargs -P` with 28 parallel jobs, later 8–10 because another agent was running 24 Octave jobs on the host.

Totals: 244 jobs, 211 with runpf success, about 20 s per job.

**Collection.** `collect.py` adds the checks that are missing from the legacy code:
- runpf success;
- heat and cold convergence and NaN;
- gas NaN and complex pressures;
- branch loading against the Table B1 ratings;
- numpy indices.

**Nose location.** `vsi_cpf.m` runs MATPOWER runcpf on the electric part (a derived analysis) with three Q-limit sets:
- none;
- given (Edata ±50, slack ±100);
- cap (assumed capabilities: WT1+ES7 ±15.78 Mvar, i.e. 48 MW at pf 0.95; CCHP ±12.39 Mvar, i.e. 20 MW at pf 0.85).

**Outputs.**
- `ramp_points.csv` (every point, every flag, every index).
- `cpf_summary.csv`.
- Figures: `figs/fig1_electric_ramps.png` (min V, σ(J_r), σ(J_R0) and the overload count vs k, with CPF noses), `fig2_heat_ramps.png`, `fig3_JR_ablation.png`, `fig4_cold_ramp.png`.

### 4.2 (a) Uniform electric scaling (A)

| k | runpf | min V (bus) | P slack (MW) | Q19 (Mvar) | overloads / max loading | σ(J) | σ(J_r) | σ(J_R0) | σ(J_R) cold |
|---|---|---|---|---|---|---|---|---|---|
| 1 | ✓ | 0.9762 (N129) | 8.5 | 5.5 | 11 / 1.75 | 0.0411 | 0.2327 | 0.1087 | 0.1089 |
| 2 | ✓ | 0.9471 | 59.0 | 27.3 | 34 / 3.34 | 0.0367 | 0.2265 | 0.0950 | 0.0953 |
| 3 | ✓ | 0.9141 | 116.5 | 53.6 | 44 / 6.77 | 0.0308 | 0.2151 | 0.0769 | 0.0774 |
| 3.5 | ✓ | 0.8956 | 149.3 | 69.5 | 55 / 8.75 | 0.0271 | 0.2057 | 0.0662 | 0.0668 |
| 4.5 | ✓ | 0.8507 | 231.7 | 112.3 | 79 / 13.8 | 0.0165 | 0.1648 | 0.0383 | 0.0391 |
| 5.0 | ✓ | 0.8159 | 303.1 | 153.9 | 91 / 18.2 | 0.0058 | 0.0834 | 0.0129 | 0.0132 |
| 5.06 | ✓ | 0.8000 (N100) | 324.2 | 167.2 | 91 / 19.6 | 0.0023 | 0.0381 | 0.0050 | 0.0051 |
| 5.10–5.40 | ✗ (6 points) | – | – | – | – | – | – | – | – |

**CPF results:**
- No Q limits: nose 5.071; V=0.9 at k=3.385.
- Given limits (±50, never enforced by the legacy code, DI-18/25): bus 19 switches PV→PQ at k=2.875 and bus 111 at 4.429; nose 4.887.
- Cap limits: switches at 1.495 and 2.436; the CPF terminates at the slack's 100 Mvar limit at 4.097, which is not a nose.

**Index behaviour.**
- All σ_min fall monotonically and reach ≈0 at the nose.
- σ(J_R0) falls faster than σ(J_r): −29 % vs −8 % by k=3.

**Physical admissibility.** Thermal limits bind first: 11 overloads at the base point (DI-24), and at the nose a 10 kV substation supplies 330 MW. The collapse point lies far outside any admissible region.

### 4.3 (b) Weakest lateral (N55 subtree, containing bus 105 = N129)

- The lateral carries 4.82 MW at base and has no generation.
- V=0.9 is reached at k=4.86.
- CPF nose: 13.6 (no limits), 11.9 (given), 9.5 (cap).
- Legacy runpf converges up to k=12 (min V 0.676) and fails at k=14.

**Index behaviour.**
- σ(J_r) stays flat (0.2327 → 0.2322) up to k=6, while min V drops to 0.874. After that its weakest mode switches to the N55 lateral (0.217 at k=8, 0.133 at k=12).
- σ(J_R0) falls steadily: 0.1087 → 0.0828 (k=6) → 0.0368 (k=12).
- The V∂V and ∂V forms of J_r diverge at low voltage: 0.2166 vs 0.2322 at k=6, and 0.097 vs 0.133 at k=12.

### 4.4 (c) Heat ramp (C), cold ramp (Cc), gas ramp (G)

**Heat (C), k_H = 0.5–3.0.**
- The electric state is bitwise identical at every point.
- HS1 runs from 0.213 to 96.67 MW, about 38.6 MW per unit k_H.
- All heat solves converge (Iter_H ≤ 19). The minimum heat supply temperature Ts rises from 116.5 to 119.3 °C.
- **Answer to task 3c:** under CCHP heat-led control with HS1 as slack, heat-load changes never reach the electric network.
- Side finding: HS1 reaches 0 at k_H ≈ 0.49, because HS2 + CCHP = 20 MW exceeds load plus losses. Below that point the slack would have to absorb heat, and the legacy code does not flag it.

**Cold (Cc), k_C = 0.5–3.5.**
- CCHP_E = 8.859 + 0.6667·CCHP_C, rising from 11.52 to 27.48 MW. It exceeds the 20 MW CCHP capacity at k_C ≈ 2.09.
- DS slack P falls from 10.9 to −2.1 MW; reverse flow starts at k_C ≈ 2.95.
- Changes are small: min V ≤ 1.4e-4 p.u., σ(J_r) ≤ −0.12 %, σ(J_R0) ≤ +0.8 %.

**Gas (G), k_G = 0.5–2.0.**
- The electric state is bitwise identical.
- Minimum gas pressure falls from 275.6 to 172.2 kPa at k_G = 2, below the 0.2 MPa class band.

### 4.5 (d) EB scenarios

**D1: EB share s of local heat.**
- For s = 0.25–0.9: P_EB up to 3.08 MW; min V 0.9762 → 0.9748; HS1 19.51 → 16.54 MW; σ(J_R0) −0.6 %; σ(J_r) unchanged.
- **At s = 1.0 the heat solve fails** (Iter_H = 100, MAX_mERROR_H = NaN). This is the DI-14 edge: zero net load at N103/N122. The electric solve still "succeeds" because it never reads heat results, but the combined state is invalid. This is a known-faulty path and is excluded from conclusions.

**D2: heat ramp, EB covering 90 % of local heat via set points.**
- At k_H = 3, the bus 79/98 loads are 6.71/5.71 MW and min V is 0.9718.
- Heat changes now reach the grid, but only through prescribed set points. All J blocks stay 0; it is equivalent to a P-only load increase at two buses.

**D3: DC-EBM uncapped.**
- P_EB = 10.2 / 40.6 / 81.2 MW at k_H = 1.25 / 2 / 3.
- min V = 0.837 at k_H = 3, at N103 (an EB port). σ(J_R0) falls 0.1087 → 0.0462.
- σ(J_r) stays flat up to k_H ≈ 1.5, then falls to 0.190.
- The EB power required is 3–20× the configured EB capacity.

**D3c: DC-EBM capped.**

| k_H | P_EB (MW) | min V | σ(J_r) | σ(J_R0) | σ(J_R) incl. heat term |
|---|---|---|---|---|---|
| 1.000 | 0 | 0.97625 | 0.232746 | 0.108680 | 0.081395 |
| 1.050 | 2.03 | 0.97544 | 0.232799 | 0.108310 | 0.080326 |
| 1.100 | 4.06 | 0.97463 | 0.232834 | 0.107769 | 0.079210 |
| ≥1.125 | 4.20 (saturated) | 0.97457 (frozen) | 0.232835 | 0.107726 | n/a (heat term vanishes; J_R = J_R(b)) |

The coupling band is k_H ∈ [1, 1.103]. Once the EB saturates, the coupling vanishes; this behaves like a PV→PQ switch for a multi-energy device.

### 4.6 (e) All-carrier growth: E, E3, E3c

| Case | CPF nose (none / given / cap) | k at V=0.9 | Legacy runpf last success | First other limit |
|---|---|---|---|---|
| A (electric only) | 5.071 / 4.887 / 4.097* | 3.385 | 5.06 | 11 overloads at k=1 |
| E (legacy control) | 5.535 / 5.229 / 4.266* | 3.407 | 5.52 | gas pressure goes complex at k ≈ 2.25–2.5 (min 97.1 kPa at 2.25) |
| E3 (DC-EBM uncapped) | 2.638 / 2.396 / 2.119 | 2.221 | 2.60 | EB at 65 MW at k=2.6 (bus 79 at 46 MW) |
| E3c (DC-EBM capped) | 5.372 / 5.073 / 4.142* | 3.328 | 5.30 | EB saturated from k ≈ 1.10 |

\* CPF terminated at the slack Q limit, not a nose.

**Reading:**
- E vs A: the legacy cold path raises CCHP_E by 5.32 MW per unit k and adds +0.46 to the nose.
- E3c vs E: the capped EB lowers the nose by 0.16 (−3 %).
- E3 vs E: the uncapped EB lowers it by 2.9 (−52 %). This is a stress construct, not an IES134 option.
- In E the gas network becomes infeasible between k = 2.25 and 2.5, yet the legacy loop still "converges" with complex pressures (a DI-18-type silent failure). Electric results are unaffected because gas is solved last.

### 4.7 J_R ablation (spec §12.5 adapted)

| Ablation | R1 σ_min | Along E (legacy) | Along E3 (DC-EBM) |
|---|---|---|---|
| (a) M_{P→Q} only | 0.10868 | baseline | baseline |
| (b) + cold/CCHP (A-IES-M1) | 0.10885 (+0.16 %) | +0.1 to +2.5 % above (a), gap growing near the nose | similar |
| (c) + heat via EB | legacy: identical to (a) (map is 0); DC-EBM: 0.08139 (−25 %) | not applicable | −25 % at k=1, −55 % at k=2.5 |
| (d) all (gas map always 0) | legacy: = (b); DC-EBM: 0.08145 | = (b) | ≈ (c) |

Only (c) under DC-EBM exceeds the assumption band. The band covers η_EB 0.95–1 (±5 %), the ±1.5 % FD scatter, and A-IES-M1 being on or off. Term (c) depends entirely on A-IES-M1 and on DC-EBM. It also overstates the capacity-limited effect: the local index moves −25 %, but the capped nose moves only −3 %.

### 4.8 Execution findings

1. **Runner path pitfall.** `run_legacy_demo.m` writes its context file next to `out_mat` and reloads it after `cd(demo_dir)` [F ai4r-ies134/adapters/octave/run_legacy_demo.m:11–13, 25]. A relative `out_mat` therefore fails after MAIN.m has run, with "unable to find file …ctx.mat". This was observed and rerun with absolute paths. Orchestration must pass absolute paths.
2. **MATPOWER 8.1 runcpf in Octave 10.3.** It fails with "eigs: DNAUPD did not find any eigenvalues". The cause is `eigs(J,1,'sr')` at runcpf.m:585 and pnes_master:360. A dense-eig shim on the CPF path only (`octave_shims/eigs.m`) fixes it. Any CPF work in the 240-min run will need it.
3. **Silent failures demonstrated.** Heat NaN (D1 s=1.0), complex gas pressure (E k≥2.5), negative heat slack (k_H < 0.49) and runpf failure (A k≥5.1). None is reported by the legacy code; `collect.py` flags all four.
4. **BLAS threads.** With unpinned numpy BLAS threads on the shared gpu-host host, one collection took more than 50 CPU-minutes. Pin OPENBLAS_NUM_THREADS.

---

## 5. Verdict and research question (task 4)

### 5.1 Verdict: DEGENERATE for the as-received IES134 (abc=1, legacy control)

- **J_r is exactly the classical QV reduced Jacobian.** All 2019 corrections need J_φθ, J_φV, J_fθ or J_fV, and all of these are 0. The invariance tests confirm this at exactly 0.0.
- **J_R equals J_R0 for any electric load direction.** The heat and gas maps are identically 0.
- **The single nonzero term is small and assumption-dependent.** The cold CCHP → bus 111 term exists only if cold load co-varies with electric load. It moves σ_min(J_R) by +0.16 % and the all-carrier nose by +0.46 (+9 %). A classical CPF with the right load direction captures the same effect.
- **δ_min of the 623/647-order J adds nothing.** The matrix is block-triangular, and its value is unit-dependent.
- Building a full unified heat/gas Jacobian "to apply the 2019 method to IES134" would therefore be a wrong turn.

### 5.2 Why not METHOD_APPLICABLE

| Criterion | IES134 legacy | Needed |
|---|---|---|
| A non-electric equation depends on θ or V | no (all differences 0.0) | yes, to change J_r |
| An electric injection depends on a non-electric state | only CCHP_E ← cold slack | yes, in a carrier whose loads move with the stress |
| Multi-energy control maps in the stress direction (2019 eq. 26) | none (only set points and slacks) | yes |
| PV→PQ events inside the admissible region | no (Q19 crosses 50 Mvar at k=2.9, deep in thermal overload) | – |
| Voltage limits bind before thermal limits | no (11 overloads at k=1) | – |

### 5.3 NEEDS_CONTROL_CHANGE: options, each a new labelled case

| Candidate | Activates | Feasible in the legacy engine? | Size at IES134 | Assessment |
|---|---|---|---|---|
| DC-EBM (EB1/EB2 as marginal heat balancers) | J_Pm, J_PTr in rows 79/98, so the heat map in J_R is nonzero | yes, exactly (two-pass set point) | capped ≤4.2 MW, band k_H ≤ 1.10; uncapped ~38.6 MW per unit k_H | **recommended**; maps 1:1 onto 2019 case 1 |
| P2G as gas balancing | J_PΠ (row 110) | needs an outer loop | ≤500 m³/h ≈ 8.9 MW electric | second candidate; not run |
| EC as cold balancing | J_P,cold (rows 60/107) | yes | about 1.75 MW electric | small |
| CCHP electric-led as electric balancing (islanded) | J_φθ, J_φV, J_fθ (would change J_r) | no (outer loop and a non-grid slack needed) | 20 MW | not a grid-connected IES134 mode |
| Electric pumps or compressors | – | adds devices not in the config | – | excluded (spec §14, "迁移时不凭空添加设备") |

Even under DC-EBM, J_r stays classical, and J_R becomes classical analysis with a multi-energy-derived load direction. That is legitimate, but it is not a new stability mechanism.

### 5.4 Warnings for the plan

1. **Skip the 306-state heat Jacobian for J_r/J_R on IES134.** The electric Jacobian plus device sensitivities is exact under the block structure. Build the full unified J only for the 2019 9–6–7 reproduction.
2. **Never report a voltage-stability margin on its own.** Always pair it with thermal and gas feasibility on the same trajectory: at R1, 11 branches are already over rating; under all-carrier growth gas becomes infeasible at k ≈ 2.25–2.5, against an electric nose at 5.5.
3. **Do not use the Demo Q limits for PV→PQ studies.** ±50 Mvar on 20–48 MW units is not physical (DI-25). Any PV→PQ study needs an explicit capability assumption.
4. **Report both ∂V and V∂V forms.** They differ by up to 27 % at low voltage.
5. **Do not rely on J_r alone.** It misses the voltage-limited N55 lateral; J_R0 is required for IES134 rankings.
6. **Label every multi-energy J_R result.** These terms depend on A-IES-M1 and on a control that IES134 does not have. Label them "derived case DC-EBM, assumption A-IES-M1".
7. **Account for device saturation.** Local indices ignore it: −25 % in the index becomes −3 % in the capped margin. Device-limit switching (EB capacity, CCHP 20 MW, Q capability) must be part of any margin claim.

### 5.5 Recommended RQ for one 240-min run

**Prerequisite.** The 2019 9–6–7 reproduction (spec T1–T6) comes first, per the user's method order [U]. Only after that, and only if the user accepts DC-EBM-cap:

> **RQ-VSI-134.** On the labelled derived case `IES134/DC-EBM-cap/abc1`, does the 2019 multi-energy J_R predict the weak area and the CPF-measured loadability change better than J_r and J_R0?
>
> The case keeps the legacy inputs, makes EB1/EB2 marginal heat balancers with capacities 2.8/1.4 MW and η_EB ∈ {0.95, 1.0}, and keeps CCHP heat-led with the cold slack. It uses all-carrier load growth with device-limit switching treated as the multi-energy analogue of PV→PQ: EB capacity, CCHP 20 MW, and an explicit generator Q-capability assumption.

**Inputs.** All exist already: `methods/ies134_vsi`, the legacy engine and the evaluator. The only user decisions needed are accepting DC-EBM-cap and a Q-capability assumption.

**Steps (20–40 min each):**
1. Freeze a case card with assumptions A-M1, A-IES-M1, η_EB and the Q capability.
2. Implement the J_R closed form for IES134 with the corrected M4 in its cold/heat analogues; cross-check against the generic E_VᵀJ⁻¹T to <1e-10 (S5).
3. Run an event-segmented CPF covering EB saturation and Q limits.
4. Run the (a)–(d) ablation on each segment.
5. Rank weak areas by J_r, J_R0, J_R and CPF participation, together with the V≥0.9 and thermal-limit points.
6. Sensitivity band: A-IES-M1 on/off, η_EB, FD step.

**Acceptance criteria:**
- numpy ↔ MATPOWER agreement ≤1e-10.
- Invariance tests remain exactly 0.0.
- Every derived case is labelled.
- An explicit statement of whether the multi-energy terms exceed the assumption band.
- Thermal and gas feasibility reported along the same trajectory.

**Expected outcome.** Inside the EB band the effect is large locally (−25 %) but bounded in margin (−3 %); outside the band the case reverts to classical analysis. A bounded or negative answer is a valid result.

**Fallback (no control change accepted).** The IES134 deliverable is this verdict: DEGENERATE, with classical QV + J_R0 + CPF + thermal-limit dominance, all documented here. No 240-min run is needed.

---

## 6. Limitations and open questions

- **One operating row.** Only abc=1 (2019-02-06 14:00) was run. abc=2–4 share the same control structure, so the structural verdict carries over [S] but the numbers do not.
- **CPF directions are linearised.** CPF is electric-only. For E/E3/E3c the directions use secant slopes: CCHP_E 5.319 MW and P_EB 40.61 MW per unit k, both close to linear. They are consistent with the legacy runpf points (E3: success at 2.60, failure at 2.65, CPF nose 2.638).
- **A-IES-M1 is our assumption.** The 2019 M-maps are described only verbally in the paper (spec §3.2). One heat load (N108, 0.12 MW) sits on a zero-load electric bus and cannot be mapped.
- **DC-EBM geometry is fictitious but exact as defined.** A heat slack physically at N103/N122 would need a movable heat slack; the legacy code hard-codes node 1 (DI-22).
- **FD noise.** Heat FD sensitivities carry ±1.5 % noise from the legacy tolerance. A tight-tolerance solve with the evaluator would remove it.
- **Not checked:** paper-style δ_min(J) of the full 623/647 matrix, the 2019 9–6–7 case, and MATLAB.
- **Open question for the user:** is DC-EBM-cap acceptable as a labelled derived case for the IES134 migration, or should the IES134 part stop at DEGENERATE?

---

## 7. Files and reproduction

### 7.1 Output dir (`design_claude_2026-10-25/experiments/ies134_vsi/`)

| File | Content |
|---|---|
| `ramp_points.csv` | every ramp point with all flags and indices |
| `cpf_summary.csv` | CPF noses and events |
| `r1_indices.json` | R1 indices |
| `agreement_numpy_vs_matpower.json`, `.csv` | implementation agreement |
| `structure_counts.json` | state counts |
| `data/final_summary.json` | 244 job summaries |
| `data/indices_numpy_final.csv`, `data/indices_octave.csv` | numpy and MATPOWER indices |
| `data/sens.json` | FD sensitivities and co-location map |
| `data/vsi_T.mat` | M_{P→Q} and T matrices in MATPOWER ordering |
| `data/cpf_results.json`, `data/cpf_params.json` | CPF inputs and outputs |
| `data/invariance.json` | invariance tests |
| `mod_notes/*.MOD_NOTE.txt` | example diffs for each derived-case type |
| `figs/fig1`–`fig4` | figures |

Total size: 2.3 MB.

### 7.2 Code (`ai4r-ies134/methods/ies134_vsi/`, sha256 prefixes)

| File | sha256 prefix |
|---|---|
| `vsi_core.py` | 690289ce |
| `scenarios.py` | 33b2e23d |
| `run_jobs.sh` | 4179ea06 |
| `collect.py` | 6d5d0e21 |
| `vsi_octave_indices.m` | 5de9df35 |
| `vsi_cpf.m` | 9ac06cf4 |
| `octave_shims/eigs.m` | c67d43ee |
| `invariance.py` | 22c2015e |
| `structure.py` | b373707f |
| `analyze.py` | bdb8659e |
| `ies134_branch_ratings_tableB1.csv` | 63288968 |

The ratings CSV was extracted from `planning/round2_2026-10-25/2026_IES134_system_MinerU.md:362`.

### 7.3 Reproduce on gpu-host

1. Activate `ai4r-ies`.
2. `python scenarios.py phase1 <demo_mef> <run_root>`, then `run_jobs.sh jobs_phase1.txt 10`, then `collect.py ... phase1`.
3. `scenarios.py phase2`, then run and collect.
4. `scenarios.py ebm`, `gas` and `fine`, then run.
5. `collect.py ... final`, then `scenarios.py ebm2` and run it, then `collect.py ... final` again.
6. `invariance.py`, `vsi_octave_indices.m` and `vsi_cpf.m`.

The exact chains are in `final_chain.sh` and `fine_chain.sh` in the run dir.

## Key findings (structured)

- **F1** (S+R+F) Verdict: as received (abc=1, legacy control), IES134 makes the 2019 static-voltage-stability method DEGENERATE. J_r is exactly the classical QV Schur complement J_QV − J_Qθ J_Pθ⁻¹ J_PV. J_R equals the load-only J_R0 for any electric load direction. — evidence: No heat, gas or cold equation depends on θ or V. The DS grid is the slack [F Edata.m:13,129]. CCHP is heat-led with a fixed 10 MW [F Hdata.m:108, MAIN:402]. P2G uses its input power [F MAIN:463]. Device outputs are set points (DI-28). Under these conditions all 2019 eq.(22) correction terms multiply zero blocks. Exact float invariance tests confirm it [R data/invariance.json]. — impact: Building the full unified heat/gas Jacobian to 'apply the 2019 method to IES134' as received is a wrong turn: it reproduces classical QV/PV analysis.
- **F2** (R) Heat-load and gas-load changes never reach the electric network under IES134 control. Electric-load changes never reach heat, cold or gas. The electric state differs from base by exactly 0.0 in every heat and gas perturbation run, and heat/cold/gas states are exactly unchanged along the electric ramps. — evidence: Runs (gpu-host:~/code/ai4r-ies134/runs/ies134_vsi): heat ramp C (8 jobs, k_H 0.5–3), heat FD (53 jobs), gas ramp G (3 jobs), and electric ramps A and B (29 runpf-success jobs) [data/invariance.json]. — impact: Answers task 3c: the 2019 heat-ramp experiment (paper Fig. 3) has no electric effect on IES134 unless the control is changed.
- **F3** (R+F) The only nonzero cross-carrier Jacobian block at abc=1 is the cold-slack path: CCHP_C → CCHP_E → P at PV bus 111. Its sensitivity is ∂CCHP_E/∂C = 0.6667 = η_E/(η_Q·COP). It enters J_R only if cold load co-varies with electric load (assumption A-IES-M1), and then changes σ_min(J_R) by +0.16% (0.10868 → 0.10885). On the all-carrier ramp it raises the CPF nose from k=5.07 to 5.54. — evidence: FD sensitivities in data/sens.json; MAIN:109, 416–430, 441; cold ramp Cc; CPF directions A vs E in data/cpf_results.json. — impact: This is the single real legacy multi-energy effect on voltage stability. It is modest, and a classical CPF with the right load direction captures it.
- **F4** (R) Indices at R1: σ_min(J_PF) = 0.041066 (∂V) / 0.041061 (V∂V); σ_min(J_r) = 0.232746 / 0.229555; σ_min(J_R0) = 0.108680 / 0.106548; J_R with the cold term = 0.108850; J_R with the DC-EBM heat term (hypothetical) = 0.081395 (−25%); J_R with all terms = 0.081452. Dimensions: J 218×218, J_r and J_R 108×108. — evidence: r1_indices.json. numpy (polar element formulas) and MATPOWER makeJac agree to ≤1.8e-12 relative over 211 points. Generic vs closed-form J_r ≤1.0e-13, J_R0 ≤7.2e-14, det identity ≤1e-12 (agreement_numpy_vs_matpower.json). The FD check of the analytic Jacobian gives 1.1e-9. — impact: Numbers are trustworthy as arithmetic. They are not comparable with the 2019 case-1 value of 6.13 (10 kV network, 100 MVA base) and are not MW margins.
- **F5** (R+S) Unified-formulation counts for IES134: 110θ + 108V + 99Π + 104ṁ + 101Ts + 101Tr = 623 states. Adding cold (8ṁ + 8Ts + 8Tr) gives 647; cold is needed because CCHP_E depends on the cold slack. J_r and J_R are 108×108, rising to 109/110 after PV→PQ switching at buses 19/111. — evidence: structure_counts.json, using the spec §6.4 convention (gas 100 nodes / 103 pipes / 4 loops; heat 104 / 104 / 1 loop / 3 sources; cold 9 / 8 tree). — impact: Because the blocks are triangular, J_r and J_R need only the electric Jacobian plus device sensitivities. The 306-state heat Jacobian is unnecessary for IES134.
- **F6** (R) Thermal and gas limits bind long before voltage collapse. Uniform electric scaling: CPF nose k=5.071, V=0.9 at k=3.385, while 11 branches are already over the Table B1 rating at base (34 at k=2, about 55 at V=0.9). Lateral N55: V=0.9 at k=4.86, nose 13.6. All-carrier growth: the gas network becomes infeasible (complex pressures) at k≈2.25–2.5. — evidence: ramp_points.csv, cpf_summary.csv, figs/fig1_electric_ramps.png. Ratings from the Table B1 extraction (ies134_branch_ratings_tableB1.csv); DI-24. — impact: Any IES134 voltage-stability margin is physically irrelevant unless shown together with thermal and gas feasibility on the same trajectory.
- **F7** (R+S) J_r and J_R0 identify different weak areas. J_r's weakest mode is always the N39–N43 lateral (N97, N43, N100, N42, N102), which is where uniform growth collapses. J_R0 points to the voltage-limited N55 lateral (N129) until near the nose. Loading the N55 lateral to k=6 leaves σ_min(J_r) almost unchanged (0.2327 → 0.2322) while min V falls to 0.874. — evidence: Singular-vector analysis at R1, A k=3/4.5/5.06, B k=6–12, E3, D3 (Jr_vec_top5 columns in ramp_points.csv). R/X 0.55–7.25 [F Table B1]. — impact: On this distribution network J_r alone misses the area that violates V≥0.9 first; J_R0 is required.
- **F8** (R+F+S) NEEDS_CONTROL_CHANGE route: DC-EBM, a new labelled derived case in which EB1/EB2 supply the marginal heat (EB at the heat slack, as in 2019 case 1). It makes J_Pm and J_PTr nonzero. It was emulated exactly with the one-pass engine. Uncapped: σ_min(J_R) drops 25% and the all-carrier nose falls from 5.54 to 2.64. Capped at the configured EB capacity (2.8+1.4 MW): coupling exists only for k_H ≤ 1.103, after which the EB saturates and the coupling vanishes; the nose falls only to 5.37 (−3%). J_r stays classical in all cases. — evidence: Groups D3/D3c/E3/E3c in ramp_points.csv; cpf_summary.csv; EB capacities from planning/round2_2026-10-25/IES134_configuration_2026-10-10.xlsx sheet 耦合设备配置; fig2 and fig3. — impact: This is the only meaningful IES134 route. The local multi-energy J_R term (−25%) overstates the capacity-limited margin effect (−3%), so device-limit switching must be part of any study.
- **F9** (R) Non-zero EB set-point scenarios (D1, D2) couple heat to the grid only through prescribed loads; every J block stays zero. D1 with s=1.0 (EB covering 100% of local heat) fails the heat solve (Iter_H=100, NaN), the DI-14 edge, while the electric solve still reports success. — evidence: ramp_points.csv rows D1_ebshare_1.00 and D2_*; mod_notes/D1_ebshare_0.50.MOD_NOTE.txt. — impact: Avoid EB injection ≥ local load on the legacy path; exclude D1 s=1.0 from conclusions.
- **F10** (R+F) Tooling findings. (1) run_legacy_demo.m needs an ABSOLUTE out_mat, because it reloads its context file after cd(demo_dir); relative paths fail after MAIN.m completes. (2) MATPOWER 8.1 runcpf fails in Octave 10.3 with an ARPACK eigs error at runcpf.m:585 / pnes_master:360; a dense-eig shim (octave_shims/eigs.m) fixes it. (3) Legacy failures are silent: heat NaN, complex gas pressure, negative HS1 for k_H<0.49, and runpf failure. — evidence: Phase-2 first attempt logs (jobs/A_elec_5.020/octave.log, error 'unable to find file …ctx.mat'); cpf/cpf.log; ai4r-ies134/adapters/octave/run_legacy_demo.m:11–13, 25. — impact: The 240-min orchestration must use absolute paths, the eigs shim for CPF, and explicit success/NaN/complex checks.

## Risks / open questions

- Open question for the user: is DC-EBM-cap (EB1/EB2 as marginal heat balancers, capped at 2.8+1.4 MW) acceptable as a labelled derived case for the IES134 migration? Or should the IES134 part stop at the DEGENERATE verdict, with the 240 min spent on the 2019 9–6–7 case?
- Report file not written: the harness blocked writing report.md from this subagent. The full report text is in `summary` and must be written to experiments/ies134_vsi/report.md by the parent.
- Assumption A-IES-M1 (co-located cold and heat loads grow with the electric load at a constant energy-mix ratio) is ours. The 2019 M-maps are only described in words. All multi-energy J_R terms depend on A-IES-M1. One heat load (N108, 0.12 MW) cannot be mapped because its electric bus has zero load.
- The DC-EBM geometry is fictitious: heat is injected at HS1/N62, which has no electric bus, while the electric draw is at N103/N122. The emulation is exact for that definition. Placing the heat slack physically at the EB nodes would need a movable heat slack; the legacy code hard-codes node 1 (DI-22).
- The CPF covers only the electric part. The E/E3 directions linearise CCHP_E and P_EB using secant slopes; they agree with the legacy runpf points, but are not a coupled CPF.
- Heat FD sensitivities ∂HS1/∂H_k carry about ±1.5% noise from the legacy stopping rule. A tight-tolerance evaluator solve would remove it. This does not affect the conclusions.
- Only abc=1 was studied. The structural verdict carries over to abc=2–4 (same control); the numbers do not.
- Demo Q limits (±50 Mvar) are unphysical (DI-25). The 'cap' Q-capability values (WT1+ES7 ±15.78 Mvar, CCHP ±12.39 Mvar) are assumptions and need user or author confirmation before any PV→PQ claim.
- Thermal overloads exist already at R1 (11 branches over Table B1 ratings), so no IES134 voltage-stability margin is physically admissible. Any reporting must show feasibility alongside the margin.
- The gpu-host base run reproduces R1 (compute-host) to ≤1.1e-9 but not bitwise (different CPU/BLAS). The cross-carrier invariance tests are exact only within one host.
