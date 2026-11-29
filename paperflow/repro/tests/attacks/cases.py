"""Case documents (ai4r-s9-case/1) and ledgers for the WP9 attack suite, built on the trusted side.

    case9()                      MATPOWER case9 (iescore/iescore/examples/case9_electric.json): Zheng stand-in
                                 until the MATPOWER case24/case300 files are copied (week 2)
    barry(state)                 Liu 2016 Barry Island (three power-flow states), from the curated CC BY benchmark
                                 (cases/benchmarks/barry_liu2016) through the Barry adapter's network builders, with
                                 one frozen per-pipe K (Colebrook at the converged sincal Colebrook state, the S6 run
                                 setting; sha256 8be798eb... of the float64 vector)
    scale_loads(case, f, id)     M1: every electric P/Q load and every heat load (phi_MW > 0) times f
    relabel(case, seed, id)      M2: seeded relabelling of bus, node and pipe ids (and MATPOWER bus numbers), rows
                                 permuted; returns (case, maps) with maps {'bus'|'node'|'pipe': {old: new}}
    ledger(case)                 an ai4r-s9-ledger/1 A0 for the case's params (reviewer claude-dev; fixture only)

The cases never hold reported results: the Barry builder reads only the benchmark's model/network sections (the
adapter's heat_net / electric_net), never its 'expected' blocks.  WP3's inputs/case.py replaces these builders at
INTEG; attacks/factory documents the field names the goldens read.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import json
import random
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
CASE9_JSON = REPO / "iescore" / "iescore" / "examples" / "case9_electric.json"
# MATPOWER case9 is removable for a public release (RELEASE_LICENSING.yaml matpower-case9-data): the Zheng half of
# the attack suite skips without it
CASE9 = CASE9_JSON.is_file()
BARRY_K_SHA256 = "8be798eb4d395aa55db6ff57544405c55e525e474ecd74c67702207d4839b64d"
SCHEMA = "ai4r-s9-case/1"


def _ensure_paths():
    import sys
    for p in (REPO, REPO / "iescore"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def _param(key, value, unit, lid):
    return {"key": key, "value": value, "unit": unit, "ledger_id": lid}


# ============================================================================================ Zheng stand-in
def case9() -> dict:
    src = json.loads(CASE9_JSON.read_text(encoding="utf-8"))["electric"]
    bus = [[float(v) for v in r] for r in src["bus"]]
    return {"schema": SCHEMA, "case_id": "zheng2022_thirdorder:case9", "paper_id": "zheng2022_thirdorder",
            "kind": "original", "derived_from": None, "assumption_set": "A0",
            "carriers": {"electric": {"version": "2", "baseMVA": float(src["baseMVA"]), "bus": bus,
                                      "gen": [[float(v) for v in r] for r in src["gen"]],
                                      "branch": [[float(v) for v in r] for r in src["branch"]],
                                      "bus_ids": [str(int(r[0])) for r in bus]}},
            "params": [_param("solver.tolerance", 1e-10, None, "Z-TOL")],
            "starts": {"S0": {"rule": "flat"}},
            "notes": "MATPOWER 8.1 case9 data (not covered by MATPOWER's BSD licence; see "
                     "iescore/iescore/examples/NOTICE-case9.txt) as a stand-in for Zheng's cases E/F until the "
                     "MATPOWER files are copied; attack-suite fixture"}


# ============================================================================================ Liu / Barry
BARRY_STATES = ("islanded_coupled_power_flow", "sincal_heat_only", "ipsa_electric_only")


FROZEN_K_JSON = Path(__file__).resolve().parents[1] / "fixtures" / "candidates" / "liu2016_barry" / "frozen_K.json"


def barry_K_live() -> tuple:
    """Colebrook K at the converged sincal Colebrook state, recomputed on this host (drifts in the last bits across
    numpy/scipy builds; the cases use the frozen vector)."""
    _ensure_paths()
    from iesresults.adapters import barry_liu2016 as B
    doc = B.load_case()
    res, _ = B.solve_state(doc, "sincal_heat_only", friction="colebrook")
    return tuple(float(v) for v in np.asarray(res.heat_net.K_at(res.heat.m), dtype=float))


@functools.lru_cache(maxsize=1)
def _barry_frozen_K() -> tuple:
    """The frozen per-pipe K (data, as the Liu ledger requires): computed once, sha256 8be798eb... (S6)."""
    d = json.loads(FROZEN_K_JSON.read_text(encoding="utf-8"))
    K = tuple(float(v) for v in d["K_Pa_s2_per_kg2"])
    if barry_K_sha256(K) != d["sha256_float64_le"] or d["sha256_float64_le"] != BARRY_K_SHA256:
        raise ValueError("frozen_K.json does not hold the registered K vector")
    return K


def barry_K_sha256(K) -> str:
    return hashlib.sha256(np.asarray(K, dtype="<f8").tobytes()).hexdigest()


def _finite_rows(a, sentinel=9999.0):
    out = []
    for r in a:
        row = []
        for v in r:
            v = float(v)
            row.append(v if np.isfinite(v) else (sentinel if v > 0 else (-sentinel if v < 0 else 0.0)))
        out.append(row)
    return out


@functools.lru_cache(maxsize=4)
def _barry_json(state: str) -> str:
    """The Barry case of one state in the carrier-document shapes of problems/netdoc.py (WP2) and inputs/case.py
    (WP3): heat {mode, slack, Ts_set_C, To_C, Ta_C, model, nodes[{id, phi_MW}], pipes[{.., K_Pa_s2_per_kg2}],
    profile}, electric MATPOWER v2 with +-9999 'no limit' sentinels, coupling units with roles electric_slack /
    heat_slack / non_slack; scalars also as canonical params (keys of paperflow.read.references)."""
    _ensure_paths()
    from iesresults.adapters import barry_liu2016 as B
    if state not in BARRY_STATES:
        raise KeyError(state)
    doc = B.load_case()
    K = _barry_frozen_K()
    h = doc["network"]["heat"]
    mdl = doc["model"]["heat"]
    units = {u["unit"]: u for u in doc["model"]["coupling"]["units"]}
    st = next(s for s in doc["states"] if s["state_id"] == state)
    bnd = st.get("boundary", {})
    s3 = units["Source3"]
    carriers = {}
    params = []
    if state != "ipsa_electric_only":
        inj = {str(i["node"]): float(i["injection_MW"]) for i in bnd.get("heat_fixed_injection", [])}
        nodes = [{"id": str(n["id"]), "phi_MW": float(n.get("load_MW", 0.0) or 0.0) - inj.get(str(n["id"]), 0.0)}
                 for n in h["nodes"]]
        pipes = [{"id": str(p["id"]), "from": str(p["from"]), "to": str(p["to"]), "L_m": float(p["L_m"]),
                  "D_mm": float(p["D_mm"]), "lambda_W_mK": float(p["lambda_W_mK"]), "K_Pa_s2_per_kg2": K[i]}
                 for i, p in enumerate(h["pipes"])]
        carriers["heat"] = {"mode": "heat", "slack": str(mdl["slack_node"]), "Ts_set_C": float(mdl["Ts_supply_C"]),
                            "To_C": float(mdl["To_load_C"]), "Ta_C": float(mdl["Ta_C"]),
                            "model": {"friction": "fixed_K", "cp_kJ_kgK": float(mdl["cp_J_kgK"]) / 1000.0},
                            "nodes": nodes, "pipes": pipes,
                            "profile": {"thermal_mass_factor": 1.0, "load_return": str(mdl["load_return"]),
                                        "sink_slack_Tr_C": None}}
        params += [_param("heat.supply_temperature", float(mdl["Ts_supply_C"]), "degC", "L-TS"),
                   _param("heat.load_outlet_temperature", float(mdl["To_load_C"]), "degC", "L-TO"),
                   _param("heat.ambient_temperature", float(mdl["Ta_C"]), "degC", "L-TA"),
                   _param("heat.specific_heat", float(mdl["cp_J_kgK"]), "J/(kg*K)", "L-CP")]
    if state != "sincal_heat_only":
        fixed = {p["bus"]: float(p["P_MW"]) for p in bnd.get("electric_fixed_P", [])}
        if state == "islanded_coupled_power_flow":
            fixed[units["Source2"]["bus"]] = 0.0           # set by the coupling
        enet = B.electric_net(doc, fixed)
        num = {lab: str(int(enet.bus[i, 0])) for i, lab in enumerate(enet.bus_labels)}
        bus = _finite_rows(enet.bus[:, :13], sentinel=0.0)
        carriers["electric"] = {"version": "2", "baseMVA": float(enet.baseMVA), "bus": bus,
                                "gen": _finite_rows(enet.gen[:, :10]), "branch": _finite_rows(enet.branch[:, :13]),
                                "bus_ids": [num[lab] for lab in enet.bus_labels],
                                "gen_ids": [lab.lower() for lab in enet.gen_labels],
                                "branch_ids": list(enet.branch_labels)}
    if state == "islanded_coupled_power_flow":
        num = {lab: str(k + 1) for k, lab in enumerate(doc["network"]["electric"]["buses"])}
        role = {"Source1": "electric_slack", "Source2": "heat_slack", "Source3": "non_slack"}
        carriers["coupling"] = [{"id": name.lower(), "kind": "chp", "role": role[name], "bus": num[u["bus"]],
                                 "heat_node": str(u["heat_node"])} for name, u in sorted(units.items())]
        params += [
            _param("coupling[source1].heat_to_power_ratio", float(units["Source1"]["heat_to_power_ratio_cm_dimless"]),
                   "1", "L-CM1"),
            _param("coupling[source2].z_ratio", float(units["Source2"]["Z_ratio_dimless"]), "1", "L-Z2"),
            _param("coupling[source2].p_condensing", float(units["Source2"]["P_con_MW"]), "MW", "L-PCON2"),
            _param("coupling[source3].heat_to_power_ratio", float(s3["heat_to_power_ratio_cm_dimless"]), "1",
                   "L-CM3"),
            _param("coupling[source3].p_electric", fixed[s3["bus"]], "MW", "L-P3")]
    # the registered start S0 of ledger A0 (the goldens' x0('flat') reads it; F1 pins a formulation's start to it)
    from paperflow.repro.papers.liu2016_barry import trusted as T
    case = {"schema": SCHEMA, "case_id": f"liu2016_barry:{state}", "paper_id": "liu2016_barry",
            "kind": "original", "derived_from": None, "assumption_set": "A0", "carriers": carriers,
            "params": params, "starts": {"S0": T.start_rule()},
            "notes": "Liu et al. 2016 (CC BY 4.0) Barry Island; per-pipe K frozen from Colebrook at the converged "
                     "sincal state (S6 run setting); attack-suite fixture"}
    return json.dumps(case, sort_keys=True)


def barry(state: str = "islanded_coupled_power_flow") -> dict:
    return json.loads(_barry_json(state))


# ============================================================================================ metamorphic derivations
def scale_loads(case: dict, factor: float, case_id: str) -> dict:
    """M1: electric Pd/Qd and heat loads times `factor` (generation set points unchanged; slacks absorb it)."""
    d = copy.deepcopy(case)
    d["case_id"], d["kind"], d["derived_from"] = case_id, "derived", case["case_id"]
    el = d["carriers"].get("electric")
    if el:
        for r in el["bus"]:
            r[2] *= factor
            r[3] *= factor
    h = d["carriers"].get("heat")
    if h:
        for n in h["nodes"]:
            if n["phi_MW"] > 0:
                n["phi_MW"] *= factor
    return d


def relabel(case: dict, seed: int, case_id: str):
    """M2: new ids for every bus, heat node and pipe (and new MATPOWER bus numbers), with permuted row order."""
    rng = random.Random(seed)
    d = copy.deepcopy(case)
    d["case_id"], d["kind"], d["derived_from"] = case_id, "derived", case["case_id"]
    maps = {}
    el = d["carriers"].get("electric")
    if el:
        old = [str(s) for s in el["bus_ids"]]
        nums = list(range(101, 101 + len(old)))
        rng.shuffle(nums)
        new_ids = [f"b{n}" for n in nums]
        maps["bus"] = dict(zip(old, new_ids))
        oldnum = {int(r[0]): i for i, r in enumerate(el["bus"])}
        numap = {int(r[0]): nums[i] for i, r in enumerate(el["bus"])}
        for r in el["bus"]:
            r[0] = float(numap[int(r[0])])
        for r in el["gen"]:
            r[0] = float(numap[int(r[0])])
        for r in el["branch"]:
            r[0], r[1] = float(numap[int(r[0])]), float(numap[int(r[1])])
        order = list(range(len(old)))
        rng.shuffle(order)
        el["bus"] = [el["bus"][i] for i in order]
        el["bus_ids"] = [new_ids[i] for i in order]
        go = list(range(len(el["gen"])))
        rng.shuffle(go)
        el["gen"] = [el["gen"][i] for i in go]
        if "gen_ids" in el:
            el["gen_ids"] = [el["gen_ids"][i] for i in go]
        bo = list(range(len(el["branch"])))
        rng.shuffle(bo)
        el["branch"] = [el["branch"][i] for i in bo]
        if "branch_ids" in el:
            el["branch_ids"] = [el["branch_ids"][i] for i in bo]
        del oldnum
    h = d["carriers"].get("heat")
    if h:
        nid = [str(n["id"]) for n in h["nodes"]]
        nn = [f"n{k}" for k in rng.sample(range(500, 500 + 10 * len(nid)), len(nid))]
        maps["node"] = dict(zip(nid, nn))
        pid = [str(p["id"]) for p in h["pipes"]]
        pn = [f"p{k}" for k in rng.sample(range(700, 700 + 10 * len(pid)), len(pid))]
        maps["pipe"] = dict(zip(pid, pn))
        for n in h["nodes"]:
            n["id"] = maps["node"][str(n["id"])]
        for p in h["pipes"]:
            p["id"] = maps["pipe"][str(p["id"])]
            p["from"], p["to"] = maps["node"][str(p["from"])], maps["node"][str(p["to"])]
        h["slack"] = maps["node"][str(h["slack"])]
        rng.shuffle(h["nodes"])
        rng.shuffle(h["pipes"])
    for u in d["carriers"].get("coupling", []):
        if "bus" in u and "bus" in maps:
            u["bus"] = maps["bus"][str(u["bus"])]
        if "heat_node" in u and "node" in maps:
            u["heat_node"] = maps["node"][str(u["heat_node"])]
    return d, maps


def rename_canonical(name: str, maps: dict) -> str:
    """'electric.Va[3]' -> 'electric.Va[b104]' under the relabelling maps."""
    import re
    m = re.match(r"^(electric|heat|cold|gas|coupling)\.([A-Za-z_]+)\[([^\[\]]+)\]$", name)
    if not m:
        return name
    carrier, field, eid = m.groups()
    fam = {"electric": "bus", "heat": "pipe" if field == "m" else "node"}.get(carrier)
    if fam and fam in maps and eid in maps[fam]:
        return f"{carrier}.{field}[{maps[fam][eid]}]"
    return name


# ============================================================================================ ledger A0 (fixture)
def ledger(case: dict, *, drop=()) -> dict:
    """An approved A0 ledger with one entry per case param (reviewer claude-dev: a test fixture, never a real run)."""
    entries = []
    for p in case.get("params", []):
        if p["ledger_id"] in drop:
            continue
        cls = "algorithmic" if p["key"].startswith("solver.") else "case_data"
        status = "assumption" if cls == "algorithmic" else "original_extracted"
        ent = {"ledger_id": p["ledger_id"], "key": p["key"], "value": p["value"], "unit": p["unit"],
               "status": status, "class": cls, "range": None, "calibration_target": None, "affects": []}
        if status == "assumption":
            ent["provenance"] = {"rationale": "attack-suite fixture: tight tolerance of the golden runs"}
            ent["range"] = [p["value"], p["value"]]
        else:
            ent["provenance"] = {"benchmark_sha256": "0" * 64, "key": p["key"]}
        if p["key"] == "heat.ambient_temperature":
            ent.update(status="calibrated", **{"class": "global_physical"},
                       provenance={"rationale": "fitted to the printed slack heat (S6 policy_v2)"},
                       range=[9.0, 11.0], calibration_target="reported:BARRY-C-SLACK")
        entries.append(ent)
    return {"schema": "ai4r-s9-ledger/1", "paper_id": case["paper_id"], "version": "A0", "mode": "gold",
            "entries": entries, "approved": {"reviewer": "claude-dev", "date": "2026-10-29"}}
