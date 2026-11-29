import importlib.util
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from vsi2019.case import DEFAULT_XLSX, MENDELEY_DOI  # noqa: E402
from vsi2019.drivers import make_case, loads_fig2, loads_fig3  # noqa: E402
from vsi2019.solver import solve_ies  # noqa: E402

_TESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '')


def _skip_reason():
    if DEFAULT_XLSX is None:
        return (f'Mendeley 9-6-7 data absent (CC BY-NC 3.0, doi:{MENDELEY_DOI}): '
                'set AI4R_MENDELEY_DIR to run the vsi2019 tests')
    if importlib.util.find_spec('openpyxl') is None:
        return 'openpyxl not installed (pip install openpyxl): the vsi2019 case builder reads the Mendeley workbook with it'
    return None


def pytest_collection_modifyitems(config, items):
    """Without the CC BY-NC Mendeley data (public clone) or without openpyxl (pip-only install) every vsi2019 test
    is skipped with a clear reason instead of erroring in the session fixtures.  This hook sees the items of the
    whole session (root run), so only the items under this directory are marked."""
    reason = _skip_reason()
    if reason is None:
        return
    skip = pytest.mark.skip(reason=reason)
    for it in items:
        if os.path.abspath(str(getattr(it, 'path', None) or it.fspath)).startswith(_TESTS):
            it.add_marker(skip)


@pytest.fixture(scope='session')
def case_a0():
    return make_case('A0')


@pytest.fixture(scope='session')
def base(case_a0):
    m, x, info = solve_ies(case_a0)
    return m, x


@pytest.fixture(scope='session')
def switched_states(case_a0):
    """Fig.2 continuation 0 -> 1.55 pu; returns {dS: (model, x)} incl. 7- and 8-PQ states."""
    out, prev, sw = {}, None, {}
    for dS in np.round(np.arange(0, 1.551, 0.05), 3):
        m, x, _ = solve_ies(case_a0, loads_fig2(dS), x_init=prev, switched=sw)
        prev, sw = (m, x), dict(m.switched)
        out[float(dS)] = (m, x)
    return out


@pytest.fixture(scope='session')
def reversal_state(case_a0):
    prev = None
    for d in range(0, 181, 20):
        m, x, _ = solve_ies(case_a0, loads_fig3(case_a0, d), x_init=prev)
        prev = (m, x)
    return prev


@pytest.fixture(scope='session')
def meshed_state():
    c = make_case('A7_mendeley8')
    m, x, _ = solve_ies(c)
    return m, x


def all_states(base, switched_states, reversal_state, meshed_state):
    return {'base': base, 'dS1.25': switched_states[1.25], 'dS1.55': switched_states[1.55],
            'heat180_reversed': reversal_state, 'mendeley8': meshed_state}
