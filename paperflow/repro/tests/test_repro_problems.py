"""WP2: trusted problems - electric_polar (numpy port, bitwise vs iescore), heat_iescore (canonical F, M3 J), carrier
solves (M2 tight heat, tight-floor electric with the zero-iteration rebuild), the CanonicalState maps, the phase-2/3
stubs, and the factory contract under the job driver's guard.

Networks: toy_3carrier (iescore examples, project data), case9 (iescore examples, MATPOWER data), the IES134 electric,
heat and cold networks (legacy Demo files) and the Barry Island case of Liu 2016 (CC BY, cases/benchmarks/barry_liu2016,
through the Barry adapter's network builders).  case9, legacy/ and the Barry file are removable for a public release
(RELEASE_LICENSING.yaml): the tests that need them skip when they are absent.  Nothing is written outside tmp_path;
no network, no Codex.
"""
from __future__ import annotations

import ast
import dataclasses
import functools
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy.sparse as sp

from paperflow.repro import api
from paperflow.repro import problems as P
from paperflow.repro import schema as S
from paperflow.repro.api import library as L
from paperflow.repro.problems import ports_np
from paperflow.repro.problems.ports_np import electric as PE

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PORTS_DIR = REPO / "paperflow" / "repro" / "problems" / "ports_np"
EXAMPLES = REPO / "iescore" / "iescore" / "examples"

sys.modules.setdefault("ai4r_method_api", api)          # one API module under both names, as the driver makes it

from paperflow.repro.problems import carriers as C  # noqa: E402
from paperflow.repro.problems import electric_polar as EP  # noqa: E402
from paperflow.repro.problems import heat_iescore as H  # noqa: E402
from paperflow.repro.problems import netdoc as ND  # noqa: E402
from paperflow.repro.problems import state_maps as SM  # noqa: E402
from iescore import electric as E  # noqa: E402
from iescore import ies134  # noqa: E402
from iescore import thermal as T  # noqa: E402
from iescore.jsoncase import load_json  # noqa: E402
from iescore.system import SolveOptions, solve_system  # noqa: E402

HAS_LEGACY = ies134.legacy_available()
needs_legacy = pytest.mark.skipif(not HAS_LEGACY, reason="legacy/demo_mef (IES134 Demo files) not present")
CASE9 = EXAMPLES / "case9_electric.json"
needs_case9 = pytest.mark.skipif(not CASE9.is_file(), reason="case9 example absent (public-release tree)")
BARRY_FILE = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
needs_barry = pytest.mark.skipif(not BARRY_FILE.is_file(), reason="Barry Island case file absent (public-release tree)")
ELECTRIC_NETS = [pytest.param("case9", marks=needs_case9), "toy", pytest.param("ies134", marks=needs_legacy),
                 pytest.param("ies134_solved", marks=needs_legacy)]
THERMAL_NETS = [("toy", "heat"), ("toy", "cold"), pytest.param("ies134", "heat", marks=needs_legacy),
                pytest.param("ies134", "cold", marks=needs_legacy)]
SEED = 20261029                                        # the R-ENGINE probe's seed (probe_heat_FJ.py)


# ============================================================================================ networks
@functools.lru_cache(maxsize=None)
def _toy():
    return solve_system(load_json(EXAMPLES / "toy_3carrier.json"), "corrected", SolveOptions())


@functools.lru_cache(maxsize=None)
def _ies134():
    case = ies134.build_case(abc=1)
    return case, solve_system(case, "legacy", SolveOptions())


def electric_net(name):
    if name == "case9":
        return load_json(CASE9).electric
    if name == "toy":
        return _toy().electric_net
    if name == "ies134":
        return _ies134()[0].electric
    if name == "ies134_solved":
        return _ies134()[1].electric_net
    raise KeyError(name)


def thermal_pair(name, carrier):
    res = _toy() if name == "toy" else _ies134()[1]
    return getattr(res, f"{carrier}_net"), getattr(res, carrier)


def electric_case(name):
    net = electric_net(name)
    return net, ND.case_doc(name, {"electric": ND.electric_carrier(net)})


def thermal_case(name, carrier):
    net, res = thermal_pair(name, carrier)
    return net, res, ND.case_doc(f"{name}_{carrier}", {carrier: ND.thermal_carrier(net)})


def same(a, b) -> bool:
    """Bitwise equality of arrays or sparse matrices (CSR structure and data)."""
    if sp.issparse(a) or sp.issparse(b):
        a, b = sp.csr_matrix(a), sp.csr_matrix(b)
        return (a.shape == b.shape and np.array_equal(a.indptr, b.indptr) and np.array_equal(a.indices, b.indices)
                and a.data.dtype == b.data.dtype and a.data.tobytes() == b.data.tobytes())
    a, b = np.asarray(a), np.asarray(b)
    return a.shape == b.shape and a.dtype == b.dtype and a.tobytes() == b.tobytes()


def run_newton(prob, start, tol, max_iter=30, strict=True, rule=L.newton):
    la = api.Linalg()
    tr = api.Trace(prob, la)
    x0 = prob.x0(start)
    tr.bind_start(x0)
    out = rule.solve(prob, x0.copy(), api.SolveOpts(tol, max_iter, "inf", strict=strict), tr, la)
    tr.bind_outcome(out.x)
    return out, tr


# ============================================================================================ ports
def test_ports_are_self_contained_and_flat():
    files = sorted(p.name for p in PORTS_DIR.iterdir() if p.name != "__pycache__")
    assert all(f.endswith(".py") for f in files) and "__init__.py" in files      # stage_kit copies *.py only
    allowed = {"__future__", "numpy", "scipy", "scipy.sparse", "typing", "math", "ai4r_method_api", "paperflow.repro"}
    for f in files:
        tree = ast.parse((PORTS_DIR / f).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue                                                    # relative: inside the package
                mods = [node.module]
            else:
                continue
            for m in mods:
                assert m in allowed or m.split(".")[0] in ("numpy",), (f, m)
                if m.split(".")[0] in ("ai4r_method_api", "paperflow"):
                    assert f in ("_api.py", "__init__.py"), (f, m)              # API resolution; parent delegation
                if m.startswith("scipy"):
                    assert m in ("scipy", "scipy.sparse"), (f, m)


def test_staged_ports_import_without_iescore_or_paperflow(tmp_path):
    from paperflow.repro.kit import stage_kit
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False, extra_packages={"ai4r_problems": PORTS_DIR})
    _, doc = electric_case("toy")
    (tmp_path / "case.json").write_text(json.dumps(doc), encoding="utf-8")
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import numpy as np; import ai4r_problems as P; "
            "case = json.load(open(sys.argv[2])); prob = P.build('electric_polar/1', case, {}); x = prob.x0('flat'); "
            "errs = []\n"
            "for fn in (lambda: P.build('heat_iescore/1', case, {}), lambda: P.carrier_solve('heat', case, {})):\n"
            "    try:\n        fn(); errs.append('allowed')\n"
            "    except (KeyError, NotImplementedError) as e:\n        errs.append(type(e).__name__ + ': ' + str(e))\n"
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('iescore', 'paperflow', 'iesresults'))\n"
            "print(json.dumps({'bad': bad, 'F': prob.residual(x).tolist(), 'id': prob.id, "
            "'api': type(prob).__module__, 'errs': errs}))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(kit), str(tmp_path / "case.json")],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout.strip().splitlines()[-1])
    assert got["bad"] == [] and got["api"].startswith("ai4r_method_api") and got["id"] == "electric_polar/1:toy"
    assert got["errs"][0].startswith("KeyError") and "parent side" in got["errs"][0]
    assert got["errs"][1].startswith("NotImplementedError") and "needs iescore" in got["errs"][1]
    prob = P.build("electric_polar/1", doc, {})
    assert np.allclose(got["F"], prob.residual(prob.x0("flat")), rtol=0, atol=1e-14)   # child numpy may differ


