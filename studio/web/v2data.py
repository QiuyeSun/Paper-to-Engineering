"""Data for the v2 website (/v2/): curated display fields layered on top of the v1 cards and paper details.

Inputs (all under the batch root; apart from the original abstracts, none of them copyrighted text):
  curation_v2/classes_v2.json      {key: {primary, mode, carriers, reason_zh}}  non-overlapping flow taxonomy
  curation_v2/papers/<key>.json     per-paper display data (Chinese target labels and units, figure pairs,
                                    topology figure, IES134 scenario wording, model type)
  curation_v2/wos_cites.json        {"date": "YYYY-MM-DD", "source": "...", "cites": {key: {"cites": n, "ut": "WOS:..."}}}
  curation_v2/abstracts.json        {"abstracts": {key: {"abstract", "source", "zotero_key"}}} the paper's own abstract,
                                    copied verbatim from the reference library (shown as section 1 of the detail page)
  curation_v2/ies_changes.json      {"items": {key: {"changes": [..], "scope", "na_reason"}}} the conditions changed to
                                    run the method on IES134 (short, checked against the migration record)
  curation_v2/home.json             [{"key", "id"}] the papers (and the figure of each) shown first on the home page
  papers/<key>/refined/             figure-by-figure reproduction (tools/collect_refined.py): one reproduced chart per
                                    original chart, its code, the agent process record and the four-level evaluation;
                                    it replaces the figure pairs of the first reproduction
  papers/<key>/orig/<name>          copies of the paper's original figures that the curation paired with a
                                    reproduced figure (served by /files/<key>/orig/<name>)

The v1 API and pages are untouched; v2 only adds fields.
"""
import json
import re
import threading
from pathlib import Path

PRIMARY_ZH = {
    "power_flow": "电力潮流", "mef_steady": "稳态多能流", "mef_dynamic": "动态多能流",
    "gas_net": "天然气管网潮流", "heat_net": "热力管网潮流", "probabilistic": "概率能流",
    "other": "其他", "dispatch": "优化调度",
}
# two-level tree shown on the site; every paper sits in exactly one leaf
TREE = [
    {"id": "power", "zh": "电力潮流", "leaves": ["power_flow"]},
    {"id": "mef", "zh": "多能流", "leaves": ["mef_steady", "mef_dynamic"]},
    {"id": "pipe", "zh": "管网潮流（气、热）", "leaves": ["gas_net", "heat_net"]},
    {"id": "prob", "zh": "概率能流", "leaves": ["probabilistic"]},
    {"id": "other", "zh": "其他", "leaves": ["other"]},
]
ATTEMPTED = ("reproduced", "partial", "failed")
REFINED_FIG = re.compile(r"refined/figures/[\w.-]+\.png$")


