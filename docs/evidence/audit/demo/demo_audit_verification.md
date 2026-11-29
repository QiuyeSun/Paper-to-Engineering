# Demo audit: spot verification of high-severity claims

Date: 2026-10-25. This file checks claims in `demo_static_audit.md`, which was written by the interrupted demo-audit agent and is left unedited. It also documents the machine-readable register `demo_issues.json` that was produced in this pass.

Paths are relative to `<ROOT>/`. `MAIN` = `Demo/多能流计算/MAIN.m`. `RUNS` = `design_claude_2026-10-25/audit/demo/experiments/runs/`.
Evidence classes: [F] file (path:line), [P] paper (PDF page), [R] our run result (run directory), [S] static inference, [U] user statement.

**How the checks were done.** All checks are read-only. The source lines were re-read directly from `Demo/多能流计算/`. The saved Octave workspaces (`RUNS/*/legacy_ws.mat`) were loaded with scipy, and every quantity below was recomputed independently in a scratch script. Paper values were taken from `pdftotext` of `planning/round2_2026-10-25/2026_IES134_system.pdf`. No demo experiment was re-run. The only new execution was a one-line check of Octave 10.3 `max()` semantics on compute-host (conda env `ai4r-ies`). No original file and no other agent's report was modified. The status labels are unchanged: V00 and A02–A04 are the unmodified legacy code, and every other run is a derived, modified scratch copy.

---

## 1. Verdict summary

| # | Issue | Report severity | Claim checked | Verdict |
|---|---|---|---|---|
| V-1 | DI-07 | low (legacy) / high (wrapper) | WT1/CCHP summary variables are swapped, and plots and the paper are unaffected | **Confirmed** |
| V-2 | DI-09 | medium-high | The L624 heat-loss formula gives 1.2421 MW = paper 1.242 MW / 3.144 %, against 0.9452 MW physical (+31 %) | **Confirmed** (minor sensitivity note, A6) |
| V-3 | DI-12 | high | GB rows are permuted: GB1 (N84) lands at N108, and D01 gives Ts(N108) = 115.12 °C | **Confirmed** (detail added, A7) |
| V-4 | DI-13 | high | GB gas is missing from the gas solve vector: 11.145 m³/h is reported but not solved, and GS1 excludes it | **Confirmed** (stronger evidence, A9) |
| V-5 | DI-17 | high | The reversal update keeps the old flow sign, giving negative G in iterations 3–12 (down to −1.5e4); N04 reaches the same fixed point | **Confirmed**, with a wording correction (A1, A5) |
| V-6 | DI-18 | high | No convergence flags, NaN exits the gas loop as if converged, runpf success is not checked, `shut` is unused, Q limits are off | **Confirmed**, with a refinement (A2) |

All five strictly high-severity issues (DI-07, DI-12, DI-13, DI-17, DI-18) were checked, and DI-09 was checked as well because its error reached the paper. None of the checks overturns a substantive conclusion of the original report. The corrections in the appendix are wording, precision and sharpening.

---

## 2. Verification details

### V-1 DI-07 — WT1/CCHP summary-variable swap
- Code: `WT1_P_E=E_results.gen(2,2); WT1_Q_E=gen(2,3); CCHP_P_E=gen(3,2); CCHP_Q_E=gen(3,3)` [F MAIN:565–568]. Gen row 2 sits at bus 111 and is commented `%CCHP_E`. Gen row 3 sits at bus 19 and is commented `%WT1+ES7` [F `Demo/多能流计算/Edata.m:130–131`]. MAIN writes `gen(2,2)=CCHP_E` and adds ES7 to `gen(3,2)` [F MAIN:441, 445].
- Workspace values [R `RUNS/V00_legacy_abc1/legacy_ws.mat`]:

  | quantity | value | what it actually is |
  |---|---|---|
  | gen 2 | bus 111, Pg 14.1773, Qg −5.6844 | CCHP |
  | gen 3 | bus 19, Pg 23.196, Qg 5.4576 | WT1 26.196 + ES7 −3 |
  | `WT1_P_E` | 14.17727 | equals `CCHP_E` (14.17727) |
  | `CCHP_P_E` | 23.196 | WT1+ES7 |
  | `WT1_Q_E` | −5.6844 | CCHP Q |
  | `CCHP_Q_E` | 5.4576 | WT1-bus Q |

