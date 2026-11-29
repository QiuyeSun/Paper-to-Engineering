"""Build the run manifests (one JSONL per set) for the dataset-scale scan.

usage: python -I make_manifest.py <inputs_year.npz> <legacy_demo_dir> <out_dir>

Every run is the derived entry DERIVED-LEGACY-INJECT (legacy engine + injected inputs, fixed Demo dispatch).
Q rule (assumption A-Q; no Q exists in any dataset):
  qs  (default)  Q_j(t) = P_j(t) * Qd_j / Pd_j with Qd/Pd from the Demo's static Edata bus table (buses 52..109);
                 0 where the static Pd is 0 (bus 84 = N108)
  q1  (alt.)     Q_j(t) = P_j(t) * timeloadQ(1,j) / timeloadP(1,j) (Demo row 1); 0 where timeloadP(1,j) = 0
Sets:
  V0   Demo's own row-1 values (incl. timeloadQ row 1)                  -> must reproduce R1 bit-for-bit
  V1   workbook 2019-02-06 14:00 rounded half-up (3 dp; gas 2 dp) + Demo timeloadQ row 1 -> must reproduce R1
  A25  2019-02-06 00:00..23:45 (96), v2025 WT/PV, Q rule qs
  B26  same 96 timestamps, v2026 WT/PV, qs
  A25q1 same 96, v2025 WT/PV, Q rule q1 (sensitivity to the Q assumption)
  C25  stratified sample over 2019 (12 months x 4 days x 9 hours + 48 random + data-driven extremes), v2025, qs
  C26  same timestamps as C25, v2026 WT/PV, qs
"""
import datetime as dt
import json
import os
import sys
from decimal import Decimal, ROUND_HALF_UP

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_io  # noqa: E402

npz, legacy_dir, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
D = np.load(npz)
ts = [str(x) for x in D["ts"]]
T = {t: i for i, t in enumerate(ts)}
P, H, G, C = D["P"], D["H"], D["G"], D["C"]
WT = {"2025": D["WT25"], "2026": D["WT26"]}
PV = {"2025": D["PV25"], "2026": D["PV26"]}

bus = demo_io.read_static_bus(legacy_dir)
byid = {int(r[0]): r for r in bus}
Pd = np.array([byid[b][2] for b in range(52, 110)])
Qd = np.array([byid[b][3] for b in range(52, 110)])
ratio_qs = np.where(Pd != 0, Qd / np.where(Pd != 0, Pd, 1), 0.0)
P1 = np.array(demo_io.read_demo_matrix(legacy_dir, "P")[0])
Q1 = np.array(demo_io.read_demo_matrix(legacy_dir, "Q")[0])
ratio_q1 = np.where(P1 != 0, Q1 / np.where(P1 != 0, P1, 1), 0.0)
RATIO = {"qs": ratio_qs, "q1": ratio_q1}
info = dict(ratio_qs=ratio_qs.tolist(), ratio_q1=ratio_q1.tolist(), zero_ratio_cols=[int(j) for j in np.where(Pd == 0)[0]],
            P_nonzero_where_ratio_zero_rows=int(np.sum(P[:, Pd == 0] != 0)))


def rows_at(r, wtpv, qrule):
    p = P[r]
    return dict(P=p.tolist(), Q=(p * RATIO[qrule]).tolist(), H=H[r].tolist(), G=G[r].tolist(), C=C[r].tolist(),
                WT=WT[wtpv][r].tolist(), PV=PV[wtpv][r].tolist())


def rec(set_, r, wtpv, qrule, note=""):
    t = ts[r]
    rid = f"{set_}_{t[:10].replace('-', '')}T{t[11:13]}{t[14:16]}"
    return dict(run_id=rid, set=set_, ts=t, data_row=r, wtpv=wtpv, q_rule=qrule, note=note,
                label="DERIVED-LEGACY-INJECT", rows=rows_at(r, wtpv, qrule))


sets = {}
r1400 = T["2019-02-06 14:00"]
# V0 / V1 -------------------------------------------------------------------
demo_rows = {k: demo_io.read_demo_matrix(legacy_dir, k)[0] for k in demo_io.TS_MATS}
sets["V0"] = [dict(run_id="V0_demo_row1", set="V0", ts="2019-02-06 14:00", data_row=r1400, wtpv="demo", q_rule="demo_timeloadQ_row1",
                   note="Demo's own row-1 values re-injected", label="DERIVED-LEGACY-INJECT", rows=demo_rows)]


def hu(x, nd):
    return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP))


