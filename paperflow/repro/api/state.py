"""CanonicalState: the carrier-neutral state every component's result is mapped to.

Units (fixed):
    electric  Vm [pu], Va [rad]                       per bus
    heat/cold m [kg/s] per pipe; Ts, Tr [degC], p [Pa] per node
    gas       p [kPa] per node, f [m3/h, standard state] per pipe   (iescore/gas.py conventions)
    coupling  {unit id: {"P_MW": ..., "Phi_MW": ...}}

Canonical component names: '<carrier>.<field>[<element id>]', e.g. 'electric.Va[3]', 'heat.m[12]',
'coupling.P_MW[chp1]'.  A Layout whose names follow this grammar maps to and from a state with x_from_state /
state_from_x, so the evaluator can put a trusted root into a candidate's layout (XMODEL) without paper code.
"""
from __future__ import annotations

import math
import re
from typing import Mapping, Optional

import numpy as np

from .errors import LayoutError

CANONICAL_FIELDS = {
    "electric": {"Vm": ("bus", "pu"), "Va": ("bus", "rad")},
    "heat": {"m": ("pipe", "kg/s"), "Ts": ("node", "degC"), "Tr": ("node", "degC"), "p": ("node", "Pa")},
    "cold": {"m": ("pipe", "kg/s"), "Ts": ("node", "degC"), "Tr": ("node", "degC"), "p": ("node", "Pa")},
    "gas": {"p": ("node", "kPa"), "f": ("pipe", "m3/h")},
    "coupling": {"P_MW": ("unit", "MW"), "Phi_MW": ("unit", "MW")},
}
_NAME = re.compile(r"^(electric|heat|cold|gas|coupling)\.([A-Za-z_]+)\[([^\[\]]+)\]$")


def canonical_name(carrier: str, field: str, elem_id) -> str:
    if carrier not in CANONICAL_FIELDS or field not in CANONICAL_FIELDS[carrier]:
        raise LayoutError(f"{carrier}.{field} is not a canonical field")
    return f"{carrier}.{field}[{elem_id}]"


def parse_canonical_name(name: str) -> Optional[tuple]:
    """(carrier, field, element id) of a canonical component name, None for any other name."""
    m = _NAME.match(str(name))
    if not m or m.group(2) not in CANONICAL_FIELDS[m.group(1)]:
        return None
    return m.group(1), m.group(2), m.group(3)


class CarrierState:
    """One carrier: element ids per family and field arrays aligned with them."""

    def __init__(self, carrier: str, ids: Mapping, values: Mapping):
        if carrier not in CANONICAL_FIELDS or carrier == "coupling":
            raise LayoutError(f"unknown carrier {carrier!r}")
        self.carrier = carrier
        fam_ids = {str(f): tuple(str(i) for i in v) for f, v in ids.items()}
        vals = {}
        for field, v in values.items():
            if field not in CANONICAL_FIELDS[carrier]:
                raise LayoutError(f"{carrier}: {field!r} is not a canonical field ({sorted(CANONICAL_FIELDS[carrier])})")
            fam = CANONICAL_FIELDS[carrier][field][0]
            if fam not in fam_ids:
                raise LayoutError(f"{carrier}.{field}: no {fam} ids")
            a = np.array(v, dtype=float).reshape(-1)
            if a.size != len(fam_ids[fam]):
                raise LayoutError(f"{carrier}.{field}: {a.size} values for {len(fam_ids[fam])} {fam} ids")
            a.setflags(write=False)
            vals[field] = a
        self.ids = fam_ids
        self.values = vals

    def get(self, field: str, elem_id) -> float:
        fam = CANONICAL_FIELDS[self.carrier][field][0]
        ids = self.ids[fam]
        return float(self.values[field][ids.index(str(elem_id))])

    def to_json(self) -> dict:
        return {"ids": {f: list(v) for f, v in sorted(self.ids.items())},
                "values": {f: [_jnum(x) for x in v] for f, v in sorted(self.values.items())}}

    @classmethod
    def from_json(cls, carrier: str, d: Mapping) -> "CarrierState":
        return cls(carrier, d["ids"], {f: [math.nan if x is None else x for x in v] for f, v in d["values"].items()})


def _jnum(x):
    x = float(x)
    return x if math.isfinite(x) else None


