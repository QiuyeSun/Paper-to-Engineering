"""Deterministic retrieval bundle for the holes of a ledger draft (R4; trusted side, offline, no AI).

    build_bundle(paper_id, needs, out_dir, pack=None, sources=None) -> index (also written to out_dir/bundle/index.json)
    direct_fills(index) -> [{key, value, unit, snapshot_id, path, sha256, locator}]   (for ledger.apply_open_repo)
    load_sources(path=None) -> sources.yaml (checked);  registered_source(source_id) -> entry
    Pack(root) -> the literature pack (manifest.json, papers/<id>/mineru4|mineru/content_list.json), read-only

Search order (S9 missing-params policy), one bundle file per source, every passage verbatim with its page:
  1 same paper     other sections and appendices of the paper itself (a hit is also an S8b recall miss)
  2 cited          literature-pack papers the paper cites, matched by DOI or title against manifest.json; a hole
                   whose where_to_find names "Ref. [n]" searches that reference first
  3 other          other ies_* / tool papers of the pack, flagged weak
  4 open sources   registered sources of inputs/sources.yaml that serve this paper: structured items by exact
                   canonical key (direct fills with open_repo provenance); for a curated benchmark only the items
                   the curators found in the text, a table or an equation (figure readings close only through a
                   figure sheet, curator inferences only as tier 5)
  5 inferred       S6-registered inferred constants with their evidence class (candidates for assumptions only)
Holes that no tier answers and whose where_to_find names a document outside the pack (a thesis, author data, a
reference not in the pack) become source requests for the user's decision (result/source_requests.json).

Guards: a source under an excluded path (cases/benchmarks/zhu2021_pcmp) is refused (EXCLUDED_SOURCE); a structured
payload holding a result table or a solved/expected block (res_*, result*, expected, solved ...) is never staged
(RESULT_TABLE); a registered source whose sha256 differs from sources.yaml is refused (SOURCE_SHA).  Output is
byte-identical on rerun (sorted, no timestamps).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Mapping, Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SOURCES_FILE = HERE / "sources.yaml"
PACK_DEFAULT = Path(os.environ.get("AI4R_LITERATURE_PACK") or (REPO.parent / "literature_pack"))
BUNDLE_SCHEMA = "ai4r-s9-bundle/1"
TIERS = {1: "same paper", 2: "cited pack paper", 3: "other pack paper (weak)", 4: "registered open source",
         5: "S6 inferred constant"}
MAX_PASSAGES = 6
_FORBIDDEN_RX = re.compile(r"^(?:res_|result|reported|gate|benchmark|solved|solution|expected|sealed)")
_STOP = {"the", "of", "a", "an", "and", "in", "on", "for", "to", "with", "by", "at", "from", "as", "is", "its",
         "via", "using", "based", "new", "into", "under"}

# search phrases per canonical field (a field without an entry is searched by its own words)
FIELD_TERMS = {
    "ambient_temperature": ["ambient temperature", "outdoor temperature", "ground temperature", "T_a", "T_{a}"],
    "density": ["density", "\\rho"],
    "kinematic_viscosity": ["kinematic viscosity", "viscosity", "\\nu"],
    "gravity": ["gravitational", "gravity"],
    "friction_model": ["friction factor", "friction coefficient", "Colebrook", "Darcy", "roughness"],
    "slack_pressure_head": ["pressure head", "slack pressure", "differential pressure"],
    "pump_efficiency": ["pump efficiency", "pump"],
    "pump_pressure_head": ["pump head", "pressure head", "pump"],
    "pump_electric_power_model": ["pump power", "pumping power", "circulation pump"],
    "line_b_per_length": ["susceptance", "capacitance", "charging", "shunt"],
    "tap_ratio": ["tap", "off-nominal", "turns ratio"],
    "initial_guess": ["initial value", "initial guess", "initial condition", "flat start", "starting value"],
    "max_iterations": ["maximum number of iterations", "iteration limit", "maximum iterations"],
    "tolerance": ["tolerance", "convergence criterion", "stopping criterion"],
    "heat_load": ["heat load", "heat demand"],
    "length": ["length"],
    "bus_inventory": ["busbar", "bus"],
    "line_topology": ["busbar", "cable", "line"],
    "line_lengths": ["cable length", "line length", "length"],
    "nodal_heat_loads": ["heat load", "heat demand", "load"],
    "source_node_assignment": ["source", "node"],
    "feeder_transformer_parameters": ["transformer"],
}


class BundleError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha_file(p) -> str:
    return _sha_bytes(Path(p).read_bytes())


def _norm(s: str) -> str:
    try:
        from paperflow.read.validate import norm
        return norm(s)
    except ImportError:                                    # pragma: no cover
        return re.sub(r"\s+", " ", str(s)).strip().casefold()


def _tokens(s: str) -> list:
    out = []
    for w in re.split(r"[^0-9a-z]+", _norm(s)):
        if not w or w in _STOP:
            continue
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


# ============================================================================================ sources.yaml
def load_sources(path=None) -> dict:
    import yaml
    p = Path(path) if path is not None else SOURCES_FILE
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(d, Mapping) or d.get("schema") != "ai4r-s9-sources/1":
        raise BundleError("SOURCES", f"{p}: not an ai4r-s9-sources/1 file")
    excl = [str(x).rstrip("/") for x in d.get("excluded_paths") or []]
    ids = set()
    for s in d.get("sources") or []:
        sid = s.get("source_id")
        if not sid or sid in ids:
            raise BundleError("SOURCES", f"source id {sid!r} missing or listed twice")
        ids.add(sid)
        for k in ("kind", "status", "papers", "licence"):
            if k not in s:
                raise BundleError("SOURCES", f"{sid}: no {k}")
        if s["status"] not in ("registered", "pending_user_ok", "report_only"):
            raise BundleError("SOURCES", f"{sid}: status {s['status']!r}")
        path_ = str(s.get("path") or "")
        if any(path_ == e or path_.startswith(e + "/") for e in excl):
            raise BundleError("EXCLUDED_SOURCE", f"{sid}: {path_} is under an excluded path (sealed)")
        sha = s.get("sha256")
        if s["status"] == "registered" and s["kind"] != "open_repo_dir" and not s.get("files"):
            if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
                raise BundleError("SOURCES", f"{sid}: a registered source pins its sha256")
    d["excluded_paths"] = excl
    return d


def registered_source(source_id: str, sources: Optional[Mapping] = None) -> dict:
    d = sources or load_sources()
    for s in d["sources"]:
        if s["source_id"] == source_id:
            return dict(s)
    raise BundleError("UNKNOWN_SOURCE", f"{source_id!r} is not in inputs/sources.yaml")


def verify_registered(src: Mapping, repo: Path = REPO) -> str:
    """sha256 of a registered single-file source, checked against sources.yaml (SOURCE_SHA otherwise)."""
    if src.get("status") != "registered":
        raise BundleError("SOURCE_STATUS", f"{src['source_id']}: status {src.get('status')} (not usable)")
    p = repo / src["path"]
    sha = _sha_file(p)
    if sha != src.get("sha256"):
        raise BundleError("SOURCE_SHA", f"{src['source_id']}: {src['path']} sha256 {sha[:12]} differs from sources.yaml")
    return sha


def assert_stageable(payload, what: str) -> None:
    """Refuse a structured payload that holds a result table or a solved / expected block."""
    bad = []

    def walk(x, path):
        if isinstance(x, Mapping):
            for k, v in x.items():
                if _FORBIDDEN_RX.match(str(k)):
                    bad.append(f"{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(x, (list, tuple)):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")

    walk(payload, "$")
    if bad:
        raise BundleError("RESULT_TABLE", f"{what}: result/solved tables are never staged: {bad[:5]}")


# ============================================================================================ literature pack
class Pack:
    """Read-only view of the literature pack."""

    def __init__(self, root=None):
        self.root = Path(root) if root is not None else PACK_DEFAULT
        mf = self.root / "manifest.json"
        if not mf.is_file():
            raise BundleError("PACK", f"no manifest.json in {self.root}")
        self.manifest_sha256 = _sha_file(mf)
        self.manifest = json.loads(mf.read_text(encoding="utf-8"))
        self.papers = {p["short_id"]: p for p in self.manifest.get("papers") or []}
        self._blocks: dict = {}

    def content_list(self, short_id: str) -> Optional[Path]:
        for sub in ("mineru4", "mineru"):
            p = self.root / "papers" / short_id / sub / "content_list.json"
            if p.is_file():
                return p
        return None

    def blocks(self, short_id: str) -> list:
        """[(page, index, text)] of a pack paper: each content block rendered exactly as pages.md renders it."""
        if short_id not in self._blocks:
            from paperflow.read.mineru import render_pages
            p = self.content_list(short_id)
            out = []
            if p is not None:
                for i, b in enumerate(json.loads(p.read_text(encoding="utf-8"))):
                    if b.get("type") == "page_number":
                        continue
                    txt = render_pages([b]).split("\n")
                    body = "\n".join(txt[4:]).strip() if len(txt) > 4 else ""
                    if body:
                        out.append((int(b.get("page_idx", 0)) + 1, i, body))
            self._blocks[short_id] = out
        return self._blocks[short_id]

    def origin(self, short_id: str) -> dict:
        p = self.content_list(short_id)
        return {"pack_paper": short_id, "path": p.relative_to(self.root).as_posix() if p else None,
                "sha256": _sha_file(p) if p else None, "manifest_sha256": self.manifest_sha256}

    def references(self, short_id: str) -> dict:
        """{n: reference text} from the paper's reference list ('[n] ...' or 'n. ...' items)."""
        p = self.content_list(short_id)
        out = {}
        if p is None:
            return out
        for b in json.loads(p.read_text(encoding="utf-8")):
            items = b.get("list_items") if b.get("sub_type") == "ref_text" or b.get("type") == "ref_text" else None
            if b.get("type") == "ref_text" and not items:
                items = [b.get("text", "")]
            for it in items or []:
                m = re.match(r"\s*(?:\[(\d+)\]|(\d+)\.)\s*(.*)", str(it), flags=re.S)
                if m:
                    out[int(m.group(1) or m.group(2))] = m.group(3).strip()
        return out

    def cited(self, short_id: str) -> dict:
        """{reference number: pack short_id} of the paper's references found in the pack (DOI or title tokens)."""
        refs = self.references(short_id)
        out = {}
        for n, txt in sorted(refs.items()):
            low = txt.lower()
            toks = set(_tokens(txt))
            for sid, meta in sorted(self.papers.items()):
                if sid == short_id:
                    continue
                doi = str(meta.get("doi") or "").lower()
                tt = _tokens(meta.get("title") or "")
                if (doi and doi in low) or (len(tt) >= 3 and set(tt) <= toks):
                    out[n] = sid
                    break
        return out


