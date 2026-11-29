"""The two-phase evaluation of one frozen round (R6), the reveal (R7), IES134 transfer judging (R8) and the
trusted-only re-judge (R10).

    res = evaluate_round(inp, eval_dir, executor)                 checks.jsonl + verdict.json (no R tier)
    res = evaluate_round(inp, eval_dir, HybridExecutor(...), reveal=Reveal(result_dir, loader))
                                                                  R tier + L3 corners; result/verdict.json
    res = rejudge(inp, eval_dir)                                  StoredExecutor: no candidate code runs
    res.verdict, res.verdict_bytes, res.checks, res.results

Phase 1 (untrusted): every matrix entry of the target runs twice in fresh confined children (execute.py); probe
jobs give the frozen formulation's F/J at points the parent chooses; metamorphic and corner cases run once.
Phase 2 (trusted): this process, which never imports candidate code, recomputes every binding leaf from the
children's outputs with the TrustedPack (pack.py): P, S, X, J, XM, T, SILENT, AGREE, F1-F5, M, L, R.
Before anything runs, the pins (policy, card, ledger, kit, evaluator, cases) are compared with `inp.pins` and the
staged kit with its SHA256SUMS; a mismatch raises IntegrityError (CLI exit 3).
"""
from __future__ import annotations

import hashlib
import json
import math
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Optional

import numpy as np

from .. import api
from ..kit import kit_sha256, verify_kit
from . import agree as AG
from . import claims as CL
from . import execute as EX
from . import formcheck as FC
from . import jobs as JB
from . import ledgercheck as LC
from . import metamorphic as MM
from . import physics as PH
from . import protocol as PR
from . import published as PB
from . import replay as RP
from . import rules as RU
from . import similarity as SIM
from . import static as ST
from . import structure as SR
from . import trace as TR
from . import verdict as VD
from . import xmodel as XMOD
from .pack import PackHookMissing, TrustedPack


def _call_opt(fn, *args, **optional):
    """fn(*args, **the optional keywords fn accepts) (INTEG: pack hooks may take extra context, e.g. Liu's
    layout_vector(case_doc=) and state_of(cand_state=); hooks without them are called with the positional args)."""
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args)
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return fn(*args, **optional)
    return fn(*args, **{k: v for k, v in optional.items() if k in params})


class IntegrityError(RuntimeError):
    """A pinned input or the staged kit differs from its registration: the evaluator refuses to run."""


@dataclass
class EvalInputs:
    paper_id: str
    run_id: str
    round: int
    target: str
    policy: dict
    policy_bytes: bytes
    card: dict
    card_bytes: bytes
    ledger: dict
    ledger_bytes: bytes
    cases: dict                                  # {case_ref: case bytes} (pristine)
    tree: Path                                   # frozen methods/<paper_id>
    kit_dir: Path                                # pristine staged kit
    pack: TrustedPack
    protocol: Optional[dict] = None
    work_dir: Optional[Path] = None
    pristine_manifest: Optional[dict] = None
    reported_values: tuple = ()
    seeds: Optional[bytes] = None
    capability: str = "none"
    assumption_set: str = "A0"
    source_values: Optional[dict] = None
    exec_override: Optional[str] = None
    pins: Optional[dict] = None
    original_verdict: Optional[dict] = None      # ies134 target: the original verdict of the same digest
    method_defect: bool = False
    frozen_dir: Optional[Path] = None            # frozen/r<k> (FREEZE.json, SHA256SUMS); None: derived from `tree`


@dataclass
class Reveal:
    result_dir: Path
    loader: Optional[Callable] = None
    env: Optional[Mapping] = None
    rejudge: bool = False          # re-read the values of a completed reveal (trusted-only re-judge)


@dataclass
class EvalResult:
    verdict: dict
    verdict_bytes: bytes
    checks: list
    results: dict
    claims: list = field(default_factory=list)
    root_values: list = field(default_factory=list)


class HybridExecutor(EX.Executor):
    """Stored results for jobs that already ran (hash-verified), fresh children for new ones (reveal corners)."""

    def __init__(self, stored: EX.StoredExecutor, child: EX.ChildExecutor):
        self.stored, self.child = stored, child
        self.isolation = child.isolation
        self.child.names |= set(stored.records)

    def run(self, spec):
        if spec.name in self.stored.records:
            return self.stored.run(spec)
        self.child.names.discard(spec.name)
        return self.child.run(spec)


# ============================================================================================ digests
def evaluator_files() -> list:
    return sorted(p for p in Path(__file__).resolve().parent.glob("*.py"))


def evaluator_sha256() -> str:
    lines = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  eval/{p.name}\n" for p in evaluator_files())
    return hashlib.sha256(lines.encode()).hexdigest()


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _jnum(v):
    """A JSON-safe number (non-finite values as strings)."""
    v = float(v)
    return v if math.isfinite(v) else str(v)


def host_info() -> dict:
    import scipy
    return {"name": platform.node() or "unknown", "platform": sys.platform, "python": platform.python_version(),
            "numpy": np.__version__, "scipy": scipy.__version__}


def actual_pins(inp: EvalInputs) -> dict:
    return {"policy_sha256": _sha(inp.policy_bytes), "card_sha256": _sha(inp.card_bytes),
            "ledger_sha256": _sha(inp.ledger_bytes), "kit_sha256": kit_sha256(inp.kit_dir),
            "evaluator_sha256": evaluator_sha256(),
            "cases": {ref: _sha(b) for ref, b in sorted(inp.cases.items())}}


def frozen_dir_of(inp: EvalInputs) -> Optional[Path]:
    """frozen/r<k> of the evaluated tree: inp.frozen_dir, else the tree's grandparent when the tree sits at
    <round>/methods/<paper_id> next to a FREEZE.json or SHA256SUMS (the CLI's layout); None for a bare tree (the API
    tests' fixture trees)."""
    if inp.frozen_dir is not None:
        return Path(inp.frozen_dir)
    tree = Path(inp.tree)
    fz = tree.parent.parent
    if tree.parent.name == "methods" and ((fz / "FREEZE.json").exists() or (fz / "SHA256SUMS").exists()):
        return fz
    return None


def sums_text_of(tree, paper_id: str) -> bytes:
    """The SHA256SUMS text a freeze of `tree` writes: sorted '<sha256>  methods/<paper_id>/<rel>' lines, LF, bytes
    (runner/freeze.sums_text over eval/jobs.tree_manifest)."""
    man = JB.tree_manifest(tree)
    return "".join(f"{h}  methods/{paper_id}/{rel}\n" for rel, h in sorted(man.items())).encode("utf-8")


