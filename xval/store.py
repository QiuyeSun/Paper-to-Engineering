"""The execution log on disk (rules R5, R13; signoff item SO-7).

    <results>/executions_<area>.jsonl          append-only shard per area: one line per execution
    <results>/records/<gate_id>/<id>.json      one record per execution, created exclusively, never overwritten
    <results>/records/<gate_id>/<id>.diff      `git diff HEAD --binary` of the tree that ran (when not empty)
    <results>/records/<gate_id>/<id>.<name>    other side files of the execution (pytest output, work logs, ...);
                                               <name> never ends in '.json' (side_suffix), so a record is
                                               recognised by its file name alone (is_record_name, xval 1.3.1)
    <results>/fixes.jsonl, records/_fixes/     recorded engine or harness fixes (rule R3)
    <results>/checks.jsonl, records/_checks/   sign-off check runs (SO-6)
    <results>/manifest.json                    derived (python -m xval manifest); the only file that is rewritten

    <results>/private/...                      the same layout for the executions of a private case (PRIVATE_CASES):
                                               private/executions_<area>.jsonl, private/records/<gate_id>/<id>.json and
                                               their side files, private/manifest_private.json (the manifest's private
                                               supplement); a removable RELEASE_LICENSING item (decision D6)

A shard line carries the record's path (relative to its own tree's root) and the sha256 of its bytes, so the manifest
detects a record that was changed, removed or never logged. Appends take an exclusive flock on the shard; records and
side files are opened with O_EXCL, so an existing file is never replaced.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
from pathlib import Path

from .policy import AREA_RE, GATE_ID_RE, REPO

DEFAULT_RESULTS = REPO / "xval" / "results" / "s6"
PRIVATE_DIR = "private"
# cases whose execution records stay out of the public tree (decision D6): the D1 case, whose data and results are
# the unlicensed Honglin Wu & Yujia Huang program's (RELEASE_LICENSING item s6-reference-honglin-d1, decision remove);
# signoff item SO-4: "private record; the public tree carries only its hash"
PRIVATE_CASES = ("honglin_d1/heat",)

# Execution ids (xval 1.3.1). A record is records/<gate>/<id>.json and each of its side files
# records/<gate>/<id>.<suffix>, so only a file named <id>.json with <id> an execution id is a record (a work log copied
# as a side file once ended in '.json' and was read as a record, S6a-2c verifier defect):
#   generated  Harness.new_id: 'YYYYmmddTHHMMSS' 'Z-' <host alias, [a-z0-9] up to 12 characters, or 'host'> '-' <8 hex>
#              (gate executions, fixes, checks)
#   named      an id a logger passes for a historical or imported execution (Harness.log_partial / log_imported:
#              'v1disclosed-IES134-LEG-TIGHT-round4', 'import-ci40392195847-ubuntu-D1-NEG', 'import-verify-elec-...'):
#              a letter or digit, then letters, digits, '_' and '-'; never a '.'
GENERATED_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[a-z0-9]{1,12}-[0-9a-f]{8}$")
NAMED_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SIDE_DIRS = ("_fixes", "_checks")


def is_execution_id(eid) -> bool:
    """An id the harness writes records under: generated (Harness.new_id) or named (no '.'; see NAMED_ID_RE)."""
    return isinstance(eid, str) and bool(GENERATED_ID_RE.match(eid) or NAMED_ID_RE.match(eid))


def is_record_name(name: str) -> bool:
    """A record's file name: <execution id>.json. A side file <id>.<suffix> never is one (its stem holds a '.')."""
    return name.endswith(".json") and is_execution_id(name[:-len(".json")])


def side_suffix(suffix: str) -> str:
    """The suffix a side file is written under: '.txt' is appended when it would end in '.json' (or be 'json'), so
    that <id>.<suffix> is never mistaken for a record by name or by extension."""
    s = str(suffix)
    return s + ".txt" if s.lower() == "json" or s.lower().endswith(".json") else s


def same_import(a: bytes, b: bytes) -> bool:
    """Two renderings of one imported record (xval.disclosed, xval.imported) are the same import when they are equal
    with the harness version masked (records.harness.xval_version, import.imported_by) and a missing 'private' flag read
    as False (records written before xval 1.2.0 carry none): a later harness version recognises an earlier identical
    import instead of refusing it."""
    def norm(data):
        d = json.loads(data.decode("utf-8"))
        (d.get("harness") or {}).pop("xval_version", None)
        (d.get("import") or {}).pop("imported_by", None)
        if not d.get("private"):
            d.pop("private", None)
        return d
    try:
        return a == b or norm(a) == norm(b)
    except (ValueError, UnicodeDecodeError):
        return False


class RecordExists(FileExistsError):
    """A record or side file with this execution id exists: records are never overwritten."""


