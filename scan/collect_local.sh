#!/bin/bash
# Pull small scan artifacts from both servers into a local staging dir, aggregate, and copy outputs to OUT.
# usage: collect_local.sh <staging_dir> <out_dir>
set -eu
STG=$1; OUT=$2
mkdir -p $STG/summ $STG/verify $STG/eval $STG/meta $OUT
# remote paths are relative to each server's home directory (rsync host:path)
R=code/ai4r-ies134/runs/ts_scan
for host in compute-host gpu-host; do
  rsync -a --include='*/' --include='summary.json' --exclude='*' $host:$R/runs/ $STG/summ/
  rsync -a --include='*/' --include='*.json' --include='exit.txt' --exclude='*.mat' --exclude='octave.*' --exclude='*' $host:$R/verify_*/ $STG/verify/$host/ || true
  rsync -a --include='*/' --include='residual_summary.csv' --include='summary.json' --include='eval.log' --exclude='*' $host:$R/eval_sample/ $STG/eval/$host/ || true
done
rsync -a compute-host:$R/inputs_year_checks.json compute-host:$R/year_input_stats.json compute-host:$R/manifests/manifest_info.json $STG/meta/
python3 -I $(dirname $0)/aggregate.py $STG/summ $OUT
