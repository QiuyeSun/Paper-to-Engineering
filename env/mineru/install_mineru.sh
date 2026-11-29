#!/usr/bin/env bash
# install_mineru.sh - build the AI4R-IES134 MinerU env (PDF -> Markdown with formulas/tables) on Linux.
#
# It creates ONE new conda env (default "ai4r-mineru"), pip-installs a pinned MinerU 4.x release from a PyPI
# mirror, downloads the model weights from ModelScope (HuggingFace is not reachable from the lab servers),
# verifies them, turns MinerU telemetry off and writes a name==version lock. It never touches any other env;
# the locked project envs ai4r-ies-core / ai4r-ies-pp are refused outright.
#
# Usage:  bash env/mineru/install_mineru.sh [STEP ...]
#   STEP    all (default) = env pip models telemetry-off lock check
#           env     conda create the env (python 3.12, conda-forge mirror, --override-channels)
#           pip     pip install "mineru[<extra>]==<version>" from the PyPI mirror
#           models  download + verify the weights for every tier in MINERU_TIERS (ModelScope)
#           telemetry-off  set the doclib consent state to "disabled" (see step_telemetry_off)
#           lock    write mineru_env.lock.txt (name==version pins + sha256, model ids/file hashes, versions)
#           check   print versions, GPU/torch status and the MinerU tier status
#
# Environment variables (all optional):
#   MINERU_VERSION       MinerU release to pin (default 4.1.1, the current PyPI release on 2026-10-29;
#                        the 2.x line ended at 2.7.6 on 2026-02-06; MinerU 3.x/4.x replaced the 2.x
#                        "-b pipeline|vlm-*" backends by tiers: flash | basic | standard | advanced)
#   MINERU_EXTRA         full (default on Linux+NVIDIA: ONNX + PyTorch + llama.cpp + vLLM)
#                        | torch (ONNX + PyTorch + llama.cpp) | none (base: ONNX + llama.cpp, CPU/iGPU)
#   MINERU_TIERS         model sets to download (default "basic standard"; flash needs no models)
#   AI4R_MINERU_ENV      env name (default ai4r-mineru)
#   AI4R_MINERU_PREFIX   install at this path instead of a named env
#   AI4R_MINERU_REUSE    1 = allow the steps to run against an env that already exists (default: refuse)
#   CONDA                conda executable (default: $HOME/anaconda3/bin/conda, else the one on PATH)
#   PYTHON_VERSION       default 3.12 (MinerU 4.1 supports 3.11-3.14)
#   PYPI_INDEX           default https://pypi.tuna.tsinghua.edu.cn/simple (use https://pypi.org/simple abroad)
#   CONDA_CHANNEL        default https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge
#                        (use https://conda.anaconda.org/conda-forge abroad)
#   MINERU_MODEL_SOURCE  default modelscope (modelscope | huggingface | auto); weights go to $MINERU_HOME/models
#   MINERU_HOME          MinerU config/cache home (default $HOME/.mineru, MinerU's own default)
#   MINERU_LOCK_FILE     default <this dir>/mineru_env.lock.txt
#   AI4R_MINERU_FROM_LOCK 1 = the pip step installs the exact name==version pins of MINERU_LOCK_FILE instead of
#                        resolving "mineru[<extra>]==<version>" (same platform: linux-64, CUDA 13 wheels)
#   AI4R_MINERU_LOG      timing log (default $MINERU_HOME/ai4r_install_mineru.log, outside the repository)
#
# Windows: not driven by this script. In PowerShell with Python 3.12:
#   py -3.12 -m venv .mineru; .\.mineru\Scripts\Activate.ps1
#   pip install "mineru==4.1.1" -i https://pypi.tuna.tsinghua.edu.cn/simple   # base: ONNX (DirectML) + llama.cpp
#   $env:MINERU_MODEL_SOURCE="modelscope"; mineru-kit models download --tier basic
# For an NVIDIA GPU on Windows, mineru[full] needs a CUDA build of torch installed first (the cuXXX wheel index
# on download.pytorch.org that matches the driver), and uses lmdeploy instead of vLLM. Not tested here.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MINERU_VERSION=${MINERU_VERSION:-4.1.1}
MINERU_TIERS=${MINERU_TIERS:-basic standard}
ENV_NAME=${AI4R_MINERU_ENV:-ai4r-mineru}
PYTHON_VERSION=${PYTHON_VERSION:-3.12}
PYPI_INDEX=${PYPI_INDEX:-https://pypi.tuna.tsinghua.edu.cn/simple}
CONDA_CHANNEL=${CONDA_CHANNEL:-https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge}
export MINERU_MODEL_SOURCE=${MINERU_MODEL_SOURCE:-modelscope}
LOCK_FILE=${MINERU_LOCK_FILE:-$HERE/mineru_env.lock.txt}
LOG=${AI4R_MINERU_LOG:-${MINERU_HOME:-$HOME/.mineru}/ai4r_install_mineru.log}
mkdir -p "$(dirname "$LOG")"

say() { echo "[install_mineru] $*" >&2; }
die() { say "ERROR: $*"; exit 1; }
logt() { printf '%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"; }

case "$(uname -s)" in
  Linux) ;;
  Darwin) say "macOS: works with MINERU_EXTRA=none or torch (the full extra is Linux/Windows only)";;
  *) die "unsupported OS $(uname -s); see the Windows note at the top of this script";;
