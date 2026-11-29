#!/usr/bin/env bash
# setup_env.sh - build the AI4R-IES134 runtime (Octave + MATPOWER + Python) on Linux/macOS,
# from official channels, a mainland-China mirror, or an offline bundle.
#
# Usage:  env/setup_env.sh [MODE] [PROFILE]      (PROFILE may also be given as AI4R_PROFILE)
#   PROFILE  core    (DEFAULT when no profile is given) core files (environment.yml, locks/<plat>.explicit.txt, locks/requirements-pip.lock.txt),
#                    env name "ai4r-ies-core"; pandapower 3.5.6 + conda scipy; the canonical env for ies134
#            pp      pandapipes profile (environment-pp.yml, locks/<plat>-pp.explicit.txt,
#                    locks/requirements-pp.lock.txt), env name "ai4r-ies-pp"; pandapipes 0.16 + pandapower 3.3.3
#                    (pandapipes pins it) + conda scipy 1.16; for generic-engine / cross-check work only
#   create   (default) solve the profile's environment file (or its lock, AI4R_USE_LOCK=1) and install it
#   probe    print which conda-forge / PyPI mirrors answer from this machine, then exit
#   lock     write env/locks/<platform>.explicit.txt and requirements-pip.lock.txt from the env
#   bundle   write an offline bundle (conda packages + pip wheels + locks) to AI4R_BUNDLE
#   offline  install from AI4R_BUNDLE without any network access (conda --offline, pip --no-index)
#   pack     conda-pack the env into AI4R_PACK_FILE (relocatable tarball)
#   unpack   unpack AI4R_PACK_FILE into AI4R_ENV_PREFIX and run conda-unpack (no conda needed)
#   register write the .pth that makes ies134 / ies134eval / ies134post importable from the env
#   check    run `python -m ies134 doctor` inside the env
#   verify   diff the env against the profile's lock files (conda file#md5 and pypi name==version); exit 1 on drift
#
# Environment variables (all optional):
#   AI4R_MIRROR        official | tuna | ustc | bfsu | nju | sjtu | aliyun | auto | comma list (default: official)
#                      sets both conda-forge and PyPI; "auto" probes and falls back in this order:
#                      tuna ustc bfsu nju sjtu official (aliyun's conda-forge path answered 404 on 2026-10-25);
#                      a comma list ("bfsu,tuna,official") is probed and tried in the given order
#   AI4R_CONDA_MIRROR  override the conda-forge mirror only (name above or a full channel URL)
#   AI4R_PYPI_MIRROR   override the PyPI mirror only (name above, tencent, or a full /simple URL)
#   AI4R_PROFILE       core | pp (see PROFILE above; the second positional argument wins; default core)
#   AI4R_ENV_NAME      env name (default: ai4r-ies-core or ai4r-ies-pp by profile; AI4R_ENV_NAME=ai4r-ies addresses
#                      the pre-profile shared env, which drifted on 2026-10-25)
#   AI4R_ENV_PREFIX    install at this path instead of a named env
#   AI4R_CONDA         conda executable (default: mamba, micromamba or conda, whichever is found)
#   AI4R_PKGS_DIR      private conda package cache (forces a real download; used for fresh tests);
#                      in MODE=bundle, packages already in this cache are hard-linked instead of downloaded
#   AI4R_DL_JOBS       parallel downloads in MODE=bundle (default 6)
#   AI4R_PIP_NO_CACHE  1 = pip --no-cache-dir
#   AI4R_USE_LOCK      1 = install exact builds from env/locks/ instead of solving
#   AI4R_BUNDLE        offline bundle directory (default env/offline/bundle[-pp]-<platform>)
#   AI4R_PACK_FILE     conda-pack tarball (default env/offline/ai4r-ies[-pp]-<platform>.tar.gz)
#   AI4R_WITH_PANDAPIPES 1 = deprecated alias of PROFILE=pp (pandapipes 0.16 pins pandapower 3.3.3, which the
#                      core lock cannot hold; installing it into the core env is what drifted "ai4r-ies" on 2026-10-25)
#   AI4R_REGISTER_REPO 1 (default) = add the repo, evaluator/ and postprocess/ to the env via a .pth file
#   AI4R_LOG           append timing / mirror attempt lines to this file (default env/setup_env.log)
set -euo pipefail

MODE=${1:-create}
PROFILE=${2:-${AI4R_PROFILE:-}}   # empty = not given: core (below), unless AI4R_WITH_PANDAPIPES=1 selects pp
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
LOG=${AI4R_LOG:-$HERE/setup_env.log}

