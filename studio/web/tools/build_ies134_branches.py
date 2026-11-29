"""Branch geometry for the IES134 structure figure: which drawn line pieces belong to which branch.

    python studio/web/tools/build_ies134_branches.py [SVG] [TOPO_JSON] [CASE_JSON] [RESULTS_CSV] [OUT_JSON]

Defaults: static/v2/data/ies134_structure.svg, static/v2/data/ies134_topo.json, the batch kit case and Newton
reference (batch_runs/kit/ies134), output static/v2/data/ies134_branches.json.

How the matching works (the figure is the authors' Visio drawing, so there are no branch ids in it):
  * every line, bus bar and load symbol is placed in absolute figure coordinates (all group transforms applied);
  * bus bars and load symbols are given node ids by an optimal one-to-one assignment to the N.. labels per energy
    carrier (two ambiguous labels are pinned by hand, see OVR);
  * per carrier, the drawn lines form a graph (split at T-junctions and where a line crosses a bus bar); each branch
    of the case data is the shortest drawn route between its two nodes that does not pass through any other node;
  * a second pass for the few remaining branches lets a route pass a load symbol and joins T-junctions up to 3 units.
The output lists, per branch, its drawn route (SVG path data), the reference-solution values with units and the
highlight flags (largest / smallest flow per network, near-zero flow, reference-limit checks).
"""
import re, math, sys, heapq
import xml.etree.ElementTree as ET
import csv

from pathlib import Path
HERE = Path(__file__).resolve().parent
STATIC = HERE.parent / "static" / "v2" / "data"
KIT = HERE.parents[3] / "batch_runs" / "kit" / "ies134"
_a = sys.argv[1:] + [None] * 5
SVG_P = Path(_a[0] or STATIC / "ies134_structure.svg"); TOPO_P = Path(_a[1] or STATIC / "ies134_topo.json")
CASE_P = Path(_a[2] or KIT / "case_ies134_abc1.json"); RES_P = Path(_a[3] or KIT / "reference" / "results.csv")
OUT_P = Path(_a[4] or STATIC / "ies134_branches.json")

NS='{http://www.w3.org/2000/svg}'

def mat_mul(a,b):
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1], a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3], a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])
def parse_tf(t):
    m=(1,0,0,1,0,0)
    for fn,args in re.findall(r'(\w+)\(([^)]*)\)', t or ''):
        v=[float(x) for x in re.split(r'[ ,]+',args.strip())]
        if fn=='translate': m=mat_mul(m,(1,0,0,1,v[0],v[1] if len(v)>1 else 0))
        elif fn=='rotate':
            a=math.radians(v[0]); m=mat_mul(m,(math.cos(a),math.sin(a),-math.sin(a),math.cos(a),0,0))
        elif fn=='scale': m=mat_mul(m,(v[0],0,0,v[1] if len(v)>1 else v[0],0,0))
    return m
def ap(m,p): return (m[0]*p[0]+m[2]*p[1]+m[4], m[1]*p[0]+m[3]*p[1]+m[5])
items=[]
def walk(e,m,idx):
    m=mat_mul(m,parse_tf(e.get('transform')))
    tag=e.tag.replace(NS,'')
    cls=(e.get('class') or '').split()
    if tag=='path':
        d=e.get('d'); 
        pts=[]
        for cmd,args in re.findall(r'([MLAZmlaz])([^MLAZmlaz]*)',d):
            v=[float(x) for x in re.findall(r'-?[\d.]+(?:e-?\d+)?',args)]
            if cmd in 'ML': pts+= [(v[i],v[i+1]) for i in range(0,len(v)-1,2)]
            elif cmd=='A':
                for i in range(0,len(v)-6,7): pts.append((v[i+5],v[i+6]))
        items.append(('path',cls,[ap(m,p) for p in pts],d,e))
    elif tag=='rect':
        x,y,w,h=[float(e.get(k)) for k in 'x y width height'.split()]
        items.append(('rect',cls,[ap(m,p) for p in [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]],None,e))
    elif tag=='text':
        items.append(('text',cls,[ap(m,(float(e.get('x')),float(e.get('y'))))],''.join(e.itertext()).strip(),e))
    for c in e: walk(c,m,idx)
root=ET.parse(SVG_P).getroot()
walk(root,(1,0,0,1,0,0),0)

