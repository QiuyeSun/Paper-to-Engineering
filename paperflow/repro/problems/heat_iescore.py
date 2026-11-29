"""heat_iescore/1: the heat (or cold) network equations of iescore as a trusted method-API Problem (parent side).

    prob = build_problem(case_doc, {"carrier": "heat"})      # or "cold"
    prob.residual(x)   == iescore.thermal.residual_vector(net, x, StateLayout.of(net))   (the canonical F, exactly)
    prob.jacobian(x)   the analytic Jacobian of the RQ-A M3 Equations (iescore/iescore/solvers/rqa_m3_unified.py,
                       loaded hash-verified through iescore.solvers.load('unified'))
    prob.x0("case")    M3's own initial state (linear resistive flows at m_init, Ts = Ts_set, Tr = To)
    prob.to_canonical(x) -> CanonicalState(heat: m, Ts, Tr, p of every node / pipe; NaN / 0 where pruned)

Unknowns are iescore's StateLayout on the active (MH1-pruned) network: x = [m on active pipes (kg/s), p on active
non-slack nodes (Pa, relative to the slack), Ts on active nodes (degC), Tr on active nodes (degC)], named
'<carrier>.m[<pipe id>]', '<carrier>.p[<node id>]', '<carrier>.Ts[<node id>]', '<carrier>.Tr[<node id>]'.  Rows are
residual_vector's [continuity (kg/s, active non-slack nodes), law (Pa, active pipes), supply (K), return (K)]; M3's
unknown and row order is the same (checked at construction).

F is the canonical residual on purpose: M3's own F agrees with it only to round-off (|dF| ~ 1e-15 kg/s and 1e-14 K
on toy_3carrier [R-ENGINE probe_heat_FJ.json]), and at a flow-stagnant node the canonical vector has no equation
(0) where M3 pins Ts = Ts_set; option residual='m3' selects M3's own F (consistent with its J everywhere).

Scope (M3's own guards, iescore/iescore/solvers/__init__.py): slack_mode 'pin' and scalar temperatures; a
Reynolds-dependent friction law is refused (the case must carry frozen K per pipe, friction 'fixed_K', as the
Liu ledger does).  Registered starts: as electric_polar (CanonicalState JSON or a canonical-name map in case.starts).
"""
from __future__ import annotations

import warnings
from typing import Mapping, Optional

import numpy as np

from ._iescore import ensure_iescore
from .ports_np._api import api
from .ports_np.electric_polar import registered_starts

ensure_iescore()

import iescore.solvers as _optional  # noqa: E402
from iescore import thermal as T  # noqa: E402

from . import netdoc  # noqa: E402

FAMILY = "heat_iescore/1"
OPTION_KEYS = frozenset({"carrier", "residual"})
_M3: dict = {}


def m3_module():
    """The RQ-A M3 module, executed from its sha256-verified bytes (iescore.solvers.load; cached)."""
    if "mod" not in _M3:
        solver = _optional.load("unified")
        _M3.update(mod=solver.module, sha256=solver.sha256, source=solver.source)
    return _M3["mod"]


def m3_provenance() -> dict:
    m3_module()
    return {"sha256": _M3["sha256"], "source": _M3["source"],
            "pinned": _optional.OPTIONAL["unified"]["sha256"]}


