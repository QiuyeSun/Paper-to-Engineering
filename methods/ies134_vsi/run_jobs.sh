#!/usr/bin/env bash
# Run a list of legacy-engine jobs in parallel (one job dir per line in the list file).
# Usage: run_jobs.sh <jobs_list> [n_parallel]
# Each job: its own scratch copy (job/demo, created by scenarios.py), its own TMPDIR (job/tmp),
# hard timeout (the legacy gas loop has no iteration cap, DI-18), OPENBLAS/OMP single thread.
# Paths: the job copies come from the Demo directory given to scenarios.py; use the shared convention,
#   python methods/ies134_vsi/scenarios.py <phase> "${IES134_DEMO_DIR:-legacy/demo_mef}" <run_root>
# This script reads no Demo directory itself (a job without demo/ ends with exit 96); it exports the resolved
# IES134_DEMO_DIR (set value used as is, else <repo>/legacy/demo_mef) for the tools it starts. The runner
# run_legacy_demo.m comes from <repo>/adapters/octave (older server trees: <repo>/legacy); $LEGACY, the old name of
# the runner directory, still overrides it.
set -u
LIST=$1; NP=${2:-28}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
RUNNER=${LEGACY:-}
if [ -z "$RUNNER" ]; then RUNNER=$REPO/adapters/octave; [ -f "$RUNNER/run_legacy_demo.m" ] || RUNNER=$REPO/legacy; fi
export IES134_DEMO_DIR="${IES134_DEMO_DIR:-$REPO/legacy/demo_mef}"
for c in "$HOME/miniforge3/etc/profile.d/conda.sh" "$HOME/anaconda3/etc/profile.d/conda.sh"; do
  [ -f "$c" ] && source "$c" && break
done
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
export RUNNER
run_one() {
  JD=$1
  rm -f "$JD/legacy_ws.mat" "$JD/EXIT"
  if [ ! -f "$JD/demo/MAIN.m" ]; then
    echo "{\"exit\": 96, \"wall_s\": 0, \"error\": \"no demo/ copy (scenarios.py)\"}" > "$JD/EXIT"; return 0
  fi
  mkdir -p "$JD/tmp"
  t0=$(date +%s.%N)
  env TMPDIR="$JD/tmp" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 timeout 900 \
    octave --no-gui --norc --eval "addpath('$RUNNER'); run_legacy_demo('$JD/demo','$JD/legacy_ws.mat')" \
    > "$JD/octave.log" 2>&1
  rc=$?
  t1=$(date +%s.%N)
  echo "{\"exit\": $rc, \"wall_s\": $(python -c "print(round($t1-$t0,2))")}" > "$JD/EXIT"
  rm -rf "$JD/tmp"
}
export -f run_one
xargs -a "$LIST" -P "$NP" -I{} bash -c 'run_one "$@"' _ {}
echo "DONE $(date -Is)" > "${LIST%.txt}.done"