esac

if [ -z "${MINERU_EXTRA:-}" ]; then
  if [ "$(uname -s)" = Linux ] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    MINERU_EXTRA=full
  else
    MINERU_EXTRA=none
  fi
fi
case "$MINERU_EXTRA" in
  full|torch) SPEC="mineru[$MINERU_EXTRA]==$MINERU_VERSION";;
  none|base|"") SPEC="mineru==$MINERU_VERSION";;
  *) die "MINERU_EXTRA must be full, torch or none (got '$MINERU_EXTRA')";;
esac

# ---- conda + env location ------------------------------------------------------------------------------
if [ -z "${CONDA:-}" ]; then
  if [ -x "$HOME/anaconda3/bin/conda" ]; then CONDA=$HOME/anaconda3/bin/conda
  elif command -v conda >/dev/null 2>&1; then CONDA=$(command -v conda)
  else die "conda not found (set CONDA=/path/to/conda)"; fi
fi
case "$ENV_NAME" in
  ai4r-ies-core|ai4r-ies-pp|ai4r-ies|ai4r-ies-xval|base) die "refusing to touch env '$ENV_NAME' (project/base env)";;
esac
if [ -n "${AI4R_MINERU_PREFIX:-}" ]; then
  PREFIX=$AI4R_MINERU_PREFIX; LOC=(-p "$PREFIX")
else
  PREFIX="$("$CONDA" info --base)/envs/$ENV_NAME"; LOC=(-n "$ENV_NAME")
fi
PY="$PREFIX/bin/python"
env_exists() { [ -x "$PY" ] && [ -d "$PREFIX/conda-meta" ]; }

step_env() {
  if env_exists; then
    [ "${AI4R_MINERU_REUSE:-0}" = 1 ] || die "env $PREFIX already exists (set AI4R_MINERU_REUSE=1 to run the other steps against it)"
    say "env $PREFIX exists; reusing"; return 0
  fi
  local t0=$SECONDS
  say "conda create ${LOC[*]} python=$PYTHON_VERSION pip  (channel $CONDA_CHANNEL)"
  "$CONDA" create -y "${LOC[@]}" --override-channels -c "$CONDA_CHANNEL" "python=$PYTHON_VERSION" pip
  logt "env	$((SECONDS - t0)) s	$PREFIX	python=$PYTHON_VERSION	$CONDA_CHANNEL"
}

