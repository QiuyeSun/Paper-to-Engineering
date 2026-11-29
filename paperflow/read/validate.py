"""Deterministic validator for paper_params.v1 extractions (no AI, Python standard library only).

    python3 validate.py out/paper_params.json --paper-dir paper/ [--json report.json]

Checks (E = error, W = warning)
  schema     the JSON schema schema/paper_params.v1.schema.json (a built-in subset validator: type, const, enum,
             required, properties, additionalProperties, items, minItems, minLength, minimum, anyOf, allOf,
             if/then, $ref), so no third-party package is needed;
  quotes     E every extracted/derived value from a table, text or equation source carries a quote that occurs in
             the paper's MinerU text (paper/full.md or paper/pages.md) after normalising unicode, HTML table markup,
             markdown escapes, dashes and whitespace (levels exact / loose = without whitespace / latex = also
             without LaTeX braces and font commands);  E the cited page (pages.md markers) and the cited section
             (pages.md headings) contain the quote;  W quotes over 400 characters (with the shortest sentence that
             holds the value);  quote-length statistics are reported;
  numbers    E an extracted number occurs in its quote; citation markers ("[45]"), references to figures, tables,
             equations and sections ("Fig. 10", "Eq. (29)", "\\tag{29}") never count;  E a value from an element
             table row must equal the cell in the column its field maps to (the expanded table grid of pages.md:
             merged cells repeated), the row id must equal the id cell exactly (canonical ids), the unit must agree
             with the column header's unit (the longest unit suffix: 'Load/kg/s' prints kg/s), and the mapped
             column's header must not name another field ('End node' for from_node);  E a quote that is a row of a
             paper table is a table source whatever kind it declares (`table_row_declared_as_text`): all table
             checks apply to it.  A quote that starts or ends at a cell boundary ('| 2 | 7.5 | 300 |') matches
             whole cells only;
  lists      E a quote that gives one field for several elements (the same quote cited by the same field of two or
             more elements: 'P_2 = 1.5 MW, P_4 = 0.7 MW', 'k_1 = 3.1, ... k_3 = 2.4', a header 'Plant 1
             (PV bus) | Plant 2 (slack bus)') must name the element and give it this value
             (the text after its label, the text before it when values come first, or the same position in a
             parallel list / 'respectively');  E a device connection or a slack node/bus taken from a quote that
             names several node/bus ids must be the id the quote puts next to that device (or to 'slack'/'grid');
  derived    E a numeric derived value needs an `expression` that evaluates to it, whatever its source kind; every
             operand comes from the quote (or the cell) or is a listed conversion constant, at least one comes from
             the quote, constants only scale (a constant added or subtracted must be printed, except 273.15 and 1),
             and a bare literal must itself be printed in the quote or be an OCR repair of a printed token (decimal
             comma, colon, middle dot or space; a lost minus sign); a bare literal from another document is a
             candidate;
  strings    E an extracted string/id value (bus names, ids, slack labels, methods) occurs in its quote or cell;
             E a vocabulary field that is a number holds a number (or is missing), never text;
  units      E every numeric value has a unit from schema/units.v1.json; E electric vs thermal power per field and
             against the power unit printed in the quote; E another unit of the same dimension printed right after
             the value ('5 kV' given as V); E magnitude plausibility per field (a pipe length in km where the
             paper prints m, a diameter in m read as mm, ...);
  figures    E a figure-sourced value names a figure in its locator and is a `candidate`, never extracted or
             derived; such values, and candidates whose locator names a figure whatever kind they declare, are
             listed in the report (`figure_values`); E a candidate's quote occurs in the paper;
  tables     E duplicate row ids; row count against the paper table named in source_table, against
             source_table.expected_rows and against an extracted `count`;
  topology   E node/bus ids referenced by connections, slack/source lists or element fields exist in the
             carrier's element tables when those are complete;  W a source/slack node of a heat or cold network
             that is not a root of the pipe table (text vs table disagreement);
  coverage   E the output declares at least one network and holds at least one extracted/derived value; every
             present network accounts for each of its element families (electric bus, line, load, generator;
             gas node, pipe, load, source; heat/cold node, pipe, load, source): a table, an equivalent (loads as
             node fields, sources as coupling devices) or an explicit `missing` entry;
  status     missing values are listed with where_to_find; candidates carry a note; nothing taken from another
             document is `extracted`; the `missing` list and in-place missing params agree;  E a value marked
             missing is printed after all: its cell in the table row its element quotes is a number, or a quote its
             element cites gives this element a number in a unit of the field's dimension (`missing_but_printed`).

The same file runs inside the agent's sandbox (tools/validate.py, next to schema/) and in the harness, where the
paper directory is the harness's pristine copy, not the sandbox's.  Exit code 0 = no errors.
"""
from __future__ import annotations

import ast
import html
import json
import math
import operator
import os
import re
import sys
import unicodedata
from pathlib import Path

VALIDATOR_VERSION = "paperflow-read-validate/3"
HERE = Path(__file__).resolve().parent
STATUSES = ("extracted", "derived", "candidate", "missing")
QUOTED_KINDS = ("table", "text", "equation")
CARRIERS = ("electric", "gas", "heat", "cold")
MIN_QUOTE_CHARS = 8
LONG_QUOTE_CHARS = 400


def _default_file(name: str) -> Path:
    for d in (HERE / "schema", HERE.parent / "schema", HERE):
        if (d / name).is_file():
            return d / name
    return HERE / "schema" / name


# ============================================================================= vocabulary (shared with the scorer)
# canonical field -> names that stand for it (snake_case).  A name listed under several canonical fields is resolved
# by the context's allowed set (family, globals, device parameters).
FIELD_SYNONYMS = {
    # topology
    "from_node": ("from_node", "from", "start_node", "node_from", "from_node_id", "inlet_node", "i_node", "sending_node"),
    "to_node": ("to_node", "to", "end_node", "node_to", "to_node_id", "outlet_node", "j_node", "receiving_node"),
    "from_bus": ("from_bus", "from", "bus_from", "from_busbar", "f_bus", "fbus", "sending_bus", "from_node"),
    "to_bus": ("to_bus", "to", "bus_to", "to_busbar", "t_bus", "tbus", "receiving_bus", "to_node"),
    "bus": ("bus", "busbar", "electric_bus", "bus_id", "bus_no", "connected_bus", "electric_node"),
    "node": ("node", "node_id", "node_no", "connected_node", "location"),
    "heat_node": ("heat_node", "heat_network_node", "thermal_node", "dh_node", "heating_node"),
    "gas_node": ("gas_node", "gas_network_node", "ngs_node"),
    "cold_node": ("cold_node", "cooling_node", "cold_network_node"),
    "role": ("role", "slack_role", "source_role", "node_role", "bus_role"),
    "type": ("type", "node_type", "bus_type", "kind"),
    # lengths and pipes
    "length": ("length", "l", "len", "pipe_length", "line_length", "length_m", "length_km", "cable_length"),
    "diameter": ("diameter", "d", "inner_diameter", "internal_diameter", "pipe_diameter", "diameter_mm", "dn"),
    "roughness": ("roughness", "rough", "epsilon", "pipe_roughness", "roughness_mm", "absolute_roughness"),
    "heat_transfer_coefficient": ("heat_transfer_coefficient", "lambda", "heat_loss_coefficient", "u",
                                  "overall_heat_transfer_coefficient", "heat_transfer_coeff",
                                  "thermal_loss_coefficient", "heat_transfer"),
    "friction_factor": ("friction_factor", "f", "darcy_friction_factor", "friction_coefficient"),
    "resistance_coefficient": ("resistance_coefficient", "k", "hydraulic_resistance", "resistance"),
    "efficiency": ("efficiency", "eta", "pipe_efficiency"),
    "weymouth_constant": ("weymouth_constant", "c_ij", "cij", "pipe_constant", "k_ij", "kij", "c"),
    # loads and outputs
    "heat_load": ("heat_load", "load", "heat_demand", "phi", "phi_load", "heat_power", "load_mw", "q_load_heat",
                  "heat_load_mw", "demand", "phi_d"),
    "cold_load": ("cold_load", "cooling_load", "cooling_demand", "load", "demand"),
    "gas_load": ("gas_load", "load", "gas_demand", "demand", "consumption", "gas_consumption_load", "f_load"),
    "heat_output": ("heat_output", "phi", "heat", "heat_power_output", "thermal_output", "heat_generation",
                    "phi_source", "heat_injection"),
    "cold_output": ("cold_output", "cooling_output", "cooling_capacity"),
    "supply": ("supply", "gas_supply", "injection", "production", "output", "gas_output", "f_source"),
    "p": ("p", "p_load", "active_power", "p_mw", "pd", "load_p", "active_load", "p_demand", "pg", "p_gen"),
    "q": ("q", "q_load", "reactive_power", "q_mvar", "qd", "load_q", "qg"),
    "power_factor": ("power_factor", "pf", "p_f", "cos_phi"),
    "pressure": ("pressure", "p_node", "nodal_pressure", "node_pressure", "pi", "pressure_bar"),
    "pressure_head": ("pressure_head", "head", "h", "pump_head"),
    # electric elements
    "rated_power": ("rated_power", "s_rated", "s_nom", "sn", "rating", "s_mva", "capacity", "apparent_power",
                    "rated_capacity"),
    "impedance_pct": ("impedance_pct", "z_pct", "impedance", "uk_percent", "short_circuit_voltage_pct", "z_percent",
                      "vk_percent", "impedance_percent"),
    "x_over_r": ("x_over_r", "x_r_ratio", "xr_ratio", "x_to_r", "x/r"),
    "rated_voltage_hv": ("rated_voltage_hv", "v_hv", "vn_hv", "hv_voltage", "primary_voltage", "voltage_hv"),
    "rated_voltage_lv": ("rated_voltage_lv", "v_lv", "vn_lv", "lv_voltage", "secondary_voltage", "voltage_lv"),
    "vm_setpoint": ("vm_setpoint", "v_setpoint", "vm", "voltage_magnitude", "v", "voltage_setpoint", "vset",
                    "voltage_magnitude_setpoint", "vm_pu", "voltage"),
    "va_setpoint": ("va_setpoint", "voltage_angle", "theta", "va", "angle", "va_deg", "theta_setpoint"),
    "r": ("r", "resistance", "r_pu", "r_ohm"),
    "x": ("x", "reactance", "x_pu", "x_ohm"),
    "b": ("b", "susceptance", "b_pu", "charging"),
    "r_per_length": ("r_per_length", "r_per_km", "resistance_per_length", "r_ohm_per_km"),
    "x_per_length": ("x_per_length", "x_per_km", "reactance_per_length", "x_ohm_per_km"),
    "tap_ratio": ("tap_ratio", "tap", "ratio", "turns_ratio"),
    "p_min": ("p_min", "pmin", "p_lower", "min_power"),
    "p_max": ("p_max", "pmax", "p_upper", "max_power"),
    "q_min": ("q_min", "qmin"),
    "q_max": ("q_max", "qmax"),
    # gas elements
    "compression_ratio": ("compression_ratio", "ratio", "pressure_ratio", "beta", "k_c", "compressor_ratio"),
    "gas_consumption": ("gas_consumption", "fuel_consumption", "consumed_gas", "tau"),
    "supply_min": ("supply_min", "s_min", "f_min"),
    "supply_max": ("supply_max", "s_max", "f_max"),
    "pressure_min": ("pressure_min", "p_min_node", "pi_min"),
    "pressure_max": ("pressure_max", "p_max_node", "pi_max"),
    # globals
    "supply_temperature": ("supply_temperature", "ts", "t_s", "supply_temp", "source_supply_temperature",
                           "t_supply", "supply_temperature_source"),
    "load_outlet_temperature": ("load_outlet_temperature", "to", "t_o", "outlet_temperature", "load_outlet_temp",
                                "return_temperature_before_mixing", "load_return_temperature", "t_outlet",
                                "output_temperature", "load_output_temperature"),
    "return_temperature": ("return_temperature", "tr", "t_r", "return_temp"),
    "ambient_temperature": ("ambient_temperature", "ta", "t_a", "ambient_temp", "ground_temperature",
                            "soil_temperature", "outdoor_temperature"),
    "specific_heat": ("specific_heat", "cp", "c_p", "specific_heat_capacity", "heat_capacity", "specific_heat_water"),
    "density": ("density", "rho", "water_density", "gas_density"),
    "kinematic_viscosity": ("kinematic_viscosity", "nu", "viscosity"),
    "gravity": ("gravity", "g", "gravitational_acceleration"),
    "slack_node": ("slack_node", "heat_slack_node", "gas_slack_node", "cold_slack_node", "slack", "reference_node"),
    "slack_bus": ("slack_bus", "slack_busbar", "electric_slack_bus", "slack", "reference_bus", "swing_bus"),
    "source_nodes": ("source_nodes", "sources_nodes", "source_node_list", "heat_source_nodes", "gas_source_nodes"),
    "friction_model": ("friction_model", "friction_factor_model", "friction_law", "friction_equation"),
    "total_heat_load": ("total_heat_load", "total_load", "total_heat_demand", "total_heat_power_of_loads",
                        "total_heat_power"),
    "total_cold_load": ("total_cold_load", "total_cooling_load", "total_load"),
    "total_gas_load": ("total_gas_load", "total_load", "total_gas_demand"),
    "base_power": ("base_power", "s_base", "base_mva", "sbase", "base_apparent_power"),
    "base_voltage": ("base_voltage", "v_base", "base_kv", "vbase"),
    "frequency": ("frequency", "f_hz", "system_frequency"),
    "line_r_per_length": ("line_r_per_length", "r_per_length", "cable_r", "r_per_km", "cable_resistance",
                          "line_resistance_per_length", "cable_r_per_length", "r_ohm_per_km", "resistance_per_length"),
    "line_x_per_length": ("line_x_per_length", "x_per_length", "cable_x", "x_per_km", "cable_reactance",
                          "line_reactance_per_length", "cable_x_per_length", "x_ohm_per_km", "reactance_per_length"),
    "line_b_per_length": ("line_b_per_length", "b_per_length", "cable_b", "b_per_km"),
    "base_pressure": ("base_pressure", "p_base", "reference_pressure", "standard_pressure"),
    "base_temperature": ("base_temperature", "t_base", "reference_temperature", "standard_temperature"),
    "gas_temperature": ("gas_temperature", "temperature", "t_gas", "average_gas_temperature"),
    "gas_constant": ("gas_constant", "r_gas", "specific_gas_constant", "r"),
    "compressibility": ("compressibility", "z", "z_factor", "compressibility_factor"),
    "specific_gravity": ("specific_gravity", "relative_density", "s_g", "sg"),
    "calorific_value": ("calorific_value", "ghv", "hhv", "lhv", "heating_value", "gross_heating_value",
                        "higher_heating_value"),
    "tolerance": ("tolerance", "epsilon", "convergence_tolerance", "tol", "stopping_tolerance", "eps",
                  "convergence_criterion_tolerance"),
    "max_iterations": ("max_iterations", "max_iter", "maximum_iterations", "iteration_limit"),
    "method": ("method", "solver", "algorithm", "solution_method"),
    # device parameters
    "heat_to_power_ratio": ("heat_to_power_ratio", "c_m", "cm", "heat_power_ratio", "hpr", "heat_to_power"),
    "z_ratio": ("z_ratio", "z", "z_factor"),
    "p_condensing": ("p_condensing", "p_con", "p_cond", "condensing_power", "p_condensing_mode",
                     "electric_power_full_condensing", "p_full_condensing"),
    "heat_condensing": ("heat_condensing", "phi_con", "phi_condensing", "heat_full_condensing"),
    "p_electric": ("p_electric", "p", "p_fixed", "electric_power", "electrical_power", "p_gen", "p_set",
                   "p_source", "p_e", "electric_output", "p_electric_fixed"),
    "gas_input": ("gas_input", "fuel_input", "gas_consumption", "fuel"),
    "electric_efficiency": ("electric_efficiency", "eta_e", "electrical_efficiency", "eta_el"),
    "thermal_efficiency": ("thermal_efficiency", "eta_h", "eta_th", "heat_efficiency"),
    "cop": ("cop", "coefficient_of_performance", "eer"),
    "cost_a": ("cost_a", "a", "fuel_cost_a"),
    "cost_b": ("cost_b", "b", "fuel_cost_b"),
    "cost_c": ("cost_c", "c", "fuel_cost_c"),
}
_SYN_INV: dict = {}
for _canon, _alts in FIELD_SYNONYMS.items():
    for _a in _alts:
        _SYN_INV.setdefault(_a, []).append(_canon)
    _SYN_INV.setdefault(_canon, []).append(_canon)

