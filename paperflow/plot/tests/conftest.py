"""paperflow.plot tests: no test reads the curated benchmark tree beyond the Barry case (cases/benchmarks/barry_liu2016).

Two routes reached every curated benchmark file, the private items included (RELEASE_LICENSING.yaml), when this
directory's tests ran in a full checkout:

* the figure-spec harness compares every sandbox it builds with the curated benchmark files (extract.build_task ->
  leak_check; probe_checks and run_agent with Codex) through paperflow.read.task.benchmark_files, benchmark_hashes
  and benchmark_markers, whose default directory is cases/benchmarks/ (they list, read and hash every file);
* a package written without an environment record (the Barry adapter) records the code version from
  iesresults.env.git_commit, a whole-checkout `git status`, which stats every tracked file.

These tests need synthetic data and the Barry case file (paperflow_plot_testkit.BARRY_CASE) only.  While a test of
this directory is collected (its module imported), set up, run or torn down, including its module fixtures:

* the three helpers default to a made-up benchmark tree (write_synthetic_benchmarks: one case directory, a JSON case
  file with made-up ids, a NOTICE.txt; removed at the end of the session), so a build's leak check compares against
  it; a test that needs its path requests the ``synthetic_benchmarks`` fixture;
* iesresults.env.git_commit returns None: packages written by these tests record no code version;
* the benchmark guard (an audit hook, sys.addaudithook) refuses an open, directory listing, copy or removal of a path
  under cases/benchmarks/ outside READABLE_BENCHMARKS, and a git command that would scan it (any subcommand but the
  object-database ones, over its pathspecs after '--', or else the directory it runs in), by raising
  BenchmarkAccessRefused before the file system is touched or the process starts (a RuntimeError: pathlib's glob
  swallows a PermissionError).  Each refusal is recorded; a test with a recorded refusal fails at teardown and a
  module with one fails to collect, also when the code under test swallowed the exception.  A path is judged as
  written (made absolute) and, when that is outside the tree, after resolving symlinks.

Everything is undone after each test.  An audit hook cannot be removed: in a root run it stays installed for the rest
of the process but acts only during this directory's tests.  Child processes (python -m paperflow.plot, the sandbox
checker) are not guarded; no module of paperflow.plot except extract.py imports paperflow.read, and render's git
commands are rev-parse and a status limited to paperflow/plot (test_plot_benchmark_guard.py checks both).
"""
import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BENCHMARK_DIR = REPO / "cases" / "benchmarks"
READABLE_BENCHMARKS = ("barry_liu2016",)      # paperflow_plot_testkit.BARRY_CASE (the Barry adapter and tests)
REDIRECTED = ("benchmark_files", "benchmark_hashes", "benchmark_markers")
# audit events (PEP 578 table) that name file-system paths -> positions of the path arguments; "open" covers
# builtins.open, io.open and os.open; glob and os.walk list directories through os.scandir
PATH_EVENTS = {"open": (0,), "os.listdir": (0,), "os.scandir": (0,), "os.remove": (0,), "os.rmdir": (0,),
               "os.mkdir": (0,), "os.truncate": (0,), "os.chmod": (0,), "os.chown": (0,), "os.utime": (0,),
               "os.rename": (0, 1), "os.symlink": (0, 1), "os.link": (0, 1), "shutil.copyfile": (0, 1),
               "shutil.copymode": (0, 1), "shutil.copystat": (0, 1), "shutil.copytree": (0, 1),
               "shutil.move": (0, 1), "shutil.rmtree": (0,), "shutil.make_archive": (0, 2, 3),
               "shutil.unpack_archive": (0, 1)}
# git subcommands that read the object database or settings only, never the work tree
GIT_NO_WORKTREE = frozenset({"rev-parse", "log", "show", "cat-file", "ls-tree", "rev-list", "config", "version",
                             "--version"})
GIT_OPTS_WITH_VALUE = frozenset({"-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"})
# a made-up benchmark case (no real case's ids or names)
SYNTHETIC_CASE = {"format": "plotsyn-benchmark-case", "case_id": "PLOTSYN-CASE-07",
                  "gate_ids": ["PLOTSYN-G-01", "PLOTSYN-G-02"], "reference": "plotsyn_reference_v1"}


class BenchmarkAccessRefused(RuntimeError):
    """A paperflow.plot test reached a curated benchmark file it may not read."""


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _path_arg(a, listing: bool = False):
    if a is None:
        return "." if listing else None
    if isinstance(a, int):                      # a file descriptor: opened earlier, judged then
        return None
    try:
        a = os.fspath(a)
    except TypeError:
        return None
    return os.fsdecode(a) if isinstance(a, bytes) else a


def _on_sys_path(p) -> bool:
    """A directory on sys.path: in a root run pytest puts every test directory there (cases/benchmarks/*/tests too),
    and importing a module that is not installed lists each entry; a listing yields names only."""
    if p is None:
        return False
    q = _norm(p)
    return any(isinstance(e, str) and _norm(e or ".") == q for e in sys.path)


def _under(p: str, root: str) -> bool:
    return p.startswith(root.rstrip(os.sep) + os.sep)


