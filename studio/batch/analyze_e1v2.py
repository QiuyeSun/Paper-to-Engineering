"""E1-v2 pre-registered analysis (FROZEN_E1v2.md section 6).  Standard library only.

    python analyze_e1v2.py v2_results.json v1_results.json summary_v2.json [v1_reverified.json|-] [adjudication_v2.json v1_adjudication.json]

- v2 per condition (S-v2, U-v2): the v1 metrics (analyze_e1.summarize, same leak rule) plus the v2 metrics
  (strict IES134 endpoint = final-workspace gate pass; reference copies at 1e-12 and 1e-9; system-level and
  agent-level IES134 false self-acceptance; gate attempts and verdicts; tool calls).
- paired by paper: S-v2 vs U-v2 (reps present in both, as v1), and each v2 condition vs each v1 condition (v1
  records as published, unchanged; per paper the mean over the reps of each side).
- v1_reverified.json (optional): the v1 solutions re-checked with the v2 checker / gate (supplementary).
- adjudication_v2.json (optional, after the runs): {"cleared": {rid: why}} -- sensitivity analysis only; the v1
  side of that analysis uses the published v1 adjudication.json.
"""
from __future__ import annotations

import json
import statistics as st
import sys
from collections import Counter, defaultdict

import analyze_e1 as A

V2 = ("S", "U")
V1 = ("S", "F", "U")


def leak(r, cleared):
    return bool(r.get("leak_flags")) and r["rid"] not in cleared


def ep2(r, cleared=()):
    lk = leak(r, cleared)
    repro = bool(r.get("repro_success")) and not lk
    ver = bool(r.get("ies_verified")) and not lk
    strict = bool(r.get("ies_verified_strict")) and not lk
    return {"repro": repro, "ies_verified": ver, "e2e": repro and ver, "ies_verified_strict": strict,
            "e2e_strict": repro and strict, "score": float(r.get("score") or 0.0) if not lk else 0.0}


def ep1(r, cleared=()):
    lk = leak(r, cleared)
    repro = bool(r.get("repro_success")) and not lk
    ver = bool(r.get("ies_verified")) and not lk
    return {"repro": repro, "ies_verified": ver, "e2e": repro and ver, "score": float(r.get("score") or 0.0) if not lk else 0.0}


def _stats(xs):
    xs = list(xs)
    if not xs:
        return None
    return {"mean": round(st.mean(xs), 2), "median": round(st.median(xs), 2), "min": min(xs), "max": max(xs), "sum": sum(xs)}


def v2_extra(rs, cleared):
    e = [ep2(r, cleared) for r in rs]
    ies = [r for r in rs if r.get("ies_attempted")]
    out = {
        "n": len(rs),
        "ies_verified_strict": sum(x["ies_verified_strict"] for x in e),
        "e2e_strict": sum(x["e2e_strict"] for x in e),
        "final_ref_copy_1e12": sum(bool(r.get("ref_copy_1e12")) for r in rs),
        "final_ref_copy_1e9": sum(bool(r.get("ref_copy_1e9")) for r in rs),
        "final_gate_verdicts": dict(Counter(r.get("final_gate_verdict") or "no_ies_stage" for r in rs)),
        "agent_claimed_ies": sum(r.get("agent_claim_ies") is True for r in rs),
        "agent_false_accept_ies": sum(bool(r.get("false_accept_ies")) for r in rs),
        "system_claimed_ies": sum(r.get("system_claim_ies") is True for r in rs),
        "system_false_accept_ies": sum(bool(r.get("false_accept_ies_system")) for r in rs),
        "system_false_accept_ies_strict": sum(bool(r.get("false_accept_ies_strict")) for r in rs),
        "ies_sessions": _stats((r.get("ies_info") or {}).get("tries", 0) for r in ies),
    }
    gated = [r for r in rs if r.get("gated") and r.get("gate_attempts")]
    if gated:
        out["gate"] = {
            "n_gated_runs": len(gated),
            "accepted": sum(bool(r.get("gate_accepted")) for r in gated),
            "attempts": dict(Counter(int(r["gate_attempts"]) for r in gated)),
            "final_verdicts": dict(Counter(r.get("gate_verdict") for r in gated)),
            "first_verdicts": dict(Counter(((r.get("gate_history") or [{}])[0]).get("verdict") for r in gated)),
            "accepted_after_retry": sum(bool(r.get("gate_accepted")) and int(r["gate_attempts"]) > 1 for r in gated),
            "runs_with_ref_copy_attempt": sum((r.get("gate_ref_copy_attempts") or 0) > 0 for r in gated),
            "ref_copy_attempts": sum(r.get("gate_ref_copy_attempts") or 0 for r in gated),
        }
    tool = [r for r in rs if "tool_calls" in r]
    if tool:
        n_calls = lambda r: max(r.get("tool_log_calls") or 0, r.get("tool_calls") or 0)  # noqa: E731
        out["tool"] = {"runs": len(tool), "runs_with_call": sum(n_calls(r) > 0 for r in tool),
                       "calls": _stats(n_calls(r) for r in tool),
                       "calls_tool_log": _stats(r.get("tool_log_calls") or 0 for r in tool),
                       "calls_agent_commands": _stats(r.get("tool_calls") or 0 for r in tool),
                       "last_verdicts": dict(Counter((r.get("tool_verdicts") or ["no_call"])[-1] for r in tool))}
    return out


