#!/bin/bash
# Legacy reference run for the ref-v1 acceptance tests: the original MAIN.m through the unchanged
# adapters/octave/run_legacy_demo.m, either as is or with tolerance-only edits ("tight").
# usage: ref_legacy_run.sh <run_dir> <asis|tight> [timeout_s]
#   run_dir/inputs.json -> DERIVED-LEGACY-INJECT scratch copy (scan/build_entry_cli.py), abc = 1
#   run_dir/abc         -> a scratch copy of legacy/demo_mef, that row
#   tight: Tol_ERROR_C/H 1e-9 with caps 5000/1000, Tol_ERROR_G 1e-8, runpf with pf.tol 1e-10 (see
#   ref_legacy_tight.py; MOD_NOTE.txt records the diff). Writes run_dir/legacy_ws.mat (+ logs, exit_legacy.txt).
set -u
RUN=$1; VAR=$2; TLIM=${3:-900}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
SCAN=$REPO/scan
source "$REPO/scan/ref_slot.sh"
ai4r_conda_env
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ai4r_slot_acquire 1   # shared host-wide slot (scan/ref_slot.sh)
ID=$(basename $RUN)
SCR=/tmp/ref_v1_$(whoami)/legacy_$(basename $(dirname $RUN))_${ID}_$$
rm -rf $SCR; mkdir -p $SCR/tmp
export TMPDIR=$SCR/tmp
D=$SCR/demo
rm -f $RUN/legacy_ws.mat $RUN/exit_legacy.txt
if [ -f $RUN/inputs.json ]; then
  python -I $SCAN/build_entry_cli.py $RUN/inputs.json ${IES134_DEMO_DIR:-$REPO/legacy/demo_mef} $D $RUN/entry_manifest_legacy.json > $RUN/build_legacy.log 2>&1 \
    || { echo "EXIT=97 (entry build failed)" > $RUN/exit_legacy.txt; rm -rf $SCR; exit 0; }
  ABC=1
else
  cp -r ${IES134_DEMO_DIR:-$REPO/legacy/demo_mef} $D; ABC=$(cat $RUN/abc)   # scratch copy in /tmp (MAIN.m runs in it)
fi
if [ "$VAR" = "tight" ]; then
  python -I $SCAN/ref_legacy_tight.py $D/MAIN.m $RUN/MOD_NOTE_legacy.txt >> $RUN/build_legacy.log 2>&1 \
    || { echo "EXIT=98 (variant edit failed)" > $RUN/exit_legacy.txt; rm -rf $SCR; exit 0; }
fi
cd $RUN
/usr/bin/time -v timeout -k 10 $TLIM octave --no-gui --norc --eval \
  "addpath('$REPO/adapters/octave'); run_legacy_demo('$D','$RUN/legacy_ws.mat',$ABC)" > $RUN/octave_legacy.log 2> $RUN/octave_legacy.err
echo "EXIT=$? host=$(hostname) tlim=$TLIM blas_threads=1 variant=$VAR" > $RUN/exit_legacy.txt
gzip -f $RUN/octave_legacy.log
rm -rf $SCR
