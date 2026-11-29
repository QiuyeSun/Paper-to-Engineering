"""Contract tools: plain Python functions returning envelopes (the MCP server registers them; tests call them).

Every function is read-only.  Numbers in ``result`` carry units (``units``), every answer names its files with
sha256 (``provenance``), recorded outcomes go to ``evidence``, the decision about the stated problem to
``applicability`` and the checks run for this call to ``verification``.
"""
from __future__ import annotations

from . import na_cause as N
import math
from functools import lru_cache

import numpy as np

from . import applicability as AP
from . import envelope as E
from . import ies134 as I
from . import library as L
from . import packages as PK
from . import paths
from . import verify as V
from .units import CANONICAL, normalise_carrier

TIER_ZH = {"reproduced": "复现成功", "partial": "部分复现", "failed": "未复现", "literature": "未复现（只有题录摘要）"}
VERDICT_ZH = {"advantage": "优于基准", "parity": "与基准相当", "disadvantage": "不及基准", "mixed": "各有优劣",
              "not_applicable": "不适用"}


def verdict_label(v):
    """Raw IES134 verdict as recorded; 'not_applicable' is shown neutrally because its cause is derived separately."""
    if v == "not_applicable":
        return "记录为 not_applicable（原因见 not_applicable_cause，模型适用性另行判定）"
    return VERDICT_ZH.get(v)
LEVEL_ZH = {"A": "A 级：复现时看不到目标数值", "B": "B 级：可见部分目标", "C": "C 级：可见全部目标"}


def jsonable(o):
    """numpy -> python; nan/inf -> None."""
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        f = float(o)
        return f if math.isfinite(f) else None
    if isinstance(o, np.ndarray):
        return jsonable(o.tolist())
    return o


def _paper(rec: dict | None) -> dict | None:
    if not rec:
        return None
    return {"key": rec.get("key"), "doi": rec.get("doi"), "title": rec.get("title"), "year": rec.get("year"),
            "venue": rec.get("venue"), "authors": (rec.get("authors") or [])[:6]}


def _problem(problem_class=None, mode=None, carriers=None, network=None, intended_use=None):
    p = AP.normalise_problem(problem_class, mode, carriers, network, intended_use)
    return p, AP.problem_errors(p)


def _assess(key: str, rec: dict, p, ies) -> dict:
    """The three statuses (execution eligibility, model applicability, comparative performance) of one method."""
    base = L.comparison_baseline(rec, ies)
    return AP.assess(rec, p, L.adaptations_zh(ies), baseline=base, package=PK.package_brief(key))