class CanonicalState:
    """Electric, heat, cold, gas carrier states (each optional) and coupling unit powers."""

    def __init__(self, electric: Optional[CarrierState] = None, heat: Optional[CarrierState] = None,
                 cold: Optional[CarrierState] = None, gas: Optional[CarrierState] = None,
                 coupling: Optional[Mapping] = None):
        for name, c in (("electric", electric), ("heat", heat), ("cold", cold), ("gas", gas)):
            if c is not None and (not isinstance(c, CarrierState) or c.carrier != name):
                raise LayoutError(f"{name}: expected a CarrierState of carrier {name!r}")
        self.electric, self.heat, self.cold, self.gas = electric, heat, cold, gas
        cp = {}
        for uid, vals in (coupling or {}).items():
            bad = sorted(set(vals) - set(CANONICAL_FIELDS["coupling"]))
            if bad:
                raise LayoutError(f"coupling[{uid}]: unknown fields {bad}")
            cp[str(uid)] = {k: float(v) for k, v in vals.items()}
        self.coupling = cp

    # ------------------------------------------------------------------ constructors
    @classmethod
    def electric_state(cls, bus_ids, Vm, Va, **kw) -> "CanonicalState":
        return cls(electric=CarrierState("electric", {"bus": bus_ids}, {"Vm": Vm, "Va": Va}), **kw)

    @staticmethod
    def thermal(carrier: str, node_ids, pipe_ids, m, Ts, Tr, p=None) -> CarrierState:
        vals = {"m": m, "Ts": Ts, "Tr": Tr}
        if p is not None:
            vals["p"] = p
        return CarrierState(carrier, {"node": node_ids, "pipe": pipe_ids}, vals)

    @staticmethod
    def gas_carrier(node_ids, pipe_ids, p, f) -> CarrierState:
        return CarrierState("gas", {"node": node_ids, "pipe": pipe_ids}, {"p": p, "f": f})

    # ------------------------------------------------------------------ access
    def carriers(self) -> dict:
        return {k: v for k, v in (("electric", self.electric), ("heat", self.heat), ("cold", self.cold),
                                  ("gas", self.gas)) if v is not None}

    def get(self, name: str) -> float:
        p = parse_canonical_name(name)
        if p is None:
            raise LayoutError(f"{name!r} is not a canonical name")
        carrier, field, eid = p
        if carrier == "coupling":
            return float(self.coupling[eid][field])
        c = getattr(self, carrier)
        if c is None or field not in c.values:
            raise LayoutError(f"state has no {carrier}.{field}")
        return c.get(field, eid)

    def names(self) -> list:
        out = []
        for carrier, c in self.carriers().items():
            for field in sorted(c.values):
                fam = CANONICAL_FIELDS[carrier][field][0]
                out.extend(canonical_name(carrier, field, i) for i in c.ids[fam])
        for uid in sorted(self.coupling):
            out.extend(canonical_name("coupling", f, uid) for f in sorted(self.coupling[uid]))
        return out

    # ------------------------------------------------------------------ json
    def to_json(self) -> dict:
        d = {k: v.to_json() for k, v in self.carriers().items()}
        if self.coupling:
            d["coupling"] = {u: {f: _jnum(v) for f, v in sorted(vals.items())}
                             for u, vals in sorted(self.coupling.items())}
        return d

    @classmethod
    def from_json(cls, d: Mapping) -> "CanonicalState":
        kw = {k: CarrierState.from_json(k, d[k]) for k in ("electric", "heat", "cold", "gas") if d.get(k)}
        cp = {u: {f: (math.nan if v is None else v) for f, v in vals.items()} for u, vals in (d.get("coupling") or {}).items()}
        return cls(coupling=cp, **kw)


def x_from_state(layout, state: CanonicalState) -> np.ndarray:
    """The vector of `layout` taken from `state` (every component name must be canonical and present)."""
    out = np.empty(layout.n, dtype=float)
    for i, nm in enumerate(layout.names):
        if parse_canonical_name(nm) is None:
            raise LayoutError(f"component {nm!r} is not a canonical name; a paper state map is needed")
        out[i] = state.get(nm)
    return out


def state_from_x(layout, x) -> CanonicalState:
    """A partial CanonicalState holding the canonical components of `layout` (other names are ignored).  Fields of
    one element family share the union of their ids; an id a field does not cover is NaN (e.g. Vm of a PV bus when
    only Va is an unknown there)."""
    v = np.asarray(x, dtype=float).reshape(-1)
    if v.size != layout.n:
        raise LayoutError(f"vector of size {v.size} for a layout of size {layout.n}")
    groups: dict = {}
    coupling: dict = {}
    for i, nm in enumerate(layout.names):
        p = parse_canonical_name(nm)
        if p is None:
            continue
        carrier, field, eid = p
        if carrier == "coupling":
            coupling.setdefault(eid, {})[field] = float(v[i])
            continue
        groups.setdefault(carrier, {}).setdefault(field, []).append((eid, float(v[i])))
    kw = {}
    for carrier, fields in groups.items():
        ids: dict = {}
        for field, pairs in fields.items():
            fam = CANONICAL_FIELDS[carrier][field][0]
            lst = ids.setdefault(fam, [])
            for e, _ in pairs:
                if e not in lst:
                    lst.append(e)
        vals = {}
        for field, pairs in fields.items():
            fam = CANONICAL_FIELDS[carrier][field][0]
            got = dict(pairs)
            vals[field] = [got.get(e, math.nan) for e in ids[fam]]
        kw[carrier] = CarrierState(carrier, {f: tuple(v) for f, v in ids.items()}, vals)
    return CanonicalState(coupling=coupling, **kw)
