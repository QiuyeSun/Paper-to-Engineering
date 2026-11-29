"""The benchmark guard, the synthetic benchmark tree and the git_commit stub of the paperflow.plot tests (conftest.py).

No test here reads the curated benchmark tree: the guard is exercised on a tree of the test's own, and on
cases/benchmarks/ only through its path and git verdicts, which judge a path under the tree without touching the file
system and a git command without running it.
"""
import os
import re
import shutil
import subprocess

import pytest

from paperflow_plot_testkit import BARRY_CASE, REPO  # noqa: E402

REDIRECTED = ("benchmark_files", "benchmark_hashes", "benchmark_markers")


def _tree(tmp_path):
    root = tmp_path / "bench"
    (root / "pub").mkdir(parents=True)
    (root / "priv").mkdir()
    (root / "pub" / "a.json").write_text("{}", encoding="utf-8")
    (root / "priv" / "b.json").write_text("{}", encoding="utf-8")
    return root


def test_guard_refuses_scans_reads_copies_and_writes_in_a_guarded_tree(benchmark_guard, tmp_path):
    g, root = benchmark_guard, _tree(tmp_path)
    with g.watching(root, readable=("pub",)):
        assert (root / "pub" / "a.json").read_text(encoding="utf-8") == "{}"     # a readable item
        assert os.listdir(root / "pub") == ["a.json"]
        with g.expected() as got:
            with pytest.raises(g.Refused):
                sorted(root.rglob("*"))                  # a scan is refused at the tree root, not swallowed by glob
            with pytest.raises(g.Refused):
                (root / "priv" / "b.json").read_bytes()
            with pytest.raises(g.Refused):
                os.listdir(root / "priv")
            with pytest.raises(g.Refused):
                shutil.copytree(root / "priv", tmp_path / "copy")
            with pytest.raises(g.Refused):
                (root / "priv" / "new.txt").write_text("x", encoding="utf-8")
        assert got == [("os.scandir", "bench", "."), ("open", "bench", "priv/b.json"),
                       ("os.listdir", "bench", "priv"), ("shutil.copytree", "bench", "priv"),
                       ("open", "bench", "priv/new.txt")]
    assert not (tmp_path / "copy").exists() and not (root / "priv" / "new.txt").exists()   # refused before the call
    assert sorted(p.name for p in root.rglob("*")) == ["a.json", "b.json", "priv", "pub"]   # not guarded any more


def test_guard_records_a_swallowed_refusal_and_follows_cwd_and_symlinks(benchmark_guard, tmp_path, monkeypatch):
    g, root = benchmark_guard, _tree(tmp_path)
    link = tmp_path / "link"
    try:
        link.symlink_to(root / "priv", target_is_directory=True)
    except (OSError, NotImplementedError):      # Windows without the symlink privilege
        link = None
    start = len(g.refused)
    with g.watching(root, readable=("pub",)):
        with g.expected() as got:
            try:
                (root / "priv" / "b.json").read_bytes()
            except Exception:                   # code that swallows the refusal does not hide it
                pass
            assert g.since(start) == [("open", "bench", "priv/b.json")]
            monkeypatch.chdir(root / "priv")
            with pytest.raises(g.Refused):
                open("b.json", "rb")            # a relative path is judged from the working directory
            monkeypatch.chdir(tmp_path)
            if link is not None:
                with pytest.raises(g.Refused):
                    (link / "b.json").read_bytes()          # outside as written, inside after resolving symlinks
    assert got[:2] == [("open", "bench", "priv/b.json")] * 2 and len(got) == (3 if link is not None else 2)
    assert g.since(start) == []                 # handed to the test by expected(): its teardown check stays clean


def test_guard_judges_the_real_benchmark_tree_by_path_only(benchmark_guard):
    g, bench = benchmark_guard, REPO / "cases" / "benchmarks"
    assert g.active
    assert g.verdict(bench) == ("cases/benchmarks", ".")
    assert g.verdict(bench / "some_case" / "case.json") == ("cases/benchmarks", "some_case/case.json")
    assert g.verdict(str(bench / "some_case").encode()) == ("cases/benchmarks", "some_case")
    assert g.verdict(BARRY_CASE) is None and g.verdict(BARRY_CASE.parent) is None
    assert g.verdict(REPO / "paperflow" / "plot" / "spec.py") is None and g.verdict(3) is None