# ============================================================================================ matching
def terms_of(key: str) -> list:
    """Search phrases of a canonical key: its field's FIELD_TERMS (or the field's words) and, for an element key,
    the element named with its id ('node 31')."""
    m = re.match(r"^(?:(electric|gas|heat|cold)\.)?(?:([a-z_]+)\[([^\]]+)\]\.)?(?:coupling\[([^\]]+)\]\.)?"
                 r"(?:operating_point\[[^\]]+\]\.)?(?:solver\.)?([a-z0-9_]+)$", key)
    field = m.group(5) if m else key.rsplit(".", 1)[-1]
    out = list(FIELD_TERMS.get(field, [field.replace("_", " ")]))
    if m and m.group(2) and m.group(3) and not m.group(3).startswith("#"):
        out.append(f"{m.group(2)} {m.group(3)}")
    if key.startswith("coupling["):
        cid = re.match(r"coupling\[([^\]]+)\]", key).group(1)
        mm = re.match(r"([a-z]+)(\d+)$", cid)
        if mm:
            out.append(f"{mm.group(1)} {mm.group(2)}")
    return out


def _hits(blocks: Sequence, terms: Sequence, limit: int) -> list:
    nterms = [(t, _norm(t)) for t in terms if _norm(t)]
    scored = []
    for page, idx, text in blocks:
        nt = _norm(text)
        found = sorted({t for t, n in nterms if re.search(r"(?<![0-9a-z])" + re.escape(n) + r"(?![0-9a-z])", nt)})
        if found:
            scored.append((-len(found), page, idx, text, found))
    scored.sort(key=lambda r: (r[0], r[1], r[2]))
    return scored[:limit]


