"""IES-Results v1: the format constants (tables, columns, allowed codes, encoding, limits).

A result package is a directory:

  package.json            schema id + version, run meta, the file list with sha256 / bytes / row counts
  meta.csv                run-level and per-step key/value records (texts: engine, case identity, messages)
  nodes.csv               topology: one row per node of each carrier (electric bus, gas / heat / cold node)
  branches.csv            topology: one row per branch (electric line / transformer, gas / heat / cold pipe)
  devices.csv             topology: coupling units, generators and electric units; one row per port (the node the
                          device connects to on a carrier) and one row per parameter (rating, efficiency)
  networks.csv            network-level constants per carrier (baseMVA, slack pressure, temperatures, cp, ...)
  inputs.csv              long format: every input value of every time step (loads, set points, statuses)
  results_nodes.csv       long format: solved / derived node quantities
  results_branches.csv    long format: solved / derived branch quantities
  results_devices.csv     long format: solved / derived device quantities
  system.csv              long format: per-carrier totals, losses, balances, slack outputs, ranges
  convergence.csv         long format: per time step and carrier: converged, iterations, residual norms, wall
                          time, flags (iteration cap, non-finite values, alternate solution branch, fallback)
  convergence_history.csv per-iteration residuals of every solver call (opt-in capture; empty and declared otherwise):
                          time_index, carrier, stage (k-th solver call of that carrier in the step), iteration
  dictionary.csv          one row per (table, element_type, carrier, quantity): unit, source kinds, zh / en text
  results.xlsx            optional: the same tables as sheets (complete, split over several sheets, or a declared
                          subset)
  <table>/part-NNNNN.csv[.gz]  optional shards of a long table (large time series); a step never spans two shards

The step axis is ``time_index`` (0..n-1).  It is a time axis (kind 'single' / 'series', ISO timestamps) or a parameter
axis (kind 'scenario': package.json time.axis names the swept parameter and its unit, and the value of every step is
the 'value' cell of its meta 'step' row; e.g. a load-scale ramp lambda).  package.json 'coverage' declares, per long
table and (element_type, carrier, quantity), which elements have a row at every step ('all' = every topology element of
that carrier); the validator checks every step against it (missing rows are an error unless declared as a gap or the
step is a declared failed step).

Long tables share the columns :data:`LONG_COLUMNS`; one row = one value of one quantity of one element at one time
step.  ``element_id`` is the global label (IES134: N-labels for nodes, E/G/H/C labels for branches, device names);
(carrier, element_id) is unique in nodes / branches, element_id is unique in devices.  ``flag`` is empty for a
finite value and names the reason of a non-finite value (:data:`VALUE_FLAGS`); a NaN without a flag is invalid.
"""
from __future__ import annotations

SCHEMA_NAME = "IES-Results"
SCHEMA_VERSION = "1.1"
SCHEMA_ID = "ies-results/v1"
SUPPORTED_MAJOR = 1
# 1.0 was the pre-release layout of S7-BUILD (never committed): no coverage declaration, no convergence_history, no
# rate_ref_MVA column.  The validator refuses it with that reason (re-export with this version).
MIN_MINOR = 1

# CSV: UTF-8 with a byte-order mark, so that Excel on Windows opens the Chinese descriptions correctly by double
# click (without a BOM it decodes the file in the ANSI code page); Python reads it with encoding='utf-8-sig' and
# pandas.read_csv(encoding='utf-8-sig') (the reader of this package accepts files with and without the BOM).  Rows end
# in CRLF on every platform (Python's csv default; the repository convention), values are never quoted unless needed.
CSV_ENCODING = "utf-8-sig"
CSV_NEWLINE = "\r\n"
FLOAT_FORMAT = "repr"            # shortest round-trip repr of the binary64 value (== float(text) exactly)

# Excel: 1,048,576 rows per sheet including the header row
XLSX_MAX_ROWS = 1_048_575
XLSX_DEFAULT_MAX_ROWS = 300_000  # rows per sheet; a larger long table is split over several sheets <table>_1, _2, ...
XLSX_DEFAULT_MAX_PARTS = 4       # at most this many sheets per table; beyond that the first time step only (declared)
DEFAULT_SHARD_ROWS = 1_000_000   # long tables larger than this are written as shards

LONG_COLUMNS = ["run_id", "time_index", "timestamp", "carrier", "element_type", "element_id", "local_id",
                "quantity", "unit", "value", "source", "flag"]
HISTORY_COLUMNS = ["run_id", "time_index", "timestamp", "carrier", "stage", "iteration", "quantity", "unit", "value",
                   "flag"]
