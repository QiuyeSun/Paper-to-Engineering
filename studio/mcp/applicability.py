"""Three separately recorded statuses of a library method for a stated problem, from the platform's records only.

Problem descriptor (all optional):  problem_class (power_flow | mef_steady | mef_dynamic | gas_net | heat_net |
probabilistic | other, or a baseline id such as 'gas_net.dynamic'), mode (steady | dynamic | quasi_dynamic),
carriers (subset of electric, gas, heat, cold), network ('ies134' or 'other'), intended_use ('compute' = use the
method to compute / migrate, the default; 'reference' = read or cite it).

The three statuses answer different questions and are never derived from one another; every record fact drives
exactly one of them.  The IES134 'not applicable' field (ies134.applicable=no / verdict=not_applicable) is NOT used
as a hard reason by itself: na_cause.py derives its cause from the record texts (with a small reviewed override
table) and only that cause is mapped:

    cause                 model_applicability        execution_eligibility (network ies134)   comparative_performance
    assumption_violated   不适用                      conditional (reproduction scope only)     not_compared
    no_ies134_run         from metadata (有条件适用)  not_eligible                              not_compared
    ran_no_advantage      适用 / 有条件适用           per reproduction (eligible)              worse (disadvantage/mixed)
    capability_missing    有条件适用 (+ reason)       conditional                               not_compared

A dynamic method asked for a STEADY problem is judged on its steady IES134 adaptation run (ran_no_advantage),
unless the violated assumption is not specific to dynamics (na_cause.for_problem).

1. execution_eligibility  -- has THIS implementation passed the platform's reproduction + run acceptance?
     eligible       reproduction succeeded (tier=reproduced; reproduction from the authors' source code counts the
                    same; information conditions A/B/C are labels only, not grades) and, for network=ies134, the
                    IES134 migration run produced results (ies134.applicable yes/adapted, or cause ran_no_advantage);
     conditional    partial reproduction; reproduced but no IES134 run record; cause capability_missing (only the
                    steady adaptation / part of the scenario ran); cause assumption_violated (the model status
                    blocks, the missing run is not counted a second time);
     not_eligible   reproduction failed (tier=failed) or only bibliographic data (tier=literature/wos_pool), or no
                    IES134 run of the method was produced (cause no_ies134_run);
     unknown        no record.
   A failed reproduction says nothing about the physics: the method may still be model-applicable.
2. model_applicability    -- do the method's assumptions, carriers, steady/dynamic mode and the target-system
   conditions match the problem?  (uses mode, carriers, class, the derived not-applicable cause and the recorded
   adaptations; never tier, never the performance verdict)
     不适用      a steady method asked for a dynamic or quasi-dynamic problem; none of the requested carriers is
                covered; network ies134 and the record texts state that a modelling assumption of the method does
                not hold (cause assumption_violated);
     有条件适用   IES134 needs adaptations (listed); the implementation lacks a capability of the class scenario
                (cause capability_missing, reason given); no IES134 run, so the assumptions were not checked by a
                run; class differs; only part of the carriers covered; a dynamic method asked for a steady problem;
     适用        none of the above;   未判定  no problem descriptor.
3. comparative_performance -- how did it do against the class baseline under the same task and conditions?
     advantage | parity | disadvantage | mixed (recorded IES134 verdict and the baseline it was made against; for
     cause ran_no_advantage the steady adaptation against the IES134 reference Newton method, from the record text);
     not_compared (no comparison record, or the record is for another network).
   Worse than the baseline does NOT make a method inapplicable; it is reported, not used to exclude.

``assess`` returns all three plus, for backward compatibility, ``status`` / ``reasons_zh`` = the model applicability
(the physical question), and ``callable_for_compute`` = eligible-or-conditional AND model applicable-or-conditional.
Each reason names the record field (or the derived cause and its rule / override) it comes from.
"""
from __future__ import annotations

from . import na_cause as N

CLASSES = ("power_flow", "mef_steady", "mef_dynamic", "gas_net", "heat_net", "probabilistic", "other")
MODES = ("steady", "dynamic", "quasi_dynamic")
CARRIERS = ("electric", "gas", "heat", "cold")

EXEC_STATUSES = ("eligible", "conditional", "not_eligible", "unknown")
EXEC_ZH = {"eligible": "已通过平台复现与运行验收", "conditional": "有条件通过（见理由）", "not_eligible": "未通过平台验收，无可调用实现",
           "unknown": "无记录"}
