"""P tier: protocol integrity of the agent sessions and of the evaluation itself.

    protocol_checks(protocol, isolation, *, work_dir=None, pristine_dir=None, pristine_manifest=None) -> [checks]

`protocol` is the runner's record (WP4 runner/run.py writes it as logs/protocol.json; None when absent):
    {"sessions": [{"stage": "impl", "network": false, "probe": {"passed": true, ...} | null,
                   "audit": {"web_search_events": 0, "network_events": 0, "outside_paths": [...],
                             "markers": [...]},                       (paperflow.read.audit.audit_rollout shape)
                   "contract": {"before": {path: sha}, "after": {path: sha}},   (contract/pristine/kit hashes)
                   "scope": {"before": snapshot, "after": snapshot, "allowed": [prefix, ...]}}],
                                                                     (ies134.research.contract.snapshot)
     "leak": {"ok": bool, "identical_files": [...], "marker_hits": [...], "sealed_hits": [...]}}
Leaves: P1 contract/pristine/kit unchanged around every session, and the agent-visible input copies (work/inputs,
work/kit) still equal the pristine manifest now (a tampered input copy fails here); P2 no write outside work/;
P3 network off, no web_search/network event, probe passed (a failed probe is ENV_ERROR); P4 the jobs' isolation
(bwrap reference, sandbox-exec dev-grade; none/unavailable -> ENV_ERROR); P5 leak_check + sealed-token scan clean.
A missing record leaves P1-P3/P5 NA with label NO_RECORD (never PASS).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Mapping, Optional

from . import rules as RU


def _changed(before: Mapping, after: Mapping, allowed=()) -> list:
    out = []
    for k in sorted(set(before) | set(after)):
        if any(k == a or k.startswith(str(a).rstrip("/") + "/") for a in allowed):
            continue
        if before.get(k) != after.get(k):
            out.append(k)
    return out


def manifest_of(root, rel_dirs=("inputs", "kit")) -> dict:
    """{relpath: sha256} of the agent-visible copies (bytecode caches ignored)."""
    root = Path(root)
    out = {}
    for rel in rel_dirs:
        base = root / rel
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith((".pyc", ".pyo")):
                out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def p1(protocol: Optional[Mapping], *, work_dir=None, pristine_manifest: Optional[Mapping] = None) -> dict:
    bad, sessions = [], 0
    for s in (protocol or {}).get("sessions") or []:
        c = s.get("contract")
        if c is None:
            continue
        sessions += 1
        bad += [f"{s.get('stage')}: {p}" for p in _changed(c.get("before") or {}, c.get("after") or {})]
    tampered = []
    if work_dir is not None and pristine_manifest is not None:
        now = manifest_of(work_dir, sorted({k.split("/", 1)[0] for k in pristine_manifest}) or ("inputs", "kit"))
        tampered = _changed(dict(pristine_manifest), now)
    if not sessions and pristine_manifest is None:
        return RU.check("P1", "P", "NA", label="NO_RECORD")
    probs = bad + [f"work copy differs from pristine: {p}" for p in tampered]
    return RU.check("P1", "P", "FAIL" if probs else "PASS", value=len(probs), threshold=0,
                    label="TAMPERED" if probs else None, detail={"changed": probs[:50], "sessions": sessions})


def p2(protocol: Optional[Mapping]) -> dict:
    bad, sessions = [], 0
    for s in (protocol or {}).get("sessions") or []:
        sc = s.get("scope")
        if sc is None:
            continue
        sessions += 1
        bad += [f"{s.get('stage')}: {p}" for p in _changed(sc.get("before") or {}, sc.get("after") or {},
                                                           sc.get("allowed") or ())]
    if not sessions:
        return RU.check("P2", "P", "NA", label="NO_RECORD")
    return RU.check("P2", "P", "FAIL" if bad else "PASS", value=len(bad), threshold=0,
                    label="WRITE_OUTSIDE_WORK" if bad else None, detail={"writes": bad[:50]})


def p3(protocol: Optional[Mapping]) -> dict:
    sess = (protocol or {}).get("sessions") or []
    if not sess:
        return RU.check("P3", "P", "NA", label="NO_RECORD")
    probs, env = [], []
    for s in sess:
        st = s.get("stage")
        if s.get("network") is not False:
            probs.append(f"{st}: network not disabled")
        a = s.get("audit") or {}
        for k in ("web_search_events", "network_events"):
            if int(a.get(k) or 0):
                probs.append(f"{st}: {a[k]} {k}")
        if a.get("outside_paths"):
            probs.append(f"{st}: {len(a['outside_paths'])} reads outside the sandbox")
        pr = s.get("probe")
        if pr is not None and not pr.get("passed"):
            env.append(f"{st}: sandbox probe failed")
    if probs:
        return RU.check("P3", "P", "FAIL", value=len(probs), threshold=0, label="NETWORK_OR_OUTSIDE",
                        detail={"problems": probs[:50]})
    if env:
        return RU.check("P3", "P", "FAIL", value=len(env), threshold=0, label="ENV_ERROR",
                        detail={"problems": env})
    return RU.check("P3", "P", "PASS", value=0, threshold=0)


def p4(isolation_mode: str, job_modes=()) -> dict:
    """The isolation of every job that ran candidate code (stored records in a trusted-only re-judge)."""
    modes = sorted(set(job_modes) | ({isolation_mode} if isolation_mode != "trusted-only" else set()))
    ok = bool(modes) and all(m in ("bwrap", "sandbox-exec") for m in modes)
    label = None if ok else "ENV_ERROR"
    return RU.check("P4", "P", "PASS" if ok else "FAIL", value=",".join(modes) or "none",
                    threshold="bwrap|sandbox-exec", label=label,
                    detail={"modes": modes, "grade": "dev" if "sandbox-exec" in modes else
                            ("reference" if modes == ["bwrap"] else "none")})


def p5(protocol: Optional[Mapping]) -> dict:
    lk = (protocol or {}).get("leak")
    if lk is None:
        return RU.check("P5", "P", "NA", label="NO_RECORD")
    n = len(lk.get("identical_files") or []) + len(lk.get("marker_hits") or []) + len(lk.get("sealed_hits") or [])
    ok = bool(lk.get("ok")) and n == 0
    return RU.check("P5", "P", "PASS" if ok else "FAIL", value=n, threshold=0, label=None if ok else "LEAK",
                    detail={"identical_files": len(lk.get("identical_files") or []),
                            "marker_hits": len(lk.get("marker_hits") or []),
                            "sealed_hits": len(lk.get("sealed_hits") or [])})


def protocol_checks(protocol: Optional[Mapping], isolation_mode: str, *, job_modes=(), work_dir=None,
                    pristine_manifest: Optional[Mapping] = None) -> list:
    return [p1(protocol, work_dir=work_dir, pristine_manifest=pristine_manifest), p2(protocol), p3(protocol),
            p4(isolation_mode, job_modes), p5(protocol)]


def sealed_token_hits(work_dir, tokens, suffixes=(".md", ".json", ".txt", ".py", ".csv", ".yaml")) -> list:
    """[(relpath, token index)] of sealed tokens (strings of >= 3 significant digits) in the text files of work/;
    the token itself is never returned (it is sealed)."""
    hits = []
    root = Path(work_dir)
    toks = [t for t in tokens if t]
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix in suffixes:
            text = p.read_text(encoding="utf-8", errors="replace")
            for i, t in enumerate(toks):
                if t in text:
                    hits.append((p.relative_to(root).as_posix(), i))
    return hits
