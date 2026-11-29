"""Input records for the ledger, from the two input modes (trusted side; never staged into a sandbox).

    gold_records(paper_id, specs=None)       -> (records, info)   curated benchmark via paperflow.read.references
    chained_records(paper_params, label)      -> (records, info)   S8/S8b paper_params.json via
                                                                    paperflow.read.score.canonical_extraction
    DEFAULT_SPECS[paper_id]                   registered draft choices for values the paper does not give

Gold (liu2016_barry).  Every one of the 279 reference items becomes one record: availability table / text /
equation -> original_extracted, figure -> figure_curated (the curators read it off Fig. 10 / Fig. 11; provenance
{benchmark_sha256, key}), not_in_paper -> the registered spec (assumption or calibrated, with range and rationale)
or missing.  The reference adapter omits a few structural facts that the case needs; they are taken from the same
benchmark file (its sha256 equals the reference's built_from sha256, checked) with their own provenance key:
the bus inventory and the end buses of the lines and the transformer (Fig. 11, figure_curated), the paper's
electric model without line charging and without an off-nominal ratio (original_derived: Sec. 6.1.1 gives r, x,
S, z and X/R only; data trap barry-transformer-tap), the heat model conventions of Eqs. 6-8 (original_derived),
the local-loss factor alpha (S6 inferred constant, assumption) and the boundary values of the two validation
states (Fig. 12(a) printed values used as inputs of sincal_heat_only / ipsa_electric_only; never evidence).
Reported results are never records.

Chained.  The first primary record of each canonical key: extracted -> original_extracted, derived ->
original_derived (provenance {s8_path}), candidate -> missing (an S8 candidate never counts as original), missing ->
missing with the paper_params where_to_find (figure holes keep kind 'figure': they close only through a
human-confirmed figure sheet).  Reported results never enter.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Mapping, Optional

from . import ledger as LG

STATUS_OF_AVAILABILITY = {"table": "original_extracted", "text": "original_extracted",
                          "equation": "original_extracted", "figure": "figure_curated"}
STATUS_OF_S8 = {"extracted": "original_extracted", "derived": "original_derived"}
_SPEC_KEYS = ("status", "value", "unit", "range", "rationale", "calibration_target", "class", "affects")


class RecordsError(ValueError):
    pass


def _sha_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ============================================================================================ registered specs
# Draft choices for values a paper does not give (S6-registered inferred constants and the S9 design's Liu ledger).
# A spec never turns case data into an assumption (ledger.check refuses it).  WP7's ledger_A0.json is the
# registered version; these are the defaults of the gold draft.
DEFAULT_SPECS = {
    "liu2016_barry": {
        "heat.ambient_temperature": {
            "status": "calibrated", "range": [9.0, 11.0], "calibration_target": "BARRY-C-SLACK",
            "rationale": "not stated in the paper (Eq. 6 uses Ta symbolically); 10 degC is the curators' inferred "
                         "value, fitted to the printed slack heat (S6 policy inferred constant Ta_C, evidence [W]); "
                         "corners 9 and 11 degC (S9 design, Liu ledger A0)"},
        "heat.density": {
            "status": "assumption", "range": [977.8, 977.8],
            "rationale": "not in the paper; water near 70 degC (S6 inferred constant rho_kg_m3, evidence [S]); "
                         "enters only the frozen per-pipe K, whose sensitivity is registered by the friction-law "
                         "corners of the heat.pipe[*].resistance_coefficient entries"},
        "heat.kinematic_viscosity": {
            "status": "assumption", "range": [4.13e-7, 4.13e-7],
            "rationale": "not in the paper; physical kinematic viscosity of water near 70 degC (S6 inferred constant "
                         "nu_m2_s, evidence [S]; not the fitted 2.9e-7); enters only the frozen per-pipe K"},
        "heat.local_loss_factor": {
            "status": "assumption", "range": [0.0, 0.0], "value": 0.0, "unit": "1",
            "rationale": "Eq. 3 (h_f = K m|m|) has no local-loss factor (S6 inferred constant "
                         "local_loss_alpha_dimless, evidence [S]); the frozen K is the complete resistance"},
    },
}


def _spec_record(key: str, spec: Mapping, value, unit) -> dict:
    st = spec["status"]
    rec = {"key": key, "value": spec.get("value", value), "unit": spec.get("unit", unit), "status": st,
           "provenance": {"rationale": spec["rationale"]}, "range": spec.get("range"),
           "calibration_target": spec.get("calibration_target") if st == "calibrated" else None,
           "affects": spec.get("affects") or []}
    if spec.get("class"):
        rec["class"] = spec["class"]
    return rec


# ============================================================================================ gold
def gold_records(paper_id: str, specs: Optional[Mapping] = None) -> tuple:
    """(records, info) of the gold input mode.  Only liu2016_barry has a curated reference adapter today."""
    if paper_id not in GOLD:
        raise RecordsError(f"no gold reference for {paper_id!r} (known: {sorted(GOLD)}); use the chained mode")
    sp = dict(DEFAULT_SPECS.get(paper_id, {}))
    sp.update(specs or {})
    return GOLD[paper_id](sp)


def _barry_gold(specs: Mapping) -> tuple:
    from paperflow.read import references as R
    ref = R.barry_liu2016()
    bpath = Path(R.BARRY)
    bsha = _sha_file(bpath)
    if ref["built_from"]["sha256"] != bsha:
        raise RecordsError("the Barry reference was built from another file than the benchmark read here")
    doc = json.loads(bpath.read_text(encoding="utf-8"))
    recs, info = [], {"benchmark": {"path": ref["built_from"]["path"], "sha256": bsha},
                      "reference": ref["reference"], "n_reference_items": len(ref["items"]),
                      "figure_curated": [], "supplement": [], "spec_applied": []}

    def prov(k):
        return {"benchmark_sha256": bsha, "key": k}

    for key, it in ref["items"].items():
        av = it["availability"]
        anchor = it.get("anchor")
        if av in STATUS_OF_AVAILABILITY:
            rec = {"key": key, "value": it["value"], "unit": it.get("unit"), "status": STATUS_OF_AVAILABILITY[av],
                   "provenance": prov(key), "note": f"curated availability {av}; {anchor}"}
            if av == "figure":
                info["figure_curated"].append(key)
        elif key in specs:
            rec = _spec_record(key, specs[key], it["value"], it.get("unit"))
            rec["provenance"].update(prov(key))
            rec["note"] = f"curated: not in the paper ({anchor})"
            info["spec_applied"].append(key)
        else:
            rec = {"key": key, "value": None, "unit": it.get("unit"), "status": "missing",
                   "provenance": {"where_to_find": f"not in the paper; curators: {anchor}"[:300],
                                  "rationale": "the paper does not give this value (curated availability "
                                               "not_in_paper) and no registered spec covers it"}}
        recs.append(rec)

    # ---- supplement: structural facts of the same file that the reference adapter does not expose
    e, mh = doc["network"]["electric"], doc["model"]["heat"]
    bus = {b: R._bus(b) for b in e["buses"]}

    def sup(rec):
        recs.append(rec)
        info["supplement"].append(rec["key"])

    sup({"key": "electric.bus_inventory", "value": [bus[b] for b in e["buses"]], "unit": None,
         "status": "figure_curated", "provenance": prov("network.electric.buses"),
         "note": "buses i..ix of Fig. 11 (printed labels " + ", ".join(e["buses"]) + ")"})
    for k, ln in enumerate(e["lines"]):
        a, b = sorted([bus[ln["from_bus"]], bus[ln["to_bus"]]], key=lambda s: (0, int(s)) if s.isdigit() else (1, s))
        for end in ("from_bus", "to_bus"):
            sup({"key": f"electric.line[{a}-{b}].{end}", "value": bus[ln[end]], "unit": None,
                 "status": "figure_curated", "provenance": prov(f"network.electric.lines[{k}].{end}"),
                 "note": "line end bus drawn in Fig. 11"})
    if len(e["transformers"]) != 1:
        raise RecordsError("the Barry file is expected to hold one transformer")
    t = e["transformers"][0]
    for end in ("from_bus", "to_bus"):
        sup({"key": f"electric.transformer[#1].{end}", "value": bus[t[end]], "unit": None,
             "status": "figure_curated", "provenance": prov(f"network.electric.transformers[0].{end}"),
             "note": "transformer end bus drawn in Fig. 11"})
    sup({"key": "electric.transformer[#1].tap_ratio", "value": 1.0, "unit": "1", "status": "original_derived",
         "provenance": prov("data_traps[barry-transformer-tap]"),
         "note": "Sec. 6.1.1 gives the transformer by S, z and X/R only: no off-nominal ratio in the paper's model"})
    sup({"key": "electric.line_b_per_length", "value": 0.0, "unit": "µS/km", "status": "original_derived",
         "provenance": prov("network.electric.format"),
         "note": "Sec. 6.1.1 gives the cable by r and x per km only (format physical_lines): no line charging in "
                 "the paper's model"})
    for key, path, val, why in (
            ("heat.heat_loss_law", "model.heat.heat_loss_law", mh["heat_loss_law"],
             "Eqs. 6-7: T_end - Ta = (T_start - Ta) exp(-lambda L / (cp |m|)), lambda per metre (Table 4)"),
            ("heat.load_return", "model.heat.load_return", mh["load_return"],
             "Eq. 8 and Fig. 3: load outlet water at To mixes into the return network"),
            ("heat.slack_convention", "model.heat.slack_convention", mh["slack_convention"],
             "node 1 is a leaf source: no supply inflow, Ts held at the slack (pin and mix coincide)")):
        sup({"key": key, "value": val, "unit": None, "status": "original_derived", "provenance": prov(path),
             "note": why})
    alpha = next((c for c in doc.get("constants", []) if c.get("name") == "local_loss_alpha_dimless"), None)
    if alpha is not None:
        key = "heat.local_loss_factor"
        if key in specs:
            rec = _spec_record(key, specs[key], alpha["value"], "1")
            rec["provenance"].update(prov("constants[local_loss_alpha_dimless]"))
            info["spec_applied"].append(key)
        else:
            rec = {"key": key, "value": None, "unit": "1", "status": "missing",
                   "provenance": {"rationale": "not in the paper (curators: assumed); no registered spec"}}
        sup(rec)

    # ---- boundary values of the validation states (inputs of those states; Fig. 12(a) values, never evidence)
    text_results = {(round(float(r["value"]), 12)) for r in ref["results"]
                    if r.get("availability") == "text" and isinstance(r.get("value"), (int, float))}

    def printed(src: str, field: str, v) -> bool:
        """The value is printed in the text: a text-available result, or the source's own text/table item."""
        it = ref["items"].get(f"coupling[{src}].{field}")
        own = it is not None and it["availability"] in ("table", "text", "equation") and \
            isinstance(it["value"], (int, float)) and round(float(it["value"]), 12) == round(float(v), 12)
        return own or round(float(v), 12) in text_results
    unit_at_node = {str(u["heat_node"]): "source" + re.sub(r"\D", "", u["unit"]) for u in doc["model"]["coupling"]["units"]}
    unit_at_bus = {bus[u["bus"]]: "source" + re.sub(r"\D", "", u["unit"]) for u in doc["model"]["coupling"]["units"]}
    for st in doc["states"]:
        sid, b = st["state_id"], st.get("boundary") or {}
        if sid == "sincal_heat_only":
            for k, inj in enumerate(b.get("heat_fixed_injection", [])):
                src = unit_at_node[str(inj["node"])]
                v = inj["injection_MW"]
                sup({"key": f"operating_point[{sid}].{src}_heat_output", "value": v, "unit": "MWth",
                     "status": "original_extracted" if printed(src, "heat_output", v) else "figure_curated",
                     "provenance": prov(f"states[{sid}].boundary.heat_fixed_injection[{k}].injection_MW"),
                     "note": f"fixed injection at heat node {inj['node']} in the SINCAL heat-only validation (input)"})
            for k, ts in enumerate(b.get("heat_fixed_Ts", [])):
                sup({"key": f"operating_point[{sid}].slack_supply_temperature", "value": ts["Ts_C"], "unit": "°C",
                     "status": "original_extracted",
                     "provenance": prov(f"states[{sid}].boundary.heat_fixed_Ts[{k}].Ts_C"),
                     "note": f"supply temperature held at heat node {ts['node']} (Sec. 6.1.2)"})
        elif sid == "ipsa_electric_only":
            for k, fp in enumerate(b.get("electric_fixed_P", [])):
                src = unit_at_bus[bus[fp["bus"]]]
                v = fp["P_MW"]
                sup({"key": f"operating_point[{sid}].{src}_p_electric", "value": v, "unit": "MWe",
                     "status": "original_extracted" if printed(src, "p_electric", v) else "figure_curated",
                     "provenance": prov(f"states[{sid}].boundary.electric_fixed_P[{k}].P_MW"),
                     "note": f"fixed P at bus {fp['bus']} in the IPSA electric-only validation (input)"})
    info["printed_labels"] = {"bus": {bus[b]: b for b in e["buses"]},
                              "unit": {("source" + re.sub(r"\D", "", u["unit"])): u["unit"]
                                       for u in doc["model"]["coupling"]["units"]}}
    return recs, info


