#!/bin/bash
# heat_failures: clean-room heat solves (hf_heat_solve.py) for every group, comparing with the legacy variants.
# usage: hf_eval_all.sh   (run on gpu-host after hf_launch.sh finished)
set -u
B=$HOME/code/ai4r-ies134
R=$B/runs/heat_failures
source ~/anaconda3/etc/profile.d/conda.sh 2>/dev/null || source ~/miniforge3/etc/profile.d/conda.sh
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
mkdir -p $R/eval/FAIL $R/eval/REG30 $R/eval/ZERO5 $R/eval/ZEROALL
for d in $R/FAIL/a/*/*; do id=$(basename $d); s=$(basename $(dirname $d))
  python -I $B/scan/hf_heat_solve.py $d/legacy_ws.mat $R/eval/FAIL/$id.json --keep-vectors \
    $(for v in a ai b bt; do echo --cmp $v=$R/FAIL/$v/$s/$id/hf_heat.json; done)
done > $R/eval/FAIL.log 2>&1
for d in $R/REG30/a/*/*; do id=$(basename $d); s=$(basename $(dirname $d))
  python -I $B/scan/hf_heat_solve.py $d/legacy_ws.mat $R/eval/REG30/$id.json \
    $(for v in a ai b at bt zg; do echo --cmp $v=$R/REG30/$v/$s/$id/hf_heat.json; done)
done > $R/eval/REG30.log 2>&1
for d in $R/ZERO5/a/*/*; do id=$(basename $d); s=$(basename $(dirname $d))
  for mh in none prune; do
    python -I $B/scan/hf_heat_solve.py $d/legacy_ws.mat $R/eval/ZERO5/${id}_$mh.json --mh $mh --keep-vectors \
      $(for v in a b zg zgt; do echo --cmp $v=$R/ZERO5/$v/$s/$id/hf_heat.json; done)
  done
done > $R/eval/ZERO5.log 2>&1
# all zero-demand timestamps: read-only use of the ts_scan workspaces (inputs only)
python -I -c "import json;[print(x['set'],x['run_id']) for x in json.load(open('$R/hf_selection.json'))['ZEROALL']]" | while read s id; do
  for mh in none prune; do
    python -I $B/scan/hf_heat_solve.py $B/runs/ts_scan/runs/$s/$id/legacy_ws.mat $R/eval/ZEROALL/${id}_$mh.json --mh $mh
  done
done > $R/eval/ZEROALL.log 2>&1
echo HF EVAL DONE
