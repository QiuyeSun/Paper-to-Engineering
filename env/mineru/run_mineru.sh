#!/usr/bin/env bash
# run_mineru.sh - convert one PDF, or every PDF of a directory, to Markdown (+ formulas as LaTeX, tables as HTML,
# images, page anchors) with the local MinerU 4.x env built by install_mineru.sh. Parsing is always local: --remote
# is never passed, so the PDF does not leave the machine.
#
# Usage:  bash env/mineru/run_mineru.sh INPUT.pdf OUTPUT_DIR [BACKEND]     one PDF, one mineru-kit call
#         bash env/mineru/run_mineru.sh INPUT_DIR OUTPUT_DIR [BACKEND]     batch mode: every *.pdf directly inside
#                 INPUT_DIR, parsed one after another in ONE python process by mineru_batch.py, so the VLM engine
#                 (about 20 s on gpu-host with a warm vLLM kernel cache, 67-75 s on the first runs) starts once;
#                 output OUTPUT_DIR/<pdf stem>/<backend>/ per PDF (same files
#                 as below, without the zip unless AI4R_MINERU_KEEP_ZIP=1) plus OUTPUT_DIR/batch_info.json
#                 (versions, model file hashes, warm-up, per-paper pages/timing/VRAM) and OUTPUT_DIR/batch.log.
#                 A failing PDF is recorded and the batch goes on; re-running skips finished folders. See README.md.
#   BACKEND  pipeline | basic     (default) MinerU 4 "basic" tier: layout + OCR + formula + table small models
#                                 (PyTorch on CUDA here; ONNX on CPU-only machines). Successor of the 2.x
#                                 "-b pipeline" backend.
#            vlm | standard       "standard" tier: the MinerU2.5-Pro VLM (vLLM engine with mineru[full]; llama.cpp
#                                 otherwise) plus the small models. Successor of the 2.x "-b vlm-*" backends.
#                                 Needs about 8 GB+ free VRAM.
#            advanced             same models as standard, more inference compute (slowest, best on hard pages)
#            flash                no models, native PDF text only (preview quality)
#
# Output layout (OUTPUT_DIR/<pdf stem>/<backend>/):
#   markdown.md               reading text; display formulas as $$...$$ (with \tag{n}), tables as HTML <table>
#   middle_json.json          MinerU middle JSON (pages -> blocks with bbox, the full-fidelity record)
#   structured_content.json   MinerU structured content
#   content_list.json         Content List V1: flat blocks {type, text|table_body|img_path, bbox, page_idx}
#                             (page_idx is 0-based; the same format as the Zotero/LLM-for-Zotero MinerU cache)
#   content_list_v2.json      Content List V2 (page-major)
#   images/                   cropped figure/table/equation images referenced by the files above
#   <stem>.mineru.zip         the raw `mineru-kit parse -f zip` package the files above come from
#   run_info.json             versions, command, input sha256, pages, wall time, s/page, GPU, peak VRAM
#   run.log                   stdout/stderr of the parse
#
# Environment variables (all optional):
#   AI4R_MINERU_ENV      conda env name (default ai4r-mineru)   AI4R_MINERU_PREFIX  env path instead of a name
#   CONDA                conda executable (default $HOME/anaconda3/bin/conda, else the one on PATH)
#   AI4R_MINERU_GPU      CUDA device index list for CUDA_VISIBLE_DEVICES (default: leave as is)
#   MINERU_PAGES         page range, e.g. "1-5,8" or "all" (default all)
#   MINERU_OCR_MODE      auto | txt | ocr (default auto)
#   MINERU_MODEL_SOURCE  default modelscope (weights are pre-downloaded by install_mineru.sh; HF is unreachable)
#   MINERU_HOME          MinerU home holding config.yaml and models/ (default $HOME/.mineru)
#   AI4R_MINERU_FORCE    1 = overwrite an existing OUTPUT_DIR/<stem>/<backend>/ (default: refuse; in batch mode a
#                        finished folder for the same input is skipped instead)
#   AI4R_MINERU_KEEP_ZIP 1 = batch mode keeps each raw <stem>.mineru.zip (default: removed after unpacking)
#   AI4R_MINERU_WARMUP   0 = batch mode skips the 1-page warm-up parse that starts the VLM engine (default 1)
#   AI4R_MINERU_OFFLINE  1 (default) = HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1: weights are local, nothing is fetched
#   VLLM_NO_USAGE_STATS, DO_NOT_TRACK  default 1: vLLM otherwise reports usage statistics (hardware, model
#                        architecture, engine settings; no document content) to stats.vllm.ai
#
# Windows (not driven by this script): activate the venv from the note in install_mineru.sh, then
#   mineru-kit parse INPUT.pdf -o OUT\paper.zip -f zip --tier basic      (or --tier standard)
# and unzip; content_list.json can be rendered with the same Python snippet as below (render_content_list).
set -euo pipefail

