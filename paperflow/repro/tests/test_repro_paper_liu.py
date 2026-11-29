"""WP7: the Liu 2016 (Barry Island) pack - trusted reference, coupling rows, evaluator hooks, state maps, ledger A0,
policy and the IES134 transfer registration.

Trusted side only (no sandbox, no Codex, no network). The Barry benchmark (CC BY 4.0, removable for a public release)
must be present; the IES134 case needs the legacy Demo (skips without it); the anchor check needs the private
literature pack (skips without it). A few seconds in all.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re

import numpy as np
import pytest

from paperflow.repro import api
from paperflow.repro import schema as S
from paperflow.repro.api import library as L

# the Liu pack and the Barry benchmark are removable for a public release (RELEASE_LICENSING.yaml s9-pack-liu2016,
# barry-liu2016): the import itself is guarded, so a tree without the pack skips this module instead of stopping the
# whole pytest session at collection (S9 harden REPAIR-C, findings PORT-1 / REL-1)
T = pytest.importorskip("paperflow.repro.papers.liu2016_barry.trusted",
                        reason="Liu pack removed (public release layout)")

pytestmark = pytest.mark.skipif(not T.CASE_FILE.is_file(), reason="Barry benchmark removed (public release layout)")

ISLAND, SINCAL, IPSA = "islanded_coupled_power_flow", "sincal_heat_only", "ipsa_electric_only"
LIT_PAPER = T.REPO.parent / "literature_pack" / "papers" / "liu2016_barry" / "mineru4"


@pytest.fixture(scope="module")
def led():
    return T.ledger()


@pytest.fixture(scope="module")
def pol():
    return T.policy()


@pytest.fixture(scope="module")
def cases(led):
    return {s: T.original_case(s, led=led) for s in T.STATES}


@pytest.fixture(scope="module")
def island_ref(cases):
    return T.reference(cases[ISLAND], "decomposed")


@pytest.fixture(scope="module")
def doc():
    return T.load_doc()


def _bench_expected(doc, state, gate):
    st = [s for s in doc["states"] if s["state_id"] == state][0]
    return [e for e in st["expected"] if gate in e["gate_ids"]][0]


def _flows(state):
    return {int(p): state.heat.get("m", p) for p in state.heat.ids["pipe"]}


# ============================================================================================ ledger A0
def test_ledger_is_schema_valid_and_registers_the_A0_choices(led):
    from paperflow.repro.inputs import ledger as LG
    assert S.validate(led, "ledger") == [] and LG.check(led) == []
    assert led["paper_id"] == "liu2016_barry" and led["version"] == "A0" and led["mode"] == "gold"
    assert led["approved"] is None                       # approvals live in run dirs / fixtures only
    ids = [e["ledger_id"] for e in led["entries"]]
    keys = [e["key"] for e in led["entries"]]
    assert len(set(ids)) == len(ids) and len(set(keys)) == len(keys)
    st = {}
    for e in led["entries"]:
        st[e["status"]] = st.get(e["status"], 0) + 1
        assert not (e["class"] == "case_data" and e["status"] in ("assumption", "calibrated")), e["key"]
        if e["status"] in ("assumption", "calibrated"):
            assert e["range"] is not None and e["range"][0] <= e["value"] <= e["range"][1], e["key"]
    assert st["calibrated"] == 1 and st["missing"] == 1 and st["figure_curated"] >= 32
    ta = T.ledger_entry("heat.ambient_temperature", led)
    assert (ta["value"], ta["range"], ta["status"], ta["class"]) == (10.0, [9.0, 11.0], "calibrated", "global_physical")
    assert ta["calibration_target"] == "BARRY-C-SLACK"
    pump = T.ledger_entry("heat.pump_power", led)
    assert (pump["value"], pump["status"], pump["range"]) == (0.0, "assumption", [0.0, 0.0])
    tap = T.ledger_entry("electric.transformer[#1].tap_ratio", led)
    assert (tap["value"], tap["status"]) == (1.0, "original_derived")              # nominal: the paper's model
    for k in ("solver.initial_mass_flow", "solver.initial_source1_power", "solver.counting_rule_inner_total",
              "solver.loop_mismatch_in_head", "solver.max_iterations", "solver.tight_tolerance"):
        e = T.ledger_entry(k, led)
        assert e["status"] == "assumption" and e["class"] == "algorithmic", k
    assert T.ledger_entry("heat.friction_model", led)["status"] == "missing"
    assert T.ledger_value("solver.tolerance", led) == 1e-3
    assert T.ledger_entry("solver.convergence_criterion", led)["status"] == "original_extracted"


def test_ledger_K_is_the_frozen_vector_as_data(led):
    K = T.frozen_K(led)                                  # raises unless sha256 == FROZEN_K_SHA256
    assert K.shape == (32,) and T.sha256_vector(K) == T.FROZEN_K_SHA256
    assert all(e["status"] == "assumption" and e["class"] == "global_physical" for e in T._k_entries(led))
    lo, hi = T.K_corner("lo", led), T.K_corner("hi", led)
    assert np.array_equal(hi, K) and np.all(lo < K)      # lo = Shifrinson rough limit, hi = Colebrook = frozen
    assert 0.75 < float(np.min(lo / K)) and float(np.max(lo / K)) < 0.95
    Kr = T.recompute_frozen_K()                          # bitwise on the registering host, round-off elsewhere
    assert float(np.max(np.abs(Kr - K) / K)) <= 1e-12


def test_ledger_rebuild_matches_the_committed_file(led):
    rebuilt = T.build_ledger(verify_K=False)
    assert [e["key"] for e in rebuilt["entries"]] == [e["key"] for e in led["entries"]]
    for a, b in zip(rebuilt["entries"], led["entries"]):
        if a["key"].endswith(".resistance_coefficient"):
            assert abs(a["value"] - b["value"]) <= 1e-12 * b["value"]
            assert all(abs(x - y) <= 1e-12 * y for x, y in zip(a["range"], b["range"]))
            a, b = dict(a, value=0, range=None), dict(b, value=0, range=None)
        assert a == b, a["key"]
    assert {k: v for k, v in rebuilt.items() if k != "entries"} == {k: v for k, v in led.items() if k != "entries"}


# ============================================================================================ gold cases
def test_gold_cases_follow_wp3_and_reproduce_the_adapter_networks(cases, led, doc):
    from iescore.electric import make_ybus
    from iesresults.adapters import barry_liu2016 as B
    from paperflow.repro.inputs import case as C
    for s, c in cases.items():
        assert S.validate(c, "case") == [] and C.check_case(c, led) == [], s
        wp3, missing = C.assemble_state(T.PAPER_ID, s, led)
        assert missing == [] and wp3["carriers"] == c["carriers"]
        assert {p["key"] for p in wp3["params"]} <= {p["key"] for p in c["params"]}
        assert c["starts"]["S0"] == T.start_rule(led)
    m_ipsa = T.model_from_case(cases[IPSA])
    en = B.electric_net(doc, {"vii": 0.5, "viii": 0.3})
    assert abs(make_ybus(en)[0] - make_ybus(m_ipsa.electric)[0]).max() == 0.0
    assert np.array_equal(en.bus[:, :11], m_ipsa.electric.bus[:, :11])
    assert np.array_equal(en.branch, m_ipsa.electric.branch)
    assert np.array_equal(en.gen[:, [0, 1, 2, 5, 6, 7]], m_ipsa.electric.gen[:, [0, 1, 2, 5, 6, 7]])
    m_s = T.model_from_case(cases[SINCAL])
    hn = B.heat_net(doc, {31: 1.0553, 32: 0.3797}, "colebrook", 70.0).with_fixed_K(T.frozen_K(led))
    for f in ("phi", "U", "L_m", "D_mm", "fn", "tn"):
        assert np.array_equal(getattr(hn, f), getattr(m_s.heat, f)), f
    assert np.array_equal(hn.K(), m_s.heat.K()) and (hn.Ta, hn.cp, hn.To, hn.Ts_set, hn.load_return) == \
        (m_s.heat.Ta, m_s.heat.cp, m_s.heat.To, m_s.heat.Ts_set, m_s.heat.load_return)
    m_c = T.model_from_case(cases[ISLAND])
    assert m_c.roles == {"source1": "electric_slack", "source2": "heat_slack", "source3": "fixed"}
    c = T._coupling_constants(m_c)
    assert (c["cm1"], c["Z2"], c["Pcon"], c["P3"]) == (1.3, 8.1, 0.6, {"source3": 0.3})


def test_staging_extras_and_the_registered_start(cases, led):
    ex = T.staging_extras(led)
    assert [p["key"] for p in ex["params"]] == list(T.STAGED_A0)
    s0 = ex["starts"]["S0"]
    # S9 harden REPAIR-C: PQ |V| re-registered 1.0 -> 1.05 pu (the highest generator set point, as the golden card
    # declares; from 1.0 the golden formulation's Jacobian is singular at its first Newton iteration on the island)
    assert (s0["m_kg_s"], s0["Ts_C"], s0["Tr_C"], s0["Vm_pu"], s0["P_source1_MW"]) == (1.0, 70.0, 30.0, 1.05, 0.0)
    vm = T.ledger_entry("solver.initial_voltage_magnitude", led)
    assert (vm["value"], vm["range"]) == (1.05, [1.05, 1.05]) and "informed by the golden" in \
        vm["provenance"]["rationale"]
    st = T.start_state(cases[ISLAND])
    assert [st.electric.get("Vm", b) for b in ("9", "7", "3")] == [1.02, 1.05, 1.05]
    net = T.model_from_case(cases[ISLAND]).electric
    assert s0["Vm_pu"] == max(float(g[5]) for g in net.gen)          # = the highest generator voltage set point
    assert np.all(st.heat.values["m"] == 1.0) and st.coupling["source1"] == {"P_MW": 0.0, "Phi_MW": 0.0}


# ============================================================================================ trusted reference
def test_coupled_reference_reproduces_the_design_probe(island_ref):
    r = island_ref
    h = r["history"]
    assert r["converged"] and r["outer_iterations"] == 14                     # design probe: 14 to <= 1e-9 MW
    assert h[-1]["d_max"] <= 1e-9 < h[-2]["d_max"]
    assert r["final_mismatch_MW"] < 1e-10
    assert h[0]["P1"] == 0.0 and math.isnan(h[1]["d_max"])
    assert 5e-5 < abs(r["coupling"]["source1"]["Phi_MW"] - 1.0553) < 7e-5      # Fig. 12(a): reported, never gated
    assert r["hashes"]["K"] == T.FROZEN_K_SHA256 and not r["state"].coupling
    lit = T.coupled_loop(T.original_case(ISLAND), tol_MW=1e-3, stop="paper_phi1")
    adp = T.coupled_loop(T.original_case(ISLAND), tol_MW=1e-3, stop="max_change")
    assert (lit["outer_iterations"], adp["outer_iterations"]) == (5, 6)         # paper stop: literal vs pair rule


def test_reference_residual_rows_are_below_every_T_threshold(cases, island_ref, pol):
    rows = T.residual_rows(cases[ISLAND], island_ref["state"])
    assert set(rows) == set(T.ROW_NAMES) | (set(T.ROW_NAMES_V110) if T.forms_v110() else set())
    assert T.t_tier_pass(rows)["ok"], rows
    assert max(v for k, v in rows.items()) < 1e-10
    th = pol["thresholds"]
    assert all(th[f"T.{k}"]["value"] == v for k, v in T.t_thresholds().items())
    for s in (SINCAL, IPSA):
        r = T.reference(cases[s])
        assert T.t_tier_pass(T.residual_rows(cases[s], r["state"]))["ok"], s


def test_residual_rows_flag_a_wrong_state(cases, island_ref):
    st = island_ref["state"].to_json()
    bad = copy.deepcopy(st)
    bad["heat"]["values"]["m"][5] += 1e-6                                      # one pipe flow off by 1e-6 kg/s
    rows = T.residual_rows(cases[ISLAND], api.CanonicalState.from_json(bad))
    assert rows["heat_continuity_kg_s"] > 1e-9 and rows["heat_check_fail"] == 1.0
    bad = copy.deepcopy(st)
    i = bad["electric"]["ids"]["bus"].index("9")
    bad["electric"]["values"]["Va"] = [v + 1e-6 if k != i else v for k, v in enumerate(bad["electric"]["values"]["Va"])]
    rows = T.residual_rows(cases[ISLAND], api.CanonicalState.from_json(bad))
    assert rows["electric_MVA"] > 1e-8 and rows["coupling_MW"] > 1e-9          # P1 moves, Phi1 does not follow
    bad = copy.deepcopy(st)
    bad["heat"]["values"]["Tr"] = [v - 10.0 for v in bad["heat"]["values"]["Tr"]]   # T' read as T (Ta = 10)
    assert not T.t_tier_pass(T.residual_rows(cases[ISLAND], api.CanonicalState.from_json(bad)))["ok"]


def _with_nan(st_json, carrier, field, idx=None):
    bad = copy.deepcopy(st_json)
    vals = list(bad[carrier]["values"][field])
    for k in (range(len(vals)) if idx is None else [idx]):
        vals[k] = math.nan
    bad[carrier]["values"][field] = vals
    return api.CanonicalState.from_json(bad)


def test_residual_rows_fail_on_nan_state_components(cases, island_ref, pol):
    """S9 harden round 2 (finding MATH-10): a NaN in the state makes the trusted rows that read it non-finite and the
    T leaves FAIL; neither one NaN nor an all-NaN field is dropped (iescore's own NaN entries - slack continuity,
    stagnant or inactive mixing rows - stay skipped: the reference passes)."""
    from paperflow.repro.eval import physics as PH
    st = island_ref["state"].to_json()
    kw = dict(entry="int.island.tight", state=ISLAND, binding=True, evidence=None)
    heat_rows = ("heat_continuity_kg_s", "heat_power_MW", "heat_loop_rel", "heat_temperature_K")
    for field, idx in (("Tr", None), ("Tr", 3), ("Ts", 0), ("m", 7), ("m", None)):
        rows = T.residual_rows(cases[ISLAND], _with_nan(st, "heat", field, idx))
        for r in heat_rows:
            assert rows[r] == math.inf, (field, idx, r, rows[r])
        assert rows["heat_check_fail"] == 1.0 and not T.t_tier_pass(rows)["ok"]
        tc = {c["id"]: c for c in PH.t_checks(rows, pol, stop="tight", target="original", **kw)}
        gated = [c for c in tc.values() if c["id"].startswith("T.heat") and c["status"] != "REPORT"]
        assert gated and all(c["status"] == "FAIL" for c in gated), (field, idx)
        pc = {c["id"]: c for c in PH.t_checks(rows, pol, stop="paper", target="original", **kw)}
        assert pc["T.heat_temperature_K"]["status"] == "FAIL"           # T.paper rows no longer pass a NaN state
        assert pc["T.heat_temperature_K"]["threshold"] == pol["thresholds"]["T.paper.heat_temperature_K"]["value"]
    rows = T.residual_rows(cases[ISLAND], _with_nan(st, "electric", "Vm", 4))
    assert rows["electric_MVA"] == math.inf                     # the coupling rows read other buses: they stay finite
    rows = T.residual_rows(cases[ISLAND], _with_nan(st, "electric", "Vm", None))
    assert rows["electric_MVA"] == math.inf and rows["coupling_MW"] == math.inf
    rows = T.residual_rows(cases[ISLAND], _with_nan(st, "electric", "Va", None))
    assert rows["electric_MVA"] == math.inf and rows["electric_setpoint_pu"] == math.inf
    # the helpers: an all-NaN row is inf (never 0.0), skipped entries stay skipped, an empty selection is 0.0
    assert T._nanmax([math.nan, math.nan]) == math.inf and T._nanmax([math.nan, 2.0]) == math.inf
    assert T._nanmax([math.nan, -2.0], no_equation=[True, False]) == 2.0
    assert T._nanmax([math.nan], no_equation=[True]) == math.inf and T._nanmax([]) == 0.0
    assert T._strict_max([1.0, math.nan]) == math.inf and T._strict_max([]) == math.inf
    assert T.t_tier_pass(T.residual_rows(cases[ISLAND], island_ref["state"]))["ok"]


def test_assumption_corners_through_the_corner_hook(cases, led, doc):
    tree = {p["pipe"]: p["m_kg_s"] for p in _bench_expected(doc, SINCAL, "BARRY-C-TREE")["pipe_flows"]}
    rev = set(_bench_expected(doc, SINCAL, "BARRY-C-REVERSED")["pipe_sets"][0]["pipes"])

    def leaves(case):
        m = _flows(T.reference(case)["state"])
        return max(abs(m[1] - tree[1]), abs(m[4] - tree[4])), {k for k, v in m.items() if v < 0}
    d0, r0 = leaves(cases[SINCAL])
    assert d0 <= 1e-3 and r0 == rev                                            # base: TREE and REVERSED hold
    ta = T.ledger_entry("heat.ambient_temperature", led)
    for v in ta["range"]:
        c = T.corner(cases[SINCAL], ta, v)
        assert c["carriers"]["heat"]["Ta_C"] == v
        d, r = leaves(c)
        assert d > 1e-3 and r == rev                                           # TREE flips at both Ta corners
    k7 = T.ledger_entry("heat.pipe[7].resistance_coefficient", led)
    c = T.corner(cases[SINCAL], k7, k7["range"][0])                             # one entry moves the whole group
    Kc = np.array([p["K_Pa_s2_per_kg2"] for p in c["carriers"]["heat"]["pipes"]])
    assert np.array_equal(Kc, T.K_corner("lo", led))
    d, r = leaves(c)
    assert d <= 1e-3 and r == rev                                              # the Shifrinson corner keeps both
    c = T.corner(cases[SINCAL], k7, k7["range"][1])
    assert np.array_equal(np.array([p["K_Pa_s2_per_kg2"] for p in c["carriers"]["heat"]["pipes"]]), T.frozen_K(led))
    m0 = T.ledger_entry("solver.initial_mass_flow", led)
    assert T.corner(cases[SINCAL], m0, 2.0)["starts"]["S0"]["m_kg_s"] == 2.0
    same = T.corner(cases[SINCAL], T.ledger_entry("heat.gravity", led), T.G_STD)
    assert same["carriers"] == cases[SINCAL]["carriers"]


def test_relabelled_case_gives_the_permuted_reference(cases, island_ref):
    """The trusted reference is id-agnostic (what M2 relies on): relabel and reorder heat nodes, pipes and buses."""
    c = copy.deepcopy(cases[ISLAND])
    rng = np.random.default_rng(20261029)
    h = c["carriers"]["heat"]
    nmap = {n["id"]: f"n{v}" for n, v in zip(h["nodes"], rng.permutation(len(h["nodes"])) + 100)}
    pmap = {p["id"]: f"p{v}" for p, v in zip(h["pipes"], rng.permutation(len(h["pipes"])) + 500)}
    for n in h["nodes"]:
        n["id"] = nmap[n["id"]]
    for p in h["pipes"]:
        p.update(id=pmap[p["id"]], **{"from": nmap[p["from"]], "to": nmap[p["to"]]})
    h["slack"] = nmap[h["slack"]]
    h["nodes"] = [h["nodes"][i] for i in rng.permutation(len(h["nodes"]))]
    h["pipes"] = [h["pipes"][i] for i in rng.permutation(len(h["pipes"]))]
    e = c["carriers"]["electric"]
    perm = rng.permutation(len(e["bus_ids"]))
    newnum = {int(e["bus"][i][0]): 20 + int(k) for k, i in enumerate(perm)}
    bmap = {e["bus_ids"][i]: f"b{newnum[int(e['bus'][i][0])]}" for i in range(len(e["bus_ids"]))}
    rows = [list(e["bus"][i]) for i in perm]
    for r in rows:
        r[0] = float(newnum[int(r[0])])
    e["bus_ids"], e["bus"] = [bmap[e["bus_ids"][i]] for i in perm], rows
    for g in e["gen"]:
        g[0] = float(newnum[int(g[0])])
    for b in e["branch"]:
        b[0], b[1] = float(newnum[int(b[0])]), float(newnum[int(b[1])])
    for u in c["carriers"]["coupling"]:
        u["bus"], u["heat_node"] = bmap[u["bus"]], nmap[u["heat_node"]]
    r = T.reference(c, "decomposed")
    assert r["outer_iterations"] == island_ref["outer_iterations"]
    a, b = island_ref["state"], r["state"]
    for p in a.heat.ids["pipe"]:
        assert abs(a.heat.get("m", p) - b.heat.get("m", pmap[p])) <= 1e-10 * max(1.0, abs(a.heat.get("m", p)))
    for n in a.heat.ids["node"]:
        assert abs(a.heat.get("Tr", n) - b.heat.get("Tr", nmap[n])) <= 1e-10 * 100
    for bus in a.electric.ids["bus"]:
        assert abs(a.electric.get("Vm", bus) - b.electric.get("Vm", bmap[bus])) <= 1e-10      # policy M2_rel
    for u in ("source1", "source2"):
        for f in ("P_MW", "Phi_MW"):
            x = island_ref["coupling"][u][f]
            assert abs(x - r["coupling"][u][f]) <= 1e-10 * max(1.0, abs(x))
    assert T.t_tier_pass(T.residual_rows(c, b))["ok"]


# ============================================================================================ decomposed coordinator
@pytest.mark.parametrize("variant,paper_n,tight_n", [("pair", 6, 14), ("phi1", 5, 13)])
def test_decomposed_rule_replays_and_reproduces_the_reference_loop(cases, island_ref, variant, paper_n, tight_n):
    c = cases[ISLAND]
    spec = T.coupling_spec(c, "decomposed", variant)
    assert spec["params"]["coupling[source2].z_ratio"] == 8.1
    assert spec["params"]["coupling[source1].heat_to_power_ratio"] == 1.3
    lay = api.Layout.from_json(spec["layout"])
    for tol, strict, n_want in ((1e-3, True, paper_n), (1e-9, False, tight_n)):
        prob = T.decomposed_problem(c, variant=variant)
        tr = api.Trace(None, None, sources={"p": prob}, layout=lay)
        x0 = prob.x0("flat")
        assert list(x0) == spec["x0"]
        tr.bind_start(x0)
        opts = api.SolveOpts(tol, 100, "inf", constants={"relaxation": 1.0}, criterion="outer_change", strict=strict)
        out = L.fixed_point_outer.solve(prob, x0.copy(), opts, tr, None)
        tr.bind_outcome(out.x)
        assert out.converged and out.iterations == n_want, (variant, tol, out.iterations)
        td = api.load_trace(tr.to_npz_bytes())
        rep = L.replay("fixed_point_outer", T.decomposed_problem(c, variant=variant), td.X, {"relaxation": 1.0})
        assert rep["pass"] and rep["max_deviation"] == 0.0
        P1 = td.X[:, 0] / 1.3 if variant == "phi1" else td.X[:, 0]
        hist = island_ref["history"]
        assert max(abs(P1[k] - hist[k]["P1"]) for k in range(1, len(P1))) <= 1e-12   # policy F.decomposed 1e-6 MW


def test_coordinator_hooks_use_the_job_carrier_solves(cases, island_ref, pol):
    c = cases[ISLAND]
    spec = T.job_spec({"id": "dec.island.tight"}, pol["components"]["decomposed"], c, pol)
    assert T.variant_of(spec["coupling"]["layout"]) == "pair" and spec["coupling"]["x0"] == [0.0, 0.0]
    assert spec["carriers"]["heat"]["options"]["setting"] == "iescore_M2_tight"
    spec_i = T.job_spec({}, pol["components"]["integrated"], c, pol)
    assert spec_i == {"solve_with": {"library": "newton", "params": {}}}
    fpp = T.coordinator_map(c, spec)
    X = np.array([[h["P1"], 0.0 if k == 0 else h["Phi2"]] for k, h in enumerate(island_ref["history"])])
    rep = L.replay("fixed_point_outer", fpp, X, {"relaxation": 1.0}, rtol=1e-9, floor=1e-4)
    assert rep["pass"], rep["max_ratio"]               # WP2 carrier solves vs this pack's loop: round-off only
    x = [island_ref["coupling"]["source1"]["P_MW"], island_ref["coupling"]["source2"]["Phi_MW"]]
    st = T.coordinator_state(c, spec, x)
    ref = island_ref["state"]
    assert max(abs(st.get(n) - ref.get(n)) for n in ref.names()) < 1e-9
    assert T.t_tier_pass(T.residual_rows(c, st))["ok"]
    sm = T.state_map("decomposed", case=c, layout=spec["coupling"]["layout"])(np.array(x))
    assert set(sm.coupling) == {"source1", "source2"}


def test_carrier_solvers_follow_the_carrier_solve_convention(cases):
    cs = T.carrier_solvers(cases[ISLAND])
    wrapped = api.CarrierSolve("heat", cs["heat"])
    st = wrapped({"source1": {"Phi_MW": 1.0}, "source3": {"Phi_MW": 0.3 / 0.79}})
    assert set(st.coupling) == {"source2"} and st.heat is not None and wrapped.counts == {"calls": 1}
    st = cs["electric"]({"source2": {"P_MW": 0.5}, "source3": {"P_MW": 0.3}})
    assert set(st.coupling) == {"source1"} and abs(st.coupling["source1"]["P_MW"] - 0.81182) < 1e-4


# ============================================================================================ Liu variables
def _liu_layout(model):
    from iescore.electric import bus_types
    ref, pv, pq = bus_types(model.electric)
    b = model.bus_ids
    slack = int(model.heat.slack)
    src = {model.node_ids.index(u["heat_node"]) for u in model.units.values()}
    loads = [n for i, n in enumerate(model.node_ids) if i != slack and i not in src]
    return api.Layout([
        api.Block("theta", len(pv) + len(pq), "rad", tuple(f"electric.Va[{b[i]}]" for i in list(pv) + list(pq))),
        api.Block("V", len(pq), "pu", tuple(f"electric.Vm[{b[i]}]" for i in pq)),
        api.Block("m", len(model.pipe_ids), "kg/s", tuple(f"heat.m[{p}]" for p in model.pipe_ids)),
        api.Block("Ts_load", len(loads), "K", tuple(f"heat.Tsp[{n}]" for n in loads)),
        api.Block("Tr_load", len(model.node_ids), "K", tuple(f"heat.Trp[{n}]" for n in model.node_ids))])


def test_liu_variable_state_map_round_trips_the_reference(cases, island_ref):
    c = cases[ISLAND]
    model = T.model_from_case(c)
    lay = _liu_layout(model)
    x = T.layout_vector("integrated", lay, island_ref["state"])     # no case: Ta from the reference's case
    Ta = float(model.heat.Ta)
    i = lay.index("heat.Trp[1]")
    assert abs(x[i] - (island_ref["state"].heat.get("Tr", "1") - Ta)) < 1e-12     # T' = T - Ta
    st = T.state_of("integrated", c, lay.to_json(), x)
    ref = island_ref["state"]
    for f in ("Vm", "Va"):
        assert np.allclose(st.electric.values[f], ref.electric.values[f], atol=1e-14, rtol=0)
    for f in ("m", "Ts", "Tr"):                                                   # Ts at sources filled with Ts_set
        assert np.allclose(st.heat.values[f], ref.heat.values[f], atol=1e-12, rtol=0), f
    assert T.t_tier_pass(T.residual_rows(c, st))["ok"]                            # p rebuilt along the spanning tree
    assert T.infer_temperature_basis(lay, x, st, c) == {"Ts_load": "above_ambient", "Tr_load": "above_ambient"}
    canon = [api.Block(b.name, b.size, "K", tuple(n.replace("Tsp", "Ts").replace("Trp", "Tr") for n in b.names))
             for b in lay.blocks[3:]]
    lay_k = api.Layout(list(lay.blocks[:3]) + canon)
    st_k = T.state_of("integrated", c, lay_k, x, cand_state=st)     # canonical names holding T': basis inferred
    assert np.allclose(st_k.heat.values["Tr"], ref.heat.values["Tr"], atol=1e-12, rtol=0)
    lay_abs = api.Layout([api.Block("T", 2, "degC", ("heat.Ts[5]", "heat.Tr[5]"))])
    xa = T.layout_vector("integrated", lay_abs, ref, c)
    assert T.infer_temperature_basis(lay_abs, xa, ref, c) == {"T": "abs_C"}
    x0 = T.layout_vector("integrated", lay, T.start_state(c), c)
    assert np.all(x0[lay.slice("m")] == 1.0) and np.all(x0[lay.slice("V")] == 1.05)
    assert np.allclose(x0[lay.slice("Ts_load")], 70.0 - Ta) and np.allclose(x0[lay.slice("Tr_load")], 30.0 - Ta)
    # the formulation_start hook (F1's registered start, REPAIR-C): S0 in the candidate's layout, the pipe flows
    # times k for 'scaled:<k>' (ies134_transfer.yaml sweeps: temperatures unchanged), the basis inferred from the
    # candidate's own (x, state) pair, refused for names S0 lacks
    assert np.array_equal(T.formulation_start("integrated", lay, c, "flat"), x0)
    assert np.array_equal(T.formulation_start("integrated", lay, c, "registered:S0"), x0)
    x2 = T.formulation_start("integrated", lay, c, "scaled:2")
    im = lay.slice("m")
    assert np.array_equal(x2[im], 2.0 * x0[im])
    assert np.array_equal(np.delete(x2, np.arange(x2.size)[im]), np.delete(x0, np.arange(x0.size)[im]))
    assert "every pipe flow multiplied by the value (temperatures unchanged)" in \
        T.TRANSFER_FILE.read_text(encoding="utf-8")
    xs0 = T.formulation_start("integrated", lay_k, c, "flat", cand_state=st, x=x)  # canonical names holding T'
    assert np.allclose(xs0[lay_k.slice("Tr_load")], 30.0 - Ta, atol=0, rtol=1e-15)
    with pytest.raises(T.LiuPackError):
        T.formulation_start("integrated", lay, c, "case")
    # S9 harden round 5 (FP-4): S0 registers the nodal pressures (p_Pa 0 at every node), so a layout with pressure
    # unknowns (Liu Table 1) gets its registered start; a name S0 does not define is still refused
    lay_p = api.Layout(list(lay.blocks) + [api.Block("p", 1, "Pa", ("heat.p[3]",))])
    xp = T.formulation_start("integrated", lay_p, c, "flat")
    assert np.array_equal(xp[:lay.n], x0) and xp[lay.n] == 0.0
    assert np.array_equal(T.formulation_start("integrated", lay_p, c, "scaled:2")[lay.n:], [0.0])
    lay_e = api.Layout(list(lay.blocks) + [api.Block("e", 1, "pu", ("electric.e[3]",))])
    with pytest.raises(T.LiuPackError):
        T.formulation_start("integrated", lay_e, c, "flat")


def test_derived_and_published_value_hooks(cases, island_ref, doc):
    refs = {s: (island_ref if s == ISLAND else T.reference(cases[s])) for s in T.STATES}
    d = T.derived(cases[IPSA], refs[IPSA]["state"])
    assert abs(d["el_slack_P_MW"] - 0.81182) < 1e-4
    d = T.derived(cases[SINCAL], refs[SINCAL]["state"])
    assert abs(d["heat_slack_nodal_MW"] - d["heat_slack_enthalpy_exact_MW"]) < 1e-12
    results = {f"int.{s}.tight": {"state": s, "component": "integrated", "stop": "tight", "target": "original",
                                  "state_obj": refs[s]["state"], "iterations": 5} for s in T.STATES}
    results["dec.island.paper"] = {"state": ISLAND, "component": "decomposed", "stop": "paper", "target": "original",
                                   "state_obj": None, "iterations": 6}
    ctx = {"results": results, "cases": {f"{s}.json": cases[s] for s in T.STATES}}
    pv = lambda pid: T.published_value({"id": pid}, ctx)   # noqa: E731
    tree = {p["pipe"]: p["m_kg_s"] for p in _bench_expected(doc, SINCAL, "BARRY-C-TREE")["pipe_flows"]}
    assert abs(pv("BARRY-C-TREE.p1") - tree[1]) <= 1e-3 and abs(pv("BARRY-C-TREE.p4") - tree[4]) <= 1e-3
    assert abs(pv("BARRY-C-EL-IPSA") - 0.8118) <= 1e-3
    assert abs(pv("BARRY-C-SLACK") - 0.8100419) < 1e-6 and abs(pv("BARRY-C-LOSS") - 0.0810419) < 1e-6
    assert abs(pv("BARRY-C-COUPLED.P1") - island_ref["coupling"]["source1"]["P_MW"]) < 1e-9
    assert abs(pv("BARRY-C-COUPLED.Phi2") - island_ref["coupling"]["source2"]["Phi_MW"]) < 1e-9
    assert pv("BARRY-R-ITER.pf.decomposed") == 6 and pv("BARRY-C-REVERSED") is None and pv("BARRY-C-T-ROUTE") is None


# ============================================================================================ policy
def test_policy_is_schema_valid_and_matches_the_design(pol):
    assert S.validate(pol, "policy") == []
    assert pol["paper_id"] == "liu2016_barry" and pol["status"] in ("draft", "registered") and \
        pol["redact"] is (pol["policy_version"] >= "1.2.0")       # 1.2.0 (T3): blind run, redact on
    comp = pol["components"]
    assert set(comp) == {"integrated", "decomposed"}
    assert (comp["integrated"]["kind"], comp["integrated"]["rule_family"], comp["integrated"]["jacobian_kind"]) == \
        ("formulation", "newton", "paper")
    assert (comp["decomposed"]["kind"], comp["decomposed"]["rule_family"]) == ("coordinator", "fixed_point_outer")
    assert L.card_rule_params({"rule_family": "fixed_point_outer",
                               "rule_params": comp["decomposed"]["rule_params"]}) == {"relaxation": 1.0}
    states = {s["id"]: s for s in pol["states"]}
    for m in pol["matrix"]:
        assert m["state"] in states and m["component"] in comp and states[m["state"]]["kind"] == m["target"]
    orig = {(m["state"], m["component"], m["stop"]) for m in pol["matrix"] if m["target"] == "original"}
    assert orig == {(s, "integrated", st) for s in T.STATES for st in ("paper", "tight")} | \
        {(ISLAND, "decomposed", "paper"), (ISLAND, "decomposed", "tight")}
    th = pol["thresholds"]
    informed = [k for k in th if k.startswith("AGREE.") or k in ("T.electric_MVA", "T.electric_setpoint_pu",
                "T.heat_continuity_kg_s", "T.heat_loop_rel", "T.heat_temperature_K", "T.coupling_MW", "X.tight_tol")]
    assert len(informed) == 12 and all(th[k]["informed_by_golden"] for k in informed)
    cl = {c["id"]: c for c in pol["claims"]}
    assert (cl["C1"]["kind"], cl["C1"]["compare_to"], cl["C2"]["kind"]) == ("fewer_iterations", "decomposed",
                                                                          "same_fixed_point")
    assert cl["C1"]["counting_rules"] == ["outer_only", "inner_total"]
    assert set(pol["ies134"]["states"]) == {s for s, v in states.items() if v["kind"] == "ies134"}
    assert {r["id"]: r["label"] for r in pol["ies134"]["rules"]}["EH-ONE-WAY"] == "DEGENERATE"
    assert re.fullmatch(r"[0-9a-f]{64}", pol["metamorphic"]["seed_sha256"])
    assert {p["id"] for p in pol["metamorphic"]["plan"]} == {"M1", "M2", "M3"}


def test_policy_thresholds_resolve_through_the_evaluator_lookup(pol):
    RU = pytest.importorskip("paperflow.repro.eval.rules")
    want = {("J", "J_tol"): 1e-6, ("J", "J_fd_rel"): 1e-7, ("J", "J_zero"): 1e-12, ("J", "J_m_skip"): 1e-3,
            ("XM", "XM_tol"): 1e-8, ("X", "tight_tol"): 1e-10, ("X", "max_iter"): 100, ("X", "timeout_s"): 300,
            ("T", "electric_MVA"): 1e-8, ("T", "heat_continuity_kg_s"): 1e-9, ("T", "heat_loop_rel"): 1e-8,
            ("T", "heat_temperature_K"): 1e-8, ("T", "coupling_MW"): 1e-9, ("T", "paper.electric_MVA"): 1e-3,
            ("T", "ies134.heat_continuity_kg_s"): 1e-2, ("F", "F2_rtol"): 1e-9, ("F", "F2_floor"): 1e-13,
            ("M", "M2_rel"): 1e-10, ("M", "M1_delta_lo"): 0.01}
    for (tier, name), v in want.items():
        assert RU.threshold(pol, tier, name) == v, (tier, name)


def test_policy_classifies_the_printed_values(pol, doc):
    pub = {p["id"]: p for p in pol["published"]}
    by_val = {}
    for p in pol["published"]:
        if "value" in p:
            by_val.setdefault(p["value"], set()).add(p["class"])
    assert by_val[1.0553] == {"input"} and by_val[0.3797] == {"input"} and by_val[0.5] == {"input"}
    assert by_val[0.8099] == {"calibration_target"}
    assert {p["gate_id"] for p in pol["published"] if p["gated"]} == {"BARRY-C-EL-IPSA", "BARRY-C-TREE"}
    for g in ("BARRY-C-SLACK", "BARRY-C-LOSS", "BARRY-C-COUPLED", "BARRY-C-LOOP", "BARRY-C-T-ROUTE", "BARRY-R-ITER",
              "BARRY-C-REVERSED", "BARRY-R-OPF"):
        assert not any(p["gated"] for p in pol["published"] if p.get("gate_id") == g), g
    assert all("value" not in p for p in pol["published"] if p["gated"])        # gated values: digests only
    tree = {p["pipe"]: p["m_kg_s"] for p in _bench_expected(doc, SINCAL, "BARRY-C-TREE")["pipe_flows"]}
    ipsa = _bench_expected(doc, IPSA, "BARRY-C-EL-IPSA")["electric_sources"][0]["P_MW"]
    rev = _bench_expected(doc, SINCAL, "BARRY-C-REVERSED")["pipe_sets"][0]["pipes"]
    assert pub["BARRY-C-TREE.p1"]["value_sha256"] == T.published_value_sha256(tree[1])
    assert pub["BARRY-C-TREE.p4"]["value_sha256"] == T.published_value_sha256(tree[4])
    assert pub["BARRY-C-EL-IPSA"]["value_sha256"] == T.published_value_sha256(ipsa)
    assert pub["BARRY-C-REVERSED"]["value_sha256"] == T.published_value_sha256(sorted(rev))
    loop = {p["pipe"]: p["m_kg_s"] for p in _bench_expected(doc, SINCAL, "BARRY-C-LOOP")["pipe_flows"]}
    assert all(pub[f"BARRY-C-LOOP.p{k}"]["value"] == v for k, v in loop.items())
    from paperflow.read import references as R
    keyed = {}
    for p in pol["published"]:
        keyed.setdefault(p.get("key"), []).append(p)
    for r in R.barry_liu2016()["results"]:                                       # every printed result is classified
        got = keyed.get(r["key"], [])
        assert [p for p in got if p.get("value") == r["value"]
                or p.get("value_sha256") == T.published_value_sha256(r["value"])], r


def test_policy_pins_are_current(pol):
    pins = T.compute_pins()
    assert set(pol["pins"]) == set(pins)
    for k, v in pol["pins"].items():
        assert v["path"] == pins[k]["path"]
        assert v["sha256"] is None or v["sha256"] == pins[k]["sha256"], k
    # INTEG: the sealed digest is the one eval/published.sealed_records verifies (canonical JSON of the reference
    # results); the benchmark file is pinned as pins.benchmark_case
    import hashlib
    from paperflow.repro.eval import published as PB
    assert pol["sealed"]["sha256"] == hashlib.sha256(PB._canon(T.sealed_values()["results"])).hexdigest()
    assert pol["pins"]["benchmark_case"]["sha256"] == T.sha256_file(T.CASE_FILE, lf=False)


def test_policy_registers_the_s9_harden_changes(pol, cases):
    """Decision D3 floor (value and derivation), the M3 start vector of formulations (interface I3) and the C1
    report-only recounts, each informed by the golden and disclosed; the policy is registered (2026-10-30, a dedicated
    commit before any Codex IMPL session)."""
    # policy 1.1.0 (T2, 2026-11-06) supersedes 1.0.0 (2026-10-30) by additions only
    assert pol["status"] == "registered" and (pol["registered_date"], pol["policy_version"]) in (
        ("2026-10-30", "1.0.0"), ("2026-11-06", "1.1.0"), ("2026-11-07", "1.2.0"))
    th = pol["thresholds"]["F.F2_coordinator_floor_MW"]
    assert (th["tier"], th["unit"], th["informed_by_golden"]) == ("F", "MW", True)
    net = T.model_from_case(cases[ISLAND]).electric
    fl = T.electric_floor(net)
    assert fl["S_el"] == pytest.approx(1.4920104227228761e4, rel=1e-12)
    eps = float(np.finfo(float).eps)
    assert fl["tol_eff"] == max(1e-12, 10 * eps * fl["S_el"])
    assert th["value"] == pytest.approx(10 * fl["tol_eff"] * float(net.baseMVA), rel=1e-12)
    assert float(net.baseMVA) == 1.0 and 3.3e-10 < th["value"] < 3.32e-10
    m3 = {p["id"]: p for p in pol["metamorphic"]["plan"]}["M3"]["params"]
    heat, el = m3["x0_vector_fields"]                       # heat unknowns, or |V| on a state without them
    assert m3["x0_vector_rel"] == 0.01 and {"heat.m", "heat.Ts", "heat.Tr"} <= set(heat) and el == ["electric.Vm"]
    rc = {c["id"]: c for c in pol["claims"]}["C1"]["decision"]["recount"]
    assert rc["report_only"] is True and rc["mismatch_units"] == ["head_m", "Pa"]
    assert rc["literal"] == {"rule": "outer_only_literal", "name": "coupling.P_MW[source1]",
                             "factor_key": "coupling[source1].heat_to_power_ratio"}
    keys = {e["key"] for e in T.ledger()["entries"]}
    assert {rc["density_key"], rc["gravity_key"], rc["literal"]["factor_key"]} <= keys
    d = pol["disclosure"]
    assert "F.F2_coordinator_floor_MW" in d and "1.74 and" in d and "18.8" in d and "before any Codex run" in d


def test_round4_policy_registers_j_path_and_keeps_disclosure_room(pol):
    """Round 4 (C1 / C5): J.path_rel (informed by the golden, disclosed), J.path_fd_rel and J.path_secant_rel (design
    steps, informed_by_golden false with a source); the disclosure names every informed_by_golden threshold and leaves
    at least 400 of the schema's 4000 characters free."""
    RU = pytest.importorskip("paperflow.repro.eval.rules")
    th = pol["thresholds"]
    assert (th["J.path_rel"]["value"], th["J.path_rel"]["tier"], th["J.path_rel"]["informed_by_golden"]) == \
        (1e-5, "J", True)
    for k in ("J.path_fd_rel", "J.path_secant_rel"):
        assert th[k]["informed_by_golden"] is False and "design step" in th[k]["source"]
    assert (RU.threshold(pol, "J", "path_rel"), RU.threshold(pol, "J", "path_fd_rel"),
            RU.threshold(pol, "J", "path_secant_rel")) == (1e-5, 1e-6, 1e-4)
    d = pol["disclosure"]
    assert len(d) <= 3600, len(d)
    assert pol["status"] == "registered" and "J.path_rel" in d and "Round 4" in d
    for k, v in th.items():
        if not v.get("informed_by_golden"):
            continue
        head, _, leaf = k.rpartition(".")
        assert k in d or (f"{head}.{{" in d and leaf in d), k


