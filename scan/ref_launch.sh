#!/bin/bash
# Run ref_run_one.sh over a list of run dirs in parallel.
# usage: ref_launch.sh <run_dir_list.txt> <cfg.json|profile> <parallel> [timeout_s]
# Linux server tool. Each run holds one shared host-wide job slot (scan/ref_slot.sh: AI4R_SLOT_DIR,
# AI4R_MAX_JOBS), so overlapping launches of any track never exceed the host limit (gpu-host 24, compute-host 12).
set -u
LIST=$1; SPEC=$2; NJ=$3; TLIM=${4:-600}
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
xargs -a $LIST -P $NJ -I{} bash $REPO/scan/ref_run_one.sh {} $SPEC $TLIM
echo "REF LAUNCH DONE $(date -Is) list=$LIST spec=$SPEC"