import json
CAR={'c-elec':'electric','c-gas':'gas','c-heat':'heat','c-cold':'cold'}
LINECLS={'st3':'electric','st27':'electric','st2':'gas','st11':'heat','st19':'cold'}
BARCLS={'st8':'electric','st9':'gas','st10':'heat','st20':'cold'}
def bbox(p):
    xs=[q[0] for q in p]; ys=[q[1] for q in p]; return (min(xs),min(ys),max(xs),max(ys))
labels=[(t[3],t[2][0]) for t in items if t[0]=='text' and re.fullmatch(r'N\d{1,3}',t[3] or '')]
# label anchor: text x,y is baseline-left; use centre approx
labels=[(n,(p[0]+3*len(n),p[1]-4)) for n,p in labels]
feats=[]  # (carrier set, bbox, kind, element)
for k,c,p,d,e in items:
    if not c: continue
    if k=='rect' and c[0] in BARCLS: feats.append(({BARCLS[c[0]]},bbox(p),'bar',e))
    if k=='path' and c[0]=='st6': 
        b=bbox(p); feats.append(({'electric'},(b[0]-1.5,b[1]-1.5,b[2]+1.5,b[3]+1.5),'bar',e))
    if k=='path' and c[0] in ('st42','st43','st34','st32','st35'):
        b=bbox(p)
        if max(b[2]-b[0],b[3]-b[1])<60: feats.append(({CAR[x] for x in c if x in CAR},b,'bar',e))
# pies: group sector paths by proximity (st15/16/17/24/13/14/25/38/39/40/12/44 fills with stroke) -> use st1/st18 circle outlines + filled circles
PIECLS=('st15','st16','st17','st24','st14','st13','st25','st38','st39','st40','st12','st44','st7','st1','st18')
pieparts=[(c,p) for k,c,p,d,e in items if k=='path' and c and c[0] in PIECLS and p]
clusters=[]
for c,p in pieparts:
    b=bbox(p)
    if b[2]-b[0]>30 or b[3]-b[1]>30: continue
    cx,cy=(b[0]+b[2])/2,(b[1]+b[3])/2
    for cl in clusters:
        if abs(cl['c'][0]-cx)<8 and abs(cl['c'][1]-cy)<8: cl['pts']+=p; cl['car']|={CAR[x] for x in c if x in CAR}; break
    else: clusters.append({'c':(cx,cy),'pts':list(p),'car':{CAR[x] for x in c if x in CAR}})
for cl in clusters:
    if not cl['car']: continue
    b=bbox(cl['pts']); cx,cy=(b[0]+b[2])/2,(b[1]+b[3])/2; r=max(b[2]-b[0],b[3]-b[1])/2
    if r>=4.5: feats.append((cl['car']|{'pie'},(cx-r,cy-r,cx+r,cy+r),'pie',None))
def dist_box(p,b):
    dx=max(b[0]-p[0],0,p[0]-b[2]); dy=max(b[1]-p[1],0,p[1]-b[3]); return math.hypot(dx,dy)

topo=json.load(open(TOPO_P))
NETS=topo['networks']
feats=[f for f in feats if (f[1][1]+f[1][3])/2<830 and not (f[2]=='bar' and max(f[1][2]-f[1][0],f[1][3]-f[1][1])<6)]
feats.append(({'electric','gas','heat','cold','pie'},(812.0,645.0,825.0,658.0),'pie',None))  # N84: crossed load symbol
OVR={('electric','N59'):(983,402),('electric','N76'):(998,420)}
def centre(b): return ((b[0]+b[2])/2,(b[1]+b[3])/2)
# feature -> node id per carrier (greedy by label distance, unique per carrier)
fnode={}  # (fi,carrier)->id
for net in NETS:
    ids={n['id'] for n in NETS[net]['nodes']}
    cand=[]
    fixed={}
    for (nn,nid),pt in OVR.items():
        if nn!=net: continue
        fi=min((fi for fi,f in enumerate(feats) if net in f[0]), key=lambda fi: dist_box(pt,feats[fi][1]))
        fixed[fi]=nid; fnode[(fi,net)]=nid
    for fi,f in enumerate(feats):
        if net not in f[0] or fi in fixed: continue
        for n,p in labels:
            if n in ids and n not in fixed.values(): cand.append((dist_box(p,f[1]),fi,n))
    from scipy.optimize import linear_sum_assignment
    import numpy as np
    fis=sorted({fi for d,fi,n in cand}); ns=sorted({n for d,fi,n in cand})
    C=np.full((len(fis),len(ns)),1e4)
    for d,fi,n in cand: C[fis.index(fi),ns.index(n)]=d if d<=80 else 1e4
    rr,cc=linear_sum_assignment(C); usedn=set(fixed.values())
    for r,c in zip(rr,cc):
        if C[r,c]<1e4: fnode[(fis[r],net)]=ns[c]; usedn.add(ns[c])
    globals().setdefault('unassigned',{})[net]=sorted(ids-usedn, key=lambda x:int(x[1:]))