# element families per carrier and the canonical fields each family holds
_HEATLIKE_FAMILIES = {
    "node": ("type", "heat_load", "supply_temperature", "return_temperature", "pressure", "pressure_head", "role"),
    "pipe": ("from_node", "to_node", "length", "diameter", "roughness", "heat_transfer_coefficient",
             "friction_factor", "resistance_coefficient"),
    "source": ("node", "heat_output", "supply_temperature", "pressure_head", "role", "p_min", "p_max"),
    "load": ("node", "heat_load", "load_outlet_temperature", "return_temperature"),
}
FAMILY_FIELDS = {
    "electric": {
        "bus": ("type", "base_voltage", "vm_setpoint", "va_setpoint", "p", "q", "role"),
        "line": ("from_bus", "to_bus", "length", "r", "x", "b", "r_per_length", "x_per_length", "rated_power"),
        "transformer": ("from_bus", "to_bus", "rated_power", "rated_voltage_hv", "rated_voltage_lv", "impedance_pct",
                        "x_over_r", "r", "x", "tap_ratio"),
        "load": ("bus", "p", "q", "power_factor"),
        "generator": ("bus", "p", "q", "vm_setpoint", "va_setpoint", "p_min", "p_max", "q_min", "q_max", "cost_a",
                      "cost_b", "cost_c", "role", "rated_power"),
    },
    "gas": {
        "node": ("type", "pressure", "gas_load", "pressure_min", "pressure_max", "role"),
        "pipe": ("from_node", "to_node", "length", "diameter", "efficiency", "roughness", "weymouth_constant",
                 "friction_factor"),
        "compressor": ("from_node", "to_node", "compression_ratio", "efficiency", "gas_consumption", "rated_power"),
        "source": ("node", "supply", "pressure", "supply_min", "supply_max", "role"),
        "load": ("node", "gas_load"),
    },
    "heat": dict(_HEATLIKE_FAMILIES),
    "cold": {k: tuple("cold_load" if f == "heat_load" else "cold_output" if f == "heat_output" else f for f in v)
             for k, v in _HEATLIKE_FAMILIES.items()},
}
GLOBAL_FIELDS = {
    "electric": ("base_power", "base_voltage", "frequency", "slack_bus", "line_r_per_length", "line_x_per_length",
                 "line_b_per_length"),
    "heat": ("supply_temperature", "return_temperature", "load_outlet_temperature", "ambient_temperature",
             "specific_heat", "density", "kinematic_viscosity", "gravity", "slack_node", "source_nodes",
             "friction_model", "total_heat_load"),
    "cold": ("supply_temperature", "return_temperature", "load_outlet_temperature", "ambient_temperature",
             "specific_heat", "density", "kinematic_viscosity", "gravity", "slack_node", "source_nodes",
             "friction_model", "total_cold_load"),
    "gas": ("base_pressure", "base_temperature", "gas_temperature", "gas_constant", "compressibility",
            "specific_gravity", "calorific_value", "density", "kinematic_viscosity", "friction_model", "slack_node",
            "source_nodes", "total_gas_load"),
}
DEVICE_FIELDS = ("heat_to_power_ratio", "z_ratio", "p_condensing", "heat_condensing", "p_electric", "heat_output",
                 "cold_output", "gas_input", "efficiency", "electric_efficiency", "thermal_efficiency", "cop", "p_min",
                 "p_max", "rated_power", "vm_setpoint", "va_setpoint", "cost_a", "cost_b", "cost_c", "role",
                 "compression_ratio", "gas_consumption")
CONNECTION_FIELDS = ("bus", "heat_node", "gas_node", "cold_node")
SOLVER_FIELDS = ("method", "tolerance", "max_iterations")
CONNECTION_CARRIER = {"bus": "electric", "heat_node": "heat", "gas_node": "gas", "cold_node": "cold"}
# table names -> family, per carrier (plural and synonym forms)
TABLE_FAMILY_NAMES = {
    "electric": {"bus": ("bus", "buses", "busbar", "busbars", "node", "nodes"),
                 "line": ("line", "lines", "branch", "branches", "cable", "cables", "feeder", "feeders"),
                 "transformer": ("transformer", "transformers", "trafo", "trafos"),
                 "load": ("load", "loads", "demand", "demands", "consumer", "consumers"),
                 "generator": ("generator", "generators", "gen", "gens", "unit", "units", "source", "sources",
                               "plant", "plants", "der", "ders")},
    "gas": {"node": ("node", "nodes", "junction", "junctions"),
            "pipe": ("pipe", "pipes", "pipeline", "pipelines", "branch", "branches"),
            "compressor": ("compressor", "compressors", "compressor_station", "compressor_stations"),
            "source": ("source", "sources", "supplier", "suppliers", "well", "wells", "terminal", "terminals",
                       "gas_source", "gas_sources"),
            "load": ("load", "loads", "demand", "demands", "consumer", "consumers", "sink", "sinks")},
    "heat": {"node": ("node", "nodes", "junction", "junctions"),
             "pipe": ("pipe", "pipes", "branch", "branches"),
             "source": ("source", "sources", "plant", "plants", "producer", "producers", "heat_source",
                        "heat_sources"),
             "load": ("load", "loads", "heat_load", "heat_loads", "consumer", "consumers", "substation",
                      "substations", "sink", "sinks")},
}
TABLE_FAMILY_NAMES["cold"] = {k: tuple(v) + (("cold_load", "cold_loads") if k == "load" else ())
                              for k, v in TABLE_FAMILY_NAMES["heat"].items()}
REQUIRED_FAMILIES = {"electric": ("bus", "line", "load", "generator"), "gas": ("node", "pipe", "load", "source"),
                     "heat": ("node", "pipe", "load", "source"), "cold": ("node", "pipe", "load", "source")}
# fields that name nodes or buses of a carrier (topology consistency)
NODE_REF_FIELDS = ("from_node", "to_node", "from_bus", "to_bus", "bus", "node", "slack_node", "slack_bus",
                   "source_nodes", "heat_node", "gas_node", "cold_node")
ROLE_VALUES = ("electric_slack", "heat_slack", "gas_slack", "cold_slack", "pv", "pq", "non_slack")
# fields whose power is electric or thermal by definition (MW, kW are generic and accepted for both)
ELECTRIC_POWER_FIELDS = ("p", "p_electric", "p_condensing", "p_min", "p_max", "base_power_electric")
THERMAL_POWER_FIELDS = ("heat_load", "heat_output", "heat_condensing", "total_heat_load", "cold_load", "cold_output",
                        "total_cold_load")
# plausible magnitude per canonical field, in the base unit of its dimension (a wrong unit lands outside)
PLAUSIBLE = {
    ("heat", "length"): ("length", 0.5, 5.0e4), ("cold", "length"): ("length", 0.5, 5.0e4),
    ("gas", "length"): ("length", 1.0, 3.0e6), ("electric", "length"): ("length", 1.0, 3.0e6),
    (None, "diameter"): ("length", 0.005, 3.0), (None, "roughness"): ("length", 1.0e-7, 0.01),
    (None, "supply_temperature"): ("temperature", 193.15, 1073.15),
    (None, "return_temperature"): ("temperature", 193.15, 1073.15),
    (None, "load_outlet_temperature"): ("temperature", 193.15, 1073.15),
    (None, "ambient_temperature"): ("temperature", 193.15, 343.15),
    (None, "specific_heat"): ("specific_heat", 500.0, 2.0e4),
    (None, "kinematic_viscosity"): ("kinematic_viscosity", 1.0e-8, 1.0e-2),
    (None, "heat_transfer_coefficient"): (None, 1.0e-4, 1.0e3),
    (None, "power_factor"): ("dimensionless", 0.0, 1.0),
    (None, "impedance_pct"): ("dimensionless", 1.0e-3, 0.5),
    (None, "base_voltage"): ("voltage", 100.0, 1.2e6), (None, "rated_voltage_hv"): ("voltage", 100.0, 1.2e6),
    (None, "rated_voltage_lv"): ("voltage", 100.0, 1.2e6),
    (None, "vm_setpoint"): ("per_unit", 0.5, 1.5),
    (None, "pressure"): ("pressure", 1.0e2, 3.0e7),
}
LOOSE_DIM_FIELDS = ("vm_setpoint", "pressure")          # other units are legitimate: check magnitude only in rdim
# numbers an expression may use without finding them in the quote (unit conversions, structural constants)
CONVERSION_CONSTANTS = (1.0, 2.0, 0.5, 100.0, 0.01, 1000.0, 1.0e-3, 1.0e6, 1.0e-6, 1.0e9, 1.0e-9, 3600.0, 60.0,
                        24.0, 8760.0, 3.6, 273.15, 9.81, 9.80665, 1.0e5, 1.0e-5)
# the constants above are scale factors (operands of * / **); only these may also be added or subtracted
# (the kelvin offset; 1 as in 1 - efficiency): '80-20' is not a unit conversion of 80
ADDITIVE_CONSTANTS = (273.15, 1.0)
# fields whose value is text or an id; every other vocabulary field is a number (or a list of numbers)
TEXT_FIELDS = ("type", "role", "from_node", "to_node", "from_bus", "to_bus", "bus", "node", "heat_node", "gas_node",
               "cold_node", "slack_node", "slack_bus", "source_nodes", "friction_model", "method",
               "convergence_criterion", "initial_guess", "damping")
# canonical fields that name one quantity of an element: a load's return temperature is its outlet temperature
SAME_FIELD_PAIRS = ({"return_temperature", "load_outlet_temperature"},)
# dimensions a printed value of a field may carry (for "printed but marked missing")
FIELD_DIMS = {
    "p": ("electric_power", "power"), "p_electric": ("electric_power", "power"), "q": ("reactive_power",),
    "heat_load": ("thermal_power", "power"), "heat_output": ("thermal_power", "power"),
    "cold_load": ("thermal_power", "power"), "cold_output": ("thermal_power", "power"),
    "gas_load": ("volume_flow", "standard_volume_flow", "normal_volume_flow", "mass_flow"),
    "supply": ("volume_flow", "standard_volume_flow", "normal_volume_flow", "mass_flow"),
    "length": ("length",), "diameter": ("length",), "roughness": ("length",), "pressure": ("pressure",),
    "vm_setpoint": ("per_unit", "voltage"), "rated_power": ("apparent_power", "power", "electric_power"),
    "supply_temperature": ("temperature",), "return_temperature": ("temperature",),
    "load_outlet_temperature": ("temperature",), "heat_transfer_coefficient": ("heat_transfer_per_length",
                                                                               "heat_transfer_per_area"),
}


def snake(s) -> str:
    s = re.sub(r"[^0-9a-zA-Z/]+", "_", str(s)).strip("_").lower()
    return re.sub(r"_+", "_", s)


def field_name(name: str, allowed) -> str | None:
    """The canonical field among `allowed` that `name` stands for, or None."""
    n = snake(name)
    if n in allowed:
        return n
    for c in _SYN_INV.get(n, []):
        if c in allowed:
            return c
    return None


def table_family(carrier: str, table_name: str, element_type: str = "") -> str | None:
    names = TABLE_FAMILY_NAMES.get(carrier, {})
    for cand in (snake(table_name), snake(element_type)):
        for fam, alts in names.items():
            if cand in alts:
                return fam
    return None


ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11,
         "xii": 12, "xiii": 13, "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18, "xix": 19, "xx": 20,
         "xxi": 21, "xxii": 22, "xxiii": 23, "xxiv": 24, "xxv": 25, "xxvi": 26, "xxvii": 27, "xxviii": 28,
         "xxix": 29, "xxx": 30}
_ELEMENT_WORD = re.compile(r"^(?:bus(?:bar)?|node|pipe|line|branch|no\.?|number|#)\s*[_.-]?\s*(?=\S)", re.I)


def canon_id(x) -> str:
    """Canonical element / device id (the key grammar): numeric ids as integers ('01' -> '1'), roman numerals
    converted ('IX' -> '9'), element words dropped ('Node 5' -> '5', 'bus vii' -> '7'), device ids lower-case
    without spaces or separators ('Source 2' -> 'source2', 'CHP 1' -> 'chp1', 'P2G-1' -> 'p2g1')."""
    if isinstance(x, bool):
        return str(x).lower()
    if isinstance(x, (int, float)) and float(x).is_integer():
        return str(int(x))
    s = unicodedata.normalize("NFKC", str(x)).strip().lower()
    s = re.sub(r"^\$|\$$", "", s).strip()
    s2 = _ELEMENT_WORD.sub("", s)
    if re.fullmatch(r"[-+]?\d+(?:\.0+)?", s2):
        return str(int(float(s2)))
    if s2 in ROMAN:
        return str(ROMAN[s2])
    if re.fullmatch(r"[-+]?\d*\.\d+", s2):
        return s2
    return re.sub(r"[\s_\-.:#]+", "", s2) or s


# ============================================================================= mini JSON schema
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is_type(x, t: str) -> bool:
    if t == "number":
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if t == "integer":
        return (isinstance(x, int) and not isinstance(x, bool)) or (isinstance(x, float) and x.is_integer())
    return isinstance(x, _TYPES[t])


def schema_errors(inst, schema: dict, root: dict | None = None, path: str = "$", limit: int = 200) -> list:
    """Errors of `inst` against the supported subset of JSON schema 2020-12: [(path, message)]."""
    root = schema if root is None else root
    out: list = []

    def walk(x, s, p):
        if len(out) >= limit:
            return
        if "$ref" in s:
            ref = s["$ref"]
            if not ref.startswith("#/"):
                out.append((p, f"unsupported $ref {ref}"))
                return
            node = root
            for part in ref[2:].split("/"):
                node = node[part]
            walk(x, node, p)
            extra = {k: v for k, v in s.items() if k not in ("$ref", "description")}
            if extra:
                walk(x, extra, p)
            return
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if not any(_is_type(x, t) for t in ts):
                out.append((p, f"expected {'/'.join(ts)}, got {type(x).__name__}"))
                return
        if "const" in s and x != s["const"]:
            out.append((p, f"must be {s['const']!r}"))
        if "enum" in s and x not in s["enum"]:
            out.append((p, f"{x!r} not one of {s['enum']}"))
        if isinstance(x, str):
            if len(x) < s.get("minLength", 0):
                out.append((p, f"shorter than {s['minLength']}"))
        if isinstance(x, (int, float)) and not isinstance(x, bool) and "minimum" in s and x < s["minimum"]:
            out.append((p, f"{x} < minimum {s['minimum']}"))
        if isinstance(x, dict):
            for k in s.get("required", []):
                if k not in x:
                    out.append((p, f"missing required property {k!r}"))
            props = s.get("properties", {})
            addl = s.get("additionalProperties", True)
            for k, v in x.items():
                if k in props:
                    walk(v, props[k], f"{p}.{k}")
                elif addl is False:
                    out.append((p, f"unexpected property {k!r}"))
                elif isinstance(addl, dict):
                    walk(v, addl, f"{p}.{k}")
        if isinstance(x, list):
            if len(x) < s.get("minItems", 0):
                out.append((p, f"fewer than {s['minItems']} items"))
            if isinstance(s.get("items"), dict):
                for i, v in enumerate(x):
                    walk(v, s["items"], f"{p}[{i}]")
        if "anyOf" in s:
            if not any(not schema_errors(x, alt, root, p) for alt in s["anyOf"]):
                out.append((p, "matches none of anyOf"))
        for sub in s.get("allOf", []):
            walk(x, sub, p)
        if "if" in s:
            if not schema_errors(x, s["if"], root, p):
                if "then" in s:
                    walk(x, s["then"], p)
            elif "else" in s:
                walk(x, s["else"], p)

    walk(inst, schema, path)
    return out


