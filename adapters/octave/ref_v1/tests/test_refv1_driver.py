"""ies134.refv1 driver tests without Octave: data resolution, spec validation, exact transport, labels, job slots,
process control (timeout, crash, restart) with a stand-in Octave, and the CLI."""
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import time

import pytest

from refv1_testutil import LEGACY

from ies134 import refv1


def fake_demo(tmp_path):
    d = tmp_path / "demo"
    d.mkdir()
    for f in refv1.ENGINE_READS:
        (d / f).write_text("% stand-in\n", encoding="utf-8")
    return d


# ------------------------------------------------------------------------------------------- Demo data
def test_demo_dir_default_override_and_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("IES134_DEMO_DIR", raising=False)
    if LEGACY.is_dir():
        assert refv1.demo_dir() == LEGACY.resolve()
    d = fake_demo(tmp_path)
    monkeypatch.setenv("IES134_DEMO_DIR", str(d))
    assert refv1.demo_dir() == d.resolve()
    monkeypatch.setenv("IES134_DEMO_DIR", str(tmp_path / "nope"))
    with pytest.raises(refv1.DemoDataMissing, match="IES134_DEMO_DIR"):       # no silent fall-through
        refv1.demo_dir()
    (d / "Hdata.m").unlink()
    with pytest.raises(refv1.DemoDataMissing, match="Hdata.m"):
        refv1.demo_dir(d)


def test_check_demo_hashes(tmp_path):
    if LEGACY.is_dir():
        rec = refv1.check_demo(LEGACY)
        assert rec["all_match"] and not rec["mismatch"], rec
    rec = refv1.check_demo(fake_demo(tmp_path))
    assert not rec["all_match"] and set(rec["mismatch"]) == set(refv1.ENGINE_READS)


# ------------------------------------------------------------------------------------------------ specs
def test_load_spec_forms_and_validation(tmp_path):
    assert refv1.load_spec("corrected") == {"profile": "corrected"}
    assert refv1.load_spec('{"profile": "legacy", "tight": true}')["tight"] is True
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"profile": "legacy", "patch": {"NDC": False}, "note": "x"}), encoding="utf-8")
    assert refv1.load_spec(str(p))["patch"] == {"NDC": False}
    bad = [{"profile": "legacy", "patchs": {}}, {"profile": "nope"}, {"profile": "legacy", "patch": {"XX": True}},
           {"profile": "legacy", "tol": {"Z": 1}}, {"profile": "legacy", "classes": ["model2"]},
           {"profile": "legacy", "q_rule": "q2"}, {"profile": "legacy", "rows": {"H": [1.0] * 51}},
           {"profile": "legacy", "rows": {"H": [float("nan")] * 52}}, {"profile": "legacy", "dev": {"EB": [[1, 2, 3]]}},
           {"profile": "legacy", "dev": {"XX": [1]}}]
    for b in bad:
        with pytest.raises(refv1.RefV1Error):
            refv1.load_spec(b)
    refv1.check_dev({"TS": [0.1, -0.05], "EB": [[0.1, 0.1], [0, 0]]})


def test_f64le_is_exact_and_column_major():
    vals = [0.1, 11.144544745347151, 1e-300, -2.5, 2.2250738585072014e-308]
    enc = refv1.f64le(vals)
    assert enc["size"] == [1, 5]
    assert list(struct.unpack("<5d", bytes.fromhex(enc["f64le"]))) == vals
    m = refv1.f64le([[1.0, 2.0], [3.0, 4.0]])
    assert m["size"] == [2, 2] and struct.unpack("<4d", bytes.fromhex(m["f64le"])) == (1.0, 3.0, 2.0, 4.0)
    assert refv1.f64le(0.5)["size"] == [1, 1]


