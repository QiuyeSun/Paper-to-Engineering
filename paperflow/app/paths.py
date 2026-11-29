"""Root layout, settings and secrets of the interface (standard library only).

Root (ai4r-ui --root DIR; never inside the repository):
    settings.json        non-secret settings (agent backend, model, compute interpreter, data locations)
    queue/               requests written by the interface; the worker moves each one to queue/done/
    jobs/<id>/job.json   job records (the worker is their only writer); jobs/<id>/logs, jobs/<id>/out
    uploads/<id>/        uploaded papers (the interface writes them, with meta.json)
    runs/                the reproduction runs (python -m paperflow.repro --root DIR/runs)
    read_runs/           extraction sandboxes (paperflow.read)
    decisions/           science-question decisions (jsonl, written by the worker)
    worker.json          the worker's heartbeat
Secrets (API keys) live only in the environment or in a local file outside the repository and outside the root:
$AI4R_UI_SECRETS, default ~/.config/ai4r/ui_secrets.json (mode 0600).  They are passed to agent sessions only.
"""
from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import sys
import tempfile
import time
from pathlib import Path
from typing import Mapping, Optional

HERE = Path(__file__).resolve().parent
SETTINGS_SCHEMA = "ai4r-ui-settings/1"
KEY_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
BACKENDS = ("mock", "codex", "claude", "opencode")
DEFAULT_SETTINGS = {
    "schema": SETTINGS_SCHEMA,
    "backend": "mock",            # mock replays registered fixtures (no model call, no cost); see plans.MOCK_NOTE
    "provider": "openai",
    "model": "auto",
    "effort": "low",
    "compute_python": "",         # interpreter of the pipeline commands and their children; empty = the worker's
    "sealed_dir": "",             # $AI4R_S9_SEALED for evaluate/reveal/transfer (passed through, never read here)
    "demo_dir": "",               # $IES134_DEMO_DIR when legacy/demo_mef is not in the checkout
    "literature_dir": "",         # a literature pack (papers/<id>/mineru4 or mineru); empty = <repo>/../literature_pack
    "mineru_cmd": "",             # a MinerU executable for PDF uploads; empty = `mineru` on PATH, else none
    "readonly_runs": [],          # directories of finished run directories shown read-only on the results page
    "reviewer": "",
    "session_timeout_s": 1800,
}


class RootError(ValueError):
    pass


def now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{_secrets.token_hex(3)}"


