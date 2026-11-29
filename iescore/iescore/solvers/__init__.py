"""Optional heat/cold network solvers: registered by name on first use, never at import.

``OPTIONAL`` maps a solver name to a module file of this directory, its pinned sha256 and its factory:

  'unified'  ``rqa_m3_unified.py``, a BYTE-IDENTICAL copy of ``methods/rqa_m3/unified_newton.py`` (RQ-A M3, the
             simultaneous signed-flow/pressure/temperature Newton of study rqa_20261026b, decision ADOPT_CANDIDATE;
             sha256 ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3, the value recorded in
             methods/rqa_m3/README.md).  The copy lets an installed iescore (wheel, Windows) use M3 without a
             repository checkout.  M2 ('decoupled') stays the default and the reference.

:func:`iescore.thermal.solve_thermal` calls :func:`load` the first time an optional name is requested
(``solve_thermal(..., solver='unified')``, ``SolveOptions(thermal_solver='unified')``, CLI
``--thermal-solver unified``, also inside spawned sweep workers) and registers the result; until then
``THERMAL_SOLVERS`` holds only 'decoupled'.

:func:`load` reads the file bytes once, checks their sha256 against the pinned value (RuntimeError on a
mismatch: an edited copy is never run), compiles and executes exactly those verified bytes in a fresh module
(no second read of the file), calls the factory, checks the solver name and the HeatFlowSolver protocol, and
returns the solver wrapped in :class:`GuardedSolver`.  The wrapper refuses networks the solver cannot represent
with ValueError before delegating, and carries the provenance (``sha256``, ``source``) that the results record.

Guards of 'unified' (the frozen M3 reads ``net.K()`` once, pins the slack supply temperature at Ts_set and uses
scalar Ts_set, To and Ta in its withdrawals, mixing and pins):
  * ``slack_mode='mix'``                         -> ValueError (M3 implements only the 'pin' convention);
  * non-scalar ``Ts_set``, ``To`` or ``Ta``      -> ValueError (per-node / per-pipe temperature fields);
  * a Reynolds-dependent friction law            -> ValueError when handed to ``solve`` directly; through
                                                    ``solve_thermal`` the outer Picard loop gives M3 fixed-K
                                                    networks, which it supports.
"""
from __future__ import annotations

import hashlib
import types
from pathlib import Path
from typing import Optional

_HERE = Path(__file__).resolve().parent

OPTIONAL = {
    "unified": {
        "file": "rqa_m3_unified.py",
        "sha256": "ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3",
        "factory": "make_solver",
        "origin": "byte-identical copy of methods/rqa_m3/unified_newton.py (RQ-A M3, rqa_20261026b, ADOPT_CANDIDATE)",
    },
}


def _check_unified(net) -> None:
    import numpy as np
    if net.slack_mode != "pin":
        raise ValueError(f"thermal solver 'unified' (RQ-A M3) supports only slack_mode='pin', not {net.slack_mode!r}; "
                         "use the 'decoupled' solver")
    for name in ("Ts_set", "To", "Ta"):
        if np.ndim(getattr(net, name)) != 0:
            raise ValueError(f"thermal solver 'unified' (RQ-A M3) needs a scalar {name}; per-node/per-pipe values are "
                             "not supported")
    if net.flow_dependent_friction:
        raise ValueError(f"thermal solver 'unified' got the flow-dependent friction law {net.friction!r} directly; "
                         "solve with iescore.thermal.solve_thermal, whose Picard loop hands it fixed-K networks")


_GUARDS = {"unified": _check_unified}


class GuardedSolver:
    """A loaded optional solver behind its network guard (see the module docstring)."""

    def __init__(self, name: str, inner, sha256: str, source: str, origin: str):
        self.name = name
        self.inner = inner
        self.sha256 = sha256
        self.source = source
        self.origin = origin

    def solve(self, net, opts, warm: Optional[dict] = None):
        _GUARDS.get(self.name, lambda _n: None)(net)
        return self.inner.solve(net, opts, warm)

    def provenance(self) -> dict:
        return {"name": self.name, "sha256": self.sha256, "source": self.source, "origin": self.origin}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def available() -> dict:
    """Per optional solver: file present, sha256 as pinned, already registered (no code is executed)."""
    from ..thermal import THERMAL_SOLVERS
    out = {}
    for name, spec in OPTIONAL.items():
        p = _HERE / spec["file"]
        present = p.is_file()
        out[name] = {"source": f"iescore/solvers/{spec['file']}", "sha256": spec["sha256"], "present": present,
                     "sha256_ok": bool(present and _sha(p.read_bytes()) == spec["sha256"]),
                     "registered": name in THERMAL_SOLVERS, "origin": spec["origin"]}
    return out


def load(name: str) -> GuardedSolver:
    """Verify, execute and instantiate the optional solver ``name`` (not registered here; see the module docstring)."""
    from ..thermal import HeatFlowSolver
    if name not in OPTIONAL:
        raise KeyError(f"no optional thermal solver {name!r}; available: {sorted(OPTIONAL)}")
    spec = OPTIONAL[name]
    path = _HERE / spec["file"]
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"optional thermal solver {name!r}: cannot read {path.name} ({exc})") from None
    digest = _sha(data)
    if digest != spec["sha256"]:
        raise RuntimeError(f"optional thermal solver {name!r}: {path.name} has sha256 {digest}, expected the pinned "
                           f"{spec['sha256']} ({spec['origin']}); refusing to run a modified copy")
    mod = types.ModuleType(f"{__name__}.{path.stem}")
    mod.__file__ = str(path)
    exec(compile(data, str(path), "exec"), mod.__dict__)        # exactly the verified bytes
    solver = getattr(mod, spec["factory"])()
    if getattr(solver, "name", None) != name or not isinstance(solver, HeatFlowSolver):
        raise RuntimeError(f"optional thermal solver {name!r}: factory {spec['factory']} returned "
                           f"{type(solver).__name__} named {getattr(solver, 'name', None)!r}")
    wrapped = GuardedSolver(name, solver, digest, f"iescore/solvers/{spec['file']}", spec["origin"])
    wrapped.module = mod
    return wrapped
