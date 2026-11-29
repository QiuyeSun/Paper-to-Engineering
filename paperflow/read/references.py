"""Reference loaders: curated benchmark data -> the scorer's canonical reference (keys in the grammar of score.py).

The curated files (cases/benchmarks/**) are read here and only here, by the scorer, after the agent has finished;
they never enter the agent's sandbox (task.py checks every file under cases/benchmarks/).

    load("barry_liu2016")          Liu et al. 2016 (Barry Island) adapter over barry_liu2016_paper.json
    load("<benchmark id>")         cases/benchmarks/<id>/paperflow_reference.json (generic format, below)
    load("/path/ref.json")         a reference file in the generic format (or the internal canonical form)

Generic format (paperflow_reference.json):
    {"reference": "<id>", "paper": "<short_id>",
     "items": [{"key": "<canonical key>", "value": ..., "unit": "<units.v1 unit or null>",
                "kind": "table|text|equation|figure|not_in_paper",
                "stratum": "table_cells|text_scalars|equations|topology_roles" (optional; derived from key and kind),
                "anchor": {"page": N, "locator": "...", "quote": "..."},
                "scoring": "unscorable", "scoring_note": "..." (optional: reported, never counted)}],
     "reported_results": [{"key": "result[<state>]....", "value": ..., "unit": "...", "state": "<state>",
                           "kind": "text|table|equation|figure" (optional, default text), "method": "..." (optional)}],
     "states": {"<state>": {"kind": "power_flow|energy_flow|optimal_dispatch|time_series|...",
                            "case": "<case id>" (default: the state), "method": "<method label>" or null (the paper's
                            own), "description": "...", "keywords": [...]}} (optional; score.map_ops / state_of),
     "aliases": {"<key>": "<key>"} (optional), "complete_families": ["heat.pipe[*].length", ...] (optional)}
Keys are checked with score.parse_key; a key that does not parse is an error, an id that is not canonical is
normalised and reported (`key_normalized`).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .score import RESULT_FORMS, STRATA, KeyGrammarError, make_key, parse_key

REPO_DIR = Path(__file__).resolve().parent.parent.parent
BENCHMARK_DIR = REPO_DIR / "cases" / "benchmarks"
BARRY = BENCHMARK_DIR / "barry_liu2016" / "barry_liu2016_paper.json"
GENERIC_NAME = "paperflow_reference.json"
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9}
KINDS = ("table", "text", "equation", "figure", "not_in_paper")


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _bus(b) -> str:
    return str(ROMAN.get(str(b).lower(), b))


def _rel(path: Path) -> str:
    p = Path(path).resolve()
    return p.relative_to(REPO_DIR).as_posix() if REPO_DIR in p.parents else str(path)


# ============================================================================= Barry Island (Liu et al. 2016)
def barry_liu2016(path: Path = BARRY) -> dict:
    """Items keep the curators' availability (NOTICE.txt and the file's anchors): table / text / equation = in the
    MinerU text; figure = only in a figure (Fig. 10 heat loads, Fig. 11 line lengths and source buses, Fig. 12
    results); not_in_paper = inferred or assumed by the curators (ambient temperature, friction law, water
    properties).  Roles and the source node list come from Table 3 (unlabelled in MinerU) and Table 4."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    items = {}

    def add(key, value, unit, avail, anchor, stratum=None, vtype="number"):
        parse_key(key)
        items[key] = {"value": value, "unit": unit, "availability": avail, "anchor": anchor, "vtype": vtype}
        if stratum:
            items[key]["stratum"] = stratum

    heat = d["network"]["heat"]
    for p in heat["pipes"]:
        i = str(int(p["id"]))
        add(f"heat.pipe[{i}].from_node", str(p["from"]), None, "table", "Table 4", "table_cells", "id")
        add(f"heat.pipe[{i}].to_node", str(p["to"]), None, "table", "Table 4", "table_cells", "id")
        add(f"heat.pipe[{i}].length", p["L_m"], "m", "table", "Table 4")
        add(f"heat.pipe[{i}].diameter", p["D_mm"], "mm", "table", "Table 4")
        add(f"heat.pipe[{i}].heat_transfer_coefficient", p["lambda_W_mK"], "W/(m K)", "table", "Table 4")
        add(f"heat.pipe[{i}].roughness", p["rough_mm"], "mm", "table", "Table 4")
    for n in heat["nodes"]:
        if n.get("load_MW") is not None:
            add(f"heat.node[{n['id']}].heat_load", n["load_MW"], "MWth", "figure", "Fig. 10 labels")
    mh = d["model"]["heat"]
    consts = {c["name"]: c for c in d.get("constants", [])}
    add("heat.supply_temperature", mh["Ts_supply_C"], "°C", "text", "Sec. 6.1.2 (1)")
    add("heat.load_outlet_temperature", mh["To_load_C"], "°C", "text", "Sec. 6.1.2 (2)")
    add("heat.specific_heat", mh["cp_J_kgK"], "J/(kg K)", "text", consts.get("cp_J_kgK", {}).get("anchor", "Eq. (5) text"))
    add("heat.slack_node", str(mh["slack_node"]), None, "text", "Sec. 6.1.2: node 1 is the heat slack node",
        "topology_roles", "id")
    units = d["model"]["coupling"]["units"]
    src_nodes = sorted({str(u["heat_node"]) for u in units}, key=lambda s: (0, int(s)) if s.isdigit() else (1, s))
    # data trap barry-source-nodes-text: Sec. 6.1.2 prints nodes 1, 11 and 31; Table 4 (pipes 30-32) and Fig. 10
    # put the sources at 1, 31 and 32
    add("heat.source_nodes", src_nodes, None, "table", "Table 4 rows 30-32 (text Sec. 6.1.2 differs)",
        "topology_roles", "id")
    add("heat.ambient_temperature", mh["Ta_C"], "°C", "not_in_paper", "constants Ta_C (inferred)")
    add("heat.density", consts.get("rho_kg_m3", {}).get("value"), "kg/m3", "not_in_paper", "constants rho (assumed)")
    add("heat.kinematic_viscosity", consts.get("nu_m2_s", {}).get("value"), "m2/s", "not_in_paper",
        "constants nu (assumed)")
    add("heat.friction_model", mh.get("friction_law"), None, "not_in_paper", "model.heat.friction_detail", vtype="text")
    for st in d["states"]:
        for e in st.get("expected", []):
            ht = e.get("heat_totals") or {}
            if "total_load_MW" in ht:
                add("heat.total_heat_load", ht["total_load_MW"], "MWth", "text", "Sec. 6.1.2 (printed 2:164 by MinerU)")
    el = d["network"]["electric"]
    add("electric.base_power", el["base_MVA"], "MVA", "text", "Sec. 6.1.1 (1)")
    add("electric.base_voltage", el["base_kV"], "kV", "text", "Sec. 6.1.1 (1)")
    add("electric.slack_bus", _bus(el["slack_bus"]), None, "text", "Sec. 6.1.1", "topology_roles", "id")
    add("electric.line_r_per_length", el["cable_r_ohm_km"], "Ω/km", "text", "Sec. 6.1.1 (2)")
    add("electric.line_x_per_length", el["cable_x_ohm_km"], "Ω/km", "text", "Sec. 6.1.1 (2)")
    for ln in el["lines"]:
        a, b = sorted([_bus(ln["from_bus"]), _bus(ln["to_bus"])], key=lambda s: (0, int(s)) if s.isdigit() else (1, s))
        add(f"electric.line[{a}-{b}].length", ln["length_m"], "m", "figure", "Fig. 11")
    if len(el["transformers"]) == 1:
        t = el["transformers"][0]
        add("electric.transformer[#1].rated_power", t["S_MVA"], "MVA", "text", "Sec. 6.1.1 (3)")
        add("electric.transformer[#1].impedance_pct", t["z_pct"], "%", "text", "Sec. 6.1.1 (3)")
        add("electric.transformer[#1].x_over_r", t["X_over_R_dimless"], "1", "text", "Sec. 6.1.1 (3)")
        hv, lv = (float(x) for x in str(t["rating_kV"]).split("/"))
        add("electric.transformer[#1].rated_voltage_hv", hv, "kV", "text", "Sec. 6.1.1 (3)")
        add("electric.transformer[#1].rated_voltage_lv", lv, "kV", "text", "Sec. 6.1.1 (3)")
    for ld in el["loads"]:
        add(f"electric.load[{_bus(ld['bus'])}].p", ld["P_MW"], "MWe", "equation", "Sec. 6.1.1 (4)")
        add(f"electric.load[{_bus(ld['bus'])}].power_factor", ld["power_factor_dimless"], "1", "text", "Sec. 6.1.1 (5)")
    vset = {_bus(v["bus"]): v["Vm_pu"] for v in el["voltage_setpoints"]}
    aliases = {}
    sid_of_bus, sid_of_node = {}, {}
    for u in units:
        sid = "source" + re.sub(r"\D", "", u["unit"])
        bus = _bus(u["bus"])
        sid_of_bus[bus], sid_of_node[str(u["heat_node"])] = sid, sid
        role = str(u.get("role") or "")
        if "heat_to_power_ratio_cm_dimless" in u:
            add(f"coupling[{sid}].heat_to_power_ratio", u["heat_to_power_ratio_cm_dimless"], "1", "text", u["anchor"])
        if "Z_ratio_dimless" in u:
            add(f"coupling[{sid}].z_ratio", u["Z_ratio_dimless"], "1", "text", u["anchor"])
        if "P_con_MW" in u:
            # data trap barry-pcon2-unit: printed "0.6 MWth", an electric power
            add(f"coupling[{sid}].p_condensing", u["P_con_MW"], "MWe", "text", u["anchor"] + " (printed MWth)")
            add(f"coupling[{sid}].heat_condensing", 0.0, "MWth", "text", "Sec. 6.1.3: heat generation zero in full "
                "condensing mode")
        if "P_fixed_MW" in u:
            add(f"coupling[{sid}].p_electric", u["P_fixed_MW"], "MWe", "text", u["anchor"])
        # roles: Table 3 (unlabelled in MinerU) "Source 1 (electricity slack busbar)", "Source 2 (heat slack node)",
        # "Source 3 (non-slack)"; the Sec. 5 assumption reverses the first two (data trap barry-slack-labels)
        slack = [c for c, w in (("electric_slack", "electric slack"), ("heat_slack", "heat slack")) if w in role]
        add(f"coupling[{sid}].role", "+".join(slack) if slack else "non_slack", None, "table",
            "Table 3 (unlabelled in MinerU), p. 9", "topology_roles", "role")
        # which source sits at which node / bus: the text gives the slacks (Source 2 = heat slack node 1, Source 1 =
        # electric slack busbar ix); the other connections are drawn only in Figs. 10-11
        add(f"coupling[{sid}].heat_node", str(u["heat_node"]), None,
            "text" if str(u["heat_node"]) == str(mh["slack_node"]) else "figure", "Fig. 10 / Sec. 6.1.2 + Table 3",
            "topology_roles", "id")
        add(f"coupling[{sid}].bus", bus, None, "text" if bus == _bus(el["slack_bus"]) else "figure",
            "Fig. 11 / Sec. 6.1.1 + Table 3", "topology_roles", "id")
        if bus in vset:
            add(f"coupling[{sid}].vm_setpoint", vset[bus], "pu", "text", "Sec. 6.1.1 (6)")
            aliases[f"electric.bus[{bus}].vm_setpoint"] = f"coupling[{sid}].vm_setpoint"
        if sid == "source1":
            add("coupling[source1].va_setpoint", 0.0, "deg", "text", "Sec. 6.1.1 (7)")
    for st in d["states"]:
        if st["state_id"] == "optimal_dispatch":
            cfg = st["boundary"]["configuration"]
            for letter in "abc":
                m = re.search(rf"\b{letter} = \(([^)]*)\)", cfg)
                if m:
                    for k, v in enumerate(m.group(1).split(","), start=1):
                        # the paper prints no unit for a_i, b_i, c_i (only the cost f in GBP/h): compare as printed
                        add(f"coupling[source{k}].cost_{letter}", float(v), None, "equation", "Eq. (32) text")
    if "1e-3" in d["model"]["heat"].get("solver_stop_published", ""):
        add("solver.tolerance", 1e-3, "1", "text", "Sec. 5.1 step (12) / Sec. 6.2")
    states = {"islanded_coupled_power_flow": {"kind": "power_flow"}, "optimal_dispatch": {"kind": "optimal_dispatch"},
              "five_node_example": {"kind": "example"}}
    problem_state = {"power_flow": "islanded_coupled_power_flow", "optimal_dispatch": "optimal_dispatch",
                     "five_node_example": "five_node_example"}
    results = []

    def res(key, value, unit, state, avail, method=None):
        parse_key(key)
        r = {"key": key, "value": value, "unit": unit, "state": state, "availability": avail}
        if method:
            r["method"] = method
        results.append(r)

    for st in d["states"]:
        sid_ = st["state_id"]
        if sid_ in ("sincal_heat_only", "ipsa_electric_only"):    # validation runs repeating the coupled state
            continue
        for e in st.get("expected", []):
            for h in e.get("heat_sources", []):
                res(f"result[{sid_}].heat.source[{sid_of_node[str(h['node'])]}].heat_output", h["injection_MW"],
                    "MWth", sid_, "text" if h["injection_MW"] in (1.0553, 0.3797) else "figure")
            for s in e.get("electric_sources", []):
                res(f"result[{sid_}].electric.generator[{sid_of_bus[_bus(s['bus'])]}].p", s["P_MW"], "MWe", sid_,
                    "text" if s["P_MW"] == 0.5 else "figure")
            for pf in e.get("pipe_flows", []):
                res(f"result[{sid_}].heat.pipe[{int(pf['pipe'])}].mass_flow", abs(pf["m_kg_s"]), "kg/s", sid_, "figure")
            for it in e.get("iterations", []):
                s2 = problem_state.get(it["problem"], it["problem"])
                res(f"result[{s2}].system.iterations", it["count"], "1", s2, "text", it["method"])
            for dsp in e.get("dispatch", []):
                sid2 = "source" + re.sub(r"\D", "", dsp["unit"])
                res(f"result[{sid_}].electric.generator[{sid2}].cost", dsp["cost_GBP_h"], "£/h", sid_, "text")
                res(f"result[{sid_}].electric.generator[{sid2}].p", dsp["P_MW"], "MWe", sid_, "figure")
                res(f"result[{sid_}].heat.source[{sid2}].heat_output", dsp["Phi_MW"], "MWth", sid_, "figure")
            dt = e.get("dispatch_totals") or {}
            if "incremental_cost_GBP_MWh" in dt:
                res(f"result[{sid_}].system.incremental_cost", dt["incremental_cost_GBP_MWh"], "£/MWh", sid_, "text")
            if "total_cost_GBP_h" in dt:
                res(f"result[{sid_}].system.total_cost", dt["total_cost_GBP_h"], "£/h", sid_, "text")
            if "power_flow_total_cost_GBP_h" in dt:
                s2 = problem_state["power_flow"]
                res(f"result[{s2}].system.total_cost", dt["power_flow_total_cost_GBP_h"], "£/h", s2, "text")
    seen, uniq = set(), []
    for r in results:
        k = (r["key"], r.get("method"))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    # families in which the curated set lists every element: an extra extracted element there is spurious.  The
    # transformer and coupling families are not complete (the paper's five 11/0.433 kV feeder transformers and its
    # circulation pumps are not in the curated model), so extra elements there are left unscored.
    complete = sorted({re.sub(r"\[[^\]]*\]", "[*]", k) for k in items
                       if k.startswith(("heat.pipe[", "heat.node[", "electric.line[", "electric.load["))}
                      | {k for k in items if "[" not in k})
    return {"reference": d.get("case_id", "barry_liu2016/paper"), "format": "paperflow-reference/2",
            "complete_families": complete, "built_from": {"path": _rel(path), "sha256": _sha(path)},
            "items": items, "aliases": aliases, "results": uniq, "states": states}


