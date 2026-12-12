"""Step definitions and JSON contracts shared by the runner, replay and public view."""
import csv
import json
import math
import re
from pathlib import Path

STAGES = ("统筹", "执行", "校验")
TARGET, PLAN, ENV, GENERATE, MAP, MIGRATE, VERIFY = (
    "目标解析智能体", "任务统筹智能体", "环境诊断智能体", "算法生成智能体", "约束映射智能体", "算法迁移智能体", "合规校验智能体")
STEPS = [
    ("intake", "整理问题与附件", None, "统筹"),
    ("analyze", "解析计算目标", TARGET, "统筹"),
    ("plan", "分解任务、制定计划", PLAN, "统筹"),
    ("environment", "诊断运行环境", ENV, "执行"),
    ("retrieve", "检索本地方法库", GENERATE, "执行"),
    ("online", "联网检索文献", GENERATE, "执行"),
    ("fulltext", "获取论文全文", PLAN, "执行"),
    ("synthesize", "比选算法、形成方案", GENERATE, "执行"),
    ("mapping", "映射约束与数据", MAP, "执行"),
    ("build", "生成代码、复现基准算例", GENERATE, "执行"),
    ("migrate", "适配目标系统并计算", MIGRATE, "校验"),
    ("verify", "四级评价", VERIFY, "校验"),
    ("report", "汇总报告", PLAN, "校验"),
]
AGENTS = {n: a for n, _, a, _ in STEPS if a}
OUTPUTS = {k: f"out/{v}.json" for k, v in dict(analyze="problem_card", plan="plan", environment="environment",
           retrieve="local_candidates", online="online_candidates", synthesize="solution", mapping="mapping",
           build="algorithm", migrate="migration", verify="evaluation", report="report").items()}
REPAIRS = ("mapping", "build", "migrate")
DEPTHS = ("full", "advise")


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def limit(v):
    return v is None or number(v) or (
        isinstance(v, list) and len(v) == 2 and any(map(number, v)) and all(x is None or number(x) for x in v)  # one side may be open
        and (None in v or v[0] <= v[1]))


def strings(names):
    return dict.fromkeys(names.split(), str)


def arrays(names):
    return dict.fromkeys(names.split(), [str])


def year(v):
    return type(v) in (int, str)


request = dict(key=str, title=str, authors=[str], venue=str, year=year, doi=str, url=str, why_zh=str)
candidate = dict(rank=int, title=str, year=year, venue=str, fit=number, why_zh=str)
result = dict(name_zh=str, value=number, unit=str)
repair = dict(trigger_zh=str, action_zh=str, rerun=[REPAIRS])
digest = dict(path=str, sha256=str)
probe = dict(os=str, cpu_threads=int, python=str, packages=strings("numpy scipy pandas matplotlib pandapower networkx numba"),
             sparse=dict(ok=bool, wall_s=number, residual=number, error=str),
             case9=dict(ok=bool, iterations=int, error=str), attachments=[dict(path=str, size=int, status=str)])
