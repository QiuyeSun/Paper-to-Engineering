"""Lay out the IES134 viewer like the paper's appendix figures B1-B4 (Sun et al., 电力系统自动化).

    python paper_layout_ies134.py PAPER_PDF TOPO_JSON        (needs PyMuPDF; updates TOPO_JSON in place)

The figures are vector graphics.  Per network page: node shapes (filled dots and bus bars in the network colour),
wire segments (stroked lines in the network colour) and the text labels N<i> / E<i> (G, H, C).  Each label N<i> is
matched to the nearest unclaimed shape; each edge is routed through the wire graph from its from-node shape to its
to-node shape (shortest path not passing other node shapes, preferring the path closest to the edge's own label).
Writes per node x, y (0..1 in the figure box, aspect kept in network["aspect"]) and per edge "pts" (polyline).
Edges without a wire path get an orthogonal L route.
"""
from __future__ import annotations

import heapq
import json
import math
import re
import sys
from collections import defaultdict

import pymupdf

PAGES = {"electric": 14, "gas": 17, "heat": 20, "cold": 23}          # 0-based page index
COL = {"electric": (0.09, 0.02, 0.73), "gas": (0.0, 0.69, 0.31), "heat": (0.75, 0.0, 0.0), "cold": (0.01, 0.63, 0.74)}
ALT = {"electric": [(0.0, 0.04, 1.0)]}   # load nodes with PV drawn in a brighter blue
EPFX = {"electric": "E", "gas": "G", "heat": "H", "cold": "C"}
TOL = 1.6


def near(c, ref, t=0.06):
    return c is not None and len(c) == 3 and all(abs(a - b) < t for a, b in zip(c, ref))


def extract(page, col, epfx, alt=()):
    words = page.get_text("words")
    cap = min((w[1] for w in words if w[4].startswith("Fig.") or w[4] == "图B1" or re.match(r"图B\d", w[4])), default=page.rect.height)
    ylim = min([w[1] for w in words if w[4] == "Fig."] or [cap])
    shapes, segs = [], []
    for d in page.get_drawings():
        r = d["rect"]
        if r.y0 > ylim:
            continue
        kinds = "".join(i[0] for i in d["items"])
        fill, stroke = d.get("fill"), d.get("color")
        if kinds.startswith("cccc") and (near(fill, col) or any(near(fill, c) for c in alt)) and r.width < 9:
            shapes.append({"kind": "dot", "rect": (r.x0, r.y0, r.x1, r.y1)})
        elif (kinds == "re" or set(kinds) == {"l"}) and d.get("type") == "f" and near(fill, col) and (r.width < 4 or r.height < 4) and max(r.width, r.height) > 4:
            shapes.append({"kind": "bar", "rect": (r.x0, r.y0, r.x1, r.y1)})
        elif set(kinds) == {"l"} and d.get("type") == "s" and near(stroke, col):
            for it in d["items"]:
                p, q = it[1], it[2]
                segs.append(((p.x, p.y), (q.x, q.y)))
    labels = defaultdict(list)
    for w in words:
        if w[1] > ylim:
            continue
        m = re.fullmatch(r"(N\d+|%s\d+)" % epfx, w[4])
        if m:
            labels[w[4]].append(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2, w))
    return shapes, segs, labels, ylim


def rect_dist(pt, r):
    dx = max(r[0] - pt[0], 0, pt[0] - r[2])
    dy = max(r[1] - pt[1], 0, pt[1] - r[3])
    return math.hypot(dx, dy)


def center(r):
    return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


def match_nodes(node_ids, shapes, labels):
    """Greedy global assignment label -> shape by distance."""
    cand = []
    for nid in node_ids:
        for (x, y, w) in labels.get(nid, []):
            for si, s in enumerate(shapes):
                d = rect_dist((x, y), s["rect"])
                if d < 30:
                    cand.append((d, nid, si))
    cand.sort()
    got, used = {}, set()
    for d, nid, si in cand:
        if nid in got or si in used:
            continue
        got[nid] = si
        used.add(si)
    return got


