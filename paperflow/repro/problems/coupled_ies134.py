"""coupled_ies134/1: block-triangular composition of the IES134 carrier problems (WP2 phase 3; not implemented yet).

Planned (S9 design): the electric_polar, heat_iescore (heat and cold) and gas_branch problems of an IES134 case
composed with the device coupling rows of iescore.system (CCHP algebra, EB, P2G, ...) into one F/J, for the Huang 2023
LM transfer.  It needs gas_branch/1 (phase 2) first.  Until then build_problem raises NotImplementedError.
"""
from __future__ import annotations

from typing import Mapping, Optional

FAMILY = "coupled_ies134/1"
PHASE = 3


def build_problem(case: Mapping, options: Optional[Mapping] = None):
    raise NotImplementedError(f"{FAMILY} is WP2 phase {PHASE} (needs gas_branch/1 and the IES134 coupling rows); it is "
                              "not implemented in week 1")


__all__ = ["FAMILY", "PHASE", "build_problem"]
