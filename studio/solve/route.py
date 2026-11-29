"""Explicit branch rules of the problem-solving chain (scope gate, online mode, full-text precedence).  stdlib only.

Pure functions over the agents' JSON outputs (problem card, local / online candidates) so the controller's decisions
are deterministic, testable and recorded in the job (job.json "route", mirrored to out/route.json).  The agents'
prompts describe the same rules, but the controller enforces them here: an agent's request is an input, not the
decision.

Decision order (first rule that fires wins; every rule checked is written to the trace):

  after analyze  -- scope_gate(card)
    G1  card.scope_check.well_posed is false                              -> STOP (ill_posed)
    G2  >= 2 of the out-of-scope signals agree                           -> STOP (out_of_scope)
          S1 card.scope_check.network_computation is false
          S2 task_type missing or not one of the network-computation types (e.g. "other")
          S3 no recognised energy carrier in system.carriers
    G3  exactly 1 signal                                                  -> DOUBT (continue, re-checked after retrieve)
    G4  no signal                                                         -> CONTINUE

  after retrieve -- route_after_retrieve(card, local, scope)
    R1  gate STOP                                                         -> branch stop
    R2  gate DOUBT and the library has nothing (coverage not_found or no candidates)
                                                                          -> branch stop (out_of_scope)
    R3  coverage not_found -> online full (scope local: none); local full-text requests are dropped, the selection is
        made among the papers found online, after the online step
    R4  coverage partial (or "solved" with top fit < 75 or need_online)   -> online full (scope local: none);
        the full-text decision waits for the online candidates
    R5  coverage solved -> online quick check (scope auto) / full (online, novel) / none (local); the selected method
        is the local top candidate:
          R5a its full text is present locally (reproduced-library dossier, or delivered in this job) -> no request
          R5b missing and an agent asked for it                         -> request that paper only
          R5c missing and nobody asked for it                           -> no request (abstract suffices)
    branch label = stop > fulltext (a request now) > online (full search) > local       (the E3 branch order)

  at the fulltext step -- plan_fulltext(local, online, scope, ...)
    F0  stopped                                                           -> nothing
    F1  selection: not_found -> best ONLINE candidate only; solved with the top local full text present -> the local
        top, unless an online candidate's fit exceeds it by >= OVERRIDE_MARGIN; otherwise the best of local + online
        (ties: local reproduced first).  scope novel selects the top 2 (a combination needs both).
    F2  per selected paper: full text present -> no request; missing and requested by an agent -> request;
        missing and not requested -> no request
    F3  every other request is dropped, with the reason
"""
from __future__ import annotations

import re

NETWORK_TASKS = ("power_flow", "energy_flow", "optimal_flow", "dynamic_simulation", "probabilistic_flow",
                 "state_estimation", "stability", "sensitivity", "convergence_improvement")
CARRIERS = ("electric", "gas", "heat", "cold", "hydrogen", "steam")
CARRIER_ALIASES = {"electricity": "electric", "power": "electric", "electrical": "electric", "thermal": "heat",
                   "heating": "heat", "cooling": "cold", "natural_gas": "gas", "h2": "hydrogen"}
DOSSIER_TIERS = ("reproduced", "partial", "failed")  # papers the platform tried: dossier + code in library/methods/
SOLVED_MIN_FIT = 75  # same threshold as the quick online check (runner.need_online)
OVERRIDE_MARGIN = 10  # an online paper replaces a solved, locally available method only when clearly better
COVERAGES = ("solved", "partial", "not_found")

STOP_ZH = {"ill_posed": "问题在物理或数学上不适定，按原题无法给出有意义的计算结果",
           "out_of_scope": "问题不属于本平台覆盖的能源网络潮流/能流/状态计算",
           "out_of_scope_not_covered": "问题范围存疑，且本地方法库没有对口方法"}


def _norm_title(s):
    return re.sub(r"[^a-z0-9一-鿿]", "", (s or "").lower())[:80]


def _doi(x):
    d = str((x or {}).get("doi") or "").strip().lower()
    k = str((x or {}).get("key") or (x or {}).get("ref") or "")
    if not d and k.lower().startswith("doi:"):
        d = k[4:].strip().lower()
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", d)