def candidate_identity(inp: EvalInputs) -> dict:
    """{candidate_digest, tree_digest, frozen} of the evaluated tree (S9 harden round 2, Q6; interface REPAIR2-AB P4).
    candidate_digest = sha256(SHA256SUMS), the frozen round's identity in FREEZE.json; tree_digest = jobs.tree_digest
    (the same lines without the 'methods/<paper_id>/' prefix).  For a frozen round the evaluator recomputes
    sha256(SHA256SUMS), requires FREEZE.json candidate_digest to equal it and SHA256SUMS to list exactly the evaluated
    tree's files, else IntegrityError (CLI exit 3).  A bare tree gets the digest a freeze of it would record."""
    tree = Path(inp.tree)
    td = JB.tree_digest(tree)
    fz = frozen_dir_of(inp)
    if fz is None:
        return {"candidate_digest": _sha(sums_text_of(tree, inp.paper_id)), "tree_digest": td, "frozen": None}
    rec_p, sums_p = fz / "FREEZE.json", fz / "SHA256SUMS"
    for q in (rec_p, sums_p):
        if q.is_symlink() or not q.is_file():
            raise IntegrityError(f"frozen round {fz.name}: {q.name} is missing or not a regular file")
    sums = sums_p.read_bytes()
    cd = _sha(sums)
    try:
        rec = json.loads(rec_p.read_bytes().decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise IntegrityError(f"frozen round {fz.name}: FREEZE.json is not readable JSON ({type(e).__name__})") \
            from None
    have = rec.get("candidate_digest") if isinstance(rec, Mapping) else None
    if have != cd:
        raise IntegrityError(f"frozen round {fz.name}: FREEZE.json candidate_digest {str(have)[:16]} is not "
                             f"sha256(SHA256SUMS) {cd[:16]}")
    if sums != sums_text_of(tree, inp.paper_id):
        raise IntegrityError(f"frozen round {fz.name}: SHA256SUMS does not list exactly the evaluated tree's files")
    return {"candidate_digest": cd, "tree_digest": td, "frozen": fz.name}


def check_pins(inp: EvalInputs) -> dict:
    from .. import schema as S
    for doc, name in ((inp.policy, "policy"), (inp.ledger, "ledger")):
        errs = S.validate(doc, name)
        if errs:
            raise IntegrityError(f"{name} does not validate: {errs[:3]}")
    if inp.policy.get("paper_id") != inp.paper_id:
        raise IntegrityError("policy paper_id differs from the run's paper")
    act = actual_pins(inp)
    bad = verify_kit(inp.kit_dir)
    if bad:
        raise IntegrityError(f"staged kit differs from its SHA256SUMS: {bad[:5]}")
    for k, want in (inp.pins or {}).items():
        have = act.get(k)
        if k == "cases":
            for ref, h in (want or {}).items():
                if act["cases"].get(ref) != h:
                    raise IntegrityError(f"case {ref} differs from its pin")
        elif k == "files":                       # e.g. {"iesresults/adapters/barry_liu2016.py": sha256}
            for rel, h in (want or {}).items():
                p = AG.REPO / rel
                if not p.is_file() or _sha(p.read_bytes()) != h:
                    raise IntegrityError(f"pinned file {rel} is missing or changed")
        elif want is not None and have != want:
            raise IntegrityError(f"{k} {have} != pinned {want}")
    for name, pin in ((inp.policy.get("pins") or {}).items()):
        if not pin.get("sha256"):
            continue
        cands = [AG.REPO / pin["path"], AG.REPO / "paperflow" / "repro" / pin["path"]]
        f = next((c for c in cands if c.is_file()), None)
        if f is None or _sha(f.read_bytes()) != pin["sha256"]:
            raise IntegrityError(f"policy pin {name} ({pin['path']}) is missing or changed")
    return act


# ============================================================================================ entry analysis
def _state_rec(policy, sid):
    for s in policy.get("states") or []:
        if s["id"] == sid:
            return s
    raise KeyError(f"state {sid} is not registered")


def _card_comp(card, cid):
    for c in (card or {}).get("components") or []:
        if c["id"] == cid:
            return c
    return {}


def candidate_state(outcome: Optional[Mapping]):
    """The candidate's own CanonicalState of its returned x (outcome.state), or None; it only informs the temperature
    basis of the maps between the candidate's unknowns and trusted states."""
    try:
        if (outcome or {}).get("state"):
            return api.CanonicalState.from_json(outcome["state"])
    except Exception:  # noqa: BLE001
        return None
    return None


def nonfinite_stop_iterate(outcome: Optional[Mapping], X, tab) -> Optional[int]:
    """The index of the last recorded iterate of a run that stopped non-converged with stop_reason 'nonfinite' when
    the probed F there is not finite (or the probe raised there), else None (S9 harden round 5, FP-5).  api.library
    records an iterate, then finds its F non-finite at the next convergence check and stops 'nonfinite': that iterate
    is the honest failure to converge itself (evaluate._tail: never a physics failure), so XM.path counts it under
    nonfinite_iterates, J.path skips it and J takes the last iterate with a finite F as its 'final' base.  Never the
    registered start (index 0): F1 / J / XM.path at X[0] stay binding; every other iterate keeps round 4's C2b."""
    o = outcome or {}
    X = np.asarray(X, dtype=float)
    if o.get("converged") is True or o.get("stop_reason") != "nonfinite" or X.ndim != 2 or X.shape[0] < 2:
        return None
    x = X[-1]
    if not np.all(np.isfinite(x)):
        return None                              # a non-finite iterate is counted as such already
    try:
        f = np.asarray(tab.residual(x), dtype=float) if tab.has(x, "F") else None
    except Exception:  # noqa: BLE001 - no F at the iterate: as a probe that raised there
        f = None
    if f is None or not np.all(np.isfinite(f)):
        return int(X.shape[0] - 1)
    return None


def last_finite_iterate(X, tab, *, before: int) -> Optional[int]:
    """The largest index < before of a recorded iterate whose probed F is finite (None if there is none)."""
    X = np.asarray(X, dtype=float)
    for j in range(min(int(before), X.shape[0]) - 1, -1, -1):
        x = X[j]
        if not np.all(np.isfinite(x)) or not tab.has(x, "F"):
            continue
        try:
            if np.all(np.isfinite(np.asarray(tab.residual(x), dtype=float))):
                return j
        except Exception:  # noqa: BLE001
            continue
    return None


def expand_sweeps(entries) -> list:
    out = []
    for e in entries:
        sw = e.get("sweep")
        if not sw:
            out.append(dict(e, sweep_value=None, base_id=e["id"]))
            continue
        for i, v in enumerate(sw.get("values") or []):
            sub = dict(e, id=f"{e['id']}.s{i}"[:64], sweep_value=v, base_id=e["id"], sweep_axis=sw["axis"])
            out.append(sub)
    return out


@dataclass
class Analysis:
    entry: dict
    name: str
    job: dict
    case_doc: dict
    r1: object = None
    r2: object = None
    checks: list = field(default_factory=list)
    state: object = None
    ref_state: object = None
    layout: object = None
    x_root: object = None
    x_star: object = None
    td: object = None
    outcome: Optional[dict] = None
    family: Optional[str] = None
    params: dict = field(default_factory=dict)
    values: Optional[list] = None
    evaluable: bool = False
    probe_doc: Optional[dict] = None
    fetch: object = None
    tab: object = None
    eq_blocks: object = None
    ref_doc: Optional[dict] = None
    inner: Optional[int] = None                  # trusted inner iterations of a coordinator replay (C1 inner_total)
    x0_vec: object = None                        # an injected start vector (job x0_vector, interface I3)
    start_pinned: bool = True                    # False: a formulation start only the candidate reported (no hook)
    next_move: Optional[float] = None            # coordinator: trusted ||G(x_K) - x_K|| (SILENT, MATH-8)
    ref_error: Optional[dict] = None             # pack.reference raised: {exception, message} (MATH-10)
    ref_unavailable: Optional[dict] = None       # ies134 target: the M2 reference raised or did not converge (C3)
    physics_pinned: Optional[bool] = None        # formulation: XM.path and J.path passed (rounds 3 and 4, SEC-1)
    path_fit: Optional[dict] = None              # the passed XM.path fit (models J.path differentiates)
    cand_state: object = None                    # the candidate's own canonical state of its returned x
    x_out: object = None                         # the returned x (the pair that fixes the temperature basis)
    excused_iterate: Optional[int] = None        # FP-5: the last iterate of a 'nonfinite' stop (its F is not finite)
    sweep: Optional[dict] = None                 # SEC-2: {rule, layout} of a sweep start delivered as x0_vector

    def status(self, leaf_prefix: str) -> Optional[bool]:
        cs = [c for c in self.checks if c["id"] == leaf_prefix or c["id"].startswith(leaf_prefix + ".")]
        cs = [c for c in cs if c["status"] in ("PASS", "FAIL")]
        if not cs:
            return None
        return all(c["status"] == "PASS" for c in cs)


class Evaluation:
    def __init__(self, inp: EvalInputs, eval_dir, executor: EX.Executor):
        self.inp = inp
        self.eval_dir = Path(eval_dir)
        self.ex = executor
        self.policy = inp.policy
        self.pack = inp.pack
        self.tol_map = AG.tier_a_tolerances(self.policy)
        self._tol_state: dict = {}
        self.case_docs = {ref: json.loads(b.decode("utf-8")) for ref, b in inp.cases.items()}
        self.root_values: list = []
        self.job_modes: set = set()
        self.accessed: set = set()
        self.defaulted: set = set()              # interface I1: keys a job received a default for
        self.defaults_unknown: set = set()       # jobs whose outcome lacks defaulted_params (kit records them)
        self.kit_records_defaults = kit_records_defaults(inp.kit_dir)
        self._orig_by_lid: Optional[dict] = None
        self._orig_keys: set = set()

    def note_outcome(self, name: str, res, case_doc: Optional[Mapping] = None) -> None:
        """Parameter reads of one job's outcome for L1 (accessed_params, defaulted_params).  case_doc: the case the
        job read; a key it lists with a ledger id that the original cases list under another key (an M2 relabelled
        id, e.g. heat.pipe[p700].length) is recorded under the original key of that ledger id (S9 harden REPAIR-C,
        finding MATH-6: L1 checks reads against the original cases); any other key is recorded as read."""
        o = getattr(res, "outcome", None)
        if not o:
            return
        self.accessed |= self.original_keys(o.get("accessed_params") or [], case_doc)
        if "defaulted_params" in o:
            self.defaulted |= {str(k) for k in (o.get("defaulted_params") or [])}
        elif self.kit_records_defaults:
            self.defaults_unknown.add(name)

    def original_keys(self, keys, case_doc: Optional[Mapping] = None) -> set:
        keys = {str(k) for k in keys}
        if case_doc is None:
            return keys
        if self._orig_by_lid is None:
            self._orig_by_lid, self._orig_keys = {}, set()
            for doc in self.case_docs.values():
                for prm in doc.get("params") or []:
                    if isinstance(prm, Mapping) and prm.get("ledger_id") is not None:
                        self._orig_by_lid.setdefault(prm["ledger_id"], prm.get("key"))
                        self._orig_keys.add(prm.get("key"))
        own = {prm.get("key"): prm.get("ledger_id") for prm in case_doc.get("params") or [] if isinstance(prm, Mapping)}
        out = set()
        for k in keys:
            lid = own.get(k)
            if k not in self._orig_keys and lid is not None and lid in self._orig_by_lid:
                out.add(str(self._orig_by_lid[lid]))
            else:
                out.add(k)
        return out

    def tol_for(self, state_id) -> dict:
        if state_id not in self._tol_state:
            self._tol_state[state_id] = AG.tier_a_tolerances(self.policy, state_id)
        return self._tol_state[state_id]

    # ------------------------------------------------------------------ jobs
    def case_of(self, state_id):
        ref = _state_rec(self.policy, state_id)["case_ref"]
        if ref not in self.inp.cases:
            raise KeyError(f"case {ref} of state {state_id} was not provided")
        return ref, self.case_docs[ref], self.inp.cases[ref]

    def job_for(self, e, case_doc, case_ref, case_bytes, manifest) -> dict:
        pc = (self.policy.get("components") or {}).get(e["component"]) or {}
        spec = {}
        if self.pack.has("job_spec"):
            spec = dict(self.pack.job_spec(e, pc, case_doc, self.policy) or {})
        ax, v = e.get("sweep_axis"), e.get("sweep_value")
        if ax == "x0_scale" and pc.get("kind") != "formulation":
            # S9 harden round 3 (MATH-1): a formulation's sweep start reaches it as job x0_vector (sweep_start), so its
            # own x0 is only asked for the entry's start rule; schemes keep the trusted problem's 'scaled:<k>'
            spec["x0_rule"] = f"scaled:{float(v):g}"
        elif ax == "start":
            spec["x0_rule"] = str(v)
        elif ax == "tolerance":
            spec["solve_opts"] = {**(spec.get("solve_opts") or {}), "tol": float(v)}
        return JB.build_job(policy=self.policy, entry=e, card=self.inp.card, ledger=self.inp.ledger,
                            manifest=manifest, case_doc=case_doc, case_ref=case_ref, spec=spec,
                            job_id=f"{self.inp.paper_id}-{e['id']}", case_sha256=_sha(case_bytes))

    def tree_for(self, job):
        return None if job["component"]["entry"].startswith("library:") else self.inp.tree

    def sweep_start(self, e, job, case_doc, case_bytes) -> tuple:
        """(x0 vector, files, record) of an x0_scale sweep sub-entry of a formulation (S9 harden round 3, MATH-1): the
        registered start 'scaled:<v>' (pack.formulation_start: S0 with every pipe flow times v, in the candidate's own
        layout and temperature basis) delivered as job x0_vector (interface I3, as M3), so the candidate's x0 is only
        asked for the entry's start rule.  The layout and the candidate's own flat start come from one probe job per
        sweep ('<base id>.start.probe1', no points).  (None, None, {error}) when the start cannot be built: the
        sub-entry then runs on its rule and F1 judges the start (START_NOT_REGISTERED)."""
        base = e.get("base_id", e["id"])
        cache = self.__dict__.setdefault("_sweep_layouts", {})
        if base not in cache:
            fetch = RP.ProbeFetcher(self.ex, job, case_bytes, self.tree_for(job), prefix=f"{base}.start")
            try:
                z, doc = fetch(np.zeros((0, 0)), np.zeros(0, dtype=bool))
                layout = api.Layout.from_json(doc["layout"])
                key = "x0__" + "".join(ch if (ch.isalnum() or ch in "_.-") else "_" for ch in job["x0_rule"])
                x0f = np.asarray(z[key], dtype=float).reshape(-1) if key in z else None
                cache[base] = (layout, x0f, None)
            except Exception as ex_:  # noqa: BLE001 - no layout: the sub-entries run on their rule
                cache[base] = (None, None, f"{type(ex_).__name__}: {str(ex_)[:200]}")
            for pr in fetch.results:
                self.note_outcome(pr.name, pr, case_doc)
        layout, x0f, err = cache[base]
        rule = f"scaled:{float(e['sweep_value']):g}"
        if layout is None:
            return None, None, {"error": err, "rule": rule}
        if not self.pack.has("formulation_start"):
            return None, None, {"error": "PACK_HOOK_MISSING:formulation_start", "rule": rule}
        try:
            x0v = np.asarray(_call_opt(self.pack.formulation_start, job["component"]["id"], layout, case_doc, rule,
                                       x0=x0f), dtype=float).reshape(-1)
        except Exception as ex_:  # noqa: BLE001 - the layout holds unknowns the registered start does not define
            return None, None, {"error": f"{type(ex_).__name__}: {str(ex_)[:200]}", "rule": rule}
        # S9 harden round 5 (SEC-2): the record carries the probe's layout, so F1 can require the run's own layout to
        # be the same and re-derive the start from the run's own final pair (_formulation_start)
        return x0v, {MM.X0_VECTOR_FILE: MM.npy_bytes(x0v)}, {"source": "x0_vector", "rule": rule,
                                                             "layout": layout.to_json()}

    # ------------------------------------------------------------------ analysis of one run
    def analyse(self, e, name, job, case_doc, case_bytes, *, rerun: bool, ref_case=None, files=None,
                x0_vec=None, sweep: Optional[Mapping] = None) -> Analysis:
        """files: extra input files of the job ({name: bytes}, e.g. the x0_vector .npy); x0_vec: that start vector
        (F1 compares the trace's start with it instead of the rule start); sweep: the sweep_start record of that
        vector ({rule, layout}; F1 re-derives it, SEC-2)."""
        A = Analysis(e, name, job, case_doc)
        A.x0_vec = None if x0_vec is None else np.asarray(x0_vec, dtype=float)
        A.sweep = dict(sweep) if (sweep is not None and x0_vec is not None) else None
        binding, state = bool(e.get("binding", True)), e["state"]
        tree = self.tree_for(job)
        A.r1 = self.ex.run(EX.JobSpec(name, job, case_bytes, tree, files=files))
        self.job_modes.add(A.r1.isolation)
        x1 = EX.x1_check(A.r1, entry=name, state=state, binding=binding,
                         timeout=float(job["limits"]["timeout_s"]))
        if rerun:
            A.r2 = self.ex.run(EX.JobSpec(name + ".rerun", job, case_bytes, tree, files=files))
            x1b = EX.x1_check(A.r2, entry=name, state=state, binding=binding,
                              timeout=float(job["limits"]["timeout_s"]))
            if x1["status"] == "PASS" and x1b["status"] == "FAIL":
                x1 = dict(x1b)
            A.checks.append(x1)
            A.checks.append(EX.x2_check(A.r1, A.r2, entry=name, state=state, binding=binding))
        else:
            A.checks.append(x1)
        r = A.r1
        ev = r.evidence("trace.npz")
        self.note_outcome(name, r, case_doc)
        if r.outcome is None or r.trace is None:
            return A
        A.td, A.outcome = r.trace, r.outcome
        x_out = A.td.x_out if A.td.x_out is not None else (A.td.X[-1] if A.td.iterates else None)
        A.x_out = x_out
        A.cand_state = candidate_state(A.outcome)
        kind = job["component"]["kind"]
        cid = job["component"]["id"]
        try:
            A.family, A.params = RU.registered_rule(self.policy, self.inp.card, cid, job, kind)
        except Exception as ex_:  # noqa: BLE001 - registered parameters invalid: F2 cannot pass
            A.family, A.params = None, {}
            A.checks += RP.f2_checks(None, None, {}, entry=name, state=state, binding=binding, evidence=ev,
                                     error=f"RULE_PARAMS: {str(ex_)[:80]}")
        so = job["solve_opts"]
        band = RU.threshold(self.policy, "F", "stop_band")
        rtol, floor = RU.f2_threshold_args(self.policy)
        rep, f2_error = None, None
        ref_doc = ref_case if ref_case is not None else case_doc
        A.ref_doc = ref_doc
        ies = e.get("target") == "ies134"
        try:
            ref = self.pack.need("reference")(ref_doc, cid)
            A.ref_state = ref["state"] if isinstance(ref, Mapping) else ref
            if ies and isinstance(ref, Mapping) and ref.get("converged") is False:
                # S9 harden round 4 (C3): the baseline M2 at its tight setting did not converge on this IES134 state
                A.ref_state = None
                A.ref_unavailable = {"status": "not converged", "message": str(ref.get("message") or ref.get(
                    "stop_reason") or f"converged false after {ref.get('outer_iterations')} iterations")[:300]}
        except PackHookMissing:
            A.ref_state = None
        except Exception as ex_:  # noqa: BLE001 - S9 harden round 2 (MATH-10): AGREE FAIL REFERENCE_ERROR, never NA
            A.ref_state = None
            if ies and reference_method_failure(ex_):
                # round 4 (C3): on the ies134 target the M2 reference is the baseline whose failures H-ROBUST counts:
                # AGREE NA REFERENCE_UNAVAILABLE, an M2 failure in failure_rate.  Round 5 (SEC-4): only a registered
                # method failure (an exception marked method_failure, e.g. trusted.ReferenceNotConverged) counts;
                # any other exception (an evaluator-side fault) stays fail-closed, as on the original target
                A.ref_unavailable = {"exception": type(ex_).__name__, "message": str(ex_)[:300]}
            else:
                A.ref_error = {"exception": type(ex_).__name__, "message": str(ex_)[:300]}
        try:
            rep, f2_error = self._kind(A, e, name, job, case_doc, case_bytes, tree, so, band, rtol, floor, ev,
                                       binding, state, x_out, kind)
        except Exception as ex_:  # noqa: BLE001 - an unusable trace (shape, NaN) fails F1; never a crash
            A.state = None
            f2_error = f"EVAL_EXCEPTION:{type(ex_).__name__}"[:60]
            if not any(c["id"] == "F1" for c in A.checks):
                A.checks.append(RU.check("F1", "F", "FAIL", state=state, entry=name, binding=binding,
                                         label=f2_error, evidence=ev, detail={"message": str(ex_)[:300]}))
        self._tail(A, e, name, job, case_doc, ref_doc, rep, f2_error, so, band, ev, binding, state, kind, cid)
        return A

    def _kind(self, A, e, name, job, case_doc, case_bytes, tree, so, band, rtol, floor, ev, binding, state, x_out,
              kind):
        rep, f2_error = None, None
        if kind == "iteration_scheme":
            try:
                prob = self.pack.need("problem")(job["problem"]["family"], case_doc, job["problem"].get("options")
                                                 or {})
                x0e = prob.x0(job["x0_rule"])
                A.layout = prob.layout
                if A.td.X.ndim != 2 or (A.td.iterates and A.td.X.shape[1] != prob.n):
                    raise api.ProblemError(f"iterates of size {A.td.X.shape[-1]} for a problem of size {prob.n}")
                A.values = TR.criterion_values(so["criterion"], so["norm"], A.td.X, A.td.accepted,
                                               prob.residual, prob.jacobian)
                A.checks.append(TR.f1_check(A.td, A.outcome, x0e, so, A.values, entry=name, state=state,
                                            binding=binding, evidence=ev, band=band))
                if A.family:
                    rep = RP.replay_scheme(A.family, A.params, prob, A.td, rtol=rtol, floor=floor)
                if x_out is not None:
                    A.state = prob.to_canonical(x_out)
                if A.ref_state is not None:
                    try:
                        A.x_star = prob.from_canonical(A.ref_state)
                    except Exception:  # noqa: BLE001
                        A.x_star = None
            except PackHookMissing as e_:
                f2_error = "PACK_HOOK_MISSING"
                A.checks.append(RU.check("F1", "F", "NA", state=state, entry=name, binding=binding,
                                         label=f"PACK_HOOK_MISSING:{e_.hook}", evidence=ev))
        elif kind == "formulation":
            rep, f2_error = self._formulation(A, e, name, job, case_doc, case_bytes, tree, so, band, rtol, floor,
                                              ev, binding, state, x_out)
        elif kind == "coordinator":
            try:
                fpp = self.pack.need("coordinator_map")(case_doc, job)
                x0e = np.asarray(job["coupling"]["x0"], dtype=float)
                A.layout = api.Layout.from_json(job["coupling"]["layout"])
                A.values = TR.criterion_values(so["criterion"], so["norm"], A.td.X, A.td.accepted, fpp.residual)
                A.checks.append(TR.f1_check(A.td, A.outcome, x0e, so, A.values, entry=name, state=state,
                                            binding=binding, evidence=ev, band=band))
                if A.family:
                    fns = getattr(fpp, "carrier_fns", None) or {}
                    for fn in fns.values():
                        getattr(fn, "records", []).clear()
                    rep = RP.replay_coordinator(A.params, fpp, A.td, rtol=rtol, floor=floor,
                                                abs_floor=RU.f2_abs_floor(self.policy, A.family))
                    A.inner = inner_iterations(fns)
                if x_out is not None and so["criterion"] in ("outer_change", "step") and \
                        (A.outcome or {}).get("converged") is True:
                    # MATH-8: the trusted next move ||G(x_K) - x_K|| (one more trusted map evaluation, after the
                    # inner count): an iterate-difference stop value comes from the candidate's own iterates, so a
                    # repeated final iterate inside the F2 floor would otherwise read 0
                    try:
                        xk = np.asarray(x_out, dtype=float).reshape(-1)
                        A.next_move = float(api.vector_norm(fpp.map(xk) - xk, so["norm"]))
                    except Exception:  # noqa: BLE001 - the trusted map fails at the returned x: not met
                        A.next_move = math.inf
                if x_out is not None:
                    A.state = self.pack.need("coordinator_state")(case_doc, job, x_out)
                if A.ref_state is not None:
                    try:
                        A.x_star = api.x_from_state(A.layout, A.ref_state)
                    except Exception:  # noqa: BLE001
                        A.x_star = None
            except PackHookMissing as e_:
                f2_error = "PACK_HOOK_MISSING"
                A.checks.append(RU.check("F1", "F", "NA", state=state, entry=name, binding=binding,
                                         label=f"PACK_HOOK_MISSING:{e_.hook}", evidence=ev))
        else:
            A.checks.append(RU.check("F1", "F", "NA", state=state, entry=name, binding=binding,
                                     label="CASE_TRANSFORM_PHASE3", evidence=ev))
        return rep, f2_error

    def _tail(self, A, e, name, job, case_doc, ref_doc, rep, f2_error, so, band, ev, binding, state, kind, cid):
        if A.family or f2_error:
            if not any(c["id"] == "F2" for c in A.checks):
                A.checks += RP.f2_checks(rep, A.family, A.params, entry=name, state=state, binding=binding,
                                         evidence=ev, error=f2_error if rep is None else None)
        else:
            A.checks += RP.f2_checks(None, None, {}, entry=name, state=state, binding=binding, evidence=ev)
        # ---- T / SILENT / AGREE on the trusted side (only for a claimed convergence: an honest failure to converge
        # is an outcome for the claims, never a physics failure; a main entry that does not converge makes the
        # reproduction incomplete, evaluate_round)
        if (A.outcome or {}).get("converged") is not True:
            A.checks.append(RU.check("T", "T", "NA", state=state, entry=name, binding=binding, label="NOT_CONVERGED",
                                     evidence=ev, detail={"stop_reason": (A.outcome or {}).get("stop_reason")}))
            A.checks.append(PH.silent_check(A.outcome, None, so, entry=name, state=state, binding=binding,
                                            evidence=ev, band=band))
            if A.ref_error is not None and e.get("stop", "tight") != "paper":
                A.checks.append(reference_error_check(A.ref_error, entry=name, state=state, binding=binding,
                                                      evidence=ev))
            elif A.ref_unavailable is not None and e.get("stop", "tight") != "paper":
                A.checks.append(reference_unavailable_check(A.ref_unavailable, entry=name, state=state,
                                                            binding=binding, evidence=ev))
            else:
                A.checks.append(AG.agree_check(None, entry=name, state=state, binding=binding, evidence=ev,
                                               error=None))
                A.checks[-1]["label"] = "NOT_CONVERGED"
            self._report_only(A, name, state, ev, cid)
            A.evaluable = False
            return
        rows, t_err = None, None
        if A.state is not None:
            try:
                rows = self.pack.need("residual_rows")(case_doc, A.state)
            except PackHookMissing:
                t_err = None
            except Exception as ex_:  # noqa: BLE001 - the state cannot be evaluated: residual failure
                t_err = f"STATE_UNEVALUABLE: {type(ex_).__name__}"[:60]
        elif A.outcome is not None and kind != "case_transform":
            t_err = "NO_STATE"
        tchecks = PH.t_checks(rows, self.policy, stop=e.get("stop", "tight"), target=e.get("target", "original"),
                              entry=name, state=state, binding=binding, evidence=ev, error=t_err)
        A.checks += tchecks
        t_ok = all(c["status"] in ("PASS", "REPORT", "NA") for c in tchecks) and \
            any(c["status"] == "PASS" for c in tchecks)
        paper_ok = None
        if e.get("stop") == "paper":
            pr = [c for c in tchecks if c["status"] in ("PASS", "FAIL")]
            paper_ok = all(c["status"] == "PASS" for c in pr) if pr else None
        last = A.values[-1] if A.values else None
        if A.next_move is not None and e.get("stop", "tight") == "tight":
            last = A.next_move           # MATH-8: the trusted next move of a coordinator decides SILENT on tight runs
        A.checks.append(PH.silent_check(A.outcome, last, so, paper_rows_ok=paper_ok, entry=name, state=state,
                                        binding=binding, evidence=ev, band=band, values=A.values))
        if A.next_move is not None:
            A.checks[-1]["detail"]["trusted_next_move"] = A.next_move if math.isfinite(A.next_move) else "inf"
        agree_rep = None
        if e.get("stop") == "paper":
            # INTEG: a faithful paper-stop state is 1e-3 from the root and cannot meet S6 Tier A; paper-stop runs are
            # judged by T.paper.* and SILENT (design: 'paper-stop runs: a claimed convergence must have a trusted max
            # mismatch <= the paper tolerance')
            A.checks.append(RU.check("AGREE", "AGREE", "NA", state=state, entry=name, binding=binding,
                                     label="PAPER_STOP", evidence=ev))
        elif A.ref_error is not None:
            # MATH-10: a trusted reference that raises on a tight entry is a failed agreement, never NA (a state
            # without AGREE cannot pass); the exception type and message are the check's value
            A.checks.append(reference_error_check(A.ref_error, entry=name, state=state, binding=binding, evidence=ev))
        elif A.ref_unavailable is not None:
            # round 4 (C3), ies134 target only: no reference to agree with; the run is judged on its T rows (and
            # SILENT), and failure_rate counts the state as an M2 failure
            A.checks.append(reference_unavailable_check(A.ref_unavailable, entry=name, state=state, binding=binding,
                                                        evidence=ev))
        else:
            if A.state is not None and A.ref_state is not None:
                dc = dr = None
                if self.pack.has("derived"):
                    try:
                        dc, dr = self.pack.derived(case_doc, A.state), self.pack.derived(ref_doc, A.ref_state)
                    except Exception:  # noqa: BLE001
                        dc = dr = None
                agree_rep = AG.compare_states(A.state, A.ref_state, self.tol_for(state), dc, dr)
            A.checks.append(AG.agree_check(agree_rep, entry=name, state=state, binding=binding, evidence=ev,
                                           t_passed=t_ok))
        self._report_only(A, name, state, ev, cid)
        A.evaluable = any(c["status"] in ("PASS", "FAIL") for c in A.checks
                          if RU.leaf_of(c["id"]) in ("T", "AGREE") and c.get("entry") == name)
        if A.x_star is not None:
            self.root_values += [float(v) for v in np.asarray(A.x_star).reshape(-1)[:2000]]

    def _report_only(self, A, name, state, ev, cid):
        # ---- F3 / F4 (report-only)
        cc = _card_comp(self.inp.card, cid)
        cm = cc.get("cost_model") or ((self.policy.get("components") or {}).get(cid) or {}).get("cost_model")
        A.checks.append(TR.f3_check(A.td, cm, entry=name, state=state, evidence=ev))
        A.checks.append(TR.f4_check(A.td, A.x_star, entry=name, state=state, evidence=ev,
                                    hi=RU.threshold(self.policy, "F", "coc_hi"),
                                    lo_factor=RU.threshold(self.policy, "F", "coc_lo_factor")))

    def _formulation(self, A, e, name, job, case_doc, case_bytes, tree, so, band, rtol, floor, ev, binding, state,
                     x_out):
        fetch = RP.ProbeFetcher(self.ex, job, case_bytes, tree, prefix=name)
        A.fetch = fetch
        A.physics_pinned = False                 # True only once XM.path passes (S9 harden round 3, SEC-1)
        X = np.asarray(A.td.X, dtype=float)
        layout = api.Layout.from_json(A.td.meta["layout"]) if A.td.meta.get("layout") else None
        if layout is None or X.shape[0] == 0:
            A.checks.append(RU.check("F1", "F", "FAIL", state=state, entry=name, binding=binding,
                                     label="NO_LAYOUT", evidence=ev))
            return None, "NO_LAYOUT"
        A.layout = layout
        try:
            z, doc = fetch(X, np.ones(X.shape[0], dtype=bool))
        except RP.ProbeFailed as pf:
            A.checks.append(RU.check("F1", "F", "FAIL", state=state, entry=name, binding=binding,
                                     label=pf.label, evidence=ev, detail={"message": str(pf)[:300]}))
            return None, pf.label
        A.probe_doc = doc
        A.eq_blocks = api.Layout.from_json(doc["eq_blocks"])
        tab = api.TabulatedProblem(layout, A.eq_blocks)
        RP.add_probe(tab, z, np.ones(X.shape[0], dtype=bool))
        A.tab = tab
        cc = _card_comp(self.inp.card, job["component"]["id"])
        ev_p = fetch.results[-1].evidence("probe.npz") if fetch.results else ev
        A.checks.append(SR.s5_check(cc, doc, case_doc, entry=name, state=state, evidence=ev_p))
        cid = job["component"]["id"]
        cand = A.cand_state                      # the candidate's own canonical state (temperature basis only)
        x0e, start = self._formulation_start(A, cid, layout, case_doc, job, z, x_out)

        def F_of(x):
            return tab.residual(x)

        def J_of(x):
            return tab.jacobian(x)
        try:
            A.values = TR.criterion_values(so["criterion"], so["norm"], X, A.td.accepted, F_of, J_of)
        except api.MissingPoint:
            A.values = None
        if start.get("error"):
            A.checks.append(RU.check("F1", "F", "FAIL", state=state, entry=name, binding=binding,
                                     label="START_NOT_REGISTERED", evidence=ev, detail=start))
        else:
            A.checks.append(TR.f1_check(A.td, A.outcome, x0e, so, A.values, entry=name, state=state,
                                        binding=binding, evidence=ev, band=band,
                                        x0_rel=start.get("rel", 0.0), start_label="START_NOT_REGISTERED",
                                        detail={"start": start}))
        # trusted root in the candidate's layout (XM, F4) and the J bases, in one probe round; S9 harden round 3
        # (MATH-2): the root is written in the candidate's own temperature basis (inferred from its returned pair)
        if A.ref_state is not None:
            try:
                if self.pack.has("layout_vector"):
                    A.x_root = np.asarray(_call_opt(self.pack.layout_vector, cid, layout, A.ref_state,
                                                    case_doc=A.ref_doc, cand_state=cand, x=x_out), dtype=float)
                else:
                    A.x_root = api.x_from_state(layout, A.ref_state)
                A.x_star = A.x_root
            except Exception:  # noqa: BLE001 - the layout cannot hold the reference: XM NA (label)
                A.x_root = None
        h_rel = RU.threshold(self.policy, "J", "J_fd_rel")
        # S9 harden round 5 (FP-5): a run that stopped 'nonfinite' recorded its last iterate before its F there was
        # found non-finite (api.library); that iterate is the honest failure itself, so XM.path counts it under
        # nonfinite_iterates, J.path skips it and the J 'final' base is the last iterate with a finite F
        A.excused_iterate = nonfinite_stop_iterate(A.outcome, X, tab)
        bases = [("x0", X[0])] + ([("first", X[1])] if X.shape[0] > 2 else [])
        if e.get("stop") == "paper" and A.x_root is not None:
            bases.append(("final", A.x_root))
        elif A.excused_iterate is None:
            bases.append(("final", X[-1]))
        else:
            jl = last_finite_iterate(X, tab, before=A.excused_iterate)
            if jl is not None and jl >= len(bases):
                bases.append(("final", X[jl]))
        pts, want, slices = [], [], {}
        for b, x in bases:
            fd, h = XMOD.fd_points(x, h_rel)
            start = len(pts)
            pts.append(np.asarray(x, float))
            want.append(True)
            pts += list(fd)
            want += [False] * fd.shape[0]
            slices[b] = (start, h, np.asarray(x, float))
        if A.x_root is not None:
            slices["__root__"] = (len(pts), None, A.x_root)
            pts.append(A.x_root)
            want.append(False)
        # XM.path (S9 harden round 3, SEC-1): evaluator-chosen points off the root, probed in the same round
        path_plan = self._path_plan(A, cid, layout, case_doc, X, x_out, name)
        if path_plan.get("extra") is not None:
            slices["__path__"] = (len(pts), None, None)
            pts += list(path_plan["extra"])
            want += [False] * path_plan["extra"].shape[0]
        jres, xm = {}, None
        try:
            zb, _ = fetch(np.array(pts), np.array(want, dtype=bool))
            neglected = [(nb["rows"], nb["cols"]) for nb in (cc.get("jacobian") or {}).get("neglected_blocks", [])]
            for b, x in bases:
                s0, h, xb = slices[b]
                if not bool(zb["ok"][s0]) or not np.all(zb["ok"][s0 + 1:s0 + 1 + 2 * layout.n]):
                    jres[b] = {"ok": False, "max_rel_error": math.inf, "label": "F_FAILED"}
                    continue
                from ..kit import dev_check as DC
                Jb = DC.sparse_from_probe(zb, s0).toarray()
                jres[b] = XMOD.j_result(zb["F"][s0 + 1:s0 + 1 + 2 * layout.n], h, Jb, layout, A.eq_blocks, neglected,
                                        tol=RU.threshold(self.policy, "J", "J_tol"),
                                        zero_tol=RU.threshold(self.policy, "J", "J_zero"),
                                        m_skip=RU.threshold(self.policy, "J", "J_m_skip"), x=xb, F0=zb["F"][s0],
                                        roundoff_c=RU.threshold(self.policy, "J", "J_roundoff_c"))
            if A.x_root is not None:
                s0 = slices["__root__"][0]
                xm = XMOD.xm_result(zb["F"][s0] if bool(zb["ok"][s0]) else np.full(A.eq_blocks.n, np.nan),
                                    A.eq_blocks, self.policy)
            evb = fetch.results[-1].evidence("probe.npz")
            A.checks.append(XMOD.j_check(jres, entry=name, state=state, binding=binding, evidence=evb,
                                         tol=RU.threshold(self.policy, "J", "J_tol")))
            A.checks.append(XMOD.xm_check(xm, entry=name, state=state, binding=binding, evidence=evb,
                                          error=None))
            A.checks.append(self._path_check(A, path_plan, zb, slices, tab, X, cid, layout, case_doc, x_out,
                                             name=name, state=state, binding=binding, evidence=evb))
            xm_path_ok = bool(A.physics_pinned)
            # J.path (S9 harden round 4, C1): the candidate's J at the start and every iterate against the Jacobian
            # implied by the trusted forms XM.path fitted; claims that count iterations need both to pass
            try:
                jp = self._jpath_check(A, fetch, tab, X, cid, layout, case_doc, x_out, cc, name=name, state=state,
                                       binding=binding, evidence=evb)
            except RP.ProbeFailed:
                raise
            except Exception as ex_:  # noqa: BLE001 - never PASS; NA leaves physics_pinned False (claims INCONCLUSIVE)
                jp = FC.jpath_check(None, tol=RU.threshold(self.policy, "J", "path_rel"), entry=name, state=state,
                                    binding=binding, evidence=evb, na_label=f"EVAL_EXCEPTION:{type(ex_).__name__}"[:60],
                                    detail={"message": str(ex_)[:300]})
            A.checks.append(jp)
            A.physics_pinned = bool(xm_path_ok and jp["status"] == "PASS")
        except RP.ProbeFailed as pf:
            # S9 harden round 5 (SEC-1): a probe answer not bound to the requested points (PROBE_POINTS_MISMATCH)
            # fails like a failed probe job; leaves already computed from this round are dropped (fail closed)
            lab, det = pf.label, {"message": str(pf)[:300]}
            A.checks = [c for c in A.checks if not (c.get("entry") == name and c["id"] in ("J", "XM", "XM.path",
                                                                                          "J.path"))]
            A.checks.append(XMOD.j_check({}, entry=name, state=state, binding=binding, evidence=ev,
                                         tol=1e-6, error=lab))
            A.checks.append(XMOD.xm_check(None, entry=name, state=state, binding=binding, evidence=ev,
                                          error=lab))
            A.checks.append(FC.path_check(None, entry=name, state=state, binding=binding, evidence=ev,
                                          error=lab, detail=det))
            A.checks.append(FC.jpath_check(None, tol=RU.threshold(self.policy, "J", "path_rel"), entry=name,
                                           state=state, binding=binding, evidence=ev, error=lab, detail=det))
            A.physics_pinned = False
            A.path_fit = None
        rep, err = None, None
        if A.family:
            try:
                rep = RP.replay_formulation(A.family, A.params, layout, A.eq_blocks, A.td, fetch, rtol=rtol,
                                            floor=floor, tab=tab)
            except RP.ProbeFailed as pf:
                err = pf.label
        for pr in fetch.results:
            self.note_outcome(pr.name, pr, case_doc)
        if x_out is not None:
            try:
                if self.pack.has("state_of"):
                    A.state = _call_opt(self.pack.state_of, cid, case_doc, layout, x_out, cand_state=cand)
                else:
                    st = api.state_from_x(layout, x_out)
                    A.state = self.pack.complete_state(case_doc, st) if self.pack.has("complete_state") else st
            except Exception:  # noqa: BLE001
                A.state = None
        return rep, err

    def _path_plan(self, A, cid, layout, case_doc, X, x_out, name) -> dict:
        """The XM.path probe plan of a formulation run: {extra [n, len(x)]} or {na: label}.  Bases: the start, the
        first iterate (when the run has more than one step) and the trusted root (else the final iterate), each at
        every scale of formcheck.SCALES; at least widest 'span:' array of pack.formulation_rows at the start + 6 -
        recorded iterates points, so a loop basis fit always has more points than unknowns."""
        if not self.pack.has("formulation_rows"):
            return {"na": "PACK_HOOK_MISSING:formulation_rows"}
        try:
            st0 = self._path_state(cid, case_doc, layout, X[0], A.cand_state, x_out)
            widest = FC.max_span(FC.regressors([self.pack.formulation_rows(cid, case_doc, st0)]))
        except Exception as ex_:  # noqa: BLE001 - the start cannot be mapped to a trusted state
            return {"na": "STATE_UNMAPPABLE", "message": f"{type(ex_).__name__}: {str(ex_)[:200]}"}
        off = None
        if self.pack.has("canonical_offset"):
            try:
                off = np.asarray(_call_opt(self.pack.canonical_offset, cid, layout, case_doc, cand_state=A.cand_state,
                                           x=x_out), dtype=float).reshape(-1)
            except Exception:  # noqa: BLE001 - perturb in the candidate's own basis
                off = None
        last, used = X[-1], X.shape[0]
        exc = getattr(A, "excused_iterate", None)
        if exc is not None:                      # round 5 (FP-5): never a base at the iterate a 'nonfinite' stop ended on
            jl = last_finite_iterate(X, A.tab, before=exc) if A.tab is not None else None
            last, used = (X[jl] if jl is not None else X[0]), X.shape[0] - 1
        bases = [X[0]] + ([X[1]] if X.shape[0] > 2 else []) + [A.x_root if A.x_root is not None else last]
        n = max(len(bases) * len(FC.SCALES), widest + 6 - used)
        # round 4 (C2a): the points are seeded with the run's sealed seeds (HMAC), unpredictable to the candidate
        text, sealed = FC.seed_text(self.inp.seeds, name)
        return {"extra": FC.extra_points(bases, off, text, n), "widest": widest, "sealed": sealed,
                "scales": FC.point_scales(len(bases), n)}

    def _path_state(self, cid, case_doc, layout, x, cand, x_out):
        if self.pack.has("state_of"):
            return _call_opt(self.pack.state_of, cid, case_doc, layout, x, cand_state=cand, cand_x=x_out)
        st = api.state_from_x(layout, x)
        return self.pack.complete_state(case_doc, st) if self.pack.has("complete_state") else st

    def _path_check(self, A, plan, zb, slices, tab, X, cid, layout, case_doc, x_out, *, name, state, binding,
                    evidence) -> dict:
        """XM.path over the recorded iterates (F from the probe table) and the plan's extra points (F from this
        round's probe); A.physics_pinned is True only when it passes."""
        A.physics_pinned = False
        A.path_fit = None
        if plan.get("na"):
            return FC.path_check(None, entry=name, state=state, binding=binding, evidence=evidence,
                                 na_label=plan["na"], detail={k: v for k, v in plan.items()
                                                              if k not in ("extra", "scales")})
        pts, Fs, bad = [], [], []
        nonfinite_iterates = 0
        excused = getattr(A, "excused_iterate", None)
        for i, x in enumerate(np.asarray(X, dtype=float)):
            if not np.all(np.isfinite(x)):
                nonfinite_iterates += 1          # a non-finite iterate has no F to verify (the run itself failed)
                continue
            if excused is not None and i == excused:
                nonfinite_iterates += 1          # round 5 (FP-5): the iterate a 'nonfinite' stop ended on
                continue
            f = np.asarray(tab.residual(x), dtype=float) if tab.has(x, "F") else None
            if f is None or not np.all(np.isfinite(f)):
                bad.append(f"iterate {i}")       # round 4 (C2b): the probe raised or returned a non-finite F there
                continue
            pts.append(np.asarray(x, dtype=float))
            Fs.append(f)
        s0 = slices["__path__"][0]
        scales = plan.get("scales")
        coarse = 0
        req = np.asarray(plan["extra"], dtype=float)
        # S9 harden round 5 (SEC-1): the trusted side evaluates the points the evaluator REQUESTED (the sealed plan);
        # the answer must report exactly those points (replay.ProbeFetcher binds a live answer bitwise and a relaxed
        # stored one to the requested array), else nothing of it is used
        try:
            got = np.asarray(zb["X"][s0:s0 + req.shape[0]], dtype=float)
            bound = got.shape == req.shape and got.tobytes() == np.ascontiguousarray(req).tobytes()
        except (KeyError, TypeError, ValueError, IndexError):
            bound = False
        if not bound:
            return FC.path_check(None, entry=name, state=state, binding=binding, evidence=evidence,
                                 error="PROBE_POINTS_MISMATCH",
                                 detail={"sealed_points": bool(plan.get("sealed")), "points": int(req.shape[0])})
        for i in range(req.shape[0]):
            f = np.asarray(zb["F"][s0 + i], dtype=float)
            if bool(zb["ok"][s0 + i]) and np.all(np.isfinite(f)):
                pts.append(req[i])
                Fs.append(f)
            elif scales is not None and float(scales[i]) > 0.01 * (1.0 + 1e-12):
                coarse += 1                      # scale 0.1: may leave the formulation's domain, dropped (counted)
            else:
                bad.append(f"point {i} (scale {float(scales[i]) if scales is not None else math.nan:g})")
        info = {"sealed_points": bool(plan.get("sealed")), "dropped_scale_0.1": coarse,
                "nonfinite_iterates": nonfinite_iterates}
        if excused is not None:
            info["nonfinite_stop_iterate"] = int(excused)
        if bad:
            return FC.path_check(None, entry=name, state=state, binding=binding, evidence=evidence,
                                 error="NONFINITE_AT_PROBE", detail=dict(info, at=bad[:20], count=len(bad)))
        rows, F, dropped = [], [], 0
        for x, f in zip(pts, Fs):
            try:
                r = self.pack.formulation_rows(cid, case_doc, self._path_state(cid, case_doc, layout, x, A.cand_state,
                                                                               x_out))
            except Exception:  # noqa: BLE001 - a point the trusted side cannot evaluate is dropped, never passed
                dropped += 1
                continue
            rows.append(r)
            F.append(f)
        regs, idx = FC.regressors_idx(rows)
        need = max(6, FC.max_span(regs) + 3)
        if len(F) < need or not regs:
            return FC.path_check(None, entry=name, state=state, binding=binding, evidence=evidence,
                                 na_label="TOO_FEW_POINTS", detail=dict(info, points=len(F), need=need,
                                                                        dropped=dropped))
        res = FC.path_result(np.array(F), A.eq_blocks, regs, RU.threshold(self.policy, "XM", "path_rel"),
                             points=len(F), dropped=dropped, idx=idx)
        A.physics_pinned = bool(res["ok"])
        A.path_fit = res if res["ok"] else None
        return FC.path_check(res, entry=name, state=state, binding=binding, evidence=evidence, detail=info)

    def _jpath_check(self, A, fetch, tab, X, cid, layout, case_doc, x_out, cc, *, name, state, binding,
                     evidence) -> dict:
        """J.path (S9 harden round 4, C1; formcheck.py): the candidate's J at the start and at every recorded iterate
        against the trusted Jacobian implied by the XM.path fit; columns the trusted map does not move or cannot
        differentiate are compared with a sealed central secant of the candidate's own F whose points must satisfy
        the XM.path fit (one more probe round, only when such a column exists).  NA when XM.path did not pass (the
        run then already fails XM.path, or XM.path is NA and the claims that count iterations are INCONCLUSIVE)."""
        tol = RU.threshold(self.policy, "J", "path_rel")
        kw = dict(tol=tol, entry=name, state=state, binding=binding, evidence=evidence)
        fit = getattr(A, "path_fit", None)
        if fit is None:
            return FC.jpath_check(None, na_label="XM_PATH_NOT_PASSED", **kw)
        models = fit["_models"]
        if any(md.get("kind") is None for md in models):
            return FC.jpath_check(None, na_label="ROW_WITHOUT_FORM", **kw)
        h_rel = RU.threshold(self.policy, "J", "path_fd_rel")
        m_skip = RU.threshold(self.policy, "J", "J_m_skip")
        neglected = [(nb["rows"], nb["cols"]) for nb in (cc.get("jacobian") or {}).get("neglected_blocks", [])]

        def state_at(x):
            return self._path_state(cid, case_doc, layout, x, A.cand_state, x_out)

        def rows_of(st):
            return self.pack.formulation_rows(cid, case_doc, st)
        pending, seen = [], set()
        excused = getattr(A, "excused_iterate", None)
        for i, x in enumerate(np.asarray(X, dtype=float)):
            if not np.all(np.isfinite(x)) or not tab.has(x, "J"):
                continue
            if excused is not None and i == excused:
                continue                         # round 5 (FP-5): the iterate a 'nonfinite' stop ended on
            key = x.tobytes()
            if key in seen:
                continue
            seen.add(key)
            Jc = tab.jacobian(x)
            Jc = np.asarray(Jc.toarray() if hasattr(Jc, "toarray") else Jc, dtype=float)
            skip = XMOD.skipped_columns(layout, x, m_skip)
            unver = []
            try:
                Jt, unm, failed = FC.trusted_jacobian(x, models, state_at, rows_of, h_rel=h_rel, skip=skip,
                                                      unverified=unver)
            except Exception:  # noqa: BLE001 - the trusted map fails at this base: every column by secant
                Jt, unm, failed = np.zeros(Jc.shape), [], [k for k in range(layout.n) if k not in set(skip)]
                unver = []
            mask = np.ones(Jc.shape, dtype=bool)
            if skip:
                mask[:, skip] = False
            for i_, k_ in unver:                 # Liu policy 1.1.0 boundary rule: never counted as verified
                mask[i_, k_] = False
            for rows_, cols_ in neglected:
                try:
                    mask[A.eq_blocks.slice(rows_), layout.slice(cols_)] = False
                except Exception:  # noqa: BLE001 - an unknown block name never excuses entries
                    continue
            pending.append({"base": f"x{i}", "x": x, "Jc": Jc, "Jt": Jt, "mask": mask,
                            "secant": sorted(set(unm) | set(failed)), "unmapped": len(unm), "failed": len(failed),
                            "unverified": len(unver)})
        if not pending:
            return FC.jpath_check(None, na_label="NO_BASE", **kw)
        sec = [b for b in pending if b["secant"]]
        if sec:
            err = self._jpath_secant(A, fetch, sec, models, fit["_row_scale"], state_at, rows_of, name)
            if err is not None:
                lab, det = err
                return FC.jpath_check(None, error=lab if lab != "SECANT_UNVERIFIED" else None,
                                      na_label=lab, detail=det, **kw)
        out = {}
        for b in pending:
            r = FC.jpath_compare(b["Jc"], b["Jt"], b["x"], b["mask"])
            refined = 0
            if math.isfinite(r["max_rel_error"]) and r["max_rel_error"] > tol:
                # confirm a mismatch with a Richardson-extrapolated trusted derivative in the offending columns (the
                # h^2 truncation of a central difference near a small flow is removed before anything fails)
                cols = [int(k) for k in np.flatnonzero(r["_col_err"] > tol) if int(k) not in set(b["secant"])]
                if cols:
                    try:
                        unv2 = []
                        Jh, _u, fl = FC.trusted_jacobian(b["x"], models, state_at, rows_of, h_rel=h_rel / 2.0,
                                                         only=cols, unverified=unv2)
                        for k in cols:
                            if k not in set(fl):
                                b["Jt"][:, k] = (4.0 * Jh[:, k] - b["Jt"][:, k]) / 3.0
                                refined += 1
                        for i_, k_ in unv2:
                            if b["mask"][i_, k_]:
                                b["mask"][i_, k_] = False
                                b["unverified"] += 1
                    except Exception:  # noqa: BLE001 - keep the plain central difference
                        refined = 0
                    r = FC.jpath_compare(b["Jc"], b["Jt"], b["x"], b["mask"])
            w = r.get("worst") or {}
            if w:
                w = {"row": A.eq_blocks.names[w["row"]], "col": layout.names[w["col"]]}
            out[b["base"]] = dict(r, worst=w or None, secant_columns=len(b["secant"]), unmapped=b["unmapped"],
                                  trusted_failed=b["failed"], refined_columns=refined,
                                  boundary_unverified=b.get("unverified", 0))
        chk = FC.jpath_check(out, detail={"h_rel": h_rel}, **kw)
        n_unv = sum(int(b.get("unverified", 0)) for b in pending)
        if n_unv and chk["status"] == "PASS":
            # Liu policy 1.1.0 (T2 v4 Sec. 4): entries whose difference stencil still crosses a piecewise boundary
            # after halving are unverified; J.path cannot PASS on them (NA, the iteration claims then INCONCLUSIVE)
            return FC.jpath_check(None, na_label="BOUNDARY_UNVERIFIED",
                                  detail={"boundary_unverified": n_unv, "h_rel": h_rel,
                                          "bases": chk["detail"].get("bases")}, **kw)
        if n_unv:
            chk["detail"]["boundary_unverified"] = n_unv
        return chk

    def _jpath_secant(self, A, fetch, sec, models, row_scale, state_at, rows_of, name):
        """Fill the secant columns of the bases in `sec` from one probe round of the candidate's F at x +- d_k e_k
        (sealed steps); every secant point must satisfy the XM.path fit.  Returns None, or (label, detail) on a probe
        failure (PROBE_FAILED), a non-finite F (NONFINITE_AT_PROBE), a point off the fitted physics
        (SECANT_NOT_PHYSICS) or a point the trusted side cannot evaluate (SECANT_UNVERIFIED, NA)."""
        rel = RU.threshold(self.policy, "J", "path_secant_rel")
        tolp = RU.threshold(self.policy, "XM", "path_rel")
        text, _sealed = FC.seed_text(self.inp.seeds, name, purpose="j.path")
        pts, where = [], []
        for b in sec:
            d = FC.secant_steps(b["x"], b["secant"], f"{text}|{b['base']}", rel)
            for c, dk in zip(b["secant"], d):
                xp, xm = b["x"].copy(), b["x"].copy()
                xp[c] += dk
                xm[c] -= dk
                pts += [xp, xm]
                where.append((b, c, float(dk)))
        try:
            zs, _ = fetch(np.array(pts), np.zeros(len(pts), dtype=bool))
        except RP.ProbeFailed as pf:
            return pf.label, {"message": str(pf)[:300]}
        scale = np.asarray(row_scale, dtype=float)
        for j, (b, c, dk) in enumerate(where):
            Fpm = []
            for q in (2 * j, 2 * j + 1):
                f = np.asarray(zs["F"][q], dtype=float)
                if not bool(zs["ok"][q]) or not np.all(np.isfinite(f)):
                    return "NONFINITE_AT_PROBE", {"at": f"secant {b['base']} column {c}"}
                try:
                    # S9 harden round 5 (SEC-1): the trusted prediction is made at the REQUESTED secant point (the
                    # fetcher has bound the answer to it), never at coordinates the child reports
                    rows = rows_of(state_at(np.asarray(pts[q], dtype=float)))
                    pred = np.array([FC.model_value(md, rows) for md in models])
                except Exception:  # noqa: BLE001 - the trusted side cannot evaluate the point
                    return "SECANT_UNVERIFIED", {"at": f"secant {b['base']} column {c}"}
                lim = tolp * np.maximum(scale, np.abs(f))
                if not np.all(np.isfinite(pred)) or np.any(np.abs(f - pred) > lim):
                    return "SECANT_NOT_PHYSICS", {"at": f"secant {b['base']} column {c}"}
                Fpm.append(f)
            b["Jt"][:, c] = (Fpm[0] - Fpm[1]) / (2.0 * dk)
        return None

    def _formulation_start(self, A, cid, layout, case_doc, job, z, x_out) -> tuple:
        """(expected X[0], start record) of a formulation run (S9 harden REPAIR-C, findings INTEG-1 / MATH-1): the
        injected job x0_vector (M3, and since round 3 the x0_scale sweep starts), else the pack's registered start in
        the candidate's own layout (pack.formulation_start; F1 compares within F.start_rel relative), else - a pack
        without that hook - the candidate's own probed x0(rule), recorded as self-reported (claims that count
        iterations or compare starts are then INCONCLUSIVE).  A registered start the pack cannot build for this layout
        gives {'error': ...}.

        S9 harden round 5 (SEC-2): a sweep start (A.sweep: the rule and the layout of the '<base>.start.probe1' answer
        it was built from) is accepted only when the run's own layout (trace meta) is that layout and the start
        re-derived like a non-sweep start - pack.formulation_start(rule) in the run's own layout with the temperature
        basis of the run's own final pair - equals the delivered vector within F.start_rel; otherwise F1 fails
        START_NOT_REGISTERED with both starts in the detail (a flat-start answer in another basis, or a probe layout
        with other names, would otherwise move every sweep start)."""
        if A.x0_vec is not None:
            A.start_pinned = True
            sw = getattr(A, "sweep", None)
            if sw is None:
                return A.x0_vec, {"source": "x0_vector", "rel": 0.0}
            return self._sweep_start_check(A, cid, layout, case_doc, x_out, sw)
        if self.pack.has("formulation_start"):
            try:
                x0e = np.asarray(_call_opt(self.pack.formulation_start, cid, layout, case_doc, job["x0_rule"],
                                           cand_state=A.cand_state, x=x_out), dtype=float).reshape(-1)
            except Exception as ex_:  # noqa: BLE001 - the layout holds unknowns the registered start does not define
                A.start_pinned = False
                return None, {"source": "registered", "error": f"{type(ex_).__name__}: {str(ex_)[:200]}",
                              "rule": job["x0_rule"]}
            A.start_pinned = True
            return x0e, {"source": "registered", "rule": job["x0_rule"],
                         "rel": RU.threshold(self.policy, "F", "start_rel")}
        key = "x0__" + "".join(ch if (ch.isalnum() or ch in "_.-") else "_" for ch in job["x0_rule"])
        A.start_pinned = False
        return z.get(key), {"source": "self_reported", "rule": job["x0_rule"], "rel": 0.0}

    def _sweep_start_check(self, A, cid, layout, case_doc, x_out, sw) -> tuple:
        """(delivered start, record) of a sweep run after the SEC-2 re-derivation (_formulation_start)."""
        rule = str(sw.get("rule"))
        rec = {"source": "x0_vector", "rule": rule, "rel": 0.0, "rederived_from": "final pair"}
        x0v = np.asarray(A.x0_vec, dtype=float).reshape(-1)
        try:
            lay_probe = api.Layout.from_json(sw["layout"])
        except Exception:  # noqa: BLE001 - no usable probe layout recorded: the start cannot be re-derived
            lay_probe = None
        if lay_probe is None or lay_probe != layout:
            A.start_pinned = False
            return None, dict(rec, error="SWEEP_LAYOUT_DIFFERS: the run's own layout is not the layout of the start "
                                         "probe the delivered x0_vector was built for")
        if not self.pack.has("formulation_start"):
            A.start_pinned = False
            return None, dict(rec, error="PACK_HOOK_MISSING:formulation_start")
        try:
            xr = np.asarray(_call_opt(self.pack.formulation_start, cid, layout, case_doc, rule,
                                      cand_state=A.cand_state, x=x_out), dtype=float).reshape(-1)
        except Exception as ex_:  # noqa: BLE001 - the registered start cannot be built in the run's own basis
            A.start_pinned = False
            return None, dict(rec, error=f"{type(ex_).__name__}: {str(ex_)[:200]}")
        rel = RU.threshold(self.policy, "F", "start_rel")
        if TR.start_matches(xr, x0v, rel):
            return x0v, rec
        A.start_pinned = False
        worst, mad = [], "shape"
        if xr.shape == x0v.shape and xr.size:
            with np.errstate(invalid="ignore"):
                d = np.nan_to_num(np.abs(xr - x0v), nan=np.inf)
            mad = float(np.max(d)) if math.isfinite(float(np.max(d))) else "inf"
            for i in [int(k) for k in np.argsort(-d)[:5]]:
                worst.append({"name": layout.names[i] if i < len(layout.names) else str(i),
                              "delivered": _jnum(x0v[i]), "rederived": _jnum(xr[i])})
        return None, dict(rec, error="SWEEP_START_DIFFERS: the delivered x0_vector is not the registered start "
                                     "re-derived in the run's own layout and final-pair basis",
                          max_abs_diff=mad, worst=worst, threshold=rel)

    # ------------------------------------------------------------------ metamorphic
    def metamorphic(self, analyses: dict, manifest) -> list:
        plan = ((self.policy.get("metamorphic") or {}).get("plan")) or []
        if not plan:
            return []
        out = []
        try:
            MM.check_seeds(self.inp.seeds, self.policy)
        except MM.SeedMismatch as e_:
            for item in plan:
                out.append(MM.m_check(item["id"], None, entry=None, state=None,
                                      binding=bool(item.get("binding", True)), evidence=None,
                                      na_label="NO_SEEDS" if self.inp.seeds is None else "SEED_MISMATCH",
                                      detail={"message": str(e_)}))
            if self.inp.seeds is not None:
                out[-1]["status"] = "FAIL"
            return out
        for item in plan:
            mid = item["id"]
            ib = bool(item.get("binding", True))
            for eid, A in sorted(analyses.items()):
                e = A.entry
                if not e.get("binding", True) or e.get("target") != "original" or not A.evaluable:
                    continue
                if e.get("stop") == "paper":
                    continue        # INTEG: the hidden cases judge the frozen code once, on its tight entries
                out.append(self._m_one(item, mid, ib, A, manifest))
        return out

    def _m_one(self, item, mid, ib, A, manifest) -> dict:
        e = A.entry
        name = f"{mid.lower()}.{e['id']}"
        d = MM.draw(self.inp.seeds, item, e["id"], self.policy)
        kind = A.job["component"]["kind"]
        state = e["state"]
        evid = A.r1.evidence("trace.npz") if A.r1 is not None else None
        detail = {"draw_kind": item.get("kind")}
        try:
            if mid == "M3":
                job = json.loads(json.dumps(A.job))
                _, case_doc, case_bytes = self.case_of(state)
                files = x0v = None
                if kind == "iteration_scheme":
                    job["x0_rule"] = f"scaled:{d['value']:g}"
                elif kind == "coordinator":
                    # INTEG: a registered x0 of zeros (Liu: [0, 0]) is not moved by scaling; perturb each component
                    # by (s - 1) * max(|x0_i|, p_MW) (plan item params.p_MW, default 1 MW)
                    pmw = float((item.get("params") or {}).get("p_MW", 1.0))
                    job["coupling"]["x0"] = [float(v) + (d["value"] - 1.0) * max(abs(float(v)), pmw)
                                             for v in job["coupling"]["x0"]]
                elif kind == "formulation" and MM.x0_vector_plan(item) is not None:
                    # S9 harden (interface I3): the perturbed start reaches the frozen formulation as job x0_vector
                    # (the candidate's own recorded start with the registered fields scaled by at most x0_vector_rel)
                    if A.td is None or A.layout is None or not A.td.iterates:
                        return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                                          na_label="START_NOT_INJECTABLE")
                    # S9 harden round 3 (MATH-4): temperatures move in the canonical (degC) basis, so a Kelvin or
                    # T - Ta formulation gets the physical start change of a degC one
                    off = None
                    if self.pack.has("canonical_offset"):
                        try:
                            off = _call_opt(self.pack.canonical_offset, A.job["component"]["id"], A.layout,
                                            case_doc, cand_state=A.cand_state, x=A.x_out)
                        except Exception:  # noqa: BLE001 - the candidate's own basis (degC candidates: identical)
                            off = None
                    x0v, pinfo = MM.perturbed_start(np.asarray(A.td.X[0], dtype=float), A.layout, item, d,
                                                    offset=off)
                    detail.update(pinfo)
                    if not pinfo["perturbed"]:
                        return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                                          na_label="NOTHING_PERTURBED", detail=detail)
                    job["x0_vector"] = MM.X0_VECTOR_FILE
                    files = {MM.X0_VECTOR_FILE: MM.npy_bytes(x0v)}
                elif self.pack.has("derive"):
                    _, info = self.pack.derive(A.case_doc, item, d)
                    if not (info or {}).get("x0_rule"):
                        return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                                          na_label="START_NOT_INJECTABLE")
                    job["x0_rule"] = info["x0_rule"]
                else:
                    return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                                      na_label="START_NOT_INJECTABLE")
                job["job_id"] = f"{job['job_id']}.{mid.lower()}"[:96]
                B = self.analyse(e, name, job, case_doc, case_bytes, rerun=False, files=files, x0_vec=x0v)
                ok_run = B.status("X1") is True
                same = None
                if B.state is not None and A.ref_state is not None:
                    same = AG.compare_states(B.state, A.ref_state, self.tol_for(state))["ok"]
                f2 = B.status("F2")
                ok = bool(ok_run and same and f2 is not False)
                detail.update({"run": ok_run, "same_root": same, "replay": f2})
                if x0v is not None:
                    # the driver must report that it started from the vector (outcome x0_source), and F1 compared
                    # the trace's start with the vector
                    src = (B.outcome or {}).get("x0_source")
                    detail.update({"x0_source": src, "chain": B.status("F1")})
                    ok = bool(ok and src == "vector" and B.status("F1") is not False)
                return MM.m_check(mid, ok, entry=e["id"], state=state, binding=ib, evidence=B.r1.evidence(),
                                  detail=detail)
            if not self.pack.has("derive"):
                return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                                  na_label="PACK_HOOK_MISSING:derive")
            case_m, info = self.pack.derive(A.case_doc, item, d)
            info = info or {}
            case_bytes = json.dumps(case_m, sort_keys=True, indent=1).encode("utf-8")
            ref = _state_rec(self.policy, state)["case_ref"]
            job = self.job_for(dict(e, id=e["id"]), case_m, f"{mid.lower()}-{ref}"[:200], case_bytes, manifest)
            job["job_id"] = f"{job['job_id']}.{mid.lower()}"[:96]
            B = self.analyse(e, name, job, case_m, case_bytes, rerun=False, ref_case=case_m)
            ok_run = B.status("X1") is True
            if mid == "M1":
                t_ok, ag_ok, xm_ok = B.status("T"), B.status("AGREE"), B.status("XM")
                mv = AG.moved(B.state, A.state, self.tol_for(state)) \
                    if (B.state is not None and A.state is not None) else 0.0
                ok = bool(ok_run and t_ok and ag_ok and xm_ok is not False and mv > 1.0)
                detail.update({"run": ok_run, "T": t_ok, "AGREE": ag_ok, "XM": xm_ok, "moved_ratio": mv})
                return MM.m_check(mid, ok, entry=e["id"], state=state, binding=ib, evidence=B.r1.evidence(),
                                  value=mv, threshold=1.0, detail=detail)
            rel = RU.threshold(self.policy, "M", "M2_rel" if mid == "M2" else "M4_rel")
            tol_s = self.tol_for(state)
            dev, missing = MM.relabel_deviation(B.state, A.state, info.get("id_map") if mid == "M2" else None,
                                                keep=lambda nm: AG.quantity_of(nm)[0] in tol_s)
            same_it = (B.outcome or {}).get("iterations") == (A.outcome or {}).get("iterations")
            ok = bool(ok_run and not missing and dev <= rel and same_it)
            detail.update({"run": ok_run, "max_rel": dev, "missing": missing[:5], "same_iterations": same_it})
            return MM.m_check(mid, ok, entry=e["id"], state=state, binding=ib, evidence=B.r1.evidence(),
                              value=dev if math.isfinite(dev) else "inf", threshold=rel, detail=detail)
        except Exception as ex_:  # noqa: BLE001 - a derivation the pack cannot make is NA, never PASS
            return MM.m_check(mid, None, entry=e["id"], state=state, binding=ib, evidence=evid,
                              na_label=f"DERIVE_ERROR:{type(ex_).__name__}"[:60], detail={"message": str(ex_)[:200]})

    # ------------------------------------------------------------------ IES134 mechanical labels
    def ies134_labels(self, analyses) -> list:
        return ies134_labels(self.policy, analyses, self.pack)