def test_octave_job_encoding(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps({"profile": "corrected", "tight": True}), encoding="utf-8")
    j = refv1._octave_job(refv1.make_job(str(p), id="a"))
    assert j["spec"] == str(p.resolve())                          # file specs are parsed by Octave, as by bash tools
    j = refv1._octave_job(refv1.make_job({"profile": "legacy", "zg": 1e-3, "tol": {"H": 1e-9}, "note": "n"},
                                          id="b", rows={"C": [1.0, 2.0, 3.0, 4.0]}, dev={"TS": [0.05, 0.0]}))
    assert "note" not in j["spec"] and set(j["spec"]["zg"]) == {"f64le", "size"}
    assert set(j["spec"]["tol"]["H"]) == {"f64le", "size"}
    assert j["rows"]["C"]["size"] == [1, 4] and j["dev"]["TS"]["size"] == [1, 2]


def test_case_labels():
    assert refv1.case_label({"profile": "legacy"}, 1)["case_label"] == "ref-v1/legacy demo abc1"
    lab = refv1.case_label({"profile": "corrected"}, 1, rows={"H": [0.0] * 52})
    assert lab["case_label"].startswith("DERIVED ref-v1/corrected") and lab["derived"]
    lab = refv1.case_label({"profile": "legacy", "tight": True, "nstop_report": False}, 2)
    assert any("numerical" in r for r in lab["derived"]) and any("NSTOP" in r for r in lab["derived"])
    assert "Demo data differ" in " ".join(refv1.case_label({"profile": "asis"}, 1, demo_ok=False)["derived"])


def test_octave_str_quotes_and_slashes():
    assert refv1.octave_str("a'b") == "'a''b'"
    assert refv1.octave_str("C:\\x\\y") == "'C:/x/y'"


# ------------------------------------------------------------------------------------------------ slots
def test_slots_shared_convention(tmp_path, monkeypatch):
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path / "slots"))
    monkeypatch.setenv("AI4R_MAX_JOBS", "2")
    monkeypatch.delenv("AI4R_SLOT_HELD", raising=False)
    assert refv1.slot_dir() == tmp_path / "slots" and refv1.max_jobs() == 2
    a, b, c = refv1.Slot(True), refv1.Slot(True), refv1.Slot(True)
    assert a.acquire() == 1 and b.acquire() == 2
    with pytest.raises(TimeoutError):
        c.acquire(block=False)
    if os.name == "posix" and shutil.which("flock"):          # bash tools use flock(1) on the same files
        r = subprocess.run(["flock", "-n", str(tmp_path / "slots" / "slot_1"), "true"])
        assert r.returncode != 0
    a.release()
    assert c.acquire(block=False) == 1 and c.env() == {"AI4R_SLOT_HELD": "1", "AI4R_SLOT_LEVEL": "1"}
    b.release()
    c.release()
    monkeypatch.delenv("AI4R_MAX_JOBS")
    assert refv1.max_jobs() == refv1.host_slots(refv1.online_cpus())   # the jobrun.sh rule, as iescore.slots
    assert [refv1.host_slots(n) for n in (128, 64, 32, 31, 16, 15, 8, 1)] == [24, 24, 24, 12, 12, 11, 6, 1]
    monkeypatch.setenv("AI4R_MAX_JOBS", "many")
    assert refv1.max_jobs() == 12


def test_inherited_slot_token_is_claimed_once(tmp_path, monkeypatch):
    """AI4R_SLOT_HELD=<n> lets ONE nested driver reuse the parent's slot n; concurrent drivers or census threads
    under the same token take slots of their own (review: parallel launches bypassed the limit); a stale token
    (slot n not held) makes the first claimant hold slot n itself."""
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path / "slots"))
    monkeypatch.setenv("AI4R_MAX_JOBS", "2")
    parent = refv1.Slot(True)
    assert parent.acquire() == 1
    monkeypatch.setenv("AI4R_SLOT_HELD", "1")
    a, b, c = refv1.Slot(True), refv1.Slot(True), refv1.Slot(True)
    assert a.acquire() == 1 and a.inherited                      # rides on the parent's slot
    assert b.acquire(block=False) == 2 and not b.inherited       # a second launch under the same token
    with pytest.raises(TimeoutError):                            # pool of 2 is full: no bypass
        c.acquire(block=False)
    a.release()
    assert c.acquire(block=False) == 1 and c.inherited           # the token is free again
    for s in (b, c, parent):
        s.release()
    monkeypatch.setenv("AI4R_SLOT_HELD", "2")                    # stale: nobody holds slot 2
    d, e = refv1.Slot(True), refv1.Slot(True)
    assert d.acquire() == 2 and not d.inherited
    assert e.acquire(block=False) == 1                           # not a second job on slot 2
    with pytest.raises(TimeoutError):
        refv1.Slot(True).acquire(block=False)
    d.release()
    e.release()
    monkeypatch.setenv("AI4R_SLOT_HELD", "x")                    # malformed token: ignored
    f = refv1.Slot(True)
    assert f.acquire() == 1 and not f.inherited
    f.release()


