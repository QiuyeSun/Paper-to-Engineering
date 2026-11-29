"""Moving executions between the Mac and the servers.

push(h, host, name)   on the Mac: write the stamp, rsync the working tree to host:~/code/ai4r-ies134-s6/<name>/
                      (rsync -a --delete --exclude .git --exclude __pycache__, and the results tree excluded so that
                      records written on the server are never deleted by a later push: only the placeholder
                      xval/results/s6/private/NOTICE.txt goes along, so that the RELEASE_LICENSING item
                      s6-xval-private-records exists in the snapshot), then copy the stamp into the snapshot as
                      .xval_stamp.json. Re-push after every change on the Mac (the stamp must match).
fetch(h, host, name)  on the Mac: rsync host:~/code/ai4r-ies134-s6/<name>/xval/results/s6/ into a new scratch
                      directory outside the repository and merge it (below).

stamp(h, out)   on the Mac (git checkout): write the snapshot stamp (HEAD, `git diff HEAD --binary`, the untracked
                files and the sha256 of every file of the tree, xval/results/ excluded) to a file OUTSIDE the
                repository; copy it into the server snapshot as .xval_stamp.json (or point XVAL_STAMP at it). A run
                in the snapshot then cites the Mac's commit and diff, after re-hashing the snapshot against the stamp.
merge(h, src)   on the Mac: bring a fetched copy of a server's results tree (rsync of <snapshot>/xval/results/s6/
                to a scratch directory) into the repository's: every record and side file that is not here yet is
                copied (never overwritten; an existing file with other bytes is a conflict and stops the merge), and
                the shard lines of the copied executions are appended to the local shards after their record's
                sha256 has been checked. The private tree (<results>/private/, decision D6) is merged the same way,
                into the local private tree.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from .store import PRIVATE_DIR, RecordExists, Store, is_record_name

REMOTE_BASE = "~/code/ai4r-ies134-s6"
# rsync filter of the results tree in a push: only the private tree's placeholder (the RELEASE_LICENSING item's path
# must exist in every tree), everything else excluded, so excluded server files are never deleted (--delete spares them)
RESULTS_FILTER = ["--include", "/xval/results/", "--include", "/xval/results/s6/", "--include", "/xval/results/s6/private/",
                  "--include", "/xval/results/s6/private/NOTICE.txt", "--exclude", "/xval/results/s6/private/*",
                  "--exclude", "/xval/results/s6/*", "--exclude", "/xval/results/*"]
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$")


def _remote(host: str, name: str) -> str:
    if not HOST_RE.match(host or "") or not NAME_RE.match(name or ""):
        raise ValueError(f"host {host!r} / snapshot name {name!r}: letters, digits, '_', '.', '-' only")
    return f"{REMOTE_BASE}/{name}"


def push(h, host: str, name: str, stamp_dir: Path | None = None, dry_run: bool = False) -> dict:
    """Stamp the Mac's working tree and copy it to host:~/code/ai4r-ies134-s6/<name>/ with the stamp."""
    remote = _remote(host, name)
    sdir = Path(stamp_dir) if stamp_dir else (Path(tempfile.gettempdir()) / "xval_stamp_DRYRUN" if dry_run else
                                              Path(tempfile.mkdtemp(prefix="xval_stamp_")))
    spath = sdir / f"stamp_{host}_{name}.json"
    cmds = [["ssh", host, f"mkdir -p {remote}"],
            ["rsync", "-a", "--delete", "--exclude", ".git", "--exclude", "__pycache__", *RESULTS_FILTER,
             "--exclude", "/.xval_stamp.json", f"{h.repo.resolve()}/", f"{host}:{remote}/"],
            ["rsync", "-a", str(spath), f"{host}:{remote}/.xval_stamp.json"]]
    info = {"remote": f"{host}:{remote}", "stamp": str(spath), "commands": [" ".join(c) for c in cmds]}
    if dry_run:
        return info
    info["stamp_info"] = stamp(h, spath)
    for c in cmds:
        p = subprocess.run(c, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"{' '.join(c)} failed ({p.returncode}): {p.stderr[-500:]}")
    return info


