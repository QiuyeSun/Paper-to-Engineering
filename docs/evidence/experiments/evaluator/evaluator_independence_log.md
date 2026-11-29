# Evaluator independence log

System under test: `Demo/多能流计算/MAIN.m` (sha256 `feee9a28…`, 964 lines, CRLF).
Evaluator code: `ai4r-ies134/evaluator/ies134eval/` (written in this session, 2026-10-25).

Rule followed: governing equations come from the IES-134 system paper and standard formulations; MAIN.m is
consulted only for constants, units and conventions that the paper does not state, and to identify which
workspace variable holds which physical quantity. Every consultation is listed below in chronological order.
No MAIN.m code was copied into the evaluator. The evaluator does not use MAIN.m's algorithms: no
successive substitution with G = 1/(S|f|), no 50 % damping, no direction-swap bookkeeping. It uses Newton
hydraulics, linear temperature solves and its own residual functions.

## A. Sources used for the equations (not MAIN.m)

| Topic | Source | Evidence class |
|---|---|---|
| Model classes: AC power flow; gas = mass conservation + Weymouth; heat/cold = node mixing + pipe heat-loss equations (ref. [28]) | System paper §2.1, PDF p.4 | [P] |
| Design temperatures 120/70 °C (heat) and 7/12 °C (cold); gas 0.2–0.4 MPa medium-pressure A | System paper §2.1.2–2.1.4, PDF p.5 | [P] |
| U is printed in W/(m²·K), i.e. per pipe surface area | System paper Tables B3/B4, PDF p.21–24 | [P] |
| CCHP efficiencies (electric 0.3–0.5, heat 0.8–0.9, cooling 1.2), P2G 0.5–0.6, EB 0.95–1, GB 0.75–0.9, EC 4 | System paper Table C3, PDF p.26 | [P] |
| Set points: WT/PV/ES, CCHP 10 MW heat, P2G 3 MW | System paper Table E1, PDF p.32 | [P] |
| Branch π-model and Ybus; complex-matrix power-flow derivatives | MATPOWER User's Manual §3.2; Zimmerman, MATPOWER Tech. Note 2 (2010) | standard |
| Heat/cold network equations (continuity, loop, heat power, temperature drop, mixing) | Liu, Wu, Jenkins, Bagdanavicius, Applied Energy 162 (2016) 1238–1250, doi:10.1016/j.apenergy.2015.01.102 ([W] https://ideas.repec.org/a/eee/appene/v162y2016icp1238-1250.html) | standard / [W] |
| Darcy–Weisbach; Shifrinson λ = 0.11(k/d)^0.25 (rough turbulent, district heating) | Standard hydraulics texts | standard |
| Squared-pressure law, constant 1.27e10 (kPa, km, m³/h, mm), Altshul λ = 0.11(Δ/d + 68/Re)^0.25 | GB 50028-2006 §6.2.5–6.2.6 (recalled; the code is cited as a design basis in system paper §1, PDF p.2–3). Not web-verified: two searches found no copy of the code text. The constant is re-derived from isothermal Darcy–Weisbach in `tests/test_gas.py::test_constant_127e10_is_isothermal_darcy_weisbach` (agrees to 0.2 %) | standard [S] |
| Weymouth friction factor f = 0.032/d_in^(1/3) = 0.009407/D_m^(1/3) | Menon, *Gas Pipeline Hydraulics* (2005), Weymouth equation | standard |

## B. Workspace (`R1_abc1_octave/legacy_ws.mat`) fields the evaluator trusts as inputs

These are listed in `legacy_io.WS_FIELDS_USED`. They are the inputs as used by the run: network tables after
MAIN.m's own modifications, loads for abc=1, and scalar constants. They are inputs, not equations. The
reported state (V, θ, P, f, m, Ts, Tr, source outputs) is read only so that it can be checked.

## C. MAIN.m consultations (chronological)

| # | Lines read | What was looked at | Why (what the paper does not state) | Adopted in evaluator? |
|---|---|---|---|---|
| C1 | `grep '^%%'` → section markers at 8, 111, 414, 432, 462, 475, 553, 648 | Block boundaries only | Locate the blocks so later reads could be limited | No |
| C2 | grep hits 471–483, 519–551 (gas variable names) | Names of the gas variables | Map workspace names to quantities | No |
| C3 | 462–552 (full P2G + gas block) | P2G conversion (466); units kPa, m³/h, mm, m (478–483, 497–498); slack P_GS = 300 kPa at node 1; GB gas added at nodes 78/87/55 (490); f_load = load − supply (492); incidence sign (501–510); Re = D·v·ρ/(1000·uG) (527); λ = 0.11(K/D + 68/Re)^0.25 (530); S = 1.27e10·λ·ρ/D⁵·L/1000·TG/T0 (531); successive substitution + 50 % damping (532–539); stop rule max\|Δf\| < 0.001 m³/h (520, 541–543); P = sqrt(P_GS² − AP) (549) | The paper names Weymouth but gives no constants, units, friction law or boundary pressure. The task also asks for a comparison with the Demo's S formula and Re-dependent λ | Yes, as the reproduced **code law** (check G3) and as variants (G4: Re = vd/ν, following the comment at 480; G5/G7: Weymouth, absolute pressure). The law form and constant are also the GB 50028 standard form, re-derived in a test. The solver is not adopted. |
| C4 | grep hits in 14–931 for heat names; read 111–200 | cp = 4.186, ρ = 943, K = 0.5 mm, α = 0.3 (115–118); HS2 = 0 → 0.114 hack (119–121, not triggered in R1); temperatures stored relative to ambient, initial Ts = 120, Tr = To = 70 (130–133); cload = load − supply − dis (134–139); m in t/h: loads use 3.6 (156), the exponent uses 0.278 (195); λ = 0.11(K/D)^0.25 and S = 6.25e-2·λ/ρ/D⁵·L·(1+α)/1000 (181–182); G = 1/(S·m) without abs (183); direction swap (158–165); U·π·D·L exponent (195) | Paper gives no hydraulic constants, unit of mass flow, ambient temperature, or the convention used for temperature storage | Constants are taken from the workspace, not from the code text. The evaluator uses Darcy–Weisbach in SI units; 6.25e-2 = 8/(π²·3.6²) is exactly Darcy–Weisbach for t/h. The 0.278 factor is offered only as an explicit option (`exp_mass_scale = 1.0008`) to separate a constant effect from a stopping-rule effect. The U·πD convention follows the paper's W/(m²·K) unit and was confirmed against the workspace Fai_H before this read |
| C5 | 355–461 | Return/supply update (358–378); stop rule \|Δm\| ≤ 0.01 t/h, damping (380–388); slack heat HS1 = (m1 − m104)·cp·(Ts1 − Tr1)/3.6/1000 (391); conversion back to absolute °C (392–393); sign restore (408–412); CCHP chain COP_C = 1.2, η_H = 0.9, η_Q = 0.5, η_E = 0.4, LHV = 9.97 (416–430); electric data assembly (433–453); `runpf(E_data)` with default options, no Q-limit enforcement (458–460) | Stopping-rule quantification is requested; η_Q and the order of the CCHP chain are not in the paper; electric option settings are needed | The CCHP chain order is used to write the identity checks (in `coupling.py`, from the paper's device description plus η values from the workspace). The HS1 formula is checked against the enthalpy-exact formula (H7b). No Q-limit enforcement in own NR/pandapower, so the run is matched |
| C6 | 1–40; grep 25–28, 55–109; read 41–65, 90–110 | Cold block: Ta = −5 °C, Ts = 7, Tr = To = 12 in absolute °C (25–28); load mass = cload·3.6e3/cp/(Tr − Ts) (59); same hydraulics with ρ = 1000 (64–66); temperature propagation and mixing (81–96); stop rule (98–106); CCHP_C = (m1 + m2)·cp·(Tr1 − Ts1)/3.6/1000 (109) | Cold-network sign convention and ambient temperature are not stated in the paper | Ambient comes from the workspace. The cooling sign convention is written independently: load = cp·q·(To − Ts) |
| C7 | 553–647 | Meaning of reported variables: DS_*, WT1_*, CCHP_P/Q_E (563–568); Results tables; GS1_G = f1 + f103 (593); supply_H overwrite (608–609); heat loss formula (624); cold loss formula (644) | Map workspace outputs to physical quantities for the checks | No equation adopted. Two items found: a label swap (565–568) and loss-formula issues (624, 644), see report §5 |
| C8 | `grep 'for Iter\|while\|break'` → 56, 153, 522, 105, 387 | Loop caps (100 iterations for heat and cold; gas has none) | To build the tolerance-tightened scratch run R1-tight | Only in the scratch copy for R1-tight (see below) |

Not consulted: MAIN.m 200–354 (assembly of the heat mixing matrices), 66–80 (except grep hits), and
648–964 (plotting). The data files Edata/Gdata/Hdata/Cdata/EB_GB_TS_EC/WT_PV_ES_P2G and the label files
e_text/g_text/h_text/c_text were read as data.

## D. Modified legacy run (R1-tight), evidence class [R]

A scratch copy `/tmp/evaluator_tight_demo` on compute-host was made from the byte-identical legacy copy, and only
these numerical-tolerance lines were changed (`R1tight_octave/MAIN_tight.diff`): 55 (Tol_ERROR_C 0.01 → 1e-9),
56 (cold cap 100 → 500), 152 (Tol_ERROR_H 0.01 → 1e-9), 153 (heat cap 100 → 500), 520 (Tol_ERROR_G 0.001 →
1e-8), and 522 (gas loop cap Iter_G < 500 added). Model, data and given powers are unchanged. The case is
therefore the same case, solved to a tighter tolerance. The run used the same runner, `run_legacy_demo.m`,
with abc = 1. Original files and the legacy copies on compute-host were not edited.

## E. Remaining dependence on the system under test (not independent)

1. Inputs: all network tables, loads and constants come from the run's workspace. An input error introduced
   by MAIN.m before solving (for example a wrong load mapping) would not show up as a residual here. That
   check belongs to the data-alignment audit, not to this evaluator.
2. The gas G3 code law reproduces MAIN.m:527–531 by design, including the ρ·v·d/uG Reynolds number, so that
   the code's solution can be tested against its own law. Its physical correctness is examined separately
   through the variants (G4, G5, G7).
3. pandapower's Newton solver descends from PYPOWER, a port of MATPOWER. Its agreement with MATPOWER to
   1.7e-15 p.u. shows the same iterate path. It validates the case conversion, not an independent
   algorithm. The own Newton–Raphson in `electric.py` is the algorithmically independent check (agrees to
   1e-11 p.u.).
4. The design temperatures 120/70 and 7/12 °C are taken from the paper, not from MAIN.m. They coincide with
   MAIN.m:26–28, 131–133.