def split_at_shapes(segs, shapes):
    """A wire drawn straight through a bus bar or dot gets a vertex there, so the shape becomes a terminal."""
    out = []
    for a, b in segs:
        cuts = []
        L = math.dist(a, b)
        if L < 1e-6:
            continue
        for s in shapes:
            r = s["rect"]
            c = center(r)
            t = ((c[0] - a[0]) * (b[0] - a[0]) + (c[1] - a[1]) * (b[1] - a[1])) / (L * L)
            if not 0.0 < t < 1.0:
                continue
            q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            if rect_dist(q, r) <= 1.2:
                cuts.append((t, q))
        prev = a
        for t, q in sorted(cuts):
            out.append((prev, q))
            prev = q
        out.append((prev, b))
    return out


def build_graph(segs, shapes):
    segs = split_at_shapes(segs, shapes)
    pts, idx = [], {}

    def pid(p):
        key = (round(p[0] / TOL), round(p[1] / TOL))
        for dk in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
            k = (key[0] + dk[0], key[1] + dk[1])
            if k in idx and math.dist(pts[idx[k]], p) <= TOL:
                return idx[k]
        idx[key] = len(pts)
        pts.append(p)
        return idx[key]

    adj = defaultdict(set)
    for a, b in segs:
        i, j = pid(a), pid(b)
        if i != j:
            adj[i].add(j)
            adj[j].add(i)
    # T-junctions: a point lying on the interior of another segment splits it
    seg_ids = [(pid(a), pid(b)) for a, b in segs]
    for k in range(len(pts)):
        p = pts[k]
        for (i, j) in seg_ids:
            if k in (i, j):
                continue
            a, b = pts[i], pts[j]
            L = math.dist(a, b)
            if L < 1e-6:
                continue
            t = ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / (L * L)
            if 0.0 < t < 1.0:
                q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                if math.dist(p, q) <= TOL:
                    adj[k].add(i); adj[i].add(k); adj[k].add(j); adj[j].add(k)
    # shape terminals: points touching a shape (expanded)
    term = defaultdict(set)
    for si, s in enumerate(shapes):
        r = s["rect"]
        pad = 2.2 if s["kind"] == "dot" else 1.8
        for k, p in enumerate(pts):
            if r[0] - pad <= p[0] <= r[2] + pad and r[1] - pad <= p[1] <= r[3] + pad:
                term[si].add(k)
    return pts, adj, term


def route(pts, adj, term, sa, sb, blocked, lab):
    """Dijkstra from shape sa terminals to shape sb terminals; never step onto other shapes' terminals."""
    src, dst = term.get(sa, set()), term.get(sb, set())
    if not src or not dst:
        return None
    ban = set().union(*[term[s] for s in blocked if s not in (sa, sb)]) if blocked else set()
    ban -= src | dst
    dist, prev, h = {}, {}, []
    for k in src:
        dist[k] = 0.0
        heapq.heappush(h, (0.0, k))
    end = None
    while h:
        d, k = heapq.heappop(h)
        if d > dist.get(k, 1e18):
            continue
        if k in dst:
            end = k
            break
        for n in adj[k]:
            if n in ban:
                continue
            w = math.dist(pts[k], pts[n])
            if lab is not None:  # mild pull toward the edge's own label
                mx, my = (pts[k][0] + pts[n][0]) / 2, (pts[k][1] + pts[n][1]) / 2
                w *= 1.0 + 0.004 * math.hypot(mx - lab[0], my - lab[1])
            nd = d + w
            if nd < dist.get(n, 1e18):
                dist[n], prev[n] = nd, k
                heapq.heappush(h, (nd, n))
    if end is None:
        return None
    path = [end]
    while path[-1] in prev:
        path.append(prev[path[-1]])
    return [pts[k] for k in reversed(path)]


