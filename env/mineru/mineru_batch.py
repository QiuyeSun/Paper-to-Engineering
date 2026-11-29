#!/usr/bin/env python3
"""mineru_batch.py - parse every PDF of one directory with MinerU 4.x in ONE process, one output folder per PDF.

The VLM engine of the standard/advanced tiers (vLLM) takes about 67 s to start on gpu-host. `mineru-kit parse DIR`
also starts it once, but it stops the whole batch at the first failing file and records no per-file timing. This
driver calls the same library functions as `mineru-kit parse -f zip` (mineru.parser.parse, then
mineru.kit.common.save_parse_result) for each PDF in turn, so every output folder holds the same files as a single
`run_mineru.sh` call, plus per-paper timing, page counts and peak VRAM. A failing paper is recorded and the batch
goes on.

Normally started by `bash env/mineru/run_mineru.sh INPUT_DIR OUTPUT_DIR [BACKEND]` (it resolves the env, sets the
GPU and the offline/telemetry variables and runs this file with the env's `python -I`). Direct use:

    <env>/bin/python -I env/mineru/mineru_batch.py --input DIR --output OUT [--tier standard] [--label NAME]
        [--ocr-mode auto] [--pages RANGE] [--force] [--keep-zip] [--no-warmup] [--no-model-hash] [--command STR]

Input: the regular files (or symlinks to files) named *.pdf directly inside DIR, sorted by name; hidden files are
skipped. Output, per PDF:  OUT/<pdf stem>/<label>/  (label defaults to the tier)
    markdown.md               reading text: display formulas as $$...$$ with \\tag{n}; simple tables as pipe tables,
                              merged-cell tables as HTML
    middle_json.json          MinerU middle JSON (pages -> blocks with bbox): the full-fidelity record
    structured_content.json   MinerU structured content
    content_list.json         Content List V1 (flat blocks; page_idx 0-based; bbox on a 0-1000 scale)
    content_list_v2.json      Content List V2 (page-major)
    images/                   page_<idx>_<kind>_<n>.jpg crops of figures, charts, tables and display equations
    <stem>.mineru.zip         only with --keep-zip: the raw save_parse_result zip the files above come from
    run_info.json             status, input sha256, pages, parse/export/wall seconds, peak VRAM, block counts, versions
and OUT/batch_info.json: versions, tier, environment, model file hashes, warm-up time, one row per PDF, totals.
batch_info.json is rewritten after every paper, so an interrupted batch keeps what it finished; re-running skips
every folder whose run_info.json says "ok" for the same input sha256, tier and page range (use --force to redo).
A non-empty output folder that is not such a finished result is never overwritten without --force.

Exit status: 0 when every PDF is ok or skipped, 2 when at least one failed or was refused, 1 on a usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

SCHEMA_RUN = "ai4r-mineru-run/v1"
SCHEMA_BATCH = "ai4r-mineru-batch/v1"
TIERS = ("flash", "basic", "standard", "advanced")
VLM_TIERS = ("standard", "advanced")
# files a finished output folder may hold; --force removes exactly these (and images/) before re-parsing
KNOWN_FILES = ("markdown.md", "middle_json.json", "structured_content.json", "content_list.json",
               "content_list_v2.json", "run_info.json")
VERSION_PACKAGES = ("mineru", "mineru-vl-utils", "mineru-llama-cpp", "docvortex", "torch", "torchvision", "vllm",
                    "transformers", "onnxruntime", "modelscope", "pypdfium2")
ENV_KEYS = ("CUDA_VISIBLE_DEVICES", "MINERU_MODEL_SOURCE", "MINERU_HOME", "VLLM_USE_FLASHINFER_SAMPLER",
            "VLLM_NO_USAGE_STATS", "DO_NOT_TRACK", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")


def say(msg: str) -> None:
    print(f"[mineru_batch] {msg}", file=sys.stderr, flush=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def dump_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---- input / output layout ------------------------------------------------------------------------------------
def discover(input_dir: Path) -> list[Path]:
    """*.pdf directly inside input_dir (files or symlinks to files), sorted by name, hidden files skipped."""
    input_dir = Path(input_dir)
    if not input_dir.is_dir():
        raise NotADirectoryError(input_dir)
    pdfs = [p for p in sorted(input_dir.iterdir(), key=lambda p: p.name)
            if not p.name.startswith(".") and p.suffix.lower() == ".pdf" and p.is_file()]
    stems = [p.stem.lower() for p in pdfs]  # case-insensitive: macOS/Windows output folders would collide
    dup = sorted({s for s in stems if stems.count(s) > 1})
    if dup:
        raise ValueError(f"two inputs share an output name (stem, ignoring case): {dup}")
    return pdfs


def out_dir_for(out_root: Path, pdf: Path, label: str) -> Path:
    return Path(out_root) / pdf.stem / label


def finished_info(out: Path) -> dict | None:
    f = Path(out) / "run_info.json"
    if not f.is_file():
        return None
    try:
        info = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def is_done(out: Path, input_sha256: str, tier: str, pages: str) -> bool:
    info = finished_info(out)
    return bool(info and info.get("status") == "ok" and info.get("input_sha256") == input_sha256
                and info.get("mineru_tier") == tier and (info.get("page_range") or "") == (pages or "")
                and (Path(out) / "markdown.md").is_file() and (Path(out) / "middle_json.json").is_file())


def clear_known(out: Path) -> None:
    """Remove only the files this driver writes (never an arbitrary tree)."""
    out = Path(out)
    for name in KNOWN_FILES:
        p = out / name
        if p.is_file() or p.is_symlink():
            p.unlink()
    for p in out.glob("*.mineru.zip"):
        p.unlink()
    img = out / "images"
    if img.is_dir() and not img.is_symlink():
        for f in img.iterdir():
            if f.is_file() or f.is_symlink():
                f.unlink()
        img.rmdir()


def safe_extract(zip_path: Path, dest: Path) -> list[str]:
    """Extract a zip into dest, refusing absolute paths, '..', drive letters, backslashes and symlink members."""
    dest = Path(dest).resolve()
    names = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            n = info.filename
            if n.startswith(("/", "\\")) or "\\" in n or ":" in n or ".." in Path(n).parts:
                raise ValueError(f"unsafe member name in {zip_path}: {n!r}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"symlink member in {zip_path}: {n!r}")
            target = (dest / n).resolve()
            if target != dest and dest not in target.parents:
                raise ValueError(f"member escapes the output folder: {n!r}")
            names.append(n)
        for info in z.infolist():
            if info.is_dir():
                (dest / info.filename).mkdir(parents=True, exist_ok=True)
                continue
            target = dest / info.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return names


def block_counts(content_list) -> dict:
    counts: dict = {}
    for b in content_list if isinstance(content_list, list) else []:
        t = b.get("type") if isinstance(b, dict) else None
        counts[str(t)] = counts.get(str(t), 0) + 1
    return dict(sorted(counts.items()))


# ---- environment records --------------------------------------------------------------------------------------
def package_versions() -> dict:
    import importlib.metadata as md
    out = {}
    for n in VERSION_PACKAGES:
        try:
            out[n] = md.version(n)
        except md.PackageNotFoundError:
            pass
    return out


def gpu_info() -> dict | None:
    try:
        import torch
        if torch.cuda.is_available():
            return {"cuda": torch.version.cuda,
                    "devices": [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]}
    except Exception:
        pass
    return None


def hash_model_tree(base: Path, repos: list[tuple[str, str]]) -> dict:
    """Same digest as install_mineru.sh step 'lock' (# model_files_sha256): for every repo dir in name order, every
    file in path order, the line '<path relative to base> <sha256>\\n' is fed to one running sha256."""
    base = Path(base)
    allh = hashlib.sha256()
    out = {}
    for name, remote in sorted(repos):
        d = base / name
        if not d.is_dir():
            continue
        rh = hashlib.sha256()
        n = size = 0
        for f in sorted(p for p in d.rglob("*") if p.is_file()):
            rel = f.relative_to(base).as_posix()
            line = f"{rel} {sha256_file(f)}\n".encode()
            allh.update(line)
            rh.update(line)
            n += 1
            size += f.stat().st_size
        out[name] = {"remote": remote, "files": n, "bytes": size, "sha256": rh.hexdigest()}
    return {"base_dir": str(base), "repos": out, "model_files_sha256": allh.hexdigest()}


def model_manifest() -> dict:
    from mineru.config import get_config
    from mineru.model import registry as reg
    base = Path(get_config().model.base_dir).expanduser()
    repos = [(r.name, "modelscope:" + str(r.repos.get("modelscope", "?")))
             for r in vars(reg).values() if hasattr(r, "repos") and hasattr(r, "name")]
    return hash_model_tree(base, repos)


class VramSampler:
    """Polls NVML memory.used of the GPUs named in CUDA_VISIBLE_DEVICES (all GPUs when unset) every 0.25 s.
    NVML counts every process on the device (vLLM runs its engine in a child process)."""

    def __init__(self, interval: float = 0.25):
        self.interval = interval
        self.samples: list[tuple[float, str, int]] = []
        self._stop = threading.Event()
        self._thread = None
        self.ok = False

    def start(self) -> "VramSampler":
        try:
            import pynvml
            pynvml.nvmlInit()
            vis = os.environ.get("CUDA_VISIBLE_DEVICES")
            idx = [int(x) for x in vis.split(",") if x.strip().isdigit()] if vis else \
                list(range(pynvml.nvmlDeviceGetCount()))
            handles = [(str(i), pynvml.nvmlDeviceGetHandleByIndex(i)) for i in idx]
        except Exception as e:  # no NVML: timing still works
            say(f"VRAM sampling off ({type(e).__name__})")
            return self
        self.ok = True

        def run():
            while not self._stop.is_set():
                t = time.monotonic()
                for i, h in handles:
                    try:
                        self.samples.append((t, i, pynvml.nvmlDeviceGetMemoryInfo(h).used // (1 << 20)))
                    except Exception:
                        pass
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return self

    def peak(self, t0: float, t1: float | None = None) -> dict:
        t1 = time.monotonic() if t1 is None else t1
        out: dict = {}
        for t, i, m in list(self.samples):
            if t0 <= t <= t1:
                out[i] = max(out.get(i, 0), m)
        return out

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)


# ---- the two MinerU calls (replaced by fakes in the tests) --------------------------------------------------------
def mineru_parse(pdf: Path, tier: str, ocr_mode: str, pages: str):
    from mineru.parser import parse
    return parse(pdf, tier=tier, ocr_mode=ocr_mode, image_analysis=True, page_range=pages or "")


def mineru_export(result, out: Path, stem: str, keep_zip: bool) -> dict:
    """save_parse_result(-f zip) as mineru-kit does, unpack it, render Content List V1/V2 from middle_json.json
    (the same steps as run_mineru.sh). Returns {"parsed_pages", "content_list_types", "n_images"}."""
    from mineru.kit.common import save_parse_result
    from mineru.parser import ParseResult
    from mineru.render import render_content_list, render_content_list_v2
    out = Path(out)
    zp = out / f"{stem}.mineru.zip"
    save_parse_result(result, zp, "zip")
    safe_extract(zp, out)
    res = ParseResult.from_json((out / "middle_json.json").read_text(encoding="utf-8"))
    cl = render_content_list(res.middle_json)
    (out / "content_list.json").write_text(json.dumps(cl, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "content_list_v2.json").write_text(json.dumps(render_content_list_v2(res.middle_json), ensure_ascii=False,
                                                         indent=1), encoding="utf-8")
    if not keep_zip:
        zp.unlink()
    img = out / "images"
    return {"parsed_pages": len(res.pages), "content_list_types": block_counts(cl),
            "n_images": len([p for p in img.iterdir() if p.is_file()]) if img.is_dir() else 0}


def pdf_page_count(pdf: Path) -> int | None:
    try:
        import pypdfium2
        doc = pypdfium2.PdfDocument(str(pdf))
        try:
            return len(doc)
        finally:
            doc.close()
    except Exception:
        return None


# ---- batch ------------------------------------------------------------------------------------------------------
def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--input", required=True, type=Path, help="directory with the PDFs")
    ap.add_argument("--output", required=True, type=Path, help="output root (one <stem>/<label>/ folder per PDF)")
    ap.add_argument("--tier", default="standard", choices=TIERS)
    ap.add_argument("--label", default=None, help="name of the per-PDF output folder (default: the tier)")
    ap.add_argument("--ocr-mode", default="auto", choices=("auto", "txt", "ocr"))
    ap.add_argument("--pages", default="", help="page range for every PDF, e.g. '1-5,8' (default: all pages)")
    ap.add_argument("--force", action="store_true", help="re-parse finished folders and overwrite non-empty ones")
    ap.add_argument("--keep-zip", action="store_true", help="keep the raw <stem>.mineru.zip in each folder")
    ap.add_argument("--no-warmup", action="store_true", help="skip the 1-page warm-up parse (VLM tiers)")
    ap.add_argument("--no-model-hash", action="store_true", help="skip hashing the model files (about 3 GB)")
    ap.add_argument("--command", default=None, help="command line to record (set by run_mineru.sh)")
    return ap.parse_args(argv)


def run_batch(a, parse_fn=mineru_parse, export_fn=mineru_export, sampler=None, env_info=True) -> int:
    label = a.label or a.tier
    pdfs = discover(a.input)
    if not pdfs:
        say(f"no *.pdf in {a.input}")
        return 1
    out_root = Path(a.output)
    out_root.mkdir(parents=True, exist_ok=True)
    started = time.time()
    batch = {
        "schema": SCHEMA_BATCH, "status": "running", "input_dir": str(Path(a.input).resolve()),
        "output_dir": str(out_root.resolve()), "label": label, "mineru_tier": a.tier, "ocr_mode": a.ocr_mode,
        "page_range": a.pages or "", "image_analysis": True, "keep_zip": bool(a.keep_zip), "force": bool(a.force),
        "command": a.command or " ".join([sys.executable, "-I"] + sys.argv), "host": socket.gethostname(),
        "python": platform.python_version(), "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "env": {k: os.environ.get(k) for k in ENV_KEYS},
        "versions": package_versions() if env_info else {}, "gpu": gpu_info() if env_info else None,
        "models": None, "warmup": None, "papers": [], "totals": None,
        "timing_note": "parse_s = mineru.parser.parse(); export_s = zip export + unpack + content-list rendering; "
                       "wall_s = both. The VLM engine starts once, in the warm-up (or else in the first parsed paper: "
                       "run_info.engine_already_started is false there).",
    }
    bfile = out_root / "batch_info.json"
    if bfile.is_file():  # keep the record of an earlier batch into the same output root
        try:
            prev = json.loads(bfile.read_text(encoding="utf-8")).get("started_utc")
        except (OSError, ValueError, AttributeError):
            prev = None
        tag = "".join(c for c in str(prev or int(started)) if c.isalnum())
        os.replace(bfile, out_root / f"batch_info.{tag}.json")
    dump_json(bfile, batch)
    if env_info and not a.no_model_hash:
        t = time.monotonic()
        try:
            batch["models"] = model_manifest()
            batch["models"]["hash_s"] = round(time.monotonic() - t, 2)
            say(f"model files sha256 {batch['models']['model_files_sha256']} ({batch['models']['hash_s']} s)")
        except Exception as e:
            batch["models"] = {"error": f"{type(e).__name__}: {e}"}
        dump_json(bfile, batch)
    state = {"parsed": False}  # True once a parse call returned: the VLM engine is running from then on
    own_sampler = sampler is None
    sampler = sampler or VramSampler().start()
    try:
        if a.tier in VLM_TIERS and not a.no_warmup:
            t0 = time.monotonic()
            say(f"warm-up: page 1 of {pdfs[0].name} (starts the VLM engine and loads the models)")
            try:
                parse_fn(pdfs[0], a.tier, a.ocr_mode, "1")
                state["parsed"] = True
                batch["warmup"] = {"input": pdfs[0].name, "page_range": "1", "status": "ok",
                                   "wall_s": round(time.monotonic() - t0, 2),
                                   "peak_vram_mib_by_gpu": sampler.peak(t0)}
            except Exception as e:
                batch["warmup"] = {"input": pdfs[0].name, "page_range": "1", "status": "failed",
                                   "error": f"{type(e).__name__}: {e}", "wall_s": round(time.monotonic() - t0, 2)}
            say(f"warm-up {batch['warmup']['status']} in {batch['warmup']['wall_s']} s")
            dump_json(bfile, batch)
        for k, pdf in enumerate(pdfs, 1):
            row = run_one(a, pdf, out_root, label, k, len(pdfs), parse_fn, export_fn, sampler, batch, state)
            batch["papers"].append(row)
            dump_json(bfile, batch)
    finally:
        if own_sampler:
            sampler.stop()
    rows = batch["papers"]
    ok = [r for r in rows if r["status"] == "ok"]
    batch["totals"] = {
        "pdfs": len(rows), "ok": len(ok), "skipped": sum(r["status"] == "skipped" for r in rows),
        "failed": [r["stem"] for r in rows if r["status"] == "failed"],
        "refused": [r["stem"] for r in rows if r["status"] == "refused_nonempty"],
        "pages_parsed": sum(r.get("parsed_pages") or 0 for r in ok),
        "parse_s": round(sum(r.get("parse_s") or 0 for r in ok), 2),
        "wall_s_papers": round(sum(r.get("wall_s") or 0 for r in ok), 2),
        "wall_s_batch": round(time.time() - started, 2),
    }
    if batch["totals"]["pages_parsed"]:
        batch["totals"]["s_per_page_papers"] = round(batch["totals"]["wall_s_papers"] / batch["totals"]["pages_parsed"], 3)
    batch["status"] = "ok" if not batch["totals"]["failed"] and not batch["totals"]["refused"] else "incomplete"
    batch["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    dump_json(bfile, batch)
    say(f"batch {batch['status']}: {json.dumps(batch['totals'], ensure_ascii=False)}")
    return 0 if batch["status"] == "ok" else 2


def run_one(a, pdf: Path, out_root: Path, label: str, k: int, n: int, parse_fn, export_fn, sampler, batch,
            state) -> dict:
    out = out_dir_for(out_root, pdf, label)
    sha = sha256_file(pdf)
    row = {"stem": pdf.stem, "input": pdf.name, "input_sha256": sha, "output": str(out.relative_to(out_root))}
    if not a.force and is_done(out, sha, a.tier, a.pages):
        info = finished_info(out) or {}
        row.update(status="skipped", reason="finished result for the same input, tier and page range",
                   parsed_pages=info.get("parsed_pages"), wall_s=info.get("wall_s"))
        say(f"[{k}/{n}] {pdf.stem}: skipped (already done)")
        return row
    if out.exists() and any(out.iterdir()):
        if not a.force:
            row.update(status="refused_nonempty", reason=f"{out} is not empty and not a finished result; use --force")
            say(f"[{k}/{n}] {pdf.stem}: REFUSED, output folder not empty")
            return row
        clear_known(out)
        leftover = sorted(p.name for p in out.iterdir())
        if leftover:
            row.update(status="refused_nonempty", reason=f"unknown files left in {out}: {leftover}")
            say(f"[{k}/{n}] {pdf.stem}: REFUSED, unknown files in the output folder {leftover}")
            return row
    out.mkdir(parents=True, exist_ok=True)
    n_pdf = pdf_page_count(pdf)
    say(f"[{k}/{n}] {pdf.stem}: {n_pdf} pages, tier {a.tier}")
    t0 = time.monotonic()
    info = {"schema": SCHEMA_RUN, "status": None, "input": pdf.name, "input_sha256": sha, "label": label,
            "mineru_tier": a.tier, "ocr_mode": a.ocr_mode, "page_range": a.pages or "", "image_analysis": True,
            "mode": "batch", "batch_position": k, "batch_size": n, "engine_already_started": bool(state["parsed"]),
            "host": batch["host"], "python": batch["python"], "versions": batch["versions"], "gpu": batch["gpu"],
            "env": batch["env"], "model_files_sha256": (batch.get("models") or {}).get("model_files_sha256"),
            "pdf_pages": n_pdf}
    try:
        result = parse_fn(pdf, a.tier, a.ocr_mode, a.pages)
        t1 = time.monotonic()
        state["parsed"] = True
        stats = export_fn(result, out, pdf.stem, a.keep_zip)
        t2 = time.monotonic()
        info.update(status="ok", parse_s=round(t1 - t0, 2), export_s=round(t2 - t1, 2), wall_s=round(t2 - t0, 2),
                    **stats)
        info["s_per_page"] = round(info["wall_s"] / max(1, info.get("parsed_pages") or 1), 3)
    except Exception as e:
        info.update(status="failed", error=f"{type(e).__name__}: {e}",
                    traceback=traceback.format_exc(limit=8)[-4000:], wall_s=round(time.monotonic() - t0, 2))
    info["peak_vram_mib_by_gpu"] = sampler.peak(t0) if sampler is not None else {}
    info["files"] = sorted(p.name for p in out.iterdir() if p.is_file() and p.name != "run_info.json")
    dump_json(out / "run_info.json", info)
    row.update({k2: info.get(k2) for k2 in ("status", "pdf_pages", "parsed_pages", "parse_s", "export_s", "wall_s",
                                            "s_per_page", "n_images", "content_list_types", "peak_vram_mib_by_gpu",
                                            "error")})
    say(f"[{k}/{n}] {pdf.stem}: {info['status']} in {info['wall_s']} s"
        + (f" ({info.get('parsed_pages')} pages, {info.get('s_per_page')} s/page)" if info["status"] == "ok" else
           f": {info.get('error')}"))
    return row


def main(argv=None) -> int:
    a = parse_args(argv)
    try:
        return run_batch(a)
    except (NotADirectoryError, ValueError) as e:
        say(f"ERROR: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
