"""cases/public_release_sim.py never deletes data it did not create (release track, final review, high).

Before: `--workdir DIR` without --keep ended in shutil.rmtree(DIR), and an existing DIR/ai4r-ies134 was deleted at
the start, so `--workdir ~` or `--workdir .` removed user data. Now every run gets a new directory of its own with a
marker file; only such a marked run directory is ever removed, a non-empty foreign --workdir is refused, and the
workdir itself is removed only when the run created it and nothing but its marker is left.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_sim():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ai4r_public_release_sim_t", REPO / "cases" / "public_release_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def sim(monkeypatch):
    """The module with the expensive steps replaced: a two-file copy, no suite, no entry points."""
    mod = _load_sim()

    def tiny_copy(dst, repo=None):
        (dst / "legacy").mkdir(parents=True)
        (dst / "legacy" / "x.m").write_text("x\n", encoding="utf-8")
        (dst / "RELEASE_LICENSING.yaml").write_text("manifest_version: 1\nrelease_tree: private\nitems: []\n",
                                                    encoding="utf-8")
        ro = dst / "readonly.txt"
        ro.write_text("r\n", encoding="utf-8")
        ro.chmod(0o444)                                   # removal must cope with read-only files (Windows)
        return 3

    monkeypatch.setattr(mod, "make_copy", tiny_copy)
    monkeypatch.setattr(mod, "load_manifest", lambda path=None: {"items": [
        {"path": "legacy/", "removable_for_public_release": True}]})
    monkeypatch.setattr(mod, "run_suite", lambda dst, env, args, timeout: {
        "returncode": 0, "counts": {"tests": 1, "passed": 1, "failures": 0, "errors": 0, "skipped": 0}, "bad": []})
    monkeypatch.setattr(mod, "run_graceful", lambda dst, env, tmp: [])
    return mod


def _tree(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def test_non_empty_foreign_workdir_is_refused_and_untouched(sim, tmp_path):
    user = tmp_path / "home_like"
    (user / "ai4r-ies134").mkdir(parents=True)            # the name the old version deleted at the start
    (user / "ai4r-ies134" / "work.txt").write_text("precious\n", encoding="utf-8")
    (user / "notes.md").write_text("mine\n", encoding="utf-8")
    before = _tree(user)
    with pytest.raises(sim.WorkdirError, match="not empty"):
        sim.simulate(user, keep=False)
    with pytest.raises(sim.WorkdirError):
        sim.simulate(user, keep=False, tree_only=True)
    assert _tree(user) == before and sorted(os.listdir(user)) == ["ai4r-ies134", "notes.md"]


def test_workdir_that_is_a_file_or_inside_the_repository_is_refused(sim, tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("x\n", encoding="utf-8")
    with pytest.raises(sim.WorkdirError, match="not a directory"):
        sim.prepare_workdir(f)
    assert f.read_text(encoding="utf-8") == "x\n"
    for inside in (REPO, REPO / "cases", REPO / "no_such_dir_ai4r"):
        with pytest.raises(sim.WorkdirError, match="overlaps the repository"):
            sim.prepare_workdir(inside)
    assert not (REPO / "no_such_dir_ai4r").exists()


def test_new_workdir_is_created_used_and_removed_again(sim, tmp_path):
    w = tmp_path / "new" / "sim"
    rep = sim.simulate(w, keep=False)
    assert rep["ok"] and rep["run_dir_removed"] is True
    run = Path(rep["workdir"])
    assert run.parent == Path(os.path.realpath(w)) and run.name.startswith(sim.RUN_PREFIX)
    assert not w.exists() and (tmp_path / "new").is_dir()     # only what this run created is gone


def test_empty_workdir_is_used_and_left_as_found(sim, tmp_path):
    w = tmp_path / "empty"
    w.mkdir()
    rep = sim.simulate(w, keep=False)
    assert rep["ok"] and w.is_dir() and os.listdir(w) == []


def test_kept_runs_are_marked_and_a_reused_workdir_keeps_them(sim, tmp_path):
    w = tmp_path / "w"
    first = sim.simulate(w, keep=True)
    run1 = Path(first["workdir"])
    assert sim.marker_kind(run1) == "run" and sim.marker_kind(w) == "workdir"
    assert (run1 / "ai4r-ies134" / "readonly.txt").exists() and not (run1 / "ai4r-ies134" / "legacy").exists()
    tree = sim.simulate(w, keep=False, tree_only=True)         # the tree is kept, in another new directory
    run2 = Path(tree["tree"]).parent
    assert run2 != run1 and sim.marker_kind(run2) == "run" and Path(tree["tree"]).is_dir()
    third = sim.simulate(w, keep=False)
    assert third["run_dir_removed"] and not Path(third["workdir"]).exists()
    assert run1.is_dir() and run2.is_dir()                     # earlier kept runs untouched
    for r in (run1, run2):
        assert sim.remove_run_dir(r) and not r.exists()
    sim.finish_workdir(w, created=False)                       # only the marker left: dropped, directory kept
    assert w.is_dir() and os.listdir(w) == []


def test_remove_run_dir_refuses_everything_without_its_own_marker(sim, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "data.txt").write_text("d\n", encoding="utf-8")
    assert sim.remove_run_dir(plain) is False and (plain / "data.txt").exists()
    # a marker copied from another run directory names that directory, not this one
    real, _w, _c = sim.prepare_workdir(tmp_path / "w")
    copied = tmp_path / "copied"
    copied.mkdir()
    shutil.copy2(real / sim.MARKER, copied / sim.MARKER)
    (copied / "data.txt").write_text("d\n", encoding="utf-8")
    assert sim.marker_kind(copied) is None and sim.remove_run_dir(copied) is False and (copied / "data.txt").exists()
    # a workdir marker is not a run marker
    assert sim.marker_kind(tmp_path / "w") == "workdir" and sim.remove_run_dir(tmp_path / "w") is False
    # a malformed marker
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / sim.MARKER).write_text("not the magic line\n{}\n", encoding="utf-8")
    assert sim.remove_run_dir(bad) is False and bad.is_dir()
    if hasattr(os, "symlink"):
        try:
            link = tmp_path / "link_to_run"
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            link = None
        if link is not None:                                   # reached through a symbolic link: never removed
            assert sim.marker_kind(link) is None and sim.remove_run_dir(link) is False and real.is_dir()
            mlink = tmp_path / "marker_link"
            mlink.mkdir()
            os.symlink(real / sim.MARKER, mlink / sim.MARKER)
            assert sim.marker_kind(mlink) is None and sim.remove_run_dir(mlink) is False
    assert sim.remove_run_dir(real) is True and not real.exists()


def test_cli_refusal_exit_code_and_message(tmp_path):
    user = tmp_path / "busy"
    user.mkdir()
    (user / "keep.txt").write_text("k\n", encoding="utf-8")
    for extra in ([], ["--tree-only"]):
        p = subprocess.run([sys.executable, str(REPO / "cases" / "public_release_sim.py"), "--workdir", str(user),
                            *extra], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert p.returncode == 2, p.stdout + p.stderr
        assert "not empty" in p.stderr and "Traceback" not in p.stderr + p.stdout
    assert os.listdir(user) == ["keep.txt"]


def test_marker_records_kind_and_real_path(sim, tmp_path):
    run, w, created = sim.prepare_workdir(tmp_path / "m")
    assert created and w == Path(os.path.realpath(tmp_path / "m"))
    lines = (run / sim.MARKER).read_text(encoding="utf-8").splitlines()
    assert lines[0] == sim.MARKER_MAGIC
    info = json.loads(lines[1])
    assert info["kind"] == "run" and info["path"] == os.path.normcase(os.path.realpath(run))
    with pytest.raises(FileExistsError):                       # created exclusively, never overwritten
        sim.write_marker(run, "run")
    assert sim.remove_run_dir(run)
    sim.finish_workdir(w, created)
    assert not w.exists()


def test_mark_public_tree_keeps_crlf_line_ends(sim, tmp_path):
    """A Windows checkout (or a manifest written with CRLF) must still end up `release_tree: public`; before, the
    `$` of the pattern never matched before "\\r" and the inserted line left the old key in force."""
    m = tmp_path / "RELEASE_LICENSING.yaml"
    m.write_bytes(b"# head\r\nmanifest_version: 1\r\nrelease_tree: private\r\nitems: []\r\n")
    assert sim.mark_public_tree(tmp_path)
    assert m.read_bytes() == b"# head\r\nmanifest_version: 1\r\nrelease_tree: public\r\nitems: []\r\n"
    m.write_bytes(b"manifest_version: 1\r\nitems: []\r\n")                        # key missing: inserted
    assert sim.mark_public_tree(tmp_path)
    assert m.read_bytes() == b"manifest_version: 1\r\nrelease_tree: public\r\nitems: []\r\n"
    m.write_bytes(b"manifest_version: 1\nrelease_tree: private  # comment\nitems: []\n")
    assert sim.mark_public_tree(tmp_path)
    assert m.read_bytes() == b"manifest_version: 1\nrelease_tree: public\nitems: []\n"
    m.write_bytes(b"items: []\n")                                                   # no anchor line either
    assert sim.mark_public_tree(tmp_path) and m.read_bytes() == b"release_tree: public\nitems: []\n"


def test_read_only_files_and_directories_are_removed(sim, tmp_path):
    """Windows: the read-only attribute blocks deleting a file; POSIX: a write-protected directory blocks deleting
    its entries. Both occur in copies (shutil.copy2 keeps the mode) and inside removable items."""
    run, _w, _c = sim.prepare_workdir(tmp_path / "w")
    for base in (run / "ai4r-ies134" / "legacy", run / "other"):
        (base / "sub").mkdir(parents=True)
        for f in (base / "a.m", base / "sub" / "b.m"):
            f.write_text("x\n", encoding="utf-8")
            f.chmod(0o444)
        (base / "sub").chmod(0o555)
    res = sim.remove_items(run / "ai4r-ies134", [{"path": "legacy/"}])
    assert res == [("legacy/", True, True)] and not (run / "ai4r-ies134" / "legacy").exists()
    assert sim.remove_run_dir(run) is True and not run.exists()


def test_a_run_dir_that_cannot_be_emptied_keeps_its_marker(sim, tmp_path, monkeypatch):
    """The marker is removed last: if an entry cannot be deleted (Windows: a file still open elsewhere), the run
    directory stays recognisable and a later call removes it."""
    run, _w, _c = sim.prepare_workdir(tmp_path / "w")
    (run / "busy.txt").write_text("b\n", encoding="utf-8")
    (run / "tree").mkdir()
    (run / "tree" / "x").write_text("x\n", encoding="utf-8")
    real_unlink = sim._unlink

    def busy(p):
        if Path(p).name == "busy.txt":
            raise PermissionError(13, "in use", str(p))
        real_unlink(p)

    monkeypatch.setattr(sim, "_unlink", busy)
    monkeypatch.setattr(sim.time, "sleep", lambda s: None)
    assert sim.remove_run_dir(run) is False
    assert sorted(os.listdir(run)) == sorted([sim.MARKER, "busy.txt"]) and sim.marker_kind(run) == "run"
    monkeypatch.setattr(sim, "_unlink", real_unlink)
    assert sim.remove_run_dir(run) is True and not run.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="directory junctions are a Windows feature")
def test_a_windows_junction_to_a_run_dir_is_never_followed(sim, tmp_path):
    import _winapi
    run, _w, _c = sim.prepare_workdir(tmp_path / "w")
    (run / "data.txt").write_text("d\n", encoding="utf-8")
    junction = tmp_path / "junction"
    _winapi.CreateJunction(str(run), str(junction))
    assert sim.marker_kind(junction) is None and sim.remove_run_dir(junction) is False
    assert (run / "data.txt").exists() and sim.marker_kind(run) == "run"
    os.rmdir(junction)                                         # the junction only
    assert sim.remove_run_dir(run) is True and not run.exists()


def test_suite_runs_the_testpaths_left_after_removal(tmp_path):
    """A removable item that carries its own tests (cases/benchmarks/zhu2021_pcmp/tests) leaves a testpath that no longer
    exists in the release copy; pytest would stop with exit 4 and run nothing, so only the existing ones are passed."""
    mod = _load_sim()
    (tmp_path / "a" / "tests").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = [\n    "a/tests",\n'
                                             '    "gone/tests",\n]\n', encoding="utf-8")
    assert mod.release_testpaths(tmp_path) == (["a/tests"], ["gone/tests"])