# ============================================================================= text normalisation
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe63\uff0d"), "-")
_DASHES.update({ord("\u2018"): "'", ord("\u2019"): "'", ord("\u201c"): '"', ord("\u201d"): '"', ord("\u00a0"): " "})
_LATEX_FONT = re.compile(r"\\(?:mathrm|mathsf|mathbf|mathit|mathtt|text|textrm|boldsymbol|pmb|bf|rm|it|operatorname|"
                         r"left|right|big|bigg|Big|Bigg|displaystyle)(?![a-zA-Z])")


def norm(s: str) -> str:
    """Normalised text for quote matching (applied identically to the paper and to every quote)."""
    s = html.unescape(str(s))
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"</t[dh]\s*>", " | ", s, flags=re.I)
    s = re.sub(r"</tr\s*>", " \n ", s, flags=re.I)
    s = re.sub(r"<[^<>]{1,200}>", " ", s)
    s = s.translate(_DASHES)
    s = re.sub(r"\\([-*_#\[\]().!+])", r"\1", s)        # markdown escapes (MinerU writes "\- item")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s*\|\s*", " | ", s)
    s = re.sub(r"(?: \| )+", " | ", s)                   # empty cells collapse (both sides alike)
    return s.strip(" |").casefold()


def loose(s: str) -> str:
    return re.sub(r"\s+", "", s)


def latexfree(s: str) -> str:
    s = _LATEX_FONT.sub("", s)
    s = re.sub(r"\\[,;:!> ]|~|\$", "", s)
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"\s+", "", s)


def _forms(t: str) -> tuple:
    return t, loose(t), latexfree(t)


def _contains(forms: tuple, quote: str) -> str | None:
    q = norm(quote)
    if not q:
        return None
    if q in forms[0]:
        return "exact"
    if loose(q) in forms[1]:
        return "loose"
    qx = latexfree(q)
    if qx and qx in forms[2]:
        return "latex"
    return None


class Corpus:
    """The paper's text in three normalisations, plus per-page and per-section text from pages.md."""

    def __init__(self, texts: list, pages: dict | None = None, sections: dict | None = None):
        self.n = [norm(t) for t in texts if t]
        self.l = [loose(t) for t in self.n]
        self.x = [latexfree(t) for t in self.n]
        self.pages = {k: _forms(norm(t)) for k, t in (pages or {}).items()}
        self.sections = {k: _forms(norm(t)) for k, t in (sections or {}).items()}

    def match(self, quote: str) -> str | None:
        q = norm(quote)
        if not q:
            return None
        if any(q in t for t in self.n):
            return "exact"
        ql = loose(q)
        if any(ql in t for t in self.l):
            return "loose"
        qx = latexfree(q)
        if qx and any(qx in t for t in self.x):
            return "latex"
        return None

    def pages_of(self, quote: str) -> list:
        return sorted(k for k, f in self.pages.items() if _contains(f, quote))

    def sections_of(self, quote: str) -> list:
        return sorted(k for k, f in self.sections.items() if _contains(f, quote))


# ============================================================================= numbers
_NUM = r"-?(?:\d+(?:\.\d*)?|\.\d+)"
_SCI = re.compile(r"(-?\d+(?:\.\d+)?)(?:×|\\times|\\cdot|x|\*)10\^?\{?([-+]?\d+)\}?")
_POW = re.compile(r"(?<![\d.])10\^\{?([-+]?\d+)\}?")
_ENOT = re.compile(r"-?\d+(?:\.\d+)?e[-+]?\d+")
_PLAIN = re.compile(_NUM)
_THOUS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_DIG = r"\d(?:[\d ]*\d)?"
# citation markers "[45]", "[ 4 8 , 4 9 ]", "[12-14]" and references to figures, tables, equations and sections
_CITE = re.compile(r"\[\s*" + _DIG + r"(?:\s*[,;\-]\s*" + _DIG + r")*\s*\]")
_TAG = re.compile(r"\\tag\s*\{[^{}]*\}")
_REFWORD = re.compile(r"\b(?:fig(?:ure)?s?|tables?|tab|eqs?|equations?|sec(?:tion)?s?|refs?|references?|chapters?|"
                      r"appendix|algorithms?)\.?\s*\(?\s*[a-z]?\s*" + _DIG + r"(?:\s*\.\s*" + _DIG +
                      r")*\s*\)?(?:\s*\(\s*[a-z]\s*\))?(?:\s*(?:and|,|-|to|&)\s*\(?\s*[a-z]?\s*" + _DIG +
                      r"(?:\s*\.\s*" + _DIG + r")*\s*\)?)*", re.I)


def strip_refs(t: str) -> str:
    """Remove citation markers and figure/table/equation/section references from normalised text."""
    t = _TAG.sub(" ", t)
    t = _CITE.sub(" ", t)
    return _REFWORD.sub(" ", t)


def mathcompact(t: str) -> str | None:
    """Normalised text with every $...$ / $$...$$ segment written without spaces and LaTeX braces (MinerU spaces the
    digits of one number inside math: '0 . 8' is 0.8), prose untouched; None when the math cannot be delimited
    (a quote cut inside a formula, or LaTeX without $)."""
    if t.count("$") % 2 or ("$" not in t and re.search(r"\\[a-z]+|[_^] ?\{", t)):
        return None
    return re.sub(r"\$\$.*?\$\$|\$[^$]*\$", lambda m: " " + latexfree(m.group(0)) + " ", t)


def numbers_in(text: str) -> set:
    """Every number a quote can be read as (generous about formatting: spaced LaTeX digits, scientific notation,
    thousands separators), but never a single digit of a spaced number, a citation marker or the number of a
    figure, table, equation or section (removed first)."""
    t = strip_refs(norm(text))
    out = set()
    forms = {loose(t), latexfree(t)}
    mc = mathcompact(t)
    if mc is not None:
        forms.add(mc)
    for v in forms:
        v = strip_refs(v)
        for m in _SCI.finditer(v):
            out.add(float(m.group(1)) * 10.0 ** int(m.group(2)))
        for m in _POW.finditer(v):
            out.add(10.0 ** int(m.group(1)))
        for m in _ENOT.finditer(v):
            out.add(float(m.group(0)))
        for m in _THOUS.finditer(v):
            out.add(float(m.group(0).replace(",", "")))
        for m in _PLAIN.finditer(v):
            g = m.group(0)
            if g in ("-", "."):
                continue
            try:
                out.add(float(g.rstrip(".")))
            except ValueError:
                pass
    return out


_OCR_SEP = re.compile(r"(?<![\d.])(\d+)\s*([:,\u00b7])\s*(\d+)(?![\d])")
_OCR_SPACE = re.compile(r"(?<![\d.])(\d+) (\d+)(?![\d.])")


def ocr_candidates(text: str) -> dict:
    """{value: (raw token, rule)} for the listed OCR repairs of printed tokens: a decimal point printed as a
    colon, comma or middle dot ("2:164" -> 2.164), or as a space between digit groups outside LaTeX math (MinerU
    spaces the digits of one number inside math: "1 3" there is 13)."""
    t = strip_refs(norm(text))
    out = {}
    for v in (t, latexfree(t)):
        for m in _OCR_SEP.finditer(v):
            out.setdefault(float(f"{m.group(1)}.{m.group(3)}"), (m.group(0), f"decimal point printed as {m.group(2)!r}"))
    for m in _OCR_SPACE.finditer(re.sub(r"\$[^$]*\$", " ", t)):
        out.setdefault(float(f"{m.group(1)}.{m.group(2)}"), (m.group(0), "decimal point printed as a space"))
    return out


def as_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and re.fullmatch(r"\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?\s*", v):
        return float(v)
    return None


def _decimals(v) -> int | None:
    """Number of decimals as written (0.0379 -> 4), None for non-numbers."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    s = str(v).strip().lower()
    if "e" in s:
        return None
    return len(s.split(".", 1)[1]) if "." in s else 0


def number_in(value: float, nums) -> str | None:
    """'ok', 'sign' (only the magnitude occurs) or None."""
    for n in nums:
        if math.isclose(n, value, rel_tol=1e-9, abs_tol=1e-12):
            return "ok"
    for n in nums:
        if math.isclose(abs(n), abs(value), rel_tol=1e-9, abs_tol=1e-12):
            return "sign"
    return None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def eval_expression(expr: str) -> float:
    """Arithmetic only (+ - * / ** ^, parentheses, numbers, pi); anything else raises ValueError."""
    e = expr.replace("^", "**").replace("×", "*").replace("−", "-").replace("·", "*")
    tree = ast.parse(e, mode="eval")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id in ("pi", "π"):
            return math.pi
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError(f"unsupported expression element {type(n).__name__}")

    return ev(tree)


def expression_numbers(expr: str) -> list:
    return [float(x) for x in re.findall(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", expr)]


def additive_numbers(expr: str) -> list:
    """Numbers that are direct terms of a sum or difference ('80-20' -> [80, 20]; '1000*x - y' -> [])."""
    e = expr.replace("^", "**").replace("×", "*").replace("−", "-").replace("·", "*")
    try:
        tree = ast.parse(e, mode="eval")
    except SyntaxError:
        return []
    out = []

    def leaf(n):
        while isinstance(n, ast.UnaryOp):
            n = n.operand
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            out.append(float(n.value))

    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
            leaf(n.left)
            leaf(n.right)
    return out


def bare_literal(expr: str) -> float | None:
    m = re.fullmatch(r"\s*\(?\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*\)?\s*", expr or "")
    return float(m.group(1)) if m else None


def _is_constant(x: float) -> bool:
    return any(math.isclose(x, c, rel_tol=1e-12) for c in CONVERSION_CONSTANTS)


def check_expression(value, expr: str, evidence: str) -> tuple:
    """([(severity, code, message)], ocr record or None) for a derived numeric value against its evidence text
    (the quote, or the table cell)."""
    issues, ocr = [], None
    try:
        ev = eval_expression(expr)
    except (ValueError, SyntaxError, ZeroDivisionError, TypeError, OverflowError) as e:
        return [("E", "expression_invalid", f"expression {expr!r}: {e}")], None
    vn = as_number(value)
    if vn is None:
        issues.append(("E", "expression_mismatch", f"expression {expr!r} = {ev:.10g} but value {value!r}"))
    elif not math.isclose(ev, vn, rel_tol=1e-6, abs_tol=1e-12):
        dec = _decimals(value)
        if dec is not None and dec >= 2 and abs(ev - vn) <= 0.5 * 10.0 ** -dec * (1 + 1e-9):
            issues.append(("W", "expression_rounded",
                           f"value {value!r} is {expr!r} = {ev:.10g} rounded to {dec} decimals"))
        else:
            issues.append(("E", "expression_mismatch", f"expression {expr!r} = {ev:.10g} != value {value!r}"))
    nums = numbers_in(evidence)
    ocr_map = ocr_candidates(evidence)
    lit = bare_literal(expr)
    if lit is not None:
        hit = number_in(lit, nums)
        if hit == "ok":
            pass
        elif hit == "sign":
            ocr = {"raw": f"{abs(lit):g}", "rule": "lost minus sign restored", "value": lit}
        elif any(math.isclose(k, lit, rel_tol=1e-12) for k in ocr_map):
            k = next(k for k in ocr_map if math.isclose(k, lit, rel_tol=1e-12))
            ocr = {"raw": ocr_map[k][0], "rule": ocr_map[k][1], "value": lit}
        elif any(math.isclose(-k, lit, rel_tol=1e-12) for k in ocr_map):
            k = next(k for k in ocr_map if math.isclose(-k, lit, rel_tol=1e-12))
            ocr = {"raw": ocr_map[k][0], "rule": ocr_map[k][1] + " and lost minus sign restored", "value": lit}
        else:
            issues.append(("E", "expression_literal_not_in_quote",
                           f"the literal {expr!r} is neither printed in the quote nor an OCR repair of a printed "
                           "token: a derived value needs arithmetic on printed numbers"))
        return issues, ocr
    ops = expression_numbers(expr)
    from_quote, unexplained = [], []
    for x in ops:
        if number_in(x, nums) or any(math.isclose(k, x, rel_tol=1e-12) for k in ocr_map):
            from_quote.append(x)
        elif not _is_constant(x):
            unexplained.append(x)
    if unexplained:
        issues.append(("E", "expression_numbers_not_in_quote",
                       f"numbers {[f'{x:g}' for x in unexplained]} of {expr!r} are neither in the quote nor listed "
                       "conversion constants"))
    added = [x for x in additive_numbers(expr) if not (number_in(x, nums) or any(math.isclose(k, x, rel_tol=1e-12)
                                                                                  for k in ocr_map))
             and _is_constant(x) and not any(math.isclose(x, c, rel_tol=1e-12) for c in ADDITIVE_CONSTANTS)]
    if added:
        issues.append(("E", "expression_constant_added",
                       f"{[f'{x:g}' for x in added]} in {expr!r} are added or subtracted although they are not in the "
                       "quote: conversion constants only scale (* /), except the kelvin offset 273.15"))
    if ops and not from_quote:
        issues.append(("E", "expression_without_quote_number",
                       f"no number of {expr!r} comes from the quote: the value is not derived from the paper"))
    return issues, ocr


# ============================================================================= strings
_STOP = {"the", "and", "of", "for", "with", "at", "in", "on", "to", "a", "an", "is", "by", "from", "as"}


def _tokens(text: str) -> list:
    return [t for t in re.split(r"[^0-9a-z]+", latexfree(norm(text))) if t] + \
        [t for t in re.split(r"[^0-9a-z]+", norm(text)) if t]


def string_in(value: str, text: str) -> bool:
    """An extracted string/id value occurs in a quote or cell: as normalised text, as a canonical id token, or (for
    phrases) with every word a prefix of a word of the text ("electric slack" in "electricity slack bus")."""
    v = norm(value)
    if not v:
        return True
    t = norm(text)
    if v in t or (latexfree(v) and latexfree(v) in latexfree(t)):
        return True
    toks = _tokens(text)
    cid = canon_id(value)
    if cid in {canon_id(x) for x in toks}:
        return True
    words = [w for w in re.split(r"[^0-9a-z]+", v.replace("_", " ")) if w and w not in _STOP]
    if not words:
        return True
    long_toks = [x for x in toks if len(x) >= 3]
    for w in words:
        if len(w) < 3:
            if w not in toks:
                return False
        elif not any(x.startswith(w) or (len(x) >= 4 and w.startswith(x)) for x in long_toks):
            return False
    return True


# ============================================================================= units
class Units:
    def __init__(self, path: Path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.canonical = d["canonical"]
        self.aliases = d.get("aliases", {})
        self.compatible = {k: set(v) for k, v in (d.get("compatible_dims") or {}).items()}
        self._fold = {}
        for k in list(self.canonical) + list(self.aliases):
            self._fold.setdefault(self._key(k), k)
        # case-insensitive lookup for units printed in (casefolded) paper text; a spelling shared by two units
        # (S siemens / s second) is left out
        ci: dict = {}
        for k in list(self.canonical) + list(self.aliases):
            c = k if k in self.canonical else self.aliases[k]
            for v in {self._key(k).casefold(), self._key(k).casefold().replace("_", "").replace("{", "").replace("}", "")}:
                if v:
                    ci.setdefault(v, set()).add(c)
        self._ci = {k: next(iter(v)) for k, v in ci.items() if len(v) == 1}

    def canon_ci(self, u) -> str | None:
        """Canonical unit of a spelling found in casefolded text ('mw_e' -> MWe, 'p.u.' -> pu), or None."""
        k = self._key(u).casefold()
        return self._ci.get(k) or self._ci.get(k.replace("_", "").replace("{", "").replace("}", ""))

    @staticmethod
    def _key(u: str) -> str:
        u = unicodedata.normalize("NFKC", str(u)).replace("μ", "µ").replace("²", "2").replace("³", "3")
        u = u.replace("·", " ").replace("⋅", " ")
        return re.sub(r"\s+", " ", u).strip()

    def canon(self, u) -> str | None:
        """Canonical unit for u, or None if unknown."""
        if u is None:
            return None
        k = self._key(u)
        if k in self.canonical:
            return k
        if k in self.aliases:
            return self.aliases[k]
        hit = self._fold.get(k)
        if hit is None:
            hit = self._fold.get(re.sub(r"\s*/\s*", "/", k))
        if hit is None:
            return None
        return hit if hit in self.canonical else self.aliases[hit]

    def dim(self, u) -> str | None:
        c = self.canon(u)
        return self.canonical[c]["dim"] if c else None

    def dims_compatible(self, a: str, b: str) -> bool:
        return a == b or b in self.compatible.get(a, ()) or a in self.compatible.get(b, ())

    def to_base(self, value: float, u) -> float | None:
        c = self.canon(u)
        if c is None:
            return None
        d = self.canonical[c]
        return value * d["factor"] + d.get("offset", 0.0)

    def convert(self, value: float, unit, to_unit) -> float | None:
        """value in `unit` expressed in `to_unit`, or None if unknown or of incompatible dimensions."""
        cu = self.canon(unit if unit not in (None, "") else "1")
        ct = self.canon(to_unit if to_unit not in (None, "") else "1")
        if cu is None or ct is None:
            return None
        a, b = self.canonical[cu], self.canonical[ct]
        if not self.dims_compatible(a["dim"], b["dim"]):
            return None
        base = value * a["factor"] + a.get("offset", 0.0)
        return (base - b.get("offset", 0.0)) / b["factor"]


_ELEC_MARK = re.compile(r"(?<![a-z])(?:gw|mw|kw|w) ?_? ?(?:e|el)(?![a-z])")
_THERM_MARK = re.compile(r"(?<![a-z])(?:gw|mw|kw|w) ?_? ?(?:th|t)(?![a-z])")


def power_markers(text: str, value=None) -> set:
    """{'electric', 'thermal'} power units printed in a text (MW_e, MWe, kW_{th}, MWt, ...); with `value`, the unit
    printed right after that number when there is one (a long quote may print both kinds)."""
    t = strip_refs(norm(text))
    t = re.sub(r"\$\$.*?\$\$|\$[^$]*\$", lambda m: " " + latexfree(m.group(0)) + " ", t)   # compact math only
    t = re.sub(r"\\(?:mathrm|text|mathsf|rm)\s*", "", t).replace("{", "").replace("}", "")
    if value is not None:
        s = f"{float(value):.10g}"
        pat = re.escape(s) + (r"0*" if "." in s else r"(?:\.0+)?")
        near = set()
        for m in re.finditer(r"(?<![\d.])" + pat + r"(?![\d])", t):
            w = t[m.end(): m.end() + 16].lstrip(" (~\\,")
            if re.match(r"(?:gw|mw|kw|w) ?_? ?(?:e|el)(?![a-z])", w):
                near.add("electric")
            elif re.match(r"(?:gw|mw|kw|w) ?_? ?(?:th|t)(?![a-z])", w):
                near.add("thermal")
        if near:
            return near
    out = set()
    if _ELEC_MARK.search(t):
        out.add("electric")
    if _THERM_MARK.search(t):
        out.add("thermal")
    return out


def _unit_text(x: str) -> str:
    x = re.sub(r"<sup>\s*([^<]{1,6})\s*</sup>", r"\1", str(x))
    x = re.sub(r"\$|\\mathrm|\\text|[{}]", "", x).strip()
    return re.sub(r"\s*/\s*", "/", x)


def _slash_suffixes(c: str) -> list:
    """'Load/kg/s' -> ['kg/s', 's'] (longest first): the text after each slash, when short enough for a unit."""
    out = []
    for m in re.finditer(r"/", c):
        rest = c[m.end():].strip()
        if rest and len(rest) <= 16:
            out.append(rest)
    return out


def header_unit(cells, units: Units) -> str | None:
    """The unit a column header prints: 'Length (m)', 'Diameter [mm]', 'Voltage/pu', 'Load/kg/s' (the longest
    slash suffix that is a unit: kg/s, not s), 'R, Ω', a unit-only row."""
    for c in cells:
        c = str(c or "").strip()
        if not c:
            continue
        cands = [c]                                        # whole cell, then comma, slash and bracket suffixes
        m = re.search(r",\s*([^,]{1,16})$", c)
        if m:
            cands.append(m.group(1))
        cands += _slash_suffixes(c)
        cands += re.findall(r"\[([^\[\]]{1,24})\]", c)[::-1] + re.findall(r"\(([^()]{1,24})\)", c)[::-1]
        for x in cands:
            u = units.canon(_unit_text(x))
            if u is not None and u != "1":
                return u
    return None


def header_key(cell: str, units: Units | None = None) -> str:
    """The header's name without its unit: 'Length (m)' -> length, 'Demand/m3/h' -> demand."""
    c = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", str(cell or ""))
    if units is not None:                              # only a real unit is cut ('X/R' stays x/r)
        for m in re.finditer(r"/", c):
            rest = c[m.end():].strip()
            if rest and len(rest) <= 16 and units.canon(_unit_text(rest)) not in (None, "1"):
                c = c[:m.start()]
                break
    else:
        c = re.sub(r"/\s*[^/\s]{1,10}\s*$", " ", c)
    return snake(c)


