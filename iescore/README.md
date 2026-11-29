# iescore

A pure-Python steady-state multi-energy-flow engine for coupled electricity, gas, heat and cold networks. It needs only `numpy` and `scipy`, so it runs anywhere `pip` runs: Linux, macOS and Windows. MATLAB and Octave are not needed.

iescore is the cross-platform production engine of AI4R-IES134. It loads the IES-134 benchmark directly from the legacy Demo data files. It also reads a generic JSON case format, so other systems with arbitrary topology can be solved with the same code.

纯 Python 多能流稳态计算引擎（电—气—热—冷）。只依赖 numpy/scipy，Linux、macOS、Windows 上 `pip` 即可运行。可直接读取 IES-134 原 Demo 数据，也可读取通用 JSON 算例。

**Version 0.4.0.dev0 (S6a-1).** Every S6 feature is opt-in: the Reynolds-dependent friction laws and `slack_mode` of the heat/cold model, the optional `unified` heat solver (RQ-A M3), case format version 2, profile requirements and the new command-line flags. With the defaults the outputs are bitwise identical to 0.3.0 apart from the `iescore_version` field of summary.json. The check covered CLI files, API arrays, exports and fingerprints of IES134 abc 1–4 × {legacy, corrected} and `toy_3carrier` × {legacy, corrected}. Only that one field was masked (`design_claude_2026-10-25/experiments/s6_xval/eng_fix2`).

## Install

```bash
pip install ./iescore            # from the repository root; Python >= 3.9
pip install "./iescore[cross]"   # optional: pandapower cross-check
pip install "./iescore[test]"    # optional: pytest, and PyYAML for the gates-file tests
pip install "./iescore[schema]"  # optional: jsonschema, a second check of iescore-case version-2 files
```

Requirements: Python ≥ 3.9, numpy ≥ 1.22 and scipy ≥ 1.7. iescore uses `np.nanmax(..., initial=)`, which raises TypeError in numpy 1.21. The floor is tested: the whole suite passes under `python -I` with Python 3.9, numpy 1.22.4 and scipy 1.7.3. The CI requirements state the same floor (`numpy >= 1.22` in `.github/ci-requirements.txt`).

On Windows, use the same commands in a Python 3.9+ prompt. The package is pure Python and uses `spawn` multiprocessing, which is the Windows default. CI runs the tests on Linux and Windows.

The IES-134 data are read in place from `$IES134_DEMO_DIR` (when set, the only candidate), else `legacy/demo_mef`, the same rule as `ies134` and ref-v1. The older alias `$AI4R_LEGACY_DIR` is deprecated and used only with the opt-in `IES134_DEMO_FALLBACKS=1` when `legacy/demo_mef` is absent. Nothing is copied. Without those files, generic JSON cases still work, and the IES-134 tests skip.

## Quick start

```bash
# legacy Demo row abc=1, the equations the Demo solves, as-received topology
python -m iescore run --case ies134 --abc 1 --profile legacy --topology DEMO --out runs/abc1

# one timestamp of the 2019 year-long data (derived entry DERIVED-LEGACY-INJECT)
python -m iescore run --timestamp 2019-02-06T14:00 --npz inputs_year.npz --wtpv v2025 --q-rule qs \
       --profile corrected --topology CFG --out runs/t1400

# independent evaluator and T2 gates (needs ../evaluator and cases/gates_v1.yaml), pandapower cross-check
python -m iescore run --abc 1 --profile legacy --out runs/abc1 --evaluate --pandapower

# compare with a legacy Octave workspace
python -m iescore compare --abc 1 --ws legacy_ws.mat

# all 35,040 timestamps under the host-wide job slots (at most 24 processes); plain M2 without the ladder
python -m iescore sweep --npz inputs_year.npz --profile corrected --topology CFG --wtpv v2026 --workers 24 --use-slots --out runs/year
python -m iescore sweep --npz inputs_year.npz --profile legacy --workers 24 --use-slots --no-thermal-fallback --out runs/year_m2

# other systems
python -m iescore run --case iescore/examples/toy_3carrier.json --profile corrected --out runs/toy
python -m iescore export-json --abc 1 --out ies134_abc1.json
python -m iescore export-json --abc 1 --format-version 2 --out ies134_abc1.v2.json

# opt-in S6 features: a version-2 case with a Reynolds-dependent law, solved by the unified heat solver (RQ-A M3)
python -m iescore run --case my_case.v2.json --profile corrected --thermal-solver unified --out runs/m3
python -m iescore compare --abc 1 --ws legacy_ws.mat --thermal-solver unified
python -m iescore sweep --npz inputs_year.npz --profile corrected --thermal-solver unified --workers 24 --use-slots --out runs/year_m3
# a benchmark whose answers need the exact mass factor and Tr = To at the loads: override the named profile
python -m iescore run --case bench.v2.json --profile legacy --thermal-mass-factor 1.0 --out runs/bench
# version-1 JSON: refuse unknown keys instead of warning about them
python -m iescore run --case my_case.json --strict-case --out runs/strict
python -m iescore info
```

The repository CLI delegates to the same entry point: `python -m ies134 iescore ...` calls `iescore.cli.main(argv)`.

**Options added in 0.4.0.dev0.** Each one is opt-in, and its default reproduces 0.3.0.

- `--thermal-solver decoupled|unified` (run, compare, sweep) selects the heat/cold solver. `decoupled` is M2, the default and the reference. `unified` is described under "Extension point for a unified heat Newton (M3)".
- `--strict-case` (run, compare, export-json) refuses a version-1 JSON case that has unknown keys. Without it, the keys are warned about and recorded.
- `export-json --format-version 1|2` sets the file version that is written (default 1).
- Profile overrides (run, compare): `--thermal-mass-factor` (a number > 0), `--load-return fixed|mix`, `--sink-slack-tr` (°C), `--gas-re legacy|kinematic`, `--gas-pressure gauge_as_absolute|absolute`, `--gas-friction altshul|weymouth` and `--p-atm` (kPa, > 0).
  - Each one defaults to no override, which leaves the `--profile` object unchanged.
  - Together they set every profile field that `meta.profile_requirements` can state, so every valid requirements block can be satisfied from the command line.
  - An overridden profile keeps its name. summary.json labels it `(modified: model variant)` and sets `profile_is_standard` to false.