def test_round4_ies134_reference_unavailable_rule_is_registered():
    """Round 4 (C3): ies134_transfer.yaml registers the REFERENCE_UNAVAILABLE rule under tiers.AGREE and the failure
    rate's outcomes (informed_by_golden false, with a reason); trusted.ies134_rule decides the H-* rules from the
    evaluator's failure-rate record and leaves them undecided without one."""
    tr = T.transfer()
    ru = tr["tiers"]["AGREE"]["reference_unavailable"]
    assert ru["informed_by_golden"] is False and ru["reason"] and "REFERENCE_UNAVAILABLE" in ru["rule"]
    assert "fail-closed" in ru["rule"]
    fr = tr["tiers"]["failure_rate"]
    assert fr["informed_by_golden"] is False and fr["reason"] and "REFERENCE_UNAVAILABLE" in fr["baseline_outcome"]
    assert "REFERENCE_UNAVAILABLE" in fr["outcome"]
    rules = {r["id"]: r for r in tr["rules"]}
    for label in ("SUPPORTED", "NEGATIVE", "NO_ADVANTAGE", "INCONCLUSIVE"):
        ctx = {"failure_rate": {"label": label}}
        hits = [rid for rid in T.H_ROBUST_RULES if T.ies134_rule(rules[rid], ctx)]
        assert hits == [next(r for r in T.H_ROBUST_RULES if rules[r]["label"] == label)]
    assert T.ies134_rule(rules["H-SUPPORTED"], {}) is None
    assert T.ies134_rule({"id": "PRECONDITION"}, {"failure_rate": {"label": "SUPPORTED"}}) is None