GOLD = {"liu2016_barry": _barry_gold}


# ============================================================================================ chained
def _resolve(doc, path: str):
    """The object at a paper_params dotted path ('networks.heat.tables.pipes.rows[3].fields.length')."""
    cur = doc
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
        if part.startswith("["):
            i = int(part[1:-1])
            cur = cur[i] if isinstance(cur, list) and i < len(cur) else None
        else:
            cur = cur.get(part) if isinstance(cur, Mapping) else None
        if cur is None:
            return None
    return cur


def _scalar_or_list(v) -> bool:
    if v is None or isinstance(v, (str, int, float, bool)):
        return True
    return isinstance(v, list) and all(x is None or isinstance(x, (str, int, float, bool)) for x in v)


# Inputs of the validation states that the paper prints as values elsewhere (registered: policy class 'input',
# never evidence).  Chained mode takes them from the S8 record named here: an input key, or a reported result
# selected by (quantity, element id); gold mode has them from the benchmark's state boundaries.
STATE_INPUTS = {
    "liu2016_barry": {
        "operating_point[sincal_heat_only].source1_heat_output": {"result": {"quantity": "heat_output", "id": "source1"},
                                                                   "unit": "MWth"},
        "operating_point[sincal_heat_only].source3_heat_output": {"result": {"quantity": "heat_output", "id": "source3"},
                                                                   "unit": "MWth"},
        "operating_point[sincal_heat_only].slack_supply_temperature": {"input": "heat.supply_temperature"},
        "operating_point[ipsa_electric_only].source2_p_electric": {"result": {"quantity": "p", "id": "source2"},
                                                                    "unit": "MWe"},
        "operating_point[ipsa_electric_only].source3_p_electric": {
            "input": ["coupling[source3].p_electric", "operating_point[power_flow].source3_p_electric"]},
    },
}


