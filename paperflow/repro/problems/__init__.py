"""Trusted problems of S9 (WP2): the harness-owned F/J and carrier solves candidate components are run against.

The job driver's factory contract (kit/driver.py, setup phase, before the import guard):

    build(family, case, options) -> api.Problem
    carrier_solve(carrier, case, options) -> api.CarrierSolve

Families (case = an ai4r-s9-case/1 document; carrier documents as in netdoc.py):
    electric_polar/1   polar AC power flow, a numpy port of iescore make_ybus / make_sbus / dsbus_dv / bus_types and
                       newton_pf's mismatch and Jacobian (bitwise equal); in ports_np/, which is also staged into
                       kits as `ai4r_problems` (sandbox dev_check, evaluation children); options: none
    heat_iescore/1     heat or cold network: F = iescore.thermal.residual_vector exactly, J = the RQ-A M3 analytic
                       Jacobian (hash-verified M3 module); parent side only (needs iescore);
                       options {"carrier": "heat"|"cold", "residual": "canonical"|"m3"}
    gas_branch/1       phase 2: NotImplementedError
    coupled_ies134/1   phase 3: NotImplementedError
Carrier solves (parent side, carriers.py): 'heat' / 'cold' by iescore M2 at iescore_M2_tight, 'electric' by iescore
solve_power_flow at iescore_electric_tight_floor with the zero-iteration rebuild; options {"setting", "slack_power",
"family"}.  The job driver always passes the job's carrier family as options['family'] and a family other than
carriers.CARRIER_FAMILIES[carrier] is refused (ValueError: a harness setup error of the job).
CanonicalState maps (state_maps.py): iescore results <-> canonical states, zero-iteration electric rebuild,
assemble_result thermal rebuild, spanning-tree pressures, trusted residual rows.

The iescore-dependent modules are imported on first use (inside build / carrier_solve, i.e. in the driver's setup
phase), so `import paperflow.repro.problems` works without iescore and the ports stay usable on their own.
"""
from __future__ import annotations

from typing import Mapping, Optional

from . import ports_np

PROBLEMS_VERSION = "ai4r-s9-problems/1"
FAMILIES = {
    "electric_polar/1": "numpy port (sandbox and parent)",
    "heat_iescore/1": "parent side (iescore residual_vector + M3 Jacobian)",
    "gas_branch/1": "phase 2 (not implemented)",
    "coupled_ies134/1": "phase 3 (not implemented)",
}
CARRIERS = ("heat", "cold", "electric")


def build(family: str, case: Mapping, options: Optional[Mapping] = None):
    """The trusted Problem of `family` on an ai4r-s9-case/1 document (warmed up at construction)."""
    if family == ports_np.electric_polar.FAMILY:
        return ports_np.build(family, case, options)
    if family == "heat_iescore/1":
        from . import heat_iescore
        return heat_iescore.build_problem(case, options)
    if family == "gas_branch/1":
        from . import gas_branch
        return gas_branch.build_problem(case, options)
    if family == "coupled_ies134/1":
        from . import coupled_ies134
        return coupled_ies134.build_problem(case, options)
    raise KeyError(f"unknown problem family {family!r}; families: {sorted(FAMILIES)}")


def carrier_solve(carrier: str, case: Mapping, options: Optional[Mapping] = None):
    """api.CarrierSolve over the trusted iescore solve of `carrier` (warmed up at construction)."""
    from . import carriers
    return carriers.carrier_solve(carrier, case, options)


__all__ = ["PROBLEMS_VERSION", "FAMILIES", "CARRIERS", "build", "carrier_solve", "ports_np"]
