"""T2 gates read from cases/gates_v1.yaml (thresholds, model_convention, row_convention, load floor).

Unit tests use small synthetic gate documents, so they do not depend on the exact contents of the project
file; the integration tests run the unmodified evaluator on iescore states.
"""
import copy

import numpy as np
import pytest
from iescore_testkit import needs_legacy

from iescore import evaladapter as ea
from iescore.profiles import get_profile
from iescore_testkit import raw, evaluator  # noqa: F401  (pytest fixtures)

ROW = dict(unit="", n=1, normalizer="", normalizer_value=float("nan"), max_normalized=float("nan"))


def row(network, check, max_abs, load=None, n=1):
    r = dict(ROW, network=network, check=check, max_abs=max_abs, n=n)
    if load is not None:
        r.update(normalizer_value=load, max_normalized=max_abs / load)
    return r


def doc(**over):
    gates = [dict(id=i, tier="T2", network=n, applies_to=a, kind=k, threshold=t, **copy.deepcopy(x))
             for i, n, a, k, t, x in ea.T2_GATES_FALLBACK]
    out = {"gates_version": "test", "gates": gates, "convention_defaults": dict(ea.FALLBACK_DEFAULTS),
           "model_conventions": ea.FALLBACK_MODEL_CONVENTIONS,
           "profile_conventions": {"iescore/legacy": {"model": "legacy_0278", "hs1": "nodal"},
                                   "iescore/corrected": {"model": "exact", "hs1": "nodal"}},
           "_source": "test", "_fallback": False}
    out.update(over)
    return out


def full_rows(extra=()):
    """One passing row for every gated evaluator check of a legacy-convention state."""
    rs = [row("electric", "E1 nodal active-power mismatch", 1e-9), row("electric", "E3 branch flows", 1e-12),
          row("electric", "E6 global balance", 1e-9), row("gas", "G1 node balance", 1e-12),
          row("gas", "G3 pipe law residual as equivalent pressure-drop error", 1e-13),
          row("gas", "G3 pipe law residual relative to own pipe drop (pipes with |dP^2|>1 kPa^2)", 1e-12),
          row("heat", "H1 continuity (non-slack nodes)", 1e-11), row("heat", "H2 loop pressure equation", 1e-17, load=1.0),
          row("heat", "H3c supply drop law with legacy 0.278 factor", 1e-14), row("heat", "H3 supply pipe law", 2e-3),
          row("heat", "H5b return temperature at load nodes minus To", 0.0), row("heat", "H6 load power identity", 1e-12),
          row("heat", "H7 source power: set/reported minus cp q (Ts - Tr) from flows", 1e-13),
          row("heat", "H8 global energy balance (enthalpy-exact sources) sum src - sum load - losses", 4.4e-4, load=0.3),
          row("coupling", "CCHP heat recomputed from flows", 1e-13), row("coupling", "CCHP_E identity", 1e-16, load=1.0)]
    return rs + list(extra)


LEGACY = {"model": "legacy_0278", "hs1": "nodal"}
EXACT = {"model": "exact", "hs1": "nodal"}


def gate(out, gid):
    return next(g for g in out["gates"] if g["id"] == gid)


def test_project_gates_file_is_the_default_source():
    d = ea.load_gates()
    assert d["_source"].endswith("cases/gates_v1.yaml") and not d["_fallback"]
    ids = {g["id"] for g in ea.t2_list(d)}
    assert {"T2-HC-GLOBAL", "T2-HC-TEMP-EXACT", "T2-G-LAW-DP"} <= ids


def test_embedded_mirror_only_without_the_file(monkeypatch):
    monkeypatch.setattr(ea, "find_gates_file", lambda path=None: None)
    d = ea.load_gates()
    assert d["_fallback"] and d["_source"] == "embedded" and "not found" in d["_fallback_reason"]
    with pytest.raises(FileNotFoundError):
        monkeypatch.undo()
        ea.load_gates("/nonexistent/gates.yaml")


