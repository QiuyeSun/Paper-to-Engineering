#!/usr/bin/env python3
"""Public-release simulation: prove that every removable non-Apache item can be deleted without breaking code.

    python cases/public_release_sim.py [--keep] [--workdir DIR] [--json FILE] [--pytest-args "..."]
    python cases/public_release_sim.py --tree-only --workdir DIR      (build the public tree only, no tests)

Work directory (this tool never deletes anything it did not create):
  every run gets a NEW directory of its own, ``ai4r_public_release_<random>``, created with a marker file
  (``.ai4r_public_release_sim``, kind "run", naming that directory). It is made in the system temp directory, or
  inside ``--workdir DIR``. DIR is created if it is missing; an existing DIR must be empty, or a directory this tool
  used before (it then carries the marker of kind "workdir"); a non-empty foreign DIR, a DIR that is not a
  directory, and a DIR inside the repository are refused (exit code 2) and left untouched. At the end only the
  run's own directory is removed (unless --keep or --tree-only), and only after its marker has been checked:
  a directory without the marker, with a marker naming another directory, or reached through a symbolic link is
  never removed. DIR itself is removed only when this run created it and nothing but its marker is left.

Steps (each one must pass; the exit code is 0 only if all do):
  1. copy the repository's files (``git ls-files -co --exclude-standard``; without git: every file except .git and
     caches) to the run's directory;
  2. delete every item of RELEASE_LICENSING.yaml with ``removable_for_public_release: true`` and check that it is
     gone (legacy/, the CC BY-NC Mendeley data, IES-134 fixture rows, legacy-output snapshots, ...), and mark the
     copy's manifest ``release_tree: public`` (the explicit public-release mode of cases/validate_cases.py: only
     there are removed items warnings; in the private repository a missing item is an error);
  3. clear the variables that would bring the data back (IES134_DEMO_DIR, AI4R_MENDELEY_DIR, ...), point AI4R_ROOT
     at an empty directory (no design evidence tree) and give the run its own TMPDIR;
  4. run the whole test suite in the copy: 0 failures and 0 errors allowed, removals may only add skips;
  5. run the registry validator with --check-paths and three entry points that need removed data: each must exit
     with its documented code and print no Python traceback.
Every removable item that declares a ``public_leak_check`` is also checked in the public tree after step 2 (the S6
harness's private records, decision D6): under its ``root`` no record directory may start with a listed gate prefix,
no .json / .jsonl file may contain a listed text (a path into the removed private tree), and in the ``redacted_manifest`` every
execution of a listed gate may carry only the allowed keys (no metric, no case-file hash, no path).
A summary (counts, skip reasons grouped, step results) is printed and optionally written as JSON. Python 3.9+,
standard library + PyYAML only; works on Linux, macOS and Windows.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
MANIFEST = REPO / "RELEASE_LICENSING.yaml"
# marker of the directories this tool creates; only a "run" directory whose marker names it is ever deleted
MARKER = ".ai4r_public_release_sim"
MARKER_MAGIC = "ai4r-ies134 cases/public_release_sim.py work directory, format 1"
RUN_PREFIX = "ai4r_public_release_"
# variables that would make a test find a removed item elsewhere, or change the run (cleared in the copy)
CLEARED_ENV = ("IES134_DEMO_DIR", "AI4R_LEGACY_DIR", "IES134_DEMO_FALLBACKS", "AI4R_MENDELEY_DIR", "VSI2019_XLSX",
               "IES134_DEMO", "IES134_WS", "IES134_VEC", "AI4R_REPO", "AI4R_GATES_FILE", "AI4R_GATES",
               "AI4R_LAYOUT_TEST", "IESCORE_NPZ", "PYTHONPATH",
               "IESCORE_D1_DIR",           # private D1 export outside the tree (iescore/tests/iescore_s6_nets.py)
               "AI4R_PUBLIC_RELEASE")      # the copy must be recognised as public by its own manifest marker
# entry points that need removed data: (argv after `python -m ies134`, allowed exit codes)
GRACEFUL = [
    (["registry", "--check-paths", "--engine", "builtin"], {0}),
    (["run-ref", "info"], {0}),
    (["iescore", "run", "--case", "ies134", "--abc", "1", "--profile", "legacy", "--out", "{tmp}/iescore_out"], {2}),
    (["run-legacy", "--out", "{tmp}/legacy_out"], {2}),
]


class WorkdirError(RuntimeError):
    """--workdir cannot be used safely (non-empty foreign directory, not a directory, inside the repository)."""


def _norm(p) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


def write_marker(d: Path, kind: str) -> Path:
    """Create d/MARKER (kind "run" or "workdir") exclusively; it names the directory's real path."""
    p = Path(d) / MARKER
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(p), flags, 0o600)
    body = MARKER_MAGIC + "\n" + json.dumps({"kind": kind, "path": _norm(d), "pid": os.getpid(),
                                               "created": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n"
    with os.fdopen(fd, "wb") as fh:
        fh.write(body.encode("utf-8"))
    return p


def _is_link(p) -> bool:
    """True for a symbolic link and, on Windows, for any reparse point (a directory junction is not a symlink to
    os.path.islink before Python 3.12, but it redirects like one); False for a missing path."""
    try:
        st = os.lstat(str(p))
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)  # REPARSE_POINT


def marker_kind(d) -> str | None:
    """Kind of this tool's marker in directory d ("run" / "workdir"), or None. None also when d or the marker is a
    symbolic link (or a Windows junction / reparse point), the marker is malformed, or it names a different
    directory (a copied or moved marker)."""
    d = Path(d)
    try:
        if _is_link(d) or not d.is_dir():
            return None
        m = d / MARKER
        if _is_link(m) or not m.is_file() or m.stat().st_size > 4096:
            return None
        lines = m.read_bytes().decode("utf-8").splitlines()
        if len(lines) < 2 or lines[0] != MARKER_MAGIC:
            return None
        info = json.loads(lines[1])
        if not isinstance(info, dict) or info.get("path") != _norm(d):
            return None
        return info.get("kind") if info.get("kind") in ("run", "workdir") else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _make_writable(path) -> None:
    """Add owner read/write (and search, for a directory) to path; never through a link. On Windows this clears the
    read-only attribute, which blocks deleting a file; on POSIX deleting an entry needs a writable parent."""
    try:
        if _is_link(path):
            return
        mode = os.lstat(str(path)).st_mode
        os.chmod(str(path), stat.S_IMODE(mode) | stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if stat.S_ISDIR(mode) else 0))
    except OSError:
        pass


