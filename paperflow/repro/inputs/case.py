"""Resolved cases ai4r-s9-case/1: the only writer of the case files a candidate receives (trusted side).

    gold(paper_id, specs=None)                     -> Build   curated benchmark (paperflow.read.references)
    chained(paper_params, figure_sheet=None, ...)   -> Build   S8/S8b output (paperflow.read.score.canonical_extraction)
    from_matpower_m(path, case_id=, paper_id=, ...) -> Build   MATPOWER .m file via iescore.mparse
    from_iescore(mcase, case_id=, ...)              -> Build   an iescore MultiEnergyCase (IES134 via iescore.ies134)
    to_iescore(case_doc)                            -> iescore MultiEnergyCase (round trip, tests and evaluation)
    derive(case_doc, plan_entry, seed)              -> (derived case, meta)   metamorphic M1-M4 (deterministic)
    derive_all(case_doc, plan, seeds, seed_sha256)  -> [(case, meta)]   refuses seeds whose sha256 differs
    seeds_sha256(seeds), check_case(doc), write_case(doc, path), case_sha256(doc), find_forbidden(obj)

Build = {"ledger": ai4r-s9-ledger/1 draft, "cases": {state: case doc}, "incomplete": {state: [missing keys]},
         "info": {...}}.  A state whose inputs are not all usable ledger values (a hole, a figure value without a
figure sheet) gets no case: it is listed in "incomplete" with the keys it lacks, and its matrix entries are skipped
(their gates NOT_EVALUATED, conclusion REPRODUCTION_INCOMPLETE).

Carrier shapes are those the trusted problems read (paperflow/repro/problems/netdoc.py, WP2):
  electric  MATPOWER v2 arrays, finite numbers only (limit columns: +inf -> 9999, -inf -> -9999, NaN -> 0, listed in
            'x-nonfinite_replaced'), bus_ids / gen_ids / branch_ids = canonical element ids
  heat/cold an iescore-case v2 thermal object + "profile" {thermal_mass_factor, load_return, sink_slack_Tr_C};
            Liu cases carry the frozen per-pipe K (friction 'fixed_K', K_Pa_s2_per_kg2) and lambda per metre as data
  gas       an iescore-case v2 gas object + "profile" {gas_re_convention, gas_pressure_basis, gas_friction,
            P_atm_kPa} (read by gas_net here; WP2 has no gas reader yet)
  coupling  [{id, kind, role, bus?, heat_node?, cold_node?, gas_node?, gen?, params{}}]
Every value of a case comes from a ledger entry: params lists each used key with its ledger id (L1), and the
carriers are assembled from those values only.  No property anywhere starts with res_, result, reported, gate,
benchmark, solved, solution, expected or sealed (find_forbidden; the case schema enforces the same).
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .. import schema as S
from . import ledger as LG
from . import records as RC

SCHEMA_ID = "ai4r-s9-case/1"
FORBIDDEN = ("res_", "result", "reported", "gate", "benchmark", "solved", "solution", "expected", "sealed")
_FORBIDDEN_RX = re.compile(r"^(?:" + "|".join(re.escape(p) for p in FORBIDDEN) + ")")
THERMAL_MODE = {"heat": "heat", "cold": "cool"}
K_UNIT = "Pa s2/kg2"
BARRY_PROFILE = {"thermal_mass_factor": 1.0, "load_return": "mix", "sink_slack_Tr_C": None}


class CaseError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _netdoc():
    from ..problems import netdoc
    return netdoc


def _iescore():
    from ..problems._iescore import ensure_iescore
    ensure_iescore()
    import iescore
    return iescore


# ============================================================================================ documents
def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def case_sha256(doc: Mapping) -> str:
    return hashlib.sha256(canonical_bytes(doc)).hexdigest()


def find_forbidden(obj, path: str = "$") -> list:
    """Paths of every mapping key (at any depth) that names a result, gate, benchmark or solved state."""
    out = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            p = f"{path}.{k}"
            if _FORBIDDEN_RX.match(str(k)):
                out.append(p)
            out.extend(find_forbidden(v, p))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.extend(find_forbidden(v, f"{path}[{i}]"))
    return out


def check_case(doc: Mapping, ledger: Optional[Mapping] = None) -> list:
    """Schema errors, forbidden names, non-finite numbers, and (with a ledger) params that do not equal their ledger
    entry ("CODE: message"; [] = valid)."""
    out = [f"SCHEMA: {m}" for m in S.validate(doc, "case")]
    out += [f"FORBIDDEN_NAME: {p}" for p in find_forbidden(doc)]
    try:
        canonical_bytes(doc)
    except ValueError as e:
        out.append(f"NONFINITE: {e}")
    if ledger is not None and isinstance(doc, Mapping):
        ids = LG.by_id(ledger)
        for p in doc.get("params") or []:
            e = ids.get(p.get("ledger_id"))
            if e is None:
                out.append(f"PARAM_LEDGER: {p.get('key')}: ledger id {p.get('ledger_id')!r} not in the ledger")
            elif e["key"] != p.get("key") or not LG.usable(e) or e["value"] != p.get("value") \
                    or e.get("unit") != p.get("unit"):
                out.append(f"PARAM_LEDGER: {p.get('key')}: differs from ledger entry {e['ledger_id']}")
    return out


def write_case(doc: Mapping, path) -> str:
    """Write a checked case as JSON (strict: no NaN/Infinity); returns its sha256."""
    errs = check_case(doc)
    if errs:
        raise CaseError("INVALID_CASE", "; ".join(errs[:5]))
    data = (json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def new_case(case_id: str, paper_id: str, carriers: Mapping, params: Sequence, *, kind: str = "original",
             derived_from: Optional[str] = None, assumption_set: str = "A0", starts: Optional[Mapping] = None,
             notes: Optional[str] = None) -> dict:
    d = {"schema": SCHEMA_ID, "case_id": case_id, "paper_id": paper_id, "kind": kind, "derived_from": derived_from,
         "assumption_set": assumption_set, "carriers": dict(carriers), "params": [dict(p) for p in params],
         "starts": dict(starts or {"S0": {"rule": "flat"}})}
    if notes:
        d["notes"] = notes[:2000]
    return d


# ============================================================================================ ledger values
class Values:
    """Usable ledger values by canonical key, with exact unit conversion; records which keys a case used and
    which it lacked."""

    def __init__(self, ledger: Mapping):
        self.ledger = ledger
        self.idx = LG.by_key(ledger)
        self.used: dict = {}
        self.missing: list = []
        self.problems: list = []
        self._units = None

    def units(self):
        """units.v1 plus S9's extension table (schema/units_s9.json: the pipe resistance K)."""
        if self._units is None:
            from paperflow.read.validate import Units, _default_file
            self._units = S.s9_units(Units(_default_file("units.v1.json")))
        return self._units

    def convert(self, v, unit, to):
        if to is None or unit == to:
            return v
        U = self.units()
        cu, ct = U.canon(unit if unit not in (None, "") else "1"), U.canon(to if to not in (None, "") else "1")
        if cu is None or ct is None:
            raise CaseError("UNIT", f"unknown unit {unit!r} or {to!r}")
        if cu == ct:
            return v
        a, b = U.canonical[cu], U.canonical[ct]
        if not U.dims_compatible(a["dim"], b["dim"]):
            raise CaseError("UNIT", f"{unit!r} cannot be expressed in {to!r}")
        if a["factor"] == b["factor"] and a.get("offset", 0.0) == b.get("offset", 0.0):
            return v                                          # MWth / MWe / MW: same scale, value unchanged
        # decimal arithmetic on the printed digits: 0.004182 MJ/(kg K) is exactly 4182 J/(kg K)
        from decimal import Decimal
        D = lambda x: Decimal(repr(float(x)))                 # noqa: E731
        return float((D(v) * D(a["factor"]) + D(a.get("offset", 0.0)) - D(b.get("offset", 0.0))) / D(b["factor"]))

    def has(self, key: str) -> bool:
        e = self.idx.get(key)
        return e is not None and LG.usable(e)

    def first(self, keys, unit: Optional[str] = None):
        """The first usable key of a list (a registered alias list); records the first key as missing if none."""
        keys = [keys] if isinstance(keys, str) else list(keys)
        for k in keys:
            if self.has(k):
                return self.get(k, unit)
        return self.get(keys[0], unit)

    def get(self, key: str, unit: Optional[str] = None, *, required: bool = True):
        e = self.idx.get(key)
        if e is None or not LG.usable(e):
            if required and key not in self.missing:
                self.missing.append(key)
            return None
        self.used[key] = e
        v = e["value"]
        if key.rsplit(".", 1)[-1] in ID_FIELDS:
            return [_cid(x) for x in v] if isinstance(v, list) else _cid(v)
        if unit is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = self.convert(float(v), e.get("unit"), unit)
        return v

    def keys(self, pattern: str) -> list:
        rx = re.compile(pattern)
        return [k for k in self.idx if rx.fullmatch(k)]

    def params(self) -> list:
        order = {e["key"]: i for i, e in enumerate(self.ledger["entries"])}
        return [{"key": k, "value": e["value"], "unit": e.get("unit"), "ledger_id": e["ledger_id"]}
                for k, e in sorted(self.used.items(), key=lambda kv: order[kv[0]])]