- The plots read by bus: `Results_E_bus(19,5)` and `Results_E_bus(111,5)` [F MAIN:713, 715]. Workspace values: `Results_E_bus(19,4:5)` = [23.196, 5.4576] and `(111,4:5)` = [14.1773, −5.6844] [R V00]. The paper's page 10 attributes CCHP 14.178 MW / −5.701 Mvar correctly [P pdf p.10, pdftotext].
- Verdict: confirmed. The swap is 9.019 MW in P and 11.142 Mvar in Q. It is harmless in the legacy outputs and dangerous to any adapter that reads these names.

### V-2 DI-09 — heat-loss post-processing
- Code: `Q_loss_H(i)=(abs(Ts_H(fn)-Ts_H(tn))+abs(Ts_H(fn)-Ts_H(tn)))*abs(m_pipeH(i))*cp/3.6/1000` [F MAIN:624]. The same supply term appears twice, there is no return term, and the temperatures are mixed node temperatures, not pipe-end temperatures.
- Recomputation [R V00]:
  - The workspace `Q_loss_H` sums to 1.242095 MW. Re-evaluating the L624 expression from `Ts_H` and `m_pipeH` gives the identical value.
  - An independent physical calculation used the pipe-end temperature `(T_up−Ta)·Φ+Ta` with Φ from U, D, L and |m|. The supply loss is 0.5908 MW and the return loss is 0.3544 MW, for a total of **0.9452 MW**.
  - Code energy balance: HS1 19.5065 + HS2 10.001 + CCHP 10 − load 38.58 = 0.9275 MW. The 0.0177 MW gap is DI-11.
- Ratio: 1.2421 / 0.9452 = 1.314, so the code overstates the loss by **31.4 %**. The rate 1.2421 / (19.5065 + 10.001 + 10) = 3.1439 %.
- Paper: page 10 prints "热损 1.242 MW，总体热损率为 3.144%" and HS1 19.506 MW [P pdf p.10; pdftotext confirms 1.242, 3.144%, 19.506 on that page].
- Verdict: confirmed. The paper's heat-loss value is a post-processing artefact of L624.

### V-3 DI-12 — GB row-order permutation
- GB table rows (Hnode, Gnode): (58, 55), (82, 78), (91, 87) [F `Demo/多能流计算/EB_GB_TS_EC.m:11–13`]. The label files map local k to line k+3. Hnode 58 = N84, Hnode 82 = N108 and Hnode 91 = N117 [F `h_text.m:61,85,94`]. Gnode 55 = N84, 78 = N108 and 87 = N117 [F `g_text.m:58,81,90`].
- Assignment: `dis_power_H([82 91 58])=GB(:,3)` [F MAIN:138] and `load_G([78 87 55])=…+GB(:,4)` [F MAIN:490]. Both lists are rotated by one row against the table. The plot indices carry the same rotation: `Gs_load_G([32 41 9],4)=-GB(:,4)` [F MAIN:806] and `Hs_load_H([33,42,9],4)=GB(:,3)` [F MAIN:865].
- D01 [R `RUNS/D01_devices_small`, MOD_NOTE sets only GB row 1 = 0.1 MW / 11.145 m³/h]:
  - The non-zero `dis_power_H` entries are index 77 (0.15 = EB1 0.1 + TS1 0.05) and index **82** (0.1). Index 58 is 0.
  - `load_H(82)` = 0.12 MW.
  - `Ts_H(82)` = **115.116 °C**, against 117.981 °C in V00. This is the D01 network minimum. The V00 minimum is 117.395 °C.
  - Pipes in reversed orientation: D01 has H8 and H9, V00 has H9 only.
  - The GB gas also lands at Gnode **78** (N108), not 55: `load_G − nodeG(:,2)` is non-zero only at index 78 (+11.145).