def simplify(poly):
    out = []
    for p in poly:
        if out and math.dist(out[-1], p) < 0.3:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            cr = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
            if abs(cr) < 0.5:
                out[-1] = p
                continue
        out.append(p)
    return out


def anchor(s, other):
    """Where an edge meets a node shape: dot centre, or the point on a bar nearest the other end."""
    r = s["rect"]
    if s["kind"] == "dot":
        return center(r)
    return (min(max(other[0], r[0]), r[2]), min(max(other[1], r[1]), r[3]))


def main():
    pdf, topo_path = sys.argv[1], sys.argv[2]
    doc = pymupdf.open(pdf)
    topo = json.load(open(topo_path))
    report = {}
    for net, pno in PAGES.items():
        N = topo["networks"].get(net)
        if not N:
            continue
        shapes, segs, labels, ylim = extract(doc[pno], COL[net], EPFX[net], ALT.get(net, ()))
        ids = [n["id"] for n in N["nodes"]]
        m = match_nodes(ids, shapes, labels)
        pts, adj, term = build_graph(segs, shapes)
        # node coordinates (pt): matched shape centre (bars: centre), else label position
        P = {}
        for n in N["nodes"]:
            if n["id"] in m:
                P[n["id"]] = center(shapes[m[n["id"]]]["rect"])
            elif labels.get(n["id"]):
                P[n["id"]] = labels[n["id"]][0][:2]
        miss = [i for i in ids if i not in P]
        blocked = set(m.values())
        routed, lroute = 0, 0
        polys = {}
        for e in N["edges"]:
            a, b = e["f"], e["t"]
            if a not in P or b not in P:
                continue
            lab = labels.get(e["id"], [None])[0]
            poly = None
            if a in m and b in m:
                poly = route(pts, adj, term, m[a], m[b], blocked, lab[:2] if lab else None)
            if poly:
                poly = [anchor(shapes[m[a]], poly[0])] + poly + [anchor(shapes[m[b]], poly[-1])]
                routed += 1
            else:
                pa, pb = P[a], P[b]
                poly = [pa, (pb[0], pa[1]), pb] if abs(pa[0] - pb[0]) > abs(pa[1] - pb[1]) else [pa, (pa[0], pb[1]), pb]
                lroute += 1
            polys[e["id"]] = simplify(poly)
        # bars drawn as bars
        bars = {nid: shapes[si]["rect"] for nid, si in m.items() if shapes[si]["kind"] == "bar"}
        allp = list(P.values()) + [p for pl in polys.values() for p in pl]
        x0 = min(p[0] for p in allp); x1 = max(p[0] for p in allp)
        y0 = min(p[1] for p in allp); y1 = max(p[1] for p in allp)
        W, H = (x1 - x0) or 1, (y1 - y0) or 1
        nx = lambda p: [round((p[0] - x0) / W, 4), round((p[1] - y0) / H, 4)]  # noqa: E731
        for n in N["nodes"]:
            if n["id"] in P:
                n["x"], n["y"] = nx(P[n["id"]])
            if n["id"] in bars:
                r = bars[n["id"]]
                n["bar"] = nx((r[0], r[1])) + nx((r[2], r[3]))
        for e in N["edges"]:
            if e["id"] in polys:
                e["pts"] = [nx(p) for p in polys[e["id"]]]
        N["aspect"] = round(W / H, 4)
        N["layout"] = "paper Fig. B%d" % ({"electric": 1, "gas": 2, "heat": 3, "cold": 4}[net])
        report[net] = {"nodes": len(ids), "matched": len(m), "label_only": len(ids) - len(m) - len(miss), "missing": miss,
                       "edges": len(N["edges"]), "wire_routed": routed, "L_routed": lroute, "shapes": len(shapes), "segs": len(segs)}
    topo["layout_source"] = "IES-134 paper appendix Figs. B1-B4 (vector geometry)"
    json.dump(topo, open(topo_path, "w"), ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
