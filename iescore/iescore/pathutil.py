"""Repository detection, and paths written into exported files (never absolute local paths).

``repo_root()`` is the AI4R-IES134 checkout iescore belongs to: the one that contains this very file
(<repo>/iescore/iescore, i.e. run from the repository or installed with ``pip install -e ./iescore``), else the
checkout named by ``$AI4R_REPO`` (for a copy installed with ``pip install ./iescore``, a wheel or site-packages).
A candidate counts only if it carries the repository markers (iescore/pyproject.toml naming the iescore project,
cases/gates_v1.yaml); nothing is guessed from the location of an installed package, so an unrelated ``cases/``
directory next to site-packages is never read or executed.  None = no repository (gates then come from
$AI4R_GATES_FILE or the embedded mirror; the shared gate engine is not used).

``public_path(p)`` returns the path relative to the repository root when ``p`` lies inside the repository
(e.g. 'legacy/demo_mef'), else '<external>/<file name>'.  Results and exported cases use it for every path they
record; the absolute path stays in memory only (case.meta keys that start with '_' are never exported).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

REPO_ENV = "AI4R_REPO"
_PKG_DIR = Path(__file__).resolve().parent             # <repo>/iescore/iescore, or site-packages/iescore


def is_repo_root(root) -> bool:
    """True if ``root`` is an AI4R-IES134 checkout (iescore/pyproject.toml of project iescore + cases/gates_v1.yaml)."""
    try:
        root = Path(root)
        pp = root / "iescore" / "pyproject.toml"
        return (pp.is_file() and (root / "cases" / "gates_v1.yaml").is_file()
                and 'name = "iescore"' in pp.read_text(encoding="utf-8", errors="replace"))
    except (OSError, TypeError, ValueError):
        return False


@lru_cache(maxsize=8)
def _find_repo_root(env: str) -> Optional[Path]:
    own = _PKG_DIR.parent.parent
    if _PKG_DIR == (own / "iescore" / "iescore").resolve() and is_repo_root(own):
        return own
    if env:
        cand = Path(env).expanduser().resolve()
        if is_repo_root(cand):
            return cand
    return None


def repo_root() -> Optional[Path]:
    """The AI4R-IES134 checkout of this iescore (see the module docstring); None for an installed copy without
    $AI4R_REPO. Cached per value of $AI4R_REPO (public_path calls it for every exported path)."""
    return _find_repo_root((os.environ.get(REPO_ENV) or "").strip())


def repo_path(*parts) -> Optional[Path]:
    """<repository root>/parts, or None without a repository."""
    root = repo_root()
    return root.joinpath(*parts) if root is not None else None


def public_path(p) -> Optional[str]:
    if p is None:
        return None
    try:
        q = Path(p).expanduser().resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return "<external>"
    root = repo_root()
    if root is not None:
        try:
            return q.relative_to(root).as_posix()
        except ValueError:
            pass
    return f"<external>/{q.name}" if q.name else "<external>"
