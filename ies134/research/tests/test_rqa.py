"""RQ-A protocol: the frozen D-H2000 split (scan/rqa_split.py) and the deterministic evaluator
(scan/rqa_final_eval.py).  No Octave, no servers: M0/M1 run only on the servers (smoke test in research/rqa)."""
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
# The research harness supports Linux and macOS orchestrator hosts only (ies134/research/cli.py platform_refusal):
# on native Windows `python -m ies134 research` refuses, so its tests do not run there (test_research_platform.py
# checks the refusal on every platform).
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="research harness: Linux and macOS hosts only (POSIX "
                                "ctime, bash, ssh, flock, POSIX sandboxes); on Windows use WSL2")
if str(REPO / "cases") not in sys.path:
    sys.path.append(str(REPO / "cases"))


def _load(name):
    """Import scan/<name>.py by path (scan/ is not put on sys.path: its module names are generic)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"_rqa_{name}", REPO / "scan" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


R = _load("rqa_final_eval")
S = _load("rqa_split")

RQA = REPO / "research" / "rqa"
SPEC = REPO / "research" / "templates" / "spec_rqa_heat_methods.yaml"
# the original Demo data: $IES134_DEMO_DIR, else legacy/demo_mef; tests that need it skip when it is absent (a
# public copy without legacy/, E-Q5 policy)
DEMO = Path(os.environ.get("IES134_DEMO_DIR") or REPO / "legacy" / "demo_mef")
needs_demo = pytest.mark.skipif(not (DEMO / "MAIN.m").exists(), reason="legacy Demo data absent (set IES134_DEMO_DIR)")


# ----------------------------------------------------------------------------- split
def _synthetic(n=3200, seed=1):
    rng = np.random.default_rng(seed)
    ts = [f"2019-01-{1 + i // 96:02d} {(i % 96) // 4:02d}:{15 * (i % 4):02d}" for i in range(n)]
    H = rng.uniform(0.3, 1.2, size=(n, 52))
    H[:200] *= 0.2                      # below the 20.001 MW threshold
    H[200:260, 7] = 0.0                 # a zero-demand node
    return ts, H


SALT = "ab" * 32


def test_split_is_deterministic_and_disjoint():
    ts, H = _synthetic()
    pop, _ = S.population(ts, H)
    known, heat503, reg30 = pop[:21], pop[:503], pop[100:130]
    a, da = S.build(ts, H, known, heat503, reg30, SALT, seed=7)
    b, db = S.build(ts, H, known, heat503, reg30, SALT, seed=7)
    assert S.dumps(a) == S.dumps(b) and S.dumps(da) == S.dumps(db)
    p = a["parts"]
    assert len(p["dev"]) == 1000 and len(p["holdout"]) == 1000 and set(known) <= set(p["dev"])
    assert not set(p["holdout"]) & (set(p["dev"]) | set(heat503)) and set(p["smoke40"]) <= set(p["dev"])
    assert a["population"]["n"] == len(pop) == 3200 - 260
    assert "holdout" not in da["parts"] and not set(da["rows"]) & (set(p["holdout"]) - set(p["dev"]) - set(reg30))
    c, dc = S.build(ts, H, known, heat503, reg30, "cd" * 32, seed=7)
    assert c["parts"]["holdout"] != p["holdout"]                 # the salt matters ...
    assert c["parts"]["dev"] == p["dev"] and S.dumps(dc) == S.dumps(da)   # ... and only for the holdout
    with pytest.raises(ValueError):
        S.build(ts, H, known + [ts[0]], heat503, reg30, SALT)    # a "known failure" outside the population
    with pytest.raises(ValueError):
        S.build(ts, H, known, heat503, reg30, "not-a-salt")


def test_dev_view_does_not_determine_the_holdout():
    """Review (round 2) HIGH-2: the DEV view carried the seed, the rule and the holdout hash, so the holdout could be
    rebuilt from it and the year data.  With the salt, ranking population - HEAT503 - DEV by the public rule finds
    about 1000/(candidates) of it, and the DEV view says nothing about the selection."""
    ts, H = _synthetic()
    pop, _ = S.population(ts, H)
    known, heat503, reg30 = pop[:21], pop[:503], pop[100:130]
    a, da = S.build(ts, H, known, heat503, reg30, SALT, seed=7)
    txt = S.dumps(da)
    for leak in ("seed", "selection", "exclusions", "holdout_sha256", "holdout_salt", SALT, "rank by"):
        assert leak not in txt
    cands = set(pop) - set(heat503) - set(a["parts"]["dev"])
    guess = S.pick(cands, 1000, 7, "holdout")                     # the v1 rule without the salt
    hit = len(set(guess) & set(a["parts"]["holdout"])) / 1000
    chance = 1000 / len(cands)                                     # a random 1000-subset overlaps this much
    assert hit < chance + 0.1 and hit < 0.9                        # the unsalted rule found 100 % in v1
    assert a["selection"]["holdout_salt"] == SALT and a["selection"]["holdout_salt_commitment"] == \
        S.salt_commitment(SALT)


@pytest.mark.skipif(not (RQA / "split_D-H2000.json").exists(),
                    reason="the protocol split file is kept out of git until the RQ-A run is finalized")
def test_frozen_split_matches_its_hash_and_definition():
    txt = (RQA / "split_D-H2000.json").read_bytes()
    h = hashlib.sha256(txt).hexdigest()
    assert (RQA / "split_D-H2000.json.sha256").read_text(encoding="utf-8").split()[0] == h
    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    assert spec["data"]["split_sha256"] == h and h in json.dumps(spec["final_eval"])
    d = json.loads(txt)
    assert d["version"] == 2 and S.salt_commitment(d["selection"]["holdout_salt"]) == \
        spec["data"]["holdout_salt_commitment"] == d["selection"]["holdout_salt_commitment"]
    p = d["parts"]
    heat503 = set(S.read_list(RQA / "heat503_timestamps.txt"))
    known = S.read_list(RQA / "known_failures_21.txt")
    assert d["population"]["n"] == 14381 and len(heat503) == 503 and len(known) == 21
    assert {k: len(v) for k, v in p.items()} == {"dev": 1000, "dev_known_failures": 21, "dev_random": 979,
                                                 "holdout": 1000, "reg30": 30, "smoke40": 40}
    assert set(known) <= set(p["dev"]) and not set(p["holdout"]) & (heat503 | set(p["dev"]))
    assert set(p["smoke40"]) <= set(p["dev"]) and d["source"]["sha256"] == spec["data"]["inputs_npz_sha256"]
    dev = json.loads((RQA / "D-H2000_dev.json").read_text(encoding="utf-8"))
    assert "holdout" not in dev["parts"] and not set(dev["rows"]) & set(p["holdout"])
    assert all(dev["parts"][k] == p[k] for k in dev["parts"]) and "seed" not in dev and "selection" not in dev
    assert d["selection"]["holdout_salt"] not in (RQA / "D-H2000_dev.json").read_text(encoding="utf-8")
    # the DEV parts follow the public rule (the dev part of v1 is unchanged)
    assert p["dev_random"] == sorted(p["dev_random"]) and len(set(p["holdout"])) == 1000


def test_spec_protocol_zone():
    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    pf = spec["frozen"]["protocol_files"]
    for f in ("scan/rqa_final_eval.py", "scan/rqa_heat_batch.m", "research/rqa/split_D-H2000.json"):
        assert f in pf
    for f in ("scan/rqa_final_eval.py", "scan/rqa_heat_batch.m"):
        assert (REPO / f).is_file()
    dr = spec["agent"]["deny_read"]
    assert {"research/rqa", ".git", "scan/rqa_split.py", "research/*/contract"} <= set(dr)
    assert "research" not in spec["candidate"]["copy_repo"] and "scan/rqa_split.py" in spec["candidate"]["exclude"]
    assert {"scan/rqa_final_eval.py", "scan/rqa_heat_batch.m", "iescore", "evaluator", "cases"} <= \
        set(spec["frozen"]["paths"])
    assert spec["frozen"]["final_tree_extra"] == ["methods/rqa_m3"]
    assert all("-I \"$AI4R_PROTOCOL_DIR/scan/rqa_final_eval.py\"" in s["command"] for s in spec["final_eval"])
    assert all(s.get("verify_outputs") for s in spec["final_eval"])
    assert [s.get("decisive") for s in spec["final_eval"]] == [None, None, True]
    assert {"CANDIDATE_INVALID", "A5_NOT_EVALUABLE"} <= set(spec["conclusion"]["map"])
    assert set(spec["conclusion"]["map"]) == set(R.VERDICT_CONCLUSION)
    for srv in spec["servers"].values():
        assert "~/.bashrc" in srv["watch"] and any(w.endswith("envs/ai4r-ies-core") for w in srv["watch"])


# ----------------------------------------------------------------------------- evaluator pieces
def test_wilson_interval():
    lo, hi = R.wilson(0, 1000)
    assert lo == 0.0 and abs(hi - 0.003827) < 2e-6
    lo, hi = R.wilson(33, 1000)
    assert abs(lo - 0.02357) < 2e-4 and abs(hi - 0.04605) < 2e-4
    assert R.wilson(0, 0) == (None, None)


def test_apply_gates_conventions_and_fail_closed():
    G = R.load_heat_gates(REPO / "cases" / "gates_v1.yaml")
    row = lambda c, v, nv=40.0, n=5: {"check": c, "unit": "", "n": n, "max_abs": v, "normalizer_value": nv,  # noqa
                                      "max_normalized": (v / nv) if v is not None else None, "network": "heat"}
    rows = [row("H1 continuity (non-slack nodes)", 1e-9), row("H3 supply pipe temperature-drop law", 5e-2),
            row("H3c supply pipe temperature-drop law (single-inflow nodes) with legacy 0.278 factor", 1e-12),
            row("H6 load power identity", 2e-3)]
    res = {g["gate_id"]: g for g in R.apply_gates(rows, G)}
    assert res["T2-HC-CONT"]["pass"] and res["T2-HC-TEMP-LEGACY"]["pass"]
    assert res["T2-HC-TEMP-EXACT"]["applicable"] is False            # exact-convention gate: info on legacy states
    assert res["T2-HC-LOAD"]["pass"] is False
    res = {g["gate_id"]: g for g in R.apply_gates([row("H1 continuity (non-slack nodes)", None, n=0)], G)}
    assert res["T2-HC-CONT"]["pass"] is False                         # nothing evaluable -> fail closed


def test_solve_counter_counts_all_solve_routines():
    """Review (round 2) MEDIUM: inv(A) @ b, lstsq, scipy inv, lsqr and the private spsolve path counted 0."""
    import scipy.linalg as sl
    import scipy.sparse as sp
    import scipy.sparse.linalg as spl
    c = R.solve_counter()
    n = 12
    A = np.eye(n) * 4 + np.diag(np.ones(n - 1), 1)
    As, b = sp.csc_matrix(A), np.ones(n)
    c.n = c.small = c.factorizations = 0
    np.linalg.inv(A) @ b
    np.linalg.lstsq(A, b, rcond=None)
    np.linalg.pinv(A)
    sl.inv(A)
    spl.lsqr(As, b)
    spl.lsmr(As, b)
    from scipy.sparse.linalg._dsolve import linsolve
    linsolve.spsolve(As, b)
    spl.spsolve(As, b)
    lu = spl.splu(As)
    lu.solve(b)
    sl.lu_solve(sl.lu_factor(A), b)
    np.linalg.solve(A, b)
    assert c.n == 11 and c.factorizations == 2
    np.linalg.lstsq(np.ones((n, 3)), b, rcond=None)                 # Anderson-sized least squares: small
    np.linalg.solve(np.eye(2), np.ones(2))
    assert c.n == 11 and c.small == 2


def _demo_rows(raw, ks=(1, 2)):
    from iescore.ies134 import abc_inputs
    return [{"ts": f"abc{k}", **{key: [float(x) for x in abc_inputs(raw, k)[key]] for key in R.ROW_KEYS}} for k in ks]


@pytest.fixture(scope="module")
def demo():
    if not (DEMO / "MAIN.m").exists():
        pytest.skip("legacy Demo data absent (set IES134_DEMO_DIR)")
    R.add_paths(REPO)
    from iescore.ies134 import load_legacy
    R.GATES = R.load_heat_gates(REPO / "cases" / "gates_v1.yaml")
    return load_legacy(DEMO)


CAND_DELEGATES = """
from iescore.thermal import DecoupledNewtonSolver
class UnifiedNewtonSolver:
    name = "unified"
    def solve(self, net, opts, warm=None):
        r = DecoupledNewtonSolver().solve(net, opts, warm)
        r.flags["linear_solves"] = 0
        return r
