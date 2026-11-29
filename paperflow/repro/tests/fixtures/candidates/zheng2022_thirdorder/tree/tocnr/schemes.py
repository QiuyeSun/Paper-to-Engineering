"""Zheng 2022 iteration schemes on a harness Problem F(x) = 0 (written against ai4r_method_api only).

CNRM    conventional Newton-Raphson: x+ = x - J(x)^-1 F(x)
ToCNR1  two-step third-order variant (Eqs. 27-29): dX = J(X)^-1 F(X), Y = X - theta dX,
        X+ = X - [lhs_Y J(Y) + lhs_X J(X)]^-1 [rhs_Y J(Y) + rhs_X J(X)] dX
ToCNR2  ToCNR1 with step halving: X+ = X - a G dX, a = 2^-j with the smallest j such that the norm of F decreases
        (a no smaller than the declared floor; at the floor the smallest tried step is taken)
Stop: the norm of F(X) meets the declared tolerance; the iteration cap is declared.  theta and the combination
coefficients come from the approved card (SolveOpts.constants), the halving floor from the ledger (SolveOpts.choices).
"""
from __future__ import annotations

import math

import numpy as np

from ai4r_method_api import Outcome, vector_norm


def _finite(v):
    return bool(np.all(np.isfinite(v)))


class CNRM:
    def solve(self, prob, x0, opts, trace, la):
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if not _finite(F):
                return Outcome(False, x, k, "nonfinite")
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            dx = la.factorize(prob.jacobian(x)).solve(F)
            x = x - dx
            trace.iterate(k + 1, x, step=1.0)
        return Outcome(False, x, opts.max_iter, "max_iter")


class _TwoStep:
    halving = False

    def _direction(self, prob, x, F, opts, la):
        theta = opts.constant("theta")
        Jx = prob.jacobian(x)
        dX = la.factorize(Jx).solve(F)
        Y = x - theta * dX
        JY = prob.jacobian(Y)
        A = opts.constant("lhs_Y") * JY + opts.constant("lhs_X") * Jx
        B = opts.constant("rhs_Y") * JY + opts.constant("rhs_X") * Jx
        return la.factorize(A).solve(B @ dX)

    def solve(self, prob, x0, opts, trace, la):
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        F = None
        for k in range(opts.max_iter + 1):
            if F is None:
                F = prob.residual(x)
            if not _finite(F):
                return Outcome(False, x, k, "nonfinite")
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            d = self._direction(prob, x, F, opts, la)
            if not self.halving:
                x = x - d
                F = None
                trace.iterate(k + 1, x, step=1.0)
                continue
            dnorm = opts.constant("decrease_norm")
            floor = float(opts.choice("min_alpha"))
            f0 = vector_norm(F, dnorm)
            alpha = 1.0
            while True:
                xt = x - alpha * d
                Ft = prob.residual(xt)
                ft = vector_norm(Ft, dnorm) if _finite(Ft) else math.inf
                if ft < f0 or alpha * 0.5 < floor:
                    break
                alpha *= 0.5
            x, F = xt, Ft
            trace.iterate(k + 1, x, step=alpha)
        return Outcome(False, x, opts.max_iter, "max_iter")


class ToCNR1(_TwoStep):
    halving = False


class ToCNR2(_TwoStep):
    halving = True
