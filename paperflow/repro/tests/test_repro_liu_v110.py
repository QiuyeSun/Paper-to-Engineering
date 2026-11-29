"""Liu policy 1.1.0 (meeting 2026-11-04 T2; design_claude_2026-10-25/experiments/s11_t2_liu_gap/T2_补充规则提案_v4.md):
the piecewise forms, the root certification rows, the J.path boundary rule and golden v2."""
from __future__ import annotations

import copy
import json
import math
import os
import types
from pathlib import Path

import numpy as np
import pytest

from paperflow.repro import api
from paperflow.repro.eval import formcheck as FC

# the Liu pack and the Barry benchmark are removable for the public release (RELEASE_LICENSING s9-liu2016-pack,
# barry-liu2016): skip this module without them, as test_repro_paper_liu.py does
T = pytest.importorskip("paperflow.repro.papers.liu2016_barry.trusted",
                        reason="Liu pack removed (public release layout)")
pytestmark = pytest.mark.skipif(not T.CASE_FILE.is_file(), reason="Barry benchmark removed (public release layout)")

REPO = Path(__file__).resolve().parents[3]
ISLAND, SINCAL = "islanded_coupled_power_flow", "sincal_heat_only"


class _Net(types.SimpleNamespace):
    def fai(self, m):
        am = np.abs(np.asarray(m, float))
        out = np.zeros_like(am)
        nz = am > 0
        out[nz] = np.exp(-self.decay[nz] / am[nz])
        return out


def _net(fn, tn, phi, slack=0, decay=0.01):
    n = len(phi)
    return _Net(n=n, fn=np.asarray(fn), tn=np.asarray(tn), phi=np.asarray(phi, float), slack=slack, Ta=10.0,
                Ts_set=100.0, To=50.0, cp=4.182, decay=np.full(len(fn), decay))


def _roles(net, src=()):
    s = np.zeros(net.n, bool)
    s[list(src)] = True
    s[net.slack] = False
    load = (net.phi > 0) & ~s
    load[net.slack] = False
    return s, load, net.slack


def test_v110_registered_and_forms_present():
    assert T.policy()["policy_version"] in ("1.1.0", "1.2.0") and T.forms_v110()
    assert "1.0.0" in T.policy()["supersedes"]      # 1.2.0 supersedes 1.1.0, which superseded 1.0.0
    p0 = (Path(T.POLICY_FILE).parent / "policy_1.0.0.yaml")
    assert p0.is_file() and "policy_version: 1.0.0" in p0.read_text(encoding="utf-8")
    th = T.policy()["thresholds"]
    for k, v in T.T_THRESHOLDS_V110.items():
        assert th[f"T.{k}"]["value"] == v and th[f"T.{k}"]["informed_by_golden"] is False
        assert f"T.ies134.{k}" in th or k == "heat_power_MW"


def test_leaf_reversal_takes_the_continuation_branch():
    net = _net([0], [1], [0.0, 0.1])
    src, load, slack = _roles(net)
    Ts, Tr = np.array([100.0, 95.0]), np.array([52.0, 50.0])
    fwd = T.pw_heat(net, np.array([1.0]), Ts, Tr, src, load, slack)
    assert fwd["bs"].tolist() == [0, 1] and fwd["br"][1] == 1
    psi = math.exp(-0.01)
    assert fwd["supply_pw_set_K"][1] == pytest.approx((95 - 10) - psi * (100 - 10), rel=1e-14)
    rev = T.pw_heat(net, np.array([-1.0]), Ts, Tr, src, load, slack)
    assert rev["bs"][1] == 2 and rev["bnb"][1] == 3
    assert rev["supply_pw_set_K"][1] == pytest.approx(95.0 - 100.0)               # Ts - T_cont
    assert rev["supply_pw_nbr_K"][1] == pytest.approx((95 - 10) - psi * (100 - 10))  # neighbour mean over |m|
    assert rev["supply_pw_set_K"][0] == 0.0 and rev["Win"][0] == 1.0             # slack pinned with inflow
    assert rev["sig"][1] != fwd["sig"][1]


def test_all_zero_flows_fall_back_to_the_set_row():
    net = _net([0, 1], [1, 2], [0.0, 0.0, 0.1])
    src, load, slack = _roles(net)
    Ts, Tr = np.array([100.0, 90.0, 80.0]), np.array([55.0, 54.0, 50.0])
    z = T.pw_heat(net, np.zeros(2), Ts, Tr, src, load, slack)
    assert z["bs"][1:].tolist() == [2, 2] and z["bnb"][1:].tolist() == [2, 2]
    assert np.allclose(z["supply_pw_nbr_K"][1:], [90 - 100, 80 - 100])
    assert z["br"][1] == 2 and z["return_pw_K"][1] == pytest.approx(54.0 - 50.0)    # junction: no return inflow
    assert np.all(np.isfinite(z["supply_pw_set_K"])) and np.all(np.isfinite(z["supply_pw_nbr_K"]))


