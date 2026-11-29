# paperflow.read: step 1, read a paper into a parameter table

Input: one paper as MinerU output (`full.md`, `content_list.json`, optional `images/`).
Output: `paper_params.json` (schema `ai4r-paper-params/v1`). Every parameter in it records its value, unit,
status and where it is in the paper.

The step works the same way for every agent. A deterministic program checks the table and a second
deterministic program scores it, so no AI grades its own work.

```bash
python -m paperflow.read run --short-id liu2016_barry --repeat 2 --reference barry_liu2016   # build + Codex + validate + score
python -m paperflow.read build --short-id liu2016_barry           # sandbox only (prints its directory)
python -m paperflow.read validate <extraction.json> --paper-dir <run>/paper
python -m paperflow.read score <extraction.json> --reference barry_liu2016      # or a benchmark id / JSON
python -m paperflow.read audit <codex rollout.jsonl> --workdir <run>/work
python -m paperflow.read probe --short-id liu2016_barry           # codex sandbox confinement probe only
```

## Files

| File | Role |
|---|---|
| `schema/paper_params.v1.schema.json` | Output format, described below |
| `schema/units.v1.json` | Allowed units, their aliases and conversion factors |
| `task_text.md`, `task_text.sha256` | Instructions the agent receives as `TASK.md` (frozen). Examples are generic, with no values from any pilot paper |
| `mineru.py` | MinerU output to the sandbox's `paper/full.md` (copied verbatim) and `paper/pages.md` (paginated; tables as the expanded grid of merged cells) |
| `task.py` | Builds the sandbox and checks it for leaks |
| `run.py` | Runs one agent session through `providers.adapters`, then validates, audits and writes a run record |
| `validate.py` | Deterministic validator. Uses only the standard library, so the sandbox carries a copy as `tools/validate.py` |
| `score.py`, `references.py` | Scorer, and the adapters that read the curated reference data |
| `audit.py` | Audits the Codex rollout and runs the `codex sandbox` probe |
| `code.sha256` | Frozen hashes of `validate.py`, `score.py` and `references.py` |
| `tests/fixtures/liu2016_excerpt/`, `tests/fixtures/zhu2021_excerpt/` | Verbatim MinerU excerpts of the two CC BY case-study papers, for validator regression tests (attribution in their `NOTICE.txt`) |

## The parameter table

The table has these top-level parts:

- `paper`: the paper's bibliographic record.
- `networks.{electric,gas,heat,cold}`: each holds `present`, `global_parameters` and element `tables`. A table
  has `rows`, a `source_table` naming the paper table (with `columns`: field -> column header or number) and a
  `complete` flag.
- `coupling_devices`: each device has `connections` and `parameters`.
- `operating_points`, `solver`, `reported_results`.
- `missing`: values the paper does not give, each with where it could be found.
- `conflicts`: places where the paper contradicts itself, with the resolution used.

Every value is a param:

```json
{"value": 120.5, "unit": "m", "status": "extracted",
 "source": {"kind": "table", "page": 2, "locator": "Table 1, row 1", "quote": "| 1 | 1 | 2 | 120.5 | 150 |"},
 "note": null}
```

`status` takes one of four values:

- `extracted`: printed in the paper's text, a table or an equation, in the printed unit.
- `derived`: computed from printed values, for example a unit conversion, `1/0.85` or an OCR repair. A derived
  param carries a `derivation` and, for a number, an `expression` on printed numbers (checked).
- `missing`: the value is null and `where_to_find` says where it could be found (figure, reference, thesis, and so on).
- `candidate`: a plausible value the paper does not state (typical practice, another document, a figure), with a
  note explaining it. A candidate never counts as an extracted value.

A table row's fields inherit the source of the row.

## Sandbox

`task.build_task` creates `~/.cache/ai4r/paperflow/runs/<run_id>/`, or a path under `$AI4R_PAPERFLOW_ROOT`. It
refuses any location inside the repository. The run directory holds:

- `work/`: the agent's workdir. It contains `TASK.md`, `paper/full.md`, `paper/pages.md`, `schema/`,
  `tools/validate.py` and an empty `out/`.
- `paper/`: a pristine copy of the paper files. The harness validates against this copy.
- `logs/` and `result/`.

After building, the leak check confirms that no file in `work/` equals any file under `cases/benchmarks/`, and
that no text file contains a benchmark marker. The markers are a fixed list plus, from every benchmark file, its
distinctive file and directory names and the case, format, trap and gate ids it declares. The sandbox probe tries
to read every benchmark file, and the rollout audit searches for the same markers. The curated reference is read only by `references.py`, and only
after the session has ended.

Codex runs with the read allow-list profile of `providers.adapters.CodexBackend`:

- Readable: `:minimal`, `work/` (also writable) and the tool installations `/opt/homebrew`, `/usr/local` and the
  Command Line Tools.
