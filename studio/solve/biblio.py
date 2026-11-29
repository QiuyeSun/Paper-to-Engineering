"""Bibliographic records for the papers the agents ask the user to supply.

Every request shown to the user carries authors, title, venue, year, DOI / link and a standard citation file, so the
user can fetch the PDF (or import the entry into Zotero / EndNote) directly.  Fields come from the request itself,
then the method library (literature / WoS pool / reproduced methods), then Crossref (DOI lookup, metadata only).

    enrich(items, library_dir) -> items with authors / venue / year / url / doi filled where possible
    write(items, out_dir, stem) -> writes <stem>.bib and <stem>.ris, returns their names
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

FIELDS = ("authors", "title", "venue", "year", "doi", "url", "volume", "issue", "pages", "type")
_LIB_CACHE: dict = {}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())[:80]


def _library(lib: Path):
    if str(lib) in _LIB_CACHE:
        return _LIB_CACHE[str(lib)]
    by_doi, by_title, by_key = {}, {}, {}
    for name in ("methods.jsonl", "literature.jsonl", "wos_pool.jsonl"):
        p = lib / name
        if not p.is_file():
            continue
        for line in p.open(encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("doi"):
                by_doi.setdefault(r["doi"].lower(), r)
            if r.get("title"):
                by_title.setdefault(_norm(r["title"]), r)
            if r.get("key"):
                by_key.setdefault(r["key"], r)
    _LIB_CACHE[str(lib)] = (by_doi, by_title, by_key)
    return _LIB_CACHE[str(lib)]


def _crossref(doi: str, timeout=12):
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ai4r-studio/1.0"}), timeout=timeout) as r:
            m = json.load(r).get("message") or {}
    except Exception:  # noqa: BLE001 -- metadata is best effort
        return {}
    auth = [" ".join(x for x in (a.get("given"), a.get("family")) if x) for a in m.get("author") or []]
    year = ((m.get("issued") or {}).get("date-parts") or [[None]])[0][0]
    return {"authors": [a for a in auth if a], "title": (m.get("title") or [""])[0], "venue": (m.get("container-title") or [""])[0],
            "year": year, "volume": m.get("volume"), "issue": m.get("issue"), "pages": m.get("page"),
            "type": "inproceedings" if m.get("type") == "proceedings-article" else "article"}


def _authors(a):
    if isinstance(a, str):
        a = [x.strip() for x in re.split(r";| and ", a) if x.strip()]
    out = []
    for x in a or []:
        x = str(x).strip()
        if "," in x:  # "Family, Given" (WoS) -> "Given Family"
            fam, _, giv = x.partition(",")
            x = f"{giv.strip()} {fam.strip()}".strip()
        out.append(x)
    return out


def enrich(items, library_dir, online=True):
    by_doi, by_title, by_key = _library(Path(library_dir))
    out = []
    for it in items:
        r = dict(it)
        doi = (r.get("doi") or "").strip()
        key = (r.get("key") or "").replace("doi:", "")
        if not doi and key.startswith("10."):
            doi = key
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.I)
        lib = by_doi.get(doi.lower()) if doi else None
        lib = lib or by_key.get(key) or by_title.get(_norm(r.get("title")))
        for f in ("authors", "title", "venue", "year", "doi"):
            if lib and not r.get(f) and lib.get(f):
                r[f] = lib[f]
        doi = doi or (r.get("doi") or "")
        if online and doi and not (r.get("authors") and r.get("venue") and r.get("year")):
            cr = _crossref(doi)
            for f, v in cr.items():
                if v and not r.get(f):
                    r[f] = v
        if lib and not r.get("type") and lib.get("type"):
            r["type"] = lib["type"]
        t, v = str(r.get("type") or "").lower(), str(r.get("venue") or "").lower()
        r["type"] = "inproceedings" if ("proceed" in t or "conf" in t or (not t and re.search(r"conference|proceedings|symposium|powertech|osmses", v))) else "article"
        for f in ("title", "venue"):  # Crossref / agents sometimes hand over HTML entities ("&amp;")
            if isinstance(r.get(f), str):
                r[f] = html.unescape(r[f])
        r["authors"] = _authors(r.get("authors"))
        r["doi"] = doi or None
        r["year"] = str(r["year"]) if r.get("year") else None
        r["url"] = r.get("url") or (f"https://doi.org/{doi}" if doi else None)
        out.append(r)
    return out


def _bibkey(r, used):
    fam = re.sub(r"[^A-Za-z]", "", (r["authors"][0].split()[-1] if r.get("authors") else "Anon")) or "Anon"
    word = next((w for w in re.findall(r"[A-Za-z]{4,}", r.get("title") or "") if w.lower() not in
                 {"with", "from", "based", "using", "method", "approach", "analysis", "novel", "study"}), "paper")
    k = f"{fam}{r.get('year') or ''}{word.capitalize()}"
    base, i = k, 1
    while k in used:
        i += 1
        k = f"{base}{chr(96 + i)}"
    used.add(k)
    return k


def _esc(s):
    return str(s).replace("{", "").replace("}", "")


def bibtex(items):
    used, out = set(), []
    for r in items:
        typ = r.get("type") if r.get("type") in ("article", "inproceedings") else "article"
        f = [("author", " and ".join(r.get("authors") or [])), ("title", "{" + _esc(r.get("title") or "") + "}"),
             ("booktitle" if typ == "inproceedings" else "journal", r.get("venue")), ("year", r.get("year")),
             ("volume", r.get("volume")), ("number", r.get("issue")), ("pages", r.get("pages")), ("doi", r.get("doi")), ("url", r.get("url")),
             ("note", f"Open-access copy: {r['oa_pdf']}" if r.get("oa_pdf") and r.get("oa_pdf") != r.get("url") else None)]
        body = ",\n".join(f"  {k} = {{{v if k == 'title' else _esc(v)}}}" for k, v in f if v)
        out.append(f"@{typ}{{{_bibkey(r, used)},\n{body}\n}}")
    return "\n\n".join(out) + "\n"


def ris(items):
    out = []
    for r in items:
        lines = ["TY  - " + ("CONF" if r.get("type") == "inproceedings" else "JOUR")]
        lines += [f"AU  - {a}" for a in r.get("authors") or []]
        for tag, k in (("TI", "title"), ("T2", "venue"), ("PY", "year"), ("VL", "volume"), ("IS", "issue"), ("DO", "doi"), ("UR", "url"), ("L1", "oa_pdf")):
            if r.get(k):
                lines.append(f"{tag}  - {r[k]}")
        if r.get("pages"):
            sp, _, ep = str(r["pages"]).partition("-")
            lines.append(f"SP  - {sp}")
            if ep:
                lines.append(f"EP  - {ep}")
        lines.append("ER  - ")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def write(items, out_dir, stem="requested"):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{stem}.bib").write_text(bibtex(items), encoding="utf-8")
    (out_dir / f"{stem}.ris").write_text(ris(items), encoding="utf-8")
    return [f"{stem}.bib", f"{stem}.ris"]


def cite_line(r):
    """One-line human citation: A. Author, B. Author, et al. Title. Venue, Year. DOI."""
    au = r.get("authors") or []
    a = ", ".join(au[:3]) + (" et al." if len(au) > 3 else "")
    return ". ".join(x for x in (a, r.get("title"), ", ".join(str(x) for x in (r.get("venue"), r.get("year")) if x),
                                 f"DOI {r['doi']}" if r.get("doi") else r.get("url")) if x)
