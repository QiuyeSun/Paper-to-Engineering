"""Method library access: records, dossiers, run records, class baselines, lexical search.

Sources (data root, read-only):
  solver/library/methods.jsonl      the attempted papers (reproduced / partial / failed) with IES134 results
  solver/library/methods/<key>.md   per-paper dossier written by the platform
  solver/library/literature.jsonl   group literature not yet reproduced (metadata + abstract)
  solver/library/baselines.json     class-specific baseline registry
  papers/<key>/summary.json         the paper's run record (status, targets, best round)
  papers/<key>/ies134/ies134_results.json   IES134 migration record (adaptations, cases, class baseline)
  kit_baselines_20261121/baselines/<id>/    class baseline packages (run(scenario) / reference(scenario))
"""
from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache

from . import paths

FIELDS = (("title", 2.0), ("title_zh", 2.0), ("one_line_zh", 1.5), ("method_zh", 1.5), ("summary_zh", 1.0),
          ("class_reason_zh", 1.0), ("abstract", 0.7))

# domain glossary: a query term from one group also searches the others (the platform's own wording + common
# English terms of the papers).  Kept small and explicit; it changes recall only, never the applicability decision.
GLOSSARY = [
    ["孤岛", "islanded", "island", "下垂", "droop", "无平衡节点", "微网", "microgrid"],
    ["暂态", "transient", "动态", "dynamic", "时域", "time-domain"],
    ["管存", "linepack", "line pack"],
    ["热网", "district heating", "heating network", "热力管网", "供热"],
    ["气网", "天然气", "gas network", "natural gas", "gas pipeline", "管网"],
    ["概率", "probabilistic", "monte carlo", "蒙特卡洛", "不确定", "uncertainty", "随机", "stochastic"],
    ["病态", "ill-conditioned", "ill conditioned", "不收敛", "divergence", "robust", "鲁棒"],
    ["前推回代", "backward forward sweep", "forward-backward", "backward/forward", "配电网", "distribution"],
    ["状态估计", "state estimation", "加权最小二乘", "wls"],
    ["电压稳定", "voltage stability", "连续潮流", "continuation power flow", "负荷裕度", "loadability"],
    ["多能流", "integrated energy", "multi-energy", "综合能源", "电-气-热", "energy flow"],
    ["牛顿", "newton", "newton-raphson", "nr"],
    ["全纯嵌入", "holomorphic", "helm"],
    ["压缩机", "compressor"],
    ["储能", "storage", "储热", "thermal storage"],
    ["灵敏度", "sensitivity"],
    ["碳流", "carbon flow", "carbon emission"],
    ["直流", "dc", "hvdc", "vsc"],
]


def _tokens(text: str) -> list:
    text = (text or "").lower()
    toks = re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", text)
    for run in re.findall(r"[一-鿿]+", text):
        if len(run) == 1:
            toks.append(run)
        toks += [run[i:i + 2] for i in range(len(run) - 1)]
    return toks


def expand_query(q: str) -> tuple[list, list]:
    """(tokens, glossary groups used)."""
    ql = (q or "").lower()
    extra, used = [], []
    for group in GLOSSARY:
        if any(t in ql for t in group):
            used.append(group)
            extra += group
    toks = _tokens(q)
    for e in extra:
        toks += _tokens(e)
    return toks, used


@lru_cache(maxsize=1)
def methods() -> dict:
    return {r["key"]: r for r in paths.read_jsonl(paths.library_dir() / "methods.jsonl")}


@lru_cache(maxsize=1)
def literature() -> dict:
    p = paths.library_dir() / "literature.jsonl"
    return {r["key"]: r for r in paths.read_jsonl(p)} if p.is_file() else {}


@lru_cache(maxsize=1)
def baselines() -> dict:
    return paths.read_json(paths.library_dir() / "baselines.json")


@lru_cache(maxsize=1)
def _index(include_literature: bool):
    docs = dict(methods())
    if include_literature:
        for k, r in literature().items():
            docs.setdefault(k, r)
    tf, df = {}, Counter()
    for k, r in docs.items():
        c = Counter()
        for f, w in FIELDS:
            for t in _tokens(str(r.get(f) or "")):
                c[t] += w
        mdl = r.get("model") or {}
        for t in _tokens(str(mdl.get("note_zh") or "")):
            c[t] += 0.7
        tf[k] = c
        df.update(set(c))
    lens = {k: sum(c.values()) for k, c in tf.items()}
    avg = sum(lens.values()) / max(len(lens), 1)
    return docs, tf, df, lens, avg


