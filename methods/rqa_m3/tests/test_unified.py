"""Run with PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=iescore:. pytest methods/rqa_m3/tests."""
from pathlib import Path
import numpy as np
import pytest
from iescore.thermal import ThermalNet, ThermalOptions, residual_vector, StateLayout, thermal_residuals, check_result
from methods.rqa_m3.unified_newton import Equations, make_solver


def ring(**kw):
    return ThermalNet(fn=[0,1,2,3,1,4], tn=[1,2,3,4,4,5], L_m=[300,500,400,600,700,200],
                      D_mm=[250,150,125,150,200,100], U=[.12,.15,.2,.15,.13,.25], slack=0,
                      phi=kw.pop('phi',[0,0,1.2,-.3,0,.7]), **kw)


@pytest.mark.parametrize('convention',['fixed','mix'])
@pytest.mark.parametrize('seed',range(4))
def test_analytic_jacobian_random_states(convention,seed):
    net=ring(load_return=convention,mass_factor=3.6*.278)
    eq=Equations(net)
    rng=np.random.default_rng(seed)
    x=eq.initial(ThermalOptions(),None)
    x[:eq.e]=rng.uniform(2,20,eq.e)*rng.choice([-1,1],eq.e)
    x[eq.b:eq.b+eq.n]=rng.uniform(100,120,eq.n)
    x[eq.b+eq.n:]=rng.uniform(60,75,eq.n)
    F,J=eq.evaluate(x)
    lay=StateLayout.of(net)
    ref=residual_vector(net,x,lay)
    # At no-inflow random states our explicit stagnancy pins differ from the
    # reference's excluded (NaN) rows; all defined equations must coincide.
    m,p,S,R=lay.unpack(x,net)
    rr=thermal_residuals(net,m,p,S,R,eq.na,eq.pa)
    valid=np.r_[np.ones(eq.b,bool),np.isfinite(rr['supply'][eq.nodes]),np.isfinite(rr['return'][eq.nodes])]
    np.testing.assert_allclose(F[valid],ref[valid],atol=1e-10)
    fd=np.empty((eq.size,eq.size))
    for j in range(eq.size):
        h=1e-5*max(1,abs(x[j]))
        xp,xm=x.copy(),x.copy();xp[j]+=h;xm[j]-=h
        fd[:,j]=(eq.evaluate(xp,False)-eq.evaluate(xm,False))/(2*h)
    np.testing.assert_allclose(J.toarray(),fd,rtol=2e-6,atol=2e-7)


@pytest.mark.parametrize('convention',['fixed','mix'])
def test_complete_residual(convention):
    net=ring(load_return=convention)
    res=make_solver().solve(net,ThermalOptions())
    assert res.converged,res.message
    assert check_result(net,res,tol_mass=1e-9,tol_law_rel=1e-9,tol_T=1e-9)['ok']
    rr=thermal_residuals(net,res.m,res.p,res.Ts,res.Tr,res.node_active,res.pipe_active)
    for name in ['continuity','supply','return']:
        assert np.nanmax(abs(rr[name]))<=1e-9


def test_demo_abc1_agrees_with_M2():
    from iescore.ies134 import load_legacy, build_case
    from iescore.system import solve_system
    from iescore.thermal import DecoupledNewtonSolver
    repo=Path(__file__).resolve().parents[3]
    raw=load_legacy(repo/'legacy'/'demo_mef')
    net=solve_system(build_case(raw=raw,abc=1,topology='DEMO'),'legacy').heat_net
    a=DecoupledNewtonSolver().solve(net,ThermalOptions())
    b=make_solver().solve(net,ThermalOptions())
    assert a.converged and b.converged
    for name in ['m','Ts','Tr']:
        np.testing.assert_allclose(getattr(a,name),getattr(b,name),rtol=0,atol=1e-9,equal_nan=True)
    assert abs(a.slack_exact-b.slack_exact)<=1e-9


@pytest.mark.parametrize('timestamp',['2019-01-07 05:15','2019-03-18 22:00','2019-12-10 16:00','2019-03-27 11:45'])
def test_dev_flow_transition_regressions(timestamp):
    # Input networks exported from phase-0 DEV jobs; no reference states stored.
    import json
    from iescore.thermal import solve_thermal
    doc=json.loads((Path(__file__).parent/'dev_networks.json').read_text())
    net=ThermalNet(**doc[timestamp])
    a=solve_thermal(net,ThermalOptions())
    b=make_solver().solve(net,ThermalOptions())
    assert a.converged and b.converged,b.message
    assert check_result(net,b,tol_mass=1e-9,tol_law_rel=1e-9,tol_T=1e-9)['ok']
    for key in ['m','Ts','Tr']:
        np.testing.assert_allclose(getattr(a,key),getattr(b,key),atol=1e-8,rtol=0,equal_nan=True)
    assert b.flags['linear_solves']==b.newton_iterations+1
    assert b.outer_iterations==b.newton_iterations


def test_small_signed_flow_jacobian():
    net=ring(load_return='mix',mass_factor=3.6*.278)
    eq=Equations(net)
    x=eq.initial(ThermalOptions(),None)
    x[:eq.e]=np.array([.001,-.02,.05,-.1,1.,-4.])
    x[eq.b:eq.b+eq.n]=np.linspace(104,119,eq.n)
    x[eq.b+eq.n:]=np.linspace(65,70,eq.n)
    _,J=eq.evaluate(x)
    for j in range(eq.e):
        h=2e-6*max(.01,abs(x[j]))
        xp,xm=x.copy(),x.copy();xp[j]+=h;xm[j]-=h
        fd=(eq.evaluate(xp,False)-eq.evaluate(xm,False))/(2*h)
        np.testing.assert_allclose(J.toarray()[:,j],fd,atol=3e-5,rtol=2e-5)