- `--profile-requirements refuse|flag` (run, compare). The default is `refuse`. With `flag`, a case whose requirements the profile contradicts is solved anyway, and summary.json `flags.profile_mismatch` lists the conflicts.
- `info` also lists `optional_heat_solvers` (source file, pinned sha256, `present`, `sha256_ok`, `registered`) without loading them.

**Refusals.** The CLI refuses the requests below before it writes anything, not even the output directory. Each refusal prints one line on stderr (`iescore <command>: refused: ...`) and exits with status 2:

- a JSON case that does not load: a format error, an unknown key under `--strict-case`, or a feature iescore cannot solve;
- a profile that contradicts the case's `meta.profile_requirements`. The line lists every conflict and the override flags that resolve them, for example `(satisfy them with --thermal-mass-factor 1.0, or pass --profile-requirements flag ...)`;
- `run --workspace` or `--evaluate` on a case with an opt-in heat/cold model (friction law, slack_mode, per-pipe roughness);
- `export-json --format-version 1` of a case with a feature that only version 2 can hold (friction law, slack_mode, per-pipe roughness).

An invalid option value, such as an unknown choice or a mass factor ≤ 0, is an argparse usage error, which also exits with status 2. A run that solves but does not converge writes its outputs and exits with status 2.

The Python API mirrors the CLI:

```python
from iescore import ies134
from iescore.system import solve_system, SolveOptions
from iescore.results import write_long_csv, write_summary

case = ies134.build_case(abc=1, topology="DEMO")
res = solve_system(case, "legacy")                       # SolveOptions(thermal_fallback=False) for plain M2
print(res.converged, res.identity["identity"], res.thermal_fallback["heat"]["level"])
write_long_csv(res, "results.csv"); write_summary(res, "summary.json")
```

## What is solved

| Carrier | Model | Unknowns and method |
|---|---|---|
| Electricity | AC power flow with MATPOWER case semantics: bus types, generators, π branches with tap, phase shift and charging, shunts, `baseMVA`. A PV/REF bus without a generator is PQ; without a REF bus the first PV bus takes the slack role (active and reactive balance). Q limits are off by default; `--enforce-q-lims` switches PV buses to PQ. | Newton–Raphson in polar form with a sparse Jacobian (the MATPOWER `newtonpf` step) |
| Gas | Nodal balance; squared-pressure pipe law `P_f^2 − P_t^2 = K f|f|`, `K = 1.27e10 λ ρ L/d^5 T/T0` (GB 50028); Altshul `λ = 0.11(k/d + 68/Re)^0.25`, or Weymouth as an option | Newton on (f, P²) |
| Heat and cold | Liu et al. (2016): continuity, pipe law `Δp = K m|m|` with `λ = 0.11(k/D)^0.25` (the default; other friction laws are opt-in, see below) and `(1+α)`, exponential temperature drop, mixing on the supply and return networks, load and source power identities | Decoupled Newton (M2): a Newton solve of (m, p) for given withdrawals, a direct sparse solve of the temperatures, and an outer fixed point on the withdrawals (Anderson-accelerated), with a recorded relaxation ladder |
| Coupling | IES134 Demo chain: cold → heat → CCHP algebra (COP 1.2, η_H 0.9, η_Q 0.5, η_E 0.4, LHV 9.97 kWh/m³) → electricity → P2G (η 0.56) → gas. EB, GB, TS and EC set points enter at the nodes named in their device tables. | One pass, which is exact for the Demo control. An outer loop handles controls with feedback (`dc_ebm_local`). |

Heat and cold details:

- **Node roles** follow the sign of the net demand φ = load − fixed supply − device output: φ > 0 is a load, φ < 0 a fixed-power source, and φ = 0 a junction. The slack holds the supply temperature and closes the mass balance.
- **Sources.** A source heats the return water it takes in to `Ts_set` and injects it at its node. Without supply inflow (every IES-134 source) the node is at `Ts_set`. A source at a pass-through node, which receives supply water, is a mixing node with its injection at `Ts_set`; energy is conserved, and the flag `source_with_supply_inflow` lists such nodes.
- **Flow reversal** needs no special handling. Flows are signed unknowns, and the temperature equations use the current flow directions.
- **MH1.** Zero-demand, source-free subnetworks behind a bridge carry exactly zero flow. They are removed before solving and reported with m = 0 and NaN temperatures. This covers the summer states (51 zero-demand heat nodes), HS2 = 0 and CCHP heat = 0, without the legacy 0.114 MW and zeroing hacks.
- **Slack power** is reported two ways: enthalpy-exact (`HS1`, the physical value) and by the nodal formula (`HS1_nodal`, the legacy definition with the H1 sign restored).
- **Sink slack.** A heat slack that absorbs heat is flagged `dispatch_invalid`. Its return temperature is undefined in the model, so it is a declared convention: `To` by default, or `--sink-slack-tr`.
- **Relaxation ladder.** If the outer loop of the decoupled solver fails (stall, non-finite withdrawals, iteration cap), it is restarted cold with (Anderson 4, relax 0.5), then (0, 0.5), then (0, 0.25). Every result records whether the ladder was used and at which level: `ThermalResult.ladder` (level 0 = requested strategy, k = ladder entry k, None = every level failed; one record per attempt), `SystemResult.thermal_fallback` per carrier, `summary.json["thermal_fallback"]` and the sweep columns `h_fallback_level`, `h_first_converged`, `h_outer_first`, `h_outer_total`, `h_n_solves`, `h_n_solves_with_ladder`, `h_n_first_failed` (and `c_...`). Under `dc_ebm_local`, which solves the heat network several times, these are aggregated over all solves: the level is the highest one used, and `first_converged` is False if the requested strategy failed in any solve. `--no-thermal-fallback` / `SolveOptions(thermal_fallback=False)` switches the ladder off.
- **Conformance guard.** `solve_thermal` re-checks every result that claims convergence, whatever the solver: NaN temperatures at a node with through-flow, non-finite flows, pressures or slack power, or a node reported stagnant despite through-flow make it not converged (`flags["nonconforming_state"]`). Sweeps record `h_conform` / `c_conform` (`check_result` at its default tolerances).
- **Friction laws** (`ThermalNet.friction`; in version-2 files `heat.model.friction`). The law is case data. It enters the fingerprint (`<carrier>.model`, `<carrier>.K_fixed`) only when it differs from the default, so default fingerprints are unchanged.
  - `'shifrinson'` (default): λ = 0.11 (k/D)^0.25, the IES134 Demo law (Liu et al. 2016). It does not depend on the flow.
  - `'colebrook'`: Colebrook–White, solved for 1/√λ by Newton's method to machine precision (|dx| ≤ 4 eps |x|). If the iteration does not reach that precision, it raises ArithmeticError rather than return an inaccurate value.
  - `'swamee_jain'`: the Swamee–Jain explicit approximation, about 1–3 % from Colebrook.
  - `'fixed_K'`: the complete resistance K of each pipe (`K_fixed`, Pa per (kg/s)²), used as given.