# ============================================================================================ electric_polar
@pytest.mark.parametrize("name", ELECTRIC_NETS)
def test_port_matrices_are_bitwise_equal_to_iescore(name):
    net, doc = electric_case(name)
    el = doc["carriers"]["electric"]
    bus, gen, br = PE.as_tables(el["bus"], el["gen"], el["branch"])
    assert same(bus, net.bus) and same(gen, net.gen)
    ours, theirs = PE.make_ybus(el["baseMVA"], bus, br), E.make_ybus(net)
    assert all(same(a, b) for a, b in zip(ours, theirs))                       # Ybus, Yf, Yt
    assert same(PE.make_sbus(el["baseMVA"], bus, gen), E.make_sbus(net, net.gen, net.bus))
    assert all(np.array_equal(a, b) for a, b in zip(PE.bus_types(bus, gen), E.bus_types(net)))
    rng = np.random.default_rng(SEED)
    for _ in range(3):
        V = (1 + 0.05 * rng.standard_normal(bus.shape[0])) * np.exp(1j * 0.1 * rng.standard_normal(bus.shape[0]))
        a, b = PE.dsbus_dv(ours[0], V), E.dsbus_dv(theirs[0], V)
        assert same(a[0], b[0]) and same(a[1], b[1])


@pytest.mark.parametrize("name", ELECTRIC_NETS)
def test_electric_polar_F_and_J_are_newton_pf_bitwise(name):
    net, doc = electric_case(name)
    prob, eq = EP.build_with_equations(doc)
    Y, Sb = E.make_ybus(net)[0], E.make_sbus(net, net.gen, net.bus)
    ref, pv, pq = E.bus_types(net)
    pvpq = np.r_[pv, pq]
    assert prob.layout.names[0].startswith("electric.Va[") and prob.layout.n == pvpq.size + pq.size
    assert prob.eq_blocks.block_names == ("P", "Q") and prob.eq_blocks.units == {"P": "pu", "Q": "pu"}
    rng = np.random.default_rng(SEED)
    for start in ("flat", "case"):
        x = prob.x0(start) + 0.02 * rng.standard_normal(prob.n)
        V = eq.voltage(x)
        mis = V * np.conj(Y @ V) - Sb                                           # newton_pf's closure, verbatim
        assert same(prob.residual(x), np.r_[mis[pvpq].real, mis[pq].imag])
        dVa, dVm = E.dsbus_dv(Y, V)
        J = sp.bmat([[dVa[pvpq][:, pvpq].real, dVm[pvpq][:, pq].real],
                     [dVa[pq][:, pvpq].imag, dVm[pq][:, pq].imag]], format="csc")
        assert same(prob.jacobian(x), J)
    assert prob.counts == {"F": 2, "J": 2}                                      # warm-up is not counted


@pytest.mark.parametrize("name", ELECTRIC_NETS)
@pytest.mark.parametrize("start", ["flat", "case"])
def test_electric_polar_newton_matches_newton_pf(name, start):
    net, doc = electric_case(name)
    prob, eq = EP.build_with_equations(doc)
    out, tr = run_newton(prob, start, 1e-12)
    ref = E.solve_power_flow(net, E.ElectricOptions(tol=1e-12, start=start))
    assert out.converged and ref.converged and out.iterations == ref.iterations
    Y, Sb = E.make_ybus(net)[0], E.make_sbus(net, net.gen, net.bus)
    V0 = PE.start_voltage(net.bus, net.gen, eq.ref, eq.pv, start)
    worst = 0.0
    for k in range(1, out.iterations + 1):                                      # every iterate, newton_pf run k steps
        Vk = E.newton_pf(Y, Sb, V0, eq.ref, eq.pv, eq.pq, 0.0, k)[0]
        Va, Vm = eq.parts(tr.X[k])
        worst = max(worst, float(np.max(np.abs(np.abs(Vk) - Vm))), float(np.max(np.abs(np.angle(Vk) - Va))))
    assert worst <= 1e-12, worst
    Va, Vm = eq.parts(out.x)
    assert np.max(np.abs(Vm - ref.Vm)) <= 1e-12 and np.max(np.abs(Va - np.deg2rad(ref.Va_deg))) <= 1e-12


@pytest.mark.parametrize("name", ELECTRIC_NETS)
def test_zero_iteration_rebuild(name):
    net, doc = electric_case(name)
    ids = doc["carriers"]["electric"]["bus_ids"]
    ref = E.solve_power_flow(net, E.ElectricOptions(tol=1e-12))
    slack = [g for g in range(net.gen.shape[0]) if int(net.gen[g, E.GEN_BUS]) in set(ref.ref_buses)]
    # the rebuild of a state reproduces the ElectricResult of that state
    reb, diag = SM.rebuild_electric(net, SM.electric_state(ids, ref), ids)
    assert reb.iterations == 0 and diag["converged"] and diag["max_dVm_vs_state"] <= 1e-15
    assert np.max(np.abs(reb.Vm - ref.Vm)) <= 1e-14
    assert np.max(np.abs(reb.gen[slack, E.PG] - ref.gen[slack, E.PG])) <= 1e-12
    # the rebuild of OUR Newton's state against iescore's own solve: agreement within the round-off floor of the
    # mismatch (10 eps S_el baseMVA MW; on the IES134 grid the slack power of iescore's own Newton moves by ~3e-12 MW
    # in one more iteration at the floor, so 1e-12 MW is not a cross-solver bound there)
    prob = EP.build_problem(doc)
    out, _ = run_newton(prob, "flat", 1e-12)
    reb2, d2 = SM.rebuild_electric(net, prob.to_canonical(out.x), ids)
    floor_MW = C.FLOOR_C * C.FLOOR_EPS * C.s_el(net.baseMVA, net.bus, net.branch) * net.baseMVA
    assert reb2.iterations == 0 and d2["max_dVm_vs_state"] <= 1e-15
    assert np.max(np.abs(reb2.Vm - ref.Vm)) <= 1e-13
    assert np.max(np.abs(reb2.gen[slack, E.PG] - ref.gen[slack, E.PG])) <= max(1e-12, floor_MW)
    if name in ("case9", "ies134"):                                             # the design's numbers, where they hold
        assert np.max(np.abs(reb2.Vm - ref.Vm)) <= 1e-14
        # INTEG: on gpu-host (numpy 2.4.6, OpenBLAS) the IES134 slack dP is 1.78e-12 MW, inside the round-off floor
        # asserted above; 1e-12 MW holds on macOS and on case9 everywhere
        if name == "case9" or sys.platform == "darwin":
            assert np.max(np.abs(reb2.gen[slack, E.PG] - ref.gen[slack, E.PG])) <= 1e-12
    # a state that violates |V| = Vg at a voltage-controlled bus shows in the diagnostics (never silently accepted)
    st = SM.electric_state(ids, ref)
    Vm = np.array(st.electric.values["Vm"])
    Vm[ref.bus_type_final == E.PV if np.any(ref.bus_type_final == E.PV) else ref.bus_type_final == E.REF] += 1e-3
    bad = api.CanonicalState.electric_state(ids, Vm, st.electric.values["Va"])
    assert SM.rebuild_electric(net, bad, ids)[1]["max_dVm_vs_state"] >= 1e-3 - 1e-12


