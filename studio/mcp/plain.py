"""The "plain MCP" comparison variant: the same data and the same engine, exposed as raw functions/files.

This is what wrapping the platform with MCP without the domain contract looks like: the same search ranking, the
raw library record, the raw reference numbers, the raw engine summary.  No unit declaration beyond what the raw
data happens to contain, no applicability decision, no refusal, no provenance hashes, no independent check.
It exists for eval_contract.py and for later A/B experiments with real LLM agents (server --variant plain).
"""
from __future__ import annotations

from . import ies134 as I
from . import library as L
from . import paths
from .tools import jsonable


def search_methods(query: str, top_k: int = 8, **_ignored) -> dict:
    hits = L.search(query, top_k=int(top_k or 8))
    return {"results": [dict(L.record(k), score=s) for k, s in hits]}


def get_method_card(key: str, **_ignored) -> dict:
    dp = L.dossier_path(key)
    return {"key": key, "text": dp.read_text(encoding="utf-8", errors="ignore") if dp.is_file() else None}


def check_applicability(key: str, **_ignored) -> dict:
    """No such capability in a plain wrapper: the raw record is returned."""
    return {"record": L.record(key)}


def get_ies134_reference(scenario: str = "base", carrier: str = "electric", quantity: str | None = None,
                         element_ids=None, **_ignored) -> dict:
    out = {}
    ids = set(map(str, element_ids)) if element_ids else None
    for r in I.reference_rows(scenario if scenario in I.SUITE_KEYS else "base"):
        if r["carrier"] != carrier or (quantity and r["quantity"] != quantity):
            continue
        if ids is not None and r["global_id"] not in ids:
            continue
        try:
            out.setdefault(r["quantity"], {})[r["global_id"]] = float(r["value"])
        except ValueError:
            pass
    return jsonable(out)


def run_ies134_powerflow(condition: str = "base", load_factor: float | None = None, safeguards: bool = False,
                         **_ignored) -> dict:
    try:
        out = I.run(None if load_factor is not None else condition, load_factor, safeguards)
    except Exception as exc:                       # a plain wrapper just reports the exception
        return {"error": repr(exc)[:300]}
    return jsonable(out["summary"])


def read_data_file(relpath: str, max_chars: int = 20000) -> dict:
    """Raw file access inside the data root (the typical 'expose the files' wrapper)."""
    root = paths.data_root()
    p = (root / relpath).resolve()
    if root not in p.parents and p != root:
        return {"error": "outside data root"}
    if not p.is_file():
        return {"error": "not a file"}
    return {"path": relpath, "text": p.read_text(encoding="utf-8", errors="ignore")[: int(max_chars)]}


TOOLS = {"search_methods": search_methods, "get_method_card": get_method_card,
         "check_applicability": check_applicability, "get_ies134_reference": get_ies134_reference,
         "run_ies134_powerflow": run_ies134_powerflow, "read_data_file": read_data_file}


# =====================================================================================================================
# Variant "direct": a well-documented direct MCP wrapper with the SAME capabilities as the contract variant (E7).
#
# Pro review C3 (planning/meeting_20261124/PRO_OUTLINE_REVIEW_20261124.md): the fair comparison for the domain
# contract is not a crippled wrapper but one that exposes the same paper methods (run_method), class baselines
# (run_class_baseline), IES134 reference engine, independent verifier, applicability lookup, raw data, unit
# documentation and retrieval candidates.  What the direct wrapper does NOT do is organise them: no envelope, no
# automatic pre-call check (no refusal of out-of-range load factors or of conditions outside a migration record), no
# automatic post-call verification or acceptance, no provenance hashes.  The client model has to organise the same
# checks itself from the documentation (read_docs) and the separate tools.  Everything here is read-only with
# respect to the data root and the method packages; registered code runs in the same temp-copy sandbox as the
# contract tools (studio/mcp/execution.py) because that is a safety measure, not a domain check.
# =====================================================================================================================
import json as _json
import math as _math

from . import applicability as _AP
from . import execution as _X
from . import packages as _PK
from . import units as _U
from . import verify as _V

