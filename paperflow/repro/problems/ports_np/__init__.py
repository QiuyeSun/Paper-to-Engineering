"""Numpy ports of the trusted problems: the part of paperflow.repro.problems that runs without iescore.

Staged into a kit as the package `ai4r_problems` (kit.stage_kit(dest, extra_packages={'ai4r_problems':
paperflow/repro/problems/ports_np})), so that the job driver and dev_check in a sandbox or an evaluation dir build
trusted Problems where iescore is blocked.  The directory is flat (stage_kit copies *.py and *.json only) and every
import inside it is relative, plus numpy, scipy.sparse and the method API (`ai4r_method_api`, else
paperflow.repro.api).

    build(family, case, options) -> Problem              families served here: 'electric_polar/1'
    carrier_solve(carrier, case, options) -> CarrierSolve

The factory contract of the job driver (kit/driver.py) is build(family, case_dict, options) -> api.Problem and
carrier_solve(carrier, case_dict, options) -> api.CarrierSolve.  Trusted carrier solves (iescore M2 heat, iescore
tight electric) and the heat_iescore/1 problem need iescore and live in paperflow.repro.problems (parent side).  When
that package is importable (repository, or an evaluation child started with --trusted-root) the staged factory
delegates parent-only requests to it, so one staged kit serves every job; in a sandbox (no paperflow, iescore
blocked) a parent-only family raises KeyError and carrier_solve raises NotImplementedError, both naming the reason.
The delegation import happens in the driver's setup phase, before the import guard, and never sees candidate code
(the candidate tree is put on sys.path only after the factory has built everything).  Problems are warmed up at
construction (F and J evaluated once) because nothing may be imported after the guard is installed.
"""
from __future__ import annotations

from typing import Mapping, Optional

from . import electric, electric_polar  # noqa: F401
from ._api import api  # noqa: F401

PORTS_VERSION = "ai4r-s9-problems-ports/1"
FAMILIES = (electric_polar.FAMILY,)
PARENT_ONLY = ("heat_iescore/1", "gas_branch/1", "coupled_ies134/1")


def _full_factory():
    """paperflow.repro.problems when it is importable here (repository or --trusted-root), else None."""
    try:
        from paperflow.repro import problems as full
    except ImportError:
        return None
    return full


def build(family: str, case: Mapping, options: Optional[Mapping] = None):
    """The trusted Problem of `family` on an ai4r-s9-case/1 document."""
    if family == electric_polar.FAMILY:
        return electric_polar.build_problem(case, options)
    if family in PARENT_ONLY:
        full = _full_factory()
        if full is None:
            raise KeyError(f"problem family {family!r} is not available in the staged ports (parent side only: "
                           "paperflow.repro.problems with iescore)")
        return full.build(family, case, options)
    raise KeyError(f"unknown problem family {family!r}; ports provide {list(FAMILIES)}")


def carrier_solve(carrier: str, case: Mapping, options: Optional[Mapping] = None):
    """Trusted carrier solves need iescore: delegated to paperflow.repro.problems when importable."""
    full = _full_factory()
    if full is None:
        raise NotImplementedError(f"trusted carrier solve {carrier!r} needs iescore (parent side: "
                                  "paperflow.repro.problems); not available in the staged ports")
    return full.carrier_solve(carrier, case, options)


__all__ = ["PORTS_VERSION", "FAMILIES", "PARENT_ONLY", "build", "carrier_solve", "electric", "electric_polar", "api"]