import heapq
lines=[(LINECLS[c[0]],p,e) for k,c,p,d,e in items if k=='path' and c and c[0] in LINECLS]
ATT=4.5
def seg_param(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]; L2=dx*dx+dy*dy
    if L2==0: return 0,math.hypot(p[0]-a[0],p[1]-a[1])
    t=((p[0]-a[0])*dx+(p[1]-a[1])*dy)/L2; t=max(0,min(1,t))
    q=(a[0]+t*dx,a[1]+t*dy); return t,math.hypot(p[0]-q[0],p[1]-q[1])
def seg_box_hits(a,b,box,pad=0.8):
    # Liang-Barsky clip of segment a-b against the (padded) box; returns [t0,t1] or []
    x0,y0,x1,y1=box[0]-pad,box[1]-pad,box[2]+pad,box[3]+pad
    dx,dy=b[0]-a[0],b[1]-a[1]; t0,t1=0.0,1.0
    for p,q in ((-dx,a[0]-x0),(dx,x1-a[0]),(-dy,a[1]-y0),(dy,y1-a[1])):
        if p==0:
            if q<0: return []
        else:
            r=q/p
            if p<0: t0=max(t0,r)
            else: t1=min(t1,r)
    return [t0,t1] if t0<=t1 else []
def build(net,TOL,pie_pass,result,diag,only=None):
    segs=[]  # (a,b,line_index)
    for li,(n,p,el) in enumerate(lines):
        if n!=net: continue
        for i in range(len(p)-1): segs.append((p[i],p[i+1],li))
    nf=[(fi,f) for fi,f in enumerate(feats) if net in f[0] and (fi,net) in fnode]
    ends=[q for a,b,li in segs for q in (a,b)]
    # split points per segment: T-junction endpoints and bar crossings
    pieces=[]
    for a,b,li in segs:
        cuts={0.0,1.0}
        for q in ends:
            t,d=seg_param(q,a,b)
            if d<TOL and 0.001<t<0.999: cuts.add(t)
        for fi,f in nf:
            if f[2]=='bar':
                hs=seg_box_hits(a,b,f[1])
                if hs and (min(hs)>0.001 or max(hs)<0.999): cuts.add((min(hs)+max(hs))/2)
        cs=sorted(cuts)
        for t0,t1 in zip(cs,cs[1:]):
            P=lambda t:(a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]))
            if t1-t0>1e-6: pieces.append((P(t0),P(t1),li))
    # vertices
    V=[]; 
    def vid(q):
        for i,v in enumerate(V):
            if abs(v[0]-q[0])<TOL and abs(v[1]-q[1])<TOL: return i
        V.append(q); return len(V)-1
    E=[]; adj={}
    for a,b,li in pieces:
        i,j=vid(a),vid(b)
        if i==j: continue
        w=math.hypot(a[0]-b[0],a[1]-b[1]); k=len(E); E.append((i,j,w,a,b,li))
        adj.setdefault(i,[]).append((j,k)); adj.setdefault(j,[]).append((i,k))
    # attach vertices to nodes
    att={}  # vertex -> node
    for i,v in enumerate(V):
        best=None
        for fi,f in nf:
            tol=ATT if f[2]=='bar' else 3.5
            d=dist_box(v,f[1])
            if d<tol and (best is None or d<best[0]): best=(d,fnode[(fi,net)])
        if best: att[i]=best[1]
    nodeverts={}
    for i,nid in att.items(): nodeverts.setdefault(nid,[]).append(i)
    def path(fn,tn):
        src=nodeverts.get(fn,[]); dst=set(nodeverts.get(tn,[]))
        if not src or not dst: return None
        dist={s:0 for s in src}; prev={}; pq=[(0,s) for s in src]
        while pq:
            d,u=heapq.heappop(pq)
            if d>dist.get(u,1e18): continue
            if u in dst:
                ks=[]; 
                while u in prev: u,k=prev[u]; ks.append(k)
                return d,ks
            if u not in src and att.get(u) not in (None,fn,tn) and not (pie_pass and att.get(u) in PIE_NODES[net]): continue  # never pass through other nodes (pie loads only in the fallback pass)
            for v,k in adj.get(u,[]):
                nd=d+E[k][2]
                if nd<dist.get(v,1e18): dist[v]=nd; prev[v]=(u,k); heapq.heappush(pq,(nd,v))
        return None
    miss=[]
    for e in NETS[net]['edges']:
        if only is not None and e['id'] not in only: continue
        f,t=SWAP.get(e['id'],(e['f'],e['t']))
        r=path(f,t)
        if r is None: miss.append((e['id'],e['f'],e['t'],e['f'] in nodeverts,e['t'] in nodeverts)); continue
        result[e['id']]={'net':net,'len':r[0],'segs':[(E[k][3],E[k][4]) for k in r[1]]}
    diag[net]=miss


