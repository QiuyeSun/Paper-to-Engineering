"""Compare two collections of solved states (xval_common LAYOUT), e.g. ref-v1 vs iescore, field by field.

usage: python -I xval_compare.py A.npz B.npz --npz inputs_year.npz --out cmp.json [--rows rows.txt] [--mode default|tight]
                                 [--per-row per_row.npz] [--top 40]
For every field and every timestamp: d = max over elements of |A - B| (elements finite in both), the normwise relative
difference d / max(max|A|, floor), and the number of elements whose finiteness differs (e.g. an MH1-pruned node in one
engine only). Statistics over timestamps (max, p50, p90, p99, p99.9, argmax timestamp/element and both values) are
reported for all compared rows and per class:
  MH1      some heat node pruned (source-free zero-demand sub-network), A's record
  heating  total heat load >= 20.001 MW (the fixed CCHP + HS2 dispatch) and no MH1 node
  surplus  the rest (load below the fixed dispatch, no pruned node)
Rows are compared only where both engines converged; status / validity / pruning / flow-reversal disagreements are
counted separately and listed in full (rows and timestamps, no truncation: they decide the outlier set and the
branch exclusion of xval_summarize.py). A row is an OUTLIER when some field exceeds its threshold (THRESHOLDS[mode],
native units, absolute and normwise-relative both exceeded) or a structural item differs; n_outliers counts all of
them, and the first --top (default 40; 0 = all) are listed with their worst fields.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import xval_common as xc  # noqa: E402

FLOOR = {"p.u.": 1.0, "deg": 1.0, "MW": 1.0, "Mvar": 1.0, "m3/h": 1.0, "kPa": 1.0, "t/h": 1.0, "degC": 1.0}
# (abs, rel) thresholds; a field is out of tolerance only when BOTH are exceeded
THRESHOLDS = {
    # default tolerance: ref-v1 stops on flow increments 0.01 t/h (heat, cold) and 1e-3 m3/h (gas) and on 1e-4 K
    # (heat temperature step); MATPOWER pf.tol 1e-10. iescore converges to 1e-11 kg/s. Allow 10x the stopping rule.
    "default": {"t/h": (0.1, 1e-3), "degC": (1e-3, 1e-5), "MW": (1e-3, 1e-4), "Mvar": (1e-3, 1e-4),
                "m3/h": (1e-2, 1e-5), "kPa": (1e-3, 1e-5), "p.u.": (1e-6, 1e-6), "deg": (1e-4, 1e-5)},
    "tight": {u: (1e-8, 1e-8) for u in FLOOR},
}
QUANTILES = (50, 90, 99, 99.9)


def classes(A: dict, heat_load: np.ndarray) -> np.ndarray:
    c = np.full(len(heat_load), "surplus", dtype=object)
    c[heat_load >= 20.001] = "heating"
    c[np.nan_to_num(A["n_pruned"]) > 0] = "MH1"
    return c


def field_diffs(a: np.ndarray, b: np.ndarray, unit: str) -> tuple:
    a2 = a if a.ndim == 2 else a[:, None]
    b2 = b if b.ndim == 2 else b[:, None]
    fa, fb = np.isfinite(a2), np.isfinite(b2)
    both = fa & fb
    d = np.where(both, np.abs(a2 - b2), np.nan)
    with np.errstate(all="ignore"):
        dmax = np.nanmax(np.where(both, d, -np.inf), axis=1)
        dmax[~both.any(axis=1)] = np.nan
        arg = np.nanargmax(np.where(both, d, -np.inf), axis=1)
        scale = np.maximum(np.nanmax(np.where(fa, np.abs(a2), 0.0), axis=1), FLOOR.get(unit, 1.0))
    nan_mis = np.sum(fa != fb, axis=1)
    return dmax, dmax / scale, arg, nan_mis


def stats(v: np.ndarray, rows: np.ndarray, ts: np.ndarray, extra=None) -> dict:
    ok = np.isfinite(v)
    if not ok.any():
        return {"n": 0}
    vv = v[ok]
    i = int(rows[ok][np.argmax(vv)])
    out = {"n": int(ok.sum()), "max": float(vv.max()), "ts_max": str(ts[i]), "row_max": i}
    out.update({f"p{q:g}": float(np.percentile(vv, q)) for q in QUANTILES})
    if extra:
        out.update(extra(i))
    return out


def compare(A: dict, B: dict, ts: np.ndarray, heat_load: np.ndarray, rows=None, mode="default", top=40) -> tuple:
    n = len(ts)
    rows = np.arange(n) if rows is None else np.asarray(rows)
    sa, sb = A["status"][rows], B["status"][rows]
    conv = rows[(sa == 0) & (sb == 0)]
    cls = classes(A, heat_load)
    out = {"mode": mode, "n_rows": int(len(rows)), "n_both_converged": int(len(conv)),
           "status": {"A": {str(int(k)): int(np.sum(sa == k)) for k in np.unique(sa)},
                      "B": {str(int(k)): int(np.sum(sb == k)) for k in np.unique(sb)}},
           "classes": {c: int(np.sum(cls[conv] == c)) for c in ("heating", "MH1", "surplus")},
           "thresholds": {u: list(t) for u, t in THRESHOLDS[mode].items()}}
    # structural agreement
    struct, struct_rows = {}, []
    for k in ("valid", "n_pruned"):
        dis = conv[A[k][conv] != B[k][conv]]
        struct[k] = {"n_disagree": int(len(dis)), "rows": [int(r) for r in dis], "ts": [str(ts[r]) for r in dis]}
        struct_rows.append(dis)
    thr_m = 1e-6                                     # t/h; below this a flow sign is not a branch indicator
    sgn = lambda m: np.where(np.abs(m) > thr_m, np.sign(m), 0)
    rev = conv[np.any((sgn(A["h_m"][conv]) * sgn(B["h_m"][conv])) < 0, axis=1)]
    struct["heat_flow_direction"] = {"n_disagree": int(len(rev)), "rows": [int(r) for r in rev], "ts": [str(ts[r]) for r in rev],
                                     "pipes": {str(ts[r]): [int(k) + 1 for k in np.where(sgn(A["h_m"][r]) * sgn(B["h_m"][r]) < 0)[0]]
                                               for r in rev}}
    struct_rows.append(rev)
    out["structural"] = struct
    out["structural_rows"] = "0-based dataset rows (timestamps in the inputs file); every disagreement is listed"
    per_row = {"rows": conv}
    fields = {}
    worst = np.zeros(len(conv))
    worst_field = np.full(len(conv), "", dtype=object)
    for name, (carrier, kind, size, unit, _desc) in xc.LAYOUT.items():
        d, rel, arg, nan_mis = field_diffs(A[name][conv], B[name][conv], unit)
        per_row[name] = d
        per_row[name + "__rel"] = rel
        ta, tr = THRESHOLDS[mode][unit]
        ratio = np.minimum(d / ta, rel / tr)        # > 1 only when both are exceeded
        better = np.nan_to_num(ratio, nan=0.0) > worst
        worst = np.where(better, np.nan_to_num(ratio, nan=0.0), worst)
        worst_field[better] = name

        def extra(i, name=name, kind=kind):
            j = int(np.where(conv == i)[0][0])
            e = int(arg[j])
            a_v = A[name][i] if A[name].ndim == 1 else A[name][i, e]
            b_v = B[name][i] if B[name].ndim == 1 else B[name][i, e]
            return {"element": (e + 1) if kind != "scalar" else None, "A": float(a_v), "B": float(b_v)}
        f = {"carrier": carrier, "kind": kind, "unit": unit, "abs": stats(d, conv, ts, extra),
             "rel": stats(rel, conv, ts), "n_rows_nan_mismatch": int(np.sum(nan_mis > 0)),
             "n_rows_out": int(np.sum(np.nan_to_num(ratio) > 1)),
             "by_class": {c: stats(d[cls[conv] == c], conv[cls[conv] == c], ts) for c in ("heating", "MH1", "surplus")}}
        fields[name] = f
    out["fields"] = fields
    struct_bad = np.unique(np.concatenate([np.asarray(x, int) for x in struct_rows]))
    o_idx = np.where((worst > 1) | np.isin(conv, struct_bad))[0]
    o_idx = o_idx[np.argsort(-worst[o_idx], kind="stable")]
    out["n_outliers"] = int(len(o_idx))
    lst = []
    for j in (o_idx if top <= 0 else o_idx[:top]):
        r = int(conv[j])
        items = sorted(((per_row[k][j] / THRESHOLDS[mode][xc.LAYOUT[k][3]][0], k) for k in xc.LAYOUT
                        if np.isfinite(per_row[k][j])), reverse=True)[:4]
        lst.append({"row": r, "ts": str(ts[r]), "class": cls[r], "worst_ratio": float(worst[j]), "worst_field": worst_field[j],
                    "fields": {k: float(per_row[k][j]) for _x, k in items},
                    "A": {k: float(A[k][r]) for k in ("HS1_exact", "n_pruned", "n_rev_h", "it_h", "ladder", "valid")},
                    "B": {k: float(B[k][r]) for k in ("HS1_exact", "n_pruned", "n_rev_h", "it_h", "ladder", "valid")}})
    out["outliers"] = lst
    out["outliers_listed"] = f"{len(lst)} of {len(o_idx)} (--top {top})"
    per_row["worst_ratio"] = worst
    return out, per_row


def heat_load_of(npz) -> tuple:
    D = xc.load_year_npz(npz)
    return np.array([str(t)[:16] for t in D["ts"]]), np.asarray(D["H"], float).sum(axis=1)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("A")
    ap.add_argument("B")
    ap.add_argument("--npz", required=True, help="inputs_year.npz (timestamps and heat loads)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows", help="1-based rows to compare (default: all)")
    ap.add_argument("--mode", default="default", choices=sorted(THRESHOLDS))
    ap.add_argument("--per-row")
    ap.add_argument("--top", type=int, default=40, help="outliers listed in full (0 = all; n_outliers always counts all)")
    a = ap.parse_args(argv)
    A, ma = xc.load_npz(a.A)
    B, mb = xc.load_npz(a.B)
    ts, hl = heat_load_of(a.npz)
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1) if a.rows else None
    out, per_row = compare(A, B, ts, hl, rows, a.mode, a.top)
    out["A"] = {"file": Path(a.A).name, **{k: ma.get(k) for k in ("engine", "label", "spec", "profile", "topology", "wtpv", "tight", "iescore_version")}}
    out["B"] = {"file": Path(a.B).name, **{k: mb.get(k) for k in ("engine", "label", "spec", "profile", "topology", "wtpv", "tight", "iescore_version")}}
    Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    if a.per_row:
        np.savez_compressed(a.per_row, **{k: np.asarray(v, dtype=float if k != "rows" else int) for k, v in per_row.items()})
    brief = {k: v["abs"].get("max") for k, v in out["fields"].items()}
    print(json.dumps({"n_both_converged": out["n_both_converged"], "n_outliers": out["n_outliers"],
                      "structural": {k: v["n_disagree"] for k, v in out["structural"].items()},
                      "max_abs": brief}, indent=0))


if __name__ == "__main__":
    main()