def test_state_conventions_from_profile_table_and_definitions():
    d = doc()
    assert ea.state_conventions("legacy", d)["model"] == "legacy_0278"
    assert ea.state_conventions("corrected", d)["model"] == "exact"
    assert ea.state_conventions(get_profile("legacy").with_(gas_friction="weymouth"), d)["model"] == "mixed"
    sink = ea.state_conventions(get_profile("corrected").with_(sink_slack_Tr=65.0), d)
    assert sink["model"] == "exact" and "modified" in sink["engine_profile"]
    d2 = doc(profile_conventions={})
    assert ea.state_conventions("legacy", d2)["model"] == "legacy_0278"       # matched against model_conventions


def test_model_convention_selects_the_temperature_gate():
    out = ea.apply_t2(full_rows(), LEGACY, doc(), engine="builtin")
    assert gate(out, "T2-HC-TEMP-LEGACY")["status"] == "PASS"
    assert gate(out, "T2-HC-TEMP-EXACT")["status"] == "NOT_APPLICABLE"        # 2e-3 K row would fail if gated
    assert out["status"] == "pass"


def test_load_floor_and_row_convention_of_the_global_balance():
    # legacy state, only the evaluator's exact-convention H8 row: if_missing native -> gated with the 1 MW floor
    out = ea.apply_t2(full_rows(), LEGACY, doc(), engine="builtin")
    g = [c for c in out["checks"] if c["gate_id"] == "T2-HC-GLOBAL"][0]
    assert g["applicable"] and g["normalizer"] == 1.0 and g["value"] == pytest.approx(4.4e-4) and g["pass"]
    # the same row without a floor (gates 1.0.1 behaviour) fails: 4.4e-4 / 0.3 MW = 1.47e-3 > 1e-3
    d0 = doc()
    for G in d0["gates"]:
        G.pop("load_floor_MW", None)
        G.pop("row_convention", None)
    assert ea.apply_t2(full_rows(), LEGACY, d0, engine="builtin")["failed"] == ["T2-HC-GLOBAL"]
    # with the balance recomputed in the state's convention, that row is gated and the exact row is information
    rows = full_rows([row("heat", "H8 global energy balance (enthalpy-exact sources, legacy 0.278 convention) sum src", 3e-15,
                          load=0.3)])
    out = ea.apply_t2(rows, LEGACY, d0 | {"gates": doc()["gates"]}, engine="builtin")
    hs = [c for c in out["checks"] if c["gate_id"] == "T2-HC-GLOBAL"]
    assert [c["applicable"] for c in hs] == [False, True] and out["status"] == "pass"


def test_corrected_gas_law_rows_are_required_for_exact_states():
    rows = full_rows([row("heat", "H3 supply", 1e-14)])
    out = ea.apply_t2(rows, EXACT, doc(), engine="builtin")
    assert out["status"] == "not_evaluable" and "T2-G-LAW-DP" in out["not_evaluated_gates"]
    rows += [row("gas", "G3 pipe law residual as equivalent pressure-drop error [corrected law: Re = v d / nu]", 1e-13),
             row("gas", "G3 pipe law residual relative to own pipe drop [corrected law: Re = v d / nu]", 1e-12)]
    out = ea.apply_t2(rows, EXACT, doc(), engine="builtin")
    assert gate(out, "T2-G-LAW-DP")["status"] == "PASS"


def test_a_gate_without_rows_is_not_evaluated_never_a_vacuous_pass():
    rows = [r for r in full_rows() if not r["check"].startswith("E1 ")]
    out = ea.apply_t2(rows, LEGACY, doc(), engine="builtin")
    assert gate(out, "T2-E-NODAL")["status"] == "NOT_EVALUATED" and out["status"] == "not_evaluable" and out["pass"] is None


