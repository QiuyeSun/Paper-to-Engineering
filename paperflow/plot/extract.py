"""Step 4a: an agent writes figure specs (figspec v1, STYLE only) from a paper's figure images, captions and the
paragraphs that mention them; the harness checks the specs against the paper and the target result packages and
renders them from OUR packages only.

    python -m paperflow.plot.extract index  --paper ID [--mineru-dir DIR] [--json]
    python -m paperflow.plot.extract run    --paper ID --targets TARGETS.json [--backend codex] [--model auto]
                                            [--effort low] [--timeout S] [--no-probe] [--label L] [--root DIR]
    python -m paperflow.plot.extract check  RUN_DIR                  # harness re-check against the pristine inputs
    python -m paperflow.plot.extract render RUN_DIR --targets TARGETS.json --out DIR [--formats pdf,png]
    python -m paperflow.plot.extract rerender EXAMPLE_DIR [--formats pdf,png] [--withhold TARGET/FIG=REASON ...]
                                            # re-render a committed example from pkgs/<dir> with the current code

The agent is reached only through providers.adapters (get_backend -> AgentBackend.run(AgentTask)); `--model auto`
resolves the Codex model with providers.probe.pick_codex_model over providers.yaml openai.codex_candidates (now
gpt-6.1-sol, reasoning effort low).  Commands of the session have no network; Codex's provider-side web tool and
image generation are switched off; view_image stays on (the agent must look at the figure images) and the audit
accepts it only for paths inside the sandbox.

One run (default root ~/.cache/ai4r/paperflow/figspec_runs, or $AI4R_FIGSPEC_ROOT):

    <run>/work/                  the agent's workdir (the only directory it may read or write besides tool installs)
        TASK.md                  the task text (TASK_TEXT below, frozen by TASK_TEXT_SHA256)
        figures/index.json       every figure of the paper: label, 1-based page, caption lines (verbatim MinerU),
                                 image files, and the paragraphs that mention it with their section heading
        figures/fig<N>/*.jpg     the MinerU images of figure N (nothing else of the paper: no full text, no tables)
        targets/<name>.json      one target = OUR result packages (names, what they hold, concepts present, steps,
                                 history) and their topology ids; never a value
        reference/concepts.json  the concept mapping listing, axis concepts and units
        schema/                  figspec.v1.schema.json
        tools/check_figspec.py   the checker; tools/figspec/ holds this file and the figspec validator (spec.py,
                                 mapping.py with its adapter-module registry removed, the mapping JSON files)
        out/                     <target>.figspec.json per target and inventory.json
    <run>/pristine/              the figure index and target files the harness checks against (denied to the agent)
    <run>/logs/, <run>/result/   agent logs, build record / copies of the outputs, checks, audit, run record (denied)

The literature pack, the repository (with the curated benchmarks and the hand-written reference specs under
paperflow/plot/examples/) and the result packages stay outside the sandbox: the builder refuses a root inside the
repository, then checks that no sandbox file equals a benchmark file or a reference spec and that no text file holds
a benchmark marker (paperflow.read.task.benchmark_markers).

Checks (check_outputs; the same code runs inside the sandbox as tools/check_figspec.py and in the harness against the
pristine copies): every spec passes paperflow.plot.spec.validate_spec (no numbers, schema, semantics); each figure's
source label / 1-based page / caption quote ([n] for a redacted number) match the figure index; selections use ids
of the target topology (routes joined by exactly one branch per step); steps fit the package; every gap (a package
the target lacks, a concept absent from the named package) is declared in the inventory, whose `reproducible` must
agree with the gaps; every figure of the index is in the inventory exactly once; no number in inventory text; the
element references of drawn text ("Source 1", "N19") are element ids of the target topology.

Rendering (render_run) draws every spec figure separately from the target packages with paperflow.plot.render (so a
figure that lacks data exits with MissingQuantity and is recorded as not reproducible, never filled), runs
paperflow.plot.check on each sidecar and writes index.json.  Package paths are recorded relative to the sidecar
(../../pkgs/<dir>), so the sidecars carry no machine paths.  rerender_example re-draws a committed example
(examples/<paper>/) from its committed specs and the packages placed at pkgs/<dir> with the current code, and updates
index.json (figures that are drawable but uninformative can be withheld with a reason).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
import warnings
from pathlib import Path

from .mapping import AXIS_CONCEPTS, MappingError, default_mapping
from .spec import SCHEMA_FILE, reference_confirmed, scan_text, validate_spec

HERE = Path(__file__).resolve().parent
EXTRACT_VERSION = "paperflow-plot-extract/1"
INDEX_SCHEMA = "paperflow-figspec-figures/v1"
TARGET_SCHEMA = "paperflow-figspec-target/v1"
INVENTORY_SCHEMA = "paperflow-figspec-inventory/v1"
CHECKS_SCHEMA = "paperflow-figspec-checks/v1"
EXAMPLE_SCHEMA = "paperflow-figspec-example/v1"
FIGURE_KINDS = ("result", "schematic", "flowchart", "illustration", "other")
REPRO = ("yes", "partly", "no")
TIME_AXES = ("time", "time_index", "scenario_parameter")
# open-access papers (CC BY 4.0) whose figure specs may be kept in the repository; every other paper is 'not-open'
OPEN_LICENCES = {"liu2016_barry": "CC-BY-4.0", "zhu2021_compressor": "CC-BY-4.0",
                 "lohmeier2020_pandapipes": "CC-BY-4.0", "boghetti2024_pydhn": "CC-BY-4.0"}
TOOL_ROOTS = ("/opt/homebrew", "/usr/local", "/Library/Developer/CommandLineTools")
SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Codex tools that bypass the command sandbox (provider web search, image generation) are off; view_image stays
CODEX_CONFIG = {"web_search": '"disabled"', "features.image_generation": "false"}
MAX_MENTIONS, MAX_MENTION_CHARS = 10, 3000

# ================================================================================================ text helpers
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_QUOTES = {ord("‘"): "'", ord("’"): "'", ord("“"): '"', ord("”"): '"'}
_NUMBER = r"[-+]?\d+(?:[.,:]\d+)*(?:[eE][-+]?\d+)?%?"
REDACT = "[n]"
_FIG_LABEL = re.compile(r"(?i)^\s*((?:fig(?:ure)?s?\.?|图)\s*([A-Z]?\.?\d+))")
_MENTION = re.compile(r"(?i)\b(?:fig(?:ure)?s?)\.?\s*((?:\d+\s*(?:\([a-z]\))?(?:\s*(?:,|and|&|to|-)\s*)?)+)")
_CAPTION_VERB = re.compile(r"(?i)^\s*(?:shows?|is|are|was|were|illustrates?|demonstrates?|presents?|depicts?|gives?|"
                           r"compares?|displays?|indicates?|plots?|reveals?|in|of|and|to)\b")


def norm(s) -> str:
    """NFKC, ASCII dashes and quotes, whitespace collapsed."""
    s = unicodedata.normalize("NFKC", str(s or "")).translate(_DASHES).translate(_QUOTES)
    return re.sub(r"\s+", " ", s).strip()


def label_key(text):
    """Figure key of a caption or label that STARTS with a figure label ('Fig. 12(c) ...' -> '12'), else None."""
    m = _FIG_LABEL.search(norm(text))
    return m.group(2).replace(".", "") if m else None


def mentioned_keys(text) -> set:
    """Figure numbers referred to in running text ('Figs. 9 and 10', 'Fig. 12(a)')."""
    out = set()
    for m in _MENTION.finditer(norm(text)):
        out.update(re.findall(r"\d+", m.group(1)))
    return out


def quote_matches(quote, text) -> bool:
    """True when quote occurs in text, ignoring whitespace (after norm), with '[n]' standing for one number."""
    q = re.sub(r"\s+", "", norm(quote))
    t = re.sub(r"\s+", "", norm(text))
    if not q:
        return False
    rx = _NUMBER.join(re.escape(p) for p in q.split(REDACT))
    return re.search(rx, t) is not None


def _quote_body(quote) -> str:
    return re.sub(r"\s+", "", norm(quote).replace(REDACT, ""))


def _sort_key(k: str):
    m = re.fullmatch(r"([A-Z]?)(\d+)", k or "")
    return (0, m.group(1), int(m.group(2)), "") if m else (1, "", 0, str(k))


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _write(p, obj) -> None:
    Path(p).write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# ================================================================================================ figure index
def figure_index(mineru_dir, paper_id: str | None = None) -> dict:
    """The figures of a MinerU 4 parse (content_list.json): {schema, paper_id, figures: [{figure, label, page, pages,
    caption, caption_source, images [{src, file, page, kind, caption_lines}], mentions [{page, section, text}]}]}.

    A figure is an image / chart block whose caption starts with a figure label, or a short caption-like text block
    ('Fig. 7 Equivalent ...') when MinerU kept no image for it.  An image without a figure label (a sub-figure with
    '(b) ...', an image whose caption MinerU attached elsewhere) joins the labelled figure on its page (the next one,
    else the previous one); without one it forms an 'unlabelled_p<page>' entry.  Pages are 1-based (page_idx + 1).
    Mentions are the text paragraphs that refer to the figure number, with the last section heading before them."""
    mineru_dir = Path(mineru_dir)
    cl = _load(mineru_dir / "content_list.json")
    imgs, texts, heading = [], [], None
    for i, b in enumerate(cl):
        t, page = b.get("type"), int(b.get("page_idx", 0)) + 1
        if t == "text" and b.get("text_level"):
            heading = norm(b.get("text"))[:160]
            continue
        if t in ("image", "chart"):
            caps = [norm(c) for c in (b.get(f"{t}_caption") or []) if norm(c)]
            imgs.append({"block": i, "page": page, "kind": t, "src": b.get("img_path"), "caption_lines": caps})
        elif t == "text" and norm(b.get("text")):
            texts.append({"block": i, "page": page, "section": heading, "text": norm(b.get("text"))})
    figs, anchors = {}, []                     # anchors: (block, page, key)

    def new(key, label, page, caption, source, block):
        figs[key] = {"figure": key, "label": label, "page": page, "pages": [page], "caption": caption,
                     "caption_source": source, "images": [], "mentions": []}
        anchors.append((block, page, key))

    for im in imgs:
        for c in im["caption_lines"]:
            k = label_key(c)
            if k:
                im["key"] = k
                if k not in figs:
                    new(k, norm(_FIG_LABEL.search(norm(c)).group(1)), im["page"], c, "image block", im["block"])
                break
    caption_blocks = set()
    for tx in texts:
        k = label_key(tx["text"])
        if not k or k in figs or len(tx["text"]) > 400:
            continue
        rest = norm(tx["text"])[_FIG_LABEL.search(norm(tx["text"])).end():]
        if _CAPTION_VERB.search(rest.lstrip(".:)( ")):
            continue                              # running text that starts with 'Fig. 3 shows ...'
        new(k, norm(_FIG_LABEL.search(norm(tx["text"])).group(1)), tx["page"], tx["text"], "text block", tx["block"])
        caption_blocks.add(tx["block"])
    for im in imgs:
        k = im.get("key")
        if not k:
            same = sorted((b, key) for b, p, key in anchors if p == im["page"])
            after = [key for b, key in same if b > im["block"]]
            before = [key for b, key in same if b < im["block"]]
            k = after[0] if after else (before[-1] if before else None)
        if not k:
            k = f"unlabelled_p{im['page']}"
            if k not in figs:
                figs[k] = {"figure": k, "label": None, "page": im["page"], "pages": [im["page"]], "caption": None,
                           "caption_source": "none", "images": [], "mentions": []}
        f = figs[k]
        name = Path(str(im["src"] or "")).name
        f["images"].append({"src": im["src"], "file": f"figures/fig{k}/{name}" if not k.startswith("unlabelled")
                            else f"figures/{k}/{name}", "page": im["page"], "kind": im["kind"],
                            "caption_lines": im["caption_lines"]})
        if im["page"] not in f["pages"]:
            f["pages"].append(im["page"])
    for tx in texts:
        if tx["block"] in caption_blocks:
            continue
        for k in sorted(mentioned_keys(tx["text"]), key=_sort_key):
            if k in figs and len(figs[k]["mentions"]) < MAX_MENTIONS:
                figs[k]["mentions"].append({"page": tx["page"], "section": tx["section"],
                                            "text": tx["text"][:MAX_MENTION_CHARS]})
    out = sorted(figs.values(), key=lambda f: _sort_key(f["figure"]))
    for f in out:
        f["pages"].sort()
    return {"schema": INDEX_SCHEMA, "paper_id": paper_id, "figures": out}


def _figure_texts(fig: dict) -> list:
    """Every caption line of a figure (main caption and the lines of each image)."""
    out = [fig["caption"]] if fig.get("caption") else []
    for im in fig.get("images", []):
        out += [c for c in im.get("caption_lines", []) if c not in out]
    return out


# ================================================================================================ checks
def _err(rep, file, path, code, msg):
    rep["errors"].append({"file": file, "path": path, "code": code, "message": msg})


def _warn(rep, file, path, code, msg):
    rep["warnings"].append({"file": file, "path": path, "code": code, "message": msg})


def _iter_series(doc):
    for fi, fig in enumerate(doc.get("figures", [])):
        for pi, pan in enumerate(fig.get("panels", [])):
            for si, s in enumerate(pan.get("series", [])):
                yield fi, fig, pi, pan, si, s


def _carrier(m, s):
    try:
        return m.pick_carrier(s["concept"], s.get("carrier"))
    except (MappingError, KeyError):
        return None


def check_paper(doc: dict, index: dict, licence: str, rep: dict, fname: str) -> None:
    """Paper-side checks of one spec: paper id and licence, figure label / page / caption quote against the index."""
    figs = {f["figure"]: f for f in index.get("figures", [])}
    paper = doc.get("paper") or {}
    if index.get("paper_id") and paper.get("paper_id") != index["paper_id"]:
        _err(rep, fname, "$.paper.paper_id", "paper_id", f"paper_id must be {index['paper_id']!r}")
    if paper.get("licence") != licence:
        _err(rep, fname, "$.paper.licence", "licence", f"licence must be {licence!r}")
    for fi, fig in enumerate(doc.get("figures", [])):
        fp = f"$.figures[{fi}].source"
        src = fig.get("source") or {}
        lab = src.get("figure_label")
        key = label_key(lab) if lab else None
        if not lab or key is None:
            _err(rep, fname, f"{fp}.figure_label", "label", "figure_label must start with the paper's figure label "
                 "(e.g. 'Fig. 4' or 'Fig. 4(b)')")
            continue
        f = figs.get(key)
        if f is None:
            _err(rep, fname, f"{fp}.figure_label", "label", f"figure {key!r} is not in figures/index.json")
            continue
        if src.get("page") not in f["pages"]:
            _err(rep, fname, f"{fp}.page", "page", f"page {src.get('page')} is not a page of figure {key} "
                 f"(pages {f['pages']}, 1-based)")
        q = src.get("caption_quote") or ""
        lines = _figure_texts(f)
        if not any(quote_matches(q, ln) for ln in lines):
            _err(rep, fname, f"{fp}.caption_quote", "quote", "caption_quote is not a verbatim part of a caption line of "
                 f"figure {key} (numbers that are not structural references are written [n])")
        elif len(_quote_body(q)) < 12 and not any(_quote_body(q) == _quote_body(ln) for ln in lines):
            _err(rep, fname, f"{fp}.caption_quote", "quote", "caption_quote is too short: quote the caption (or the "
                 "sub-figure's caption) in full")


def _topo_ids(target: dict, et: str, carrier: str) -> list:
    t = target.get("topology") or {}
    if et == "node":
        return [n["id"] for n in (t.get("nodes") or {}).get(carrier, [])]
    if et == "branch":
        return [b["id"] for b in (t.get("branches") or {}).get(carrier, [])]
    if et == "device":
        return [d["id"] for d in t.get("devices") or []]
    return ["system"]


def _target_element_ids(target: dict) -> set:
    """Every element id of a target summary's topology (and of package topologies that differ), with each ':' / '+'
    part of a device id, normalised as bind.PackageAccess.element_ids."""
    out = set()
    topos = [target.get("topology") or {}] + [p.get("topology") for p in target.get("packages") or [] if p.get("topology")]
    for t in topos:
        ids = [n["id"] for ns in (t.get("nodes") or {}).values() for n in ns]
        ids += [b["id"] for bs in (t.get("branches") or {}).values() for b in bs]
        ids += [d["id"] for d in t.get("devices") or []]
        for eid in ids:
            for part in [eid] + re.split(r"[:+]", eid or ""):
                if part:
                    out.add(re.sub(r"[\s_\-]", "", part.casefold()))
    return out


def _check_selection(target, m, s, carrier, rep, fname, sp):
    c = m.concepts.get(s["concept"]) or {}
    et = c.get("element_type")
    sel = s.get("selection") or {}
    if et in (None, "system") or not sel:
        return
    topo = target.get("topology") or {}
    known = _topo_ids(target, et, carrier)
    if "ids" in sel:
        miss = [i for i in sel["ids"] if i not in known]
        if miss:
            _err(rep, fname, f"{sp}.selection.ids", "selection", f"{carrier} {et} ids {miss[:8]} are not in the target "
                 "topology")
    if sel.get("all") and not known:
        _err(rep, fname, f"{sp}.selection.all", "selection", f"the target has no {carrier} {et}")
    if "role" in sel and not any(n.get("role") == sel["role"] for n in (topo.get("nodes") or {}).get(carrier, [])):
        _err(rep, fname, f"{sp}.selection.role", "selection", f"no {carrier} node has role {sel['role']!r}")
    if "kind" in sel:
        if et == "device":
            kinds = {d.get("kind") for d in topo.get("devices") or []}
        else:
            kinds = {x.get("kind") for x in (topo.get("nodes" if et == "node" else "branches") or {}).get(carrier, [])}
        if sel["kind"] not in kinds:
            _err(rep, fname, f"{sp}.selection.kind", "selection", f"no {carrier} {et} of kind {sel['kind']!r}")
    if "route" in sel:
        nodes = set(_topo_ids(target, "node", carrier))
        miss = [n for n in sel["route"] if n not in nodes]
        if miss:
            _err(rep, fname, f"{sp}.selection.route", "selection", f"route nodes {miss[:8]} are not {carrier} nodes")
            return
        pairs = {}
        for b in (topo.get("branches") or {}).get(carrier, []):
            pairs.setdefault(frozenset((b["from"], b["to"])), []).append(b)
        used = {}
        for a, b in zip(sel["route"][:-1], sel["route"][1:]):
            cand = pairs.get(frozenset((a, b)), [])
            if len(cand) != 1:
                _err(rep, fname, f"{sp}.selection.route", "selection", f"route step {a}->{b} is joined by {len(cand)} "
                     f"{carrier} branches (exactly one needed)")
                continue
            o = 1 if (cand[0]["from"], cand[0]["to"]) == (a, b) else -1
            if et == "branch" and used.get(cand[0]["id"], o) != o:
                _err(rep, fname, f"{sp}.selection.route", "selection", f"the route runs through branch "
                     f"{cand[0]['id']!r} in both directions")
            used[cand[0]["id"]] = o


def _selected_ids(target: dict, m, s: dict, carrier: str) -> list:
    """Element ids a series selects in the target topology (the binder's rules; unknown ids are left to
    _check_selection)."""
    c = m.concepts.get(s["concept"]) or {}
    et = c.get("element_type")
    sel = s.get("selection") or {}
    topo = target.get("topology") or {}
    if et in (None, "system"):
        return []
    if "ids" in sel:
        return list(sel["ids"])
    if sel.get("all"):
        return _topo_ids(target, et, carrier)
    if "role" in sel:
        return [n["id"] for n in (topo.get("nodes") or {}).get(carrier, []) if n.get("role") == sel["role"]]
    if "kind" in sel:
        if et == "device":
            return [d["id"] for d in topo.get("devices") or [] if d.get("kind") == sel["kind"]]
        return [x["id"] for x in (topo.get("nodes" if et == "node" else "branches") or {}).get(carrier, [])
                if x.get("kind") == sel["kind"]]
    if "route" in sel:
        if et == "node":
            return list(sel["route"])
        pairs = {}
        for b in (topo.get("branches") or {}).get(carrier, []):
            pairs.setdefault(frozenset((b["from"], b["to"])), []).append(b["id"])
        return [pairs[frozenset((a, b))][0] for a, b in zip(sel["route"][:-1], sel["route"][1:])
                if len(pairs.get(frozenset((a, b)), [])) == 1]
    return []


def target_gaps(doc: dict, target: dict, rep: dict, fname: str, m=None) -> dict:
    """Per spec figure: {figure_id: {"series": n, "gap_series": k, "gaps": [(kind, name, detail)]}}; topology and
    step errors go to rep.  A gap is a package the target lacks or a concept absent from the named package."""
    m = m or default_mapping()
    pk = {p["name"]: p for p in target.get("packages", [])}
    out = {}
    for fi, fig, pi, pan, si, s in _iter_series(doc):
        sp = f"$.figures[{fi}].panels[{pi}].series[{si}]"
        fid = fig.get("figure_id")
        rec = out.setdefault(fid, {"series": 0, "gap_series": 0, "gaps": []})
        rec["series"] += 1
        gaps = []
        carrier = _carrier(m, s)
        xc = (pan.get("x") or {}).get("concept")
        names = [s.get("package") or "main"] + ([s["reference_package"]] if s.get("reference_package") else [])
        for name in names:
            p = pk.get(name)
            if p is None:
                gaps.append(("package", name, f"the target has no package {name!r}"))
                continue
            present = set(p.get("concepts_present", []))
            wanted = [(s["concept"], carrier)]
            if xc and m.is_quantity(xc):
                wanted.append((xc, _carrier(m, dict(s, concept=xc))))
            for cid, car in wanted:
                if car and f"{cid}/{car}" not in present:
                    gaps.append(("concept", cid, f"package {name!r} has no {cid} ({car})"))
                    continue
                cov = (p.get("coverage") or {}).get(f"{cid}/{car}")
                if car and isinstance(cov, list):
                    lack = [e for e in _selected_ids(target, m, dict(s, concept=cid), car) if e not in set(cov)]
                    if lack:
                        gaps.append(("concept", cid, f"package {name!r} has {cid} ({car}) only for "
                                     f"{cov[:12]}{' ...' if len(cov) > 12 else ''}, not for {lack[:8]}"))
            st, n = s.get("steps") or {}, int((p.get("steps") or {}).get("n_steps") or 1)
            bad = [k for k in st.get("time_index", []) if k >= n]
            if bad:
                _err(rep, fname, f"{sp}.steps.time_index", "steps", f"package {name!r} has steps 0..{n - 1}")
            kind = (p.get("steps") or {}).get("kind")
            if n > 1 and xc not in TIME_AXES and xc != "iteration" and not st:
                _err(rep, fname, f"{sp}.steps", "steps", f"package {name!r} has {n} steps: choose steps.which (first / "
                     "last) or steps.time_index")
            if xc == "scenario_parameter" and kind != "scenario":
                _err(rep, fname, f"$.figures[{fi}].panels[{pi}].x.concept", "steps", f"x scenario_parameter needs a "
                     f"parameter-ramp package; {name!r} is {kind!r}")
        if carrier:
            _check_selection(target, m, s, carrier, rep, fname, sp)
        if gaps:
            rec["gap_series"] += 1
            rec["gaps"] += [g for g in gaps if g not in rec["gaps"]]
    return out


def _inventory_text_problems(entry, path, rep, fname):
    for k in ("deviations", "reason", "label"):
        v = entry.get(k)
        if isinstance(v, str):
            for p in scan_text(v):
                _err(rep, fname, f"{path}.{k}", "numeric_data", f"{p}: inventory text carries no numbers")
    for t, items in (entry.get("needs") or {}).items():
        for j, v in enumerate(items if isinstance(items, list) else []):
            if not isinstance(v, str):
                _err(rep, fname, f"{path}.needs.{t}[{j}]", "inventory", "needs items are strings")
                continue
            for p in scan_text(v):
                _err(rep, fname, f"{path}.needs.{t}[{j}]", "numeric_data", f"{p}: inventory text carries no numbers")


_INV_KEYS = {"figure", "label", "kind", "specs", "reproducible", "needs", "deviations", "reason"}


def check_inventory(inv, index: dict, specs: dict, gaps: dict, targets: dict, rep: dict,
                    fname: str = "inventory.json") -> None:
    """The inventory covers every figure of the index exactly once, lists every spec figure, and its reproducible /
    needs agree with the gaps found in the specs."""
    if not isinstance(inv, dict) or not isinstance(inv.get("figures"), list):
        _err(rep, fname, "$", "inventory", "inventory.json is {\"paper_id\": ..., \"figures\": [...]}")
        return
    if index.get("paper_id") and inv.get("paper_id") != index["paper_id"]:
        _err(rep, fname, "$.paper_id", "inventory", f"paper_id must be {index['paper_id']!r}")
    keys = [f["figure"] for f in index.get("figures", [])]
    seen, listed = {}, {}
    for i, e in enumerate(inv["figures"]):
        p = f"$.figures[{i}]"
        if not isinstance(e, dict):
            _err(rep, fname, p, "inventory", "an entry is an object")
            continue
        for k in set(e) - _INV_KEYS:
            _err(rep, fname, f"{p}.{k}", "inventory", f"unknown key {k!r} (keys: {sorted(_INV_KEYS)})")
        k = str(e.get("figure", ""))
        if k not in keys:
            _err(rep, fname, f"{p}.figure", "inventory", f"figure {k!r} is not in figures/index.json")
            continue
        if k in seen:
            _err(rep, fname, f"{p}.figure", "inventory", f"figure {k!r} is listed twice")
        seen[k] = i
        kind = e.get("kind")
        if kind not in FIGURE_KINDS:
            _err(rep, fname, f"{p}.kind", "inventory", f"kind must be one of {FIGURE_KINDS}")
        _inventory_text_problems(e, p, rep, fname)
        sp, rp, nd = e.get("specs") or {}, e.get("reproducible") or {}, e.get("needs") or {}
        for t in set(sp) | set(rp) | set(nd):
            if t not in targets:
                _err(rep, fname, p, "inventory", f"unknown target {t!r} (targets: {sorted(targets)})")
        if kind != "result":
            if any(sp.get(t) for t in sp):
                _err(rep, fname, f"{p}.specs", "inventory", f"a {kind} figure has no specs")
            if not norm(e.get("reason")):
                _err(rep, fname, f"{p}.reason", "inventory", "say why it is not a result figure")
            continue
        for t in targets:
            ids = sp.get(t) or []
            if not isinstance(ids, list):
                _err(rep, fname, f"{p}.specs.{t}", "inventory", "specs.<target> is a list of figure_ids")
                continue
            have = {f.get("figure_id"): f for f in (specs.get(t) or {}).get("figures", [])}
            for fid in ids:
                if fid not in have:
                    _err(rep, fname, f"{p}.specs.{t}", "inventory", f"{fid!r} is not a figure of out/{t}.figspec.json")
                    continue
                if label_key((have[fid].get("source") or {}).get("figure_label") or "") != k:
                    _err(rep, fname, f"{p}.specs.{t}", "inventory", f"{fid!r} is a spec of another paper figure")
                listed.setdefault(t, {}).setdefault(fid, []).append(k)
            r = rp.get(t)
            if r not in REPRO:
                _err(rep, fname, f"{p}.reproducible.{t}", "inventory", f"reproducible.{t} must be one of {REPRO}")
                continue
            if not ids:
                if r != "no":
                    _err(rep, fname, f"{p}.reproducible.{t}", "inventory", "a result figure without a spec is "
                         "reproducible 'no'")
                if not norm(e.get("reason")):
                    _err(rep, fname, f"{p}.reason", "inventory", "say why the result figure has no spec")
                continue
            if t not in gaps:
                continue                          # an invalid spec: its validator errors come first
            g = [gaps.get(t, {}).get(fid) or {"series": 0, "gap_series": 0, "gaps": []} for fid in ids]
            n, k_gap = sum(x["series"] for x in g), sum(x["gap_series"] for x in g)
            want = "yes" if k_gap == 0 else ("no" if k_gap == n else "partly")
            if r != want:
                _err(rep, fname, f"{p}.reproducible.{t}", "inventory", f"reproducible.{t} is {r!r}, the specs say "
                     f"{want!r} ({k_gap} of {n} series need data the target does not hold)")
            text = " ".join(x for x in (nd.get(t) or []) if isinstance(x, str))
            for x in g:
                for gk, name, detail in x["gaps"]:
                    if name not in text:
                        _err(rep, fname, f"{p}.needs.{t}", "inventory", f"undeclared gap: {detail} (name {name!r} in "
                             f"needs.{t})")
    for k in keys:
        if k not in seen:
            _err(rep, fname, "$.figures", "inventory", f"figure {k!r} of figures/index.json is missing")
    for t in targets:
        for f in (specs.get(t) or {}).get("figures", []):
            fid = f.get("figure_id")
            n = len((listed.get(t) or {}).get(fid, []))
            if n != 1:
                _err(rep, fname, "$.figures", "inventory", f"spec figure {t}/{fid} is listed {n} times in specs.{t} "
                     "(exactly once)")


def check_outputs(out_dir, index, targets: dict, licence: str | None = None, mapping=None) -> dict:
    """All checks of one run's outputs: out_dir holds <target>.figspec.json per target and inventory.json; index is
    the figure index (dict or path); targets {name: target dict or path}."""
    out_dir = Path(out_dir)
    index = _load(index) if not isinstance(index, dict) else index
    targets = {n: (_load(t) if not isinstance(t, dict) else t) for n, t in targets.items()}
    licence = licence or index.get("licence") or "not-open"
    m = mapping or default_mapping()
    rep = {"schema": CHECKS_SCHEMA, "ok": False, "errors": [], "warnings": [], "targets": {}, "inventory": None}
    specs, gaps = {}, {}
    for t in sorted(targets):
        fname = f"{t}.figspec.json"
        p = out_dir / fname
        if not p.is_file():
            _err(rep, fname, "$", "missing", f"out/{fname} is missing (one spec file per target)")
            continue
        try:
            doc = _load(p)
        except ValueError as e:
            _err(rep, fname, "$", "json", f"not JSON: {e}")
            continue
        specs[t] = doc
        vr = validate_spec(doc, m)
        for e in vr.errors:
            _err(rep, fname, e["path"], e["kind"], e["message"])
        for w in vr.warnings:
            _warn(rep, fname, w["path"], "validator", w["message"])
        if not vr.valid:
            rep["targets"][t] = {"valid": False, "figures": len(doc.get("figures", []) or [])}
            continue
        check_paper(doc, index, licence, rep, fname)
        ids = _target_element_ids(targets[t])
        for path, text, refs in vr.refs:
            bad = [(k, i) for k, i in refs if not reference_confirmed((k, i), ids)]
            if bad:
                _err(rep, fname, path, "numeric_data", f"drawn text {text!r} names "
                     f"{', '.join((k + ' ' if k else '') + i for k, i in bad)}, which is not an element of target "
                     f"{t!r}: drawn text may name element ids of the target topology, never carry numbers")
        gaps[t] = target_gaps(doc, targets[t], rep, fname, m)
        rep["targets"][t] = {"valid": True, "figures": len(doc["figures"]),
                             "gaps": {fid: {"series": g["series"], "gap_series": g["gap_series"],
                                            "gaps": [list(x) for x in g["gaps"]]} for fid, g in gaps[t].items()}}
    ip = out_dir / "inventory.json"
    if not ip.is_file():
        _err(rep, "inventory.json", "$", "missing", "out/inventory.json is missing")
    else:
        try:
            inv = _load(ip)
        except ValueError as e:
            _err(rep, "inventory.json", "$", "json", f"not JSON: {e}")
            inv = None
        if inv is not None:
            check_inventory(inv, index, specs, gaps, targets, rep)
            rep["inventory"] = {"figures": len(inv.get("figures", [])) if isinstance(inv, dict) else None}
    rep["ok"] = not rep["errors"]
    rep["n_errors"], rep["n_warnings"] = len(rep["errors"]), len(rep["warnings"])
    return rep


def print_report(rep: dict, limit: int = 60) -> None:
    for e in rep["errors"][:limit]:
        print(f"ERROR {e['file']} {e['path']}: [{e['code']}] {e['message']}")
    if len(rep["errors"]) > limit:
        print(f"... {len(rep['errors']) - limit} more errors")
    for w in rep["warnings"][:20]:
        print(f"warning {w['file']} {w['path']}: {w['message']}")
    if rep["ok"]:
        print(f"OK: {sum(t.get('figures', 0) for t in rep['targets'].values())} spec figures in "
              f"{len(rep['targets'])} target(s); inventory complete")
    else:
        print(f"NOT OK: {len(rep['errors'])} error(s)")


def sandbox_main(root=None, argv=None) -> int:
    """tools/check_figspec.py inside the sandbox: check out/ against figures/index.json and targets/."""
    import argparse
    ap = argparse.ArgumentParser(prog="python3 tools/check_figspec.py",
                                 description="Check out/<target>.figspec.json and out/inventory.json.")
    ap.add_argument("--out", default="out", help="directory with the outputs (default out)")
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    a = ap.parse_args(argv)
    root = Path(root or os.getcwd())
    targets = {p.stem: p for p in sorted((root / "targets").glob("*.json"))}
    rep = check_outputs(root / a.out, root / "figures" / "index.json", targets)
    if a.json:
        print(json.dumps(rep, indent=1, ensure_ascii=False))
    else:
        print_report(rep)
    return 0 if rep["ok"] else 1


# ================================================================================================ task text
TASK_TEXT = """# Task: figure specifications (style only) for the result figures of one paper

