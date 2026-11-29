"""Static voltage stability indices of the 2019 method (Huang et al., PCSEE 2019) from a result package, offline.

From the packaged electric topology (branches r / x / b / tap / shift / in_service, bus Gs / Bs, baseMVA), the
generator ports and statuses (devices.csv) and the solved state of one step (results_nodes Vm, Va, final bus_type), this
module rebuilds Ybus and the polar power-flow Jacobian and returns

  smin_J    smallest singular value of J (rows P(pv; pq), Q(pq); columns theta(pv; pq), |V|(pq); p.u.)
  cond_J    2-norm condition number of J
  smin_Jr   smallest singular value of the reduced QV Jacobian Jr = J_QV - J_Qth J_Pth^-1 J_PV
  mismatch_pu  max nodal mismatch of the rebuilt network at the packaged state (P at pv+pq, Q at pq): a check that
            the rebuild reproduces the solved network (it is at the solver tolerance when it does)

The conventions are those of iescore.electric (MATPOWER makeYbus / dSbus_dV / bustypes; pv / pq in bus order) and of
methods/ies134_vsi/vsi_core.py ('dV' form).  :func:`indices_from_result` computes the same numbers from an iescore
result (used by ``iesresults export --vsi``), so the in-run and offline values can be compared.

The multi-energy terms of the 2019 method (J_R with heat / cold / gas responses) need finite-difference re-solves and
are not derivable from one state; a study that computed them (methods/ies134_vsi ramp_points.csv, methods/vsi2019
fig2/fig3.csv) is packaged with ``python -m iesresults from-ramp-table``.

    python -m iesresults vsi PACKAGE [--time-index K] [--json OUT]
"""
from __future__ import annotations

import math

PQ, PV, REF, NONE = 1, 2, 3, 4


def ybus(baseMVA, Gs, Bs, f, t, r, x, b, tap, shift, status):
    """Dense complex bus admittance matrix (iescore.electric.make_ybus / MATPOWER makeYbus)."""
    import numpy as np
    n = len(Gs)
    stat = (np.asarray(status, float) > 0).astype(float)
    r, x, b = (np.asarray(v, float) for v in (r, x, b))
    with np.errstate(divide="ignore", invalid="ignore"):
        Ys = np.where(stat > 0, stat / (r + 1j * x), 0.0)
    Bc = stat * b
    tap = np.asarray(tap, float)
    a = np.where(tap != 0, tap, 1.0) * np.exp(1j * np.deg2rad(np.asarray(shift, float)))
    Ytt = Ys + 1j * Bc / 2.0
    Yff = Ytt / (a * np.conj(a))
    Yft = -Ys / np.conj(a)
    Ytf = -Ys / a
    Y = np.zeros((n, n), dtype=complex)
    f, t = np.asarray(f, int), np.asarray(t, int)
    np.add.at(Y, (f, f), Yff)
    np.add.at(Y, (f, t), Yft)
    np.add.at(Y, (t, f), Ytf)
    np.add.at(Y, (t, t), Ytt)
    Y[np.arange(n), np.arange(n)] += (np.asarray(Gs, float) + 1j * np.asarray(Bs, float)) / float(baseMVA)
    return Y


def bus_sets(btype, ngen_on):
    """(ref, pv, pq) index arrays as iescore.electric.bus_types (isolated buses excluded, a PV bus is promoted when no
    reference bus has an in-service generator)."""
    import numpy as np
    btype = np.asarray(btype, int)
    ngen_on = np.asarray(ngen_on, int)
    active = btype != NONE
    ref = np.where((btype == REF) & (ngen_on > 0))[0]
    pv = np.where((btype == PV) & (ngen_on > 0))[0]
    pq = np.where(active & ((btype == PQ) | (ngen_on == 0)))[0]
    if ref.size == 0:
        if pv.size == 0:
            raise ValueError("no reference bus and no PV bus with an in-service generator")
        ref, pv = pv[:1], pv[1:]
    return ref, pv, pq