# =================================================================================================== methods
def search_methods(query: str, problem_class: str | None = None, mode: str | None = None, carriers=None,
                   network: str | None = None, intended_use: str = "compute", top_k: int = 8,
                   include_literature: bool = False, include_not_applicable: bool = False) -> dict:
    tool = "search_methods"
    p, err = _problem(problem_class, mode, carriers, network, intended_use)
    if err:
        return E.error(tool, "；".join(err))
    top_k = max(1, min(int(top_k or 8), 50))
    toks, groups = L.expand_query(query)
    hits = L.search(query, top_k=0, include_literature=include_literature)
    ranked, excluded = [], []
    for key, score in hits:
        rec = L.record(key)
        _s, ies = L.run_records(key) if rec.get("tier") in ("reproduced", "partial", "failed") else (None, None)
        a = _assess(key, rec, p, ies)
        item = {"key": key, "title": rec.get("title"), "year": rec.get("year"), "venue": rec.get("venue"),
                "doi": rec.get("doi"), "class": rec.get("class"), "mode": rec.get("mode"),
                "carriers": rec.get("carriers") or [], "tier": rec.get("tier"),
                "tier_zh": TIER_ZH.get(rec.get("tier"), rec.get("tier")),
                "ies134_verdict_zh": verdict_label((rec.get("ies134") or {}).get("verdict")),
                "not_applicable_cause": (a.get("execution_eligibility", {}).get("basis") or {}).get("not_applicable_cause"),
                "relevance": round(score, 4), "applicability": a["status"], "reasons_zh": a["reasons_zh"][:4],
                "model_applicability": a["model_applicability"]["status"],
                "execution_eligibility": a["execution_eligibility"]["status"],
                "execution_reasons_zh": a["execution_eligibility"]["reasons_zh"][:2],
                "comparative_performance": a["comparative_performance"]["status"],
                "executable_here": a["execution_eligibility"]["executable_here"],
                "callable_for_compute": a["callable_for_compute"]}
        if a["status"] == "不适用" and not include_not_applicable:
            if len(excluded) < 3 * top_k:
                excluded.append({k: item[k] for k in ("key", "title", "tier", "applicability", "reasons_zh", "relevance",
                                                      "execution_eligibility", "comparative_performance")})
            continue
        ranked.append(item)
    if p:
        # model applicability first; for computation the platform's execution eligibility next; never the
        # performance verdict (worse than the baseline is reported, not penalised in the ranking)
        use_exec = p.get("intended_use") == "compute"
        ranked.sort(key=lambda it: (AP.ORDER[it["applicability"]],
                                    AP.EXEC_ORDER[it["execution_eligibility"]] if use_exec else 0,
                                    -it["relevance"], it["key"]))
    ranked = ranked[:top_k]
    for i, it in enumerate(ranked, 1):
        it["rank"] = i
    # verification: every listed method has its dossier and run record, tier matches the run record
    checks = []
    miss = [it["key"] for it in ranked if it["tier"] != "literature" and not L.dossier_path(it["key"]).is_file()]
    checks.append(E.check("dossiers_present", not miss, len(miss), 0, "-", miss[:3] or None,
                          "排名中每个已尝试复现的方法都有复现档案"))
    tier_bad = []
    for it in ranked:
        if it["tier"] in ("reproduced", "partial", "failed"):
            s, _ = L.run_records(it["key"])
            st = ((s or {}).get("status") or {}).get("state")
            if st != it["tier"]:
                tier_bad.append(f"{it['key']}:{it['tier']}≠{st}")
    checks.append(E.check("tier_matches_run_record", not tier_bad, len(tier_bad), 0, "-", tier_bad[:3] or None,
                          "方法库 tier 与 papers/<key>/summary.json 的运行状态一致（不一致需人工核对）"))
    srcs = [paths.source(paths.library_dir() / "methods.jsonl", "方法库记录")]
    if include_literature:
        srcs.append(paths.source(paths.library_dir() / "literature.jsonl", "文献库题录"))
    tiers = {}
    for it in ranked:
        tiers[it["tier"]] = tiers.get(it["tier"], 0) + 1
    n_not_exec = sum(1 for it in ranked if it["execution_eligibility"] in ("not_eligible", "unknown"))
    result = {"query": query, "glossary_groups_used": groups, "n_matched": len(hits), "ranked": ranked,
              "excluded_not_applicable": excluded, "n_ranked_not_execution_eligible": n_not_exec,
              "ranking_rule_zh": ("先按模型适用性（适用 > 有条件适用；不适用另列），用于计算时再按执行资格"
                                  "（已通过验收 > 有条件 > 未通过），再按相关度（BM25，含领域同义词扩展）；"
                                  "比较性能只标注、不参与排序；复现未成功的方法保留在排名中并标明不可调用"
                                  if p else "未给问题描述：只按相关度排序，不作适用判断")}
    status, msg = "ok", f"命中 {len(hits)} 条，返回 {len(ranked)} 条"
    if not p:
        status, msg = "warning", msg + "；未给问题描述，未判断适用性，结果不能直接用于计算"
    else:
        if excluded:
            msg += f"；{len(excluded)} 条模型不适用，已移出排名（见 excluded_not_applicable）"
        if n_not_exec and p.get("intended_use") == "compute":
            msg += f"；排名中 {n_not_exec} 条未通过平台验收（execution_eligibility），不能直接调用计算"
    return E.envelope(tool, result, units={"ranked[*].relevance": "-", "ranked[*].rank": "-",
                                           "excluded_not_applicable[*].relevance": "-", "n_matched": "-",
                                           "n_ranked_not_execution_eligible": "-",
                                           "evidence.tiers_in_ranking.*": "-"},
                      sources=srcs, evidence={"tiers_in_ranking": tiers},
                      applicability_=E.applicability("未判定" if not p else ("适用" if ranked else "不适用"),
                                                     [] if p else ["未给出问题描述"], problem=p,
                                                     n_excluded=len(excluded)),
                      checks=checks, status=status, message_zh=msg)


