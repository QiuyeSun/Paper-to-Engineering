#!/bin/bash
# heat_failures: run a job list in parallel. Each line: "<run_dir> <variant> <timeout_s>".
# usage: hf_launch.sh <joblist> <parallel>
set -u
LIST=$1; P=${2:-24}
export HF_SCAN_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
xargs -P "$P" -L 1 bash -c 'bash "$HF_SCAN_DIR/hf_run_variant.sh" "$0" "$1" "$2"; echo "done $1 $(basename "$0") $(grep -o "EXIT=[0-9]*" "$0/exit.txt")"' < "$LIST"
echo "HF LAUNCH DONE $LIST"