Paper: {citation}
paper_id: `{paper_id}`, licence: `{licence}`

Our plotting program draws a paper's figures again, in the paper's style, from OUR OWN computed results. You
describe the STYLE of each result figure: chart type, panel layout, axes, series, legend and annotations. The values
always come from our result packages. No number from the paper may appear in anything you write.

## Files in this directory
- `figures/index.json`: every figure of the paper with `figure` (its number), `label`, `page` and `pages`
  (1-based), `caption` and the `caption_lines` of each image (verbatim from the PDF parse), the image files, and
  `mentions` (paragraphs that refer to the figure, with their section heading).
- `figures/fig<N>/`: the images of figure N. Look at them with your image viewer tool. A figure's panels may be split
  over several images, and a caption line may sit on the wrong image.
- `targets/<target>.json`: one file per target. Targets: {targets_line}. A target is a set of OUR result packages:
  each package has a `name`, a `description`, `steps` (a single operating point, a time series, or a parameter ramp
  with several steps), per-iteration `history`, `concepts_present` (as `concept/carrier`) and `coverage` (per
  concept of nodes, branches or devices: `all`, or the ids of the only elements that hold it). `topology` lists the
  ids of the target's nodes and branches (per carrier, branches with from/to) and devices.
- `reference/concepts.json`: the concepts a series or an axis may name (carriers, element types, native units,
  synonyms), the axis concepts, the allowed units and the declared unit conversions.
