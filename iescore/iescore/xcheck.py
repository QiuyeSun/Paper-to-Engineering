"""Optional cross-checks against other code bases (not needed to run iescore).

``pandapower_electric`` converts the electric network as solved (with the coupling injections) through
pandapower's ``from_ppc`` converter and compares bus voltages, angles, slack and PV-generator powers and
line losses.  pandapower descends from PYPOWER/MATPOWER, so agreement validates the case semantics and the
arithmetic, not an independent algorithm.
"""
from __future__ import annotations

import numpy as np

from .electric import BR_STATUS, GEN_BUS, PF, PG, PT, QG


def pandapower_electric(res, tolerance_mva: float = 1e-10) -> dict:
    try:
        import pandapower as pp
        try:
            from pandapower.converter import from_ppc
        except ImportError:          # pandapower >= 3 exposes it in the pypower submodule
            from pandapower.converter.pypower import from_ppc
    except Exception as exc:  # pragma: no cover - optional dependency
        return {"error": f"pandapower not available: {exc}"}
    net, er = res.electric_net, res.electric
    nb = net.bus.shape[0]
    gen = np.zeros((net.gen.shape[0], 21))
    gen[:, :min(21, net.gen.shape[1])] = net.gen[:, :21]
    ppc = {"version": "2", "baseMVA": float(net.baseMVA), "bus": net.bus[:, :13].copy(), "gen": gen,
           "branch": net.branch[:, :13].copy()}
    remap = {int(b): i + 1 for i, b in enumerate(net.bus[:, 0])}       # bus numbers 1..nb
    ppc["bus"][:, 0] = np.arange(1, nb + 1)
    ppc["gen"][:, GEN_BUS] = [remap[int(b)] for b in ppc["gen"][:, GEN_BUS]]
    ppc["branch"][:, 0] = [remap[int(b)] for b in ppc["branch"][:, 0]]
    ppc["branch"][:, 1] = [remap[int(b)] for b in ppc["branch"][:, 1]]
    try:
        pnet = from_ppc(ppc, f_hz=50, validate_conversion=False)
        pp.runpp(pnet, algorithm="nr", init="flat", calculate_voltage_angles=True, tolerance_mva=tolerance_mva,
                 max_iteration=50, enforce_q_lims=False)
    except Exception as exc:  # pragma: no cover
        return {"error": f"pandapower failed: {exc}"}
    # pandapower 3.x indexes buses by the ppc bus number (1..nb), older versions by row (0..nb-1)
    by_number = set(pnet.bus.index.tolist()) == set(range(1, nb + 1))
    order = np.arange(1, nb + 1) if by_number else np.arange(nb)
    row_of = (lambda b: int(b) - 1) if by_number else (lambda b: int(b))
    vm = pnet.res_bus.loc[order].vm_pu.values.astype(float)
    va = pnet.res_bus.loc[order].va_degree.values.astype(float)
    out = {"pandapower_version": pp.__version__, "converged": bool(pnet.converged),
           "max_dVm_pu": float(np.max(np.abs(vm - er.Vm))), "max_dVa_deg": float(np.max(np.abs(va - er.Va_deg))),
           "d_slack_P_MW": float(pnet.res_ext_grid.p_mw.sum()) - float(er.gen[0, PG]),
           "d_slack_Q_Mvar": float(pnet.res_ext_grid.q_mvar.sum()) - float(er.gen[0, QG]),
           "n_ext_grid": len(pnet.ext_grid), "n_gen": len(pnet.gen), "n_sgen": len(pnet.sgen), "n_line": len(pnet.line),
           "n_trafo": len(pnet.trafo), "n_load": len(pnet.load)}
    gen_rows = np.array([remap[int(b)] - 1 for b in net.gen[:, GEN_BUS]])
    dq = []
    for idx, g in pnet.gen.iterrows():
        rows = np.where(gen_rows == row_of(g.bus))[0]
        dq.append(float(pnet.res_gen.q_mvar[idx]) - float(er.gen[rows, QG].sum()))
    out["max_d_PVgen_Q_Mvar"] = float(np.max(np.abs(dq))) if dq else 0.0
    pl = float(pnet.res_line.pl_mw.sum()) + (float(pnet.res_trafo.pl_mw.sum()) if len(pnet.trafo) else 0.0)
    on = net.branch[:, BR_STATUS] > 0
    out["d_losses_P_MW"] = pl - float(np.sum(er.branch[on, PF] + er.branch[on, PT]))
    return out