ID_FIELDS = ("from_node", "to_node", "slack_node", "heat_node", "cold_node", "gas_node", "node", "bus", "from_bus",
             "to_bus", "slack_bus", "bus_inventory", "source_nodes")


def _cid(x):
    """Canonical element id of an id value as printed ('01' -> '1', 'ix' -> '9'; the key grammar's rule)."""
    if x is None:
        return None
    from paperflow.read.validate import canon_id
    return canon_id(int(x) if isinstance(x, float) and float(x).is_integer() else x)


def _idkey(s: str):
    s = str(s)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def _elements(V: Values, family: str) -> list:
    """Element ids of '<family>[<id>].<field>' keys in ledger order (first appearance)."""
    rx = re.compile(re.escape(family) + r"\[([^\[\]]+)\]\.")
    out = []
    for k in V.idx:
        m = rx.match(k)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


# ============================================================================================ carriers (Liu style)
def _unit_ids(V: Values) -> list:
    """Ids of coupling units: coupling[<id>] with a heat-to-power ratio or a Z ratio (cost-only devices of the
    optimal dispatch are not power-flow units)."""
    out = []
    for sid in sorted(_elements(V, "coupling"), key=_idkey):
        if any(f"coupling[{sid}].{f}" in V.idx for f in ("heat_to_power_ratio", "z_ratio", "p_condensing",
                                                          "p_condensing_electric", "p_electric")):
            out.append(sid)
    return out


def coupling_units(V: Values) -> list:
    """Coupling units from coupling[<id>].* keys (Liu's three CHP units; kinds by the parameters they have)."""
    units = []
    for sid in _unit_ids(V):
        has = lambda f: V.has(f"coupling[{sid}].{f}")   # noqa: E731
        kind = "chp_extraction" if f"coupling[{sid}].z_ratio" in V.idx else "chp_fixed_ratio"
        u = {"id": sid, "kind": kind, "role": V.get(f"coupling[{sid}].role"),
             "bus": V.get(f"coupling[{sid}].bus"), "heat_node": V.get(f"coupling[{sid}].heat_node"), "params": {}}
        for f, out_name, unit in (("heat_to_power_ratio", "heat_to_power_ratio", "1"), ("z_ratio", "z_ratio", "1"),
                                  ("p_condensing", "p_condensing_MW", "MW"),
                                  ("heat_condensing", "heat_condensing_MW", "MW"),
                                  ("p_electric", "p_electric_MW", "MW"), ("vm_setpoint", "vm_setpoint_pu", "pu"),
                                  ("va_setpoint", "va_setpoint_deg", "deg")):
            if has(f):
                u["params"][out_name] = V.get(f"coupling[{sid}].{f}", unit)
        if kind == "chp_extraction" and "p_condensing_MW" not in u["params"]:
            alt = V.get(f"coupling[{sid}].p_condensing_electric", "MW", required=False)   # S8 naming
            if alt is None:
                V.get(f"coupling[{sid}].p_condensing")      # recorded as missing
            else:
                u["params"]["p_condensing_MW"] = alt
        if kind == "chp_extraction":
            V.get(f"coupling[{sid}].z_ratio")               # required (recorded as missing when a hole)
        else:
            V.get(f"coupling[{sid}].heat_to_power_ratio")
        units.append(u)
    return units


def heat_carrier(V: Values, *, injections: Optional[Mapping] = None, slack_Ts_key: Optional[str] = None,
                 friction: str = "fixed_K", K: Optional[Sequence] = None, nu_key: str = "heat.kinematic_viscosity",
                 profile: Optional[Mapping] = None) -> Optional[dict]:
    """The heat carrier (iescore-case v2 thermal object + profile) of a Liu-style network from ledger values.
    injections: {node id: MW supplied}; friction 'fixed_K' takes K per pipe (the ledger's resistance_coefficient
    entries, or `K` given), 'colebrook' / 'swamee_jain' / 'shifrinson' the roughness and fluid properties."""
    pipes_ids = sorted(_elements(V, "heat.pipe"), key=_idkey)
    pipes, ends = [], []
    for i in pipes_ids:
        f, t = V.get(f"heat.pipe[{i}].from_node"), V.get(f"heat.pipe[{i}].to_node")
        pp = {"id": str(i), "from": None if f is None else str(f), "to": None if t is None else str(t),
              "L_m": V.get(f"heat.pipe[{i}].length", "m"), "D_mm": V.get(f"heat.pipe[{i}].diameter", "mm"),
              "lambda_W_mK": V.get(f"heat.pipe[{i}].heat_transfer_coefficient", "W/(m K)")}
        rough = V.get(f"heat.pipe[{i}].roughness", "mm", required=friction != "fixed_K")
        if friction == "fixed_K":
            if rough is not None:
                pp["x-rough_mm"] = rough
            kk = None if K is None else K[len(pipes)]
            if kk is None:
                kk = V.get(f"heat.pipe[{i}].resistance_coefficient", K_UNIT)
            pp["K_Pa_s2_per_kg2"] = None if kk is None else float(kk)
        else:
            pp["rough_mm"] = rough
        pipes.append(pp)
        ends += [pp["from"], pp["to"]]
    loads = {i: V.get(f"heat.node[{i}].heat_load", "MW") for i in _elements(V, "heat.node")}
    node_ids = sorted({x for x in ends if x is not None} | set(loads), key=_idkey)
    slack = V.get("heat.slack_node")
    slack = None if slack is None else str(slack)
    inj = {str(k): v for k, v in (injections or {}).items()}
    nodes = []
    for n in node_ids:
        load = loads.get(n)
        phi = float(load or 0.0)
        if n in inj and inj[n] is not None:
            if n == slack:
                V.problems.append(f"INJECTION_AT_SLACK: a fixed injection at the heat slack node {n}")
                continue
            phi -= float(inj[n])
        nd = {"id": n, "phi_MW": 0.0 if n == slack else phi}
        if load is not None:
            nd["x-heat_load_MW"] = load
        if n in inj:
            nd["x-injection_MW"] = inj[n]
        nodes.append(nd)
    Ts = V.first(slack_Ts_key, "°C") if slack_Ts_key else V.get("heat.supply_temperature", "°C")
    cp = V.get("heat.specific_heat", "J/(kg K)")
    model = {"friction": friction, "rho_kg_m3": V.get("heat.density", "kg/m3"),
             "cp_kJ_kgK": None if cp is None else cp / 1000.0}
    if friction != "fixed_K":
        model["alpha"] = V.get("heat.local_loss_factor", "1")
    if friction in ("colebrook", "swamee_jain"):
        model["nu_m2_s"] = V.get(nu_key, "m2/s")
    for key, want in (("heat.heat_loss_law", "exp_lambda_per_length"), ("heat.slack_convention", None)):
        v = V.get(key)
        if v is not None and want is not None and v != want:
            raise CaseError("MODEL", f"{key} = {v!r}: only {want!r} is supported by the trusted heat model")
    lr = V.get("heat.load_return")                        # required: no silent default for the return mixing
    prof = dict(profile or BARRY_PROFILE)
    if lr is not None:
        prof["load_return"] = lr
    doc = {"mode": "heat", "slack": slack, "Ts_set_C": Ts, "To_C": V.get("heat.load_outlet_temperature", "°C"),
           "Ta_C": V.get("heat.ambient_temperature", "°C"), "model": model, "nodes": nodes, "pipes": pipes,
           "profile": prof}
    if cp is not None:
        doc["x-cp_J_kgK"] = cp
    return None if (_has_none(doc) or V.problems) else doc