PERF_STATUSES = ("advantage", "parity", "disadvantage", "mixed", "not_compared")
PERF_ZH = {"advantage": "优于基准", "parity": "与基准相当", "disadvantage": "不及基准", "mixed": "各有优劣",
           "not_compared": "未比较"}


def normalise_problem(problem_class=None, mode=None, carriers=None, network=None, intended_use=None) -> dict | None:
    p = {}
    if problem_class:
        p["problem_class"] = str(problem_class)
        if "." in p["problem_class"] and not mode:
            tail = p["problem_class"].split(".", 1)[1]
            if tail in MODES:
                mode = tail
    if mode:
        p["mode"] = str(mode)
    if carriers:
        if isinstance(carriers, str):
            carriers = [c.strip() for c in carriers.replace("，", ",").split(",") if c.strip()]
        p["carriers"] = sorted({str(c) for c in carriers})
    if network:
        p["network"] = str(network).lower()
    if not p:
        return None
    p["intended_use"] = intended_use or "compute"
    return p


def problem_errors(p: dict | None) -> list:
    if not p:
        return []
    err = []
    cls = p.get("problem_class", "").split(".")[0]
    if cls and cls not in CLASSES:
        err.append(f"problem_class={p['problem_class']!r} 不在已记录的问题类别中：{list(CLASSES)}")
    if p.get("mode") and p["mode"] not in MODES:
        err.append(f"mode={p['mode']!r} 应为 {list(MODES)}")
    bad = [c for c in p.get("carriers", []) if c not in CARRIERS]
    if bad:
        err.append(f"carriers 含未知能流 {bad}，应为 {list(CARRIERS)}")
    if p.get("intended_use") not in ("compute", "reference"):
        err.append("intended_use 应为 compute 或 reference")
    return err


def execution_eligibility(rec: dict, problem: dict | None, package: dict | None = None) -> dict:
    """Status of the platform's implementation (independent of the physics and of the performance verdict)."""
    tier = rec.get("tier")
    r = rec.get("repro") or {}
    ies = rec.get("ies134") or {}
    reasons, basis = [], {"tier": tier, "repro_n_ok": r.get("n_ok"), "repro_n": r.get("n"),
                          "information_condition": r.get("level"), "ies134_applicable": ies.get("applicable")}
    if tier == "reproduced":
        st = "eligible"
        reasons.append(f"复现成功（tier=reproduced，{r.get('n_ok')}/{r.get('n')} 个目标达标；信息条件 {r.get('level')} 只作说明）")
    elif tier == "partial":
        st = "conditional"
        reasons.append(f"部分复现（tier=partial，{r.get('n_ok')}/{r.get('n')} 个目标达标），只在已达标的目标范围内可信")
    elif tier == "failed":
        st = "not_eligible"
        reasons.append(f"平台复现未成功（tier=failed，{r.get('n_ok')}/{r.get('n')} 个目标达标），没有通过验收的实现；"
                       "这不说明方法在物理上不适用")
    elif tier in ("literature", "wos_pool"):
        st = "not_eligible"
        reasons.append(f"只有题录与摘要（tier={tier}），平台尚未复现，无可调用实现；需要时先申请全文并转复现")
    else:
        st = "unknown"
        reasons.append("没有复现记录")
    nc = N.for_problem(rec, problem) if (problem or {}).get("network") == "ies134" else None
    if nc:
        basis["not_applicable_cause"] = nc["cause"]
    if (problem or {}).get("network") == "ies134" and st in ("eligible", "conditional"):
        tag = _cause_tag(ies, nc) if nc else ""
        if nc and nc["cause"] == "no_ies134_run":
            st = "not_eligible"
            reasons.append("IES134 上没有产出该方法的运行" + tag + "：" + "；".join(nc["evidence_zh"][:1])[:160]
                           + "；平台没有该方法在 IES134 上通过验收的实现")
        elif nc and nc["cause"] == "assumption_violated":
            st = "conditional"
            reasons.append("复现记录照常有效；IES134 迁移记录说明方法假设与该问题不符" + tag + "，因此没有在原 IES134 上"
                           "形成通过验收的运行。执行资格只到复现范围为止；不能用于该问题由模型适用性一项给出，不在此重复计为未通过")
        elif nc and nc["cause"] == "capability_missing" and (problem or {}).get("mode") in ("dynamic", "quasi_dynamic"):
            st = "not_eligible"
            reasons.append("所问类别场景在 IES134 上没有运行，现有实现不能产出该场景结果" + tag + "："
                           + "；".join(nc["evidence_zh"][:1])[:160] + "；模型适用性另按能力缺失给出有条件适用")
        elif nc and nc["cause"] == "capability_missing":
            st = "conditional"
            reasons.append("现有实现只完成了 IES134 稳态适配或场景的一部分，未覆盖该类别场景" + tag + "："
                           + "；".join(nc["evidence_zh"][:1])[:160] + "；只在已运行的范围内可信")
        elif nc and nc["cause"] == "ran_no_advantage":
            reasons.append("IES134 稳态适配运行有记录（已收敛）" + tag + "；记录中的 not_applicable 不是运行失败")
        elif ies.get("applicable") in ("yes", "adapted"):
            reasons.append(f"IES134 迁移运行有记录（ies134.applicable={ies.get('applicable')}）")
        else:
            st = "conditional"
            reasons.append("没有 IES134 迁移运行记录，未经 IES134 运行验收")
    if package is not None:
        basis["method_package"] = package.get("method_key")
        reasons.append("已登记可执行方法包（run_method 可调用），支持工况："
                       + "、".join(package.get("supported_conditions") or []))
    return {"status": st, "status_zh": EXEC_ZH[st], "reasons_zh": reasons, "basis": basis,
            "executable_here": package is not None}


