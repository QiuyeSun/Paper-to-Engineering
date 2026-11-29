#!/bin/bash
# Dispatch one acceptance job line "<run_dir> <kind> <spec> <timeout_s>":
#   kind ref     -> ref_run_one.sh <run_dir> <spec> <timeout>
#   kind legacy  -> ref_legacy_run.sh <run_dir> <spec: asis|tight> <timeout>
set -u
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
case "$2" in
  ref) bash $REPO/scan/ref_run_one.sh "$1" "$3" "$4" ;;
  legacy) bash $REPO/scan/ref_legacy_run.sh "$1" "$3" "$4" ;;
  *) echo "unknown kind $2" >&2; exit 2 ;;
esac
echo "done $2 $3 $1"
