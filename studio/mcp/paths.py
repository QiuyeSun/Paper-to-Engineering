"""Data-root resolution and file provenance (sha256), read-only.

The data root holds the IES134 kit, the class baselines, the method library and the per-paper run records (in this
workspace the batch outputs ``batch_runs``; in the distributed bundle its ``data/`` directory).  Resolution order:
``--data-root`` / ``$P2E_DATA_ROOT`` -> ``<package>/data`` (installed bundle: the data ship as package data) ->
``<package>/../data`` (unzipped bundle run in place).  There is no default into a development checkout: the repository
launcher (studio/mcp/p2e_mcp.py) and the test setup set ``$P2E_DATA_ROOT`` for this workspace.  Paths returned to
clients are relative to the data root (``data:...``) or to the code root (``repo:...``); no absolute local path leaves
the server.
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

PKG = Path(__file__).resolve().parent
# code root for public paths: the repository in a checkout (studio/mcp), else the directory that holds the package
# (the unzipped bundle, or site-packages when installed)
IN_REPO = PKG.name == "mcp" and PKG.parent.name == "studio"
REPO = PKG.parents[1] if IN_REPO else PKG.parent
CODE_TAG = "repo:" + PKG.relative_to(REPO).as_posix()       # repo:studio/mcp | repo:p2e_mcp


def bundled(name: str) -> Path | None:
    """<package>/<name> (installed bundle) or <package>/../<name> (unzipped bundle), whichever is a directory; in a
    development checkout the workspace defaults of studio/mcp/_workspace.py (not shipped with the bundle)."""
    if IN_REPO:
        try:
            from . import _workspace as W
        except ImportError:                                    # pragma: no cover
            return None
        d = {"data": W.DATA_ROOT, "method_packages": W.METHOD_PACKAGES}.get(name)
        return d if d is not None and d.is_dir() else None
    for d in (PKG / name, PKG.parent / name):
        if d.is_dir():
            return d
    return None


def data_root() -> Path:
    env = os.environ.get("P2E_DATA_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    d = bundled("data")
    return (d or PKG / "data").resolve()


def method_packages_dir() -> Path:
    """$P2E_METHOD_PACKAGES, else the bundle's method_packages/ (next to or inside the package)."""
    env = os.environ.get("P2E_METHOD_PACKAGES")
    if env:
        return Path(env).expanduser().resolve()
    d = bundled("method_packages")
    return (d or PKG / "method_packages").resolve()


def kit_dir() -> Path:
    return data_root() / "kit" / "ies134"


def baselines_dir() -> Path:
    return data_root() / "kit_baselines_20261121"


def library_dir() -> Path:
    return data_root() / "solver" / "library"


def papers_dir() -> Path:
    return data_root() / "papers"


def public_path(p: Path) -> str:
    """'pkg:<path in the method packages>' / 'data:<relative path>' / 'repo:<relative path>' / '<name>' (never an
    absolute local path)."""
    p = Path(p).resolve()
    try:                                   # method packages first: in an installed bundle they sit inside the package
        return "pkg:" + p.relative_to(method_packages_dir()).as_posix()
    except ValueError:
        pass
    for tag, base in (("data", data_root()), ("repo", REPO)):
        try:
            return f"{tag}:{p.relative_to(base).as_posix()}"
        except ValueError:
            continue
    return p.name


@lru_cache(maxsize=4096)
def _sha256_cached(path: str, size: int, mtime_ns: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256(p: Path) -> str | None:
    p = Path(p)
    try:
        st = p.stat()
    except OSError:
        return None
    return _sha256_cached(str(p.resolve()), st.st_size, st.st_mtime_ns)


def source(p: Path, role: str) -> dict:
    """One provenance entry: public path, sha256 (None if the file is missing), role."""
    p = Path(p)
    return {"path": public_path(p), "sha256": sha256(p), "exists": p.is_file(), "role": role}


def tree_sha256(d: Path, pattern: str = "*.py") -> str | None:
    """sha256 over (relative name, file sha256) of every file matching pattern under d, sorted."""
    d = Path(d)
    if not d.is_dir():
        return None
    h = hashlib.sha256()
    for f in sorted(d.rglob(pattern)):
        if "__pycache__" in f.parts:
            continue
        h.update(f.relative_to(d).as_posix().encode())
        h.update((sha256(f) or "").encode())
    return h.hexdigest()


def read_json(p: Path):
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def read_jsonl(p: Path) -> list:
    out = []
    with open(p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out