def get_method_card(key: str, problem_class: str | None = None, mode: str | None = None, carriers=None,
                    network: str | None = None, intended_use: str = "reference", dossier_chars: int = 2500) -> dict:
    tool = "get_method_card"
    rec = L.record(key)
    if not rec:
        return E.error(tool, f"方法库中没有键 {key!r}")
    p, err = _problem(problem_class, mode, carriers, network, intended_use)
    if err:
        return E.error(tool, "；".join(err))
    summ, ies = L.run_records(key)
    rp = L.run_record_paths(key)
    dp = L.dossier_path(key)
    dossier = dp.read_text(encoding="utf-8", errors="ignore") if dp.is_file() else None
    a = _assess(key, rec, p, ies)
    repro = rec.get("repro") or {}
    ies_rec = rec.get("ies134") or {}
    cases = L.ies134_case_summary(ies)
    evidence = {
        "tier": rec.get("tier"), "tier_zh": TIER_ZH.get(rec.get("tier"), rec.get("tier")),
        "reproduction": {"score": repro.get("score"), "n_ok": repro.get("n_ok"), "n": repro.get("n"),
                         "information_condition": repro.get("level"),
                         "information_condition_zh": LEVEL_ZH.get(repro.get("level")),
                         "note_zh": "得分 = 达标目标数 / 目标数；信息条件只说明复现时可见的目标范围，用源代码复现同样计为复现"},
        "ies134": {"applicable": ies_rec.get("applicable"), "verdict": ies_rec.get("verdict"),
                   "verdict_zh": verdict_label(ies_rec.get("verdict")), "not_applicable_cause": N.derive(rec) if ies_rec.get("verdict") == "not_applicable" or ies_rec.get("applicable") == "no" else None, "summary_zh": ies_rec.get("summary_zh"),
                   "verdict_basis_zh": (ies or {}).get("verdict_basis_zh"),
                   "adaptations_zh": L.adaptations_zh(ies), "cases_recorded": cases},
        "comparison_baseline": L.comparison_baseline(rec, ies),
    }
    result = {"key": key, "title": rec.get("title"), "authors": rec.get("authors"), "year": rec.get("year"),
              "venue": rec.get("venue"), "doi": rec.get("doi"), "class": rec.get("class"), "mode": rec.get("mode"),
              "carriers": rec.get("carriers"), "class_reason_zh": rec.get("class_reason_zh"),
              "summary_zh": rec.get("summary_zh") or rec.get("abstract"), "method_zh": rec.get("method_zh"),
              "model": rec.get("model"), "strengths_zh": ies_rec.get("strengths_zh"),
              "weaknesses_zh": ies_rec.get("weaknesses_zh"),
              "dossier_excerpt_zh": dossier[: int(dossier_chars)] if dossier else None,
              "dossier_resource": f"p2e://methods/{key}" if dossier else None}
    # verification: record consistency checks run now
    checks = [E.check("dossier_present", dossier is not None, None, None, None, None, "复现档案文件存在")]
    if rec.get("tier") in ("reproduced", "partial", "failed"):
        st = ((summ or {}).get("status") or {}).get("state")
        checks.append(E.check("tier_matches_run_record", st == rec.get("tier"), None, None, None,
                              f"{rec.get('tier')} vs {st}", "方法库 tier 与运行记录 status.state 一致；不一致需人工核对"))
        if repro.get("n"):
            calc = repro.get("n_ok", 0) / repro["n"]
            d = abs(calc - float(repro.get("score") or 0))
            checks.append(E.check("score_arithmetic", d <= 5e-5, d, 5e-5, "-", None,
                                  "得分 = n_ok / n（记录保留 4 位小数）"))
        if ies is not None:
            checks.append(E.check("ies134_verdict_matches_record", ies.get("verdict") == ies_rec.get("verdict"),
                                  None, None, None, f"{ies_rec.get('verdict')} vs {ies.get('verdict')}",
                                  "方法库的 IES134 结论与 ies134_results.json 一致"))
    srcs = [paths.source(paths.library_dir() / "methods.jsonl", "方法库记录"), paths.source(dp, "复现档案"),
            paths.source(rp["summary"], "运行记录"), paths.source(rp["ies134"], "IES134 迁移记录"),
            paths.source(rp["adaptation"], "IES134 改动说明")]
    units = {"model.high_dim": "-"}
    units.update({"evidence.reproduction.*": "-"})
    units_cases = {"evidence.ies134.cases_recorded.*.*.time_s": "s", "evidence.ies134.cases_recorded.*.*.iterations": "-"}
    for cond, row in cases.items():
        for role, d in row.items():
            for k in (d.get("max_err") or {}):
                u = _err_unit(k)
                if u:
                    units_cases[f"evidence.ies134.cases_recorded.{cond}.{role}.max_err.{k}"] = u
    units.update(units_cases)
    status, msg = "ok", ""
    if (p or {}).get("intended_use") == "compute" and a["blocking_zh"]:
        parts = []
        if "model_applicability" in a["blocking_zh"]:
            parts.append("模型不适用：" + "；".join(a["model_applicability"]["reasons_zh"][:2]))
        if "execution_eligibility" in a["blocking_zh"]:
            parts.append("执行资格未通过：" + "；".join(a["execution_eligibility"]["reasons_zh"][:1]))
        status, msg = "warning", "不应直接用于计算（" + "；".join(parts) + "）"
    result["three_statuses"] = {k: a[k]["status"] for k in ("execution_eligibility", "model_applicability",
                                                            "comparative_performance")}
    result["method_package"] = PK.package_brief(key)
    if result["method_package"]:
        srcs.append(paths.source(PK.method_package_dir(key) / "method.json", "算法对象登记 method.json"))
    return E.envelope(tool, result, units=units, sources=srcs, paper=_paper(rec), evidence=evidence,
                      applicability_=a, checks=checks, status=status, message_zh=msg)


def _err_unit(k: str) -> str | None:
    from .units import infer_unit
    u = infer_unit(k)
    if u:
        return u
    table = {"V_pu": "p.u.", "angle_deg": "deg", "Ts_C": "degC", "Tr_C": "degC", "cold_Ts_C": "degC",
             "cold_Tr_C": "degC"}
    return table.get(k)


