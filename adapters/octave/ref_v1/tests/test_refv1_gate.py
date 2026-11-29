"""scan/ref_gate.py, scan/ref_classify.py, scan/ref_census.py and scan/ref_compare.py without Octave: gates and
conventions read from cases/gates_v1.yaml (with fallbacks), shared census classification, enforced T3 limits."""
import csv
import copy
import gzip
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest
import yaml

from refv1_testutil import ROOT

import ref_classify as rc
import ref_compare
import ref_gate

GATES = ROOT / "cases" / "gates_v1.yaml"


def row(network, check, max_abs, norm=float("nan"), n=1):
    return {"network": network, "check": check, "unit": "", "n": n, "max_abs": max_abs,
            "max_normalized": max_abs / norm if norm == norm and norm else float("nan"), "normalizer_value": norm}


def by_check(res):
    return {c["check"]: c for c in res["checks"]}


@pytest.fixture(scope="module")
def gates():
    g, notes = ref_gate.load_gates(GATES)
    return g, notes


def test_gates_file_is_the_source(gates):
    g, notes = gates
    t2 = {x["id"]: x for x in g["gates"] if x["tier"] == "T2"}
    assert t2["T2-HC-TEMP-EXACT"]["threshold"] == 1e-2 and t2["T2-HC-TEMP-LEGACY"]["threshold"] == 1e-3
    assert g["_source"]["sha256"] and len(g["_source"]["sha256"]) == 64
    if str(g.get("gates_version", "")).startswith("1.1"):
        assert notes == []                                    # every convention key present: no fallback used


def test_conventions_from_the_workspace_record(gates):
    g, _ = gates
    leg = ref_gate.conventions_of({"engine_profile": "ref-v1/legacy", "patches_on": ["R11", "N04", "NSTOP"]}, g)
    assert (leg["model"], leg["hs1"]) == ("legacy_0278", "enthalpy_exact")
    cor = ref_gate.conventions_of({"engine_profile": "ref-v1/corrected", "patches_on": ["M20", "M21", "M36", "R11"]}, g)
    assert (cor["model"], cor["hs1"]) == ("exact", "enthalpy_exact")
    mix = ref_gate.conventions_of({"engine_profile": "ref-v1/corrected", "patches_on": ["M36"]}, g)
    assert mix["model"] == "mixed" and mix["hs1"] == "nodal"
    main = ref_gate.conventions_of({"engine_profile": None, "patches_on": []}, g)
    assert (main["model"], main["hs1"]) == ("legacy_0278", "nodal")


def test_temperature_gates_follow_the_state_convention(gates):
    g, _ = gates
    rows = [row("heat", "H3 supply pipe temperature-drop law (single-inflow nodes)", 5e-3),
            row("heat", "H3c supply drop law with legacy 0.278 factor (isolates ...)", 5e-4)]
    leg = ref_gate.apply_gates(rows, g, {"model": "legacy_0278", "hs1": "nodal"})
    c = by_check(leg)
    assert c[rows[0]["check"]]["applicable"] is False and c[rows[1]["check"]]["pass"] is True
    cor = ref_gate.apply_gates([row("heat", rows[0]["check"], 5e-3), row("heat", rows[1]["check"], 5e-3)], g,
                               {"model": "exact", "hs1": "nodal"})
    c = by_check(cor)
    assert c[rows[0]["check"]]["pass"] is True and c[rows[1]["check"]]["applicable"] is False
    assert cor["status"] == "pass"