def _has_none(obj) -> bool:
    if obj is None:
        return True
    if isinstance(obj, Mapping):
        return any(_has_none(v) for k, v in obj.items() if k not in ("sink_slack_Tr_C",))
    if isinstance(obj, list):
        return any(_has_none(v) for v in obj)
    return False


def electric_carrier(V: Values, *, fixed_P: Optional[Mapping] = None, coupled: Sequence = (),
                     labels: Optional[Mapping] = None) -> Optional[dict]:
    """The electric carrier of a physical-lines network (Liu Sec. 6.1.1 style) from ledger values: buses of
    electric.bus_inventory, cables r/x(/b) per km times length on Zbase = base_kV^2 / base_MVA, transformers
    z = z_pct/100 * base/S with X/R, loads at their power factor, generators at the coupling units' buses (slack
    first).  fixed_P {bus id: MW}; `coupled` lists generator ids whose P the coupling sets (written 0,
    'x-pg_set_by_coupling')."""
    nd = _netdoc()
    np = __import__("numpy")
    buses = V.get("electric.bus_inventory")
    base, base_kV = V.get("electric.base_power", "MVA"), V.get("electric.base_voltage", "kV")
    rk, xk = V.get("electric.line_r_per_length", "Ω/km"), V.get("electric.line_x_per_length", "Ω/km")
    bk = V.get("electric.line_b_per_length", "µS/km")
    slack = V.get("electric.slack_bus")
    units = []
    for sid in _unit_ids(V):
        b = V.get(f"coupling[{sid}].bus")
        vm = V.get(f"coupling[{sid}].vm_setpoint", "pu", required=False)
        units.append({"id": sid, "bus": b, "params": {"vm_setpoint_pu": vm}})
    if buses is None or None in (base, base_kV, rk, xk, bk, slack):
        return None
    buses = [str(b) for b in buses]
    num = {b: k + 1 for k, b in enumerate(buses)}
    zbase = base_kV ** 2 / base
    setp = {str(u["bus"]): u["params"].get("vm_setpoint_pu") for u in units if u.get("bus") is not None}
    setp = {b: v for b, v in setp.items() if v is not None}
    slack = str(slack)
    if slack not in setp:
        raise CaseError("SLACK_SETPOINT", f"the slack bus {slack} has no voltage set point")
    nan = float("nan")
    bus = np.zeros((len(buses), 13))
    for b in buses:
        r = bus[num[b] - 1]
        r[0] = num[b]
        r[1] = 3 if b == slack else (2 if b in setp else 1)
        r[7], r[8], r[9], r[10], r[11], r[12] = 1.0, 0.0, float(base_kV), 1, nan, nan
        r[6] = 1
    for b in sorted(_elements(V, "electric.load"), key=lambda s: buses.index(s) if s in buses else 1e9):
        if b not in num:
            raise CaseError("UNKNOWN_BUS", f"electric.load[{b}]: bus not in the inventory")
        P = V.get(f"electric.load[{b}].p", "MW")
        pf = V.get(f"electric.load[{b}].power_factor", "1", required=False)
        Q = None if pf is not None else V.get(f"electric.load[{b}].q", "Mvar")
        if P is None or (pf is None and Q is None):
            continue
        bus[num[b] - 1, 2] += P
        if pf is not None:
            bus[num[b] - 1, 3] += P * math.tan(math.acos(pf)) if pf < 1.0 else 0.0
        else:
            bus[num[b] - 1, 3] += Q
    gens, gen_ids = [], []
    unit_at = {str(u["bus"]): u for u in units if u.get("bus") is not None}
    order = [slack] + [b for b in buses if b in setp and b != slack]
    fixed = {str(k): v for k, v in (fixed_P or {}).items()}
    coupled_ids = []
    for b in order:
        u = unit_at.get(b)
        gid = u["id"] if u else f"g{b}"
        if b == slack:
            Pg = 0.0
        elif gid in coupled:
            Pg = 0.0
            coupled_ids.append(gid)
        elif b in fixed and fixed[b] is not None:
            Pg = float(fixed[b])
        else:
            return None                                     # a PV bus without its active power
        gens.append([num[b], Pg, 0.0, math.inf, -math.inf, setp[b], float(base), 1, math.inf, -math.inf])
        gen_ids.append(gid)
    br, br_ids = [], []
    for lid in _elements(V, "electric.line"):
        f, t = V.get(f"electric.line[{lid}].from_bus"), V.get(f"electric.line[{lid}].to_bus")
        L = V.get(f"electric.line[{lid}].length", "m")
        if None in (f, t, L):
            continue
        Lkm = float(L) / 1000.0
        br.append([num[str(f)], num[str(t)], rk * Lkm / zbase, xk * Lkm / zbase, bk * 1e-6 * Lkm * zbase,
                   0, 0, 0, 0, 0, 1, -360, 360])
        br_ids.append(lid)
    for tid in _elements(V, "electric.transformer"):
        f, t = V.get(f"electric.transformer[{tid}].from_bus"), V.get(f"electric.transformer[{tid}].to_bus")
        S_ = V.get(f"electric.transformer[{tid}].rated_power", "MVA")
        zp = V.get(f"electric.transformer[{tid}].impedance_pct", "%")
        xr = V.get(f"electric.transformer[{tid}].x_over_r", "1")
        tap = V.get(f"electric.transformer[{tid}].tap_ratio", "1")
        if None in (f, t, S_, zp, xr, tap):
            continue
        z = float(zp) / 100.0 * float(base) / float(S_)
        r = z / math.sqrt(1.0 + xr * xr)
        br.append([num[str(f)], num[str(t)], r, r * xr, 0.0, 0, 0, 0, 0.0 if tap == 1.0 else float(tap), 0, 1,
                   -360, 360])
        br_ids.append(tid)
    if V.missing:
        return None
    from iescore.electric import ElectricNet
    net = ElectricNet(float(base), bus, np.array(gens, float), np.array(br, float), bus_labels=list(buses),
                      branch_labels=br_ids, gen_labels=gen_ids)
    doc = nd.electric_carrier(net, bus_ids=buses, gen_ids=gen_ids, branch_ids=br_ids, nonfinite="matpower")
    if coupled_ids:
        doc["x-pg_set_by_coupling"] = coupled_ids
    if labels:
        for k in ("bus", "branch", "gen"):
            if labels.get(k):
                doc[f"x-{k}_labels"] = list(labels[k])
    return doc


# ============================================================================================ frozen K (Liu)
def freeze_K(heat_doc: Mapping, *, opts=None) -> tuple:
    """(K at the converged solution, K of the Shifrinson corner) per pipe for a heat carrier with a Reynolds-dependent
    friction law: solves the network once with iescore (the profile of the carrier) and evaluates K_at(m), as the
    S6 run setting frozen_K_barry does (one K vector, given unchanged to every code)."""
    nd = _netdoc()
    _iescore()
    import numpy as np
    from iescore.profiles import get_profile
    from iescore.system import MultiEnergyCase, SolveOptions, solve_system
    net = nd.thermal_net(heat_doc, "heat")
    prof = heat_doc["profile"]
    profile = get_profile("corrected").with_(thermal_mass_factor=float(prof["thermal_mass_factor"]),
                                             load_return=prof["load_return"], sink_slack_Tr=prof["sink_slack_Tr_C"],
                                             name="corrected+s9-case")
    meta = {"status": "external-benchmark", "profile_requirements": dict(prof)}
    res = solve_system(MultiEnergyCase(name="s9-freeze-K", heat=net, meta=meta), profile, opts or SolveOptions())
    if not res.converged:
        raise CaseError("FREEZE_K", "the heat network did not converge with the declared friction law")
    K = np.asarray(res.heat_net.K_at(res.heat.m), float)
    shif = dataclasses.replace(net, friction="shifrinson", nu=None)
    return K, np.asarray(shif.K(), float)


def K_sha256(K) -> str:
    import numpy as np
    return hashlib.sha256(np.asarray(K, float).astype("<f8").tobytes()).hexdigest()


def K_records(heat_doc: Mapping, K, K_corner, *, law: str, state: str) -> list:
    out = []
    for p, k, kc in zip(heat_doc["pipes"], K, K_corner):
        lo, hi = sorted([float(k), float(kc)])
        out.append({"key": f"heat.pipe[{p['id']}].resistance_coefficient", "value": float(k), "unit": K_UNIT,
                    "status": "assumption", "class": "global_physical",
                    "provenance": {"rationale": f"frozen K = (1 + alpha) 8 f L / (pi^2 rho D^5) of the declared "
                                                f"friction law {law} evaluated once at the converged {state} solution "
                                                "(S6 run setting frozen_K_barry); the paper's law is unpublished. "
                                                "Corners: the frozen value and the Shifrinson law K"},
                    "range": [lo, hi], "note": f"corner group friction_law ({law} | shifrinson)"})
    return out


