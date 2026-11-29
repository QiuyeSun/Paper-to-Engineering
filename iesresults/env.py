"""The run environment recorded with a package (package.json run.environment and meta.csv run.environment), so that
wall times read from packages can be interpreted: platform, Python, numpy / scipy, the BLAS thread variables, the
worker count and the code version (git commit of the repository when available).  The host name only on request.

The environment is NOT part of the run key (run_id): the same request gives the same run_id on every machine.
Standard library only (numpy / scipy versions are read only when an engine has already imported them).
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

BLAS_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
             "NUMEXPR_NUM_THREADS")
REPO = Path(__file__).resolve().parents[1]


def _version(mod: str):
    """Version of an already imported module (never imports it: the writer stays standard-library only)."""
    m = sys.modules.get(mod)
    return getattr(m, "__version__", None) if m is not None else None


def git_commit(repo: Path = REPO) -> dict | None:
    """{'commit', 'dirty'} of the repository holding this iesresults, or None (no git, not a checkout)."""
    if not (repo / ".git").exists():
        return None
    try:
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=30)
        return {"commit": head.stdout.strip(), "dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None}
    except (OSError, subprocess.SubprocessError):
        return None


def environment_record(workers=None, host: bool = False, extra: dict | None = None) -> dict:
    env = {"platform": platform.platform(), "machine": platform.machine(), "python": platform.python_version(),
           "implementation": platform.python_implementation(), "cpu_count": os.cpu_count(),
           "numpy": _version("numpy"), "scipy": _version("scipy"),
           "blas_threads": {v: os.environ.get(v) for v in BLAS_VARS},
           "workers": workers, "code": git_commit()}
    if host:
        env["host"] = platform.node()
    if extra:
        env.update(extra)
    return env