step_pip() {
  env_exists || die "env $PREFIX missing; run the env step first"
  local t0=$SECONDS
  say "pip install '$SPEC'  (index $PYPI_INDEX)"
  if [ "${AI4R_MINERU_FROM_LOCK:-0}" = 1 ]; then
    [ -f "$LOCK_FILE" ] || die "AI4R_MINERU_FROM_LOCK=1 but $LOCK_FILE is missing"
    local req; req=$(mktemp "${TMPDIR:-/tmp}/mineru_lock_req.XXXXXX")
    grep -v '^#' "$LOCK_FILE" | grep -v '^[[:space:]]*$' > "$req"
    say "pip install -r <pins of $LOCK_FILE> ($(wc -l < "$req") packages, index $PYPI_INDEX)"
    "$PY" -m pip install -r "$req" -i "$PYPI_INDEX"
    rm -f -- "${req:?}"
    logt "pip	$((SECONDS - t0)) s	from-lock $LOCK_FILE	$PYPI_INDEX"
    return 0
  fi
  "$PY" -m pip install --upgrade pip -i "$PYPI_INDEX"
  "$PY" -m pip install "$SPEC" -i "$PYPI_INDEX"
  logt "pip	$((SECONDS - t0)) s	$SPEC	$PYPI_INDEX"
}

kit() { PATH="$PREFIX/bin:$PATH" "$PREFIX/bin/mineru-kit" "$@"; }
mineru_cli() { PATH="$PREFIX/bin:$PATH" "$PREFIX/bin/mineru" "$@"; }

step_models() {
  env_exists || die "env $PREFIX missing"
  for tier in $MINERU_TIERS; do
    local t0=$SECONDS
    say "models download --tier $tier (MINERU_MODEL_SOURCE=$MINERU_MODEL_SOURCE)"
    kit models download --tier "$tier" --source "$MINERU_MODEL_SOURCE"
    kit models verify --tier "$tier"
    logt "models	$((SECONDS - t0)) s	tier=$tier	source=$MINERU_MODEL_SOURCE"
  done
}

# MinerU 4.1.1's doclib server (`mineru server start`, `mineru parse/read/search`) uploads anonymous usage
# telemetry unless the consent state is explicitly "disabled" (mineru/doclib/telemetry/service.py:100-101,
# "recover after prerelease"). The stateless `mineru-kit parse` used by run_mineru.sh has no telemetry code.
# This step starts the doclib server once, sets consent to disabled and stops it again.
step_telemetry_off() {
  env_exists || die "env $PREFIX missing"
  local was_running=0
  mineru_cli server status --json 2>/dev/null | grep -q '"running": *true' && was_running=1
  [ "$was_running" = 1 ] || mineru_cli server start >/dev/null
  mineru_cli telemetry disable
  mineru_cli telemetry status || true
  [ "$was_running" = 1 ] || mineru_cli server stop >/dev/null || true
}