say() { echo "[run_mineru] $*" >&2; }
die() { say "ERROR: $*"; exit 1; }

[ $# -ge 2 ] || die "usage: run_mineru.sh INPUT.pdf|INPUT_DIR OUTPUT_DIR [pipeline|vlm|advanced|flash]"
INPUT=$1; OUTROOT=$2; BACKEND=${3:-pipeline}
[ -f "$INPUT" ] || [ -d "$INPUT" ] || die "input not found: $INPUT"
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
case "$BACKEND" in
  pipeline|basic) TIER=basic;;
  vlm|standard) TIER=standard;;
  advanced) TIER=advanced;;
  flash) TIER=flash;;
  *) die "backend must be pipeline|basic, vlm|standard, advanced or flash (got '$BACKEND')";;
esac
export MINERU_MODEL_SOURCE=${MINERU_MODEL_SOURCE:-modelscope}
[ -z "${AI4R_MINERU_GPU:-}" ] || export CUDA_VISIBLE_DEVICES=$AI4R_MINERU_GPU
# vLLM 0.30 samples with FlashInfer, which JIT-compiles a CUDA kernel on first use and needs nvcc + CUDA_HOME;
# gpu-host has no system CUDA toolkit (/usr/local/cuda missing), so the vlm tier died at engine start with
# "Could not find nvcc". The PyTorch-native top-k/top-p sampler needs no compiler. Set it to 1 on a host with
# a CUDA toolkit to use FlashInfer.
export VLLM_USE_FLASHINFER_SAMPLER=${VLLM_USE_FLASHINFER_SAMPLER:-0}
# vLLM sends usage statistics to https://stats.vllm.ai unless told not to (vllm/envs.py VLLM_NO_USAGE_STATS,
# DO_NOT_TRACK); the 2026-10-29 test runs left ~/.config/vllm/usage_stats.json behind. No document content is in it,
# but nothing should leave the machine.
export VLLM_NO_USAGE_STATS=${VLLM_NO_USAGE_STATS:-1}
export DO_NOT_TRACK=${DO_NOT_TRACK:-1}
if [ "${AI4R_MINERU_OFFLINE:-1}" = 1 ]; then
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
fi

ENV_NAME=${AI4R_MINERU_ENV:-ai4r-mineru}
if [ -n "${AI4R_MINERU_PREFIX:-}" ]; then
  PREFIX=$AI4R_MINERU_PREFIX
else
  if [ -z "${CONDA:-}" ]; then
    if [ -x "$HOME/anaconda3/bin/conda" ]; then CONDA=$HOME/anaconda3/bin/conda
    elif command -v conda >/dev/null 2>&1; then CONDA=$(command -v conda)
    else die "conda not found (set CONDA or AI4R_MINERU_PREFIX)"; fi
  fi
  PREFIX="$("$CONDA" info --base)/envs/$ENV_NAME"
fi
PY="$PREFIX/bin/python"; KIT="$PREFIX/bin/mineru-kit"
[ -x "$PY" ] && [ -x "$KIT" ] || die "MinerU env not found at $PREFIX (run env/mineru/install_mineru.sh)"
export PATH="$PREFIX/bin:$PATH"

