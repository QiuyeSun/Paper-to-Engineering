"""Carrier documents of an ai4r-s9-case/1 file <-> iescore networks (parent side; needs iescore).

The trusted problems read the carriers of a case document in these shapes (the case schema fixes only the outer
requirements: electric baseMVA/bus/gen/branch/bus_ids; heat/cold nodes[{id}] and pipes[{id, from, to}]):

  electric  MATPOWER case format v2 as JSON arrays (finite numbers only):
            {"version": "2", "baseMVA": 100, "bus": [[13+ columns]], "gen": [[10+]], "branch": [[11+]],
             "bus_ids": ["B1", ...], "gen_ids": [...], "branch_ids": [...]}
            bus_ids[i] is the canonical id of bus row i ('electric.Va[<id>]'); gen_ids / branch_ids are optional.
  heat/cold an iescore-case version-2 'thermal' object (iescore/iescore/jsoncase_v2.py: mode, slack, Ts_set_C, To_C,
            Ta_C, model{friction, alpha, rho_kg_m3, cp_kJ_kgK, rough_mm, nu_m2_s, slack_mode}, nodes[{id, phi_MW}],
            pipes[{id, from, to, L_m, D_mm, U_W_m2K | lambda_W_mK | R_mK_W, rough_mm, K_Pa_s2_per_kg2}]) plus
            "profile": {"thermal_mass_factor": 1.0, "load_return": "fixed" | "mix", "sink_slack_Tr_C": null | T}
            (the profile conventions iescore applies at solve time; required: no silent default).  Node and pipe
            ids are the canonical element ids ('heat.Ts[<node id>]', 'heat.m[<pipe id>]').  K per pipe (friction
            'fixed_K') carries frozen resistances as data, as the Liu ledger requires.
  coupling  [{"id", "kind", "role", "bus"?, "heat_node"?, "cold_node"?, "gen"?, "params"?}]: a unit's ports are
            the electric bus id, heat / cold node ids and optionally the generator id of its bus (gen_ids).

    electric_net(doc) -> ElectricNet            electric_carrier(net, ...) -> doc
    thermal_net(doc, carrier) -> ThermalNet     thermal_carrier(net) -> doc
    case_doc(case_id, carriers, ...) -> ai4r-s9-case/1 document (for tests and the inputs package)
The thermal reader is iescore's own version-2 loader (jsoncase_v2.case_from_dict_v2), so a carrier means exactly
what an iescore-case v2 file means.  Round trips net -> doc -> net are exact (tested).
"""
from __future__ import annotations

import dataclasses
import math
from typing import Mapping, Optional, Sequence

import numpy as np

from ._iescore import ensure_iescore

ensure_iescore()

from iescore.electric import ElectricNet  # noqa: E402
from iescore.jsoncase_v2 import case_from_dict_v2  # noqa: E402
from iescore.thermal import ThermalNet  # noqa: E402

PROFILE_KEYS = ("thermal_mass_factor", "load_return", "sink_slack_Tr_C")
THERMAL_CARRIERS = {"heat": "heat", "cold": "cool"}
# columns that hold limits only (never read by the power flow without Q-limit enforcement)
_LIMIT_COLS = {"bus": (11, 12), "gen": (3, 4, 8, 9), "branch": (5, 6, 7, 11, 12)}


class CarrierDocError(ValueError):
    """A carrier document cannot be read as the trusted problems read it."""


# ====================================================================================================== electric
def _ids_or(labels: Sequence, n: int, fallback) -> list:
    labs = [str(x) for x in (labels or [])]
    if len(labs) == n and len(set(labs)) == n and all(labs):
        return labs
    return [fallback(i) for i in range(n)]


def _rows(a: np.ndarray, table: str, nonfinite: str, replaced: list) -> list:
    a = np.array(a, dtype=float, ndmin=2)
    bad = np.argwhere(~np.isfinite(a))
    if bad.size:
        if nonfinite != "matpower":
            raise CarrierDocError(f"electric.{table}: non-finite values at {bad[:5].tolist()} (the case schema holds "
                                  "finite numbers only; pass nonfinite='matpower' to map limit columns)")
        for r, c in bad.tolist():
            if c not in _LIMIT_COLS[table] and not (table == "gen" and c >= 10):
                raise CarrierDocError(f"electric.{table}[{r}][{c}]: non-finite value in a non-limit column")
            v = float(a[r, c])
            a[r, c] = 9999.0 if v == math.inf else (-9999.0 if v == -math.inf else 0.0)
            replaced.append(f"{table}[{r}][{c}]: {v!r} -> {float(a[r, c])!r}")
    return [[float(v) for v in row] for row in a]