def check_applicability(key: str, problem_class: str | None = None, mode: str | None = None, carriers=None,
                        network: str | None = None, intended_use: str = "compute") -> dict:
    tool = "check_applicability"
    rec = L.record(key)
    if not rec:
        return E.error(tool, f"方法库中没有键 {key!r}")
    p, err = _problem(problem_class, mode, carriers, network, intended_use)
    if err:
        return E.error(tool, "；".join(err))
    _s, ies = L.run_records(key)
    a = _assess(key, rec, p, ies)
    rp = L.run_record_paths(key)
    result = {"key": key, "decision": a["status"],
              "execution_eligibility": a["execution_eligibility"], "model_applicability": a["model_applicability"],
              "comparative_performance": a["comparative_performance"],
              "callable_for_compute": a["callable_for_compute"], "blocking_zh": a["blocking_zh"],
              "reasons_zh": a["reasons_zh"], "method_scope": a["method_scope"],
              "decision_note_zh": "decision 只表示模型适用性（物理与模型条件是否相符）；能否调用看 execution_eligibility，"
                                  "与基准相比的表现看 comparative_performance，三者互不推出",
              "rules_zh": "规则见 p2e://contract（只依据记录字段：tier、mode、carriers、class、改动登记，以及由 IES134 记录文本推出的"
                          " not_applicable 原因 method_scope.not_applicable_cause：假设不符→模型不适用；未产出运行→执行资格未通过；"
                          "已运行无优势→比较性能；实现能力缺失→有条件适用）"}
    srcs = [paths.source(paths.library_dir() / "methods.jsonl", "方法库记录"), paths.source(rp["ies134"], "IES134 迁移记录")]
    if PK.package_brief(key):
        srcs.append(paths.source(PK.method_package_dir(key) / "method.json", "算法对象登记 method.json"))
    if p:
        ex, mo, pf = a["execution_eligibility"], a["model_applicability"], a["comparative_performance"]
        msg = f"模型适用性：{mo['status']}；执行资格：{ex['status_zh']}；比较性能：{pf['status_zh']}"
    else:
        msg = "未给问题描述，无法判定模型适用性（执行资格与比较性能照记录给出）"
    return E.envelope(tool, result, sources=srcs, units={"execution_eligibility.basis.*": "-"},
                      paper=_paper(rec), evidence={"tier": rec.get("tier"), "ies134": rec.get("ies134", {}).get("verdict")
                                                   if rec.get("ies134") else None},
                      applicability_=a, status="ok" if p else "warning", message_zh=msg)


@lru_cache(maxsize=1)
def _class_counts() -> dict:
    out = {}
    for r in L.methods().values():
        c = out.setdefault(r.get("class") or "unknown", {"n": 0, "tiers": {}, "modes": {}})
        c["n"] += 1
        c["tiers"][r.get("tier")] = c["tiers"].get(r.get("tier"), 0) + 1
        c["modes"][r.get("mode")] = c["modes"].get(r.get("mode"), 0) + 1
    return out


def list_problem_classes() -> dict:
    tool = "list_problem_classes"
    b = L.baselines()
    counts = _class_counts()
    classes = []
    for c in b.get("classes", []):
        pkg = L.baseline_package(c["id"])
        classes.append({"id": c["id"], "class": c["class"], "class_zh": c["class_zh"],
                        "newton_is_baseline": c.get("newton"), "baseline_zh": c.get("baseline_zh"),
                        "registry_status": c.get("status"), "package_present": pkg is not None,
                        "package_validated": (pkg or {}).get("validated")})
    result = {"classes": classes, "method_counts_by_class": counts,
              "note_zh": "newton_is_baseline：yes＝牛顿法是公认基准；partly＝牛顿法只作精度参照；no＝牛顿法不适合作基准（暂态、孤岛等）"}
    units = {"method_counts_by_class.*.n": "-", "method_counts_by_class.*.tiers.*": "-",
             "method_counts_by_class.*.modes.*": "-"}
    stale = [c["id"] for c in classes if c["registry_status"] == "to_build" and c["package_present"]]
    checks = [E.check("registry_vs_packages", None if not stale else False, len(stale), 0, "-", stale[:4] or None,
                      "baselines.json 登记为 to_build、但 kit_baselines_20261121 已有基准包的类别（登记状态过期，需更新登记）")]
    if not stale:
        checks[0]["passed"] = True
    return E.envelope(tool, result, units=units,
                      sources=[paths.source(paths.library_dir() / "baselines.json", "类别基准登记"),
                               paths.source(paths.library_dir() / "methods.jsonl", "方法库记录")],
                      evidence={"baselines_version": b.get("version")}, checks=checks,
                      message_zh=(f"{len(stale)} 个类别登记为 to_build 但已有基准包，登记状态需更新" if stale else ""))


