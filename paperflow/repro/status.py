"""result/status.json (ai4r-repro-status/1): what every CLI command writes for S12.

    write_status(run, stage, state, blockers=(), artifacts=None, usage=None, message=None, notes=()) -> dict
    read_status(run) -> dict | None
    blocker(id, kind, message, command=None) -> dict
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Mapping, Optional

from . import schema as S
from .runner import task as T

SCHEMA = "ai4r-repro-status/1"
HISTORY = "status_history.jsonl"


def blocker(bid: str, kind: str, message: str, command: Optional[str] = None) -> dict:
    out = {"id": str(bid)[:96], "kind": kind, "message": str(message)[:600]}
    if command:
        out["command"] = str(command)[:300]
    return out


def write_status(run, stage: str, state: str, *, blockers: Iterable[Mapping] = (), artifacts: Optional[Mapping] = None,
                 usage: Optional[Mapping] = None, message: Optional[str] = None, notes: Iterable[str] = ()) -> dict:
    """notes: warnings for S12 (e.g. the interpreter-build warning of the CLI); written as status.notes (at most 20,
    each at most 600 characters; status.v1 has the field since S9 harden round 2), else appended to the message."""
    run = T.as_run(run)
    doc = {"schema": SCHEMA, "run_id": run.run_id, "stage": stage, "state": state,
           "blockers": [dict(b) for b in blockers], "artifacts": {k: dict(v) for k, v in (artifacts or {}).items()},
           "usage": dict(usage) if usage is not None else None, "updated": T.now_utc()}
    try:
        doc["paper_id"] = run.paper_id
    except T.BuildError:
        pass
    if message:
        doc["message"] = str(message)[:600]
    if state == "blocked" and not doc["blockers"]:
        doc["blockers"] = [blocker("blocked", "other", message or "blocked")]
    notes = [str(n)[:600] for n in notes if n][:20]
    if notes:
        trial = dict(doc, notes=notes)
        if not S.validate(trial, "status"):
            doc = trial
        else:                              # the status schema has no notes field: carry them in the message
            doc["message"] = " | ".join(([doc["message"]] if doc.get("message") else []) + notes)[:600]
    errs = S.validate(doc, "status")
    if errs:
        raise ValueError("status.json does not validate: " + "; ".join(errs[:3]))
    run.result.mkdir(parents=True, exist_ok=True)
    data = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    (run.result / "status.json").write_bytes(data.encode("utf-8"))        # bytes: LF on every platform (PORT-4)
    with open(run.result / HISTORY, "ab") as f:
        f.write((json.dumps(doc, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
    return doc


def read_status(run) -> Optional[dict]:
    p = Path(T.as_run(run).result) / "status.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


__all__ = ["SCHEMA", "blocker", "write_status", "read_status"]
