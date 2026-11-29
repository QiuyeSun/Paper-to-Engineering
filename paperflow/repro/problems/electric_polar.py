"""electric_polar/1 on the parent side: the numpy port (ports_np/electric_polar.py) plus iescore references.

    from paperflow.repro.problems.electric_polar import build_problem, build_with_equations, reference
    prob = build_problem(case_doc)                    # the same Problem the staged ports build in a sandbox
    res, state = reference(case_doc, start="flat")    # iescore solve_power_flow at iescore_electric_tight

The port itself never imports iescore (it is shipped into kits); this module adds the iescore side used by trusted
references, the T tier and the tests.
"""
from __future__ import annotations

from typing import Mapping

from .ports_np.electric_polar import (FAMILY, OPTION_KEYS, ElectricPolar, build_problem,  # noqa: F401
                                      build_with_equations, registered_starts)


def reference(case: Mapping, *, start: str = "case", tol: float = 1e-12, max_it: int = 30) -> tuple:
    """(ElectricResult, CanonicalState) of iescore's own Newton (solve_power_flow, no Q limits) on the case's
    electric carrier; tol 1e-12 is iescore_electric_tight."""
    from . import netdoc, state_maps
    from iescore import electric as E
    el = case["carriers"]["electric"]
    net = netdoc.electric_net(el)
    res = E.solve_power_flow(net, E.ElectricOptions(tol=float(tol), max_it=int(max_it), start=start))
    return res, state_maps.electric_state(el["bus_ids"], res)


__all__ = ["FAMILY", "OPTION_KEYS", "ElectricPolar", "build_problem", "build_with_equations", "registered_starts",
           "reference"]