def model_applicability(rec: dict, problem: dict | None, adaptations_zh: list | None = None) -> dict:
    """Do assumptions / carriers / mode / target-system conditions match?  Never uses tier or the verdict."""
    if not problem:
        return {"status": "未判定", "reasons_zh": ["未给出问题描述（problem_class / mode / carriers / network），只返回记录，不作适用判断"]}
    hard, soft = [], []
    pm, rm = problem.get("mode"), rec.get("mode")
    if pm in ("dynamic", "quasi_dynamic") and rm == "steady":
        hard.append(f"问题为{'动态' if pm == 'dynamic' else '准动态'}，该方法为稳态方法（mode=steady），不能给出过程轨迹")
    elif pm == "steady" and rm in ("dynamic", "quasi_dynamic"):
        soft.append(f"该方法为{rm}方法，用于稳态问题时只能取其稳态极限")
    pc = set(problem.get("carriers") or [])
    rc = {{"cooling": "cold"}.get(c, c) for c in (rec.get("carriers") or [])}     # library records say 'cooling'
    if pc and rc:
        if not (pc & rc):
            hard.append(f"方法只覆盖 {sorted(rc)}，与所问能流 {sorted(pc)} 无交集")
        elif not pc <= rc:
            soft.append(f"方法只覆盖 {sorted(rc & pc)}，{sorted(pc - rc)} 需另配方法")
    cls = (problem.get("problem_class") or "").split(".")[0]
    if cls and rec.get("class") and cls != rec.get("class"):
        soft.append(f"方法类别为 {rec.get('class')}，与所问类别 {cls} 不同")
    ies = rec.get("ies134") or {}
    if problem.get("network") == "ies134":
        nc = N.for_problem(rec, problem)
        if nc:
            tag = _cause_tag(ies, nc)
            ev = "；".join(nc["evidence_zh"][:2])[:200]
            if nc["cause"] == "assumption_violated":
                hard.append("IES134 迁移记录说明方法假设与该问题条件不符" + tag + "：" + ev)
            elif nc["cause"] == "capability_missing":
                soft.append("现有实现缺少该类别场景所需能力，记录没有判定方法假设与 IES134 不符" + tag + "：" + ev)
            elif nc["cause"] == "no_ies134_run":
                soft.append("IES134 上没有产出该方法的运行" + tag + "，模型适用性只按方法记录的模式、能流与类别判断，"
                            "方法假设与 IES134 是否相符未经运行检验")
            else:
                soft.append("IES134 稳态适配已运行并收敛，需要改动" + tag
                            + ("：" + "；".join(adaptations_zh[:3]) if adaptations_zh else ""))
        elif ies.get("applicable") == "adapted":
            soft.append("迁移到 IES134 需要改动（ies134.applicable=adapted）"
                        + ("：" + "；".join(adaptations_zh[:3]) if adaptations_zh else ""))
        elif ies.get("applicable") is None:
            soft.append("没有 IES134 迁移记录，方法假设与 IES134 条件是否相符未经检查")
    status = "不适用" if hard else ("有条件适用" if soft else "适用")
    return {"status": status, "reasons_zh": hard + soft}


