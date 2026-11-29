"""Gate executions: run a registered S6 gate through a compute function, judge it with the registered tolerances
(cases/s6/s6_policy.py gate_passes / within / bound) and log it (rules R1, R3, R5, R6, R8, R9, R13; SO-7).

Every call writes exactly one record and one shard line per gate, whatever happens: a pass, a fail, a blocked gate
(not_run), a compute function that raised (error), an execution the harness cannot accept (invalid: no repository
provenance, a snapshot that differs from its stamp, arrays that do not line up, an unknown quantity, an element
exception outside its registered members, ...). The caller never sees a verdict that is not on disk.

Complete versus partial (rules R3, R13). An execution is complete when it is not invalid and
  - it returned every entry of the gate's tolerance map (and the extra entries its registration names,
    xval.registered.GATE_EXTRAS),
  - it covered the registered states (gate states, the registered sample, the case file's states, or the registered
    states of a case without a file, xval.registered.CASE_STATES / GATE_STATES), and reported them,
  - it reported every registered run setting of the gate with the concrete values the policy text fixes
    (xval.registered.SETTING_CHECKS) and no other setting,
  - every shared input it reported has a hash and an origin (rule R8),
  - the caller declared no partial reason.
Otherwise it is partial: logged with its outcome, never R3's verdict. exploratory=True labels a run, it does not
exempt it: an exploratory run that is complete is a complete run (R3 counts the first complete run).

An engine run setting whose solve reports converged False makes the execution partial (decision D2, the same rule as an
external code that misses external_tight). The round-off floors iescore_electric_tight_floor / external_tight_floor are
checked as xval.registered describes (decision D3).

Private records (decision D6): the executions of a case in PRIVATE_CASES (the D1 case honglin_d1/heat: SO-4 lets the
public tree carry only the record's hash) are written to <results>/private/ (records/<gate>/<id>.json, its side files
and executions_<area>.jsonl, the same layout), a removable RELEASE_LICENSING item; the public manifest keeps, for them,
only the gate id, outcome, flags and record sha256 (xval.manifest).

Environment of external interpreters (decision D7): every code entry of a record that names its interpreter
('executable' or 'interpreter', a file) gets the sha256 of `conda list --explicit` and of `pip freeze` of that
interpreter's environment (codes.<code>.env_identity), and every work log a compute function hands back
(Result.logs: paths or {'name', 'data'}) is hashed into the record, with a copy as a side file up to LOG_COPY_MAX bytes,
before the caller deletes its work directory. The logs are kept on every path: a compute function that raises (or
returns Blocked) after writing logs attaches them to the exception (attach_logs(exc, logs), attribute xval_logs), and an
execution logged invalid keeps the side files of its logs. A log of a case that is not public is copied only when the
record goes to the private tree; otherwise it is hashed only (a server log can print the case's data), so no
non-public data enters the public results tree through a log.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import shlex
import subprocess
import sys
import traceback
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path

from .policy import POLICY_DIR, REPO, PolicyError, PolicySet, helper, rel_to
from .provenance import Provenance, code_identity, harness_identity, sha256_file, utc_now
from .registered import (FLOOR_OVERRIDES, FLOOR_SETTINGS, SETTING_CHECKS, check_setting_values, check_subset_members,
                         extra_keys, floor_overrides, gate_extras, registered_states)
from .store import (DEFAULT_RESULTS, GENERATED_ID_RE, PRIVATE_CASES, PRIVATE_DIR, Store, dumps, is_execution_id,
                    side_suffix)

RECORD_SCHEMA = "ai4r-s6-xval-record"
RECORD_VERSION = 1
XVAL_VERSION = "1.3.1"
GATE_ENV = "AI4R_S6_GATE_RUN"
OUTCOMES = ("pass", "fail", "not_run", "error", "invalid")
MAX_LIST = 50
LOG_COPY_MAX = 2 * 1024 * 1024           # work logs up to this size are copied into the record's side files


def attach_logs(exc: BaseException, logs) -> BaseException:
    """Hand the work logs written before a failure to the harness (decision D7): run_gate hashes them (and copies them
    where the case allows) into the error / not_run record. Returns exc, so `raise attach_logs(RuntimeError(...), logs)`
    works; logs already attached are kept (the new ones are appended)."""
    if logs:
        prev = list(getattr(exc, "xval_logs", None) or [])
        try:
            exc.xval_logs = prev + list(logs)
        except AttributeError:                       # exceptions without a __dict__: nothing can be attached
            pass
    return exc


class Blocked(Exception):
    """Raise (or return an instance) from a compute function when the gate cannot be run as registered (missing
    feature, wrong or missing data, external code unavailable): the execution is logged not_run with the reason."""

    def __init__(self, reason):
        super().__init__(str(reason))
        self.reason = str(reason)


@dataclass
class Result:
    """What a compute function returns (a dict with the same keys is accepted too).

    engine, reference  {quantity: value or sequence of element values}, aligned element by element, all states
                       concatenated; set quantities (heat_reversed_pipe_set) as Python sets; an extra entry or element
                       exception of the gate's registration under its key (xval.registered.GATE_EXTRAS:
                       'table:gen_Pg', 'gas_f_m3_h@zero_demand_leaves', ...)
    states             the state ids covered (sample timestamps 'YYYY-MM-DD HH:MM' for a sample gate)
    settings           {run setting name: {key: concrete value}} as used (merged over run_gate(settings=...))
    codes              {code: version or {version, ...}} of the codes that ran
    shared_inputs      {name: {"array": seq | "path": file | "sha256": hex, "origin": text}} (rule R8)
    inputs, outputs    file paths read / written (hashed into the record)
    elements           {quantity: [element labels]} aligned with engine[quantity]
    deviations         [{"state": id, "reason": text}] recorded deviations (samples.*.deviation_rule)
    fallback           reason when the gate's registered fallback tolerances apply (counts_as_tier none)
    notes, extra       free text / JSON-able metadata (iteration counts, achieved residuals, ...)
    logs               work logs of the run (paths, or {"name": text, "data": bytes or text}) that the caller deletes
                       afterwards: hashed into the record and copied as side files up to LOG_COPY_MAX (decision D7)
    """
    engine: dict
    reference: dict
    states: list = None
    settings: dict = None
    codes: dict = None
    shared_inputs: dict = None
    inputs: list = None
    outputs: list = None
    elements: dict = None
    deviations: list = None
    fallback: str = None
    notes: str = None
    extra: dict = None
    logs: list = None


def _as_result(obj):
    if isinstance(obj, Result):
        return obj
    if isinstance(obj, dict):
        names = {f.name for f in fields(Result)}
        unknown = set(obj) - names
        if unknown:
            raise ValueError(f"compute function returned unknown keys {sorted(unknown)}")
        return Result(**obj)
    raise ValueError(f"compute function returned {type(obj).__name__}, not a Result, a dict or Blocked")


def _not_converged(values: dict):
    """Text naming what did not converge in an engine setting's reported values (decision D2), or None: 'converged'
    False, or a False among its per-state flags (list or dict), or 'n_not_converged' > 0."""
    if not isinstance(values, dict):
        return None
    c = values.get("converged")
    bad = None
    if isinstance(c, dict):
        bad = sorted(str(k) for k, v in c.items() if not bool(v))
    elif isinstance(c, (list, tuple)):
        bad = [str(i) for i, v in enumerate(c) if not bool(v)]
    elif c is not None and not bool(c):
        bad = ["converged False"]
    n = values.get("n_not_converged")
    if isinstance(n, (int, float)) and n > 0:
        bad = (bad or []) + [f"n_not_converged {n}"]
    return ", ".join(bad[:10]) if bad else None


def state_of_label(label: str, states) -> str | None:
    """The state a per-state label names: the state itself or '<state>:<anything>' (the longest such state), else
    None. States may hold ':' themselves (sample times 'YYYY-MM-DD HH:MM')."""
    lab = str(label)
    best = None
    for s in states or []:
        s = str(s)
        if (lab == s or lab.startswith(s + ":")) and (best is None or len(s) > len(best)):
            best = s
    return best


def per_state_coverage(named, expected) -> dict:
    """{expected, covered, missing, outside} of the states some per-state entries name against the expected states
    (expected None: nothing to check, missing and outside empty)."""
    named = [str(s) for s in named]
    if expected is None:
        return {"expected": None, "covered": len(set(named)), "missing": [], "outside": [], "checked": False}
    exp = [str(s) for s in expected]
    have, eset = set(named), set(exp)
    return {"expected": len(exp), "covered": len(have & eset), "missing": [s for s in exp if s not in have][:MAX_LIST],
            "outside": sorted(have - eset)[:MAX_LIST], "checked": True}


_PYTEST_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS)\s+(\S+)")


def pytest_outcomes(text: str) -> dict:
    """{node id: PASSED | FAILED | ERROR | XFAIL | XPASS} from the short test summary of `pytest -rA`."""
    out = {}
    for line in text.splitlines():
        m = _PYTEST_LINE.match(line.strip())
        if m:
            out[m.group(2)] = m.group(1)
    return out


class Harness:
    """One results tree, one policy directory, one provenance source. xval.run_gate() etc. use the default
    instance (repository results tree, cases/s6, real provenance); tests build their own."""

    def __init__(self, repo: Path = REPO, results: Path | None = None, policy_dir: Path | None = None,
                 provenance=None):
        self.repo = Path(repo)
        self.results_root = Path(results) if results else DEFAULT_RESULTS
        self.results_default = self.results_root.resolve() == DEFAULT_RESULTS.resolve()
        self.store = Store(self.results_root)
        self.private_store = Store(self.results_root / PRIVATE_DIR)
        self.policy_dir = Path(policy_dir) if policy_dir else POLICY_DIR
        self.policies = PolicySet(self.policy_dir, self.repo)
        self.prov = provenance or Provenance(self.repo, self.results_root)
        self.s6 = helper()

    # ================================================================== helpers
    def new_id(self) -> str:
        """A generated execution id (xval.store.GENERATED_ID_RE): UTC time, host alias, 8 random hex digits."""
        t = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        host = re.sub(r"[^a-z0-9]", "", str(self.prov.host_state().get("alias", "")).lower())[:12] or "host"
        eid = f"{t}Z-{host}-{secrets.token_hex(4)}"
        if not GENERATED_ID_RE.match(eid):                   # the record-name rule of xval.store depends on it
            raise RuntimeError(f"generated execution id {eid!r} does not match xval.store.GENERATED_ID_RE")
        return eid

    @staticmethod
    def _named_id(eid) -> str:
        """A logger's own execution id (log_partial / log_imported) must be an id the store lists records under
        (xval.store.is_execution_id: no '.', so that <id>.json is a record and <id>.<suffix> a side file)."""
        if not is_execution_id(eid):
            raise ValueError(f"execution id {eid!r}: letters, digits, '_' and '-' only, starting with a letter or "
                             "digit (xval.store.NAMED_ID_RE); a '.' would make its records unrecognisable")
        return eid

    def policy_file(self, which=None):
        """The policy file named by path, version or None (newest); its sidecar must match (rules R1, R11)."""
        if which is None:
            pf = self.policies.current
        else:
            pf = self.policies.by_version(which) or next(
                (f for f in self.policies.files if f.rel == str(which) or f.path.name == Path(str(which)).name), None)
            if pf is None:
                raise PolicyError(f"no registered policy file {which!r} in {self.policy_dir}")
        if not pf.sidecar_ok:
            raise PolicyError(f"{pf.rel}: LF sha256 {pf.sha256} differs from its sidecar {pf.sidecar_sha256} "
                              "(rules R1, R11): the registration cannot be trusted, nothing was run")
        return pf

    @staticmethod
    def is_private(case_or_id) -> bool:
        """A case whose records go to the private tree (decision D6; xval.store.PRIVATE_CASES)."""
        cid = case_or_id.get("case_id") if isinstance(case_or_id, dict) else case_or_id
        return cid in PRIVATE_CASES

    def store_for(self, rec: dict) -> Store:
        return self.private_store if rec.get("private") else self.store

    @staticmethod
    def _copy_logs(rec: dict) -> bool:
        """Work logs are copied into the record's side files only where the record may hold the case's data: a public
        case, or a record of the private tree (decision D6); otherwise they are hashed only."""
        return bool(rec.get("private")) or bool((rec.get("case") or {}).get("public"))

    def _failure_logs(self, rec: dict, exc) -> dict | None:
        """Decision D7 on the error / not_run paths: the logs a compute function attached to its exception."""
        logs = getattr(exc, "xval_logs", None)
        if not logs:
            return None
        try:
            rec["work_logs"], side = self._logs(logs, self._copy_logs(rec))
        except Exception as e:  # noqa: BLE001 - a log that cannot be read must not lose the record
            rec["work_logs"] = [{"error": f"{type(e).__name__}: {e}"}]
            return None
        return side

    def _logs(self, logs, copy: bool = True) -> tuple:
        """([{name, sha256, bytes, path?, copied}], {side suffix: bytes}) of the work logs a run handed back; with
        copy False (a case that is not public, record in the public tree) the logs are hashed only."""
        import hashlib
        out, side = [], {}
        for i, lg in enumerate(logs or []):
            if isinstance(lg, dict):
                name, data, path = str(lg.get("name") or f"log{i}"), lg.get("data"), None
                data = data.encode("utf-8") if isinstance(data, str) else bytes(data or b"")
            else:
                path = Path(lg)
                path = path if path.is_absolute() else self.repo / path
                name = path.name
                if not path.is_file():
                    out.append({"name": name, "path": rel_to(path, self.repo), "missing": True})
                    continue
                data = path.read_bytes()
            ent = {"name": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            if path is not None:
                ent["path"] = rel_to(path, self.repo)
            if not copy:
                ent["copied_as"] = None
                ent["note"] = ("hash only: the case is not public and the record is in the public tree (a server log "
                               "can print the case's data)")
            elif len(data) <= LOG_COPY_MAX:
                safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:60] or "log"
                suffix = side_suffix(f"log{i}.{safe}")       # never '.json': a side file is not a record (1.3.1)
                side[suffix] = data
                ent["copied_as"] = suffix
            else:
                ent["copied_as"] = None
                ent["note"] = f"larger than {LOG_COPY_MAX} bytes: hash only"
            out.append(ent)
        return out, side

    def _external_envs(self, rec: dict) -> None:
        """Decision D7: the env identity (sha256 of `conda list --explicit` and of `pip freeze`) of every external
        interpreter a code entry names ('executable' / 'interpreter'), unless the entry already carries it."""
        ident = getattr(self.prov, "interpreter_identity", None)
        if ident is None:
            return
        seen = {}
        for code, ent in (rec.get("codes") or {}).items():
            if not isinstance(ent, dict) or "env_identity" in ent or (
                    isinstance(ent.get("env"), dict) and ent["env"].get("pip_freeze_sha256")):
                continue                                     # already carries its env identity (e.g. ANDES)
            exe = ent.get("executable") or ent.get("interpreter")
            if not exe or not isinstance(exe, str):
                continue
            if exe not in seen:
                try:
                    seen[exe] = ident(exe)
                except Exception as e:  # noqa: BLE001 - provenance capture must never abort the log
                    seen[exe] = {"error": repr(e)}
            ent["env_identity"] = seen[exe]

    def _refuse_unofficial_tree(self):
        """A gate of the registered policy is executed only into the repository's own results tree (the one the
        manifest reads): a run into another tree would be an execution that SO-7 never lists."""
        if self.policy_dir.resolve() == POLICY_DIR.resolve() and not self.results_default:
            raise PolicyError(f"gates of the registered policy ({POLICY_DIR}) run only into {DEFAULT_RESULTS}, not "
                              f"{self.results_root}: every execution must be in the log the manifest reads (SO-7)")

    def _gate(self, pf, gate_id):
        if gate_id not in pf.index:
            raise PolicyError(f"{gate_id} is not a gate of {pf.rel} (policy_version {pf.version})")
        return pf.index[gate_id]

    def gate_entries(self, gate_id: str, policy=None) -> dict:
        """{entry: tolerance} that a complete run of the gate returns: its tolerance map plus the extra entries its
        registration names (with the bound read from the pinned table). For the run agents' convenience."""
        pf = self.policy_file(policy)
        case, gate = self._gate(pf, gate_id)
        out = dict(gate.get("tolerances") or {})
        for k, x in gate_extras(gate, case, self.repo, sha256_file).items():
            out[k] = x["tolerance"]
        return out

    def _case_info(self, case) -> tuple:
        """(case entry for the record, invalid reason or None)."""
        info = {"case_id": case["case_id"], "file": case.get("file"), "data_status": case["data_status"],
                "public": case["public"], "label": case.get("label"), "carriers": case.get("carriers"),
                "file_sha256": None, "file_sha256_lf": None}
        bad = None
        f = case.get("file")
        if f:
            p = self.repo / f
            if p.is_file():
                info["file_sha256"] = sha256_file(p)
                info["file_sha256_lf"] = sha256_file(p, lf=True)
                # a case kept elsewhere in the repository whose data_source pins one sha256: the file must carry it
                pins = sorted(set(re.findall(r"\b[0-9a-f]{64}\b", str(case.get("data_source", "")))))
                if case["data_status"] == "in_repo_elsewhere" and len(pins) == 1:
                    ok = pins[0] in (info["file_sha256"], info["file_sha256_lf"])
                    info["file_pin"] = {"sha256": pins[0], "matches": ok, "basis": "the case's data_source"}
                    if not ok:
                        bad = f"case file {f} does not carry the sha256 {pins[0]} its data_source pins"
            elif case["data_status"] != "to_be_imported":
                bad = f"case file {f} is missing"
        else:
            info["file_note"] = "no case file in the policy (data pinned in the case's data_source or external)"
        return info, bad

    def _hash_paths(self, paths) -> list:
        out = []
        for p in paths or []:
            q = Path(p)
            q = q if q.is_absolute() else self.repo / q
            ent = {"path": rel_to(q, self.repo)}
            if q.is_file():
                ent.update(sha256=sha256_file(q), bytes=q.stat().st_size)
            else:
                ent["missing"] = True
            out.append(ent)
        return out

    def _shared(self, spec) -> tuple:
        import hashlib

        import numpy as np
        out, problems = {}, []
        for name, s in (spec or {}).items():
            s = s if isinstance(s, dict) else {"value": s}
            ent = {"origin": s.get("origin")}
            if "array" in s:
                arr = np.ascontiguousarray(np.asarray(s["array"], dtype="<f8"))
                ent.update(sha256=hashlib.sha256(arr.tobytes()).hexdigest(), n=int(arr.size),
                           hash_basis="float64 little-endian C-order bytes")
            elif "path" in s:
                ent.update(self._hash_paths([s["path"]])[0])
            elif "sha256" in s:
                ent["sha256"] = s["sha256"]
            else:
                problems.append(f"shared input {name}: no array, path or sha256 (rule R8)")
            if not ent.get("origin"):
                problems.append(f"shared input {name}: origin not stated (rule R8)")
            out[name] = ent
        return out, problems

    def _base(self, pf, gate_id, case, gate, eid, area, started, repo_state, command, run_label, kind="gate_execution",
              historical=False):
        defs = pf.doc.get("definitions", {})
        if historical:
            case_info = {k: case.get(k) for k in ("case_id", "file", "data_status", "public", "label", "carriers")}
            case_info["file_sha256"] = None
            case_info["file_note"] = "historical run: the case file of the tree that ran was not recorded"
            host, env, harness = {}, {}, {"xval_version": XVAL_VERSION}
        else:
            case_info, _ = self._case_info(case)
            host, env, harness = self.prov.host_state(), self.prov.env_state(), \
                {"xval_version": XVAL_VERSION, **harness_identity()}
        return {
            "record_schema": RECORD_SCHEMA, "record_version": RECORD_VERSION, "record_kind": kind,
            "execution_id": eid, "gate_id": gate_id, "area": area,
            "policy": pf.cite(),
            "registration": {"digest": pf.digest(gate_id),
                             "basis": "sha256 of the canonical JSON of s6_policy.gate_registration (rule R13)"},
            "stage": gate.get("stage"), "tier": gate.get("tier"), "kind": gate.get("kind"),
            "label": {"key": gate.get("label"), "text": (defs.get("record_labels") or {}).get(gate.get("label"))},
            "report_only": bool(gate.get("report_only")), "signoff_eligible": gate.get("signoff_eligible", True),
            "case": case_info, "run_label": run_label,
            "started_utc": started, "ended_utc": None,
            "command": command if command is not None else " ".join(shlex.quote(a) for a in sys.argv),
            "cwd": None if historical else os.getcwd(),
            "host": host, "env": env, "repo": repo_state,
            "codes": {}, "run_settings": {}, "states": {}, "quantities": {}, "not_evaluated": [],
            "gate_verdict": {"passed": None, "basis": None, "evaluated": [], "decides": False},
            "outcome": None, "evidence_class": "R",
            "flags": {"complete": False, "partial": False, "exploratory": False, "invalid": None},
            "partial_reasons": [], "blocked_reason": None, "error": None,
            "shared_inputs": {}, "inputs": [], "outputs": [], "deviations": [], "fallback": None,
            "notes": None, "extra": {},
            "gate_env": {"preset": None if historical else os.environ.get(GATE_ENV), "set_by_harness": False},
            "harness": harness,
            "results_root_default": None if historical else self.results_default,
            "private": self.is_private(case),
        }

    def _write(self, rec: dict, diff: bytes | None, side: dict | None = None) -> dict:
        gid, eid = rec["gate_id"], rec["execution_id"]
        store = self.store_for(rec)
        if diff:
            p = store.write_side(gid, eid, "diff", diff)
            rec["repo"] = dict(rec["repo"], diff_file=store.rel(p))
        for suffix, data in (side or {}).items():
            suffix = side_suffix(suffix)
            p = store.write_side(gid, eid, suffix, data)
            rec.setdefault("side_files", {})[suffix] = store.rel(p)
        path, sha = store.write_record(gid, eid, rec)
        store.append_line(store.shard(rec["area"]), {
            "execution_id": eid, "gate_id": gid, "area": rec["area"], "record_kind": rec["record_kind"],
            "policy_version": rec["policy"]["policy_version"], "policy_sha256": rec["policy"]["sha256"],
            "registration_digest": rec["registration"]["digest"], "outcome": rec["outcome"], "flags": rec["flags"],
            "started_utc": rec["started_utc"], "ended_utc": rec["ended_utc"],
            "host": (rec.get("host") or {}).get("alias"), "record": store.rel(path), "record_sha256": sha})
        out = json.loads(dumps(rec))
        out["record_path"] = str(path)
        out["record_sha256"] = sha
        return out

    def _after_run(self, rec: dict) -> None:
        """Re-read the tree after the computation; a tree that changed while the gate ran is recorded (the manifest
        lists it), so the record never silently names a tree other than the one that ran."""
        before = rec.get("repo") or {}
        try:
            after, _, bad = self.prov.repo_state()
        except Exception as e:  # noqa: BLE001 - provenance capture must never abort the log
            rec["repo_after"] = {"error": repr(e)}
            return
        keys = ("commit", "diff_sha256", "untracked_sha256")
        rec["repo_after"] = {k: after.get(k) for k in keys}
        if after.get("source") == "stamp":
            rec["repo_after"].update(tree_verified=after.get("tree_verified"),
                                     n_tree_mismatch=after.get("n_tree_mismatch"))
        changed = any(before.get(k) != after.get(k) for k in keys) or (
            before.get("source") == "stamp" and bool(before.get("tree_verified")) != bool(after.get("tree_verified")))
        rec["repo_after"]["changed_during_run"] = bool(changed)
        if bad:
            rec["repo_after"]["invalid_after"] = bad

    # ================================================================== evaluation
    def _metrics(self, tol, e, r, labels, private) -> dict:
        s6 = self.s6
        if tol.get("exact"):
            m = {"equal": s6.gate_passes({"q": tol}, {"q": e}, {"q": r})}
            if isinstance(e, (set, frozenset)) or isinstance(r, (set, frozenset)):
                se, sr = set(e), set(r)
                m["engine_only"] = sorted(se - sr, key=repr)[:MAX_LIST]
                m["reference_only"] = sorted(sr - se, key=repr)[:MAX_LIST]
            if not private:
                m["engine"], m["reference"] = e, r
            return m
        ev, rv = s6._elements(e, "engine"), s6._elements(r, "reference")
        if len(ev) != len(rv):
            raise ValueError(f"{len(ev)} engine values for {len(rv)} reference values")
        if labels is not None and len(labels) != len(ev):
            raise ValueError(f"{len(labels)} element labels for {len(ev)} values")
        d = [abs(a - b) for a, b in zip(ev, rv)]
        fin = [i for i in range(len(d)) if math.isfinite(d[i]) and math.isfinite(rv[i])]
        m = {"n": len(d), "nonfinite": len(d) - len(fin), "max_abs_diff": max((d[i] for i in fin), default=None)}
        worst = None
        if "min_abs" in tol:
            m["ratio_to_min_abs"] = None if m["max_abs_diff"] is None else m["max_abs_diff"] / tol["min_abs"]
            if fin:
                worst = max(fin, key=lambda i: d[i])
        else:
            ratios = {}
            for i in fin:
                b = s6.bound(tol, rv[i])
                ratios[i] = d[i] / b if b > 0 else (0.0 if d[i] == 0 else math.inf)
            m["max_ratio_to_bound"] = max(ratios.values(), default=None)
            m["n_outside_bound"] = sum(1 for a, b in zip(ev, rv) if not s6.within(tol, a, b))
            if fin:
                worst = max(fin, key=lambda i: ratios[i])
        if worst is not None:
            w = {"index": worst, "abs_diff": d[worst]}
            if "min_abs" not in tol:
                w["bound"] = s6.bound(tol, rv[worst])
            if labels is not None:
                w["element"] = labels[worst]
            if not private:
                w["engine"], w["reference"] = ev[worst], rv[worst]
            m["worst"] = w
        return m

    def _evaluate(self, gate, case, res, rec) -> list:
        """Fill rec['quantities'], ['not_evaluated'], ['gate_verdict'], ['fallback']; return invalid reasons
        (partial reasons are appended to rec['partial_reasons'])."""
        s6, bad = self.s6, []
        base, sources = dict(gate["tolerances"]), {q: "gate" for q in gate["tolerances"]}
        if res.fallback:
            fb = gate.get("fallback")
            if not fb:
                return [f"fallback reported ({res.fallback}) but the gate registers none"]
            base.update(fb["tolerances"])
            sources.update({q: "fallback" for q in fb["tolerances"]})
            rec["fallback"] = {"reason": res.fallback, "condition": fb.get("condition"),
                               "counts_as_tier": fb.get("counts_as_tier")}
        tol_map = dict(base)
        try:
            extras = gate_extras(gate, case, self.repo, sha256_file)
        except ValueError as e:
            return [str(e)]
        for k, x in extras.items():
            tol_map[k] = x["tolerance"]
            sources[k] = x["source"]
        eng, ref = dict(res.engine or {}), dict(res.reference or {})
        if set(eng) != set(ref):
            return [f"engine and reference name different quantities: {sorted(set(eng) ^ set(ref))}"]
        unknown = sorted(set(eng) - set(tol_map))
        if unknown:
            return [f"quantities not registered for {gate['gate_id']}: {unknown} (registered: {sorted(tol_map)})"]
        labels = dict(res.elements or {})
        part, inv = check_subset_members(extras, set(eng), labels)
        rec["partial_reasons"] += part
        if inv:
            return inv
        evaluated = [q for q in tol_map if q in eng]
        missing = [q for q in tol_map if q not in eng]
        rec["not_evaluated"] = missing
        if missing:
            rec["partial_reasons"].append(f"quantities not evaluated: {missing}")
        if not evaluated:
            return ["no registered quantity returned"]
        private = not rec["case"]["public"]
        for q in evaluated:
            tol = tol_map[q]
            ent = {"tolerance": tol, "tolerance_source": sources[q]}
            if extras.get(q, {}).get("members"):
                ent["members"] = extras[q]["members"]
            try:
                ent.update(self._metrics(tol, eng[q], ref[q], labels.get(q), private))
                ent["passed"] = bool(s6.gate_passes({q: tol}, {q: eng[q]}, {q: ref[q]}))
            except (ValueError, TypeError) as e:
                bad.append(f"{q}: {e}")
                ent["passed"] = None
            rec["quantities"][q] = ent
        if bad:
            return bad
        verdict = s6.gate_passes({q: tol_map[q] for q in evaluated}, {q: eng[q] for q in evaluated},
                                 {q: ref[q] for q in evaluated})
        rec["gate_verdict"] = {"passed": bool(verdict), "basis": "s6_policy.gate_passes", "evaluated": evaluated,
                               "decides": False}
        return []

    def expected_states(self, pf, case, gate) -> tuple:
        """(registered state ids or None, basis) of a gate: its sample, its states list, the registered states of
        the gate (GATE_STATES), the case file's states, or the registered states of its case (CASE_STATES).
        Raises ValueError when the registered sample or state file is missing or not the registered file."""
        s6 = self.s6
        if gate.get("sample"):
            smp = (pf.doc.get("samples") or {}).get(gate["sample"])
            path = self.repo / smp["file"]
            if not path.is_file() or s6.policy_sha256(path) != smp["sha256"]:
                raise ValueError(f"sample {gate['sample']}: {smp['file']} is missing or not the registered file")
            expected = [ln.split("\t")[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()
                        if ln.strip() and not ln.lstrip().startswith("#")]
            if len(expected) != smp["count"]:
                raise ValueError(f"sample {gate['sample']}: {len(expected)} entries, registered count {smp['count']}")
            return expected, f"samples.{gate['sample']} ({smp['file']}, count {smp['count']})"
        if gate.get("states", "all") != "all":
            return [str(s) for s in gate["states"]], "gate states"
        lf = (lambda p: sha256_file(p, lf=True))
        from .registered import GATE_STATES
        if gate["gate_id"] in GATE_STATES:
            st, basis = registered_states(pf.doc, case, gate, self.repo, lf)
            if st is not None:
                return st, basis
        if case.get("file") and (self.repo / case["file"]).is_file():
            try:
                doc = json.loads((self.repo / case["file"]).read_text(encoding="utf-8"))
                sts = doc.get("states") if isinstance(doc, dict) else None
                if isinstance(sts, list) and sts and all(isinstance(s, dict) and "state_id" in s for s in sts):
                    return [str(s["state_id"]) for s in sts], f"case file states ({case['file']})"
            except ValueError:
                pass
        return registered_states(pf.doc, case, gate, self.repo, lf)

    def _check_states(self, gate, case, pf, declared, rec) -> list:
        """Fill rec['states']; append partial reasons; return invalid reasons."""
        try:
            expected, basis = self.expected_states(pf, case, gate)
        except ValueError as e:
            return [str(e)]
        if declared is None:
            rec["states"] = {"declared": None, "verified": False, "basis": basis}
            rec["partial_reasons"].append("states not reported (rule R3: a complete run covers the registered states)")
            return []
        declared = [declared] if isinstance(declared, str) else [str(s) for s in declared]
        if expected is None:
            rec["states"] = {"declared": declared[:MAX_LIST], "declared_count": len(declared), "verified": False,
                             "basis": basis or "no registered state list for this case: declared states recorded"}
            if not declared:
                rec["partial_reasons"].append("no state declared")
            return []
        exp, dec = set(expected), set(declared)
        missing = [s for s in expected if s not in dec]
        extra = [s for s in declared if s not in exp]
        rec["states"] = {"declared_count": len(declared), "expected_count": len(expected), "basis": basis,
                         "verified": not missing and not extra, "missing": missing[:MAX_LIST],
                         "outside_registration": extra[:MAX_LIST]}
        if len(expected) <= MAX_LIST:
            rec["states"]["declared"] = declared
        if missing:
            rec["partial_reasons"].append(f"{len(missing)} of {len(expected)} registered states not covered")
        if extra:
            rec["partial_reasons"].append(f"states outside the registration compared: {extra[:5]}")
        return []

    def _check_settings(self, gate, pf, declared, reported, rec, shared=None, case=None, states=None) -> list:
        merged = {}
        for src in (declared or {}, reported or {}):
            for name, vals in src.items():
                vals = vals if isinstance(vals, dict) else {"value": vals}
                merged.setdefault(name, {}).update(vals)
        registered = list(gate.get("run_settings") or [])
        settings = pf.doc.get("run_settings") or {}
        out, reasons = {}, []
        # decision D3: under external_tight_floor the external codes' own stopping tolerances are checked against the
        # floor (FLOOR_OVERRIDES), when that setting's registered text is the one the harness checks
        floor_mode = ("external_tight_floor" in registered and "external_tight_floor" in settings
                      and check_setting_values("external_tight_floor",
                                               (settings.get("external_tight_floor") or {}).get("what", ""), {})[0])
        for name in registered:
            rs = settings.get(name) or {}
            ent = {"lineage": rs.get("lineage"), "carrier": rs.get("carrier"), "purpose": rs.get("purpose"),
                   "values": merged.get(name)}
            if name not in merged:
                ent["check"] = "not reported"
                reasons.append(f"run setting {name} not reported")
            else:
                over = None
                if floor_mode and name in FLOOR_OVERRIDES:
                    over, prob = floor_overrides(name, merged.get("external_tight_floor") or {})
                    if prob:
                        reasons.append(prob)
                    ent["floor_override"] = {k: [op, v] for k, (op, v) in over.items()}
                applied, problems, checked = check_setting_values(name, rs.get("what", ""), merged[name], over)
                ent["check"] = checked if applied else "no registered value to check"
                reasons += problems
                if not applied and name in FLOOR_SETTINGS and (SETTING_CHECKS.get(name) or {}).get("required"):
                    reasons.append(f"run setting {name}: its registered text does not contain the fragments the harness "
                                   f"checks ({SETTING_CHECKS[name]['fragments']}), so the floor cannot be checked "
                                   "(decision D3): partial")
                # decision D2: an engine solve that reports it did not converge is not a run at the setting
                if rs.get("lineage") == "engine":
                    nc = _not_converged(merged[name])
                    if nc:
                        ent["converged_check"] = f"not converged: {nc}"
                        reasons.append(f"run setting {name}: the engine solve reports not converged ({nc}); an "
                                       "execution whose engine run setting did not converge is partial (decision D2)")
                    elif "converged" in merged[name]:
                        ent["converged_check"] = "ok"
            out[name] = ent
        for name in merged:
            if name not in registered:
                out[name] = {"values": merged[name], "registered_for_gate": False}
                reasons.append(f"run setting {name} is not registered for {gate['gate_id']}")
        # decision D3: the engine floor and the external floor of an electric gate use the same S_el (same case data)
        el, ext = merged.get("iescore_electric_tight_floor"), merged.get("external_tight_floor")
        if isinstance(el, dict) and isinstance(ext, dict) and el.get("S_el") is not None:
            codes = ext.get("codes") if isinstance(ext.get("codes"), dict) else {str(ext.get("code")): ext}
            for code, ce in codes.items():
                if isinstance(ce, dict) and ce.get("S_kind") == "S_el" and ce.get("S") != el.get("S_el"):
                    reasons.append(f"S_el of the engine floor ({el.get('S_el')!r}) and of {code}'s floor "
                                   f"({ce.get('S')!r}) differ: one case, one S_el (decision D3)")
        reasons += self._check_floor_scale(gate, pf, merged, shared, case, rec)
        reasons += self._check_state_coverage(gate, pf, case, merged, out, states)
        self._digest_rows(out, rec)
        if gate.get("run_setting_exception"):
            rec["run_setting_exception"] = gate["run_setting_exception"]
        rec["run_settings"] = out
        rec["partial_reasons"] += reasons
        return []

    def _coverage_states(self, gate, pf, case, states):
        """(states the per-state entries must cover, basis): the gate's registered states, else the states the run
        declared (recorded unverified), else (None, why)."""
        expected, basis = None, None
        if case is not None:
            try:
                expected, basis = self.expected_states(pf, case, gate)
            except ValueError as e:                          # the states check already makes the run invalid
                return None, f"registered states unavailable ({e})"
        if expected is None and states is not None:
            expected = [states] if isinstance(states, str) else [str(s) for s in states]
            basis = "the states the run declared (no registered state list)"
        return expected, basis

    def _check_state_coverage(self, gate, pf, case, merged, out, states) -> list:
        """Per-state entries of a run setting must cover every state of the gate (xval 1.3.1, S6a-2c heat verifier):
          - external_tight_floor: a code that reports its floor per state (entries named <code>@<state>, one S_h per
            state's solve) reports one for EVERY expected state and none for a state outside them; otherwise the floor
            of a left-out state (its worst one, say) would go unchecked and the run would still be complete;
          - an engine setting's per-state 'converged' flags ({<state> or <state>:<label>: bool}): when any key names a
            state, every expected state has a flag (keys that name no state are recorded, not judged). This is a
            harness rule of xval 1.3.1 that extends decision D2 (a flag False makes the run partial) to a flag that is
            missing, under rule R9 (a run reports its convergence).
        The two rules differ when the gate's states are unknown (no registered state list and none declared by the
        run): a '<code>@<state>' floor entry names a state by its syntax, so its coverage cannot be checked and the run
        is partial; a converged key can only be told to name a state against a state list, so without one the flags
        are recorded as before and neither judged nor made partial.
        Writes out[name]['state_coverage']; returns partial reasons."""
        names = [n for n in (gate.get("run_settings") or []) if isinstance(merged.get(n), dict)]
        if not names:
            return []
        expected, basis = self._coverage_states(gate, pf, case, states)
        settings = pf.doc.get("run_settings") or {}
        reasons = []
        ext = merged.get("external_tight_floor") if "external_tight_floor" in names else None
        codes = ext.get("codes") if isinstance(ext, dict) and isinstance(ext.get("codes"), dict) else {}
        per_state = {}
        for key in codes:
            code, sep, st = str(key).partition("@")
            if sep:
                per_state.setdefault(code, []).append(st)
        if per_state:
            cov = {}
            for code, sts in per_state.items():
                c = per_state_coverage(sts, expected)
                cov[code] = dict(c, basis=basis)
                if expected is None:
                    reasons.append(f"run setting external_tight_floor: code {code} reports per-state floors but the "
                                   f"gate's states are unknown ({basis}), so their coverage cannot be checked: partial")
                    continue
                if c["missing"]:
                    reasons.append(f"run setting external_tight_floor: code {code} reports per-state floors for "
                                   f"{c['covered']} of {c['expected']} states (missing {c['missing'][:5]}); every "
                                   "state's floor must be reported and checked (xval 1.3.1): partial")
                if c["outside"]:
                    reasons.append(f"run setting external_tight_floor: code {code} reports floors of states outside "
                                   f"the gate's states {c['outside'][:5]}: partial")
            out["external_tight_floor"]["state_coverage"] = cov
        for name in names:
            vals = merged[name]
            conv = vals.get("converged")
            if (settings.get(name) or {}).get("lineage") != "engine" or not isinstance(conv, dict) or not expected:
                continue
            labels = [str(k) for k in conv]
            mapped = {lab: state_of_label(lab, expected) for lab in labels}
            if not any(v is not None for v in mapped.values()):
                continue                                     # flags keyed by something other than the states
            c = per_state_coverage([v for v in mapped.values() if v is not None], expected)
            c["labels_naming_no_state"] = sorted(lab for lab, v in mapped.items() if v is None)[:MAX_LIST]
            out[name]["state_coverage"] = dict(c, basis=basis, of="converged")
            if c["missing"]:
                reasons.append(f"run setting {name}: per-state converged flags cover {c['covered']} of {c['expected']} "
                               f"states (missing {c['missing'][:5]}); an engine solve whose convergence is not "
                               "reported is not a run at the setting (harness rule of xval 1.3.1, extending "
                               "decision D2 under rule R9: a run reports its convergence): partial")
        return reasons

    def _digest_rows(self, out: dict, rec: dict) -> None:
        """An S_h entry's per-row table (S_rows) is checked in full (xval.registered.s_h_checks); for a case that is not
        public, outside the private tree, the record keeps its sha256, row count and maximum instead of the rows (they
        are sums of the case's own terms)."""
        import copy
        import hashlib
        ent = out.get("external_tight_floor")
        if self._copy_logs(rec) or not isinstance(ent, dict) or not isinstance(ent.get("values"), dict):
            return
        vals = copy.deepcopy(ent["values"])
        codes = vals.get("codes") if isinstance(vals.get("codes"), dict) else {"_": vals}
        changed = False
        for ce in codes.values():
            rows = ce.get("S_rows") if isinstance(ce, dict) else None
            if isinstance(rows, (list, tuple, dict)):
                blob = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
                nums = [r[1] if isinstance(r, (list, tuple)) and len(r) == 2 else r
                        for r in (rows.values() if isinstance(rows, dict) else rows)]
                try:
                    mx = max(float(x) for x in nums)
                except (TypeError, ValueError):
                    mx = None
                ce["S_rows"] = {"sha256": hashlib.sha256(blob).hexdigest(), "n_rows": len(nums), "max": mx,
                                "note": "per-row table checked by the harness; the case is not public, so the record "
                                        "keeps its sha256 (canonical JSON), row count and maximum"}
                changed = True
        if changed:
            ent["values"] = vals

    def _check_floor_scale(self, gate, pf, merged, shared, case, rec) -> list:
        """Decision D3: the S_el a floor reports is recomputed by the harness from the run's shared case arrays
        (xval.floor.s_el_from_shared, no engine code) and must agree to 4 ulp; for a case with a registered S_el
        (xval.registered CASE_S_EL, when the setting's registered text names it) it must also agree with that value.
        Fills rec['floor_scale_check']; returns partial reasons."""
        from . import floor as fl
        from .registered import CASE_S_EL, has_all
        registered = set(gate.get("run_settings") or [])
        if not registered & set(FLOOR_SETTINGS):
            return []
        settings = pf.doc.get("run_settings") or {}
        reported = []                                    # (where, S_el reported, baseMVA reported)
        el = merged.get("iescore_electric_tight_floor")
        if "iescore_electric_tight_floor" in registered and isinstance(el, dict) and el.get("S_el") is not None:
            reported.append(("iescore_electric_tight_floor", el.get("S_el"), el.get("baseMVA")))
        ext = merged.get("external_tight_floor")
        if "external_tight_floor" in registered and isinstance(ext, dict):
            codes = ext.get("codes") if isinstance(ext.get("codes"), dict) else {str(ext.get("code")): ext}
            for code, ce in codes.items():
                if isinstance(ce, dict) and ce.get("S_kind") == "S_el":
                    reported.append((f"external_tight_floor [{code}]", ce.get("S"), ce.get("baseMVA")))
        if not reported:
            return []
        reasons, chk = [], {"entries": []}
        base_mva = next((b for _w, _s, b in reported if b is not None), None)
        S_re, why = fl.s_el_from_shared(shared, base_mva)
        chk["recomputed_S_el"] = S_re
        chk["builder"] = "xval.floor.s_el_arrays (own numpy MATPOWER makeYbus, no engine code) on shared mpc_bus, " \
                         "mpc_branch and the reported baseMVA"
        if S_re is None:
            reasons.append(f"S_el cannot be recomputed by the harness: {why} (decision D3): partial")
        pin = CASE_S_EL.get((case or {}).get("case_id"))
        pin_on = bool(pin) and pin["setting"] in registered and has_all(
            (settings.get(pin["setting"]) or {}).get("what", ""), pin["fragments"])
        if pin_on:
            chk["registered_S_el"] = {"value": pin["S_el"], "rel": pin["rel"]}
        for where, S, bm in reported:
            ent = {"where": where, "S_el": S, "baseMVA": bm}
            if bm is not None and base_mva is not None and bm != base_mva:
                reasons.append(f"{where}: baseMVA {bm!r} differs from {base_mva!r} (one case, one base)")
            if S_re is not None:
                ent["equals_recompute"] = fl.same_scale(S, S_re)
                if not ent["equals_recompute"]:
                    reasons.append(f"{where}: S_el {S!r} is not the harness's recompute {S_re!r} from the shared case "
                                   "arrays (decision D3): partial")
            if pin_on:
                try:
                    ok = abs(float(S) - pin["S_el"]) <= pin["rel"] * pin["S_el"]
                except (TypeError, ValueError):
                    ok = False
                ent["equals_registered"] = ok
                if not ok:
                    reasons.append(f"{where}: S_el {S!r} is not the registered {pin['S_el']!r} of "
                                   f"{case.get('case_id')} (within {pin['rel']:g} relative; decision D3): partial")
            chk["entries"].append(ent)
        rec["floor_scale_check"] = chk
        return reasons

    # ================================================================== public API
    def run_gate(self, gate_id: str, compute_fn, *, area: str, settings: dict | None = None,
                 codes: dict | None = None, exploratory: bool = False, partial: str | None = None,
                 gate_env: bool = False, command: str | None = None, notes: str | None = None,
                 inputs: list | None = None, run_label: str | None = None) -> dict:
        """Execute one registered gate of the policy in force and log it. Returns the record as written plus
        'record_path' and 'record_sha256'. compute_fn() takes no argument and returns a Result (or dict), or raises /
        returns Blocked(reason). Raises PolicyError (nothing run, nothing logged) for an unknown gate or a policy file
        that does not match its sidecar, ValueError for a malformed area name."""
        self._refuse_unofficial_tree()
        pf = self.policy_file()
        case, gate = self._gate(pf, gate_id)
        self.store.shard(area)                                   # validates the area name
        eid, started = self.new_id(), utc_now()
        repo_state, diff, prov_bad = self.prov.repo_state()
        rec = self._base(pf, gate_id, case, gate, eid, area, started, repo_state, command, run_label)
        rec["flags"]["exploratory"] = bool(exploratory)
        rec["notes"] = notes
        rec["compute"] = code_identity(compute_fn, self.repo)
        rec["codes"] = {"iescore": {"version": self.prov.iescore_version(), "commit": repo_state.get("commit")}}
        rec["codes"].update({k: v for k, v in (codes or {}).items()})
        rec["inputs"] = self._hash_paths(inputs)
        invalid = [prov_bad] if prov_bad else []
        _, case_bad = self._case_info(case)
        if case_bad:
            invalid.append(case_bad)
        if partial:
            rec["partial_reasons"].append(f"declared partial: {partial}")
        blocked = None
        if case["data_status"] == "to_be_imported":
            blocked = (f"case {case['case_id']} is to_be_imported: no registered data (rule R5 forces its gates once "
                       "a later version imports it)")
        elif "tolerances" not in gate:
            blocked = "no registered tolerances (tolerance_rule: the numbers are fixed at import)"
        if blocked:
            return self._close(rec, diff, "not_run", invalid, blocked=blocked)
        before = os.environ.get(GATE_ENV)
        if gate_env:
            os.environ[GATE_ENV] = "1"
            rec["gate_env"]["set_by_harness"] = True
        try:
            out = compute_fn()
        except Blocked as b:
            self._after_run(rec)
            return self._close(rec, diff, "not_run", invalid, blocked=b.reason, side=self._failure_logs(rec, b))
        except BaseException as e:  # noqa: BLE001 - every execution is logged, interrupted ones included
            rec["error"] = {"type": type(e).__name__, "message": str(e)[:2000],
                            "traceback": traceback.format_exc()[-6000:]}
            self._after_run(rec)
            closed = self._close(rec, diff, "error", invalid, side=self._failure_logs(rec, e))
            if not isinstance(e, Exception):
                raise
            return closed
        finally:
            if gate_env:
                if before is None:
                    os.environ.pop(GATE_ENV, None)
                else:
                    os.environ[GATE_ENV] = before
        self._after_run(rec)
        if isinstance(out, Blocked):
            return self._close(rec, diff, "not_run", invalid, blocked=out.reason, side=self._failure_logs(rec, out))
        log_side = None
        try:
            res = _as_result(out)
            rec["codes"].update(res.codes or {})
            rec["inputs"] += self._hash_paths(res.inputs)
            rec["outputs"] = self._hash_paths(res.outputs)
            rec["deviations"] = list(res.deviations or [])
            rec["extra"] = dict(res.extra or {})
            rec["work_logs"], log_side = self._logs(res.logs, self._copy_logs(rec))
            if res.notes:
                rec["notes"] = (rec["notes"] + "\n" if rec["notes"] else "") + str(res.notes)
            rec["shared_inputs"], problems = self._shared(res.shared_inputs)
            rec["partial_reasons"] += problems
            invalid += self._evaluate(gate, case, res, rec)
            invalid += self._check_states(gate, case, pf, res.states, rec)
            invalid += self._check_settings(gate, pf, settings, res.settings, rec, shared=res.shared_inputs,
                                            case=case, states=res.states)
            self._external_envs(rec)
        except Exception as e:  # noqa: BLE001 - a result the harness cannot read is logged invalid, never dropped
            rec["error"] = {"type": type(e).__name__, "message": str(e)[:2000],
                            "traceback": traceback.format_exc()[-6000:]}
            return self._close(rec, diff, "invalid", invalid + [f"result not evaluable: {type(e).__name__}: {e}"],
                               side=log_side)
        # a run under the gate's registered fallback is complete, but it counts as no tier (rec['fallback'])
        return self._close(rec, diff, None, invalid, side=log_side)

    def _close(self, rec, diff, outcome, invalid, blocked=None, side=None):
        """Set the end time, outcome and flags, write the record and its shard line. outcome: 'not_run', 'error',
        'invalid', or None (judged: 'invalid' when an invalid reason exists, else pass / fail from the verdict)."""
        rec["ended_utc"] = utc_now()
        inv = "; ".join(x for x in invalid if x) or None
        rec["flags"]["invalid"] = inv
        if outcome == "not_run":
            rec["blocked_reason"] = blocked
        elif outcome is None:
            outcome = "invalid" if inv else ("pass" if rec["gate_verdict"]["passed"] else "fail")
        rec["outcome"] = outcome
        judged = outcome in ("pass", "fail")
        rec["flags"]["complete"] = judged and not rec["partial_reasons"]
        rec["flags"]["partial"] = judged and bool(rec["partial_reasons"])
        rec["gate_verdict"]["decides"] = rec["flags"]["complete"] and not rec["report_only"]
        return self._write(rec, diff, side)

    def log_blocked(self, gate_id: str, *, area: str, reason: str, command: str | None = None,
                    notes: str | None = None) -> dict:
        """Log a registered gate that cannot be run as registered (not_run, with the reason): nothing is computed."""
        def blocked():
            raise Blocked(reason)
        blocked.__qualname__ = "xval.log_blocked"
        return self.run_gate(gate_id, blocked, area=area, command=command, notes=notes)

    def _known_entries(self, pf, gate_id) -> tuple:
        """(case, gate, {entry: tolerance or None}) of a gate under policy file pf: its quantities and the extra
        entries its registered text names (tolerances read from the pinned table when it is available)."""
        case, gate = self._gate(pf, gate_id)
        tol = dict(gate.get("tolerances") or {})
        known = {q: tol.get(q) for q in gate.get("quantities", [])}
        keys = extra_keys(gate)
        try:
            ex = gate_extras(gate, case, self.repo, sha256_file)
        except ValueError:
            ex = {}
        for k in keys:
            known[k] = (ex.get(k) or {}).get("tolerance")
        return case, gate, known

    def log_partial(self, gate_id: str, *, area: str, outcome: str, quantities: list, reason: str,
                    policy: str | None = None, execution_id: str | None = None, command: str | None = None,
                    started_utc: str | None = None, ended_utc: str | None = None, run_date: str | None = None,
                    repo: dict | None = None, host: dict | None = None, env: dict | None = None,
                    evidence_class: str = "R", evidence: list | None = None, metrics: dict | None = None,
                    settings: dict | None = None, tests: list | None = None, states: list | None = None,
                    notes: str | None = None, extra: dict | None = None, capture: bool = True) -> dict:
        """Log a disclosed partial execution: a run that evaluated part of a gate's comparison, or held the engine at
        another setting to the gate's reference at its bounds (rule R13). It is logged under the policy version in
        force when it ran (policy: version or file; default the newest), with its reported outcome; it never sets
        R3's verdict. With capture=False the record holds only what is passed (a historical run: repo, host, env
        as known), so the same arguments give the same bytes and a repeated import is recognised."""
        if outcome not in ("pass", "fail"):
            raise ValueError("outcome must be 'pass' or 'fail' (the reported outcome)")
        if evidence_class not in ("F", "R", "S", "W"):
            raise ValueError("evidence_class must be one of F, R, S, W (policy evidence_classes)")
        pf = self.policy_file(policy)
        case, gate, known = self._known_entries(pf, gate_id)
        self.store.shard(area)
        unknown = sorted(set(quantities) - set(known))
        if unknown:
            raise ValueError(f"{gate_id}: quantities {unknown} are not part of its registration under "
                             f"policy_version {pf.version}")
        eid = self._named_id(execution_id) if execution_id else self.new_id()
        if capture:
            repo_state, diff, prov_bad = self.prov.repo_state()
        else:
            repo_state, diff, prov_bad = dict(repo or {"source": "declared", "commit": None}), None, None
        rec = self._base(pf, gate_id, case, gate, eid, area, started_utc if not capture else utc_now(),
                         repo_state, command, None, kind="gate_execution", historical=not capture)
        if not capture:
            rec["host"] = dict(host or {})
            rec["env"] = dict(env or {})
            rec["gate_env"]["note"] = "historical run, not run by xval"
            rec["ended_utc"] = ended_utc
        rec["run_date"] = run_date
        rec["evidence_class"] = evidence_class
        rec["evidence"] = list(evidence or [])
        rec["tests"] = list(tests or [])
        rec["notes"] = notes
        rec["extra"] = dict(extra or {})
        rec["run_settings"] = dict(settings or {})
        if states is not None:
            rec["states"] = {"declared": list(states), "declared_count": len(states), "verified": False,
                             "basis": "declared by the logger (partial execution)"}
        for q in quantities:
            rec["quantities"][q] = {"tolerance": known.get(q), "metric": (metrics or {}).get(q),
                                    "passed": True if outcome == "pass" else None}
        rec["not_evaluated"] = [q for q in known if q not in quantities]
        rec["gate_verdict"] = {"passed": outcome == "pass", "basis": "reported outcome of the partial run "
                               "(no metric values)" if not metrics else "reported metric values",
                               "evaluated": list(quantities), "decides": False}
        rec["partial_reasons"] = [reason]
        rec["outcome"] = outcome
        rec["flags"] = {"complete": False, "partial": True, "exploratory": False,
                        "invalid": prov_bad if capture else None}
        if capture:
            rec["ended_utc"] = utc_now()
        return self._write(rec, diff)

    def log_imported(self, gate_id: str, *, area: str, outcome: str, quantities: list, policy: str, execution_id: str,
                     import_kind: str, caveat: str, source: dict, complete: bool = False, reason: str | None = None,
                     exploratory: bool = False, command: str | None = None, started_utc: str | None = None,
                     ended_utc: str | None = None, run_date: str | None = None, repo: dict | None = None,
                     host: dict | None = None, env: dict | None = None, evidence_class: str = "R",
                     evidence: list | None = None, metrics: dict | None = None, settings: dict | None = None,
                     tests: list | None = None, states: list | None = None, notes: str | None = None,
                     extra: dict | None = None, side: dict | None = None) -> dict:
        """Decision D5: log a run the harness did not make, imported from evidence (a CI run's log and the test source,
        or a verifier's recompute outside the harness): record_kind 'imported_execution', flags.imported True, the
        import's kind, source and caveat in rec['import']. It is an import from evidence, not an execution by xval.

        complete=True only when the evidence covers the gate's whole comparison (every registered entry, its states,
        its run settings) at bounds that decide it; the manifest may then name it as the gate's first complete run,
        with the caveat. Otherwise the record is partial with `reason`. exploratory=True with
        import_kind 'verifier_recompute' flags a verifier recompute outside the harness. Deterministic: the same
        arguments give the same bytes (a repeated import is recognised by xval.imported)."""
        if outcome not in ("pass", "fail"):
            raise ValueError("outcome must be 'pass' or 'fail'")
        if evidence_class not in ("F", "R", "S", "W"):
            raise ValueError("evidence_class must be one of F, R, S, W (policy evidence_classes)")
        if not complete and not reason:
            raise ValueError("a partial import needs its reason")
        pf = self.policy_file(policy)
        case, gate, known = self._known_entries(pf, gate_id)
        self.store.shard(area)
        unknown = sorted(set(quantities) - set(known))
        if unknown:
            raise ValueError(f"{gate_id}: quantities {unknown} are not part of its registration under "
                             f"policy_version {pf.version}")
        if complete and set(known) - set(quantities):
            raise ValueError(f"{gate_id}: a complete import must cover every registered entry "
                             f"(missing {sorted(set(known) - set(quantities))})")
        repo_state = dict(repo or {"source": "declared", "commit": None})
        rec = self._base(pf, gate_id, case, gate, self._named_id(execution_id), area, started_utc, repo_state, command,
                         None, kind="imported_execution", historical=True)
        rec["host"] = dict(host or {})
        rec["env"] = dict(env or {})
        rec["gate_env"]["note"] = "imported from evidence: not run by xval"
        rec["ended_utc"] = ended_utc
        rec["run_date"] = run_date
        rec["evidence_class"] = evidence_class
        rec["evidence"] = list(evidence or [])
        rec["tests"] = list(tests or [])
        rec["notes"] = notes
        rec["extra"] = dict(extra or {})
        rec["run_settings"] = dict(settings or {})
        rec["import"] = {"kind": import_kind, "caveat": caveat, "source": dict(source or {}),
                         "not_an_xval_execution": True, "imported_by": f"xval.imported (xval {XVAL_VERSION})"}
        if states is not None:
            rec["states"] = {"declared": list(states), "declared_count": len(states), "verified": False,
                             "basis": "declared by the importer from the evidence"}
        for q in quantities:
            tol, met = known.get(q), (metrics or {}).get(q)
            passed = True if outcome == "pass" else None
            if isinstance(met, (int, float)) and isinstance(tol, dict) and set(tol) <= {"abs", "min_abs", "note",
                                                                                      "half_unit_last_digit",
                                                                                      "authors_eps"}:
                if "abs" in tol:
                    passed = bool(met <= tol["abs"])
                elif "min_abs" in tol:
                    passed = bool(met >= tol["min_abs"])
            rec["quantities"][q] = {"tolerance": tol, "metric": met, "passed": passed}
        rec["not_evaluated"] = [q for q in known if q not in quantities]
        rec["gate_verdict"] = {"passed": outcome == "pass",
                               "basis": "imported outcome" + (" with the recomputed metric values" if metrics else
                                                              " (no metric value in the evidence)"),
                               "evaluated": list(quantities), "decides": bool(complete and not gate.get("report_only"))}
        rec["partial_reasons"] = [] if complete else [reason]
        rec["outcome"] = outcome
        rec["flags"] = {"complete": bool(complete), "partial": not complete, "exploratory": bool(exploratory),
                        "invalid": None, "imported": True,
                        "verifier_recompute": import_kind == "verifier_recompute"}
        return self._write(rec, None, side)

    def run_pytest(self, gates: dict, pytest_args: list, *, area: str, reason: str, timeout: float = 7200) -> list:
        """Run repository test(s) that compute registered gates with AI4R_S6_GATE_RUN=1 set for that run only, and
        log one partial execution per gate (a test reports no metric values, so it is never a complete run; SO-7).

        gates: {gate_id: {"quantities": [...] or "all", "tests": [node id substrings] (optional)}}. A run that
        computes several gates (one test can, e.g. the tight comparison of test_legacy_profile_reproduces_octave_state
        computes IES134-LEG-TIGHT and, through its heat entries, IES134-LEG-DEFAULT) is logged under every gate it
        computes. With "tests", a gate's outcome is that of the matching test items in pytest's -rA summary (fail
        when any failed, pass when at least one passed and none failed, not_run when none ran); without, pytest's
        overall outcome. The pytest output is stored next to each record. Returns the records."""
        self._refuse_unofficial_tree()
        pf = self.policy_file()
        plan = {}
        for gid, spec in gates.items():
            _, _, known = self._known_entries(pf, gid)
            qs = spec.get("quantities", "all")
            qs = list(known) if qs == "all" else list(qs)
            if set(qs) - set(known):
                raise ValueError(f"{gid}: quantities {sorted(set(qs) - set(known))} are not part of its registration")
            plan[gid] = {"quantities": qs, "tests": list(spec.get("tests") or []), "known": known}
        self.store.shard(area)
        started = utc_now()
        repo_state, diff, prov_bad = self.prov.repo_state()
        cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", *pytest_args]
        env = dict(os.environ)
        env[GATE_ENV] = "1"
        try:
            p = subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, timeout=timeout)
            rc, text = p.returncode, p.stdout + b"\n--- stderr ---\n" + p.stderr
        except subprocess.TimeoutExpired as e:
            rc, text = None, (e.stdout or b"") + b"\n--- timeout ---\n"
        decoded = text.decode("utf-8", "replace")
        tail = [ln for ln in decoded.splitlines() if re.search(r"\d+ (passed|failed|skipped|errors?|deselected)", ln)]
        summary = tail[-1].strip(" =") if tail else ""
        counts = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|skipped|errors?|deselected|xfailed|xpassed)",
                                                   summary)}
        items = pytest_outcomes(decoded)
        ended = utc_now()
        records = []
        for gid, pl in plan.items():
            case, gate = self._gate(pf, gid)
            eid = self.new_id()
            rec = self._base(pf, gid, case, gate, eid, area, started, repo_state,
                             " ".join(shlex.quote(a) for a in cmd), None)
            rec["gate_env"]["set_by_harness"] = True
            rec["codes"] = {"iescore": {"version": self.prov.iescore_version(), "commit": repo_state.get("commit")}}
            mine = {nid: o for nid, o in items.items() if any(t in nid for t in pl["tests"])} if pl["tests"] else None
            rec["extra"] = {"pytest_returncode": rc, "pytest_summary": summary[:500], "pytest_counts": counts,
                            "gate_tests": pl["tests"], "gate_test_outcomes": mine,
                            "other_gates_of_this_run": sorted(set(plan) - {gid})}
            for q in pl["quantities"]:
                rec["quantities"][q] = {"tolerance": pl["known"].get(q), "metric": None}
            rec["not_evaluated"] = [q for q in pl["known"] if q not in pl["quantities"]]
            rec["partial_reasons"] = [reason, "repository test: outcome only, no metric values (never a complete run)"]
            if mine is not None:
                vals = set(mine.values())
                if vals & {"FAILED", "ERROR", "XPASS"}:
                    outcome = "fail"
                elif "PASSED" in vals:
                    outcome = "pass"
                elif rc is None:
                    outcome = "error"
                else:
                    outcome = "not_run"
            elif rc == 0 and counts.get("passed", 0) > 0:
                outcome = "pass"
            elif rc == 1 and counts.get("failed", 0) > 0:
                outcome = "fail"
            elif rc in (0, 5):
                outcome = "not_run"
            else:
                outcome = "error"
            if outcome == "not_run":
                rec["blocked_reason"] = "no selected test of this gate executed (all skipped or none collected)"
            elif outcome == "error":
                rec["error"] = {"type": "pytest", "message": f"pytest returned {rc}: {summary[:300]}"}
            for q in pl["quantities"]:
                rec["quantities"][q]["passed"] = True if outcome == "pass" else None
            rec["gate_verdict"] = {"passed": outcome == "pass" if outcome in ("pass", "fail") else None,
                                   "basis": "pytest outcome", "evaluated": list(pl["quantities"]), "decides": False}
            rec["outcome"] = outcome
            rec["flags"] = {"complete": False, "partial": outcome in ("pass", "fail"), "exploratory": False,
                            "invalid": prov_bad}
            rec["ended_utc"] = ended
            self._after_run(rec)
            records.append(self._write(rec, diff, side={"pytest.txt": text}))
        return records

    def record_fix(self, gate_ids: list, *, commit: str, reason: str) -> dict:
        """Record an engine or harness fix (rule R3): after it, the first complete run of each named gate whose commit
        descends from `commit` counts as the gate's verdict (the earlier runs stay recorded)."""
        pf = self.policy_file()
        for g in gate_ids:
            self._gate(pf, g)
        eid = self.new_id()
        rec = {"record_schema": RECORD_SCHEMA, "record_version": RECORD_VERSION, "record_kind": "fix",
               "execution_id": eid, "gate_ids": list(gate_ids), "commit": commit, "reason": reason,
               "recorded_utc": utc_now(), "policy": pf.cite(), "host": self.prov.host_state(),
               "head_at_recording": self.prov.head(),
               "commit_is_ancestor_of_head": self.prov.is_ancestor(commit, self.prov.head())}
        path, sha = self.store.write_record("_fixes", eid, rec)
        self.store.append_line(self.store.root / "fixes.jsonl", {"execution_id": eid, "record_kind": "fix",
                               "gate_ids": list(gate_ids), "commit": commit, "record": self.store.rel(path),
                               "record_sha256": sha})
        return dict(rec, record_path=str(path), record_sha256=sha)

    def log_check(self, item: str, check: str, *, command: str, returncode, output: bytes = b"",
                  started_utc: str | None = None) -> dict:
        """Record a run of a sign-off check (SO-6: the item's `checks` entries); passed when the return code is 0."""
        pf = self.policy_file()
        items = {i["id"]: i for i in pf.doc["signoff"]["items"]}
        if item not in items or check not in (items[item].get("checks") or []):
            raise PolicyError(f"{check!r} is not a registered check of sign-off item {item!r}")
        eid = self.new_id()
        repo_state, diff, prov_bad = self.prov.repo_state()
        rec = {"record_schema": RECORD_SCHEMA, "record_version": RECORD_VERSION, "record_kind": "check",
               "execution_id": eid, "item": item, "check": check, "command": command, "returncode": returncode,
               "passed": returncode == 0 and not prov_bad, "invalid": prov_bad, "started_utc": started_utc,
               "ended_utc": utc_now(), "policy": pf.cite(), "host": self.prov.host_state(), "repo": repo_state,
               "env": self.prov.env_state()}
        if output:
            p = self.store.write_side("_checks", eid, "out.txt", output)
            rec["output_file"] = self.store.rel(p)
        if diff:
            p = self.store.write_side("_checks", eid, "diff", diff)
            rec["repo"] = dict(rec["repo"], diff_file=self.store.rel(p))
        path, sha = self.store.write_record("_checks", eid, rec)
        self.store.append_line(self.store.root / "checks.jsonl", {"execution_id": eid, "record_kind": "check",
                               "item": item, "check": check, "passed": rec["passed"], "record": self.store.rel(path),
                               "record_sha256": sha})
        return dict(rec, record_path=str(path), record_sha256=sha)
