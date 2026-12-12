"""Paper-to-Engineering web server (stdlib only).

    python -m studio.web.server --root BATCH_ROOT --port 8765 [--config studio/web/config.json]

Reads the local mirror of the batch (papers/<key>/{status.json, summary.json, rounds/*, ies134/*})
and serves a single-page app plus a JSON API.  Paper text (src/paper.md, blind copies, kits) is never
served: /files only exposes figures and agent-written reports under a fixed allow-list.
"""
from __future__ import annotations

import argparse
import collections
import email.parser
import email.policy
import gzip
import json
import math
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # run as `python -m studio.web.server` or as a plain script
    from . import common, jobpkg
    from . import jobrunner
    from . import uploads
    from . import v2data
    from . import solveapi
    from . import history
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common  # type: ignore
    import jobpkg  # type: ignore
    import jobrunner  # type: ignore
    import uploads  # type: ignore
    import v2data  # type: ignore
    import solveapi  # type: ignore
    import history  # type: ignore
from studio import compat as _compat  # noqa: E402  (common puts the repo root on sys.path)


def _finite(x):
    """Browsers reject NaN/Infinity in JSON (JSON.parse fails); send them as null."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    return x


HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
VERSION = "1.0.0"

FINAL_STATES = ("reproduced", "partial", "failed", "skipped")
ERROR_STATES = ("error", "prep_failed", "prep_error")
TIER_LABEL = {"A": "未看结果的盲复现", "B": "参考论文目标值后复现", "C": "补充条件后复现"}
VERDICT_ZH = {
    ("reproduced", "A"): "盲复现成功", ("reproduced", "B"): "参考目标后复现", ("reproduced", "C"): "补充条件后复现",
    "reproduced": "复现成功", "partial": "部分复现", "failed": "未复现", "skipped": "暂缓",
    "running": "进行中", "queued": "排队中", "error": "流程出错",
}
STAGE_ZH = {"prep": "读论文 · 设隐藏目标", "tier A": "盲复现", "tier B": "参考目标复现", "tier C": "补充条件复现",
            "IES134": "工程迁移（IES134）", "done": "已完成"}
ROUND_SLOTS = ["A1", "A2", "B1", "B2", "C1", "C2"]
FILE_EXT = {".png", ".jpg", ".jpeg", ".svg", ".csv", ".json", ".md"}
# /files: agent-written content is served inert (no scripts, no plugins) and text types as plain text
FILE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
             ".csv": "text/plain; charset=utf-8", ".bib": "application/x-bibtex; charset=utf-8", ".ris": "application/x-research-info-systems; charset=utf-8", ".json": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8"}
FILE_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"
# heavy whole-library GET views served from the warm cache -> query parameters allowed in the cache key.  None of
# them reads a parameter (the home page pages the showcase list in the browser), so every query string maps to the
# one warmed entry and the cache holds at most one body per view.
CACHED_VIEWS = {("overview",): (), ("v2", "papers"): (), ("v2", "showcase"): (), ("compare",): ()}
PACKED = re.compile(r"/api/(v2/|overview$|compare$)|/v2/|/static/|/$")  # public data and page files: sent compressed
_packed = collections.OrderedDict()  # the last compressed bodies, so a large view is compressed once per refresh
_packed_lock = threading.Lock()


def takes_gzip(accept):
    """Accept-Encoding of a request -> may the body be sent as gzip?"""
    q = {}
    for t in (accept or "").lower().split(","):
        name, *params = [x.strip() for x in t.split(";")]
        try:
            q[name] = float(next((x.split("=", 1)[1] for x in params if x.replace(" ", "").startswith("q=")), 1))
        except ValueError:
            q[name] = 0
    return q.get("gzip", q.get("*", 0)) > 0


def pack(body):
    k = body
    with _packed_lock:
        if k in _packed:
            _packed.move_to_end(k)
            return _packed[k]
    z = gzip.compress(body, 5, mtime=0)
    with _packed_lock:
        _packed[k] = z
        while len(_packed) > 40:
            _packed.popitem(last=False)
    return z


LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
        ".csv": "text/csv; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".md": "text/plain; charset=utf-8", ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".ico": "image/x-icon", ".woff2": "font/woff2", ".webp": "image/webp", ".txt": "text/plain; charset=utf-8"}


class ApiError(Exception):
    def __init__(self, code, msg, **extra):
        super().__init__(msg)
        self.code, self.msg, self.extra = code, msg, extra


def _first_line(x, n=300):
    lines = [l for l in str(x or "").splitlines() if l.strip()]
    return lines[0][:n] if lines else None


def _as_list(x):
    if isinstance(x, list):
        return x
    if isinstance(x, tuple):
        return list(x)
    return [x] if x else []


def norm_ies(ies):
    """Defensive normalisation of agent-written ies134_results.json (lists may arrive as strings)."""
    if not isinstance(ies, dict):
        return ies or None
    ies = dict(ies)
    for k in ("strengths_zh", "weaknesses_zh", "carriers"):
        ies[k] = [str(v) for v in _as_list(ies.get(k)) if v]
    ies["adaptations"] = [a if isinstance(a, dict) else {"change_zh": str(a), "reason_zh": ""} for a in _as_list(ies.get("adaptations"))]
    if not isinstance(ies.get("cases"), dict):
        ies["cases"] = {}
    return ies


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


# =============================================================================================
# Store: reads the mirror (cached by mtime)
# =============================================================================================
class Store:
    def __init__(self, root: Path, cfg: dict):
        self.root = Path(root).expanduser().resolve()
        self.papers_dir = self.root / "papers"
        self.uploads = self.root / "uploads"
        self.cfg = cfg
        self._cache = {}
        self._lock = threading.Lock()
        self.v2 = v2data.V2Index(self.root)

    # ---- low level ------------------------------------------------------------------------
    def _json(self, p: Path):
        try:
            stt = p.stat()
            m = (stt.st_mtime_ns, stt.st_size)  # size too: coarse-mtime filesystems (exFAT, network mounts)
        except OSError:
            return None
        with self._lock:
            hit = self._cache.get(p)
            if hit and hit[0] == m:
                return hit[1]
        data = common.public_wording(common.jload(p))   # display copy: no author-region wording (common.REGION_WORDS)
        with self._lock:
            self._cache[p] = (m, data)
        return data

    def _text(self, p: Path, limit=20000):
        try:
            return common.public_text(p.read_text(encoding="utf-8", errors="ignore")[:limit])
        except Exception:
            return None

    def keys(self):
        if not self.papers_dir.is_dir():
            return []
        out, gone = [], self.v2.withdrawn()
        for d in sorted(self.papers_dir.iterdir()):
            if not d.is_dir() or not common.safe_key(d.name) or d.name in gone:
                continue
            if (d / "src" / "meta.json").exists() or (d / "status.json").exists() or (d / "summary.json").exists():
                out.append(d.name)
        return out

    def package(self, key):
        """The download package of a paper (see solveapi.package_info), or None.  Duplicates and optimisation/dispatch
        papers have none (their pages carry no reproduction of their own)."""
        if not common.safe_key(key) or self.v2.duplicates().get(key):
            return None
        cls = self.v2.classes().get(key)
        if isinstance(cls, dict) and cls.get("primary") == "dispatch":
            return None
        if not (self.papers_dir / key).is_dir():
            return None
        return solveapi.package_info(self, "papers", key)

    def pdir(self, key):
        if not common.safe_key(key):
            raise ApiError(404, "未找到该论文")
        if key in self.v2.withdrawn():
            raise ApiError(404, "该论文已被出版社撤稿，不再展示")
        d = self.papers_dir / key
        if not d.is_dir():
            raise ApiError(404, "未找到该论文")
        return d

    def meta(self, key):
        d = self.papers_dir / key
        m = self._json(d / "src" / "meta.json") or {}
        if not m:
            m = (self._json(d / "summary.json") or {}).get("meta") or {}
        if not m:  # a paper staged directly on the server: fall back to the batch manifest
            man = self._json(self.root / "manifest.json")
            pool = man.get("papers", man) if isinstance(man, dict) else man
            ent = None
            if isinstance(pool, dict):
                ent = pool.get(key)
            elif isinstance(pool, list):
                ent = next((x for x in pool if isinstance(x, dict) and x.get("key") == key), None)
            m = ent if isinstance(ent, dict) else {}
        m = dict(m)
        had_authors = bool(m.get("authors"))
        fill = (self._json(self.root / "curation_v2" / "meta_fill.json") or {}).get(key) or {}
        for f in ("authors", "year", "venue", "doi"):  # bibliographic gaps filled from Zotero / Crossref
            if not m.get(f) and fill.get(f):
                m[f] = fill[f]
        if fill.get("authors") and not had_authors:  # a label built without authors came from the title
            au = fill["authors"]
            fam = au[0].split()[-1] if au and " " in au[0] else (au[0] if au else "")
            m["label"] = f"{fam}{' et al.' if len(au) > 1 else ''} {m.get('year') or ''}".strip() if fam.isascii() else f"{au[0]}等 {m.get('year') or ''}".strip()
        m.setdefault("key", key)
        m.setdefault("label", m.get("title") or key)
        return m

    def status(self, key):
        return self._json(self.papers_dir / key / "status.json") or {}

    def summary(self, key):
        """summary.json, or None for a placeholder (a summarize run over a paper that has not started)."""
        s = self._json(self.papers_dir / key / "summary.json")
        if not isinstance(s, dict):
            return None
        if (s.get("status") or {}).get("stage") is None and not s.get("history"):
            return None
        return s

    def live(self, key):
        """(status, summary, fresh): fresh is True when summary.json still describes the live status
        (same best round, and no re-run in progress since it was built)."""
        st = self.status(key)
        summ = self.summary(key)
        fresh = bool(summ)
        if summ and st:
            if (summ.get("best") or {}).get("tag") != (st.get("best") or {}).get("tag"):
                fresh = False
            elif st.get("stage") != "done" and (st.get("updated") or "") > (summ.get("built") or ""):
                fresh = False
        if not st and summ:
            st = dict(summ.get("status") or {})
            st["history"] = summ.get("history") or []
            st["best"] = summ.get("best")
            st["events"] = summ.get("events") or []
        return st, summ, fresh

    # ---- derived ---------------------------------------------------------------------------
    @staticmethod
    def final_state(st, summ=None):
        """Final label of a paper.  Pipeline crashes are 'error' (流程出错): they are not reproduction
        failures and stay out of the pass-rate denominator, unless a reproduced/partial round already exists."""
        st = st or {}
        if not st and summ:
            st = dict(summ.get("status") or {})
            st.setdefault("best", summ.get("best"))
        stage, state = st.get("stage"), st.get("state")
        bv = (st.get("best") or {}).get("verdict")
        if state in ERROR_STATES:
            if st.get("repro_done") and bv in FINAL_STATES:
                return bv
            return bv if bv in ("reproduced", "partial") else "error"
        if stage == "done":
            if state in FINAL_STATES:
                return state
            return bv if bv in FINAL_STATES else "failed"
        if st.get("repro_done") and bv in FINAL_STATES:
            return bv  # reproduction finished; only the IES134 comparison is still running
        if state == "running":
            return "running"
        return "queued"

    @staticmethod
    def label_zh(final, best):
        if final == "reproduced":
            return VERDICT_ZH.get(("reproduced", (best or {}).get("tier")), VERDICT_ZH["reproduced"])
        return VERDICT_ZH.get(final, final or "")

    def pipeline(self, st, final):
        """8 dots: prep, A1, A2, B1, B2, C1, C2, IES134."""
        hist = {h.get("tag"): h for h in (st.get("history") or [])}
        running = st.get("state") == "running"
        stage = st.get("stage") or ""
        cur = st.get("round")
        out = []
        # prep
        if st.get("prep_done"):
            ps = "done"
        elif st.get("state") in ("prep_failed", "prep_error"):
            ps = "failed"
        elif running and stage == "prep":
            ps = "running"
        else:
            ps = "pending"
        out.append({"k": "prep", "s": ps})
        for tag in ROUND_SLOTS:
            h = hist.get(tag)
            if h:
                s = h.get("verdict") or "failed"
            elif running and stage.startswith("tier") and cur == tag:
                s = "running"
            elif st.get("state") == "error" and stage.startswith("tier") and cur == tag:
                s = "error"
            else:
                s = "pending"
            d = {"k": tag, "s": s}
            if h:
                d["score"] = h.get("score")
            out.append(d)
        ies_state = st.get("ies_state") or ""
        if running and stage == "IES134":
            s = "running"
        elif st.get("state") == "error" and stage == "IES134":
            s = "error"
        elif ies_state == "done":
            s = st.get("ies_verdict") or "done"
        elif ies_state.startswith("skipped"):
            s = "skipped"
        elif ies_state == "failed":
            s = "failed"
        elif final == "skipped":
            s = "skipped"
        else:
            s = "pending"
        out.append({"k": "IES134", "s": s})
        return out

    def agent_cost(self, st):
        wall = tok = 0.0
        for h in st.get("history") or []:
            wall += _f(h.get("wall_s")) or 0
            tok += _f(h.get("tokens")) or 0
        for k in ("prep_run", "ies_run"):
            r = st.get(k) or {}
            wall += _f(r.get("wall_s")) or 0
            tok += _f(r.get("tokens")) or 0
        return wall, tok

    def first_figure(self, key, summ, best):
        figs = (summ or {}).get("figures") or []
        if figs:
            return figs[0]
        if best and best.get("tag"):
            d = self.papers_dir / key / "rounds" / best["tag"] / "figures"
            if d.is_dir():
                pngs = sorted(d.glob("*.png"))
                if pngs:
                    return pngs[0].relative_to(self.papers_dir / key).as_posix()
        return None

    def claims_summary(self, claims):
        c = {"supported": 0, "not_supported": 0, "tie": 0, "not_measured": 0}
        for x in claims or []:
            v = x.get("verdict") or "not_measured"
            c[v] = c.get(v, 0) + 1
        c["n"] = len(claims or [])
        return c

    # ---- supplementary-data leads (studio/batch/supp_links.py build -> ROOT/supp_links.json) -------------
    LEAD_KEYS = ("kind", "url", "ref", "what_zh", "needed_zh", "confidence", "http")

    def supp_registry(self):
        d = self._json(self.root / "supp_links.json") or {}
        reg = {}
        for r in d.get("papers") or []:
            if not isinstance(r, dict) or not common.safe_key(str(r.get("key") or "")):
                continue
            leads = []
            for x in r.get("leads") or []:
                if not isinstance(x, dict):
                    continue
                y = {k: x.get(k) for k in self.LEAD_KEYS if x.get(k) not in (None, "")}
                if y.get("url") and not re.match(r"^https?://", str(y["url"]), re.I):
                    y.pop("url")  # only plain web links are shown
                leads.append(y)
            reg[r["key"]] = {"leads": leads, "would_unblock": bool(r.get("would_unblock")),
                             "summary_zh": str(r.get("summary_zh") or "")[:400], "judged": bool(r.get("judged"))}
        return reg, d.get("built")

    def supp_view(self):
        reg, built = self.supp_registry()
        rows = []
        for k, r in reg.items():
            if not (self.papers_dir / k).is_dir():
                continue
            c = self.card(k)
            rows.append({"key": k, "meta": c["meta"], "final": c["final"], "label_zh": c["label_zh"], "skip_reason": c["skip_reason"],
                         "category": c["category"], **r})
        rows.sort(key=lambda r: (not r["would_unblock"], r["final"] != "skipped", -((r["meta"] or {}).get("cites") or 0)))
        kinds = {}
        for r in rows:
            for x in r["leads"]:
                kinds[x.get("kind") or "other"] = kinds.get(x.get("kind") or "other", 0) + 1
        return {"built": built, "papers": rows, "n_papers": len(rows), "n_leads": sum(len(r["leads"]) for r in rows),
                "n_unblock": sum(r["would_unblock"] for r in rows), "n_links": sum(1 for r in rows for x in r["leads"] if x.get("url")),
                "kinds": kinds}

    def card(self, key):
        meta = self.meta(key)
        st, summ, fresh = self.live(key)
        best = st.get("best") or {}
        final = self.final_state(st, summ)
        paper = (summ or {}).get("paper") or {}
        feas = paper.get("feasibility") or {}
        feas_score = feas.get("score") if isinstance(feas, dict) else None
        if feas_score is None:
            feas_score = st.get("feasibility")
        ies_file = self._json(self.papers_dir / key / "ies134" / "ies134_results.json")
        ies = ((summ or {}).get("ies134") if fresh else None) or ies_file or {}
        if not isinstance(ies, dict):
            ies = {}
        claims = (summ or {}).get("claims") if fresh else None
        if claims is None and best.get("tag"):
            claims = (self._json(self.papers_dir / key / "rounds" / best["tag"] / "score.json") or {}).get("claims")
        wall, tok = self.agent_cost(st)
        return {
            "key": key,
            "meta": {k: meta.get(k) for k in ("label", "title", "authors", "year", "venue", "cites", "doi", "user_upload", "demo", "dry", "priority",
                                              "variant_of", "agent_label", "agent_model", "variant_label", "variant_note")},
            "category": paper.get("category") or st.get("category"),
            "carriers": paper.get("carriers") or ies.get("carriers") or [],
            "method_zh": paper.get("method_zh"),
            "feasibility": _f(feas_score),
            "stage": st.get("stage"), "state": st.get("state"),
            "stage_zh": STAGE_ZH.get(st.get("stage") or "", st.get("stage") or ""),
            "round": st.get("round"),
            "final": final, "label_zh": self.label_zh(final, best),
            "best": {k: best.get(k) for k in ("tag", "tier", "verdict", "score", "n_ok", "n")} if best else None,
            "claims": self.claims_summary(claims),
            "ies134": {"verdict": ies.get("verdict") or st.get("ies_verdict"),
                       "applicable": ies.get("applicable") or st.get("ies_applicable"),
                       "state": st.get("ies_state"),
                       "running": st.get("state") == "running" and st.get("stage") == "IES134"},
            "figure": self.first_figure(key, summ if fresh else None, best),
            "pipeline": self.pipeline(st, final),
            "skip_reason": st.get("skip_reason"),
            "agent_s": round(wall, 1), "tokens": int(tok),
            "n_targets": st.get("n_targets"),
            "updated": st.get("updated") or (summ or {}).get("built"),
            "has_summary": bool(summ),
            "error": _first_line(st.get("error")) if st.get("state") in ERROR_STATES else None,
            "supp": self._supp_flag(key),
            "supplied_n": ((meta.get("supplied") or {}).get("n_files") if isinstance(meta.get("supplied"), dict) else None) or st.get("supplied_n"),
            "rerun": self._rerun(st),
        }

    @staticmethod
    def _rerun(st):
        """Earlier runs of this paper (kept by batch/requeue.py when supplementary data were added)."""
        prev = [r for r in (st.get("previous_runs") or []) if isinstance(r, dict)]
        if not prev:
            return None
        last = prev[-1]
        b = last.get("best") or {}
        return {"n": len(prev), "prev_state": last.get("state"), "prev_tag": b.get("tag"),
                "prev_score": b.get("score"), "prev_n_targets": last.get("n_targets")}

    def _supp_flag(self, key):
        r = self.supp_registry()[0].get(key)
        return {"n": len(r["leads"]), "unblock": r["would_unblock"]} if r and r["leads"] else None

    def cards(self):
        return [self.card(k) for k in self.keys()]

    # ---- detail ----------------------------------------------------------------------------
    def partial_summary(self, key, summ=None):
        """Live view built from status.json and the best round's score.json (no summary.json, or a stale one).
        Paper fields (summary_zh, method_zh, feasibility...) come from the sealed targets.json via the old
        summary when there is one: they do not change once prep has written them."""
        d = self.papers_dir / key
        st = self.status(key)
        best = st.get("best") or {}
        sc = self._json(d / "rounds" / best["tag"] / "score.json") or {} if best.get("tag") else {}
        figs = []
        if best.get("tag") and (d / "rounds" / best["tag"] / "figures").is_dir():
            figs = sorted(p.relative_to(d).as_posix() for p in (d / "rounds" / best["tag"] / "figures").glob("*.png"))
        ies = self._json(d / "ies134" / "ies134_results.json")
        ies_figs = sorted(p.relative_to(d).as_posix() for p in (d / "ies134" / "figures").glob("*.png")) if (d / "ies134" / "figures").is_dir() else []
        rb = d / "rounds" / best["tag"] if best.get("tag") else None
        return {
            "key": key, "meta": self.meta(key),
            "status": {k: st.get(k) for k in ("stage", "state", "updated", "feasibility", "n_targets", "category", "blind_leaks", "ies_state", "ies_verdict", "ies_applicable")},
            "paper": dict((summ or {}).get("paper") or {}, category=((summ or {}).get("paper") or {}).get("category") or st.get("category")),
            "best": best, "best_label": TIER_LABEL.get(best.get("tier"), ""),
            "targets": sc.get("rows", []), "claims": sc.get("claims", []),
            "hardcode_hits": sc.get("hardcode_hits", []), "history": st.get("history", []), "events": (st.get("events") or [])[-60:],
            "figures": figs, "ies134": ies, "ies134_figures": ies_figs,
            "reports": {"REPORT.md": self._text(rb / "REPORT.md") if rb else None,
                        "ASSUMPTIONS.md": self._text(rb / "ASSUMPTIONS.md") if rb else None,
                        "REPORT_IES134.md": self._text(d / "ies134" / "REPORT_IES134.md"),
                        "ADAPTATION.md": self._text(d / "ies134" / "ADAPTATION.md"),
                        "brief.md": self._text(d / "work" / "brief.md") or ((summ or {}).get("reports") or {}).get("brief.md")},
            "notes": (summ or {}).get("notes") or [], "notes_figures": (summ or {}).get("notes_figures") or [],
            "built": None, "partial_view": True,
        }

    def current_figures(self, key):
        """Figures of the paper's current result: the best round's figures and the IES134 figures, as the detail
        view lists them.  Curated pairs pointing elsewhere (an earlier run, a round that is not the best) are stale."""
        st, summ, fresh = self.live(key)
        tag = (st.get("best") or {}).get("tag")
        d = self.papers_dir / key
        if summ and fresh:
            figs = list(summ.get("figures") or []) + list(summ.get("ies134_figures") or [])
        else:
            figs = []
            for sub in ((d / "rounds" / tag / "figures") if tag else None, d / "ies134" / "figures"):
                if sub is not None and sub.is_dir():
                    figs += [p.relative_to(d).as_posix() for p in sub.glob("*.png")]
        return {f for f in figs if isinstance(f, str) and (
            (tag and f.startswith(f"rounds/{tag}/figures/")) or f.startswith("ies134/figures/"))}

    def detail(self, key):
        self.pdir(key)
        raw_st = self.status(key)
        st, summ, fresh = self.live(key)
        out = dict(summ) if (summ and fresh) else self.partial_summary(key, summ)
        out["reports"] = dict(out.get("reports") or {})  # own copy: callers edit it, the cached summary stays intact
        if summ and fresh and not out.get("ies134"):
            out["ies134"] = self._json(self.papers_dir / key / "ies134" / "ies134_results.json")
        out["meta"] = self.meta(key)  # meta only; nothing else from src/
        if raw_st:  # the live status always wins for progress fields
            out["best"] = raw_st.get("best") or {}
            out["best_label"] = TIER_LABEL.get(out["best"].get("tier"), "")
            out["history"] = raw_st.get("history") or []
            out["events"] = (raw_st.get("events") or [])[-60:]
            out["status"] = dict(out.get("status") or {}, **{k: raw_st.get(k) for k in (
                "stage", "state", "updated", "feasibility", "n_targets", "category", "blind_leaks", "ies_state", "ies_verdict", "ies_applicable")
                if k in raw_st})
        out["ies134"] = norm_ies(out.get("ies134"))
        paper = dict(out.get("paper") or {})
        feas = paper.get("feasibility")
        if isinstance(feas, dict):
            feas = dict(feas, solver_needs=[str(x) for x in _as_list(feas.get("solver_needs"))])
            paper["feasibility"] = feas
        elif feas is not None:
            paper["feasibility"] = {"score": _f(feas)}
        paper["carriers"] = _as_list(paper.get("carriers"))
        out["paper"] = paper
        out["live"] = {k: st.get(k) for k in ("stage", "state", "round", "updated", "skip_reason", "error", "prep_done", "prep_run", "ies_run", "repro_done")}
        out["rerun"] = self._rerun(st)
        if out["live"].get("error"):
            out["live"]["error"] = _first_line(out["live"]["error"])
        if not out.get("events"):
            out["events"] = (st.get("events") or [])[-60:]
        final = self.final_state(st, summ)
        best = out.get("best") or {}
        out["final"] = final
        out["label_zh"] = self.label_zh(final, best)
        out["pipeline"] = self.pipeline(st, final)
        out["stage_zh"] = STAGE_ZH.get(st.get("stage") or "", st.get("stage") or "")
        wall, tok = self.agent_cost(st)
        out["cost"] = {"agent_s": round(wall, 1), "tokens": int(tok)}
        hist = out.get("history") or []
        best_h = next((h for h in hist if h.get("tag") == best.get("tag")), {})
        leaks = (out.get("status") or {}).get("blind_leaks", st.get("blind_leaks"))
        out["audit"] = {
            "blind_leaks": leaks if isinstance(leaks, list) else None,
            "hardcode_hits": out.get("hardcode_hits") or [],
            "sealed_access": any(h.get("sealed_access") for h in hist) if hist else None,
            "rerun_ok": best_h.get("rerun_ok") if best_h else None,
            "timeouts": [h.get("tag") for h in hist if h.get("timed_out")],
        }
        # never expose paths under src/
        for k in ("figures", "ies134_figures", "notes_figures"):
            out[k] = [p for p in (out.get(k) or []) if isinstance(p, str) and not p.startswith("src")]
        out["notes"] = [n for n in (out.get("notes") or []) if isinstance(n, dict) and n.get("text")]
        out["supp_leads"] = self.supp_registry()[0].get(key)
        return out

    # ---- overview / compare ----------------------------------------------------------------
    def jobs(self):
        out = []
        if not self.uploads.is_dir():
            return out
        for d in sorted(self.uploads.iterdir(), reverse=True):
            j = self._json(d / "job.json")
            if j:
                out.append(j)
        out.sort(key=lambda j: j.get("created") or "", reverse=True)
        return out

    def overview(self):
        all_cards = self.cards()
        # dry-mode uploads are rehearsals; variant runs (the same paper reproduced again with another model) are shown
        # on the original paper's page and never counted
        # visitors' own tasks (uploads the curation has not classified) never change the public counts
        cards = [c for c in all_cards if not c["meta"].get("dry") and not c["meta"].get("variant_of")
                 and not self.v2.uncurated_upload(c["key"], c["meta"])]
        counts = {k: 0 for k in ("reproduced", "partial", "failed", "skipped", "running", "queued", "error")}
        tiers = {"A": 0, "B": 0, "C": 0}
        claims = {"supported": 0, "not_supported": 0, "tie": 0, "not_measured": 0}
        ies_v = {k: 0 for k in ("advantage", "parity", "disadvantage", "mixed", "not_applicable")}
        ies_a = {"yes": 0, "adapted": 0, "no": 0}
        cats = {}
        wall = tok = 0.0
        last = ""
        demo = False
        for c in cards:
            counts[c["final"]] = counts.get(c["final"], 0) + 1
            if c["final"] == "reproduced" and c["best"] and c["best"].get("tier") in tiers:
                tiers[c["best"]["tier"]] += 1
            for k in claims:
                claims[k] += c["claims"].get(k, 0)
            iv, ia = c["ies134"].get("verdict"), c["ies134"].get("applicable")
            if iv in ies_v:
                ies_v[iv] += 1
            if ia in ies_a:
                ies_a[ia] += 1
            if c.get("category"):
                cats[c["category"]] = cats.get(c["category"], 0) + 1
            wall += c["agent_s"]
            tok += c["tokens"]
            last = max(last, c.get("updated") or "")
            demo = demo or bool(c["meta"].get("demo"))
        processed = sum(counts[k] for k in FINAL_STATES)  # pipeline errors are neither processed nor attempted
        denom = processed - counts["skipped"]
        ies_running = sum(1 for c in cards if c["ies134"].get("running"))
        jobs = self.jobs()
        active_jobs = sum(1 for j in jobs if j.get("state") in ("queued", "running"))
        # activity feed
        acts = []
        for c in cards:
            st = self.status(c["key"]) or (self.summary(c["key"]) or {})
            for e in (st.get("events") or [])[-15:]:
                acts.append({"t": e.get("t"), "text": e.get("text"), "key": c["key"], "label": c["meta"].get("label")})
        acts.sort(key=lambda e: e.get("t") or "", reverse=True)
        sync = common.jload(self.root / "sync_state.json") or None
        return {
            "total": len(cards), "processed": processed, "counts": counts, "tiers": tiers,
            "pass_rate": (counts["reproduced"] / denom) if denom else None,
            "pass_rate_incl_partial": ((counts["reproduced"] + counts["partial"]) / denom) if denom else None,
            "attempted": denom,
            "claims": claims, "ies134": {"verdicts": ies_v, "applicable": ies_a, "done": sum(ies_v.values())},
            "categories": cats,
            "agent_hours": round(wall / 3600, 2), "tokens": int(tok),
            "active": {"papers": counts["running"] + sum(1 for c in cards if c["ies134"].get("running") and c["final"] != "running"),
                       "jobs": active_jobs, "ies_running": ies_running},
            "dry": len(all_cards) - len(cards),
            "formula": "复现成功率 = 复现成功 / (复现成功 + 部分复现 + 未复现)；不含暂缓、进行中、排队中和流程出错",
            "last_update": last or None, "activity": acts[:40], "demo": demo, "sync": sync,
            "compute_mode": self.cfg["compute"]["mode"],
        }

    def compare(self):
        rows = []
        ovs = self.v2.claim_overrides()  # same source as the card counts (apply_claim_overrides) and the paper page
        for c in self.cards():
            if c["meta"].get("dry") or c["meta"].get("variant_of") or self.v2.uncurated_upload(c["key"], c["meta"]) \
                    or (not c["best"] and not c["ies134"].get("verdict")):
                continue
            summ = self.detail(c["key"])
            ies = summ.get("ies134") or {}
            paper = summ.get("paper") or {}
            claims = []
            ov = ovs.get(c["key"]) or {}
            for x in summ.get("claims") or []:
                if isinstance(x, dict):
                    y = {k: x.get(k) for k in ("id", "statement", "metric", "paper", "ours", "verdict", "ratio")}
                    o = ov.get(y["id"])
                    if isinstance(o, dict) and o.get("verdict"):
                        y["verdict_raw"], y["verdict"], y["override_zh"] = y["verdict"], o["verdict"], o.get("reason_zh")
                    claims.append(y)
            cases = ies.get("cases") or {}
            base = cases.get("base") or cases.get("original_base") or next((v for v in cases.values() if isinstance(v, dict)), {}) or {}
            ent = lambda k: base.get(k) if isinstance(base.get(k), dict) else {}  # noqa: E731
            prop, newton, bp = ent("proposed"), ent("iescore_newton"), ent("baseline_paper")
            tp, tn = _f(prop.get("time_s")), _f(newton.get("time_s"))
            rows.append({
                "key": c["key"], "label": c["meta"].get("label"), "title": c["meta"].get("title"),
                "year": c["meta"].get("year"), "cites": c["meta"].get("cites"),
                "method": paper.get("method_zh") or c.get("method_zh"), "category": c.get("category"),
                "carriers": c.get("carriers") or ies.get("carriers") or [],
                "final": c["final"], "label_zh": c["label_zh"], "tier": (c["best"] or {}).get("tier"),
                "tier_label": TIER_LABEL.get((c["best"] or {}).get("tier"), ""),
                "score": (c["best"] or {}).get("score"), "n_ok": (c["best"] or {}).get("n_ok"), "n": (c["best"] or {}).get("n"),
                "claims": claims,
                "ies134": {"verdict": ies.get("verdict"), "applicable": ies.get("applicable"),
                           "carriers": ies.get("carriers") or [],
                           "adaptations": ies.get("adaptations") or [],
                           "strengths_zh": ies.get("strengths_zh") or [], "weaknesses_zh": ies.get("weaknesses_zh") or [],
                           "summary_zh": ies.get("summary_zh"),
                           "base": {"proposed": prop, "baseline_paper": bp, "iescore_newton": newton},
                           "speedup_vs_newton": (tn / tp) if (tp and tn) else None},
            })
        return rows


# =============================================================================================
# Jobs
# =============================================================================================
JOB_PIPELINE = [
    ("parse", "解析论文与附件"), ("stage", "登记论文"), ("dispatch", "派发任务"), ("prep", "读论文 · 设隐藏目标"),
    ("A", "盲复现"), ("B", "参考目标"), ("C", "补充条件"), ("IES134", "工程迁移（IES134）"), ("done", "完成"),
]


def job_view(store: Store, job: dict):
    job = dict(job)
    steps = {s["name"]: s for s in job.get("steps") or []}
    key = job.get("key")
    st = store.status(key) if key and common.safe_key(key) else {}
    pipe = []
    for name, label in JOB_PIPELINE[:3]:
        s = steps.get(name) or {}
        pipe.append({"name": name, "label_zh": label, "state": s.get("state", "pending"), "detail": s.get("detail"),
                     "started": s.get("started"), "ended": s.get("ended")})
    track = steps.get("track") or {}
    hist = st.get("history") or []
    stage, state = st.get("stage") or "", st.get("state")
    running = state == "running"
    errored = state in ERROR_STATES
    err_line = _first_line(st.get("error")) or ("prep 未产出隐藏目标" if state in ("prep_failed", "prep_error") else "编排器内部错误")
    best = st.get("best") or {}
    reproduced_at = next((h["tier"] for h in hist if h.get("verdict") == "reproduced"), None)

    def add(name, label, s, detail=None):
        pipe.append({"name": name, "label_zh": label, "state": s, "detail": detail})

    # prep
    if st.get("prep_done"):
        f = st.get("feasibility")
        add("prep", JOB_PIPELINE[3][1], "done", f"可行性 {f}，隐藏目标 {st.get('n_targets')} 个" if f is not None else None)
    elif state in ("prep_failed", "prep_error"):
        add("prep", JOB_PIPELINE[3][1], "failed", "prep 未产出隐藏目标")
    elif running and stage == "prep":
        add("prep", JOB_PIPELINE[3][1], "running", "Agent 正在通读全文")
    else:
        add("prep", JOB_PIPELINE[3][1], "pending")
    order = "ABC"
    for i, tier in enumerate(order):
        label = dict(JOB_PIPELINE)[tier]
        hs = [h for h in hist if h.get("tier") == tier]
        det = " · ".join(f"{h['tag']} {round((h.get('score') or 0) * 100)}%" for h in hs) or None
        if running and stage == f"tier {tier}":
            add(tier, label, "running", (det + " · " if det else "") + f"{st.get('round')} 进行中")
        elif state == "error" and stage == f"tier {tier}":
            add(tier, label, "failed", (det + " · " if det else "") + f"{st.get('round') or ''} 出错：{err_line}")
        elif hs:
            add(tier, label, "done", det)
        elif reproduced_at and order.index(reproduced_at) < i:
            add(tier, label, "skipped", f"已在 {reproduced_at} 层复现，无需此层")
        elif (stage == "done" and state == "skipped") or state in ("prep_failed", "prep_error"):
            add(tier, label, "skipped")
        else:
            add(tier, label, "pending")
    ies_state = st.get("ies_state") or ""
    appl_zh = {"yes": "直接适用", "adapted": "修改后适用", "no": "不适用"}
    if running and stage == "IES134":
        add("IES134", "工程迁移（IES134）", "running", "迁移到 IES134，与同类基准方法在相同工况下比较")
    elif state == "error" and stage == "IES134":
        add("IES134", "工程迁移（IES134）", "failed", err_line)
    elif ies_state == "done":
        add("IES134", "工程迁移（IES134）", "done", appl_zh.get(st.get("ies_applicable"), st.get("ies_applicable")))
    elif ies_state.startswith("skipped") or (stage == "done" and state in ("skipped", "failed")) or state in ("prep_failed", "prep_error"):
        add("IES134", "工程迁移（IES134）", "skipped", "未复现，未开展迁移" if ies_state.startswith("skipped") else None)
    elif ies_state == "failed":
        add("IES134", "工程迁移（IES134）", "failed", "迁移未产出结果")
    else:
        add("IES134", "工程迁移（IES134）", "pending")
    if errored:
        add("done", "完成", "failed", err_line)
    elif stage == "done":
        final = store.final_state(st)
        add("done", "完成", "done", store.label_zh(final, best))
    elif job.get("state") == "done" and job.get("dry"):
        add("done", "完成", "done", "dry 模式：仅记录步骤")
    elif track.get("state") == "failed":
        add("done", "完成", "failed", track.get("detail"))
    else:
        add("done", "完成", "pending")
    # a failed job step marks the following pipeline step context
    if job.get("state") == "stopped":  # the orchestrator was ended by the user: nothing is running any more
        for p in pipe:
            if p.get("state") == "running":
                p["state"] = "stopped"
    job["pipeline"] = pipe
    job.pop("owner", None)
    if key and st:
        job["paper"] = {"key": key, "stage": stage, "state": state, "best": best, "history": hist,
                        "events": (st.get("events") or [])[-80:], "final": store.final_state(st),
                        "label_zh": store.label_zh(store.final_state(st), best)}
    job["paper_ready"] = bool(key and (store.papers_dir / key).is_dir())
    pk = dict(job.get("package") or {})
    pk["can"] = jobpkg.can_build(store.cfg, job, store.final_state(st) if st else None) is None
    if pk.get("state") == "ready":
        pk["url"] = f"/api/jobs/{job['id']}/package.zip"
    pk.pop("error", None) if pk.get("state") != "failed" else None
    job["package"] = pk
    job["log"] = (job.get("log") or [])[-120:]
    return job


# =============================================================================================
# HTTP
# =============================================================================================
CODE_EXT = {".py", ".m", ".jl", ".ipynb", ".json", ".csv", ".md", ".txt", ".yaml", ".yml", ".r"}
CODE_SHOW = {".py", ".m", ".jl", ".r"}


def paper_code(zpath, f=None):
    """Code files of a paper's download package: the reproduction's own code/ folders (round and IES134 migration),
    never the bundled IES134 kit.  With f: that file's text (<= 400 kB)."""
    import zipfile
    if zpath is None:
        raise ApiError(404, "该论文没有可查看的代码")
    try:
        z = zipfile.ZipFile(zpath)
    except (OSError, zipfile.BadZipFile):
        raise ApiError(404, "该论文没有可查看的代码")
    with z:
        names = []
        for i in z.infolist():
            n = i.filename
            parts = n.split("/")
            if i.is_dir() or "/kit/" in n or "/method/" in n or "code" not in parts[1:-1] or Path(n).suffix.lower() not in CODE_SHOW:
                continue
            names.append({"path": "/".join(parts[1:]), "size": i.file_size, "stage": {"ies134": "ies134", "refined": "refined"}.get(parts[1], "repro")})
        if not f:
            return {"files": names}
        hit = next((i for i in z.infolist() if "/".join(i.filename.split("/")[1:]) == f and any(x["path"] == f for x in names)), None)
        if hit is None:
            raise ApiError(404, "文件不存在")
        if hit.file_size > 400_000:
            raise ApiError(413, "文件过大，请下载资料包查看")
        return {"path": f, "text": z.read(hit).decode("utf-8", errors="replace")}