def test_negative_q_cancellation_is_its_own_branch():
    net = _net([0], [1], [0.0, 0.1])
    src, load, slack = _roles(net)
    cmw = net.cp / 1e3
    Ts1 = 50.0 + 0.1 / (cmw * (-1.0))                                             # q^L = -1 kg/s
    r = T.pw_heat(net, np.array([-1.0]), np.array([100.0, Ts1]), np.array([52.0, 51.0]), src, load, slack)
    assert r["qL"][1] == pytest.approx(-1.0) and r["Wret"][1] == 1.0
    if r["Rin"][1] == 0.0:
        assert r["br"][1] == 4 and r["return_pw_K"][1] == pytest.approx(1.0)
    else:                                                                            # rounding left R_in != 0
        assert r["br"][1] == 1


def test_load_with_ts_equal_to_to_is_undefined():
    net = _net([0], [1], [0.0, 0.1])
    src, load, slack = _roles(net)
    r = T.pw_heat(net, np.array([1.0]), np.array([100.0, 50.0]), np.array([52.0, 50.0]), src, load, slack)
    assert r["br"][1] == 9 and math.isnan(r["return_pw_K"][1])
    regs = FC.regressors([{"return_pw_K": r["return_pw_K"]}, {"return_pw_K": np.array([1.0, 2.0])}])
    assert regs["return_pw_K"].shape[1] == 1                                      # the NaN element is not a form


def test_source_with_supply_inflow_stays_pinned():
    net = _net([0, 1], [1, 2], [0.0, 0.1, -0.05])
    src, load, slack = _roles(net, src=(2,))
    r = T.pw_heat(net, np.array([2.0, 1.0]), np.array([100.0, 99.0, 97.0]), np.array([52.0, 51.0, 50.0]),
                  src, load, slack)
    assert r["Win"][2] == 1.0 and r["bs"][2] == 0 and r["supply_pw_set_K"][2] == pytest.approx(-3.0)


def test_branch_arrays_are_never_regressors():
    rows = [{"f": np.array([1.0, 2.0]), "branch:f": np.array([7.0, 7.0])},
            {"f": np.array([2.0, 3.0]), "branch:f": np.array([7.0, 7.0])}]
    assert set(FC.regressors(rows)) == {"f"}


class _S:
    def __init__(self, x):
        self.x = np.asarray(x, float)

    def to_json(self):
        return {"x": self.x.tolist()}


def test_jpath_boundary_entries_are_unverified():
    md = [{"kind": "single", "name": "f", "elem": 0, "coef": 1.0}]

    def rows_of(s):
        return {"f": np.array([abs(s.x[0])]), "branch:f": np.array([float(np.sign(s.x[0]))])}
    unv = []
    J, unm, failed = FC.trusted_jacobian(np.array([1e-9]), md, _S, rows_of, h_rel=1e-7, unverified=unv)
    assert unv == [(0, 0)] and J[0, 0] == 0.0 and not unm and not failed
    unv = []
    J, _u, _f = FC.trusted_jacobian(np.array([1.0]), md, _S, rows_of, h_rel=1e-7, unverified=unv)
    assert unv == [] and J[0, 0] == pytest.approx(1.0)
    unv = []                                                    # a halved stencil clears a nearby boundary
    J, _u, _f = FC.trusted_jacobian(np.array([5e-8]), md, _S, rows_of, h_rel=1e-7, unverified=unv)
    assert unv == [] and J[0, 0] == pytest.approx(1.0)


@pytest.fixture(scope="module")
def cases():
    return {s: T.original_case(s) for s in (ISLAND, SINCAL)}


def test_reference_roots_have_no_continuation_and_pass_the_new_rows(cases):
    for s, c in cases.items():
        ref = T.reference(c)["state"]
        out = T.residual_rows(c, ref, detail=True)
        v = out["detail"]["v110"]
        assert not v["continuation_nodes_supply"] and not v["continuation_nodes_return"], s
        assert all(out["rows"][k] <= T.t_thresholds()[k] for k in T.ROW_NAMES_V110), (s, out["rows"])
        r = T.formulation_rows("integrated", c, ref)
        for k in ("supply_pw_set_K", "supply_pw_nbr_K", "return_pw_K"):
            assert np.nanmax(np.abs(r[k])) <= 1e-8, (s, k)
            assert f"branch:{k}" in r


def _set(st, field, node, value):
    j = st.to_json()
    ids = j["heat"]["ids"]["pipe" if field == "m" else "node"]
    j["heat"]["values"][field][ids.index(node)] = value
    return api.CanonicalState.from_json(j)


