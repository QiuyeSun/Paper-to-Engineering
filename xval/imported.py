"""Executions the harness did not make, imported from evidence (decision D5; signoff item SO-7: the manifest lists
EVERY execution). These are imports from evidence, not executions: each record has record_kind 'imported_execution',
flags.imported True, and its kind, source and caveat in rec['import'] (xval.harness.Harness.log_imported).

(a) GitHub Actions run 40392195847 on the push of 9c6fbf7 (2026-10-26T20:03Z, policy_v1 in force, tests not yet
    guarded), python jobs ubuntu-latest and windows-latest, `python -m pytest -q -p no:cacheprovider -m "not slow and
    not server" -rfE --durations=15`, both green:
      D1-A-M2, D1-A-M3   partial: test_d1_colebrook_reproduces_the_polished_root[M2_tight / M3] compared m, Ts, Tr at
                         1e-9 and slack_exact, not the gate's slack_nodal [F git show 9c6fbf7:iescore/tests/
                         test_iescore_friction.py:376-387]
      D1-NEG             complete, pass, evidence class S: test_d1_native_law_negative_control holds the engine at
                         iescore_M2_tight (the file's TIGHT, :19) and asserts 0.01 < max|dm| < 0.1 kg/s over every pipe
                         (:390-393), stricter than the gate's min_abs 1e-3; the log (-rfE) does not name passing tests,
                         but the file ran unguarded with the D1 data tracked (cases/reference/honglin_d1/ at 9c6fbf7) and
                         nothing failed. The manifest then names this CI run as D1-NEG's first complete run, with that
                         caveat.
      MP9-A-MATPOWER     partial (Vm and Va only): test_case9_against_matpower_reference, engine at
                         ElectricOptions(tol=1e-12), Vm < 1e-11 and Va < 1e-9 against the stored runpf output
                         (test_iescore_electric.py:89-98 at 9c6fbf7); evidence class S (not named in the log)
      MP9-A-PANDAPOWER   partial (other settings): test_pandapower_cross_check_case9, engine at ElectricOptions()
                         (SolveOptions defaults) and pandapower tolerance_mva 1e-10 (iescore/xcheck.py), all four
                         quantities at the gate's bounds (:119-131); evidence class R: its pandapower FutureWarning is
                         in the log of both jobs (log lines 1433, 1829)
    The import fix rounds of policy_v2 did not run the D1 or case-9 tests (they were skipped behind their guards,
    s6a2a_result.json, s6a2a_fix3_result.json); nothing is imported for them.
(b) the gate recomputes of the three S6a-2b verifiers outside the harness (design_claude_2026-10-25/experiments/
    s6_xval/verify_s6a2b/{heat,elec,leg}), as exploratory partial executions flagged 'verifier recompute outside the
    harness', with their hosts and the metrics they recorded (read from the verifier outputs, sha256 pinned below, at
    import time: no metric value of a private case is written into this public file). Comparisons against a stand-in
    that is not the gate's registered reference are not gate executions and are not imported: the heat verifier's own
    Newton-Raphson for the four *-INDEP electric gates (independent_nr is ANDES or VeraGrid) and its own numpy solver
    for IES134-A-SOLUTIL (the reference is SolUtil); also not imported: the elec verifier's first v_core.py run (engine
    and MATPOWER solved, nothing compared) and the leg verifier's legacy-side check of IES134-SEASON-DEFAULT (legacy
    states against the census, no engine compared).

Run once, idempotent (an identical existing record is kept, a different one is an error): python -m xval
import-evidence. The verifier outputs and the copy of the CI log must be present (they live outside the repository).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .policy import REPO

DESIGN = REPO.parent / "design_claude_2026-10-25" / "experiments" / "s6_xval"
DESIGN_REL = "design_claude_2026-10-25/experiments/s6_xval"
VERIFY = DESIGN / "verify_s6a2b"
CI_LOG = DESIGN / "s6a2c" / "FIX" / "evidence" / "ci_9c6fbf7.log"
CI_LOG_REL = f"{DESIGN_REL}/s6a2c/FIX/evidence/ci_9c6fbf7.log"
CI_LOG_SHA256 = "965b4222c8007c2c6d0a8d00de00d5535cd4e070ceaac2da50e17e6092664a60"
AREA_CI, AREA_VERIFY = "imported_ci", "imported_verify"
CI_COMMIT = "9c6fbf78326977791a6addbdc024ef911376d61b"
HEAD_6E61 = "6e61ab218b566afebfbc5085cd7261cabdcfe02a"
EMPTY_SHA = hashlib.sha256(b"").hexdigest()
CI_COMMAND = 'python -m pytest -q -p no:cacheprovider -m "not slow and not server" -rfE --durations=15'
CI_JOBS = {
    "ubuntu": {"job": "python (ubuntu-latest)", "image": "ubuntu-24.04", "python": "3.11.17",
               "started_utc": "2026-10-26T20:03:43.778860Z", "ended_utc": "2026-10-26T20:05:32.517942Z",
               "summary": "933 passed, 38 skipped, 21 deselected, 1 warning in 107.63s (0:01:47)",
               "lines": (1797, 1850), "warning_line": 1829},
    "windows": {"job": "python (windows-latest)", "image": "windows-2025-vs2026", "python": "3.11.9",
                "started_utc": "2026-10-26T20:05:49.099324Z", "ended_utc": "2026-10-26T20:06:47.242071Z",
                "summary": "802 passed, 168 skipped, 21 deselected, 1 warning in 56.68s",
                "lines": (1402, 1454), "warning_line": 1433},
}
TIGHT_M2 = {"tol_hyd_mass": 1e-15, "tol_q": 1e-14, "tol_T": 1e-13, "max_outer": 2000, "stall_outer": 400}
FRICTION_9C = "iescore/tests/test_iescore_friction.py"
ELECTRIC_9C = "iescore/tests/test_iescore_electric.py"

CI_GATES = [
    {"gate_id": "D1-A-M2", "complete": False, "quantities": ["heat_m_kg_s", "heat_Ts_K", "heat_Tr_K"],
     "states": ["d1_base"], "evidence_class": "S",
     "tests": [f"{FRICTION_9C}::test_d1_colebrook_reproduces_the_polished_root[M2_tight]"],
     "settings": {"iescore_M2_tight": dict(TIGHT_M2, source=f"[F] git show 9c6fbf7:{FRICTION_9C}:19 (TIGHT), :381")},
     "reason": "partial execution under policy_v1 (rule R13): the test compared m, Ts and Tr of every element at 1e-9 "
               "but the slack power as slack_exact, not the gate's heat_slack_nodal_MW",
     "source_lines": "376-387"},
    {"gate_id": "D1-A-M3", "complete": False, "quantities": ["heat_m_kg_s", "heat_Ts_K", "heat_Tr_K"],
     "states": ["d1_base"], "evidence_class": "S",
     "tests": [f"{FRICTION_9C}::test_d1_colebrook_reproduces_the_polished_root[M3]"],
     "settings": {"iescore_M3": {"solver": "unified", "options": "ThermalOptions()",
                                 "source": f"[F] git show 9c6fbf7:{FRICTION_9C}:381"}},
     "reason": "partial execution under policy_v1 (rule R13): the test compared m, Ts and Tr of every element at 1e-9 "
               "but the slack power as slack_exact, not the gate's heat_slack_nodal_MW",
     "source_lines": "376-387"},
    {"gate_id": "D1-NEG", "complete": True, "quantities": ["heat_m_kg_s"], "states": ["d1_base"],
     "evidence_class": "S", "tests": [f"{FRICTION_9C}::test_d1_native_law_negative_control"],
     "settings": {"iescore_M2_tight": dict(TIGHT_M2, source=f"[F] git show 9c6fbf7:{FRICTION_9C}:19 (TIGHT), :391")},
     "caveat": "imported from the CI log and the test source, not executed by xval; evidence class S: the log (-rfE) "
               "does not name passing tests, but test_iescore_friction.py ran unguarded on both runners with the D1 "
               "data tracked at 9c6fbf7 and nothing failed. The test holds the engine at iescore_M2_tight with the "
               "native law and asserts 0.01 < max|dm| < 0.1 kg/s over every pipe, stricter than the gate's min_abs "
               "1e-3 kg/s at gate level, so its pass decides the gate; no metric value is known from the run",
     "source_lines": "390-393"},
    {"gate_id": "MP9-A-MATPOWER", "complete": False, "quantities": ["el_Vm_pu", "el_Va_deg"], "states": ["base"],
     "evidence_class": "S", "tests": [f"{ELECTRIC_9C}::test_case9_against_matpower_reference"],
     "settings": {"iescore_electric_tight": {"tol": 1e-12, "max_it": 30,
                                             "source": f"[F] git show 9c6fbf7:{ELECTRIC_9C}:91"},
                  "matpower_runpf": {"note": "not run: the reference is MATPOWER 8.1 runpf(case9) output (pf.tol "
                                             "1e-12) stored in the test, 12 decimals"}},
     "reason": "partial execution under policy_v1 (rule R13): Vm (< 1e-11 p.u.) and Va (< 1e-9 deg) of the engine at "
               "ElectricOptions(tol=1e-12) against the stored runpf output; slack P against a 6-decimal value at "
               "1e-5 MW, PV Q not compared",
     "source_lines": "89-98"},
    {"gate_id": "MP9-A-PANDAPOWER", "complete": False,
     "quantities": ["el_Vm_pu", "el_Va_deg", "el_slack_P_MW", "el_PV_Q_Mvar"], "states": ["base"],
     "evidence_class": "R", "tests": [f"{ELECTRIC_9C}::test_pandapower_cross_check_case9"],
     "settings": {"engine": "ElectricOptions() through solve_system(load_json(case9)) (tol 1e-10)",
                  "pandapower": {"tolerance_mva": 1e-10, "source": "[F] git show 9c6fbf7:iescore/iescore/xcheck.py:15"}},
     "reason": "partial execution under policy_v1 (rule R13): all four quantities at the gate's bounds, but the engine "
               "at ElectricOptions() (tol 1e-10, not iescore_electric_tight) and pandapower at tolerance_mva 1e-10 "
               "(not 1e-12): other settings",
     "source_lines": "119-131"},
]


def sha256_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _ci_records() -> list:
    out = []
    for runner, job in CI_JOBS.items():
        lo, hi = job["lines"]
        for g in CI_GATES:
            ev = [f"[R] GitHub Actions run 40392195847 (push of {CI_COMMIT[:7]}, 2026-10-26T20:03:11Z, conclusion "
                  f"success), job {job['job']}: `{CI_COMMAND}` -> '{job['summary']}' (log copy {CI_LOG_REL}, sha256 "
                  f"{CI_LOG_SHA256}, lines {lo}-{hi})",
                  f"[F] git show {CI_COMMIT[:7]}:{g['tests'][0].split('::')[0]}:{g['source_lines']} (no "
                  "AI4R_S6_GATE_RUN guard at that commit)"]
            if g["gate_id"] == "MP9-A-PANDAPOWER":
                ev.append(f"[R] the test's pandapower FutureWarning is in the log at line {job['warning_line']} "
                          "(iescore/tests/test_iescore_electric.py::test_pandapower_cross_check_case9)")
            else:
                ev.append("[S] the log (-rfE) names no passing test; the test file ran unguarded with its data "
                          "tracked and nothing failed, so this test ran and passed")
            caveat = g.get("caveat") or ("imported from the CI log and the test source, not executed by xval; a "
                                         "partial execution (it never sets R3's verdict)")
            out.append({
                "gate_id": g["gate_id"], "area": AREA_CI, "policy": "1.0.0", "outcome": "pass",
                "execution_id": f"import-ci40392195847-{runner}-{g['gate_id']}", "import_kind": "ci_run",
                "complete": g["complete"], "reason": g.get("reason"), "exploratory": False,
                "quantities": list(g["quantities"]), "states": list(g["states"]), "tests": list(g["tests"]),
                "settings": dict(g["settings"]), "evidence_class": g["evidence_class"], "evidence": ev,
                "caveat": caveat, "command": f"{CI_COMMAND} (GitHub Actions {job['job']})",
                "started_utc": job["started_utc"], "ended_utc": job["ended_utc"], "run_date": "2026-10-26",
                "repo": {"source": "ci", "commit": CI_COMMIT, "commit_short": CI_COMMIT[:7], "dirty": False,
                         "diff_sha256": EMPTY_SHA, "untracked": [], "untracked_sha256": EMPTY_SHA,
                         "note": "actions/checkout of the pushed commit (clean tree)"},
                "host": {"alias": f"github-actions-{runner}", "runner": job["job"], "image": job["image"],
                         "python": job["python"]},
                "env": {"note": "GitHub Actions runner: actions/setup-python 3.11, pip install -r "
                                ".github/ci-requirements.txt (pandapower 3.5.6); not a conda env"},
                "source": {"ci_run": 40392195847, "job": job["job"], "log": CI_LOG_REL, "log_sha256": CI_LOG_SHA256,
                           "log_lines": [lo, hi]},
                "notes": "policy_v1 in force (registered in 625f616, 2026-10-26T19:56:49Z); imported by decision D5"})
    return out


# ---------------------------------------------------------------------------------------------- verifier recomputes
VERIFY_FILES = {
    "heat_cmp": ("heat/cmp_heat.json", "a952a270b570841b"),
    "heat_cmp_partial": ("heat/cmp_partial.json", "99a58345402f1efa"),
    "heat_cmp_elec": ("heat/cmp_elec.json", "a713c6bac231a01f"),
    "heat_d1_leg": ("heat/out_k4080/d1_leg_metrics.json", "b546ba4c65561b9e"),
    "elec_compare": ("elec/out/compare.json", "7d574379b3fcc963"),
    "leg_log": ("leg/verify_log.json", "b7911546902a566f"),
}
HEAT_CMP_GATES = ["BARRY-A-FROZENK-TESPY", "BARRYSU-A-TESPY", "SYN-A-TESPY", "SYN5-A-TESPY", "SYN-A-M3", "SYN5-A-M3",
                  "BARRY-C-SLACK", "BARRY-C-LOSS", "BARRY-C-REVERSED", "BARRY-C-TREE", "IES134-A-TESPY"]
HEAT_ELEC_GATES = ["MP9-A-MATPOWER", "MP118-A-MATPOWER", "WGU-PS118-A-MATPOWER", "BARRY-A-EL-MATPOWER",
                   "BARRY-C-EL-IPSA"]
HEAT_D1_LEG_GATES = ["D1-A-M2", "D1-A-M3", "D1-A-FROZENK", "D1-NEG", "IES134-LEG-TIGHT", "IES134-LEG-DEFAULT"]
VERIFY_REASON = ("verifier recompute outside the harness (S6a-2b verification, imported by decision D5): the verifier "
                 "computed the gate's comparison with its own scripts and recorded the metrics; the harness did not "
                 "check its states, run settings or inputs, so it is never a complete run")
VERIFY_CAVEAT = "verifier recompute outside the harness; exploratory; imported from the verifier's output files"
# the verifiers named IES134-LEG-TIGHT's registered extra entries by their table keys (GATE_EXTRAS of xval.registered):
# their names -> the harness's entry names, so that every entry they recomputed is imported (S6a-2c review)
LEG_TIGHT_NAMES = {"gen_Pg": "table:gen_Pg", "gen_Qg": "table:gen_Qg", "CCHP_C": "table:CCHP_C",
                   "CCHP_E": "table:CCHP_E", "CCHP_G": "table:CCHP_G", "GS1_G": "table:GS1_G",
                   "gas_f_m3_h@leaves": "gas_f_m3_h@zero_demand_leaves"}
# heat verifier (d1_leg_metrics.json): per-abc maxima under 'extra' -> harness entry (max over abc 1-4)
LEG_TIGHT_HEAT_EXTRA = {"gen_Pg": "table:gen_Pg", "gen_Qg": "table:gen_Qg",
                        "gas_f_zero_demand_leaves": "gas_f_m3_h@zero_demand_leaves"}


def _harness_names(gid, metrics: dict) -> dict:
    """The verifier's entry names mapped to the harness's (IES134-LEG-TIGHT's table and leaf entries)."""
    if gid != "IES134-LEG-TIGHT":
        return dict(metrics)
    return {LEG_TIGHT_NAMES.get(q, q): v for q, v in metrics.items()}


def _heat_leg_tight_extra(ent) -> dict:
    """The heat verifier's per-abc table / leaf maxima of IES134-LEG-TIGHT, as harness entries (max over abc)."""
    out = {}
    for row in ent.get("extra") or []:
        for key, name in LEG_TIGHT_HEAT_EXTRA.items():
            v = row.get(key) if isinstance(row, dict) else None
            if isinstance(v, (int, float)):
                out[name] = max(out.get(name, v), v)
    return out


VERIFY_REPO = {"source": "declared", "commit": HEAD_6E61, "commit_short": "6e61ab2", "dirty": True,
               "diff_sha256": None, "untracked": None, "untracked_sha256": None,
               "note": "the verifier's copy of the Mac tree at HEAD 6e61ab2 with the uncommitted xval/ as it stood on "
                       "2026-10-29 (the leg verifier's copy excluded xval/); its diff was not recorded"}


def _load(key):
    rel, prefix = VERIFY_FILES[key]
    p = VERIFY / rel
    sha = sha256_file(p)
    if not sha.startswith(prefix):
        raise ValueError(f"{p}: sha256 {sha} is not the verifier output this import was written for ({prefix}...)")
    return json.loads(p.read_text(encoding="utf-8")), f"{DESIGN_REL}/verify_s6a2b/{rel}", sha


def _vrec(gid, verifier, host, outcome, metrics, src_rel, src_sha, ended, command, notes, extra=None, env=None):
    return {"gate_id": gid, "area": AREA_VERIFY, "policy": "2.0.0", "outcome": outcome,
            "execution_id": f"import-verify-{verifier}-{gid}", "import_kind": "verifier_recompute",
            "complete": False, "reason": VERIFY_REASON, "exploratory": True,
            "quantities": list(metrics), "metrics": metrics, "states": None, "tests": [], "settings": {},
            "evidence_class": "R",
            "evidence": [f"[R] {src_rel} (sha256 {src_sha}): the verifier's recomputed metrics and its verdict",
                         f"[R] {DESIGN_REL}/s6a2b_result.json verifications[{verifier}] (recomputed, defects)"],
            "caveat": VERIFY_CAVEAT, "command": command, "started_utc": None, "ended_utc": ended,
            "run_date": "2026-10-29", "repo": dict(VERIFY_REPO), "host": dict(host), "env": dict(env or {}),
            "source": {"verifier": f"VERIFY:{verifier}", "file": src_rel, "sha256": src_sha}, "notes": notes,
            "extra": dict(extra or {})}


def _verify_records(known_entries) -> list:
    out = []
    # ---- heat verifier: engine on compute-host (its own ThermalNet), TESPy in a temporary venv on compute-host, compared on the Mac
    cmp_, rel, sha = _load("heat_cmp")
    part, prel, psha = _load("heat_cmp_partial")
    freeze = VERIFY / "heat" / "efts_venv_tespy_freeze.txt"
    for gid in HEAT_CMP_GATES:
        ent = cmp_[gid]
        rc = ent.get("recomputed")
        if gid == "BARRY-C-REVERSED":
            metrics = {"heat_reversed_pipe_set": {"equal": bool(ent["recomputed_pass"]),
                                                  "engine_set": ent.get("engine_set")}}
        else:
            metrics = {q: (v or {}).get("max_abs_diff") for q, v in (rc or {}).items()}
        metrics = {q: v for q, v in metrics.items() if q in known_entries(gid)}
        twice = gid in part and part[gid].get("recomputed") == rc
        out.append(_vrec(gid, "heat", {"alias": "compute-host", "compare": "Mac (v_compare.py)"},
                         "pass" if ent["recomputed_pass"] else "fail", metrics, rel, sha, "2026-10-29T17:49:57Z",
                         "verify_s6a2b/heat v_engine.py + v_tespy.py (compute-host), v_compare.py out_efts cmp_heat.json (Mac)",
                         "heat verifier: engine iescore M2 tight with the verifier's own ThermalNet construction on compute-host"
                         + ("; TESPy 0.11.3 with the verifier's own model in a temporary venv on compute-host (deleted)"
                            if "TESPY" in gid else "")
                         + ("; compared twice on the same outputs (cmp_partial.json then cmp_heat.json), identical "
                            "metrics" if twice else ""),
                         extra={"compared_twice": bool(twice), "first_comparison": prel if twice else None,
                                "first_comparison_sha256": psha if twice else None},
                         env=({"tespy_venv_pip_freeze_sha256": sha256_file(freeze),
                               "tespy_venv_pip_freeze_file": f"{DESIGN_REL}/verify_s6a2b/heat/efts_venv_tespy_freeze.txt"}
                              if "TESPY" in gid and freeze.is_file() else {})))
    # ---- heat verifier: electric gates whose reference is the gate's own (MATPOWER runpf or the published value)
    ce, rel, sha = _load("heat_cmp_elec")
    for gid in HEAT_ELEC_GATES:
        ent = ce[gid]
        metrics = {q: v for q, v in (ent.get("recomputed") or {}).items() if q in known_entries(gid)}
        out.append(_vrec(gid, "heat", {"alias": "gpu-host", "compare": "Mac (v_compare_elec.py)"},
                         "pass" if ent["recomputed_pass"] else "fail", metrics, rel, sha, "2026-10-29T17:49:39Z",
                         "verify_s6a2b/heat v_elec.py (gpu-host, ai4r-ies-core: engine and MATPOWER 8.1 runpf in "
                         "Octave) + v_compare_elec.py (Mac)",
                         "heat verifier, electric recompute: the engine at ElectricOptions(tol=1e-12) and MATPOWER runpf "
                         "(pf.tol 1e-12) on the verifier's own conversion of the case (arrays bit-identical to the "
                         "record's)"))
    # ---- heat verifier: D1 and the IES134 legacy gates on gpu-host
    d, rel, sha = _load("heat_d1_leg")
    for gid in HEAT_D1_LEG_GATES:
        ent = d[gid]
        metrics = {q: (v or {}).get("max_abs_diff") for q, v in (ent.get("metrics") or {}).items()}
        if gid == "IES134-LEG-TIGHT":
            metrics.update(_heat_leg_tight_extra(ent))
        metrics = {q: v for q, v in _harness_names(gid, metrics).items() if q in known_entries(gid)}
        out.append(_vrec(gid, "heat", {"alias": "gpu-host"}, "pass" if ent["pass"] else "fail", metrics, rel, sha,
                         "2026-10-29T17:48:10Z", "verify_s6a2b/heat v_d1.py (gpu-host, ai4r-ies-core)",
                         "heat verifier: the gate's comparison with the verifier's own loader of the case or reference "
                         "file" + ("; the table entries gen_Pg and gen_Qg and the zero-demand-leaf exception are the "
                                   "maxima over abc 1-4 of the verifier's per-state values (its 'extra'); the CCHP and "
                                   "GS1 table entries were not recomputed" if gid == "IES134-LEG-TIGHT" else "")))
    # ---- elec verifier: all 13 electric gates on gpu-host, compared on the Mac
    c, rel, sha = _load("elec_compare")
    for gid in sorted(c):
        ent = c[gid]
        metrics = {q: v.get("mine") for q, v in (ent.get("quantities") or {}).items() if q in known_entries(gid)}
        out.append(_vrec(gid, "elec", {"alias": "gpu-host", "compare": "Mac (v_compare.py)"},
                         "pass" if ent["my_verdict"] == "pass" else "fail", metrics, rel, sha, "2026-10-29T17:35:26Z",
                         "verify_s6a2b/elec v_core.py run2 + v_andes.py (gpu-host) + v_compare.py (Mac)",
                         "elec verifier: engine at ElectricOptions(tol=1e-12), MATPOWER 8.1 runpf in Octave, pandapower "
                         "3.5.6 through the verifier's own from_ppc adapter, ANDES 2.0.0 through its own MATPOWER reader "
                         "(env ai4r-ies-verify-indep on gpu-host); v_core.py run1 (pandapower adapter error, nothing "
                         "compared) is not an execution"))
    # ---- leg verifier: 8 gates on gpu-host
    L, rel, sha = _load("leg_log")
    for ex in L["executions"]:
        gid = ex["gate_id"]
        metrics = {q: v.get("mine") for q, v in (ex.get("quantities") or {}).items()}
        metrics = {q: v for q, v in _harness_names(gid, metrics).items() if q in known_entries(gid)}
        out.append(_vrec(gid, "leg", {"alias": "gpu-host"}, "pass" if ex["my_gate_passes"] else "fail", metrics,
                         rel, sha, "2026-10-29T17:37:00Z", f"{ex['command']} (verify_leg_gates.py sha256 "
                         f"{L.get('script_sha256')})",
                         "leg verifier: " + str(L.get("snapshot")) + "; env " + str(L.get("env")),
                         extra={"verifier_output": ex.get("output")}))
    return out


def plan(harness) -> list:
    """Every import (CI and verifier) as log_imported keyword dicts, in a fixed order."""
    pf2 = harness.policies.by_version("2.0.0")

    def known(gid):
        return harness._known_entries(pf2, gid)[2]
    recs = _ci_records() + _verify_records(known)
    if sha256_file(CI_LOG) != CI_LOG_SHA256:
        raise ValueError(f"{CI_LOG}: not the CI log copy this import was written for")
    return recs


def _kwargs(r) -> dict:
    keys = ("area", "outcome", "quantities", "policy", "execution_id", "import_kind", "caveat", "source", "complete",
            "reason", "exploratory", "command", "started_utc", "ended_utc", "run_date", "repo", "host", "env",
            "evidence_class", "evidence", "settings", "tests", "states", "notes")
    kw = {k: r.get(k) for k in keys}
    kw["metrics"] = r.get("metrics")
    kw["extra"] = r.get("extra")
    return kw


def import_evidence(harness) -> list:
    """Write the imported records (idempotent). Returns [(execution_id, 'written' | 'present')]."""
    from .store import RecordExists, same_import
    out = []
    for r in plan(harness):
        kw = _kwargs(r)
        rec_private = harness.is_private(harness._gate(harness.policy_file(r["policy"]), r["gate_id"])[0])
        store = harness.private_store if rec_private else harness.store
        path = store.record_path(r["gate_id"], r["execution_id"])
        if path.exists():
            if not same_import(path.read_bytes(), _render(harness, r["gate_id"], kw)):
                raise RecordExists(f"{path} exists with other content; records are never overwritten")
            logged = {ln.get("execution_id") for ln in store.read_lines(store.shard(r["area"]))}
            if r["execution_id"] not in logged:
                raise ValueError(f"{path} exists but has no line in {store.shard(r['area']).name}")
            out.append((r["execution_id"], "present"))
            continue
        harness.log_imported(r["gate_id"], **kw)
        out.append((r["execution_id"], "written"))
    return out


def _render(harness, gate_id, kw) -> bytes:
    import tempfile

    from .harness import Harness
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(repo=harness.repo, results=Path(tmp), policy_dir=harness.policy_dir, provenance=harness.prov)
        rec = h.log_imported(gate_id, **kw)
        return Path(rec["record_path"]).read_bytes()
