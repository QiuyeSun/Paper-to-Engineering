"""A fixed-point Coordinator over two trusted carrier solves (alpha: P -> Phi, beta: Phi -> P)."""
from __future__ import annotations

import numpy as np

from ai4r_method_api import Outcome, vector_norm


class Alternate:
    def solve(self, sub, coupling, opts, trace):
        x = np.array(coupling.x0, dtype=float)
        trace.iterate(0, x)
        prev = None
        for k in range(opts.max_iter + 1):
            if prev is not None and opts.met(vector_norm(x - prev, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            phi = sub["alpha"]({"u1": {"P_MW": float(x[0])}}).coupling["u1"]["Phi_MW"]
            p_new = sub["beta"]({"u1": {"Phi_MW": phi}}).coupling["u1"]["P_MW"]
            prev, x = x, np.array([p_new])
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