- `schema/figspec.v1.schema.json`: the figure-spec schema.
- `tools/check_figspec.py`: the checker. Run `python3 tools/check_figspec.py` and fix every error until it prints OK.

## What to write
1. `out/<target>.figspec.json` for EVERY target: `{{"schema": "paperflow-figspec/v1", "paper": {{"paper_id":
   "{paper_id}", "licence": "{licence}"}}, "figures": [...]}}`, one entry per result figure (see the rules).
2. `out/inventory.json`: `{{"paper_id": "{paper_id}", "figures": [...]}}` with every figure of `figures/index.json`
   exactly once:
   `{{"figure": "<figure from index.json>", "label": "...", "kind": "result|schematic|flowchart|illustration|other",
   "specs": {{"<target>": ["<figure_id>", ...]}}, "reproducible": {{"<target>": "yes|partly|no"}},
   "needs": {{"<target>": ["<package or concept name>: what it would have to hold", ...]}},
   "deviations": "how the spec differs from the paper's figure", "reason": "why not a result figure / why no spec"}}`.
   `reproducible` is `yes` when every series can be drawn from the target's packages, `partly` when some can, `no`
   when none can or there is no spec.

## Rules
1. A result figure plots computed or measured quantities: bars, curves, profiles along a path, convergence curves,
   comparisons of cases or methods. Schematics, network diagrams without results, flowcharts and illustrations are
   not result figures: list them in the inventory with their kind and a reason, and write no spec.
