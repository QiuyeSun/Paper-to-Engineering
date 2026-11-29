#!/usr/bin/env bash
# jobrun.sh - server-side job wrapper for AI4R-IES134 research runs (Linux servers; needs flock, timeout, setsid).
#
#   bash jobrun.sh [--slots N] [--timeout S] [--threads N|inherit] [--wait S] [--tag T] -- command args...
#
# Host-wide job slots, the convention shared by every AI4R job script on a host:
#   directory "${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}", files slot_1..slot_N, `flock -n` on one of them.
#   N = AI4R_MAX_JOBS if set, else 24 on hosts with >= 32 cores (gpu-host), 12 on hosts with >= 16 cores (compute-host),
#   else 3/4 of the cores.  --slots (or AI4R_REQ_JOBS) can lower N for this job, never raise it above the host's N.
# Per job: its own TMPDIR, BLAS threads (default 1), an outer `timeout -k 10` (the legacy gas loop has no
# iteration cap), and the job's process group recorded as $AI4R_JOB_DIR/<pgid>.pgid, so that the research harness
# can stop exactly the jobs of one run at its candidate freeze (no pkill).  The record is removed only when no
# member of the group is left: a `nohup x &` started inside the job keeps it, and the harness's kill finds it.
# Exit codes: the command's, 124 on timeout, 75 when no slot became free within --wait seconds.
set -u
TIMEOUT=600; THREADS=1; WAIT=900; TAG=job; REQ="${AI4R_REQ_JOBS:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --slots) REQ=$2; shift 2 ;;
    --timeout) TIMEOUT=$2; shift 2 ;;
    --threads) THREADS=$2; shift 2 ;;
    --wait) WAIT=$2; shift 2 ;;
    --tag) TAG=$2; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
[ $# -gt 0 ] || { echo "jobrun: no command" >&2; exit 2; }

host_slots() {
  if [ -n "${AI4R_MAX_JOBS:-}" ]; then echo "$AI4R_MAX_JOBS"; return; fi
  # online processors of the host (plain `nproc` follows OMP_NUM_THREADS, which job environments set to 1)
  local c; c=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc --all 2>/dev/null || echo 4)
  if [ "$c" -ge 32 ]; then echo 24; elif [ "$c" -ge 16 ]; then echo 12
  else c=$(( c * 3 / 4 )); [ "$c" -ge 1 ] || c=1; echo "$c"; fi
}
N=$(host_slots)
# the shared rule (ies134.refv1.parse_max_jobs, scan/ref_slot.sh): a positive decimal integer, anything else -> 12
case "$N" in ''|*[!0-9]*) N=12 ;; *) N=$((10#$N)); [ "$N" -ge 1 ] || N=12 ;; esac
case "$REQ" in ''|*[!0-9]*) ;; *) [ "$REQ" -ge 1 ] && [ "$REQ" -lt "$N" ] && N=$REQ ;; esac
SLOTDIR="${AI4R_SLOT_DIR:-/tmp/ai4r_slots_${USER:-$(id -un)}}"
mkdir -p "$SLOTDIR" 2>/dev/null; chmod 700 "$SLOTDIR" 2>/dev/null

start=$(date +%s); SLOT=""
while [ -z "$SLOT" ]; do
  for i in $(seq 1 "$N"); do
    exec 9>>"$SLOTDIR/slot_$i"
    if flock -n 9; then SLOT=$i; break; fi
    exec 9>&-
  done
  if [ -z "$SLOT" ]; then
    if [ $(( $(date +%s) - start )) -ge "$WAIT" ]; then
      echo "jobrun: no free slot of $N in $SLOTDIR after ${WAIT}s" >&2; exit 75
    fi
    sleep 2
  fi
done

JOBTMP=$(mktemp -d "${AI4R_TMP_ROOT:-/tmp}/ai4r_${TAG}.XXXXXX")
export TMPDIR="$JOBTMP"
if [ "$THREADS" != "inherit" ]; then
  export OMP_NUM_THREADS="$THREADS" OPENBLAS_NUM_THREADS="$THREADS" MKL_NUM_THREADS="$THREADS"
fi
echo "jobrun: slot $SLOT/$N ($SLOTDIR) tag=$TAG timeout=${TIMEOUT}s threads=$THREADS tmp=$JOBTMP" >&2
# own session = own process group (pgid = pid), recorded while it runs
setsid timeout -k 10 "$TIMEOUT" "$@" &
child=$!
PGFILE=""
if [ -n "${AI4R_JOB_DIR:-}" ]; then
  mkdir -p "$AI4R_JOB_DIR" 2>/dev/null && PGFILE="$AI4R_JOB_DIR/$child.pgid" && echo "$child" > "$PGFILE"
fi
trap 'kill -TERM -- -"$child" 2>/dev/null' TERM INT HUP
rc=0
wait "$child"; rc=$?
while kill -0 "$child" 2>/dev/null; do wait "$child"; rc=$?; done
# keep the record while anything of the group survives (detached `nohup ... &`): the harness kills it at the freeze
if [ -n "$PGFILE" ] && ! kill -0 -- -"$child" 2>/dev/null; then rm -f "$PGFILE"; fi
rm -rf "$JOBTMP"
[ "$rc" -eq 124 ] && echo "jobrun: timeout after ${TIMEOUT}s" >&2
exit "$rc"
