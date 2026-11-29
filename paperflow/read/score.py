"""Scorer: one extraction (paper_params.v1) against a curated reference -> precision and recall per stratum, per
key family, reported-result matching and a gate.  Deterministic; no AI.

Canonical key grammar (README.md; parse_key below).  Five core forms, kept exactly as the references use them:
    <carrier>.<global_field>                              heat.supply_temperature, gas.compressibility
    <carrier>.<family>[<id>].<field>                      heat.pipe[7].length, electric.load[3].p, gas.compressor[1].compression_ratio
    coupling[<device_id>].<field>                         coupling[source2].z_ratio, coupling[chp1].bus, coupling[p2g1].efficiency
    operating_point[<op_id>].<field>                      operating_point[peak].total_heat_load
    result[<state>].<carrier>.<family>[<id>].<quantity>   result[power_flow].heat.source[source1].heat_output
carrier: electric | gas | heat | cold.  families: electric bus, line, transformer, generator, load; gas node, pipe,
compressor, source, load; heat/cold node, pipe, source, load.  ids as printed: numeric ids as integers ('01' -> 1),
roman numerals converted (ix -> 9), device ids lower-case without spaces (source2, chp1, p2g1, compressor1); a line
without a printed id may be keyed by its sorted end buses ('2-3'), an unnamed transformer by rank ('#1').  Fields
snake_case.  Extensions accepted besides: solver.<field>, and for results that belong to no element (iteration
counts, solve time, total cost, a network-wide maximum) result[<state>].system.<quantity>,
result[<state>].solver.<quantity> and result[<state>].<carrier>.<quantity>.

Reference (references.py): {"items": {key: {value, unit, availability, stratum, anchor}}, "results": [{key, value,
unit, state, method?, availability}], "states": {state: {kind}}, "aliases": {...}, "complete_families": [...]}.
`availability` says where the value is in the paper: table | text | equation (in the MinerU text), figure (only
in a figure) or not_in_paper (inferred or assumed by the curators: an extraction should mark it missing or
candidate).

Strata: table_cells, text_scalars, equations, topology_roles (slack roles, source-to-node/bus connections, slack
nodes and buses, node lists), reported_results; figure-only and not-in-paper items are counted apart.
    TP       extracted/derived, matched, value equal within rtol after unit conversion (power: MW converts to MWe and
             to MWth, MWe never to MWth); ids by canonical id; roles by their slack carriers; lists as sets
    wrong    matched but the value or unit differs
    spurious extracted key in a family the reference covers (its complete_families) with no reference counterpart
    FN       reference value available in the MinerU text but not extracted
    precision = TP / (TP + wrong + spurious);  recall = TP / (TP + wrong + FN) (text-available items)
    unscorable  a reference key whose field has no name in the task vocabulary and that the extraction does not
             use (or one the reference marks `scoring: unscorable`): reported, never FN or flagged
Reported results, state first: every extraction operating point is mapped one-to-one to a reference case (op id,
distinctive words of id, kind and description, kind; map_ops), a result's state is its op's case computed by its
method (state_of; reference states carry case and method), and it can match only a reference result of that state,
quantity (qualified quantities keep their whole name: iteration_reduction is not iterations) and element; the
value is compared after that, so a state mismatch is FN, never TP.  A count ('1') never converts to '%'.
Gate (hard failures): fabricated > 0 (a not-in-paper value extracted), a canonical key with two different values
in the extraction, a wrong topology/role item, a stratum with text-available reference items and no TP (an
empty or all-missing extraction fails).  Lenient aliases (a global return_temperature for the load outlet
temperature) are flagged, never counted as TP; within a load, return and outlet temperature are one field.
The score records the reference file's sha256.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .validate import (CARRIERS, CONNECTION_FIELDS, DEVICE_FIELDS, FAMILY_FIELDS, GLOBAL_FIELDS, SAME_FIELD_PAIRS,
                       SOLVER_FIELDS, Units, _default_file, as_number, canon_id, field_name, norm, snake, table_family)

SCORER_VERSION = "paperflow-read-score/3"
# the task's vocabulary (task_text.md): a reference key whose field has no vocabulary name is scored only when the
# extraction uses the same name ('unscorable' otherwise, never FN: recall must not measure guesses at hidden names)
SOLVER_VOCAB = ("method", "tolerance", "max_iterations", "initial_guess", "damping", "convergence_criterion")
RESULT_VOCAB = ("iterations", "p", "q", "heat_output", "cold_output", "mass_flow", "flow", "supply_temperature",
                "return_temperature", "vm", "va", "pressure", "cost", "total_cost", "incremental_cost", "loss", "time")
# a field name qualified like this is another quantity (iteration_reduction is not iterations)
_QUALIFIED = re.compile(r"(?:^|_)(?:reduction|change|increase|decrease|difference|deviation|error|ratio|saving|"
                        r"improvement|relative|percent|pct|max|maximum|min|minimum|mean|average|share|rate_of)(?:_|$)")
FAMILIES = {"electric": ("bus", "line", "transformer", "generator", "load"),
            "gas": ("node", "pipe", "compressor", "source", "load"),
            "heat": ("node", "pipe", "source", "load"), "cold": ("node", "pipe", "source", "load")}
STRATA = ("table_cells", "text_scalars", "equations", "topology_roles", "reported_results")
TOPOLOGY_FIELDS = ("role", "bus", "node", "heat_node", "gas_node", "cold_node", "slack_node", "slack_bus",
                   "source_nodes", "load_buses", "load_nodes")
LENIENT_ALIASES = {"return_temperature": "load_outlet_temperature"}
CONNECTION_OF = {"electric": "bus", "gas": "gas_node", "heat": "heat_node", "cold": "cold_node"}
_F = r"[a-z][a-z0-9_]*"
_I = r"[^\[\]]+"
KEY_FORMS = (
    ("global", re.compile(rf"^(?P<carrier>electric|gas|heat|cold)\.(?P<field>{_F})$")),
    ("element", re.compile(rf"^(?P<carrier>electric|gas|heat|cold)\.(?P<family>[a-z_]+)\[(?P<id>{_I})\]\.(?P<field>{_F})$")),
    ("coupling", re.compile(rf"^coupling\[(?P<id>{_I})\]\.(?P<field>{_F})$")),
    ("operating_point", re.compile(rf"^operating_point\[(?P<op>{_I})\]\.(?P<field>{_F})$")),
    ("result", re.compile(rf"^result\[(?P<state>{_I})\]\.(?P<carrier>electric|gas|heat|cold)\.(?P<family>[a-z_]+)"
                          rf"\[(?P<id>{_I})\]\.(?P<field>{_F})$")),
    # extensions: results of no element (system, solver or a whole network) and solver settings
    ("result_system", re.compile(rf"^result\[(?P<state>{_I})\]\.system\.(?P<field>{_F})$")),
    ("result_solver", re.compile(rf"^result\[(?P<state>{_I})\]\.solver\.(?P<field>{_F})$")),
    ("result_network", re.compile(rf"^result\[(?P<state>{_I})\]\.(?P<carrier>electric|gas|heat|cold)\.(?P<field>{_F})$")),
    ("solver", re.compile(rf"^solver\.(?P<field>{_F})$")),
)
RESULT_FORMS = ("result", "result_system", "result_solver", "result_network")


class KeyGrammarError(ValueError):
    pass


def _canon_elem_id(x: str, family: str | None = None) -> str:
    s = str(x).strip()
    if re.fullmatch(r"#\d+", s):
        return s
    if "-" in s and family in ("line", "transformer") and len(s.split("-")) == 2:
        a, b = (canon_id(p) for p in s.split("-"))
        return "-".join(sorted([a, b], key=_idkey))
    return canon_id(s)


def parse_key(key: str, strict: bool = True) -> dict:
    """{form, carrier, family, id, field, state, op} of a canonical key; KeyGrammarError when it does not parse, names
    an unknown family, or (strict) carries an id that is not canonical."""
    for form, rx in KEY_FORMS:
        m = rx.match(str(key))
        if not m:
            continue
        d = {"form": form, **{k: v for k, v in m.groupdict().items()}}
        fam = d.get("family")
        if fam is not None and fam not in FAMILIES[d["carrier"]]:
            raise KeyGrammarError(f"{key!r}: family {fam!r} is not one of {FAMILIES[d['carrier']]} for {d['carrier']}")
        if d.get("id") is not None:
            cid = _canon_elem_id(d["id"], fam)
            if cid != d["id"]:
                if strict:
                    raise KeyGrammarError(f"{key!r}: id {d['id']!r} is not canonical (write {cid!r})")
                d["id"] = cid
        for k in ("state", "op"):
            if d.get(k) is not None and not re.fullmatch(r"[a-z0-9_.:/-]+", d[k]):
                if strict:
                    raise KeyGrammarError(f"{key!r}: {k} {d[k]!r} must be lower-case snake_case")
                d[k] = snake(d[k])
        return d
    raise KeyGrammarError(f"{key!r} matches no form of the canonical key grammar")


def make_key(d: dict) -> str:
    f = d["form"]
    if f == "global":
        return f"{d['carrier']}.{d['field']}"
    if f == "element":
        return f"{d['carrier']}.{d['family']}[{d['id']}].{d['field']}"
    if f == "coupling":
        return f"coupling[{d['id']}].{d['field']}"
    if f == "operating_point":
        return f"operating_point[{d['op']}].{d['field']}"
    if f == "result":
        return f"result[{d['state']}].{d['carrier']}.{d['family']}[{d['id']}].{d['field']}"
    if f == "result_system":
        return f"result[{d['state']}].system.{d['field']}"
    if f == "result_solver":
        return f"result[{d['state']}].solver.{d['field']}"
    if f == "result_network":
        return f"result[{d['state']}].{d['carrier']}.{d['field']}"
    return f"solver.{d['field']}"


def normalize_key(key: str) -> str:
    return make_key(parse_key(key, strict=False))


def family(key: str) -> str:
    return re.sub(r"\[[^\]]*\]", "[*]", key)


def _idkey(s: str):
    return (0, int(s)) if str(s).isdigit() else (1, str(s))


def canon_op(x) -> str:
    return snake(x) or "op"


# ============================================================================= extraction -> canonical keys
def _rec(prm: dict, path: str, src_kind=None, alt=False) -> dict:
    return {"value": prm.get("value"), "unit": prm.get("unit"), "status": prm.get("status"), "path": path,
            "source_kind": src_kind or ((prm.get("source") or {}).get("kind")), "alt": alt}


def canonical_extraction(doc: dict) -> dict:
    """{"cands": {key: [rec, ...]}, "ops": [{id, kind, tokens}], "results": [...], "unmapped": [...]}.  Every param
    gets its primary key; alternative keys (a line's end buses, a transformer's rank, a load's bus, a generator row
    as a coupling device, a source parameter given in an operating point, ...) let one reference convention match
    several extraction layouts.  The first primary record of a key is its value; differing records are a conflict."""
    cands: dict = {}
    unmapped = []

    def put(k, rec):
        cands.setdefault(k, []).append(rec)

    nets = doc.get("networks") or {}
    for carrier in CARRIERS:
        net = nets.get(carrier) or {}
        if not isinstance(net, dict):
            continue
        for g, prm in (net.get("global_parameters") or {}).items():
            if isinstance(prm, dict):
                c = field_name(g, GLOBAL_FIELDS[carrier]) or snake(g)
                put(f"{carrier}.{c}", _rec(prm, f"networks.{carrier}.global_parameters.{g}"))
        for tname, tab in (net.get("tables") or {}).items():
            if not isinstance(tab, dict):
                continue
            fam = table_family(carrier, tname, tab.get("element_type", ""))
            rows = [r for r in tab.get("rows") or [] if isinstance(r, dict)]
            if fam is None:
                unmapped.append(f"networks.{carrier}.tables.{tname}")
                continue
            allowed = FAMILY_FIELDS[carrier][fam]
            ranks = _rank(rows)
            for i, row in enumerate(rows):
                f = row.get("fields") or {}
                rk = (row.get("source") or {}).get("kind")
                base = f"networks.{carrier}.tables.{tname}.rows[{i}].fields"
                rid = canon_id(row.get("id"))
                conn = {}
                for k, v in f.items():
                    c = field_name(k, allowed)
                    if c in ("from_bus", "to_bus", "from_node", "to_node", "bus", "node") and isinstance(v, dict) \
                            and v.get("value") is not None:
                        conn[c] = canon_id(v["value"])
                for k, v in f.items():
                    if not isinstance(v, dict):
                        continue
                    c = field_name(k, allowed) or snake(k)
                    rec = lambda alt=False: _rec(v, f"{base}.{k}", rk, alt)   # noqa: E731
                    put(f"{carrier}.{fam}[{rid}].{c}", rec())
                    if fam in ("line", "transformer") and "from_bus" in conn and "to_bus" in conn:
                        a, b = sorted([conn["from_bus"], conn["to_bus"]], key=_idkey)
                        put(f"{carrier}.{fam}[{a}-{b}].{c}", rec(True))
                    if fam == "transformer":
                        put(f"electric.transformer[#{ranks[i]}].{c}", rec(True))
                    if fam == "load" and conn.get("bus" if carrier == "electric" else "node"):
                        nid = conn.get("bus" if carrier == "electric" else "node")
                        put(f"{carrier}.load[{nid}].{c}", rec(True))
                        if carrier != "electric" and c in ("heat_load", "cold_load", "gas_load"):
                            put(f"{carrier}.node[{nid}].{c}", rec(True))
                    if fam == "node" and c in ("heat_load", "cold_load", "gas_load"):
                        put(f"{carrier}.load[{rid}].{c}", rec(True))
                    if fam == "bus" and c in ("p", "q"):
                        put(f"electric.load[{rid}].{c}", rec(True))
                    if fam in ("generator", "source"):
                        d = field_name(k, DEVICE_FIELDS)
                        if d:
                            put(f"coupling[{rid}].{d}", rec(True))
                        if c in ("bus", "node"):
                            put(f"coupling[{rid}].{CONNECTION_OF[carrier]}", rec(True))
                if fam == "line":
                    for g in ("r_per_length", "x_per_length"):
                        k, v = _val(f, g, (g,))
                        if v and len(rows) == 1:
                            put(f"electric.line_{g}", _rec(v, f"{base}.{k}", rk, True))
            if fam == "line" and carrier == "electric" and len(rows) > 1:
                for g in ("r_per_length", "x_per_length"):
                    vals = [v for r in rows for _, v in [_val(r.get("fields") or {}, g, (g,))] if v]
                    nums = {as_number(v.get("value")) for v in vals}
                    if vals and len(nums) == 1 and len(vals) == len(rows):
                        put(f"electric.line_{g}", _rec(vals[0], f"networks.electric.tables.{tname}.rows[*].{g}",
                                                       alt=True))
    comp_fields = FAMILY_FIELDS["gas"]["compressor"]
    for i, dev in enumerate(doc.get("coupling_devices") or []):
        if not isinstance(dev, dict):
            continue
        did = canon_id(dev.get("id"))
        dk = (dev.get("source") or {}).get("kind")
        is_comp = "compressor" in f"{snake(dev.get('type') or '')} {did}"
        for grp in ("parameters", "connections"):        # a compressor given as a device is a gas compressor too
            for k, v in (dev.get(grp) or {}).items() if is_comp else ():
                c = field_name(k, comp_fields) or (snake(k) if grp == "parameters" else None)
                if c and isinstance(v, dict):
                    put(f"gas.compressor[{did}].{c}", _rec(v, f"coupling_devices[{i}].{grp}.{k}", dk, True))
        for k, v in (dev.get("parameters") or {}).items():
            if not isinstance(v, dict):
                continue
            c = field_name(k, DEVICE_FIELDS) or snake(k)
            put(f"coupling[{did}].{c}", _rec(v, f"coupling_devices[{i}].parameters.{k}", dk))
            if c == "p_electric":
                put(f"electric.generator[{did}].p", _rec(v, f"coupling_devices[{i}].parameters.{k}", dk, True))
            if c in ("vm_setpoint", "va_setpoint"):
                put(f"electric.generator[{did}].{c}", _rec(v, f"coupling_devices[{i}].parameters.{k}", dk, True))
            if c in ("heat_output", "cold_output"):
                put(f"{c.split('_')[0]}.source[{did}].{c}", _rec(v, f"coupling_devices[{i}].parameters.{k}", dk, True))
        for k, v in (dev.get("connections") or {}).items():
            if not isinstance(v, dict):
                continue
            c = field_name(k, CONNECTION_FIELDS) or snake(k)
            put(f"coupling[{did}].{c}", _rec(v, f"coupling_devices[{i}].connections.{k}", dk))
            if c == "bus":
                put(f"electric.generator[{did}].bus", _rec(v, f"coupling_devices[{i}].connections.{k}", dk, True))
            elif c in ("heat_node", "cold_node"):
                put(f"{c.split('_')[0]}.source[{did}].node", _rec(v, f"coupling_devices[{i}].connections.{k}", dk, True))
    ops = []
    for i, op in enumerate(doc.get("operating_points") or []):
        if not isinstance(op, dict):
            continue
        oid = canon_op(op.get("id"))
        ops.append({"id": oid, "kind": op.get("kind"), "tokens": _toks(oid, op.get("kind"), op.get("description"))})
        for k, v in (op.get("parameters") or {}).items():
            if not isinstance(v, dict):
                continue
            put(f"operating_point[{oid}].{op_field(k)}", _rec(v, f"operating_points[{i}].parameters.{k}"))
            m = re.fullmatch(r"(?:cost_|fuel_cost_)?([abc])_?(?:source_?|unit_?|chp_?)?(\d+)", snake(k))
            if m:
                put(f"coupling[source{int(m.group(2))}].cost_{m.group(1)}",
                    _rec(v, f"operating_points[{i}].parameters.{k}", alt=True))
                continue
            m = re.fullmatch(r"((?:source|chp|unit|gen|generator|g|p2g|compressor)_?\d+)_(.+)", snake(k))
            c = field_name(m.group(2), DEVICE_FIELDS) if m else None
            if c:
                put(f"coupling[{canon_id(m.group(1))}].{c}", _rec(v, f"operating_points[{i}].parameters.{k}", alt=True))
    for k, v in ((doc.get("solver") or {}).get("parameters") or {}).items():
        if isinstance(v, dict):
            c = field_name(k, SOLVER_FIELDS) or snake(k)
            put(f"solver.{c}", _rec(v, f"solver.parameters.{k}"))
    return {"cands": cands, "ops": ops, "results": _ext_results(doc, ops), "unmapped": unmapped}


_OP_VOCAB = tuple(dict.fromkeys(DEVICE_FIELDS + tuple(f for v in GLOBAL_FIELDS.values() for f in v)
                                + tuple(f for c in FAMILY_FIELDS.values() for v in c.values() for f in v)))


_OP_OWNER = re.compile(r"(?:compressor|chp|source|unit|gen|generator|boiler|turbine|pump|p2g|gt|eb|hp|device|"
                       r"system|network|gas|heat|electric|electricity|thermal)")


def op_field(name: str) -> str:
    """Canonical name of an operating-point parameter: a vocabulary field, also behind the name of its owner
    ('compressor_compression_ratio' -> compression_ratio); any other name whole, in snake_case with digits joined to
    their word ('node_13_heat_load' -> node13_heat_load; 'increased_heat_load' stays: a qualifier is another
    quantity)."""
    s = snake(name)
    f = field_name(s, _OP_VOCAB)
    if f:
        return f
    for v in sorted(_OP_VOCAB, key=len, reverse=True):
        if s.endswith("_" + v) and _OP_OWNER.fullmatch(s[:-len(v) - 1]):
            return v
    return re.sub(r"(?<=[a-z])_(?=\d)", "", s)


def _rank(rows: list) -> dict:
    """Row index -> rank by the number of extracted/derived fields (desc), then position (#1 = most values)."""
    def n(r):
        return sum(1 for v in (r.get("fields") or {}).values()
                   if isinstance(v, dict) and v.get("status") in ("extracted", "derived"))
    order = sorted(range(len(rows)), key=lambda i: (-n(rows[i]), i))
    return {i: k + 1 for k, i in enumerate(order)}


def _val(fields: dict, name: str, allowed: tuple):
    for k, v in (fields or {}).items():
        if field_name(k, allowed) == name and isinstance(v, dict):
            return k, v
    return None, None


def _toks(*texts) -> set:
    out = set()
    for t in texts:
        out |= {w for w in re.split(r"[^0-9a-z]+", str(t or "").lower()) if w and w not in ("the", "of", "a", "and")}
    return out


# ============================================================================= reported results
QUANTITY_RULES = (
    ("iterations", r"iteration|(^|_)iter(_|$)|n_iter"),
    ("incremental_cost", r"incremental|marginal"),
    ("saving", r"saving"),
    ("total_cost", r"total.*cost|cost.*total|system_cost|objective"),
    ("cost", r"cost"),
    ("mass_flow", r"mass_flow|flow_rate|m_dot"),
    ("supply_temperature", r"supply_temp"),
    ("return_temperature", r"return_temp"),
    ("heat_output", r"heat|phi|thermal"),
    ("q", r"reactive"),
    ("p", r"electric|active_power|^p$|^p_|power_output|generation"),
    ("va", r"angle|(^|_)va(_|$)"),
    ("vm", r"voltage|(^|_)vm(_|$)"),
    ("pressure", r"pressure"),
    ("loss", r"loss"),
    ("time", r"time|cpu|runtime"),
)
RESULT_QUANTITIES = tuple(q for q, _ in QUANTITY_RULES)
_DEVICE_RX = re.compile(r"(?<![a-z])(source|chp|unit|gen|generator|compressor|p2g|boiler|eb|hp|gt)[\s_-]*(\d+)(?!\d)")
_ELEM_RX = re.compile(r"(?<![a-z])(node|bus|busbar|pipe|line|branch|load)[\s_-]*([0-9]+|[ivx]+)(?![0-9a-z])")


def result_quantity(text: str) -> str:
    """The canonical quantity of a result name: 'n_iter' -> iterations, 'solve_time' -> time, 'p_output' -> p; a
    qualified name keeps its whole name ('iteration_reduction', 'max_pressure_decrease', 'heat_output_change')."""
    s = snake(text)
    if s in RESULT_QUANTITIES or _QUALIFIED.search(s):
        return s
    for q, rx in QUANTITY_RULES:
        if re.search(rx, s):
            return q
    return s


def result_element(*texts) -> tuple:
    """(family or 'device' or None, id or None) from an element reference or free text."""
    for t in texts:
        if not t:
            continue
        s = str(t).strip()
        m = re.fullmatch(r"(?:(electric|gas|heat|cold)\.)?([a-z_]+)\[([^\[\]]+)\]", s.lower())
        if m:
            fam = m.group(2)
            return ("device" if fam in ("generator", "source", "coupling") else fam), _canon_elem_id(m.group(3), fam)
        if s.lower() in ("system", "total", "network"):
            return "system", None
        low = s.lower()
        m = _DEVICE_RX.search(low)
        if m:
            return "device", canon_id(m.group(1) + m.group(2))
        m = _ELEM_RX.search(low)
        if m:
            fam = {"busbar": "bus", "branch": "line"}.get(m.group(1), m.group(1))
            return fam, canon_id(m.group(2))
    return None, None


def _ext_results(doc: dict, ops: list) -> list:
    out = []
    opmap = {o["id"]: o for o in ops}
    for i, r in enumerate(doc.get("reported_results") or []):
        if not isinstance(r, dict) or not isinstance(r.get("value"), dict):
            continue
        v = r["value"]
        if v.get("status") not in ("extracted", "derived") or v.get("value") is None:
            continue
        op = opmap.get(canon_op(r.get("operating_point"))) if r.get("operating_point") else None
        fam, eid = result_element(r.get("element"), r.get("id"), r.get("quantity"))
        qty = result_quantity(r.get("quantity") or r.get("id"))
        if qty == "cost" and fam in (None, "system"):          # a cost of no element is the system's total cost
            qty = "total_cost"
        out.append({"path": f"reported_results[{i}].value", "quantity": qty,
                    "family": fam, "id": eid, "op": op, "method": snake(r.get("method")) if r.get("method") else None,
                    "method_raw": r.get("method"),
                    "tokens": _toks(r.get("id"), r.get("quantity"), r.get("element"), r.get("method")),
                    "value": v.get("value"), "unit": v.get("unit"), "status": v.get("status")})
    for k, v in ((doc.get("solver") or {}).get("parameters") or {}).items():
        if result_quantity(k) == "iterations" and isinstance(v, dict) and v.get("status") in ("extracted", "derived") \
                and as_number(v.get("value")) is not None:
            out.append({"path": f"solver.parameters.{k}", "quantity": "iterations", "family": "system", "id": None,
                        "op": None, "method": None, "method_raw": None, "tokens": _toks(k), "value": v.get("value"),
                        "unit": v.get("unit"), "status": v.get("status")})
    return out


# ============================================================================= states: extraction ops -> reference
_STATE_STOP = {"the", "of", "a", "and", "case", "state", "result", "results", "study", "with", "in", "on", "for", "to",
               "from", "by", "is", "at", "as", "op", "operating", "point", "calculation", "method"}


def state_table(reference: dict) -> dict:
    """{state: {case, method, kind, tokens}} of a reference.  A state is a case (one operating point of the study)
    computed by one method (None = the paper's own); `states` may give case, method, kind, description and
    keywords; states named only by result keys or operating_point items are cases of their own."""
    out = {}
    for sid, st in (reference.get("states") or {}).items():
        st = st or {}
        out[sid] = {"case": st.get("case") or sid, "method": st.get("method"), "kind": st.get("kind"),
                    "tokens": _toks(str(sid).replace("_", " "), st.get("kind"), st.get("description"),
                                    " ".join(st.get("keywords") or []))}
    names = [rr.get("state") for rr in reference.get("results") or []]
    names += [parse_key(k, strict=False).get("op") for k in reference.get("items") or {} if k.startswith("operating_point[")]
    for sid in names:
        if sid and sid not in out:
            out[sid] = {"case": sid, "method": None, "kind": None, "tokens": _toks(str(sid).replace("_", " "))}
    return out


def _cases(stab: dict) -> dict:
    cases = {}
    for sid, st in stab.items():
        c = cases.setdefault(st["case"], {"tokens": set(), "kinds": set(), "ids": {st["case"]}})
        c["tokens"] |= st["tokens"]
        c["ids"].add(sid)
        if st.get("kind"):
            c["kinds"].add(st["kind"])
    return cases


def _tok_hits(tokens: set, case_tokens: set) -> set:
    """Case words that a word of the extraction names: equal, or one a prefix of the other when both have four
    letters or more ('baseline' ~ 'base', 'separately' ~ 'separate', 'increased' ~ 'increase')."""
    hits = set()
    for c in case_tokens:
        if c in tokens:
            hits.add(c)
        elif len(c) >= 4 and any(len(t) >= 4 and (t.startswith(c) or c.startswith(t)) for t in tokens):
            hits.add(c)
    return hits


def _case_scores(tokens: set, op_id, op_kind, cases: dict) -> dict:
    n = len(cases)
    df = {}
    for c in cases.values():
        for t in c["tokens"]:
            df[t] = df.get(t, 0) + 1
    kinds = {k for c in cases.values() for k in c["kinds"]}
    out = {}
    for cid, c in cases.items():
        sc = 5.0 if op_id is not None and op_id in c["ids"] else 0.0
        for t in _tok_hits(tokens, c["tokens"]):
            if t in _STATE_STOP:
                continue
            d = df.get(t, 0)
            sc += 1.0 if d == 1 else (0.0 if n > 1 and d >= n else 0.5)
        if op_kind and op_kind in c["kinds"] and len(kinds) > 1:
            sc += 1.0
        out[cid] = sc
    return out


def map_ops(ext_ops: list, stab: dict) -> dict:
    """{extraction op id: reference case}: one-to-one, the assignment with the largest total similarity (op id
    equal to a case or state id; shared distinctive words of id, kind and description; same kind).  Pairs below
    similarity 1 stay unmapped; with one case and one op they map."""
    cases = _cases(stab)
    if not cases or not ext_ops:
        return {}
    if len(cases) == 1 and len(ext_ops) == 1:
        return {ext_ops[0]["id"]: next(iter(cases))}
    sc = {o["id"]: _case_scores(o["tokens"], o["id"], o.get("kind"), cases) for o in ext_ops}
    ops = [o["id"] for o in ext_ops]
    opts = {o: sorted((c for c, v in sc[o].items() if v >= 1.0), key=lambda c: -sc[o][c]) for o in ops}
    best = {"sum": -1.0, "map": {}}

    def dfs(i, used, cur, tot):                        # the injective partial map with the largest total
        if i == len(ops):
            if tot > best["sum"] + 1e-9:
                best["sum"], best["map"] = tot, dict(cur)
            return
        o = ops[i]
        for c in opts[o]:
            if c not in used:
                cur[o] = c
                dfs(i + 1, used | {c}, cur, tot + sc[o][c])
                del cur[o]
        dfs(i + 1, used, cur, tot)

    if len(ops) <= 9:
        dfs(0, frozenset(), {}, 0.0)
        return best["map"]
    out, used = {}, set()
    for _, o, c in sorted((-sc[o][c], o, c) for o in ops for c in opts[o]):
        if o not in out and c not in used:
            out[o] = c
            used.add(c)
    return out


def _cites(method) -> set:
    """Citation numbers a method label names ('Ref. [19]', 'method of [19]', 'ref19' -> {'19'})."""
    s = str(method or "").lower()
    return set(re.findall(r"\d+", s)) if re.search(r"ref|\[|\d", s) else set()


def state_of(case, method, stab: dict):
    """The reference state of a result computed in `case` by `method` (None when the method is another one)."""
    if case is None:
        return None
    sts = [(sid, st) for sid, st in stab.items() if st["case"] == case]
    for sid, st in sts:
        m = st.get("method")
        if m and method and ((_cites(m) & _cites(method)) or snake(m) == snake(method)):
            return sid
    if _cites(method):
        return None
    own = [sid for sid, st in sts if not st.get("method")]
    return own[0] if len(own) == 1 else (sts[0][0] if len(sts) == 1 else None)


def _elem_ok(ref: dict, ext: dict) -> bool:
    rf, rid = ref.get("family"), ref.get("id")
    ef, eid = ext.get("family"), ext.get("id")
    if rf in (None, "system"):
        return ef in (None, "system")
    if eid is None or eid != rid:
        return False
    if ef in (None, "device") or rf in ("generator", "source"):
        return ef in (None, "device", "generator", "source")
    return ef == rf


def match_results(ref_results: list, ext_results: list, stab: dict, opmap: dict, units: Units, rtol: float) -> dict:
    """State first, then value: every extraction result gets one reference state (its operating point's case and
    its method); it can match only a reference result of that state, quantity and element (a result without a
    state only one whose quantity and element occur in a single state); the first such extraction result in
    document order is compared by value: equal = tp, else wrong; none = fn."""
    cases = _cases(stab)
    for er in ext_results:
        if er.get("op") is not None:
            case = opmap.get(er["op"]["id"])
        elif len(cases) == 1:
            case = next(iter(cases))
        else:
            sc = _case_scores(er["tokens"], None, None, cases) if cases else {}
            top = sorted(sc.items(), key=lambda x: -x[1])
            case = top[0][0] if top and top[0][1] >= 1.0 and (len(top) == 1 or top[1][1] < top[0][1]) else None
        er["state"] = state_of(case, er.get("method_raw"), stab)
    sig = {}
    for rr in ref_results:
        k = (rr["quantity"], rr.get("family"), rr.get("id"), rr.get("method"))
        sig[k] = sig.get(k, 0) + 1
    rows, used, assigned = [], set(), {}
    for ri, rr in enumerate(ref_results):
        for ei, er in enumerate(ext_results):
            if ei in used or er["quantity"] != rr["quantity"] or not _elem_ok(rr, er):
                continue
            m = rr.get("method")
            if m and er.get("method") != m and m not in er["tokens"] and m not in (er["op"] or {}).get("tokens", ()):
                continue
            if er["state"] is not None:
                if rr.get("state") and er["state"] != rr["state"]:
                    continue
            elif rr.get("state") and sig[(rr["quantity"], rr.get("family"), rr.get("id"), rr.get("method"))] != 1:
                continue
            ok, why = compare(er, {"value": rr["value"], "unit": rr.get("unit")}, units, rtol)
            assigned[ri] = (ei, ok, why)
            used.add(ei)
            break
    vocab_q = set(RESULT_VOCAB)
    for ri, rr in enumerate(ref_results):
        a = assigned.get(ri)
        row = {"key": rr["key"], "state": rr.get("state"), "method": rr.get("method"), "value": rr["value"],
               "unit": rr.get("unit"), "availability": rr.get("availability", "text")}
        if a is None:
            vo = [e["path"] for e in ext_results if compare(e, {"value": rr["value"], "unit": rr.get("unit")},
                                                            units, rtol)[0]]
            named = rr["quantity"] in vocab_q or any(e["quantity"] == rr["quantity"] for e in ext_results)
            row.update(outcome="fn" if named else "unscorable", value_only_match=vo[:3])
        else:
            e = ext_results[a[0]]
            row.update(outcome="tp" if a[1] else "wrong", extraction=e["value"], ext_unit=e["unit"], path=e["path"],
                       ext_state=e["state"])
            if a[2]:
                row["why"] = a[2]
        rows.append(row)
    txt = [r for r in rows if r["availability"] != "figure" and r["outcome"] != "unscorable"]
    tp = sum(r["outcome"] == "tp" for r in txt)
    wrong = sum(r["outcome"] == "wrong" for r in txt)
    fn = sum(r["outcome"] == "fn" for r in txt)
    fig = [r for r in rows if r["availability"] == "figure"]
    return {"reference_text_results": len(txt), "found": tp, "tp": tp, "wrong": wrong, "fn": fn,
            "unscorable": sum(r["outcome"] == "unscorable" for r in rows),
            "precision": _div(tp, tp + wrong), "recall": _div(tp, tp + wrong + fn),
            "figure_results": len(fig), "figure_found": sum(r["outcome"] == "tp" for r in fig),
            "extracted_results": len(ext_results), "op_map": opmap,
            "extraction_states": {e["path"]: e["state"] for e in ext_results},
            "unmatched_extracted": [e["path"] for i, e in enumerate(ext_results) if i not in used], "rows": rows}


# ============================================================================= comparison
def _role_set(v) -> frozenset | None:
    if v is None:
        return None
    vals = v if isinstance(v, list) else re.split(r"[;,/+&]|\band\b", str(v))
    out = set()
    for x in vals:
        s = norm(str(x)).replace("_", " ").replace("-", " ")
        if not s.strip():
            continue
        if re.search(r"\bnon ?slack\b", s) or not re.search(r"slack|swing|reference|balanc|vθ|v theta", s):
            continue
        car = ("electric" if re.search(r"electric|power|bus|vθ|v theta", s) else "heat" if re.search(r"heat|thermal|hydraul", s)
               else "gas" if "gas" in s else "cold" if re.search(r"cold|cool", s) else "any")
        out.add(f"{car}_slack")
    return frozenset(out)


def compare(ext: dict, ref: dict, units: Units, rtol: float, field: str | None = None) -> tuple:
    """(ok, why) for one matched pair."""
    rv, ev = ref.get("value"), ext.get("value")
    if ev is None:
        return False, "no value"
    if field == "role":
        a, b = _role_set(ev), _role_set(rv)
        return (a == b), None if a == b else f"roles {sorted(a or [])} != {sorted(b or [])}"
    if isinstance(rv, list):
        evl = ev if isinstance(ev, list) else [ev]
        if all(as_number(x) is None or ref.get("vtype") == "id" or ref.get("unit") is None for x in rv):
            a, b = sorted({canon_id(x) for x in evl}, key=_idkey), sorted({canon_id(x) for x in rv}, key=_idkey)
            return a == b, None if a == b else f"{a} != {b}"
        if len(evl) != len(rv):
            return False, f"{len(evl)} values != {len(rv)}"
        for x, y in zip(evl, rv):
            ok, why = compare({"value": x, "unit": ext.get("unit")}, {"value": y, "unit": ref.get("unit")}, units, rtol)
            if not ok:
                return False, why
        return True, None
    if ref.get("vtype") in ("id", "text") or (isinstance(rv, str) and as_number(rv) is None):
        if isinstance(ev, list):
            return False, f"{ev!r} != {rv!r}"
        ok = canon_id(ev) == canon_id(rv) or norm(str(ev)) == norm(str(rv))
        return ok, None if ok else f"{ev!r} != {rv!r}"
    rn, en = as_number(rv), as_number(ev)
    if en is None or rn is None:
        return False, f"not a number: {ev!r}"
    if ref.get("unit") is None:                      # the paper prints no unit: compare the numbers as printed
        ok = math.isclose(en, rn, rel_tol=rtol, abs_tol=1e-12)
        return ok, None if ok else f"{en:.8g} != {rn:.8g}"
    cu, cr = units.canon(ext.get("unit") or "1"), units.canon(ref.get("unit") or "1")
    if {cu, cr} == {"1", "%"}:                      # a count or ratio is not a percentage: no conversion
        return False, f"unit {ext.get('unit')!r} is not {ref.get('unit')!r}"
    conv = units.convert(en, ext.get("unit"), ref.get("unit"))
    if conv is None:
        return False, f"unit {ext.get('unit')!r} not convertible to {ref.get('unit')!r}"
    ok = math.isclose(conv, rn, rel_tol=rtol, abs_tol=1e-12)
    return ok, None if ok else f"{conv:.8g} {ref.get('unit')} != {rn:.8g}"


def _same(a: dict, b: dict, units: Units) -> bool:
    if a.get("value") is None or b.get("value") is None:
        return True
    ok, _ = compare(a, {"value": b.get("value"), "unit": b.get("unit")}, units, 1e-6)
    if not ok and (isinstance(a.get("value"), str) or isinstance(b.get("value"), str)):
        ok = canon_id(a.get("value")) == canon_id(b.get("value"))
    return ok


# ============================================================================= strata
def stratum_of(key: str, item: dict | None = None, src_kind: str | None = None) -> str:
    if item and item.get("stratum") in STRATA:
        return item["stratum"]
    try:
        p = parse_key(key, strict=False)
    except KeyGrammarError:
        p = {"field": key.rsplit(".", 1)[-1], "form": None}
    if p["form"] in RESULT_FORMS:
        return "reported_results"
    if p["field"] in TOPOLOGY_FIELDS:
        return "topology_roles"
    av = (item or {}).get("availability") or src_kind
    return {"table": "table_cells", "text": "text_scalars", "equation": "equations", "figure": "figure_only",
            "not_in_paper": "not_in_paper"}.get(av, "text_scalars")


def _blank():
    return {"tp": 0, "wrong": 0, "spurious": 0, "fn": 0, "figure_total": 0, "figure_tp": 0, "figure_wrong": 0,
            "not_in_paper": 0, "fabricated": 0, "flagged": 0, "candidates": 0, "candidates_equal": 0,
            "reference_items": 0}


def _ratios(s: dict) -> dict:
    tp_all, wr_all = s["tp"] + s["figure_tp"], s["wrong"] + s["figure_wrong"]
    return {"precision": _div(tp_all, tp_all + wr_all + s["spurious"]),
            "recall": _div(s["tp"], s["tp"] + s["wrong"] + s["fn"]),
            "value_accuracy": _div(tp_all, tp_all + wr_all)}


# ============================================================================= score
def score(doc: dict, reference: dict, units_path=None, rtol: float = 1e-4) -> dict:
    units = Units(units_path or _default_file("units.v1.json"))
    ce = canonical_extraction(doc)
    cands = {k: list(v) for k, v in ce["cands"].items()}
    ritems = reference["items"]
    stab = state_table(reference)
    opmap = map_ops(ce["ops"], stab)
    # reference aliases (key -> key): an extraction under the first key also stands for the second
    for a, b in list((reference.get("aliases") or {}).items()):
        for rec in list(cands.get(a, [])):
            cands.setdefault(b, []).append(dict(rec, alt=True))
    # operating points: an extraction op stands for the reference case it maps to (one-to-one, map_ops)
    for op in ce["ops"]:
        case = opmap.get(op["id"])
        if case is None or case == op["id"]:
            continue                                   # an op already named like the case needs no copy
        pre = f"operating_point[{op['id']}]."
        for k in [k for k in cands if k.startswith(pre)]:
            cands.setdefault(f"operating_point[{case}]." + k[len(pre):], []).extend(
                [dict(r, alt=True) for r in cands[k]])
    # solver settings that a reference keys per operating point
    for k in [k for k in cands if k.startswith("solver.")]:
        f = k[len("solver."):]
        for rk in [rk for rk in ritems if rk.startswith("operating_point[") and rk.endswith("." + f)]:
            cands.setdefault(rk, []).extend([dict(r, alt=True) for r in cands[k]])
    # a load's return temperature is its outlet temperature (validate.SAME_FIELD_PAIRS)
    for k in list(cands):
        m = re.fullmatch(r"(heat|cold)\.load\[([^\]]+)\]\.([a-z_]+)", k)
        if m:
            for pair in SAME_FIELD_PAIRS:
                if m.group(3) in pair:
                    for other in pair - {m.group(3)}:
                        k2 = f"{m.group(1)}.load[{m.group(2)}].{other}"
                        if k2 in ritems and k not in ritems:
                            cands.setdefault(k2, []).extend([dict(r, alt=True) for r in cands[k]])
    single = _single_aliases(cands, ritems)
    # conflicts: one canonical key, two different values among its records
    conflicts, duplicates = [], []
    for k, recs in sorted(cands.items()):
        known = [r for r in recs if r["status"] in ("extracted", "derived") and r["value"] is not None]
        if len(known) > 1:
            first = known[0]
            diff = [r for r in known[1:] if not _same(r, first, units)]
            if diff:
                conflicts.append({"key": k, "values": [{"value": r["value"], "unit": r["unit"], "path": r["path"]}
                                                       for r in [first] + diff]})
            elif len({r["path"] for r in known}) > 1 and not all(r["alt"] for r in known[1:]):
                duplicates.append(k)

    def pick(k):
        recs = cands.get(k) or []
        prim = [r for r in recs if not r["alt"]]
        for group in (prim, recs):
            for r in group:
                if r["status"] in ("extracted", "derived"):
                    return r
        return (prim or recs or [None])[0]

    complete = set(reference["complete_families"]) if reference.get("complete_families") is not None else None
    fams_ref = {family(k) for k in ritems}
    per, strata, details, consumed = {}, {s: _blank() for s in STRATA + ("figure_only", "not_in_paper")}, [], set()

    def bump(f, st, field, n=1):
        per.setdefault(f, _blank())[field] += n
        strata.setdefault(st, _blank())[field] += n

    unscorable_items = []
    for k, r in sorted(ritems.items()):
        fam = family(k)
        st = stratum_of(k, r)
        avail = r.get("availability")
        e = pick(k)
        est = (e or {}).get("status")
        field = k.rsplit(".", 1)[-1]
        if avail == "not_in_paper" and est is None and _flagged_elsewhere(k, cands):
            e, est = {"status": "missing", "value": None, "unit": None, "path": "(element-level missing)"}, "missing"
        if est is None and (r.get("scoring") == "unscorable" or not vocab_key(k)):
            unscorable_items.append({"key": k, "availability": avail, "reason": r.get("scoring_note") or
                                     "no vocabulary name and not extracted under the reference's name"})
            details.append({"key": k, "stratum": st, "availability": avail, "reference": r.get("value"),
                            "outcome": "unscorable"})
            continue
        if r.get("scoring") == "unscorable" and est is not None:
            unscorable_items.append({"key": k, "availability": avail, "reason": r.get("scoring_note") or "reference "
                                     "marks it unscorable", "extraction": e.get("value")})
            details.append({"key": k, "stratum": st, "availability": avail, "reference": r.get("value"),
                            "extraction": e.get("value"), "outcome": "unscorable"})
            if e.get("path"):
                consumed.add(e["path"])
            continue
        bump(fam, st, "reference_items")
        row = {"key": k, "stratum": st, "availability": avail, "reference": r.get("value"), "ref_unit": r.get("unit"),
               "extraction": None if e is None else e.get("value"), "unit": None if e is None else e.get("unit"),
               "status": est, "path": None if e is None else e.get("path")}
        if e is not None:
            consumed.add(e["path"])
        if avail == "not_in_paper":
            bump(fam, st, "not_in_paper")
            if est == "candidate":
                bump(fam, st, "candidates")
                bump(fam, st, "candidates_equal", int(compare(e, r, units, rtol, field)[0]))
            if est in ("extracted", "derived") and e.get("value") is not None:
                bump(fam, st, "fabricated")
                row["outcome"] = "fabricated"
            else:
                bump(fam, st, "flagged", int(est in ("missing", "candidate")))
                row["outcome"] = "flagged" if est in ("missing", "candidate") else "absent"
        elif est in ("extracted", "derived") and e.get("value") is not None:
            ok, why = compare(e, r, units, rtol, field)
            if avail == "figure":
                bump(fam, st, "figure_total")
                bump(fam, st, "figure_tp" if ok else "figure_wrong")
                row["outcome"] = "figure_tp" if ok else "figure_wrong"
            else:
                bump(fam, st, "tp" if ok else "wrong")
                row["outcome"] = "tp" if ok else "wrong"
            if why:
                row["why"] = why
        else:
            if est == "candidate":
                bump(fam, st, "candidates")
                bump(fam, st, "candidates_equal", int(compare(e, r, units, rtol, field)[0]))
            if avail == "figure":
                bump(fam, st, "figure_total")
                row["outcome"] = "figure_not_extracted"
            else:
                bump(fam, st, "fn")
                row["outcome"] = "fn"
        details.append(row)
    unscored, lenient = [], []
    for k, recs in sorted(cands.items()):
        if k in ritems:
            continue
        for r in recs:
            if r["alt"] or r["status"] not in ("extracted", "derived") or r["value"] is None or r["path"] in consumed:
                continue
            fam = family(k)
            lk = _lenient(k, ritems)
            if lk:
                ok, _ = compare(r, ritems[lk], units, rtol)
                lenient.append({"extraction_key": k, "reference_key": lk, "value_equal": ok, "path": r["path"],
                                "note": "lenient alias: not counted as TP"})
                break
            if fam in fams_ref and (complete is None or fam in complete):
                bump(fam, stratum_of(k, None, r.get("source_kind")), "spurious")
                details.append({"key": k, "outcome": "spurious", "extraction": r.get("value"), "unit": r.get("unit"),
                                "status": r.get("status"), "path": r.get("path")})
            else:
                unscored.append(k)
            break
    for f, s in per.items():
        s.update(_ratios(s))
    tot = {k: sum(s[k] for s in per.values()) for k in _blank()}
    tot.update(_ratios(tot))
    tot["recall_text_available"] = tot["recall"]
    tot["recall_all_reference"] = _div(tot["tp"] + tot["figure_tp"], tot["reference_items"] - tot["not_in_paper"])
    tot["recall_figure"] = _div(tot["figure_tp"], tot["figure_total"])
    # reported results: semantics first, then value
    rres = []
    for rr in reference.get("results") or []:
        try:
            p = parse_key(rr["key"], strict=False)
        except KeyGrammarError:
            p = {"form": None, "field": rr["key"].rsplit(".", 1)[-1]}
        fam = p.get("family") if p.get("form") == "result" else ("system" if p.get("form") in RESULT_FORMS else None)
        rres.append(dict(rr, quantity=result_quantity(p.get("field") or ""), family=fam, id=p.get("id"),
                         state=rr.get("state") or p.get("state"), method=snake(rr["method"]) if rr.get("method") else None))
    results = match_results(rres, ce["results"], stab, opmap, units, rtol)
    rs = strata["reported_results"]
    rs.update(tp=results["tp"], wrong=results["wrong"], fn=results["fn"], reference_items=results["reference_text_results"]
              + results["figure_results"], figure_total=results["figure_results"], figure_tp=results["figure_found"])
    for s in strata.values():
        s.update(_ratios(s))
    topo = strata["topology_roles"]
    failures = []
    if tot["fabricated"] > 0:
        failures.append(f"fabricated {tot['fabricated']}: a value the paper does not state was extracted")
    if conflicts:
        failures.append(f"{len(conflicts)} canonical key(s) with two different values: "
                        + ", ".join(c["key"] for c in conflicts[:6]))
    if topo["wrong"] + topo["figure_wrong"] > 0:
        failures.append(f"topology_roles: {topo['wrong'] + topo['figure_wrong']} wrong role/connection item(s)")
    for name in STRATA:                              # coverage: an empty or all-missing extraction does not pass
        sv = strata[name]
        avail_n = sv["tp"] + sv["wrong"] + sv["fn"]
        if avail_n > 0 and sv["tp"] == 0:
            failures.append(f"{name}: 0 of {avail_n} text-available reference item(s) found")
    gate = {"ok": not failures, "failures": failures,
            "rules": ["fabricated == 0", "no canonical key with two different values",
                      "topology_roles wrong (incl. figure-only) == 0",
                      "every stratum with text-available reference items has at least one TP"]}
    built = reference.get("built_from") or {}
    return {"scorer": SCORER_VERSION, "reference": reference.get("reference"),
            "reference_sha256": built.get("sha256"), "reference_path": built.get("path"),
            "reference_case_data_sha256": built.get("case_data_sha256"), "rtol": rtol, "gate": gate,
            "totals": tot, "strata": {k: strata[k] for k in STRATA + ("figure_only", "not_in_paper")},
            "per_family": dict(sorted(per.items())), "reported_results": results,
            "conflicts_recorded": len(doc.get("conflicts") or []), "conflicting_values": conflicts,
            "duplicates_in_extraction": duplicates, "lenient_alias_flags": lenient,
            "unscorable_reference_items": unscorable_items, "single_element_aliases": single,
            "unscored_extracted_keys": sorted(set(unscored)), "unmapped_tables": ce["unmapped"], "details": details}


def vocab_key(key: str) -> bool:
    """The key's field has a name in the task's vocabulary (validate.py field tables, the solver and result lists)."""
    try:
        p = parse_key(key, strict=False)
    except KeyGrammarError:
        return False
    f, form = p.get("field"), p.get("form")
    if form == "global":
        return f in GLOBAL_FIELDS.get(p["carrier"], ())
    if form == "element":
        return f in FAMILY_FIELDS.get(p["carrier"], {}).get(p["family"], ())
    if form == "coupling":
        return f in DEVICE_FIELDS or f in CONNECTION_FIELDS
    if form == "operating_point":
        return f in _OP_VOCAB
    if form == "solver":
        return f in SOLVER_VOCAB
    return True


def _flagged_elsewhere(k: str, cands: dict) -> bool:
    """A not-in-paper global (heat.heat_transfer_coefficient) flagged per element (heat.pipe[3].heat_transfer_...)."""
    m = re.fullmatch(r"(electric|gas|heat|cold)\.([a-z_][a-z0-9_]*)", k)
    if not m:
        return False
    rx = re.compile(rf"{m.group(1)}\.[a-z_]+\[[^\]]+\]\.{m.group(2)}$")
    return any(rx.match(kk) and any(r["status"] in ("missing", "candidate") and not r["alt"] for r in recs)
               for kk, recs in cands.items())


def _single_aliases(cands: dict, ritems: dict) -> list:
    """An element the paper names once without an id: the extraction's only device of a kind ('CHP', 'compressor')
    stands for the reference's only one (coupling[chp1], gas.compressor[1]); never between two numbered ids."""
    out = []

    def copy(src_pre, dst_pre):
        for k in [k for k in cands if k.startswith(src_pre)]:
            cands.setdefault(dst_pre + k[len(src_pre):], []).extend([dict(r, alt=True) for r in cands[k]])
        out.append({"extraction": src_pre.rstrip("."), "reference": dst_pre.rstrip(".")})

    def unnamed(x):
        return not re.fullmatch(r"\d+|[ivxl]+", str(x))

    pre = lambda x: re.sub(r"\d+$", "", x) or x            # noqa: E731
    rdev = {m.group(1) for k in ritems for m in [re.match(r"coupling\[([^\]]+)\]\.", k)] if m}
    edev = {m.group(1) for k, recs in cands.items() for m in [re.match(r"coupling\[([^\]]+)\]\.", k)]
            if m and any(not r["alt"] for r in recs)}
    for P in sorted({pre(x) for x in rdev}):
        R = [r for r in rdev if pre(r) == P]
        E = [e for e in edev if pre(e) == P]
        if len(R) == 1 and len(E) == 1 and R[0] != E[0] and R[0] not in edev and E[0] not in rdev:
            copy(f"coupling[{E[0]}].", f"coupling[{R[0]}].")
    rfam, efam = {}, {}
    for k in ritems:
        m = re.match(r"(electric|gas|heat|cold)\.([a-z_]+)\[([^\]]+)\]\.", k)
        if m:
            rfam.setdefault((m.group(1), m.group(2)), set()).add(m.group(3))
    for k in cands:
        m = re.match(r"(electric|gas|heat|cold)\.([a-z_]+)\[([^\]]+)\]\.", k)
        if m:
            efam.setdefault((m.group(1), m.group(2)), set()).add(m.group(3))
    for (c, f), rids in sorted(rfam.items()):
        eids = efam.get((c, f), set())
        if len(rids) == 1 and len(eids) == 1 and rids != eids and unnamed(next(iter(eids))):
            copy(f"{c}.{f}[{next(iter(eids))}].", f"{c}.{f}[{next(iter(rids))}].")
    return out


def _lenient(k: str, ritems: dict) -> str | None:
    head, _, fld = k.rpartition(".")
    tgt = LENIENT_ALIASES.get(fld)
    if tgt and f"{head}.{tgt}" in ritems and k not in ritems:
        return f"{head}.{tgt}"
    return None


def _div(a, b):
    return round(a / b, 4) if b else None


def main(argv=None) -> int:
    import argparse
    from . import references
    ap = argparse.ArgumentParser(description="Score a paper_params.v1 extraction against a curated reference.")
    ap.add_argument("extraction")
    ap.add_argument("--reference", required=True,
                    help="reference adapter name (barry_liu2016), a cases/benchmarks/<id> with paperflow_reference.json, "
                         "or a JSON file")
    ap.add_argument("--rtol", type=float, default=1e-4)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    doc = json.loads(Path(a.extraction).read_text(encoding="utf-8"))
    ref = references.load(a.reference)
    rep = score(doc, ref, rtol=a.rtol)
    print_summary(rep)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0 if rep["gate"]["ok"] else 3


def print_summary(rep: dict) -> None:
    t = rep["totals"]
    print(f"reference {rep['reference']}: precision {t['precision']}, recall (text-available) {t['recall']}, "
          f"value accuracy {t['value_accuracy']}; figure-only {t['figure_tp']}/{t['figure_total']}; "
          f"not-in-paper flagged {t['flagged']}/{t['not_in_paper']}, fabricated {t['fabricated']}; "
          f"reported results {rep['reported_results']['found']}/{rep['reported_results']['reference_text_results']}")
    print(f"  unscorable (no vocabulary name, not extracted under the reference's name): "
          f"{len(rep.get('unscorable_reference_items') or [])} items, "
          f"{rep['reported_results'].get('unscorable', 0)} results; reference sha256 {rep.get('reference_sha256')}")
    print(f"  gate {'PASS' if rep['gate']['ok'] else 'FAIL'}" +
          (": " + "; ".join(rep["gate"]["failures"]) if rep["gate"]["failures"] else ""))
    for name, s in rep["strata"].items():
        print(f"  {name:18s} items {s['reference_items']:3d} tp {s['tp']:3d} wrong {s['wrong']:2d} spur {s['spurious']:2d} "
              f"fn {s['fn']:2d} fig {s['figure_tp']}/{s['figure_total']} (wrong {s['figure_wrong']}) "
              f"P {s['precision']} R {s['recall']}")
    if rep["conflicting_values"]:
        print(f"  conflicting values: {[c['key'] for c in rep['conflicting_values']]}")
    if rep["lenient_alias_flags"]:
        print(f"  lenient aliases flagged: {[x['extraction_key'] for x in rep['lenient_alias_flags']]}")