def ident(x):
    """Identifiers of a paper record (candidate or request): key, doi, normalised title."""
    x = x or {}
    out = set()
    k = str(x.get("key") or x.get("ref") or "").strip()
    if k:
        out.add("k:" + k)
    d = _doi(x)
    if d:
        out.add("d:" + d)
    t = _norm_title(x.get("title"))
    if len(t) >= 12:
        out.add("t:" + t)
    return out


def same_paper(a, b):
    return bool(ident(a) & ident(b))


def _fit(c):
    try:
        return float((c or {}).get("fit") or 0)
    except (TypeError, ValueError):
        return 0.0


def _rank(c):
    try:
        return int((c or {}).get("rank") or 999)
    except (TypeError, ValueError):
        return 999


def coverage(local):
    c = str((local or {}).get("coverage") or "").strip()
    return c if c in COVERAGES else "partial"  # unknown or missing: treat as partial (search on, decide later)


def carriers(card):
    out = []
    for c in ((card or {}).get("system") or {}).get("carriers") or []:
        c = str(c).strip().lower().replace(" ", "_")
        c = CARRIER_ALIASES.get(c, c)
        if c in CARRIERS and c not in out:
            out.append(c)
    return out


def _cands(d):
    return [c for c in (d or {}).get("candidates") or [] if isinstance(c, dict)]


def best(cands):
    """Highest fit; ties: better (lower) rank, then a reproduced-library tier."""
    cs = [c for c in cands if isinstance(c, dict)]
    if not cs:
        return None
    return sorted(cs, key=lambda c: (-_fit(c), _rank(c), 0 if c.get("tier") in DOSSIER_TIERS else 1))[0]


def has_fulltext(c, dossier_keys=None, delivered=()):
    """Full text present locally: a reproduced-library paper (dossier + code), or delivered in this job."""
    if not c:
        return False
    key = str(c.get("key") or c.get("ref") or "")
    if dossier_keys is not None:
        if key and key in dossier_keys:
            return True
    elif c.get("tier") in DOSSIER_TIERS:
        return True
    return any(same_paper(c, d) for d in delivered or ())


def solved_locally(local):
    """The library solves it: coverage solved, no need_online, top fit >= SOLVED_MIN_FIT (runner.need_online)."""
    top = max([_fit(c) for c in _cands(local)] or [0])
    return coverage(local) == "solved" and not (local or {}).get("need_online") and top >= SOLVED_MIN_FIT


def online_mode(local, scope):
    """none | quick | full -- identical to the earlier runner.need_online()."""
    if scope == "local":
        return "none"
    if scope in ("online", "novel"):
        return "full"
    return "quick" if solved_locally(local) else "full"


# ---- scope gate ----------------------------------------------------------------------------------
def scope_gate(card):
    card = card if isinstance(card, dict) else {}
    sc = card.get("scope_check") if isinstance(card.get("scope_check"), dict) else {}
    trace, sig = [], []
    wp = sc.get("well_posed")
    trace.append({"rule": "G1", "test": "scope_check.well_posed == false", "value": wp, "fired": wp is False})
    if wp is False:
        return {"decision": "stop", "code": "ill_posed", "signals": ["ill_posed"], "trace": trace,
                "reason_zh": str(sc.get("reason_zh") or STOP_ZH["ill_posed"])}
    nc = sc.get("network_computation")
    tt = card.get("task_type")
    cs = carriers(card)
    if nc is False:
        sig.append("S1:not_network_computation")
    if tt not in NETWORK_TASKS:
        sig.append(f"S2:task_type={tt}")
    if not cs:
        sig.append("S3:no_energy_carrier")
    trace.append({"rule": "G2", "test": ">=2 of S1 network_computation==false, S2 task_type not a network task, "
                  "S3 no energy carrier", "value": {"network_computation": nc, "task_type": tt, "carriers": cs},
                  "signals": sig, "fired": len(sig) >= 2})
    if len(sig) >= 2:
        return {"decision": "stop", "code": "out_of_scope", "signals": sig, "trace": trace,
                "reason_zh": str(sc.get("reason_zh") or STOP_ZH["out_of_scope"])}
    trace.append({"rule": "G3", "test": "exactly 1 signal", "fired": len(sig) == 1})
    if sig:
        return {"decision": "doubt", "code": None, "signals": sig, "trace": trace, "reason_zh": str(sc.get("reason_zh") or "")}
    trace.append({"rule": "G4", "test": "no signal", "fired": True})
    return {"decision": "continue", "code": None, "signals": [], "trace": trace, "reason_zh": ""}