# ============================================================================= tables
def expand_table_html(table_html: str) -> list:
    """Rows of an HTML table as a full grid: a cell with rowspan/colspan is repeated over every grid position it
    covers, so every row has the same number of cells."""
    grid: dict = {}
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", str(table_html), flags=re.S | re.I)
    for r, tr in enumerate(rows):
        c = 0
        for attrs, body in re.findall(r"<t[dh]([^>]*)>(.*?)</t[dh]>", tr, flags=re.S | re.I):
            while (r, c) in grid:
                c += 1
            rs = re.search(r"rowspan\s*=\s*[\"']?(\d+)", attrs, flags=re.I)
            cs = re.search(r"colspan\s*=\s*[\"']?(\d+)", attrs, flags=re.I)
            rs = max(1, min(int(rs.group(1)), 500)) if rs else 1
            cs = max(1, min(int(cs.group(1)), 100)) if cs else 1
            text = re.sub(r"<br\s*/?>", " ", body, flags=re.I)
            text = re.sub(r"<[^>]+>", "", text)
            text = re.sub(r"\s+", " ", html.unescape(text).replace("|", "/")).strip()
            for dr in range(rs):
                if r + dr >= len(rows):
                    break
                for dc in range(cs):
                    grid.setdefault((r + dr, c + dc), text)
            c += cs
    if not grid:
        return []
    nr = max(r for r, _ in grid) + 1
    nc = max(c for _, c in grid) + 1
    return [[grid.get((r, c), "") for c in range(nc)] for r in range(nr)]


