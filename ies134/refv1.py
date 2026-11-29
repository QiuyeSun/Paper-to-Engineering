"""ies134.refv1: cross-platform driver for the ref-v1 Octave reference engine (adapters/octave/ref_v1).

    python -m ies134.refv1 info                                        # Octave, MATPOWER, Demo data, patches
    python -m ies134.refv1 run --profile corrected --abc 1 --out ws.mat --json summary.json
    python -m ies134.refv1 run --config cfg.json --rows rows.json --out ws.mat
    python -m ies134.refv1 batch jobs.json --out results.jsonl         # many runs in one Octave process
    python -m ies134.refv1 census inputs.mat --config legacy --out-dir DIR [--rows-file F] [--parallel 4]
    python -m ies134.refv1 patches [--json]

Library: run_ref(...), run_batch(jobs, ...), run_census(...), census_parallel(...), patch_table(), demo_dir(),
check_demo(), Slot.

Portability (Linux, macOS, Windows): the driver needs only Python's standard library, GNU Octave >= 7 and
MATPOWER (pip package ``matpower`` or $MATPOWER_ROOT). Timeouts are enforced here (subprocess + polling, the
whole Octave process tree is killed); there is no bash, flock or coreutils ``timeout`` dependency. A batch
runs in one Octave process (about 0.3 s per run after start-up); after a job times out or crashes Octave, the
process is restarted behind that job.

Job slots: on POSIX hosts each Octave process holds one host-wide slot of the shared AI4R convention
(directory ${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, files slot_1..slot_N, non-blocking flock). N follows the one
AI4R_MAX_JOBS rule of every slot user on a host (max_jobs(); scan/ref_slot.sh is identical): unset or empty -> the
host default of research/templates/jobrun.sh on the online CPUs (getconf _NPROCESSORS_ONLN): 24 for >= 32
(gpu-host), 12 for >= 16 (compute-host), else 3/4 (at least 1); a positive decimal integer (ASCII digits only, no blanks)
-> that number; anything else (0, a sign, blanks, other characters) -> 12. On Windows slots are off by default
(``slot=True`` uses an msvcrt byte lock in %TEMP%/ai4r_slots_<user>).
Nesting: a process can already be inside a slot in two ways, and a driver honours both, so it neither takes a second
slot (double booking, a deadlock when the pool is full) nor runs without one (bypass):
  - a token AI4R_SLOT_HELD=<n>, AI4R_SLOT_LEVEL=<k> (default 1), exported by scan/ref_slot.sh and by Slot.env();
  - an inherited lock descriptor on slot_<n>: research/templates/jobrun.sh (and the bash helper) keep the slot's
    flock on fd 9, which the job's command inherits, but jobrun.sh exports no token. A descriptor this process
    inherited (inheritable, unlike every file Python opens itself) on <slot dir>/slot_<n> counts as the token n at
    level 1, and it wins over an AI4R_SLOT_HELD naming another slot (that token can only be stale or foreign).
The driver reuses slot n only as the single claimant of the token at level k (lock file slot_<n>.nested,
slot_<n>.nested<k> for k > 1, kept for the driver's lifetime) and only if slot_<n> is really held; a stale token
(slot_<n> free) makes the claimant hold slot n itself, or, when n is outside the pool 1..N, take a slot of the pool
as usual. The claimant passes level k+1 to its own children, so exactly one descendant per level can ride on the
slot (a bash rider of scan/ref_slot.sh hands the claim on to one refv1 driver); every further concurrent driver or
census thread under the same slot takes a slot of its own, so parallel launches cannot bypass the limit.

Data: the engine reads the original Demo files read-only from $IES134_DEMO_DIR, else
<repository>/legacy/demo_mef (legacy material, not covered by the repository licence). Without them every
entry point raises DemoDataMissing with that message; nothing else in the package needs them.

Exactness: float arrays sent to Octave (rows, device set points) are hex-encoded IEEE-754 bytes, because
Octave's jsondecode is not correctly rounded; results come back through ref_v1_jsonline.m (%.17g). Injected
rows are therefore bitwise identical to the same rows read from a .mat file by ref_v1_batch.m.

Labels: results carry ``case_label``. ``ref-v1/<profile> demo abc<k>`` is the Demo case under that engine
profile; any injected rows, device set points, patch/class or tolerance overrides, or Demo files that differ
from the registered sha256 make it ``DERIVED`` with the reasons listed. Agreement between ref-v1 runs (or with
MAIN.m or the evaluator) is agreement of implementations, not independent truth.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import platform
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import envinfo

PKG_DIR = Path(__file__).resolve().parent
REPO_DIR = PKG_DIR.parent
ENGINE_DIR = REPO_DIR / "adapters" / "octave" / "ref_v1"
LEGACY_DEMO_DIR = REPO_DIR / "legacy" / "demo_mef"
PROFILES = ("asis", "legacy", "corrected")
CLASSES = ("reporting", "assembly", "numerical", "model_handling", "model")
# top-level keys accepted by ref_v1_cfg_from_spec.m (the Octave side rejects any other key as well)
SPEC_KEYS = ("profile", "classes", "q_rule", "tight", "zg", "zg_gas", "pf_tol", "nstop_report", "patch", "tol", "cap",
             "dev", "rows", "note")
ROW_KEYS = {"P": 58, "Q": 58, "H": 52, "G": 50, "C": 4, "WT": 5, "PV": 15}
DEV_SHAPES = {"EB": (2, 2), "GB": (3, 2), "TS": (2, 1), "EC": (2, 2)}
# Demo files the engine reads (sha256 as in legacy/MANIFEST.yaml; MAIN.m itself is not read)
DEMO_FILES = {
    "Cdata.m": "32b7630475d98a406b8c325d472979fb208d9869d062ec68d25847088c876f0d",
    "EB_GB_TS_EC.m": "1191c1677f1ee3bf6d8b5d2535b836e78de548f0d8d231e6be4f04081417d1c4",
    "Edata.m": "0c7c2557c132c5da087a4743529532de9df04bef171bd0722b44cd2cb23f5922",
    "Gdata.m": "f1a8aa9adda4c28b2f332ed1505ee2a50956048a1f4169f6e39566a335a9b2a6",
    "Hdata.m": "d13be383d1a7bc83f01505220d28bcbb8b50a8703ad63f48c790230368a9882a",
    "WT_PV_ES_P2G.m": "1fe83da41b24b5ea878e274b746d1d92818e7e93ed2ed79c4763ae8d9141ae9c",
    "c_text.m": "7c765ba09b8896d009361801d438ef7d3b68ec29a2eabacd3b4c5f4479e5a2f4",
    "e_text.m": "f3db082d146d2fd1cbb43de520b2122297c3193e7ecc42577c25ccf6861b61cd",
    "g_text.m": "d4c3cf302355cadc6899d097907d8659ab03c509fd69862128eb877d9711bfdc",
    "h_text.m": "69575de7e5267ea1c62b3deae893caac26b7a814224cd5a03166b448361423c5",
}
ENGINE_READS = ("Cdata.m", "EB_GB_TS_EC.m", "Edata.m", "Gdata.m", "Hdata.m", "WT_PV_ES_P2G.m")
STATUS_DONE = ("CONVERGED", "FAILED")       # engine outcomes; driver outcomes: ERROR, TIMEOUT, CRASH


class RefV1Error(RuntimeError):
    """Driver-level failure (Octave or MATPOWER missing, bad spec)."""


class DemoDataMissing(RefV1Error, FileNotFoundError):
    """The original Demo data (legacy/demo_mef or $IES134_DEMO_DIR) is not available."""


# ------------------------------------------------------------------------------------------- data, spec
def demo_dir(explicit=None, check=True) -> Path:
    """Demo data directory: explicit > $IES134_DEMO_DIR > <repository>/legacy/demo_mef (no fall-through: a set
    but wrong IES134_DEMO_DIR is an error, never silently replaced by another copy)."""
    if explicit:
        cand, src = explicit, "argument"
    elif os.environ.get("IES134_DEMO_DIR"):
        cand, src = os.environ["IES134_DEMO_DIR"], "$IES134_DEMO_DIR"
    else:
        cand, src = LEGACY_DEMO_DIR, "repository legacy/demo_mef"
    p = Path(os.path.expanduser(str(cand))).resolve()
    if check:
        if not p.is_dir():
            raise DemoDataMissing(f"Demo data directory {p} ({src}) not found. The legacy Demo files are not part of "
                                  "the Apache-2.0 code; put them in legacy/demo_mef or set IES134_DEMO_DIR.")
        missing = [f for f in ENGINE_READS if not (p / f).is_file()]
        if missing:
            raise DemoDataMissing(f"Demo data incomplete in {p} ({src}): missing {', '.join(missing)}. The ref-v1 "
                                  "engine reads the original Demo files read-only; set IES134_DEMO_DIR.")
    return p


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_demo(d=None) -> dict:
    """sha256 of the Demo files against the registered hashes (legacy/MANIFEST.yaml)."""
    d = demo_dir(d)
    got, mismatch, missing = {}, [], []
    for name, want in DEMO_FILES.items():
        p = d / name
        if not p.is_file():
            missing.append(name)
            continue
        got[name] = _sha256(p)
        if got[name] != want:
            mismatch.append(name)
    return {"dir": str(d), "sha256": got, "mismatch": mismatch, "missing": missing,
            "all_match": not mismatch and not missing}


def patch_table() -> list:
    """Patch register parsed from adapters/octave/ref_v1/ref_v1_patches.m: [{id, class, summary}]."""
    txt = (ENGINE_DIR / "ref_v1_patches.m").read_text(encoding="utf-8")
    return [{"id": a, "class": b, "summary": c}
            for a, b, c in re.findall(r"^\s*'(\w+)',\s*'(\w+)',\s*'([^']*)'", txt, flags=re.M)]


def is_spec_file(src) -> bool:
    return isinstance(src, (str, Path)) and str(src) not in PROFILES and not str(src).lstrip().startswith("{")


def load_spec(src="legacy") -> dict:
    """Spec dict from a profile name, a JSON file path, a JSON text or a dict; keys are validated."""
    if isinstance(src, dict):
        spec = json.loads(json.dumps(_plain(src)))
    elif str(src) in PROFILES:
        spec = {"profile": str(src)}
    elif str(src).lstrip().startswith("{"):
        spec = json.loads(str(src))
    else:
        spec = json.loads(Path(src).read_text(encoding="utf-8"))
    validate_spec(spec)
    return spec


def validate_spec(spec: dict) -> None:
    bad = sorted(set(spec) - set(SPEC_KEYS))
    if bad:
        raise RefV1Error(f"unknown spec key(s) {bad}; known: {list(SPEC_KEYS)}")
    if spec.get("profile") not in PROFILES:
        raise RefV1Error(f"profile must be one of {PROFILES}, got {spec.get('profile')!r}")
    cls = spec.get("classes")
    if cls is not None and (not isinstance(cls, list) or not set(cls) <= set(CLASSES)):
        raise RefV1Error(f"classes must be a list drawn from {CLASSES}, got {cls!r}")
    if "patch" in spec:
        ids = {p["id"] for p in patch_table()}
        bad = sorted(set(spec["patch"]) - ids)
        if bad:
            raise RefV1Error(f"unknown patch id(s) {bad}")
    for key, allowed in (("tol", "CHGT"), ("cap", "CHG")):
        bad = sorted(set(spec.get(key) or {}) - set(allowed))
        if bad:
            raise RefV1Error(f"unknown {key} field(s) {bad}; allowed {list(allowed)}")
    if spec.get("q_rule", "auto") not in ("auto", "timeloadQ", "static_ratio"):
        raise RefV1Error(f"q_rule must be auto|timeloadQ|static_ratio, got {spec['q_rule']!r}")
    if "rows" in spec:
        check_rows(spec["rows"])
    if "dev" in spec:
        check_dev(spec["dev"])


def _plain(x):
    """numpy arrays/scalars -> lists/floats (no numpy import needed)."""
    if hasattr(x, "tolist"):
        return x.tolist()
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x


def _shape(x):
    if isinstance(x, (list, tuple)):
        if x and isinstance(x[0], (list, tuple)):
            n = len(x[0])
            if any(not isinstance(r, (list, tuple)) or len(r) != n for r in x):
                raise RefV1Error("ragged nested list")
            return (len(x), n)
        return (len(x),)
    return ()


def check_rows(rows: dict) -> None:
    rows = _plain(rows)
    bad = sorted(set(rows) - set(ROW_KEYS))
    if bad:
        raise RefV1Error(f"unknown rows key(s) {bad}; allowed {list(ROW_KEYS)}")
    for k, v in rows.items():
        if _shape(v) != (ROW_KEYS[k],):
            raise RefV1Error(f"rows.{k} must have {ROW_KEYS[k]} values, got shape {_shape(v)}")
        if any(not isinstance(a, (int, float)) or a != a or a in (float("inf"), float("-inf")) for a in v):
            raise RefV1Error(f"rows.{k} has non-finite or non-numeric values")


def check_dev(dev: dict) -> None:
    dev = _plain(dev)
    bad = sorted(set(dev) - set(DEV_SHAPES))
    if bad:
        raise RefV1Error(f"unknown dev key(s) {bad}; allowed {list(DEV_SHAPES)}")
    for k, v in dev.items():
        sh = _shape(v)
        want = DEV_SHAPES[k]
        if not (sh == want or (want[1] == 1 and sh == (want[0],))):
            raise RefV1Error(f"dev.{k} must be {want[0]}x{want[1]}, got shape {sh}")


def f64le(x) -> dict:
    """Exact transport of a float scalar/vector/matrix to Octave: {"f64le": hex, "size": [r, c]} (column-major)."""
    x = _plain(x)
    sh = _shape(x)
    if sh == ():
        vals, size = [float(x)], [1, 1]
    elif len(sh) == 1:
        vals, size = [float(a) for a in x], [1, sh[0]]
    else:
        vals = [float(x[i][j]) for j in range(sh[1]) for i in range(sh[0])]
        size = [sh[0], sh[1]]
    return {"f64le": struct.pack(f"<{len(vals)}d", *vals).hex(), "size": size}


def _encode_arrays(d):
    return {k: f64le(v) for k, v in _plain(d).items()} if d else None


def case_label(spec: dict, abc=1, rows=None, dev=None, demo_ok=True) -> dict:
    """Engine label and the reasons that make a run a derived case (never a silent change of identity)."""
    prof = spec["profile"]
    reasons = []
    if rows:
        reasons.append("dataset rows injected (DERIVED-LEGACY-INJECT)")
    if dev or spec.get("dev"):
        reasons.append("device set points changed (derived device case)")
    if spec.get("rows"):
        reasons.append("rows given in the spec (derived inputs)")
    if "classes" in spec or spec.get("patch"):
        reasons.append("non-default patch set")
    if spec.get("tight") or spec.get("tol") or spec.get("cap"):
        reasons.append("numerical tolerance/caps changed (derived: numerical)")
    if any(k in spec for k in ("zg", "zg_gas", "pf_tol")):
        reasons.append("guard/solver threshold changed (derived: numerical)")
    if spec.get("nstop_report") is False:
        reasons.append("NSTOP final-state reporting off (pre-2026-10-26 ref-v1 behaviour)")
    if spec.get("q_rule", "auto") != "auto":
        reasons.append(f"q_rule {spec['q_rule']}")
    if not demo_ok:
        reasons.append("Demo data differ from the registered sha256 (legacy/MANIFEST.yaml)")
    base = f"ref-v1/{prof}" + ("" if rows else f" demo abc{abc}")
    return {"engine": f"ref-v1/{prof}", "case_label": ("DERIVED " if reasons else "") + base, "derived": reasons}


# ---------------------------------------------------------------------------------------------- slots
def slot_dir() -> Path:
    d = os.environ.get("AI4R_SLOT_DIR")
    if d:
        return Path(d)
    base = tempfile.gettempdir() if os.name == "nt" else "/tmp"
    return Path(base) / f"ai4r_slots_{getpass.getuser()}"


def online_cpus() -> int:
    """Online logical CPUs (getconf _NPROCESSORS_ONLN, as jobrun.sh; not os.cpu_count() alone, and never `nproc`,
    which honours OMP_NUM_THREADS), else os.cpu_count()."""
    try:
        n = os.sysconf("SC_NPROCESSORS_ONLN")
        if isinstance(n, int) and n > 0:
            return n
    except (AttributeError, ValueError, OSError):
        pass
    return os.cpu_count() or 4


def host_slots(cpus: int) -> int:
    """Default pool size of research/templates/jobrun.sh (same as iescore.slots.host_slots)."""
    cpus = int(cpus)
    if cpus >= 32:
        return 24
    if cpus >= 16:
        return 12
    return max(1, cpus * 3 // 4)


MAX_JOBS_INVALID = 12        # N for an AI4R_MAX_JOBS that is set but not a positive decimal integer (jobrun.sh)
_ASCII_INT = re.compile(r"[0-9]+")


def _ascii_int(v) -> int | None:
    """int of a string of ASCII digits only (no blanks, signs or other Unicode digits), else None."""
    return int(v) if isinstance(v, str) and _ASCII_INT.fullmatch(v) else None


def parse_max_jobs(value, cpus=None) -> int:
    """N of the shared pool for an AI4R_MAX_JOBS value (the shared rule, identical in scan/ref_slot.sh): None or ""
    -> host_slots(cpus or online_cpus()); a positive decimal integer -> that; anything else -> 12."""
    if value is None or value == "":
        return host_slots(online_cpus() if cpus is None else cpus)
    n = _ascii_int(value)
    return n if n is not None and n >= 1 else MAX_JOBS_INVALID


def max_jobs() -> int:
    """N of the shared pool: parse_max_jobs($AI4R_MAX_JOBS)."""
    return parse_max_jobs(os.environ.get("AI4R_MAX_JOBS"))


def _open_fds() -> list:
    """File descriptors open in this process (/proc/self/fd on Linux, /dev/fd on macOS and the BSDs)."""
    for d in ("/proc/self/fd", "/dev/fd"):
        try:
            return sorted(int(x) for x in os.listdir(d) if x.isdigit())
        except OSError:
            continue
    return []


def inherited_slot(d=None) -> int | None:
    """Slot number n when this process inherited an open descriptor on <slot dir>/slot_<n> (the flock that
    jobrun.sh and scan/ref_slot.sh keep on fd 9 for the job's lifetime), else None. Only inheritable descriptors
    count: every file Python opens itself (this module's Slot, iescore.slots) is non-inheritable (PEP 446), so a
    sibling thread's slot is never mistaken for the parent's. POSIX only."""
    if os.name != "posix":
        return None
    d = Path(d) if d is not None else slot_dir()
    ids = {}
    try:
        with os.scandir(d) as it:
            for e in it:
                n = _ascii_int(e.name[5:]) if e.name.startswith("slot_") else None
                if n:
                    try:
                        st = os.stat(e.path, follow_symlinks=False)
                    except OSError:
                        continue
                    ids[(st.st_dev, st.st_ino)] = n
    except OSError:
        return None
    found = []
    for fd in _open_fds():
        if fd < 3:
            continue
        try:
            if not os.get_inheritable(fd):
                continue
            st = os.fstat(fd)
        except OSError:
            continue
        if (st.st_dev, st.st_ino) in ids:
            found.append(ids[(st.st_dev, st.st_ino)])
    return min(found) if found else None


def _lock_nb(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock_close(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    fh.close()


class Slot:
    """One host-wide job slot (shared AI4R convention; compatible with `flock -n` of the bash tools).

    The token of the slot this process is already inside is ``token_for()``: an inherited lock descriptor on
    slot_<n> (jobrun.sh, scan/ref_slot.sh; level 1) or else AI4R_SLOT_HELD=<n> with AI4R_SLOT_LEVEL=<k> (default 1;
    exported by scan/ref_slot.sh and by a parent driver's ``env()``; jobrun.sh exports none). It is honoured only
    for the one claimant of the token at that level (non-blocking lock on slot_<n>.nested, or slot_<n>.nested<k>
    for k > 1, kept until release). If slot_<n> is really held by someone else, this Slot rides on it
    (``inherited``); if it is free (stale token), this Slot holds slot n itself when 1 <= n <= N, and otherwise drops
    the token and takes a slot of the pool. ``env()`` hands level k+1 to the children of a claimant and level 1 to
    the children of a fresh holder, so exactly one descendant per level can reuse the slot."""

    def __init__(self, enabled=None, poll=1.0, wait_timeout=None):
        if enabled is None:
            enabled = os.name == "posix"
        self.enabled = bool(enabled)
        self.poll, self.wait_timeout = poll, wait_timeout
        self.fh, self.index, self.claim, self.inherited, self.level = None, None, None, False, 0

    def _open(self, path: Path):
        return open(path, "a+", encoding="utf-8")

    def _try(self, path: Path) -> bool:
        fh = self._open(path)
        if not _lock_nb(fh):
            fh.close()
            return False
        self.fh = fh
        return True

    @staticmethod
    def token() -> tuple[int, int] | None:
        """(n, level) of an inherited AI4R_SLOT_HELD / AI4R_SLOT_LEVEL, or None for a missing or malformed token."""
        n = _ascii_int(os.environ.get("AI4R_SLOT_HELD") or "")          # same parsing as scan/ref_slot.sh
        if n is None or n < 1:
            return None
        k = _ascii_int(os.environ.get("AI4R_SLOT_LEVEL") or "")
        return n, (k if k is not None and 1 <= k <= 99 else 1)

    @classmethod
    def token_for(cls, d=None) -> tuple[int, int] | None:
        """(n, level) of the slot this process is inside: an inherited lock descriptor on slot_<m> gives (m, 1)
        unless AI4R_SLOT_HELD names the same slot (then its level counts); otherwise the AI4R_SLOT_HELD token."""
        env = cls.token()
        m = inherited_slot(d)
        if m is not None and (env is None or env[0] != m):
            return m, 1
        return env

    @staticmethod
    def nested_name(n: int, level: int) -> str:
        return f"slot_{n}.nested" + ("" if level <= 1 else str(level))

    def _claim_inherited(self, d: Path) -> bool:
        """Reuse the parent's slot named by AI4R_SLOT_HELD when it is genuinely held and not claimed already at this
        level; hold it after a stale token inside the pool; drop a stale token outside the pool 1..N."""
        tk = self.token_for(d)
        if tk is None:
            return False
        n, k = tk
        claim = self._open(d / self.nested_name(n, k))
        if not _lock_nb(claim):              # another driver/thread already uses the token: take a slot of its own
            claim.close()
            return False
        if self._try(d / f"slot_{n}"):       # nobody held it: stale token
            if n > max_jobs():               # never hold a slot outside 1..N: drop the token, use the pool
                _unlock_close(self.fh)
                _unlock_close(claim)
                self.fh = None
                return False
            self.claim, self.index, self.level = claim, n, k     # this Slot now holds slot n itself
            return True
        self.claim, self.index, self.inherited, self.level = claim, n, True, k
        return True

    def acquire(self, block=True):
        if not self.enabled or self.fh is not None or self.claim is not None:
            return self.index
        d = slot_dir()
        d.mkdir(parents=True, exist_ok=True)
        if self._claim_inherited(d):
            return self.index
        t0 = time.monotonic()
        while True:
            for i in range(1, max_jobs() + 1):
                if self._try(d / f"slot_{i}"):
                    self.index, self.level = i, 0
                    return i
            if not block or (self.wait_timeout is not None and time.monotonic() - t0 > self.wait_timeout):
                raise TimeoutError(f"no free job slot in {d} (AI4R_MAX_JOBS={max_jobs()})")
            time.sleep(self.poll)

    def release(self):
        for fh in (self.fh, self.claim):
            if fh is not None:
                _unlock_close(fh)
        self.fh, self.index, self.claim, self.inherited, self.level = None, None, None, False, 0

    def env(self) -> dict:
        """Token for child processes: the slot index, and the level a child claims (level + 1 after a claim of
        the token at `level`, 1 under a freshly acquired slot)."""
        if not self.index:
            return {}
        return {"AI4R_SLOT_HELD": str(self.index), "AI4R_SLOT_LEVEL": str(self.level + 1)}

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


# -------------------------------------------------------------------------------------------- Octave
def octave_str(s) -> str:
    """Octave single-quoted string literal (paths use forward slashes, valid on Windows too)."""
    return "'" + str(s).replace("\\", "/").replace("'", "''") + "'"


def find_octave(exe=None) -> str:
    exe = exe or os.environ.get("IES134_OCTAVE") or "octave"
    path = envinfo.find_octave(exe)
    if not path and exe == "octave":
        path = envinfo.find_octave("octave-cli")
    if not path:
        raise RefV1Error(f"GNU Octave not found ({exe!r}); install Octave >= 7 or set IES134_OCTAVE")
    return path


def octave_args(exe: str) -> list:
    name = Path(exe).name.lower()
    return ["--norc", "--quiet"] if "octave-cli" in name else ["--no-gui", "--norc", "--quiet"]


def matpower(explicit=None) -> Path:
    root, src = envinfo.matpower_root(Path(explicit) if explicit else None)
    if not root or not (Path(root) / "lib" / "runpf.m").exists():
        raise RefV1Error(f"MATPOWER sources not found ({src}); pip install matpower==8.1.0.2.3.0 or set MATPOWER_ROOT")
    return Path(root)


def octave_env(exe: str, mp_root: Path, tmpdir: Path, threads=1, slot: Slot | None = None, demo=None) -> dict:
    env = dict(os.environ)
    env.update(envinfo.octave_env(exe))
    env["MATPOWER_ROOT"] = str(mp_root)
    if demo:
        env["IES134_DEMO_DIR"] = str(demo)
    for k in ("TMPDIR", "TMP", "TEMP"):
        env[k] = str(tmpdir)
    if threads:
        for v in envinfo.THREAD_VARS:
            env[v] = str(threads)
    if slot is not None:
        env.update(slot.env())
    return env


def _popen(cmd, cwd, env, stdout, stderr):
    if os.name == "nt":
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout, stderr=stderr, start_new_session=True)


def kill_tree(proc: subprocess.Popen):
    """Terminate the Octave process and its children; returns the exit code (or None)."""
    if proc.poll() is not None:
        return proc.returncode
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        try:
            return proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            return None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            return proc.wait(timeout=10)
        except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
            continue
    return proc.poll()


def _tail(path: Path, n=1500) -> str:
    try:
        return path.read_text(errors="replace", encoding="utf-8")[-n:]
    except OSError:
        return ""


def _append_line(path: Path, text: str | None) -> int:
    """Append one line to a log/progress file and return the number of bytes written. A last line left without its
    newline by a killed process is terminated first, so the appended line always starts a line (bash tools grep
    '^EXIT=0', the JSONL reader splits on newlines). text None only terminates such a line."""
    data = b"" if text is None else text.encode("utf-8") + (b"" if text.endswith("\n") else b"\n")
    with open(path, "ab+") as fh:
        fh.seek(0, os.SEEK_END)
        if fh.tell() > 0:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                data = b"\n" + data
        fh.seek(0, os.SEEK_END)
        fh.write(data)
    return len(data)


def _log_has_exit0(log: Path) -> bool:
    """A census chunk log whose EXIT line (at a line start) reports 0."""
    try:
        return any(ln.startswith("EXIT=0 ") for ln in log.read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return False


class _Progress:
    """Incremental reader of the progress JSONL (complete lines only; a line that is not a JSON record, e.g. the
    torso of a line cut by a kill, is counted in ``corrupt`` and skipped)."""

    def __init__(self, path: Path):
        self.path, self.pos, self.buf, self.records, self.corrupt = path, 0, b"", [], 0

    def _take(self, raw: bytes) -> None:
        try:
            rec = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            rec = None
        if isinstance(rec, dict) and "index" in rec:
            self.records.append(rec)
        else:
            self.corrupt += 1

    def poll(self) -> int:
        if self.path.exists():
            with open(self.path, "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
            self.pos += len(chunk)
            self.buf += chunk
            *lines, self.buf = self.buf.split(b"\n")
            for x in lines:
                if x.strip():
                    self._take(x)
        return len(self.records)

    def finish_partial(self):
        """After the writer has died: terminate a trailing line that has no newline (in the file too, so that later
        appends start a fresh line). A complete JSON record there is kept; returns 'record', 'partial' or None."""
        tail, self.buf = self.buf, b""
        if not tail.strip():
            return None
        self.pos += _append_line(self.path, None)
        n = len(self.records)
        self._take(tail)
        return "record" if len(self.records) > n else "partial"


# ------------------------------------------------------------------------------------------ batch/run
def make_job(spec="legacy", *, id=None, abc=1, rows=None, dev=None, out_mat=None) -> dict:
    """One job for run_batch. spec: profile name, JSON file path, JSON text or dict (validated)."""
    sp = load_spec(spec)
    if rows is not None:
        check_rows(rows)
    if dev is not None:
        check_dev(dev)
    return {"_prepared": True, "id": None if id is None else str(id), "spec": sp,
            "spec_file": str(Path(spec).resolve()) if is_spec_file(spec) else None, "abc": int(abc),
            "rows": _plain(rows) if rows is not None else None, "dev": _plain(dev) if dev is not None else None,
            "out_mat": str(Path(out_mat).resolve()) if out_mat else None}


def _octave_job(job: dict) -> dict:
    """Job as sent to ref_v1_jobs.m. A spec read from a JSON file goes by path (Octave parses it exactly as the
    bash tools do); a dict spec is sent with every float array hex-encoded."""
    if job.get("spec_file"):
        spec = job["spec_file"]
    else:
        spec = {k: v for k, v in job["spec"].items() if k != "note"}
        for key in ("rows", "dev"):
            if spec.get(key):
                spec[key] = _encode_arrays(spec[key])
        for key in ("zg", "zg_gas", "pf_tol"):
            if key in spec:
                spec[key] = f64le(spec[key])
        for key in ("tol", "cap"):
            if spec.get(key):
                spec[key] = {k: f64le(v) for k, v in spec[key].items()}
    out = {"id": job["id"], "spec": spec, "abc": job.get("abc", 1), "out_mat": job.get("out_mat") or ""}
    for key in ("rows", "dev"):
        if job.get(key):
            out[key] = _encode_arrays(job[key])
    return out


def run_batch(jobs, *, demo=None, octave=None, matpower_root=None, timeout=600.0, startup_timeout=180.0,
              threads=1, slot=None, workdir=None, keep_workdir=False, verbose=False) -> list:
    """Run jobs (dicts from make_job) in one Octave process; returns one result dict per job, in order.

    timeout: seconds allowed per job (the clock restarts at every finished job); startup_timeout: extra seconds
    for Octave start-up and MATPOWER path set-up. A job that exceeds its time is TIMEOUT, a job during which
    Octave dies is CRASH; the process is then restarted for the remaining jobs.
    """
    keys = ("spec", "id", "abc", "rows", "dev", "out_mat")
    jobs = [dict(j) if j.get("_prepared") else make_job(**{k: v for k, v in j.items() if k in keys}) for j in jobs]
    for i, j in enumerate(jobs):
        if j["id"] is None:
            j["id"] = f"job{i + 1}"
    if len({j["id"] for j in jobs}) != len(jobs):
        raise RefV1Error("job ids must be unique")
    ddir = demo_dir(demo)
    demo_rec = check_demo(ddir)
    exe = find_octave(octave)
    mp_root = matpower(matpower_root)
    own_tmp = workdir is None
    work = Path(tempfile.mkdtemp(prefix="ref_v1_")) if own_tmp else Path(workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    tmpdir = work / "tmp"
    tmpdir.mkdir(exist_ok=True)
    for j in jobs:
        if j.get("out_mat"):
            Path(j["out_mat"]).parent.mkdir(parents=True, exist_ok=True)
    jobs_json = work / "jobs.json"
    progress = work / "progress.jsonl"
    if progress.exists():
        progress.unlink()
    prog = _Progress(progress)
    payload = {"data_dir": str(ddir).replace("\\", "/"), "skip": 0, "jobs": [_octave_job(j) for j in jobs]}
    results = {}
    attempts = []
    sl = Slot(slot)
    slot_idx = None
    try:
        slot_idx = sl.acquire()
        while len(results) < len(jobs):
            done_before = prog.poll()
            payload["skip"] = done_before
            jobs_json.write_text(json.dumps(payload), encoding="utf-8")
            code = (f"addpath({octave_str(ENGINE_DIR)}); "
                    f"ref_v1_jobs({octave_str(jobs_json)}, {octave_str(progress)});")
            cmd = [exe, *octave_args(exe), "--eval", code]
            log_o, log_e = work / f"octave_{len(attempts)}.log", work / f"octave_{len(attempts)}.err"
            t0 = time.monotonic()
            with open(log_o, "wb") as fo, open(log_e, "wb") as fe:
                proc = _popen(cmd, str(work), octave_env(exe, mp_root, tmpdir, threads, sl, ddir), fo, fe)
                n_seen, deadline, outcome = done_before, t0 + startup_timeout + timeout, None
                while True:
                    rc = proc.poll()
                    n_now = prog.poll()
                    if n_now > n_seen:
                        n_seen, deadline = n_now, time.monotonic() + timeout
                    if rc is not None:
                        outcome = "exit"
                        break
                    if time.monotonic() > deadline:
                        rc = kill_tree(proc)
                        outcome = "timeout"
                        break
                    time.sleep(0.05 if time.monotonic() - t0 < 5 else 0.2)
            prog.poll()
            tail = prog.finish_partial()            # a line cut by the kill / crash: newline-terminate it
            lines = prog.records
            for rec in lines:
                results[rec["index"] - 1] = rec
            attempts.append({"cmd": cmd, "returncode": rc, "outcome": outcome, "wall_s": round(time.monotonic() - t0, 3),
                             "jobs_done": len(lines) - done_before, "stderr_tail": _tail(log_e)[-600:],
                             "progress_tail": tail, "progress_corrupt_lines": prog.corrupt})
            if verbose:
                print(f"refv1: octave attempt {len(attempts)} {outcome} rc={rc} jobs {done_before}->{len(lines)}",
                      file=sys.stderr)
            # tail == "record": the job that looked in flight had finished, only its newline was cut -> no job is
            # blamed, Octave restarts behind it
            if len(lines) < len(jobs) and tail != "record":
                k = len(lines)                      # the job in flight when the process ended
                if outcome == "exit" and k == 0 and len(attempts) == 1:
                    raise RefV1Error(f"Octave stopped before the first job finished (rc={rc}); set-up error?\n"
                                     f"{_tail(log_e)}{_tail(log_o, 600)}")
                bad = {"index": k + 1, "id": jobs[k]["id"], "ok": False,
                       "status": "TIMEOUT" if outcome == "timeout" else "CRASH", "validity": "", "fail_reasons": "",
                       "error": (f"no result within {timeout} s" if outcome == "timeout"
                                 else f"Octave exited (rc={rc}) during this job: {_tail(log_e, 400)}"),
                       "wall_s": None}
                _append_line(progress, json.dumps(bad))
                results[k] = bad
    finally:
        sl.release()
        if own_tmp and not keep_workdir:
            shutil.rmtree(work, ignore_errors=True)
        else:
            shutil.rmtree(tmpdir, ignore_errors=True)
    out = []
    for i, j in enumerate(jobs):
        r = dict(results[i])
        r["id"] = j["id"]
        r.update(case_label(j["spec"], j.get("abc", 1), j.get("rows"), j.get("dev"), demo_rec["all_match"]))
        r["driver"] = {"octave": exe, "matpower_root": str(mp_root), "demo": demo_rec, "attempts": len(attempts),
                       "slot": slot_idx, "threads": threads, "host": platform.node()}
        out.append(r)
    if keep_workdir or not own_tmp:
        (work / "attempts.json").write_text(json.dumps(attempts, indent=1, default=str), encoding="utf-8")
    return out


def run_ref(profile=None, *, config=None, abc=1, rows=None, dev=None, out_mat=None, demo=None, octave=None,
            matpower_root=None, timeout=600.0, threads=1, slot=None, workdir=None, **overrides) -> dict:
    """Run the ref-v1 engine once (one Octave process) and return its result dict.

    profile 'asis' | 'legacy' | 'corrected' (default legacy) or config = JSON file / dict; overrides are spec keys
    (classes, q_rule, tight, zg, zg_gas, pf_tol, patch, tol, cap). rows: dict P,Q,H,G,C,WT,PV replacing Demo row
    abc; dev: dict EB,GB,TS,EC. out_mat: save the workspace (legacy variable names + ref_flags/ref_meta).
    """
    src = config if config is not None else (profile or "legacy")
    spec = load_spec(src)
    if profile and spec["profile"] != profile:
        raise RefV1Error(f"profile {profile!r} conflicts with the config's profile {spec['profile']!r}")
    if overrides:
        spec.update(_plain(overrides))
        validate_spec(spec)
        src = spec
    job = make_job(src, id="run", abc=abc, rows=rows, dev=dev, out_mat=out_mat)
    return run_batch([job], demo=demo, octave=octave, matpower_root=matpower_root, timeout=timeout,
                     threads=threads, slot=slot, workdir=workdir)[0]


# ----------------------------------------------------------------------------------------------- census
def _spec_arg(config, work: Path) -> str:
    if isinstance(config, dict):
        p = work / "cfg.json"
        validate_spec(config)
        p.write_text(json.dumps(config), encoding="utf-8")
        return str(p)
    if str(config) in PROFILES:
        return str(config)
    load_spec(config)                                   # validate keys before Octave sees it
    return str(Path(config).resolve())


def run_census(inputs_mat, rows_file, config, out_csv, *, ws_dir="", save_file="", demo=None, octave=None,
               matpower_root=None, timeout=7200.0, threads=1, slot=None) -> dict:
    """One ref_v1_batch.m process over a row list (census CSV); the whole process gets `timeout` seconds."""
    ddir = demo_dir(demo)
    exe, mp_root = find_octave(octave), matpower(matpower_root)
    out_csv = Path(out_csv).resolve()
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="ref_v1_census_"))
    try:
        spec = _spec_arg(config, work)
        args = [str(Path(inputs_mat).resolve()), str(Path(rows_file).resolve()), spec, str(out_csv),
                str(Path(ws_dir).resolve()) if ws_dir else "", str(Path(save_file).resolve()) if save_file else ""]
        code = f"addpath({octave_str(ENGINE_DIR)}); ref_v1_batch({', '.join(octave_str(a) for a in args)});"
        cmd = [exe, *octave_args(exe), "--eval", code]
        with Slot(slot) as sl:
            t0 = time.monotonic()
            log = out_csv.with_suffix(out_csv.suffix + ".log")
            with open(log, "wb") as fo:
                proc = _popen(cmd, str(work), octave_env(exe, mp_root, work, threads, sl, ddir), fo,
                              subprocess.STDOUT)
                try:
                    rc, outcome = proc.wait(timeout=timeout), "exit"
                except subprocess.TimeoutExpired:
                    rc, outcome = kill_tree(proc), "timeout"
            wall = time.monotonic() - t0
            _append_line(log, f"EXIT={rc if outcome == 'exit' else 124} outcome={outcome} wall={wall:.1f}s "
                              "driver=ies134.refv1")
        return {"csv": str(out_csv), "returncode": rc, "outcome": outcome, "wall_s": round(wall, 3)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def census_parallel(inputs_mat, config, out_dir, *, rows=None, n_rows=None, chunk_size=500, parallel=None,
                    save_rows=None, timeout=7200.0, **kw) -> list:
    """Split rows (1-based; default 1..n_rows) into chunks and run run_census on them in parallel threads,
    each holding its own job slot. Writes out_dir/chunks/rows_NNNN.txt and out_dir/census_NNNN.csv(.log);
    a chunk whose log already ends with EXIT=0 is skipped (resume)."""
    out = Path(out_dir).resolve()
    (out / "chunks").mkdir(parents=True, exist_ok=True)
    if rows is None:
        if n_rows is None:
            raise RefV1Error("give rows or n_rows")
        rows = list(range(1, int(n_rows) + 1))
    save_file = ""
    if save_rows:
        save_file = str(out / "save_rows.txt")
        Path(save_file).write_text("\n".join(str(int(r)) for r in save_rows) + "\n", encoding="utf-8")
    chunks = [rows[i:i + chunk_size] for i in range(0, len(rows), chunk_size)]
    todo = []
    for n, ch in enumerate(chunks):
        rf = out / "chunks" / f"rows_{n:04d}.txt"
        rf.write_text("\n".join(str(int(r)) for r in ch) + "\n", encoding="utf-8")
        csv_p = out / f"census_{n:04d}.csv"
        log = Path(str(csv_p) + ".log")
        if csv_p.exists() and log.exists() and _log_has_exit0(log):
            continue
        todo.append((rf, csv_p))
    parallel = parallel or max_jobs()
    results, lock = [], threading.Lock()
    queue = list(todo)

    def worker():
        first = True
        while True:
            with lock:
                if not queue:
                    return
                rf, csv_p = queue.pop(0)
            if not first:                    # let jobs of other tools that poll the shared slots take a turn
                time.sleep(random.uniform(0.5, 2.5))
            first = False
            r = run_census(inputs_mat, rf, config, csv_p, ws_dir=str(out / "ws") if save_file else "",
                           save_file=save_file, timeout=timeout, **kw)
            with lock:
                results.append(r)

    ths = [threading.Thread(target=worker, daemon=True) for _ in range(min(parallel, max(1, len(todo))))]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return sorted(results, key=lambda r: r["csv"])


# -------------------------------------------------------------------------------------------------- CLI
def _info(args) -> int:
    rec = {"engine_dir": str(ENGINE_DIR), "profiles": list(PROFILES), "slot_dir": str(slot_dir()),
           "max_jobs": max_jobs()}
    try:
        rec["demo"] = check_demo(args.demo)
    except DemoDataMissing as e:
        rec["demo"] = {"error": str(e)}
    for key, fn in (("octave", lambda: find_octave(args.octave)), ("matpower_root", lambda: str(matpower()))):
        try:
            rec[key] = fn()
        except RefV1Error as e:
            rec[key] = f"NOT FOUND: {e}"
    if rec["octave"] and not str(rec["octave"]).startswith("NOT FOUND"):
        rec["octave_version"] = envinfo.octave_version(rec["octave"])
    sha = hashlib.sha256((ENGINE_DIR / "ref_v1_engine.m").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    rec["engine_sha256"] = sha
    rec["n_patches"] = len(patch_table())
    print(json.dumps(rec, indent=1))
    return 0


def _print_result(r: dict) -> None:
    s = r.get("summary") or {}
    msg = (f"{r['id']}: {r['status']} {r.get('validity') or ''} {r.get('fail_reasons') or ''} | "
           f"Iter C/H/G {s.get('Iter_C')}/{s.get('Iter_H')}/{s.get('Iter_G')} HS1 {s.get('HS1_H')} | "
           f"{r.get('case_label')}")
    if r.get("error"):
        msg += f" | error: {str(r['error'])[:300]}"
    print(msg)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ies134.refv1",
                                 description="ref-v1 Octave reference engine driver (Linux, macOS, Windows).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--demo-dir", dest="demo", default=None, help="Demo data dir (default $IES134_DEMO_DIR, "
                        "else legacy/demo_mef)")
    common.add_argument("--octave", default=None, help="Octave executable (default $IES134_OCTAVE or octave)")
    common.add_argument("--threads", type=int, default=1, help="BLAS threads for Octave (default 1; 0 = inherit)")
    common.add_argument("--slot", dest="slot", action="store_true", default=None, help="hold a host-wide job slot")
    common.add_argument("--no-slot", dest="slot", action="store_false", help="do not take a job slot")

    sub.add_parser("info", parents=[common], help="paths, Octave, MATPOWER, Demo data hashes")
    p = sub.add_parser("patches", help="patch register (ID, class, summary)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("run", parents=[common], help="one run")
    p.add_argument("--profile", choices=PROFILES, default=None)
    p.add_argument("--config", default=None, help="JSON config (keys of ref_v1_cfg_from_spec.m)")
    p.add_argument("--abc", type=int, default=1, help="Demo time-series row (1..4)")
    p.add_argument("--rows", default=None, help="JSON with P,Q,H,G,C,WT,PV (or a ts_scan inputs.json with 'rows')")
    p.add_argument("--dev", default=None, help="JSON with EB,GB,TS,EC set points (derived device case)")
    p.add_argument("--tight", action="store_true", default=None)
    p.add_argument("--patch", action="append", default=[], metavar="ID=0|1", help="per-patch override")
    p.add_argument("--out", default=None, help="save the workspace (.mat)")
    p.add_argument("--json", default=None, help="write the result record to this file")
    p.add_argument("--timeout", type=float, default=600.0)

    p = sub.add_parser("batch", parents=[common], help="many runs in one Octave process")
    p.add_argument("jobs", help="JSON list of jobs {id, spec|profile|config, abc, rows, dev, out_mat}")
    p.add_argument("--out", required=True, help="results JSONL")
    p.add_argument("--timeout", type=float, default=600.0, help="seconds per job")
    p.add_argument("--keep-workdir", default=None, help="keep jobs.json/progress/logs in this directory")

    p = sub.add_parser("census", parents=[common], help="dataset rows from an inputs .mat (ref_v1_batch.m)")
    p.add_argument("inputs", help="v7 .mat from scan/ref_year_inputs.py")
    p.add_argument("--config", required=True, help="profile name or JSON config")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--rows-file", default=None, help="1-based row indices (default: all rows)")
    p.add_argument("--n-rows", type=int, default=None, help="number of rows when no rows file is given")
    p.add_argument("--chunk-size", type=int, default=500)
    p.add_argument("--parallel", type=int, default=None, help="concurrent Octave processes (default AI4R_MAX_JOBS)")
    p.add_argument("--save-rows", default=None, help="file of row indices whose workspace is saved")
    p.add_argument("--timeout", type=float, default=7200.0, help="seconds per chunk process")

    a = ap.parse_args(argv)
    try:
        if a.cmd == "info":
            return _info(a)
        if a.cmd == "patches":
            T = patch_table()
            if a.json:
                print(json.dumps(T, indent=1))
            else:
                for t in T:
                    print(f"{t['id']:6s} {t['class']:15s} {t['summary']}")
            return 0
        if a.cmd == "run":
            over = {}
            if a.tight:
                over["tight"] = True
            if a.patch:
                over["patch"] = {}
                for kv in a.patch:
                    k, _, v = kv.partition("=")
                    over["patch"][k] = v.strip().lower() in ("1", "true", "on", "yes")
            rows = None
            if a.rows:
                rows = json.loads(Path(a.rows).read_text(encoding="utf-8"))
                rows = rows.get("rows", rows)
            dev = json.loads(Path(a.dev).read_text(encoding="utf-8")) if a.dev else None
            r = run_ref(a.profile, config=a.config, abc=a.abc, rows=rows, dev=dev, out_mat=a.out, demo=a.demo,
                        octave=a.octave, timeout=a.timeout, threads=a.threads, slot=a.slot, **over)
            _print_result(r)
            if a.json:
                Path(a.json).write_text(json.dumps(r, indent=1, default=str), encoding="utf-8")
            return 0 if r["status"] in STATUS_DONE else 1
        if a.cmd == "batch":
            raw = json.loads(Path(a.jobs).read_text(encoding="utf-8"))
            jobs = []
            for i, j in enumerate(raw):
                spec = j.get("spec") or j.get("config") or j.get("profile") or "legacy"
                jobs.append(make_job(spec, id=j.get("id", f"job{i + 1}"), abc=j.get("abc", 1), rows=j.get("rows"),
                                     dev=j.get("dev"), out_mat=j.get("out_mat")))
            res = run_batch(jobs, demo=a.demo, octave=a.octave, timeout=a.timeout, threads=a.threads, slot=a.slot,
                            workdir=a.keep_workdir, keep_workdir=bool(a.keep_workdir))
            with open(a.out, "w", encoding="utf-8") as fh:
                for r in res:
                    fh.write(json.dumps(r, default=str) + "\n")
                    _print_result(r)
            return 0 if all(r["status"] in STATUS_DONE for r in res) else 1
        if a.cmd == "census":
            rows = None
            if a.rows_file:
                rows = [int(x) for x in Path(a.rows_file).read_text(encoding="utf-8").split()]
            save = [int(x) for x in Path(a.save_rows).read_text(encoding="utf-8").split()] if a.save_rows else None
            res = census_parallel(a.inputs, a.config, a.out_dir, rows=rows, n_rows=a.n_rows, chunk_size=a.chunk_size,
                                  parallel=a.parallel, save_rows=save, timeout=a.timeout, demo=a.demo,
                                  octave=a.octave, threads=a.threads, slot=a.slot)
            for r in res:
                print(r["csv"], r["outcome"], r["returncode"], f"{r['wall_s']} s")
            return 0 if all(r["outcome"] == "exit" and r["returncode"] == 0 for r in res) else 1
    except RefV1Error as e:
        print(f"refv1: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
