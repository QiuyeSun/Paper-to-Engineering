"""Contract hashes and write-scope checks (protocol zone vs candidate zone).

Hash groups (sha256 per file, plus one digest per group):
  contract          every file in <run>/contract/ except hashes.json: the frozen spec and prompt, data files and
                    contract/protocol/ (the final-evaluation scripts, the dev/holdout split and tools/jobrun.sh,
                    copied from the repository at init; the final evaluation runs these copies, never the agent's)
  candidate_frozen  frozen subtrees inside the candidate's repository copy (evaluator, cases/..., engines): the
                    agent may read them but must not change them
  repo_frozen       the same subtrees in the live repository (external drift; policy fail|warn in the spec)
  remote_frozen     the agent-synced copy on each server (checked over ssh by servers.py)
  final_tree        the harness-owned tree pushed to each server after the candidate freeze (frozen candidate
                    + contract/protocol), verified file by file before and after the final evaluation

A changed, added or removed file in a `fail` group voids the run: validation_status FAIL_REGRESSION
(C_整体执行设计 §7).  The write-scope snapshot covers the run directory outside candidate/ (and any extra
roots in the spec) with content hashes, modes and link targets; files the harness itself writes are allow-listed.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".tmp", ".git", ".srvq"}
SKIP_SUFFIXES = (".pyc",)


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files(root: Path, caches: bool = False):
    """Files under root (or root itself), skipping caches (unless caches=True); sorted.  Symbolic links (to files
    or directories) are yielded as entries and never followed: hash_paths records them as 'symlink:<sha256 of the
    link text>', the final tree never ships them, and nothing reads a protocol file through a link planted in the
    candidate.  caches=True (final-tree verification) also yields __pycache__/.pyc entries: Python would load a
    planted .pyc whose header matches the source instead of the source."""
    root = Path(root)
    if root.is_symlink() or root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    skip_dirs = {".git"} if caches else SKIP_DIRS
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in sorted(dirnames):
            if d in skip_dirs:
                continue
            if os.path.islink(os.path.join(dirpath, d)):
                yield Path(dirpath) / d
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in sorted(filenames):
            if caches or not fn.endswith(SKIP_SUFFIXES):
                yield Path(dirpath) / fn


def entry_hash(path) -> str:
    """sha256 of a regular file; 'symlink:<sha256 of the link target text>' for a link (not followed)."""
    if os.path.islink(path):
        return "symlink:" + hashlib.sha256(os.readlink(path).encode("utf-8", "surrogateescape")).hexdigest()
    return sha256_file(path)


def hash_paths(base: Path, rel_paths, exclude=(), caches: bool = False) -> dict:
    """{relpath: sha256 | 'symlink:...' | 'MISSING'} for every entry under base/<rel> for each rel in rel_paths."""
    base = Path(base)
    out = {}
    excl = {str(e) for e in exclude}
    for rel in rel_paths:
        p = base / rel
        if not p.exists() and not p.is_symlink():
            out[str(rel).rstrip("/")] = "MISSING"
            continue
        for f in iter_files(p, caches=caches):
            r = f.relative_to(base).as_posix()
            if r not in excl:
                out[r] = entry_hash(f)
    return dict(sorted(out.items()))


def digest(files: dict) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def compare(before: dict, after: dict) -> dict:
    changed = sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    return {"changed": changed, "added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "equal": not changed and before.keys() == after.keys()}


def contract_groups(run_dir: Path, frozen: dict, repo_dir: Path) -> dict:
    """Current hashes of the local groups (contract, candidate_frozen, repo_frozen)."""
    run_dir = Path(run_dir)
    cand_repo = run_dir / "candidate" / frozen.get("candidate_repo", "ai4r-ies134")
    paths = frozen.get("paths", [])
    man = run_dir / "logs" / "candidate_repo_manifest.json"
    if not cand_repo.exists() and man.exists():          # pruned after the run: use the recorded manifest
        rec = json.loads(man.read_text(encoding="utf-8"))
        pre = [str(p).rstrip("/") for p in paths]
        cf = {k: v for k, v in rec.items() if any(k == x or k.startswith(x + "/") for x in pre)}
        for x in pre:
            if not any(k == x or k.startswith(x + "/") for k in cf):
                cf[x] = "MISSING"
        cf = dict(sorted(cf.items()))
    else:
        cf = hash_paths(cand_repo, paths)
    groups = {"contract": hash_paths(run_dir / "contract", ["."], exclude=["hashes.json"]),
              "candidate_frozen": cf}
    if frozen.get("repo_policy", "fail") != "off":
        groups["repo_frozen"] = hash_paths(repo_dir, paths)
    return groups


def summarize(groups: dict) -> dict:
    return {g: {"n_files": len(f), "digest": digest(f)} for g, f in groups.items()}


def check(before: dict, after: dict, policies: dict) -> dict:
    """Compare two {group: files} maps. policies: {group: 'fail'|'warn'}; groups missing a policy fail."""
    res, failed, warned = {}, [], []
    for g in sorted(before.keys() | after.keys()):
        c = compare(before.get(g, {}), after.get(g, {}))
        c["policy"] = policies.get(g, "fail")
        res[g] = c
        if not c["equal"]:
            (failed if c["policy"] == "fail" else warned).append(g)
    return {"groups": res, "failed_groups": failed, "warned_groups": warned, "ok": not failed}


def make_readonly(root: Path) -> int:
    """Clear write bits on every file under root (cheap guard; the hash check is the proof)."""
    n = 0
    for f in iter_files(Path(root)):
        if f.is_symlink():
            continue
        mode = f.stat().st_mode
        f.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        n += 1
    return n


def make_writable(root: Path) -> None:
    for f in iter_files(Path(root)):
        if not f.is_symlink():
            f.chmod(f.stat().st_mode | stat.S_IWUSR)


# ----------------------------------------------------------------------------- write scope
def snapshot(roots: dict, exclude_rel=(), caches=("run",)) -> dict:
    """{label/relpath: entry} for every file and symbolic link under each labelled root (caches included for the
    labels in `caches`; the live repository's __pycache__ changes whenever another session runs Python), skipping
    excluded relpaths (prefix match on POSIX paths relative to that root; `exclude_rel` is a list for every root or
    a {label: list} map).  entry = hostscan's 'f:<mode>:<size>:<sha256>' or 'l:<target>': content-hash based, so an
    edit that restores the mtime, a file swapped for a symlink and a mode change are all differences."""
    from .hostscan import _entry
    snap = {}
    for label, root in roots.items():
        root = Path(root)
        if not root.exists():
            continue
        excl = exclude_rel.get(label, []) if isinstance(exclude_rel, dict) else exclude_rel
        for f in iter_files(root, caches=label in caches):
            rel = f.relative_to(root).as_posix()
            if any(rel == e or rel.startswith(e.rstrip("/") + "/") for e in excl):
                continue
            try:
                snap[f"{label}/{rel}"] = _entry(str(f), os.lstat(f))
            except OSError as e:
                snap[f"{label}/{rel}"] = f"e:{e.errno}"
    return snap


def scope_violations(before: dict, after: dict, allowed=()) -> list:
    """Paths created, modified or deleted between two snapshots, minus allow-listed ones."""
    out = []
    for k in sorted(before.keys() | after.keys()):
        if k in allowed:
            continue
        if k not in before:
            out.append({"path": k, "change": "created"})
        elif k not in after:
            out.append({"path": k, "change": "deleted"})
        elif before[k] != after[k]:
            out.append({"path": k, "change": "modified"})
    return out


def candidate_changes(before: dict, after: dict) -> dict:
    """Files the agent wrote inside candidate/ (from two hash maps of the candidate tree)."""
    c = compare(before, after)
    return {"created": c["added"], "modified": c["changed"], "deleted": c["removed"]}


def candidate_now(run_dir: Path, candidate_repo: str = "ai4r-ies134") -> tuple[dict, bool]:
    """Current hash map of candidate/, with a pruned repository copy taken from logs/candidate_repo_manifest.json
    (written by `finalize --prune-candidate-copy`).  Returns (hashes, pruned)."""
    run_dir = Path(run_dir)
    cur = hash_paths(run_dir / "candidate", ["."])
    man = run_dir / "logs" / "candidate_repo_manifest.json"
    rc = run_dir / "candidate" / candidate_repo
    if man.exists() and not rc.exists():
        for k, v in json.loads(man.read_text(encoding="utf-8")).items():
            cur[f"{candidate_repo}/{k}"] = v
        return dict(sorted(cur.items())), True
    return cur, False


# ----------------------------------------------------------------------------- redaction (pre-publication)
TEXT_SUFFIXES = (".json", ".jsonl", ".md", ".txt", ".yaml", ".yml", ".csv", ".log")


def redact_tree(root: Path, replacements: list, exclude_dirs=()) -> list:
    """Replace local identifiers (home directories, remote home prefixes, user names) in text files under root.
    replacements: [(old, new)], applied longest first.  Returns [{path, sha256_before, sha256_after, n}]."""
    root = Path(root)
    reps = sorted(((o, n) for o, n in replacements if o), key=lambda x: -len(x[0]))
    out = []
    for f in iter_files(root):
        rel = f.relative_to(root).as_posix()
        if f.is_symlink() or not f.name.endswith(TEXT_SUFFIXES) or any(rel == e or rel.startswith(e.rstrip("/") + "/")
                                                      for e in exclude_dirs):
            continue
        try:
            txt = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new, n = txt, 0
        for o, r in reps:
            n += new.count(o)
            new = new.replace(o, r)
        if n:
            before = sha256_file(f)
            mode = f.stat().st_mode
            if not mode & stat.S_IWUSR:
                f.chmod(mode | stat.S_IWUSR)
            f.write_text(new, encoding="utf-8")
            f.chmod(mode)
            out.append({"path": rel, "sha256_before": before, "sha256_after": sha256_file(f), "n": n})
    return out
