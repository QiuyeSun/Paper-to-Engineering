"""Darcy friction factors of the heat/cold pipe law (opt-in laws of :class:`iescore.thermal.ThermalNet`).

The default heat/cold law of iescore is the rough-pipe Altshul-Shifrinson limit lambda = 0.11 (k/D)^0.25
(``friction='shifrinson'``, no Reynolds dependence); it is evaluated in :meth:`ThermalNet.K` and does not use
this module.  The Reynolds-dependent laws here are selected with ``ThermalNet(friction='colebrook' |
'swamee_jain', nu=<kinematic viscosity, m2/s>)``; :func:`iescore.thermal.solve_thermal` resolves them with an
outer Picard loop on the pipe resistances K (see there).

Reynolds number (pipe flow m in kg/s, diameter D in m, density rho in kg/m3, kinematic viscosity nu in m2/s):
    Re = |v| D / nu = 4 |m| / (rho pi D nu)

Laminar / transition rule (ONE declared rule for every Re-dependent law; continuous in Re):
    Re <= RE_LAMINAR (2300)          f = 64 / Re                                       (Hagen-Poiseuille)
    Re >= RE_TURBULENT (4000)        f = f_turb(Re, k/D)                               (the selected law)
    2300 < Re < 4000                 f = 64/2300 + (Re - 2300) / 1700 * (f_turb(4000, k/D) - 64/2300)
                                     (linear interpolation of f in Re between the two end values)
    Re < RE_FLOOR (1.0)              Re is replaced by RE_FLOOR before the rule is applied, so that f and K
                                     stay finite as m -> 0 (a pipe with exactly zero flow gets f = 64).  Below
                                     Re = 1 the law is therefore K(Re = 1) m|m| instead of the laminar linear
                                     law; for water in district-heating pipes Re = 1 is a velocity of the order
                                     of 1e-6 m/s, where the pressure difference is negligible.

Turbulent laws:
    'colebrook'    Colebrook-White  1/sqrt(f) = -2 log10( (k/D)/3.7 + 2.51 / (Re sqrt(f)) ), solved for
                   x = 1/sqrt(f) by Newton's method from the Swamee-Jain value until the update is at the
                   round-off level (|dx| <= 4 eps |x|), i.e. to machine precision (typically 3-5 steps; the
                   residual of the implicit equation is then a few ulp).
    'swamee_jain'  Swamee & Jain (1976) explicit approximation  f = 0.25 / log10( (k/D)/3.7 + 5.74 / Re^0.9 )^2
                   (stated accuracy about 1-3 % against Colebrook for 5e3 <= Re <= 1e8, 1e-6 <= k/D <= 1e-2).

k is the absolute roughness (mm, like D_mm, so k/D is dimensionless).  All functions are vectorised.
"""
from __future__ import annotations

import numpy as np

RE_LAMINAR = 2300.0
RE_TURBULENT = 4000.0
RE_FLOOR = 1.0
FLOW_LAWS = ("colebrook", "swamee_jain")          # Reynolds-dependent laws (need nu; solved by the Picard loop)
LAWS = ("shifrinson",) + FLOW_LAWS + ("fixed_K",)
_LN10 = float(np.log(10.0))
_EPS = float(np.finfo(float).eps)


def reynolds(m, D_m, rho: float, nu: float) -> np.ndarray:
    """Re = 4 |m| / (rho pi D nu) for pipe flows m (kg/s), diameters D (m), rho (kg/m3), nu (m2/s)."""
    return 4.0 * np.abs(np.asarray(m, float)) / (rho * np.pi * np.asarray(D_m, float) * nu)


def swamee_jain(Re, rel) -> np.ndarray:
    """Swamee-Jain turbulent Darcy factor for Reynolds numbers ``Re`` and relative roughness ``rel`` = k/D."""
    Re, rel = np.broadcast_arrays(np.asarray(Re, float), np.asarray(rel, float))
    return 0.25 / np.log10(rel / 3.7 + 5.74 / Re ** 0.9) ** 2


def colebrook(Re, rel, max_iter: int = 60) -> np.ndarray:
    """Colebrook-White turbulent Darcy factor, solved to machine precision (see the module docstring).

    Newton on g(x) = x + 2 log10(a + b x) = 0 with x = 1/sqrt(f), a = rel/3.7, b = 2.51/Re; g is increasing and
    concave, so the iteration converges monotonically after at most one step.  Raises ``ArithmeticError`` if
    the update has not reached the round-off level after ``max_iter`` steps (never returns a silent value)."""
    Re, rel = np.broadcast_arrays(np.asarray(Re, float), np.asarray(rel, float))
    a = rel / 3.7
    b = 2.51 / Re
    x = 1.0 / np.sqrt(swamee_jain(Re, rel))
    done = np.zeros(x.shape, bool)
    for _ in range(max_iter):
        y = a + b * x
        g = x + 2.0 * np.log10(y)
        dg = 1.0 + 2.0 * b / (y * _LN10)
        dx = g / dg
        x_new = x - dx
        # a step that would leave the domain a + b x > 0 (only possible far from the root) is halved instead
        bad = a + b * x_new <= 0.0
        x_new = np.where(bad, 0.5 * x, x_new)
        small = np.abs(dx) <= 4.0 * _EPS * np.abs(x)
        x = np.where(done, x, x_new)
        done |= small & ~bad
        if np.all(done):
            break
    else:
        raise ArithmeticError(f"Colebrook iteration did not reach round-off in {max_iter} steps")
    return 1.0 / (x * x)


_TURBULENT = {"colebrook": colebrook, "swamee_jain": swamee_jain}


def darcy(Re, rel, law: str) -> np.ndarray:
    """Darcy friction factor of a Re-dependent ``law`` ('colebrook' | 'swamee_jain') with the declared
    laminar/transition rule and the Re floor (module docstring)."""
    if law not in _TURBULENT:
        raise ValueError(f"unknown Reynolds-dependent friction law {law!r}; choose from {sorted(_TURBULENT)}")
    Re, rel = np.broadcast_arrays(np.asarray(Re, float), np.asarray(rel, float))
    Re = np.maximum(Re, RE_FLOOR)
    turb = _TURBULENT[law]
    f = np.empty(Re.shape)
    lam = Re <= RE_LAMINAR
    tu = Re >= RE_TURBULENT
    tr = ~(lam | tu)
    f[lam] = 64.0 / Re[lam]
    if np.any(tu):
        f[tu] = turb(Re[tu], rel[tu])
    if np.any(tr):
        f_lo = 64.0 / RE_LAMINAR
        f_hi = turb(np.full(int(tr.sum()), RE_TURBULENT), rel[tr])
        f[tr] = f_lo + (Re[tr] - RE_LAMINAR) / (RE_TURBULENT - RE_LAMINAR) * (f_hi - f_lo)
    return f