def reference_error_check(err: Mapping, *, entry, state, binding, evidence) -> dict:
    """AGREE FAIL with label REFERENCE_ERROR (S9 harden round 2, finding MATH-10): pack.reference raised on a tight
    entry; value '<exception type>: <message>' (also in the detail)."""
    return RU.check("AGREE", "AGREE", "FAIL", state=state, entry=entry, binding=binding, label="REFERENCE_ERROR",
                    value=f"{err.get('exception')}: {err.get('message')}"[:200], evidence=evidence,
                    detail={"reference_error": dict(err)})


def reference_method_failure(ex: BaseException) -> bool:
    """True when an exception of pack.reference declares itself a registered failure of the baseline method (attribute
    method_failure true on the exception or its class, e.g. trusted.ReferenceNotConverged: the tight M2 solve did not
    converge).  S9 harden round 5 (SEC-4): only such an exception makes AGREE NA REFERENCE_UNAVAILABLE on the ies134
    target and an M2 failure in failure_rate; anything else (ModuleNotFoundError, a pack contract error) is
    REFERENCE_ERROR, fail-closed."""
    return getattr(ex, "method_failure", False) is True


def reference_unavailable_check(info: Mapping, *, entry, state, binding, evidence) -> dict:
    """AGREE NA with label REFERENCE_UNAVAILABLE (S9 harden round 4, C3; ies134 target only): the baseline M2 tight
    reference raised (value '<exception type>: <message>') or did not converge (value 'M2 <status>: <message>')."""
    if info.get("exception"):
        val = f"{info.get('exception')}: {info.get('message')}"
    else:
        val = f"M2 {info.get('status')}: {info.get('message')}"
    return RU.check("AGREE", "AGREE", "NA", state=state, entry=entry, binding=binding, label="REFERENCE_UNAVAILABLE",
                    value=val[:200], evidence=evidence, detail={"reference_unavailable": dict(info)})