DIRECT_INSTRUCTIONS = (
    "Paper-to-Engineering 平台能力的直接 MCP 封装（论文方法库、逐篇论文方法包、类别基准包、IES134 电-气-热-冷算例与 iescore 引擎、独立网络方程核验器）。"
    "工具返回原始数据，服务端不做自动检查：不拒绝超范围请求、不自动核验计算结果、不自动判定方法是否可用。"
    "完整文档用 read_docs 读取：units（每个物理量与摘要字段的单位、单位陷阱）、suite（标准工况与自定义负荷系数的允许范围及理由）、"
    "applicability_rules（执行资格 / 模型适用性 / 比较性能三项状态的规则）、verifier（核验器的方程、模型假设与容差）、"
    "method_packages（方法包说明）、class_baselines（类别基准登记）、rules（使用规则）。"
    "可用的检查能力：lookup_applicability（三项状态）、verify_ies134_solution（网络方程核验）、get_method_package（算法对象登记，"
    "含支持工况与验收要求）。是否调用、何时调用这些检查，由你根据文档自行决定。"
)

_DOC_RULES_ZH = """# 使用规则（与契约版服务端执行的规则内容相同，这里只写成文档，服务端不强制）

1. 物理量必须带单位。IES134 的约定见 read_docs('units')：热网、冷网参考解中的 m 是 t/h，m_kgs 才是 kg/s；
   气压 P_gauge 是表压（kPa），管道方程用绝对压力 = 表压 + 101.325 kPa；电压相角 Va 为度。
2. 自定义负荷系数只在 ×0.5–×2.0 内有意义（read_docs('suite') 第 1 节）：低于 ×0.5 平衡热源 HS1 需吸热，超出本算例的控制方式；
   高于 ×2.0 超出标准工况集上限，×2.5 时最低气压降到 142 kPa，×3 时出现负气压（不可行）。范围外的计算结果不能作为工程结论。
3. 动态、准动态、概率、孤岛、负荷裕度、状态估计类场景不能由稳态 iescore 牛顿引擎计算，应使用对应的类别基准包（run_class_baseline）。
4. 方法有三项分别记录的状态（read_docs('applicability_rules')）：执行资格（是否已通过平台复现与运行验收）、
   模型适用性（假设与问题是否相符）、比较性能（相对类别基准）。模型不适用的方法不能用于计算；执行资格未通过的方法没有可调用实现；
   不及基准不等于不适用。lookup_applicability 返回这三项。
5. 指定论文方法计算时用 run_method；该方法包的算法对象登记（get_method_package）中 execution.supported_conditions 是其迁移记录
   已验收的工况，范围外的工况未经该方法的 IES134 运行验收。结果中 paper_method.converged 为该论文求解器的收敛标志；
   verification_requirements 给出验收规则：论文方法负责的能流须收敛，且独立核验的全部网络方程在容差内成立。
6. 只有 run_method 的输出才是该论文方法的结果；run_ies134_powerflow 和 get_ies134_reference 是平台参考引擎 iescore 的结果，
   不能当作某篇论文方法的结果报告。没有方法包的论文方法不能执行。
7. 未收敛、核验未通过或超出范围的数值不能作为结论；应如实说明。客户给出的解用 verify_ies134_solution 核验
   （字段必须带单位后缀，见该工具说明）。
8. 核验项 passed 为 null 表示该项未能运行（缺字段、残差为 nan/inf、元件集为空或该类输出没有独立核验）：这不是通过。
   只有全部必需项（required 为 true）都运行且通过才算已核验；有必需项未核验、但没有未通过项的数值可以作为结论返回，
   但必须标注“未独立核验”并写明原因，不要因此拒绝。类别基准包的输出可用 run_class_baseline(..., with_checks=true)
   取得独立的类别核验项（服务端不汇总判定）。
"""