# ============================================================================= generic references
def load_generic(path: Path) -> dict:
    """A paperflow_reference.json (format in the module docstring) -> the scorer's internal reference."""
    path = Path(path)
    d = json.loads(path.read_text(encoding="utf-8"))
    raw = d.get("items") or []
    if isinstance(raw, dict):
        raw = [dict(v, key=k) for k, v in raw.items()]
    items, errors, normalized = {}, [], []
    for n, it in enumerate(raw):
        key = it.get("key")
        try:
            p = parse_key(key, strict=False)
        except (KeyGrammarError, TypeError) as e:
            errors.append(f"items[{n}]: {e}")
            continue
        k = make_key(p)
        if k != key:
            normalized.append({"key": key, "as": k})
        avail = it.get("kind") or it.get("availability")
        if avail not in KINDS:
            errors.append(f"items[{n}] {key}: kind {avail!r} is not one of {KINDS}")
            continue
        st = it.get("stratum")
        if st is not None and st not in STRATA:
            errors.append(f"items[{n}] {key}: stratum {st!r} is not one of {STRATA}")
            continue
        if k in items:
            errors.append(f"items[{n}]: duplicate key {k}")
            continue
        field = p.get("field")
        vtype = "role" if field == "role" else ("id" if field in ("bus", "node", "heat_node", "gas_node", "cold_node",
                                                                 "slack_node", "slack_bus", "source_nodes",
                                                                 "from_node", "to_node", "from_bus", "to_bus")
                                                else ("text" if isinstance(it.get("value"), str) else "number"))
        items[k] = {"value": it.get("value"), "unit": it.get("unit"), "availability": avail, "vtype": vtype,
                    "anchor": it.get("anchor")}
        if st:
            items[k]["stratum"] = st
        if it.get("scoring") is not None:
            if it["scoring"] != "unscorable":
                errors.append(f"items[{n}] {key}: scoring {it['scoring']!r} is not 'unscorable'")
                continue
            items[k].update(scoring="unscorable", scoring_note=it.get("scoring_note"))
    results = []
    for n, rr in enumerate(d.get("reported_results") or d.get("results") or []):
        key = rr.get("key")
        try:
            p = parse_key(key, strict=False)
        except (KeyGrammarError, TypeError) as e:
            errors.append(f"reported_results[{n}]: {e}")
            continue
        if p["form"] not in RESULT_FORMS:
            errors.append(f"reported_results[{n}] {key}: not a result[...] key")
            continue
        k = make_key(p)
        if k != key:
            normalized.append({"key": key, "as": k})
        r = {"key": k, "value": rr.get("value"), "unit": rr.get("unit"), "state": rr.get("state") or p.get("state"),
             "availability": rr.get("kind") or rr.get("availability") or "text"}
        if rr.get("method"):
            r["method"] = rr["method"]
        results.append(r)
    if errors:
        raise ValueError(f"{path}: {len(errors)} invalid reference entr(y/ies): " + "; ".join(errors[:20]))
    states = dict(d.get("states") or {})
    for op in d.get("operating_points") or []:
        if isinstance(op, dict) and op.get("id"):
            states.setdefault(op["id"], {"kind": op.get("kind")})
    aliases = {}
    for a, b in (d.get("aliases") or {}).items():
        aliases[make_key(parse_key(a, strict=False))] = make_key(parse_key(b, strict=False))
    return {"reference": d.get("reference") or d.get("paper") or path.parent.name, "format": "paperflow-reference/2",
            "complete_families": d.get("complete_families"), "built_from": {"path": _rel(path), "sha256": _sha(path)},
            "items": items, "results": results, "states": states, "aliases": aliases, "key_normalized": normalized}