# ---- batch mode: a directory of PDFs, one python process ---------------------------------------------------
if [ -d "$INPUT" ]; then
  INPUT_ABS=$(cd "$INPUT" && pwd)
  mkdir -p "$OUTROOT"
  OUTROOT=$(cd "$OUTROOT" && pwd)
  BARGS=(--input "$INPUT_ABS" --output "$OUTROOT" --tier "$TIER" --label "$BACKEND" --ocr-mode "${MINERU_OCR_MODE:-auto}")
  [ -z "${MINERU_PAGES:-}" ] || [ "${MINERU_PAGES}" = all ] || BARGS+=(--pages "$MINERU_PAGES")
  [ "${AI4R_MINERU_FORCE:-0}" != 1 ] || BARGS+=(--force)
  [ "${AI4R_MINERU_KEEP_ZIP:-0}" != 1 ] || BARGS+=(--keep-zip)
  [ "${AI4R_MINERU_WARMUP:-1}" = 1 ] || BARGS+=(--no-warmup)
  say "batch   $INPUT_ABS -> $OUTROOT/<stem>/$BACKEND/   tier '$TIER'   env $PREFIX"
  say "env     CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-<unset>} VLLM_USE_FLASHINFER_SAMPLER=$VLLM_USE_FLASHINFER_SAMPLER VLLM_NO_USAGE_STATS=$VLLM_NO_USAGE_STATS HF_HUB_OFFLINE=${HF_HUB_OFFLINE:-0}"
  set +e
  "$PY" -I "$HERE/mineru_batch.py" "${BARGS[@]}" --command "run_mineru.sh $* (python -I mineru_batch.py ${BARGS[*]})" \
    2>&1 | tee -a "$OUTROOT/batch.log" >&2
  RC=${PIPESTATUS[0]}
  set -e
  say "batch finished rc=$RC; summary in $OUTROOT/batch_info.json"
  exit "$RC"
fi

INPUT_ABS=$(cd "$(dirname "$INPUT")" && pwd)/$(basename "$INPUT")
STEM=$(basename "$INPUT"); STEM=${STEM%.*}
OUT="$OUTROOT/$STEM/$BACKEND"
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then
  [ "${AI4R_MINERU_FORCE:-0}" = 1 ] || die "output dir not empty: $OUT (set AI4R_MINERU_FORCE=1 to overwrite)"
  for f in markdown.md middle_json.json structured_content.json content_list.json content_list_v2.json \
           run_info.json run.log "$STEM.mineru.zip"; do rm -f -- "${OUT:?}/$f"; done
  [ ! -d "${OUT:?}/images" ] || rm -r -- "${OUT:?}/images"
fi
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
ZIP="$OUT/$STEM.mineru.zip"

# ---- versions ------------------------------------------------------------------------------------------
say "input   $INPUT_ABS"
say "output  $OUT"
say "backend $BACKEND -> mineru tier '$TIER'   model source $MINERU_MODEL_SOURCE   env $PREFIX"
"$PY" -I - <<'PYEOF' >&2
import importlib.metadata as md, platform
v = {}
for n in ("mineru", "mineru-vl-utils", "docvortex", "torch", "vllm", "transformers", "onnxruntime"):
    try:
        v[n] = md.version(n)
    except md.PackageNotFoundError:
        pass
print("[run_mineru] python", platform.python_version(), "|", " ".join(f"{k}={x}" for k, x in v.items()))
try:
    import torch
    if torch.cuda.is_available():
        print("[run_mineru] cuda", torch.version.cuda, "|", ", ".join(torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())))
    else:
        print("[run_mineru] cuda not available (CPU / ONNX path)")
except Exception:
    print("[run_mineru] torch not installed (ONNX / llama.cpp path)")
PYEOF

# ---- parse ---------------------------------------------------------------------------------------------
VRAM_LOG="$OUT/.vram.csv"; VRAM_PID=""
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits -lms 500 > "$VRAM_LOG" 2>/dev/null &
  VRAM_PID=$!
fi
cleanup() { [ -z "$VRAM_PID" ] || kill "$VRAM_PID" 2>/dev/null || true; }
trap cleanup EXIT

PAGES_ARG=(); [ -z "${MINERU_PAGES:-}" ] || PAGES_ARG=(--pages "$MINERU_PAGES")
CMD=("$KIT" parse "$INPUT_ABS" -o "$ZIP" -f zip --tier "$TIER" --ocr-mode "${MINERU_OCR_MODE:-auto}" ${PAGES_ARG[@]+"${PAGES_ARG[@]}"})
say "run: ${CMD[*]}"
T0=$(date +%s.%N)
set +e
"${CMD[@]}" > "$OUT/run.log" 2>&1
RC=$?
set -e
T1=$(date +%s.%N)
cleanup; VRAM_PID=""
[ $RC -eq 0 ] && [ -s "$ZIP" ] || { tail -40 "$OUT/run.log" >&2; die "mineru-kit parse failed (rc=$RC), see $OUT/run.log"; }

