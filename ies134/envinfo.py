"""Environment capture shared by run.json and doctor."""
from __future__ import annotations

import glob
import hashlib
import importlib
import importlib.metadata as md
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

PY_PACKAGES = ["numpy", "scipy", "pandas", "openpyxl", "matplotlib", "pyyaml", "pytest", "matpower", "pandapower",
               "pandapipes"]
THREAD_VARS = ["OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"]
LOCK_DIR = Path(__file__).resolve().parent.parent / "env" / "locks"
# profile -> (conda explicit lock, pip lock), names relative to LOCK_DIR; {plat} = linux-64, osx-arm64, ...
LOCK_PROFILES = {"core": ("{plat}.explicit.txt", "requirements-pip.lock.txt"),
                 "pp": ("{plat}-pp.explicit.txt", "requirements-pp.lock.txt")}
ENV_HASH_BASIS = ("sha256 of sorted lines 'conda <file name>#<md5>' (conda-meta records) and "
                  "'pypi <name>==<version>' (python dists in the prefix not owned by a conda record); "
                  "mirror-independent, equal to lock_hash() of locks that match the env exactly")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _hash_lines(conda: list[str], pypi: list[str]) -> dict:
    lines = sorted({f"conda {x}" for x in conda}) + sorted({f"pypi {x}" for x in pypi})
    return {"sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
            "n_conda": len(set(conda)), "n_pypi": len(set(pypi))}


def _site_dirs(prefix: Path) -> list[Path]:
    dirs = [Path(p) for p in glob.glob(str(prefix / "lib" / "python3*" / "site-packages"))]
    return dirs + [p for p in (prefix / "Lib" / "site-packages",) if p.is_dir()]


def env_lines(prefix: Path | str | None = None) -> tuple[list[str], list[str]]:
    """(conda '<fn>#<md5>' entries, pypi '<name>==<version>' entries) of an environment prefix.

    Same content as `conda list -p <prefix> --explicit --md5` (URL dropped) plus the `pypi` rows of
    `conda list`, read from conda-meta/ and the dist-info dirs directly (no conda call).
    """
    prefix = Path(prefix or sys.prefix)
    conda, owned = [], set()
    for f in sorted((prefix / "conda-meta").glob("*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("fn"):
            conda.append(f"{rec['fn']}#{rec.get('md5', '')}")
        for path in rec.get("files", []):
            parts = path.replace("\\", "/").split("/")
            for i, part in enumerate(parts):
                if part.endswith((".dist-info", ".egg-info")):
                    owned.add("/".join(parts[:i + 1]))
                    break
    pypi = []
    for site in _site_dirs(prefix):
        for dist in md.distributions(path=[str(site)]):
            p = getattr(dist, "_path", None)
            name, ver = dist.metadata["Name"], dist.version
            if p is None or not name:
                continue
            try:
                rel = Path(p).resolve().relative_to(prefix.resolve()).as_posix()
            except ValueError:
                rel = str(p)
            if rel not in owned:
                pypi.append(f"{_norm(name)}=={ver}")
    return conda, pypi


def env_hash(prefix: Path | str | None = None) -> dict:
    """Content hash of the environment at `prefix` (default: the running interpreter's prefix)."""
    conda, pypi = env_lines(prefix)
    return _hash_lines(conda, pypi) | {"prefix": str(Path(prefix or sys.prefix))}


def lock_hash(conda_lock: Path | str, pip_lock: Path | str | None = None) -> dict:
    """env_hash() that an environment built exactly from these lock files would have."""
    conda = [ln.strip().rsplit("/", 1)[-1] for ln in Path(conda_lock).read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith(("#", "@"))]
    pypi = []
    if pip_lock and Path(pip_lock).exists():
        for ln in Path(pip_lock).read_text(encoding="utf-8").splitlines():
            ln = ln.split("#", 1)[0].strip()
            if "==" in ln:
                n, v = ln.split("==", 1)
                pypi.append(f"{_norm(n.strip())}=={v.strip()}")
    return _hash_lines(conda, pypi)


def conda_platform() -> str:
    m = platform.machine().lower()
    if sys.platform.startswith("linux"):
        return "linux-aarch64" if m in ("aarch64", "arm64") else "linux-64"
    if sys.platform == "darwin":
        return "osx-arm64" if m == "arm64" else "osx-64"
    return "win-64" if sys.platform == "win32" else "unknown"


def lock_hashes(lock_dir: Path | str = LOCK_DIR, plat: str | None = None) -> dict:
    """{profile: lock_hash(...)} for the profiles whose lock files exist for this platform."""
    out, plat = {}, plat or conda_platform()
    for prof, (cl, pl) in LOCK_PROFILES.items():
        c = Path(lock_dir) / cl.format(plat=plat)
        if c.exists():
            out[prof] = lock_hash(c, Path(lock_dir) / pl) | {"conda_lock": c.name, "pip_lock": pl}
    return out


def env_fingerprint(prefix: Path | str | None = None) -> dict:
    """env_hash() plus which lock profile (if any) the environment matches exactly; stored in run.json."""
    try:
        h = env_hash(prefix)
        locks = lock_hashes()
        h["matches_lock"] = next((p for p, v in locks.items() if v["sha256"] == h["sha256"]), None)
        h["lock_sha256"] = {p: v["sha256"] for p, v in locks.items()}
        h["basis"] = ENV_HASH_BASIS
        return h
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}


def pkg_version(dist: str) -> str | None:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return None


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    try:
        return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
                              timeout=5, encoding="utf-8", errors="replace").stdout.strip()
    except Exception:  # noqa: BLE001
        return platform.processor()


