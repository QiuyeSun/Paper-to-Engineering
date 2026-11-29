"""E1 pre-registered analysis (see FROZEN_E1.md section 6).  Reads results.json (all run records) and writes
summary.json plus a Markdown table block.  Standard library only.

    python analyze_e1.py results.json summary.json [adjudication.json]

adjudication.json (sensitivity analysis, added after the runs and reported separately from the frozen rule):
{"cleared": {"<rid>": "why the flagged command is not an access outside the run"}} -- flags of these runs are
dropped; the frozen primary analysis is always computed without it.
"""
from __future__ import annotations

import json
import math
import statistics as st
import sys
from collections import defaultdict

CONDS = ("S", "F", "U")


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided sign test (ties dropped)."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def valid(r):
    return not r.get("infra_error")


CLEARED = set()


def leak(r):
    """Primary integrity rule: an agent command / changed path reaching outside the run (exp_e1.leak_flags).
    orchestrator.sealed_access (whole-transcript text match) is reported separately, not used here."""
    return bool(r.get("leak_flags")) and r["rid"] not in CLEARED


def ep(r):
    """Endpoints of one run; a leak-flagged run counts as failure on (i)-(ii) in the primary analysis."""
    lk = leak(r)
    i = bool(r.get("repro_success")) and not lk
    ii = bool(r.get("ies_verified")) and not lk
    return {"repro": i, "allpass": bool(r.get("all_targets_pass")) and not lk, "ies_completed": bool(r.get("ies_completed")),
            "ies_verified": ii, "e2e": i and ii, "score": float(r.get("score") or 0.0) if not lk else 0.0}


def summarize(runs):
    runs = [r for r in runs if valid(r)]
    out = {"n_runs_valid": len(runs), "orch_sealed_access_text_flag": [r["rid"] for r in runs if r.get("sealed_access_orch")], "by_cond": {}, "paired": {}, "by_stratum": {}, "leak_flagged": [], "per_paper": {}}
    by = defaultdict(list)
    for r in runs:
        by[r["cond"]].append(r)
        if leak(r):
            out["leak_flagged"].append({"rid": r["rid"], "cond": r["cond"], "key": r["key"], "flags": r.get("leak_flags")})
    for c in CONDS:
        rs = by.get(c, [])
        if not rs:
            continue
        e = [ep(r) for r in rs]
        sc = [x["score"] for x in e]
        walls = [r["agent_wall_s"] / 60 for r in rs]
        toks = [r["tokens"] / 1e6 for r in rs]
        out["by_cond"][c] = {
            "n": len(rs),
            "repro_success": sum(x["repro"] for x in e),
            "all_targets_pass": sum(x["allpass"] for x in e),
            "score_mean": round(st.mean(sc), 3), "score_min": min(sc), "score_max": max(sc),
            "ies_attempted": sum(bool(r.get("ies_attempted")) for r in rs),
            "ies_completed": sum(x["ies_completed"] for x in e),
            "ies_not_applicable": sum(str(r.get("ies_applicable") or "").lower() == "no" for r in rs),
            "ies_verified": sum(x["ies_verified"] for x in e),
            "e2e_success": sum(x["e2e"] for x in e),
            "claimed_repro": sum(r.get("system_claim_repro") is True for r in rs),
            "false_accept_repro": sum(bool(r.get("false_accept_repro")) for r in rs),
            "agent_claimed_repro": sum(r.get("agent_claim_repro") is True for r in rs),
            "agent_false_accept_repro": sum(bool(r.get("agent_false_accept_repro")) for r in rs),
            "claimed_ies": sum(r.get("agent_claim_ies") is True for r in rs),
            "false_accept_ies": sum(bool(r.get("false_accept_ies")) for r in rs),
            "wall_min_mean": round(st.mean(walls), 1), "wall_min_median": round(st.median(walls), 1),
            "wall_min_min": round(min(walls), 1), "wall_min_max": round(max(walls), 1),
            "tokens_M_mean": round(st.mean(toks), 2), "tokens_M_median": round(st.median(toks), 2),
            "tokens_M_min": round(min(toks), 2), "tokens_M_max": round(max(toks), 2),
            "coder_rounds_mean": round(st.mean(r["n_coder_rounds"] for r in rs), 2),
            "sessions_mean": round(st.mean(r["n_sessions"] for r in rs), 2),
            "any_timeout": sum(bool(r.get("any_timeout")) for r in rs),
            "any_token_cap": sum(bool(r.get("any_token_cap")) for r in rs),
            "hardcode_runs": sum((r.get("hardcode_hits") or 0) > 0 for r in rs),
        }
    # paired by paper: per-paper mean over the reps present in BOTH conditions
    pp = defaultdict(lambda: defaultdict(dict))
    strat = {}
    for r in runs:
        pp[r["key"]][r["cond"]][r["rep"]] = ep(r)
        strat[r["key"]] = r["stratum"]
    for key, d in sorted(pp.items()):
        out["per_paper"][key] = {"stratum": strat[key]}
        for c in CONDS:
            if c in d:
                vals = list(d[c].values())
                out["per_paper"][key][c] = {m: round(st.mean(float(v[m]) for v in vals), 3) for m in ("repro", "e2e", "ies_verified", "score")}
                out["per_paper"][key][c]["reps"] = len(vals)
    for a, b in (("S", "F"), ("S", "U"), ("F", "U")):
        res = {}
        for m in ("repro", "e2e", "ies_verified", "score"):
            diffs = []
            for key, d in pp.items():
                reps = sorted(set(d.get(a, {})) & set(d.get(b, {})))
                if not reps:
                    continue
                xa = st.mean(float(d[a][r][m]) for r in reps)
                xb = st.mean(float(d[b][r][m]) for r in reps)
                diffs.append(xa - xb)
            w = sum(x > 1e-12 for x in diffs)
            l = sum(x < -1e-12 for x in diffs)
            res[m] = {"n_papers": len(diffs), "mean_diff": round(st.mean(diffs), 3) if diffs else None,
                      "min_diff": round(min(diffs), 3) if diffs else None, "max_diff": round(max(diffs), 3) if diffs else None,
                      "papers_better": w, "papers_tied": len(diffs) - w - l, "papers_worse": l, "sign_test_p": round(sign_test(w, l), 4)}
        out["paired"][f"{a}-{b}"] = res
    for s in sorted(set(strat.values())):
        out["by_stratum"][s] = {}
        for c in CONDS:
            rs = [r for r in by.get(c, []) if r["stratum"] == s]
            if rs:
                e = [ep(r) for r in rs]
                out["by_stratum"][s][c] = {"n": len(rs), "repro": sum(x["repro"] for x in e),
                                           "ies_verified": sum(x["ies_verified"] for x in e), "e2e": sum(x["e2e"] for x in e)}
    return out


def main():
    global CLEARED
    runs = json.load(open(sys.argv[1]))["runs"]
    s = summarize(runs)
    if len(sys.argv) > 3:
        CLEARED = set(json.load(open(sys.argv[3]))["cleared"])
        s = {"frozen_rule": s, "adjudicated": summarize(runs), "cleared": sorted(CLEARED)}
    json.dump(s, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
    print(json.dumps(s.get("by_cond") or s["frozen_rule"]["by_cond"], ensure_ascii=False, indent=1)[:2000])


if __name__ == "__main__":
    main()