def _ies_run_record(A, e) -> dict:
    """One IES134 run's outcome for failure_rate (ies134_failure_rates)."""
    un = getattr(A, "ref_unavailable", None)
    err = getattr(A, "ref_error", None)
    m2 = "failed" if un is not None else ("error" if err is not None else "converged")
    conv = (A.outcome or {}).get("converged") is True
    t = [c["status"] for c in A.checks if c.get("entry") == A.name and RU.leaf_of(c["id"]) == "T"
         and c["id"] != "SILENT" and not str(c["id"]).startswith("SILENT")]
    t_ok = "FAIL" not in t and "PASS" in t
    sil = [c for c in A.checks if c.get("entry") == A.name and c["id"] == "SILENT"]
    silent = next((c.get("label") or "SILENT_BAD_STATE" for c in sil if c["status"] == "FAIL"), None)
    ag = [c for c in A.checks if c.get("entry") == A.name and c["id"] == "AGREE"]
    ag_st = ag[0]["status"] if ag else "MISSING"
    ag_lab = ag[0].get("label") if ag else None
    agree_ok = ag_st == "PASS" or (ag_st == "NA" and ag_lab == "REFERENCE_UNAVAILABLE" and un is not None)
    other = sorted({c["id"] for c in A.checks if c.get("entry") == A.name and c.get("binding")
                    and c["status"] == "FAIL" and RU.effect(c) in (RU.RESIDUAL, RU.PLAUSIBILITY, RU.INVALID)
                    and RU.leaf_of(c["id"]) not in ("T", "AGREE")})
    agree_failed = ag_st == "FAIL" and ag_lab != "REFERENCE_ERROR"     # an evaluator-side fault is not the candidate's
    if conv and silent is None and ("FAIL" in t or agree_failed):
        silent = "SILENT_BAD_STATE"              # claimed convergence with a failing T row or AGREE
    ok = bool(conv and t_ok and silent is None and agree_ok and not other)
    outcome = silent if silent else ("success" if ok else "failure")
    info = un or err
    return {"entry": e["id"], "state": e["state"], "start": e.get("sweep_value"), "m2": m2,
            "m2_detail": (f"{info.get('exception') or info.get('status')}: {info.get('message')}"[:200]
                          if info else None),
            "converged": conv, "iterations": (A.outcome or {}).get("iterations"),
            "stop_reason": (A.outcome or {}).get("stop_reason"), "T": "PASS" if t_ok else
            ("FAIL" if "FAIL" in t else "NA"), "AGREE": ag_st, "AGREE_label": ag_lab,
            "other_failures": other[:6], "outcome": outcome}


