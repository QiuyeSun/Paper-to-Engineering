"""ref-v1 Octave tests: refactor identity, every numerical / model_handling patch on a timestamp that needs it,
the corrected profile, batch-path identity, input validation, flags, provenance and the portable driver.

Marked `octave`; they skip cleanly without GNU Octave, MATPOWER or the legacy Demo data (legacy/demo_mef or
$IES134_DEMO_DIR), and the fixture-row tests also skip when tests/fixtures/ was removed. Most runs go through ONE
Octave process (ies134.refv1.run_batch; about 0.3 s per run), so the module takes about two minutes.
Agreement with MAIN.m or the evaluator is same-implementation / partial-independence evidence, not truth.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import pytest

from refv1_testutil import ENG, LEGACY, ROOT, fixture, octave_status

from ies134 import refv1

OK, WHY = octave_status()
pytestmark = [pytest.mark.octave, pytest.mark.skipif(not OK, reason=WHY or "Octave not ready")]
CFG = ENG / "configs"


def P(**kw):
    return {"profile": "legacy", "patch": kw}


# id, spec, data source (Demo row abc or fixture id), save workspace
JOBS = [
    ("abc1_asis", "asis", 1, True),
    ("abc1_legacy", "legacy", 1, True),
    ("abc1_legacy_noNREL", P(NREL=False), 1, True),
    ("abc1_legacy_ra", str(CFG / "legacy_ra.json"), 1, True),
    ("abc1_corrected", "corrected", 1, True),
    ("abc1_legacy_tight", str(CFG / "legacy_tight.json"), 1, True),
    ("abc1_legacy_tight_oldreport", {"profile": "legacy", "tight": True, "nstop_report": False}, 1, True),
    ("micro_asis", str(CFG / "micro_asis.json"), 1, True),
    ("micro_legacy_ra", str(CFG / "micro_legacy_ra.json"), 1, True),
    ("micro_corrected", str(CFG / "micro_corrected.json"), 1, True),
    ("cold_reversed", {"profile": "legacy", "dev": {"EC": [[20.0, 5.0], [0.0, 0.0]]}}, 1, False),
    ("neg_dev", {"profile": "legacy", "dev": {"EB": [[-0.1, 0.1], [0.0, 0.0]]}}, 1, False),
    ("F0117_asis", "asis", "C25_20190117T2200", False),
    ("F0117_legacy", "legacy", "C25_20190117T2200", True),
    ("F0117_corrected", "corrected", "C25_20190117T2200", False),
    ("F0117_noN04", P(N04=False, N17B=False, NREL=False), "C25_20190117T2200", False),
    ("F0117_N04", P(NREL=False), "C25_20190117T2200", False),
    ("F0117_tight", str(CFG / "legacy_tight.json"), "C25_20190117T2200", True),
    ("F0117_tight_noZG", {"profile": "legacy", "tight": True, "patch": {"ZG": False}, "cap": {"G": 3000}},
     "C25_20190117T2200", False),
    ("F0117_ra", {"profile": "legacy", "classes": ["reporting", "assembly"]}, "C25_20190117T2200", False),
    ("F0117_ra_G18", {"profile": "legacy", "classes": ["reporting", "assembly"], "patch": {"G18": True}},
     "C25_20190117T2200", False),
    ("F1102_noN17B", P(N17B=False, NREL=False), "D25_20191102T2045", False),
    ("F1102_N17B", P(NREL=False), "D25_20191102T2045", False),
    ("F0326_noNSTOP", P(NSTOP=False), "D25_20190326T2015", True),
    ("F0326_legacy", "legacy", "D25_20190326T2015", True),
    ("F0125_noNPF", P(NPF=False), "C25_20190125T1700", True),
    ("F0125_legacy", "legacy", "C25_20190125T1700", True),
    ("F0329_noNREL", P(NREL=False), "Y25_20190329T0015", False),
    ("F0329_legacy", "legacy", "Y25_20190329T0015", True),
    ("F0329_oldreport", {"profile": "legacy", "nstop_report": False}, "Y25_20190329T0015", True),
    ("F0329_corrected", "corrected", "Y25_20190329T0015", True),
    ("F0401_asis", "asis", "C25_20190401T0000", False),
    ("F0401_legacy", "legacy", "C25_20190401T0000", True),
    ("F0401_noMH1", P(MH1=False), "C25_20190401T0000", False),
    ("F0401_noMHZ", P(MHZ=False), "C25_20190401T0000", False),
    ("F0401_corrected", "corrected", "C25_20190401T0000", True),
]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    d = tmp_path_factory.mktemp("refv1_runs")
    jobs = []
    for jid, spec, src, save in JOBS:
        rows, abc = None, 1
        if isinstance(src, str):
            fx = fixture(src)
            if fx is None:
                continue
            rows = fx["rows"]
        else:
            abc = src
        jobs.append(refv1.make_job(spec, id=jid, abc=abc, rows=rows, out_mat=str(d / f"{jid}.mat") if save else None))
    res = refv1.run_batch(jobs, timeout=600)
    return {r["id"]: r for r in res}, d


def get(runs, jid):
    r = runs[0].get(jid)
    if r is None:
        pytest.skip("fixture rows not present")
    return r


def ws(runs, jid):
    import scipy.io as sio
    get(runs, jid)
    return sio.loadmat(str(runs[1] / f"{jid}.mat"), squeeze_me=True, struct_as_record=False)


def compare(runs, a, b, tol=0.0):
    import ref_compare
    return ref_compare.compare(ws(runs, a), ws(runs, b), tol)


@pytest.fixture(scope="module")
def gate():
    import ref_gate
    g, notes = ref_gate.load_gates()
    cache = {}

    def run(runs, jid):
        if jid not in cache:
            get(runs, jid)
            cache[jid] = ref_gate.gate_workspace(str(runs[1] / f"{jid}.mat"), g, None, None, notes)
        return cache[jid]
    return run


def failed_gates(rec):
    return sorted({c["gate_id"] for c in rec["failed"]})


def octave_eval(code, cwd, timeout=600):
    exe, mp = refv1.find_octave(), refv1.matpower()
    env = refv1.octave_env(exe, mp, cwd, threads=1)
    r = subprocess.run([exe, *refv1.octave_args(exe), "--eval", code], cwd=str(cwd), env=env, capture_output=True,
                       text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return r


# ----------------------------------------------------------------------------------------- (a) refactor
def test_asis_bitwise_equals_legacy_main(runs, tmp_path):
    """Profile asis (no patch) reproduces the original MAIN.m workspace bit for bit at abc = 1."""
    import ref_compare
    demo = tmp_path / "demo"
    shutil.copytree(LEGACY, demo)                              # MAIN.m runs in a scratch copy (test tmp only)
    r = octave_eval(f"addpath({refv1.octave_str(ROOT / 'adapters' / 'octave')}); "
                    f"run_legacy_demo({refv1.octave_str(demo)}, {refv1.octave_str(tmp_path / 'leg.mat')}, 1)", tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    c = ref_compare.compare(ws(runs, "abc1_asis"), ref_compare.load(str(tmp_path / "leg.mat")))
    assert c["state_bitwise_all"] and c["iters_equal"], c["state_max_normwise"]
    assert all(v["bitwise"] for v in c["reported"].values())


def test_reporting_assembly_keep_state_and_fix_reports(runs):
    c = compare(runs, "abc1_legacy_ra", "abc1_asis")
    assert c["state_bitwise_all"] and c["iters_equal"]
    a, b = ws(runs, "abc1_legacy_ra"), ws(runs, "abc1_asis")
    assert abs(float(a["HS1_H"]) - float(b["HS1_H"]) - 0.0177) < 2e-3          # DI-11: H104 supply loss
    assert abs(np.sum(a["Q_loss_H"]) - 0.9452) < 2e-3                           # DI-09: 1.2421 -> 0.9452 MW
    assert np.sum(a["Q_loss_C"]) < 0                                            # DI-10: cooling gained
    assert abs(float(a["CCHP_P_E"]) - float(a["CCHP_E"])) < 1e-6                # DI-07
    assert np.isnan(float(a["WT1_Q_E"]))
    assert c["reported"]["WT1_Q_E"]["ref_sum"] != c["reported"]["WT1_Q_E"]["ref_sum"]   # nan, not 0 (finding 11)


def test_micro_devices_assembly(runs):
    """Non-zero GB: heat at GB1's node N84 (DI-12) and its gas in the gas solve (DI-13)."""
    a, b = ws(runs, "micro_legacy_ra"), ws(runs, "micro_asis")
    assert a["dis_power_H"][57] == pytest.approx(0.1) and a["dis_power_H"][81] == 0.0
    assert b["dis_power_H"][81] == pytest.approx(0.1)                            # legacy permutation (N108)
    bal = lambda w: np.sum(w["supply_G"]) - np.sum(w["load_G"])                  # noqa: E731
    assert abs(bal(a)) < 1e-2 and abs(bal(b) + 11.1445) < 1e-2
    m = get(runs, "micro_corrected")
    assert m["status"] == "CONVERGED" and m["case_label"].startswith("DERIVED")