def _split_cmdline(s: str) -> list:
    """The argv of a Windows command line by the C runtime's rules, which subprocess.list2cmdline quotes for: on
    Windows the subprocess.Popen audit event carries the arguments as that one string, on POSIX as the list.  White
    space outside double quotes separates arguments; 2n backslashes before a quote are n backslashes and the quote
    toggles quoting, 2n+1 are n backslashes and a literal quote; other backslashes are literal."""
    out, cur, word, quoted, i = [], [], False, False, 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            n = len(s) - i - len(s[i:].lstrip("\\"))
            i += n
            if i < len(s) and s[i] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    i += 1
            else:
                cur.append("\\" * n)
            word = True
        elif c == '"':
            quoted, word, i = not quoted, True, i + 1
        elif c in " \t" and not quoted:
            if word:
                out.append("".join(cur))
            cur, word, i = [], False, i + 1
        else:
            cur.append(c)
            word, i = True, i + 1
    if word:
        out.append("".join(cur))
    return out


class BenchmarkGuard:
    """Refuses file-system access to guarded trees while active (see the module docstring)."""

    Refused = BenchmarkAccessRefused
    split_cmdline = staticmethod(_split_cmdline)

    def __init__(self, root, readable=(), label=None):
        self.active = False
        self.refused = []                       # (event, tree label, path relative to the tree root)
        self.item_start = 0
        self._trees = [self._tree(root, readable, label)]
        self._local = threading.local()

    @staticmethod
    def _tree(root, readable, label):
        root = Path(root)
        roots = {_norm(str(root)), os.path.normcase(os.path.realpath(str(root)))}
        if label is None:
            try:
                label = root.resolve().relative_to(REPO.resolve()).as_posix()
            except ValueError:
                label = root.name
        return label, frozenset(roots), frozenset(os.path.normcase(r) for r in readable)

    def _match(self, p: str):
        for label, roots, readable in self._trees:
            for root in roots:
                if p == root:
                    return label, "."
                if _under(p, root):
                    rel = p[len(root.rstrip(os.sep)) + 1:]
                    if rel.split(os.sep, 1)[0] in readable:
                        return None
                    return label, rel.replace(os.sep, "/")
        return None

    def verdict(self, path):
        """None when the path may be used, else (tree label, path relative to the tree root).  A path under a tree is
        judged by its absolute spelling, without touching the file system."""
        s = _path_arg(path)
        if s is None:
            return None
        p = _norm(s)
        if any(p == r or _under(p, r) for _, roots, _ in self._trees for r in roots):
            return self._match(p)
        try:
            real = os.path.normcase(os.path.realpath(s))
        except (OSError, ValueError):
            return None
        return self._match(real) if real != p else None

    def git_verdict(self, argv, cwd=None):
        """None when the git command scans no guarded tree, else (tree label, path relative to the tree root).  A
        subcommand outside GIT_NO_WORKTREE scans its pathspecs after '--' or, with none, the directory it runs in
        (-C, else cwd); a pathspec with magic (':(exclude)...') counts as that whole directory.  A command line given
        as one string (the Windows form of the audit event) is split first (split_cmdline)."""
        if isinstance(argv, bytes):
            argv = os.fsdecode(argv)
        if isinstance(argv, str):
            argv = _split_cmdline(argv)
        if not argv:
            return None
        argv = [_path_arg(a) or "" for a in argv]
        if os.path.basename(argv[0]).lower() not in ("git", "git.exe"):
            return None
        base, i = _path_arg(cwd) or os.getcwd(), 1
        while i < len(argv) and argv[i].startswith("-") and argv[i] not in GIT_NO_WORKTREE:
            if argv[i] == "-C" and i + 1 < len(argv):
                base = os.path.join(base, argv[i + 1])
            i += 2 if (argv[i] == "-C" or argv[i] in GIT_OPTS_WITH_VALUE) else 1
        if i >= len(argv) or argv[i] in GIT_NO_WORKTREE:
            return None
        rest = argv[i + 1:]
        specs = rest[rest.index("--") + 1:] if "--" in rest else ["."]
        for s in specs or ["."]:
            p = _norm(os.path.join(base, "." if s.startswith(":") else s))
            hit = self._match(p)
            if hit is None:
                hit = next(((label, ".") for label, roots, _ in self._trees for r in roots if _under(r, p)), None)
            if hit is not None:
                return hit
        return None

    def hook(self, event, args):
        if not self.active or getattr(self._local, "busy", False):
            return
        if event not in PATH_EVENTS and event != "subprocess.Popen":
            return
        self._local.busy = True
        try:
            if event == "subprocess.Popen":         # (executable, args, cwd, env)
                hits = [self.git_verdict(args[1], args[2] if len(args) > 2 else None)]
            else:
                listing = event in ("os.listdir", "os.scandir")
                if listing and _on_sys_path(_path_arg(args[0], listing)):
                    return                          # the import system lists sys.path entries (names only)
                hits = [self.verdict(_path_arg(args[i], listing)) for i in PATH_EVENTS[event] if i < len(args)]
            hit = next((h for h in hits if h is not None), None)
            if hit is not None:
                self.refused.append((event,) + hit)
                raise BenchmarkAccessRefused(
                    f"{event} of {hit[0]}/{hit[1]}: the paperflow.plot tests read no curated benchmark file outside "
                    f"{', '.join(sorted(self._trees[0][2])) or 'none'} (paperflow/plot/tests/conftest.py)")
        finally:
            self._local.busy = False

    @contextmanager
    def watching(self, root, readable=(), label=None):
        """Also guard a tree of the test's own while the block runs (the guard's own tests)."""
        t = self._tree(root, readable, label)
        self._trees.append(t)
        try:
            yield self
        finally:
            self._trees.remove(t)

    @contextmanager
    def expected(self):
        """Refusals recorded inside the block are the test's own doing: handed to it in the yielded list, not failed."""
        start, got = len(self.refused), []
        try:
            yield got
        finally:
            got.extend(self.refused[start:])
            del self.refused[start:]

    def since(self, start: int) -> list:
        return list(self.refused[start:])