- Verdict: confirmed.

### V-4 DI-13 — GB gas missing from the solve vector
- Code: `load_G=nodeG(:,2)` and then `load_G([78 87 55])+=GB(:,4)` [F MAIN:489–490]. However, `f_loadG=nodeG(2:end,2)-nodeG(2:end,3)` [F MAIN:492] is built from `nodeG`, which is not modified. `Results_G_node(:,4)=load_G` [F MAIN:600] reports the modified array.
- D01 [R]:
  - In the workspace, `f_loadG` equals `nodeG(2:end,2)−nodeG(2:end,3)` exactly.
  - Reported load minus solved load = 11.145 m³/h.
  - GS1: D01 3891.3422 against V00 3924.7755, Δ = −33.4334 m³/h. CCHP gas: D01 3521.5486 against V00 3554.9819, Δ = −33.4334 m³/h. The EC1 0.2 MW cold injection lowers CCHP_C from 7.9326 to 7.7326 MW, so the CCHP gas change accounts for the whole GS1 change to within 8e-6 m³/h. The 11.145 m³/h GB demand contributes nothing to GS1, flows or pressures.
- Verdict: confirmed, with tighter evidence than the report gives (see A9).

### V-5 DI-17 — inconsistent heat flow-reversal update
- Code: when `m_pipeH(i)<0`, the code swaps `Rfn_H/Rtn_H` relative to the previous orientation [F MAIN:158–165]. `m_pipeH` and `m0_H` keep their sign, so `G_H(i,i)=1/(S_H·m_pipeH)` [F MAIN:183] is negative on the next pass. Averaging then mixes iterates expressed in different orientations [F MAIN:383]. The sign is restored only for reporting [F MAIN:408–412]. Pipe 9 is local 9→10 = N37→N18 [F `Hdata.m:121`; `h_text.m:12–13`].
- I00 instrumented legacy run [R `RUNS/I00_instr_abc1`; its final `Ts_H` is bitwise equal to V00, max |Δ| = 0]:
  - `minG_H` is negative in iterations **3–12** exactly. The values run −148, −141, −260, −504, −1059, −1293, −2992, −4346, **−15217**, −10480. From iteration 13 on the value is +0.133.
  - Pipe-9 history (`hist_mH`, recorded after averaging): 13.73, −34.22, −21.68, −19.59, −2.63, −9.29, 6.11, 10.95, … , 15.91, matching the report. The reported final value is −15.914 in the original orientation.
  - `hist_dmH` is non-monotone: 16.09 at iteration 6, then 30.80 at iteration 7. Iter_H = 19.
  - The minimum rcond values are rcond(Y_H) 1.18e-8, rcond(Cs) 2.2e-4 and rcond(Cr) 3.5e-4.
- N04, orientation-consistent update [R `RUNS/N04_reversal_fix_instr`; its MOD_NOTE flips `m_pipeH(i)` and `m0_H(i)` at L163]:
  - min G = +0.133 in all iterations, and Iter_H = 17.
  - `hist_dmH` decreases monotonically from 491.6 to 0.0078.
  - Against V00: max |ΔTs| 2.34e-11 °C, max |ΔTr| 4.5e-13 °C, max |Δm| 0.00348 t/h, ΔHS1 −1.44e-4 MW. All match the report.
- Device and HS2 = 0 cases:
  - I01 (D01 inputs): min G −5.73e3, rcond(Cs) = 0 at iteration 12, Iter_H 25.
  - I02 (D02 inputs): min G −1.07e5, rcond(Cr) = 0 at iterations 3, 5 and 7, Iter_H 19 [R].
- Verdict: confirmed, with a wording correction (A1) and a logging note (A5).

