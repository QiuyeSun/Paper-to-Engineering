#!/bin/bash
# One ref-v1 census chunk: ref_v1_batch.m over a row list, inside a shared host-wide job slot
# (scan/ref_slot.sh) and a timeout. Linux server tool (portable: python -m ies134.refv1 census).
# usage: ref_batch_one.sh <inputs.mat> <rows.txt> <cfg.json|profile> <out.csv> [<ws_dir> <save_rows.txt>] 
set -u
INP=$1; ROWS=$2; SPEC=$3; OUT=$4; WSD=${5:-}; SAVE=${6:-}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
ENG=$REPO/adapters/octave/ref_v1
source "$REPO/scan/ref_slot.sh"
ai4r_conda_env
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
case "$SPEC" in asis|legacy|corrected) ;; *) SPEC=$(readlink -f "$SPEC");; esac
ai4r_slot_acquire 1   # shared host-wide slot (scan/ref_slot.sh)
SCR=/tmp/ref_v1_$(whoami)/batch_$(basename $OUT .csv)_$$
rm -rf $SCR; mkdir -p $SCR/tmp; export TMPDIR=$SCR/tmp
cd $SCR
timeout -k 10 ${REF_CHUNK_TLIM:-7200} octave --no-gui --norc --eval \
  "addpath('$ENG'); ref_v1_batch('$INP','$ROWS','$SPEC','$OUT','$WSD','$SAVE')" > $OUT.log 2>&1
echo "EXIT=$? host=$(hostname) $(date -Is)" >> $OUT.log
rm -rf $SCR
