"""S4/S5: closed forms vs implementation-independent definitions; printed formulas."""
import numpy as np
import pytest

from conftest import all_states
from vsi2019.reduced import (ABLATION, JR_closed, JR_generic, Jr_closed, Jr_eq35, Jr_eq40,
                             Jr_generic, M_coeffs, build_maps)


@pytest.fixture(scope='module')
def states(base, switched_states, reversal_state, meshed_state):
    return all_states(base, switched_states, reversal_state, meshed_state)


def rel(a, b):
    return np.linalg.norm(a - b) / np.linalg.norm(b)


@pytest.mark.parametrize('name', ['base', 'dS1.25', 'dS1.55', 'heat180_reversed', 'mendeley8'])
def test_S4_Jr(states, name):
    m, x = states[name]
    for kind in ('paper', 'exact'):
        J = m.jacobian(x, kind)
        Jg = Jr_generic(m, J)
        assert rel(Jr_closed(m, J)[0], Jg) < 1e-10
        assert rel(Jr_eq35(m, J), Jg) < 1e-10
        assert rel(Jr_eq40(m, J), Jg) < 1e-10
        # det J = det J11 * det Jr
        Jsub = np.delete(np.delete(J, np.r_[m.fs['Q']], 0), np.r_[m.xs['V']], 1)
        s1, l1 = np.linalg.slogdet(J); s2, l2 = np.linalg.slogdet(Jsub); s3, l3 = np.linalg.slogdet(Jg)
        assert s1 == s2 * s3 and abs(l1 - l2 - l3) < 1e-9


def test_S4_printed_eq40_dimension_error(base):
    m, x = base
    with pytest.raises(ValueError):
        Jr_eq40(m, m.jacobian(x, 'paper'), printed=True)


@pytest.mark.parametrize('name', ['base', 'dS1.25', 'dS1.55', 'heat180_reversed', 'mendeley8'])
@pytest.mark.parametrize('variant', list(ABLATION))
def test_S5_JR_closed_vs_generic_paperJ(states, name, variant):
    m, x = states[name]
    Jp = m.jacobian(x, 'paper')
    maps = build_maps(m, x, Jp, **ABLATION[variant])
    assert rel(JR_closed(m, Jp, maps), JR_generic(m, Jp, maps)) < 1e-10


def test_S5_printed_M4_dimension_error(base):
    m, x = base
    Jp = m.jacobian(x, 'paper')
    for v in ('printed_eq25', 'printed_eq37'):
        with pytest.raises(ValueError):
            M_coeffs(m, Jp, v)


def test_S5_closed_form_invalid_for_exact_J(base):
    """With the exact J (eq.18 zero blocks violated) the closed form no longer equals the
    generic definition when heat maps are active; with heat maps off it still does."""
    m, x = base
    Je = m.jacobian(x, 'exact')
    Jp = m.jacobian(x, 'paper')
    maps = build_maps(m, x, Jp, **ABLATION['b_heat_chainTr+'])
    assert rel(JR_closed(m, Je, maps), JR_generic(m, Je, maps)) > 1e-3
    maps0 = build_maps(m, x, Jp, **ABLATION['a_PQ_only'])
    assert rel(JR_closed(m, Je, maps0), JR_generic(m, Je, maps0)) < 1e-10


def test_gas_maps_have_no_effect_case1(base):
    """(J^-1)_{V,f} = 0 because J_PPi = J_QPi = 0: any gas map leaves J_R unchanged."""
    m, x = base
    Jp = m.jacobian(x, 'paper')
    Ji = np.linalg.inv(Jp)
    assert np.abs(Ji[m.xs['V'], m.fs['f']]).max() < 1e-12 * np.abs(Ji).max()
    a = JR_generic(m, Jp, build_maps(m, x, Jp, **ABLATION['a_PQ_only']))
    c = JR_generic(m, Jp, build_maps(m, x, Jp, **ABLATION['c_gas_literal']))
    assert rel(c, a) < 1e-12


def test_literal_heat_map_is_empty_case1(base):
    m, x = base
    Jp = m.jacobian(x, 'paper')
    mp = build_maps(m, x, Jp, **ABLATION['b_heat_literal'])
    assert not mp['phiP'].any() and not mp['TrP'].any()
