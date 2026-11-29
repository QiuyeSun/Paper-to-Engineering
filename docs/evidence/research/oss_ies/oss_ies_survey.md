# Open-source and mainland-available engines for electric–gas–heat(–cold) steady-state energy flow: survey and engine strategy for IES134

Date: 2026-10-25. Output dir: `design_claude_2026-10-25/research/oss_ies/`. Server run dir: `gpu-host:~/code/ai4r-ies134/runs/oss_ies/`.

Evidence classes: **[F]** file evidence (path:line); **[U]** user statement; **[P]** paper claim; **[S]** static inference; **[R]** our run result (run dir given); **[W]** web source (URL in §12). Server source-code reads are tagged [F] with the server path, e.g. [F gpu-host:…/pandapipes/pf/derivative_toolbox.py:146].

**Status statement.** Every model built in this survey is a **derived case**. None is the legacy case. The toy networks in §7.1 are illustrations. The IES134-scale rebuild in §7.2 is a derived engine (pandapipes with the Demo pipe laws injected by a code patch), fed with nodal flows taken from the legacy R1 run. Agreement there shows that the port is faithful. It does not show that the physics is correct, and it is not independent evidence: the legacy R1 values come from the same implementation as the paper. No original file was modified. Nothing was installed into the shared `ai4r-ies` env. All test installs went into an isolated venv on gpu-host.

---

## 1. Bottom line

1. **No open-source tool reproduces the legacy Demo out of the box** [R §7]. The Demo's laws are a Shifrinson-type λ = 0.11(K/D)^0.25 with a (1+α) along-the-way factor for heat and cold, an exponential temperature drop, and GB 50028 p² gas flow with an Altshul λ(Re) and a Re that carries an extra ρ factor. Every mainstream tool uses Nikuradse, Colebrook or Swamee–Jain friction instead, and many add laminar 64/Re terms, compressibility Z and gauge-pressure handling. Default pandapipes physics gives heat pressure drops 22–23 % lower on a toy loop [R §7.1]. With the paper's 300 kPa read as gauge, the gas pressures it gives at IES134 scale are 109 kPa higher [R §7.2].
2. **Fidelity engine for the legacy case (role a): keep the unmodified MATLAB Demo running in GNU Octave 10.3 + MATPOWER 8.1.** This is already proven by R1 [F `experiments/R1_abc1_octave/RUN_NOTE.md`]. The full MATPOWER 8.1 self-test suite also passes under Octave 10.3 from the pip wheel: 16648 passed, 5015 skipped (optional commercial solvers), 0 failed [R §6.3]. Python → Octave → MATPOWER via `oct2py` works too [R §6.3]. No MATLAB licence is needed. Do not port the legacy case to replace this engine.
3. **Generic engine for arbitrary node count and topology (role c; Readme stage 1.2): pandapower + pandapipes (BSD-3, PyPI, active; pandapipes 0.16.0 released 2026-10-16), run as a two-profile engine.**
   - Profile "demo-law" is a thin plug-in. It patches λ and sets ζ = αλL/D (implementation in `scripts/ies134_scale_check.py`), uses constant-property fluids, and puts gas pressure on an absolute basis.
   - Profile "standard" uses pandapipes' native physics.
   - At full IES134 size the demo-law profile reproduces the legacy **gas** network to 8×10⁻⁴ m³/h and 0.05 kPa. It reproduces the legacy **heat hydraulics** to 0.003 t/h [R §7.2].
   - **Open issue:** the pandapipes 0.16 *thermal* solve did not converge on the IES134 heat supply network once the two extra feed-in nodes (N51 HS2, N104 CCHP) were present. Six configurations failed [R §7.2]. Until this is fixed or worked around (§8.3), temperatures at IES134 scale must come from our own exponential-law propagation or from the legacy code.
4. **Independent cross-checks (role b)** have to come from a *different code base*:
   - our clean-room residual evaluator (exists) [F `experiments/evaluator/evaluator_report.md`];
   - for electricity, MATPOWER against pandapower. pandapower descends from PYPOWER/MATPOWER, so it is only partly independent. ANDES or VeraGrid (ex-GridCal) give independent Newton–Raphson implementations;
   - for heat: TESPy (MIT, a Newton solve over component equations; its UA–LMTD heat loss is exactly the exponential law), SolUtil/Solverz (MIT; a Liu et al. 2016 heat-flow implementation from the Gu Wei group, Southeast University), or pydhn (AGPL-3.0; the 2024 "Verification…" library);
   - for gas: SolUtil GasFlow or GasModels.jl;
   - monee (MIT) solves coupled E–G–H as a square NLP with IPOPT and has its own first-order heat-loss law, so it can serve as a "different-formulation" check.
5. **Optimization-only frameworks are out of scope as flow engines in the first round:** oemof.solph, PyPSA, GasPowerModels/PowerModels OPF, MPNG, ehubx and MESMO-optimization. **So are dynamic or heavyweight stacks:** Modelica (TransiEnt needs ClaRa and is set up for Dymola; Buildings/DisHeatLib are dynamic).
6. **Domestic platform CloudPSS** (Tsinghua team; IESLab and SimStudio IES carry a steady-state energy-flow kernel) has a Python SDK. The SDK is only a thin HTTP client to `cloudpss.net` or a private deployment. It needs a token, the kernel is closed and its formulas cannot be audited, and we found no public price list [R §6.2; W]. Use it only as an optional external comparison if the group already has an account. It must never be on the critical path. Zero new payment [U].
7. **No public IES134 release by the Sun Qiuye group was found** on GitHub, in general web search, on IEEE DataPort or on the NEU faculty site [R §6.4; W]. The only GitHub hit for "IES134" is the user's own *private* repo `QiuyeSun/Paper-to-Engineering` [R gh api: `private=true`].
8. **Benchmark data usable for independent cross-checks exist:**
   - Barry Island (Liu 2016) data, in `rzyu45/PaperDT_supplementary_materials`, MIT;
   - Gu Wei group IES benchmark cases, in `wgu-101/IES-benchmark-cases`, MIT, with steady results;
   - IEEE DataPort 118-bus + 280-node heating set (Yao);
   - the Mendeley 2019 data already in ROOT.

   These let us check engines on cases with published answers, in addition to the self-referential IES134 case.

---

## 2. Requirements used for the assessment

| Req | Source | Implication |
|---|---|---|
| R1 first round = E–H–G coupled steady state; cold only as the legacy needs it; no dispatch/dynamics | [U] | dynamic Modelica / OPF tools not needed now |
| R2 legacy fidelity: reproduce Demo numbers, label modified runs as derived | [U], task rules | need a way to run the *exact* legacy laws |
| R3 independent cross-check; same-implementation agreement is not truth | task rules | need different code bases / formulations |
| R4 Readme 1.2: "support any node size / topology", automated env setup without manual intervention | [F `Readme.md` 阶段一 2] | generic, scriptable, pip/conda-installable, headless |
| R5 mainland China: PyPI/conda work, GitHub intermittent, no sudo, zero new payment | [U], task rules | prefer PyPI wheels; avoid MATLAB/commercial; pin versions |
| R6 2019 paper (9-6-7 case) and IES134 migration later | [U] | electric engine must expose Jacobian (MATPOWER `makeJac`, pandapower internal J) |

---

## 3. What a "fidelity engine" must reproduce: the legacy Demo laws

