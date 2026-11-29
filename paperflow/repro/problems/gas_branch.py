"""gas_branch/1: trusted gas network F/J (WP2 phase 2; not implemented yet).

Planned (S9 design, interfaces 'Trusted problems'): a new assembler over iescore GasNet.incidence / law_flow_term
(iescore/iescore/gas.py: g and dg/df of the GB 50028 law; iescore's _residual is private and solve_gas has no result
assembler), unknowns f on pipes (m3/h) and p at non-slack nodes (kPa), with a GasResult builder for the T tier.
Acceptance when it lands: the gas_branch residual at the solve_gas root is within the gates_v1 T2 thresholds.
Until then build_problem raises NotImplementedError, so no job, policy or test can silently use a gas problem.
"""
from __future__ import annotations

from typing import Mapping, Optional

FAMILY = "gas_branch/1"
PHASE = 2


def build_problem(case: Mapping, options: Optional[Mapping] = None):
    raise NotImplementedError(f"{FAMILY} is WP2 phase {PHASE} (trusted gas assembler over GasNet.incidence / "
                              "law_flow_term); it is not implemented in week 1")


__all__ = ["FAMILY", "PHASE", "build_problem"]