class Handler(BaseHTTPRequestHandler):
    server_version = "P2EStudio/" + VERSION
    protocol_version = "HTTP/1.1"
    timeout = 120  # idle keep-alive / slow clients must not hold a thread forever

    @property
    def store(self) -> Store:
        return self.server.store  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # concise access log
        if os.environ.get("AI4R_WEB_QUIET"):
            return
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # ---- responses -------------------------------------------------------------------------
    def _send(self, code, body: bytes, ctype, cache="no-cache", extra=None):
        packed = False
        if code == 200 and re.match(r"text/|application/(json|javascript)|image/svg", ctype) and PACKED.match(urllib.parse.urlsplit(self.path).path):
            extra = dict(extra or {}, Vary="Accept-Encoding")
            if len(body) > 1400 and takes_gzip(self.headers.get("Accept-Encoding")):
                body, packed = pack(body), True
        self.send_response(code)
        if packed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if getattr(self, "_new_vid", None):
            self.send_header("Set-Cookie", history.cookie_header(self._new_vid, self._https()))
            self._new_vid = None
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, obj, code=200):
        body = json.dumps(_finite(obj), ensure_ascii=False, default=str, allow_nan=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8", "no-cache, no-store")

    def json_cached(self, ck, obj):
        body = json.dumps(_finite(obj), ensure_ascii=False, default=str, allow_nan=False).encode("utf-8")
        if ck:
            self.server.cache_body(ck, body)
        self._send(200, body, "application/json; charset=utf-8", "no-cache, no-store")

    def error_json(self, code, msg, **extra):
        self.json({"error": msg, "code": code, **extra}, code)

    def send_error(self, code, message=None, explain=None):  # stdlib errors (bad request line, 501...) as JSON
        self.close_connection = True
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        try:
            if not getattr(self, "command", None):
                self.command = "GET"
            self.error_json(code, message or phrase)
        except Exception:  # noqa: BLE001
            pass

    # ---- dispatch --------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self.close_connection = True
        self.error_json(405, "不支持的方法")

    do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = do_PUT

    # ---- request guards ----------------------------------------------------------------------
    def _check_post_origin(self):
        """Block cross-site POSTs (multipart/text-plain are CORS-simple, so no preflight protects them) and
        DNS rebinding: the Host must be a loopback name or the configured bind host, and a present Origin
        must point at that same Host."""
        host = (self.headers.get("Host") or "").strip().lower()
        hname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        allowed = self.server.allowed_hosts  # type: ignore[attr-defined]
        if allowed is not None and hname not in allowed:
            raise ApiError(403, "拒绝：请求的 Host 不受信任")
        origin = self.headers.get("Origin")
        if origin is not None:
            o = urllib.parse.urlsplit(origin.strip())
            if o.scheme not in ("http", "https") or (o.netloc or "").lower() != host:
                raise ApiError(403, "拒绝：跨站请求")

    # ---- visitor id (history and job control, see history.py) --------------------------------------------------
    def _https(self):
        return (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https"

    def owner(self, create=False):
        """Owner hash of this browser's visitor id; with create, a new id is issued (Set-Cookie on this response)."""
        tok = history.token_from_cookie(self.headers.get("Cookie")) or getattr(self, "_new_vid", None)
        if not tok and create:
            tok = self._new_vid = history.new_token()
        return history.owner_of(tok) if tok else None

    def can_control(self, job):
        return history.controllable(job, self.owner(), self.is_internal())

    def _guard(self, job, what="操作"):
        """Actions on a job are taken only by the browser that submitted it and by the server machine itself; jobs with
        no recorded owner (older jobs, featured cases) only from the server machine (history.controllable)."""
        if job and not self.can_control(job):
            raise ApiError(403, f"只有提交该任务的访客可以{what}")

    def _dispatch(self, method):
        self._new_vid = None  # one handler serves several requests on a keep-alive connection
        try:
            u = urllib.parse.urlsplit(self.path)
            raw_path = u.path
            if method == "GET" and raw_path.startswith("/api/"):
                return self.api_get(raw_path, urllib.parse.parse_qs(u.query))
            if method == "POST" and raw_path.startswith("/api/"):
                try:
                    self._check_post_origin()
                except ApiError:
                    self.close_connection = True  # the body is left unread
                    raise
                return self.api_post(raw_path)
            if method == "GET" and raw_path.startswith("/files/"):
                return self.serve_file(raw_path)
            if method == "GET":
                return self.serve_static(raw_path)
            self.close_connection = True
            raise ApiError(405, "不支持的方法")
        except ApiError as e:
            self.error_json(e.code, e.msg, **e.extra)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            try:
                self.error_json(500, "服务器内部错误")
            except Exception:
                pass

    # ---- API GET ---------------------------------------------------------------------------
    def api_get(self, path, q):
        s = self.store
        parts = [urllib.parse.unquote(p) for p in path.split("/")[2:] if p]
        # the heavy whole-library views come from a cache that _warm_views refreshes every 20 s.  The key holds only
        # whitelisted query parameters (none of these views reads any today), so a cache-buster cannot add entries.
        ck = None
        if tuple(parts) in CACHED_VIEWS:
            keep = CACHED_VIEWS[tuple(parts)]
            ck = ("/".join(parts), repr(sorted((k, v) for k, v in q.items() if k in keep)))
        if ck and not self.headers.get("X-AI4R-Warm"):  # the warmer rebuilds; visitors keep getting the last copy
            body = self.server.cached_body(ck)
            if body is not None:
                return self._send(200, body, "application/json; charset=utf-8", "no-cache, no-store")
        if parts == ["health"]:
            return self.json({"ok": True, "version": VERSION, "papers": len(s.keys()),
                              "compute_mode": s.cfg["compute"]["mode"], "mineru_mode": s.cfg["mineru"]["mode"],
                              "time": common.now()})
        if parts == ["config"]:
            m = s.cfg.get("models") or {}
            avail = []
            for x in m.get("available", []):
                x = dict(x)
                x["platform_key"] = x.get("provider") not in ("codex", "custom") and bool(common.platform_key(s.cfg, x.get("id"), self.is_internal()))
                x["needs_key"] = x.get("provider") != "codex" and not x["platform_key"]
                x.pop("search", None)  # the composer no longer advertises a per-model web search
                if x.get("beta"):
                    x["usable"] = self.is_internal()  # internal beta: shown, but selectable only on the group's machine
                x.setdefault("base_url", None)
                x["custom"] = x.get("provider") == "custom"
                avail.append(x)
            eff = m.get("effort_code") or "medium"
            return self.json({"models": avail, "vendors": m.get("vendors") or [], "internal": self.is_internal(),
                              "server_parse": common.server_parse_ok(s.cfg, self.is_internal()),
                              "default_model": m.get("default") or m.get("coder"),
                              "effort_code": eff, "effort_default": eff,
                              "efforts": [{"id": k, "label": jobrunner.EFFORT_ZH[k], "default": k == eff} for k in jobrunner.EFFORTS], "compute_mode": s.cfg["compute"]["mode"],
                              "compute_host": s.cfg["compute"].get("host"), "mineru_mode": s.cfg["mineru"]["mode"],
                              "mineru_host": s.cfg["mineru"].get("host"),
                              "mineru_api_model": s.cfg["mineru"].get("api_model") or "vlm",
                              "mineru_fallback": s.cfg["mineru"]["mode"] in jobrunner.SERVER_MINERU, "max_mb": s.cfg.get("upload", {}).get("max_mb", 300),
                              "tiers": {"A": 2, "B": 2, "C": "1+1"}})
        if parts == ["overview"]:
            return self.json_cached(ck, s.overview())
        if parts == ["papers"]:
            return self.json(s.cards())
        if len(parts) == 2 and parts[0] == "papers":
            if not common.safe_key(parts[1]):
                raise ApiError(404, "未找到该论文")
            # v1 view of the same public data: internal working notes and the agent brief are never published
            d = s.detail(parts[1])
            d["notes"], d["notes_figures"] = [], []
            d["reports"] = {k: v for k, v in (d.get("reports") or {}).items() if k != "brief.md"}
            return self.json(d)
        if parts == ["v2", "meta"]:
            return self.json(s.v2.meta())
        if parts == ["v2", "showcase"]:
            cards, current = [], {}
            for c in s.cards():
                current[c["key"]] = s.current_figures(c["key"])
                c.update(s.v2.card_fields(c["key"], c.get("final"), current=current[c["key"]], meta=c.get("meta")))
                s.v2.apply_common(c["key"], c.get("ies134"))
                cards.append(c)
            return self.json_cached(ck, s.v2.showcase(cards, current=current))
        if parts == ["v2", "papers"]:
            out = []
            for c in s.cards():
                c.update(s.v2.card_fields(c["key"], c.get("final"), current=s.current_figures(c["key"]), meta=c.get("meta")))
                s.v2.apply_common(c["key"], c.get("ies134"))
                s.v2.apply_claim_overrides(c["key"], c.get("claims"))
                out.append(c)
            return self.json_cached(ck, out)
        if len(parts) == 3 and parts[:2] == ["v2", "papers"]:
            if not common.safe_key(parts[2]):
                raise ApiError(404, "未找到该论文")
            d = s.detail(parts[2])
            cur_figs = s.current_figures(parts[2])
            d.update(s.v2.card_fields(parts[2], d.get("final"), current=cur_figs, meta=d.get("meta")))
            d["v2"] = s.v2.detail_fields(parts[2], current=cur_figs, base=(d.get("meta") or {}).get("variant_of"))
            # public site: internal working notes are never published (a new dict: the cached summary stays intact)
            d["notes"], d["notes_figures"] = [], []
            d["reports"] = {k: v for k, v in (d.get("reports") or {}).items() if k != "brief.md"}
            s.v2.apply_common(parts[2], d.get("ies134"))
            d["package"] = None if d.get("dup_of") else s.package(parts[2])
            return self.json(d)
        if len(parts) >= 4 and parts[:2] == ["v2", "papers"] and parts[3] == "code":
            # the code the agents wrote for this paper, read from its public download package (same exposure);
            # /code lists the files, /code/<path> returns one (path-based, so the static snapshot can hold it)
            if not common.safe_key(parts[2]) or s.package(parts[2]) is None:
                raise ApiError(404, "该论文没有可查看的代码")
            return self.json(paper_code(solveapi.package_file(s, "papers", parts[2]), "/".join(parts[4:]) or None))
        if parts == ["mcp", "bundle"]:  # MCP 接入 page: the downloadable server bundle, or null when none is built
            return self.json(solveapi.mcp_bundle_info(s))
        if parts == ["history"]:
            return self.json({"items": history.listing(self.server, self.owner(create=True), self.is_internal()),  # type: ignore[arg-type]
                              "readonly": False})
        if parts == ["solve"]:
            return self.json(solveapi.listing(s, self.owner(), self.is_internal()))
        if parts == ["cases"]:
            return self.json(solveapi.cases(s))
        if len(parts) == 2 and parts[0] == "cases":
            try:
                return self.json(solveapi.case(s, parts[1]))
            except solveapi.SolveError as e:
                raise ApiError(e.code, e.msg)
        if len(parts) >= 4 and parts[0] == "solve" and parts[2] == "file":
            return self.serve_solve_file(parts[1], "/".join(parts[3:]))
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "package.zip":
            j = self._job(parts[1])
            if not j.get("key") or (j.get("package") or {}).get("state") != "ready":
                raise ApiError(404, "资料包尚未生成")
            return self._send_zip(jobpkg.zip_path(self.store.root, j["id"], j["key"]), f"{j['key']}_result.zip", "资料包尚未生成")
        if len(parts) == 3 and parts[0] == "solve" and parts[2] == "result.zip":
            try:
                data = solveapi.result_zip(s, parts[1])
            except solveapi.SolveError as e:
                raise ApiError(e.code, e.msg)
            return self._send(200, data, "application/zip", "no-cache",
                              extra={"Content-Disposition": f'attachment; filename="{parts[1]}_result.zip"'})
        if len(parts) >= 4 and parts[0] == "solve" and parts[2] == "upload":  # a PDF the user handed in: inline preview for everyone
            try:
                _, data = solveapi.upload_file(s, parts[1], "/".join(parts[3:]))
            except solveapi.SolveError as e:
                raise ApiError(e.code, e.msg)
            return self._send(200, data, "application/pdf", "public, max-age=300",
                              extra={"Content-Disposition": "inline"})  # no CSP sandbox: it stops the browser's PDF viewer
        if len(parts) == 2 and parts[0] == "solve":
            try:
                j = common.jload(Path(s.root) / "solve" / parts[1] / "job.json") if solveapi.SID_RE.fullmatch(parts[1]) else None
                out = solveapi.view(s, parts[1], self.server.solve_alive(j) if j else None)  # type: ignore[attr-defined]
                out["mine"] = bool(j) and self.can_control(j)  # stop / follow-up controls are shown to the owner only
                out["user_stopped"] = (j or {}).get("user_stopped")
                return self.json(out)
            except solveapi.SolveError as e:
                raise ApiError(e.code, e.msg)
        if parts == ["compare"]:
            return self.json_cached(ck, s.compare())
        if parts == ["supp-links"]:
            return self.json(s.supp_view())
        if parts == ["jobs"]:
            own, internal = self.owner(), self.is_internal()
            return self.json([job_view(s, j) for j in s.jobs() if internal or (own and j.get("owner") == own)][:50])
        if len(parts) == 2 and parts[0] == "jobs":
            j = self._job(parts[1])
            out = job_view(s, j)
            out["mine"] = self.can_control(j)
            out["alive"] = self.server.job_alive(j) if j.get("state") in history.JOB_RUNNING else None  # type: ignore[attr-defined]
            return self.json(out)
        raise ApiError(404, "接口不存在")

    def _job(self, jid):
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", jid or ""):
            raise ApiError(404, "未找到该任务")
        j = common.jload(self.store.uploads / jid / "job.json")
        if not j:
            raise ApiError(404, "未找到该任务")
        return j

    # ---- API POST --------------------------------------------------------------------------
    def api_post(self, path):
        parts = [p for p in path.split("/")[2:] if p]
        if parts == ["jobs"]:
            return self.create_job()
        if parts == ["history", "hide"]:
            return self.hide_history()
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "stop":
            return self.stop_job(parts[1])
        if len(parts) == 3 and parts[0] == "solve" and parts[2] == "stop":
            return self.stop_solve(parts[1])
        if len(parts) >= 3 and parts[0] == "solve" and solveapi.SID_RE.fullmatch(parts[1]):
            self._guard(common.jload(Path(self.store.root) / "solve" / parts[1] / "job.json"))
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "package":
            self._guard(self._job(parts[1]))
        if parts and parts[0] == "solve":
            try:
                if parts == ["solve"]:
                    return self.json(solveapi.create(self), 201)
                if len(parts) == 4 and parts[2] == "upload":
                    return self.json(solveapi.upload(self, parts[1], parts[3]))
                if len(parts) == 3 and parts[2] == "ask":
                    return self.json(solveapi.ask(self, parts[1]), 201)
                if len(parts) == 3 and parts[2] in ("continue", "retry", "reproduce"):
                    body = {}
                    if self._content_length() > 0:
                        body, _ = solveapi.multipart(self, 1 << 16)
                    if parts[2] == "continue":
                        return self.json(solveapi.cont(self, parts[1], bool(body.get("skip"))))
                    if parts[2] == "retry":
                        return self.json(solveapi.retry(self, parts[1]))
                    return self.json(solveapi.reproduce(self, parts[1], str(body.get("item") or "")))
            except solveapi.SolveError as e:
                raise ApiError(e.code, e.msg)
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "package":
            j = self._job(parts[1])
            st = self.store.status(j.get("key")) if j.get("key") and common.safe_key(j["key"]) else {}
            why = jobpkg.can_build(self.store.cfg, j, self.store.final_state(st) if st else None)
            if why:
                raise ApiError(409, why)
            jobpkg.start(self.store.root, self.store.cfg, j["id"], j, extra_secrets=[self.server.agent_key_of(j["id"])])  # type: ignore[attr-defined]
            return self.json({"ok": True, "job": job_view(self.store, self._job(parts[1]))}, 202)
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "retry":
            new_key = self._retry_key()
            jid = self._job(parts[1])["id"]
            self._guard(self._job(jid))
            with self.server.job_lock(jid):  # type: ignore[attr-defined]
                j = self._job(jid)
                steps = j.get("steps") or []
                if j.get("state") == "done":
                    raise ApiError(409, "任务已完成，无需重试")
                if j.get("state") in ("running", "queued") and self.server.job_alive(j):  # type: ignore[attr-defined]
                    raise ApiError(409, "任务仍在运行，无需重试")
                failed = next((st["name"] for st in steps if st.get("state") in ("failed", "stopped")), None)
                step = failed or next((st["name"] for st in steps if st.get("state") != "done"), None) or "track"
                if j.get("state") == "stopped" and step == "track":
                    step = "dispatch"  # the orchestrator was ended: start it again (it resumes the paper's run)
                if j.get("agent_key_hint") == "平台提供":  # a retry on the platform key runs the agents again: one quota unit
                    why = common.platform_quota_take(self.store.root, self.store.cfg, "repro_retry")
                    if why:
                        raise ApiError(429, why)
                if new_key:
                    self.server.set_mineru_key(jid, new_key)  # type: ignore[attr-defined]
                jobrunner.mark_retry(self.store.root, jid, step, jobrunner.mask_key(new_key) if new_key else None)
                self.server.launch_job(jid, step)  # type: ignore[attr-defined]
            return self.json({"job_id": jid, "from_step": step})
        raise ApiError(404, "接口不存在")

    def _small_json(self):
        n = self._content_length()
        if n > 1 << 14:
            self.close_connection = True
            raise ApiError(413, "请求体过大")
        return self.rfile.read(n) if n else b""

    def hide_history(self):
        try:
            kind, ident = history.parse_hide(self._small_json())
        except history.HistoryError as e:
            raise ApiError(e.code, e.msg)
        own, internal = self.owner(), self.is_internal()
        base = Path(self.store.root) / ("solve" if kind == "solve" else "uploads") / ident
        j = common.jload(base / "job.json")
        if not isinstance(j, dict) or not history.visible(j, own, internal):
            raise ApiError(404, "未找到该记录")
        try:
            history.hide(self.store.root, own, kind, ident)
        except history.HistoryError as e:
            raise ApiError(e.code, e.msg)
        return self.json({"ok": True})

    def stop_solve(self, sid):
        self._drain_body()
        try:
            solveapi.jdir(self.store, sid)
        except solveapi.SolveError as e:
            raise ApiError(e.code, e.msg)
        with self.server.job_lock("solve:" + sid):  # type: ignore[attr-defined]
            j = common.jload(Path(self.store.root) / "solve" / sid / "job.json") or {}
            if not self.can_control(j):
                raise ApiError(403, "只有提交该任务的访客可以停止它")
            if j.get("state") not in history.SOLVE_RUNNING:
                raise ApiError(409, "任务当前没有在运行")
            j = history.stop_solve(self.server, sid, j)
        return self.json({"ok": True, "state": j.get("state")})

    def stop_job(self, jid):
        self._drain_body()
        jid = self._job(jid)["id"]
        with self.server.job_lock(jid):  # type: ignore[attr-defined]
            j = self._job(jid)
            if not self.can_control(j):
                raise ApiError(403, "只有提交该任务的访客可以停止它")
            if j.get("state") not in history.JOB_RUNNING:
                raise ApiError(409, "任务当前没有在运行")
            j = history.stop_job(self.server, jid, j)
        return self.json({"ok": True, "state": j.get("state")})

    def is_internal(self):
        """A request made on the server machine itself (loopback, no reverse-proxy headers): the group's own use.
        Internal-beta models (models.available[].beta, e.g. Codex on the group's server login) are offered only here."""
        ip = (self.client_address or ("",))[0]
        proxied = any(self.headers.get(h) for h in ("X-Forwarded-For", "X-Real-IP", "Forwarded", "CF-Connecting-IP"))
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and not proxied

    @staticmethod
    def _check_agent_key(key):
        key = (key or "").strip()
        if key and (len(key) > 4096 or not re.fullmatch(r"[\x21-\x7e]+", key)):
            raise ApiError(400, "API Key 格式不正确（应为一串不含空格的字符）")
        return key

    @staticmethod
    def _check_mineru_key(key):
        key = (key or "").strip()
        if key and (len(key) > 4096 or not re.fullmatch(r"[\x21-\x7e]+", key)):
            raise ApiError(400, "MinerU API Key 格式不正确（应为一串不含空格的字符）")
        return key

    def _retry_key(self):
        """Optional JSON body {"mineru_key": "..."} of a retry request; anything else is drained."""
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            self._drain_body()
            return ""
        n = self._content_length()
        if n > 1 << 16:
            self.close_connection = True
            raise ApiError(413, "请求体过大")
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "请求体不是有效的 JSON")
        return self._check_mineru_key(body.get("mineru_key") if isinstance(body, dict) else "")

    def _content_length(self):
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self.close_connection = True
            raise ApiError(411, "不支持分块上传：请提供 Content-Length")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            raise ApiError(400, "Content-Length 无效")
        if n < 0:
            self.close_connection = True
            raise ApiError(400, "Content-Length 无效")
        return n

    def _drain_body(self, limit=1 << 16):
        n = self._content_length()
        if n > limit:
            self.close_connection = True
        elif n:
            self.rfile.read(n)

    @staticmethod
    def _hdr(v):
        """Header value: url-encoded (what the frontend sends) or raw UTF-8 that http.client decoded as latin-1."""
        v = v or ""
        if not v.isascii():
            v = v.encode("latin-1", "ignore").decode("utf-8", "replace")
        else:
            v = urllib.parse.unquote(v)
        return v

    def create_job(self):
        s = self.store
        max_bytes = int(s.cfg.get("upload", {}).get("max_mb", 300)) * 1024 * 1024
        n = self._content_length()
        if n <= 0:
            self.close_connection = True
            raise ApiError(400, "请求体为空：请附上论文 PDF")
        if n > max_bytes + 1024 * 64:
            self.close_connection = True  # the body is not read
            raise ApiError(413, f"上传内容过大（上限 {max_bytes // 1048576} MB，可压缩后上传）")
        body = self.rfile.read(n)
        ctype = self.headers.get("Content-Type") or ""
        fields, files = {}, []
        if ctype.lower().startswith("multipart/form-data"):
            msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
                b"Content-Type: " + ctype.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
            if not msg.is_multipart():
                raise ApiError(400, "无法解析上传内容")
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                fn = part.get_filename()
                payload = part.get_payload(decode=True) or b""
                if name in ("mineru_key", "agent_key"):  # never stored as a file, whatever the part says
                    fields[name] = payload.decode("utf-8", errors="replace")
                elif fn is not None or name in ("file", "files"):
                    files.append((fn or "paper.pdf", payload))
                elif name:
                    fields[name] = payload.decode("utf-8", errors="replace")
        else:
            fields["prompt"] = self._hdr(self.headers.get("X-Prompt"))
            fields["model"] = self._hdr(self.headers.get("X-Model"))
            fields["rounds"] = self._hdr(self.headers.get("X-Rounds"))
            files.append((self._hdr(self.headers.get("X-Filename")) or "paper.pdf", body))
        files = [(f, d) for f, d in files if d or f]
        if not files or not any(d for _, d in files):
            raise ApiError(400, "没有收到文件：请拖入论文 PDF（可同时附加数据或压缩包）")
        try:
            uploads.plan(files, fields.get("main"))  # validate before a job id is spent
        except uploads.UploadError as e:
            raise ApiError(e.code, e.msg)
        models = {m["id"]: m for m in (s.cfg.get("models") or {}).get("available", [])}
        model = (fields.get("model") or "").strip() or (s.cfg.get("models") or {}).get("default") or ""
        if model and models and model not in models:
            raise ApiError(400, "未知模型")
        mdl = models.get(model) or {}
        if mdl.get("beta") and not self.is_internal():
            raise ApiError(403, f"{mdl.get('label', model)} 只在本地部署时可用（使用本机已登录的 Codex CLI），网页版请选择填写自己 API Key 的模型")
        agent_key = self._check_agent_key(fields.pop("agent_key", ""))
        agent_base_url = agent_model = None
        platform_used = False
        if mdl and mdl.get("provider") != "codex":
            if not agent_key:
                pk = common.platform_key(s.cfg, model, self.is_internal()) if mdl.get("provider") != "custom" else None
                if not pk:
                    raise ApiError(400, f"请填写 {mdl.get('label', model)} 的 API Key")
                agent_key, platform_used = pk, True  # the quota is taken below, once every other check has passed
            agent_model = (fields.get("agent_model") or "").strip() or None  # optional override of the default model name
            if platform_used:
                agent_model = None  # the platform key runs only its configured model
            if agent_model and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", agent_model):
                raise ApiError(400, "模型名称格式不正确")
            if mdl.get("provider") == "custom":
                agent_base_url = (fields.get("agent_base_url") or "").strip()
                if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?", agent_base_url or ""):
                    raise ApiError(400, "接口地址应为 https:// 开头的网址")
                if not agent_model:
                    raise ApiError(400, "请填写模型名称")
        elif mdl and not mdl.get("configured"):
            raise ApiError(400, f"{mdl.get('label', model)} 暂不可用，请选择其他模型")
        effort = (fields.get("effort") or "").strip() or None
        if effort and effort not in jobrunner.EFFORTS:
            raise ApiError(400, "推理强度无效")
        prompt = (fields.get("prompt") or "").strip()[:8000]
        # the user's own MinerU API key: kept in server memory for this job only (env of its runner), never on disk
        mineru_key = self._check_mineru_key(fields.pop("mineru_key", ""))
        server_parse = common.server_parse_ok(s.cfg, self.is_internal())
        if not mineru_key and not server_parse:
            try:
                mi, ents = uploads.plan(files, fields.get("main"))
            except uploads.UploadError as e:
                raise ApiError(e.code, e.msg)
            if mi is not None and next((e["ext"] for e in ents if e["i"] == mi), "") == ".pdf":
                raise ApiError(400, "PDF 需要解析为文本：请在「PDF 解析」中填写自己的 MinerU API Key（mineru.net 可免费申请），或改为上传 Markdown / LaTeX / Word")
        rounds = None
        if (fields.get("rounds") or "").strip():
            try:
                raw = json.loads(fields["rounds"])
                lim = {"A": 5, "B": 5, "C": 5, "Cb": 2}
                rounds = {k: int(raw.get(k, d)) for k, d in (("A", 2), ("B", 2), ("C", 1), ("Cb", 1))}
                if any(not (0 <= rounds[k] <= lim[k]) for k in rounds) or rounds["A"] + rounds["B"] + rounds["C"] == 0:
                    raise ValueError
            except Exception:
                raise ApiError(400, "复现轮数设置无效（A/B/C 为 0–5，追加为 0–2，至少保留一层）")
        if platform_used:  # taken only now, after every check: a malformed request does not use up the day's quota
            why = common.platform_quota_take(s.root, s.cfg, "repro")
            if why:
                raise ApiError(429, why)
        try:
            for _ in range(5):
                jid = time.strftime("%y%m%d%H%M%S") + secrets.token_hex(3)
                try:
                    job = jobrunner.create_job(s.root, jid, None, None, prompt, model, s.cfg, rounds=rounds,
                                               files=files, main=fields.get("main"),
                                               mineru_key_hint=jobrunner.mask_key(mineru_key), effort=effort,
                                               agent_base_url=agent_base_url, agent_model=agent_model,
                                               agent_key_hint=("平台提供" if platform_used else jobrunner.mask_key(agent_key)) if agent_key else None,
                                               server_parse=server_parse, owner=self.owner(create=True))
                    break
                except FileExistsError:
                    continue
                except uploads.UploadError as e:
                    raise ApiError(e.code, e.msg)
            else:
                raise ApiError(500, "无法分配任务编号，请重试")
        except Exception:
            if platform_used:
                common.platform_quota_refund(s.root, "repro")  # a request that never became a job costs nothing
            raise
        if mineru_key:
            self.server.set_mineru_key(jid, mineru_key)  # type: ignore[attr-defined]
        if agent_key:
            self.server.set_agent_key(jid, agent_key)  # type: ignore[attr-defined]
        self.server.launch_job(jid, None)  # type: ignore[attr-defined]
        return self.json({"job_id": jid, "job": job_view(s, job)}, 201)

    # ---- files -----------------------------------------------------------------------------
    def serve_file(self, raw_path):
        parts = raw_path.split("/")[2:]
        if len(parts) == 2 and parts[1] == "package.zip":
            return self.serve_package("papers", urllib.parse.unquote(parts[0]))
        if len(parts) == 3 and parts[0] == "_cases" and parts[2] == "package.zip":
            return self.serve_package("cases", urllib.parse.unquote(parts[1]))
        if len(parts) == 4 and parts[0] == "_cases" and parts[2] == "sim":  # 仿真验证 figures of a featured case
            p = solveapi.sim_figure_file(self.store, urllib.parse.unquote(parts[1]), urllib.parse.unquote(parts[3]))
            if p is None:
                raise ApiError(404, "文件不存在")
            return self._send(200, p.read_bytes(), "image/png", "public, max-age=120",
                              extra={"Content-Security-Policy": FILE_CSP})
        if len(parts) == 2 and parts[0] == "_mcp":
            if parts[1] != solveapi.MCP_BUNDLE_NAME:
                raise ApiError(404, "文件不存在")
            p = solveapi.mcp_bundle_file(self.store)
            if p is None:
                raise ApiError(404, "MCP 服务包尚未发布")
            return self._send_zip(p, solveapi.MCP_BUNDLE_NAME, "MCP 服务包尚未发布")
        if len(parts) < 2:
            raise ApiError(404, "文件不存在")
        key = urllib.parse.unquote(parts[0])
        rel = urllib.parse.unquote("/".join(parts[1:]))
        if not common.safe_key(key) or "\x00" in rel or rel.startswith("/") or "\\" in rel:
            raise ApiError(404, "文件不存在")
        pdir = (self.store.papers_dir / key).resolve()
        try:
            target = (pdir / rel).resolve()
            relp = target.relative_to(pdir)
        except Exception:
            raise ApiError(404, "文件不存在")
        rp = relp.parts
        ext = target.suffix.lower()
        allowed = ext in FILE_EXT and (
            (len(rp) >= 4 and rp[0] == "rounds" and rp[2] == "figures") or
            (len(rp) == 3 and rp[0] == "rounds" and rp[2] in ("REPORT.md", "ASSUMPTIONS.md")) or
            (len(rp) >= 3 and rp[0] == "ies134" and rp[1] == "figures") or
            (len(rp) == 2 and rp[0] == "ies134" and ext == ".md") or
            (len(rp) == 3 and rp[0] == "refined" and rp[1] == "figures") or
            (len(rp) == 2 and rp[0] == "orig" and ext in (".png", ".jpg", ".jpeg")))  # v2: paired original figures
        if not allowed or "src" in rp or not target.is_file():
            raise ApiError(404, "文件不存在")
        # refuse symlinks anywhere below the paper dir (the resolve check already blocks escapes)
        cur = self.store.papers_dir / key
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                raise ApiError(404, "文件不存在")
        if rp[0] == "refined" and "refined/figures/" + target.stem not in {p["repro"].rsplit(".", 1)[0] for p in (self.store.v2.refined(key) or {}).get("pairs") or []}:
            raise ApiError(404, "文件不存在")  # only the charts on the display list
        try:
            data = target.read_bytes()
        except OSError:  # replaced by a new collection at this moment
            raise ApiError(404, "文件不存在")
        self._send(200, data, FILE_MIME.get(ext, "application/octet-stream"), "public, max-age=120",
                   extra={"Content-Security-Policy": FILE_CSP})

    def serve_package(self, kind, ident):
        """A prebuilt download package (zip) as an attachment.  Only ids that pass the strict pattern reach the
        file system, and only <store>/packages/<kind>/<id>.zip can be served.  No CSP sandbox: browsers block
        downloads from sandboxed responses."""
        if kind == "papers":
            ok = self.store.package(ident) is not None
        else:
            ok = solveapi.case_package(self.store, ident) is not None
        p = solveapi.package_file(self.store, kind, ident) if ok else None
        if p is None:
            raise ApiError(404, "该资料包不存在")
        return self._send_zip(p, solveapi.package_name(kind, ident), "该资料包不存在")  # ASCII name: the id passed [A-Za-z0-9_-]

    def _send_zip(self, p, name, missing_msg):
        """Stream a zip file as an attachment (no CSP sandbox: browsers block downloads from sandboxed responses)."""
        try:
            f = p.open("rb")
        except OSError:
            raise ApiError(404, missing_msg)
        with f:
            size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command == "HEAD":
                return
            left = size
            while left > 0:
                chunk = f.read(min(1048576, left))
                if not chunk:  # replaced or truncated while sending: the length is now wrong, end the connection
                    self.close_connection = True
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def serve_solve_file(self, sid, rel):
        try:
            target, data = solveapi.solve_file(self.store, sid, rel)
        except solveapi.SolveError as e:
            raise ApiError(e.code, e.msg)
        ext = target.suffix.lower()
        self._send(200, data, FILE_MIME.get(ext) or MIME.get(ext) or "text/plain; charset=utf-8", "public, max-age=60",
                   extra={"Content-Security-Policy": FILE_CSP})

    def serve_static(self, raw_path):
        rel = urllib.parse.unquote(raw_path).lstrip("/") or "index.html"
        base = STATIC.resolve()
        try:
            target = (base / rel).resolve()
            target.relative_to(base)
        except Exception:
            raise ApiError(404, "页面不存在")
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            raise ApiError(404, "页面不存在")
        ext = target.suffix.lower()
        self._send(200, target.read_bytes(), MIME.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream",
                   "no-cache")


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, store: Store, config_path=None):
        super().__init__(addr, Handler)
        self.store = store
        self.config_path = config_path
        self.procs = {}  # job id -> Popen of its job runner
        self._mineru_keys = {}  # job id -> the user's MinerU API key (memory only; lost on restart by design)
        self._agent_keys = {}   # job id -> the visitor's model API key (memory only; lost on restart by design)
        self._view_cache = {}   # heavy GET views -> (time, encoded JSON), see api_get
        self._locks = {}
        self._locks_guard = threading.Lock()
        bind = (addr[0] or "").strip("[]").lower()
        # a wildcard bind (LAN demo) accepts any Host; Origin must still match it
        self.allowed_hosts = None if bind in ("", "0.0.0.0", "::") else (LOOPBACK | {bind, f"[{bind}]"})

    def job_lock(self, jid):
        with self._locks_guard:
            return self._locks.setdefault(jid, threading.Lock())

    def job_alive(self, job):
        """Is the job runner of this job still alive?  Unknown (Windows, foreign process) -> judge by staleness."""
        p = self.procs.get(job.get("id"))
        if p is not None:
            return p.poll() is None
        alive = common.pid_alive(job.get("pid"))
        if alive is not None:
            return alive
        try:
            import datetime as _dt
            age = time.time() - _dt.datetime.fromisoformat(job.get("updated")).timestamp()
        except Exception:  # noqa: BLE001
            return False
        return age < 600

    VIEW_TTL_S = 90

    def cached_body(self, ck):
        with self._locks_guard:
            hit = self._view_cache.get(ck)
        return hit[1] if hit and time.time() - hit[0] < self.VIEW_TTL_S else None  # stale after 90 s without the warmer

    def cache_body(self, ck, body):
        with self._locks_guard:
            self._view_cache[ck] = (time.time(), body)

    def set_mineru_key(self, jid, key):
        with self._locks_guard:
            self._mineru_keys[jid] = key

    def set_agent_key(self, jid, key):
        with self._locks_guard:
            self._agent_keys[jid] = key

    def agent_key_of(self, jid):
        """The visitor's model key of a job (memory only), for scrubbing it from anything packed; '' when none."""
        with self._locks_guard:
            return self._agent_keys.get(jid) or ""

    def launch_job(self, jid, from_step):
        # the key travels only in the runner's environment; an inherited one is never passed on
        env = {k: v for k, v in os.environ.items() if k not in (jobrunner.KEY_ENV, jobrunner.AGENT_KEY_ENV)}
        env["PYTHONIOENCODING"] = "utf-8"
        with self._locks_guard:
            key = self._mineru_keys.get(jid)
            akey = self._agent_keys.get(jid)
        if key:
            env[jobrunner.KEY_ENV] = key
        if akey:
            env[jobrunner.AGENT_KEY_ENV] = akey
        cmd = [sys.executable, str(HERE / "jobrunner.py"), "--root", str(self.store.root), "--job", jid]
        if self.config_path:
            cmd += ["--config", str(self.config_path)]
        if from_step:
            cmd += ["--from-step", from_step]
        log = open(self.store.uploads / jid / "runner.log", "ab")
        p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             cwd=str(common.REPO), env=env, **_compat.group_kwargs())
        log.close()
        self.procs = {k: v for k, v in self.procs.items() if v.poll() is None}
        self.procs[jid] = p


    def solve_alive(self, job):
        p = self.procs.get("solve:" + str(job.get("id")))
        if p is not None:
            return p.poll() is None
        return common.pid_alive(job.get("pid"))  # None = unknown

    def set_solve_keys(self, sid, mineru_key=None, agent_key=None):
        with self._locks_guard:
            if mineru_key:
                self._mineru_keys["solve:" + sid] = mineru_key
            if agent_key:
                self._agent_keys["solve:" + sid] = agent_key

    def solve_agent_key(self, sid):
        with self._locks_guard:
            return self._agent_keys.get("solve:" + sid)

    def _solve_env(self, sid):
        """Environment of a solve run: the visitor's keys for this job only (memory -> child), nothing inherited."""
        env = {k: v for k, v in os.environ.items() if k not in (jobrunner.KEY_ENV, jobrunner.AGENT_KEY_ENV)}
        env["PYTHONIOENCODING"] = "utf-8"
        with self._locks_guard:
            mk, ak = self._mineru_keys.get("solve:" + sid), self._agent_keys.get("solve:" + sid)
        if mk:
            env[jobrunner.KEY_ENV] = mk
        if ak:
            env[jobrunner.AGENT_KEY_ENV] = ak
        return env

    def launch_turn(self, sid, n):
        env = self._solve_env(sid)
        cmd = [sys.executable, "-m", "studio.solve.turns", "--root", str(self.store.root), "--job", sid, "--turn", str(n)]
        if self.config_path:
            cmd += ["--config", str(self.config_path)]
        log = open(Path(self.store.root) / "solve" / sid / "runner.log", "ab")
        p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             cwd=str(common.REPO), env=env, **_compat.group_kwargs())
        log.close()
        self.procs = {k: v for k, v in self.procs.items() if v.poll() is None}
        self.procs["solve:" + sid] = p

    def launch_solve(self, sid, from_step):
        env = self._solve_env(sid)
        cmd = [sys.executable, "-m", "studio.solve.runner", "--root", str(self.store.root), "--job", sid]
        if self.config_path:
            cmd += ["--config", str(self.config_path)]
        if from_step:
            cmd += ["--from-step", from_step]
        log = open(Path(self.store.root) / "solve" / sid / "runner.log", "ab")
        p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             cwd=str(common.REPO), env=env, **_compat.group_kwargs())
        log.close()
        self.procs = {k: v for k, v in self.procs.items() if v.poll() is None}
        self.procs["solve:" + sid] = p