### V-6 DI-18 — execution and acceptance gaps
- Code [F]:
  - Cold runs `for Iter_C=1:100` with break on `MAX_mERROR_C<=Tol` (MAIN:56, 103–106). Heat runs `for Iter_H=1:100` with the same pattern (MAIN:153, 384–388). No flag is set after either loop.
  - Gas runs `while I_ERROR_G>=Tol_ERROR_G` with no cap, and `I_ERROR_G=max(ERROR_G)` (MAIN:522, 543).
  - `shut=mpoption('VERBOSE',0,'OUT_ALL',0)` is built but never passed (MAIN:458). `% mpopt = mpoption('pf.enforce_q_lims', 1)` is commented out (MAIN:459). `E_results=runpf(E_data)` has no success check (MAIN:460). The V00 `octave.log` shows the full MATPOWER report ("PF successful", 3 NR iterations), consistent with `shut` being unused.
- N03 (no averaging, gas capped at 500 iterations) [R `RUNS/N03_no_damping_instr`]:
  - Heat: Iter_H = 100 and MAX_mERROR_H = 247.46 t/h. The tail of `hist_dmH` repeats ≈257.6 / 467.1 / 247.5, an approximately 3-periodic cycle. The script continues, and `HS1` and `Q_loss_H` (3.404 MW) are still produced.
  - Gas: `hist_dG` = [3454.99, NaN], so NaN appears at iteration 2. All 103 pipe flows and all 103 `ERROR_G` entries are NaN, `I_ERROR_G` = NaN and `Iter_G` = 3. GS1 = NaN and 99 node pressures are NaN. The loop exited before the 500 cap, through `NaN>=tol` being false.
  - Cold: converged in 3 iterations (tree).
- Octave semantics check [R compute-host, Octave 10.3.0]: `max([1 NaN 3])` = 3, `max([NaN NaN])` = NaN, `NaN>=0.001` = 0.
- Verdict: confirmed, with the refinement in A2.

---

## 3. Additional cross-checks (not high severity)
These were done while reading the source; no corrections were needed.
- DI-01: `Edata.m:266` reads `55 107 0.063 0.04092 …`. Local 55 = N79 [F `e_text.m:58`], local 107 = N131 [F `e_text.m:110`] and local 22 = N22 [F `e_text.m:25`]. Rows 267–268 read `21 108 0.148…` and `20 109 0.151…` [F]. Cold pipe 6 is 3→7, 440 m [F `Cdata.m:22`].
- DI-05: `Cdata.m:10–13` = 0.230 / 1.990 / 2.780 / 2.980. `time_cload` row 1 = 1.803 / 1.739 / 1.530 / 2.907, and rows 2–4 keep 0.230 / 1.990 [F `Cdata.m:27–30`]. The cold plot preset is `ylim([6.86 7.02])` [F MAIN:906].
- DI-15 / DI-16: `nodeH(51,4)` = 10.001 [F `Hdata.m:55`] and `nodeH(104,4)` = 10 [F `Hdata.m:108`]. Pipe 104 is 104→1, 1000 m, D 300 [F `Hdata.m:216`].
- DI-24: `design_claude_2026-10-25/audit/demo/experiments/branch_loading_check.json` lists 11 V00 overloads (E13–E18, E27–E30, E111), with E111 at 15.274/8.71 MVA = 175.4 %. A02, A03 and A04 have 5, 6 and 11 overloads [R].
- DI-26: in I00, gas pipes 78 and 87 carry 2.38e-5 m³/h and min rcond(Y_G) = 1.55e-7 [R `RUNS/I00_instr_abc1`].
- Paper page 9 prints 18.271 Mvar. Page 10 prints 8.927…, 19.636…, 14.178, 5.701, 1.242 and 19.506 [P pdftotext pp.9–10].

---

## Appendix A — corrections and refinements to `demo_static_audit.md`

The original report is not edited. The items below should be read as errata.

