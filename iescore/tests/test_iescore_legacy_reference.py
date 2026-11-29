"""Legacy-profile regression against the in-repo reference states (cases/reference/iescore_legacy_abc1-4.json).

The reference holds key arrays of the legacy Octave runs of the unmodified Demo numeric part at abc = 1..4, at
the default stopping tolerances and at tight tolerances (Tol_ERROR_C/H 1e-9, Tol_ERROR_G 1e-8).  iescore with
profile 'legacy', topology DEMO and the Demo control must reproduce the tight states to round-off and the
default states to the legacy stopping error.  Same-implementation caveat: this checks that iescore solves the
equations the Demo solves, not that those equations are physically right.
"""
import json
import os
from pathlib import Path

import numpy as np
import pytest
from iescore_testkit import REPO, needs_legacy

from iescore import ies134
from iescore.system import solve_system
from iescore_testkit import raw, reference  # noqa: F401  (pytest fixtures)

ABC = (1, 2, 3, 4)
# Registered S6 gates (cases/s6/policy_v2.yaml, signoff item SO-7) that this file computes run only with
# AI4R_S6_GATE_RUN=1: every such run is a gate execution that rule R5 logs in the S6 result manifest.
# * The TIGHT comparison of test_legacy_profile_reproduces_octave_state, as a whole (the mark on its parameter): it
#   holds the engine, at its defaults, to the reference of IES134-LEG-TIGHT (the tight states) at that gate's bounds.
#   Its electric entries use the gate's electric setting in policy_v2 (the electric solve at its default
#   tolerance reproduces the legacy MATPOWER Newton iterate that the tight states hold: run setting
#   iescore_electric_matpower_iterate), with heat, cold and gas at the engine defaults (electric outputs within
#   1.5e-14 p.u. of the gate's), and its heat, cold and gas entries hold the engine at its defaults to the
#   gate's reference at the gate's bounds, which bears on those quantities of the gate as well (the engine-only
#   default-vs-tight gaps of the cold and gas entries lie orders of magnitude below the bounds). No entry of the
#   tight comparison is this regression test's own.
# * The heat entries (LEG_DEFAULT_GATE_ENTRIES) of the DEFAULT comparison: IES134-LEG-DEFAULT gates exactly those
#   (engine defaults vs the default-tolerance states, test_tolerances.default); the gas, cold and electric entries
#   of the default comparison stay this test's own (the gate's 'compared' text says so). The guard inside the test
#   is not conditioned on the kind, so it holds in a tight run too.
# * The two tests decorated with @s6_gate("IES134-LEG-DEFAULT") compute parts of that gate (engine defaults vs the
#   default-state heat flows and slack power, at its bounds 0.01 t/h and 1e-4 MW) and run only on request as a whole.
S6_GATE_ENV = "AI4R_S6_GATE_RUN"
LEG_DEFAULT_GATE_ENTRIES = ("m_pipeH", "Ts_H", "Tr_H", "HS1_H")


def s6_gate(*gate_ids):
    return pytest.mark.skipif(os.environ.get(S6_GATE_ENV) != "1", reason=(
        f"executes registered S6 gate(s) {', '.join(gate_ids)} (the policy in force, cases/s6/policy_v<N>.yaml): a "
        f"gate execution that rule R5 logs in the S6 result manifest (SO-7); set {S6_GATE_ENV}=1 for a logged run"))


@pytest.fixture(scope="module")
def solved(raw):
    return {k: solve_system(ies134.build_case(raw=raw, abc=k, topology="DEMO"), "legacy") for k in ABC}


def state(reference, k, kind):
    return next(s for s in reference["states"] if s["abc"] == k and s["kind"] == kind)


def test_reference_file_is_compact_and_complete(reference):
    p = REPO / "cases" / "reference" / "iescore_legacy_abc1-4.json"
    assert p.stat().st_size <= 300_000
    kinds = {(s["abc"], s["kind"]) for s in reference["states"]}
    assert kinds == {(k, t) for k in ABC for t in ("default", "tight")}
    for s in reference["states"]:
        assert len(s["Vm"]) == 111 and len(s["m_pipeH"]) == 104 and len(s["f_pipeG"]) == 103 and len(s["Ts_C"]) == 9
        tol = s["scalars"]["Tol_ERROR_H"]
        assert tol == (0.01 if s["kind"] == "default" else 1e-9)


