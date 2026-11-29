# iesresults: IES-Results v1 result packages

One result package per run: topology, inputs and results in separate tidy tables, every row locating its node /
branch / device, step, unit and run version, so that a figure is drawn from the package instead of re-running the
engine. The format is engine-agnostic: adapters fill it from iescore solves, series and ramps, from iescore sweep
records, from legacy Octave workspaces and from the tables of the static-voltage-stability studies.

一次运行一个结果包：拓扑、输入、结果分表存放，每一行都写明节点/支路/设备、步、单位和运行版本。画图只读结果包；包里有什么、
缺什么由 package.json 声明（见下文"不重跑"的范围）。CSV 为完整全精度数据，Excel（results.xlsx）是同样表格的视图。

**What "no re-run" covers.** Every quantity a package declares (dictionary.csv, package.json coverage) can be
plotted without re-running. Some figures need opt-in data that a default export does not write:

| figure needs | export with |
|---|---|
| residual versus iteration (convergence-speed figures: damping, initial guesses, Newton variants) | `--history` (table convergence_history) |
| a parameter on the x axis (load ramps, CPF-like studies, damping or initial-guess sweeps) | `--ramp TARGETS=VALUES` (time.kind `scenario`) |
| sigma_min(J), sigma_min(Jr) per step | `--vsi`, or offline `python -m iesresults vsi DIR` on any package with electric states |
| line loading against the paper's ratings | `--branch-ratings ies134-tableB1` (rate_ref_MVA, line length_m) |
| multi-energy J_R terms of the 2019 method (finite-difference re-solves) | `from-ramp-table` of the study's own table (ies134-vsi, vsi2019) |

A package of `from-sweep` (iescore sweep records) is a **summary** package: system and convergence series only, no
inputs or node / branch states (declared as empty tables). `iescore sweep --results-package` and `iesresults export
--npz` write full states.

## Package layout

