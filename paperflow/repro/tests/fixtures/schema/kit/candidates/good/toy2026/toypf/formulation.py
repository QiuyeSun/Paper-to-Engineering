"""A polar power-flow Formulation built from the toy case (bus, gen, branch arrays); every value comes from the case."""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

from ai4r_method_api import Block, CanonicalState, Layout


class PolarPF:
    def __init__(self, case):
        el = case.carriers["electric"]
        base = float(el["baseMVA"])
        bus = np.array(el["bus"], dtype=float)
        gen = np.array(el["gen"], dtype=float)
        branch = np.array(el["branch"], dtype=float)
        self.ids = [str(int(b)) for b in bus[:, 0]]
        pos = {int(b): i for i, b in enumerate(bus[:, 0])}
        n = len(self.ids)
        Y = np.zeros((n, n), dtype=complex)
        for f, t, r, x in branch:
            y = 1.0 / complex(r, x)
            i, j = pos[int(f)], pos[int(t)]
            Y[i, i] += y
            Y[j, j] += y
            Y[i, j] -= y
            Y[j, i] -= y
        self.Y = Y
        self.Sbus = -(bus[:, 2] + 1j * bus[:, 3]) / base
        self.Vm0 = bus[:, 4].copy()
        for b, pg, vg in gen:
            self.Sbus[pos[int(b)]] += pg / base
            self.Vm0[pos[int(b)]] = vg
        kinds = bus[:, 1].astype(int)
        self.pv = [i for i in range(n) if kinds[i] == 2]
        self.pq = [i for i in range(n) if kinds[i] == 1]
        self.pvpq = self.pv + self.pq
        npv, npq = len(self.pvpq), len(self.pq)
        self.layout = Layout([Block("Va", npv, "rad", tuple(f"electric.Va[{self.ids[i]}]" for i in self.pvpq)),
                              Block("Vm", npq, "pu", tuple(f"electric.Vm[{self.ids[i]}]" for i in self.pq))])
        self.eq_blocks = Layout([Block("P", npv, "pu"), Block("Q", npq, "pu")])
        self.eq_refs = {"P": "active_balance", "Q": "reactive_balance"}

    def _V(self, x):
        npv = len(self.pvpq)
        Va = np.zeros(len(self.ids))
        Va[self.pvpq] = x[:npv]
        Vm = self.Vm0.copy()
        Vm[self.pq] = x[npv:]
        return Vm * np.exp(1j * Va)

    def residual(self, x):
        V = self._V(np.asarray(x, dtype=float))
        mis = V * np.conj(self.Y @ V) - self.Sbus
        return np.concatenate([mis.real[self.pvpq], mis.imag[self.pq]])

    def jacobian(self, x):
        V = self._V(np.asarray(x, dtype=float))
        I = self.Y @ V
        Vn = V / np.abs(V)
        dVa = 1j * np.diag(V) @ np.conj(np.diag(I) - self.Y @ np.diag(V))
        dVm = np.diag(V) @ np.conj(self.Y @ np.diag(Vn)) + np.conj(np.diag(I)) @ np.diag(Vn)
        top = np.hstack([dVa.real[np.ix_(self.pvpq, self.pvpq)], dVm.real[np.ix_(self.pvpq, self.pq)]])
        bot = np.hstack([dVa.imag[np.ix_(self.pq, self.pvpq)], dVm.imag[np.ix_(self.pq, self.pq)]])
        return sp.csc_matrix(np.vstack([top, bot]))

    def x0(self, rule):
        if rule == "flat":
            return np.concatenate([np.zeros(len(self.pvpq)), np.ones(len(self.pq))])
        raise KeyError(rule)

    def to_canonical(self, x):
        V = self._V(np.asarray(x, dtype=float))
        return CanonicalState.electric_state(self.ids, np.abs(V), np.angle(V))