def test_guard_judges_git_commands_by_what_they_scan(benchmark_guard, tmp_path):
    g, repo = benchmark_guard, str(REPO)
    whole = ("cases/benchmarks", ".")
    assert g.git_verdict(["git", "-C", repo, "status", "--porcelain", "--untracked-files=no"]) == whole  # git_commit
    assert g.git_verdict(["git", "-C", repo, "status", "--porcelain", "--", "paperflow/plot"]) is None    # render
    assert g.git_verdict(["git", "-C", repo, "rev-parse", "HEAD"]) is None
    assert g.git_verdict(["git", "--no-pager", "-C", repo, "log", "-1"]) is None
    assert g.git_verdict(["git", "status", "--short"], cwd=REPO / "cases") == whole
    assert g.git_verdict(["git", "-C", repo, "diff", "--", "cases/benchmarks/some_case"]) == ("cases/benchmarks",
                                                                                              "some_case")
    assert g.git_verdict(["git", "-C", repo, "diff", "--", "cases/benchmarks/barry_liu2016"]) is None
    assert g.git_verdict(["git", "-C", repo, "status", "--", ":(exclude)paperflow"]) == whole
    assert g.git_verdict(["git", "-C", repo, "status", "--"]) == whole
    assert g.git_verdict(["python3", "-c", "1"]) is None
    # Windows: the subprocess.Popen audit event carries the command line as one string (subprocess.list2cmdline)
    line = subprocess.list2cmdline
    assert g.git_verdict(line(["git", "-C", repo, "status", "--porcelain", "--untracked-files=no"])) == whole
    assert g.git_verdict(line(["git", "-C", repo, "rev-parse", "HEAD"])) is None
    assert g.git_verdict(line(["git", "-C", repo, "diff", "--", "cases/benchmarks/some_case"]).encode()) == (
        "cases/benchmarks", "some_case")
    assert g.git_verdict(line(["python3", "-c", "1"])) is None and g.git_verdict("") is None
    for argv in (["git", "-C", "C:\\a b\\c\\", "status"], ['x"y', "", "a\\\\b", 'c\\"d', "e f\t", "\\\\"]):
        assert g.split_cmdline(line(argv)) == argv
    root = _tree(tmp_path)
    with g.watching(root), g.expected() as got:
        with pytest.raises(g.Refused):                   # refused before the process starts (git not needed)
            subprocess.run(["git", "-C", str(tmp_path), "status", "--porcelain"], capture_output=True)
    assert got == [("subprocess.Popen", "bench", ".")]


@pytest.fixture(scope="module")
def context_in_module_setup(benchmark_guard):
    out = {"active": benchmark_guard.active}
    try:
        from paperflow.read import task as rt
        out["benchmark_files"] = sorted(p.name for p in rt.benchmark_files())
    except ModuleNotFoundError:
        pass
    try:
        from iesresults import env
        out["git_commit"] = env.git_commit()
    except ModuleNotFoundError:
        pass
    return out


def test_module_fixtures_run_in_the_context(context_in_module_setup):
    """The Barry adapter writes its packages in a module fixture: the context covers module fixtures too."""
    c = context_in_module_setup
    assert c["active"] and c.get("git_commit") is None
    assert c.get("benchmark_files", ["NOTICE.txt", "plotsyn_case07_paper.json"]) == ["NOTICE.txt",
                                                                                    "plotsyn_case07_paper.json"]


def test_packages_written_by_these_tests_record_no_code_version():
    env = pytest.importorskip("iesresults.env")
    assert env.git_commit() is None and env.environment_record()["code"] is None


def test_benchmark_helpers_default_to_the_synthetic_tree(synthetic_benchmarks):
    rt = pytest.importorskip("paperflow.read.task")
    files = rt.benchmark_files()
    assert files and all(synthetic_benchmarks in p.parents for p in files)
    assert sorted(rt.benchmark_hashes().values()) == ["plotsyn_case07/NOTICE.txt",
                                                      "plotsyn_case07/plotsyn_case07_paper.json"]
    m = rt.benchmark_markers()
    assert m[:len(rt.BENCHMARK_MARKERS)] == list(rt.BENCHMARK_MARKERS)
    assert {"plotsyn_case07", "plotsyn_case07_paper", "plotsyn-benchmark-case", "PLOTSYN-CASE-07", "PLOTSYN-G-02",
            "plotsyn_reference_v1"} <= set(m)
    assert {p.name for p in rt.benchmark_files(synthetic_benchmarks / "plotsyn_case07")} == {
        "NOTICE.txt", "plotsyn_case07_paper.json"}                      # an explicit directory still applies


def test_extract_reaches_benchmarks_only_through_the_redirected_helpers():
    """Every paperflow.read.task name extract.py uses is a redirected helper or BENCHMARK_DIR as a string (a forbidden
    string of the rollout audit)."""
    src = (REPO / "paperflow" / "plot" / "extract.py").read_text(encoding="utf-8")
    used = set(re.findall(r"\brt\.(\w+)", src))
    assert used <= set(REDIRECTED) | {"BENCHMARK_DIR"}, used
    assert src.count("rt.BENCHMARK_DIR") == src.count("str(rt.BENCHMARK_DIR)")


def test_child_processes_of_the_tests_need_no_guard():
    """The python -m paperflow.plot children run outside the guard: no module of paperflow.plot but extract.py imports
    paperflow.read, and render's git commands are rev-parse and a status limited to paperflow/plot (judged clean
    above)."""
    plot = REPO / "paperflow" / "plot"
    users = sorted(p.name for p in plot.glob("*.py")
                   if re.search(r"paperflow\.read\b|from \.\.read\b", p.read_text(encoding="utf-8")))
    assert users == ["extract.py"]
    gits = {p.name: re.findall(r"subprocess\.run\(\[(\"git\"[^\]]*)\]", p.read_text(encoding="utf-8"))
            for p in plot.glob("*.py")}
    assert {k: v for k, v in gits.items() if v} == {"render.py": [
        '"git", "-C", str(REPO), "rev-parse", "HEAD"',
        '"git", "-C", str(REPO), "status", "--porcelain", "--", "paperflow/plot"']}