# ---------------------------------------------------------------------------- (b)(c) numerical patches
def test_n04_and_n17b_fix_the_orientation_failures(runs):
    assert get(runs, "F0117_asis")["status"] == "FAILED"
    assert "HEAT_NOT_CONVERGED" in get(runs, "F0117_noN04")["fail_reasons"]      # N04, N17B, NREL off
    assert get(runs, "F0117_N04")["status"] == "CONVERGED"                        # N04 (+N17B) on, NREL off
    assert "HEAT_NOT_CONVERGED" in get(runs, "F1102_noN17B")["fail_reasons"]     # N04 alone: DI-17b lag
    assert get(runs, "F1102_N17B")["status"] == "CONVERGED"
    for jid in ("F0117_legacy", "F0117_corrected"):
        r = get(runs, jid)
        assert (r["status"], r["validity"]) == ("CONVERGED", "VALID"), jid


def test_gas_zero_flow_guard(runs):
    ok, stall = get(runs, "F0117_tight"), get(runs, "F0117_tight_noZG")
    assert ok["status"] == "CONVERGED" and ok["summary"]["Iter_G"] < 200
    assert stall["fail_reasons"] == "GAS_NOT_CONVERGED" and stall["summary"]["Iter_G"] == 3001


def test_tight_solution_agrees_with_evaluator_newton(runs, gate):
    """Known failure solved at tight tolerance = the evaluator's own decoupled Newton solve (0.278 convention)."""
    rec = gate(runs, "F0117_tight")
    h11 = {c["check"]: c["value"] for c in rec["checks"] if c["check"].startswith("H11 ") and "slack" not in c["check"]}
    assert len(h11) == 3 and max(h11.values()) < 1e-6, h11
    assert rec["status"] == "pass"


