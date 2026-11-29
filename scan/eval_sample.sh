#!/bin/bash
# Run the clean-room residual evaluator (ai4r-ies134/evaluator, ies134eval) on a sample of scan workspaces.
# usage: eval_sample.sh <out_root> <run_dir> [<run_dir> ...]   (env EVAL_THREADS, default 4)
# Paths: the evaluator of the repository holding this script; the Demo label files from $IES134_DEMO_DIR, else
# <repo>/legacy/demo_mef (the shared convention: a set IES134_DEMO_DIR is used as is).
set -u
OUT=$1; shift
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DEMO=${IES134_DEMO_DIR:-$REPO/legacy/demo_mef}
[ -f "$DEMO/e_text.m" ] || { echo "eval_sample: Demo label files not found in $DEMO; set IES134_DEMO_DIR" >&2; exit 2; }
if [ -f ~/miniforge3/etc/profile.d/conda.sh ]; then source ~/miniforge3/etc/profile.d/conda.sh; else source ~/anaconda3/etc/profile.d/conda.sh; fi; conda activate "${AI4R_ENV:-ai4r-ies-core}"
export OMP_NUM_THREADS=${EVAL_THREADS:-4} OPENBLAS_NUM_THREADS=${EVAL_THREADS:-4}
cd "$REPO/evaluator" || exit 2
for R in "$@"; do
  ID=$(basename "$R")
  mkdir -p "$OUT/$ID"
  python -m ies134eval.run_eval --ws "$R/legacy_ws.mat" --labels "$DEMO" --out "$OUT/$ID" --no-pandapower > "$OUT/$ID/eval.log" 2>&1 &
done
wait
echo EVAL DONE