class HeatEquations:
    """Canonical F and M3 J of one thermal network on iescore's StateLayout."""

    def __init__(self, net, carrier: str, node_ids, pipe_ids, residual: str = "canonical"):
        if carrier not in ("heat", "cold"):
            raise ValueError(f"carrier must be 'heat' or 'cold', not {carrier!r}")
        if residual not in ("canonical", "m3"):
            raise ValueError(f"residual must be 'canonical' or 'm3', not {residual!r}")
        if net.slack_mode != "pin":
            raise ValueError(f"{FAMILY}: M3's Jacobian supports only slack_mode 'pin', not {net.slack_mode!r}")
        if net.flow_dependent_friction:
            raise ValueError(f"{FAMILY}: friction {net.friction!r} depends on the flows; the case must carry frozen "
                             "K per pipe (friction 'fixed_K')")
        for name in ("Ts_set", "To", "Ta"):
            if np.ndim(getattr(net, name)) != 0:
                raise ValueError(f"{FAMILY}: {name} must be a scalar")
        self.net = net
        self.carrier = carrier
        self.residual_kind = residual
        self.node_ids = tuple(str(i) for i in node_ids)
        self.pipe_ids = tuple(str(k) for k in pipe_ids)
        if len(self.node_ids) != net.n or len(self.pipe_ids) != net.m:
            raise ValueError(f"{FAMILY}: {len(self.node_ids)} node ids / {len(self.pipe_ids)} pipe ids for a net with "
                             f"{net.n} nodes / {net.m} pipes")
        self.lay = T.StateLayout.of(net)
        self.eq = m3_module().Equations(net)
        lay, eq = self.lay, self.eq
        if not (np.array_equal(eq.nodes, lay.nodes) and np.array_equal(eq.pipes, lay.pipes)
                and np.array_equal(eq.nodes[eq.ns], lay.p_nodes) and eq.size == lay.size):
            raise RuntimeError(f"{FAMILY}: M3 Equations and iescore StateLayout disagree on the unknown order")

    # ------------------------------------------------------------------ layouts
    def layout(self):
        c, lay, nid, pid = self.carrier, self.lay, self.node_ids, self.pipe_ids
        return api.Layout([
            api.Block("m", lay.pipes.size, "kg/s", tuple(f"{c}.m[{pid[k]}]" for k in lay.pipes)),
            api.Block("p", lay.p_nodes.size, "Pa", tuple(f"{c}.p[{nid[i]}]" for i in lay.p_nodes)),
            api.Block("Ts", lay.nodes.size, "degC", tuple(f"{c}.Ts[{nid[i]}]" for i in lay.nodes)),
            api.Block("Tr", lay.nodes.size, "degC", tuple(f"{c}.Tr[{nid[i]}]" for i in lay.nodes))])

    def eq_layout(self):
        lay, nid, pid = self.lay, self.node_ids, self.pipe_ids
        return api.Layout([
            api.Block("continuity", lay.p_nodes.size, "kg/s", tuple(f"continuity[{nid[i]}]" for i in lay.p_nodes)),
            api.Block("law", lay.pipes.size, "Pa", tuple(f"law[{pid[k]}]" for k in lay.pipes)),
            api.Block("supply", lay.nodes.size, "K", tuple(f"supply[{nid[i]}]" for i in lay.nodes)),
            api.Block("return", lay.nodes.size, "K", tuple(f"return[{nid[i]}]" for i in lay.nodes))])

    # ------------------------------------------------------------------ equations
    def residual(self, x) -> np.ndarray:
        x = np.asarray(x, dtype=float).reshape(-1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with np.errstate(all="ignore"):
                if self.residual_kind == "m3":
                    return np.asarray(self.eq.evaluate(x, jac=False), dtype=float)
                return T.residual_vector(self.net, x, self.lay)

    def residual_m3(self, x) -> np.ndarray:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with np.errstate(all="ignore"):
                return np.asarray(self.eq.evaluate(np.asarray(x, dtype=float).reshape(-1), jac=False), dtype=float)

    def jacobian(self, x):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with np.errstate(all="ignore"):
                return self.eq.evaluate(np.asarray(x, dtype=float).reshape(-1))[1]

    # ------------------------------------------------------------------ state maps
    def full_arrays(self, x) -> tuple:
        """Full-size (m, p, Ts, Tr) of x (iescore StateLayout.unpack: pruned m = 0, pruned p/Ts/Tr NaN)."""
        return self.lay.unpack(np.asarray(x, dtype=float).reshape(-1), self.net)

    def to_canonical(self, x):
        m, p, Ts, Tr = self.full_arrays(x)
        cs = api.CanonicalState.thermal(self.carrier, self.node_ids, self.pipe_ids, m, Ts, Tr, p)
        return api.CanonicalState(**{self.carrier: cs})

    def from_arrays(self, m, p, Ts, Tr) -> np.ndarray:
        return self.lay.pack(m, p, Ts, Tr)

    def initial(self) -> np.ndarray:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with np.errstate(all="ignore"):
                return np.asarray(self.eq.initial(T.ThermalOptions(), None), dtype=float)

    def meta(self) -> dict:
        net, lay, nid, pid = self.net, self.lay, self.node_ids, self.pipe_ids
        return {"family": FAMILY, "carrier": self.carrier, "residual": self.residual_kind,
                "jacobian": "RQ-A M3 Equations.evaluate (analytic)", "m3": m3_provenance(),
                "slack": nid[int(net.slack)], "n_active_nodes": int(lay.nodes.size),
                "n_active_pipes": int(lay.pipes.size),
                "pruned_nodes": [nid[i] for i in np.flatnonzero(~lay.node_active)],
                "pruned_pipes": [pid[k] for k in np.flatnonzero(~lay.pipe_active)],
                "friction": net.friction, "mass_factor": float(net.mass_factor), "load_return": net.load_return,
                "rows": "iescore.thermal.residual_vector (continuity kg/s, law Pa, supply K, return K)"}


def build_with_equations(case: Mapping, options: Optional[Mapping] = None) -> tuple:
    """(Problem, HeatEquations) of an ai4r-s9-case/1 document; the equations object is for trusted code only."""
    options = dict(options or {})
    bad = sorted(set(options) - OPTION_KEYS)
    if bad:
        raise ValueError(f"{FAMILY}: unknown options {bad}")
    carrier = options.get("carrier", "heat")
    carriers = case.get("carriers") or {}
    if carrier not in carriers:
        raise ValueError(f"{FAMILY}: case {case.get('case_id')!r} has no {carrier!r} carrier")
    doc = carriers[carrier]
    net = netdoc.thermal_net(doc, carrier)
    eq = HeatEquations(net, carrier, netdoc.node_ids_of(doc), netdoc.pipe_ids_of(doc),
                       residual=options.get("residual", "canonical"))
    layout, eq_blocks = eq.layout(), eq.eq_layout()
    starts = {"case": eq.initial()}
    reg, skipped = registered_starts(case, layout)
    if "case" in reg:
        raise ValueError("start id 'case' is reserved")
    starts.update(reg)
    x = starts["case"]
    eq.residual(x)                                    # warm-up before any import guard is installed
    eq.residual_m3(x)
    eq.jacobian(x)
    eq.to_canonical(x)
    meta = eq.meta()
    meta.update(case_id=case.get("case_id"), starts=sorted(starts), starts_skipped=skipped)
    prob = api.Problem(f"{FAMILY}:{case.get('case_id')}:{carrier}", layout, eq_blocks, eq.residual, eq.jacobian,
                       starts=starts, to_canonical=eq.to_canonical, meta=meta)
    return prob, eq


def build_problem(case: Mapping, options: Optional[Mapping] = None):
    return build_with_equations(case, options)[0]


__all__ = ["FAMILY", "HeatEquations", "build_problem", "build_with_equations", "m3_module", "m3_provenance"]