def test_nstop_temperature_test_part_a(runs, gate):
    bad, good = get(runs, "F0326_noNSTOP"), get(runs, "F0326_legacy")
    assert bad["summary"]["dT_last_H"] > 1e-2 and good["summary"]["dT_last_H"] <= 1e-4
    assert "T2-HC-TEMP-LEGACY" in failed_gates(gate(runs, "F0326_noNSTOP"))
    assert gate(runs, "F0326_legacy")["status"] == "pass"


def test_nstop_reported_state_part_b_and_nrel(runs, gate):
    assert "HEAT_NOT_CONVERGED" in get(runs, "F0329_noNREL")["fail_reasons"]     # period-2 cycle
    r = get(runs, "F0329_legacy")
    assert r["status"] == "CONVERGED" and r["summary"]["omega_min"] < 0.5 and r["flags"]["heat_m_damped_gap"] > 1e-3
    assert "T2-HC-TEMP-LEGACY" in failed_gates(gate(runs, "F0329_oldreport"))  # damped average reported
    assert gate(runs, "F0329_legacy")["status"] == "pass"
    assert gate(runs, "F0329_corrected")["status"] == "pass"
    c = compare(runs, "abc1_legacy_noNREL", "abc1_legacy")                     # NREL bitwise inactive w/o a stall
    assert c["state_bitwise_all"] and c["iters_equal"]