# ---- run the matching -------------------------------------------------------------------------------------------
# load symbols (pies) per carrier, passable only in the fallback pass
PIE_NODES = {net: {fnode[(fi, net)] for fi, f in enumerate(feats) if f[2] == 'pie' and (fi, net) in fnode} for net in NETS}
# The case data and the drawing disagree on two electric branches: the data join N20-N132 and N21-N133, the drawing
# (and the cooling branches C7/C8 of the same data) run N20 down to N133 and N21 down to N132. The drawn routes are
# used and the tooltip states the difference.
SWAP = {'E108': ('N20', 'N133'), 'E109': ('N21', 'N132')}
result, diag = {}, {}
for net in NETS:
    build(net, 1.6, False, result, diag)
for net in NETS:
    left = {m[0] for m in diag[net]}
    if left:
        d2 = {}
        ATT = 2.5  # attach only vertices on the symbol itself, so a T-junction just beside a bar stays free
        build(net, 3.0, True, result, d2, only=left)
        ATT = 4.5
        diag[net] = d2[net]
missing = [m[0] for net in NETS for m in diag[net]]


def path_d(segs):
    out, last = [], None
    for a, b in segs:
        if last is None or abs(last[0] - a[0]) > 0.05 or abs(last[1] - a[1]) > 0.05:
            out.append(f"M{a[0]:.1f} {a[1]:.1f}")
        out.append(f"L{b[0]:.1f} {b[1]:.1f}")
        last = b
    return "".join(out)


def order(segs):
    # chain the route pieces end to end so the path data is one continuous line where the drawing is
    segs = list(segs)
    if not segs:
        return segs
    chain = [segs.pop(0)]
    while segs:
        tail = chain[-1][1]; head = chain[0][0]
        for i, (a, b) in enumerate(segs):
            if math.hypot(a[0] - tail[0], a[1] - tail[1]) < 3.1: chain.append(segs.pop(i)); break
            if math.hypot(b[0] - tail[0], b[1] - tail[1]) < 3.1: chain.append((b, a)); segs.pop(i); break
            if math.hypot(b[0] - head[0], b[1] - head[1]) < 3.1: chain.insert(0, segs.pop(i)); break
            if math.hypot(a[0] - head[0], a[1] - head[1]) < 3.1: chain.insert(0, (b, a)); segs.pop(i); break
        else:
            chain.append(segs.pop(0))
    return chain


# ---- reference-solution values ------------------------------------------------------------------------------------
case = json.load(open(CASE_P))
V = {}
for r in csv.DictReader(open(RES_P)):
    try:
        v = float(r["value"])
    except ValueError:
        v = r["value"]
    V.setdefault((r["carrier"], r["global_id"]), {})[r["quantity"]] = v


def rnd(x, n=4):
    return None if x is None else float(f"{x:.{n}g}") if abs(x) >= 1e-9 else 0.0