HISTORY_TABLE = "convergence_history"

TABLES = {
    "meta": {"kind": "meta", "columns": ["run_id", "time_index", "timestamp", "key", "value"]},
    "nodes": {"kind": "topology", "columns": [
        "run_id", "carrier", "element_id", "local_id", "kind", "number", "role", "is_slack", "base_kV", "Vmax_pu",
        "Vmin_pu", "Gs_MW", "Bs_Mvar"]},
    "branches": {"kind": "topology", "columns": [
        "run_id", "carrier", "element_id", "local_id", "kind", "from_element_id", "to_element_id", "from_local_id",
        "to_local_id", "in_service", "length_m", "diameter_mm", "roughness_mm", "U_W_m2K", "K_fixed_Pa_s2_kg2",
        "r_pu", "x_pu", "b_pu", "rate_a_MVA", "rate_ref_MVA", "tap_ratio", "shift_deg"]},
    "devices": {"kind": "topology", "columns": [
        "run_id", "element_id", "local_id", "kind", "record", "carrier", "node_element_id", "node_local_id",
        "direction", "quantity", "unit", "value", "flag"]},
    "networks": {"kind": "topology", "columns": ["run_id", "carrier", "quantity", "unit", "value", "source", "flag"]},
    "inputs": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("node", "branch", "device", "system")},
    "results_nodes": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("node",)},
    "results_branches": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("branch",)},
    "results_devices": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("device",)},
    "system": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("system",)},
    "convergence": {"kind": "long", "columns": LONG_COLUMNS, "element_types": ("system",)},
    HISTORY_TABLE: {"kind": "history", "columns": HISTORY_COLUMNS},
    "dictionary": {"kind": "dictionary", "columns": [
        "table", "element_type", "carrier", "quantity", "unit", "source_kind", "description_zh", "description_en"]},
}
TABLE_ORDER = ["meta", "nodes", "branches", "devices", "networks", "inputs", "results_nodes", "results_branches",
               "results_devices", "system", "convergence", HISTORY_TABLE, "dictionary"]
LONG_TABLES = [t for t in TABLE_ORDER if TABLES[t]["kind"] == "long"]
STEP_TABLES = LONG_TABLES + [HISTORY_TABLE]     # tables with rows per time step
TOPOLOGY_TABLES = ["nodes", "branches", "devices", "networks"]
RESULT_TABLE_OF = {"node": "results_nodes", "branch": "results_branches", "device": "results_devices",
                   "system": "system"}

CARRIERS = ("electric", "gas", "heat", "cold", "coupling", "system")
TIME_KINDS = ("single", "series", "scenario")
NETWORK_CARRIERS = ("electric", "gas", "heat", "cold")
ELEMENT_TYPES = ("node", "branch", "device", "system")
SYSTEM_ELEMENT = "system"        # element_id of every row with element_type 'system'
SOURCES = ("input", "solved", "derived", "legacy_formula")
# reasons of a non-finite value (column 'flag'); an empty flag is allowed only for a finite value
VALUE_FLAGS = ("pruned", "stagnant", "zero_flow", "not_converged", "nonfinite", "not_assessed", "unbounded",
               "not_applicable")
# pruned         element removed by the zero-flow pruning (MH1): value undefined
# stagnant       node without through-flow, or a pipe that touches one: temperature undefined
# zero_flow      flow-dependent quantity of a pipe with exactly zero flow (e.g. gas friction factor at Re = 0)
# not_converged  the carrier did not converge
# nonfinite      non-finite value without a structural reason (counted in convergence flag_nonfinite)
# not_assessed   the adapter could not determine the value (e.g. a legacy run without that record)
# unbounded      a rating without a limit (infinite capacity)
# not_applicable the quantity does not apply to this element
DEVICE_RECORDS = ("port", "parameter")
DIRECTIONS = ("in", "out", "bidirectional")
DEVICE_KINDS = ("generator", "WT", "PV", "ES", "CCHP", "P2G", "EB", "GB", "TS", "EC", "unit")

# IES134: the four embedded Demo rows abc = 1..4 are the dataset timestamps 2019-02-06 14:00 / 14:15 / 14:30 / 14:45
# (iescore/iescore/ies134.py module docstring)
IES134_ABC_TIMESTAMPS = {1: "2019-02-06T14:00", 2: "2019-02-06T14:15", 3: "2019-02-06T14:30", 4: "2019-02-06T14:45"}

# Windows-safe file names: lower-case ASCII, digits, '_', '-', '.', no reserved device names
WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
