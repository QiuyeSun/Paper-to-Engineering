#!/usr/bin/env bash
# DERIVED-case probes (never the legacy case): which input set reproduces the paper's Fig. E1(a)/E2(a)?
#   P1_QC_E108cfg   : initial Q table (MAIN L438 off) + initial cold table (MAIN L18 off) + E108/E109 upstream per config
#   P2_QCWT_E108cfg : P1 + initial WT table (MAIN L435 off)
#   P3_Q_E108cfg    : initial Q + E108/E109 per config (cold from abc=1)
#   P4_QWT_E108cfg  : initial Q + initial WT + E108/E109 per config (cold from abc=1)
# Usage: run_paper_case_probes.sh <run_root> [probe names...]   (default: P1 P2 P3)
set -u
RUN_ROOT=$1
LEGACY=${LEGACY:-$HOME/code/ai4r-ies134/legacy}
for c in "$HOME/miniforge3/etc/profile.d/conda.sh" "$HOME/anaconda3/etc/profile.d/conda.sh"; do [ -f "$c" ] && source "$c" && break; done
conda activate "${AI4R_ENV:-ai4r-ies-core}"
export MATPOWER_ROOT=$(python -c "import matpower;print(matpower.path_matpower)")
mkdir -p "$RUN_ROOT"
probe() {
  local name=$1; shift
  local R="$RUN_ROOT/$name" W="/tmp/ai4r_probe_$name"
  rm -rf "$W" "$W.tmp"; cp -r "$LEGACY/demo_mef" "$W"; mkdir -p "$W.tmp" "$R"
  for mod in "$@"; do
    case $mod in
      Q)   sed -i '438s/^/% [DERIVED-MOD] /' "$W/MAIN.m" ;;
      C)   sed -i '18s/^/% [DERIVED-MOD] /' "$W/MAIN.m" ;;
      WT)  sed -i '435s/^/% [DERIVED-MOD] /' "$W/MAIN.m" ;;
      E108) sed -i '267s/^21\t108/20\t108/; 268s/^20\t109/21\t109/' "$W/Edata.m" ;;
    esac
  done
  { echo "DERIVED CASE $name (MODIFIED COPY - not the legacy case); mods: $*";
    diff <(cat "$LEGACY/demo_mef/MAIN.m") "$W/MAIN.m"; diff "$LEGACY/demo_mef/Edata.m" "$W/Edata.m"; } > "$R/MOD_NOTE.txt"
  env TMPDIR="$W.tmp" octave --no-gui --norc --eval "addpath('$LEGACY'); run_legacy_demo('$W','$R/legacy_ws.mat')" > "$R/octave.log" 2>&1
  echo "EXIT=$?" >> "$R/octave.log"
  rm -rf "$W" "$W.tmp"
}
shift
SEL=${*:-"P1 P2 P3"}
for s in $SEL; do
  case $s in
    P1) probe P1_QC_E108cfg Q C E108 ;;
    P2) probe P2_QCWT_E108cfg Q C WT E108 ;;
    P3) probe P3_Q_E108cfg Q E108 ;;
    P4) probe P4_QWT_E108cfg Q WT E108 ;;
  esac
done
echo DONE > "$RUN_ROOT/DONE"
