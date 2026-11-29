"""Third-party checks of the 2019 states: pandapower (electric, every timestamp) and pandapipes demo-law (gas and heat
hydraulics, sampled timestamps). Environment: ai4r-ies-pp (pandapower 3.3.3, pandapipes 0.16.0).

usage: python -I xval_pp.py electric --npz inputs_year.npz --topology CFG --wtpv v2026 --ref ref.npz --ies ies.npz
                                     --out pp_electric_corrected.json [--rows rows.txt] [--workers 12]
       python -I xval_pp.py pipes --npz inputs_year.npz --profile corrected --topology CFG --wtpv v2026 --ref ref.npz
                                  --ies ies.npz --rows rows.txt --out pipes_corrected.json [--workers 12]
electric: the electric network of each timestamp is built by iescore.ies134.build_case from the same input rows; the
  coupling injections are those of iescore.system (CCHP electric output = the engine's solved CCHP_E, EB/EC/P2G device
  loads); the network is converted ONCE per worker by pandapower's from_ppc (template with a load at every bus), and per
  timestamp only the loads and generator set points are updated before pp.runpp (Newton, flat start, 1e-10 MVA, no
  Q limits, like both engines). The first timestamp of every worker is also solved from a fresh from_ppc conversion and
  must agree to 1e-12 (template check). pandapower descends from PYPOWER/MATPOWER: agreement validates the case
  semantics and arithmetic of the electric solve, it is not an independent algorithm. The coupling value CCHP_E is an
  engine result (ref-v1 and iescore agree on it to the stopping tolerance).
pipes: pandapipes with the Demo pipe laws injected (the 'demo-law' plug-in of research/oss_ies, registry
  method/pandapipes-demo-law): heat lambda = 0.11 (K/D)^0.25 with the (1+alpha) factor as zeta = alpha lambda L/D,
  constant density 943; gas Altshul lambda = 0.11 (K/D + 68/Re)^0.25 with Re of the profile (legacy: Re x rho, DI-20;
  corrected: kinematic), the slack at 300 kPa absolute (legacy, DI-21) or 300 kPa gauge = 401.325 absolute (corrected).
  The node withdrawals are taken from each engine's own solved flows (continuity A m); pandapipes then solves the flow
  distribution and pressures, which are compared with the engine's pipe flows (and gas pressures). Only the hydraulics
  are checked (the pandapipes thermal solve does not converge on IES134, oss_ies sec. 7.2). Uniform constants (the
  Demo's 6.25e-2 and 1.27e10) cancel in the flow distribution but not in absolute pressure drops.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import warnings
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (REPO / "iescore", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402

warnings.filterwarnings("ignore")
_G = {}


# --------------------------------------------------------------------------------------------- electric
def _ppc(net):
    gen = np.zeros((net.gen.shape[0], 21))
    gen[:, :min(21, net.gen.shape[1])] = net.gen[:, :21]
    return {"version": "2", "baseMVA": float(net.baseMVA), "bus": net.bus[:, :13].copy(), "gen": gen,
            "branch": net.branch[:, :13].copy()}


def _convert(ppc):
    from pandapower.converter.pypower import from_ppc
    return from_ppc(ppc, f_hz=50, validate_conversion=False)


def _runpp(pnet):
    import pandapower as pp
    pp.runpp(pnet, algorithm="nr", init="flat", calculate_voltage_angles=True, tolerance_mva=1e-10, max_iteration=50,
             enforce_q_lims=False, numba=False)


def _results(pnet, bus_numbers, gen_bus):
    vm = pnet.res_bus.loc[bus_numbers].vm_pu.values.astype(float)
    va = pnet.res_bus.loc[bus_numbers].va_degree.values.astype(float)
    q = {int(b): float(pnet.res_gen.q_mvar[i]) for i, b in zip(pnet.gen.index, pnet.gen.bus.values)}
    return {"Vm": vm, "Va": va, "P_slack": float(pnet.res_ext_grid.p_mw.sum()), "Q_slack": float(pnet.res_ext_grid.q_mvar.sum()),
            "Q_pv": q, "loss": float(pnet.res_line.pl_mw.sum() + (pnet.res_trafo.pl_mw.sum() if len(pnet.trafo) else 0.0))}


def electric_net_of(r):
    """Electric network of row r with the coupling injections of iescore.system (CCHP_E from the iescore state)."""
    from iescore import ies134
    from iescore.electric import PD, PG
    D, raw, (topology, wtpv) = _G["D"], _G["raw"], _G["cfg"]
    v = wtpv[-2:]
    ts = str(D["ts"][r])[:16]
    inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                q_rule="qs", label=f"dataset {ts}", wtpv=wtpv, timestamp=ts)
    case = ies134.build_case(inp, topology=topology, raw=raw)
    enet = case.electric.copy()
    idx = enet.bus_index()
    dev = case.devices
    enet.gen[dev.cchp[0].gen_row, PG] = _G["cchp_e"][r]
    for d in dev.eb:
        enet.bus[idx[d.bus], PD] += d.E_MW
    for d in dev.ec:
        enet.bus[idx[d.bus], PD] += d.E_MW
    for d in dev.p2g:
        enet.bus[idx[d.bus], PD] += d.P_MW
    return enet


def _init_el(npz, topology, wtpv, ies_npz):
    xc.single_thread_blas()
    from iescore import ies134
    _G.update(raw=ies134.load_legacy(), D=xc.load_year_npz(npz), cfg=(topology, wtpv))
    _G["cchp_e"] = xc.load_npz(ies_npz)[0]["CCHP_E"]


def electric_row(r):
    from iescore.electric import GEN_BUS, PD, PG, QD, QG, VG
    t0 = time.perf_counter()
    try:
        enet = electric_net_of(r)
        nb = enet.bus.shape[0]
        if "tmpl" not in _G:
            ppc0 = _ppc(enet)
            ppc0["bus"][:, PD] = 1.0
            ppc0["bus"][:, QD] = 1.0
            ppc0["gen"][:, PG] = np.where(ppc0["gen"][:, PG] == 0, 1.0, ppc0["gen"][:, PG])
            t = _convert(ppc0)
            _G["tmpl"] = t
            _G["load_of"] = {int(b): i for i, b in zip(t.load.index, t.load.bus.values)}
            _G["sgen_of"] = {int(b): i for i, b in zip(t.sgen.index, t.sgen.bus.values)}
            _G["gen_of"] = {int(b): i for i, b in zip(t.gen.index, t.gen.bus.values)}
            _G["ext_of"] = {int(b): i for i, b in zip(t.ext_grid.index, t.ext_grid.bus.values)}
            _G["by_number"] = set(t.bus.index.tolist()) == set(range(1, nb + 1))
            _G["check"] = True
        t = _G["tmpl"]
        bn = (np.arange(1, nb + 1) if _G["by_number"] else np.arange(nb))
        key = (lambda i: i + 1) if _G["by_number"] else (lambda i: i)
        remap = {int(b): i for i, b in enumerate(enet.bus[:, 0])}
        assert len(_G["load_of"]) == nb, "template must have one load per bus"
        for i in range(nb):
            li = _G["load_of"][key(i)]
            t.load.at[li, "p_mw"] = enet.bus[i, PD]
            t.load.at[li, "q_mvar"] = enet.bus[i, QD]
        for g in enet.gen:
            b = key(remap[int(g[GEN_BUS])])
            if b in _G["sgen_of"]:
                t.sgen.at[_G["sgen_of"][b], "p_mw"] = g[PG]
                t.sgen.at[_G["sgen_of"][b], "q_mvar"] = g[QG]
            elif b in _G["gen_of"]:
                t.gen.at[_G["gen_of"][b], "p_mw"] = g[PG]
                t.gen.at[_G["gen_of"][b], "vm_pu"] = g[VG]
            elif b in _G["ext_of"]:
                t.ext_grid.at[_G["ext_of"][b], "vm_pu"] = g[VG]
            else:
                raise RuntimeError(f"generator bus {b} not in the template")
        _runpp(t)
        gen_bus = [key(remap[int(b)]) for b in enet.gen[:, GEN_BUS]]
        out = _results(t, bn, gen_bus)
        out["converged"] = bool(t.converged)
        if _G.pop("check", False):                 # template vs fresh conversion on the first row of the worker
            fresh = _convert(_ppc(enet))
            _runpp(fresh)
            o2 = _results(fresh, bn, gen_bus)
            out["template_check"] = float(max(np.max(np.abs(o2["Vm"] - out["Vm"])), np.max(np.abs(o2["Va"] - out["Va"])) / 100,
                                              abs(o2["P_slack"] - out["P_slack"]) / 100))
        out["gen_bus_rows"] = {int(b): j for j, b in enumerate(gen_bus)}
        out["wall_s"] = time.perf_counter() - t0
        return r, out, ""
    except Exception as exc:
        return r, None, f"{type(exc).__name__}: {exc}"[:300]


def electric_main(a):
    from iescore.slots import SlotPool
    import multiprocessing as mp
    D = xc.load_year_npz(a.npz)
    ts = np.array([str(t)[:16] for t in D["ts"]])
    n = len(ts)
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1).tolist() if a.rows else list(range(n))
    engines = {"ref": xc.load_npz(a.ref)[0], "ies": xc.load_npz(a.ies)[0]}
    t0 = time.time()
    slots = SlotPool(a.workers, need=1, wait_s=1800).acquire()
    try:
        with mp.get_context("spawn").Pool(slots.n, initializer=_init_el, initargs=(a.npz, a.topology, a.wtpv, a.ies)) as pool:
            recs = list(pool.imap_unordered(electric_row, rows, chunksize=64))
    finally:
        slots.release()
    keys = ("Vm", "Va", "DS_P", "DS_Q", "Q_pv", "loss")
    per = {f"{e}_{k}": np.full(n, np.nan) for e in engines for k in keys}
    conv = np.zeros(n, bool)
    errors, tchecks = {}, []
    for r, out, err in recs:
        if out is None:
            errors[str(ts[r])] = err
            continue
        conv[r] = out["converged"]
        if "template_check" in out:
            tchecks.append(out["template_check"])
        for e, A in engines.items():
            if A["status"][r] != 0:
                continue
            per[f"{e}_Vm"][r] = np.max(np.abs(out["Vm"] - A["e_Vm"][r]))
            per[f"{e}_Va"][r] = np.max(np.abs(out["Va"] - A["e_Va"][r]))
            per[f"{e}_DS_P"][r] = abs(out["P_slack"] - A["DS_P"][r])
            per[f"{e}_DS_Q"][r] = abs(out["Q_slack"] - A["DS_Q"][r])
            per[f"{e}_Q_pv"][r] = max(abs(q - A["e_Qg"][r][out["gen_bus_rows"][b]]) for b, q in out["Q_pv"].items())
            per[f"{e}_loss"][r] = abs(out["loss"] - A["e_loss"][r])
    summ = {}
    for k, v in per.items():
        ok = np.isfinite(v)
        if ok.any():
            i = int(np.nanargmax(v))
            summ[k] = {"n": int(ok.sum()), "max": float(v[i]), "ts_max": str(ts[i]), "p99": float(np.nanpercentile(v, 99)),
                       "p50": float(np.nanpercentile(v, 50))}
    import pandapower
    res = {"check": "pandapower electric", "topology": a.topology, "wtpv": a.wtpv, "n_rows": len(rows),
           "n_pp_converged": int(conv[rows].sum()), "errors": errors, "template_check_max": max(tchecks) if tchecks else None,
           "n_template_checks": len(tchecks), "pandapower_version": pandapower.__version__, "summary": summ,
           "units": {"Vm": "p.u.", "Va": "deg", "DS_P": "MW", "DS_Q": "Mvar", "Q_pv": "Mvar", "loss": "MW"},
           "wall_s": time.time() - t0, "env": xc.env_record()}
    Path(a.out).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    np.savez_compressed(Path(a.out).with_suffix(".npz"), **per)
    print(json.dumps({k: res[k] for k in ("check", "topology", "n_rows", "n_pp_converged", "template_check_max")}),
          json.dumps({k: (v["max"], v["ts_max"]) for k, v in summ.items()}))


# --------------------------------------------------------------------------------------------- pipes
def _patch(kind, rho_g):
    import pandapipes.pf.derivative_calculation as dc
    if "orig" not in _G:
        _G["orig"] = (dc.calc_lambda, dc.calc_der_lambda)
    if kind is None:
        dc.calc_lambda, dc.calc_der_lambda = _G["orig"]
        return

    def calc_lambda(m, eta, d, k, gas_mode, friction_model, lengths, options, area):
        re = np.abs(m) * d / (eta * area)
        if kind == "gas_legacy":
            lam = 0.11 * (k / d + 68.0 / np.maximum(re * rho_g, 1e-9)) ** 0.25      # MAIN.m:527-530 (Re x rho)
        elif kind == "gas_exact":
            lam = 0.11 * (k / d + 68.0 / np.maximum(re, 1e-9)) ** 0.25              # Re = v d / nu (M20)
        else:
            lam = 0.11 * (k / d) ** 0.25                                             # MAIN.m:181
        return lam, re

    dc.calc_lambda = calc_lambda
    dc.calc_der_lambda = lambda m, eta, d, k, fm, lp, area, re, lengths: np.zeros_like(m)


def _incidence(n, fn, tn):
    A = np.zeros((n, len(fn)))
    A[fn, np.arange(len(fn))] = -1.0
    A[tn, np.arange(len(fn))] = 1.0
    return A


def gas_check(raw, prof, f_engine, P_engine):
    """pandapipes demo-law gas network fed with the node balance of the engine's flows; returns max |df|, |dP|."""
    import pandapipes as ppi
    from pandapipes.properties.fluids import _add_fluid_to_net, create_constant_fluid
    from iescore.ies134 import CONST
    pipeG = raw["pipeG"]
    n = raw["nodeG"].shape[0]
    fn, tn = pipeG[:, 1].astype(int) - 1, pipeG[:, 2].astype(int) - 1
    inflow = _incidence(n, fn, tn) @ f_engine          # net inflow per node (m3/h) = withdrawal
    rho, nu = CONST["rouG"], CONST["uG"]
    net = ppi.create_empty_network()
    fl = create_constant_fluid("demo_gas", "gas", density=rho, viscosity=nu * rho, heat_capacity=2200.0,
                               compressibility=1.0, der_compressibility=0.0, molar_mass=16.04,
                               lower_heating_value=13.9, higher_heating_value=15.4)
    _add_fluid_to_net(net, fl)
    p_src = CONST["P_GS"] / 100 - 1.01325 if prof == "legacy" else CONST["P_GS"] / 100   # bar gauge
    j = [ppi.create_junction(net, pn_bar=max(p_src, 0.5), tfluid_k=CONST["TG"]) for _ in range(n)]
    ppi.create_ext_grid(net, j[0], p_bar=p_src, t_k=CONST["TG"], type="pt")
    for k, row in enumerate(pipeG):
        ppi.create_pipe_from_parameters(net, j[fn[k]], j[tn[k]], length_km=row[3] / 1000, inner_diameter_mm=row[4],
                                        outer_diameter_mm=row[4], k_mm=CONST["K_G"])
    for i in range(1, n):
        q = inflow[i]
        if q > 0:
            ppi.create_sink(net, j[i], mdot_kg_per_s=q * rho / 3600)
        elif q < 0:
            ppi.create_source(net, j[i], mdot_kg_per_s=-q * rho / 3600)
    _patch("gas_legacy" if prof == "legacy" else "gas_exact", rho)
    try:
        ppi.pipeflow(net, mode="hydraulics", friction_model="nikuradse", use_numba=False, ambient_temperature=CONST["TG"],
                     tol_p=1e-10, tol_m=1e-10, max_iter_hyd=500)
    finally:
        _patch(None, rho)
    f = net.res_pipe["mdot_from_kg_per_s"].values / rho * 3600
    P = (net.res_junction["p_bar"].values + 1.01325) * 100           # absolute kPa
    off = 0.0 if prof == "legacy" else 101.325                         # engines report gauge (corrected) / as solved
    # the Demo's GB 50028 constant 1.27e10 is the rounded 16 P_n / (pi^2 3600^2) * 1e12 = 1.2675e10 (kPa, km, mm,
    # m3/h): rescale pandapipes' squared-pressure drops by 1.27e10 / exact to separate that rounding from the solve
    c_exact = 16.0 / np.pi ** 2 * 101325.0 / 3600.0 ** 2 * 1e12
    Ps = P[0]
    P_scaled = np.sqrt(np.maximum(Ps ** 2 - (Ps ** 2 - P ** 2) * (1.27e10 / c_exact), 0.0))
    return (float(np.max(np.abs(f - f_engine))), float(np.max(np.abs(P - off - P_engine))), float(np.max(np.abs(f_engine))),
            float(np.max(np.abs(P_scaled - off - P_engine))))


