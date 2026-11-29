"""The CI's -m selection matches the tests' own guards (release track, final review).

.github/workflows/ci.yml runs `-m "not slow and not server"` in the pure-Python job, `-m "server and not slow"` in its
Linux step and `-m "octave and not slow and not server"` in the Octave job. A test that only skips by itself where
its server tools or data are missing would otherwise be selected everywhere; cases/tests/conftest.py derives the
`server` and `octave` markers from the skip guards. These tests collect the root suite in a subprocess (about two
seconds) and check the markers each test ends up with.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

def _load_rules():
    """This directory's conftest.py (the marker rules) under a unique module name."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("ai4r_cases_conftest_rules", Path(__file__).resolve().parent /
                                                  "conftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_cases_conftest = _load_rules()

DUMP_PLUGIN = '''
import json, os
def pytest_collection_finish(session):
    out = {}
    for it in session.items:
        out[it.nodeid] = {"markers": sorted({m.name for m in it.iter_markers()}),
                          "reasons": [str(m.kwargs.get("reason", "")) for m in it.iter_markers("skipif")],
                          "fixtures": sorted(getattr(it, "fixturenames", ()))}
    with open(os.environ["AI4R_MARKS_OUT"], "w", encoding="utf-8") as fh:
        json.dump(out, fh)
'''


@pytest.fixture(scope="module")
def collected(tmp_path_factory):
    d = tmp_path_factory.mktemp("marks")
    (d / "ai4r_dump_marks.py").write_text(DUMP_PLUGIN, encoding="utf-8")
    out = d / "marks.json"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env.update(AI4R_MARKS_OUT=str(out), PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join([str(d)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])))
    # in a public-release copy a removed item can take its testpath with it (cases/benchmarks/zhu2021_pcmp/tests);
    # pytest refuses a missing testpath, so the existing ones are named explicitly then
    m = re.search(r"^testpaths\s*=\s*\[(.*?)\]", (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.S | re.M)
    paths = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    explicit = [t for t in paths if (REPO / t).is_dir()] if any(not (REPO / t).is_dir() for t in paths) else []
    p = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                        "-p", "ai4r_dump_marks", *explicit], cwd=REPO, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert p.returncode == 0 and out.exists(), p.stdout[-2000:] + p.stderr[-2000:]
    return json.loads(out.read_text(encoding="utf-8"))


def test_server_and_octave_markers_follow_the_skip_guards(collected):
    assert len(collected) > 100
    for nodeid, it in collected.items():
        server_guard = (any(_cases_conftest.SERVER_REASON.search(r) for r in it["reasons"])
                        or set(it["fixtures"]) & _cases_conftest.SERVER_FIXTURES)
        if server_guard:
            assert "server" in it["markers"], nodeid
        # a skip reason that speaks of servers in another wording must be caught by the rule (extend SERVER_REASON)
        if any(re.search(r"(?i)\bservers?\b", r) for r in it["reasons"]):
            assert "server" in it["markers"], (nodeid, it["reasons"])
        if any(_cases_conftest.OCTAVE_REASON.search(r) for r in it["reasons"]):
            assert "octave" in it["markers"], nodeid


def test_ci_selections_are_disjoint_and_cover_the_suite(collected):
    def sel(expr_ok):
        return {n for n, it in collected.items() if expr_ok(set(it["markers"]))}
    python_job = sel(lambda m: "slow" not in m and "server" not in m)
    linux_step = sel(lambda m: "server" in m and "slow" not in m)
    octave_job = sel(lambda m: "octave" in m and "slow" not in m and "server" not in m)
    slow = sel(lambda m: "slow" in m)
    assert python_job.isdisjoint(linux_step) and octave_job <= python_job
    assert python_job | linux_step | slow == set(collected)
    # known members: the opt-in full public-release run is slow; the jobrun/bubblewrap/year-data/workspace tests
    # are server tests; the ref-v1 Octave runs and the legacy Demo run are Octave tests
    names = {n.split("::", 1)[1] for n in slow}
    assert "test_public_release_layout_full_suite" in names
    assert any(n.startswith("ies134/research/tests/test_protocol.py::test_jobrun_slots") for n in linux_step)
    assert any(n.startswith("postprocess/tests/test_postprocess.py::") for n in linux_step)
    assert any(n.startswith("iescore/tests/") for n in linux_step)
    assert any(n.startswith("adapters/octave/ref_v1/tests/test_refv1_octave.py::") for n in octave_job)
    assert any(n.startswith("ies134/tests/test_run_legacy.py::") for n in octave_job)


def test_ci_workflow_uses_the_three_selections():
    wf = REPO / ".github" / "workflows" / "ci.yml"
    if not wf.exists():
        pytest.skip("no .github/ in this tree")
    text = wf.read_text(encoding="utf-8")
    for expr in ('-m "not slow and not server"', '-m "server and not slow"', '-m "octave and not slow and not server"'):
        assert expr in text, expr
