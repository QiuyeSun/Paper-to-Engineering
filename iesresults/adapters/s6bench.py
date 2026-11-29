"""S6 benchmark case files (format 'ai4r-s6-benchmark-case' v1, cases/benchmarks/**) -> iescore cases, so that a
benchmark state solved by iescore can be packaged with :mod:`iesresults.adapters.iescore_result`.

Supported (what iescore can solve as stated in the file):
  heat      model.heat.regulation 'hydraulic_solve' with a flow-independent resistance: per-pipe
            K_frozen_Pa_s2_kg2 (friction 'fixed_K', alpha not applied) or friction_law 'shifrinson_rough'
            (per-pipe rough_mm, alpha = local_loss_alpha_dimless); loads load_MW, the state's fixed injections and the
            slack's supply temperature; U = lambda_W_mK / (pi D) or 1 / (R_mK_W pi D)
  electric  network.electric.format 'matpower_v2' (bus_matpower / gen_matpower / branch_matpower)
Refused with the reason (NotImplementedError; the reasons as the files trigger them, checked 2026-10-29):
  wgu101_gs1..3             carriers ['gas']: the WGU gas model (compressors, fixed-pressure sources) is not an iescore case
  wgu101_hs1                heat regulation 'quality_prescribed_pipe_flows' (iescore solves hydraulic_solve only)
  wgu101_hs2, hs3,          heat regulation 'quality_prescribed_node_withdrawals'
  pandapipes_heat_delta_2sinks
  barry_liu2016_paper       heat friction 'not_published' (neither frozen per pipe nor shifrinson_rough); its electric
                            data format (not matpower_v2) would be refused next

The case states the profile conventions its answers depend on (meta.profile_requirements: exact mass factor, the
file's load_return, sink slack at To); :func:`benchmark_profile` returns a matching iescore profile.
Element ids: str(node id) and str(pipe id) of the benchmark file; electric buses 'bus<number>'.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .._paths import ensure_iescore

ensure_iescore()

FORMAT = "ai4r-s6-benchmark-case"


def load_benchmark(path) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT or int(doc.get("format_version", 0)) != 1:
        raise ValueError(f"{path}: not an {FORMAT} v1 file")
    return doc


def _const(doc, name):
    for c in doc.get("constants", []):
        if c.get("name") == name:
            return c.get("value")
    return None


def _state(doc, state_id):
    states = doc.get("states", [])
    if not states:
        raise ValueError("the benchmark file has no state")
    if state_id is None:
        return states[0]
    for s in states:
        if s.get("state_id") == state_id:
            return s
    raise KeyError(f"state {state_id!r} not in {[s.get('state_id') for s in states]}")


def _heat_net(doc, state):
    import numpy as np
    from iescore.thermal import ThermalNet
    h, mdl = doc["network"]["heat"], doc["model"]["heat"]
    if mdl.get("regulation") != "hydraulic_solve":
        raise NotImplementedError(f"heat regulation {mdl.get('regulation')!r}: iescore solves hydraulic_solve only")
    pipes, nodes = h["pipes"], h["nodes"]
    nid = {n["id"]: i for i, n in enumerate(nodes)}
    D = np.array([p["D_mm"] if "D_mm" in p else 1000.0 * p["D_m"] for p in pipes], float)
    lam = []
    for p in pipes:
        if "lambda_W_mK" in p:
            lam.append(float(p["lambda_W_mK"]))
        elif "R_mK_W" in p:
            lam.append(1.0 / float(p["R_mK_W"]))
        else:
            raise NotImplementedError(f"pipe {p['id']}: no heat-loss coefficient (lambda_W_mK or R_mK_W)")
    U = np.array(lam) / (math.pi * D / 1000.0)
    b = state["boundary"]
    phi = np.array([float(n.get("load_MW", 0.0) or 0.0) for n in nodes])
    for inj in b.get("heat_fixed_injection", []):
        phi[nid[inj["node"]]] -= float(inj["injection_MW"])
    slack = nid[b.get("slack_node", mdl.get("slack_node"))]
    phi[slack] = 0.0
    Ts = mdl.get("Ts_supply_C")
    for t in b.get("heat_fixed_Ts", []):
        if nid[t["node"]] == slack:
            Ts = t["Ts_C"]
    rho = mdl.get("rho_kg_m3") or _const(doc, "density_kg_m3") or _const(doc, "rho_kg_m3")
    alpha = float(mdl.get("local_loss_alpha_dimless") or 0.0)
    kw = {}
    if all("K_frozen_Pa_s2_kg2" in p for p in pipes):
        kw.update(friction="fixed_K", K_fixed=np.array([p["K_frozen_Pa_s2_kg2"] for p in pipes], float), alpha=0.0,
                  rough_mm=0.0)
        friction_note = "fixed_K (K_frozen_Pa_s2_kg2 per pipe, used as given)"
    elif mdl.get("friction_law") == "shifrinson_rough" and all("rough_mm" in p for p in pipes):
        kw.update(rough_mm=np.array([p["rough_mm"] for p in pipes], float), alpha=alpha)
        friction_note = "shifrinson (per-pipe rough_mm, alpha from the file)"
    else:
        raise NotImplementedError(f"heat friction {mdl.get('friction_law')!r} is neither frozen per pipe nor shifrinson_rough")
    sc = mdl.get("slack_convention", "pin")
    slack_mode = "mix" if sc == "mix" else "pin"
    lr = mdl.get("load_return", "fixed")
    if lr not in ("fixed", "mix"):
        raise NotImplementedError(f"load_return {lr!r}")
    net = ThermalNet(fn=[nid[p["from"]] for p in pipes], tn=[nid[p["to"]] for p in pipes],
                     L_m=[p["L_m"] for p in pipes], D_mm=D, U=U, slack=slack, phi=phi, Ts_set=float(Ts),
                     To=float(mdl["To_load_C"]), Ta=float(mdl["Ta_C"]), cp=float(mdl["cp_J_kgK"]) / 1000.0,
                     rho=float(rho if rho is not None else 1000.0), mode="heat", load_return=lr, slack_mode=slack_mode,
                     node_labels=[str(n["id"]) for n in nodes], pipe_labels=[str(p["id"]) for p in pipes], **kw)
    return net, {"friction": friction_note, "load_return": lr, "slack_mode": slack_mode}


def _electric_net(doc):
    import numpy as np
    from iescore.electric import ElectricNet
    e = doc["network"]["electric"]
    if e.get("format") != "matpower_v2":
        raise NotImplementedError(f"electric data format {e.get('format')!r}: only matpower_v2 is converted")
    bus = np.array(e["bus_matpower"], float)
    return ElectricNet(float(e["base_MVA"]), bus, np.array(e["gen_matpower"], float), np.array(e["branch_matpower"], float),
                       bus_labels=[f"bus{int(b)}" for b in bus[:, 0]])


def case_from_benchmark(doc_or_path, state_id=None):
    """(MultiEnergyCase, notes) of one state of a benchmark file; NotImplementedError when iescore cannot solve it."""
    from iescore.system import MultiEnergyCase
    doc = load_benchmark(doc_or_path) if not isinstance(doc_or_path, dict) else doc_or_path
    state = _state(doc, state_id)
    carriers = set(doc.get("carriers", []))
    unsupported = carriers - {"heat", "electric"}
    if unsupported:
        raise NotImplementedError(f"carriers {sorted(unsupported)}: the S6 gas benchmarks (compressors, fixed-pressure "
                                  "sources) are not iescore cases")
    notes = {"case_id": doc.get("case_id"), "state_id": state.get("state_id")}
    heat = electric = None
    if "heat" in carriers:
        heat, hn = _heat_net(doc, state)
        notes.update(hn)
    if "electric" in carriers:
        electric = _electric_net(doc)
    req = {}
    if heat is not None:
        req = {"thermal_mass_factor": 1.0, "load_return": heat.load_return, "sink_slack_Tr_C": None}
    meta = {"status": "external-benchmark", "benchmark": doc.get("case_id"), "state_id": state.get("state_id"),
            "profile_requirements": req} if req else {"benchmark": doc.get("case_id"), "state_id": state.get("state_id")}
    case = MultiEnergyCase(name=str(doc.get("case_id")), electric=electric, heat=heat, meta=meta)
    return case, notes


def benchmark_profile(case):
    """An iescore profile that satisfies the case's profile requirements (exact mass factor, its load_return)."""
    from iescore.profiles import get_profile
    req = (case.meta or {}).get("profile_requirements") or {}
    prof = get_profile("corrected")
    if req:
        mod = prof.with_(thermal_mass_factor=float(req["thermal_mass_factor"]), load_return=req["load_return"],
                         sink_slack_Tr=None)
        if mod != prof:
            prof = mod.with_(name=f"corrected+load_return={req['load_return']}")
    return prof