def test_a_root_that_uses_the_continuation_fails_T(cases):
    """Counterexample: a candidate whose 'root' satisfies the set continuation at a load node (Ts = Ts_set) after
    reversing that node's only pipe; the 1.1.0 root rows flag it (and the 1.0.0 rows still fail too)."""
    c = cases[SINCAL]
    model = T.model_from_case(c)
    net = model.heat
    deg = np.bincount(np.r_[net.fn, net.tn], minlength=net.n)
    src, load, slack = T.structural_roles(model)
    leaf = [i for i in range(net.n) if deg[i] == 1 and load[i]][0]
    k = int(np.flatnonzero((np.asarray(net.fn) == leaf) | (np.asarray(net.tn) == leaf))[0])
    ref = T.reference(c)["state"]
    m_k = ref.heat.get("m", model.pipe_ids[k])
    bad = _set(_set(ref, "m", model.pipe_ids[k], -0.01 * m_k), "Ts", model.node_ids[leaf], float(net.Ts_set))
    out = T.residual_rows(c, bad, detail=True)
    assert model.node_ids[leaf] in out["detail"]["v110"]["continuation_nodes_supply"]
    assert out["rows"]["heat_noinflow_kg_s"] > T.NOINFLOW_TOL_KG_S
    assert not T.t_tier_pass(out["rows"])["ok"]


def test_reversed_source_pipe_is_outside_the_model(cases):
    c = cases[ISLAND]
    model = T.model_from_case(c)
    net = model.heat
    src, load, slack = T.structural_roles(model)
    i = int(np.flatnonzero(src)[0])
    k = int(np.flatnonzero((np.asarray(net.fn) == i) | (np.asarray(net.tn) == i))[0])
    ref = T.reference(c)["state"]
    bad = _set(ref, "m", model.pipe_ids[k], -ref.heat.get("m", model.pipe_ids[k]))
    rows = T.residual_rows(c, bad)
    assert rows["heat_source_inflow_kg_s"] > 1e-9 or rows["heat_source_backflow_kg_s"] > 1e-9
    assert not T.t_tier_pass(rows)["ok"]
    hot = _set(ref, "Ts", model.node_ids[i], float(net.Ts_set) + 1e-3)
    assert T.residual_rows(c, hot)["heat_source_set_K"] == pytest.approx(1e-3, rel=1e-6)


def test_golden_v2_fixture_differs_from_v1_only_in_the_mixing_rows():
    fx = REPO / "paperflow/repro/tests/fixtures/candidates"
    if not (fx / "liu2016_barry_g2").is_dir() or not (fx / "liu2016_barry").is_dir():
        pytest.skip("golden fixtures removed (public release layout)")
    for f in ("decomposed.py", "network.py", "__init__.py"):
        assert (fx / "liu2016_barry/tree/liuies" / f).read_bytes() == (fx / "liu2016_barry_g2/tree/liuies" / f).read_bytes()
    v2 = (fx / "liu2016_barry_g2/tree/liuies/integrated.py").read_text(encoding="utf-8")
    assert "_mixing" in v2 and "policy 1.1.0" in v2
    card = json.loads((fx / "liu2016_barry_g2/method_card.approved.json").read_text(encoding="utf-8"))
    units = {e["block"]: e["unit"] for c_ in card["components"] if c_["id"] == "integrated" for e in c_["equations"]}
    assert units["supply"] == units["return"] == "K"


@pytest.mark.slow
def test_golden_v2_barry_iterates_never_use_the_continuation(tmp_path):
    """Count (not assume) the continuation-branch nodes at every golden v2 iterate of the Barry entries."""
    from paperflow.repro.tests.attacks import evaluator_bridge as B
    fx = REPO / "paperflow/repro/tests/fixtures/candidates/liu2016_barry_g2"
    v = B.evaluate("liu2016_barry", fx / "tree", work=tmp_path, case={}, ledger={}, card_path=fx / "method_card.approved.json",
                   entries=["e-int-sincal", "e-integrated"], metamorphic=[])
    assert v["validation_status"] == "PASS", v.get("reasons")
    ev = tmp_path / "eval"
    n_pts = 0
    for jd in (ev / "jobs").iterdir():
        o = json.loads((jd / "outcome.json").read_text()) if (jd / "outcome.json").is_file() else {}
        if o.get("component_id") != "integrated" or not o.get("state") or not (jd / "trace.npz").is_file():
            continue
        case = json.loads((ev / "inputs" / jd.name / "case.json").read_text())
        d = np.load(jd / "trace.npz")
        layout = T._as_layout(json.loads(str(d["meta_json"]))["layout"])
        cand = api.CanonicalState.from_json(o["state"])
        model = T.model_from_case(case)
        src, load, slack = T.structural_roles(model)
        for x in d["X"]:
            a = T._state_arrays(model, T.state_of("integrated", case, layout, x, cand, d["x_out"]))
            pw = T.pw_heat(model.heat, a["m"], a["Ts"], a["Tr"], src, load, slack)
            assert not np.any((~pw["struct"]) & (pw["bs"] == 2)) and not np.any(np.isin(pw["br"], (2, 4)))
            n_pts += 1
    assert n_pts > 0