def jacobian_blocks(Y, V, pv, pq):
    """J11 = dP/dtheta, J12 = dP/d|V|, J21 = dQ/dtheta, J22 = dQ/d|V| (injection convention, MATPOWER dSbus_dV)."""
    import numpy as np
    Ibus = Y @ V
    Vn = V / np.abs(V)
    dS_dVm = np.diag(V) @ np.conj(Y * Vn[None, :]) + np.diag(np.conj(Ibus) * Vn)
    dS_dVa = 1j * np.diag(V) @ np.conj(np.diag(Ibus) - Y * V[None, :])
    pvpq = np.r_[pv, pq]
    return (dS_dVa[np.ix_(pvpq, pvpq)].real, dS_dVm[np.ix_(pvpq, pq)].real,
            dS_dVa[np.ix_(pq, pvpq)].imag, dS_dVm[np.ix_(pq, pq)].imag)


def indices(J11, J12, J21, J22) -> dict:
    import numpy as np
    J = np.block([[J11, J12], [J21, J22]])
    out = {"n_J": int(J.shape[0]), "n_Jr": int(J22.shape[0])}
    try:
        s = np.linalg.svd(J, compute_uv=False)
        out["smin_J"] = float(s[-1])
        out["cond_J"] = float(s[0] / s[-1]) if s[-1] > 0 else math.inf
    except np.linalg.LinAlgError:
        out["smin_J"] = out["cond_J"] = math.nan
    try:
        Jr = J22 - J21 @ np.linalg.solve(J11, J12)
        out["smin_Jr"] = float(np.linalg.svd(Jr, compute_uv=False)[-1]) if Jr.size else math.nan
    except np.linalg.LinAlgError:
        out["smin_Jr"] = math.nan
    return out


def _mismatch(Y, V, Pg, Qg, Pd, Qd, baseMVA, pv, pq):
    import numpy as np
    S = V * np.conj(Y @ V)
    Ss = (np.asarray(Pg) - np.asarray(Pd) + 1j * (np.asarray(Qg) - np.asarray(Qd))) / float(baseMVA)
    d = Ss - S
    pvpq = np.r_[pv, pq]
    a = np.abs(d.real[pvpq]).max() if pvpq.size else 0.0
    bq = np.abs(d.imag[pq]).max() if len(pq) else 0.0
    return float(max(a, bq))


def indices_from_result(res) -> dict:
    """The indices of an iescore SystemResult (the electric network as solved and its final bus types)."""
    import numpy as np
    from iescore.electric import (BR_B, BR_R, BR_STATUS, BR_X, BS, F_BUS, GEN_BUS, GEN_STATUS, GS, SHIFT, T_BUS,
                                  TAP)
    er, net = res.electric, res.electric_net
    if er is None or not er.converged:
        return {"smin_J": math.nan, "cond_J": math.nan, "smin_Jr": math.nan, "note": "electric not converged"}
    idx = net.bus_index()
    br = net.branch
    f = [idx[int(v)] for v in br[:, F_BUS]]
    t = [idx[int(v)] for v in br[:, T_BUS]]
    Y = ybus(net.baseMVA, net.bus[:, GS], net.bus[:, BS], f, t, br[:, BR_R], br[:, BR_X], br[:, BR_B], br[:, TAP],
             br[:, SHIFT], br[:, BR_STATUS])
    ngen = np.zeros(net.bus.shape[0], int)
    for g in er.gen:
        if g[GEN_STATUS] > 0:
            ngen[idx[int(g[GEN_BUS])]] += 1
    ref, pv, pq = bus_sets(er.bus_type_final, ngen)
    V = er.Vm * np.exp(1j * np.deg2rad(er.Va_deg))
    out = indices(*jacobian_blocks(Y, V, pv, pq))
    return out