def search(query: str, top_k: int = 10, include_literature: bool = False) -> list:
    """BM25 over the weighted fields; returns [(key, score)] sorted by score (ties by key)."""
    docs, tf, df, lens, avg = _index(bool(include_literature))
    toks, _ = expand_query(query)
    q = Counter(toks)
    N = len(docs)
    k1, b = 1.4, 0.75
    scores = {}
    for key, c in tf.items():
        s = 0.0
        for t, qn in q.items():
            if t not in c:
                continue
            idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
            f = c[t]
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * lens[key] / avg)) * (1 + 0.2 * (qn - 1))
        if s > 0:
            scores[key] = s
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return ranked[: max(int(top_k), 0)] if top_k else ranked


def record(key: str) -> dict | None:
    return methods().get(key) or literature().get(key)


def dossier_path(key: str):
    return paths.library_dir() / "methods" / f"{key}.md"


def run_record_paths(key: str) -> dict:
    p = paths.papers_dir() / key
    return {"summary": p / "summary.json", "ies134": p / "ies134" / "ies134_results.json",
            "adaptation": p / "ies134" / "ADAPTATION.md", "report": p / "ies134" / "REPORT_IES134.md"}


@lru_cache(maxsize=1024)
def run_records(key: str) -> tuple[dict | None, dict | None]:
    rp = run_record_paths(key)
    out = []
    for k in ("summary", "ies134"):
        try:
            out.append(paths.read_json(rp[k]))
        except Exception:
            out.append(None)
    return out[0], out[1]


def adaptations_zh(ies: dict | None) -> list:
    if not ies:
        return []
    out = []
    for a in ies.get("adaptations") or []:
        if isinstance(a, dict) and a.get("change_zh"):
            out.append(a["change_zh"])
        elif isinstance(a, str):
            out.append(a)
    return out


_CASE_ROLES = ("proposed", "iescore_newton", "baseline_paper")


def ies134_case_summary(ies: dict | None, limit: int = 12) -> dict:
    """Per condition: converged / iterations / time / max_err of the paper method and the comparators (recorded)."""
    if not ies or not isinstance(ies.get("cases"), dict):
        return {}
    out = {}
    for cond, v in list(ies["cases"].items())[:limit]:
        if not isinstance(v, dict):
            continue
        row = {}
        for role in _CASE_ROLES:
            r = v.get(role)
            if not isinstance(r, dict):
                continue
            d = {}
            for f in ("converged", "iterations", "time_s"):
                if f in r and isinstance(r[f], (int, float, bool)):
                    d[f] = r[f]
            me = r.get("max_err") or r.get("max_err_vs_reference")
            if isinstance(me, dict):
                d["max_err"] = {k: x for k, x in me.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}
            row[role] = d
        if row:
            out[cond] = row
    return out


def comparison_baseline(rec: dict, ies: dict | None) -> dict:
    """Which baseline the recorded IES134 verdict was made against."""
    if ies and isinstance(ies.get("class_baseline"), dict):
        cb = ies["class_baseline"]
        return {"kind": "class_baseline", "id": cb.get("id"), "name_zh": cb.get("name_zh"),
                "note_zh": "类别基准（2026-11-21 起的动态、概率、孤岛、稳定、估计类复评）"}
    if ies and isinstance(ies.get("cases"), dict) and any(isinstance(v, dict) and "iescore_newton" in v
                                                          for v in ies["cases"].values()):
        return {"kind": "iescore_newton", "id": "iescore_newton", "name_zh": "IES134 参考牛顿法（iescore）",
                "note_zh": "稳态类以 iescore 牛顿法为精度与耗时参照"}
    return {"kind": None, "id": None, "name_zh": None, "note_zh": "记录中未找到对比基准"}


# ------------------------------------------------------------------------------------------- class baselines
def baseline_package_dir(bid: str):
    return paths.baselines_dir() / "baselines" / bid


def baseline_package(bid: str) -> dict | None:
    d = baseline_package_dir(bid)
    if not d.is_dir():
        return None
    info = {"dir": paths.public_path(d), "files": sorted(p.name for p in d.iterdir() if p.is_file())}
    try:
        v = paths.read_json(d / "validation.json")
    except Exception:
        v = None
    if isinstance(v, dict):
        info["validated"] = v.get("validated")
        sc = v.get("scenario_list") or v.get("scenario_ids") or v.get("scenarios")
        if isinstance(sc, dict):
            sc = list(sc.keys())
        if isinstance(sc, list):
            info["scenarios"] = [s if isinstance(s, str) else str(s.get("id", s)) for s in sc][:12]
        lim = v.get("limitation_zh") or v.get("limitations_zh")
        if lim:
            info["limitations_zh"] = lim if isinstance(lim, list) else [str(lim)]
    readme = d / "README.md"
    if readme.is_file():
        info["readme_head_zh"] = readme.read_text(encoding="utf-8", errors="ignore")[:700]
    info["interface"] = "baseline.run(scenario_id, **options) -> dict；reference.py 给出该场景精度参照（包内 README 说明）"
    return info


def class_ids() -> list:
    return [c["id"] for c in baselines().get("classes", [])]