def _cells(line: str) -> list:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _numeric(c: str) -> bool:
    return bool(re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?%?", c.strip()))


def count_rows(rows: list) -> tuple:
    """(header_rows, data_rows) of a list of cell lists: header = leading rows with under half numeric cells."""
    h = 0
    for cells in rows:
        filled = [c for c in cells if c]
        if filled and sum(_numeric(c) for c in filled) * 2 < len(filled):
            h += 1
        else:
            break
    return h, len(rows) - h


class PaperTable:
    def __init__(self, label: str, page, rows: list, units: Units | None, index: int):
        self.label, self.page, self.rows, self.index = label, page, rows, index
        self.header_rows, self.data_rows = count_rows(rows)
        self.ncols = max((len(r) for r in rows), default=0)
        self.headers = []
        for j in range(self.ncols):
            cells = []
            for r in rows[:self.header_rows]:
                c = r[j] if j < len(r) else ""
                if c and c not in cells:
                    cells.append(c)
            self.headers.append(cells)
        self.units = [header_unit(h, units) if units else None for h in self.headers]
        self.unit_table = units
        self.ncells = [[norm(c) for c in r] for r in rows]

    def name(self) -> str:
        return self.label or f"(unlabelled table on page {self.page})"

    def info(self) -> dict:
        return {"label": self.label, "page": self.page, "header_rows": self.header_rows, "data_rows": self.data_rows,
                "columns": self.ncols}

    def locate(self, quote: str) -> list:
        """Rows (indices) a quote spans: [[row, ...], ...] one list per occurrence.  The quote's cells must be
        consecutive cells of the grid; the first and last may be cut, unless the quote starts (ends) at a cell
        boundary ('| 2 | 7.5 | 300 |'): then that cell must be whole, so '| 2 |' never matches the cell '12'.  A
        quote of an HTML row with merged cells (fewer cells) matches as an ordered subsequence of one row."""
        raw = re.sub(r"</?tr[^>]*>", "", str(quote), flags=re.I).strip()
        start_b = raw.startswith("|") or bool(re.match(r"<t[dh]\b", raw, flags=re.I))
        end_b = raw.endswith("|") or bool(re.search(r"</t[dh]\s*>$", raw, flags=re.I))
        q = [c.strip() for c in norm(quote).split(" | ")]
        q = [c for c in q if c != ""]
        if not q:
            return []
        flat = [(r, c) for r, row in enumerate(self.ncells) for c in row if c != ""]
        occ = []
        n = len(q)

        def whole(cell, qc):
            return cell == qc or loose(cell) == loose(qc) or latexfree(cell) == latexfree(qc)

        for s in range(len(flat) - n + 1):
            ok = True
            for k in range(n):
                cell = flat[s + k][1]
                qc = q[k]
                if (k == 0 and start_b) or (k == n - 1 and end_b):
                    good = whole(cell, qc)
                elif n == 1:
                    good = qc in cell or loose(qc) in loose(cell) or latexfree(qc) in latexfree(cell)
                elif k == 0:
                    good = cell.endswith(qc) or loose(cell).endswith(loose(qc))
                elif k == n - 1:
                    good = cell.startswith(qc) or loose(cell).startswith(loose(qc))
                else:
                    good = whole(cell, qc)
                if not good:
                    ok = False
                    break
            if ok:
                occ.append(sorted({flat[s + k][0] for k in range(n)}))
        if occ or n < 2:
            return occ
        for r, row in enumerate(self.ncells):          # merged cells: an ordered subsequence of one row
            cells = [c for c in row if c != ""]
            i = 0
            for c in cells:
                if i < n and (c == q[i] or loose(c) == loose(q[i])):
                    i += 1
            if i == n:
                occ.append([r])
        return occ


def parse_pages(text: str, units: Units | None = None) -> tuple:
    """(pages {n: text}, tables [PaperTable], sections {key: text}) from pages.md."""
    pages = {}
    cur, buf = None, []
    lines = text.splitlines()
    for line in lines:
        m = _PAGE.search(line)
        if m:
            if cur is not None:
                pages[cur] = "\n".join(buf)
            cur, buf = int(m.group(1)), []
            continue
        buf.append(line)
    if cur is not None:
        pages[cur] = "\n".join(buf)
    tables = []
    page = None
    for i, line in enumerate(lines):
        m = _PAGE.search(line)
        if m:
            page = int(m.group(1))
        m = _TABLE_MARK.search(line)
        if not m:
            continue
        rows, j = [], i + 1
        while j < len(lines) and not lines[j].lstrip().startswith("|"):
            if _PAGE.search(lines[j]) or _TABLE_MARK.search(lines[j]) or j > i + 6:
                break
            j += 1
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            if not re.fullmatch(r"\|?[\s:|-]+\|?", lines[j].strip()):
                rows.append(_cells(lines[j]))
            j += 1
        label = re.sub(r"\s+", " ", m.group(1)).strip()
        tables.append(PaperTable(label, page, rows, units, len(tables)))
    return pages, tables, parse_sections(lines)


_PAGE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_TABLE_MARK = re.compile(r"<!--\s*table\s+label=\"([^\"]*)\"[^>]*-->")
_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+(.*\S)\s*$")
_HEAD_NUM = re.compile(r"^(?:sec(?:tion)?\.?\s*)?(\d+(?:\s*\.\s*\d+)*)\s*\.?(?:\s|$)", re.I)
_HEAD_APX = re.compile(r"^(appendix\s+[a-z0-9]+)\b", re.I)
_HEAD_END = re.compile(r"^(?:acknowledg|references|bibliography|nomenclature|declaration|credit author|"
                       r"data availability|conflict of interest|funding)", re.I)


def parse_sections(lines: list) -> dict:
    """{section key: text} from markdown headings: '6.1.2' spans to the next heading that is not one of its
    subsections; 'appendix a'; back matter (references, acknowledgements, ...) ends a section."""
    heads = []
    for i, line in enumerate(lines):
        m = _HEAD.match(line)
        if not m:
            continue
        t = m.group(1).strip()
        n = _HEAD_NUM.match(t)
        if n:
            heads.append((i, re.sub(r"\s+", "", n.group(1))))
            continue
        a = _HEAD_APX.match(t)
        if a:
            heads.append((i, re.sub(r"\s+", " ", a.group(1).lower())))
        elif _HEAD_END.match(t):
            heads.append((i, None))
    out = {}
    for k, (i, key) in enumerate(heads):
        if key is None:
            continue
        end = len(lines)
        for j, key2 in heads[k + 1:]:
            if key2 is not None and key2.startswith(key + "."):
                continue
            end = j
            break
        out[key] = (out[key] + "\n" if key in out else "") + "\n".join(lines[i:end])
    return out


_LOC_SEC = re.compile(r"(?:§\s*|\bsec(?:tion|t)?s?\.?\s*)(\d+(?:\.\d+)*)((?:\s*(?:,|and|&|/)\s*\d+(?:\.\d+)+)*)", re.I)
_LOC_APX = re.compile(r"\bappendix\s+([a-z0-9]+)\b", re.I)
_LOC_FIG = re.compile(r"\bfig(?:ure)?s?\.?\s*\d+", re.I)
_LOC_TABLE = re.compile(r"\btable\s+([a-z]?\d+[a-z]?)\b", re.I)


def locator_sections(locator: str) -> list:
    out = []
    for m in _LOC_SEC.finditer(str(locator or "")):
        out.append(m.group(1))
        out += re.findall(r"\d+(?:\.\d+)+", m.group(2) or "")
    out += ["appendix " + m.group(1).lower() for m in _LOC_APX.finditer(str(locator or ""))]
    return out


def tables_from_markdown(text: str, units: Units | None = None) -> list:
    """Fallback without pages.md: HTML tables in full.md labelled by a preceding 'Table N' line."""
    out = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "<table" not in line:
            continue
        label = ""
        for k in range(i - 1, max(-1, i - 8), -1):
            m = re.match(r"\s*(Table\s+[A-Za-z]?\d+[a-z]?)\b", lines[k])
            if m:
                label = m.group(1)
                break
        out.append(PaperTable(label, None, expand_table_html(line), units, len(out)))
    return out


class Paper:
    def __init__(self, paper_dir: Path, units: Units):
        paper_dir = Path(paper_dir)
        full = (paper_dir / "full.md").read_text(encoding="utf-8") if (paper_dir / "full.md").is_file() else ""
        ptxt = (paper_dir / "pages.md").read_text(encoding="utf-8") if (paper_dir / "pages.md").is_file() else ""
        if not full and not ptxt:
            raise FileNotFoundError(f"no full.md or pages.md in {paper_dir}")
        if ptxt:
            pages, self.tables, sections = parse_pages(ptxt, units)
        else:
            pages, self.tables, sections = {}, tables_from_markdown(full, units), parse_sections(full.splitlines())
        self.corpus = Corpus([full, ptxt], pages, sections)
        self.by_label = {}
        for t in self.tables:
            if t.label:
                self.by_label.setdefault(t.label.casefold(), t)

    def table(self, locator) -> PaperTable | None:
        m = _LOC_TABLE.search(str(locator or ""))
        return self.by_label.get(f"table {m.group(1)}".casefold()) if m else None

    def find_row(self, quote: str, locator=None) -> tuple:
        """(table, [rows], 'ok'|'none'|'ambiguous'|'multirow') for a table quote; the named table first."""
        named = self.table(locator)
        order = ([named] if named else []) + [t for t in self.tables if t is not named]
        for t in order:
            occ = t.locate(quote)
            if not occ:
                continue
            if len(occ) > 1 and len({tuple(o) for o in occ}) > 1:
                return t, occ, "ambiguous"
            return t, occ[0], ("ok" if len(occ[0]) == 1 else "multirow")
        return None, [], "none"


def load_paper(paper_dir: Path, units: Units | None = None) -> tuple:
    """(corpus, {label: table info}) for callers of the old interface."""
    p = Paper(paper_dir, units or Units(_default_file("units.v1.json")))
    return p.corpus, {t.label.casefold(): t.info() for t in p.tables if t.label}


# ============================================================================= walk
def iter_params(doc: dict):
    """{path, prm, inherited, carrier, table, family, row, field, scope, device} for every param."""
    nets = doc.get("networks") or {}
    for carrier in CARRIERS:
        net = nets.get(carrier) or {}
        if not isinstance(net, dict):
            continue
        for k, p in (net.get("global_parameters") or {}).items():
            yield {"path": f"networks.{carrier}.global_parameters.{k}", "prm": p, "inherited": None,
                   "carrier": carrier, "scope": "global", "field": k}
        for tname, tab in (net.get("tables") or {}).items():
            if not isinstance(tab, dict):
                continue
            base = f"networks.{carrier}.tables.{tname}"
            fam = table_family(carrier, tname, tab.get("element_type", ""))
            if isinstance(tab.get("count"), dict):
                yield {"path": f"{base}.count", "prm": tab["count"], "inherited": None, "carrier": carrier,
                       "scope": "count", "field": "count", "table": tname}
            for i, row in enumerate(tab.get("rows") or []):
                if not isinstance(row, dict):
                    continue
                for f, p in (row.get("fields") or {}).items():
                    yield {"path": f"{base}.rows[{i}].fields.{f}", "prm": p, "inherited": row.get("source"),
                           "carrier": carrier, "scope": "row", "table": tname, "family": fam, "row": i, "field": f}
    for i, dev in enumerate(doc.get("coupling_devices") or []):
        if not isinstance(dev, dict):
            continue
        for grp in ("connections", "parameters"):
            for k, p in (dev.get(grp) or {}).items():
                yield {"path": f"coupling_devices[{i}].{grp}.{k}", "prm": p, "inherited": dev.get("source"),
                       "carrier": CONNECTION_CARRIER.get(field_name(k, CONNECTION_FIELDS) or "") if
                       grp == "connections" else None, "scope": grp, "device": i, "field": k}
    for i, op in enumerate(doc.get("operating_points") or []):
        for k, p in ((op or {}).get("parameters") or {}).items():
            yield {"path": f"operating_points[{i}].parameters.{k}", "prm": p, "inherited": None, "scope": "operating",
                   "field": k}
    for k, p in ((doc.get("solver") or {}).get("parameters") or {}).items():
        yield {"path": f"solver.parameters.{k}", "prm": p, "inherited": None, "scope": "solver", "field": k}
    for i, r in enumerate(doc.get("reported_results") or []):
        if isinstance(r, dict) and isinstance(r.get("value"), dict):
            yield {"path": f"reported_results[{i}].value", "prm": r["value"], "inherited": None, "scope": "result",
                   "field": str(r.get("quantity") or "")}


def canonical_field(ctx: dict) -> str | None:
    f = ctx.get("field") or ""
    car = ctx.get("carrier")
    sc = ctx.get("scope")
    if sc == "global":
        return field_name(f, GLOBAL_FIELDS.get(car, ())) or snake(f)
    if sc == "row":
        fam = ctx.get("family")
        allowed = FAMILY_FIELDS.get(car, {}).get(fam, ()) if fam else \
            tuple({x for v in FAMILY_FIELDS.get(car, {}).values() for x in v})
        return field_name(f, allowed) or snake(f)
    if sc == "connections":
        return field_name(f, CONNECTION_FIELDS) or snake(f)
    if sc == "parameters":
        return field_name(f, DEVICE_FIELDS) or snake(f)
    if sc == "solver":
        return field_name(f, SOLVER_FIELDS) or snake(f)
    return snake(f)


# ============================================================================= validate
def validate(doc: dict, paper_dir, schema_path=None, units_path=None) -> dict:
    schema = json.loads(Path(schema_path or _default_file("paper_params.v1.schema.json")).read_text(encoding="utf-8"))
    units = Units(units_path or _default_file("units.v1.json"))
    paper = Paper(paper_dir, units)
    corpus = paper.corpus
    errors, warnings = [], []

    def err(path, code, msg):
        errors.append({"path": path, "code": code, "message": msg})

    def warn(path, code, msg):
        warnings.append({"path": path, "code": code, "message": msg})

    def emit(path, issues):
        for sev, code, msg in issues:
            (err if sev == "E" else warn)(path, code, msg)

    for p, m in schema_errors(doc, schema):
        err(p, "schema", m)
    if not isinstance(doc, dict):
        return _report(errors, warnings, {}, [], [], [], paper, {}, [], {}, {})
    stats = {"params": 0, "by_status": dict.fromkeys(STATUSES, 0), "by_source_kind": {},
             "quotes_checked": 0, "quote_levels": {"exact": 0, "loose": 0, "latex": 0}, "quotes_failed": 0,
             "numbers_checked": 0, "numbers_failed": 0, "cells_checked": 0, "cells_failed": 0,
             "strings_checked": 0, "strings_failed": 0, "expressions_checked": 0, "units_aliased": 0,
             "units_unknown": 0, "sections_checked": 0, "pages_checked": 0, "ocr_fixes": 0,
             "attributions_checked": 0, "single_ids_checked": 0}
    missing, candidates, figure_values, ocr_fixes = [], [], [], []
    quote_cache, quote_lengths, long_quotes, loc_checked = {}, [], {}, set()
    row_cache: dict = {}
    nets = doc.get("networks") or {}
    table_row_cache: dict = {}
    declared_text_reported: set = set()
    header_reported: set = set()
    devices = [d for d in doc.get("coupling_devices") or [] if isinstance(d, dict)]
    dev_words = {}
    for d in devices:
        lab, w = device_label(d.get("id"))
        dev_words.setdefault(w, []).append(lab)

    def table_row_of(q):
        """(table, rows, how) when a quote is (part of) a row of a paper table: two or more cells, found in a table;
        else None.  Such a quote is a table source whatever kind it declares."""
        if q in table_row_cache:
            return table_row_cache[q]
        hit = None
        if len([c for c in norm(q).split(" | ") if c.strip()]) >= 2:
            t, rows, how = paper.find_row(str(q))
            if how != "none":
                hit = (t, rows, how)
        table_row_cache[q] = hit
        return hit

    groups = _shared_groups(doc, iter_params(doc))

    def row_context(ctx, src):
        """(paper table, [grid row], columns map, how) for an element-table row field whose source (its own or the
        row's) is a table row; errors are reported once per row and source quote."""
        tab = (nets.get(ctx["carrier"]) or {}).get("tables", {}).get(ctx["table"]) or {}
        row = (tab.get("rows") or [])[ctx["row"]]
        st_ = tab.get("source_table") or {}
        cols = dict(st_.get("columns") or {})
        if src is not row.get("source") and src.get("column") is not None:
            cols[ctx["field"]] = src["column"]
        q = str(src.get("quote") or "")
        key = (ctx["carrier"], ctx["table"], ctx["row"], q)
        if key in row_cache:
            t, rows, how = row_cache[key]
            return t, rows, cols, how
        loc = st_.get("locator") or src.get("locator")
        t, rows, how = paper.find_row(q, loc)
        row_cache[key] = (t, rows, how)
        base = f"networks.{ctx['carrier']}.tables.{ctx['table']}.rows[{ctx['row']}]"
        if how == "none":
            err(base, "row_not_in_table", "the row's quote is not a row of any table of the paper "
                "(quote the whole row as printed in paper/pages.md)")
        elif how == "ambiguous":
            err(base, "row_quote_ambiguous", f"the quote matches several rows of {t.name()}: quote the whole row")
        elif how == "multirow":
            err(base, "row_quote_spans_rows", f"the quote spans rows {rows} of {t.name()}: quote one row")
        else:
            named = paper.table(loc)
            if named is not None and named is not t:
                warn(base, "table_label_mismatch", f"the row is in {t.name()}, not in {named.name()}")
            idkey = (ctx["carrier"], ctx["table"], ctx["row"])
            if idkey not in row_cache:
                row_cache[idkey] = True
                _check_row_id(row, t, rows[0], st_.get("columns") or {}, base, err)
        return t, rows, cols, how

    for ctx in iter_params(doc):
        path, prm, inherited = ctx["path"], ctx["prm"], ctx["inherited"]
        if not isinstance(prm, dict) or prm.get("status") not in STATUSES:
            continue                                   # the schema check reported it
        st = prm["status"]
        stats["params"] += 1
        stats["by_status"][st] += 1
        val = prm.get("value")
        vals = val if isinstance(val, list) else [val]
        nums = [as_number(v) for v in vals]
        numeric = val is not None and len(vals) > 0 and all(n is not None for n in nums)
        cf = canonical_field(ctx)
        # units
        u = prm.get("unit")
        ucanon = None
        if numeric and st != "missing":
            if u is None:
                if cf not in NODE_REF_FIELDS and not re.search(
                        r"(^|_)(id|ids|node|nodes|bus|buses|from|to|index|number|no|count|iterations?)(_|$)|slack",
                        str(ctx.get("field") or "")):
                    warn(path, "unit_null", "numeric value without a unit (use \"1\" if dimensionless)")
            else:
                ucanon = units.canon(u)
                if ucanon is None:
                    stats["units_unknown"] += 1
                    err(path, "unit_unknown", f"unit {u!r} is not in units.v1.json")
                elif ucanon != u:
                    stats["units_aliased"] += 1
        elif u not in (None, "") and not numeric and val is not None and st != "missing":
            warn(path, "unit_on_text", f"text value with unit {u!r}")
        if ucanon and st in ("extracted", "derived", "candidate"):
            _field_unit_checks(path, cf, ctx.get("carrier"), nums, ucanon, units, err)
        src = prm.get("source") or inherited
        if st in ("extracted", "derived") and val is not None and not numeric and _numeric_field(ctx, cf) and \
                not (isinstance(val, list) and all(as_number(v) is not None for v in val)):
            err(path, "text_in_numeric_field", f"{cf} is a number but the value is {val!r}: give the printed number "
                "or mark the value missing (with where_to_find) and explain in a note")
        if st in ("extracted", "derived"):
            if not src:
                err(path, "no_source", f"{st} value without a source (own or the row's)")
                continue
            kind = src.get("kind")
            stats["by_source_kind"][kind] = stats["by_source_kind"].get(kind, 0) + 1
            if kind == "reference" and st == "extracted":
                err(path, "extracted_from_reference", "a value taken from another document is a candidate, not extracted")
            q = src.get("quote")
            if kind == "figure":
                _figure_rules(path, prm, src, st, corpus, err, figure_values)
                continue
            if kind in QUOTED_KINDS:
                if not q or not str(q).strip():
                    err(path, "no_quote", f"{kind} source without a quote")
                    continue
                if q not in quote_cache:
                    quote_cache[q] = corpus.match(q)
                    ql = len(norm(q))
                    quote_lengths.append(ql)
                    if ql > LONG_QUOTE_CHARS:
                        long_quotes[q] = {"path": path, "length": ql, "params": 0,
                                          "shortest": _shortest_span(q, nums if numeric else None, vals)}
                if q in long_quotes:
                    long_quotes[q]["params"] += 1
                lvl = quote_cache[q]
                stats["quotes_checked"] += 1
                if lvl is None:
                    stats["quotes_failed"] += 1
                    err(path, "quote_not_found", f"quote not found in the MinerU text: {str(q)[:120]!r}")
                    continue
                stats["quote_levels"][lvl] += 1
                lk = (q, src.get("page"), src.get("locator"))
                if lk not in loc_checked:
                    loc_checked.add(lk)
                    _quote_locators(path, q, src, corpus, stats, err)
                if len(norm(q)) < MIN_QUOTE_CHARS and kind != "table":
                    warn(path, "quote_short", f"quote shorter than {MIN_QUOTE_CHARS} characters proves little")
                # a quote that is a table row is a table source, whatever kind it declares: the row, cell, id and
                # header-unit checks apply to it
                kind_eff = kind
                if kind != "table":
                    hit = table_row_of(q)
                    if hit is not None:
                        kind_eff = "table"
                        where = path if (ctx["scope"] != "row" or src is prm.get("source")) else \
                            f"networks.{ctx['carrier']}.tables.{ctx['table']}.rows[{ctx['row']}]"
                        if (where, q) not in declared_text_reported:
                            declared_text_reported.add((where, q))
                            err(where, "table_row_declared_as_text", f"the quote is a row of {hit[0].name()} but the "
                                f"source kind is {kind!r}: a table row is source kind 'table' (its values are checked "
                                "against the row's cells, the row id against the id cell, units against the header)")
                # evidence: the cell of a table row, else the quote
                evidence, cell_ctx = q, None
                if kind_eff == "table":
                    if ctx["scope"] == "row":
                        t, gr, cols, how = row_context(ctx, src)
                        if how != "ok":
                            continue
                        col, why = _resolve_column(ctx["field"], cf, cols, t)
                        if col is None:
                            err(path, "column_unmapped", why)
                            continue
                        allowed = FAMILY_FIELDS.get(ctx["carrier"], {}).get(ctx.get("family"), ())
                        hf = column_header_field(t, col, allowed) if allowed and cf in allowed else None
                        hk = (ctx["carrier"], ctx["table"], ctx["field"], col)
                        if hf and hf != cf and {hf, cf} not in SAME_FIELD_PAIRS and hk not in header_reported:
                            header_reported.add(hk)
                            err(f"networks.{ctx['carrier']}.tables.{ctx['table']}.source_table.columns",
                                "column_header_mismatch", f"field {ctx['field']!r} ({cf}) is mapped to column {col + 1}, "
                                f"whose header {' / '.join(t.headers[col])!r} of {t.name()} names {hf}")
                        evidence = t.rows[gr[0]][col] if col < len(t.rows[gr[0]]) else ""
                        cell_ctx = (t, col)
                    else:
                        t, rows, how = paper.find_row(str(q), src.get("locator"))
                        col = src.get("column")
                        if how in ("ok", "multirow") and col is not None:
                            ci, why = _resolve_column(ctx["field"], cf, {ctx["field"]: col}, t)
                            if ci is None:
                                err(path, "column_unmapped", why)
                                continue
                            evidence = " | ".join(t.rows[r][ci] for r in rows if ci < len(t.rows[r]))
                            cell_ctx = (t, ci)
                        elif how in ("ok", "multirow"):
                            evidence = " | ".join(c for r in rows for c in t.rows[r])
                if cell_ctx is not None and ucanon:
                    hu = cell_ctx[0].units[cell_ctx[1]]
                    if hu and not _unit_matches_header(ucanon, hu, st, units):
                        err(path, "unit_header_mismatch", f"unit {u!r} but the column header "
                            f"{' / '.join(cell_ctx[0].headers[cell_ctx[1]])!r} of {cell_ctx[0].name()} prints {hu!r}"
                            + (" (a converted value is 'derived')" if st == "extracted" else ""))
                if cell_ctx is not None:
                    stats["cells_checked"] += 1
                if numeric and st == "extracted":
                    qn = numbers_in(evidence)
                    for v in nums:
                        stats["numbers_checked"] += 1
                        hit = number_in(v, qn)
                        if hit is None:
                            stats["numbers_failed"] += 1
                            if cell_ctx is not None:
                                stats["cells_failed"] += 1
                                err(path, "value_not_in_cell", f"value {v:g} is not the cell {evidence!r} of column "
                                    f"{' / '.join(cell_ctx[0].headers[cell_ctx[1]]) or cell_ctx[1] + 1!r} "
                                    f"of {cell_ctx[0].name()}")
                            else:
                                err(path, "value_not_in_quote", f"value {v:g} does not occur in its quote "
                                    f"{str(q)[:100]!r} (citation markers and figure/table/equation numbers do not "
                                    "count; a converted or corrected value is 'derived')")
                        elif hit == "sign":
                            warn(path, "sign_differs", f"only |{v:g}| occurs in the quote (sign convention?)")
                    if ucanon and cell_ctx is None:
                        _quote_power_unit(path, ucanon, q, units, err, nums[0] if len(nums) == 1 else None)
                        if len(nums) == 1:
                            _quote_unit(path, ucanon, q, nums[0], units, err)
                elif st == "extracted" and val is not None and not isinstance(val, bool):
                    for v in vals:
                        if isinstance(v, str) or as_number(v) is None:
                            stats["strings_checked"] += 1
                            if not string_in(str(v), evidence):
                                stats["strings_failed"] += 1
                                err(path, "string_not_in_quote", f"value {v!r} does not occur in its "
                                    f"{'cell' if cell_ctx else 'quote'} {str(evidence)[:100]!r}")
                if st == "derived" and numeric:
                    stats["expressions_checked"] += 1
                    if not prm.get("expression"):
                        err(path, "derived_without_expression", "a numeric derived value needs an `expression` "
                            "that evaluates to it from printed numbers (a printed literal for an OCR repair)")
                    elif len(nums) != 1:
                        err(path, "expression_mismatch", "an expression gives one number, the value is a list")
                    else:
                        issues, ocr = check_expression(val, str(prm["expression"]), evidence)
                        emit(path, issues)
                        if ocr:
                            stats["ocr_fixes"] += 1
                            ocr_fixes.append(dict(ocr, path=path))
                # a quote that gives one field for several elements: the value must be this element's
                if cell_ctx is None and st == "extracted" and val is not None and not isinstance(val, list) \
                        and path in groups["member"]:
                    own, labels, gvals = groups["member"][path]
                    vkind = "number" if numeric else ("id" if cf in NODE_REF_FIELDS else "string")
                    stats["attributions_checked"] += 1
                    code, msg = attribute(val, vkind, own, labels, q, gvals)
                    if code:
                        err(path, code, msg)
                # one node/bus id taken from a quote that names several
                if cell_ctx is None and st == "extracted" and val is not None and not isinstance(val, list) \
                        and cf in CONNECTION_FIELDS + ("slack_node", "slack_bus") \
                        and ctx["scope"] in ("connections", "global"):
                    _single_id_check(path, ctx, cf, val, q, doc, dev_words, err, stats)
            elif kind not in ("reference",):
                err(path, "source_kind", f"unsupported source kind {kind!r}")
            if st == "derived" and numeric and kind not in QUOTED_KINDS:
                stats["expressions_checked"] += 1
                if not prm.get("expression"):
                    err(path, "derived_without_expression", "a numeric derived value needs an `expression` "
                        f"whatever its source kind ({kind!r}); a value that another document states is a candidate")
                elif kind == "reference":
                    if bare_literal(str(prm["expression"])) is not None:
                        err(path, "derived_literal_from_reference", "an expression that is just the number states "
                            "another document's value: that is a candidate (with a note), not derived")
                    issues, _ = check_expression(val, str(prm["expression"]), str(q or ""))
                    emit(path, [i for i in issues if i[1] in ("expression_invalid", "expression_mismatch",
                                                             "expression_rounded")])
        elif st == "candidate":
            loc = str((src or {}).get("locator") or "")
            fig = (src or {}).get("kind") == "figure" or bool(_LOC_FIG.search(loc))
            candidates.append({"path": path, "value": val, "unit": u, "note": prm.get("note"),
                               "source_kind": (src or {}).get("kind"), "figure": fig})
            if val is None:
                warn(path, "candidate_without_value", "a candidate without a value: use status missing")
            if (src or {}).get("kind") == "figure":
                _figure_rules(path, prm, src, st, corpus, err, figure_values)
            elif fig:                                   # a figure value, whatever kind it declares
                figure_values.append({"path": path, "value": val, "unit": u, "status": st, "locator": loc,
                                      "declared_kind": (src or {}).get("kind")})
            cq = (src or {}).get("quote")
            if cq and (src or {}).get("kind") in QUOTED_KINDS and corpus.match(cq) is None:
                err(path, "quote_not_found", f"candidate quote not found in the MinerU text: {str(cq)[:120]!r}")
        elif st == "missing":
            missing.append({"path": path, "where_to_find": prm.get("where_to_find") or []})
            if not prm.get("where_to_find"):
                warn(path, "missing_without_where", "missing value without where_to_find (or a `missing` list entry)")
            why = _printed_but_missing(ctx, cf, doc, paper, groups, units, table_row_of)
            if why:
                err(path, "missing_but_printed", why)
    for q, info in long_quotes.items():
        warn(info["path"], "quote_long", f"quote of {info['length']} characters (used by {info['params']} value(s)); "
             f"prefer the shortest span that holds the value" +
             (f", e.g. {info['shortest'][:160]!r}" if info.get("shortest") else ""))
    table_report = _table_checks(doc, paper, err, warn)
    topo = _topology_checks(doc, err, warn)
    coverage = _coverage_checks(doc, stats, err, warn)
    used = _tables_used(doc, paper)
    for t in paper.tables:
        if t.data_rows >= 3 and t.index not in used:
            warn("networks", "table_unused", f"{t.name()} ({t.data_rows} data rows) is cited by no value")
    # missing list vs in-place missing params
    listed = {str(m.get("parameter")) for m in doc.get("missing") or [] if isinstance(m, dict)}
    for m in missing:
        if m["path"] not in listed and not m["where_to_find"]:
            warn(m["path"], "missing_not_listed", "missing param neither listed in `missing` nor with where_to_find")
    inplace = {m["path"]: m for m in missing}
    for m in doc.get("missing") or []:
        if not isinstance(m, dict) or m.get("status") != "missing":
            continue
        if m.get("parameter") in inplace:
            inplace[m["parameter"]]["listed"] = True
        else:
            missing.append({"path": m.get("parameter"), "where_to_find": m.get("where_to_find") or [], "listed": True})
    return _report(errors, warnings, stats, table_report, missing, candidates, paper, coverage, figure_values,
                   topo, _quote_stats(quote_lengths), ocr_fixes)


def _report(errors, warnings, stats, table_report, missing, candidates, paper, coverage, figure_values, topo,
            quote_stats=None, ocr_fixes=()):
    return {"validator": VALIDATOR_VERSION, "ok": not errors, "n_errors": len(errors), "n_warnings": len(warnings),
            "errors": errors, "warnings": warnings, "stats": dict(stats, quote_length=quote_stats or {}),
            "tables": table_report, "paper_tables": [t.name() for t in paper.tables], "coverage": coverage,
            "topology": topo, "figure_values": figure_values, "ocr_fixes": list(ocr_fixes),
            "missing": missing, "candidates": candidates}


def _quote_stats(lengths: list) -> dict:
    if not lengths:
        return {"n": 0}
    s = sorted(lengths)
    return {"n": len(s), "min": s[0], "median": s[len(s) // 2], "p90": s[min(len(s) - 1, int(0.9 * len(s)))],
            "max": s[-1], "over_400": sum(1 for x in s if x > LONG_QUOTE_CHARS)}


def _shortest_span(q: str, nums, vals) -> str | None:
    """The shortest sentence or table row of a long quote that still holds the value(s)."""
    parts = re.split(r"(?<=[.;])\s+(?=[A-Z(\[$\\])|\n+", str(q))
    best = None
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if nums:
            pn = numbers_in(p)
            if not all(n is not None and number_in(n, pn) for n in nums):
                continue
        elif vals and not all(v is None or string_in(str(v), p) for v in vals):
            continue
        if best is None or len(p) < len(best):
            best = p
    return best if best and len(best) < len(str(q)) else None


def _quote_locators(path, q, src, corpus, stats, err):
    pg = src.get("page")
    if pg and corpus.pages:
        on = corpus.pages_of(q)
        stats["pages_checked"] += 1
        if on and pg not in on:
            err(path, "page_mismatch", f"quote is on page(s) {on}, not {pg} (PDF page of the <!-- page N --> markers)")
    secs = [s for s in locator_sections(src.get("locator")) if s in corpus.sections]
    if secs:
        stats["sections_checked"] += 1
        if not any(_contains(corpus.sections[s], q) for s in secs):
            where = corpus.sections_of(q)
            err(path, "locator_section_mismatch", f"locator {src.get('locator')!r}: the quote is not in section(s) "
                f"{secs}" + (f" but in {where[:4]}" if where else ""))


def _figure_rules(path, prm, src, st, corpus, err, figure_values):
    loc = str(src.get("locator") or "")
    if not _LOC_FIG.search(loc):
        err(path, "figure_locator", f"a figure source needs a figure locator such as 'Fig. 5' (got {loc!r})")
    if st in ("extracted", "derived"):
        err(path, "figure_value_not_candidate", "a value read from a figure is reported as a `candidate` (with a "
            "note), never extracted or derived: the validator cannot check it against the text")
    q = src.get("quote")
    if q and corpus.match(q) is None:
        err(path, "quote_not_found", f"figure quote (caption/label) not found: {str(q)[:120]!r}")
    figure_values.append({"path": path, "value": prm.get("value"), "unit": prm.get("unit"), "status": st,
                          "locator": loc})


def _field_unit_checks(path, cf, carrier, nums, ucanon, units, err):
    dim = units.canonical[ucanon]["dim"]
    if cf in ELECTRIC_POWER_FIELDS and dim == "thermal_power":
        err(path, "unit_field_dimension", f"{cf} is an electric power but the unit {ucanon!r} is thermal")
    if cf in THERMAL_POWER_FIELDS and dim == "electric_power":
        err(path, "unit_field_dimension", f"{cf} is a thermal power but the unit {ucanon!r} is electric")
    rule = PLAUSIBLE.get((carrier, cf)) or PLAUSIBLE.get((None, cf))
    if not rule:
        return
    rdim, lo, hi = rule
    if rdim is not None and dim != rdim:
        if cf in LOOSE_DIM_FIELDS or (rdim == "dimensionless" and dim == "per_unit"):
            return
        err(path, "unit_field_dimension", f"{cf} needs a {rdim} unit, not {ucanon!r} ({dim})")
        return
    for n in nums:
        if n is None:
            continue
        b = units.to_base(n, ucanon)
        if b is not None and not (lo <= abs(b) <= hi) and not (b == 0 and lo <= 0):
            err(path, "implausible_magnitude", f"{n:g} {ucanon} is outside the plausible range of {cf} "
                f"({lo:g}..{hi:g} in base units): wrong unit (m vs km, mm vs m, MW vs kW)?")


def _unit_matches_header(ucanon: str, hu: str, st: str, units: Units) -> bool:
    if ucanon == hu:
        return True
    a, b = units.canonical[ucanon], units.canonical[hu]
    if st == "extracted":                          # same number: only a refinement of a generic power unit
        return b["dim"] == "power" and a["dim"] in ("electric_power", "thermal_power") and a["factor"] == b["factor"]
    return units.dims_compatible(a["dim"], b["dim"])


def _quote_power_unit(path, ucanon, q, units, err, value=None):
    dim = units.canonical[ucanon]["dim"]
    marks = power_markers(q, value)
    if dim == "thermal_power" and marks == {"electric"}:
        err(path, "unit_contradicts_quote", f"unit {ucanon!r} is thermal but the quote prints an electric power unit")
    if dim == "electric_power" and marks == {"thermal"}:
        err(path, "unit_contradicts_quote", f"unit {ucanon!r} is electric but the quote prints a thermal power unit "
            "(a corrected unit is 'derived', with a conflict)")


def _quote_unit(path, ucanon, q, value, units, err):
    """E the unit printed right after the value is another unit of the same dimension ('5 kV' given as V,
    '95 °C' as K, '12%' as '1'); electric vs thermal power is _quote_power_unit's."""
    a = units.canonical[ucanon]
    powers = ("electric_power", "thermal_power")
    for pu in sorted(printed_units(q, value, units)):
        if pu == ucanon:
            continue
        b = units.canonical[pu]
        if not units.dims_compatible(a["dim"], b["dim"]) or a["factor"] == b["factor"] and \
                (a["dim"] == "power" or b["dim"] == "power"):
            continue                                   # another quantity, or MW printed for MWe/MWth (and back)
        if a["dim"] in powers and b["dim"] in powers and a["dim"] != b["dim"]:
            continue
        err(path, "unit_contradicts_quote", f"unit {ucanon!r} but the quote prints {value:g} {pu} (a converted value "
            "is 'derived', with an expression)")
        return


def _numeric_field(ctx, cf) -> bool:
    """A vocabulary field whose value is a number (not text or an id)."""
    if not cf or cf in TEXT_FIELDS:
        return False
    sc, car = ctx.get("scope"), ctx.get("carrier")
    if sc == "row":
        fam = ctx.get("family")
        return bool(fam) and cf in FAMILY_FIELDS.get(car, {}).get(fam, ())
    if sc == "global":
        return cf in GLOBAL_FIELDS.get(car, ())
    if sc == "parameters":
        return cf in DEVICE_FIELDS
    return False


_OP_DEVICE = re.compile(r"((?:source|chp|unit|gen|generator|g|p2g|compressor|boiler|hp|eb)_?(\d+|[ivx]+))_(.+)")


def element_label(ctx: dict, doc: dict) -> str | None:
    """The canonical id of the element a param belongs to (row id, device label, the device named in an
    operating-point parameter name, a result's element), or None for globals."""
    sc = ctx.get("scope")
    try:
        if sc == "row":
            row = doc["networks"][ctx["carrier"]]["tables"][ctx["table"]]["rows"][ctx["row"]]
            return canon_id(row["id"]) if row.get("id") is not None else None
        if sc in ("connections", "parameters"):
            return device_label(doc["coupling_devices"][ctx["device"]].get("id"))[0]
    except (KeyError, IndexError, TypeError):
        return None
    if sc == "operating":
        m = _OP_DEVICE.fullmatch(snake(ctx.get("field") or ""))
        return canon_id(m.group(2)) if m else None
    if sc == "result":
        r = (doc.get("reported_results") or [])[int(re.search(r"\[(\d+)\]", ctx["path"]).group(1))]
        el = str((r or {}).get("element") or "")
        m = re.search(r"\[([^\[\]]+)\]\s*$", el)
        if m:
            return device_label(m.group(1))[0] if re.search(r"[a-z]", canon_id(m.group(1))) else canon_id(m.group(1))
        return device_label(el)[0] if el and el.lower() not in ("system", "total", "network") else None
    return None


def _shared_groups(doc: dict, ctxs) -> dict:
    """Quotes that give one field for several elements (the same quote cited by the same field of two or more
    elements): {"member": {path: (own label, {labels})}, "quote_labels": {normalised quote: {labels}}}."""
    by: dict = {}
    for ctx in ctxs:
        prm = ctx["prm"]
        if not isinstance(prm, dict) or prm.get("status") not in ("extracted", "derived"):
            continue
        src = prm.get("source") or ctx.get("inherited") or {}
        q = src.get("quote") if isinstance(src, dict) else None
        if not q:
            continue
        lab = element_label(ctx, doc)
        if lab is None:
            continue
        if ctx["scope"] == "operating":
            m = _OP_DEVICE.fullmatch(snake(ctx.get("field") or ""))
            f = field_name(m.group(3), DEVICE_FIELDS) or snake(m.group(3))
        else:
            f = canonical_field(ctx)
        by.setdefault((norm(q), ctx["scope"] if ctx["scope"] in ("row", "result") else "device", f), []).append(
            (ctx["path"], lab, prm.get("value")))
    member, quote_labels = {}, {}
    for (nq, _, _), lst in by.items():
        labs = {lab for _, lab, _ in lst}
        if len(labs) >= 2:
            vals = [v for _, _, v in lst if v is not None and not isinstance(v, (list, dict))]
            for p, lab, _ in lst:
                member[p] = (lab, labs, vals)
            quote_labels.setdefault(nq, set()).update(labs)
    return {"member": member, "quote_labels": quote_labels}


_CARRIER_WORDS = {"electric": ("electric", "electricity", "power", "electrical"), "gas": ("gas",),
                  "heat": ("heat", "thermal", "heating"), "cold": ("cold", "cooling")}


def _device_mentions(t: str, dev_id, key: str, unique_word: bool) -> list:
    lab, word = device_label(dev_id)
    out = []
    if word and lab != word:
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(word) + r"s?\s*(?:no\.?\s*|#\s*)?_?\s*" + re.escape(lab)
                             + r"(?![0-9a-z])", t):
            out.append({"start": m.start(), "end": m.end(), "id": key, "how": "word", "word": word, "at": m.start()})
    if not out and word and (unique_word or lab == word):
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(word) + r"s?(?![a-z0-9])", t):
            out.append({"start": m.start(), "end": m.end(), "id": key, "how": "word", "word": word, "at": m.start()})
    return out