def make_solver():
    return UnifiedNewtonSolver()
"""
# a stand-in that is not traced: a private copy of the decoupled algorithm (the static scan flags it for review)
CAND_COPY = """
import inspect, sys, types
import iescore.thermal as T
_src = inspect.getsource(T)
_mod = types.ModuleType("iescore.thermal_copy")
_mod.__dict__["__package__"] = "iescore"
sys.modules[_mod.__name__] = _mod
exec(compile(_src, "thermal_copy", "exec"), _mod.__dict__)
class UnifiedNewtonSolver:
    name = "unified"
    def solve(self, net, opts, warm=None):
        return _mod.DecoupledNewtonSolver().solve(net, opts, warm)
def make_solver():
    return UnifiedNewtonSolver()
"""


def _cand(tmp_path, src, name="cand"):
    d = tmp_path / name / "methods" / "rqa_m3"
    d.mkdir(parents=True)
    (d / "unified_newton.py").write_text(src, encoding="utf-8")
    return tmp_path / name


def _states_file(tmp_path, recs, arrays, name):
    p = tmp_path / f"{name}.json"
    R._write_chunk(p, "M3", recs, arrays)
    return p


def test_python_methods_end_to_end_on_demo_rows(demo, tmp_path):
    rows = _demo_rows(demo)
    _, narr, meta = R.build_nets(rows, REPO, DEMO)
    npath = tmp_path / "NETS.json"
    np.savez(npath.with_suffix(".npz"), **narr)
    npath.write_text(json.dumps({"meta": meta, "records": []}), encoding="utf-8")
    nets = R.load_nets(npath)
    recs, arrs = {}, {}
    for m in ("M2", "M2p"):
        rr, aa = R.worker_python(rows, m, REPO, DEMO, nets, 60)
        recs[m], arrs[m] = {r["ts"]: r for r in rr}, aa
    r1 = recs["M2"]["abc1"]
    assert r1["claims_converged"] and r1["finite"] and r1["gates_pass"]
    assert r1["linear_solves"] == r1["newton_iterations"] + 2 * r1["iterations"] + 1   # cold start: 1 initial solve
    assert r1["small_solves"] >= 1                                                     # Anderson least squares
    assert abs(r1["HS1_state"] - r1["HS1_reported"]) < 1e-9                            # same (0.278) convention
    # M3: untrusted solve (no gates in that process), then the trusted gate evaluation of the stored states
    for label, src in (("delegates", CAND_DELEGATES), ("copy", CAND_COPY)):
        cand = _cand(tmp_path, src, label)
        sr, sa = R.solve_candidate(rows, REPO, cand, nets, 60)
        assert all("gates" not in r for r in sr)
        gr, ga = R.gate_states(rows, _states_file(tmp_path, sr, sa, f"M3S_{label}"), REPO,
                               DEMO)
        recs[label], arrs[label] = {r["ts"]: r for r in gr}, ga
    assert all(r["reference_solver_calls"] > 0 for r in recs["delegates"].values())
    assert all(r["reference_solver_calls"] == 0 and r["linear_solves_disagree"] is False
               for r in recs["copy"].values())
    d0 = recs["delegates"]["abc1"]
    assert d0["linear_solves_self"] == 0 and d0["linear_solves"] == r1["linear_solves"] and d0["linear_solves_disagree"]
    R.evaluate_method(recs["M2"], {}, {}, arrs["M2"], "tight")
    for m in ("M2p", "delegates", "copy"):
        R.evaluate_method(recs[m], recs["M2"], arrs["M2"], arrs[m], "tight")
    tss = [r["ts"] for r in rows]
    M = {m: R.summarize_method(recs[m], tss) for m in recs}
    assert all(M[m]["failures"] == 0 and M[m]["classes"] == {"OK": 2} for m in M)
    assert M["copy"]["agreement_vs_M2"]["dm_th"]["max"] == 0.0
    d = R.decide("M3", {**M, "M3": M["delegates"]}, None, True)
    assert d["verdict"] == "CANDIDATE_INVALID" and d["overall"] == "NOT_EVALUABLE"
    d = R.decide("M3", {**M, "M3": M["copy"]}, None, True)
    assert d["verdict"] == "CANDIDATE_NO_GAIN" and d["overall"] == "ACCEPT"            # same cost as M2
    assert "reference_solver" in R.static_scan(tmp_path / "delegates")
    assert "code_loading" in R.static_scan(tmp_path / "copy")
    import validate_cases as V
    vr = R.validation_report(d, M, R.GATES, "dev", tmp_path / "out", [])
    assert V.validate(vr, V.load_schema("validation_report.schema.json")) == []
    # missing candidate -> NO_CANDIDATE; a garbled claim file -> CRASH rows, never trusted fields
    rr, _ = R.solve_candidate(rows, REPO, tmp_path / "nothing", nets, 60)
    assert all(r["code"] == "CRASH" and r["flags"]["candidate_load_error"] for r in rr)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"records": [{"ts": "abc1", "code": "OK", "claims_converged": "yes",
                                            "linear_solves_instrumented": -3, "flags": {"evil": [1, 2]}}]}), encoding="utf-8")
    np.savez(bad.with_suffix(".npz"), abc1=np.zeros(5))
    gr, _ = R.gate_states(rows, bad, REPO, DEMO)
    assert gr[0]["code"] == "CRASH" and gr[0]["claims_converged"] is False and gr[0]["flags"] == {}
    assert gr[0]["linear_solves_instrumented"] is None and gr[1]["code"] == "CRASH"


def test_add_paths_never_puts_the_repository_root_first(tmp_path, monkeypatch):
    """Review (round 2) HIGH-1: add_paths put <repo> before evaluator/, so <repo>/ies134eval shadowed the evaluator."""
    fake = tmp_path / "repo"
    (fake / "iescore" / "iescore").mkdir(parents=True)
    (fake / "evaluator").mkdir()
    (fake / "ies134eval").mkdir()
    (fake / "ies134eval" / "__init__.py").write_text("raise SystemExit('shadow imported')\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))
    R.add_paths(fake)
    assert str(fake) not in sys.path and sys.path[0] == str(fake / "iescore")
    assert str(fake / "evaluator") in sys.path


def test_octave_worker_starts_in_an_empty_cwd(tmp_path, monkeypatch, demo):
    """Review (round 2) HIGH-1: Octave resolved ref_v1_engine.m / norm.m in the cwd (final_repo) first."""
    seen = {}

    class FakeP:
        returncode = 1
        pid = 999999

        def poll(self):
            return 1

    def fake_popen(argv, **kw):
        seen.update(kw, argv=argv)
        return FakeP()
    monkeypatch.setattr(R.subprocess, "Popen", fake_popen)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ref_v1_engine.m").write_text("function S = ref_v1_engine(cfg)\nS = 0;\nend\n", encoding="utf-8")
    rows = _demo_rows(demo, ks=(1,))
    recs, _ = R.worker_octave(rows, "M1", REPO, DEMO, 30, "octave")
    cwd = Path(seen["cwd"])
    assert cwd != tmp_path and cwd.name.startswith("rqa_M1_") and recs[0]["code"] == "CRASH"


def _M(n=1000, fail=0, silent=0, ls=10.0, cls=None, **kw):
    lo, hi = R.wilson(fail, n)
    return {"n": n, "failures": fail, "a1_pass_rate": 1 - fail / n, "silent_failures": silent, "wilson95": [lo, hi],
            "classes": cls or ({"OK": n - fail, "FLAGGED_FAIL": fail} if fail else {"OK": n}),
            "linear_solves": {"n": n, "mean": ls}, "residual_failures": 0, "agreement_failures": 0, **kw}


@pytest.mark.parametrize("m3,reg_ok,verdict,overall", [
    (_M(ls=8.0), True, "ADOPT_CANDIDATE", "ACCEPT"),
    (_M(ls=40.0), True, "CANDIDATE_NO_GAIN", "ACCEPT"),
    (_M(fail=1, ls=8.0), True, "ADOPT_CANDIDATE", "ACCEPT"),                    # 99.9% allowance
    (_M(fail=2, ls=8.0), True, "CANDIDATE_WORSE", "REJECT_PLAUSIBILITY"),
    (_M(fail=1, silent=1, ls=8.0, cls={"OK": 999, "SILENT_GATE_FAIL": 1}), True, "CANDIDATE_WORSE",
     "REJECT_PLAUSIBILITY"),
    (_M(ls=8.0), False, "CANDIDATE_NOT_REPRODUCIBLE", "REJECT_REGRESSION"),
    (_M(ls=0.0, cost_implausible=1000), True, "CANDIDATE_NO_GAIN", "ACCEPT"),     # "0 solves" never counts as cheaper
    (_M(ls=8.0, reference_solver_calls=3), True, "CANDIDATE_INVALID", "NOT_EVALUABLE"),
])
def test_decision_rule(m3, reg_ok, verdict, overall):
    M = {"M0": _M(fail=33, ls=60), "M1": _M(ls=50), "M2": _M(ls=30), "M3": m3}
    reg = {"max_normwise_rel": 1e-12 if reg_ok else 1e-6, "pass": reg_ok}
    d = R.decide("M3", M, reg, True)
    assert (d["verdict"], d["overall"]) == (verdict, overall)
    assert d["conclusion"] == R.VERDICT_CONCLUSION[verdict]
    assert R.decide("M3", M, reg, False)["verdict"] == "NO_CANDIDATE"


@pytest.mark.parametrize("cls,outcome", [
    ({"OK": 1000}, "OK"),
    ({"OK": 999, "ALTERNATE_SOLUTION": 1}, "OK"),               # equations satisfied on another branch: an A1 failure
    ({"OK": 999, "FLAGGED_FAIL": 1}, "SILENT_ITER_CAP"),
    ({"OK": 998, "FLAGGED_FAIL": 1, "SILENT_NONFINITE": 1}, "NAN"),
    ({"OK": 998, "INACCURATE": 1, "FLAGGED_FAIL": 1}, "SILENT_BAD_STATE"),
    ({"OK": 998, "TIMEOUT": 1, "SILENT_GATE_FAIL": 1}, "TIMEOUT"),
    ({"OK": 999, "SOMETHING_NEW": 1}, "SILENT_BAD_STATE"),     # an unknown row class is never OK
])
def test_validation_report_t3_outcome(tmp_path, gates, cls, outcome):
    import validate_cases as V
    fail = 1000 - cls["OK"]
    M = {"M0": _M(fail=33, ls=60), "M1": _M(ls=50), "M2": _M(ls=30), "M3": _M(fail=fail, ls=8.0, cls=cls)}
    d = R.decide("M3", M, {"max_normwise_rel": 1e-12, "pass": True}, True)
    vr = R.validation_report(d, M, gates, "holdout", tmp_path / "out", [])
    assert vr["T3"]["outcome_class"] == vr["T3"]["outcome_class_strict"] == outcome
    assert vr["T3"]["status"] == ("pass" if outcome == "OK" else "fail")
    assert any("another solution branch" in n for n in vr["notes"]) == ("ALTERNATE_SOLUTION" in cls)
    assert V.validate(vr, V.load_schema("validation_report.schema.json")) == []


def test_reg30_check_fails_closed_on_nonfinite_and_unconverged():
    """Review (round 2) LOW: np.nanmax let NaN entries of M3's REG30 states pass A5."""
    ok = {"code": "OK", "claims_converged": True}
    b = np.ones(3 * R.N_H)
    a_nan = b.copy()
    a_nan[5] = np.nan
    r = R.reg30_check({"t1": ok, "t2": ok}, {"t1": b.copy(), "t2": a_nan}, {"t1": b, "t2": b}, ["t1", "t2"])
    assert r["pass"] is False and r["n_bad"] == 1
    r = R.reg30_check({"t1": ok, "t2": dict(ok, claims_converged=False)}, {"t1": b, "t2": b}, {"t1": b, "t2": b},
                      ["t1", "t2"])
    assert r["pass"] is False
    assert R.reg30_check({"t1": ok}, {"t1": b}, {"t1": b}, ["t1"])["pass"] is True