def test_nstop_part_b_keeps_the_fixed_point(runs):
    c = compare(runs, "abc1_legacy_tight", "abc1_legacy_tight_oldreport", 1e-9)
    assert c["state_pass"] and c["iters_equal"]
    hs1 = lambda j: float(ws(runs, j)["HS1_H"])                                  # noqa: E731
    assert abs(hs1("abc1_legacy") - hs1("abc1_legacy_tight")) < 1e-8             # default tol: at the fixed point
    assert get(runs, "abc1_legacy")["meta"]["nstop_report"] is True


def test_npf_global_power_balance(runs, gate):
    assert get(runs, "F0125_noNPF")["meta"]["pf_tol"] == 1e-8
    assert get(runs, "F0125_legacy")["meta"]["pf_tol"] == 1e-10
    assert failed_gates(gate(runs, "F0125_noNPF")) == ["T2-E-GLOBAL"]
    assert gate(runs, "F0125_legacy")["status"] == "pass"


def test_g18_guards_break_on_nonfinite_and_raise_caps(runs):
    plain, guarded = get(runs, "F0117_ra"), get(runs, "F0117_ra_G18")
    assert plain["summary"]["Iter_H"] == 100 and "NONFINITE_HEAT" in plain["fail_reasons"]   # silent cap in MAIN.m
    assert guarded["summary"]["Iter_H"] < 100 and "NONFINITE_HEAT" in guarded["fail_reasons"]
    assert guarded["meta"]["cap"]["H"] == 1000 and guarded["meta"]["cap"]["G"] == 10000
    assert plain["meta"]["cap"]["G"] == float("inf")


# ------------------------------------------------------------------------------- model_handling, corrected
def test_mh1_mhz_zero_demand_state(runs, gate):
    assert get(runs, "F0401_asis")["status"] == "FAILED"
    r = get(runs, "F0401_legacy")
    assert (r["status"], r["validity"]) == ("CONVERGED", "DISPATCH_INVALID")
    assert r["summary"]["n_pruned_nodes"] == 79 and r["flags"]["hs1_negative"] is True
    assert r["summary"]["zero_in_r"] >= 1 and r["flags"]["heat_min_rcond_Cr"] > 1e-12
    w = ws(runs, "F0401_legacy")
    pn = np.atleast_1d(w["heat_pruned_nodes"]).astype(int) - 1
    pp = np.atleast_1d(w["heat_pruned_pipes"]).astype(int) - 1
    assert np.all(np.isnan(w["Ts_H"][pn])) and np.all(w["m_pipeH"][pp] == 0)
    assert "NONFINITE_HEAT" in get(runs, "F0401_noMH1")["fail_reasons"]
    assert get(runs, "F0401_noMHZ")["flags"]["heat_min_rcond_Cr"] == 0              # singular sink-slack row
    g = gate(runs, "F0401_legacy")
    assert g["status"] == "pass" and "A-MH1" in g["adaptations"]
    c = get(runs, "F0401_corrected")
    assert (c["status"], c["validity"]) == ("CONVERGED", "DISPATCH_INVALID")
    assert gate(runs, "F0401_corrected")["status"] == "pass"


def test_corrected_profile_abc1_key_numbers(runs, gate):
    w = ws(runs, "abc1_corrected")
    assert w["Pnode_G"].min() == pytest.approx(282.675, abs=1e-3)
    assert w["Pnode_G"].max() == pytest.approx(314.585, abs=1e-3)
    assert w["Vbus_E"][106] == pytest.approx(0.98696, abs=1e-5)                  # bus 107 = N131 (MTOPO)
    assert float(w["DS_Q_E"]) == pytest.approx(19.571, abs=1e-3)
    r = get(runs, "abc1_corrected")
    assert r["meta"]["topology"] == "CFG" and r["summary"]["V_N131"] == pytest.approx(0.98696, abs=1e-5)
    g = gate(runs, "abc1_corrected")
    assert g["status"] == "pass" and "A-GAS" in g["adaptations"] and g["conventions"]["model"] == "exact"
    assert gate(runs, "abc1_legacy")["status"] == "pass"


