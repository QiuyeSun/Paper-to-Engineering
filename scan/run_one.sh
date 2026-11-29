#!/bin/bash
# One scan run of the derived entry "legacy engine + injected inputs" (DERIVED-LEGACY-INJECT).
# usage: run_one.sh <run_dir containing inputs.json> [timeout_s]
# Own TMPDIR and own scratch Demo copy per run; MAIN.m is never edited (sha256 asserted in entry_manifest.json).
# Paths: the repository holding this script; the Demo data from $IES134_DEMO_DIR, else <repo>/legacy/demo_mef (the
# shared convention: a set IES134_DEMO_DIR is used as is, never replaced); the runner run_legacy_demo.m from
# <repo>/adapters/octave (older server trees kept it in <repo>/legacy).
set -u
RUN=$1; TLIM=${2:-600}
# load balancing between hosts: a run dir marked SKIP is executed on the other host
[ -f "$RUN/SKIP" ] && exit 0
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SCAN=$REPO/scan
DEMO=${IES134_DEMO_DIR:-$REPO/legacy/demo_mef}
RUNNER=$REPO/adapters/octave; [ -f "$RUNNER/run_legacy_demo.m" ] || RUNNER=$REPO/legacy
if [ -f ~/miniforge3/etc/profile.d/conda.sh ]; then source ~/miniforge3/etc/profile.d/conda.sh; else source ~/anaconda3/etc/profile.d/conda.sh; fi
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
# BLAS threads: 1 by default (36 concurrent jobs); BLAS_THREADS=default leaves the library default (as in R1).
if [ "${BLAS_THREADS:-1}" != "default" ]; then export OMP_NUM_THREADS=${BLAS_THREADS:-1} OPENBLAS_NUM_THREADS=${BLAS_THREADS:-1} MKL_NUM_THREADS=${BLAS_THREADS:-1}; fi
ID=$(basename "$RUN")
SCR=/tmp/ts_scan_$(whoami)/$(basename "$(dirname "$RUN")")_$ID
rm -rf "$SCR"; mkdir -p "$SCR/tmp"
export TMPDIR=$SCR/tmp
D=$SCR/demo
rm -f "$RUN/legacy_ws.mat" "$RUN/summary.json" "$RUN/exit.txt"
if [ ! -f "$DEMO/MAIN.m" ]; then
  echo "EXIT=96 (Demo data not found in $DEMO; set IES134_DEMO_DIR)" > "$RUN/exit.txt"
  python -I "$SCAN/summarize_one.py" "$RUN" "$DEMO"; rm -rf "$SCR"; exit 0
fi
python -I "$SCAN/build_entry_cli.py" "$RUN/inputs.json" "$DEMO" "$D" "$RUN/entry_manifest.json" > "$RUN/build.log" 2>&1 || { echo "EXIT=97 (entry build failed)" > "$RUN/exit.txt"; python -I "$SCAN/summarize_one.py" "$RUN" "$DEMO"; rm -rf "$SCR"; exit 0; }
cd "$RUN"
/usr/bin/time -v timeout -k 10 "$TLIM" octave --no-gui --norc --eval "addpath(\"$RUNNER\"); run_legacy_demo(\"$D\",\"$RUN/legacy_ws.mat\")" > "$RUN/octave.log" 2> "$RUN/octave.err"
echo "EXIT=$? host=$(hostname) tlim=$TLIM blas_threads=${BLAS_THREADS:-1}" > "$RUN/exit.txt"
python -I "$SCAN/summarize_one.py" "$RUN" "$DEMO" > "$RUN/summarize.log" 2>&1
gzip -f "$RUN/octave.log"
rm -rf "$SCR"
