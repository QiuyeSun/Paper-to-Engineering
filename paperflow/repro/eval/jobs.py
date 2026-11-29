"""Job documents (ai4r-s9-job/1) of the registered experiment matrix, and the digests a verdict records.

    plan(policy, target) -> [matrix entries]                     the entries of one target, in policy order
    build_job(...) -> job dict                                   one entry's job (the driver's --opts)
    probe_job(job) -> job dict                                   the same job in probe mode (formulations)
    tree_digest(tree) / tree_manifest(tree)                      candidate digest: sha256 of 'sha  relpath' lines
    canonical_json(obj) -> bytes / sha256_bytes(b)

solve_opts of a job (never from candidate literals):
  constants  library.card_rule_params of the approved card component (iteration schemes, coordinators)
  choices    each card declared_choices[] item with a ledger_ref -> the ledger value (halving floor, lambda0, ...)
  tol        stop 'tight': policy threshold X.tight_tol (default 1e-10); stop 'paper': the case parameter named by
             the card component's stop.tol_ref
  max_iter   the case parameter 'solver.max_iterations' if present, else policy threshold X.max_iter (default 50)
  norm / criterion / strict   the card component's stop
The paper pack's job_spec(entry, component, case, policy) adds what the policy cannot express (trusted problem
family, solve_with, carriers, coupling layout and start) and may override solve_opts fields.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Mapping, Optional

from ..api import library as L
from . import rules as RU


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tree_manifest(tree) -> dict:
    """{relpath: sha256} of every file of a frozen tree (bytecode caches excluded)."""
    tree = Path(tree)
    out = {}
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for fn in sorted(filenames):
            if fn.endswith((".pyc", ".pyo")):
                continue
            p = Path(dirpath) / fn
            out[p.relative_to(tree).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return dict(sorted(out.items()))


def tree_digest(tree) -> str:
    lines = "".join(f"{h}  {p}\n" for p, h in tree_manifest(tree).items())
    return sha256_bytes(lines.encode("utf-8"))


def plan(policy: Mapping, target: str) -> list:
    return [dict(e) for e in policy.get("matrix") or [] if e.get("target") == target]


def _card_component(card: Optional[Mapping], cid: str) -> dict:
    for c in (card or {}).get("components") or []:
        if c.get("id") == cid:
            return c
    return {}


def _ledger_value(ledger: Optional[Mapping], ref: str):
    for e in (ledger or {}).get("entries") or []:
        if ref in (e.get("ledger_id"), e.get("key")):
            return True, e.get("value")
    return False, None


def _case_param(case_doc: Mapping, key: str):
    for p in case_doc.get("params") or []:
        if p.get("key") == key:
            return True, p.get("value")
    return False, None


def declared_choices(card: Optional[Mapping], ledger: Optional[Mapping]) -> dict:
    out = {}
    for ch in (card or {}).get("declared_choices") or []:
        ref = ch.get("ledger_ref")
        if not ref:
            continue
        ok, v = _ledger_value(ledger, ref)
        if ok and v is not None:
            out[ch["id"]] = v
    return out


def solve_opts(policy: Mapping, entry: Mapping, card_component: Mapping, case_doc: Mapping, ledger: Optional[Mapping],
               card: Optional[Mapping], overrides: Optional[Mapping] = None) -> dict:
    stop = card_component.get("stop") or {}
    tol = None
    if entry.get("stop") == "paper" and stop.get("tol_ref"):
        ok, v = _case_param(case_doc, stop["tol_ref"])
        if not ok:
            ok, v = _ledger_value(ledger, stop["tol_ref"])
        tol = v if ok else None
    if tol is None:
        tol = RU.threshold(policy, "X", "tight_tol")
    ok, mi = _case_param(case_doc, "solver.max_iterations")
    max_iter = int(mi) if ok and mi is not None else int(RU.threshold(policy, "X", "max_iter"))
    constants = {}
    fam = card_component.get("rule_family")
    if card_component and fam not in (None, "none") and card_component.get("kind") != "formulation":
        constants = L.card_rule_params(card_component)
    so = {"tol": float(tol), "max_iter": max_iter, "norm": stop.get("norm", "inf"),
          "criterion": stop.get("criterion", "residual"), "strict": bool(stop.get("strict", False)),
          "constants": constants, "choices": declared_choices(card, ledger)}
    for k, v in (overrides or {}).items():
        if k in ("constants", "choices"):
            so[k] = {**so[k], **dict(v)}
        else:
            so[k] = v
    return so


def component_entry(policy: Mapping, manifest: Optional[Mapping], cid: str) -> Optional[str]:
    pc = (policy.get("components") or {}).get(cid) or {}
    if pc.get("entry"):
        return pc["entry"]
    for c in (manifest or {}).get("components") or []:
        if c.get("id") == cid:
            return c.get("entry")
    return None


def build_job(*, policy: Mapping, entry: Mapping, card: Optional[Mapping], ledger: Optional[Mapping],
              manifest: Optional[Mapping], case_doc: Mapping, case_ref: str, spec: Optional[Mapping] = None,
              job_id: Optional[str] = None, case_sha256: Optional[str] = None) -> dict:
    """The ai4r-s9-job/1 document of one matrix entry (raises KeyError when the component has no entry point)."""
    cid = entry["component"]
    pc = (policy.get("components") or {}).get(cid) or {}
    cc = _card_component(card, cid) or {"kind": pc.get("kind"), "rule_family": pc.get("rule_family"),
                                        "rule_params": pc.get("rule_params") or {}}
    kind = pc.get("kind") or cc.get("kind")
    ep = component_entry(policy, manifest, cid)
    if not ep:
        raise KeyError(f"component {cid} has no entry point (not in the manifest and no policy entry)")
    spec = dict(spec or {})
    job = {"schema": "ai4r-s9-job/1", "job_id": job_id or f"{policy['paper_id']}-{entry['id']}",
           "paper_id": policy["paper_id"], "entry": entry["id"], "target": entry.get("target", "original"),
           "mode": "run", "component": {"id": cid, "kind": kind, "entry": ep},
           "problem": spec.get("problem"), "solve_with": spec.get("solve_with"),
           "carriers": spec.get("carriers"), "coupling": spec.get("coupling"),
           "x0_rule": spec.get("x0_rule") or entry.get("start", "flat"), "case_ref": case_ref,
           "solve_opts": solve_opts(policy, entry, cc, case_doc, ledger, card, spec.get("solve_opts")),
           "probe": None, "limits": {"timeout_s": float(spec.get("timeout_s") or RU.threshold(policy, "X",
                                                                                          "timeout_s"))}}
    if kind == "formulation" and not job["solve_with"]:
        fam = cc.get("rule_family")
        if fam in (None, "none"):
            fam = "newton"
        params = L.card_rule_params(cc) if cc.get("rule_family") not in (None, "none") else {}
        job["solve_with"] = {"library": fam, "params": params}
    if case_sha256:
        job["inputs"] = {"case_sha256": case_sha256}
    return job


def probe_job(job: Mapping, *, x0_rules=(), suffix: str = "probe") -> dict:
    """The job in probe mode; an injected start (x0_vector) is dropped: probes evaluate F/J at given points."""
    j = copy.deepcopy(dict(job))
    j.pop("x0_vector", None)
    j["mode"] = "probe"
    j["job_id"] = f"{job['job_id']}.{suffix}"[:96]
    rules = list(dict.fromkeys([job.get("x0_rule", "flat")] + list(x0_rules)))
    j["probe"] = {"want_J": True, "x0_rules": rules}
    return j


def with_x0_rule(job: Mapping, rule: str, *, job_id: str) -> dict:
    j = copy.deepcopy(dict(job))
    j["x0_rule"] = rule
    j["job_id"] = job_id[:96]
    return j