def test_electric_polar_canonical_maps_and_starts():
    net, doc = electric_case("toy")
    prob, eq = EP.build_with_equations(doc)
    rng = np.random.default_rng(SEED)
    x = prob.x0("flat") + 0.1 * rng.standard_normal(prob.n)
    st = prob.to_canonical(x)
    assert st.electric.ids["bus"] == tuple(doc["carriers"]["electric"]["bus_ids"])
    assert same(prob.from_canonical(st), x)                                    # exact round trip
    assert same(api.x_from_state(prob.layout, api.CanonicalState.from_json(json.loads(json.dumps(st.to_json())))), x)
    assert np.array_equal(prob.x0("scaled:0.5"), 0.5 * prob.x0("flat"))
    assert prob.meta["ref"] == ["E1"] and prob.meta["pv"] == ["E2"] and prob.meta["family"] == "electric_polar/1"
    assert not hasattr(prob, "equations")                                      # trusted handles stay off the Problem
    # registered starts: a CanonicalState document, a canonical-name map; skipped / partial / reserved
    x1 = prob.x0("flat") + 0.01
    flat_map = {nm: float(v) for nm, v in zip(prob.layout.names, x1)}
    case = dict(doc, starts={"S1": prob.to_canonical(x1).to_json(), "S2": flat_map,
                             "S3": {"coupling.P_MW[u1]": 0.0}})
    p2 = P.build("electric_polar/1", case, {})
    assert np.allclose(p2.x0("registered:S1"), x1, rtol=0, atol=0) and same(p2.x0("S2"), x1)
    assert "S3" in p2.meta["starts_skipped"] and p2.meta["starts"] == ["S1", "S2", "case", "flat"]
    with pytest.raises(ValueError, match="missing"):
        P.build("electric_polar/1", dict(doc, starts={"S4": dict(list(flat_map.items())[:2])}), {})
    with pytest.raises(ValueError, match="reserved"):
        P.build("electric_polar/1", dict(doc, starts={"flat": flat_map}), {})
    with pytest.raises(ValueError, match="unknown options"):
        P.build("electric_polar/1", doc, {"tol": 1e-8})
    assert S.validate(case, "case") == []


# ============================================================================================ netdoc
@pytest.mark.parametrize("name", ELECTRIC_NETS)
def test_electric_carrier_roundtrip_is_exact(name):
    net, doc = electric_case(name)
    assert S.validate(doc, "case") == []
    back = ND.electric_net(doc["carriers"]["electric"])
    for f in ("bus", "gen", "branch"):
        assert same(getattr(back, f), getattr(net, f))
    assert back.baseMVA == net.baseMVA


def test_electric_carrier_refuses_non_finite_values_unless_mapped():
    net = electric_net("toy").copy()
    net.gen[0, E.QMAX] = math.inf
    with pytest.raises(ND.CarrierDocError, match="non-finite"):
        ND.electric_carrier(net)
    doc = ND.electric_carrier(net, nonfinite="matpower")
    assert doc["gen"][0][E.QMAX] == 9999.0 and doc["x-nonfinite_replaced"] == ["gen[0][3]: inf -> 9999.0"]
    net.bus[0, E.PD] = math.nan
    with pytest.raises(ND.CarrierDocError, match="non-limit"):
        ND.electric_carrier(net, nonfinite="matpower")


@pytest.mark.parametrize("name,carrier", THERMAL_NETS)
def test_thermal_carrier_roundtrip_is_exact(name, carrier):
    net, _res, doc = thermal_case(name, carrier)
    assert S.validate(doc, "case") == []
    back = ND.thermal_net(doc["carriers"][carrier], carrier)
    for f in dataclasses.fields(net):
        a, b = getattr(net, f.name), getattr(back, f.name)
        if f.name == "phi":                                                     # the slack's entry is never read
            a, b = np.delete(a, net.slack), np.delete(b, back.slack)
        if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
            assert same(np.asarray(a), np.asarray(b)), f.name
        else:
            assert a == b, f.name
    d = doc["carriers"][carrier]
    with pytest.raises(ND.CarrierDocError, match="profile"):
        ND.thermal_net({k: v for k, v in d.items() if k != "profile"}, carrier)
    with pytest.raises(ND.CarrierDocError, match="mode"):
        ND.thermal_net(d, "cold" if carrier == "heat" else "heat")


# ============================================================================================ heat_iescore
@pytest.mark.parametrize("name,carrier", THERMAL_NETS)
def test_heat_iescore_F_is_residual_vector_exactly(name, carrier):
    net, res, doc = thermal_case(name, carrier)
    prob, eq = H.build_with_equations(doc, {"carrier": carrier})
    lay = T.StateLayout.of(net)                                                 # iescore's own net, not the round trip
    x_star = lay.pack(res.m, np.nan_to_num(res.p), res.Ts, res.Tr)
    assert prob.n == lay.size and prob.m == lay.size
    assert prob.eq_blocks.block_names == ("continuity", "law", "supply", "return")
    rng = np.random.default_rng(SEED)
    m3_gap = 0.0
    for _ in range(3):
        x = x_star * (1 + 0.05 * rng.standard_normal(x_star.size)) + 0.01 * rng.standard_normal(x_star.size)
        assert same(prob.residual(x), T.residual_vector(net, x, lay))
        m3_gap = max(m3_gap, float(np.max(np.abs(eq.residual_m3(x) - T.residual_vector(net, x, lay)))))
    assert m3_gap <= 1e-12                                                      # M3's own F: round-off only
    pm3 = H.build_problem(doc, {"carrier": carrier, "residual": "m3"})
    assert same(pm3.residual(x_star), eq.residual_m3(x_star))
    assert prob.meta["m3"]["sha256"] == prob.meta["m3"]["pinned"]               # hash-verified M3 bytes


def _fd(F, x, hrel, order):
    cols = []
    for j in range(x.size):
        h = hrel * max(1.0, abs(x[j]))

        def f(d):
            xx = x.copy()
            xx[j] += d
            return F(xx)
        if order == 2:
            cols.append((f(h) - f(-h)) / (2 * h))
        else:
            cols.append((8 * (f(h) - f(-h)) - (f(2 * h) - f(-2 * h))) / (12 * h))
    return np.array(cols).T


def _jac_metrics(J, Jfd):
    probe = np.abs(J - Jfd) / (np.abs(Jfd).max(axis=0, keepdims=True) + 1e-12)   # R-ENGINE probe_heat_FJ metric
    tier = np.abs(J - Jfd) / np.maximum(1.0, np.abs(Jfd))                       # the evaluator's J-tier metric
    return float(probe.max()), float(tier.max())


