"""Gas network: steady isothermal flow, node balance and pipe pressure-flow laws.

Governing equations
-------------------
Node balance (mass conservation, system paper sec. 2.1, PDF p.4):
    sum_in f - sum_out f = load_i - supply_i            [m3/h, standard state]
Squared-pressure pipe law (general form shared by Weymouth and the Chinese
code GB 50028-2006 eq. 6.2.6-1 for medium / sub-high pressure mains):
    P_from^2 - P_to^2 = K * f * |f|
    K = 1.27e10 * lambda * rho * (L/1000) / d^5 * (T/T0) * Z
with P in kPa (absolute in the code's definition), f in m3/h, d in mm,
L in m (converted to km), rho in kg/m3 (standard state), T gas temperature
and T0 = 273.15 K.  The numeric constant 1.27e10 is exactly Darcy-Weisbach
for an isothermal ideal gas expressed in these units (checked in tests).
Friction factor options:
  'altshul'  : lambda = 0.11 (k/d + 68/Re)^0.25     (Altshul / GB 50028 steel pipe)
  'weymouth' : lambda = 0.009407 / D[m]^(1/3)        (Weymouth, flow independent;
                Menon, Gas Pipeline Hydraulics, 2005, sec. 2;  f = 0.032/d_in^(1/3))
Reynolds number: Re = v d / nu (kinematic viscosity)  or  rho v d / mu (dynamic).
The legacy convention (comment says kinematic, code multiplies by rho) is
reproduced by visc_kind='legacy_rho_over_nu'.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

WEYMOUTH_C = 0.009407  # Darcy friction factor constant, D in metres


@dataclass
class GasNet:
    n: int
    fn: np.ndarray          # 0-based from node per pipe
    tn: np.ndarray          # 0-based to node per pipe
    L_m: np.ndarray
    D_mm: np.ndarray
    rho: float = 0.71465
    visc: float = 1.5e-5
    visc_kind: str = "legacy_rho_over_nu"   # or 'kinematic' or 'dynamic'
    rough_mm: float = 0.15
    T: float = 285.15
    T0: float = 273.15
    Z: float = 1.0
    friction: str = "altshul"
    Re_floor: float = 1.0

    @property
    def m(self) -> int:
        return len(self.fn)

    def incidence(self) -> np.ndarray:
        """A[i,k] = +1 if pipe k ends at node i (inflow for f>0), -1 if it starts there."""
        A = np.zeros((self.n, self.m))
        A[self.tn, np.arange(self.m)] += 1.0
        A[self.fn, np.arange(self.m)] -= 1.0
        return A

    def reynolds(self, f):
        D = self.D_mm / 1000.0
        v = np.abs(f) / 3600.0 / (np.pi * D ** 2 / 4.0)
        if self.visc_kind == "kinematic":
            Re = v * D / self.visc
        elif self.visc_kind in ("dynamic", "legacy_rho_over_nu"):
            Re = self.rho * v * D / self.visc
        else:
            raise ValueError(self.visc_kind)
        return np.maximum(Re, self.Re_floor)

    def lam(self, f):
        if self.friction == "weymouth":
            return WEYMOUTH_C / (self.D_mm / 1000.0) ** (1.0 / 3.0) * np.ones_like(np.asarray(f, float))
        Re = self.reynolds(f)
        return 0.11 * (self.rough_mm / self.D_mm + 68.0 / Re) ** 0.25

    def dlam_df(self, f):
        """d lambda / d f (signed f)."""
        if self.friction == "weymouth":
            return np.zeros_like(np.asarray(f, float))
        Re = self.reynolds(f)
        a = self.rough_mm / self.D_mm
        b = 68.0
        af = np.maximum(np.abs(f), 1e-300)
        dlam_dRe = 0.11 * 0.25 * (a + b / Re) ** (-0.75) * (-b / Re ** 2)
        dRe_df = np.where(Re > self.Re_floor, Re / af, 0.0) * np.sign(f)
        return dlam_dRe * dRe_df

    def K_of_lam(self, lam):
        return 1.27e10 * lam * self.rho * (self.L_m / 1000.0) / self.D_mm ** 5 * (self.T / self.T0) * self.Z

    def K(self, f):
        return self.K_of_lam(self.lam(f))

    def law_residual(self, P, f):
        """(P_f^2 - P_t^2) - K(f) f|f|   [kPa^2] per pipe, and the lhs."""
        lhs = P[self.fn] ** 2 - P[self.tn] ** 2
        rhs = self.K(f) * f * np.abs(f)
        return lhs - rhs, lhs, rhs


def node_balance_residual(net: GasNet, f, load, supply):
    """inflow - (load - supply) per node [m3/h]."""
    return net.incidence() @ f - (load - supply)


def solve_gas(net: GasNet, load, supply, slack: int, P_slack: float, tol=1e-10,
              maxit=100, f0=None):
    """Own Newton solve of node balance + pipe law for flows f and pressures P.

    Unknowns x = [f (m pipes), pi = P^2 at non-slack nodes].
    Initial flows come from a linear resistive network (constant K at a
    reference flow), i.e. they do not use any legacy state.
    """
    A = net.incidence()
    keep = np.array([i for i in range(net.n) if i != slack])
    Ar = A[keep]
    d = (load - supply)[keep]
    m = net.m
    # incidence for pressure differences: dpi_k = pi_f - pi_t
    C = np.zeros((m, net.n))
    C[np.arange(m), net.fn] = 1.0
    C[np.arange(m), net.tn] = -1.0
    Cr = C[:, keep]
    c_slack = C[:, slack] * P_slack ** 2
    if f0 is None:
        fref = 300.0 * np.ones(m)
        G = np.diag(1.0 / (net.K(fref) * fref))
        M = Ar @ G @ Cr
        pi = np.linalg.solve(M, d - Ar @ G @ c_slack)
        f = G @ (Cr @ pi + c_slack)
    else:
        f = np.array(f0, float).copy()
        pi = P_slack ** 2 * np.ones(len(keep))
    x = np.r_[f, pi]

    def F(x):
        f = x[:m]
        pi = x[m:]
        r1 = Ar @ f - d
        r2 = Cr @ pi + c_slack - net.K(f) * f * np.abs(f)
        return np.r_[r1, r2]

    def J(x):
        f = x[:m]
        K = net.K(f)
        lam = net.lam(f)
        dK = K / lam * net.dlam_df(f)
        dlaw = K * 2.0 * np.abs(f) + dK * f * np.abs(f)
        top = np.hstack([Ar, np.zeros((len(keep), len(keep)))])
        bot = np.hstack([-np.diag(dlaw), Cr])
        return np.vstack([top, bot])

    hist = []
    for it in range(maxit):
        r = F(x)
        # scale: balance eq in m3/h, law in kPa^2 -> normalise law by P_slack^2
        nr = max(np.max(np.abs(r[: len(keep)])), np.max(np.abs(r[len(keep):])) / P_slack ** 2)
        hist.append(nr)
        if nr < tol:
            break
        dx = np.linalg.solve(J(x), -r)
        step = 1.0
        for _ in range(30):
            xn = x + step * dx
            rn = F(xn)
            nrn = max(np.max(np.abs(rn[: len(keep)])), np.max(np.abs(rn[len(keep):])) / P_slack ** 2)
            if nrn < (1 - 1e-4 * step) * nr or step < 1e-6:
                break
            step *= 0.5
        x = xn
    f = x[:m]
    P = np.empty(net.n)
    P[slack] = P_slack
    if np.any(x[m:] < 0):
        raise RuntimeError("negative squared pressure in gas solve")
    P[keep] = np.sqrt(x[m:])
    supply_slack = load[slack] - (A @ f)[slack]
    return {"f": f, "P": P, "iterations": len(hist), "residual_hist": hist,
            "slack_supply": supply_slack, "converged": hist[-1] < tol}
