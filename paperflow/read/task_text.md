# Task: build the parameter table of one paper

You are step 1 of a pipeline that rebuilds an integrated-energy-system case study from a paper. Read the
paper and write every parameter needed to rebuild its case study into `out/paper_params.json`, each with
its provenance. Later steps will use your table to reproduce the paper's method, so a wrong number is
worse than a missing one.

Paper: {citation}

## Files (this directory is all you have)

- `paper/full.md`: the paper converted to markdown by MinerU (tables are HTML, equations LaTeX).
- `paper/pages.md`: the same text in reading order with `<!-- page N -->` markers (N = PDF page), the
  section headings, and the tables as pipe rows (`| 7 | 3 | 8 | 120.5 |`). Merged table cells are repeated
  in every row and column they cover, so each row has one cell per column. Use it for pages, sections and rows.
{images_line}
- `schema/paper_params.v1.schema.json`: the output format. `schema/units.v1.json`: the allowed units.
- `tools/validate.py`: the deterministic checker that will judge your file. Run it and fix every ERROR:
  `python3 tools/validate.py out/paper_params.json --paper-dir paper`

Work only inside this directory. Do not look for other copies of the paper, its data or its code, and do
not use the network.

## Rules

1. Every parameter is a param object `{{"value", "unit", "status", "source", "note"}}`.
   `status` is one of:
   - `extracted`: the value is printed in the paper's text, a table or an equation. `value` is the number
     or text as printed, in the printed unit (a diameter printed as 300 mm stays 300 with unit "mm"). A text
     or id value (a bus name, a slack label, a method) must occur in its quote; a paraphrase is `derived`.
   - `derived`: computed from printed numbers. Give `derivation` (how) and, for a number, an `expression`
     that evaluates to the value (for example `"1/0.85"` or `"150/1000"`). Every number of the expression
     is printed in the quote or is a unit-conversion constant (1000, 1e6, 3600, 60, 100, 273.15, ...). An
     OCR repair is an expression that is just the repaired number: the converter printed a decimal point as a
     comma, colon, middle dot or space (`4,5`, `4:5` or `4 5` for 4.5), or lost a minus sign; the raw token
     must be in the quote.
   - `missing`: the case needs it but the paper's text does not give it. `value` is null; give
     `where_to_find` (for example `{{"kind": "figure", "locator": "Fig. 5"}}` when the value is shown
     only in a figure, `{{"kind": "reference", "locator": "Ref. [12]"}}` or `{{"kind": "thesis", ...}}`),
     and list it in the top-level `missing` array with its path.
   - `candidate`: a plausible value that the paper does not state (typical practice, another document, a
     figure). Allowed only with status `candidate` and a `note` saying where it comes from. Never present a
     guess as extracted.
2. `source` = `{{"kind": "table"|"text"|"equation"|"figure"|"reference", "page": N, "locator": "...", "quote": "..."}}`.
   The quote is a contiguous excerpt copied character for character from `paper/full.md` or
   `paper/pages.md` (you may shorten it at both ends, never edit inside it). Use the shortest span that
   holds the value: one sentence, one equation or one table row, under 400 characters. `page` is the
   `<!-- page N -->` page that holds the quote, and a section locator ("Sec. 4.2") must name the section
   (heading in `paper/pages.md`) that holds it; the checker verifies both. Locators look like
   "Table 2, row 7", "Sec. 4.2 (3)", "Eq. (7) text", "Fig. 5". Citation markers such as "[12]" and the
   numbers of figures, tables, equations and sections never count as the value.
3. Element tables list one row per element with an `id` as printed. For rows taken from a paper table, put
   the source on the row and quote the whole row as it appears in `paper/pages.md` (e.g.
   `"| 7 | 3 | 8 | 120.5 | 80 | 0.25 |"`); the row's fields inherit it. Give `source_table` =
   `{{"locator": "Table 2", "page": N, "columns": {{"id": "No.", "length": "Length (m)", ...}}}}`, mapping each
   field to the header text of its column as printed (or its 1-based column number). The checker compares
   every field with its cell, the row id with the id cell, and the unit with the unit in the header. Set
   `complete: true` only if the rows cover every element of that type in the case; the checker then compares
   the row count with the paper table.
4. Figures: a value that appears only in a figure is `missing` with `where_to_find` kind `figure`. When
   figure images are provided and you read a value from one, it is a `candidate` with source kind `figure`
   and a locator naming the figure; it is reported, never extracted. Do not guess values from captions or
   results.
5. Units come from `schema/units.v1.json` ("1" for dimensionless numbers, `null` for text and
   identifiers). Electric power is `MWe`/`kWe`, thermal power `MWth`/`kWth`; use `MW`/`kW` only when the
   paper does not say which. A field that is an electric power never takes a thermal unit, and vice versa.
6. When the paper contradicts itself (text vs table, unit printed wrongly), record it in `conflicts` with
   both sources and say which value you used and why. The case-study tables and sections override generic
   method sections (model descriptions, illustrative examples) when they disagree; record the conflict.
