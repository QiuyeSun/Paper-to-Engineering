#!/bin/bash
# One ref-v1 run (adapters/octave/ref_v1) on a scan run dir. Linux server tool (GNU bash, flock, coreutils
# timeout, /usr/bin/time); the portable driver for Linux/macOS/Windows is `python -m ies134.refv1 run`.
# usage: ref_run_one.sh <run_dir> <cfg.json | asis | legacy | corrected> [timeout_s]
#   run_dir/inputs.json present  -> DERIVED-LEGACY-INJECT inputs: scratch copy (in /tmp, deleted afterwards) of
#                                   the Demo data built by the unchanged scan/build_entry_cli.py
#                                   (demo_io.build_entry, row 1 replaced), abc = 1
#   run_dir/abc present (1..4)   -> the original Demo data read-only ($IES134_DEMO_DIR, else legacy/demo_mef), that row
# Per-run hygiene as run_one.sh: own TMPDIR and scratch copy, 1 BLAS thread, out-of-process timeout -k 10.
# Writes run_dir/{ref_ws.mat, octave.log.gz, octave.err, exit.txt, ref_summary.json}.
# Env: REF_REPO (default: the repository holding this script), AI4R_ENV (default ai4r-ies-core),
#      AI4R_SLOT_DIR / AI4R_MAX_JOBS (shared host-wide job slots, scan/ref_slot.sh) - each run holds one slot.
set -u
RUN=$1; SPEC=$2; TLIM=${3:-600}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
SCAN=$REPO/scan
ENG=$REPO/adapters/octave/ref_v1
source "$REPO/scan/ref_slot.sh"
ai4r_conda_env
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
case "$SPEC" in asis|legacy|corrected) ;; *) SPEC=$(readlink -f "$SPEC");; esac
ai4r_slot_acquire 1   # shared host-wide slot (scan/ref_slot.sh)
ID=$(basename $RUN)
SCR=/tmp/ref_v1_$(whoami)/$(basename $(dirname $RUN))_${ID}_$$
rm -rf $SCR; mkdir -p $SCR/tmp
export TMPDIR=$SCR/tmp
rm -f $RUN/ref_ws.mat $RUN/ref_summary.json $RUN/exit.txt
if [ -f $RUN/inputs.json ]; then
  DATA=$SCR/demo; ABC=1
  python -I $SCAN/build_entry_cli.py $RUN/inputs.json ${IES134_DEMO_DIR:-$REPO/legacy/demo_mef} $DATA $RUN/entry_manifest.json > $RUN/build.log 2>&1 \
    || { echo "EXIT=97 (entry build failed) host=$(hostname)" > $RUN/exit.txt; python -I $SCAN/ref_summarize.py $RUN; rm -rf $SCR; exit 0; }
else
  DATA=""; ABC=$(cat $RUN/abc)
fi
cd $RUN
/usr/bin/time -v timeout -k 10 $TLIM octave --no-gui --norc --eval \
  "addpath('$ENG'); run_ref_v1('$DATA','$RUN/ref_ws.mat',$ABC,'$SPEC')" > $RUN/octave.log 2> $RUN/octave.err
echo "EXIT=$? host=$(hostname) tlim=$TLIM blas_threads=1 spec=$SPEC" > $RUN/exit.txt
python -I $SCAN/ref_summarize.py $RUN > $RUN/summarize.log 2>&1
gzip -f $RUN/octave.log
rm -rf $SCR