@pytest.mark.parametrize("carrier", ["heat", "cold"])
def test_heat_iescore_J_vs_central_FD_reproduces_the_probe(carrier):
    """R-ENGINE probe_heat_FJ.py on toy_3carrier: central FD, h = 1e-6 max(1, |x_j|), relative to the column max."""
    net, res, doc = thermal_case("toy", carrier)
    prob = H.build_problem(doc, {"carrier": carrier})
    lay = T.StateLayout.of(net)
    x_star = lay.pack(res.m, np.nan_to_num(res.p), res.Ts, res.Tr)
    rng = np.random.default_rng(SEED)
    worst = 0.0
    for _ in range(3):
        x = x_star * (1 + 0.05 * rng.standard_normal(x_star.size)) + 0.01 * rng.standard_normal(x_star.size)
        worst = max(worst, _jac_metrics(prob.jacobian(x).toarray(),
                                        _fd(lambda z: T.residual_vector(net, z, lay), x, 1e-6, 2))[0])
    assert worst <= 1e-8, worst                                                 # probe: 1.05e-9 (heat)


@pytest.mark.parametrize("name,carrier", THERMAL_NETS)
def test_heat_iescore_J_vs_fourth_order_FD(name, carrier):
    """Fourth-order central FD (h = 1e-4 max(1, |x_j|)): on the IES134 heat net the second-order FD of the probe
    is limited by truncation on a 0.1 kg/s pipe (exp(-d/|m|) curvature, 8e-8), not by the Jacobian."""
    net, res, doc = thermal_case(name, carrier)
    prob = H.build_problem(doc, {"carrier": carrier})
    lay = T.StateLayout.of(net)
    x_star = lay.pack(res.m, np.nan_to_num(res.p), res.Ts, res.Tr)
    rng = np.random.default_rng(SEED)
    x = x_star * (1 + 0.05 * rng.standard_normal(x_star.size)) + 0.01 * rng.standard_normal(x_star.size)
    probe, tier = _jac_metrics(prob.jacobian(x).toarray(), _fd(lambda z: T.residual_vector(net, z, lay), x, 1e-4, 4))
    assert probe <= 1e-8 and tier <= 1e-8, (probe, tier)


@pytest.mark.parametrize("name,carrier", THERMAL_NETS)
def test_heat_iescore_newton_reaches_the_M2_tight_root(name, carrier):
    net, _res, doc = thermal_case(name, carrier)
    prob = H.build_problem(doc, {"carrier": carrier})
    out, _ = run_newton(prob, "case", 1e-10, max_iter=50, strict=False)
    assert out.converged and out.stop_reason == "tol"
    m2 = T.solve_thermal(net, T.ThermalOptions(**C.THERMAL_SETTINGS["iescore_M2_tight"]), solver="decoupled")
    assert m2.converged
    cs = getattr(prob.to_canonical(out.x), carrier)
    dm = np.max(np.abs(np.asarray(cs.values["m"]) - m2.m))
    dT = max(np.nanmax(np.abs(np.asarray(cs.values["Ts"]) - m2.Ts)),
             np.nanmax(np.abs(np.asarray(cs.values["Tr"]) - m2.Tr)))
    assert dm <= 1e-9 * max(1.0, float(np.max(np.abs(m2.m)))) and dT <= 1e-9, (dm, dT)   # S6 Tier A heat bounds


def test_heat_iescore_canonical_maps_and_scope():
    net, res, doc = thermal_case("toy", "heat")
    prob, eq = H.build_with_equations(doc)
    lay = T.StateLayout.of(net)
    x = lay.pack(res.m, np.nan_to_num(res.p), res.Ts, res.Tr)
    st = prob.to_canonical(x)
    assert st.heat.ids["node"] == tuple(ND.node_ids_of(doc["carriers"]["heat"]))
    assert same(prob.from_canonical(st), x)
    assert prob.layout.names[0] == f"heat.m[{st.heat.ids['pipe'][int(lay.pipes[0])]}]"
    assert np.allclose(np.asarray(st.heat.values["m"]), res.m, rtol=0, atol=0)
    cold = H.build_problem(thermal_case("toy", "cold")[2], {"carrier": "cold"})
    assert cold.layout.names[0].startswith("cold.m[")
    d = json.loads(json.dumps(doc))
    d["carriers"]["heat"]["model"]["slack_mode"] = "mix"
    with pytest.raises(ValueError, match="slack_mode"):
        H.build_problem(d)
    d = json.loads(json.dumps(doc))
    d["carriers"]["heat"]["model"].update(friction="colebrook", nu_m2_s=4.13e-7)
    with pytest.raises(ValueError, match="fixed_K"):
        H.build_problem(d)
    with pytest.raises(ValueError, match="unknown options"):
        H.build_problem(doc, {"tol": 1})
    with pytest.raises(ValueError, match="no 'cold' carrier"):
        H.build_problem(doc, {"carrier": "cold"})


@needs_legacy
def test_state_maps_rebuild_thermal_and_trusted_rows():
    net, res, doc = thermal_case("ies134", "heat")
    ids_n, ids_p = ND.node_ids_of(doc["carriers"]["heat"]), ND.pipe_ids_of(doc["carriers"]["heat"])
    m2 = T.solve_thermal(net, T.ThermalOptions(**C.THERMAL_SETTINGS["iescore_M2_tight"]))
    cs = SM.thermal_state("heat", m2, ids_n, ids_p)
    reb, chk = SM.rebuild_thermal(net, cs, ids_n, ids_p)
    assert chk["ok"] and reb.converged and abs(reb.slack_exact - m2.slack_exact) <= 1e-12
    rows = SM.trusted_rows(doc, api.CanonicalState(heat=cs))
    assert rows["heat.check_ok"] and rows["heat.continuity_kg_s"] <= 1e-9 and rows["heat.law_rel"] <= 1e-8
    # pressures rebuilt along a spanning tree: the law holds on tree pipes, the loop residual elsewhere
    p_tree = SM.rebuild_pressure(net, m2.m)
    assert np.nanmax(np.abs(p_tree - m2.p)) <= 1e-6 * max(1.0, np.nanmax(np.abs(m2.p)))
    assert SM.rebuild_thermal(net, cs, ids_n, ids_p, pressure_from_flows=True)[1]["ok"]
    # a corrupted state fails (a NaN pressure at an active node is never replaced)
    v = {k: np.array(a) for k, a in cs.values.items()}
    v["p"][np.flatnonzero(np.isfinite(v["p"]) & (v["p"] != 0))[0]] = np.nan
    bad = api.CanonicalState.thermal("heat", ids_n, ids_p, v["m"], v["Ts"], v["Tr"], v["p"])
    assert not SM.rebuild_thermal(net, bad, ids_n, ids_p)[1]["ok"]
    enet, edoc = electric_case("ies134")
    eres = E.solve_power_flow(enet, E.ElectricOptions(tol=1e-12))
    erows = SM.trusted_rows(edoc, SM.electric_state(edoc["carriers"]["electric"]["bus_ids"], eres))
    assert erows["electric.mismatch_MVA"] <= 1e-8 and erows["electric.rebuild_dVm_pu"] <= 1e-15