def _single_id_check(path, ctx, cf, val, q, doc, dev_words, err, stats):
    """A device connection or a slack node/bus taken from a quote that names several node/bus ids: the quote must
    give this id to this device (or to the slack)."""
    t = attrib_text(q)
    car = CONNECTION_CARRIER.get(cf) or ctx.get("carrier")
    excl = tuple(w for c, ws in _CARRIER_WORDS.items() if c != car for w in ws)
    cands = node_candidates(t, excl)
    ids = sorted({m["id"] for m in cands}, key=_idsort)
    if len(ids) < 2:
        return
    stats["single_ids_checked"] += 1
    v = canon_id(val)
    if ctx["scope"] == "global":
        keys = [m.start() for m in _SLACK_WORD.finditer(t)]
        if not keys:
            err(path, "value_not_attributed", f"the quote names several nodes/buses ({ids}) but no slack: quote the "
                "sentence that names the slack")
            return
        best = min(cands, key=lambda m: min(abs(m["start"] - k) for k in keys))
        if best["id"] != v:
            err(path, "value_not_attributed", f"the node/bus next to 'slack' in the quote is {best['id']}, not {v}")
        return
    devs = [d for d in doc.get("coupling_devices") or [] if isinstance(d, dict)]
    me = devs[ctx["device"]] if ctx.get("device") is not None and ctx["device"] < len(devs) else {}
    lab, word = device_label(me.get("id"))
    own = _device_mentions(t, me.get("id"), "self", len(dev_words.get(word, [])) == 1)
    if not own:
        err(path, "value_not_attributed", f"the quote names several nodes/buses ({ids}) but not this device "
            f"({me.get('id')!r}): which one it connects to is not stated there (a figure-only connection is missing "
            "or a candidate)")
        return
    ms = list(own)
    for i, d in enumerate(devs):
        if d is not me:
            w = device_label(d.get("id"))[1]
            ms += _device_mentions(t, d.get("id"), f"dev{i}", len(dev_words.get(w, [])) == 1)
    ms.sort(key=lambda x: x["start"])
    # the node/bus named nearest to this device (before or after it), and nearer to it than to any other device
    best, bd = None, None
    for c in cands:
        d_own = min(abs(c["start"] - m["start"]) for m in own)
        d_oth = min([abs(c["start"] - m["start"]) for m in ms if m["id"] != "self"] or [10 ** 9])
        if d_own <= d_oth and (bd is None or d_own < bd):
            best, bd = c, d_own
    if best is None or best["id"] != v:
        err(path, "value_not_attributed", f"the quote does not give node/bus {v} to {me.get('id')!r}: the id named "
            f"next to it is {best['id'] if best else None} (quote the span that connects the device to its node)")


