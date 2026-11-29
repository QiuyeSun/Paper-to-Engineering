"""Build static/v2/data/ies134_topo.json: IES134 networks (electric, gas, heat, cold) with a 2-D layout and the
iescore Newton reference solution of the batch kit case (base case), for the v2 topology view.

usage: python build_ies134_topo.py RESULTS_CSV CASE_JSON OUT_JSON
"""
import csv, json, sys, math
from collections import defaultdict
import networkx as nx

res_csv, case_json, out_json = sys.argv[1:4]
case = json.load(open(case_json))
vals = defaultdict(dict)  # (carrier, local_id) -> {quantity: value}
for r in csv.DictReader(open(res_csv)):
    try:
        v = float(r["value"])
    except ValueError:
        v = r["value"]
    vals[(r["carrier"], r["local_id"], r["global_id"])][r["quantity"]] = v

def lookup(carrier, label):
    for (c, lid, gid), q in vals.items():
        if c == carrier and gid == label:
            return q
    return {}

idx = defaultdict(dict)
for (c, lid, gid), q in vals.items():
    idx[c][gid] = q

def layout(nodes, edges, seed):
    g = nx.Graph()
    g.add_nodes_from(nodes)
    g.add_edges_from(edges)
    try:
        pos = nx.kamada_kawai_layout(g)
    except Exception:
        pos = nx.spring_layout(g, seed=seed)
    xs = [p[0] for p in pos.values()]; ys = [p[1] for p in pos.values()]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    sx = (x1 - x0) or 1; sy = (y1 - y0) or 1
    return {n: (round((p[0] - x0) / sx, 4), round((p[1] - y0) / sy, 4)) for n, p in pos.items()}

def r6(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else (round(x, 6) if isinstance(x, float) else x)

out = {"source": "iescore Newton reference, batch kit case case_ies134_abc1.json (base case)", "networks": {}}

# electric
e = case["electric"]
bus = e["bus"]; br = e["branch"]
blab = e.get("bus_labels") or [f"N{int(b[0])}" for b in bus]
brlab = e.get("branch_labels") or [f"E{i+1}" for i in range(len(br))]
id2lab = {int(b[0]): blab[i] for i, b in enumerate(bus)}
E = [(id2lab[int(b[0])], id2lab[int(b[1])]) for b in br if (len(b) < 11 or b[10] != 0)]
pos = layout(blab, E, 1)
nodes = []
for i, b in enumerate(bus):
    lab = blab[i]; q = idx["electric"].get(lab, {})
    nodes.append({"id": lab, "x": pos[lab][0], "y": pos[lab][1], "type": int(b[1]),
                  "Vm": r6(q.get("Vm")), "Va": r6(q.get("Va")), "Pd": r6(q.get("Pd")), "Qd": r6(q.get("Qd")), "Pg": r6(q.get("Pg"))})
edges = []
for i, b in enumerate(br):
    lab = brlab[i]; q = idx["electric"].get(lab, {})
    edges.append({"id": lab, "f": id2lab[int(b[0])], "t": id2lab[int(b[1])], "on": not (len(b) >= 11 and b[10] == 0),
                  "Pf": r6(q.get("Pf")), "Qf": r6(q.get("Qf")), "Ploss": r6(q.get("Ploss"))})
out["networks"]["electric"] = {"nodes": nodes, "edges": edges, "node_q": "Vm", "edge_q": "Pf"}

def pipenet(name, key, node_qs, edge_qs, nq, eq):
    net = case[key]
    nl = [n["label"] for n in net["nodes"]]
    P = net["pipes"]
    pos = layout(nl, [(nl[p["from"]], nl[p["to"]]) for p in P], 2)
    nodes = []
    for i, n in enumerate(net["nodes"]):
        q = idx[name].get(n["label"], {})
        d = {"id": n["label"], "x": pos[n["label"]][0], "y": pos[n["label"]][1]}
        for k in node_qs:
            d[k] = r6(q.get(k))
        nodes.append(d)
    edges = []
    for p in P:
        q = idx[name].get(p["label"], {})
        d = {"id": p["label"], "f": nl[p["from"]], "t": nl[p["to"]], "L_m": p.get("L_m"), "D_mm": p.get("D_mm")}
        for k in edge_qs:
            d["flow" if k == "f" else k] = r6(q.get(k))  # gas flow is "f" in results.csv; keep "f" for the from-node
        edges.append(d)
    out["networks"][name] = {"nodes": nodes, "edges": edges, "node_q": nq, "edge_q": eq}

pipenet("gas", "gas", ["P_gauge", "load", "supply"], ["f"], "P_gauge", "flow")
pipenet("heat", "heat", ["Ts", "Tr", "phi"], ["m_kgs", "heat_loss_supply"], "Ts", "m_kgs")
pipenet("cold", "cold", ["Ts", "Tr", "phi"], ["m_kgs"], "Ts", "m_kgs")
dev = case.get("devices") or {}
out["devices"] = {k: v for k, v in dev.items()}
out["coupling"] = idx.get("coupling", {})
json.dump(out, open(out_json, "w"), ensure_ascii=False, separators=(",", ":"))
print({k: (len(v["nodes"]), len(v["edges"])) for k, v in out["networks"].items()})