| file | content |
|---|---|
| `package.json` | schema id `ies-results/v1`, version `1.1`, run meta (engine, version, case, identity, profile, every solver option, environment, adapter, `run_id`), the step axis, every file with sha256 / bytes / rows, the coverage declaration, declared subset, history record, xlsx declaration |
| `meta.csv` | key/value records: run-level (`run.*`, the same values as package.json run), the steps (`step` rows; the value column holds the parameter of a scenario package), per-step identity, engine flags, messages, events (`event.qlim_switched`, `event.pv_to_pq`), `error` of a failed step, `dataset_row` |
| `nodes.csv` | topology: one row per node of each carrier (bus, gas / heat / cold node); `(carrier, element_id)` unique |
| `branches.csv` | topology: electric lines / transformers and pipes, with their end nodes, length, diameter, roughness, U, r/x/b, `rate_a_MVA` (the case's RATE_A; 0 = not given, not "unlimited"), `rate_ref_MVA` (opt-in reference rating) |
| `devices.csv` | topology: generators, electric units (WT/PV/ES) and coupling units (CCHP, P2G, EB, GB, TS, EC); `record=port` rows give the node a device connects to on each carrier and the power direction, `record=parameter` rows its ratings / efficiencies |
| `networks.csv` | network constants per carrier (baseMVA, slack pressure, Ts_set, To, Ta, cp, rho, roughness, alpha, mass factor, ...) |
| `inputs.csv` | every input value of every step (loads, set points, statuses, generator set points), as given in the case |
| `results_nodes.csv`, `results_branches.csv`, `results_devices.csv` | solved / derived values per element |
| `system.csv` | per-carrier slack outputs, fixed sources (HS2, GS2), losses, balances, ranges, totals, informational limit counts, opt-in sigma_min |
| `convergence.csv` | per step and carrier: converged, iterations, final residual norms, wall time, flags (iteration cap, non-finite values, alternate solution branch, relaxation ladder, pruning) |
| `convergence_history.csv` | opt-in (`--history`): per-iteration residuals of every solver call; empty otherwise (package.json says why) |
| `dictionary.csv` | one row per (table, element_type, carrier, quantity): unit, source kinds, description_zh, description_en |
| `results.xlsx` | optional: the same tables as sheets plus a README sheet |
| `<table>/part-NNNNN.csv[.gz]` | optional shards of a long table (large series); a step never spans two shards |

Long tables (`inputs`, `results_*`, `system`, `convergence`) share the columns

`run_id, time_index, timestamp, carrier, element_type, element_id, local_id, quantity, unit, value, source, flag`

`convergence_history` has `run_id, time_index, timestamp, carrier, stage, iteration, quantity, unit, value, flag`
(`stage` = the k-th call of that carrier's solver in the step: Q-limit rounds, relaxation-ladder attempts, Picard
iterations and control-loop passes each start a new stage; `iteration` 0 = the starting point or the stage settings).

* `carrier` electric | gas | heat | cold | coupling (device-internal quantities) | system (whole run);
  `element_type` node | branch | device | system (`element_id` = `system`, `local_id` empty).
* `element_id` is the global label: IES134 N-labels for nodes, E/G/H/C labels for branches, device names
  (`CCHP`, `P2G1`, `EB1`, `WT3`, ...) and `<bus label>:<units>` for generator rows (`N19:WT1+ES7`, as in iescore's
  results.csv). `local_id` is the 1-based row in the engine's own table and must match the topology.
* `source` input | solved | derived | legacy_formula (a legacy reporting formula with a known defect).
* `value` is the shortest repr of the binary64 value (`float(text)` gives back the same bits; the validator accepts only
  this canonical text); `nan` / `inf` only with a non-empty `flag` and a flag only on a non-finite value: pruned,
  stagnant, zero_flow, not_converged, nonfinite, not_assessed, unbounded, not_applicable.
* Units are the legacy native units of `iescore.results.long_rows` (MW, Mvar, p.u., deg, m3/h, kPa, t/h, kg/s, degC,
  Pa); they are never converted and every one is declared in `dictionary.csv`.

### Steps, time and parameters

* `time_index` is 0..n-1 in every adapter; the row of the dataset (inputs_year.npz, a sweep record) is the per-step
  meta `dataset_row`. **Join packages on `timestamp`**, not on `time_index`.
* `time.kind` single | series (ISO 8601 timestamps, unique per package; a non-chronological order is a warning) |
  scenario (a parameter axis: `time.axis` = name, unit, description and the values; the steps may share one
  timestamp, e.g. a load ramp at 2019-02-06T14:00).
* A step whose build or solve raised is a **failed step**: meta `error`, `time.failed_steps`, convergence
  `system converged = 0`; it may hold any subset of the rows. A step that did not converge is not a failed step: it
  keeps all rows, flagged.
* **Coverage.** package.json `coverage.tables[table]["element_type|carrier|quantity"]` declares which elements have a
  row at every good step: `all` (every topology element of that carrier), `system`, or the list of element ids. A
  step whose elements differ is recorded by the writer as a gap (`coverage.gaps`, a warning); any other difference is
  a validation error. An empty step table carries `tables[t].empty_reason`.

### Conventions of the values

* **Inputs versus as-solved values at device ports.** `inputs` holds the case as given. At the nodes a coupling device
  connects to (device port nodes) the coupling and the control add the device input / output during the solve; there
  `results_nodes` repeats the quantity as solved (source `derived`): electric `Pd` (EB / EC / P2G), gas `load`
  (CCHP / GB fuel) and `supply` (P2G gas), heat / cold `phi`. The CCHP generator `Pg` is in `inputs` (case value) and
  in `results_devices` (set point derived by the coupling). So an "input load" plot never includes solved device
  demand. (Legacy workspaces: MAIN.m already adds the device inputs to E_data.bus and load_G; their dictionary says so.)
* **Heat / cold signs.** `phi`: load > 0, fixed source < 0, slack 0. `power`: a magnitude by role (positive for loads
  AND for sources / slack); use `role` or `phi` for the direction. `q`: withdrawal > 0. `loss_ambient_*` and
  `heat_loss_supply/return`: heat flow water -> ambient. For a cold network (IES134: Ta = -5 degC, colder than the
  water) a positive value is cooling GAINED; `cooling_loss_total = -(loss_ambient_supply + loss_ambient_return)` is the
  signed cooling loss. `balance`: heat = source - load - (ls + lr); cold = source - load + (ls + lr).
* **Fixed sources.** System `HS2` (heat: fixed source nodes that are neither the slack nor device ports; IES134: N58,
  10.001 MW) and `GS2` (gas: given supply at non-slack nodes that are not P2G ports; IES134: N54, 2000 m3/h) are
  written by the iescore and the legacy adapter alike.
* **Derived controls.** dc_ebm / dc_ebm_cap: EB `E` and `H_station` (heat supplied at the HS1 station), system
  `HS1_boiler`; dc_ebm_local: EB `E` and `H` (heat at the EB node).
* **Flags.** `HS1_outlet_T` is `not_applicable` (not `nonfinite`) when the heat slack acts as a sink; a non-finite input
  is `nonfinite` whatever the convergence state and counted in convergence `n_nonfinite_inputs`; `flag_nonfinite`
  counts non-finite results without a structural reason.
* **Run record.** `run.solve_options` holds every solver option (electric tol / max_it / start, gas tolerances /
  max_it / f_init, thermal tolerances / max_outer / max_newton / m_init / anderson / relax / stall_outer, friction
  Picard settings, heat solver, fallback). `run.environment` holds platform, Python, numpy, scipy, BLAS thread
  variables, worker count, the git commit (+ dirty flag) and, with `--record-host`, the host. The environment is not
  part of the run key: `run_id` identifies the request (case, inputs, profile, options, opt-in extras and the step
  timestamps / rows / parameter values), so the same request gives the same `run_id` on every machine, and two
  packages of one solve filed under different timestamps have different run_ids. The file content is identified by
  the sha256 values in package.json (it also depends on round-off of the platform); meta.csv differs between machines
  only in `run.environment`.

## Encoding

CSV files are **UTF-8 with a byte-order mark** and CRLF row ends on every platform. Excel on Windows needs the BOM to
show the Chinese descriptions when a CSV is opened by double click (without it Excel decodes the ANSI code page);
Python reads them with `encoding="utf-8-sig"`, which accepts files with and without the BOM, and pandas with
`pd.read_csv(path, encoding="utf-8-sig")`. The package reader accepts both. `package.json` is UTF-8 with LF ends.
File names are lower-case ASCII, relative, forward slashes, no Windows reserved names (checked by the validator).

## Excel

`results.xlsx` is written with the standard library (zipfile + XML; no package needed on the locked server envs) and
opens in Excel, LibreOffice and openpyxl. A table with more than `--xlsx-max-rows` rows (default 300,000) is split
over sheets `<table>_1`, `<table>_2`, ... (at most `--xlsx-max-parts`, default 4); a larger table holds only its
first step, declared in `package.json` (`xlsx.sheets.<table>.subset`, `xlsx.complete = false`). With the defaults an
IES134 CFG series stays complete in Excel up to about 600 steps (6 days at 15 min; results_branches has 1,980 rows per
step); a smaller `--quantities` subset stays complete for longer. 960 steps complete would be a 205 MB workbook, which
is why the default stops earlier. Excel shows 15 significant digits; the CSV holds the full precision.
`validate --deep-xlsx` compares every cell with the CSV.

## Commands

```bash
python -m iesresults export --case ies134 --abc 1 --profile corrected --topology CFG --out runs/abc1_pkg --xlsx
python -m iesresults export --case ies134 --abc 1 --profile corrected --topology CFG --history --vsi --branch-ratings ies134-tableB1 --out runs/abc1_full
python -m iesresults export --case ies134 --abc 1 --profile legacy --topology DEMO --ramp electric=1:5:0.25 --vsi --out runs/rampA
python -m iesresults export --case iescore/iescore/examples/toy_3carrier.json --profile corrected --out runs/toy_pkg
python -m iesresults export --benchmark cases/benchmarks/synthetic/synthetic_grid_multisource_4x4.json --out runs/synth_pkg
python -m iesresults export --case ies134 --abc-series 1,2,3,4 --profile legacy --out runs/abc_series
python -m iesresults export --npz inputs_year.npz --timestamps-file cases/s6/season_sample_v1.txt --profile corrected --topology CFG --out runs/season60 --xlsx
python -m iesresults export --npz inputs_year.npz --rows 0:35040 --quantities Vm,Ts,Tr,results_branches:m --compress --workers 12 --out runs/year
python -m iesresults from-sweep runs/sweep_2019 --out runs/sweep_2019_summary        # summary package (no states)
python -m iesresults from-legacy runs/R1_abc1/legacy_ws.mat --timestamp 2019-02-06T14:00 --out runs/R1_pkg
python -m iesresults.adapters.barry_liu2016 --state islanded_coupled_power_flow --out runs/barry_coupled
python -m iesresults from-ramp-table experiments/ies134_vsi/ramp_points.csv --preset ies134-vsi --group A --out runs/vsiA
python -m iesresults from-ramp-table <vsi2019 out>/A0/fig2.csv --preset vsi2019 --out runs/vsi2019_A0_fig2
python -m iesresults vsi runs/abc1_pkg                 # sigma_min(J), cond(J), sigma_min(Jr) rebuilt from the package
python -m iesresults validate runs/abc1_pkg [--deep-xlsx]   # exit 0 valid, 1 invalid
python -m iesresults info runs/abc1_pkg --quantities
python -m iesresults to-xlsx runs/abc1_pkg [--max-rows N --max-parts K]
python -m ies134 results validate runs/abc1_pkg      # the same through the project CLI
python -m iescore run --case ies134 --abc 1 --out runs/abc1 --results-package --results-xlsx        # opt-in hook
python -m iescore sweep --npz inputs_year.npz --rows 3456:3552 --out runs/day --results-package --results-compress
```

`export` takes every case flag of `python -m iescore run` (profile, topology, control, overrides, `--thermal-solver`).
`validate`, `info` and `to-xlsx` use the standard library only; `vsi` needs numpy.

A package is written into a private sibling directory (`.<name>.partial-*`) and moved into place when it is complete:
a failed export leaves nothing behind. `--overwrite` replaces only a directory that holds a package.json, and it does
so by moving the old package aside first: if that is impossible (a file of it is open in Excel on Windows) the old
package stays intact, nothing is written and the command stops with one line and exit status 2; if the new package
cannot be moved in, the old one is moved back. The published directory gets the permissions of a normal new
directory (umask), so collaborators on a shared server can read it.

The opt-in hooks: `iescore run --results-package` writes the package of the solved point (same timestamp rule and the
same table bytes as `iesresults export` of the same request). `iescore sweep --results-package` writes a full-state
series package of the sweep's rows with `adapters.series.export_npz_series` (it solves the rows a second time with the
sweep's recipe; records.csv and summary.json are unchanged); `--results-quantities` and `--results-compress` keep a long
sweep small.

## Reading a package

```python
from iesresults import read_package
pkg = read_package("runs/abc1_pkg")
vm = pkg.require("results_nodes", "Vm", carrier="electric", time_index=0)   # MissingQuantity if absent
nodes = pkg.topology("nodes"); devices = pkg.topology("devices")
steps = pkg.steps()                                    # time_index, timestamp, axis_value, failed
df = pkg.frame("results_branches")                    # pandas, optional
```

`iesresults/examples/` holds figure scripts that read only a package directory: `plot_bus_voltage.py`,
`plot_heat_temperatures.py` (`--carrier heat|cold`) and `plot_convergence.py` (`--history`: residual versus iteration
from convergence_history). They stop with exit status 3 and a `MISSING QUANTITY` message when the package lacks what
they need (e.g. a declared subset without `Va`, or `--history` on a package exported without `--history`).

## Adapters and what they fill

| adapter | source | fills | cannot fill (declared) |
|---|---|---|---|
| `iescore_result` | any iescore solve: IES134 (abc rows, dataset rows, every topology / control), JSON cases v1/v2, converted S6 benchmarks | every row of `iescore.results.long_rows` bit for bit (at device ports the as-solved value is the `derived` row next to the case input), device set points, CCHP / P2G / derived-control EB outputs, fixed sources, system totals, losses, balances, ranges, convergence with residual norms and the ladder record; opt-in history, VSI rows, reference ratings, PV->PQ events | quantities iescore does not model (compressors, heat pumps, per-node supply temperatures) |
| `series` | series of iescore solves: abc rows 1..4 (2019-02-06 14:00..14:45), rows / timestamps of `inputs_year.npz` (built as `iescore.sweep` builds them; worker pool with bounded memory), parameter ramps (`export_ramp`, scenario axis) | as `iescore_result`, per step; one topology per package (checked); a failed step is recorded, never dropped | as above |
| `sweep_dir` | an `iescore sweep` output directory (`records.csv` + `summary.json`) | **summary**: system slack outputs and ranges, CCHP E/G, convergence (iterations, residual norms, wall time, ladder, pruning), topology rebuilt from the Demo; an empty record cell is a NaN `not_assessed` row | inputs, node and branch states (empty tables with the reason; use `export --npz` or `iescore sweep --results-package`) |
| `legacy_ws` | a legacy Octave MAIN.m workspace (IES134 Demo layout), via `postprocess/ies134post.workspace` + the Demo label files | electric buses / branches / generators / units, gas nodes and pipes (incl. legacy Re, lambda, K, v), heat / cold Ts, Tr, phi (before / after the device outputs), pipe flows (t/h) and the legacy loss formulas, CCHP / P2G outputs, set points, DS / GS1 / HS1_nodal / HS2 / GS2, legacy stopping errors and iterations | heat node power, q, p, pipe end temperatures, physical pipe losses, enthalpy-exact HS1, independent residuals, per-iteration histories (MAIN.m overwrites its error scalars) |
| `s6bench` | S6 benchmark files: heat `hydraulic_solve` with frozen K or Shifrinson friction (synthetic grids, Barry SolUtil), electric `matpower_v2` (WGU PS118) | an iescore case + a profile satisfying its requirements | refused with the reason: WGU gas (carriers ['gas']: compressors, fixed-pressure sources), WGU HS1 (`quality_prescribed_pipe_flows`), WGU HS2 / HS3 and pandapipes delta_2sinks (`quality_prescribed_node_withdrawals`), Barry Liu 2016 (heat friction `not_published`) |
| `barry_liu2016` | cases/benchmarks/barry_liu2016 (Liu et al. 2016, CC BY 4.0) solved by iescore: sincal_heat_only, ipsa_electric_only, islanded_coupled_power_flow (our decomposed outer loop) | everything of iescore_result for the solved networks, Source1..3 units with E / H, coupling-loop iterates in convergence_history (carrier system), coupling_mismatch | the paper's integrated Newton method, the optimal dispatch (refused), pump power, voltage / P / Q limits (not in the paper); friction law declared (Colebrook, assumed rho / nu), not published |
| `ramp_table` | the per-point tables of the VSI studies: methods/ies134_vsi `ramp_points.csv` (one package per group), methods/vsi2019 `fig2.csv` / `fig3.csv` | every mapped column as system / convergence rows on the ramp axis (sigma_min variants incl. the multi-energy J_R terms, voltages, slack outputs, loading, coupling outputs), PV->PQ events | node / branch / device states (empty tables with the reason); an unmapped column is refused |

Element ids of the iescore and legacy adapters are the same N-, E-, G-, H- and C-labels for IES134, so packages of
both engines compare row by row (abc=1: differences at the legacy stopping tolerance, e.g. heat flows within 3e-3
t/h). The branch sets differ by one row: the iescore DEMO and CFG topologies carry the out-of-service line E112
(N37-N35) that legacy workspaces (111 branches) do not have; nodes and devices are the same.

## Validation

`python -m iesresults validate DIR` checks package.json (schema id / version, JSON Schema
`schema/ies_results_package.v1.schema.json` when `jsonschema` is installed), every listed file (sha256, bytes, rows,
Windows-safe path, no unlisted CSV, readable: a truncated shard is a `[read]` error), provenance (package.json run.*
and time.* equal the meta.csv rows), exact headers, the run_id of every row, the time axis (unique ISO timestamps or a
finite parameter per step), allowed codes, canonical value text, NaN / inf only with a flag and flags only on non-finite
values (and only where they apply: zero_flow on branches, pruned / stagnant on heat and cold elements), referential
integrity (element_id and local_id of every row match the topology; branch ends and device ports
are nodes of their carrier), one slack node per gas / heat / cold network, uniqueness of (time_index, carrier,
element_type, element_id, quantity), **completeness of every good step against the declared coverage**, an empty step
table only with a reason, the history table, units and source kinds against `dictionary.csv` (and the catalog unit of
every v1 quantity: units are never converted), and `results.xlsx`
(hash, sheets, declared row counts; `--deep-xlsx` every cell). It streams the tables, so a sharded year-long package
is checked in bounded memory.

## Large series

`export --npz --workers N` solves and formats the rows in N worker processes and keeps at most 2 x N chunks in flight,
so the main process only appends text and its memory does not grow with the series. Measured on a Mac (8 cores,
synthetic dataset of 960 steps, IES134 DEMO, legacy profile, `--compress`): 1 worker 57 s, 4 workers 19 s, 8 workers
15 s; main-process RSS at most 111 MB in every case; the result tables are byte-identical for 1, 4 and 8 workers. A
day is 412,704 long rows (about 38 MB plain, 5.0 MB of gzip shards; validation 2.4 s; 960 steps: 19 s).

On compute-host (16 cores, locked env ai4r-ies-core, the real inputs_year.npz rows 3456:4416 = 10 days from 2019-02-06,
corrected profile, CFG, `--compress`): 1 worker 52 s, 12 workers 8.2 s (117 steps/s), main-process RSS at most
137 MB; the tables of 1 and 12 workers are byte-identical; 4,127,040 long rows, 49 MB.

Estimate for a full year (35,040 steps, all quantities; extrapolated, not run): about 150 M rows, about 1.8 GB with
`--compress` (about 14 GB plain), about 5 min with 12 workers on compute-host (about 10 min with 8 workers on the Mac),
validation about 12 min.
Recommended: `--compress` and a `--quantities` subset for a year; results.xlsx then keeps the first step only
(declared).

## Limits of v1.1

* One topology per package; a series whose topology changes is refused (write one package per topology).
* Per-iteration histories are captured by replaying the engine's own iteration functions inside one solve
  (`iesresults/history.py`, no engine change): exact for the electric Newton and gas Newton iterates and for the
  outer loop of the decoupled heat / cold solver; the optional `unified` heat solver is not observed (declared in
  package.json history). The replay costs about iterations^2 / 2 extra Newton steps (electric, gas): meant for
  convergence studies, not for year-long series.
* `flag_alternate_solution` is the engine's own indicator (heat slack acting as a sink, invalid dispatch HS1 < 0,
  promoted electric slack), not a comparison with a reference solution.
* The multi-energy J_R terms of the 2019 VSI method need finite-difference re-solves; they are in a package only when
  imported from the study's table (`from-ramp-table`), not computed by `--vsi` (which gives sigma_min of J and Jr).
* A round-off difference can flip a structural flag across platforms (IES134 abc1: gas pipe G87 is exactly 0 m3/h on
  macOS and -2.3e-23 on Linux, so its lambda / K are `zero_flow` NaN on one and finite on the other); plots that read
  lambda / K must treat `zero_flow` rows as gaps.