step_lock() {
  env_exists || die "env $PREFIX missing"
  # `pip list --format=freeze` gives name==version for every package; `pip freeze` would write the conda-built
  # pip/packaging as "name @ file:///home/conda/feedstock_root/..." URLs that no other machine can install
  local freeze; freeze=$("$PY" -m pip list --format=freeze --disable-pip-version-check | LC_ALL=C sort)
  local fhash; fhash=$(printf '%s\n' "$freeze" | sha256sum | cut -c1-64)
  {
    echo "# AI4R-IES134 MinerU env lock (written by env/mineru/install_mineru.sh step 'lock')"
    echo "# generated_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "# host: $(hostname) | $(uname -srm) | $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-?}")"
    echo "# env: $PREFIX | python $("$PY" -c 'import platform; print(platform.python_version())')"
    echo "# conda: $("$CONDA" --version 2>&1) | channel $CONDA_CHANNEL"
    echo "# pip index: $PYPI_INDEX | spec: $SPEC"
    echo "# gpu: $(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | paste -sd ';' - || echo none)"
    "$PY" - <<'PYEOF' 2>/dev/null || true
import importlib.metadata as md
for n in ("mineru", "mineru-vl-utils", "mineru-llama-cpp", "docvortex", "torch", "torchvision", "vllm",
          "transformers", "onnxruntime", "onnxruntime-gpu", "modelscope", "pypdfium2"):
    try:
        print(f"# pkg: {n}=={md.version(n)}")
    except md.PackageNotFoundError:
        pass
try:
    import torch
    print(f"# torch.cuda: {torch.version.cuda} available={torch.cuda.is_available()} devices={torch.cuda.device_count()}")
except Exception as e:
    print(f"# torch: not importable ({type(e).__name__})")
PYEOF
    echo "# models (MINERU_MODEL_SOURCE=$MINERU_MODEL_SOURCE):"
    for tier in $MINERU_TIERS; do
      kit models verify --tier "$tier" 2>&1 | sed "s/^/# models[$tier]: /" || true
    done
    # repo ids, the ModelScope revision (only branch "master" exists, so it is mutable: the per-file sha256
    # below is the real pin) and a hash of every downloaded weight file
    MINERU_TIERS="$MINERU_TIERS" "$PY" -I - <<'PYEOF' 2>/dev/null || echo "# model manifest: failed"
import hashlib, os
from pathlib import Path
from mineru.config import get_config
from mineru.model import registry as reg
base = Path(get_config().model.base_dir).expanduser()
print(f"# model.base_dir: {base}")
repos = [v for v in vars(reg).values() if hasattr(v, "repos") and hasattr(v, "name")]
try:
    from modelscope.hub.api import HubApi
    api = HubApi()
except Exception:
    api = None
allh = hashlib.sha256()
for r in sorted(repos, key=lambda r: r.name):
    d = base / r.name
    if not d.is_dir():
        continue
    ms = r.repos.get("modelscope", "?")
    upd = "?"
    if api is not None:
        try:
            info = api.get_model(ms)
            br = api.get_model_branches_and_tags(ms)
            upd = f"revision={','.join(br[0]) or '?'} UpdatedAt={info.get('UpdatedAt')}"
        except Exception as e:
            upd = f"(modelscope query failed: {type(e).__name__})"
    print(f"# model_repo: {r.name} = modelscope:{ms} | huggingface:{r.repos.get('huggingface', '-')} | {upd}")
    for f in sorted(p for p in d.rglob("*") if p.is_file()):
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        rel = f.relative_to(base).as_posix()
        allh.update(f"{rel} {h.hexdigest()}\n".encode())
        print(f"# model_file: {h.hexdigest()}  {f.stat().st_size:>11}  {rel}")
print(f"# model_files_sha256: {allh.hexdigest()}")
PYEOF
    [ ! -f "$LOG" ] || sed 's/^/# install_log: /' "$LOG"
    echo "# pip_pins_sha256: $fhash"
    echo "# ---- pip list --format=freeze (sorted; installable with AI4R_MINERU_FROM_LOCK=1) ----"
    printf '%s\n' "$freeze"
  } > "$LOCK_FILE"
  say "wrote $LOCK_FILE (pip pins sha256 $fhash)"
}

step_check() {
  env_exists || die "env $PREFIX missing"
  "$PY" -c 'import importlib.metadata as m; print("mineru", m.version("mineru"))'
  mineru_cli version --json 2>/dev/null || mineru_cli --version || true
  "$PY" -c 'import torch; print("torch", torch.__version__, "cuda", torch.version.cuda, "available", torch.cuda.is_available(), "n", torch.cuda.device_count())' 2>/dev/null || echo "torch: not installed"
  kit hardware detect 2>/dev/null || true
  for tier in $MINERU_TIERS; do kit models verify --tier "$tier" || true; done
}

STEPS=("$@"); [ ${#STEPS[@]} -gt 0 ] || STEPS=(all)
T_ALL=$SECONDS
for s in "${STEPS[@]}"; do
  case "$s" in
    all) step_env; step_pip; step_models; step_telemetry_off; step_lock; step_check;;
    env) step_env;;
    pip) step_pip;;
    models) step_models;;
    telemetry-off) step_telemetry_off;;
    lock) step_lock;;
    check) step_check;;
    *) die "unknown step '$s' (all env pip models telemetry-off lock check)";;
  esac
done
logt "done	$((SECONDS - T_ALL)) s	steps=${STEPS[*]}	$SPEC"
say "done in $((SECONDS - T_ALL)) s (steps: ${STEPS[*]})"