SCHEMAS = {
    "analyze": dict(**strings("title_zh restated_zh task_type data_available_zh"),
                    system=dict(carriers=[str], **strings("network_zh steady_or_dynamic time_scale_zh special_zh")),
                    **arrays("difficulties_zh requirements_zh success_criteria_zh keywords_en keywords_zh related_fields_en clarifications_zh"),
                    user_wants_new_method=bool, scope_check=dict(network_computation=bool, well_posed=bool, reason_zh=str),
                    objective=dict(object_zh=str, task_zh=str, **arrays("inputs_zh missing_zh conditions_zh constraints_zh outputs_zh"),
                                   criteria=[dict(id=str, quantity_zh=str, limit=limit, unit=str, level=(1, 2, 3, 4))])),
    "plan": dict(complexity=("低", "中", "高"),
                 tasks=[dict(id=str, agent=tuple(dict.fromkeys(AGENTS.values())), step=tuple(AGENTS), name_zh=str, depends=[str], tools_zh=[str])],
                 search=dict(terms_zh=[str], terms_en=[str], scope_zh=str),
                 knowledge=[dict(name_zh=str, reason_zh=str, detail=("概要", "公式", "公式与推导"))], risks_zh=[str]),
    "environment": dict(items=[dict(item_zh=str, value_zh=str, ok=bool, advice_zh=str)], ok=bool),
    "retrieve": dict(coverage=("solved", "partial", "not_found"), coverage_zh=str, searched_keywords=[str],
                     candidates=[dict(candidate, **strings("key tier authors_short evidence_zh how_to_apply_zh risks_zh"), transfer=bool)],
                     need_online=bool, need_online_zh=str, fulltext_wanted=[request]),
    "online": dict(queries=[str], candidates=[dict(candidate, **strings("authors doi type oa_url field how_to_apply_zh bibtex"),
                                                   cites=int, transfer=bool)], fulltext_wanted=[dict(request, volume=str, pages=str)]),
    "synthesize": dict(answer_type=("existing_method", "transferred_method", "combined_method", "new_method"), summary_zh=str,
                       ranking=[dict(candidate, **strings("ref source authors_short evidence_zh verified"))],
                       plan=dict(**strings("title_zh expected_zh baseline_zh"), **arrays("steps_zh inputs_needed_zh risks_zh"),
                                 verification_sim=dict(**strings("system_zh method_zh baseline_zh effort_zh"), scenarios_zh=[str], criteria_zh=[str])),
                       combination=dict(needed=bool, name_zh=str, components=[dict(ref=str, part_zh=str)],
                                        rationale_zh=str, new_risks_zh=[str], verification_zh=str),
                       transfer_notes_zh=[str], next_actions=[dict(action=str, ref=str, why_zh=str)],
                       confidence=("high", "medium", "low"), limitations_zh=[str]),
    "mapping": dict(knowledge=[strings("name_zh latex role_zh")], variables=[strings("symbol meaning_zh unit base_zh target_zh")],
                    rows=[dict(kind_zh=("变量", "单位", "拓扑", "设备", "边界条件", "假设"), **strings("method_zh target_zh handling_zh"))],
                    assumed=[dict(name_zh=str, value=lambda v: isinstance(v, str) or number(v), unit=str, source_zh=str)]),
    "build": dict(method_zh=str, refs=[str], equations=[strings("name_zh latex code")], iteration_zh=[str], convergence_zh=str,
                  files=[strings("path role_zh")], benchmark=dict(name_zh=str, source_zh=str, checks=[
                      {**strings("quantity_zh unit"), "reference": number, "value": number, "tol": number, "pass": bool}])),
    "migrate": dict(changes_zh=[str], results=[dict(result, id=str)], figures=[strings("file caption_zh")],
                    converged=bool, iterations=int, residual=number),
    "verify": {"levels": [dict(id=int, checks=[{**strings("object_zh criterion_zh value_zh"), "value": lambda v: v is None or number(v),
                                               "limit": limit, "pass": bool}])], "pass": bool,
               "fix": [dict(agent=tuple(AGENTS[s] for s in REPAIRS), step=REPAIRS, what_zh=str)], "conclusion_zh": str},
    "replan": repair,
    "report": dict(title_zh=str, summary_zh=str, key_results=[result], limits_zh=[str]),
    "review": dict(lens=str, summary_zh=str, verdicts=[dict(id=str, verdict=("refuted", "weakened", "survives"),
                                                          **strings("objection_zh evidence_zh fix_zh"))], ranking=[str]),
    "followup": dict(summary_zh=str, actions=[strings("kind what_zh")], results=[dict(result, source=str)],
                     figures=[strings("file caption_zh")], candidates=[dict(**strings("id name_zh idea_zh novelty_zh expected_gain_zh risk_zh cost_zh"),
                     builds_on=[str], quick_check=dict(done=bool, result_zh=str))], selected=lambda v: v is None or isinstance(v, dict),
                     fulltext_wanted=[dict(title=str, authors=[str], venue=str, year=year, volume=str, pages=str, doi=str, url=str, why_zh=str)],
                     next_steps_zh=[str], limits_zh=[str]),
    "record": dict(code=[digest], inputs=[digest], environment=probe, key_results=[result], engine=str, finished=str),
    "rerun": dict(ok=bool, max_rel_diff=lambda v: v is None or number(v), wall_s=number),
    "loops": [dict(repair, n=int, **{"pass": bool})],
}


SECRET = re.compile(r"(?i)\b(?:sk-[\w.-]{10,}|bearer\s+[\w.-]{8,}|(?:api[_-]?key|agent_key|mineru_key|access_token|secret|password)\s*[:=]\s*[\w.-]{8,})")
LOCAL = re.compile(r"(?<![\w.:/%-])/(?:Users|home)/[\w.-]+|\b[A-Za-z]:\\+Users\\+[\w.-]+")


UNITLESS = re.compile(r"[（(](?:单位|量纲)(?:均)?为?\s*1[)）]|(?<=[\d⁰¹²³⁴⁵⁶⁷⁸⁹])（1）|；[^；，。、（）\d]{0,12}量纲均?为?\s*1(?=[；，。）]|$)")
COUNTED = re.compile(r"(\d\s*(?:个|次|项|条|根|维|组)[\u4e00-\u9fa5]{0,6})（1）|(?<=维)（1）")  # "86个未知量（1）"
LONG = re.compile(r"(?<![A-Za-z0-9_./])(?<!\d-)(?<!\d,(?=\d{3}\.))-?\d+\.\d{7,}(?:[eE][-+]?\d+)?(?![A-Za-z0-9_.]*/)")


