#!/bin/bash
# Run ref_gate.py over a list of workspaces in parallel parts.
# usage: ref_gate_launch.sh <ws_list.txt> <out_dir> <parallel> [prefix]
#   run id = prefix + the last REF_GATE_ID_DEPTH (default 1) parent directory names of each workspace, joined by '__'
#   out_dir/part_NN/<run_id>/{residual_summary.csv, ref_gate.json}, out_dir/part_NN/ref_gate_summary.csv
# Linux server tool; each part holds one shared host-wide job slot (scan/ref_slot.sh). Gates and conventions
# come from cases/gates_v1.yaml (ref_gate.py); labels from $IES134_DEMO_DIR or legacy/demo_mef if present.
set -u
LIST=$1; OUT=$2; NJ=$3; PFX=${4:-}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
source "$REPO/scan/ref_slot.sh"
ai4r_conda_env
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
mkdir -p $OUT
N=$(wc -l < $LIST); PER=$(( (N + NJ - 1) / NJ ))
split -l $PER -d -a 2 $LIST $OUT/list_
for f in $OUT/list_*; do
  k=${f##*_}
  ( ai4r_slot_acquire 1
    python -I $REPO/scan/ref_gate.py --gates $REPO/cases/gates_v1.yaml \
      --out $OUT/part_$k --prefix "$PFX" $(cat $f) > $OUT/part_$k.log 2>&1 ) &
done
wait
cat $OUT/part_*/ref_gate_summary.csv | awk 'NR==1 || !/^run_id,/' > $OUT/ref_gate_summary.csv
echo "GATE DONE $(date -Is) $OUT n=$(($(wc -l < $OUT/ref_gate_summary.csv) - 1))"