def _state_input_records(ce: Mapping, recs: list, state_inputs: Mapping, info: dict) -> list:
    by_key = {r["key"]: r for r in recs}
    out = []
    for key, sel in state_inputs.items():
        src = None
        if "input" in sel:
            for k in ([sel["input"]] if isinstance(sel["input"], str) else sel["input"]):
                r = by_key.get(k)
                if r is not None and r["status"] in ("original_extracted", "original_derived"):
                    src = {"value": r["value"], "unit": r.get("unit"), "status": r["status"],
                           "path": r["provenance"]["s8_path"], "from": k}
                    break
        else:
            q = sel["result"]
            hits = [r for r in ce.get("results") or [] if r.get("quantity") == q["quantity"] and r.get("id") == q["id"]
                    and r.get("status") in STATUS_OF_S8]
            vals = {json.dumps(h.get("value")) for h in hits}
            if len(vals) == 1:
                h = hits[0]
                src = {"value": h["value"], "unit": h.get("unit") or sel.get("unit"), "status": STATUS_OF_S8[h["status"]],
                       "path": h["path"], "from": f"printed result {q['quantity']} of {q['id']}"}
            elif len(vals) > 1:
                info["conflicts"].append(key)
        if src is None:
            out.append({"key": key, "value": None, "unit": sel.get("unit"), "status": "missing",
                        "provenance": {"rationale": "registered input of a validation state: S8 gives no value for "
                                                    f"{sel.get('input') or sel.get('result')}"}})
        else:
            out.append({"key": key, "value": src["value"], "unit": src["unit"], "status": src["status"],
                        "provenance": {"s8_path": src["path"][:300]},
                        "note": f"input of a validation state taken from S8 ({src['from']}); policy class input, "
                                "never evidence"})
        info["state_inputs"].append(key)
    return out


