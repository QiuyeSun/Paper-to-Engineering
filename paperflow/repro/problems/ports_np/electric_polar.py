"""electric_polar/1: the polar AC power flow of a MATPOWER-format network as a trusted method-API Problem.

    prob = build_problem(case_doc)              # case_doc: ai4r-s9-case/1 with carriers.electric
    prob.residual(x), prob.jacobian(x)          # newton_pf's mismatch and Jacobian, bitwise (same V)
    prob.x0("flat" | "case" | "scaled:<k>" | "registered:<start id>")
    prob.to_canonical(x) -> CanonicalState(electric: Vm [pu], Va [rad] of every bus)

Unknowns x = [Va at the PV and PQ buses (rad), Vm at the PQ buses (pu)] in iescore's order (pv then pq, each by bus
row), named 'electric.Va[<bus id>]' / 'electric.Vm[<bus id>]'.  Rows F = [P mismatch at the PV and PQ buses, Q
mismatch at the PQ buses] in p.u. on baseMVA (blocks 'P' and 'Q'), F = Re/Im(V conj(Ybus V) - Sbus) exactly as the
closure in iescore.electric.newton_pf; J is newton_pf's sparse Jacobian.  Sign convention F(x) = 0, Newton step
x+ = x - J^-1 F (as newton_pf's dx = -J^-1 F).

Fixed parts of V (the reference angle and |V| = Vg at voltage-controlled buses) are taken from iescore's 'case'
start (solve_power_flow, start='case'); the 'flat' start differs from it only in the unknown components (and, at
voltage-controlled buses, by at most one rounding of |V|), so a Newton run from either start matches
iescore.electric.newton_pf from the same start to round-off.  Bus classification is iescore's bus_types (MATPOWER
bustypes: a PV/REF bus without an in-service generator is PQ; isolated buses keep their case voltage).
Q limits are not enforced (iescore's default, runpf pf.enforce_q_lims = 0).

Registered starts: an entry case['starts'][<id>] is a CanonicalState JSON document or a map {canonical name: value};
it is registered for this problem when it gives every unknown of the layout, skipped (meta['starts_skipped']) when
it gives none, and refused when it gives only some.
"""
from __future__ import annotations

from typing import Mapping, Optional

import numpy as np

from ._api import api
from .electric import (as_tables, bus_types, make_sbus, make_ybus, polar_jacobian, polar_mismatch,
                       start_voltage)

FAMILY = "electric_polar/1"
OPTION_KEYS = frozenset()
RESERVED_STARTS = ("flat", "case")


class ElectricPolar:
    """F/J of the polar power flow of one network (arrays as in the MATPOWER case format v2)."""

    def __init__(self, baseMVA: float, bus, gen, branch, bus_ids):
        self.baseMVA = float(baseMVA)
        self.bus, self.gen, self.branch = as_tables(bus, gen, branch)
        ids = [str(b) for b in bus_ids]
        if len(ids) != self.bus.shape[0] or len(set(ids)) != len(ids):
            raise ValueError(f"bus_ids: {len(ids)} ids (unique: {len(set(ids))}) for {self.bus.shape[0]} buses")
        self.bus_ids = tuple(ids)
        self.Ybus = make_ybus(self.baseMVA, self.bus, self.branch)[0]
        self.ref, self.pv, self.pq = bus_types(self.bus, self.gen)
        self.pvpq = np.r_[self.pv, self.pq]
        self.npvpq, self.npq = int(self.pvpq.size), int(self.pq.size)
        self.Sbus = make_sbus(self.baseMVA, self.bus, self.gen)
        self.V0 = {rule: start_voltage(self.bus, self.gen, self.ref, self.pv, rule) for rule in ("case", "flat")}
        V = self.V0["case"]
        self.Va_fix = np.angle(V)
        self.Vm_fix = np.abs(V)
        for a in (self.Va_fix, self.Vm_fix):
            a.setflags(write=False)

    @classmethod
    def from_carrier(cls, el: Mapping) -> "ElectricPolar":
        for k in ("baseMVA", "bus", "gen", "branch", "bus_ids"):
            if k not in el:
                raise ValueError(f"carriers.electric has no {k!r}")
        return cls(el["baseMVA"], el["bus"], el["gen"], el["branch"], el["bus_ids"])

    # ------------------------------------------------------------------ layouts
    def layout(self):
        ids = self.bus_ids
        return api.Layout([
            api.Block("Va", self.npvpq, "rad", tuple(f"electric.Va[{ids[i]}]" for i in self.pvpq)),
            api.Block("Vm", self.npq, "pu", tuple(f"electric.Vm[{ids[i]}]" for i in self.pq))])

    def eq_layout(self):
        ids = self.bus_ids
        return api.Layout([
            api.Block("P", self.npvpq, "pu", tuple(f"P[{ids[i]}]" for i in self.pvpq)),
            api.Block("Q", self.npq, "pu", tuple(f"Q[{ids[i]}]" for i in self.pq))])

    # ------------------------------------------------------------------ state maps
    def parts(self, x):
        """(Va [rad], Vm [pu]) of every bus at the unknown vector x (fixed parts from the 'case' start)."""
        x = np.asarray(x, dtype=float).reshape(-1)
        Va, Vm = self.Va_fix.copy(), self.Vm_fix.copy()
        Va[self.pvpq] = x[:self.npvpq]
        Vm[self.pq] = x[self.npvpq:self.npvpq + self.npq]
        return Va, Vm

    def voltage(self, x) -> np.ndarray:
        Va, Vm = self.parts(x)
        return Vm * np.exp(1j * Va)

    def x_of_voltage(self, V) -> np.ndarray:
        V = np.asarray(V, dtype=complex)
        return np.r_[np.angle(V)[self.pvpq], np.abs(V)[self.pq]]

    def to_canonical(self, x):
        Va, Vm = self.parts(x)
        return api.CanonicalState.electric_state(self.bus_ids, Vm, Va)

    # ------------------------------------------------------------------ equations
    def residual(self, x) -> np.ndarray:
        return polar_mismatch(self.Ybus, self.Sbus, self.voltage(x), self.pvpq, self.pq)

    def jacobian(self, x):
        return polar_jacobian(self.Ybus, self.voltage(x), self.pvpq, self.pq)

    def meta(self) -> dict:
        ids = self.bus_ids
        return {"family": FAMILY, "n_bus": len(ids), "baseMVA": self.baseMVA,
                "ref": [ids[i] for i in self.ref], "pv": [ids[i] for i in self.pv], "pq": [ids[i] for i in self.pq],
                "fixed": {"Va_rad": {ids[i]: float(self.Va_fix[i]) for i in self.ref},
                          "Vm_pu": {ids[i]: float(self.Vm_fix[i]) for i in np.r_[self.ref, self.pv]}},
                "rows": "F = [Re(V conj(Ybus V) - Sbus)[pv, pq], Im(...)[pq]] p.u. (iescore newton_pf)",
                "ported_from": ["iescore.electric.make_ybus", "iescore.electric.make_sbus",
                                "iescore.electric.dsbus_dv", "iescore.electric.bus_types",
                                "iescore.electric.newton_pf (mismatch, Jacobian)",
                                "iescore.electric.solve_power_flow (start voltage)"]}


