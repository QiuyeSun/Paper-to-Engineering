"""Toy problem factory for the kit tests (staged as `ai4r_problems`; also an example of the WP2 factory contract).

    build(family, case, options) -> Problem               family 'toy_pf/1': polar power flow of a toy case
    carrier_solve(carrier, case, options) -> CarrierSolve  carriers 'alpha' and 'beta': a contracting toy coupling

Toy electric format (not MATPOWER): bus rows [id, type(1 PQ, 2 PV, 3 ref), Pd MW, Qd MVAr, Vm pu, Va deg],
gen rows [bus, Pg MW, Vg pu], branch rows [from, to, r pu, x pu]; baseMVA.
"""
from __future__ import annotations

import math

import numpy as np

try:
    import ai4r_method_api as api
except ImportError:                       # repository mode
    from paperflow.repro import api

FAMILIES = ("toy_pf/1",)


def toy_network(case: dict, load_scale: float = 1.0):
    el = case["carriers"]["electric"]
    base = float(el["baseMVA"])
    bus = np.array(el["bus"], dtype=float)
    gen = np.array(el["gen"], dtype=float)
    br = np.array(el["branch"], dtype=float)
    ids = [str(int(b)) for b in bus[:, 0]]
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    n = bus.shape[0]
    Y = np.zeros((n, n), dtype=complex)
    for f, t, r, x in br:
        y = 1.0 / complex(r, x)
        i, j = idx[int(f)], idx[int(t)]
        Y[i, i] += y
        Y[j, j] += y
        Y[i, j] -= y
        Y[j, i] -= y
    Sbus = -load_scale * (bus[:, 2] + 1j * bus[:, 3]) / base
    Vm0 = bus[:, 4].copy()
    for b, pg, vg in gen:
        Sbus[idx[int(b)]] += pg / base
        Vm0[idx[int(b)]] = vg
    types = bus[:, 1].astype(int)
    pv = [i for i in range(n) if types[i] == 2]
    pq = [i for i in range(n) if types[i] == 1]
    return ids, Y, Sbus, Vm0, np.radians(bus[:, 5]), pv, pq


def polar_pf_parts(case: dict, load_scale: float = 1.0):
    ids, Y, Sbus, Vm0, Va0, pv, pq = toy_network(case, load_scale)
    pvpq = pv + pq
    npv, npq = len(pvpq), len(pq)

    def V_of(x):
        Va = np.zeros(len(ids))
        Va[pvpq] = x[:npv]
        Vm = Vm0.copy()
        Vm[pq] = x[npv:]
        return Vm * np.exp(1j * Va)

    def F(x):
        V = V_of(x)
        mis = V * np.conj(Y @ V) - Sbus
        return np.concatenate([mis.real[pvpq], mis.imag[pq]])

    def J(x):
        V = V_of(x)
        I = Y @ V
        Vn = V / np.abs(V)
        dVa = 1j * np.diag(V) @ np.conj(np.diag(I) - Y @ np.diag(V))
        dVm = np.diag(V) @ np.conj(Y @ np.diag(Vn)) + np.conj(np.diag(I)) @ np.diag(Vn)
        top = np.hstack([dVa.real[np.ix_(pvpq, pvpq)], dVm.real[np.ix_(pvpq, pq)]])
        bot = np.hstack([dVa.imag[np.ix_(pq, pvpq)], dVm.imag[np.ix_(pq, pq)]])
        return np.vstack([top, bot])

    layout = api.Layout([api.Block("Va", npv, "rad", tuple(f"electric.Va[{ids[i]}]" for i in pvpq)),
                         api.Block("Vm", npq, "pu", tuple(f"electric.Vm[{ids[i]}]" for i in pq))])
    eq = api.Layout([api.Block("P", npv, "pu"), api.Block("Q", npq, "pu")])
    flat = np.concatenate([np.zeros(npv), np.ones(npq)])
    casev = np.concatenate([Va0[pvpq], Vm0[pq]])

    def to_canonical(x):
        V = V_of(x)
        return api.CanonicalState.electric_state(ids, np.abs(V), np.angle(V))

    return layout, eq, F, J, flat, casev, to_canonical


def build(family: str, case: dict, options: dict):
    if family != "toy_pf/1":
        raise KeyError(f"unknown toy family {family!r}")
    layout, eq, F, J, flat, casev, to_can = polar_pf_parts(case, float(options.get("load_scale", 1.0)))
    return api.Problem(f"toy_pf/1:{case['case_id']}", layout, eq, F, J, starts={"flat": flat, "case": casev},
                       to_canonical=to_can)


def carrier_solve(carrier: str, case: dict, options: dict):
    gain = float(options.get("gain", 0.5))
    if carrier == "alpha":
        def fn(inj):
            p = inj["u1"]["P_MW"]
            return api.CanonicalState(coupling={"u1": {"Phi_MW": gain * math.cos(p) + 0.3}})
    elif carrier == "beta":
        def fn(inj):
            phi = inj["u1"]["Phi_MW"]
            return api.CanonicalState(coupling={"u1": {"P_MW": 0.8 * phi + 0.1}})
    else:
        raise KeyError(f"unknown toy carrier {carrier!r}")
    return api.CarrierSolve(carrier, fn)