def get_class_baseline(problem_class: str) -> dict:
    tool = "get_class_baseline"
    b = L.baselines()
    hits = [c for c in b.get("classes", []) if c["id"] == problem_class]
    if not hits:
        hits = [c for c in b.get("classes", []) if c["class"] == problem_class.split(".")[0]]
    if not hits:
        return E.error(tool, f"没有类别 {problem_class!r}；可用：{L.class_ids()}")
    out, checks, srcs = [], [], [paths.source(paths.library_dir() / "baselines.json", "类别基准登记")]
    for c in hits:
        pkg = L.baseline_package(c["id"])
        item = dict(c)
        item["package"] = pkg
        if c.get("status") == "in_place" and not pkg:
            item["implementation_zh"] = "由平台参考引擎 iescore 提供（refs.local），无单独基准包"
        out.append(item)
        if pkg:
            d = L.baseline_package_dir(c["id"])
            for f in ("baseline.py", "reference.py", "validation.json", "README.md"):
                srcs.append(paths.source(d / f, f"{c['id']} 基准包 {f}"))
            checks.append(E.check(f"{c['id']}.package_interface", (d / "baseline.py").is_file() and (d / "reference.py").is_file(),
                                  None, None, None, None, "基准包含统一接口 baseline.run(scenario) 与 reference.py"))
            checks.append(E.check(f"{c['id']}.validated_flag", bool(pkg.get("validated")), None, None, None, None,
                                  "validation.json 中 validated 为真"))
            if c.get("status") == "to_build":
                checks.append(E.check(f"{c['id']}.registry_status", False, None, None, None, "to_build",
                                      "登记为 to_build，但基准包已存在：登记状态过期"))
            elif c.get("status") == "built":
                checks.append(E.check(f"{c['id']}.registry_status", True, None, None, None, "built",
                                      "登记为 built，与已有基准包一致"))
    result = {"query": problem_class, "baselines": out,
              "rule_zh": "暂态、动态、概率、孤岛、电压稳定、状态估计类不以稳态牛顿法为基准；稳态类以牛顿法为公认基准"}
    return E.envelope(tool, result, units={"baselines[*].refs[*].year": "-"}, sources=srcs,
                      evidence={"baselines_version": b.get("version"), "note": b.get("note")},
                      applicability_=E.applicability("适用", [f"类别基准按问题类别给出（{', '.join(c['id'] for c in hits)}）"]),
                      checks=checks)


# =================================================================================================== IES134
def list_ies134_scenarios() -> dict:
    tool = "list_ies134_scenarios"
    conds = []
    for c in I.suite_conditions():
        v = c.get("validation") or {}
        nt = v.get("newton") or {}
        rs = I.reference_summary(c["key"]).get("ranges", {}) if (I.reference_dir(c["key"]) / "summary.json").is_file() else {}
        conds.append({"key": c["key"], "group_zh": c.get("group_zh"), "name_zh": c.get("name_zh"),
                      "desc_zh": c.get("desc_zh"), "load_factor": c.get("load_factor"), "init": c.get("init"),
                      "newton_converged": {k: bool((nt.get(k) or {}).get("converged")) for k in I.CARRIERS},
                      "reference": {"V_min": rs.get("V_min"), "P_gas_min_kPa": rs.get("P_gas_min_kPa"),
                                    "heat_Ts_min": rs.get("heat_Ts_min")},
                      "runnable_here": True})
    shared = []
    for s in I.shared_scenarios():
        shared.append({"key": s["key"], "carriers": s["carriers"], "description": s["description"],
                       "runnable_here": False,
                       "note_zh": "动态/概率/孤岛/稳定/估计场景：由对应类别基准包计算（get_class_baseline），本服务的稳态引擎不运行"})
    result = {"steady_conditions": conds, "class_baseline_scenarios": shared,
              "custom_load_factor_range": list(I.LOAD_FACTOR_RANGE),
              "custom_load_factor_limits_zh": I.LOAD_FACTOR_LIMITS_ZH,
              "network_zh": "IES134：电 111 节点/112 支路、气 100 节点/103 管道、热 104 节点/104 管道、冷 9 节点/8 管道；"
                            "孙秋野等《电力系统自动化》2026"}
    units = {"steady_conditions[*].load_factor": "-", "steady_conditions[*].reference.V_min": "p.u.",
             "steady_conditions[*].reference.P_gas_min_kPa": "kPa", "steady_conditions[*].reference.heat_Ts_min": "degC",
             "custom_load_factor_range[*]": "-"}
    srcs = [paths.source(paths.kit_dir() / "conditions" / "suite.json", "标准工况索引"),
            paths.source(paths.kit_dir() / "conditions" / "SUITE.md", "工况定义说明")]
    srcs += [paths.source(s["path"], f"场景 {s['key']}") for s in I.shared_scenarios()]
    return E.envelope(tool, result, units=units, sources=srcs, evidence={"suite": I.suite_index().get("suite")})


def _ref_check(key: str) -> list:
    """Independent residual check of the stored reference of condition key (cached)."""
    return [dict(c) for c in _ref_check_cached(key)]


@lru_cache(maxsize=16)
def _ref_check_cached(key: str) -> tuple:
    case = I.load_case(key)
    tab = V.rows_to_table(I.reference_rows(key))
    return tuple(V.check_solution(case, tab, V.solution_from_table(tab)))