def ies134_failure_rates(policy: Mapping, analyses: Mapping) -> dict:
    """The IES134 failure rates of the integrated method and the baseline M2 (S9 harden round 4, C3; round 5, SEC-4;
    ies134_transfer.yaml tiers.failure_rate).  Unit: one state (per component; Liu registers one): its deciding run is
    the binding tight entry from the registered start S0 - the entry itself, or for an x0_scale sweep its sub-entry of
    scale 1 - and the other sweep runs are reported (sweep_runs), never counted, so the single M2 reference of a state
    and the candidate are each counted once per state (the sweep is not 4 independent trials).  M2 fails on a state
    when its tight reference did not converge there (AGREE NA REFERENCE_UNAVAILABLE: converged false, or an exception
    marked method_failure, reference_method_failure).  A state whose reference raised anything else (AGREE FAIL
    REFERENCE_ERROR, fail-closed) or whose deciding run did not run is not evaluated.  The candidate succeeds when it
    converged, every T row passed (no T FAIL, some PASS), SILENT passed, AGREE passed - or, where the reference is
    unavailable, AGREE is NA REFERENCE_UNAVAILABLE - and no other binding residual / plausibility / validity leaf of
    the run failed; a run that claims convergence with a failing T row (or AGREE) is SILENT_* (never dropped).  label
    (H-ROBUST): NEGATIVE on any SILENT_* run (deciding or sweep); INCONCLUSIVE when a state was not evaluated;
    SUPPORTED / NEGATIVE when the Wilson 95% intervals are disjoint (lower / higher candidate rate); NO_ADVANTAGE when
    both converge on every state; else INCONCLUSIVE."""
    from . import claims as CL
    want = [e for e in expand_sweeps(JB.plan(policy, "ies134")) if e.get("binding", True)
            and e.get("stop", "tight") == "tight"]
    units: dict = {}
    for e in want:
        u = units.setdefault((e["state"], e["component"]), {"deciding": None, "sweep": []})
        if e.get("sweep_value") is None and u["deciding"] is None:
            u["deciding"] = e
        else:
            u["sweep"].append(e)
    for u in units.values():
        if u["deciding"] is None:
            s0 = [e for e in u["sweep"] if e.get("sweep_axis") == "x0_scale" and _same_value(e.get("sweep_value"), 1.0)]
            if s0:
                u["deciding"] = s0[0]
                u["sweep"] = [e for e in u["sweep"] if e is not s0[0]]
    runs, sweep_runs, missing, why = [], [], [], {}
    for (sid, _comp), u in units.items():
        d = u["deciding"]
        for e in u["sweep"]:
            A = analyses.get(e["id"])
            if A is None or getattr(A, "outcome", None) is None:
                sweep_runs.append({"entry": e["id"], "state": sid, "start": e.get("sweep_value"),
                                   "outcome": "not evaluated"})
            else:
                sweep_runs.append(dict(_ies_run_record(A, e), counted=False))
        if d is None:
            missing.append(sid)
            why[sid] = "no run from the registered start S0"
            continue
        A = analyses.get(d["id"])
        if A is None or getattr(A, "outcome", None) is None:
            missing.append(d["id"])
            why[d["id"]] = "the deciding run did not run"
            continue
        rec = _ies_run_record(A, d)
        if rec["m2"] == "error":
            missing.append(d["id"])
            why[d["id"]] = f"M2 reference error (AGREE FAIL REFERENCE_ERROR): {rec['m2_detail']}"[:240]
            continue
        runs.append(rec)
    n = len(runs)
    kc = sum(1 for r in runs if r["outcome"] != "success")
    kb = sum(1 for r in runs if r["m2"] == "failed")
    lc, uc = CL.wilson(kc, n)
    lb, ub = CL.wilson(kb, n)
    silent_any = any(str(r.get("outcome", "")).startswith("SILENT") for r in runs + sweep_runs)
    if silent_any:
        label = "NEGATIVE"
    elif missing or n == 0:
        label = "INCONCLUSIVE"
    elif uc < lb:
        label = "SUPPORTED"
    elif ub < lc:
        label = "NEGATIVE"
    elif kc == 0 and kb == 0:
        label = "NO_ADVANTAGE"
    else:
        label = "INCONCLUSIVE"
    return {"unit": "state", "n": n, "integrated": {"failures": kc, "wilson95": [lc, uc]},
            "M2": {"failures": kb, "wilson95": [lb, ub]}, "silent": silent_any, "not_evaluated": missing,
            "not_evaluated_reasons": why, "label": label, "runs": runs, "sweep_runs": sweep_runs}