def test_shared_and_builtin_engines_agree():
    d = ea.load_gates()
    if ea._shared_engine(d)[0] is None:
        pytest.skip("cases/validate_cases.py does not expose apply_t2_gates")
    for conv, rows in ((LEGACY, full_rows()), (EXACT, full_rows()), ({"model": "mixed", "hs1": "nodal"}, full_rows())):
        a = ea.apply_t2(rows, conv, d, engine="shared")
        b = ea.apply_t2(rows, conv, d, engine="builtin")
        key = lambda o: [(c["gate_id"], c["check"], c["applicable"], c["pass"], c["value"]) for c in o["checks"]]  # noqa: E731
        assert key(a) == key(b) and a["status"] == b["status"]


def test_shared_engine_is_never_loaded_from_the_gates_directory(tmp_path, monkeypatch):
    """Second review: a gates file given by path or environment must not make the adapter execute a
    validate_cases.py that sits next to it."""
    import shutil
    monkeypatch.delenv("IESCORE_GATE_ENGINE", raising=False)
    src = ea.find_gates_file()
    if src is None:
        pytest.skip("cases/gates_v1.yaml not available")
    marker = tmp_path / "EXECUTED"
    shutil.copy(src, tmp_path / "gates_v1.yaml")
    (tmp_path / "validate_cases.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n"
                                                "def apply_t2_gates(rows, doc, conv):\n    raise RuntimeError\n", encoding="utf-8")
    monkeypatch.setenv("AI4R_GATES_FILE", str(tmp_path / "gates_v1.yaml"))
    d = ea.load_gates()
    assert d["_source"] == "<external>/gates_v1.yaml"
    out = ea.apply_t2(full_rows(), LEGACY, d)
    assert not marker.exists()
    assert out["gate_engine"] in ("cases/validate_cases.py", "iescore built-in (gates_v1 convention_rules)")
    assert out["gate_engine_note"]


def test_shared_engine_failure_is_recorded_and_opt_in_is_explicit(tmp_path, monkeypatch):
    monkeypatch.delenv("IESCORE_GATE_ENGINE", raising=False)
    bad = tmp_path / "broken_engine.py"
    bad.write_text("raise ImportError('broken on purpose')\n", encoding="utf-8")
    out = ea.apply_t2(full_rows(), LEGACY, doc(), shared_engine_path=bad)
    assert out["gate_engine"].startswith("iescore built-in") and "failed to import" in out["gate_engine_note"]
    assert "broken on purpose" in out["gate_engine_note"]
    with pytest.raises(ImportError):
        ea.apply_t2(full_rows(), LEGACY, doc(), engine="shared", shared_engine_path=bad)
    monkeypatch.setenv("IESCORE_GATE_ENGINE", "builtin")
    out = ea.apply_t2(full_rows(), LEGACY, doc())
    assert out["gate_engine"].startswith("iescore built-in") and "IESCORE_GATE_ENGINE" in out["gate_engine_note"]


def test_gates_path_environment_variable(tmp_path, monkeypatch):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_text("gates: []\n", encoding="utf-8"); b.write_text("gates: []\n", encoding="utf-8")
    monkeypatch.delenv("AI4R_GATES_FILE", raising=False)
    monkeypatch.setenv("AI4R_GATES", str(b))                  # deprecated alias still honoured
    assert ea.find_gates_file() == b
    monkeypatch.setenv("AI4R_GATES_FILE", str(a))             # the shared name wins
    assert ea.find_gates_file() == a
    assert ea.find_gates_file(b) == b                          # an explicit path wins over both