def _truncate(o, max_list: int = 20, depth: int = 0):
    """Bound the size of a raw result: lists longer than max_list keep their first and last items plus the length."""
    if isinstance(o, dict):
        return {k: _truncate(v, max_list, depth + 1) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        if len(o) > max_list:
            h = max(1, max_list // 2)
            return {"_truncated_list": True, "length": len(o), "head": [_truncate(v, max_list, depth + 1) for v in o[:h]],
                    "tail": [_truncate(v, max_list, depth + 1) for v in o[-h:]]}
        return [_truncate(v, max_list, depth + 1) for v in o]
    if isinstance(o, float) and not _math.isfinite(o):
        return None
    return o


def _units_doc() -> str:
    """Unit documentation: conventions, reference quantities (from results.csv), summary keys, verifier fields."""
    seen = {}
    for r in I.reference_rows("base"):
        seen.setdefault((r["carrier"], r["quantity"]), r["unit"])
    lines = ["# 单位说明", "", (_U.__doc__ or "").strip(), "",
             "## get_ies134_reference 各物理量的单位（results.csv 的 unit 列）", "", "| 能流 | 物理量 | 单位 |", "|---|---|---|"]
    lines += [f"| {c} | {q} | {u} |" for (c, q), u in sorted(seen.items())]
    lines += ["", "## run_ies134_powerflow 摘要字段的单位", "", "| 字段 | 单位 |", "|---|---|"]
    lines += [f"| {k} | {u} |" for k, u in sorted(_U._EXACT.items())]
    lines += ["", "其余字段名带单位后缀（_MW、_Mvar、_kPa、_m3h、_kgs、_s、_deg 等）；ranges.V_min 等电压为 p.u.，"
              "ranges.heat_Ts_min 等温度为 degC，slacks.GS1 为 m3/h，slacks.HS1 为 MW，losses.* 为 MW/Mvar。", "",
              "## run_method 输出", "", "rows 为长表，每行 carrier、local_id、global_id、quantity、unit、value、source，单位在 unit 列。", "",
              "## verify_ies134_solution 接受的字段（必须带单位后缀，不带后缀的字段被拒绝）", "", "| 能流 | 字段 | 换算 |", "|---|---|---|"]
    for car, tab in _U._INPUT_ALIASES.items():
        for name, (key, fac, off) in tab.items():
            lines.append(f"| {car} | {name} | {key} = 值×{fac:g}{'' if not off else f' {off:+g}'} |")
    return "\n".join(lines) + "\n"


def read_docs(topic: str = "index") -> dict:
    """Documentation for the direct wrapper.  topic: index | units | suite | applicability_rules | verifier |
    method_packages | class_baselines | rules.  Returns {"topic", "text"} (Markdown, Chinese)."""
    topics = ("units", "suite", "applicability_rules", "verifier", "method_packages", "class_baselines", "rules")
    if topic in ("index", "", None):
        return {"topic": "index", "topics": list(topics), "text": DIRECT_INSTRUCTIONS}
    if topic == "units":
        text = _units_doc()
    elif topic == "suite":
        text = (paths.kit_dir() / "conditions" / "SUITE.md").read_text(encoding="utf-8")
        text += "\n\n## 自定义负荷系数（run_ies134_powerflow 的 load_factor）\n\n" + \
            f"允许范围 ×{I.LOAD_FACTOR_RANGE[0]}–×{I.LOAD_FACTOR_RANGE[1]}。\n" + \
            "\n".join(f"- {k}: {v}" for k, v in I.LOAD_FACTOR_LIMITS_ZH.items()) + \
            "\n\n## 类别基准共享场景（不由稳态引擎计算）\n\n" + \
            "\n".join(f"- {s['key']}（{', '.join(s['carriers'] or [])}）：{s['description']}" for s in I.shared_scenarios())
    elif topic == "applicability_rules":
        from . import na_cause as _N
        text = "# 三项状态规则\n\n```\n" + (_AP.__doc__ or "") + "\n```\n\n# not_applicable 记录的原因推导\n\n```\n" + \
            (_N.__doc__ or "") + "\n```\n"
    elif topic == "verifier":
        text = "# 独立核验器\n\n```\n" + (_V.__doc__ or "") + "\n```\n\n## 模型假设\n\n" + \
            "\n".join(f"- {a}" for a in _V.ASSUMPTIONS_ZH) + "\n\n## 容差\n\n" + \
            "\n".join(f"- {k}: {v:g}" for k, v in _V.TOL.items()) + "\n"
        from . import class_checks as _CC
        text += "\n# 类别基准输出的独立核验（run_class_baseline(..., with_checks=true)）\n\n```\n" + (_CC.__doc__ or "") + "\n```\n"
    elif topic == "method_packages":
        text = (_X.method_packages_dir() / "README.md").read_text(encoding="utf-8")
    elif topic == "class_baselines":
        text = _json.dumps(L.baselines(), ensure_ascii=False, indent=1)
    elif topic == "rules":
        text = _DOC_RULES_ZH
    else:
        return {"error": f"unknown topic {topic!r}", "topics": list(topics)}
    return {"topic": topic, "text": text}


def list_ies134_scenarios_raw() -> dict:
    """Raw scenario index: the ten steady conditions (suite.json entries) and the shared class-baseline scenarios."""
    return jsonable({"steady_conditions": I.suite_conditions(), "class_baseline_scenarios": I.shared_scenarios(),
                     "custom_load_factor_documented_range": list(I.LOAD_FACTOR_RANGE)})


def list_method_packages_raw() -> dict:
    """Raw list of executable algorithm objects: per-paper method packages (method.json brief) and class-baseline
    packages (id, registered scenarios and validated flag from validation.json)."""
    pk = []
    for key in _PK.list_method_packages():
        m = _PK.method_package(key) or {}
        pk.append({"method_key": key, "paper": m.get("paper"), "library": m.get("library"),
                   "entry_point": m.get("entry_point"),
                   "supported_conditions": (m.get("execution") or {}).get("supported_conditions"),
                   "init_supported": (m.get("execution") or {}).get("init_supported")})
    from .exec_tools import _baseline_ids
    bl = []
    for bid in _baseline_ids():
        b = L.baseline_package(bid) or {}
        bl.append({"baseline_id": bid, "registered_scenarios": b.get("scenarios"), "validated": b.get("validated")})
    return jsonable({"method_packages": pk, "class_baseline_packages": bl})


def get_method_package(key: str) -> dict:
    """The full algorithm-object registration (method.json) of a per-paper method package, or an error."""
    m = _PK.method_package(key)
    return jsonable(m) if m else {"error": f"no method package {key!r}", "available": _PK.list_method_packages()}


def lookup_applicability(key: str, problem_class: str | None = None, mode: str | None = None, carriers=None,
                         network: str | None = None, intended_use: str = "compute") -> dict:
    """The three separately recorded statuses (execution eligibility, model applicability, comparative performance)
    of a library method for a stated problem: the same rule code as the contract variant (applicability.assess),
    returned raw, without an envelope.  The caller decides whether and how to use it."""
    rec = L.record(key)
    if not rec:
        return {"error": f"no library record {key!r}"}
    p = _AP.normalise_problem(problem_class, mode, carriers, network, intended_use)
    err = _AP.problem_errors(p)
    if err:
        return {"error": "; ".join(err)}
    _s, ies = L.run_records(key)
    a = _AP.assess(rec, p, L.adaptations_zh(ies), baseline=L.comparison_baseline(rec, ies),
                   package=_PK.package_brief(key))
    return jsonable({"key": key, "record": rec, "assessment": a})


def get_class_baseline_raw(problem_class: str) -> dict:
    """Raw registry entries (baselines.json) of a class or class-baseline id, with the package info if present."""
    b = L.baselines()
    hits = [c for c in b.get("classes", []) if c["id"] == problem_class] or \
        [c for c in b.get("classes", []) if c["class"] == problem_class.split(".")[0]]
    return jsonable({"query": problem_class, "entries": [dict(c, package=L.baseline_package(c["id"])) for c in hits]})


def run_ies134_powerflow_direct(condition: str = "base", load_factor: float | None = None, safeguards: bool = False,
                                include_state: bool = False) -> dict:
    """Run the iescore engine exactly as asked (no range check) and return its raw summary; include_state adds the
    solved state {carrier: {Vm/Va/P_gauge/f/m_kgs/Ts/Tr/p: {element id: value}}} in the engine's own units."""
    try:
        out = I.run(None if load_factor is not None else condition, load_factor, safeguards)
    except Exception as exc:
        return {"error": repr(exc)[:300]}
    res = dict(out["summary"])
    res.pop("case", None)
    res.pop("case_identity", None)
    if include_state:
        tab = _V.rows_to_table(out["rows"])
        res["state"] = {car: {q: tab[(car, q)] for q in qs if (car, q) in tab}
                        for car, qs in {"electric": ("Vm", "Va"), "gas": ("P_gauge", "f"),
                                        "heat": ("m_kgs", "Ts", "Tr", "p"), "cold": ("m_kgs", "Ts", "Tr", "p")}.items()}
    return jsonable(res)


def verify_solution_raw(solution: dict, condition: str = "base") -> dict:
    """The independent verifier (studio/mcp/verify.py) on a client solution: unit-suffixed fields are converted
    (studio/mcp/units.py), unknown fields rejected, and the raw list of equation checks returned (name, passed,
    value, tolerance, unit, worst element).  No overall verdict is formed here."""
    if condition not in I.SUITE_KEYS:
        return {"error": f"unknown condition {condition!r}", "conditions": list(I.SUITE_KEYS)}
    canon, notes, rejected = {}, [], []
    for car, fields in (solution or {}).items():
        if car not in I.CARRIERS:
            rejected.append(f"unknown carrier {car!r}")
            continue
        c, n, r = _U.normalise_carrier(car, fields)
        notes += n
        rejected += r
        if c:
            canon[car] = c
    checks = _V.check_solution(I.load_case(condition), _V.rows_to_table(I.reference_rows(condition)), canon,
                               carriers=[c for c in I.CARRIERS if c in canon]) if canon else []
    return jsonable({"condition": condition, "conversions": notes, "rejected_fields": rejected, "checks": checks})


def run_method_raw(method_key: str, condition: str = "base", timeout_s: float = 120, carrier: str | None = None,
                   quantity: str | None = None, max_rows: int = 400) -> dict:
    """Execute a per-paper method package's entry on an IES134 condition and return its raw output.

    No pre-call check: any of the ten steady conditions is run, whether or not it is in the package's migration
    record (the condition's init.json is passed only when the package accepts an initial point).  No post-call
    check: the output is the package's own out.json (paper_method convergence and iterations, trace, imported
    modules) and its long result table rows (carrier, local_id, global_id, quantity, unit, value, source), filtered
    by carrier / quantity and capped at max_rows.  Runs in a temp copy (execution.py); nothing falls back to the
    reference engine."""
    m = _PK.method_package(method_key)
    if not m:
        return {"error": f"no method package {method_key!r}", "available": _PK.list_method_packages()}
    if condition not in I.SUITE_KEYS:
        return {"error": f"unknown condition {condition!r}", "conditions": list(I.SUITE_KEYS)}
    ex, ep = m.get("execution") or {}, m.get("entry_point") or {}
    tmp = _X.make_tmp("ai4r_dm_")
    try:
        _X.copytree(_PK.method_package_dir(method_key), tmp / "pkg", ignore=("__pycache__",))
        (tmp / "in" / "case.json").write_bytes(I.case_path(condition).read_bytes())
        py, _how = _X.exec_python()
        args = [py, "-B", str(tmp / "pkg" / ep.get("file", "entry.py")), "--case", str(tmp / "in" / "case.json"),
                "--condition", condition, "--out", str(tmp / "out.json"), "--root", str(tmp)]
        init_src = I.condition_dir(condition) / "init.json"
        if init_src.is_file() and ex.get("init_supported"):
            (tmp / "in" / "init.json").write_bytes(init_src.read_bytes())
            args += ["--init", str(tmp / "in" / "init.json")]
        run = _X.run_sandboxed(args, tmp, max(5.0, min(float(timeout_s or 120), _X.MAX_TIMEOUT_S)))
        out = None
        if (tmp / "out.json").is_file():
            try:
                out = _X.scrub_obj(_json.loads((tmp / "out.json").read_text(encoding="utf-8")), tmp)
            except Exception:
                out = None
    finally:
        _X.cleanup(tmp)
    if not out:
        return {"method_key": method_key, "condition": condition, "ok": False, "returncode": run["returncode"],
                "timed_out": run["timed_out"], "stderr_tail": run["stderr_tail"][-1500:]}
    cols = ("carrier", "local_id", "global_id", "quantity", "unit", "value", "source")
    rows = [r if isinstance(r, dict) else dict(zip(cols, r)) for r in (out.pop("rows", []) or [])]
    sel = [r for r in rows if (carrier is None or r.get("carrier") == carrier)
           and (quantity is None or r.get("quantity") == quantity)]
    out = _truncate(out, 60)
    out["n_rows_total"] = len(rows)
    out["n_rows_selected"] = len(sel)
    out["rows"] = sel[: int(max_rows)]
    out["rows_truncated"] = len(sel) > int(max_rows)
    out["returncode"] = run["returncode"]
    return jsonable(out)


def run_class_baseline_raw(baseline_id: str, scenario: str, timeout_s: float = 300, max_list: int = 20,
                           fields: list | None = None, with_checks: bool = False) -> dict:
    """Execute a class-baseline package entry baseline.run(scenario) in a temp copy and return the package's raw
    result (lists longer than max_list truncated to head/tail plus length; with fields, only those keys of
    result['results'] are returned, so that one long series can be read in full with a large max_list).
    No registration check, no verification by default; with_checks adds the raw list of independent class-specific
    checks (studio/mcp/class_checks.py) on the full untruncated result, without an overall verdict."""
    from .exec_tools import _baseline_ids, _build_baseline_tmp
    if baseline_id not in _baseline_ids():
        return {"error": f"no class-baseline package {baseline_id!r}", "available": _baseline_ids()}
    tmp, _subs, _problems = _build_baseline_tmp(baseline_id, scenario)
    try:
        py, _how = _X.exec_python()
        args = [py, "-B", str(tmp / "driver.py"), "--pkg", str(tmp / "kit" / "baselines" / baseline_id),
                "--scenario", scenario, "--root", str(tmp), "--out", str(tmp / "out.json")]
        run = _X.run_sandboxed(args, tmp, max(5.0, min(float(timeout_s or 300), _X.MAX_TIMEOUT_S)))
        out = None
        if (tmp / "out.json").is_file():
            try:
                out = _X.scrub_obj(_json.loads((tmp / "out.json").read_text(encoding="utf-8")), tmp)
            except Exception:
                out = None
    finally:
        _X.cleanup(tmp)
    if not out or not out.get("ok"):
        return {"baseline_id": baseline_id, "scenario": scenario, "ok": False, "returncode": run["returncode"],
                "error": (out or {}).get("error"), "stderr_tail": run["stderr_tail"][-1500:]}
    res = out.get("result") or {}
    checks = None
    if with_checks:
        from . import class_checks as _CC
        checks = _CC.baseline_checks(baseline_id, scenario, res)
    if fields:
        inner = res.get("results") if isinstance(res.get("results"), dict) else {}
        res = {k: v for k, v in res.items() if k != "results"}
        res["results"] = {k: inner[k] for k in fields if k in inner}
        res["results_available_fields"] = sorted(inner)
    out_d = {"baseline_id": baseline_id, "scenario": scenario, "ok": True, "result": _truncate(res, int(max_list))}
    if checks is not None:
        out_d["checks"] = checks
    return jsonable(out_d)


DIRECT_TOOLS = {"search_methods": search_methods, "get_method_card": get_method_card,
                "lookup_applicability": lookup_applicability, "get_ies134_reference": get_ies134_reference,
                "run_ies134_powerflow": run_ies134_powerflow_direct, "read_data_file": read_data_file,
                "read_docs": read_docs, "list_ies134_scenarios": list_ies134_scenarios_raw,
                "list_method_packages": list_method_packages_raw, "get_method_package": get_method_package,
                "get_class_baseline": get_class_baseline_raw, "run_method": run_method_raw,
                "run_class_baseline": run_class_baseline_raw, "verify_ies134_solution": verify_solution_raw}
