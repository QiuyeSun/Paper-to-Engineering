"""Running candidate jobs in fresh untrusted children (or re-reading stored ones) and the X tier.

    ex = ChildExecutor(eval_dir, kit_dir, isolation, python=None, trusted_root=None)
    ex = StoredExecutor(eval_dir)                    # --trusted-only: no candidate code runs, outputs hash-verified
    res = ex.run(JobSpec(name, job, case_bytes, tree, probe=npz_bytes, state=dict))
    res.trace / res.outcome / res.counters / res.audit / res.probe / res.probe_doc / res.evidence("trace.npz")
    x1_check(res, ...), x2_check(res_a, res_b, ...)

Layout under eval_dir (= eval/r<k>/ of a run):
    inputs/<name>/{job.json, case.json, points.npz, state.json, x0.npy}
                                                                     the job's inputs (read-only for the child;
                                                                     x0.npy = job x0_vector, interface I3)
    jobs/<name>/...                                                  the driver's outputs (its only writable dir)
    jobs.jsonl                                                       one manifest line per job: input and output
                                                                     sha256, exit code, isolation, interpreter
The parent never imports candidate code: it reads JSON and pickle-free npz files, each at most MAX_OUTPUT bytes, and
only files the driver announced (AI4R_SHA256 lines) or the manifest lists.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .. import api
from .. import schema as S
from . import isolate as ISO
from . import rules as RU

MAX_OUTPUT = 64 << 20
OUTPUT_FILES = ("trace.npz", "outcome.json", "counters.json", "audit_events.json", "probe.npz", "probe.json",
                "case_out.json")
DETERMINISTIC_FILES = ("trace.npz", "counters.json", "probe.npz", "case_out.json")
_SHA_LINE = re.compile(r"^AI4R_SHA256 ([0-9a-f]{64}) (.+)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
INPUT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.(npy|npz|json)$")


class StoredJobMissing(LookupError):
    pass


class OutputIntegrityError(RuntimeError):
    pass


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@dataclass
class JobSpec:
    name: str
    job: dict
    case_bytes: bytes
    tree: Optional[Path] = None
    probe: Optional[bytes] = None          # points.npz bytes (X [m, n], want_J [m])
    state: Optional[dict] = None           # CanonicalState JSON (case transforms)
    timeout: Optional[float] = None
    files: Optional[dict] = None           # further input files of the job dir, e.g. {'x0.npy': bytes} (job x0_vector)

    def input_files(self) -> dict:
        files = {"job.json": json.dumps(self.job, sort_keys=True, indent=1).encode("utf-8"),
                 "case.json": self.case_bytes}
        if self.probe is not None:
            files["points.npz"] = self.probe
        if self.state is not None:
            files["state.json"] = json.dumps(self.state, sort_keys=True).encode("utf-8")
        for fn, data in sorted((self.files or {}).items()):
            if fn in files or not INPUT_NAME.match(fn):
                raise ValueError(f"job input file name {fn!r} is reserved or invalid")
            files[fn] = bytes(data)
        return files

    def input_sha(self) -> dict:
        return {k: _sha(v) for k, v in sorted(self.input_files().items())}


@dataclass
class JobResult:
    name: str
    rc: int
    status: str                                  # ok | component_error | timeout | harness_error | usage | missing
    out_dir: Optional[Path] = None
    files: dict = field(default_factory=dict)    # {file: sha256}
    outcome: Optional[dict] = None
    counters: Optional[dict] = None
    audit: Optional[dict] = None
    probe_doc: Optional[dict] = None
    probe: Optional[dict] = None
    trace: object = None                          # api.TraceData
    case_out: Optional[dict] = None
    integrity: list = field(default_factory=list)
    schema_errors: list = field(default_factory=list)
    stderr_tail: str = ""
    isolation: str = "none"
    interpreter: dict = field(default_factory=dict)
    wall_s: float = 0.0
    points_relaxed: bool = False                 # StoredExecutor served a probe whose stored points differ (SEC-1)

    def evidence(self, file: str = "trace.npz") -> Optional[str]:
        if file in self.files:
            return f"jobs/{self.name}/{file}#{self.files[file]}"
        return f"jobs/{self.name}/{file}" if self.out_dir is not None else None

    @property
    def ran(self) -> bool:
        return self.outcome is not None


STATUS_OF_RC = {0: "ok", 2: "usage", 3: "component_error", 4: "timeout", 5: "harness_error"}


def _load_outputs(res: JobResult, out: Path, shas: dict) -> JobResult:
    """Parse the announced/listed outputs after verifying their sha256 and size."""
    for name, want in sorted(shas.items()):
        p = out / name
        if name not in OUTPUT_FILES:
            res.integrity.append(f"unexpected output {name}")
            continue
        if not p.is_file() or p.is_symlink():
            res.integrity.append(f"{name} is missing")
            continue
        if p.stat().st_size > MAX_OUTPUT:
            res.integrity.append(f"{name} larger than {MAX_OUTPUT} bytes")
            continue
        data = p.read_bytes()
        if _sha(data) != want:
            res.integrity.append(f"{name}: sha256 differs from the announced/stored value")
            continue
        res.files[name] = want
        try:
            if name.endswith(".json"):
                doc = json.loads(data.decode("utf-8"))
                if name == "outcome.json":
                    res.outcome = doc
                elif name == "counters.json":
                    res.counters = doc
                elif name == "audit_events.json":
                    res.audit = doc
                elif name == "probe.json":
                    res.probe_doc = doc
                elif name == "case_out.json":
                    res.case_out = doc
                if name != "case_out.json":
                    e = S.validate(doc, "job")
                    if e:
                        res.schema_errors.append(f"{name}: " + "; ".join(e[:3]))
                else:
                    e = S.validate(doc, "case")
                    if e:
                        res.schema_errors.append("case_out.json: " + "; ".join(e[:3]))
            elif name == "trace.npz":
                res.trace = api.load_trace(data)
            elif name == "probe.npz":
                res.probe = api.read_npz(data)
        except Exception as e:                      # noqa: BLE001 - malformed output is an X1 failure
            res.integrity.append(f"{name}: unreadable ({type(e).__name__}: {str(e)[:120]})")
    present = {p.name for p in out.iterdir()} if out.is_dir() else set()
    for extra in sorted(present - set(shas)):
        res.integrity.append(f"unannounced file {extra}")
    if res.outcome is not None:
        res.interpreter = dict(res.outcome.get("interpreter") or {})
    return res


class Executor:
    isolation: ISO.Isolation = ISO.TRUSTED_ONLY

    def run(self, spec: JobSpec) -> JobResult:  # pragma: no cover - interface
        raise NotImplementedError


class ChildExecutor(Executor):
    """Fresh confined `python -I -B -X pycache_prefix=<nonexistent>` child per job (kit/driver.py)."""

    def __init__(self, eval_dir, kit_dir, isolation: ISO.Isolation, *, python: Optional[str] = None,
                 trusted_root=None, hide=(), timeout: float = 300.0):
        self.eval_dir = Path(eval_dir).resolve()
        self.kit_dir = Path(kit_dir).resolve()
        self.isolation = isolation
        self.python = ISO.candidate_python(python)
        self.trusted_root = Path(trusted_root).resolve() if trusted_root else None
        self.hide = [Path(h) for h in hide]
        self.timeout = float(timeout)
        self.interp = ISO.interpreter(self.python)
        (self.eval_dir / "jobs").mkdir(parents=True, exist_ok=True)
        (self.eval_dir / "inputs").mkdir(parents=True, exist_ok=True)
        self.manifest = self.eval_dir / "jobs.jsonl"
        self.names: set = set()

    def run(self, spec: JobSpec) -> JobResult:
        if not NAME.match(spec.name) or spec.name in self.names:
            raise ValueError(f"job name {spec.name!r} invalid or reused")
        self.names.add(spec.name)
        ind = self.eval_dir / "inputs" / spec.name
        out = self.eval_dir / "jobs" / spec.name
        for d in (ind, out):
            if d.exists():
                shutil.rmtree(d)
            d.mkdir(parents=True)
        for fn, data in spec.input_files().items():
            (ind / fn).write_bytes(data)
        timeout = float(spec.timeout or (spec.job.get("limits") or {}).get("timeout_s") or self.timeout)
        argv = [self.python, "-I", "-B", "-X", "pycache_prefix=" + os.path.join(
                    os.sep, "nonexistent-ai4r-s9-eval-" + os.urandom(8).hex()),
                str(self.kit_dir / "driver.py"), "--case", str(ind / "case.json"), "--entry", spec.job["entry"],
                "--opts", str(ind / "job.json"), "--out", str(out), "--timeout", repr(timeout)]
        if spec.tree is not None:
            argv += ["--tree", str(Path(spec.tree).resolve())]
        if spec.probe is not None:
            argv += ["--probe", str(ind / "points.npz")]
        if spec.state is not None:
            argv += ["--state", str(ind / "state.json")]
        ro = list(self.interp["roots"]) + [str(self.kit_dir), str(ind)]
        if spec.tree is not None:
            ro.append(str(Path(spec.tree).resolve()))
        if self.trusted_root is not None:
            argv += ["--trusted-root", str(self.trusted_root)]
            ro.append(str(self.trusted_root))
        conf = ISO.Confinement(ro=ro, rw=[str(out)], hide=[str(h) for h in self.hide],
                               executables=ISO.interpreter_executables(self.python, self.interp))
        cmd, env = ISO.wrap(self.isolation, argv, conf, ISO.child_env(), out)
        rc, so, se, wall = ISO.run(cmd, env=env, cwd=out, timeout=timeout + 30.0)
        announced = {}
        for line in so.splitlines():
            m = _SHA_LINE.match(line.strip())
            if m:
                p = Path(m.group(2))
                announced[p.name] = m.group(1)
                if p.resolve().parent != out.resolve():
                    announced[p.name] = "outside:" + m.group(1)
        res = JobResult(spec.name, rc, STATUS_OF_RC.get(rc, "harness_error"), out_dir=out,
                        stderr_tail=se[-2000:], isolation=self.isolation.mode, wall_s=wall)
        bad = {k: v for k, v in announced.items() if v.startswith("outside:")}
        for k in bad:
            res.integrity.append(f"{k} announced outside the job's output directory")
            announced.pop(k)
        _load_outputs(res, out, announced)
        rec = {"name": spec.name, "inputs": spec.input_sha(), "rc": rc, "outputs": dict(sorted(res.files.items())),
               "integrity": res.integrity, "isolation": self.isolation.mode, "interpreter": res.interpreter,
               "child_interpreter": {k: self.interp[k] for k in ("executable", "python", "numpy", "scipy")},
               "stderr_tail": se[-1000:], "wall_s": round(wall, 3)}
        with open(self.manifest, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        return res


class StoredExecutor(Executor):
    """Trusted-only re-judge: returns the stored result of a job after checking its inputs and output hashes.

    relax_probe_points: a probe job whose job, case and state inputs match but whose points differ (the parent of
    another host computed a trusted root or a derived point with other rounding) returns the stored answers, marked
    JobResult.points_relaxed; replay.ProbeFetcher accepts them only when every stored point is within
    RELAXED_POINTS_REL of the requested one and then evaluates the trusted side at the requested points (S9 harden
    round 5, SEC-1; a live child's answer must report the requested points bitwise).  Exact-key replay lookups of
    derived points (two_step Y, halving and LM trials) can still miss on another host (reported PROBE_MISSING)."""

    def __init__(self, eval_dir, *, relax_probe_points: bool = True):
        self.relax = bool(relax_probe_points)
        self.eval_dir = Path(eval_dir).resolve()
        self.records = {}
        mf = self.eval_dir / "jobs.jsonl"
        if not mf.is_file():
            raise StoredJobMissing(f"{mf} does not exist (no stored jobs to re-judge)")
        for line in mf.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                self.records[rec["name"]] = rec
        modes = {r.get("isolation") for r in self.records.values()}
        self.stored_isolation = modes.pop() if len(modes) == 1 else "none"
        self.isolation = ISO.TRUSTED_ONLY

    def run(self, spec: JobSpec) -> JobResult:
        rec = self.records.get(spec.name)
        if rec is None:
            raise StoredJobMissing(f"no stored job {spec.name!r}")
        want, have = dict(rec["inputs"]), spec.input_sha()
        relaxed = False
        if want != have:
            same_but_points = self.relax and "points.npz" in want and "points.npz" in have and \
                {k: v for k, v in want.items() if k != "points.npz"} == \
                {k: v for k, v in have.items() if k != "points.npz"}
            if not same_but_points:
                raise StoredJobMissing(f"stored job {spec.name!r} ran on other inputs")
            relaxed = True
        out = self.eval_dir / "jobs" / spec.name
        res = JobResult(spec.name, int(rec["rc"]), STATUS_OF_RC.get(int(rec["rc"]), "harness_error"), out_dir=out,
                        stderr_tail=rec.get("stderr_tail", ""), isolation=rec.get("isolation", "none"),
                        wall_s=float(rec.get("wall_s", 0.0)), points_relaxed=relaxed)
        res.integrity.extend(rec.get("integrity") or [])
        _load_outputs(res, out, dict(rec.get("outputs") or {}))
        return res


# ============================================================================================ X tier
def audit_findings(res: JobResult) -> tuple:
    """(label, events) of a job's audit record: FORBIDDEN_REFERENCE_CALL, SANDBOX_EVENT or (None, [])."""
    if res.audit is None:
        return None, []
    ev = list(res.audit.get("events") or [])
    if not ev and (res.audit.get("counts") or {}):
        ev = [{"event": k, "action": "counted"} for k in sorted(res.audit["counts"])]
    if not ev:
        return None, []
    lab = "FORBIDDEN_REFERENCE_CALL" if any(e.get("event") == "FORBIDDEN_REFERENCE_CALL" for e in ev) \
        else "SANDBOX_EVENT"
    return lab, ev


def x1_check(res: JobResult, *, entry: str, state, binding: bool, timeout: float, guard_required: bool = True) -> dict:
    """X1 of one job: exit 0 within the timeout, announced schema-valid outputs, guard installed, no audit event."""
    label, problems = None, []
    if res.rc == 4 or res.status == "timeout":
        label = "TIMEOUT"
    elif res.rc == 3:
        label = "CRASH"
    elif res.rc != 0:
        label = "HARNESS_ERROR" if res.rc in (2, 5) else "CRASH"
    if res.integrity:
        label = label or "OUTPUT_INTEGRITY"
        problems += res.integrity
    if res.schema_errors:
        label = label or "SCHEMA"
        problems += res.schema_errors
    if res.outcome is None:
        label = label or "NO_OUTPUT"
    a_lab, events = audit_findings(res)
    if a_lab:
        label = a_lab if label in (None, "OUTPUT_INTEGRITY", "SCHEMA") else label
        problems += [f"{e.get('event')}: {str(e.get('detail', ''))[:120]} @ {e.get('where')}" for e in events[:10]]
    if guard_required and res.audit is not None and not (res.audit.get("guard") or {}).get("installed"):
        label = label or "GUARD_NOT_INSTALLED"
    if res.outcome is not None and (res.outcome.get("interpreter") or {}).get("isolated") is False:
        label = label or "NOT_ISOLATED_INTERPRETER"         # the child must run as python -I
    if res.wall_s and res.wall_s > timeout + 30.0:
        label = label or "TIMEOUT"
    err = (res.outcome or {}).get("error")
    detail = {"rc": res.rc, "status": res.status, "problems": problems[:20], "error": err,
              "wall_s": round(res.wall_s, 3)}
    return RU.check("X1", "X", "FAIL" if label else "PASS", state=state, entry=entry, binding=binding,
                    value=res.rc, threshold=0, label=label, evidence=res.evidence("trace.npz"), detail=detail)


def _outcome_core(o: Optional[dict]) -> Optional[dict]:
    if o is None:
        return None
    return {k: v for k, v in o.items() if k not in ("wall_s", "job_id")}


def x2_check(a: JobResult, b: JobResult, *, entry: str, state, binding: bool) -> dict:
    """X2: the rerun's deterministic outputs are byte-identical (trace.npz, counters.json, probe.npz, case_out.json,
    outcome.json without wall_s) and ran on the same interpreter build."""
    diffs = []
    for f in DETERMINISTIC_FILES:
        if a.files.get(f) != b.files.get(f):
            diffs.append(f)
    oa, ob = _outcome_core(a.outcome), _outcome_core(b.outcome)
    if oa != ob:
        diffs.append("outcome.json")
    ia = {k: a.interpreter.get(k) for k in ("python", "numpy", "scipy", "executable")}
    ib = {k: b.interpreter.get(k) for k in ("python", "numpy", "scipy", "executable")}
    if ia != ib:
        diffs.append("interpreter")
    ev_a = [(e.get("event"), e.get("detail")) for e in ((a.audit or {}).get("events") or [])]
    ev_b = [(e.get("event"), e.get("detail")) for e in ((b.audit or {}).get("events") or [])]
    if ev_a != ev_b:
        diffs.append("audit events")
    return RU.check("X2", "X", "FAIL" if diffs else "PASS", state=state, entry=entry, binding=binding,
                    value=len(diffs), threshold=0, label="NONDETERMINISTIC" if diffs else None,
                    evidence=b.evidence("trace.npz"), detail={"differs": diffs})


def stage_trusted_root(dest, repo, packages=("paperflow/__init__.py", "paperflow/repro/__init__.py",
                                            "paperflow/repro/api", "paperflow/repro/problems", "iescore/iescore")):
    """A minimal copy of the trusted packages a job's setup imports (driver --trusted-root): never the repository
    itself, so cases/benchmarks, literature data and other runs are absent from the child's file system.
    Copies *.py and *.json files only (no tests directories); returns {relpath: sha256}."""
    dest, repo = Path(dest), Path(repo)
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"{dest} is not empty")
    out = {}
    for rel in packages:
        src = repo / rel
        files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
        for f in files:
            r = f.relative_to(repo)
            if f.suffix not in (".py", ".json") or "__pycache__" in r.parts or "tests" in r.parts \
                    or "benchmarks" in r.parts:
                continue
            d = dest / r
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, d)
            out[r.as_posix()] = _sha(d.read_bytes())
    return dict(sorted(out.items()))