# Model conventions of the paper's equations (not numbers of the paper) that the trusted heat model needs and an
# S8 table does not carry; taken in chained mode from the registered open source (inputs/sources.yaml,
# benchmark:barry_liu2016) as filled_source with open_repo provenance (snapshot id, path, sha256, locator).
CONVENTIONS = {"liu2016_barry": {"heat.heat_loss_law": "model.heat.heat_loss_law",
                                 "heat.load_return": "model.heat.load_return",
                                 "heat.slack_convention": "model.heat.slack_convention"}}


def convention_records(paper_id: str) -> list:
    if paper_id not in CONVENTIONS:
        return []
    from paperflow.read import references as R
    from . import search
    src = search.registered_source("benchmark:barry_liu2016")
    bpath = Path(R.BARRY)
    if not bpath.is_file():                                # removed for a public release: conventions stay holes
        return []
    sha = _sha_file(bpath)
    if src.get("sha256") != sha:
        raise RecordsError("benchmark:barry_liu2016: the file's sha256 differs from inputs/sources.yaml")
    doc = json.loads(bpath.read_text(encoding="utf-8"))
    out = []
    for key, loc in CONVENTIONS[paper_id].items():
        cur = doc
        for part in loc.split("."):
            cur = cur[part]
        out.append({"key": key, "value": cur, "unit": None, "status": "filled_source",
                    "provenance": {"snapshot_id": src["source_id"], "path": src["path"], "sha256": sha,
                                   "locator": loc},
                    "note": "model convention of the paper's equations from the registered open source"})
    return out