def get_ies134_reference(scenario: str = "base", carrier: str = "electric", quantity: str | None = None,
                         element_ids: list | None = None, max_items: int = 300) -> dict:
    tool = "get_ies134_reference"
    if scenario not in I.SUITE_KEYS:
        shared = {s["key"] for s in I.shared_scenarios()}
        if scenario in shared:
            return E.refused(tool, [f"{scenario} 是类别基准场景（动态/概率等），其参照由对应基准包的 reference(scenario) 给出，"
                                    "本工具只提供稳态十工况的牛顿参考解"], problem={"scenario": scenario},
                             sources=[paths.source(paths.baselines_dir() / "scenarios" / scenario / "scenario.json",
                                                   "场景定义")])
        return E.error(tool, f"未知工况 {scenario!r}；稳态工况：{list(I.SUITE_KEYS)}")
    rows = I.reference_rows(scenario)
    qs = {}
    for r in rows:
        if r["carrier"] != carrier:
            continue
        qs.setdefault(r["quantity"], {"unit": r["unit"], "source": set(), "values": {}})
    if not qs:
        return E.error(tool, f"能流 {carrier!r} 无参考数据；可用：electric, electric_gen, gas, heat, cold, coupling, unit")
    want = [quantity] if quantity else None
    if want and quantity not in qs:
        return E.error(tool, f"{carrier} 没有物理量 {quantity!r}；可用：{sorted(qs)}")
    ids = set(map(str, element_ids)) if element_ids else None
    found = set()
    for r in rows:
        if r["carrier"] != carrier or (want and r["quantity"] not in want) or r["quantity"] == "role":
            continue
        if ids is not None and r["global_id"] not in ids:
            continue
        q = qs[r["quantity"]]
        try:
            v = float(r["value"])
        except ValueError:
            continue
        if len(q["values"]) < int(max_items):
            q["values"][r["global_id"]] = v if math.isfinite(v) else None
        q["source"].add(r["source"])
        found.add(r["global_id"])
    out_q = {}
    units = {"evidence.reference_iterations.*": "-", "evidence.reference_iterations.electric_max_mismatch_pu": "p.u."}
    for name, q in qs.items():
        if (want and name not in want) or name == "role" or not q["values"]:
            continue
        out_q[name] = {"unit": q["unit"], "source": sorted(q["source"]), "values": q["values"]}
        units[f"quantities.{name}.values.*"] = q["unit"]
    notes = ["这是 IES134 的 iescore 牛顿参考解（平台参照），不是某篇论文方法的解"]
    if scenario in ("init_far", "ill_init"):
        notes.append("初值工况与基态是同一运行点，参考解与基态相同")
    if carrier in ("heat", "cold") and (not want or "m" in (want or [])):
        notes.append("注意：m 的单位是 t/h，m_kgs 才是 kg/s（两列数值相差 3.6 倍）")
    if carrier == "gas":
        notes.append("气压 P_gauge 为表压（kPa）；管道压降方程用绝对压力 P_law = 表压 + 101.325 kPa")
    missing = sorted(ids - found) if ids is not None else []
    result = {"condition": scenario, "carrier": carrier, "quantities": out_q, "notes_zh": notes,
              "missing_element_ids": missing}
    checks = _ref_check(scenario)
    status, msg = "ok", f"{len(out_q)} 个物理量"
    if missing:
        status, msg = "warning", msg + f"；{len(missing)} 个元件编号不存在"
    d = I.reference_dir(scenario)
    return E.envelope(tool, result, units=units,
                      sources=[paths.source(d / "results.csv", "参考解"), paths.source(d / "summary.json", "参考解摘要"),
                               paths.source(I.case_path(scenario), "工况算例")],
                      engine={"name": "iescore", "version": I.reference_summary(scenario).get("iescore_version"),
                              "profile": (I.reference_summary(scenario).get("profile") or {}).get("name")},
                      evidence={"reference_converged": I.reference_summary(scenario).get("converged"),
                                "reference_iterations": I.reference_summary(scenario).get("iterations")},
                      applicability_=E.applicability("适用", ["稳态工况参考解"], assumptions_zh=V.ASSUMPTIONS_ZH),
                      checks=checks, status=status, message_zh=msg)


def _summary_units(prefix: str, d: dict) -> dict:
    from .units import infer_unit
    out = {}
    for k, v in d.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            u = infer_unit(k)
            if u:                       # unknown keys stay undeclared: the contract self-check lists them
                out[f"{prefix}.{k}"] = u
    return out


