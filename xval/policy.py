"""Registered S6 policy files and the reference checker, as the xval harness sees them.

The tolerance semantics, the gate registration (rule R13) and the policy cross-rules are those of
cases/s6/s6_policy.py, loaded from the repository by path (helper()); nothing here re-implements them. This module
adds only what the harness needs around them: the set of registered policy files with their sidecar pins (rules R1,
R11), the newest version, and a digest of a gate's registration so that a record can say which registration it ran
under and the manifest can apply R13 (an unchanged gate keeps its execution history across versions).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HELPER_FILE = REPO / "cases" / "s6" / "s6_policy.py"
POLICY_DIR = REPO / "cases" / "s6"

_HELPER = None


def helper():
    """cases/s6/s6_policy.py as a module (loaded once, by path, under a private name)."""
    global _HELPER
    if _HELPER is None:
        spec = importlib.util.spec_from_file_location("xval_s6_policy", HELPER_FILE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _HELPER = mod
    return _HELPER


def canonical_json(obj) -> bytes:
    """Canonical JSON bytes (sorted keys, no whitespace, UTF-8) used for every digest of the harness."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def registration_digest(policy: dict, gate_id: str) -> str:
    """sha256 of the canonical JSON of s6_policy.gate_registration(policy, gate_id): equal in two versions exactly when
    the gate is carried unchanged (rule R13; the same comparison as s6_policy.check_supersession)."""
    return sha256_bytes(canonical_json(helper().gate_registration(policy, gate_id)))


def rel_to(path: Path, root: Path) -> str:
    """POSIX path relative to root when inside it, else the absolute path."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(Path(path).resolve())


class PolicyError(RuntimeError):
    """The policy in force cannot be trusted (sidecar mismatch, unknown gate, superseded file): nothing was run."""


class PolicyFile:
    """One registered policy file: path, parsed document, LF sha256 and the sidecar pin."""

    def __init__(self, path: Path, repo: Path):
        s6 = helper()
        self.path = Path(path)
        self.rel = rel_to(self.path, repo)
        self.doc = s6.load_policy(self.path)
        self.sha256 = s6.policy_sha256(self.path)
        self.version = str(self.doc.get("policy_version"))
        side = self.path.with_name(self.path.name + ".sha256")
        self.sidecar_sha256 = side.read_text(encoding="utf-8").split()[0] if side.exists() else None
        self.sidecar_ok = self.sidecar_sha256 == self.sha256
        self._digests = {}
        self._index = None

    @property
    def index(self) -> dict:
        if self._index is None:
            self._index = helper().gate_index(self.doc)
        return self._index

    def digest(self, gate_id: str) -> str:
        if gate_id not in self._digests:
            self._digests[gate_id] = registration_digest(self.doc, gate_id)
        return self._digests[gate_id]

    def cite(self) -> dict:
        """The policy citation every record carries (rule R1)."""
        return {"file": self.rel, "sha256": self.sha256, "policy_version": self.version,
                "status": self.doc.get("status"), "sidecar_ok": self.sidecar_ok}

    def text_line(self, fragment: str):
        """1-based line number of the first line of this file containing fragment (None when absent)."""
        for i, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if fragment in line:
                return i
        return None


class PolicySet:
    """Every registered policy file policy_v<N>.yaml of a directory, oldest first (s6_policy.policy_files)."""

    def __init__(self, policy_dir: Path = POLICY_DIR, repo: Path = REPO):
        self.dir = Path(policy_dir)
        self.repo = Path(repo)
        self.files = [PolicyFile(p, self.repo) for p in helper().policy_files(self.dir)]
        if not self.files:
            raise PolicyError(f"no registered policy file policy_v<N>.yaml in {self.dir}")

    @property
    def current(self) -> PolicyFile:
        return self.files[-1]

    def by_sha(self, sha: str):
        return next((f for f in self.files if f.sha256 == sha), None)

    def by_version(self, version: str):
        return next((f for f in self.files if f.version == str(version)), None)

    def by_major(self, major: int):
        return next((f for f in self.files if f.version.split(".")[0] == str(major)), None)


GATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
AREA_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