# ============================================================================================ carrier solves
@functools.lru_cache(maxsize=None)
def barry():
    """The Barry Island coupled case as an ai4r-s9-case/1 document, built from the Barry adapter's networks (case data
    of the CC BY benchmark file; no solved values), plus the adapter's own decomposed solve for comparison."""
    from iesresults.adapters import barry_liu2016 as B
    doc = B.load_case()
    res, rec = B.solve_state(doc, "islanded_coupled_power_flow")
    units = B._units(doc)
    st = next(s for s in doc["states"] if s["state_id"] == "islanded_coupled_power_flow")
    P3 = {p["bus"]: float(p["P_MW"]) for p in st["boundary"]["electric_fixed_P"]}[units["fixed"]["bus"]]
    hn = B.heat_net(doc, {}, "colebrook")
    en = B.electric_net(doc, {units["heat_slack"]["bus"]: 0.0, units["fixed"]["bus"]: P3})
    params = {"electric_slack": {"c_m": float(units["electric_slack"]["heat_to_power_ratio_cm_dimless"])},
              "heat_slack": {"Z": float(units["heat_slack"]["Z_ratio_dimless"]),
                             "P_con_MW": float(units["heat_slack"]["P_con_MW"])},
              "fixed": {"c_m": float(units["fixed"]["heat_to_power_ratio_cm_dimless"]), "P_MW": P3}}
    cp = [{"id": u["unit"], "kind": "chp", "role": role, "bus": u["bus"], "heat_node": str(u["heat_node"]),
           "params": params[role]} for role, u in sorted(units.items())]
    case = ND.case_doc("barry_coupled", {"heat": ND.thermal_carrier(hn),
                                         "electric": ND.electric_carrier(en, nonfinite="matpower"), "coupling": cp},
                       paper_id="liu2016_barry")
    return case, rec, {u["role"]: u for u in cp}


def liu_loop(heat, el, units, tol=1e-9, max_outer=100):
    """Liu 2016's decomposed loop (Phi1 = c_m1 P1, P2 = Pcon2 - Phi2 / Z2, Phi3 = c_m3 P3), as the Barry adapter."""
    e, h, f = units["electric_slack"], units["heat_slack"], units["fixed"]
    P1, Phi2, hist = 0.0, math.nan, [(0, 0.0, math.nan)]
    P3 = f["params"]["P_MW"]
    for k in range(1, max_outer + 1):
        hs = heat({e["id"]: {"Phi_MW": e["params"]["c_m"] * P1}, f["id"]: {"Phi_MW": f["params"]["c_m"] * P3}})
        Phi2n = hs.coupling[h["id"]]["Phi_MW"]
        es = el({h["id"]: {"P_MW": h["params"]["P_con_MW"] - Phi2n / h["params"]["Z"]}, f["id"]: {"P_MW": P3}})
        P1n = es.coupling[e["id"]]["P_MW"]
        d = max(abs(P1n - P1), abs(Phi2n - Phi2)) if math.isfinite(Phi2) else math.nan
        P1, Phi2 = P1n, Phi2n
        hist.append((k, P1, Phi2))
        if d <= tol:
            break
    return hist


@needs_barry
def test_electric_floor_setting_matches_xval_and_policy():
    case, _, _ = barry()
    el = case["carriers"]["electric"]
    fl = C.electric_floor(el["baseMVA"], np.array(el["bus"]), np.array(el["branch"]))
    assert abs(fl["S_el"] - 1.4920e4) <= 0.5 and abs(fl["tol_eff"] - 3.3129e-11) <= 1e-15   # policy_v3 text
    try:
        from xval import floor as XF
    except ImportError:                                                          # pragma: no cover
        pytest.skip("xval not importable")
    assert fl["S_el"] == XF.s_el_arrays(el["baseMVA"], el["bus"], None, el["branch"])     # bitwise
    assert fl["tol_eff"] == XF.tol_eff(fl["S_el"])
    assert C.electric_floor(100.0, electric_net("toy").bus, electric_net("toy").branch)["tol_eff"] == 1e-12


@needs_barry
def test_carrier_solves_reproduce_the_barry_decomposed_loop():
    """Design F2 note: replaying Liu decomposed over the trusted carrier solves reproduces the trusted Barry loop's
    (P1_k, Phi2_k) within 1e-6 MW; observed about 3e-12 MW (M2 tight vs the adapter's default options)."""
    case, rec, units = barry()
    assert S.validate(case, "case") == []
    heat, el = P.carrier_solve("heat", case, {}), P.carrier_solve("electric", case, {})
    assert heat.counts == {"calls": 0} and el.counts == {"calls": 0}            # warm-up is not a call
    hist = liu_loop(heat, el, units)
    ref = rec["coupling"]["history"]
    assert len(hist) == len(ref) == 15                                          # 14 outer iterations to 1e-9 MW
    dP = max(abs(a[1] - b[1]) for a, b in zip(hist, ref))
    dPhi = max(abs(a[2] - b[2]) for a, b in zip(hist[1:], ref[1:]))
    assert dP <= 1e-9 and dPhi <= 1e-9, (dP, dPhi)
    assert heat.counts == {"calls": 14} and el.counts == {"calls": 14} and len(heat.calls) == 14
    assert el._fn.tolerance["setting"] == "iescore_electric_tight_floor"
    assert abs(el._fn.tolerance["tol"] - 3.3129286485753e-11) <= 1e-24
    assert all(r["converged"] and r["rebuild"]["iterations"] == 0 for r in el._fn.records)