- Denied: `logs/`, `result/` and `paper/` of the run.
- Commands have no network. `PATH` is `/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`, the user
  config is ignored and the provider-side web tool is disabled (`web_search="disabled"`).

### What confines the agent on macOS (codex-cli 0.164.0-alpha.10, seatbelt), as checked on 2026-10-29

| Path | Confined? | Evidence |
|---|---|---|
| Shell commands (`exec_command`) | Yes. The 30-check probe passed: the benchmark JSON, the repository, the project root, the main checkout, the literature pack, `~/Zotero`, the home directory, the sibling runs, `~/.codex/sessions`, `~/.codex/auth.json`, `~/.claude`, the run's `logs/` and pristine paper are all unreadable. Writes to `logs/`, `/tmp`, `/private/var/tmp` and home are denied. The workdir is writable, python3 runs and `curl` fails | [R] `python -m paperflow.read probe`; the probe result is in each run's `result/run_record.json` |
| `view_image` (run by the Codex process) | Yes. An image under the repository returned `Operation not permitted (os error 1)` | [R] confinement self-test, `liu2016_barry_confine_*` |
| `web__run` (provider-side web search) | **No.** It answered a search although commands had no network | [R] same self-test. Now off by default (`web_search="disabled"`); verified with `liu2016_barry_confine_hardened_*` |
| `exec_command` with `sandbox_permissions: require_escalated` | Not exercised. With `approval_policy=never`, the model refused to request escalation | [R] self-test reply. The claim that Codex itself rejects the request is [S] |
| Context injected by the Codex process | **Not confined.** `--ignore-user-config` still loads `~/.codex/AGENTS.md`, the skills list, the recommended-plugins list and the permission instructions into the model context. These contain no benchmark data: the rollout audit found no markers | [R] `result/audit.json` `context_blocks` |
| Collaboration tools (`spawn_agent`, ...) | Still offered (`features.multi_agent=false` did not remove them). Sub-agents presumably inherit the profile | [S] |
| Sandbox inputs (`work/paper`) | Writable by the agent. Tampering is detected by the hash comparison and is harmless, because validation uses the pristine copy | [R] test `test_tampered_sandbox_paper_does_not_help` |

## Validator (`validate.py`)

The validator is the acceptance gate for a paper that has no curated reference, so an empty, lazy or invented table
must fail it. Exit code 0 means no errors. It checks (E = error, W = warning):

- Schema: the JSON schema, with a built-in subset validator.
- Quotes: E every extracted or derived value from a table, the text or an equation has a quote that occurs in
  `full.md` or `pages.md` (normalised: NFKC, HTML table cells as `|`, markdown escapes, dashes, whitespace; levels
  exact, loose, latex). E the cited page (`<!-- page N -->`) and a cited section ("Sec. 6.1.2", the headings of
  `pages.md`) contain the quote. W quotes over 400 characters, with the shortest sentence or row that holds the
  value. The report gives quote-length statistics (n, min, median, p90, max, over 400).
- Numbers: E an extracted number occurs in its quote. Citation markers (`[45]`, `[ 4 8 , 4 9 ]`), the numbers of
  figures, tables, equations and sections (`Fig. 10`, `Eq. (29)`, `\tag{29}`) and single digits of a spaced LaTeX
  number never count.
- Table rows: E a value of an element-table row must equal the cell in the column its field maps to. Columns come
  from `source_table.columns` (header text or 1-based number) or, when unambiguous, from the header text and the
  field vocabulary. The table is the expanded grid of `pages.md`, where merged cells (rowspan/colspan) are repeated.
  E the row id equals the id cell exactly (canonical ids: `1` is not `11`), E the unit agrees with the unit printed
  in the column header (the longest unit suffix: `Load/kg/s` prints kg/s; an extracted value keeps the printed
  unit, a converted one is derived), and E the mapped column's header does not name another field (`End node` for
  `from_node`). E a quote that is a row of a paper table is a table source whatever kind it declares
  (`table_row_declared_as_text`): every check above applies to it. A quote that starts or ends at a cell boundary
  (`| 2 | 7.5 | 300 |`) matches whole cells only, so a printed row is never ambiguous with a longer id.
- Lists: E a quote that gives one field for several elements (the same quote cited by the same field of two or
  more elements, e.g. `P_2 = 1.5 MW, P_4 = 0.7 MW`, a header `Plant 1 (PV bus) | Plant 2 (slack bus)`) must name the
  element and give it this value: the text after its label, before it when values come first, or the same position
  in a parallel list (`Plant 1, Plant 2 and Plant 3 ...: 11.5 + 9.2 + 7.0`, `respectively`). One value for all
  without labels (`every load: p.f. = 0.95`) passes. E a device connection or a slack node/bus taken from a quote
  that names several node/bus ids must be the id named next to that device (or to `slack`/`grid`).
