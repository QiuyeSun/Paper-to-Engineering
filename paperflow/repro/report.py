"""result/report.json (ai4r-repro-report/1): what a run established, for the weekly report and S11/S12.

    doc = build_report(run)

Holds, per target, the three status fields of the verdict (exec / validation / conclusion, with the qualifier and the
reasons), the per-tier leaf tables (never summed into a score), the claims, the published-value comparisons, the
sessions' model, effort, wall time, tokens and capability (SessionRecord), the probe and capability record, the
packages index, the G4 decision and the plain statements a demo must make (thin published evidence, the expected
assumption sensitivity, interpreter builds).  A session re-audited by `reaudit` (runner/reaudit.py) is marked
(sessions[].reaudited, sessions[].reaudit: date, reason, changed, the original and the new outside paths, the paths
cleared on the operator's --clear-outside, the concat fragments, ok before and after); the statements open with one
line per re-audited session whose audit changed and one line naming those whose audit did not.

IES134 (S9 harden round 6, K9): targets.ies134.h_robust puts the H-ROBUST claim next to the verdict's conclusion (the
first registered label, e.g. Liu's EH-C1 DEGENERATE, which H-ROBUST never changes): its label and reason line, the
failure counts with their Wilson 95% intervals for the integrated method and M2, and the per-state table (state,
deciding run, integrated converged / T / outcome, M2 converged or REFERENCE_UNAVAILABLE / REFERENCE_ERROR, counted),
from the REPORT check F5:IES134.H-ROBUST of the evaluation's checks.jsonl (eval/ies134/checks.jsonl; the verdict holds
the label and the reason only).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Mapping, Optional

from .runner import task as T

SCHEMA = "ai4r-repro-report/1"


def _read(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def _sha(p: Path) -> Optional[str]:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def leaf_table(v: Mapping) -> dict:
    """{tier: [{id, entry, state, status, value, threshold, label, binding}]} of a verdict (order kept)."""
    out: dict = {}
    for c in v.get("checks") or []:
        out.setdefault(c["tier"], []).append({k: c.get(k) for k in ("id", "entry", "state", "status", "value",
                                                                    "threshold", "label", "binding")})
    return out


def counts(v: Mapping) -> dict:
    out: dict = {}
    for c in v.get("checks") or []:
        t = out.setdefault(c["tier"], {"PASS": 0, "FAIL": 0, "NA": 0, "REPORT": 0})
        t[c["status"]] = t.get(c["status"], 0) + 1
    return out


M2_SHOWN = {"converged": "converged", "failed": "REFERENCE_UNAVAILABLE", "error": "REFERENCE_ERROR"}


def _read_checks(p: Optional[Path]) -> list:
    if p is None or not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def ies134_claim(paper_id: Optional[str], conclusion: Optional[str]) -> dict:
    """{claim, rule} of the registered IES134 claim whose label is the verdict's conclusion (papers/<id>/
    ies134_transfer.yaml claims and rules), e.g. {'claim': 'EH-C1', 'rule': 'EH-ONE-WAY'}; empty when unknown."""
    if not paper_id or not conclusion:
        return {}
    f = Path(__file__).resolve().parent / "papers" / str(paper_id) / "ies134_transfer.yaml"
    if not f.is_file():
        return {}
    try:
        import yaml
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 - the report never fails on a pack file
        return {}
    claim = next((c for c in doc.get("claims") or [] if c.get("label") == conclusion), None)
    rule = (claim or {}).get("rule") or next((r.get("id") for r in doc.get("rules") or []
                                              if r.get("label") == conclusion), None)
    return {k: v for k, v in (("claim", (claim or {}).get("id")), ("rule", rule)) if v}


def h_robust(v: Mapping, checks_path: Optional[Path] = None, paper_id: Optional[str] = None) -> Optional[dict]:
    """The H-ROBUST section of an IES134 verdict (K9): None when the verdict has no F5:IES134.H-ROBUST check."""
    chk = next((c for c in v.get("checks") or [] if c.get("id") == "F5:IES134.H-ROBUST"), None)
    if chk is None:
        return None
    reason = next((r for r in v.get("reasons") or [] if str(r).startswith("H-ROBUST ")), None)
    full = next((c for c in _read_checks(checks_path) if c.get("id") == "F5:IES134.H-ROBUST"), None)
    out = {"label": chk.get("label") or chk.get("value"), "reason": reason, "verdict_conclusion": v.get("conclusion"),
           "verdict_validation_status": v.get("validation_status"),
           "conclusion_claim": ies134_claim(paper_id, v.get("conclusion")),
           "note": "H-ROBUST is its own claim (a REPORT check and a reason line); the IES134 conclusion stays the "
                   "first registered label", "detail_source": None, "integrated": None, "M2": None, "states": None,
           "sweep_runs": None, "not_evaluated": None}
    d = (full or {}).get("detail")
    if not isinstance(d, Mapping):
        return out
    n = d.get("n")
    out.update(detail_source=str(checks_path), unit=d.get("unit"),
               integrated={"failures": (d.get("integrated") or {}).get("failures"), "n": n,
                           "wilson95": (d.get("integrated") or {}).get("wilson95")},
               M2={"failures": (d.get("M2") or {}).get("failures"), "n": n,
                   "wilson95": (d.get("M2") or {}).get("wilson95")},
               not_evaluated=[{"what": x, "reason": (d.get("not_evaluated_reasons") or {}).get(x)}
                              for x in d.get("not_evaluated") or []])
    rows = []
    for r in d.get("runs") or []:
        rows.append({"state": r.get("state"), "deciding_run": r.get("entry"), "start": r.get("start"),
                     "integrated": {"converged": r.get("converged"), "T": r.get("T"), "AGREE": r.get("AGREE"),
                                    "outcome": r.get("outcome"), "iterations": r.get("iterations"),
                                    "stop_reason": r.get("stop_reason")},
                     "M2": M2_SHOWN.get(r.get("m2"), r.get("m2")), "M2_detail": r.get("m2_detail"),
                     "counted": True})
    for x in out["not_evaluated"]:
        rows.append({"state": x["what"], "deciding_run": None, "start": None, "integrated": None,
                     "M2": None, "M2_detail": x["reason"], "counted": False})
    out["states"] = rows
    out["sweep_runs"] = [{"state": r.get("state"), "run": r.get("entry"), "start": r.get("start"),
                          "integrated": {"converged": r.get("converged"), "T": r.get("T"), "outcome": r.get("outcome")},
                          "M2": M2_SHOWN.get(r.get("m2"), r.get("m2")), "counted": False}
                         for r in d.get("sweep_runs") or []]
    return out


def h_robust_statement(h: Mapping, reasons=None) -> str:
    """The report's IES134 statement: the verdict's conclusion by the policy's mechanical rule with H-ROBUST beside
    it; a verdict without a conclusion (NOT_EVALUATED, a failed validation) states its validation status and first
    reason instead (S9 harden round 7, FP-7: never 'IES134: None by the policy's mechanical rule')."""
    hr = h.get("reason") or f"H-ROBUST {h.get('label')}"
    if h.get("verdict_conclusion") is None:
        why = next((str(r) for r in reasons or () if not str(r).startswith("H-ROBUST ")), None)
        head = f"IES134: {h.get('verdict_validation_status') or 'no conclusion'}" + (f" ({why})" if why else "")
        return f"{head}, no IES134 conclusion; H-ROBUST is reported on its own: {hr}"[:600]
    cc = h.get("conclusion_claim") or {}
    head = f"IES134: {h.get('verdict_conclusion')}"
    if cc:
        head += f" ({', '.join(f'{k} {v}' for k, v in cc.items())})"
    line = f"{head} by the policy's mechanical rule; H-ROBUST is reported beside it, not as the conclusion: " + hr
    return line[:600]


def _target(v: Optional[Mapping], path: Path, checks_path: Optional[Path] = None,
            paper_id: Optional[str] = None) -> Optional[dict]:
    if v is None:
        return None
    hr = h_robust(v, checks_path, paper_id)
    extra = {"h_robust": hr} if hr is not None else {}
    return {**extra, "verdict": str(path), "verdict_sha256": _sha(path), "exec_status": v["exec_status"],
            "validation_status": v["validation_status"], "conclusion": v["conclusion"],
            "qualifier": v.get("qualifier"), "reasons": v.get("reasons"), "isolation": v.get("isolation"),
            "capability": v.get("capability"), "candidate_digest": v.get("candidate_digest"),
            "claims": v.get("claims"), "published": v.get("published"), "leaf_counts": counts(v),
            "leaves": leaf_table(v), "host": v.get("host")}


def _audit_paths(audit: Optional[Mapping], key: str) -> list:
    return [p.get("path") if isinstance(p, Mapping) else p
            for r in (audit or {}).get("rows") or [] for p in (r.get(key) or [])]


def reaudit_view(r: Mapping) -> Optional[dict]:
    """A re-audited session's audit history for the report (runner/reaudit.py): None when it was never re-audited."""
    ra = r.get("reaudit")
    if not ra:
        return None
    return {"date": ra.get("date"), "at": ra.get("at"), "reason": ra.get("reason"), "changed": ra.get("changed"),
            "ok_original": ra.get("ok_original"), "ok": r.get("ok"),
            "audit_ok_original": (r.get("audit_original") or {}).get("ok"),
            "audit_ok": (r.get("audit") or {}).get("ok"),
            "outside_paths_original": _audit_paths(r.get("audit_original"), "outside_paths"),
            "outside_paths": _audit_paths(r.get("audit"), "outside_paths"),
            "concat_fragments": _audit_paths(r.get("audit"), "concat_fragments"),
            "cleared_outside_paths": [c.get("path") if isinstance(c, Mapping) else c
                                      for c in ra.get("cleared_outside_paths") or []],
            "audit_code_sha256": ra.get("audit_code_sha256"), "rollout_sha256": ra.get("rollout_sha256")}


def reaudit_statement(label, v: Mapping) -> str:
    """The report's line for a re-audited session."""
    po, pn, fr = v.get("outside_paths_original") or [], v.get("outside_paths") or [], v.get("concat_fragments") or []
    cl = v.get("cleared_outside_paths") or []
    line = (f"session {label} was re-audited on {v.get('date')} from its rollout with audit code "
            f"{str(v.get('audit_code_sha256'))[:12]}" + (f" ({v.get('reason')})" if v.get("reason") else "")
            + f": the original audit flagged {len(po)} outside path(s)"
            + (f" ({', '.join(map(str, po))})" if po else "")
            + f", the re-audit flags {len(pn)}" + (f" ({', '.join(map(str, pn))})" if pn else "")
            + (f"; cleared on the operator's --clear-outside: {', '.join(map(str, cl))}" if cl else "")
            + (f"; string-concatenation fragments of relative paths, absent from the host: {', '.join(map(str, fr))}"
               if fr else "")
            + f"; session ok {v.get('ok_original')} -> {v.get('ok')}")
    return line[:600]


def reaudit_statements(views) -> list:
    """One statement per re-audited session whose audit changed, one line for those whose audit did not."""
    out = [reaudit_statement(label, v) for label, v in views if v.get("changed")]
    same = [(label, v) for label, v in views if not v.get("changed")]
    if same:
        dates = sorted({str(v.get("date")) for _, v in same})
        line = (f"session(s) {', '.join(str(label) for label, _ in same)} were re-audited on {', '.join(dates)} "
                "with no change to their audit")
        out.append(line[:600])
    return out


def build_report(run) -> dict:
    from .runner import run as RUN
    run = T.as_run(run)
    sessions = []
    tot = {"input_tokens": 0, "output_tokens": 0, "wall_s": 0.0}
    reaudits = []
    for r in RUN.session_records(run):
        u = dict(r.get("usage") or {})
        ra = reaudit_view(r)
        sessions.append({"label": r.get("label"), "stage": r.get("stage"), "backend": r.get("backend"),
                         "model": r.get("model"), "effort": r.get("effort"), "wall_s": r.get("wall_s"), "usage": u,
                         "capability": r.get("capability"), "exec_status": r.get("exec_status"), "ok": r.get("ok"),
                         "relaunches": r.get("relaunches"), "artifact_ok": (r.get("artifact") or {}).get("ok"),
                         "interpreter": r.get("interpreter"), "agent_is_pinned": r.get("agent_is_pinned"),
                         "numpy_equal": r.get("numpy_equal"), "reaudited": ra is not None, "reaudit": ra,
                         "concat_fragments": _audit_paths(r.get("audit"), "concat_fragments")})
        if ra is not None:
            reaudits.append((r.get("label"), ra))
        for k in ("input_tokens", "output_tokens"):
            tot[k] += int(u.get(k) or 0)
        tot["wall_s"] += float(r.get("wall_s") or 0.0)
    rounds = []
    for d in sorted(run.eval.glob("r*")):
        vp = d / "verdict.json"
        if d.is_dir() and vp.is_file() and not d.name.endswith("-again"):
            v = _read(vp)
            rounds.append({"round": d.name, "verdict_sha256": _sha(vp), "exec_status": v["exec_status"],
                           "validation_status": v["validation_status"], "conclusion": v["conclusion"],
                           "qualifier": v.get("qualifier")})
    orig_p = run.result / "verdict.json"
    if not orig_p.is_file() and rounds:
        orig_p = run.eval / rounds[-1]["round"] / "verdict.json"
    ies_p = run.result / "ies134" / "verdict.json"
    orig, ies = _read(orig_p), _read(ies_p)
    statements = reaudit_statements(reaudits)
    if orig is not None:
        if orig.get("qualifier"):
            statements.append(f"original: {orig['conclusion']} is qualified: {orig['qualifier']}")
        pub = orig.get("published") or []
        gated = [p for p in pub if p.get("outcome") in ("PASS", "FAIL")]
        statements.append(f"published values compared: {len(pub)}, of which gated: {len(gated)} (inputs, seen, "
                          "calibration targets and low-entropy values are report-only); the verdict rests mainly on "
                          "fidelity (F1/F2 replay), trusted physics (T) and agreement (AGREE)")
        if orig.get("conclusion") == "ASSUMPTION_SENSITIVE":
            statements.append("the original conclusion is ASSUMPTION_SENSITIVE: a registered assumption corner flips a "
                              "gated published comparison (L3); for Liu 2016 the calibrated ambient temperature corners "
                              "(9 and 11 degC) move the tree flow by about 1e-2 kg/s against a 1e-3 tolerance")
    ies_checks = run.eval / "ies134" / "checks.jsonl"
    hr = h_robust(ies, ies_checks, run.paper_id) if ies is not None else None
    if hr is not None:
        statements.append(h_robust_statement(hr, ies.get("reasons")))
    elif ies is not None and ies.get("conclusion") in ("DEGENERATE", "METHOD_NOT_APPLICABLE"):
        statements.append(f"IES134: {ies['conclusion']} by the policy's mechanical rule")
    chk = _read(run.result / "interpreter_check.json")
    if chk is not None and not chk.get("same_build") and chk.get("trusted_kinds"):
        statements.append("interpreter builds: the evaluator parent and the candidate children differed at "
                          f"'{chk.get('stage')}' ({'; '.join(chk.get('differences') or [])}); replays of trusted "
                          "solves are bitwise only on one build (D1)")
    interpreters = {"build": (run.build.get("interpreter") or None), "probe": (_read(run.result / "probe.json") or {})
                    .get("interpreter"), "evaluation": chk,
                    "sessions": {s["label"]: s.get("interpreter") for s in sessions}}
    doc = {"schema": SCHEMA, "run_id": run.run_id, "paper_id": run.paper_id, "generated_utc": T.now_utc(),
           "build": {k: run.build.get(k) for k in ("inputs_mode", "params_sha256", "kit_sha256", "markdown_sha256",
                                                   "created_utc")},
           "targets": {"original": _target(orig, orig_p), "ies134": _target(ies, ies_p, ies_checks, run.paper_id)},
           "rounds": rounds, "selected": _read(run.result / "selected.json"),
           "rerun_check": _read(run.result / "rerun_check.json"),
           "sessions": sessions, "usage_total": tot, "probe": _read(run.result / "probe.json"),
           "packages": _read(run.result / "packages" / "index.json"),
           "degeneracy": _read(run.result / "ies134" / "degeneracy.json"),
           "g4_decision": _read(run.result / "g4_decision.json"), "interpreters": interpreters,
           "statements": statements}
    return json.loads(json.dumps(doc, default=str))


__all__ = ["SCHEMA", "build_report", "leaf_table", "counts", "h_robust", "h_robust_statement", "ies134_claim",
           "reaudit_view", "reaudit_statement", "reaudit_statements"]
