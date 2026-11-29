# Shared host-wide job slots (AI4R convention), sourced by the scan/ref_*.sh server tools (Linux only).
#   directory ${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, files slot_1..slot_N, non-blocking `flock -n`.
#   N (ai4r_host_slots) follows the one AI4R_MAX_JOBS rule of every slot user on a host (ies134.refv1.parse_max_jobs
#   is identical): unset or empty -> the host default of research/templates/jobrun.sh, 24 on hosts with >= 32
#   online processors (gpu-host), 12 with >= 16 (compute-host), else 3/4 of them (at least 1); a positive decimal integer
#   (ASCII digits only, no blanks) -> that number; anything else (0, a sign, blanks, other characters) -> 12.
#   The processor count comes from `getconf _NPROCESSORS_ONLN`, never from `nproc`, which follows OMP_NUM_THREADS
#   (=1 in job scripts). The same files are used by ies134/refv1.py (fcntl.flock), so bash and Python jobs share one
#   limit.
# ai4r_slot_acquire [poll_s]  blocks until a slot is free and keeps it on fd 9 until the calling shell exits;
#   exports AI4R_SLOT_HELD=<n> and AI4R_SLOT_LEVEL=<k> for the children (same rule as ies134.refv1.Slot).
#   The token of the slot this shell is already inside: a descriptor on <dir>/slot_<m> inherited on fd 9 (jobrun.sh
#   keeps its slot's flock there but exports no token) counts as AI4R_SLOT_HELD=<m>, AI4R_SLOT_LEVEL=1 and wins over
#   an AI4R_SLOT_HELD naming another slot (stale or foreign); else AI4R_SLOT_HELD=<n>, AI4R_SLOT_LEVEL=<k>
#   (default 1). The token is used by ONE claimant per level (flock -n on slot_<n>.nested, or slot_<n>.nested<k>
#   for k > 1, kept on fd 8 for the shell's lifetime; slot_<n> is probed on fd 7, so fd 9 is never released early):
#   - slot_<n> really held (the parent's): this shell rides on it;
#   - slot_<n> free (stale token): this shell holds slot_<n> itself when 1 <= n <= N, else uses the pool;
#   - the level already claimed (a parallel launch under the same token): this shell takes a slot of its own.
#   The claimant exports level k+1 (a fresh slot exports level 1), so exactly one descendant per level - e.g. the one
#   ies134.refv1 driver a rider starts - reuses the slot: nested jobs neither double-book nor bypass the limit.
ai4r_host_slots() {
  local v="${AI4R_MAX_JOBS:-}" c
  if [ -n "$v" ]; then
    case "$v" in *[!0123456789]*) echo 12; return ;; esac
    v=$((10#$v))
    if [ "$v" -ge 1 ]; then echo "$v"; else echo 12; fi
    return
  fi
  c=$(getconf _NPROCESSORS_ONLN 2>/dev/null)
  case "$c" in ''|*[!0123456789]*) c=$(nproc --all 2>/dev/null || echo 4);; esac   # nproc --all ignores OMP_NUM_THREADS
  if [ "$c" -ge 32 ]; then echo 24; elif [ "$c" -ge 16 ]; then echo 12
  else c=$(( c * 3 / 4 )); [ "$c" -ge 1 ] || c=1; echo "$c"; fi
}

# ai4r_inherited_slot DIR: the slot number of a descriptor on DIR/slot_<m> inherited on fd 9 (Linux /proc), else
# nothing (status 1)
ai4r_inherited_slot() {
  local t real
  t=$(readlink "/proc/${BASHPID:-$$}/fd/9" 2>/dev/null) || return 1
  real=$(cd "$1" 2>/dev/null && pwd -P) || return 1
  case "$t" in "$real"/slot_*) t=${t#"$real"/slot_} ;; *) return 1 ;; esac
  case "$t" in ''|*[!0123456789]*) return 1 ;; esac
  echo $((10#$t))
}

ai4r_slot_acquire() {
  local dir="${AI4R_SLOT_DIR:-/tmp/ai4r_slots_${USER:-$(id -un)}}" tok="${AI4R_SLOT_HELD:-}" lev="${AI4R_SLOT_LEVEL:-1}"
  local n s nest inh
  n=$(ai4r_host_slots)
  case "$tok" in ''|*[!0123456789]*) tok="" ;; *) tok=$((10#$tok)); [ "$tok" -ge 1 ] || tok="" ;; esac
  case "$lev" in ''|*[!0123456789]*) lev=1 ;; *) lev=$((10#$lev)); [ "$lev" -ge 1 ] && [ "$lev" -le 99 ] || lev=1 ;; esac
  mkdir -p "$dir"
  if inh=$(ai4r_inherited_slot "$dir") && [ "$inh" -ge 1 ] && [ "$inh" != "$tok" ]; then
    tok=$inh; lev=1                                                # jobrun.sh's slot (fd 9) without a token
  fi
  if [ -n "$tok" ]; then
    nest="$dir/slot_$tok.nested"
    [ "$lev" -gt 1 ] && nest="$nest$lev"
    exec 8>>"$nest"
    if flock -n 8; then
      exec 7>>"$dir/slot_$tok"                                     # probe on fd 7: fd 9 (a held slot) stays as is
      if ! flock -n 7; then                                        # the parent's slot: the one rider at this level
        exec 7>&-
        export AI4R_SLOT_HELD=$tok AI4R_SLOT_LEVEL=$((lev + 1)); return 0
      fi
      if [ "$tok" -le "$n" ]; then                                 # stale token: this shell holds the slot now
        exec 9>&7 7>&-
        export AI4R_SLOT_HELD=$tok AI4R_SLOT_LEVEL=$((lev + 1)); return 0
      fi
      exec 7>&- 8>&-                                               # stale and outside 1..N: never hold it
    else
      exec 8>&-                                                    # level already claimed: a slot of our own
    fi
  fi
  while true; do
    for s in $(seq 1 "$n"); do
      exec 9>>"$dir/slot_$s"
      if flock -n 9; then export AI4R_SLOT_HELD=$s AI4R_SLOT_LEVEL=1; return 0; fi
      exec 9>&-
    done
    sleep "${1:-1}"
  done
}

# ai4r_conda_env: activate the conda env (default ai4r-ies-core) from ~/miniforge3 (compute-host) or ~/anaconda3 (gpu-host)
ai4r_conda_env() {
  if [ -f ~/miniforge3/etc/profile.d/conda.sh ]; then source ~/miniforge3/etc/profile.d/conda.sh
  else source ~/anaconda3/etc/profile.d/conda.sh; fi
  conda activate "${AI4R_ENV:-ai4r-ies-core}"
}