def fetch(h, host: str, name: str, into: Path | None = None, dry_run: bool = False) -> dict:
    """Copy host:~/code/ai4r-ies134-s6/<name>/xval/results/s6/ into a scratch directory and merge it."""
    remote = _remote(host, name)
    dst = Path(into) if into else (Path(tempfile.gettempdir()) / f"xval_fetch_{host}_{name}_DRYRUN" if dry_run else
                                   Path(tempfile.mkdtemp(prefix=f"xval_fetch_{host}_{name}_")))
    if h.repo.resolve() in dst.resolve().parents or dst.resolve() == h.repo.resolve():
        raise ValueError(f"{dst}: fetch into a directory outside the repository")
    cmd = ["rsync", "-a", f"{host}:{remote}/xval/results/s6/", f"{dst}/"]
    info = {"remote": f"{host}:{remote}/xval/results/s6/", "into": str(dst), "command": " ".join(cmd)}
    if dry_run:
        return info
    probe = subprocess.run(["ssh", host, f"test -d {remote}/xval/results/s6"], capture_output=True, text=True)
    if probe.returncode == 1:
        info.update(merge=None, note="no xval/results/s6 in the snapshot: nothing was logged there yet")
        return info
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({p.returncode}): {p.stderr[-500:]}")
    info["merge"] = merge(h, dst)
    return info


def stamp(h, out: Path) -> dict:
    out = Path(out).resolve()
    if out == h.repo.resolve() or h.repo.resolve() in out.parents:
        raise ValueError(f"{out}: write the stamp outside the repository (it would be part of the tree it stamps)")
    st = h.prov.make_stamp()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(st, indent=1), encoding="utf-8")
    return {"stamp": str(out), "commit": st["repo"]["commit"], "diff_sha256": st["repo"]["diff_sha256"],
            "untracked": len(st["repo"]["untracked"]), "tree_files": len(st["tree"]), "tree_sha256": st["tree_sha256"]}


def merge(h, src: Path) -> dict:
    """Merge a fetched results tree into h's, under an exclusive lock (two merges of the same tree at once would
    otherwise append the same shard lines twice)."""
    import fcntl
    src_store = Store(Path(src))
    if src_store.root.resolve() == h.store.root.resolve():
        raise ValueError("source and destination are the same results tree")
    h.store.root.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(h.store.root.resolve()).encode()).hexdigest()[:16]
    with open(Path(tempfile.gettempdir()) / f"xval_merge_{key}.lock", "a") as lock:   # outside the results tree
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            rep = _merge(h.store, src_store)
            sp = src_store.root / PRIVATE_DIR
            if sp.is_dir() and not (rep["conflicts"] or rep["lines_without_record"] or rep["sha_mismatch"]):
                prep = _merge(h.private_store, Store(sp))
                for k, v in prep.items():
                    rep[k] += [f"{PRIVATE_DIR}/{x}" for x in v]
            return rep
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _merge(dst: Store, src: Store) -> dict:
    report = {"copied_records": [], "copied_side_files": [], "present": [], "conflicts": [], "appended_lines": [],
              "lines_without_record": [], "sha_mismatch": []}
    # 1. conflicts first: nothing is copied when any existing file differs
    base = src.root / "records"
    files = sorted(p for p in base.rglob("*") if p.is_file()) if base.exists() else []
    for p in files:
        q = dst.root / p.relative_to(src.root)
        if q.exists() and q.read_bytes() != p.read_bytes():
            report["conflicts"].append(str(p.relative_to(src.root)))
    if report["conflicts"]:
        return report
    # 2. shard lines of the source, checked against their records
    local_ids = set()
    for f in dst.shard_files():
        local_ids |= {ln.get("execution_id") for ln in dst.read_lines(f)}
    for name in ("fixes.jsonl", "checks.jsonl"):
        local_ids |= {ln.get("execution_id") for ln in dst.read_lines(dst.root / name)}
    pending = []
    for f in sorted(src.root.glob("executions_*.jsonl")) + [src.root / "fixes.jsonl", src.root / "checks.jsonl"]:
        for ln in src.read_lines(f):
            if ln.get("_unparsable") or ln.get("execution_id") in local_ids:
                continue
            rp = src.root / str(ln.get("record", ""))
            if not rp.is_file():
                report["lines_without_record"].append(ln.get("execution_id"))
                continue
            if hashlib.sha256(rp.read_bytes()).hexdigest() != ln.get("record_sha256"):
                report["sha_mismatch"].append(ln.get("execution_id"))
                continue
            pending.append((f.name, ln))
    if report["lines_without_record"] or report["sha_mismatch"]:
        return report
    # 3. copy files (exclusive create), then append the lines
    for p in files:
        rel = p.relative_to(src.root)
        q = dst.root / rel
        if q.exists():
            report["present"].append(str(rel))
            continue
        try:
            dst._create(q, p.read_bytes())
        except RecordExists:
            report["conflicts"].append(str(rel))
            continue
        # a record is <execution id>.json in records/<dir>/ (xval.store.is_record_name), never a side file whose name
        # happens to end in .json (a work log copied before xval 1.3.1)
        is_rec = is_record_name(p.name) and p.parent.parent == base
        (report["copied_records"] if is_rec else report["copied_side_files"]).append(str(rel))
    for name, ln in pending:
        dst.append_line(dst.root / name, ln)
        report["appended_lines"].append(ln.get("execution_id"))
    return report
