#!/bin/bash
# ref-v1 acceptance runs (a) (b) (c) (e) on one host; the year census is ref_batch_launch.sh.
# usage: ref_acceptance.sh <out_root> <parallel> [hf_selection.json] [manifest_dir]
#   abc_<cfg>/abc1..4       Demo rows (legacy references and ref-v1 configurations)
#   reg30_<cfg>/<set>/<id>  REG30 heating-season timestamps (heat_failures selection)
#   heat503_<cfg>/...       all 503 sampled heating-season timestamps (contains the 20 legacy failures)
#   zero_<cfg>/...          all 338 zero-demand timestamps
#   micro_<cfg>/abc1        non-zero device micro-case (configs micro_<cfg>.json)
# cfg legacy_ref / legacy_tight_ref = original MAIN.m (as is / tolerance-only edits); others = ref-v1 configs.
set -u
OUT=$1; NJ=$2
REPO=${REF_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
SEL=${3:-$HOME/code/ai4r-ies134/work/ref_v1/hf_selection.json}
MAN=${4:-$HOME/code/ai4r-ies134/runs/ts_scan/manifests}
C=$REPO/adapters/octave/ref_v1/configs
mkdir -p $OUT
J=$OUT/jobs.txt; : > $J
for c in legacy_ref legacy_tight_ref asis legacy_ra legacy legacy_tight corrected corrected_tight; do
  for k in 1 2 3 4; do d=$OUT/abc_$c/abc$k; mkdir -p $d; echo $k > $d/abc
    case $c in
      legacy_ref) echo "$d legacy asis 900" >> $J ;;
      legacy_tight_ref) echo "$d legacy tight 3600" >> $J ;;
      *) echo "$d ref $C/$c.json 600" >> $J ;;
    esac
  done
done
for c in legacy_ref legacy_tight_ref legacy_ra legacy legacy_tight corrected corrected_tight; do
  bash $REPO/scan/ref_prepare.sh $SEL $MAN $OUT/reg30_$c REG30 > $OUT/reg30_$c.list
  case $c in
    legacy_ref) sed 's/$/ legacy asis 900/' $OUT/reg30_$c.list >> $J ;;
    legacy_tight_ref) sed 's/$/ legacy tight 3600/' $OUT/reg30_$c.list >> $J ;;
    corrected) sed "s#\$# ref $C/corrected_inject.json 600#" $OUT/reg30_$c.list >> $J ;;
    corrected_tight) sed "s#\$# ref $C/corrected_inject_tight.json 600#" $OUT/reg30_$c.list >> $J ;;
    *) sed "s#\$# ref $C/$c.json 600#" $OUT/reg30_$c.list >> $J ;;
  esac
done
for c in asis legacy corrected; do
  spec=$C/$c.json; [ $c = corrected ] && spec=$C/corrected_inject.json
  bash $REPO/scan/ref_prepare.sh $SEL $MAN $OUT/heat503_$c HEAT503 > $OUT/heat503_$c.list
  bash $REPO/scan/ref_prepare.sh $SEL $MAN $OUT/zero_$c ZEROALL > $OUT/zero_$c.list
  sed "s#\$# ref $spec 600#" $OUT/heat503_$c.list >> $J
  sed "s#\$# ref $spec 600#" $OUT/zero_$c.list >> $J
done
for c in asis legacy_ra legacy corrected; do
  d=$OUT/micro_$c/abc1; mkdir -p $d; echo 1 > $d/abc
  echo "$d ref $C/micro_$c.json 600" >> $J
done
echo "jobs: $(wc -l < $J)"
xargs -a $J -P $NJ -L 1 bash $REPO/scan/ref_job.sh > $OUT/launch.log 2>&1
echo "REF ACCEPTANCE DONE $(date -Is) out=$OUT"
