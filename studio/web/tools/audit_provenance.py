#!/usr/bin/env python3
"""Audit of the refined charts: does a plotted column already stand as numbers in the code or its data files?

    python3 studio/web/tools/audit_provenance.py <batch_runs>

A hit on a series whose source is "simulation" must be read by hand: either a nearly constant quantity, or a copied result.
Columns of paper inputs are expected hits.
"""
import bisect,csv,json,re,sys
from pathlib import Path
R=Path(sys.argv[1])/'papers'
NUM=re.compile(r'(?<![\w.])[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?')
def f(x):
    try: return float(x)
    except ValueError: return None
def close(a,S):
    i=bisect.bisect_left(S,a-1e-4*abs(a)-1e-12); return i<len(S) and S[i]<=a+1e-4*abs(a)+1e-12
out=[]
for r in sorted(R.glob('*/refined/refined.json')):
    k=r.parts[-3]; d=r.parent; files={}
    for c in (d/'code').rglob('*'):
        if c.is_file() and c.suffix in('.py','.csv','.json','.txt','.yaml','.yml'):
            v=sorted({abs(f(t)) for t in NUM.findall(c.read_text(errors='replace')) if f(t)}); 
            if len(v)>=6: files[str(c.relative_to(d/'code'))]=v
    for p in json.load(open(r))['pairs']:
        c=d/'figures'/(Path(p['repro']).stem+'.csv')
        if not c.is_file(): continue
        rows=list(csv.reader(open(c,errors='replace')))
        if len(rows)<3: continue
        for j,name in enumerate(rows[0]):
            vals=[f(x[j]) for x in rows[1:] if j<len(x)]; vals=[v for v in vals if v]
            u={round(v,9) for v in vals}
            nr=[v for v in u if len(re.sub(r'\D','',f'{abs(v):.6g}').strip('0'))>=3]
            if len(nr)<5: continue
            for fn,S in files.items():
                h=sum(close(abs(v),S) for v in nr)/len(nr)
                dens=sum(close(abs(v)*1.00731,S) for v in nr)/len(nr)
                if h>=.6 and h-dens>=.4: out.append((k,p['id'],name[:28],len(nr),round(h,2),fn)); break
last=None
for o in out: print(*o)
print(len(out))
