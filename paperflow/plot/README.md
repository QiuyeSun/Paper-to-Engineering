# paperflow.plot: step 4, a paper's figures from OUR results

Step 4 of the paper pipeline (read → reproduce → verify on IES134 → **plot**). A paper gives only the **style** of a
figure: chart type, axes, series, units, panel layout and text. The values come only from IES-Results packages
(`iesresults`, S7). No number from a paper (text, table or figure) can enter a plot:

* a **figure spec** (`schema/figspec.v1.schema.json`) carries no numeric data. `validate-spec` rejects data arrays,
  axis limits, tick values and numbers in any text field. Text that is drawn on the figure (titles, axis labels,
  tick labels, legend labels, annotations) may name only element ids of the packages, which `render` confirms
  against the package topology. Integers appear only as structure: page, rows, cols, panel position, step index and
  series index.
* the **templates** draw only what the binder read from packages through `iesresults.reader`. Each value is traced
  in a provenance sidecar.

论文只提供图的样式（图型、坐标轴、系列、单位、子图布局、文字），数值只来自我们自己的 IES-Results 结果包。图形规格里不能有任何数值，校验器会逐个字段检查。作图模板只读结果包，每张图都附有出处文件（provenance），可以追溯到结果文件的哈希。

## Commands

```bash
python -m paperflow.plot validate-spec SPEC.json [--json]                        # 0 valid, 2 invalid
python -m paperflow.plot render SPEC.json --package DIR [--package NAME=DIR ...] --out FIGS \
       [--figure ID ...] [--formats pdf,png,svg] [--prefix P] [--allow-flagged]
python -m paperflow.plot check FIGS/<figure_id>.provenance.json [--package NAME=DIR] [--rerender|--no-rerender]
python -m paperflow.plot list-concepts [--package DIR] [--json]                  # with --package: [present]/[absent]
python -m paperflow.plot.extract rerender EXAMPLE_DIR [--withhold TARGET/FIG=REASON]   # re-draw a committed example
```

Exit statuses:
* 0 success (`check`: PASS, the data and the image are verified);
* 1 `check` FAIL;
* 2 invalid spec, CLI usage, a spec that does not determine the step (a multi-step package with no `steps` chosen),
  or drawn text that names an element the packages do not have;
* 3 **MissingQuantity**: the package lacks a quantity, element, step or package the figure needs, and **nothing is
  written**;
* 4 package problem: unreadable, a file differs from its package.json sha256, a blank or non-finite value without a
  flag, a flagged finite value, or a unit conflict (row or dictionary);
* 5 render error: e.g. a non-positive value on a log axis, a layout that collapses, or CJK text that no installed
  font covers;
* 6 `check` PARTIAL: nothing failed, but something could not be verified. Examples: `--no-rerender`, the tolerant
  image comparison falls between its thresholds, or the data digest after a code change.

`--json` output is ASCII (non-ASCII as `\u` escapes), and the CLI never crashes on a console in a legacy code page.

Example: Liu et al. 2016 (CC BY 4.0) from our own Barry Island solve:

```bash
python -m iesresults.adapters.barry_liu2016 --state islanded_coupled_power_flow --out runs/barry_coupled
python -m iesresults validate runs/barry_coupled
python -m paperflow.plot render paperflow/plot/examples/liu2016_barry/liu2016_barry.figspec.json \
       --package runs/barry_coupled --out figs/liu2016 --figure fig12a --figure fig12c --figure fig12d
python -m paperflow.plot check figs/liu2016/fig12a.provenance.json
```

The example spec's `fig12b` (optimal dispatch) and `fig13` (decomposed against integrated method) exit 3. We have
no dispatch result and no integrated-method package, so these figures are not drawn.

## API

```python
from paperflow.plot import validate_spec, render, check, list_concepts, MissingQuantity
rep = validate_spec(doc)                       # Report: valid, errors [{path, kind, message}], warnings
out = render("spec.json", {"main": "runs/pkg", "integrated": "runs/pkg2"}, "figs/", figure_ids=["fig13"])
rep = check("figs/fig13.provenance.json")      # CheckReport: status PASS / PARTIAL / FAIL, ok, checks [(name, ok, detail)]
```

