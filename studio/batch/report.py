"""Markdown progress table of a batch mirror (for the Readme / weekly report).

    python report.py BATCH_ROOT [--out FILE]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TIER = {"A": "盲复现", "B": "看目标", "C": "补条件"}
VERD = {"reproduced": "复现", "partial": "部分", "failed": "未复现"}


def load(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return {}


def main():
    root = Path(sys.argv[1])
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    rows, n = [], {"done": 0, "rep": 0, "part": 0, "fail": 0, "skip": 0, "run": 0, "A": 0}
    for d in sorted((root / "papers").iterdir()):
        meta = load(d / "src" / "meta.json")
        st = load(d / "status.json")
        if not st:
            continue
        best = st.get("best") or {}
        state = st.get("state")
        if st.get("stage") == "done":
            if state == "skipped":
                n["skip"] += 1
            else:
                n["done"] += 1
                v = best.get("verdict")
                n["rep"] += v == "reproduced"
                n["part"] += v == "partial"
                n["fail"] += v not in ("reproduced", "partial")
                n["A"] += v == "reproduced" and best.get("tier") == "A"
        else:
            n["run"] += 1
        claims = load(d / "rounds" / best["tag"] / "score.json").get("claims", []) if best.get("tag") else []
        cs = "".join({"supported": "✓", "not_supported": "✗", "tie": "=", "not_measured": "·"}.get(c.get("verdict"), "?") for c in claims)
        rows.append((meta.get("cites", 0), f"| {meta.get('label', d.name)} | {meta.get('year','')} | {meta.get('cites','')} | "
                     f"{st.get('feasibility','')} | {st.get('stage','')}/{state} | "
                     f"{VERD.get(best.get('verdict'), '-')}{'（' + TIER.get(best.get('tier'), '') + '）' if best.get('verdict') in ('reproduced','partial') else ''} | "
                     f"{best.get('n_ok','')}/{best.get('n','')} | {cs} | {st.get('ies_applicable') or ''} {st.get('ies_verdict') or ''} |"))
    rows.sort(key=lambda r: -(r[0] or 0))
    proc = n["done"]
    head = [f"已完成 {proc} 篇（另暂缓 {n['skip']}，进行中/排队 {n['run']}）：复现 {n['rep']}（其中盲复现 {n['A']}），部分 {n['part']}，未复现 {n['fail']}；"
            f"复现率 {n['rep']/proc:.0%}，含部分 {(n['rep']+n['part'])/proc:.0%}。" if proc else "尚无完成的论文。", "",
            "| 论文 | 年 | 引用 | 可行性 | 阶段/状态 | 结论 | 目标 | 主张 | IES134 |", "|---|---|---|---|---|---|---|---|---|"]
    text = "\n".join(head + [r[1] for r in rows]) + "\n"
    # deferred papers: what is missing (from the prep agent's feasibility note; no target values)
    defer = []
    for d in sorted((root / "papers").iterdir()):
        st = load(d / "status.json")
        if st.get("state") != "skipped":
            continue
        meta = load(d / "src" / "meta.json")
        f = (load(d / "summary.json").get("paper") or {}).get("feasibility") or {}
        why = (f.get("why_zh") or st.get("skip_reason") or "").replace("\n", " ").replace("|", "/")
        defer.append(((meta.get("cites") or 0), f"| {meta.get('label', d.name)} | {meta.get('year','')} | {meta.get('cites','')} | {f.get('data','')} | {why[:220]} |"))
    if defer:
        defer.sort(key=lambda r: -r[0])
        text += f"\n### 暂缓的论文（{len(defer)} 篇）：缺什么\n\n| 论文 | 年 | 引用 | 数据完整度 | 原因（读论文 Agent 的判断） |\n|---|---|---|---|---|\n" + "\n".join(r[1] for r in defer) + "\n"
    if out:
        Path(out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