class V2Index:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.cur = self.root / "curation_v2"
        self._lock = threading.Lock()
        self._cache = {}

    def _load(self, p: Path):
        try:
            m = p.stat().st_mtime
        except OSError:
            return None
        with self._lock:
            hit = self._cache.get(p)
            if hit and hit[0] == m:
                return hit[1]
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = None
        with self._lock:
            self._cache[p] = (m, data)
        return data

    def classes(self):
        return self._load(self.cur / "classes_v2.json") or {}

    def wos(self):
        return self._load(self.cur / "wos_cites.json") or {}

    def cites_fallback(self):
        return (self._load(self.cur / "cites_fallback.json") or {}).get("cites") or {}

    def duplicates(self):
        return self._load(self.cur / "duplicates.json") or {}

    def excluded(self):
        """{key: reason_zh}: papers kept out of the display set although attempted (e.g. no scoreable target)."""
        return self._load(self.cur / "excluded.json") or {}

    def withdrawn(self):
        """{key: reason}: papers withdrawn by their publisher; they appear on no page and in no list."""
        return self._load(self.cur / "withdrawn.json") or {}

    def no_charts(self, key):
        """The original paper gives its results in tables only: nothing to compare as a chart."""
        return key in (self._load(self.cur / "no_charts.json") or {})

    def abstract(self, key):
        a = ((self._load(self.cur / "abstracts.json") or {}).get("abstracts") or {}).get(key) or {}
        return {"text": a["abstract"], "source": a.get("source")} if a.get("abstract") else None

    def ref(self, key):
        """Standard reference (GB/T 7714) built by tools/build_refs.py."""
        return (((self._load(self.cur / "refs.json") or {}).get(key)) or {}).get("gbt")

    def ies_changes(self, key):
        return ((self._load(self.cur / "ies_changes.json") or {}).get("items") or {}).get(key)

    def text(self, key):
        return self._load(self.cur / "text" / f"{key}.json") or {}

    def paper(self, key):
        return self._load(self.cur / "papers" / f"{key}.json")

    def verify(self, key):
        return self._load(self.cur / "verify" / f"{key}.json")

    def claim_overrides(self):
        """{key: {claim_id: {verdict, reason_zh}}}: verified corrections of the automatic claim verdicts."""
        return self._load(self.cur / "claims_override.json") or {}

    @staticmethod
    def _is_current(repro, current):
        """Is a curated reproduced figure part of the paper's current result?  current: the set of figure paths of
        the best round and of IES134 (None: not checked).  A pair kept from an earlier run or another round is stale."""
        if current is None:
            return True
        if not repro:
            return False
        if repro in current:
            return True
        return "/" not in repro and any(c.rsplit("/", 1)[-1] == repro for c in current)

    def orig_url(self, key, rel):
        if not rel:
            return None
        name = Path(rel).name
        if (self.root / "papers" / key / "orig" / name).is_file():
            return f"orig/{name}"
        return None

    # ---- refined figures ----------------------------------------------------------------------
    def refined(self, key):
        """refined.json of a paper with its pairs checked against the files, or None."""
        d = self.root / "papers" / key / "refined"
        r = self._load(d / "refined.json")
        if not isinstance(r, dict):
            return None
        pairs = [p for p in r.get("pairs") or [] if isinstance(p, dict) and REFINED_FIG.match(str(p.get("repro")))
                 and (self.root / "papers" / key / p["repro"]).is_file() and self.orig_url(key, p.get("orig")) and self._computed(p)]
        return dict(r, pairs=pairs) if pairs else None

    @staticmethod
    def _computed(pair):
        """A chart whose every series is an input given in the paper shows no reproduced result, so it is not a pair."""
        if pair.get("audit") not in ("simulation", "calibrated"):  # no verdict of the source audit: not shown either
            return False
        src = [s.get("source") for s in pair.get("series") or [] if isinstance(s, dict)]
        return not src or any(x != "paper_input" for x in src)

    def refined_notes(self, key):
        """Where the inputs came from, what was calibrated or assumed, and what still differs (markdown)."""
        f = self.root / "papers" / key / "refined/NOTES.md"
        try:
            return f.read_text(encoding="utf-8")[:20000]
        except (OSError, ValueError):
            return None

    def refined_pairs(self, key):
        def note(p):
            return ("部分参数经标定。" if p.get("audit") == "calibrated" else "") + (p["note_zh"] if isinstance(p.get("note_zh"), str) else "") or None
        return [{"repro": p["repro"], "title_zh": p.get("title_zh"), "orig": self.orig_url(key, p["orig"]), "orig_label": p.get("orig_label"),
                 "orig_caption_zh": p.get("title_zh"), "match": "same", "kind": "result", "note_zh": note(p), "note_public_zh": note(p),
                 "score": p.get("score"), "refined": True, "size": p.get("size"), "orig_size": p.get("orig_size")} for p in (self.refined(key) or {}).get("pairs") or []]

    def process(self, key):
        """Seven-agent record and four-level evaluation written with the refined figures (numbers from checks.json)."""
        d = self.root / "papers" / key / "refined"
        a, c = self._load(d / "analysis.json"), self._load(d / "checks.json")
        if not self.refined(key) or not isinstance(a, dict) or not isinstance(c, dict):
            return None
        e = self._load(d / "env.json") or {}
        return {**{k: a.get(k) for k in ("objective", "plan", "environment", "knowledge", "mapping", "evaluation", "migration")}, "checks": c,
                "env": {k: e.get(k) for k in ("python", "os", "packages", "n_files", "syntax_errors", "missing", "checked")}}

    # ---- per card --------------------------------------------------------------------------
    VISITOR_ZH = "访客提交的任务：结果只在任务页和本论文页查看，不计入论文库统计、图表和精选案例"

    def uncurated_upload(self, key, meta):
        """An upload (workbench or solve page) that the project curation has not classified: a visitor's own task.
        Public counts, charts and featured lists read only curated papers, so such a task never changes them."""
        return bool((meta or {}).get("user_upload")) and key not in self.classes() and key not in self.excluded()

    def card_fields(self, key, final, current=None, meta=None):
        cls = self.classes().get(key) or {}
        excl = self.excluded().get(key)
        if excl and not cls:
            cls = {"primary": None, "reason_zh": excl}
        visitor = self.uncurated_upload(key, meta)
        if visitor:
            cls = {"primary": None, "reason_zh": self.VISITOR_ZH}
        w = self.wos()
        wc = (w.get("cites") or {}).get(key)
        cur = self.paper(key) or {}
        primary = cls.get("primary")
        figs = cur.get("figures") or []
        return {
            "cls": {"primary": primary, "primary_zh": PRIMARY_ZH.get(primary), "mode": cls.get("mode"),
                    "carriers": cls.get("carriers") or [], "reason_zh": cls.get("reason_zh")} if cls else None,
            "wos": {"cites": wc.get("cites"), "date": wc.get("date") or w.get("date"), "ut": wc.get("ut")} if isinstance(wc, dict) else None,
            # every paper gets a count: WoS when matched, else a labelled fallback (OpenAlex / Crossref / Zotero)
            "cite": ({"n": wc.get("cites"), "src": "WoS", "date": wc.get("date") or w.get("date")} if isinstance(wc, dict)
                     else self._fallback_cite(key)),
            "title_zh": cur.get("title_zh"),
            "one_line_zh": cur.get("one_line_zh"),
            "n_pairs": 0 if self.no_charts(key) else len(self.refined_pairs(key)) or sum(1 for f in figs if f.get("orig") and self.orig_url(key, f.get("orig"))
                           and self._is_current(f.get("repro"), current)),
            "model": cur.get("model"),
            "dup_of": self.duplicates().get(key),
            "show": bool(primary and primary != "dispatch" and final in ATTEMPTED and not self.duplicates().get(key) and not excl),
            "excluded_zh": excl,
            "visitor": visitor,
        }

    def _fallback_cite(self, key):
        fb = self.cites_fallback().get(key)
        if isinstance(fb, dict) and isinstance(fb.get("cites"), int):
            return {"n": fb["cites"], "src": fb.get("src") or "其他来源", "date": fb.get("date")}
        return None

    # ---- per detail ------------------------------------------------------------------------
    def detail_fields(self, key, current=None, base=None):
        cur = self.paper(key) or {}
        figs = []
        for f in cur.get("figures") or []:
            if not self._is_current(f.get("repro"), current):
                continue  # stale: a file of an earlier run, or of a round that is not the best
            o = self.orig_url(key, f.get("orig"))
            figs.append({"repro": f.get("repro"), "title_zh": f.get("title_zh"), "orig": o,
                         "orig_label": f.get("orig_label") if o else None,
                         "orig_caption_zh": f.get("orig_caption_zh") if o else None,
                         "match": f.get("match") if o else "none", "note_zh": f.get("note_zh"),
                         "kind": f.get("kind") or "result", "title_public_zh": f.get("title_public_zh"),
                         "note_public_zh": f.get("note_public_zh")})
        fine = self.refined_pairs(base or key) if not base else []  # a model variant keeps its own figures
        figs = fine + [f for f in figs if f["kind"] == "input"] if fine else figs
        bare = self.no_charts(base or key)
        if bare:
            figs = [f for f in figs if f["kind"] == "input"]
        topo = cur.get("topology") or None
        if topo:
            o = self.orig_url(key, topo.get("img"))
            topo = {"img": o, "label": topo.get("label"), "caption_zh": topo.get("caption_zh")} if o else None
        tz = {t.get("id"): {k: t.get(k) for k in ("name_zh", "cond_zh", "unit", "meaning_zh")} for t in (cur.get("targets") or []) if t.get("id")}
        return {
            "abstract": self.abstract(key) or (self.abstract(base) if base else None),  # a model variant: same paper
            "reference": self.ref(key) or (self.ref(base) if base else None),
            "ies_changes": self.ies_changes(key),
            "targets_zh": tz,
            "figure_pairs": figs, "no_charts": bare, "refined": bool(fine), "refined_notes": self.refined_notes(key) if fine else None, "process": self.process(key) if fine else None,
            "topology": topo,
            "ies_scenarios": cur.get("ies_scenarios") or {},
            "ies_topology_changed": cur.get("ies_topology_changed"),
            "ies_case_modified": cur.get("ies_case_modified"),
            "model": cur.get("model"),
            "verify": self.verify(key),
            "claims_zh": self.text(key).get("claims") or {},
            "claims_override": self.claim_overrides().get(key) or {},
            "ies_text": self.text(key).get("ies") or {},
            "notes": {f.get("repro"): f.get("note_zh") for f in cur.get("figures") or []
                      if f.get("note_zh") and self._is_current(f.get("repro"), current)},
        }

    def _refined_item(self, c, pairs):
        want = next((x.get("id") for x in self._load(self.cur / "home.json") or [] if isinstance(x, dict) and x.get("key") == c["key"]), None)
        p = next((x for x in pairs if want and Path(x["repro"]).stem == want), None) or max(pairs, key=lambda x: x.get("score") or 0)
        cls, b, m = c.get("cls") or {}, c.get("best") or {}, c.get("meta") or {}
        return {"key": c["key"], "title": m.get("title"), "title_zh": c.get("title_zh"), "label": m.get("label"), "venue": m.get("venue"), "year": m.get("year"),
                "leaf": cls.get("primary"), "leaf_zh": cls.get("primary_zh"), "carriers": cls.get("carriers") or [], "final": c.get("final"), "tier": b.get("tier"),
                "score": b.get("score"), "n_ok": b.get("n_ok"), "n": b.get("n"), "wos": (c.get("wos") or {}).get("cites"), "cite": c.get("cite"),
                "match": p.get("score"), "blurb_zh": None, "repro": p["repro"], "orig": p["orig"], "orig_label": p.get("orig_label"),
                "repro_title_zh": p.get("title_zh"), "n_close": len(pairs), "refined": True}

    # ---- showcase: reproduced papers whose figures closely match the originals -----------
    def showcase(self, cards, min_match=6, current=None):
        leaf_order = [l for t in TREE for l in t["leaves"]]
        tier_rank = {"A": 0, "B": 1, "C": 2}
        items = []
        for c in cards:
            if not c.get("show") or c.get("final") not in ("reproduced", "partial"):
                continue
            fine = self.refined_pairs(c["key"])
            if fine:
                items.append(self._refined_item(c, fine))
                continue
            sc = self._load(self.cur / "showcase" / f"{c['key']}.json") or {}
            best = dict(sc.get("best") or {})
            ver = self._load(self.cur / "showcase" / f"{c['key']}.verify.json") or {}
            if ver.get("repro") == best.get("repro") and isinstance(ver.get("score2"), (int, float)):
                best["score"] = min(best.get("score") or 0, ver["score2"])  # second, skeptical reviewer caps the score
            if not best.get("repro") or (best.get("score") or 0) < min_match:
                continue
            if current is not None and not self._is_current(best["repro"], current.get(c["key"]) or set()):
                continue  # the matched figure is not part of the current result
            cur = self.paper(c["key"]) or {}
            fig = next((f for f in cur.get("figures") or [] if f.get("repro") == best["repro"]), {})
            if fig.get("kind") == "input":  # digitised paper inputs are not reproduction results
                continue
            orig = self.orig_url(c["key"], fig.get("orig"))
            if not orig:
                continue
            cls = c.get("cls") or {}
            b = c.get("best") or {}
            items.append({
                "key": c["key"], "title": (c.get("meta") or {}).get("title"), "title_zh": c.get("title_zh"),
                "label": (c.get("meta") or {}).get("label"), "venue": (c.get("meta") or {}).get("venue"),
                "year": (c.get("meta") or {}).get("year"), "leaf": cls.get("primary"), "leaf_zh": cls.get("primary_zh"),
                "carriers": cls.get("carriers") or [], "final": c.get("final"), "tier": b.get("tier"), "score": b.get("score"),
                "n_ok": b.get("n_ok"), "n": b.get("n"), "wos": (c.get("wos") or {}).get("cites"), "cite": c.get("cite"),
                "match": best.get("score"), "blurb_zh": sc.get("blurb_zh"), "repro": best["repro"], "orig": orig,
                "orig_label": fig.get("orig_label"), "repro_title_zh": fig.get("title_zh"),
                "n_close": sum(1 for x in sc.get("pairs") or [] if (x.get("score") or 0) >= 7),
            })
        first = {x.get("key"): i for i, x in enumerate(self._load(self.cur / "home.json") or []) if isinstance(x, dict)}
        key = lambda x: (first.get(x["key"], 999), not x.get("refined"), -(x["match"] or 0), x["final"] != "reproduced", tier_rank.get(x["tier"], 3), -(x["wos"] or 0))
        items.sort(key=key)
        if first:  # a curated home page: its order, then every other paper by match
            for x in items:
                x["featured"] = x["key"] in first
            return items
        featured, seen = [], set()
        for leaf in leaf_order:  # one key case per class first
            top = next((x for x in items if x["leaf"] == leaf and x["final"] == "reproduced" and (x["match"] or 0) >= 7), None)
            if top:
                top["featured"] = True
                featured.append(top)
                seen.add(top["key"])
        rest = [x for x in items if x["key"] not in seen]
        for x in rest[:max(0, 12 - len(featured))]:  # then the closest matches overall, up to 12 key cases
            if (x["match"] or 0) >= 8:
                x["featured"] = True
        return featured + rest

    # ---- one verdict protocol for every paper ---------------------------------------------
    def ies_common(self, key):
        """Pilot papers of the 10-condition suite keep their pre-suite result (base, load x0.8, x1.2) in
        ies134_results_pre_suite.json. Rankings and counts use that common protocol for every paper, so a
        pilot paper is not judged on harder conditions than the rest; the suite verdict is shown separately."""
        pre = self._load(self.root / "papers" / key / "ies134" / "ies134_results_pre_suite.json")
        cur = self._load(self.root / "papers" / key / "ies134" / "ies134_results.json")
        if not isinstance(pre, dict) or not isinstance(cur, dict) or cur.get("class_baseline"):
            return None  # a class-baseline comparison (2026-11-21) supersedes both NR-based verdicts
        return {"verdict_common": pre.get("verdict"), "verdict_suite": cur.get("verdict"),
                "suite_summary_zh": cur.get("summary_zh"), "suite_weaknesses_zh": cur.get("weaknesses_zh") or [],
                "suite_strengths_zh": cur.get("strengths_zh") or []}

    def apply_common(self, key, ies):
        """Mutate an ies134 dict (card or detail) in place to the common-protocol verdict."""
        c = self.ies_common(key)
        if not c or not isinstance(ies, dict):
            return
        ies["verdict_suite"] = c["verdict_suite"]
        if c["verdict_common"]:
            ies["verdict"] = c["verdict_common"]
        ies["suite"] = {k: c[k] for k in ("suite_summary_zh", "suite_strengths_zh", "suite_weaknesses_zh")}

    def apply_claim_overrides(self, key, counts):
        """Adjust a card's claim counts {supported, not_supported, tie, not_measured, n} for verified overrides."""
        ov = self.claim_overrides().get(key)
        if not ov or not isinstance(counts, dict):
            return
        summ = self._load(self.root / "papers" / key / "summary.json") or {}
        claims = summ.get("claims")
        if claims is None:
            st = self._load(self.root / "papers" / key / "status.json") or {}
            tag = (st.get("best") or {}).get("tag")
            claims = (self._load(self.root / "papers" / key / "rounds" / str(tag) / "score.json") or {}).get("claims") if tag else []
        old = {c.get("id"): c.get("verdict") or "not_measured" for c in claims or [] if isinstance(c, dict)}
        for cid, o in ov.items():
            if cid in old and o.get("verdict"):
                counts[old[cid]] = max(0, counts.get(old[cid], 0) - 1)
                counts[o["verdict"]] = counts.get(o["verdict"], 0) + 1

    def meta(self):
        w = self.wos()
        bl = self._load(self.root / "solver" / "baselines.json") or {}
        base = []
        for c in bl.get("classes") or []:
            r = next((x for x in c.get("refs") or [] if x.get("role") == "primary"), None) or {}
            ref = f"{r.get('authors', '').split(',')[0]}{' 等' if ',' in (r.get('authors') or '') else ''}，{r.get('venue', '')}，{r.get('year', '')}" if r else ""
            base.append({"id": c.get("id"), "class_zh": c.get("class_zh"), "baseline_zh": c.get("baseline_zh"), "why_zh": c.get("why_zh"),
                         "newton": c.get("newton"), "ref": ref, "accuracy_zh": c.get("accuracy_reference_zh")})
        return {"tree": TREE, "primary_zh": PRIMARY_ZH, "wos_date": w.get("date"), "wos_source": w.get("source"), "baselines": base}
