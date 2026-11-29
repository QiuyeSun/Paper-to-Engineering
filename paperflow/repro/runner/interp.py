"""One interpreter per host for every S9 role (decision D1, interface I5).

    pinned() -> str                 $AI4R_REPRO_PYTHON, else sys.executable
    describe(executable) -> dict    {executable, version, numpy, scipy, platform} of `executable -I` (cached)
    current() -> dict               the same fields for this process (what the trusted parent itself imports)
    same_build(a, b) -> bool        version, numpy, scipy and platform equal

The agent session's python (the `python` / `python3` it finds first on PATH), dev_check and the staged validators,
the evaluator's driver children and the trusted evaluator parent all use pinned().  Replays of trusted carrier
solves and trusted problems are bitwise only when the parent and the children share one build, so every probe,
session and evaluation records describe(pinned()) and the CLI compares the parent's build with the child's.
describe() runs the interpreter in isolated mode with no user site (as the driver children run), so it reports the
numpy and scipy of the interpreter's own prefix.
"""
from __future__ import annotations

import json
import os
import platform as _platform
import subprocess
import sys
from typing import Mapping, Optional

PYTHON_ENV = "AI4R_REPRO_PYTHON"
FIELDS = ("executable", "version", "numpy", "scipy", "platform")
BUILD_FIELDS = ("version", "numpy", "scipy", "platform")
_SCRIPT = ("import json, platform, sys\n"
           "out = {'version': platform.python_version(), 'platform': platform.platform()}\n"
           "for m in ('numpy', 'scipy'):\n"
           "    try:\n"
           "        out[m] = __import__(m).__version__\n"
           "    except Exception:\n"
           "        out[m] = None\n"
           "print(json.dumps(out))\n")
_CACHE: dict = {}


def pinned() -> str:
    """The interpreter of every S9 role on this host: $AI4R_REPRO_PYTHON, else this interpreter."""
    return os.environ.get(PYTHON_ENV) or sys.executable


def _child_env() -> dict:
    env = {"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def describe(executable=None, *, refresh: bool = False) -> dict:
    """{executable, version, numpy, scipy, platform} reported by `executable -I` (no user site); `error` is added
    when the interpreter cannot be run (the version fields are then None)."""
    exe = str(executable or pinned())
    if refresh or exe not in _CACHE:
        rec = {"executable": exe, "version": None, "numpy": None, "scipy": None, "platform": None}
        try:
            p = subprocess.run([exe, "-I", "-B", "-c", _SCRIPT], capture_output=True, text=True, timeout=120,
                               env=_child_env())
            if p.returncode != 0:
                raise RuntimeError(f"exit {p.returncode}: {p.stderr.strip()[-300:]}")
            got = json.loads(p.stdout.strip().splitlines()[-1])
            rec.update({k: got.get(k) for k in BUILD_FIELDS})
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError, RuntimeError) as e:
            rec["error"] = f"{type(e).__name__}: {e}"[:300]
        _CACHE[exe] = rec
    return dict(_CACHE[exe])


def current() -> dict:
    """The build of this process (the trusted parent): its own numpy and scipy as imported here."""
    out = {"executable": sys.executable, "version": _platform.python_version(), "numpy": None, "scipy": None,
           "platform": _platform.platform()}
    for m in ("numpy", "scipy"):
        try:
            out[m] = __import__(m).__version__
        except Exception:                               # noqa: BLE001 - recorded as None
            out[m] = None
    return out


def build_of(d: Mapping) -> tuple:
    return tuple(d.get(k) for k in BUILD_FIELDS)


def same_build(a: Mapping, b: Mapping) -> bool:
    """True when two descriptions name one build (Python version, numpy, scipy and platform all equal and known)."""
    ba, bb = build_of(a), build_of(b)
    return None not in ba and ba == bb


def differences(a: Mapping, b: Mapping) -> list:
    """['numpy 2.0.2 != 2.4.4', ...] between two descriptions (build fields only)."""
    return [f"{k} {a.get(k)} != {b.get(k)}" for k in BUILD_FIELDS if a.get(k) != b.get(k)]


def evaluator_child(explicit: Optional[str] = None) -> str:
    """The evaluator's candidate interpreter: an explicit path, else eval.isolate.candidate_python() when the evaluator
    is importable, else pinned() (D1: the same interpreter)."""
    if explicit:
        return str(explicit)
    try:
        from ..eval import isolate as ISO
        return ISO.candidate_python(None)
    except Exception:                                   # noqa: BLE001 - the runner works without the evaluator
        return pinned()


__all__ = ["PYTHON_ENV", "FIELDS", "pinned", "describe", "current", "same_build", "differences", "build_of",
           "evaluator_child"]