RHO = {"heat": 958.0, "cold": 999.7}     # water density near 100 °C / 7 °C, kg/m³
LIMITS = {  # reference values for the base-case check; branch capacity limits of the IES134 paper (tables B1-B4) are not wired in yet
    "electric": "两端电压在 0.95–1.05 p.u. 之外，或线损率超过 5%（仅计有功大于 0.5 MW 的线路）",
    "gas": "管内实际流速超过 20 m/s",
    "heat": "管内流速超过 3 m/s，或供水沿程温降超过 5 °C",
    "cold": "管内流速超过 3 m/s",
}
branches = {}
for net, N in NETS.items():
    pipes = {p["label"]: p for p in case[net]["pipes"]} if net != "electric" else {}
    for e in N["edges"]:
        q = V.get((net, e["id"]), {})
        b = {"net": net, "f": e["f"], "t": e["t"]}
        if e["id"] in result:
            b["d"] = path_d(order(result[e["id"]]["segs"]))
        if e["id"] in SWAP:
            b["note"] = f"原图中该线路画至 {SWAP[e['id']][1]}，算例数据记为 {e['t']}"
        warn = []
        if net == "electric":
            vf, vt = V.get(("electric", e["f"]), {}).get("Vm"), V.get(("electric", e["t"]), {}).get("Vm")
            pf, pl = q.get("Pf"), q.get("Ploss")
            b.update(on=e.get("on", True), Pf=rnd(pf), Qf=rnd(q.get("Qf")), Pt=rnd(q.get("Pt")), Qt=rnd(q.get("Qt")),
                     Ploss=rnd(pl), Qloss=rnd(q.get("Qloss")), Vf=rnd(vf, 5), Vt=rnd(vt, 5), S=rnd(q.get("S_max")))
            b["mag"] = abs(pf or 0)
            if pf and abs(pf) > 0.5 and pl is not None and pl / abs(pf) > 0.05: warn.append("线损率超过 5%")
            for nid, v in ((e["f"], vf), (e["t"], vt)):
                if v is not None and not 0.95 <= v <= 1.05: warn.append(f"{nid} 电压 {v:.3f} p.u. 越限")
        else:
            p = pipes[e["id"]]
            A = math.pi * (p["D_mm"] / 1000) ** 2 / 4
            b.update(L_m=p.get("L_m"), D_mm=p.get("D_mm"))
            if net == "gas":
                pf_, pt_ = V.get(("gas", e["f"]), {}).get("P_gauge"), V.get(("gas", e["t"]), {}).get("P_gauge")
                fl = q.get("f")
                vel = abs(fl) / 3600 * 101.325 / (101.325 + (pf_ + pt_) / 2) / A if None not in (fl, pf_, pt_) else None
                b.update(flow=rnd(fl), Pf_kPa=rnd(pf_, 6), Pt_kPa=rnd(pt_, 6), v=rnd(vel, 3))
                b["mag"] = abs(fl or 0)
                if vel and vel > 20: warn.append(f"流速 {vel:.1f} m/s 超过 20 m/s")
            else:
                m = q.get("m_kgs")
                tsf = V.get((net, e["f"] if (m or 0) >= 0 else e["t"]), {}).get("Ts")
                vel = abs(m) / RHO[net] / A if m is not None else None
                b.update(m=rnd(m), Ts_in=rnd(tsf, 5), Ts_out=rnd(q.get("Ts_end"), 5), Tr_out=rnd(q.get("Tr_end"), 5),
                         loss_s=rnd(q.get("heat_loss_supply")), loss_r=rnd(q.get("heat_loss_return")), v=rnd(vel, 3))
                b["mag"] = abs(m or 0)
                if vel and vel > 3: warn.append(f"流速 {vel:.2f} m/s 超过 3 m/s")
                if net == "heat" and tsf is not None and q.get("Ts_end") is not None and tsf - q["Ts_end"] > 5:
                    warn.append(f"供水沿程温降 {tsf - q['Ts_end']:.1f} °C")
        if warn: b["warn"] = warn
        branches[e["id"]] = b
# highlight flags per network: largest flow, smallest non-zero flow, near-zero flow
for net in NETS:
    ids = [k for k, b in branches.items() if b["net"] == net and b.get("on", True)]
    mags = {k: branches[k]["mag"] for k in ids}
    top = max(mags.values()) or 1
    zero = [k for k in ids if mags[k] < 1e-3 * top]
    nz = [k for k in ids if k not in zero]
    for k in zero: branches[k]["flag"] = "zero"
    if nz:
        branches[max(nz, key=mags.get)]["flag"] = "max"
        branches[min(nz, key=mags.get)]["flag"] = "min"
for b in branches.values():
    b.pop("mag", None)

out = {"source": "IES134 基态参考解（iescore 牛顿–拉夫逊法，算例 case_ies134_abc1）", "limits": LIMITS,
       "capacity": "线路与管道容量限值（IES134 论文表 B1–B4）尚未核验接入，负载率暂不显示",
       "matched": len(result), "total": len(branches), "unmatched": missing, "branches": branches}
OUT_P.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(f"{OUT_P}: {len(result)}/{len(branches)} branches located in the figure; unmatched {missing}; "
      f"warnings {sum(1 for b in branches.values() if b.get('warn'))}; {OUT_P.stat().st_size // 1024} KB")