def test_slot_token_outside_the_pool_and_claim_handed_down_one_level(tmp_path, monkeypatch):
    """Review (round 2): a stale AI4R_SLOT_HELD=n with n > N made the claimant lock slot_n, one slot beyond the pool;
    and a claimant (e.g. the bash rider of scan/ref_slot.sh) kept slot_n.nested, so the refv1 driver it started could
    not claim the token and took a second slot. Now: a stale out-of-pool token is dropped, a genuine one rides; and
    every claimant hands level k+1 to its children, so exactly one descendant per level rides on the slot."""
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path / "slots"))
    monkeypatch.setenv("AI4R_MAX_JOBS", "2")
    monkeypatch.delenv("AI4R_SLOT_LEVEL", raising=False)
    monkeypatch.setenv("AI4R_SLOT_HELD", "5")                    # stale and outside 1..2
    a = refv1.Slot(True)
    assert a.acquire() == 1 and not a.inherited and a.env() == {"AI4R_SLOT_HELD": "1", "AI4R_SLOT_LEVEL": "1"}
    b = refv1.Slot(True)
    assert b.acquire(block=False) == 2
    with pytest.raises(TimeoutError):                            # still a pool of 2: slot_5 was never kept
        refv1.Slot(True).acquire(block=False)
    a.release()
    b.release()
    big = refv1.Slot(True)                                       # a parent with a larger pool holds slot 5
    monkeypatch.setenv("AI4R_MAX_JOBS", "8")
    monkeypatch.delenv("AI4R_SLOT_HELD")
    held = [refv1.Slot(True) for _ in range(5)]
    assert [h.acquire() for h in held] == [1, 2, 3, 4, 5]
    for h in held[:4]:
        h.release()
    monkeypatch.setenv("AI4R_MAX_JOBS", "2")
    monkeypatch.setenv("AI4R_SLOT_HELD", "5")
    assert big.acquire() == 5 and big.inherited                  # genuine: rides, adds no reservation
    big.release()
    held[4].release()
    # the claim is handed down: holder (level 0) -> rider at level 1 -> its child at level 2
    monkeypatch.delenv("AI4R_SLOT_HELD")
    holder = refv1.Slot(True)
    assert holder.acquire() == 1
    for k, v in holder.env().items():
        monkeypatch.setenv(k, v)
    rider = refv1.Slot(True)
    assert rider.acquire() == 1 and rider.inherited and rider.env()["AI4R_SLOT_LEVEL"] == "2"
    sibling = refv1.Slot(True)                                   # a second child of the holder: own slot
    assert sibling.acquire(block=False) == 2 and not sibling.inherited
    for k, v in rider.env().items():                             # the rider's own child (one refv1 driver)
        monkeypatch.setenv(k, v)
    child, second = refv1.Slot(True), refv1.Slot(True)
    assert child.acquire() == 1 and child.inherited and child.level == 2
    with pytest.raises(TimeoutError):                            # a second child of the rider: no free slot
        second.acquire(block=False)
    assert (tmp_path / "slots" / "slot_1.nested2").exists()
    for s_ in (child, sibling, rider, holder):
        s_.release()
    # a stale token claimed at level 2 inside the pool: the claimant holds the slot and hands level 3 down
    monkeypatch.setenv("AI4R_SLOT_HELD", "2")
    monkeypatch.setenv("AI4R_SLOT_LEVEL", "2")
    st = refv1.Slot(True)
    assert st.acquire() == 2 and not st.inherited and st.env() == {"AI4R_SLOT_HELD": "2", "AI4R_SLOT_LEVEL": "3"}
    st.release()


