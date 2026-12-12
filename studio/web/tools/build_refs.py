#!/usr/bin/env python3
"""Standard references (GB/T 7714-2015) of the displayed papers -> curation_v2/refs.json.

    python3 studio/web/tools/build_refs.py --batch-root batch_runs --site http://localhost:8780 [--refresh]

Volume, issue, pages and the given names come from Crossref by DOI (cached in curation_v2/crossref_cache.json); a paper
without a DOI or not found there is written from its own record and listed at the end for a manual check.
"""
import argparse
import html
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

ZH = re.compile(r"[一-鿿]")


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "reference-builder/1.0"}), timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def clean(t):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(t or ""))).strip().replace("\u2010", "-").replace("\u2011", "-")


def author(a):
    """GB/T 7714: family name in capitals, given names as initials without dots."""
    fam, giv = clean(a.get("family") or a.get("name")), clean(a.get("given"))
    if ZH.search(fam):
        return fam + giv
    if fam.isupper() or fam.islower():
        fam = fam.title()
    ini = " ".join(w[0].upper() for w in re.split(r"[\s.\-‐‑]+", giv) if w)
    return (fam.upper() + " " + ini).strip()


def split_name(n):
    n = clean(n)
    if ZH.search(n):
        return {"family": n}
    if "," in n:
        f, g = n.split(",", 1)
        return {"family": f, "given": g}
    p = n.split()
    return {"family": p[-1], "given": " ".join(p[:-1])} if p else {"family": ""}


def gbt(m, x):
    title = clean((x.get("title") or [None])[0]) or clean(m.get("title"))
    au = x.get("author") or [split_name(a) for a in m.get("authors") or []]
    names = [author(a) for a in au if a.get("family") or a.get("name")]
    zh = bool(ZH.search(title))
    who = ", ".join(names[:3]) + ((", 等" if zh else ", et al") if len(names) > 3 else "")
    venue = clean((x.get("container-title") or [None])[0]) or clean(m.get("venue"))
    kind = {"proceedings-article": "C", "book-chapter": "M", "posted-content": "J/OL", "dissertation": "D"}.get(x.get("type"), "J")
    d = ((x.get("published-print") or x.get("published") or x.get("issued") or {}).get("date-parts") or [[None]])[0][0] or m.get("year")
    vol, iss, pg = x.get("volume"), x.get("issue"), x.get("page") or x.get("article-number")
    s = f"{who}. {title}[{kind}]" + ("//" if kind in ("C", "M") else ". ") + (venue or "")
    s += f", {d}" if d else ""
    if vol:
        s += f", {vol}" + (f"({iss})" if iss else "")
    elif iss:
        s += f"({iss})"
    if pg:
        s += f": {pg}"
    s = s.rstrip(".") + "."
    return s + (f" DOI: {m['doi']}." if m.get("doi") else ""), bool(vol and pg) or kind != "J"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch-root", required=True)
    ap.add_argument("--site", default="http://localhost:8780")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    cur = Path(a.batch_root) / "curation_v2"
    cf, of = cur / "crossref_cache.json", cur / "refs.json"
    cache = json.loads(cf.read_text()) if cf.is_file() and not a.refresh else {}
    out, check = {}, []
    for c in get(a.site + "/api/v2/papers"):
        if not c.get("show"):
            continue
        k, m = c["key"], c.get("meta") or {}
        doi = (m.get("doi") or "").strip()
        if doi and doi not in cache:
            try:
                r = get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe=""))["message"]
                cache[doi] = {f: r.get(f) for f in ("title", "author", "container-title", "type", "published-print", "published", "issued", "volume", "issue", "page", "article-number")}
            except Exception as e:  # noqa: BLE001
                print(f"{k}: {doi}: {type(e).__name__} {e}")
            time.sleep(0.15)
        text, full = gbt(m, cache.get(doi) or {})
        out[k] = {"gbt": text}
        if not full:
            check.append(f"{k}: {text}")
    cf.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    of.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(out)} references; {len(check)} without volume or pages:")
    print("\n".join(check))


if __name__ == "__main__":
    main()
