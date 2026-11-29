"""Extract the year-long 15-min input series used by the scan from the IES-134 workbooks.

usage: python -I extract_inputs.py <v2025_dir> <v2026_dir> <demo_dir> <out_npz> <out_json>

Reads (openpyxl read_only, cached values):
  v2025: 负荷全年15分钟级数据.xlsx sheets 电/热/气/冷; 风机全年15分钟级数据.xlsx Sheet1 (WT1..WT5);
         光伏全年15分钟级数据.xlsx Sheet1 (PV1..PV15)
  v2026: 风机全年数据.xlsx Sheet1, 光伏全年数据.xlsx Sheet1 (load workbook is cell-identical to v2025,
         case_identity.md §5.1; the v2026 load workbook is also parsed here for P and compared).
Column -> node mapping: case_identity.md §4 (header names are asserted below).
Checks written to out_json:
  * headers equal the expected node lists; 35040 unique 15-min timestamps 2019-01-01 00:00 .. 2019-12-31 23:45
  * Demo row 1 == half-up rounding (3 dp; gas 2 dp) of the 2019-02-06 14:00 row for P/H/G/C/WT/PV (v2025)
"""
import datetime as dt
import json
import os
import sys
from decimal import Decimal, ROUND_HALF_UP

import numpy as np
import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_io  # noqa: E402

v25, v26, demo_dir, out_npz, out_json = sys.argv[1:6]
T0 = dt.datetime(2019, 1, 1)
EXPECT_TS = [T0 + dt.timedelta(minutes=15 * i) for i in range(35040)]
report = {}


def to_ts(x):
    if isinstance(x, dt.datetime):
        return x.replace(second=0, microsecond=0) if x.second == 0 else x
    if isinstance(x, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
            try:
                return dt.datetime.strptime(x.strip(), fmt)
            except ValueError:
                pass
    return None


def read_sheet(path, sheet, cols, expect_names, name_fn=lambda s: s):
    """Return (timestamps, array[n, len(cols)]) for the given 0-based columns."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet]
    it = ws.iter_rows(values_only=True)
    hdr = next(it)
    names = [name_fn(str(hdr[c]).strip()) for c in cols]
    assert names == expect_names, (path, sheet, names[:5], expect_names[:5])
    ts, vals, skipped = [], [], []
    for k, r in enumerate(it):
        t = to_ts(r[0]) if r and len(r) > 0 else None
        if t is None:
            skipped.append([k + 2, [str(v)[:20] for v in (r or [])[:4]]])
            continue
        ts.append(t)
        vals.append([float(r[c]) if r[c] is not None else np.nan for c in cols])
    wb.close()
    return ts, np.array(vals, float), skipped


def check_ts(ts, tag):
    ok = ts == EXPECT_TS
    report.setdefault("timestamps", {})[tag] = dict(n=len(ts), equals_expected_grid=ok,
                                                      first=str(ts[0]), last=str(ts[-1]))
    assert ok, tag


arrs = {}
L25 = os.path.join(v25, "负荷全年15分钟级数据.xlsx")
for key, sheet, nodes in (("P", "电", demo_io.E_NODES), ("H", "热", demo_io.H_NODES),
                          ("G", "气", demo_io.G_NODES), ("C", "冷", demo_io.C_NODES)):
    ts, a, sk = read_sheet(L25, sheet, list(range(1, 1 + len(nodes))), nodes)
    check_ts(ts, f"v2025_{key}")
    report.setdefault("skipped_rows", {})[f"v2025_{key}"] = sk
    report.setdefault("nan_count", {})[f"v2025_{key}"] = int(np.isnan(a).sum())
    arrs[key] = a
    print(key, a.shape, flush=True)

# v2026 load workbook: P only, compared cell-wise with v2025 (established identical; re-checked for P)
L26 = os.path.join(v26, "负荷全年数据.xlsx")
ts, a, sk = read_sheet(L26, "电负荷", list(range(1, 59)), demo_io.E_NODES)
report["v2026_P_equals_v2025_P"] = bool(np.array_equal(a, arrs["P"]))
print("v2026 P equal:", report["v2026_P_equals_v2025_P"], flush=True)

wt_name = lambda s: s.split("(")[0].strip()
for tag, d, fw, fp in (("25", v25, "风机全年15分钟级数据.xlsx", "光伏全年15分钟级数据.xlsx"),
                       ("26", v26, "风机全年数据.xlsx", "光伏全年数据.xlsx")):
    wb = openpyxl.load_workbook(os.path.join(d, fw), read_only=True, data_only=True)
    hdr = next(wb["Sheet1"].iter_rows(values_only=True))
    wb.close()
    cw = [i for i, h in enumerate(hdr) if h is not None and wt_name(str(h)) in demo_io.WT_COLS]
    ts, a, sk = read_sheet(os.path.join(d, fw), "Sheet1", cw, demo_io.WT_COLS, wt_name)
    check_ts(ts, f"v20{tag}_WT")
    report["skipped_rows"][f"v20{tag}_WT"] = sk
    arrs[f"WT{tag}"] = a
    wb = openpyxl.load_workbook(os.path.join(d, fp), read_only=True, data_only=True)
    hdr = next(wb["Sheet1"].iter_rows(values_only=True))
    wb.close()
    cp = [i for i, h in enumerate(hdr) if h is not None and wt_name(str(h)) in demo_io.PV_COLS]
    ts, a, sk = read_sheet(os.path.join(d, fp), "Sheet1", cp, demo_io.PV_COLS, wt_name)
    check_ts(ts, f"v20{tag}_PV")
    report["skipped_rows"][f"v20{tag}_PV"] = sk
    arrs[f"PV{tag}"] = a
    report.setdefault("columns", {})[f"WT{tag}"] = cw
    report["columns"][f"PV{tag}"] = cp
    print("WT/PV", tag, flush=True)


# Demo row 1 vs 2019-02-06 14:00 (data row 3512), half-up rounding
def half_up(x, nd):
    return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP))


r = EXPECT_TS.index(dt.datetime(2019, 2, 6, 14, 0))
report["row_2019_02_06_1400"] = r
chk = {}
for key, akey, nd in (("P", "P", 3), ("H", "H", 3), ("G", "G", 2), ("C", "C", 3), ("WT", "WT25", 3), ("PV", "PV25", 3)):
    demo_row = demo_io.read_demo_matrix(demo_dir, key)[0]
    wb_row = [half_up(v, nd) for v in arrs[akey][r]]
    mism = [(j, demo_row[j], wb_row[j], float(arrs[akey][r][j])) for j in range(len(demo_row)) if abs(demo_row[j] - wb_row[j]) > 1e-12]
    chk[key] = dict(n=len(demo_row), mismatches=mism)
report["demo_row1_vs_workbook_halfup"] = chk
print(json.dumps(chk)[:2000], flush=True)

np.savez_compressed(out_npz, ts=np.array([t.strftime("%Y-%m-%d %H:%M") for t in EXPECT_TS]), **arrs)
json.dump(report, open(out_json, "w", encoding="utf-8"), indent=1, ensure_ascii=False, default=str)
print("saved", out_npz)