- Derived values: E a numeric derived value has an `expression` that evaluates to it, whatever its source kind.
  Every operand is printed in the quote (or cell) or is a listed conversion constant (1000, 1e6, 3600, 60, 100,
  273.15, ...), at least one operand comes from the quote, a constant is only a scale factor (added or subtracted
  only 273.15 and 1: `80-20` with 20 not printed is an error), and a bare literal must be printed in the quote or be
  an OCR repair of a printed token (decimal point printed as a comma, colon, middle dot or space outside math; a
  lost minus sign). A bare literal from another document (`kind: reference`) is a candidate. OCR repairs are listed
  in `ocr_fixes`.
- Strings: E an extracted string or id (bus names, slack labels, methods) occurs in its quote or cell. E a
  vocabulary field that is a number holds a number or is missing, never text.
- Units: E units come from `units.v1.json`. E a field that is an electric power (`p`, `p_electric`, ...) never
  takes a thermal unit and vice versa, and an extracted power unit must agree with the one printed next to the
  value. E another unit of the same dimension printed right after the value (`5 kV` given as V). E magnitudes must
  be plausible per field (a heat pipe of 257 km, a 0.4 m roughness, a 300 m diameter).
- Figures: E a figure-sourced value names a figure in its locator and is a `candidate`. It is listed in
  `figure_values` and never counts as extracted; so is a candidate of any declared kind whose locator names a
  figure. E a candidate's quote occurs in the paper.
- Tables: E duplicate row ids; row counts against the paper table, `expected_rows` and an extracted `count`.
- Topology: E node and bus ids used by connections, slack and source lists or element fields exist in the
  network's element tables when those are complete. W a source or slack node of a heat or cold network that is
  not a root of the pipe table (the text and the table disagree: record a conflict).
- Coverage: E at least one network is present and at least one value is extracted or derived. Every present
  network accounts for each of its element families (electric bus, line, load, generator; gas node, pipe, load,
  source; heat/cold node, pipe, load, source) with a table, an equivalent (loads as node fields, sources as coupling
  devices, nodes as branch end points) or an explicit `missing` entry `networks.<carrier>.tables.<family>`.
- Status: missing values carry `where_to_find`, candidates carry a note, nothing taken from another document is
  extracted, and the `missing` list agrees with the in-place missing params. E a value marked missing that is
  printed after all (`missing_but_printed`): its cell in the table row its element quotes is a number, or a list
  quote its element cites gives it a number in a unit of the field's dimension.

## Canonical key grammar (scorer and references)

Both the extraction and every reference are mapped to canonical keys. The five core forms are fixed, because the
curated references are written in them:

| Form | Example |
|---|---|
| `<carrier>.<global_field>` | `heat.supply_temperature`, `gas.compressibility` |
| `<carrier>.<family>[<id>].<field>` | `heat.pipe[7].length`, `electric.load[3].p`, `gas.compressor[1].compression_ratio` |
| `coupling[<device_id>].<field>` | `coupling[source2].z_ratio`, `coupling[chp1].bus`, `coupling[p2g1].efficiency` |
| `operating_point[<op_id>].<field>` | `operating_point[peak].total_heat_load` |
| `result[<state>].<carrier>.<family>[<id>].<quantity>` | `result[power_flow].heat.source[source1].heat_output` |

- carrier: `electric`, `gas`, `heat` or `cold`.
- families: electric `bus`, `line`, `transformer`, `generator`, `load`; gas `node`, `pipe`, `compressor`,
  `source`, `load`; heat and cold `node`, `pipe`, `source`, `load`.
- ids as printed: numeric ids as integers (`01` is `1`), roman numerals converted (`ix` is `9`), device ids
  lower-case without spaces or separators (`source2`, `chp1`, `p2g1`, `compressor1`). A line without a printed id
  may be keyed by its sorted end buses (`2-3`), an unnamed transformer by rank (`#1`).
- fields and quantities: snake_case; states and operating-point ids: lower-case snake_case.
- Accepted extensions (not core forms): `solver.<field>`, and for results of no element
  `result[<state>].system.<quantity>`, `result[<state>].solver.<quantity>` and
  `result[<state>].<carrier>.<quantity>` (iteration counts, solve time, total cost, a network-wide maximum).

`score.parse_key(key)` parses a key and rejects an unknown form or family, or an id that is not canonical;
`score.normalize_key` writes the canonical form. `tests/test_paperflow_read_keys.py` covers the grammar.

## References (`references.py`)

- `load("barry_liu2016")`: the adapter over `cases/benchmarks/barry_liu2016/barry_liu2016_paper.json`.
- `load("<benchmark id>")` or `load("<paper short_id>")`: any `cases/benchmarks/<id>/paperflow_reference.json`.
- `load("/path/ref.json")`: a reference file.

