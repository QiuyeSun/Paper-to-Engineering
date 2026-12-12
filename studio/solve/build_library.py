"""Build the method library used by the problem-solving agents (方法检索与求解, meeting 2026-11-19 task 1).

    python -m studio.solve.build_library --root BATCH_ROOT --zotero ZOTERO_SQLITE_COPY [--storage ~/Zotero/storage]
                                         [--mineru-cache ~/Zotero/llm-for-zotero-mineru]

Writes BATCH_ROOT/solver/:
  library/README.md            what the agents read first (tiers, fields, how to search)
  library/methods.jsonl        one line per paper the platform attempted to reproduce (display set): method, problem,
                               reproduction outcome, IES134 result, strengths / weaknesses, class, carriers
  library/methods/<key>.md     dossier per reproduced/attempted paper (method summary, assumptions, report excerpts,
                               IES134 summary) -- the "reproduced library" the agents rank first
  library/literature.jsonl     the rest of the IES134 literature pool (Zotero): metadata + abstract only.  PDFs are
                               deliberately NOT exposed: an agent that needs a full text must request it, and the
                               runner delivers it (user upload, or simulated upload from the local store in test mode)
  library/baselines.json       class-specific baseline methods (task 2), copied from BATCH_ROOT/solver/baselines.json
  fulltext_index.json          (runner only, never synced to the agents) key/doi/title -> local PDF and MinerU text

Only metadata, abstracts and the platform's own reports are written; no publisher full text goes into library/.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from pathlib import Path

ATTEMPTED = ("reproduced", "partial", "failed")
FINAL_ZH = {"reproduced": "复现成功", "partial": "部分复现", "failed": "未复现"}
IES_ZH = {"advantage": "优于基准", "parity": "与基准相当", "disadvantage": "不及基准", "mixed": "各有优劣", "not_applicable": "不适用"}


def jload(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None


def norm_title(s):
    return re.sub(r"[^a-z0-9一-鿿]", "", (s or "").lower())[:80]


def clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def read_text(p: Path, n=4000):
    try:
        return Path(p).read_text(encoding="utf-8", errors="ignore")[:n]
    except Exception:
        return ""


def best_round_dir(pdir: Path, summ: dict):
    tag = ((summ or {}).get("best") or {}).get("tag")
    if tag and (pdir / "rounds" / tag).is_dir():
        return pdir / "rounds" / tag
    rounds = sorted((pdir / "rounds").glob("*")) if (pdir / "rounds").is_dir() else []
    return rounds[-1] if rounds else None


def zotero_items(db_path: Path, storage: Path, cache: Path, collection="IES134"):
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True).cursor()
    row = c.execute("select collectionID from collections where collectionName=?", (collection,)).fetchone()
    if not row:
        return []
    ids = [r[0] for r in c.execute("select itemID from collectionItems where collectionID=?", (row[0],))]
    out = []
    for iid in ids:
        key, typ = c.execute("select key,typeName from items join itemTypes using(itemTypeID) where itemID=?", (iid,)).fetchone()
        if typ in ("attachment", "note", "annotation"):
            continue
        f = dict(c.execute("select f.fieldName,v.value from itemData d join fields f using(fieldID) join itemDataValues v using(valueID) "
                           "where d.itemID=?", (iid,)).fetchall())
        authors = [" ".join(x for x in (r[1], r[0]) if x).strip() for r in c.execute(
            "select cr.lastName,cr.firstName from itemCreators ic join creators cr using(creatorID) where ic.itemID=? order by ic.orderIndex", (iid,))]
        pdfs, mds = [], []
        for att_id, att_key, ctype in c.execute("select a.itemID,i.key,a.contentType from itemAttachments a join items i on i.itemID=a.itemID "
                                                "where a.parentItemID=?", (iid,)).fetchall():
            if ctype != "application/pdf":
                continue
            d = storage / att_key
            if d.is_dir():
                pdfs += [str(p) for p in d.iterdir() if p.suffix.lower() == ".pdf"]
            md = cache / str(att_id) / "full.md"
            if md.is_file():
                mds.append(str(md))
        out.append({"key": key, "type": typ, "title": f.get("title") or "", "authors": authors, "year": (f.get("date") or "")[:4],
                    "venue": f.get("publicationTitle") or f.get("proceedingsTitle") or f.get("conferenceName") or f.get("university") or "",
                    "doi": (f.get("DOI") or "").strip(), "abstract": f.get("abstractNote") or "", "lang": f.get("language") or "",
                    "pdfs": pdfs, "mds": mds})
    return out


def build(root: Path, zdb: Path, storage: Path, cache: Path):
    out = root / "solver"
    lib = out / "library"
    (lib / "methods").mkdir(parents=True, exist_ok=True)
    cur = root / "curation_v2"
    classes = jload(cur / "classes_v2.json") or {}
    dups = jload(cur / "duplicates.json") or {}
    wos = (jload(cur / "wos_cites.json") or {}).get("cites") or {}
    fb = (jload(cur / "cites_fallback.json") or {}).get("cites") or {}
    fill = jload(cur / "meta_fill.json") or {}

    methods, seen_doi, seen_title, fulltext, deferred = [], set(), set(), {}, []
    for pdir in sorted((root / "papers").iterdir()):
        key = pdir.name
        summ = jload(pdir / "summary.json") or {}
        st = summ.get("status") or jload(pdir / "status.json") or {}
        meta = dict(jload(pdir / "src" / "meta.json") or summ.get("meta") or {})
        for k, v in (fill.get(key) or {}).items():
            if k != "src" and not meta.get(k):
                meta[k] = v
        cls = classes.get(key) or {}
        final = (summ.get("best") or {}).get("verdict") or st.get("state")
        if final not in ATTEMPTED or cls.get("primary") in (None, "dispatch") or dups.get(key):
            # not in the reproduced library, but still literature (deferred for missing data, dispatch, ...):
            # listed once in literature.jsonl (unless a duplicate record), full text only on request
            if meta.get("doi"):
                seen_doi.add(meta["doi"].lower())
            seen_title.add(norm_title(meta.get("title")))
            fulltext[key] = {"title": meta.get("title"), "doi": meta.get("doi"), "md": str(pdir / "src" / "paper.md") if (pdir / "src" / "paper.md").is_file() else None}
            if not dups.get(key) and meta.get("title"):
                deferred.append({"key": key, "tier": "literature", "source": "课题组文献库（本平台曾尝试读取，暂缓复现）" if final == "skipped" else "课题组文献库",
                                 "title": meta.get("title"), "authors": (meta.get("authors") or [])[:8], "year": meta.get("year"),
                                 "venue": meta.get("venue"), "doi": meta.get("doi"), "class": cls.get("primary"), "mode": cls.get("mode"),
                                 "summary_zh": clip((summ.get("paper") or {}).get("summary_zh"), 600),
                                 "deferred_reason_zh": clip(st.get("skip_reason"), 200) if final == "skipped" else None})
            continue
        curp = jload(cur / "papers" / f"{key}.json") or {}
        text = jload(cur / "text" / f"{key}.json") or {}
        ies = summ.get("ies134") or jload(pdir / "ies134" / "ies134_results.json") or {}
        paper = summ.get("paper") or {}
        best = summ.get("best") or {}
        cite = wos.get(key, {}).get("cites") if isinstance(wos.get(key), dict) else None
        cite_src = "WoS" if cite is not None else (fb.get(key) or {}).get("src")
        if cite is None:
            cite = (fb.get(key) or {}).get("cites")
        rec = {
            "key": key, "tier": final, "tier_zh": FINAL_ZH[final],
            "title": meta.get("title"), "title_zh": curp.get("title_zh"), "authors": meta.get("authors") or [],
            "year": meta.get("year"), "venue": meta.get("venue"), "doi": meta.get("doi"), "cites": cite, "cites_src": cite_src,
            "class": cls.get("primary"), "mode": cls.get("mode"), "carriers": cls.get("carriers") or [], "class_reason_zh": cls.get("reason_zh"),
            "summary_zh": clip(paper.get("summary_zh"), 600),
            "method_zh": clip((summ.get("status") or {}).get("method_zh") or st.get("method_zh") or paper.get("method_zh"), 400),
            "one_line_zh": curp.get("one_line_zh"), "model": curp.get("model"),
            "repro": {"score": best.get("score"), "n_ok": best.get("n_ok"), "n": best.get("n"), "level": best.get("tier")},
            "ies134": {"verdict": ies.get("verdict"), "verdict_zh": IES_ZH.get(ies.get("verdict")), "applicable": ies.get("applicable"),
                       "summary_zh": clip((text.get("ies") or {}).get("summary_zh") or ies.get("summary_zh"), 500),
                       "strengths_zh": [clip(x, 160) for x in (ies.get("strengths_zh") or [])][:3],
                       "weaknesses_zh": [clip(x, 160) for x in (ies.get("weaknesses_zh") or [])][:3]},
            "dossier": f"methods/{key}.md",
        }
        methods.append(rec)
        if rec["doi"]:
            seen_doi.add(rec["doi"].lower())
        seen_title.add(norm_title(rec["title"]))
        fulltext[key] = {"title": rec["title"], "doi": rec["doi"], "md": str(pdir / "src" / "paper.md") if (pdir / "src" / "paper.md").is_file() else None}

        # dossier: the platform's own reports (no publisher text beyond short summaries)
        rd = best_round_dir(pdir, summ)
        parts = [f"# {rec['title']}", "",
                 f"- 键：{key}；作者：{', '.join(rec['authors'][:6])}；{rec['venue'] or ''} {rec['year'] or ''}；DOI：{rec['doi'] or '—'}",
                 f"- 分类：{rec['class']}（{rec['mode']}），能流：{', '.join(rec['carriers'])}",
                 f"- 复现结论：{rec['tier_zh']}，得分 {best.get('score')}（{best.get('n_ok')}/{best.get('n')} 个目标达标，层级 {best.get('tier')}）",
                 f"- IES134：{rec['ies134']['verdict_zh'] or '—'}（适用性 {rec['ies134']['applicable'] or '—'}）", "",
                 "## 论文摘要（平台整理）", rec["summary_zh"] or "—", "", "## 方法", rec["method_zh"] or "—", ""]
        if rec["one_line_zh"]:
            parts += ["## 复现一句话", rec["one_line_zh"], ""]
        if rd is not None:
            for name, n in (("REPORT.md", 3500), ("ASSUMPTIONS.md", 2000)):
                t = read_text(rd / name, n)
                if t:
                    parts += [f"## 复现{'报告' if name == 'REPORT.md' else '假设与补充条件'}（{rd.name}）", t.strip(), ""]
            parts += [f"- 复现代码目录（计算服务器同路径镜像）：papers/{key}/rounds/{rd.name}/", ""]
        if ies:
            parts += ["## IES134 结果", rec["ies134"]["summary_zh"] or "—"]
            if rec["ies134"]["strengths_zh"]:
                parts += ["优点：" + "；".join(rec["ies134"]["strengths_zh"])]
            if rec["ies134"]["weaknesses_zh"]:
                parts += ["不足：" + "；".join(rec["ies134"]["weaknesses_zh"])]
            ad = read_text(pdir / "ies134" / "ADAPTATION.md", 1200)
            if ad:
                parts += ["", "### 对 IES134 的修改", ad.strip()]
        (lib / "methods" / f"{key}.md").write_text("\n".join(parts) + "\n", encoding="utf-8")

    with open(lib / "methods.jsonl", "w", encoding="utf-8") as f:
        for r in methods:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    lit, by_title = [], {}
    zitems = zotero_items(zdb, storage, cache) if zdb and Path(zdb).is_file() else []
    zabs = {norm_title(z["title"]): z["abstract"] for z in zitems if z["abstract"]}
    for d in deferred:  # deferred batch papers: abstract from Zotero when the title matches
        d["abstract"] = clip(zabs.get(norm_title(d["title"]), ""), 1600)
        lit.append(d)
    # the library holds many duplicate items: keep one record per title, but remember every copy's PDF / MinerU text
    for z in zitems:
        t = norm_title(z["title"])
        if t in by_title:
            ft = fulltext.get(by_title[t])
            if ft is not None:
                ft["pdf"] = ft.get("pdf") or (z["pdfs"] or [None])[0]
                ft["md"] = ft.get("md") or (z["mds"] or [None])[0]
                ft.setdefault("zotero_keys", []).append(z["key"])
            continue
        doi = z["doi"].lower()
        if (doi and doi in seen_doi) or t in seen_title:
            # already a method-library paper: its Zotero copy can still serve as a full-text source
            hit = next((k for k, v in fulltext.items() if (doi and (v.get("doi") or "").lower() == doi) or norm_title(v.get("title")) == t), None)
            if hit:
                fulltext[hit]["pdf"] = fulltext[hit].get("pdf") or (z["pdfs"] or [None])[0]
            continue
        by_title[t] = z["key"]
        if doi:
            seen_doi.add(doi)
        lit.append({"key": z["key"], "tier": "literature", "source": "课题组文献库", "title": z["title"], "authors": z["authors"][:8],
                    "year": z["year"], "venue": z["venue"], "doi": z["doi"], "type": z["type"], "abstract": clip(z["abstract"], 1600)})
        fulltext[z["key"]] = {"title": z["title"], "doi": z["doi"], "pdf": (z["pdfs"] or [None])[0], "md": (z["mds"] or [None])[0]}
    seen_title |= set(by_title)

    # the fixed-query Web of Science pool (2026-11-15): metadata + abstract, no full text on disk
    wos_pool = []
    wrec = jload(root.parent / "literature_pack" / "search_expand_20261115" / "records_wos_20261115.json") or []
    for w in wrec:
        t, doi = norm_title(w.get("title")), (w.get("doi") or "").lower()
        if (doi and doi in seen_doi) or t in seen_title:
            continue
        seen_title.add(t)
        if doi:
            seen_doi.add(doi)
        au = w.get("authors") or []
        wos_pool.append({"key": w.get("ut"), "tier": "wos_pool", "source": "WoS 固定检索池（2026-11-15）", "title": w.get("title"),
                         "authors": au[:8] if isinstance(au, list) else au, "year": w.get("year"), "venue": w.get("venue"),
                         "doi": w.get("doi"), "type": w.get("type"), "cites": w.get("cites"), "abstract": clip(w.get("abstract"), 1400)})
    with open(lib / "wos_pool.jsonl", "w", encoding="utf-8") as f:
        for r in wos_pool:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(lib / "literature.jsonl", "w", encoding="utf-8") as f:
        for r in lit:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    bl = jload(out / "baselines.json")
    if bl:
        (lib / "baselines.json").write_text(json.dumps(bl, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "fulltext_index.json").write_text(json.dumps(fulltext, ensure_ascii=False, indent=0), encoding="utf-8")
    (lib / "README.md").write_text(README.format(n_methods=len(methods), n_rep=sum(r["tier"] == "reproduced" for r in methods),
                                                 n_lit=len(lit), n_wos=len(wos_pool)), encoding="utf-8")
    return {"methods": len(methods), "literature": len(lit), "wos_pool": len(wos_pool), "fulltext": len(fulltext)}


README = """# 方法库（供算法生成智能体检索）

