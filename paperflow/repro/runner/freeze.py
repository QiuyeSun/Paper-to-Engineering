"""R6 FREEZE: copy the candidate tree out of the sandbox into frozen/r<k>/ with SHA256SUMS.

    freeze(run, round_k=None) -> record (also result/freeze_r<k>.json and frozen/r<k>/FREEZE.json)

Only work/methods/<paper_id>/** is frozen, and only what the tree rules (kit.static_scan.tree_rules, S1) admit:
method.yaml and .py files (tests/*.py included); bytecode caches are dropped; symlinks, binaries, path files and
any other file type are never copied (they are listed under `skipped`, and the S1 findings are kept in the record,
so the evaluator's S1 still fails the candidate).  Layout:

    frozen/r<k>/methods/<paper_id>/...   the frozen tree (files read-only)
    frozen/r<k>/SHA256SUMS               '<sha256>  methods/<paper_id>/<rel>' lines, sorted
    frozen/r<k>/notes.txt                the agent's notes (not part of the digest)
    frozen/r<k>/FREEZE.json              the record

Identity (S9 harden round 2, P4).  FREEZE.json candidate_digest = sha256(SHA256SUMS) identifies the frozen tree:
the sha256 of the sorted '<sha256>  methods/<paper_id>/<rel>' lines (frozen_digest(frozen/r<k>), and tree_digest(
frozen/r<k>/methods/<paper_id>, paper_id)[0] for an intact round).  Verdicts carry this value as the top-level field
candidate_digest, next to the evaluator's own tree digest (verdict field tree_digest = eval/jobs.tree_digest of the
same tree: the same lines without the 'methods/<paper_id>/' prefix), and the evaluator checks that both describe the
same tree (eval/evaluate.candidate_identity, S9 harden REPAIR2-C); select, reveal and the exports then name the round
by candidate_digest.  The CLI refuses to evaluate a round whose FREEZE.json digest differs from sha256(SHA256SUMS)
(candidate_digest_of; exit 3).

Freezing an unchanged tree again returns the existing round (idempotent); rounds are r0 (impl) .. r<MAX_ROUNDS-1>.
SHA256SUMS and the records are written as bytes, so the digest is the same on every platform (PORT-4: text mode would
write CRLF on Windows).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path
from typing import Optional

from ..kit import rules as R
from ..kit import static_scan as SS
from .task import BuildError, IntegrityError, as_run, now_utc, sha256_bytes, sha256_file

FREEZE_VERSION = "ai4r-s9-freeze/1"
MAX_ROUNDS = 3


def _admitted(rel: str, p: Path) -> Optional[str]:
    """None when the file is frozen, else the reason it is skipped."""
    name = p.name
    if p.is_symlink():
        return "symlink"
    if "__pycache__" in rel.split("/") or name.endswith(R.TREE_IGNORED):
        return "ignored"
    if name.endswith((".so", ".pyd", ".dylib", ".dll", ".pth", ".egg-link")):
        return "binary_or_path_file"
    if rel == R.TREE_MANIFEST or name.endswith(R.TREE_ALLOWED_SUFFIXES):
        return None
    return "file_type"


def tree_listing(src: Path) -> tuple:
    """([(rel, path)] admitted, [{path, reason}] skipped) under src, without following links."""
    keep, skipped = [], []
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        d = Path(dirpath)
        for n in list(dirnames):
            if (d / n).is_symlink():
                skipped.append({"path": (d / n).relative_to(src).as_posix(), "reason": "symlink"})
        dirnames[:] = sorted(n for n in dirnames if not (d / n).is_symlink() and n != "__pycache__")
        for n in sorted(filenames):
            p = d / n
            rel = p.relative_to(src).as_posix()
            why = _admitted(rel, p)
            if why is None:
                keep.append((rel, p))
            elif why != "ignored":
                skipped.append({"path": rel, "reason": why})
    return sorted(keep), sorted(skipped, key=lambda x: x["path"])


def sums_text(entries: dict) -> str:
    return "".join(f"{h}  {rel}\n" for rel, h in sorted(entries.items()))


def tree_digest(src, paper_id: str) -> tuple:
    """(candidate digest, {methods/<paper_id>/<rel>: sha256}) of what freeze() would copy from src."""
    keep, _ = tree_listing(Path(src))
    entries = {f"methods/{paper_id}/{rel}": sha256_file(p) for rel, p in keep}
    return sha256_bytes(sums_text(entries).encode("utf-8")), entries


def rounds(run) -> list:
    """Existing frozen rounds, ascending: [(k, path)]."""
    run = as_run(run)
    out = []
    if run.frozen.is_dir():
        for d in run.frozen.iterdir():
            if d.is_dir() and d.name.startswith("r") and d.name[1:].isdigit():
                out.append((int(d.name[1:]), d))
    return sorted(out)


def _read_only(path: Path) -> None:
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def freeze(run, round_k: Optional[int] = None, *, max_rounds: int = MAX_ROUNDS) -> dict:
    run = as_run(run)
    pid = run.paper_id
    src = run.methods
    if not src.is_dir() or src.is_symlink():
        raise BuildError(f"no candidate tree at {src}")
    findings, _, _ = SS.tree_rules(src)
    digest, entries = tree_digest(src, pid)
    existing = rounds(run)
    if round_k is None and existing:
        k_last, d_last = existing[-1]
        rec_p = d_last / "FREEZE.json"
        if rec_p.is_file():
            last = json.loads(rec_p.read_text(encoding="utf-8"))
            if last.get("candidate_digest") == digest:
                return dict(last, reused=True)
    k = round_k if round_k is not None else (existing[-1][0] + 1 if existing else 0)
    if k >= max_rounds:
        raise BuildError(f"round r{k}: at most {max_rounds} frozen rounds (impl + 2 repairs)")
    dest = run.frozen / f"r{k}"
    if dest.exists():
        raise BuildError(f"{dest} exists: a frozen round is never overwritten")
    keep, skipped = tree_listing(src)
    tmp = run.frozen / f".r{k}.tmp-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "methods" / pid).mkdir(parents=True)
    copied = {}
    for rel, p in keep:
        dst = tmp / "methods" / pid / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dst)
        copied[f"methods/{pid}/{rel}"] = sha256_file(dst)
    if copied != entries:                         # the tree changed while it was copied
        shutil.rmtree(tmp)
        raise IntegrityError("the candidate tree changed during the freeze")
    sums = sums_text(copied)
    (tmp / "SHA256SUMS").write_bytes(sums.encode("utf-8"))      # bytes: the digest is of the LF text everywhere
    notes = run.work / "notes.txt"
    notes_sha = None
    if notes.is_file() and not notes.is_symlink():
        shutil.copyfile(notes, tmp / "notes.txt")
        notes_sha = sha256_file(tmp / "notes.txt")
    card = run.pristine / "inputs" / "method_card.approved.json"
    rec = {"freeze": FREEZE_VERSION, "run_id": run.run_id, "paper_id": pid, "round": k, "frozen_dir": f"frozen/r{k}",
           "tree": f"frozen/r{k}/methods/{pid}", "candidate_digest": sha256_bytes(sums.encode("utf-8")),
           "files": len(copied), "bytes": sum((tmp / rel).stat().st_size for rel in copied),
           "skipped": skipped, "s1_findings": [f.to_json() for f in findings],
           "s1_ok": not SS.errors_of(findings), "notes_sha256": notes_sha,
           "card_sha256": sha256_file(card) if card.is_file() else None, "created_utc": now_utc(), "reused": False}
    data = (json.dumps(rec, indent=1) + "\n").encode("utf-8")
    (tmp / "FREEZE.json").write_bytes(data)
    _read_only(tmp)
    tmp.rename(dest)
    run.result.mkdir(parents=True, exist_ok=True)
    (run.result / f"freeze_r{k}.json").write_bytes(data)
    return rec


def verify_frozen(frozen_dir) -> list:
    """Paths of a frozen round that differ from its SHA256SUMS (changed, missing, or unlisted under methods/);
    [] = intact."""
    d = Path(frozen_dir)
    bad, listed = [], set()
    sums = d / "SHA256SUMS"
    if not sums.is_file():
        return ["SHA256SUMS"]
    for line in sums.read_text(encoding="utf-8").splitlines():
        h, _, rel = line.partition("  ")
        listed.add(rel)
        p = d / rel
        if p.is_symlink() or not p.is_file() or sha256_file(p) != h:
            bad.append(rel)
    m = d / "methods"
    for p in sorted(m.rglob("*")) if m.is_dir() else []:
        rel = p.relative_to(d).as_posix()
        if "__pycache__" in p.parts or p.is_dir() and not p.is_symlink():
            continue
        if rel not in listed:
            bad.append(rel)
    return bad


def frozen_digest(frozen_dir) -> str:
    return sha256_file(Path(frozen_dir) / "SHA256SUMS")


def candidate_digest_of(frozen_dir) -> str:
    """The candidate_digest of a frozen round as FREEZE.json records it, checked against sha256(SHA256SUMS) (P4);
    IntegrityError when FREEZE.json or SHA256SUMS is missing or unreadable, or the two digests differ."""
    d = Path(frozen_dir)
    rec_p, sums = d / "FREEZE.json", d / "SHA256SUMS"
    if rec_p.is_symlink() or sums.is_symlink() or not rec_p.is_file() or not sums.is_file():
        raise IntegrityError(f"{d.name}: FREEZE.json and SHA256SUMS must both be regular files")
    try:
        rec = json.loads(rec_p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IntegrityError(f"{d.name}/FREEZE.json is not readable JSON ({type(e).__name__})") from None
    cd = rec.get("candidate_digest") if isinstance(rec, dict) else None
    want = frozen_digest(d)
    if cd != want:
        raise IntegrityError(f"{d.name}/FREEZE.json candidate_digest {str(cd)[:16]} is not sha256(SHA256SUMS) "
                             f"{want[:16]}")
    return want