def test_global_balance_load_floor_and_row_tags(gates):
    g, _ = gates
    tag = ref_gate._tag(g, "T2-HC-GLOBAL", "legacy_0278", [])
    native = "H8 global energy balance (enthalpy-exact sources) sum src - sum load - losses"
    own = f"H8 global energy balance (enthalpy-exact sources, {tag}) sum src - sum load - losses"
    rows = [row("heat", native, 4.4e-4, 0.3), row("heat", own, 5e-4, 0.3)]
    res = ref_gate.apply_gates(rows, g, {"model": "legacy_0278", "hs1": "nodal"})
    c = by_check(res)
    assert c[native]["applicable"] is False                    # exact-convention row: information on legacy states
    floor = next(x for x in g["gates"] if x["id"] == "T2-HC-GLOBAL").get("load_floor_MW", 0.0)
    if floor:
        assert c[own]["value"] == pytest.approx(5e-4 / max(0.3, floor)) and c[own]["pass"] is True
    g2 = copy.deepcopy(g)                                      # key missing -> convention_defaults (plain rel_load)
    for x in g2["gates"]:
        x.pop("load_floor_MW", None)
    c2 = by_check(ref_gate.apply_gates(rows, g2, {"model": "legacy_0278", "hs1": "nodal"}))
    assert c2[own]["value"] == pytest.approx(5e-4 / 0.3) and c2[own]["pass"] is False


def test_older_gates_file_falls_back_to_the_convention_key(tmp_path):
    raw = yaml.safe_load(GATES.read_text(encoding="utf-8"))
    for x in raw["gates"]:
        for k in ("model_convention", "row_convention", "load_floor_MW"):
            x.pop(k, None)
    for k in ("profile_conventions", "convention_defaults", "model_conventions"):
        raw.pop(k, None)
    p = tmp_path / "gates_old.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    g, notes = ref_gate.load_gates(p)
    t2 = {x["id"]: x for x in g["gates"] if x["tier"] == "T2"}
    assert t2["T2-HC-TEMP-EXACT"]["model_convention"] == "exact"
    assert t2["T2-HC-TEMP-LEGACY"]["model_convention"] == "legacy_0278"
    assert any("taken from convention" in n for n in notes) and any("load_floor_MW missing" in n for n in notes)
    tnotes = []
    assert ref_gate._tag(g, "T2-HC-SRC", "enthalpy_exact", tnotes) == "enthalpy-exact (slack)" and tnotes
    conv = ref_gate.conventions_of({"engine_profile": "ref-v1/legacy", "patches_on": ["R11"]}, g)
    assert conv["model"] == "legacy_0278"                      # validate_cases fallback profile table


# ----------------------------------------------------------------------------------------- classification
def test_classify_and_outcome():
    assert rc.classify(False, "", 0, 0, 0, True) == "FAILED"
    assert rc.classify(True, "VALID", 1, 0, 0, True) == "SILENT_BAD_STATE"
    assert rc.classify(True, "VALID", 0, 0, 0.2, True) == "SILENT_BAD_STATE"       # heat balance screen (R09+R11)
    assert rc.classify(True, "VALID", 0, 0, 0.2, False) == "CONVERGED_VALID"       # legacy reporting: no screen
    assert rc.classify(True, "DISPATCH_INVALID", 0, 0, 0, True) == "CONVERGED_DISPATCH_INVALID"
    assert rc.classify(True, "DERIVED_INPUT", 0, 0, 0, True) == "CONVERGED_DERIVED_INPUT"
    assert rc.classify_census_row({"status": "2", "validity": "-1"}, True) == "CRASH"
    assert rc.classify_census_row({"status": "0", "validity": "1", "heat_T_oob": "0", "cold_T_oob": "0",
                                   "heat_bal_resid": "0.001"}, True) == "CONVERGED_DISPATCH_INVALID"
    assert rc.outcome("CONVERGED_VALID", ["T3-L-DS-S"]) == "OK_WITH_LIMIT_VIOLATIONS"
    assert rc.outcome("CONVERGED_VALID", []) == "OK" and rc.outcome("FAILED", []) == "FAILED"