GUARD = BenchmarkGuard(BENCHMARK_DIR, READABLE_BENCHMARKS, label="cases/benchmarks")
sys.addaudithook(GUARD.hook)
_SYNTHETIC = {"dir": None}


def write_synthetic_benchmarks(d: Path) -> Path:
    """A made-up benchmark tree: one case directory with a JSON case file and a NOTICE.txt."""
    case = Path(d) / "plotsyn_case07"
    case.mkdir(parents=True, exist_ok=True)
    (case / "plotsyn_case07_paper.json").write_text(json.dumps(SYNTHETIC_CASE, indent=1), encoding="utf-8")
    (case / "NOTICE.txt").write_text("Made-up benchmark tree of the paperflow.plot tests (no real case).\n",
                                     encoding="utf-8")
    return Path(d)


def _synthetic_dir() -> Path:
    if _SYNTHETIC["dir"] is None:
        _SYNTHETIC["dir"] = write_synthetic_benchmarks(Path(tempfile.mkdtemp(prefix="paperflow_plot_benchmarks_")))
    return _SYNTHETIC["dir"]


def _defaulting(fn, default: Path):
    def call(bench=default):
        return fn(bench)
    call.__name__, call.__doc__ = fn.__name__, f"{fn.__name__} with the synthetic benchmark tree as its default"
    return call


def _no_git_commit(repo=None):
    return None


def _optional(module: str, names: tuple):
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name not in names:
            raise
        return None


@contextmanager
def plot_test_context():
    """The redirected helpers, the git_commit stub and the active guard (restored on exit)."""
    bench, undo = _synthetic_dir(), []
    rt = _optional("paperflow.read.task", ("paperflow", "paperflow.read", "paperflow.read.task"))
    env = _optional("iesresults.env", ("iesresults", "iesresults.env"))
    try:
        if rt is not None:
            for name in REDIRECTED:
                undo.append((rt, name, getattr(rt, name)))
                setattr(rt, name, _defaulting(getattr(rt, name), bench))
        if env is not None:
            undo.append((env, "git_commit", env.git_commit))
            env.git_commit = _no_git_commit
        GUARD.active = True
        yield bench
    finally:
        GUARD.active = False
        for mod, name, fn in reversed(undo):
            setattr(mod, name, fn)


def _ours(node) -> bool:
    p = getattr(node, "path", None)
    p = Path(str(p if p is not None else node.fspath))
    try:
        p.resolve().relative_to(HERE)
    except ValueError:
        return False
    return True


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """A test of this directory runs its whole protocol (module fixtures' setup and teardown too) in the context."""
    if not _ours(item):
        yield
        return
    GUARD.item_start = len(GUARD.refused)
    with plot_test_context():
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    """A test module of this directory is imported in the context; a refusal it swallowed is a collection error."""
    if not (isinstance(collector, pytest.Module) and _ours(collector)):
        yield
        return
    start = len(GUARD.refused)
    with plot_test_context():
        outcome = yield
    bad = GUARD.since(start)
    rep = outcome.get_result() if bad else None
    if rep is not None and rep.outcome != "failed":
        rep.outcome, rep.result = "failed", []
        rep.longrepr = f"importing the module reached the curated benchmark tree (refused, swallowed): {bad}"


def pytest_sessionfinish(session):
    d, _SYNTHETIC["dir"] = _SYNTHETIC["dir"], None
    if d is not None:
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope="session")
def benchmark_guard():
    """The guard object (session scope, so that module fixtures can use it too)."""
    return GUARD


@pytest.fixture()
def synthetic_benchmarks():
    """The synthetic benchmark tree paperflow.read.task's helpers default to during this directory's tests."""
    return _synthetic_dir()


@pytest.fixture(autouse=True)
def _benchmark_guard_check():
    start = GUARD.item_start
    yield
    bad = GUARD.since(start)
    if bad:
        pytest.fail(f"the test reached the curated benchmark tree (refused, possibly swallowed): {bad}",
                    pytrace=False)
