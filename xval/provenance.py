"""Provenance of an execution: the tree that ran (repository commit, the diff against it and the untracked files),
the environment (conda env, a hash of `conda list --explicit`, the repository's env fingerprint and lock match), the
host, and the code that computed the arrays.

Three sources for the tree:
  git    a git checkout (the Mac): HEAD, `git diff HEAD --binary` (stored next to the record) and the untracked,
         not ignored files with their sha256 (xval/results/ excluded: those are the harness's own outputs);
  stamp  a server snapshot without .git: the stamp written on the Mac by `python -m xval stamp` (HEAD, the diff, the
         untracked files and the sha256 of every file of the tree) and copied into the snapshot as .xval_stamp.json
         (or named by XVAL_STAMP); at every execution the snapshot's files are re-hashed against the stamp, and a
         missing or changed file makes the execution invalid;
  none   neither: the execution is logged but invalid (no repository commit, so rule R11 cannot be checked).
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import inspect
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .policy import REPO, rel_to

STAMP_NAME = ".xval_stamp.json"
STAMP_SCHEMA = "ai4r-s6-xval-stamp"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache"}
KNOWN_DISTS = ("numpy", "scipy", "PyYAML", "pytest", "tespy", "CoolProp", "SolUtil", "Solverz", "pandapower",
               "pandapipes", "pandas", "matpower", "oct2py", "networkx", "andes", "veragrid", "GridCalEngine")
PRESERVE_ENV = ("AI4R_S6_GATE_RUN", "IESCORE_D1_DIR", "IES134_DEMO_DIR", "AI4R_DATA", "OMP_NUM_THREADS",
                "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "PYTHONHASHSEED", "CONDA_DEFAULT_ENV", "CONDA_PREFIX")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_file(path, lf: bool = False) -> str:
    h = hashlib.sha256()
    if lf:
        h.update(Path(path).read_bytes().replace(b"\r\n", b"\n"))
        return h.hexdigest()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def files_digest(entries) -> str:
    """sha256 of sorted 'path\\0sha256\\n' lines (empty list: sha256 of b'')."""
    return hashlib.sha256("".join(f"{e['path']}\0{e['sha256']}\n" for e in sorted(entries, key=lambda e: e["path"]))
                          .encode("utf-8")).hexdigest()


def _run(cmd, cwd, timeout=120):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return None, repr(e).encode()
    return p.returncode, p.stdout if p.returncode == 0 else p.stderr


class Provenance:
    """Real provenance (git, conda, host). Tests use xval.testing.StubProvenance with the same methods."""

    def __init__(self, repo: Path = REPO, results_root: Path | None = None):
        self.repo = Path(repo)
        self.results_root = Path(results_root) if results_root else None
        self._env = None
        self._git_ok = None
        self._regcommit = {}
        self._interp = {}

    # ------------------------------------------------------------------ git
    def git(self, *args, timeout=120):
        rc, out = _run(["git", *args], self.repo, timeout)
        return out if rc == 0 else None

    def has_git(self) -> bool:
        if self._git_ok is None:
            self._git_ok = (self.repo / ".git").exists() and self.git("rev-parse", "HEAD") is not None
        return self._git_ok

    def _results_prefix(self):
        if self.results_root is None:
            return None
        rel = rel_to(self.results_root, self.repo)
        return None if rel.startswith("/") else rel.rstrip("/") + "/"

    def _excluded(self, rel: str) -> bool:
        pre = self._results_prefix()
        return (pre is not None and rel.startswith(pre)) or rel == STAMP_NAME

    def diff_args(self) -> list:
        """`git diff HEAD --binary` of the tree, the harness's own results tree excluded (once xval/results/ is
        tracked, appending to a shard must not change the diff of the tree that ran)."""
        args = ["diff", "HEAD", "--binary", "--", "."]
        pre = self._results_prefix()
        if pre:
            args.append(f":(exclude){pre.rstrip('/')}")
        return args

    def tree_from_git(self) -> tuple:
        """(state, diff bytes) of the git working tree."""
        commit = self.git("rev-parse", "HEAD").decode().strip()
        args = self.diff_args()
        diff = self.git(*args, timeout=300)
        if diff is None:
            raise RuntimeError(f"git {' '.join(args)} failed in {self.repo}")
        raw = self.git("ls-files", "--others", "--exclude-standard", "-z") or b""
        untracked = []
        for p in sorted(x for x in raw.decode("utf-8", "surrogateescape").split("\0") if x):
            f = self.repo / p
            if self._excluded(p) or not f.is_file():
                continue
            untracked.append({"path": p, "sha256": sha256_file(f), "bytes": f.stat().st_size})
        excl = [x for x in (self._results_prefix(),) if x]
        return ({"source": "git", "commit": commit, "commit_short": commit[:7], "dirty": bool(diff or untracked),
                 "diff_sha256": hashlib.sha256(diff).hexdigest(), "diff_bytes": len(diff),
                 "diff_command": "git " + " ".join(args),
                 "untracked": untracked, "untracked_sha256": files_digest(untracked),
                 "untracked_basis": "git ls-files --others --exclude-standard (results tree excluded); sha256 of the "
                                    "sorted lines 'path\\0sha256\\n'",
                 "excluded": excl}, diff)

    def make_stamp(self) -> dict:
        """The stamp of the current git working tree (run on the Mac before copying a snapshot to a server)."""
        if not self.has_git():
            raise RuntimeError("stamp needs a git checkout")
        state, diff = self.tree_from_git()
        raw = self.git("ls-files", "-co", "--exclude-standard", "-z") or b""
        tree = {}
        for p in sorted(x for x in raw.decode("utf-8", "surrogateescape").split("\0") if x):
            f = self.repo / p
            if not self._excluded(p) and f.is_file():
                tree[p] = sha256_file(f)
        state = {k: v for k, v in state.items() if k != "source"}
        return {"stamp_schema": STAMP_SCHEMA, "stamp_version": 1, "created_utc": utc_now(),
                "created_on": socket.gethostname(), "repo": state, "diff_b64": base64.b64encode(diff).decode(),
                "tree": tree, "tree_sha256": files_digest([{"path": k, "sha256": v} for k, v in tree.items()])}

    def find_stamp(self):
        p = os.environ.get("XVAL_STAMP")
        cand = Path(p) if p else self.repo / STAMP_NAME
        return cand if cand.is_file() else None

    def tree_from_stamp(self, path: Path) -> tuple:
        stamp = json.loads(Path(path).read_text(encoding="utf-8"))
        if stamp.get("stamp_schema") != STAMP_SCHEMA:
            raise ValueError(f"{path}: not an xval stamp")
        mismatch, missing = [], []
        for p, sha in stamp["tree"].items():
            f = self.repo / p
            if not f.is_file():
                missing.append(p)
            elif sha256_file(f) != sha:
                mismatch.append(p)
        extra = []
        known = set(stamp["tree"])
        for root, dirs, files in os.walk(self.repo):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                rel = Path(root, name).relative_to(self.repo).as_posix()
                if rel in known or self._excluded(rel) or not name.endswith(".py"):
                    continue
                extra.append({"path": rel, "sha256": sha256_file(Path(root, name))})
        diff = base64.b64decode(stamp.get("diff_b64", ""))
        state = dict(stamp["repo"])
        state.update({"source": "stamp", "stamp_file": str(path), "stamp_sha256": sha256_file(path),
                      "stamp_created_utc": stamp.get("created_utc"), "tree_sha256": stamp.get("tree_sha256"),
                      "tree_verified": not (mismatch or missing), "tree_mismatch": mismatch[:50],
                      "tree_missing": missing[:50], "n_tree_mismatch": len(mismatch), "n_tree_missing": len(missing),
                      "unstamped_py_files": extra[:50], "n_unstamped_py_files": len(extra)})
        if hashlib.sha256(diff).hexdigest() != state.get("diff_sha256"):
            state["tree_verified"] = False
            state["stamp_error"] = "the stamp's diff does not match its diff_sha256"
        return state, diff

    def repo_state(self) -> tuple:
        """(state dict, diff bytes or None, invalid reason or None)."""
        if self.has_git():
            try:
                state, diff = self.tree_from_git()
            except (RuntimeError, OSError) as e:
                return {"source": "git", "commit": None, "error": repr(e)}, None, f"git provenance failed: {e}"
            return state, diff, None
        stamp = self.find_stamp()
        if stamp is not None:
            try:
                state, diff = self.tree_from_stamp(stamp)
            except (OSError, ValueError, KeyError) as e:
                return {"source": "stamp", "stamp_file": str(stamp), "error": repr(e)}, None, \
                    f"unreadable snapshot stamp {stamp}: {e!r}"
            bad = None if state["tree_verified"] else (
                f"the snapshot differs from its stamp: {state['n_tree_mismatch']} changed, "
                f"{state['n_tree_missing']} missing file(s)" + (f"; {state['stamp_error']}" if "stamp_error" in state else ""))
            return state, diff, bad
        return {"source": "none", "commit": None}, None, \
            "no repository provenance: no git checkout and no snapshot stamp (python -m xval stamp, rule R11)"

    def is_ancestor(self, ancestor: str, commit: str):
        """True / False, or None when git cannot decide here (no checkout, unknown commit)."""
        if not (ancestor and commit) or not self.has_git():
            return None
        rc, _ = _run(["git", "merge-base", "--is-ancestor", ancestor, commit], self.repo)
        return True if rc == 0 else (False if rc == 1 else None)

    def registration_commit(self, policy_rel: str):
        """The commit that added a policy file (git log --diff-filter=A), or None without git."""
        if policy_rel not in self._regcommit:
            out = self.git("log", "--diff-filter=A", "--format=%H", "--", policy_rel) if self.has_git() else None
            lines = out.decode().split() if out else []
            self._regcommit[policy_rel] = lines[-1] if lines else None
        return self._regcommit[policy_rel]

    def head(self):
        out = self.git("rev-parse", "HEAD") if self.has_git() else None
        return out.decode().strip() if out else None

    # ------------------------------------------------------------------ environment and host
    def env_state(self) -> dict:
        if self._env is None:
            self._env = self._capture_env()
        return dict(self._env)

    def _conda_exe(self):
        cands = [os.environ.get("CONDA_EXE"), shutil.which("conda")]
        pre = Path(sys.prefix)
        if pre.parent.name == "envs":
            cands.append(str(pre.parent.parent / "bin" / "conda"))
        cands.append(str(pre / "bin" / "conda"))
        return next((c for c in cands if c and Path(c).is_file()), None)

    def _capture_env(self) -> dict:
        pre = Path(sys.prefix)
        if pre.parent.name == "envs":
            name = pre.name
        elif (pre / "conda-meta").is_dir():
            name = "base"
        else:
            name = None
        env = {"conda_env": name, "prefix": str(pre), "python": sys.version.split()[0],
               "executable": sys.executable, "CONDA_DEFAULT_ENV": os.environ.get("CONDA_DEFAULT_ENV")}
        exe = self._conda_exe()
        if exe and name:
            rc, out = _run([exe, "list", "--explicit", "-p", str(pre)], str(self.repo), timeout=180)
            if rc == 0:
                env["conda_list_explicit_sha256"] = hashlib.sha256(out).hexdigest()
                env["conda_list_explicit_lines"] = len([x for x in out.decode().splitlines() if x.strip()])
                env["conda_exe"] = exe
            else:
                env["conda_list_explicit_sha256"] = None
                env["conda_list_explicit_error"] = out.decode("utf-8", "replace")[-300:]
        else:
            env["conda_list_explicit_sha256"] = None
            env["conda_list_explicit_error"] = "no conda executable or not a conda prefix"
        rc, out = _run([sys.executable, "-m", "pip", "freeze"], str(self.repo), timeout=300)
        if rc == 0:
            env["pip_freeze_sha256"] = hashlib.sha256(out).hexdigest()
            env["pip_freeze_lines"] = len([x for x in out.decode("utf-8", "replace").splitlines() if x.strip()])
        else:
            env["pip_freeze_sha256"] = None
            env["pip_freeze_error"] = out.decode("utf-8", "replace")[-300:]
        env["pip_freeze_command"] = f"{sys.executable} -m pip freeze"
        env["fingerprint"] = self._fingerprint()
        env["distributions"] = self._dists()
        env["variables"] = {k: os.environ.get(k) for k in PRESERVE_ENV if os.environ.get(k) is not None}
        return env

    def interpreter_identity(self, executable: str) -> dict:
        """Decision D7: the environment of an external interpreter: its prefix and conda env name, the sha256 (and line
        count) of `conda list -p <prefix> --explicit` and of `<python> -m pip freeze` (the commands the S6a-2b heat
        verifier used), cached per interpreter for the process."""
        exe = str(executable)
        if exe in self._interp:
            return dict(self._interp[exe])
        p = Path(exe)
        out = {"executable": exe}
        if not p.is_file():
            out["error"] = "interpreter not found on this host"
            self._interp[exe] = out
            return dict(out)
        pre = p.parent.parent
        out.update(prefix=str(pre), conda_env=(pre.name if pre.parent.name == "envs" else
                                               ("base" if (pre / "conda-meta").is_dir() else None)))
        rc, fr = _run([exe, "-m", "pip", "freeze"], str(pre), timeout=300)
        if rc == 0:
            out["pip_freeze_sha256"] = hashlib.sha256(fr).hexdigest()
            out["pip_freeze_lines"] = len([x for x in fr.decode("utf-8", "replace").splitlines() if x.strip()])
        else:
            out["pip_freeze_sha256"] = None
            out["pip_freeze_error"] = fr.decode("utf-8", "replace")[-300:]
        out["pip_freeze_command"] = f"{exe} -m pip freeze"
        conda = None
        if (pre / "conda-meta").is_dir():
            root = pre.parent.parent if pre.parent.name == "envs" else pre
            conda = next((str(c) for c in (root / "bin" / "conda", root / "condabin" / "conda") if c.is_file()), None) \
                or self._conda_exe()
        if conda:
            rc, ex = _run([conda, "list", "-p", str(pre), "--explicit"], str(pre), timeout=300)
            if rc == 0:
                out["conda_list_explicit_sha256"] = hashlib.sha256(ex).hexdigest()
                out["conda_list_explicit_lines"] = len([x for x in ex.decode("utf-8", "replace").splitlines()
                                                        if x.strip()])
            else:
                out["conda_list_explicit_sha256"] = None
                out["conda_list_explicit_error"] = ex.decode("utf-8", "replace")[-300:]
            out["conda_list_command"] = f"{conda} list -p {pre} --explicit"
        else:
            out["conda_list_explicit_sha256"] = None
            out["conda_list_explicit_error"] = "not a conda prefix or no conda executable"
        self._interp[exe] = out
        return dict(out)

    def _fingerprint(self) -> dict:
        """ies134/envinfo.py env_fingerprint(): content hash of the env and the lock profile it matches (env/locks)."""
        path = self.repo / "ies134" / "envinfo.py"
        if not path.exists():
            return {"error": "ies134/envinfo.py not found"}
        try:
            spec = importlib.util.spec_from_file_location("xval_envinfo", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.env_fingerprint()
        except Exception as e:  # noqa: BLE001 - provenance capture must never abort an execution
            return {"error": repr(e)}

    @staticmethod
    def _dists() -> dict:
        import importlib.metadata as md
        out = {}
        for d in KNOWN_DISTS:
            try:
                out[d] = md.version(d)
            except md.PackageNotFoundError:
                continue
        return out

    def host_state(self) -> dict:
        return {"hostname": socket.gethostname(), "alias": os.environ.get("XVAL_HOST") or socket.gethostname(),
                "platform": platform.platform(), "machine": platform.machine(), "cpu_count": os.cpu_count()}

    def iescore_version(self):
        init = self.repo / "iescore" / "iescore" / "__init__.py"
        if init.exists():
            for line in init.read_text(encoding="utf-8").splitlines():
                if line.startswith("__version__"):
                    return line.split("=", 1)[1].strip().strip("'\"")
        return None


def code_identity(fn, repo: Path) -> dict:
    """Where a compute function and the running script live, with the sha256 of each file."""
    out = {"qualname": getattr(fn, "__qualname__", repr(fn)), "module": getattr(fn, "__module__", None)}
    try:
        src = inspect.getsourcefile(fn)
    except TypeError:
        src = None
    if src and Path(src).is_file():
        out["file"] = rel_to(Path(src), repo)
        out["sha256"] = sha256_file(src)
    main = sys.modules.get("__main__")
    mf = getattr(main, "__file__", None)
    if mf and Path(mf).is_file():
        out["main_script"] = rel_to(Path(mf), repo)
        out["main_script_sha256"] = sha256_file(mf)
    return out


def harness_identity() -> dict:
    """sha256 of the harness's own source files (xval/*.py)."""
    here = Path(__file__).resolve().parent
    entries = [{"path": p.name, "sha256": sha256_file(p)} for p in sorted(here.glob("*.py"))]
    return {"files_sha256": files_digest(entries), "files": len(entries)}