# -------------------------------------------------------------------------- flags and input validation
def test_cold_reversed_flow_is_flagged(runs):
    r = get(runs, "cold_reversed")
    assert r["status"] == "FAILED" and "COLD_REVERSED_FLOW" in r["fail_reasons"]
    assert r["flags"]["cold_net_injection_load_nodes"] >= 1 and r["flags"]["cold_n_reversed"] >= 1


def test_invalid_device_set_point_is_an_error(runs):
    r = get(runs, "neg_dev")
    assert r["status"] == "ERROR" and "must be >= 0" in r["error"]


def test_spec_errors_and_zg_gas_reach_octave(tmp_path):
    (tmp_path / "bad.json").write_text(json.dumps({"profile": "legacy", "patchs": {"NDC": False}}), encoding="utf-8")
    (tmp_path / "zg.json").write_text(json.dumps({"profile": "legacy", "zg_gas": 0.5}), encoding="utf-8")
    q = refv1.octave_str
    code = (f"addpath({q(ENG)}); ref_v1_setup(); "
            f"try, ref_v1_cfg_from_spec({q(tmp_path / 'bad.json')}); disp('NOERROR'); catch e, disp(e.message); end; "
            f"[c, j] = ref_v1_cfg_from_spec({q(tmp_path / 'zg.json')}); printf('ZG=%g\\n', c.zg_gas); "
            f"try, ref_v1_config('legacy', 'tol', struct('X', 1)); catch e, disp(e.message); end; "
            f"try, ref_v1_config('legacy', 'data_dir', {q(tmp_path)}); catch e, disp(e.message); end")
    r = octave_eval(code, tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "unknown key(s) patchs" in r.stdout and "NOERROR" not in r.stdout
    assert "ZG=0.5" in r.stdout                                                  # review finding 4
    assert "unknown tol field(s) X" in r.stdout
    assert "IES134_DEMO_DIR" in r.stdout


def test_derived_hs2_zero_is_labelled_not_silent(tmp_path):
    """Legacy profile: HS2 = 0 triggers the DI-15 substitution -> validity DERIVED_INPUT; corrected (M1516) does not."""
    demo = tmp_path / "demo"
    shutil.copytree(LEGACY, demo)
    h = (demo / "Hdata.m").read_text(encoding="utf-8", errors="surrogateescape")
    h2, n = re.subn(r"(?m)^51\t2\t0\t10\.001\t0", "51\t2\t0\t0\t0", h)
    assert n == 1
    (demo / "Hdata.m").write_text(h2, encoding="utf-8", errors="surrogateescape")
    res = refv1.run_batch([refv1.make_job("legacy", id="leg"), refv1.make_job("corrected", id="cor"),
                           refv1.make_job("asis", id="asis")], demo=demo, timeout=600)
    leg, cor, asis = res
    assert leg["status"] == "CONVERGED" and leg["validity"] == "DERIVED_INPUT"
    assert leg["flags"]["legacy_input_substitution"] is True and leg["flags"]["hs2_substituted"] is True
    assert cor["flags"]["legacy_input_substitution"] is False and cor["validity"] != "DERIVED_INPUT"
    assert asis["flags"]["legacy_input_substitution"] is True
    assert leg["case_label"].startswith("DERIVED") and not leg["driver"]["demo"]["all_match"]


# --------------------------------------------------------------------------- batch paths and provenance
def test_census_and_text_injection_paths_are_bitwise_equal_to_the_driver(runs, tmp_path):
    """Same row through (1) the driver's exact in-memory injection, (2) ref_v1_batch.m from a .mat file and
    (3) the bash tools' text injection (scan/build_entry_cli.py + run_ref_v1): identical states."""
    import scipy.io as sio
    import ref_compare
    fx = fixture("C25_20190117T2200")
    if fx is None:
        pytest.skip("fixture rows not present")
    R = fx["rows"]
    sio.savemat(tmp_path / "inp.mat", {k: np.asarray([R[k]], float) for k in R} |
                {"ts": np.array([fx["ts"]]), "tag": "FX"})
    (tmp_path / "rows.txt").write_text("1\n", encoding="utf-8")
    out = refv1.run_census(tmp_path / "inp.mat", tmp_path / "rows.txt", "legacy", tmp_path / "c.csv",
                           ws_dir=str(tmp_path / "ws"), save_file=str(tmp_path / "rows.txt"), timeout=600)
    assert out["outcome"] == "exit" and out["returncode"] == 0
    batch_ws = next((tmp_path / "ws").rglob("ref_ws.mat"))
    c = ref_compare.compare(ref_compare.load(str(batch_ws)), ws(runs, "F0117_legacy"))
    assert c["state_bitwise_all"] and c["iters_equal"]
    lines = [l for l in (tmp_path / "c.csv").read_text(encoding="utf-8").splitlines() if not l.startswith("#")]
    hdr, vals = lines[0].split(","), lines[1].split(",")
    assert float(vals[hdr.index("HS1_H")]) == get(runs, "F0117_legacy")["summary"]["HS1_H"]
    (tmp_path / "inputs.json").write_text(json.dumps({"run_id": fx["id"], "rows": R}), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scan" / "build_entry_cli.py"), str(tmp_path / "inputs.json"),
                        str(LEGACY), str(tmp_path / "entry"), str(tmp_path / "entry_manifest.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    q = refv1.octave_str
    r = octave_eval(f"addpath({q(ENG)}); run_ref_v1({q(tmp_path / 'entry')}, {q(tmp_path / 'text.mat')}, 1, 'legacy')",
                    tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    c = ref_compare.compare(ref_compare.load(str(tmp_path / "text.mat")), ws(runs, "F0117_legacy"))
    assert c["state_bitwise_all"] and c["iters_equal"]


def test_provenance_and_crlf_insensitive_engine_hash(runs, tmp_path, capsys):
    r = get(runs, "abc1_legacy")
    assert r["case_label"] == "ref-v1/legacy demo abc1" and r["driver"]["demo"]["all_match"]
    assert os.path.realpath(r["meta"]["data_dir"]) == os.path.realpath(LEGACY)
    refv1.main(["info"])
    py_sha = json.loads(capsys.readouterr().out)["engine_sha256"]
    assert r["meta"]["engine_sha256"] == py_sha
    crlf = tmp_path / "crlf"
    crlf.mkdir()
    for p in ENG.glob("*.m"):
        (crlf / p.name).write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    q = refv1.octave_str
    out = octave_eval(f"addpath({q(crlf)}); ref_v1_setup(); "
                      f"S = ref_v1_engine(ref_v1_config('asis', 'data_dir', {q(LEGACY)})); "
                      f"printf('SHA=%s\\n', S.ref_meta.engine_sha256);", tmp_path)
    assert out.returncode == 0, out.stderr[-2000:]
    assert f"SHA={py_sha}" in out.stdout


def test_driver_timeout_restarts_behind_the_job(tmp_path):
    fx = fixture("Y25_20190329T0015")
    if fx is None:
        pytest.skip("fixture rows not present")
    jobs = [refv1.make_job({"profile": "legacy", "patch": {"NREL": False}, "cap": {"H": 10 ** 7}}, id="cycle",
                           rows=fx["rows"]),
            refv1.make_job("legacy", id="after")]
    res = refv1.run_batch(jobs, timeout=3.0, startup_timeout=5.0, workdir=tmp_path / "w")
    assert [r["status"] for r in res] == ["TIMEOUT", "CONVERGED"]
    assert res[1]["driver"]["attempts"] == 2
    assert sorted(p.name for p in LEGACY.iterdir()) == sorted(set(refv1.DEMO_FILES) | {"MAIN.m"})   # no core dump


def test_ndc_cold_tree_is_exact_after_one_solve(runs):
    """NDC: without the 50 % averaging the radial cold network converges in 3 iterations (MAIN.m: 18); the hydraulic
    step is exact for given loads, only the load-temperature coupling iterates, so the flows sit well inside the
    0.01 t/h tolerance of the tight-tolerance solve (observed 1.4e-5 t/h)."""
    assert get(runs, "abc1_asis")["summary"]["Iter_C"] == 18
    assert get(runs, "abc1_legacy")["summary"]["Iter_C"] == 3
    a, t = ws(runs, "abc1_legacy"), ws(runs, "abc1_legacy_tight")
    assert np.max(np.abs(a["m_pipeC"] - t["m_pipeC"])) < 1e-3