A `paperflow_reference.json` holds `items` `[{key, value, unit, kind: table|text|equation|figure|not_in_paper,
stratum, anchor: {page, locator, quote}}]`, `reported_results` `[{key, value, unit, state, method?}]`, and
optionally `states` `{state: {kind, case, method, description, keywords}}` (a state is a case solved by one
method, null = the paper's own), `aliases` and `complete_families`. An item may be `scoring: unscorable` with a
`scoring_note` (reported, never counted: a value no extraction can produce under the validator, a formula as text). A key that does not parse is an error; a
non-canonical id is normalised and reported (`key_normalized`).

The Barry adapter yields 279 items (196 table, 33 text, 14 equation, 32 figure only, 4 not in the paper). It adds
the Table 3 roles (Source 1 electric slack, Source 2 heat slack, Source 3 non-slack), the source node list of
Table 4 (1, 31, 32; Sec. 6.1.2 prints 1, 11, 31), Source 1's voltage angle and Source 2's zero heat output in full
condensing mode. Powers carry MWe or MWth. It lists 24 reported results (15 in the text).

## Scorer (`score.py`)

The scorer reports precision and recall per stratum: `table_cells`, `text_scalars`, `equations`, `topology_roles`
(slack roles, source-to-node and source-to-bus connections, slack nodes and buses, node lists) and
`reported_results`. Figure-only and not-in-paper items are counted apart.

- Units are converted. Power is split into `electric_power` (MWe) and `thermal_power` (MWth); the generic MW
  converts to both, MWe never to MWth.
- Ids are compared by canonical id, roles by their slack carriers (`electricity slack busbar` equals
  `electric_slack`; `PV`, `PQ` and `non_slack` are all non-slack), lists as sets.
- Reported results, state first: the extraction's operating points are mapped one-to-one onto the reference's
  cases (op id, distinctive words of id, kind and description, kind; `op_map`), a result's state is its op's case
  solved by its method (`Ref. [19]` picks the state whose method cites 19), and it can match only a reference
  result of that state, quantity and element; the value is compared after that, so a state mismatch is FN or
  wrong, never TP. Qualified quantities keep their whole name (`iteration_reduction` is not `iterations`), and a
  count (`1`) never converts to `%`. A value that matches only by number is listed as `value_only_match`.
- A reference key whose field has no name in the task vocabulary and that the extraction does not use is
  `unscorable` (listed, never FN or flagged); with the same name it is scored. A device or element the paper names
  once without an id (`CHP`, `compressor`) stands for the reference's only one (`single_element_aliases`); within a
  load, return temperature and outlet temperature are one field.
- A canonical key that receives two different values is listed in `conflicting_values`.
- The lenient alias `return_temperature` for the load outlet temperature is flagged in `lenient_alias_flags` and
  never counted as TP.
- Gate (hard failures, exit code 3): any fabricated value (a not-in-paper item extracted), any conflicting
  canonical key, any wrong topology or role item (figure-only items included), and any stratum with text-available
  reference items but no TP (an empty or all-missing extraction fails). `score.json` names the reference file
  (`reference_path`, `reference_sha256`).

## Frozen task and run records

`task_text.md` is frozen: `task_text.sha256` pins it, `tests/test_paperflow_read_freeze.py` pins that hash, and
`build_task` refuses to build when the text differs. A change needs a new freeze and a new pilot. `code.sha256`
pins `validate.py`, `score.py` and `references.py` (the same test checks it); a change to them needs a new freeze,
and runs scored before it are re-scored. Every `run_record.json` records `task_text_sha256`, `validator_sha256`,
`scorer_sha256`, `code_frozen` and, under `code`, the references, renderer, schema and units hashes, the frozen
hashes and the renderer version; with `--reference` it also names the reference (`reference`: name, path, sha256).

`run --repeat N` resolves `--model auto` once for the batch, not per session. This runner opts in to
`providers.adapters`' transient retry (`transient_retries` 3): a provider error event ("Selected model is at
capacity", 429 without a usage-limit message, 5xx, provider timeouts) restarts the session with backoff within its
time budget. Each attempt's rollout is audited.

## Changing the agent

`run.run_extraction(build, backend_name, model, effort, provider)` calls only
`providers.adapters.get_backend(...).run(AgentTask)`. `--model auto` with Codex takes the first model in
`providers.yaml` `openai.codex_candidates` that answers (`providers.probe.pick_codex_model`). Another backend
(opencode or Claude Code pointed at DeepSeek, Kimi, Qwen or GLM, or an HTTP backend) leaves the task, the
validator and the scorer unchanged. Only Codex has the enumerable read allow-list, so a pilot that needs the
read-scope guarantee has to keep Codex.