@needs_barry
def test_carrier_solve_contract():
    case, _, units = barry()
    e, h, f = units["electric_slack"], units["heat_slack"], units["fixed"]
    heat = C.build_fn("heat", case)
    assert heat.units == {"inputs": sorted([e["id"], f["id"]]), "outputs": [h["id"]]}
    inj = {e["id"]: {"Phi_MW": 0.9}, f["id"]: {"Phi_MW": 0.4}}
    a, b = heat(inj), heat(json.loads(json.dumps(inj)))
    assert json.dumps(a.to_json(), sort_keys=True) == json.dumps(b.to_json(), sort_keys=True)   # pure, cold start
    net = ND.thermal_net(case["carriers"]["heat"], "heat")
    ids = ND.node_ids_of(case["carriers"]["heat"])
    phi = np.array(net.phi)
    phi[ids.index(e["heat_node"])] -= 0.9
    phi[ids.index(f["heat_node"])] -= 0.4
    direct = T.solve_thermal(dataclasses.replace(net, phi=phi),
                             T.ThermalOptions(**C.THERMAL_SETTINGS["iescore_M2_tight"]), solver="decoupled")
    assert a.coupling[h["id"]]["Phi_MW"] == direct.slack_exact and a.coupling[e["id"]] == {"Phi_MW": 0.9}
    assert same(np.asarray(a.heat.values["m"]), direct.m)
    nodal = C.build_fn("heat", case, {"slack_power": "nodal"})(inj)
    assert nodal.coupling[h["id"]]["Phi_MW"] == direct.slack_nodal
    el = C.build_fn("electric", case)
    assert el.units == {"inputs": sorted([h["id"], f["id"]]), "outputs": [e["id"]]}
    s = el({h["id"]: {"P_MW": 0.3}, f["id"]: {"P_MW": 0.5}})
    assert s.coupling[h["id"]] == {"P_MW": 0.3} and s.electric is not None and s.heat is None
    rec = el.records[-1]
    assert rec["rebuild"]["iterations"] == 0 and rec["rebuild_vs_solve_MW"] <= rec["rebuild_agree_MW"]
    for fn, bad, msg in ((heat, {h["id"]: {"Phi_MW": 1.0}}, "slack"), (heat, {"nope": {"Phi_MW": 1.0}}, "no heat_node"),
                         (heat, {e["id"]: {"P_MW": 1.0}}, "Phi_MW"),
                         (heat, {e["id"]: {"Phi_MW": math.nan}}, "non-finite"),
                         (el, {e["id"]: {"P_MW": 1.0}}, "slack"), (el, {h["id"]: {"Phi_MW": 1.0}}, "P_MW")):
        with pytest.raises(C.CarrierSolveError, match=msg):
            fn(bad)
    cs = P.carrier_solve("heat", case, {"setting": "iescore_M2_default"})
    assert isinstance(cs, api.CarrierSolve) and cs.carrier == "heat"
    with pytest.raises(KeyError):
        P.carrier_solve("gas", case, {})
    with pytest.raises(ValueError, match="unknown options"):
        P.carrier_solve("heat", case, {"tol": 1})
    with pytest.raises(ValueError, match="setting"):
        P.carrier_solve("electric", case, {"setting": "iescore_M2_tight"})
    fam = C.build_fn("electric", case, {"family": C.CARRIER_FAMILIES["electric"]})
    assert fam.setting == C.DEFAULT_SETTING["electric"]
    with pytest.raises(ValueError, match="family"):
        C.build_fn("heat", case, {"family": C.CARRIER_FAMILIES["electric"]})
    wrong = json.loads(json.dumps(case))
    for u in wrong["carriers"]["coupling"]:
        if u["role"] == "fixed":
            u["role"] = "heat_slack"
    with pytest.raises(ValueError, match="not the heat slack"):
        C.build_fn("heat", wrong)
    with pytest.raises(C.CarrierSolveError, match="did not converge"):          # never a silently wrong state
        el({h["id"]: {"P_MW": 1e3}})
    assert el.records[-1]["converged"] is False
    tight = C.build_fn("electric", case, {"setting": "iescore_electric_tight"})
    assert tight.tolerance == {"setting": "iescore_electric_tight", "tol": 1e-12}


@needs_barry
def test_fixed_K_heat_reproduces_the_colebrook_state():
    """Liu ledger: friction as frozen per-pipe K computed at the converged Colebrook state; the fixed-K network then
    reproduces the Colebrook solution (D-DEMO: within 3.6e-13 kg/s)."""
    case, _, units = barry()
    net = ND.thermal_net(case["carriers"]["heat"], "heat")
    opts = T.ThermalOptions(**C.THERMAL_SETTINGS["iescore_M2_tight"])
    col = T.solve_thermal(net, opts)
    assert col.converged and net.friction == "colebrook"
    fixed = json.loads(json.dumps(case))
    fixed["carriers"]["heat"] = ND.thermal_carrier(net.with_fixed_K(col.friction_state["K_used"]))
    assert S.validate(fixed, "case") == [] and fixed["carriers"]["heat"]["model"]["friction"] == "fixed_K"
    st = P.carrier_solve("heat", fixed, {})({})
    assert np.max(np.abs(np.asarray(st.heat.values["m"]) - col.m)) <= 1e-9
    prob = P.build("heat_iescore/1", fixed, {})                                # M3's J needs the frozen K
    x = prob.from_canonical(st)
    assert np.max(np.abs(prob.residual(x))[:prob.eq_blocks.slice("continuity").stop]) <= 1e-9


# ============================================================================================ stubs, registry
def test_gas_branch_and_coupled_ies134_are_phase_stubs():
    _, doc = electric_case("toy")
    with pytest.raises(NotImplementedError, match="phase 2"):
        P.build("gas_branch/1", doc, {})
    with pytest.raises(NotImplementedError, match="phase 3"):
        P.build("coupled_ies134/1", doc, {})
    with pytest.raises(KeyError):
        P.build("nope/1", doc, {})
    assert set(P.FAMILIES) == {"electric_polar/1", "heat_iescore/1", "gas_branch/1", "coupled_ies134/1"}
    # the ports delegate parent-only requests to the full package where it is importable (here: the repository)
    hdoc = thermal_case("toy", "heat")[2]
    assert ports_np.build("heat_iescore/1", hdoc, {}).id == P.build("heat_iescore/1", hdoc, {}).id
    with pytest.raises(NotImplementedError, match="phase 2"):
        ports_np.build("gas_branch/1", doc, {})


# ============================================================================================ driver contract
def _job(entry, component, **kw):
    j = {"schema": "ai4r-s9-job/1", "job_id": f"wp2-{entry}", "paper_id": "wp2_fixtures", "entry": entry,
         "target": "original", "mode": "run", "component": component, "problem": None, "solve_with": None,
         "carriers": None, "coupling": None, "x0_rule": "flat", "case_ref": "case.json",
         "solve_opts": {"tol": 1e-12, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": True,
                        "constants": {}, "choices": {}}, "probe": None, "limits": {"timeout_s": 120}}
    j.update(kw)
    assert S.validate(j, "job") == [], S.validate(j, "job")
    return j


def _driver(tmp_path, case, job, *, staged_kit=None, tree=None, name="out", trusted_root=None):
    (tmp_path / f"{name}.case.json").write_text(json.dumps(case), encoding="utf-8")
    (tmp_path / f"{name}.job.json").write_text(json.dumps(job), encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
    if os.environ.get("SYSTEMROOT"):                   # Windows: Python and numpy need it to start
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    args = ["--case", str(tmp_path / f"{name}.case.json"), "--entry", job["entry"], "--opts",
            str(tmp_path / f"{name}.job.json"), "--out", str(tmp_path / name)]
    args += (["--tree", str(tree)] if tree else []) + (["--trusted-root", str(trusted_root)] if trusted_root else [])
    if staged_kit is not None:
        cmd = [sys.executable, "-I", "-B", "-X", "pycache_prefix=/nonexistent-ai4r-wp2-" + os.urandom(4).hex(),
               str(staged_kit / "driver.py")] + args
    else:
        cmd = [sys.executable, "-B", "-m", "paperflow.repro.kit.driver"] + args
        env["PYTHONPATH"] = str(REPO)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                       cwd=str(REPO if staged_kit is None else tmp_path), env=env)
    out = tmp_path / name
    o = json.loads((out / "outcome.json").read_text(encoding="utf-8")) if (out / "outcome.json").is_file() else None
    a = json.loads((out / "audit_events.json").read_text(encoding="utf-8")) if o else None
    return p, o, a, out