def test_kill_tree_stops_a_process_group():
    proc = refv1._popen([sys.executable, "-c", "import time; time.sleep(60)"], None, dict(os.environ),
                        subprocess.DEVNULL, subprocess.DEVNULL)
    t0 = time.monotonic()
    refv1.kill_tree(proc)
    assert proc.poll() is not None and time.monotonic() - t0 < 15


# ------------------------------------------------------------------------ process control (stand-in Octave)
FAKE_OCTAVE = r'''#!{python}
"""Stand-in for Octave: runs ref_v1_jobs('<jobs.json>', '<progress.jsonl>') by writing result lines."""
import json, re, sys, time
code = sys.argv[-1]
jobs_json, progress = re.search(r"ref_v1_jobs\('([^']*)', '([^']*)'\)", code).groups()
J = json.load(open(jobs_json))
with open(progress, "a") as fh:
    for k in range(J["skip"], len(J["jobs"])):
        jid = J["jobs"][k]["id"]
        if "hang" in jid:
            time.sleep(120)
        if "crash" in jid:
            sys.exit(3)
        if "cut" in jid or "whole" in jid:    # killed in the middle of a line / just before its newline
            line = json.dumps({{"id": jid, "index": k + 1, "ok": True, "status": "CONVERGED", "validity": "VALID",
                               "fail_reasons": "", "summary": {{}}, "wall_s": 0.01}})
            fh.write(line[:25] if "cut" in jid else line)
            fh.flush()
            time.sleep(120)
        fh.write(json.dumps({{"id": jid, "index": k + 1, "ok": True, "status": "CONVERGED", "validity": "VALID",
                             "fail_reasons": "", "summary": {{"Iter_H": 17}}, "wall_s": 0.01}}) + "\n")
        fh.flush()
'''


