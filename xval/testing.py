"""Test helpers for xval (no gate is run): a provenance stub with a linear commit history, and a synthetic
two-version policy (with its case files and sample) that cases/s6/s6_policy.py check_policy and check_supersession
accept. Used by xval/tests; never by a gate run.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import yaml

from .policy import helper


class StubProvenance:
    """Provenance with fixed values. history: commits oldest first; is_ancestor(a, b) is True when a is not later
    than b in it (None when either is unknown). regcommits: {policy file name: commit that added it}."""

    def __init__(self, history=("c1", "c2", "c3", "c4", "c5"), commit=None, regcommits=None, host="stubhost",
                 invalid=None, diff=b"", diffs=None):
        self.history = list(history)
        self.commit = commit or self.history[-1]
        self.regcommits = dict(regcommits or {"policy_v1.yaml": self.history[0], "policy_v2.yaml": self.history[1]})
        self.host = host
        self.invalid = invalid
        self.diff = diff
        self.diffs = list(diffs) if diffs is not None else None     # successive diffs (a tree changing mid-run)

    def repo_state(self):
        if self.diffs:
            self.diff = self.diffs.pop(0)
        return ({"source": "stub", "commit": self.commit, "commit_short": self.commit[:7], "dirty": bool(self.diff),
                 "diff_sha256": hashlib.sha256(self.diff).hexdigest(), "diff_bytes": len(self.diff),
                 "untracked": [], "untracked_sha256": hashlib.sha256(b"").hexdigest()}, self.diff, self.invalid)

    def env_state(self):
        return {"conda_env": "stub-env", "conda_list_explicit_sha256": "0" * 64, "python": "3.x",
                "fingerprint": {"sha256": "1" * 64, "matches_lock": None}}

    def host_state(self):
        return {"hostname": self.host, "alias": self.host, "platform": "stub"}

    def is_ancestor(self, a, b):
        if a not in self.history or b not in self.history:
            return None
        return self.history.index(a) <= self.history.index(b)

    def registration_commit(self, rel):
        return self.regcommits.get(Path(rel).name)

    def head(self):
        return self.commit

    def iescore_version(self):
        return "0.0.test"

    def interpreter_identity(self, exe):
        return {"executable": str(exe), "conda_env": "stub-ext", "conda_list_explicit_sha256": "2" * 64,
                "pip_freeze_sha256": "3" * 64}


TIGHT_M2 = {"tol_hyd_mass": 1e-15, "tol_q": 1e-14, "tol_T": 1e-13, "max_outer": 2000, "stall_outer": 400}
GAS_TIGHT = {"tol_flow": 1e-11, "tol_law_rel": 1e-14, "max_it": 200}
TESPY_OK = {"min_iter": 12, "scaled_residual": 1e-15}
EXT_OK = {"achieved_residual": 1e-13}

_A_HEAT = {"heat_m_kg_s": {"abs": 1.0e-9, "rel_floor": 1.0}, "heat_Ts_K": {"abs": 1.0e-9}}
LEG_TABLE = {"test_tolerances": {"tight": {"gen_Pg": 1e-9, "gen_Qg": 1e-9, "CCHP_C": 1e-9, "CCHP_E": 1e-9,
                                           "CCHP_G": 1e-7, "GS1_G": 1e-7, "f_pipeG": 1e-7,
                                           "f_pipeG_zero_demand_leaves": 1e-6},
                                 "zero_demand_gas_leaves": ["G78", "G87"]}}
LEG_TEXT = ("synthetic legacy gate (wording of the registered IES134-LEG-TIGHT): The full table test_tolerances.tight "
            "of cases/reference/iescore_legacy_abc1-4.json applies (its gen_Pg, gen_Qg, CCHP_C, CCHP_E, CCHP_G and "
            "GS1_G entries at the table's values). One element exception, taken from that table: gas_f_m3_h is gated "
            "at 1e-7 m3/h on every gas pipe except the pipes of the two zero-demand leaves G78 and G87 "
            "(test_tolerances.zero_demand_gas_leaves), which are gated at the table's f_pipeG_zero_demand_leaves "
            "1e-6 m3/h; no other element has an exception (R9)")
LEG_STATES = ["abc1", "abc2", "abc3", "abc4"]


def _gate(gid, **kw):
    g = {"gate_id": gid, "tier": "A", "stage": "S6a", "kind": "code_vs_code", "label": "code_vs_code_public",
         "report_only": False, "compared": f"synthetic gate {gid}", "states": "all",
         "quantities": ["heat_m_kg_s", "heat_Ts_K"], "tolerances": copy.deepcopy(_A_HEAT),
         "run_settings": ["iescore_M2_tight", "tespy", "external_tight"], "informed_by_scouting": False}
    g.update(kw)
    return g


def synthetic_policy_v1(sample_sha: str, table_sha: str = "0" * 64) -> dict:
    heat_conv = {"friction_law": "colebrook_white", "slack_convention": "no_supply_inflow",
                 "slack_power_definition": "nodal", "load_return": "mix", "Ta_C": 10.0, "cp_J_kgK": 4182.0,
                 "rho_kg_m3": None}
    return {
        "policy": "ai4r-s6-acceptance", "policy_version": "1.0.0", "registered_date": "2026-01-01",
        "status": "registered", "supersedes": None, "registered_against": {"repo_commit": "c0"},
        "rules": [{"id": "R1", "rule": "synthetic"}], "evidence_classes": {"F": "f", "R": "r", "S": "s"},
        "scouting_disclosure": {"statement": "synthetic", "seen_before_registration": [], "informed_gates": []},
        "definitions": {
            "metric": "max |engine - reference|",
            "record_labels": {"code_vs_code_public": "code-vs-code, public data", "vs_published": "vs published answers"},
            "quantities": {"heat_m_kg_s": "kg/s", "heat_Ts_K": "K", "heat_reversed_pipe_set": "set",
                           "gas_p_MPa": "MPa", "gas_f_m3_h": "m3/h"}},
        "run_settings": {
            "iescore_M2_tight": {"lineage": "engine", "carrier": "heat", "what": "M2 with ThermalOptions(tol_hyd_mass="
                                 "1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400), other fields default"},
            "iescore_gas_tight": {"lineage": "engine", "carrier": "gas",
                                  "what": "gas solver with GasOptions(tol_flow=1e-11, tol_law_rel=1e-14, max_it=200)"},
            "external_tight": {"lineage": "modifier", "what": "each external code converged to <= 1e-12 in its own "
                               "residual; the achieved residual is recorded."},
            "tespy": {"lineage": "external_independent", "what": "TESPy, min_iter >= 12, scaled residual <= 1e-14"},
            "solutil_polish": {"lineage": "external_gu_group", "what": "SolUtil with a Newton polish to ite_tol 1e-10"},
            "pandapipes": {"lineage": "external_independent", "what": "pandapipes"}},
        "tiers": {
            "A": {"title": "a", "run_settings": ["iescore_M2_tight", "iescore_gas_tight", "external_tight"],
                  "tolerances": {**copy.deepcopy(_A_HEAT), "gas_p_MPa": {"abs": 1.0e-8}}},
            "B": {"title": "b", "run_settings": ["iescore_M2_tight"],
                  "tolerances": {"heat_m_kg_s": {"abs": 1.0e-4}, "heat_Ts_K": {"abs": 1.0e-4}}},
            "C": {"title": "c", "run_settings": ["iescore_M2_tight", "iescore_gas_tight"]}},
        "stages": {"S6a": {"scope": "now"}, "S6b": {"scope": "later"}},
        "samples": {"mini": {"file": "cases/s6/mini_sample.txt", "sha256": sample_sha, "count": 3,
                             "report_only": False}},
        "cases": [
            {"case_id": "syn/heat_public", "file": "cases/benchmarks/syn_heat.json", "data_status": "in_repo",
             "public": True, "counts_for_public_crosscheck": True, "label": "code_vs_code_public",
             "carriers": ["heat"], "independent_loops": 2, "conventions": heat_conv, "inferred_constants": [],
             "friction_insensitive": [], "friction_sensitive": [],
             "gates": [
                 _gate("SYN-A-TESPY"),
                 _gate("SYN-A-SOLUTIL", run_settings=["iescore_M2_tight", "solutil_polish", "external_tight"]),
                 _gate("SYN-NEG", kind="negative_control", quantities=["heat_m_kg_s"],
                       tolerances={"heat_m_kg_s": {"min_abs": 1.0e-3}}, run_settings=["iescore_M2_tight"]),
                 _gate("SYN-C-REV", tier="C", kind="vs_published", label="vs_published",
                       quantities=["heat_reversed_pipe_set"], tolerances={"heat_reversed_pipe_set": {"exact": True}},
                       run_settings=["iescore_M2_tight"]),
                 _gate("SYN-R-OWN", report_only=True, quantities=["heat_Ts_K"],
                       tolerances={"heat_Ts_K": {"abs": 1.0e-9}}),
                 _gate("SYN-A-SEASON", kind="vs_reference_solution", sample="mini", quantities=["heat_Ts_K"],
                       tolerances={"heat_Ts_K": {"abs": 1.0e-9}}, run_settings=["iescore_M2_tight"]),
                 _gate("SYN-C-COUPLED", stage="S6b", report_only=True, scope="optional_step9",
                       quantities=["heat_Ts_K"], tolerances={"heat_Ts_K": {"abs": 1.0e-9}})]},
            {"case_id": "syn/gas_public", "file": "cases/benchmarks/syn_gas.json", "data_status": "in_repo",
             "public": True, "counts_for_public_crosscheck": True, "label": "code_vs_code_public",
             "carriers": ["gas"], "independent_loops": 1, "conventions": {"friction_law": "constant_darcy"},
             "inferred_constants": [], "friction_insensitive": [], "friction_sensitive": [],
             "gates": [_gate("GAS-A-PANDAPIPES", stage="S6b", quantities=["gas_p_MPa"],
                             tolerances={"gas_p_MPa": {"abs": 1.0e-8}},
                             fallback={"condition": "cannot express the law", "counts_as_tier": "none",
                                       "tolerances": {"gas_p_MPa": {"rel": 1.0e-6}}},
                             run_settings=["iescore_gas_tight", "pandapipes", "external_tight"])]},
            {"case_id": "syn/heat_pending", "file": None, "data_status": "to_be_imported", "public": True,
             "counts_for_public_crosscheck": True, "label": "code_vs_code_public", "carriers": ["heat"],
             "independent_loops": None, "independent_loops_min": 2, "conventions": {"friction_law": "colebrook_white"},
             "inferred_constants": [], "friction_insensitive": [], "friction_sensitive": [],
             "gates": [_gate("PEND-A-PANDAPIPES", run_settings=["iescore_M2_tight", "pandapipes", "external_tight"]),
                       {"gate_id": "PEND-C", "tier": "C", "stage": "S6a", "kind": "vs_published",
                        "label": "vs_published", "report_only": False, "compared": "x", "states": "all",
                        "quantities": ["heat_Ts_K"], "tolerance_rule": "fixed at import",
                        "run_settings": ["iescore_M2_tight"], "informed_by_scouting": False}]},
            {"case_id": "ies134/legacy", "file": None, "data_status": "in_repo_elsewhere",
             "data_source": f"abc 1-4: cases/reference/iescore_legacy_abc1-4.json (sha256 {table_sha}); synthetic",
             "public": False, "counts_for_public_crosscheck": False, "label": "same_model_family",
             "carriers": ["gas"], "independent_loops": 0, "conventions": {"friction_law": "altshul"},
             "inferred_constants": [], "friction_insensitive": [], "friction_sensitive": [],
             "gates": [{"gate_id": "IES134-LEG-TIGHT", "tier": "A", "stage": "S6b", "kind": "vs_reference_solution",
                        "label": "same_model_family", "report_only": False, "compared": LEG_TEXT, "states": "all",
                        "quantities": ["gas_f_m3_h"], "tolerances": {"gas_f_m3_h": {"abs": 1.0e-7}},
                        "run_settings": ["iescore_gas_tight"], "informed_by_scouting": False}]}],
        "signoff": {"rule": "synthetic", "items": [
            {"id": "SO-1", "requirement": "x", "any_of": ["SYN-A-TESPY", "PEND-A-PANDAPIPES"]},
            {"id": "SO-2", "requirement": "x", "all_of": ["SYN-A-TESPY"]},
            {"id": "SO-3", "requirement": "x", "any_of": ["GAS-A-PANDAPIPES"]},
            {"id": "SO-4", "requirement": "x", "all_of": ["SYN-NEG", "SYN-A-SOLUTIL"]},
            {"id": "SO-5", "requirement": "x", "all_of": ["SYN-A-SEASON"]},
            {"id": "SO-6", "requirement": "x", "checks": ["cases/public_release_sim.py",
                                                          "evaluator-independence grep test"]},
            {"id": "SO-7", "requirement": "x", "checks": ["S6 result manifest"]},
            {"id": "SO-8", "requirement": "x", "checks": ["scope statement in the S6 record"]}]},
    }


def write_synthetic_repo(root: Path) -> Path:
    """A repository-shaped tree under root with cases/s6/policy_v1.yaml, policy_v2.yaml (+ sidecars), the
    synthetic case files and the sample; returns the repository root."""
    s6 = helper()
    repo = Path(root)
    (repo / "cases" / "s6").mkdir(parents=True, exist_ok=True)
    (repo / "cases" / "benchmarks").mkdir(parents=True, exist_ok=True)
    sample = repo / "cases" / "s6" / "mini_sample.txt"
    sample.write_text("# mini sample\n2019-01-01 00:00\tp\n2019-01-01 00:15\tp\n2019-01-01 00:30\tp\n", encoding="utf-8")
    (repo / "cases" / "benchmarks" / "syn_heat.json").write_text(
        json.dumps({"case_id": "syn/heat_public", "states": [{"state_id": "s1"}, {"state_id": "s2"}]}), encoding="utf-8")
    (repo / "cases" / "benchmarks" / "syn_gas.json").write_text(
        json.dumps({"case_id": "syn/gas_public", "states": [{"state_id": "g1"}]}), encoding="utf-8")
    table = repo / "cases" / "reference" / "iescore_legacy_abc1-4.json"
    table.parent.mkdir(parents=True, exist_ok=True)
    table.write_text(json.dumps(LEG_TABLE, indent=1), encoding="utf-8")
    v1 = synthetic_policy_v1(s6.policy_sha256(sample), hashlib.sha256(table.read_bytes()).hexdigest())
    p1 = repo / "cases" / "s6" / "policy_v1.yaml"
    p1.write_text(yaml.safe_dump(v1, sort_keys=False, width=1000), encoding="utf-8")
    sha1 = s6.policy_sha256(p1)
    (repo / "cases" / "s6" / "policy_v1.yaml.sha256").write_text(f"{sha1}  policy_v1.yaml\n", encoding="utf-8")
    v2 = copy.deepcopy(v1)
    v2["policy_version"] = "2.0.0"
    v2["supersedes"] = {"policy_version": "1.0.0", "sha256": sha1, "reason": "synthetic change",
                        "changed_gates": [{"gate_id": "SYN-A-SOLUTIL", "reason": "compared text changed"}]}
    for c in v2["cases"]:
        for g in c["gates"]:
            if g["gate_id"] == "SYN-A-SOLUTIL":
                g["compared"] = "synthetic gate SYN-A-SOLUTIL, changed in version 2"
    p2 = repo / "cases" / "s6" / "policy_v2.yaml"
    p2.write_text(yaml.safe_dump(v2, sort_keys=False, width=1000), encoding="utf-8")
    (repo / "cases" / "s6" / "policy_v2.yaml.sha256").write_text(f"{s6.policy_sha256(p2)}  policy_v2.yaml\n",
                                                                 encoding="utf-8")
    return repo


def leg_result(d_main=0.0, d_leaf=5e-7, leaf_labels=("G78", "G87"), main_labels=("G1", "G2", "G3"), table=True,
               labels=True, states=None, **kw):
    """A fake compute result for the synthetic IES134-LEG-TIGHT: gas pipe flows of four states split into the
    zero-demand-leaf exception and the rest, plus the table entries."""
    sts = list(states) if states is not None else list(LEG_STATES)
    main = [f"{s}:{p}" for s in sts for p in main_labels]
    leaf = [f"{s}:{p}" for s in sts for p in leaf_labels]
    f_main = [100.0 + i for i in range(len(main))]
    f_leaf = [0.0] * len(leaf)
    eng = {"gas_f_m3_h": [x + d_main for x in f_main], "gas_f_m3_h@zero_demand_leaves": [x + d_leaf for x in f_leaf]}
    ref = {"gas_f_m3_h": f_main, "gas_f_m3_h@zero_demand_leaves": f_leaf}
    if table:
        for k in ("gen_Pg", "gen_Qg", "CCHP_C", "CCHP_E", "CCHP_G", "GS1_G"):
            eng[f"table:{k}"], ref[f"table:{k}"] = [1.0] * len(sts), [1.0] * len(sts)
    out = dict(engine=eng, reference=ref, states=sts, settings={"iescore_gas_tight": dict(GAS_TIGHT)})
    if labels:
        out["elements"] = {"gas_f_m3_h": main, "gas_f_m3_h@zero_demand_leaves": leaf}
    out.update(kw)
    return out


def heat_result(states=("s1", "s2"), dm=0.0, dT=0.0, settings=None, n=4, **kw):
    """A fake compute result for the synthetic heat gates: n pipes and n nodes, engine = reference + offsets."""
    import numpy as np
    m = np.linspace(-3.0, 40.0, n)
    t = np.linspace(60.0, 80.0, n)
    s = {"iescore_M2_tight": dict(TIGHT_M2), "tespy": dict(TESPY_OK), "external_tight": dict(EXT_OK)}
    if settings is not None:
        s = settings
    return dict(engine={"heat_m_kg_s": m + dm, "heat_Ts_K": t + dT}, reference={"heat_m_kg_s": m, "heat_Ts_K": t},
                states=None if states is None else list(states), settings=s, **kw)


# ---------------------------------------------------------------------------------------------- S6a-2c additions
FLOOR_EL_WHAT = ("iescore electric solve_power_flow with ElectricOptions(tol=tol_eff, max_it=30), other fields default, "
                 "with tol_eff = max(1e-12, c * eps * S_el), c = 10, eps = 2.220446049250313e-16, S_el = max_i sum_j "
                 "|Y_ij| of the case's Ybus in p.u. on the case base (case data only)")
FLOOR_EXT_WHAT = ("every external code of the gate stops at, and is checked against, the same kind of floor in its own "
                  "residual: tol_eff = max(1e-12, c * eps * S) with c = 10; electric codes use S_el above (MATPOWER "
                  "pf.tol = tol_eff, pandapower tolerance_mva = tol_eff, which pandapower compares with the infinity "
                  "norm of its per-unit mismatch on sn_mva = baseMVA, independent_nr mismatch <= tol_eff); "
                  "heat codes use S_h = the largest, over the code's own residual equations, of the sum of the absolute "
                  "values of that equation's terms, in the code's own units, at the code's returned solution")


# a two-bus synthetic electric case on a 1 MVA base (MATPOWER bus 13 / branch 13 columns): one line r = 0, x = 1e-4 p.u.,
# so S_el = 2 / 1e-4 (the harness recomputes it from these shared arrays, xval.floor.s_el_from_shared)
SYN_BASE_MVA = 1.0
SYN_BUS = [[1, 3, 0, 0, 0, 0, 1, 1.0, 0, 11, 1, 1.1, 0.9], [2, 1, 0.8, 0.1, 0, 0, 1, 1.0, 0, 11, 1, 1.1, 0.9]]
SYN_BRANCH = [[1, 2, 0.0, 1.0e-4, 0.0, 0, 0, 0, 0, 0, 1, -360, 360]]


def syn_s_el() -> float:
    from .floor import s_el_arrays
    return s_el_arrays(SYN_BASE_MVA, SYN_BUS, None, SYN_BRANCH)


def syn_shared(**over) -> dict:
    """The shared inputs (rule R8) of the synthetic electric case: the arrays the harness rebuilds S_el from."""
    out = {"mpc_bus": {"array": [list(r) for r in SYN_BUS], "origin": "synthetic bus array"},
           "mpc_branch": {"array": [list(r) for r in SYN_BRANCH], "origin": "synthetic branch array"}}
    out.update(over)
    return out


def synthetic_policy_v3(v2: dict, sha2: str, floor_text: bool = True, heat_floor: bool = False) -> dict:
    """A third version that registers the two floor settings (decision D3) on a new electric gate and its external
    code, plus a private heat case whose records go to the private tree (decision D6). heat_floor: SYN-A-SOLUTIL moves
    from external_tight to external_tight_floor (S_h per state, as IES134-A-SOLUTIL under policy_v3)."""
    v3 = copy.deepcopy(v2)
    v3["policy_version"] = "3.0.0"
    v3["supersedes"] = {"policy_version": "2.0.0", "sha256": sha2, "reason": "synthetic", "changed_gates": []}
    if heat_floor:
        v3["supersedes"]["changed_gates"].append({"gate_id": "SYN-A-SOLUTIL", "reason": "run setting: floor"})
        for c in v3["cases"]:
            for g in c["gates"]:
                if g["gate_id"] == "SYN-A-SOLUTIL":
                    g["run_settings"] = ["iescore_M2_tight", "solutil_polish", "external_tight_floor"]
    v3["definitions"]["quantities"].update({"el_Vm_pu": "p.u.", "el_slack_P_MW": "MW"})
    v3["run_settings"].update({
        "iescore_electric_tight": {"lineage": "engine", "carrier": "electric",
                                   "what": "iescore electric with ElectricOptions(tol=1e-12) ... max_it 30"},
        "iescore_electric_tight_floor": {"lineage": "engine", "carrier": "electric",
                                         "what": FLOOR_EL_WHAT if floor_text else "a floor (paraphrased)"},
        "external_tight_floor": {"lineage": "modifier", "what": FLOOR_EXT_WHAT if floor_text else "a floor"},
        "matpower_runpf": {"lineage": "external_independent", "what": "MATPOWER runpf with mpoption('pf.tol', 1e-12)"},
    })
    v3["tiers"]["A"]["run_settings"] = list(v3["tiers"]["A"]["run_settings"]) + ["iescore_electric_tight_floor"]
    v3["cases"].append({
        "case_id": "syn/el", "file": None, "data_status": "in_repo_elsewhere", "data_source": "synthetic electric",
        "public": True, "counts_for_public_crosscheck": True, "label": "code_vs_code_public", "carriers": ["electric"],
        "independent_loops": None, "conventions": {}, "inferred_constants": [], "friction_insensitive": [],
        "friction_sensitive": [],
        "gates": [_gate("EL-A-MATPOWER", quantities=["el_Vm_pu", "el_slack_P_MW"], states=["base"],
                        tolerances={"el_Vm_pu": {"abs": 1.0e-10}, "el_slack_P_MW": {"abs": 1.0e-8}},
                        run_settings=["iescore_electric_tight_floor", "matpower_runpf", "external_tight_floor"])]})
    v3["cases"].append({
        "case_id": "honglin_d1/heat", "file": None, "data_status": "in_repo_elsewhere", "data_source": "synthetic D1",
        "public": False, "counts_for_public_crosscheck": False, "label": "code_vs_code_public", "carriers": ["heat"],
        "independent_loops": 1, "conventions": {}, "inferred_constants": [], "friction_insensitive": [],
        "friction_sensitive": [],
        "gates": [_gate("D1-SYN", states=["d1_base"], run_settings=["iescore_M2_tight"])]})
    return v3


def write_synthetic_repo_v3(root: Path, floor_text: bool = True, heat_floor: bool = False) -> Path:
    """write_synthetic_repo plus cases/s6/policy_v3.yaml (synthetic_policy_v3) and its sidecar."""
    s6 = helper()
    repo = write_synthetic_repo(root)
    p2 = repo / "cases" / "s6" / "policy_v2.yaml"
    v2 = yaml.safe_load(p2.read_text(encoding="utf-8"))
    v3 = synthetic_policy_v3(v2, s6.policy_sha256(p2), floor_text, heat_floor)
    p3 = repo / "cases" / "s6" / "policy_v3.yaml"
    p3.write_text(yaml.safe_dump(v3, sort_keys=False, width=1000), encoding="utf-8")
    (repo / "cases" / "s6" / "policy_v3.yaml.sha256").write_text(f"{s6.policy_sha256(p3)}  policy_v3.yaml\n",
                                                                 encoding="utf-8")
    return repo


def floor_values(S=None, achieved=2.0e-12, converged=True, **over) -> dict:
    """Reported values of iescore_electric_tight_floor for a case with S_el = S (decision D3; default: the synthetic
    two-bus case, syn_s_el())."""
    from .floor import C, EPS, tol_eff
    S = syn_s_el() if S is None else S
    te = tol_eff(S)
    v = {"tol": te, "max_it": 30, "S_el": S, "c": C, "eps": EPS, "tol_eff": te, "converged": converged,
         "achieved_mismatch_pu": achieved, "baseMVA": SYN_BASE_MVA}
    v.update(over)
    return v


def ext_floor_values(code="matpower", S=None, achieved=6.9e-13, converged=True, **over) -> dict:
    from .floor import external_entry
    S = syn_s_el() if S is None else S
    e = external_entry(code, S, "S_el", achieved, converged, baseMVA=SYN_BASE_MVA)
    e.update(over)
    return {"codes": {code: e}}


def s_h_entry(S=3.5e4, achieved=1.8e-12, code="solutil", **over) -> dict:
    """One S_h entry of external_tight_floor (a heat code's floor at one state's solution): S_rows with S as maximum,
    reconstruction_ok True."""
    from .floor import external_entry
    e = external_entry(code, S, "S_h", achieved, True, S_rows=[["Ts_1", S], ["Tr_1", S / 2]], reconstruction_ok=True)
    e.update(over)
    return e