v1 = dict(P=[hu(x, 3) for x in P[r1400]], Q=list(demo_rows["Q"]), H=[hu(x, 3) for x in H[r1400]],
          G=[hu(x, 2) for x in G[r1400]], C=[hu(x, 3) for x in C[r1400]], WT=[hu(x, 3) for x in WT["2025"][r1400]],
          PV=[hu(x, 3) for x in PV["2025"][r1400]])
sets["V1"] = [dict(run_id="V1_wb_rounded_1400", set="V1", ts="2019-02-06 14:00", data_row=r1400, wtpv="2025", q_rule="demo_timeloadQ_row1",
                   note="workbook values rounded half-up to the Demo's precision", label="DERIVED-LEGACY-INJECT", rows=v1)]
info["V1_equals_demo_rows"] = {k: v1[k] == [float(x) for x in demo_rows[k]] for k in v1}

# A/B -----------------------------------------------------------------------
day = [T[f"2019-02-06 {h:02d}:{m:02d}"] for h in range(24) for m in (0, 15, 30, 45)]
sets["A25"] = [rec("A25", r, "2025", "qs") for r in day]
sets["B26"] = [rec("B26", r, "2026", "qs") for r in day]
sets["A25q1"] = [rec("A25q1", r, "2025", "q1") for r in day]

# C: stratified sample --------------------------------------------------------
strat = []
for mth in range(1, 13):
    for d in (1, 9, 17, 25):
        for h in (0, 3, 6, 8, 11, 14, 17, 19, 22):
            strat.append((T[f"2019-{mth:02d}-{d:02d} {h:02d}:00"], f"strat m{mth:02d} d{d:02d} h{h:02d}"))
rng = np.random.default_rng(20261025)
rand = sorted(set(int(x) for x in rng.choice(len(ts), size=48, replace=False)))
extremes = {}


def put(name, r):
    extremes.setdefault(int(r), []).append(name)


tot = lambda a: a.sum(axis=1)
put("max total electric P", np.argmax(tot(P)))
put("min total electric P", np.argmin(tot(P)))
put("max total heat", np.argmax(tot(H)))
put("min total heat", np.argmin(tot(H)))
put("max total gas", np.argmax(tot(G)))
put("min total gas", np.argmin(tot(G)))
put("max total cold", np.argmax(tot(C)))
put("min total cold", np.argmin(tot(C)))
month = np.array([int(t[5:7]) for t in ts])
hour = np.array([int(t[11:13]) for t in ts])
win = np.isin(month, (1, 2, 12))
summ = np.isin(month, (6, 7, 8))
idx = np.arange(len(ts))
put("winter max electric P", idx[win][np.argmax(tot(P)[win])])
put("winter max heat (Dec-Feb)", idx[win][np.argmax(tot(H)[win])])
put("summer max cold", idx[summ][np.argmax(tot(C)[summ])])
night = (hour >= 0) & (hour < 6)
put("night min electric P", idx[night][np.argmin(tot(P)[night])])
for v in ("2025", "2026"):
    net = tot(P) - tot(WT[v]) - tot(PV[v])
    put(f"max WT1 v{v}", np.argmax(WT[v][:, 0]))
    put(f"max total PV v{v}", np.argmax(tot(PV[v])))
    put(f"max net electric load (P-WT-PV) v{v}", np.argmax(net))
    put(f"min net electric load (P-WT-PV) v{v}", np.argmin(net))
put("paper point 2019-02-06 14:00", r1400)
put("summer peak electric 2019-08-12 19:00", T["2019-08-12 19:00"])
info["extremes"] = {ts[r]: n for r, n in sorted(extremes.items())}
crow = {}
for r, n in strat:
    crow.setdefault(r, []).append(n)
for r in rand:
    crow.setdefault(r, []).append("random")
for r, n in extremes.items():
    crow.setdefault(r, []).extend(n)
crows = sorted(crow)
info["C_counts"] = dict(strat=len(strat), random=len(rand), extremes=len(extremes), unique=len(crows))
sets["C25"] = [rec("C25", r, "2025", "qs", "; ".join(crow[r])) for r in crows]
sets["C26"] = [rec("C26", r, "2026", "qs", "; ".join(crow[r])) for r in crows]

for s, L in sets.items():
    with open(os.path.join(out, f"manifest_{s}.jsonl"), "w", encoding="utf-8") as fh:
        for x in L:
            fh.write(json.dumps(x) + "\n")
    print(s, len(L))
json.dump(info, open(os.path.join(out, "manifest_info.json"), "w", encoding="utf-8"), indent=1)
print(json.dumps({k: v for k, v in info.items() if k not in ("ratio_qs", "ratio_q1")}, indent=1)[:4000])