def test_enforced_limits_from_gates_and_fallback():
    lim, notes = rc.enforced_limits()
    assert lim["T3-L-DS-S"] == (None, 63.0) and lim["T3-L-V"] == (0.95, 1.05) and "T3-L-LINE" not in lim
    vals = {"V_min": 0.97, "V_max": 1.01, "gasP_min": 250, "gasP_max": 320, "DS_P": 60.0, "DS_Q": 25.0,
            "GS1_G": 5000, "HS1_H": 30, "CCHP_E": 14, "WT1bus_Q": 5}
    bad, skipped = rc.limit_flags(vals, lim)
    assert bad == ["T3-L-DS-S"] and "T3-L-EB-CAP" in skipped
    lim2, notes2 = rc.enforced_limits({"gates": []})
    assert lim2 == rc.FALLBACK_LIMITS and notes2


def test_census_end_to_end_with_shared_classifier(tmp_path, monkeypatch):
    """ref_census on a two-row batch: classes, outcome split and enforced limits by season."""
    import scipy.io as sio
    import ref_census
    H = np.full((2, 52), 1.0)
    H[1, 3] = 0.0                                              # row 2: a zero heat-load node (ZERO season)
    sio.savemat(tmp_path / "inp.mat", {"H": H, "ts": np.array(["2019-01-01 00:00", "2019-07-01 00:00"])})
    names = ["row", "ts", "status", "validity", "fail_reasons", "Iter_H", "MAX_mERROR_H", "HS1_H", "HS1_H_main_formula",
             "heat_bal_resid", "n_pruned_nodes", "hs1_negative", "heat_T_oob", "cold_T_oob", "V_lim", "V_min", "V_max",
             "gasP_min", "gasP_max", "DS_P", "DS_Q", "GS1_G", "CCHP_E", "WT1bus_Q", "wall_s", "error"]
    b = tmp_path / "batch"
    b.mkdir()
    cfg = {"profile": "legacy", "patch": {"R09": True, "R11": True, "M36": False}}
    with open(b / "census_0000.csv", "w", newline="", encoding="utf-8") as fh:
        fh.write(",".join(names) + "\n# cfg " + json.dumps(cfg) + "\n")
        w = csv.writer(fh)
        w.writerow([1, "2019-01-01 00:00", 0, 0, "", 17, 0.001, 30, 29.9, 0.001, 0, 0, 0, 0, 0, 0.97, 1.01, 250, 320,
                    62.0, 20.0, 5000, 14, 5, 0.2, ""])
        w.writerow([2, "2019-07-01 00:00", 0, 1, "", 16, 0.001, -3, -3, 0.001, 79, 1, 0, 0, 0, 0.97, 1.01, 250, 320,
                    10.0, 5.0, 3000, 10, 5, 0.2, ""])
    monkeypatch.setattr(sys, "argv", ["ref_census.py", str(tmp_path / "out"), str(tmp_path / "inp.mat"), f"x={b}"])
    ref_census.main()
    S = json.loads((tmp_path / "out" / "census_summary.json").read_text(encoding="utf-8"))
    x = S["configs"]["x"]
    assert x["heat_balance_screen"] is True
    assert x["classes"] == {"CONVERGED_VALID": 1, "CONVERGED_DISPATCH_INVALID": 1}
    assert x["outcome_by_season"]["HEAT"] == {"OK_WITH_LIMIT_VIOLATIONS": 1}       # DS 64.8 MVA > 63
    assert x["limit_violations_by_season"]["HEAT"] == {"T3-L-DS-S": 1}
    with gzip.open(tmp_path / "out" / "census_rows_x.csv.gz", "rt", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["outcome"] == "OK_WITH_LIMIT_VIOLATIONS" and rows[0]["limits_violated"] == "T3-L-DS-S"


def test_compare_sums_all_nan_as_nan():
    assert np.isnan(ref_compare.nan_sum(np.array([np.nan, np.nan])))
    assert ref_compare.nan_sum(np.array([1.0, np.nan, 2.0])) == 3.0


def test_gate_launch_and_slot_tools_use_the_shared_convention():
    scan = ROOT / "scan"
    slot = (scan / "ref_slot.sh").read_text(encoding="utf-8")
    assert '${AI4R_SLOT_DIR:-/tmp/ai4r_slots_' in slot and "AI4R_MAX_JOBS" in slot and "flock -n 9" in slot
    for f in scan.glob("ref_*.sh"):
        txt = f.read_text(encoding="utf-8")
        assert "REF_SLOTS" not in txt and "ai4r_ref_v1_slots" not in txt, f.name
        if "flock -n" in txt and f.name != "ref_slot.sh":
            pytest.fail(f"{f.name} has its own flock loop")
    for f in ("ref_run_one.sh", "ref_batch_one.sh", "ref_legacy_run.sh", "ref_gate_launch.sh"):
        assert "ai4r_slot_acquire" in (scan / f).read_text(encoding="utf-8"), f


@pytest.mark.skipif(os.name == "nt" or not (shutil.which("bash") and shutil.which("flock")),
                    reason="needs bash and flock(1) (Linux; on Windows `bash` may be the WSL launcher)")
def test_bash_slot_helper_uses_all_cores_and_shares_slots_with_python(tmp_path, monkeypatch):
    """With OMP_NUM_THREADS=1 exported (as the job scripts do) the bash helper still sees N = AI4R_MAX_JOBS or 3/4 of
    the cores, and a slot held by ies134.refv1 is skipped."""
    from ies134 import refv1
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path))
    monkeypatch.delenv("AI4R_MAX_JOBS", raising=False)
    monkeypatch.delenv("AI4R_SLOT_HELD", raising=False)
    if refv1.max_jobs() < 2:
        pytest.skip("host with fewer than 3 cores: one slot only")
    held = refv1.Slot(True)
    assert held.acquire() == 1
    env = dict(os.environ, OMP_NUM_THREADS="1")
    cmd = f"source {ROOT / 'scan' / 'ref_slot.sh'}; ai4r_slot_acquire 1; echo got=$AI4R_SLOT_HELD"
    r = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
    held.release()
    assert r.stdout.strip() == "got=2", r.stdout + r.stderr