@needs_legacy
@pytest.mark.parametrize("kind", [pytest.param("tight", marks=s6_gate("IES134-LEG-TIGHT")), "default"])
@pytest.mark.parametrize("k", ABC)
def test_legacy_profile_reproduces_octave_state(reference, solved, k, kind):
    res = solved[k]
    assert res.converged and res.identity["identity"] == f"legacy/asis/abc{k}"
    assert not any(v.get("used") for v in res.thermal_fallback.values())
    s = state(reference, k, kind)
    tol = reference["test_tolerances"][kind]
    leaves = reference["test_tolerances"]["zero_demand_gas_leaves"]
    # IES134-LEG-DEFAULT entries (the tight kind is guarded as a whole, see s6_gate above): only in a logged run
    gate = set(LEG_DEFAULT_GATE_ENTRIES) if os.environ.get(S6_GATE_ENV) != "1" else set()
    er, gr, hr, cr = res.electric, res.gas, res.heat, res.cold
    act = hr.node_active & ~hr.stagnant
    pairs = {
        "Vm": (er.Vm, s["Vm"]), "Va_deg": (er.Va_deg, s["Va_deg"]), "gen_Pg": (er.gen[:, 1], s["gen_Pg"]),
        "gen_Qg": (er.gen[:, 2], s["gen_Qg"]), "Pnode_G": (gr.P_gauge, s["Pnode_G"]),
        "m_pipeH": (hr.m_th, s["m_pipeH"]), "Ts_H": (hr.Ts[act], np.asarray(s["Ts_H"])[act]),
        "Tr_H": (hr.Tr[act], np.asarray(s["Tr_H"])[act]), "m_pipeC": (cr.m_th, s["m_pipeC"]),
        "Ts_C": (cr.Ts, s["Ts_C"]), "Tr_C": (cr.Tr, s["Tr_C"]),
    }
    bad = {}
    for q, (mine, ref) in pairs.items():
        if q in gate:                       # IES134-LEG-DEFAULT entry: only in a logged gate run
            continue
        d = float(np.max(np.abs(np.asarray(mine, float) - np.asarray(ref, float))))
        if not d <= tol[q]:
            bad[q] = d
    keep = np.array([l not in leaves for l in res.gas_net.pipe_labels])
    df = np.abs(gr.f - np.asarray(s["f_pipeG"]))
    if not float(df[keep].max()) <= tol["f_pipeG"]:
        bad["f_pipeG"] = float(df[keep].max())
    if not float(df[~keep].max()) <= tol["f_pipeG_zero_demand_leaves"]:
        bad["f_pipeG_zero_demand_leaves"] = float(df[~keep].max())
    sc = s["scalars"]
    c = res.coupling["cchp"][0]
    for q, mine in (("HS1_H", hr.slack_nodal), ("CCHP_C", cr.slack_exact), ("CCHP_E", c["E"]), ("CCHP_G", c["G"]),
                    ("GS1_G", gr.slack_supply)):
        if q in gate:
            continue
        d = abs(mine - sc[q])
        if not d <= tol[q]:
            bad[q] = d
    assert not bad, (k, kind, bad)


@s6_gate("IES134-LEG-DEFAULT")       # engine-default heat flows abc 1-4 minus the default states (decides heat_m_t_h)
@needs_legacy
def test_default_differences_equal_the_legacy_stopping_error(reference, solved):
    """iescore - default == tight - default (to round-off): the default/tight gap is the legacy stopping error."""
    for k in ABC:
        d, t = state(reference, k, "default"), state(reference, k, "tight")
        mine = solved[k].heat.m_th
        gap_ref = np.asarray(t["m_pipeH"]) - np.asarray(d["m_pipeH"])
        gap_me = mine - np.asarray(d["m_pipeH"])
        assert np.max(np.abs(gap_me - gap_ref)) < 1e-8
        assert 1e-5 < np.max(np.abs(gap_ref)) < 1e-2          # a real, sub-0.01 t/h stopping error


@s6_gate("IES134-LEG-DEFAULT")       # abc 1 heat m (0.01 t/h) and HS1 (1e-4 MW) against the default state
@needs_legacy
def test_r1_key_numbers_snapshot(raw):
    """cases/reference/R1_abc1_key_numbers.json (the T1 reference of the gates file) at stopping tolerance."""
    p = REPO / "cases" / "reference" / "R1_abc1_key_numbers.json"
    if not p.exists():
        pytest.skip("R1 key-number snapshot not available")
    R = json.loads(p.read_text(encoding="utf-8"))
    res = solve_system(ies134.build_case(raw=raw, abc=1), "legacy")
    v = R["vectors"]
    assert np.max(np.abs(res.electric.Vm - np.asarray(v["Vbus_E"]))) < 1e-8
    assert np.max(np.abs(res.heat.m_th - np.asarray(v["m_pipeH"]))) < 1e-2
    assert np.max(np.abs(res.cold.m_th - np.asarray(v["m_pipeC"]))) < 1e-2
    assert np.max(np.abs(res.gas.P_gauge - np.asarray(v["Pnode_G"]))) < 1e-3
    assert abs(res.heat.slack_nodal - R["scalars"]["HS1_H"]) < 1e-4
    assert abs(res.coupling["cchp"][0]["E"] - R["scalars"]["CCHP_E"]) < 1e-4
