"""The host-wide slot convention is one rule in every implementation (release track, final review).

- AI4R_MAX_JOBS: unset or empty -> the host default of research/templates/jobrun.sh; a positive decimal integer
  (ASCII digits only) -> that number; anything else -> 12. ies134.refv1.parse_max_jobs, scan/ref_slot.sh
  ai4r_host_slots follow it on every input; research/templates/jobrun.sh and iescore.slots.max_jobs agree on the
  common inputs (their remaining differences, non-ASCII digits in jobrun.sh's locale-dependent [0-9] and 0/blanks/
  non-ASCII digits in iescore.slots, are listed in DIFFERENT_ELSEWHERE and reported for their owners).
- Nesting: a process inside a slot is recognised by an AI4R_SLOT_HELD token or by an inherited lock descriptor on
  slot_<n> (jobrun.sh keeps its slot's flock on fd 9 and exports no token), so a nested driver neither takes a second
  slot nor runs without one.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "iescore"))
from ies134 import refv1  # noqa: E402

REF_SLOT = REPO / "scan" / "ref_slot.sh"
JOBRUN = REPO / "research" / "templates" / "jobrun.sh"
# value -> expected N (None: the host default)
TABLE = {None: None, "": None, "4": 4, "1": 1, "007": 7, "12": 12, "0": 12, "00": 12, "-3": 12, "+3": 12,
         " 4": 12, "4 ": 12, "abc": 12, "4x": 12, "1e3": 12, "٣": 12, "²": 12}
# inputs where another track's implementation still differs (reported; see the release report)
DIFFERENT_ELSEWHERE = {"iescore": {"0", "00", " 4", "4 ", "٣", "²"}, "jobrun": {"٣", "²"}}
HAVE_LINUX = os.name == "posix" and all(shutil.which(t) for t in ("bash", "flock", "setsid", "timeout")) \
    and os.path.isdir("/proc/self/fd")


def _host_default():
    return refv1.host_slots(refv1.online_cpus())


def _expected(v):
    e = TABLE[v]
    return _host_default() if e is None else e


@pytest.mark.parametrize("value", list(TABLE), ids=lambda v: repr(v))
def test_refv1_max_jobs_rule(value, monkeypatch):
    assert refv1.parse_max_jobs(value) == _expected(value)
    if value is None:
        monkeypatch.delenv("AI4R_MAX_JOBS", raising=False)
    else:
        monkeypatch.setenv("AI4R_MAX_JOBS", value)
    assert refv1.max_jobs() == _expected(value)


@pytest.mark.parametrize("value", [v for v in TABLE if v not in DIFFERENT_ELSEWHERE["iescore"]],
                         ids=lambda v: repr(v))
def test_iescore_slots_agree_on_the_common_inputs(value, monkeypatch):
    from iescore import slots
    if value is None:
        monkeypatch.delenv("AI4R_MAX_JOBS", raising=False)
    else:
        monkeypatch.setenv("AI4R_MAX_JOBS", value)
    assert slots.max_jobs() == _expected(value)
    assert slots.host_slots(37) == refv1.host_slots(37) == 24 and slots.host_slots(5) == refv1.host_slots(5) == 3


@pytest.mark.skipif(not HAVE_LINUX, reason="needs bash, flock, setsid, timeout and /proc (Linux servers)")
def test_bash_helper_and_jobrun_follow_the_same_rule(tmp_path):
    vals = [v for v in TABLE if v is not None]
    env = {k: v for k, v in os.environ.items() if k not in ("AI4R_MAX_JOBS", "AI4R_SLOT_HELD", "AI4R_SLOT_LEVEL")}
    for v in vals:
        r = subprocess.run(["bash", "-c", f"source '{REF_SLOT}'; ai4r_host_slots"], env=dict(env, AI4R_MAX_JOBS=v),
                           capture_output=True, text=True, timeout=30)
        assert r.stdout.strip() == str(_expected(v)), (repr(v), r.stdout, r.stderr)
    r = subprocess.run(["bash", "-c", f"source '{REF_SLOT}'; ai4r_host_slots"], env=env, capture_output=True,
                       text=True, timeout=30)
    assert r.stdout.strip() == str(_host_default())
    if not JOBRUN.exists():
        return
    for v in [x for x in vals if x not in DIFFERENT_ELSEWHERE["jobrun"]] + [None]:
        e = dict(env, AI4R_SLOT_DIR=str(tmp_path / "slots"), AI4R_TMP_ROOT=str(tmp_path))
        if v is not None:
            e["AI4R_MAX_JOBS"] = v
        r = subprocess.run(["bash", str(JOBRUN), "--wait", "5", "--timeout", "30", "--", "true"], env=e,
                           capture_output=True, text=True, timeout=60)
        m = re.search(r"slot 1/([0-9]+) ", r.stderr)
        assert r.returncode == 0 and m and int(m.group(1)) == _expected(v), (repr(v), r.stderr)


def _hold(path: Path, inheritable: bool):
    """Open and flock path like a parent job; returns the descriptor."""
    import fcntl
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.set_inheritable(fd, inheritable)
    return fd


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptors and flock")
def test_an_inherited_slot_descriptor_counts_as_the_token(tmp_path, monkeypatch):
    """jobrun.sh holds slot 2 on fd 9 and exports no token: the driver of its job rides on slot 2 (one claimant),
    a second driver takes a pool slot, a Python-opened (non-inheritable) slot of a sibling is never taken for the
    parent's, and an inherited descriptor wins over a stale AI4R_SLOT_HELD naming another slot."""
    d = tmp_path / "slots"
    d.mkdir()
    monkeypatch.setenv("AI4R_SLOT_DIR", str(d))
    monkeypatch.setenv("AI4R_MAX_JOBS", "3")
    monkeypatch.delenv("AI4R_SLOT_HELD", raising=False)
    monkeypatch.delenv("AI4R_SLOT_LEVEL", raising=False)
    sibling = refv1.Slot(True)
    assert sibling.acquire(block=False) == 1                   # opened by Python: non-inheritable, not a token
    assert refv1.inherited_slot(d) is None and refv1.Slot.token_for(d) is None
    fd = _hold(d / "slot_2", inheritable=True)                 # what a job of jobrun.sh inherits
    try:
        assert refv1.inherited_slot(d) == 2 and refv1.Slot.token_for(d) == (2, 1)
        rider = refv1.Slot(True)
        assert rider.acquire(block=False) == 2 and rider.inherited and rider.env() == {
            "AI4R_SLOT_HELD": "2", "AI4R_SLOT_LEVEL": "2"}
        second = refv1.Slot(True)                              # a parallel driver of the same job: its own slot
        assert second.acquire(block=False) == 3 and not second.inherited
        with pytest.raises(TimeoutError):                      # the pool of 3 is full: no bypass
            refv1.Slot(True).acquire(block=False)
        second.release()
        rider.release()
        monkeypatch.setenv("AI4R_SLOT_HELD", "3")              # stale token from the login shell
        assert refv1.Slot.token_for(d) == (2, 1)
        monkeypatch.setenv("AI4R_SLOT_HELD", "2")
        monkeypatch.setenv("AI4R_SLOT_LEVEL", "4")             # the same slot: the token's level counts
        assert refv1.Slot.token_for(d) == (2, 4)
    finally:
        os.close(fd)
        sibling.release()
    fd = _hold(d / "slot_2", inheritable=False)
    try:
        assert refv1.inherited_slot(d) is None
    finally:
        os.close(fd)