def electric_carrier(net: ElectricNet, *, bus_ids: Optional[Sequence] = None, gen_ids: Optional[Sequence] = None,
                     branch_ids: Optional[Sequence] = None, nonfinite: str = "refuse") -> dict:
    """The electric carrier document of an iescore ElectricNet.  Ids default to the net's labels when complete
    and unique, else bus numbers / 'g<row>' / 'br<row>'.  Non-finite values are refused; nonfinite='matpower'
    maps them in limit columns only (+inf -> 9999, -inf -> -9999, NaN -> 0, MATPOWER's 'no limit' convention) and
    lists the replacements under 'x-nonfinite_replaced'."""
    nb, ng, nl = net.bus.shape[0], net.gen.shape[0], net.branch.shape[0]
    bus_ids = [str(b) for b in bus_ids] if bus_ids is not None else \
        _ids_or(net.bus_labels, nb, lambda i: str(int(net.bus[i, 0])))
    gen_ids = [str(g) for g in gen_ids] if gen_ids is not None else _ids_or(net.gen_labels, ng, lambda i: f"g{i}")
    branch_ids = [str(b) for b in branch_ids] if branch_ids is not None else \
        _ids_or(net.branch_labels, nl, lambda i: f"br{i}")
    replaced: list = []
    doc = {"version": "2", "baseMVA": float(net.baseMVA),
           "bus": _rows(net.bus, "bus", nonfinite, replaced), "gen": _rows(net.gen, "gen", nonfinite, replaced),
           "branch": _rows(net.branch, "branch", nonfinite, replaced),
           "bus_ids": bus_ids, "gen_ids": gen_ids, "branch_ids": branch_ids}
    if replaced:
        doc["x-nonfinite_replaced"] = replaced
    return doc


def electric_net(doc: Mapping) -> ElectricNet:
    """iescore ElectricNet of an electric carrier document (labels = the document's ids)."""
    for k in ("baseMVA", "bus", "gen", "branch", "bus_ids"):
        if k not in doc:
            raise CarrierDocError(f"electric carrier without {k!r}")
    nb = len(doc["bus"])
    if len(doc["bus_ids"]) != nb or len(set(map(str, doc["bus_ids"]))) != nb:
        raise CarrierDocError(f"electric.bus_ids: {len(doc['bus_ids'])} ids for {nb} buses (unique required)")
    return ElectricNet(float(doc["baseMVA"]), doc["bus"], doc["gen"], doc["branch"],
                       bus_labels=[str(b) for b in doc["bus_ids"]],
                       branch_labels=[str(b) for b in doc.get("branch_ids") or []],
                       gen_labels=[str(g) for g in doc.get("gen_ids") or []])


def gen_ids_of(doc: Mapping) -> list:
    n = len(doc["gen"])
    ids = [str(g) for g in doc.get("gen_ids") or []]
    return ids if len(ids) == n else [f"g{i}" for i in range(n)]


# ====================================================================================================== thermal
def thermal_carrier(net: ThermalNet) -> dict:
    """The heat/cold carrier document of an iescore ThermalNet: the iescore-case v2 thermal object (as
    jsoncase_v2 writes it) plus the profile conventions of the net."""
    ids = [net.node_labels[i] if i < len(net.node_labels) else f"n{i + 1}" for i in range(net.n)]
    pids = [net.pipe_labels[k] if k < len(net.pipe_labels) else f"pipe{k + 1}" for k in range(net.m)]
    if len(set(ids)) != len(ids) or len(set(pids)) != len(pids):
        raise CarrierDocError("thermal net with duplicate node or pipe labels")
    mdl = {"friction": net.friction, "rho_kg_m3": float(net.rho), "cp_kJ_kgK": float(net.cp)}
    if net.friction != "fixed_K":
        mdl["alpha"] = float(net.alpha)
    if net.friction in ("colebrook", "swamee_jain"):
        mdl["nu_m2_s"] = float(net.nu)
    per_pipe_rough = np.ndim(net.rough_mm) != 0
    if not per_pipe_rough and net.friction != "fixed_K":
        mdl["rough_mm"] = float(net.rough_mm)
    if net.slack_mode != "pin":
        mdl["slack_mode"] = net.slack_mode
    pipes = []
    for k in range(net.m):
        pp = {"id": pids[k], "from": ids[int(net.fn[k])], "to": ids[int(net.tn[k])], "L_m": float(net.L_m[k]),
              "D_mm": float(net.D_mm[k]), "U_W_m2K": float(net.U[k])}
        if per_pipe_rough and net.friction != "fixed_K":
            pp["rough_mm"] = float(np.asarray(net.rough_mm, float)[k])
        if net.friction == "fixed_K":
            pp["K_Pa_s2_per_kg2"] = float(net.K_fixed[k])
        pipes.append(pp)
    return {"mode": net.mode, "slack": ids[int(net.slack)], "Ts_set_C": float(net.Ts_set), "To_C": float(net.To),
            "Ta_C": float(net.Ta), "model": mdl,
            "nodes": [{"id": ids[i], "phi_MW": float(0.0 if i == int(net.slack) else net.phi[i])}
                      for i in range(net.n)],
            "pipes": pipes,
            "profile": {"thermal_mass_factor": float(net.mass_factor), "load_return": net.load_return,
                        "sink_slack_Tr_C": None if net.sink_slack_Tr is None else float(net.sink_slack_Tr)}}