| Sub-network | Legacy law (Demo) | Evidence |
|---|---|---|
| Heat/cold hydraulics | Δp[kPa] = S·m\|m\|, m in t/h, S = 6.25e-2·λ/ρ/D⁵·L·(1+α)/1000; λ = 0.11(K/D)^0.25, K = 0.5 mm, α = 0.3, ρ = 943 (heat) / 1000 (cold). 6.25e-2 is 8/π²/3.6² = 0.062544 rounded (−0.07 %) [S]. This is Darcy–Weisbach with a rough-turbulent Shifrinson-type λ, which matches Chinese DH design practice [S, standard recognition, not web-verified]. | [F `Demo/多能流计算/MAIN.m`:13–16, 64–65, 115–118, 181–182] |
| Heat/cold thermal | T_out − Ta = (T_in − Ta)·exp(−U·π·D·L/(cp·1000·m·0.278)), with D the inner diameter, U in W/(m²K), cp = 4.186 constant, Ta = −5 °C; mass-weighted mixing. 0.278 ≈ 1/3.6 (−0.08 %) [S]. | [F MAIN.m:25, 130, 187–190] |
| Heat solution method | fixed point with 50 % damping and orientation flips (DI-17, DI-19) | [F `audit/demo/demo_static_audit.md` DI-17, DI-19] |
| Gas | P₁² − P₂² = 1.27e10·λ·ρ·L/1000·Q\|Q\|/D⁵·TG/T0 (GB 50028 medium/high-pressure form, Z omitted), P in kPa on the absolute basis the formula requires, P_GS = 300 used directly. λ = 0.11(K/D + 68/Re)^0.25 (Altshul), K = 0.15 mm. Re = D·v·ρ/(1000·ν), i.e. true Re × ρ (DI-20). | [F MAIN.m:478–483, 526–531, 549]; [F demo_static_audit.md DI-20, DI-21] |
| Electricity | MATPOWER `runpf` (AC NR), legacy options | [F MAIN.m:458–460] |
| Coupling | one pass, exact under the current control (DI-29) | [F demo_static_audit.md:263] |

The isothermal Darcy p² law, with pandapipes-style normal-state constants (p_n = 101.325 kPa), gives the factor 16·p_n/(π²·3600²)·10¹² = 1.267×10¹⁰ in GB 50028 units. So GB 50028 is exactly isothermal Darcy with Z = 1 and absolute pressure, and the 1.27e10 constant is 0.2 % high [S, derived here]. Our pandapipes rebuild confirms this numerically (G2 in §7.1: Δp 0.2 % lower) [R].

---

## 4. Master comparison table

Columns (a), (b) and (c) give suitability as (a) fidelity engine for the legacy IES134 model, (b) independent cross-check, and (c) generic arbitrary-topology engine. Ratings are Yes / Partial / No. Versions and dates are from PyPI JSON and GitHub releases, queried 2026-10-25 [R `gh api`, PyPI JSON].