def _ref_numbers(where: Optional[str]) -> list:
    return [int(x) for x in re.findall(r"\[(\d+)\]", where or "")]


# ============================================================================================ bundle
def _safe(sid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", sid)


def build_bundle(paper_id: str, needs: Sequence[Mapping], out_dir, *, pack: Optional[Pack] = None,
                 sources: Optional[Mapping] = None, repo: Path = REPO, max_passages: int = MAX_PASSAGES,
                 policy_path: Optional[Path] = None) -> dict:
    """Write out_dir/bundle/<n>_<source>.md (passages with '<!-- page N -->' markers, first line 'source_id: <id>'),
    out_dir/bundle/index.json and out_dir/needs.json; returns the index."""
    pack = pack if pack is not None else Pack()
    src_cfg = sources if sources is not None else load_sources()
    out = Path(out_dir)
    bdir = out / "bundle"
    bdir.mkdir(parents=True, exist_ok=True)
    needs = [dict(n) for n in needs if not n.get("figure_only")]
    passages: dict = {}                     # source_id -> {(page, idx): text}
    meta: dict = {}                         # source_id -> {tier, kind, weak, origin, title}
    hits: dict = {n["need_id"]: [] for n in needs}
    direct, requests, recall = [], [], []

    def add(sid, tier, kind, weak, origin, title, need_id, rows):
        meta.setdefault(sid, {"source_id": sid, "tier": tier, "kind": kind, "weak": weak, "origin": origin,
                              "title": title})
        store = passages.setdefault(sid, {})
        pages = []
        for r in rows:
            store[(r[1], r[2])] = r[3]
            pages.append(r[1])
        hits[need_id].append({"source_id": sid, "tier": tier, "pages": sorted(set(pages)), "weak": weak})

    # ---- tiers 1-3: the literature pack
    cited = pack.cited(paper_id) if paper_id in pack.papers else {}
    others = sorted(sid for sid, m in pack.papers.items() if sid != paper_id and sid not in cited.values()
                    and (str(m.get("kind") or "").startswith("ies_") or m.get("kind") == "tool"))
    for n in needs:
        terms = terms_of(n["key"])
        if paper_id in pack.papers:
            rows = _hits(pack.blocks(paper_id), terms, max_passages)
            if rows:
                add(f"pack:{paper_id}", 1, "same_paper", False, pack.origin(paper_id),
                    pack.papers[paper_id].get("title"), n["need_id"], rows)
                recall.append({"need_id": n["need_id"], "key": n["key"], "pages": sorted({r[1] for r in rows})})
        refs = _ref_numbers(n.get("where_to_find"))
        order = [cited[r] for r in refs if r in cited] + [s for _, s in sorted(cited.items())
                                                          if s not in [cited.get(r) for r in refs]]
        for sid in dict.fromkeys(order):
            rows = _hits(pack.blocks(sid), terms, max_passages)
            if rows:
                add(f"pack:{sid}", 2, "cited", False, pack.origin(sid), pack.papers[sid].get("title"),
                    n["need_id"], rows)
        for sid in others:
            rows = _hits(pack.blocks(sid), terms, max(1, max_passages // 2))
            if rows:
                add(f"pack:{sid}", 3, "other", True, pack.origin(sid), pack.papers[sid].get("title"),
                    n["need_id"], rows)

    # ---- tier 4: registered open sources serving this paper
    want = {n["key"]: n for n in needs}
    for s in src_cfg["sources"]:
        if paper_id not in (s.get("papers") or []) or s["kind"] != "open_repo":
            continue
        if s["status"] != "registered":
            if want:
                requests.append({"source_id": s["source_id"], "kind": "registered_source_not_available",
                                 "status": s["status"], "why": f"declared ({s['status']}): copy only after the "
                                                               "user's OK", "keys": []})
            continue
        sha = verify_registered(s, repo)
        items = _open_items(s, repo)
        assert_stageable(items, s["source_id"])
        rows = []
        for key, it in sorted(items.items()):
            if key not in want:
                continue
            loc = f"{it['locator']}"[:200]
            rows.append((1, len(rows), f"{key} = {json.dumps(it['value'], ensure_ascii=False)} {it.get('unit') or ''}"
                                       f"  [{loc}]".rstrip()))
            direct.append({"key": key, "value": it["value"], "unit": it.get("unit"), "snapshot_id": s["source_id"],
                           "path": s["path"], "sha256": sha, "locator": loc})
            hits[want[key]["need_id"]].append({"source_id": s["source_id"], "tier": 4, "pages": [1], "weak": False})
        if rows:
            meta[s["source_id"]] = {"source_id": s["source_id"], "tier": 4, "kind": "open_repo", "weak": False,
                                    "origin": {"path": s["path"], "sha256": sha}, "title": s.get("use")}
            passages[s["source_id"]] = {(p, i): t for p, i, t in rows}

    # ---- tier 5: S6 inferred constants
    for s in src_cfg["sources"]:
        if s["kind"] != "inferred_constants" or paper_id not in (s.get("papers") or []) or s["status"] != "registered":
            continue
        sha = verify_registered(s, repo)
        import yaml
        pol = yaml.safe_load((repo / s["path"]).read_text(encoding="utf-8"))
        rows = []
        for c in pol.get("cases") or []:
            if c.get("case_id") not in (s.get("case_map") or {}).get(paper_id, []):
                continue
            if any(str(c.get("file") or "").startswith(e) for e in src_cfg["excluded_paths"]):
                raise BundleError("EXCLUDED_SOURCE", f"{c.get('case_id')}: excluded path")
            for ic in c.get("inferred_constants") or []:
                km = (s.get("keys") or {}).get(ic.get("name"))
                if not km or km["key"] not in want:
                    continue
                rows.append((1, len(rows), f"{km['key']} = {ic.get('value')} {km.get('unit') or ''}  [S6 {c['case_id']} "
                                           f"inferred_constants {ic.get('name')}: {ic.get('evidence')}]"))
                hits[want[km["key"]]["need_id"]].append({"source_id": s["source_id"], "tier": 5, "pages": [1],
                                                         "weak": False})
        if rows:
            meta[s["source_id"]] = {"source_id": s["source_id"], "tier": 5, "kind": "inferred_constants",
                                    "weak": False, "origin": {"path": s["path"], "sha256": sha},
                                    "title": "S6-registered inferred constants (assumption candidates only)"}
            passages[s["source_id"]] = {(p, i): t for p, i, t in rows}

    # ---- source requests: unanswered holes that name a document outside the pack
    for n in needs:
        tiers = {h["tier"] for h in hits[n["need_id"]]}
        w = n.get("where_to_find") or ""
        outside = [k for k in ("thesis", "author", "reference", "dataset", "report") if k in w.lower()] or \
            [f"Ref. [{r}]" for r in _ref_numbers(w) if r not in cited]
        if outside and not (tiers & {1, 2, 4}):
            refs = pack.references(paper_id) if paper_id in pack.papers else {}
            requests.append({"need_id": n["need_id"], "key": n["key"], "kind": "document_outside_pack",
                             "where_to_find": w, "cited": {str(r): refs.get(r, "")[:300] for r in _ref_numbers(w)}})

    # ---- write (deterministic)
    files = []
    for k, sid in enumerate(sorted(meta, key=lambda s: (meta[s]["tier"], s)), start=1):
        m = meta[sid]
        name = f"{k:02d}_{_safe(sid)}.md"
        lines = [f"source_id: {sid}", f"tier: {m['tier']} ({TIERS[m['tier']]})", f"weak: {str(m['weak']).lower()}",
                 f"title: {m.get('title') or ''}", ""]
        page = None
        for (p, i), text in sorted(passages[sid].items()):
            if p != page:
                lines += [f"<!-- page {p} -->", ""]
                page = p
            lines += [text, ""]
        data = ("\n".join(lines).rstrip() + "\n").encode("utf-8")
        (bdir / name).write_bytes(data)
        files.append(dict(m, file=f"bundle/{name}", file_sha256=_sha_bytes(data),
                          n_passages=len(passages[sid])))
    index = {"schema": BUNDLE_SCHEMA, "paper_id": paper_id,
             "search_order": [f"{t} {TIERS[t]}" for t in sorted(TIERS)],
             "sources": files,
             "needs": [{"need_id": n["need_id"], "key": n["key"], "class": n.get("class"), "unit": n.get("unit"),
                        "hits": sorted(hits[n["need_id"]], key=lambda h: (h["tier"], h["source_id"]))}
                       for n in needs],
             "direct_fills": sorted(direct, key=lambda d: d["key"]),
             "source_requests": requests,
             "recall_misses": recall,
             "excluded_paths": src_cfg["excluded_paths"]}
    (bdir / "index.json").write_text(json.dumps(index, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    (out / "needs.json").write_text(json.dumps(
        [{"need_id": n["need_id"], "key": n["key"], "unit": n.get("unit"), "class": n.get("class"),
          "where_to_find": n.get("where_to_find")} for n in needs], indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return index


def _open_items(src: Mapping, repo: Path) -> dict:
    """{canonical key: {value, unit, locator}} of a registered structured source."""
    if src["source_id"] == "benchmark:barry_liu2016":
        from paperflow.read import references as R
        ref = R.barry_liu2016(repo / src["path"])
        return {k: {"value": it["value"], "unit": it.get("unit"),
                    "locator": f"references.barry_liu2016 item {k} ({it.get('anchor')})"}
                for k, it in ref["items"].items() if it["availability"] in ("table", "text", "equation")}
    p = repo / src["path"]
    if p.suffix == ".json":
        doc = json.loads(p.read_text(encoding="utf-8"))
        assert_stageable(doc, src["source_id"])
        items = doc.get("items") if isinstance(doc, Mapping) else None
        if isinstance(items, Mapping):
            return {k: {"value": v.get("value"), "unit": v.get("unit"), "locator": f"items.{k}"}
                    for k, v in items.items() if isinstance(v, Mapping)}
    return {}


def direct_fills(index: Mapping) -> list:
    return list(index.get("direct_fills") or [])


__all__ = ["BundleError", "Pack", "build_bundle", "direct_fills", "load_sources", "registered_source",
           "verify_registered", "assert_stageable", "terms_of", "FIELD_TERMS", "TIERS",
           "SOURCES_FILE", "PACK_DEFAULT"]