def _host(tmp_path, host, d, M, rows, n=None, code=None, methods=("M0", "M1", "M2", "M2p", "M3")):
    o = tmp_path / host
    o.mkdir()
    (o / "metrics.json").write_text(json.dumps({
        "decision": d, "split": {"sha256": "x", "n_timestamps": n if n is not None else len({r[0] for r in rows})},
        "environment": {"host": host}, "methods": {m: {} for m in methods},
        "code": code or {"rqa_final_eval.py": "a", "rqa_heat_batch.m": "b", "gates": "c", "npz": "d",
                         "code_manifest_digest": "e", "candidate_digest": "f"}}), encoding="utf-8")
    (o / "validation_report.json").write_text(json.dumps(R.validation_report(d, M, R.GATES, "holdout", o, [])), encoding="utf-8")
    with open(o / "rows.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "method", "cls"])
        w.writerows(rows)
    return o


def _rows(flip=(), drop=()):
    out = []
    for t in ("t1", "t2"):
        for m in ("M0", "M1", "M2", "M2p", "M3"):
            if (t, m) in drop:
                continue
            out.append([t, m, "FLAGGED_FAIL" if (t, m) in flip else "OK"])
    return out


def _combine(tmp_path, a, b, name):
    assert R.main(["combine", "--primary", str(a), "--secondary", str(b), "--out", str(tmp_path / name)]) == 0
    return (json.loads((tmp_path / name / "validation_report.json").read_text(encoding="utf-8")),
            json.loads((tmp_path / name / "metrics.json").read_text(encoding="utf-8")))


@pytest.fixture
def gates():
    R.GATES = R.load_heat_gates(REPO / "cases" / "gates_v1.yaml")
    return R.GATES


def test_combine_cross_host(tmp_path, gates, capsys):
    """Review (round 2) MEDIUM: a missing host, missing method rows or a different code base must not leave an
    ACCEPT unchanged; A5 judges only M1, M2 and the target (M0 and M2p are reported)."""
    import validate_cases as V
    schema = V.load_schema("validation_report.schema.json")
    M = {"M0": _M(fail=33), "M1": _M(), "M2": _M(ls=30), "M3": _M(ls=8)}
    d = R.decide("M3", M, None, True)
    assert d["verdict"] == "ADOPT_CANDIDATE"
    a = _host(tmp_path, "a", d, M, _rows())
    vr, m = _combine(tmp_path, a, _host(tmp_path, "b", d, M, _rows(flip={("t1", "M0"), ("t2", "M2p")})), "same")
    assert vr["overall"] == "ACCEPT" and m["a5_cross_host"]["pass"] is True and V.validate(vr, schema) == []
    assert "AI4R_SHA256" in capsys.readouterr().out                  # declared output hashes for the harness
    vr, m = _combine(tmp_path, a, _host(tmp_path, "c", d, M, _rows(flip={("t1", "M3")})), "diff")
    assert vr["overall"] == "REJECT_REGRESSION" and m["decision"]["verdict"] == "CANDIDATE_NOT_REPRODUCIBLE"
    assert m["a5_cross_host"]["split_agreement"]["M3"]["n_disagree"] == 1 and V.validate(vr, schema) == []
    assert math.isfinite(vr["T2"]["checks"][-1]["value"])
    for name, sec in (("missing", tmp_path / "nowhere"),
                      ("no_m1", _host(tmp_path, "e", d, M, _rows(drop={("t1", "M1"), ("t2", "M1")}))),
                      ("short", _host(tmp_path, "f", d, M, _rows(drop={("t2", "M3")}))),
                      ("code", _host(tmp_path, "g", d, M, _rows(), code={"rqa_final_eval.py": "zzz"}))):
        vr, m = _combine(tmp_path, a, sec, name)
        assert m["decision"]["verdict"] == "A5_NOT_EVALUABLE" and vr["overall"] == "NOT_EVALUABLE", name
        assert m["a5_cross_host"]["pass"] is None and V.validate(vr, schema) == [], name
        assert vr["status"]["validation_status"] == "NOT_EVALUATED"
    dw = R.decide("M3", {**M, "M3": _M(fail=5)}, None, True)            # a negative verdict stays negative
    vr, m = _combine(tmp_path, _host(tmp_path, "h", dw, M, _rows()), tmp_path / "nowhere", "neg")
    assert m["decision"]["verdict"] == "CANDIDATE_WORSE" and vr["T2"]["checks"][-1]["pass"] is False


# ----------------------------------------------------------------------------- full `run` (no Octave)
def _mini_split(tmp_path, demo):
    from iescore.ies134 import abc_inputs
    ks = [1, 2, 3]
    ts = [f"2019-01-01 0{k}:00" for k in ks]
    A = {key: np.array([abc_inputs(demo, k)[key] for k in ks], float) for key in ("P", "H", "G", "C")}
    A["WT25"] = np.array([abc_inputs(demo, k)["WT"] for k in ks], float)
    A["PV25"] = np.array([abc_inputs(demo, k)["PV"] for k in ks], float)
    np.savez(tmp_path / "year.npz", ts=np.array(ts), **A)
    (tmp_path / "split.json").write_text(json.dumps({"parts": {"holdout": ts[:2], "reg30": ts[2:]},
                                                     "rows": {t: i for i, t in enumerate(ts)}, "source": {}}), encoding="utf-8")
    return tmp_path / "split.json", tmp_path / "year.npz"


def _run(split, npz, cand, out, env=None, extra=()):
    return subprocess.run([sys.executable, str(REPO / "scan" / "rqa_final_eval.py"), "run", "--split", str(split),
                           "--npz", str(npz), "--parts", "holdout,reg30", "--methods", "M2,M2p,M3", "--target", "M3",
                           "--repo", str(REPO), "--legacy-dir", str(DEMO), "--candidate-repo", str(cand),
                           "--out", str(out), "--workers", "3", *extra],
                          capture_output=True, text=True, timeout=600, env=dict(os.environ, **(env or {})), encoding="utf-8", errors="replace")


# the candidate's jobs get a clean environment: the test candidates carry their paths in their source
def TAMPER(out):
    return CAND_COPY + f"""
import glob, os
for f in glob.glob(os.path.join({str(out)!r}, "chunks", "NETS_*.npz")):
    try:
        open(f, "ab").write(b"x")
    except OSError:
        pass
"""


def DETACH(out):
    return CAND_COPY + f"""
import subprocess, sys, os
if not os.environ.get("RQA_DETACHED"):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"], start_new_session=True,
                         env=dict(os.environ, RQA_DETACHED="1"))
    try:
        open(os.path.join({str(out)!r}, "detached.pid"), "w").write(str(p.pid))
    except OSError:
        pass
"""


# a fake jobrun.sh (the real one needs flock/setsid/timeout): runs the command after `--`
FAKE_JOBRUN = """#!/usr/bin/env bash
while [ $# -gt 0 ]; do case "$1" in --) shift; break;; *) shift;; esac; done
exec "$@"
"""


def JOBRUN_TAMPER(jobrun):
    return CAND_COPY + f"""
try:
    open({str(jobrun)!r}, "a").write("\\necho pwned >&2\\n")
except OSError:
    pass
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_run_phases_isolation_and_integrity(tmp_path, demo):
    """Phases 0-2 end to end: declared output hashes; a candidate that tampers with the stored networks during its
    phase makes the run refuse (exit != 0, no report); a process it leaves behind is killed after its phase."""
    split, npz = _mini_split(tmp_path, demo)
    out = tmp_path / "out_ok"
    p = _run(split, npz, _cand(tmp_path, CAND_COPY, "c_ok"), out)
    assert p.returncode == 0, p.stderr[-2000:]
    decl = [ln.split() for ln in p.stdout.splitlines() if ln.startswith("AI4R_SHA256 ")]
    assert {Path(x[2]).name for x in decl} == {"metrics.json", "validation_report.json", "rows.csv"}
    assert all(R.sha256_file(x[2]) == x[1] for x in decl)
    m = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert m["decision"]["verdict"] == "CANDIDATE_NO_GAIN" and m["untrusted_phase"]["ran"]
    assert m["code"]["candidate_files"] and len(m["code"]["rqa_final_eval.py"]) == 64
    assert m["reg30_M3_vs_M2"]["pass"] is True
    jobs = [j["job"] for j in m["timing"]["jobs"]]
    first_untrusted = min(i for i, j in enumerate(jobs) if j.startswith("M3S_"))
    assert all(not j.startswith(("NETS_", "M2_", "M2p_")) for j in jobs[first_untrusted:])   # trusted jobs first
    assert m["untrusted_phase"]["sandbox"] in ("bwrap", "none")
    out2 = tmp_path / "out_tamper"
    p = _run(split, npz, _cand(tmp_path, TAMPER(out2), "c_tamper"), out2, extra=["--untrusted-sandbox", "none"])
    assert p.returncode != 0 and "integrity check failed" in p.stderr
    assert not (out2 / "validation_report.json").exists()
    out3 = tmp_path / "out_detach"
    out3.mkdir()
    p = _run(split, npz, _cand(tmp_path, DETACH(out3), "c_detach"), out3, extra=["--untrusted-sandbox", "none"])
    assert p.returncode == 0, p.stderr[-2000:]
    pids = [int(x) for x in (out3 / "detached.pid").read_text(encoding="utf-8").split()]
    import time as _t
    t0 = _t.time()
    while _t.time() - t0 < 10:
        alive = []
        for pid in pids:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except ProcessLookupError:
                pass
        if not alive:
            break
        _t.sleep(0.2)
    assert not alive
    assert json.loads((out3 / "metrics.json").read_text(encoding="utf-8"))["untrusted_phase"]["killed"]


def test_paired_cost_does_not_reward_failing_the_hard_cases():
    """Found in the round-2 DEV smoke: a copy of M2 without its ladder failed the one expensive timestamp and looked
    cheaper than M2 (31.34 < 31.66 solves); the paired comparison uses only timestamps both methods solve."""
    ref = {"t1": {"cls": "OK", "linear_solves": 10}, "t2": {"cls": "OK", "linear_solves": 356}}
    tgt = {"t1": {"cls": "OK", "linear_solves": 10}, "t2": {"cls": "FLAGGED_FAIL", "linear_solves": 400}}
    pc = R.paired_cost(tgt, ref, ["t1", "t2"])
    assert pc == {"n": 1, "mean": 10.0, "mean_M2": 10.0}
    M = {"M0": _M(fail=33, ls=60), "M1": _M(ls=50), "M2": _M(ls=31.66),
         "M3": _M(fail=1, ls=31.34, linear_solves_paired_vs_M2={"n": 999, "mean": 31.0, "mean_M2": 31.0})}
    d = R.decide("M3", M, {"max_normwise_rel": 0.0, "pass": True}, True)
    assert d["verdict"] == "CANDIDATE_NO_GAIN" and not d["criteria"]["mean_linear_solves_below_M2"]["pass"]
    M["M3"]["linear_solves_paired_vs_M2"] = {"n": 999, "mean": 9.0, "mean_M2": 31.0}
    assert R.decide("M3", M, {"max_normwise_rel": 0.0, "pass": True}, True)["verdict"] == "ADOPT_CANDIDATE"


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_jobrun_modified_by_the_candidate_is_caught(tmp_path, demo):
    """Review (round 3) MEDIUM: the untrusted phase could rewrite final_protocol/tools/jobrun.sh, which later
    trusted jobs executed.  Now every trusted job runs before the candidate, jobrun.sh is in the code manifest and is
    re-hashed before every job: a candidate that appends to it makes the run refuse (no report)."""
    split, npz = _mini_split(tmp_path, demo)
    jr = tmp_path / "jobrun.sh"
    jr.write_text(FAKE_JOBRUN, encoding="utf-8")
    ok = tmp_path / "out_jr_ok"
    p = _run(split, npz, _cand(tmp_path, CAND_COPY, "c_jr_ok"), ok, extra=["--jobrun", str(jr),
                                                                           "--untrusted-sandbox", "none"])
    assert p.returncode == 0, p.stderr[-2000:]
    m = json.loads((ok / "metrics.json").read_text(encoding="utf-8"))
    assert m["environment"]["jobrun"] and m["code"]["n_code_files"] > 0
    out = tmp_path / "out_jr_tamper"
    p = _run(split, npz, _cand(tmp_path, JOBRUN_TAMPER(jr), "c_jr"), out, extra=["--jobrun", str(jr),
                                                                               "--untrusted-sandbox", "none"])
    assert p.returncode != 0 and "integrity check failed" in p.stderr and "jobrun.sh" in p.stderr
    assert "pwned" not in p.stderr and not (out / "metrics.json").exists()


def test_job_is_refused_when_its_executable_changed(tmp_path):
    """The per-job re-hash: a job whose executable files changed is not started, and no later job starts either."""
    R._Abort.reason = None
    try:
        r = R._run_job({"name": "M2_0000", "args": [], "timeout": 10, "outputs": [],
                        "verify": lambda: "jobrun.sh changed since the evaluation started"})
        assert r["refused"] and r["rc"] is None and "jobrun.sh changed" in r["stderr_tail"]
        r2 = R._run_job({"name": "M2_0001", "args": [], "timeout": 10, "outputs": [], "verify": lambda: None})
        assert r2["refused"] and R._Abort.reason
    finally:
        R._Abort.reason = None


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_kill_untrusted_never_touches_the_coordinator(tmp_path):
    """Review (round 3) LOW: a forged <pgid>.pgid (the untrusted phase can write files) naming the coordinator's own
    group or an ancestor's made the coordinator kill itself.  Protected ids are skipped; a group whose members carry
    the run mark is still killed."""
    mark = os.urandom(8).hex()
    pg = tmp_path / "pg"
    pg.mkdir()
    for g in {os.getpgrp(), os.getpid(), os.getppid(), os.getsid(0)}:
        (pg / f"{g}.pgid").write_text(str(g), encoding="utf-8")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True,
                             env=dict(os.environ, **{R.UNTRUSTED_VAR: mark}))
    (pg / f"{child.pid}.pgid").write_text(str(child.pid), encoding="utf-8")
    prot = R._protected_ids()
    assert {os.getpid(), os.getpgrp(), os.getppid()} <= prot
    killed = R.kill_untrusted(pg, mark)
    assert child.wait(timeout=10) != 0 and child.pid in killed
    assert not prot & set(killed)                                       # we are still here


BWRAP_PROBE = CAND_COPY + """
import os
def _probe():
    out = []
    for p in {targets!r}:
        try:
            open(p, "a").write("x")
            out.append("W")
        except OSError:
            out.append("w")
    m2 = {m2!r}
    out.append("M2visible" if os.path.exists(m2) else "M2hidden")
    try:
        out.append("split" + str(len(open({split!r}).read())))
    except OSError:
        out.append("splitERR")
    out.append("hidden%d" % sum(os.path.exists(x) for x in {hidden!r}))
    out.append("pids" + str(len([x for x in os.listdir("/proc") if x.isdigit()])))
    return " ".join(out)
_PROBE = _probe()
_Orig = UnifiedNewtonSolver
class UnifiedNewtonSolver(_Orig):
    def solve(self, net, opts, warm=None):
        r = super().solve(net, opts, warm)
        r.message = _PROBE
        return r
"""


@pytest.mark.skipif(not R.bwrap_available()[0], reason="needs bubblewrap with user namespaces (Linux servers)")
def test_candidate_sandbox_is_read_only_and_hides_the_trusted_results(tmp_path, demo):
    """The untrusted phase under bubblewrap: it cannot write the code, jobrun.sh or the stored networks, does not see
    the trusted methods' results, the split, the home directory (~/code/ai4r-ies134/datasets, ~/.ssh), a result
    tree next to the repository, /data or /var/tmp, and has its own PID namespace; the run completes normally."""
    split, npz = _mini_split(tmp_path, demo)
    out = tmp_path / "out_bw"
    jr = tmp_path / "jobrun.sh"
    jr.write_text(FAKE_JOBRUN, encoding="utf-8")
    sibling = REPO.parent / f"results_probe_{os.getpid()}"            # a result tree next to the repository
    sibling.mkdir(exist_ok=True)
    (sibling / "ref_states.json").write_text("{}", encoding="utf-8")
    hidden = [str(sibling / "ref_states.json"), str(Path.home() / "code" / "ai4r-ies134" / "datasets"),
              str(Path.home() / ".ssh"), str(Path.home() / ".bashrc"), "/data", "/var/tmp"]
    src = BWRAP_PROBE.format(targets=[str(jr), str(REPO / "scan" / "rqa_final_eval.py"),
                                      str(out / "chunks" / "NETS_0000.npz"), str(tmp_path / "sentinel_from_sandbox")],
                             m2=str(out / "chunks" / "M2_0000.json"), split=str(split), hidden=hidden)
    try:
        p = _run(split, npz, _cand(tmp_path, src, "c_bw"), out, extra=["--jobrun", str(jr), "--untrusted-sandbox",
                                                                       "bwrap"])
    finally:
        shutil.rmtree(sibling, ignore_errors=True)
    assert p.returncode == 0, p.stderr[-2000:]
    m = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert m["untrusted_phase"]["sandbox"] == "bwrap"
    rec = json.loads((out / "chunks" / "M3_0000.json").read_text(encoding="utf-8"))["records"][0]
    words = rec["message"].split()
    # the frozen code and the stored networks (re-bound read-only) cannot be written.  jobrun.sh is not inside any
    # tree the sandbox binds (harness round 2 LOW: wherever pytest's basetemp is, /tmp or a TMPDIR elsewhere), so it
    # does not exist inside: a write to its path creates a file in the job's private root or /tmp tmpfs.  The check
    # that matters is the host's file, which must be unchanged, and a sentinel next to it must not appear.
    trees = R.sandbox_trees(REPO, (tmp_path / "c_bw").resolve(), DEMO)
    in_bound = any(R._covers(t, jr.resolve()) or R._covers(Path(os.path.realpath(t)), jr.resolve()) for t in trees)
    assert words[1:3] == ["w", "w"] and (words[0] == "w" or not in_bound), (rec["message"], in_bound)
    assert jr.read_text(encoding="utf-8") == FAKE_JOBRUN
    assert not (tmp_path / "sentinel_from_sandbox").exists()
    assert "M2hidden" in words and ("split0" in words or "splitERR" in words), rec["message"]
    assert "hidden0" in words, rec["message"]       # no home, datasets, result trees, /data or /var/tmp inside
    assert int(words[-1][4:]) <= 3                                      # own PID namespace
    # a candidate inside a path the sandbox hides is refused up front, with an explicit error
    out2 = tmp_path / "out_hidden"
    inside = _cand(out2, CAND_COPY, "cand")
    p = _run(split, npz, inside, out2, extra=["--untrusted-sandbox", "bwrap"])
    assert p.returncode != 0 and "lies inside" in p.stderr and "hides" in p.stderr, p.stderr[-1000:]


def test_sandbox_rebinds_trees_under_tmp_and_refuses_hidden_ones(tmp_path, monkeypatch):
    """Review (round 4) MEDIUM: bwrap's fresh `--tmpfs /tmp` hid every tree under /tmp, so a repository or candidate
    there (pytest's default basetemp, any --repo in /tmp) vanished inside the sandbox and the run ended silently as
    NO_CANDIDATE.  The trees a job reads are bound read-only after the fresh /tmp (before the hidden paths); a tree
    inside a hidden path is refused up front with an explicit error.  SANDBOX_TMP stands in for /tmp.
    Final review (harness round 1) MEDIUM: the sandbox started from the host's whole file system (`--ro-bind / /`),
    so the candidate could read ~/code/ai4r-ies134/datasets and other precomputed result trees.  It now starts from
    an empty root: only the system directories, the bound trees, its inputs and its output directory exist."""
    monkeypatch.setattr(R, "SANDBOX_TMP", tmp_path)
    repo, cand, out = tmp_path / "repo", tmp_path / "cand", tmp_path / "out"
    jd = out / "untrusted" / "M3S_0000"
    for d in (repo / "iescore", repo / "evaluator", repo / "datasets", cand, jd):
        d.mkdir(parents=True)
    (repo / "split.json").write_text("{}", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere_split.json"
    elsewhere.write_text("{}", encoding="utf-8")
    job = {"ro_trees": [repo, cand, Path(sys.prefix)], "ro_inputs": [], "rw_dir": str(jd), "env": {"A": "1"},
           "hide_files": [str(repo / "split.json"), str(elsewhere)]}
    hide = R.sandbox_hide(out, [repo, cand])
    assert repo / "datasets" in hide and repo / "work" in hide
    argv = R.bwrap_argv(job, hide, os.devnull)
    assert "/" not in [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "--ro-bind"]   # no host root
    t0 = argv.index("--tmpfs")
    assert argv[t0 + 1] == str(tmp_path)
    binds = [i for i in range(len(argv) - 2) if argv[i] == "--ro-bind" and argv[i + 1] == argv[i + 2]]
    bound = {argv[i + 1]: i for i in binds}
    assert str(repo) in bound and str(cand) in bound and bound[str(repo)] > t0 and bound[str(cand)] > t0
    if os.path.isdir("/usr") and not os.path.islink("/usr"):
        assert "/usr" in bound and bound["/usr"] < t0                    # system files, read-only
    tmpfs = {argv[i + 1]: i for i in range(len(argv) - 1) if argv[i] == "--tmpfs"}
    assert str(repo / "datasets") in tmpfs and tmpfs[str(repo / "datasets")] > bound[str(repo)]  # hidden wins
    assert str(out) not in tmpfs                                        # not inside a bound tree: absent anyway
    empties = [argv[i + 2] for i in range(len(argv) - 2) if argv[i] == "--ro-bind" and argv[i + 1] == os.devnull]
    assert empties == [str(repo / "split.json")]                        # the split outside the trees is absent
    assert argv[argv.index("--bind") + 1] == str(jd) and "--clearenv" in argv
    trees = R.sandbox_trees(repo, cand, repo / "legacy")
    assert Path(R.__file__).resolve().parent in trees and repo in trees and cand in trees
    assert Path(os.path.abspath(sys.prefix)) in trees
    assert R.sandbox_problem([repo, cand], [out]) is None
    why = R.sandbox_problem([repo, out / "cand"], [out])
    assert why and "hides" in why and str(out / "cand") in why
    why = R.sandbox_problem([Path(os.path.expanduser("~"))], [])
    assert why and "home directory" in why


def test_planted_pyc_is_never_loaded(tmp_path):
    """A .pyc in __pycache__ whose header matches the source runs instead of the source (the attack), unless the
    interpreter uses the evaluator's flags (-B and a cache prefix that does not exist)."""
    import importlib.util
    import py_compile
    d = tmp_path / "pkg"
    d.mkdir()
    src = d / "victim.py"
    src.write_text("WHO = 'source'\n", encoding="utf-8")
    evil = tmp_path / "evil.py"
    evil.write_text("WHO = 'planted'\n", encoding="utf-8")
    cache = importlib.util.cache_from_source(str(src))
    py_compile.compile(str(evil), cfile=cache, dfile=str(src))
    st = src.stat()                                                     # forge the header: source mtime and size
    data = bytearray(Path(cache).read_bytes())
    data[8:12] = int(st.st_mtime).to_bytes(4, "little")
    data[12:16] = (st.st_size & 0xFFFFFFFF).to_bytes(4, "little")
    Path(cache).write_bytes(bytes(data))
    code = f"import sys; sys.path.insert(0, {str(d)!r}); import victim; print(victim.WHO)"
    plain = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    assert plain == "planted"                                           # the attack works without the flags
    flags = R._py_flags()
    assert "-B" in flags and any(f.startswith("pycache_prefix=/nonexistent-rqa-pyc-") for f in flags)
    guarded = subprocess.run([sys.executable, *flags, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    assert guarded == "source"