def failure_rate_check(rec: Mapping) -> dict:
    """REPORT check 'F5:IES134.H-ROBUST' (never binding): value = the H-ROBUST label; detail = the record of
    ies134_failure_rates (one counted deciding run per state in runs, the uncounted sweep runs, the Wilson intervals),
    which report.json shows beside the IES134 conclusion (report.h_robust)."""
    return RU.check("F5:IES134.H-ROBUST", "F", "REPORT", binding=False, label=rec["label"], value=rec["label"],
                    detail=dict(rec))


def failure_rate_reason(rec: Mapping) -> str:
    ic, m2 = rec["integrated"], rec["M2"]
    return (f"H-ROBUST {rec['label']}: failures integrated {ic['failures']}/{rec['n']} "
            f"[{ic['wilson95'][0]:.3f}, {ic['wilson95'][1]:.3f}], M2 {m2['failures']}/{rec['n']} "
            f"[{m2['wilson95'][0]:.3f}, {m2['wilson95'][1]:.3f}] (Wilson 95%)"
            + (f"; not evaluated {len(rec['not_evaluated'])}" if rec["not_evaluated"] else ""))


def ies134_labels(policy: Mapping, analyses: Mapping, pack: TrustedPack) -> list:
    """The policy's mechanical IES134 labels that apply (s9_design R8): applicable false -> METHOD_NOT_APPLICABLE;
    'outer passes equal 1' -> every IES134 coordinator entry stopped after at most one outer pass; any other
    'when' (a coupling block exactly zero, a precondition absent) is decided by pack.ies134_rule(rule, ctx)."""
    return ies134_decide(policy, analyses, pack)[0]


