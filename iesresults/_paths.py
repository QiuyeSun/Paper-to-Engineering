"""Make the repository's sibling packages importable when iesresults runs from a checkout without pip installs
(``python -m iesresults`` from the repository root, or with $AI4R_REPO): iescore/ (package iescore) and postprocess/
(package ies134post).  An installed copy always wins (it is imported first)."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _repo_roots():
    roots = []
    env = os.environ.get("AI4R_REPO")
    if env:
        roots.append(Path(env))
    roots.append(REPO)
    return roots


def ensure(module: str, subdir: str):
    """Import ``module``; if missing, retry with <repo>/<subdir> on sys.path.  Raises ImportError with a hint."""
    try:
        mod = importlib.import_module(module)
        if getattr(mod, "__file__", None):          # a regular package (not the bare directory as a namespace)
            return mod
    except ImportError:
        pass
    for root in _repo_roots():
        cand = root / subdir
        if (cand / module.split(".")[0] / "__init__.py").is_file():
            top = module.split(".")[0]
            for k in [k for k in sys.modules if k == top or k.startswith(top + ".")]:
                del sys.modules[k]                  # a namespace stub of the bare directory, if any
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return importlib.import_module(module)
    raise ImportError(f"{module} not found (pip install ./{subdir}, or run from the repository root / set $AI4R_REPO)")


def ensure_iescore():
    return ensure("iescore", "iescore")


def ensure_postprocess():
    return ensure("ies134post", "postprocess")