- **A1 (DI-17, wording).** The report says "The flip count alternates 2/0/2/1". The instrumented quantity `nrevH = sum(Rfn_H~=fn_H)` is the *number of pipes currently in reversed orientation relative to the input orientation*. It is not a per-iteration flip count. The recorded sequence for iterations 1–19 is 0, 0, 2, 0, 2, 0, 2, 1, 2, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1. It alternates until iteration 11 and stays at 1 (H9) from iteration 12 on [R I00]. The conclusion (orientation oscillation during the negative-G phase) is unchanged.
- **A2 (DI-18, refinement).** NaN false convergence happens only when *every* entry of the increment vector is NaN, because Octave's `max` ignores NaN unless all entries are NaN [R compute-host check]. In N03 all 103 gas flows became NaN, so `I_ERROR_G` = NaN and the `while` condition was false [R]. A *partial* NaN, for example a single zero-flow leaf pipe, would be silently dropped from the stopping test in all three loops (MAIN:103, 384, 543). Such a pipe would not stop the loop or raise a flag, and the run could be reported as converged with NaN entries in the result. Wrapper guards must therefore use `any(~isfinite(·))` on states and increments, never `max`. This adds a failure mode and does not contradict the report.
- **A3 (§4.3 vs §4.6, internal inconsistency).** §4.3 says the gas network takes "Iterations: 23 at tol 0.001", while the §4.6 table gives 22. The workspace counter `Iter_G` = 23 [R V00]. As the report itself notes (MAIN:521, 544), the counter is one more than the number of iterations, so the gas loop ran **22** iterations.
- **A4 (DI-24, precision).** The report gives E27–E29 as "147–150 %". The loadings are 1.491, 1.473 and 1.466, which is **147–149 %** [R `branch_loading_check.json`].
- **A5 (DI-17, logging note).** The report links the zero rcond in D01/D02 to Octave "singular matrix" warnings. Those warnings appear in the D01 log (1), the I01 log (1) and the D02 log (3). They are **absent** from the I02 log, although I02 recorded rcond(Cr) = 0 at iterations 3, 5 and 7 and its final state is bitwise identical to D02 (max |ΔTs| = 0, HS1 29.50777 in both) [R]. Warning output is therefore not a reliable detector of singular steps. A wrapper should record rcond, or the equivalent, directly.
- **A6 (DI-09, sensitivity).** The physical pipe loss depends slightly on the t/h→kg/s factor in Φ. With the legacy 0.278 it is 0.9452 MW; with the exact 1/3.6 it is 0.9459 MW. The overstatement is 31.4 % or 31.3 %. This is negligible and connects to DI-23.
- **A7 (DI-12, detail).** In D01, Ts at N108 falls by 2.87 °C, from 117.98 °C in V00 to 115.12 °C. The GB gas is likewise misplaced to Gnode 78 (N108) [R]. The heat and gas sides are permuted consistently with each other, which is why the error is invisible from either network alone.
- **A8 (register).** The report header refers to `demo_issues.json`, which did not exist when the agent was interrupted. It has now been produced. The report's compound labels were mapped onto the required enums, and the original label is kept in each issue's `severity_in_report`. The mapping rules are:
  - Severity ranges take the upper value, so medium-high → high and low-medium → medium.
  - info and negligible → low.
  - "low (legacy) / high (wrapper)" and "high (wrapper)" → high.
  - "deferred" (DI-16) → medium, by analogy with DI-15. DI-16 was not run.
  - Classes use the required set. Assembly errors (DI-12/13) stay under INPUT with `secondary_class: assembly`, as in the report.
- **A9 (DI-13, stronger evidence).** The D01 change in GS1 equals the change in CCHP gas to within 8e-6 m³/h (both −33.4334 m³/h), and that change is fully explained by EC1 reducing CCHP_C by 0.2 MW. This isolates the zero contribution of the 11.145 m³/h GB demand more directly than the report's "reported − solved = 11.145" statement.

No claim among the verified items needed reversal.
