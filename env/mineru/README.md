# MinerU env (PDF -> Markdown, formulas, tables, images)

Step ① of the paper pipeline reads papers as MinerU output. This directory builds a separate MinerU 4.x env on a
Linux GPU server and runs it, one PDF at a time or a whole directory in one process. Parsing is always local: the
scripts never pass `--remote`, so no PDF leaves the machine.

| file | purpose |
|---|---|
| `install_mineru.sh` | creates ONE new conda env (default `ai4r-mineru`), pip-installs `mineru[full]==4.1.1`, downloads the weights from ModelScope, turns the doclib telemetry off, writes the lock. Refuses `ai4r-ies-core`, `ai4r-ies-pp`, `ai4r-ies`, `ai4r-ies-xval` and `base` |
| `mineru_env.lock.txt` | 263 `name==version` pins, package versions, ModelScope repo ids and the sha256 of every weight file (`model_files_sha256 fb55a038…`) |
| `run_mineru.sh` | one PDF (`mineru-kit parse`, one process per PDF) or a directory of PDFs (batch mode, below) |
| `mineru_batch.py` | the batch driver `run_mineru.sh` starts for a directory; stdlib + the MinerU library |
| `tests/test_mineru_batch.py` | tests of the batch driver with fake parse/export functions (no MinerU, no GPU needed) |

On gpu-host the env is `/home/user/anaconda3/envs/ai4r-mineru` (Python 3.12.16, mineru 4.1.1, vllm 0.30.0,
torch 2.13.0+cu130); weights in `~/.mineru/models`, vLLM compile cache in `~/.cache/vllm`. Keep both.

## Tiers

`BACKEND` picks the MinerU 4 tier: `pipeline`/`basic` (small layout/OCR/formula/table models), `vlm`/`standard`
(adds the MinerU2.5-Pro-2605-1.2B VLM on vLLM; 8-10 GB VRAM), `advanced`, `flash` (no models, preview only).
**Use `standard` for parameters and formulas**: the basic tier misreads matrix formulas (zhu2021 appendix).

## One PDF

```
AI4R_MINERU_GPU=1 bash env/mineru/run_mineru.sh paper.pdf OUT vlm
```

Output `OUT/<stem>/vlm/`: `markdown.md`, `middle_json.json`, `structured_content.json`, `content_list.json`,
`content_list_v2.json`, `images/`, `<stem>.mineru.zip`, `run_info.json`, `run.log`. Each call starts the vLLM engine
again (about 20 s on gpu-host once the JIT kernel cache is warm; 67-75 s on the very first runs, 49 s of which was
the one-off JIT kernel warm-up).

## Batch mode: a directory of PDFs

```
AI4R_MINERU_GPU=1 bash env/mineru/run_mineru.sh PDF_DIR OUT standard
```

- Input: every `*.pdf` directly inside `PDF_DIR` (files or symlinks to files), sorted by name, hidden files skipped.
  The file stem names the output folder, so name the PDFs by short id (`liu2016_barry.pdf`); two PDFs with the same
  stem are refused.
