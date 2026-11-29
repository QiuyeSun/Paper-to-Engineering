"""Extra set D25: every 2019 timestamp whose total heat load lies in the transition band (lo, hi) MW, v2025 WT/PV,
Q rule qs.  Purpose: describe (not fix) where the heat loop stops converging as the heat demand approaches the fixed
heat injections (CCHP 10 MW + HS2 10.001 MW).  usage: python -I make_manifest_transition.py <npz> <legacy_demo_dir> <out_dir> [lo hi]"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_io  # noqa: E402

npz, legacy_dir, out = sys.argv[1:4]
lo, hi = (float(sys.argv[4]), float(sys.argv[5])) if len(sys.argv) > 5 else (4.0, 30.0)
D = {k: v for k, v in np.load(npz).items()}  # load once (npz members are re-read on every access)
ts = [str(x) for x in D["ts"]]
H = D["H"].sum(1)
bus = demo_io.read_static_bus(legacy_dir)
byid = {int(r[0]): r for r in bus}
Pd = np.array([byid[b][2] for b in range(52, 110)])
Qd = np.array([byid[b][3] for b in range(52, 110)])
ratio = np.where(Pd != 0, Qd / np.where(Pd != 0, Pd, 1), 0.0)
rows = np.flatnonzero((H > lo) & (H < hi))
with open(os.path.join(out, "manifest_D25.jsonl"), "w", encoding="utf-8") as fh:
    for r in rows:
        t = ts[r]
        p = D["P"][r]
        fh.write(json.dumps(dict(run_id=f"D25_{t[:10].replace('-', '')}T{t[11:13]}{t[14:16]}", set="D25", ts=t, data_row=int(r),
                                 wtpv="2025", q_rule="qs", note=f"heat transition band {lo}-{hi} MW (H={H[r]:.3f})",
                                 label="DERIVED-LEGACY-INJECT",
                                 rows=dict(P=p.tolist(), Q=(p * ratio).tolist(), H=D["H"][r].tolist(), G=D["G"][r].tolist(),
                                           C=D["C"][r].tolist(), WT=D["WT25"][r].tolist(), PV=D["PV25"][r].tolist()))) + "\n")
print("D25", len(rows), "H range", float(H[rows].min()), float(H[rows].max()), ts[rows[0]], ts[rows[-1]])