# ============================================================================================ builds
def _result(ledger, cases, incomplete, info) -> dict:
    return {"ledger": ledger, "cases": cases, "incomplete": incomplete, "info": info}


# Barry Island states (Liu 2016 Sec. 6): what each case carries and which ledger values set its boundary
BARRY_STATES = {
    "sincal_heat_only": {"carriers": ("heat",),
                         "heat_injections": {"source1": "operating_point[sincal_heat_only].source1_heat_output",
                                             "source3": "operating_point[sincal_heat_only].source3_heat_output"},
                         "slack_Ts": "operating_point[sincal_heat_only].slack_supply_temperature"},
    "ipsa_electric_only": {"carriers": ("electric",),
                           "fixed_P": {"source2": "operating_point[ipsa_electric_only].source2_p_electric",
                                       "source3": "operating_point[ipsa_electric_only].source3_p_electric"}},
    "islanded_coupled_power_flow": {"carriers": ("heat", "electric", "coupling"),
                                    "fixed_P": {"source3": ["coupling[source3].p_electric",
                                                            "operating_point[power_flow].source3_p_electric"]},
                                    "coupled": ("source2",)},
}
STATES = {"liu2016_barry": BARRY_STATES}
FREEZE_AT = {"liu2016_barry": ("sincal_heat_only", "colebrook")}


def _unit_port(V: Values, sid: str, port: str):
    return V.get(f"coupling[{sid}].{port}")


def assemble_state(paper_id: str, state: str, ledger: Mapping, *, labels: Optional[Mapping] = None,
                   friction: str = "fixed_K", assumption_set: str = "A0") -> tuple:
    """(case doc or None, missing keys) of one registered state from ledger values."""
    spec = STATES[paper_id][state]
    V = Values(ledger)
    carriers = {}
    if "heat" in spec["carriers"]:
        inj = {}
        for sid, key in (spec.get("heat_injections") or {}).items():
            node = _unit_port(V, sid, "heat_node")
            val = V.first(key, "MW")
            if node is not None:
                inj[str(node)] = val
        h = heat_carrier(V, injections=inj, slack_Ts_key=spec.get("slack_Ts"), friction=friction)
        carriers["heat"] = h
    if "electric" in spec["carriers"]:
        fixed = {}
        for sid, key in (spec.get("fixed_P") or {}).items():
            b = _unit_port(V, sid, "bus")
            val = V.first(key, "MW")
            if b is not None:
                fixed[str(b)] = val
        carriers["electric"] = electric_carrier(V, fixed_P=fixed, coupled=spec.get("coupled", ()), labels=labels)
    if "coupling" in spec["carriers"]:
        carriers["coupling"] = coupling_units(V)
    for k in ("solver.tolerance",):
        V.get(k, required=False)
    missing = list(V.missing) + list(V.problems)
    if missing or any(v is None for v in carriers.values()):
        return None, missing or [f"{k} carrier incomplete" for k, v in carriers.items() if v is None]
    doc = new_case(f"{paper_id}:{state}", paper_id, carriers, V.params(), assumption_set=assumption_set,
                   notes=f"{paper_id} state {state} assembled from ledger {ledger.get('version')} "
                         f"({ledger.get('mode')} mode)")
    errs = check_case(doc, ledger)
    if errs:
        raise CaseError("INVALID_CASE", f"{state}: " + "; ".join(errs[:5]))
    return doc, []


def _freeze_into(paper_id: str, ledger: Mapping, info: dict) -> Mapping:
    """Add the frozen K entries (Liu) when the freeze state's Reynolds-law heat network can be assembled."""
    if paper_id not in FREEZE_AT:
        return ledger
    state, law = FREEZE_AT[paper_id]
    spec = STATES[paper_id][state]
    V = Values(ledger)
    inj = {}
    for sid, key in (spec.get("heat_injections") or {}).items():
        node = _unit_port(V, sid, "heat_node")
        val = V.first(key, "MW")
        if node is not None:
            inj[str(node)] = val
    hdoc = heat_carrier(V, injections=inj, slack_Ts_key=spec.get("slack_Ts"), friction=law)
    if hdoc is None or V.missing or V.problems:
        info["frozen_K"] = {"state": state, "law": law, "frozen": False, "missing": list(V.missing) + V.problems}
        return ledger
    K, Kc = freeze_K(hdoc)
    rec = {"state": state, "law": law, "frozen": True, "host_sha256": K_sha256(K), "n": int(len(K)),
           "heat_doc_sha256": case_sha256(hdoc)}
    pin = pinned_K(paper_id)
    if pin is not None:
        # the registered vector applies to exactly the network it was frozen on (sha256 of that heat carrier)
        same_inputs = (pin["state"] == state and pin["law"] == law
                       and pin.get("heat_doc_sha256") == case_sha256(hdoc))
        dev = max(_rel_dev(K, pin["K_Pa_s2_per_kg2"]), _rel_dev(Kc, pin["K_shifrinson_Pa_s2_per_kg2"]))
        rec.update(pinned_sha256=pin["sha256"], host_max_rel_dev=dev, pinned_file=pin["_path"])
        if same_inputs and dev <= PIN_RTOL:
            K, Kc = pin["K_Pa_s2_per_kg2"], pin["K_shifrinson_Pa_s2_per_kg2"]
            rec["source"] = "pinned"                       # every host uses the registered bytes
        elif same_inputs:
            raise CaseError("FROZEN_K_DRIFT", f"this host's K differs from the registered vector by {dev:.3g} "
                                              f"(> {PIN_RTOL}): {pin['_path']}")
        else:
            rec["source"] = "host (the registered vector was frozen for other inputs)"
    else:
        rec["source"] = "host"
    rec["sha256"] = K_sha256(K)
    info["frozen_K"] = rec
    return LG.extend(ledger, K_records(hdoc, K, Kc, law=law, state=state))


PIN_RTOL = 1e-12
FROZEN_DIR = Path(__file__).resolve().parent / "frozen"


def _rel_dev(a, b) -> float:
    import numpy as np
    a, b = np.asarray(a, float), np.asarray(b, float)
    if a.shape != b.shape:
        return float("inf")
    return float(np.max(np.abs(a - b) / np.maximum(np.abs(b), 1e-300))) if a.size else 0.0


def pinned_K(paper_id: str) -> Optional[dict]:
    """The registered frozen K vector of a paper (inputs/frozen/<paper_id>_K.json, sha256 checked), or None.  A K
    frozen by a solve differs between hosts in the last bits, so it is registered once and used as data."""
    p = FROZEN_DIR / f"{paper_id}_K.json"
    if not p.is_file():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    if K_sha256(d["K_Pa_s2_per_kg2"]) != d["sha256"] or \
            K_sha256(d["K_shifrinson_Pa_s2_per_kg2"]) != d["shifrinson_sha256"]:
        raise CaseError("FROZEN_K_SHA", f"{p}: the vector does not match its sha256")
    try:
        d["_path"] = p.relative_to(Path(__file__).resolve().parents[3]).as_posix()
    except ValueError:
        d["_path"] = str(p)
    return d


def _assemble_all(paper_id: str, led: Mapping, info: dict, labels=None) -> dict:
    cases, incomplete = {}, {}
    for st in STATES.get(paper_id, {}):
        doc, miss = assemble_state(paper_id, st, led, labels=labels)
        if doc is None:
            incomplete[st] = miss
        else:
            cases[st] = doc
    return _result(led, cases, incomplete, info)


def gold(paper_id: str = "liu2016_barry", *, specs: Optional[Mapping] = None, freeze: bool = True) -> dict:
    """Gold input mode: ledger draft and cases from the curated benchmark through paperflow.read.references."""
    recs, info = RC.gold_records(paper_id, specs)
    led = LG.build(paper_id, "gold", recs, inputs_sha256=info["benchmark"]["sha256"],
                   notes="gold mode: curated benchmark through paperflow.read.references (figure-read items "
                         "figure_curated); draft, not yet approved")
    if freeze:
        led = _freeze_into(paper_id, led, info)
    pl = info.get("printed_labels") or {}
    labels = None
    if pl:
        led_buses = LG.value_of(led, "electric.bus_inventory") or []
        labels = {"bus": [pl["bus"].get(b, b) for b in led_buses]}
    return _assemble_all(paper_id, led, info, labels)