def _printed_in_segment(q, label, groups, cf, units) -> str | None:
    dims = FIELD_DIMS.get(cf)
    labels = groups["quote_labels"].get(norm(q))
    if not dims or not labels or label not in labels:
        return None
    t = attrib_text(q)
    ms = [m for m in id_mentions(t) if m["id"] in labels]
    if label not in {m["id"] for m in ms}:
        return None
    layout, got = own_values(t, ms, label, labels)
    for a, b, x in got:
        uu = unit_at(t, b, units)
        if uu and units.canonical[uu]["dim"] in dims:
            return (f"the quote {str(q)[:80]!r} prints {x:g} {uu} for this element ({label}): a printed value is "
                    "extracted, not missing")
    return None


def _printed_but_missing(ctx, cf, doc, paper, groups, units, table_row_of) -> str | None:
    """Why a `missing` value is printed after all: its cell in the table row the element quotes holds a number, or
    a quote cited by the element gives this element a number in a unit of the field's dimension."""
    sc = ctx.get("scope")
    if sc == "row":
        try:
            tab = doc["networks"][ctx["carrier"]]["tables"][ctx["table"]]
            row = tab["rows"][ctx["row"]]
        except (KeyError, IndexError, TypeError):
            return None
        quotes = []
        for s_ in [row.get("source"), ctx["prm"].get("source")] + \
                [p.get("source") for k, p in (row.get("fields") or {}).items() if k != ctx["field"] and isinstance(p, dict)]:
            if isinstance(s_, dict) and s_.get("quote"):
                quotes.append(str(s_["quote"]))
        label = canon_id(row["id"]) if row.get("id") is not None else None
        cols = dict((tab.get("source_table") or {}).get("columns") or {})
        for q in dict.fromkeys(quotes):
            hit = table_row_of(q)
            if hit is not None:
                t, rows, how = hit
                if how != "ok":
                    continue
                col, _ = _resolve_column(ctx["field"], cf, cols, t)
                if col is None:
                    continue
                cell = t.rows[rows[0]][col] if col < len(t.rows[rows[0]]) else ""
                if as_number(re.sub(r"(?<=\d),(?=\d{3}\b)", "", cell)) is not None:
                    return (f"the row's quote is a row of {t.name()} whose cell in column {col + 1} "
                            f"({' / '.join(t.headers[col])}) prints {cell!r}: a printed value is extracted, not missing "
                            "(record a conflict when the paper contradicts it)")
            elif label is not None:
                msg = _printed_in_segment(q, label, groups, cf, units)
                if msg:
                    return msg
        return None
    if sc in ("parameters", "connections"):
        try:
            dev = doc["coupling_devices"][ctx["device"]]
        except (KeyError, IndexError, TypeError):
            return None
        quotes = [str((dev.get("source") or {}).get("quote") or "")]
        for grp in ("parameters", "connections"):
            for k, p in (dev.get(grp) or {}).items():
                if k != ctx["field"] and isinstance(p, dict) and isinstance(p.get("source"), dict):
                    quotes.append(str(p["source"].get("quote") or ""))
        label = device_label(dev.get("id"))[0]
        for q in dict.fromkeys(x for x in quotes if x):
            msg = _printed_in_segment(q, label, groups, cf, units)
            if msg:
                return msg
    return None


# ============================================================================= printed units, attribution
def _value_rx(v: float) -> str | None:
    """Regex for a number as it may be printed (trailing zeros, thousands separators), or None."""
    s = f"{abs(float(v)):.10g}"
    if "e" in s:
        return None
    ip, _, fp = s.partition(".")
    if len(ip) > 3:
        groups = []
        while len(ip) > 3:
            groups.insert(0, ip[-3:])
            ip = ip[:-3]
        ipat = re.escape(ip) + "".join(r"[, ]?" + g for g in groups)
    else:
        ipat = re.escape(ip)
    fpat = (r"\." + re.escape(fp) + r"0*") if fp else r"(?:\.0+)?"
    return r"(?<![\d.])-?" + ipat + fpat + r"(?![\d])"


def unit_at(t: str, pos: int, units: Units) -> str | None:
    """The canonical unit printed right after position `pos` of an attribution text (casefolded), or None."""
    s = t[pos:pos + 24]
    s = re.sub(r"^[\s~\\,]*", "", s)
    m = re.match(r"\S{1,16}", s)
    if not m:
        return None
    tok = m.group(0)
    for n in range(len(tok), 0, -1):
        cand = tok[:n]
        nxt = tok[n] if n < len(tok) else " "
        if re.match(r"[a-z]", nxt) or not re.match(r"[a-zµμω°%£$€]", cand):
            continue
        u = units.canon_ci(cand.rstrip(",.;:)]|") or cand) if cand.rstrip(",.;:)]|") else None
        if u and u != "1":
            return u
    return None


def printed_units(text: str, value: float, units: Units) -> set:
    """Canonical units printed right after `value` in a quote ('5 kV' -> {kV}, '1 . 5 \\mathrm{MW}_e' -> {MWe})."""
    rx = _value_rx(value)
    if rx is None:
        return set()
    t = attrib_text(text)
    return {u for m in re.finditer(rx, t) for u in [unit_at(t, m.end(), units)] if u}


_ELEM_WORDS = (r"(?:sources?|nodes?|bus(?:bar)?s?|loads?|units?|chps?|generators?|gens?|pipes?|lines?|"
               r"branch(?:es)?|compressors?|devices?|plants?|substations?|consumers?|feeders?|transformers?|"
               r"turbines?|boilers?|engines?)")
_NODE_WORDS = re.compile(r"^(?:nodes?|bus(?:bar)?s?)$")
_ID_TOKEN = r"(?:\d+|[ivxl]+)"
_LIST_ID = re.compile(r"(?<![0-9])(" + _ELEM_WORDS + r")\s*(?:no\.?\s*|#\s*)?(" + _ID_TOKEN + r")(?![0-9a-z])"
                      r"((?:\s*(?:,|and|&|or|/)\s*(?:" + _ELEM_WORDS + r"\s*)?" + _ID_TOKEN + r"(?![0-9a-z]))*)")
_SUB_ID = re.compile(r"_\{?\s*(" + _ID_TOKEN + r")(?![0-9a-z])")
_SLACK_WORD = re.compile(r"slack|swing|reference|balanc|grid")
_RESPECTIVELY = re.compile(r"\brespectively\b")


def attrib_text(text) -> str:
    """Normalised quote for attribution: citations removed, math compacted (MinerU spaces the characters of math:
    'P _ {i v} = 1 . 5' -> 'p_iv=1.5'), prose words kept apart."""
    t = re.sub(r"<sup>\s*([^<]{1,6})\s*</sup>", r"\1", str(text))
    t = strip_refs(norm(t))
    mc = mathcompact(t)
    if mc is not None:
        t = mc
    elif re.search(r"\\[a-z]+|[_^] ?\{", t):
        t = latexfree(t)
    return strip_refs(t)


def id_mentions(t: str) -> list:
    """[{start, end, id, how, word}] of element ids an attribution text names: 'Plant 2', 'node 12', the list
    'nodes 3, 12 and 20', subscripts 'p_iv', '|v_2,g|'."""
    out = []
    for m in _LIST_ID.finditer(t):
        out.append({"start": m.start(2), "end": m.end(2), "id": canon_id(m.group(2)), "how": "word",
                    "word": m.group(1), "at": m.start()})
        rest = m.group(3) or ""
        for mm in re.finditer(r"(?<![0-9a-z])(" + _ID_TOKEN + r")(?![0-9a-z])", rest):
            a = m.start(3) + mm.start(1)
            out.append({"start": a, "end": a + len(mm.group(1)), "id": canon_id(mm.group(1)), "how": "list",
                        "word": m.group(1), "at": a})
    for m in _SUB_ID.finditer(t):
        out.append({"start": m.start(1), "end": m.end(1), "id": canon_id(m.group(1)), "how": "sub", "word": "",
                    "at": m.start()})
    out.sort(key=lambda x: x["start"])
    return out


def device_label(dev_id) -> tuple:
    """(label id, word) of a device id: 'Plant 2' -> ('2', 'plant'), 'CHP' -> ('chp', 'chp'), 'chp1' -> ('1', 'chp')."""
    c = canon_id(dev_id)
    m = re.fullmatch(r"([a-z]*?)_?(\d+|[ivxl]+)?", c)
    word, num = (m.group(1), m.group(2)) if m else (c, None)
    if num and word:
        return canon_id(num), word
    return c, word or c


_NUM_POS = re.compile(r"(?<![\d._a-z])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\d])")


def _numbers_at(t: str, mentions: list) -> list:
    """[(start, end, value)] of the numbers of an attribution text that are not element labels."""
    spans = [(m["start"], m["end"]) for m in mentions]
    out = []
    for m in _NUM_POS.finditer(t):
        if any(a <= m.start() < b for a, b in spans):
            continue
        out.append((m.start(), m.end(), float(m.group(0).replace(",", ""))))
    return out


def _segments(t: str, mentions: list, own: str, value_first: bool = False) -> list:
    """[(start, end)] text ranges that belong to label `own`: after each of its mentions up to the next mention
    of another label (label first: 'P_2 = 1.5, P_4 = ...'), or before it back to the previous one (value first:
    '1.5 MW at bus 2, 0.7 MW at bus 4')."""
    out = []
    for i, m in enumerate(mentions):
        if m["id"] != own:
            continue
        if value_first:
            beg = 0
            for m2 in reversed(mentions[:i]):
                if m2["id"] != own:
                    beg = m2["end"]
                    break
            out.append((beg, m["at"]))
        else:
            end = len(t)
            for m2 in mentions[i + 1:]:
                if m2["id"] != own:
                    end = m2["at"]
                    break
            out.append((m["end"], end))
    return out


def _seg_text(t: str, ranges: list) -> str:
    return " ".join(t[a:b] for a, b in ranges)


def _same_value(a, b) -> bool:
    na, nb = as_number(a), as_number(b)
    if na is not None and nb is not None:
        return math.isclose(na, nb, rel_tol=1e-9, abs_tol=1e-12)
    return canon_id(a) == canon_id(b)


def own_values(t: str, ms: list, own: str, labels: set) -> tuple:
    """(layout, [(start, end, value)]) the numbers a quote gives to label `own`: 'parallel' (a block of labels and a
    list of values, in order: 'Plant 1, Plant 2 and Plant 3 ... 11.5 + 9.2 + 7.0', 'respectively'),
    'label_first' or 'value_first' (each label next to its values); (None, []) when the order cannot be read."""
    nums = _numbers_at(t, ms)
    first, last = ms[0]["at"], ms[-1]["end"]
    order = []
    for m in ms:
        if m["id"] not in order:
            order.append(m["id"])
    inside = [n for n in nums if first <= n[0] < last]
    if not inside:
        after = [n for n in nums if n[0] >= last]
        before = [n for n in nums if n[1] <= first]
        k = len(order)
        if _RESPECTIVELY.search(t) and len(before) >= k:
            seq = before[-k:]
        elif len(after) >= k:
            seq = after[:k]
        elif len(before) >= k:
            seq = before[-k:]
        else:
            return None, []
        return "parallel", [seq[order.index(own)]]
    value_first = bool(nums) and nums[0][0] < first
    rng = _segments(t, ms, own, value_first)
    return ("value_first" if value_first else "label_first"), [n for n in nums if any(a <= n[0] < b for a, b in rng)]


def attribute(value, vkind: str, own: str, labels: set, q: str, values=None) -> tuple:
    """(code, message) when a quote that lists one field for several elements (`labels`, canonical ids) does not
    give `value` to this element (`own`); (None, None) when it does, when it states one value for all of them
    without naming them ('every load: p.f. = 0.95'), or when the order cannot be read."""
    t = attrib_text(q)
    ms = [m for m in id_mentions(t) if m["id"] in labels]
    if not ms:
        if values is not None and all(_same_value(v, values[0]) for v in values):
            return None, None
        return "value_not_attributed", (f"the quote gives this field different values for several elements "
                                        f"({sorted(labels)}) without naming them: quote the span that names each "
                                        "element with its value")
    if own not in {m["id"] for m in ms}:
        return "label_not_in_quote", (f"the quote gives this field for several elements ({sorted(labels)}) but does "
                                      f"not name this one ({own}): quote the span that names it with its value")
    if vkind == "id" and canon_id(value) == own:
        return None, None
    if vkind == "number":
        layout, got = own_values(t, ms, own, labels)
        if layout is None:
            return None, None
        if not any(math.isclose(g[2], float(value), rel_tol=1e-9, abs_tol=1e-12) for g in got):
            return "value_not_next_to_label", (f"the quote lists this field for {sorted(labels)}; {value!r} is not "
                                               f"the value it prints for {own} ({layout}: "
                                               f"{[g[2] for g in got][:4]})")
        return None, None
    seg = _seg_text(t, _segments(t, ms, own))
    ok = (canon_id(value) in {m["id"] for m in id_mentions(seg)} or string_in(str(value), seg)) if vkind == "id" \
        else string_in(str(value), seg)
    if not ok:
        return "value_not_next_to_label", (f"the quote lists this field for {sorted(labels)}; {value!r} is not the "
                                           f"value printed for {own} (text after its label: {seg.strip()[:80]!r})")
    return None, None


def node_candidates(t: str, exclude_words=()) -> list:
    """Node/bus ids an attribution text names after a node or bus word ('node 3, node 12 and node 20')."""
    out = []
    for m in id_mentions(t):
        if m["how"] == "sub" or not _NODE_WORDS.match(m["word"] or ""):
            continue
        before = t[max(0, m["at"] - 14):m["at"]]
        if any(re.search(r"(?<![a-z])" + w + r"\b", before) for w in exclude_words):
            continue
        out.append(m)
    return out