def heat_check(raw, m_engine, Ts_engine):
    """pandapipes demo-law heat SUPPLY network fed with the node balance of the engine's flows (t/h)."""
    import pandapipes as ppi
    from pandapipes.properties.fluids import _add_fluid_to_net, create_constant_fluid
    from iescore.ies134 import CONST
    pipeH = raw["pipeH"]
    n = raw["nodeH"].shape[0]
    fn, tn = pipeH[:, 1].astype(int) - 1, pipeH[:, 2].astype(int) - 1
    alive = np.isfinite(Ts_engine)                     # MH1-pruned nodes (NaN) and their pipes are out of service
    pipe_alive = alive[fn] & alive[tn]
    inflow = _incidence(n, fn, tn) @ m_engine           # t/h
    net = ppi.create_empty_network()
    fl = create_constant_fluid("demo_water", "liquid", density=CONST["rho_H"], viscosity=2.32e-4,
                               heat_capacity=CONST["cp"] * 1000)
    _add_fluid_to_net(net, fl)
    j = [ppi.create_junction(net, pn_bar=5.0, tfluid_k=393.15, in_service=bool(alive[i])) for i in range(n)]
    ppi.create_ext_grid(net, j[0], p_bar=5.0, t_k=393.15, type="pt")
    K, al = CONST["K_H"], CONST["alpha_H"]
    for k, row in enumerate(pipeH):
        L, Dm = row[3], row[4]
        lam = 0.11 * (K / Dm) ** 0.25
        ppi.create_pipe_from_parameters(net, j[fn[k]], j[tn[k]], length_km=L / 1000, inner_diameter_mm=Dm,
                                        outer_diameter_mm=Dm, k_mm=K, loss_coefficient=al * lam * L / (Dm / 1000),
                                        in_service=bool(pipe_alive[k]))
    for i in range(1, n):
        if not alive[i]:
            continue
        q = inflow[i]
        if q > 0:
            ppi.create_sink(net, j[i], mdot_kg_per_s=q / 3.6)
        elif q < 0:
            ppi.create_source(net, j[i], mdot_kg_per_s=-q / 3.6)
    _patch("heat", 0.0)
    try:
        ppi.pipeflow(net, mode="hydraulics", friction_model="nikuradse", use_numba=False, tol_p=1e-10, tol_m=1e-10,
                     max_iter_hyd=500)
    finally:
        _patch(None, 0.0)
    m = np.nan_to_num(net.res_pipe["mdot_from_kg_per_s"].values) * 3.6
    m[~pipe_alive] = 0.0
    return float(np.max(np.abs(m - m_engine))), float(np.max(np.abs(m_engine)))