@pytest.mark.skipif(not HAVE_LINUX, reason="needs bash, flock, setsid, timeout and /proc (Linux servers)")
def test_jobs_of_jobrun_neither_double_book_nor_bypass(tmp_path):
    """The real research/templates/jobrun.sh: its job's bash rider (scan/ref_slot.sh) and refv1 driver ride on the
    job's slot; a stale exported token does not make them take another slot."""
    if not JOBRUN.exists():
        pytest.skip("research/templates/jobrun.sh not in this tree")
    env = {k: v for k, v in os.environ.items() if k not in ("AI4R_SLOT_HELD", "AI4R_SLOT_LEVEL")}
    env.update(AI4R_SLOT_DIR=str(tmp_path / "slots"), AI4R_MAX_JOBS="3", AI4R_TMP_ROOT=str(tmp_path),
               PYTHONPATH=str(REPO), PYTHONDONTWRITEBYTECODE="1")
    py = (f"import os; from ies134 import refv1; a = refv1.Slot(True); b = refv1.Slot(True); ia = a.acquire(False); "
          f"ib = b.acquire(False); print(f'py={{ia}}/{{int(a.inherited)}}/{{a.level}} py2={{ib}}')")
    job = (f"source '{REF_SLOT}'; ai4r_slot_acquire 0.2; echo bash=$AI4R_SLOT_HELD/$AI4R_SLOT_LEVEL; "
           f"'{sys.executable}' -c \"{py}\"")
    for extra in ({}, {"AI4R_SLOT_HELD": "3"}):
        r = subprocess.run(["bash", str(JOBRUN), "--wait", "5", "--timeout", "60", "--", "bash", "-c", job],
                           env=dict(env, **extra), capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        assert "slot 1/3" in r.stderr
        # jobrun holds slot 1; the bash rider rides at level 1 and hands level 2 to the refv1 driver, whose second
        # Slot takes slot 2 (slot 3 stays free even with the stale token 3)
        assert r.stdout.split() == ["bash=1/2", "py=1/1/2", "py2=2"], (extra, r.stdout, r.stderr)
