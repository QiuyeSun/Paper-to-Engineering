"""A two-step third-order Newton variant (the ToCNR1 shape) as an IterationScheme on a harness Problem."""
from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome, vector_norm


class ToCNR1:
    def solve(self, prob, x0, opts, trace, la):
        theta = opts.constant("theta")
        a_y, a_x = opts.constant("lhs_Y"), opts.constant("lhs_X")
        b_y, b_x = opts.constant("rhs_Y"), opts.constant("rhs_X")
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            Jx = prob.jacobian(x)
            dX = la.factorize(Jx).solve(F)
            JY = prob.jacobian(x - theta * dX)
            x = x - la.factorize(a_y * JY + a_x * Jx).solve((b_y * JY + b_x * Jx) @ dX)
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