`render` works all-or-nothing. It binds every selected figure before it draws anything. Each value is read and
checked: every table file read against its sha256 in package.json, every row at row level (a blank or non-finite
value needs a flag, the row's unit is the dictionary's). Every destination is checked before anything moves. Files
go to a private temporary directory and move into place only when every figure and its sidecar are complete, with a
roll-back if a move fails (on Windows a file held open by a viewer is detected before the first move).
`paperflow.plot.bind.bind_figure` returns the bound data without drawing, which is useful for checks and tests.

## Figure spec (figspec v1)

One JSON file per paper: `{"schema": "paperflow-figspec/v1", "paper": {"paper_id", "licence"}, "figures": [...]}`.

| level | fields |
|---|---|
| figure | `figure_id` (identifier), `source` {`page` (1-based page of the PDF), `figure_label`, `caption_quote`}, `chart_type`, `title`, `layout` {`rows`, `cols`, `shared_x`, `shared_y`, `size`: single_column / double_column / square / wide}, `panels`, `notes` |
| panel | `panel_id` (a–zz), `position` {row, col}, `chart_type` (overrides the figure's), `title`, axes `x`, `y`, `y2`, `z` (heatmap colour), `series`, `annotations`, `legend` {show, position}, `grid`, `reference_lines` (identity, zero) |
| axis | `concept`, `unit` (closed list = mapping/units.v1.json), `scale` (linear / log / symlog), `label`, `tick_labels` {element id: text}, `colormap` |
| series | `concept`, `carrier`, `selection`, `steps`, `package` (default main), `reference_package` (parity), `group` (grouped / stacked bars over x `series`), `axis` (y / y2), `transform.sign` (as_stored / negated / magnitude / along_route), `reduce` (none / sum / min / max / mean over elements), `history.stage` (concat / first / last), `legend_label`, `style` {line_style, marker, color, fill, emphasis} (names only, no numbers) |
| selection | `element_type` and exactly one of `ids` (topology ids), `all`, `route` (ordered node ids), `role` (PQ / PV / REF / slack / node), `kind` (bus, line, transformer, pipe, generator, unit, CCHP, ...). Selection uses topology only, never values. |
| steps | `which` (all / first / last / only) or `time_index` [k, ...] (strictly increasing) |
| annotation | `text` and `anchor` {`position`} or {`element`, `series_index`} (placed at that element's plotted point) |

**Rules for numbers.**
* JSON numbers are allowed only in the structural integer fields. A float is never allowed (even `11.0`), and a bool
  is not an integer.
* **Drawn text** (`x-scan: "drawn"`: figure and panel titles, axis labels, tick labels, legend labels, annotation
  text) allows no digit and no numeral, with two exceptions:
  * anchored references with an integer: `Fig. 12(c)`, `Table 4`, `Table II`, `Eq. (29)`, `Sec. 6`, `图 3`.
    Decimals are refused (`Fig. 0.81`, `Sec. 6.2`).
  * element references: `node 22`, `Source 1`, `pipes 6, 24 and 27`, `N19`, `vii`, `节点 22`. Unit and chemical
    symbols (`m3`, `CO2`, `s⁻¹`, `P2G`) are allowed too.
  `render` (and the extractor's checker) confirm every element reference against the package topology:
  `Source 1` must be an element `Source1` (or `1`, or `S1`), and `pipe 500` with no pipe 500 exits 2. Bare number
  words (`two`, `eighty-one`), Chinese numerals (`七十`; a numeral inside a word such as `一次网` or `三联供` is
  allowed) and Roman numerals that are not element ids are refused.
* **Free text** (`x-scan: true`: caption quote, figure label, notes) is never drawn. Structural references after
  any keyword are removed there (`Sec. 6.2`, `33-bus`, `case 2`), and so are identifiers with at most three digits.
* In both kinds of text, these are numeric data, after Unicode NFKC normalisation:
  * any digit that remains;
  * a number, Roman numeral, number word or Chinese numeral followed by a unit token (`load 120 %`,
    `unit 85 MW`, `XII MW`, `eighty-one MW`, `七十 度`). Such a number is never treated as a reference;
  * numeral characters that NFKC does not turn into digits (`Ⅷ`, checked before normalisation; `❽`, `½`);
  * spelled-out decimals and percentages (`twelve point six`, `十二点六`, `百分之五`).
* Write a redacted number in a caption quote as `[n]`.
* Identifiers (`figure_id`, `series_id`, package names, `paper_id`) have at most one digit run of at most 4 digits
  per underscore-separated part.
* Element ids may hold digits (`1`, `N19`, `ix`). They must exist in the package topology at render time.

Errors carry a JSON path and a kind: `schema`, `numeric_data`, `semantic` or `sign_convention`.

**Chart types and x axes.**

| chart type | x axis | notes |
|---|---|---|
| line / step | time, time_index, scenario_parameter, element, route_position, iteration, or a quantity | one line per element when the series selects several elements over steps |
| bar | the same axes as grouped_bar | one series |
| grouped_bar / stacked_bar | time-like, element, route_position or series | every series must cover the same categories; over x `series` every series names a `group`: series of one group share a category, side by side or stacked (Liu Fig. 12(a): Source 1–3 stacked in one column). A label repeated across groups must keep one style; labels within a group are unique |
| scatter | a quantity concept | points are paired by element and step |
| parity | — | same concept from `package` (y) and `reference_package` (x), identity line. Steps are joined on the timestamp when it is unique in both packages, else on the parameter value of two ramps over the same axis, else on time_index; a repeated key exits 2 |
| heatmap | a time-like axis | rows are elements; needs `z` |
| box | series or a time-like axis | |
| network_profile | route_position or element | node series sit at the nodes; branch series sit between them |

Line-type charts over x `element` draw markers only: they never join unrelated elements with a line.

**Shared axes.** `layout.shared_x` needs one x concept in every panel, and on a category axis identical categories
(the same selection, route, steps, package and tick labels). `shared_y` needs the same y unit and scale, and no
heatmap. The validator checks this, and the binder checks the bound categories again.

**Sign transforms.** `negated` and `magnitude` on a concept with a declared sign convention (`sign` or `refused` in
the mapping, e.g. `pipe_cooling_loss`, `mass_flow`) need an explicit `legend_label` and axis label. On other concepts
the default label says `(negated)` or `(magnitude)`.
| convergence | iteration | log y by default |

## Concepts → IES-Results (mapping/concepts.v1.json, version 1.2.0)

`python -m paperflow.plot list-concepts` prints all 70 concepts. They fall into these groups:

* electric: voltage_magnitude, voltage_angle, bus_active/reactive_generation, bus_active_load (as solved),
  bus_active_load_input, bus_reactive_load, branch_active_power_from/to, branch_reactive_power_from,
  branch_active_loss, branch_apparent_power, generator_active/reactive_power, electric_slack_power (+ reactive),
  electric_loss_total, voltage_min/max, electric_load_total, electric_generation_total, jacobian_smin,
  reduced_jacobian_smin, jacobian_condition
* gas: gas_pressure (nodal, gauge), gas_node_load, gas_node_supply, gas_pipe_flow, gas_slack_supply,
  gas_pressure_min/max
* heat and cold: supply_temperature, return_temperature, heat_node_pressure, node_heat_power,
  node_mass_withdrawal, node_net_demand, mass_flow (kg/s, else t/h), pipe_heat_loss (+ _supply, _return; heat only),
  pipe_cooling_loss (cold only), pipe_supply/return_end_temperature, pipe_reynolds, pipe_friction_factor,
  heat_slack_power, cold_slack_power, heat_fixed_sources, network_heat_loss (heat), network_cooling_loss (cold),
  thermal_load_total, thermal_source_total, supply/return_temperature_min/max, reversed_pipe_count
* devices: device_electric_power, device_heat_power, device_gas_flow, device_cold_power, unit_power
* convergence per step: iterations, final_residual, solve_wall_time
* per iteration (convergence_history): residual_per_iteration, update_per_iteration, electric_slack_iterate,
  heat_slack_iterate

Each concept maps, per carrier, to ordered alternatives. An alternative is one quantity or a declared `sum`. Its
sign is −1 only to apply a sign convention. `resolve` decides how alternatives are used:
* `first_complete`: one alternative must cover the whole selection.
* `per_element`: each element takes the first alternative that has it. At device ports this is the as-solved row,
  elsewhere the case input.

Every term names a phrase that must occur in the iesresults dictionary description of its quantity. The source is
the core catalog, or the `EXTRA_DICTIONARY` of the adapter the term names. `check_against_dictionary()` (tested)
checks the phrase and the unit, so the mapping cannot drift from the meaning or the sign of the stored values.

**Cold-network losses.** In a cold network `heat_loss_*` is the heat flow from water to ambient, so a positive value
is cooling gained. The heat-loss concepts are therefore **refused** on carrier cold, as a `sign_convention` error.
`pipe_cooling_loss` = −(heat_loss_supply + heat_loss_return), and `network_cooling_loss` = system
`cooling_loss_total`. Both are positive when cooling is lost.

Units convert only through mapping/units.v1.json (`value * factor + offset`, for example t/h → kg/s = 1/3.6 and
degC → K = +273.15). Any other pair is refused. A term marked `"difference": true` is a temperature difference or
change (unit K, such as the per-iteration update `dT_inf`). It converts to degC with the factor only, without the
offset, and every term in K must carry the mark (version 1.1.0).

## Templates and style

matplotlib Agg with the object API and no pyplot. All templates are in `templates.py`, and the house style is in
`style.py`:
* grayscale cycles of colour, line style, marker and hatch;
* DejaVu Sans 8 pt (bundled with matplotlib);
* constrained layout; a layout that collapses is a render error (exit 5);
* sizes single_column 3.5 in and square 3.5 in per panel column, double_column and wide 7.16 in for two columns,
  each scaled up when the layout has more columns; 2.6 in per row;
* grid lines below the data (`axes.axisbelow`);
* category axes label at most 25 categories, and at most one per 0.15 in; every category keeps a minor tick;
* a legend placed inside the axes that covers drawn data moves to `best`, then outside (right, or below when it is
  wide). An outside legend is padded past the secondary axis or the x tick labels. Each move is a render note;
* default labels show units as `°C`, `m³/h` and similar; long axis labels break into two lines;
* series of one panel with identical values give a render note ("one line hides the other").

**Reproducible bytes.** rcParams are reset to the defaults, then the fixed house style is applied, so a user's
matplotlibrc or rcParams never leak in. SVG text is drawn as paths with a fixed hash salt. The saver removes PDF
CreationDate, Producer and Creator, SVG Date and Creator, and PNG Software. The same spec, package, code and
matplotlib version give the same bytes, independent of time zone and `SOURCE_DATE_EPOCH` (tested across
processes).

Another matplotlib version, or a code change, can change the bytes. `check` then compares the stored PNG with a
re-render tolerantly, axes area by axes area: each area of the re-render is resampled onto the recorded one and both
are blurred. The largest 16-pixel block difference decides: at most 0.10 is a pass, above 0.20 a fail, and in
between the image is not verified (PARTIAL). On the nine example figures, Mac (matplotlib 3.9.4) against compute-host
(3.10.9) gave at most 0.056. Eight renders of changed data gave at least 0.22: a missing marker, bar segment or
series, a series from another step, or signs not along the route. A small change of a single value can stay below
the threshold. The table hashes and the data digest verify the values; this comparison only checks that the image
shows them.

A label with CJK characters adds, as a fallback, the first installed font whose character map covers every CJK
character of the figure (preferred names first, then any font). Its name, file and sha256 are recorded, and the
bytes then also depend on that file. If no font covers them, that is a render error, never boxes.

## Provenance sidecar (`<figure_id>.provenance.json`)

The sidecar records:
* the embedded figure spec and its sha256, and the spec file's path (relative to the sidecar) and sha256;
* per package: path (POSIX, relative to the sidecar's directory, so a moved example still checks), package.json
  sha256, run_id, schema version, adapter, and the sha256, bytes and rows of **every table file read** (topology,
  meta and dictionary included);
* every query (package, table, carrier, element type, quantity, unit, elements, steps, rows, concept, alternative,
  term);
* the mapping and units versions with their sha256;
* a sha256 digest of the plotted data with its version (`data_digest_version`), and the skipped or gap points with
  their flags;
* render notes (moved legends, series with identical values) and the PNG's axes boxes;
* the output files' sha256;
* the code version: paperflow.plot version, sha256 over its source files (the agent harness `extract.py` excluded),
  and the git commit with a dirty flag;
* the environment: python, matplotlib, numpy, and the CJK font name, file and sha256.

`check` re-verifies each of these:
* the spec hash and spec validity;
* the mapping version. A different mapping is "not verified"; the re-bound queries and data decide;
* every table hash and the run_id. package.json is informational when the run_id and every table file read match,
  because a regenerated package differs only in volatile fields such as created_utc and wall times;
* the queries and the data digest, re-bound from the packages. After a code or digest-version change a different
  digest is "not verified", not "data changed";
* the output hashes;
* the image: a byte-identical re-render when the code, matplotlib and CJK font match, else the tolerant comparison;
  `--no-rerender` skips it (PARTIAL).

## Missing data is an error, never a partial plot

A figure raises `MissingQuantity` before drawing when any of these holds:
* a quantity is absent;
* an element id is not in the topology;
* a route step is not a branch;
* a package name was not given;
* a step does not exist or failed;
* a concept has no rows for part of the selection;
* there is no history;
* there is no parameter axis.

Values flagged undefined (stagnant, pruned, not_converged, ...) also raise. `--allow-flagged` draws them as gaps
instead and records them. Per-iteration values flagged `not_applicable`, such as a residual at iteration 0, are
skipped and recorded. A blank or non-finite value **without** a flag is an invalid package (exit 4), never a gap.

## Barry Island results (iesresults/adapters/barry_liu2016.py)

`python -m iesresults.adapters.barry_liu2016 --state STATE --out DIR [--friction colebrook|swamee_jain|shifrinson]`
solves the S6 case file `cases/benchmarks/barry_liu2016/barry_liu2016_paper.json` with iescore. STATE is one of:
* `sincal_heat_only`
* `ipsa_electric_only`
* `islanded_coupled_power_flow`: our decomposed outer loop of Phi1 = c_m1 P1, P2 = P_con2 − Phi2 / Z2 and
  Phi3 = c_m3 P3, with its iterates in convergence_history.

`optimal_dispatch` is refused.

The paper does not publish its friction law. The adapter declares one (default Colebrook with the case file's
assumed rho and nu) and records it in run.barry.friction, so it is part of the run_id. Loop flows and route
temperatures depend on that choice.

## S9 packages (adapter `s9-repro`): Liu Fig. 13

`paperflow.repro.export` (S9) writes IES-Results packages of an evaluated reimplementation of a paper's method. Their
per-iteration history (carrier `system`) uses the S9 dictionary: `extra_dictionary()` of
`paperflow.repro.export.export`, registered in `ADAPTER_DICTIONARIES`. A registered module may give its dictionary as
the attribute `EXTRA_DICTIONARY` or as the function `extra_dictionary()`. Mapping 1.2.0 adds two alternatives of
`residual_per_iteration` on carrier `system`:

* `max_power_mismatch_MW` (MW): the largest trusted power mismatch at each Newton iterate of an integrated
  (formulation) package;
* `coupling_mismatch` (MW): the trusted outer-map residual max |x_k − G(x_k)| at each outer iterate of a decomposed
  (coordinator) package.

The Barry adapter also writes a `coupling_mismatch`, with another meaning. A term that names an adapter therefore binds
a package only when the package's own dictionary table describes the quantity with the term's phrase:
* a Barry package binds the Barry term;
* an S9 integrated package binds `max_power_mismatch_MW`, although it also holds `coupling_mismatch`;
* an S9 decomposed package binds the S9 `coupling_mismatch`.

Each query in the sidecar records the alternative it used, and `list-concepts --package` marks presence the same way.
In a tree without `paperflow/repro`, `check_against_dictionary()` skips the S9 terms and lists them in `skipped`.
Binding still works there, from the package's own dictionary.

```bash
# packages: the golden Liu candidate through python -m paperflow.repro build ... export
# (the steps of paperflow/repro/tests/test_repro_cli.py test_mock_end_to_end_build_to_report)
python -m paperflow.plot render paperflow/plot/examples/liu2016_barry/specs/s9_repro.figspec.json \
       --package RUN/result/packages/main --package integrated=RUN/result/packages/integrated \
       --out figs/s9 --figure fig13
```

The example target `s9_repro` (targets.json, index.json, figures/s9_repro/) holds Fig. 13 drawn this way from our S9
reference run. index.json records the S9 run and the packages' sha256. The spec keeps the article's single panel,
linear axes, axis texts and legend position. Two things differ from the article:
* the decomposed series is the outer coupling loop, because the S9 decomposed package records no inner heat or
  electricity mismatches;
* the inset is omitted.

The title names the source of the values. A Codex candidate run is drawn from its own packages, with a title naming
that run. With the Barry adapter package alone, `fig13` of `liu2016_barry.figspec.json` still exits 3, because there is
no integrated package.

## What a figure-spec extractor (FIGSPEC-PILOT) must produce

* One file per paper in this schema. Use concepts from `list-concepts`, and the carrier where a concept has several.
* Select elements by topology ids or labels. They must be ids of the package the figure will be drawn from: IES134
  N-, E-, G-, H- and C-labels; Barry heat nodes and pipes `1`..`32`, buses `i`..`ix`, units `Source1`..`Source3`.
* Use `steps.which` for multi-step packages.
* Put no numbers in text. Quote captions verbatim with numbers redacted as `[n]`. Drawn text may name only elements
  of the target (`Source 1` is refused on IES134, which has no Source1).
* Use `package` names for series that need another run (a second method, a dispatch).
* Validate with `python -m paperflow.plot validate-spec` (exit 0).
* The quote check against the MinerU text is the extractor's own job, as in paperflow.read.
* Transcriptions and specs of non-open papers stay in the private literature pack. Only CC BY papers may have
  specs in the repository, with a NOTICE (as `examples/liu2016_barry/`).

## Figure specs written by an agent (extract.py)

```bash
python -m paperflow.plot.extract index    --paper ID [--json]                     # the paper's figure index (no agent)
python -m paperflow.plot.extract run      --paper ID --targets TARGETS.json      # sandbox, agent, checks, audit
python -m paperflow.plot.extract check    RUN_DIR                                 # re-check against the pristine inputs
python -m paperflow.plot.extract render   RUN_DIR --targets TARGETS.json --out DIR
python -m paperflow.plot.extract rerender EXAMPLE_DIR [--withhold TARGET/FIG=REASON]
```

* **Sandbox.** The agent works in `<run>/work/`. It sees the figure images, the captions, the paragraphs that mention
  each figure, one target file per target (package names, steps, concepts present, element coverage, topology ids;
  no values, no paths), the concept list, the schema and a checker (`tools/check_figspec.py`, the same code as the
  harness). The pristine inputs, logs and results are denied to it.
* **Checks** (`check_outputs`):
  * the validator;
  * label, 1-based page and caption quote (`[n]`) against the figure index;
  * topology ids and routes, element coverage and steps;
  * declared gaps;
  * the inventory covers every figure exactly once;
  * no number in inventory text;
  * element references in drawn text are elements of the target.
* **Audit.** `view_image` is accepted only for paths inside the sandbox.
* **Examples.** `examples/<paper>/{specs,figures,index.json,inventory.json,targets.json}` come from `render`.
  * `index.json` records each figure's status: rendered, withheld (drawable but not shipped, with the reason),
    not_reproducible (MissingQuantity) or failed. It also records the check status and any edits made after review.
  * `rerender` re-draws an example from its committed specs with the current code. Place the packages at
    `pkgs/<dir>` next to `index.json` first.

