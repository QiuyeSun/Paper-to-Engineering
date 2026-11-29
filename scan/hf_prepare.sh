#!/bin/bash
# heat_failures: rebuild DERIVED-LEGACY-INJECT inputs (prepare_runs.py, ts_scan manifests) for every variant
# and write job lists. Run on gpu-host.
# usage: hf_prepare.sh <hf_selection.json>
set -u
SEL=$1
B=$HOME/code/ai4r-ies134
R=$B/runs/heat_failures
MAN=$B/runs/ts_scan/manifests
mkdir -p $R/lists
source ~/anaconda3/etc/profile.d/conda.sh 2>/dev/null || source ~/miniforge3/etc/profile.d/conda.sh
conda activate "${AI4R_ENV:-ai4r-ies-core}"
# group -> variants (timeout s). Tight variants get a 1000-iteration cap, hence a longer limit.
declare -A VARS=( [FAIL]="a:600 ai:600 b:600 bt:2400" [REG30]="a:600 ai:600 b:600 at:2400 bt:2400 zg:600" [ZERO5]="a:600 b:600 zg:600 zgt:2400" )
for G in FAIL REG30 ZERO5; do
  for VT in ${VARS[$G]}; do
    V=${VT%%:*}; T=${VT##*:}
    : > $R/lists/${G}_${V}.txt
    for SET in A25 C25 D25; do
      IDS=$(python -I -c "import json,sys;s=json.load(open('$SEL'));print(','.join(x['run_id'] for x in s['$G'] if x['set']=='$SET'))")
      [ -z "$IDS" ] && continue
      python -I $B/scan/prepare_runs.py $MAN/manifest_$SET.jsonl $R/$G/$V --only $IDS | while read d; do echo "$d $V $T" >> $R/lists/${G}_${V}.txt; done
    done
    echo "$G $V $(wc -l < $R/lists/${G}_${V}.txt)"
  done
done