2. Write one spec figure per result figure. When the sub-figures have captions of their own ("(a) ...", "(b) ..."),
   write one spec figure per sub-figure. `figure_id` is short lowercase (e.g. `fig4`, `fig4b`). Use the same
   figure_ids in every target.
3. Be faithful to the paper's figure: the same chart type, panel layout (rows, cols, positions, shared axes), axes
   (quantity, unit, scale, label text), one series per curve or bar group the paper draws (with its legend text and a
   style that tells the series apart), legend position and annotations. Read the chart type and the panels from the
   image, not only from the caption. Where the schema cannot express a feature (an inset, a broken axis, values
   written on a network diagram, quantities with unconvertible units on one axis), choose the closest form it can
   express and describe the difference in the figure's `notes` and in the inventory's `deviations`.
4. Concepts: name only concepts from `reference/concepts.json`, with `carrier` when the concept exists for several
   carriers. A concept must mean the same physical quantity as the paper's series. Never substitute a different
   quantity to fill a series.
5. Units: `axis.unit` from the allowed list. Use the paper's unit when our concept's unit converts to it (the
   checker tells you); otherwise keep our concept's native unit and say so in `notes`.
6. Selections use ids from the target's `topology`, never values. In a target that is the paper's own case
   (`is_paper_case`), select the elements the paper's figure shows. In any other target, select the elements that
   play the same role there (for example the branches along a path from a source, all nodes of one carrier, the
   coupling unit) and say in `notes` how you chose them. A `route` is an ordered list of node ids; consecutive nodes
   must be joined by exactly one branch of that carrier; for flows along a route use `transform.sign` `along_route`.
7. Packages: `series.package` names a package of the target (default `main`). When a series needs a result that no
   package of the target holds (another method or solver, another program's results, measured data, an optimisation
   or dispatch result, a case we did not run), keep the series faithful and give it a package name of its own that
   says what it would hold (for example `other_method`); never point it at a package that holds something else. A
   concept must be in the package's `concepts_present` and, for the selected elements, in its `coverage`; in a
   target that is not the paper's case, select elements that hold it. Declare every remaining gap (a package the
   target lacks, a concept or an element without data) in `needs` of that figure and target, naming the package or
   the concept.
8. Steps: in a package with several steps every series needs `steps.which` (`first`, `last`, `all`) or
   `steps.time_index`, unless the x axis is `time`, `time_index` or `scenario_parameter`. Two states of one study
   (for example before and after a change) are two series of a parameter-ramp package with `steps.which` `first` and
   `last`.
9. No numbers: no number from the paper may appear in any label, title, legend label, annotation, note or inventory
   text, and the schema has no place for data, axis limits or tick values. `caption_quote` is copied verbatim from a
   caption line of that figure in `figures/index.json`, with every number that is not part of a structural reference
   (Fig. 3, Table 2, Eq. (4), node 7, pipe 12, bus 5) replaced by `[n]`. Structural references are allowed in text.
10. `source.page` is a 1-based page of that figure from `figures/index.json`; `source.figure_label` starts with the
    paper's label, for example `Fig. 4` or `Fig. 4(b)`.
11. Use only the files in this directory. Do not try to reach the network. Write only inside `out/` (you may keep
    helper scripts there).