def test_refresh_pins_rewrites_only_the_pins_block(tmp_path):
    """C8: the pin refresher is a repository tool (trusted.refresh_pins, CLI --refresh-pins)."""
    src = T.POLICY_FILE.read_text(encoding="utf-8")
    pins = T.compute_pins()
    stale = re.sub(r"(  trusted: \{path: [^,]+, sha256: )[0-9a-f]{64}", r"\g<1>" + "0" * 64, src, count=1)
    assert stale != src
    f = tmp_path / "policy.yaml"
    f.write_text(stale, encoding="utf-8")
    out = T.refresh_pins(policy_file=f)
    assert out["trusted"]["changed"] is True and out["trusted"]["sha256"] == pins["trusted"]["sha256"]
    new = f.read_text(encoding="utf-8")
    assert T._PINS_BLOCK.sub("", new) == T._PINS_BLOCK.sub("", src)                      # rest kept byte for byte
    assert T.pins_block(pins) in new
    assert not any(v["changed"] for v in T.refresh_pins(policy_file=f).values())         # idempotent
    with pytest.raises(SystemExit):
        T.main([])                                                                         # a command is required
    bad = tmp_path / "nopins.yaml"
    bad.write_text("schema: x\n", encoding="utf-8")
    with pytest.raises(T.LiuPackError):
        T.refresh_pins(policy_file=bad)


