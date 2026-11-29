#!/bin/bash
# Prepare ref-v1 run dirs for heat_failures selection groups with the unchanged scan/prepare_runs.py
# (one inputs.json per timestamp from the ts_scan manifests) and print one run dir per line.
# usage: ref_prepare.sh <hf_selection.json> <manifest_dir> <runs_root> <GROUP>[,<GROUP>...] [extra run_id ...]
#   GROUP in FAIL, REG30, ZERO5, ZEROALL, HEAT503, N108; extra run_ids (e.g. D25_20191102T2045) are looked up
#   in the manifest named by their prefix. Run dirs: <runs_root>/<set>/<run_id>/inputs.json
set -u
SEL=$1; MAN=$2; ROOT=$3; GRP=$4; shift 4
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
source "$REPO/scan/ref_slot.sh"
ai4r_conda_env
python -I - "$SEL" "$GRP" "$@" > $ROOT.ids.tmp <<'EOF'
import json, sys
sel = json.load(open(sys.argv[1]))
ids = {}
for g in sys.argv[2].split(","):
    for x in sel[g]:
        ids.setdefault(x["set"], set()).add(x["run_id"])
for rid in sys.argv[3:]:
    ids.setdefault(rid.split("_")[0], set()).add(rid)
for s, v in sorted(ids.items()):
    print(s, ",".join(sorted(v)))
EOF
while read SET IDS; do
  python -I $REPO/scan/prepare_runs.py $MAN/manifest_$SET.jsonl $ROOT --only $IDS
done < $ROOT.ids.tmp
rm -f $ROOT.ids.tmp
