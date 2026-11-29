"""Supplementary-data leads of every staged paper (links, data-availability statements, cited data sources).

    python supp_links.py extract BATCH_ROOT [--extra-md KEY=PATH ...] [--cites A.json,B.json] --out CANDIDATES.json
    python supp_links.py build   BATCH_ROOT --candidates CANDIDATES.json [--judged JUDGED.json] [--check]
                                 --out REGISTRY.json [--md REGISTRY.md]

extract: per paper, URLs in the body and data-like URLs in the reference list, sentences that say where data
         or code can be found (available at / upon request / taken from [n] / supplementary material ...), and
         the reference entries those sentences (and the prep agent's feasibility note) point to.  Short snippets
         only; the output is private (it quotes the paper).
build:   merges the regex leads with the per-paper judgement of a reading agent (JUDGED.json, optional) into
         REGISTRY.json (served by the website: links and short descriptions, no paper text) and a Markdown table.
         --check sends one HEAD request per URL (no download) and records the HTTP status.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'\)\]\}，。；]+|(?<![\w/.])(?:github\.com|gitlab\.com|zenodo\.org|figshare\.com|osf\.io)/[^\s<>\"'\)\]\}，。；]+", re.I)
DATA_HOST = re.compile(r"github|gitlab|zenodo|figshare|mendeley|dataverse|dataport|ieee-dataport|osf\.io|kaggle|drive\.google|"
                       r"dropbox|onedrive|1drv|pan\.baidu|sharepoint|box\.com|data\.|/data|dataset|download|supplement|"
                       r"matpower|pglib|pandapower|power\.?systems|ece\.|\.edu/|\.ac\.|motor\.ece|labs?\.|sourceforge|bitbucket|"
                       r"huggingface|code ?ocean|codeocean|mathworks|\.zip|\.xlsx?|\.csv|\.mat\b|\.m\b", re.I)
NOT_DATA = re.compile(r"doi\.org/10\.(1109|1016|1049|1007|1002|1080|35833|13334|3390)|creativecommons|orcid\.org|"
                      r"sciencedirect\.com/science/article|ieeexplore\.ieee\.org/(document|abstract)|elsevier\.com/locate|"
                      r"crossmark|w3\.org|mathjax", re.I)
AVAIL = re.compile(
    r"(available\s+(at|online|from|on|upon|in)|upon\s+(reasonable\s+)?request|on\s+request|supplementar\w*\s+(material|data|file|information)|"
    r"online\s+(appendix|supplement)|data\s+availability|can\s+be\s+(found|downloaded|obtained|accessed)|accessible\s+(at|from)|"
    r"repository|open[- ]source|publicly\s+available|(taken|adopted|obtained|derived|modified|borrowed)\s+from\s+\[|"
    r"(refer|referred)\s+to\s+\[|see\s+\[\d|given\s+in\s+\[|provided\s+in\s+\[|detailed\s+in\s+\[|presented\s+in\s+\[|"
    r"(data|parameters?)\s+(of|for)\s+(the\s+)?(test\s+)?(system|network|case)s?\s+(is|are)\s+(from|in|given)|"
    r"附录|补充材料|详见文献|数据来源|取自文献|参见文献)", re.I)
REF_HEAD = re.compile(r"^\s*#{1,4}\s*(references|reference|bibliography|参考文献|literature cited)\s*$", re.I | re.M)


def load(p, d=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return d


def split_refs(md: str):
    ms = list(REF_HEAD.finditer(md))
    if not ms:
        # MinerU sometimes drops the heading: fall back to the first run of [1] ... [2] ... lines near the end
        m = re.search(r"\n\s*\[1\]\s+\S.*\n(?:.*\n){0,6}?\s*\[2\]\s+\S", md[len(md) // 2:])
        if not m:
            return md, ""
        i = len(md) // 2 + m.start()
        return md[:i], md[i:]
    i = ms[-1].start()
    return md[:i], md[i:]


def ref_entries(refs: str):
    out = {}
    for m in re.finditer(r"(?m)^\s*(?:-\s*)?\[(\d{1,3})\]\s*(.+?)(?=^\s*(?:-\s*)?\[\d{1,3}\]|\Z)", refs, re.S):
        out[int(m.group(1))] = re.sub(r"\s+", " ", m.group(2)).strip()[:320]
    if not out:  # "1. Author..." style
        for m in re.finditer(r"(?m)^\s*(\d{1,3})\.\s+(.+?)(?=^\s*\d{1,3}\.\s|\Z)", refs, re.S):
            out[int(m.group(1))] = re.sub(r"\s+", " ", m.group(2)).strip()[:320]
    return out


def cited_nums(s: str):
    nums = set()
    for m in re.finditer(r"\[(\d{1,3}(?:\s*[-–,，]\s*\d{1,3})*)\]", s):
        for part in re.split(r"[,，]", m.group(1)):
            a = re.split(r"[-–]", part.strip())
            try:
                if len(a) == 2 and int(a[1]) - int(a[0]) < 15:
                    nums.update(range(int(a[0]), int(a[1]) + 1))
                else:
                    nums.add(int(a[0]))
            except ValueError:
                pass
    for m in re.finditer(r"(?:文献|ref\.?|reference)\s*\[?(\d{1,3})\]?", s, re.I):
        nums.add(int(m.group(1)))
    return nums


def clean_url(u: str):
    u = u.rstrip(".,;:）)]}>")
    if u.lower().startswith("www."):
        u = "http://" + u
    elif not u.lower().startswith("http"):
        u = "https://" + u
    return u


def sentences(text: str):
    text = re.sub(r"\$\$.*?\$\$", " ", text, flags=re.S)
    text = re.sub(r"<table.*?</table>", " ", text, flags=re.S | re.I)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        for s in re.split(r"(?<=[.!?。；;])\s+(?=[A-Z\[(一-鿿])", para):
            yield s


def extract_one(key, md, meta, st, summ):
    body, refs = split_refs(md)
    entries = ref_entries(refs)
    urls = []
    for u in URL.findall(body):
        u = clean_url(u)
        if not NOT_DATA.search(u):
            urls.append({"url": u, "where": "body"})
    for n, e in entries.items():
        for u in URL.findall(e):
            u = clean_url(u)
            if DATA_HOST.search(u) and not NOT_DATA.search(u):
                urls.append({"url": u, "where": f"ref[{n}]", "ref": e[:240]})
    seen, uniq = set(), []
    for x in urls:
        k = x["url"].lower().rstrip("/")
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    snips = []
    for s in sentences(body):
        if AVAIL.search(s) or URL.search(s):
            snips.append(s[:420])
        if len(snips) >= 18:
            break
    feas = ((summ or {}).get("paper") or {}).get("feasibility") or {}
    why = feas.get("why_zh") or ""
    nums = set()
    for s in snips:
        nums |= cited_nums(s)
    nums |= cited_nums(why)
    cited = {str(n): entries[n] for n in sorted(nums) if n in entries}
    return {"key": key, "title": meta.get("title"), "label": meta.get("label"), "year": meta.get("year"),
            "doi": meta.get("doi"), "cites": meta.get("cites"), "state": (st or {}).get("state"),
            "stage": (st or {}).get("stage"), "verdict": ((st or {}).get("best") or {}).get("verdict"),
            "feasibility": {"score": feas.get("score"), "data": feas.get("data"), "why_zh": why[:600]},
            "urls": uniq[:40], "snippets": snips, "cited_refs": cited, "n_refs": len(entries)}


def cmd_extract(argv):
    root = Path(argv[0])
    out = argv[argv.index("--out") + 1]
    extra = {}
    if "--extra-md" in argv:
        i = argv.index("--extra-md") + 1
        while i < len(argv) and not argv[i].startswith("--"):
            k, p = argv[i].split("=", 1)
            extra[k] = Path(p)
            i += 1
    rows, done = [], set()
    for d in sorted((root / "papers").iterdir()):
        mdp = d / "src" / "paper.md"
        if not mdp.exists() or (load(d / "src" / "meta.json", {}) or {}).get("dry"):
            continue
        rows.append(extract_one(d.name, mdp.read_text(errors="ignore"), load(d / "src" / "meta.json", {}) or {},
                                load(d / "status.json", {}), load(d / "summary.json", {})))
        done.add(d.name)
    cites = {}
    if "--cites" in argv:
        for f in argv[argv.index("--cites") + 1].split(","):
            for x in load(f, []) or []:
                a = x.get("authors") or []
                cites[x["key"]] = dict(x, label=(a[0].split()[-1] + (" et al." if len(a) > 1 else "") + f" {x.get('year', '')}") if a else x["key"])
    for k, p in extra.items():
        if k not in done and p.exists():
            rows.append(extract_one(k, p.read_text(errors="ignore"), cites.get(k, {"title": k}), {"state": "queued"}, {}))
    Path(out).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    n_url = sum(1 for r in rows if r["urls"])
    print(f"{len(rows)} papers; {n_url} with URLs; {sum(len(r['urls']) for r in rows)} URLs; "
          f"{sum(1 for r in rows if r['snippets'])} with availability sentences")


def head(url, timeout=12):
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0 (link check)"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, url
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}", url


KIND_ZH = {"repository": "数据/代码仓库", "publisher_supplement": "出版社补充材料", "cited_source": "引用文献中的数据",
           "on_request": "向作者索取", "standard_case": "标准算例（公开）", "tool": "软件/工具主页", "other": "其他"}


def cmd_build(argv):
    root = Path(argv[0])
    cand = {r["key"]: r for r in load(argv[argv.index("--candidates") + 1], [])}
    judged = {}
    if "--judged" in argv:
        for r in load(argv[argv.index("--judged") + 1], []) or []:
            if r and r.get("key"):
                judged[r["key"]] = r
    out = Path(argv[argv.index("--out") + 1])
    mdp = argv[argv.index("--md") + 1] if "--md" in argv else None
    check = "--check" in argv
    reg = []
    for k, c in cand.items():
        j = judged.get(k)
        leads = []
        if j:
            for x in j.get("leads") or []:
                leads.append({kk: x.get(kk) for kk in ("kind", "url", "ref", "what_zh", "needed_zh", "confidence")})
        else:  # regex only
            for u in c["urls"]:
                if DATA_HOST.search(u["url"]):
                    leads.append({"kind": "other", "url": u["url"], "ref": u.get("ref"), "what_zh": "", "needed_zh": "", "confidence": "low"})
        if not leads:
            continue
        reg.append({"key": k, "label": c.get("label"), "title": c.get("title"), "year": c.get("year"), "doi": c.get("doi"),
                    "cites": c.get("cites"), "state": c.get("state"), "verdict": c.get("verdict"),
                    "would_unblock": bool(j and j.get("would_unblock")), "summary_zh": (j or {}).get("summary_zh", ""),
                    "leads": leads, "judged": bool(j)})
    for r in reg:  # agent-judged URLs sometimes lack the scheme (github.com/...)
        for x in r["leads"]:
            if x.get("url"):
                x["url"] = clean_url(x["url"])
    if check:  # one HEAD request per distinct URL (no body is downloaded), 16 at a time
        from concurrent.futures import ThreadPoolExecutor
        urls = sorted({x["url"] for r in reg for x in r["leads"] if x.get("url")})
        with ThreadPoolExecutor(16) as ex:
            cache = dict(zip(urls, ex.map(head, urls)))
        for r in reg:
            for x in r["leads"]:
                if x.get("url"):
                    x["http"], x["final_url"] = cache[x["url"]]
    reg.sort(key=lambda r: (not r["would_unblock"], r["state"] != "skipped", -(r.get("cites") or 0)))
    out.write_text(json.dumps({"built": __import__("time").strftime("%Y-%m-%d %H:%M"), "papers": reg}, ensure_ascii=False, indent=1))
    if mdp:
        lines = [f"# 补充数据线索（{len(reg)} 篇）", "",
                 "按“补齐后可解除暂缓”优先、再按引用排序。链接未下载；下载前需逐项确认。", "",
                 "| 论文 | 年 | 引用 | 状态 | 类型 | 链接 / 来源 | 内容 | 用途 |", "|---|---|---|---|---|---|---|---|"]
        for r in reg:
            for i, x in enumerate(r["leads"]):
                src = x.get("url") or (x.get("ref") or "")[:120]
                if x.get("http") is not None:
                    src += f" ({x['http']})"
                lines.append("| " + " | ".join(str(v).replace("|", "/").replace("\n", " ") for v in (
                    (r.get("label") or r["key"]) if i == 0 else "", r.get("year") or "" if i == 0 else "",
                    r.get("cites") if i == 0 and r.get("cites") is not None else "",
                    ({"skipped": "暂缓"}.get(r.get("state"), r.get("verdict") or r.get("state") or "") + ("·可解除" if r["would_unblock"] else "")) if i == 0 else "",
                    KIND_ZH.get(x.get("kind"), x.get("kind") or ""), src, x.get("what_zh") or "", x.get("needed_zh") or "")) + " |")
        Path(mdp).write_text("\n".join(lines) + "\n")
    print(f"{len(reg)} papers with leads; {sum(len(r['leads']) for r in reg)} leads; {sum(r['would_unblock'] for r in reg)} would unblock")


if __name__ == "__main__":
    {"extract": cmd_extract, "build": cmd_build}[sys.argv[1]](sys.argv[2:])