def _gnu_tools():
    if os.name == "nt":                  # CreateProcess finds System32\bash.exe (WSL launcher) before Git Bash
        return False
    try:
        return all(subprocess.run([t, "--version"], capture_output=True, timeout=10).returncode == 0
                   for t in ("split", "xargs")) and shutil.which("bash") is not None
    except (OSError, subprocess.SubprocessError):
        return False


@pytest.mark.skipif(not _gnu_tools(), reason="needs bash with GNU split/xargs (Linux server tool)")
@pytest.mark.parametrize("save", [False, True])
def test_batch_launcher_runs_every_chunk_with_the_right_arguments(tmp_path, save):
    """Regression: without a save-rows file the job lines ended in a blank and `xargs -L 1` merged them all into
    one invocation (one chunk run, inputs .mat passed as save_file). A stand-in ref_batch_one.sh records its args."""
    repo = tmp_path / "repo"
    (repo / "scan").mkdir(parents=True)
    (repo / "scan" / "ref_batch_one.sh").write_text(
        'echo "$#|$*" >> "$(dirname "$4")/calls.txt"\necho "EXIT=0 stand-in" > "$4.log"\n', encoding="utf-8")
    rows = tmp_path / "rows.txt"
    rows.write_text("".join(f"{i}\n" for i in range(1, 8)), encoding="utf-8")
    out = tmp_path / "out"
    args = ["bash", str(ROOT / "scan" / "ref_batch_launch.sh"), "IN.mat", str(rows), "legacy", str(out), "2", "3"]
    if save:
        args.append("SAVE.txt")
    r = subprocess.run(args, env=dict(os.environ, REF_REPO=str(repo)), capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "REF BATCH DONE" in r.stdout, r.stdout + r.stderr
    calls = (out / "calls.txt").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 3                                       # 7 rows / chunk size 3 -> 3 chunks
    for c in calls:
        n, argv = c.split("|", 1)
        assert int(n) == (6 if save else 5), c
        assert argv.split()[0] == "IN.mat" and (argv.split()[-1] == "SAVE.txt") == save