- **Reynolds-dependent laws** (`colebrook`, `swamee_jain`) need the kinematic viscosity `nu` (m²/s), with Re = 4|m| / (ρ π D ν). Both use one declared laminar/transition rule (`iescore/friction.py`):
  - λ = 64/Re for Re ≤ 2300;
  - the turbulent law for Re ≥ 4000;
  - λ linear in Re in between, continuous at both ends;
  - Re is floored at 1, so K stays finite as m → 0.
- **alpha.** For `shifrinson`, `colebrook` and `swamee_jain`, K = (1 + α) · 8 λ L / (π² ρ D⁵): the factor (1 + α) multiplies K for all three laws, as in the default law. With `fixed_K`, α is NOT applied, because `K_fixed` is already the complete resistance. The version-2 loader refuses α ≠ 0 together with `fixed_K`. With `fixed_K`, the fingerprint hashes neither roughness nor α.
- **Picard loop** (Reynolds-dependent laws, with any registered solver). `solve_thermal` solves the network with fixed resistances K_k (`net.with_fixed_K(K_k)`, ladder included) and then sets K_{k+1} = K(Re(m_k)).
  - It stops when max_k |K_{k+1} − K_k| m_k² / max_k(K_{k+1} m_k²) ≤ `ThermalOptions.friction_tol` (1e-13) over the active pipes. This is the law scale of `check_result`, so a zero-length pipe or a pipe without flow never gives 0/0.
  - It runs at most `friction_max_iter` (100) iterations. If the loop does not converge, or an inner solve fails, the result has `converged=False` and gives the reason in `message`.
  - Warm-start flows may be NaN on pipes outside the active network. They are masked to 0.
  - The records are `flags["friction"]` (law, iterations, `K_change_last` = the stop quantity, `K_rel_change_last` for information, inner ladder use), `ladder["friction_picard"]` and the per-pipe `friction_state` (`K_used`, `K_at_state`, `Re`, `darcy_f`). results.csv also gets per-pipe rows `Re`, `darcy_f` and `K`.
  - `ThermalResult.ladder` aggregates every Picard iteration: whether the ladder was used in any iteration, the highest level, the attempts tagged `picard_iteration` / `picard_attempt`, and `picard_inner`. `flags["outer_fallback"]` names each iteration that used the ladder. As a result, `SystemResult.thermal_fallback`, the CLI line and the sweep census see a ladder use in any iteration.
  - Convergence is linear. On IES134 (abc 1–4 and six year rows, both profiles, heat and cold, decoupled and unified) the loop needed 2–7 iterations. A laminar loop contracts by about 1/2 per iteration and needs more.
- **slack_mode** (`'pin'`, the default, or `'mix'`). Under `pin`, the legacy Demo convention, Ts = Ts_set at the slack, whatever supply water flows in. Under `mix`, the SolUtil / TESPy convention, the slack's own injection max(out − in, 0) at Ts_set mixes with the supply inflows. The solver, `thermal_residuals`, `check_result` and the slack powers all use the selected mode. Without supply inflow at the slack, the two modes agree bit for bit.
- **Scalar network temperatures.** `Ts_set`, `To`, `Ta` and `sink_slack_Tr` must be scalars. `ThermalNet` refuses an array with a ValueError. Per-node, per-source and per-pipe temperatures are planned for S6b.

## Profiles

| | `legacy` | `corrected` |
|---|---|---|
| Gas Reynolds number | ρ v d / ν, as written in MAIN.m:527 (DI-20) | v d / ν |
| Gas pressure in the P² law | the 300 kPa slack value used directly (DI-21) | absolute = gauge + 101.325 kPa; results reported as gauge and absolute |
| t/h → kg/s factor in the temperature exponent | 0.278 (DI-23) | exact 1/3.6 |
| Return temperature at a load node | fixed at To | load outlet water mixed with return inflows |

Both profiles also carry the fixes that never change a legacy result:

- device injections at their table nodes (DI-12) and GB gas in the gas solve (DI-13);
- net-source nodes inject at the supply temperature (DI-14), mixing at pass-through nodes;
- MH1 replaces the HS2/CCHP special cases (DI-15/16);
- consistent reversal (DI-17);
- enthalpy-exact HS1 (DI-11) with the sign-restored nodal value (HF8);
- physical pipe losses next to the legacy loss formulas (DI-09/10);
- per-bus generator attribution (DI-07/08);
- convergence flags (DI-18).

The `fixed` load-return convention conserves energy only when loads are leaves, as they are in IES134. Otherwise iescore flags `fixed_return_at_nonleaf_load`.

**Profile requirements.** A case can state, in `meta.profile_requirements`, the profile conventions its answers were computed with. Version 2 has this block. Version 1 reads it from its free-form `meta` and checks it the same way. Every key is optional:

