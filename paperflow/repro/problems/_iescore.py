"""Import iescore for the parent-side problems (read-only use; iescore is never edited).

An importable iescore wins (installed, or put on sys.path by the job driver's --trusted-root); otherwise
<repo>/iescore is added to sys.path, as iesresults/_paths.py does for checkouts without pip installs.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def ensure_iescore():
    try:
        mod = importlib.import_module("iescore")
        if getattr(mod, "__file__", None):
            return mod
    except ImportError:
        pass
    cand = REPO / "iescore"
    if not (cand / "iescore" / "__init__.py").is_file():
        raise ImportError("iescore not found (install ./iescore or run from the repository); the parent-side "
                          "problems heat_iescore/1 and carrier_solve need it")
    for k in [k for k in sys.modules if k == "iescore" or k.startswith("iescore.")]:
        del sys.modules[k]                            # a namespace stub of the bare directory, if any
    if str(cand) not in sys.path:
        sys.path.insert(0, str(cand))
    return importlib.import_module("iescore")
