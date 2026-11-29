#!/usr/bin/env bash
# Repeat-run the unmodified legacy Demo (abc=1) to measure wall time and determinism.
# Usage: run_det.sh <run_root> <n_runs> [label]
#   env CONDA_SH   path to conda.sh (default: ~/miniforge3 or ~/anaconda3)
#   env LEGACY     legacy dir holding demo_mef/ and run_legacy_demo.m (default ~/code/ai4r-ies134/legacy)
#   env EXTRA_ENV  extra "VAR=val ..." prefix for the octave process (e.g. OPENBLAS_NUM_THREADS=1)
# Each run: fresh scratch copy of demo_mef, private TMPDIR (the runner passes its context through
# tempdir/ai4r_ctx.mat, which collides if two runs share /tmp), /usr/bin/time -v around the whole
# Octave process; the runner itself records legacy_wall_s (MAIN.m numerical section only).
set -u
RUN_ROOT=$1; N=${2:-5}; LABEL=${3:-run}
LEGACY=${LEGACY:-$HOME/code/ai4r-ies134/legacy}
if [ -z "${CONDA_SH:-}" ]; then
  for c in "$HOME/miniforge3/etc/profile.d/conda.sh" "$HOME/anaconda3/etc/profile.d/conda.sh"; do
    [ -f "$c" ] && CONDA_SH=$c && break
  done
fi
source "$CONDA_SH"; conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
mkdir -p "$RUN_ROOT"
{
  echo "host=$(hostname)"; echo "date=$(date -Is)"; echo "nproc=$(nproc)"
  lscpu | grep -m1 'Model name'
  octave --version 2>/dev/null | head -1
  octave --no-gui --norc --eval 'disp(version("-blas")); disp(version("-lapack"))' 2>/dev/null
  echo "matpower_py=$(python -c 'import matpower;print(matpower.__version__)')"
  echo "MATPOWER_ROOT=$MATPOWER_ROOT"
  echo "EXTRA_ENV=${EXTRA_ENV:-}"
} > "$RUN_ROOT/env_${LABEL}.txt"
sha256sum "$LEGACY"/demo_mef/* "$LEGACY"/run_legacy_demo.m > "$RUN_ROOT/legacy_sha256_${LABEL}.txt"
for i in $(seq 1 "$N"); do
  R="$RUN_ROOT/${LABEL}_$i"; W="/tmp/ai4r_lo_${LABEL}_$i"
  rm -rf "$W" "$W.tmp"; cp -r "$LEGACY/demo_mef" "$W"; mkdir -p "$W.tmp" "$R"
  cat /proc/loadavg > "$R/loadavg_before.txt"
  t0=$(date +%s.%N)
  env TMPDIR="$W.tmp" ${EXTRA_ENV:-} /usr/bin/time -v -o "$R/time_v.txt" \
    octave --no-gui --norc --eval "addpath('$LEGACY'); run_legacy_demo('$W','$R/legacy_ws.mat')" > "$R/octave.log" 2>&1
  rc=$?
  t1=$(date +%s.%N)
  echo "EXIT=$rc" >> "$R/octave.log"
  cat /proc/loadavg > "$R/loadavg_after.txt"
  python - "$t0" "$t1" "$rc" > "$R/process_wall.json" <<'PY'
import json, sys
t0, t1, rc = float(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
print(json.dumps({"process_wall_s": round(t1 - t0, 3), "exit": rc}))
PY
  rm -rf "$W" "$W.tmp"
done
echo DONE > "$RUN_ROOT/DONE_${LABEL}"
