"""Re-audit of a run's recorded Codex sessions from their rollouts with the current audit code (before freeze).

    refusals(run) -> [str]                      why the run can no longer be re-audited ([] = it can)
    plan(run) -> [entry]                        the sessions to re-audit, or ReauditRefused
    reaudit_run(run, *, bench_dirs=None, reason=None, date=None, clear_outside=None)
        -> {"sessions": [...], "skipped": [...], "latest": rec | None, "latest_reaudited": bool}
    dropped_flags(original row, new row) -> {field: [entries]}   the failing entries the new row no longer holds

`python -m paperflow.repro reaudit --run R [--reason TEXT] [--date D] [--clear-outside LABEL:PATH ...] --bench-dir ...`
(cli.cmd_reaudit).  Every
session record with backend codex and an audit is re-audited: each audit row's rollout (the path the row recorded,
which must exist and name the row's session id) goes through runner/run.audit_rollout and run.summarize_audit again,
exactly as run.audit_session does, with
    markers     T.benchmark_markers(bench_dirs); their sha256 (as leak_gate computes it) must equal the session's
                gates.leak.markers_sha256, so the markers are those of the original audit (pass the same --bench-dir
                values as the session)
    forbidden   run.forbidden_strings(bench_dirs) (the repository, the benchmark directory, the literature pack,
                ~/Zotero and the distinctive benchmark names, as the original audit)
    workdir     <logs/build.json run_dir>/work: the sandbox the session ran in, also for a copy of the run
The record then holds
    audit           the new audit: {ok, sessions, rows, reaudited: true} (rows as summarize_audit writes them)
    audit_original  the audit the session itself wrote (kept unchanged by every later re-audit)
    reaudit         {date, at, reason, audit_code_sha256 (paperflow/read/audit.py, LF), runner_code_sha256
                    (paperflow/repro/runner/run.py, LF), rollout_sha256 {session id: sha256}, workdir, markers_sha256,
                    forbidden_sha256, changed, ok_original, ok, outside_paths_original, outside_paths,
                    concat_fragments, cleared_outside_paths}
    ok              recomputed by run.session_ok, the expression run_session uses
changed: the new audit differs from audit_original in its ok or in a field the original rows hold (a field the
current code adds, such as concat_fragments, does not count by itself).

A re-audit never clears a flag of the session's own audit by itself (dropped_flags, each audit row against the
session's original row).  An outside path the original audit flagged and the re-audit does not (cleared: in practice
a concatenation fragment, paperflow.read.audit) is written only when the operator names it, --clear-outside
LABEL:PATH for each such path of each session, with a --reason: the classification of a token that does not exist
on the host can change after the session (a file outside the sandbox the agent read and that was removed since), so
the operator checks each command; the reaudit record lists every cleared path with its class now and the first
operand of its concatenation (cleared_outside_paths).  Any other dropped flag (an outside workdir, a benchmark marker,
a forbidden string, a risky tool use, a web event or offered web tool) or a row the original failed that now passes
without a dropped flag is refused outright: no classifier change explains it.

Refused, with nothing written: when the run is frozen or evaluated (frozen/ or eval/ not empty, or a verdict under
result/: re-audit belongs before freeze; logs/protocol.json is written at evaluation), when a Codex session's rollout
is missing (no row, no recorded path, no file, or a file that does not name the session), when a rollout no longer
holds the tool calls the original audit counted (n_tool_calls, tool_call_names), when the markers differ from the
session's, when a flag would be dropped (above: a cleared outside path without its --clear-outside, exit 3; a
--clear-outside that names no cleared path, or clearing without --reason, exit 2; any other dropped flag, exit 3), or
when there is no Codex session to re-audit.  Only result/sessions/<label>.json of the re-audited
sessions is rewritten; the CLI then rewrites result/status.json as run_session's CLI does (run.status_fields), and
only when the status still describes the latest session record and that session was re-audited.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from collections import Counter
from pathlib import Path
from typing import Mapping, Optional

from paperflow.read import audit as read_audit

from . import run as RUN
from . import task as T


class ReauditRefused(RuntimeError):
    """The run cannot be re-audited (usage=True: the call was wrong, e.g. other benchmark directories)."""

    def __init__(self, message: str, usage: bool = False):
        super().__init__(message)
        self.usage = usage


def _lf_sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _file_sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_code_sha256() -> str:
    """sha256 of paperflow/read/audit.py (line endings normalised to LF)."""
    return _lf_sha(Path(inspect.getsourcefile(read_audit.audit_rollout)))


def runner_code_sha256() -> str:
    """sha256 of paperflow/repro/runner/run.py (the S9 wrapper of the audit; LF)."""
    return _lf_sha(Path(inspect.getsourcefile(RUN.summarize_audit)))


def markers_sha256(markers) -> str:
    """The sha256 leak_gate records for a marker list (sorted, one per line)."""
    return T.sha256_bytes("\n".join(sorted(set(markers))).encode())


def refusals(run) -> list:
    """Why the run cannot be re-audited any more: frozen or evaluated."""
    run = T.as_run(run)
    out = []
    if run.frozen.is_dir() and any(run.frozen.iterdir()):
        out.append(f"frozen/ is not empty ({sorted(p.name for p in run.frozen.iterdir())[:5]}): re-audit belongs "
                   "before freeze")
    if run.eval.is_dir() and any(run.eval.iterdir()):
        out.append("eval/ is not empty: the run was evaluated")
    for rel in ("verdict.json", "ies134/verdict.json"):
        if (run.result / rel).is_file():
            out.append(f"result/{rel} exists: the run was evaluated")
    return out


def workdir_of(run) -> Path:
    """The sandbox the sessions ran in: <logs/build.json run_dir>/work (the run's own work/ without one)."""
    run = T.as_run(run)
    rd = run.build.get("run_dir")
    return (Path(rd) if rd else run.path) / "work"


def _rollout_path(row: Mapping) -> Optional[Path]:
    r = row.get("rollout")
    if not r:
        return None
    p = Path(str(r)).expanduser()
    return p if p.is_file() else None


def _paths(rows, key: str) -> list:
    return [p.get("path") if isinstance(p, Mapping) else p for r in rows or [] for p in (r.get(key) or [])]


# audit-row fields whose entries fail the row (summarize_audit; web_events is a count): a re-audit drops none silently
FLAG_FIELDS = ("outside_paths", "outside_workdirs", "benchmark_marker_hits", "forbidden_string_hits",
               "risky_tool_uses", "web_tools_offered")


def view_image_explains(old_row: Mapping, new_row: Mapping) -> bool:
    """A row that failed only on view_image calls passes now because every one of them stayed inside the sandbox
    (summarize_audit's view_image rule): every other flag field of the old row is empty and the new row lists no
    disallowed risky tool and no outside view_image."""
    risky = [r for r in old_row.get("risky_tool_uses") or [] if isinstance(r, Mapping)]
    if not risky or any(r.get("tool") != "view_image" for r in risky):
        return False
    if any(_flag_items(old_row, k) for k in FLAG_FIELDS if k != "risky_tool_uses"):
        return False
    return (new_row.get("risky_tool_uses_not_allowed") == [] and new_row.get("view_image_outside") == []
            and int(new_row.get("view_image_calls") or 0) > 0)


def _flag_items(row: Mapping, key: str) -> list:
    v = row.get(key)
    if isinstance(v, Mapping):
        return sorted(str(k) for k in v)
    if key == "outside_paths":
        return [str(p.get("path") if isinstance(p, Mapping) else p) for p in v or []]
    return [x if isinstance(x, str) else json.dumps(x, sort_keys=True, default=str) for x in v or []]


def dropped_flags(original: Mapping, new: Mapping) -> dict:
    """{field: [entries]} of the failing entries of an original audit row that the new row no longer holds: outside
    paths by path, hit mappings by key, other lists by entry (as multisets); web_events as the drop in the count."""
    out = {}
    for k in FLAG_FIELDS:
        lost = Counter(_flag_items(original, k)) - Counter(_flag_items(new, k))
        if lost:
            out[k] = sorted(lost.elements())
    w = int(original.get("web_events") or 0) - int(new.get("web_events") or 0)
    if w > 0:
        out["web_events"] = [w]
    return out


def _cleared_entry(sid, path: str, a: Mapping) -> dict:
    """A cleared outside path with what the re-audit made of it: its class in the calls and, for a concatenation
    fragment, the first operand of the concatenation (paperflow.read.audit.concat_head)."""
    classes = sorted({str(x.get("class")) for c in a.get("calls") or [] for x in c.get("paths") or []
                      if x.get("path") == path})
    heads = sorted({str(x.get("head")) for x in a.get("concat_fragments") or [] if x.get("path") == path})
    return {"session_id": sid, "path": path, "class": "/".join(classes) or None, "heads": heads}


def _changed(new: Mapping, original: Mapping) -> bool:
    """The new audit differs from the original in its ok, its number of rows or a field an original row holds."""
    o_rows, n_rows = original.get("rows") or [], new.get("rows") or []
    if new.get("ok") != original.get("ok") or len(o_rows) != len(n_rows):
        return True
    return any(n.get(k) != o.get(k) for o, n in zip(o_rows, n_rows) for k in o)


def plan(run) -> list:
    """[{label, record, rows: [(original row, rollout path)]}] of the Codex sessions to re-audit; raises
    ReauditRefused (nothing is written) when the run is frozen or evaluated or a rollout is missing."""
    run = T.as_run(run)
    bad = refusals(run)
    if bad:
        raise ReauditRefused("; ".join(bad))
    out, missing = [], []
    for rec in RUN.session_records(run):
        if rec.get("backend") != "codex" or "audit" not in rec:
            continue
        audit = rec.get("audit_original") if rec.get("reaudit") else rec.get("audit")
        rows = (audit or {}).get("rows") or []
        if not rows:
            missing.append(f"{rec.get('label')}: the audit has no rollout row ({(audit or {}).get('reason')})")
            continue
        pairs = []
        for row in rows:
            sid = row.get("session_id")
            rf = _rollout_path(row)
            if rf is None:
                missing.append(f"{rec.get('label')}: rollout of session {sid} not found "
                               f"({row.get('rollout') or row.get('error') or 'no path recorded'})")
            elif not sid or str(sid) not in rf.name:
                missing.append(f"{rec.get('label')}: {rf.name} does not name session {sid}")
            else:
                pairs.append((row, rf))
        out.append({"label": rec.get("label"), "record": rec, "rows": pairs})
    if missing:
        raise ReauditRefused("rollout missing: " + "; ".join(missing))
    if not out:
        raise ReauditRefused("no recorded Codex session with an audit to re-audit", usage=True)
    return out


def reaudit_run(run, *, bench_dirs=None, reason: Optional[str] = None, date: Optional[str] = None,
                clear_outside: Optional[Mapping] = None) -> dict:
    """Re-audit every recorded Codex session (see the module docstring); writes the session records only after
    every session was re-audited without a refusal.  clear_outside: {label: [path]} the operator acknowledged
    (--clear-outside LABEL:PATH), the only outside paths of the sessions' own audits a re-audit may clear."""
    run = T.as_run(run)
    acks = {str(k): {str(p) for p in v} for k, v in (clear_outside or {}).items()}
    entries = plan(run)
    markers = T.benchmark_markers(bench_dirs)
    m_sha = markers_sha256(markers)
    forbidden = RUN.forbidden_strings(bench_dirs)
    paths, names = RUN.split_forbidden(forbidden)
    f_sha = T.sha256_bytes("\n".join(sorted(forbidden)).encode("utf-8"))
    work = workdir_of(run)
    code_sha, runner_sha, at = audit_code_sha256(), runner_code_sha256(), T.now_utc()
    new_recs, summary, unacked, used, other, unexplained, accepted_views = [], [], [], set(), [], [], []
    for e in entries:
        rec = e["record"]
        want = ((rec.get("gates") or {}).get("leak") or {}).get("markers_sha256")
        if not want:
            raise ReauditRefused(f"{e['label']}: the session record holds no gates.leak.markers_sha256, so the "
                                 "markers cannot be shown to be the original audit's")
        if want != m_sha:
            raise ReauditRefused(f"{e['label']}: the markers of the given benchmark directories (sha256 {m_sha[:12]}) "
                                 f"are not the session's (gates.leak.markers_sha256 {str(want)[:12]}): pass the "
                                 "--bench-dir values the session ran with", usage=True)
        original = rec.get("audit_original") if rec.get("reaudit") else rec.get("audit")
        ok_original = (rec.get("reaudit") or {}).get("ok_original", rec.get("ok"))
        rows, shas, cleared = [], {}, []
        for row, rf in e["rows"]:
            sid = row.get("session_id")
            a = RUN.audit_rollout(rf, work, markers, names, paths)
            new = json.loads(json.dumps(RUN.summarize_audit(a, sid), default=str))    # as the record stores it
            for k in ("n_tool_calls", "tool_call_names"):
                if k in row and new.get(k) != row.get(k):
                    raise ReauditRefused(f"{e['label']}: the rollout of session {sid} no longer holds the tool calls "
                                         f"the original audit counted ({k} {row.get(k)} -> {new.get(k)})")
            lost = dropped_flags(row, new)
            row_cleared = lost.pop("outside_paths", [])
            for p in row_cleared:
                c = _cleared_entry(sid, p, a)
                cleared.append(c)
                if p in acks.get(str(e["label"]), ()):
                    used.add((str(e["label"]), p))
                else:
                    unacked.append((e["label"], c))
            if lost:
                other.append(f"{e['label']} (session {sid}): {lost}")
            elif row.get("ok") is False and new.get("ok") is True and not row_cleared:
                if not view_image_explains(row, new):
                    unexplained.append(f"{e['label']} (session {sid})")
                else:
                    accepted_views.append({"label": e["label"], "session_id": sid,
                                           "view_image_calls": new.get("view_image_calls")})
            rows.append(new)
            shas[str(sid)] = _file_sha(rf)
        audit = {"ok": all(r.get("ok") is True for r in rows), "sessions": len(rows), "rows": rows,
                 "reaudited": True}
        orig_rows = (original or {}).get("rows") or []
        changed = _changed(audit, original or {})
        out = dict(rec)
        out["audit_original"] = original
        out["audit"] = audit
        out["ok"] = RUN.session_ok(out)
        out["reaudit"] = {"date": date, "at": at, "reason": reason, "audit_code_sha256": code_sha,
                          "runner_code_sha256": runner_sha, "rollout_sha256": shas, "workdir": str(work),
                          "markers_sha256": m_sha, "forbidden_sha256": f_sha, "changed": bool(changed),
                          "ok_original": ok_original, "ok": out["ok"],
                          "outside_paths_original": _paths(orig_rows, "outside_paths"),
                          "outside_paths": _paths(rows, "outside_paths"),
                          "concat_fragments": _paths(rows, "concat_fragments"),
                          "cleared_outside_paths": cleared,
                          "accepted_view_image": [v for v in accepted_views if v["label"] == e["label"]]}
        new_recs.append(out)
        summary.append({"label": e["label"], "changed": bool(changed), "ok_original": ok_original, "ok": out["ok"],
                        "audit_ok_original": (original or {}).get("ok"), "audit_ok": audit["ok"],
                        "outside_paths_original": out["reaudit"]["outside_paths_original"],
                        "outside_paths": out["reaudit"]["outside_paths"],
                        "concat_fragments": out["reaudit"]["concat_fragments"],
                        "cleared_outside_paths": [c["path"] for c in cleared], "rollout_sha256": shas})
    # nothing is written unless every flag the sessions' own audits raised is still raised or cleared by name
    if other:
        raise ReauditRefused("the re-audit would drop flags of the sessions' own audits that no classifier change "
                             "clears: " + "; ".join(other))
    if unexplained:
        raise ReauditRefused("the re-audit passes audit rows the sessions' own audits failed without dropping a "
                             "recorded flag: " + ", ".join(unexplained))
    if unacked:
        raise ReauditRefused(
            "the re-audit would clear outside path(s) the session's own audit flagged: "
            + "; ".join(f"{label}:{c['path']} (now {c['class']}"
                        + (f", first operand of its concatenation {', '.join(map(repr, c['heads']))}" if c["heads"]
                           else "") + ")" for label, c in unacked)
            + ".  A token absent from the host now may have existed when the session read it: check each command, "
            "then pass --clear-outside LABEL:PATH for each path, with --reason")
    unused = sorted((label, p) for label, ps in acks.items() for p in ps if (label, p) not in used)
    if unused:
        raise ReauditRefused("--clear-outside names no outside path this re-audit clears: "
                             + ", ".join(f"{label}:{p}" for label, p in unused), usage=True)
    if used and not (reason or "").strip():
        raise ReauditRefused("--reason is required when the re-audit clears outside paths (--clear-outside)",
                             usage=True)
    for out in new_recs:                       # every session passed: write the records
        RUN._write_session(run, out)
    done = {r["label"] for r in new_recs}
    recs = RUN.session_records(run)
    latest = max(recs, key=lambda r: (str(r.get("finished_utc") or r.get("started_utc") or ""), str(r.get("label"))),
                 default=None)
    skipped = sorted(str(r.get("label")) for r in recs if r.get("label") not in done)
    return {"sessions": summary, "skipped": skipped, "latest": latest,
            "latest_reaudited": latest is not None and latest.get("label") in done,
            "audit_code_sha256": code_sha, "workdir": str(work), "markers_sha256": m_sha}


def protocol_fields(rec: Mapping) -> dict:
    """What cli.protocol_record adds to a session's audit, so the input of P3 says whether the audit was redone:
    {reaudited, concat_fragments} and, for a re-audited session, outside_paths_original (the entries of
    audit_original, as outside_paths holds those of the new audit) and the reaudit record."""
    rows = (rec.get("audit") or {}).get("rows") or []
    out = {"reaudited": bool(rec.get("reaudit")),
           "concat_fragments": [p for r in rows for p in (r.get("concat_fragments") or [])]}
    ra = rec.get("reaudit")
    if ra:
        orig = (rec.get("audit_original") or {}).get("rows") or []
        out["outside_paths_original"] = [p for r in orig for p in (r.get("outside_paths") or [])]
        out["reaudit"] = {k: ra.get(k) for k in ("date", "at", "reason", "changed", "ok_original", "ok",
                                                 "audit_code_sha256", "rollout_sha256", "cleared_outside_paths")}
    return out


__all__ = ["ReauditRefused", "refusals", "plan", "reaudit_run", "protocol_fields", "audit_code_sha256",
           "runner_code_sha256", "markers_sha256", "workdir_of", "dropped_flags", "FLAG_FIELDS"]
