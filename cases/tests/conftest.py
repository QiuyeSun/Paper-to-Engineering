"""Root-suite glue (integration track): make `from conftest import x` resolve to the test module's OWN conftest.py.

With the default (prepend) import mode every conftest.py without an __init__.py is imported under the module name
`conftest`, and pytest loads all testpath conftests before collecting. A test module doing `from conftest import x`
(methods/vsi2019/tests) would therefore get whichever conftest pytest loaded last. When the root suite
runs, this file registers a small global plugin that points sys.modules["conftest"] at the conftest.py nearest to a
test module just before pytest imports that module. Running one package's tests on their own is unaffected.

CI selection markers (release track): the CI deselects `slow` and `server` and its Octave job selects `octave`
(markers registered in pyproject.toml). Server-only tests of every package state it in their skip reason, by the
convention "(Linux servers)", "(the servers)" or "(Linux server tool)", or they need data that only the compute
servers hold (IES134_WS / IES134_VEC workspaces, IESCORE_NPZ year data via the iescore `year_npz` fixture). A second
global plugin marks such tests `server`, and tests whose skip reason needs GNU Octave `octave`, so that the CI's
-m selection matches the tests' own guards. cases/tests/test_ci_selection.py checks the result.
"""
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def nearest_conftest(test_file: Path, stop: Path = REPO):
    """conftest.py in the test file's directory or the closest parent below `stop` (inclusive), else None."""
    d = Path(test_file).resolve().parent
    stop = Path(stop).resolve()
    while True:
        c = d / "conftest.py"
        if c.exists():
            return c
        if d == stop or d.parent == d:
            return None
        d = d.parent


class ConftestRouter:
    """Global plugin: before a test module is imported, sys.modules['conftest'] = its own conftest module."""

    def __init__(self, pluginmanager):
        self.pm = pluginmanager

    def module_for(self, conftest_path: Path):
        for p in self.pm.get_plugins():
            f = getattr(p, "__file__", None)
            if f and Path(f).resolve() == conftest_path:
                return p
        return None

    @pytest.hookimpl(tryfirst=True)
    def pytest_collectstart(self, collector):
        if not isinstance(collector, pytest.Module):
            return
        c = nearest_conftest(collector.path)
        mod = self.module_for(c.resolve()) if c else None
        if mod is not None:
            sys.modules["conftest"] = mod


# skip reasons that mark a test as server-only, and the fixtures that hold server-only data
SERVER_REASON = re.compile(r"\((?:Linux )?servers?\)|\(the servers\)|\bLinux server tool\b|\bIES134_WS\b|\bIES134_VEC\b"
                           r"|\bIESCORE_NPZ\b")
SERVER_FIXTURES = frozenset({"year_npz"})
# a guard that needs the real GNU Octave (not the POSIX stand-in script of the ref-v1 driver tests)
OCTAVE_REASON = re.compile(r"\bGNU Octave\b|\boctave not on PATH\b|\bOctave not ready\b|\bOctave \+ MATPOWER\b")


def ci_markers_for(item) -> set:
    """Markers ('server', 'octave') that the test's own guards imply and that it does not carry yet."""
    have = {m.name for m in item.iter_markers()}
    reasons = [str(m.kwargs.get("reason", "")) for m in item.iter_markers("skipif")]
    add = set()
    if "server" not in have and (any(SERVER_REASON.search(r) for r in reasons)
                                 or SERVER_FIXTURES & set(getattr(item, "fixturenames", ()))):
        add.add("server")
    if "octave" not in have and any(OCTAVE_REASON.search(r) for r in reasons):
        add.add("octave")
    return add


class CiMarkers:
    """Global plugin: add the implied CI markers before pytest's -m deselection runs."""

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        for item in items:
            for name in sorted(ci_markers_for(item)):
                item.add_marker(getattr(pytest.mark, name))


def pytest_configure(config):
    if not config.pluginmanager.has_plugin("ai4r-conftest-router"):
        config.pluginmanager.register(ConftestRouter(config.pluginmanager), "ai4r-conftest-router")
    if not config.pluginmanager.has_plugin("ai4r-ci-markers"):
        config.pluginmanager.register(CiMarkers(), "ai4r-ci-markers")
