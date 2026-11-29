"""Convergence / flag census of ref-v1 year runs (ref_batch_launch.sh output).

usage: python -I ref_census.py <out_dir> <inputs_year.mat> <name>=<batch_dir> [<name>=<batch_dir> ...]
       -> <out_dir>/census_summary.json, census_by_month.csv, census_rows_<name>.csv.gz (all rows, compact)

Per configuration: rows run, crash count, status (CONVERGED / FAILED with reasons), validity (VALID /
DISPATCH_INVALID), split by season class from the injected heat loads:
  HEAT   heating season: total heat load >= 20.001 MW and no zero heat-load node (scan definition)
  ZERO   at least one zero heat-load node (MH1 prunes stagnant sub-networks)
  SURPL  no zero node but total heat load < 20.001 MW (fixed CCHP 10 MW + HS2 10.001 MW exceed demand)
Classes and screens: scan/ref_classify.py, shared with the per-run summary scan/ref_summarize.py (heat/cold
temperature screens, and the physical heat-balance screen when the batch config has patches R09+R11).
CONVERGED_VALID means solved and dispatch-admissible; it is not a limit check: `outcome_by_season` splits it into
OK and OK_WITH_LIMIT_VIOLATIONS with the enforced T3 limits of cases/gates_v1.yaml (`limit_violations_by_season`
counts each limit among CONVERGED_VALID rows). Also: iteration statistics, HS1 < 0 counts, physical heat-balance
residuals, and cross-configuration transitions (e.g. asis failures that a patched profile solves).
"""
import csv
import gzip
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np
import scipy.io as sio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ref_classify as rc  # noqa: E402


def read_batch(d):
    """Rows of all census_*.csv chunks of a batch dir, and the batch config (the '# cfg {json}' line)."""
    rows, cfg = {}, None
    for f in sorted(os.listdir(d)):
        if not (f.startswith("census_") and f.endswith(".csv")):
            continue
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            lines = []
            for line in fh:
                if line.startswith("# cfg ") and cfg is None:
                    try:
                        cfg = json.loads(line[6:])
                    except ValueError:
                        cfg = None
                elif not line.startswith("#"):
                    lines.append(line)
        for r in csv.DictReader(lines):
            rows[int(r["row"])] = r
    return rows, cfg


def patches_on(cfg):
    if not cfg or not isinstance(cfg.get("patch"), dict):
        return []
    return [k for k, v in cfg["patch"].items() if v]


fnum = rc.fnum


def season(H):
    tot = H.sum(axis=1)
    zero = (H == 0).any(axis=1)
    return np.where(zero, "ZERO", np.where(tot >= 20.001, "HEAT", "SURPL"))