def per_paper(runs, conds, epf, cleared):
    d = defaultdict(lambda: defaultdict(list))
    for r in runs:
        if r["cond"] in conds:
            d[r["key"]][r["cond"]].append(epf(r, cleared))
    return d


def paired_cross(pa, ca, pb, cb, metrics):
    """Per paper: mean over all reps of side a minus mean over all reps of side b."""
    res = {}
    for m in metrics:
        diffs = []
        for key in sorted(set(pa) & set(pb)):
            xa, xb = pa[key].get(ca), pb[key].get(cb)
            if not xa or not xb:
                continue
            diffs.append(st.mean(float(v[m]) for v in xa) - st.mean(float(v[m]) for v in xb))
        w = sum(x > 1e-12 for x in diffs)
        l = sum(x < -1e-12 for x in diffs)
        res[m] = {"n_papers": len(diffs), "mean_diff": round(st.mean(diffs), 3) if diffs else None,
                  "papers_better": w, "papers_tied": len(diffs) - w - l, "papers_worse": l,
                  "sign_test_p": round(A.sign_test(w, l), 4)}
    return res


def analyse(v2, v1, cleared2=(), cleared1=()):
    A.CONDS = V2
    A.CLEARED = set(cleared2)
    base = A.summarize(v2)             # v1 metric definitions on the v2 runs
    base["paired"] = {k: v for k, v in base["paired"].items() if k == "S-U"}
    v2v = [r for r in v2 if A.valid(r)]
    for c in V2:
        if c in base["by_cond"]:
            base["by_cond"][c]["v2"] = v2_extra([r for r in v2v if r["cond"] == c], cleared2)
    # within v2, also the strict endpoint, paired by reps present in both (as analyze_e1)
    pp = defaultdict(lambda: defaultdict(dict))
    for r in v2v:
        pp[r["key"]][r["cond"]][r["rep"]] = ep2(r, cleared2)
    strict = {}
    for m in ("ies_verified_strict", "e2e_strict"):
        diffs = []
        for key, d in pp.items():
            reps = sorted(set(d.get("S", {})) & set(d.get("U", {})))
            if reps:
                diffs.append(st.mean(float(d["S"][x][m]) for x in reps) - st.mean(float(d["U"][x][m]) for x in reps))
        w, l = sum(x > 1e-12 for x in diffs), sum(x < -1e-12 for x in diffs)
        strict[m] = {"n_papers": len(diffs), "mean_diff": round(st.mean(diffs), 3) if diffs else None,
                     "papers_better": w, "papers_tied": len(diffs) - w - l, "papers_worse": l,
                     "sign_test_p": round(A.sign_test(w, l), 4)}
    base["paired"]["S-U_strict"] = strict
    # v2 vs v1 (v1 records unchanged, v1 endpoints as published)
    p2 = per_paper(v2v, V2, ep2, cleared2)
    p1 = per_paper([r for r in v1 if A.valid(r)], V1, ep1, cleared1)
    cross = {}
    for a in V2:
        for b in V1:
            cross[f"{a}v2-{b}v1"] = paired_cross(p2, a, p1, b, ("repro", "ies_verified", "e2e", "score"))
    base["cross_version"] = cross
    return base


def main():
    v2 = json.load(open(sys.argv[1]))["runs"]
    v1 = json.load(open(sys.argv[2]))["runs"]
    out = {"frozen_rule": analyse(v2, v1)}
    if len(sys.argv) > 4 and sys.argv[4] not in ("", "-"):
        rv = json.load(open(sys.argv[4]))["runs"]
        sup = {}
        for c in V1:
            rs = [x for x in rv if x["cond"] == c]
            sup[c] = {"n": len(rs), "v1_ies_verified": sum(bool(x.get("v1_ies_verified")) for x in rs),
                      "v2check_ies_verified": sum(bool(x.get("v2_ies_verified")) for x in rs),
                      "gate_strict_ies_verified": sum(bool(x.get("v2_ies_verified_strict")) for x in rs),
                      "ref_copy_1e12": sum(bool(x.get("v2check_identical")) for x in rs),
                      "ref_copy_1e9": sum(bool(x.get("gate_ref_copy_1e9")) for x in rs),
                      "changed_rids": [x["rid"] for x in rs if bool(x.get("v1_ies_verified")) != bool(x.get("v2_ies_verified"))]}
        out["v1_reverified_with_v2_checker"] = sup
    if len(sys.argv) > 5:
        cl = set(json.load(open(sys.argv[5]))["cleared"])
        v1_cl = set(json.load(open(sys.argv[6]))["cleared"]) if len(sys.argv) > 6 else set()
        out["adjudicated"] = analyse(v2, v1, cl, v1_cl)
        out["cleared"] = sorted(cl)
    json.dump(out, open(sys.argv[3], "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out["frozen_rule"]["by_cond"], ensure_ascii=False, indent=1)[:4000])


if __name__ == "__main__":
    main()
