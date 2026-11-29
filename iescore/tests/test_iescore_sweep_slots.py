"""Sweep (multiprocessing, npz path, explicit fallback columns), host-wide job slots, result hygiene.

The npz used here is built at test time from the four embedded Demo rows plus two derived rows (a
summer-like row with one loaded heat node -> MH1 and HS1 < 0, and a static-WT row); no year-long data are
needed or distributed.
"""
import csv
import json

import numpy as np
import pytest
from iescore_testkit import needs_legacy

from iescore.slots import SlotPool
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)


@pytest.fixture
def tiny_npz(raw, tmp_path):
    from iescore import ies134
    rows = [ies134.abc_inputs(raw, k) for k in (1, 2, 3, 4)]
    summer = ies134.abc_inputs(raw, 1)
    summer["H"] = np.zeros_like(summer["H"])
    summer["H"][6] = 0.3
    rows.append(summer)
    rows.append(ies134.abc_inputs(raw, 2, wt_source="static"))
    ts = np.array([f"2099-01-01 00:{15 * i:02d}" for i in range(len(rows))])
    D = {"ts": ts}
    for k in ("P", "H", "G", "C"):
        D[k] = np.array([r[k] for r in rows])
    for v in ("25", "26"):
        D["WT" + v] = np.array([r["WT"] for r in rows])
        D["PV" + v] = np.array([r["PV"] for r in rows])
    p = tmp_path / "tiny_inputs.npz"
    np.savez(p, **D)
    return p


@needs_legacy
@pytest.mark.parametrize("workers", [1, 2])
def test_sweep_records_fallback_identity_and_mh1(tiny_npz, tmp_path, workers):
    from iescore.sweep import run_sweep
    out = tmp_path / f"w{workers}"
    s = run_sweep(tiny_npz, out, profile="legacy", workers=workers, chunksize=1)
    assert s["n"] == 6 and s["n_converged"] == 6 and s["workers"] == workers
    cen = s["thermal_fallback_census"]
    assert cen["heat"]["n_recorded"] == 6 and cen["heat"]["by_level"] == {"0": 6} and cen["heat"]["n_used"] == 0
    assert s["n_MH1_pruned"] == 1 and s["n_dispatch_invalid_HS1_lt_0"] == 1 and s["n_identity_not_derived"] == 0
    with open(out / "records.csv", newline="", encoding="utf-8") as fh:
        recs = list(csv.DictReader(fh))
    for col in ("h_fallback_level", "h_fallback_used", "h_first_converged", "h_outer_first", "h_outer_total",
                "c_fallback_level", "identity"):
        assert col in recs[0]
    assert all(r["identity"].startswith("derived/legacy-inject/2099-01-01T00:") for r in recs)
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["thermal_fallback_enabled"] is True


@needs_legacy
def test_sweep_without_fallback_and_with_slots(tiny_npz, tmp_path, monkeypatch):
    from iescore.sweep import run_sweep
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path / "slots"))
    monkeypatch.setenv("AI4R_MAX_JOBS", "2")
    s = run_sweep(tiny_npz, tmp_path / "s", profile="corrected", rows=range(0, 3), workers=4, use_slots=True,
                  thermal_fallback=False, chunksize=1)
    assert s["workers"] == 2 and sorted(s["slots"]) == [1, 2] and s["thermal_fallback_enabled"] is False
    assert s["n_converged"] == 3
    assert s["thermal_fallback_census"]["heat"]["n_recorded"] == 3
    with SlotPool(4, directory=tmp_path / "slots", n_slots=2) as pool:      # released again after the sweep
        assert pool.n == 2


def test_slot_pool_is_exclusive_and_released(tmp_path):
    a = SlotPool(3, directory=tmp_path, n_slots=4).acquire()
    try:
        assert a.n == 3 and a.indices == [1, 2, 3]
        b = SlotPool(3, directory=tmp_path, n_slots=4).acquire()
        assert b.indices == [4]
        with pytest.raises(TimeoutError):
            SlotPool(1, directory=tmp_path, n_slots=4, wait_s=0.0).acquire()
        b.release()
    finally:
        a.release()
    with SlotPool(4, directory=tmp_path, n_slots=4) as c:
        assert c.n == 4


def test_slot_defaults(monkeypatch, tmp_path):
    from iescore import slots
    monkeypatch.delenv("AI4R_SLOT_DIR", raising=False)
    monkeypatch.setenv("AI4R_MAX_JOBS", "7")
    assert slots.max_jobs() == 7 and slots.slot_dir().name.startswith("ai4r_slots_")
    monkeypatch.setenv("AI4R_MAX_JOBS", "many")                   # non-numeric: 12, as jobrun.sh
    assert slots.max_jobs() == 12
    monkeypatch.delenv("AI4R_MAX_JOBS")
    # the rule of research/templates/jobrun.sh, capped at 24 (second review: 64 CPUs gave 48 before)
    for cpus, n in ((64, 24), (128, 24), (32, 24), (31, 12), (16, 12), (15, 11), (8, 6), (1, 1)):
        monkeypatch.setattr(slots, "online_cpus", lambda c=cpus: c)
        assert slots.max_jobs() == n, cpus
    assert slots.host_slots(64) == 24 and slots.online_cpus.__name__ == "<lambda>"


@needs_legacy
def test_summary_has_no_host_unless_asked(raw):
    from iescore import ies134
    from iescore.results import summary
    from iescore.system import solve_system
    res = solve_system(ies134.build_case(raw=raw, abc=1), "legacy")
    assert "host" not in summary(res)["environment"] and "host" in summary(res, record_host=True)["environment"]
    assert "base_fingerprint" not in summary(res)["case"]


def test_npz_inputs_closes_the_file(raw, tiny_npz):
    import os
    from iescore import ies134
    inp = ies134.npz_inputs(raw, tiny_npz, "2099-01-01T00:15")
    assert inp["_meta"]["point"] == "2099-01-01T00:15" and inp["_meta"]["family"] == "derived/legacy-inject"
    from iescore.identity import case_identity
    assert case_identity(ies134.build_case(inp, raw=raw))["identity"] == \
        f"derived/legacy-inject/2099-01-01T00:15/v2025/qs@{ies134.rows_sha(inp)}"
    os.replace(tiny_npz, tiny_npz.with_suffix(".moved.npz"))      # fails on Windows if the handle were still open
