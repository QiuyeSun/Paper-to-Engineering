"""Compare a scan workspace against the R1 reference workspace variable by variable.

usage: python -I verify_r1.py <ref legacy_ws.mat> <test legacy_ws.mat> [<out_json>]
Exact (bitwise) equality is reported per numeric leaf; non-identical leaves get max |diff| and max rel diff.
Timing/path variables are excluded: t0, legacy_wall_s, ctx_out_mat, out_mat, demo_dir, E_results.et, mp, legacy_env.
"""
import json
import sys

import numpy as np
import scipy.io as sio
import scipy.sparse as sp

EXCL = {"t0", "legacy_wall_s", "ctx_out_mat", "out_mat", "demo_dir", "mp", "legacy_env", "abc_override", "i", "j"}
EXCL_FIELDS = {"et"}


def leaves(x, path):
    if hasattr(x, "_fieldnames"):
        for f in x._fieldnames:
            if f in EXCL_FIELDS:
                continue
            yield from leaves(getattr(x, f), f"{path}.{f}")
    elif isinstance(x, np.ndarray) and x.dtype == object:
        for k, v in enumerate(x.ravel()):
            yield from leaves(v, f"{path}[{k}]")
    else:
        yield path, x


def load(p):
    W = sio.loadmat(p, squeeze_me=True, struct_as_record=False)
    return {k: v for k, v in W.items() if not k.startswith("__") and k not in EXCL}


A, B = load(sys.argv[1]), load(sys.argv[2])
res = dict(ref=sys.argv[1], test=sys.argv[2], only_ref=sorted(set(A) - set(B)), only_test=sorted(set(B) - set(A)))
n = same = 0
diffs = []
for k in sorted(set(A) & set(B)):
    la = dict(leaves(A[k], k))
    lb = dict(leaves(B[k], k))
    for p in sorted(set(la) | set(lb)):
        if p not in la or p not in lb:
            diffs.append(dict(var=p, issue="missing in one"))
            continue
        a, b = la[p], lb[p]
        if sp.issparse(a):
            a = a.toarray()
        if sp.issparse(b):
            b = b.toarray()
        if isinstance(a, str) or isinstance(b, str):
            n += 1
            same += int(a == b)
            if a != b:
                diffs.append(dict(var=p, issue="string differs"))
            continue
        a = np.asarray(a)
        b = np.asarray(b)
        n += 1
        if a.shape != b.shape:
            diffs.append(dict(var=p, issue=f"shape {a.shape} vs {b.shape}"))
            continue
        if a.dtype.kind in "fciub" and b.dtype.kind in "fciub":
            eq = np.array_equal(a, b, equal_nan=True) if a.dtype.kind in "fc" else np.array_equal(a, b)
            if eq:
                same += 1
            else:
                d = np.abs(a.astype(complex) - b.astype(complex))
                rel = d / np.maximum(np.abs(a.astype(complex)), 1e-300)
                diffs.append(dict(var=p, max_abs=float(np.nanmax(d)), max_rel=float(np.nanmax(rel)), n_diff=int(np.sum(d > 0))))
        else:
            same += int(np.array_equal(a, b))
res.update(n_leaves=n, n_bitwise_identical=same, n_different=len(diffs),
           max_abs_diff=max([d.get("max_abs", 0) for d in diffs] + [0.0]), diffs=diffs[:200])
print(json.dumps({k: v for k, v in res.items() if k != "diffs"}, indent=1))
for d in diffs[:40]:
    print(d)
if len(sys.argv) > 3:
    json.dump(res, open(sys.argv[3], "w", encoding="utf-8"), indent=1)