7. Coverage: set `present: true` for every network (carrier) the case study models, and list the carriers
   in `case.carriers`. For each present network, give each element family below as a table, or state it as
   missing in the top-level `missing` array with the path `networks.<carrier>.tables.<family>` and where to
   find it. Loads may be node fields and sources may be coupling devices connected to the network.
8. Put the case's operating point(s) (what the paper computes: e.g. a power flow at peak load, an optimal
   dispatch, a time series) in `operating_points` with a `kind`, solver settings (method, tolerance, iteration
   limits) in `solver`, and numbers the paper reports as results (for a later reproduction check) in
   `reported_results` with `quantity`, `element`, `operating_point` and, when the paper compares methods,
   `method`.

## Vocabulary (use these names where they fit; otherwise name exactly what the paper defines, in snake_case)

Do not rename a quantity into a vocabulary name that means something else; if the paper distinguishes two
temperatures, keep two names.

- Element tables per carrier (table key: fields):
  - networks.electric: `buses` (`type`, `base_voltage`, `vm_setpoint`, `va_setpoint`, `p`, `q`), `lines`
    (`from_bus`, `to_bus`, `length`, `r`, `x`, `b`, `r_per_length`, `x_per_length`, `rated_power`),
    `transformers` (`from_bus`, `to_bus`, `rated_power`, `rated_voltage_hv`, `rated_voltage_lv`,
    `impedance_pct`, `x_over_r`, `r`, `x`, `tap_ratio`), `loads` (`bus`, `p`, `q`, `power_factor`),
    `generators` (`bus`, `p`, `q`, `vm_setpoint`, `p_min`, `p_max`, `q_min`, `q_max`, `role`).
  - networks.gas: `nodes` (`type`, `pressure`, `gas_load`, `pressure_min`, `pressure_max`), `pipes`
    (`from_node`, `to_node`, `length`, `diameter`, `efficiency`, `roughness`, `friction_factor`,
    `weymouth_constant`), `compressors` (`from_node`, `to_node`, `compression_ratio`, `efficiency`,
    `gas_consumption`, `rated_power`), `sources` (`node`, `supply`, `pressure`, `supply_min`, `supply_max`,
    `role`), `loads` (`node`, `gas_load`).
  - networks.heat and networks.cold: `nodes` (`type`, `heat_load` / `cold_load`, `supply_temperature`,
    `return_temperature`, `pressure`, `pressure_head`), `pipes` (`from_node`, `to_node`, `length`, `diameter`,
    `roughness`, `heat_transfer_coefficient`, `friction_factor`, `resistance_coefficient`), `sources`
    (`node`, `heat_output` / `cold_output`, `supply_temperature`, `pressure_head`, `role`), `loads`
    (`node`, `heat_load` / `cold_load`, `return_temperature`).
- global_parameters: electric `base_power`, `base_voltage`, `frequency`, `slack_bus`, `line_r_per_length`,
  `line_x_per_length`, `line_b_per_length`; gas `base_pressure`, `base_temperature`, `gas_temperature`,
  `gas_constant`, `compressibility`, `specific_gravity`, `calorific_value`, `density`, `friction_model`,
  `slack_node`, `source_nodes`; heat and cold `supply_temperature`, `return_temperature`,
  `ambient_temperature`, `specific_heat`, `density`, `kinematic_viscosity`, `gravity`, `friction_model`,
  `slack_node`, `source_nodes`.
- coupling_devices (CHP units, gas turbines, boilers, heat pumps, chillers, power-to-gas, compressors
  driven by motors, pumps): `{{"id", "type", "connections": {{"bus", "heat_node", "gas_node", "cold_node"}},
  "parameters"}}` with ids as printed and parameters such as `p_electric`, `heat_output`, `cold_output`,
  `gas_input`, `heat_to_power_ratio`, `efficiency`, `electric_efficiency`, `thermal_efficiency`, `cop`,
  `p_min`, `p_max`, `rated_power`, `vm_setpoint`, `va_setpoint`, `cost_a`, `cost_b`, `cost_c`, `role`.
- `role` takes `electric_slack`, `heat_slack`, `gas_slack`, `cold_slack`, `pv`, `pq` or `non_slack`
  (join two with `+`), as the case study assigns it.
- solver.parameters: `method`, `tolerance`, `max_iterations`, `initial_guess`, `damping`,
  `convergence_criterion`.
- reported_results quantity: `iterations`, `p`, `q`, `heat_output`, `cold_output`, `mass_flow`, `flow`,
  `supply_temperature`, `return_temperature`, `vm`, `va`, `pressure`, `cost`, `total_cost`,
  `incremental_cost`, `loss`, `time`; element: `electric.bus[3]`, `heat.pipe[7]`, `gas.node[2]`, a device id
  such as `chp1`, or `system`.

## Finish

When `tools/validate.py` prints `OK` (warnings are allowed but read them), stop and reply with a short
summary: how many values are extracted, derived, candidate and missing, and the most important missing
items.