say() { echo "[setup_env] $*" >&2; }
die() { say "ERROR: $*"; exit 1; }

if [ "${AI4R_WITH_PANDAPIPES:-0}" = 1 ]; then
  [ -z "$PROFILE" ] || [ "$PROFILE" = pp ] || die "AI4R_WITH_PANDAPIPES=1 conflicts with profile '$PROFILE' (use profile pp)"
  PROFILE=pp; say "AI4R_WITH_PANDAPIPES=1 -> profile pp (separate env; the core env keeps pandapower 3.5.6)"
fi
PROFILE=${PROFILE:-core}          # default profile: core (env ai4r-ies-core), the canonical env for ies134
case "$PROFILE" in
  core) SUFFIX=;    YML=$HERE/environment.yml;    DEFAULT_ENV=ai4r-ies-core; PIP_LOCK_NAME=requirements-pip.lock.txt ;;
  pp)   SUFFIX=-pp; YML=$HERE/environment-pp.yml; DEFAULT_ENV=ai4r-ies-pp;   PIP_LOCK_NAME=requirements-pp.lock.txt ;;
  *) die "unknown profile '$PROFILE' (core|pp)" ;;
esac
ENV_NAME=${AI4R_ENV_NAME:-$DEFAULT_ENV}

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) PLAT=linux-64 ;;  Linux-aarch64) PLAT=linux-aarch64 ;;
  Darwin-arm64) PLAT=osx-arm64 ;; Darwin-x86_64) PLAT=osx-64 ;;
  *) PLAT=unknown ;;
esac
LOCK_DIR=$HERE/locks
LOCK_CONDA=$LOCK_DIR/$PLAT$SUFFIX.explicit.txt
LOCK_PIP=$LOCK_DIR/$PIP_LOCK_NAME
BUNDLE=${AI4R_BUNDLE:-$HERE/offline/bundle$SUFFIX-$PLAT}
PACK_FILE=${AI4R_PACK_FILE:-$HERE/offline/ai4r-ies$SUFFIX-$PLAT.tar.gz}
OFFICIAL_CF=https://conda.anaconda.org/conda-forge
logline() { echo "$(date -u +%FT%TZ) host=$(hostname) mode=$MODE profile=${PROFILE:-none} $*" >> "$LOG"; say "$*"; }

conda_url() {
  case "$1" in
    official) echo "$OFFICIAL_CF" ;;
    tuna)   echo https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge ;;
    ustc)   echo https://mirrors.ustc.edu.cn/anaconda/cloud/conda-forge ;;
    bfsu)   echo https://mirrors.bfsu.edu.cn/anaconda/cloud/conda-forge ;;
    nju)    echo https://mirror.nju.edu.cn/anaconda/cloud/conda-forge ;;
    sjtu)   echo https://mirror.sjtu.edu.cn/anaconda/cloud/conda-forge ;;
    aliyun) echo https://mirrors.aliyun.com/anaconda/cloud/conda-forge ;;
    http*)  echo "${1%/}" ;;
    *) die "unknown conda mirror '$1'" ;;
  esac
}
pypi_url() {
  case "$1" in
    official) echo https://pypi.org/simple ;;
    tuna)    echo https://pypi.tuna.tsinghua.edu.cn/simple ;;
    ustc)    echo https://mirrors.ustc.edu.cn/pypi/simple ;;
    bfsu)    echo https://mirrors.bfsu.edu.cn/pypi/web/simple ;;
    nju)     echo https://mirror.nju.edu.cn/pypi/web/simple ;;
    sjtu)    echo https://mirror.sjtu.edu.cn/pypi/web/simple ;;
    aliyun)  echo https://mirrors.aliyun.com/pypi/simple ;;
    tencent) echo https://mirrors.cloud.tencent.com/pypi/simple ;;
    http*)   echo "${1%/}" ;;
    *) die "unknown PyPI mirror '$1'" ;;
  esac
}
# HTTP status of a small ranged GET (HEAD is not answered by every mirror).
http_code() { curl -s -o /dev/null -L --max-time "${2:-15}" -r 0-0 -w '%{http_code}' "$1" 2>/dev/null || true; }
conda_ok() { case "$(http_code "$(conda_url "$1")/noarch/repodata.json")" in 200|206) return 0 ;; esac; return 1; }
pypi_ok()  { case "$(http_code "$(pypi_url "$1")/pip/")" in 200|206) return 0 ;; esac; return 1; }