def test_staged_ports_serve_the_driver_under_the_guard(tmp_path):
    from paperflow.repro.kit import stage_kit
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False, extra_packages={"ai4r_problems": PORTS_DIR})
    _, doc = electric_case("ies134" if HAS_LEGACY else "toy")
    job = _job("e1-newton", {"id": "newton", "kind": "iteration_scheme", "entry": "library:newton"},
               problem={"family": "electric_polar/1", "options": {}})
    p, o, a, out = _driver(tmp_path, doc, job, staged_kit=kit)
    assert p.returncode == 0, p.stderr
    assert o["converged"] and o["status"] == "ok" and a["events"] == [], a["events"]
    assert api.CanonicalState.from_json(o["state"]).electric.ids["bus"] == tuple(doc["carriers"]["electric"]["bus_ids"])
    # replay of the child's trace on the staged ports by the SAME interpreter (python -I): exact
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import numpy as np; import ai4r_problems as P; "
            "import ai4r_method_api as api; from ai4r_method_api import library as L; "
            "case = json.load(open(sys.argv[2])); td = api.load_trace(open(sys.argv[3], 'rb').read()); "
            "rep = L.replay('newton', P.build('electric_polar/1', case, {}), td.X, {}); "
            "print(json.dumps({'pass': rep['pass'], 'dev': rep['max_deviation'], 'steps': rep['steps']}))")
    q = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(kit), str(tmp_path / "out.case.json"),
                        str(out / "trace.npz")], capture_output=True, text=True, timeout=120)
    assert q.returncode == 0, q.stderr
    rep = json.loads(q.stdout.strip().splitlines()[-1])
    assert rep["pass"] and rep["dev"] == 0.0 and rep["steps"] == o["iterations"], rep
    # the in-repo parent (possibly another numpy build: R6) reproduces the iterates to round-off; F2's floor
    # 1e-9 * 1e-13 max(1, |x|) at a converged step is below one rounding, so a cross-build replay may exceed it
    td = api.load_trace((out / "trace.npz").read_bytes())
    prob = P.build("electric_polar/1", doc, {})
    worst = max(float(np.max(np.abs(L.newton.step(prob, td.X[k], {}).x - td.X[k + 1])))
                for k in range(td.X.shape[0] - 1))
    assert worst <= 1e-12, worst
    # an evaluation child with --trusted-root: the staged ports delegate heat_iescore/1 to the repository package
    _, _, hdoc = thermal_case("toy", "heat")
    job = _job("e1-heat", {"id": "newton", "kind": "iteration_scheme", "entry": "library:newton"},
               problem={"family": "heat_iescore/1", "options": {"carrier": "heat"}}, x0_rule="case",
               solve_opts={"tol": 1e-10, "max_iter": 50, "norm": "inf", "criterion": "residual", "strict": False,
                           "constants": {}, "choices": {}})
    p, o, a, out = _driver(tmp_path, hdoc, job, staged_kit=kit, trusted_root=REPO, name="heat")
    assert p.returncode == 0, p.stderr
    assert o["converged"] and a["events"] == [], a["events"]


LIU_LIKE = '''import numpy as np
from ai4r_method_api import Outcome, vector_norm


class Decomposed:
    def solve(self, sub, coupling, opts, trace):
        u = {d["role"]: d for d in coupling.units}
        e, h, f = u["electric_slack"], u["heat_slack"], u["fixed"]
        x = np.array(coupling.x0, dtype=float)
        trace.iterate(0, x)
        prev = None
        for k in range(opts.max_iter + 1):
            if prev is not None and opts.met(vector_norm(x - prev, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            hs = sub["heat"]({e["id"]: {"Phi_MW": e["params"]["c_m"] * float(x[0])},
                              f["id"]: {"Phi_MW": f["params"]["c_m"] * f["params"]["P_MW"]}})
            phi2 = hs.coupling[h["id"]]["Phi_MW"]
            es = sub["electric"]({h["id"]: {"P_MW": h["params"]["P_con_MW"] - phi2 / h["params"]["Z"]},
                                  f["id"]: {"P_MW": f["params"]["P_MW"]}})
            prev, x = x, np.array([es.coupling[e["id"]]["P_MW"]])
            trace.iterate(k + 1, x)
        return Outcome(False, x, opts.max_iter, "max_iter")
'''


BAD_COORDINATOR = '''import numpy as np
from ai4r_method_api import Outcome


class Bad:
    def solve(self, sub, coupling, opts, trace):
        x = np.array(coupling.x0, dtype=float)
        trace.iterate(0, x)
        u = {d["role"]: d for d in coupling.units}
        sub["electric"]({u["heat_slack"]["id"]: {"P_MW": 1e3}})
        return Outcome(False, x, 0, "max_iter")
'''


def test_repository_factory_serves_a_heat_job_cleanly(tmp_path):
    """heat_iescore/1 under library Newton: trusted F/J called in the candidate phase without any audit event."""
    _, _, hdoc = thermal_case("toy", "heat")
    job = _job("e1-heat", {"id": "newton", "kind": "iteration_scheme", "entry": "library:newton"},
               problem={"family": "heat_iescore/1", "options": {"carrier": "heat"}}, x0_rule="case",
               solve_opts={"tol": 1e-10, "max_iter": 50, "norm": "inf", "criterion": "residual", "strict": False,
                           "constants": {}, "choices": {}})
    p, o, a, _ = _driver(tmp_path, hdoc, job, name="heat")
    assert p.returncode == 0, p.stderr
    assert o["converged"] and a["events"] == [], a["events"]


@needs_barry
def test_repository_factory_serves_a_coordinator_job_cleanly(tmp_path):
    """A Liu-like coordinator over the trusted carrier solves on the Barry case (candidate tree written here): no audit
    event, carrier calls counted, and the parent's replay over its own carrier solves is exact."""
    case, _, units = barry()
    tree = tmp_path / "methods" / "liutest"
    (tree / "liu_like").mkdir(parents=True)
    (tree / "liu_like" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "liu_like" / "coordinator.py").write_text(LIU_LIKE, encoding="utf-8")
    e = units["electric_slack"]
    job = _job("e1-dec", {"id": "decomposed", "kind": "coordinator", "entry": "liu_like.coordinator:Decomposed"},
               carriers={"heat": {"family": C.CARRIER_FAMILIES["heat"], "options": {}},
                         "electric": {"family": C.CARRIER_FAMILIES["electric"], "options": {}}},
               coupling={"layout": {"blocks": [{"name": "P", "size": 1, "unit": "MW",
                                                "names": [f"coupling.P_MW[{e['id']}]"]}]}, "x0": [0.0], "params": {}},
               solve_opts={"tol": 1e-9, "max_iter": 100, "norm": "inf", "criterion": "outer_change", "strict": False,
                           "constants": {}, "choices": {}})
    p, o, a, out = _driver(tmp_path, case, job, tree=tree, name="dec")
    assert p.returncode == 0, p.stderr
    assert o["converged"] and a["events"] == [], a["events"]
    td = api.load_trace((out / "trace.npz").read_bytes())
    calls = int(td.counter("carrier:heat:calls")[-1])
    assert calls == int(td.counter("carrier:electric:calls")[-1]) == o["iterations"] >= 10
    # the trusted parent replays the coordinator over its own carrier solves: identical, bit for bit
    hf, ef = C.build_fn("heat", case), C.build_fn("electric", case)
    h, f = units["heat_slack"], units["fixed"]

    def G(x):
        phi2 = hf({e["id"]: {"Phi_MW": e["params"]["c_m"] * float(x[0])},
                   f["id"]: {"Phi_MW": f["params"]["c_m"] * f["params"]["P_MW"]}}).coupling[h["id"]]["Phi_MW"]
        return np.array([ef({h["id"]: {"P_MW": h["params"]["P_con_MW"] - phi2 / h["params"]["Z"]},
                             f["id"]: {"P_MW": f["params"]["P_MW"]}}).coupling[e["id"]]["P_MW"]])
    rep = L.replay("fixed_point_outer", api.FixedPointProblem("liu", api.Layout([("P", 1, "MW")]), G), td.X, {})
    assert rep["pass"] and rep["max_deviation"] == 0.0, rep["max_deviation"]
    # a carrier solve that fails inside the candidate's run: a component error at the candidate's line, and no audit
    # event (the driver extracts the traceback frames without source lines; carriers.py no longer pre-warms linecache)
    (tree / "liu_like" / "bad.py").write_text(BAD_COORDINATOR, encoding="utf-8")
    job = dict(job, entry="e1-bad", job_id="wp2-e1-bad",
               component={"id": "bad", "kind": "coordinator", "entry": "liu_like.bad:Bad"})
    p, o, a, out = _driver(tmp_path, case, job, tree=tree, name="bad")
    assert p.returncode == 3 and o["status"] == "component_error"
    assert o["error"]["type"] == "CarrierSolveError" and o["error"]["where"] == "liu_like/bad.py:10"
    assert a["events"] == [], a["events"]