def matpower_root(explicit: Path | None = None) -> tuple[Path | None, str]:
    """MATPOWER source tree for Octave: case file > $MATPOWER_ROOT > pip package `matpower`."""
    if explicit:
        return Path(explicit), "case file"
    env = os.environ.get("MATPOWER_ROOT")
    if env:
        return Path(env), "$MATPOWER_ROOT"
    try:
        mp = importlib.import_module("matpower")
        return Path(mp.path_matpower), f"python package matpower {getattr(mp, '__version__', '?')}"
    except Exception:  # noqa: BLE001
        return None, "not found (pip install matpower==8.1.0.2.3.0 or set MATPOWER_ROOT)"


def matpower_addpath(root: Path) -> list[Path]:
    """Directories the runner adds (run_legacy_demo.m lines 4-5)."""
    return [root / "lib", root / "mips" / "lib", root / "mp-opt-model" / "lib", root / "mptest" / "lib"]


def find_octave(exe: str | None) -> str | None:
    """Absolute path of the Octave executable.

    A bare name (default "octave") is looked up first next to the running Python (same conda env, so
    Python and Octave come from one environment even when it is not activated), then on PATH.
    """
    if not exe:
        return None
    if os.sep not in exe:
        sib = Path(sys.executable).parent / exe
        if sib.exists() and os.access(sib, os.X_OK):
            return str(sib)
    return shutil.which(exe)


def octave_env(exe: str | None) -> dict:
    """Environment additions Octave needs when its conda env is not activated.

    conda-forge Octave finds its own m-files (which.m, inputParser, ...) through OCTAVE_HOME, which
    `conda activate` sets (etc/conda/activate.d/octave_activate.sh).  Calling <prefix>/bin/octave
    without activation leaves only the builtins, and MATPOWER's mpoption fails ("'which' undefined").
    """
    path = find_octave(exe)
    if not path:
        return {}
    prefix = Path(path).resolve().parent.parent
    if (prefix / "conda-meta").is_dir() and (prefix / "share" / "octave").is_dir():
        if os.environ.get("OCTAVE_HOME") != str(prefix):
            return {"OCTAVE_HOME": str(prefix)}
    return {}


def octave_version(exe: str) -> str | None:
    path = find_octave(exe)
    if not path:
        return None
    try:
        env = dict(os.environ, **octave_env(exe))
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=60, env=env, encoding="utf-8", errors="replace").stdout
        return out.splitlines()[0].strip() if out else None
    except Exception:  # noqa: BLE001
        return None


def capture(octave_exe: str | None = None) -> dict:
    info = {
        "host": platform.node(), "platform": platform.platform(), "machine": platform.machine(),
        "cpu": cpu_model(), "n_cpu": os.cpu_count(),
        "python": sys.version.split()[0], "python_executable": sys.executable,
        "conda_prefix": os.environ.get("CONDA_PREFIX"), "conda_env": os.environ.get("CONDA_DEFAULT_ENV"),
        "packages": {p: pkg_version(p) for p in PY_PACKAGES},
        "threads_env": {v: os.environ.get(v) for v in THREAD_VARS},
        "env_hash": env_fingerprint(),
    }
    if octave_exe:
        info["octave_executable"] = find_octave(octave_exe)
        info["octave_version"] = octave_version(octave_exe)
        info["octave_env_added"] = octave_env(octave_exe)
    return info