| Tool | License | Latest release (date) / activity | Lang | Sub-networks, devices | Solver | Octave / Python | Mainland install | (a) | (b) | (c) |
|---|---|---|---|---|---|---|---|---|---|---|
| **MATPOWER** | BSD-3 (code; case files excluded) | 8.1 (GitHub release 2025-07-13); master pushed 2026-10-12 | MATLAB/Octave | electricity: PF, CPF, OPF, MOST; MP-Core flexible framework, 3-phase proof of concept | NR, FDXB/FDBX, GS, Z-bus Gauss, fsolve; MIPS | Octave ≥ 6.2 for all features; Octave 10.3 test suite passes [R §6.3] | `pip install matpower` (wheel 8.1.0.2.3.0, 2026-02-25) – works [R]; conda Octave | **Yes** (electric part = legacy engine) | Partial (same code as legacy) | **Yes** (electric) |
| matpower-pip | MIT (wrapper) | v2.3.0 (2026-02-25) | Python | bundles MATPOWER 8.1 unchanged; no `extras/` folder in the wheel [R ls] | via oct2py or matlab.engine | Octave default | PyPI | infra | infra | infra |
| oct2py | MIT | 6.1.1 (2026-08-23), Py ≥ 3.11 | Python | Python↔Octave bridge | – | – | PyPI; `start_instance()` + `runpf(case118)` OK in 1.7 s [R] | infra | infra | infra |
| MPNG | BSD-3 | no release; last push 2023-09-13 | MATLAB | power + natural gas **optimal** flow (OPGF), via MATPOWER user constraints | OPF (MIPS etc.) | MATLAB ≥ R2016b, MATPOWER ≥ 7 stated; Octave not stated | GitHub | No | Partial (gas OPF only) | No |
| PYPOWER | BSD | 5.1.21 (PyPI 2026-08-01) | Python | electricity (MATPOWER 4-era port) | NR/FD/GS, OPF | Python | PyPI OK [R] | No | Partial (shared lineage with MATPOWER) | Partial |
| **pandapower** | BSD-3 | 3.5.6 (2026-10-07); env has 3.3.3 | Python | electricity (balanced/3-ph PF, OPF, SC, state estimation); MATPOWER/PSS/E/CIM converters | NR (PYPOWER-derived), others | Python | PyPI/conda | No (not the legacy code) | Partial (lineage) | **Yes** (electric) |
| **pandapipes** | BSD-3 | 0.16.0 (2026-10-16); develop pushed 2026-10-23 | Python | gas (lib fluids incl. methane/lgas/hgas/H₂), water/heat; pipes, valves, pumps, compressors, pressure control, flow control, heat exchanger, heat consumer, circulation pumps, mass storage; **multinet** coupling with pandapower: P2G, G2P, Gas→Gas controllers; P2H/H2P added 0.16 (not exported in `__init__`); **no CHP gas→heat+power controller** [F gpu-host:…/pandapipes/multinet/control/] | Newton on hydraulics, then thermal (sequential) or bidirectional | Python ≥ 3.10 | PyPI/conda | Partial: with demo-law plug-in, gas and heat hydraulics are exact at IES134 scale; heat thermal did not converge [R §7.2] | Partial (with native physics it is a different formulation) | **Yes** (gas, heat) |
| pandaprosumer | BSD-3 | 0.1.3 (2025-11-24) | Python | prosumer elements: heat pump, booster HP, ICE CHP, chiller, gas/electric boiler, heat storage, solar thermal, dry cooler | controller-based time series on top of pandapower/pandapipes | Py 3.10–3.11 only; pins numba==0.59.1, pyomo==6.6.1, CoolProp==6.7.0, simbench==1.4.0 [W PyPI] | PyPI OK in an isolated venv [R] | No | No | Partial (device library for later) |
| PowerModels.jl | BSD-3 (LANL) | v0.21.7 (2026-10-08) | Julia | electricity; OPF formulations; native `compute_ac_pf` (NLsolve) | JuMP + Ipopt etc. | Julia | Julia pkg server reachable (301); USTC mirror reachable (302) [R] | No | Partial | Partial |
| GasModels.jl | BSD-3 (LANL) | v0.13.4 (2026-07-30) | Julia | gas: Weymouth (p_i² − p_j²) = w f\|f\|, λ given as data; steady and transient formulations | optimization (gf as feasibility, Ipopt/Juniper) | Julia | as above | No (λ must be fixed per pipe; Demo λ depends on Re) | Partial (gas) | Partial |
| GasPowerModels.jl | BSD-3 | v0.7.0 (2024-02-02), no activity since | Julia | joint gas–power: gpf, opf, mld, ne | JuMP (Juniper/Ipopt/Cbc) | Julia | as above | No | Partial | No (stale) |
| PowerModelsDistribution.jl | BSD-3 | v0.16.0 (2024-09-18); main pushed 2026-10 | Julia | unbalanced distribution PF/OPF; native PF | JuMP | Julia | as above | No | Partial (electric) | Partial |
| DHNx | MIT | 0.0.4 (2025-12-01) | Python | DH topology, oemof-based optimization; **simulation only for tree networks** (asserts `is_tree`); λ = 0.07·Re^−0.13·D^−0.14; exponential thermal [F gpu-host:…/dhnx/simulation.py:43, 315–321, 737] | explicit tree sweep | Python | PyPI OK [R] | No (IES134 heat has 1 loop) | No | No |
| **TESPy** | MIT | 0.11.3 (2026-10-15) | Python | thermal engineering components incl. Pipe/SimpleHeatExchanger with Darcy (Blasius/smooth/Colebrook regimes) or Hazen–Williams; heat loss via UA·LMTD to Tamb (exactly exponential); CoolProp fluids [F gpu-host:…/tespy/components/heat_exchangers/simple.py:536–590; …/fluid_properties/helpers.py:138–183] | global Newton over all component equations | Python ≥ 3.11 | PyPI OK [R] | No | **Yes** (heat; independent code) | Partial (component-wise network build; meshed OK via splitters/mergers [S]) |
| uesgraphs | MIT | 2.2.3 (2026-07-29) | Python | district-system graphs; Modelica (AixLib) code generation; quasi-static DH via pandapipes | – / pandapipes | Py ≥ 3.12 for 2.2.3 (pip took 2.2.2 on 3.11); **pins pandapipes==0.13.0** [W PyPI] | PyPI OK [R] | No | No | No (data/graph tool) |
| **pydhn** (the 2024 "Verification…" library) | **AGPL-3.0** | no release/PyPI; last commit 2025-06-09 (fix: Reynolds/friction #6) | Python | DH: pipes (insulation/soil model), consumers, producers, valves, pumps; NetworkX | steady hydraulics by loop method; thermal steady and Lagrangian dynamic; friction 64/Re, Haaland (turbulent), Colebrook-based transition [F gpu-host:…/pydhn/components/base_components_hydraulics.py:29–140] | Python | `pip install https://codeload.github.com/idiap/pydhn/zip/refs/heads/main` OK; `git+` fails (no git on gpu-host) [R] | No | **Yes** (heat; independent; AGPL means use as an external tool only) | Partial (heat only, beta) |
| MESMO (TUM CREATE) | MIT | 0.5.0 (2021-11-11); develop pushed 2024-09 | Python | electricity (multi-phase) + **radial** DH/DC + DERs | nonlinear simulation + convex optimization (CVXPY/HiGHS) | Python | GitHub only; **the PyPI name `mesmo` is a different project** (bloxbean, 0.1.0rc8) [W PyPI] | No | No | No (radial thermal, stale) |
| oemof.solph | MIT | 0.6.5 (2026-09-07) | Python | multi-carrier LP/MILP dispatch/investment | optimization | Python | PyPI | No | No | No (no network physics) |
| PyPSA | MIT | 1.4.0 (2026-10-09) | Python | electricity (nonlinear AC PF available); other carriers as links/stores | LP/MILP + NR PF (electric) | Python | PyPI | No | Partial (electric PF only) | No (no gas/heat physics) |
| ehubx | GPL-3.0 | 2.3.1 (2026-07-26) | Python | energy-hub optimization (EMPA) | optimization | Python | PyPI | No | No | No |
| **monee** | MIT | 2.2.0 (2026-09-26); pushed 2026-10-24 | Python | coupled E–G–H in one directed graph; CHP, P2H, P2G, G2P, G2H; MATPOWER/pandapower/SimBench import | **no native solver**: square NLP via CasADi/IPOPT (default), GEKKO, Pyomo; gas Weymouth with Swamee–Jain modes; heat Darcy–Weisbach; heat loss **first-order** T_out = T_ext + α(T_in − T_ext), α = ṁc_p/(ṁc_p + UA) | Python ≥ 3.11 | PyPI OK (pulls casadi, gekko, pyscipopt) [R] | No (different thermal law) | **Yes** (different formulation, E–G–H) | Partial (young; NLP robustness unproven at our scale) |
| **SolUtil + Solverz** (Gu Wei group, SEU) | MIT / see repo | SolUtil 0.1.0 (2026-09-12); Solverz 0.11.1 (2026-09-11) | Python | PowerFlow (reads MATPOWER .m), GasFlow, **DhsFlow = Liu et al. 2016 model** (exp attenuation exp(−λL/(c_p\|m\|)), loop pressure K·m\|m\|, temperatures relative to Ta) [F local copy of `SolUtil/energyflow/dhs_flow.py`:17–24, 237, 286, 340] | symbolic → numeric NR (`nr_method`); hydraulic sub-model uses IPOPT via Pyomo | Python ≥ 3.10; needs an `ipopt` executable | PyPI (not probed); ipopt from conda-forge | Partial (pipe K is an input, so Demo S can be fed directly [S]) | **Yes** (heat/gas; independent) | Partial |
| MATHN (Yao, Cardiff/SEU) | MIT | single commit 2026-06-14 (code dated 2022-08-14) | MATLAB | heat networks in **quality regulation** (mass flows fixed), quasi-dynamic finite differences; MATPOWER for electricity; 5/46/548-node cases | Jacobi/Gauss-type | MATLAB (Octave not tested) | GitHub | No (no hydraulics) | Partial (thermal only) | No |
| EnergyCircuitTheory (Chen Binbin, Tsinghua) | MIT | last push 2023-03-03 | Python | 7-node gas, 6-node heat: steady + dynamic energy-circuit flow | frequency-domain energy-circuit | Python | GitHub | No | Partial (method demo) | No (case-specific code) |
| ANDES | GPL-3.0 | 2.0.0 (PyPI 2026-03-12) | Python | electricity PF, TDS, eigenvalue | NR (symbolic models) | Python ≥ 3.11 | PyPI OK [R] | No | **Yes** (electric, independent NR) | Partial (electric) |
| VeraGrid (ex-GridCal; `SanPen/GridCal` now redirects to `SanPen/VeraGrid` [R gh api]) | MPL-2.0 | veragridengine 6.7.20 (2026-10-22); GridCalEngine 5.4.1 frozen 2026-02 | Python | electricity PF/OPF/SC/etc.; "fluid" devices are hydro/P2X planning nodes, not gas/heat pipe physics [F gpu-host:…/VeraGridEngine/Devices/Fluid/] | NR, others | Python | PyPI OK (150 s) [R] | No | **Yes** (electric) | Partial (electric) |
| OpenModelica | OSMC-PL (GPL/AGPL-style dual) | 1.27.1 (2026-09-08) | Modelica | environment | DAE | OMPython 4.1.0 on PyPI | build.openmodelica.org reachable [R]; no sudo, so binaries need a container | No | Partial (heavy) | No (first round) |
| Modelica Buildings (LBNL) | BSD-style (LBNL) | v14.0.0 (2026-10-05) | Modelica | DHC package (dynamic) | DAE | – | GitHub | No | Partial | No |
| TransiEnt | BSD-3 | v3.0.0 (2025-09-06) | Modelica | electricity + gas + DH grids, dynamic | DAE; needs ClaRa, set up for Dymola (commercial) [W TUHH] | – | GitHub | No | No | No |
| DisHeatLib (AIT) | BSD-3 | v1.0.0 (2022-02-14); last push 2025-03-11 | Modelica | DH on IBPSA core, dynamic | DAE | – | GitHub | No | No | No |
| **CloudPSS IESLab / SimStudio IES** | SDK "MIT Licence" (PyPI); kernel proprietary | SDK 5.0.9 (2026-09-30) | cloud | IES planning, steady-state energy-flow kernel ("基于稳态能量流计算内核"), carbon-flow tracking; E/cold/heat/gas/H₂ | closed | Python SDK (`cloudpss.ieslab.IESLabSimulation`) talks HTTP to `CLOUDPSS_API_URL` (default `https://cloudpss.net/`), token in `CLOUDPSS_TOKEN` [F gpu-host:…/cloudpss/utils/httprequests.py:21–24; verify.py:6–14] | PyPI OK [R]; account required; no public price list found [W] | No | Partial (external, non-auditable) | No (closed; vendor lock-in) |
| Liu Xuezhi (Cardiff) combined-analysis code | – | not public | – | Barry Island electricity + DH | decomposed / integrated NR | – | – | No | No (only data via third parties) | No |

---

## 5. Notes per tool family

### 5.1 Electric engines

- **MATPOWER 8.1.**
  - BSD-3 [W GitHub README]. GitHub release 8.1 is dated 2025-07-13 [R gh api]. 8.0 (2024-05-17) introduced MP-Core, `run_pf/run_cpf/run_opf`, an fsolve PF and a Z-bus Gauss PF [W matpower.org/news].
  - Requirement for all features: "GNU Octave version 6.2 or later" [W README].
  - The pip wheel `matpower==8.1.0.2.3.0` (2026-02-25, MIT wrapper by yasirroni) bundles MATPOWER 8.1 "without changing anything" [W matpower-pip]. It has no `extras/` directory [R ls on gpu-host].
  - In our run the full `test_matpower` suite ran under Octave 10.3.0 (§6.3). Tests that need optional commercial solvers are skipped.
  - MP-Core is designed for new element types, so gas and heat elements *could* be written as MP-Core extensions. No such implementation exists, and doing it is not advisable for round 1 [S].
  - MATPOWER exposes `makeJac`/`makeYbus`, which the 2019 J_r/J_R reproduction needs [S].
- **pandapower** is the obvious Python electric engine. It reads MATPOWER cases through `pandapower.converter.from_mpc`. It is not fully independent of MATPOWER, because its NR core is PYPOWER-derived [W pandapower GitHub description: "based on PYPOWER and pandas"].
- **ANDES** (GPL-3.0) and **VeraGrid** (MPL-2.0) give genuinely different NR implementations. Both installed from PyPI in the mainland [R]. Either can serve as the "different implementation" for the electric part of the cross-check.
- **PYPOWER** is maintained (5.1.21, 2026-08) but is a MATPOWER-4-era port. It is useful only as a lightweight Python fallback.

### 5.2 pandapipes: physics as implemented in 0.16.0 (source read on gpu-host)

- **Friction** [F gpu-host:…/pandapipes/pf/derivative_calculation.py:195–252; derivative_toolbox.py:217–232]:
  - `nikuradse` (default) adds the laminar term everywhere: λ = 64/Re + 1/(−2 log₁₀(k/(3.71 d)))² for liquids, and 64/Re + 1/(2 log₁₀(d/k) + 1.14)² for gas.
  - `colebrook` is solved iteratively (Newton since 0.13).
  - `swamee-jain` is explicit.
  - **No Shifrinson or Altshul option, and no user-supplied λ hook.**
- **Local losses:** `loss_coefficient` ζ is added to λL/d [F derivative_toolbox.py:35, 68]. ζ_i = α·λ_i·L_i/D_i therefore reproduces the Demo's (1+α) factor exactly, *if* λ matches [S; R §7.1 H3].
- **Liquid hydraulics:** p_i − p_j = (λL/d + ζ)·m\|m\|/(2A²ρ) + ρgΔh, using the real density (since 0.10) [F derivative_toolbox.py:18–53]. This is Darcy–Weisbach, the same form as the Demo's S [S].
- **Gas:** isothermal p² law with compressibility: Δp = Z·(λL/d + ζ)·m\|m\|·p_n·T_m/(T_n·ρ_n·A²·(p_i + p_j)), with absolute pressures p_abs = p_bar + p_amb(height) [F derivative_toolbox.py:56–90, 315–316; junction_component.py:92]. With Z = 1, T = TG and matched λ this is **exactly GB 50028** [S §3; R §7.1 G2]. Pressures are entered as **gauge** bar. To mimic the Demo's "300 kPa in an absolute-basis formula", set p_bar = 3.0 − 1.01325 (DI-21).
- **Thermal (steady):** T_out = T_amb + (T_in − T_amb)·exp(−u·π·D_o·L/(c_p·ṁ)) [F derivative_toolbox.py:101, 146–152]. This is exponential since 0.13.0 [W changelog].
  - It uses the **outer** diameter D_o, so set `outer_diameter_mm = inner_diameter_mm` to match the Demo's U·π·D.
  - `u_w_per_m2k` replaces the old `alpha_w_per_m2k` (renamed in 0.11) [W changelog; F create.py:548–550].
  - The online pipe-component doc still shows the older linear law and `alpha_w_per_m2k` [W pipe_component.html]. **Trust the code, not that page.**
- **Fluids:** library water and gases have temperature-dependent properties. `create_constant_fluid` gives constant ρ, c_p and μ, which the Demo needs (ρ = 943, c_p = 4.186) [F fluids.py:599–615].
- **Coupling:** the multinet controllers are P2G, G2P, GasToGasConversion, plus P2H/H2P in `multinet_control_power2heat.py` (0.16). There is **no CHP (gas → power + heat) controller** [F gpu-host:…/multinet/control/controller/multinet_control.py:11, 116, 264; multinet_control_power2heat.py:6, 59]. P2H's `control_step` calls `ppower.runpp` internally [F multinet_control_power2heat.py:30–31]. The IES134 CCHP/EB/GB/EC/HS models therefore need our own controllers or our own one-pass coupling, which DI-29 says is exact under the current control.
- **Can pandapipes reproduce the Demo's formulas?**
  - Hydraulics: yes, *with a small code patch* (λ) plus configuration (ζ, constant fluid, outer = inner diameter, absolute-basis pressure offset). The remaining constant roundings are 0.07 % (heat Δp) and 0.2 % (gas Δp²).
  - Thermal law: the same formula, but the IES134-scale thermal solve failed to converge (§7.2).
  - Without the patch, configuration alone (k tuned so Nikuradse equals the Demo λ, plus ζ) leaves the laminar 64/Re term: +0.35 to +0.44 % Δp on the toy loop, up to +2.3 % λ on low-flow pipes [R §7.1 H2].
  - The Demo's 50 % damping and orientation-flip artefacts are *not* reproduced. pandapipes converges to the fixed point of the stated equations, which the evaluator report shows the legacy also reaches at print precision [F evaluator_report.md].

### 5.3 District-heating-specific libraries

- **pydhn** is the library of "Verification of an open-source Python library for the simulation of district heating networks with complex topologies" (Boghetti & Kämpf, Energy 290, 2024, 130169, doi 10.1016/j.energy.2023.130169) [W idiap].
  - Steady-state hydraulics with a solver 17.5 % faster than the standard loop method; Lagrangian dynamic thermal model.
  - Validated on a real meshed network: return-temperature mean errors 0.08 K and 0.43 K [W idiap abstract].
  - AGPL-3.0, no PyPI release, last commit 2025-06-09 [R gh api].
  - Good as an external meshed-heat cross-check. Do not vendor it into code that will be open-sourced under a permissive licence [S].
- **TESPy**: Newton over the whole component system. Pipe friction via Darcy with regime-dependent λ, or Hazen–Williams. Heat loss via UA with LMTD, which for constant c_p is algebraically identical to the exponential law [S; F simple.py:284–293].
  - Not network-oriented: each pipe is a component with connections, so IES134 (104 + 104 pipes) needs a generator script [S].
  - Fully independent code. Good for (b).
- **DHNx**: tree-only simulation. Unsuitable, because the IES134 heat supply network has 104 nodes and 104 pipes (one loop) [F demo_static_audit.md:224].
- **SolUtil DhsFlow** implements Liu et al. 2016 directly. Exponential attenuation, pipe resistance K as input, temperatures relative to ambient, mirroring the Demo's (Ts − Ta) representation [F `dhs_flow.py` fetched via gh api: lines 17–24, 100–101, 237, 286].
  - Feeding the Demo's S_i as K_i would give a formula-equivalent but independently coded solver [S].
  - It needs an `ipopt` executable for the hydraulic sub-model (conda-forge `ipopt`, no sudo needed) [W PyPI README; S].
- **MATHN**: thermal only; quality regulation with prescribed mass flows. Not a hydraulic engine.
- **uesgraphs / DHNx / pandaprosumer**: data, graph and device layers, not flow solvers. uesgraphs and pandaprosumer pin old pandapipes/numba/pyomo versions.

### 5.4 Multi-energy frameworks

- **monee** (Digitalized-Energy-Systems; MIT; 2.2.0, 2026-09) is the only maintained open Python framework found that *simulates* coupled E–G–H steady state in one model.
  - It has no native solver. A square NLP goes to IPOPT (CasADi), or GEKKO/Pyomo [W monee solvers page].
  - Its heat-loss law is first-order rational, not exponential [W monee domains page], so it cannot be a fidelity engine.
  - It is a useful "different formulation" cross-check and an alternative generic engine if pandapipes stays problematic.
- **pandapower + pandapipes multinet** is the de facto standard open E–G–H co-simulation [W pandapipes repo description]. Coupling is controller-based fixed-point, consistent with the Demo's one-pass coupling.
- **GasPowerModels / MPNG / ehubx / oemof / PyPSA / MESMO** are optimization-first. Do not use them as flow engines.

### 5.5 Modelica

OpenModelica, Buildings, AixLib, DisHeatLib and TransiEnt are dynamic DAE libraries. TransiEnt's installation guide requires the ClaRa library and is oriented to Dymola [W TUHH]. These stacks are heavy, have no PyPI-only path, need container binaries without sudo, and do not reproduce the steady-state Demo laws. They are not recommended for round 1.

### 5.6 Domestic platforms

- **CloudPSS** (Tsinghua team):
  - The knowledge base lists XStudio, EMTLab, IESLab, DSLab, the Python SDK and a GraphQL API.
  - IESLab is "面向综合能源系统的数字孪生应用平台" covering electricity, cold, heat, gas and H₂. Its simulation is "基于稳态能量流计算内核".
  - The lightweight "SimStudio IES" kernel adds carbon-flow tracking. Deployment is public cloud, private cloud or local appliance.
  - No pricing or edition information is published on the pages we read [W kb.cloudpss.net].
  - The SDK (PyPI 5.0.9) contains `ieslab/IESLabSimulation.py`, which calls `api/ieslab-simulation/rest/simu/{id}/` on the server. It needs a token [F gpu-host:…/cloudpss/ieslab/IESLabSimulation.py; utils/httprequests.py:21–24].
  - Its pipe-network physics is not documented on the pages we could read.
  - Verdict: not auditable, account-bound, costs unknown. Optional external comparison only.
- No other domestic open steady-state IES engine with a public licence was found on GitHub. Gitee could not be probed: it returned HTTP 405 to scripted requests [R]. Domestic code that *is* open on GitHub: SolUtil/Solverz and IES-benchmark-cases (Southeast University, Gu Wei group), MATHN (Yao), EnergyCircuitTheory (Tsinghua). The remaining hits are optimization codes (MATLAB + YALMIP/CPLEX) listed on CSDN/GitCode [W].

### 5.7 Sun Qiuye group IES134 public release

- Searched: GitHub repos for "IES134"/"IES-134"; web for "孙秋野 综合能源仿真系统 IES-134", "IES134 OR IES-134 Sun Qiuye", "134-node integrated energy system"; the NEU faculty page appeared in results.
- **No public code or data release was found** [R gh search; W]. The only GitHub hit is the user's private repo [R].
- The ROOT material (Demo, IES-134数据资料_2025/2026, paper) remains the sole source [F ROOT listing].

---

## 6. Environment and installation evidence

### 6.1 Network reachability from gpu-host (mainland server), 2026-10-25 [R `runs/install_probe/reachability_k4080ts_2026-10-25.txt`]

| Host | Result |
|---|---|
| pypi.org/simple, TUNA PyPI mirror | 200 (6.5 s / 5.1 s) |
| conda.anaconda.org/conda-forge repodata (29 MB) | 200 (10 s) |
| github.com web; raw.githubusercontent.com; codeload.github.com zip | 200 (7.4 s / 1.2 s / 3.2 s) |
| api.github.com | timeout after 20 s (intermittent, consistent with [U]) |
| gitee.com home 200; gitee.com/mirrors/{pandapower,pandapipes,matpower,PYPOWER,tespy} | 405 to curl (anti-bot or login wall; inconclusive) |
| matpower.org 200; build.openmodelica.org 200; julialang-s3 binaries 200; pkg.julialang.org 301; mirrors.ustc.edu.cn/julia 302 | reachable |
| mathworks.com 403; zenodo.org 403 (to curl) | blocked for scripted access |

gpu-host has **no `git` in PATH** [R], so `pip install git+https://…` fails. Use codeload zip URLs or `conda install git`.

### 6.2 Isolated install probe (venv `gpu-host:~/code/ai4r-ies134/runs/oss_ies/venv_probe`, `--system-site-packages` on ai4r-ies Python 3.11) [R `runs/install_probe/install_log.tsv`, `pip_list_after.txt`]

All of the following installed from PyPI, each in 3–150 s: pypower 5.1.21, oct2py 6.1.1, matpowercaseframes 2.1.1, tespy 0.11.3, dhnx 0.0.4, pandaprosumer 0.1.3, andes 2.0.0, veragridengine 6.7.1 (150 s), cloudpss 5.0.9, OMPython 4.1.0, uesgraphs 2.2.2, monee 2.2.0 (with casadi 3.8.1, gekko 1.3.3). pydhn 0.1.3 installed from the codeload zip.

Side effect inside the venv: uesgraphs/pandaprosumer **downgraded pandapipes 0.16.0 → 0.13.0 and pandapower 3.3.3 → 3.3.0**. This confirms that these packages must never go into the shared `ai4r-ies` env.

### 6.3 MATPOWER under Octave and from Python [R `gpu-host:~/code/ai4r-ies134/runs/oss_ies/test_matpower.log`]

- `mpver` = 8.1 from the pip wheel under GNU Octave 10.3.0. `test_matpower` was run headless, with MATPOWER's standard sub-directories added (lib, lib/t, data, mips, most, mp-opt-model, mptest).
- **Result (§6.3a): "All tests successful (16648 passed, 5015 skipped of 21663)", 174 s, EXIT = 0.** This covers the legacy core and MP-Core (t_mp_*, t_mpxt_*, t_port_*, t_node_test, PF/CPF/OPF, MOST, MIPS, MP-Opt-Model). The 5015 skipped tests belong to optional solvers that are not installed (Gurobi, CPLEX, MOSEK, PARDISO, etc.) [R `runs/install_probe/test_matpower_summary.txt`].
- A first attempt with `addpath(genpath(root))` failed in `t_test_fcns` with a `fileread` error. With the standard path set the suite proceeds. Use the documented path set (or `install_matpower` without saving the path), not `genpath` [R].
- oct2py route: `from matpower import start_instance; m.runpf(m.loadcase('case118'))` gives success = 1, Vm 0.943–1.05, 1.7 s [R].

### 6.4 Search log

GitHub search API (authenticated) for 32 queries, including "integrated energy system power flow", "multi-energy flow", "多能流", "综合能源 潮流", "energy hub power flow", "IES134", "IES-134", "Barry Island" and "energy circuit theory". Relevant hits are listed in §4 and §5. Web searches are cited in §12.

---

## 7. Experiments

### 7.1 Pipe-law illustration on a 3-node meshed toy network (ILLUSTRATION, derived) [R `runs/illus_out/pipe_law_illustration.{json,txt}`; script `scripts/pipe_law_illustration.py`; run dir `gpu-host:~/code/ai4r-ies134/runs/oss_ies/illus_out`]

**Setup.**
- Topology: triangle with source node 0 and loads at nodes 1 and 2; pipes 0→1, 0→2, 1→2.
- Heat: L = 1000/1500/800 m, D = 300/250/200 mm, U = 0.15 W/(m²K); loads 150 and 100 t/h; source 120 °C; Ta = −5 °C.
- Gas: L = 550/860/1430 m, D = 200/150/150 mm; loads 1500 and 800 m³/h (standard); source 300 kPa.
- Demo-law reference H0/G0: Python port of MAIN.m formulas, solved exactly (scipy `root`, tol 1e-14; no damping).

**Heat.** Flows in t/h for pipes (0→1, 0→2, 1→2); pressures in kPa relative to the source at nodes 1, 2; temperatures in °C at nodes 1, 2.

| Variant | q | p₁, p₂ | T₁, T₂ | λ |
|---|---|---|---|---|
| H0 Demo law | 164.5705, 85.4295, 14.5705 | −21.3434, −22.4682 | 119.90776, 119.71616 | 0.022226, 0.023262, 0.024597 |
| H1 pandapipes default (lib water, Nikuradse k = 0.5 mm, ζ = 0) | 164.6347, 85.3653, 14.6347 | −16.5253, −17.4245 (**−22.6 %, −22.4 %**) | 119.9087, 119.71886 | 0.022378, 0.023513, 0.025366 |
| H2 config only (constant fluid; k tuned; ζ = αλL/D) | 164.5858, 85.4142, 14.5858 | −21.4190, −22.5673 (+0.35 %, +0.44 %) | 119.9077, 119.71592 | 0.022302, 0.023385, 0.025172 (64/Re residue) |
| H3 λ patched + ζ (derived engine) | 164.5705, 85.4295, 14.5705 (identical) | −21.3584, −22.4840 (+0.07 % = the 6.25e-2 rounding) | 119.90769, 119.71593 (−0.00007, −0.00023 °C = the 0.278 rounding) | identical to H0 |

**Gas.** Flows in standard m³/h; absolute pressures in kPa at nodes 1, 2.

| Variant | q | P₁, P₂ (abs) | λ |
|---|---|---|---|
| G0 Demo as coded | 1652.327, 647.673, 152.327 | 298.4670, 298.2643 | 0.020635, 0.023070, 0.029212 |
| G1 Demo law, Re corrected (DI-20) | 1651.717, 648.283, 151.717 | 298.5132, 298.3247 | −2.9 %, −3.6 %, −6.2 % vs G0 |
| G2 pandapipes, Z = 1, abs-basis source, Altshul + Demo Re patched | identical to G0 | 298.4701, 298.2678 (drop −0.2 % = the 1.27e10 rounding) | identical |
| G3 naive pandapipes (lib methane, Z = 1 − 0.0022p, Nikuradse k = 0.15 mm, 300 kPa as gauge) | 1650.335, 649.665, 150.335 | 400.3142, 400.2039 (drop 1.011/1.121 kPa vs 1.533/1.736, **−34 %**) | 0.018645, 0.020251, 0.022360 |

**Reading** [S]:
- Network flows are insensitive to the friction law: they shift by about 0.06 t/h and 2 m³/h. Pressures are very sensitive. Temperatures are insensitive at the 10⁻³ °C level.
- Any engine comparison must therefore report pressure-basis, friction-law and local-loss settings explicitly.

### 7.2 IES134-scale derived-engine check (DERIVED; not the legacy case) [R `runs/scale_out/ies134_scale_check.json`, `runs/scale_out/heat_thermal_debug.txt`; scripts `scripts/ies134_scale_check.py`, `scripts/dbg_heat*.py`; run dir `gpu-host:~/code/ai4r-ies134/runs/oss_ies/`]

Input: the legacy R1 workspace `experiments/R1_abc1_octave/legacy_ws.mat`, copied to the server. From it we take pipeG, f_loadG (including the GS2 injection of −2000 m³/h at node 45 and P2G −168.5 m³/h at node 99), pipeH and the converged m_Hload (HS2 −170.425 t/h at N51, CCHP −170.358 t/h at N104).

| Check | Result |
|---|---|
| Gas, demo-law profile (100 nodes, 103 pipes, 4 loops) | max\|Δq\| = **8.2×10⁻⁴ m³/h** (rel 2.3×10⁻⁷; legacy tolerance 10⁻³); max\|ΔP\| = **0.051 kPa**; P range 275.667–319.764 vs legacy 275.616–319.803 kPa; 2 sign differences, both on the zero-load leaf pipes with \|q\| ≈ 2.4×10⁻⁵ m³/h (DI-26) |
| Gas, naive pandapipes (methane, Nikuradse, 300 kPa gauge) | max\|Δq\| = 6.16 m³/h; max\|ΔP\| = **109.2 kPa** (P 384.8–414.7 kPa abs) |
| Heat supply hydraulics, demo-law profile (104 nodes, 104 pipes, 1 loop) | max\|Δq\| = **0.0032 t/h** (legacy tolerance 0.01 t/h) |
| Heat supply thermal (pandapipes `sequential` and `bidirectional`) | **did not converge** in 6 configurations. With N51/N104 as sources: with and without `ext_grid type="t"`, in both modes. With sources replaced by `pt` ext_grids: constant fluid and lib water. Unpatched lib water also fails at tol_T 1e-3 and 1e-1 and up to 2000 iterations. It converges only when fed from the slack alone (not the legacy case). Root cause not isolated. |

Conclusions:
- Gas: pandapipes plus the demo-law plug-in is a faithful port of the legacy gas law at full scale [R].
- Heat hydraulics: also faithful [R].
- Heat temperatures: pandapipes 0.16 is *not yet usable* at IES134 scale with multiple feed-ins [R]. Before adopting it for heat, this must be resolved (report upstream with a minimal case, or try `heat_consumer` + circulation-pump closed-loop modelling) or bypassed with our own exponential-law propagation on pandapipes flows.

---

## 8. Recommended stack

### 8.1 Roles and concrete choices

| Role | Choice | Why | Status |
|---|---|---|---|
| (a) Legacy fidelity engine | Unmodified `Demo/多能流计算` in **GNU Octave 10.3 + MATPOWER 8.1 (pip wheel)**, through `run_legacy_demo.m` (per-run TMPDIR, scratch copy) | it *is* the legacy implementation; no MATLAB licence | proven [F R1 RUN_NOTE] |
| Python access to MATPOWER | `oct2py` + `matpower` wheel (`start_instance`) | scriptable, no MATLAB Engine | proven [R §6.3] |
| (c) Generic E–G–H engine | **pandapower 3.x + pandapipes 0.16** in the existing `ai4r-ies` env, with our own thin package `ies134core` providing: (i) a "demo-law" profile (λ hook for Shifrinson/Altshul including the Demo-Re switch, ζ = αλL/D, constant fluids, D_o = D, absolute/gauge pressure flag); (ii) a "standard" profile (pandapipes native); (iii) coupling devices (CCHP, EB, GB, EC, HS, P2G) as our own one-pass or controller loop, because pandapipes has no CHP controller | BSD, PyPI, active, meshed networks, NR; arbitrary topology from tables | gas and heat hydraulics proven; heat thermal blocked (§7.2) |
| (b1) Residual check | existing clean-room evaluator `ROOT/ai4r-ies134/evaluator` | already independent of MAIN.m | exists |
| (b2) Electric cross-check | pandapower (partial independence) + **ANDES or VeraGrid** (independent NR) on the exported `mpc` | different code | installable [R] |
| (b3) Heat cross-check | **TESPy** (Newton, exact exponential law via UA–LMTD) or **SolUtil DhsFlow** (Liu-2016 model, feed Demo S as K); pydhn as an external meshed-network check (AGPL) | different code bases | installable [R] (SolUtil not probed) |
| (b4) Gas cross-check | **SolUtil GasFlow**, or GasModels.jl gf with fixed λ from the converged state | different code | SolUtil: PyPI; Julia: mirrors reachable |
| (b5) Different-formulation E–G–H check | **monee** (NLP/IPOPT) in a separate venv | only maintained open E–G–H simulator besides pandapipes multinet | installable [R] |
| Standard benchmarks for (b) | Barry Island (`rzyu45/PaperDT_supplementary_materials`), `wgu-101/IES-benchmark-cases`, IEEE DataPort 118-bus + 280-node heating, Mendeley 2019 set (in ROOT) | published answers, independent of IES134 | data available [W] |

### 8.2 Install recipe (mainland, no sudo)

- Shared env: keep `ai4r-ies` as is (Octave 10.3, matpower 8.1.0.2.3.0, pandapower 3.3.3, pandapipes 0.16.0). Add only `oct2py`, which is pure Python and has no pins that conflict [R install].
- Separate venvs (each `python -m venv`):
  - `venv_xcheck`: tespy, andes, veragridengine, SolUtil + Solverz, plus conda-forge `ipopt` in a separate conda env, or put `ipopt` on PATH;
  - `venv_monee`: monee;
  - `venv_prosumer`: pandaprosumer (Python 3.10/3.11 only).
- Use PyPI or the TUNA mirror (`-i https://pypi.tuna.tsinghua.edu.cn/simple`). For GitHub-only code use `https://codeload.github.com/<org>/<repo>/zip/refs/heads/<branch>`.
- **Pin exact versions** in a lock file, because pandapipes changed APIs in 0.11, 0.13 and 0.14 (renames, units) [W changelog].
- Julia, only if GasModels is wanted: download the binary from julialang-s3 (reachable) and set `JULIA_PKG_SERVER=https://mirrors.ustc.edu.cn/julia` [R reachability; S].

### 8.3 Immediate next steps (≤ 1 day)

1. Write `ies134core` builders that generate pandapower/pandapipes nets from `case_registry_draft.yaml` and the config workbooks, for an arbitrary node count. Keep the demo-law plug-in in our own module, not as a fork of pandapipes.
2. Heat thermal workaround: compute supply and return temperatures with our own vectorised exponential-law propagation in flow order (a topological sort on the pandapipes flow directions, with mixing) and compare with legacy Ts_H/Tr_H. In parallel, file a minimal reproducer for the multi-feed-in non-convergence upstream.
3. Cross-check heat on Barry Island and IES134 with TESPy or SolUtil. Cross-check electricity with ANDES or VeraGrid on the exported abc = 1 `mpc`.

---

## 9. Do-not-do list

1. **Do not** introduce MATLAB or the MATLAB Engine as a dependency for runs or CI. The legacy code runs in Octave. Precedent: MATLAB campus licences were revoked for Entity-List universities (HIT, HEU) in June 2020 [W sina/nbd]. We found **no** evidence that NEU or Shenyang University of Technology is on the Entity List [W GMU list summary; not verified against the live BIS list], but zero-payment and server automation argue against MATLAB anyway.
2. **Do not** port the Demo to pandapipes (or any tool) and present the result as "the legacy case". It is a derived case. Patched-pandapipes agreement with the Demo validates the port, not the physics, and is not independent.
3. **Do not** compare default-physics pandapipes or pandapower results with the paper and expect agreement. Heat Δp is about 22 % lower and gas pressures are offset by about 100 kPa [R §7].
4. **Do not** leave the gas pressure basis implicit (DI-21). Make "300 kPa = absolute in formula" versus "gauge (中压A)" an explicit case parameter in every engine.
5. **Do not** install pandaprosumer or uesgraphs into `ai4r-ies`. They pin pandapipes 0.13 / numba 0.59 / pyomo 6.6.1 and downgraded the venv [R §6.2].
6. **Do not** use DHNx (tree-only), MATHN (no hydraulics), MESMO (radial thermal; the PyPI name is a different project), GasPowerModels (stale since 2024-02), MPNG, oemof, PyPSA or ehubx as steady-state flow engines.
7. **Do not** adopt Modelica (TransiEnt/ClaRa/Dymola, Buildings, DisHeatLib) in round 1.
8. **Do not** put CloudPSS on the critical path: closed kernel, account/token, unknown pricing, results not auditable. Zero new payment [U].
9. **Do not** vendor AGPL-3.0 code (pydhn) into the codebase that is meant to be open-sourced later. Run it as an external tool.
10. **Do not** rely on `git+https` installs, the GitHub API or Gitee mirrors in automation. Use PyPI/TUNA, conda-forge and codeload zips, and pin versions.
11. **Do not** "fix" CCHP initial-value non-convergence by changing given powers and keeping the case name [U]. Record occurrences.
12. **Do not** load MATPOWER with `addpath(genpath(root))` for tests. Use the documented path set [R §6.3].
13. **Do not** trust the pandapipes online pipe-component page for the thermal law or parameter names. Since 0.13 the code is exponential and uses `u_w_per_m2k` with the *outer* diameter [F source].

---

## 10. Risks and open questions

- pandapipes thermal non-convergence with multiple feed-ins at IES134 scale (§7.2): unresolved. It might be a modelling-convention issue (sources in a supply-only network) and not a bug [S].
- pandapipes has no Shifrinson/Altshul option. The demo-law profile relies on monkey-patching internal functions (`pandapipes.pf.derivative_calculation.calc_lambda` and `calc_der_lambda`), which may break on upgrade. Pin 0.16.0 and keep a regression test (the §7.2 gas check is a ready-made one).
- SolUtil's hydraulic sub-model needs IPOPT, and its exact formulation for pipe K (Demo S can be supplied?) was read from code, not run [S].
- monee's NLP-based simulation has not been tried on IES134. Its robustness with zero-flow leaves (DI-26) is unknown.
- CloudPSS pricing, academic access and pipe physics: unknown [W]. Ask the vendor only if the group wants the comparison.
- Entity-List status of NEU and Shenyang University of Technology: not found in the sources searched. Check the live BIS list if MATLAB is ever considered [W].

---

## 11. Files produced

- `oss_ies_survey.md` (this report)
- `scripts/pipe_law_illustration.py`, `scripts/ies134_scale_check.py`, `scripts/dbg_heat.py`, `scripts/dbg_heat2.py`
- `runs/illus_out/pipe_law_illustration.{json,txt}`, `runs/scale_out/ies134_scale_check.json`, `runs/scale_out/heat_thermal_debug.txt`
- `runs/install_probe/install_log.tsv`, `pip_list_after.txt`, `reachability_k4080ts_2026-10-25.txt`, `test_matpower_summary.txt`
- Server only: `gpu-host:~/code/ai4r-ies134/runs/oss_ies/` (venv_probe, pip logs, `test_matpower.log`, copies of scripts and `legacy_ws.mat`)

---

## 12. Sources

**MATPOWER family**
- https://github.com/MATPOWER/matpower (README: license, Octave ≥ 6.2)
- https://matpower.org/news/ (8.0 release notes)
- https://github.com/yasirroni/matpower-pip
- https://pypi.org/project/matpower/
- https://pypi.org/project/oct2py/
- https://github.com/MATPOWER/mpng (García-Marín et al., IEEE TPWRS 2022, doi:10.1109/TPWRS.2022.3195684)
- https://github.com/rwl/PYPOWER

**pandapower / pandapipes**
- https://github.com/e2nIEE/pandapower
- https://www.pandapower.org
- https://github.com/e2nIEE/pandapipes
- https://pandapipes.readthedocs.io/en/latest/about/changelog.html
- https://pandapipes.readthedocs.io/en/latest/components/pipe/pipe_component.html
- https://github.com/e2nIEE/pandaprosumer
- https://pandaprosumer.readthedocs.io/en/stable/
- https://pypi.org/project/pandaprosumer/

**LANL Julia**
- https://github.com/lanl-ansi/PowerModels.jl
- https://lanl-ansi.github.io/PowerModels.jl/stable/power-flow/
- https://github.com/lanl-ansi/GasModels.jl
- https://lanl-ansi.github.io/GasModels.jl/stable/math-model/
- https://github.com/lanl-ansi/GasPowerModels.jl
- https://github.com/lanl-ansi/PowerModelsDistribution.jl

**Heat**
- https://github.com/oemof/DHNx
- https://pypi.org/project/dhnx/
- https://github.com/oemof/tespy
- https://pypi.org/project/tespy/
- https://github.com/RWTH-EBC/uesgraphs
- https://pypi.org/project/uesgraphs/
- https://github.com/idiap/pydhn
- https://publications.idiap.ch/publications/show/5267 (Boghetti & Kämpf, Energy 290 (2024) 130169, doi:10.1016/j.energy.2023.130169)

**Multi-energy**
- https://github.com/Digitalized-Energy-Systems/monee
- https://monee.readthedocs.io/en/latest/concepts/domains.html
- https://monee.readthedocs.io/en/latest/concepts/solvers.html
- https://pypi.org/project/monee/
- https://github.com/rzyu45/SolUtil
- https://pypi.org/project/SolUtil/
- https://github.com/smallbunnies/Solverz
- https://github.com/mesmo-dev/mesmo
- https://pypi.org/project/mesmo/ (name collision)
- https://github.com/oemof/oemof-solph
- https://github.com/PyPSA/PyPSA
- https://github.com/uesl-empa/ehubx

**Electric alternatives**
- https://github.com/curent/andes
- https://pypi.org/project/andes/
- https://github.com/SanPen/VeraGrid
- https://pypi.org/project/veragridengine/

**Modelica**
- https://github.com/OpenModelica/OpenModelica
- https://github.com/lbl-srg/modelica-buildings
- https://github.com/TransiEnt-official/transient-lib
- https://www.tuhh.de/transient-ee/download
- https://www.tuhh.de/transient-ee/getting-started/installation-instruction
- https://github.com/AIT-IES/DisHeatLib
- https://github.com/RWTH-EBC/AixLib

**IES code and data repositories**
- https://github.com/Yaoshuai484/MATHN (Yao et al., IEEE TSG 15(1) 2024, doi:10.1109/TSG.2023.3266304; https://orca.cardiff.ac.uk/id/eprint/161947/)
- https://github.com/Aspirin96/EnergyCircuitTheory-EnergyFlowCalculation
- https://github.com/wgu-101/IES-benchmark-cases
- https://github.com/wgu-101/IEGS-DEF-test-cases
- Zhang et al., "Analysis for integrated energy system: Benchmarking methods and implementation", Energy Internet 2024, doi:10.1049/ein2.12002 (https://pure-oai.bham.ac.uk/ws/files/235729249/ein2.12002.pdf)
- https://github.com/rzyu45/PaperDT_supplementary_materials (Barry Island data)
- https://github.com/ShengWang-EE/OEF_H2
- https://ieee-dataport.org/documents/data-coupled-118-bus-power-system-and-280-node-heating-system
- Liu et al. 2016, Applied Energy 162:1238–1250, doi:10.1016/j.apenergy.2015.01.102 (https://orca.cardiff.ac.uk/id/eprint/73462/)
- https://research.manchester.ac.uk/en/publications/fa1fcb44-5350-488e-86cd-18b58c592cbc (Liu & Mancarella; MATLAB–Excel VBA tool, not public)

**CloudPSS**
- https://pypi.org/project/cloudpss/
- https://kb.cloudpss.net/documents/software/
- https://kb.cloudpss.net/documents/software/ieslab/
- https://kb.cloudpss.net/documents/software/ieslab/introduction-to-ieslab/
- https://kb.cloudpss.net/documents/software/ieslab/lite-energy-flow-kernel/
- https://doaj.org/article/e660d3b2d1cf4b9d9490260369983aae (Energy Reports 2022, CloudPSS-IESLab use)

**MATLAB / export control**
- https://news.sina.com.cn/c/2020-06-29/doc-iircuyvk0922212.shtml
- https://www.nbd.com.cn/articles/2020-07-01/1452226.html
- https://oria.gmu.edu/additional-restrictions-placed-on-universities-in-china

**Sun group search (no IES134 release found)**
- https://faculty.neu.edu.cn/sunqiuye/en/index.htm