def _clean(obj):
    """JSON-safe copy: numpy scalars and arrays to Python, sets to sorted lists, non-finite floats to strings."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        np = None
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        items = [_clean(v) for v in obj]
        try:
            return sorted(items)
        except TypeError:
            return sorted(items, key=repr)
    if np is not None:
        if isinstance(obj, np.ndarray):
            return [_clean(v) for v in obj.tolist()]
        if isinstance(obj, np.bool_):
            return bool(obj)
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            obj = float(obj)
    if isinstance(obj, float) and not math.isfinite(obj):
        return "NaN" if math.isnan(obj) else ("Infinity" if obj > 0 else "-Infinity")
    if isinstance(obj, Path):
        return str(obj)
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    return repr(obj)


def dumps(obj) -> bytes:
    return (json.dumps(_clean(obj), indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


class Store:
    def __init__(self, root: Path = DEFAULT_RESULTS):
        self.root = Path(root)

    # ------------------------------------------------------------------ paths
    def shard(self, area: str) -> Path:
        if not AREA_RE.match(area or ""):
            raise ValueError(f"area {area!r}: lower-case letters, digits and '_' only")
        return self.root / f"executions_{area}.jsonl"

    def record_dir(self, gate_id: str) -> Path:
        if not (GATE_ID_RE.match(gate_id) or gate_id in ("_fixes", "_checks")):
            raise ValueError(f"gate id {gate_id!r} is not a valid path component")
        return self.root / "records" / gate_id

    def record_path(self, gate_id: str, eid: str) -> Path:
        return self.record_dir(gate_id) / f"{eid}.json"

    def rel(self, path: Path) -> str:
        return Path(path).relative_to(self.root).as_posix()

    # ------------------------------------------------------------------ writing
    def _create(self, path: Path, data: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        except FileExistsError as e:
            raise RecordExists(f"{path} exists; records are never overwritten") from e
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return path

    def write_record(self, gate_id: str, eid: str, record: dict) -> tuple:
        """(path, sha256 of the bytes written)."""
        data = dumps(record)
        path = self._create(self.record_path(gate_id, eid), data)
        return path, hashlib.sha256(data).hexdigest()

    def write_side(self, gate_id: str, eid: str, suffix: str, data: bytes) -> Path:
        """Write side file <eid>.<suffix>; a suffix ending in '.json' is refused (callers pass side_suffix(...))."""
        if not suffix or side_suffix(suffix) != suffix:
            raise ValueError(f"side-file suffix {suffix!r}: empty or ending in '.json' (use xval.store.side_suffix)")
        return self._create(self.record_dir(gate_id) / f"{eid}.{suffix}", data)

    def append_line(self, path: Path, line: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(_clean(line), ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        with open(path, "ab") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    # ------------------------------------------------------------------ reading
    def shard_files(self) -> list:
        return sorted(self.root.glob("executions_*.jsonl"))

    @staticmethod
    def read_lines(path: Path) -> list:
        out = []
        if not path.exists():
            return out
        for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if raw.strip():
                try:
                    out.append(json.loads(raw))
                except ValueError:
                    out.append({"_unparsable": True, "_file": path.name, "_line": n})
        return out

    def record_files(self, sub: str | None = None) -> list:
        """The records of the gate executions (sub None: records/<gate>/<id>.json, _fixes and _checks excluded) or of
        one records/ subdirectory (sub '_fixes', '_checks' or a gate id): files named <execution id>.json only
        (is_record_name), never a side file."""
        base = self.root / "records"
        if not base.exists():
            return []
        if sub is not None:
            d = base / sub
            return sorted(p for p in d.glob("*.json") if p.is_file() and is_record_name(p.name)) if d.is_dir() else []
        return sorted(p for p in base.glob("*/*.json")
                      if p.parent.name not in SIDE_DIRS and p.is_file() and is_record_name(p.name))

    def files_without_record(self) -> list:
        """Files under records/ that are neither a record nor a side file <id>.<suffix> of a record <id>.json in the
        same directory (paths relative to the tree's root; hidden files such as .DS_Store are ignored): nothing in
        the log is left unaccounted for when record_files lists records by name only."""
        base = self.root / "records"
        if not base.exists():
            return []
        out = []
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.name.startswith("."):
                continue
            if p.parent.parent != base:
                out.append(self.rel(p))                       # outside records/<dir>/
                continue
            if is_record_name(p.name):
                continue
            eid = p.name.split(".", 1)[0]
            if not (is_execution_id(eid) and "." in p.name and (p.parent / f"{eid}.json").is_file()):
                out.append(self.rel(p))
        return out

    @staticmethod
    def load(path: Path) -> tuple:
        data = Path(path).read_bytes()
        return json.loads(data.decode("utf-8")), hashlib.sha256(data).hexdigest()