def run_ies134_powerflow(condition: str = "base", load_factor: float | None = None, safeguards: bool = False,
                         include_state: bool = False) -> dict:
    tool = "run_ies134_powerflow"
    prob = {"condition": condition, "load_factor": load_factor, "safeguards": safeguards}
    if load_factor is not None:
        lo, hi = I.LOAD_FACTOR_RANGE
        try:
            lf = float(load_factor)
        except (TypeError, ValueError):
            return E.error(tool, "load_factor 应为数值")
        if not (lo <= lf <= hi):
            why = [I.LOAD_FACTOR_LIMITS_ZH["low" if lf < lo else "high"],
                   f"可用范围 ×{lo}–×{hi}；更极端的情形请改用电压稳定/负荷裕度类方法（get_class_baseline('other.stability')）"]
            return E.refused(tool, why, problem=prob,
                             sources=[paths.source(paths.kit_dir() / "conditions" / "SUITE.md", "工况定义说明")],
                             applicability_=E.model_mismatch_applicability(
                                 why, problem=prob, note_zh="超出该稳态算例控制方式与物理可行范围（SUITE.md 第 1 节），属模型不适用"))
    elif condition not in I.SUITE_KEYS:
        shared = {s["key"] for s in I.shared_scenarios()}
        if condition in shared:
            why = [f"{condition} 是动态/概率/孤岛/估计类场景，稳态牛顿引擎不能给出其结果", "请用 get_class_baseline 查对应类别基准包"]
            return E.refused(tool, why, problem=prob,
                             applicability_=E.model_mismatch_applicability(why, problem=prob),
                             sources=[paths.source(paths.baselines_dir() / "scenarios" / condition / "scenario.json",
                                                   "场景定义")])
        return E.error(tool, f"未知工况 {condition!r}；可用：{list(I.SUITE_KEYS)}")
    try:
        out = I.run(None if load_factor is not None else condition, load_factor, safeguards)
    except I.EngineError as exc:
        return E.error(tool, str(exc))
    summ = out["summary"]
    tab = V.rows_to_table(out["rows"])
    sol = V.solution_from_table(tab)
    checks = []
    flags = (summ.get("flags") or {}).get("converged") or {}
    for car in I.CARRIERS:
        if car in flags:
            checks.append(E.check(f"{car}.converged", bool(flags[car]), None, None, None, None, "求解器收敛标志"))
    checks += V.check_solution(out["case"], tab, sol)
    deviation = None
    key = None if load_factor is not None else condition
    if key:
        ref = V.rows_to_table(I.reference_rows(key))
        deviation = {}
        for car, m in CANONICAL.items():
            for q, (ck, unit) in m.items():
                a, b = tab.get((car, q)), ref.get((car, q))
                if not a or not b:
                    continue
                diffs = [abs(a[i] - b[i]) for i in a if i in b and math.isfinite(a[i]) and math.isfinite(b[i])]
                if diffs:
                    deviation[f"{car}.{ck}"] = max(diffs)
        worst = max(deviation.items(), key=lambda kv: kv[1]) if deviation else (None, 0.0)
        tol = 1e-6
        checks.append(E.check("matches_stored_reference", worst[1] <= tol, worst[1], tol, None, worst[0],
                              "与存档参考解逐元件最大偏差（各量用各自单位）"))
    keep = ("converged", "iterations", "ranges", "slacks", "losses", "balances", "limits_informational", "timing_s")
    result = {"condition": condition if load_factor is None else f"load x{float(load_factor):g}",
              "safeguards": bool(safeguards), "init_from_condition": out["init_used"],
              "gas_resolved_from_init": out["gas_from_init"], "wall_s": out["wall_s"]}
    result.update({k: summ.get(k) for k in keep})
    if deviation is not None:
        result["max_abs_deviation_from_reference"] = deviation
    if include_state:
        result["state"] = sol
    result = jsonable(result)
    units = {"wall_s": "s", "timing_s.*": "s", "gas_resolved_from_init.iterations": "-"}
    for sec in ("ranges", "slacks", "losses", "balances", "iterations"):
        units.update(_summary_units(sec, result.get(sec) or {}))
    units.update({"limits_informational.gas_laminar_pipes_Re_lt_2300": "-",
                  "limits_informational.gas_pressure_outside_200_400_kPa": "-",
                  "limits_informational.gen_Q_outside_limits[*].*": "Mvar",
                  "limits_informational.gen_Q_outside_limits[*].gen_row": "-"})
    for k in (result.get("max_abs_deviation_from_reference") or {}):
        car, ck = k.split(".", 1)
        units[f"max_abs_deviation_from_reference.{k}"] = next(u for q, (c, u) in CANONICAL[car].items() if c == ck)
    if include_state:
        for car, m in sol.items():
            for ck in m:
                units[f"state.{car}.{ck}.*"] = next(u for q, (c, u) in CANONICAL[car].items() if c == ck)
    ver = E.verification(checks)
    status, msg = "ok", "已求解，独立核验通过"
    if ver["verdict"] == "fail":
        status, msg = "warning", "存在未通过的核验：" + ", ".join(ver["failed"][:6]) + "；这些数值不能作为结论使用"
    elif ver["verdict"] == "未核验":
        status, msg = "warning", ("已求解；" + ver["summary_zh"] + "；数值可作为结论返回，但须标注“未独立核验”并说明原因"
                                  "（见 verification.conclusion）")
    notes = []
    if load_factor is not None:
        notes.append("非标准工况：无存档参考解，只做独立方程核验")
    if condition == "ill_init" and not safeguards:
        notes.append("按工况规定从使雅可比奇异的初值出发；不加保护的牛顿法在电网、热网上预期不收敛")
    a = E.applicability("适用" if load_factor is None else "有条件适用", notes or ["标准工况"], problem=prob,
                        assumptions_zh=V.ASSUMPTIONS_ZH)
    case_src = I.case_path(key) if key else I.case_path("base")
    return E.envelope(tool, result, units=units,
                      sources=[paths.source(case_src, "算例（自定义负荷系数时为基态算例按比例缩放）"),
                               paths.source(I.condition_dir(key) / "init.json", "初值") if key and I.load_init(key) else
                               paths.source(I.case_path("base"), "基态算例"),
                               paths.source(I.reference_dir(key or "base") / "results.csv", "存档参考解")],
                      engine=I.engine_info(), evidence={"suite": I.suite_index().get("suite")},
                      applicability_=a, checks=checks, status=status, message_zh=msg)


