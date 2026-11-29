#!/bin/bash
# usage: launch.sh <run_list.txt> <parallel_jobs> [timeout_s]
# Runs run_one.sh for each run dir in the list with xargs -P (each job: own TMPDIR + own scratch Demo copy).
set -u
LIST=$1; NJ=$2; TLIM=${3:-600}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
xargs -a "$LIST" -P "$NJ" -I{} "$HERE/run_one.sh" {} "$TLIM"
echo "LAUNCH DONE $(date -Is) list=$LIST" 