# ============================================================================================ FIX-A
RAISING_SCHEME = """import numpy as np
from ai4r_method_api import Outcome


class Truncates:
    def solve(self, prob, x0, opts, trace, la):
        trace.iterate(0, x0)
        prob.residual(np.asarray(x0)[:-1])
        return Outcome(False, x0, 0, "max_iter")
"""


def test_exception_inside_a_trusted_problem_leaves_no_audit_event(tmp_path):
    """A1: the trusted electric_polar F raises on a wrongly sized x (inside paperflow/repro/problems, which the
    guard does not let the job read): a component error at the candidate's line, no 'open.read' audit event, and
    carriers.py keeps no linecache pre-warming."""
    _, doc = electric_case("toy")
    tree = tmp_path / "methods" / "a1"
    (tree / "a1pkg").mkdir(parents=True)
    (tree / "a1pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "a1pkg" / "scheme.py").write_text(RAISING_SCHEME, encoding="utf-8")
    job = _job("e1-raise", {"id": "trunc", "kind": "iteration_scheme", "entry": "a1pkg.scheme:Truncates"},
               problem={"family": "electric_polar/1", "options": {}})
    p, o, a, _ = _driver(tmp_path, doc, job, tree=tree, name="raise")
    assert p.returncode == 3, p.stderr
    assert o["status"] == "component_error" and o["error"]["where"] == "a1pkg/scheme.py:8", o["error"]
    assert a["events"] == [], a["events"]
    assert not hasattr(C, "_prewarm_sources") and "linecache" not in C.__dict__


def test_carrier_family_is_passed_to_the_factory_and_checked(tmp_path):
    """A6: the driver passes job.carriers[name].family as options['family']; the factory refuses a family that does
    not serve the carrier (harness setup error, exit 5) and accepts CARRIER_FAMILIES."""
    _, _, hdoc = thermal_case("toy", "heat")
    with pytest.raises(ValueError, match="family"):
        P.carrier_solve("heat", hdoc, {"family": C.CARRIER_FAMILIES["electric"]})
    assert isinstance(P.carrier_solve("heat", hdoc, {"family": C.CARRIER_FAMILIES["heat"]}), api.CarrierSolve)
    tree = tmp_path / "methods" / "a6"
    tree.mkdir(parents=True)
    job = _job("e1-fam", {"id": "co", "kind": "coordinator", "entry": "nopkg.mod:Nothing"},
               carriers={"heat": {"family": C.CARRIER_FAMILIES["electric"], "options": {}}},
               coupling={"layout": {"blocks": [{"name": "P", "size": 1, "unit": "MW",
                                                "names": ["coupling.P_MW[u1]"]}]}, "x0": [0.0], "params": {}},
               solve_opts={"tol": 1e-9, "max_iter": 10, "norm": "inf", "criterion": "outer_change", "strict": False,
                           "constants": {}, "choices": {}})
    p, o, a, _ = _driver(tmp_path, hdoc, job, tree=tree, name="fam")
    assert p.returncode == 5 and o["status"] == "harness_error", p.stderr
    assert "carrier_iescore_pf/1" in o["error"]["message"] and "heat" in o["error"]["message"]



def test_dev_check_reaches_parent_side_problems_through_the_trusted_root(tmp_path):
    """dev_check with --trusted-root (D2): the driver children get it for their setup, and dev_check's own F2
    replay of a heat_iescore/1 scheme job builds the trusted problem through the staged ports' delegation.  dev_check
    and its children run one interpreter ($AI4R_REPRO_PYTHON, else this one: D1)."""
    from paperflow.repro.kit import stage_kit
    work = tmp_path / "work"
    stage_kit(work / "kit", read_validate=False, extra_packages={"ai4r_problems": PORTS_DIR})
    (work / "methods" / "heatdc" / "heatpkg").mkdir(parents=True)
    (work / "methods" / "heatdc" / "heatpkg" / "__init__.py").write_text("", encoding="utf-8")
    (work / "inputs" / "cases").mkdir(parents=True)
    (work / "inputs" / "jobs").mkdir()
    _, _, hdoc = thermal_case("toy", "heat")
    (work / "inputs" / "cases" / "case.json").write_text(json.dumps(hdoc), encoding="utf-8")
    card = {"paper_id": "heatdc", "components": [{"id": "newton", "rule_family": "newton", "rule_params": {}}]}
    (work / "inputs" / "method_card.approved.json").write_text(json.dumps(card), encoding="utf-8")
    job = _job("e1-heat", {"id": "newton", "kind": "iteration_scheme", "entry": "library:newton"},
               problem={"family": "heat_iescore/1", "options": {"carrier": "heat"}}, x0_rule="case",
               solve_opts={"tol": 1e-10, "max_iter": 50, "norm": "inf", "criterion": "residual", "strict": False,
                           "constants": {}, "choices": {}})
    (work / "inputs" / "jobs" / "e1-heat.json").write_text(json.dumps(job), encoding="utf-8")
    py = os.environ.get("AI4R_REPRO_PYTHON") or sys.executable
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": "0"}
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    if os.environ.get("AI4R_REPRO_PYTHON"):
        env["AI4R_REPRO_PYTHON"] = os.environ["AI4R_REPRO_PYTHON"]
    p = subprocess.run([py, "-I", "-B", str(work / "kit" / "dev_check.py"), "--work", str(work), "--json",
                        str(work / "scratch" / "dc.json"), "--trusted-root", str(REPO)], capture_output=True,
                       text=True, timeout=600, env=env)
    rep = json.loads((work / "scratch" / "dc.json").read_text(encoding="utf-8"))
    checks = {c["id"]: c for c in rep["jobs"][0]["checks"]}
    assert rep["jobs"][0]["ok"], (p.stdout[-2000:], checks)
    assert checks["X1_AUDIT"]["ok"] and checks["F1_INTEGRITY"]["ok"] and checks["L1_DEFAULTED"]["ok"]
    assert checks["F2_REPLAY"]["family"] == "newton" and checks["F2_REPLAY"]["max_deviation"] == 0.0
    assert rep["interpreter"]["dev_check"]["executable"] == py
    p = subprocess.run([py, "-I", "-B", str(work / "kit" / "dev_check.py"), "--work", str(work), "--trusted-root",
                        str(tmp_path / "nowhere")], capture_output=True, text=True, timeout=120, env=env)
    assert p.returncode == 2 and "trusted-root" in p.stderr