# ---- after retrieve ------------------------------------------------------------------------------
def route_after_retrieve(card, local, scope="auto", gate=None, dossier_keys=None, delivered=()):
    gate = gate or scope_gate(card)
    cov = coverage(local)
    cands = _cands(local)
    trace = [{"rule": "R1", "test": "scope gate stop", "value": gate["decision"], "fired": gate["decision"] == "stop"}]
    res = {"stage": "after_retrieve", "scope": scope, "coverage": cov, "gate": gate["decision"], "signals": gate.get("signals"),
           "online": "none", "selected": None, "fulltext_now": [], "deferred": False, "stop": None}
    if gate["decision"] == "stop":
        res.update(branch="stop", stop={"code": gate["code"], "reason_zh": gate["reason_zh"]}, trace=trace + gate["trace"],
                   reason_zh=gate["reason_zh"])
        return res
    empty = cov == "not_found" or not cands
    trace.append({"rule": "R2", "test": "gate doubt and library has nothing (not_found or no candidates)",
                  "value": {"gate": gate["decision"], "coverage": cov, "n_candidates": len(cands)},
                  "fired": gate["decision"] == "doubt" and empty})
    if gate["decision"] == "doubt" and empty:
        why = gate.get("reason_zh") or STOP_ZH["out_of_scope_not_covered"]
        res.update(branch="stop", stop={"code": "out_of_scope_not_covered", "reason_zh": why}, trace=trace, reason_zh=why)
        return res
    mode = online_mode(local, scope)
    res["online"] = mode
    reqs = [r for r in (local or {}).get("fulltext_wanted") or [] if isinstance(r, dict)]
    if cov == "not_found":
        trace.append({"rule": "R3", "test": "coverage not_found", "fired": True,
                      "note": "local full-text requests dropped; selection among online papers after the online step"})
        res.update(deferred=mode != "none", dropped=[_drop(r, "本地库未覆盖：先联网检索，再从选中的论文中索取全文") for r in reqs],
                   reason_zh="本地库没有对口方法：先联网检索，全文请求在选定方法后再决定")
    elif not solved_locally(local):
        trace.append({"rule": "R4", "test": "coverage partial (or solved below fit 75 / need_online)", "fired": True})
        top = best(cands)
        res["selected"] = _brief(top)
        if mode == "none":  # scope local: the local top is the selection now
            res.update(_select_local(top, reqs, dossier_keys, delivered, trace, "R4"))
        else:
            res.update(deferred=True, reason_zh="本地库只能部分解决：先联网检索，再在本地与联网候选中选定方法后决定是否索取全文")
    else:
        trace.append({"rule": "R5", "test": "coverage solved (top fit >= 75, need_online false)", "fired": True})
        top = best(cands)
        res["selected"] = _brief(top)
        res.update(_select_local(top, reqs, dossier_keys, delivered, trace, "R5"))
    res["branch"] = "fulltext" if res["fulltext_now"] else ("online" if mode == "full" else "local")
    res["trace"] = trace
    return res


def _brief(c):
    if not c:
        return None
    return {k: c.get(k) for k in ("key", "ref", "title", "doi", "tier", "fit", "rank") if c.get(k) is not None}


def _drop(r, why):
    return {"title": r.get("title"), "key": r.get("key"), "doi": r.get("doi"), "reason_zh": why}


def _select_local(top, reqs, dossier_keys, delivered, trace, rid):
    if has_fulltext(top, dossier_keys, delivered):
        trace.append({"rule": rid + "a", "test": "selected method's full text present locally", "fired": True})
        return {"fulltext_now": [], "dropped": [_drop(r, "选定方法的全文本地已有，无需索取") for r in reqs],
                "reason_zh": "本地库可解决且选定方法的复现档案/全文已有：不索取全文"}
    mine = [r for r in reqs if same_paper(r, top)][:1]
    if mine:
        trace.append({"rule": rid + "b", "test": "selected method's full text missing and requested", "fired": True})
        return {"fulltext_now": mine, "dropped": [_drop(r, "不是选定方法的论文") for r in reqs if r is not mine[0]],
                "reason_zh": "选定方法只有题录与摘要，且智能体声明需要全文：只索取这一篇"}
    trace.append({"rule": rid + "c", "test": "selected method's full text missing, not requested", "fired": True})
    return {"fulltext_now": [], "dropped": [_drop(r, "不是选定方法的论文") for r in reqs],
            "reason_zh": "选定方法只有摘要，但智能体未声明需要全文：依据摘要继续"}