def chained(paper_params, paper_id: str = "liu2016_barry", *, figure_sheet: Optional[Mapping] = None,
            sheet_path: Optional[str] = None, assumptions: Optional[Mapping] = None, allow_dev: bool = False,
            freeze: bool = True, conventions: bool = True) -> dict:
    """Chained input mode: the S8/S8b paper_params.json through canonical_extraction.  Figure-only holes stay
    missing unless a human-confirmed figure sheet closes them (figure_sheet.apply); `assumptions` {key: spec}
    registers values for global_physical / algorithmic holes (the A0 choices; never case data)."""
    from . import figure_sheet as FS
    recs, info = RC.chained_records(paper_params, state_inputs=RC.STATE_INPUTS.get(paper_id))
    info["s8_holes"] = [r["key"] for r in recs if r["status"] == "missing" and r["key"] not in info["state_inputs"]]
    if conventions:
        have = {r["key"] for r in recs}
        conv = [r for r in RC.convention_records(paper_id) if r["key"] not in have]
        recs = recs + conv
        info["conventions"] = [r["key"] for r in conv]
    led = LG.build(paper_id, "chained", recs, inputs_sha256=info["paper_params_sha256"],
                   notes="chained mode: S8 paper_params through paperflow.read.score.canonical_extraction; draft")
    if figure_sheet is not None:
        led = FS.apply(led, figure_sheet, sheet_path=sheet_path or "figure_sheet.json", allow_dev=allow_dev)
        info["figure_sheet"] = FS.sheet_sha256(figure_sheet)
    if assumptions:
        led = apply_assumptions(led, assumptions)
    if freeze:
        led = _freeze_into(paper_id, led, info)
    info["holes"] = [e["key"] for e in led["entries"] if e["status"] == "missing"]
    info["figure_holes_open"] = [e["key"] for e in led["entries"] if LG.is_figure_hole(e)]
    return _assemble_all(paper_id, led, info)


def apply_assumptions(ledger: Mapping, specs: Mapping) -> dict:
    """Register specs {key: {status assumption|calibrated, value, unit?, range, rationale, calibration_target?}} for
    keys that are holes (or absent); a key holding an original or figure value is refused (ASSUMPTION_OVERRIDE)."""
    idx = LG.by_key(ledger)
    updates, new = {}, []
    for key, sp in specs.items():
        e = idx.get(key)
        rec = RC._spec_record(key, sp, sp.get("value"), sp.get("unit", None if e is None else e.get("unit")))
        if e is None:
            new.append(rec)
        elif e["status"] != "missing":
            raise CaseError("ASSUMPTION_OVERRIDE", f"{key} is {e['status']}: an assumption never replaces a value")
        else:
            rec["class"] = e["class"]
            updates[key] = rec
    out = LG.replace_entries(ledger, updates) if updates else copy.deepcopy(dict(ledger))
    return LG.extend(out, new) if new else out


# ============================================================================================ MATPOWER
def matrix_sha256(rows) -> str:
    import numpy as np
    a = np.asarray(rows, float)
    return hashlib.sha256(a.astype("<f8").tobytes() + repr(a.shape).encode()).hexdigest()


def from_matpower_m(path, *, case_id: str, paper_id: str, snapshot_id: Optional[str] = None,
                    kind: str = "original", rel_path: Optional[str] = None) -> dict:
    """Build from a MATPOWER case file (iescore.mparse): the electric carrier (bus ids = bus numbers, branch ids =
    row numbers) and a ledger with one filled_source entry per matrix (value = the matrix sha256, provenance =
    the file's sha256 and locator), so every array a candidate gets traces to the registered file."""
    _iescore()
    import numpy as np
    from iescore import mparse
    from iescore.electric import ElectricNet
    p = Path(path)
    raw = p.read_bytes()
    fsha = hashlib.sha256(raw).hexdigest()
    text = mparse.read_text(p)
    base = mparse.parse_scalar(text, "mpc.baseMVA")
    mats = {n: mparse.parse_matrix(text, f"mpc.{n}") for n in ("bus", "gen", "branch")}
    try:
        mats["gencost"] = mparse.parse_matrix(text, "mpc.gencost")
    except KeyError:
        pass
    if mats["branch"].shape[1] < 13:
        pad = np.zeros((mats["branch"].shape[0], 13 - mats["branch"].shape[1]))
        pad[:, 0] = -360.0
        if pad.shape[1] > 1:
            pad[:, 1] = 360.0
        mats["branch"] = np.hstack([mats["branch"], pad])
    bus_ids = [str(int(b)) for b in mats["bus"][:, 0]]
    net = ElectricNet(base, mats["bus"], mats["gen"], mats["branch"], bus_labels=bus_ids)
    nd = _netdoc()
    carrier = nd.electric_carrier(net, bus_ids=bus_ids, gen_ids=[str(i + 1) for i in range(len(mats["gen"]))],
                                  branch_ids=[str(i + 1) for i in range(len(mats["branch"]))], nonfinite="matpower")
    if "gencost" in mats:
        carrier["gencost"] = [[float(v) for v in r] for r in mats["gencost"]]
    snap = snapshot_id or f"matpower:{p.stem}"
    rp = rel_path or p.name
    recs = [{"key": "electric.base_power", "value": float(base), "unit": "MVA", "status": "filled_source",
             "provenance": {"snapshot_id": snap, "path": rp, "sha256": fsha, "locator": "mpc.baseMVA"}}]
    for n, a in mats.items():
        recs.append({"key": f"electric.mpc_{n}", "value": matrix_sha256(carrier[n] if n != "gencost" else a),
                     "unit": None, "status": "filled_source",
                     "provenance": {"snapshot_id": snap, "path": rp, "sha256": fsha, "locator": f"mpc.{n}"},
                     "note": f"sha256 of the {n} matrix as carried by the case ({len(a)} rows)"})
    led = LG.build(paper_id, "gold", recs, inputs_sha256=fsha, id_prefix="M",
                   notes=f"MATPOWER file {p.name} (sha256 {fsha})")
    params = [{"key": e["key"], "value": e["value"], "unit": e["unit"], "ledger_id": e["ledger_id"]}
              for e in led["entries"]]
    doc = new_case(case_id, paper_id, {"electric": carrier}, params, kind=kind,
                   notes=f"MATPOWER case {p.name} (sha256 {fsha}) parsed by iescore.mparse")
    errs = check_case(doc, led)
    if errs:
        raise CaseError("INVALID_CASE", "; ".join(errs[:5]))
    return _result(led, {case_id: doc}, {}, {"file_sha256": fsha, "n_bus": len(bus_ids)})


def electric_matrices_match(doc: Mapping, ledger: Mapping) -> list:
    """Problems when a MATPOWER-built case's arrays no longer hash to their ledger entries."""
    out = []
    led = LG.by_key(ledger)
    el = doc["carriers"]["electric"]
    for n in ("bus", "gen", "branch", "gencost"):
        e = led.get(f"electric.mpc_{n}")
        if e is not None and n in el and matrix_sha256(el[n]) != e["value"]:
            out.append(f"electric.{n} differs from ledger {e['ledger_id']}")
    return out


# ============================================================================================ iescore cases (IES134)
GAS_PROFILE_KEYS = ("gas_re_convention", "gas_pressure_basis", "gas_friction", "P_atm_kPa")
_DEVICE_KINDS = ("cchp", "p2g", "eb", "gb", "ts", "ec")


def gas_carrier(net) -> dict:
    """iescore-case v2 gas object of a GasNet plus its profile conventions."""
    ids = [net.node_labels[i] if i < len(net.node_labels) else f"G{i + 1}" for i in range(net.n)]
    pids = [net.pipe_labels[k] if k < len(net.pipe_labels) else f"pipe{k + 1}" for k in range(net.m)]
    return {"slack": ids[int(net.slack)], "P_slack_kPa": float(net.P_slack),
            "model": {"rho_kg_m3": float(net.rho), "nu_m2_s": float(net.nu), "rough_mm": float(net.rough_mm),
                      "T_K": float(net.T), "T0_K": float(net.T0), "Z": float(net.Z)},
            "nodes": [{"id": ids[i], "load_m3h": float(net.load[i]), "supply_m3h": float(net.supply[i])}
                      for i in range(net.n)],
            "pipes": [{"id": pids[k], "from": ids[int(net.fn[k])], "to": ids[int(net.tn[k])],
                       "L_m": float(net.L_m[k]), "D_mm": float(net.D_mm[k])} for k in range(net.m)],
            "profile": {"gas_re_convention": net.re_convention, "gas_pressure_basis": net.pressure_basis,
                        "gas_friction": net.friction, "P_atm_kPa": float(net.P_atm)}}