def readable(t):
    """For reading only, the files keep every digit: no notes on numbers without a unit, six significant digits."""
    t = COUNTED.sub(lambda m: m[1] or "", UNITLESS.sub("", t))

    def short(m):
        s = f"{float(m[0]):.6g}"   # kept as written when the short form would hide a difference to a number next to it
        return m[0] if "e+" in s or re.search(rf"(?<![\d.]){re.escape(s)}(?![\d.]*\d)", t) else s
    return LONG.sub(short, t)


def public_fields(v, schema):
    """Only the fields of the contract, with credentials and account paths masked; a list keeps no empty entry."""
    if isinstance(schema, dict):
        return {k: public_fields(v[k], sub) for k, sub in schema.items() if k in v} if isinstance(v, dict) else None
    if isinstance(schema, list):
        return [x for x in (public_fields(x, schema[0]) for x in v[:200]) if x is not None] if isinstance(v, list) else []
    if isinstance(v, list) and schema is limit:
        return [public_fields(x, number) for x in v[:2]]
    if isinstance(v, str):
        return readable(LOCAL.sub("~", SECRET.sub("***", v)))[:4000]
    if isinstance(v, int) and v.bit_length() <= 1024 or isinstance(v, float) and math.isfinite(v):
        return v
    return None


def public(data, key):
    """The public form of one step output, or None."""
    if not isinstance(data, dict):
        return None
    schema = SCHEMAS[key]
    if key == "verify":
        if "protected_ok" not in data:  # the runner adds it with its own verdict: before that the file is a draft of the agent
            return None
        schema = dict(schema, protected_ok=bool, rerun_ok=bool, levels=[dict(schema["levels"][0], checks=[dict(schema["levels"][0]["checks"][0], finding=bool)])])
    elif key == "analyze":
        schema = {**schema, "class": str, "summary_zh": str}
    elif key in ("retrieve", "online"):
        schema = dict(schema, candidates=[dict(schema["candidates"][0], key=str, title_zh=str, doi=str, ref=str)])
    elif key == "followup":
        schema = dict(schema, selected=dict(id=str, why_zh=str, objections_answered_zh=str))
    return public_fields(data, schema)


def settled(c):
    """A check that asks for no repair: it passes, or it is a confirmed operating violation of the given system."""
    return c["pass"] is True or c.get("finding") is True


def outside(c):
    v, m = c["value"], c["limit"]
    return v is not None and (isinstance(m, list) and (m[0] is not None and v < m[0] or m[1] is not None and v > m[1]) or number(m) and v > m)


def evidence(levels):
    """Each check names its object and criterion; levels 3 and 4 hold measured numbers, and a number outside its limit fails."""
    for lv in levels:
        for c in lv["checks"]:
            if not c["object_zh"].strip() or not c["criterion_zh"].strip() or not (c["value_zh"].strip() or c["value"] is not None):
                raise ValueError(f"level {lv['id']}: every check needs object_zh, criterion_zh and a measured value")
            v, m = c["value"], c["limit"]
            if not isinstance(c.get("finding", False), bool):
                raise ValueError(f"level {lv['id']}, {c['object_zh']}: finding must be true or false")
            if c.get("finding") and (lv["id"] != 4 or c["pass"] or not outside(c)):
                raise ValueError(f"level {lv['id']}, {c['object_zh']}: finding is only for a measured value outside a numeric operating limit in level 4, with pass false")
            if c["pass"] and outside(c):
                raise ValueError(f"level {lv['id']}, {c['object_zh']}: value {v} is outside limit {m} but pass is true "
                                 "(a single limit is an upper bound; use [lo,hi] for a range, [lo,null] for a lower bound)")
        if lv["id"] > 2 and not any(c["value"] is not None and c["limit"] is not None for c in lv["checks"]):
            raise ValueError(f"level {lv['id']} needs at least one check with a numeric value and limit")


def check(value, schema, path):
    if isinstance(schema, (dict, list)) and type(value) is not type(schema):
        raise ValueError(f"{path} expected {type(schema).__name__}")
    if isinstance(schema, dict):
        for k, sub in schema.items():
            if k not in value:
                raise ValueError(f"{path}.{k} missing")
            check(value[k], sub, f"{path}.{k}")
    elif isinstance(schema, list):
        for i, item in enumerate(value):
            check(item, schema[0], f"{path}[{i}]")
    elif isinstance(schema, tuple):
        if type(value) is not type(schema[0]) or value not in schema:
            raise ValueError(f"{path} must be one of {schema}")
    elif not (type(value) is schema if isinstance(schema, type) else schema(value)):
        raise ValueError(f"{path} invalid, expected {getattr(schema, '__name__', type(schema).__name__)}")