| Key | Values | Profile field (CLI override) |
|---|---|---|
| `thermal_mass_factor` | number > 0: 1.0 exact, 1.0008 = 3.6 × 0.278 legacy | `thermal_mass_factor` (`--thermal-mass-factor`) |
| `load_return` | `fixed` or `mix` | `load_return` (`--load-return`) |
| `sink_slack_Tr_C` | °C, or null = the network's To | `sink_slack_Tr` (`--sink-slack-tr`) |
| `gas_re_convention` | `legacy` or `kinematic` | `gas_re` (`--gas-re`) |
| `gas_pressure_basis` | `gauge_as_absolute` or `absolute` | `gas_pressure` (`--gas-pressure`) |
| `gas_friction` | `altshul` or `weymouth` | `gas_friction` (`--gas-friction`) |
| `P_atm_kPa` | kPa, > 0 | `P_atm` (`--p-atm`) |

- The value `'any'` states that the answers do not depend on that convention. For example, `load_return` is `'any'` for a network whose loads are all leaves.
- Numbers are compared with a relative tolerance of 1e-12, so 1.0008 matches 3.6 × 0.278.
- `solve_system` refuses a profile that contradicts the block with `iescore.profiles.ProfileRequirementError`, a ValueError that names every conflict. With `SolveOptions(profile_requirements="flag")` (CLI `--profile-requirements flag`) it solves anyway and lists the conflicts in `flags["profile_mismatch"]`.
- The API satisfies a block with `Profile.with_(...)`. The command line uses the override flags in the last column. The CLI refusal names the flags that are needed.
- The block is recorded in summary.json `case`. It never enters the fingerprint. Cases without it, such as every IES134 case, are unaffected.
- A version-2 case whose `meta.status` is `'external-benchmark'` must carry the block with every key of its carriers (see "Generic JSON cases").

## Case identity

The identity of a case is computed from its content when it is solved (`iescore.identity`), never taken from a stored label. Project rule: never change a given power, set point, control mode, topology or data row and keep the same case identity.

- The fingerprint hashes every input that defines the operating point, per component: electric bus/gen/branch tables, gas loads, supplies, pipes and parameters, heat/cold net demands, pipes and parameters, every device list, and the control. Labels, names and the model profile are not part of the case.
- The IES134 builder chooses the base from the content of the seven input rows (P, Q, H, G, C, WT, PV):
  - rows equal, bit for bit, to the as-received Demo row k: base `legacy/asis/abck`, whatever label the input dict carries (a stale label is kept as `input_label_stale`);
  - other rows labelled `abc=k` (static Q/cold/WT tables, edited rows): base `legacy/asis/abck` rebuilt from the legacy files, so the case is derived;
  - dataset rows (`dataset_inputs`, `npz_inputs`): base `derived/legacy-inject/<timestamp>/<wtpv>/<q_rule>@<12-hex digest of the rows>`. The timestamp, wtpv and Q rule are descriptive; the digest identifies the operating point, so a scaled or edited row gets its own identity, and a Q row that does not follow the declared rule is named `q-custom`;
  - bare arrays without a family: no base, `unregistered/IES134-arrays+<hash of the whole case>`.
- Anything that differs from the base is `derived/<base>+<12-hex hash of the changed components>`: another topology, the static Q/cold/WT tables, a `dc_ebm*` control, or any later edit through the API or an edited JSON file. `res.identity["changes"]` lists the changed components (for example `["electric.branch"]`).
- `export-json` writes the base identity, its fingerprint and the input rows. An unchanged export keeps the identity when it is loaded again. The base fingerprint is rebuilt from the legacy files (`legacy/asis/abcK` from row K; a dataset base from the stored rows, which must reproduce the digest); a stored fingerprint that the rebuild contradicts is ignored (`base_fingerprint_mismatch`, `base_verified` False). If the base cannot be rebuilt, for example because `legacy/` was removed, `base_verified` is None and the result label, `summary.json` (`case.identity_verified`) and the sweep column `identity_verified` say so (`... (unverified)`). A JSON case without a base is `unregistered/<name>+<hash>`.
- Exported cases and summaries contain no absolute local paths: paths inside the repository are written relative to it, others as `<external>/<file name>`.

## IES134 inputs

- `--abc 1..4` selects the four embedded Demo rows: 2019-02-06 14:00–14:45, 2025 workbooks at 3 decimals. `--q-source`, `--cold-source` and `--wt-source static` switch to the static tables (derived).
- `--timestamp` with `--npz` selects a full-precision dataset row:
  - `--wtpv v2025|v2026` picks the wind/PV version;
  - `--q-rule qs` uses static Qd/Pd and `q1` uses Demo row 1. N108 has no reference P and runs at Q = 0.
- `--topology` sets the electric topology:

  | Label | E107 | E108 / E109 |
  |---|---|---|
  | `DEMO` | N79 | N21→N132 / N20→N133 (as received) |
  | `HYBRID` | N79 | N20→N132 / N21→N133 (Table B1) |
  | `CFG` | N22 | N20 / N21 |
  | `E107CFG` | N22 | Demo E108/E109 |

  E112 (N37–N35) is carried as a normally open branch.

## Outputs

`results.csv` is the canonical long format: `carrier, local_id, global_id, quantity, unit, value, source`.

- Global ids are N1–N134, E1–E112, G1–G103, H1–H104 and C1–C8.
- `source` is one of `input`, `solved`, `derived` or `legacy_formula` (a legacy reporting formula, kept for comparison).
- Units are the legacy units: MW, Mvar, p.u., degrees, m³/h, kPa, t/h, °C.

`summary.json` holds:

- case metadata with the solve-time identity (`case.identity`, `case_identity`) and the result label;
- `thermal_fallback` per carrier (ladder used, level, attempts);
- slacks (DS P/Q, GS1, HS1 exact and nodal, HS1 outlet temperature, CCHP cold) and the coupling chain;
- losses (electric; physical heat losses; legacy loss formulas);
- ranges, iterations, global balances, informational limit checks, flags and timing;
- the software environment. The host name is recorded only with `--record-host`.

Opt-in features add keys only when they are used, so default outputs are unchanged:

