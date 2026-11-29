"""Blind paper pack for an unseen-results reproduction run (meeting 2026-11-04, T3).

A blind pack is the paper text a coding agent may read when it must not see the paper's target results.  It is built
from the MinerU 4 parse of the paper (literature_pack/papers/<id>/mineru4/: content_list.json + images/) and a
trusted-side spec that classifies content blocks by what they carry, not by their position in the paper:

    keep        method, equations, topology, case set-up, parameters and input tables (default)
    drop        a block that carries target results (result text, result figures and tables, highlights)
    sentences   keep the block but remove the listed sentences (a result claim inside an abstract, a set-up paragraph
                that also states a validation outcome, ...)

Each spec entry names the block by index AND by the sha256 prefix of its text, so a re-parse that shifts blocks is
refused instead of silently redacting the wrong block.  Images are copied only for kept image/chart/table/equation
blocks.  After filtering, a residual scan looks for (a) sealed result values with >= 3 significant digits (the same
rule as runner/redact.py) and (b) result keywords; every hit is listed in the manifest for the reviewer, and sealed
value hits fail the build unless the spec lists them as accepted exposures.

Outputs (in <out>/):
    full.md, pages.md     the rendered blind text (paperflow.read.mineru.render_pages of the filtered blocks)
    images/               images of kept blocks only
Next to it (trusted side, never staged; the reasons for each block stay in the spec):
    <out>.blind_manifest.json  per block: index, page, type, class, action, sha256 of original and kept text, images
                          kept or withheld; the residual scan; the declared exposures (inputs that are paper outputs,
                          e.g. a validation set-up that fixes a calibrated value); hashes of every output file
    <out>.source_map.json line of pages.md -> (page, block index) for every kept block

The unredacted paper stays in the literature pack; the manifest holds hashes and counts of what was removed, never
the removed text.  Usage:
    python -m paperflow.repro.runner.blindpack <mineru4_dir> <spec.json> <out_dir> [--sealed values.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Iterable, Mapping, Optional

from ...read.mineru import render_pages
from . import redact as RD

SCHEMA_SPEC = "ai4r-blind-spec/1"
SCHEMA_MANIFEST = "ai4r-blind-manifest/1"
IMAGE_TYPES = ("image", "chart", "table", "equation")
PLACEHOLDER_FIG = "[{label} withheld from the blind pack: it shows results]"
PLACEHOLDER_TEXT = "[text withheld from the blind pack: it states results]"
DEFAULT_KEYWORDS = ("iteration", "iterations", "converged", "convergence", "fewer", "less iteration", "faster",
                    "speed", "precision", "the same as", "validated", "compared", "comparison")


class BlindError(ValueError):
    pass


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def block_text(b: Mapping) -> str:
    """The text a block carries (text, equation LaTeX, captions and table body), used for the identity hash."""
    parts = [str(b.get("text") or "")]
    for k in ("image_caption", "chart_caption", "table_caption", "table_footnote", "image_footnote", "list_items"):
        v = b.get(k)
        if isinstance(v, list):
            parts += [str(x) for x in v]
    parts.append(str(b.get("table_body") or ""))
    return "\n".join(p for p in parts if p)


def _sentences_replaced(text: str, pairs) -> tuple:
    """(new text, n replaced): each {old, new} pair (old matched whitespace-insensitively) must be found."""
    n = 0
    for pr in pairs or []:
        parts = [re.escape(x) for x in str(pr["old"]).split()]
        rx = re.compile(r"\s*".join(parts))
        new, k = rx.subn(lambda _m: str(pr["new"]), text)
        if k == 0:
            raise BlindError(f"sentence to replace not found in block: {str(pr['old'])[:60]!r}")
        text, n = new, n + k
    return text, n


def _sentences_removed(text: str, drops: Iterable[str]) -> tuple:
    """(new text, n removed): every listed sentence (whitespace-insensitive substring) is cut out; a listed sentence
    that is not found is an error (the spec is stale)."""
    n = 0
    for s in drops:
        parts = [re.escape(p) for p in str(s).split()]
        if not parts:
            continue
        rx = re.compile(r"\s*".join(parts))
        new, k = rx.subn("", text)
        if k == 0:
            raise BlindError(f"sentence not found in block: {s[:60]!r}")
        text, n = new, n + k
    return re.sub(r"[ \t]{2,}", " ", text).strip(), n


_MATH = re.compile(r"\$[^$]*\$")


def joined_numbers(line: str) -> str:
    """The line with digits, dots and minus signs inside $...$ joined ('$1 . 0 5 5 3$' -> '$1.0553$'), so that the
    value scan sees numbers the PDF-to-markdown parse spelled out character by character."""
    return _MATH.sub(lambda m: re.sub(r"(?<=[\d.])\s+(?=[\d.])", "", m.group(0)), line)


def _label_of(b: Mapping) -> str:
    caps = b.get("image_caption") or b.get("chart_caption") or b.get("table_caption") or []
    for c in caps:
        m = re.match(r"\s*((?:Fig\.|Figure|Table)\s*[A-Za-z]?\d+[a-z]?)", str(c))
        if m:
            return m.group(1)
    return "figure" if b.get("type") in ("image", "chart") else str(b.get("type"))


def manifest_path(pack_dir) -> Path:
    """The manifest sits next to the pack (<pack>.blind_manifest.json), so the pack folder holds only what is staged."""
    pack_dir = Path(pack_dir)
    return pack_dir.with_name(pack_dir.name + ".blind_manifest.json")


def load_spec(path) -> dict:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    if spec.get("schema") != SCHEMA_SPEC:
        raise BlindError(f"spec schema is {spec.get('schema')!r}, expected {SCHEMA_SPEC}")
    return spec


def build(mineru_dir, spec: Mapping, out_dir, *, sealed: Iterable = (), inputs: Iterable = (),
          keywords: Iterable[str] = DEFAULT_KEYWORDS) -> dict:
    src = Path(mineru_dir)
    out = Path(out_dir)
    cl_path = src / "content_list.json"
    cl_bytes = cl_path.read_bytes()
    want = (spec.get("source") or {}).get("content_list_sha256")
    if want and hashlib.sha256(cl_bytes).hexdigest() != want:
        raise BlindError("content_list.json differs from the one the spec was written for")
    blocks = json.loads(cl_bytes.decode("utf-8"))
    entries = {}
    for e in spec.get("blocks") or []:
        i = int(e["i"])
        if i in entries:
            raise BlindError(f"block {i} listed twice")
        if not 0 <= i < len(blocks):
            raise BlindError(f"block {i} out of range")
        pre = str(e.get("sha256_prefix") or "")
        got = sha256_text(block_text(blocks[i]))
        if len(pre) < 8 or not got.startswith(pre):
            raise BlindError(f"block {i}: text hash {got[:12]} does not start with {pre!r}")
        if e.get("action") not in ("keep", "drop", "sentences"):
            raise BlindError(f"block {i}: unknown action {e.get('action')!r}")
        entries[i] = e
    if out.exists() and any(out.iterdir()):
        raise BlindError(f"{out} is not empty")
    if manifest_path(out).exists():
        raise BlindError(f"{manifest_path(out)} exists already")
    out.mkdir(parents=True, exist_ok=True)

    kept, rows, img_keep, img_drop = [], [], [], []
    for i, b in enumerate(blocks):
        e = entries.get(i, {"action": "keep", "class": spec.get("default_class", "method_or_input")})
        act = e["action"]
        orig = block_text(b)
        row = {"i": i, "page": int(b.get("page_idx", 0)) + 1, "type": b.get("type"), "class": e.get("class"),
               "action": act, "sha256_original": sha256_text(orig)}
        img = b.get("img_path")
        if act == "drop":
            if b.get("type") in ("image", "chart", "table"):
                nb = {"type": "text", "page_idx": b.get("page_idx", 0),
                      "text": PLACEHOLDER_FIG.format(label=_label_of(b))}
            else:
                nb = {"type": "text", "page_idx": b.get("page_idx", 0), "text": PLACEHOLDER_TEXT}
            if e.get("insert_text"):
                nb["text"] += " " + str(e["insert_text"])
                row["inserted_text"] = True
            kept.append((i, nb))
            if img:
                img_drop.append(img)
            row["sha256_kept"] = None
        elif act == "sentences":
            nb = dict(b)
            if b.get("type") not in ("text", "list"):
                raise BlindError(f"block {i}: sentence removal only on text blocks")
            txt, nrep = _sentences_replaced(str(b.get("text") or ""), e.get("replace"))
            new, n = _sentences_removed(txt, e.get("drop_sentences") or [])
            nb["text"] = new + (" " + PLACEHOLDER_TEXT if n else "")
            if e.get("insert_text"):
                nb["text"] += " " + str(e["insert_text"])
            kept.append((i, nb))
            row["sentences_removed"] = n
            row["sentences_replaced"] = nrep
            row["sha256_kept"] = sha256_text(block_text(nb))
        else:
            if img and b.get("type") in ("image", "chart"):
                cap = " ".join(str(c) for c in (b.get("image_caption") or b.get("chart_caption") or []))
                kept.append((i, {"type": "text", "page_idx": b.get("page_idx", 0),
                                 "text": f"{cap}\n![{_label_of(b)}](images/{Path(img).name})".strip()}))
            else:
                kept.append((i, b))
            row["sha256_kept"] = row["sha256_original"]
            if img and b.get("type") in IMAGE_TYPES:
                img_keep.append(img)
        rows.append(row)

    # render; the source map follows the page renderer block by block
    nblocks = [nb for _, nb in kept]
    pages = render_pages(nblocks)
    (out / "pages.md").write_bytes(pages.encode("utf-8"))
    (out / "full.md").write_bytes(pages.encode("utf-8"))
    smap, lines = [], pages.split("\n")
    li = 0
    for i, nb in kept:
        probe = str(nb.get("text") or "").strip().split("\n")[0][:40]
        if not probe:
            continue
        while li < len(lines) and probe not in lines[li]:
            li += 1
        if li < len(lines):
            smap.append({"line": li + 1, "block": i, "page": int(nb.get("page_idx", 0)) + 1})
    side = manifest_path(out).with_name(out.name + ".source_map.json")
    side.write_text(json.dumps(smap, indent=1) + "\n", encoding="utf-8")

    if img_keep:
        (out / "images").mkdir()
    for rel in img_keep:
        p = src / rel
        if p.is_file() and not p.is_symlink():
            shutil.copyfile(p, out / "images" / p.name)

    # residual scan (on a copy whose LaTeX-spaced numbers, e.g. '1 . 0 5 5 3', are joined line by line)
    sealed_vals = []
    for v in sealed:
        if isinstance(v, Mapping):
            if v.get("class") == "input":
                continue
            v = v.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            sealed_vals.append(float(v))
    scan_lines = [joined_numbers(x) for x in pages.split("\n")]
    probe_text, _ = RD.redact_text("\n".join(scan_lines), (), sealed_vals, list(inputs), "@@HIT@@")
    hits = []
    for ln, line in enumerate(probe_text.split("\n"), 1):
        if "@@HIT@@" in line:
            hits.append({"line": ln, "tokens": re.findall(RD._NUMBER, scan_lines[ln - 1])[:12]})
    accepted = {str(x.get("token")) for x in spec.get("exposures") or []}
    unaccepted = [h for h in hits if not set(h["tokens"]) & accepted]
    kw = []
    for ln, line in enumerate(pages.split("\n"), 1):
        low = line.lower()
        found = sorted({k for k in keywords if k in low})
        if found:
            kw.append({"line": ln, "keywords": found})
    manifest = {
        "schema": SCHEMA_MANIFEST, "paper_id": spec.get("paper_id"), "spec_sha256": sha256_text(
            json.dumps(spec, sort_keys=True, ensure_ascii=False)),
        "source": {"content_list_sha256": hashlib.sha256(cl_bytes).hexdigest(), "dir": src.name},
        "counts": {"blocks": len(blocks), "dropped": sum(r["action"] == "drop" for r in rows),
                   "sentence_edited": sum(r["action"] == "sentences" for r in rows),
                   "images_kept": len(img_keep), "images_withheld": len(img_drop)},
        "images_withheld": sorted(Path(x).name for x in img_drop),
        "blocks": rows,
        "exposures": spec.get("exposures") or [],
        "residual_scan": {"sealed_value_hits": hits, "sealed_value_hits_unaccepted": unaccepted,
                          "n_sealed_values": len(sealed_vals), "keyword_hits": kw},
        "outputs": {n: hashlib.sha256((out / n).read_bytes()).hexdigest() for n in ("full.md", "pages.md")},
        "images": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted((out / "images").glob("*"))} if (out / "images").is_dir() else {},
        "note": "trusted-side record, kept next to the pack and never staged; block reasons are in the spec",
    }
    manifest_path(out).write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if unaccepted:
        raise BlindError(f"{len(unaccepted)} line(s) still carry sealed result values: "
                         f"{[h['line'] for h in unaccepted][:10]} (see blind_manifest.json)")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m paperflow.repro.runner.blindpack", description=__doc__.split("\n")[0])
    ap.add_argument("mineru_dir")
    ap.add_argument("spec")
    ap.add_argument("out_dir")
    ap.add_argument("--sealed", help="JSON list of sealed result values (numbers or {value, class})")
    ap.add_argument("--inputs", help="JSON list of input values that are never treated as results")
    a = ap.parse_args(argv)
    sealed = json.loads(Path(a.sealed).read_text()) if a.sealed else []
    inputs = json.loads(Path(a.inputs).read_text()) if a.inputs else []
    try:
        m = build(a.mineru_dir, load_spec(a.spec), a.out_dir, sealed=sealed, inputs=inputs)
    except BlindError as e:
        print(json.dumps({"error": str(e)}, indent=1))
        return 2
    print(json.dumps({"counts": m["counts"], "keyword_hits": len(m["residual_scan"]["keyword_hits"]),
                      "sealed_value_hits": len(m["residual_scan"]["sealed_value_hits"])}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