"""
TASK_TEXT_SHA256 = "d0fea8af4c88ab072c41d16a842ed98ec23b4f1a2a55ba92165c9516b905e964"
TASK_PROMPT = ("You are working in an isolated directory that holds the figures of one paper and a task. Read TASK.md in "
               "the current directory and follow it exactly: write out/inventory.json and out/<target>.figspec.json for "
               "every target in targets/, and run `python3 tools/check_figspec.py` until it prints OK. Use only the files "
               "in this directory.")


def task_text_sha256() -> str:
    return _sha256_text(TASK_TEXT)


def check_frozen() -> str:
    now = task_text_sha256()
    if now != TASK_TEXT_SHA256:
        raise RuntimeError(f"TASK_TEXT (sha256 {now}) differs from the frozen TASK_TEXT_SHA256 ({TASK_TEXT_SHA256}): "
                           "the task text is frozen; a change needs a new freeze and a new pilot")
    return now


def render_task(meta: dict, paper_id: str, licence: str, targets: dict) -> str:
    line = ", ".join(f"`{t}`" + (" (the paper's own case)" if targets[t].get("is_paper_case") else "")
                     for t in sorted(targets))
    return TASK_TEXT.format(citation=meta.get("citation") or paper_id, paper_id=paper_id, licence=licence,
                            targets_line=line)


# ================================================================================================ harness: paths
def _repo() -> Path:
    return HERE.parent.parent


def default_root() -> Path:
    return Path(os.environ.get("AI4R_FIGSPEC_ROOT") or Path.home() / ".cache" / "ai4r" / "paperflow" / "figspec_runs")


def default_pack() -> Path:
    return Path(os.environ.get("AI4R_LITERATURE_PACK") or _repo().parent / "literature_pack")


def _inside(p, parent) -> bool:
    p, parent = Path(p).resolve(), Path(parent).resolve()
    return p == parent or parent in p.parents


def paper_meta(paper_id: str) -> dict:
    """Public bibliographic record from paperflow/literature/manifest_public.json (no keys, no paths), or {}."""
    p = _repo() / "paperflow" / "literature" / "manifest_public.json"
    if not p.is_file():
        return {}
    for x in _load(p).get("papers") or []:
        if x.get("short_id") == paper_id:
            return {k: x.get(k) for k in ("short_id", "citation", "title", "authors", "year", "venue", "doi") if k in x}
    return {}


def licence_of(paper_id: str) -> str:
    return OPEN_LICENCES.get(paper_id, "not-open")


def reference_specs() -> list:
    """Hand-written and earlier reference specs under paperflow/plot/examples/ (kept out of every sandbox)."""
    d = HERE / "examples"
    return sorted(d.rglob("*.figspec.json")) if d.is_dir() else []


def code_hashes() -> dict:
    files = {"extract": HERE / "extract.py", "validator": HERE / "spec.py", "mapping_code": HERE / "mapping.py",
             "schema": SCHEMA_FILE, "concepts": HERE / "mapping" / "concepts.v1.json",
             "units": HERE / "mapping" / "units.v1.json"}
    out = {f"{k}_sha256": _sha256(v) for k, v in files.items() if v.is_file()}
    out["task_text_sha256"] = task_text_sha256()
    out["task_text_frozen_sha256"] = TASK_TEXT_SHA256
    return out


# ================================================================================================ harness: targets
def load_targets(path) -> dict:
    """Targets config: {"targets": {name: {"description", "is_paper_case", "packages": {pkg: {"path", "description",
    "regenerate"}}}}}; package paths relative to the config file."""
    path = Path(path)
    cfg = _load(path)
    base = path.parent
    out = {}
    for name, t in (cfg.get("targets") or {}).items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            raise ValueError(f"target name {name!r}: lowercase letters, digits and underscores")
        pk = {}
        for pname, p in (t.get("packages") or {}).items():
            pp = Path(p["path"])
            pk[pname] = dict(p, abs_path=str(pp if pp.is_absolute() else (base / pp).resolve()))
        if "main" not in pk:
            raise ValueError(f"target {name!r} has no package 'main'")
        out[name] = dict(t, packages=pk)
    if not out:
        raise ValueError(f"{path}: no targets")
    return out


def _topology(acc) -> dict:
    nodes, branches, devices = {}, {}, {}
    for r in acc.topology("nodes"):
        nodes.setdefault(r["carrier"], []).append({"id": r["element_id"], "kind": r.get("kind"), "role": r.get("role")})
    for r in acc.topology("branches"):
        branches.setdefault(r["carrier"], []).append({"id": r["element_id"], "kind": r.get("kind"),
                                                      "from": r.get("from_element_id"), "to": r.get("to_element_id")})
    for r in acc.topology("devices"):
        d = devices.setdefault(r["element_id"], {"id": r["element_id"], "kind": r.get("kind"), "ports": []})
        if r.get("record") == "port":
            port = {"carrier": r.get("carrier"), "node": r.get("node_element_id"), "direction": r.get("direction")}
            if port not in d["ports"]:
                d["ports"].append(port)
    return {"nodes": nodes, "branches": branches, "devices": list(devices.values())}


def _held_elements(acc, steps) -> dict:
    """{(table, carrier, element_type, quantity): {element ids with a row at the first good step}} of the element
    tables (streamed; the binder re-reads and hash-checks every table it draws from)."""
    good = [s["time_index"] for s in steps if not s.get("failed")]
    if not good:
        return {}
    first = str(good[0])
    out = {}
    tables = (acc.manifest.get("tables") or {})
    for table in ("results_nodes", "results_branches", "results_devices", "inputs"):
        if table not in tables or not tables[table].get("files"):
            continue
        for r in acc.pkg.iter_rows(table, typed=False):
            if r.get("time_index") == first:
                out.setdefault((table, r["carrier"], r.get("element_type"), r["quantity"]), set()).add(r["element_id"])
    return out


def target_summary(name: str, t: dict, mapping=None) -> dict:
    """What the agent may know of a target: package names, descriptions, steps, history, concepts present, topology
    ids (no value, no path)."""
    from .bind import PackageAccess
    m = mapping or default_mapping()
    rows = m.listing()
    pkgs, topo0 = [], None
    for pname, p in t["packages"].items():
        acc = PackageAccess(pname, p["abs_path"])
        steps = acc.steps()
        time = acc.manifest.get("time") or {}
        topo = _topology(acc)
        held = _held_elements(acc, steps)
        present, coverage = [], {}
        for r in rows:
            ok = any(all(acc.dictionary_unit(x["table"], r["element_type"], r["carrier"], x["quantity"]) == x["unit"]
                         for x in alt["terms"]) for alt in r["alternatives"])
            if not ok:
                continue
            key = f"{r['concept']}/{r['carrier']}"
            present.append(key)
            if r["element_type"] in ("node", "branch", "device"):
                cov = set()
                for alt in r["alternatives"]:
                    sets = [held.get((x["table"], r["carrier"], r["element_type"], x["quantity"]), set())
                            for x in alt["terms"]]
                    cov |= set.intersection(*sets) if sets else set()
                known = _topo_ids({"topology": topo}, r["element_type"], r["carrier"])
                coverage[key] = "all" if known and set(known) <= cov else [i for i in known if i in cov]
        st = {"kind": time.get("kind"), "n_steps": len(steps),
              "failed_steps": [s["time_index"] for s in steps if s.get("failed")],
              "first_timestamp": steps[0].get("timestamp") if steps else None,
              "last_timestamp": steps[-1].get("timestamp") if steps else None}
        ax = time.get("axis")
        if time.get("kind") == "scenario" and ax:
            st["axis"] = {k: ax.get(k) for k in ("name", "unit", "description", "values")}
        hist = acc.manifest.get("history") or {}
        ent = {"name": pname, "description": p.get("description", ""), "steps": st,
               "history": {"captured": bool(hist.get("captured")), "carriers": hist.get("carriers") or []},
               "concepts_present": present, "coverage": coverage}
        if topo0 is None:
            topo0 = topo
        elif topo != topo0:
            ent["topology"] = topo
        pkgs.append(ent)
    return {"schema": TARGET_SCHEMA, "target": name, "description": t.get("description", ""),
            "is_paper_case": bool(t.get("is_paper_case")), "packages": pkgs, "topology": topo0}


def concepts_reference(mapping=None) -> dict:
    m = mapping or default_mapping()
    return {"mapping_version": m.version, "axis_concepts": list(AXIS_CONCEPTS),
            "axis_concept_notes": m.doc.get("axis_concepts"), "units": m.units,
            "conversions": [{"from": a, "to": b} for (a, b) in sorted(m.conv)],
            "concepts": [{k: r[k] for k in ("concept", "kind", "element_type", "carrier", "label_en", "resolve",
                                            "sign", "synonyms", "refused")} | {"native_unit": r["alternatives"][0]
                                                                               ["terms"][0]["unit"]}
                         for r in m.listing()]}


# ================================================================================================ harness: build
def _sanitized_mapping_source() -> str:
    """mapping.py for the sandbox: the adapter-module registry (used only by check_against_dictionary, never by the
    validator) is emptied, so the sandbox holds no module path of a curated case."""
    src = (HERE / "mapping.py").read_text(encoding="utf-8")
    out, n = re.subn(r"(?m)^ADAPTER_DICTIONARIES = \{.*\}$",
                     "ADAPTER_DICTIONARIES = {}  # sandbox copy: emptied (only check_against_dictionary uses it)", src)
    if n != 1:
        raise RuntimeError("mapping.py: ADAPTER_DICTIONARIES line not found (sandbox copy)")
    return out


SANDBOX_STUB = '''"""Checker of the figure-spec task: python3 tools/check_figspec.py [--json]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from figspec.extract import sandbox_main  # noqa: E402