def require(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"missing or invalid {path.name}")


def validate_case(folder):
    files = [p for p in folder.rglob("*") if p.suffix.lower() in (".csv", ".json")]
    sources = ("given by the user", "standard test system", "engineering assumption")
    if not files:
        raise ValueError("work/case needs JSON or CSV")
    for p in files:
        require(p)
        with p.open(encoding="utf-8-sig", newline="") as f:
            if p.suffix.lower() == ".csv":
                groups = list(csv.DictReader(f))
            else:
                data = json.load(f)
                groups = data if isinstance(data, list) else [data]
            if not groups or any(not isinstance(g, dict) or g.get("source") not in sources for g in groups):
                raise ValueError(f"{p.name}: each group or row requires source in {sources}")
            blank = open_values(groups)
            if blank:
                raise ValueError(f"{p.name}: no value for {', '.join(blank[:12])}. Take a standard or cited value as engineering "
                                 "assumption, or leave the entry out when the solution does not depend on it")


LIMIT = re.compile(r"(^|[^a-z])(min|max|minimum|maximum|lower|upper|limits?|bounds?)([^a-z]|$)|[上下]限|限值", re.I)


def open_values(x, field=""):
    """Names of the entries {"name": ..., "value": null or blank} of a case; an open limit (min, max, ...) is allowed."""
    if isinstance(x, list):
        return [n for v in x for n in open_values(v, field)]
    if not isinstance(x, dict):
        return []
    name, v = str(x.get("name") or field or "value"), x.get("value", 0)
    blank = v is None or (isinstance(v, str) and not v.strip())
    own = [name[:60]] if blank and not LIMIT.search(f"{field} {name}".replace("_", " ")) else []
    return own + [n for k, v in x.items() for n in open_values(v, str(k))]


def validate(step, data, out):
    check(data, SCHEMAS[step], step)
    work = out / "work"
    if work.is_symlink() or any(p.is_symlink() for p in work.rglob("*")):
        raise ValueError("work cannot contain symlinks")
    if step == "plan":
        if not data["tasks"] or not data["knowledge"]:
            raise ValueError("plan requires tasks and knowledge")
        seen = set()
        for t in data["tasks"]:
            if t["agent"] != AGENTS[t["step"]] or t["id"] in seen or set(t["depends"]) - seen:
                raise ValueError("tasks require the assigned agent, unique ids and earlier dependencies")
            seen.add(t["id"])
    elif step == "replan":
        steps = data["rerun"]
        if not steps or len(steps) != len(set(steps)):
            raise ValueError("rerun needs distinct repair steps")
        steps.sort(key=REPAIRS.index)
    elif step == "environment" and not data["items"]:
        raise ValueError("environment.items must contain the probe assessment")
    elif step == "mapping":
        validate_case(work / "case")
    elif step == "build":
        require(work / "code/run_benchmark.py")
        bench = work / "benchmark.json"
        require(bench)
        if not isinstance(json.loads(bench.read_text(encoding="utf-8")), dict) or not data["benchmark"]["checks"]:
            raise ValueError("benchmark needs a JSON object and checks")
    elif step == "migrate":
        if data["iterations"] < 0 or data["residual"] < 0:
            raise ValueError("iterations and residual must be nonnegative")
        require(work / "code/run_case.py")
        require(work / "results.json")
        if not isinstance(json.loads((work / "results.json").read_text(encoding="utf-8")), (dict, list)):
            raise ValueError("results.json must contain states")
        if not 2 <= len(set(f["file"] for f in data["figures"])) <= 4:
            raise ValueError("provide 2–4 distinct PNG figures")
        for f in data["figures"]:
            name = f["file"]
            if Path(name).name != name or not name.endswith(".png") or "\\" in name or ":" in name:
                raise ValueError("figure file must be a PNG basename")
            require(work / "figures" / name)
    elif step == "verify":
        if [x["id"] for x in data["levels"]] != [1, 2, 3, 4] or any(len(x["checks"]) < 2 for x in data["levels"]):
            raise ValueError("levels 1–4 need at least two checks each")
        evidence(data["levels"])
        if any(f["agent"] != AGENTS[f["step"]] for f in data["fix"]):
            raise ValueError("fix.agent must own fix.step")
        if not any(p.is_file() and p.stat().st_size for p in (work / "verify").rglob("*.py")):
            raise ValueError("missing independent verification code")
    elif step in ("report", "synthesize"):
        require(out / ("report.md" if step == "report" else "solution.md"))
    elif step == "online" and data["candidates"]:
        require(out / "online.bib")
