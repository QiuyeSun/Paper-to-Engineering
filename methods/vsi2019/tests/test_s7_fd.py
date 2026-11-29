"""S7: block-wise check of the analytic exact J against central differences and complex step."""
import numpy as np
import pytest

from conftest import all_states
from vsi2019.reduced import blocks

ROWS = ('P', 'Q', 'f', 'phi', 'Ts', 'Tr')
COLS = ('th', 'V', 'Pi', 'm', 'Ts', 'Tr')


def central_fd(m, x, rel=1e-7):
    J = np.zeros((m.nf, m.nx))
    for k in range(m.nx):
        h = rel * max(1.0, abs(x[k]))
        xp, xm = x.copy(), x.copy()
        xp[k] += h; xm[k] -= h
        J[:, k] = (m.residual(xp) - m.residual(xm)) / (2 * h)
    return J


def complex_step(m, x, h=1e-30):
    J = np.zeros((m.nf, m.nx))
    for k in range(m.nx):
        xc = x.astype(complex); xc[k] += 1j * h
        J[:, k] = m.residual(xc).imag / h
    return J


def blockwise(m, A, B):
    """relative Frobenius error per block (absolute if the reference block is ~0)."""
    out = {}
    for r in ROWS:
        for c in COLS:
            a, b = A[m.fs[r], m.xs[c]], B[m.fs[r], m.xs[c]]
            if a.size == 0:
                continue
            nb = np.linalg.norm(b)
            out[r + c] = (np.linalg.norm(a - b) / nb, nb) if nb > 1e-9 else (np.linalg.norm(a - b), nb)
    return out


@pytest.fixture(scope='module')
def states(base, switched_states, reversal_state, meshed_state):
    return all_states(base, switched_states, reversal_state, meshed_state)


@pytest.mark.parametrize('name', ['base', 'dS1.25', 'dS1.55', 'heat180_reversed', 'mendeley8'])
def test_exact_J_vs_central_fd(states, name):
    m, x = states[name]
    Ja = m.jacobian(x, 'exact')
    Jfd = central_fd(m, x)
    for blk, (err, nb) in blockwise(m, Ja, Jfd).items():
        assert err < 1e-6, (name, blk, err, nb)


@pytest.mark.parametrize('name', ['base', 'dS1.25', 'dS1.55', 'heat180_reversed', 'mendeley8'])
def test_exact_J_vs_complex_step(states, name):
    m, x = states[name]
    Ja = m.jacobian(x, 'exact')
    Jcs = complex_step(m, x)
    for blk, (err, nb) in blockwise(m, Ja, Jcs).items():
        assert err < 1e-10, (name, blk, err, nb)


@pytest.mark.parametrize('name', ['base', 'heat180_reversed', 'mendeley8'])
def test_paper_J_differs_only_in_registered_blocks(states, name):
    """Paper-structure J = exact J except the intentionally frozen terms (spec A-J1):
    dTs/dm, dTr/dm, J_(phi,sigma)Tr set to 0; mixing-weight derivatives of source Tr
    (rows dphi of sources and the EB entry of dP) frozen."""
    m, x = states[name]
    Jp, Je = m.jacobian(x, 'paper'), m.jacobian(x, 'exact')
    allowed = {'Tsm', 'Trm', 'phiTr', 'phim', 'Pm'}
    for r in ROWS:
        for c in COLS:
            d = np.abs(Jp[m.fs[r], m.xs[c]] - Je[m.fs[r], m.xs[c]])
            if d.size and (r + c) not in allowed:
                assert d.max() == 0.0, (name, r + c, d.max())
    Bp = blocks(m, Jp)
    for k in ('Tsm', 'Trm', 'phiTr'):
        assert np.all(Bp[k] == 0.0)