# ---- at the fulltext step ------------------------------------------------------------------------
def plan_fulltext(local, online=None, scope="auto", dossier_keys=None, delivered=(), stopped=False):
    """Which full texts to ask the user for, after the online step (if any).  Returns requests in order."""
    trace = []
    local_reqs = [r for r in (local or {}).get("fulltext_wanted") or [] if isinstance(r, dict)]
    online_reqs = [r for r in (online or {}).get("fulltext_wanted") or [] if isinstance(r, dict)]
    reqs = local_reqs + online_reqs
    if stopped:
        trace.append({"rule": "F0", "test": "job stopped", "fired": True})
        return {"stage": "fulltext", "selected": [], "requests": [], "dropped": [_drop(r, "已停止") for r in reqs], "trace": trace}
    cov = coverage(local)
    lc = [dict(c, _src="local") for c in _cands(local)]
    oc = [dict(c, _src="online", key=c.get("key") or (f"doi:{_doi(c)}" if _doi(c) else None)) for c in _cands(online)]
    n_sel = 2 if scope == "novel" else 1
    ltop = best(lc)
    def order(cs):
        return sorted(cs, key=lambda c: (-_fit(c), 0 if c.get("_src") == "local" else 1, _rank(c),
                                         0 if c.get("tier") in DOSSIER_TIERS else 1))
    if cov == "not_found":
        ranked, why = order(oc), "本地库未覆盖：只在联网找到的论文中选定"
        trace.append({"rule": "F1", "test": "coverage not_found -> online candidates only", "fired": True, "n_pool": len(oc)})
    elif solved_locally(local) and has_fulltext(ltop, dossier_keys, delivered):
        better = order([c for c in oc if _fit(c) >= _fit(ltop) + OVERRIDE_MARGIN])
        ranked = better + [ltop] + order([c for c in lc if c is not ltop])
        why = (f"联网候选的匹配度高出本地首选 ≥{OVERRIDE_MARGIN}" if better else "本地库可解决且首选方法全文本地已有")
        trace.append({"rule": "F1", "test": f"solved with local top available; online override needs fit >= local+{OVERRIDE_MARGIN}",
                      "fired": True, "override": bool(better)})
    else:
        ranked, why = order(lc + oc), "在本地与联网候选中按匹配度选定"
        trace.append({"rule": "F1", "test": "best of local + online by fit (ties: local first)", "fired": True})
    sel = ranked[:n_sel]
    out, used, avail = [], set(), []
    for c in sel:
        if has_fulltext(c, dossier_keys, delivered):
            avail.append(c)
            trace.append({"rule": "F2", "paper": _brief(c), "test": "full text present", "request": False})
            continue
        r = next((r for r in reqs if same_paper(r, c) and id(r) not in used), None)
        if r is None:
            trace.append({"rule": "F2", "paper": _brief(c), "test": "missing, not requested by an agent", "request": False})
            continue
        used.add(id(r))
        out.append(r)
        trace.append({"rule": "F2", "paper": _brief(c), "test": "missing and requested", "request": True})

    def why_drop(r):
        if any(same_paper(r, x) for x in out):
            return "重复请求"
        if any(same_paper(r, c) for c in avail):
            return "选定方法的全文本地已有"
        return "不是选定方法的论文"
    dropped = [_drop(r, why_drop(r)) for r in reqs if id(r) not in used]
    trace.append({"rule": "F3", "test": "other requests dropped", "n": len(dropped)})
    return {"stage": "fulltext", "coverage": cov, "why_zh": why, "selected": [dict(_brief(c), source=c.get("_src")) for c in sel],
            "requests": out, "dropped": dropped, "trace": trace}
