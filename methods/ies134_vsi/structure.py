#!/usr/bin/env python3
"""State/equation counts of the 2019 unified formulation mapped onto IES134 (R1 workspace).

Convention (2019 spec section 6.4, Liu 2016 / Honglin main.m): electric theta at non-slack buses,
V at PQ buses; gas nodal pressure Pi at all nodes except the pressure reference; heat/cold pipe flows
m (one per pipe = (N-1) + loops), supply/return temperatures Ts/Tr at every NON-SOURCE node.
Usage: python structure.py <legacy_ws.mat> <out.json>
"""
import json
import sys

import numpy as np
import scipy.io as sio


def net_counts(node, pipe, n_ref_types=(1,), src_types=(1, 2)):
    n = node.shape[0]; p = pipe.shape[0]
    typ = node[:, 1].astype(int)
    # connected-graph cycle rank
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    comp = n
    for f, t in pipe[:, 1:3].astype(int) - 1:
        rf, rt = find(f), find(t)
        if rf != rt:
            parent[rf] = rt; comp -= 1
    loops = p - n + comp
    n_src = int(np.isin(typ, src_types).sum())
    return {"nodes": n, "pipes": p, "components": comp, "loops": loops, "sources": n_src,
            "slack": int(np.isin(typ, n_ref_types).sum())}


def main():
    ws = sio.loadmat(sys.argv[1], squeeze_me=True, struct_as_record=False)
    Er = ws["E_results"]
    bt = np.asarray(Er.bus)[:, 1].astype(int)
    e = {"buses": len(bt), "ref": int((bt == 3).sum()), "pv": int((bt == 2).sum()), "pq": int((bt == 1).sum()),
         "branches": int(np.asarray(Er.branch).shape[0])}
    e["theta"] = e["buses"] - e["ref"]; e["V"] = e["pq"]
    nodeG = np.asarray(ws["nodeG"]); pipeG = np.asarray(ws["pipeG"])
    g = net_counts(np.c_[nodeG[:, 0], np.where(np.arange(len(nodeG)) == 0, 1, 4)], pipeG)
    g["Pi"] = g["nodes"] - 1
    h = net_counts(np.asarray(ws["nodeH"]), np.asarray(ws["pipeH"]))
    h["m"] = h["pipes"]; h["dphi_eq"] = h["nodes"] - 1; h["loop_eq"] = h["loops"]
    h["Ts"] = h["Tr"] = h["nodes"] - h["sources"]
    c = net_counts(np.asarray(ws["nodeC"]), np.asarray(ws["pipeC"]))
    c["m"] = c["pipes"]; c["Ts"] = c["Tr"] = c["nodes"] - c["sources"]
    tot_EGH = e["theta"] + e["V"] + g["Pi"] + h["m"] + h["Ts"] + h["Tr"]
    tot_EGHC = tot_EGH + c["m"] + c["Ts"] + c["Tr"]
    out = {"electric": e, "gas": g, "heat": h, "cold": c,
           "decomposition_EGH": f"{e['theta']}th + {e['V']}V + {g['Pi']}Pi + {h['m']}m + {h['Ts']}Ts + {h['Tr']}Tr = {tot_EGH}",
           "decomposition_EGHC": f"{tot_EGH} + cold {c['m']}m + {c['Ts']}Ts + {c['Tr']}Tr = {tot_EGHC}",
           "J_r_order": e["V"], "J_R_order": e["V"],
           "check_heat_m_eq": h["m"] == (h["nodes"] - 1) + h["loops"],
           "check_cold_m_eq": c["m"] == (c["nodes"] - 1) + c["loops"]}
    json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
