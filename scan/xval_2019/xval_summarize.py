"""Text tables of a cross-validation comparison (xval_compare.py outputs) for the report.

usage: python -I xval_summarize.py cmp.json cmp.npz [--exclude-structural] [--rows rows.txt] [--title T]
                                   [--npz inputs_year.npz] [--csv table.csv]
Per field: rows compared, max |A-B| over all rows, the same without the rows whose heat-flow direction differs
(two solution branches, if --exclude-structural), the 99.9th percentile, the max normwise relative difference, and
where the maximum occurs. --rows restricts the statistics to a subset (e.g. the stratified tight sample).
The excluded rows come from the full structural list of xval_compare.py ('rows'); an older comparison without it is
mapped through its listed outliers, and the run stops if that cannot account for every branch timestamp.
The text table names the row of the maximum (its timestamp with --npz; for the internal report). The CSV, which goes
into docs/dataset/, names only the MONTH of the maximum: no per-timestamp entries in repository tables (RQ-A holdout
hygiene, cases/tests/test_repo_layout.py::test_no_holdout_secret_in_repository_files).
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


def table(cmp_json, cmp_npz, exclude_structural=False, rows=None, title="", csv_rows=None):
    d = json.loads(Path(cmp_json).read_text(encoding="utf-8"))
    C = dict(np.load(cmp_npz))
    r_all = C["rows"]
    keep = np.ones(len(r_all), bool)
    if rows is not None:
        keep &= np.isin(r_all, rows)
    excl = np.zeros(len(r_all), bool)
    if exclude_structural:
        hfd = d["structural"]["heat_flow_direction"]
        if "rows" in hfd:                            # full list (xval_compare.py, current)
            bad_rows = set(int(r) for r in hfd["rows"])
        else:                                        # older output: map timestamps through the listed outliers
            ts_bad = set(hfd["ts"])
            bad_rows = {o["row"] for o in d["outliers"] if o["ts"] in ts_bad}
            if len(bad_rows) != hfd["n_disagree"] or len(ts_bad) != hfd["n_disagree"]:
                raise SystemExit(f"{cmp_json}: {hfd['n_disagree']} branch rows, only {len(bad_rows)} recoverable from the "
                                 "listed outliers; rerun xval_compare.py (it lists every structural row)")
        excl = np.isin(r_all, list(bad_rows))
    lines = [title, f"rows compared: {int(keep.sum())}" + (f"; rows on another branch excluded in column 'max*': {int((excl & keep).sum())}"
                                                          if exclude_structural else ""),
             f"{'field':<11} {'unit':<5} {'max abs':>10} {'max* abs':>10} {'p99.9':>10} {'p50':>10} {'max rel*':>10}  ts of max*"]
    for k, (car, kind, size, unit, desc) in xc.LAYOUT.items():
        v = C[k][keep]
        rel = C[k + "__rel"][keep]
        e = excl[keep]
        ok = np.isfinite(v)
        if not ok.any():
            lines.append(f"{k:<11} {unit:<5} {'-':>10}")
            continue
        vs = np.where(e, np.nan, v)
        i = int(np.nanargmax(vs)) if np.isfinite(vs).any() else int(np.nanargmax(v))
        rr = r_all[keep][i]
        lines.append(f"{k:<11} {unit:<5} {np.nanmax(v):10.2e} {np.nanmax(vs):10.2e} {np.nanpercentile(v, 99.9):10.2e} "
                     f"{np.nanpercentile(v, 50):10.2e} {np.nanmax(np.where(e, np.nan, rel)):10.2e}  {int(rr)}")
        if csv_rows is not None:
            csv_rows.append([k, car, unit, int(ok.sum()), f"{np.nanmax(v):.3e}", f"{np.nanmax(vs):.3e}",
                             f"{np.nanpercentile(v, 99.9):.3e}", f"{np.nanpercentile(v, 50):.3e}",
                             f"{np.nanmax(np.where(e, np.nan, rel)):.3e}", int(rr)])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmp_json")
    ap.add_argument("cmp_npz")
    ap.add_argument("--exclude-structural", action="store_true")
    ap.add_argument("--rows")
    ap.add_argument("--title", default="")
    ap.add_argument("--npz", help="inputs_year.npz: print timestamps instead of row numbers")
    ap.add_argument("--csv", help="also write the table as CSV (timestamps need --npz)")
    a = ap.parse_args(argv)
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1) - 1) if a.rows else None
    crow = [] if a.csv else None
    txt = table(a.cmp_json, a.cmp_npz, a.exclude_structural, rows, a.title, crow)
    if a.csv:
        if not a.npz:
            raise SystemExit("--csv needs --npz (the month of each maximum)")
        months = [str(t)[:7] for t in xc.load_year_npz(a.npz)["ts"]]
        with open(a.csv, "w", encoding="utf-8", newline="") as fh:
            fh.write("field,carrier,unit,n_rows,max_abs_all,max_abs_same_branch,p99_9_abs,p50_abs,max_rel_same_branch,month_of_max_same_branch\n")
            for r in crow:
                r[-1] = months[r[-1]]
                fh.write(",".join(str(x) for x in r) + "\n")
    if a.npz:
        D = xc.load_year_npz(a.npz)
        ts = [str(t)[:16] for t in D["ts"]]
        out = []
        for line in txt.splitlines():
            parts = line.rsplit("  ", 1)
            if len(parts) == 2 and parts[1].strip().isdigit():
                line = parts[0] + "  " + ts[int(parts[1])]
            out.append(line)
        txt = "\n".join(out)
    print(txt)


if __name__ == "__main__":
    main()