- summary.json `thermal_solver`: a non-default solver per carrier, with its provenance (sha256, source file). The compare JSON and the sweep records and summary carry it as well;
- summary.json `thermal_model`: a non-default friction law or slack_mode per carrier, with the Picard record;
- `flags.<carrier>_friction` and `flags.<carrier>_slack_supply_inflow`;
- `flags.profile_mismatch` (only under `--profile-requirements flag` / `SolveOptions(profile_requirements="flag")`);
- `case.ignored_keys_v1`, after a version-1 load that ignored keys;
- `case.profile_requirements`, when the case states them;
- results.csv rows `Re`, `darcy_f` and `K` per pipe, for a Reynolds-dependent law.

## Evaluator and T2 gates

`--workspace` writes `iescore_ws.mat` in the legacy MAIN.m workspace layout (`iescore.evaladapter.to_legacy_workspace`), so the unmodified evaluator `ies134eval` can score it. For states with MH1-pruned heat nodes the workspace leaves the zero-flow part out and renumbers the rest; `write_label_files` writes matching labels.

`--evaluate` (`evaladapter.evaluate_t2`) runs the evaluator and applies the T2 gates. The single source of thresholds and conventions is `cases/gates_v1.yaml` (or `--gates`, or `$AI4R_GATES_FILE`, the variable `scan/ref_classify.py` also reads; `$AI4R_GATES` is a deprecated alias). The repository is the checkout that contains this package (or, for a copy installed with `pip install ./iescore`, the checkout named by `$AI4R_REPO`); both must carry `iescore/pyproject.toml` and `cases/gates_v1.yaml` (`iescore.pathutil.repo_root`). Nothing is guessed from the location of an installed package, so an unrelated `cases/` next to site-packages is never read or executed. The embedded mirror is used only if that file or PyYAML is missing, and the result says so (`gates_source`, `gates_fallback`). The adapter does not decide which gate applies to which model; the gates file does (gates_v1 ≥ 1.1.0, `convention_rules`):

- **State conventions.** `profile_conventions["iescore/<profile>"]` gives the model convention (`legacy_0278` or `exact`) and the HS1 definition. iescore writes the nodal slack power into the workspace, so HS1 is `nodal`. A modified profile is matched against `model_conventions`; if nothing matches it is `mixed`, and convention-dependent gates are then not evaluable (never passed).
- **Rows in the state's convention.** Where the state's model differs from the evaluator's default, `convention_rows` recomputes the check with the evaluator's own library: the gas pipe law for `exact` states (kinematic Re, gauge + 101.325 kPa, tag `corrected law`) and the global energy balances H8/C8 for `legacy_0278` states (tag `legacy 0.278 convention`). The evaluator settings and tags come from the gates file.
- **Gating.** `model_convention`, `row_convention` (`dimension`, `native`, `tags`, `if_missing`) and `load_floor_MW` are applied as `cases/validate_cases.py::apply_t2_gates` does. That shared function is loaded only from the repository's own `cases/` directory, never from the directory of a gates file given by `--gates` or the environment, so a gates path cannot make iescore execute code next to it; another engine file needs the explicit API argument `shared_engine_path`. If the shared engine is missing or fails to import, a built-in copy of the same rules is used, and `gate_engine` / `gate_engine_note` record which engine ran and why. `IESCORE_GATE_ENGINE=builtin|shared` forces one. An applicable gate that matched no row is `NOT_EVALUATED`, and the overall status is then `not_evaluable`, never a vacuous pass.

The legacy workspace holds only the Demo model: the 0.11 (k/D)^0.25 law with one roughness and one alpha, and the slack at Ts_set (`slack_mode` `pin`). `--workspace` and `--evaluate` on a case with a non-default friction law, slack_mode or per-pipe roughness are therefore refused, before solving and before anything is written (`evaladapter.legacy_workspace_problems`). The API `to_legacy_workspace` raises ValueError on such a result. As a result, the evaluator never scores a state that was solved with a different law.

## Generic JSON cases

Two versions of the format exist. `load_json` and `case_from_dict` dispatch on `version`. `iescore/jsoncase.py` documents version 1 (`"format": "iescore-case", "version": 1`):

- electricity as MATPOWER arrays;
- gas, heat and cold as node and pipe lists;
- device lists `cchp`, `p2g`, `eb`, `gb`, `ts`, `ec`;
- a control mode.

Nodes are referenced by 0-based index or by label. Examples:

- `iescore/examples/case9_electric.json`: the IEEE 9-bus data of MATPOWER `data/case9.m` (published test-system data, see `examples/NOTICE-case9.txt`; not covered by the Apache licence).
- `iescore/examples/toy_3carrier.json`: an illustrative 4-bus / 5-node / 7-node / 4-node system with CCHP, P2G and an electric boiler. It has loops in the electric, gas and heat networks.

`export-json` writes any IES134 operating point, as version 1 (the default) or as version 2 with `--format-version 2`.

**Version 1: unknown keys and strict loading.**

- The loader reads exactly the documented keys; `meta` is free-form. Any other key, such as a misspelt field, a per-pipe roughness or a pump list, is not read. Instead:
  - one `UnknownKeyWarning` names every key path, with indices collapsed, for example `heat.pipes[*].rough_mm (2x)`;
  - the paths are kept in `case.meta["ignored_keys_v1"]`, so summary.json `case.ignored_keys_v1` records them in unattended runs too. The key exists only when something was ignored. A stored key is never trusted, and the exporters never write it.
- `strict=True` (CLI `--strict-case`) refuses such a case.
- `version` must be an integral number (1, or 2 for version 2). 1.0 counts as 1. 1.9, "1" and true are refused.
- `meta.profile_requirements` is validated as in version 2 and enforced at solve time (see Profiles).
- The version-1 writer refuses what it cannot hold: a non-default friction law, slack_mode or per-pipe roughness. Such a case must be written as version 2 (`export-json --format-version 2`, or `dump_json(..., version=2)`).

**Version 2** (`"version": 2`; `iescore/jsoncase_v2.py`).