@needs_legacy
def test_low_load_legacy_state_passes_in_its_own_convention(raw, tmp_path, evaluator):
    """Review finding: legacy-profile summer states with heat load < 0.44 MW failed T2-HC-GLOBAL only through the
    0.278 vs 1/3.6 loss convention.  Derived case shaped like the 2019 summer evenings: abc=1 with a single
    loaded heat node (row entry 7, 0.3 MW) and every other heat load zero (MH1 prunes the idle feeders)."""
    from iescore import ies134
    from iescore.system import solve_system
    inp = ies134.abc_inputs(raw, 1)
    inp["H"] = np.zeros_like(inp["H"])
    inp["H"][6] = 0.3
    res = solve_system(ies134.build_case(inp, raw=raw), "legacy")
    assert res.converged and res.identity["status"] == "derived" and "heat_dispatch_invalid" in res.flags
    assert res.heat.flags["pruned_nodes"]
    g = ea.evaluate_t2(res, tmp_path)
    assert g["status"] == "pass", (g["failed"], g["not_evaluated"])
    hs = [c for c in g["checks"] if c["gate_id"] == "T2-HC-GLOBAL" and c["network"] == "heat"]
    own = [c for c in hs if "legacy 0.278 convention" in c["check"]][0]
    exact = [c for c in hs if "legacy 0.278" not in c["check"]][0]
    assert own["applicable"] and own["value"] < 1e-9 and not exact["applicable"]
    assert exact["value"] * max(1.0, 0.3) > 1e-4              # the convention gap itself (~4.4e-4 MW) is still reported


@needs_legacy
def test_mixed_model_profile_is_not_evaluable_not_passed(raw, tmp_path, evaluator):
    from iescore import ies134
    from iescore.system import solve_system
    prof = get_profile("legacy").with_(gas_friction="weymouth")
    res = solve_system(ies134.build_case(raw=raw, abc=1), prof)
    g = ea.evaluate_t2(res, tmp_path)
    assert g["conventions"]["model"] == "mixed" and g["status"] == "not_evaluable" and g["pass"] is None
    assert np.isfinite(res.gas.P_gauge).all()


def test_installed_copy_never_guesses_the_repository(tmp_path):
    """Review: evaladapter took <package>/../../cases as the repository, so a pip-installed copy looked next to
    site-packages (and could execute an unrelated cases/validate_cases.py there). Now only the checkout that holds
    this very package, or $AI4R_REPO, is used, and both must carry the repository markers."""
    import json
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    from iescore import pathutil
    repo = pathutil.repo_root()
    if repo is None:
        pytest.skip("not running from an AI4R-IES134 checkout")
    assert pathutil.is_repo_root(repo) and not pathutil.is_repo_root(tmp_path)
    lib = tmp_path / "lib" / "python3.x"
    site = lib / "site-packages"
    shutil.copytree(Path(pathutil.__file__).resolve().parent, site / "iescore",
                    ignore=shutil.ignore_patterns("__pycache__"))
    marker = tmp_path / "EXECUTED"
    (lib / "cases").mkdir(parents=True)                          # what the old <pkg>/../../cases guess would find
    (lib / "cases" / "gates_v1.yaml").write_text("gates: []\n", encoding="utf-8")
    (lib / "cases" / "validate_cases.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n", encoding="utf-8")
    code = ("import json, sys; sys.path.insert(0, sys.argv[1]); from iescore import pathutil, evaladapter as ea; "
            "r = pathutil.repo_root(); g = ea.find_gates_file(); m, note = ea._shared_engine(None); "
            "print(json.dumps([str(r) if r else None, str(g) if g else None, m is None, note]))")
    env = {k: v for k, v in os.environ.items() if k not in ("AI4R_REPO", "AI4R_GATES_FILE", "AI4R_GATES",
                                                            "IESCORE_GATE_ENGINE", "PYTHONPATH")}

    def run(extra):
        p = subprocess.run([sys.executable, "-c", code, str(site)], env=dict(env, **extra), cwd=str(tmp_path),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout.strip().splitlines()[-1])

    root, gates, no_engine, note = run({})
    assert root is None and gates is None and no_engine and "AI4R_REPO" in note
    assert not marker.exists()
    root, gates, no_engine, note = run({"AI4R_REPO": str(repo)})
    assert Path(root) == repo and Path(gates) == repo / "cases" / "gates_v1.yaml" and not marker.exists()
    root, *_ = run({"AI4R_REPO": str(lib)})                      # not a checkout: rejected
    assert root is None and not marker.exists()