def package_state(pkg, time_index: int) -> dict:
    """Ybus, V, (ref, pv, pq), bus labels and the as-solved injections of one step of a package (electric carrier)."""
    import numpy as np
    nodes = sorted((r for r in pkg.topology("nodes") if r["carrier"] == "electric"), key=lambda r: int(r["local_id"]))
    if not nodes:
        from ..reader import MissingQuantity
        raise MissingQuantity(f"{pkg.path.name}: no electric buses in nodes.csv")
    lab = [r["element_id"] for r in nodes]
    pos = {e: i for i, e in enumerate(lab)}
    br = [r for r in pkg.topology("branches") if r["carrier"] == "electric"]
    base = [r for r in pkg.topology("networks") if r["carrier"] == "electric" and r["quantity"] == "baseMVA"]
    if not base:
        from ..reader import MissingQuantity
        raise MissingQuantity(f"{pkg.path.name}: networks.csv has no electric baseMVA")
    baseMVA = float(base[0]["value"])

    def num(v):
        return 0.0 if v in ("", None) else float(v)
    Y = ybus(baseMVA, [num(r["Gs_MW"]) for r in nodes], [num(r["Bs_Mvar"]) for r in nodes],
             [pos[r["from_element_id"]] for r in br], [pos[r["to_element_id"]] for r in br],
             [num(r["r_pu"]) for r in br], [num(r["x_pu"]) for r in br], [num(r["b_pu"]) for r in br],
             [num(r["tap_ratio"]) for r in br], [num(r["shift_deg"]) for r in br], [num(r["in_service"]) for r in br])

    def by_bus(table, q):
        return {r["element_id"]: r["value"] for r in pkg.rows(table, quantity=q, carrier="electric",
                                                               element_type="node", time_index=time_index)}
    vm, va = by_bus("results_nodes", "Vm"), by_bus("results_nodes", "Va")
    bt = by_bus("results_nodes", "bus_type")
    missing = [q for q, d in (("Vm", vm), ("Va", va), ("bus_type", bt)) if len(d) != len(lab)]
    if missing:
        from ..reader import MissingQuantity
        raise MissingQuantity(f"{pkg.path.name}: results_nodes lacks {missing} for some buses at time_index {time_index}")
    V = np.array([vm[e] for e in lab]) * np.exp(1j * np.deg2rad(np.array([va[e] for e in lab])))
    status, port = {}, {}
    for r in pkg.topology("devices"):
        if r["kind"] != "generator":
            continue
        if r["record"] == "port" and r["carrier"] == "electric":
            port[r["element_id"]] = r["node_element_id"]
        elif r["record"] == "parameter" and r["quantity"] == "status":
            status[r["element_id"]] = float(r["value"])
    ngen = np.zeros(len(lab), int)
    for g, b in port.items():
        if status.get(g, 1.0) > 0:
            ngen[pos[b]] += 1
    ref, pv, pq = bus_sets([int(bt[e]) for e in lab], ngen)
    pd_in, qd = by_bus("inputs", "Pd"), by_bus("inputs", "Qd")
    pd_res = by_bus("results_nodes", "Pd")
    pg, qg = by_bus("results_nodes", "Pg"), by_bus("results_nodes", "Qg")
    inj = None
    if all(len(d) == len(lab) for d in (pd_in, qd, pg, qg)):
        inj = ([pg[e] for e in lab], [qg[e] for e in lab], [pd_res.get(e, pd_in[e]) for e in lab], [qd[e] for e in lab])
    return {"Y": Y, "V": V, "ref": ref, "pv": pv, "pq": pq, "labels": lab, "baseMVA": baseMVA, "injections": inj}


def indices_from_package(pkg, time_index: int) -> dict:
    st = package_state(pkg, time_index)
    out = indices(*jacobian_blocks(st["Y"], st["V"], st["pv"], st["pq"]))
    if st["injections"] is not None:
        out["mismatch_pu"] = _mismatch(st["Y"], st["V"], *st["injections"], st["baseMVA"], st["pv"], st["pq"])
    out.update(time_index=int(time_index), n_ref=int(len(st["ref"])), n_pv=int(len(st["pv"])), n_pq=int(len(st["pq"])))
    return out