- **Schema.** `iescore/schema/iescore_case.v2.schema.json` (JSON Schema 2020-12) ships with the package.
  - The loader enforces the same rules without jsonschema. `pip install "./iescore[schema]"` enables `validate_schema` as a second, independent check.
  - The completeness rule for external benchmarks and the ban on `meta.extra.profile_requirements` are in the schema too, as a top-level `allOf` of if/then rules. The tests check that loader and schema accept and reject the same documents for these rules.
  - A few cross-field rules are checked only by the loader: node type against the sign of φ, per-node/per-pipe values equal to the network value, nu only with a Reynolds-dependent law, K per pipe exactly with `fixed_K`, α absent or 0 with `fixed_K`, roughness unless `fixed_K`, the slack index within range, and the network mode matching `heat`/`cold`.
- **Closed objects.** An unknown key is an error that names its path. Keys starting with `x-` are allowed at the top level, in `meta` and in node/pipe objects. Units are part of the key names. There are no silent physical defaults.
- **Heat/cold `model` block.**
  - It holds `friction`, `nu_m2_s` (Reynolds-dependent laws only), `alpha` (required except with `fixed_K`), `rough_mm` (network-wide or per pipe), `rho_kg_m3`, `cp_kJ_kgK`, `slack_mode`, and an optional `laminar_transition` assertion.
  - Each pipe has exactly one of `U_W_m2K`, `lambda_W_mK` or `R_mK_W`, plus `K_Pa_s2_per_kg2` with `fixed_K`.
- **`meta`.**
  - `description` and `status`: `external-benchmark`, `derived`, `illustrative` or `legacy-export`;
  - `source`: benchmark, citation, url, license, commit, files and converter with sha256, and the conversions applied;
  - `profile_requirements` (see Profiles). It is required, with every key of the case's carriers, when the status is `external-benchmark`. For heat/cold these are `thermal_mass_factor`, `load_return` and `sink_slack_Tr_C`. For gas they are `gas_re_convention`, `gas_pressure_basis` and `gas_friction`, plus `P_atm_kPa` when the basis is `absolute`. A case with electricity only needs no block. The block must not be placed in `meta.extra`;
  - the identity keys of version 1, and `extra` (free-form).
- **Unsolvable features are refused, never dropped.** The loader raises NotImplementedError naming the field for pumps, compressors, gas `P_set_kPa`, the reserved device lists, `in_service: false`, and per-node / per-pipe temperatures that differ from the network value.
- **`expected` block.** It holds published or reference answers, which the solver never reads.
  - `tol_abs` is a finite number ≥ 0, and `printed_digits` is an integer ≥ 0.
  - The answers are kept in memory as `case.meta["_expected"]`.
  - `compare_expected(res)` returns, per carrier and quantity, max |solved − expected| and the worst id, plus `within_tol`, the `profile` of the result, the case's `profile_requirements` and `profile_mismatch`. A result solved under a contradicting profile is never reported as within tolerance.
- **Conversion.**
  - `convert_v1(doc)` converts a version-1 document through the strict version-1 loader.
  - `dump_json(case, path, version=2)` and `export-json --format-version 2` write version 2.
  - A converted case keeps its fingerprint, its identity and a bit-identical solution.

## Control modes (derived, labelled)

`--control` selects how the electric boilers respond. All three modes need `--hs1-base`, and none of them is the IES134 Demo control; the case identity is derived.

- `dc_ebm`: the electric boilers take the marginal heat at the HS1 station, P_EB = max(HS1 − base, 0)/0.95, split 2:1 by capacity. This is one pass.
- `dc_ebm_cap`: as `dc_ebm`, with EB1/EB2 capped at 2.8/1.4 MW.
- `dc_ebm_local`: the EB heat is injected at N103/N122 and solved by an outer loop until HS1 equals the base value. The loop's convergence is part of `converged` (`flags.converged.control`); `coupling.dc_ebm_local` reports `saturated` and `HS1_minus_base_MW`.

## Extension point for a unified heat Newton (M3)

**The optional solver `'unified'`.** RQ-A M3, the simultaneous signed-flow/pressure/temperature Newton of study rqa_20261026b (decision ADOPT_CANDIDATE), ships as `iescore/solvers/rqa_m3_unified.py`. The file is a byte-identical copy of `methods/rqa_m3/unified_newton.py` (sha256 `ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3`), so an installed wheel has M3 without a repository checkout.

- **Loading.** The solver is never registered at import. It is loaded on its first request: `solve_thermal(..., solver="unified")`, `SolveOptions(thermal_solver="unified")`, `--thermal-solver unified`, or the same request in spawned sweep workers. The first request:
  - reads the file once;
  - checks the pinned sha256, and raises RuntimeError on any edit, so an edited copy never runs;
  - executes exactly the verified bytes;
  - registers the solver behind guards.
- **Guards.** The solver raises ValueError for:
  - slack_mode `'mix'` (M3 implements only `'pin'`);
  - a non-scalar Ts_set, To or Ta;
  - a Reynolds-dependent law handed to it directly. Through `solve_thermal`, the Picard loop gives it fixed-K networks, which it supports.
- **Reference and records.** M2 (`'decoupled'`) stays the default and the reference. A non-default solver is recorded with its sha256 in summary.json (`thermal_solver`), in the compare JSON, and in the sweep (per record and in the summary). Fingerprints never include the solver. M3's own ladder record follows its restart semantics: the level is the restart index.
- **Tests.** `tests/test_iescore_unified.py` checks the byte identity, the lazy hash-verified registration, unchanged defaults, the guards, and agreement with the decoupled solver on rings, meshed grids and IES134 in both profiles.

Any other solver plugs into the same extension point. The interface is specified in `iescore.thermal.HeatFlowSolver`; in short:

