"""Key-output differences between two legacy workspaces (normwise relative = max|a-b| / max|a|).

usage: python -I verify_key.py <ref.mat> <test.mat> [<out_json>]
"""
import json
import sys

import numpy as np
import scipy.io as sio


def load(p):
    return sio.loadmat(p, squeeze_me=True, struct_as_record=False)


A, B = load(sys.argv[1]), load(sys.argv[2])


def get(W, k):
    if k.startswith("E."):
        E = W["E_results"]
        f = k[2:]
        if f == "Vm":
            return np.asarray(E.bus)[:, 7]
        if f == "Va":
            return np.asarray(E.bus)[:, 8]
        if f == "genPQ":
            return np.asarray(E.gen)[:, 1:3]
        if f == "branchPQ":
            return np.asarray(E.branch)[:, 13:17]
        if f == "iterations":
            return np.asarray(E.iterations)
    return np.asarray(W[k])


KEYS = ["E.Vm", "E.Va", "E.genPQ", "E.branchPQ", "E.iterations", "Pnode_G", "f_pipeG", "GS1_G", "Iter_G",
        "Ts_H", "Tr_H", "m_pipeH", "HS1_H", "Iter_H", "Ts_C", "Tr_C", "m_pipeC", "CCHP_C", "CCHP_E", "CCHP_G",
        "Iter_C", "P2G_G", "Q_loss_H"]
out = {}
for k in KEYS:
    a = get(A, k).astype(float)
    b = get(B, k).astype(float)
    d = np.abs(a - b)
    scale = float(np.max(np.abs(a))) if a.size else 0.0
    out[k] = dict(max_abs=float(d.max()) if d.size else 0.0,
                  normwise_rel=float(d.max() / scale) if scale > 0 else 0.0,
                  bitwise=bool(np.array_equal(a, b)))
w = max(len(k) for k in KEYS)
for k, v in out.items():
    print(f"{k:{w}s}  bitwise={int(v['bitwise'])}  max_abs={v['max_abs']:.3e}  normwise_rel={v['normwise_rel']:.3e}")
print("max normwise_rel over key outputs:", max(v["normwise_rel"] for v in out.values()))
if len(sys.argv) > 3:
    json.dump(out, open(sys.argv[3], "w", encoding="utf-8"), indent=1)