def make_server(root, port=8765, host="127.0.0.1", config=None):
    cfg = common.load_config(config)
    store = Store(Path(root), cfg)
    store.papers_dir.mkdir(parents=True, exist_ok=True)
    store.uploads.mkdir(parents=True, exist_ok=True)
    srv = StudioServer((host, port), store, cfg.get("_path"))
    return srv


def _warm_views(srv):
    """Keep the heavy whole-library views warm: rebuilt every 20 s by this thread (cache TTL 90 s), so visitors never wait for them."""
    import urllib.request as ur
    host = srv.server_address[0] if srv.server_address[0] not in ("0.0.0.0", "") else "127.0.0.1"
    base = f"http://{host}:{srv.server_address[1]}"
    while True:
        for u in ("/api/overview", "/api/v2/papers", "/api/v2/showcase", "/api/compare"):
            try:
                ur.urlopen(ur.Request(base + u, headers={"Accept": "application/json", "X-AI4R-Warm": "1"}), timeout=120).read()
            except Exception:  # noqa: BLE001 -- best effort
                pass
        time.sleep(20)


def main():
    ap = argparse.ArgumentParser(description="Paper-to-Engineering web server")
    ap.add_argument("--root", required=True, help="batch root (local mirror)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    _compat.ensure_utf8_mode()  # Windows: UTF-8 mode for this server and every job it starts
    srv = make_server(a.root, a.port, a.host, a.config)
    print(f"Paper-to-Engineering  http://{a.host}:{srv.server_address[1]}/v2/   root={srv.store.root}  compute={srv.store.cfg['compute']['mode']}", flush=True)
    threading.Thread(target=_warm_views, args=(srv,), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