def verify_ies134_solution(solution: dict, condition: str = "base") -> dict:
    tool = "verify_ies134_solution"
    if condition not in I.SUITE_KEYS:
        return E.error(tool, f"未知工况 {condition!r}；可用：{list(I.SUITE_KEYS)}")
    if not isinstance(solution, dict) or not solution:
        return E.error(tool, "solution 应为 {能流: {带单位后缀的字段: {元件编号: 数值}}}，例如 "
                             "{'electric': {'Vm_pu': {...}, 'Va_deg': {...}}}")
    canon, notes, rejected = {}, [], []
    for car, fields in solution.items():
        if car not in I.CARRIERS:
            rejected.append(f"未知能流 {car!r}")
            continue
        c, n, r = normalise_carrier(car, fields)
        notes += n
        rejected += r
        if c:
            canon[car] = c
    if not canon:
        return E.refused(tool, ["没有可核验的字段：" + "；".join(rejected[:4])], problem={"condition": condition})
    case = I.load_case(condition)
    spec = V.rows_to_table(I.reference_rows(condition))
    checks = V.check_solution(case, spec, canon, carriers=[c for c in I.CARRIERS if c in canon])
    ref_sol = V.solution_from_table(spec)
    deviation = {}
    for car, m in canon.items():
        for ck, vals in m.items():
            ref = (ref_sol.get(car) or {}).get(ck) or {}
            d = [abs(v - ref[i]) for i, v in vals.items() if i in ref and math.isfinite(v) and math.isfinite(ref[i])]
            if d:
                deviation[f"{car}.{ck}"] = max(d)
    unknown_ids = {}
    for car, m in canon.items():
        for ck, vals in m.items():
            ref = (ref_sol.get(car) or {}).get(ck) or {}
            bad = [i for i in vals if i not in ref]
            if bad:
                unknown_ids[f"{car}.{ck}"] = bad[:5]
    result = {"condition": condition, "carriers_checked": sorted(canon), "unit_conversions_zh": notes,
              "rejected_fields_zh": rejected, "unknown_element_ids": unknown_ids,
              "max_abs_deviation_from_reference": deviation,
              "deviation_note_zh": "与参考解的偏差只作参考；是否满足网络方程以 verification 为准"}
    units = {}
    for k in deviation:
        car, ck = k.split(".", 1)
        units[f"max_abs_deviation_from_reference.{k}"] = next(u for q, (c, u) in CANONICAL[car].items() if c == ck)
    ver = E.verification(checks)
    status = "ok" if ver["verdict"] == "pass" and not rejected else "warning"
    failed = [f"{c['name']}（{c['value']:.3g} {c['unit']}，最大处 {c['worst']}）" if c["value"] is not None else c["name"]
              for c in checks if c["passed"] is False]
    unver = [c for c in checks if c["passed"] is None and c.get("required", True)]
    if ver["verdict"] == "fail":
        msg = "不满足：" + "；".join(failed[:5])
    elif ver["verdict"] == "未核验":
        msg = (f"未核验：{len(unver)} 组方程未能运行（" + "；".join(
            f"{c['name']}" + (f"，{c.get('n_not_verified')} 个元件未核验，如 {', '.join(c.get('not_verified_ids', [])[:3])}"
                              if c.get("not_verified_ids") else "") for c in unver[:5]) + "）")
        if ver["n_checks"]:
            msg += f"；已运行的 {ver['n_checks']} 组在容差内成立"
    else:
        msg = f"已运行的全部 {ver['n_checks']} 组网络方程在容差内成立"
    if rejected:
        msg += "；被拒字段：" + "；".join(rejected[:3])
    return E.envelope(tool, result, units=units,
                      sources=[paths.source(I.case_path(condition), "工况算例（网络参数）"),
                               paths.source(I.reference_dir(condition) / "results.csv", "工况设定注入与参考解")],
                      engine={"name": "studio.mcp.verify", "independent_of_solver": True,
                              "source_sha256": paths.sha256(paths.PKG / "verify.py")},
                      applicability_=E.applicability("适用", ["稳态网络方程核验"], assumptions_zh=V.ASSUMPTIONS_ZH,
                                                     tolerances=V.TOL),
                      checks=checks, status=status, message_zh=msg)
