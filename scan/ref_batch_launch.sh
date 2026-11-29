#!/bin/bash
# Split row indices into chunks and run ref_batch_one.sh in parallel.
# usage: ref_batch_launch.sh <inputs.mat> <all_rows.txt> <cfg.json|profile> <out_dir> <parallel> <chunk_size> [<save_rows.txt>]
# out_dir/chunks/rows_NNNN.txt, out_dir/census_NNNN.csv (+ .log), out_dir/ws/<tag>_<ts>/ref_ws.mat for save rows.
# Linux server tool; every chunk holds one shared host-wide job slot (scan/ref_slot.sh). Portable equivalent:
#   python -m ies134.refv1 census <inputs.mat> --config <cfg> --out-dir <dir> --rows-file <rows> --parallel N
set -u
INP=$1; ALL=$2; SPEC=$3; OUT=$4; NJ=$5; CS=$6; SAVE=${7:-}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
mkdir -p $OUT/chunks $OUT/ws
split -l $CS -d -a 4 $ALL $OUT/chunks/rows_
for f in $OUT/chunks/rows_*; do
  n=${f##*_}
  [ -f $OUT/census_$n.csv ] && grep -q "^EXIT=0" $OUT/census_$n.csv.log 2>/dev/null && continue
  # no trailing blank: `xargs -L 1` would join a line ending in a blank with the next one
  echo "$INP $f $SPEC $OUT/census_$n.csv $OUT/ws${SAVE:+ $SAVE}"
done > $OUT/jobs.txt
xargs -a $OUT/jobs.txt -P $NJ -L 1 bash $REPO/scan/ref_batch_one.sh
BAD=0
for f in $OUT/chunks/rows_*; do
  n=${f##*_}
  grep -q "^EXIT=0" $OUT/census_$n.csv.log 2>/dev/null || BAD=$((BAD + 1))
done
if [ $BAD -gt 0 ]; then echo "REF BATCH INCOMPLETE $(date -Is) out=$OUT chunks_without_EXIT0=$BAD"; exit 1; fi
echo "REF BATCH DONE $(date -Is) out=$OUT"
