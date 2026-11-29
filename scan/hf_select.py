"""heat_failures (critic FC-03/FC-04): select the run sets from ts_scan runs.csv.

usage: python -I hf_select.py <ts_scan/runs.csv> <out selection.json> [seed]

Groups (one representative ts_scan run per unique timestamp; the heat loop reads only the heat-load row,
so heat outcomes are identical across sets that share a timestamp on the same host [ts_scan §6, §9]):
  FAIL   every timestamp whose run has primary_class not in OK*, n_H_zero_nodes == 0 and in_H >= 20.001
  REG30  30 random heating-season timestamps that converged (OK*, n_H_zero_nodes == 0, in_H >= 20.001)
  ZERO5  5 fixed zero-demand examples (one N108-only, four Apr-Oct with 51 zero nodes)
  ZEROALL every zero-demand timestamp (for the optional full-coverage extension)
  HEAT503 every unique heating-season timestamp (n_H_zero_nodes == 0, in_H >= 20.001) = FAIL + converged (extension)
  N108   zero-demand timestamps with exactly one zero heat node (N108 only, 2019-03-31) (extension)
Representative set preference: D25 > C25 > A25 > C26 > B26 > A25q1 (A25 rows were run on compute-host; all
manifests are on gpu-host under runs/ts_scan/manifests).
"""
import csv
import json
import random
import sys

PREF = ["D25", "C25", "A25", "C26", "B26", "A25q1"]
ZERO5_TS = ["2019-03-31 02:00", "2019-04-09 14:00", "2019-07-21 14:15", "2019-08-12 19:00", "2019-10-17 08:00"]


def main():
    src, out = sys.argv[1], sys.argv[2]
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261025
    rows = list(csv.DictReader(open(src, encoding="utf-8")))
    by_ts = {}
    for r in rows:
        by_ts.setdefault(r["ts"], []).append(r)

    def rep(ts):
        rs = sorted(by_ts[ts], key=lambda r: PREF.index(r["set"]))
        return rs[0]

    def info(r):
        return {k: r[k] for k in ("run_id", "set", "ts", "host", "primary_class", "in_H", "n_H_zero_nodes", "Iter_H", "HS1_H")}

    nz = lambda r: int(float(r["n_H_zero_nodes"])) == 0
    heat = lambda r: float(r["in_H"]) >= 20.001
    ok = lambda r: r["primary_class"].startswith("OK")
    fail_ts = sorted({r["ts"] for r in rows if (not ok(r)) and nz(r) and heat(r)})
    conv_ts = sorted({r["ts"] for r in rows if ok(r) and nz(r) and heat(r)})
    assert not set(fail_ts) & set(conv_ts), "a timestamp both failed and converged"
    rng = random.Random(seed)
    reg = sorted(rng.sample(conv_ts, 30))
    zero_ts = sorted({r["ts"] for r in rows if not nz(r)})
    for t in ZERO5_TS:
        assert t in zero_ts, t
    sel = {
        "source": src, "seed": seed, "criteria": {
            "FAIL": "primary_class not OK*, n_H_zero_nodes==0, in_H>=20.001",
            "REG30": "random.Random(seed).sample(converged heating-season unique timestamps, 30)",
            "ZERO5": ZERO5_TS, "ZEROALL": "n_H_zero_nodes>0"},
        "counts": {"FAIL": len(fail_ts), "converged_heating_unique": len(conv_ts), "ZEROALL": len(zero_ts)},
        "FAIL": [info(rep(t)) for t in fail_ts],
        "REG30": [info(rep(t)) for t in reg],
        "ZERO5": [info(rep(t)) for t in ZERO5_TS],
        "ZEROALL": [info(rep(t)) for t in zero_ts],
        "HEAT503": [info(rep(t)) for t in sorted(set(fail_ts) | set(conv_ts))],
        "N108": [info(rep(t)) for t in zero_ts if int(float(rep(t)["n_H_zero_nodes"])) == 1],
    }
    json.dump(sel, open(out, "w", encoding="utf-8"), indent=1)
    print({k: len(sel[k]) for k in ("FAIL", "REG30", "ZERO5", "ZEROALL", "HEAT503", "N108")})


if __name__ == "__main__":
    main()
