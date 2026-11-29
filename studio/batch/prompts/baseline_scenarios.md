You are preparing shared benchmark scenarios for the IES134 integrated energy system (AI4R project). Work only in this
folder. Read `SCENARIOS.md` (the specification — follow it exactly), then `kit/ies134/README.md`,
`kit/ies134/ies134kit.py` and `kit/ies134/case_ies134_abc1.json`, and the iescore engine in `kit/ies134/iescore/`.

Build `kit/ies134/scenarios/` with one sub-folder per scenario id of SCENARIOS.md (D1_gas_step, D2_heat_step,
D3_coupled_step, P1_uncertain, L1_loadability, I1_islanded, S1_measure):
- `scenario.json`: id, description (English), carriers, horizon/time step or sampling settings, the exact event
  definition (which nodes/loads, magnitudes, times), initial state source, reference definition, output quantities
  with units, random seeds where applicable. Choose and record concrete values the spec leaves open (e.g. the PV buses
  for P1: pick 3 PQ buses far from the slack; droop coefficients in per-unit for I1; measurement locations for S1
  chosen with a fixed seed so that the system is observable — check observability with the measurement Jacobian rank).
- time-series profiles as csv (e.g. `gas_load_factor.csv` with columns t_s,factor) and, for S1, the measurement list
  and the 200 noisy measurement sets (or a deterministic generator with seeds).
- `initial_state.json` for D1–D3 / I1: the iescore base solution values the dynamic models need (node pressures, pipe
  flows, supply/return temperatures, pipe mass flows, bus voltages), with units.
Also add to `kit/ies134/ies134kit.py` a function `load_scenario(scenario_id) -> dict` (returns the parsed scenario with
profiles as numpy arrays/pandas DataFrames and paths), with a docstring, without breaking existing functions, and a
short `kit/ies134/scenarios/README.md` (English) listing the scenarios.

Checks you must run and record in `kit/ies134/scenarios/CHECKS.md`: every file loads through `load_scenario`; the
initial states reproduce the iescore base solution (max deviation); S1 observability; P1 sample generator gives the
specified means/stds. Do not implement any baseline solver here. Python {PYTHON}; no network.
Reply with one line: the list of scenario ids built.
