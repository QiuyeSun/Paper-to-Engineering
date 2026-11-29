"""Model profiles.

``legacy``     the equations the legacy Demo actually solves (needed to reproduce its results):
               gas Re = rho v d / nu (DI-20) and the 300 kPa slack used directly in the P^2 law (DI-21);
               heat/cold exponent with the 0.278 t/h -> kg/s factor (DI-23); Tr = To fixed at load nodes.
``corrected``  the same network model with the legacy slips removed: Re = v d / nu, absolute pressure
               (gauge + 101.325 kPa) in the P^2 law, exact 1/3.6, load outlet water mixed into the return
               network.

Fixes that never change a legacy result (they act only where the Demo is wrong) are applied in BOTH
profiles: device injections at the nodes named in the device tables (DI-12/13), GB gas in the gas solve
(DI-13), net-source nodes hold the supply temperature (DI-14), zero-injection sources and dead ends solved
by MH1 instead of the 0.114 MW / zeroing hacks (DI-15/16), consistent flow reversal (DI-17), enthalpy-exact
slack power next to the sign-restored nodal formula (DI-11, HF8), physical pipe losses next to the legacy
loss formulas (DI-09/10), per-bus generator attribution (DI-07/08), convergence flags (DI-18).

Profile requirements: a case may state the profile conventions its answers depend on
(``case.meta['profile_requirements']``, the iescore-case v2 block ``meta.profile_requirements``; see
:func:`requirement_problems`).  :func:`iescore.system.solve_system` refuses a profile that contradicts them
(:class:`ProfileRequirementError`, a ValueError) unless ``SolveOptions.profile_requirements='flag'``, and
:func:`iescore.jsoncase_v2.compare_expected` records the profile and any conflict.  Cases without the block
(every IES134 case, version-1 files) are unaffected.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from typing import Optional

from .thermal import LEGACY_MASS_FACTOR


@dataclass(frozen=True)
class Profile:
    name: str
    gas_re: str                    # 'legacy' | 'kinematic'
    gas_pressure: str              # 'gauge_as_absolute' | 'absolute'
    gas_friction: str = "altshul"  # 'altshul' | 'weymouth'
    thermal_mass_factor: float = 1.0
    load_return: str = "fixed"     # 'fixed' | 'mix'
    sink_slack_Tr: Optional[float] = None   # None: the load outlet temperature To
    P_atm: float = 101.325

    def to_dict(self) -> dict:
        return asdict(self)

    def with_(self, **kw) -> "Profile":
        return replace(self, **kw)


PROFILES = {
    "legacy": Profile(name="legacy", gas_re="legacy", gas_pressure="gauge_as_absolute",
                      thermal_mass_factor=LEGACY_MASS_FACTOR, load_return="fixed"),
    "corrected": Profile(name="corrected", gas_re="kinematic", gas_pressure="absolute",
                         thermal_mass_factor=1.0, load_return="mix"),
}


def get_profile(name_or_profile) -> Profile:
    if isinstance(name_or_profile, Profile):
        return name_or_profile
    try:
        return PROFILES[str(name_or_profile)]
    except KeyError:
        raise KeyError(f"unknown profile {name_or_profile!r}; choose from {sorted(PROFILES)}") from None


# ----------------------------------------------------------------------------------- profile requirements of a case
class ProfileRequirementError(ValueError):
    """The solve-time profile contradicts the conventions a case declares in ``meta['profile_requirements']``."""


ANY = "any"     # explicit 'the answers do not depend on this convention' (nothing is left implicit)
# requirement key -> (Profile field, kind, allowed values); 'num' = finite number, compared with rel. tol. REQ_RTOL
REQUIREMENTS = {
    "thermal_mass_factor": ("thermal_mass_factor", "num", None),
    "load_return": ("load_return", "enum", ("fixed", "mix")),
    "sink_slack_Tr_C": ("sink_slack_Tr", "num_or_null", None),
    "gas_re_convention": ("gas_re", "enum", ("legacy", "kinematic")),
    "gas_pressure_basis": ("gas_pressure", "enum", ("gauge_as_absolute", "absolute")),
    "gas_friction": ("gas_friction", "enum", ("altshul", "weymouth")),
    "P_atm_kPa": ("P_atm", "num", None),
}
THERMAL_REQUIREMENTS = ("thermal_mass_factor", "load_return", "sink_slack_Tr_C")
GAS_REQUIREMENTS = ("gas_re_convention", "gas_pressure_basis", "gas_friction")
REQ_RTOL = 1e-12


def requirement_problems(req, path: str = "meta.profile_requirements") -> list:
    """Format problems of a profile-requirements block (empty list = valid).

    The block maps the conventions that iescore takes from the solve-time :class:`Profile` (not from the case) to
    the values a case's answers were computed with:

      thermal_mass_factor  number > 0: the factor c of the temperature drop exp(-U pi D L / (cp |m| c)) of heat and
                           cold pipes; 1.0 exact, 3.6 * 0.278 = 1.0008 the legacy t/h -> kg/s factor (DI-23)
      load_return          'fixed' (Tr = To at load nodes) | 'mix' (load outlet water mixed into the return)
      sink_slack_Tr_C      return temperature of a heat/cold slack without return inflow, deg C; null = the
                           network's To
      gas_re_convention    'legacy' (Re = rho v d / nu) | 'kinematic' (Re = v d / nu)
      gas_pressure_basis   'gauge_as_absolute' (the slack value used directly in the P^2 law) | 'absolute'
      gas_friction         'altshul' | 'weymouth'
      P_atm_kPa            number > 0: atmospheric pressure added to gauge pressures (gas_pressure_basis
                           'absolute')

    Every key is optional; the value 'any' states explicitly that the answers do not depend on that convention
    (e.g. load_return 'any' for a network whose loads are all leaves).  Numbers are compared with a relative
    tolerance of 1e-12 (so 1.0008 matches 3.6 * 0.278)."""
    if not isinstance(req, dict):
        return [f"{path}: expected an object, got {type(req).__name__}"]
    out = []
    for k, v in req.items():
        if k not in REQUIREMENTS:
            out.append(f"{path}.{k}: unknown key (known: {sorted(REQUIREMENTS)})")
            continue
        _field, kind, allowed = REQUIREMENTS[k]
        if isinstance(v, str) and v == ANY:
            continue
        if kind == "enum":
            if v not in allowed:
                out.append(f"{path}.{k}: must be one of {allowed} or {ANY!r}, got {v!r}")
        elif kind == "num_or_null" and v is None:
            continue
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                or (k != "sink_slack_Tr_C" and not v > 0):
            out.append(f"{path}.{k}: must be a finite number{'' if k == 'sink_slack_Tr_C' else ' > 0'}"
                       f"{', null' if kind == 'num_or_null' else ''} or {ANY!r}, got {v!r}")
    return out


def _num_eq(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) <= REQ_RTOL * max(1.0, abs(float(b)))


def profile_conflicts(req, prof: Profile, thermal_nets=()) -> list:
    """Conflicts between a profile-requirements block (:func:`requirement_problems`) and ``prof`` (empty list = the
    profile satisfies every stated requirement).  ``thermal_nets`` [(name, ThermalNet), ...] resolve a null
    ``sink_slack_Tr_C`` / a profile ``sink_slack_Tr`` of None to the network's To.  An invalid block raises
    :class:`ProfileRequirementError`."""
    if not req:
        return []
    probs = requirement_problems(req)
    if probs:
        raise ProfileRequirementError("invalid profile requirements: " + "; ".join(probs))
    out = []
    for k, want in req.items():
        if isinstance(want, str) and want == ANY:
            continue
        fld, kind, _allowed = REQUIREMENTS[k]
        have = getattr(prof, fld)
        if k == "sink_slack_Tr_C":
            for name, net in thermal_nets or ():
                if net is None:
                    continue
                w = net.To if want is None else want
                h = net.To if have is None else have
                if not _num_eq(h, w):
                    out.append(f"{k}: the case requires {w!r} degC for {name} "
                               f"({'To' if want is None else 'given'}), profile {prof.name!r} gives {h!r}"
                               f"{' (To)' if have is None else ''}")
            if not thermal_nets and not ((want is None and have is None) or
                                         (want is not None and have is not None and _num_eq(have, want))):
                out.append(f"{k}: the case requires {want!r}, profile {prof.name!r} gives {have!r}")
        elif kind == "enum":
            if have != want:
                out.append(f"{k}: the case requires {want!r}, profile {prof.name!r} gives {have!r}")
        elif not _num_eq(have, want):
            out.append(f"{k}: the case requires {want!r}, profile {prof.name!r} gives {have!r}")
    return out