find_conda() {
  if [ -n "${AI4R_CONDA:-}" ]; then echo "$AI4R_CONDA"; return; fi
  for c in mamba micromamba conda; do command -v "$c" >/dev/null 2>&1 && { echo "$c"; return; }; done
  for p in "$HOME/miniforge3/bin/conda" "$HOME/anaconda3/bin/conda" "$HOME/miniconda3/bin/conda"; do
    [ -x "$p" ] && { echo "$p"; return; }
  done
  die "no conda/mamba/micromamba found (install Miniforge, or use MODE=unpack with a conda-pack tarball)"
}

target_args() { if [ -n "${AI4R_ENV_PREFIX:-}" ]; then echo "-p $AI4R_ENV_PREFIX"; else echo "-n $ENV_NAME"; fi; }
env_prefix() {
  if [ -n "${AI4R_ENV_PREFIX:-}" ]; then echo "$AI4R_ENV_PREFIX"; return; fi
  "$CONDA" env list 2>/dev/null | awk -v n="$ENV_NAME" '$1==n {print $NF}'
}
env_python() { local p; p=$(env_prefix); [ -x "$p/bin/python" ] || die "env python not found under '$p'"; echo "$p/bin/python"; }

# conda specs ("C <spec>") and pip specs ("P <spec>") from environment.yml
yml_specs() {
  awk '
    /^dependencies:/ {dep=1; next}
    dep && /^[^ #]/ {dep=0}
    dep {
      line=$0; sub(/[ \t]+#.*/, "", line)
      if (line ~ /^  - pip:/) {pip=1; next}
      if (line ~ /^  - /) {pip=0; sub(/^  - /, "", line); print "C " line; next}
      if (pip && line ~ /^ +- /) {sub(/^ +- /, "", line); print "P " line}
    }' "$YML"
}

pip_install() {  # pip_install <python> <pypi-url> <args...>
  local py=$1 url=$2; shift 2
  local extra=()
  if [ "${AI4R_PIP_NO_CACHE:-0}" = 1 ]; then extra+=(--no-cache-dir); fi
  case "$url" in http://*) extra+=(--trusted-host "$(echo "$url" | awk -F/ '{print $3}')") ;; esac
  PIP_DEFAULT_TIMEOUT=${PIP_DEFAULT_TIMEOUT:-60} "$py" -m pip install --disable-pip-version-check \
    -i "$url" ${extra[@]+"${extra[@]}"} "$@"
}

register_repo() {
  [ "${AI4R_REGISTER_REPO:-1}" = 1 ] || return 0
  [ -d "$REPO/ies134" ] || return 0
  local py site; py=$(env_python)
  site=$("$py" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
  {
    echo "$REPO"
    for sub in evaluator postprocess; do if [ -d "$REPO/$sub" ]; then echo "$REPO/$sub"; fi; done
  } > "$site/ai4r_ies134.pth"
  say "registered $REPO (+evaluator, postprocess) in $site/ai4r_ies134.pth"
}

mirror_candidates() {  # mirror names to try, in order: "auto", a comma list ("aliyun,tuna"), or one name
  local m=${AI4R_MIRROR:-official}
  if [ "$m" = auto ]; then echo "tuna ustc bfsu nju sjtu official"; else echo "$m" | tr ',' ' '; fi
}

do_create_one() {  # do_create_one <conda-mirror> <pypi-mirror>; returns conda/pip exit status
  local cm=$1 pm=$2 curl_ purl t0 t1 rc=0
  curl_=$(conda_url "$cm"); purl=$(pypi_url "$pm")
  local -a cspecs=() pspecs=()
  while read -r kind spec; do
    case "$kind" in C) cspecs+=("$spec") ;; P) pspecs+=("$spec") ;; esac
  done < <(yml_specs)
  if [ -n "${AI4R_PKGS_DIR:-}" ]; then mkdir -p "$AI4R_PKGS_DIR"; export CONDA_PKGS_DIRS=$AI4R_PKGS_DIR; fi
  export CONDA_REMOTE_READ_TIMEOUT_SECS=${CONDA_REMOTE_READ_TIMEOUT_SECS:-120} CONDA_REMOTE_MAX_RETRIES=${CONDA_REMOTE_MAX_RETRIES:-5}
  t0=$(date +%s)
  if [ "${AI4R_USE_LOCK:-0}" = 1 ]; then
    [ -f "$LOCK_CONDA" ] || die "no lock $LOCK_CONDA"
    local lk; lk=$(mktemp); sed "s#$OFFICIAL_CF#$curl_#" "$LOCK_CONDA" > "$lk"
    # shellcheck disable=SC2046
    "$CONDA" create -y $(target_args) --file "$lk" || rc=$?
    rm -f "$lk"
  else
    # shellcheck disable=SC2046
    "$CONDA" create -y $(target_args) --override-channels -c "$curl_" ${cspecs[@]+"${cspecs[@]}"} || rc=$?
  fi
  t1=$(date +%s)
  logline "conda_create conda_mirror=$cm url=$curl_ rc=$rc seconds=$((t1 - t0)) pkgs_dir=${AI4R_PKGS_DIR:-default} lock=${AI4R_USE_LOCK:-0}"
  [ $rc = 0 ] || return $rc
  local py; py=$(env_python)
  t0=$(date +%s)
  if [ "${AI4R_USE_LOCK:-0}" = 1 ] && [ -f "$LOCK_PIP" ]; then
    pip_install "$py" "$purl" --no-deps -r "$LOCK_PIP" || rc=$?
  else
    pip_install "$py" "$purl" ${pspecs[@]+"${pspecs[@]}"} || rc=$?
  fi
  t1=$(date +%s)
  logline "pip_install pypi_mirror=$pm url=$purl rc=$rc seconds=$((t1 - t0))"
  return $rc
}

mode_create() {
  CONDA=$(find_conda); say "using $CONDA ($("$CONDA" --version 2>&1 | head -1)); target: $(target_args)"
  local T0 cm pm ok=0 multi=0; T0=$(date +%s)
  [ "$(mirror_candidates | wc -w)" -gt 1 ] && multi=1
  for m in $(mirror_candidates); do
    cm=${AI4R_CONDA_MIRROR:-$m}; pm=${AI4R_PYPI_MIRROR:-$m}
    if [ $multi = 1 ] && ! conda_ok "$cm"; then logline "probe conda_mirror=$cm FAILED, next"; continue; fi
    if [ $multi = 1 ] && ! pypi_ok "$pm"; then
      logline "probe pypi_mirror=$pm FAILED, falling back to tuna/official for PyPI"
      if pypi_ok tuna; then pm=tuna; else pm=official; fi
    fi
    if do_create_one "$cm" "$pm"; then ok=1; break; fi
    logline "attempt with conda=$cm pypi=$pm failed"
    # shellcheck disable=SC2046
    "$CONDA" env remove -y $(target_args) >/dev/null 2>&1 || true
  done
  [ $ok = 1 ] || die "all mirror attempts failed (see $LOG)"
  register_repo
  logline "create_total seconds=$(( $(date +%s) - T0 )) prefix=$(env_prefix)"
  mode_check || true
}

mode_probe() {
  for m in official tuna ustc bfsu nju sjtu aliyun; do
    printf 'conda-forge %-8s %s %s\n' "$m" "$(http_code "$(conda_url "$m")/noarch/repodata.json")" "$(conda_url "$m")"
  done
  for m in official tuna ustc bfsu nju sjtu aliyun tencent; do
    printf 'pypi        %-8s %s %s\n' "$m" "$(http_code "$(pypi_url "$m")/pip/")" "$(pypi_url "$m")"
  done
}

mode_lock() {
  CONDA=$(find_conda); local p; p=$(env_prefix); mkdir -p "$LOCK_DIR"
  # explicit spec with md5, mirror prefix normalised back to the official conda-forge URL
  "$CONDA" list -p "$p" --explicit --md5 \
    | sed -E "s#https?://[^ ]*/conda-forge/#$OFFICIAL_CF/#" > "$LOCK_CONDA"
  "$CONDA" list -p "$p" | awk '$NF=="pypi" {print $1"=="$2}' > "$LOCK_PIP"
  say "wrote $LOCK_CONDA ($(grep -c '^http' "$LOCK_CONDA") conda pkgs) and $LOCK_PIP ($(wc -l < "$LOCK_PIP") pip pkgs)"
}

mode_bundle() {
  CONDA=$(find_conda); if [ ! -f "$LOCK_CONDA" ]; then mode_lock; fi
  local cm=${AI4R_CONDA_MIRROR:-${AI4R_MIRROR:-official}} pm=${AI4R_PYPI_MIRROR:-${AI4R_MIRROR:-official}}
  if [ "$cm" = auto ]; then cm=tuna; fi
  if [ "$pm" = auto ]; then pm=tuna; fi
  local T0 base url f n=0; T0=$(date +%s); base=$(conda_url "$cm")
  mkdir -p "$BUNDLE/pkgs" "$BUNDLE/wheelhouse"
  cp "$LOCK_CONDA" "$LOCK_PIP" "$YML" "$BUNDLE/"
  # conda packages: hard links from a package cache that already holds them (AI4R_PKGS_DIR, e.g. the private
  # cache of a fresh create), else parallel plain downloads of the locked URLs (md5 is checked by conda at install)
  local cache=${AI4R_PKGS_DIR:-} todo; todo=$(mktemp)
  while read -r url; do
    f=${url##*/}; f=${f%%#*}; n=$((n + 1))
    [ -s "$BUNDLE/pkgs/$f" ] && continue
    if [ -n "$cache" ] && [ -s "$cache/$f" ]; then
      ln "$cache/$f" "$BUNDLE/pkgs/$f" 2>/dev/null || cp "$cache/$f" "$BUNDLE/pkgs/$f"
    else
      echo "${url%%#*}" >> "$todo"
    fi
  done < <(grep '^http' "$LOCK_CONDA" | sed "s#$OFFICIAL_CF#$base#")
  say "bundle: $n conda packages, $(wc -l < "$todo") to download with ${AI4R_DL_JOBS:-6} parallel jobs"
  # shellcheck disable=SC2016
  xargs -P "${AI4R_DL_JOBS:-6}" -n 1 sh -c '[ -n "$1" ] || exit 0; curl -fsSL --retry 3 --max-time 900 -o "$0/${1##*/}" "$1"' \
    "$BUNDLE/pkgs" < "$todo"
  rm -f "$todo"
  local py; py=$(env_python)
  "$py" -m pip download --disable-pip-version-check --no-deps -d "$BUNDLE/wheelhouse" -i "$(pypi_url "$pm")" -r "$LOCK_PIP"
  logline "bundle dir=$BUNDLE conda_pkgs=$n size=$(du -sh "$BUNDLE" | cut -f1) seconds=$(( $(date +%s) - T0 )) conda_mirror=$cm pypi_mirror=$pm"
}

mode_offline() {
  CONDA=$(find_conda); [ -d "$BUNDLE/pkgs" ] || die "no bundle at $BUNDLE"
  local T0 lk; T0=$(date +%s); lk=$(mktemp)
  # explicit spec pointing at the bundle files; --offline forbids any network access by conda
  { echo "@EXPLICIT"; grep '^http' "$BUNDLE/$(basename "$LOCK_CONDA")" \
      | sed -E "s#^https?://.*/([^/#]+)(\#.*)?\$#file://$BUNDLE/pkgs/\1\2#"; } > "$lk"
  # shellcheck disable=SC2046
  CONDA_PKGS_DIRS=$(mktemp -d) "$CONDA" create -y --offline $(target_args) --file "$lk"
  rm -f "$lk"
  local py; py=$(env_python)
  "$py" -m pip install --disable-pip-version-check --no-index --no-deps --find-links "$BUNDLE/wheelhouse" \
    -r "$BUNDLE/$(basename "$LOCK_PIP")"
  register_repo
  logline "offline_install seconds=$(( $(date +%s) - T0 )) prefix=$(env_prefix) bundle=$BUNDLE"
  mode_check || true
}

mode_pack() {
  CONDA=$(find_conda); local p py tmp; p=$(env_prefix); py=$(env_python); tmp=$(mktemp -d)
  mkdir -p "$(dirname "$PACK_FILE")"
  # conda-pack is run from a throw-away --target dir so the env itself is not modified
  pip_install "$py" "$(pypi_url "${AI4R_PYPI_MIRROR:-${AI4R_MIRROR:-official}}")" -q --target "$tmp" conda-pack
  # --ignore-missing-files: pip replaced some conda files (pandas/scipy wheels); the wheels are packed instead
  PYTHONPATH=$tmp "$py" -c 'import sys; from conda_pack.cli import main; sys.exit(main())' \
    -p "$p" -o "$PACK_FILE" --ignore-missing-files --force
  rm -rf "$tmp"
  logline "pack file=$PACK_FILE size=$(du -sh "$PACK_FILE" | cut -f1)"
}

mode_unpack() {
  [ -n "${AI4R_ENV_PREFIX:-}" ] || die "set AI4R_ENV_PREFIX for unpack"
  [ -f "$PACK_FILE" ] || die "no tarball $PACK_FILE"
  local T0; T0=$(date +%s)
  mkdir -p "$AI4R_ENV_PREFIX"; tar -xzf "$PACK_FILE" -C "$AI4R_ENV_PREFIX"
  # conda-unpack's shebang is "/usr/bin/env python": call it with the unpacked interpreter explicitly
  "$AI4R_ENV_PREFIX/bin/python" "$AI4R_ENV_PREFIX/bin/conda-unpack"
  register_repo
  logline "unpack seconds=$(( $(date +%s) - T0 )) prefix=$AI4R_ENV_PREFIX"
  mode_check || true
}

mode_check() {
  local py
  if [ -n "${AI4R_ENV_PREFIX:-}" ]; then py=$AI4R_ENV_PREFIX/bin/python; else CONDA=${CONDA:-$(find_conda)}; py=$(env_python); fi
  local bin; bin=$(dirname "$py")
  if [ -d "$REPO/ies134" ]; then
    PATH="$bin:$PATH" PYTHONPATH="$REPO${PYTHONPATH:+:$PYTHONPATH}" "$py" -m ies134 doctor
  else
    PATH="$bin:$PATH" octave --version | head -1
    "$py" -c 'import matpower, numpy, scipy; print("matpower", matpower.__version__, matpower.path_matpower)'
  fi
}

mode_verify() {  # env vs the profile's locks; prints a unified diff of each side, exit 1 on any difference
  CONDA=${CONDA:-$(find_conda)}; local p t rc=0 side; p=$(env_prefix)
  [ -n "$p" ] && [ -d "$p/conda-meta" ] || die "env not found ($(target_args))"
  [ -f "$LOCK_CONDA" ] && [ -f "$LOCK_PIP" ] || die "lock files missing: $LOCK_CONDA $LOCK_PIP"
  t=$(mktemp -d)
  norm_pip() { awk -F'==' 'NF==2 {n=tolower($1); gsub(/[-_.]+/, "-", n); print n "==" $2}' | LC_ALL=C sort; }
  grep '^http' "$LOCK_CONDA" | sed 's#.*/##' | LC_ALL=C sort > "$t/conda.lock"
  "$CONDA" list -p "$p" --explicit --md5 | grep '^http' | sed 's#.*/##' | LC_ALL=C sort > "$t/conda.env"
  norm_pip < "$LOCK_PIP" > "$t/pypi.lock"
  "$CONDA" list -p "$p" | awk '$NF=="pypi" {print $1 "==" $2}' | norm_pip > "$t/pypi.env"
  for side in conda pypi; do
    if diff -u "$t/$side.lock" "$t/$side.env" > "$t/$side.diff"; then
      say "verify $side: $(wc -l < "$t/$side.env" | tr -d ' ') packages, identical to $(basename "$( [ $side = conda ] && echo "$LOCK_CONDA" || echo "$LOCK_PIP")")"
    else
      rc=1; say "verify $side: DRIFT (- lock, + env):"; grep -E '^[-+][^-+]' "$t/$side.diff" >&2 || true
    fi
  done
  if [ -d "$REPO/ies134" ]; then
    PYTHONPATH="$REPO" "$p/bin/python" -c 'import json; from ies134 import envinfo; f = envinfo.env_fingerprint(); print(json.dumps({k: f.get(k) for k in ("sha256", "n_conda", "n_pypi", "matches_lock", "lock_sha256")}))' || true
  fi
  rm -rf "$t"
  logline "verify prefix=$p conda_lock=$(basename "$LOCK_CONDA") pip_lock=$(basename "$LOCK_PIP") rc=$rc"
  return $rc
}

case "$MODE" in
  create) mode_create ;; probe) mode_probe ;; lock) mode_lock ;; bundle) mode_bundle ;;
  offline) mode_offline ;; pack) mode_pack ;; unpack) mode_unpack ;; check) mode_check ;; verify) mode_verify ;;
  register) CONDA=$( [ -n "${AI4R_ENV_PREFIX:-}" ] && echo conda || find_conda ); register_repo ;;
  -h|--help|help) sed -n '2,/^set -euo/p' "$0" | sed '$d' ;;
  *) die "unknown mode '$MODE' (create|probe|lock|bundle|offline|pack|unpack|register|check|verify)" ;;
esac
