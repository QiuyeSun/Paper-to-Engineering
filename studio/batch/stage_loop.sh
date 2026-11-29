#!/usr/bin/env bash
# Stage papers into the batch as soon as MinerU has parsed them (runs on the Mac).
#   stage_loop.sh CITES_JSON MINERU_REMOTE_DIR LOCAL_MINERU_DIR [MINERU_HOST] [COMPUTE_HOSTS] [PROGRESS_LOG]
# COMPUTE_HOSTS may be a comma list (e.g. compute-host,gpu-host): papers are dealt to the hosts in turn, in the
# order of CITES_JSON (each host runs its own orchestrator; the choice is recorded in BATCH_ROOT/hosts.json).
# Each round: pull finished MinerU parses, stage the new papers (paper.md + images + meta.json + READY) into
# ../batch_runs and the compute server, so the orchestrator's watch loop picks them up. When the MinerU driver
# writes ALLDONE, every remaining paper is staged (Zotero MinerU text as fallback) and the loop ends.
# SUPP_DIR (env, optional): folder of stage_supplied.py output; <key>/supplied is staged with the paper, before READY.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
AI4R="$(cd "$REPO/.." && pwd)"
CITES=$1; RDIR=$2; LDIR=$3; MHOST=${4:-gpu-host}; CHOSTS=${5:-compute-host}; IFS=, read -r -a HOSTS <<< "$CHOSTS"; NH=${#HOSTS[@]}; SEQ=0; PROG=${6:-batch2_progress.log}
PACK="$AI4R/literature_pack"; BR="$AI4R/batch_runs"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ai4r_stage.XXXXXX")"
mkdir -p "$LDIR"
keys=$(python3 -c "import json,sys;print(' '.join(x['key'] for x in json.load(open(sys.argv[1]))))" "$CITES")
while true; do
  rsync -a --include='*/' --include='markdown.md' --include='content_list.json' --include='run_info.json' --include='images/**' \
        --exclude='*' "$MHOST:$RDIR/" "$LDIR/" 2>/dev/null
  alldone=0; ssh -n "$MHOST" "grep -q ALLDONE ~/ai4r-mineru/logs/$PROG" 2>/dev/null && alldone=1
  new=()
  for k in $keys; do
    [ -f "$BR/papers/$k/src/READY" ] && continue
    if [ -f "$LDIR/$k/paper/standard/markdown.md" ] || [ -f "$LDIR/$k/paper/pipeline/markdown.md" ] || [ $alldone = 1 ]; then new+=("$k"); fi
  done
  if [ ${#new[@]} -gt 0 ]; then
    only=$(IFS=,; echo "${new[*]}")
    python3 "$HERE/build_inputs.py" --pack "$PACK" --cites "$CITES" --mineru-batch "$LDIR" --out "$TMP" --only "$only" > "$TMP/last.log" 2>&1
    for k in "${new[@]}"; do
      [ -f "$TMP/papers/$k/src/paper.md" ] || continue
      # optional pre-built supplementary data (stage_supplied.py output): SUPP_DIR/<key>/supplied -> src/supplied
      if [ -n "${SUPP_DIR:-}" ] && [ -d "$SUPP_DIR/$k/supplied" ]; then rm -rf "${TMP:?}/papers/$k/src/supplied"; cp -R "$SUPP_DIR/$k/supplied" "$TMP/papers/$k/src/"; fi
      date > "$TMP/papers/$k/src/READY"
      mkdir -p "$BR/papers/$k"; rsync -a "$TMP/papers/$k/src" "$BR/papers/$k/"
      CHOST=${HOSTS[$((SEQ % NH))]}; SEQ=$((SEQ + 1))
      ssh -n "$CHOST" "mkdir -p ~/ai4r-batch/papers/$k" && rsync -a "$TMP/papers/$k/src" "$CHOST:ai4r-batch/papers/$k/"
      python3 -c "import json,sys,os;p=sys.argv[1];d=json.load(open(p)) if os.path.exists(p) else {};d[sys.argv[2]]=sys.argv[3];json.dump(d,open(p,'w'),indent=1)" "$BR/hosts.json" "$k" "$CHOST"
      echo "$(date +%H:%M:%S) staged $k on $CHOST ($(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['text_source'])" "$TMP/papers/$k/src/meta.json"))"
    done
  fi
  left=0; for k in $keys; do [ -f "$BR/papers/$k/src/READY" ] || left=$((left+1)); done
  if [ $left = 0 ]; then echo "all staged"; break; fi
  [ $alldone = 1 ] && { echo "ALLDONE but $left not staged (no text)"; break; }
  sleep 120
done
