#!/bin/bash
# Re-run summarize_one.py on every finished run dir under <runs_root> (after classifier updates). usage: resummarize.sh <runs_root> [jobs]
set -u
if [ -f ~/miniforge3/etc/profile.d/conda.sh ]; then source ~/miniforge3/etc/profile.d/conda.sh; else source ~/anaconda3/etc/profile.d/conda.sh; fi
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
find $1 -mindepth 2 -maxdepth 2 -type d | while read d; do [ -f $d/exit.txt ] && echo $d; done > /tmp/ts_scan_resumm_$$.txt
xargs -a /tmp/ts_scan_resumm_$$.txt -P ${2:-8} -I{} sh -c 'python -I $HOME/code/ai4r-ies134/scan/summarize_one.py {} > {}/summarize.log 2>&1'
wc -l < /tmp/ts_scan_resumm_$$.txt
rm -f /tmp/ts_scan_resumm_$$.txt