def _rm_onerror(func, path, _exc):  # shutil.rmtree onerror (Python < 3.12) / onexc (3.12+)
    """shutil.rmtree helper, called only for paths inside the tree being removed: read-only files (Windows) and
    write-protected directories (POSIX) are made writable and the deletion is retried; an unreadable directory is
    made readable for the next pass. A link that rmtree refuses (reported through os.path.islink) is left alone."""
    try:
        if func in (os.unlink, os.remove, os.rmdir):
            _make_writable(os.path.dirname(str(path)))
            _make_writable(path)
            func(path)
        elif func in (os.open, os.scandir, os.listdir, os.lstat):
            _make_writable(path)
    except OSError:
        pass


def _rmtree(p) -> None:
    """shutil.rmtree that copes with read-only files and write-protected directories; errors are swallowed (the
    callers check what is left)."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(p, onexc=_rm_onerror)
    else:
        shutil.rmtree(p, onerror=_rm_onerror)


def _unlink(p) -> None:
    """Remove a file or a link (a directory link or junction on Windows: the link only, never its target)."""
    try:
        os.unlink(str(p))
        return
    except PermissionError:
        _make_writable(os.path.dirname(str(p)))
        _make_writable(p)
    except IsADirectoryError:
        pass
    if _is_link(p) and os.name == "nt":
        try:
            os.unlink(str(p))
        except OSError:
            os.rmdir(str(p))                            # removes a junction / directory symlink, not its target
    else:
        os.unlink(str(p))


def remove_run_dir(d, attempts: int = 4) -> bool:
    """Delete d only if it is a run directory created by this tool (marker of kind "run" naming d); True if removed.
    Anything else is left untouched. The marker goes last: a run directory that could not be emptied (Windows: a
    file still open in another process, a virus scanner) keeps its marker, and the removal is retried a few times
    (also by a later call)."""
    d = Path(d)
    if marker_kind(d) != "run":
        return False
    for i in range(max(1, attempts)):
        if i:
            time.sleep(0.25 * i)
            if marker_kind(d) != "run":                 # never act on a directory that changed under us
                return not d.exists() and not _is_link(d)
        try:
            for name in _entries(d):
                if name == MARKER:
                    continue
                e = d / name
                try:
                    if e.is_dir() and not _is_link(e):
                        _rmtree(e)
                    else:
                        _unlink(e)
                except OSError:
                    pass
            if _entries(d) == [MARKER]:
                _unlink(d / MARKER)
                os.rmdir(str(d))
        except OSError:
            pass
        if not d.exists() and not _is_link(d):
            return True
    return False


def _entries(d) -> list:
    with os.scandir(str(d)) as it:
        return sorted(e.name for e in it)


def _inside(child: Path, parent: Path) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def prepare_workdir(workdir=None, repo: Path = REPO) -> tuple:
    """Create the run's own directory (with its "run" marker). Returns (run_dir, workdir, created_workdir).
    Raises WorkdirError, before touching anything, for a --workdir that is not safe to use."""
    if workdir is None:
        run = Path(tempfile.mkdtemp(prefix=RUN_PREFIX))
        write_marker(run, "run")
        return run, None, False
    given = Path(workdir).expanduser().absolute()
    if given.is_symlink() and not given.exists():
        raise WorkdirError(f"--workdir {given} is a dangling symbolic link")
    w = Path(os.path.realpath(str(given)))          # work on the real directory, never through a link
    if _inside(w, repo) or _inside(repo, w):
        raise WorkdirError(f"--workdir {given} overlaps the repository {repo}; use a directory outside it")
    created = False
    if w.exists():
        if not w.is_dir():
            raise WorkdirError(f"--workdir {given} exists and is not a directory")
        if _entries(w) and marker_kind(w) != "workdir":
            raise WorkdirError(f"--workdir {given} is not empty and was not created by this tool; refusing to use "
                               f"it (give a new or an empty directory)")
    else:
        w.mkdir(parents=True)
        created = True
    if marker_kind(w) != "workdir":
        try:
            write_marker(w, "workdir")
        except FileExistsError:                     # a concurrent run marked it a moment ago
            if marker_kind(w) != "workdir":
                raise WorkdirError(f"--workdir {given}: an unexpected {MARKER} appeared; refusing to use it") from None
    run = Path(tempfile.mkdtemp(prefix=RUN_PREFIX, dir=str(w)))
    write_marker(run, "run")
    return run, w, created


def finish_workdir(w, created: bool) -> None:
    """After the run directory is gone: drop the workdir marker when nothing else is left, and the workdir itself
    when this run created it (os.rmdir removes empty directories only)."""
    if w is None or marker_kind(w) != "workdir":
        return
    if _entries(w) == [MARKER]:
        (Path(w) / MARKER).unlink()
        if created:
            try:
                os.rmdir(w)
            except OSError:
                pass


def load_manifest(path: Path = MANIFEST) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def removable_items(manifest: dict) -> list:
    return [it for it in manifest.get("items", []) if it.get("removable_for_public_release") is True]


def repo_files(repo: Path = REPO) -> list:
    """Repository-relative posix paths of the files a clone would have (plus untracked, not ignored files)."""
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=repo, capture_output=True,
                             check=True, timeout=120).stdout.decode("utf-8", "replace")
        files = [p for p in out.split("\0") if p]
        return [p for p in files if (repo / p).is_file()]
    except (OSError, subprocess.SubprocessError):
        skip = {".git", "__pycache__", ".pytest_cache"}
        return [p.relative_to(repo).as_posix() for p in repo.rglob("*")
                if p.is_file() and not skip & set(p.relative_to(repo).parts)]


def make_copy(dst: Path, repo: Path = REPO) -> int:
    n = 0
    for rel in repo_files(repo):
        src, out = repo / rel, dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        n += 1
    return n


def remove_items(dst: Path, items: list) -> list:
    """Delete each removable item in the copy; returns [(path, existed_before, gone_after)]."""
    out = []
    for it in items:
        p = dst / str(it["path"]).rstrip("/")
        existed = p.exists() or _is_link(p)
        if p.is_dir() and not _is_link(p):
            _rmtree(p)
        elif existed:
            _unlink(p)
        out.append((it["path"], existed, not (p.exists() or _is_link(p))))
    return out


def check_leaks(dst: Path, items: list) -> list:
    """Problems found by the ``public_leak_check`` of each removable item in the public tree ``dst`` (empty = none)."""
    out = []
    for it in items:
        spec = it.get("public_leak_check")
        if not spec:
            continue
        root = dst / str(spec.get("root", "")).strip("/")
        if not root.is_dir():
            continue
        prefixes = tuple(spec.get("record_dir_prefixes") or ())
        texts = [str(t) for t in spec.get("forbidden_text") or ()]
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(dst).as_posix()
            if p.is_dir() and prefixes and p.parent.name == "records" and p.name.startswith(prefixes):
                out.append(f"{it['id']}: record directory {rel} of a private gate in the public tree")
            if p.is_file() and texts and p.suffix in (".json", ".jsonl"):      # records, shard lines, manifests
                try:
                    body = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                hit = [t for t in texts if t in body]
                if hit:
                    out.append(f"{it['id']}: {rel} names {hit}")
        man = spec.get("redacted_manifest") or {}
        mp = root / str(man.get("file", ""))
        if man and mp.is_file():
            try:
                doc = json.loads(mp.read_text(encoding="utf-8"))
            except ValueError as e:
                out.append(f"{it['id']}: {mp.relative_to(dst).as_posix()} unreadable ({e})")
                continue
            gp = tuple(man.get("gate_prefixes") or ())
            allowed = set(man.get("allowed_execution_keys") or ())
            for x in doc.get("executions") or []:
                if str(x.get("gate_id", "")).startswith(gp) and set(x) - allowed:
                    out.append(f"{it['id']}: manifest execution of {x.get('gate_id')} carries {sorted(set(x) - allowed)}")
            for gid, g in (doc.get("gates") or {}).items():
                if gid.startswith(gp):
                    for x in g.get("executions") or []:
                        if isinstance(x, dict) and set(x) - allowed:
                            out.append(f"{it['id']}: manifest gate {gid} execution carries {sorted(set(x) - allowed)}")
                    for k in ("first_complete_run", "verdict_run", "latest"):
                        b = g.get(k) or {}
                        if set(b) - {"outcome", "record_sha256", "imported", "flags"}:
                            out.append(f"{it['id']}: manifest gate {gid} {k} carries {sorted(set(b))}")
    return out


def mark_public_tree(dst: Path) -> bool:
    """Set ``release_tree: public`` in the copy's RELEASE_LICENSING.yaml (what a real public tree carries); True if
    the manifest now says so."""
    p = dst / "RELEASE_LICENSING.yaml"
    if not p.exists():
        return False
    with open(p, encoding="utf-8", newline="") as fh:
        text = fh.read()
    nl = "\r\n" if "\r\n" in text else "\n"         # keep the file's line ends (CRLF in a Windows checkout)
    new, n = re.subn(r"(?m)^release_tree:[^\r\n]*", "release_tree: public", text)
    if not n:
        new, n = re.subn(r"(?m)^(manifest_version:[^\r\n]*)", lambda m: m.group(1) + nl + "release_tree: public",
                         text, count=1)
    if not n:
        new = "release_tree: public" + nl + text
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(new)
    return (yaml.safe_load(new) or {}).get("release_tree") == "public"


def _junit_counts(xml_path: Path) -> dict:
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    c = Counter()
    reasons = Counter()
    for s in suites:
        for k in ("tests", "failures", "errors", "skipped"):
            c[k] += int(s.get(k, 0))
        for tc in s.iter("testcase"):
            sk = tc.find("skipped")
            if sk is not None:
                msg = (sk.get("message") or "").strip()
                msg = re.sub(r"(?:[A-Za-z]:)?[\\/][^ ]*[\\/]", "<path>/", msg)[:160]   # POSIX and Windows paths
                reasons[msg] += 1
    c["passed"] = c["tests"] - c["failures"] - c["errors"] - c["skipped"]
    return {"counts": dict(c), "skip_reasons": reasons.most_common()}


def release_testpaths(dst: Path) -> tuple:
    """(kept, removed): the root pytest testpaths of the copy's pyproject.toml that still exist, and those that went
    with a removed item (e.g. cases/benchmarks/zhu2021_pcmp/tests). pytest stops with 'file or directory not found'
    (exit 4, no test run) on a missing testpath, so the suite is given the kept ones explicitly."""
    text = (dst / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r"^testpaths\s*=\s*\[(.*?)\]", text, re.S | re.M)
    paths = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    return [p for p in paths if (dst / p).is_dir()], [p for p in paths if not (dst / p).is_dir()]


def run_suite(dst: Path, env: dict, pytest_args: list, timeout: float) -> dict:
    xml = dst.parent / "junit.xml"
    removed = []
    if not any(not a.startswith("-") for a in pytest_args):      # no explicit test path: the root testpaths that exist
        kept, removed = release_testpaths(dst)
        if removed:
            pytest_args = [*pytest_args, *kept]
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", f"--junitxml={xml}", *pytest_args]
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=dst, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    res = {"cmd": cmd[1:], "returncode": p.returncode, "wall_s": round(time.monotonic() - t0, 1),
           "tail": p.stdout.splitlines()[-30:], "testpaths_removed": removed}
    if xml.exists():
        res.update(_junit_counts(xml))
    res["bad"] = sorted({ln.split()[1] for ln in p.stdout.splitlines() if ln.startswith(("FAILED ", "ERROR "))})
    return res


def run_graceful(dst: Path, env: dict, tmp: Path) -> list:
    out = []
    for argv, ok in GRACEFUL:
        argv = [a.replace("{tmp}", str(tmp)) for a in argv]
        p = subprocess.run([sys.executable, "-m", "ies134", *argv], cwd=dst, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        tb = "Traceback (most recent call last)" in (p.stdout + p.stderr)
        msg = (p.stderr.strip().splitlines() or p.stdout.strip().splitlines() or [""])[-1][:200]
        out.append({"argv": argv, "returncode": p.returncode, "allowed": sorted(ok), "traceback": tb,
                    "ok": p.returncode in ok and not tb, "last_line": msg})
    return out


def simulate(workdir: Path | None = None, keep: bool = False, pytest_args: list | None = None,
             timeout: float = 3600.0, graceful: bool = True, tree_only: bool = False) -> dict:
    """Run the simulation in a new marked directory (see the module docstring); raises WorkdirError for an unsafe
    --workdir before anything is created or deleted."""
    manifest = load_manifest()
    items = removable_items(manifest)
    base, wdir, created = prepare_workdir(workdir)
    dst, tmp, root = base / "ai4r-ies134", base / "tmp", base / "empty_root"
    for d in (tmp, root):
        d.mkdir()
    rep = {"workdir": str(base), "manifest_items": len(manifest.get("items", [])), "removable": [it["path"] for it in items]}
    try:
        rep["files_copied"] = make_copy(dst)
        rem = remove_items(dst, items)
        rep["removed"] = [{"path": p, "existed": e, "gone": g} for p, e, g in rem]
        rep["leaks"] = check_leaks(dst, items)
        rep["release_tree_public"] = mark_public_tree(dst)
        if tree_only:
            rep["ok"] = bool(all(g for _p, _e, g in rem) and rep["release_tree_public"] and not rep["leaks"])
            rep["tree"] = str(dst)
            return rep
        env = {k: v for k, v in os.environ.items() if k not in CLEARED_ENV}
        env.update({"AI4R_ROOT": str(root), "TMPDIR": str(tmp), "TMP": str(tmp), "TEMP": str(tmp),
                    "PYTHONDONTWRITEBYTECODE": "1"})
        rep["suite"] = run_suite(dst, env, list(pytest_args or []), timeout)
        rep["graceful"] = run_graceful(dst, env, tmp) if graceful else []
        c = rep["suite"].get("counts", {})
        rep["ok"] = bool(all(g for _p, _e, g in rem) and rep["release_tree_public"] and not rep["leaks"]
                         and rep["suite"]["returncode"] == 0 and c.get("tests", 0) > 0
                         and c.get("failures", 1) == 0 and c.get("errors", 1) == 0
                         and all(g["ok"] for g in rep["graceful"]))
    finally:
        if not keep and not tree_only:
            rep["run_dir_removed"] = remove_run_dir(base)
            finish_workdir(wdir, created)
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python cases/public_release_sim.py", description=__doc__.splitlines()[0])
    ap.add_argument("--workdir", default=None,
                    help="parent of the run's own new directory (default: the system temp directory); created if "
                         "missing, else it must be empty or used by this tool before; never deleted while it holds "
                         "anything else")
    ap.add_argument("--keep", action="store_true", help="keep the run's directory (copy and JUnit file)")
    ap.add_argument("--json", default=None, help="write the summary to this JSON file")
    ap.add_argument("--pytest-args", default="", help="extra pytest arguments, e.g. \"-m 'not slow'\"")
    ap.add_argument("--no-graceful", action="store_true", help="skip the entry-point checks of step 5")
    ap.add_argument("--tree-only", action="store_true",
                    help="only build the public tree (steps 1-2) in a new directory inside --workdir (required) "
                         "and keep it; no tests")
    ap.add_argument("--timeout", type=float, default=3600.0)
    a = ap.parse_args(argv)
    import shlex
    if a.tree_only:
        if not a.workdir:
            ap.error("--tree-only needs --workdir")
        try:
            rep = simulate(a.workdir, True, tree_only=True)
        except WorkdirError as e:
            print(f"public_release_sim: {e}", file=sys.stderr)
            return 2
        print(f"public tree: {rep.get('tree')} (removed {sum(1 for r in rep.get('removed', []) if r['existed'])} of "
              f"{len(rep['removable'])} removable items; release_tree public: {rep.get('release_tree_public')})")
        for r in rep.get("leaks", []):
            print(f"  NOT OK leak: {r}")
        print("RESULT:", "PASS" if rep.get("ok") else "FAIL")
        return 0 if rep.get("ok") else 1
    try:
        rep = simulate(a.workdir, a.keep, shlex.split(a.pytest_args), a.timeout, not a.no_graceful)
    except WorkdirError as e:
        print(f"public_release_sim: {e}", file=sys.stderr)
        return 2
    c = rep.get("suite", {}).get("counts", {})
    print(f"public-release simulation: removed {sum(1 for r in rep.get('removed', []) if r['existed'])} of "
          f"{len(rep['removable'])} removable items; suite: {c.get('passed')} passed, {c.get('skipped')} skipped, "
          f"{c.get('failures')} failed, {c.get('errors')} errors ({rep.get('suite', {}).get('wall_s')} s)")
    for r in rep.get("suite", {}).get("bad", []):
        print(f"  NOT OK {r}")
    for r in rep.get("leaks", []):
        print(f"  NOT OK leak: {r}")
    for g in rep.get("graceful", []):
        print(f"  {'ok' if g['ok'] else 'NOT OK'} python -m ies134 {' '.join(g['argv'][:3])} ... -> rc {g['returncode']}"
              f"{' (traceback)' if g['traceback'] else ''}: {g['last_line']}")
    print("top skip reasons:")
    for msg, n in rep.get("suite", {}).get("skip_reasons", [])[:12]:
        print(f"  {n:4d}  {msg}")
    print("RESULT:", "PASS" if rep.get("ok") else "FAIL", f"(copy kept in {rep['workdir']})" if a.keep else "")
    if a.json:
        with open(a.json, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
