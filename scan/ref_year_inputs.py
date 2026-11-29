"""Year-long inputs for ref_v1_batch.m, with the same values and Q rule as the scan manifests.

usage: python -I ref_year_inputs.py <inputs_year.npz> <legacy_demo_dir> <out.mat> --wtpv 2025|2026 [--tag Y25]
                                    [--check-manifest manifest_C25.jsonl]

Rows are taken from inputs_year.npz (scan/extract_inputs.py) exactly as scan/make_manifest.py does:
P, H, G, C at full precision; WT/PV of the chosen version; Q by rule `qs` (A-Q):
Q_j = P_j * Qd_j / Pd_j from the static Edata bus table (demo_io.read_static_bus), 0 where Pd_j = 0.
--check-manifest asserts that every manifest row of the same WT/PV version and Q rule equals the arrays
written here bit for bit (the batch path then injects exactly what the per-run path injects).
"""
import argparse
import json
import os
import sys

import numpy as np
import scipy.io as sio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_io  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("npz")
    ap.add_argument("legacy_dir")
    ap.add_argument("out")
    ap.add_argument("--wtpv", choices=["2025", "2026"], required=True)
    ap.add_argument("--tag")
    ap.add_argument("--check-manifest", action="append", default=[])
    a = ap.parse_args()
    D = np.load(a.npz)
    bus = demo_io.read_static_bus(a.legacy_dir)
    byid = {int(r[0]): r for r in bus}
    Pd = np.array([byid[b][2] for b in range(52, 110)])
    Qd = np.array([byid[b][3] for b in range(52, 110)])
    ratio = np.where(Pd != 0, Qd / np.where(Pd != 0, Pd, 1), 0.0)
    P = np.asarray(D["P"], float)
    Q = P * ratio
    v = a.wtpv[2:]
    out = dict(P=P, Q=Q, H=np.asarray(D["H"], float), G=np.asarray(D["G"], float), C=np.asarray(D["C"], float),
               WT=np.asarray(D[f"WT{v}"], float), PV=np.asarray(D[f"PV{v}"], float),
               ts=np.array([str(t) for t in D["ts"]]), tag=a.tag or f"Y{v}", wtpv=a.wtpv, q_rule="qs")
    for man in a.check_manifest:
        n = 0
        for line in open(man, encoding="utf-8"):
            x = json.loads(line)
            if x.get("wtpv") != a.wtpv or x.get("q_rule") != "qs":
                continue
            r = x["data_row"]
            for k in ("P", "Q", "H", "G", "C", "WT", "PV"):
                assert np.array_equal(np.asarray(x["rows"][k], float), out[k][r]), (man, x["run_id"], k)
            n += 1
        print(f"manifest check {os.path.basename(man)}: {n} rows bitwise equal")
    sio.savemat(a.out, out, do_compression=True)
    print("wrote", a.out, {k: np.shape(v) for k, v in out.items() if hasattr(v, "shape")})


if __name__ == "__main__":
    main()