def main():
    out, inp = sys.argv[1], sys.argv[2]
    cfgs = dict(a.split("=", 1) for a in sys.argv[3:])
    os.makedirs(out, exist_ok=True)
    I = sio.loadmat(inp, variable_names=["H", "ts"])
    H = np.asarray(I["H"], float)
    ts = [str(t).strip() for t in I["ts"]]
    seas = season(H)
    limits, limit_notes = rc.enforced_limits()
    S = {"season_counts": dict(Counter(seas.tolist())), "configs": {},
         "limits_enforced": {k: list(v) for k, v in limits.items()}, "limit_notes": limit_notes,
         "classifier": "scan/ref_classify.py"}
    by_month = []
    status_of = {}
    for name, d in cfgs.items():
        R, bcfg = read_batch(d)
        phys = rc.phys_accounting(patches_on(bcfg))
        st = {}
        c = Counter()
        cs = defaultdict(Counter)
        reasons = Counter()
        lim = Counter()
        it_h = []
        hb = []
        hs1neg = Counter()
        screens = Counter()
        month = defaultdict(Counter)
        outc = defaultdict(Counter)
        lim_valid = defaultdict(Counter)
        compact = []
        for r, x in sorted(R.items()):
            sea = seas[r - 1]
            s = int(fnum(x["status"]))
            cls = rc.classify_census_row(x, phys)
            if cls == "SILENT_BAD_STATE":
                for k in rc.screens_failed(x.get("heat_T_oob"), x.get("cold_T_oob"), x.get("heat_bal_resid"), phys):
                    screens[k] += 1
            violated = rc.limit_flags(x, limits)[0] if s == 0 else []
            outc[sea][rc.outcome(cls, violated)] += 1
            if cls == "CONVERGED_VALID":
                for g in violated:
                    lim_valid[sea][g] += 1
            st[r] = cls
            c[cls] += 1
            cs[sea][cls] += 1
            m = int(ts[r - 1][5:7])
            month[m][cls] += 1
            if s != 0:
                for k in (x["fail_reasons"] or "?").split(";"):
                    reasons[k] += 1
                continue
            it_h.append(fnum(x["Iter_H"]))
            hb.append(abs(fnum(x["heat_bal_resid"])))
            if fnum(x["hs1_negative"]) > 0:
                hs1neg[sea] += 1
            for g in violated:
                lim[g] += 1
            if fnum(x.get("V_lim")) > 0:
                lim["V_outside_Edata_Vmin_Vmax"] += 1
            for k in ("n_rev_C", "cold_net_injection", "legacy_subst"):
                if fnum(x.get(k)) > 0:
                    screens[f"{k}>0"] += 1
            compact.append([r, ts[r - 1], sea, cls, rc.outcome(cls, violated), x["Iter_H"], x["HS1_H"],
                            x["HS1_H_main_formula"], x["heat_bal_resid"], x["n_pruned_nodes"], x["V_min"], x["gasP_min"],
                            x["gasP_max"], ";".join(violated), x["wall_s"]])
        status_of[name] = st
        it = np.array(it_h) if it_h else np.array([np.nan])
        S["configs"][name] = {
            "dir": d, "n_rows": len(R), "classes": dict(c), "heat_balance_screen": phys,
            "classes_by_season": {k: dict(v) for k, v in cs.items()},
            "outcome_by_season": {k: dict(v) for k, v in outc.items()},
            "limit_violations_by_season": {k: dict(v) for k, v in lim_valid.items()},
            "fail_reasons": dict(reasons), "hs1_negative_by_season": dict(hs1neg),
            "Iter_H_converged": {"min": float(np.nanmin(it)), "median": float(np.nanmedian(it)),
                                 "p99": float(np.nanpercentile(it, 99)), "max": float(np.nanmax(it))},
            "max_abs_heat_balance_resid_MW": float(max(hb)) if hb else None,
            "screens": dict(screens), "limit_flags_converged": dict(lim),
            "wall_s_total": float(sum(fnum(x["wall_s"]) for x in R.values())),
            "failed_rows": [[r, ts[r - 1], seas[r - 1], R[r]["fail_reasons"]] for r in sorted(R) if st[r] in ("FAILED", "CRASH")][:200],
        }
        for mth in range(1, 13):
            by_month.append({"config": name, "month": mth, **month[mth]})
        with gzip.open(os.path.join(out, f"census_rows_{name}.csv.gz"), "wt", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["row", "ts", "season", "class", "outcome", "Iter_H", "HS1_H", "HS1_H_main_formula",
                        "heat_bal_resid", "n_pruned_nodes", "V_min", "gasP_min", "gasP_max", "limits_violated", "wall_s"])
            w.writerows(compact)
    names = list(cfgs)
    trans = {}
    for a in names:
        for b in names:
            if a >= b:
                continue
            common = set(status_of[a]) & set(status_of[b])
            t = Counter((status_of[a][r], status_of[b][r]) for r in common)
            trans[f"{a} -> {b}"] = {f"{k[0]} -> {k[1]}": v for k, v in t.items()}
    S["transitions"] = trans
    json.dump(S, open(os.path.join(out, "census_summary.json"), "w", encoding="utf-8"), indent=1)
    keys = sorted({k for r in by_month for k in r if k not in ("config", "month")})
    with open(os.path.join(out, "census_by_month.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["config", "month"] + keys)
        w.writeheader()
        for r in by_month:
            w.writerow({k: r.get(k, 0) for k in ["config", "month"] + keys})
    for name in names:
        x = S["configs"][name]
        print(name, x["n_rows"], x["classes"], "by season", x["classes_by_season"], "reasons", x["fail_reasons"])
        print("  outcome by season", x["outcome_by_season"])


if __name__ == "__main__":
    main()
