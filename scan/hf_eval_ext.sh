#!/bin/bash
# heat_failures extension: clean-room heat solves for HEAT503 (vs N04 runs) and N108 (MH1 prune vs N04+ZG runs).
# usage: hf_eval_ext.sh   (gpu-host, after lists/all2.txt finished)
set -u
B=$HOME/code/ai4r-ies134
R=$B/runs/heat_failures
source ~/anaconda3/etc/profile.d/conda.sh 2>/dev/null || source ~/miniforge3/etc/profile.d/conda.sh
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
mkdir -p $R/eval/HEAT503 $R/eval/N108
for d in $R/HEAT503/b/*/*; do id=$(basename $d)
  python -I $B/scan/hf_heat_solve.py $d/legacy_ws.mat $R/eval/HEAT503/$id.json --cmp b=$d/hf_heat.json
done > $R/eval/HEAT503.log 2>&1
for d in $R/N108/zg/*/*; do id=$(basename $d)
  python -I $B/scan/hf_heat_solve.py $d/legacy_ws.mat $R/eval/N108/${id}_prune.json --mh prune --cmp zg=$d/hf_heat.json
done > $R/eval/N108.log 2>&1
echo HF EVAL EXT DONE