两层：
1. `methods.jsonl`（{n_methods} 条，其中复现成功 {n_rep} 条）——本平台**已经尝试复现**的潮流/能流论文。每条含：`key`、`tier`
   （reproduced / partial / failed）、题目（英文 + `title_zh`）、作者、年份、期刊、DOI、引用数、`class`（power_flow / mef_steady /
   mef_dynamic / gas_net / heat_net / probabilistic / other）、`mode`（steady / dynamic / quasi_dynamic）、`carriers`、`summary_zh`、
   `method_zh`、`repro`（得分与达标目标数）、`ies134`（在 IES134 上的结论、优缺点）。`methods/<key>.md` 是该论文的复现档案
   （方法、复现报告、补充条件、IES134 结果与修改），**排序前务必打开前几名的档案核对**。
2. `literature.jsonl`（{n_lit} 条）——课题组文献库中尚未复现的论文，只有题录与摘要（`tier = literature`）。需要全文时，
   在输出的 `fulltext_requests` 中列出，由系统向用户索取 PDF。
3. `wos_pool.jsonl`（{n_wos} 条）——按固定检索式从 Web of Science 核心合集得到、尚未进入课题组文献库的能流/潮流论文，
   只有题录、摘要与 WoS 引用数（`tier = wos_pool`）。需要全文时同样列入 `fulltext_requests`。
4. `baselines.json`（如存在）——各类潮流问题的公认对比基准方法（暂态/动态能流不以牛顿法为基准）。

检索建议：`rg -i "<关键词>" methods.jsonl literature.jsonl wos_pool.jsonl`，中英文关键词都要试（例如 “下垂 droop islanded 孤岛 无平衡节点”、
“暂态 transient 管存 linepack 特征线 characteristic”）。按问题的能流种类、稳态/动态、网络规模与症状（不收敛、病态、无平衡节点、
时延、不确定性）筛选。已复现的方法优先，但不要因此放弃明显更对口的文献库论文。
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--zotero", default="", help="a COPY of zotero.sqlite (with its -wal/-shm next to it)")
    ap.add_argument("--storage", default=str(Path.home() / "Zotero" / "storage"))
    ap.add_argument("--mineru-cache", default=str(Path.home() / "Zotero" / "llm-for-zotero-mineru"))
    a = ap.parse_args()
    r = build(Path(a.root), Path(a.zotero) if a.zotero else None, Path(a.storage), Path(a.mineru_cache))
    print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