@pytest.mark.skipif(os.name != "posix", reason="the stand-in Octave is a POSIX script")
def test_run_batch_timeout_crash_and_restart(tmp_path, monkeypatch):
    exe = tmp_path / "octave"
    exe.write_text(FAKE_OCTAVE.format(python=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    mp = tmp_path / "mp"
    (mp / "lib").mkdir(parents=True)
    (mp / "lib" / "runpf.m").write_text("% stand-in\n", encoding="utf-8")
    monkeypatch.setenv("AI4R_SLOT_DIR", str(tmp_path / "slots"))
    jobs = [refv1.make_job("legacy", id=i) for i in ("a", "hang1", "b", "crash1", "c")]
    t0 = time.monotonic()
    res = refv1.run_batch(jobs, demo=fake_demo(tmp_path), octave=str(exe), matpower_root=mp, timeout=2.0,
                          startup_timeout=2.0, workdir=tmp_path / "work", slot=True)
    assert time.monotonic() - t0 < 30
    assert [r["status"] for r in res] == ["CONVERGED", "TIMEOUT", "CONVERGED", "CRASH", "CONVERGED"]
    assert [r["id"] for r in res] == ["a", "hang1", "b", "crash1", "c"]
    assert res[0]["driver"]["attempts"] == 3 and res[0]["driver"]["slot"] == 1
    assert res[0]["case_label"] == "DERIVED ref-v1/legacy demo abc1"       # stand-in Demo files: hashes differ
    assert any("Demo data differ" in r for r in res[0]["derived"])
    att = json.loads((tmp_path / "work" / "attempts.json").read_text(encoding="utf-8"))
    assert [a["outcome"] for a in att] == ["timeout", "exit", "exit"]


@pytest.mark.skipif(os.name != "posix", reason="the stand-in Octave is a POSIX script")
def test_run_batch_line_cut_by_a_kill_is_terminated(tmp_path, monkeypatch):
    """Review: after a kill the progress file could end mid-line, and the driver's TIMEOUT record was glued to it
    (one unreadable line). The cut line is now newline-terminated (a complete record there is kept)."""
    exe = tmp_path / "octave"
    exe.write_text(FAKE_OCTAVE.format(python=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    mp = tmp_path / "mp"
    (mp / "lib").mkdir(parents=True)
    (mp / "lib" / "runpf.m").write_text("% stand-in\n", encoding="utf-8")
    jobs = [refv1.make_job("legacy", id=i) for i in ("a", "cut1", "b", "whole1", "c")]
    res = refv1.run_batch(jobs, demo=fake_demo(tmp_path), octave=str(exe), matpower_root=mp, timeout=1.5,
                          startup_timeout=2.0, workdir=tmp_path / "work", slot=False)
    assert [r["status"] for r in res] == ["CONVERGED", "TIMEOUT", "CONVERGED", "CONVERGED", "CONVERGED"]
    raw = (tmp_path / "work" / "progress.jsonl").read_bytes()
    assert raw.endswith(b"\n")
    lines = raw.decode("utf-8").splitlines()
    good = [json.loads(ln) for ln in lines if ln.startswith("{") and ln.endswith("}")]
    assert [g["id"] for g in good] == ["a", "cut1", "b", "whole1", "c"]     # cut1 = the driver's TIMEOUT record
    assert sum(1 for ln in lines if not ln.endswith("}")) == 1             # the torso of the cut line, on its own
    att = json.loads((tmp_path / "work" / "attempts.json").read_text(encoding="utf-8"))
    assert [a["progress_tail"] for a in att] == ["partial", "record", None]


def test_append_line_terminates_a_cut_last_line(tmp_path):
    p = tmp_path / "x.log"
    p.write_bytes(b"octave output without newline")
    assert refv1._append_line(p, "EXIT=124 outcome=timeout") == len("EXIT=124 outcome=timeout") + 2
    assert p.read_bytes().splitlines()[-1] == b"EXIT=124 outcome=timeout"
    assert refv1._append_line(p, None) == 0 and refv1._append_line(tmp_path / "new.log", "EXIT=0 ok") == 10
    assert refv1._log_has_exit0(tmp_path / "new.log") and not refv1._log_has_exit0(p)
    q = tmp_path / "glued.log"
    q.write_text("xEXIT=0 glued\n", encoding="utf-8")
    assert not refv1._log_has_exit0(q)                         # only an EXIT line at a line start counts


@pytest.mark.skipif(os.name != "posix", reason="the stand-in Octave is a POSIX script")
def test_run_batch_reports_setup_failure(tmp_path):
    exe = tmp_path / "octave"
    exe.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write('error: MATPOWER missing\\n')\nsys.exit(1)\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    mp = tmp_path / "mp"
    (mp / "lib").mkdir(parents=True)
    (mp / "lib" / "runpf.m").write_text("%\n", encoding="utf-8")
    with pytest.raises(refv1.RefV1Error, match="MATPOWER missing"):
        refv1.run_batch([refv1.make_job("asis", id="x")], demo=fake_demo(tmp_path), octave=str(exe),
                        matpower_root=mp, slot=False)


# --------------------------------------------------------------------------------------------------- CLI
def test_cli_patches_and_info(capsys, monkeypatch):
    assert refv1.main(["patches", "--json"]) == 0
    T = json.loads(capsys.readouterr().out)
    assert len(T) == 25 and {"id", "class", "summary"} <= set(T[0])
    monkeypatch.setenv("IES134_OCTAVE", "no-such-octave-binary")
    assert refv1.main(["info"]) == 0
    rec = json.loads(capsys.readouterr().out)
    assert rec["octave"].startswith("NOT FOUND") and rec["n_patches"] == 25
    assert len(rec["engine_sha256"]) == 64
    assert refv1.main(["run", "--profile", "legacy"]) == 2              # a message, not a traceback
    assert "not found" in capsys.readouterr().err                       # Octave (or, without legacy/, Demo data)
    with pytest.raises(SystemExit) as e:
        refv1.main(["--help"])
    assert e.value.code == 0
