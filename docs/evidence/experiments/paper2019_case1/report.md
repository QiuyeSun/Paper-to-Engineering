<!-- Saved verbatim by the parent session from the subagent's structured return (subagents could not write .md files). -->

# Case 1 of the 2019 paper (IEEE 9–NGS6–DHS7): unified electric–gas–heat reproduction attempt

- **Paper:** Huang, Sun, Wang, Huang, PCSEE 2019 supplement, DOI 10.13334/j.0258-8013.pcsee.190894. Page references follow the spec's "p.PDF/printed" convention.
- **Spec:** design_claude_2026-10-25/audit/paper2019/paper2019_reproduction_spec.md, cited as spec:line.
- **Code:** ROOT/ai4r-ies134/methods/vsi2019/
- **Server run:** compute-host:~/code/ai4r-ies134/runs/paper2019_case1/ (out/ holds the full JSON for every ramp point, 17 MB, kept on the server).
- **Local outputs:** design_claude_2026-10-25/experiments/paper2019_case1/{data,figs} (about 4 MB).
- **Evidence classes:** [F] file, [P] paper claim, [S] static inference, [R] our run, [W] web source.
- **Case labels:** every set other than A0 is labelled `derived:<name>` in its case.json. A0 is a reconstruction under the frozen assumption set A0, not the authors' case. Agreement between two pieces of our own code is not independent truth.

## 0. Verdict

| Item | Result | Label |
|---|---|---|
| S1, S3–S8 (structural) | all pass (numbers in §3) | — |
| S2 (case 2) | cannot be tested: case-2 data missing | REPRODUCTION_INCOMPLETE |
| Printed M4 in eqs. 25/37 | numpy shape error (8,4) vs (8,6) | METHOD_DEFECT_FOUND (confirmed by execution) |
| Printed eq. 40 | dimension error | METHOD_DEFECT_FOUND |
| Corrected M4 and eq. 40 | equal the generic definitions to ≤6e-14 | — |
| V1: base δmin(J_r) | 5.804 vs 6.13 (−5.3%) | pass |
| V2: base δmin(J_R) | 3.950 vs 3.86 (+2.3%) | pass |
| V3: J_R at Fig. 2 points 1–5 and Fig. 3 points 1–3 | all 8 within +0.6% to +3.1% | pass |
| V4: base EB power | 95.300 MW, the calibration target | calibrated |
| Q1 (Fig. 2) | partial; see below | DISCREPANCY_DOCUMENTED |
| Q2 (Fig. 3) | partial; see below | ASSUMPTION_SENSITIVE, DISCREPANCY_DOCUMENTED |
| Q3 (Fig. 4) | V5 falls monotonically, P_EB is linear with slope 0.996 ≈ 1/η, p6 falls monotonically; small p6 drop only with gas calibrated (4–5%), A0 drops 89% | ASSUMPTION_SENSITIVE |
| J_R ablation (spec 12.5) | variant (a), M_P→Q only, reproduces the paper; gas and literal heat maps add exactly 0; constructed heat maps move J_R ±24–42% away from the paper | see §8 |
| δmin(J) | depends on units and row scaling | DISCREPANCY_DOCUMENTED (not a numeric acceptance item) |

**Q1 (Fig. 2), partial.**
- J_R < J_r everywhere.
- The pre-switch ratio J_R/J_r is 0.52–0.68.
- J_r and J_R both drop in a step at the switch and go to 0 near the nose.
- The switch occurs at ΔS = 1.23 pu (paper: 0.8–1.0).
- The last solvable point is 1.60 pu (paper: about 2.0).
- δmin(J) does not drop at the switch.

**Q2 (Fig. 3), partial.**
- With the Mendeley gas data (A0) the ramp ends at 199.4 MW because the gas network becomes infeasible. No PV→PQ switch occurs before that.
- With the gas side calibrated to Fig. 4 (A1), the limit is voltage: switches at 216 and 230 MW (paper: about 80–120), nose at 231.2 MW (paper: 280).

**Bottom line.** The reduced-matrix part is reproduced within 3–5% on the grid operating point:
- J_r, and J_R driven by the constant-power-factor load term, match the paper at that level.
- Two independent implementations confirm it: MATPOWER makeJac/runpf, and complex-step / central-difference checks of the full J.
- The unified model solves at 33, 34 and 35 states with PV→PQ switching.

Not reproduced:
- the event locations (switching and collapse points);
- the paper's voltage-limited gas behaviour, which needs a gas network much stiffer than the Mendeley data;
- any J_R benefit from "multi-energy control variables" beyond the load term.

## 1. Code and model