def thermal_net(doc: Mapping, carrier: str = "heat") -> ThermalNet:
    """iescore ThermalNet of a heat/cold carrier document (iescore's v2 reader, then the profile conventions)."""
    if carrier not in THERMAL_CARRIERS:
        raise CarrierDocError(f"thermal carrier must be one of {sorted(THERMAL_CARRIERS)}, not {carrier!r}")
    d = {k: v for k, v in dict(doc).items() if not str(k).startswith("x-")}
    prof = d.pop("profile", None)
    if not isinstance(prof, Mapping) or set(prof) != set(PROFILE_KEYS):
        raise CarrierDocError(f"{carrier}.profile must state exactly {list(PROFILE_KEYS)} (no silent defaults)")
    if d.get("mode") != THERMAL_CARRIERS[carrier]:
        raise CarrierDocError(f"{carrier}.mode must be {THERMAL_CARRIERS[carrier]!r}, got {d.get('mode')!r}")
    case = case_from_dict_v2({"format": "iescore-case", "version": 2, "name": f"ai4r-s9-{carrier}", carrier: d})
    net = case.heat if carrier == "heat" else case.cold
    mf = prof["thermal_mass_factor"]
    if isinstance(mf, bool) or not isinstance(mf, (int, float)) or not (math.isfinite(mf) and mf > 0):
        raise CarrierDocError(f"{carrier}.profile.thermal_mass_factor must be a positive number, got {mf!r}")
    if prof["load_return"] not in ("fixed", "mix"):
        raise CarrierDocError(f"{carrier}.profile.load_return must be 'fixed' or 'mix'")
    sink = prof["sink_slack_Tr_C"]
    if sink is not None and (isinstance(sink, bool) or not isinstance(sink, (int, float)) or not math.isfinite(sink)):
        raise CarrierDocError(f"{carrier}.profile.sink_slack_Tr_C must be null or a finite temperature")
    return dataclasses.replace(net, mass_factor=float(mf), load_return=prof["load_return"],
                               sink_slack_Tr=None if sink is None else float(sink))


def node_ids_of(doc: Mapping) -> list:
    return [str(n["id"]) for n in doc["nodes"]]


def pipe_ids_of(doc: Mapping) -> list:
    return [str(p["id"]) for p in doc["pipes"]]


# ====================================================================================================== cases
def case_doc(case_id: str, carriers: Mapping, *, paper_id: str = "wp2_fixtures", kind: str = "original",
             assumption_set: str = "A0", params: Sequence = (), starts: Optional[Mapping] = None,
             derived_from: Optional[str] = None, notes: Optional[str] = None) -> dict:
    """An ai4r-s9-case/1 document holding the given carriers (no reported or solved values)."""
    d = {"schema": "ai4r-s9-case/1", "case_id": case_id, "paper_id": paper_id, "kind": kind,
         "derived_from": derived_from, "assumption_set": assumption_set, "carriers": dict(carriers),
         "params": [dict(p) for p in params], "starts": dict(starts or {})}
    if notes:
        d["notes"] = notes
    return d


def carriers_from_system(res, *, electric: bool = True, heat: bool = True, cold: bool = True) -> dict:
    """Carrier documents of the networks an iescore SystemResult was solved on (res.electric_net, res.heat_net,
    res.cold_net: coupling injections and the profile conventions applied)."""
    out = {}
    if electric and res.electric_net is not None:
        out["electric"] = electric_carrier(res.electric_net)
    if heat and res.heat_net is not None:
        out["heat"] = thermal_carrier(res.heat_net)
    if cold and res.cold_net is not None:
        out["cold"] = thermal_carrier(res.cold_net)
    return out


__all__ = ["PROFILE_KEYS", "CarrierDocError", "electric_carrier", "electric_net", "gen_ids_of", "thermal_carrier",
           "thermal_net", "node_ids_of", "pipe_ids_of", "case_doc", "carriers_from_system"]
