"""Why an IES134 migration record says "not applicable": one derived cause per record (read-only).

The method library stores a single field pair for the IES134 migration, ``ies134.applicable = no`` and/or
``ies134.verdict = not_applicable``.  Since the 2026-11-21 class-baseline re-evaluation most of these records do
NOT say that the method's assumptions contradict IES134: they say that the existing implementation could not run
the class's dynamic / probabilistic / estimation scenario (D1-D3, P1, S1, L1), or that the steady IES134
adaptation converged but showed no advantage.  Treating the field as a hard model-applicability reason AND as an
execution failure counted one record field twice.  This module derives the cause from the record texts so that
each fact drives exactly one status (applicability.py):

  assumption_violated  the texts state that a modelling assumption / precondition of the method does not hold for
                       the IES134 problem (tree topology, constant flow, radial PQ network, interval instead of
                       probability model, required measurements or samples absent, not a network solver)
                       -> model applicability 不适用
  no_ies134_run        no IES134 run of the method was produced (no steady adaptation run, scenario skipped)
                       -> execution eligibility not_eligible; model applicability from the method metadata only
  ran_no_advantage     the IES134 adaptation ran and converged but showed no advantage
                       -> model applicability 适用 / 有条件适用, execution per reproduction, performance worse
  capability_missing   a run exists (steady adaptation or part of the scenario), but the existing implementation
                       lacks what the class scenario needs (transient terms, looped / multi-source topology, PV
                       equations, missing input data)
                       -> model applicability 有条件适用 with the reason; execution conditional

Texts used (all from the data root, never modified): the library record (ies134.summary_zh, weaknesses_zh),
papers/<key>/ies134/ies134_results.json (verdict_basis_zh, scenarios.*.proposed completed / skipped) and the
IES134 ADAPTATION.md / REPORT_IES134.md.  Where the texts are ambiguous a small reviewed override table
(na_cause_overrides.json next to this file) decides; every derived cause names its rule or override.

The cause is problem dependent in one respect: a dynamic method asked for a STEADY problem is judged on its steady
adaptation run (ran_no_advantage / capability_missing), unless the violated assumption is not specific to dynamics.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from . import library as L

CAUSES = ("assumption_violated", "no_ies134_run", "ran_no_advantage", "capability_missing")
CAUSE_ZH = {"assumption_violated": "方法假设与 IES134 问题条件不符",
            "no_ies134_run": "IES134 上没有产出该方法的运行",
            "ran_no_advantage": "IES134 适配已运行并收敛，记录没有判出优势",
            "capability_missing": "现有实现缺少该类场景所需能力（不是方法假设不符）"}
OVERRIDES_PATH = Path(__file__).resolve().parent / "na_cause_overrides.json"

# a modelling assumption / precondition of the method does not hold for the IES134 problem
_ASSUME = [r"不满足.{0,8}(假设|前提)", r"(假设|前提).{0,8}(不满足|不成立|被违反|违反|不适用|不符)", r"违反.{0,12}(假设|前提)",
           r"超出.{0,12}(假设|前提)", r"恒流(水力)?假设", r"限定树", r"针对树网", r"不是稳态网络求解规则",
           r"并非通用非线性方程算法", r"不输出.{0,20}(概率|分位数|统计)", r"不提供.{0,20}(概率|分位数|统计)",
           r"只求.{0,10}区间", r"有界不确定集合", r"不属于.{0,20}估计状态", r"不满足.{0,30}输入条件",
           r"依赖.{0,30}(数据|样本).{0,20}未提供"]
_DYNAMIC_MARK = ("恒流", "变流量", "流量跳变", "D1", "D2", "D3", "暂态", "动态")
# the steady IES134 adaptation of the method ran and converged
_RAN = [r"(均|都|皆)(已)?(准确)?收敛", r"(所有|全部)[^。；]{0,16}收敛", r"按自身规则停止", r"与牛顿–拉夫逊法吻合",
        r"稳态精度[^。；]{0,12}(相当|接近)", r"与参考[^。；]{0,8}接近", r"保持参考精度"]
_NO_ADV = [r"(没有|未|无|并无|均无|未见|未发现|未显示)[^。；]{0,14}优势", r"处于劣势", r"没有综合优势",
           r"比[^。；]{0,14}慢", r"耗时[^。；]{0,4}(增加|更高|高于)"]
_MIXED = [r"混合结果", r"优劣互见", r"各有优劣"]
# the existing implementation lacks what the class scenario needs
_CAP = [r"(现有|既有|已有|本地)[^。；]{0,30}(不能|无法|不支持|未实现|未覆盖|不覆盖|缺少|仅|只|没有|不含|尚无)",
        r"(超出|不在)[^。；]{0,24}支持范围", r"缺少[^。；]{0,24}(参数|数据|模型|实现)", r"无法[^。；]{0,12}完成"]


def flagged(rec: dict | None) -> bool:
    ies = (rec or {}).get("ies134") or {}
    return ies.get("applicable") == "no" or ies.get("verdict") == "not_applicable"


@lru_cache(maxsize=1)
def overrides() -> dict:
    try:
        d = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in (d.get("overrides") or {}).items() if isinstance(v, dict)}


def _find(patterns, text: str, limit: int = 3) -> list:
    out = []
    for p in patterns:
        for m in re.finditer(p, text or ""):
            a, b = max(0, m.start() - 24), min(len(text), m.end() + 16)
            out.append(text[a:b].replace("\n", " ").strip())
            if len(out) >= limit:
                return out
    return out


@lru_cache(maxsize=512)
def _documents(key: str) -> tuple:
    """(verdict_basis_zh, suite_run, ADAPTATION.md + REPORT_IES134.md text) from the run records."""
    if not key:
        return "", "unknown", ""
    _s, ir = L.run_records(key)
    basis = (ir or {}).get("verdict_basis_zh") or ""
    sc = (ir or {}).get("scenarios")
    suite = "unknown"
    if isinstance(sc, dict):
        st = []
        for v in sc.values():
            pr = v.get("proposed") if isinstance(v, dict) else None
            if isinstance(pr, dict):
                st.append(bool(pr.get("completed")) and not pr.get("skipped"))
        if st:
            suite = "completed" if all(st) else ("partial" if any(st) else "skipped")
    rp = L.run_record_paths(key)
    docs = []
    for n in ("adaptation", "report"):
        try:
            docs.append(rp[n].read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    return basis, suite, "\n".join(docs)


def derive(rec: dict | None) -> dict | None:
    """The cause behind a record's IES134 not-applicable field, for the record's own class scenario (None if the
    record is not flagged)."""
    if not flagged(rec):
        return None
    key = rec.get("key") or ""
    ies = rec.get("ies134") or {}
    summary = ies.get("summary_zh") or ""
    weak = "\n".join(str(w) for w in (ies.get("weaknesses_zh") or []))
    basis, suite, docs = _documents(key)
    record_text = "\n".join((summary, weak, basis))
    ev_assume = _find(_ASSUME, record_text) or _find(_ASSUME, docs)
    scope = None
    if ev_assume:
        scope = "dynamic" if all(any(m in e for m in _DYNAMIC_MARK) for e in ev_assume) else "all"
    ran_ev = _find(_RAN, summary, 1)
    ran = bool(ran_ev) or suite in ("completed", "partial")
    mixed = _find(_MIXED, summary, 1)
    noadv = _find(_NO_ADV, summary, 1)
    perf = "mixed" if mixed else ("disadvantage" if noadv else None)
    cap_ev = _find(_CAP, "\n".join((basis, weak)))
    rules = []
    if ev_assume:
        cause = "assumption_violated"
        rules.append("assumption_text")
        evidence = ev_assume
    elif ran:
        if cap_ev or suite in ("skipped", "partial"):
            cause, evidence = "capability_missing", cap_ev or [f"类别场景 proposed={suite}"]
            rules.append("ran_but_scenario_not_covered")
        else:
            cause, evidence = ("ran_no_advantage" if noadv or mixed else "capability_missing"), (noadv or mixed or ran_ev)
            rules.append("ran_steady_adaptation")
    else:
        cause, evidence = "no_ies134_run", (cap_ev or [f"类别场景 proposed={suite}，摘要中没有收敛的稳态适配运行"])
        rules.append("no_run_found")
    out = {"cause": cause, "cause_zh": CAUSE_ZH[cause], "assumption_scope": scope, "steady_adaptation_ran": ran,
           "steady_ran_evidence_zh": ran_ev, "steady_performance": perf, "suite_run": suite,
           "evidence_zh": evidence[:3], "rules": rules, "source": "text_rules",
           "fields_zh": "依据 ies134.summary_zh / weaknesses_zh、ies134_results.json 的 verdict_basis_zh 与 scenarios.*.proposed、"
                        "ADAPTATION.md / REPORT_IES134.md"}
    ov = overrides().get(key)
    if ov:
        for k in ("cause", "assumption_scope", "steady_adaptation_ran", "steady_performance", "steady_carriers"):
            if k in ov:
                out[k] = ov[k]
        if ov.get("evidence_zh"):
            out["evidence_zh"] = list(ov["evidence_zh"])[:3]
        out["cause_zh"] = CAUSE_ZH[out["cause"]]
        out["source"] = "reviewed_override"
        out["override_reason_zh"] = ov.get("reason_zh")
        out["text_rule_cause"] = cause
    assert out["cause"] in CAUSES, out
    return out


def for_problem(rec: dict | None, problem: dict | None) -> dict | None:
    """The derived cause as it applies to the stated problem (None if the record is not flagged)."""
    d = derive(rec)
    if d is None:
        return None
    d = dict(d)
    pm, rm = (problem or {}).get("mode"), (rec or {}).get("mode")
    d["applies_to_zh"] = "方法记录自身的类别场景"
    norm = lambda cs: {{"cooling": "cold"}.get(c, c) for c in (cs or [])}
    run_c = norm(d.get("steady_carriers") or (rec or {}).get("carriers"))
    ask_c = norm((problem or {}).get("carriers"))
    covered = not ask_c or not run_c or bool(run_c & ask_c)
    if pm == "steady" and rm in ("dynamic", "quasi_dynamic") and d["steady_adaptation_ran"] and not covered:
        d["record_cause"] = d["cause"]
        d["cause"] = "no_ies134_run"
        d["cause_zh"] = CAUSE_ZH[d["cause"]]
        d["applies_to_zh"] = (f"问题为稳态：该方法在 IES134 上的稳态适配只覆盖 {sorted(run_c)}，未覆盖所问能流 {sorted(ask_c)}，"
                              "对该问题没有运行")
        return d
    if pm == "steady" and rm in ("dynamic", "quasi_dynamic") and d["steady_adaptation_ran"] and \
            not (d["cause"] == "assumption_violated" and d["assumption_scope"] == "all"):
        d["record_cause"] = d["cause"]
        d["cause"] = "ran_no_advantage"
        d["cause_zh"] = CAUSE_ZH[d["cause"]]
        d["applies_to_zh"] = ("问题为稳态：按该方法在 IES134 上的稳态适配运行判断（记录中的 not_applicable 针对其动态类别场景，"
                              f"原因 {d['record_cause']}）")
    return d
