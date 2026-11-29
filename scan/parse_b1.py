"""Extract paper Table B1 (distribution-line parameters incl. max transmission capacity, MVA)
from the MinerU markdown of the system paper and cross-check r/x against the Demo Edata branch rows.

usage: python -I parse_b1.py <2026_IES134_system_MinerU.md> <Demo Edata.m> <out_csv>

Evidence: the table is [P] (2026_IES134_system.pdf pp.15-18, via MinerU HTML table); the
Edata rows are [F].  Demo branch row k is taken as line Ek (k = 1..111); E112 (N37-N35, normally
open) is not in the Demo.  The r/x cross-check below verifies that row order.
"""
import csv
import html
import re
import sys

md, edata, out = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(md, encoding="utf-8").read()
i = text.find("Table B1 Lines parameters")
assert i > 0, "Table B1 caption not found"
t0 = text.find("<table>", i)
t1 = text.find("</table>", t0)
tab = text[t0:t1]
rows = []
for tr in re.findall(r"<tr>(.*?)</tr>", tab, flags=re.S):
    cells = [html.unescape(re.sub(r"<.*?>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
    rows.append(cells)
hdr = rows[0]
data = [r for r in rows[1:] if r and r[0].startswith("E")]
# The table may be split over several pages -> several <table> blocks; continue collecting until E112 or a new caption.
pos = t1
while len(data) < 112:
    n0 = text.find("<table>", pos)
    if n0 < 0:
        break
    cap = text.find("Table ", pos)
    if 0 <= cap < n0 and "B1" not in text[cap:cap + 12]:
        break
    n1 = text.find("</table>", n0)
    for tr in re.findall(r"<tr>(.*?)</tr>", text[n0:n1], flags=re.S):
        cells = [html.unescape(re.sub(r"<.*?>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
        if cells and re.fullmatch(r"E\d+", cells[0]):
            data.append(cells)
    pos = n1
print("header:", hdr)
print("rows:", len(data), data[0], data[-1])

# Demo branch rows
src = open(edata, encoding="utf-8", errors="replace").read().replace("\r", "")
b0 = src.find("mpc.branch = [")
b1 = src.find("];", b0)
br = []
for line in src[b0:b1].split("\n")[1:]:
    line = line.split("%")[0].strip()
    if not line:
        continue
    v = [float(x) for x in line.replace(";", " ").split()]
    br.append(v)
print("Demo branch rows:", len(br))

seen = {}
for r in data:
    seen.setdefault(r[0], r)
outrows = []
mism = []
for k, b in enumerate(br, start=1):
    key = f"E{k}"
    r = seen.get(key)
    if r is None:
        outrows.append(dict(demo_row=k, line=key, from_demo=int(b[0]), to_demo=int(b[1]), r_demo=b[2], x_demo=b[3],
                            r_paper="", x_paper="", from_paper="", to_paper="", rating_MVA="", rx_match=""))
        continue
    rp, xp = float(r[5]), float(r[6])
    ok = abs(rp - b[2]) < 1e-9 and abs(xp - b[3]) < 1e-9
    if not ok:
        mism.append((key, b[2], b[3], rp, xp))
    outrows.append(dict(demo_row=k, line=key, from_demo=int(b[0]), to_demo=int(b[1]), r_demo=b[2], x_demo=b[3],
                        r_paper=rp, x_paper=xp, from_paper=r[1], to_paper=r[2], rating_MVA=float(r[7]), rx_match=int(ok)))
with open(out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(outrows[0].keys()))
    w.writeheader()
    w.writerows(outrows)
print("written", out, "rows", len(outrows), "r/x mismatches:", len(mism))
for m in mism:
    print("  mismatch", m)
extra = [k for k in seen if int(k[1:]) > len(br)]
print("paper lines not in Demo:", extra, [seen[k] for k in extra])
