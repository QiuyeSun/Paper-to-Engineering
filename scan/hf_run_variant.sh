#!/bin/bash
# heat_failures: one DERIVED-LEGACY-INJECT run with a named MAIN.m variant (see hf_variants.py).
# usage: hf_run_variant.sh <run_dir containing inputs.json> <variant: a|ai|b|bt|at|zg|zgt> [timeout_s]
# Same isolation as run_one.sh: own scratch Demo copy, own TMPDIR, 1 BLAS thread, out-of-process timeout -k 10.
# The entry builder asserts MAIN.m == legacy before the variant edit; MOD_NOTE.txt records the edit.
# Paths as in run_one.sh: Demo data from $IES134_DEMO_DIR, else <repo>/legacy/demo_mef; runner from
# <repo>/adapters/octave (older server trees: <repo>/legacy).
set -u
RUN=$1; VAR=$2; TLIM=${3:-600}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SCAN=$REPO/scan
DEMO=${IES134_DEMO_DIR:-$REPO/legacy/demo_mef}
RUNNER=$REPO/adapters/octave; [ -f "$RUNNER/run_legacy_demo.m" ] || RUNNER=$REPO/legacy
if [ -f ~/miniforge3/etc/profile.d/conda.sh ]; then source ~/miniforge3/etc/profile.d/conda.sh; else source ~/anaconda3/etc/profile.d/conda.sh; fi
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ID=$(basename "$RUN")
SCR=/tmp/hf_$(whoami)/${VAR}_$ID
rm -rf "$SCR"; mkdir -p "$SCR/tmp"
export TMPDIR=$SCR/tmp
D=$SCR/demo
rm -f "$RUN/legacy_ws.mat" "$RUN/summary.json" "$RUN/exit.txt" "$RUN/hf_heat.json"
if [ ! -f "$DEMO/MAIN.m" ]; then
  echo "EXIT=96 (Demo data not found in $DEMO; set IES134_DEMO_DIR)" > "$RUN/exit.txt"; rm -rf "$SCR"; exit 0
fi
python -I "$SCAN/build_entry_cli.py" "$RUN/inputs.json" "$DEMO" "$D" "$RUN/entry_manifest.json" > "$RUN/build.log" 2>&1 || { echo "EXIT=97 (entry build failed)" > "$RUN/exit.txt"; rm -rf "$SCR"; exit 0; }
python -I "$SCAN/hf_variants.py" "$D/MAIN.m" "$VAR" "$RUN/MOD_NOTE.txt" >> "$RUN/build.log" 2>&1 || { echo "EXIT=98 (variant edit failed)" > "$RUN/exit.txt"; rm -rf "$SCR"; exit 0; }
sha256sum "$D/MAIN.m" > "$RUN/main_variant.sha256"
cd "$RUN"
/usr/bin/time -v timeout -k 10 "$TLIM" octave --no-gui --norc --eval "addpath(\"$RUNNER\"); run_legacy_demo(\"$D\",\"$RUN/legacy_ws.mat\")" > "$RUN/octave.log" 2> "$RUN/octave.err"
echo "EXIT=$? host=$(hostname) tlim=$TLIM blas_threads=1 variant=$VAR" > "$RUN/exit.txt"
python -I "$SCAN/summarize_one.py" "$RUN" "$DEMO" > "$RUN/summarize.log" 2>&1
python -I "$SCAN/hf_extract.py" "$RUN" >> "$RUN/summarize.log" 2>&1
gzip -f "$RUN/octave.log"
rm -rf "$SCR"
