"""Test rounds for the problem-solving workflow: run known-answer problems in parallel and score them.

    python -m studio.solve.testround run   --root BATCH_ROOT --tests tests.json --round R1 [--hosts ef,gpu-host] [--config CFG]
    python -m studio.solve.testround score --root BATCH_ROOT --tests tests.json --round R1

tests.json: [{"id", "category", "title_zh", "problem_zh", "attachments_zh", "ground_truth": [{"ref", "title"}], ...}]
A ground-truth ref is a batch / Zotero key or a DOI.  A hit = the ranking contains the same key, the same DOI, or the
same normalised title.  Scores per test: rank of the first ground-truth hit in the final ranking (solution.json), in
the local candidates, and in the online candidates; for "combination" tests, how many of the listed papers appear.
Results: BATCH_ROOT/solve/_tests/<round>/{jobs.json, score.json, score.md}.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "studio" / "web"))
import common  # noqa: E402
from studio.solve import runner  # noqa: E402


def norm(s):
    return re.sub(r"[^a-z0-9一-鿿]", "", (s or "").lower())[:70]


def gt_index(root: Path, gt):
    """Expand each ground-truth ref to the set of keys / DOIs / titles that identify the same paper."""
    ft = common.jload(root / "solver" / "fulltext_index.json") or {}
    out = []
    for g in gt:
        ref = str(g.get("ref") or "").strip()
        ids = {ref.lower(), ref.lower().replace("doi:", "")}
        title = g.get("title") or ""
        if ref in ft:
            title = title or ft[ref].get("title") or ""
            if ft[ref].get("doi"):
                ids.add(ft[ref]["doi"].lower())
        if ref.lower().startswith(("10.", "doi:")):
            d = ref.lower().replace("doi:", "")
            for k, v in ft.items():
                if (v.get("doi") or "").lower() == d:
                    ids.add(k.lower())
        t = norm(title)
        if t:
            for k, v in ft.items():
                if norm(v.get("title")) == t:
                    ids.add(k.lower())
                    if v.get("doi"):
                        ids.add(v["doi"].lower())
        ids.discard("")
        out.append({"ref": ref or ("title:" + t), "title": title, "ids": ids, "t": t})
    return out


def first_hit(rows, gts, key_fields=("key", "ref", "doi")):
    hits = {}
    for i, r in enumerate(rows or []):
        vals = {str(r.get(f) or "").lower().replace("doi:", "") for f in key_fields}
        vals.discard("")
        lib = r.get("lib") or {}
        if lib.get("key"):
            vals.add(lib["key"].lower())
        t = norm(r.get("title"))
        for g in gts:
            if g["ref"] in hits:
                continue
            if vals & g["ids"] or (t and g["t"] and t == g["t"]):
                hits[g["ref"]] = r.get("rank") or i + 1
    return hits


def run_round(root, tests, rnd, hosts, cfg_path):
    cfg = common.load_config(cfg_path)
    tdir = root / "solve" / "_tests" / rnd
    tdir.mkdir(parents=True, exist_ok=True)
    jobs = common.jload(tdir / "jobs.json") or {}
    for i, t in enumerate(tests):
        if t["id"] in jobs:
            continue
        sid = f"T{rnd}_{t['id']}_{time.strftime('%H%M%S')}"
        prob = t["problem_zh"] + (f"\n\n（随附资料说明：{t['attachments_zh']}）" if t.get("attachments_zh") else "")
        runner.create(root, sid, prob, [], {"scope": t.get("scope", "auto"), "test_id": f"{rnd}:{t['id']}", "host": hosts[i % len(hosts)]}, cfg)
        jobs[t["id"]] = sid
    common.jdump(tdir / "jobs.json", jobs)

    def go(item):
        tid, sid = item
        j = runner.load(root, sid)
        if j.get("state") == "done":
            return tid, 0
        log = open(root / "solve" / sid / "runner.log", "ab")
        p = subprocess.run([sys.executable, "-m", "studio.solve.runner", "--root", str(root), "--job", sid] + (["--config", cfg_path] if cfg_path else []),
                           cwd=str(REPO), stdout=log, stderr=subprocess.STDOUT)
        return tid, p.returncode
    with ThreadPoolExecutor(max(1, len(jobs))) as ex:
        res = list(ex.map(go, jobs.items()))
    print(json.dumps(dict(res)), flush=True)


def score_round(root, tests, rnd):
    tdir = root / "solve" / "_tests" / rnd
    jobs = common.jload(tdir / "jobs.json") or {}
    rows = []
    for t in tests:
        sid = jobs.get(t["id"])
        if not sid:
            continue
        d = root / "solve" / sid
        j = runner.load(root, sid)
        sol = common.jload(d / "out" / "solution.json") or {}
        loc = common.jload(d / "out" / "local_candidates.json") or {}
        onl = common.jload(d / "out" / "online_candidates.json") or {}
        gts = gt_index(root, t["ground_truth"])
        hf, hl, ho = first_hit(sol.get("ranking"), gts), first_hit(loc.get("candidates"), gts), first_hit(onl.get("candidates"), gts)
        comp = [{"ref": c.get("ref"), "rank": 99} for c in ((sol.get("combination") or {}).get("components") or []) if isinstance(c, dict)]
        hc = first_hit(comp, gts)  # papers used in the combined / improved method count for combination tests
        best = min(hf.values()) if hf else None
        steps = {s["name"]: s for s in j.get("steps") or []}
        rows.append({"id": t["id"], "category": t["category"], "title": t["title_zh"], "sid": sid, "state": j.get("state"),
                     "n_gt": len(gts), "found_final": len(set(hf) | set(hc)), "best_rank": best, "hits_final": hf, "hits_combination": list(hc), "hits_local": hl, "hits_online": ho,
                     "coverage": loc.get("coverage"), "online_ran": steps.get("online", {}).get("state") == "done",
                     "answer_type": sol.get("answer_type"), "confidence": sol.get("confidence"),
                     "fulltext": [(x.get("title", "")[:50], x.get("state")) for x in j.get("fulltext") or []],
                     "wall_s": round(sum((s.get("wall_s") or 0) for s in steps.values()), 1),
                     "tokens": sum((s.get("tokens") or 0) for s in steps.values())})
    n = len(rows)
    agg = {"n": n, "done": sum(r["state"] == "done" for r in rows),
           "hit@1": sum(1 for r in rows if r["best_rank"] == 1), "hit@3": sum(1 for r in rows if r["best_rank"] and r["best_rank"] <= 3),
           "hit@10": sum(1 for r in rows if r["best_rank"] and r["best_rank"] <= 10),
           "gt_recall": round(sum(r["found_final"] for r in rows) / max(1, sum(r["n_gt"] for r in rows)), 3)}
    common.jdump(tdir / "score.json", {"aggregate": agg, "rows": rows})
    md = [f"# 测试轮 {rnd}", "", f"共 {n} 题，完成 {agg['done']}；首位命中 {agg['hit@1']}，前 3 命中 {agg['hit@3']}，前 10 命中 {agg['hit@10']}；"
          f"标准答案召回率 {agg['gt_recall']}", "", "| 题号 | 类别 | 题目 | 命中/答案数 | 最好名次 | 本地覆盖 | 联网 | 结论类型 | 用时 s |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['category']} | {r['title']} | {r['found_final']}/{r['n_gt']} | {r['best_rank'] or '—'} | {r['coverage'] or '—'} | "
                  f"{'是' if r['online_ran'] else '否'} | {r['answer_type'] or r['state']} | {r['wall_s']} |")
    (tdir / "score.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "score"])
    ap.add_argument("--root", required=True)
    ap.add_argument("--tests", required=True)
    ap.add_argument("--round", required=True)
    ap.add_argument("--hosts", default="ef,gpu-host")
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    root = Path(a.root).resolve()
    tests = json.loads(Path(a.tests).read_text(encoding="utf-8"))
    if a.cmd == "run":
        run_round(root, tests, a.round, a.hosts.split(","), a.config)
    score_round(root, tests, a.round)


if __name__ == "__main__":
    main()