def _silent_failed(analyses: Mapping) -> bool:
    return any(c.get("id") == "SILENT" and c.get("status") == "FAIL" for A in analyses.values()
               if (getattr(A, "entry", None) or {}).get("target") == "ies134"
               for c in (getattr(A, "checks", None) or ()))


def ies134_decide(policy: Mapping, analyses: Mapping, pack: TrustedPack) -> tuple:
    """(labels, records): ies134_labels plus one record per registered rule {id, label, hit, decided, by}.  S9 harden
    REPAIR-C (finding MATH-13): a rule neither the evaluator nor pack.ies134_rule can decide is recorded as
    undecided (REPORT check 'F5:IES134.<rule id>' UNDECIDED in the verdict) instead of being dropped; the SILENT_*
    clauses are decided from the checks ('any SILENT_* state' hits on a SILENT failure of an IES134 entry, 'no
    SILENT_* state' misses on one); the precondition on the original verdict is enforced by evaluate_round's refusal
    (it cannot hold once the transfer is judged)."""
    ies = policy.get("ies134") or {}
    if ies.get("applicable") is False:
        return ["METHOD_NOT_APPLICABLE"], [{"id": "applicable", "label": "METHOD_NOT_APPLICABLE", "hit": True,
                                             "decided": True, "by": "policy"}]
    labels, records = [], []
    ctx = {"results": analyses, "policy": policy, "failure_rate": ies134_failure_rates(policy, analyses)}
    silent = _silent_failed(analyses)
    for rule in ies.get("rules") or []:
        when = str(rule.get("when", "")).strip().lower().replace("_", " ")
        hit, by = None, None
        if when in ("outer passes equal 1", "outer passes = 1"):
            co = [A for A in analyses.values() if A.job["component"]["kind"] == "coordinator"
                  and A.entry.get("target") == "ies134" and A.outcome is not None]
            hit, by = bool(co) and all(int(A.outcome.get("iterations") or 0) <= 1 for A in co), "evaluator"
        if hit is None and pack.has("ies134_rule"):
            try:
                hit = pack.ies134_rule(rule, ctx)
            except Exception:  # noqa: BLE001 - an undecidable rule never labels
                hit = None
            by = "pack" if hit is not None else None
        if hit is None and "original validation status is not pass" in when:
            hit, by = False, "refusal"           # evaluate_round refuses a transfer without the original PASS
        if hit is None and "no silent" in when and silent:
            hit, by = False, "checks"
        if hit is None and "any silent" in when and silent:
            hit, by = True, "checks"
        records.append({"id": str(rule.get("id")), "label": rule.get("label"), "hit": hit, "decided": hit is not None,
                        "by": by})
        if hit:
            labels.append(rule["label"])
    return labels, records


def ies134_rule_checks(records) -> list:
    """REPORT checks of the IES134 rules nobody could decide (never binding)."""
    return [RU.check(f"F5:IES134.{r['id']}"[:96], "F", "REPORT", binding=False, label="UNDECIDED",
                     value=str(r.get("label")), detail={"rule": r}) for r in records if not r.get("decided")]


def kit_records_defaults(kit_dir) -> bool:
    """True when the staged kit's driver writes outcome 'defaulted_params' (interface I1): an outcome of that kit
    without the field fails L1 (DEFAULTED_PARAMS_UNKNOWN); outcomes of an older kit are judged without it."""
    try:
        return "defaulted_params" in (Path(kit_dir) / "driver.py").read_text(encoding="utf-8")
    except (OSError, TypeError, ValueError):
        return False


def inner_iterations(carrier_fns: Mapping) -> Optional[int]:
    """Trusted inner iterations of the carrier solves a coordinator replay made (heat/cold: hydraulic Newton steps;
    electric: Newton iterations), from the trusted carrier functions' per-call records; None without records."""
    total, seen = 0, False
    for fn in (carrier_fns or {}).values():
        for rec in getattr(fn, "records", None) or []:
            if "newton_iterations" in rec:
                total += int(rec["newton_iterations"])
                seen = True
            elif "iterations" in rec:
                total += int(rec["iterations"])
                seen = True
    return total if seen else None


def missing_data_entries(policy: Mapping, ledger: Optional[Mapping], cases: Mapping) -> dict:
    """{matrix entry id or state id: [reasons]} of entries that cannot run: the state's case was not provided, or a
    ledger entry with status missing names the entry or the state in its 'affects' list (s9_design
    missing_params_policy: dependent matrix entries are skipped, their gates NOT_EVALUATED, the conclusion
    REPRODUCTION_INCOMPLETE)."""
    out: dict = {}
    for s in policy.get("states") or []:
        if s["case_ref"] not in cases:
            out.setdefault(s["id"], []).append(f"case {s['case_ref']} not provided")
    ids = {e["id"] for e in policy.get("matrix") or []} | {s["id"] for s in policy.get("states") or []}
    for le in (ledger or {}).get("entries") or []:
        if le.get("status") != "missing":
            continue
        for a in le.get("affects") or []:
            if a in ids:
                out.setdefault(a, []).append(f"{le['ledger_id']} {le.get('key')} missing")
    return out


def l1_inputs(inp: EvalInputs, ev: "Evaluation", case_list: list) -> tuple:
    """(ledger, case documents) L1 checks (S9 harden round 3, MATH-3): the original cases on ledger A0; on the ies134
    target the IES134 cases the transfer ran on, with the pack's transfer ledger (pack extra 'ies134_ledger': one entry
    per parameter recomputed from each case's own carrier) added to A0, so a read of a parameter an IES134 case lists
    is ledgered and a read of any other key fails L1 (as on the original target).  A transfer ledger that cannot be
    built leaves A0 alone: the IES134 parameters then fail L1 (their ids are not in A0)."""
    if inp.target != "ies134":
        return inp.ledger, case_list
    docs = [ev.case_docs[s["case_ref"]] for s in inp.policy.get("states") or []
            if s.get("kind") == "ies134" and s["case_ref"] in ev.case_docs]
    if not docs:
        return inp.ledger, case_list
    fn = inp.pack.extra("ies134_ledger")
    led = dict(inp.ledger or {})
    if fn is not None:
        try:
            extra = list((fn(docs) or {}).get("entries") or [])
            led["entries"] = list(led.get("entries") or []) + extra
        except Exception:  # noqa: BLE001 - fails closed: the IES134 parameters are then unledgered
            pass
    return led, docs


def _results_summary(analyses: dict) -> dict:
    out = {}
    for eid, A in analyses.items():
        e = A.entry
        tot = dict((A.r1.counters or {}).get("totals") or {}) if A.r1 is not None else {}
        if A.inner is not None:
            tot["inner_total"] = int(A.inner)
        binding_leaves = [c for c in A.checks if c["binding"] and c["status"] in ("PASS", "FAIL")
                          and RU.effect(c) in (RU.RESIDUAL, RU.PLAUSIBILITY, RU.INVALID)]
        ok = bool(A.outcome is not None and all(c["status"] == "PASS" for c in binding_leaves) and A.evaluable)
        # claims are INCONCLUSIVE when either run of a pair fails F1 or F2 (policies: 'either run fails F1 or F2')
        chain_ok = not any(c["binding"] and c["status"] == "FAIL" and RU.leaf_of(c["id"]) in ("F1", "F2")
                           for c in A.checks)
        coc = []
        for c in A.checks:
            if c["id"] == "F4":
                coc = list((c.get("detail") or {}).get("estimates") or [])
        out[eid] = {"state": e["state"], "component": e["component"], "kind": A.job["component"]["kind"],
                    "start": e.get("start"),
                    "stop": e.get("stop"), "target": e.get("target", "original"), "ok": ok, "chain_ok": chain_ok,
                    "start_pinned": bool(A.start_pinned), "physics_pinned": A.physics_pinned,
                    "converged": (A.outcome or {}).get("converged"), "iterations": (A.outcome or {}).get("iterations"),
                    "counts": tot, "state_obj": A.state, "X": None if A.td is None else A.td.X, "coc": coc,
                    "sweep_value": e.get("sweep_value"), "evidence": A.r1.evidence() if A.r1 else None,
                    "recount": _recount_data(A)}
    return out


def _recount_data(A: Analysis) -> dict:
    """What a report-only claim recount needs (claims.recount_rows): the job's stop rule, the case parameters, the
    layout names and, for a formulation, the candidate's own F at every iterate (from the probe table) with its
    residual blocks and their declared units."""
    so = (A.job or {}).get("solve_opts") or {}
    out = {"tol": so.get("tol"), "strict": bool(so.get("strict", False)), "criterion": so.get("criterion"),
           "norm": so.get("norm"), "params": {p.get("key"): p.get("value") for p in (A.case_doc or {}).get("params")
                                               or [] if isinstance(p, Mapping)},
           "layout_names": list(A.layout.names) if A.layout is not None else None, "F_iter": None, "eq_blocks": None}
    if A.tab is not None and A.eq_blocks is not None and A.td is not None:
        try:
            out["F_iter"] = [np.asarray(A.tab.residual(x), dtype=float) for x in np.asarray(A.td.X, dtype=float)]
            out["eq_blocks"] = [{"name": b.name, "unit": b.unit, "slice": A.eq_blocks.slice(b.name)}
                                for b in A.eq_blocks.blocks]
        except Exception:  # noqa: BLE001 - an iterate without a probed F: no recount
            out["F_iter"] = None
    return out


def _published_ours(ev: Evaluation, analyses: dict, results: dict) -> dict:
    ours = {}
    for pe in ev.policy.get("published") or []:
        v = None
        if ev.pack.has("published_value"):
            try:
                v = ev.pack.published_value(pe, {"results": results, "analyses": analyses, "cases": ev.case_docs})
            except Exception:  # noqa: BLE001
                v = None
        elif str(pe.get("key", "")).endswith(".iterations"):
            st = str(pe["key"]).split("]")[0].replace("result[", "")
            cands = [r for r in results.values() if r["state"] == st and r["ok"]]
            if len(cands) == 1:
                v = cands[0]["iterations"]
        ours[pe["id"]] = v
    return ours


