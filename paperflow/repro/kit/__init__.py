"""The trusted kit staged next to candidate code (work/kit/ in the agent sandbox, the pristine copy in eval/).

    stage_kit(dest, *, read_validate=True, extra_packages=None, extra_files=None) -> {relpath: sha256}
    kit_sha256(dest) -> sha256 of dest/SHA256SUMS (the kit pin a verdict records)

Staged layout (all files read-only for the candidate):
    driver.py blocker.py rules.py static_scan.py dev_check.py cardcheck.py   the kit scripts (this directory)
    ai4r_method_api/   copy of paperflow/repro/api       (candidate code imports `ai4r_method_api`)
    ai4r_schema/       copy of paperflow/repro/schema    (validator, vocab, *.v1.schema.json, units_s9.json)
    pf_read_validate.py + units.v1.json                  copy of paperflow/read/validate.py (quote normaliser for
                                                         cardcheck; read_validate=False leaves it out)
    <name>/            extra_packages {name: source dir}, e.g. {'ai4r_problems': paperflow/repro/problems/ports_np}
    <relpath>          extra_files {kit relpath: source file or bytes}: the evaluator's trusted root for dev_check (D2;
                       runner/trusted_kit.kit_files: trusted_root/ holding paperflow/repro/{api,problems} and the
                       iescore modules in the import closure of problems.carriers at their repository paths;
                       kit/dev_check.py passes it to the driver as --trusted-root)
    SHA256SUMS         '<sha256>  <relpath>' lines, sorted (every staged file)
Nothing here imports the rest of paperflow; the staged scripts run with `python -I kit/<script>.py`.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Mapping, Optional

HERE = Path(__file__).resolve().parent
REPRO = HERE.parent
KIT_SCRIPTS = ("driver.py", "blocker.py", "rules.py", "static_scan.py", "dev_check.py", "cardcheck.py")
SCHEMA_FILES = ("__init__.py", "validator.py", "vocab.py")
UNITS_S9 = "units_s9.json"          # S9's unit extension (REL-4: the staged validate_fills needs it, as the parent does)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _copy(src: Path, dst: Path, manifest: dict, root: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    manifest[dst.relative_to(root).as_posix()] = _sha(dst)


def _copy_package(src_dir: Path, dst_dir: Path, manifest: dict, root: Path, patterns=("*.py",)) -> None:
    for pat in patterns:
        for f in sorted(src_dir.glob(pat)):
            if f.is_file() and not f.is_symlink() and "__pycache__" not in f.parts:
                _copy(f, dst_dir / f.name, manifest, root)


def _safe_rel(rel: str) -> str:
    r = str(rel).replace("\\", "/")
    parts = r.split("/")
    if not r or r.startswith("/") or ":" in parts[0] or any(x in ("", ".", "..") for x in parts):
        raise ValueError(f"kit path {rel!r} is not a plain relative path")
    return r


def stage_kit(dest, *, read_validate: bool = True, extra_packages: Optional[Mapping] = None,
              extra_files: Optional[Mapping] = None) -> dict:
    """Copy the kit into `dest` (created; must be empty or absent).  Returns {relpath: sha256}."""
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    manifest: dict = {}
    for name in KIT_SCRIPTS:
        _copy(HERE / name, dest / name, manifest, dest)
    _copy_package(REPRO / "api", dest / "ai4r_method_api", manifest, dest)
    for name in SCHEMA_FILES:
        _copy(REPRO / "schema" / name, dest / "ai4r_schema" / name, manifest, dest)
    _copy_package(REPRO / "schema", dest / "ai4r_schema", manifest, dest, patterns=("*.schema.json", UNITS_S9))
    if read_validate:
        rd = REPRO.parent / "read"
        _copy(rd / "validate.py", dest / "pf_read_validate.py", manifest, dest)
        _copy(rd / "schema" / "units.v1.json", dest / "units.v1.json", manifest, dest)
    for name, src in sorted((extra_packages or {}).items()):
        src = Path(src)
        if not src.is_dir():
            raise FileNotFoundError(f"extra package {name}: {src} is not a directory")
        _copy_package(src, dest / name, manifest, dest, patterns=("*.py", "*.json"))
    for rel, src in sorted((extra_files or {}).items()):
        r = _safe_rel(rel)
        if r in manifest or r == "SHA256SUMS":
            raise ValueError(f"extra file {r} collides with a kit file")
        if isinstance(src, (bytes, bytearray)):          # generated content (e.g. the trusted root's iescore.system stub)
            dst = dest / r
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(bytes(src))
            manifest[r] = _sha(dst)
            continue
        src = Path(src)
        if not src.is_file() or src.is_symlink():
            raise FileNotFoundError(f"extra file {r}: {src} is not a regular file")
        _copy(src, dest / r, manifest, dest)
    lines = "".join(f"{h}  {p}\n" for p, h in sorted(manifest.items()))
    (dest / "SHA256SUMS").write_bytes(lines.encode("utf-8"))   # bytes: kit_sha256 is the same on every platform
    return dict(sorted(manifest.items()))


def kit_sha256(dest) -> str:
    return _sha(Path(dest) / "SHA256SUMS")


def verify_kit(dest) -> list:
    """Paths that differ from SHA256SUMS: changed or missing files, and files not listed (bytecode caches are
    ignored); [] = intact."""
    dest = Path(dest)
    bad, listed = [], set()
    for line in (dest / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        h, _, rel = line.partition("  ")
        listed.add(rel)
        p = dest / rel
        if not p.is_file() or _sha(p) != h:
            bad.append(rel)
    for p in sorted(dest.rglob("*")):
        rel = p.relative_to(dest).as_posix()
        if p.is_dir() or "__pycache__" in p.parts or rel == "SHA256SUMS":
            continue
        if rel not in listed:
            bad.append(rel)
    return bad