**Package ROOT/ai4r-ies134/methods/vsi2019/**

- **case.py**
  - Reads the Mendeley xlsx cell by cell and asserts its sha256 (151ccbaf…).
  - Applies the Table 2 placement:
    - EB at bus 5, feeding heat node 1, which is the heat slack;
    - GB at gas node 6, feeding heat node 3;
    - CHP at bus 3, gas node 3, heat node 2;
    - GG at bus 1 (electric slack), gas node 6.
  - Logs every assumption ID into each case.json: A-E1, A-E2, A-L1, A-S1, A-EB, A-H1–H4, A-G1, A-G2, A-M1, A-M2, A-J1, A-J2, plus A-G3cal and A-E1v for the derived sets.
- **model.py**
  - Unified residual F(x) with x = [θ(8), V(6), Π(5), ṁ(6), Tˢ(4), Tʳ(4)], ordered as in spec §6.4.
  - Analytic J in two variants: "exact", and "paper" (eq. 18 zero structure).
  - The residual is complex-step safe.
  - Direction-aware mixing, so flow reversal is handled. The mixed return temperature at source nodes is eliminated as an explicit function.
  - General loop matrix for meshed heat networks.
- **solver.py**: unified Newton (undamped first, damped fallback); outer PV→PQ loop; λL calibration.
- **reduced.py**
  - J_r: eqs. 21–22, eq. 35, corrected eq. 40, and the generic form E_Vᵀ J⁻¹ E_Q.
  - J_R: eq. 28 with corrected M4, the printed M4 variants, and the generic form E_Vᵀ J⁻¹ T.
  - Builders for the M maps; SVD indices.
- **drivers.py**
  - Ramps for Fig. 2 (ΔS at bus 7 at constant power factor) and Figs. 3/4 (ΔΦ at terminal heat nodes).
  - Warm-started continuation with sub-stepping.
  - Nose found by bisection; failure diagnosis (legacy electric power flow, then gas tree).
  - 13 assumption sets; gas calibration.
- **independent.py**: sequential radial heat solver and Weymouth gas-tree solver, coded separately.
- **tests/**: 81 tests, all passing locally and on compute-host (data/pytest.log, data/pytest_final.log).
- **scripts/**: run_all, analyze, plots, report_tables, extra_checks, s8_matpower.m.
- **legacy_e1e2/**: unmodified copies of the E1/E2 scripts.

**Modelling conventions**

- **Electric** [P eqs. 1–2]
  - 100 MVA per-unit; ∂/∂V Jacobian form (V∂/∂V in A9).
  - EB is a constant-P load at bus 5 with Q = 0, as required by eq. 18 (J_Qm = 0).
  - GG fuel on the slack, f_GG = (a + bP₁ + cP₁²)/GHV, gives one row each of J_fθ and J_fV.
- **Gas**
  - Weymouth equations; pressures in psia, flows in kcf/h; reference node 1 at 120 psia.
  - The compressor is a ratio-Weymouth element with R = 1.25 and C_c = 1000 (near-ideal; C_c is not in the data).
  - Well 2 is fixed at 3444 kcf/h at node 4, as in the 2019 Fig. 1. With Mendeley's node 5, pipe 4–5 becomes a zero-flow dead end where ∂f/∂Π ∝ 1/√Δ is unbounded, so J is undefined [S].
  - Fuel for a gas-driven compressor is drawn at the reference node, so it enters no Δf row [S].
- **Heat**
  - 2019 Fig. 1 radial topology with six pipes. Sources: node 1 (EB, slack), node 2 (CHP, 110 MW), node 3 (GB, 110 MW).
  - Tˢ and Tʳ are states only at the non-source nodes 4–7.
  - Mixing rows follow Honglin's form (main.m:286–497) for all indices. Inside Newton a flow-weighted form is used: same solution, but continuous through flow reversals; without it Newton stalls at the pipe 3–5 reversal.
  - The radial network has no loop equation, so the Mendeley friction factor k does not enter F. In the meshed set A7, k is uniform and cancels [S].
- **Paper-structure J**
  - Sets ∂ΔT/∂ṁ = 0 and J_(φ,σ)Tʳ = 0, and freezes the dependence of the source mixing on ṁ.
  - Keeps J_PTʳ, because the paper says it exists (p.3/46).
  - All 18 eq. 18 zero blocks are exactly 0.

**Assumption set A0** (spec:320–332, plus refinements)

- Pg2 = 163 MW, Pg3 = 85 MW; Qmax = 48 Mvar, Qmin = −300 Mvar.
- CHP and GB each supply 110 MW of heat; supply temperature 100 °C, load outlet temperature 50 °C, Ta = 10 °C, Cp = 4.182e-3.
- η_EB = 1.0 (justified by spec §6.3).
- λL is uniform over the pipes, calibrated to λL = 0.0068182 MW/K. This gives a base loss of 5.30 MW.
- The Fig. 3 heat increment is split 50/50 between terminal nodes 6 and 7 (A-H4).
- GHV = 1 MMBtu/kcf.
- M_P→Q uses the base-load cotφ and excludes the EB (A-M1).
- PV→PQ rule (A-S1): all violators switch at once, no back-switching.

**Derived assumption sets**

| Set | Change |
|---|---|
| A1 | gas calibrated: p_ref = 123.443 psia, pipe C × 3.3034, fitted to Fig. 4 p6 at 0 and 160 MW |
| A2 | η_EB = 0.95 (λL = 0.000690) |
| A3 | Pg3 = 86.9 MW, GHV = 1.037 |
| A4 | Qmax = 35 Mvar |
| A5 | heat ramp at node 7 only |
| A6 | heat ramp at node 6 only |
| A7 | Mendeley 8-pipe heat network (2 loops, 35 states) |
| A8 | compressor C_c = 50.6 |
| A9 | V∂/∂V Jacobian form |
| A10 | voltage set points 1.0/1.0/1.0 |
| A11 | A1 + Qmax 35 Mvar |
| A12 | A1 + η_EB = 0.95 |

## 2. Base point (A0) [R out/A0/fig2.json]

- **Electric:** Qg = 43.48 / 9.85 / −2.49 Mvar; P_GG = 169.29 MW; V5 = 0.9914. This equals the earlier E1x result.
- **Heat flows (kg/s):** pipe 4–6 750.0, 2–4 523.9, 3–4 226.2, 5–7 750.0, 3–5 296.4, 1–5 453.7.
- **Heat temperatures:** Tˢ 99.61 °C at the junctions and 99.415 °C at the loads.
- **Gas:** p6 = 135.22 psia = 9.32 bar (paper: 10.55 bar).
- **Indices:**
  - δmin(J) = 0.017823 with the paper J, 0.017800 with the exact J.
  - δmin(J_r) = 5.80403, the same with both J variants and both closed forms.
  - δmin(J_R(a)) = 3.95033.

## 3. Structural acceptance

**S1 — pass.**
- Dimensions: θ 8, V 6, Π 5, ṁ 6, Tˢ 4, Tʳ 4, total 33.
- J_r and J_R are 6×6; no loop equations.

**S2 — not testable** (case-2 data missing).

**S3 — pass.**
- Paper J:
  - All 18 eq. 18 zero blocks are 0 at the base point and at the reversed-flow point (180 MW).
  - J_PΠ, J_φθ, J_φV, J_fm and J_fTr are 0.
  - J_Pm and J_PTʳ are nonzero only in the bus-5 row; J_fθ and J_fV only in the gas node 6 row.
- Exact J breaks eq. 18: J_φTʳ up to 2.18, J_Tˢṁ 0.39, J_Tʳṁ 1.2e-4.

**S4 — pass.**
- Maximum relative error over all 13 sets and every converged point (about 2,700): 3.7e-14 for eqs. 21–22 and eq. 35.
- The corrected eq. 40 agrees to below 1e-10.
- The log-det identity holds to 5.3e-14.
- The printed eq. 40 raises a dimension error.
- J_r is identical for the paper J and the exact J [S][R].

**S5 — pass.**
- Corrected closed form vs generic: at most 6.0e-14 over 10 map variants, all sets and all points.
- Printed eqs. 25 and 37 fail with a shape error, (8,4) vs (8,6).
- With the exact J and heat maps active, the closed form differs from the generic one by more than 1e-3 (documented).

**S6 — pass.**
- Fig. 2 (A0): bus 2 switches at 1.23 pu (J 34×34, J_r 7×7), bus 3 at 1.46 pu (35, 8).
- Fig. 3 (A1): bus 3 at 216 MW, bus 2 at 230 MW.
- MATPOWER runpf with enforce_q_lims gives the same switched sets.

**S7 — pass.**
- Block-wise maximum relative error: central differences 3.3e-7, complex step 2.4e-15.
- Checked at 5 states: base; 1.25 pu (34 states); 1.55 pu (35 states); 180 MW with flow reversed; the 8-pipe meshed set.
- Intentionally zeroed blocks are registered: Tsm, Trm, phiTr, plus the frozen parts of Pm and phim.
- δmin, paper J vs exact J: 0.017823 vs 0.017800 in A0, but 2.812e-2 vs 2.022e-2 in A1 (−28%).

**S8 — pass.**
- (i) MATPOWER 8.1 makeJac at our states: electric blocks agree to a maximum relative error of 1.24e-15 over 56 states (27 A0 + 29 A1).
- (ii) MATPOWER runpf with Q limits reproduces our voltages to 6.8e-13 and the same PV→PQ sets.
- (iii) The independent heat solver agrees to |Δṁ| ≤ 6e-12, |ΔT| ≤ 1.3e-13 and |ΔP_EB| ≤ 1.3e-12 at all Fig. 3 points of the 12 radial sets. The gas tree agrees to |Δp| ≤ 7.4e-9 psia.
- (iv) The legacy E1 power flow agrees on V to 1e-8.
- (v) Complex-step check of the full J (S7).
- Caveat: (iii) and (iv) implement the same equations, so they check the implementation, not fidelity to the paper.

## 4. Fig. 2 (ΔS at bus 7)

Values given as paper | A0. Source: data/A0/fig2.csv and spec:395–397.

| ΔS (pu) | J_r paper | J_r A0 | J_R paper | J_R(a) A0 | J×100 paper | J×100 A0 (U0) | J×100 heat block |
|---|---|---|---|---|---|---|---|
| 0 | 6.13 | 5.804 | 3.86 | 3.950 | 3.00 | 1.782 | 2.812 |
| 0.2 | 6.12 | 5.775 | 3.71 | 3.774 | 3.00 | 1.800 | 2.812 |
| 0.4 | 6.06 | 5.735 | 3.52 | 3.592 | 2.99 | 1.796 | 2.812 |
| 0.6 | 5.97 | 5.683 | 3.31 | 3.405 | 2.98 | 1.498 | 2.812 |
| 0.8 | 5.86 | 5.619 | 3.12 | 3.216 | 2.97 | 1.223 | 2.812 |
| 1.0 | 0.86 | 5.542 | 0.50 | 3.025 | 1.88 | 1.004 | 2.812 |
| 1.2 | 0.80 | 5.450 | 0.46 | 2.834 | 1.79 | 0.824 | 2.812 |
| 1.4 | 0.75 | 1.721 (7 PQ) | 0.41 | 1.094 | 1.68 | 0.667 | 2.812 |
| 1.6 | 0.69 | 0.043 (8 PQ) | 0.36 | 0.025 | 1.59 | 0.273 | 2.812 |
| 1.8, 2.0 | 0.40, ≈0 | not converged | 0.20, ≈0 | not converged | 1.49, ≈0 | not converged | not converged |

**A4 (Qmax 35 Mvar):**
- First switch at 0.89 pu, second at 1.14 pu, nose at 1.364 pu.
- J_r: 1.812 at 1.0 pu, 0.347 at 1.2 pu. J_R: 1.271, 0.231.

**A0 nose (bisected):**
- Located at 1.6017 pu: J_r = 0.0057, J_R = 0.0033, V7 = 0.796.
- The legacy power flow also fails just beyond it, so the limit is voltage collapse.

**Q1 checks:**
- J_R < J_r everywhere: yes.
- Pre-switch ratio in [0.5, 0.75]: yes (0.517–0.681).
- Step drop at the switch: yes (J_r 5.440 → 1.810, J_R 2.814 → 1.199). The paper's post-switch J_r of 0.86 and its slow decline are not reproduced.
- J_r and J_R → 0 near the nose: yes. J itself reaches 0 only very close to the nose (J×100 = 0.047 at the A0 nose).
- J drops at the switch: no, in any unit system.
- J flat before the switch: no in U0 units (−55%); yes in U2 units or with gas calibrated.

## 5. Figs. 3 and 4 (heat-load ramp)

Values given as paper | A1 (gas calibrated) | A0. Source: data/A1_gascal/fig3.csv and data/A0/fig3.csv.

| ΔΦ (MW) | J×100 paper | J×100 A1 (paper J) | J×100 A1 (exact J) | J×100 A0 (U0) | J_r paper | J_r A1 | J_R paper | J_R(a) A1 | V5 A1 | P_EB A1 (MW) | p6 A1 (bar) | p6 A0 (bar) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 3.00 | 2.812 | 2.022 | 1.782 | 6.13 | 5.804 | 3.86 | 3.950 | 0.991 | 95.3 | 10.550 | 9.323 |
| 40 | 2.77 | 2.552 | 1.869 | 1.776 | 6.10 | 5.681 | 3.47 | 3.515 | 0.979 | 135.3 | 10.505 | 8.759 |
| 80 | 2.58 | 2.332 | 1.727 | 1.141 | 6.02 | 5.511 | 3.07 | 3.088 | 0.963 | 175.3 | 10.450 | 8.027 |
| 120 | 2.48 | 2.144 | 1.622 | 0.745 | 2.46 | 5.277 | 0.98 | 2.662 | 0.944 | 215.2 | 10.375 | 6.909 |
| 160 | 2.36 | 1.818 | 1.471 | 0.447 | 2.31 | 4.953 | 0.79 | 2.234 | 0.920 | 254.6 | 10.280 | 5.151 |
| 200 | 2.24 | 1.687 | 1.404 | not converged | 2.02 | 4.473 | 0.58 | 1.774 | 0.889 | 294.6 | 10.158 | not converged |
| 240, 280 | 2.12, 0.10 | not converged | not converged | not converged | 1.53, 0.02 | not converged | 0.36, 0 | not converged | — | — | — | — |

**Findings:**
- **Gas fails first under A0.** The ramp stops at 199.4 MW, where P_GG = 386.6 MW equals the gas-only feasibility limit (p6 → 0).
  - At that point J_r is still 4.48, no unit has switched, and the electric power flow still converges.
  - Every set that keeps the Mendeley gas data stops between 188 and 214 MW (121 MW with C_c = 50.6).
  - This contradicts the paper (p.7/50): about 50 kPa of p6 drop, and "stability is caused by voltage".
- **With gas calibrated (A1), the limit is voltage.**
  - Switches at 216 MW (bus 3) and 230 MW (bus 2); nose at 231.2 MW (paper: about 100 and 280).
  - V5 is 0.836 at 230 MW and 0.806 at the nose (paper: 0.86 at 260 MW, 0.79 at 280 MW).
  - p6 reaches 10.04 bar at 230 MW (calibrated).
- **P_EB slope.**
  - 0.9956 for η = 1, extrapolating to about 373 MW at 280 MW (paper text: 377.1 MW, −1%).
  - η = 0.95 would give about 390 MW, so the text supports η ≈ 1. The figure reading (about 352 MW) conflicts with the text.
- **Flow reversal in pipe 3–5** at about 125 MW, in the 50/50 split ramp.
  - The computed loss then drops by 0.6 MW, from 5.30 to 4.6 MW.
  - This is an artefact of the source set-point convention: a source node receiving inflow is held at its set temperature without charging the source.
  - The same reversal causes the kink in the heat-block δmin(J) curve.
- **J_R/J_r ratio.**
  - On the paper's pre-switch range (0–80 MW) ours goes 0.68 → 0.56; the paper's goes 0.63 → 0.51.
  - After the switch, ours is 0.49–0.51; the paper's falls from 0.40 to 0.24. This gap is unexplained.

## 6. Why δmin(J) cannot be compared numerically

- **A0 units (kcf/h, psia).** The right singular vector is 99.9% on Π (component 0.97 on Π6) and the left one is on the ΔP rows.
  - The cause is the large J_fθ (from GG fuel on the slack) relative to J_fΠ.
  - This term grows as p6 falls (∝1/√Δ), which explains the U0 decline in Fig. 2.
- **Without that coupling, or with per-unit gas units (U2),** the heat block sets the minimum: 0.02812, against the paper's 0.0300. It is flat along Fig. 2 and falls along Fig. 3, which matches the paper's statement that J drops only near bifurcation.
- **The same quantity varies with formulation:**
  - 0.0202 with the exact J;
  - 0.0605 with flow-weighted mixing rows;
  - 1.9e-4 with the 8-pipe meshed network.
- So the closeness to 3.00 is a scaling coincidence (spec:205). No unit system reproduces both a drop at the Fig. 2 switch and flatness before it. The paper's own J barely moves across the Fig. 3 switch.

## 7. Closed forms

- **Case 1 reduces to eq. 35.** With J_PΠ = J_φθ = J_φV = 0, eqs. 21–22 collapse exactly to eq. 35, i.e. J_r is the classical QV-reduced Jacobian. Gas and heat enter only through P_EB.
- **Corrected J_R closed form.** M4 = (J_PTʳ − M1 J_fTʳ) J_TʳTʳ⁻¹ gives J_R equal to the generic form.
- **Printed forms fail.** Eqs. 25/37 (J_PTʳ is 8×4 but M2 is 8×6) and eq. 40 ((8×8)·(6×8)) cannot be evaluated: METHOD_DEFECT_FOUND.

## 8. J_R ablation

**Variants**

- **(a)** M_P→Q only.
- **(b) heat maps:**
  - *literal*: η goes in the EB heat-node row. In case 1 that row is empty, because the EB supplies the slack.
  - *chainTr*: EB ΔP mapped through eqs. 4–6 and 15 to a shift of Tʳ at node 5.
  - *chainPhi*: EB ΔP injected as Δφ at node 5, with M_Tˢ→φ taken from eq. 6.
  - Each chain is built with a + sign ("physical") and a − sign.
- **(c)** gas map: literal CHP fuel.
- **(d)** all maps together.

Results along the Fig. 2 path (A0), each value with its change relative to (a):

| ΔS (pu) | paper J_R | (a) | chainTr+ | chainTr− | chainPhi+ | chainPhi− | both+ | both− |
|---|---|---|---|---|---|---|---|---|
| 0 | 3.86 | 3.950 (+2.3% vs paper) | 3.002 (−24.0%) | 4.996 (+26.5%) | 5.005 (+26.7%) | 2.993 (−24.2%) | 3.962 (+0.3%) | 3.939 (−0.3%) |
| 0.8 | 3.12 | 3.216 (+3.1% vs paper) | 2.448 (−23.9%) | 4.006 (+24.6%) | — | — | — | — |

Along the Fig. 3 path (A1):

| ΔΦ (MW) | paper J_R | (a) | chainTr+ | chainTr− |
|---|---|---|---|---|
| 40 | 3.47 | 3.515 | 2.566 (−27.0%) | 4.699 (+33.7%) |
| 80 | 3.07 | 3.088 | 2.175 (−29.5%) | 4.365 (+41.4%) |

- The literal (b), (c) and literal (d) variants give exactly the (a) values at every point.
- With the exact J the cancellation between the two chains breaks: chainTr+ 2.557 (vs 3.002 with the paper J); both+ 3.294, both− 4.669.
- The spread across assumption sets is 7.7–10.6%, almost all of it from A10 (voltage set points). Without A10 it is 0.4–2.3%.

**Conclusion**

1. Gas maps contribute exactly 0, whatever their construction: J_PΠ = J_QΠ = 0 forces (J⁻¹)_{V,f} = 0.
2. Literal heat maps contribute exactly 0, because the heat slack has no Δφ row and no Tʳ state.
3. Constructed heat maps shift J_R by ±24–42% with a sign the paper does not fix. In both directions they move J_R away from the paper (errors of −22 to −30% or +25 to +42%, against +0.6 to +3.1% for (a)). The two chains cancel when used together.
4. Hence there is no evidence that multi-energy control variables add anything beyond the constant-power-factor load term. In case 1 the paper's "less conservative J_R" cannot be told apart from the load model.
5. For the IES134 migration, J_R(a) must be reported next to any multi-energy J_R.

## 9. Sensitivity across the 13 assumption sets

| Set | base J_r | base J_R(a) | Fig. 2 switches (pu) | Fig. 2 last solvable | Fig. 3 switches (MW) | Fig. 3 last solvable | p6 drop |
|---|---|---|---|---|---|---|---|
| A0 | 5.804 | 3.950 | 1.23 / 1.46 | 1.602 (voltage) | none | 199.4 (gas) | 88.9% |
| A1 | 5.804 | 3.950 | 1.23 / 1.46 | 1.602 (voltage) | 216 / 230 | 231.2 (voltage) | 4.8% |
| A2 | 5.804 | 3.950 | same as A0 | same as A0 | none | 188.9 (gas) | — |
| A3 | 5.804 | 3.966 | — | 1.607 (voltage) | none | 214.3 (gas) | — |
| A4 | 5.804 | 3.950 | 0.89 / 1.14 | 1.364 (voltage) | 184 / 192 | 198.4 (gas) | — |
| A5 | 5.804 | 3.950 | same as A0 | same as A0 | none | 198.7 (gas) | — |
| A6 | 5.804 | 3.950 | same as A0 | same as A0 | none | 199.6 (gas) | — |
| A7 | 5.804 | 3.950 | same as A0 | same as A0 | none | 199.2 (gas) | — |
| A8 | 5.804 | 3.950 | — | 1.331 (gas) | none | 120.8 (gas) | — |
| A9 | 5.821 | 3.950 | same as A0 | same as A0 | none | 199.4 (gas) | — |
| A10 | 5.534 | 3.662 | 0.99 / 1.23 | 1.380 (voltage) | 182 / 190 | 194.2 (gas) | — |
| A11 | 5.804 | 3.950 | 0.89 / 1.14 | 1.364 (voltage) | 184 / 192 | 205.6 (voltage) | 3.9% |
| A12 | 5.804 | 3.950 | 1.23 / 1.46 | 1.602 (voltage) | 206 / 218 | 219.1 (voltage) | 4.4% |

Base δmin(J)×100 is 0.019 for A7 (meshed heat network) and 0.759 in U0 units for A8. A "gas" limit means P_GG at the last solvable point equals the independent gas-tree limit: 386.6 MW for A0, 402.3 MW for A3, 298.2 MW for A8.

**Robust across all sets:**
- V1–V3 pass everywhere (A10 is the worst case: J_r −9.7% vs paper).
- J_R < J_r.
- The ablation conclusion.
- P_EB slope ≈ 1/η.

**Sensitive to assumptions:**
- Which limit binds on the Fig. 3 path (gas vs voltage).
- Switching location. Qmax 35 or Vset 1.0 bring the Fig. 2 switch near 0.8–1.0 pu but pull the nose back to 1.36–1.38 pu; no set gives both.
- δmin(J).

**Hypothesis H-EBQ (EB drawing Q = P/3).** Excluded by eq. 18, but tested anyway (data/hyp_ebq.json):
- the Fig. 3 switch moves to 110 MW;
- but the collapse comes at 130 MW and the base J_r drops to 5.59.
- Rejected.

## 10. Failure and degradation register

- **METHOD_DEFECT_FOUND:**
  - M4 in eqs. 25/37;
  - eq. 40;
  - eqs. 32–34 (minor).
- **DISCREPANCY_DOCUMENTED:**
  - Fig. 2: switch 1.23 pu vs 0.8–1.0; nose 1.60 pu vs about 2.0; post-switch level of J_r.
  - Fig. 3: switch 216 MW vs about 100; nose 231 MW vs 280.
  - Post-switch J_R/J_r ratio in Fig. 3.
  - Values and shape of δmin(J).
- **ASSUMPTION_SENSITIVE:**
  - The Fig. 3 limit and the p6 drop (gas data).
  - The sign and form of the constructed heat maps; exact vs paper J inside J_R.
- **REPRODUCTION_INCOMPLETE:** case 2.
- **Model note:** heat-loss artefact of about 0.6 MW under flow reversal.
- **Solver note:** no CCHP in case 1, so the CCHP initial-value issue does not apply.

## 11. Case 2: data availability only

- The modified IEEE 14 grid and the 14-node heat network (15 pipes, 2 loops) come from reference [4], Shabanpour-Haghighi & Seifi, TPWRS 2016, DOI 10.1109/TPWRS.2015.2486819. It is closed access [W OpenAlex, per spec].
- Honglin's E118G29H14data file is missing.
- The Belgian 20-node gas network is public, but [4]'s modifications to it are unknown.
- The heat network in the Mendeley 24-20-14 set cannot substitute.
- Result: S2, Q4, Q5 and V5 cannot be tested (REPRODUCTION_INCOMPLETE).
- The code already supports meshed networks and multiple sources. It still needs electric compressors and pumps, and a gas-fired heat slack.

## 12. Deviations and limitations

- Well 2 at node 4.
- Compressor C_c = 1000, assumed.
- Uniform λL with η_EB = 1.
- Location of the Fig. 3 heat increment assumed (variants differ by ≤1 MW, except near the flow reversal).
- The gas-calibrated sets are fitted to Fig. 4, so they are not independent evidence.
- Continuation without back-switching; flat-start legacy and MATPOWER solves agree with it.
- Table 3 (timings) not measured.
- The constructed heat maps are our reading of p.5/48.

## 13. Reproduction

**On compute-host (env ai4r-ies, using run_full.sh):**
1. `export VSI2019_XLSX=…`, then `python code/vsi2019/scripts/run_all.py out` (48 s).
2. In Octave: `s8_matpower('mp_states.json', 's8_matpower.json')`.
3. `python code/vsi2019/scripts/extra_checks.py out`.
4. `python code/vsi2019/scripts/analyze.py out`.
5. `pytest code/vsi2019/tests` (81 passed).

**Environment:** Python 3.11.17, numpy 2.4.6, scipy 1.16.3, GNU Octave 10.3.0, MATPOWER 8.1.0.2.3.0.

**Code sha256:**
- model.py ab7e378c…, solver.py 5b0df301…, reduced.py 020ae6a7…, drivers.py 2c81e1b2…, independent.py 74effc16….
- case.py: 819600b3… at run time; only the A-L1 log line was added afterwards.

**Output sha256:**
- analysis.json 33a879fc…
- s7_blocks.json eb2d0bab…
- s8_matpower.json c8b1ffc3…
- s8_matpower_A1.json 83785f18…
- hyp_ebq.json fc16bf17…

## Key findings (structured)

- **KF1** ([R]) The full unified model (33 states: 8θ+6V+5Π+6ṁ+4Tˢ+4Tʳ) solves at the base point and along both ramps, with PV→PQ switching 33→34→35 (J_r 6→7→8). Structural checks S1 and S3–S8 all pass. — evidence: compute-host:~/code/ai4r-ies134/runs/paper2019_case1/out; local copies in experiments/paper2019_case1/data/analysis.json, s7_blocks.json, s8_matpower*.json; 81 pytest tests pass (data/pytest_final.log). Closed-form vs generic relative error ≤3.7e-14 (J_r) and ≤6.0e-14 (J_R). Jacobian vs central differences ≤3.3e-7, vs complex step ≤2.4e-15. MATPOWER makeJac blocks agree to 1.24e-15 over 56 states; MATPOWER runpf voltages agree to 6.8e-13 with the same switched units. — impact: The engine and Jacobians are verified, so it can serve as the base for the IES134 migration. S2 (case 2) is REPRODUCTION_INCOMPLETE.
- **KF2** ([R]) Numeric checks V1–V3 pass: base δmin(J_r) = 5.804 vs 6.13 (−5.3%); base δmin(J_R(a)) = 3.950 vs 3.86 (+2.3%); J_R at the first 5 Fig. 2 points and first 3 Fig. 3 points is within +0.6% to +3.1% of the paper. V4 (P_EB = 95.3 MW) is the calibration target, not evidence. — evidence: data/analysis.json → asets.A0.V and asets.A1_gascal.V; data/A0/fig2.csv; data/A1_gascal/fig3.csv — impact: On the grid operating point, J_r and J_R from the load term are reproduced at the level the spec requires, across all 13 assumption sets.
- **KF3** ([R][S]) The printed M4 (eqs. 25/37) and the printed J_Fθ of eq. 40 fail with dimension errors when executed ((8,4) vs (8,6); (8×8)·(6×8)). The corrected forms equal the generic definitions E_Vᵀ J⁻¹ E_Q and E_Vᵀ J⁻¹ T to machine precision. — evidence: tests/test_s4_s5_reduced.py (test_S5_printed_M4_dimension_error, test_S4_printed_eq40_dimension_error); spec lines 144 and 158–160 — impact: METHOD_DEFECT_FOUND confirmed by execution. Use the corrected or generic forms in IES134.
- **KF4** ([R][S]) J_R ablation: gas maps contribute exactly 0, because J_PΠ = J_QΠ = 0 forces (J⁻¹)_{V,f} = 0. Literal heat maps contribute exactly 0, because the EB feeds the heat slack, which has no Δφ row and no Tʳ state. Heat maps built from eqs. 4–6 and 15 shift J_R by ±24–42%, with a sign the paper does not fix, and move it away from the paper (errors −22 to −30% or +25 to +42%, against +0.6 to +3.1% for (a)). The two constructed chains cancel when used together (±0.3%), but only with the paper-structure J. — evidence: data/analysis.json → ablation; figs/jr_ablation.png; tests test_gas_maps_have_no_effect_case1 and test_literal_heat_map_is_empty_case1. Spread across assumption sets: 7.7–10.6%, or 0.4–2.3% without A10. — impact: No evidence that multi-energy control variables add anything beyond the constant-power-factor load term in case 1. The paper's 'less conservative J_R' claim cannot be told apart from the load model. IES134 must report J_R(a) alongside any multi-energy J_R.
- **KF5** ([R]) With the published Mendeley gas data (A0), the Fig. 3 heat ramp ends at ΔΦ = 199.4 MW because the gas network becomes infeasible: P_GG = 386.6 MW equals the gas-only limit and p6 → 0. At that point J_r is still 4.48, no PV→PQ switch has occurred, and the electric power flow converges. Every set keeping the Mendeley gas data stops between 188 and 214 MW (121 MW with C_c = 50.6). — evidence: data/analysis.json → asets.*.fig3.events (limit_type, gas_limit_P_gg); failure_diagnosis computed with the independent legacy power flow and gas tree; figs/fig4_replica.png — impact: Contradicts the paper (p.7/50: about 50 kPa p6 drop, voltage-caused instability). Labelled ASSUMPTION_SENSITIVE: the paper's conclusion holds only after calibrating the gas side to its own Fig. 4.
- **KF6** ([R]) With the gas side calibrated to Fig. 4 (derived A1: p_ref 123.44 psia, pipe C × 3.30), Fig. 3 is voltage-limited: bus 3 switches at 216 MW, bus 2 at 230 MW, nose at 231.2 MW (paper: about 80–120 MW and 280 MW). V5 is 0.836 at 230 MW; P_EB slope is 0.9956 (supports η ≈ 1); p6 falls from 10.55 to 10.04 bar. — evidence: data/A1_gascal/fig3.csv; data/analysis.json → asets.A1_gascal; figs/fig3_replica.png and fig4_replica.png — impact: Q2 and Q3 hold only qualitatively. Event locations are DISCREPANCY_DOCUMENTED.
- **KF7** ([R]) On the Fig. 2 path (A0), bus 2 switches at ΔS = 1.23 pu, bus 3 at 1.46 pu, and the nose is at 1.6017 pu (paper: both units switch at 0.8–1.0, collapse near 2.0). The paper's post-switch J_r of 0.86 and its slow decline are not reproduced. Qmax 35 or Vset 1.0 move the switch near 0.8–1.0 but pull the nose back to 1.36–1.38 pu. — evidence: data/A0/fig2.csv; data/A4_qmax35/fig2.csv; data/A10_vset_case9/fig2.csv; figs/fig2_replica.png and assumption_sensitivity.png — impact: DISCREPANCY_DOCUMENTED; no tested assumption set reproduces both events. Consistent with the earlier E1 and E1b runs.
- **KF8** ([R]) δmin(J) depends on units and formulation. In A0 units (kcf/h, psia) it is 0.0178, set by the gas–electric coupling (GG fuel on the slack bus). In per-unit gas units, or with gas calibrated, the heat sub-block sets it: 0.0281, close to the paper's 0.0300, flat on Fig. 2 and declining on Fig. 3. The same quantity is 0.0202 with the exact J, 0.0605 with flow-weighted mixing rows, and 1.9e-4 with the meshed 8-pipe network. — evidence: data/analysis.json → base.svmin_state_share and J100_* fields; figs/j_unit_dependence.png; s7_blocks.json — impact: δmin(J) cannot be compared numerically (spec §4). No variant reproduces the paper's J drop at the Fig. 2 switch: DISCREPANCY_DOCUMENTED.
- **KF9** ([S][R]) Modelling decisions needed for a well-posed unified J: (1) well 2 at gas node 4, as in 2019 Fig. 1, because Mendeley's node-5 placement makes ∂f/∂Π unbounded on a zero-flow dead end; (2) flow-weighted, continuous mixing rows inside Newton to get through the pipe 3–5 flow reversal at about 125 MW, with Honglin-form rows kept for the indices; (3) the source set-point convention biases the computed heat loss by about 0.6 MW after the reversal. — evidence: vsi2019/case.py (A-G1 log); vsi2019/model.py (set_mix); data/A1_gascal/fig3.csv (heat_loss 5.30 → 4.6 after the reversal) — impact: These must be carried over to IES134, which has more sources and possible reversals.
- **KF10** ([R]) Hypothesis H-EBQ (EB drawing reactive power at the bus-5 power factor, which eq. 18 excludes) moves the Fig. 3 switch to 110 MW but brings the collapse to 130 MW and lowers the base J_r to 5.59, so it is rejected. — evidence: data/hyp_ebq.json (legacy E1 power flow on compute-host) — impact: Rules out one candidate explanation of the early Fig. 3 switching in the paper.

## Risks / open questions

- report.md was NOT written: the subagent policy hook refused the Write to the output dir. The full report is in the summary field and should be saved verbatim by the orchestrator. All data, figures and logs it cites exist under experiments/paper2019_case1/{data,figs}.
- The gas-calibrated sets (A1, A11, A12) are fitted to the paper's own Fig. 4 p6 readings at 0 and 160 MW. Their voltage-limited Fig. 3 behaviour is therefore conditional, not independent evidence.
- Compressor flow coefficient C_c (1000 in A0) and well-2 placement (node 4) are not in the data. With C_c = 50.6 the gas limit falls to 298 MW and Fig. 3 ends at 121 MW.
- The 'constructed' heat maps in the J_R ablation are our reading of the verbal description on p.5/48; other readings are possible. The literal reading gives exactly zero in case 1, and the sign of the constructed maps is undetermined.
- Still unexplained: early switching and late collapse in the paper on both paths; the post-switch J_R/J_r ratio in Fig. 3 (0.40 → 0.24 vs ours 0.49–0.51); the drop of δmin(J) at the Fig. 2 switch.
- Case 2 remains REPRODUCTION_INCOMPLETE until reference [4] (Shabanpour-Haghighi & Seifi 2016 TPWRS) or Honglin's E118G29H14data is obtained. The engine still needs electric compressors and pumps (J_PΠ, J_Pm) and a gas-fired heat slack (J_fm, J_fTr).
- The Mendeley data are CC BY-NC 3.0; check the non-commercial clause before any use by China Telecom Research Institute.
- Full per-point JSON (17 MB) stays on compute-host:~/code/ai4r-ies134/runs/paper2019_case1/out; locally there are only the CSV summaries and analysis.json (about 4 MB in total).
- After the sweep, only analysis/plot/report scripts and one assumption-log line (A-L1) in case.py changed; the core model, solver, reduced-matrix and driver modules are unchanged since the run. Tests were re-run on the final code (81 passed).