def evaluate_round(inp: EvalInputs, eval_dir, executor: EX.Executor, *, reveal: Optional[Reveal] = None,
                   write: bool = True) -> EvalResult:
    eval_dir = Path(eval_dir)
    eval_dir.mkdir(parents=True, exist_ok=True)
    pins = check_pins(inp)
    ident = candidate_identity(inp)
    if inp.target == "ies134":
        ov = inp.original_verdict
        if ov is None or ov.get("validation_status") != "PASS":
            raise IntegrityError("IES134 transfer needs the original verdict with validation PASS")
    ev = Evaluation(inp, eval_dir, executor)
    checks = []
    case_list = [ev.case_docs[s["case_ref"]] for s in inp.policy.get("states") or []
                 if s.get("kind") == "original" and s["case_ref"] in ev.case_docs]
    sc, sinfo = ST.static_checks(inp.tree, inp.card, inp.card_bytes, case_list, reported_values=inp.reported_values,
                                 ledger=inp.ledger)
    checks += sc
    # S6 (report-only, S9 harden round 2 Q5 / CONF-3 remainder): functions transcribed from the staged trusted root
    checks.append(SIM.s6_check(inp.tree, inp.kit_dir,
                               min_statements=int(RU.threshold(inp.policy, "S", "copy_min_statements"))))
    if inp.target == "ies134":
        if ov.get("candidate_digest") != ident["candidate_digest"] or \
                ov.get("tree_digest", ident["tree_digest"]) != ident["tree_digest"]:
            raise IntegrityError("IES134 transfer must judge the same frozen digest as the original verdict")
    manifest = sinfo["manifest"]
    missing = [f"component {c}" for c in sinfo["missing_components"]]
    entries = expand_sweeps(JB.plan(inp.policy, inp.target))
    analyses = {}
    job_shas = {}
    blocked = missing_data_entries(inp.policy, inp.ledger, inp.cases)
    if sinfo["runnable"]:
        for e in entries:
            cid = e["component"]
            if cid in sinfo["missing_components"]:
                checks.append(RU.check("X1", "X", "NA", state=e["state"], entry=e["id"], binding=e["binding"],
                                       label="COMPONENT_MISSING"))
                continue
            why = blocked.get(e.get("base_id", e["id"])) or blocked.get(e["state"])
            if why:
                checks.append(RU.check("X1", "X", "NA", state=e["state"], entry=e["id"], binding=e["binding"],
                                       label="MISSING_DATA", detail={"missing": why}))
                missing.append(f"data of {e['id']}: {', '.join(why)[:120]}")
                continue
            ref, case_doc, case_bytes = ev.case_of(e["state"])
            if e.get("sweep_axis") == "load_scale":
                if not inp.pack.has("derive"):
                    checks.append(RU.check("X1", "X", "NA", state=e["state"], entry=e["id"], binding=e["binding"],
                                           label="PACK_HOOK_MISSING:derive"))
                    continue
                case_doc, _info = inp.pack.derive(case_doc, {"id": "M1", "kind": "load_scale", "sweep": True},
                                                  {"value": float(e["sweep_value"]), "item": "SWEEP"})
                case_bytes = json.dumps(case_doc, sort_keys=True, indent=1).encode("utf-8")
                ref = f"sweep-{e['id']}"[:200]
            try:
                job = ev.job_for(e, case_doc, ref, case_bytes, manifest)
            except (KeyError, PackHookMissing) as ex_:
                checks.append(RU.check("X1", "X", "NA", state=e["state"], entry=e["id"], binding=e["binding"],
                                       label="NO_JOB", detail={"message": str(ex_)[:200]}))
                missing.append(f"job of {e['id']}")
                continue
            files = x0v = _srec = None
            if e.get("sweep_axis") == "x0_scale" and job["component"]["kind"] == "formulation":
                x0v, files, _srec = ev.sweep_start(e, job, case_doc, case_bytes)
                if x0v is not None:
                    job["x0_vector"] = MM.X0_VECTOR_FILE
                else:
                    job["x0_rule"] = _srec["rule"]   # no vector: the candidate's x0 gets the rule (F1 judges it)
            job_shas[e["id"]] = _sha(JB.canonical_json(job))
            A = ev.analyse(e, e["id"], job, case_doc, case_bytes, rerun=True, files=files, x0_vec=x0v,
                           sweep=_srec if x0v is not None else None)
            analyses[e["id"]] = A
            checks += A.checks
    for eid, A in sorted(analyses.items()):
        e = A.entry
        if e.get("binding", True) and e.get("sweep_value") is None and A.outcome is not None \
                and A.outcome.get("converged") is not True:
            missing.append(f"{eid} did not converge ({A.outcome.get('stop_reason')})")
    results = _results_summary(analyses)
    cchecks, claims = CL.evaluate_claims(inp.policy, results, ev.tol_map, target=inp.target,
                                         values={le.get("key"): le.get("value") for le in
                                                 (inp.ledger or {}).get("entries") or [] if le.get("key")})
    checks += cchecks
    if inp.target == "original" and sinfo["runnable"]:
        checks += ev.metamorphic(analyses, manifest)
    l1_ledger, l1_cases = l1_inputs(inp, ev, case_list)
    checks.append(LC.l1_check(l1_ledger, l1_cases, ev.accessed, inp.source_values,
                              rel=RU.threshold(inp.policy, "L", "value_rel"), defaulted=ev.defaulted,
                              defaults_unknown=ev.defaults_unknown))
    checks.append(LC.l2_check(inp.ledger, case_list))
    stored_modes = getattr(executor, "stored_isolation", None)
    modes = set(ev.job_modes) or ({executor.isolation.mode} if executor.isolation.mode != "trusted-only" else set())
    if stored_modes and executor.isolation.mode == "trusted-only":
        modes = {m for m in modes if m != "trusted-only"} | {stored_modes}
    checks += PR.protocol_checks(inp.protocol, executor.isolation.mode, job_modes=sorted(modes),
                                 work_dir=inp.work_dir, pristine_manifest=inp.pristine_manifest)
    published = []
    revealed = False
    if reveal is not None and inp.target == "original":
        digest = ident["candidate_digest"]       # round 2: the reveal is named by the frozen round's identity
        if reveal.rejudge:
            rdir = Path(reveal.result_dir) / "reveal"
            if not (rdir / f"{digest}.json").is_file() and (rdir / f"{ident['tree_digest']}.json").is_file():
                digest = ident["tree_digest"]    # a reveal made before round 2 (named by the tree digest)
            rv = PB.reread(rdir, digest, inp.policy, loader=reveal.loader, env=reveal.env)
        else:
            rv = PB.reveal_once(Path(reveal.result_dir) / "reveal", digest, inp.policy, loader=reveal.loader,
                                env=reveal.env, policy_sha256=pins["policy_sha256"])
        revealed = True
        matched = PB.match(inp.policy, rv["records"])
        rch, published = PB.r_checks(inp.policy, matched, _published_ours(ev, analyses, results))
        checks += rch
        checks.append(_l3(ev, analyses, matched, rch, manifest, claims))
    evaluable = any(A.evaluable for A in analyses.values() if A.entry.get("binding", True))
    labels = []
    frate = None
    if inp.target == "ies134":
        labels, records = ies134_decide(inp.policy, analyses, inp.pack)
        checks += ies134_rule_checks(records)
        frate = ies134_failure_rates(inp.policy, analyses)          # round 4 (C3): reported with the H-ROBUST label
        checks.append(failure_rate_check(frate))
    dec = VD.decide(checks, target=inp.target, evaluable=evaluable, claims=claims, revealed=revealed,
                    missing=missing, method_defect=inp.method_defect, ies134_labels=labels,
                    exec_override=inp.exec_override)
    if frate is not None:
        dec.reasons.append(failure_rate_reason(frate))
    meta = {"paper_id": inp.paper_id, "run_id": inp.run_id, "round": int(inp.round), "target": inp.target,
            "candidate_digest": ident["candidate_digest"], "tree_digest": ident["tree_digest"],
            "card_sha256": pins["card_sha256"],
            "ledger_sha256": pins["ledger_sha256"], "policy_sha256": pins["policy_sha256"],
            "kit_sha256": pins["kit_sha256"], "evaluator_sha256": pins["evaluator_sha256"],
            "inputs_sha256": _sha(JB.canonical_json({"cases": pins["cases"], "jobs": job_shas})),
            "assumption_set": inp.assumption_set, "host": host_info(),
            "isolation": executor.isolation.mode if executor.isolation.mode in ("bwrap", "sandbox-exec", "none",
                                                                                "trusted-only") else "none",
            "capability": inp.capability}
    v = VD.assemble(meta, checks, dec, claims, published)
    data = VD.verdict_bytes(v)
    if write:
        if reveal is None:                       # eval/r<k>/: the verdict without the R tier (R6)
            VD.write_checks(eval_dir / "checks.jsonl", checks)
            (eval_dir / "verdict.json").write_bytes(data)
        elif not reveal.rejudge:                 # result/: the revealed verdict (R7)
            rd = Path(reveal.result_dir)
            rd.mkdir(parents=True, exist_ok=True)
            VD.write_checks(rd / "checks.jsonl", checks)
            (rd / "verdict.json").write_bytes(data)
    return EvalResult(v, data, checks, results, claims, ev.root_values)


def _claim_runs(policy: Mapping, analyses: Mapping) -> set:
    """Entry ids a registered claim compares (decision.runs when given, else the claimed and compared components on
    the claimed states): their paper-stop runs are rerun at the L3 corners too, so a claim can flip there."""
    out = set()
    for cl in policy.get("claims") or []:
        runs = [r for r in ((cl.get("decision") or {}).get("runs") or []) if isinstance(r, str)]
        comps = set(cl.get("components") or []) | {cl.get("compare_to")}
        for eid, A in analyses.items():
            e = A.entry
            if runs:
                if eid in runs:
                    out.add(eid)
            elif e.get("component") in comps and e.get("state") in set(cl.get("states") or []):
                out.add(eid)
    return out


def _corner_failure(A: Analysis) -> Optional[str]:
    """Why a binding corner run cannot stand in for its base run (None when it can): the job failed X1, returned no
    converged outcome, or failed a binding residual / plausibility / chain leaf (S9 harden REPAIR-C, finding MATH-9:
    a crashed or diverging corner was invisible to L3)."""
    if A.outcome is None:
        return "no outcome"
    if A.outcome.get("converged") is not True:
        return f"did not converge ({A.outcome.get('stop_reason')})"
    bad = sorted({c["id"] for c in A.checks if c.get("binding") and c.get("status") == "FAIL"
                  and (RU.effect(c) in (RU.RESIDUAL, RU.PLAUSIBILITY) or RU.leaf_of(c["id"]) in ("F1", "F2"))})
    return f"failed {', '.join(bad[:6])}" if bad else None


def _l3(ev: Evaluation, analyses: dict, matched: dict, base_r: list, manifest, claims=()) -> dict:
    """L3 at the reveal: every ledger assumption at each end of its range (one at a time) reruns the binding original
    entries whose case it changes (tight entries, and the paper-stop runs of a registered claim).  A flip is a gated
    R leaf that changes status (PASS / FAIL / NA: a leaf the corner can no longer compute counts), a binding claim
    whose conclusion changes (the policies' claim_flip; S9 harden REPAIR-C, finding MATH-2), or a corner run that
    failed (CORNER_FAILED, finding MATH-9).  NA when there is no assumption corner, nothing gated or claimed to
    compare, or no corner changed a case."""
    corners = LC.assumption_corners(ev.inp.ledger)
    gated = {c["id"]: c["status"] for c in base_r if c["binding"] and c["status"] in ("PASS", "FAIL")}
    base_cl = {c["id"]: c["conclusion"] for c in claims or () if c.get("binding", True) is not False}
    if not corners:
        return LC.l3_check(None, 0, error="NO_ASSUMPTION_CORNER")
    if not gated and not base_cl:
        return LC.l3_check(None, 0, error="NOTHING_TO_COMPARE")
    if not ev.pack.has("corner"):
        return LC.l3_check(None, 0, error="PACK_HOOK_MISSING:corner")
    policy = getattr(ev, "policy", None) or {}
    claim_runs = _claim_runs(policy, analyses) if base_cl else set()
    flips, n, compared = [], 0, 0
    cache: dict = {}                     # (entry, corner case sha256) -> Analysis: identical corners run once
    for ent, side, val in corners:
        if _same_value(ent.get("value"), val):
            continue                     # the corner is the registered value (degenerate range, frozen K 'hi')
        corner_an, changed, failed = {}, False, []
        for eid, A in sorted(analyses.items()):
            e = A.entry
            if not e.get("binding", True) or e.get("target") != "original":
                continue
            if e.get("stop") == "paper" and eid not in claim_runs:
                corner_an[eid] = A       # INTEG: gated comparisons are registered on tight runs; paper-stop kept
                continue
            try:
                case_c = ev.pack.corner(A.case_doc, ent, val)
            except Exception:  # noqa: BLE001
                return LC.l3_check(None, n, error="CORNER_ERROR")
            if _case_key(case_c) == _case_key(A.case_doc):
                corner_an[eid] = A       # the corner does not touch this entry's case
                continue
            changed = True
            cb = json.dumps(case_c, sort_keys=True, indent=1).encode("utf-8")
            key = (eid, _case_key(case_c))
            if key not in cache:
                ref = _state_rec(ev.policy, e["state"])["case_ref"]
                job = ev.job_for(e, case_c, f"l3-{ref}"[:200], cb, manifest)
                job["job_id"] = f"{job['job_id']}.l3"[:96]
                name = f"l3.{ent['ledger_id']}.{side}.{e['id']}"[:96]
                cache[key] = ev.analyse(e, name, job, case_c, cb, rerun=False, ref_case=case_c)
                n += 1
            corner_an[eid] = cache[key]
            why = _corner_failure(cache[key])
            if why:
                failed.append(f"{eid} {why}")
        if not changed:
            continue
        compared += 1
        where = f"at {ent['ledger_id']} {side}"
        flips += [f"CORNER_FAILED {f} {where}"[:200] for f in failed]
        res = _results_summary(corner_an)
        if gated:
            rch, _ = PB.r_checks(ev.policy, matched, _published_ours(ev, corner_an, res))
            st = {c["id"]: c["status"] for c in rch}
            for cid, base in sorted(gated.items()):
                now = st.get(cid, "NA")
                if now != base:
                    flips.append(f"{cid} {base}->{now} {where}")
        if base_cl:
            _, cl = CL.evaluate_claims(policy, res, ev.tol_map, target="original",
                                       values={le.get("key"): le.get("value") for le in
                                               (ev.inp.ledger or {}).get("entries") or [] if le.get("key")})
            now_cl = {c["id"]: c["conclusion"] for c in cl}
            for cid, base in sorted(base_cl.items()):
                if now_cl.get(cid, "INCONCLUSIVE") != base:
                    flips.append(f"claim {cid} {base}->{now_cl.get(cid, 'INCONCLUSIVE')} {where}")
    if compared == 0:
        return LC.l3_check(None, n, error="NO_CORNER_CHANGED_A_CASE")
    return LC.l3_check(flips, n)


def _case_key(case_doc) -> str:
    """Digest of a case without its free-text notes (corners of a group, e.g. Liu's 32 resistance coefficients that
    all move the whole pipe group, differ only in the note naming the ledger entry)."""
    return _sha(JB.canonical_json({k: v for k, v in dict(case_doc).items() if k != "notes"}))


def _same_value(a, b) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return a == b


def rejudge(inp: EvalInputs, eval_dir, *, reveal: Optional[Reveal] = None, write: bool = False) -> EvalResult:
    """--trusted-only: the same evaluation from stored, hash-verified job outputs (no child, any platform)."""
    return evaluate_round(inp, eval_dir, EX.StoredExecutor(eval_dir), reveal=reveal, write=write)