def _resolve_column(field: str, cf: str | None, columns: dict, t: PaperTable) -> tuple:
    """(column index, None) or (None, why) for a field of an element-table row."""
    spec = None
    for k in (field, cf):
        if k is not None and k in columns:
            spec = columns[k]
            break
    if spec is not None:
        if isinstance(spec, int) and not isinstance(spec, bool):
            if 1 <= spec <= t.ncols:
                return spec - 1, None
            return None, f"source_table.columns[{field!r}] = {spec}: {t.name()} has {t.ncols} columns (1-based)"
        s = norm(str(spec))
        hits = [j for j in range(t.ncols) if any(norm(h) == s for h in t.headers[j]) or norm(" ".join(t.headers[j])) == s]
        if not hits:
            hits = [j for j in range(t.ncols) if any(s and s in norm(h) for h in t.headers[j])]
        if len(hits) == 1:
            return hits[0], None
        return None, (f"source_table.columns[{field!r}] = {spec!r} matches {len(hits)} columns of {t.name()} "
                      f"(headers {[' / '.join(h) for h in t.headers]}); give the 1-based column number")
    names = {snake(field)} | ({cf} if cf else set()) | set(FIELD_SYNONYMS.get(cf or "", ()))
    u = getattr(t, "unit_table", None)
    hits = [j for j in range(t.ncols) if any(header_key(h, u) in names for h in t.headers[j])
            or header_key(" ".join(t.headers[j]), u) in names]
    if len(hits) == 1:
        return hits[0], None
    return None, (f"field {field!r}: give its column in source_table.columns (header text or 1-based number); "
                  f"{t.name()} has headers {[' / '.join(h) for h in t.headers]}"
                  + (f" ({len(hits)} match)" if hits else ""))


def column_header_field(t: PaperTable, col: int, allowed) -> str | None:
    """The canonical field (among `allowed`) that the header of column `col` names, or None when the header names
    none of them ('Start node' -> from_node, 'Demand/m3/h' -> gas_load, 'Φ (MW)' -> None)."""
    u = getattr(t, "unit_table", None)
    heads = list(t.headers[col]) if col < len(t.headers) else []
    found = []
    for h in heads + ([" ".join(heads)] if len(heads) > 1 else []):
        f = field_name(snake(h), allowed) or field_name(header_key(h, u), allowed)
        if f and f not in found:
            found.append(f)
    return found[0] if len(found) == 1 else None


def _check_row_id(row, t, gr, columns, base, err):
    spec = columns.get("id", 1) if isinstance(columns, dict) else 1
    rid = row.get("id")
    if spec is None:                               # no id column: ids are the data-row positions
        pos = gr - t.header_rows + 1
        if canon_id(rid) != str(pos):
            err(base, "row_id_mismatch", f"row id {rid!r} but this is data row {pos} of {t.name()} (no id column)")
        return
    ci, why = _resolve_column("id", "id", {"id": spec}, t)
    if ci is None:
        err(base, "row_id_mismatch", why)
        return
    cell = t.rows[gr][ci] if ci < len(t.rows[gr]) else ""
    if canon_id(rid) != canon_id(cell):                # exact: id '2' is not the row whose id cell is '12'
        err(base, "row_id_mismatch", f"row id {rid!r} but the id cell (column {ci + 1}) of this row is {cell!r}")


def _table_checks(doc, paper, err, warn) -> list:
    report = []
    for carrier, net in ((doc.get("networks") or {}).items()):
        if not isinstance(net, dict):
            continue
        for tname, tab in (net.get("tables") or {}).items():
            if not isinstance(tab, dict):
                continue
            base = f"networks.{carrier}.tables.{tname}"
            rows = [r for r in tab.get("rows") or [] if isinstance(r, dict)]
            ids = [canon_id(r.get("id")) for r in rows]
            dup = sorted({i for i in ids if ids.count(i) > 1})
            if dup:
                err(base, "duplicate_row_ids", f"duplicate row ids {dup[:10]}")
            rec = {"table": base, "rows": len(rows), "complete": tab.get("complete"),
                   "family": table_family(carrier, tname, tab.get("element_type", ""))}
            st_ = tab.get("source_table") or {}
            exp = st_.get("expected_rows")
            if isinstance(exp, int) and exp != len(rows):
                err(base, "row_count", f"{len(rows)} rows, source_table.expected_rows = {exp}")
            t = paper.table(st_.get("locator"))
            if st_.get("locator") and _LOC_TABLE.search(str(st_.get("locator"))):
                if t is None:
                    warn(base, "table_unknown", f"{st_.get('locator')!r} not found among the paper's tables "
                         f"{[x.name() for x in paper.tables]}")
                else:
                    rec["paper_table"] = t.info()
                    if t.data_rows != len(rows):
                        (err if tab.get("complete") else warn)(
                            base, "row_count", f"{len(rows)} rows, but {t.name()} has {t.data_rows} data rows")
            cnt = tab.get("count")
            if isinstance(cnt, dict) and cnt.get("status") in ("extracted", "derived"):
                n = as_number(cnt.get("value"))
                if n is not None and int(n) != len(rows):
                    (err if tab.get("complete") else warn)(
                        base, "row_count", f"{len(rows)} rows, but the paper's count is {n:g}")
            report.append(rec)
    return report


def _tables_used(doc, paper) -> set:
    used = set()

    def note(src):
        if not isinstance(src, dict):
            return
        if src.get("kind") == "table":
            t = paper.table(src.get("locator"))
            if t is not None:
                used.add(t.index)
            q = src.get("quote")
            if q:
                for tt in paper.tables:
                    if tt.locate(str(q)):
                        used.add(tt.index)
                        break

    for ctx in iter_params(doc):
        note((ctx["prm"] or {}).get("source") if isinstance(ctx["prm"], dict) else None)
    for net in (doc.get("networks") or {}).values():
        for tab in ((net or {}).get("tables") or {}).values() if isinstance(net, dict) else []:
            st_ = (tab or {}).get("source_table") or {}
            t = paper.table(st_.get("locator"))
            if t is not None:
                used.add(t.index)
            for r in (tab or {}).get("rows") or []:
                note((r or {}).get("source"))
    for c in doc.get("conflicts") or []:
        for s in (c or {}).get("sources") or []:
            note(s)
    return used


def _known(prm) -> bool:
    return isinstance(prm, dict) and prm.get("status") in ("extracted", "derived") and prm.get("value") is not None


def _ids(v) -> list:
    return [canon_id(x) for x in (v if isinstance(v, list) else [v]) if x is not None and not isinstance(x, bool)]


def _topology_checks(doc, err, warn) -> dict:
    """Node/bus ids used anywhere exist in the carrier's element tables; source and slack nodes of heat/cold
    networks are roots of the pipe table."""
    nets = doc.get("networks") or {}
    out = {}
    for carrier in CARRIERS:
        net = nets.get(carrier) or {}
        if not isinstance(net, dict) or not net.get("present"):
            continue
        node_ids, branch_ids, complete = set(), set(), False
        froms, tos = set(), set()
        pipes_complete = False
        node_fam = "bus" if carrier == "electric" else "node"
        for tname, tab in (net.get("tables") or {}).items():
            if not isinstance(tab, dict):
                continue
            fam = table_family(carrier, tname, tab.get("element_type", ""))
            rows = [r for r in tab.get("rows") or [] if isinstance(r, dict)]
            if fam == node_fam:
                node_ids |= {canon_id(r.get("id")) for r in rows}
                complete = complete or bool(tab.get("complete"))
            if fam in ("pipe", "line", "transformer", "compressor"):
                for r in rows:
                    f = r.get("fields") or {}
                    for k, p in f.items():
                        cf = field_name(k, ("from_node", "to_node", "from_bus", "to_bus"))
                        if cf and _known(p):
                            branch_ids |= set(_ids(p["value"]))
                            (froms if cf.startswith("from") else tos).update(_ids(p["value"]))
                if fam in ("pipe", "line") and tab.get("complete"):
                    pipes_complete = True
                    complete = True
        universe = node_ids | branch_ids
        roots = froms - tos
        rec = {"node_ids": len(node_ids), "branch_endpoint_ids": len(branch_ids), "complete": complete,
               "pipe_roots": sorted(roots, key=_idsort) if roots and pipes_complete else None, "unknown": []}
        if node_ids and branch_ids and complete:
            stray = sorted(branch_ids - node_ids, key=_idsort)
            if stray and any(bool((t or {}).get("complete")) for tn, t in (net.get("tables") or {}).items()
                             if table_family(carrier, tn, (t or {}).get("element_type", "")) == node_fam):
                err(f"networks.{carrier}.tables", "branch_endpoint_not_a_node",
                    f"branch endpoints {stray[:10]} are not in the {node_fam} table")
        refs = []
        for k, p in (net.get("global_parameters") or {}).items():
            cf = field_name(k, GLOBAL_FIELDS.get(carrier, ()))
            if (cf in NODE_REF_FIELDS or re.search(r"(^|_)(nodes?|bus(es)?)$", snake(k))) and _known(p):
                refs.append((f"networks.{carrier}.global_parameters.{k}", cf or snake(k), p))
        for tname, tab in (net.get("tables") or {}).items():
            fam = table_family(carrier, tname, (tab or {}).get("element_type", ""))
            if fam in ("pipe", "line", "transformer", "compressor", node_fam):
                continue
            for i, r in enumerate((tab or {}).get("rows") or []):
                for k, p in ((r or {}).get("fields") or {}).items():
                    cf = field_name(k, ("bus", "node"))
                    if cf and _known(p):
                        refs.append((f"networks.{carrier}.tables.{tname}.rows[{i}].fields.{k}", cf, p))
        for i, dev in enumerate(doc.get("coupling_devices") or []):
            for k, p in ((dev or {}).get("connections") or {}).items():
                cf = field_name(k, CONNECTION_FIELDS)
                if cf and CONNECTION_CARRIER[cf] == carrier and _known(p):
                    refs.append((f"coupling_devices[{i}].connections.{k}", cf, p))
        for path, cf, p in refs:
            ids = _ids(p["value"])
            unknown = [x for x in ids if universe and x not in universe]
            if unknown:
                rec["unknown"].append({"path": path, "ids": unknown})
                (err if complete else warn)(path, "unknown_node_id",
                                            f"{unknown} not among the {carrier} network's {node_fam}s "
                                            f"(element tables{' complete' if complete else ''})")
            if carrier in ("heat", "cold") and roots and pipes_complete and \
                    (cf in ("slack_node", "source_nodes") or (cf in ("heat_node", "cold_node"))):
                off = [x for x in ids if x in universe and x not in roots]
                if off:
                    warn(path, "source_node_not_root",
                         f"{off} feed(s) pipes in the pipe table's orientation (no root): the table's roots are "
                         f"{sorted(roots, key=_idsort)[:12]}; if the text and the table disagree, record a conflict "
                         "and follow the case-study table")
        out[carrier] = rec
    return out


def _idsort(s):
    return (0, int(s)) if str(s).isdigit() else (1, str(s))


def _coverage_checks(doc, stats, err, warn) -> dict:
    nets = doc.get("networks") or {}
    present = [c for c in CARRIERS if isinstance(nets.get(c), dict) and nets[c].get("present")]
    out = {"present": present, "families": {}}
    if not present:
        err("networks", "coverage_no_network", "no network is present: a case study declares at least one carrier")
    declared = ((doc.get("case") or {}).get("carriers") or []) if isinstance(doc.get("case"), dict) else []
    for c in declared:
        if c in CARRIERS and c not in present:
            err(f"networks.{c}", "coverage_declared_not_present", f"case.carriers lists {c} but networks.{c} is "
                "not present")
    n_known = stats["by_status"]["extracted"] + stats["by_status"]["derived"]
    if n_known == 0:
        err("$", "coverage_no_values", "no extracted or derived value: an empty or all-missing table is not a "
            "parameter table")
    miss_paths = [str(m.get("parameter") or "") for m in doc.get("missing") or [] if isinstance(m, dict)]
    devices = [d for d in doc.get("coupling_devices") or [] if isinstance(d, dict)]
    for c in present:
        net = nets[c]
        tabs = {}
        for tname, tab in (net.get("tables") or {}).items():
            if isinstance(tab, dict):
                fam = table_family(c, tname, tab.get("element_type", ""))
                tabs.setdefault(fam, []).append((tname, tab))
        rows = {fam: [r for _, t in v for r in (t.get("rows") or []) if isinstance(r, dict)] for fam, v in tabs.items()}
        allfields = {fam: {canonical_field({"scope": "row", "carrier": c, "family": fam, "field": k})
                           for r in rs for k in (r.get("fields") or {})} for fam, rs in rows.items()}
        conn_key = {"electric": "bus", "heat": "heat_node", "gas": "gas_node", "cold": "cold_node"}[c]
        dev_here = [d for d in devices if any(field_name(k, CONNECTION_FIELDS) == conn_key
                                               for k in (d.get("connections") or {}))]
        fam_rep = {}
        n_c = 0
        for ctx in iter_params({"networks": {c: net}}):
            if isinstance(ctx["prm"], dict) and ctx["prm"].get("status") in ("extracted", "derived"):
                n_c += 1
        if n_c == 0:
            warn(f"networks.{c}", "carrier_all_missing", f"networks.{c} is present but has no extracted value")
        for fam in REQUIRED_FAMILIES[c]:
            how = None
            if rows.get(fam):
                how = "table"
            elif fam in ("node", "bus"):
                if any(f in allfields.get(b, set()) for b in ("pipe", "line", "transformer")
                       for f in ("from_node", "to_node", "from_bus", "to_bus")):
                    how = "branch endpoints"
                elif any(f in allfields.get(b, set()) for b in ("load", "generator", "source") for f in ("bus", "node")):
                    how = "element fields"
            elif fam == "load":
                lf = {"electric": ("p", "q"), "gas": ("gas_load",), "heat": ("heat_load",), "cold": ("cold_load",)}[c]
                if any(f in allfields.get(b, set()) for b in ("node", "bus") for f in lf):
                    how = "node fields"
            elif fam in ("source", "generator"):
                if dev_here:
                    how = "coupling devices"
            if how is None:
                words = set(TABLE_FAMILY_NAMES[c][fam]) | {fam}
                for mp in miss_paths:
                    toks = set(re.split(r"[^0-9a-z]+", mp.lower()))
                    if mp.startswith(f"networks.{c}") and toks & words:
                        how = f"missing entry {mp}"
                        break
            fam_rep[fam] = how
            if how is None:
                err(f"networks.{c}", "coverage_missing_family",
                    f"networks.{c}: no {fam} table, no equivalent and no `missing` entry naming "
                    f"networks.{c}.tables.{TABLE_FAMILY_NAMES[c][fam][1]} (minimum coverage)")
        out["families"][c] = fam_rep
    return out


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Validate a paper_params.v1 extraction against the paper's MinerU text.")
    ap.add_argument("extraction")
    ap.add_argument("--paper-dir", default=None, help="directory with full.md (and pages.md); default ./paper")
    ap.add_argument("--schema", default=None)
    ap.add_argument("--units", default=None)
    ap.add_argument("--json", default=None, help="write the full report here")
    ap.add_argument("--max-print", type=int, default=60)
    a = ap.parse_args(argv)
    try:
        doc = json.loads(Path(a.extraction).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"ERROR cannot read {a.extraction}: {e}")
        return 2
    paper = Path(a.paper_dir) if a.paper_dir else Path(os.getcwd()) / "paper"
    rep = validate(doc, paper, a.schema, a.units)
    for e in rep["errors"][:a.max_print]:
        print(f"ERROR {e['code']:30s} {e['path']}: {e['message']}")
    if rep["n_errors"] > a.max_print:
        print(f"... {rep['n_errors'] - a.max_print} more error(s); --max-print N or --json for all")
    for w in rep["warnings"][:a.max_print]:
        print(f"warn  {w['code']:30s} {w['path']}: {w['message']}")
    s = rep["stats"]
    print(f"params {s.get('params')} {s.get('by_status')}; quotes {s.get('quotes_checked')} (failed "
          f"{s.get('quotes_failed')}, levels {s.get('quote_levels')}, length {s.get('quote_length')}); numbers "
          f"{s.get('numbers_checked')} (failed {s.get('numbers_failed')}); table cells {s.get('cells_checked')}; "
          f"strings {s.get('strings_checked')}; missing {len(rep['missing'])}; candidates {len(rep['candidates'])}; "
          f"figure values {len(rep['figure_values'])}; coverage {rep['coverage'].get('families')}")
    print(f"{'OK' if rep['ok'] else 'INVALID'}: {rep['n_errors']} error(s), {rep['n_warnings']} warning(s)")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