def gas_net(doc: Mapping):
    """iescore GasNet of a gas carrier (iescore's v2 reader, then the profile conventions)."""
    _iescore()
    from iescore.jsoncase_v2 import case_from_dict_v2
    d = {k: v for k, v in dict(doc).items() if not str(k).startswith("x-")}
    prof = d.pop("profile", None)
    if not isinstance(prof, Mapping) or set(prof) != set(GAS_PROFILE_KEYS):
        raise CaseError("GAS_PROFILE", f"gas.profile must state exactly {list(GAS_PROFILE_KEYS)}")
    case = case_from_dict_v2({"format": "iescore-case", "version": 2, "name": "ai4r-s9-gas", "gas": d})
    return dataclasses.replace(case.gas, re_convention=prof["gas_re_convention"],
                               pressure_basis=prof["gas_pressure_basis"], friction=prof["gas_friction"],
                               P_atm=float(prof["P_atm_kPa"]))


def _profile_of(profile):
    _iescore()
    from iescore.profiles import get_profile
    return get_profile(profile)


def from_iescore(mcase, *, case_id: str, paper_id: str = "ies134", kind: str = "ies134", profile="corrected",
                 snapshot_id: Optional[str] = None, source: str = "iescore") -> dict:
    """Build from an iescore MultiEnergyCase (e.g. iescore.ies134.build_case): networks with the solve-time profile
    applied (thermal mass factor, load return, sink-slack Tr; gas Reynolds convention, pressure basis, friction),
    heat/cold friction law and K, loss coefficients U as data, devices as coupling units.  One filled_source ledger
    entry per carrier table (value = sha256 of the carrier document as written)."""
    nd = _netdoc()
    from iescore.system import _gas_with_profile, _thermal_with_profile
    prof = _profile_of(profile)
    carriers = {}
    if mcase.electric is not None:
        carriers["electric"] = nd.electric_carrier(mcase.electric, nonfinite="matpower")
    for key in ("heat", "cold"):
        net = getattr(mcase, key)
        if net is not None:
            carriers[key] = nd.thermal_carrier(_thermal_with_profile(net, prof))
    if mcase.gas is not None:
        carriers["gas"] = gas_carrier(_gas_with_profile(mcase.gas, prof))
    units = _devices_to_units(mcase, carriers)
    if units:
        carriers["coupling"] = units
    snap = snapshot_id or str(mcase.meta.get("base_identity") or mcase.name)
    recs = []
    for key in ("electric", "heat", "cold", "gas", "coupling"):
        if key in carriers:
            h = hashlib.sha256(canonical_bytes(carriers[key])).hexdigest()
            recs.append({"key": "coupling[devices].table_sha256" if key == "coupling" else f"{key}.carrier_sha256",
                         "value": h, "unit": None, "status": "filled_source",
                         "provenance": {"snapshot_id": snap[:120], "path": source[:300], "sha256": h,
                                        "locator": f"{source}: {key}"[:200]}})
    led = LG.build(paper_id, "gold", recs, id_prefix="I", notes=f"iescore case {mcase.name} ({snap})")
    params = [{"key": e["key"], "value": e["value"], "unit": e["unit"], "ledger_id": e["ledger_id"]}
              for e in led["entries"]]
    doc = new_case(case_id, paper_id, carriers, params, kind=kind,
                   notes=f"from iescore case {mcase.name}; profile {prof.name}")
    errs = check_case(doc, led)
    if errs:
        raise CaseError("INVALID_CASE", "; ".join(errs[:5]))
    return _result(led, {case_id: doc}, {}, {"profile": prof.name, "snapshot_id": snap})


def _devices_to_units(mcase, carriers: Mapping) -> list:
    el = carriers.get("electric")
    bus_id = {}
    if el is not None:
        for i, row in enumerate(el["bus"]):
            bus_id[int(row[0])] = el["bus_ids"][i]
    ids = {k: [n["id"] for n in carriers[k]["nodes"]] for k in ("heat", "cold", "gas") if k in carriers}
    gen_ids = list(el.get("gen_ids") or []) if el is not None else []
    units = []
    for kind in _DEVICE_KINDS:
        for j, dev in enumerate(getattr(mcase.devices, kind)):
            row = dataclasses.asdict(dev)
            u = {"id": f"{kind}{j + 1}", "kind": kind, "role": "device", "params": {}}
            for f, v in row.items():
                if f in ("bus",) and v is not None:
                    u["bus"] = bus_id.get(int(v), str(int(v)))
                elif f in ("heat_node", "cold_node", "gas_node") and v is not None:
                    u[f] = ids[f.split("_")[0]][int(v)]
                elif f == "gen_row" and v is not None:
                    u["gen"] = gen_ids[int(v)] if int(v) < len(gen_ids) else str(int(v))
                elif isinstance(v, float) and not math.isfinite(v):
                    u["params"][f] = "inf" if v > 0 else ("-inf" if v < 0 else "nan")
                else:
                    u["params"][f] = v
            units.append(u)
    return units


def to_iescore(doc: Mapping):
    """iescore MultiEnergyCase of a case document (networks via the trusted readers; devices of from_iescore units)."""
    nd = _netdoc()
    from iescore.system import CCHP, EB, EC, GB, P2G, TS, Devices, MultiEnergyCase
    c = doc["carriers"]
    enet = nd.electric_net(c["electric"]) if "electric" in c else None
    heat = nd.thermal_net(c["heat"], "heat") if "heat" in c else None
    cold = nd.thermal_net(c["cold"], "cold") if "cold" in c else None
    gas = gas_net(c["gas"]) if "gas" in c else None
    cls = {"cchp": CCHP, "p2g": P2G, "eb": EB, "gb": GB, "ts": TS, "ec": EC}
    dev = {k: [] for k in cls}
    if enet is not None:
        num = {bid: int(enet.bus[i, 0]) for i, bid in enumerate(c["electric"]["bus_ids"])}
        gidx = {g: i for i, g in enumerate(c["electric"].get("gen_ids") or [])}
    for u in c.get("coupling") or []:
        if u.get("kind") not in cls:
            continue
        kw = {k: (float(v) if v in ("inf", "-inf", "nan") else v) for k, v in (u.get("params") or {}).items()}
        if "bus" in u:
            kw["bus"] = num[u["bus"]]
        for port, net in (("heat_node", heat), ("cold_node", cold), ("gas_node", gas)):
            if port in u:
                kw[port] = list(net.node_labels).index(u[port])
        if "gen" in u:
            kw["gen_row"] = gidx[u["gen"]]
        dev[u["kind"]].append(cls[u["kind"]](**kw))
    return MultiEnergyCase(name=doc["case_id"], electric=enet, gas=gas, heat=heat, cold=cold, devices=Devices(**dev),
                           gen_labels=list(enet.gen_labels) if enet is not None else [])


# ============================================================================================ metamorphic (M1-M4)
DERIVE_KINDS = {"M1": "load_scale", "M2": "relabel", "M3": "start_perturbation", "M4": "unit_invariance"}