| Item | Specification |
|---|---|
| Registration | `register_solver(obj)`; `obj.name` is a unique non-empty str, `obj.solve(net, opts, warm) -> ThermalResult`. Select it with `SolveOptions(thermal_solver=name)` or `solve_thermal(net, opts, solver=name)`. `'decoupled'` cannot be replaced; `replace=True` overwrites another name; `unregister_solver(name)`. |
| Inputs | `net: ThermalNet` is read-only. `phi` is the net demand in MW (load > 0, source < 0, slack entry ignored); `mode` gives s = ±1; `mass_factor`, `load_return` and `sink_slack_Tr` are the profile conventions and must be honoured. `opts: ThermalOptions` (tolerances). `warm`: None or full-size `m`, `p`, `Ts`, `Tr` (may hold NaN). |
| Active network | `node_active, pipe_active = active_network(net)` (MH1). Pruned pipes have m = 0; pruned nodes have NaN p, Ts, Tr. |
| Unknowns | `StateLayout.of(net)`: x = [m on active pipes, p on active non-slack nodes (p_slack = 0), Ts and Tr on active nodes], so n_p + 3 n_a − 1 unknowns. `pack` / `unpack` convert to full-size arrays. |
| Equations | `thermal_residuals(net, m, p, Ts, Tr, node_active, pipe_active)`: continuity at active non-slack nodes with q(Ts, Tr); pipe law on active pipes; one supply equation per active node (pin Ts = Ts_set at the slack, otherwise mixing with source injection at Ts_set); one return equation per active node (pin Tr = Tr_sink at a sink slack, Tr = To at loads under `fixed`, otherwise mixing with load outlet water under `mix`). `supply_kind` / `return_kind` name the equation used per node. `residual_vector(net, x, layout)` stacks them in layout order (a square system). Stagnant nodes (no through-flow) have undefined temperatures and no equation. |
| Stagnancy | A property of the flows: an active non-slack node whose active pipes all carry m = 0 (`flow_stagnant`). Only there may Ts/Tr be NaN; the node is listed in `res.stagnant` and its two temperature equations are dropped. Every other active node and the slack must have finite Ts and Tr. NaN never makes a node stagnant. |
| Output | Build the result with `assemble_result(net, m, p, Ts, Tr, node_active, pipe_active, converged=..., solver=name, ...)`, so q, slack powers, losses, pipe-end temperatures, flags and the default `stagnant` mask (from the flows) are computed exactly as for the decoupled solver. Set `converged` only if `check_result(net, res, tol...)["ok"]`. Fill `res.ladder` with `no_ladder(name, False, False, res)` or a record with the same keys. Raise `ValueError` for an ill-posed network; never return a silently wrong state. |
| Acceptance | `check_result(net, res, tol_mass, tol_law_rel, tol_T, tol_flow=0)`: continuity at every active non-slack node, the law on every active pipe, both temperature equations at every node with through-flow and at the slack (a NaN residual counts as infinite), plus `state_problems` (finite m and p on active elements, finite slack powers, `stagnant` consistent with the flows) and m = 0 / NaN temperatures on MH1-pruned elements. `solve_thermal` applies `state_problems` to every result that claims convergence and marks a defective one not converged. |
| Ladder | The relaxation ladder of `solve_thermal` applies only to `'decoupled'`. For a Reynolds-dependent law, the Picard loop aggregates the ladder records of all its inner solves (`ThermalResult.ladder`, `flags["outer_fallback"]`). |

`tests/test_iescore_m3_interface.py` contains a dummy unified solver for tiny networks: `scipy.optimize.root` on `residual_vector` alone, with a finite-difference Jacobian. It reproduces the decoupled solution to 1e-8 in four variants: mix, legacy fixed return with 0.278, a source at a pass-through node, and cooling. That shows the residual specification is complete. The tests also check conformance on IES134 abc=1 (both profiles) and on an MH1 state, that an all-NaN or half-flow state fails `check_result`, that an exactly stagnant node may carry NaN temperatures, and that a registered solver claiming convergence with a NaN state is reported as not converged by `solve_thermal` and `solve_system`.

## Job slots on shared servers

`iescore.slots.SlotPool` implements the project convention: `${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}/slot_1..N`, locked with `flock -n` (`msvcrt.locking` on Windows). N comes from `$AI4R_MAX_JOBS`, else exactly the rule of `research/templates/jobrun.sh`: 24 on hosts with at least 32 online logical CPUs (gpu-host), 12 with at least 16 (compute-host), otherwise 3/4 of them. Every track on a host therefore derives the same N. `sweep --use-slots` holds up to `--workers` slots and starts one process per slot obtained.

## Validation (round 2, 2026-10-26; re-run with 0.3.0 after the second review; unchanged in 0.4.0.dev0)

Full numbers are in `design_claude_2026-10-25/experiments/fix_iescore/fix_iescore.report.txt`. Same-implementation caveat: agreement with the legacy Demo shows that the same equations are solved, not that they are physically right, and the evaluator is only partially independent.

The second-review fixes (0.3.0) change identity bookkeeping, conformance checks, gate-engine loading, slot defaults and exported paths, not the numerics. Every number below was reproduced with 0.3.0: the legacy comparison row by row (225 rows, 0 differences), the T2 sample (same sample, identical worst ratios), and the year sweeps (identical summary statistics, ladder census and iteration statistics). New in the 0.3.0 year census: all 5 × 35,040 identities have the form `derived/legacy-inject/<ts>/<wtpv>/qs@<digest>` (with `+<hash>` for the CFG topology), all distinct and all verified; `check_result` passes on every converged heat and cold state.

0.4.0.dev0 (S6a-1) adds only opt-in features. Its default outputs are bitwise identical to 0.3.0 apart from the `iescore_version` field of summary.json: CLI files, API arrays, exports and fingerprints of IES134 abc 1–4 × {legacy, corrected} and `toy_3carrier` × {legacy, corrected}, with only that field masked (`design_claude_2026-10-25/experiments/s6_xval/eng_fix2`). Every number below therefore holds for 0.4.0.dev0 as well. The opt-in features are validated by their own tests (see Tests).