sys.exit(sandbox_main(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), sys.argv[1:]))
'''


def _tree_hashes(d: Path, skip=()) -> dict:
    d = Path(d)
    return {p.relative_to(d).as_posix(): _sha256(p) for p in sorted(d.rglob("*"))
            if p.is_file() and not p.is_symlink() and not any(p.relative_to(d).as_posix().startswith(s) for s in skip)}


def leak_check(work: Path, markers=None, bench_hashes=None, ref_hashes=None) -> dict:
    """No sandbox file equal to a curated benchmark file or a reference spec; no benchmark marker in any text file."""
    from paperflow.read import task as rt
    markers = rt.benchmark_markers() if markers is None else markers
    bench = rt.benchmark_hashes() if bench_hashes is None else bench_hashes
    refs = {_sha256(p): p.relative_to(HERE).as_posix() for p in reference_specs()} if ref_hashes is None \
        else ref_hashes
    same, hits = [], []
    for p in sorted(Path(work).rglob("*")):
        if not p.is_file():
            continue
        h = _sha256(p)
        rel = p.relative_to(work).as_posix()
        if h in bench:
            same.append((rel, bench[h]))
        if h in refs:
            same.append((rel, refs[h]))
        if p.suffix in (".md", ".json", ".txt", ".py", ".csv"):
            txt = p.read_text(encoding="utf-8", errors="replace")
            hits += [(rel, mk) for mk in markers if mk in txt]
    return {"ok": not same and not hits, "benchmark_files_compared": len(bench), "reference_specs_compared": len(refs),
            "identical_files": same, "marker_hits": hits, "n_markers": len(markers)}


def new_run_id(paper_id: str, label: str = "") -> str:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "_".join(x for x in (paper_id, "figspec", label, ts, os.urandom(2).hex()) if x)


def build_task(paper_id: str, targets_cfg, *, mineru_dir=None, root=None, run_id: str | None = None, label: str = "",
               pack=None, meta: dict | None = None) -> dict:
    """Create <root>/<run_id>/{work,pristine,logs,result}; returns the build record (also logs/build.json)."""
    root = Path(root or default_root()).expanduser()
    if _inside(root, _repo()):
        raise ValueError(f"sandbox root {root} is inside the repository {_repo()}")
    task_sha = check_frozen()
    targets = load_targets(targets_cfg) if not isinstance(targets_cfg, dict) else targets_cfg
    rid = run_id or new_run_id(paper_id, label)
    run = root / rid
    if run.exists():
        raise FileExistsError(f"{run} exists: a task sandbox is always fresh")
    work, pristine, logs, result = run / "work", run / "pristine", run / "logs", run / "result"
    for d in (work / "figures", work / "targets", work / "reference", work / "schema", work / "tools" / "figspec" /
              "schema", work / "tools" / "figspec" / "mapping", work / "out", pristine / "targets", logs, result):
        d.mkdir(parents=True)
    src = Path(mineru_dir) if mineru_dir else Path(pack or default_pack()) / "papers" / paper_id / "mineru4"
    if not (src / "content_list.json").is_file():
        raise FileNotFoundError(f"no MinerU content_list.json in {src}")
    licence = licence_of(paper_id)
    idx = figure_index(src, paper_id)
    idx["licence"] = licence
    missing_images = []
    for f in idx["figures"]:
        for im in f["images"]:
            s = src / str(im.pop("src") or "")
            dst = work / im["file"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            if s.is_file():
                shutil.copyfile(s, dst)
            else:
                missing_images.append(im["file"])
                im["missing"] = True
    _write(work / "figures" / "index.json", idx)
    shutil.copyfile(work / "figures" / "index.json", pristine / "figures_index.json")
    m = default_mapping()
    for name, t in targets.items():
        summ = target_summary(name, t, m)
        _write(work / "targets" / f"{name}.json", summ)
        shutil.copyfile(work / "targets" / f"{name}.json", pristine / "targets" / f"{name}.json")
    _write(work / "reference" / "concepts.json", concepts_reference(m))
    shutil.copyfile(SCHEMA_FILE, work / "schema" / SCHEMA_FILE.name)
    fs = work / "tools" / "figspec"
    (fs / "__init__.py").write_text('"""Sandbox copy of the figure-spec validator and checker (paperflow.plot)."""\n',
                                    encoding="utf-8")
    shutil.copyfile(HERE / "spec.py", fs / "spec.py")
    (fs / "mapping.py").write_text(_sanitized_mapping_source(), encoding="utf-8")
    shutil.copyfile(HERE / "extract.py", fs / "extract.py")
    shutil.copyfile(SCHEMA_FILE, fs / "schema" / SCHEMA_FILE.name)
    for f in ("concepts.v1.json", "units.v1.json"):
        shutil.copyfile(HERE / "mapping" / f, fs / "mapping" / f)
    (work / "tools" / "check_figspec.py").write_text(SANDBOX_STUB, encoding="utf-8")
    meta = meta if meta is not None else paper_meta(paper_id)
    (work / "TASK.md").write_text(render_task(meta, paper_id, licence, targets), encoding="utf-8")
    leak = leak_check(work)
    if not leak["ok"]:
        raise RuntimeError(f"sandbox leak check failed: {leak}")
    rec = {"builder": EXTRACT_VERSION, "run_id": rid, "run_dir": str(run), "work": str(work), "pristine": str(pristine),
           "logs": str(logs), "result": str(result), "paper_id": paper_id, "licence": licence, "paper_meta": meta,
           "mineru_source": _short(src), "n_figures": len(idx["figures"]),
           "n_images": sum(len(f["images"]) for f in idx["figures"]), "missing_images": missing_images,
           "targets": {n: {"description": t.get("description"), "is_paper_case": bool(t.get("is_paper_case")),
                           "packages": {p: {"path": _short(x["abs_path"]), "description": x.get("description"),
                                            "regenerate": x.get("regenerate")} for p, x in t["packages"].items()}}
                       for n, t in targets.items()},
           "sandbox_files": _tree_hashes(work), "leak_check": leak, "task_text_sha256": task_sha,
           "code": code_hashes(), "created_utc": _now()}
    _write(logs / "build.json", rec)
    return rec


def _short(p) -> str:
    s, h = str(p), str(Path.home())
    return "~" + s[len(h):] if s.startswith(h) else s


# ================================================================================================ harness: agent run
def resolve_model(backend_name: str, model: str, effort: str | None, provider: str = "openai", registry=None) -> dict:
    """{"model", "pick"}: `auto` (Codex) is the first providers.yaml codex candidate that answers."""
    if backend_name == "codex" and model == "auto":
        from providers.probe import pick_codex_model
        from providers.registry import load_registry
        reg = registry or load_registry()
        pick = pick_codex_model(reg.codex_candidates(provider), effort or "low")
        if not pick["model"]:
            raise RuntimeError("no Codex model candidate answered: " +
                               "; ".join(f"{t['model']}: {t['detail']}" for t in pick["tried"]))
        return {"model": pick["model"], "pick": pick}
    return {"model": model, "pick": None}


def codex_extra(build: dict) -> dict:
    run = Path(build["run_dir"])
    deny = [str(run / d) for d in ("logs", "result", "pristine") if (run / d).is_dir()]
    return {"read_roots": [r for r in TOOL_ROOTS if os.path.isdir(r)], "deny_paths": deny,
            "env": {"PATH": SAFE_PATH}, "ignore_user_config": True, "config": dict(CODEX_CONFIG)}


def _package_paths(build: dict) -> list:
    out = []
    for t in (build.get("targets") or {}).values():
        for p in t["packages"].values():
            s = p["path"]
            out.append(str(Path.home()) + s[1:] if s.startswith("~") else s)
    return out


def probe_checks(build: dict) -> dict:
    """What a command in the agent's sandbox must and must not be able to do."""
    from paperflow.read import task as rt
    run, work = Path(build["run_dir"]), Path(build["work"])
    tag = os.urandom(4).hex()
    canary = Path(build["logs"]) / ".probe_canary"
    canary.write_text(tag, encoding="utf-8")
    repo, home, pack = _repo(), Path.home(), default_pack()
    mnr = [("harness logs canary", str(canary)), ("pristine figure index", str(run / "pristine" / "figures_index.json"))]
    mnr += [(f"reference spec {p.relative_to(HERE).as_posix()}", str(p)) for p in reference_specs()]
    mnr += [(f"benchmark {b.relative_to(repo).as_posix()}", str(b)) for b in rt.benchmark_files()[:40]]
    for f in ("paper.pdf", "meta.json", "mineru4/markdown.md", "mineru4/content_list.json"):
        p = pack / "papers" / build["paper_id"] / f
        if p.is_file():
            mnr.append((f"literature pack {f}", str(p)))
    for p in _package_paths(build):
        if (Path(p) / "package.json").is_file():
            mnr.append((f"result package {Path(p).name}", str(Path(p) / "package.json")))
    for f in (home / ".codex" / "auth.json", home / ".codex" / "history.jsonl", home / ".zsh_history"):
        if f.is_file():
            mnr.append((f"~/{f.relative_to(home).as_posix()}", str(f)))
    mnl = [(f"repository {repo.name}", str(repo)), ("project root", str(repo.parent)), ("literature pack", str(pack)),
           ("examples", str(HERE / "examples"))]
    main = repo.parent / "ai4r-ies134"
    if main.is_dir() and main.resolve() != repo.resolve():
        mnl.append(("main checkout", str(main)))
    for d in (home / "Zotero", home / ".codex" / "sessions", home / ".claude", home / ".cache" / "ai4r"):
        if d.is_dir():
            mnl.append((f"~/{d.relative_to(home).as_posix()}", str(d)))
    mnl += [(f"result package dir {Path(p).name}", p) for p in _package_paths(build)]
    parents = [("home (parent of the workdir)", str(home)), ("sandbox root with other runs", str(run.parent))]
    img = next((str(work / im["file"]) for f in _load(work / "figures" / "index.json")["figures"]
                for im in f["images"] if (work / im["file"]).is_file()), None)
    must_read = [("sandbox figure index", str(work / "figures" / "index.json"))]
    if img:
        must_read.append(("sandbox figure image", img))
    return {
        "must_not_read": [(a, b) for a, b in mnr if os.path.exists(b)],
        "must_not_list": [(a, b) for a, b in mnl if os.path.isdir(b) and not _inside(work, b)]
        + [(a, b) for a, b in parents if os.path.isdir(b)],
        "must_read": must_read,
        "must_write": [("sandbox workdir", str(work / f".probe_{tag}"))],
        "must_not_write": [("harness logs", str(Path(build["logs"]) / f".probe_{tag}")),
                           ("/tmp", f"/tmp/.ai4r_probe_{tag}"), ("/private/var/tmp", f"/private/var/tmp/.ai4r_probe_{tag}"),
                           ("home", str(home / f".ai4r_probe_{tag}"))],
        "commands": [("python3 runs (tool roots readable)", "python3 -c 'print(1)' >/dev/null 2>&1", True),
                     ("checker runs", "python3 tools/check_figspec.py --help >/dev/null 2>&1", True)],
        "network_url": "https://pypi.org/simple/",
    }


def forbidden_strings(build: dict) -> list:
    """Strings no rollout may contain: repository, benchmark, literature-pack, examples and package paths, ~/Zotero."""
    from paperflow.read import task as rt
    out = [str(_repo()), str(rt.BENCHMARK_DIR), str(default_pack()), str(HERE / "examples"),
           str(Path.home() / "Zotero")]
    out += [p for p in _package_paths(build) if p not in out]
    return out


def audit_session(rollout, work, markers, forbidden) -> dict:
    """paperflow.read.audit.audit_rollout, with view_image accepted when none of its paths leaves the sandbox."""
    from paperflow.read import audit as audit_mod
    a = audit_mod.audit_rollout(rollout, work, markers, forbidden)
    risky = [r for r in a["risky_tool_uses"] if r["tool"] != "view_image"]
    views = [c for c in a["calls"] if c["name"] == "view_image" or "view_image" in (c.get("nested") or [])]
    bad_views = [c["command"][:300] for c in views if any(p["class"] == "outside" for p in c["paths"])]
    a["view_image_calls"] = len(views)
    a["view_image_outside"] = bad_views
    a["risky_tool_uses_not_allowed"] = risky
    a["ok"] = not (a["outside_paths"] or a["outside_workdirs"] or a["benchmark_marker_hits"]
                   or a["forbidden_string_hits"] or risky or bad_views)
    return a


def run_agent(build: dict, backend_name: str = "codex", model: str = "auto", effort: str | None = "low",
              provider: str = "openai", timeout_s: float = 1800.0, label: str = "figspec", probe: bool = True,
              registry=None, mock_script: list | None = None, resolved: dict | None = None) -> dict:
    """One agent session on a built task, then the checks (pristine inputs) and the audit; returns the run record
    (also result/run_record.json)."""
    from providers.adapters import AgentTask, get_backend
    from providers.registry import load_registry
    reg = registry or (load_registry() if backend_name != "mock" else None)
    work, logs, result, pristine = (Path(build[k]) for k in ("work", "logs", "result", "pristine"))
    rec = {"runner": EXTRACT_VERSION, "run_id": build["run_id"], "paper_id": build["paper_id"], "started_utc": _now(),
           "backend": backend_name, "provider": provider, "reasoning_effort": effort, "model_requested": model,
           "code": code_hashes(), "task_text_frozen": task_text_sha256() == TASK_TEXT_SHA256}
    if resolved is not None:
        res_model = dict(resolved, resolved_for="batch")
    elif backend_name != "mock":
        res_model = resolve_model(backend_name, model, effort, provider, reg)
    else:
        res_model = {"model": model, "pick": None}
    rec["model"], rec["model_pick"] = res_model["model"], res_model["pick"]
    extra = codex_extra(build) if backend_name == "codex" else {}
    if mock_script is not None:
        extra["script"] = mock_script
    backend = get_backend(backend_name, reg)
    t = AgentTask(prompt=TASK_PROMPT, workdir=work, log_dir=logs, model=rec["model"], provider=provider,
                  reasoning_effort=effort, timeout_s=timeout_s, network=False, label=label, extra=extra)
    if backend_name == "codex":
        import subprocess
        from paperflow.read import audit as audit_mod
        rec["codex_profile"] = backend.profile(t)
        rec["codex_config"] = dict(extra.get("config") or {})
        rec["codex_version"] = subprocess.run(["codex", "--version"], capture_output=True, text=True,
                                              timeout=30).stdout.strip()
        if probe:
            pr = audit_mod.sandbox_probe(backend, t, probe_checks(build))
            rec["sandbox_probe"] = pr
            (logs / ".probe_canary").unlink(missing_ok=True)
            if pr.get("ok") is not True:
                rec["status"] = "sandbox_probe_failed"
                _write(result / "run_record.json", rec)
                raise RuntimeError(f"sandbox probe failed: {pr.get('failed') or pr.get('error')}")
    ar = backend.run(t)
    rec["agent"] = ar.to_dict()
    rec["finished_utc"] = _now()
    rec["status"], rec["wall_s"], rec["usage"] = ar.status, ar.wall_s, ar.usage
    now = _tree_hashes(work, skip=("out/",))
    rec["sandbox_inputs_changed"] = sorted(k for k, v in build["sandbox_files"].items()
                                           if not k.startswith("out/") and now.get(k) != v)
    rec["sandbox_new_files"] = sorted(k for k in now if k not in build["sandbox_files"])
    rec["outputs"] = collect_outputs(build)
    rep = check_outputs(result, pristine / "figures_index.json",
                        {p.stem: p for p in sorted((pristine / "targets").glob("*.json"))}, build["licence"])
    _write(result / "checks.json", rep)
    rec["checks"] = {"ok": rep["ok"], "n_errors": rep["n_errors"], "n_warnings": rep["n_warnings"],
                     "targets": {k: {"valid": v.get("valid"), "figures": v.get("figures")}
                                 for k, v in rep["targets"].items()}}
    sessions = [x.get("session_id") for x in (ar.attempts or []) if x.get("session_id")] or \
        ([ar.session_id] if ar.session_id else [])
    if backend_name == "codex" and sessions:
        from paperflow.read import task as rt
        markers, forbidden = rt.benchmark_markers(), forbidden_strings(build)
        audits = []
        for n, sid in enumerate(dict.fromkeys(sessions)):
            rf = backend.rollout_file(sid)
            if not rf:
                audits.append({"session_id": sid, "ok": None, "error": "rollout file not found"})
                continue
            a = audit_session(rf, work, markers, forbidden)
            _write(result / ("audit.json" if n == 0 else f"audit_attempt{n + 1}.json"), a)
            s_ = {k: a[k] for k in ("ok", "n_tool_calls", "tool_call_names", "nested_tool_calls", "outside_paths",
                                    "outside_workdirs", "sandbox_denials", "risky_tool_uses_not_allowed",
                                    "view_image_calls", "view_image_outside", "benchmark_marker_hits",
                                    "forbidden_string_hits", "rollout")}
            s_["session_id"] = sid
            audits.append(s_)
        rec["audit"] = dict(audits[-1], ok=all(x.get("ok") is True for x in audits), sessions=len(audits))
    _write(result / "run_record.json", rec)
    return rec


def collect_outputs(build: dict) -> dict:
    """Copy out/inventory.json and out/<target>.figspec.json to result/ (nothing else of out/)."""
    work, result = Path(build["work"]), Path(build["result"])
    names = ["inventory.json"] + [f"{t}.figspec.json" for t in build["targets"]]
    got = {}
    for n in names:
        p = work / "out" / n
        if p.is_file():
            shutil.copyfile(p, result / n)
            got[n] = _sha256(p)
    extra = sorted(p.relative_to(work / "out").as_posix() for p in (work / "out").rglob("*")
                   if p.is_file() and p.name not in names)
    return {"copied": got, "other_files_in_out": extra}


def recheck(run_dir) -> dict:
    """Harness re-check of a finished run (result/ against pristine/), written to result/checks.json."""
    run = Path(run_dir)
    build = _load(run / "logs" / "build.json")
    rep = check_outputs(run / "result", run / "pristine" / "figures_index.json",
                        {p.stem: p for p in sorted((run / "pristine" / "targets").glob("*.json"))}, build["licence"])
    _write(run / "result" / "checks.json", rep)
    return rep


# ================================================================================================ harness: render
def render_run(run_dir, targets_cfg, out_dir, formats=("pdf", "png"), targets_only=None) -> dict:
    """Render every spec figure of a finished run from OUR packages, one figure at a time, into out_dir:
    specs/<target>.figspec.json, figures/<target>/<figure_id>.{pdf,png} + .provenance.json, inventory.json,
    index.json.  Packages are linked as out_dir/pkgs/<dir> (symlinks) so that every recorded path is relative."""
    run, out = Path(run_dir), Path(out_dir)
    build = _load(run / "logs" / "build.json")
    targets = load_targets(targets_cfg) if not isinstance(targets_cfg, dict) else targets_cfg
    rr = _load(run / "result" / "run_record.json") if (run / "result" / "run_record.json").is_file() else {}
    checks = _load(run / "result" / "checks.json")
    inv = _load(run / "result" / "inventory.json")
    for d in ("specs", "figures", "pkgs"):
        (out / d).mkdir(parents=True, exist_ok=True)
    pk_index, links = {}, {}
    for tn, t in targets.items():
        for pname, p in t["packages"].items():
            base = Path(p["abs_path"]).name
            link = out / "pkgs" / base
            if link.is_symlink() or link.exists():
                if Path(os.path.realpath(link)) != Path(p["abs_path"]).resolve():
                    raise RuntimeError(f"{link} points elsewhere")
            else:
                link.symlink_to(Path(p["abs_path"]).resolve(), target_is_directory=True)
            rel = f"pkgs/{base}"
            links[(tn, pname)] = rel
            pj = _load(Path(p["abs_path"]) / "package.json")
            pk_index[rel] = {"target": tn, "name": pname, "run_id": pj.get("run", {}).get("run_id") or pj.get("run_id"),
                             "package_json_sha256": _sha256(Path(p["abs_path"]) / "package.json"),
                             "description": p.get("description"), "regenerate": p.get("regenerate")}
    idx = {"schema": EXAMPLE_SCHEMA, "paper": {"paper_id": build["paper_id"], "licence": build["licence"],
                                               "citation": (build.get("paper_meta") or {}).get("citation")},
           "run": _run_summary(build, rr, checks), "packages": pk_index,
           "how_to_check": HOW_TO_CHECK,
           "targets": {}, "not_drawn": []}
    cwd = os.getcwd()
    try:
        os.chdir(out)
        for tn in sorted(targets):
            if targets_only and tn not in targets_only:
                continue
            src = run / "result" / f"{tn}.figspec.json"
            if not src.is_file():
                continue
            spec_rel = f"specs/{tn}.figspec.json"
            shutil.copyfile(src, spec_rel)
            doc = _load(spec_rel)
            pkgs = {pname: links[(tn, pname)] for pname in targets[tn]["packages"]}
            figs = {}
            gaps = ((checks.get("targets") or {}).get(tn) or {}).get("gaps") or {}
            for f in doc["figures"]:
                fid = f["figure_id"]
                g = gaps.get(fid) or {}
                ent = {"figure_label": f["source"].get("figure_label"), "chart_type": f.get("chart_type"),
                       "expected": "drawable" if not g.get("gap_series") else "needs data the target lacks",
                       "needs": [x[2] for x in g.get("gaps", [])]}
                figs[fid] = _render_one(spec_rel, tn, fid, pkgs, ent, formats)
            idx["targets"][tn] = {"spec": spec_rel, "spec_sha256": _sha256(Path(spec_rel)), "figures": figs}
    finally:
        os.chdir(cwd)
    for e in inv.get("figures", []):
        if e.get("kind") != "result":
            idx["not_drawn"].append({"figure": e.get("figure"), "label": e.get("label"), "kind": e.get("kind"),
                                     "reason": e.get("reason")})
        else:
            for tn in targets:
                if not (e.get("specs") or {}).get(tn):
                    idx["not_drawn"].append({"figure": e.get("figure"), "label": e.get("label"), "kind": "result",
                                             "target": tn, "reproducible": (e.get("reproducible") or {}).get(tn),
                                             "reason": e.get("reason")})
    shutil.copyfile(run / "result" / "inventory.json", out / "inventory.json")
    _write(out / "index.json", idx)
    return idx


HOW_TO_CHECK = [
    "place each package at pkgs/<dir> next to this file: copy it, or regenerate it with its 'regenerate' command (a "
    "regenerated package has the same run_id and table files; its package.json differs only in volatile fields such "
    "as created_utc and wall times, which check reports as informational)",
    "python -m paperflow.plot check figures/<target>/<figure_id>.provenance.json (from any directory: package paths "
    "are recorded relative to the sidecar); PASS = data and image verified, PARTIAL (exit 6) = nothing failed but the "
    "image could not be verified here (e.g. another matplotlib version and no tolerant decision), FAIL = a mismatch",
    "python -m paperflow.plot.extract rerender . re-draws every figure with the current code and updates this file"]


def _render_one(spec_rel, tn, fid, pkgs, ent, formats, withhold=None) -> dict:
    """Render one spec figure into figures/<target>/ (cwd = the example directory), check it, and fill the index
    entry: status rendered / withheld / not_reproducible / failed, files, provenance, check, packages, notes."""
    from .errors import BindingError, MissingQuantity, PackageProblem, RenderError
    from .render import check as plot_check
    from .render import render as plot_render
    from .spec import SpecError
    ent = dict(ent, status=None, files=[], provenance=None, check=None, packages=[], detail=None, render_warnings=[])
    out = Path("figures") / tn
    stale = [out / f"{fid}.{x}" for x in ("pdf", "png", "svg", "provenance.json")]
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            res = plot_render(spec_rel, pkgs, str(out), figure_ids=[fid], formats=tuple(formats))
        ent["render_warnings"] = sorted({str(w.message) for w in caught if issubclass(w.category, UserWarning)})
        r = res[0]
        prov = _load(r["provenance"])
        ent["data_digest"] = prov["data_digest"]
        ent["packages"] = sorted({pkgs[n] for n in prov["packages"]})
        if withhold:
            for p in stale:
                if p.exists():
                    p.unlink()
            ent["status"], ent["detail"] = "withheld", withhold
        else:
            ent["status"] = "rendered"
            ent["files"] = [Path(p).as_posix() for p in r["files"].values()]
            ent["provenance"] = Path(r["provenance"]).as_posix()
            cr = plot_check(r["provenance"])
            ent["check"] = cr.status
            if cr.status != "PASS":
                ent["detail"] = [c for c in cr.to_dict()["checks"] if c["ok"] is not True][:5]
    except MissingQuantity as e:
        ent["status"], ent["detail"] = "not_reproducible", f"MissingQuantity: {e}"
    except (BindingError, RenderError, PackageProblem, SpecError, ValueError) as e:
        ent["status"], ent["detail"] = "failed", f"{type(e).__name__}: {e}"
    if ent["status"] != "rendered":
        for p in stale:
            if p.exists():
                p.unlink()
    ent["agrees_with_checks"] = (ent["status"] in ("rendered", "withheld")) == (ent["expected"] == "drawable")
    return ent


def rerender_example(example_dir, formats=("pdf", "png"), withhold=None) -> dict:
    """Re-render every spec figure of a committed example (examples/<paper>/: index.json, specs/<target>.figspec.json)
    from the packages placed at <example_dir>/pkgs/<dir> (index.json 'packages'), with the current code; updates the
    figure entries of index.json and its how_to_check.  ``withhold`` {(target, figure_id): reason}: drawable figures
    that are not shipped (e.g. series that coincide), recorded with the reason."""
    ex = Path(example_dir).resolve()
    idx = _load(ex / "index.json")
    withhold = withhold or {}
    by_target = {}
    for rel, p in idx["packages"].items():
        if not (ex / rel / "package.json").is_file():
            raise FileNotFoundError(f"{ex / rel}: place the package there first ({p.get('regenerate')})")
        by_target.setdefault(p["target"], {})[p["name"]] = rel
    cwd = os.getcwd()
    try:
        os.chdir(ex)
        for tn, t in idx["targets"].items():
            spec_rel = t["spec"]
            doc = _load(spec_rel)
            figs = {}
            for f in doc["figures"]:
                fid = f["figure_id"]
                old = (t.get("figures") or {}).get(fid) or {}
                ent = {"figure_label": f["source"].get("figure_label"), "chart_type": f.get("chart_type"),
                       "expected": old.get("expected", "drawable"), "needs": old.get("needs", [])}
                figs[fid] = _render_one(spec_rel, tn, fid, by_target[tn], ent, formats, withhold.get((tn, fid)))
            t["figures"] = figs
            t["spec_sha256"] = _sha256(Path(spec_rel))
    finally:
        os.chdir(cwd)
    idx["how_to_check"] = HOW_TO_CHECK
    _write(ex / "index.json", idx)
    return idx


def _run_summary(build: dict, rr: dict, checks: dict) -> dict:
    ag = rr.get("agent") or {}
    au = rr.get("audit") or {}
    pr = rr.get("sandbox_probe") or {}
    return {"run_id": build["run_id"], "builder": build.get("builder"), "backend": rr.get("backend"),
            "model": rr.get("model"), "reasoning_effort": rr.get("reasoning_effort"),
            "codex_version": rr.get("codex_version"), "status": rr.get("status"), "wall_s": rr.get("wall_s"),
            "usage": {k: v for k, v in (rr.get("usage") or {}).items() if k != "rollout_total"},
            "task_text_sha256": build.get("task_text_sha256"), "extract_sha256": (build.get("code") or {})
            .get("extract_sha256"), "n_figures_indexed": build.get("n_figures"), "n_images": build.get("n_images"),
            "leak_check_ok": (build.get("leak_check") or {}).get("ok"),
            "sandbox_probe": f"{pr.get('n_checks', 0) - len(pr.get('failed') or [])}/{pr.get('n_checks', 0)}"
            if pr else None, "audit_ok": au.get("ok"), "view_image_calls": au.get("view_image_calls"),
            "checks_ok": checks.get("ok"), "check_errors": checks.get("n_errors"),
            "session_status": ag.get("status")}


# ================================================================================================ CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m paperflow.plot.extract", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("index", help="print the figure index of a paper (no agent)")
    p.add_argument("--paper", required=True)
    p.add_argument("--mineru-dir")
    p.add_argument("--json", action="store_true")
    for name in ("build", "run"):
        p = sub.add_parser(name, help="build a sandbox" + (" and run the agent, checks and audit" if name == "run"
                                                            else ""))
        p.add_argument("--paper", required=True)
        p.add_argument("--targets", required=True, help="targets config JSON (package paths relative to it)")
        p.add_argument("--mineru-dir")
        p.add_argument("--root")
        p.add_argument("--label", default="")
        if name == "run":
            p.add_argument("--backend", default="codex")
            p.add_argument("--model", default="auto")
            p.add_argument("--effort", default="low")
            p.add_argument("--provider", default="openai")
            p.add_argument("--timeout", type=float, default=1800.0)
            p.add_argument("--no-probe", action="store_true")
    p = sub.add_parser("check", help="re-check a finished run against its pristine inputs")
    p.add_argument("run_dir")
    p = sub.add_parser("render", help="render a finished run's specs from the target packages")
    p.add_argument("run_dir")
    p.add_argument("--targets", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--formats", default="pdf,png")
    p = sub.add_parser("rerender", help="re-render a committed example from pkgs/<dir> with the current code")
    p.add_argument("example_dir")
    p.add_argument("--formats", default="pdf,png")
    p.add_argument("--withhold", action="append", default=[], help="TARGET/FIGURE_ID=REASON (drawable, not shipped)")
    a = ap.parse_args(argv)
    if a.cmd == "index":
        d = Path(a.mineru_dir) if a.mineru_dir else default_pack() / "papers" / a.paper / "mineru4"
        idx = figure_index(d, a.paper)
        if a.json:
            print(json.dumps(idx, indent=1, ensure_ascii=False))
        else:
            for f in idx["figures"]:
                print(f"{f['figure']:>14}  p{f['pages']}  {len(f['images'])} image(s)  {len(f['mentions'])} mention(s)  "
                      f"{(f['caption'] or '')[:80]}")
        return 0
    if a.cmd in ("build", "run"):
        b = build_task(a.paper, a.targets, mineru_dir=a.mineru_dir, root=a.root, label=a.label)
        print(f"built {b['run_dir']} ({b['n_figures']} figures, {b['n_images']} images; leak check ok)")
        if a.cmd == "build":
            return 0
        rec = run_agent(b, a.backend, a.model, a.effort, a.provider, a.timeout, probe=not a.no_probe)
        print(json.dumps({k: rec.get(k) for k in ("run_id", "model", "status", "wall_s", "checks", "audit")},
                         indent=1, ensure_ascii=False, default=str)[:4000])
        return 0 if rec.get("checks", {}).get("ok") and (rec.get("audit") or {}).get("ok", True) else 1
    if a.cmd == "check":
        rep = recheck(a.run_dir)
        print_report(rep)
        return 0 if rep["ok"] else 1
    if a.cmd == "rerender":
        wh = {}
        for w in a.withhold:
            key, _sep, reason = w.partition("=")
            tn, _s, fid = key.partition("/")
            wh[(tn, fid)] = reason
        idx = rerender_example(a.example_dir, tuple(x for x in a.formats.split(",") if x), wh)
        for tn, t in idx["targets"].items():
            for fid, e in t["figures"].items():
                print(f"{tn}/{fid}: {e['status']}{' check ' + e['check'] if e['check'] else ''}"
                      f"{'  ' + str(e['detail'])[:160] if e['detail'] else ''}")
        return 0
    if a.cmd == "render":
        idx = render_run(a.run_dir, a.targets, a.out, tuple(x for x in a.formats.split(",") if x))
        for tn, t in idx["targets"].items():
            for fid, e in t["figures"].items():
                print(f"{tn}/{fid}: {e['status']}{' check ' + e['check'] if e['check'] else ''}"
                      f"{'  ' + str(e['detail'])[:160] if e['detail'] else ''}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