def atomic_write(p: Path, data: bytes) -> None:
    """Write via a temporary file in the same directory and os.replace (readers never see half a file)."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + p.name + ".", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(p: Path, doc) -> None:
    atomic_write(p, (json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=False, default=str) + "\n").encode("utf-8"))


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------------------------------------ repository
def find_repo(explicit: Optional[str] = None) -> Path:
    """The repository checkout the pipeline commands run from: --repo, $AI4R_REPO, else the checkout holding this
    module (an editable install or a source tree).  A checkout has paperflow/repro/cli.py."""
    cands = [explicit, os.environ.get("AI4R_REPO"), str(HERE.parents[1])]
    for c in cands:
        if c and (Path(c) / "paperflow" / "repro" / "cli.py").is_file():
            return Path(c).resolve()
    raise RootError("no repository checkout found: pass --repo <checkout of AI4R-IES134> or set AI4R_REPO "
                    "(an installed copy of the interface drives the checkout's pipeline commands)")


def inside(p: Path, parent: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------------------------------------ root
class Root:
    def __init__(self, path, repo: Optional[Path] = None, create: bool = True):
        self.path = Path(path).expanduser().resolve()
        self.repo = Path(repo).resolve() if repo else None
        if self.repo is not None and inside(self.path, self.repo):
            raise RootError(f"the root {self.path} is inside the repository {self.repo}: choose a directory outside it")
        if create:
            for d in (self.queue, self.queue_done, self.jobs, self.uploads, self.runs, self.read_runs, self.decisions):
                d.mkdir(parents=True, exist_ok=True)

    queue = property(lambda s: s.path / "queue")
    queue_done = property(lambda s: s.path / "queue" / "done")
    jobs = property(lambda s: s.path / "jobs")
    uploads = property(lambda s: s.path / "uploads")
    runs = property(lambda s: s.path / "runs")
    read_runs = property(lambda s: s.path / "read_runs")
    decisions = property(lambda s: s.path / "decisions")
    settings_file = property(lambda s: s.path / "settings.json")
    heartbeat = property(lambda s: s.path / "worker.json")

    def job_dir(self, job_id: str) -> Path:
        if not re.match(r"^[A-Za-z0-9_.-]{1,80}$", job_id or ""):
            raise RootError(f"bad job id {job_id!r}")
        return self.jobs / job_id

    # settings ------------------------------------------------------------------------------------------
    def settings(self) -> dict:
        doc = dict(DEFAULT_SETTINGS)
        got = read_json(self.settings_file, {}) or {}
        doc.update({k: v for k, v in got.items() if k in DEFAULT_SETTINGS})
        return doc

    def save_settings(self, upd: Mapping) -> dict:
        doc = self.settings()
        for k, v in upd.items():
            if k not in DEFAULT_SETTINGS or k == "schema":
                raise RootError(f"unknown setting {k!r}")
            if KEY_NAME.match(str(k)) and k.endswith("API_KEY"):
                raise RootError("API keys never go into settings.json")
            doc[k] = v
        if doc["backend"] not in BACKENDS:
            raise RootError(f"backend must be one of {BACKENDS}")
        if any(looks_like_secret(str(v)) for v in doc.values() if isinstance(v, str)):
            raise RootError("a setting looks like an API key: keys go to the local secrets file, not settings.json")
        write_json(self.settings_file, doc)
        return doc

    def compute_python(self) -> str:
        return self.settings().get("compute_python") or sys.executable

    def literature_dir(self) -> Optional[Path]:
        s = self.settings().get("literature_dir")
        if s:
            return Path(s).expanduser()
        if self.repo is not None and (self.repo.parent / "literature_pack").is_dir():
            return self.repo.parent / "literature_pack"
        return None


def looks_like_secret(s: str) -> bool:
    return bool(re.search(r"\b(?:sk-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{8,}|[A-Za-z0-9]{40,})\b", s))


# ------------------------------------------------------------------------------------------------ secrets
def secrets_file() -> Path:
    return Path(os.environ.get("AI4R_UI_SECRETS") or (Path.home() / ".config" / "ai4r" / "ui_secrets.json")).expanduser()


def load_secrets() -> dict:
    p = secrets_file()
    doc = read_json(p, {}) or {}
    return {k: str(v) for k, v in doc.items() if KEY_NAME.match(str(k)) and v}


def save_secret(name: str, value: Optional[str], repo: Optional[Path] = None, root: Optional[Path] = None) -> Path:
    """Store (value) or remove (None / empty) one key in the local secrets file; refused inside the repository or
    the root (the root may be shared or archived)."""
    if not KEY_NAME.match(name or ""):
        raise RootError(f"bad variable name {name!r}")
    p = secrets_file()
    for parent, what in ((repo, "repository"), (root, "root")):
        if parent is not None and inside(p, parent):
            raise RootError(f"the secrets file {p} is inside the {what}: set AI4R_UI_SECRETS to a path outside it")
    doc = load_secrets()
    if value:
        doc[name] = value
    else:
        doc.pop(name, None)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, (json.dumps(doc, indent=1) + "\n").encode("utf-8"))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def key_status(names) -> dict:
    """{name: 'environment' | 'secrets file' | None} without revealing any value."""
    sec = load_secrets()
    out = {}
    for n in names:
        out[n] = "environment" if os.environ.get(n) else ("secrets file" if sec.get(n) else None)
    return out