# ---- unpack, render content lists, write run_info.json ---------------------------------------------------
"$PY" -I - "$ZIP" "$OUT" "$INPUT_ABS" "$BACKEND" "$TIER" "$T0" "$T1" "$VRAM_LOG" "${CMD[*]}" <<'PYEOF'
import hashlib, importlib.metadata as md, json, os, platform, socket, sys, zipfile
from pathlib import Path

zp, out, pdf, backend, tier, t0, t1, vram_log, cmd = sys.argv[1:10]
out = Path(out)
with zipfile.ZipFile(zp) as z:
    for n in z.namelist():
        dest = (out / n).resolve()
        if not str(dest).startswith(str(out.resolve()) + os.sep):
            raise SystemExit(f"unsafe path in zip: {n}")
    z.extractall(out)

from mineru.parser import ParseResult
from mineru.render import render_content_list, render_content_list_v2

res = ParseResult.from_json((out / "middle_json.json").read_text(encoding="utf-8"))
(out / "content_list.json").write_text(json.dumps(render_content_list(res.middle_json), ensure_ascii=False, indent=1), encoding="utf-8")
(out / "content_list_v2.json").write_text(json.dumps(render_content_list_v2(res.middle_json), ensure_ascii=False, indent=1), encoding="utf-8")

import pypdfium2
doc = pypdfium2.PdfDocument(pdf)
n_pdf_pages = len(doc)
doc.close()
n_parsed = len(res.pages)
wall = float(t1) - float(t0)

peak = {}
try:
    for line in open(vram_log):
        i, m = [x.strip() for x in line.split(",")[:2]]
        peak[i] = max(peak.get(i, 0), int(m))
    os.remove(vram_log)
except (OSError, ValueError):
    pass

vers = {}
for n in ("mineru", "mineru-vl-utils", "mineru-llama-cpp", "docvortex", "torch", "torchvision", "vllm", "transformers",
          "onnxruntime", "modelscope", "pypdfium2"):
    try:
        vers[n] = md.version(n)
    except md.PackageNotFoundError:
        pass
gpu = None
try:
    import torch
    if torch.cuda.is_available():
        gpu = {"cuda": torch.version.cuda, "devices": [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]}
except Exception:
    pass

cl = json.loads((out / "content_list.json").read_text(encoding="utf-8"))
counts = {}
for b in cl:
    counts[b.get("type")] = counts.get(b.get("type"), 0) + 1
info = {
    "input": pdf, "input_sha256": hashlib.sha256(open(pdf, "rb").read()).hexdigest(),
    "backend": backend, "mineru_tier": tier, "command": cmd, "host": socket.gethostname(),
    "python": platform.python_version(), "versions": vers, "gpu": gpu,
    "CUDA_VISIBLE_DEVICES": os.environ.get("CUDA_VISIBLE_DEVICES"),
    "model_source": os.environ.get("MINERU_MODEL_SOURCE"), "mineru_home": os.environ.get("MINERU_HOME", "~/.mineru"),
    "pdf_pages": n_pdf_pages, "parsed_pages": n_parsed, "wall_s": round(wall, 2),
    "s_per_page": round(wall / max(1, n_parsed), 3),
    "note": "wall_s is one cold CLI call (model load + inference + export)",
    "peak_vram_mib_by_gpu": peak, "content_list_types": counts,
    "files": sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file() and p.parent == out),
    "n_images": len(list((out / "images").glob("*"))) if (out / "images").is_dir() else 0,
}
(out / "run_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"[run_mineru] {n_parsed}/{n_pdf_pages} pages in {wall:.1f} s ({wall / max(1, n_parsed):.2f} s/page); "
      f"peak VRAM MiB {peak or 'n/a'}; blocks {counts}", file=sys.stderr)
PYEOF
say "done: $OUT"