# ====================================================================================================== starts
def _start_values(spec: Mapping) -> dict:
    """{canonical name: value} of a registered start (CanonicalState JSON or a flat name map)."""
    carriers = ("electric", "heat", "cold", "gas")
    if any(isinstance(spec.get(c), Mapping) and "values" in spec.get(c) for c in carriers) or \
            isinstance(spec.get("coupling"), Mapping):
        st = api.CanonicalState.from_json(spec)
        return {nm: st.get(nm) for nm in st.names()}
    return {str(k): v for k, v in spec.items() if api.parse_canonical_name(str(k)) is not None}


def registered_starts(case: Mapping, layout) -> tuple:
    """({start id: x}, {start id: reason skipped}) of case['starts'] for `layout` (see the module docstring)."""
    out, skipped = {}, {}
    for sid, spec in sorted((case.get("starts") or {}).items()):
        if not isinstance(spec, Mapping):
            skipped[sid] = "not a mapping"
            continue
        vals = _start_values(spec)
        have = [nm for nm in layout.names if nm in vals]
        if not have:
            skipped[sid] = "gives no unknown of this problem"
            continue
        missing = [nm for nm in layout.names if nm not in vals]
        if missing:
            raise ValueError(f"start {sid!r} gives {len(have)} of the {layout.n} unknowns; missing e.g. {missing[:5]}")
        x = np.array([float(vals[nm]) for nm in layout.names], dtype=float)
        if not np.all(np.isfinite(x)):
            raise ValueError(f"start {sid!r} has non-finite values")
        if sid in RESERVED_STARTS:
            raise ValueError(f"start id {sid!r} is reserved")
        out[str(sid)] = x
    return out, skipped


# ====================================================================================================== factory
def build_with_equations(case: Mapping, options: Optional[Mapping] = None, *, family: str = FAMILY) -> tuple:
    """(Problem, ElectricPolar) of an ai4r-s9-case/1 document; the equations object is for trusted code only (it is
    not reachable from the Problem a candidate receives).  F and J are evaluated once (warm-up before any import
    guard is installed)."""
    options = dict(options or {})
    bad = sorted(set(options) - OPTION_KEYS)
    if bad:
        raise ValueError(f"{family}: unknown options {bad}")
    carriers = case.get("carriers") or {}
    if "electric" not in carriers:
        raise ValueError(f"{family}: case {case.get('case_id')!r} has no electric carrier")
    eq = ElectricPolar.from_carrier(carriers["electric"])
    layout, eq_blocks = eq.layout(), eq.eq_layout()
    starts = {rule: eq.x_of_voltage(eq.V0[rule]) for rule in RESERVED_STARTS}
    reg, skipped = registered_starts(case, layout)
    starts.update(reg)
    x = starts["case"]
    F0, J0 = eq.residual(x), eq.jacobian(x)
    if F0.shape != (eq_blocks.n,) or J0.shape != (eq_blocks.n, layout.n):
        raise RuntimeError(f"{family}: inconsistent sizes F {F0.shape}, J {J0.shape}")
    eq.to_canonical(x)
    meta = eq.meta()
    meta.update(case_id=case.get("case_id"), starts=sorted(starts), starts_skipped=skipped)
    prob = api.Problem(f"{family}:{case.get('case_id')}", layout, eq_blocks, eq.residual, eq.jacobian,
                       starts=starts, to_canonical=eq.to_canonical, meta=meta)
    return prob, eq


def build_problem(case: Mapping, options: Optional[Mapping] = None, *, family: str = FAMILY):
    """The trusted electric_polar/1 Problem of an ai4r-s9-case/1 document."""
    return build_with_equations(case, options, family=family)[0]
