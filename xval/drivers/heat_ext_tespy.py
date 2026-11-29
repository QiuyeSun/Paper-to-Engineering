"""TESPy 0.11.3 side of the S6 heat gates (policy run setting 'tespy'): solve a neutral xcase as a closed
supply/return district-heating loop, unmodified TESPy, constant-property water.

Run with the external env's interpreter (ai4r-ies-xval on k4080-ts), never with the engine's:
    <xval-python> -I heat_ext_tespy.py <spec.json> <out.json>
spec: {"case_file": path, "state_id": id, "K_mode": "file" | "override" | "shifrinson" | "none", "K_override": [...],
       "rho": float | null}  or  {"xcase_file": path};  options: "friction": "zeta" (default: the given K) | "darcy"
       (TESPy's own Darcy-Weisbach law with ks, L, D and the fluid viscosity "viscosity_Pa_s"), "slack_mode"
       ("pin" | "mix"; default from the xcase slack convention), "min_iter" (12), "max_iter" (200), "max_flips" (12).
Standard library + numpy + TESPy (rule R7: reads the neutral case JSON, never engine code).

Component mapping (one TESPy component per element, SI units; xsolvers scouting tespy_driver.py, critic step 4):
  pipe k (supply and return copy)  SimpleHeatExchanger with zeta_d4 = K pi^2 rho / 8 (p_in - p_out = K m|m| at
                                   v = 1/rho) and UA = decay_kgs cp 1000 / mass_factor, Tamb = Ta
                                   (m cp (T_in - T_out) = UA LMTD <=> theta_out = theta_in exp(-UA / (m cp)));
  node                             Merge (several inflows) + Splitter (several outflows); the central connection
                                   carries the node state;
  load (phi > 0)                   supply node -> SimpleHeatExchanger(Q = -s phi, T_out = To) -> return node
                                   (its outlet mixes with the return inflows: load_return 'mix');
  fixed-power source (phi < 0)     return node -> SimpleHeatExchanger(Q = -s phi, T_out = Ts_set) -> supply node
                                   (mixes with any supply inflow);
  slack                            return node -> heater(T_out = Ts_set) -> CycleCloser -> supply node (p fixed);
                                   'pin': supply water arriving at the slack is routed through free valves into the
                                   heater inlet merge (reheated to Ts_set), the loop pressure restored by
                                   Ref(p_arrival = p_slack_supply); 'mix': arriving water mixes with the heater
                                   output; without supply inflow both coincide.
Flow directions (TESPy components are directed) come from a flip-on-negative-flow loop, never from the engine: the
first guess is the sign of the linear-resistance estimate (heat_ext_common.linear_estimate, no reference magnitude),
then every pipe whose solved flow is negative is flipped and the network is solved again, until no pipe flows
against its assumed direction (or max_flips rounds; the record then says so).
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
import warnings

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heat_ext_common as hc  # noqa: E402


def _build_and_solve(xc, direction, rho, slack_mode, min_iter, max_iter, friction, viscosity, p_sup=3.0e6,
                     p_ret=1.0e6):
    from tespy.components import CycleCloser, Merge, SimpleHeatExchanger, Splitter, Valve
    from tespy.connections import Connection, Ref
    from tespy.networks import Network
    from tespy.tools.fluid_properties.wrappers import IncompressibleFluidWrapper

    s = 1.0 if xc["mode"] == "heat" else -1.0
    cp = xc["cp_kJ"] * 1000.0
    Ta_K, Ts_K, To_K = xc["Ta_C"] + 273.15, xc["Ts_set_C"] + 273.15, xc["To_C"] + 273.15
    nn, npipe = len(xc["nodes"]), len(xc["pipes"])
    direction = np.where(np.asarray(direction, float) >= 0, 1, -1)
    slack = int(xc["slack"])
    role = [nd["role"] for nd in xc["nodes"]]
    phi = np.array([nd["phi_MW"] for nd in xc["nodes"]], float) * 1e6

    nw = Network(iterinfo=False)
    nw.units.set_defaults(temperature="K", pressure="Pa", enthalpy="J/kg", heat="W", power="W", mass_flow="kg/s")
    Tgrid = np.linspace(200.0, 450.0, 6)
    fluid_kwargs = {"temperature_data": Tgrid, "heat_capacity_data": np.full(6, cp), "density_data": np.full(6, rho),
                    "viscosity_data": np.full(6, viscosity)}
    up = np.empty(npipe, int)
    dn = np.empty(npipe, int)
    sup, ret = [], []
    for k, p in enumerate(xc["pipes"]):
        up[k], dn[k] = (p["f"], p["t"]) if direction[k] > 0 else (p["t"], p["f"])
        UA = p["decay_kgs"] * cp / xc["mass_factor"]
        for lst, tag in ((sup, "S"), (ret, "R")):
            hx = SimpleHeatExchanger(f"{tag}{k}")
            if friction == "darcy":
                hx.set_attr(L=p["L_m"], ks=p["rough_mm"] / 1000.0, D=p["D_mm"] / 1000.0, UA=UA, Tamb=Ta_K)
            else:
                hx.set_attr(zeta_d4=p["K"] * np.pi ** 2 * rho / 8.0, UA=UA, Tamb=Ta_K)
            lst.append(hx)
    s_in = {i: [] for i in range(nn)}
    s_out = {i: [] for i in range(nn)}
    r_in = {i: [] for i in range(nn)}
    r_out = {i: [] for i in range(nn)}
    for k in range(npipe):
        s_out[up[k]].append((sup[k], "in1"))
        s_in[dn[k]].append((sup[k], "out1"))
        r_out[dn[k]].append((ret[k], "in1"))       # the return copy flows dn -> up
        r_in[up[k]].append((ret[k], "out1"))
    cons, heaters = {}, {}
    for i in range(nn):
        if i == slack:
            continue
        if role[i] == "load":
            c = SimpleHeatExchanger(f"load{i}")
            c.set_attr(Q=-s * phi[i])
            cons[i] = c
            s_out[i].append((c, "in1"))
            r_in[i].append((c, "out1"))
        elif role[i] == "source":
            h = SimpleHeatExchanger(f"src{i}")
            h.set_attr(Q=-s * phi[i])
            heaters[i] = h
            r_out[i].append((h, "in1"))
            s_in[i].append((h, "out1"))
    hs = SimpleHeatExchanger("slack_heater")
    cc = CycleCloser("cycle_closer")
    conns = []
    if slack_mode == "pin" and s_in[slack]:
        arrivals = list(s_in[slack])
        s_in[slack] = []
        valves = []
        for j, ep in enumerate(arrivals):
            v = Valve(f"slack_arrival_valve{j}")
            conns.append(Connection(ep[0], ep[1], v, "in1", label=f"arr{j}"))
            valves.append(v)
        merge_inputs = [(v, "out1") for v in valves]
        special = "pin"
    else:
        merge_inputs = []
        special = "mix" if s_in[slack] else "no_supply_inflow"
    r_out[slack].append(("__intake__", None))
    s_in[slack].append(("__cc__", None))
    central_s, central_r = {}, {}

    def wire(i, ins, outs, side):
        merge = Merge(f"{side}M{i}", num_in=len(ins)) if len(ins) > 1 else None
        split = Splitter(f"{side}X{i}", num_out=len(outs)) if len(outs) > 1 else None
        a = (merge, "out1") if merge else ins[0]
        b = (split, "in1") if split else outs[0]
        if merge:
            for j, ep in enumerate(ins):
                conns.append(("defer", ep, (merge, f"in{j + 1}"), f"{side}{i}_in{j}"))
        if split:
            for j, ep in enumerate(outs):
                conns.append(("defer", (split, f"out{j + 1}"), ep, f"{side}{i}_out{j}"))
        conns.append(("defer", a, b, f"{side}{i}_node"))
        return f"{side}{i}_node"

    for i in range(nn):
        if not s_in[i] or not s_out[i]:
            raise ValueError(f"supply node {xc['nodes'][i]['label']} has no inflow or no outflow in the assumed "
                             "directions")
        if not r_in[i] or not r_out[i]:
            raise ValueError(f"return node {xc['nodes'][i]['label']} has no inflow or no outflow in the assumed "
                             "directions")
        central_s[i] = wire(i, s_in[i], s_out[i], "s")
        central_r[i] = wire(i, r_in[i], r_out[i], "r")
    if special == "pin":
        hm = Merge("slack_heater_merge", num_in=1 + len(merge_inputs))
        heater_in_ep = (hm, "in1")
        for j, ep in enumerate(merge_inputs):
            conns.append(("defer", ep, (hm, f"in{j + 2}"), f"slack_merge_in{j + 2}"))
        conns.append(("defer", (hm, "out1"), (hs, "in1"), "slack_heater_in"))
    else:
        heater_in_ep = (hs, "in1")
    conns.append(("defer", (hs, "out1"), (cc, "in1"), "slack_heater_out"))

    def resolve(ep):
        if ep[0] == "__cc__":
            return (cc, "out1")
        if ep[0] == "__intake__":
            return heater_in_ep
        return ep

    built = {}
    for item in conns:
        if isinstance(item, Connection):
            built[item.label] = item
            continue
        _, a, b, label = item
        a2, b2 = resolve(a), resolve(b)
        built[label] = Connection(a2[0], a2[1], b2[0], b2[1], label=label)
    nw.add_conns(*built.values())
    c_cc = [c for c in built.values() if c.source is cc][0]
    c_cc.set_attr(p=p_sup, T=Ts_K, fluid={"w": 1}, fluid_engines={"w": IncompressibleFluidWrapper},
                  fluid_wrapper_kwargs={"w": fluid_kwargs})
    if special == "pin":
        c_int = [c for c in built.values() if c.target is hm and c.target_id == "in1"][0]
    else:
        c_int = [c for c in built.values() if c.target is hs][0]
    c_int.set_attr(p=p_ret)
    c_hout = [c for c in built.values() if c.source is hs][0]
    for c in cons.values():
        [x for x in built.values() if x.source is c][0].set_attr(T=To_K)
    for h in heaters.values():
        [x for x in built.values() if x.source is h][0].set_attr(T=Ts_K)
    if special == "pin":
        for j in range(len(merge_inputs)):
            built[f"arr{j}"].set_attr(p=Ref(c_cc, 1, 0))
    # starting values: |linear-resistance estimate| per pipe (no reference magnitude), uniform temperatures
    m_guess = np.maximum(np.abs(hc.linear_estimate(xc)), 0.05)
    for c in built.values():
        c.set_attr(m0=10.0)
    for k in range(npipe):
        for c in built.values():
            if c.target is sup[k] or c.source is sup[k] or c.target is ret[k] or c.source is ret[k]:
                c.set_attr(m0=float(m_guess[k]))
    sup_set = set(id(x) for x in sup)
    for c in built.values():
        on_supply = (id(c.source) in sup_set or id(c.target) in sup_set
                     or (c.label.startswith("s") and not c.label.startswith("slack")) or c.label.startswith("arr")
                     or c.source is cc or c.source is hs or any(c.source is h for h in heaters.values())
                     or any(c.target is x for x in cons.values()))
        c.set_attr(T0=(Ts_K - 0.5 * s) if on_supply else (To_K + 0.1 * s), p0=p_sup if on_supply else p_ret)
    import logging
    msgs = []

    class _Keep(logging.Handler):
        def emit(self, rec):
            if len(msgs) < 200:
                msgs.append(f"{rec.levelname}: {rec.getMessage()}"[:300])
    lg = logging.getLogger("TESPyLogger")
    h = _Keep(level=logging.WARNING)
    lg.addHandler(h)
    t0 = time.perf_counter()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            nw.solve("design", min_iter=min_iter, max_iter=max_iter, print_results=False)
    finally:
        lg.removeHandler(h)
    wall = time.perf_counter() - t0
    prob = nw.problem
    hist = [float(x) for x in np.asarray(prob.residual_history, float)]
    # scaled residual at the returned state (TESPy's own measure, re-evaluated after the last update)
    final_scaled, final_unscaled, final_err = None, None, None
    try:
        prob._solve_equations(residual_only=True)
        final_scaled = float(np.max(prob.scaled_residual()))
        final_unscaled = float(np.max(np.abs(prob.residual)))
    except Exception as e:  # noqa: BLE001 - reported, the history value is used then
        final_err = repr(e)
    m = np.array([direction[k] * [x for x in built.values() if x.target is sup[k]][0].m.val_SI for k in range(npipe)])
    m_ret = np.array([direction[k] * [x for x in built.values() if x.target is ret[k]][0].m.val_SI
                      for k in range(npipe)])
    Ts = np.array([built[central_s[i]].T.val_SI - 273.15 for i in range(nn)])
    Tr = np.array([built[central_r[i]].T.val_SI - 273.15 for i in range(nn)])
    p_s = np.array([built[central_s[i]].p.val_SI for i in range(nn)])
    if special == "pin":
        Ts[slack] = c_hout.T.val_SI - 273.15          # the slack node state = the station outlet
        p_s[slack] = c_cc.p.val_SI
    arr_m = sum(built[f"arr{j}"].m.val_SI for j in range(len(merge_inputs))) if special == "pin" else 0.0
    inj = c_hout.m.val_SI - arr_m
    neg = [k for k in range(npipe) if [x for x in built.values() if x.target is sup[k]][0].m.val_SI < 0]
    return {"status": int(getattr(nw, "status", -1)), "wall_s": wall, "slack_topology": special,
            "n_connections": len(built), "iterations": int(getattr(prob, "iter", -1)) + 1,
            "residual_history_tail": hist[-6:], "scaled_residual_history_last": hist[-1] if hist else None,
            "scaled_residual_final": final_scaled, "unscaled_residual_final_max": final_unscaled,
            "final_residual_error": final_err,
            "m": m, "Ts": Ts, "Tr": Tr, "p_supply_Pa": p_s, "m_return_mirror_maxdiff": float(np.max(np.abs(m_ret - m))),
            "slack_heater_Q_MW": float(s * hs.Q.val_SI / 1e6),
            "slack_nodal_MW": float(s * cp * inj * (xc["Ts_set_C"] - Tr[slack]) / 1e6),
            "slack_injection_kg_s": float(inj), "slack_arrivals_kg_s": float(arr_m),
            "negative_flow_pipes": neg, "tespy_log_warnings": sorted(set(msgs))[:20], "n_tespy_log_warnings": len(msgs)}


def solve(xc, rho, slack_mode=None, min_iter=12, max_iter=200, max_flips=12, friction="zeta", viscosity=3.0e-4):
    """Flip-on-negative-flow loop around _build_and_solve; returns the last solve plus the direction history."""
    if slack_mode is None:
        slack_mode = "mix" if xc["slack_convention"] == "mix" else "pin"
    d = np.where(hc.linear_estimate(xc) >= 0, 1, -1)
    history = []
    res = None
    for rnd in range(max_flips + 1):
        res = _build_and_solve(xc, d, rho, slack_mode, min_iter, max_iter, friction, viscosity)
        history.append({"round": rnd, "assumed_against_orientation": [xc["pipes"][k]["label"] for k in
                                                                       np.where(d < 0)[0]],
                        "negative_flow_pipes": [xc["pipes"][k]["label"] for k in res["negative_flow_pipes"]],
                        "status": res["status"], "iterations": res["iterations"],
                        "scaled_residual_final": res["scaled_residual_final"]})
        if not res["negative_flow_pipes"]:
            break
        for k in res["negative_flow_pipes"]:
            d[k] = -d[k]
    res["directions_converged"] = not res["negative_flow_pipes"]
    res["flip_history"] = history
    res["directions"] = d.tolist()
    res["slack_mode_requested"] = slack_mode
    return res


def main(argv):
    spec_path, out_path = argv[1], argv[2]
    spec = hc.load_json(spec_path)
    out = {"adapter": os.path.abspath(__file__), "adapter_sha256": hc.sha256_file(__file__),
           "common_sha256": hc.sha256_file(hc.__file__), "spec_sha256": hc.sha256_file(spec_path),
           "python": sys.version.split()[0], "executable": sys.executable}
    try:
        import tespy
        out["tespy_version"] = tespy.__version__
        if "xcase_file" in spec:
            xc = hc.load_json(spec["xcase_file"])
            out["input_sha256"] = hc.sha256_file(spec["xcase_file"])
        else:
            doc = hc.load_json(spec["case_file"])
            out["input_sha256"] = hc.sha256_file(spec["case_file"])
            xc = hc.case_to_xcase(doc, spec["state_id"], spec.get("K_mode", "file"), spec.get("K_override"),
                                  spec.get("rho"))
        rho = float(spec.get("rho") or xc["rho"])
        out["K_sha256"] = hc.sha256_array([p["K"] for p in xc["pipes"]])
        out["n_nodes"], out["n_pipes"], out["n_loops"] = len(xc["nodes"]), len(xc["pipes"]), hc.n_loops(xc)
        r = solve(xc, rho, spec.get("slack_mode"), int(spec.get("min_iter", 12)), int(spec.get("max_iter", 200)),
                  int(spec.get("max_flips", 12)), spec.get("friction", "zeta"), float(spec.get("viscosity_Pa_s", 3.0e-4)))
        out.update(r)
        out["rho"] = rho
        out["friction"] = spec.get("friction", "zeta")
        out["node_labels"] = [nd["label"] for nd in xc["nodes"]]
        out["pipe_labels"] = [p["label"] for p in xc["pipes"]]
        if out["friction"] == "zeta":
            out["declared_residuals"] = hc.declared_residuals(xc, r["m"], r["Ts"], r["Tr"], r["p_supply_Pa"])
        out["ok"] = True
    except Exception as e:  # noqa: BLE001 - the harness side reads the error
        out["ok"] = False
        out["error"] = repr(e)
        out["traceback"] = traceback.format_exc()[-4000:]
    hc.dump_json(out, out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