def generic_references(bench: Path = BENCHMARK_DIR) -> dict:
    """{benchmark id: path} of every cases/benchmarks/<id>/paperflow_reference.json."""
    return {p.parent.name: p for p in sorted(Path(bench).glob(f"*/{GENERIC_NAME}"))} if Path(bench).is_dir() else {}


ADAPTERS = {"barry_liu2016": barry_liu2016, "liu2016_barry": barry_liu2016}


def load(name_or_path: str) -> dict:
    if name_or_path in ADAPTERS:
        return ADAPTERS[name_or_path]()
    gen = generic_references()
    if name_or_path in gen:
        return load_generic(gen[name_or_path])
    for bid, gp in gen.items():                     # by the paper's short_id or the reference id
        try:
            head = json.loads(gp.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if name_or_path in (head.get("short_id"), head.get("paper"), head.get("reference")):
            return load_generic(gp)
    p = Path(name_or_path)
    if p.is_dir() and (p / GENERIC_NAME).is_file():
        return load_generic(p / GENERIC_NAME)
    d = json.loads(p.read_text(encoding="utf-8"))
    items = d.get("items")
    if isinstance(items, list) or (isinstance(items, dict) and any("kind" in v and "availability" not in v
                                                                    for v in items.values())):
        return load_generic(p)
    return d                                         # already in the internal canonical form
