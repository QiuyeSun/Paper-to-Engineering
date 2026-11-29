# IES134 scenarios for class-specific baselines (2026-11-21)

Meeting 2026-11-19, task 2: Newton–Raphson (NR) steady-state power flow is not a meaningful baseline for transient /
dynamic energy flow, probabilistic flow, islanded microgrids, voltage stability or state estimation. Each such class
gets its own baseline method (registry: `batch_runs/solver/baselines.json`, design evidence:
`planning/solver_20261121/wf1_result.json`). The baselines and the papers of the class are compared on the SAME
IES134 scenario, defined here. The steady 10-condition suite (`IES134_condition_suite.md`) is unchanged and stays the
scenario set for steady classes, where NR remains the accepted baseline.

All scenarios start from the IES134 base operating point solved by `iescore` (the steady reference). Files live in
`kit/ies134/scenarios/<id>/` (`scenario.json` + generated profiles as csv) and are read through
`ies134kit.load_scenario(id)`. Units: SI except where noted; time in seconds.

| id | carriers | what happens | horizon / step | outputs compared |
|----|----------|--------------|----------------|------------------|
| `D1_gas_step` | gas | at t = 1 h every gas load (incl. CCHP / gas-boiler gas draw, held at base values) ramps +20 % over 10 min, then constant | 12 h, Δt = 60 s (fine reference Δt = 5 s, Δx ≤ 200 m) | pressure at all nodes (kPa), slack inflow (kg/s), line pack (kg), every 60 s |
| `D2_heat_step` | heat | at t = 1 h the slack heat source supply temperature steps +10 °C; at t = 4 h all heat loads step −20 % (mass flow follows the load at fixed ΔT) | 12 h, Δt = 60 s (fine reference Δt = 10 s, Δx ≤ 50 m) | supply / return temperature at all nodes (°C), source heat (MW), pipe mass flows (kg/s) |
| `D3_coupled_step` | electric + gas + heat | at t = 1 h all electric loads ramp +20 % over 10 min; CCHP electric set-points follow the iescore control rule, so gas draw and heat output change; P2G held at base | 12 h, Δt_e = quasi-steady per step, Δt_gas = 60 s, Δt_heat = 300 s | bus voltages (p.u.), CCHP gas draw, gas pressures, heat supply temperatures |
| `P1_uncertain` | electric + gas + heat | independent normal loads, σ = 10 % of base (electric P and Q with fixed power factor, gas, heat); PV injections at buses listed in the scenario file with Beta(2, 5) capacity factor × 2 MW | — | mean, std, and 5 / 50 / 95 % quantiles of bus voltage, gas node pressure, supply temperature, slack powers |
| `L1_loadability` | electric (+ coupling) | all electric PQ loads scaled by λ with constant power factor, generators share the increase in proportion to base output; gas/heat follow via couplings | λ from 1 until the nose point | λ_max, PV curves at the 5 weakest buses, minimum singular value of the Jacobian |
| `I1_islanded` | electric | the main-grid slack (DS) is disconnected; the CCHP units and the PV-bus sources (buses 19, 111) become P–f / Q–V droop units with the coefficients in the scenario file (m_p = 1 % of nominal frequency per rated power, n_q = 5 % voltage per rated reactive power); frequency is an unknown | — | frequency (Hz), bus voltages, droop-unit P/Q sharing |
| `S1_measure` | electric + heat | measurement set from the base solution: all bus voltage magnitudes, P/Q injections at 60 % of buses, P/Q flows on 30 % of branches, heat-node supply temperatures and 50 % of pipe mass flows; Gaussian noise σ = 0.5 % (V), 1 % (P/Q, flows), 0.2 °C (T); 200 noise draws with fixed seeds | — | state RMSE vs the base solution, objective J, iterations, time |

Rules shared by every baseline and every paper method on these scenarios:
1. The same initial state (the iescore base solution mapped onto the method's variables), the same time grid and
   the same tolerance (1e-6 relative, unless the method's paper specifies otherwise — then both are reported).
2. Accuracy is measured against the scenario's reference: the fine-grid solution for D1–D3, large-sample LHS Monte
   Carlo (50 000 samples, NR inner solver) for P1, a CPF with step control to 1e-4 in λ for L1, the noise-free base
   solution for S1. NR steady-state results are reported only as the t = 0 / λ = 1 / noise-free consistency check.
3. Wall time: median of ≥ 3 complete runs on the same machine; record the machine.
4. A method that cannot handle a scenario (e.g. a steady method on D1) says so: `{"skipped": "<Chinese reason>"}`.