def test_policy_anchors_are_found_on_their_pages(pol, tmp_path):
    if not (LIT_PAPER / "content_list.json").is_file():
        pytest.skip("private literature pack absent")
    from paperflow.read import mineru
    from paperflow.repro.kit.cardcheck import Paper
    mineru.write_paper_files(LIT_PAPER, tmp_path)
    paper = Paper(tmp_path)
    anchors = [rp["anchor"] for c in pol["components"].values() for rp in c["rule_params"].values()
               if rp.get("anchor")] + [c["decision"]["anchor"] for c in pol["claims"] if c["decision"].get("anchor")]
    assert len(anchors) == 3
    for a in anchors:
        assert paper.corpus.match(a["quote"]) and a["page"] in paper.corpus.pages_of(a["quote"]), a


def test_seeds_are_canonical_and_checked_against_the_digest(tmp_path):
    seeds = {"M1": 11, "M3": 33, "M2": 22}
    b = T.seeds_bytes(seeds)
    assert b == b'{"M1":11,"M2":22,"M3":33}'
    p = tmp_path / "seeds.json"
    p.write_bytes(b)
    assert T.load_seeds(p, expect_sha256=hashlib.sha256(b).hexdigest()) == {"M1": 11, "M2": 22, "M3": 33}
    with pytest.raises(T.LiuPackError):
        T.load_seeds(p, expect_sha256="0" * 64)
    p.write_bytes(json.dumps(seeds, indent=1).encode())                            # not canonical: refused
    with pytest.raises(T.LiuPackError):
        T.load_seeds(p, expect_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    from paperflow.repro.inputs import case as C
    assert C.seeds_sha256(json.loads(b)) == hashlib.sha256(b).hexdigest()         # WP3's digest = bytes digest


# ============================================================================================ IES134 transfer
def test_transfer_registration_matches_the_policy(pol):
    tr = T.transfer()
    assert tr["schema"] == T.TRANSFER_SCHEMA and tr["paper_id"] == T.PAPER_ID
    assert [s["id"] for s in tr["states"]] == pol["ies134"]["states"]
    hard = [s["timestamp"] for s in tr["states"] if s["kind"] == "hard_heat"]
    assert hard == T._season_times()                       # policy_v3 samples.smoke_fail10, sha256 checked
    assert [T.ies134_state_id(t) for t in hard] == [s["id"] for s in tr["states"]][1:]
    assert {c["id"]: c["label"] for c in tr["claims"] if "label" in c} == {"EH-C1": "DEGENERATE"}
    assert {r["id"] for r in tr["rules"]} == {r["id"] for r in pol["ies134"]["rules"]}
    assert tr["sources"]["hard_sample"]["sha256"] == T.SMOKE_FAIL_SHA256


def test_ies134_abc1_heat_case_and_mechanical_degeneracy():
    from iescore import ies134
    if not ies134.legacy_available():
        pytest.skip("legacy Demo absent (legacy/demo_mef or $IES134_DEMO_DIR)")
    sysres, _ = T._ies134_system(abc=1)
    c = T.ies134_heat_case(sysres, "ies134_abc1", "test")
    assert S.validate(c, "case") == [] and c["kind"] == "ies134"
    r = T.reference(c)
    assert T.t_tier_pass(T.residual_rows(c, r["state"]))["ok"]
    m = np.array([r["state"].heat.get("m", p) for p in T.model_from_case(c).pipe_ids])
    from iescore.thermal import ThermalOptions, solve_thermal
    direct = solve_thermal(sysres.heat_net, ThermalOptions(**T.TIGHT_KW), "decoupled", None, fallback=True)
    assert float(np.max(np.abs(m - direct.m))) <= 1e-9                         # K as data is exact for Shifrinson
    rec = T.eh_degeneracy(sysres)
    assert rec["label"] == "DEGENERATE" and rec["J_he_identically_zero"] and rec["system_outer_passes"] == 1
    assert T.ies134_rule({"id": "EH-ONE-WAY"}, {}) is True and T.ies134_rule({"id": "H-SUPPORTED"}, {}) is None


# ============================================================================================ S9 harden round 3
def _kelvin_layout(model):
    """A heat layout in kelvin under the canonical names (m, Ts, Tr), as an honest Kelvin formulation writes it."""
    return api.Layout([api.Block("m", len(model.pipe_ids), "kg/s", tuple(f"heat.m[{p}]" for p in model.pipe_ids)),
                       api.Block("Ts", len(model.node_ids), "K", tuple(f"heat.Ts[{n}]" for n in model.node_ids)),
                       api.Block("Tr", len(model.node_ids), "K", tuple(f"heat.Tr[{n}]" for n in model.node_ids))])


def test_round3_maps_follow_the_candidates_temperature_basis(cases):
    """MATH-2 / MATH-1 / MATH-4: layout_vector (the XM root), formulation_start (with the candidate's own flat start
    x0 for a sweep start built before the run) and canonical_offset (M3, XM.path) all take the candidate's basis from
    candidate_basis; without the candidate's pair the naming convention (degC under Ts / Tr) stays."""
    c = cases[SINCAL]
    model = T.model_from_case(c)
    ref = T.reference(c)["state"]
    lay = _kelvin_layout(model)
    its, itr = lay.slice("Ts"), lay.slice("Tr")
    x_c = T.layout_vector("integrated", lay, ref, c)                          # naming convention: degC
    x_k = x_c.copy()
    x_k[its] += 273.15
    x_k[itr] += 273.15
    st = T.state_of("integrated", c, lay, x_k, cand_state=ref)               # the candidate's own pair
    assert np.allclose(st.heat.values["Ts"], ref.heat.values["Ts"], atol=1e-11, rtol=0)
    root = T.layout_vector("integrated", lay, ref, c, cand_state=ref, x=x_k)
    assert np.allclose(root, x_k, atol=1e-11, rtol=0)                         # the XM root in kelvin
    off = T.canonical_offset("integrated", lay, c, cand_state=ref, x=x_k)
    assert np.all(off[its] == -273.15) and np.all(off[itr] == -273.15) and np.all(off[lay.slice("m")] == 0.0)
    assert np.all(T.canonical_offset("integrated", lay, c) == 0.0)            # no pair: degC by the names
    x0k = T.formulation_start("integrated", lay, c, "flat", cand_state=ref, x=x_k)
    assert np.allclose(x0k[its], 70.0 + 273.15) and np.allclose(x0k[itr], 30.0 + 273.15)
    assert T.infer_basis_from_start(lay, x0k, c) == {"Ts": "abs_K", "Tr": "abs_K"}
    x2 = T.formulation_start("integrated", lay, c, "scaled:2", x0=x0k)        # the sweep start from x0 alone
    assert np.array_equal(x2[its], x0k[its]) and np.allclose(x2[lay.slice("m")], 2.0)
    # T - Ta under the canonical names (Liu's T')
    Ta = float(model.heat.Ta)
    x_a = x_c.copy()
    x_a[its] -= Ta
    x_a[itr] -= Ta
    assert np.allclose(T.layout_vector("integrated", lay, ref, c, cand_state=ref, x=x_a), x_a, atol=1e-11, rtol=0)
    assert np.all(T.canonical_offset("integrated", lay, c, cand_state=ref, x=x_a)[its] == Ta)


def test_round3_formulation_rows_are_the_physics_and_vanish_at_the_root(cases, island_ref):
    """SEC-1: the XM.path forms agree with residual_rows (continuity element by element at a state off the root; the
    row maxima at the root) and vanish at the trusted root; the loop span has one element per chord."""
    c = cases[SINCAL]
    model = T.model_from_case(c)
    s0 = T.start_state(c)
    rows = T.formulation_rows("integrated", c, s0)
    det = T.residual_rows(c, T.complete_state(c, s0), detail=True)["detail"]
    cont = np.asarray(det["heat_residuals"]["continuity"], float)
    fin = np.isfinite(cont)
    assert np.allclose(rows["heat_continuity_kg_s"][fin], cont[fin], rtol=1e-12, atol=1e-12)
    net = model.heat
    dT = np.where(np.asarray(net.phi) < 0, net.Ts_set - 30.0, 70.0 - net.To)
    hp = rows["heat_power_MW"]
    ok = np.isfinite(hp) & (np.asarray(net.phi) >= 0)
    assert np.allclose(hp[ok], -rows["heat_continuity_kg_s"][ok] * net.cp * dT[ok] / 1e3, rtol=1e-12, atol=1e-12)
    assert rows["span:loop_Pa"].size == net.m - net.n + 1 and np.max(np.abs(rows["span:loop_Pa"])) > 1.0
    # round 5 (FP-4): S0 carries the nodal pressures (0 Pa), so the pipe law with the state's own p is a form there
    K = np.asarray(net.K_at(s0.heat.values["m"]), float)
    assert np.allclose(rows["law_pipe_Pa"], -K * 1.0 * 1.0, rtol=1e-15, atol=0)
    for st_id, ref in ((SINCAL, T.reference(c)["state"]), (ISLAND, island_ref["state"])):
        r = T.formulation_rows("integrated", cases[st_id], ref)
        for k, v in r.items():
            if k.startswith("branch:"):              # policy 1.1.0 active-set signatures, not physics
                continue
            v = v[np.isfinite(v)]
            scale = 1e-6 if k.startswith("span:") else 1e-8
            assert v.size == 0 or float(np.max(np.abs(v))) <= scale, (st_id, k, float(np.max(np.abs(v))))
    rr = T.residual_rows(cases[ISLAND], island_ref["state"])
    r = T.formulation_rows("integrated", cases[ISLAND], island_ref["state"])
    assert max(np.nanmax(np.abs(r["el_P_MW"])), np.nanmax(np.abs(r["el_Q_Mvar"]))) <= max(rr["electric_MVA"], 1e-12) \
        * 10
    with pytest.raises(T.LiuPackError):
        T.formulation_rows("decomposed", c, s0)


def test_round3_ies134_cases_carry_the_heat_parameters_and_their_ledger():
    """MATH-3: an IES134 case lists the heat keys of the original cases (computed from its own carrier and S0) with
    ids I134-<state>-<n>; the transfer ledger recomputes them, so L1 passes on the staged case, fails on a tampered
    value and on a read of a key no IES134 case lists."""
    from iescore import ies134
    from paperflow.repro.eval import ledgercheck as LC
    if not ies134.legacy_available():
        pytest.skip("legacy Demo absent (legacy/demo_mef or $IES134_DEMO_DIR)")
    c = T.ies134_cases(include_hard=False)[0]
    assert S.validate(c, "case") == [] and c["params"] == T.ies134_params(c)
    by = {p["key"]: p for p in c["params"]}
    h = c["carriers"]["heat"]
    assert by["heat.ambient_temperature"]["value"] == h["Ta_C"] and by["heat.specific_heat"]["value"] == 4186.0
    assert by["heat.slack_node"]["value"] == h["slack"] and by["solver.tolerance"]["value"] == 1e-3
    pipe = h["pipes"][0]
    assert by[f"heat.pipe[{pipe['id']}].resistance_coefficient"]["value"] == pipe["K_Pa_s2_per_kg2"]
    loads = [n for n in h["nodes"] if n["id"] != h["slack"] and n["phi_MW"] != 0.0]
    assert sum(1 for k in by if k.endswith("].heat_load")) == len(loads)
    orig = {re.sub(r"\[[^\]]*\]", "[*]", p["key"]) for st in (SINCAL, ISLAND) for p in T.original_case(st)["params"]}
    assert {re.sub(r"\[[^\]]*\]", "[*]", k) for k in by} <= orig
    assert all(p["ledger_id"].startswith("I134-abc1-") for p in c["params"])
    led = T.ies134_ledger([c])
    assert LC.l1_check(led, [c], {"heat.ambient_temperature", "heat.specific_heat"})["status"] == "PASS"
    assert LC.l1_check(led, [c], {"heat.pump_power"})["status"] == "FAIL"
    bad = copy.deepcopy(c)
    next(p for p in bad["params"] if p["key"] == "heat.ambient_temperature")["value"] = 10.0
    assert LC.l1_check(led, [bad], set())["status"] == "FAIL"


# ============================================================================================ round 5 (FP-1, FP-2, FP-4)
def _off_root_states(c, n=24, seed=5):
    """Heat states around the SINCAL reference: flows times 1 + 0.05 u, temperatures moved by up to 2 K."""
    model = T.model_from_case(c)
    ref = T.reference(c)["state"].heat
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        m = np.asarray(ref.values["m"], float) * (1.0 + 0.05 * rng.uniform(-1, 1, len(model.pipe_ids)))
        Ts = np.asarray(ref.values["Ts"], float) + 2.0 * rng.uniform(-1, 1, len(model.node_ids))
        Tr = np.asarray(ref.values["Tr"], float) + 2.0 * rng.uniform(-1, 1, len(model.node_ids))
        out.append(api.CanonicalState(heat=api.CanonicalState.thermal("heat", model.node_ids, model.pipe_ids, m, Ts,
                                                                      Tr)))
    return model, out


def _literal_rows(model, st, T_off):
    """Liu Eqs. (5), (6), (8) and (25) exactly as printed, written from the case's network (not from
    formulation_rows): absolute temperatures T + T_off - Ta (T_off = Ta: degC, Ta + 273.15: K), the mixing
    coefficient of Eq. (8) the OUTFLOW sum m_out, and the heat power of a fixed source with the nodal Ts_i."""
    net = model.heat
    n, Ta, To, Tset = net.n, float(net.Ta), float(net.To), float(net.Ts_set)
    cmw = float(net.cp) / 1e3
    m = np.asarray(st.heat.values["m"], float)
    Ts = np.asarray(st.heat.values["Ts"], float) - Ta + T_off       # absolute in the chosen basis
    Tr = np.asarray(st.heat.values["Tr"], float) - Ta + T_off
    To_b, Tset_b = To - Ta + T_off, Tset - Ta + T_off
    phi = np.asarray(net.phi, float)
    slack = int(net.slack)
    src = phi < 0
    src[slack] = False
    load = (phi > 0) & ~src
    load[slack] = False
    fn, tn = np.asarray(net.fn, int), np.asarray(net.tn, int)
    up, dn = np.where(m >= 0, fn, tn), np.where(m >= 0, tn, fn)
    w, psi = np.abs(m), np.asarray(net.fai(m), float)
    Am = np.zeros(n)
    np.add.at(Am, tn, m)
    np.add.at(Am, fn, -m)
    inj, ld = np.where(src, -Am, 0.0), np.where(load, Am, 0.0)
    sup, ret, hp = np.zeros(n), np.zeros(n), np.zeros(n)
    for i in range(n):
        ins = [p for p in range(len(m)) if dn[p] == i]              # supply pipes ending at i
        outs = [p for p in range(len(m)) if up[p] == i]
        Tend_s = sum(w[p] * ((Ts[up[p]] - T_off) * psi[p] + T_off) for p in ins)          # Eq. (6)
        sup[i] = cmw * ((sum(w[p] for p in outs) + ld[i]) * Ts[i] - Tend_s - inj[i] * Tset_b)   # Eq. (8), m_out
        Tend_r = sum(w[p] * ((Tr[dn[p]] - T_off) * psi[p] + T_off) for p in outs)
        mout_r = sum(w[p] for p in ins) + (inj[i] if i != slack else -Am[i])
        if i == slack:
            mout_r = sum(w[p] for p in outs) + ld[i]
        ret[i] = cmw * (mout_r * Tr[i] - Tend_r - ld[i] * To_b)
        To_i = Tr[i] if src[i] else To_b                            # Eq. (25), To = Tr at a source (Eq. 18)
        hp[i] = phi[i] - cmw * Am[i] * (Ts[i] - To_i)
    others = np.arange(n) != slack
    return {"supply": sup[others], "return": ret, "heat_power": hp[others]}


def test_round5_mixing_rows_as_printed_in_absolute_temperature_fit_the_trusted_forms(cases):
    """FP-1: Liu Eqs. (6) and (8) as printed - absolute degC (or K) with the outflow coefficient sum m_out - are a
    constant multiple of one trusted form at points off the root (the T' row plus T_off (coef - inflow)); without the
    absolute-basis forms the junction rows fail the single-element fit, as the review found (0.16 - 0.49).  FP-2: the
    heat power of Eq. (25) with the nodal Ts at a fixed source fits heat_power_nodalTs_MW, not heat_power_MW."""
    from paperflow.repro.eval import formcheck as FC
    c = cases[SINCAL]
    model, states = _off_root_states(c)
    rows = [T.formulation_rows("integrated", c, st) for st in states]
    regs, idx = FC.regressors_idx(rows)
    old = {k: v for k, v in regs.items() if "_abs" not in k and "nodalTs" not in k}
    Ta = float(model.heat.Ta)
    src_rows = [k for k, i in enumerate(np.flatnonzero(np.arange(model.heat.n) != int(model.heat.slack)))
                if float(model.heat.phi[i]) < 0]
    assert src_rows, "SINCAL has fixed sources"
    for T_off in (Ta, Ta + 273.15):
        lit = [_literal_rows(model, st, T_off) for st in states]
        for blk in ("supply", "return", "heat_power"):
            F = np.array([r[blk] for r in lit])
            new_fit = FC.fit_models(F, regs, idx)
            assert max(md["r"] for md in new_fit) <= 1e-10, (blk, T_off, max(md["r"] for md in new_fit))
            old_fit = FC.fit_models(F, old)
            worst_old = max(md["r"] for md in old_fit)
            assert worst_old > 1e-3, (blk, T_off, worst_old)          # the forms before round 5 did not hold them
            if blk == "heat_power":
                assert all(new_fit[k]["name"] == "heat_power_nodalTs_MW" for k in src_rows)
    # at the root every new form vanishes like the old ones
    ref = T.reference(c)["state"]
    r = T.formulation_rows("integrated", c, ref)
    for k in [k for k in r if ("_abs" in k or "nodalTs" in k) and not k.startswith("branch:")]:
        v = r[k][np.isfinite(r[k])]
        assert v.size and float(np.max(np.abs(v))) <= 1e-8, (k, float(np.max(np.abs(v))))


def test_round5_slack_heat_from_the_slack_supply_unknown_is_a_trusted_form(cases, island_ref):
    """FP-2: Eq. (18) slack heat Phi2 built from the slack's own Ts unknown (pinned by its supply_pin row) gives the
    el_P_slackTs_MW form: equal to el_P_MW everywhere but the coupled generator's bus, where it differs by
    -(Phi2(Ts_slack) - Phi2(Ts_set)) / Z2."""
    c = cases[ISLAND]
    model = T.model_from_case(c)
    ref = island_ref["state"]
    hs = ref.heat
    Ts = np.asarray(hs.values["Ts"], float).copy()
    slack = int(model.heat.slack)
    Ts[slack] += 0.5
    st = api.CanonicalState(electric=ref.electric, heat=api.CanonicalState.thermal(
        "heat", model.node_ids, model.pipe_ids, hs.values["m"], Ts, hs.values["Tr"]))
    r = T.formulation_rows("integrated", c, st)
    a, b = r["el_P_MW"], r["el_P_slackTs_MW"]
    diff = np.where(np.isfinite(a), b - a, 0.0)
    cc = T._coupling_constants(model)
    m = np.asarray(hs.values["m"], float)
    Am_slack = float(np.sum(m[np.asarray(model.heat.tn) == slack]) - np.sum(m[np.asarray(model.heat.fn) == slack]))
    cmw = float(model.heat.cp) / 1e3
    d_phi2 = cmw * (-Am_slack) * 0.5
    want = T.coupling_P2(cc, d_phi2) - T.coupling_P2(cc, 0.0)
    nz = np.flatnonzero(np.abs(diff) > 0)
    assert nz.size == 1 and abs(diff[nz[0]] - want) <= 1e-12 * max(1.0, abs(want)), (diff[nz], want)
    assert np.allclose(np.nan_to_num(r["el_P_MW"]), np.nan_to_num(T.formulation_rows("integrated", c, ref)["el_P_MW"]))


def test_round5_start_registers_the_nodal_pressures(led, cases):
    """FP-4: S0 lists the nodal pressure p_Pa (ledger solver.initial_pressure, 0 Pa, a design rule not tuned on the
    golden), staged with the A0 start keys; start_state carries p at every node; the IES134 cases list it too."""
    e = T.ledger_entry("solver.initial_pressure", led)
    assert (e["value"], e["unit"], e["range"], e["status"]) == (0.0, "Pa", [0.0, 0.0], "assumption")
    assert "not tuned on any golden" in e["provenance"]["rationale"]
    assert "solver.initial_pressure" in T.STAGED_A0
    for sid, c in cases.items():
        assert c["starts"]["S0"]["p_Pa"] == 0.0, sid
        assert {p["key"]: p["value"] for p in c["params"]}["solver.initial_pressure"] == 0.0
    st = T.start_state(cases[SINCAL])
    assert np.array_equal(st.heat.values["p"], np.zeros(len(T.model_from_case(cases[SINCAL]).node_ids)))
    assert T.start_state(cases[IPSA]).heat is None
    old = copy.deepcopy(led)
    old["entries"] = [x for x in old["entries"] if x["key"] != "solver.initial_pressure"]
    assert "p_Pa" not in T.start_rule(old)                       # a ledger without the entry: no pressure start


def test_round5_transfer_registers_per_state_counting_and_method_failures():
    """SEC-4: ies134_transfer.yaml counts each state once (the S0 run decides, the abc1 sweep is reported) and counts
    only a non-converged M2 (trusted.ReferenceNotConverged) as an M2 failure; other reference exceptions stay
    REFERENCE_ERROR.  The trusted tight solves raise ReferenceNotConverged, marked method_failure."""
    tr = T.transfer()
    fr = tr["tiers"]["failure_rate"]
    assert "one unit each" in fr["population"] and "never counted" in fr["population"]
    assert "ReferenceNotConverged" in fr["baseline_outcome"] and "Round 5 (SEC-4)" in fr["reason"]
    ru = tr["tiers"]["AGREE"]["reference_unavailable"]["rule"]
    assert "method_failure" in ru and "REFERENCE_ERROR" in ru
    assert issubclass(T.ReferenceNotConverged, T.LiuPackError) and T.ReferenceNotConverged.method_failure is True
    assert getattr(T.LiuPackError("x"), "method_failure", False) is False
    assert "Round 5" in T.policy()["disclosure"]


def test_round7_pressure_head_and_units_map_through_rho_g(cases, island_ref):
    """S9 harden round 7 (FP-1): Liu Table 1's pressure head H (heat.H[node], m) and a heat.p block in metres, kPa,
    MPa or bar map to the canonical Pa through rho g (the carrier's rho, the ledger's heat.gravity = G_STD) or the
    unit's factor, both ways: layout_vector gives the trusted root and F1's registered start (S0 p_Pa / scale) in the
    candidate's unit, state_map takes it back, and the metre pipe-law row is law_pipe_Pa / (rho g)."""
    c = cases[SINCAL]
    model = T.model_from_case(c)
    rho = float(model.heat.rho)
    assert T.ledger_value("heat.gravity") == T.G_STD and rho == T.ledger_value("heat.density")
    others = [n for i, n in enumerate(model.node_ids) if i != int(model.heat.slack)]
    ref = T.reference(c)["state"]
    p_ref = np.array([ref.heat.get("p", n) for n in others])
    assert np.max(np.abs(p_ref)) > 1.0
    for names, unit, scale in (("H", "m", rho * T.G_STD), ("p", "m", rho * T.G_STD), ("p", "kPa", 1e3),
                               ("p", "bar", 1e5), ("p", "Pa", 1.0), ("p", "", 1.0)):
        lay = api.Layout([api.Block("m", len(model.pipe_ids), "kg/s", tuple(f"heat.m[{p}]" for p in model.pipe_ids)),
                          api.Block("h", len(others), unit, tuple(f"heat.{names}[{n}]" for n in others))])
        x = T.layout_vector("integrated", lay, ref, c)
        assert np.allclose(x[lay.slice("h")], p_ref / scale, rtol=1e-14, atol=0), (names, unit)
        st = T.state_of("integrated", c, lay, x)
        assert np.allclose([st.heat.get("p", n) for n in others], p_ref, rtol=1e-14, atol=1e-9), (names, unit)
        x0 = T.formulation_start("integrated", lay, c, "flat")
        assert np.all(x0[lay.slice("h")] == T.start_rule()["p_Pa"] / scale), (names, unit)
    lay_h = api.Layout([api.Block("H", len(others), "m", tuple(f"heat.H[{n}]" for n in others))])
    xh = T.layout_vector("integrated", lay_h, ref, c) * 1.01                    # off the root
    sh = T.state_of("integrated", c, lay_h, xh)
    rows = T.formulation_rows("integrated", c, T.complete_state(c, api.CanonicalState(heat=api.CarrierState(
        "heat", {"node": model.node_ids, "pipe": model.pipe_ids},
        {"m": ref.heat.values["m"], "Ts": ref.heat.values["Ts"], "Tr": ref.heat.values["Tr"],
         "p": sh.heat.values["p"]}))))
    H = np.zeros(model.heat.n)
    H[[model.node_ids.index(n) for n in others]] = xh
    fn, tn = np.asarray(model.heat.fn, int), np.asarray(model.heat.tn, int)
    m = np.asarray(ref.heat.values["m"], float)
    K = np.asarray(model.heat.K_at(m), float)
    metre_rows = (H[fn] - H[tn]) - K * m * np.abs(m) / (rho * T.G_STD)        # the candidate's Eq. (3) rows
    assert np.allclose(rows["law_pipe_Pa"] / (rho * T.G_STD), metre_rows, rtol=1e-12, atol=1e-12)
    no_case = api.Layout([api.Block("H", 1, "m", (f"heat.H[{others[0]}]",))])
    with pytest.raises(T.LiuPackError, match="heat carrier"):
        T._pressure_scale("H", "m", None)
    assert T.layout_vector("integrated", no_case, island_ref["state"]).shape == (1,)   # rho from the reference's case


def test_round7_reference_pressure_row_is_a_trusted_form(cases):
    """S9 harden round 7 (FP-2): with p at every node, the reference-pressure row at Liu's given node (the heat slack)
    is p_pin_Pa = p_slack - S0 p_Pa (NaN elsewhere), as supply_pin_K pins Ts; it vanishes at the trusted root and is
    absent for a state without pressures."""
    c = cases[SINCAL]
    model = T.model_from_case(c)
    slack = int(model.heat.slack)
    ref = T.complete_state(c, T.reference(c)["state"])
    r = T.formulation_rows("integrated", c, ref)
    pin = r["p_pin_Pa"]
    assert np.isfinite(pin).sum() == 1 and pin[slack] == 0.0
    vals = dict(ref.heat.values)
    p = np.array(vals["p"], float)
    p[slack] = 125.0
    vals["p"] = p
    off = api.CanonicalState(heat=api.CarrierState("heat", {"node": model.node_ids, "pipe": model.pipe_ids}, vals))
    assert T.formulation_rows("integrated", c, off)["p_pin_Pa"][slack] == 125.0 - T.start_rule()["p_Pa"]
    s0 = T.start_state(c)
    assert T.formulation_rows("integrated", c, s0)["p_pin_Pa"][slack] == 0.0
    no_p = api.CanonicalState(heat=api.CarrierState("heat", {"node": model.node_ids, "pipe": model.pipe_ids},
                                                    {k: v for k, v in s0.heat.values.items() if k != "p"}))
    assert "p_pin_Pa" not in T.formulation_rows("integrated", c, no_p)


def test_round7_policy_discloses_the_pressure_forms(pol):
    """Round 7: the head and reference-pressure forms are disclosed (informed_by_golden false, with the reason), no
    threshold changed, the policy is registered and the disclosure keeps its room."""
    d = pol["disclosure"]
    assert pol["status"] == "registered" and "Round 7" in d and "p_pin_Pa" in d and "rho g H" in d
    assert "Registered 2026-10-30 by the parent in a dedicated commit" in d
    assert "informed_by_golden false" in d.split("Round 7", 1)[1] and len(d) <= 3600
