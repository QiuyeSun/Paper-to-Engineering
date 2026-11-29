#!/usr/bin/env bash
# Measure Octave process start-up cost, to split legacy run wall time into
# (Octave start-up) + (runner prologue: MATPOWER addpath etc.) + (MAIN.m numerical section) + (save).
# Usage: startup_timing.sh <out_json> [n]
set -u
OUT=$1; N=${2:-5}
if [ -z "${CONDA_SH:-}" ]; then
  for c in "$HOME/miniforge3/etc/profile.d/conda.sh" "$HOME/anaconda3/etc/profile.d/conda.sh"; do
    [ -f "$c" ] && CONDA_SH=$c && break
  done
fi
source "$CONDA_SH"; conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
T=$(mktemp -d); export TMPDIR=$T
bare=(); mp=()
for i in $(seq 1 "$N"); do
  t0=$(date +%s.%N); octave --no-gui --norc --eval '1;' >/dev/null 2>&1; t1=$(date +%s.%N)
  bare+=("$(python -c "print(round($t1-$t0,3))")")
  t0=$(date +%s.%N)
  octave --no-gui --norc --eval "mp=getenv('MATPOWER_ROOT'); addpath(fullfile(mp,'lib'), fullfile(mp,'mips','lib'), fullfile(mp,'mp-opt-model','lib'), fullfile(mp,'mptest','lib')); set(0,'DefaultFigureVisible','off'); v=mpver;" >/dev/null 2>&1
  t1=$(date +%s.%N)
  mp+=("$(python -c "print(round($t1-$t0,3))")")
done
rm -rf "$T"
python - "$OUT" "$(hostname)" "${bare[*]}" "${mp[*]}" <<'PY'
import json, sys, statistics as st
out, host, b, m = sys.argv[1], sys.argv[2], [float(x) for x in sys.argv[3].split()], [float(x) for x in sys.argv[4].split()]
json.dump({"host": host, "octave_bare_start_exit_s": b, "octave_start_addpath_matpower_mpver_s": m,
           "median_bare_s": st.median(b), "median_with_matpower_s": st.median(m)}, open(out, "w"), indent=1)
print(open(out).read())
PY