class _Draw:
    """Platform-independent deterministic draws: u_k = sha256(seed | label | k) / 2^64 (no numpy RNG streams)."""

    def __init__(self, seed: int, label: str):
        self.seed, self.label, self.k = int(seed), str(label), 0

    def u(self) -> float:
        h = hashlib.sha256(f"{self.seed}|{self.label}|{self.k}".encode()).digest()
        self.k += 1
        return int.from_bytes(h[:8], "big") / 2.0 ** 64

    def uniform(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.u()

    def sign(self) -> float:
        return 1.0 if self.u() < 0.5 else -1.0

    def permutation(self, items: Sequence) -> list:
        out = list(items)
        for i in range(len(out) - 1, 0, -1):
            j = min(int(self.u() * (i + 1)), i)
            out[i], out[j] = out[j], out[i]
        return out

    def choice(self, items: Sequence):
        return items[min(int(self.u() * len(items)), len(items) - 1)]


def seeds_sha256(seeds: Mapping) -> str:
    """The committed sha256 of a seed set {plan id: integer seed} (canonical JSON)."""
    for k, v in seeds.items():
        if isinstance(v, bool) or not isinstance(v, int):
            raise CaseError("SEED", f"seed {k!r} must be an integer")
    return hashlib.sha256(canonical_bytes({str(k): int(v) for k, v in seeds.items()})).hexdigest()


def load_seeds(path, expected_sha256: str) -> dict:
    seeds = json.loads(Path(path).read_text(encoding="utf-8"))
    if seeds_sha256(seeds) != expected_sha256:
        raise CaseError("SEED_SHA", f"{path}: the seeds do not match the committed sha256")
    return seeds


def _kind(plan_entry: Mapping) -> str:
    k = plan_entry.get("kind") or plan_entry.get("id")
    k = DERIVE_KINDS.get(k, k)
    if k not in DERIVE_KINDS.values():
        raise CaseError("DERIVE_KIND", f"unknown metamorphic kind {plan_entry.get('kind')!r}")
    return k


def derive(doc: Mapping, plan_entry: Mapping, seed: int) -> tuple:
    """(derived case, meta) of one metamorphic plan entry {id, kind, params}.  Deterministic in (case, entry, seed);
    meta holds what the evaluator needs to map results back (factors, id maps) and is never staged."""
    kind = _kind(plan_entry)
    pid = str(plan_entry.get("id") or kind)
    params = dict(plan_entry.get("params") or {})
    d = _Draw(seed, f"{doc['case_id']}|{pid}|{kind}")
    out = copy.deepcopy(dict(doc))
    meta = {"plan_id": pid, "kind": kind, "params": params, "derived_from": doc["case_id"]}
    if kind == "load_scale":
        _m1(out, d, params, meta)
    elif kind == "relabel":
        _m2(out, d, params, meta)
    elif kind == "start_perturbation":
        _m3(out, d, params, meta)
    else:
        _m4(out, d, params, meta)
    out["case_id"] = f"{doc['case_id']}:{pid}"[:96]
    out["kind"] = "derived"
    out["derived_from"] = doc["case_id"]
    out["notes"] = f"metamorphic {pid} ({kind}) of {doc['case_id']}"
    errs = check_case(out)
    if errs:
        raise CaseError("INVALID_DERIVED", "; ".join(errs[:5]))
    meta["case_sha256"] = case_sha256(out)
    return out, meta


def derive_all(doc: Mapping, plan: Sequence[Mapping], seeds: Mapping, seed_sha256: str) -> list:
    """Derived cases of every plan entry, after checking the seeds against the committed sha256."""
    if seeds_sha256(seeds) != seed_sha256:
        raise CaseError("SEED_SHA", "the seeds do not match the committed sha256")
    out = []
    for pe in plan:
        pid = str(pe.get("id"))
        if pid not in seeds:
            raise CaseError("SEED", f"no seed for plan entry {pid}")
        out.append(derive(doc, pe, seeds[pid]))
    return out


_LOAD_PARAM = re.compile(r"^(?:heat|cold)\.node\[[^\]]+\]\.(?:heat|cold)_load$|^electric\.load\[[^\]]+\]\.(?:p|q)$|"
                         r"^gas\.(?:node|load)\[[^\]]+\]\.gas_load$")


def _m1(out: dict, d: _Draw, params: Mapping, meta: dict) -> None:
    lo, hi = params.get("delta", [0.01, 0.05])
    f = 1.0 + d.sign() * d.uniform(float(lo), float(hi))
    meta["factor"] = f
    c = out["carriers"]
    if "electric" in c:
        for row in c["electric"]["bus"]:
            row[2] *= f
            row[3] *= f
    for key in ("heat", "cold"):
        if key in c:
            for n in c[key]["nodes"]:
                if "x-heat_load_MW" in n:                    # Liu style: loads and injections apart
                    load = float(n["x-heat_load_MW"]) * f
                    n["x-heat_load_MW"] = load
                    n["phi_MW"] = 0.0 if n["id"] == c[key]["slack"] else load - float(n.get("x-injection_MW", 0.0))
                elif float(n.get("phi_MW", 0.0)) > 0:          # net demand: loads only
                    n["phi_MW"] = float(n["phi_MW"]) * f
    if "gas" in c:
        for n in c["gas"]["nodes"]:
            n["load_m3h"] = float(n.get("load_m3h", 0.0)) * f
    for p in out["params"]:
        if _LOAD_PARAM.match(p["key"]) and isinstance(p["value"], (int, float)):
            p["value"] = p["value"] * f


def _relabel_key(key: str, maps: Mapping) -> str:
    m = re.match(r"^(heat|cold|gas)\.(node|pipe)\[([^\]]+)\]\.(.+)$", key)
    if m:
        mp = maps.get(f"{m.group(1)}.{m.group(2)}", {})
        return f"{m.group(1)}.{m.group(2)}[{mp.get(m.group(3), m.group(3))}].{m.group(4)}"
    m = re.match(r"^electric\.(load|bus)\[([^\]]+)\]\.(.+)$", key)
    if m:
        mp = maps.get("electric.bus", {})
        return f"electric.{m.group(1)}[{mp.get(m.group(2), m.group(2))}].{m.group(3)}"
    m = re.match(r"^electric\.line\[([^\]-]+)-([^\]]+)\]\.(.+)$", key)
    if m:
        mp = maps.get("electric.bus", {})
        a, b = sorted([mp.get(m.group(1), m.group(1)), mp.get(m.group(2), m.group(2))], key=_idkey)
        return f"electric.line[{a}-{b}].{m.group(3)}"
    return key


_NODE_VALUE_FIELDS = {"from_node": "node", "to_node": "node", "slack_node": "node", "source_nodes": "node",
                      "heat_node": "heat.node", "cold_node": "cold.node", "gas_node": "gas.node",
                      "bus": "electric.bus", "from_bus": "electric.bus", "to_bus": "electric.bus",
                      "slack_bus": "electric.bus", "bus_inventory": "electric.bus"}


def _m2(out: dict, d: _Draw, params: Mapping, meta: dict) -> None:
    """Seeded relabelling: ids are permuted within each id set (numeric ids stay canonical) and rows reordered."""
    c = out["carriers"]
    maps = {}
    fresh = bool(params.get("fresh_ids"))
    if "electric" in c:
        el = c["electric"]
        ids = list(el["bus_ids"])
        if fresh:     # INTEG: new ids outside the original id set (numeric: they are the new MATPOWER bus numbers)
            base = 100 * (1 + min(int(d.u() * 9), 8))
            new_ids = d.permutation([str(base + k) for k in range(1, len(ids) + 1)])
        else:
            new_ids = d.permutation(ids)
        mp = dict(zip(ids, new_ids))
        numeric = fresh or all(b.isdigit() and int(b) == int(el["bus"][i][0]) for i, b in enumerate(ids))
        num_map = {int(el["bus"][i][0]): (int(mp[b]) if numeric else int(el["bus"][i][0]))
                   for i, b in enumerate(ids)}
        order = d.permutation(list(range(len(ids))))
        bus = [list(el["bus"][i]) for i in order]
        for row in bus:
            row[0] = float(num_map[int(row[0])])
        el["bus"] = bus
        el["bus_ids"] = [mp[ids[i]] for i in order]
        for row in el["gen"]:
            row[0] = float(num_map[int(row[0])])
        for row in el["branch"]:
            row[0], row[1] = float(num_map[int(row[0])]), float(num_map[int(row[1])])
        border = d.permutation(list(range(len(el["branch"]))))
        el["branch"] = [el["branch"][i] for i in border]
        if el.get("branch_ids"):
            el["branch_ids"] = [_relabel_branch(el["branch_ids"][i], mp) for i in border]
        for k in ("x-bus_labels",):
            if k in el:
                el[k] = [el[k][i] for i in order]
        if "x-nonfinite_replaced" in el:
            el["x-nonfinite_replaced"] = [f"(rows reordered by {meta['plan_id']}) " + s for s in el["x-nonfinite_replaced"]]
        maps["electric.bus"] = mp
        meta["bus_number_map"] = {str(k): v for k, v in num_map.items()}
    for key in ("heat", "cold"):
        if key not in c:
            continue
        t = c[key]
        nids = [n["id"] for n in t["nodes"]]
        pids = [p["id"] for p in t["pipes"]]
        if fresh:
            nm = dict(zip(nids, d.permutation([f"n{500 + k}" for k in range(len(nids))])))
            pm = dict(zip(pids, d.permutation([f"p{700 + k}" for k in range(len(pids))])))
        else:
            nm, pm = dict(zip(nids, d.permutation(nids))), dict(zip(pids, d.permutation(pids)))
        t["nodes"] = [dict(t["nodes"][i], id=nm[t["nodes"][i]["id"]]) for i in d.permutation(list(range(len(nids))))]
        t["pipes"] = [dict(t["pipes"][i], id=pm[t["pipes"][i]["id"]], **{"from": nm[t["pipes"][i]["from"]],
                                                                       "to": nm[t["pipes"][i]["to"]]})
                      for i in d.permutation(list(range(len(pids))))]
        t["slack"] = nm[t["slack"]]
        maps[f"{key}.node"], maps[f"{key}.pipe"] = nm, pm
    for u in c.get("coupling") or []:
        if "bus" in u and "electric.bus" in maps:
            u["bus"] = maps["electric.bus"].get(u["bus"], u["bus"])
        for port in ("heat_node", "cold_node", "gas_node"):
            mp = maps.get(f"{port.split('_')[0]}.node")
            if port in u and mp:
                u[port] = mp.get(u[port], u[port])
    for p in out["params"]:
        p["key"] = _relabel_key(p["key"], maps)
        field = p["key"].rsplit(".", 1)[-1]
        target = _NODE_VALUE_FIELDS.get(field)
        if target is None:
            continue
        carrier = p["key"].split(".", 1)[0].split("[", 1)[0]
        mp = maps.get(target if "." in target else f"{carrier}.{target}") or {}
        if isinstance(p["value"], list):
            p["value"] = [mp.get(str(v), v) for v in p["value"]]
        elif p["value"] is not None:
            p["value"] = mp.get(str(p["value"]), p["value"])
    meta["id_maps"] = maps


def _relabel_branch(bid: str, mp: Mapping) -> str:
    m = re.fullmatch(r"([^-]+)-([^-]+)", str(bid))
    if m and m.group(1) in mp and m.group(2) in mp:
        a, b = sorted([mp[m.group(1)], mp[m.group(2)]], key=_idkey)
        return f"{a}-{b}"
    return bid


def _m3(out: dict, d: _Draw, params: Mapping, meta: dict) -> None:
    """A registered perturbed start S0 over canonical component names (the harness maps it into its layout)."""
    c = out["carriers"]
    mult, add = {}, {}
    ev, ea = float(params.get("vm_rel", 0.02)), float(params.get("va_rad", 0.02))
    em, et, ep = float(params.get("m_rel", 0.05)), float(params.get("t_K", 0.5)), float(params.get("p_MW", 0.05))
    if "electric" in c:
        el = c["electric"]
        for row, bid in zip(el["bus"], el["bus_ids"]):
            if int(row[1]) == 1:
                mult[f"electric.Vm[{bid}]"] = 1.0 + d.uniform(-ev, ev)
            if int(row[1]) != 3:
                add[f"electric.Va[{bid}]"] = d.uniform(-ea, ea)
    for key in ("heat", "cold"):
        if key in c:
            for p in c[key]["pipes"]:
                mult[f"{key}.m[{p['id']}]"] = 1.0 + d.uniform(-em, em)
            for n in c[key]["nodes"]:
                add[f"{key}.Ts[{n['id']}]"] = d.uniform(-et, et)
                add[f"{key}.Tr[{n['id']}]"] = d.uniform(-et, et)
    for u in c.get("coupling") or []:
        add[f"coupling.P_MW[{u['id']}]"] = d.uniform(-ep, ep)
    base = (out.get("starts") or {}).get("S0", {"rule": "flat"})
    out["starts"] = {"S0": {"rule": "perturbed", "base": base.get("rule", "flat"), "multiplicative": mult,
                            "additive": add}}
    meta["n_perturbed"] = len(mult) + len(add)


def _m4(out: dict, d: _Draw, params: Mapping, meta: dict) -> None:
    """Per-unit invariance: the electric system base is scaled by s (r, x scale by s, b by 1/s); physical values
    (MW, Mvar, kV) are unchanged, so the physical solution is too."""
    c = out["carriers"]
    if "electric" not in c:
        raise CaseError("DERIVE_NA", "unit_invariance needs an electric carrier")
    s = float(d.choice(list(params.get("base_scales", [10.0, 100.0]))))
    el = c["electric"]
    el["baseMVA"] = el["baseMVA"] * s
    for row in el["branch"]:
        row[2], row[3], row[4] = row[2] * s, row[3] * s, row[4] / s
    for p in out["params"]:
        if p["key"] == "electric.base_power" and isinstance(p["value"], (int, float)):
            p["value"] = p["value"] * s
    meta["base_scale"] = s


class _FixedDraw:
    """A draw that returns one given factor: _m1 with f = 1 + sign * delta taken from the evaluator's own draw."""

    def __init__(self, factor: float):
        self.f = float(factor)

    def sign(self) -> float:
        return 1.0 if self.f >= 1.0 else -1.0

    def uniform(self, lo: float, hi: float) -> float:
        return abs(self.f - 1.0)


def scale_loads(doc: Mapping, factor: float, *, tag: str = "M1") -> tuple:
    """(case, meta) with every load scaled by `factor` exactly as derive's load_scale (M1) does (fixed injections,
    coupling ratios and set points unchanged)."""
    out = copy.deepcopy(dict(doc))
    meta = {"plan_id": tag, "kind": "load_scale", "params": {}, "derived_from": doc["case_id"]}
    _m1(out, _FixedDraw(factor), {}, meta)
    meta["factor"] = float(factor)
    out["case_id"] = f"{doc['case_id']}:{tag}"[:96]
    out["kind"] = "derived"
    out["derived_from"] = doc["case_id"]
    out["notes"] = f"loads scaled by {float(factor)!r} ({tag}) of {doc['case_id']}"
    errs = check_case(out)
    if errs:
        raise CaseError("INVALID_DERIVED", "; ".join(errs[:5]))
    meta["case_sha256"] = case_sha256(out)
    return out, meta


def derive_metamorphic(doc: Mapping, item: Mapping, draw: Mapping) -> tuple:
    """The evaluator's derive hook (eval/pack.py): (case, info) of a metamorphic plan item {id, kind, params} with
    the evaluator's seeded draw {value, seed_int} (INTEG adapter over derive):
      M1 / load_scale (also the load_scale sweep axis): loads times draw['value'], info {factor}
      M2 / relabel: derive(..., seed=draw['seed_int']), info {id_map: {'electric.bus'|'heat.node'|...: {old: new}},
                    bus_number_map}
      M4 / unit_invariance: derive(..., seed=draw['seed_int']), info {base_scale}
      M3 / start_perturbation: the perturbed S0 is written into the case; no x0_rule is returned, because the driver
                    cannot inject a start vector into a formulation (eval M3 then stays NA, START_NOT_INJECTABLE,
                    rather than passing on an unperturbed 'registered:S0')
    """
    kind = _kind({"id": item.get("id"), "kind": item.get("kind")})
    if kind == "load_scale":
        out, meta = scale_loads(doc, float(draw["value"]), tag=str(item.get("id") or "M1"))
        return out, {"factor": meta["factor"], "id_map": None}
    params = dict(item.get("params") or {})
    if kind == "relabel":
        params.setdefault("fresh_ids", True)     # new labels, not a permutation of the old ones
    out, meta = derive(doc, {"id": item.get("id"), "kind": kind, "params": params}, int(draw.get("seed_int", 0)))
    info = {"id_map": meta.get("id_maps")}
    if "bus_number_map" in meta:
        info["bus_number_map"] = meta["bus_number_map"]
    if "base_scale" in meta:
        info["base_scale"] = meta["base_scale"]
    return out, info


__all__ = ["SCHEMA_ID", "FORBIDDEN", "CaseError", "Values", "gold", "chained", "from_matpower_m", "from_iescore",
           "to_iescore", "derive", "derive_all", "seeds_sha256", "load_seeds", "check_case", "write_case",
           "case_sha256", "find_forbidden", "freeze_K", "K_sha256", "assemble_state", "heat_carrier",
           "electric_carrier", "coupling_units", "apply_assumptions", "gas_carrier", "gas_net", "matrix_sha256",
           "electric_matrices_match", "BARRY_STATES", "STATES", "new_case", "scale_loads",
           "derive_metamorphic"]