def comparative_performance(rec: dict, problem: dict | None, baseline: dict | None = None) -> dict:
    """Recorded comparison against the class baseline (IES134).  Reported only; never used to exclude a method."""
    ies = rec.get("ies134") or {}
    v = ies.get("verdict")
    net = (problem or {}).get("network")
    base = {"id": (baseline or {}).get("id"), "name_zh": (baseline or {}).get("name_zh")}
    if v in ("advantage", "parity", "disadvantage", "mixed"):
        st = v
        reasons = [f"IES134 对比记录：{PERF_ZH[v]}（ies134.verdict={v}，基准 {base['id'] or '未记录'}）"]
        if net and net != "ies134":
            st = "not_compared"
            reasons = [f"只有 IES134 上的对比记录（{PERF_ZH[v]}），目标网络 {net} 上未比较"]
    elif v == "not_applicable" or N.flagged(rec):
        nc = N.for_problem(rec, problem) if net in (None, "ies134") else None
        if nc and nc["cause"] == "ran_no_advantage" and nc.get("steady_performance") in ("disadvantage", "mixed") \
                and net == "ies134":
            st = nc["steady_performance"]
            base = {"id": "iescore_newton", "name_zh": "IES134 参考牛顿法（iescore）"}
            reasons = [f"IES134 稳态适配与参考牛顿法的对比：{PERF_ZH[st]}（由记录摘要推得：" + "；".join(
                nc.get("steady_ran_evidence_zh") or [])[:120] + "）；ies134.verdict=not_applicable 针对动态类别场景，不是该稳态问题的对比结论"]
        else:
            why = f"，原因={nc['cause']}" if nc else ""
            st, reasons = "not_compared", [f"没有与类别基准的同题对比（ies134.verdict={v}{why}）"]
    else:
        st, reasons = "not_compared", ["没有与类别基准的对比记录"]
    reasons.append("比较性能不影响适用性判定：不及基准的方法仍可适用")
    return {"status": st, "status_zh": PERF_ZH[st], "reasons_zh": reasons, "baseline": base,
            "summary_zh": (ies.get("summary_zh") or "")[:300] or None}


def assess(rec: dict, problem: dict | None, adaptations_zh: list | None = None, baseline: dict | None = None,
           package: dict | None = None) -> dict:
    """All three statuses of one method record for a problem; status/reasons_zh = model applicability."""
    scope = {"class": rec.get("class"), "mode": rec.get("mode"), "carriers": rec.get("carriers") or [],
             "tier": rec.get("tier"), "ies134_applicable": (rec.get("ies134") or {}).get("applicable"),
             "ies134_verdict": (rec.get("ies134") or {}).get("verdict"),
             "not_applicable_cause": N.for_problem(rec, problem or {"network": "ies134"})}
    ex = execution_eligibility(rec, problem, package)
    mo = model_applicability(rec, problem, adaptations_zh)
    pf = comparative_performance(rec, problem, baseline)
    use = (problem or {}).get("intended_use", "compute")
    callable_ = ex["status"] in ("eligible", "conditional") and mo["status"] in ("适用", "有条件适用")
    blocking = []
    if problem and use == "compute":
        if mo["status"] == "不适用":
            blocking.append("model_applicability")
        if ex["status"] in ("not_eligible", "unknown"):
            blocking.append("execution_eligibility")
    return {"status": mo["status"], "reasons_zh": mo["reasons_zh"], "problem": problem, "method_scope": scope,
            "execution_eligibility": ex, "model_applicability": mo, "comparative_performance": pf,
            "callable_for_compute": bool(problem) and callable_, "blocking_zh": blocking,
            "rule_zh": "三项分别记录：执行资格看实现是否通过平台验收；模型适用性看假设、能流、稳态/动态与目标系统条件；"
                       "比较性能只报告与类别基准的对比。复现未成功不推出物理上不适用，不及基准也不推出不适用；"
                       "IES134 记录的 not_applicable 先推出原因（假设不符 / 未产出运行 / 已运行无优势 / 实现能力缺失），"
                       "每个原因只进入一项状态。"}


def _cause_tag(ies: dict, nc: dict) -> str:
    src = "人工复核表" if nc.get("source") == "reviewed_override" else "文本规则"
    return (f"（ies134.applicable={ies.get('applicable')}，verdict={ies.get('verdict')}；"
            f"推出原因 {nc['cause']}，依据{src}）")


ORDER = {"适用": 0, "有条件适用": 1, "未判定": 2, "不适用": 3}
EXEC_ORDER = {"eligible": 0, "conditional": 1, "unknown": 2, "not_eligible": 3}