- One python process (`mineru_batch.py`, run with the env's `python -I`) calls `mineru.parser.parse` and
  `mineru.kit.common.save_parse_result(-f zip)` for each PDF in turn, the same functions as `mineru-kit parse`, so
  the VLM engine starts once. A 1-page warm-up parse of the first PDF starts the engine and loads the models before
  the timed papers (`AI4R_MINERU_WARMUP=0` skips it; the first paper then carries the engine start).
- Output per PDF `OUT/<stem>/<backend>/`: the same files as a single run without `run.log` and without the zip
  (`AI4R_MINERU_KEEP_ZIP=1` keeps it). `run_info.json` holds status, input sha256, pages, `parse_s`, `export_s`,
  `wall_s`, s/page, peak VRAM per GPU during that paper (NVML), block counts, versions, environment and the model
  hash. `OUT/batch_info.json` holds the versions, the sha256 of every model file (same digest as the lock), the
  warm-up, one row per PDF and the totals; it is rewritten after every paper. `OUT/batch.log` has the full log.
- A paper that fails is recorded (`status: failed`, error, traceback) and the batch goes on. Exit status 0 = all ok
  or skipped, 2 = something failed or was refused, 1 = usage error.
- Re-running skips every folder whose `run_info.json` is `ok` for the same input sha256, tier and page range.
  A non-empty folder that is not such a result is refused; `AI4R_MINERU_FORCE=1` removes only the files the driver
  writes and parses again. An earlier `batch_info.json` is kept as `batch_info.<start time>.json`.
- `MINERU_PAGES` and `MINERU_OCR_MODE` apply to every PDF.

Direct call (same options): `<env>/bin/python -I env/mineru/mineru_batch.py --input DIR --output OUT --tier standard
[--label NAME] [--pages R] [--ocr-mode auto] [--force] [--keep-zip] [--no-warmup] [--no-model-hash]`.

Measured on gpu-host (RTX 4080, GPU 1), the 21 PDFs of the literature pack, 446 pages, tier standard,
2026-10-29: warm-up 18.9 s, papers 203 s (0.455 s/page; 0.24-0.88 s/page per paper), whole batch 224 s; peak VRAM
8.1-9.6 GB on the one GPU (NVML, whole device). A second full batch took 223 s.

## Environment variables set by `run_mineru.sh`

| variable | default | why |
|---|---|---|
| `AI4R_MINERU_GPU` | unset | `CUDA_VISIBLE_DEVICES`; use one GPU and leave the other free |
| `VLLM_USE_FLASHINFER_SAMPLER` | 0 | FlashInfer JIT-compiles a sampler kernel and needs nvcc; gpu-host has no CUDA toolkit |
| `VLLM_NO_USAGE_STATS`, `DO_NOT_TRACK` | 1 | vLLM otherwise reports usage statistics (hardware, model architecture, engine settings; no document content) to stats.vllm.ai; the first test runs left `~/.config/vllm/usage_stats.json` |
| `AI4R_MINERU_OFFLINE` | 1 | sets `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1`: the weights are local, nothing is fetched |
| `MINERU_MODEL_SOURCE` | modelscope | HuggingFace is not reachable from the lab servers |

`install_mineru.sh telemetry-off` sets the doclib consent state to disabled; `mineru-kit parse` and the batch driver
use no doclib code.

## Reproducibility

- The weights are pinned by file hash (ModelScope has only a mutable `master` branch); every batch re-hashes them
  and records `model_files_sha256` (fb55a038… on 2026-10-29, equal to the lock).
- The standard tier is **not bit-reproducible across runs**. Two full batches gave byte-identical output for 17 of
  21 papers and identical images for all 21; in the other 4, one or two display formulas differ in LaTeX notation
  (`\operatorname{diag}` vs `d i a g`, `\pmb` vs `\boldsymbol`, `.` vs `\cdot`, spacing). vLLM batches the page
  requests dynamically, so the floating-point order varies and greedy decoding can flip at near ties [S].
  Single-PDF runs have so far reproduced byte for byte. Treat the stored output as the reference and identify it
  by hash (the literature pack lists every file in `SHA256SUMS` and the hashes in its manifests).

## Known extraction defects (standard tier, checked against PDF page images)

- Borderless (three-line) tables can lose their rows: all rows of a group end up in one cell per column
  (sun2026_ies134 Tables 1 and E1, huang2023_damping Table 1). Values stay in order. The Zotero MinerU cache gets
  these rows right.
- Greek symbols in small tables can be misread (liu2016_barry Table 2: `Vh`, `UT_r` for Vθ, ΦT_r); a spurious
  accent can appear in a formula (liu2016_barry Eq. (1): `\dot{A}`); a `lim` can be dropped (huang2023 Eq. (50)).
- Two-line table headers are split into two rows; captions can attach to the wrong table; some subsection headings
  come out as text; whole paragraphs can be wrapped in `**` (huang2023_damping, boghetti2024_pydhn).
- `content_list.json` equations are bare LaTeX with `\tag{n}` (no `$$`); references are one `list` block with
  `sub_type: ref_text` and `list_items`; images are `images/page_<idx>_<kind>_<n>.jpg` (0-based page index), with
  crops of every display equation and table as well as the figures.
- Chart and image blocks have a `content` field for VLM-generated descriptions; it is empty in all 21 parses of the
  pack. If a run fills it: **numbers read from a figure are never results**; plots take values only from
  IES-Results packages.

Every parameter or formula a later step uses must be checked against the page; the equation and table crops in
`images/` make that direct.

## Literature pack

The private pack (`../literature_pack/papers/<id>/mineru4/`, copy on gpu-host `~/data/ai4r-literature/`) was made
with batch mode: symlinks `<id>.pdf -> ~/data/ai4r-literature/papers/<id>/paper.pdf` in a scratch directory, then
`AI4R_MINERU_GPU=1 bash run_mineru.sh <scratch>/pdf <scratch>/out standard`, then `<scratch>/out/<id>/standard/`
copied to `papers/<id>/mineru4/` and `tools/build_pack.py` rerun (it hashes and checks the parse and compares it
with the Zotero cache). The PDFs and parses are copyrighted and never enter git.