def chained_records(paper_params, label: Optional[str] = None, *, state_inputs: Optional[Mapping] = None) -> tuple:
    """(records, info) from an S8 paper_params.json (path or parsed document)."""
    from paperflow.read.score import canonical_extraction
    if isinstance(paper_params, (str, Path)):
        raw = Path(paper_params).read_bytes()
        doc = json.loads(raw.decode("utf-8"))
        sha = hashlib.sha256(raw).hexdigest()
        label = label or Path(paper_params).name
    else:
        doc = paper_params
        sha = hashlib.sha256(LG.canonical_bytes(doc)).hexdigest()
    ce = canonical_extraction(doc)
    recs, info = [], {"paper_params_sha256": sha, "label": label, "skipped": [], "conflicts": [],
                      "figure_holes": [], "candidates": [], "n_results_ignored": len(ce.get("results") or []),
                      "state_inputs": []}
    for key, cands in ce["cands"].items():
        prim = [r for r in cands if not r.get("alt")]
        if not prim:
            continue
        r = prim[0]
        if not LG.is_input_key(key):
            info["skipped"].append({"key": key, "why": "not a canonical input key"})
            continue
        vals = {json.dumps(x.get("value"), sort_keys=True) for x in prim if x.get("status") in STATUS_OF_S8}
        if len(vals) > 1:
            info["conflicts"].append(key)
        st, path = r.get("status"), r["path"]
        prm = _resolve(doc, path) or {}
        if st in STATUS_OF_S8:
            if not _scalar_or_list(r.get("value")) or r.get("value") is None:
                info["skipped"].append({"key": key, "why": "value is not a scalar or a list of scalars"})
                continue
            rec = {"key": key, "value": r["value"], "unit": r.get("unit"), "status": STATUS_OF_S8[st],
                   "provenance": {"s8_path": path[:300]}}
            if len(vals) > 1:
                rec["note"] = "S8 conflict: the first primary record is used"
        elif st == "candidate":
            src = prm.get("source") or {}
            where = LG.where_text(prm.get("where_to_find")) or \
                LG.where_text([{"kind": src.get("kind") or "candidate", "locator": src.get("locator") or ""}])
            rec = {"key": key, "value": None, "unit": r.get("unit"), "status": "missing",
                   "provenance": {"rationale": "S8 candidate: a plausible value the paper does not state never counts "
                                               "as original; re-sourced in R4 or it stays missing",
                                  **({"where_to_find": where} if where else {})},
                   "note": f"S8 candidate at {path}"[:500]}
            info["candidates"].append(key)
        else:
            where = LG.where_text(prm.get("where_to_find"))
            pv = {"where_to_find": where} if where else {"rationale": "S8: missing, no location given"}
            rec = {"key": key, "value": None, "unit": r.get("unit"), "status": "missing", "provenance": pv,
                   "note": f"S8 missing at {path}"[:500]}
            if where and "figure" in [p.split(":", 1)[0].strip() for p in where.split(";")]:
                info["figure_holes"].append(key)
        recs.append(rec)
    if state_inputs:
        recs += _state_input_records(ce, recs, state_inputs, info)
    return recs, info


__all__ = ["DEFAULT_SPECS", "GOLD", "STATE_INPUTS", "CONVENTIONS", "convention_records", "RecordsError", "gold_records", "chained_records", "STATUS_OF_AVAILABILITY",
           "STATUS_OF_S8"]