1. **Legacy profile, abc 1–4, DEMO topology, against the Octave runs of the unmodified Demo.** These numbers are unchanged from round 1 (largest change 0) and are now an in-repo test (`cases/reference/iescore_legacy_abc1-4.json`).
   - Default tolerance: the differences equal the legacy stopping error. Heat and cold m ≤ 4.0e-3 t/h, gas f ≤ 5.9e-3 m³/h, gas P ≤ 6.2e-5 kPa, HS1 ≤ 3.6e-5 MW, V ≤ 2.3e-9 p.u., θ ≤ 8.8e-6°.
   - Tight tolerance: V ≤ 1.2e-14 p.u., θ ≤ 1.0e-12°, heat m ≤ 4.8e-10 t/h, T ≤ 1.2e-11 K, gas P ≤ 5.1e-11 kPa, HS1 ≤ 3.3e-12 MW. Gas f ≤ 5.3e-9 m³/h, except the zero-demand leaves G78/G87 (1.6e-7), where the legacy tight state itself violates continuity by that amount.
2. **Evaluator T2 on a stratified sample of 200 timestamps of 2019, in both profiles** (gpu-host, gates_v1 1.1.0): 400/400 pass. The worst ratio to a threshold is 0.052 (T2-E-GLOBAL).
   - The sample contains every timestamp that needed the ladder (16), every heat load < 0.44 MW (18), every surplus state (19), and 147 stratified by month × class. 106 are MH1 states.
   - The shared gate engine (cases/validate_cases.py) and the built-in one agree on all 400 runs.
   - Under the committed 1.0.1 gates, which ignore conventions, all 18 low-load legacy states fail T2-HC-GLOBAL: heat load 0.30–0.43 MW, and the exact-convention balance is 4.38e-4 MW, which is the 0.278 vs 1/3.6 loss gap. In their own convention the balance is ≤ 3.4e-14 MW.
3. **Full year, 35,040 timestamps per configuration** (gpu-host, 24 processes under the job slots):

   | Configuration | converged | heat ladder used (level 1 / 2) | plain M2 (ladder off) |
   |---|---|---|---|
   | legacy, DEMO, v2025 | 35,040 | 8 (7 / 1) | 35,032 |
   | corrected, DEMO, v2025 | 35,040 | 14 (8 / 6) | 35,026 |
   | corrected, CFG, v2026 | 35,040 | 14 (8 / 6) | – |

   - The cold network never needed the ladder.
   - The plain-M2 failures are exactly the ladder states. All are heating-season outer-loop stalls (no halving of |dq| for 40 iterations).
   - Every configuration has 20,640 MH1 states. 20,557 are dispatch-invalid (HS1 < 0): 20,552 MH1 states and 5 of the 19 surplus states.
   - 14,381 states are classed as heating season (heat load ≥ 20.001 MW and no MH1 node). HS1 > 0 in all of them, but that follows from the classifier and is a consistency check.
   - No source has supply inflow, and every identity is `derived/legacy-inject/...`.
   - Solve time: 34 ms mean, 54 ms p99, 0.55 s maximum.
4. **pandapower 3.5.6** and MATPOWER `case9` cross-checks of the electric part are as in round 1 (|ΔV| ≤ 2.1e-14 p.u.; case9 to 12 decimals). They share the MATPOWER lineage, so they check semantics and arithmetic only.

## Tests

`python -m pytest -q` in `iescore/` or from the repository root. Test modules are named `test_iescore_*.py`, and shared fixtures live in `tests/iescore_testkit.py` rather than a `conftest.py`, so they cannot shadow other packages' conftest modules in a root run.

- The legacy regression runs in a plain clone: `cases/reference/iescore_legacy_abc1-4.json` (119 KB) holds the key arrays of the Octave states abc 1–4 at default and tight tolerance.
- Tests that need the legacy files skip if `legacy/` is removed.
- `IESCORE_NPZ=<inputs_year.npz>` enables the year-data tests on hosts that have the data.
- **Honglin D1 regression.** `tests/test_iescore_friction.py` holds the S6 gates D1-A-M2 and D1-A-M3 and the native-law negative control. They read unlicensed private data, which is never embedded in the tests:
  - source: `$IESCORE_D1_DIR` if set, else `cases/reference/honglin_d1/`;
  - files: `honglin_d1_heat.json`, or the scouting pair `d1_heat_iescore_case.json` + `d1_heat_solution.json`.
- **When the D1 tests skip or error.**
  - They skip only when the data are not provided, that is, when the variable is unset and the tree holds no D1 file, as in a public release.
  - They error when the data are present but unusable, when the scouting pair is incomplete, or when `$IESCORE_D1_DIR` points to a directory without D1 data.
  - Unset `IESCORE_D1_DIR` for a public-release check.
- **Loader and schema agreement.** `tests/test_iescore_jsoncase_v2.py` checks that the version-2 loader and the shipped schema accept and reject the same documents. The checks cover the profile-requirements rules (complete, incomplete, `'any'`, gauge or absolute basis, the block in `meta.extra`) for six carrier combinations: each carrier alone, heat + cold, and all four.
- **CLI.** Every refusal is tested for one line, exit status 2 and nothing written (`tests/test_iescore_jsoncase_v2.py`, `tests/test_iescore_friction.py`). A check over a grid of 432 complete requirement blocks, under both profiles, shows that the override flags named by a refusal always satisfy the block.
- **Optional test dependencies.** The version-2 schema tests need `jsonschema` and skip without it. The gates-file tests need PyYAML (`pip install "./iescore[test]"`).
- **numpy floor.** The floor (numpy ≥ 1.22) is tested: the whole suite passes under `python -I` with Python 3.9, numpy 1.22.4 and scipy 1.7.3.

## Licence

Apache-2.0, like the rest of the project code (`iescore/LICENSE`; wheels and sdists carry `LICENSE` and `NOTICE`), with the exceptions listed in `iescore/NOTICE` and in the repository's `RELEASE_LICENSING.yaml`. The IES-134 data are not part of this package: they are read from `legacy/demo_mef`, whose files keep their original terms. `cases/reference/iescore_legacy_abc1-4.json` holds numeric results of running those files, is not covered by Apache-2.0, and goes with them. The case9 example data are published test-system data and are not covered by Apache-2.0 either (`examples/NOTICE-case9.txt`).
