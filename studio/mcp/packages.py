"""Registry of executable algorithm objects: per-paper method packages (method_packages_20261124/<key>/method.json)
and class-baseline packages (data root kit_baselines_20261121/baselines/<id>/).  Read-only."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import execution as X


def packages_root() -> Path:
    return X.method_packages_dir()


@lru_cache(maxsize=64)
def _load(path: str, mtime_ns: int) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def method_package(key: str) -> dict | None:
    """method.json of a registered method package, or None."""
    if not key or not str(key).replace("_", "").isalnum():
        return None
    p = packages_root() / key / "method.json"
    try:
        st = p.stat()
    except OSError:
        return None
    return _load(str(p), st.st_mtime_ns)


def method_package_dir(key: str) -> Path:
    return packages_root() / key


def list_method_packages() -> list:
    root = packages_root()
    if not root.is_dir():
        return []
    return sorted(p.parent.name for p in root.glob("*/method.json"))


def package_brief(key: str) -> dict | None:
    m = method_package(key)
    if not m:
        return None
    return {"method_key": key, "supported_conditions": (m.get("execution") or {}).get("supported_conditions"),
            "carriers_by_paper_method": (m.get("entry_point") or {}).get("carriers_by_paper_method"),
            "executed_kind": (m.get("source") or {}).get("executed_kind")}