def _init_pipes(profile, ref_npz, ies_npz):
    xc.single_thread_blas()
    from iescore import ies134
    _G.update(raw=ies134.load_legacy(), prof=profile, E={"ref": xc.load_npz(ref_npz)[0], "ies": xc.load_npz(ies_npz)[0]})


def pipes_row(r):
    out = {"row": r}
    for e, A in _G["E"].items():
        if A["status"][r] != 0:
            continue
        try:
            df, dP, fmax, dPs = gas_check(_G["raw"], _G["prof"], A["g_f"][r], A["g_P"][r])
            out[f"{e}_gas_df"], out[f"{e}_gas_dP"], out[f"{e}_gas_fmax"], out[f"{e}_gas_dP_const"] = df, dP, fmax, dPs
        except Exception as exc:
            out[f"{e}_gas_error"] = f"{type(exc).__name__}: {exc}"[:200]
        try:
            dm, mmax = heat_check(_G["raw"], A["h_m"][r], A["h_Ts"][r])
            out[f"{e}_heat_dm"], out[f"{e}_heat_mmax"] = dm, mmax
        except Exception as exc:
            out[f"{e}_heat_error"] = f"{type(exc).__name__}: {exc}"[:200]
    return out


def pipes_main(a):
    from iescore.slots import SlotPool
    import multiprocessing as mp
    D = xc.load_year_npz(a.npz)
    ts = np.array([str(t)[:16] for t in D["ts"]])
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1).tolist()
    t0 = time.time()
    slots = SlotPool(a.workers, need=1, wait_s=1800).acquire()
    try:
        with mp.get_context("spawn").Pool(slots.n, initializer=_init_pipes, initargs=(a.profile, a.ref, a.ies)) as pool:
            recs = pool.map(pipes_row, rows, chunksize=2)
    finally:
        slots.release()
    summ = {}
    for key in ("ref_gas_df", "ref_gas_dP", "ref_gas_dP_const", "ref_heat_dm", "ies_gas_df", "ies_gas_dP", "ies_gas_dP_const",
                "ies_heat_dm"):
        v = np.array([x.get(key, np.nan) for x in recs], float)
        ok = np.isfinite(v)
        if ok.any():
            i = int(np.nanargmax(v))
            summ[key] = {"n": int(ok.sum()), "max": float(v[i]), "ts_max": str(ts[recs[i]["row"]]),
                         "p50": float(np.nanpercentile(v, 50)), "p99": float(np.nanpercentile(v, 99))}
    errs = {str(ts[x["row"]]): {k: v for k, v in x.items() if k.endswith("error")} for x in recs
            if any(k.endswith("error") for k in x)}
    import pandapipes
    res = {"check": "pandapipes demo-law hydraulics", "profile": a.profile, "n_rows": len(rows), "summary": summ,
           "errors": errs, "units": {"gas_df": "m3/h", "gas_dP": "kPa", "gas_dP_const": "kPa (pandapipes drops rescaled to the Demo's 1.27e10)",
                     "heat_dm": "t/h"},
           "pandapipes_version": pandapipes.__version__, "wall_s": time.time() - t0,
           "records": [{**x, "ts": str(ts[x["row"]])} for x in recs]}
    Path(a.out).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: (v["max"], v["ts_max"]) for k, v in summ.items()}), len(errs), "rows with errors")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["electric", "pipes"])
    ap.add_argument("--npz", required=True)
    ap.add_argument("--topology")
    ap.add_argument("--wtpv")
    ap.add_argument("--profile")
    ap.add_argument("--ref", required=True)
    ap.add_argument("--ies", required=True)
    ap.add_argument("--rows")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args(argv)
    xc.single_thread_blas()
    (electric_main if a.kind == "electric" else pipes_main)(a)


if __name__ == "__main__":
    main()
